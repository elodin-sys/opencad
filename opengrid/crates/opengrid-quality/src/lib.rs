//! Solver-exact mesh quality metrics, quality profiles (D31) and the
//! wall-spacing feasibility check (D32).

mod adjacent;
mod ami;
mod aspect;
mod exact;
mod foam;
mod gradients;
pub mod machine;
mod mesh_checks;
mod profile;
mod row;
mod sets;
mod summary;
mod wall;

use std::collections::{BTreeMap, BTreeSet};

use opengrid_grid::SectionMesh;
use opengrid_grid::conventional::{D32Check, WallDeviationReport, d32_check};
use opengrid_io::PolyMesh;
use opengrid_topo::QualityTargets;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use thiserror::Error;

use opengrid_io::poly_mesh::PolyMeshError;

use opengrid_geom::Point3;

pub use adjacent::{
    AdjacentCellRatio, AdjacentFace, BULK_ADJACENT_RATIO_TARGET, adjacent_cell_ratio,
};
pub use ami::{AmiPairCoverage, ami_coverage};
pub use aspect::{
    AspectBound, AspectFeasibility, AspectRatioCaps, PlannedWallSpacing, aspect_feasibility,
    aspect_ratio_caps, orthogonal_determinant, require_feasible,
};
pub use gradients::{
    FaceMetricGradients, MetricGradient, analytic_cell_determinant_gradient,
    analytic_face_gradients,
};
pub use profile::{
    DEFAULT_TARGETS, Gate, GateRole, OPENFOAM, ProfileDefinition, ProfileThresholds,
    QualityProfile, SOLVER_THRESHOLDS, SU2, profile_definition,
};
pub use row::{
    AuditedRow, FIDELITY_NODE_THRESHOLD_M, FaceGroup, FaceGroups, HexahedronAudit,
    HexahedronChecks, RowCell, RowFace, RowQualityReport, audit_row, audit_row_mesh,
    hexahedron_checks, retry_parity_ends, row_label_sets,
};
pub use sets::{MemberCell, SetMember, SetRecord, WORST_MEMBERS};
pub use summary::quality_summary;
pub use wall::{
    FacetSagittaBasis, FacetSagittaRatio, FacetSagittaReport, MOVING_WALL_CORNER_ANGLE_LIMIT_DEG,
    MOVING_WALL_SHORT_EDGE_RATIO_MIN, WallCornerAngleReport, WallCornerLocation,
    WallPatchCornerAngle, WallPatchShortEdge, WallShortEdgeReport, WallShortEdgeSite,
    WorstWallCorner, WorstWallShortEdge, moving_wall_corner_gate, moving_wall_short_edge_gate,
    wall_corner_angles, wall_short_edge_ratios,
};

use aspect::refusal_message;
use exact::{ExactAudit, exact_audit};
pub(crate) use foam::{ROOT_V_SMALL, SMALL, V_SMALL};
use profile::AuditKind;

