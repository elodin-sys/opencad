//! Ring tests of the `OH` template: concentric layers on a circle, positive corner fans on a
//! square-ended plate, a concave dent sharper than the ring is thick, a smooth NACA-class section,
//! the fail-closed throat check with the admissible thickness, and the re-entrant wedge of the
//! stored Stage 35 rotor tip section.

mod common;

use std::f64::consts::PI;

use common::{fixture_dir, opengrid_root, read_points, section};
use opengrid_geom::SyntheticCascade;
use opengrid_grid::conventional::ring::{FAIR_CURVATURE, MarchRule, RingPlan, march, march_with};
use opengrid_grid::conventional::section::ANALYTIC_SAMPLES_PER_SIDE;
use opengrid_grid::conventional::{OhError, OhParams, OhSection, SpacingLaw, build};
use opengrid_grid::elliptic::Termination;
use opengrid_grid::planar::{Point, norm};
use sha2::{Digest, Sha256};

/// The ungraded wall-node placement, unbridged ring march and plain passage (no corner grading,
/// no corner hand-off, no ring bridge) that these ring tests isolate.
fn spike() -> OhParams {
    OhParams {
        corner_grading: false,
        corner_handoff: false,
        ring_bridge: false,
        ..OhParams::default()
    }
}

/// SHA-256 of the little-endian binary64 data with NaN written as 0 (the spike's run hashes).
fn data_sha256(points: &[Point]) -> String {
    let mut hasher = Sha256::new();
    for p in points {
        for v in p {
            let v = if v.is_nan() { 0.0 } else { *v };
            hasher.update(v.to_le_bytes());
        }
    }
    hex::encode(hasher.finalize())
}

#[test]
fn circle_layers_are_concentric() {
    let n = 160;
    let radius = 0.05;
    let wall = (0..n)
        .map(|k| {
            let a = 2.0 * PI * k as f64 / n as f64;
            [radius * a.cos(), radius * a.sin()]
        })
        .collect::<Vec<_>>();
    let plan = RingPlan::new(2e-6, 1.18, 1.3e-3, None);
    let ring = march(&wall, &plan);
    let mut worst: f64 = 0.0;
    for l in 0..=plan.layers {
        for k in 0..n {
            let r = norm(ring.at(k, l));
            worst = worst.max((r - radius - plan.offsets_m[l]).abs());
        }
    }
    println!(
        "circle: {} layers, thickness {:.4e} m, radius error {worst:e} m, min SCJ {:.6}",
        plan.layers,
        plan.thickness_m,
        ring.min_scj()
    );
    assert!(worst <= 1e-16, "layers not concentric: {worst:e} m");
    assert!(ring.min_scj() > 0.999);
}

#[test]
fn square_ended_plate_corner_fans_are_positive() {
    let (length, thickness, spacing): (f64, f64, f64) = (0.1, 0.004, 0.001);
    let mut wall = Vec::new();
    let along = (length / spacing).round() as usize;
    let across = (thickness / spacing).round() as usize;
    for k in 0..along {
        wall.push([k as f64 * spacing, 0.0]);
    }
    for k in 0..across {
        wall.push([length, k as f64 * spacing]);
    }
    for k in 0..along {
        wall.push([length - k as f64 * spacing, thickness]);
    }
    for k in 0..across {
        wall.push([0.0, thickness - k as f64 * spacing]);
    }
    let plan = RingPlan::new(2e-6, 1.18, 1.5e-3, None);
    let ring = march(&wall, &plan);
    let min_scj = ring.min_scj();
    let outer = ring.outer();
    println!(
        "plate: {} wall nodes, {} layers, min SCJ {min_scj:.4}, corner column ends at {:?}",
        wall.len(),
        plan.layers,
        outer[0]
    );
    assert!(min_scj > 0.0, "a corner fan cell folded: {min_scj}");
    assert!(
        outer[0][0] < 0.0 && outer[0][1] < 0.0,
        "corner column must fan outward"
    );
}

