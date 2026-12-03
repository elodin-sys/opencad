//! Conventional O-H (`OH`) section template (D28, D35; order-028 `algorithm.md`).
//!
//! An O-ring of wall layers inside one passage array that is periodic in its pitchwise index,
//! with a hole bounded by the ring's outer layer. The chosen variant is built: `facing` hole
//! corners, ring rule R3 with wedge flattening, the bridge over concave runs and the outer-layer
//! fairing (order 047) and the throat check, the C2 controls (C1 plus hole-edge feedback frozen
//! after 60 Picard steps), fixed inlet/outlet stations and the corner hand-off (order 040).
//!
//! Stages, each callable on its own so the pipeline can time it: wall loop, landmarks, hole
//! corners and wall nodes with the D32 refusal for the `openfoam` profile ([`plan_wall`]) → ring
//! and the fail-closed throat check ([`plan_ring`]) → passage counts, the prediction made before
//! any passage coordinate ([`plan_counts`]) → TFI initial grid and C1 controls
//! ([`initial_grid`]) → elliptic solve ([`solve_grid`]).

pub mod assemble;
pub mod controls;
pub mod corners;
pub mod passage;
pub mod resolve;
pub mod ring;
pub mod section;
pub(crate) mod wall;
mod wall_deviation;
pub mod wall_nodes;

use std::time::Instant;

use opengrid_topo::{QualityProfile, SpacingSpec};
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use thiserror::Error;

pub use controls::C2State;
pub use corners::{FACING_BETAS, FOOT_WINDOW, FacingChoice, HoleCorners};
pub(crate) use passage::select_interior_station_columns;
pub use passage::{CornerHandoff, Passage, PassageLayout, PassagePlan, Prescribed};
pub use resolve::{ResolvedSection, resolve};
pub use ring::{MarchRule, Ring, RingPlan, ThroatCheck};
pub use section::{AnalyticWall, MeridianBreak, OhSection, WallCurve, WallFormula, annular_pitch};
pub use wall_deviation::{WallDeviationBasis, WallDeviationControl, WallDeviationReport};
pub use wall_nodes::{ArcChoice, ArcMode, WallNodes};

use crate::elliptic::{
    EllipticError, EllipticOptions, EllipticReport, NodeKind, PicardCache, StructuredGrid,
    solve_cached,
};
use crate::planar::{Point, add, closest_approach, scale};

/// Wall-adjacent orthogonal-cell aspect cap of the 2-D `openfoam` determinant (D32).
pub const D32_WALL_CAP: f64 = 138.3;
/// Interior aspect cap of the 2-D `openfoam` determinant, per unit growth (D32).
pub const D32_INTERIOR_CAP: f64 = 87.4;

#[derive(Debug, Error, PartialEq)]
pub enum OhError {
    #[error("invalid section: {0}")]
    InvalidSection(String),
    #[error("invalid spacing law or parameters: {0}")]
    InvalidLaw(String),
    #[error("mesh specification does not fit the source: {0}")]
    Spec(String),
    #[error(
        "D32: planned tangential wall spacing {planned_max_wall_spacing_m:e} m at ({:.6}, {:.6}) m \
         exceeds the openfoam bound {bound_m:e} m at first layer {first_layer_m:e} m; a first \
         layer of at least {min_first_layer_m:e} m or at least {min_wall_intervals} wall intervals \
         (now {current_wall_intervals}) would pass",
        location_m[0],
        location_m[1]
    )]
    D32Infeasible {
        planned_max_wall_spacing_m: f64,
        location_m: Point,
        bound_m: f64,
        first_layer_m: f64,
        min_first_layer_m: f64,
        min_wall_intervals: usize,
        current_wall_intervals: usize,
    },
    #[error(
        "throat check failed at ({:.6}, {:.6}) m: ring outer layers {ring_gap_m:e} m apart against \
         a clearance of {clearance_m:e} m; largest admissible ring thickness \
         {admissible_thickness_m:e} m (planned {planned_thickness_m:e} m)",
        location_m[0],
        location_m[1]
    )]
    ThroatClearance {
        ring_gap_m: f64,
        wall_gap_m: f64,
        clearance_m: f64,
        location_m: Point,
        planned_thickness_m: f64,
        admissible_thickness_m: f64,
    },
    #[error(
        "a station lies inside the ring (inlet gap {inlet_gap_m:e} m, outlet gap {outlet_gap_m:e} m)"
    )]
    StationInsideRing { inlet_gap_m: f64, outlet_gap_m: f64 },
    #[error("predicted {predicted} cells exceed the budget of {budget}")]
    CellBudget { predicted: usize, budget: usize },
    #[error("internal invariant violated: {0}")]
    Invariant(String),
    #[error(transparent)]
    Solver(#[from] EllipticError),
}

/// Spacing law (D30) as used: absolute spacings divided by the refinement factor, growth
/// `g^(1/f)`, and the chord the algorithm's chord-relative constants scale with.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SpacingLaw {
    pub chord_m: f64,
    pub factor: f64,
    pub first_layer_m: f64,
    pub le_te_m: f64,
    pub max_tangential_m: f64,
    pub core_m: f64,
    pub inlet_outlet_m: f64,
    pub growth: f64,
}

