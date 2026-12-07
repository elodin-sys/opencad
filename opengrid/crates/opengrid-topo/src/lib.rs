//! Abstract structured multiblock topology and the section mesh specification.

use std::fmt;
use std::str::FromStr;

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use thiserror::Error;

mod machine;

pub use machine::{
    CaseRef, MACHINE_SPEC_SCHEMA_VERSION, MachineInterface, MachineRow, MachineSpec, valid_word,
};

#[derive(Debug, Error, PartialEq)]
pub enum TopologyError {
    #[error("block dimensions must each have at least two points")]
    InvalidDimensions,
    #[error("interface references block {0}, but only {1} blocks exist")]
    InvalidBlock(usize, usize),
    #[error("an interface cannot connect a block face to itself")]
    SelfInterface,
    #[error("invalid mesh specification: {0}")]
    InvalidSpec(String),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct BlockDims {
    pub ni: usize,
    pub nj: usize,
    pub nk: usize,
}

impl BlockDims {
    pub fn new(ni: usize, nj: usize, nk: usize) -> Result<Self, TopologyError> {
        if ni < 2 || nj < 2 || nk < 2 {
            Err(TopologyError::InvalidDimensions)
        } else {
            Ok(Self { ni, nj, nk })
        }
    }

    pub fn point_count(self) -> usize {
        self.ni * self.nj * self.nk
    }

    pub fn cell_count(self) -> usize {
        (self.ni - 1) * (self.nj - 1) * (self.nk - 1)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum BlockFace {
    IMin,
    IMax,
    JMin,
    JMax,
    KMin,
    KMax,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct FaceRef {
    pub block: usize,
    pub face: BlockFace,
}

/// Index transform from face A's two local axes to face B's.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct FaceOrientation {
    pub swap: bool,
    pub reverse_first: bool,
    pub reverse_second: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct Interface {
    pub a: FaceRef,
    pub b: FaceRef,
    pub orientation: FaceOrientation,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct BlockSpec {
    pub name: String,
    pub dims: BlockDims,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct Topology {
    pub blocks: Vec<BlockSpec>,
    pub interfaces: Vec<Interface>,
}

impl Topology {
    pub fn validate(&self) -> Result<(), TopologyError> {
        for interface in &self.interfaces {
            for reference in [interface.a, interface.b] {
                if reference.block >= self.blocks.len() {
                    return Err(TopologyError::InvalidBlock(
                        reference.block,
                        self.blocks.len(),
                    ));
                }
            }
            if interface.a == interface.b {
                return Err(TopologyError::SelfInterface);
            }
        }
        Ok(())
    }

    pub fn cell_count(&self) -> usize {
        self.blocks
            .iter()
            .map(|block| block.dims.cell_count())
            .sum()
    }
}

/// The section template (D28: one v1 template).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub enum TemplateKind {
    /// Conventional O-H: an O-ring of wall layers inside one periodic passage array.
    #[serde(rename = "OH")]
    Oh,
}

/// Periodicity of the section, unwrapped into the (axial, r θ) plane.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum PeriodicSpec {
    /// Translation by `pitch_m` in the pitchwise direction.
    Translational { pitch_m: f64 },
    /// Rotation by `angle_rad` about the machine axis at `radius_m`: a translation by
    /// `radius_m * angle_rad` in the unwrapped section plane.
    Rotational { radius_m: f64, angle_rad: f64 },
    /// The blade row's own pitch at the selected section, `2π r_ref / blade_count` with `r_ref`
    /// the section's mean radius.
    BladeRow,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MeshBudget {
    pub max_cells: usize,
    pub wall_s: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct QualityTargets {
    pub max_non_orthogonality_deg: f64,
    pub max_skewness: f64,
    pub min_determinant: f64,
    pub min_weight: f64,
    pub min_scaled_corner_jacobian: f64,
    pub max_periodic_mismatch_m: f64,
}

/// Consuming solver whose hard gates judge a mesh (ARCHITECTURE.md §5.3, D31). The
/// gate and threshold constant sets live in `opengrid-quality`.
#[derive(
    Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize, JsonSchema,
)]
#[serde(rename_all = "snake_case")]
pub enum QualityProfile {
    /// OpenFOAM v2412: every solver threshold and literal `Mesh OK`.
    #[default]
    Openfoam,
    /// SU2 8.5: positive, convex (2-D) or undistorted (3-D) elements; the
    /// OpenFOAM metrics are reported, not gated.
    Su2,
}

impl QualityProfile {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Openfoam => "openfoam",
            Self::Su2 => "su2",
        }
    }
}

impl fmt::Display for QualityProfile {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(self.as_str())
    }
}

impl FromStr for QualityProfile {
    type Err = TopologyError;

