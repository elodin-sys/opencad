//! Physical-wall geometry that is independent of a solver's face checks: polygon corner angles,
//! moving-wall ownership and authoritative facet sagitta relative to the as-built first cell.

use std::collections::BTreeMap;

use opengrid_geom::Point3;
use opengrid_io::PolyMesh;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::profile::Gate;
use crate::{GateResult, ROOT_V_SMALL};

/// Inclusive maximum interior corner angle of a moving physical-wall face (reported, ARCHITECTURE.md §5.3).
pub const MOVING_WALL_CORNER_ANGLE_LIMIT_DEG: f64 = 150.0;

/// Inclusive minimum, over every first cell on a moving physical wall, of the cell's shortest edge
/// over its as-built wall-normal height. Midway in log terms between the Stage 35 rotor that goes
/// cold under node-centred solvers (0.0340) and its 3 µm first-layer rebuild that does not
/// (0.0402), the lowest of the rows that start (ARCHITECTURE.md §5.3).
pub const MOVING_WALL_SHORT_EDGE_RATIO_MIN: f64 = 0.037;

/// The twelve edges of a VTK hexahedron.
const HEX_EDGES: [(usize, usize); 12] = [
    (0, 1),
    (1, 2),
    (2, 3),
    (3, 0),
    (4, 5),
    (5, 6),
    (6, 7),
    (7, 4),
    (0, 4),
    (1, 5),
    (2, 6),
    (3, 7),
];

/// The first cell at which a physical-wall patch reaches its smallest short-edge ratio.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WallShortEdgeSite {
    /// Global polyMesh face label of the wall face.
    pub face: usize,
    /// Face offset within the named patch.
    pub patch_face: usize,
    /// The wall face's owner cell.
    pub cell: usize,
    pub shortest_edge_m: f64,
    pub first_cell_height_m: f64,
    pub face_centre_m: Point3,
}

/// Smallest (shortest cell edge / first-cell height) over one physical wall patch's first cells.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WallPatchShortEdge {
    pub patch: String,
    pub faces: usize,
    /// As [`WallPatchCornerAngle::moving`].
    pub moving: Option<bool>,
    pub minimum_ratio: Option<f64>,
    pub worst: Option<WallShortEdgeSite>,
    /// Explicit when the minimum cannot be evaluated.
    pub unavailable_reason: Option<String>,
}

/// One patch/site selected from the per-patch short-edge inventory.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WorstWallShortEdge {
    pub patch: String,
    pub ratio: f64,
    pub site: WallShortEdgeSite,
}

/// Shortest-edge to first-cell-height ratios of every `wall` patch's first cells.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WallShortEdgeReport {
    pub moving_minimum_ratio: f64,
    pub patches: Vec<WallPatchShortEdge>,
    pub worst_moving: Option<WorstWallShortEdge>,
}

/// The corner at which a physical-wall patch reaches its largest interior face angle.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WallCornerLocation {
    /// Global polyMesh face label.
    pub face: usize,
    /// Face offset within the named patch.
    pub patch_face: usize,
    /// Corner offset within the ordered polygon.
    pub corner: usize,
    pub point: usize,
    pub location_m: Point3,
    pub face_centre_m: Point3,
}

/// Largest geometric interior corner angle on one physical wall patch.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WallPatchCornerAngle {
    pub patch: String,
    pub faces: usize,
    /// `Some(true)` / `Some(false)` only when sealed row/spec ownership (or the section's
    /// stationary ownership) is available. Generic imported meshes leave this `None`.
    pub moving: Option<bool>,
    pub maximum_deg: Option<f64>,
    pub worst: Option<WallCornerLocation>,
    /// Explicit when a complete maximum cannot be evaluated.
    pub unavailable_reason: Option<String>,
}

/// One patch/site selected from the per-patch corner-angle inventory.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WorstWallCorner {
    pub patch: String,
    pub moving: Option<bool>,
    pub angle_deg: f64,
    pub site: WallCornerLocation,
}

