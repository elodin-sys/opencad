//! Wall nodes: tangential spacing marks, counts, equalisation and placement (ARCHITECTURE.md §7.2).

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use super::corners::HoleCorners;
use super::wall::Wall;
use super::{OhError, SpacingLaw};
use crate::planar::{Point, cumsum, norm, sub};
use crate::spacing_law::{Mark, Spacing1D, icount, law_pieces, visible_marks};

/// Corners turning at least this much (degrees) are cusps.
pub const CUSP_DEG: f64 = 120.0;
/// Cusp wall spacing is at most this many first-layer heights.
pub const CUSP_FACTOR: f64 = 2.5;
/// A lower or upper arc whose law at a hole corner exceeds this multiple of the adjacent LE or
/// TE arc's end interval grades into it (the D42 bulk target).
pub const CORNER_STEP: f64 = 3.0;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct WallNodes {
    /// Arclength of each node, unwrapped into `[s_P1, s_P1 + length)`.
    pub s_m: Vec<f64>,
    pub points: Vec<Point>,
    pub n_s: usize,
    pub n_e: usize,
    /// Continuous counts of the lower, TE, upper and LE arcs at the maximum spacing.
    pub raw_counts: [f64; 4],
    /// Loop arclength of the lower and upper TE landmarks (equal for a closed TE) and the loop
    /// length; the LE is at arclength 0.
    pub trailing_edge_m: [f64; 2],
    pub length_m: f64,
    /// The choices that placed the lower, TE, upper and LE arcs.
    pub arcs: Vec<ArcChoice>,
}

/// How an arc's spacing was fitted to its interval count.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum ArcMode {
    /// The law at the maximum tangential spacing (it fits, or is imposed).
    Law,
    /// A lowered plateau graded back to the law at the arc ends (D37).
    Graded,
    /// A lowered plateau without the grading ramps.
    Ungraded,
    /// Uniform spacing (even the lowest plateau is too coarse).
    Uniform,
}

/// The choices that place one wall arc: its mode, the interval count of each sub-arc between
/// sharp corners and landmarks, and the interior node fractions of each sub-arc as placed.
/// Imposed on another span ([`super::FixedLayout::arcs`]), the mode and counts are kept and, with
/// `impose_fractions`, the fractions too (ARCHITECTURE.md §7.3).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ArcChoice {
    pub mode: ArcMode,
    pub ints: Vec<usize>,
    pub fractions: Vec<Vec<f64>>,
    pub impose_fractions: bool,
}

impl WallNodes {
    /// Largest tangential wall interval (the planned spacing D32 judges) and its first node.
    pub fn max_interval(&self) -> (usize, f64) {
        let n = self.points.len();
        let mut best = (0, 0.0_f64);
        for k in 0..n {
            let length = norm(sub(self.points[(k + 1) % n], self.points[k]));
            if length > best.1 {
                best = (k, length);
            }
        }
        best
    }

    /// The wall nodes (ring indices) of the lower side counterclockwise from the LE node to the
    /// lower TE node, and of the upper side clockwise from the LE node to the upper TE node.
    pub fn sides(&self) -> Result<[Vec<usize>; 2], OhError> {
        let (n, length) = (self.s_m.len(), self.length_m);
        let node = |target: f64| {
            let (k, gap) = self
                .s_m
                .iter()
                .map(|s| ((s - target + 0.5 * length).rem_euclid(length) - 0.5 * length).abs())
                .enumerate()
                .min_by(|a, b| a.1.total_cmp(&b.1))
                .expect("wall nodes");
            if gap > 1e-12 * length {
                return Err(OhError::Invariant(format!(
                    "the landmark at s = {target} m is not a wall node"
                )));
            }
            Ok(k)
        };
        let leading = node(0.0)?;
        let [lower_te, upper_te] = [
            node(self.trailing_edge_m[0])?,
            node(self.trailing_edge_m[1])?,
        ];
        let mut lower = vec![leading];
        while lower[lower.len() - 1] != lower_te {
            lower.push((lower[lower.len() - 1] + 1) % n);
        }
        let mut upper = vec![leading];
        while upper[upper.len() - 1] != upper_te {
            upper.push((upper[upper.len() - 1] + n - 1) % n);
        }
        Ok([lower, upper])
    }
}

