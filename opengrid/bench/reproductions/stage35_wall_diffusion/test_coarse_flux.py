"""Measured U9 controls, sign conventions and corrupt-input handling for the coarse replay."""
from pathlib import Path
import runpy

import pytest

R = runpy.run_path(str(Path(__file__).with_name("coarse_flux.py")))
RAW = R["SOURCE"].read_bytes()


def test_saved_face_change_and_zero():
    sites = ("2406669", "2406412", "2406161")
    native = (98.71437368, 99.27830303, 114.8893808)
    changed = (97.77806089382717, 102.7785041549732, 114.88938075473206)
    zero, face = R["replay"](RAW, {}), R["replay"](RAW)
    for gid, measured, expected in zip(sites, native, changed, strict=True):
        assert zero[gid]["difference_K"] == 0
        assert zero[gid]["frozen_K"] == pytest.approx(measured, abs=5e-8, rel=0)
        assert face[gid]["frozen_K"] == pytest.approx(expected, abs=1e-10, rel=0)
        assert face[gid]["within_original_20pct_component_guard"]


def test_custom_input_and_guard():
    gid = "2406412"
    positive = R["replay"](RAW, {gid: {"outward_mass_kg_s": 0, "outward_energy_W": 1e-6}})
    negative = R["replay"](RAW, {gid: {"outward_mass_kg_s": 0, "outward_energy_W": -1e-6}})
    assert positive[gid]["difference_K"] < 0 < negative[gid]["difference_K"]
    assert positive["2406669"]["difference_K"] == 0
    high = R["replay"](RAW, {gid: {"outward_mass_kg_s": 0, "outward_energy_W": -3e-4}})
    assert not high[gid]["within_original_20pct_component_guard"]


def test_reject_unknown_or_malformed_operands():
    replay = R["replay"]
    with pytest.raises(ValueError, match="packet"):
        replay(RAW[:-1])
    for bad in ({"123": {}}, {"2406412": {}}, {"2406412": {"outward_mass_kg_s": True, "outward_energy_W": 0}},
                {"2406412": {"outward_mass_kg_s": 0, "outward_energy_W": float("nan")}}):
        with pytest.raises(ValueError):
            replay(RAW, bad)
    with pytest.raises(ValueError, match="Repeated"):
        R["unique_keys"]([("2406412", {}), ("2406412", {})])

