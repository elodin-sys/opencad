"""Experimental measurement operators remain source-bound and solver-independent."""

import dataclasses
import json
import math
from pathlib import Path

import numpy as np
import pytest

from opencad.sim import measurement


def test_stage35_station_limits_are_inclusive_and_specific_to_each_measured_flux(tmp_path, monkeypatch):
    from opencad.sim import su2

    level = tmp_path / "results/build123d/stage-35/sim/stageRans/level-1"
    case = level / "peak"
    case.mkdir(parents=True)
    (level / "mesh.json").write_text('{"zones": [{"blade_count": 36}, {"blade_count": 46}]}')
    (case / "history.csv").write_text("sample\n0\n")
    flux = {"mass": 0.002, "total_enthalpy": 0.002, "axial_momentum": 0.001, "tangential_momentum": 0.0012}
    monkeypatch.setattr(su2, "stage_interface_balance", lambda *_: [flux])

    def audit():
        return json.loads(measurement.audit_stage_conservation(tmp_path).read_text())["rows"][0]

    assert audit()["release_ok"] is False  # Original results-only tree uses the common 0.1% limit.
    design = Path("designs/stage-35/assembly.yaml")
    (tmp_path / design.parent).mkdir(parents=True)
    (tmp_path / design).write_bytes((Path(__file__).resolve().parents[1] / design).read_bytes())
    row = audit()
    assert row["release_ok"] is True
    assert row["release_tolerances"] == flux
    for name, limit in row["release_tolerances"].items():
        flux[name] = math.nextafter(limit, math.inf)
        assert audit()["release_ok"] is False
        flux[name] = limit
    mass_override = su2.stage_interface_checks([flux], {"interface_mass_tolerance": 0.002})
    assert mass_override["mass"]["ok"] and not mass_override["total_enthalpy"]["ok"]
    energy_override = su2.stage_interface_checks([flux], {"interface_total_enthalpy_tolerance": 0.002})
    assert energy_override["total_enthalpy"]["ok"] and not energy_override["mass"]["ok"]
    assert not energy_override["tangential_momentum"]["ok"]


def test_operator_hash_is_stable_and_changes_only_with_its_declared_method():
    spec = measurement.ROTOR37_RAKE
    assert spec.hash == measurement.ROTOR37_RAKE.hash
    changed = dataclasses.replace(spec, circumferential_samples=11)
    assert changed.hash != spec.hash
    assert spec.record()["complete"] and not measurement.STAGE35_RAKE.record()["complete"]
    assert measurement.STAGE35_RAKE.record()["missing"]
    assert measurement.OPERATORS[f"{spec.id}@{spec.version}"] is spec


def test_midpoint_bounded_annuli_cover_the_whole_annulus_exactly():
    radii, areas, edges = measurement.annulus_areas((0.1, 0.5, 0.9), 0.2, 0.3)
    assert radii.tolist() == pytest.approx([0.21, 0.25, 0.29])
    assert areas.sum() == pytest.approx(math.pi * (0.3 ** 2 - 0.2 ** 2))
    assert edges[[0, -1]].tolist() == [0.2, 0.3]


def test_opposed_aperture_pressure_averages_footprints_then_equal_weights_pairs():
    samples = {
        "p2a": np.array([1.0, 3.0]),
        "p2b": np.array([4.0, 6.0]),
        "p3a": np.array([9.0, 11.0]),
        "p3b": np.array([12.0, 16.0]),
    }
    weights = {name: np.array([1.0, 3.0]) for name in samples}
    out = measurement.opposed_aperture_pressure(samples, weights)
    assert out["aperture_pressure_pa"] == pytest.approx({"p2a": 2.5, "p2b": 5.5, "p3a": 10.5, "p3b": 15.0})
    assert out["upstream_pressure_pa"] == 4.0
    assert out["downstream_pressure_pa"] == 12.75
    assert out["pressure_difference_pa"] == 8.75
    assert out["upstream_pair_spread_pa"] == 3.0
    assert out["downstream_pair_spread_pa"] == 4.5