/// Curvature limit at every vertex: the largest `h` with `h Θ(h) / 4 ≤ δ`, `Θ(h)` the turning
/// within `±h/2` with sharp corners excluded.
fn fidelity_marks(wall: &Wall<'_>, law: &SpacingLaw, sharp_deg: f64, delta: f64) -> Vec<Mark> {
    let m = wall.points.len();
    let theta_v = wall
        .turning
        .iter()
        .map(|t| {
            if t.abs() >= sharp_deg {
                0.0
            } else {
                t.abs().to_radians()
            }
        })
        .collect::<Vec<_>>();
    let s = &wall.sig[..m];
    let lw = wall.length;
    let s3 = s
        .iter()
        .map(|v| v - lw)
        .chain(s.iter().copied())
        .chain(s.iter().map(|v| v + lw))
        .collect::<Vec<_>>();
    let tiled = theta_v
        .iter()
        .chain(theta_v.iter())
        .chain(theta_v.iter())
        .copied()
        .collect::<Vec<_>>();
    let mut cumulative = Vec::with_capacity(3 * m + 1);
    cumulative.push(0.0);
    cumulative.extend(cumsum(&tiled));
    let theta = |c: f64, h: f64| {
        let lo = s3.partition_point(|v| *v < c - 0.5 * h);
        let hi = s3.partition_point(|v| *v <= c + 0.5 * h);
        cumulative[hi] - cumulative[lo]
    };
    let mut out = Vec::new();
    for &c in s {
        let ok = |h: f64| h * theta(c, h) / 4.0 <= delta;
        let mut lo = 1e-3 * law.le_te_m;
        let mut hi = law.max_tangential_m;
        let ok_hi = ok(hi);
        for _ in 0..60 {
            let mid = 0.5 * (lo + hi);
            if ok(mid) {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        let h = if ok_hi { law.max_tangential_m } else { lo };
        if h < law.max_tangential_m * (1.0 - 1e-9) {
            out.push((c, h.max(law.le_te_m)));
        }
    }
    out
}

/// The vertices turning at least [`CUSP_DEG`] (cusps).
pub(crate) fn cusp_vertices(wall: &Wall<'_>) -> Vec<usize> {
    let m = wall.points.len();
    (0..m).filter(|&k| wall.turning[k] >= CUSP_DEG).collect()
}

/// Arclength of the cusps (vertices turning at least [`CUSP_DEG`]); the marks depend on the first
/// layer only through them.
pub(crate) fn cusps(wall: &Wall<'_>) -> Vec<f64> {
    cusp_vertices(wall)
        .into_iter()
        .map(|k| wall.sig[k])
        .collect()
}

/// Marks of the tangential law: LE, TE corners and sharp corners at the LE/TE spacing, cusps at
/// `min(s_le, 2.5 h_w)`, the fidelity marks at curvature tolerance `delta`; replicated at
/// `±length`, hidden marks removed. `cusp_at` names the cusp vertices instead of the wall's own
/// (a stacked row's, the same at every span, so the cusp spacing cannot switch between spans whose
/// corner turns either side of [`CUSP_DEG`]).
pub(crate) fn loop_marks(
    wall: &Wall<'_>,
    law: &SpacingLaw,
    sharp_deg: f64,
    delta: f64,
    cusp_at: Option<&[usize]>,
) -> Vec<Mark> {
    let cusps = match cusp_at {
        Some(vertices) => vertices.iter().map(|&k| wall.sig[k]).collect(),
        None => cusps(wall),
    };
    let h_cusp = law.le_te_m.min(CUSP_FACTOR * law.first_layer_m);
    let mut landmarks = vec![0.0, wall.s_tel, wall.s_teu];
    landmarks.extend(wall.sharp.iter().copied());
    landmarks.sort_by(|a, b| a.partial_cmp(b).expect("finite landmark"));
    landmarks.dedup();
    let mut base = landmarks
        .iter()
        .map(|&s| {
            (
                s,
                if cusps.contains(&s) {
                    h_cusp
                } else {
                    law.le_te_m
                },
            )
        })
        .collect::<Vec<_>>();
    base.extend(fidelity_marks(wall, law, sharp_deg, delta));
    let mut all = Vec::with_capacity(3 * base.len());
    for shift in [-wall.length, 0.0, wall.length] {
        all.extend(base.iter().map(|&(s, h)| (s + shift, h)));
    }
    visible_marks(&all, law.growth - 1.0)
}

fn arc_law(a: f64, b: f64, marks: &[Mark], law: &SpacingLaw, cap: f64) -> Spacing1D {
    law_pieces(a, b, marks, law.growth, cap, true)
}

/// Lines `h0 + slope (s - s0)` that grade a lowered plateau back to the law spacing at the arc
/// ends `a` and `b`.
type GradeLines = [(f64, f64, f64); 2];

/// The upper envelope of `base` and `lines` on `base`'s range; linear between the breakpoints of
/// `base`, the line crossings and the base crossings, so it stays exactly integrable.
fn upper_envelope(base: &Spacing1D, lines: &GradeLines) -> Spacing1D {
    let line = |(s0, h0, slope): (f64, f64, f64), x: f64| h0 + slope * (x - s0);
    let (a, b) = (base.s[0], base.s[base.s.len() - 1]);
    let mut candidates = base.s.clone();
    for p in 0..base.s.len() - 1 {
        let (sa, sb, ha, hb) = (base.s[p], base.s[p + 1], base.h[p], base.h[p + 1]);
        let piece_slope = (hb - ha) / (sb - sa);
        for &l in lines {
            let denominator = l.2 - piece_slope;
            if denominator != 0.0 {
                let x = sa + (ha - line(l, sa)) / denominator;
                if sa < x && x < sb {
                    candidates.push(x);
                }
            }
        }
    }
    let [first, second] = *lines;
    if first.2 != second.2 {
        let x =
            (second.1 - first.1 + first.2 * first.0 - second.2 * second.0) / (first.2 - second.2);
        if a < x && x < b {
            candidates.push(x);
        }
    }
    candidates.sort_by(|x, y| x.partial_cmp(y).expect("finite breakpoint"));
    candidates.dedup();
    let base_at = |x: f64| {
        let p = base
            .s
            .partition_point(|v| *v <= x)
            .saturating_sub(1)
            .min(base.s.len() - 2);
        let (sa, sb, ha, hb) = (base.s[p], base.s[p + 1], base.h[p], base.h[p + 1]);
        ha + (hb - ha) * (x - sa) / (sb - sa)
    };
    let h = candidates
        .iter()
        .map(|&x| lines.iter().fold(base_at(x), |v, l| v.max(line(*l, x))))
        .collect();
    Spacing1D { s: candidates, h }
}

/// Nodes of the arc `[a, b]` with exactly `n` intervals: the law capped at the largest plateau that
/// gives `n` intervals, sharp corners inside the arc as nodes (largest-remainder allocation).
///
/// With `grading`, a lowered plateau is graded back to the law spacing at the arc ends:
/// `h = min(law, max(cap, law(end) - (g - 1) d_end))`, which, the law being `(g - 1)`-Lipschitz,
/// is the upper envelope of the capped law and the two end lines; an arc too short to hold `n`
/// intervals with both ramps keeps the ungraded placement.
///
/// An imposed `choice` keeps its mode and sub-arc counts, and with `impose_fractions` places the
/// nodes at its fractions without evaluating the law. Returns the nodes and the choice made.
#[allow(clippy::too_many_arguments)]
fn equalized_nodes(
    a: f64,
    b: f64,
    n: usize,
    marks: &[Mark],
    law: &SpacingLaw,
    sharp: &[f64],
    grading: bool,
    choice: Option<&ArcChoice>,
) -> (Vec<f64>, ArcChoice) {
    let mut cuts = vec![a];
    cuts.extend(sharp.iter().copied().filter(|&s| a < s && s < b));
    cuts.push(b);
    if let Some(choice) = choice
        && choice.impose_fractions
        && cuts.len() - 1 == choice.fractions.len()
        && choice.ints.iter().sum::<usize>() == n
    {
        let mut out = vec![a];
        for (w, fractions) in cuts.windows(2).zip(&choice.fractions) {
            out.extend(fractions.iter().map(|x| w[0] + x * (w[1] - w[0])));
            out.push(w[1]);
        }
        return (out, choice.clone());
    }
    let target = n as f64;
    let full = arc_law(a, b, marks, law, law.max_tangential_m);
    let capped = |lines: Option<&GradeLines>, lo: f64, hi: f64, cap: f64| {
        let base = arc_law(lo, hi, marks, law, cap);
        match lines {
            Some(lines) => upper_envelope(&base, lines),
            None => base,
        }
    };
    // The largest plateau that still gives `n` intervals (None: even the lowest is too coarse).
    let lowered_cap = |lines: Option<&GradeLines>| {
        let mut lo = law.le_te_m.min((b - a) / target);
        let mut hi = law.max_tangential_m;
        if capped(lines, a, b, lo).count() < target {
            return None;
        }
        for _ in 0..200 {
            let mid = 0.5 * (lo + hi);
            // Once the midpoint stops moving the remaining steps cannot change `lo`.
            if mid == lo || mid == hi {
                break;
            }
            if capped(lines, a, b, mid).count() >= target {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        Some(lo)
    };
    let forced = choice.map(|c| c.mode);
    let law_fits = full.count() >= target - 1e-12;
    let (lines, cap, mode) = if forced == Some(ArcMode::Law) || (forced.is_none() && law_fits) {
        (None, Some(law.max_tangential_m), ArcMode::Law)
    } else {
        let k = law.growth - 1.0;
        let graded: GradeLines = [(a, full.h[0], -k), (b, full.h[full.h.len() - 1], k)];
        let try_graded =
            grading && forced != Some(ArcMode::Ungraded) && forced != Some(ArcMode::Uniform);
        // An arc too short for both grading ramps keeps the ungraded placement.
        match try_graded.then(|| lowered_cap(Some(&graded))).flatten() {
            Some(cap) => (
                Some(graded),
                Some(cap.min(law.max_tangential_m)),
                ArcMode::Graded,
            ),
            None => {
                let cap = if forced == Some(ArcMode::Uniform) {
                    None
                } else {
                    lowered_cap(None)
                };
                let mode = if cap.is_some() {
                    ArcMode::Ungraded
                } else {
                    ArcMode::Uniform
                };
                (None, cap, mode)
            }
        }
    };
    let subs = cuts
        .windows(2)
        .map(|w| match cap {
            Some(cap) => capped(lines.as_ref(), w[0], w[1], cap),
            None => Spacing1D::uniform(w[0], w[1]),
        })
        .collect::<Vec<_>>();
    let continuous = subs.iter().map(Spacing1D::count).collect::<Vec<_>>();
    let total = crate::planar::pairwise_sum(&continuous);
    let continuous = continuous
        .iter()
        .map(|c| c * target / total)
        .collect::<Vec<_>>();
    let mut ints = continuous
        .iter()
        .map(|c| (c.floor() as i64).max(1))
        .collect::<Vec<_>>();
    let n_i = n as i64;
    while ints.iter().sum::<i64>() < n_i {
        let mut best = 0;
        for k in 1..ints.len() {
            if continuous[k] - ints[k] as f64 > continuous[best] - ints[best] as f64 {
                best = k;
            }
        }
        ints[best] += 1;
    }
    while ints.iter().sum::<i64>() > n_i {
        let mut best = None;
        for k in 0..ints.len() {
            if ints[k] <= 1 {
                continue;
            }
            let rem = continuous[k] - ints[k] as f64;
            match best {
                None => best = Some(k),
                Some(j) if rem < continuous[j] - ints[j] as f64 => best = Some(k),
                _ => {}
            }
        }
        ints[best.expect("an arc with more than one interval")] -= 1;
    }
    if let Some(choice) = choice
        && choice.ints.len() == ints.len()
        && choice.ints.iter().sum::<usize>() == n
    {
        ints = choice.ints.iter().map(|v| *v as i64).collect();
    }
    let mut out = vec![a];
    let mut fractions = Vec::with_capacity(subs.len());
    for (sub, count) in subs.iter().zip(&ints) {
        let nodes = sub.nodes(*count as usize);
        let (lo, hi) = (nodes[0], nodes[nodes.len() - 1]);
        fractions.push(
            nodes[1..nodes.len() - 1]
                .iter()
                .map(|x| (x - lo) / (hi - lo))
                .collect(),
        );
        out.extend(nodes.into_iter().skip(1));
    }
    let made = ArcChoice {
        mode,
        ints: ints.iter().map(|v| *v as usize).collect(),
        fractions,
        impose_fractions: false,
    };
    (out, made)
}

/// The marks of a wall: none when every arc's fractions are imposed, else [`loop_marks`].
pub(crate) fn marks_for(
    wall: &Wall<'_>,
    law: &SpacingLaw,
    sharp_deg: f64,
    delta: f64,
    arcs: Option<&[ArcChoice]>,
) -> Vec<Mark> {
    let imposed = arcs.is_some_and(|a| a.len() == 4 && a.iter().all(|c| c.impose_fractions));
    if imposed {
        Vec::new()
    } else {
        loop_marks(wall, law, sharp_deg, delta, None)
    }
}

/// The marks that grade a lower or upper arc `[a, b]` into the LE or TE arc's end intervals
/// `[at a, at b]` where its law there exceeds [`CORNER_STEP`] times them: `(corner, g × interval)`.
fn corner_marks(a: f64, b: f64, ends: [f64; 2], marks: &[Mark], law: &SpacingLaw) -> Vec<Mark> {
    let own = arc_law(a, b, marks, law, law.max_tangential_m);
    let at = [own.h[0], own.h[own.h.len() - 1]];
    [(a, at[0], ends[0]), (b, at[1], ends[1])]
        .into_iter()
        .filter(|(_, h, end)| *h > CORNER_STEP * end)
        .map(|(s, _, end)| (s, law.growth * end))
        .collect()
}

/// Wall nodes from the corners and the law's `marks`: counts from the law (or `counts`), each arc
/// placed by [`equalized_nodes`] (or by its imposed choice in `arcs`).
#[allow(clippy::too_many_arguments)]
pub(crate) fn wall_nodes(
    wall: &Wall<'_>,
    corners: &HoleCorners,
    law: &SpacingLaw,
    marks: &[Mark],
    grading: bool,
    counts: Option<(usize, usize)>,
    arcs: Option<&[ArcChoice]>,
) -> Result<WallNodes, OhError> {
    let [s1, s2, s3, s4] = corners.s_m;
    let lw = wall.length;
    let spans = [(s1, s2), (s2, s3), (s3, s4), (s4, s1 + lw)];
    let mut raw = spans.map(|(a, b)| arc_law(a, b, marks, law, law.max_tangential_m).count());
    let n_e = counts.map_or(icount(raw[3]).max(icount(raw[1])).max(2), |c| c.1);
    let mut sharp_all = wall.sharp.clone();
    sharp_all.extend([0.0, wall.s_tel, wall.s_teu]);
    sharp_all.sort_by(|a, b| a.partial_cmp(b).expect("finite sharp corner"));
    sharp_all.dedup();
    let mut unwrapped = sharp_all.clone();
    unwrapped.extend(sharp_all.iter().map(|x| x + lw));
    let place = |index: usize, n: usize, marks: &[Mark]| {
        let arc = spans[index];
        let choice = arcs.and_then(|a| a.get(index));
        equalized_nodes(arc.0, arc.1, n, marks, law, &unwrapped, grading, choice)
    };
    // The LE and TE arcs first: the lower and upper arcs grade into their end intervals.
    let te = place(1, n_e, marks);
    let le = place(3, n_e, marks);
    let first = |nodes: &[f64]| nodes[1] - nodes[0];
    let last = |nodes: &[f64]| nodes[nodes.len() - 1] - nodes[nodes.len() - 2];
    let side_marks = [
        corner_marks(s1, s2, [last(&le.0), first(&te.0)], marks, law),
        corner_marks(s3, s4, [last(&te.0), first(&le.0)], marks, law),
    ];
    let side_law = side_marks.map(|extra| {
        (!extra.is_empty()).then(|| {
            let mut all = marks.to_vec();
            all.extend(extra);
            visible_marks(&all, law.growth - 1.0)
        })
    });
    for (side, index) in [0, 2].into_iter().enumerate() {
        if let Some(all) = &side_law[side] {
            let (a, b) = spans[index];
            raw[index] = arc_law(a, b, all, law, law.max_tangential_m).count();
        }
    }
    let n_s = counts.map_or(icount(raw[0]).max(icount(raw[2])).max(2), |c| c.0);
    let lower = place(0, n_s, side_law[0].as_deref().unwrap_or(marks));
    let upper = place(2, n_s, side_law[1].as_deref().unwrap_or(marks));
    let mut s = Vec::with_capacity(2 * (n_s + n_e));
    let mut chosen = Vec::with_capacity(4);
    for (nodes, made) in [lower, te, upper, le] {
        s.extend_from_slice(&nodes[..nodes.len() - 1]);
        chosen.push(made);
    }
    let points = s
        .iter()
        .map(|&value| wall.eval(value))
        .collect::<Result<Vec<_>, _>>()?;
    for &corner in &sharp_all {
        let nearest = s
            .iter()
            .map(|&value| ((value - corner + 0.5 * lw).rem_euclid(lw) - 0.5 * lw).abs())
            .fold(f64::INFINITY, f64::min);
        if nearest > 1e-12 * lw {
            return Err(OhError::Invariant(format!(
                "sharp corner at s = {corner} m is not a wall node"
            )));
        }
    }
    Ok(WallNodes {
        s_m: s,
        points,
        n_s,
        n_e,
        raw_counts: raw,
        trailing_edge_m: [wall.s_tel, wall.s_teu],
        length_m: lw,
        arcs: chosen,
    })
}
