//! The span-consistent envelope layout of a row (ARCHITECTURE.md §7.3), planned in one pass:
//! every control span's wall, corner frame and marks are evaluated once, and a change of the first
//! layer re-plans only what depends on it (the probe rings and passage counts).

use std::time::Instant;

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use super::stream::SpanSection;
use super::{StackError, at_span};
use crate::conventional::corners::{self, CornerFrame};
use crate::conventional::wall::Wall;
use crate::conventional::wall_nodes::{self, cusp_vertices, loop_marks};
use crate::conventional::{
    ArcChoice, FACING_BETAS, FixedLayout, HoleCorners, LayoutCounts, OhParams, SpacingLaw,
    WallNodes, WallStage, initial_grid, plan_counts_with, plan_ring_with, plan_wall_with,
    select_interior_station_columns,
};
use crate::spacing_law::Mark;

/// Control spans of the corner and wall-fraction interpolation (uniform in η).
pub const CONTROL_SPANS: usize = 17;
/// Probe controls: the envelope counts, the β minimax and the C2 solves.
pub const PROBE_SPANS: [f64; 5] = [0.0, 0.25, 0.5, 0.75, 1.0];
/// The control the channel feet are continued from.
pub const REFERENCE_SPAN: f64 = 0.5;

/// What a probe control's own (free) plan chose, and the crossing angles of every β there.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ProbePlan {
    pub eta: f64,
    pub control: usize,
    /// The facing rule's β of the LE and TE pairs at this span.
    pub free_betas: [f64; 2],
    /// `[β][LE pair, TE pair]` worst crossing angle (degrees) at each β of `FACING_BETAS`.
    pub angles_deg: [[f64; 2]; 5],
    /// Largest tangential wall interval of the free plan.
    pub max_wall_interval_m: f64,
    /// Counts of this span's plan under the row's β (the envelope's inputs).
    pub counts: LayoutCounts,
}

/// The span-consistent layout: one β per crossing pair, the envelope counts, the corners and wall
/// fractions of every control span, interpolated in η at any span.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct RowLayout {
    pub betas: [f64; 2],
    pub counts: LayoutCounts,
    pub control_etas: Vec<f64>,
    pub reference: usize,
    pub probes: Vec<ProbePlan>,
    /// Continued channel feet of every control (side fractions).
    pub feet: Vec<[f64; 4]>,
    /// Corner side fractions of every control.
    pub corners: Vec<[f64; 4]>,
    /// The reference control's arc choices under the envelope counts.
    pub arcs: Vec<ArcChoice>,
    /// Every control's arc choices with their node fractions.
    pub wall_fractions: Vec<Vec<ArcChoice>>,
    /// Curvature-mark tolerance the wall nodes were planned with (m).
    pub fidelity_tolerance_m: f64,
    /// Common streamwise column selected for each exact internal station.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub interior_station_columns: Vec<usize>,
    /// Each control's hole corners attached to a sharp wall vertex (its rank among the wall's sharp
    /// vertices).
    #[serde(skip)]
    pub corner_sharp: Vec<[Option<usize>; 4]>,
}

/// The bracketing controls of `eta` and its weight between them (clamped at the ends).
fn bracket(etas: &[f64], eta: f64) -> (usize, f64) {
    let k = etas.partition_point(|e| *e <= eta).clamp(1, etas.len() - 1);
    let (e0, e1) = (etas[k - 1], etas[k]);
    (k, ((eta - e0) / (e1 - e0)).clamp(0.0, 1.0))
}

impl RowLayout {
    /// Corner fractions linearly interpolated in η between the two nearest controls.
    pub fn corners_at(&self, eta: f64) -> [f64; 4] {
        let (k, w) = bracket(&self.control_etas, eta);
        let (a, b) = (self.corners[k - 1], self.corners[k]);
        [0, 1, 2, 3].map(|i| a[i] + w * (b[i] - a[i]))
    }

    /// Arc choices with node fractions linearly interpolated in η, imposed.
    pub fn arcs_at(&self, eta: f64) -> Vec<ArcChoice> {
        let (k, w) = bracket(&self.control_etas, eta);
        self.wall_fractions[k - 1]
            .iter()
            .zip(&self.wall_fractions[k])
            .map(|(x, y)| ArcChoice {
                mode: x.mode,
                ints: x.ints.clone(),
                fractions: x
                    .fractions
                    .iter()
                    .zip(&y.fractions)
                    .map(|(fx, fy)| fx.iter().zip(fy).map(|(u, v)| u + w * (v - u)).collect())
                    .collect(),
                impose_fractions: true,
            })
            .collect()
    }