@pytest.mark.parametrize(
    "samples, weights",
    [
        ({"p2a": [1], "p2b": [2], "p3a": [3]}, None),
        ({"p2a": [1], "p2b": [2], "p3a": [3], "p3b": [math.nan]}, None),
        ({"p2a": [1], "p2b": [2], "p3a": [3], "p3b": [4]}, {"p3b": [0]}),
    ],
)
def test_opposed_aperture_pressure_rejects_missing_invalid_or_zero_area(samples, weights):
    with pytest.raises(ValueError):
        measurement.opposed_aperture_pressure(samples, weights)


def test_signed_plane_operator_matches_turbine_fixture_with_reverse_flow():
    result = measurement.reduce_plane_flux(
        area_m2=np.array([0.01, 0.01]),
        density_kg_m3=np.array([1.2, 1.2]),
        velocity_m_s=np.array([[0.0, 3.0, 2.0], [0.0, -2.0, -1.0]]),
        pressure_pa=np.array([100.0, 80.0]),
        points_m=np.array([[0.04, 0.0, 0.0], [0.04, 0.0, 0.0]]),
        temperature_k=np.array([300.0, 300.0]),
        cp_j_kg_k=1005.0,
    )
    assert result["mass_flow_kg_s"] == pytest.approx({"net": 0.012, "forward": 0.024, "reverse": -0.012})
    assert result["volume_flow_m3_s"] == pytest.approx({"net": 0.01, "forward": 0.02, "reverse": -0.01})
    assert result["reverse_area_fraction"] == 0.5
    assert result["static_pressure_pa"] == pytest.approx({"forward": 100.0, "reverse": 80.0, "net": 120.0})
    assert result["total_pressure_pa"] == pytest.approx({"forward": 107.8, "reverse": 83.0, "net": 132.6})
    assert result["tangential_velocity_m_s"]["net"] == pytest.approx(8.0)
    assert result["angular_momentum_flux_nm"] == pytest.approx(0.00384)
    assert result["mechanical_energy_flux_w"] == pytest.approx(1.326)
    assert result["total_enthalpy_flux_w"] == pytest.approx(3618.126)


def test_plane_operator_near_zero_policy_retains_fluxes_but_nulls_bad_net_mean():
    result = measurement.reduce_plane_flux(
        area_m2=np.array([0.01, 0.01]),
        density_kg_m3=np.array([1.0, 1.0]),
        velocity_m_s=np.array([[0.0, 0.0, 1.0], [0.0, 0.0, -1.0]]),
        pressure_pa=np.array([100.0, 80.0]),
    )
    assert result["mass_flow_kg_s"]["net"] == 0.0
    assert result["static_pressure_pa"]["forward"] == 100.0
    assert result["static_pressure_pa"]["reverse"] == 80.0
    assert result["static_pressure_pa"]["net"] is None
    assert not result["net_mean_conditioned"]


def test_surface_traction_and_turbine_power_preserve_raw_signs():
    surface = measurement.reduce_surface_moment(
        points_m=np.array([[0.04, 0.0, 0.0]]),
        area_m2=np.array([0.005]),
        pressure_pa=np.array([100.0]),
        solid_to_fluid_normal=np.array([[0.0, -1.0, 0.0]]),
    )
    assert surface["force_n"] == pytest.approx([0.0, 0.5, 0.0])
    assert surface["moment_nm"] == pytest.approx([0.0, 0.0, 0.02])
    assert measurement.turbine_power(np.array([0.0, 0.0, 0.02]), np.array([0.0, 0.0, 100.0]))["extracted_power_w"] == 2.0
    assert measurement.turbine_power(np.array([0.0, 0.0, 0.02]), np.zeros(3))["extracted_power_w"] == 0.0


def test_rake_reduction_mass_averages_pitch_then_energy_averages_pressure_radially():
    spans = (0.1, 0.5, 0.9)
    shape = (3, 4)
    rho = np.ones(shape)
    va = np.full(shape, 100.0)
    p0 = np.repeat(np.array([[100_000.0], [120_000.0], [140_000.0]]), shape[1], axis=1)
    samples = {
        "rho": rho,
        "axial_velocity": va,
        "tangential_velocity": np.full(shape, 10.0),
        "radial_velocity": np.zeros(shape),
        "p0": p0,
        "t0": np.full(shape, 300.0),
    }
    out = measurement.reduce_rake(samples, spans, 0.2, 0.3)
    _, areas, _ = measurement.annulus_areas(spans, 0.2, 0.3)
    assert out["mass_flow_kgs"] == pytest.approx(100.0 * areas.sum())
    assert out["p0_pa"] == pytest.approx(measurement.energy_average(p0[:, 0], areas))
    assert out["t0_k"] == 300.0 and out["coverage"] == 1.0
    assert [row["span_pct"] for row in out["profile"]] == pytest.approx([10, 50, 90])


