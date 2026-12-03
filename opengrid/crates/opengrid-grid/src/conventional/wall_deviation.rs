//! Control straight blade faces against the sealed piecewise-linear source between wall nodes.

use std::cmp::Reverse;
use std::collections::BinaryHeap;
use std::time::Instant;

use opengrid_topo::WallDeviation;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use super::wall::Wall;
use super::{
    ArcChoice, FixedLayout, LayoutCounts, OhError, OhParams, OhSection, SpacingLaw, WallNodes,
    WallStage, plan_wall_base,
};
use crate::planar::{Point, add, norm, scale, sub};

/// The opt-in wall control and the owning section's existing work limits.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct WallDeviationControl {
    pub tolerance: WallDeviation,
    pub max_cells: usize,
    pub wall_s: f64,
}

impl WallDeviationControl {
    pub fn check_time(self, elapsed_s: f64) -> Result<(), OhError> {
        if elapsed_s > self.wall_s {
            return Err(OhError::Spec(format!(
                "wall-deviation section exceeded its wall-time budget of {} s ({elapsed_s} s elapsed)",
                self.wall_s
            )));
        }
        Ok(())
    }

    pub(super) fn check_cells(self, lower_bound: usize) -> Result<(), OhError> {
        if lower_bound > self.max_cells {
            return Err(OhError::CellBudget {
                predicted: lower_bound,
                budget: self.max_cells,
            });
        }
        Ok(())
    }
}

/// Maximum equal-arclength displacement from the canonical polyline on all final straight wall faces.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WallDeviationReport {
    pub basis: WallDeviationBasis,
    pub limit_m: f64,
    pub maximum_m: f64,
    pub correction_rounds: usize,
}

/// Geometry and correspondence used for the reported displacement.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum WallDeviationBasis {
    CanonicalPlanarPolylineAtEqualArclength,
}

/// On each source segment the difference from the linear face at equal arclength is affine.
/// Its norm attains its maximum at one of the two endpoints, including at the loop seam.
fn face_error(wall: &Wall<'_>, lo: f64, hi: f64, a: Point, b: Point) -> Result<f64, OhError> {
    let direction = sub(b, a);
    let error = |s, p| norm(sub(p, add(a, scale(direction, (s - lo) / (hi - lo)))));
    let mut maximum = error(lo, wall.eval(lo)?).max(error(hi, wall.eval(hi)?));
    let first_lap = (lo / wall.length).floor() as i32;
    let last_lap = (hi / wall.length).floor() as i32;
    for lap in first_lap..=last_lap {
        let offset = f64::from(lap) * wall.length;
        let knots = &wall.sig[..wall.points.len()];
        let first = knots.partition_point(|s| s + offset <= lo);
        let last = knots.partition_point(|s| s + offset < hi);
        for k in first..last {
            maximum = maximum.max(error(knots[k] + offset, wall.points[k]));
        }
    }
    Ok(maximum)
}

fn bounds(nodes: &WallNodes, i: usize) -> (f64, f64) {
    (
        nodes.s_m[i],
        nodes
            .s_m
            .get(i + 1)
            .copied()
            .unwrap_or(nodes.s_m[0] + nodes.length_m),
    )
}

fn measure(wall: &Wall<'_>, nodes: &WallNodes) -> Result<f64, OhError> {
    let mut maximum = 0.0_f64;
    for (i, &a) in nodes.points.iter().enumerate() {
        let (lo, hi) = bounds(nodes, i);
        let b = nodes.points[(i + 1) % nodes.points.len()];
        maximum = maximum.max(face_error(wall, lo, hi, a, b)?);
    }
    Ok(maximum)
}

