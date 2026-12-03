//! Analytic validation of the elliptic solver kernel (D33): Cartesian invariance, second-order
//! convergence to a conformal polar grid, the periodic channel with a hole (the `OH` topology),
//! recovery from a folded start, sliding stations, and the C2 feedback holding a prescribed first
//! spacing at the hole boundary.

use opengrid_grid::conventional::PassageLayout;
use opengrid_grid::conventional::controls::C2Feedback;
use opengrid_grid::conventional::passage::coons;
use opengrid_grid::elliptic::{
    EllipticOptions, EllipticReport, NodeKind, StructuredGrid, Termination, solve,
};
use opengrid_grid::planar::{Point, norm, sub};

fn options(length_scale: f64, tolerance: f64) -> EllipticOptions {
    EllipticOptions {
        tolerance,
        length_scale,
        feedback_steps: 0,
        ..EllipticOptions::default()
    }
}

/// Fixed boundary, free interior, no wrap, every cell guarded.
fn boxed(ni: usize, nj: usize) -> StructuredGrid {
    let kinds = (0..ni * nj)
        .map(|k| {
            let (i, j) = (k / nj, k % nj);
            if i == 0 || j == 0 || i == ni - 1 || j == nj - 1 {
                NodeKind::Fixed
            } else {
                NodeKind::Free
            }
        })
        .collect();
    StructuredGrid {
        ni,
        nj,
        period: None,
        kinds,
        cell_mask: vec![true; (ni - 1) * (nj - 1)],
    }
}

fn run(grid: &StructuredGrid, points: &mut [Point], options: &EllipticOptions) -> EllipticReport {
    let mut phi = vec![0.0; points.len()];
    let mut psi = vec![0.0; points.len()];
    solve(grid, points, &mut phi, &mut psi, options, None).expect("solve")
}

/// Deterministic noise in [-0.5, 0.5).
fn noise(k: usize) -> f64 {
    let x = (k as f64 * 12.9898 + 78.233).sin() * 43758.5453;
    x - x.floor() - 0.5
}

fn cartesian(ni: usize, nj: usize, dx: f64, dy: f64) -> Vec<Point> {
    (0..ni * nj)
        .map(|k| [(k / nj) as f64 * dx, (k % nj) as f64 * dy])
        .collect()
}

fn max_error(a: &[Point], b: &[Point]) -> f64 {
    a.iter()
        .zip(b)
        .map(|(p, q)| norm(sub(*p, *q)))
        .fold(0.0, f64::max)
}

#[test]
fn cartesian_grid_stays_cartesian() {
    let (ni, nj, dx, dy) = (21, 11, 0.1, 0.05);
    let exact = cartesian(ni, nj, dx, dy);
    let grid = boxed(ni, nj);
    let mut points = exact.clone();
    let report = run(&grid, &mut points, &options(2.0, 1e-13));
    let error = max_error(&points, &exact);
    println!("cartesian start: {report:?} error {error:e}");
    assert_eq!(report.termination, Termination::Converged);
    assert!(
        error <= 1e-14,
        "Cartesian start moved by {error:e} m (coordinates up to 2 m)"
    );

    let mut perturbed = exact.clone();
    for (k, p) in perturbed.iter_mut().enumerate() {
        if grid.kinds[k] == NodeKind::Free {
            p[0] += 0.3 * dx * noise(2 * k);
            p[1] += 0.3 * dy * noise(2 * k + 1);
        }
    }
    let report = run(&grid, &mut perturbed, &options(2.0, 1e-14));
    let error = max_error(&perturbed, &exact);
    println!(
        "perturbed start: {} steps {:?}, error {error:e}",
        report.iterations, report.termination
    );
    assert_eq!(report.termination, Termination::Converged);
    assert!(
        error <= 1e-12,
        "perturbed start converged {error:e} m from Cartesian"
    );
}