@pytest.mark.parametrize("uniform", [False, True])
def test_stage35_pressure_energy_average_in_both_directions_and_archived_rakes(uniform):
    # Use equivalent pressure powers with integer values so both sets of annular means are analytic.
    powers = np.ones((2, 3)) if uniform else np.array([[1., 2., 1.], [2., 2., 3.]])
    p_ref = 100_000.
    p = p_ref * powers ** 3.5
    samples = {"p0": p, "rho": np.ones_like(p), "axial_velocity": np.array([[1., 2., 1.], [3., 1., 2.]]),
               "tangential_velocity": np.zeros_like(p), "radial_velocity": np.zeros_like(p),
               "t0": np.full_like(p, 300.)}
    def read(spec):
        return measurement.reduce_rake(samples, (0.25, 0.75), 1., 2., operator=spec)

    # Annular walls are r=1, 1.5, 2. Their areas are 1.25π and 1.75π.
    ring_powers = (1., 1.) if uniform else (6 / 4, 14 / 6)
    expected_ring = p_ref * np.array(ring_powers) ** 3.5
    expected = p_ref * ((1.25 * 4 * ring_powers[0] + 1.75 * 6 * ring_powers[1]) / (1.25 * 4 + 1.75 * 6)) ** 3.5
    stage = read(measurement.STAGE35_RAKE)
    assert stage["p0_pa"] == pytest.approx(expected)
    finer_pitch = dataclasses.replace(measurement.STAGE35_RAKE, circumferential_samples=3)
    assert read(finer_pitch)["p0_pa"] == pytest.approx(expected)
    assert [row["p0_pa"] for row in stage["profile"]] == pytest.approx(expected_ring)
    legacy_ring = [(p[0, 0] + 2 * p[0, 1] + p[0, 2]) / 4, (3 * p[1, 0] + p[1, 1] + 2 * p[1, 2]) / 6]
    for spec in (None, measurement.STAGE35_RAKE_V1, measurement.STAGE35_RAKE_V2,
                 measurement.ROTOR37_RAKE_V1, measurement.ROTOR37_RAKE):
        old = read(spec)
        assert [row["p0_pa"] for row in old["profile"]] == pytest.approx(legacy_ring)
        if uniform:
            assert old["p0_pa"] == pytest.approx(expected)
        else:
            assert old["p0_pa"] > expected
        assert old["mass_flow_kgs"] == stage["mass_flow_kgs"] and old["t0_k"] == stage["t0_k"]
    for version, digest in ((1, "23c5c84036eb602fd1142e90c8886fce47074f485fd45ec94e7fdc1c042c26fc"),
                            (2, "afdacf2f534f411d1da76fbb582dee36d4867e79301eab2d397d1f0c673b8fb2")):
        assert measurement.OPERATORS[f"{measurement.STAGE35_RAKE.id}@{version}"].hash == digest


