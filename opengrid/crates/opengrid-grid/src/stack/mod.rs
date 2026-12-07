//! The 3-D single-row mesh without clearance by span-consistent stacking of `OH` sections
//! (D46; ARCHITECTURE.md §7.3).
//!
//! [`plan`] decides everything before any 3-D coordinate: the stream surfaces and their planes,
//! one spacing law for the row, the span-consistent envelope layout ([`layout`]), the
//! spanwise-consistent C2 controls solved at the probe spans, the first layers (the `openfoam`
//! prism bounds, [`feasibility`]), the spanwise distribution with hub and shroud clustering and
//! the counts ([`StackCounts`]). [`build`] solves every span in 2-D under the plan, warm-started
//! from its neighbour with one shared symbolic LU, stacks the spans into VTK hexahedra with exact
//! rotational periodics ([`mesh`]) and, under `openfoam`, refuses the stack when the per-layer
//! sliver test fails, naming the spanwise spacing that would pass; [`confirm`] confirms it by
//! rebuilding. A row whose spec meshes its declared clearance gets the clearance gap ([`gap`]): planned
//! with the stack, assembled onto the built spans, with the endwall split and the hub-leak strip
//! the spec states. [`record`] is the stored mesh ([`RowMesh`]) and [`audit`] the blade fidelity
//! and per-span size ratios. There is no projection stage: every wall node is evaluated on the
//! spec surface by Newton on its span parameter.

pub mod audit;
pub mod feasibility;
pub mod gap;
pub mod layout;
pub mod mesh;
pub mod record;
pub mod stream;

pub use record::{ROW_MESH_SCHEMA_VERSION, RowMesh};

use std::sync::Arc;
use std::time::Instant;

use opengrid_geom::{BladeRowSpec, Point3, wall_fidelity_tolerance};
use opengrid_topo::{
    ClearanceTreatment, EndwallFirstLayer, FilletSpec, FirstLayerRule, HubLeak, MeshSpec,
    QualityProfile, SpacingSpec, StationSpec,
};
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use thiserror::Error;

use crate::conventional::{
    C2State, FirstLayer, FixedLayout, LayoutCounts, OhError, OhGrid, OhParams, OhPlan, R3Cap,
    SpacingLaw, Warm, fillet_floor, initial_grid, plan_counts_with, plan_ring_with, plan_wall_with,
    r3_cap, solve_grid_warm,
};
use crate::elliptic::{PicardCache, Termination};
use crate::planar::Point;
use crate::spacing_law::{Mark, icount, seg_count, seg_law, seg_nodes};
use feasibility::{
    CAP3_INTERIOR, CAP3_WALL, CellSite, DETERMINANT_THRESHOLD, ENDWALL_LINE_STEP,
    FIRST_LAYER_ROUNDS, FirstLayerBound, HEIGHT_MARGIN, PlannedPrism, SliverReport, StackedCell,
    first_layer_bound, sliver_test,
};
use layout::{CONTROL_SPANS, LayoutPlanner, LayoutTimings, PROBE_SPANS, RowLayout};
use mesh::{Numbering, StackPatch, hex_volume};
use stream::{BladeRow, PlaneMap, RowFrame, SpanSection};

/// Step tolerances (`ω max|ΔX| / c_ref`) of the master span and of the warm-started spans.
pub const TOLERANCE_MASTER: f64 = 1e-11;
pub const TOLERANCE_WARM: f64 = 1e-6;
/// Determinant margin of the per-layer sliver test over the threshold.
pub const SLIVER_MARGIN: f64 = 1.0;
/// Rebuilds a sliver refusal tries with its estimated spanwise spacing before naming it, and the
/// determinant margin of that estimate (the failed cells' in-plane shapes move with the spans).
pub const SLIVER_REMEDY_ROUNDS: usize = 3;
pub const SLIVER_REMEDY_MARGIN: f64 = 1.2;

#[derive(Debug, Error)]
pub enum StackError {
    #[error("blade-row spec: {0}")]
    Spec(String),
    #[error("stack parameters: {0}")]
    Params(String),
    #[error("span {eta}: {source}")]
    Span { eta: f64, source: OhError },
    #[error("{0}")]
    Infeasible(Box<SliverRefusal>),
    #[error("{0}")]
    FirstLayer(Box<FirstLayerRefusal>),
    #[error("{0}")]
    Folded(Box<FoldedSection>),
    #[error("{0}")]
    Footprint(Box<gap::FootprintRefusal>),
    #[error("{0}")]
    HubLeak(Box<gap::LeakRefusal>),
    #[error("{0}")]
    SpanFidelity(Box<SpanFidelityRefusal>),
    #[error("{0}")]
    Fillet(Box<FilletRefusal>),
    #[error("internal invariant violated: {0}")]
    Invariant(String),
}

/// Which of the stack's 2-D solves a [`FoldedSection`] comes from.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum FoldedSolve {
    /// A probe control's C2 solve (plan).
    Probe,
    /// An end section of the first-layer bound (plan).
    EndSection,
    /// A span of the stack (build).
    Span,
}

/// The refusal of a stack one of whose 2-D solves ended folded ([`Termination::UntangleFailed`]):
/// its TFI start was tangled and the unguarded untangling steps settled on a grid that still has a
/// cell with SCJ ≤ 0. The C2 terms play no part (they are applied only once a grid is unfolded),
/// and no spacing change has been confirmed to unfold it, so nothing is recommended.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FoldedSection {
    pub solve: FoldedSolve,
    pub eta: f64,
    pub untangle_steps: usize,
    pub initial_min_scj: f64,
    pub final_min_scj: f64,
    /// Passage cells of the solved grid with a corner sine ≤ 0 (hole excluded).
    pub folded_cells: usize,
    /// The worst of them, `(i, j)` in the passage layout.
    pub worst_cell: [usize; 2],
    /// How many of its corners the solver holds fixed (station columns, hole boundary).
    pub worst_fixed_corners: usize,
}

impl std::fmt::Display for FoldedSection {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let solve = match self.solve {
            FoldedSolve::Probe => "probe",
            FoldedSolve::EndSection => "end-section",
            FoldedSolve::Span => "span",
        };
        write!(
            f,
            "folded section: the 2-D {solve} solve at η {:.4} did not untangle ({} untangling \
             steps took the minimum scaled Jacobian from {:.6} to {:.6}; {} folded passage \
             cells, the worst at (i {}, j {}) with {} of its 4 corners fixed); no spacing change \
             is confirmed to unfold it",
            self.eta,
            self.untangle_steps,
            self.initial_min_scj,
            self.final_min_scj,
            self.folded_cells,
            self.worst_cell[0],
            self.worst_cell[1],
            self.worst_fixed_corners
        )
    }
}

/// Refuse a 2-D solve of the stack that ended folded, locating its folded passage cells.
pub(crate) fn unfolded(grid: &OhGrid, solve: FoldedSolve, eta: f64) -> Result<(), StackError> {
    if grid.solve.termination != Termination::UntangleFailed {
        return Ok(());
    }
    let lay = grid.passage_initial.plan.layout;
    let points = &grid.passage_final;
    let hole: std::collections::HashSet<(usize, usize)> = lay
        .hole_boundary()
        .into_iter()
        .map(|(i, j, _)| (i, j % lay.j_max))
        .collect();
    let fixed =
        |(i, j): (usize, usize)| i == 0 || i == lay.i_max || hole.contains(&(i, j % lay.j_max));
    let mut cells = Vec::new();
    for i in 0..lay.i_max {
        for j in 0..lay.j_max {
            if (lay.i_a..lay.i_b).contains(&i) && (lay.j_a..lay.j_b).contains(&j) {
                continue;
            }
            let corners = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)];
            let p = corners.map(|(a, b)| points[lay.index(a, b)]);
            let mut area = 0.0;
            let mut sines = [0.0; 4];
            for v in 0..4 {
                let (q, next, prev) = (p[v], p[(v + 1) % 4], p[(v + 3) % 4]);
                area += q[0] * next[1] - q[1] * next[0];
                let (a, b) = (
                    [next[0] - q[0], next[1] - q[1]],
                    [prev[0] - q[0], prev[1] - q[1]],
                );
                sines[v] = (a[0] * b[1] - a[1] * b[0]) / (a[0].hypot(a[1]) * b[0].hypot(b[1]));
            }
            cells.push((corners, area, sines));
        }
    }
    let positive = cells.iter().filter(|c| c.1 > 0.0).count();
    let sign = if 2 * positive >= cells.len() {
        1.0
    } else {
        -1.0
    };
    let folded: Vec<_> = cells
        .iter()
        .map(|(corners, _, sines)| {
            (
                corners,
                sines.iter().map(|s| s * sign).fold(f64::INFINITY, f64::min),
            )
        })
        .filter(|(_, sine)| *sine <= 0.0 || sine.is_nan())
        .collect();
    let worst = folded.iter().min_by(|a, b| a.1.total_cmp(&b.1));
    Err(StackError::Folded(Box::new(FoldedSection {
        solve,
        eta,
        untangle_steps: grid.solve.untangle_steps,
        initial_min_scj: grid.solve.initial_min_scj,
        final_min_scj: grid
            .solve
            .min_scj_history
            .last()
            .copied()
            .unwrap_or(grid.solve.initial_min_scj),
        folded_cells: folded.len(),
        worst_cell: worst.map_or([0, 0], |(c, _)| [c[0].0, c[0].1]),
        worst_fixed_corners: worst.map_or(0, |(c, _)| c.iter().filter(|n| fixed(**n)).count()),
    })))
}

/// The 3-D D32 refusal of a law first layer under `openfoam`, before any 3-D coordinate: the
/// planned blade faces and endwall cells, extruded along their planned lines, need at least these
/// first layers to reach the determinant threshold.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FirstLayerRefusal {
    pub first_layer_m: f64,
    pub blade: FirstLayerBound,
    pub endwall: FirstLayerBound,
}

impl FirstLayerRefusal {
    /// The smallest first layer both walls accept at this layout.
    pub fn passing_first_layer_m(&self) -> f64 {
        self.blade
            .min_first_layer_m
            .max(self.endwall.min_first_layer_m)
    }
}

impl std::fmt::Display for FirstLayerRefusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let worst = if self.blade.min_first_layer_m >= self.endwall.min_first_layer_m {
            ("blade face", &self.blade)
        } else {
            ("endwall cell", &self.endwall)
        };
        write!(
            f,
            "3-D D32: the planned first layer {:e} m is below the openfoam determinant bound \
             (blade faces need {:e} m, endwall cells {:e} m; worst a {} near ({:.6}, {:.6}, {:.6}) m{}); \
             a first layer of at least {:e} m passes at this layout",
            self.first_layer_m,
            self.blade.min_first_layer_m,
            self.endwall.min_first_layer_m,
            worst.0,
            worst.1.worst_centre_m.x,
            worst.1.worst_centre_m.y,
            worst.1.worst_centre_m.z,
            match self.blade.impossible + self.endwall.impossible {
                0 => String::new(),
                n => format!("; {n} cells pass at no height"),
            },
            self.passing_first_layer_m(),
        )
    }
}

/// The endwall a fillet joins the blade at.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum FilletEnd {
    Hub,
    Shroud,
}

impl FilletEnd {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Hub => "hub",
            Self::Shroud => "shroud",
        }
    }
}