/// Annular sector with log-spaced radial and uniform angular boundary nodes of equal logical
/// step (a conformal polar map, harmonic in both coordinates): the max nodal error of the
/// homogeneous solve against the polar grid.
fn polar_error(n: usize) -> (f64, EllipticReport) {
    let sector = 0.5;
    let step = sector / n as f64;
    let exact = |i: usize, j: usize| {
        let r = (step * i as f64).exp();
        let t = step * j as f64;
        [r * t.cos(), r * t.sin()]
    };
    let size = n + 1;
    let bottom = (0..size).map(|i| exact(i, 0)).collect::<Vec<_>>();
    let top = (0..size).map(|i| exact(i, n)).collect::<Vec<_>>();
    let left = (0..size).map(|j| exact(0, j)).collect::<Vec<_>>();
    let right = (0..size).map(|j| exact(n, j)).collect::<Vec<_>>();
    let start = coons(&bottom, &top, &left, &right);
    let mut points = start.concat();
    let grid = boxed(size, size);
    let report = run(&grid, &mut points, &options(sector.exp(), 1e-14));
    assert_eq!(report.termination, Termination::Converged, "n={n}");
    let reference = (0..size * size)
        .map(|k| exact(k / size, k % size))
        .collect::<Vec<_>>();
    (max_error(&points, &reference), report)
}

#[test]
fn polar_grid_converges_at_second_order() {
    let levels = [16, 32, 64];
    let results = levels.map(polar_error);
    let errors = [results[0].0, results[1].0, results[2].0];
    let orders = [
        (errors[0] / errors[1]).log2(),
        (errors[1] / errors[2]).log2(),
    ];
    for (n, (error, report)) in levels.iter().zip(&results) {
        println!(
            "polar n={n}: max error {error:e} m, {} Picard steps, {} LU",
            report.iterations, report.factorizations
        );
    }
    println!("observed orders {orders:?}");
    for order in orders {
        assert!(order > 1.9 && order < 2.1, "observed order {order}");
    }
}

/// The `OH` passage topology: a periodic channel (rows wrap by `τ`) with a hole whose boundary is
/// fixed, inlet and outlet columns fixed (or sliding).
struct Channel {
    layout: PassageLayout,
    h: f64,
    pitch: f64,
}

impl Channel {
    fn new() -> Self {
        let (n_in, n_s, n_out, n_lo, n_e) = (8, 16, 8, 6, 8);
        let layout = PassageLayout {
            n_s,
            n_e,
            n_in,
            n_out,
            n_lo,
            i_a: n_in,
            i_b: n_in + n_s,
            j_a: n_lo,
            j_b: n_lo + n_e,
            i_max: n_in + n_s + n_out,
            j_max: 2 * n_lo + n_e,
        };
        let h = 0.05;
        Self {
            layout,
            h,
            pitch: layout.j_max as f64 * h,
        }
    }

    fn grid(&self, stations: NodeKind) -> StructuredGrid {
        let lay = self.layout;
        let (ni, nj) = (lay.i_max + 1, lay.j_max);
        let mut kinds = vec![NodeKind::Free; ni * nj];
        for j in 0..nj {
            kinds[j] = stations;
            kinds[lay.i_max * nj + j] = stations;
        }
        for (i, j, _) in lay.hole_boundary() {
            kinds[i * nj + j] = NodeKind::Fixed;
        }
        let mut cell_mask = vec![true; lay.i_max * nj];
        for i in 0..ni {
            for j in 0..nj {
                if lay.in_hole_interior(i, j) {
                    kinds[i * nj + j] = NodeKind::Inactive;
                }
            }
        }
        for i in lay.i_a..lay.i_b {
            for j in lay.j_a..lay.j_b {
                cell_mask[i * nj + j] = false;
            }
        }
        StructuredGrid {
            ni,
            nj,
            period: Some([0.0, self.pitch]),
            kinds,
            cell_mask,
        }
    }