def test_stage35_peak_only_audit_uses_one_numerical_phase_and_preserves_prior_file(tmp_path, monkeypatch):
    import sys

    from opencad.sim import su2
    from opencad.sim.measurement import check_records as measurement_operator

    base = tmp_path / "results/build123d/stage-35"
    level = base / "sim/stageRans/level-1"
    for name in ("peak", "other"):
        (level / name).mkdir(parents=True)
        for z in range(2):
            (level / name / f"surface_flow_{z}.dat").write_text(f"synthetic zone {z}")
    (level / "mesh.json").write_text('{"zones":[{"blade_count":36},{"blade_count":46}]}')
    (level / "markers.json").write_text('{"inlet":[0],"outlet":[0]}')
    for z in range(2):
        np.save(level / f"points_{z}.npy", np.zeros((1, 3)))
    opened = []
    def surface(path):
        opened.append(path.parent.name)
        return int(path.stem[-1]), []
    def samples(zone, ids, spec, **_):
        vals = np.ones((9, 9))
        p = 100_000 * vals
        if zone:
            p[:, 3:] *= 2
        return {"p0": p, "rho": vals, "axial_velocity": vals, "tangential_velocity": 0*vals,
                "radial_velocity": 0*vals, "t0": (300 + zone*20)*vals}, 0.2, 0.3
    monkeypatch.setattr(su2, "read_tecplot_surface", surface)
    monkeypatch.setattr(su2, "_marker_points", lambda *_: [0])
    monkeypatch.setattr(su2, "plane_averages", lambda z, *_: {"mass_flow":1., "p0":100_000*(1+z/2), "t0":300+20*z})
    monkeypatch.setattr(measurement, "sample_annular_surface", samples)
    method = measurement.STAGE35_RAKE
    old = base / "measurement" / f"{method.id}.json"
    old.parent.mkdir()
    prior = json.dumps({"operator": measurement.STAGE35_RAKE_V2.record(), "rows": []})
    old.write_text(prior)
    prior_evidence = measurement_operator(base)
    monkeypatch.setattr(sys, "argv", ["measurement", "--stage35-peak-rake", "--repo-root", str(tmp_path)])
    assert measurement.main() == 0
    record = json.loads((base / "diagnostics" / "measurement" / f"{method.id}@3-peak.json").read_text())
    assert opened == ["peak", "peak"]
    assert old.read_text() == prior and measurement_operator(base) == prior_evidence
    assert record["operator"]["version"] == 3 and record["operator"]["complete"] is False
    assert record["operator"]["probe_sets"] == 2 and "offsets" in record["operator"]["missing"][0]
    row, = record["rows"]
    assert row["case"] == "peak" and row["rake"]["sampled_probe_sets"] == 1
    assert row["rake"]["total_pressure_ratio"] == pytest.approx(((1 + 2 * 2**(2/7)) / 3)**3.5)
    assert {Path(x).name for x in record["solution_files"]} == {
        "mesh.json", "markers.json", "points_0.npy", "points_1.npy", "surface_flow_0.dat", "surface_flow_1.dat"}

    archive = tmp_path / "archived-rake.json"
    old.rename(archive)
    assert measurement_operator(base)["reason"] == "no_operator_record"
    old.write_text(prior)
    opened.clear()
    full = measurement.audit_rotor(tmp_path, "stage-35", method, simulation="stageRans", stage=True)
    assert full == old and list(old.parent.glob("*.json")) == [full]
    assert sorted(opened) == ["other", "other", "peak", "peak"]
    current = json.loads(full.read_text())
    assert {row["case"] for row in current["rows"]} == {"peak", "other"}
    assert current["operator"]["hash"] == method.hash and archive.read_text() == prior
    reasons = measurement_operator(base)["detail"]
    assert len(reasons) == 1 and "offsets" in reasons[0]


