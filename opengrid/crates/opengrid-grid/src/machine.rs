//! Rows composed into a machine (ARCHITECTURE.md §7.5; the construction, D69, and the station
//! rule, D72): each row's own station angles, the station datums of a sector, `replicate`, the snap of
//! the station nodes onto their planes, and the interface geometry (plane, radial extents, areas
//! and AMI weight sums by exact clipping in the station plane).
//!
//! A sector's interfaces cover themselves only if both rows' periodic lines meet each station at
//! one angle modulo each row's pitch. The machine therefore fixes that angle at every station of a
//! sector (`StationSpec::Explicit` angles): at an interface the datum `A`, at the machine's own
//! inlet and outlet the end datum, each row taking the representative `A + k α` nearest its own
//! mid-span angle so every span agrees. Copies then chain from the first interface's datum.

use std::f64::consts::PI;

use opengrid_geom::{Point3, sin_cos};
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::conventional::{initial_grid, plan_counts_with, plan_ring_with, plan_wall_with};
use crate::stack::layout::REFERENCE_SPAN;
use crate::stack::mesh::{PatchKind, StackPatch, pitch_angle};
use crate::stack::stream::SpanSection;
use crate::stack::{RowMesh, StackError, StackPlan, at_span};

/// AMI weight sums inside this band cover a face (opencad's `openfoam_sliding.ami_evidence`).
pub const AMI_WEIGHT_BAND: [f64; 2] = [0.945, 1.05];
/// Angle and radius bins of the weight-sum search (the clipping is exact; bins only prune).
const WEIGHT_BINS: [usize; 2] = [720, 64];

/// The angle of `p` about +z.
pub fn theta(p: Point3) -> f64 {
    p.y.atan2(p.x)
}

/// The distance of `p` from the z axis.
pub fn radius(p: Point3) -> f64 {
    p.x.hypot(p.y)
}

/// `x` wrapped into (−π, π].
pub fn wrap(x: f64) -> f64 {
    let y = (x + PI).rem_euclid(2.0 * PI) - PI;
    if y <= -PI { y + 2.0 * PI } else { y }
}

/// A rotation about +z by the angle whose sine and cosine are given; `z` is untouched, so a
/// station plane stays exactly planar.
#[inline]
fn rotate(p: Point3, sine: f64, cosine: f64) -> Point3 {
    Point3::new(p.x * cosine - p.y * sine, p.x * sine + p.y * cosine, p.z)
}

/// How the rows of a machine share the annulus.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum MachineKind {
    /// One passage per row with unequal pitches: circumferentially averaged interfaces (SU2's
    /// mixing plane).
    PitchChanging,
    /// Every row covers the same angle `Φ < 2π`; interface arcs coincide.
    Sector { angle_rad: f64 },
    /// Every row covers the annulus; the periodic faces disappear.
    FullAnnulus,
}

impl MachineKind {
    /// The kind of rows with these `(blade count, passages)`; any other combination is refused.
    pub fn of(rows: &[(u32, u32)]) -> Result<Self, String> {
        let Some(&(n0, p0)) = rows.first() else {
            return Err("a machine needs at least one row".to_string());
        };
        for (k, &(n, p)) in rows.iter().enumerate() {
            if p == 0 || p > n {
                return Err(format!(
                    "row {k}: {p} passages of a {n}-blade row (1 to the blade count)"
                ));
            }
        }
        let common = rows
            .iter()
            .all(|&(n, p)| u64::from(p) * u64::from(n0) == u64::from(p0) * u64::from(n));
        if common && p0 == n0 {
            Ok(Self::FullAnnulus)
        } else if common {
            Ok(Self::Sector {
                angle_rad: p0 as f64 * pitch_angle(n0),
            })
        } else if rows.iter().all(|&(_, p)| p == 1) {
            Ok(Self::PitchChanging)
        } else {
            Err(
                "rows must share one sector angle, all cover the annulus, or each have one \
                 passage (pitch-changing)"
                    .to_string(),
            )
        }
    }

    pub fn is_sector(&self) -> bool {
        matches!(self, Self::Sector { .. })
    }
}

