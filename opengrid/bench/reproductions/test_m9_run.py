"""The full campaign passes the real SU2 dispatch boundary before any local or Azure submit.

Only scientific short readers, CAD/mesher operands and the final native calls are faked. The ordinary
typed simulation, deck generation, controller, job preparation, calibration authority and campaign screen run.
"""

import json
import shlex
from types import SimpleNamespace
from unittest.mock import Mock

import m9_run as m9
import numpy as np
import pytest
import yaml
from test_campaign_qualification import enroll, pin, put

pytest_plugins = ("test_campaign_qualification",)


class Submitted(BaseException):
    """Stop the manufactured ordinary driver at its native boundary."""


def tiny_study(root, case, monkeypatch, levels=(1.0,)):
    sid, kind, names = m9.MACHINES[case]
    remote = case == "rotor-37"
    settings = {"passage": kind, "fluid": "air", "blade_body": "blade", "processes": 1}
    settings.update(
        {
            "shroud_body": "casing",
            "blade_count": 36,
            "turbulence_model": "SA",
            "remote": "azure:eastus:Standard_HB368rs_v5",
        }
        if remote
        else {"pitch_mm": 57.5}
    )
    sim = m9.Simulation.model_validate(
        {
            "id": sid,
            "physics": "cfd_compressible",
            "solver": "su2",
            "settings": settings,
            "cases": sorted(names),
            "bodies": ["air", "blade", "casing"],
            "refinement": list(levels),
        }
    )
    cases = {
        name: m9.OperatingCase(
            id=name,
            values={
                "speedRpm": 1000.0,
                "inletTotalPressurePa": 102000.0,
                "inletTotalTemperatureK": 288.0,
                "outletStaticPressurePa": 101000.0,
            },
        )
        for name in names
    }
    if len(levels) > 1:
        for c in cases.values():
            c.values.pop("outletStaticPressurePa")
            c.values["massFlowKgs"] = 20.5
    body = root / "fixture-input"
    body.write_bytes(b"manufactured mesh source")

    def work(name):
        path = root / "foreground" / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    geom = SimpleNamespace(
        actx=SimpleNamespace(name=case),
        step=lambda _: body,
        previous_dir=lambda _: root / "previous",
        work_dir=work,
        joint_axis=lambda _: (np.zeros(3), np.array([0.0, 0.0, 1.0])),
    )
    su2 = m9.su2
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    monkeypatch.setattr(su2, "_local_cores", lambda: 2)
    monkeypatch.setattr(su2, "_boundary_position", lambda g, f, r, *a: 0.0 if r == "inlet" else 1.0)
    monkeypatch.setattr(su2, "_spin_joint", lambda g, b: SimpleNamespace(name="spins", child="blade"))
    monkeypatch.setattr(
        su2, "rotor_geometry", lambda *a, **kw: {"blade_count": 36, "axis": np.array([0.0, 0.0, 1.0])}
    )
    monkeypatch.setattr(su2, "rotor_provenance", lambda *a, **kw: {})
    monkeypatch.setattr(su2, "cascade_section", lambda *a: np.empty((0, 2)))
    monkeypatch.setattr(su2, "cascade_provenance", lambda *a: {})
    monkeypatch.setattr(su2, "opengrid_build", lambda: {"version": "unit", "sha256": pin("mesh build")})
    mesh = SimpleNamespace(cell_count=1, row=SimpleNamespace(cell_count=1))
    monkeypatch.setattr(
        su2, kind + "_mesh", lambda *a, **kw: (mesh, {"quality": {}, "passage": kind, "blade_rows": []})
    )

    def write(_, path):
        (path / "mesh.su2").write_bytes(b"manufactured mesh")
        return {"inlet": [0], "outlet": [1]}

    monkeypatch.setattr(su2, "write_" + kind, write)
    # No CAD/flow is requested; for this queue test the three independently visible decks are placeholders.
    monkeypatch.setattr(su2, "config", lambda v, m, s, g, *, warm, **kw: f"EXT_ITER= {10 if warm else 20}\n")
    monkeypatch.setattr(m9.runtime, "detect", lambda: "container")
    monkeypatch.setattr(m9.runtime, "has_image", lambda *a: True)
    monkeypatch.setattr(m9, "local_image", lambda *a: (pin("local image"), "linux/arm64", pin("local manifest")))
    image_pin = su2.REMOTE_IMAGE.split("@sha256:")[-1] if remote else pin("local image")
    return sim, cases, geom, image_pin