def test_rotor_rake_binds_coordinates_that_select_the_measured_station(tmp_path):
    from opencad.sim.measurement import check_records as measurement_operator

    base = tmp_path / "results/build123d/rotor-37"
    level = base / "sim/rotorRans/level-1"
    case = level / "peak"
    case.mkdir(parents=True)
    (level / "mesh.json").write_text('{"blade_count":36}')
    (level / "markers.json").write_text('{"inlet":[0,1,2,3],"outlet":[4,5,6,7]}')
    points, rows = [], []
    # The surface contains an inlet and two possible downstream stations.
    for z, pressure, temperature in ((0, 100000, 300), (1, 150000, 340), (2, 180000, 360)):
        for r, theta in ((.2, -.08), (.3, -.08), (.3, .08), (.2, .08)):
            xyz = (r * math.cos(theta), r * math.sin(theta), z)
            points.append(xyz)
            rows.append(" ".join(map(str, (*xyz, 1, pressure, temperature, 0, 0, 20))))
    (case / "surface_flow.dat").write_text(
        'VARIABLES= "x","y","z","Density","Pressure","Temperature","Velocity_x","Velocity_y","Velocity_z"\n'
        'ZONE NODES= 12, ELEMENTS= 3, ZONETYPE=FEQUADRILATERAL\n'
        + "\n".join(rows) + "\n1 2 3 4\n5 6 7 8\n9 10 11 12\n"
    )
    coordinates = level / "points.npy"
    np.save(coordinates, points[:8])

    def audit():
        return json.loads(measurement.audit_rotor(
            tmp_path, "rotor-37", measurement.ROTOR37_RAKE, simulation="rotorRans"
        ).read_text())

    first = audit()
    assert measurement_operator(base)["value"]
    # Older v2 reports may have the right operator and flow hashes but no coordinate identity.
    report = base / "measurement" / f"{measurement.ROTOR37_RAKE.id}.json"
    stored = report.read_bytes()
    incomplete = json.loads(stored)
    del incomplete["solution_files"][str(coordinates)]
    report.write_text(json.dumps(incomplete))
    assert "missing station-coordinate binding" in measurement_operator(base)["detail"][0]
    report.write_bytes(stored)
    np.save(coordinates, points[:4] + points[8:])
    assert measurement_operator(base)["reason"] == "operator_not_exact"
    second = audit()
    assert measurement_operator(base)["value"]
    assert second["operator"] == first["operator"]
    assert second["reduction_key"] != first["reduction_key"]
    assert {path for path in first["solution_files"]
            if first["solution_files"][path] != second["solution_files"][path]} == {str(coordinates)}
    assert first["rows"][0]["rake"]["total_temperature_ratio"] < second["rows"][0]["rake"]["total_temperature_ratio"]


def test_rotor_audit_prefers_exact_interior_native_station_dual_report(tmp_path, monkeypatch):
    from opencad.sim import su2

    base = tmp_path / "results/build123d/rotor-37"
    level = base / "sim/rotorRans/level-1"
    case = level / "peak"
    case.mkdir(parents=True)
    (level / "mesh.json").write_text('{"blade_count":36}')
    (level / "markers.json").write_text('{"inlet":[0],"outlet":[1]}')
    np.save(level / "points.npy", np.zeros((2, 3)))
    interior = {
        "axis": [0, 0, 1],
        "origin_m": [0, 0, 0],
        "stations": [
            {"id": "station1", "plane_mm": -41.9, "nodes": [0], "faces": [[0, 0, 0, 0]]},
            {"id": "station4", "plane_mm": 106.7, "nodes": [1], "faces": [[1, 1, 1, 1]]},
        ],
    }
    (level / "interior-stations.json").write_text(json.dumps(interior))
    (case / "restart.dat").write_bytes(b"native restart")

    def report(points, restart, geometry, blades, _gas, **kwargs):
        assert len(points) == 2 and restart.name == "restart.dat" and geometry == interior and blades == 36
        assert kwargs["measurement_operator"] is measurement.ROTOR37_RAKE
        stations = [
            {"id": "station1", "plane_mm": -41.9, "mass_flow_kgs": 20.0, "p0_pa": 100000.0, "t0_k": 300.0},
            {"id": "station4", "plane_mm": 106.7, "mass_flow_kgs": 20.0, "p0_pa": 200000.0, "t0_k": 360.0},
        ]
        performance = {
            "inlet_id": "station1", "outlet_id": "station4",
            "mass_flow_in_kgs": 20.0, "mass_flow_out_kgs": 20.0,
            "total_pressure_ratio": 2.0, "total_temperature_ratio": 1.2, "isentropic_efficiency": 0.9,
        }
        return {
            "source": {"kind": "su2-native-conservative-restart", "sha256": "x"},
            "conservative": {"stations": stations, "performance": performance},
            "measurement": {"operator": measurement.ROTOR37_RAKE.record(), "stations": stations, "performance": performance},
        }

    monkeypatch.setattr(su2, "rotor_station_report", report)
    audit = json.loads(measurement.audit_rotor(
        tmp_path, "rotor-37", measurement.ROTOR37_RAKE, simulation="rotorRans"
    ).read_text())
    row, = audit["rows"]
    assert audit["operator"] == json.loads(json.dumps(measurement.ROTOR37_RAKE.record()))
    assert row["continuous"]["total_pressure_ratio"] == row["rake"]["total_pressure_ratio"] == 2.0
    assert row["continuous"]["stations"][0]["plane_mm"] == -41.9
    assert {Path(path).name for path in audit["solution_files"]} == {
        "mesh.json", "markers.json", "points.npy", "interior-stations.json", "restart.dat",
    }


