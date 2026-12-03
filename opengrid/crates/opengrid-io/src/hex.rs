//! Unstructured hexahedral meshes with typed boundary patches and zones, and
//! their deterministic OpenFOAM poly view (FR-16): internal faces
//! upper-triangular, every external face on exactly one patch, patches in the
//! mesh's fixed order, and the halves of an ordered cyclic pair mates face for
//! face.

use std::collections::{BTreeMap, HashMap};

use opengrid_geom::Point3;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::spatial::PointGrid;
use crate::topology::{FaceList, Label, Shared, Topology};
use crate::{BoundaryPatch, FaceZone, FaceZones, MeshIoError, PolyMesh};

/// Outward faces of a positively oriented VTK hexahedron (vertices 0–3 the
/// bottom quad, 4–7 the top quad above them).
pub const HEX_FACES: [[usize; 4]; 6] = [
    [0, 3, 2, 1],
    [4, 5, 6, 7],
    [0, 1, 5, 4],
    [1, 2, 6, 5],
    [2, 3, 7, 6],
    [3, 0, 4, 7],
];

/// Each `HEX_FACES` entry as the bit set of its four corners.
const HEX_FACE_MASKS: [u8; 6] = {
    let mut masks = [0_u8; 6];
    let mut face = 0;
    while face < 6 {
        let mut corner = 0;
        while corner < 4 {
            masks[face] |= 1 << HEX_FACES[face][corner];
            corner += 1;
        }
        face += 1;
    }
    masks
};

/// The map carrying one half of a cyclic pair onto the other.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum CyclicTransform {
    /// `point + separation_m`.
    Translational { separation_m: Point3 },
    /// Right-handed rotation by `angle_rad` about `axis` through `centre_m`.
    Rotational {
        axis: Point3,
        centre_m: Point3,
        angle_rad: f64,
    },
}

impl CyclicTransform {
    pub fn apply(&self, point: Point3) -> Point3 {
        match *self {
            Self::Translational { separation_m } => point + separation_m,
            Self::Rotational {
                axis,
                centre_m,
                angle_rad,
            } => {
                let axis = axis / axis.norm();
                let vector = point - centre_m;
                let (sine, cosine) = opengrid_geom::sin_cos(angle_rad);
                centre_m
                    + vector * cosine
                    + axis.cross(vector) * sine
                    + axis * (axis.dot(vector) * (1.0 - cosine))
            }
        }
    }

    pub fn inverse(&self) -> Self {
        match *self {
            Self::Translational { separation_m } => Self::Translational {
                separation_m: -separation_m,
            },
            Self::Rotational {
                axis,
                centre_m,
                angle_rad,
            } => Self::Rotational {
                axis,
                centre_m,
                angle_rad: -angle_rad,
            },
        }
    }