impl SpacingLaw {
    /// The development-set law relative to the chord (`algorithm.md` §1; LS-89's legacy spacings
    /// at its 63.76 mm chord).
    pub const FIRST_LAYER: f64 = 3.137e-5;
    pub const LE_TE: f64 = 7.84e-4;
    pub const MAX_TANGENTIAL: f64 = 1.568e-2;
    pub const CORE: f64 = 1.568e-2;
    pub const INLET_OUTLET: f64 = 3.137e-2;
    pub const GROWTH: f64 = 1.18;

    /// The relative law for a chord and refinement factor.
    pub fn relative(chord_m: f64, factor: f64) -> Self {
        Self {
            chord_m,
            factor,
            first_layer_m: Self::FIRST_LAYER * chord_m / factor,
            le_te_m: Self::LE_TE * chord_m / factor,
            max_tangential_m: Self::MAX_TANGENTIAL * chord_m / factor,
            core_m: Self::CORE * chord_m / factor,
            inlet_outlet_m: Self::INLET_OUTLET * chord_m / factor,
            growth: Self::GROWTH.powf(1.0 / factor),
        }
    }

    /// The absolute law of `spacing` (metres at factor 1) at `factor`, for a chord.
    pub fn from_spec(chord_m: f64, factor: f64, spacing: &SpacingSpec) -> Self {
        Self {
            chord_m,
            factor,
            first_layer_m: spacing.first_layer_m / factor,
            le_te_m: spacing.le_te_m / factor,
            max_tangential_m: spacing.max_tangential_m / factor,
            core_m: spacing.core_m / factor,
            inlet_outlet_m: spacing.inlet_outlet_m / factor,
            growth: spacing.growth.powf(1.0 / factor),
        }
    }

    pub fn with_first_layer(self, first_layer_m: f64) -> Self {
        Self {
            first_layer_m,
            ..self
        }
    }

    fn validate(&self) -> Result<(), OhError> {
        let positive = [
            self.chord_m,
            self.factor,
            self.first_layer_m,
            self.le_te_m,
            self.max_tangential_m,
            self.core_m,
            self.inlet_outlet_m,
        ];
        if positive.iter().any(|v| !(v.is_finite() && *v > 0.0))
            || !(self.growth.is_finite() && self.growth > 1.0)
        {
            return Err(OhError::InvalidLaw(
                "spacings must be finite and positive, growth finite and > 1".into(),
            ));
        }
        Ok(())
    }
}

/// D32 (2-D `openfoam`): the largest admissible tangential wall spacing for a first layer.
pub fn d32_bound(first_layer_m: f64, growth: f64) -> f64 {
    (D32_WALL_CAP * first_layer_m).min(D32_INTERIOR_CAP * growth * first_layer_m)
}

/// D32: the smallest first layer that admits a tangential wall spacing.
pub fn d32_min_first_layer(spacing_m: f64, growth: f64) -> f64 {
    spacing_m / D32_WALL_CAP.min(D32_INTERIOR_CAP * growth)
}

/// The D32 record of a wall plan under the `openfoam` profile.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct D32Check {
    pub first_layer_m: f64,
    pub growth: f64,
    /// Largest tangential wall interval and the midpoint of that interval.
    pub planned_max_wall_spacing_m: f64,
    pub location_m: Point,
    pub wall_intervals: usize,
    /// `138.3 h_w` and `87.4 g h_w`; the bound is the smaller.
    pub wall_layer_bound_m: f64,
    pub interior_layer_bound_m: f64,
    pub bound_m: f64,
    /// `bound - planned`, negative when infeasible.
    pub margin_m: f64,
    pub min_first_layer_m: f64,
    pub feasible: bool,
}

/// The D32 record of a planned tangential wall spacing: largest interval `planned_m` (midpoint
/// `location_m`) over `wall_intervals`, at `first_layer_m` and `growth`.
pub fn d32_check(
    first_layer_m: f64,
    growth: f64,
    planned_m: f64,
    location_m: Point,
    wall_intervals: usize,
) -> D32Check {
    let bound = d32_bound(first_layer_m, growth);
    D32Check {
        first_layer_m,
        growth,
        planned_max_wall_spacing_m: planned_m,
        location_m,
        wall_intervals,
        wall_layer_bound_m: D32_WALL_CAP * first_layer_m,
        interior_layer_bound_m: D32_INTERIOR_CAP * growth * first_layer_m,
        bound_m: bound,
        margin_m: bound - planned_m,
        min_first_layer_m: d32_min_first_layer(planned_m, growth),
        feasible: planned_m <= bound,
    }
}

/// First-layer height of the ring.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum FirstLayer {
    /// The law's `first_layer_m` (S-su2).
    Law,
    /// `margin ×` the D32 minimum for the tangential wall spacing planned with the law's first
    /// layer (S-foam: 1.25).
    D32Margin(f64),
}

/// The integer layout of a section: wall arcs, ring layers and passage counts.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct LayoutCounts {
    pub n_s: usize,
    pub n_e: usize,
    pub layers: usize,
    pub n_lo: usize,
    pub n_in: usize,
    pub n_out: usize,
}