def test_surface_sampler_recovers_an_axisymmetric_analytic_state():
    blade_count = 36
    pitch = 2 * math.pi / blade_count
    radii = np.linspace(0.2, 0.3, 21)
    theta = np.linspace(-pitch / 2, pitch / 2, 25)
    rr, tt = np.meshgrid(radii, theta, indexing="ij")
    xyz = np.column_stack([(rr * np.cos(tt)).ravel(), (rr * np.sin(tt)).ravel(), np.zeros(rr.size)])
    rho = 1.2 + 0.2 * rr.ravel()
    pressure = 95_000.0 + 1_000.0 * rr.ravel()
    temperature = 290.0 + 2.0 * rr.ravel()
    va, vt = 120.0 + 10.0 * rr.ravel(), 20.0 + rr.ravel()
    velocity = np.column_stack([
        -vt * np.sin(tt).ravel(),
        vt * np.cos(tt).ravel(),
        va,
    ])
    surf = {
        "x": xyz[:, 0], "y": xyz[:, 1], "z": xyz[:, 2],
        "Density": rho, "Pressure": pressure, "Temperature": temperature,
        "Velocity_x": velocity[:, 0], "Velocity_y": velocity[:, 1], "Velocity_z": velocity[:, 2],
    }
    sampled, hub, tip = measurement.sample_annular_surface(
        surf, np.arange(len(xyz)), measurement.ROTOR37_RAKE,
        axis=np.array([0.0, 0.0, 1.0]), origin=np.zeros(3), blade_count=blade_count,
    )
    assert (hub, tip) == pytest.approx((0.2, 0.3))
    target = hub + np.asarray(measurement.ROTOR37_SPANS) * (tip - hub)
    assert sampled["rho"].mean(axis=1) == pytest.approx(1.2 + 0.2 * target, rel=1e-7)
    assert sampled["axial_velocity"].mean(axis=1) == pytest.approx(120.0 + 10.0 * target, rel=1e-7)
    assert sampled["tangential_velocity"].mean(axis=1) == pytest.approx(20.0 + target, rel=1e-5)


@pytest.mark.parametrize("factor", [-1, 0, 1])
def test_rotational_images_of_a_skewed_annular_station_preserve_velocity(factor):
    # Different radii straddle opposite pitch boundaries. A single-axis or uniform axial
    # field alone would miss a copy of the Cartesian velocity into a neighboring passage.
    pitch = 2 * math.pi / 8
    rr, tt = np.meshgrid(np.linspace(0.2, 0.3, 13), np.linspace(-pitch / 2, pitch / 2, 33), indexing="ij")
    tt += 1.25 * pitch * (rr - 0.25) / 0.1
    axis = np.array([1.0, 2.0, 3.0]) / math.sqrt(14)
    u = np.array([-2.0, 1.0, 0.0]) / math.sqrt(5)
    v = np.cross(axis, u)
    origin = np.array([0.02, -0.03, 0.11])
    radial = np.cos(tt)[..., None] * u + np.sin(tt)[..., None] * v
    tangent = -np.sin(tt)[..., None] * u + np.cos(tt)[..., None] * v
    xyz = (origin + rr[..., None] * radial).reshape(-1, 3)
    velocity = (120.0 * axis + factor * (150.0 * tangent + 20.0 * radial)).reshape(-1, 3)
    surf = {name: xyz[:, i] for i, name in enumerate("xyz")}
    surf.update({f"Velocity_{name}": velocity[:, i] for i, name in enumerate("xyz")})
    surf.update(Density=np.ones(rr.size), Pressure=np.full(rr.size, 101325.0), Temperature=np.full(rr.size, 290.0))

    def sample(operator):
        return measurement.sample_annular_surface(
            surf, np.arange(rr.size), operator, axis=axis, origin=origin, blade_count=8
        )[0]

    corrected = sample(measurement.ROTOR37_RAKE)
    expected_t0 = 290.0 + (120.0**2 + factor**2 * (150.0**2 + 20.0**2)) / (2 * measurement.CP)
    assert corrected["radial_velocity"] == pytest.approx(factor * 20.0, abs=0.002)
    assert corrected["tangential_velocity"] == pytest.approx(factor * 150.0, abs=0.01)
    assert corrected["axial_velocity"] == pytest.approx(120.0, abs=1e-11)
    assert corrected["t0"] == pytest.approx(expected_t0, abs=0.002)

    archived = measurement.OPERATORS["nasa-rotor37-18-radius-rake@1"]
    assert archived.hash == "d02d25d3272a2b021e277f37a7347c4d50e36d4a2b1976b3b90a6e6c9a1644a2"
    original = sample(archived)
    if factor:
        assert np.max(np.abs(original["t0"] - expected_t0)) > 1.5
    else:
        np.testing.assert_allclose(original["t0"], corrected["t0"], rtol=0, atol=1e-12)


