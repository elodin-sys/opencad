"""D59 `independent_native_mesh`: the writer, the scorer's rerun (container faked), the verdict and the shadow wiring."""

import hashlib
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from opencad.truth import evidence, native_mesh, policy

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "cfd" / "validation-policy.yaml"
GIB = 1 << 30
PERIODIC = "( periodic1, periodic2, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0.0575, 0 )"
SU2_OK = "All volume elements are correctly oriented.\nMatched 3 points with a max distance of: 1.2e-17.\nExit Success (SU2_CFD)\n"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _su2_mesh(nelem: int = 2) -> str:
    return (f"NDIME= 2\nNELEM= {nelem}\n9 0 1 4 3 0\n9 1 2 5 4 1\nNPOIN= 6\n0 0 0\n1 0 1\n2 0 2\n0 1 3\n1 1 4\n2 1 5\n"
            "NMARK= 5\nMARKER_TAG= blade\nMARKER_ELEMS= 1\n3 0 1\nMARKER_TAG= inlet\nMARKER_ELEMS= 1\n3 0 3\n"
            "MARKER_TAG= outlet\nMARKER_ELEMS= 1\n3 2 5\nMARKER_TAG= periodic1\nMARKER_ELEMS= 1\n3 3 4\n"
            "MARKER_TAG= periodic2\nMARKER_ELEMS= 1\n3 1 2\n")


def _su2_level(root: Path, *, generator: str = "opengrid", native: bool = True, provenance_sha: str | None = None,
               manifest: bool = True, nelem: int = 2, mesh_name: str = "mesh.su2", case: str = "peak") -> Path:
    """A level as opencad.sim.su2 writes it (mesh, OpenGrid manifest, MeshProvenance) and one finished solve in it."""
    root.mkdir(parents=True, exist_ok=True)
    mesh = root / mesh_name
    mesh.write_text(_su2_mesh(nelem))
    if manifest:
        (root / "manifest.json").write_text(json.dumps({"verdict": {"profile": "su2", "verdict": "PASS"}, "native": None}))
    files = {mesh_name: provenance_sha or _sha(mesh)}
    if manifest:
        files["manifest.json"] = _sha(root / "manifest.json")
    (root / "provenance.json").write_text(json.dumps({"generator": generator, "version": "0.1.0", "topology": "OH",
                                                      "native_to_solver": native, "files": files, "cells": nelem, "points": 6}))
    solve = root / case
    solve.mkdir()
    (solve / "case.cfg").write_text(f"SOLVER= RANS\nMARKER_HEATFLUX= ( blade, 0.0 )\nMARKER_PERIODIC= {PERIODIC}\n"
                                    "MARKER_GILES= ( inlet, TOTAL_CONDITIONS_PT, 1, 1, 1, 0, 0, 1, 0, outlet, "
                                    "STATIC_PRESSURE_1D, 1, 0, 0, 0, 0, 1, 0 )\n"
                                    f"MESH_FILENAME= ../{mesh_name}\nMESH_FORMAT= SU2\nITER= 100\n")
    (solve / "done.json").write_text('{"code": 0}')
    return solve


class FakeRunner:
    def __init__(self, transcript: str = SU2_OK, digest: str = native_mesh.SU2_IMAGE.digests[0], exit_status: int = 0,
                 raises: str | None = None):
        self.transcript, self.digest, self.exit_status, self.raises = transcript, digest, exit_status, raises
        self.calls: list[dict] = []

    def __call__(self, image, case, shell, memory, timeout):
        files = {p.relative_to(case).as_posix(): p.read_bytes() for p in case.rglob("*") if p.is_file()}
        self.calls.append({"image": image, "files": files, "shell": shell, "memory": memory, "timeout": timeout})
        if self.raises:
            raise native_mesh.NativeMeshError(self.raises)
        return {"runtime": "fake", "digest": self.digest, "command": f"fake run {image.tag} {shell}", "exit_status": self.exit_status,
                "seconds": 0.1, "transcript": self.transcript + f"\n{native_mesh.PEAK}123456\n"}


def _ev(solve: Path, runner=None, **kw):
    return native_mesh.evidence(solve, runner=runner or FakeRunner(), scratch=solve.parent / "_scratch", machine=64 * GIB, **kw)


def _reasons(ev):
    return [r["reason"] for r in ev["reasons"]]