    fn fixed(
        &self,
        corners: [f64; 4],
        arcs: Vec<ArcChoice>,
        corner_sharp: Option<[Option<usize>; 4]>,
    ) -> FixedLayout {
        FixedLayout {
            betas: Some(self.betas),
            foot_hints: None,
            corner_fractions: Some(corners),
            counts: Some(self.counts),
            arcs: Some(arcs),
            fidelity_tolerance_m: Some(self.fidelity_tolerance_m),
            interior_station_columns: self.interior_station_columns.clone(),
            corner_sharp,
        }
    }

    /// The hole corners both bracketing controls attach to the same sharp vertex.
    fn corner_sharp_at(&self, eta: f64) -> Option<[Option<usize>; 4]> {
        if self.corner_sharp.is_empty() {
            return None;
        }
        let (k, _) = bracket(&self.control_etas, eta);
        let (a, b) = (self.corner_sharp[k - 1], self.corner_sharp[k]);
        Some([0, 1, 2, 3].map(|i| if a[i] == b[i] { a[i] } else { None }))
    }

    /// The layout imposed at span `eta` (corners and wall fractions interpolated).
    pub fn fixed_at(&self, eta: f64) -> FixedLayout {
        self.fixed(
            self.corners_at(eta),
            self.arcs_at(eta),
            self.corner_sharp_at(eta),
        )
    }

    /// The layout imposed at control `index` (its own corners, its wall fractions as at its η).
    pub fn fixed_at_control(&self, index: usize) -> FixedLayout {
        let eta = self.control_etas[index];
        let sharp = self.corner_sharp.get(index).copied();
        self.fixed(self.corners[index], self.arcs_at(eta), sharp)
    }

    /// Largest tangential wall interval of the probes' free plans.
    pub fn max_probe_wall_interval(&self) -> f64 {
        self.probes
            .iter()
            .map(|p| p.max_wall_interval_m)
            .fold(0.0, f64::max)
    }
}

/// Wall time of the planner's parts (seconds).
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct LayoutTimings {
    pub feet_s: f64,
    pub frames_s: f64,
    pub marks_s: f64,
    pub wall_nodes_s: f64,
    pub rings_s: f64,
    /// Wall-level plans computed (1 unless a control has cusps and the first layer changed).
    pub wall_plans: usize,
    /// Calls of [`LayoutPlanner::plan`].
    pub plans: usize,
}

/// The first-layer-independent part of a layout.
struct WallPlan {
    /// First layer the plan was made at, when some control has cusps (their spacing follows it).
    key: Option<u64>,
    probes: Vec<ProbePlan>,
    betas: [f64; 2],
    /// Each probe's corners and wall nodes under the row's β, free counts.
    counted: Vec<(HoleCorners, WallNodes)>,
    n_s: usize,
    n_e: usize,
    corners: Vec<[f64; 4]>,
    arcs: Vec<ArcChoice>,
    wall_fractions: Vec<Vec<ArcChoice>>,
    /// Each control's hole corners on a sharp wall vertex (its rank).
    attached: Vec<[Option<usize>; 4]>,
}

/// Plans the layout of a row's control spans; keeps everything the first layer does not change.
pub struct LayoutPlanner<'a> {
    controls: &'a [SpanSection],
    params: OhParams,
    tolerance_m: f64,
    probe_index: Vec<usize>,
    reference: usize,
    feet: Option<Vec<[f64; 4]>>,
    cusps: Option<Vec<usize>>,
    frames: Option<Vec<CornerFrame>>,
    wall_plan: Option<WallPlan>,
    pub timings: LayoutTimings,
}

fn nearest(etas: &[f64], target: f64) -> usize {
    (0..etas.len())
        .min_by(|a, b| {
            (etas[*a] - target)
                .abs()
                .total_cmp(&(etas[*b] - target).abs())
        })
        .expect("at least one control")
}