/// A declared fillet's clearance as planned (FR-13, D106): the bound `r_f + 2 h₁` against
/// R3's smallest cap among the spans within `r_f` of its endwall (at the blade's smallest height),
/// and the planned ring at that span.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FilletClearance {
    pub end: FilletEnd,
    pub radius_m: f64,
    /// The blade's first layer `h₁`.
    pub first_layer_m: f64,
    /// `r_f + 2 h₁`.
    pub bound_m: f64,
    /// Spans checked: every planned span within `r_f` of the endwall, the endwall's own included.
    pub spans: usize,
    pub ring_layers: usize,
    /// The span of the smallest cap among them, at span fraction `eta`: R3's cap there and the
    /// planned ring's thickness.
    pub eta: f64,
    pub thickness_m: f64,
    pub cap: R3Cap,
}

impl FilletClearance {
    /// Whether R3's cap admits the bound (to rounding of the capped offsets).
    pub fn holds(&self) -> bool {
        reaches(self.cap.cap_m(), self.bound_m)
    }

    /// The largest radius R3's cap admits at this span: the cap less the two first layers.
    pub fn admissible_radius_m(&self) -> f64 {
        (self.cap.cap_m() - 2.0 * self.first_layer_m).max(0.0)
    }
}

fn reaches(thickness_m: f64, bound_m: f64) -> bool {
    thickness_m >= bound_m * (1.0 - 1e-12)
}

/// The refusal of a declared fillet whose clearance R3's cap does not admit, before any 3-D
/// coordinate.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FilletRefusal {
    pub row: String,
    pub clearance: FilletClearance,
}

impl std::fmt::Display for FilletRefusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let c = &self.clearance;
        let end = c.end.as_str();
        write!(
            f,
            "fillet clearance: row {}: the {end} fillet of radius {:e} m needs an O-ring at least \
             r_f + 2 h₁ = {:e} m thick (h₁ {:e} m) at every span within {:e} m of the {end}, but at \
             span η {:.4} R3 caps it at {:e} m (throat cap {:e} m of a wall gap {:e} m, station cap \
             {:e} m of a station gap {:e} m); a {end} fillet radius of at most {:e} m fits",
            self.row,
            c.radius_m,
            c.bound_m,
            c.first_layer_m,
            c.radius_m,
            c.eta,
            c.cap.cap_m(),
            c.cap.throat_cap_m,
            c.cap.wall_gap_m,
            c.cap.station_cap_m,
            c.cap.station_gap_m,
            c.admissible_radius_m(),
        )
    }
}

/// The declared fillets of `fillet` that the blade can carry: a fillet joins the blade to an
/// endwall it meets, so a tip gap has no casing fillet and a hub gap no hub fillet.
fn fillet_ends(
    fillet: &FilletSpec,
    row: &str,
    clearance: &opengrid_geom::Clearance,
) -> Result<Vec<(FilletEnd, f64)>, StackError> {
    let mut ends = Vec::new();
    for (end, radius) in [
        (FilletEnd::Hub, fillet.hub_radius_m),
        (FilletEnd::Shroud, fillet.shroud_radius_m),
    ] {
        let Some(radius) = radius else { continue };
        let gap = match (end, clearance) {
            (FilletEnd::Hub, opengrid_geom::Clearance::Hub { gap_m })
            | (FilletEnd::Shroud, opengrid_geom::Clearance::Tip { gap_m }) => Some(gap_m),
            _ => None,
        };
        if let Some(gap_m) = gap {
            return Err(StackError::Spec(format!(
                "row {row}: a {} fillet joins the blade to the {}, but the blade has a {gap_m:e} m \
                 gap there",
                end.as_str(),
                end.as_str()
            )));
        }
        ends.push((end, radius));
    }
    Ok(ends)
}

/// The clearance of the fillet at `end`: every planned span within `radius` of the endwall (by
/// the blade's smallest height `height`) planned as the build plans it, the smallest cap kept.
/// Where R3's cap admits the bound the planned ring must reach it.
#[allow(clippy::too_many_arguments)]
fn fillet_clearance(
    frame: &RowFrame,
    layout: &RowLayout,
    law: &SpacingLaw,
    params: &OhParams,
    etas: &[f64],
    height: f64,
    end: FilletEnd,
    radius: f64,
) -> Result<FilletClearance, StackError> {
    let bound = fillet_floor(radius, law.first_layer_m);
    let mut smallest: Option<FilletClearance> = None;
    let mut spans = 0;
    for &eta in etas {
        let distance = match end {
            FilletEnd::Hub => eta,
            FilletEnd::Shroud => 1.0 - eta,
        } * height;
        if distance > 0.0 && distance >= radius {
            continue;
        }
        spans += 1;
        let span = SpanSection::new(frame, eta).map_err(at_span(eta))?;
        let fixed = layout.fixed_at(eta);
        let wall = plan_wall_with(&span.section, law, params, &fixed).map_err(at_span(eta))?;
        let cap = r3_cap(&span.section, &wall, params);
        let ring = plan_ring_with(&span.section, &wall, params, &fixed).map_err(at_span(eta))?;
        let thickness = ring.ring_plan.thickness_m;
        if reaches(cap.cap_m(), bound) && !reaches(thickness, bound) {
            return Err(StackError::Invariant(format!(
                "the {} fillet's ring at span η {eta:.4} is {thickness:e} m thick, under its \
                 bound {bound:e} m, though R3's cap {:e} m admits it",
                end.as_str(),
                cap.cap_m()
            )));
        }
        if smallest.is_none_or(|s| cap.cap_m() < s.cap.cap_m()) {
            smallest = Some(FilletClearance {
                end,
                radius_m: radius,
                first_layer_m: law.first_layer_m,
                bound_m: bound,
                spans: 0,
                ring_layers: ring.ring_plan.layers,
                eta,
                thickness_m: thickness,
                cap,
            });
        }
    }
    let mut clearance = smallest.ok_or_else(|| {
        StackError::Invariant(format!("no planned span at the {} endwall", end.as_str()))
    })?;
    clearance.spans = spans;
    Ok(clearance)
}

pub(crate) fn at_span(eta: f64) -> impl Fn(OhError) -> StackError {
    move |source| StackError::Span { eta, source }
}

/// How the curvature-mark tolerance follows the refinement factor `f`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum FidelityScaling {
    /// The section tolerance `δ₁ = wall_fidelity_tolerance(c_ref)` at every factor (the 2-D
    /// rule; order 043's stacks).
    Fixed,
    /// `δ₁ / f²`, so the curvature-limited spacing `√(4Rδ)` scales as `1/f` like every other
    /// spacing, up to `2 δ₁` = min(0.1 mm, 0.1 % chord): the fidelity screen itself, where the
    /// marks' chord sagitta `δ/2` is half of it. Relaxed beyond the screen (`4 δ₁` at `f = ½`),
    /// LSRR S1's coarse LE arc folds the passage cells beside the hole edge.
    Scaled,
}

impl FidelityScaling {
    pub fn tolerance_m(self, chord_m: f64, factor: f64) -> f64 {
        let base = wall_fidelity_tolerance(chord_m);
        match self {
            Self::Fixed => base,
            Self::Scaled => (base / (factor * factor)).min(2.0 * base),
        }
    }
}

/// How the blade and endwall first layers of a stack are set.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum FirstLayers {
    /// The law's first layer at the blade and both endwalls (S-su2-3d). Under `openfoam` the plan
    /// refuses it when a planned prism needs a thicker first layer (the 3-D D32 refusal, §6).
    Law,
    /// The planned-prism bounds of §6 times these margins, found by shear-aware rounds (S-foam-3d:
    /// [`HEIGHT_MARGIN`] at both).
    Bound {
        blade_margin: f64,
        endwall_margin: f64,
    },
}

impl FirstLayers {
    /// The profile's default: the bounds with [`HEIGHT_MARGIN`] under `openfoam`, the law under
    /// `su2`.
    pub fn default_for(profile: QualityProfile) -> Self {
        match profile {
            QualityProfile::Openfoam => Self::Bound {
                blade_margin: HEIGHT_MARGIN,
                endwall_margin: HEIGHT_MARGIN,
            },
            QualityProfile::Su2 => Self::Law,
        }
    }
}

/// The parameters of a stacked row; the defaults are the product construction
/// (ARCHITECTURE.md §7.3).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct StackParams {
    pub profile: QualityProfile,
    /// Refinement factor `f`: every spacing over `f`, growth `1.18^(1/f)`.
    pub factor: f64,
    /// The spacing law at factor 1 in metres (D30); its `first_layer_rule` is not read
    /// ([`StackParams::first_layers`] decides). `None`: the development-set law relative to the
    /// mid-span chord ([`SpacingLaw::relative`]).
    pub spacing: Option<SpacingSpec>,
    /// `None`: [`FirstLayers::default_for`] the profile.
    pub first_layers: Option<FirstLayers>,
    /// Inlet and outlet stations (the default: the spec's, at least ½ axial chord clear of the
    /// blade at every probe span).
    pub stations: StationSpec,
    /// Ordered physical axial planes that receive exact internal grid columns.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub interior_stations_m: Vec<f64>,
    pub control_spans: usize,
    pub probe_spans: Vec<f64>,
    pub tolerance_master: f64,
    pub tolerance_warm: f64,
    /// One Picard cache (symbolic LU and last numeric LU) for every span.
    pub reuse_lu: bool,
    pub fidelity: FidelityScaling,
    /// The law's LE/TE spacing multiplied by this (the sliver remedy along the wall).
    pub le_te_scale: f64,
    /// Largest spanwise spacing (m) at this factor; `None`: the law's core spacing.
    pub span_spacing_m: Option<f64>,
    /// The per-layer sliver test requires `DETERMINANT_THRESHOLD × sliver_margin`.
    pub sliver_margin: f64,
    /// Every span's ring is marched under `OhParams::ring_bridge` (order 047); `false` keeps
    /// order 028's march.
    pub ring_bridge: bool,
    /// `gap` meshes the case's declared tip or hub clearance; `excluded` the blade span only.
    pub clearance: ClearanceTreatment,
    /// Axial ranges of the rotating hub and casing (the endwall split, `hub` / `hub_static`,
    /// `shroud` / `shroud_static`) and the hub-leak strip, from the spec.
    pub hub_rotating_m: Option<Vec<[f64; 2]>>,
    pub shroud_rotating_m: Option<Vec<[f64; 2]>>,
    pub hub_leak: Option<HubLeak>,
    /// The side a tip or hub footprint's narrower end widens on ([`gap::EqualEnds`]).
    #[serde(default)]
    pub ends: gap::EqualEnds,
    /// [`OhParams::outlet_break_columns`] at every span (the spec's `row.outlet_break_columns`).
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub outlet_break_columns: bool,
    /// The spec's `row.fillet`: the ring clears each declared fillet or the row is refused.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fillet: Option<FilletSpec>,
}

impl Default for StackParams {
    fn default() -> Self {
        Self {
            profile: QualityProfile::Su2,
            factor: 1.0,
            spacing: None,
            first_layers: None,
            stations: StationSpec::Source {
                min_axial_chords: 0.5,
            },
            interior_stations_m: Vec::new(),
            control_spans: CONTROL_SPANS,
            probe_spans: PROBE_SPANS.to_vec(),
            tolerance_master: TOLERANCE_MASTER,
            tolerance_warm: TOLERANCE_WARM,
            reuse_lu: true,
            fidelity: FidelityScaling::Scaled,
            le_te_scale: 1.0,
            span_spacing_m: None,
            sliver_margin: SLIVER_MARGIN,
            ring_bridge: true,
            clearance: ClearanceTreatment::Excluded,
            hub_rotating_m: None,
            shroud_rotating_m: None,
            hub_leak: None,
            ends: gap::EqualEnds::Balanced,
            outlet_break_columns: false,
            fillet: None,
        }
    }
}