    /// Cartesian background with the hole boundary moved onto an ellipse through the hole's
    /// corner-adjacent nodes; the hole interior is NaN.
    fn start(&self, ellipse: bool) -> Vec<Point> {
        let lay = self.layout;
        let (ni, nj) = (lay.i_max + 1, lay.j_max);
        let mut points = cartesian(ni, nj, self.h, self.h);
        if ellipse {
            let centre = [
                0.5 * (lay.i_a + lay.i_b) as f64 * self.h,
                0.5 * (lay.j_a + lay.j_b) as f64 * self.h,
            ];
            let (a, b) = (0.5 * lay.n_s as f64 * self.h, 0.5 * lay.n_e as f64 * self.h);
            for (i, j, _) in lay.hole_boundary() {
                let p = points[i * nj + j];
                let d = [(p[0] - centre[0]) / a, (p[1] - centre[1]) / b];
                let r = d[0].hypot(d[1]);
                let scale = 0.5 * (1.0 + 1.0 / r);
                points[i * nj + j] = [centre[0] + a * d[0] * scale, centre[1] + b * d[1] * scale];
            }
        }
        for i in 0..ni {
            for j in 0..nj {
                if lay.in_hole_interior(i, j) {
                    points[i * nj + j] = [f64::NAN; 2];
                }
            }
        }
        points
    }
}

#[test]
fn periodic_channel_with_hole_converges_positive() {
    let channel = Channel::new();
    let lay = channel.layout;
    let grid = channel.grid(NodeKind::Fixed);
    let nj = lay.j_max;
    let mut points = channel.start(true);
    for i in 1..lay.i_max {
        let p = &mut points[i * nj];
        p[1] += 0.3 * channel.h * (std::f64::consts::PI * i as f64 / lay.i_max as f64).sin();
    }
    let initial_row0 = (0..=lay.i_max).map(|i| points[i * nj]).collect::<Vec<_>>();
    let report = run(&grid, &mut points, &options(channel.pitch, 1e-13));
    println!(
        "channel: {} steps {:?}, min SCJ {:.4} -> {:.4}",
        report.iterations,
        report.termination,
        report.initial_min_scj,
        report.min_scj_history.last().expect("history")
    );
    assert_eq!(report.termination, Termination::Converged);
    assert!(grid.min_cell_scj(&points) > 0.0);
    let moved = (0..=lay.i_max)
        .map(|i| norm(sub(points[i * nj], initial_row0[i])))
        .fold(0.0, f64::max);
    assert!(
        moved > 0.01 * channel.h,
        "the periodic line was not solved for"
    );
    let mismatch = (0..=lay.i_max)
        .map(|i| {
            let row0 = points[i * nj];
            let row_j = grid.point(&points, i, nj as isize);
            norm(sub(row_j, [row0[0], row0[1] + channel.pitch]))
        })
        .fold(0.0, f64::max);
    assert_eq!(mismatch, 0.0, "periodic mismatch");
}

#[test]
fn folded_start_recovers_through_untangling() {
    let (ni, nj, h) = (17, 17, 0.1);
    let exact = cartesian(ni, nj, h, h);
    let grid = boxed(ni, nj);
    let mut points = exact.clone();
    let centre = 8 * nj + 8;
    points[centre][0] += 1.6 * h;
    points[centre][1] += 1.3 * h;
    points[centre + 1][1] -= 1.2 * h;
    assert!(grid.min_cell_scj(&points) <= 0.0, "start must be folded");
    let report = run(&grid, &mut points, &options(1.6, 1e-14));
    println!(
        "folded: initial SCJ {:.3}, untangle {}, {} steps {:?}",
        report.initial_min_scj, report.untangle_steps, report.iterations, report.termination
    );
    assert!(report.untangle_steps >= 1);
    assert_eq!(report.termination, Termination::Converged);
    assert!(grid.min_cell_scj(&points) > 0.0);
    assert!(max_error(&points, &exact) <= 1e-12);
}