#[derive(Debug, Error)]
pub enum QualityError {
    #[error("invalid feasibility input: {0}")]
    InvalidFeasibilityInput(String),
    #[error("{}", refusal_message(.0))]
    InfeasibleWallSpacing(Box<AspectFeasibility>),
    #[error("cell {cell} is not a hexahedron; the su2 polyMesh audit requires hexahedra")]
    NotHexahedron { cell: usize },
    #[error(transparent)]
    Mesh(#[from] PolyMeshError),
    #[error("face {face} has {vertices} vertices; at least three are required")]
    DegenerateFace { face: usize, vertices: usize },
    #[error("cell {cell} has no coupled face")]
    NoCoupledFace { cell: usize },
    #[error("cyclic patch {patch} is missing neighbourPatch")]
    MissingNeighbourPatch { patch: String },
    #[error("cyclic patch {patch} names unknown neighbourPatch {neighbour}")]
    MissingNeighbourPatchDefinition { patch: String, neighbour: String },
    #[error("cyclic patches {first} and {second} have different face counts")]
    CyclicCountMismatch { first: String, second: String },
    #[error("cyclic patch {patch} is missing rotationAxis or rotationCentre")]
    MissingRotation { patch: String },
    #[error("cyclic patch {patch} has an unsupported transform {transform}")]
    UnsupportedTransform { patch: String, transform: String },
    #[error("cyclicAMI patch {patch}: {reason}")]
    AmiPairGeometry { patch: String, reason: String },
    #[error(transparent)]
    Stack(#[from] opengrid_grid::stack::StackError),
    #[error(transparent)]
    MeshIo(#[from] opengrid_io::MeshIoError),
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MetricSummary {
    pub threshold: f64,
    pub target: f64,
    pub minimum: Option<f64>,
    pub maximum: Option<f64>,
    pub count_failed: usize,
    pub count_notes: usize,
    pub failed_set_sha256: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum QualityVerdict {
    Pass,
    PassWithNotes,
    Fail,
}

/// Each cell's determinant beside the determinant of an orthogonal cell of
/// the same face sizes, so aspect ratio can be told from shear (D31).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct DeterminantAspect {
    pub minimum_cell: Option<usize>,
    pub minimum: Option<f64>,
    /// Orthogonal-box determinant of the minimum cell; `None` when it is not
    /// a hexahedron.
    pub minimum_orthogonal_box: Option<f64>,
    pub cells_below_threshold: usize,
    /// Cells below the threshold that stay below it as orthogonal boxes:
    /// their aspect ratio alone fails them.
    pub cells_below_threshold_as_orthogonal_box: usize,
    pub below_threshold_as_orthogonal_box_sha256: String,
    /// Those cells, ascending (bulk evidence).
    #[serde(skip)]
    pub below_threshold_as_orthogonal_box: Vec<usize>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct QualityReport {
    pub verdict: QualityVerdict,
    pub cell_determinant: MetricSummary,
    pub interpolation_weight: MetricSummary,
    pub skewness: MetricSummary,
    /// Faces past 70°, reported; set `nonOrthoFaces` (with the errors, as
    /// checkMesh writes it).
    pub non_orthogonality: MetricSummary,
    /// Non-orthogonality errors, which checkMesh counts: faces whose cosine is
    /// not above `SMALL` (90° and past); set `nonOrthoErrorFaces`.
    pub non_orthogonality_errors: MetricSummary,
    /// Smallest face-pyramid volume (m³); set `wrongOrientedFaces`.
    pub face_pyramids: MetricSummary,
    /// Smallest decomposition-tet quality; set `lowQualityTetFaces`.
    pub face_tets: MetricSummary,
    /// Largest face-plane cosine; set `concaveCells`.
    pub concave_cells: MetricSummary,
    /// Smallest owner/neighbour volume ratio; set `lowVolRatioFaces`.
    pub volume_ratio: MetricSummary,
    /// Largest concave corner angle (degrees, as checkMesh prints it); set
    /// `concaveFaces`. checkMesh reports these faces and never fails them.
    pub face_concavity: MetricSummary,
    /// Smallest face flatness; set `warpedFaces`. checkMesh reports these
    /// faces and never fails them.
    pub face_flatness: MetricSummary,
    pub determinant_aspect: DeterminantAspect,
    /// The sets `checkMesh -writeSets` writes, under its names (`nonOrthoErrorFaces`: the
    /// errors within `nonOrthoFaces`): each set's count, canonical hash and worst members.
    pub failed_sets: BTreeMap<String, SetRecord>,
    /// The same sets' labels, ascending (bulk evidence).
    #[serde(skip)]
    pub labels: BTreeMap<String, Vec<usize>>,
}

impl QualityReport {
    /// The labels of the set `name` (empty when the report has no such set).
    pub fn set_labels(&self, name: &str) -> &[usize] {
        self.labels.get(name).map_or(&[], Vec::as_slice)
    }

    /// Every set of the exact audit with its labels, named as bulk evidence names them.
    fn label_sets(&self) -> impl Iterator<Item = (String, &[usize])> {
        self.labels
            .iter()
            .map(|(name, labels)| (format!("exact_openfoam.{name}"), labels.as_slice()))
            .chain(std::iter::once((
                "exact_openfoam.determinant_below_threshold_as_orthogonal_box".to_string(),
                self.determinant_aspect
                    .below_threshold_as_orthogonal_box
                    .as_slice(),
            )))
    }
}

/// Every exact row in full, the audit before order 048 streamed its rows: the reference the
/// streamed audit must match bit for bit, and the per-value oracle comparisons.
#[cfg(test)]
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct ExactMetrics {
    pub cell_determinant: Vec<f64>,
    pub interpolation_weight: Vec<f64>,
    pub skewness: Vec<f64>,
    /// `polyMeshTools::faceOrthogonality`: the cosine between the face area
    /// and the owner-to-neighbour vector on internal and coupled faces, 1 on
    /// uncoupled boundary faces; `non_orthogonality_deg` gives the angle.
    pub non_orthogonality_cosine: Vec<f64>,
    /// OpenFOAM `checkClosedCells` openness: the largest component of
    /// `|sum S_f| / sum |S_f|` over the cell's faces.
    pub cell_openness: Vec<f64>,
    /// Groups of cells connected through internal and cyclic faces.
    pub regions: usize,
    /// Orthogonal-box determinant of the minimum cell and of every cell below
    /// the OpenFOAM threshold; `None` for a cell that is not a hexahedron.
    pub orthogonal_box_determinant: BTreeMap<usize, Option<f64>>,
    /// OpenFOAM `checkFacePyramids`: the smaller of the owner and neighbour
    /// pyramid volumes (m³, owner only on boundary faces), positive when the
    /// face points out of its owner and into its neighbour.
    pub face_pyramid_volume: Vec<f64>,
    /// OpenFOAM `checkFaceTets`: the lowest oriented quality of the face-centre
    /// tets and of the base-vertex fan the check admits (the best fan when it
    /// admits none).
    pub face_tet_quality: Vec<f64>,
    /// Faces `checkFaceTets` fails at `SOLVER_THRESHOLDS.face_tet_quality`.
    pub low_quality_tet_faces: Vec<usize>,
    /// OpenFOAM `checkConcaveCells`: the largest cosine between a face's
    /// outward normal and the direction to another face centre of the cell.
    pub concave_cell_cosine: Vec<f64>,
    /// OpenFOAM `checkVolRatio`: smaller over larger cell volume across each
    /// internal and coupled face; 1 on uncoupled boundary faces.
    pub volume_ratio: Vec<f64>,
    /// OpenFOAM `checkFaceAngles`: the largest sine of a corner turning against
    /// the face normal by at least the reported angle; zero when none does.
    pub face_concavity: Vec<f64>,
    /// OpenFOAM `checkFaceFlatness`: face area over the summed areas of its
    /// centre triangles.
    pub face_flatness: Vec<f64>,
}

pub(crate) fn mean(values: impl IntoIterator<Item = Point3>, count: usize) -> Point3 {
    values
        .into_iter()
        .fold(Point3::ZERO, |sum, value| sum + value)
        / count as f64
}

/// The non-orthogonality angle (degrees) of a `faceOrthogonality` cosine.
pub fn non_orthogonality_deg(cosine: f64) -> f64 {
    cosine.clamp(-1.0, 1.0).acos().to_degrees()
}

pub(crate) fn median(mut values: Vec<f64>) -> f64 {
    values.sort_by(f64::total_cmp);
    let middle = values.len() / 2;
    if values.len().is_multiple_of(2) {
        0.5 * (values[middle - 1] + values[middle])
    } else {
        values[middle]
    }
}

/// The full rows of a mesh, collected through the streamed evaluation.
#[cfg(test)]
pub(crate) fn exact_metrics(mesh: &PolyMesh) -> Result<ExactMetrics, QualityError> {
    mesh.validate()?;
    opengrid_io::with_topology!(&mesh.connectivity, |topology| {
        #[derive(Default)]
        struct Rows {
            openness: Vec<f64>,
            determinant: Vec<f64>,
            faces: Vec<mesh_checks::FaceRow>,
            concave: Vec<f64>,
        }
        impl exact::RowSink for Rows {
            fn openness(&mut self, value: f64) {
                self.openness.push(value);
            }
            fn determinant(&mut self, _: usize, value: f64) {
                self.determinant.push(value);
            }
            fn face(&mut self, _: usize, row: mesh_checks::FaceRow) {
                self.faces.push(row);
            }
            fn concave_cosine(&mut self, _: usize, value: f64) {
                self.concave.push(value);
            }
        }
        let mut rows = Rows::default();
        let evaluated = exact::evaluate(mesh, topology, &mut rows)?;
        let minimum_cell = rows
            .determinant
            .iter()
            .enumerate()
            .min_by(|left, right| left.1.total_cmp(right.1))
            .map(|(cell, _)| cell);
        let mut orthogonal_box_determinant = BTreeMap::new();
        if evaluated.dimensions >= 2 {
            for (cell, value) in rows.determinant.iter().enumerate() {
                if *value < SOLVER_THRESHOLDS.cell_determinant || Some(cell) == minimum_cell {
                    orthogonal_box_determinant.insert(
                        cell,
                        exact::orthogonal_box(
                            &mesh.points,
                            topology,
                            &evaluated.geom,
                            &evaluated.coupling,
                            evaluated.missing_direction,
                            cell,
                        ),
                    );
                }
            }
        }
        let column = |value: fn(&mesh_checks::FaceRow) -> f64| {
            rows.faces.iter().map(value).collect::<Vec<_>>()
        };
        Ok(ExactMetrics {
            interpolation_weight: column(|row| row.interpolation_weight),
            skewness: column(|row| row.skewness),
            non_orthogonality_cosine: column(|row| row.orthogonality),
            face_pyramid_volume: column(|row| row.pyramid_volume),
            face_tet_quality: column(|row| row.tet_quality),
            low_quality_tet_faces: rows
                .faces
                .iter()
                .enumerate()
                .filter_map(|(face, row)| row.low_quality_tet.then_some(face))
                .collect(),
            volume_ratio: column(|row| row.volume_ratio),
            face_concavity: column(|row| row.concavity),
            face_flatness: column(|row| row.flatness),
            cell_determinant: rows.determinant,
            cell_openness: rows.openness,
            concave_cell_cosine: rows.concave,
            regions: evaluated.regions,
            orthogonal_box_determinant,
        })
    })
}

/// Faces whose angle is above `threshold_deg`, the angle evaluated only where
/// the cosine is within 1e-9 of the threshold's: further away the angle is on
/// its side by more than any rounding of `acos`.
#[cfg(test)]
fn faces_above_angle(cosines: &[f64], threshold_deg: f64) -> Vec<usize> {
    let threshold_cosine = threshold_deg.to_radians().cos();
    cosines
        .iter()
        .enumerate()
        .filter_map(|(face, cosine)| {
            exact::above_angle(*cosine, threshold_cosine, threshold_deg).then_some(face)
        })
        .collect()
}

/// The face of largest angle, as `max_by(total_cmp)` over every angle picks it
/// (the last of equal maxima), with the angle evaluated only within 1e-12 of
/// the smallest cosine (further away it is smaller by more than any rounding
/// of `acos`); with a NaN cosine every angle is evaluated.
#[cfg(test)]
fn largest_angle(cosines: &[f64]) -> Option<(usize, f64)> {
    let smallest = cosines.iter().copied().fold(f64::INFINITY, f64::min);
    let evaluate_all = cosines.iter().any(|cosine| cosine.is_nan());
    cosines
        .iter()
        .enumerate()
        .filter(|(_, cosine)| evaluate_all || **cosine <= smallest + 1e-12)
        .map(|(face, cosine)| (face, non_orthogonality_deg(*cosine)))
        .max_by(|left, right| left.1.total_cmp(&right.1))
}

/// The largest angle as `reduce(f64::max)` over every angle gives it.
#[cfg(test)]
fn maximum_angle(cosines: &[f64]) -> Option<f64> {
    if cosines.iter().any(|cosine| cosine.is_nan()) {
        cosines
            .iter()
            .map(|cosine| non_orthogonality_deg(*cosine))
            .reduce(f64::max)
    } else {
        largest_angle(cosines).map(|(_, angle)| angle)
    }
}

pub fn label_sha256(values: &[usize]) -> String {
    let mut sorted = values.to_vec();
    sorted.sort_unstable();
    let mut digest = Sha256::new();
    for value in sorted {
        digest.update((value as i64).to_le_bytes());
    }
    hex::encode(digest.finalize())
}

/// Signed hexahedron volumes in VTK vertex order.
pub fn hex_volumes(points: &[Point3], hexes: &[[usize; 8]]) -> Result<Vec<f64>, QualityError> {
    const FACES: [[usize; 4]; 6] = [
        [0, 3, 2, 1],
        [4, 5, 6, 7],
        [0, 1, 5, 4],
        [1, 2, 6, 5],
        [2, 3, 7, 6],
        [3, 0, 4, 7],
    ];
    let mut result = Vec::with_capacity(hexes.len());
    for (cell, vertices) in hexes.iter().enumerate() {
        if let Some(point) = vertices.iter().find(|point| **point >= points.len()) {
            return Err(QualityError::Mesh(PolyMeshError::Invariant(format!(
                "hex {cell} references point {point}, but only {} points exist",
                points.len()
            ))));
        }
        let centre = vertices
            .iter()
            .map(|point| points[*point])
            .fold(Point3::ZERO, |sum, point| sum + point)
            / 8.0;
        let mut volume = 0.0;
        for face in FACES {
            let face_points = face.map(|index| points[vertices[index]]);
            let face_centre = face_points
                .into_iter()
                .fold(Point3::ZERO, |sum, point| sum + point)
                / 4.0;
            for edge in 0..4 {
                let first = face_points[edge];
                let second = face_points[(edge + 1) % 4];
                volume += (first - face_centre)
                    .cross(second - face_centre)
                    .dot(centre - face_centre)
                    / 6.0;
            }
        }
        result.push(-volume);
    }
    Ok(result)
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct Su2ElementQuality {
    pub minimum: Vec<f64>,
    pub nonpositive: Vec<usize>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct QuadAudit {
    pub minimum_signed_corner_area_m2: Option<f64>,
    pub minimum_scaled_corner_jacobian: Option<f64>,
    pub nonpositive_count: usize,
    pub nonpositive_sha256: String,
}

/// One evaluated gate of a profile.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct GateResult {
    pub gate: Gate,
    pub passed: bool,
    /// Failing cells, faces, regions beyond one, or 1 for a failed scalar.
    pub failed: usize,
    pub worst: Option<f64>,
    pub threshold: Option<f64>,
    pub failed_sha256: Option<String>,
}

impl GateResult {
    fn labels(gate: Gate, labels: &[usize], worst: Option<f64>, threshold: Option<f64>) -> Self {
        Self::of_set(gate, &SetRecord::of(labels), worst, threshold)
    }

    fn of_set(gate: Gate, set: &SetRecord, worst: Option<f64>, threshold: Option<f64>) -> Self {
        Self {
            gate,
            passed: set.count == 0,
            failed: set.count,
            worst,
            threshold,
            failed_sha256: Some(set.sha256.clone()),
        }
    }
}

/// Closure, single-region and patch-ownership rows (ARCHITECTURE.md §5.3).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct TopologyAudit {
    pub open_cells: usize,
    pub maximum_openness: f64,
    pub open_cells_sha256: String,
    /// Cell groups joined through internal faces and ordered cyclic pairs.
    pub regions: usize,
    /// Groups left once the `cyclicAMI` interface pairs join the regions (one for a connected
    /// machine; `regions` without interface pairs).
    pub interface_components: usize,
    /// Boundary faces that are not on exactly one patch.
    pub unowned_boundary_faces: usize,
}

/// The topology rows from the exact audit (its open cells under the profile's threshold, regions)
/// and the patch inventory; the open cells beside the record.
fn topology_audit(mesh: &PolyMesh, exact: &mut ExactAudit) -> (TopologyAudit, Vec<usize>) {
    let open = std::mem::take(&mut exact.open_cells);
    let internal = mesh.internal_face_count();
    let mut owners = vec![0_usize; mesh.face_count() - internal];
    for patch in &mesh.patches {
        for face in patch.start_face..patch.start_face + patch.n_faces {
            if let Some(count) = face
                .checked_sub(internal)
                .and_then(|slot| owners.get_mut(slot))
            {
                *count += 1;
            }
        }
    }
    (
        TopologyAudit {
            open_cells: open.len(),
            maximum_openness: exact.maximum_openness,
            open_cells_sha256: label_sha256(&open),
            regions: exact.regions,
            interface_components: exact.interface_components,
            unowned_boundary_faces: owners.iter().filter(|count| **count != 1).count(),
        },
        open,
    )
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SpacingStatistics {
    pub minimum: f64,
    pub median: f64,
    pub maximum: f64,
}

impl SpacingStatistics {
    fn of(values: Vec<f64>) -> Self {
        Self {
            minimum: values.iter().copied().fold(f64::INFINITY, f64::min),
            maximum: values.iter().copied().fold(f64::NEG_INFINITY, f64::max),
            median: median(values),
        }
    }
}

/// As-built spacing of the cells that own a `blade` edge.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WallSpacingAudit {
    pub wall_faces: usize,
    /// Mean signed distance of the cell's two off-wall nodes from its wall
    /// edge; negative for a folded wall cell.
    pub first_layer_height_m: SpacingStatistics,
    /// Wall edge length.
    pub tangential_spacing_m: SpacingStatistics,
}

fn wall_spacing_audit(section: &SectionMesh) -> Option<WallSpacingAudit> {
    let key = |first: usize, second: usize| [first.min(second), first.max(second)];
    let wall_edges = section
        .boundaries
        .get("blade")?
        .iter()
        .map(|edge| key(edge[0], edge[1]))
        .collect::<BTreeSet<_>>();
    let mut on_wall = vec![false; section.points.len()];
    for edge in &wall_edges {
        for point in edge {
            if let Some(flag) = on_wall.get_mut(*point) {
                *flag = true;
            }
        }
    }
    let mut heights = Vec::with_capacity(wall_edges.len());
    let mut spacings = Vec::with_capacity(wall_edges.len());
    for quad in &section.quads {
        for corner in 0..4 {
            let (first, second) = (quad[corner], quad[(corner + 1) % 4]);
            if !(on_wall[first] && on_wall[second]) || !wall_edges.contains(&key(first, second)) {
                continue;
            }
            let origin = section.points[first];
            let edge = [
                section.points[second][0] - origin[0],
                section.points[second][1] - origin[1],
            ];
            let length = edge[0].hypot(edge[1]);
            let height = |point: usize| {
                let offset = [
                    section.points[point][0] - origin[0],
                    section.points[point][1] - origin[1],
                ];
                (edge[0] * offset[1] - edge[1] * offset[0]) / (length + ROOT_V_SMALL)
            };
            heights.push(0.5 * (height(quad[(corner + 2) % 4]) + height(quad[(corner + 3) % 4])));
            spacings.push(length);
        }
    }
    (!heights.is_empty()).then(|| WallSpacingAudit {
        wall_faces: heights.len(),
        first_layer_height_m: SpacingStatistics::of(heights),
        tangential_spacing_m: SpacingStatistics::of(spacings),
    })
}

/// Verdict from the hard gates, then notes.
fn gate_verdict(hard: &[GateResult], notes: &[String]) -> QualityVerdict {
    if hard.iter().any(|gate| !gate.passed) {
        QualityVerdict::Fail
    } else if notes.is_empty() {
        QualityVerdict::Pass
    } else {
        QualityVerdict::PassWithNotes
    }
}

fn split_gates(
    gates: &[(Gate, GateRole)],
    mut evaluate: impl FnMut(Gate) -> Result<GateResult, QualityError>,
) -> Result<(Vec<GateResult>, Vec<GateResult>), QualityError> {
    let mut hard = Vec::new();
    let mut reported = Vec::new();
    for (gate, role) in gates {
        let result = evaluate(*gate)?;
        match role {
            GateRole::Hard => hard.push(result),
            GateRole::Reported => reported.push(result),
        }
    }
    Ok((hard, reported))
}

/// Rows every audit shares: the OpenFOAM metrics and the topology rows.
fn shared_gate(
    gate: Gate,
    exact: &QualityReport,
    topology: &TopologyAudit,
    open_cells: &[usize],
    thresholds: &ProfileThresholds,
) -> Option<GateResult> {
    let empty = SetRecord::of(&[]);
    let set = |name: &str| exact.failed_sets.get(name).unwrap_or(&empty);
    Some(match gate {
        Gate::CellDeterminant => GateResult::of_set(
            gate,
            set("underdeterminedCells"),
            exact.cell_determinant.minimum,
            Some(thresholds.cell_determinant),
        ),
        Gate::InterpolationWeight => GateResult::of_set(
            gate,
            set("lowWeightFaces"),
            exact.interpolation_weight.minimum,
            Some(thresholds.interpolation_weight),
        ),
        Gate::Skewness => GateResult::of_set(
            gate,
            set("skewFaces"),
            exact.skewness.maximum,
            Some(thresholds.skewness),
        ),
        Gate::NonOrthogonality => GateResult::of_set(
            gate,
            set("nonOrthoFaces"),
            exact.non_orthogonality.maximum,
            Some(thresholds.non_orthogonality_deg),
        ),
        Gate::NonOrthogonalityErrors => GateResult::of_set(
            gate,
            set("nonOrthoErrorFaces"),
            exact.non_orthogonality_errors.minimum,
            Some(thresholds.non_orthogonality_error_cosine),
        ),
        Gate::FacePyramids => GateResult::of_set(
            gate,
            set("wrongOrientedFaces"),
            exact.face_pyramids.minimum,
            Some(thresholds.face_pyramid_volume_m3),
        ),
        Gate::FaceTets => GateResult::of_set(
            gate,
            set("lowQualityTetFaces"),
            exact.face_tets.minimum,
            Some(thresholds.face_tet_quality),
        ),
        Gate::ConcaveCells => GateResult::of_set(
            gate,
            set("concaveCells"),
            exact.concave_cells.maximum,
            Some(thresholds.concave_cell_cosine),
        ),
        Gate::VolumeRatio => GateResult::of_set(
            gate,
            set("lowVolRatioFaces"),
            exact.volume_ratio.minimum,
            Some(thresholds.volume_ratio),
        ),
        Gate::FaceConcavity => GateResult::of_set(
            gate,
            set("concaveFaces"),
            exact.face_concavity.maximum,
            Some(thresholds.face_concavity_deg),
        ),
        Gate::FaceFlatness => GateResult::of_set(
            gate,
            set("warpedFaces"),
            exact.face_flatness.minimum,
            Some(thresholds.face_flatness),
        ),
        Gate::ClosedCells => GateResult::labels(
            gate,
            open_cells,
            Some(topology.maximum_openness),
            Some(thresholds.cell_openness),
        ),
        Gate::ConnectedRegions => GateResult {
            gate,
            passed: topology.interface_components == 1,
            failed: topology.interface_components.abs_diff(1),
            worst: Some(topology.regions as f64),
            threshold: Some(1.0),
            failed_sha256: None,
        },
        Gate::PatchOwnership => GateResult {
            gate,
            passed: topology.unowned_boundary_faces == 0,
            failed: topology.unowned_boundary_faces,
            worst: None,
            threshold: None,
            failed_sha256: None,
        },
        Gate::NonpositiveGeometry
        | Gate::Su2QuadConvexity
        | Gate::Su2HexahedronPositive
        | Gate::Su2HexahedronUndistorted
        | Gate::PeriodicMismatch
        | Gate::AmiCoverage
        | Gate::WallFidelityNode
        | Gate::WallFidelityChordal
        | Gate::MovingWallCornerAngle
        | Gate::MovingWallShortEdge => return None,
    })
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SectionQualityReport {
    pub profile: QualityProfile,
    pub verdict: QualityVerdict,
    pub hard_gates: Vec<GateResult>,
    pub reported_gates: Vec<GateResult>,
    pub exact_openfoam: QualityReport,
    pub quad: QuadAudit,
    pub topology: TopologyAudit,
    /// `None` when the section has no `blade` boundary.
    pub wall: Option<WallSpacingAudit>,
    /// Face-to-source measurement retained from generation when the planar wall control was requested.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub wall_deviation: Option<WallDeviationReport>,
    /// Largest geometric interior face corner on every physical wall patch. Sections have sealed
    /// stationary ownership, so these patches are reported and never enter the moving-wall gate.
    pub wall_corner_angles: WallCornerAngleReport,
    /// Authoritative planar source deviation divided by the measured, as-built first-cell height.
    /// Without an opted-in source-deviation measurement, every unavailable value says why.
    pub facet_sagitta_over_first_cell: FacetSagittaReport,
    /// In-plane adjacent-cell area ratio, the bulk apart from the ring's wall-normal neighbours
    /// (a reported target, D42).
    pub adjacent_cell_ratio: AdjacentCellRatio,
    /// The D32 record of the wall spacing under `openfoam` (the template's check on the built
    /// wall nodes); `None` under `su2` or without a `blade` boundary.
    pub d32: Option<D32Check>,
    pub periodic_mismatch_m: f64,
    pub periodic_threshold_m: f64,
    pub periodic_target_m: f64,
    /// The cells failing a hard cell gate, by block.
    pub failed_cells_by_block: BTreeMap<String, SetRecord>,
    pub non_orthogonality_notes_by_block: BTreeMap<String, usize>,
    pub maximum_non_orthogonality_face: Option<usize>,
    pub maximum_non_orthogonality_cells: Vec<usize>,
    pub maximum_non_orthogonality_blocks: Vec<String>,
    pub minimum_determinant_cell: Option<usize>,
    pub minimum_determinant_block: Option<String>,
    pub minimum_weight_face: Option<usize>,
    pub minimum_weight_blocks: Vec<String>,
    pub responsible_interfaces: Vec<String>,
    pub notes: Vec<String>,
    /// The labels of the sets beside the exact audit's, ascending, by their bulk-evidence names
    /// (bulk evidence).
    #[serde(skip)]
    pub labels: BTreeMap<String, Vec<usize>>,
}

impl SectionQualityReport {
    /// Every set of the report with its labels, named as bulk evidence names them.
    pub fn label_sets(&self) -> Vec<(String, &[usize])> {
        self.exact_openfoam
            .label_sets()
            .chain(
                self.labels
                    .iter()
                    .map(|(name, labels)| (name.clone(), labels.as_slice())),
            )
            .collect()
    }
}

/// Locate every exact set's worst members: a cell set's member is its cell, a face set's its owner
/// and, when internal, its neighbour.
pub(crate) fn locate_worst(
    report: &mut QualityReport,
    poly: &PolyMesh,
    mut locate: impl FnMut(usize) -> MemberCell,
) {
    for (name, set) in &mut report.failed_sets {
        let of_cells = exact::CELL_SETS.contains(&name.as_str());
        for member in &mut set.worst {
            member.cells = if of_cells {
                vec![locate(member.label)]
            } else {
                let mut cells = vec![locate(poly.owner(member.label))];
                if member.label < poly.internal_face_count() {
                    cells.push(locate(poly.neighbour(member.label)));
                }
                cells
            };
        }
    }
}

fn scaled_quad_corners(points: &[[f64; 2]], quad: [usize; 4]) -> (f64, f64) {
    let cross = |first: [f64; 2], second: [f64; 2]| first[0] * second[1] - first[1] * second[0];
    let subtract = |first: [f64; 2], second: [f64; 2]| [first[0] - second[0], first[1] - second[1]];
    let norm = |value: [f64; 2]| value[0].hypot(value[1]);
    let mut minimum_area = f64::INFINITY;
    let mut minimum_scaled = f64::INFINITY;
    for corner in 0..4 {
        let current = points[quad[corner]];
        let following = points[quad[(corner + 1) % 4]];
        let previous = points[quad[(corner + 3) % 4]];
        let first = subtract(following, current);
        let second = subtract(previous, current);
        let value = cross(first, second);
        minimum_area = minimum_area.min(0.5 * value);
        minimum_scaled = minimum_scaled.min(value / (norm(first) * norm(second) + ROOT_V_SMALL));
    }
    (minimum_area, minimum_scaled)
}

/// The D32 record of the section's wall nodes (the planned wall spacing, as built).
fn section_d32(section: &SectionMesh) -> Option<D32Check> {
    let edges = section.boundaries.get("blade")?;
    let mut largest = (0.0_f64, [0.0; 2]);
    for &[first, second] in edges {
        let (p, q) = (section.points[first], section.points[second]);
        let length = (q[0] - p[0]).hypot(q[1] - p[1]);
        if length > largest.0 {
            largest = (length, [0.5 * (p[0] + q[0]), 0.5 * (p[1] + q[1])]);
        }
    }
    (!edges.is_empty()).then(|| {
        d32_check(
            section.law.first_layer_m,
            section.law.growth,
            largest.0,
            largest.1,
            edges.len(),
        )
    })
}

/// Independent section audit plus the solver-exact OpenFOAM audit on the
/// one-cell-thick derived view, judged by `profile`'s hard gates.
pub fn audit_section(
    section: &SectionMesh,
    poly_mesh: &PolyMesh,
    profile: QualityProfile,
) -> Result<SectionQualityReport, QualityError> {
    poly_mesh.validate()?;
    let definition = profile_definition(profile);
    let thresholds = &definition.thresholds;
    let targets = &section.spec.targets;
    let mut exact = exact_audit(poly_mesh, profile, targets)?;
    let non_orthogonality_note_faces = std::mem::take(&mut exact.faces_above_target_angle);
    let maximum_non_orthogonality_face = exact.largest_angle_face.map(|(face, _)| face);
    let minimum_determinant_cell = exact.minimum_determinant_cell;
    let minimum_weight_face = exact.minimum_weight_face;
    let (topology, open_cells) = topology_audit(poly_mesh, &mut exact);
    let mut exact_report = exact.report;
    let block_of = |cell: usize| section.blocks[section.quad_blocks[cell]].name.clone();
    locate_worst(&mut exact_report, poly_mesh, |cell| MemberCell::Section {
        cell,
        block: block_of(cell),
    });
    let mut minimum_area = f64::INFINITY;
    let mut minimum_scaled = f64::INFINITY;
    let mut nonpositive = Vec::new();
    for (cell, quad) in section.quads.iter().copied().enumerate() {
        let (area, scaled) = scaled_quad_corners(&section.points, quad);
        minimum_area = minimum_area.min(area);
        minimum_scaled = minimum_scaled.min(scaled);
        if area <= 0.0 || scaled <= 0.0 {
            nonpositive.push(cell);
        }
    }
    let gates = definition.gates_for(AuditKind::Section);
    let hard = |gate: Gate| definition.role(gate) == Some(GateRole::Hard);
    let convexity = gates
        .iter()
        .any(|(gate, _)| *gate == Gate::Su2QuadConvexity)
        .then(|| su2_quad_convexity(&section.points, &section.quads))
        .transpose()?;
    let mut failed_cells = nonpositive.clone();
    if hard(Gate::CellDeterminant) {
        failed_cells.extend(exact_report.set_labels("underdeterminedCells"));
    }
    if hard(Gate::ConcaveCells) {
        failed_cells.extend(exact_report.set_labels("concaveCells"));
    }
    if let Some(convexity) = convexity.as_ref().filter(|_| hard(Gate::Su2QuadConvexity)) {
        failed_cells.extend(&convexity.nonpositive);
    }
    let mut failed_by_block = BTreeMap::<String, Vec<usize>>::new();
    for cell in failed_cells {
        if let Some(block) = section.quad_blocks.get(cell).copied() {
            failed_by_block
                .entry(section.blocks[block].name.clone())
                .or_default()
                .push(cell);
        }
    }
    for cells in failed_by_block.values_mut() {
        cells.sort_unstable();
        cells.dedup();
    }
    let failed_cells_by_block = failed_by_block
        .iter()
        .map(|(block, cells)| (block.clone(), SetRecord::of(cells)))
        .collect::<BTreeMap<_, _>>();
    let mut non_orthogonality_notes_by_block = BTreeMap::<String, usize>::new();
    for face in non_orthogonality_note_faces {
        let mut cells = vec![poly_mesh.owner(face)];
        if face < poly_mesh.internal_face_count() {
            cells.push(poly_mesh.neighbour(face));
        }
        for cell in cells {
            if let Some(block) = section.quad_blocks.get(cell).copied() {
                *non_orthogonality_notes_by_block
                    .entry(section.blocks[block].name.clone())
                    .or_default() += 1;
            }
        }
    }
    let mut maximum_non_orthogonality_blocks = Vec::new();
    let mut maximum_non_orthogonality_cells = Vec::new();
    if let Some(face) = maximum_non_orthogonality_face {
        let mut cells = vec![poly_mesh.owner(face)];
        if face < poly_mesh.internal_face_count() {
            cells.push(poly_mesh.neighbour(face));
        }
        for cell in cells {
            maximum_non_orthogonality_cells.push(cell);
            if let Some(block) = section.quad_blocks.get(cell).copied() {
                maximum_non_orthogonality_blocks.push(section.blocks[block].name.clone());
            }
        }
        maximum_non_orthogonality_blocks.sort();
        maximum_non_orthogonality_blocks.dedup();
    }
    let minimum_determinant_block = minimum_determinant_cell.and_then(|cell| {
        section
            .quad_blocks
            .get(cell)
            .map(|block| section.blocks[*block].name.clone())
    });
    let mut minimum_weight_blocks = Vec::new();
    if let Some(face) = minimum_weight_face {
        let mut cells = vec![poly_mesh.owner(face)];
        if face < poly_mesh.internal_face_count() {
            cells.push(poly_mesh.neighbour(face));
        }
        for cell in cells {
            if let Some(block) = section.quad_blocks.get(cell) {
                minimum_weight_blocks.push(section.blocks[*block].name.clone());
            }
        }
        minimum_weight_blocks.sort();
        minimum_weight_blocks.dedup();
    }
    let failed_block_names = failed_cells_by_block
        .keys()
        .map(String::as_str)
        .collect::<BTreeSet<_>>();
    let mut responsible_interfaces = section
        .block_interfaces
        .iter()
        .filter_map(|[a, b]| {
            let first = &section.blocks[*a].name;
            let second = &section.blocks[*b].name;
            (failed_block_names.contains(first.as_str())
                || failed_block_names.contains(second.as_str()))
            .then(|| format!("{first}<->{second}"))
        })
        .collect::<Vec<_>>();
    responsible_interfaces.sort();
    responsible_interfaces.dedup();

    let periodic_mismatch_m = section.periodic_mismatch_m();
    let periodic_threshold_m = thresholds.periodic_mismatch_m;
    let periodic_target_m = targets.max_periodic_mismatch_m;
    let mut notes = Vec::new();
    // OpenFOAM metric targets are notes only where the profile gates those metrics.
    if hard(Gate::CellDeterminant) && exact_report.verdict == QualityVerdict::PassWithNotes {
        notes.push("one or more OpenFOAM-exact metrics are above target".to_string());
    }
    if minimum_scaled < targets.min_scaled_corner_jacobian {
        notes.push(format!(
            "minimum scaled corner Jacobian {minimum_scaled:e} is below target {:e}",
            targets.min_scaled_corner_jacobian
        ));
    }
    if periodic_mismatch_m > periodic_target_m {
        notes.push(format!(
            "periodic mismatch {periodic_mismatch_m:e} m is above target {periodic_target_m:e} m"
        ));
    }
    let adjacent_cell_ratio = adjacent_cell_ratio(section);
    if let Some(face) = adjacent_cell_ratio
        .bulk
        .as_ref()
        .filter(|face| face.ratio > BULK_ADJACENT_RATIO_TARGET)
    {
        notes.push(format!(
            "bulk adjacent-cell area ratio {:.3} at ({:.6}, {:.6}) m ({} / {}) is above target \
             {BULK_ADJACENT_RATIO_TARGET}",
            face.ratio, face.location_m[0], face.location_m[1], face.cells[0].0, face.cells[1].0
        ));
    }
    let quad = QuadAudit {
        minimum_signed_corner_area_m2: minimum_area.is_finite().then_some(minimum_area),
        minimum_scaled_corner_jacobian: minimum_scaled.is_finite().then_some(minimum_scaled),
        nonpositive_count: nonpositive.len(),
        nonpositive_sha256: label_sha256(&nonpositive),
    };
    let (hard_gates, reported_gates) = split_gates(&gates, |gate| {
        if let Some(result) = shared_gate(gate, &exact_report, &topology, &open_cells, thresholds) {
            return Ok(result);
        }
        Ok(match gate {
            Gate::NonpositiveGeometry => GateResult::labels(
                gate,
                &nonpositive,
                quad.minimum_scaled_corner_jacobian,
                Some(0.0),
            ),
            Gate::Su2QuadConvexity => {
                let convexity = convexity
                    .as_ref()
                    .expect("computed for profiles that evaluate it");
                GateResult::labels(
                    gate,
                    &convexity.nonpositive,
                    convexity.minimum.iter().copied().reduce(f64::min),
                    Some(0.0),
                )
            }
            Gate::PeriodicMismatch => GateResult {
                gate,
                passed: periodic_mismatch_m <= periodic_threshold_m,
                failed: usize::from(periodic_mismatch_m > periodic_threshold_m),
                worst: Some(periodic_mismatch_m),
                threshold: Some(periodic_threshold_m),
                failed_sha256: None,
            },
            other => unreachable!("{other:?} does not apply to a section audit"),
        })
    })?;
    let d32 = (profile == QualityProfile::Openfoam)
        .then(|| section_d32(section))
        .flatten();
    let wall = wall_spacing_audit(section);
    let wall_corner_angles = wall::wall_corner_angles(poly_mesh, |_| Some(false));
    let heights = wall
        .as_ref()
        .map(|wall| {
            BTreeMap::from([(
                "blade".to_string(),
                wall::ActualFirstCellHeight::reported(wall.first_layer_height_m.minimum),
            )])
        })
        .unwrap_or_default();
    let sagittas = section
        .wall_deviation
        .map(|deviation| {
            BTreeMap::from([(
                "blade".to_string(),
                (
                    deviation.maximum_m,
                    wall::FacetSagittaBasis::CanonicalPlanarPolylineAtEqualArclength,
                ),
            )])
        })
        .unwrap_or_default();
    let facet_sagitta_over_first_cell =
        wall::facet_sagitta_report(&wall_corner_angles, &sagittas, &heights, |_| {
            "authoritative planar source deviation is unavailable because wall-deviation \
             measurement was not requested or retained"
                .to_string()
        });
    let mut labels = failed_by_block
        .into_iter()
        .map(|(block, cells)| (format!("failed_cells_by_block.{block}"), cells))
        .collect::<BTreeMap<_, _>>();
    labels.insert(gate_name(Gate::NonpositiveGeometry), nonpositive);
    if let Some(convexity) = convexity {
        labels.insert(gate_name(Gate::Su2QuadConvexity), convexity.nonpositive);
    }
    labels.insert(gate_name(Gate::ClosedCells), open_cells);
    Ok(SectionQualityReport {
        wall_deviation: section.wall_deviation,
        profile,
        verdict: gate_verdict(&hard_gates, &notes),
        hard_gates,
        reported_gates,
        exact_openfoam: exact_report,
        quad,
        topology,
        wall,
        adjacent_cell_ratio,
        wall_corner_angles,
        facet_sagitta_over_first_cell,
        d32,
        periodic_mismatch_m,
        periodic_threshold_m,
        periodic_target_m,
        failed_cells_by_block,
        non_orthogonality_notes_by_block,
        maximum_non_orthogonality_face,
        maximum_non_orthogonality_cells,
        maximum_non_orthogonality_blocks,
        minimum_determinant_cell,
        minimum_determinant_block,
        minimum_weight_face,
        minimum_weight_blocks,
        responsible_interfaces,
        notes,
        labels,
    })
}

/// A gate's serde name, which names its set in the bulk evidence.
pub(crate) fn gate_name(gate: Gate) -> String {
    serde_json::to_value(gate)
        .ok()
        .and_then(|value| value.as_str().map(str::to_string))
        .unwrap_or_else(|| format!("{gate:?}"))
}

pub fn su2_quad_convexity(
    points: &[[f64; 2]],
    quads: &[[usize; 4]],
) -> Result<Su2ElementQuality, QualityError> {
    let mut minimum = Vec::with_capacity(quads.len());
    let mut nonpositive = Vec::new();
    for (element, quad) in quads.iter().enumerate() {
        if let Some(point) = quad.iter().find(|point| **point >= points.len()) {
            return Err(QualityError::Mesh(PolyMeshError::Invariant(format!(
                "quad {element} references point {point}, but only {} points exist",
                points.len()
            ))));
        }
        let cross = |first: [f64; 2], second: [f64; 2]| first[0] * second[1] - first[1] * second[0];
        let subtract =
            |first: [f64; 2], second: [f64; 2]| [first[0] - second[0], first[1] - second[1]];
        let values = (0..4)
            .map(|corner| {
                let current = points[quad[corner]];
                let following = points[quad[(corner + 1) % 4]];
                let previous = points[quad[(corner + 3) % 4]];
                cross(subtract(following, current), subtract(previous, current))
            })
            .collect::<Vec<_>>();
        let value = values.into_iter().reduce(f64::min).expect("four corners");
        if value <= 0.0 {
            nonpositive.push(element);
        }
        minimum.push(value);
    }
    Ok(Su2ElementQuality {
        minimum,
        nonpositive,
    })
}

pub fn su2_hexa_jacobians(
    points: &[Point3],
    hexes: &[[usize; 8]],
) -> Result<Su2ElementQuality, QualityError> {
    const SIGNS: [[f64; 3]; 8] = [
        [-1.0, -1.0, -1.0],
        [1.0, -1.0, -1.0],
        [1.0, 1.0, -1.0],
        [-1.0, 1.0, -1.0],
        [-1.0, -1.0, 1.0],
        [1.0, -1.0, 1.0],
        [1.0, 1.0, 1.0],
        [-1.0, 1.0, 1.0],
    ];
    let stations = SIGNS
        .into_iter()
        .chain([[0.0, 0.0, 0.0]])
        .collect::<Vec<_>>();
    let mut minimum = Vec::with_capacity(hexes.len());
    let mut nonpositive = Vec::new();
    for (element, vertices) in hexes.iter().enumerate() {
        if let Some(point) = vertices.iter().find(|point| **point >= points.len()) {
            return Err(QualityError::Mesh(PolyMeshError::Invariant(format!(
                "hex {element} references point {point}, but only {} points exist",
                points.len()
            ))));
        }
        let mut element_minimum = f64::INFINITY;
        for [xi, eta, zeta] in &stations {
            let mut d_xi = Point3::ZERO;
            let mut d_eta = Point3::ZERO;
            let mut d_zeta = Point3::ZERO;
            for node in 0..8 {
                let [sx, sy, sz] = SIGNS[node];
                let point = points[vertices[node]];
                d_xi += point * (sx * (1.0 + sy * eta) * (1.0 + sz * zeta) / 8.0);
                d_eta += point * (sy * (1.0 + sx * xi) * (1.0 + sz * zeta) / 8.0);
                d_zeta += point * (sz * (1.0 + sx * xi) * (1.0 + sy * eta) / 8.0);
            }
            element_minimum = element_minimum.min(d_xi.cross(d_eta).dot(d_zeta));
        }
        if element_minimum <= 0.0 {
            nonpositive.push(element);
        }
        minimum.push(element_minimum);
    }
    Ok(Su2ElementQuality {
        minimum,
        nonpositive,
    })
}

/// Test tetrahedra of a VTK hexahedron in SU2's
/// `CPhysicalGeometry::Check_IntElem_Orientation`
/// (vertex ids in VTK order).
pub const SU2_HEXAHEDRON_TETRAHEDRA: [[usize; 4]; 4] =
    [[0, 1, 2, 5], [0, 2, 3, 7], [4, 6, 5, 1], [4, 7, 6, 3]];

/// Hexahedra SU2 calls distorted: some, but not all, of the test
/// tetrahedra are inverted. SU2 reorients a wholly inverted hexahedron
/// instead.
pub fn su2_distorted_hexahedra(
    points: &[Point3],
    hexes: &[[usize; 8]],
) -> Result<Vec<usize>, QualityError> {
    let mut distorted = Vec::new();
    for (element, vertices) in hexes.iter().enumerate() {
        if let Some(point) = vertices.iter().find(|point| **point >= points.len()) {
            return Err(QualityError::Mesh(PolyMeshError::Invariant(format!(
                "hex {element} references point {point}, but only {} points exist",
                points.len()
            ))));
        }
        let inverted = SU2_HEXAHEDRON_TETRAHEDRA.map(|[a, b, c, d]| {
            let origin = points[vertices[a]];
            (points[vertices[b]] - origin)
                .cross(points[vertices[c]] - origin)
                .dot(points[vertices[d]] - origin)
                < 0.0
        });
        if inverted.contains(&true) && inverted.contains(&false) {
            distorted.push(element);
        }
    }
    Ok(distorted)
}

/// VTK-ordered hexahedra of a polyMesh: each cell's first face, turned to
/// face into the cell, is the base; a cell that is not a hexahedron is an
/// error.
pub fn poly_mesh_hexahedra(mesh: &PolyMesh) -> Result<Vec<[usize; 8]>, QualityError> {
    mesh.validate()?;
    let mut cell_faces = vec![Vec::with_capacity(6); mesh.cell_count()];
    for face in 0..mesh.face_count() {
        cell_faces[mesh.owner(face)].push((face, true));
    }
    for face in 0..mesh.internal_face_count() {
        cell_faces[mesh.neighbour(face)].push((face, false));
    }
    let quad = |face: usize| -> [usize; 4] {
        let vertices = mesh.face(face);
        std::array::from_fn(|corner| vertices.get(corner))
    };
    let mut hexes = Vec::with_capacity(cell_faces.len());
    for (cell, faces) in cell_faces.iter().enumerate() {
        let not_hexahedron = QualityError::NotHexahedron { cell };
        if faces.len() != 6 || faces.iter().any(|(face, _)| mesh.face(*face).len() != 4) {
            return Err(not_hexahedron);
        }
        let (base_face, owned) = faces[0];
        let mut base = quad(base_face);
        if owned {
            base.reverse();
        }
        let mut top = [usize::MAX; 4];
        for (slot, vertex) in base.iter().enumerate() {
            for (face, _) in &faces[1..] {
                let ring = quad(*face);
                let Some(position) = ring.iter().position(|point| point == vertex) else {
                    continue;
                };
                for joined in [ring[(position + 1) % 4], ring[(position + 3) % 4]] {
                    if base.contains(&joined) {
                        continue;
                    }
                    if top[slot] != usize::MAX && top[slot] != joined {
                        return Err(not_hexahedron);
                    }
                    top[slot] = joined;
                }
            }
        }
        let mut ring = top;
        ring.sort_unstable();
        let closes = faces[1..].iter().any(|(face, _)| {
            let mut candidate = quad(*face);
            candidate.sort_unstable();
            candidate == ring
        });
        if !closes {
            return Err(not_hexahedron);
        }
        hexes.push([
            base[0], base[1], base[2], base[3], top[0], top[1], top[2], top[3],
        ]);
    }
    Ok(hexes)
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct PolyMeshQualityReport {
    pub profile: QualityProfile,
    pub verdict: QualityVerdict,
    pub hard_gates: Vec<GateResult>,
    pub reported_gates: Vec<GateResult>,
    pub exact_openfoam: QualityReport,
    pub topology: TopologyAudit,
    /// The coverage of every `cyclicAMI` interface pair (empty without one).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub ami: Vec<AmiPairCoverage>,
    pub notes: Vec<String>,
    /// The labels of the sets beside the exact audit's, ascending, by their bulk-evidence names
    /// (bulk evidence).
    #[serde(skip)]
    pub labels: BTreeMap<String, Vec<usize>>,
}

impl PolyMeshQualityReport {
    /// Every set of the report with its labels, named as bulk evidence names them.
    pub fn label_sets(&self) -> Vec<(String, &[usize])> {
        self.exact_openfoam
            .label_sets()
            .chain(
                self.labels
                    .iter()
                    .map(|(name, labels)| (name.clone(), labels.as_slice())),
            )
            .collect()
    }
}

/// Solver-exact audit of an OpenFOAM polyMesh judged by `profile`'s hard
/// gates; `su2` adds the hexahedron positivity and distortion rows.
pub fn audit_poly_mesh(
    mesh: &PolyMesh,
    profile: QualityProfile,
    targets: &QualityTargets,
) -> Result<PolyMeshQualityReport, QualityError> {
    let definition = profile_definition(profile);
    let thresholds = &definition.thresholds;
    mesh.validate()?;
    let mut audit = exact_audit(mesh, profile, targets)?;
    let (topology, open_cells) = topology_audit(mesh, &mut audit);
    let exact = audit.report;
    let gates = definition.gates_for(AuditKind::PolyMesh);
    let hexahedra = gates
        .iter()
        .any(|(gate, _)| {
            matches!(
                gate,
                Gate::Su2HexahedronPositive | Gate::Su2HexahedronUndistorted
            )
        })
        .then(|| poly_mesh_hexahedra(mesh))
        .transpose()?;
    let volumes = hexahedra
        .as_ref()
        .map(|hexes| hex_volumes(&mesh.points, hexes))
        .transpose()?;
    let distorted = hexahedra
        .as_ref()
        .map(|hexes| su2_distorted_hexahedra(&mesh.points, hexes))
        .transpose()?;
    let nonpositive = volumes.as_ref().map(|volumes| {
        volumes
            .iter()
            .enumerate()
            .filter_map(|(cell, volume)| (*volume <= 0.0).then_some(cell))
            .collect::<Vec<_>>()
    });
    let ami = if gates.iter().any(|(gate, _)| *gate == Gate::AmiCoverage) {
        ami_coverage(mesh)?
    } else {
        Vec::new()
    };
    let mut notes = Vec::new();
    if definition.role(Gate::CellDeterminant) == Some(GateRole::Hard)
        && exact.verdict == QualityVerdict::PassWithNotes
    {
        notes.push("one or more OpenFOAM-exact metrics are above target".to_string());
    }
    let (hard_gates, reported_gates) = split_gates(&gates, |gate| {
        if let Some(result) = shared_gate(gate, &exact, &topology, &open_cells, thresholds) {
            return Ok(result);
        }
        let computed = "computed for profiles that evaluate it";
        Ok(match gate {
            Gate::AmiCoverage => {
                let outside: usize = ami.iter().map(AmiPairCoverage::outside_band).sum();
                GateResult {
                    gate,
                    passed: outside == 0,
                    failed: outside,
                    worst: ami
                        .iter()
                        .map(AmiPairCoverage::worst)
                        .max_by(|a, b| (a - 1.0).abs().total_cmp(&(b - 1.0).abs())),
                    threshold: (!ami.is_empty())
                        .then_some(opengrid_grid::machine::AMI_WEIGHT_BAND[0]),
                    failed_sha256: None,
                }
            }
            Gate::Su2HexahedronPositive => GateResult::labels(
                gate,
                nonpositive.as_ref().expect(computed),
                volumes
                    .as_ref()
                    .expect(computed)
                    .iter()
                    .copied()
                    .reduce(f64::min),
                Some(0.0),
            ),
            Gate::Su2HexahedronUndistorted => {
                GateResult::labels(gate, distorted.as_ref().expect(computed), None, None)
            }
            other => unreachable!("{other:?} does not apply to a polyMesh audit"),
        })
    })?;
    let mut labels = BTreeMap::from([(gate_name(Gate::ClosedCells), open_cells)]);
    if let (Some(nonpositive), Some(distorted)) = (nonpositive, distorted) {
        labels.insert(gate_name(Gate::Su2HexahedronPositive), nonpositive);
        labels.insert(gate_name(Gate::Su2HexahedronUndistorted), distorted);
    }
    Ok(PolyMeshQualityReport {
        profile,
        verdict: gate_verdict(&hard_gates, &notes),
        hard_gates,
        reported_gates,
        exact_openfoam: exact,
        topology,
        ami,
        notes,
        labels,
    })
}

#[cfg(test)]
impl ExactMetrics {
    /// OpenFOAM-family report: thresholds are the profile's solver constants,
    /// targets the spec's. Its verdict is the OpenFOAM verdict whichever
    /// profile gates the mesh.
    pub fn report(&self, profile: QualityProfile, targets: &QualityTargets) -> QualityReport {
        let thresholds = profile_definition(profile).thresholds;
        let determinant = Scan::of(
            &self.cell_determinant,
            |value| value < thresholds.cell_determinant,
            |value| value < targets.min_determinant,
        );
        let weight = Scan::of(
            &self.interpolation_weight,
            |value| value < thresholds.interpolation_weight,
            |value| value < targets.min_weight,
        );
        let skew = Scan::of(
            &self.skewness,
            |value| value > thresholds.skewness,
            |value| value > targets.max_skewness,
        );
        // `checkFaceOrthogonality`: faces below the severe cosine are written to
        // `nonOrthoFaces`; those whose cosine is not above SMALL are errors.
        let severe = (thresholds.non_orthogonality_deg * std::f64::consts::PI / 180.0).cos();
        let non_ortho = Scan::of(
            &self.non_orthogonality_cosine,
            |value| value < severe,
            |_| false,
        );
        let non_ortho_errors: Vec<usize> = non_ortho
            .failed
            .iter()
            .copied()
            .filter(|face| {
                let above = self.non_orthogonality_cosine[*face]
                    > thresholds.non_orthogonality_error_cosine;
                !above
            })
            .collect();
        let non_ortho_notes = faces_above_angle(
            &self.non_orthogonality_cosine,
            targets.max_non_orthogonality_deg,
        )
        .len();
        let pyramids = Scan::of(
            &self.face_pyramid_volume,
            |value| value < thresholds.face_pyramid_volume_m3,
            |_| false,
        );
        let concave = Scan::of(
            &self.concave_cell_cosine,
            |value| value > thresholds.concave_cell_cosine,
            |_| false,
        );
        let volume_ratio = Scan::of(
            &self.volume_ratio,
            |value| value < thresholds.volume_ratio,
            |_| false,
        );
        let concave_faces = Scan::of(&self.face_concavity, |sine| sine > SMALL, |_| false);
        let warped = Scan::of(
            &self.face_flatness,
            |value| value < thresholds.face_flatness,
            |_| false,
        );
        let failed = [
            &determinant.failed,
            &weight.failed,
            &skew.failed,
            &non_ortho_errors,
            &pyramids.failed,
            &self.low_quality_tet_faces,
            &concave.failed,
            &volume_ratio.failed,
        ];
        let notes = determinant.notes
            + weight.notes
            + skew.notes
            + non_ortho_notes
            + concave_faces.failed.len()
            + warped.failed.len();
        let verdict = if failed.iter().any(|set| !set.is_empty()) {
            QualityVerdict::Fail
        } else if notes > 0 {
            QualityVerdict::PassWithNotes
        } else {
            QualityVerdict::Pass
        };
        let minimum_cell = first_minimum(&self.cell_determinant);
        let as_box = determinant
            .failed
            .iter()
            .copied()
            .filter(|cell| {
                self.orthogonal_box_determinant
                    .get(cell)
                    .copied()
                    .flatten()
                    .is_some_and(|value| value < thresholds.cell_determinant)
            })
            .collect::<Vec<_>>();
        let determinant_aspect = DeterminantAspect {
            minimum_cell,
            minimum: minimum_cell.map(|cell| self.cell_determinant[cell]),
            minimum_orthogonal_box: minimum_cell.and_then(|cell| {
                self.orthogonal_box_determinant
                    .get(&cell)
                    .copied()
                    .flatten()
            }),
            cells_below_threshold: determinant.failed.len(),
            cells_below_threshold_as_orthogonal_box: as_box.len(),
            below_threshold_as_orthogonal_box_sha256: label_sha256(&as_box),
            below_threshold_as_orthogonal_box: as_box,
        };
        let checked = |threshold: f64,
                       minimum: Option<f64>,
                       maximum: Option<f64>,
                       labels: &[usize],
                       gated: bool| MetricSummary {
            threshold,
            target: threshold,
            minimum,
            maximum,
            count_failed: if gated { labels.len() } else { 0 },
            count_notes: if gated { 0 } else { labels.len() },
            failed_set_sha256: label_sha256(labels),
        };
        let reported = |threshold: f64,
                        target: f64,
                        minimum: Option<f64>,
                        maximum: Option<f64>,
                        scan: &Scan| MetricSummary {
            threshold,
            target,
            minimum,
            maximum,
            count_failed: scan.failed.len(),
            count_notes: scan.notes,
            failed_set_sha256: label_sha256(&scan.failed),
        };
        let summaries = (
            reported(
                thresholds.cell_determinant,
                targets.min_determinant,
                minimum(&self.cell_determinant),
                None,
                &determinant,
            ),
            reported(
                thresholds.interpolation_weight,
                targets.min_weight,
                minimum(&self.interpolation_weight),
                None,
                &weight,
            ),
            reported(
                thresholds.skewness,
                targets.max_skewness,
                None,
                maximum(&self.skewness),
                &skew,
            ),
        );
        let non_orthogonality = MetricSummary {
            threshold: thresholds.non_orthogonality_deg,
            target: targets.max_non_orthogonality_deg,
            minimum: None,
            maximum: maximum_angle(&self.non_orthogonality_cosine),
            count_failed: 0,
            count_notes: non_ortho_notes,
            failed_set_sha256: label_sha256(&non_ortho.failed),
        };
        let non_orthogonality_errors = checked(
            thresholds.non_orthogonality_error_cosine,
            minimum(&self.non_orthogonality_cosine),
            None,
            &non_ortho_errors,
            true,
        );
        let face_pyramids = checked(
            thresholds.face_pyramid_volume_m3,
            minimum(&self.face_pyramid_volume),
            None,
            &pyramids.failed,
            true,
        );
        let face_tets = checked(
            thresholds.face_tet_quality,
            minimum(&self.face_tet_quality),
            None,
            &self.low_quality_tet_faces,
            true,
        );
        let concave_cells = checked(
            thresholds.concave_cell_cosine,
            None,
            maximum(&self.concave_cell_cosine),
            &concave.failed,
            true,
        );
        let volume_ratio_summary = checked(
            thresholds.volume_ratio,
            minimum(&self.volume_ratio),
            None,
            &volume_ratio.failed,
            true,
        );
        let face_concavity = checked(
            thresholds.face_concavity_deg,
            None,
            maximum(&self.face_concavity).map(|sine| sine.min(1.0).asin().to_degrees()),
            &concave_faces.failed,
            false,
        );
        let face_flatness = checked(
            thresholds.face_flatness,
            minimum(&self.face_flatness),
            None,
            &warped.failed,
            false,
        );
        // Every failed member ranked by its row value (negated where the largest is the worst),
        // then by label: the worst members by a full sort.
        let key = |name: &str, label: usize| match name {
            "underdeterminedCells" => self.cell_determinant[label],
            "lowWeightFaces" => self.interpolation_weight[label],
            "skewFaces" => -self.skewness[label],
            "nonOrthoFaces" | "nonOrthoErrorFaces" => self.non_orthogonality_cosine[label],
            "wrongOrientedFaces" => self.face_pyramid_volume[label],
            "lowQualityTetFaces" => self.face_tet_quality[label],
            "concaveCells" => -self.concave_cell_cosine[label],
            "lowVolRatioFaces" => self.volume_ratio[label],
            "concaveFaces" => -self.face_concavity[label],
            "warpedFaces" => self.face_flatness[label],
            other => unreachable!("no set {other}"),
        };
        let mut failed_sets = BTreeMap::new();
        let mut labels = BTreeMap::new();
        for (name, set) in [
            ("underdeterminedCells", determinant.failed),
            ("lowWeightFaces", weight.failed),
            ("skewFaces", skew.failed),
            ("nonOrthoFaces", non_ortho.failed),
            ("nonOrthoErrorFaces", non_ortho_errors),
            ("wrongOrientedFaces", pyramids.failed),
            ("lowQualityTetFaces", self.low_quality_tet_faces.clone()),
            ("concaveCells", concave.failed),
            ("lowVolRatioFaces", volume_ratio.failed),
            ("concaveFaces", concave_faces.failed),
            ("warpedFaces", warped.failed),
        ] {
            let mut ranked = set
                .iter()
                .map(|label| (key(name, *label), *label))
                .collect::<Vec<_>>();
            ranked.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)));
            let worst = ranked
                .into_iter()
                .take(WORST_MEMBERS)
                .map(|(key, label)| (label, key));
            failed_sets.insert(
                name.to_string(),
                exact::set_record(name, &set, &label_sha256(&set), worst),
            );
            labels.insert(name.to_string(), set);
        }
        QualityReport {
            verdict,
            cell_determinant: summaries.0,
            interpolation_weight: summaries.1,
            skewness: summaries.2,
            non_orthogonality,
            non_orthogonality_errors,
            face_pyramids,
            face_tets,
            concave_cells,
            volume_ratio: volume_ratio_summary,
            face_concavity,
            face_flatness,
            determinant_aspect,
            failed_sets,
            labels,
        }
    }
}

#[cfg(test)]
/// One pass over a row: the labels whose value fails and how many values
/// carry a note.
struct Scan {
    failed: Vec<usize>,
    notes: usize,
}

#[cfg(test)]
impl Scan {
    fn of(values: &[f64], fails: impl Fn(f64) -> bool, note: impl Fn(f64) -> bool) -> Self {
        let mut failed = Vec::new();
        let mut notes = 0;
        for (label, value) in values.iter().copied().enumerate() {
            if fails(value) {
                failed.push(label);
            }
            notes += usize::from(note(value));
        }
        Self { failed, notes }
    }
}

#[cfg(test)]
/// `reduce(f64::min)`, in four interleaved chains: `f64::min` returns the
/// non-NaN operand and is otherwise exact, so the order of a reduction can
/// only change the sign of a zero result, which falls back to the single chain.
fn minimum(values: &[f64]) -> Option<f64> {
    reduce_interleaved(values, f64::min)
}

#[cfg(test)]
/// `reduce(f64::max)`, as `minimum`.
fn maximum(values: &[f64]) -> Option<f64> {
    reduce_interleaved(values, f64::max)
}

#[cfg(test)]
fn reduce_interleaved(values: &[f64], pick: fn(f64, f64) -> f64) -> Option<f64> {
    let (first, _) = values.split_first()?;
    let mut chains = [*first; 4];
    let (quads, remainder) = values.as_chunks::<4>();
    for quad in quads {
        for (chain, value) in chains.iter_mut().zip(quad) {
            *chain = pick(*chain, *value);
        }
    }
    let mut result = pick(pick(chains[0], chains[1]), pick(chains[2], chains[3]));
    for value in remainder {
        result = pick(result, *value);
    }
    if result == 0.0 {
        result = values[1..]
            .iter()
            .fold(*first, |chain, value| pick(chain, *value));
    }
    Some(result)
}

#[cfg(test)]
/// The label of the first smallest value in `total_cmp` order, as
/// `min_by(total_cmp)` picks it.
fn first_minimum(values: &[f64]) -> Option<usize> {
    let mut best: Option<(usize, f64)> = None;
    for (label, value) in values.iter().copied().enumerate() {
        if best.is_none_or(|(_, best)| value.total_cmp(&best).is_lt()) {
            best = Some((label, value));
        }
    }
    best.map(|(label, _)| label)
}

#[cfg(test)]
mod tests {
    use super::*;
    use approx::assert_relative_eq;
    use opengrid_io::{BoundaryPatch, parse_scalar_field, read_poly_mesh};
    use serde_json::Value;
    use sha2::{Digest, Sha256};
    use std::fs;
    use std::path::{Path, PathBuf};

    fn fixture_root() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures")
    }

    /// A test mesh's connectivity in the 64-bit layout (every row is the same in both widths).
    pub(crate) fn wide(mesh: &PolyMesh) -> opengrid_io::Topology<usize> {
        match mesh.connectivity.widened() {
            opengrid_io::Connectivity::Wide(topology) => topology,
            opengrid_io::Connectivity::Narrow(_) => unreachable!("widened"),
        }
    }

    pub(crate) fn geometry_of(mesh: &PolyMesh) -> exact::Geometry<usize> {
        exact::geometry(&mesh.points, &wide(mesh), |_| {}).unwrap()
    }

    /// Every face row of a test mesh, evaluated as one chunk.
    pub(crate) fn rows_of(
        mesh: &PolyMesh,
        geom: &exact::Geometry<usize>,
        coupling: &exact::Coupling,
        tet_tolerance: f64,
        max_concave_sine: f64,
    ) -> Vec<mesh_checks::FaceRow> {
        let topology = wide(mesh);
        let plan = mesh_checks::FaceRowPlan::new(&topology, tet_tolerance, max_concave_sine);
        let mut rows = mesh_checks::FaceRows::default();
        mesh_checks::face_rows(
            &mesh.points,
            &topology,
            geom,
            coupling,
            &plan,
            0..topology.faces.len(),
            &mut rows,
        );
        (0..rows.len()).map(|face| rows.row(face)).collect()
    }

    /// `mesh` with its face lists, owners and neighbours edited.
    fn edited(
        mesh: &PolyMesh,
        edit: impl FnOnce(&mut Vec<Vec<usize>>, &mut Vec<usize>, &mut Vec<usize>),
    ) -> PolyMesh {
        let mut faces = (0..mesh.face_count())
            .map(|face| mesh.face(face).to_vec())
            .collect();
        let mut owner = (0..mesh.connectivity.owner_count())
            .map(|face| mesh.owner(face))
            .collect();
        let mut neighbour = (0..mesh.internal_face_count())
            .map(|face| mesh.neighbour(face))
            .collect();
        edit(&mut faces, &mut owner, &mut neighbour);
        PolyMesh {
            connectivity: opengrid_io::Connectivity::from_lists(&faces, &owner, &neighbour),
            ..mesh.clone()
        }
    }

    fn patch(name: &str, patch_type: &str, start_face: usize, n_faces: usize) -> BoundaryPatch {
        BoundaryPatch {
            name: name.to_string(),
            patch_type: patch_type.to_string(),
            start_face,
            n_faces,
            neighbour_patch: None,
            transform: None,
            rotation_axis: None,
            rotation_centre: None,
            separation_vector: None,
            match_tolerance: None,
        }
    }

    fn degenerate_mesh() -> PolyMesh {
        PolyMesh::from_lists(
            vec![
                Point3::new(0.0, 0.0, 0.0),
                Point3::new(1.0, 0.0, 0.0),
                Point3::new(2.0, 0.0, 0.0),
                Point3::new(0.0, 1.0, 0.0),
                Point3::new(0.0, 0.0, 1.0),
                Point3::new(1.0, 1.0, 0.0),
            ],
            &[
                vec![0, 1, 2],
                vec![0, 2, 3],
                vec![0, 1, 4],
                vec![0, 2, 5],
                vec![1, 2, 5],
            ],
            &[0, 0, 0, 1, 1],
            &[1],
            vec![patch("walls", "wall", 1, 4)],
            BTreeMap::new(),
        )
    }

    fn empty_prism(transform: impl Fn(Point3) -> Point3) -> PolyMesh {
        let points = [
            Point3::new(0.0, 0.0, -0.1),
            Point3::new(1.0, 0.0, -0.1),
            Point3::new(1.0, 1.0, -0.1),
            Point3::new(0.0, 1.0, -0.1),
            Point3::new(0.0, 0.0, 0.1),
            Point3::new(1.0, 0.0, 0.1),
            Point3::new(1.0, 1.0, 0.1),
            Point3::new(0.0, 1.0, 0.1),
        ]
        .map(transform)
        .to_vec();
        let mut x0 = patch("x0", "cyclic", 0, 1);
        x0.neighbour_patch = Some("x1".to_string());
        x0.transform = Some("translational".to_string());
        let mut x1 = patch("x1", "cyclic", 1, 1);
        x1.neighbour_patch = Some("x0".to_string());
        x1.transform = Some("translational".to_string());
        let mut y0 = patch("y0", "cyclic", 2, 1);
        y0.neighbour_patch = Some("y1".to_string());
        y0.transform = Some("translational".to_string());
        let mut y1 = patch("y1", "cyclic", 3, 1);
        y1.neighbour_patch = Some("y0".to_string());
        y1.transform = Some("translational".to_string());
        PolyMesh::from_lists(
            points,
            &[
                vec![0, 4, 7, 3],
                vec![1, 2, 6, 5],
                vec![0, 1, 5, 4],
                vec![3, 7, 6, 2],
                vec![0, 3, 2, 1],
                vec![4, 5, 6, 7],
            ],
            &[0; 6],
            &[],
            vec![x0, x1, y0, y1, patch("empty", "empty", 4, 2)],
            BTreeMap::new(),
        )
    }

    fn skewed_empty_prism() -> PolyMesh {
        let mut mesh = empty_prism(|point| point);
        for point in mesh.points.iter_mut() {
            point.x += 0.3 * point.y;
        }
        mesh
    }

    #[test]
    fn reproduces_order_097_native_metrics_and_sets() {
        let root = fixture_root();
        let mesh = read_poly_mesh(root.join("order-097/constant/polyMesh")).unwrap();
        let metrics = exact_metrics(&mesh).unwrap();
        let report = metrics.report(QualityProfile::Openfoam, &DEFAULT_TARGETS);
        let expected: Value = serde_json::from_str(
            &fs::read_to_string(root.join("order-107/expected.json")).unwrap(),
        )
        .unwrap();

        assert_eq!(report.cell_determinant.count_failed, 595);
        assert_eq!(report.interpolation_weight.count_failed, 414);
        assert_eq!(report.skewness.count_failed, 21);
        assert_eq!(report.non_orthogonality.count_failed, 0);
        assert_eq!(report.labels["nonOrthoFaces"].len(), 32_817);
        assert_eq!(report.verdict, QualityVerdict::Fail);
        for (name, record) in expected["sets"].as_object().unwrap() {
            assert_eq!(
                label_sha256(&report.labels[name]),
                record["canonical_label_sha256"].as_str().unwrap()
            );
            assert_eq!(
                report.failed_sets[name].sha256,
                record["canonical_label_sha256"].as_str().unwrap()
            );
        }
        assert_relative_eq!(
            report.cell_determinant.minimum.unwrap(),
            2.124029535224074e-05,
            max_relative = 1e-9
        );
        assert_relative_eq!(
            report.interpolation_weight.minimum.unwrap(),
            0.00904887670120053,
            max_relative = 1e-9
        );
        assert_relative_eq!(
            report.skewness.maximum.unwrap(),
            4.219985855832756,
            max_relative = 1e-9
        );
        assert_relative_eq!(
            report.non_orthogonality.maximum.unwrap(),
            85.81988637493959,
            max_relative = 1e-9
        );

        let fields = root.join("order-107/constant");
        let native_determinant = parse_scalar_field(fields.join("cellDeterminant")).unwrap();
        let native_weight = parse_scalar_field(fields.join("face_faceWeight")).unwrap();
        let native_skew = parse_scalar_field(fields.join("face_skewness")).unwrap();
        let native_non_ortho = parse_scalar_field(fields.join("face_nonOrthoAngle")).unwrap();
        let maximum_error = |actual: &[f64], expected: &[f64]| {
            actual
                .iter()
                .zip(expected)
                .map(|(actual, expected)| (actual - expected).abs())
                .reduce(f64::max)
                .unwrap()
        };
        assert!(maximum_error(&metrics.cell_determinant, &native_determinant) <= 1e-12);
        let symmetric_weight: Vec<f64> = native_weight
            .iter()
            .map(|value| value.min(1.0 - value))
            .collect();
        assert!(maximum_error(&metrics.interpolation_weight, &symmetric_weight) <= 1e-12);
        assert!(maximum_error(&metrics.skewness, &native_skew) <= 1e-10);
        let non_ortho = metrics.non_orthogonality_cosine[..mesh.internal_face_count()]
            .iter()
            .map(|cosine| non_orthogonality_deg(*cosine))
            .collect::<Vec<_>>();
        assert!(maximum_error(&non_ortho, &native_non_ortho) <= 1e-8);

        // determinant_aspect.json: 23 of the 595 failures fail as orthogonal boxes.
        let aspect = &report.determinant_aspect;
        assert_eq!(aspect.cells_below_threshold, 595);
        assert_eq!(aspect.cells_below_threshold_as_orthogonal_box, 23);
        assert_eq!(aspect.minimum, report.cell_determinant.minimum);
        assert!(aspect.minimum_orthogonal_box.unwrap() > aspect.minimum.unwrap());
        assert_eq!(metrics.regions, 1);
        assert!(metrics.cell_openness.iter().all(|value| *value <= 1e-6));

        // The rows checkMesh passes on order 097, against its printed values
        // (checkMesh.stdout.txt; six significant digits).
        for name in [
            "wrongOrientedFaces",
            "lowQualityTetFaces",
            "concaveCells",
            "lowVolRatioFaces",
            "concaveFaces",
            "warpedFaces",
        ] {
            assert!(report.labels[name].is_empty(), "{name}");
        }
        let volumes = geometry_of(&mesh).cell_volumes;
        let printed = |actual: f64, expected: f64| {
            assert!(
                (actual / expected - 1.0).abs() < 1e-5,
                "{actual} is not {expected}"
            )
        };
        printed(
            volumes.iter().copied().fold(f64::INFINITY, f64::min),
            5.23303e-11,
        );
        printed(volumes.iter().copied().fold(0.0, f64::max), 1.08923e-06);
        printed(volumes.iter().sum(), 0.00933557);
        // Averages over internal faces and the master half (periodic1) of the cyclic pair.
        let masters = (0..mesh.internal_face_count())
            .chain(357_272..360_968)
            .collect::<Vec<_>>();
        let average = |values: &[f64]| {
            masters.iter().map(|face| values[*face]).sum::<f64>() / masters.len() as f64
        };
        printed(report.volume_ratio.minimum.unwrap(), 0.0175338);
        printed(average(&metrics.volume_ratio), 0.867255);
        printed(report.face_flatness.minimum.unwrap(), 0.92506);
        printed(
            metrics.face_flatness.iter().sum::<f64>() / metrics.face_flatness.len() as f64,
            0.999963,
        );
        assert!(report.face_pyramids.minimum.unwrap() > 0.0);
        assert!(report.face_tets.minimum.unwrap() > SOLVER_THRESHOLDS.face_tet_quality);
        assert!(report.concave_cells.maximum.unwrap() < SOLVER_THRESHOLDS.concave_cell_cosine);
        assert_eq!(report.face_concavity.maximum, Some(0.0));
    }

    pub(crate) fn order_097() -> PolyMesh {
        read_poly_mesh(fixture_root().join("order-097/constant/polyMesh")).unwrap()
    }

    /// A structured `[ni, nj, nk]` lattice of VTK hexahedra on the nodes
    /// `point(i, j, k)`, every boundary face on one wall patch.
    pub(crate) fn lattice(
        dimensions: [usize; 3],
        point: impl Fn(usize, usize, usize) -> Point3,
    ) -> PolyMesh {
        use opengrid_io::{HEX_FACES, HexMesh, HexPatch, PatchKind};
        let [ni, nj, nk] = dimensions;
        let at = |i: usize, j: usize, k: usize| (i * (nj + 1) + j) * (nk + 1) + k;
        let mut points = Vec::new();
        for i in 0..=ni {
            for j in 0..=nj {
                for k in 0..=nk {
                    points.push(point(i, j, k));
                }
            }
        }
        let mut cells = Vec::new();
        for i in 0..ni {
            for j in 0..nj {
                for k in 0..nk {
                    cells.push([
                        at(i, j, k),
                        at(i + 1, j, k),
                        at(i + 1, j + 1, k),
                        at(i, j + 1, k),
                        at(i, j, k + 1),
                        at(i + 1, j, k + 1),
                        at(i + 1, j + 1, k + 1),
                        at(i, j + 1, k + 1),
                    ]);
                }
            }
        }
        let mut seen = BTreeMap::<[usize; 4], (usize, [usize; 4])>::new();
        for cell in &cells {
            for face in HEX_FACES {
                let quad = face.map(|vertex| cell[vertex]);
                let mut key = quad;
                key.sort_unstable();
                seen.entry(key).or_insert((0, quad)).0 += 1;
            }
        }
        let faces = seen
            .into_values()
            .filter(|(count, _)| *count == 1)
            .map(|(_, quad)| quad)
            .collect();
        HexMesh {
            points: points.into(),
            cells,
            patches: vec![HexPatch {
                name: "walls".to_string(),
                kind: PatchKind::Wall,
                faces,
            }],
            cell_zones: BTreeMap::new().into(),
            face_zones: BTreeMap::new(),
        }
        .poly_mesh()
        .unwrap()
        .0
    }

    fn unit_lattice(dimensions: [usize; 3]) -> PolyMesh {
        lattice(dimensions, |i, j, k| {
            Point3::new(i as f64, j as f64, k as f64)
        })
    }

    #[test]
    fn paired_quads_equal_the_single_face_geometry_and_reductions_the_single_chain() {
        let jittered = lattice([5, 4, 3], |i, j, k| {
            let wobble = ((i * 7 + j * 13 + k * 29) % 17) as f64 / 17.0 - 0.5;
            Point3::new(
                i as f64 + 0.3 * wobble,
                j as f64 - 0.2 * wobble,
                k as f64 + 0.4 * wobble,
            )
        });
        for mesh in [jittered, order_097()] {
            let geom = geometry_of(&mesh);
            let topology = wide(&mesh);
            for (face_id, face) in topology.faces.iter().enumerate() {
                let (centre, area, area_normal) = exact::face_centre_and_area(&mesh.points, face);
                assert!(
                    exact::same_bits(centre, geom.face_centres[face_id]),
                    "face {face_id}"
                );
                assert!(
                    exact::same_bits(area, geom.face_areas[face_id]),
                    "face {face_id}"
                );
                let exception = geom
                    .area_normal_exceptions
                    .iter()
                    .find(|(exception, _)| *exception == face_id);
                assert_eq!(exception.is_some(), !exact::same_bits(area, area_normal));
            }
        }
        let mut values = vec![3.0, f64::NAN, -2.5, 0.0, 7.0, -0.0, f64::NAN, 1.5, -2.5];
        for length in 0..=values.len() {
            let slice = &values[..length];
            for (fast, single) in [
                (minimum(slice), slice.iter().copied().reduce(f64::min)),
                (maximum(slice), slice.iter().copied().reduce(f64::max)),
            ] {
                assert_eq!(
                    fast.map(f64::to_bits),
                    single.map(f64::to_bits),
                    "{slice:?}"
                );
            }
        }
        values.retain(|value| *value != -2.5);
        assert_eq!(
            minimum(&values).map(f64::to_bits),
            Some((-0.0_f64).to_bits())
        );
    }

    #[test]
    fn angle_bands_equal_every_angle_evaluated() {
        let threshold = 70.0_f64.to_radians().cos();
        let mut near = vec![-1.0, 1.0, 0.0, -0.0, threshold];
        for step in 1..=64 {
            let offset = f64::from(step) * 1e-12;
            near.extend([threshold + offset, threshold - offset]);
        }
        near.extend([threshold + 1e-9, threshold - 1e-9]);
        let mut bits = 0x9e37_79b9_7f4a_7c15_u64;
        for _ in 0..4096 {
            bits ^= bits << 13;
            bits ^= bits >> 7;
            bits ^= bits << 17;
            near.push((bits >> 11) as f64 / (1_u64 << 53) as f64 * 2.0 - 1.0);
        }
        let smallest = near.iter().copied().fold(f64::INFINITY, f64::min);
        near.extend([smallest, smallest + 5e-13, smallest]);
        let mut with_nan = near.clone();
        with_nan.insert(17, f64::NAN);
        let order_097 = exact_metrics(&order_097())
            .unwrap()
            .non_orthogonality_cosine;
        for cosines in [&order_097, &near, &with_nan] {
            let angles: Vec<f64> = cosines.iter().map(|c| non_orthogonality_deg(*c)).collect();
            for threshold_deg in [70.0, 45.0, 85.0, 89.999_999] {
                let every: Vec<usize> = (0..angles.len())
                    .filter(|face| angles[*face] > threshold_deg)
                    .collect();
                assert_eq!(faces_above_angle(cosines, threshold_deg), every);
            }
            let every_largest = angles
                .iter()
                .copied()
                .enumerate()
                .max_by(|left, right| left.1.total_cmp(&right.1));
            assert_eq!(
                largest_angle(cosines).map(|(face, angle)| (face, angle.to_bits())),
                every_largest.map(|(face, angle)| (face, angle.to_bits()))
            );
            assert_eq!(
                maximum_angle(cosines).map(f64::to_bits),
                angles.iter().copied().reduce(f64::max).map(f64::to_bits)
            );
        }
    }

    #[test]
    fn unit_cube_rows_follow_the_openfoam_definitions() {
        let metrics = exact_metrics(&unit_lattice([1, 1, 1])).unwrap();
        for volume in &metrics.face_pyramid_volume {
            assert_relative_eq!(*volume, 1.0 / 6.0, epsilon = 1e-15);
        }
        assert!(metrics.low_quality_tet_faces.is_empty());
        assert!(metrics.face_tet_quality.iter().all(|value| *value > 0.1));
        // Adjacent face centres sit 45° behind each face plane.
        assert_relative_eq!(
            metrics.concave_cell_cosine[0],
            -0.5_f64.sqrt(),
            epsilon = 1e-15
        );
        assert_eq!(metrics.volume_ratio, vec![1.0; 6]);
        assert_eq!(metrics.face_concavity, vec![0.0; 6]);
        for flatness in &metrics.face_flatness {
            assert_relative_eq!(*flatness, 1.0, epsilon = 1e-15);
        }
    }

    #[test]
    fn inside_out_cell_fails_pyramids_tets_and_concavity_but_stays_closed() {
        let upright = audit_poly_mesh(
            &empty_prism(|point| point),
            QualityProfile::Openfoam,
            &DEFAULT_TARGETS,
        )
        .unwrap();
        assert!(failing(&upright.hard_gates).is_empty());
        let inverted = edited(&empty_prism(|point| point), |faces, _, _| {
            faces.iter_mut().for_each(|face| face.reverse())
        });
        let report =
            audit_poly_mesh(&inverted, QualityProfile::Openfoam, &DEFAULT_TARGETS).unwrap();
        // Its reversed cyclic faces point back at their transformed neighbours.
        assert_eq!(
            failing(&report.hard_gates),
            vec![
                Gate::NonOrthogonalityErrors,
                Gate::FacePyramids,
                Gate::FaceTets,
                Gate::ConcaveCells
            ]
        );
        assert_eq!(
            report.exact_openfoam.labels["nonOrthoErrorFaces"],
            vec![0, 1, 2, 3]
        );
        let sets = &report.exact_openfoam.labels;
        assert_eq!(sets["wrongOrientedFaces"], (0..6).collect::<Vec<_>>());
        assert_eq!(sets["lowQualityTetFaces"], (0..6).collect::<Vec<_>>());
        assert_eq!(sets["concaveCells"], vec![0]);
        assert_eq!(report.topology.open_cells, 0);
        assert_eq!(report.verdict, QualityVerdict::Fail);
        let su2 = audit_poly_mesh(&inverted, QualityProfile::Su2, &DEFAULT_TARGETS).unwrap();
        assert!(
            su2.hard_gates
                .iter()
                .chain(&su2.reported_gates)
                .all(|gate| !matches!(gate.gate, Gate::FacePyramids | Gate::FaceTets))
        );
    }

    /// One hexahedron extruded 0.2 m from the quad `A (0, 0), B (1, b),
    /// C (2, 0), D (1, 2)`; `b > 0` puts a reflex corner at `B`.
    fn dart_cell(b: f64) -> PolyMesh {
        let corners = [[0.0, 0.0], [1.0, b], [2.0, 0.0], [1.0, 2.0]];
        lattice([1, 1, 1], |i, j, k| {
            let [x, y] = corners[[0, 3, 1, 2][2 * i + j]];
            Point3::new(x, y, 0.2 * k as f64)
        })
    }

    #[test]
    fn concave_cell_and_concave_face_rows_split_at_the_openfoam_thresholds() {
        let rows = |b: f64| {
            let report = exact_metrics(&dart_cell(b))
                .unwrap()
                .report(QualityProfile::Openfoam, &DEFAULT_TARGETS);
            let count = |name: &str| report.failed_sets[name].count;
            (
                count("concaveCells"),
                count("concaveFaces"),
                count("wrongOrientedFaces"),
                count("lowQualityTetFaces"),
            )
        };
        // A reflex corner turning 61.9° (2 atan 0.6): the cell and both
        // quad faces are concave; nothing is inverted.
        assert_eq!(rows(0.6), (1, 2, 0, 0));
        // Turning 5.7° (2 atan 0.05): still a concave cell, but below the
        // 10° that checkFaceAngles reports.
        assert_eq!(rows(0.05), (1, 0, 0, 0));
        // Convex by 5.7°: passes.
        assert_eq!(rows(-0.05), (0, 0, 0, 0));
        let concave = exact_metrics(&dart_cell(0.6))
            .unwrap()
            .report(QualityProfile::Openfoam, &DEFAULT_TARGETS);
        assert_relative_eq!(
            concave.face_concavity.maximum.unwrap(),
            (2.0 * 0.6_f64.atan()).to_degrees(),
            max_relative = 1e-12
        );
        assert_eq!(concave.verdict, QualityVerdict::Fail);
        assert_eq!(concave.face_concavity.count_failed, 0);
        assert_eq!(concave.face_concavity.count_notes, 2);
    }

    /// Two unit cubes stacked in z whose shared face is a saddle: its corners
    /// alternate `±warp` about z = 1.
    fn saddle_cells(warp: f64) -> PolyMesh {
        lattice([1, 1, 2], |i, j, k| {
            let lift = if k == 1 {
                if (i + j) % 2 == 0 { warp } else { -warp }
            } else {
                0.0
            };
            Point3::new(i as f64, j as f64, k as f64 + lift)
        })
    }

    #[test]
    fn warped_shared_face_fails_face_tets_without_an_inverted_pyramid() {
        let steep_mesh = saddle_cells(0.6);
        assert_eq!(steep_mesh.internal_face_count(), 1);
        let shallow = exact_metrics(&saddle_cells(0.3)).unwrap();
        let steep = exact_metrics(&steep_mesh).unwrap();
        // At warp 0.6 neither diagonal split of the shared face (face 0) has
        // positive tets towards both cell centres; its face-centre tets and
        // both pyramids stay positive.
        assert!(shallow.low_quality_tet_faces.is_empty());
        assert_eq!(steep.low_quality_tet_faces, vec![0]);
        assert!(steep.face_pyramid_volume.iter().all(|volume| *volume > 0.0));
        assert!(steep.face_tet_quality[0] < 0.0);
        assert!(shallow.face_tet_quality[0] > 0.0);
        // Flatness 1 / (2 √(w² + 0.25)) at the shared face: 0.857 and 0.640.
        for (metrics, warp) in [(&shallow, 0.3_f64), (&steep, 0.6)] {
            assert_relative_eq!(
                metrics.face_flatness[0],
                1.0 / (2.0 * (warp * warp + 0.25).sqrt()),
                max_relative = 1e-12
            );
        }
        let report = steep.report(QualityProfile::Openfoam, &DEFAULT_TARGETS);
        assert_eq!(report.labels["warpedFaces"], vec![0]);
        assert_eq!(report.labels["lowQualityTetFaces"], vec![0]);
        assert!(report.labels["wrongOrientedFaces"].is_empty());
        let shallow = shallow.report(QualityProfile::Openfoam, &DEFAULT_TARGETS);
        assert!(shallow.labels["warpedFaces"].is_empty());
    }

    #[test]
    fn volume_ratio_fails_below_one_hundredth() {
        let layered = |ratio: f64| {
            exact_metrics(&lattice([1, 1, 2], |i, j, k| {
                let z = [0.0, 1.0, 1.0 + ratio][k];
                Point3::new(i as f64, j as f64, z)
            }))
            .unwrap()
            .report(QualityProfile::Openfoam, &DEFAULT_TARGETS)
        };
        let thin = layered(0.0099);
        assert_eq!(thin.labels["lowVolRatioFaces"], vec![0]);
        assert_relative_eq!(
            thin.volume_ratio.minimum.unwrap(),
            0.0099,
            max_relative = 1e-12
        );
        assert!(layered(0.0101).labels["lowVolRatioFaces"].is_empty());
    }

    #[test]
    fn poly_mesh_audit_keeps_the_openfoam_verdict_and_adds_su2_hexahedron_rows() {
        let mesh = read_poly_mesh(fixture_root().join("order-097/constant/polyMesh")).unwrap();
        let openfoam = audit_poly_mesh(&mesh, QualityProfile::Openfoam, &DEFAULT_TARGETS).unwrap();
        assert_eq!(openfoam.verdict, QualityVerdict::Fail);
        let hard = |report: &PolyMeshQualityReport| {
            report
                .hard_gates
                .iter()
                .map(|gate| (gate.gate, gate.passed, gate.failed))
                .collect::<Vec<_>>()
        };
        assert_eq!(
            hard(&openfoam),
            vec![
                (Gate::CellDeterminant, false, 595),
                (Gate::InterpolationWeight, false, 414),
                (Gate::Skewness, false, 21),
                (Gate::NonOrthogonalityErrors, true, 0),
                (Gate::FacePyramids, true, 0),
                (Gate::FaceTets, true, 0),
                (Gate::ConcaveCells, true, 0),
                (Gate::VolumeRatio, true, 0),
                (Gate::ClosedCells, true, 0),
                (Gate::ConnectedRegions, true, 0),
                (Gate::AmiCoverage, true, 0),
                (Gate::PatchOwnership, true, 0),
            ]
        );
        assert_eq!(
            openfoam
                .reported_gates
                .iter()
                .map(|gate| (gate.gate, gate.failed))
                .collect::<Vec<_>>(),
            vec![
                (Gate::NonOrthogonality, 32_817),
                (Gate::FaceConcavity, 0),
                (Gate::FaceFlatness, 0),
            ]
        );

        let su2 = audit_poly_mesh(&mesh, QualityProfile::Su2, &DEFAULT_TARGETS).unwrap();
        let hexes = poly_mesh_hexahedra(&mesh).unwrap();
        assert_eq!(hexes.len(), 117_888);
        assert!(
            hex_volumes(&mesh.points, &hexes)
                .unwrap()
                .iter()
                .all(|volume| *volume > 0.0)
        );
        assert_eq!(
            hard(&su2)[..2],
            [
                (Gate::Su2HexahedronPositive, true, 0),
                (Gate::Su2HexahedronUndistorted, true, 0)
            ]
        );
        assert_eq!(su2.verdict, QualityVerdict::Pass);
        assert!(
            su2.reported_gates
                .iter()
                .any(|gate| gate.gate == Gate::CellDeterminant && gate.failed == 595)
        );
        assert_eq!(su2.exact_openfoam, openfoam.exact_openfoam);
    }

    #[test]
    fn reproduces_pinned_order_004_native_2d_determinant_field() {
        let root = fixture_root().join("order-004-2d-determinant");
        let mesh = read_poly_mesh(root.join("constant/polyMesh")).unwrap();
        let native = parse_scalar_field(root.join("constant/cellDeterminant")).unwrap();
        let metrics = exact_metrics(&mesh).unwrap();
        let expected: Value =
            serde_json::from_str(&fs::read_to_string(root.join("expected.json")).unwrap()).unwrap();
        let maximum_error = metrics
            .cell_determinant
            .iter()
            .zip(&native)
            .map(|(actual, expected)| (actual - expected).abs())
            .reduce(f64::max)
            .unwrap();
        eprintln!("order-004 native 2-D determinant maximum absolute error: {maximum_error:e}");
        assert!(
            maximum_error <= 1e-12,
            "maximum native determinant error: {maximum_error:e}"
        );
        assert_eq!(
            native.len(),
            expected["field"]["count"].as_u64().unwrap() as usize
        );
        assert_eq!(
            mesh.poly_mesh_sha256,
            expected["topology"]["poly_mesh_sha256"].as_str().unwrap()
        );
        for (name, hash) in expected["topology"]["files"].as_object().unwrap() {
            assert_eq!(mesh.file_sha256[name], hash.as_str().unwrap());
        }
        let field_bytes = fs::read(root.join("constant/cellDeterminant")).unwrap();
        assert_eq!(
            hex::encode(Sha256::digest(field_bytes)),
            expected["field"]["sha256"].as_str().unwrap()
        );
        let report = metrics.report(QualityProfile::Openfoam, &DEFAULT_TARGETS);
        assert_eq!(report.cell_determinant.count_failed, 0);
        assert_eq!(report.cell_determinant.failed_set_sha256, label_sha256(&[]));
        assert_relative_eq!(
            report.cell_determinant.minimum.unwrap(),
            expected["field"]["minimum"].as_f64().unwrap(),
            epsilon = 1e-15
        );
        let transcript = fs::read_to_string(root.join("checkMesh.stdout.txt")).unwrap();
        assert!(transcript.contains(
            "Cell determinant (wellposedness) : minimum: 0.0030751017107335521 average: 0.19126077568307781"
        ));
        assert!(transcript.lines().any(|line| line.trim() == "Mesh OK."));
    }

    #[test]
    fn native_2d_determinant_handles_cartesian_skewed_and_axis_rotated_empty_meshes() {
        let cartesian = exact_metrics(&empty_prism(|point| point)).unwrap();
        assert_relative_eq!(cartesian.cell_determinant[0], 0.5, epsilon = 1e-14);

        let angle = 37_f64.to_radians();
        let rotated = exact_metrics(&empty_prism(|point| {
            Point3::new(
                angle.cos() * point.x - angle.sin() * point.y,
                angle.sin() * point.x + angle.cos() * point.y,
                point.z,
            )
        }))
        .unwrap();
        assert_relative_eq!(rotated.cell_determinant[0], 0.5, epsilon = 1e-14);

        for permutation in [[2, 0, 1], [1, 2, 0]] {
            let permuted = exact_metrics(&empty_prism(|point| {
                let values = [point.x, point.y, point.z];
                Point3::new(
                    values[permutation[0]],
                    values[permutation[1]],
                    values[permutation[2]],
                )
            }))
            .unwrap();
            assert_relative_eq!(permuted.cell_determinant[0], 0.5, epsilon = 1e-14);
        }

        let skewed = exact_metrics(&skewed_empty_prism()).unwrap();
        let expected = 8.0 / (1.0 + 1.09_f64.sqrt()).powi(4);
        assert_relative_eq!(skewed.cell_determinant[0], expected, epsilon = 1e-14);

        let mut one_dimensional = empty_prism(|point| point);
        for patch in &mut one_dimensional.patches[2..4] {
            patch.patch_type = "empty".to_string();
            patch.neighbour_patch = None;
            patch.transform = None;
        }
        let one_dimensional = exact_metrics(&one_dimensional).unwrap();
        assert_eq!(one_dimensional.cell_determinant, vec![1.0]);
    }

    #[test]
    fn su2_convexity_and_hexa_jacobian_detect_inversion() {
        let quad_points = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]];
        let convex = su2_quad_convexity(&quad_points, &[[0, 1, 2, 3]]).unwrap();
        assert_eq!(convex.minimum, vec![1.0]);
        assert!(convex.nonpositive.is_empty());
        let folded = su2_quad_convexity(&quad_points, &[[0, 2, 1, 3]]).unwrap();
        assert_eq!(folded.nonpositive, vec![0]);

        let points = [
            Point3::new(0.0, 0.0, 0.0),
            Point3::new(1.0, 0.0, 0.0),
            Point3::new(1.0, 1.0, 0.0),
            Point3::new(0.0, 1.0, 0.0),
            Point3::new(0.0, 0.0, 1.0),
            Point3::new(1.0, 0.0, 1.0),
            Point3::new(1.0, 1.0, 1.0),
            Point3::new(0.0, 1.0, 1.0),
        ];
        let valid = su2_hexa_jacobians(&points, &[[0, 1, 2, 3, 4, 5, 6, 7]]).unwrap();
        assert_relative_eq!(valid.minimum[0], 0.125, epsilon = 1e-15);
        assert!(valid.nonpositive.is_empty());
        let inverted = su2_hexa_jacobians(&points, &[[0, 3, 2, 1, 4, 7, 6, 5]]).unwrap();
        assert_eq!(inverted.nonpositive, vec![0]);
    }

    #[test]
    fn zero_area_and_zero_volume_fallbacks_are_finite() {
        let metrics = exact_metrics(&degenerate_mesh()).unwrap();
        assert!(
            metrics
                .cell_determinant
                .iter()
                .chain(&metrics.interpolation_weight)
                .chain(&metrics.skewness)
                .chain(&metrics.non_orthogonality_cosine)
                .all(|value| value.is_finite())
        );
        assert_eq!(metrics.cell_determinant, vec![0.0, 0.0]);
    }

    #[test]
    fn uncoupled_boundary_skew_uses_openfoam_normalization() {
        let mesh = PolyMesh::from_lists(
            vec![
                Point3::new(0.0, -0.1, -1.0),
                Point3::new(0.0, 0.1, -1.0),
                Point3::new(0.0, 0.1, 1.0),
                Point3::new(0.0, -0.1, 1.0),
            ],
            &[vec![0, 1, 2, 3]],
            &[0],
            &[],
            vec![patch("wall", "wall", 0, 1)],
            BTreeMap::new(),
        );
        let geom = exact::Geometry {
            face_centres: vec![Point3::ZERO],
            face_areas: vec![Point3::new(1.0, 0.0, 0.0)],
            face_area_magnitudes: vec![1.0],
            area_normal_exceptions: Vec::new(),
            cell_centres: vec![Point3::new(-1.0, 0.5, 0.0)],
            cell_volumes: vec![0.0],
            cell_starts: vec![0, 1],
            cell_face_labels: vec![0],
        };
        let coupling = exact::coupling(&mesh, &wide(&mesh), &geom).unwrap();
        let rows = rows_of(&mesh, &geom, &coupling, 1e-30, 0.17);
        assert_relative_eq!(rows[0].skewness, 1.25, epsilon = 1e-14);
    }

    #[test]
    fn ordered_cyclic_uses_transformed_neighbour_centres_for_all_metrics() {
        let mut first = patch("periodic1", "cyclic", 0, 1);
        first.neighbour_patch = Some("periodic2".to_string());
        first.transform = Some("translational".to_string());
        first.separation_vector = Some(Point3::new(2.0, 0.0, 0.0));
        let mut second = patch("periodic2", "cyclic", 1, 1);
        second.neighbour_patch = Some("periodic1".to_string());
        second.transform = Some("translational".to_string());
        second.separation_vector = Some(Point3::new(2.0, 0.0, 0.0));
        let mesh = PolyMesh::from_lists(
            vec![
                Point3::new(0.0, -1.0, -1.0),
                Point3::new(0.0, 1.0, -1.0),
                Point3::new(0.0, 1.0, 1.0),
                Point3::new(0.0, -1.0, 1.0),
                Point3::new(2.0, -1.0, -1.0),
                Point3::new(2.0, -1.0, 1.0),
                Point3::new(2.0, 1.0, 1.0),
                Point3::new(2.0, 1.0, -1.0),
            ],
            &[vec![0, 1, 2, 3], vec![4, 5, 6, 7]],
            &[0, 1],
            &[],
            vec![first, second],
            BTreeMap::new(),
        );
        let geom = exact::Geometry {
            face_centres: vec![Point3::ZERO, Point3::new(2.0, 0.0, 0.0)],
            face_areas: vec![Point3::new(1.0, 0.0, 0.0), Point3::new(-1.0, 0.0, 0.0)],
            face_area_magnitudes: vec![1.0, 1.0],
            area_normal_exceptions: Vec::new(),
            cell_centres: vec![Point3::new(-1.0, 0.0, 0.0), Point3::new(3.0, 0.0, 0.0)],
            cell_volumes: vec![0.0, 0.0],
            cell_starts: vec![0, 1, 2],
            cell_face_labels: vec![0, 1],
        };
        let coupling = exact::coupling(&mesh, &wide(&mesh), &geom).unwrap();
        assert_eq!(coupling.centre(0), Some(Point3::new(1.0, 0.0, 0.0)));
        assert_eq!(coupling.centre(1), Some(Point3::new(1.0, 0.0, 0.0)));
        let rows = rows_of(&mesh, &geom, &coupling, 1e-30, 0.17);
        assert_relative_eq!(rows[0].interpolation_weight, 0.5, epsilon = 1e-15);
        assert_eq!(rows[0].skewness, 0.0);
        assert_eq!(rows[0].orthogonality, 1.0);
        assert_eq!(non_orthogonality_deg(rows[0].orthogonality), 0.0);
    }

    /// Two unit cubes, one on top of the other at `z = 1` with their own points, the upper one
    /// moved by `dx`; the facing faces are a `cyclicAMI noOrdering` pair.
    fn stacked_cubes(dx: f64) -> PolyMesh {
        const FACES: [[usize; 4]; 6] = [
            [0, 3, 2, 1],
            [4, 5, 6, 7],
            [0, 1, 5, 4],
            [1, 2, 6, 5],
            [2, 3, 7, 6],
            [3, 0, 4, 7],
        ];
        let mut points = Vec::new();
        for (cell, shift) in [(0.0, 0.0), (1.0, dx)] {
            for z in [cell, cell + 1.0] {
                for (x, y) in [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)] {
                    points.push(Point3::new(10.0 + x + shift, y, z));
                }
            }
        }
        let face = |cell: usize, local: usize| FACES[local].map(|v| 8 * cell + v).to_vec();
        let mut faces = Vec::new();
        let mut owner = Vec::new();
        for (cell, local) in [0, 2, 3, 4, 5]
            .map(|l| (0, l))
            .into_iter()
            .chain([1, 2, 3, 4, 5].map(|l| (1, l)))
        {
            faces.push(face(cell, local));
            owner.push(cell);
        }
        faces.push(face(0, 1));
        owner.push(0);
        faces.push(face(1, 0));
        owner.push(1);
        let mut first = patch("ami1", "cyclicAMI", 10, 1);
        first.neighbour_patch = Some("ami2".to_string());
        first.transform = Some("noOrdering".to_string());
        let mut second = patch("ami2", "cyclicAMI", 11, 1);
        second.neighbour_patch = Some("ami1".to_string());
        second.transform = Some("noOrdering".to_string());
        PolyMesh::from_lists(
            points,
            &faces,
            &owner,
            &[],
            vec![patch("walls", "wall", 0, 10), first, second],
            BTreeMap::new(),
        )
    }

