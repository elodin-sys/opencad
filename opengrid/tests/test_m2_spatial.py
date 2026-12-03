import os

import pytest

from opengrid.cad import verify_lsrr_source_fidelity, verify_qt6_fidelity


pytestmark = pytest.mark.skipif(
    os.environ.get("OPENGRID_RUN_M2_SPATIAL") != "1",
    reason="set OPENGRID_RUN_M2_SPATIAL=1 for the bounded direct-OCP spatial audit",
)


def test_all_five_lsrr_source_stations_reproduce_volume_i() -> None:
    report = verify_lsrr_source_fidelity()
    assert report["passed"], report
    assert report["source_to_surface"]["max_m"] <= 1.0e-6
    assert report["surface_to_source"]["max_m"] <= 1.0e-6


@pytest.mark.parametrize(
    "case",
    [
        "lsrr/s1",
        "rotor-37/rotor",
        "babyjet-t1/rotor",
        "stage-35/rotor",
        "stage-35/stator",
    ],
)
def test_49_span_sections_pass_direct_ocp_qt6(case: str) -> None:
    report = verify_qt6_fidelity(case)
    summary = {key: value for key, value in report.items() if key != "spans"}
    assert report["audit_span_count"] == report["span_count"] == 49
    assert report["stored_anchor_count"] < report["audit_span_count"]
    assert report["all_audit_spans_non_knot"]
    assert report["minimum_anchor_distance"] >= 1.0e-6
    assert report["passed"], summary
    if not case.startswith("stage-35/"):
        assert report["verdict_rule"] == "strict"
        assert report["strict_passed"]
        assert report["node_to_surface"]["max_m"] <= 1.0e-6
        assert report["surface_to_curve"]["max_m"] <= 1.0e-6
        return
    # D36 (ARCHITECTURE.md §10): strict outside the declared zones, the regularized reference inside them
    assert report["verdict_rule"] == "D36"
    assert "strict_passed" in report
    d36 = report["d36"]
    assert d36["outside"]["span_count"] + d36["inside"]["span_count"] == 49
    assert d36["outside"]["passed"] and d36["inside"]["passed"], summary
    assert d36["outside"]["node_to_surface_max_m"] <= 1.0e-6
    assert d36["outside"]["surface_to_curve_max_m"] <= 1.0e-6
    assert d36["inside"]["node_to_reference_max_m"] <= 1.0e-6
    assert d36["inside"]["reference_to_curve_max_m"] <= 1.0e-6
    for span in report["spans"]:
        assert span["d36_zone"] == span["authority_criterion"], span["span_fraction"]
        if not span["d36_zone"]:
            assert span["regularization_weight"] == 0.0, span["span_fraction"]
