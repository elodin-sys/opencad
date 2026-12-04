"""Stage CAD inputs for an Azure guest that prepares, solves and reduces a CFD case."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from opencad.sim import failed, unavailable

SOLVERS = {"su2", "openfoam", "openfoam_sliding"}
MOUNT = Path("/opencad-job")
RECEIPT = "cfd-result.json"
PINNED_IMAGE = re.compile(r"[^\s@]+@sha256:[a-f0-9]{64}\Z")


def file_sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def revision(package: Path) -> str:
    """Identify the Python sources, including uncommitted adapter changes, without archiving them per job."""
    digest = hashlib.sha256()
    for path in sorted(package.rglob("*.py")):
        digest.update(path.relative_to(package).as_posix().encode() + b"\0")
        digest.update(bytes.fromhex(file_sha(path)))
    return digest.hexdigest()


def describe(sim: Any, cases: dict, *, image: str, source: str) -> dict:
    return {"schema": 1, "source_sha256": source, "image": image, "solver": sim.solver,
            "simulation": sim.model_dump(mode="json"), "case_ids": [case for case in sim.cases if case in cases]}


def transfer_file(src: Path, target: Path, *, max_bytes: int = 128 * 1024 * 1024) -> None:
    if not src.is_file() or src.stat().st_size > max_bytes:
        raise ValueError(f"Missing or oversized CAD or recipe input: {src.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, target)


def packet(root: Path, sim: Any, obs: list, geometry: Any, cases: dict, image: str) -> str:
    request = describe(sim, cases, image=image, source=revision(Path(__file__).resolve().parents[1]))
    actual = geometry.actx
    request.update(assembly=actual.name, backend=actual.backend_id, contract=geometry.contract.model_dump(mode="json"),
                   observables=[value.model_dump(mode="json") for value in obs],
                   cases={key: value.model_dump(mode="json") for key, value in cases.items()}, parts={})
    transfer_file(actual.contract_path, root / "design/assembly.yaml")
    for part in geometry.contract.parts:
        name = part.name
        path = geometry.step(name)
        if path.is_file():
            transfer_file(path, root / "assembly/export/bodies" / f"{name}.step")
        contract = geometry.part_contract(name)
        if contract is not None:
            request["parts"][name] = contract.model_dump(mode="json")
    for filename in ("domains.json", "export/placements.json"):
        path = actual.results_dir / filename
        if path.is_file():
            transfer_file(path, root / "assembly" / filename)
    if operator := sim.settings.get("operator_path"):
        source = (actual.design_dir / operator).resolve(strict=True)
        if not source.is_relative_to(actual.design_dir.resolve()):
            raise ValueError("Remote observation operator must be inside the design inputs")
        transfer_file(source, root / "design" / source.relative_to(actual.design_dir.resolve()), max_bytes=1024 * 1024)
        request["simulation"]["settings"]["operator_path"] = source.relative_to(actual.design_dir.resolve()).as_posix()
    if machine := sim.settings.get("azure_sliding_machine"):
        source = (actual.design_dir / machine).resolve(strict=True)
        if not source.is_relative_to(actual.design_dir.resolve()):
            raise ValueError("The sliding machine recipe must be inside the design inputs")
        request["sliding_machine"] = plain_machine_inputs(source, root / "design")
    if tables := sim.settings.get("edge_elements_csv"):
        mapping = json.loads(tables) if isinstance(tables, str) else tables
        if not isinstance(mapping, dict) or not all(isinstance(value, str) for value in mapping.values()):
            raise ValueError("edge_elements_csv must map row names to design-relative CSV files")
        for relative in mapping.values():
            source = (actual.design_dir / relative).resolve(strict=True)
            if Path(relative).is_absolute() or not source.is_relative_to(actual.design_dir.resolve()):
                raise ValueError("Edge element tables must be inside the design inputs")
            transfer_file(source, root / "design" / source.relative_to(actual.design_dir.resolve()), max_bytes=1024 * 1024)
    files = sorted(path for path in root.rglob("*") if path.is_file())
    request["inputs"] = {path.relative_to(root).as_posix(): file_sha(path) for path in files}
    path = root / "request.json"
    path.write_text(json.dumps(request, sort_keys=True, allow_nan=False), encoding="utf-8")
    return file_sha(path)


def plain_machine_inputs(source: Path, output: Path) -> str:
    """Copy only the MachineSpec's row recipes and their original geometry inputs."""
    from opencad.sim.azure_machine import copy_machine

    return copy_machine(source, output, transfer_file)


def evidence_option(settings, name, default):
    value = settings.get(name, default)
    return json.loads(value) if isinstance(value, str) else value


def run_seconds(settings: dict[str, Any]) -> int:
    """The guest's solver time limit, which the study states explicitly."""
    limit = settings.get("azure_run_seconds")
    if type(limit) is not int or limit < 1:
        raise ValueError("Set azure_run_seconds to the run's time limit in seconds")
    return limit