impl StackParams {
    /// The parameters of a spec in the 3-D blade-row form: its profile, factor, law, stations,
    /// first-layer rules, largest spanwise spacing (divided by the factor like every spacing), the
    /// clearance treatment, the endwall split and the hub-leak strip.
    pub fn from_spec(spec: &MeshSpec) -> Result<Self, StackError> {
        let row = spec
            .row
            .as_ref()
            .ok_or_else(|| StackError::Params("the spec has no blade-row form (`row`)".into()))?;
        let first_layers = match (spec.spacing.first_layer_rule, row.endwall_first_layer) {
            (FirstLayerRule::Spacing, EndwallFirstLayer::Blade) => FirstLayers::Law,
            (
                FirstLayerRule::D32Margin { margin },
                EndwallFirstLayer::D32Margin { margin: endwall },
            ) => FirstLayers::Bound {
                blade_margin: margin,
                endwall_margin: endwall,
            },
            _ => {
                return Err(StackError::Params(
                    "the blade-row form takes (spacing, blade) or (d32_margin, d32_margin)".into(),
                ));
            }
        };
        Ok(Self {
            profile: spec.profile,
            factor: spec.refinement_factor,
            spacing: Some(spec.spacing.clone()),
            first_layers: Some(first_layers),
            stations: spec.stations.clone(),
            interior_stations_m: row.interior_stations_m.clone(),
            span_spacing_m: row
                .max_span_spacing_m
                .map(|spacing| spacing / spec.refinement_factor),
            clearance: row.clearance,
            hub_rotating_m: row.hub_rotating_m.clone(),
            shroud_rotating_m: row.shroud_rotating_m.clone(),
            hub_leak: row.hub_leak,
            outlet_break_columns: row.outlet_break_columns,
            fillet: row.fillet,
            ..Self::default()
        })
    }

    /// The first-layer rule in force.
    pub fn first_layers(&self) -> FirstLayers {
        self.first_layers
            .unwrap_or_else(|| FirstLayers::default_for(self.profile))
    }

    fn validate(&self) -> Result<(), StackError> {
        let positive = |v: f64| v.is_finite() && v > 0.0;
        let probes_ok = self.probe_spans.len() >= 2
            && self.probe_spans.windows(2).all(|w| w[0] < w[1])
            && self.probe_spans.iter().all(|e| (0.0..=1.0).contains(e));
        let margins_ok = match self.first_layers() {
            FirstLayers::Law => true,
            FirstLayers::Bound {
                blade_margin,
                endwall_margin,
            } => positive(blade_margin) && positive(endwall_margin),
        };
        let spacing_ok = self.spacing.as_ref().is_none_or(|s| {
            [
                s.first_layer_m,
                s.le_te_m,
                s.max_tangential_m,
                s.core_m,
                s.inlet_outlet_m,
            ]
            .into_iter()
            .all(positive)
                && s.growth.is_finite()
                && s.growth > 1.0
        });
        let stations_ok = match self.stations {
            StationSpec::Source { min_axial_chords } => {
                min_axial_chords.is_finite() && min_axial_chords >= 0.0
            }
            StationSpec::Explicit {
                inlet_m,
                outlet_m,
                inlet_theta_rad,
                outlet_theta_rad,
            } => {
                inlet_m.is_finite()
                    && outlet_m.is_finite()
                    && inlet_m < outlet_m
                    && [inlet_theta_rad, outlet_theta_rad]
                        .into_iter()
                        .flatten()
                        .all(f64::is_finite)
            }
        };
        let interior_stations_ok = self.interior_stations_m.iter().all(|z| z.is_finite())
            && self
                .interior_stations_m
                .windows(2)
                .all(|pair| pair[0] < pair[1]);
        let endwalls_ok = [&self.hub_rotating_m, &self.shroud_rotating_m]
            .into_iter()
            .flatten()
            .all(|ranges| {
                ranges
                    .iter()
                    .all(|[a, b]| a.is_finite() && b.is_finite() && a <= b)
            })
            && self
                .hub_leak
                .is_none_or(|leak| leak.z_end_m.is_finite() && positive(leak.gap_m))
            && self.fillet.is_none_or(|fillet| {
                fillet.max_radius_m().is_some()
                    && [fillet.hub_radius_m, fillet.shroud_radius_m]
                        .into_iter()
                        .flatten()
                        .all(positive)
            });
        if !positive(self.factor)
            || !stations_ok
            || !interior_stations_ok
            || !endwalls_ok
            || self.control_spans < 2
            || !probes_ok
            || !margins_ok
            || !spacing_ok
            || !positive(self.tolerance_master)
            || !positive(self.tolerance_warm)
            || !positive(self.le_te_scale)
            || !positive(self.sliver_margin)
            || self.span_spacing_m.is_some_and(|s| !positive(s))
        {
            return Err(StackError::Params(format!("{self:?}")));
        }
        Ok(())
    }
}

/// A tracing span named like the collector's stages (`opengrid_stage`), so every stage of a stack
/// is visible to any subscriber; the wall times themselves are in [`PlanTimings`] and
/// [`BuildTimings`].
fn stage_span(name: &'static str) -> tracing::span::EnteredSpan {
    tracing::info_span!("opengrid_stage", stage = name).entered()
}

/// Cell and point counts of the stack, from the layout and the span count alone (§9), with the
/// gap's from its layer count and the butterfly (both known before any 3-D coordinate).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct StackCounts {
    pub layout: LayoutCounts,
    /// Blade spans.
    pub spans: usize,
    pub cells_2d: usize,
    pub points_2d: usize,
    /// Every cell and point of the row, the gap's included.
    pub cells: usize,
    pub points: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gap: Option<GapCounts>,
}

/// The counts of a clearance gap: `layers` gap layers of the passage and ring quads plus the
/// butterfly's `footprint_quads`, whose `footprint_nodes` local nodes repeat on the blade-end level
/// and every gap level.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct GapCounts {
    pub layers: usize,
    pub footprint_quads: usize,
    pub footprint_nodes: usize,
    /// Cells of the blade layers, of the gap layers (footprint included) and of the footprint.
    pub blade_cells: usize,
    pub gap_cells: usize,
    pub footprint_cells: usize,
}

impl StackCounts {
    /// `I = n_in + n_s + n_out`, `J = 2 n_lo + n_e`, `n_w = 2(n_s + n_e)`:
    /// `cells_2d = n_w L + I J − n_s n_e`, `points_2d = (I + 1)(J + 1) − (n_s − 1)(n_e − 1) + n_w L`.
    pub fn new(layout: LayoutCounts, spans: usize) -> Self {
        let LayoutCounts {
            n_s,
            n_e,
            layers,
            n_lo,
            n_in,
            n_out,
        } = layout;
        let (i, j, n_w) = (n_in + n_s + n_out, 2 * n_lo + n_e, 2 * (n_s + n_e));
        let cells_2d = n_w * layers + i * j - n_s * n_e;
        let points_2d = (i + 1) * (j + 1) - (n_s - 1) * (n_e - 1) + n_w * layers;
        Self {
            layout,
            spans,
            cells_2d,
            points_2d,
            cells: spans.saturating_sub(1) * cells_2d,
            points: spans * points_2d,
            gap: None,
        }
    }

    /// The counts with a gap of `layers` layers and a butterfly of `footprint_quads` quads on
    /// `footprint_nodes` local nodes: `(spans − 1 + layers) cells_2d + layers footprint_quads`
    /// cells, `(spans + layers) points_2d + (layers + 1) footprint_nodes` points.
    pub fn with_gap(
        layout: LayoutCounts,
        spans: usize,
        layers: usize,
        footprint_quads: usize,
        footprint_nodes: usize,
    ) -> Self {
        let blade = Self::new(layout, spans);
        let gap = GapCounts {
            layers,
            footprint_quads,
            footprint_nodes,
            blade_cells: blade.cells,
            gap_cells: layers * (blade.cells_2d + footprint_quads),
            footprint_cells: layers * footprint_quads,
        };
        Self {
            cells: blade.cells + gap.gap_cells,
            points: (spans + layers) * blade.points_2d + (layers + 1) * footprint_nodes,
            gap: Some(gap),
            ..blade
        }
    }
}

/// The spanwise distribution: first spacing `h_end` at both endwalls, growth `growth`, at most
/// `cap`, over the smallest blade height `height` between the stations (§7).
pub fn span_fractions(height: f64, h_end: f64, growth: f64, cap: f64) -> Vec<f64> {
    let n = icount(seg_count(height, Some(h_end), Some(h_end), growth, cap));
    seg_nodes(height, n, Some(h_end), Some(h_end), growth, cap)
}

/// The spanwise distribution of [`span_fractions`] with spanwise `marks` `(position along the
/// height, spacing)` graded at the growth.
pub fn span_fractions_marked(
    height: f64,
    h_end: f64,
    growth: f64,
    cap: f64,
    marks: &[Mark],
) -> Vec<f64> {
    if marks.is_empty() {
        return span_fractions(height, h_end, growth, cap);
    }
    let law = seg_law(height, Some(h_end), Some(h_end), marks, growth, cap);
    let n = icount(law.count());
    law.nodes(n).into_iter().map(|s| s / height).collect()
}

/// Rounds of the spanwise fidelity marks before the plan refuses.
pub const SPAN_FIDELITY_ROUNDS: usize = 6;

/// A spanwise fidelity refusal (plan stage `plan_3d_span_fidelity`): after
/// [`SPAN_FIDELITY_ROUNDS`] rounds of marks a layer's wall-node lines still bow past the blade's
/// QT-6 budget; the spanwise spacing that would pass there.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SpanFidelityRefusal {
    pub bow_m: f64,
    pub budget_m: f64,
    /// The worst layer's middle span.
    pub eta: f64,
    pub spans: usize,
    pub rounds: usize,
    pub passing_span_spacing_m: f64,
}

impl std::fmt::Display for SpanFidelityRefusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "spanwise fidelity: the blade bows {:e} m off a {} spans' layer chord at η {:.4} \
             against {:e} m after {} rounds of marks; a spanwise spacing of at most {:e} m there \
             passes",
            self.bow_m,
            self.spans,
            self.eta,
            self.budget_m,
            self.rounds,
            self.passing_span_spacing_m
        )
    }
}

/// What the spanwise fidelity stage did: the distribution, its marks, and the wall-node lines it
/// evaluated.
struct SpanFidelity {
    etas: Vec<f64>,
    marks: usize,
    evaluations: usize,
    /// The sections at `etas`, by the bits of their η.
    sections: std::collections::BTreeMap<u64, SpanSection>,
}

/// The span sections the plan already cut (the spanwise fidelity stage's, at the final span
/// fractions) for the build, which would cut the same ones again; tied to the frame they were cut
/// on, and unused for any other.
#[derive(Debug, Clone, Default)]
pub struct PlannedSections {
    frame: Option<FrameKey>,
    sections: std::collections::BTreeMap<u64, SpanSection>,
}

