//! Fillet clearance (FR-13, order 067 §6) on the analytic annular sector: a fillet the planned ring
//! already clears leaves the stack bitwise unchanged, one above the planned ring but under R3's
//! cap adds ring layers, one above the cap is refused before any 3-D coordinate with the largest
//! radius that fits, and a casing fillet on a tip-gap blade is an invalid spec.

mod common;

use std::sync::OnceLock;

use opengrid_geom::Clearance;
use opengrid_grid::conventional::{RingPlan, fillet_floor};
use opengrid_grid::stack::{self, FilletEnd, StackError, StackMesh, StackParams, StackPlan};
use opengrid_topo::{FilletSpec, QualityProfile};

const ROW: &str = "analytic-annular-sector";

fn params(fillet: Option<FilletSpec>) -> StackParams {
    StackParams {
        profile: QualityProfile::Su2,
        factor: 0.5,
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

/// The sector without a fillet at factor ½, built once.
fn plain() -> &'static (StackPlan, StackMesh) {
    static ROW: OnceLock<(StackPlan, StackMesh)> = OnceLock::new();
    ROW.get_or_init(|| {
        let plan =
            stack::plan(common::annular_sector(Clearance::None), &params(None)).expect("plan");
        let mesh = stack::build(&plan).expect("build");
        (plan, mesh)
    })
}

/// Every built span within `radius` of `end` (at the blade's smallest height) carries a ring at
/// least `r_f + 2 h₁` thick; returns how many spans that is.
fn assert_clears(plan: &StackPlan, mesh: &StackMesh, end: FilletEnd, radius: f64) -> usize {
    let bound = fillet_floor(radius, plan.law.first_layer_m);
    let mut spans = 0;
    for span in &mesh.spans {
        let distance = match end {
            FilletEnd::Hub => span.eta,
            FilletEnd::Shroud => 1.0 - span.eta,
        } * plan.blade_height_min_m;
        if distance < radius {
            spans += 1;
            let thickness = span.grid.ring_plan.thickness_m;
            assert!(
                thickness >= bound * (1.0 - 1e-12),
                "span {}: ring {thickness:e} m under the bound {bound:e} m",
                span.eta
            );
        }
    }
    assert!(spans >= 1);
    spans
}

fn bitwise_equal(a: &StackMesh, b: &StackMesh) -> bool {
    a.cells == b.cells
        && a.points.len() == b.points.len()
        && a.points.iter().zip(&b.points).all(|(p, q)| {
            [p.x, p.y, p.z]
                .iter()
                .zip([q.x, q.y, q.z])
                .all(|(u, v)| u.to_bits() == v.to_bits())
        })
}

#[test]
fn a_fillet_the_planned_ring_clears_leaves_the_stack_bitwise_unchanged() {
    let (plain_plan, plain_mesh) = plain();
    assert!(plain_plan.fillet.is_empty());
    let radius = 1e-3;
    let fillet = FilletSpec {
        hub_radius_m: Some(radius),
        shroud_radius_m: Some(radius),
    };
    let plan = stack::plan(
        common::annular_sector(Clearance::None),
        &params(Some(fillet)),
    )
    .expect("plan");
    let ends: Vec<FilletEnd> = plan.fillet.iter().map(|c| c.end).collect();
    assert_eq!(ends, [FilletEnd::Hub, FilletEnd::Shroud]);
    for clearance in &plan.fillet {
        assert!(clearance.holds(), "{clearance:?}");
        assert_eq!(
            clearance.bound_m,
            radius + 2.0 * plan.law.first_layer_m,
            "r_f + 2 h₁"
        );
        assert!(
            clearance.spans >= 2,
            "the endwall span and those inside r_f"
        );
        assert!(clearance.admissible_radius_m() >= radius);
    }
    assert_eq!(plan.layout.counts, plain_plan.layout.counts);
    assert_eq!(plan.counts, plain_plan.counts);
    assert_eq!(plan.span_fractions, plain_plan.span_fractions);
    let mesh = stack::build(&plan).expect("build");
    assert!(bitwise_equal(&mesh, plain_mesh), "the mesh moved");
    let hub_spans = assert_clears(&plan, &mesh, FilletEnd::Hub, radius);
    let shroud_spans = assert_clears(&plan, &mesh, FilletEnd::Shroud, radius);
    assert_eq!(hub_spans, plan.fillet[0].spans);
    assert_eq!(shroud_spans, plan.fillet[1].spans);
}

#[test]
fn a_fillet_above_the_planned_ring_but_under_the_cap_adds_ring_layers() {
    let (plain_plan, _) = plain();
    let law = plain_plan.law;
    let uncapped = RingPlan::new(law.first_layer_m, law.growth, law.core_m / law.growth, None);
    // R3's cap at the thinnest hub span, from a fillet the plain ring clears.
    let probe =
        stack::plan(common::annular_sector(Clearance::None), &params(hub(1e-4))).expect("plan");
    let cap = probe.fillet[0].cap.cap_m();
    assert!(
        uncapped.thickness_m < 0.9 * cap,
        "the sector's ring must be uncapped at the hub: {uncapped:?} against {cap:e} m"
    );
    let bound = 0.5 * (uncapped.thickness_m + cap);
    let radius = bound - 2.0 * law.first_layer_m;
    let plan = stack::plan(
        common::annular_sector(Clearance::None),
        &params(hub(radius)),
    )
    .expect("plan");
    let clearance = plan.fillet[0];
    assert!(clearance.holds(), "{clearance:?}");
    assert!(plan.layout.counts.layers > plain_plan.layout.counts.layers);
    assert_eq!(clearance.ring_layers, plan.layout.counts.layers);
    assert!(plan.counts.cells > plain_plan.counts.cells);
    let mesh = stack::build(&plan).expect("build");
    assert_eq!(mesh.cells.len(), plan.counts.cells);
    assert!(mesh.volumes().iter().all(|v| *v > 0.0), "a folded cell");
    assert_eq!(mesh.periodic_mismatch_m(), 0.0);
    assert_clears(&plan, &mesh, FilletEnd::Hub, radius);
    // The added layers keep the first and the outer layer, so the ring's growth falls.
    let ring = &mesh.spans[0].grid.ring_plan;
    assert!((ring.offsets_m[1] - law.first_layer_m).abs() <= 1e-15);
    assert!(ring.growth < uncapped.growth);
}

#[test]
fn a_fillet_above_the_cap_is_refused_before_any_coordinate_with_the_radius_that_fits() {
    let radius = 0.05;
    let refusal = match stack::plan(
        common::annular_sector(Clearance::None),
        &params(hub(radius)),
    ) {
        Err(StackError::Fillet(refusal)) => refusal,
        Ok(plan) => panic!("not refused: {:?}", plan.fillet),
        Err(other) => panic!("{other}"),
    };
    let clearance = refusal.clearance;
    assert_eq!(refusal.row, ROW);
    assert_eq!(clearance.end, FilletEnd::Hub);
    assert!(!clearance.holds());
    assert!(clearance.cap.cap_m() < clearance.bound_m);
    // A fillet R3 cannot admit leaves the ring as R3 plans it.
    assert_eq!(clearance.ring_layers, plain().0.layout.counts.layers);
    assert!(clearance.thickness_m < clearance.bound_m);
    let message = refusal.to_string();
    for part in [
        format!("row {ROW}"),
        format!("the hub fillet of radius {radius:e} m"),
        format!("r_f + 2 h₁ = {:e} m", clearance.bound_m),
        format!("R3 caps it at {:e} m", clearance.cap.cap_m()),
    ] {
        assert!(message.contains(&part), "{part:?} not in {message}");
    }
    let fits = clearance.admissible_radius_m();
    assert!(fits > 0.0 && fits < radius);
    assert!(
        message.contains(&format!("at most {fits:e} m fits")),
        "{message}"
    );
    let plan = stack::plan(
        common::annular_sector(Clearance::None),
        &params(hub(fits * (1.0 - 1e-6))),
    )
    .expect("the recommended radius plans");
    assert!(plan.fillet[0].holds());
}

#[test]
fn a_casing_fillet_on_a_tip_gap_blade_is_an_invalid_spec() {
    let tip = Clearance::Tip { gap_m: 5e-4 };
    let casing = Some(FilletSpec {
        hub_radius_m: None,
        shroud_radius_m: Some(1e-3),
    });
    match stack::plan(common::annular_sector(tip.clone()), &params(casing)) {
        Err(StackError::Spec(message)) => {
            assert!(message.contains(&format!("row {ROW}")), "{message}");
            assert!(message.contains("shroud fillet"), "{message}");
        }
        Ok(_) => panic!("a casing fillet on a tip-gap blade planned"),
        Err(other) => panic!("{other}"),
    }
    let plan =
        stack::plan(common::annular_sector(tip), &params(hub(1e-3))).expect("a hub fillet plans");
    assert_eq!(plan.fillet.len(), 1);
    assert!(plan.fillet[0].holds());
}