def test_every_clause_holding_gives_true_with_the_rerun_recorded(tmp_path):
    solve = _su2_level(tmp_path / "level-1")
    runner = FakeRunner()
    ev = _ev(solve, runner)
    assert ev["independent_native_mesh"] is True and ev["reasons"] == []
    assert ev["clauses"] == {"opengrid": True, "native": True, "hash": True, "rerun": True, "profile": True}
    rr = ev["rerun"]
    assert rr["status"] == "done" and rr["image"] == "opencad/su2:8.5.0-oc1" and rr["image_digest"] in native_mesh.SU2_IMAGE.digests
    assert rr["rehash"] == {"mesh.su2": _sha(tmp_path / "level-1" / "mesh.su2")}
    assert rr["memory"]["limit"] == "8g" and rr["memory"]["peak_bytes"] == 123456 and rr["check"]["periodic"][0]["matched_points"] == 3
    call = runner.calls[0]
    assert call["files"]["mesh.su2"] == (tmp_path / "level-1" / "mesh.su2").read_bytes()
    dry = call["files"]["native-dry-run.cfg"].decode()
    assert "ITER= 0" in dry and "MESH_FILENAME= mesh.su2" in dry and f"MARKER_PERIODIC= {PERIODIC}" in dry
    assert "MARKER_EULER= ( blade )" in dry and "MARKER_FAR= ( inlet, outlet )" in dry and "SOLVER= EULER" in dry
    assert not list((tmp_path / "level-1" / "_scratch").iterdir())  # the copies are removed


def test_the_mesh_comes_from_the_solvers_configuration_not_a_name_convention(tmp_path):
    solve = _su2_level(tmp_path / "level-1", mesh_name="grid-v2.su2")
    (solve / "mesh.su2").write_text("NDIME= 2\nNELEM= 99\n")  # a decoy the configuration does not name
    rec = native_mesh.record(solve)
    assert list(rec["mesh"]["files"]) == ["grid-v2.su2"] and rec["mesh"]["cells"] == 2
    assert rec["mesh"]["files"]["grid-v2.su2"]["resolved_from"] == ["case.cfg: MESH_FILENAME= ../grid-v2.su2"]


@pytest.mark.parametrize("kwargs, runner, reason", [
    ({"generator": "gmsh"}, None, "not_opengrid"),
    ({"native": False}, None, "converted"),
    ({"provenance_sha": "0" * 64}, None, "hash_mismatch"),
    ({}, FakeRunner(transcript="Exit Success (SU2_CFD)\n"), "profile_failed"),
    ({}, FakeRunner(raises="no_runtime: no Apple container or Docker runtime is running"), "rerun_missing"),
])
def test_each_clause_failing_alone_gives_false_with_its_reason(tmp_path, kwargs, runner, reason):
    ev = _ev(_su2_level(tmp_path / "level-1", **kwargs), runner)
    assert ev["independent_native_mesh"] is False and _reasons(ev) == [reason]
    assert sum(v is False for v in ev["clauses"].values()) == 1


def test_a_byte_flipped_copy_of_the_mesh_is_a_hash_mismatch_even_when_its_check_passes(tmp_path):
    solve = _su2_level(tmp_path / "level-1")
    copy = tmp_path / "flipped"
    shutil.copytree(tmp_path / "level-1", copy)
    mesh = copy / "mesh.su2"
    data = bytearray(mesh.read_bytes())
    i = data.index(b"1 1 4")
    data[i] = ord("2")
    mesh.write_bytes(bytes(data))
    ev = _ev(copy / solve.name)
    assert ev["rerun"]["passed"] and _reasons(ev) == ["hash_mismatch"]
    assert ev["provenance_match"]["mesh.su2"]["read_sha256"] == _sha(mesh) != ev["provenance_match"]["mesh.su2"]["provenance_sha256"]


def test_a_legacy_mesh_without_provenance_fails_every_provenance_clause(tmp_path):
    solve = _su2_level(tmp_path / "level-1", manifest=False)
    (tmp_path / "level-1" / "provenance.json").unlink()
    ev = _ev(solve)
    assert _reasons(ev) == ["not_opengrid", "converted", "hash_mismatch"]
    assert all(r["detail"] == "no MeshProvenance" for r in ev["reasons"]) and ev["rerun"]["passed"]


def test_opengrids_own_verdict_without_a_rerun_is_verdict_only(tmp_path):
    ev = _ev(_su2_level(tmp_path / "a"), run=False)
    assert ev["independent_native_mesh"] is False and _reasons(ev) == ["verdict_only"]
    assert ev["clauses"]["profile"] is None and "PASS under su2" in ev["reasons"][0]["detail"]
    bare = _ev(_su2_level(tmp_path / "b", manifest=False), run=False)
    assert _reasons(bare) == ["rerun_missing"]