/// What a span section depends on besides η: the frame's blade and stations.
#[derive(Debug, Clone)]
struct FrameKey {
    blade: Arc<stream::BladeRow>,
    values: [u64; 4],
    station_theta_rad: [Option<u64>; 2],
    interior_stations: Vec<u64>,
}

impl FrameKey {
    fn of(frame: &RowFrame) -> Self {
        Self {
            blade: frame.blade.clone(),
            values: [frame.z_in_m, frame.z_out_m, frame.theta_ref, frame.z0_m].map(f64::to_bits),
            station_theta_rad: frame.station_theta_rad.map(|t| t.map(f64::to_bits)),
            interior_stations: frame
                .interior_stations_m
                .iter()
                .map(|z| z.to_bits())
                .collect(),
        }
    }
}

impl PartialEq for FrameKey {
    fn eq(&self, other: &Self) -> bool {
        Arc::ptr_eq(&self.blade, &other.blade)
            && self.values == other.values
            && self.station_theta_rad == other.station_theta_rad
            && self.interior_stations == other.interior_stations
    }
}

impl PlannedSections {
    fn new(frame: &RowFrame, sections: std::collections::BTreeMap<u64, SpanSection>) -> Self {
        Self {
            frame: Some(FrameKey::of(frame)),
            sections,
        }
    }

    /// `SpanSection::new(frame, eta)` when it was cut on this frame.
    fn get(&self, frame: &RowFrame, eta: f64) -> Option<SpanSection> {
        let section = self.sections.get(&eta.to_bits())?;
        (self.frame.as_ref() == Some(&FrameKey::of(frame))).then(|| section.clone())
    }
}
/// A mark's spacing below the linear sag law's `Δ budget / bow`: the wall-node lines kink at the
/// control spans (their fractions are interpolated linearly in η), where the bow falls only
/// linearly with the spacing.
pub const SPAN_FIDELITY_MARGIN: f64 = 0.9;

/// The blade's wall nodes at span `eta` under the layout, on the spec surface, and the section.
fn wall_points(
    frame: &RowFrame,
    layout: &RowLayout,
    law: &SpacingLaw,
    oh: &OhParams,
    eta: f64,
) -> Result<(Vec<Point3>, SpanSection), StackError> {
    let span = SpanSection::new(frame, eta).map_err(at_span(eta))?;
    let wall =
        plan_wall_with(&span.section, law, oh, &layout.fixed_at(eta)).map_err(at_span(eta))?;
    let points = wall
        .wall_nodes
        .points
        .iter()
        .map(|p| span.map.inverse(*p))
        .collect();
    Ok((points, span))
}

/// The largest bow off its spanwise chord, normal to the blade, of the wall-node lines between
/// spans `a` and `b`, measured at the layer's middle span.
fn layer_bow(ends: [&[Point3]; 2], middle: &[Point3]) -> f64 {
    let n = middle.len();
    (0..n)
        .map(|k| {
            let chord = (ends[0][k] + ends[1][k]) * 0.5;
            let along = middle[(k + 1) % n] - middle[(k + n - 1) % n];
            let normal = along.cross(ends[1][k] - ends[0][k]);
            let length = normal.norm();
            if length > 0.0 {
                ((middle[k] - chord).dot(normal) / length).abs()
            } else {
                (middle[k] - chord).norm()
            }
        })
        .fold(0.0, f64::max)
}

/// QT-6 by construction in span: every layer's wall-node lines must bow off their spanwise chords
/// by at most `budget`; a layer `Δ` thick that bows `d` more gets spanwise marks at its ends and
/// middle with the spacing `SPAN_FIDELITY_MARGIN Δ budget / d`, and the distribution is re-planned
/// with every mark, for at most [`SPAN_FIDELITY_ROUNDS`]; then it refuses with the spacing that
/// would pass. Returns the distribution and its marks (none, and the distribution unchanged, where
/// nothing bows past the budget).
fn span_fidelity(
    frame: &RowFrame,
    layout: &RowLayout,
    law: &SpacingLaw,
    oh: &OhParams,
    [height, h_end, growth, cap]: [f64; 4],
    etas: Vec<f64>,
    budget: f64,
) -> Result<SpanFidelity, StackError> {
    let mut known: std::collections::BTreeMap<u64, Vec<Point3>> = Default::default();
    let mut sections: std::collections::BTreeMap<u64, SpanSection> = Default::default();
    let mut at = |eta: f64| -> Result<Vec<Point3>, StackError> {
        if let Some(points) = known.get(&eta.to_bits()) {
            return Ok(points.clone());
        }
        let (points, section) = wall_points(frame, layout, law, oh, eta)?;
        known.insert(eta.to_bits(), points.clone());
        sections.insert(eta.to_bits(), section);
        Ok(points)
    };
    let mut marks: Vec<Mark> = Vec::new();
    let mut etas = etas;
    for round in 0..=SPAN_FIDELITY_ROUNDS {
        let mut worst: Option<(f64, f64, f64)> = None;
        let mut added = Vec::new();
        for w in etas.windows(2) {
            let (a, b, m) = (w[0], w[1], 0.5 * (w[0] + w[1]));
            let (pa, pb, pm) = (at(a)?, at(b)?, at(m)?);
            let bow = layer_bow([&pa, &pb], &pm);
            if bow > budget {
                // The whole layer: the bow can come from a kink anywhere in it.
                let spacing = SPAN_FIDELITY_MARGIN * (b - a) * height * budget / bow;
                added.extend([a, m, b].map(|eta| (eta * height, spacing)));
                if worst.is_none_or(|(d, _, _)| bow > d) {
                    worst = Some((bow, m, spacing));
                }
            }
        }
        let Some((bow, eta, spacing)) = worst else {
            let evaluations = known.len();
            let kept = etas
                .iter()
                .filter_map(|eta| {
                    let key = eta.to_bits();
                    sections.remove(&key).map(|section| (key, section))
                })
                .collect();
            return Ok(SpanFidelity {
                etas,
                marks: marks.len(),
                evaluations,
                sections: kept,
            });
        };
        if round == SPAN_FIDELITY_ROUNDS {
            return Err(StackError::SpanFidelity(Box::new(SpanFidelityRefusal {
                bow_m: bow,
                budget_m: budget,
                eta,
                spans: etas.len(),
                rounds: SPAN_FIDELITY_ROUNDS,
                passing_span_spacing_m: spacing,
            })));
        }
        marks.extend(added);
        marks.sort_by(|x, y| x.0.total_cmp(&y.0));
        etas = span_fractions_marked(height, h_end, growth, cap, &marks);
    }
    unreachable!("the last round returns")
}

/// C2 edge terms linearly interpolated in η between the probe controls.
pub fn c2_at(controls: &[(f64, C2State)], eta: f64) -> C2State {
    let k = controls
        .partition_point(|(e, _)| *e <= eta)
        .clamp(1, controls.len() - 1);
    let (e0, a) = &controls[k - 1];
    let (e1, b) = &controls[k];
    let w = ((eta - e0) / (e1 - e0)).clamp(0.0, 1.0);
    a.lerp(b, w)
}

/// One round of the shear-aware `openfoam` first layers (§6).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FirstLayerRound {
    pub blade_used_m: f64,
    pub endwall: FirstLayerBound,
    pub blade: FirstLayerBound,
    pub spans: usize,
}

/// Wall time of the planning stages (seconds) and the work each did.
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct PlanTimings {
    /// Spec, stations, θ reference and the reference section.
    pub row_s: f64,
    /// The control sections.
    pub sections_s: f64,
    pub layout: LayoutTimings,
    /// The C2 solves at the probe controls (every round's).
    pub controls_s: f64,
    pub probe_solves: usize,
    /// The spanwise fidelity marks (stage `plan_3d_span_fidelity`): their time, the marks placed
    /// and the wall-node lines evaluated.
    #[serde(default)]
    pub span_fidelity_s: f64,
    #[serde(default)]
    pub span_fidelity_marks: usize,
    #[serde(default)]
    pub span_fidelity_evaluations: usize,
    /// The end-section solves and the blade pre-pass of the first-layer rounds (and of the 3-D D32
    /// check of a law first layer).
    pub first_layer_s: f64,
    pub first_layer_rounds: usize,
    pub end_section_solves: usize,
    /// The gap's planning and its butterfly (stages `plan_gap` and `butterfly`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gap: Option<gap::GapTimings>,
    pub total_s: f64,
}

/// Everything decided before the first 3-D coordinate.
#[derive(Debug, Clone)]
pub struct StackPlan {
    pub frame: RowFrame,
    pub params: StackParams,
    /// The first-layer rule applied.
    pub first_layers: FirstLayers,
    pub oh_params: OhParams,
    /// The row's law with the blade first layer.
    pub law: SpacingLaw,
    pub chord_ref_m: f64,
    pub layout: RowLayout,
    /// C2 edge terms solved at the probe controls (η ascending).
    pub c2_controls: Vec<(f64, C2State)>,
    pub first_layer_blade_m: f64,
    pub first_layer_endwall_m: f64,
    pub first_layer_rounds: Vec<FirstLayerRound>,
    pub blade_height_min_m: f64,
    pub span_spacing_m: f64,
    pub span_fractions: Vec<f64>,
    /// The clearance gap, when the spec meshes the case's declared one.
    pub gap: Option<gap::GapPlan>,
    /// Each declared fillet's clearance, every one holding (a failing one refuses the plan).
    pub fillet: Vec<FilletClearance>,
    pub counts: StackCounts,
    pub timings: PlanTimings,
    pub planned_sections: PlannedSections,
    /// The span cap [`build_capped`] applied (the plan is then its re-plan).
    pub span_cap: Option<SpanCap>,
}

/// The blade region's span cap under `openfoam` (D73): when the per-layer sliver test
/// fails and thinner layers help, the row is re-planned at the passing spanwise spacing a rebuild
/// confirmed instead of being refused, as D32 re-plans a first layer.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SpanCap {
    /// The spans and spacing the law planned, and the cells its sliver test failed.
    pub law_spans: usize,
    pub law_span_spacing_m: f64,
    pub law_failed_cells: usize,
    /// The capped spanwise spacing and its span count.
    pub span_spacing_m: f64,
    pub spans: usize,
    /// Re-plans and rebuilds up to the passing one, and their wall time (s).
    pub rebuilds: usize,
    pub cap_s: f64,
}

/// A sliver refusal: the report and the spanwise spacing that would pass, estimated on the
/// failed cells (their spanwise extrusions scaled) and, when [`confirm`] ran, verified by
/// re-planning and rebuilding. No refusal carries a mesh.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SliverRefusal {
    pub report: SliverReport,
    pub spans: usize,
    pub span_spacing_m: f64,
    pub le_te_m: f64,
    /// The spanwise spacing and its span count that pass; `None` when thinner layers do not help
    /// a failed cell (then only a coarser in-plane wall spacing can).
    pub passing_span_spacing_m: Option<f64>,
    pub passing_spans: Option<usize>,
    /// Whether [`confirm`] ran on this refusal.
    pub confirmation_ran: bool,
    /// Whether a rebuild with that spacing passed (otherwise it is the last estimate).
    pub verified: bool,
    pub rebuilds: usize,
    /// Wall time of the confirmation rounds (s).
    pub confirm_s: f64,
}

