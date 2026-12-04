//! Quality profiles (ARCHITECTURE.md §5.3, D31): one constant set per consuming solver.

pub use opengrid_topo::QualityProfile;
use opengrid_topo::QualityTargets;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

/// Solver pass criteria. They are the solvers' own numbers and never change
/// (WA-6); targets are separate, come from the spec and may be changed there.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ProfileThresholds {
    /// OpenFOAM v2412 `cellDeterminant`: a cell below fails.
    pub cell_determinant: f64,
    /// OpenFOAM face interpolation weight: a face below fails.
    pub interpolation_weight: f64,
    /// OpenFOAM face skewness: a face above fails.
    pub skewness: f64,
    /// OpenFOAM non-orthogonality: faces above are counted, never failed.
    pub non_orthogonality_deg: f64,
    /// OpenFOAM `checkFaceOrthogonality` `SMALL`: a face whose cosine is not
    /// above it (90° and past) is a non-orthogonality error, which fails.
    pub non_orthogonality_error_cosine: f64,
    /// OpenFOAM `checkClosedCells` openness: a cell above is open.
    pub cell_openness: f64,
    /// OpenFOAM `checkFacePyramids` minimum pyramid volume (m³), `-SMALL`: a
    /// face whose owner or neighbour pyramid is below fails.
    pub face_pyramid_volume_m3: f64,
    /// OpenFOAM `polyMeshTetDecomposition::minTetQuality`, `sqr(SMALL)`: a face
    /// whose decomposition tets are not above it fails.
    pub face_tet_quality: f64,
    /// OpenFOAM `-planarCosAngle_`: a cell is concave when the direction to one
    /// of its face centres makes a cosine above this with another face's
    /// outward normal.
    pub concave_cell_cosine: f64,
    /// OpenFOAM `checkVolRatio` minimum owner/neighbour volume ratio: a face
    /// below fails.
    pub volume_ratio: f64,
    /// OpenFOAM `checkFaceAngles` largest concave corner angle (degrees);
    /// checkMesh reports faces above and never fails them.
    pub face_concavity_deg: f64,
    /// OpenFOAM `checkFaceFlatness` smallest flatness; checkMesh reports faces
    /// below and never fails them.
    pub face_flatness: f64,
    /// Periodic node mismatch after the exact transform: above fails.
    pub periodic_mismatch_m: f64,
}

/// OpenFOAM v2412 `checkMesh` thresholds and the periodic-mismatch threshold.
/// Both profiles share them: `openfoam` gates on them, `su2` uses the same
/// values to classify the OpenFOAM metrics it reports.
pub const SOLVER_THRESHOLDS: ProfileThresholds = ProfileThresholds {
    cell_determinant: 0.001,
    interpolation_weight: 0.05,
    skewness: 4.0,
    non_orthogonality_deg: 70.0,
    non_orthogonality_error_cosine: 1.0e-15,
    cell_openness: 1.0e-6,
    face_pyramid_volume_m3: -1.0e-15,
    face_tet_quality: 1.0e-30,
    concave_cell_cosine: -1.0e-6,
    volume_ratio: 0.01,
    face_concavity_deg: 10.0,
    face_flatness: 0.8,
    periodic_mismatch_m: 1.0e-9,
};

/// ARCHITECTURE.md §5.3 default targets, for audits that have no spec (a bare polyMesh).
pub const DEFAULT_TARGETS: QualityTargets = QualityTargets {
    max_non_orthogonality_deg: 65.0,
    max_skewness: 2.0,
    min_determinant: 0.01,
    min_weight: 0.2,
    min_scaled_corner_jacobian: 0.2,
    max_periodic_mismatch_m: 1.0e-12,
};