    #[test]
    fn cyclic_ami_faces_are_uncoupled_and_their_pair_joins_the_regions() {
        let report = audit_poly_mesh(
            &stacked_cubes(0.0),
            QualityProfile::Openfoam,
            &DEFAULT_TARGETS,
        )
        .unwrap();
        assert_eq!(report.topology.regions, 2);
        assert_eq!(report.topology.interface_components, 1);
        // A lone cube has no coupled face, so its OpenFOAM determinant is 0 by definition; the
        // interface rows are the subject here.
        let failed = failing(&report.hard_gates);
        assert!(!failed.contains(&Gate::ConnectedRegions) && !failed.contains(&Gate::AmiCoverage));
        assert_eq!(report.ami.len(), 1);
        assert_eq!(report.ami[0].patch_weights.min, 1.0);
        assert_eq!(report.ami[0].neighbour_weights.max, 1.0);
        // checkMesh's boundary formulas on the AMI faces: a unit cube is orthogonal everywhere.
        assert_eq!(report.exact_openfoam.non_orthogonality.maximum, Some(0.0));
    }

    #[test]
    fn a_half_covered_ami_pair_fails_coverage_but_stays_connected() {
        let report = audit_poly_mesh(
            &stacked_cubes(0.5),
            QualityProfile::Openfoam,
            &DEFAULT_TARGETS,
        )
        .unwrap();
        let failed = failing(&report.hard_gates);
        assert!(failed.contains(&Gate::AmiCoverage) && !failed.contains(&Gate::ConnectedRegions));
        let gate = report
            .hard_gates
            .iter()
            .find(|gate| gate.gate == Gate::AmiCoverage)
            .unwrap();
        assert_eq!(gate.failed, 2);
        assert!((gate.worst.unwrap() - 0.5).abs() < 1e-12);
        assert!(report.ami[0].overlap_relative_difference.abs() < 1e-12);
    }