/// Where a periodic line meets a station.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct StationNode {
    pub theta_rad: f64,
    pub r_m: f64,
}

impl StationNode {
    fn of(p: Point3) -> Self {
        Self {
            theta_rad: theta(p),
            r_m: radius(p),
        }
    }
}

/// The periodic line's own station nodes (inlet, outlet) at span `eta` of `plan`. The passage
/// places them before its solve, and the solve keeps fixed stations, so they are the built row's.
pub fn own_station_nodes(plan: &StackPlan, eta: f64) -> Result<[StationNode; 2], StackError> {
    let span = SpanSection::new(&plan.frame, eta).map_err(at_span(eta))?;
    let fixed = plan.layout.fixed_at(eta);
    let params = &plan.oh_params;
    let wall = plan_wall_with(&span.section, &plan.law, params, &fixed).map_err(at_span(eta))?;
    let ring = plan_ring_with(&span.section, &wall, params, &fixed).map_err(at_span(eta))?;
    let counts =
        plan_counts_with(&span.section, &wall, &ring, params, &fixed).map_err(at_span(eta))?;
    let initial = initial_grid(&span.section, &wall, &ring, &counts);
    let lay = initial.passage.plan.layout;
    let node =
        |i: usize| StationNode::of(span.map.inverse(initial.passage.points[lay.index(i, 0)]));
    Ok([node(0), node(lay.i_max)])
}

/// A row's own station nodes (where its periodic line meets each station when nothing fixes it)
/// at its probe spans, and at mid-span, which picks each datum's representative.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct OwnStations {
    pub probe_etas: Vec<f64>,
    pub inlet: Vec<StationNode>,
    pub outlet: Vec<StationNode>,
    pub mid_span: [StationNode; 2],
}

impl OwnStations {
    /// The own station nodes of `plan` (planned without station angles).
    pub fn of(plan: &StackPlan) -> Result<Self, StackError> {
        let probe_etas: Vec<f64> = plan.layout.probes.iter().map(|probe| probe.eta).collect();
        let (mut inlet, mut outlet) = (Vec::new(), Vec::new());
        for &eta in &probe_etas {
            let [a, b] = own_station_nodes(plan, eta)?;
            inlet.push(a);
            outlet.push(b);
        }
        Ok(Self {
            probe_etas,
            inlet,
            outlet,
            mid_span: own_station_nodes(plan, REFERENCE_SPAN)?,
        })
    }

    /// The probe nodes and the mid-span angle of the inlet (`false`) or outlet (`true`).
    pub fn side(&self, outlet: bool) -> (&[StationNode], f64) {
        if outlet {
            (&self.outlet, self.mid_span[1].theta_rad)
        } else {
            (&self.inlet, self.mid_span[0].theta_rad)
        }
    }
}

/// The representative of `datum` modulo `alpha` nearest `mid`.
pub fn representative(datum: f64, mid: f64, alpha: f64) -> f64 {
    let k = ((mid - datum) / alpha).round();
    datum + k * alpha
}

/// One row's side of a station: its pitch, its own probe nodes and its mid-span angle.
#[derive(Debug, Clone, Copy)]
pub struct StationSide<'a> {
    pub alpha: f64,
    pub nodes: &'a [StationNode],
    pub mid: f64,
}

impl StationSide<'_> {
    /// The largest tangential shift `r |A + k α − θ|` of this side at datum `A`.
    pub fn shift_m(&self, datum: f64) -> f64 {
        let target = representative(datum, self.mid, self.alpha);
        self.nodes
            .iter()
            .map(|node| (target - node.theta_rad).abs() * node.r_m)
            .fold(0.0, f64::max)
    }
}