#[test]
fn sliding_stations_keep_their_line_and_converge() {
    let channel = Channel::new();
    let lay = channel.layout;
    let grid = channel.grid(NodeKind::SlidingY);
    let nj = lay.j_max;
    let mut points = channel.start(true);
    let x_out = lay.i_max as f64 * channel.h;
    for j in 0..nj {
        let t = j as f64 / nj as f64;
        let warp = 0.25 * channel.h * (2.0 * std::f64::consts::PI * t).sin();
        points[j][1] += warp;
        points[lay.i_max * nj + j][1] -= warp;
    }
    let report = run(&grid, &mut points, &options(channel.pitch, 1e-13));
    println!(
        "sliding: {} steps {:?}, LU {}",
        report.iterations, report.termination, report.factorizations
    );
    assert_eq!(report.termination, Termination::Converged);
    assert!(grid.min_cell_scj(&points) > 0.0);
    for j in 0..nj {
        assert_eq!(points[j][0], 0.0, "inlet node left its line");
        assert_eq!(
            points[lay.i_max * nj + j][0],
            x_out,
            "outlet node left its line"
        );
        let inlet = (points[j][1] - points[nj + j][1]).abs();
        let outlet = (points[lay.i_max * nj + j][1] - points[(lay.i_max - 1) * nj + j][1]).abs();
        assert!(
            inlet <= 1e-12 && outlet <= 1e-12,
            "y_ξ = 0 violated: {inlet:e} {outlet:e}"
        );
    }
}

#[test]
fn c2_feedback_holds_the_first_spacing() {
    let channel = Channel::new();
    let lay = channel.layout;
    let grid = channel.grid(NodeKind::Fixed);
    let (ni, nj) = (lay.i_max + 1, lay.j_max);
    let mut points = channel.start(false);
    let target = 0.6 * channel.h;
    let zeros = vec![0.0; ni * nj];
    let mut feedback = C2Feedback::new(lay, zeros.clone(), zeros.clone(), target);
    let mut callback = |x: &[Point], phi: &mut [f64], psi: &mut [f64]| {
        feedback.update(&grid, x, phi, psi);
    };
    let (mut phi, mut psi) = (zeros.clone(), zeros);
    let options = EllipticOptions {
        tolerance: 1e-13,
        length_scale: channel.pitch,
        ..EllipticOptions::default()
    };
    let report = solve(
        &grid,
        &mut points,
        &mut phi,
        &mut psi,
        &options,
        Some(&mut callback),
    )
    .expect("solve");
    assert_eq!(report.termination, Termination::Converged);
    assert_eq!(report.feedback_updates, 60);
    let at = |i: usize, j: usize| grid.point(&points, i, j as isize);
    let mut spacings = Vec::new();
    for m in 1..lay.n_s {
        let i = lay.i_a + m;
        spacings.push(norm(sub(at(i, lay.j_a - 1), at(i, lay.j_a))));
        spacings.push(norm(sub(at(i, lay.j_b + 1), at(i, lay.j_b))));
    }
    for n in 1..lay.n_e {
        let j = lay.j_a + n;
        spacings.push(norm(sub(at(lay.i_a - 1, j), at(lay.i_a, j))));
        spacings.push(norm(sub(at(lay.i_b + 1, j), at(lay.i_b, j))));
    }
    let worst = spacings
        .iter()
        .map(|d| (d / target - 1.0).abs())
        .fold(0.0, f64::max);
    println!(
        "C2: {} steps, first spacing / target in [{:.4}, {:.4}], worst deviation {:.2} %",
        report.iterations,
        spacings.iter().copied().fold(f64::INFINITY, f64::min) / target,
        spacings.iter().copied().fold(0.0, f64::max) / target,
        100.0 * worst
    );
    assert!(
        worst <= 0.05,
        "first spacing deviates {:.2} % from the target",
        100.0 * worst
    );
}