/// Choices imposed on the planning stages of one section, so every span of a stacked row shares
/// one layout (`algorithm-3d.md` §4); the default imposes nothing (the 2-D template).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FixedLayout {
    /// β of the LE and TE crossing pairs instead of the facing rule's choice.
    pub betas: Option<[f64; 2]>,
    /// Channel feet searched within ±[`FOOT_WINDOW`] of these side fractions (lower LE, lower TE,
    /// upper TE, upper LE).
    pub foot_hints: Option<[f64; 4]>,
    /// Corners at these side fractions: P1, P2 of the lower side from the LE, P3, P4 of the upper
    /// side from its TE landmark.
    pub corner_fractions: Option<[f64; 4]>,
    pub counts: Option<LayoutCounts>,
    /// Choices of the lower, TE, upper and LE arcs.
    pub arcs: Option<Vec<ArcChoice>>,
    /// Curvature-mark tolerance (m); `None`: [`opengrid_geom::wall_fidelity_tolerance`] of the
    /// chord.
    pub fidelity_tolerance_m: Option<f64>,
    /// Streamwise column selected for each ordered internal station of a stacked row.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub interior_station_columns: Vec<usize>,
    /// Hole corners attached to a sharp wall vertex (its rank among the wall's sharp
    /// vertices), placed on it instead of at their interpolated side fraction.
    #[serde(skip)]
    pub corner_sharp: Option<[Option<usize>; 4]>,
}

impl FixedLayout {
    fn fidelity_tolerance(&self, law: &SpacingLaw) -> f64 {
        self.fidelity_tolerance_m
            .unwrap_or_else(|| opengrid_geom::wall_fidelity_tolerance(law.chord_m))
    }
}

/// Template parameters; the defaults are the order-028 chosen variant.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct OhParams {
    /// Optional face-to-source displacement control for an independent planar section.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub wall_deviation: Option<WallDeviationControl>,
    /// `openfoam` applies the D32 refusal before any ring or passage coordinate exists.
    pub profile: QualityProfile,
    /// Whether that refusal checks the planned wall with the 2-D caps; a stacked row applies the
    /// stricter 3-D bound of its planned prisms instead.
    pub wall_d32: bool,
    pub first_layer: FirstLayer,
    /// Polyline vertices turning at least this much (degrees) are sharp corners.
    pub sharp_deg: f64,
    /// Legacy cap = `cap_factor ×` edge radius, clamped to
    /// `[cap_min_le × s_le, cap_max_side × side length]`.
    pub cap_factor: f64,
    pub cap_min_le: f64,
    pub cap_max_side: f64,
    /// Sharp corners within this many chords of a TE/LE belong to its region.
    pub feature_reach: f64,
    /// Grade a lowered wall-arc plateau back to the law spacing at the arc ends.
    pub corner_grading: bool,
    /// Hand the ring's outer layer over to the passage array at the hole corners without a size
    /// step ([`CornerHandoff`], order 040).
    pub corner_handoff: bool,
    /// March the ring under [`MarchRule::Bridged`] (order 047): concave runs whose columns would
    /// converge within the ring are bridged and the outer layer is faired at the first passage
    /// spacing; `false` keeps order 028's march.
    pub ring_bridge: bool,
    /// A grid column on each marked endwall slope break of the outlet block in place of its marks,
    /// held in the solve over the spans next to the break's endwall (D77).
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub outlet_break_columns: bool,
    /// Throat clearance in core spacings.
    pub clearance_core: f64,
    /// R3: ring thickness cap as a fraction of the minimum wall gap.
    pub r3_throat_fraction: f64,
    /// R3: ring thickness cap as a fraction of the blade's axial clearance to the nearer station,
    /// so the inlet and outlet blocks keep the rest (a machine interface close to a blade edge).
    pub r3_station_fraction: f64,
    /// Explicit outer-layer thickness replacing the R3 target and its throat cap, so the throat
    /// check alone guards the ring.
    pub ring_outer_layer_m: Option<f64>,
    /// A fillet radius `r_f` at a blade–endwall junction (FR-13): the ring is planned at least
    /// [`fillet_floor`] thick before the R3 cap, so the fillet surface lies inside its wall layers.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fillet_radius_m: Option<f64>,
    /// Picard steps with C2 feedback before the controls freeze.
    pub c2_steps: usize,
    pub max_steps: usize,
    /// Step criterion on `ω max|ΔX| / chord`.
    pub tolerance: f64,
    pub untangle_max: usize,
    pub halvings: usize,
}

impl Default for OhParams {
    fn default() -> Self {
        Self {
            wall_deviation: None,
            profile: QualityProfile::Su2,
            wall_d32: true,
            first_layer: FirstLayer::Law,
            sharp_deg: opengrid_geom::SHARP_CORNER_DEG,
            cap_factor: 1.6,
            cap_min_le: 3.0,
            cap_max_side: 0.15,
            feature_reach: 0.02,
            corner_grading: true,
            corner_handoff: true,
            ring_bridge: true,
            outlet_break_columns: false,
            clearance_core: 2.0,
            r3_throat_fraction: 0.25,
            r3_station_fraction: 0.5,
            ring_outer_layer_m: None,
            fillet_radius_m: None,
            c2_steps: 60,
            max_steps: 400,
            tolerance: 1e-11,
            untangle_max: 200,
            halvings: 12,
        }
    }
}