/// β of a crossing pair by minimax over the probes: the smallest worst angle, ties to the larger β.
fn minimax(probes: &[ProbePlan], pair: usize) -> f64 {
    let mut best = (f64::INFINITY, 0.0);
    for (b, beta) in FACING_BETAS.iter().enumerate() {
        let worst = probes
            .iter()
            .map(|p| (p.angles_deg[b][pair] * 1e9).round() / 1e9)
            .fold(f64::NEG_INFINITY, f64::max);
        if worst < best.0 || (worst == best.0 && *beta > best.1) {
            best = (worst, *beta);
        }
    }
    best.1
}

impl<'a> LayoutPlanner<'a> {
    /// A planner over `controls` (ascending η) with probes nearest `probe_etas`, the facing,
    /// ring and passage parameters of `params` and curvature-mark tolerance `tolerance_m`.
    pub fn new(
        controls: &'a [SpanSection],
        probe_etas: &[f64],
        params: OhParams,
        tolerance_m: f64,
    ) -> Self {
        let etas: Vec<f64> = controls.iter().map(|c| c.eta).collect();
        Self {
            controls,
            params,
            tolerance_m,
            probe_index: probe_etas.iter().map(|e| nearest(&etas, *e)).collect(),
            reference: nearest(&etas, REFERENCE_SPAN),
            feet: None,
            cusps: None,
            frames: None,
            wall_plan: None,
            timings: LayoutTimings::default(),
        }
    }