impl std::fmt::Display for SliverRefusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let worst = self.report.worst.expect("a refusal has a worst cell");
        write!(
            f,
            "3-D D32: {} cells in {} spanwise layers fall below the openfoam determinant {:e} \
             (worst {:e}, {:?} of layer {}: in-plane edge {:e} m under a {:e} m layer near \
             ({:.6}, {:.6}, {:.6}) m) with {} spans at most {:e} m apart and LE/TE spacing {:e} m",
            self.report.failed,
            self.report.failed_layers.len(),
            self.report.required_determinant,
            worst.determinant,
            worst.site,
            worst.layer,
            worst.shortest_edge_m,
            worst.layer_height_m,
            worst.centre_m.x,
            worst.centre_m.y,
            worst.centre_m.z,
            self.spans,
            self.span_spacing_m,
            self.le_te_m,
        )?;
        match self.passing_spans.zip(self.passing_span_spacing_m) {
            Some((n, spacing)) if self.verified => write!(
                f,
                "; {n} spans (spanwise spacing at most {spacing:e} m) pass, confirmed by {} \
                 rebuild(s), or a coarser LE/TE spacing thickening the rows it seeds",
                self.rebuilds
            ),
            Some((n, spacing)) if self.confirmation_ran => write!(
                f,
                "; about {n} spans (spanwise spacing at most {spacing:e} m, not confirmed by \
                 {} rebuilds) or a coarser LE/TE spacing",
                self.rebuilds
            ),
            Some((n, spacing)) => write!(
                f,
                "; about {n} spans (spanwise spacing at most {spacing:e} m, estimated; \
                 confirmation skipped) or a coarser LE/TE spacing"
            ),
            None => write!(
                f,
                "; thinner layers do not help, a coarser LE/TE spacing is needed"
            ),
        }
    }
}

/// The C2 terms and solved grids of the probe controls under the layout (§5). The terms are fixed
/// by the first `c2_steps` feedback steps, before any convergence test can end the solve, so the
/// grids are solved only to `tolerance` (the sliver test reads them).
fn probe_solves(
    controls: &[SpanSection],
    layout: &RowLayout,
    law: &SpacingLaw,
    params: &OhParams,
    tolerance: f64,
) -> Result<Vec<(f64, C2State, OhGrid)>, StackError> {
    let params = OhParams {
        tolerance,
        ..*params
    };
    let mut out = Vec::with_capacity(layout.probes.len());
    for probe in &layout.probes {
        let control = &controls[probe.control];
        let fixed = layout.fixed_at_control(probe.control);
        let (grid, state) = solve_section(control, law, &params, &fixed, Warm::default())
            .map_err(at_span(control.eta))?;
        unfolded(&grid, FoldedSolve::Probe, control.eta)?;
        out.push((control.eta, state, grid));
    }
    Ok(out)
}

/// Plan, TFI and solve of one section under `fixed`.
fn solve_section(
    span: &SpanSection,
    law: &SpacingLaw,
    params: &OhParams,
    fixed: &FixedLayout,
    warm: Warm<'_>,
) -> Result<(OhGrid, C2State), OhError> {
    let wall = plan_wall_with(&span.section, law, params, fixed)?;
    let ring = plan_ring_with(&span.section, &wall, params, fixed)?;
    let counts = plan_counts_with(&span.section, &wall, &ring, params, fixed)?;
    let initial = initial_grid(&span.section, &wall, &ring, &counts);
    let plan = OhPlan { wall, ring, counts };
    solve_grid_warm(&span.section, params, plan, initial, warm)
}

/// The solved end section at `eta` (frozen interpolated C2) as 3-D points and its cells, each
/// with its uncoupled station faces: passage points (hole interior at the origin) then ring points.
/// A solved end section's 3-D points and its cells, each with its uncoupled lateral faces.
type EndSection = (Vec<Point3>, Vec<([usize; 4], [bool; 4])>);

fn end_section(
    frame: &RowFrame,
    layout: &RowLayout,
    law: &SpacingLaw,
    params: &OhParams,
    c2_controls: &[(f64, C2State)],
    eta: f64,
) -> Result<EndSection, StackError> {
    let span = SpanSection::new(frame, eta).map_err(at_span(eta))?;
    let params = OhParams {
        c2_steps: 0,
        ..*params
    };
    let state = c2_at(c2_controls, eta);
    let warm = Warm {
        c2: Some(&state),
        ..Warm::default()
    };
    let (grid, _) =
        solve_section(&span, law, &params, &layout.fixed_at(eta), warm).map_err(at_span(eta))?;
    unfolded(&grid, FoldedSolve::EndSection, eta)?;
    let lay = grid.passage_initial.plan.layout;
    let solved = &grid.passage_final;
    let mut points: Vec<Point3> = solved
        .iter()
        .map(|q| {
            if q[0].is_nan() {
                Point3::ZERO
            } else {
                span.map.inverse(*q)
            }
        })
        .collect();
    let base = points.len();
    let ring = &grid.ring;
    points.extend(ring.points.iter().map(|q| span.map.inverse(*q)));
    let ring_id = |k: usize, l: usize| base + (k % ring.nodes) * (ring.layers + 1) + l;
    let mut quads = Vec::new();
    for i in 0..lay.i_max {
        for j in 0..lay.j_max {
            let q = [
                lay.index(i, j),
                lay.index(i + 1, j),
                lay.index(i + 1, j + 1),
                lay.index(i, j + 1),
            ];
            if q.iter().any(|v| solved[*v][0].is_nan()) {
                continue;
            }
            // The inlet face is edge 3 (i = 0), the outlet face edge 1 (i = I − 1).
            quads.push((q, [false, i + 1 == lay.i_max, false, i == 0]));
        }
    }
    for l in 0..ring.layers {
        for k in 0..ring.nodes {
            quads.push((
                [
                    ring_id(k, l),
                    ring_id(k, l + 1),
                    ring_id(k + 1, l + 1),
                    ring_id(k + 1, l),
                ],
                [false; 4],
            ));
        }
    }
    Ok((points, quads))
}

fn unit(v: Point3) -> Point3 {
    v / v.norm().max(1e-300)
}

/// The endwall cells of the solved hub and tip sections, extruded along their solved spanwise
/// lines (to the sections `ENDWALL_LINE_STEP` inside).
fn endwall_prisms(
    frame: &RowFrame,
    layout: &RowLayout,
    law: &SpacingLaw,
    params: &OhParams,
    c2_controls: &[(f64, C2State)],
) -> Result<Vec<PlannedPrism>, StackError> {
    let mut prisms = Vec::new();
    for (eta0, eta1) in [(0.0, ENDWALL_LINE_STEP), (1.0, 1.0 - ENDWALL_LINE_STEP)] {
        let (p0, quads) = end_section(frame, layout, law, params, c2_controls, eta0)?;
        let (p1, _) = end_section(frame, layout, law, params, c2_controls, eta1)?;
        for (q, uncoupled) in &quads {
            prisms.push(PlannedPrism {
                base: q.map(|v| p0[v]),
                dirs: q.map(|v| unit(p1[v] - p0[v])),
                uncoupled: *uncoupled,
            });
        }
    }
    Ok(prisms)
}

/// The planned blade faces between consecutive spans of `etas`, each vertex extruded along its
/// planned ring column (wall and ring only, no passage).
fn blade_prisms(
    frame: &RowFrame,
    layout: &RowLayout,
    law: &SpacingLaw,
    params: &OhParams,
    etas: &[f64],
) -> Result<Vec<PlannedPrism>, StackError> {
    let mut walls = Vec::with_capacity(etas.len());
    for &eta in etas {
        let span = SpanSection::new(frame, eta).map_err(at_span(eta))?;
        let fixed = layout.fixed_at(eta);
        let wall = plan_wall_with(&span.section, law, params, &fixed).map_err(at_span(eta))?;
        let ring = plan_ring_with(&span.section, &wall, params, &fixed).map_err(at_span(eta))?;
        let ring = &ring.ring;
        let w3: Vec<Point3> = (0..ring.nodes)
            .map(|k| span.map.inverse(ring.at(k, 0)))
            .collect();
        let d3: Vec<Point3> = (0..ring.nodes)
            .map(|k| {
                let d = span.map.inverse(ring.at(k, 1)) - w3[k];
                d / d.norm()
            })
            .collect();
        walls.push((w3, d3));
    }
    let mut prisms = Vec::new();
    for k in 0..walls.len() - 1 {
        let n = walls[k].0.len();
        for m in 0..n {
            let m1 = (m + 1) % n;
            prisms.push(PlannedPrism {
                base: [
                    walls[k].0[m],
                    walls[k].0[m1],
                    walls[k + 1].0[m1],
                    walls[k + 1].0[m],
                ],
                dirs: [
                    walls[k].1[m],
                    walls[k].1[m1],
                    walls[k + 1].1[m1],
                    walls[k + 1].1[m],
                ],
                uncoupled: [false; 4],
            });
        }
    }
    Ok(prisms)
}

/// Every hexahedron of the stack (`points` over `spans` spans in `numbering`) with the faces
/// OpenFOAM does not couple: the hub and shroud, the station faces (passage edges 3 at `i = 0` and
/// 1 at `i = I − 1`) and the blade face (ring edge 3 at `l = 0`).
pub fn stacked_cells(points: &[Point3], numbering: &Numbering, spans: usize) -> Vec<StackedCell> {
    let n2 = numbering.points;
    let layers = spans - 1;
    let i_max = numbering.layout.i_max;
    let mut cells = Vec::with_capacity(numbering.quads.len() * layers);
    for layer in 0..layers {
        for (c, q) in numbering.quads.iter().enumerate() {
            let (site, uncoupled) = match (numbering.passage_cell[c], numbering.ring_cell[c]) {
                (Some((i, j)), _) => (
                    CellSite::Passage { i, j },
                    [false, i + 1 == i_max, false, i == 0],
                ),
                (_, Some((k, l))) => (CellSite::Ring { k, l }, [false, false, false, l == 0]),
                _ => unreachable!("every quad is a ring or a passage cell"),
            };
            cells.push(StackedCell {
                layer,
                site,
                base: q.map(|v| points[layer * n2 + v]),
                top: q.map(|v| points[(layer + 1) * n2 + v]),
                skip_base: layer == 0,
                skip_top: layer + 1 == layers,
                uncoupled,
            });
        }
    }
    cells
}

/// A failed sliver test: the report (with its failed cells) and every stacked cell.
struct SliverFailure {
    report: SliverReport,
    cells: Vec<StackedCell>,
}

/// The spanwise spacing at which every failed cell of `failure` reaches `SLIVER_REMEDY_MARGIN ×`
/// the requirement with its spanwise extrusion scaled down; `None` when thinner layers do not help
/// one of them.
fn spanwise_estimate(plan: &StackPlan, failure: &SliverFailure) -> Option<f64> {
    let target = SLIVER_REMEDY_MARGIN * failure.report.required_determinant;
    let etas = &plan.span_fractions;
    failure
        .report
        .failed_cells
        .iter()
        .map(|c| {
            let cell = &failure.cells[*c];
            let d_eta = etas[cell.layer + 1] - etas[cell.layer];
            cell.passing_span_scale(target)
                .map(|s| s * d_eta * plan.blade_height_min_m)
        })
        .try_fold(plan.span_spacing_m, |cap, s| s.map(|s| cap.min(s)))
}

