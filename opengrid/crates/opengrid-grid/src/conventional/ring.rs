//! O-ring of wall layers: layer plan (R3), marching, re-entrant wedges, the bridge over concave
//! stretches, the outer-layer fairing and the throat check (ARCHITECTURE.md §7.2, D48).

use serde::{Deserialize, Serialize};

use crate::planar::{
    Point, add, cross, dot, linspace, norm, polyline_gap, quad_min_scj, scale, sub, unit,
};
use crate::spacing_law::icount;

/// Smoothing passes of the column directions.
pub const NORMAL_PASSES: usize = 20;
/// Wall-node turning (degrees) at or below which a node is a re-entrant wedge apex.
pub const REENTRANT_DEG: f64 = -90.0;
/// Turning (degrees) of the convex mouth corners that close a wedge.
pub const CONVEX_DEG: f64 = 60.0;
/// Cone clamp margin as a fraction of the half-wedge.
pub const CONE_MARGIN: f64 = 0.25;
/// Bridge: an interval is short when the layer's directions, held over the remaining ring
/// thickness, would shrink it below this fraction of its length.
pub const BRIDGE_TRIGGER: f64 = 0.6;
/// Bridge: the fraction a bridged run keeps when its worst interval would invert within the
/// remaining thickness; a run that only just trips keeps [`BRIDGE_TRIGGER`], linearly between.
pub const BRIDGE_TARGET: f64 = 0.9;
/// Fairing: the outer layer turns at most this much per first passage spacing (radians).
pub const FAIR_CURVATURE: f64 = 0.4;
/// Fairing floor: an offset at the ring's thickness `T` turns at most `1 / T` on its convex parts,
/// so turning slower than `FAIR_FLOOR / T` is a fan, never faired (it binds on coarse rings, whose
/// first passage spacing approaches `T`).
pub const FAIR_FLOOR: f64 = 1.5;

/// How the march keeps its layers from folding.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum MarchRule {
    /// Order 028: index-smoothed directions, the cone clamp and the local positivity guard.
    Smoothed,
    /// Order 047: [`MarchRule::Smoothed`], every concave run whose columns would converge within
    /// the remaining thickness bridged ([`BRIDGE_TRIGGER`], [`BRIDGE_TARGET`]), and the outer
    /// layer faired at [`FAIR_CURVATURE`] over the first passage spacing `first_spacing_m`, never
    /// below [`FAIR_FLOOR`] over the ring's thickness.
    Bridged { first_spacing_m: f64 },
}

/// Layer offsets of the ring: `e[0] = 0` at the wall, `e[L]` the ring thickness.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RingPlan {
    pub layers: usize,
    pub offsets_m: Vec<f64>,
    /// Growth of the uncapped plan.
    pub growth: f64,
    /// Thickness of the last layer.
    pub outer_layer_m: f64,
    pub thickness_m: f64,
    /// R3 cap that bound the plan, if any.
    pub throat_cap_m: Option<f64>,
}

impl RingPlan {
    /// First layer `first_layer`, growth at most `growth`, last layer exactly `target`; with a
    /// `throat_cap` smaller than the planned thickness, the same first layer and count with the
    /// growth lowered so the total is the cap (R3).
    pub fn new(first_layer: f64, growth: f64, target: f64, throat_cap: Option<f64>) -> Self {
        let target = target.max(first_layer);
        let layers = if target > first_layer * (1.0 + 1e-12) {
            1 + icount((target / first_layer).ln() / growth.ln())
        } else {
            1
        };
        Self::with_layers(first_layer, layers, target, throat_cap)
    }

    /// Exactly `layers` layers from `first_layer` to a last layer `target` (the growth follows
    /// from the count), capped by `throat_cap` as in [`RingPlan::new`].
    pub fn with_layers(
        first_layer: f64,
        layers: usize,
        target: f64,
        throat_cap: Option<f64>,
    ) -> Self {
        let layers = layers.max(1);
        let target = target.max(first_layer);
        let ratio = if layers > 1 {
            (target / first_layer).powf(1.0 / (layers - 1) as f64)
        } else {
            1.0
        };
        let mut offsets = geometric_offsets(first_layer, ratio, layers);
        let mut bound = None;
        if let Some(cap) = throat_cap
            && offsets[layers] > cap
        {
            offsets = cap_offsets(&offsets, cap);
            bound = Some(cap);
        }
        Self {
            layers,
            outer_layer_m: offsets[layers] - offsets[layers - 1],
            thickness_m: offsets[layers],
            growth: ratio,
            offsets_m: offsets,
            throat_cap_m: bound,
        }
    }

