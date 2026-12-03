//! The solver-exact OpenFOAM audit (`checkMesh -allGeometry`), streamed: the mesh geometry as the
//! pinned checkMesh computes it, every face and cell row evaluated in chunks by `mesh_checks`, and
//! each row folded as it is produced into the report's failed sets, extremes and counts and the
//! audits' worst faces and cells, so no row is ever held for the whole mesh.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::marker::PhantomData;

use opengrid_geom::Point3;
use opengrid_io::poly_mesh::PolyMeshError;
use opengrid_io::{BoundaryPatch, Label, PolyMesh, Topology, with_topology};
use opengrid_topo::QualityTargets;
use tracing::instrument;

use crate::mesh_checks::{self, FaceRow, FaceRowPlan, FaceRows};
use crate::profile::{ProfileThresholds, QualityProfile, SOLVER_THRESHOLDS, profile_definition};
use crate::sets::Worst;
use crate::{
    DeterminantAspect, MetricSummary, QualityError, QualityReport, QualityVerdict, ROOT_V_SMALL,
    SMALL, SetMember, SetRecord, V_SMALL, foam, label_sha256, mean, median, non_orthogonality_deg,
    orthogonal_determinant,
};

/// The report's cell sets; every other set holds faces.
pub(crate) const CELL_SETS: [&str; 2] = ["underdeterminedCells", "concaveCells"];

/// The value a member of set `name` reports for its tracking key (its row value, negated where
/// the largest is the worst), in the units of the set's metric summary: non-orthogonality in
/// degrees, its errors as the cosine, face concavity in degrees.
pub(crate) fn member_value(name: &str, key: f64) -> f64 {
    match name {
        "skewFaces" | "concaveCells" => -key,
        "nonOrthoFaces" => non_orthogonality_deg(key),
        "concaveFaces" => (-key).min(1.0).asin().to_degrees(),
        _ => key,
    }
}

/// The record of set `name`: its labels (ascending), their canonical hash and its worst members
/// as `(label, key)`, worst first.
pub(crate) fn set_record(
    name: &str,
    labels: &[usize],
    sha256: &str,
    worst: impl Iterator<Item = (usize, f64)>,
) -> SetRecord {
    SetRecord {
        count: labels.len(),
        sha256: sha256.to_string(),
        worst: worst
            .map(|(label, key)| SetMember {
                label,
                value: Some(member_value(name, key)),
                cells: Vec::new(),
            })
            .collect(),
    }
}

/// Face and cell geometry as the pinned checkMesh computes it (`makeFaceCentresAndAreas`,
/// `makeCellCentresAndVols`), the inputs of every row.
#[derive(Debug, Clone)]
pub(crate) struct Geometry<L> {
    pub(crate) face_centres: Vec<Point3>,
    pub(crate) face_areas: Vec<Point3>,
    /// `mag(faceAreas)`.
    pub(crate) face_area_magnitudes: Vec<f64>,
    /// The faces whose `face::areaNormal` differs from the mesh face area, in
    /// face order, with that area normal.
    pub(crate) area_normal_exceptions: Vec<(usize, Point3)>,
    pub(crate) cell_centres: Vec<Point3>,
    pub(crate) cell_volumes: Vec<f64>,
    /// `primitiveMesh::cells()`: each cell's owned faces, then its neighbour
    /// faces, each in face order; cell `c` spans `cell_starts[c]..cell_starts[c + 1]`.
    pub(crate) cell_starts: Vec<usize>,
    pub(crate) cell_face_labels: Vec<L>,
}

impl<L: Label> Geometry<L> {
    pub(crate) fn cell_faces(&self, cell: usize) -> &[L] {
        &self.cell_face_labels[self.cell_starts[cell]..self.cell_starts[cell + 1]]
    }

    pub(crate) fn cell_count(&self) -> usize {
        self.cell_starts.len() - 1
    }
}

/// `primitiveMeshTools::makeFaceCentresAndAreas` for one face: its centre,
/// its area vector and, for polygons, `face::areaNormal`.
pub(crate) fn face_centre_and_area<L: Label>(
    points: &[Point3],
    face: &[L],
) -> (Point3, Point3, Point3) {
    if let [a, b, c] = face {
        let (a, b, c) = (points[a.index()], points[b.index()], points[c.index()]);
        let area = foam::cross(b - a, c - a) * 0.5;
        return (((a + b) + c) * (1.0 / 3.0), area, area);
    }
    let mut estimate = points[face[0].index()];
    for point in &face[1..] {
        estimate += points[point.index()];
    }
    let estimate = estimate / face.len() as f64;
    let mut normal_sum = Point3::ZERO;
    let mut area_normal = Point3::ZERO;
    let mut centre_sum = Point3::ZERO;
    let mut magnitude_sum = 0.0;
    let mut add = |normal: Point3, magnitude: f64, current: Point3, following: Point3| {
        normal_sum += normal;
        area_normal = foam::fma_vector(0.5, normal, area_normal);
        centre_sum = foam::fma_vector(magnitude, (current + following) + estimate, centre_sum);
        magnitude_sum += magnitude;
    };
    // Two triangles' normals in lanes; the sums keep the vertex order.
    let count = face.len();
    let at = |index: usize| points[face[index].index()];
    let mut index = 0;
    while index + 1 < count {
        let current = foam::Point3x2::new(at(index), at(index + 1));
        let following =
            foam::Point3x2::new(at(index + 1), at(mesh_checks::fc_index(index + 1, count)));
        let normals = following
            .sub(current)
            .cross(foam::Point3x2::splat(estimate).sub(current));
        let magnitudes = normals.mag().lanes();
        let [first, second] = normals.lanes();
        let [current, following] = [current.lanes(), following.lanes()];
        add(first, magnitudes[0], current[0], following[0]);
        add(second, magnitudes[1], current[1], following[1]);
        index += 2;
    }
    if index < count {
        let current = at(index);
        let following = at(mesh_checks::fc_index(index, count));
        let normal = foam::cross(following - current, estimate - current);
        add(normal, foam::mag(normal), current, following);
    }
    if magnitude_sum < ROOT_V_SMALL {
        (estimate, Point3::ZERO, area_normal)
    } else {
        (
            (centre_sum * (1.0 / 3.0)) / magnitude_sum,
            normal_sum * 0.5,
            area_normal,
        )
    }
}