/// The datum in `[0, 2π)` minimizing the largest tangential shift over every side (order 065
/// §3.3). Between two jumps of any side's representative the cost is the upper envelope of the
/// lines `±r (A + k α − θ)`, so the minimum lies at an interval end or where a rising and a
/// falling line cross; every such candidate is evaluated (ties take the smallest angle).
pub fn minimal_shift_datum(sides: &[StationSide<'_>]) -> f64 {
    let tau = 2.0 * PI;
    let mut cuts = vec![0.0, tau];
    for side in sides {
        let count = (tau / side.alpha).round() as i64 + 1;
        for j in -count..=count {
            let cut = side.mid - (j as f64 + 0.5) * side.alpha;
            if (0.0..tau).contains(&cut) {
                cuts.push(cut);
            }
        }
    }
    cuts.sort_by(f64::total_cmp);
    cuts.dedup();
    let cost = |datum: f64| {
        sides
            .iter()
            .map(|side| side.shift_m(datum))
            .fold(0.0, f64::max)
    };
    let mut best = (f64::INFINITY, 0.0);
    let mut consider = |datum: f64| {
        let value = cost(datum);
        if value < best.0 || (value == best.0 && datum < best.1) {
            best = (value, datum);
        }
    };
    for pair in cuts.windows(2) {
        let (lo, hi) = (pair[0], pair[1]);
        consider(lo);
        if hi <= lo {
            continue;
        }
        let middle = 0.5 * (lo + hi);
        // Lines `s r (A + c)` with `c = k α − θ` for the representative inside this interval.
        let lines: Vec<(f64, f64)> = sides
            .iter()
            .flat_map(|side| {
                let k = representative(middle, side.mid, side.alpha) - middle;
                side.nodes
                    .iter()
                    .map(move |node| (node.r_m, k - node.theta_rad))
            })
            .collect();
        for &(ri, ci) in &lines {
            for &(rj, cj) in &lines {
                let crossing = -(ri * ci + rj * cj) / (ri + rj);
                if crossing > lo && crossing < hi {
                    consider(crossing);
                }
            }
        }
    }
    best.1.rem_euclid(tau)
}

/// The midrange of a side's own angles, unwrapped about its mid-span angle: the end datum of a
/// station only one row meets (order 066, rule B).
pub fn midrange_datum(nodes: &[StationNode], mid: f64) -> f64 {
    let (lo, hi) = nodes
        .iter()
        .map(|node| wrap(node.theta_rad - mid))
        .fold((f64::INFINITY, f64::NEG_INFINITY), |(lo, hi), d| {
            (lo.min(d), hi.max(d))
        });
    mid + 0.5 * (lo + hi)
}

/// The periodic line's angle at a row's inlet (`false`) or outlet (`true`) station, per level.
pub fn station_thetas(row: &RowMesh, outlet: bool) -> Vec<f64> {
    let numbering = row.numbering();
    let n2 = numbering.points;
    let pairs = &numbering.periodic_pairs;
    let node = if outlet {
        pairs[pairs.len() - 1][0]
    } else {
        pairs[0][0]
    };
    (0..row.levels())
        .map(|k| theta(row.points[k * n2 + node]))
        .collect()
}

/// Where two rows' arcs start at an interface of a sector.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ArcRecord {
    /// The station's index in `stations_m`.
    pub station: usize,
    pub upstream_arc_start_rad: f64,
    pub downstream_arc_start_rad: f64,
    pub start_mismatch_rad: f64,
    pub upstream_start_spread_over_levels_rad: f64,
    pub downstream_start_spread_over_levels_rad: f64,
}

impl ArcRecord {
    /// Station `station` between the upstream row's outlet arc and the downstream row's inlet
    /// arc, each given by its start at every level.
    pub fn of(station: usize, upstream: &[f64], downstream: &[f64]) -> Self {
        let spread = |values: &[f64]| {
            let (lo, hi) = values
                .iter()
                .map(|t| wrap(t - values[0]))
                .fold((f64::INFINITY, f64::NEG_INFINITY), |(lo, hi), d| {
                    (lo.min(d), hi.max(d))
                });
            hi - lo
        };
        Self {
            station,
            upstream_arc_start_rad: upstream[0],
            downstream_arc_start_rad: downstream[0],
            start_mismatch_rad: wrap(downstream[0] - upstream[0]),
            upstream_start_spread_over_levels_rad: spread(upstream),
            downstream_start_spread_over_levels_rad: spread(downstream),
        }
    }
}