/// Geometric interior corner angles of every `wall` patch.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WallCornerAngleReport {
    pub moving_limit_deg: f64,
    pub patches: Vec<WallPatchCornerAngle>,
    pub worst_overall: Option<WorstWallCorner>,
    pub worst_moving: Option<WorstWallCorner>,
}

/// Authority behind a reported facet sagitta/source deviation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum FacetSagittaBasis {
    /// A blade face centre projected onto the sealed blade surface.
    SealedBladeSurfaceProjection,
    /// Radial face-centre deviation from the sealed endwall or blade-end stream surface.
    SealedSurfaceOfRevolution,
    /// Straight-face displacement from the canonical planar source at equal arclength.
    CanonicalPlanarPolylineAtEqualArclength,
}

/// Authoritative maximum facet sagitta divided by an actual, as-built first-cell height.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FacetSagittaRatio {
    pub patch: String,
    pub sagitta_basis: Option<FacetSagittaBasis>,
    /// Numerator: authoritative maximum chordal/source deviation on the patch.
    pub sagitta_m: Option<f64>,
    /// Denominator: the smallest actual wall-normal height among the patch's first cells.
    pub actual_first_cell_height_m: Option<f64>,
    pub ratio: Option<f64>,
    /// Global face and centre carrying the denominator, where the 3-D cell geometry is available.
    pub first_cell_height_face: Option<usize>,
    pub first_cell_height_location_m: Option<Point3>,
    /// Explicit whenever numerator, denominator or ratio is unavailable.
    pub unavailable_reason: Option<String>,
}

/// Per-patch facet-sagitta ratios and the largest available ratio.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FacetSagittaReport {
    pub patches: Vec<FacetSagittaRatio>,
    pub worst_overall: Option<FacetSagittaRatio>,
    /// Explicit when no patch has an available ratio.
    pub unavailable_reason: Option<String>,
}

#[derive(Debug, Clone)]
pub(crate) struct ActualFirstCellHeight {
    value_m: Option<f64>,
    face: Option<usize>,
    location_m: Option<Point3>,
    unavailable_reason: Option<String>,
}

impl ActualFirstCellHeight {
    pub(crate) fn reported(value_m: f64) -> Self {
        if value_m.is_finite() && value_m > 0.0 {
            Self {
                value_m: Some(value_m),
                face: None,
                location_m: None,
                unavailable_reason: None,
            }
        } else {
            Self {
                value_m: None,
                face: None,
                location_m: None,
                unavailable_reason: Some(
                    "the measured actual first-cell height is not finite and positive".to_string(),
                ),
            }
        }
    }

    fn unavailable(reason: impl Into<String>) -> Self {
        Self {
            value_m: None,
            face: None,
            location_m: None,
            unavailable_reason: Some(reason.into()),
        }
    }
}