/// A plate whose lower side has a Gaussian dent 1 mm deep (radius 1.1 mm at its bottom) resolved
/// at 0.2 mm, under a 10 mm ring: order 028's march focuses the dent's columns and inverts its
/// outer cells; the bridged march keeps every cell positive and the outer layer smooth at the first
/// passage spacing.
#[test]
fn a_concave_dent_sharper_than_the_ring_is_bridged() {
    let (length, height, centre, depth, width) = (0.1, 0.02, 0.05, 1e-3, 1.5e-3);
    let mut wall = Vec::new();
    let mut x: f64 = 0.0;
    while x < length - 1e-9 {
        wall.push([x, depth * (-((x - centre) / width).powi(2)).exp()]);
        x += if (x - centre).abs() < 0.01 {
            2e-4
        } else {
            1e-3
        };
    }
    let side = |a: [f64; 2], b: [f64; 2], n: usize| {
        (0..n)
            .map(move |k| {
                let t = k as f64 / n as f64;
                [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]
            })
            .collect::<Vec<_>>()
    };
    wall.extend(side([length, 0.0], [length, height], 20));
    wall.extend(side([length, height], [0.0, height], 100));
    wall.extend(side([0.0, height], [0.0, 0.0], 20));
    let plan = RingPlan::new(1e-5, 1.18, 1.5e-3, None);
    let first_spacing_m = plan.growth * plan.outer_layer_m;
    let smoothed = march(&wall, &plan);
    let bridged = march_with(&wall, &plan, MarchRule::Bridged { first_spacing_m });
    let outer = bridged.outer();
    let n = outer.len();
    let curvatures = (0..n)
        .map(|k| {
            let (a, b, c) = (outer[(k + n - 1) % n], outer[k], outer[(k + 1) % n]);
            let (u, v) = ([b[0] - a[0], b[1] - a[1]], [c[0] - b[0], c[1] - b[1]]);
            let turn = (u[0] * v[1] - u[1] * v[0])
                .atan2(u[0] * v[0] + u[1] * v[1])
                .abs();
            turn / (0.5 * (u[0].hypot(u[1]) + v[0].hypot(v[1])))
        })
        .collect::<Vec<_>>();
    let curvature = curvatures.iter().copied().fold(0.0, f64::max);
    println!(
        "dent: {} wall nodes, {} layers, thickness {:.2e} m; min SCJ order 028 {:.4}, bridged {:.4}; \
         bridged outer curvature x first spacing {:.4}",
        wall.len(),
        plan.layers,
        plan.thickness_m,
        smoothed.min_scj(),
        bridged.min_scj(),
        curvature * first_spacing_m
    );
    assert!(
        plan.thickness_m > 6.0 * width,
        "the ring is much thicker than the dent is wide"
    );
    assert!(
        smoothed.min_scj() <= 0.0,
        "order 028's march should fold over the dent"
    );
    assert!(
        bridged.min_scj() > 0.3,
        "bridged ring min SCJ {}",
        bridged.min_scj()
    );
    assert!(curvature * first_spacing_m <= FAIR_CURVATURE * (1.0 + 1e-9));
}

#[test]
fn smooth_naca_class_section_ring() {
    let text = std::fs::read_to_string(opengrid_root().join("cases/synthetic-cascade/case.json"))
        .expect("case");
    let case: SyntheticCascade = serde_json::from_str(&text).expect("synthetic case");
    let section = OhSection::from_synthetic(&case, ANALYTIC_SAMPLES_PER_SIDE).expect("section");
    assert!(section.closed_te);
    let law = SpacingLaw::relative(section.chord_m(), 1.0);
    let grid = build(&section, &law, &spike()).expect("build");
    let ring_scj = grid.ring.min_scj();
    println!(
        "syn-sharp: ring min SCJ {ring_scj:.10}, cells {}, {} Picard steps {:?}",
        grid.counts.cells, grid.solve.iterations, grid.solve.termination,
    );
    assert_eq!(
        data_sha256(&grid.wall_nodes.points),
        "c63ffe9f1ea48997fc32a2c02053ac67fd506b0fc4eb3de1842dc98777d34eb9",
        "wall nodes bitwise equal to the spike run"
    );
    assert_eq!(
        data_sha256(&grid.ring.points),
        "15adad358215adbdcf495327e94ab87fb7a8da9f9d8ee128dacdd3592ec682c4",
        "ring bitwise equal to the spike run"
    );
    println!(
        "syn-sharp passage initial {} (spike 1e78e45b…), plan {:?}, y_in {:e} y_out {:e}, last \
         step {:e}",
        data_sha256(&grid.passage_initial.points),
        grid.passage_initial.plan,
        grid.passage_initial.y_in_m,
        grid.passage_initial.y_out_m,
        grid.solve.step_history.last().expect("steps")
    );
    assert!(
        (ring_scj - 0.9899689350060729).abs() <= 1e-9,
        "spike ring SCJ 0.98997"
    );
    assert_eq!(grid.counts.cells, 14252);
    assert_eq!(grid.solve.iterations, 74);
    assert_eq!(grid.solve.termination, Termination::Converged);

    let parity = section_from("syn-finite");
    let ring_scj = parity.ring.min_scj();
    println!("syn-finite (NACA 0012, open TE): ring min SCJ {ring_scj:.10}");
    assert!(
        (ring_scj - 0.5719222770588758).abs() <= 1e-9,
        "spike ring SCJ 0.57192"
    );
}