    /// [`RingPlan::new`] at least `floor` thick: while the planned thickness is below `floor`,
    /// layers are added between the same first and last layers (the growth falls, so the ring
    /// only gets finer). A plan that meets `floor`, or a `throat_cap` below it (the fillet
    /// refusal's case), is [`RingPlan::new`]'s unchanged.
    pub fn with_floor(
        first_layer: f64,
        growth: f64,
        target: f64,
        floor: f64,
        throat_cap: Option<f64>,
    ) -> Self {
        let plan = Self::new(first_layer, growth, target, None);
        let thick = |layers: usize| Self::with_layers(first_layer, layers, target, None);
        if plan.thickness_m >= floor || throat_cap.is_some_and(|cap| cap < floor) {
            return Self::new(first_layer, growth, target, throat_cap);
        }
        // The thickness grows with the count (at least one first layer per layer), so the
        // smallest passing count is bracketed by doubling and found by bisection.
        let (mut lo, mut hi) = (plan.layers, 2 * plan.layers);
        while thick(hi).thickness_m < floor {
            (lo, hi) = (hi, 2 * hi);
        }
        while hi - lo > 1 {
            let mid = lo + (hi - lo) / 2;
            if thick(mid).thickness_m < floor {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        Self::with_layers(first_layer, hi, target, throat_cap)
    }

    /// The same plan with every offset scaled by `factor`.
    pub fn scaled(&self, factor: f64) -> Self {
        Self {
            layers: self.layers,
            offsets_m: self.offsets_m.iter().map(|e| e * factor).collect(),
            growth: self.growth,
            outer_layer_m: self.outer_layer_m * factor,
            thickness_m: self.thickness_m * factor,
            throat_cap_m: self.throat_cap_m,
        }
    }
}

fn geometric_offsets(first: f64, ratio: f64, layers: usize) -> Vec<f64> {
    let mut offsets = Vec::with_capacity(layers + 1);
    offsets.push(0.0);
    let mut total = 0.0;
    for l in 0..layers {
        total += ratio.powf(l as f64);
        offsets.push(first * total);
    }
    offsets
}

/// Largest geometric offsets with the same first layer and count whose total is `cap`.
fn cap_offsets(offsets: &[f64], cap: f64) -> Vec<f64> {
    let layers = offsets.len() - 1;
    let first = offsets[1] - offsets[0];
    let mut lo = 1.0 + 1e-12;
    let mut hi = ((offsets[layers] - offsets[layers - 1]) / (offsets[1] - offsets[0]))
        .powf(1.0 / (layers.max(2) - 1) as f64);
    if first * layers as f64 >= cap {
        return linspace(0.0, cap, layers + 1);
    }
    for _ in 0..200 {
        let mid = 0.5 * (lo + hi);
        let total = first * (mid.powf(layers as f64) - 1.0) / (mid - 1.0);
        if total > cap {
            hi = mid;
        } else {
            lo = mid;
        }
    }
    geometric_offsets(first, lo, layers)
}

/// Ring nodes `R[k][l]`, `k` along the wall loop, `l = 0` (wall) .. `L` (outer layer).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Ring {
    pub nodes: usize,
    pub layers: usize,
    /// `nodes × (layers + 1)` points, node-major.
    pub points: Vec<Point>,
}

impl Ring {
    #[inline]
    pub fn at(&self, k: usize, l: usize) -> Point {
        self.points[k * (self.layers + 1) + l]
    }

    pub fn layer(&self, l: usize) -> Vec<Point> {
        (0..self.nodes).map(|k| self.at(k, l)).collect()
    }

    pub fn outer(&self) -> Vec<Point> {
        self.layer(self.layers)
    }