def screen_fixture(pilot, case, monkeypatch, levels=(1.0,), identities=None, configure_profiles=None):
    root, release, review = pilot
    sim, cases, geom, image = tiny_study(root, case, monkeypatch, levels)
    freeze = {
        "schema": 1,
        "files": {"src/opencad/sim/su2.py": m9.gate.sha(m9.ROOT / "src/opencad/sim/su2.py")},
        "identities": {} if identities is None else identities,
    }
    freeze["freeze_sha256"] = m9.fingerprint(freeze)
    path = root / "freeze.json"
    path.write_text(json.dumps(freeze))
    monkeypatch.setattr(m9, "PUBLIC_FREEZE", path)
    key, producer = m9.identity()
    machine = release["machines"][case]["production"]
    control = "moving-wall-step" if case == "rotor-37" else "blade-mach-ladder"
    arm = review["machines"][case][control]["repair"]["origins"]["candidate"]
    p = root / arm["return"]["path"]
    observed = json.loads(p.read_text())
    arm["return"] = put(
        root,
        p.name,
        {
            **observed,
            "observed_image": image,
            "native_platform": "linux/arm64" if case == "ls-89" else "linux/amd64",
        },
    )
    machine.update(
        freeze_sha256=key,
        issue_profiles=[
            {
                "producer_sha256": producer,
                "native_image": {
                    "control": control,
                    "origin": "candidate",
                    "record": "return",
                    "field": ["observed_image"],
                    "platform_field": ["native_platform"],
                },
                "fields": [
                    {"field": ["image_sha256"], "sha256": image},
                    {"field": ["simulation_sha256"], "sha256": m9.simulation_identity(sim, cases)},
                ],
            }
        ],
    )
    if configure_profiles:
        configure_profiles(machine["issue_profiles"])
    release_pin, log = enroll(root, release, review)
    monkeypatch.setattr(m9.runtime, "run", Mock(side_effect=Submitted))
    monkeypatch.setattr(m9.remote, "run_many", Mock(side_effect=Submitted))

    def ordinary(args, *, machine_continue):
        assert args[:4] == ["run", case, "--arm", "supplied-cad"]
        cmd = shlex.split(machine_continue)
        assert release_pin in cmd and cmd[-1] == "--continue" and cmd[2].endswith("/m9_run.py")
        result = m9.su2.run(sim, [], geom, cases)
        pytest.fail(f"Did not reach ordinary dispatch: {result}")

    monkeypatch.setattr(m9.truth_cli, "main", ordinary)
    return root, sim, cases, geom, release_pin, log, producer


def enroll_wave(root, log, release, case, owner, *, alter=None):
    """Independent fake coordinator visits actual prepared bytes after the ordinary driver emitted them."""
    rows = yaml.safe_load(log.read_text())
    seen = {r["campaign_short_issue"]["sha256"] for r in rows["entries"] if "campaign_short_issue" in r}
    for p in sorted((root / "receipts").glob("*.json")):
        if p.stem in seen:
            continue
        doc = m9.gate.json_record(p, p.stem)
        level = root / "foreground" / doc["simulation"] / ("level-" + doc["level"])
        assert doc["case"] == case and doc["producer_sha256"] == owner
        for rel, file in doc["files"].items():
            assert file["sha256"] == m9.gate.sha(level / rel)
        rows["entries"].append(
            {
                "campaign_short_issue": {
                    "release_sha256": release,
                    "case": case,
                    "sha256": p.stem,
                    "producer_sha256": owner,
                }
            }
        )
        if alter:
            (level / alter).write_bytes(b"changed after coordinator inspection")
    log.write_text(yaml.safe_dump(rows))