def test_an_oversize_mesh_goes_remote_with_the_same_digest_or_is_rerun_missing(tmp_path):
    solve = _su2_level(tmp_path / "level-1", nelem=40_000_000)
    local = FakeRunner()
    ev = _ev(solve, local)
    assert not local.calls and _reasons(ev) == ["rerun_missing"] and "over_local_cap" in ev["reasons"][0]["detail"]
    assert ev["rerun"]["memory"]["gib"] == 93 and ev["rerun"]["memory"]["cap_gib"] == 48
    remote = FakeRunner()
    ev = _ev(solve, local, remote=remote)
    assert ev["independent_native_mesh"] and ev["rerun"]["location"] == "remote" and remote.calls[0]["memory"] == "93g"
    amd64 = FakeRunner(digest="sha256:62eecea38c9a53a311b27dd0ac96a2b3932e104ae971c960aad0b344a03b990a")
    assert _ev(solve, local, remote=amd64)["independent_native_mesh"]
    time_marcher = FakeRunner(digest="sha256:2dd43e0c2ad1424dea814a9509f1569b0b703c36e43569d962815cab142e8c9c")
    assert "image_digest_mismatch" in _ev(solve, local, remote=time_marcher)["reasons"][0]["detail"]
    wrong = FakeRunner(digest="sha256:" + "e" * 64)
    ev = _ev(solve, local, remote=wrong)
    assert _reasons(ev) == ["rerun_missing"] and "image_digest_mismatch" in ev["reasons"][0]["detail"]


def test_containers_follow_order_049s_law_between_the_floor_and_the_cap():
    assert native_mesh.container_memory("su2", 221_650, 64 * GIB)["gib"] == 8
    assert native_mesh.container_memory("su2", 3_567_000, 64 * GIB)["gib"] == 9
    assert native_mesh.container_memory("su2", 6_919_822, 64 * GIB)["gib"] == 17
    assert native_mesh.container_memory("openfoam", 6_919_822, 64 * GIB)["gib"] == 12
    big = native_mesh.container_memory("su2", 26_000_000, 64 * GIB)
    assert big["cap_gib"] == 48 and big["gib"] == 61 and big["over_local_cap"]


def _foam_case(root: Path, *, mount: Path | None = None, note: bool = True, owner: str = "0()\n",
               cells: int = 1) -> Path:
    poly = (mount or root / "constant" / "polyMesh")
    poly.mkdir(parents=True, exist_ok=True)
    (root / "constant" / "polyMesh").mkdir(parents=True, exist_ok=True)
    head = "FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class {cls};\n    {note}object {obj};\n}}\n"
    for obj, cls in (("points", "vectorField"), ("faces", "faceList"), ("owner", "labelList"), ("neighbour", "labelList"),
                     ("boundary", "polyBoundaryMesh")):
        text = 'note "nPoints:8 nCells:1 nFaces:6 nInternalFaces:0";\n    ' if obj == "owner" and note else ""
        (poly / obj).write_text(head.format(cls=cls, obj=obj, note=text) + (owner if obj == "owner" else "0()\n"))
    (root / "system").mkdir()
    (root / "system" / "controlDict").write_text("application simpleFoam;\n")
    (root / "log.simpleFoam").write_text("End\n")
    files = {f"constant/polyMesh/{p.name}": _sha(p) for p in poly.iterdir()}
    (root / "provenance.json").write_text(json.dumps({"generator": "opengrid", "version": "0.1.0", "topology": "OH",
                                                      "native_to_solver": True, "files": files, "cells": cells,
                                                      "points": 8}))
    return root


def test_an_owner_header_without_ncells_falls_back_to_the_provenance_then_the_owner_labels(tmp_path):
    owner = "// * * //\n\n5\n(\n0\n0\n1\n2\n2\n)\n\n// ***** //\n"
    case = _foam_case(tmp_path / "case", note=False, owner=owner, cells=7)
    rec = native_mesh.record(case)
    assert rec["mesh"]["cells"] == 7 and rec["mesh"]["cells_source"].startswith("MeshProvenance")
    (case / "constant" / "polyMesh" / "points").write_text("FoamFile\n{\n    object points;\n}\n1((0 0 0))\n")
    rec = native_mesh.record(case)
    assert not all(m["ok"] for m in rec["provenance_match"].values())
    assert rec["mesh"]["cells"] == 3 and rec["mesh"]["cells_source"].startswith("owner labels")
    (case / "provenance.json").unlink()
    assert native_mesh.record(case)["mesh"]["cells"] == 3
    binary = tmp_path / "owner"
    binary.write_bytes(b"FoamFile\n{\n    format binary;\n    arch \"LSB;label=32;scalar=64\";\n    object owner;\n}\n\n"
                       + b"4\n(" + np.array([0, 3, 3, 1], dtype="<i4").tobytes() + b")\n")
    assert native_mesh._owner_cells(binary) == 4
    noted = native_mesh.record(_foam_case(tmp_path / "noted", owner=owner, cells=7))
    assert noted["mesh"]["cells"] == 1 and noted["mesh"]["cells_source"] == "owner nCells note"