    /// The sharp-TE synthetic `OH` section at the development-set `su2` law.
    fn synthetic_section(profile: QualityProfile) -> SectionMesh {
        use opengrid_grid::conventional::{SpacingLaw, assemble::section_mesh, build, resolve};
        use opengrid_topo::{
            FirstLayerRule, MESH_SPEC_SCHEMA_VERSION, MeshBudget, MeshSpec, PeriodicSpec,
            SectionSpec, SpacingSpec, StationSpec, TemplateKind,
        };
        let case = opengrid_geom::SyntheticCascade {
            schema_version: 1,
            semantic_sha256: String::new(),
            name: "synthetic-cascade".to_string(),
            chord_m: 0.1,
            thickness_ratio: 0.12,
            trailing_edge_thickness_m: 0.0,
            max_camber_ratio: None,
            max_camber_position: None,
            stagger_deg: 30.0,
            pitch_m: 0.08,
            inlet_station_m: -0.105,
            outlet_station_m: 0.205,
            extrusion_thickness_m: 0.002,
            length_unit: opengrid_geom::LengthUnit::Metre,
            source: opengrid_geom::AnalyticSectionSource {
                formula: "opengrid_cosine_naca_class".to_string(),
                version: "1".to_string(),
                authority: "OpenGrid M3a".to_string(),
            },
        }
        .seal()
        .unwrap();
        let chord = case.chord_m;
        let spec = MeshSpec {
            schema_version: MESH_SPEC_SCHEMA_VERSION,
            topology: TemplateKind::Oh,
            profile,
            spacing: SpacingSpec {
                first_layer_m: SpacingLaw::FIRST_LAYER * chord,
                first_layer_rule: match profile {
                    QualityProfile::Su2 => FirstLayerRule::Spacing,
                    QualityProfile::Openfoam => FirstLayerRule::D32Margin { margin: 1.25 },
                },
                growth: SpacingLaw::GROWTH,
                le_te_m: SpacingLaw::LE_TE * chord,
                max_tangential_m: SpacingLaw::MAX_TANGENTIAL * chord,
                core_m: SpacingLaw::CORE * chord,
                inlet_outlet_m: SpacingLaw::INLET_OUTLET * chord,
            },
            stations: StationSpec::Source {
                min_axial_chords: 0.5,
            },
            refinement_factor: 1.0,
            periodic: PeriodicSpec::Translational { pitch_m: 0.08 },
            section: SectionSpec {
                wall_deviation: None,
                span_fraction: None,
                extrusion_thickness_m: None,
            },
            targets: DEFAULT_TARGETS,
            budget: MeshBudget {
                max_cells: 100_000,
                wall_s: 5.0,
            },
            row: None,
        };
        let resolved = resolve(
            &opengrid_geom::SectionSource::Synthetic(Box::new(case)),
            &spec,
        )
        .unwrap();
        let grid = build(&resolved.section, &resolved.law, &resolved.params).unwrap();
        section_mesh(&grid, &resolved, &spec)
    }