/// `face_centre_and_area` of two quads, one per lane.
pub(crate) fn quad_centres_and_areas<L: Label>(
    points: &[Point3],
    faces: [&[L]; 2],
) -> [(Point3, Point3, Point3); 2] {
    use foam::{F64x2, Point3x2};
    let corners: [Point3x2; 4] = std::array::from_fn(|corner| {
        Point3x2::new(
            points[faces[0][corner].index()],
            points[faces[1][corner].index()],
        )
    });
    let estimate = corners[0]
        .add(corners[1])
        .add(corners[2])
        .add(corners[3])
        .div(F64x2::splat(4.0));
    let zero = Point3x2::splat(Point3::ZERO);
    let (mut normal_sum, mut area_normal, mut centre_sum) = (zero, zero, zero);
    let mut magnitude_sum = F64x2::splat(0.0);
    for index in 0..4 {
        let (current, following) = (corners[index], corners[mesh_checks::fc_index(index, 4)]);
        let normal = following.sub(current).cross(estimate.sub(current));
        let magnitude = normal.mag();
        normal_sum = normal_sum.add(normal);
        area_normal = normal.mul_add(F64x2::splat(0.5), area_normal);
        centre_sum = current
            .add(following)
            .add(estimate)
            .mul_add(magnitude, centre_sum);
        magnitude_sum = magnitude_sum.add(magnitude);
    }
    let small = F64x2::splat(ROOT_V_SMALL);
    let centres = Point3x2::select_lt(
        magnitude_sum,
        small,
        estimate,
        centre_sum.scale(1.0 / 3.0).div(magnitude_sum),
    )
    .lanes();
    let areas = Point3x2::select_lt(magnitude_sum, small, zero, normal_sum.scale(0.5)).lanes();
    let area_normals = area_normal.lanes();
    [
        (centres[0], areas[0], area_normals[0]),
        (centres[1], areas[1], area_normals[1]),
    ]
}

pub(crate) fn same_bits(first: Point3, second: Point3) -> bool {
    first.x.to_bits() == second.x.to_bits()
        && first.y.to_bits() == second.y.to_bits()
        && first.z.to_bits() == second.z.to_bits()
}

/// The geometry of `topology` on `points`; `openness(value)` receives `cellClosedness`'s openness
/// of every cell in cell order.
pub(crate) fn geometry<L: Label>(
    points: &[Point3],
    topology: &Topology<L>,
    mut openness: impl FnMut(f64),
) -> Result<Geometry<L>, QualityError> {
    let faces = &topology.faces;
    let mut face_centres = Vec::with_capacity(faces.len());
    let mut face_areas = Vec::with_capacity(faces.len());
    let mut area_normal_exceptions = Vec::new();
    let mut record = |face_id: usize, (centre, area, area_normal): (Point3, Point3, Point3)| {
        if !same_bits(area, area_normal) {
            area_normal_exceptions.push((face_id, area_normal));
        }
        face_centres.push(centre);
        face_areas.push(area);
    };
    // Leading quads two at a time, one per lane.
    let leading_quads = (0..faces.len())
        .take_while(|face| faces.get(*face).len() == 4)
        .count()
        & !1;
    for pair in (0..leading_quads).step_by(2) {
        let [first, second] =
            quad_centres_and_areas(points, [faces.get(pair), faces.get(pair + 1)]);
        record(pair, first);
        record(pair + 1, second);
    }
    for face_id in leading_quads..faces.len() {
        let face = faces.get(face_id);
        if face.len() < 3 {
            return Err(QualityError::DegenerateFace {
                face: face_id,
                vertices: face.len(),
            });
        }
        record(face_id, face_centre_and_area(points, face));
    }
    let face_area_magnitudes = face_areas.iter().map(|area| foam::mag(*area)).collect();

    let cells = topology.cell_count();
    let mut cell_starts = vec![0; cells + 1];
    for cell in topology.owner.iter().chain(&topology.neighbour) {
        cell_starts[cell.index() + 1] += 1;
    }
    for cell in 0..cells {
        cell_starts[cell + 1] += cell_starts[cell];
    }
    let mut cursor = cell_starts[..cells].to_vec();
    let mut cell_face_labels = vec![L::default(); cell_starts[cells]];
    for cells_of_faces in [&topology.owner, &topology.neighbour] {
        for (face, cell) in cells_of_faces.iter().enumerate() {
            cell_face_labels[cursor[cell.index()]] = L::from_index(face);
            cursor[cell.index()] += 1;
        }
    }
    drop(cursor);

    let mut cell_centres = Vec::with_capacity(cells);
    let mut cell_volumes = Vec::with_capacity(cells);
    for cell in 0..cells {
        let faces = &cell_face_labels[cell_starts[cell]..cell_starts[cell + 1]];
        let estimate = mean(
            faces.iter().map(|face| face_centres[face.index()]),
            faces.len(),
        );
        let mut weighted = Point3::ZERO;
        let mut weight_sum = 0.0;
        let mut closed = Point3::ZERO;
        let mut magnitude = [0.0; 3];
        for face in faces.iter().map(|face| face.index()) {
            let (centre, area) = (face_centres[face], face_areas[face]);
            let owned = topology.owner[face].index() == cell;
            let pyramid3 = if owned {
                foam::dot(area, centre - estimate)
            } else {
                foam::dot(area, estimate - centre)
            };
            let pyramid_centre = Point3::new(
                foam::fma(0.75, centre.x, 0.25 * estimate.x),
                foam::fma(0.75, centre.y, 0.25 * estimate.y),
                foam::fma(0.75, centre.z, 0.25 * estimate.z),
            );
            weighted = foam::fma_vector(pyramid3, pyramid_centre, weighted);
            weight_sum += pyramid3;
            closed = if owned { closed + area } else { closed - area };
            magnitude[0] += area.x.abs();
            magnitude[1] += area.y.abs();
            magnitude[2] += area.z.abs();
        }
        cell_centres.push(if weight_sum.abs() > V_SMALL {
            weighted / weight_sum
        } else {
            estimate
        });
        cell_volumes.push(weight_sum * (1.0 / 3.0));
        openness(
            [closed.x, closed.y, closed.z]
                .iter()
                .zip(magnitude)
                .map(|(sum, magnitude)| sum.abs() / (magnitude + ROOT_V_SMALL))
                .fold(0.0, f64::max),
        );
    }
    Ok(Geometry {
        face_centres,
        face_areas,
        face_area_magnitudes,
        area_normal_exceptions,
        cell_centres,
        cell_volumes,
        cell_starts,
        cell_face_labels,
    })
}

/// How each boundary face couples: faces of cyclic and AMI patches are coupled (`checkMesh`'s
/// coupled faces), an ordered cyclic face has a mate (the face of the same offset in its
/// neighbour half) and, on a cyclic patch, the transformed centre of the mate's owner cell.
/// Internal faces couple through their neighbour. Only boundary faces are stored.
pub(crate) struct Coupling {
    internal: usize,
    coupled: Vec<bool>,
    mates: Vec<Option<usize>>,
    centres: Vec<Option<Point3>>,
}

impl Coupling {
    #[inline]
    pub(crate) fn is_coupled(&self, face: usize) -> bool {
        face < self.internal || self.coupled[face - self.internal]
    }

    #[inline]
    pub(crate) fn mate(&self, face: usize) -> Option<usize> {
        face.checked_sub(self.internal)
            .and_then(|slot| self.mates[slot])
    }

    #[inline]
    pub(crate) fn centre(&self, face: usize) -> Option<Point3> {
        face.checked_sub(self.internal)
            .and_then(|slot| self.centres[slot])
    }
}