/// The copy offset of a sector's first row: its first copy puts its outlet arc's start at the
/// first interface's `datum` (`own` its own outlet angle at the first level). Unequal blade
/// counts share arc starts only on the `2π / lcm` lattice, so the chain is seeded at the datum,
/// not at the first row's own passage.
pub fn first_copy(datum: f64, own: f64, alpha: f64) -> i64 {
    ((datum - own) / alpha).round() as i64
}

/// The copy offset of a sector's next row: its inlet arc starts where the upstream outlet arc
/// starts (`upstream` that start, `own` the row's own inlet angle at the first level).
pub fn next_copy(upstream: f64, own: f64, alpha: f64) -> i64 {
    (wrap(upstream - own) / alpha).round() as i64
}

/// A row's passage copied into its share of the machine.
#[derive(Debug, Clone)]
pub struct Replicated {
    pub points: Vec<Point3>,
    pub cells: Vec<[usize; 8]>,
    /// The row's patches in its order, each patch's faces copy-major; a sector keeps the first
    /// copy's `periodic1` and the last copy's `periodic2` (rotations by ±Φ), the full annulus
    /// neither.
    pub patches: Vec<StackPatch>,
    pub passages: usize,
    pub start: i64,
    pub full_annulus: bool,
    /// Largest distance between a seam node's own rotated position and the node it merged into.
    pub seam_mismatch_m: f64,
    /// Sector only: the last copy's own periodic2 nodes against the exact rotation of the first
    /// copy's periodic1 by Φ that replaced them.
    pub sector_side_mismatch_m: f64,
}

/// `passages` copies of `row`, copy `m` rotated by `(m + start) 2π/N` about +z (`z` untouched).
/// Periodic faces merge by index, never by geometry: copy `m`'s periodic2 node `b` is copy
/// `m + 1`'s periodic1 node `a`, for every level and every pair `[a, b]` of the row's numbering;
/// the full annulus closes the last copy onto the first. A sector's periodic2 nodes are the exact
/// rotation of its periodic1 nodes by `Φ = passages 2π/N`. Numbering (AR-7): points copy-major
/// in the row's order without its periodic2 nodes, then a sector's periodic2 nodes; cells
/// copy-major.
pub fn replicate(row: &RowMesh, passages: usize, start: i64) -> Replicated {
    let n = row.points.len();
    let blades = row.blade_count as usize;
    let alpha = pitch_angle(row.blade_count);
    let full = passages == blades;
    assert!((1..=blades).contains(&passages));
    let numbering = row.numbering();
    let n2 = numbering.points;
    let mut mate = vec![usize::MAX; n];
    for k in 0..row.levels() {
        for [a, b] in &numbering.periodic_pairs {
            mate[k * n2 + b] = k * n2 + a;
        }
    }
    let mut keep = vec![usize::MAX; n];
    let mut side2 = vec![usize::MAX; n];
    let (mut n_keep, mut n_side2) = (0, 0);
    for v in 0..n {
        if mate[v] == usize::MAX {
            keep[v] = n_keep;
            n_keep += 1;
        } else {
            side2[v] = n_side2;
            n_side2 += 1;
        }
    }
    let index = |m: usize, v: usize| -> usize {
        if keep[v] != usize::MAX {
            m * n_keep + keep[v]
        } else if m + 1 < passages {
            (m + 1) * n_keep + keep[mate[v]]
        } else if full {
            keep[mate[v]]
        } else {
            passages * n_keep + side2[v]
        }
    };
    let rotations: Vec<(f64, f64)> = (0..passages)
        .map(|m| sin_cos((m as i64 + start) as f64 * alpha))
        .collect();
    let mut points = Vec::with_capacity(passages * n_keep + if full { 0 } else { n_side2 });
    for &(s, c) in &rotations {
        for (point, slot) in row.points.iter().zip(&keep) {
            if *slot != usize::MAX {
                points.push(rotate(*point, s, c));
            }
        }
    }
    let mut sector_side_mismatch_m = 0.0_f64;
    if !full {
        let (s, c) = sin_cos(passages as f64 * alpha);
        let (s_last, c_last) = rotations[passages - 1];
        for v in 0..n {
            if side2[v] != usize::MAX {
                let exact = rotate(points[keep[mate[v]]], s, c);
                let own = rotate(row.points[v], s_last, c_last);
                sector_side_mismatch_m = sector_side_mismatch_m.max((exact - own).norm());
                points.push(exact);
            }
        }
    }
    let mut seam_mismatch_m = 0.0_f64;
    let seams = if full { passages } else { passages - 1 };
    for (m, &(s, c)) in rotations.iter().enumerate().take(seams) {
        for v in 0..n {
            if side2[v] != usize::MAX {
                let own = rotate(row.points[v], s, c);
                seam_mismatch_m = seam_mismatch_m.max((own - points[index(m, v)]).norm());
            }
        }
    }
    let mut cells = Vec::with_capacity(passages * row.cells.len());
    for m in 0..passages {
        for cell in &row.cells {
            cells.push(cell.map(|v| index(m, v)));
        }
    }
    let phi = passages as f64 * alpha;
    let mut patches = Vec::with_capacity(row.patches.len());
    for patch in &row.patches {
        let copies: Vec<usize> = match (patch.name.as_str(), full) {
            ("periodic1" | "periodic2", true) => continue,
            ("periodic1", false) => vec![0],
            ("periodic2", false) => vec![passages - 1],
            _ => (0..passages).collect(),
        };
        let kind = match &patch.kind {
            PatchKind::Cyclic {
                neighbour,
                match_tolerance,
                ..
            } => PatchKind::Cyclic {
                neighbour: neighbour.clone(),
                angle_rad: if patch.name == "periodic1" { phi } else { -phi },
                match_tolerance: *match_tolerance,
            },
            other => other.clone(),
        };
        let mut faces = Vec::with_capacity(copies.len() * patch.faces.len());
        for m in copies {
            for face in &patch.faces {
                faces.push(face.map(|v| index(m, v)));
            }
        }
        patches.push(StackPatch {
            name: patch.name.clone(),
            kind,
            faces,
        });
    }
    Replicated {
        points,
        cells,
        patches,
        passages,
        start,
        full_annulus: full,
        seam_mismatch_m,
        sector_side_mismatch_m,
    }
}