def test_ls89_converts_each_tap_before_averaging_and_two_pitch_sampler_is_periodic():
    p01 = 143_500.0
    pressure = np.array([90_000.0, 100_000.0])
    out = measurement.ls89_outlet_reduction(pressure, p01)
    assert out["tap_count"] == 2
    assert out["mean_of_local_mach"] != pytest.approx(out["mach_from_mean_pressure"])
    y = np.linspace(-0.03, 0.03, 21)
    surf = {
        "y": y,
        "Pressure": 100_000.0 + 1_000.0 * np.cos(2 * np.pi * (y - y.min()) / np.ptp(y)),
    }
    coordinate, taps = measurement.sample_ls89_two_pitch(surf, np.arange(len(y)))
    assert len(taps) == 22 and coordinate[-1] > y.max()
    assert taps[:11] == pytest.approx(taps[11:])


def test_stage_probe_sets_are_reduced_independently_then_averaged():
    base = {
        "mass_flow_kgs": 20.0, "p0_pa": 180_000.0, "t0_k": 350.0,
        "axial_velocity_ms": 100.0, "tangential_velocity_ms": 5.0, "radial_velocity_ms": 0.0,
        "coverage": 1.0,
        "profile": [{"span_pct": 50.0, "radius_m": 0.2, "annulus_area_m2": 0.01, "p0_pa": 180_000.0}],
    }
    other = {**base, "p0_pa": 182_000.0, "profile": [{**base["profile"][0], "p0_pa": 182_000.0}]}
    out = measurement.average_probe_sets([base, other])
    assert out["probe_sets"] == 2 and out["p0_pa"] == 181_000.0
    assert out["profile"][0]["p0_pa"] == 181_000.0


def test_corrected_conditions_and_total_to_total_performance():
    corrected = measurement.corrected_compressor_conditions(2.3, 44_000, 101_325, 288.15)
    assert corrected["corrected_mass_flow_kgs"] == pytest.approx(2.3)
    assert corrected["corrected_speed_rpm"] == pytest.approx(44_000)
    perf = measurement.compressor_performance(
        {"p0_pa": 101_325.0, "t0_k": 288.15},
        {"p0_pa": 2.3 * 101_325.0, "t0_k": 380.0},
    )
    assert perf["total_pressure_ratio"] == pytest.approx(2.3)
    assert 0 < perf["isentropic_efficiency"] < 1


def test_physical_stall_requires_rig_dynamics_and_never_uses_solver_failure():
    x = np.linspace(0, 8 * np.pi, 128)
    stable = measurement.physical_stall_classification(
        np.ones(128) * 2.0, 1 + 0.01 * np.sin(x), 1 + 0.01 * np.cos(x),
    )
    assert stable["classification"] == "stable" and stable["physical"]
    amp = np.r_[np.full(96, 0.01), np.linspace(0.05, 0.5, 32)]
    stalled = measurement.physical_stall_classification(
        np.linspace(2.0, 1.7, 128), 1 + amp * np.sin(x), 1 + amp * np.cos(x),
    )
    assert stalled["classification"] == "stalled" and stalled["physical"]
    failed = measurement.physical_stall_classification(
        np.ones(128), np.ones(128), np.ones(128), exit_code=1,
    )
    assert failed == {"classification": "solver_failure", "physical": False, "reason": "solver exit 1"}