    /// Minimum SCJ of the ring cells.
    pub fn min_scj(&self) -> f64 {
        (1..=self.layers)
            .flat_map(|l| layer_cell_scj(&self.layer(l - 1), &self.layer(l)))
            .fold(f64::INFINITY, f64::min)
    }
}

#[inline]
fn prev_index(k: usize, n: usize) -> usize {
    (k + n - 1) % n
}

/// Outward normals of a CCW closed polyline: bisector of the adjacent segment normals.
pub fn node_normals(points: &[Point]) -> Vec<Point> {
    let n = points.len();
    (0..n)
        .map(|k| {
            let d1 = unit(sub(points[(k + 1) % n], points[k]));
            let d0 = unit(sub(points[k], points[prev_index(k, n)]));
            unit([d0[1] + d1[1], -(d0[0] + d1[0])])
        })
        .collect()
}

fn smooth_normals(mut normals: Vec<Point>, passes: usize) -> Vec<Point> {
    let n = normals.len();
    for _ in 0..passes {
        normals = (0..n)
            .map(|k| {
                let a = normals[prev_index(k, n)];
                let b = normals[(k + 1) % n];
                let v = normals[k];
                [v[0] + 0.5 * (a[0] + b[0]), v[1] + 0.5 * (a[1] + b[1])]
            })
            .collect::<Vec<_>>()
            .into_iter()
            .map(unit)
            .collect();
    }
    normals
}

/// Directions closer than the margin to either adjacent segment of the layer are replaced by
/// the node bisector.
fn cone_clamp(points: &[Point], directions: &[Point]) -> Vec<Point> {
    let n = points.len();
    let bisector = node_normals(points);
    (0..n)
        .map(|k| {
            let u0 = unit(sub(points[k], points[prev_index(k, n)]));
            let u1 = unit(sub(points[(k + 1) % n], points[k]));
            let b = bisector[k];
            let half = (-cross(u0, b)).min(-cross(u1, b));
            let d = directions[k];
            if -cross(u0, d) < CONE_MARGIN * half || -cross(u1, d) < CONE_MARGIN * half {
                b
            } else {
                d
            }
        })
        .collect()
}

/// SCJ of the cells `(k, k+1)` between two consecutive layers.
fn layer_cell_scj(inner: &[Point], outer: &[Point]) -> Vec<f64> {
    let n = inner.len();
    (0..n)
        .map(|k| {
            let kp = (k + 1) % n;
            quad_min_scj(inner[k], outer[k], outer[kp], inner[kp])
        })
        .collect()
}

/// A re-entrant wedge of the wall-node polygon: its nodes (apex bundle and mouth corners), the
/// unwrapped first/last node, axis and depth.
#[derive(Debug, Clone, PartialEq)]
struct Wedge {
    nodes: Vec<usize>,
    first: isize,
    last: isize,
    axis: Point,
    depth: f64,
}

fn turning_deg(points: &[Point]) -> Vec<f64> {
    let n = points.len();
    (0..n)
        .map(|k| {
            let u0 = sub(points[k], points[prev_index(k, n)]);
            let u1 = sub(points[(k + 1) % n], points[k]);
            cross(u0, u1).atan2(dot(u0, u1)).to_degrees()
        })
        .collect()
}

fn reentrant_wedges(points: &[Point]) -> Vec<Wedge> {
    let n = points.len();
    let turning = turning_deg(points);
    let bisector = node_normals(points);
    let wrap = |k: isize| k.rem_euclid(n as isize) as usize;
    let quarter = (n / 4) as isize;
    let mut wedges = Vec::new();
    for apex in 0..n {
        if turning[apex] > REENTRANT_DEG {
            continue;
        }
        let a = apex as isize;
        let mut lo = a;
        while turning[wrap(lo - 1)] < CONVEX_DEG && (a - lo) < quarter {
            lo -= 1;
        }
        let mut hi = a;
        while turning[wrap(hi + 1)] < CONVEX_DEG && (hi - a) < quarter {
            hi += 1;
        }
        let (lo, hi) = (lo - 1, hi + 1);
        let axis = bisector[apex];
        let depth = [points[wrap(lo)], points[wrap(hi)]]
            .iter()
            .map(|m| dot(sub(*m, points[apex]), axis))
            .fold(f64::NEG_INFINITY, f64::max);
        wedges.push(Wedge {
            nodes: (lo..=hi).map(wrap).collect(),
            first: lo,
            last: hi,
            axis,
            depth,
        });
    }
    wedges
}

/// Flattening: wedge node `i` advances `e + dep_i min(1, e / 2 depth)` along the axis.
fn flatten_wedges(
    wall: &[Point],
    wedges: &[Wedge],
    offsets: &[f64],
    l: usize,
    inner: &[Point],
    layer: &mut [Point],
) {
    for wedge in wedges {
        let projection = wedge
            .nodes
            .iter()
            .map(|&k| dot(wall[k], wedge.axis))
            .collect::<Vec<_>>();
        let top = projection.iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let reach = 2.0 * wedge.depth;
        for (&k, p) in wedge.nodes.iter().zip(&projection) {
            let dep = top - p;
            let now = offsets[l] + dep * (offsets[l] / reach).min(1.0);
            let before = offsets[l - 1] + dep * (offsets[l - 1] / reach).min(1.0);
            layer[k] = add(inner[k], scale(wedge.axis, now - before));
        }
    }
}

/// Tangential redistribution of layer `l` around a closed wedge, accepted per sweep only while
/// every cell between layers `l - 1` and `l` keeps SCJ ≥ min(0.05, current minimum).
fn spread_layer(inner: &[Point], layer: &mut Vec<Point>, wedge: &Wedge) {
    const REACH: isize = 8;
    const SWEEPS: usize = 20;
    let n = layer.len();
    let indices = (wedge.first - REACH..=wedge.last + REACH)
        .map(|k| k.rem_euclid(n as isize) as usize)
        .collect::<Vec<_>>();
    for _ in 0..SWEEPS {
        let p = layer.clone();
        let floor = 0.05_f64.min(
            layer_cell_scj(inner, &p)
                .into_iter()
                .fold(f64::INFINITY, f64::min),
        );
        let moves = (0..n)
            .map(|k| {
                let next = p[(k + 1) % n];
                let prev = p[prev_index(k, n)];
                let t = unit(sub(next, prev));
                let avg = [0.5 * (next[0] + prev[0]), 0.5 * (next[1] + prev[1])];
                scale(t, dot(sub(avg, p[k]), t))
            })
            .collect::<Vec<_>>();
        let mut weight = 0.5;
        let mut accepted = false;
        for _ in 0..8 {
            let mut q = p.clone();
            for &k in &indices {
                q[k] = add(p[k], scale(moves[k], weight));
            }
            if layer_cell_scj(inner, &q).iter().all(|scj| *scj >= floor) {
                *layer = q;
                accepted = true;
                break;
            }
            weight *= 0.5;
        }
        if !accepted {
            return;
        }
    }
}

/// Length ratio of interval `k` of `layer` once its end nodes have moved `reach` along
/// `direction` (measured along the interval).
fn carried_ratio(layer: &[Point], direction: &[Point], k: usize, reach: f64) -> f64 {
    let n = layer.len();
    let kp = (k + 1) % n;
    let d = sub(layer[kp], layer[k]);
    let a = norm(d);
    if a <= 0.0 {
        return f64::INFINITY;
    }
    (a + reach * dot(sub(direction[kp], direction[k]), scale(d, 1.0 / a))) / a
}

/// Directions at nodes `a..=b` (unwrapped indices) rotating linearly in arclength along `layer`
/// from `direction[a]` to `direction[b]`.
fn arclength_blend(layer: &[Point], direction: &[Point], a: isize, b: isize) -> Vec<Point> {
    let n = layer.len() as isize;
    let at = |k: isize| k.rem_euclid(n) as usize;
    let (da, db) = (direction[at(a)], direction[at(b)]);
    let turn = cross(da, db).atan2(dot(da, db));
    let mut s = vec![0.0];
    for k in a..b {
        s.push(s[s.len() - 1] + norm(sub(layer[at(k + 1)], layer[at(k)])));
    }
    let total = s[s.len() - 1];
    let base = da[1].atan2(da[0]);
    s.iter()
        .map(|v| {
            let (sin, cos) = opengrid_geom::sin_cos(base + turn * v / total);
            [cos, sin]
        })
        .collect()
}

/// Bridge the concave runs of `layer` whose columns would converge within `reach` (the remaining
/// ring thickness): a run of intervals carried below [`BRIDGE_TRIGGER`] gets directions rotating
/// linearly in arclength between two anchor nodes, widened (never across a wedge bundle) until
/// every interval between them keeps the run's target, which grows linearly from the trigger, for
/// a run that only just trips, to [`BRIDGE_TARGET`], for one that would invert.
fn bridge(layer: &[Point], direction: &mut [Point], reach: f64, in_bundle: &[bool]) {
    let n = layer.len();
    let half = n as isize / 2;
    let wrap = |k: isize| k.rem_euclid(n as isize) as usize;
    let short =
        |direction: &[Point], k: usize, keep: f64| carried_ratio(layer, direction, k, reach) < keep;
    for _ in 0..n {
        let Some(first) = (0..n).find(|&k| short(direction, k, BRIDGE_TRIGGER)) else {
            return;
        };
        let (mut a, mut b) = (first as isize, first as isize + 1);
        while b - a < half && short(direction, wrap(b), BRIDGE_TRIGGER) {
            b += 1;
        }
        while b - a < half && short(direction, wrap(a - 1), BRIDGE_TRIGGER) {
            a -= 1;
        }
        let worst = (a..b)
            .map(|k| carried_ratio(layer, direction, wrap(k), reach))
            .fold(f64::INFINITY, f64::min);
        let severity = ((BRIDGE_TRIGGER - worst) / BRIDGE_TRIGGER).clamp(0.0, 1.0);
        let keep = BRIDGE_TRIGGER + (BRIDGE_TARGET - BRIDGE_TRIGGER) * severity;
        loop {
            let mut candidate = direction.to_vec();
            for (offset, d) in arclength_blend(layer, direction, a, b)
                .into_iter()
                .enumerate()
            {
                candidate[wrap(a + offset as isize)] = d;
            }
            let clear = (a..b).all(|k| !short(&candidate, wrap(k), keep));
            let (blocked_a, blocked_b) = (in_bundle[wrap(a - 1)], in_bundle[wrap(b + 1)]);
            if clear || b - a >= half || (blocked_a && blocked_b) {
                for k in a + 1..b {
                    if !in_bundle[wrap(k)] {
                        direction[wrap(k)] = candidate[wrap(k)];
                    }
                }
                break;
            }
            if !blocked_a {
                a -= 1;
            }
            if !blocked_b {
                b += 1;
            }
        }
    }
}

/// Fair the outer layer where it turns faster than `curvature` (radians per metre): the nodes
/// within two of such a node (wedge bundles excluded) move toward their neighbours' midpoint, each
/// sweep accepted only while every cell between `inner` and `layer` keeps SCJ ≥ min(0.05,
/// current minimum).
fn fair_outer(inner: &[Point], layer: &mut Vec<Point>, curvature: f64, in_bundle: &[bool]) {
    const SWEEPS: usize = 2000;
    const REACH: usize = 2;
    let n = layer.len();
    for _ in 0..SWEEPS {
        let p = layer.clone();
        let rough = (0..n)
            .filter(|&k| {
                let (u, v) = (sub(p[k], p[prev_index(k, n)]), sub(p[(k + 1) % n], p[k]));
                cross(u, v).atan2(dot(u, v)).abs() / (0.5 * (norm(u) + norm(v))) > curvature
            })
            .collect::<Vec<_>>();
        if rough.is_empty() {
            return;
        }
        let mut marked = vec![false; n];
        for &k in &rough {
            for d in 0..=2 * REACH {
                let j = (k + n + d - REACH) % n;
                marked[j] |= !in_bundle[j];
            }
        }
        let floor = 0.05_f64.min(
            layer_cell_scj(inner, &p)
                .into_iter()
                .fold(f64::INFINITY, f64::min),
        );
        let mut weight = 0.5;
        let mut accepted = false;
        for _ in 0..8 {
            let mut q = p.clone();
            for k in (0..n).filter(|&k| marked[k]) {
                let mid = scale(add(p[prev_index(k, n)], p[(k + 1) % n]), 0.5);
                q[k] = add(p[k], scale(sub(mid, p[k]), weight));
            }
            if layer_cell_scj(inner, &q).iter().all(|scj| *scj >= floor) {
                *layer = q;
                accepted = true;
                break;
            }
            weight *= 0.5;
        }
        if !accepted {
            return;
        }
    }
}

/// March the ring from the wall nodes (CCW) through the plan's offsets under order 028's rule
/// ([`MarchRule::Smoothed`]).
pub fn march(wall: &[Point], plan: &RingPlan) -> Ring {
    march_with(wall, plan, MarchRule::Smoothed)
}

/// March the ring from the wall nodes (CCW) through the plan's offsets under `rule`.
pub fn march_with(wall: &[Point], plan: &RingPlan, rule: MarchRule) -> Ring {
    let n = wall.len();
    let layers = plan.layers;
    let e = &plan.offsets_m;
    let mut columns = vec![wall.to_vec()];
    let wedges = reentrant_wedges(wall);
    let mut in_bundle = vec![false; n];
    for wedge in &wedges {
        for &k in &wedge.nodes {
            in_bundle[k] = true;
        }
    }
    let n0 = smooth_normals(node_normals(wall), NORMAL_PASSES);
    let mut direction = n0.clone();
    let mut previous = n0;
    for l in 1..=layers {
        let inner = columns[l - 1].clone();
        if l > 1 {
            let smoothed = smooth_normals(node_normals(&inner), NORMAL_PASSES);
            direction = direction
                .iter()
                .zip(&smoothed)
                .map(|(d, s)| unit(add(*d, *s)))
                .collect();
        }
        direction = cone_clamp(&inner, &direction);
        if let MarchRule::Bridged { .. } = rule {
            bridge(&inner, &mut direction, e[layers] - e[l - 1], &in_bundle);
            direction = cone_clamp(&inner, &direction);
        }
        for wedge in &wedges {
            for &k in &wedge.nodes {
                direction[k] = wedge.axis;
            }
        }
        let step = e[l] - e[l - 1];
        let advance = |direction: &[Point]| {
            let mut layer = (0..n)
                .map(|k| add(inner[k], scale(direction[k], step)))
                .collect::<Vec<_>>();
            flatten_wedges(wall, &wedges, e, l, &inner, &mut layer);
            layer
        };
        let mut layer = advance(&direction);
        for attempt in 0..8 {
            let scj = layer_cell_scj(&inner, &layer);
            let bad = (0..n).filter(|&k| scj[k] <= 0.0).collect::<Vec<_>>();
            if bad.is_empty() {
                break;
            }
            if attempt == 0 {
                for &c in &bad {
                    direction[c] = previous[c];
                    direction[(c + 1) % n] = previous[(c + 1) % n];
                }
            } else {
                for &c in &bad {
                    let (a, b) = (c, (c + 1) % n);
                    if in_bundle[a] && !in_bundle[b] {
                        direction[b] = direction[a];
                    } else if in_bundle[b] && !in_bundle[a] {
                        direction[a] = direction[b];
                    } else if !in_bundle[a] {
                        let m = unit(add(direction[a], direction[b]));
                        direction[a] = m;
                        direction[b] = m;
                    }
                }
            }
            layer = advance(&direction);
        }
        for wedge in &wedges {
            if e[l - 1] >= 2.0 * wedge.depth {
                spread_layer(&inner, &mut layer, wedge);
            }
        }
        previous = (0..n).map(|k| unit(sub(layer[k], inner[k]))).collect();
        direction = previous.clone();
        columns.push(layer);
    }
    if let MarchRule::Bridged { first_spacing_m } = rule {
        let inner = columns[layers - 1].clone();
        fair_outer(
            &inner,
            &mut columns[layers],
            (FAIR_CURVATURE / first_spacing_m).max(FAIR_FLOOR / plan.thickness_m),
            &in_bundle,
        );
    }
    let mut points = Vec::with_capacity(n * (layers + 1));
    for k in 0..n {
        for column in &columns {
            points.push(column[k]);
        }
    }
    Ring {
        nodes: n,
        layers,
        points,
    }
}

/// Throat check: gap between the outer layer and its translation by the pitch, against the
/// clearance; also the wall gap the R3 cap uses.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct ThroatCheck {
    pub ring_gap_m: f64,
    pub wall_gap_m: f64,
    pub clearance_m: f64,
    pub ok: bool,
}