impl Replicated {
    /// The faces of patch `name` (empty when the row has none).
    pub fn faces(&self, name: &str) -> &[[usize; 4]] {
        self.patches
            .iter()
            .find(|patch| patch.name == name)
            .map_or(&[], |patch| patch.faces.as_slice())
    }

    /// Put the inlet and outlet station nodes exactly on their planes; the largest `|z − z_s|`
    /// moved on each.
    pub fn snap_stations(&mut self, stations_m: [f64; 2]) -> [f64; 2] {
        let mut moved = [0.0_f64; 2];
        for (side, name) in ["inlet", "outlet"].into_iter().enumerate() {
            let nodes: Vec<usize> = self.faces(name).iter().flatten().copied().collect();
            for v in nodes {
                let z = &mut self.points[v].z;
                moved[side] = moved[side].max((*z - stations_m[side]).abs());
                *z = stations_m[side];
            }
        }
        moved
    }
}

/// One side of an interface on its station plane.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SideMetrics {
    pub faces: usize,
    pub nodes: usize,
    pub max_abs_dz_m: f64,
    pub r_min_m: f64,
    pub r_max_m: f64,
    pub area_m2: f64,
    /// Distinct node radii (1e-12 relative).
    pub radial_levels: usize,
}

/// Shoelace area of a quad in a `z = const` plane, and its polygon counterclockwise from +z.
fn planar(points: &[Point3], face: &[usize; 4]) -> (f64, Vec<[f64; 2]>) {
    let mut poly: Vec<[f64; 2]> = face.iter().map(|v| [points[*v].x, points[*v].y]).collect();
    let mut twice = 0.0;
    for k in 0..4 {
        let (a, b) = (poly[k], poly[(k + 1) % 4]);
        twice += a[0] * b[1] - b[0] * a[1];
    }
    if twice < 0.0 {
        poly.reverse();
    }
    (0.5 * twice.abs(), poly)
}