/// Cell and node counts of the section mesh.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct OhCounts {
    pub wall_nodes: usize,
    pub ring_layers: usize,
    pub i_max: usize,
    pub j_max: usize,
    pub ring_cells: usize,
    pub passage_cells: usize,
    pub cells: usize,
    pub points: usize,
}

impl OhCounts {
    fn predicted(layout: &PassageLayout, layers: usize) -> Self {
        let wall_nodes = layout.wall_nodes();
        let ring_cells = wall_nodes * layers;
        let passage_cells = layout.passage_cells();
        let passage_points =
            (layout.i_max + 1) * (layout.j_max + 1) - (layout.n_s - 1) * (layout.n_e - 1);
        Self {
            wall_nodes,
            ring_layers: layers,
            i_max: layout.i_max,
            j_max: layout.j_max,
            ring_cells,
            passage_cells,
            cells: ring_cells + passage_cells,
            points: passage_points + wall_nodes * layers,
        }
    }
}

/// Wall time of each stage (seconds).
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
pub struct OhTimings {
    pub wall_loop_s: f64,
    pub wall_nodes_s: f64,
    pub ring_s: f64,
    pub plan_s: f64,
    pub passage_tfi_s: f64,
    pub controls_s: f64,
    pub solve_s: f64,
    pub total_s: f64,
}

/// Wall stage: the law as used (first layer resolved), hole corners and wall nodes.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct WallStage {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub wall_deviation: Option<WallDeviationReport>,
    pub law: SpacingLaw,
    pub planned_max_wall_spacing_m: f64,
    pub corners: HoleCorners,
    pub wall_nodes: WallNodes,
    /// The D32 record under the `openfoam` profile.
    pub d32: Option<D32Check>,
    pub wall_loop_s: f64,
    pub wall_nodes_s: f64,
}

/// Ring stage: layer plan, ring nodes, the throat check that passed and, under
/// `OhParams::corner_handoff`, the corner hand-off planned from the outer layer.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RingStage {
    pub ring_plan: RingPlan,
    pub ring: Ring,
    pub throat: ThroatCheck,
    pub handoff: Option<CornerHandoff>,
    pub ring_s: f64,
}

/// Count stage: the passage plan and the counts predicted before any passage coordinate.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CountStage {
    pub passage: PassagePlan,
    pub prediction: OhCounts,
    pub plan_s: f64,
}

/// Everything known before the first passage coordinate: what `predict` reports.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OhPlan {
    pub wall: WallStage,
    pub ring: RingStage,
    pub counts: CountStage,
}

/// The TFI initial grid and the C1 controls computed from its prescribed distributions.
#[derive(Debug, Clone, PartialEq)]
pub struct InitialGrid {
    pub passage: Passage,
    pub phi: Vec<f64>,
    pub psi: Vec<f64>,
    pub passage_tfi_s: f64,
    pub controls_s: f64,
}

/// A built section mesh: every stage's output, the prediction, the built counts and telemetry.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OhGrid {
    pub wall_deviation: Option<WallDeviationReport>,
    /// The law as used (first layer resolved).
    pub law: SpacingLaw,
    pub planned_max_wall_spacing_m: f64,
    pub d32: Option<D32Check>,
    pub corners: HoleCorners,
    pub wall_nodes: WallNodes,
    pub ring_plan: RingPlan,
    pub ring: Ring,
    pub throat: ThroatCheck,
    /// Counts predicted before any passage coordinate existed.
    pub prediction: OhCounts,
    /// Counts of the built arrays.
    pub counts: OhCounts,
    /// TFI initial grid.
    pub passage_initial: Passage,
    /// Final passage array `(I + 1) × (J + 1)`, NaN strictly inside the hole.
    pub passage_final: Vec<Point>,
    pub solve: EllipticReport,
    pub timings: OhTimings,
}

fn seconds(since: Instant) -> f64 {
    since.elapsed().as_secs_f64()
}

/// Wall loop, landmarks, hole corners and wall nodes; for a D32 margin the first layer from the
/// tangential spacing planned with the law's first layer; under `openfoam` the D32 check of the
/// wall nodes as built (refused, localized at the largest interval, before any ring or passage
/// coordinate exists).
pub fn plan_wall(
    section: &OhSection,
    law: &SpacingLaw,
    params: &OhParams,
) -> Result<WallStage, OhError> {
    plan_wall_with(section, law, params, &FixedLayout::default())
}

/// [`plan_wall`] with the choices of `fixed` imposed.
pub fn plan_wall_with(
    section: &OhSection,
    law: &SpacingLaw,
    params: &OhParams,
    fixed: &FixedLayout,
) -> Result<WallStage, OhError> {
    if let Some(control) = params.wall_deviation {
        if fixed != &FixedLayout::default() {
            return Err(OhError::Spec(
                "wall-deviation correction cannot change a shared or fixed layout".into(),
            ));
        }
        return wall_deviation::plan(section, law, params, control);
    }
    plan_wall_base(section, law, params, fixed)
}