    fn from_str(value: &str) -> Result<Self, Self::Err> {
        match value {
            "openfoam" => Ok(Self::Openfoam),
            "su2" => Ok(Self::Su2),
            other => Err(TopologyError::InvalidSpec(format!(
                "unknown quality profile {other:?}; expected openfoam or su2"
            ))),
        }
    }
}

/// How the wall ring's first-layer height is set.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum FirstLayerRule {
    /// The first layer is `spacing.first_layer_m`.
    Spacing,
    /// `margin ×` the smallest first layer the `openfoam` determinant bound (D32) admits for the
    /// tangential wall spacing planned with `spacing.first_layer_m` (S-foam: 1.25).
    D32Margin { margin: f64 },
}

/// The absolute spacing law (D30) in metres at refinement factor 1; a factor `f` divides every
/// spacing and takes the growth to `growth^(1/f)`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SpacingSpec {
    pub first_layer_m: f64,
    pub first_layer_rule: FirstLayerRule,
    /// Wall-normal and tangential growth ratio.
    pub growth: f64,
    /// Tangential wall spacing at the LE, the TE and sharp corners.
    pub le_te_m: f64,
    pub max_tangential_m: f64,
    /// Passage core spacing.
    pub core_m: f64,
    /// Streamwise spacing at the inlet and outlet stations.
    pub inlet_outlet_m: f64,
}

/// Inlet and outlet stations of the passage.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum StationSpec {
    /// Stations as given. A machine's interface stations may also fix the angle `θ` (rad, about
    /// +z) at which the periodic line meets the station at every span, so the rows' sector arcs
    /// coincide there (the machine picks the representative of its datum modulo the row's pitch).
    Explicit {
        inlet_m: f64,
        outlet_m: f64,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        inlet_theta_rad: Option<f64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        outlet_theta_rad: Option<f64>,
    },
    /// The source's declared stations, each moved to at least `min_axial_chords` axial chords from
    /// the blade's axial extremes (the development-set rule uses 0.5).
    Source { min_axial_chords: f64 },
}

/// Which section of the source is meshed, and the one-cell extrusion of its OpenFOAM view.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SectionSpec {
    /// Stored span fraction of a blade row; analytic cases leave it unset.
    pub span_fraction: Option<f64>,
    /// Extrusion thickness (metres); unset takes the analytic case's own.
    pub extrusion_thickness_m: Option<f64>,
    /// Maximum displacement between a straight blade face and the canonical planar polyline at
    /// corresponding arclength. Only independent, piecewise-linear planar sections support it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub wall_deviation: Option<WallDeviation>,
}

/// An absolute allowance in metres, or a multiple of the resolved first-layer height.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum WallDeviation {
    Absolute { metres: f64 },
    FirstLayer { fraction: f64 },
}

impl WallDeviation {
    pub fn metres(self, first_layer_m: f64) -> f64 {
        match self {
            Self::Absolute { metres } => metres,
            Self::FirstLayer { fraction } => fraction * first_layer_m,
        }
    }
}