def test_remote_check_cache_tracks_the_selected_oracle_and_rejects_other_images(tmp_path, monkeypatch):
    from opencad.sim import remote

    case = _foam_case(tmp_path / "case")
    spec = "azure:eastus:Standard_HB368rs_v5"
    selected = "sha256:adbf625ac47ed81b34018602a6caeb4076bfacc2046b2f8cd36f82adb376946b"
    assert selected in native_mesh.OPENFOAM_IMAGE.digests
    ref = "opencfd/openfoam-default@" + selected
    active = {"digest": selected, "transcript": "Checking geometry...\nMesh OK.\n\nEnd\n"}
    submitted = []

    def submit(jobs, actual_spec):
        [job] = jobs
        assert actual_spec == spec and "cpus" not in job
        Path(job["log"]).write_text(active["transcript"])
        submitted.append(job["image"])
        return [{"code": 0, "digest": "opencfd/openfoam-default@" + active["digest"]}]

    monkeypatch.setattr(remote, "run_many", submit)
    cache = {}
    def check(oracle, machine=8 * GIB):
        return native_mesh.evidence(case, cache=cache, remote=oracle, machine=machine, scratch=tmp_path / "work")

    pinned = native_mesh.remote_runner(spec, ref)
    first = check(pinned)
    assert first["independent_native_mesh"] and first["rerun"]["image_digest"] == selected
    assert check(pinned)["rerun"]["reused_from"] == str(case)
    assert submitted == [ref]
    unknown = native_mesh.remote_runner(spec, "another/solver@sha256:" + "0" * 64)
    assert check(unknown)["rerun"]["reason"] == "image_digest_mismatch" and submitted == [ref]
    tag = native_mesh.remote_runner(spec, native_mesh.OPENFOAM_IMAGE.tag)
    assert check(tag)["independent_native_mesh"]
    active["digest"] = "sha256:" + "f" * 64
    assert check(tag)["rerun"]["reason"] == "image_digest_mismatch"
    assert len(submitted) == 3
    active["digest"] = selected
    active["transcript"] = "Failed 1 mesh checks.\n"
    assert not check(native_mesh.remote_runner(spec, ref))["independent_native_mesh"]
    local = FakeRunner(digest=native_mesh.OPENFOAM_IMAGE.digests[0], transcript="Mesh OK.\nEnd\n")
    verdict = native_mesh.evidence(case, cache=cache, runner=local, remote=pinned, machine=64*GIB, scratch=tmp_path/"work")
    assert verdict["rerun"]["location"] == "local" and len(local.calls) == 1


def test_openfoam_reruns_stock_checkmesh_and_needs_a_literal_mesh_ok(tmp_path):
    case = _foam_case(tmp_path / "case")
    ok = FakeRunner(transcript="Checking geometry...\nMesh OK.\n\nEnd\n", digest=native_mesh.OPENFOAM_IMAGE.digests[0])
    ev = _ev(case, ok)
    assert ev["independent_native_mesh"] and ev["solver"] == "openfoam" and ev["mesh"]["cells"] == 1
    assert "checkMesh -constant -allGeometry -allTopology" in ok.calls[0]["shell"]
    assert ok.calls[0]["files"]["system/controlDict"] == b"application simpleFoam;\n"
    failed = FakeRunner(transcript=" ***Zero or negative cell volume detected.\nFailed 1 mesh checks.\n",
                        digest=native_mesh.OPENFOAM_IMAGE.digests[0])
    ev = _ev(case, failed)
    assert _reasons(ev) == ["profile_failed"] and ev["rerun"]["check"]["failures"]
    mounted = _foam_case(tmp_path / "mounted", mount=tmp_path / "writer" / "polyMesh")
    with pytest.raises(native_mesh.NativeMeshError, match="bind mount"):
        native_mesh.record(mounted)
    ev = _ev(mounted, ok, mounts={"constant/polyMesh": tmp_path / "writer" / "polyMesh"})
    assert ev["independent_native_mesh"] and "bind mount" in ev["mesh"]["files"]["constant/polyMesh/owner"]["resolved_from"][0]