    /// Whether `other` is this map within `tolerance` at the probe points.
    fn agrees(&self, other: &Self, probes: &[Point3], tolerance: f64) -> bool {
        probes
            .iter()
            .all(|probe| (self.apply(*probe) - other.apply(*probe)).norm() <= tolerance)
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum PatchKind {
    Patch,
    Wall,
    Empty,
    SymmetryPlane,
    /// One half of an ordered cyclic pair; `transform` maps this half onto
    /// `neighbour`, and `match_tolerance` is OpenFOAM's relative tolerance.
    Cyclic {
        neighbour: String,
        transform: CyclicTransform,
        match_tolerance: Option<f64>,
    },
    /// One half of a non-conformal interface pair (`cyclicAMI`,
    /// `transform noOrdering`).
    CyclicAmi {
        neighbour: String,
    },
}

impl PatchKind {
    pub fn openfoam_type(&self) -> &'static str {
        match self {
            Self::Patch => "patch",
            Self::Wall => "wall",
            Self::Empty => "empty",
            Self::SymmetryPlane => "symmetryPlane",
            Self::Cyclic { .. } => "cyclic",
            Self::CyclicAmi { .. } => "cyclicAMI",
        }
    }

    pub fn neighbour(&self) -> Option<&str> {
        match self {
            Self::Cyclic { neighbour, .. } | Self::CyclicAmi { neighbour } => Some(neighbour),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct HexPatch {
    pub name: String,
    pub kind: PatchKind,
    /// Boundary quads in any vertex order; the poly view orients them out of
    /// their cell.
    pub faces: Vec<[usize; 4]>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct HexMesh {
    /// Shared with the mesh's poly view.
    pub points: Shared<Vec<Point3>>,
    /// VTK vertex order.
    pub cells: Vec<[usize; 8]>,
    /// Fixed patch order of the written `boundary` file.
    pub patches: Vec<HexPatch>,
    /// Shared with the mesh's poly view.
    #[serde(default)]
    pub cell_zones: Shared<BTreeMap<String, Vec<usize>>>,
    /// Oriented quads per zone; each must be a face of the mesh.
    #[serde(default)]
    pub face_zones: BTreeMap<String, Vec<[usize; 4]>>,
}

/// Boundary quads per patch as `(owner, vertices)`, oriented out of their owners.
pub type PatchFaces = Vec<Vec<(usize, [usize; 4])>>;

fn sorted_key(vertices: [usize; 4]) -> [usize; 4] {
    let mut key = vertices;
    key.sort_unstable();
    key
}

fn same_cycle(first: [usize; 4], second: [usize; 4]) -> bool {
    (0..4).any(|shift| (0..4).all(|index| first[index] == second[(index + shift) % 4]))
}

fn reversed(vertices: [usize; 4]) -> [usize; 4] {
    [vertices[0], vertices[3], vertices[2], vertices[1]]
}

/// OpenFOAM `word` characters that are safe in every writer's files.
pub(crate) fn valid_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 32
        && name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-' | b'.'))
        && !name.as_bytes()[0].is_ascii_digit()
}

fn invalid(message: impl Into<String>) -> MeshIoError {
    MeshIoError::Invalid(message.into())
}

/// The local face of `cell` whose corners are exactly the points of `face`.
#[inline]
fn local_face(cell: &[usize; 8], face: [usize; 4]) -> Option<usize> {
    let mut mask = 0_u8;
    for point in face {
        mask |= 1 << cell.iter().position(|vertex| *vertex == point)?;
    }
    HEX_FACE_MASKS
        .iter()
        .position(|face_mask| *face_mask == mask)
}

/// The cells around every point, each list ascending: point `p`'s cells are
/// `cells[starts[p]..starts[p + 1]]`.
struct Incidence<L> {
    starts: Vec<L>,
    cells: Vec<L>,
}

impl<L: Label> Incidence<L> {
    fn new(points: usize, hexes: &[[usize; 8]]) -> Self {
        let mut starts = vec![L::default(); points + 1];
        for hex in hexes {
            for point in hex {
                starts[point + 1] = L::from_index(starts[point + 1].index() + 1);
            }
        }
        for point in 0..points {
            starts[point + 1] = L::from_index(starts[point + 1].index() + starts[point].index());
        }
        let mut cells = vec![L::default(); starts[points].index()];
        for (cell, hex) in hexes.iter().enumerate() {
            for point in hex {
                let slot = starts[*point].index();
                cells[slot] = L::from_index(cell);
                starts[*point] = L::from_index(slot + 1);
            }
        }
        // Each start now holds the end of its point's run, the next point's start.
        for point in (1..=points).rev() {
            starts[point] = starts[point - 1];
        }
        starts[0] = L::default();
        Self { starts, cells }
    }

    fn cells_of(&self, point: usize) -> &[L] {
        &self.cells[self.starts[point].index()..self.starts[point + 1].index()]
    }

    /// Every cell except `cell` with a face on exactly the points of `face`, and that face's local
    /// index, ascending by cell; such a cell holds `face[0]` and `face[2]`.
    fn sides(
        &self,
        hexes: &[[usize; 8]],
        cell: usize,
        face: [usize; 4],
        out: &mut Vec<(usize, usize)>,
    ) {
        out.clear();
        let (first, second) = (self.cells_of(face[0]), self.cells_of(face[2]));
        let (mut i, mut j) = (0, 0);
        while i < first.len() && j < second.len() {
            match first[i].cmp(&second[j]) {
                std::cmp::Ordering::Less => i += 1,
                std::cmp::Ordering::Greater => j += 1,
                std::cmp::Ordering::Equal => {
                    let other = first[i].index();
                    if other != cell
                        && let Some(local) = local_face(&hexes[other], face)
                    {
                        out.push((other, local));
                    }
                    i += 1;
                    j += 1;
                }
            }
        }
    }
}

impl HexMesh {
    pub fn validate(&self) -> Result<(), MeshIoError> {
        if self.points.iter().any(|point| !point.is_finite()) {
            return Err(invalid("point coordinates must be finite"));
        }
        if self.cells.is_empty() {
            return Err(invalid("a hexahedral mesh needs at least one cell"));
        }
        for (cell, vertices) in self.cells.iter().enumerate() {
            if let Some(point) = vertices.iter().find(|point| **point >= self.points.len()) {
                return Err(invalid(format!(
                    "cell {cell} references point {point}, but only {} points exist",
                    self.points.len()
                )));
            }
            if (1..8).any(|index| vertices[..index].contains(&vertices[index])) {
                return Err(invalid(format!("cell {cell} repeats a vertex")));
            }
        }
        let mut names = BTreeMap::new();
        for (index, patch) in self.patches.iter().enumerate() {
            if !valid_name(&patch.name) {
                return Err(invalid(format!("invalid patch name {:?}", patch.name)));
            }
            if names.insert(patch.name.as_str(), index).is_some() {
                return Err(invalid(format!("duplicate patch {}", patch.name)));
            }
            if let Some(face) = patch
                .faces
                .iter()
                .find(|face| face.iter().any(|point| *point >= self.points.len()))
            {
                return Err(invalid(format!(
                    "patch {} face {face:?} references a missing point",
                    patch.name
                )));
            }
        }
        for patch in &self.patches {
            let Some(neighbour_name) = patch.kind.neighbour() else {
                continue;
            };
            let neighbour = names
                .get(neighbour_name)
                .map(|index| &self.patches[*index])
                .ok_or_else(|| {
                    invalid(format!(
                        "patch {} names missing neighbour {neighbour_name}",
                        patch.name
                    ))
                })?;
            if neighbour.name == patch.name || neighbour.kind.neighbour() != Some(&patch.name) {
                return Err(invalid(format!(
                    "coupled patches {} and {} are not reciprocal",
                    patch.name, neighbour.name
                )));
            }
            match (&patch.kind, &neighbour.kind) {
                (
                    PatchKind::Cyclic {
                        transform: forward, ..
                    },
                    PatchKind::Cyclic {
                        transform: backward,
                        ..
                    },
                ) => {
                    if patch.faces.len() != neighbour.faces.len() {
                        return Err(invalid(format!(
                            "cyclic patches {} and {} have different face counts",
                            patch.name, neighbour.name
                        )));
                    }
                    let probes = patch
                        .faces
                        .iter()
                        .flatten()
                        .map(|point| self.points[*point])
                        .collect::<Vec<_>>();
                    let scale = probes
                        .iter()
                        .map(|point| point.norm())
                        .fold(1e-300, f64::max);
                    if !forward
                        .inverse()
                        .agrees(backward, &probes, 1e-12 * scale.max(1.0))
                    {
                        return Err(invalid(format!(
                            "cyclic patch {}'s transform is not the inverse of {}'s",
                            neighbour.name, patch.name
                        )));
                    }
                }
                (PatchKind::CyclicAmi { .. }, PatchKind::CyclicAmi { .. }) => {}
                _ => {
                    return Err(invalid(format!(
                        "coupled patches {} and {} have different types",
                        patch.name, neighbour.name
                    )));
                }
            }
        }
        for (name, cells) in self.cell_zones.iter() {
            if !valid_name(name) {
                return Err(invalid(format!("invalid cell zone name {name:?}")));
            }
            let mut seen = vec![false; self.cells.len()];
            for cell in cells {
                if *cell >= self.cells.len() || std::mem::replace(&mut seen[*cell], true) {
                    return Err(invalid(format!(
                        "cell zone {name} has an invalid or repeated cell {cell}"
                    )));
                }
            }
        }
        for name in self.face_zones.keys() {
            if !valid_name(name) {
                return Err(invalid(format!("invalid face zone name {name:?}")));
            }
        }
        Ok(())
    }

    fn centre(&self, vertices: &[usize]) -> Point3 {
        vertices
            .iter()
            .fold(Point3::ZERO, |sum, point| sum + self.points[*point])
            / vertices.len() as f64
    }

    fn radius(&self, vertices: &[usize]) -> f64 {
        let centre = self.centre(vertices);
        vertices
            .iter()
            .map(|point| (self.points[*point] - centre).norm())
            .fold(0.0, f64::max)
    }

    /// The patches' faces oriented out of their owners, in patch order (those of its poly view).
    pub fn faces(&self) -> Result<PatchFaces, MeshIoError> {
        poly_patch_faces(&self.poly_mesh()?.0)
    }

    fn match_mates(
        &self,
        owners: &[(usize, [usize; 4])],
        mates: &[(usize, [usize; 4])],
        transform: &CyclicTransform,
        first: &str,
        second: &str,
    ) -> Result<Vec<(usize, [usize; 4])>, MeshIoError> {
        let centres = mates
            .iter()
            .map(|(_, vertices)| self.centre(vertices))
            .collect::<Vec<_>>();
        let mut sizes = mates
            .iter()
            .map(|(_, vertices)| self.radius(vertices))
            .collect::<Vec<_>>();
        sizes.sort_by(f64::total_cmp);
        let grid = PointGrid::new(&centres, sizes.get(sizes.len() / 2).copied().unwrap_or(1.0));
        let mut used = vec![false; mates.len()];
        let mut ordered = Vec::with_capacity(owners.len());
        for (offset, (_, vertices)) in owners.iter().enumerate() {
            let radius = 0.5 * self.radius(vertices);
            let image = transform.apply(self.centre(vertices));
            let mate = grid
                .within(image, radius)
                .into_iter()
                .map(|(index, _)| index)
                .find(|index| !used[*index])
                .ok_or_else(|| {
                    invalid(format!(
                        "cyclic patches {first} and {second}: face {offset} has no mate under the transform"
                    ))
                })?;
            used[mate] = true;
            let (mate_owner, mate_vertices) = mates[mate];
            let images = vertices.map(|point| transform.apply(self.points[point]));
            let (shift, error) = (0..4)
                .map(|shift| {
                    let error = (0..4)
                        .map(|vertex| {
                            (images[vertex] - self.points[mate_vertices[(shift + 4 - vertex) % 4]])
                                .norm()
                        })
                        .fold(0.0, f64::max);
                    (shift, error)
                })
                .min_by(|left, right| left.1.total_cmp(&right.1))
                .expect("four rotations");
            if error > radius {
                return Err(invalid(format!(
                    "cyclic patches {first} and {second}: face {offset} vertices do not map onto its mate"
                )));
            }
            ordered.push((
                mate_owner,
                [0, 1, 2, 3].map(|vertex| mate_vertices[(shift + vertex) % 4]),
            ));
        }
        Ok(ordered)
    }

    /// The OpenFOAM poly view and its face zones: every cell face once, internal faces owned by
    /// the lower cell in (owner, neighbour, vertex set) order, patch faces sorted by (owner,
    /// vertex set), and each cyclic neighbour half reordered and rotated so face `i` and vertex
    /// `(n - j) % n` are the images of the owner half's face `i` and vertex `j`. Labels are 32-bit
    /// when the counts allow; points and cell zones are shared with this mesh.
    pub fn poly_mesh(&self) -> Result<(PolyMesh, FaceZones), MeshIoError> {
        self.validate()?;
        let largest = self.points.len().max(8 * self.cells.len());
        if crate::Connectivity::fits_narrow(largest, 6 * self.cells.len()) {
            self.poly_view::<u32>()
        } else {
            self.poly_view::<usize>()
        }
    }

    fn poly_view<L: Label>(&self) -> Result<(PolyMesh, FaceZones), MeshIoError> {
        let hexes = &self.cells;
        let incidence = Incidence::<L>::new(self.points.len(), hexes);
        let claimed_faces: usize = self.patches.iter().map(|patch| patch.faces.len()).sum();
        // A valid mesh has exactly (6 C - B) / 2 internal faces, B the patch faces.
        let internal_capacity = (6 * hexes.len()).saturating_sub(claimed_faces) / 2;
        let mut quads = Vec::<[L; 4]>::with_capacity(internal_capacity + claimed_faces);
        let mut owner = Vec::<L>::with_capacity(internal_capacity + claimed_faces);
        let mut neighbour = Vec::<L>::with_capacity(internal_capacity);
        let mut boundary = Vec::<(usize, [usize; 4], [usize; 4])>::with_capacity(claimed_faces);
        // Sides already matched to a face of a lower cell, one bit per (cell, local face).
        let mut matched = vec![0_u64; (6 * hexes.len()).div_ceil(64)];
        let mark = |bits: &mut [u64], cell: usize, local: usize| {
            let side = 6 * cell + local;
            bits[side / 64] |= 1 << (side % 64);
        };
        // A face on three or more cell sides fails at its third side in (cell, local face) order.
        let mut third_side: Option<((usize, usize), [usize; 4])> = None;
        let mut sides = Vec::with_capacity(8);
        let mut owned = Vec::<(usize, [usize; 4], [usize; 4])>::with_capacity(6);
        for (cell, vertices) in hexes.iter().enumerate() {
            owned.clear();
            for (local, corners) in HEX_FACES.iter().enumerate() {
                let side = 6 * cell + local;
                if matched[side / 64] >> (side % 64) & 1 == 1 {
                    continue;
                }
                let face = corners.map(|corner| vertices[corner]);
                incidence.sides(hexes, cell, face, &mut sides);
                match sides.as_slice() {
                    [] => boundary.push((cell, sorted_key(face), face)),
                    [(other, other_local)] => {
                        mark(&mut matched, *other, *other_local);
                        owned.push((*other, sorted_key(face), face));
                    }
                    others => {
                        let mut all = others.to_vec();
                        all.push((cell, local));
                        all.sort_unstable();
                        if third_side.is_none_or(|(position, _)| all[2] < position) {
                            third_side = Some((all[2], sorted_key(face)));
                        }
                        for (other, other_local) in others {
                            mark(&mut matched, *other, *other_local);
                        }
                    }
                }
            }
            owned.sort_unstable_by_key(|(other, key, _)| (*other, *key));
            for (other, _, face) in &owned {
                quads.push(face.map(L::from_index));
                owner.push(L::from_index(cell));
                neighbour.push(L::from_index(*other));
            }
        }
        if let Some((_, key)) = third_side {
            return Err(invalid(format!(
                "face {key:?} belongs to more than two cell sides"
            )));
        }

        let mut claims = HashMap::<[usize; 4], usize>::with_capacity(claimed_faces);
        for (patch_index, patch) in self.patches.iter().enumerate() {
            for face in &patch.faces {
                incidence.sides(hexes, usize::MAX, *face, &mut sides);
                match sides.len() {
                    0 => {
                        return Err(invalid(format!(
                            "patch {} face {face:?} is not a face of any cell",
                            patch.name
                        )));
                    }
                    1 => {}
                    _ => {
                        return Err(invalid(format!(
                            "patch {} claims internal face {face:?}",
                            patch.name
                        )));
                    }
                }
                if let Some(first) = claims.insert(sorted_key(*face), patch_index) {
                    return Err(invalid(format!(
                        "face {face:?} is on patches {} and {}",
                        self.patches[first].name, patch.name
                    )));
                }
            }
        }
        drop(incidence);
        let mut members = vec![Vec::new(); self.patches.len()];
        for (cell, key, vertices) in boundary {
            let patch = *claims.get(&key).ok_or_else(|| {
                invalid(format!(
                    "boundary face {vertices:?} of cell {cell} is on no patch"
                ))
            })?;
            members[patch].push((cell, key, vertices));
        }
        for faces in &mut members {
            faces.sort_unstable_by_key(|(cell, key, _)| (*cell, *key));
        }
        let positions = self
            .patches
            .iter()
            .enumerate()
            .map(|(index, patch)| (patch.name.as_str(), index))
            .collect::<BTreeMap<_, _>>();
        let mut patch_faces = members
            .iter()
            .map(|faces| {
                faces
                    .iter()
                    .map(|(cell, _, vertices)| (*cell, *vertices))
                    .collect::<Vec<_>>()
            })
            .collect::<Vec<_>>();
        drop(members);
        for (first, patch) in self.patches.iter().enumerate() {
            let PatchKind::Cyclic {
                neighbour,
                transform,
                ..
            } = &patch.kind
            else {
                continue;
            };
            let second = positions[neighbour.as_str()];
            if second < first {
                continue;
            }
            patch_faces[second] = self.match_mates(
                &patch_faces[first],
                &patch_faces[second],
                transform,
                &patch.name,
                neighbour,
            )?;
        }

        let mut patches = Vec::with_capacity(self.patches.len());
        for (patch, faces) in self.patches.iter().zip(&patch_faces) {
            let start_face = quads.len();
            for (cell, vertices) in faces {
                quads.push(vertices.map(L::from_index));
                owner.push(L::from_index(*cell));
            }
            let (transform, rotation_axis, rotation_centre, separation_vector, match_tolerance) =
                match &patch.kind {
                    PatchKind::Cyclic {
                        transform: CyclicTransform::Translational { separation_m },
                        match_tolerance,
                        ..
                    } => (
                        Some("translational"),
                        None,
                        None,
                        Some(*separation_m),
                        *match_tolerance,
                    ),
                    PatchKind::Cyclic {
                        transform: CyclicTransform::Rotational { axis, centre_m, .. },
                        match_tolerance,
                        ..
                    } => (
                        Some("rotational"),
                        Some(*axis),
                        Some(*centre_m),
                        None,
                        *match_tolerance,
                    ),
                    PatchKind::CyclicAmi { .. } => (Some("noOrdering"), None, None, None, None),
                    _ => (None, None, None, None, None),
                };
            patches.push(BoundaryPatch {
                name: patch.name.clone(),
                patch_type: patch.kind.openfoam_type().to_string(),
                start_face,
                n_faces: faces.len(),
                neighbour_patch: patch.kind.neighbour().map(str::to_string),
                transform: transform.map(str::to_string),
                rotation_axis,
                rotation_centre,
                separation_vector,
                match_tolerance,
            });
        }
        let face_zones = self.face_zones_of(&quads)?;
        let mesh = PolyMesh {
            points: self.points.clone(),
            connectivity: L::connectivity(Topology {
                faces: FaceList::Quads(quads),
                owner,
                neighbour,
            }),
            patches,
            cell_zones: self.cell_zones.clone(),
            file_sha256: BTreeMap::new(),
            poly_mesh_sha256: String::new(),
        };
        mesh.validate()?;
        mesh.validate_face_zones(&face_zones)?;
        Ok((mesh, face_zones))
    }

    /// The face zones as poly-view face labels with the flip of each quad's orientation.
    fn face_zones_of<L: Label>(&self, quads: &[[L; 4]]) -> Result<FaceZones, MeshIoError> {
        let mut face_zones = FaceZones::new();
        if self.face_zones.is_empty() {
            return Ok(face_zones);
        }
        let stored = |label: usize| quads[label].map(Label::index);
        let labels = (0..quads.len())
            .map(|label| (sorted_key(stored(label)), label))
            .collect::<HashMap<_, _>>();
        for (name, zone_quads) in &self.face_zones {
            let mut zone = FaceZone::default();
            for quad in zone_quads {
                let label = *labels.get(&sorted_key(*quad)).ok_or_else(|| {
                    invalid(format!("face zone {name} quad {quad:?} is not a mesh face"))
                })?;
                let flip = if same_cycle(stored(label), *quad) {
                    false
                } else if same_cycle(stored(label), reversed(*quad)) {
                    true
                } else {
                    return Err(invalid(format!(
                        "face zone {name} quad {quad:?} is not a cycle of face {label}"
                    )));
                };
                zone.faces.push(label);
                zone.flip_map.push(flip);
            }
            face_zones.insert(name.clone(), zone);
        }
        Ok(face_zones)
    }
}

/// The patches' faces of a hexahedral poly view, in patch order: the boundary faces
/// `HexMesh::poly_mesh` oriented out of their owners, read back.
pub fn poly_patch_faces(mesh: &PolyMesh) -> Result<PatchFaces, MeshIoError> {
    mesh.patches
        .iter()
        .map(|patch| {
            (patch.start_face..patch.start_face + patch.n_faces)
                .map(|face| {
                    let vertices = mesh.face(face);
                    if vertices.len() != 4 {
                        return Err(invalid(format!(
                            "patch {} face {face} is not a quad",
                            patch.name
                        )));
                    }
                    Ok((
                        mesh.owner(face),
                        std::array::from_fn(|corner| vertices.get(corner)),
                    ))
                })
                .collect()
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fixtures::{annular_sector, synthetic_section, two_region_annulus};
    use crate::openfoam::check_cyclic_order;

    /// Internal faces as `(owner, neighbour, vertices)` and the patches' faces.
    type Inventory = (Vec<(usize, usize, [usize; 4])>, PatchFaces);

    /// The hash-indexed inventory before order 048: the reference the incidence inventory must
    /// match face for face, label for label and error for error.
    fn reference_poly_view(mesh: &HexMesh) -> Result<Inventory, MeshIoError> {
        mesh.validate()?;
        struct Record {
            vertices: [usize; 4],
            key: [usize; 4],
            owner: usize,
            neighbour: Option<usize>,
        }
        let mut index = HashMap::<[usize; 4], usize>::new();
        let mut records = Vec::<Record>::new();
        for (cell, vertices) in mesh.cells.iter().enumerate() {
            for local in HEX_FACES {
                let face = local.map(|vertex| vertices[vertex]);
                let key = sorted_key(face);
                if let Some(record) = index.get(&key).copied() {
                    let record = &mut records[record];
                    if record.neighbour.is_some() || record.owner == cell {
                        return Err(invalid(format!(
                            "face {key:?} belongs to more than two cell sides"
                        )));
                    }
                    record.neighbour = Some(cell);
                } else {
                    index.insert(key, records.len());
                    records.push(Record {
                        vertices: face,
                        key,
                        owner: cell,
                        neighbour: None,
                    });
                }
            }
        }
        let mut internal = records
            .iter()
            .filter_map(|record| {
                record
                    .neighbour
                    .map(|neighbour| (record.owner, neighbour, record.key, record.vertices))
            })
            .collect::<Vec<_>>();
        internal.sort_unstable_by_key(|(owner, neighbour, key, _)| (*owner, *neighbour, *key));
        let mut claimed = vec![usize::MAX; records.len()];
        for (patch_index, patch) in mesh.patches.iter().enumerate() {
            for face in &patch.faces {
                let record = *index.get(&sorted_key(*face)).ok_or_else(|| {
                    invalid(format!(
                        "patch {} face {face:?} is not a face of any cell",
                        patch.name
                    ))
                })?;
                if records[record].neighbour.is_some() {
                    return Err(invalid(format!(
                        "patch {} claims internal face {face:?}",
                        patch.name
                    )));
                }
                if claimed[record] != usize::MAX {
                    return Err(invalid(format!(
                        "face {face:?} is on patches {} and {}",
                        mesh.patches[claimed[record]].name, patch.name
                    )));
                }
                claimed[record] = patch_index;
            }
        }
        let mut members = vec![Vec::new(); mesh.patches.len()];
        for (record_index, record) in records.iter().enumerate() {
            if record.neighbour.is_some() {
                continue;
            }
            let patch = claimed[record_index];
            if patch == usize::MAX {
                return Err(invalid(format!(
                    "boundary face {:?} of cell {} is on no patch",
                    record.vertices, record.owner
                )));
            }
            members[patch].push((record.owner, record.key, record.vertices));
        }
        for faces in &mut members {
            faces.sort_unstable_by_key(|(owner, key, _)| (*owner, *key));
        }
        let positions = mesh
            .patches
            .iter()
            .enumerate()
            .map(|(index, patch)| (patch.name.as_str(), index))
            .collect::<BTreeMap<_, _>>();
        let mut patches = members
            .iter()
            .map(|faces| faces.iter().map(|(o, _, v)| (*o, *v)).collect::<Vec<_>>())
            .collect::<Vec<_>>();
        for (first, patch) in mesh.patches.iter().enumerate() {
            let PatchKind::Cyclic {
                neighbour,
                transform,
                ..
            } = &patch.kind
            else {
                continue;
            };
            let second = positions[neighbour.as_str()];
            if second < first {
                continue;
            }
            patches[second] = mesh.match_mates(
                &patches[first],
                &patches[second],
                transform,
                &patch.name,
                neighbour,
            )?;
        }
        Ok((
            internal
                .into_iter()
                .map(|(owner, neighbour, _, vertices)| (owner, neighbour, vertices))
                .collect(),
            patches,
        ))
    }

    /// The incidence inventory's internal faces and patch faces, or its error text.
    fn inventory(mesh: &HexMesh) -> Result<Inventory, String> {
        let (poly, _) = mesh.poly_mesh().map_err(|error| error.to_string())?;
        let internal = (0..poly.internal_face_count())
            .map(|face| {
                let vertices = poly.face(face);
                (
                    poly.owner(face),
                    poly.neighbour(face),
                    std::array::from_fn(|corner| vertices.get(corner)),
                )
            })
            .collect();
        Ok((internal, poly_patch_faces(&poly).unwrap()))
    }

    /// The same hexahedra with points and cells listed in another order and patch faces rotated.
    fn shuffled(mesh: &HexMesh) -> HexMesh {
        let count = mesh.points.len();
        let coprime = |mut a: usize, mut b: usize| {
            while b != 0 {
                (a, b) = (b, a % b);
            }
            a == 1
        };
        let stride = (7..).find(|stride| coprime(*stride, count)).unwrap();
        let new_label = |point: usize| (point * stride + 13) % count;
        let mut points = vec![Point3::ZERO; count];
        for (point, value) in mesh.points.iter().enumerate() {
            points[new_label(point)] = *value;
        }
        let mut cells = mesh
            .cells
            .iter()
            .map(|cell| cell.map(new_label))
            .collect::<Vec<_>>();
        cells.reverse();
        let cell_count = cells.len();
        HexMesh {
            points: points.into(),
            cells,
            patches: mesh
                .patches
                .iter()
                .map(|patch| HexPatch {
                    name: patch.name.clone(),
                    kind: patch.kind.clone(),
                    faces: patch
                        .faces
                        .iter()
                        .rev()
                        .map(|face| [face[1], face[2], face[3], face[0]].map(new_label))
                        .collect(),
                })
                .collect(),
            cell_zones: mesh
                .cell_zones
                .iter()
                .map(|(name, cells)| {
                    (
                        name.clone(),
                        cells.iter().map(|cell| cell_count - 1 - cell).collect(),
                    )
                })
                .collect::<BTreeMap<_, _>>()
                .into(),
            face_zones: mesh
                .face_zones
                .iter()
                .map(|(name, faces)| {
                    (
                        name.clone(),
                        faces.iter().map(|face| face.map(new_label)).collect(),
                    )
                })
                .collect(),
        }
    }

    #[test]
    fn the_incidence_inventory_equals_the_hash_indexed_one_face_for_face() {
        let (_, section) = synthetic_section();
        let mut meshes = vec![
            annular_sector([3, 4, 5]),
            annular_sector([1, 1, 1]),
            two_region_annulus(),
            HexMesh::from_section(&section).unwrap(),
        ];
        let shuffled_meshes = meshes.iter().map(shuffled).collect::<Vec<_>>();
        meshes.extend(shuffled_meshes);
        for mesh in &meshes {
            let expected = reference_poly_view(mesh).map_err(|error| error.to_string());
            assert!(expected.is_ok(), "{expected:?}");
            assert_eq!(inventory(mesh), expected);
        }
    }

    #[test]
    fn the_incidence_inventory_fails_as_the_hash_indexed_one() {
        type Mutation = fn(&mut HexMesh);
        let cases: [(&str, Mutation); 8] = [
            ("boundary face on no patch", |m| {
                _ = m.patches[0].faces.pop()
            }),
            ("face on two patches", |m| {
                let face = m.patches[0].faces[0];
                m.patches[1].faces.push(face);
            }),
            ("patch face of no cell", |m| {
                let face = m.patches[0].faces[0];
                m.patches[0].faces[1] = [face[0], face[1], face[2], m.cells[5][6]];
            }),
            ("patch claims an internal face", |m| {
                let cell = m.cells[0];
                m.patches[2]
                    .faces
                    .push(HEX_FACES[1].map(|corner| cell[corner]));
            }),
            ("patch face listed twice", |m| {
                let face = m.patches[3].faces[1];
                m.patches[3]
                    .faces
                    .push([face[2], face[3], face[0], face[1]]);
            }),
            ("a face on three cell sides", |m| {
                let cell = m.cells[1];
                m.cells.push([
                    cell[4], cell[5], cell[6], cell[7], cell[0], cell[1], cell[2], cell[3],
                ]);
            }),
            ("two faces on three sides", |m| {
                let (first, second) = (m.cells[2], m.cells[0]);
                m.cells.push(first);
                m.cells.push(second);
            }),
            ("a degenerate patch face", |m| {
                let face = m.patches[1].faces[0];
                m.patches[1].faces[0] = [face[0], face[0], face[1], face[2]];
            }),
        ];
        for (name, mutate) in cases {
            for base in [annular_sector([2, 3, 2]), annular_sector([3, 1, 2])] {
                let mut mesh = base.clone();
                mutate(&mut mesh);
                let expected = reference_poly_view(&mesh).map_err(|error| error.to_string());
                assert!(expected.is_err(), "{name}");
                assert_eq!(inventory(&mesh), expected, "{name}");
            }
        }
    }

    #[test]
    fn labels_are_narrow_and_points_and_zones_shared_with_the_hex_mesh() {
        let sector = annular_sector([3, 4, 5]);
        let (mesh, _) = sector.poly_mesh().unwrap();
        assert!(mesh.connectivity.is_narrow());
        assert!(matches!(
            &mesh.connectivity,
            crate::Connectivity::Narrow(Topology {
                faces: FaceList::Quads(_),
                ..
            })
        ));
        assert!(std::ptr::eq(mesh.points.as_ptr(), sector.points.as_ptr()));
        assert!(std::ptr::eq(&*mesh.cell_zones, &*sector.cell_zones));
        let mut wide = mesh.clone();
        wide.connectivity = mesh.connectivity.widened();
        wide.validate().unwrap();
        assert_eq!(
            poly_patch_faces(&wide).unwrap(),
            poly_patch_faces(&mesh).unwrap()
        );
    }

    #[test]
    fn sector_poly_view_is_upper_triangular_with_rotational_mates() {
        let sector = annular_sector([3, 4, 5]);
        let (mesh, zones) = sector.poly_mesh().unwrap();
        assert!(zones.is_empty());
        assert_eq!(mesh.cell_count(), 60);
        assert_eq!(
            mesh.internal_face_count(),
            2 * 4 * 5 + 3 * 3 * 5 + 3 * 4 * 4
        );
        let first = mesh.patch("periodic1").unwrap();
        let second = mesh.patch("periodic2").unwrap();
        assert_eq!(first.transform.as_deref(), Some("rotational"));
        assert_eq!(first.rotation_axis, Some(Point3::new(0.0, 0.0, 1.0)));
        assert_eq!(second.rotation_centre, Some(Point3::ZERO));
        assert_eq!(first.n_faces, second.n_faces);
        check_cyclic_order(&mesh).unwrap();
        let rotation = CyclicTransform::Rotational {
            axis: Point3::new(0.0, 0.0, 1.0),
            centre_m: Point3::ZERO,
            angle_rad: std::f64::consts::TAU / 36.0,
        };
        for offset in 0..first.n_faces {
            let owner = mesh.face(first.start_face + offset);
            let mate = mesh.face(second.start_face + offset);
            for vertex in 0..4 {
                let image = rotation.apply(mesh.points[owner.get(vertex)]);
                assert!((image - mesh.points[mate.get((4 - vertex) % 4)]).norm() < 1e-15);
            }
        }
        for face in 0..mesh.internal_face_count() {
            assert!(mesh.owner(face) < mesh.neighbour(face));
        }
    }

    #[test]
    fn ami_pair_keeps_independent_lattices_and_the_face_zone_orientation() {
        let annulus = two_region_annulus();
        let (mesh, zones) = annulus.poly_mesh().unwrap();
        let inner = mesh.patch("interface_inner").unwrap();
        let outer = mesh.patch("interface_outer").unwrap();
        assert_eq!(inner.patch_type, "cyclicAMI");
        assert_eq!(inner.transform.as_deref(), Some("noOrdering"));
        assert_eq!((inner.n_faces, outer.n_faces), (36 * 5, 40 * 5));
        let zone = &zones["interface"];
        assert_eq!(zone.faces.len(), 36 * 5);
        assert!(
            zone.faces
                .iter()
                .all(|face| (inner.start_face..inner.start_face + inner.n_faces).contains(face))
        );
        let interface = &annulus.face_zones["interface"];
        let flipped =
            zone.faces
                .iter()
                .zip(&zone.flip_map)
                .zip(interface)
                .all(|((face, flip), given)| {
                    let face = mesh.face(*face);
                    let stored = std::array::from_fn(|corner| face.get(corner));
                    *flip == !same_cycle(stored, *given)
                });
        assert!(flipped);
        assert_eq!(
            mesh.cell_zones["inner"].len() + mesh.cell_zones["outer"].len(),
            mesh.cell_count()
        );
    }

    #[test]
    fn every_boundary_face_needs_exactly_one_patch_and_cyclic_halves_must_match() {
        let mut missing = annular_sector([2, 2, 2]);
        missing.patches[0].faces.pop();
        assert!(
            missing
                .poly_mesh()
                .unwrap_err()
                .to_string()
                .contains("on no patch")
        );

        let mut twice = annular_sector([2, 2, 2]);
        let face = twice.patches[0].faces[0];
        twice.patches[1].faces.push(face);
        assert!(
            twice
                .poly_mesh()
                .unwrap_err()
                .to_string()
                .contains("on patches")
        );

        let mut skewed = annular_sector([2, 2, 2]);
        if let PatchKind::Cyclic { transform, .. } = &mut skewed.patches[5].kind {
            *transform = CyclicTransform::Rotational {
                axis: Point3::new(0.0, 0.0, 1.0),
                centre_m: Point3::ZERO,
                angle_rad: -0.2,
            };
        }
        assert!(
            skewed
                .poly_mesh()
                .unwrap_err()
                .to_string()
                .contains("not the inverse")
        );

        let mut moved = annular_sector([2, 2, 2]);
        let point = moved.patches[5].faces[0][0];
        moved.points[point].z += 1e-6;
        let (mesh, _) = moved.poly_mesh().unwrap();
        let error = check_cyclic_order(&mesh).unwrap_err().to_string();
        assert!(error.contains("not mates face for face"), "{error}");
    }

    #[test]
    fn a_repeated_cell_vertex_is_refused_as_before() {
        let mut mesh = annular_sector([2, 2, 2]);
        mesh.cells[3][5] = mesh.cells[3][1];
        assert_eq!(
            mesh.validate().unwrap_err().to_string(),
            "invalid mesh: cell 3 repeats a vertex"
        );
    }
}