/// How a stacked row treats the blade row's declared tip or hub clearance.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum ClearanceTreatment {
    /// The blade span between root and tip only: a declared gap lies outside the domain, whose
    /// endwall there is the blade's own tip (or root) surface.
    Excluded,
    /// The declared gap meshed (D52): the passage array and the O-ring continue through the
    /// gap, the blade footprint is a hexahedral butterfly, and the gap layers follow the D30 law
    /// (their count follows the spacing). A row whose case declares no clearance is the plain
    /// stacked row.
    Gap {
        /// Under `su2`: the near-edge inner ring's first layer as a multiple of the outer ring's
        /// at the same wall node; unset: `NEAR_EDGE_FIRST` (3). Ignored under `openfoam`.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        near_edge_first_factor: Option<f64>,
        /// Under `su2`: the smallest wall arclength (m, not scaled by the refinement factor) of
        /// a footprint end without a wall corner; unset: `MIN_END_WIDTH` (4) × the LE/TE spacing
        /// at factor 1. Ignored under `openfoam`.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        near_edge_end_arc_m: Option<f64>,
    },
}

impl ClearanceTreatment {
    /// The meshed gap with the default near-edge ring.
    pub const GAP: Self = Self::Gap {
        near_edge_first_factor: None,
        near_edge_end_arc_m: None,
    };
}

/// The hub-leak strip (ARCHITECTURE.md §7.4): the narrowest band of the
/// stationary hub ending at `z_end_m` (where the rotating hub begins) whose free nodes, those on
/// no wall face, carry at least the leak gap's area over the band. It becomes patch `hub_leak`
/// (type `patch`); the band starts one gap wide and widens upstream by a quarter gap, and the row
/// is refused when it reaches the inlet.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct HubLeak {
    /// Axial end of the band (m).
    pub z_end_m: f64,
    /// The leak gap between the stationary and the rotating hub (m).
    pub gap_m: f64,
}

/// Fillets declared at the blade–endwall junctions of a stacked row (FR-13, D106): the
/// radius at the hub and at the casing (a shrouded or hub-cantilevered row), each optional. The
/// planner honours them by making the O-ring at least `r_f + 2 h₁` thick at every span within
/// `r_f` of that endwall (`h₁` the blade's first layer), so the fillet surface lies inside the
/// ring's wall layers, and refuses the row when R3's cap does not admit that thickness. The fillet
/// surface itself is not meshed: the wall stays the blade section.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct FilletSpec {
    /// Fillet radius at the hub junction (m).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hub_radius_m: Option<f64>,
    /// Fillet radius at the casing junction (m); a row whose blade has a tip gap has none.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub shroud_radius_m: Option<f64>,
}

impl FilletSpec {
    /// The larger declared radius (the clearance every span's ring is planned for).
    pub fn max_radius_m(&self) -> Option<f64> {
        match (self.hub_radius_m, self.shroud_radius_m) {
            (Some(hub), Some(shroud)) => Some(hub.max(shroud)),
            (hub, shroud) => hub.or(shroud),
        }
    }
}

/// The endwall (hub and shroud) first layer of a stacked row.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum EndwallFirstLayer {
    /// The blade's first layer (S-su2-3d).
    Blade,
    /// `margin ×` the smallest height at which every planned endwall cell, extruded along its
    /// spanwise line, reaches the `openfoam` determinant (the 3-D D32; S-foam-3d: 1.25).
    D32Margin { margin: f64 },
}