fn polygon_area(poly: &[[f64; 2]]) -> f64 {
    let mut twice = 0.0;
    for k in 0..poly.len() {
        let (a, b) = (poly[k], poly[(k + 1) % poly.len()]);
        twice += a[0] * b[1] - b[0] * a[1];
    }
    0.5 * twice
}

/// Sutherland–Hodgman: `subject` clipped by the convex counterclockwise `clip`. A crossing
/// interpolates the endpoints' signed distances, whose difference is nonzero whenever they
/// straddle the edge, so collinear edges never divide by zero.
fn clip(subject: &[[f64; 2]], clip: &[[f64; 2]]) -> Vec<[f64; 2]> {
    let mut output = subject.to_vec();
    for k in 0..clip.len() {
        if output.is_empty() {
            break;
        }
        let (a, b) = (clip[k], clip[(k + 1) % clip.len()]);
        let side = |p: [f64; 2]| (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]);
        let cross_point = |p: [f64; 2], q: [f64; 2]| {
            let (dp, dq) = (side(p), side(q));
            let t = dp / (dp - dq);
            [p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])]
        };
        let input = std::mem::take(&mut output);
        for i in 0..input.len() {
            let (p, q) = (input[i], input[(i + 1) % input.len()]);
            match (side(p) >= 0.0, side(q) >= 0.0) {
                (true, true) => output.push(q),
                (true, false) => output.push(cross_point(p, q)),
                (false, true) => {
                    output.push(cross_point(p, q));
                    output.push(q);
                }
                (false, false) => {}
            }
        }
    }
    output
}

/// The metrics of one side's `faces` on the plane `z`.
pub fn side_metrics(points: &[Point3], faces: &[[usize; 4]], z: f64) -> SideMetrics {
    let mut nodes: Vec<usize> = faces.iter().flatten().copied().collect();
    nodes.sort_unstable();
    nodes.dedup();
    let max_abs_dz_m = nodes
        .iter()
        .map(|v| (points[*v].z - z).abs())
        .fold(0.0, f64::max);
    let (r_min_m, r_max_m) = nodes.iter().fold((f64::INFINITY, 0.0_f64), |(lo, hi), v| {
        let r = radius(points[*v]);
        (lo.min(r), hi.max(r))
    });
    let area_m2 = faces.iter().map(|face| planar(points, face).0).sum();
    let mut radii: Vec<f64> = nodes.iter().map(|v| radius(points[*v])).collect();
    radii.sort_by(f64::total_cmp);
    radii.dedup_by(|a, b| (*a - *b).abs() <= 1e-12 * b.abs());
    SideMetrics {
        faces: faces.len(),
        nodes: nodes.len(),
        max_abs_dz_m,
        r_min_m,
        r_max_m,
        area_m2,
        radial_levels: radii.len(),
    }
}