@pytest.mark.parametrize("case", m9.MACHINES)
@pytest.mark.parametrize("mode", ["pass", "missing", "changed"])
def test_actual_prepared_wave_at_native_boundary(pilot, monkeypatch, case, mode):
    root, _sim, _cases, _geom, release, log, owner = screen_fixture(pilot, case, monkeypatch)
    monkeypatch.setattr(
        m9.time,
        "sleep",
        lambda _: enroll_wave(
            root,
            log,
            release,
            case,
            owner,
            alter="peak/case.cfg"
            if case == "rotor-37" and mode == "changed"
            else "mesh.su2"
            if mode == "changed"
            else None,
        ),
    )
    if mode == "pass":
        with pytest.raises(Submitted):
            m9.launch(case, release, root / "receipts", 2, False)
    else:
        with pytest.raises(m9.Rejected) as rejected:
            m9.launch(case, release, root / "receipts", 0 if mode == "missing" else 2, False)
        assert rejected.value.code == 2 and ("no job submitted" in rejected.value.reason)
    assert m9.remote.run_many.call_count == (mode == "pass" and case == "rotor-37")
    assert m9.runtime.run.call_count == (mode == "pass" and case == "ls-89")
    assert m9.su2.M9_WAVE_ADMISSION.get() is None


@pytest.mark.parametrize("matches_mesh", [False, True])
def test_wave_requires_all_fields_from_one_native_image_profile(pilot, monkeypatch, matches_mesh):
    # The first profile covers this image and simulation but requires another mesh. The second
    # can match one field on this issue; it never enrolled the combined image and simulation.
    def crossed(profiles):
        profile, = profiles
        generic = {**profile, "fields": list(profile["fields"][:1])}
        mesh = pin("manufactured mesh" if matches_mesh else "other mesh")
        profile["fields"].append({"field": ["files", "mesh.su2", "sha256"], "sha256": mesh})
        profiles.append(generic)

    root, _, _, _, release, log, owner = screen_fixture(pilot, "ls-89", monkeypatch, configure_profiles=crossed)
    monkeypatch.setattr(m9.time, "sleep", lambda _: enroll_wave(root, log, release, "ls-89", owner))
    if matches_mesh:
        with pytest.raises(Submitted):
            m9.launch("ls-89", release, root / "receipts", 2, False)
        m9.runtime.run.assert_called_once()
        return
    with pytest.raises(m9.Rejected) as refused:
        m9.launch("ls-89", release, root / "receipts", 2, False)
    assert "qualified machine profile" in refused.value.reason
    m9.runtime.run.assert_not_called()
    m9.remote.run_many.assert_not_called()


def test_red_release_never_enters_truth_driver(pilot, monkeypatch):
    root, release, review = pilot
    data = review["machines"]["rotor-37"]["steady-restart-pair"]
    data["repair"]["files"] = {}
    key, _ = enroll(root, release, review)
    entered = Mock()
    monkeypatch.setattr(m9.truth_cli, "main", entered)
    with pytest.raises(m9.Rejected) as rejected:
        m9.launch("rotor-37", key, root / "receipts", 0, False)
    assert rejected.value.reason["controls"]["rotor-37/steady-restart-pair"]["repair"] == "unavailable"
    entered.assert_not_called()
    assert not (root / "receipts").exists()