def json_safe(value: Any) -> tuple[Any, int]:
    """Replace non-finite floats before a bounded receipt is encoded."""
    if isinstance(value, float) and not math.isfinite(value):
        return None, 1
    if isinstance(value, dict):
        out, count = {}, 0
        for key, item in value.items():
            out[key], found = json_safe(item)
            count += found
        return out, count
    if isinstance(value, list):
        out, count = [], 0
        for item in value:
            clean, found = json_safe(item)
            out.append(clean)
            count += found
        return out, count
    if isinstance(value, tuple):
        clean, count = json_safe(list(value))
        return clean, count
    return value, 0


def keep_receipts(root, destination, request_sha):
    from opencad.sim.remote_artifact_guest import DURABLE_LIMIT

    stored = destination / f"{request_sha}-{root.name.removeprefix('request-')}"
    stored.mkdir()
    for filename in ("compact-handback.json", "compact-handback"):
        source = root / filename
        if source.exists():
            source.rename(stored / filename)
    available = DURABLE_LIMIT - sum(path.stat().st_size for path in stored.rglob("*") if path.is_file())
    for filename in ("remote.json", "log.azure"):
        source = root / filename
        if source.is_file() and source.stat().st_size <= available:
            available -= source.stat().st_size
            source.rename(stored / filename)
    monitor = root / "monitor.jsonl"
    limit = min(64 * 1024, available)
    if limit > 0 and monitor.is_file():
        with monitor.open("rb") as stream:
            start = max(0, monitor.stat().st_size - limit)
            stream.seek(start)
            data = stream.read(limit)
        (stored / "monitor-tail.jsonl").write_bytes(data.split(b"\n", 1)[-1] if start else data)
    return stored


def local_requested() -> bool:
    """OPENCAD_LOCAL_CFD=1 runs managed CFD through the adapter's own local container path (a diagnostic on this host or a
    Prism machine); unset, every CFD job goes to the managed Azure worker."""
    return os.environ.get("OPENCAD_LOCAL_CFD", "").strip() == "1"


def dispatch(sim: Any, obs: list, geometry: Any, cases: dict, *, dry_run: bool = False) -> dict:
    """Normal orchestration enters here before any computational mesh is written locally."""
    from opencad.sim import remote

    settings = sim.settings
    if local_requested():
        from opencad.assembly.simulate import adapter

        if dry_run:
            return {"status": "dry-run", "meshes": [], "runs": [{"case": case, "label": level.label, "reuse": None,
                    "skipped": False} for case in sim.cases for level in sim.levels()], "execution": "local"}
        result = adapter(sim.solver).run(sim, obs, geometry, cases)
        result["execution"] = "local"
        return result
    hosts = settings.get("remote") or os.environ.get("OPENCAD_REMOTE")
    image = settings.get("azure_worker_image") or os.environ.get(f"OPENCAD_AZURE_{sim.solver.upper()}_WORKER_IMAGE")
    if dry_run:
        return {"status": "dry-run", "meshes": [], "runs": [{"case": case, "label": level.label, "reuse": None,
                "skipped": False} for case in sim.cases for level in sim.levels()],
                "execution": "azure", "remote": hosts, "worker_image": image}
    if not hosts or not image:
        return unavailable("Managed CFD requires OPENCAD_REMOTE and a pinned Azure worker image")
    if not isinstance(image, str) or not PINNED_IMAGE.fullmatch(image):
        return failed("Azure CFD worker image must be pinned by its SHA-256 digest")
    try:
        restore = evidence_option(settings, "azure_restore", [])
        retain = evidence_option(settings, "azure_retain", [])
        archive = evidence_option(settings, "azure_archive", None)
    except ValueError as exc:
        return failed(f"Invalid Azure evidence setting: {exc}")
    if sim.solver == "openfoam_sliding" and not settings.get("azure_sliding_machine") and not restore:
        return unavailable("Provide azure_sliding_machine or a retained Azure sliding-mesh bundle")
    if any(settings.get(key) for key in ("restart_case", "restart_from", "warm_start")) and not restore:
        return unavailable("Provide an Azure restore manifest for remote restart inputs")
    try:
        timeout = run_seconds(settings)
    except ValueError as exc:
        return unavailable(str(exc))
    destination = geometry.actx.results_dir / "sim" / sim.id / "azure"
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="request-", dir=destination) as name:
        root = Path(name)
        try:
            request_sha = packet(root, sim, obs, geometry, cases, image)
            job = {"case_dir": root, "work_mount": str(MOUNT), "image": image,
                   "argv": ["/opt/opencad-python/bin/python", "-IB", "-m", "opencad.sim.azure_cfd", request_sha],
                   "log": root / "log.azure", "timeout": timeout,
                   "compact_handback": {"receipts": [RECEIPT], "native": retain, "archive": archive, "restore": restore}}
            try:
                outcome, = remote.run_many([job], str(hosts))
            except KeyboardInterrupt:
                # run_many joins the workers and tears down the VM before propagating cancellation.
                keep_receipts(root, destination, request_sha)
                raise
            stored = keep_receipts(root, destination, request_sha)
            evidence = {**outcome, "request_sha256": request_sha, "evidence_dir": str(stored)}
            receipt = stored / "compact-handback" / RECEIPT
            if not receipt.is_file():
                return failed(outcome.get("error") or "Azure worker did not return a CFD receipt", azure=evidence)
            payload = json.loads(receipt.read_text(encoding="utf-8"))
            if payload.get("request_sha256") != request_sha or not isinstance(payload.get("result"), dict):
                return failed("CFD receipt refers to a different or invalid request", azure=evidence)
            result = payload["result"]
            if outcome.get("code") != 0 and result.get("status") == "ok":
                result = failed(outcome.get("error") or "Azure worker or handback failed", measured_result=result)
            result["azure"] = {**evidence, "receipt_sha256": file_sha(receipt)}
            return result
        except (OSError, ValueError, RuntimeError) as exc:
            return failed(str(exc))