fn rotate(value: Point3, axis: Point3, centre: Point3, angle: f64) -> Point3 {
    let vector = value - centre;
    let (sine, cosine) = opengrid_geom::sin_cos(angle);
    centre
        + vector * cosine
        + axis.cross(vector) * sine
        + axis * (axis.dot(vector) * (1.0 - cosine))
}

/// An ordered cyclic pair's half: a `cyclic` patch, face for face with its neighbour. A
/// `cyclicAMI` half is not one: as in `cyclicAMIPolyPatch::coupled()` its geometry is uncoupled
/// (the fields are), so checkMesh evaluates its faces as plain boundary faces.
pub(crate) fn ordered_cyclic(patch: &BoundaryPatch) -> bool {
    patch.patch_type.starts_with("cyclic") && patch.patch_type != "cyclicAMI"
}

/// The coupling of `mesh`'s boundary faces through its ordered cyclic pairs; cyclic pairs without
/// a supported transform are refused.
pub(crate) fn coupling<L: Label>(
    mesh: &PolyMesh,
    topology: &Topology<L>,
    geom: &Geometry<L>,
) -> Result<Coupling, QualityError> {
    let internal = topology.neighbour.len();
    let boundary = topology.faces.len() - internal;
    let by_name: BTreeMap<&str, &BoundaryPatch> = mesh
        .patches
        .iter()
        .map(|patch| (patch.name.as_str(), patch))
        .collect();
    let mut centres = vec![None; boundary];
    let mut seen = BTreeSet::new();
    for patch in mesh.patches.iter().filter(|patch| ordered_cyclic(patch)) {
        let neighbour_name = patch.neighbour_patch.as_deref().ok_or_else(|| {
            QualityError::MissingNeighbourPatch {
                patch: patch.name.clone(),
            }
        })?;
        let pair_key = if patch.name.as_str() < neighbour_name {
            (patch.name.as_str(), neighbour_name)
        } else {
            (neighbour_name, patch.name.as_str())
        };
        if !seen.insert(pair_key) {
            continue;
        }
        let neighbour = by_name.get(neighbour_name).copied().ok_or_else(|| {
            QualityError::MissingNeighbourPatchDefinition {
                patch: patch.name.clone(),
                neighbour: neighbour_name.to_string(),
            }
        })?;
        if patch.n_faces != neighbour.n_faces {
            return Err(QualityError::CyclicCountMismatch {
                first: patch.name.clone(),
                second: neighbour.name.clone(),
            });
        }
        if patch.n_faces == 0 {
            continue;
        }
        let mate_owner = |face: usize| geom.cell_centres[topology.owner[face].index()];
        let transform = patch.transform.as_deref().unwrap_or("unknown");
        match transform {
            "rotational" => {
                let axis = patch
                    .rotation_axis
                    .ok_or_else(|| QualityError::MissingRotation {
                        patch: patch.name.clone(),
                    })?
                    .normalized()
                    .map_err(|_| QualityError::MissingRotation {
                        patch: patch.name.clone(),
                    })?;
                let centre =
                    patch
                        .rotation_centre
                        .ok_or_else(|| QualityError::MissingRotation {
                            patch: patch.name.clone(),
                        })?;
                let mut angles = Vec::with_capacity(patch.n_faces);
                for offset in 0..patch.n_faces {
                    let first = geom.face_centres[patch.start_face + offset] - centre;
                    let second = geom.face_centres[neighbour.start_face + offset] - centre;
                    let first_plane = first - axis * axis.dot(first);
                    let second_plane = second - axis * axis.dot(second);
                    angles.push(
                        axis.dot(second_plane.cross(first_plane))
                            .atan2(second_plane.dot(first_plane)),
                    );
                }
                let angle = median(angles);
                for offset in 0..patch.n_faces {
                    let first_face = patch.start_face + offset;
                    let second_face = neighbour.start_face + offset;
                    centres[first_face - internal] =
                        Some(rotate(mate_owner(second_face), axis, centre, angle));
                    centres[second_face - internal] =
                        Some(rotate(mate_owner(first_face), axis, centre, -angle));
                }
            }
            "translational" => {
                let shift = if let Some(separation) = patch.separation_vector {
                    let (direct, reverse) =
                        (0..patch.n_faces).fold((0.0, 0.0), |accumulator, offset| {
                            let first = geom.face_centres[patch.start_face + offset];
                            let second = geom.face_centres[neighbour.start_face + offset];
                            (
                                accumulator.0 + (second + separation - first).norm(),
                                accumulator.1 + (second - separation - first).norm(),
                            )
                        });
                    if direct <= reverse {
                        separation
                    } else {
                        -separation
                    }
                } else {
                    mean(
                        (0..patch.n_faces).map(|offset| {
                            geom.face_centres[patch.start_face + offset]
                                - geom.face_centres[neighbour.start_face + offset]
                        }),
                        patch.n_faces,
                    )
                };
                for offset in 0..patch.n_faces {
                    let first_face = patch.start_face + offset;
                    let second_face = neighbour.start_face + offset;
                    centres[first_face - internal] = Some(mate_owner(second_face) + shift);
                    centres[second_face - internal] = Some(mate_owner(first_face) - shift);
                }
            }
            other => {
                return Err(QualityError::UnsupportedTransform {
                    patch: patch.name.clone(),
                    transform: other.to_string(),
                });
            }
        }
    }
    let mut coupled = vec![false; boundary];
    let mut mates = vec![None; boundary];
    for patch in mesh.patches.iter().filter(|patch| ordered_cyclic(patch)) {
        let range = patch.start_face - internal..patch.start_face - internal + patch.n_faces;
        coupled[range].fill(true);
        let Some(neighbour) = patch
            .neighbour_patch
            .as_deref()
            .and_then(|name| mesh.patch(name))
            .filter(|neighbour| neighbour.n_faces == patch.n_faces)
        else {
            continue;
        };
        for offset in 0..patch.n_faces {
            mates[patch.start_face + offset - internal] = Some(neighbour.start_face + offset);
        }
    }
    Ok(Coupling {
        internal,
        coupled,
        mates,
        centres,
    })
}

/// OpenFOAM derives geometric dimensions from constraint patches. For the
/// empty-patch subset supported here, each empty face constrains the
/// Cartesian direction of its dominant area-vector component.
pub(crate) fn mesh_directions(
    mesh: &PolyMesh,
    face_areas: &[Point3],
) -> Result<[bool; 3], QualityError> {
    let mut constrained = [false; 3];
    for patch in mesh
        .patches
        .iter()
        .filter(|patch| patch.patch_type == "empty")
    {
        for area in &face_areas[patch.start_face..patch.start_face + patch.n_faces] {
            let area = *area;
            let components = [area.x.abs(), area.y.abs(), area.z.abs()];
            if components.iter().copied().reduce(f64::max).unwrap_or(0.0) < ROOT_V_SMALL {
                continue;
            }
            let direction = components
                .iter()
                .enumerate()
                .max_by(|left, right| left.1.total_cmp(right.1))
                .map(|(direction, _)| direction)
                .expect("three area components");
            constrained[direction] = true;
        }
    }
    let dimensions = constrained.iter().filter(|value| !**value).count();
    if dimensions == 0 {
        return Err(QualityError::Mesh(PolyMeshError::Invariant(
            "empty patches constrain all three geometric directions".to_string(),
        )));
    }
    Ok(constrained.map(|value| !value))
}