/// The 3-D blade-row form of the spec: span-consistent `OH` sections on the stream surfaces
/// between the blade's root and tip, solved warm from their neighbours and stacked into hexahedra
/// (D46). The blade wall takes `spacing` and its `first_layer_rule` (`d32_margin`: the 3-D bound
/// of the planned blade faces); the passage takes the rest of `spacing`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct RowSpec {
    pub endwall_first_layer: EndwallFirstLayer,
    /// Largest spanwise spacing at factor 1 (m), divided by the factor like every spacing; unset
    /// takes the passage core spacing.
    pub max_span_spacing_m: Option<f64>,
    pub clearance: ClearanceTreatment,
    /// Ordered axial planes strictly inside the inlet and outlet where every stacked section
    /// must carry one exact streamwise grid column. They are internal sampling surfaces, not
    /// boundary patches.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub interior_stations_m: Vec<f64>,
    /// On a failed 3-D D32 sliver test where thinner layers help, re-plan and rebuild with the
    /// estimated spanwise spacing until one passes: the passing rebuild is the mesh, its span cap
    /// recorded (D73), and a refusal names the confirmed estimate; off, the row is
    /// refused with the unconfirmed estimate and nothing is rebuilt.
    pub confirm_refusal: bool,
    /// Axial ranges `[z0, z1]` (m) of the rotating hub: hub faces whose centroid lies in one keep
    /// the patch `hub`, the rest become `hub_static`. Unset, the hub is one patch.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hub_rotating_m: Option<Vec<[f64; 2]>>,
    /// The same split of the casing: `shroud` inside the ranges, `shroud_static` outside.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub shroud_rotating_m: Option<Vec<[f64; 2]>>,
    /// The hub-leak strip carved from the stationary hub (`hub_static`, or the whole hub when it
    /// is not split).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hub_leak: Option<HubLeak>,
    /// Put a grid column on each endwall slope break in the outlet block that the law's cap would
    /// sag past the fidelity screen over, instead of the break's marks (D77): on the endwall every
    /// row has a node on the break, the column returns to the law's nodes within 10 % span of it,
    /// and the endwall polylines are unchanged.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub outlet_break_columns: bool,
    /// Fillets at the blade–endwall junctions the ring must clear; unset, the row has none.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fillet: Option<FilletSpec>,
}

/// Mesh specification, schema version 2 (D30, D31): a 2-D section, or with `row` the 3-D blade-row
/// form. The `OH` algorithm constants are code defaults, not fields.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MeshSpec {
    pub schema_version: u32,
    pub topology: TemplateKind,
    pub profile: QualityProfile,
    pub spacing: SpacingSpec,
    pub stations: StationSpec,
    pub refinement_factor: f64,
    pub periodic: PeriodicSpec,
    pub section: SectionSpec,
    pub targets: QualityTargets,
    pub budget: MeshBudget,
    /// The 3-D blade-row form; absent for a section.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub row: Option<RowSpec>,
}

/// The schema version of [`MeshSpec`].
pub const MESH_SPEC_SCHEMA_VERSION: u32 = 2;

fn positive(value: f64) -> bool {
    value.is_finite() && value > 0.0
}

impl MeshSpec {
    pub fn validate(&self) -> Result<(), TopologyError> {
        let invalid = |message: &str| Err(TopologyError::InvalidSpec(message.to_string()));
        if self.schema_version != MESH_SPEC_SCHEMA_VERSION {
            return Err(TopologyError::InvalidSpec(format!(
                "schema version must be {MESH_SPEC_SCHEMA_VERSION}, got {}",
                self.schema_version
            )));
        }
        let spacing = &self.spacing;
        if ![
            spacing.first_layer_m,
            spacing.le_te_m,
            spacing.max_tangential_m,
            spacing.core_m,
            spacing.inlet_outlet_m,
        ]
        .into_iter()
        .all(positive)
            || !(spacing.growth.is_finite() && spacing.growth > 1.0)
        {
            return invalid("spacings must be finite and positive and the growth finite and > 1");
        }
        if let FirstLayerRule::D32Margin { margin } = spacing.first_layer_rule
            && !positive(margin)
        {
            return invalid("the D32 first-layer margin must be finite and positive");
        }
        if !positive(self.refinement_factor) {
            return invalid("the refinement factor must be finite and positive");
        }
        if let Some(limit) = self.section.wall_deviation {
            if !positive(limit.metres(1.0)) {
                return invalid("the wall-deviation allowance must be finite and positive");
            }
            if self.row.is_some() {
                return invalid(
                    "wall-deviation correction is only available for independent planar sections",
                );
            }
        }
        match self.stations {
            StationSpec::Explicit {
                inlet_m, outlet_m, ..
            } if !(inlet_m.is_finite() && outlet_m.is_finite() && inlet_m < outlet_m) => {
                return invalid("explicit stations must be finite with inlet < outlet");
            }
            StationSpec::Explicit {
                inlet_theta_rad,
                outlet_theta_rad,
                ..
            } if [inlet_theta_rad, outlet_theta_rad]
                .into_iter()
                .flatten()
                .any(|theta| !theta.is_finite()) =>
            {
                return invalid("station angles must be finite");
            }
            StationSpec::Source { min_axial_chords }
                if !(min_axial_chords.is_finite() && min_axial_chords >= 0.0) =>
            {
                return invalid("the station clearance must be finite and non-negative");
            }
            StationSpec::Explicit { .. } | StationSpec::Source { .. } => {}
        }
        match self.periodic {
            PeriodicSpec::Translational { pitch_m } if !positive(pitch_m) => {
                return invalid("the translation pitch must be finite and positive");
            }
            PeriodicSpec::Rotational {
                radius_m,
                angle_rad,
            } if !(positive(radius_m) && positive(angle_rad)) => {
                return invalid("the rotation radius and angle must be finite and positive");
            }
            PeriodicSpec::Translational { .. }
            | PeriodicSpec::Rotational { .. }
            | PeriodicSpec::BladeRow => {}
        }
        if self
            .section
            .span_fraction
            .is_some_and(|span| !(span.is_finite() && (0.0..=1.0).contains(&span)))
            || self
                .section
                .extrusion_thickness_m
                .is_some_and(|thickness| !positive(thickness))
        {
            return invalid("the span must be in [0, 1] and the extrusion finite and positive");
        }
        let targets = &self.targets;
        if ![
            targets.max_non_orthogonality_deg,
            targets.max_skewness,
            targets.min_determinant,
            targets.min_weight,
            targets.min_scaled_corner_jacobian,
            targets.max_periodic_mismatch_m,
        ]
        .iter()
        .all(|value| value.is_finite())
        {
            return invalid("quality targets must be finite");
        }
        if self.budget.max_cells == 0 || !positive(self.budget.wall_s) {
            return invalid("the budget needs at least one cell and a positive wall time");
        }
        if let Some(row) = &self.row {
            self.validate_row(row)?;
        }
        Ok(())
    }