@pytest.mark.parametrize("change", [None, "image", "provider", "order", "grid", "writer"])
def test_rotor_fourth_grid_binds_frozen_route_and_writer(pilot, monkeypatch, change):
    root, release, review = pilot
    case = "rotor-37"
    identities = {
        "edition_type": "case-scoped prospective execution and score",
        "scope": {"case": case, "simulation": "rotorRans", "arm": "supplied-cad", "backend": "build123d"},
        "route": {"image": m9.su2.REMOTE_IMAGE, "provider": "azure:eastus:Standard_HB368rs_v5",
                  "ranks": 368, "argv": ["bash", "/case/Allrun"]},
        "ordered_cases": sorted(m9.MACHINES[case][2]),
        "mesh_sequence": ["1", "0.8", "0.64", "0.512"],
    }
    if change == "image":
        identities["route"]["image"] = "su2@sha256:" + pin("frozen stock image")
    elif change == "provider":
        identities["route"]["provider"] = "azure:westus:Standard_HB368rs_v5"
    elif change == "order":
        identities["ordered_cases"].reverse()
    elif change == "grid":
        identities["mesh_sequence"].remove("0.512")
    elif change == "writer":
        # Both native occurrences independently authenticate: only the cross-check can catch the different ELF.
        other = pin("observed memory-only SU2 executable")
        machine = release["machines"][case]
        machine["production"]["components"]["memory-only"] = other
        machine["controls"]["first-write"]["repair"]["origins"]["candidate"]["component"] = "memory-only"
        witness = review["machines"][case]["first-write"]["repair"]["origins"]["candidate"]
        path = root / witness["return"]["path"]
        witness["return"] = put(root, path.name, {**json.loads(path.read_bytes()), "solver": other})

    root, _sim, _cases, _geometry, key, log, owner = screen_fixture(
        pilot, case, monkeypatch, levels=(0.512,), identities=identities,
    )
    monkeypatch.setattr(m9.time, "sleep", lambda _: enroll_wave(root, log, key, case, owner))
    if change is None:
        with pytest.raises(Submitted):
            m9.launch(case, key, root / "receipts", 2, False)
        m9.remote.run_many.assert_called_once()
    else:
        with pytest.raises(m9.Rejected) as rejected:
            m9.launch(case, key, root / "receipts", 2, False)
        expected = ("first-write" if change == "writer" else "case-scoped method")
        assert expected in rejected.value.reason
        assert not list((root / "receipts").glob("*.json"))
        m9.remote.run_many.assert_not_called()


@pytest.mark.parametrize(
    "change", ["unregistered", "machine", "image", "freeze", "profile", "missing-inlet", "wrong-platform"]
)
def test_misattributed_release_or_active_input_refuses(pilot, monkeypatch, change):
    root, sim, _cases, geom, key, _log, _owner = screen_fixture(pilot, "ls-89", monkeypatch)
    if change == "unregistered":
        key = pin("no collection")
    elif change == "machine":
        geom.actx.name = "rotor-37"
    elif change == "image":
        monkeypatch.setattr(
            m9, "local_image", lambda *a: (pin("retagged image"), "linux/arm64", pin("local manifest"))
        )
    elif change == "wrong-platform":
        monkeypatch.setattr(
            m9, "local_image", lambda *a: (pin("local image"), "linux/amd64", pin("different manifest"))
        )
    elif change == "freeze":
        # A different, correctly recomputing file still cannot replace the independently registered freeze.
        d = json.loads(m9.PUBLIC_FREEZE.read_text())
        d["identities"]["changed"] = True
        d["freeze_sha256"] = m9.fingerprint({k: d[k] for k in ("schema", "files", "identities")})
        m9.PUBLIC_FREEZE.write_text(json.dumps(d))
    elif change == "profile":
        sim.settings["iterations"] = 7
    else:
        monkeypatch.setattr(
            m9.su2, "config", lambda *a, **kw: "SPECIFIED_INLET_PROFILE= YES\nINLET_FILENAME= missing.dat\n"
        )
    rc = m9.main(["run", "ls-89", "--release-sha256", key, "--receipts", str(root / "receipts")])
    assert rc == 2
    assert not m9.runtime.run.called and not m9.remote.run_many.called


def test_second_actual_wave_cannot_use_coarse_approval(pilot, monkeypatch):
    root, sim, cases, _geom, key, log, owner = screen_fixture(
        pilot, "rotor-37", monkeypatch, levels=(1.0, 0.8, 0.64)
    )

    def healthy_coarse(jobs, hosts):
        assert len(jobs) == 1
        level = jobs[0]["case_dir"]
        for case in cases:
            (level / case / "done.json").write_text(json.dumps({"code": 0, "outlet_pressure": 101234.0}))
        return [{"code": 0}]

    monkeypatch.setattr(m9.remote, "run_many", Mock(side_effect=healthy_coarse))

    def collect_first_only(_):
        records = list((root / "receipts").glob("*.json"))
        if len(records) == 1:
            enroll_wave(root, log, key, "rotor-37", owner)
        else:
            # Accelerate the deadline without a loop or a real wait.
            monkeypatch.setattr(m9.time, "monotonic", lambda: 1.0e20)

    monkeypatch.setattr(m9.time, "sleep", collect_first_only)
    with pytest.raises(m9.Rejected, match="2"):
        m9.launch("rotor-37", key, root / "receipts", 2, False)
    assert m9.remote.run_many.call_count == 1
    records = [json.loads(p.read_text()) for p in (root / "receipts").glob("*.json")]
    assert len(records) == 3
    for doc in records:
        level = root / "foreground" / sim.id / ("level-" + doc["level"])
        if level != m9.remote.run_many.call_args.args[0][0]["case_dir"]:
            assert all(c["p_hint"] == 101234.0 for c in json.loads((level / "cases.json").read_bytes())["cases"])