fn find_root(parent: &mut [usize], mut cell: usize) -> usize {
    while parent[cell] != cell {
        parent[cell] = parent[parent[cell]];
        cell = parent[cell];
    }
    cell
}

/// The cell groups connected through internal faces and ordered cyclic pairs, and how many groups
/// remain once every `cyclicAMI` pair joins the groups on its two sides (a machine's rows, one
/// region each, joined through their interface pairs).
pub(crate) fn count_regions<L: Label>(
    mesh: &PolyMesh,
    topology: &Topology<L>,
) -> Result<(usize, usize), QualityError> {
    let mut parent = (0..topology.cell_count()).collect::<Vec<_>>();
    let mut join = |first: usize, second: usize| {
        let (first, second) = (
            find_root(&mut parent, first),
            find_root(&mut parent, second),
        );
        if first != second {
            parent[first.max(second)] = first.min(second);
        }
    };
    for (owner, neighbour) in topology.owner.iter().zip(&topology.neighbour) {
        join(owner.index(), neighbour.index());
    }
    for patch in mesh.patches.iter().filter(|patch| ordered_cyclic(patch)) {
        let neighbour_name = patch.neighbour_patch.as_deref().ok_or_else(|| {
            QualityError::MissingNeighbourPatch {
                patch: patch.name.clone(),
            }
        })?;
        let neighbour = mesh.patch(neighbour_name).ok_or_else(|| {
            QualityError::MissingNeighbourPatchDefinition {
                patch: patch.name.clone(),
                neighbour: neighbour_name.to_string(),
            }
        })?;
        if patch.n_faces != neighbour.n_faces {
            return Err(QualityError::CyclicCountMismatch {
                first: patch.name.clone(),
                second: neighbour.name.clone(),
            });
        }
        for offset in 0..patch.n_faces {
            join(
                topology.owner[patch.start_face + offset].index(),
                topology.owner[neighbour.start_face + offset].index(),
            );
        }
    }
    let roots = |parent: &mut [usize]| {
        (0..parent.len())
            .filter(|cell| find_root(parent, *cell) == *cell)
            .count()
    };
    let regions = roots(&mut parent);
    for patch in mesh
        .patches
        .iter()
        .filter(|patch| patch.patch_type == "cyclicAMI")
    {
        let neighbour_name = patch.neighbour_patch.as_deref().ok_or_else(|| {
            QualityError::MissingNeighbourPatch {
                patch: patch.name.clone(),
            }
        })?;
        let neighbour = mesh.patch(neighbour_name).ok_or_else(|| {
            QualityError::MissingNeighbourPatchDefinition {
                patch: patch.name.clone(),
                neighbour: neighbour_name.to_string(),
            }
        })?;
        let faces = (patch.start_face..patch.start_face + patch.n_faces)
            .chain(neighbour.start_face..neighbour.start_face + neighbour.n_faces);
        let mut first = None;
        for face in faces {
            let cell = topology.owner[face].index();
            match first {
                None => first = Some(cell),
                Some(anchor) => {
                    let (a, b) = (find_root(&mut parent, anchor), find_root(&mut parent, cell));
                    if a != b {
                        parent[a.max(b)] = a.min(b);
                    }
                }
            }
        }
    }
    Ok((regions, roots(&mut parent)))
}

/// Determinant of the orthogonal cell with this hexahedron's face sizes, as
/// `determinant_aspect.py` defines it: in 2-D every coupled face keeps its
/// own area; in 3-D the box spans the distances between opposite-face vertex
/// centroids. `None` when the cell is not a hexahedron.
pub(crate) fn orthogonal_box<L: Label>(
    points: &[Point3],
    topology: &Topology<L>,
    geom: &Geometry<L>,
    coupling: &Coupling,
    missing_direction: Option<usize>,
    cell: usize,
) -> Option<f64> {
    let faces = geom
        .cell_faces(cell)
        .iter()
        .map(|face| face.index())
        .collect::<Vec<_>>();
    let vertices = |slot: usize| topology.faces.get(faces[slot]);
    if faces.len() != 6 || (0..6).any(|slot| vertices(slot).len() != 4) {
        return None;
    }
    let disjoint = |first: usize, second: usize| {
        vertices(first)
            .iter()
            .all(|point| !vertices(second).contains(point))
    };
    let mut used = [false; 6];
    let mut pairs = Vec::with_capacity(3);
    for first in 0..6 {
        if used[first] {
            continue;
        }
        if let Some(second) =
            (first + 1..6).find(|second| !used[*second] && disjoint(first, *second))
        {
            used[first] = true;
            used[second] = true;
            pairs.push([first, second]);
        }
    }
    if pairs.len() != 3 {
        return None;
    }
    let mut ideal = Vec::with_capacity(6);
    match missing_direction {
        Some(direction) => {
            let in_plane = pairs
                .iter()
                .filter(|pair| {
                    let area = geom.face_areas[faces[pair[0]]];
                    let components = [area.x.abs(), area.y.abs(), area.z.abs()];
                    components
                        .iter()
                        .enumerate()
                        .max_by(|left, right| left.1.total_cmp(right.1))
                        .is_some_and(|(axis, _)| axis != direction)
                })
                .collect::<Vec<_>>();
            if in_plane.len() != 2 {
                return None;
            }
            for (axis, pair) in in_plane.into_iter().enumerate() {
                for slot in pair {
                    if coupling.is_coupled(faces[*slot]) {
                        ideal.push((axis, geom.face_areas[faces[*slot]].norm()));
                    }
                }
            }
            Some(orthogonal_determinant(&ideal, 2))
        }
        None => {
            let centroid =
                |slot: usize| mean(vertices(slot).iter().map(|point| points[point.index()]), 4);
            let size = pairs
                .iter()
                .map(|pair| (centroid(pair[0]) - centroid(pair[1])).norm())
                .collect::<Vec<_>>();
            for (axis, pair) in pairs.iter().enumerate() {
                let area = size[(axis + 1) % 3] * size[(axis + 2) % 3];
                for slot in pair {
                    if coupling.is_coupled(faces[*slot]) {
                        ideal.push((axis, area));
                    }
                }
            }
            Some(orthogonal_determinant(&ideal, 3))
        }
    }
}

/// Where the rows go as they are evaluated; each row arrives in label order.
pub(crate) trait RowSink {
    fn openness(&mut self, value: f64);
    fn determinant(&mut self, cell: usize, value: f64);
    fn face(&mut self, face: usize, row: FaceRow);
    fn concave_cosine(&mut self, cell: usize, value: f64);
}