/// Largest polygon interior angle on each physical wall patch. Motion is supplied by the owning
/// audit: native rows derive it from their sealed row/spec metadata, while sections are stationary.
pub fn wall_corner_angles(
    mesh: &PolyMesh,
    mut motion: impl FnMut(&str) -> Option<bool>,
) -> WallCornerAngleReport {
    let mut patches = Vec::new();
    for patch in mesh
        .patches
        .iter()
        .filter(|patch| patch.patch_type == "wall")
    {
        let mut worst: Option<(f64, WallCornerLocation)> = None;
        let mut degenerate = 0_usize;
        for patch_face in 0..patch.n_faces {
            let face = patch.start_face + patch_face;
            let vertices = mesh.face(face);
            let face_centre_m = vertices
                .iter()
                .map(|point| mesh.points[point])
                .fold(Point3::ZERO, |sum, point| sum + point)
                / vertices.len() as f64;
            for corner in 0..vertices.len() {
                let point = vertices.get(corner);
                let current = mesh.points[point];
                let incoming = mesh.points
                    [vertices.get((corner + vertices.len() - 1) % vertices.len())]
                    - current;
                let outgoing = mesh.points[vertices.get((corner + 1) % vertices.len())] - current;
                let scale = incoming.norm() * outgoing.norm();
                if !scale.is_finite() || scale <= ROOT_V_SMALL {
                    degenerate += 1;
                    continue;
                }
                let angle = incoming
                    .cross(outgoing)
                    .norm()
                    .atan2(incoming.dot(outgoing))
                    .to_degrees();
                let location = WallCornerLocation {
                    face,
                    patch_face,
                    corner,
                    point,
                    location_m: current,
                    face_centre_m,
                };
                if worst.as_ref().is_none_or(|(value, _)| angle > *value) {
                    worst = Some((angle, location));
                }
            }
        }
        let unavailable_reason = if patch.n_faces == 0 {
            Some("the physical wall patch has no faces".to_string())
        } else if degenerate != 0 {
            Some(format!(
                "{degenerate} wall-face corners have a zero-length or non-finite edge"
            ))
        } else if worst.is_none() {
            Some("the physical wall patch has no evaluable corners".to_string())
        } else {
            None
        };
        let (maximum_deg, worst) = if unavailable_reason.is_none() {
            worst
                .map(|(angle, site)| (Some(angle), Some(site)))
                .unwrap_or((None, None))
        } else {
            (None, None)
        };
        patches.push(WallPatchCornerAngle {
            patch: patch.name.clone(),
            faces: patch.n_faces,
            moving: motion(&patch.name),
            maximum_deg,
            worst,
            unavailable_reason,
        });
    }
    let select = |moving_only: bool| {
        patches
            .iter()
            .filter(|patch| !moving_only || patch.moving == Some(true))
            .filter_map(|patch| {
                Some(WorstWallCorner {
                    patch: patch.patch.clone(),
                    moving: patch.moving,
                    angle_deg: patch.maximum_deg?,
                    site: patch.worst.clone()?,
                })
            })
            .max_by(|left, right| left.angle_deg.total_cmp(&right.angle_deg))
    };
    WallCornerAngleReport {
        moving_limit_deg: MOVING_WALL_CORNER_ANGLE_LIMIT_DEG,
        worst_overall: select(false),
        worst_moving: select(true),
        patches,
    }
}

/// Hard moving-wall angle gate. Stationary and unknown-ownership patches remain in the report but
/// never enter this gate. An unevaluable known moving patch fails closed.
pub fn moving_wall_corner_gate(report: &WallCornerAngleReport) -> GateResult {
    let moving = report
        .patches
        .iter()
        .filter(|patch| patch.moving == Some(true))
        .collect::<Vec<_>>();
    let failed = moving
        .iter()
        .filter(|patch| {
            patch
                .maximum_deg
                .is_none_or(|angle| angle > report.moving_limit_deg)
        })
        .count();
    GateResult {
        gate: Gate::MovingWallCornerAngle,
        passed: failed == 0,
        failed,
        worst: moving
            .iter()
            .filter_map(|patch| patch.maximum_deg)
            .max_by(f64::total_cmp),
        threshold: Some(report.moving_limit_deg),
        failed_sha256: None,
    }
}