def test_existing_unguarded_study_uses_same_backend(pilot, monkeypatch):
    root, sim, cases, geom, *_ = screen_fixture(pilot, "ls-89", monkeypatch)
    del geom.actx  # Ordinary callers never needed campaign context.
    with pytest.raises(Submitted):
        m9.su2.run(sim, [], geom, cases)
    assert m9.runtime.run.call_count == 1 and not (root / "receipts").exists()


def test_guarded_and_ordinary_machine_resume_strings(tmp_path, monkeypatch):
    # Run the genuine truth CLI selection, intercept its machine body before vaulting or doing any assembly.
    from opencad import worker
    from opencad.truth import runner

    m = SimpleNamespace(kind="machine", arms=[SimpleNamespace(id="supplied-cad")])
    (tmp_path / "manifest.yaml").write_text("fixture")
    from contextlib import nullcontext

    monkeypatch.setattr(runner, "case_lock", lambda *a: nullcontext())
    monkeypatch.setattr(runner, "vault_dirs", lambda *a: [])
    monkeypatch.setattr(runner, "live_holders", lambda *a: False)
    monkeypatch.setattr(m9.truth_cli, "case_dir", lambda *a: tmp_path)
    monkeypatch.setattr(m9.truth_cli, "load_manifest", lambda *a: m)
    seen = []
    monkeypatch.setattr(worker, "set_continue_cmd", seen.append)
    monkeypatch.setattr(m9.truth_machine, "run_machine", lambda *a, **kw: {"scorecard": {"verdict": "PASS"}})
    args = ["run", "ls-89", "--arm", "supplied-cad", "--backend", "build123d"]
    assert m9.truth_cli.main(args, machine_continue="guarded --continue") == 0
    assert m9.truth_cli.main(args) == 0
    assert seen[0] == "guarded --continue" and seen[1].startswith("python -m opencad.truth run ls-89")


def test_separate_registered_method_without_overwriting_official_freeze(pilot, monkeypatch):
    root, _, _, _, release, log, owner = screen_fixture(pilot, "ls-89", monkeypatch)
    candidate = m9.PUBLIC_FREEZE
    official = root / "historic-freeze.json"
    official.write_bytes(b'{"historic":"preserved"}')
    monkeypatch.setattr(m9, "PUBLIC_FREEZE", official)
    monkeypatch.setattr(m9.time, "sleep", lambda _: enroll_wave(root, log, release, "ls-89", owner))
    with pytest.raises(Submitted):
        m9.main(
            [
                "run",
                "ls-89",
                "--method-freeze",
                str(candidate),
                "--release-sha256",
                release,
                "--receipts",
                str(root / "receipts"),
                "--wait-seconds",
                "2",
            ]
        )
    assert m9.runtime.run.call_count == 1 and official.read_bytes() == b'{"historic":"preserved"}'


def test_real_short_failure_stays_a_named_refusal(pilot, monkeypatch):
    root, release, review = pilot
    key, _ = enroll(root, release, review)
    original = m9.gate.readers.run_control

    def short(template, args, cwd):
        result = original(template, args, cwd)
        if args["history"] == "ls-89-pressure-load-repair.json":
            result["status"] = "failed"
        return result

    monkeypatch.setattr(m9.gate.readers, "run_control", short)
    entered = Mock()
    monkeypatch.setattr(m9.truth_cli, "main", entered)
    with pytest.raises(m9.Rejected) as refusal:
        m9.launch("ls-89", key, root / "receipts", 0, False)
    assert (
        refusal.value.code == 1 and refusal.value.reason["controls"]["ls-89/pressure-load"]["repair"] == "failed"
    )
    entered.assert_not_called()


