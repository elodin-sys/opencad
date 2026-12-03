//! D32 feasibility for the `openfoam` profile: an infeasible first layer is refused after the wall
//! plan and before any ring or passage coordinate, localized at the largest planned interval and
//! naming the smallest first layer and wall interval count that would pass; the S-foam first layer
//! (1.25 × the minimum) builds, and the recommendation it names passes.

mod common;

use common::section;
use opengrid_grid::conventional::{
    FirstLayer, OhError, OhParams, SpacingLaw, build, d32_bound, plan_wall,
};
use opengrid_topo::QualityProfile;

fn openfoam(first_layer: FirstLayer) -> OhParams {
    OhParams {
        profile: QualityProfile::Openfoam,
        first_layer,
        ..OhParams::default()
    }
}

#[test]
fn d32_refuses_an_infeasible_first_layer_with_a_passing_recommendation() {
    let section = section("syn-finite");
    let law = SpacingLaw::relative(section.chord_m(), 1.0);
    let error = build(&section, &law, &openfoam(FirstLayer::D32Margin(0.5 * 1.25)))
        .expect_err("halved S-foam first layer");
    println!("{error}");
    let OhError::D32Infeasible {
        planned_max_wall_spacing_m,
        location_m,
        bound_m,
        first_layer_m,
        min_first_layer_m,
        min_wall_intervals,
        current_wall_intervals,
    } = error
    else {
        panic!("expected a D32 refusal, got {error:?}");
    };
    assert!(planned_max_wall_spacing_m > bound_m);
    assert_eq!(bound_m, d32_bound(first_layer_m, law.growth));
    assert!(min_first_layer_m > first_layer_m);
    assert!(min_wall_intervals > current_wall_intervals);
    let (x_min, x_max) = section.axial_extent();
    assert!(x_min <= location_m[0] && location_m[0] <= x_max);
    let recommended = law.with_first_layer(min_first_layer_m * (1.0 + 1e-12));
    assert!(plan_wall(&section, &recommended, &openfoam(FirstLayer::Law)).is_ok());
    assert!(matches!(
        build(&section, &law, &openfoam(FirstLayer::Law)),
        Err(OhError::D32Infeasible { .. })
    ));
}

#[test]
fn d32_margin_first_layer_builds() {
    let section = section("syn-finite");
    let law = SpacingLaw::relative(section.chord_m(), 1.0);
    let grid = build(&section, &law, &openfoam(FirstLayer::D32Margin(1.25)))
        .expect("feasible S-foam build");
    let d32 = grid.d32.expect("openfoam records D32");
    println!(
        "S-foam: first layer {:e} m, planned {:e} m, bound {:e} m, {} cells",
        grid.law.first_layer_m, d32.planned_max_wall_spacing_m, d32.bound_m, grid.counts.cells
    );
    assert!(d32.feasible && d32.margin_m > 0.0);
    assert!((grid.law.first_layer_m / d32.min_first_layer_m - 1.25).abs() < 1e-12);
}