/// What the rows were evaluated on, for the work that follows them.
pub(crate) struct Evaluated<L> {
    pub(crate) geom: Geometry<L>,
    pub(crate) coupling: Coupling,
    pub(crate) missing_direction: Option<usize>,
    pub(crate) dimensions: usize,
    pub(crate) regions: usize,
    /// Groups left once the `cyclicAMI` pairs join the regions.
    pub(crate) interface_components: usize,
}

/// Faces whose rows are evaluated together (an even count: chunks keep the paired-quad lanes).
const CHUNK_FACES: usize = 4096;

/// Evaluate every row of a validated mesh into `sink`: the openness while the geometry is built,
/// then the determinants, the face rows chunk by chunk and the concave-cell cosines.
pub(crate) fn evaluate<L: Label>(
    mesh: &PolyMesh,
    topology: &Topology<L>,
    sink: &mut impl RowSink,
) -> Result<Evaluated<L>, QualityError> {
    let geom = geometry(&mesh.points, topology, |value| sink.openness(value))?;
    let coupling = coupling(mesh, topology, &geom)?;
    let mesh_d = mesh_directions(mesh, &geom.face_areas)?;
    let dimensions = mesh_d.iter().filter(|value| **value).count();
    let missing_direction = (dimensions == 2)
        .then(|| mesh_d.iter().position(|value| !*value))
        .flatten();
    let cells = geom.cell_count();
    for cell in 0..cells {
        sink.determinant(
            cell,
            mesh_checks::cell_determinant(&geom, &coupling, dimensions, missing_direction, cell),
        );
    }
    let plan = FaceRowPlan::new(
        topology,
        SOLVER_THRESHOLDS.face_tet_quality,
        (SOLVER_THRESHOLDS.face_concavity_deg * std::f64::consts::PI / 180.0).sin(),
    );
    let faces = topology.faces.len();
    let mut rows = FaceRows::default();
    for start in (0..faces).step_by(CHUNK_FACES) {
        mesh_checks::face_rows(
            &mesh.points,
            topology,
            &geom,
            &coupling,
            &plan,
            start..(start + CHUNK_FACES).min(faces),
            &mut rows,
        );
        for offset in 0..rows.len() {
            sink.face(start + offset, rows.row(offset));
        }
    }
    let mut normals = Vec::with_capacity(6);
    for cell in 0..cells {
        sink.concave_cosine(
            cell,
            mesh_checks::concave_cell_cosine(topology, &geom, &mut normals, cell),
        );
    }
    let (regions, interface_components) = count_regions(mesh, topology)?;
    Ok(Evaluated {
        geom,
        coupling,
        missing_direction,
        dimensions,
        regions,
        interface_components,
    })
}

/// `f64::min` or `f64::max`, a reduction's pick.
trait Pick {
    fn pick(first: f64, second: f64) -> f64;
}

struct Smallest;

impl Pick for Smallest {
    #[inline(always)]
    fn pick(first: f64, second: f64) -> f64 {
        first.min(second)
    }
}

struct Largest;

impl Pick for Largest {
    #[inline(always)]
    fn pick(first: f64, second: f64) -> f64 {
        first.max(second)
    }
}

/// The report's `reduce(f64::min)` / `reduce(f64::max)` (four interleaved chains over the leading
/// multiple of four values, then the remainder, falling back to the single chain for a zero
/// result), folded one value at a time over a row of known length.
struct Extreme<P> {
    count: usize,
    seen: usize,
    chains: [f64; 4],
    single: f64,
    tail: [f64; 3],
    tail_len: usize,
    pick: PhantomData<P>,
}

impl<P: Pick> Extreme<P> {
    fn new(count: usize) -> Self {
        Self {
            count,
            seen: 0,
            chains: [0.0; 4],
            single: 0.0,
            tail: [0.0; 3],
            tail_len: 0,
            pick: PhantomData,
        }
    }

    #[inline(always)]
    fn push(&mut self, value: f64) {
        let index = self.seen;
        self.seen += 1;
        if index == 0 {
            self.chains = [value; 4];
            self.single = value;
        } else {
            self.single = P::pick(self.single, value);
        }
        if index < self.count & !3 {
            let chain = &mut self.chains[index & 3];
            *chain = P::pick(*chain, value);
        } else {
            self.tail[self.tail_len] = value;
            self.tail_len += 1;
        }
    }

    fn finish(&self) -> Option<f64> {
        debug_assert_eq!(self.seen, self.count);
        if self.seen == 0 {
            return None;
        }
        let [a, b, c, d] = self.chains;
        let mut result = P::pick(P::pick(a, b), P::pick(c, d));
        for value in &self.tail[..self.tail_len] {
            result = P::pick(result, *value);
        }
        if result == 0.0 {
            result = self.single;
        }
        Some(result)
    }
}

/// One pass over a row: the labels whose value fails, ascending, the worst of them by their key
/// (the smallest first) and how many values carry a note.
#[derive(Default)]
struct Scan {
    failed: Vec<usize>,
    worst: Worst,
    notes: usize,
}

impl Scan {
    #[inline(always)]
    fn push(&mut self, label: usize, fails: bool, note: bool, key: f64) {
        if fails {
            self.fail(label, key);
        }
        self.notes += usize::from(note);
    }

    #[inline(always)]
    fn fail(&mut self, label: usize, key: f64) {
        self.failed.push(label);
        self.worst.push(label, key);
    }
}

/// The label of the first smallest value in `total_cmp` order (`min_by(total_cmp)`'s pick).
#[derive(Default)]
struct FirstMinimum {
    best: Option<(usize, f64)>,
}

impl FirstMinimum {
    #[inline(always)]
    fn push(&mut self, label: usize, value: f64) {
        if self
            .best
            .is_none_or(|(_, best)| value.total_cmp(&best).is_lt())
        {
            self.best = Some((label, value));
        }
    }
}

/// Whether a face's angle is above `threshold_deg`, the angle evaluated only where the cosine is
/// within 1e-9 of the threshold's: further away it is on its side by more than any rounding of
/// `acos`.
#[inline(always)]
pub(crate) fn above_angle(cosine: f64, threshold_cosine: f64, threshold_deg: f64) -> bool {
    cosine < threshold_cosine + 1e-9 && non_orthogonality_deg(cosine) > threshold_deg
}

/// The cosines within 1e-12 of the smallest of a key seen so far, the last face of each distinct
/// key: further from the smallest the angle is smaller by more than any rounding of `acos`.
struct Window {
    smallest: f64,
    candidates: HashMap<u64, (usize, f64)>,
}

impl Window {
    fn new() -> Self {
        Self {
            smallest: f64::INFINITY,
            candidates: HashMap::new(),
        }
    }

    #[inline(always)]
    fn push(&mut self, face: usize, key: f64, cosine: f64) {
        let smallest = self.smallest.min(key);
        let lowered = smallest < self.smallest;
        self.smallest = smallest;
        if lowered && !self.candidates.is_empty() {
            let limit = smallest + 1e-12;
            self.candidates
                .retain(|bits, _| f64::from_bits(*bits) <= limit);
        }
        if key <= smallest + 1e-12 {
            self.candidates.insert(key.to_bits(), (face, cosine));
        }
    }