/// AMI weight sums of side `a`'s faces against side `b` on a common axial plane: each face's
/// overlap area with every `b` face over its own area, by exact convex clipping in `(x, y)`
/// (`b`'s faces bucketed by angle and radius). A sum is non-finite only for a degenerate face.
pub fn weight_sums(
    a_points: &[Point3],
    a_faces: &[[usize; 4]],
    b_points: &[Point3],
    b_faces: &[[usize; 4]],
) -> Vec<f64> {
    let [bins_t, bins_r] = WEIGHT_BINS;
    let (r_lo, r_hi) = b_faces
        .iter()
        .flatten()
        .fold((f64::INFINITY, 0.0_f64), |(lo, hi), v| {
            let r = radius(b_points[*v]);
            (lo.min(r), hi.max(r))
        });
    let span = (r_hi - r_lo).max(1e-300);
    let bin_t = |t: f64| {
        (((t + PI) / (2.0 * PI) * bins_t as f64).floor() as isize).rem_euclid(bins_t as isize)
            as usize
    };
    let bin_r = |r: f64| {
        (((r - r_lo) / span * bins_r as f64).floor() as isize).clamp(0, bins_r as isize - 1)
            as usize
    };
    let range = |points: &[Point3], face: &[usize; 4]| {
        let thetas = face.map(|v| theta(points[v]));
        let base = thetas[0];
        let unwrapped = thetas.map(|t| base + (t - base + PI).rem_euclid(2.0 * PI) - PI);
        let radii = face.map(|v| radius(points[v]));
        (
            unwrapped.iter().copied().fold(f64::INFINITY, f64::min),
            unwrapped.iter().copied().fold(f64::NEG_INFINITY, f64::max),
            radii.iter().copied().fold(f64::INFINITY, f64::min),
            radii.iter().copied().fold(f64::NEG_INFINITY, f64::max),
        )
    };
    let mut grid: Vec<Vec<usize>> = vec![Vec::new(); bins_t * bins_r];
    let mut b_polys = Vec::with_capacity(b_faces.len());
    for (g, face) in b_faces.iter().enumerate() {
        let (t0, t1, r0, r1) = range(b_points, face);
        let steps = ((t1 - t0) / (2.0 * PI) * bins_t as f64).ceil() as usize + 1;
        let first = bin_t(t0);
        for s in 0..=steps.min(bins_t) {
            let bt = (first + s) % bins_t;
            for br in bin_r(r0)..=bin_r(r1) {
                grid[bt * bins_r + br].push(g);
            }
        }
        b_polys.push(planar(b_points, face).1);
    }
    let mut sums = Vec::with_capacity(a_faces.len());
    let mut seen: Vec<usize> = Vec::new();
    for face in a_faces {
        let (area, poly) = planar(a_points, face);
        let (t0, t1, r0, r1) = range(a_points, face);
        let steps = ((t1 - t0) / (2.0 * PI) * bins_t as f64).ceil() as usize + 1;
        let first = bin_t(t0);
        seen.clear();
        for s in 0..=steps.min(bins_t) {
            let bt = (first + s) % bins_t;
            for br in bin_r(r0.max(r_lo))..=bin_r(r1.min(r_hi)) {
                seen.extend_from_slice(&grid[bt * bins_r + br]);
            }
        }
        seen.sort_unstable();
        seen.dedup();
        let overlap: f64 = seen
            .iter()
            .map(|g| clip(&poly, &b_polys[*g]))
            .filter(|piece| piece.len() >= 3)
            .map(|piece| polygon_area(&piece))
            .sum();
        sums.push(overlap / area);
    }
    sums
}

/// The summed overlap area of `faces` with their weight sums (the instrument conserves it: both
/// sides of a pair give the same total).
pub fn overlap_area(points: &[Point3], faces: &[[usize; 4]], sums: &[f64]) -> f64 {
    faces
        .iter()
        .zip(sums)
        .map(|(face, sum)| planar(points, face).0 * sum)
        .sum()
}

/// The coverage of one side of an AMI pair: its weight sums against the band.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WeightSummary {
    pub faces: usize,
    pub min: f64,
    pub max: f64,
    pub mean: f64,
    /// Faces whose sum lies outside [`AMI_WEIGHT_BAND`] (a non-finite sum included).
    pub outside_band: usize,
    /// Faces no face of the other side overlaps.
    pub uncovered: usize,
    /// Faces off 1 by more than 1e-9 (the hub and casing rings, whose chords differ).
    pub off_by_more_than_1e9: usize,
    pub non_finite: usize,
}

impl WeightSummary {
    pub fn of(sums: &[f64]) -> Self {
        let finite: Vec<f64> = sums.iter().copied().filter(|w| w.is_finite()).collect();
        let n = finite.len().max(1) as f64;
        let [lo, hi] = AMI_WEIGHT_BAND;
        Self {
            faces: sums.len(),
            min: finite.iter().copied().fold(f64::INFINITY, f64::min),
            max: finite.iter().copied().fold(f64::NEG_INFINITY, f64::max),
            mean: finite.iter().sum::<f64>() / n,
            outside_band: sums.iter().filter(|w| !(lo..=hi).contains(*w)).count(),
            uncovered: finite.iter().filter(|w| **w <= 0.0).count(),
            off_by_more_than_1e9: finite.iter().filter(|w| (*w - 1.0).abs() > 1e-9).count(),
            non_finite: sums.len() - finite.len(),
        }
    }