fn section_from(id: &str) -> opengrid_grid::conventional::OhGrid {
    let section = section(id);
    let law = SpacingLaw::relative(section.chord_m(), 1.0);
    build(&section, &law, &spike()).expect("build")
}

#[test]
fn throat_check_fails_closed_with_the_admissible_thickness() {
    let section = section("bj-hub");
    let law = SpacingLaw::relative(section.chord_m(), 1.0);
    let params = OhParams {
        ring_outer_layer_m: Some(4.0 * law.core_m),
        ..spike()
    };
    let error = build(&section, &law, &params).expect_err("the forced ring must fail");
    println!("bj-hub forced ring: {error}");
    let OhError::ThroatClearance {
        ring_gap_m,
        wall_gap_m,
        clearance_m,
        location_m,
        planned_thickness_m,
        admissible_thickness_m,
    } = error
    else {
        panic!("expected a throat refusal, got {error:?}");
    };
    assert_eq!(ring_gap_m, 0.0, "outer layers cross");
    let (x_min, x_max) = section.axial_extent();
    let reach = planned_thickness_m;
    assert!(
        x_min - reach <= location_m[0] && location_m[0] <= x_max + reach,
        "{location_m:?}"
    );
    assert!((wall_gap_m - 0.01030376718993056).abs() <= 1e-12);
    assert!((clearance_m - 0.000941241306192127).abs() <= 1e-15);
    assert!((planned_thickness_m - 0.012355007982702056).abs() <= 1e-12);
    assert!((admissible_thickness_m - 0.004692527500800966).abs() <= 1e-12);
    assert!(admissible_thickness_m < planned_thickness_m);

    let default = build(&section, &law, &spike()).expect("default ring passes");
    assert!(default.throat.ok);
    assert!(default.throat.ring_gap_m >= default.throat.clearance_m);
    assert!(default.ring_plan.thickness_m < admissible_thickness_m);
}

#[test]
fn reentrant_wedge_stays_positive() {
    let dir = fixture_dir().join("s35r-tip-notch");
    let meta: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(dir.join("section.json")).expect("json"))
            .expect("section json");
    let (_, loop_m) = read_points(&dir.join("loop.npy"));
    let f = |key: &str| meta[key].as_f64().expect(key);
    let section = OhSection {
        loop_m,
        leading_edge: meta["leading_edge_index"].as_u64().expect("le") as usize,
        closed_te: false,
        pitch_m: f("pitch_m"),
        inlet_m: f("inlet_m"),
        outlet_m: f("outlet_m"),
        interior_stations_m: Vec::new(),
        analytic: None,
        meridian_breaks: Vec::new(),
        endwall_turns: [Vec::new(), Vec::new()],
        station_y_m: [None, None],
        span_eta: None,
    };
    assert_eq!(section.chord_m(), f("chord_m"));
    let law = SpacingLaw::relative(section.chord_m(), 1.0);
    let grid = build(&section, &law, &spike()).expect("build");
    let ring_scj = grid.ring.min_scj();
    println!(
        "s35r-tip notch: ring min SCJ {ring_scj:.10} (sin 4.05° = {:.4}), cells {}, {} Picard \
         steps ({} untangle) {:?}; passage initial {} (spike 42ceb7da…)",
        (4.05_f64).to_radians().sin(),
        grid.counts.cells,
        grid.solve.iterations,
        grid.solve.untangle_steps,
        grid.solve.termination,
        data_sha256(&grid.passage_initial.points)
    );
    assert_eq!(
        data_sha256(&grid.wall_nodes.points),
        "e964e08306a457f28a779389a613ac1414a4fea292622a04ea83b41fe91e2123",
        "wall nodes bitwise equal to the spike run"
    );
    assert_eq!(
        data_sha256(&grid.ring.points),
        "d509f6c56c40b014636334013fadd08ebfff6285a37d3608651211edc5a8a5c4",
        "ring bitwise equal to the spike run"
    );
    assert!(ring_scj > 0.0, "a wedge cell folded");
    assert!(
        (ring_scj - 0.07067202094870266).abs() <= 1e-9,
        "spike ring SCJ 0.07067"
    );
    assert_eq!(grid.counts.wall_nodes, 226);
    assert_eq!(grid.counts.cells, 13368);
    assert_eq!(grid.solve.iterations, 81);
    assert_eq!(grid.solve.untangle_steps, 1);
    assert_eq!(grid.solve.termination, Termination::Converged);
}