def execute(root: Path, request_sha: str) -> dict:
    from opencad.assembly import AsmCtx
    from opencad.assembly.simulate import Geometry, adapter
    from opencad.schemas import AssemblyContract, ObservableSpec, OperatingCase, PartContract, Simulation
    from opencad.sim import runtime
    from opencad.sim.remote import AZURE_CORES

    request_path = root / "request.json"
    if file_sha(request_path) != request_sha:
        raise ValueError("Wrong Azure CFD request")
    request = json.loads(request_path.read_text(encoding="utf-8"))
    if request.get("schema") != 1 or request["source_sha256"] != revision(Path(__file__).resolve().parents[1]):
        raise ValueError("Azure worker source differs from the issued OpenCAD revision")
    if len(os.sched_getaffinity(0)) != AZURE_CORES:
        raise ValueError(f"Azure worker must have {AZURE_CORES} usable CPUs")
    for filename, checksum in request["inputs"].items():
        path = root / filename
        if not path.resolve(strict=True).is_relative_to(root) or path.is_symlink() or file_sha(path) != checksum:
            raise ValueError(f"Azure worker input differs from the request: {filename}")
    sim = Simulation.model_validate(request["simulation"])
    if sim.solver not in SOLVERS or sim.solver != request["solver"]:
        raise ValueError("Invalid Azure CFD solver")
    settings = sim.settings
    settings.pop("remote", None)
    os.environ.pop("OPENCAD_REMOTE", None)
    settings["processes"] = AZURE_CORES
    os.environ.setdefault("OPENCAD_CFD_MEMORY_CAP_GB", str(max(1, (os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")) // 2**30 - 8)))
    actx = AsmCtx(request["assembly"], root / "design", AssemblyContract.model_validate(request["contract"]),
                  root / "assembly", root / "parts", request["backend"])

    class IssuedGeometry(Geometry):
        def part_contract(self, body):
            value = request["parts"].get(body)
            return PartContract.model_validate(value) if value else None

    active_adapter = adapter(sim.solver)
    if sim.solver == "openfoam_sliding":
        if machine := request.get("sliding_machine"):
            from opencad.sim.azure_machine import build_sliding

            build_sliding(root / "design" / machine, root / "native-mesh", sim)
        expected = active_adapter.IMAGE
    else:
        expected = request["image"]
        settings["image"] = expected
    obs = [ObservableSpec.model_validate(value) for value in request["observables"]]
    cases = {key: OperatingCase.model_validate(value) for key, value in request["cases"].items()}
    with runtime.azure_guest(root, expected, request["image"], AZURE_CORES):
        if sim.solver == "su2" and settings.pop("mesh_only", False):
            result = active_adapter.run(sim, obs, IssuedGeometry(actx), cases, dry_root=root / "assembly/sim")
            if result.get("status") == "dry-run":
                result.update(status="ok", mesh_only=True)
            return result
        return active_adapter.run(sim, obs, IssuedGeometry(actx), cases)


def main():
    try:
        result = execute(MOUNT, sys.argv[1])
    except Exception as exc:  # noqa: BLE001 - preserve a small receipt for any guest failure
        result = failed(f"{type(exc).__name__}: {exc}")
    result, nonfinite = json_safe(result)
    if nonfinite and isinstance(result, dict):
        result["receipt_nonfinite_values"] = nonfinite
    payload = {"request_sha256": sys.argv[1], "result": result}
    try:
        receipt = json.dumps(payload, allow_nan=False, default=str).encode()
    except (TypeError, ValueError) as exc:
        result = failed(f"Could not encode the reduced CFD result: {exc}")
        receipt = json.dumps({**payload, "result": result}).encode()
    if len(receipt) > 7 * 1024 * 1024:
        result = failed("Reduced CFD receipt exceeds the workstation evidence allowance")
        receipt = json.dumps({**payload, "result": result}).encode()
    (MOUNT / RECEIPT).write_bytes(receipt)
    return int(result.get("status") != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