#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize, JsonSchema,
)]
#[serde(rename_all = "snake_case")]
pub enum Gate {
    /// Signed-corner audit of every 2-D quad (section audit).
    NonpositiveGeometry,
    /// SU2 2-D quad convexity, `su2_quad_convexity` (section audit).
    Su2QuadConvexity,
    /// SU2 3-D hexahedron volume, `hex_volumes`, positive (polyMesh audit).
    Su2HexahedronPositive,
    /// SU2 3-D test-tetrahedra distortion check (polyMesh audit).
    Su2HexahedronUndistorted,
    CellDeterminant,
    InterpolationWeight,
    Skewness,
    NonOrthogonality,
    /// OpenFOAM `checkFaceOrthogonality` errors (90° and past), set `nonOrthoErrorFaces`.
    NonOrthogonalityErrors,
    /// OpenFOAM `checkFacePyramids`, set `wrongOrientedFaces`.
    FacePyramids,
    /// OpenFOAM `checkFaceTets`, set `lowQualityTetFaces`.
    FaceTets,
    /// OpenFOAM `checkConcaveCells`, set `concaveCells`.
    ConcaveCells,
    /// OpenFOAM `checkVolRatio`, set `lowVolRatioFaces`.
    VolumeRatio,
    /// OpenFOAM `checkFaceAngles`, set `concaveFaces` (checkMesh reports it only).
    FaceConcavity,
    /// OpenFOAM `checkFaceFlatness`, set `warpedFaces` (checkMesh reports it only).
    FaceFlatness,
    /// Periodic node mismatch (section and row audits).
    PeriodicMismatch,
    ClosedCells,
    /// One region per row: the cells joined through internal faces and ordered cyclic pairs form
    /// regions, and the `cyclicAMI` interface pairs join them all into one (a single region
    /// without interface pairs).
    ConnectedRegions,
    /// Every face of every `cyclicAMI` pair covered: its AMI weight sum (overlap with the other
    /// side over its own area) inside [0.945, 1.05] (polyMesh audit). checkMesh prints `Mesh OK`
    /// with weight sums down to 0, so OpenGrid gates coverage itself.
    AmiCoverage,
    PatchOwnership,
    /// QT-6 node-to-surface distance on every wall patch: the blade, `blade_tip` / `blade_root`
    /// and every `hub*` and `shroud*` patch (row audit).
    WallFidelityNode,
    /// QT-6 face chordal deviation on every wall patch against its own threshold (row audit).
    WallFidelityChordal,
    /// Largest geometric interior corner angle on each moving physical-wall patch, at most 150°
    /// inclusive. Motion comes from sealed row/spec ownership; stationary walls remain reported.
    MovingWallCornerAngle,
    /// Smallest ratio of a moving-wall first cell's shortest edge to its as-built wall-normal
    /// height, at least 0.037 inclusive (row audit). Motion as for the corner angle.
    MovingWallShortEdge,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum AuditKind {
    Section,
    PolyMesh,
    /// A stacked row: its poly view plus the row's own geometry.
    Row,
}

impl Gate {
    pub(crate) const fn applies_to(self, kind: AuditKind) -> bool {
        match self {
            Self::Su2QuadConvexity => matches!(kind, AuditKind::Section),
            Self::NonpositiveGeometry | Self::PeriodicMismatch => {
                matches!(kind, AuditKind::Section | AuditKind::Row)
            }
            Self::Su2HexahedronPositive | Self::Su2HexahedronUndistorted => {
                matches!(kind, AuditKind::PolyMesh | AuditKind::Row)
            }
            Self::WallFidelityNode
            | Self::WallFidelityChordal
            | Self::MovingWallCornerAngle
            | Self::MovingWallShortEdge => {
                matches!(kind, AuditKind::Row)
            }
            Self::AmiCoverage => matches!(kind, AuditKind::PolyMesh),
            Self::CellDeterminant
            | Self::InterpolationWeight
            | Self::Skewness
            | Self::NonOrthogonality
            | Self::NonOrthogonalityErrors
            | Self::FacePyramids
            | Self::FaceTets
            | Self::ConcaveCells
            | Self::VolumeRatio
            | Self::FaceConcavity
            | Self::FaceFlatness
            | Self::ClosedCells
            | Self::ConnectedRegions
            | Self::PatchOwnership => true,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum GateRole {
    /// Failing it fails the mesh.
    Hard,
    /// Computed and reported; never fails the mesh.
    Reported,
}

/// The constant set of one profile.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ProfileDefinition {
    pub profile: QualityProfile,
    pub thresholds: ProfileThresholds,
    /// Determinant threshold behind the D32 aspect-ratio bound; `None` when
    /// the profile has no such bound.
    pub aspect_bound_determinant: Option<f64>,
    /// Every gate in report order; an audit evaluates those that apply to its
    /// mesh kind.
    pub gates: &'static [(Gate, GateRole)],
}

impl ProfileDefinition {
    pub fn role(&self, gate: Gate) -> Option<GateRole> {
        self.gates
            .iter()
            .find(|(candidate, _)| *candidate == gate)
            .map(|(_, role)| *role)
    }

    pub(crate) fn gates_for(&self, kind: AuditKind) -> Vec<(Gate, GateRole)> {
        self.gates
            .iter()
            .copied()
            .filter(|(gate, _)| gate.applies_to(kind))
            .collect()
    }
}

/// `openfoam`: nonpositive geometry, every check `checkMesh -allGeometry`
/// counts as a failure (determinant, weight, skewness, non-orthogonality
/// errors, face pyramids, face tets, concave cells, volume ratio), periodicity
/// and the closure rows fail the mesh; non-orthogonality above 70°, concave
/// face corners and warped faces are reported, as checkMesh reports them.
pub const OPENFOAM: ProfileDefinition = ProfileDefinition {
    profile: QualityProfile::Openfoam,
    thresholds: SOLVER_THRESHOLDS,
    aspect_bound_determinant: Some(SOLVER_THRESHOLDS.cell_determinant),
    gates: &[
        (Gate::NonpositiveGeometry, GateRole::Hard),
        (Gate::CellDeterminant, GateRole::Hard),
        (Gate::InterpolationWeight, GateRole::Hard),
        (Gate::Skewness, GateRole::Hard),
        (Gate::NonOrthogonalityErrors, GateRole::Hard),
        (Gate::FacePyramids, GateRole::Hard),
        (Gate::FaceTets, GateRole::Hard),
        (Gate::ConcaveCells, GateRole::Hard),
        (Gate::VolumeRatio, GateRole::Hard),
        (Gate::PeriodicMismatch, GateRole::Hard),
        (Gate::ClosedCells, GateRole::Hard),
        (Gate::ConnectedRegions, GateRole::Hard),
        (Gate::AmiCoverage, GateRole::Hard),
        (Gate::PatchOwnership, GateRole::Hard),
        (Gate::WallFidelityNode, GateRole::Hard),
        (Gate::WallFidelityChordal, GateRole::Hard),
        // Reported, not hard: the cold tip behind both is a node-centred solver's (§5.3); a
        // cell-centred OpenFOAM solve kept the failing Stage 35 mesh warm.
        (Gate::MovingWallShortEdge, GateRole::Reported),
        (Gate::MovingWallCornerAngle, GateRole::Reported),
        (Gate::NonOrthogonality, GateRole::Reported),
        (Gate::FaceConcavity, GateRole::Reported),
        (Gate::FaceFlatness, GateRole::Reported),
    ],
};

/// `su2`: nonpositive cells, non-convex quads (2-D), nonpositive or
/// distorted hexahedra (3-D), periodicity and the closure rows fail the mesh;
/// the OpenFOAM metrics are reported only.
pub const SU2: ProfileDefinition = ProfileDefinition {
    profile: QualityProfile::Su2,
    thresholds: SOLVER_THRESHOLDS,
    aspect_bound_determinant: None,
    gates: &[
        (Gate::NonpositiveGeometry, GateRole::Hard),
        (Gate::Su2QuadConvexity, GateRole::Hard),
        (Gate::Su2HexahedronPositive, GateRole::Hard),
        (Gate::Su2HexahedronUndistorted, GateRole::Hard),
        (Gate::PeriodicMismatch, GateRole::Hard),
        (Gate::ClosedCells, GateRole::Hard),
        (Gate::ConnectedRegions, GateRole::Hard),
        (Gate::AmiCoverage, GateRole::Hard),
        (Gate::PatchOwnership, GateRole::Hard),
        (Gate::WallFidelityNode, GateRole::Hard),
        (Gate::WallFidelityChordal, GateRole::Hard),
        (Gate::MovingWallShortEdge, GateRole::Hard),
        // Reported: meshes with 173° moving-wall corners start; the short edge carries the cold tip (§5.3).
        (Gate::MovingWallCornerAngle, GateRole::Reported),
        (Gate::CellDeterminant, GateRole::Reported),
        (Gate::InterpolationWeight, GateRole::Reported),
        (Gate::Skewness, GateRole::Reported),
        (Gate::NonOrthogonality, GateRole::Reported),
    ],
};

pub fn profile_definition(profile: QualityProfile) -> &'static ProfileDefinition {
    match profile {
        QualityProfile::Openfoam => &OPENFOAM,
        QualityProfile::Su2 => &SU2,
    }
}