/// Smallest (shortest edge / as-built first-cell height) over the first cells of every physical
/// wall patch, the height as [`actual_first_cell_heights`] measures it. Motion as in
/// [`wall_corner_angles`].
pub fn wall_short_edge_ratios(
    mesh: &PolyMesh,
    cells: &[[usize; 8]],
    mut motion: impl FnMut(&str) -> Option<bool>,
) -> WallShortEdgeReport {
    let mut patches = Vec::new();
    for patch in mesh
        .patches
        .iter()
        .filter(|patch| patch.patch_type == "wall")
    {
        let mut worst: Option<(f64, WallShortEdgeSite)> = None;
        let mut unavailable_reason =
            (patch.n_faces == 0).then(|| "the physical wall patch has no faces".to_string());
        for patch_face in 0..patch.n_faces {
            let face = patch.start_face + patch_face;
            let (height, centre) = match first_cell_height(mesh, cells, face) {
                Ok(measured) => measured,
                Err(reason) => {
                    unavailable_reason = Some(reason);
                    break;
                }
            };
            let cell = mesh.owner(face);
            let shortest = HEX_EDGES
                .iter()
                .map(|(a, b)| (mesh.points[cells[cell][*a]] - mesh.points[cells[cell][*b]]).norm())
                .fold(f64::INFINITY, f64::min);
            let ratio = shortest / height;
            if !ratio.is_finite() {
                unavailable_reason = Some(format!(
                    "wall face {face}'s first cell has a non-finite short-edge ratio"
                ));
                break;
            }
            if worst.as_ref().is_none_or(|(value, _)| ratio < *value) {
                worst = Some((
                    ratio,
                    WallShortEdgeSite {
                        face,
                        patch_face,
                        cell,
                        shortest_edge_m: shortest,
                        first_cell_height_m: height,
                        face_centre_m: centre,
                    },
                ));
            }
        }
        let (minimum_ratio, worst) = match (&unavailable_reason, worst) {
            (None, Some((ratio, site))) => (Some(ratio), Some(site)),
            _ => (None, None),
        };
        patches.push(WallPatchShortEdge {
            patch: patch.name.clone(),
            faces: patch.n_faces,
            moving: motion(&patch.name),
            minimum_ratio,
            worst,
            unavailable_reason,
        });
    }
    let worst_moving = patches
        .iter()
        .filter(|patch| patch.moving == Some(true))
        .filter_map(|patch| {
            Some(WorstWallShortEdge {
                patch: patch.patch.clone(),
                ratio: patch.minimum_ratio?,
                site: patch.worst.clone()?,
            })
        })
        .min_by(|left, right| left.ratio.total_cmp(&right.ratio));
    WallShortEdgeReport {
        moving_minimum_ratio: MOVING_WALL_SHORT_EDGE_RATIO_MIN,
        patches,
        worst_moving,
    }
}

/// Moving-wall short-edge gate: every first cell on a moving patch at or above the minimum ratio.
/// Stationary and unknown-ownership patches are reported only; an unevaluable moving patch fails.
pub fn moving_wall_short_edge_gate(report: &WallShortEdgeReport) -> GateResult {
    let moving = report
        .patches
        .iter()
        .filter(|patch| patch.moving == Some(true))
        .collect::<Vec<_>>();
    let failed = moving
        .iter()
        .filter(|patch| {
            patch
                .minimum_ratio
                .is_none_or(|ratio| ratio < report.moving_minimum_ratio)
        })
        .count();
    GateResult {
        gate: Gate::MovingWallShortEdge,
        passed: failed == 0,
        failed,
        worst: moving
            .iter()
            .filter_map(|patch| patch.minimum_ratio)
            .min_by(f64::total_cmp),
        threshold: Some(report.moving_minimum_ratio),
        failed_sha256: None,
    }
}

/// As-built wall-normal height of a wall face's owner hexahedron: the mean normal distance of its
/// four vertices opposite the face from the face's area plane; with the face centre.
fn first_cell_height(
    mesh: &PolyMesh,
    cells: &[[usize; 8]],
    face: usize,
) -> Result<(f64, Point3), String> {
    let labels = mesh.face(face).iter().collect::<Vec<_>>();
    let Some(cell) = cells.get(mesh.owner(face)) else {
        return Err(format!("wall face {face} has no owner hexahedron"));
    };
    let opposite = cell
        .iter()
        .copied()
        .filter(|point| !labels.contains(point))
        .collect::<Vec<_>>();
    if labels.len() != 4 || opposite.len() != 4 {
        return Err(format!(
            "wall face {face} is not one face of an eight-node first cell"
        ));
    }
    let (centre, area, _) = crate::exact::face_centre_and_area(&mesh.points, &labels);
    let magnitude = area.norm();
    if !magnitude.is_finite() || magnitude <= ROOT_V_SMALL {
        return Err(format!("wall face {face} has zero or non-finite area"));
    }
    let normal = area / magnitude;
    let height = opposite
        .iter()
        .map(|point| (mesh.points[*point] - centre).dot(normal).abs())
        .sum::<f64>()
        / opposite.len() as f64;
    if !height.is_finite() || height <= 0.0 {
        return Err(format!(
            "wall face {face} has a nonpositive or non-finite actual first-cell height"
        ));
    }
    Ok((height, centre))
}