def test_locally_built_image_multiple_architectures_and_docker_override(monkeypatch):
    index, manifest = pin("index"), pin("arm manifest")
    arch = {"os": "linux", "architecture": "arm64"}
    variant = {"digest": "sha256:" + manifest, "platform": arch, "config": arch}
    apple = {"id": index, "configuration": {"descriptor": {"digest": "sha256:" + index}}, "variants": [variant]}
    assert m9.inspected_image([apple], "container") == (index, "linux/arm64", manifest)
    with pytest.raises(ValueError, match="multi-variant"):
        m9.inspected_image(
            {**apple, "variants": [variant, dict(variant, platform={"os": "linux", "architecture": "amd64"})]},
            "container",
        )
    docker = {"Os": "linux", "Architecture": "arm64", "Id": "sha256:" + manifest, "RepoDigests": []}
    monkeypatch.delenv("DOCKER_DEFAULT_PLATFORM", raising=False)
    assert m9.inspected_image([docker], "docker") == (manifest, "linux/arm64", manifest)
    monkeypatch.setenv("DOCKER_DEFAULT_PLATFORM", "linux/amd64")
    with pytest.raises(ValueError, match="platform"):
        m9.inspected_image([docker], "docker")


@pytest.mark.parametrize(
    ("case", "route"),
    [
        ("ls-89", "owner-missing"),
        ("rotor-37", "owner-admitted"),
        ("ls-89", "direct"),
        ("ls-89", "direct-force"),
        ("rotor-37", "direct-continue"),
    ],
)
def test_truth_machine_at_pending_native_wave(pilot, monkeypatch, capsys, case, route):
    from contextlib import nullcontext

    from opencad import telemetry
    from opencad.assembly import pipeline, simulate
    from opencad.truth import policy, runner

    # Enter the actual truth CLI, machine owner, evaluator, simulate.run and SU2's prepared submission.
    # No room, vault, CAD stage or backend outside this temporary fixture is touched.
    ordinary = m9.truth_cli.main
    root, sim, cases, geom, key, log, producer = screen_fixture(pilot, case, monkeypatch)
    monkeypatch.setattr(m9.truth_cli, "main", ordinary)
    manifest = SimpleNamespace(kind="machine", arms=[SimpleNamespace(id="supplied-cad", design=case, mode="analysis")])
    (root / "manifest.yaml").touch()
    (root / case).mkdir()
    (root / case / "assembly.yaml").touch()
    monkeypatch.setattr(runner, "case_lock", lambda *a: nullcontext())
    monkeypatch.setattr(runner, "vault_dirs", lambda *a: [])
    monkeypatch.setattr(runner, "live_holders", lambda *a: False)
    monkeypatch.setattr(m9.truth_cli, "case_dir", lambda *a: root)
    monkeypatch.setattr(m9.truth_cli, "load_manifest", lambda *a: manifest)
    monkeypatch.setattr(m9.truth_machine, "case_dir", lambda *a: root)
    monkeypatch.setattr(m9.truth_machine, "DESIGNS", root)
    monkeypatch.setattr(policy, "assert_holdout_access", lambda *a: None)

    class Vault:
        dst = root

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(m9.truth_machine, "Sequester", lambda *a: Vault())
    monkeypatch.setattr(
        m9.truth_machine, "score_machine", Mock(side_effect=AssertionError("refused native work scored"))
    )
    contract = SimpleNamespace(simulations=[sim], operating_cases=cases.values(), observables=[])
    ctx = SimpleNamespace(name=case, contract=contract, results_dir=root / "isolated")
    monkeypatch.setattr(simulate, "Geometry", lambda _: geom)
    monkeypatch.setattr(pipeline, "lifecycle", lambda *a, **kw: None)
    monkeypatch.setattr(telemetry, "record", lambda *a, **kw: None)
    monkeypatch.setattr(pipeline, "drive", lambda *a, **kw: pipeline.run_evaluator(ctx, "simulate"))
    if route == "owner-admitted":
        monkeypatch.setattr(m9.time, "sleep", lambda _: enroll_wave(root, log, key, case, producer))
        with pytest.raises(Submitted):
            m9.launch(case, key, root / "receipts", 2, False)
        m9.remote.run_many.assert_called_once()
    elif route == "owner-missing":
        with pytest.raises(m9.Rejected) as refusal:
            m9.launch(case, key, root / "receipts", 0, False)
        assert refusal.value.code == 2 and "Missing independent issue enrollment" in refusal.value.reason
        assert len(list((root / "receipts").glob("*.json"))) == 1
        m9.remote.run_many.assert_not_called()
    else:
        args = ["run", case, "--arm", "supplied-cad", "--backend", "build123d"]
        if route == "direct-continue":
            from concurrent.futures import ThreadPoolExecutor

            # A caller may resume on another thread. The fresh truth invocation installs its own intent.
            with ThreadPoolExecutor(max_workers=1) as pool:
                code = pool.submit(m9.truth_cli.main, [*args, "--continue"]).result()
        elif route == "direct-force":
            design = root / case / "assembly.yaml"
            design.write_bytes((m9.ROOT / "designs" / case / "assembly.yaml").read_bytes())
            existing = root / "results" / "build123d" / case / "simulate.json"
            existing.parent.mkdir(parents=True)
            existing.write_bytes(b"existing result")
            reset = Mock(side_effect=AssertionError("tried to delete an unqualified validation arm"))
            monkeypatch.setattr(m9.truth_machine, "_reset", reset)
            monkeypatch.setattr(pipeline, "drive", Mock(side_effect=AssertionError("unexpected rebuild")))
            code = m9.truth_cli.main([*args, "--force"])
            reset.assert_not_called()
            assert design.read_bytes() == (m9.ROOT / "designs" / case / "assembly.yaml").read_bytes()
            assert existing.read_bytes() == b"existing result"
        else:
            code = m9.truth_cli.main(args)
        assert code == 2
        assert f"m9_run.py run {case}" in capsys.readouterr().err
        m9.remote.run_many.assert_not_called()
        assert not (root / "receipts").exists()
    m9.runtime.run.assert_not_called()
    m9.truth_machine.score_machine.assert_not_called()
    assert m9.su2.M9_VALIDATION_CASE.get() is None