    /// Every face covered inside the band.
    pub fn covered(&self) -> bool {
        self.outside_band == 0 && self.faces > 0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn node(theta_rad: f64, r_m: f64) -> StationNode {
        StationNode { theta_rad, r_m }
    }

    #[test]
    fn ami_coverage_includes_the_accepted_weight_bounds() {
        assert!(WeightSummary::of(&[0.945, 0.949434, 1.05]).covered());
        assert!(!WeightSummary::of(&[0.944999]).covered());
        assert!(!WeightSummary::of(&[1.050001]).covered());
    }

    #[test]
    fn kinds_follow_from_passages_and_blade_counts() {
        assert_eq!(
            MachineKind::of(&[(36, 1), (46, 1)]),
            Ok(MachineKind::PitchChanging)
        );
        assert_eq!(MachineKind::of(&[(10, 10)]), Ok(MachineKind::FullAnnulus));
        assert!(matches!(
            MachineKind::of(&[(22, 11), (28, 14), (28, 14)]),
            Ok(MachineKind::Sector { angle_rad }) if (angle_rad - PI).abs() < 1e-15
        ));
        assert!(MachineKind::of(&[(22, 11), (28, 13)]).is_err());
        assert!(MachineKind::of(&[(22, 23)]).is_err());
    }

    #[test]
    fn the_representative_is_the_datum_moved_by_whole_pitches() {
        let alpha = 2.0 * PI / 28.0;
        let target = representative(2.778913235025372, -0.1383, alpha);
        assert_eq!(target, 2.778913235025372 + -13.0 * alpha);
        assert!((target - -0.1383).abs() < 0.5 * alpha);
    }

    #[test]
    fn the_minimal_shift_datum_balances_both_sides() {
        // Two equal-pitch sides whose own angles differ by a constant: the datum sits midway.
        let alpha = 2.0 * PI / 10.0;
        let a = [node(0.10, 1.0), node(0.12, 1.0)];
        let b = [node(0.20, 1.0), node(0.22, 1.0)];
        let sides = [
            StationSide {
                alpha,
                nodes: &a,
                mid: 0.11,
            },
            StationSide {
                alpha,
                nodes: &b,
                mid: 0.21,
            },
        ];
        let datum = minimal_shift_datum(&sides);
        let cost = sides.iter().map(|s| s.shift_m(datum)).fold(0.0, f64::max);
        assert!((cost - 0.06).abs() < 1e-12, "cost {cost}");
        // No grid point of 0.0001 rad does better.
        let grid_best = (0..62_832)
            .map(|i| i as f64 * 1e-4)
            .map(|d| sides.iter().map(|s| s.shift_m(d)).fold(0.0, f64::max))
            .fold(f64::INFINITY, f64::min);
        assert!(cost <= grid_best + 1e-15);
    }

    #[test]
    fn the_end_datum_is_the_midrange_of_the_own_angles() {
        let nodes = [node(-0.1556, 0.3), node(-0.1180, 0.31), node(-0.14, 0.32)];
        assert!((midrange_datum(&nodes, -0.14) - -0.1368).abs() < 1e-15);
    }

    #[test]
    fn clipping_conserves_area_on_collinear_edges() {
        let square =
            |x0: f64, y0: f64, s: f64| vec![[x0, y0], [x0 + s, y0], [x0 + s, y0 + s], [x0, y0 + s]];
        let piece = clip(&square(0.0, 0.0, 1.0), &square(0.5, 0.0, 1.0));
        assert!((polygon_area(&piece) - 0.5).abs() < 1e-15);
        assert!(clip(&square(0.0, 0.0, 1.0), &square(2.0, 0.0, 1.0)).len() < 3);
    }
}
