//! Corner hand-off (`OhParams::corner_handoff`, order 040): the same counts, hand-off spacings
//! within their bounds, and no adjacent-cell area step above 3 in the passage array or across
//! the hole edge on the reference sections, where LS-89 without it holds a 7:1 step.

mod common;

use common::{SECTIONS, section};
use opengrid_grid::conventional::{
    self, CornerHandoff, OhGrid, OhParams, SpacingLaw, build, passage::HANDOFF_RATIO,
};
use opengrid_grid::elliptic::Termination;
use opengrid_grid::planar::{Point, norm, sub};

fn area(corners: [Point; 4]) -> f64 {
    let mut twice = 0.0;
    for k in 0..4 {
        let (p, q) = (corners[k], corners[(k + 1) % 4]);
        twice += p[0] * q[1] - p[1] * q[0];
    }
    0.5 * twice
}

/// Largest larger-over-smaller area across every passage edge (periodic rows included) and every
/// hole-edge segment (the ring's outer cell against the passage cell beside it).
fn worst_adjacent_ratio(grid: &OhGrid) -> f64 {
    let lay = grid.passage_initial.plan.layout;
    let (imax, jmax) = (lay.i_max, lay.j_max);
    let x = |i: usize, j: usize| grid.passage_final[lay.index(i, j)];
    let hole =
        |i: usize, j: usize| (lay.i_a..lay.i_b).contains(&i) && (lay.j_a..lay.j_b).contains(&j);
    let cell = |i: usize, j: usize| area([x(i, j), x(i + 1, j), x(i + 1, j + 1), x(i, j + 1)]);
    let ratio = |a: f64, b: f64| a.max(b) / a.min(b);
    let mut worst: f64 = 1.0;
    for i in 0..imax {
        for j in 0..jmax {
            if hole(i, j) {
                continue;
            }
            if i + 1 < imax && !hole(i + 1, j) {
                worst = worst.max(ratio(cell(i, j), cell(i + 1, j)));
            }
            let up = (j + 1) % jmax;
            if !hole(i, up) {
                worst = worst.max(ratio(cell(i, j), cell(i, up)));
            }
        }
    }
    let ring = &grid.ring;
    let (layers, nw) = (ring.layers, ring.nodes);
    let outer = |k: usize| {
        area([
            ring.at(k % nw, layers - 1),
            ring.at(k % nw, layers),
            ring.at((k + 1) % nw, layers),
            ring.at((k + 1) % nw, layers - 1),
        ])
    };
    let (n_s, n_e, ia, ib, ja, jb) = (lay.n_s, lay.n_e, lay.i_a, lay.i_b, lay.j_a, lay.j_b);
    for m in 0..n_s {
        worst = worst.max(ratio(outer(m), cell(ia + m, ja - 1)));
        worst = worst.max(ratio(outer(n_s + n_e + m), cell(ib - m - 1, jb)));
    }
    for m in 0..n_e {
        worst = worst.max(ratio(outer(n_s + m), cell(ib, ja + m)));
        worst = worst.max(ratio(outer(2 * n_s + n_e + m), cell(ia - 1, jb - m - 1)));
    }
    worst
}

/// Every hand-off spacing is at most the first spacing and at most `HANDOFF_RATIO` times the
/// outer-layer interval it meets.
fn check_bounds(grid: &OhGrid, handoff: &CornerHandoff) {
    let lay = grid.passage_initial.plan.layout;
    let outer = grid.ring.outer();
    let nw = outer.len();
    let interval = |a: usize, b: usize| norm(sub(outer[b % nw], outer[a % nw]));
    let (p2, p3, p4) = (lay.n_s, lay.n_s + lay.n_e, 2 * lay.n_s + lay.n_e);
    let columns = [
        interval(nw - 1, nw),
        interval(p2, p2 + 1),
        interval(p3 - 1, p3),
        interval(p4, p4 + 1),
    ];
    let edges = [
        interval(0, 1),
        interval(p2 - 1, p2),
        interval(p3, p3 + 1),
        interval(p4 - 1, p4),
    ];
    assert_eq!(handoff.first_m, grid.passage_initial.plan.first_spacing_m);
    for (spacing, side) in handoff
        .column_m
        .iter()
        .zip(columns)
        .chain(handoff.edge_m.iter().zip(edges))
    {
        assert!(*spacing > 0.0 && *spacing <= handoff.first_m, "{handoff:?}");
        assert!(
            *spacing <= HANDOFF_RATIO * side * (1.0 + 1e-12),
            "{handoff:?}"
        );
    }
}

fn params(corner_handoff: bool) -> OhParams {
    OhParams {
        corner_handoff,
        ..OhParams::default()
    }
}

#[test]
fn corner_handoff_removes_the_corner_size_steps() {
    for id in SECTIONS {
        let section = section(id);
        let law = SpacingLaw::relative(section.chord_m(), 1.0);
        let today = build(&section, &law, &params(false)).expect("build");
        let handoff = build(&section, &law, &params(true)).expect("build with the hand-off");
        assert_eq!(
            handoff.counts, today.counts,
            "{id}: the hand-off changes no count"
        );
        assert_eq!(handoff.solve.termination, Termination::Converged, "{id}");
        assert!(
            today.ring.points == handoff.ring.points,
            "{id}: the ring is unchanged"
        );
        let ratio = worst_adjacent_ratio(&handoff);
        let before = worst_adjacent_ratio(&today);
        println!("{id}: worst adjacent area ratio {before:.3} → {ratio:.3}");
        assert!(
            ratio <= 3.0,
            "{id}: worst adjacent area ratio {ratio:.3} with the hand-off"
        );
        if id == "ls89" {
            assert!(
                before > 6.5,
                "ls89: the 7:1 step of order 035 (F-1) is gone without the switch"
            );
        }
    }
}

#[test]
fn corner_handoff_spacings_are_bounded() {
    for id in SECTIONS {
        let section = section(id);
        let law = SpacingLaw::relative(section.chord_m(), 1.0);
        let plan = conventional::plan(&section, &law, &params(true)).expect("plan");
        let handoff = plan.ring.handoff.expect("planned under the switch");
        let grid = build(&section, &law, &params(true)).expect("build");
        check_bounds(&grid, &handoff);
        let off = conventional::plan(&section, &law, &params(false)).expect("plan");
        assert!(off.ring.handoff.is_none(), "{id}");
    }
}