    /// The candidates of the final window: `(face, cosine)`.
    fn finish(self) -> Vec<(usize, f64)> {
        let limit = self.smallest + 1e-12;
        self.candidates
            .into_iter()
            .filter(|(bits, _)| f64::from_bits(*bits) <= limit)
            .map(|(_, candidate)| candidate)
            .collect()
    }
}

/// The face of largest non-orthogonality as `max_by(total_cmp)` picks it (the last of equal
/// maxima) and the largest angle as `reduce(f64::max)` gives it, folded one cosine at a time.
/// Without a NaN only the window of the smallest cosine is evaluated; with one every angle is,
/// and since the angle depends on the clamped cosine alone, the window of the smallest clamped
/// cosine and the NaN faces hold every angle that can be largest.
struct LargestAngle {
    cosines: Window,
    clamped: Window,
    nan_faces: Vec<(usize, f64)>,
}

impl LargestAngle {
    fn new() -> Self {
        Self {
            cosines: Window::new(),
            clamped: Window::new(),
            nan_faces: Vec::new(),
        }
    }

    #[inline(always)]
    fn push(&mut self, face: usize, cosine: f64) {
        if cosine.is_nan() {
            self.nan_faces.push((face, cosine));
            return;
        }
        self.cosines.push(face, cosine, cosine);
        self.clamped.push(face, cosine.clamp(-1.0, 1.0), cosine);
    }

    /// The face of largest angle with its cosine, and the largest angle.
    fn finish(self) -> (Option<(usize, f64)>, Option<f64>) {
        let angle = |cosine: &f64| non_orthogonality_deg(*cosine);
        if self.nan_faces.is_empty() {
            let mut entries = self.cosines.finish();
            entries.sort_unstable_by_key(|(face, _)| *face);
            let largest = entries
                .iter()
                .copied()
                .max_by(|left, right| angle(&left.1).total_cmp(&angle(&right.1)));
            return (largest, largest.map(|(_, cosine)| angle(&cosine)));
        }
        let mut entries = self.clamped.finish();
        let maximum = if entries.is_empty() {
            self.nan_faces
                .iter()
                .map(|(_, cosine)| angle(cosine))
                .reduce(f64::max)
        } else {
            entries
                .iter()
                .map(|(_, cosine)| angle(cosine))
                .reduce(f64::max)
        };
        entries.extend(self.nan_faces);
        entries.sort_unstable_by_key(|(face, _)| *face);
        let largest = entries
            .iter()
            .copied()
            .max_by(|left, right| angle(&left.1).total_cmp(&angle(&right.1)));
        (largest, maximum)
    }
}

/// Every row folded as it arrives, under one profile's thresholds and a spec's targets.
struct Folds {
    thresholds: ProfileThresholds,
    targets: QualityTargets,
    severe_cosine: f64,
    target_cosine: f64,
    openness_seen: usize,
    open_cells: Vec<usize>,
    maximum_openness: f64,
    determinant: Scan,
    determinant_minimum: Extreme<Smallest>,
    determinant_first: FirstMinimum,
    weight: Scan,
    weight_minimum: Extreme<Smallest>,
    weight_first: FirstMinimum,
    skew: Scan,
    skew_maximum: Extreme<Largest>,
    non_ortho: Scan,
    non_ortho_errors: Scan,
    above_target: Vec<usize>,
    orthogonality_minimum: Extreme<Smallest>,
    largest_angle: LargestAngle,
    pyramids: Scan,
    pyramid_minimum: Extreme<Smallest>,
    tet_minimum: Extreme<Smallest>,
    low_quality_tet_faces: Scan,
    concave: Scan,
    concave_maximum: Extreme<Largest>,
    volume_ratio: Scan,
    volume_ratio_minimum: Extreme<Smallest>,
    concave_faces: Scan,
    concavity_maximum: Extreme<Largest>,
    warped: Scan,
    flatness_minimum: Extreme<Smallest>,
}

impl Folds {
    fn new(
        faces: usize,
        cells: usize,
        thresholds: ProfileThresholds,
        targets: &QualityTargets,
    ) -> Self {
        Self {
            thresholds,
            targets: targets.clone(),
            severe_cosine: (thresholds.non_orthogonality_deg * std::f64::consts::PI / 180.0).cos(),
            target_cosine: targets.max_non_orthogonality_deg.to_radians().cos(),
            openness_seen: 0,
            open_cells: Vec::new(),
            maximum_openness: 0.0,
            determinant: Scan::default(),
            determinant_minimum: Extreme::new(cells),
            determinant_first: FirstMinimum::default(),
            weight: Scan::default(),
            weight_minimum: Extreme::new(faces),
            weight_first: FirstMinimum::default(),
            skew: Scan::default(),
            skew_maximum: Extreme::new(faces),
            non_ortho: Scan::default(),
            non_ortho_errors: Scan::default(),
            above_target: Vec::new(),
            orthogonality_minimum: Extreme::new(faces),
            largest_angle: LargestAngle::new(),
            pyramids: Scan::default(),
            pyramid_minimum: Extreme::new(faces),
            tet_minimum: Extreme::new(faces),
            low_quality_tet_faces: Scan::default(),
            concave: Scan::default(),
            concave_maximum: Extreme::new(cells),
            volume_ratio: Scan::default(),
            volume_ratio_minimum: Extreme::new(faces),
            concave_faces: Scan::default(),
            concavity_maximum: Extreme::new(faces),
            warped: Scan::default(),
            flatness_minimum: Extreme::new(faces),
        }
    }
}

impl RowSink for Folds {
    #[inline]
    fn openness(&mut self, value: f64) {
        if value > self.thresholds.cell_openness {
            self.open_cells.push(self.openness_seen);
        }
        self.openness_seen += 1;
        self.maximum_openness = self.maximum_openness.max(value);
    }

    #[inline]
    fn determinant(&mut self, cell: usize, value: f64) {
        self.determinant.push(
            cell,
            value < self.thresholds.cell_determinant,
            value < self.targets.min_determinant,
            value,
        );
        self.determinant_minimum.push(value);
        self.determinant_first.push(cell, value);
    }