/// The refusal of `failure` with its spanwise estimate (not yet confirmed).
fn sliver_refusal(plan: &StackPlan, failure: SliverFailure) -> SliverRefusal {
    let estimate = spanwise_estimate(plan, &failure);
    SliverRefusal {
        report: failure.report,
        spans: plan.span_fractions.len(),
        span_spacing_m: plan.span_spacing_m,
        le_te_m: plan.law.le_te_m,
        passing_span_spacing_m: estimate,
        passing_spans: estimate.map(|spacing| {
            span_fractions(
                plan.blade_height_min_m,
                plan.first_layer_endwall_m,
                plan.law.growth,
                spacing,
            )
            .len()
        }),
        confirmation_ran: false,
        verified: false,
        rebuilds: 0,
        confirm_s: 0.0,
    }
}

/// Re-plan and rebuild `plan` with the refusal's spanwise estimate (at most
/// `SLIVER_REMEDY_ROUNDS` times, each round re-estimating on the rebuild's failed cells and
/// tightening) until a rebuild passes: the updated refusal and the passing re-plan with its mesh.
fn remedy(
    plan: &StackPlan,
    mut refusal: SliverRefusal,
) -> (SliverRefusal, Option<(StackPlan, StackMesh)>) {
    let start = Instant::now();
    refusal.confirmation_ran = true;
    let mut estimate = refusal.passing_span_spacing_m;
    let mut passed = None;
    for _ in 0..SLIVER_REMEDY_ROUNDS {
        let Some(spacing) = estimate else { break };
        let params = StackParams {
            span_spacing_m: Some(spacing),
            ..plan.params.clone()
        };
        let Ok(next) = self::plan(plan.frame.blade.spec.clone(), &params) else {
            break;
        };
        refusal.passing_span_spacing_m = Some(spacing);
        refusal.passing_spans = Some(next.span_fractions.len());
        refusal.rebuilds += 1;
        match build_unchecked(&next) {
            Ok((mesh, None)) => {
                refusal.verified = true;
                passed = Some((next, mesh));
                break;
            }
            Ok((_, Some(failure))) => {
                estimate = spanwise_estimate(&next, &failure).map(|s| s.min(0.97 * spacing));
            }
            Err(_) => break,
        }
    }
    refusal.confirm_s = start.elapsed().as_secs_f64();
    (refusal, passed)
}

/// Confirm a sliver refusal of `plan`: [`remedy`]'s rounds, with the rebuilt meshes discarded: the
/// result is the confirmed recommendation, never a re-spaced mesh.
pub fn confirm(plan: &StackPlan, refusal: SliverRefusal) -> SliverRefusal {
    let _stage = stage_span("confirm");
    remedy(plan, refusal).0
}

/// [`build`] with the `openfoam` span cap (D73): when the blade region's sliver test fails
/// and thinner layers help, the row is re-planned at the passing spanwise spacing a rebuild
/// confirms, and that plan comes back with its mesh and its [`SpanCap`] record. When no rebuild
/// passes within `SLIVER_REMEDY_ROUNDS`, or thinner layers do not help, the row is refused with
/// the confirmed refusal ([`StackError::Infeasible`]). Without `cap` (the spec's
/// `confirm_refusal` off) this is [`build`], refusing with the unconfirmed estimate.
pub fn build_capped(plan: StackPlan, cap: bool) -> Result<(StackPlan, StackMesh), StackError> {
    match build_unchecked(&plan)? {
        (mut mesh, None) => {
            endwall_patches(&mut mesh, &plan.params)?;
            Ok((plan, mesh))
        }
        (_, Some(failure)) if !cap => Err(StackError::Infeasible(Box::new(sliver_refusal(
            &plan, failure,
        )))),
        (_, Some(failure)) => {
            let _stage = stage_span("span_cap");
            let refusal = sliver_refusal(&plan, failure);
            if refusal.passing_span_spacing_m.is_none() {
                return Err(StackError::Infeasible(Box::new(refusal)));
            }
            let (law_spans, law_failed_cells) = (refusal.spans, refusal.report.failed);
            let (refusal, passed) = remedy(&plan, refusal);
            let Some((mut next, mut mesh)) = passed else {
                return Err(StackError::Infeasible(Box::new(refusal)));
            };
            endwall_patches(&mut mesh, &next.params)?;
            next.span_cap = Some(SpanCap {
                law_spans,
                law_span_spacing_m: plan.span_spacing_m,
                law_failed_cells,
                span_spacing_m: next.span_spacing_m,
                spans: next.span_fractions.len(),
                rebuilds: refusal.rebuilds,
                cap_s: refusal.confirm_s,
            });
            Ok((next, mesh))
        }
    }
}

/// The chord of the mid-span stream-surface section of `spec` under `params`' probes and stations
/// (the reference chord the row's law and fidelity tolerance follow, [`StackPlan::chord_ref_m`]).
pub fn reference_chord(spec: BladeRowSpec, params: &StackParams) -> Result<f64, StackError> {
    let blade = Arc::new(BladeRow::new(spec)?);
    let frame = RowFrame::new(
        blade,
        &params.probe_spans,
        &params.stations,
        &params.interior_stations_m,
    )
    .map_err(at_span(0.5))?;
    Ok(SpanSection::new(&frame, 0.5)
        .map_err(at_span(0.5))?
        .section
        .chord_m())
}

/// The probe solves under `layout`, timed into `timings` (stage `plan_3d_probes`).
fn timed_probe_solves(
    controls: &[SpanSection],
    layout: &RowLayout,
    law: &SpacingLaw,
    params: &OhParams,
    tolerance: f64,
    timings: &mut PlanTimings,
) -> Result<Vec<(f64, C2State, OhGrid)>, StackError> {
    let _stage = stage_span("plan_3d_probes");
    let start = Instant::now();
    let solves = probe_solves(controls, layout, law, params, tolerance)?;
    timings.controls_s += start.elapsed().as_secs_f64();
    timings.probe_solves += solves.len();
    Ok(solves)
}

/// The layout under `law` (stage `plan_3d_layout`; the planner times its own parts).
fn timed_layout(
    planner: &mut LayoutPlanner<'_>,
    law: &SpacingLaw,
) -> Result<RowLayout, StackError> {
    let _stage = stage_span("plan_3d_layout");
    planner.plan(law)
}

/// Plan a stacked row of `spec` (a sealed blade row about `+z` through the origin).
pub fn plan(spec: BladeRowSpec, params: &StackParams) -> Result<StackPlan, StackError> {
    let total = Instant::now();
    params.validate()?;
    let first_layers = params.first_layers();
    let mut timings = PlanTimings::default();
    let row_stage = stage_span("plan_3d_row");
    let start = Instant::now();
    let blade = Arc::new(BladeRow::new(spec)?);
    let fillet_ends = match &params.fillet {
        Some(fillet) => fillet_ends(fillet, &blade.spec.name, &blade.spec.clearance)?,
        None => Vec::new(),
    };
    let frame = RowFrame::new(
        blade.clone(),
        &params.probe_spans,
        &params.stations,
        &params.interior_stations_m,
    )
    .map_err(at_span(0.5))?;
    let reference = SpanSection::new(&frame, 0.5).map_err(at_span(0.5))?;
    let chord = reference.section.chord_m();
    let mut law = match &params.spacing {
        Some(spacing) => SpacingLaw::from_spec(chord, params.factor, spacing),
        None => SpacingLaw::relative(chord, params.factor),
    };
    law.le_te_m *= params.le_te_scale;
    let oh = OhParams {
        profile: params.profile,
        wall_d32: false,
        first_layer: FirstLayer::Law,
        ring_bridge: params.ring_bridge,
        outlet_break_columns: params.outlet_break_columns,
        fillet_radius_m: params.fillet.and_then(|fillet| fillet.max_radius_m()),
        ..OhParams::default()
    };
    timings.row_s = start.elapsed().as_secs_f64();
    let start = Instant::now();
    let n = params.control_spans;
    let controls = (0..n)
        .map(|i| {
            let eta = i as f64 / (n - 1) as f64;
            SpanSection::new(&frame, eta).map_err(at_span(eta))
        })
        .collect::<Result<Vec<_>, _>>()?;
    timings.sections_s = start.elapsed().as_secs_f64();
    drop(row_stage);
    let tolerance = params.fidelity.tolerance_m(chord, params.factor);
    let mut planner = LayoutPlanner::new(&controls, &params.probe_spans, oh, tolerance);
    let mut layout = timed_layout(&mut planner, &law)?;
    let growth = law.growth;
    let cap3 = CAP3_WALL.min(CAP3_INTERIOR * growth);
    let span_spacing = params.span_spacing_m.unwrap_or(law.core_m);
    let core = law.core_m;
    let height = blade.family.min_height(frame.z_in_m, frame.z_out_m);
    let mut solves = None;
    let mut rounds = Vec::new();
    let (h_blade, h_end) = match first_layers {
        FirstLayers::Bound {
            blade_margin,
            endwall_margin,
        } => {
            // Orthogonal start from the planned wall intervals (§6.1), then the shear-aware rounds.
            let largest = |layout: &RowLayout| layout.max_probe_wall_interval().max(core);
            law = law.with_first_layer(blade_margin * largest(&layout) / cap3);
            layout = timed_layout(&mut planner, &law)?;
            law = law.with_first_layer(blade_margin * largest(&layout) / cap3);
            layout = timed_layout(&mut planner, &law)?;
            let mut h_end = law.first_layer_m;
            for _ in 0..FIRST_LAYER_ROUNDS {
                let probe = timed_probe_solves(
                    &controls,
                    &layout,
                    &law,
                    &oh,
                    params.tolerance_warm,
                    &mut timings,
                )?;
                let stage = stage_span("plan_3d_first_layer");
                let start = Instant::now();
                let c2: Vec<(f64, C2State)> = probe.iter().map(|p| (p.0, p.1.clone())).collect();
                let endwall = first_layer_bound(
                    &endwall_prisms(&frame, &layout, &law, &oh, &c2)?,
                    growth,
                    endwall_margin,
                );
                h_end = endwall.first_layer_m;
                let etas = span_fractions(height, h_end, growth, span_spacing);
                let blade_bound = first_layer_bound(
                    &blade_prisms(&frame, &layout, &law, &oh, &etas)?,
                    growth,
                    blade_margin,
                );
                timings.first_layer_s += start.elapsed().as_secs_f64();
                timings.first_layer_rounds += 1;
                timings.end_section_solves += 4;
                drop(stage);
                rounds.push(FirstLayerRound {
                    blade_used_m: law.first_layer_m,
                    endwall,
                    blade: blade_bound,
                    spans: etas.len(),
                });
                if blade_bound.first_layer_m <= law.first_layer_m * (1.0 + 1e-9) {
                    solves = Some(probe);
                    break;
                }
                law = law.with_first_layer(blade_bound.first_layer_m);
                layout = timed_layout(&mut planner, &law)?;
            }
            (law.first_layer_m, h_end)
        }
        FirstLayers::Law => (law.first_layer_m, law.first_layer_m),
    };
    let solves = match solves {
        Some(solves) => solves,
        None => timed_probe_solves(
            &controls,
            &layout,
            &law,
            &oh,
            params.tolerance_warm,
            &mut timings,
        )?,
    };
    let c2_controls: Vec<(f64, C2State)> = solves
        .into_iter()
        .map(|(eta, state, _)| (eta, state))
        .collect();
    let planned_sections;
    let mut etas = {
        let _stage = stage_span("plan_3d_span_fidelity");
        let start = Instant::now();
        // The blade's QT-6 chordal threshold less the tangential sag its curvature marks allow.
        let budget = (1e-3 * chord).max(0.1 * h_blade) - 0.5 * tolerance;
        let fidelity = span_fidelity(
            &frame,
            &layout,
            &law,
            &oh,
            [height, h_end, growth, span_spacing],
            span_fractions(height, h_end, growth, span_spacing),
            budget,
        )?;
        timings.span_fidelity_s = start.elapsed().as_secs_f64();
        timings.span_fidelity_marks = fidelity.marks;
        timings.span_fidelity_evaluations = fidelity.evaluations;
        planned_sections = PlannedSections::new(&frame, fidelity.sections);
        fidelity.etas
    };
    if first_layers == FirstLayers::Law && params.profile == QualityProfile::Openfoam {
        // The 3-D D32 check of a law first layer: the planned prisms' minimum heights at margin 1.
        let _stage = stage_span("plan_3d_first_layer");
        let start = Instant::now();
        let endwall = first_layer_bound(
            &endwall_prisms(&frame, &layout, &law, &oh, &c2_controls)?,
            growth,
            1.0,
        );
        let blade_bound = first_layer_bound(
            &blade_prisms(&frame, &layout, &law, &oh, &etas)?,
            growth,
            1.0,
        );
        timings.first_layer_s += start.elapsed().as_secs_f64();
        timings.first_layer_rounds += 1;
        timings.end_section_solves += 4;
        rounds.push(FirstLayerRound {
            blade_used_m: law.first_layer_m,
            endwall,
            blade: blade_bound,
            spans: etas.len(),
        });
        let short = |bound: &FirstLayerBound, used: f64| {
            bound.impossible > 0 || used < bound.min_first_layer_m
        };
        if short(&blade_bound, h_blade) || short(&endwall, h_end) {
            return Err(StackError::FirstLayer(Box::new(FirstLayerRefusal {
                first_layer_m: h_blade,
                blade: blade_bound,
                endwall,
            })));
        }
    }
    let gap = match (params.clearance, gap::GapEnd::of(&blade.spec.clearance)) {
        (
            ClearanceTreatment::Gap {
                near_edge_first_factor,
                near_edge_end_arc_m,
            },
            Some((end, gap_m)),
        ) => {
            let _stage = stage_span("plan_gap");
            let inputs = gap::GapInputs {
                frame: &frame,
                layout: &layout,
                law: &law,
                oh: &oh,
                c2_controls: &c2_controls,
                tolerance_master: params.tolerance_master,
                profile: params.profile,
                bound_margin: match first_layers {
                    FirstLayers::Bound { endwall_margin, .. } => Some(endwall_margin),
                    FirstLayers::Law => None,
                },
                endwall_first_layer_m: h_end,
                blade_height_m: height,
                span_cap_m: span_spacing,
                ends: params.ends,
                near_edge_first_factor,
                near_edge_end_arc_m,
            };
            let planned = gap::plan(&inputs, end, gap_m, &mut etas)?;
            timings.gap = Some(planned.timings);
            Some(planned)
        }
        _ => None,
    };
    let fillet = {
        let _stage = (!fillet_ends.is_empty()).then(|| stage_span("plan_fillet"));
        let mut clearances = Vec::with_capacity(fillet_ends.len());
        for (end, radius) in fillet_ends {
            let clearance =
                fillet_clearance(&frame, &layout, &law, &oh, &etas, height, end, radius)?;
            if !clearance.holds() {
                return Err(StackError::Fillet(Box::new(FilletRefusal {
                    row: blade.spec.name.clone(),
                    clearance,
                })));
            }
            clearances.push(clearance);
        }
        clearances
    };
    timings.layout = planner.timings;
    let counts = match &gap {
        None => StackCounts::new(layout.counts, etas.len()),
        Some(planned) => StackCounts::with_gap(
            layout.counts,
            etas.len(),
            planned.layers(),
            planned.butterfly.quads.len(),
            planned.butterfly.local.len(),
        ),
    };
    timings.total_s = total.elapsed().as_secs_f64();
    Ok(StackPlan {
        frame,
        params: params.clone(),
        first_layers,
        oh_params: oh,
        law,
        chord_ref_m: chord,
        layout,
        c2_controls,
        first_layer_blade_m: h_blade,
        first_layer_endwall_m: h_end,
        first_layer_rounds: rounds,
        blade_height_min_m: height,
        span_spacing_m: span_spacing,
        span_fractions: etas,
        gap,
        fillet,
        counts,
        timings,
        planned_sections,
        span_cap: None,
    })
}