/// Smallest as-built wall-normal first-cell height on every physical wall patch. For each face,
/// this is the mean normal distance of the owner's four vertices opposite the wall face from that
/// face's area plane. No planned spacing is consulted.
pub(crate) fn actual_first_cell_heights(
    mesh: &PolyMesh,
    cells: &[[usize; 8]],
) -> BTreeMap<String, ActualFirstCellHeight> {
    let mut result = BTreeMap::new();
    for patch in mesh
        .patches
        .iter()
        .filter(|patch| patch.patch_type == "wall")
    {
        if patch.n_faces == 0 {
            result.insert(
                patch.name.clone(),
                ActualFirstCellHeight::unavailable("the physical wall patch has no faces"),
            );
            continue;
        }
        let mut minimum: Option<(f64, usize, Point3)> = None;
        let mut unavailable = None;
        for face in patch.start_face..patch.start_face + patch.n_faces {
            let (height, centre) = match first_cell_height(mesh, cells, face) {
                Ok(measured) => measured,
                Err(reason) => {
                    unavailable = Some(reason);
                    break;
                }
            };
            if minimum.as_ref().is_none_or(|(value, _, _)| height < *value) {
                minimum = Some((height, face, centre));
            }
        }
        let measured = match (unavailable, minimum) {
            (Some(reason), _) => ActualFirstCellHeight::unavailable(reason),
            (None, Some((value_m, face, location_m))) => ActualFirstCellHeight {
                value_m: Some(value_m),
                face: Some(face),
                location_m: Some(location_m),
                unavailable_reason: None,
            },
            (None, None) => {
                ActualFirstCellHeight::unavailable("the patch has no measurable first cells")
            }
        };
        result.insert(patch.name.clone(), measured);
    }
    result
}