/// Gap between a closed polyline and its translation by `(0, pitch)`.
pub fn translated_gap(points: &[Point], pitch: f64) -> f64 {
    let moved = points
        .iter()
        .map(|p| [p[0], p[1] + pitch])
        .collect::<Vec<_>>();
    polyline_gap(points, &moved)
}

pub fn throat_check(ring: &Ring, pitch: f64, clearance: f64) -> ThroatCheck {
    let ring_gap = translated_gap(&ring.outer(), pitch);
    let wall_gap = translated_gap(&ring.layer(0), pitch);
    ThroatCheck {
        ring_gap_m: ring_gap,
        wall_gap_m: wall_gap,
        clearance_m: clearance,
        ok: ring_gap >= clearance,
    }
}

/// Largest thickness (uniform scale of the offsets, same layer count) that passes the throat check,
/// each trial marched under `rule`.
pub fn admissible_thickness(
    wall: &[Point],
    plan: &RingPlan,
    pitch: f64,
    clearance: f64,
    rule: MarchRule,
) -> f64 {
    let (mut lo, mut hi) = (0.0, 1.0);
    for _ in 0..40 {
        let mid = 0.5 * (lo + hi);
        let ring = march_with(wall, &plan.scaled(mid), rule);
        if throat_check(&ring, pitch, clearance).ok {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    lo * plan.thickness_m
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plan_lands_on_the_target_and_cap() {
        let plan = RingPlan::new(3.137e-6, 1.18, 0.01568 / 1.18 * 0.1, None);
        assert_eq!(plan.layers, plan.offsets_m.len() - 1);
        assert!((plan.outer_layer_m - 0.01568 / 1.18 * 0.1).abs() < 1e-15);
        let capped = RingPlan::new(3.137e-6, 1.18, 0.01568 / 1.18 * 0.1, Some(1e-3));
        assert!((capped.thickness_m - 1e-3).abs() < 1e-15);
        assert_eq!(capped.layers, plan.layers);
        assert_eq!(capped.offsets_m[1], plan.offsets_m[1]);
    }

    #[test]
    fn a_floor_adds_layers_between_the_same_first_and_last_layers() {
        let (first, growth, target) = (2e-6, 1.18, 1e-3 / 1.18);
        let plan = RingPlan::new(first, growth, target, None);
        let met = RingPlan::with_floor(first, growth, target, 0.5 * plan.thickness_m, None);
        assert_eq!(met, plan, "a floor the plan meets changes nothing");
        let floor = 1.5 * plan.thickness_m;
        let raised = RingPlan::with_floor(first, growth, target, floor, None);
        assert!(raised.thickness_m >= floor, "{raised:?}");
        assert!(raised.layers > plan.layers);
        let one_fewer = RingPlan::with_layers(first, raised.layers - 1, target, None);
        assert!(one_fewer.thickness_m < floor, "the smallest passing count");
        assert!((raised.offsets_m[1] - first).abs() < 1e-18);
        assert!((raised.outer_layer_m - target).abs() < 1e-12 * target);
        assert!(raised.growth < plan.growth, "the ring only gets finer");
        let within = RingPlan::with_floor(first, growth, target, floor, Some(1.2 * floor));
        assert_eq!(within.layers, raised.layers);
        assert!(within.thickness_m >= floor && within.thickness_m <= 1.2 * floor);
        let cap = Some(0.8 * floor);
        let refused = RingPlan::with_floor(first, growth, target, floor, cap);
        assert_eq!(
            refused,
            RingPlan::new(first, growth, target, cap),
            "a cap below the floor leaves R3's ring for the clearance refusal"
        );
        for met_cap in [None, Some(0.9 * plan.thickness_m)] {
            assert_eq!(
                RingPlan::with_floor(first, growth, target, 0.5 * plan.thickness_m, met_cap),
                RingPlan::new(first, growth, target, met_cap),
            );
        }
    }
}