def test_an_unfinished_solve_is_refused(tmp_path):
    solve = _su2_level(tmp_path / "level-1")
    (solve / "done.json").unlink()
    with pytest.raises(native_mesh.NativeMeshError, match="not a finished"):
        native_mesh.record(solve)


def _card(**row):
    return {"case": "rotor-37", "arm": "supplied-cad", "backend": "build123d", "verdict": "FAIL",
            "checks": [{"required": True, "ok": True}],
            "performance": [{"id": "efficiencyPeak", "quantity": "isentropic_efficiency", "required": True, "status": "scored",
                             "resolved": True, "simulation": "rotorRans", "case": "peak", "prediction": 0.879,
                             "reference": 0.879, "u_meas": 0.005, **row}]}


@pytest.mark.parametrize("generator", ["opengrid", "gmsh"])
def test_the_shadow_lists_independent_native_mesh_only_when_its_evidence_is_false(tmp_path, generator):
    results = tmp_path / "results"
    _su2_level(results / "sim" / "rotorRans" / "level-1", generator=generator)
    _su2_level(results / "sim" / "rotorRans" / "level-0.8", nelem=3)
    card = _card()
    runner = FakeRunner()
    assembled = evidence.assemble(card, results, docs=tmp_path / "docs", repo=tmp_path, runner=runner,
                                  scratch=tmp_path / "scratch", machine=64 * GIB)
    key = assembled["keys"]["independent_native_mesh"]
    assert key["value"] is (generator == "opengrid") and len(assembled["native_mesh"]) == 2 and len(runner.calls) == 2
    card_path = tmp_path / "card.json"
    card_path.write_text(json.dumps(card))
    out = policy.write_shadow(card_path, POLICY, tmp_path / "shadow.json", evidence.flags(assembled),
                              evidence_record={"keys": assembled["keys"]})
    shadow = json.loads(out.read_text())
    assert ("independent_native_mesh" in shadow["confidence_release"]["blockers"]) is (generator != "opengrid")
    assert shadow["evidence"]["keys"]["independent_native_mesh"]["producer"].startswith("opencad.truth.native_mesh")
    assert {"independent_solver_converged", "method_freeze_hash", "untouched_benchmark_after_freeze"} <= set(
        shadow["confidence_release"]["blockers"])
    assert assembled["keys"]["independent_solver_converged"]["reason"] == "no_producer"
    if generator != "opengrid":
        assert key["reason"] == "not_opengrid" and list(key["detail"]) == ["sim/rotorRans/level-1/peak"]


def test_one_rerun_serves_every_solve_of_the_same_mesh(tmp_path):
    level = tmp_path / "results" / "sim" / "rotorRans" / "level-1"
    _su2_level(level)
    other = level / "nearstall"
    shutil.copytree(level / "peak", other)
    runner = FakeRunner()
    card = _card()
    card["performance"].append({**card["performance"][0], "id": "efficiencyStall", "case": "nearstall"})
    assembled = evidence.assemble(card, tmp_path / "results", docs=tmp_path, repo=tmp_path, runner=runner,
                                  scratch=tmp_path / "s", machine=64 * GIB)
    assert assembled["keys"]["independent_native_mesh"]["value"] and len(runner.calls) == 1
    assert assembled["native_mesh"][1]["rerun"]["reused_from"] == assembled["native_mesh"][0]["solve_dir"]


def test_release_key_producers_read_status_not_reference_values(tmp_path):
    held = evidence.required_resolved(_card(status="unresolved", resolved=False))
    assert not held["value"] and held["detail"] == ["efficiencyPeak: unresolved"]
    assert evidence.required_resolved(_card())["value"]
    assert evidence.measurement_operator(tmp_path)["reason"] == "no_operator_record"
    assert evidence.method_freeze(tmp_path, tmp_path)["reason"] == "no_freeze"
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "method-freeze.json").write_text(json.dumps({"frozen": False, "blockers": ["policy_adopted"]}))
    (docs / "holdout-registry.yaml").write_text("benchmarks:\n  rotor-67: {status: quarantined}\n")
    assert evidence.method_freeze(docs, tmp_path)["reason"] == "not_frozen"
    held = evidence.untouched_benchmark(docs, tmp_path)
    assert not held["value"] and held["detail"] == {"rotor-67": "quarantined"}