def test_pending_stage_validation_requires_its_issuer_only_on_public_opengrid_arm():
    su2 = m9.su2
    with su2.public_machine_validation("stage-35", "supplied-cad", "build123d"):
        with pytest.raises(su2.M9QualificationRequired) as rejected:
            su2.require_public_validation_owner("stageRans", "stage", opengrid_mesh=True)
        assert "stage35_admission.py issue --execute" in rejected.value.reason
        other_owner = su2.M9_WAVE_ADMISSION.set(SimpleNamespace(case="ls-89"))
        try:
            with pytest.raises(su2.M9QualificationRequired):
                su2.require_public_validation_owner("stageRans", "stage", opengrid_mesh=True)
        finally:
            su2.M9_WAVE_ADMISSION.reset(other_owner)
        su2.require_public_validation_owner("stageRans", "stage", opengrid_mesh=False)
        su2.require_public_validation_owner("otherStudy", "stage", opengrid_mesh=True)
        su2.require_public_validation_owner("stageRans", "cascade", opengrid_mesh=True)
    for case, arm, backend in (
        ("other", "supplied-cad", "build123d"),
        ("stage-35", "other", "build123d"),
        ("stage-35", "supplied-cad", "cadquery"),
    ):
        with su2.public_machine_validation(case, arm, backend):
            su2.require_public_validation_owner("stageRans", "stage", opengrid_mesh=True)