    fn wall(&self, index: usize) -> Result<Wall<'a>, StackError> {
        let control = &self.controls[index];
        Wall::new(&control.section, self.params.sharp_deg).map_err(at_span(control.eta))
    }

    fn at(&self, index: usize) -> impl Fn(crate::conventional::OhError) -> StackError + use<> {
        at_span(self.controls[index].eta)
    }

    /// Channel feet continued outward from the reference control (§4.2).
    fn feet(&mut self) -> Result<Vec<[f64; 4]>, StackError> {
        if let Some(feet) = &self.feet {
            return Ok(feet.clone());
        }
        let start = Instant::now();
        let n = self.controls.len();
        let mut feet = vec![[f64::NAN; 4]; n];
        let reference = self.reference;
        let wall = self.wall(reference)?;
        feet[reference] = corners::side_fractions(&wall, corners::channel_feet(&wall, None));
        let order = (reference + 1..n)
            .map(|k| (k, k - 1))
            .chain((0..reference).rev().map(|k| (k, k + 1)));
        for (k, neighbour) in order {
            let wall = self.wall(k)?;
            let hints = feet[neighbour];
            feet[k] = corners::side_fractions(&wall, corners::channel_feet(&wall, Some(hints)));
        }
        self.timings.feet_s += start.elapsed().as_secs_f64();
        self.feet = Some(feet.clone());
        Ok(feet)
    }

    fn frames(&mut self, law: &SpacingLaw) -> Result<Vec<CornerFrame>, StackError> {
        if let Some(frames) = &self.frames {
            return Ok(frames.clone());
        }
        let feet = self.feet()?;
        let start = Instant::now();
        let mut frames = Vec::with_capacity(self.controls.len());
        for (index, hints) in feet.iter().enumerate() {
            let wall = self.wall(index)?;
            frames.push(
                corners::corner_frame(&wall, law, &self.params, Some(*hints))
                    .map_err(self.at(index))?,
            );
        }
        self.timings.frames_s += start.elapsed().as_secs_f64();
        self.frames = Some(frames.clone());
        Ok(frames)
    }

    /// The row's cusps: every vertex that turns past `wall_nodes::CUSP_DEG` at some control, a cusp
    /// at every control.
    fn cusps(&mut self) -> Result<Vec<usize>, StackError> {
        if let Some(cusps) = &self.cusps {
            return Ok(cusps.clone());
        }
        let mut cusps = Vec::new();
        for index in 0..self.controls.len() {
            cusps.extend(cusp_vertices(&self.wall(index)?));
        }
        cusps.sort_unstable();
        cusps.dedup();
        self.cusps = Some(cusps.clone());
        Ok(cusps)
    }

    fn wall_plan(&mut self, law: &SpacingLaw) -> Result<(), StackError> {
        let cusps = self.cusps()?;
        let key = (!cusps.is_empty()).then_some(law.first_layer_m.to_bits());
        if self.wall_plan.as_ref().is_some_and(|plan| plan.key == key) {
            return Ok(());
        }
        let frames = self.frames(law)?;
        let grading = self.params.corner_grading;
        let n = self.controls.len();
        let start = Instant::now();
        let mut marks: Vec<Vec<Mark>> = Vec::with_capacity(n);
        for index in 0..n {
            marks.push(loop_marks(
                &self.wall(index)?,
                law,
                self.params.sharp_deg,
                self.tolerance_m,
                Some(&cusps),
            ));
        }
        self.timings.marks_s += start.elapsed().as_secs_f64();
        let start = Instant::now();
        let nodes = |index: usize,
                     wall: &Wall<'_>,
                     corners: &HoleCorners,
                     counts: Option<(usize, usize)>,
                     arcs: Option<&[ArcChoice]>| {
            wall_nodes::wall_nodes(wall, corners, law, &marks[index], grading, counts, arcs)
                .map_err(self.at(index))
        };
        // Probes: the free plan (rule β) and every β's crossing angles (§4.3).
        let mut probes = Vec::with_capacity(self.probe_index.len());
        let mut free = Vec::with_capacity(self.probe_index.len());
        for &index in &self.probe_index {
            let wall = self.wall(index)?;
            let frame = &frames[index];
            let angles_deg = corners::facing_angles(&wall, frame).map_err(self.at(index))?;
            let corners = corners::corners_in_frame(&wall, frame, &FixedLayout::default())
                .map_err(self.at(index))?;
            let free_nodes = nodes(index, &wall, &corners, None, None)?;
            probes.push(ProbePlan {
                eta: self.controls[index].eta,
                control: index,
                free_betas: [corners.le_pair.beta, corners.te_pair.beta],
                angles_deg,
                max_wall_interval_m: free_nodes.max_interval().1,
                counts: LayoutCounts {
                    n_s: 0,
                    n_e: 0,
                    layers: 0,
                    n_lo: 0,
                    n_in: 0,
                    n_out: 0,
                },
            });
            free.push((corners, free_nodes));
        }
        let betas = [minimax(&probes, 0), minimax(&probes, 1)];
        let at_betas = FixedLayout {
            betas: Some(betas),
            ..FixedLayout::default()
        };
        // Probe counts under the row's β (§4.4).
        let mut counted = Vec::with_capacity(probes.len());
        for (p, &index) in self.probe_index.iter().enumerate() {
            let wall = self.wall(index)?;
            let corners = corners::corners_in_frame(&wall, &frames[index], &at_betas)
                .map_err(self.at(index))?;
            let counted_nodes = if corners.s_m == free[p].0.s_m {
                free[p].1.clone()
            } else {
                nodes(index, &wall, &corners, None, None)?
            };
            counted.push((corners, counted_nodes));
        }
        let n_s = counted.iter().map(|c| c.1.n_s).max().expect("probes");
        let n_e = counted.iter().map(|c| c.1.n_e).max().expect("probes");
        // Corner fractions of every control under the row's β (§4.5).
        let mut corner_fractions = Vec::with_capacity(n);
        let mut attached = Vec::with_capacity(n);
        for (index, frame) in frames.iter().enumerate() {
            let wall = self.wall(index)?;
            let s = match self.probe_index.iter().position(|i| *i == index) {
                Some(p) => counted[p].0.s_m,
                None => {
                    corners::corners_in_frame(&wall, frame, &at_betas)
                        .map_err(self.at(index))?
                        .s_m
                }
            };
            corner_fractions.push(corners::side_fractions(&wall, s));
            // A hole corner on a sharp wall vertex (to roundoff) is attached to it.
            let tolerance = 1e-12 * wall.length;
            attached.push(s.map(|value| {
                wall.sharp
                    .iter()
                    .position(|corner| (corner - value).abs() <= tolerance)
            }));
        }
        let counts = Some((n_s, n_e));
        let imposed = |index: usize| FixedLayout {
            betas: Some(betas),
            corner_fractions: Some(corner_fractions[index]),
            corner_sharp: Some(attached[index]),
            ..FixedLayout::default()
        };
        // The reference control's arc choices (§4.6), then every control's fractions (§4.7).
        let reference = self.reference;
        let wall = self.wall(reference)?;
        let corners = corners::corners_in_frame(&wall, &frames[reference], &imposed(reference))
            .map_err(self.at(reference))?;
        let arcs = nodes(reference, &wall, &corners, counts, None)?.arcs;
        let mut wall_fractions = Vec::with_capacity(n);
        for (index, frame) in frames.iter().enumerate() {
            let wall = self.wall(index)?;
            let corners =
                corners::corners_in_frame(&wall, frame, &imposed(index)).map_err(self.at(index))?;
            wall_fractions.push(nodes(index, &wall, &corners, counts, Some(&arcs))?.arcs);
        }
        self.timings.wall_nodes_s += start.elapsed().as_secs_f64();
        self.timings.wall_plans += 1;
        self.wall_plan = Some(WallPlan {
            key,
            probes,
            betas,
            counted,
            n_s,
            n_e,
            corners: corner_fractions,
            arcs,
            wall_fractions,
            attached,
        });
        Ok(())
    }

    /// The layout under `law` (the first layer may differ between calls; nothing else may).
    pub fn plan(&mut self, law: &SpacingLaw) -> Result<RowLayout, StackError> {
        self.timings.plans += 1;
        self.wall_plan(law)?;
        let start = Instant::now();
        let plan = self.wall_plan.as_ref().expect("wall plan");
        let mut probes = plan.probes.clone();
        for (p, &index) in self.probe_index.iter().enumerate() {
            let section = &self.controls[index].section;
            let (corners, nodes) = &plan.counted[p];
            let wall = WallStage {
                wall_deviation: None,
                law: *law,
                planned_max_wall_spacing_m: nodes.max_interval().1,
                corners: *corners,
                wall_nodes: nodes.clone(),
                d32: None,
                wall_loop_s: 0.0,
                wall_nodes_s: 0.0,
            };
            let free = FixedLayout::default();
            let ring =
                plan_ring_with(section, &wall, &self.params, &free).map_err(self.at(index))?;
            let counts = plan_counts_with(section, &wall, &ring, &self.params, &free)
                .map_err(self.at(index))?;
            let lay = counts.passage.layout;
            probes[p].counts = LayoutCounts {
                n_s: nodes.n_s,
                n_e: nodes.n_e,
                layers: ring.ring_plan.layers,
                n_lo: lay.n_lo,
                n_in: lay.n_in,
                n_out: lay.n_out,
            };
        }
        let max = |f: fn(&LayoutCounts) -> usize| probes.iter().map(|p| f(&p.counts)).max();
        let counts = LayoutCounts {
            n_s: plan.n_s,
            n_e: plan.n_e,
            layers: max(|c| c.layers).expect("probes"),
            n_lo: max(|c| c.n_lo).expect("probes"),
            n_in: max(|c| c.n_in).expect("probes"),
            n_out: max(|c| c.n_out).expect("probes"),
        };
        self.timings.rings_s += start.elapsed().as_secs_f64();
        let mut row = RowLayout {
            betas: plan.betas,
            counts,
            control_etas: self.controls.iter().map(|c| c.eta).collect(),
            reference: self.reference,
            probes,
            feet: self.feet.clone().expect("feet"),
            corners: plan.corners.clone(),
            arcs: plan.arcs.clone(),
            wall_fractions: plan.wall_fractions.clone(),
            fidelity_tolerance_m: self.tolerance_m,
            interior_station_columns: Vec::new(),
            corner_sharp: plan.attached.clone(),
        };
        let section = &self.controls[row.reference].section;
        if !section.interior_stations_m.is_empty() {
            let fixed = row.fixed_at_control(row.reference);
            let wall = plan_wall_with(section, law, &self.params, &fixed)
                .map_err(self.at(row.reference))?;
            let ring = plan_ring_with(section, &wall, &self.params, &fixed)
                .map_err(self.at(row.reference))?;
            let counts = plan_counts_with(section, &wall, &ring, &self.params, &fixed)
                .map_err(self.at(row.reference))?;
            let initial = initial_grid(section, &wall, &ring, &counts);
            row.interior_station_columns = select_interior_station_columns(
                &counts.passage.layout,
                &initial.passage.points,
                &section.interior_stations_m,
            )
            .map_err(self.at(row.reference))?;
        }
        Ok(row)
    }
}