/// One span of a built stack: its section's map and solved grid, and the solve's telemetry.
#[derive(Debug, Clone)]
pub struct StackSpan {
    pub eta: f64,
    pub map: PlaneMap,
    pub grid: OhGrid,
    pub steps: usize,
    pub factorizations: usize,
    pub refinements: usize,
    pub converged: bool,
    /// Whether the span was re-solved from a converged neighbour after its first solve stalled.
    pub resolved: bool,
}

/// Wall time of the build stages (seconds) and the work each did.
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct BuildTimings {
    /// The span sections (stream-surface cuts).
    pub section_s: f64,
    /// Wall, ring and passage planning of every span under the layout.
    pub plan_span_s: f64,
    pub tfi_s: f64,
    /// The 2-D solves (`smooth_2d`).
    pub smooth_2d_s: f64,
    /// Mapping back to 3-D, periodics, hexahedra and patches.
    pub stack_s: f64,
    /// The gap's levels, footprint nodes, cells and patches (`assemble_gap`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub assemble_gap_s: Option<f64>,
    /// The per-layer sliver test (`openfoam`).
    pub sliver_s: f64,
    pub total_s: f64,
    pub spans: usize,
    /// Passage cells over every span (the TFI work).
    pub passage_cells: usize,
    /// Picard steps over every span and the passage node-steps they took.
    pub steps: usize,
    pub node_steps: usize,
}

/// The stacked mesh: points `[k * points_2d + p]` (with a gap: every level hub to casing, then the
/// footprint nodes, [`gap::GapStack`]), VTK hexahedra, the patches, the spans and the build
/// telemetry.
#[derive(Debug, Clone)]
pub struct StackMesh {
    pub points: Vec<Point3>,
    pub cells: Vec<[usize; 8]>,
    pub patches: Vec<StackPatch>,
    pub numbering: Numbering,
    pub counts: StackCounts,
    pub spans: Vec<StackSpan>,
    /// The per-layer sliver test of the blade region it passed (`openfoam`).
    pub sliver: Option<SliverReport>,
    /// The gap as built, when the plan has one.
    pub gap: Option<GapMesh>,
    /// The hub-leak strip carved from the stationary hub, when the spec states one.
    pub hub_leak: Option<gap::LeakRecord>,
    pub timings: BuildTimings,
}

/// A built gap: its node levels and the gap cells' per-layer sliver test (`openfoam`). The test
/// is recorded, not refused on: the gap layers' heights are the gap law's, so the blade region's
/// spanwise remedy does not apply, and the exact audit and the native oracle judge the cells.
#[derive(Debug, Clone)]
pub struct GapMesh {
    pub levels: usize,
    pub sliver: Option<SliverReport>,
}

impl StackMesh {
    /// Largest `|R·x(periodic1) − x(periodic2)|` over every level (0 by construction).
    pub fn periodic_mismatch_m(&self) -> f64 {
        let n2 = self.numbering.points;
        let angle = mesh::pitch_angle(self.blade_count());
        let levels = self.gap.as_ref().map_or(self.spans.len(), |gap| gap.levels);
        let mut worst: f64 = 0.0;
        for k in 0..levels {
            for [a, b] in &self.numbering.periodic_pairs {
                let rotated = mesh::rotate_about_z(self.points[k * n2 + a], angle);
                worst = worst.max((rotated - self.points[k * n2 + b]).norm());
            }
        }
        worst
    }

    fn blade_count(&self) -> u32 {
        match self
            .patches
            .iter()
            .find(|p| p.name == "periodic1")
            .map(|p| &p.kind)
        {
            Some(mesh::PatchKind::Cyclic { angle_rad, .. }) => {
                (2.0 * std::f64::consts::PI / angle_rad).round() as u32
            }
            _ => 1,
        }
    }

    /// Signed volume of every hexahedron.
    pub fn volumes(&self) -> Vec<f64> {
        self.cells
            .iter()
            .map(|cell| hex_volume(&self.points, cell))
            .collect()
    }
}

/// The plan, TFI and warm-started solve of one span; the warm start is the neighbour's final
/// passage moved by this span's TFI minus the neighbour's (exact on every fixed node).
fn build_span(
    span: SpanSection,
    plan: &StackPlan,
    params: &OhParams,
    neighbour: Option<&OhGrid>,
    cache: &mut Option<PicardCache>,
    timings: &mut BuildTimings,
) -> Result<StackSpan, StackError> {
    let eta = span.eta;
    let fixed = plan.layout.fixed_at(eta);
    let stage = stage_span("plan_span");
    let start = Instant::now();
    let wall = plan_wall_with(&span.section, &plan.law, params, &fixed).map_err(at_span(eta))?;
    let ring = plan_ring_with(&span.section, &wall, params, &fixed).map_err(at_span(eta))?;
    let counts =
        plan_counts_with(&span.section, &wall, &ring, params, &fixed).map_err(at_span(eta))?;
    timings.plan_span_s += start.elapsed().as_secs_f64();
    drop(stage);
    let stage = stage_span("passage");
    let start = Instant::now();
    let initial = initial_grid(&span.section, &wall, &ring, &counts);
    timings.tfi_s += start.elapsed().as_secs_f64();
    timings.passage_cells += counts.prediction.passage_cells;
    drop(stage);
    let warm_points: Option<Vec<Point>> = neighbour.map(|grid| {
        initial
            .passage
            .points
            .iter()
            .zip(grid.passage_final.iter().zip(&grid.passage_initial.points))
            .map(|(t, (x, t_nb))| [x[0] + t[0] - t_nb[0], x[1] + t[1] - t_nb[1]])
            .collect()
    });
    let state = c2_at(&plan.c2_controls, eta);
    let _stage = stage_span("smooth_2d");
    let start = Instant::now();
    let (grid, _) = solve_grid_warm(
        &span.section,
        params,
        OhPlan { wall, ring, counts },
        initial,
        Warm {
            points: warm_points.as_deref(),
            c2: Some(&state),
            cache: Some(cache),
        },
    )
    .map_err(at_span(eta))?;
    timings.smooth_2d_s += start.elapsed().as_secs_f64();
    unfolded(&grid, FoldedSolve::Span, eta)?;
    let lay = grid.passage_initial.plan.layout;
    let passage_nodes = (lay.i_max + 1) * lay.j_max - (lay.n_s - 1) * (lay.n_e - 1);
    timings.steps += grid.solve.iterations;
    timings.node_steps += grid.solve.iterations * passage_nodes;
    timings.spans += 1;
    Ok(StackSpan {
        eta,
        map: span.map,
        steps: grid.solve.iterations,
        factorizations: grid.solve.factorizations,
        refinements: grid.solve.refinement_sweeps,
        converged: grid.solve.termination == Termination::Converged,
        resolved: false,
        grid,
    })
}