    #[inline]
    fn face(&mut self, face: usize, row: FaceRow) {
        let thresholds = &self.thresholds;
        let targets = &self.targets;
        let weight = row.interpolation_weight;
        self.weight.push(
            face,
            weight < thresholds.interpolation_weight,
            weight < targets.min_weight,
            weight,
        );
        self.weight_minimum.push(weight);
        self.weight_first.push(face, weight);
        self.skew.push(
            face,
            row.skewness > thresholds.skewness,
            row.skewness > targets.max_skewness,
            -row.skewness,
        );
        self.skew_maximum.push(row.skewness);
        let cosine = row.orthogonality;
        if cosine < self.severe_cosine {
            self.non_ortho.fail(face, cosine);
            let above = cosine > thresholds.non_orthogonality_error_cosine;
            if !above {
                self.non_ortho_errors.fail(face, cosine);
            }
        }
        if above_angle(
            cosine,
            self.target_cosine,
            targets.max_non_orthogonality_deg,
        ) {
            self.above_target.push(face);
        }
        self.orthogonality_minimum.push(cosine);
        self.largest_angle.push(face, cosine);
        self.pyramids.push(
            face,
            row.pyramid_volume < thresholds.face_pyramid_volume_m3,
            false,
            row.pyramid_volume,
        );
        self.pyramid_minimum.push(row.pyramid_volume);
        self.tet_minimum.push(row.tet_quality);
        if row.low_quality_tet {
            self.low_quality_tet_faces.fail(face, row.tet_quality);
        }
        self.volume_ratio.push(
            face,
            row.volume_ratio < thresholds.volume_ratio,
            false,
            row.volume_ratio,
        );
        self.volume_ratio_minimum.push(row.volume_ratio);
        self.concave_faces
            .push(face, row.concavity > SMALL, false, -row.concavity);
        self.concavity_maximum.push(row.concavity);
        self.warped.push(
            face,
            row.flatness < thresholds.face_flatness,
            false,
            row.flatness,
        );
        self.flatness_minimum.push(row.flatness);
    }

    #[inline]
    fn concave_cosine(&mut self, cell: usize, value: f64) {
        self.concave.push(
            cell,
            value > self.thresholds.concave_cell_cosine,
            false,
            -value,
        );
        self.concave_maximum.push(value);
    }
}

/// The exact audit of a mesh: its OpenFOAM-family report and what the section, row and polyMesh
/// audits read beside it.
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct ExactAudit {
    pub(crate) report: QualityReport,
    /// Cells above the profile's openness threshold, ascending.
    pub(crate) open_cells: Vec<usize>,
    pub(crate) maximum_openness: f64,
    pub(crate) regions: usize,
    pub(crate) interface_components: usize,
    /// The face of largest non-orthogonality (the last of equal largest angles) and its cosine.
    pub(crate) largest_angle_face: Option<(usize, f64)>,
    /// Faces above the targets' non-orthogonality angle, ascending.
    pub(crate) faces_above_target_angle: Vec<usize>,
    /// The first cell of smallest determinant and the first face of smallest weight
    /// (`min_by(total_cmp)`).
    pub(crate) minimum_determinant_cell: Option<usize>,
    pub(crate) minimum_weight_face: Option<usize>,
}

/// The exact audit of a mesh that already passed `PolyMesh::validate`, under `profile`'s
/// thresholds and the spec's `targets`.
#[instrument(level = "info", skip_all, fields(stage = "audit_exact", faces = mesh.face_count()))]
pub(crate) fn exact_audit(
    mesh: &PolyMesh,
    profile: QualityProfile,
    targets: &QualityTargets,
) -> Result<ExactAudit, QualityError> {
    with_topology!(&mesh.connectivity, |topology| exact_audit_of(
        mesh, topology, profile, targets
    ))
}

fn exact_audit_of<L: Label>(
    mesh: &PolyMesh,
    topology: &Topology<L>,
    profile: QualityProfile,
    targets: &QualityTargets,
) -> Result<ExactAudit, QualityError> {
    let thresholds = profile_definition(profile).thresholds;
    let mut folds = Folds::new(
        topology.faces.len(),
        topology.cell_count(),
        thresholds,
        targets,
    );
    let evaluated = evaluate(mesh, topology, &mut folds)?;
    let minimum_cell = folds.determinant_first.best.map(|(cell, _)| cell);
    let boxes = |cell: usize| {
        (evaluated.dimensions >= 2)
            .then(|| {
                orthogonal_box(
                    &mesh.points,
                    topology,
                    &evaluated.geom,
                    &evaluated.coupling,
                    evaluated.missing_direction,
                    cell,
                )
            })
            .flatten()
    };
    // The orthogonal-box determinant of every cell below the solver threshold and of the minimum.
    let as_box = folds
        .determinant
        .failed
        .iter()
        .copied()
        .filter(|cell| boxes(*cell).is_some_and(|value| value < thresholds.cell_determinant))
        .collect::<Vec<_>>();
    let minimum_orthogonal_box = minimum_cell.and_then(boxes);
    drop(evaluated.geom);
    let (largest_angle_face, maximum_angle) =
        std::mem::replace(&mut folds.largest_angle, LargestAngle::new()).finish();
    let report = report_of(
        &mut folds,
        maximum_angle,
        minimum_cell,
        minimum_orthogonal_box,
        as_box,
    );
    Ok(ExactAudit {
        report,
        open_cells: folds.open_cells,
        maximum_openness: folds.maximum_openness,
        regions: evaluated.regions,
        interface_components: evaluated.interface_components,
        largest_angle_face,
        faces_above_target_angle: folds.above_target,
        minimum_determinant_cell: minimum_cell,
        minimum_weight_face: folds.weight_first.best.map(|(face, _)| face),
    })
}