def test_validation_can_read_cached_cases_without_an_owner(tmp_path, monkeypatch):
    su2 = m9.su2
    sim, cases, geom, _ = tiny_study(tmp_path, "ls-89", monkeypatch)
    native = Mock(side_effect=Submitted)
    monkeypatch.setattr(m9.runtime, "run", native)
    with pytest.raises(Submitted):
        su2.run(sim, [], geom, cases)
    native.reset_mock()
    level = tmp_path / "foreground" / sim.id / "level-1"
    for name in cases:
        directory = level / name
        key = json.loads((directory / "started.json").read_text())["hash"]
        (directory / "result.json").write_text(json.dumps({"hash": key, "iterations": 8000}))
    with su2.public_machine_validation("ls-89", "supplied-cad", "build123d"):
        su2.run(sim, [], geom, cases)
    native.assert_not_called()


@pytest.mark.parametrize("method", ["staged", "absent", "unrelated", "legacy-stage", "invalid-draft"])
def test_force_intercepts_reset_only_for_recognized_open_grid_method(tmp_path, monkeypatch, method):
    from opencad.backends import registry
    from opencad.truth import policy

    case = "stage-35"
    dest = tmp_path / (".staging-" + case if method in ("staged", "invalid-draft") else case) / "assembly.yaml"
    dest.parent.mkdir()
    if method != "absent":
        contract = yaml.safe_load((m9.ROOT / "designs" / case / "assembly.yaml").read_bytes())
        if method == "unrelated":
            contract["simulations"][0]["id"] = "differentStudy"
            for observable in contract["observables"]:
                if observable.get("simulation") == "stageRans":
                    observable["simulation"] = "differentStudy"
        if method == "legacy-stage":
            contract["simulations"][0]["settings"]["mesher"] = "legacy"
        dest.write_text("parts: [" if method == "invalid-draft" else yaml.safe_dump(contract))
    monkeypatch.setattr(m9.truth_machine, "DESIGNS", tmp_path)
    monkeypatch.setattr(registry, "current_id", lambda: "build123d")
    monkeypatch.setattr(policy, "assert_holdout_access", lambda *a: None)
    reset = Mock(side_effect=AssertionError("reached requested reset"))
    monkeypatch.setattr(m9.truth_machine, "_reset", reset)
    arm = SimpleNamespace(id="supplied-cad", design=case, mode="analysis")
    manifest = SimpleNamespace(arms=[arm])
    if method == "staged":
        with pytest.raises(m9.su2.M9QualificationRequired):
            m9.truth_machine.run_machine(case, manifest, arm.id, force=True)
        reset.assert_not_called()
    else:
        with pytest.raises(AssertionError, match="reached requested reset"):
            m9.truth_machine.run_machine(case, manifest, arm.id, force=True)
        reset.assert_called_once_with(case, "build123d")
    assert m9.su2.M9_VALIDATION_CASE.get() is None


def test_qualified_owner_can_reach_requested_force_reset(pilot, monkeypatch):
    from opencad.backends import registry
    from opencad.truth import policy

    case = "ls-89"
    root, _, _, _, release, _, _ = screen_fixture(pilot, case, monkeypatch)
    design = root / case / "assembly.yaml"
    design.parent.mkdir()
    design.write_bytes((m9.ROOT / "designs" / case / "assembly.yaml").read_bytes())
    monkeypatch.setattr(m9.truth_machine, "DESIGNS", root)
    monkeypatch.setattr(registry, "current_id", lambda: "build123d")
    monkeypatch.setattr(policy, "assert_holdout_access", lambda *a: None)
    reset = Mock(side_effect=AssertionError("reached qualified reset"))
    monkeypatch.setattr(m9.truth_machine, "_reset", reset)
    arm = SimpleNamespace(id="supplied-cad", design=case, mode="analysis")

    def request_force(args, *, machine_continue):
        assert m9.su2.M9_WAVE_ADMISSION.get() is not None
        return m9.truth_machine.run_machine(case, SimpleNamespace(arms=[arm]), arm.id, force=True)

    monkeypatch.setattr(m9.truth_cli, "main", request_force)
    with pytest.raises(AssertionError, match="reached qualified reset"):
        m9.launch(case, release, root / "receipts", 0, False)
    reset.assert_called_once_with(case, "build123d")
    assert design.is_file() and m9.su2.M9_WAVE_ADMISSION.get() is None