/// Build the stack of `plan`: the master span (nearest ½) first, then outward up and down, each
/// span warm-started from its neighbour with the interpolated C2 terms frozen; then stack, with the
/// gap assembled onto the spans when the plan has one. A span whose solve does not untangle refuses
/// the stack ([`StackError::Folded`]); under `openfoam` a failed per-layer sliver test of the
/// blade region refuses it ([`StackError::Infeasible`]) with the spanwise spacing a rebuild
/// confirmed. Last, the endwall split and the hub-leak strip of the spec
/// ([`StackError::HubLeak`] when no band carries the leak's area).
pub fn build(plan: &StackPlan) -> Result<StackMesh, StackError> {
    match build_unchecked(plan)? {
        (mut mesh, None) => {
            endwall_patches(&mut mesh, &plan.params)?;
            Ok(mesh)
        }
        (_, Some(failure)) => Err(StackError::Infeasible(Box::new(sliver_refusal(
            plan, failure,
        )))),
    }
}

/// The endwall split and the hub-leak strip the spec states (order 050 §4): faces of the casing
/// (hub) whose centroid lies in a rotating range keep `shroud` (`hub`), the rest become
/// `shroud_static` (`hub_static`); the leak strip is carved from the stationary hub as `hub_leak`
/// (type `patch`) in front of them. Paired hub faces use shared-edge coverage if their centroids
/// disagree. Empty pieces are dropped.
fn endwall_patches(mesh: &mut StackMesh, params: &StackParams) -> Result<(), StackError> {
    let position = |patches: &[StackPatch], name: &str| {
        patches
            .iter()
            .position(|p| p.name == name)
            .ok_or_else(|| StackError::Invariant(format!("no {name} patch")))
    };
    let wall = |name: &str, faces: Vec<[usize; 4]>| StackPatch {
        name: name.to_string(),
        kind: mesh::PatchKind::Wall,
        faces,
    };
    if let Some(ranges) = &params.shroud_rotating_m {
        let at = position(&mesh.patches, "shroud")?;
        let shroud = mesh.patches.remove(at);
        let (inside, outside) = gap::split_endwall(&mesh.points, &shroud.faces, ranges);
        let pieces = [("shroud", inside), ("shroud_static", outside)];
        for (offset, (name, faces)) in pieces.into_iter().filter(|p| !p.1.is_empty()).enumerate() {
            mesh.patches.insert(at + offset, wall(name, faces));
        }
    }
    if params.hub_rotating_m.is_none() && params.hub_leak.is_none() {
        return Ok(());
    }
    let at = position(&mesh.patches, "hub")?;
    let hub = mesh.patches.remove(at);
    let ranges = params.hub_rotating_m.as_deref().unwrap_or(&[]);
    let (moving, mut still) = gap::split_periodic_hub(
        &mesh.points,
        &hub.faces,
        &mesh.numbering.periodic_pairs,
        ranges,
    )?;
    let mut pieces = Vec::new();
    if let Some(leak) = params.hub_leak {
        let walls: Vec<[usize; 4]> = mesh
            .patches
            .iter()
            .filter(|p| p.kind == mesh::PatchKind::Wall)
            .flat_map(|p| p.faces.iter().copied())
            .collect();
        let (band, rest, record) = gap::leak_strip(
            &mesh.points,
            &still,
            &moving,
            &walls,
            leak.z_end_m,
            leak.gap_m,
        )
        .map_err(|refusal| StackError::HubLeak(Box::new(refusal)))?;
        still = rest;
        mesh.hub_leak = Some(record);
        pieces.push(StackPatch {
            name: "hub_leak".to_string(),
            kind: mesh::PatchKind::Patch,
            faces: band,
        });
    }
    pieces.extend(
        [("hub", moving), ("hub_static", still)]
            .into_iter()
            .filter(|p| !p.1.is_empty())
            .map(|(name, faces)| wall(name, faces)),
    );
    for (offset, piece) in pieces.into_iter().enumerate() {
        mesh.patches.insert(at + offset, piece);
    }
    Ok(())
}

/// [`build`] returning a failed sliver test instead of refusing.
fn build_unchecked(plan: &StackPlan) -> Result<(StackMesh, Option<SliverFailure>), StackError> {
    let total = Instant::now();
    let mut timings = BuildTimings::default();
    let etas = &plan.span_fractions;
    let n = etas.len();
    let master = (0..n)
        .min_by(|a, b| (etas[*a] - 0.5).abs().total_cmp(&(etas[*b] - 0.5).abs()))
        .ok_or_else(|| StackError::Invariant("no spans".into()))?;
    let mut cache: Option<PicardCache> = None;
    let mut spans: Vec<Option<StackSpan>> = (0..n).map(|_| None).collect();
    let section = |eta: f64, timings: &mut BuildTimings| {
        let _stage = stage_span("section");
        let start = Instant::now();
        let span = match plan.planned_sections.get(&plan.frame, eta) {
            Some(span) => Ok(span),
            None => SpanSection::new(&plan.frame, eta).map_err(at_span(eta)),
        };
        timings.section_s += start.elapsed().as_secs_f64();
        span
    };
    let master_params = OhParams {
        tolerance: plan.params.tolerance_master,
        c2_steps: 0,
        ..plan.oh_params
    };
    let warm_params = OhParams {
        tolerance: plan.params.tolerance_warm,
        c2_steps: 0,
        ..plan.oh_params
    };
    let span = section(etas[master], &mut timings)?;
    spans[master] = Some(build_span(
        span,
        plan,
        &master_params,
        None,
        &mut cache,
        &mut timings,
    )?);
    let order = (master + 1..n)
        .map(|k| (k, k - 1))
        .chain((0..master).rev().map(|k| (k, k + 1)));
    for (k, neighbour) in order {
        if !plan.params.reuse_lu {
            cache = None;
        }
        let span = section(etas[k], &mut timings)?;
        let built = build_span(
            span,
            plan,
            &warm_params,
            spans[neighbour].as_ref().map(|s| &s.grid),
            &mut cache,
            &mut timings,
        )?;
        spans[k] = Some(built);
    }
    // A span whose guarded solve stopped short (positivity-limited or out of steps) would stay
    // near its start while its neighbours converge, a kink across the span; it is re-solved,
    // nearest the master first, warm-started from a converged neighbour.
    let mut stalled: Vec<usize> = (0..n)
        .filter(|&k| spans[k].as_ref().is_some_and(|s| !s.converged))
        .collect();
    stalled.sort_by_key(|&k| (k.abs_diff(master), k));
    for k in stalled {
        let converged = |j: usize| spans[j].as_ref().is_some_and(|s| s.converged);
        let neighbour = [k + 1, k.wrapping_sub(1)]
            .into_iter()
            .filter(|&j| j < n && converged(j))
            .min_by_key(|&j| (j.abs_diff(master), j));
        let Some(neighbour) = neighbour else {
            continue;
        };
        let params = if k == master {
            &master_params
        } else {
            &warm_params
        };
        let span = section(etas[k], &mut timings)?;
        let mut resolved = build_span(
            span,
            plan,
            params,
            spans[neighbour].as_ref().map(|s| &s.grid),
            &mut cache,
            &mut timings,
        )?;
        if resolved.converged {
            let first = spans[k].as_ref().expect("built span");
            resolved.steps += first.steps;
            resolved.factorizations += first.factorizations;
            resolved.refinements += first.refinements;
            resolved.resolved = true;
            spans[k] = Some(resolved);
        }
    }
    let spans: Vec<StackSpan> = spans
        .into_iter()
        .map(|s| s.expect("every span built"))
        .collect();
    let stack_stage = stage_span("stack");
    let start = Instant::now();
    let first = &spans[0].grid;
    let layout = first.passage_initial.plan.layout;
    let (wall_nodes, layers) = (first.ring.nodes, first.ring.layers);
    for span in &spans {
        let grid = &span.grid;
        if grid.passage_initial.plan.layout != layout
            || grid.ring.nodes != wall_nodes
            || grid.ring.layers != layers
        {
            return Err(StackError::Invariant(format!(
                "span {} does not share the row's layout",
                span.eta
            )));
        }
    }
    let numbering = Numbering::new(layout, wall_nodes, layers);
    let blade_count = plan.frame.n_blades();
    let pairs: Vec<(&OhGrid, &PlaneMap)> = spans.iter().map(|s| (&s.grid, &s.map)).collect();
    let points = mesh::stack_points(&numbering, &pairs, blade_count);
    let openfoam = plan.params.profile == QualityProfile::Openfoam;
    let (points, cells, patches, coupled) = match &plan.gap {
        None => {
            let (cells, patches) = mesh::hexahedra(&points, &numbering, n, blade_count);
            timings.stack_s = start.elapsed().as_secs_f64();
            drop(stack_stage);
            (points, cells, patches, None)
        }
        Some(planned) => {
            timings.stack_s = start.elapsed().as_secs_f64();
            drop(stack_stage);
            let _stage = stage_span("assemble_gap");
            let start = Instant::now();
            let end_span = match planned.end {
                gap::GapEnd::Tip => &spans[n - 1],
                gap::GapEnd::Hub => &spans[0],
            };
            if gap::BladeEnd::of_grid(&end_span.grid) != planned.blade_end {
                return Err(StackError::Invariant(format!(
                    "the built span at η {} is not the blade end the butterfly was planned on",
                    end_span.eta
                )));
            }
            let gap::GapStack {
                levels,
                points,
                cells,
                patches,
                blade_cells,
                gap_cells,
            } = gap::assemble(
                &plan.frame,
                &numbering,
                points,
                planned,
                &end_span.map,
                openfoam,
            );
            timings.assemble_gap_s = Some(start.elapsed().as_secs_f64());
            (
                points,
                cells,
                patches,
                Some((levels, blade_cells, gap_cells)),
            )
        }
    };
    if cells.len() != plan.counts.cells || points.len() != plan.counts.points {
        return Err(StackError::Invariant(format!(
            "built {} cells and {} points against the predicted {} and {}",
            cells.len(),
            points.len(),
            plan.counts.cells,
            plan.counts.points
        )));
    }
    let levels = coupled.as_ref().map(|c| c.0);
    let mut failure = None;
    let mut gap_sliver = None;
    let sliver = if openfoam {
        let _stage = stage_span("sliver");
        let start = Instant::now();
        let required = DETERMINANT_THRESHOLD * plan.params.sliver_margin;
        let stacked = match coupled {
            None => stacked_cells(&points, &numbering, n),
            Some((_, blade_cells, gap_cells)) => {
                gap_sliver = Some(sliver_test(&gap_cells, required));
                blade_cells
            }
        };
        let report = sliver_test(&stacked, required);
        timings.sliver_s = start.elapsed().as_secs_f64();
        if report.failed > 0 {
            failure = Some(SliverFailure {
                report: report.clone(),
                cells: stacked,
            });
        }
        Some(report)
    } else {
        None
    };
    timings.total_s = total.elapsed().as_secs_f64();
    let mesh = StackMesh {
        points,
        cells,
        patches,
        numbering,
        counts: plan.counts,
        spans,
        sliver,
        gap: levels.map(|levels| GapMesh {
            levels,
            sliver: gap_sliver,
        }),
        hub_leak: None,
        timings,
    };
    Ok((mesh, failure))
}