fn plan_wall_base(
    section: &OhSection,
    law: &SpacingLaw,
    params: &OhParams,
    fixed: &FixedLayout,
) -> Result<WallStage, OhError> {
    let start = Instant::now();
    law.validate()?;
    let wall = wall::Wall::new(section, params.sharp_deg)?;
    let wall_loop_s = seconds(start);

    let stage = Instant::now();
    let corners = corners::place_corners(&wall, law, params, fixed)?;
    let grading = params.corner_grading;
    let delta = fixed.fidelity_tolerance(law);
    let counts = fixed.counts.map(|c| (c.n_s, c.n_e));
    let arcs = fixed.arcs.as_deref();
    let marks = wall_nodes::marks_for(&wall, law, params.sharp_deg, delta, arcs);
    let mut nodes = wall_nodes::wall_nodes(&wall, &corners, law, &marks, grading, counts, arcs)?;
    let mut law = *law;
    if let FirstLayer::D32Margin(margin) = params.first_layer {
        let first = margin * d32_min_first_layer(nodes.max_interval().1, law.growth);
        if first != law.first_layer_m {
            law = law.with_first_layer(first);
            // Cusp spacing follows the first layer, so the nodes (and their count) can change.
            let marks = wall_nodes::marks_for(&wall, &law, params.sharp_deg, delta, arcs);
            nodes = wall_nodes::wall_nodes(&wall, &corners, &law, &marks, grading, counts, arcs)?;
        }
    }
    let (largest, planned) = nodes.max_interval();
    let count = nodes.points.len();
    let location = scale(
        add(nodes.points[largest], nodes.points[(largest + 1) % count]),
        0.5,
    );
    let d32 = (params.profile == QualityProfile::Openfoam && params.wall_d32)
        .then(|| d32_check(law.first_layer_m, law.growth, planned, location, count));
    if let Some(check) = d32.filter(|check| !check.feasible) {
        let capped = SpacingLaw {
            max_tangential_m: law.max_tangential_m.min(check.bound_m),
            ..law
        };
        let marks = wall_nodes::loop_marks(&wall, &capped, params.sharp_deg, delta, None);
        let minimum =
            wall_nodes::wall_nodes(&wall, &corners, &capped, &marks, grading, None, None)?;
        return Err(OhError::D32Infeasible {
            planned_max_wall_spacing_m: planned,
            location_m: location,
            bound_m: check.bound_m,
            first_layer_m: law.first_layer_m,
            min_first_layer_m: check.min_first_layer_m,
            min_wall_intervals: minimum.points.len(),
            current_wall_intervals: count,
        });
    }
    Ok(WallStage {
        wall_deviation: None,
        law,
        planned_max_wall_spacing_m: planned,
        corners,
        wall_nodes: nodes,
        d32,
        wall_loop_s,
        wall_nodes_s: seconds(stage),
    })
}

/// Ring layers (R3, or an explicit outer layer) and the fail-closed throat check, localized at
/// the closest approach of the outer layer and its translation, with the admissible thickness.
pub fn plan_ring(
    section: &OhSection,
    wall: &WallStage,
    params: &OhParams,
) -> Result<RingStage, OhError> {
    plan_ring_with(section, wall, params, &FixedLayout::default())
}

/// The fillet clearance bound (order 067 §6): a ring at least `r_f + 2 h₁` thick holds a fillet
/// of radius `r_f` with two first layers `h₁` between the fillet's foot and the outer layer.
pub fn fillet_floor(radius_m: f64, first_layer_m: f64) -> f64 {
    radius_m + 2.0 * first_layer_m
}

/// The two parts of R3's thickness cap at a section: `r3_throat_fraction ×` the wall's gap to its
/// pitch translation and `r3_station_fraction ×` the blade's axial gap to the nearer station.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct R3Cap {
    pub wall_gap_m: f64,
    pub station_gap_m: f64,
    pub throat_cap_m: f64,
    pub station_cap_m: f64,
}

impl R3Cap {
    pub fn cap_m(&self) -> f64 {
        self.throat_cap_m.min(self.station_cap_m)
    }
}

/// R3's cap for the planned wall nodes of `wall`.
pub fn r3_cap(section: &OhSection, wall: &WallStage, params: &OhParams) -> R3Cap {
    let points = &wall.wall_nodes.points;
    let (x_min, x_max) = points
        .iter()
        .fold((f64::INFINITY, f64::NEG_INFINITY), |(lo, hi), p| {
            (lo.min(p[0]), hi.max(p[0]))
        });
    let station_gap = (x_min - section.inlet_m).min(section.outlet_m - x_max);
    let wall_gap = ring::translated_gap(points, section.pitch_m);
    R3Cap {
        wall_gap_m: wall_gap,
        station_gap_m: station_gap,
        throat_cap_m: params.r3_throat_fraction * wall_gap,
        station_cap_m: params.r3_station_fraction * station_gap,
    }
}