/// Build the per-patch and worst-overall ratio report from authoritative sagitta maxima and
/// measured actual first-cell heights.
pub(crate) fn facet_sagitta_report(
    corners: &WallCornerAngleReport,
    sagittas: &BTreeMap<String, (f64, FacetSagittaBasis)>,
    heights: &BTreeMap<String, ActualFirstCellHeight>,
    missing_sagitta: impl Fn(&str) -> String,
) -> FacetSagittaReport {
    let patches = corners
        .patches
        .iter()
        .map(|patch| {
            let sagitta = sagittas.get(&patch.patch).copied();
            let height = heights.get(&patch.patch);
            let mut reasons = Vec::new();
            let (sagitta_m, sagitta_basis) = match sagitta {
                Some((value, basis)) if value.is_finite() && value >= 0.0 => {
                    (Some(value), Some(basis))
                }
                Some(_) => {
                    reasons.push(
                        "the authoritative facet sagitta is negative or non-finite".to_string(),
                    );
                    (None, None)
                }
                None => {
                    reasons.push(missing_sagitta(&patch.patch));
                    (None, None)
                }
            };
            let actual_first_cell_height_m = height.and_then(|height| height.value_m);
            if let Some(reason) = height.and_then(|height| height.unavailable_reason.clone()) {
                reasons.push(reason);
            } else if height.is_none() {
                reasons.push(
                    "the actual first-cell height is unavailable for this physical wall patch"
                        .to_string(),
                );
            }
            let ratio = sagitta_m
                .zip(actual_first_cell_height_m)
                .map(|(numerator, denominator)| numerator / denominator)
                .filter(|ratio| ratio.is_finite());
            if sagitta_m.is_some() && actual_first_cell_height_m.is_some() && ratio.is_none() {
                reasons.push("the sagitta/first-cell-height ratio is non-finite".to_string());
            }
            FacetSagittaRatio {
                patch: patch.patch.clone(),
                sagitta_basis,
                sagitta_m,
                actual_first_cell_height_m,
                ratio,
                first_cell_height_face: height.and_then(|height| height.face),
                first_cell_height_location_m: height.and_then(|height| height.location_m),
                unavailable_reason: (!reasons.is_empty()).then(|| reasons.join("; ")),
            }
        })
        .collect::<Vec<_>>();
    let worst_overall = patches
        .iter()
        .filter(|patch| patch.ratio.is_some())
        .cloned()
        .max_by(|left, right| {
            left.ratio
                .expect("filtered")
                .total_cmp(&right.ratio.expect("filtered"))
        });
    FacetSagittaReport {
        unavailable_reason: worst_overall.is_none().then(|| {
            "no physical wall patch has both an authoritative facet sagitta and an actual \
             first-cell height"
                .to_string()
        }),
        patches,
        worst_overall,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use opengrid_io::BoundaryPatch;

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

    /// One prism whose bottom parallelogram has corners `angle` and `180° - angle`.
    fn prism(angle: f64, height: f64) -> (PolyMesh, Vec<[usize; 8]>) {
        let theta = angle.to_radians();
        let side = Point3::new(theta.cos(), theta.sin(), 0.0);
        let bottom = [
            Point3::ZERO,
            Point3::new(1.0, 0.0, 0.0),
            Point3::new(1.0, 0.0, 0.0) + side,
            side,
        ];
        let top = bottom.map(|point| point + Point3::new(0.0, 0.0, height));
        let points = bottom.into_iter().chain(top).collect::<Vec<_>>();
        let faces = vec![
            vec![0, 3, 2, 1],
            vec![4, 5, 6, 7],
            vec![0, 1, 5, 4],
            vec![1, 2, 6, 5],
            vec![2, 3, 7, 6],
            vec![3, 0, 4, 7],
        ];
        let mesh = PolyMesh::from_lists(
            points,
            &faces,
            &[0; 6],
            &[],
            vec![patch("blade", "wall", 0, 1), patch("other", "patch", 1, 5)],
            BTreeMap::new(),
        );
        (mesh, vec![[0, 1, 2, 3, 4, 5, 6, 7]])
    }

    #[test]
    fn moving_angle_limit_is_inclusive_and_stationary_walls_are_only_reported() {
        for (angle, passed) in [(149.999, true), (150.0, true), (150.001, false)] {
            let (mesh, _) = prism(angle, 0.2);
            let report = wall_corner_angles(&mesh, |_| Some(true));
            let measured = report.patches[0].maximum_deg.unwrap();
            assert!((measured - angle).abs() < 1e-12, "{measured} != {angle}");
            assert_eq!(moving_wall_corner_gate(&report).passed, passed, "{angle}");
        }
        let (mesh, _) = prism(170.0, 0.2);
        let report = wall_corner_angles(&mesh, |_| Some(false));
        assert_eq!(report.patches[0].maximum_deg, Some(170.0));
        assert!(moving_wall_corner_gate(&report).passed);
        assert_eq!(moving_wall_corner_gate(&report).worst, None);
    }

    /// A box `lx` × `ly` × `height` whose bottom face is the `blade` wall.
    fn wall_box(lx: f64, ly: f64, height: f64) -> (PolyMesh, Vec<[usize; 8]>) {
        let bottom = [
            Point3::ZERO,
            Point3::new(lx, 0.0, 0.0),
            Point3::new(lx, ly, 0.0),
            Point3::new(0.0, ly, 0.0),
        ];
        let top = bottom.map(|point| point + Point3::new(0.0, 0.0, height));
        let points = bottom.into_iter().chain(top).collect::<Vec<_>>();
        let faces = vec![
            vec![0, 3, 2, 1],
            vec![4, 5, 6, 7],
            vec![0, 1, 5, 4],
            vec![1, 2, 6, 5],
            vec![2, 3, 7, 6],
            vec![3, 0, 4, 7],
        ];
        let mesh = PolyMesh::from_lists(
            points,
            &faces,
            &[0; 6],
            &[],
            vec![patch("blade", "wall", 0, 1), patch("other", "patch", 1, 5)],
            BTreeMap::new(),
        );
        (mesh, vec![[0, 1, 2, 3, 4, 5, 6, 7]])
    }

    #[test]
    fn a_first_cell_with_an_edge_far_below_its_height_fails_only_on_a_moving_wall() {
        // Stage 35's cold tip-LE cell is 0.034; its 3 µm first-layer rebuild, which starts, 0.040.
        for (ly, passed) in [
            (0.034, false),
            (0.03699, false),
            (0.037, true),
            (0.040, true),
        ] {
            let (mesh, cells) = wall_box(1.0, ly, 1.0);
            let report = wall_short_edge_ratios(&mesh, &cells, |_| Some(true));
            let measured = report.patches[0].minimum_ratio.unwrap();
            assert!((measured - ly).abs() < 1e-12, "{measured} != {ly}");
            let gate = moving_wall_short_edge_gate(&report);
            assert_eq!(gate.passed, passed, "{ly}");
            assert_eq!(gate.failed, usize::from(!passed));
            assert_eq!(report.worst_moving.as_ref().unwrap().site.cell, 0);
        }
        // The height, not the absolute edge, sets the ratio: a 0.5 edge on a 0.25-high cell passes.
        let (mesh, cells) = wall_box(1.0, 0.5, 0.25);
        let report = wall_short_edge_ratios(&mesh, &cells, |_| Some(true));
        assert!((report.patches[0].minimum_ratio.unwrap() - 1.0).abs() < 1e-12);
        let (mesh, cells) = wall_box(1.0, 0.01, 1.0);
        let report = wall_short_edge_ratios(&mesh, &cells, |_| Some(false));
        assert!(moving_wall_short_edge_gate(&report).passed);
        assert_eq!(report.worst_moving, None);
        // An unevaluable moving patch fails closed.
        let report = wall_short_edge_ratios(&mesh, &[], |_| Some(true));
        assert!(report.patches[0].unavailable_reason.is_some());
        assert!(!moving_wall_short_edge_gate(&report).passed);
    }

    #[test]
    fn ratio_uses_the_actual_prism_height_and_unavailability_is_explicit() {
        let (mesh, cells) = prism(120.0, 0.2);
        let corners = wall_corner_angles(&mesh, |_| Some(true));
        let heights = actual_first_cell_heights(&mesh, &cells);
        let sagittas = BTreeMap::from([(
            "blade".to_string(),
            (0.01, FacetSagittaBasis::SealedBladeSurfaceProjection),
        )]);
        let report = facet_sagitta_report(&corners, &sagittas, &heights, |_| "missing".into());
        let blade = &report.patches[0];
        assert!((blade.actual_first_cell_height_m.unwrap() - 0.2).abs() < 1e-15);
        assert!((blade.ratio.unwrap() - 0.05).abs() < 1e-15);
        assert_eq!(blade.unavailable_reason, None);
        assert_eq!(report.worst_overall.as_ref().unwrap().patch, "blade");

        let unavailable = facet_sagitta_report(&corners, &BTreeMap::new(), &heights, |_| {
            "not retained".into()
        });
        assert_eq!(unavailable.patches[0].sagitta_m, None);
        assert_eq!(
            unavailable.patches[0].unavailable_reason.as_deref(),
            Some("not retained")
        );
        assert!(unavailable.unavailable_reason.is_some());
    }
}