    fn validate_row(&self, row: &RowSpec) -> Result<(), TopologyError> {
        let invalid = |message: &str| Err(TopologyError::InvalidSpec(message.to_string()));
        if !row.interior_stations_m.iter().all(|z| z.is_finite())
            || !row
                .interior_stations_m
                .windows(2)
                .all(|pair| pair[0] < pair[1])
        {
            return invalid("interior row stations must be finite and strictly increasing");
        }
        if let StationSpec::Explicit {
            inlet_m, outlet_m, ..
        } = self.stations
            && row
                .interior_stations_m
                .iter()
                .any(|z| !(*z > inlet_m && *z < outlet_m))
        {
            return invalid("interior row stations must lie strictly inside inlet and outlet");
        }
        for ranges in [&row.hub_rotating_m, &row.shroud_rotating_m]
            .into_iter()
            .flatten()
        {
            if !ranges
                .iter()
                .all(|[a, b]| a.is_finite() && b.is_finite() && a <= b)
            {
                return invalid("rotating endwall ranges must be finite with z0 <= z1");
            }
        }
        if let Some(leak) = row.hub_leak
            && !(leak.z_end_m.is_finite() && positive(leak.gap_m))
        {
            return invalid("the hub leak needs a finite z_end_m and a finite positive gap_m");
        }
        if let Some(fillet) = row.fillet {
            let radii = [fillet.hub_radius_m, fillet.shroud_radius_m];
            if radii.iter().all(Option::is_none) {
                return invalid("a fillet needs a hub_radius_m or a shroud_radius_m");
            }
            if !radii.into_iter().flatten().all(positive) {
                return invalid("fillet radii must be finite and positive");
            }
        }
        if self.section.span_fraction.is_some() || self.section.extrusion_thickness_m.is_some() {
            return invalid("the blade-row form takes no section span fraction or extrusion");
        }
        if self.periodic != PeriodicSpec::BladeRow {
            return invalid("the blade-row form is periodic over the row's own pitch (blade_row)");
        }
        if row
            .max_span_spacing_m
            .is_some_and(|spacing| !positive(spacing))
        {
            return invalid("the largest spanwise spacing must be finite and positive");
        }
        if let ClearanceTreatment::Gap {
            near_edge_first_factor,
            near_edge_end_arc_m,
        } = row.clearance
            && [near_edge_first_factor, near_edge_end_arc_m]
                .into_iter()
                .flatten()
                .any(|value| !positive(value))
        {
            return invalid(
                "the near-edge first factor and end arclength must be finite and positive",
            );
        }
        match (self.spacing.first_layer_rule, row.endwall_first_layer) {
            (FirstLayerRule::Spacing, EndwallFirstLayer::Blade) => Ok(()),
            (FirstLayerRule::D32Margin { .. }, EndwallFirstLayer::D32Margin { margin })
                if positive(margin) =>
            {
                Ok(())
            }
            _ => invalid(
                "the blade-row form takes the law's first layer at the blade and endwalls \
                 (spacing, blade) or the 3-D D32 bound at both (d32_margin, d32_margin)",
            ),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn spec() -> MeshSpec {
        MeshSpec {
            schema_version: MESH_SPEC_SCHEMA_VERSION,
            topology: TemplateKind::Oh,
            profile: QualityProfile::Su2,
            spacing: SpacingSpec {
                first_layer_m: 2.0e-6,
                first_layer_rule: FirstLayerRule::Spacing,
                growth: 1.18,
                le_te_m: 5.0e-5,
                max_tangential_m: 1.0e-3,
                core_m: 1.0e-3,
                inlet_outlet_m: 2.0e-3,
            },
            stations: StationSpec::Explicit {
                inlet_m: -0.055,
                outlet_m: 0.103,
                inlet_theta_rad: None,
                outlet_theta_rad: None,
            },
            refinement_factor: 1.0,
            periodic: PeriodicSpec::Translational { pitch_m: 0.0575 },
            section: SectionSpec {
                wall_deviation: None,
                span_fraction: Some(0.0),
                extrusion_thickness_m: Some(0.001),
            },
            targets: QualityTargets {
                max_non_orthogonality_deg: 65.0,
                max_skewness: 2.0,
                min_determinant: 0.01,
                min_weight: 0.2,
                min_scaled_corner_jacobian: 0.2,
                max_periodic_mismatch_m: 1e-12,
            },
            budget: MeshBudget {
                max_cells: 100_000,
                wall_s: 5.0,
            },
            row: None,
        }
    }

    #[test]
    fn wall_deviation_is_opt_in_and_cannot_relayout_a_row() {
        assert!(
            serde_json::to_value(spec()).unwrap()["section"]
                .get("wall_deviation")
                .is_none()
        );
        let mut requested = row_spec();
        requested.section.wall_deviation = Some(WallDeviation::Absolute { metres: 1e-6 });
        assert!(
            requested
                .validate()
                .unwrap_err()
                .to_string()
                .contains("independent planar sections")
        );
    }

    fn row_spec() -> MeshSpec {
        let mut spec = spec();
        spec.periodic = PeriodicSpec::BladeRow;
        spec.section = SectionSpec {
            wall_deviation: None,
            span_fraction: None,
            extrusion_thickness_m: None,
        };
        spec.row = Some(RowSpec {
            endwall_first_layer: EndwallFirstLayer::Blade,
            max_span_spacing_m: Some(1.5e-3),
            clearance: ClearanceTreatment::Excluded,
            interior_stations_m: Vec::new(),
            confirm_refusal: true,
            hub_rotating_m: None,
            shroud_rotating_m: None,
            hub_leak: None,
            outlet_break_columns: false,
            fillet: None,
        });
        spec
    }

    #[test]
    fn a_fillet_is_absent_by_default_and_round_trips_when_declared() {
        let plain = row_spec();
        let text = serde_json::to_string(&plain).unwrap();
        assert!(!text.contains("fillet"), "absent by default: {text}");
        assert!(
            !text.contains("interior_stations_m"),
            "empty interior stations preserve the default bytes: {text}"
        );
        let mut filleted = row_spec();
        filleted.row.as_mut().unwrap().fillet = Some(FilletSpec {
            hub_radius_m: Some(7.5e-4),
            shroud_radius_m: None,
        });
        filleted.validate().unwrap();
        let text = serde_json::to_string(&filleted).unwrap();
        assert!(
            text.contains(r#""fillet":{"hub_radius_m":0.00075}"#),
            "{text}"
        );
        assert_eq!(serde_json::from_str::<MeshSpec>(&text).unwrap(), filleted);
        let both = FilletSpec {
            hub_radius_m: Some(7.5e-4),
            shroud_radius_m: Some(2.5e-4),
        };
        assert_eq!(both.max_radius_m(), Some(7.5e-4));
        let typo = text.replace("hub_radius_m", "hub_radius");
        assert!(serde_json::from_str::<MeshSpec>(&typo).is_err(), "{typo}");
        for fillet in [
            FilletSpec {
                hub_radius_m: None,
                shroud_radius_m: None,
            },
            FilletSpec {
                hub_radius_m: Some(0.0),
                shroud_radius_m: None,
            },
            FilletSpec {
                hub_radius_m: None,
                shroud_radius_m: Some(f64::NAN),
            },
        ] {
            let mut invalid = row_spec();
            invalid.row.as_mut().unwrap().fillet = Some(fillet);
            assert!(invalid.validate().is_err(), "{fillet:?}");
        }
    }

    #[test]
    fn interior_row_stations_are_ordered_distinct_and_strictly_inside() {
        let mut spec = row_spec();
        spec.stations = StationSpec::Explicit {
            inlet_m: -0.060,
            outlet_m: 0.130,
            inlet_theta_rad: None,
            outlet_theta_rad: None,
        };
        spec.row.as_mut().unwrap().interior_stations_m = vec![-0.0419, 0.1067];
        spec.validate().unwrap();
        for bad in [
            vec![-0.0419, -0.0419],
            vec![0.1067, -0.0419],
            vec![-0.060, 0.1067],
            vec![-0.0419, 0.130],
        ] {
            spec.row.as_mut().unwrap().interior_stations_m = bad;
            assert!(spec.validate().is_err());
        }
    }

    #[test]
    fn a_section_spec_serializes_without_the_row_form() {
        let text = serde_json::to_string(&spec()).unwrap();
        assert!(!text.contains("\"row\""), "{text}");
        let parsed: MeshSpec = serde_json::from_str(&text).unwrap();
        assert_eq!(parsed.row, None);
    }

    #[test]
    fn the_row_form_round_trips_and_refuses_mixed_rules() {
        let row = row_spec();
        row.validate().unwrap();
        let text = serde_json::to_string(&row).unwrap();
        assert!(
            text.contains(r#""clearance":{"kind":"excluded"}"#),
            "{text}"
        );
        for field in ["hub_rotating_m", "shroud_rotating_m", "hub_leak"] {
            assert!(!text.contains(field), "{field} is off by default: {text}");
        }
        assert_eq!(serde_json::from_str::<MeshSpec>(&text).unwrap(), row);
        let mut foam = row_spec();
        foam.profile = QualityProfile::Openfoam;
        foam.spacing.first_layer_rule = FirstLayerRule::D32Margin { margin: 1.25 };
        foam.row.as_mut().unwrap().endwall_first_layer =
            EndwallFirstLayer::D32Margin { margin: 1.25 };
        foam.validate().unwrap();
        let mut mixed = row_spec();
        mixed.row.as_mut().unwrap().endwall_first_layer =
            EndwallFirstLayer::D32Margin { margin: 1.25 };
        assert!(mixed.validate().is_err());
        let mut span = row_spec();
        span.section.span_fraction = Some(0.5);
        assert!(span.validate().is_err());
        let mut pitch = row_spec();
        pitch.periodic = PeriodicSpec::Translational { pitch_m: 0.1 };
        assert!(pitch.validate().is_err());
    }

    #[test]
    fn the_gap_form_carries_the_endwall_split_and_the_hub_leak_from_the_spec() {
        let mut gap = row_spec();
        {
            let row = gap.row.as_mut().unwrap();
            row.clearance = ClearanceTreatment::GAP;
            row.hub_rotating_m = Some(vec![[-0.005, 0.07]]);
            row.shroud_rotating_m = Some(Vec::new());
            row.hub_leak = Some(HubLeak {
                z_end_m: -0.005,
                gap_m: 7.5e-4,
            });
        }
        gap.validate().unwrap();
        let text = serde_json::to_string(&gap).unwrap();
        assert!(text.contains(r#""clearance":{"kind":"gap"}"#), "{text}");
        assert!(
            text.contains(r#""hub_rotating_m":[[-0.005,0.07]]"#),
            "{text}"
        );
        assert!(
            text.contains(r#""hub_leak":{"z_end_m":-0.005,"gap_m":0.00075}"#),
            "{text}"
        );
        assert_eq!(serde_json::from_str::<MeshSpec>(&text).unwrap(), gap);
        // A gap layer count is not a field: the count follows the spacing (D30).
        let placeholder = text.replace(r#"{"kind":"gap"}"#, r#"{"kind":"gap","layers":16}"#);
        assert!(serde_json::from_str::<MeshSpec>(&placeholder).is_err());
        let mut reversed = gap.clone();
        reversed.row.as_mut().unwrap().hub_rotating_m = Some(vec![[0.07, -0.005]]);
        assert!(reversed.validate().is_err());
        let mut leak = gap.clone();
        leak.row.as_mut().unwrap().hub_leak = Some(HubLeak {
            z_end_m: -0.005,
            gap_m: 0.0,
        });
        assert!(leak.validate().is_err());
    }

    #[test]
    fn spec_round_trips_with_tagged_rules() {
        let mut spec = spec();
        spec.spacing.first_layer_rule = FirstLayerRule::D32Margin { margin: 1.25 };
        spec.stations = StationSpec::Source {
            min_axial_chords: 0.5,
        };
        spec.periodic = PeriodicSpec::BladeRow;
        spec.validate().unwrap();
        let text = serde_json::to_string(&spec).unwrap();
        assert!(text.contains(r#""first_layer_rule":{"kind":"d32_margin","margin":1.25}"#));
        assert!(text.contains(r#""stations":{"kind":"source","min_axial_chords":0.5}"#));
        assert!(text.contains(r#""periodic":{"kind":"blade_row"}"#));
        assert!(text.contains(r#""topology":"OH""#));
        assert_eq!(serde_json::from_str::<MeshSpec>(&text).unwrap(), spec);
        assert!("fluent".parse::<QualityProfile>().is_err());
        assert_eq!(QualityProfile::Su2.to_string(), "su2");
    }

    #[test]
    fn invalid_specs_fail_closed() {
        let mut version = spec();
        version.schema_version = 1;
        assert!(version.validate().is_err());
        let mut growth = spec();
        growth.spacing.growth = 1.0;
        assert!(growth.validate().is_err());
        let mut stations = spec();
        stations.stations = StationSpec::Explicit {
            inlet_m: 0.1,
            outlet_m: 0.0,
            inlet_theta_rad: None,
            outlet_theta_rad: None,
        };
        assert!(stations.validate().is_err());
        let mut margin = spec();
        margin.spacing.first_layer_rule = FirstLayerRule::D32Margin { margin: 0.0 };
        assert!(margin.validate().is_err());
        let mut span = spec();
        span.section.span_fraction = Some(1.5);
        assert!(span.validate().is_err());
        let mut budget = spec();
        budget.budget.max_cells = 0;
        assert!(budget.validate().is_err());
    }

    #[test]
    fn counts_cells_and_rejects_bad_interface() {
        let dims = BlockDims::new(5, 4, 3).unwrap();
        assert_eq!(dims.point_count(), 60);
        assert_eq!(dims.cell_count(), 24);
        let topology = Topology {
            blocks: vec![BlockSpec {
                name: "passage".into(),
                dims,
            }],
            interfaces: vec![Interface {
                a: FaceRef {
                    block: 0,
                    face: BlockFace::IMin,
                },
                b: FaceRef {
                    block: 1,
                    face: BlockFace::IMax,
                },
                orientation: FaceOrientation {
                    swap: false,
                    reverse_first: false,
                    reverse_second: false,
                },
            }],
        };
        assert_eq!(topology.validate(), Err(TopologyError::InvalidBlock(1, 1)));
    }
}