    /// One Cartesian block, `ni x nj` nodes spaced `dx` by `dy`, periodic in
    /// `y`, inlet at `x = 0`, outlet at `x = (ni - 1) dx`, no wall.
    fn cartesian_section(ni: usize, nj: usize, dx: f64, dy: f64) -> SectionMesh {
        use opengrid_grid::StructuredBlock2;
        let at = |i: usize, j: usize| i * nj + j;
        let mut quads = Vec::new();
        for i in 0..ni - 1 {
            for j in 0..nj - 1 {
                quads.push([at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)]);
            }
        }
        let edges = |pairs: Vec<(usize, usize)>| {
            pairs
                .into_iter()
                .map(|(first, second)| [first, second])
                .collect::<Vec<_>>()
        };
        let boundaries = BTreeMap::from([
            (
                "inlet".to_string(),
                edges((0..nj - 1).map(|j| (at(0, j + 1), at(0, j))).collect()),
            ),
            (
                "outlet".to_string(),
                edges(
                    (0..nj - 1)
                        .map(|j| (at(ni - 1, j), at(ni - 1, j + 1)))
                        .collect(),
                ),
            ),
            (
                "periodic1".to_string(),
                edges((0..ni - 1).map(|i| (at(i, 0), at(i + 1, 0))).collect()),
            ),
            (
                "periodic2".to_string(),
                edges(
                    (0..ni - 1)
                        .map(|i| (at(i + 1, nj - 1), at(i, nj - 1)))
                        .collect(),
                ),
            ),
        ]);
        SectionMesh {
            pitch_m: (nj - 1) as f64 * dy,
            extrusion_thickness_m: dx,
            points: (0..ni)
                .flat_map(|i| (0..nj).map(move |j| [i as f64 * dx, j as f64 * dy]))
                .collect(),
            quad_blocks: vec![0; quads.len()],
            quads,
            blocks: vec![StructuredBlock2 {
                name: "passage".to_string(),
                ni,
                nj,
                point_labels: (0..ni * nj).collect(),
            }],
            block_interfaces: Vec::new(),
            boundaries,
            periodic_pairs: (0..ni).map(|i| [at(i, 0), at(i, nj - 1)]).collect(),
            ..synthetic_base().clone()
        }
    }

    #[test]
    fn adjacent_cell_ratio_reads_blocks_and_the_periodic_line() {
        let uniform = adjacent_cell_ratio(&cartesian_section(6, 5, 1e-3, 1e-3));
        assert_eq!(uniform.faces, 4 * 4 + 5 * 3 + 5);
        assert!((uniform.bulk.unwrap().ratio - 1.0).abs() < 1e-12);
        assert!(uniform.wall_normal.is_none());
        let mut stretched = cartesian_section(6, 5, 1e-3, 1e-3);
        for point in &mut stretched.points {
            if point[0] > 2.5e-3 {
                point[0] += 1e-3;
            }
        }
        let ratio = adjacent_cell_ratio(&stretched);
        let bulk = ratio.bulk.unwrap();
        assert!((bulk.ratio - 2.0).abs() < 1e-12, "{bulk:?}");
        assert_eq!(ratio.bulk_faces_above_target, 0);
        let synthetic = adjacent_cell_ratio(synthetic_base());
        let ring = synthetic.wall_normal.unwrap();
        assert_eq!(
            (ring.cells[0].0.as_str(), ring.cells[1].0.as_str()),
            ("ring", "ring")
        );
        let internal = synthetic_base().quads.len() * 4
            - synthetic_base()
                .boundaries
                .values()
                .map(Vec::len)
                .sum::<usize>();
        let periodic = synthetic_base().boundaries["periodic1"].len();
        assert_eq!(synthetic.faces, internal / 2 + periodic);
    }

    fn synthetic_base() -> &'static SectionMesh {
        static BASE: std::sync::OnceLock<SectionMesh> = std::sync::OnceLock::new();
        BASE.get_or_init(|| synthetic_section(QualityProfile::Su2))
    }

    fn audit(section: &SectionMesh, profile: QualityProfile) -> SectionQualityReport {
        let (poly, _) = opengrid_io::HexMesh::from_section(section)
            .unwrap()
            .poly_mesh()
            .unwrap();
        audit_section(section, &poly, profile).unwrap()
    }

    fn failing(gates: &[GateResult]) -> Vec<Gate> {
        gates
            .iter()
            .filter(|gate| !gate.passed)
            .map(|gate| gate.gate)
            .collect()
    }

    #[test]
    fn profiles_define_thresholds_once_and_split_hard_from_reported_gates() {
        for definition in [&OPENFOAM, &SU2] {
            assert_eq!(definition.thresholds, SOLVER_THRESHOLDS);
            assert_eq!(profile_definition(definition.profile), definition);
        }
        assert_eq!(SOLVER_THRESHOLDS.cell_determinant, 0.001);
        assert_eq!(SOLVER_THRESHOLDS.interpolation_weight, 0.05);
        assert_eq!(SOLVER_THRESHOLDS.skewness, 4.0);
        assert_eq!(SOLVER_THRESHOLDS.non_orthogonality_deg, 70.0);
        assert_eq!(SOLVER_THRESHOLDS.periodic_mismatch_m, 1e-9);
        // OpenFOAM v2412: -SMALL, sqr(SMALL), -planarCosAngle_ and the
        // checkGeometry arguments 0.01, 10 and 0.8.
        assert_eq!(SOLVER_THRESHOLDS.face_pyramid_volume_m3, -SMALL);
        assert_eq!(SOLVER_THRESHOLDS.face_tet_quality, SMALL * SMALL);
        assert_eq!(SOLVER_THRESHOLDS.concave_cell_cosine, -1e-6);
        assert_eq!(SOLVER_THRESHOLDS.volume_ratio, 0.01);
        assert_eq!(SOLVER_THRESHOLDS.face_concavity_deg, 10.0);
        assert_eq!(SOLVER_THRESHOLDS.face_flatness, 0.8);
        assert_eq!(OPENFOAM.role(Gate::CellDeterminant), Some(GateRole::Hard));
        assert_eq!(
            OPENFOAM.role(Gate::NonOrthogonality),
            Some(GateRole::Reported)
        );
        for gate in [
            Gate::FacePyramids,
            Gate::FaceTets,
            Gate::ConcaveCells,
            Gate::VolumeRatio,
        ] {
            assert_eq!(OPENFOAM.role(gate), Some(GateRole::Hard));
            assert_eq!(SU2.role(gate), None);
        }
        for gate in [Gate::FaceConcavity, Gate::FaceFlatness] {
            assert_eq!(OPENFOAM.role(gate), Some(GateRole::Reported));
            assert_eq!(SU2.role(gate), None);
        }
        assert_eq!(OPENFOAM.role(Gate::Su2QuadConvexity), None);
        assert_eq!(OPENFOAM.aspect_bound_determinant, Some(0.001));
        for gate in [
            Gate::CellDeterminant,
            Gate::InterpolationWeight,
            Gate::Skewness,
        ] {
            assert_eq!(SU2.role(gate), Some(GateRole::Reported));
        }
        for gate in [
            Gate::Su2QuadConvexity,
            Gate::Su2HexahedronPositive,
            Gate::Su2HexahedronUndistorted,
            Gate::PeriodicMismatch,
            Gate::ClosedCells,
            Gate::ConnectedRegions,
            Gate::AmiCoverage,
            Gate::PatchOwnership,
        ] {
            assert_eq!(SU2.role(gate), Some(GateRole::Hard));
        }
        assert_eq!(SU2.aspect_bound_determinant, None);
    }

    #[test]
    fn aspect_ratio_caps_follow_from_the_determinant_definition() {
        // determinant_aspect.json at the 0.001 threshold.
        let two = aspect_ratio_caps(2, 0.001).unwrap();
        assert_relative_eq!(two.interior, 87.431281546037, max_relative = 1e-12);
        assert_relative_eq!(two.wall_adjacent, 138.27356654654162, max_relative = 1e-12);
        let three = aspect_ratio_caps(3, 0.001).unwrap();
        assert_relative_eq!(three.interior, 26.163490851585625, max_relative = 1e-12);
        assert_relative_eq!(three.wall_adjacent, 46.74197334981051, max_relative = 1e-12);
        let target = aspect_ratio_caps(2, 0.01).unwrap();
        assert_relative_eq!(target.interior, 26.246170450933526, max_relative = 1e-12);
        assert_relative_eq!(
            target.wall_adjacent,
            40.90220576310316,
            max_relative = 1e-12
        );
        assert!(aspect_ratio_caps(1, 0.001).is_err());

        // ARCHITECTURE.md §5.3 closed forms of the orthogonal-cell determinant.
        for ratio in [1.0, 3.5, 87.0, 400.0] {
            let interior = [(0, 1.0), (0, 1.0), (1, ratio), (1, ratio)];
            assert_relative_eq!(
                orthogonal_determinant(&interior, 2),
                8.0 * ratio * ratio / (1.0 + ratio).powi(4),
                max_relative = 1e-13
            );
            assert_relative_eq!(
                orthogonal_determinant(&interior[..3], 2),
                20.25 * ratio * ratio / (ratio + 2.0).powi(4),
                max_relative = 1e-13
            );
            let pancake = [
                (0, ratio),
                (0, ratio),
                (1, ratio),
                (1, ratio),
                (2, ratio * ratio),
                (2, ratio * ratio),
            ];
            assert_relative_eq!(
                orthogonal_determinant(&pancake, 3),
                729.0 * ratio * ratio / (2.0 + ratio).powi(6),
                max_relative = 1e-13
            );
            assert_relative_eq!(
                orthogonal_determinant(&pancake[..5], 3),
                15625.0 * ratio * ratio / (2.0 * (4.0 + ratio).powi(6)),
                max_relative = 1e-13
            );
        }
    }

    fn ls89_planned() -> PlannedWallSpacing {
        PlannedWallSpacing {
            first_layer_m: 2.0e-6,
            growth: 1.18,
            max_tangential_spacing_m: 0.15203 / 256.0,
            wall_perimeter_m: 0.15203,
            wall_intervals: 256,
        }
    }

    #[test]
    fn ls89_wall_spacing_needs_a_5_8_um_first_layer_or_737_intervals_under_openfoam() {
        let planned = ls89_planned();
        let openfoam = aspect_feasibility(QualityProfile::Openfoam, 2, &planned).unwrap();
        assert!(!openfoam.feasible);
        let bound = openfoam.bound.as_ref().unwrap();
        assert_relative_eq!(
            bound.wall_layer_bound_m,
            138.27356654654162 * 2.0e-6,
            max_relative = 1e-12
        );
        assert_relative_eq!(
            bound.interior_layer_bound_m,
            87.431281546037 * 1.18 * 2.0e-6,
            max_relative = 1e-12
        );
        assert_eq!(bound.bound_m, bound.interior_layer_bound_m);
        assert!(bound.margin_m < 0.0);
        assert!((bound.minimum_first_layer_m - 5.756e-6).abs() < 1e-9);
        assert_eq!(bound.minimum_wall_intervals, 737);
        assert_eq!(
            bound.recommendation,
            "first layer ≥ 5.8 µm or ≥ 737 intervals"
        );

        let error = require_feasible(QualityProfile::Openfoam, 2, &planned).unwrap_err();
        let message = error.to_string();
        assert!(matches!(error, QualityError::InfeasibleWallSpacing(_)));
        for expected in [
            "openfoam",
            "593.87 µm over 256 wall intervals",
            "206.34 µm",
            "smallest admissible first layer is 5.76 µm",
            "first layer ≥ 5.8 µm or ≥ 737 intervals",
        ] {
            assert!(message.contains(expected), "{message}");
        }

        let su2 = require_feasible(QualityProfile::Su2, 2, &planned).unwrap();
        assert!(su2.feasible);
        assert_eq!(su2.bound, None);

        let mut admissible = planned.clone();
        admissible.first_layer_m = 5.8e-6;
        assert!(require_feasible(QualityProfile::Openfoam, 2, &admissible).is_ok());
        let mut refined = planned.clone();
        refined.wall_intervals = 737;
        refined.max_tangential_spacing_m = 0.15203 / 737.0;
        assert!(require_feasible(QualityProfile::Openfoam, 2, &refined).is_ok());
        refined.wall_intervals = 736;
        refined.max_tangential_spacing_m = 0.15203 / 736.0;
        assert!(require_feasible(QualityProfile::Openfoam, 2, &refined).is_err());
    }

    #[test]
    fn three_dimensional_feasibility_uses_the_pancake_caps() {
        let planned = ls89_planned();
        let bound = aspect_feasibility(QualityProfile::Openfoam, 3, &planned)
            .unwrap()
            .bound
            .unwrap();
        assert_relative_eq!(
            bound.bound_m,
            (46.74197334981051_f64 * 2.0e-6).min(26.163490851585625 * 1.18 * 2.0e-6),
            max_relative = 1e-12
        );
        let mut bad = planned.clone();
        bad.growth = 0.9;
        assert!(matches!(
            aspect_feasibility(QualityProfile::Openfoam, 2, &bad),
            Err(QualityError::InvalidFeasibilityInput(_))
        ));
        assert!(aspect_feasibility(QualityProfile::Su2, 4, &planned).is_err());
    }

    #[test]
    fn convex_high_aspect_orthogonal_mesh_fails_openfoam_on_determinant_and_passes_su2() {
        let section = cartesian_section(6, 5, 1.0, 0.005);
        let openfoam = audit(&section, QualityProfile::Openfoam);
        assert_eq!(openfoam.profile, QualityProfile::Openfoam);
        assert_eq!(openfoam.verdict, QualityVerdict::Fail);
        assert_eq!(failing(&openfoam.hard_gates), vec![Gate::CellDeterminant]);
        let aspect = &openfoam.exact_openfoam.determinant_aspect;
        assert_eq!(aspect.cells_below_threshold, 20);
        assert_eq!(aspect.cells_below_threshold_as_orthogonal_box, 20);
        assert_relative_eq!(
            aspect.minimum_orthogonal_box.unwrap(),
            aspect.minimum.unwrap(),
            max_relative = 1e-12
        );
        assert_eq!(openfoam.wall, None);

        let su2 = audit(&section, QualityProfile::Su2);
        assert_eq!(su2.verdict, QualityVerdict::Pass);
        assert!(failing(&su2.hard_gates).is_empty());
        assert_eq!(
            su2.hard_gates
                .iter()
                .map(|gate| gate.gate)
                .collect::<Vec<_>>(),
            vec![
                Gate::NonpositiveGeometry,
                Gate::Su2QuadConvexity,
                Gate::PeriodicMismatch,
                Gate::ClosedCells,
                Gate::ConnectedRegions,
                Gate::PatchOwnership,
            ]
        );
        assert_eq!(failing(&su2.reported_gates), vec![Gate::CellDeterminant]);
        assert_eq!(su2.exact_openfoam, openfoam.exact_openfoam);
        assert_eq!(su2.failed_cells_by_block, BTreeMap::new());
    }

    #[test]
    fn non_convex_quad_fails_su2() {
        let mut section = cartesian_section(4, 4, 1.0, 1.0);
        section.points[5] = [1.9, 1.9];
        let su2 = audit(&section, QualityProfile::Su2);
        assert_eq!(su2.verdict, QualityVerdict::Fail);
        let convexity = su2
            .hard_gates
            .iter()
            .find(|gate| gate.gate == Gate::Su2QuadConvexity)
            .unwrap();
        assert!(!convexity.passed);
        assert_eq!(convexity.failed, 1);
        assert!(convexity.worst.unwrap() < 0.0);
        assert_eq!(su2.labels["failed_cells_by_block.passage"], vec![4]);
        assert_eq!(su2.failed_cells_by_block["passage"], SetRecord::of(&[4]));

        // The same dart in the one-cell-thick OpenFOAM view: a concave cell
        // whose two empty faces have a 77° reflex corner.
        let openfoam = audit(&section, QualityProfile::Openfoam);
        assert!(failing(&openfoam.hard_gates).contains(&Gate::ConcaveCells));
        let sets = &openfoam.exact_openfoam.labels;
        assert_eq!(sets["concaveCells"], vec![4]);
        assert_eq!(sets["concaveFaces"].len(), 2);
        assert_eq!(
            openfoam
                .reported_gates
                .iter()
                .map(|gate| gate.gate)
                .collect::<Vec<_>>(),
            vec![
                Gate::NonOrthogonality,
                Gate::FaceConcavity,
                Gate::FaceFlatness
            ]
        );
        assert!(openfoam.labels["failed_cells_by_block.passage"].contains(&4));
        let clean = audit(&cartesian_section(4, 4, 1.0, 1.0), QualityProfile::Openfoam);
        for gate in [
            Gate::FacePyramids,
            Gate::FaceTets,
            Gate::ConcaveCells,
            Gate::VolumeRatio,
        ] {
            assert!(
                clean
                    .hard_gates
                    .iter()
                    .any(|result| result.gate == gate && result.passed),
                "{gate:?}"
            );
        }
    }

    #[test]
    fn orthogonal_box_separates_aspect_ratio_from_shear() {
        let square = exact_metrics(&empty_prism(|point| point)).unwrap();
        assert_relative_eq!(
            square.orthogonal_box_determinant[&0].unwrap(),
            0.5,
            epsilon = 1e-14
        );
        let sheared = exact_metrics(&skewed_empty_prism()).unwrap();
        let actual = sheared.cell_determinant[0];
        let orthogonal = sheared.orthogonal_box_determinant[&0].unwrap();
        let side = 1.09_f64.sqrt();
        assert_relative_eq!(
            orthogonal,
            8.0 * side * side / (1.0 + side).powi(4),
            max_relative = 1e-13
        );
        assert!(actual < orthogonal);
        assert_eq!(
            exact_metrics(&degenerate_mesh())
                .unwrap()
                .orthogonal_box_determinant[&0],
            None
        );
    }

    #[test]
    fn su2_distortion_flags_folded_but_not_wholly_inverted_hexahedra() {
        let mut points = vec![
            Point3::new(0.0, 0.0, 0.0),
            Point3::new(1.0, 0.0, 0.0),
            Point3::new(1.0, 1.0, 0.0),
            Point3::new(0.0, 1.0, 0.0),
            Point3::new(0.0, 0.0, 1.0),
            Point3::new(1.0, 0.0, 1.0),
            Point3::new(1.0, 1.0, 1.0),
            Point3::new(0.0, 1.0, 1.0),
        ];
        let valid = [0, 1, 2, 3, 4, 5, 6, 7];
        let inverted = [0, 3, 2, 1, 4, 7, 6, 5];
        assert!(
            su2_distorted_hexahedra(&points, &[valid, inverted])
                .unwrap()
                .is_empty()
        );
        points.push(Point3::new(1.0, 0.0, -1.0));
        let folded = [0, 1, 2, 3, 4, 8, 6, 7];
        assert_eq!(
            su2_distorted_hexahedra(&points, &[valid, folded, inverted]).unwrap(),
            vec![1]
        );
        assert!(su2_distorted_hexahedra(&points, &[[0, 1, 2, 3, 4, 5, 6, 99]]).is_err());
    }

    fn cube_cells(cells: usize) -> PolyMesh {
        const FACES: [[usize; 4]; 6] = [
            [0, 3, 2, 1],
            [4, 5, 6, 7],
            [0, 1, 5, 4],
            [1, 2, 6, 5],
            [2, 3, 7, 6],
            [3, 0, 4, 7],
        ];
        let mut points = Vec::new();
        let mut faces = Vec::new();
        let mut owner = Vec::new();
        for cell in 0..cells {
            let x = 2.0 * cell as f64;
            let base = points.len();
            for z in [0.0, 1.0] {
                for (dx, dy) in [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)] {
                    points.push(Point3::new(x + dx, dy, z));
                }
            }
            for face in FACES {
                faces.push(face.map(|vertex| base + vertex).to_vec());
                owner.push(cell);
            }
        }
        let count = faces.len();
        PolyMesh::from_lists(
            points,
            &faces,
            &owner,
            &[],
            vec![patch("walls", "wall", 0, count)],
            BTreeMap::new(),
        )
    }

    #[test]
    fn closure_and_region_rows_detect_open_and_split_meshes() {
        let closed =
            audit_poly_mesh(&cube_cells(1), QualityProfile::Su2, &DEFAULT_TARGETS).unwrap();
        assert!(failing(&closed.hard_gates).is_empty());
        assert_eq!(
            poly_mesh_hexahedra(&cube_cells(1)).unwrap(),
            vec![[1, 2, 3, 0, 5, 6, 7, 4]]
        );

        let split =
            audit_poly_mesh(&cube_cells(2), QualityProfile::Openfoam, &DEFAULT_TARGETS).unwrap();
        assert_eq!(split.topology.regions, 2);
        assert_eq!(split.topology.interface_components, 2);
        assert!(failing(&split.hard_gates).contains(&Gate::ConnectedRegions));

        let mut open = edited(&cube_cells(1), |faces, owner, _| {
            faces.pop();
            owner.pop();
        });
        open.patches[0].n_faces = 5;
        let report = audit_poly_mesh(&open, QualityProfile::Openfoam, &DEFAULT_TARGETS).unwrap();
        assert_eq!(report.topology.open_cells, 1);
        assert!(failing(&report.hard_gates).contains(&Gate::ClosedCells));
        assert!(matches!(
            audit_poly_mesh(&open, QualityProfile::Su2, &DEFAULT_TARGETS),
            Err(QualityError::NotHexahedron { cell: 0 })
        ));
    }

    #[test]
    fn synthetic_section_records_profile_wall_spacing_and_d32() {
        for profile in [QualityProfile::Su2, QualityProfile::Openfoam] {
            let section = synthetic_section(profile);
            let (poly, _) = opengrid_io::HexMesh::from_section(&section)
                .unwrap()
                .poly_mesh()
                .unwrap();
            let report = audit_section(&section, &poly, profile).unwrap();
            assert_ne!(report.verdict, QualityVerdict::Fail, "{profile}");
            let wall = report.wall.as_ref().unwrap();
            assert_eq!(wall.wall_faces, section.counts.wall_nodes);
            assert!(wall.first_layer_height_m.minimum > 0.0);
            let planned = wall.tangential_spacing_m.maximum;
            match profile {
                QualityProfile::Su2 => assert_eq!(report.d32, None),
                QualityProfile::Openfoam => {
                    let d32 = report.d32.unwrap();
                    assert_eq!(Some(d32), section.d32);
                    assert_eq!(d32.planned_max_wall_spacing_m, planned);
                    assert!(d32.feasible && d32.margin_m > 0.0);
                    // S-foam: the first layer is 1.25 times the smallest admissible one.
                    assert!((d32.first_layer_m / d32.min_first_layer_m - 1.25).abs() < 1e-12);
                }
            }
            let hexes = poly_mesh_hexahedra(&poly).unwrap();
            assert!(
                su2_distorted_hexahedra(&poly.points, &hexes)
                    .unwrap()
                    .is_empty()
            );
            assert!(
                hex_volumes(&poly.points, &hexes)
                    .unwrap()
                    .iter()
                    .all(|volume| *volume > 0.0)
            );
        }
    }

    /// Every field of a report, floats by their bits (NaN equal to itself, -0 apart from 0).
    fn fingerprint(report: &QualityReport) -> String {
        let bits = |value: Option<f64>| value.map(f64::to_bits);
        let summary = |s: &MetricSummary| {
            format!(
                "{:x} {:x} {:?} {:?} {} {} {}",
                s.threshold.to_bits(),
                s.target.to_bits(),
                bits(s.minimum),
                bits(s.maximum),
                s.count_failed,
                s.count_notes,
                s.failed_set_sha256
            )
        };
        let aspect = &report.determinant_aspect;
        format!(
            "{:?}\n{}\n{}\n{}\n{}\n{}\n{}\n{}\n{}\n{}\n{}\n{}\n{:?} {:?} {:?} {} {} {} {:?}\n{:?}\n{:?}",
            report.verdict,
            summary(&report.cell_determinant),
            summary(&report.interpolation_weight),
            summary(&report.skewness),
            summary(&report.non_orthogonality),
            summary(&report.non_orthogonality_errors),
            summary(&report.face_pyramids),
            summary(&report.face_tets),
            summary(&report.concave_cells),
            summary(&report.volume_ratio),
            summary(&report.face_concavity),
            summary(&report.face_flatness),
            aspect.minimum_cell,
            bits(aspect.minimum),
            bits(aspect.minimum_orthogonal_box),
            aspect.cells_below_threshold,
            aspect.cells_below_threshold_as_orthogonal_box,
            aspect.below_threshold_as_orthogonal_box_sha256,
            aspect.below_threshold_as_orthogonal_box,
            report.failed_sets,
            report.labels
        )
    }

    /// The streamed audit gives the full-row audit's report (every failed set, extreme, count and
    /// label hash), open cells, regions and worst faces and cells bit for bit, in the 32-bit and
    /// the 64-bit layout, under both profiles and two target sets, on the agreement fixtures, the
    /// synthetic section and degenerate, inside-out, warped, open, split and overflowing meshes.
    #[test]
    fn the_streamed_audit_equals_the_full_row_audit_bit_for_bit() {
        let root = fixture_root();
        let mut meshes = vec![
            order_097(),
            read_poly_mesh(root.join("order-004-2d-determinant/constant/polyMesh")).unwrap(),
        ];
        let mut cases = fs::read_dir(root.join("order-038-oracle"))
            .unwrap()
            .map(|entry| entry.unwrap().path())
            .collect::<Vec<_>>();
        cases.sort();
        for case in cases {
            meshes.push(read_poly_mesh(case.join("constant/polyMesh")).unwrap());
        }
        let section = synthetic_section(QualityProfile::Su2);
        meshes.push(
            opengrid_io::HexMesh::from_section(&section)
                .unwrap()
                .poly_mesh()
                .unwrap()
                .0,
        );
        let mut state = 0x9e37_79b9_7f4a_7c15_u64;
        let mut jitter = move || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            (state >> 11) as f64 / (1_u64 << 53) as f64 - 0.5
        };
        let offsets = (0..7 * 6 * 5)
            .map(|_| Point3::new(jitter(), jitter(), jitter()) * 1.4)
            .collect::<Vec<_>>();
        meshes.push(lattice([6, 5, 4], |i, j, k| {
            let interior = i > 0 && i < 6 && j > 0 && j < 5 && k > 0 && k < 4;
            let offset = if interior {
                offsets[(i * 6 + j) * 5 + k]
            } else {
                Point3::ZERO
            };
            Point3::new(i as f64, j as f64, k as f64) + offset
        }));
        meshes.push(lattice([3, 2, 2], |i, j, k| {
            Point3::new(i as f64, j as f64, k as f64) * 1e155
        }));
        meshes.extend([
            unit_lattice([3, 2, 2]),
            degenerate_mesh(),
            empty_prism(|point| point),
            skewed_empty_prism(),
            edited(&empty_prism(|point| point), |faces, _, _| {
                faces.iter_mut().for_each(|face| face.reverse())
            }),
            dart_cell(0.6),
            saddle_cells(0.3),
            cube_cells(2),
            edited(&cube_cells(1), |faces, owner, _| {
                faces.pop();
                owner.pop();
            }),
        ]);
        if let Some(open) = meshes.last_mut() {
            open.patches[0].n_faces = 5;
        }
        let strict = QualityTargets {
            max_non_orthogonality_deg: 40.0,
            max_skewness: 0.5,
            min_determinant: 0.5,
            min_weight: 0.45,
            ..DEFAULT_TARGETS
        };
        let mut compared = 0;
        for mesh in &meshes {
            let metrics = exact_metrics(mesh).unwrap();
            for profile in [QualityProfile::Openfoam, QualityProfile::Su2] {
                let thresholds = profile_definition(profile).thresholds;
                for targets in [&DEFAULT_TARGETS, &strict] {
                    let expected = metrics.report(profile, targets);
                    let open = metrics
                        .cell_openness
                        .iter()
                        .enumerate()
                        .filter_map(|(cell, value)| {
                            (*value > thresholds.cell_openness).then_some(cell)
                        })
                        .collect::<Vec<_>>();
                    let first_minimum_of = |values: &[f64]| {
                        values
                            .iter()
                            .enumerate()
                            .min_by(|left, right| left.1.total_cmp(right.1))
                            .map(|(label, _)| label)
                    };
                    let wide = PolyMesh {
                        connectivity: mesh.connectivity.widened(),
                        ..mesh.clone()
                    };
                    for layout in [mesh, &wide] {
                        let streamed = exact_audit(layout, profile, targets).unwrap();
                        assert_eq!(fingerprint(&streamed.report), fingerprint(&expected));
                        assert_eq!(streamed.open_cells, open);
                        assert_eq!(
                            streamed.maximum_openness.to_bits(),
                            metrics
                                .cell_openness
                                .iter()
                                .copied()
                                .fold(0.0, f64::max)
                                .to_bits()
                        );
                        assert_eq!(streamed.regions, metrics.regions);
                        assert_eq!(
                            streamed.largest_angle_face.map(|(face, cosine)| (
                                face,
                                cosine.to_bits(),
                                non_orthogonality_deg(cosine).to_bits()
                            )),
                            largest_angle(&metrics.non_orthogonality_cosine).map(
                                |(face, angle)| (
                                    face,
                                    metrics.non_orthogonality_cosine[face].to_bits(),
                                    angle.to_bits()
                                )
                            )
                        );
                        assert_eq!(
                            streamed.faces_above_target_angle,
                            faces_above_angle(
                                &metrics.non_orthogonality_cosine,
                                targets.max_non_orthogonality_deg
                            )
                        );
                        assert_eq!(
                            streamed.minimum_determinant_cell,
                            first_minimum_of(&metrics.cell_determinant)
                        );
                        assert_eq!(
                            streamed.minimum_weight_face,
                            first_minimum_of(&metrics.interpolation_weight)
                        );
                        compared += 1;
                    }
                }
            }
        }
        assert_eq!(compared, meshes.len() * 8);
        let overflowing = exact_metrics(&meshes[meshes.len() - 10]).unwrap();
        assert!(
            overflowing
                .non_orthogonality_cosine
                .iter()
                .any(|cosine| cosine.is_nan())
        );
    }
}
