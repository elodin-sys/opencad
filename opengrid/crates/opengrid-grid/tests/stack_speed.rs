//! Speed budget of the stacked row (NFR-3, order-044 brief): release, one thread, LSRR S1
//! S-foam-3d at factor 1 planned and built within the 60 s per 1.2 M cells budget, leaving the
//! audits and writers their share (measured at about 6.5 s per 1.2 M cells by order 044).

mod common;

use opengrid_geom::BladeRowSpec;
use opengrid_grid::stack::{self, StackParams};
use opengrid_topo::QualityProfile;

const BUDGET_S_PER_CELL: f64 = 60.0 / 1.2e6;
const AUDITS_AND_WRITERS_S_PER_CELL: f64 = 6.5 / 1.2e6;

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "the speed budget is judged on a release build"
)]
fn lsrr_s1_s_foam_plans_and_builds_within_the_budget() {
    let path = common::opengrid_root().join("cases/lsrr/s1.json");
    let spec = BladeRowSpec::from_json(&std::fs::read_to_string(path).unwrap()).unwrap();
    let params = StackParams {
        profile: QualityProfile::Openfoam,
        factor: 1.0,
        ..StackParams::default()
    };
    let start = std::time::Instant::now();
    let plan = stack::plan(spec, &params).expect("plan");
    let plan_s = start.elapsed().as_secs_f64();
    let start = std::time::Instant::now();
    let mesh = stack::build(&plan).expect("build");
    let build_s = start.elapsed().as_secs_f64();
    let cells = mesh.cells.len() as f64;
    let budget = (BUDGET_S_PER_CELL - AUDITS_AND_WRITERS_S_PER_CELL) * cells;
    println!(
        "LSRR S1 S-foam-3d f=1: {} cells, plan {plan_s:.2} s {:?}, build {build_s:.2} s {:?}; \
         {:.1} µs/cell generation; budget {budget:.1} s",
        mesh.cells.len(),
        plan.timings,
        mesh.timings,
        1e6 * build_s / cells
    );
    assert!(
        plan_s + build_s <= budget,
        "plan {plan_s:.2} s + build {build_s:.2} s over {budget:.1} s"
    );
}