/// [`plan_ring`] with the ring-layer count of `fixed` imposed (the growth follows from it).
pub fn plan_ring_with(
    section: &OhSection,
    wall: &WallStage,
    params: &OhParams,
    fixed: &FixedLayout,
) -> Result<RingStage, OhError> {
    let stage = Instant::now();
    let law = &wall.law;
    let points = &wall.wall_nodes.points;
    let pitch = section.pitch_m;
    let clearance = params.clearance_core * law.core_m;
    let (target, cap) = match params.ring_outer_layer_m {
        Some(outer) => (outer, None),
        None => (
            law.core_m / law.growth,
            Some(r3_cap(section, wall, params).cap_m()),
        ),
    };
    let floor = params
        .fillet_radius_m
        .map(|radius| fillet_floor(radius, law.first_layer_m));
    let ring_plan = match (fixed.counts, floor) {
        (Some(counts), _) => RingPlan::with_layers(law.first_layer_m, counts.layers, target, cap),
        (None, Some(floor)) => {
            RingPlan::with_floor(law.first_layer_m, law.growth, target, floor, cap)
        }
        (None, None) => RingPlan::new(law.first_layer_m, law.growth, target, cap),
    };
    if let Some(control) = params.wall_deviation {
        control.check_cells(points.len().saturating_mul(ring_plan.layers))?;
    }
    let rule = if params.ring_bridge {
        MarchRule::Bridged {
            first_spacing_m: passage::first_spacing(&ring_plan, law),
        }
    } else {
        MarchRule::Smoothed
    };
    let ring = ring::march_with(points, &ring_plan, rule);
    let throat = ring::throat_check(&ring, pitch, clearance);
    if !throat.ok {
        let outer = ring.outer();
        let moved = outer
            .iter()
            .map(|p| [p[0], p[1] + pitch])
            .collect::<Vec<_>>();
        return Err(OhError::ThroatClearance {
            ring_gap_m: throat.ring_gap_m,
            wall_gap_m: throat.wall_gap_m,
            clearance_m: clearance,
            location_m: closest_approach(&outer, &moved),
            planned_thickness_m: ring_plan.thickness_m,
            admissible_thickness_m: ring::admissible_thickness(
                points, &ring_plan, pitch, clearance, rule,
            ),
        });
    }
    let handoff = params.corner_handoff.then(|| {
        CornerHandoff::plan(
            &ring.outer(),
            wall.wall_nodes.n_s,
            wall.wall_nodes.n_e,
            passage::first_spacing(&ring_plan, law),
        )
    });
    Ok(RingStage {
        ring_plan,
        ring,
        throat,
        handoff,
        ring_s: seconds(stage),
    })
}

/// Passage counts from the ring's outer layer: the prediction, before any passage coordinate.
pub fn plan_counts(
    section: &OhSection,
    wall: &WallStage,
    ring: &RingStage,
) -> Result<CountStage, OhError> {
    plan_counts_with(
        section,
        wall,
        ring,
        &OhParams::default(),
        &FixedLayout::default(),
    )
}

/// [`plan_counts`] with the passage counts of `fixed` imposed.
pub fn plan_counts_with(
    section: &OhSection,
    wall: &WallStage,
    ring: &RingStage,
    params: &OhParams,
    fixed: &FixedLayout,
) -> Result<CountStage, OhError> {
    let stage = Instant::now();
    let nodes = &wall.wall_nodes;
    let passage = passage::plan_passage(
        &ring.ring,
        &ring.ring_plan,
        nodes.n_s,
        nodes.n_e,
        &wall.law,
        section,
        fixed.counts.map(|c| (c.n_lo, c.n_in, c.n_out)),
        fixed.fidelity_tolerance(&wall.law),
        params.outlet_break_columns,
        &fixed.interior_station_columns,
    )?;
    let prediction = OhCounts::predicted(&passage.layout, ring.ring_plan.layers);
    Ok(CountStage {
        passage,
        prediction,
        plan_s: seconds(stage),
    })
}

/// Wall, ring and count stages.
pub fn plan(section: &OhSection, law: &SpacingLaw, params: &OhParams) -> Result<OhPlan, OhError> {
    let wall = plan_wall(section, law, params)?;
    let ring = plan_ring(section, &wall, params)?;
    let counts = plan_counts_with(section, &wall, &ring, params, &FixedLayout::default())?;
    if let Some(control) = params.wall_deviation {
        control.check_cells(counts.prediction.cells)?;
    }
    Ok(OhPlan { wall, ring, counts })
}

/// The TFI initial grid of the planned passage and its C1 controls.
pub fn initial_grid(
    section: &OhSection,
    wall: &WallStage,
    ring: &RingStage,
    counts: &CountStage,
) -> InitialGrid {
    let stage = Instant::now();
    let passage = passage::build_passage(
        &ring.ring,
        &counts.passage,
        &wall.law,
        section,
        ring.handoff.as_ref(),
    );
    let passage_tfi_s = seconds(stage);
    let stage = Instant::now();
    let (phi, psi) = controls::c1_controls(
        &counts.passage.layout,
        &passage.prescribed,
        &ring.ring.outer(),
        section.pitch_m,
    );
    InitialGrid {
        passage,
        phi,
        psi,
        passage_tfi_s,
        controls_s: seconds(stage),
    }
}

