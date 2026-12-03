"""Typed SU2 outlet treatments with diagnostic/predictive separation."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal


@dataclass(frozen=True)
class OutletTreatment:
    kind: Literal["giles-average", "giles-fourier", "giles-mass-flow", "measured-profile"]
    role: Literal["prediction", "diagnostic"]
    source: str
    profile: str | None = None
    average_relaxation: float = 1.0
    fourier_relaxation: float = 0.0
    mass_flow_gain: float | None = None

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.average_relaxation)
            or not math.isfinite(self.fourier_relaxation)
            or not 0.0 <= self.average_relaxation <= 1.0
            or not 0.0 <= self.fourier_relaxation <= 1.0
        ):
            raise ValueError("Giles relaxation factors must be between zero and one")
        if self.kind == "measured-profile" and (self.role != "diagnostic" or not self.profile):
            raise ValueError("a measured outlet profile is diagnostic-only and needs a source file")
        if self.role == "prediction" and self.profile:
            raise ValueError("prediction outlet treatments cannot contain measured validation output")
        if self.kind == "giles-mass-flow":
            if (
                self.role != "diagnostic"
                or isinstance(self.mass_flow_gain, bool)
                or self.mass_flow_gain is None
                or not math.isfinite(self.mass_flow_gain)
                or self.mass_flow_gain <= 0.0
            ):
                raise ValueError("the Giles mass-flow outlet is diagnostic-only and needs a finite positive gain")
        elif self.mass_flow_gain is not None:
            raise ValueError("a Giles mass-flow gain requires the Giles mass-flow outlet treatment")

    @property
    def hash(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def record(self) -> dict[str, Any]:
        return {**asdict(self), "hash": self.hash, "scorable": self.role == "prediction",
                "cache_namespace": "prediction" if self.role == "prediction" else "diagnostics"}


def from_settings(settings: dict[str, Any]) -> OutletTreatment:
    profile = settings.get("outlet_pressure_profile")
    mass_flow = settings.get("giles_mass_flow_outlet", False)
    if not isinstance(mass_flow, bool):
        raise TypeError("giles_mass_flow_outlet must be true or false")
    if "giles_mass_flow_gain" in settings and not mass_flow:
        raise ValueError("giles_mass_flow_gain requires giles_mass_flow_outlet=true")
    if mass_flow:
        if profile:
            raise ValueError("giles_mass_flow_outlet cannot be combined with outlet_pressure_profile")
        if bool(settings.get("spatial_fourier", False)):
            raise ValueError("giles_mass_flow_outlet does not support spatial_fourier")
        if "giles_mass_flow_gain" not in settings:
            raise ValueError("giles_mass_flow_outlet=true requires a finite positive giles_mass_flow_gain")
        gain = settings["giles_mass_flow_gain"]
        if isinstance(gain, bool):
            raise ValueError("giles_mass_flow_gain must be finite and positive")
        try:
            gain = float(gain)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("giles_mass_flow_gain must be finite and positive") from None
        return OutletTreatment(
            "giles-mass-flow",
            "diagnostic",
            "stock SU2 v8.5.0 12eb826f: COptionGiles and CEulerSolver::BC_Giles MASS_FLOW_OUTLET",
            average_relaxation=float(settings.get("giles_average_relaxation", 1.0)),
            mass_flow_gain=gain,
        )
    if profile:
        path = Path(str(profile))
        if not bool(settings.get("outlet_profile_diagnostic", False)):
            raise ValueError("outlet_pressure_profile is measured validation output: set outlet_profile_diagnostic=true")
        return OutletTreatment(
            "measured-profile",
            "diagnostic",
            str(settings.get("outlet_profile_source") or "unspecified measured profile"),
            profile=str(path),
        )
    fourier = bool(settings.get("spatial_fourier", False))
    return OutletTreatment(
        "giles-fourier" if fourier else "giles-average",
        "prediction",
        "SU2 MARKER_GILES, public boundary conditions only",
        average_relaxation=float(settings.get("giles_average_relaxation", 1.0)),
        fourier_relaxation=float(settings.get("giles_fourier_relaxation", 1.0 if fourier else 0.0)),
    )