/// The OpenFOAM-family report from the folds: thresholds are the profile's solver constants,
/// targets the spec's; its verdict is the OpenFOAM verdict whichever profile gates the mesh.
fn report_of(
    folds: &mut Folds,
    maximum_angle: Option<f64>,
    minimum_cell: Option<usize>,
    minimum_orthogonal_box: Option<f64>,
    as_box: Vec<usize>,
) -> QualityReport {
    let thresholds = folds.thresholds;
    let targets = folds.targets.clone();
    let take = |scan: &mut Scan| std::mem::take(scan);
    let determinant = take(&mut folds.determinant);
    let weight = take(&mut folds.weight);
    let skew = take(&mut folds.skew);
    let non_ortho = take(&mut folds.non_ortho);
    let non_ortho_errors = take(&mut folds.non_ortho_errors);
    let non_ortho_notes = folds.above_target.len();
    let pyramids = take(&mut folds.pyramids);
    let low_quality_tet_faces = take(&mut folds.low_quality_tet_faces);
    let concave = take(&mut folds.concave);
    let volume_ratio = take(&mut folds.volume_ratio);
    let concave_faces = take(&mut folds.concave_faces);
    let warped = take(&mut folds.warped);
    let failed = [
        &determinant.failed,
        &weight.failed,
        &skew.failed,
        &non_ortho_errors.failed,
        &pyramids.failed,
        &low_quality_tet_faces.failed,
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
    let determinant_aspect = DeterminantAspect {
        minimum_cell,
        minimum: folds.determinant_first.best.map(|(_, value)| value),
        minimum_orthogonal_box,
        cells_below_threshold: determinant.failed.len(),
        cells_below_threshold_as_orthogonal_box: as_box.len(),
        below_threshold_as_orthogonal_box_sha256: label_sha256(&as_box),
        below_threshold_as_orthogonal_box: as_box,
    };
    // Each set hashed once: its record and its metric's summary carry the same hash.
    let mut failed_sets = BTreeMap::new();
    let mut labels = BTreeMap::new();
    let mut notes_of = BTreeMap::new();
    for (name, scan) in [
        ("underdeterminedCells", determinant),
        ("lowWeightFaces", weight),
        ("skewFaces", skew),
        ("nonOrthoFaces", non_ortho),
        ("nonOrthoErrorFaces", non_ortho_errors),
        ("wrongOrientedFaces", pyramids),
        ("lowQualityTetFaces", low_quality_tet_faces),
        ("concaveCells", concave),
        ("lowVolRatioFaces", volume_ratio),
        ("concaveFaces", concave_faces),
        ("warpedFaces", warped),
    ] {
        let sha256 = label_sha256(&scan.failed);
        failed_sets.insert(
            name.to_string(),
            set_record(name, &scan.failed, &sha256, scan.worst.members()),
        );
        notes_of.insert(name, scan.notes);
        labels.insert(name.to_string(), scan.failed);
    }
    let set = |name: &str| -> &SetRecord { &failed_sets[name] };
    let checked =
        |threshold: f64, minimum: Option<f64>, maximum: Option<f64>, name: &str, gated: bool| {
            let set = set(name);
            MetricSummary {
                threshold,
                target: threshold,
                minimum,
                maximum,
                count_failed: if gated { set.count } else { 0 },
                count_notes: if gated { 0 } else { set.count },
                failed_set_sha256: set.sha256.clone(),
            }
        };
    let reported =
        |threshold: f64, target: f64, minimum: Option<f64>, maximum: Option<f64>, name: &str| {
            let set = set(name);
            MetricSummary {
                threshold,
                target,
                minimum,
                maximum,
                count_failed: set.count,
                count_notes: notes_of[name],
                failed_set_sha256: set.sha256.clone(),
            }
        };
    let cell_determinant = reported(
        thresholds.cell_determinant,
        targets.min_determinant,
        folds.determinant_minimum.finish(),
        None,
        "underdeterminedCells",
    );
    let interpolation_weight = reported(
        thresholds.interpolation_weight,
        targets.min_weight,
        folds.weight_minimum.finish(),
        None,
        "lowWeightFaces",
    );
    let skewness = reported(
        thresholds.skewness,
        targets.max_skewness,
        None,
        folds.skew_maximum.finish(),
        "skewFaces",
    );
    let non_orthogonality = MetricSummary {
        threshold: thresholds.non_orthogonality_deg,
        target: targets.max_non_orthogonality_deg,
        minimum: None,
        maximum: maximum_angle,
        count_failed: 0,
        count_notes: non_ortho_notes,
        failed_set_sha256: set("nonOrthoFaces").sha256.clone(),
    };
    let non_orthogonality_errors = checked(
        thresholds.non_orthogonality_error_cosine,
        folds.orthogonality_minimum.finish(),
        None,
        "nonOrthoErrorFaces",
        true,
    );
    let face_pyramids = checked(
        thresholds.face_pyramid_volume_m3,
        folds.pyramid_minimum.finish(),
        None,
        "wrongOrientedFaces",
        true,
    );
    let face_tets = checked(
        thresholds.face_tet_quality,
        folds.tet_minimum.finish(),
        None,
        "lowQualityTetFaces",
        true,
    );
    let concave_cells = checked(
        thresholds.concave_cell_cosine,
        None,
        folds.concave_maximum.finish(),
        "concaveCells",
        true,
    );
    let volume_ratio_summary = checked(
        thresholds.volume_ratio,
        folds.volume_ratio_minimum.finish(),
        None,
        "lowVolRatioFaces",
        true,
    );
    let face_concavity = checked(
        thresholds.face_concavity_deg,
        None,
        folds
            .concavity_maximum
            .finish()
            .map(|sine| sine.min(1.0).asin().to_degrees()),
        "concaveFaces",
        false,
    );
    let face_flatness = checked(
        thresholds.face_flatness,
        folds.flatness_minimum.finish(),
        None,
        "warpedFaces",
        false,
    );
    QualityReport {
        verdict,
        cell_determinant,
        interpolation_weight,
        skewness,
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

#[cfg(test)]
mod tests {
    use super::*;

    /// Rows mixing ordinary values with NaNs of both signs, signed zeros, infinities, repeats and
    /// values within 1e-12 of one another.
    fn rows() -> Vec<Vec<f64>> {
        let mut state = 0x2545_f491_4f6c_dd1d_u64;
        let mut next = move || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            state
        };
        let specials = [
            f64::NAN,
            -f64::NAN,
            0.0,
            -0.0,
            1.0,
            -1.0,
            f64::INFINITY,
            f64::NEG_INFINITY,
            0.25,
            0.25 + 1e-13,
            0.25 + 3e-12,
            0.5,
        ];
        let mut rows = Vec::new();
        for length in 0..=41 {
            for _ in 0..24 {
                rows.push(
                    (0..length)
                        .map(|_| match next() % 4 {
                            0 => specials[(next() % specials.len() as u64) as usize],
                            1 => 0.25 - (next() % 5) as f64 * 1e-13,
                            _ => (next() >> 11) as f64 / (1_u64 << 53) as f64 * 2.0 - 1.0,
                        })
                        .collect(),
                );
            }
        }
        rows
    }

    #[test]
    fn folds_reproduce_the_whole_row_reductions_on_arbitrary_values() {
        let bits = |value: Option<f64>| value.map(f64::to_bits);
        for row in rows() {
            let mut smallest = Extreme::<Smallest>::new(row.len());
            let mut largest = Extreme::<Largest>::new(row.len());
            let mut first = FirstMinimum::default();
            let mut angles = LargestAngle::new();
            let mut above = Vec::new();
            let threshold_deg = 75.0_f64;
            let threshold_cosine = threshold_deg.to_radians().cos();
            for (label, value) in row.iter().copied().enumerate() {
                smallest.push(value);
                largest.push(value);
                first.push(label, value);
                angles.push(label, value);
                if above_angle(value, threshold_cosine, threshold_deg) {
                    above.push(label);
                }
            }
            assert_eq!(
                bits(smallest.finish()),
                bits(crate::minimum(&row)),
                "{row:?}"
            );
            assert_eq!(
                bits(largest.finish()),
                bits(crate::maximum(&row)),
                "{row:?}"
            );
            assert_eq!(
                first.best.map(|(label, _)| label),
                crate::first_minimum(&row),
                "{row:?}"
            );
            let (face, maximum) = angles.finish();
            assert_eq!(
                face.map(|(face, cosine)| (face, non_orthogonality_deg(cosine).to_bits())),
                crate::largest_angle(&row).map(|(face, angle)| (face, angle.to_bits())),
                "{row:?}"
            );
            assert_eq!(bits(maximum), bits(crate::maximum_angle(&row)), "{row:?}");
            assert_eq!(
                above,
                crate::faces_above_angle(&row, threshold_deg),
                "{row:?}"
            );
        }
    }
}