/// The elliptic solve of the initial grid (C2 feedback frozen after `c2_steps`), the final
/// passage and the built counts, which must equal the prediction.
pub fn solve_grid(
    section: &OhSection,
    params: &OhParams,
    plan: OhPlan,
    initial: InitialGrid,
) -> Result<OhGrid, OhError> {
    solve_grid_warm(section, params, plan, initial, Warm::default()).map(|(grid, _)| grid)
}

/// A warm start for [`solve_grid_warm`].
#[derive(Default)]
pub struct Warm<'a> {
    /// Initial passage in the TFI layout (`(I + 1) × (J + 1)` points) instead of the TFI.
    pub points: Option<&'a [Point]>,
    /// C2 edge terms to start from; with `c2_steps = 0` they stay frozen.
    pub c2: Option<&'a C2State>,
    /// Picard bookkeeping shared with grids of the same layout.
    pub cache: Option<&'a mut Option<PicardCache>>,
}

/// [`solve_grid`] from a warm start; also returns the final C2 edge terms.
pub fn solve_grid_warm(
    section: &OhSection,
    params: &OhParams,
    plan: OhPlan,
    initial: InitialGrid,
    warm: Warm<'_>,
) -> Result<(OhGrid, C2State), OhError> {
    let stage = Instant::now();
    let OhPlan { wall, ring, counts } = plan;
    let InitialGrid {
        passage: initial,
        mut phi,
        mut psi,
        passage_tfi_s,
        controls_s,
    } = initial;
    let pitch = section.pitch_m;
    let law = wall.law;
    let lay = counts.passage.layout;
    let (ni, nj) = (lay.i_max + 1, lay.j_max);
    let start = warm.points.unwrap_or(&initial.points);
    if start.len() != initial.points.len() {
        return Err(OhError::Invariant(
            "the warm start does not fit the passage layout".into(),
        ));
    }
    let mut x = Vec::with_capacity(ni * nj);
    for i in 0..ni {
        for j in 0..nj {
            x.push(start[lay.index(i, j)]);
        }
    }
    let station_columns =
        pin_interior_station_columns(&lay, &mut x, &initial.interior_station_pins)?;
    let grid = solver_grid(&lay, pitch, &station_columns);
    let mut feedback = controls::C2Feedback::with_handoff(
        lay,
        phi.clone(),
        psi.clone(),
        counts.passage.first_spacing_m,
        ring.handoff,
    );
    if let Some(state) = warm.c2 {
        if !feedback.set_state(state) {
            return Err(OhError::Invariant(
                "the imposed C2 terms do not fit the passage layout".into(),
            ));
        }
        feedback.apply(&mut phi, &mut psi);
    }
    let options = EllipticOptions {
        max_steps: params.max_steps,
        tolerance: params.tolerance,
        length_scale: law.chord_m,
        untangle_max: params.untangle_max,
        halvings: params.halvings,
        feedback_steps: params.c2_steps,
    };
    let mut callback = |points: &[Point], phi: &mut [f64], psi: &mut [f64]| {
        feedback.update(&grid, points, phi, psi);
    };
    let mut report = solve_cached(
        &grid,
        &mut x,
        &mut phi,
        &mut psi,
        &options,
        Some(&mut callback),
        warm.cache,
    )?;
    let c2 = feedback.state();
    if !initial.break_pins.is_empty() {
        let mut held = station_columns.clone();
        held.extend(pin_break_columns(
            &lay,
            &mut x,
            &initial.break_pins,
            &station_columns,
        ));
        let pinned = EllipticOptions {
            feedback_steps: 0,
            ..options
        };
        report = solve_cached(
            &solver_grid(&lay, pitch, &held),
            &mut x,
            &mut phi,
            &mut psi,
            &pinned,
            None,
            None,
        )?;
    }
    let mut passage_final = initial.points.clone();
    for i in 0..ni {
        for j in 0..nj {
            passage_final[lay.index(i, j)] = x[i * nj + j];
        }
        let p = x[i * nj];
        passage_final[lay.index(i, lay.j_max)] = [p[0], p[1] + pitch];
    }
    let solve_s = seconds(stage);
    let built = built_counts(&lay, &ring.ring, &passage_final);
    if built != counts.prediction {
        return Err(OhError::Invariant(format!(
            "built counts {built:?} differ from the prediction {:?}",
            counts.prediction
        )));
    }
    let timings = OhTimings {
        wall_loop_s: wall.wall_loop_s,
        wall_nodes_s: wall.wall_nodes_s,
        ring_s: ring.ring_s,
        plan_s: counts.plan_s,
        passage_tfi_s,
        controls_s,
        solve_s,
        total_s: wall.wall_loop_s
            + wall.wall_nodes_s
            + ring.ring_s
            + counts.plan_s
            + passage_tfi_s
            + controls_s
            + solve_s,
    };
    let grid = OhGrid {
        wall_deviation: wall.wall_deviation,
        law,
        planned_max_wall_spacing_m: wall.planned_max_wall_spacing_m,
        d32: wall.d32,
        corners: wall.corners,
        wall_nodes: wall.wall_nodes,
        ring_plan: ring.ring_plan,
        ring: ring.ring,
        throat: ring.throat,
        prediction: counts.prediction,
        counts: built,
        passage_initial: initial,
        passage_final,
        solve: report,
        timings,
    };
    Ok((grid, c2))
}