/// Keep the original nodes and landmarks. Subdivide only failing faces; at most one new
/// wall node per split. The first ring already needs at least one cell per wall face.
fn corrected_layout(
    wall: &Wall<'_>,
    nodes: &WallNodes,
    limit: f64,
    control: WallDeviationControl,
    start: Instant,
) -> Result<FixedLayout, OhError> {
    let mut nfaces = nodes.points.len();
    let mut index = 0;
    let mut arcs: Vec<Vec<Vec<f64>>> = Vec::new();
    for arc in &nodes.arcs {
        let mut subarcs = Vec::new();
        for &count in &arc.ints {
            let mut knots = vec![nodes.s_m[index]];
            for i in index..index + count {
                let mut stack = vec![bounds(nodes, i)];
                while let Some((lo, hi)) = stack.pop() {
                    control.check_time(start.elapsed().as_secs_f64())?;
                    if face_error(wall, lo, hi, wall.eval(lo)?, wall.eval(hi)?)? <= limit {
                        knots.push(hi);
                    } else {
                        let mid = lo + 0.5 * (hi - lo);
                        if !(mid > lo && mid < hi) {
                            return Err(OhError::Spec(
                                "wall-deviation allowance is below arclength precision".into(),
                            ));
                        }
                        nfaces += 1;
                        control.check_cells(nfaces)?;
                        stack.extend([(mid, hi), (lo, mid)]);
                    }
                }
            }
            index += count;
            subarcs.push(knots);
        }
        arcs.push(subarcs);
    }
    let mut counts = [0; 4];
    for (a, b) in [(0, 2), (1, 3)] {
        let size = |i: usize| arcs[i].iter().map(|s| s.len() - 1).sum::<usize>();
        let target = size(a).max(size(b));
        let extra = size(a).abs_diff(size(b));
        nfaces += extra;
        control.check_cells(nfaces)?;
        for i in [a, b] {
            let current = arcs[i].iter().map(|s| s.len() - 1).sum::<usize>();
            if current < target {
                balance(&mut arcs[i], target - current, control, start)?;
            }
            counts[i] = target;
        }
    }
    let choices = arcs
        .into_iter()
        .zip(&nodes.arcs)
        .map(|(subarcs, original)| ArcChoice {
            mode: original.mode,
            impose_fractions: true,
            ints: subarcs.iter().map(|s| s.len() - 1).collect(),
            fractions: subarcs
                .iter()
                .map(|s| {
                    let lo = s[0];
                    let hi = s[s.len() - 1];
                    s[1..s.len() - 1]
                        .iter()
                        .map(|x| (x - lo) / (hi - lo))
                        .collect()
                })
                .collect(),
        })
        .collect();
    Ok(FixedLayout {
        counts: Some(LayoutCounts {
            n_s: counts[0],
            n_e: counts[1],
            layers: 0,
            n_lo: 0,
            n_in: 0,
            n_out: 0,
        }),
        arcs: Some(choices),
        ..Default::default()
    })
}

/// Split the longest remaining interval, choosing the earliest on ties. Positive finite
/// arclength differences have the same ordering as their IEEE-754 bit representations.
fn balance(
    subarcs: &mut [Vec<f64>],
    extra: usize,
    control: WallDeviationControl,
    start: Instant,
) -> Result<(), OhError> {
    let entry = |i: usize, lo: f64, hi: f64| {
        (
            (hi - lo).to_bits(),
            Reverse(i),
            Reverse(lo.to_bits()),
            hi.to_bits(),
        )
    };
    let mut heap = BinaryHeap::new();
    for (i, knots) in subarcs.iter().enumerate() {
        heap.extend(knots.windows(2).map(|w| entry(i, w[0], w[1])));
    }
    for _ in 0..extra {
        control.check_time(start.elapsed().as_secs_f64())?;
        let (_, Reverse(i), Reverse(lo), hi) = heap.pop().expect("nonempty wall arc");
        let (lo, hi) = (f64::from_bits(lo), f64::from_bits(hi));
        let mid = lo + 0.5 * (hi - lo);
        if !(mid > lo && mid < hi) {
            return Err(OhError::Spec(
                "wall-arc balance exceeds arclength precision".into(),
            ));
        }
        subarcs[i].push(mid);
        heap.extend([entry(i, lo, mid), entry(i, mid, hi)]);
    }
    for knots in subarcs {
        knots.sort_unstable_by(f64::total_cmp);
    }
    Ok(())
}

pub(super) fn plan(
    section: &OhSection,
    law: &SpacingLaw,
    params: &OhParams,
    control: WallDeviationControl,
) -> Result<WallStage, OhError> {
    let start = Instant::now();
    if section.analytic.is_some() || section.span_eta.is_some() {
        return Err(OhError::Spec(
            "wall-deviation correction requires an independent piecewise-linear section".into(),
        ));
    }
    let source = Wall::new(section, params.sharp_deg)?;
    let mut fixed = FixedLayout::default();
    // The D32 first-layer rule can change the relative allowance when the new nodes are placed.
    // Always remeasure the returned nodes and the resolved height, including on the last round.
    for round in 0..=6 {
        let mut stage = plan_wall_base(section, law, params, &fixed)?;
        control.check_cells(stage.wall_nodes.points.len())?;
        let limit = control.tolerance.metres(stage.law.first_layer_m);
        if !(limit.is_finite() && limit > 0.0) {
            return Err(OhError::Spec(
                "the resolved wall-deviation allowance must be finite and positive".into(),
            ));
        }
        let maximum = measure(&source, &stage.wall_nodes)?;
        control.check_time(start.elapsed().as_secs_f64())?;
        if maximum <= limit {
            stage.wall_deviation = Some(WallDeviationReport {
                basis: WallDeviationBasis::CanonicalPlanarPolylineAtEqualArclength,
                limit_m: limit,
                maximum_m: maximum,
                correction_rounds: round,
            });
            return Ok(stage);
        }
        if round != 6 {
            fixed = corrected_layout(&source, &stage.wall_nodes, limit, control, start)?;
        }
    }
    Err(OhError::Spec(
        "the corrected wall failed its measured deviation limit after six rounds".into(),
    ))
}
