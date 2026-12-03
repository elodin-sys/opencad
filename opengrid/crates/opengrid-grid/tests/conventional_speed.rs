//! Speed budget of the `OH` build (NFR-3, order-029 brief): release, one thread, the whole build
//! (every stage and the solve) within 5 s for every reference section at factor 1 and for the
//! synthetic finite-TE section at factor 2.

mod common;

use common::{SECTIONS, section};
use opengrid_grid::conventional::{OhParams, SpacingLaw, build};

const BUDGET_S: f64 = 5.0;

fn timed(id: &str, factor: f64) {
    let section = section(id);
    let law = SpacingLaw::relative(section.chord_m(), factor);
    let start = std::time::Instant::now();
    let grid = build(&section, &law, &OhParams::default()).expect("build");
    let wall = start.elapsed().as_secs_f64();
    println!(
        "{id} f={factor}: cells {} picard {} ({:?}), LU {} + {} refinement sweeps, total {wall:.3} s; \
         stages {:?}",
        grid.counts.cells,
        grid.solve.iterations,
        grid.solve.termination,
        grid.solve.factorizations,
        grid.solve.refinement_sweeps,
        grid.timings
    );
    assert!(
        wall <= BUDGET_S,
        "{id} f={factor}: {wall:.3} s over the {BUDGET_S} s budget"
    );
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "the speed budget is judged on a release build"
)]
fn speed_budget() {
    for id in SECTIONS {
        timed(id, 1.0);
    }
    timed("syn-finite", 2.0);
}