/// Build the section mesh of `section` with `law` and `params`: every stage in order.
pub fn build(section: &OhSection, law: &SpacingLaw, params: &OhParams) -> Result<OhGrid, OhError> {
    let start = Instant::now();
    let plan = plan(section, law, params)?;
    let initial = initial_grid(section, &plan.wall, &plan.ring, &plan.counts);
    let grid = solve_grid(section, params, plan, initial)?;
    if let Some(control) = params.wall_deviation {
        control.check_time(start.elapsed().as_secs_f64())?;
    }
    Ok(grid)
}

/// Put each selected extension column exactly on its internal station before smoothing and hold
/// it there. The ordinary folded-grid refusal judges whether the constrained solve is feasible.
fn pin_interior_station_columns(
    lay: &PassageLayout,
    x: &mut [Point],
    pins: &[(usize, f64)],
) -> Result<Vec<usize>, OhError> {
    let nj = lay.j_max;
    let mut held = Vec::with_capacity(pins.len());
    for &(i, station) in pins {
        if !((0 < i && i < lay.i_a) || (lay.i_b < i && i < lay.i_max)) || held.contains(&i) {
            return Err(OhError::Spec(
                "interior station does not name a distinct extension column".into(),
            ));
        }
        for point in &mut x[i * nj..(i + 1) * nj] {
            point[0] = station;
        }
        held.push(i);
    }
    Ok(held)
}

/// Moves the solved outlet column nearest each pinned break (`(x, weight)`, D77) toward it by its
/// weight, along the axial coordinate only (the break is a line of constant `x`); returns the
/// moved columns, which a second solve holds.
fn pin_break_columns(
    lay: &PassageLayout,
    x: &mut [Point],
    pins: &[(f64, f64)],
    excluded: &[usize],
) -> Vec<usize> {
    let nj = lay.j_max;
    let mut held = Vec::new();
    for &(x_b, w) in pins {
        let column = (lay.i_b + 1..lay.i_max)
            .filter(|i| !held.contains(i) && !excluded.contains(i))
            .min_by(|&a, &b| {
                (x[a * nj][0] - x_b)
                    .abs()
                    .total_cmp(&(x[b * nj][0] - x_b).abs())
            });
        let Some(i) = column else { continue };
        for p in &mut x[i * nj..(i + 1) * nj] {
            p[0] += w * (x_b - p[0]);
        }
        held.push(i);
    }
    held
}

/// The passage array as a solver grid: hole boundary, stations and the `held` columns fixed, hole
/// interior inactive, rows periodic by the pitch, hole cells unguarded.
fn solver_grid(lay: &PassageLayout, pitch: f64, held: &[usize]) -> StructuredGrid {
    let (ni, nj) = (lay.i_max + 1, lay.j_max);
    let mut kinds = vec![NodeKind::Free; ni * nj];
    for i in [0, lay.i_max].iter().chain(held) {
        for j in 0..nj {
            kinds[i * nj + j] = NodeKind::Fixed;
        }
    }
    for (i, j, _) in lay.hole_boundary() {
        if j < nj {
            kinds[i * nj + j] = NodeKind::Fixed;
        }
    }
    for i in 0..ni {
        for j in 0..nj {
            if lay.in_hole_interior(i, j) {
                kinds[i * nj + j] = NodeKind::Inactive;
            }
        }
    }
    let mut cell_mask = vec![true; lay.i_max * nj];
    for i in lay.i_a..lay.i_b {
        for j in lay.j_a..lay.j_b {
            cell_mask[i * nj + j] = false;
        }
    }
    StructuredGrid {
        ni,
        nj,
        period: Some([0.0, pitch]),
        kinds,
        cell_mask,
    }
}

fn built_counts(lay: &PassageLayout, ring: &Ring, passage: &[Point]) -> OhCounts {
    let finite = |p: &Point| p[0].is_finite() && p[1].is_finite();
    let mut passage_cells = 0;
    for i in 0..lay.i_max {
        for j in 0..lay.j_max {
            let corners = [
                passage[lay.index(i, j)],
                passage[lay.index(i + 1, j)],
                passage[lay.index(i + 1, j + 1)],
                passage[lay.index(i, j + 1)],
            ];
            if corners.iter().all(finite) {
                passage_cells += 1;
            }
        }
    }
    let ring_points = ring.nodes * ring.layers;
    let passage_points = passage.iter().filter(|p| finite(p)).count();
    let ring_cells = ring.nodes * ring.layers;
    OhCounts {
        wall_nodes: ring.nodes,
        ring_layers: ring.layers,
        i_max: lay.i_max,
        j_max: lay.j_max,
        ring_cells,
        passage_cells,
        cells: ring_cells + passage_cells,
        points: passage_points + ring_points,
    }
}
