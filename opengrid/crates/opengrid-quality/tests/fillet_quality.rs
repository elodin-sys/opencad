//! The quality of a ring a declared fillet thickened (FR-13, order 067 §6): the analytic annular
//! sector with a hub fillet between its planned ring and R3's cap, planned, built and audited under
//! each profile, holds every hard gate the plain sector holds.

#[path = "../../opengrid-grid/tests/common/mod.rs"]
mod common;

use std::path::Path;

use opengrid_geom::Clearance;
use opengrid_grid::conventional::RingPlan;
use opengrid_grid::stack::{self, RowMesh, StackParams, StackPlan};
use opengrid_io::StageLog;
use opengrid_quality::{QualityProfile, QualityVerdict, RowQualityReport, audit_row_mesh};
use opengrid_topo::{FilletSpec, MeshSpec};

const FACTOR: f64 = 0.5;

fn params(profile: QualityProfile, fillet: Option<FilletSpec>) -> StackParams {
    StackParams {
        profile,
        factor: FACTOR,
        fillet,
        ..StackParams::default()
    }
}

fn hub(radius: f64) -> Option<FilletSpec> {
    Some(FilletSpec {
        hub_radius_m: Some(radius),
        shroud_radius_m: None,
    })
}

/// The record's spec: the profile's LSRR S1 blade-row form (its targets and profile) carrying the
/// sector's factor and fillet.
fn record_spec(profile: QualityProfile, fillet: Option<FilletSpec>) -> MeshSpec {
    let name = match profile {
        QualityProfile::Su2 => "s1-su2-3d.json",
        QualityProfile::Openfoam => "s1-foam-3d.json",
    };
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../cases/lsrr")
        .join(name);
    let mut spec: MeshSpec = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    spec.refinement_factor = FACTOR;
    spec.row.as_mut().expect("the blade-row form").fillet = fillet;
    spec
}

fn audited(profile: QualityProfile, fillet: Option<FilletSpec>) -> (StackPlan, RowQualityReport) {
    let case = common::annular_sector(Clearance::None);
    let plan = stack::plan(case.clone(), &params(profile, fillet)).expect("plan");
    let (plan, mesh) = stack::build_capped(plan, true).expect("build");
    let row = RowMesh::new(&plan, mesh, &record_spec(profile, fillet));
    let audited = audit_row_mesh(row, &case, profile, &mut StageLog::default()).expect("audit");
    (plan, audited.quality)
}

#[test]
fn a_ring_thickened_for_a_fillet_holds_every_hard_gate_under_both_profiles() {
    for profile in [QualityProfile::Su2, QualityProfile::Openfoam] {
        let (plain, plain_quality) = audited(profile, None);
        assert_ne!(plain_quality.verdict, QualityVerdict::Fail, "{profile:?}");
        let law = plain.law;
        let uncapped = RingPlan::new(law.first_layer_m, law.growth, law.core_m / law.growth, None);
        let probe = stack::plan(
            common::annular_sector(Clearance::None),
            &params(profile, hub(1e-4)),
        )
        .expect("plan");
        let cap = probe.fillet[0].cap.cap_m();
        assert!(uncapped.thickness_m < 0.9 * cap, "{profile:?}");
        let radius = 0.5 * (uncapped.thickness_m + cap) - 2.0 * probe.fillet[0].first_layer_m;
        let (plan, quality) = audited(profile, hub(radius));
        assert!(plan.fillet[0].holds(), "{profile:?}: {:?}", plan.fillet[0]);
        assert!(
            plan.layout.counts.layers > plain.layout.counts.layers,
            "{profile:?}: the fillet added no ring layer"
        );
        let failed: Vec<_> = quality.hard_gates.iter().filter(|g| !g.passed).collect();
        assert!(failed.is_empty(), "{profile:?}: {failed:?}");
        assert_ne!(quality.verdict, QualityVerdict::Fail, "{profile:?}");
        assert_eq!(quality.periodic_mismatch_m, 0.0, "{profile:?}");
    }
}
