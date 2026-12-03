//! Semantic identity of polyMeshes: the label-independent semantic hash
//! (NFR-2) and the `diff` verb's comparison under one numbering.

use std::collections::BTreeSet;

use opengrid_geom::Point3;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::spatial::PointGrid;
use crate::topology::{FaceLabels, Label};
use crate::{BoundaryPatch, FaceZones, MeshCounts, PolyMesh};

/// Coordinates enter the semantic hash rounded to 1e-12 m (AR-8).
const SEMANTIC_QUANTUM_M: f64 = 1e-12;

fn quantize(value: f64) -> i64 {
    (value / SEMANTIC_QUANTUM_M).round() as i64
}

fn quantized(point: Point3) -> [i64; 3] {
    [quantize(point.x), quantize(point.y), quantize(point.z)]
}

/// The lexicographically smallest rotation of a cycle, keeping (`oriented`)
/// or ignoring its direction.
fn canonical_cycle<T: Ord + Copy>(values: &[T], oriented: bool) -> Vec<T> {
    let count = values.len();
    let mut best: Option<Vec<T>> = None;
    let mut consider = |sequence: Vec<T>| {
        if best.as_ref().is_none_or(|current| sequence < *current) {
            best = Some(sequence);
        }
    };
    for shift in 0..count {
        consider(
            (0..count)
                .map(|index| values[(shift + index) % count])
                .collect(),
        );
        if !oriented {
            consider(
                (0..count)
                    .map(|index| values[(shift + count - index) % count])
                    .collect(),
            );
        }
    }
    best.unwrap_or_default()
}

/// Every cell's distinct point labels, ascending, in cell order: the cells of a poly view by their
/// faces, through a cell-to-face incidence in compressed rows (no set per cell).
fn for_each_cell_points(mesh: &PolyMesh, visit: impl FnMut(usize, &[usize])) {
    if mesh.face_count() <= u32::MAX as usize {
        cell_points_with::<u32>(mesh, visit);
    } else {
        cell_points_with::<usize>(mesh, visit);
    }
}

fn cell_points_with<F: Label>(mesh: &PolyMesh, mut visit: impl FnMut(usize, &[usize])) {
    let cells = mesh.cell_count();
    let (faces, internal) = (mesh.face_count(), mesh.internal_face_count());
    let mut starts = vec![0_usize; cells + 1];
    for face in 0..faces {
        starts[mesh.owner(face) + 1] += 1;
    }
    for face in 0..internal {
        starts[mesh.neighbour(face) + 1] += 1;
    }
    for cell in 0..cells {
        starts[cell + 1] += starts[cell];
    }
    let mut incident = vec![F::default(); starts[cells]];
    for (face, cell) in (0..faces)
        .map(|face| (face, mesh.owner(face)))
        .chain((0..internal).map(|face| (face, mesh.neighbour(face))))
    {
        incident[starts[cell]] = F::from_index(face);
        starts[cell] += 1;
    }
    starts.copy_within(0..cells, 1);
    starts[0] = 0;
    let mut points = Vec::new();
    for cell in 0..cells {
        points.clear();
        for face in &incident[starts[cell]..starts[cell + 1]] {
            points.extend(mesh.face(face.index()).iter());
        }
        points.sort_unstable();
        points.dedup();
        visit(cell, &points);
    }
}

/// A SHA-256 fed through a staging buffer: the same digest as one `update` per value, without the
/// call per value.
struct Staged {
    digest: Sha256,
    staged: Vec<u8>,
}

impl Staged {
    const BYTES: usize = 1 << 16;

    fn new() -> Self {
        Self {
            digest: Sha256::new(),
            staged: Vec::with_capacity(Self::BYTES),
        }
    }

    #[inline]
    fn bytes(&mut self, bytes: &[u8]) {
        if self.staged.len() + bytes.len() > Self::BYTES {
            self.digest.update(&self.staged);
            self.staged.clear();
        }
        self.staged.extend_from_slice(bytes);
    }

    #[inline]
    fn u64(&mut self, value: u64) {
        self.bytes(&value.to_le_bytes());
    }

    #[inline]
    fn coordinates(&mut self, value: [i64; 3]) {
        for component in value {
            self.bytes(&component.to_le_bytes());
        }
    }

    fn vector(&mut self, vector: Option<Point3>) {
        match vector {
            Some(vector) => {
                self.bytes(&[1]);
                self.coordinates(quantized(vector));
            }
            None => self.bytes(&[0]),
        }
    }

    fn text(&mut self, value: &str) {
        self.u64(value.len() as u64);
        self.bytes(value.as_bytes());
    }

    fn finish(mut self) -> String {
        self.digest.update(&self.staged);
        hex::encode(self.digest.finalize())
    }
}

/// The mesh's distinct rounded coordinates, ascending, and every point's rank among them. Ranks
/// start at 1 so that 0 can pad a shorter rank sequence, which then sorts first as a shorter list
/// does; rank order is coordinate order, so sequences of ranks sort as the coordinate lists do.
struct Ranks<R> {
    coordinates: Vec<[i64; 3]>,
    of_point: Vec<R>,
}

impl<R: Label> Ranks<R> {
    fn new(points: &[Point3]) -> Self {
        let mut sorted = points
            .iter()
            .enumerate()
            .map(|(point, value)| (quantized(*value), R::from_index(point)))
            .collect::<Vec<_>>();
        sorted.sort_unstable();
        let mut coordinates = Vec::new();
        let mut of_point = vec![R::default(); points.len()];
        for (value, point) in sorted {
            if coordinates.last() != Some(&value) {
                coordinates.push(value);
            }
            of_point[point.index()] = R::from_index(coordinates.len());
        }
        Self {
            coordinates,
            of_point,
        }
    }

    #[inline]
    fn of(&self, point: usize) -> R {
        self.of_point[point]
    }

    /// Feed the coordinates of a rank sequence (its zero padding excluded) with its length.
    fn digest(&self, digest: &mut Staged, sequence: &[R]) {
        digest.u64(sequence.len() as u64);
        for rank in sequence {
            digest.coordinates(self.coordinates[rank.index() - 1]);
        }
    }
}

/// Rank sequences, each with a tag (the item it came from), zero-padded to `W` while none is
/// longer and in compressed rows once one is.
enum Sequences<R, T, const W: usize> {
    Fixed(Vec<([R; W], T)>),
    Rows {
        starts: Vec<usize>,
        ranks: Vec<R>,
        tags: Vec<T>,
    },
}

impl<R: Label, T: Ord + Copy, const W: usize> Sequences<R, T, W> {
    fn with_capacity(capacity: usize) -> Self {
        Self::Fixed(Vec::with_capacity(capacity))
    }

    fn push(&mut self, sequence: &[R], tag: T) {
        if let Self::Fixed(fixed) = self {
            if sequence.len() <= W {
                let mut key = [R::default(); W];
                key[..sequence.len()].copy_from_slice(sequence);
                fixed.push((key, tag));
                return;
            }
            let mut starts = Vec::with_capacity(fixed.len() + 2);
            let mut ranks = Vec::new();
            let mut tags = Vec::with_capacity(fixed.len() + 1);
            starts.push(0);
            for (key, tag) in fixed.drain(..) {
                ranks.extend(key.iter().copied().take_while(|rank| rank.index() > 0));
                starts.push(ranks.len());
                tags.push(tag);
            }
            *self = Self::Rows {
                starts,
                ranks,
                tags,
            };
        }
        if let Self::Rows {
            starts,
            ranks,
            tags,
        } = self
        {
            ranks.extend_from_slice(sequence);
            starts.push(ranks.len());
            tags.push(tag);
        }
    }

    fn len(&self) -> usize {
        match self {
            Self::Fixed(fixed) => fixed.len(),
            Self::Rows { tags, .. } => tags.len(),
        }
    }

    /// Visit every sequence (padding excluded) in ascending order, ties by tag.
    fn visit_sorted(self, mut visit: impl FnMut(T, &[R])) {
        match self {
            Self::Fixed(mut fixed) => {
                fixed.sort_unstable();
                for (key, tag) in fixed {
                    let length = key.iter().take_while(|rank| rank.index() > 0).count();
                    visit(tag, &key[..length]);
                }
            }
            Self::Rows {
                starts,
                ranks,
                tags,
            } => {
                let row = |item: usize| &ranks[starts[item]..starts[item + 1]];
                let mut order = (0..tags.len()).collect::<Vec<_>>();
                order.sort_unstable_by(|left, right| {
                    row(*left)
                        .cmp(row(*right))
                        .then(tags[*left].cmp(&tags[*right]))
                });
                for item in order {
                    visit(tags[item], row(item));
                }
            }
        }
    }
}

/// The lexicographically smallest rotation of `values` (or of its reversal too, unless
/// `oriented`) into `best`, as `canonical_cycle` chooses it.
fn canonical_into<T: Ord + Copy>(
    values: &[T],
    oriented: bool,
    best: &mut Vec<T>,
    candidate: &mut Vec<T>,
) {
    let count = values.len();
    best.clear();
    let mut first = true;
    for shift in 0..count {
        for reversed in [false, true] {
            if reversed && oriented {
                continue;
            }
            candidate.clear();
            candidate.extend((0..count).map(|index| {
                if reversed {
                    values[(shift + count - index) % count]
                } else {
                    values[(shift + index) % count]
                }
            }));
            if first || *candidate < *best {
                std::mem::swap(best, candidate);
                first = false;
            }
        }
    }
}

/// Feed the canonical cycles of `faces` (each face's labels, reversed when flagged), sorted: their
/// count, then each cycle's length and coordinates.
fn digest_cycles<R: Label>(
    digest: &mut Staged,
    mesh: &PolyMesh,
    ranks: &Ranks<R>,
    faces: impl ExactSizeIterator<Item = (usize, bool)>,
    oriented: bool,
) {
    let mut cycles = Sequences::<R, (), 4>::with_capacity(faces.len());
    let (mut values, mut best, mut candidate) = (Vec::new(), Vec::new(), Vec::new());
    for (face, flip) in faces {
        values.clear();
        values.extend(mesh.face(face).iter().map(|point| ranks.of(point)));
        if flip {
            values.reverse();
        }
        canonical_into(&values, oriented, &mut best, &mut candidate);
        cycles.push(&best, ());
    }
    digest.u64(cycles.len() as u64);
    cycles.visit_sorted(|(), cycle| ranks.digest(digest, cycle));
}

/// SHA-256 of the sorted canonical inventory: cells as sorted vertex
/// coordinates, internal faces as undirected vertex cycles, each patch's
/// type, coupling and outward vertex cycles, and zone memberships, all in
/// coordinates rounded to 1e-12 m. It is independent of point, face and cell
/// numbering and of face order inside a patch.
pub fn poly_mesh_semantic_sha256(mesh: &PolyMesh, face_zones: &FaceZones) -> String {
    if mesh.points.len() < u32::MAX as usize {
        semantic_sha256::<u32>(mesh, face_zones)
    } else {
        semantic_sha256::<usize>(mesh, face_zones)
    }
}

fn semantic_sha256<R: Label>(mesh: &PolyMesh, face_zones: &FaceZones) -> String {
    let ranks = Ranks::<R>::new(&mesh.points);
    let mut digest = Staged::new();
    digest.bytes(b"opengrid-poly-mesh-semantic-v1\0");
    let cells = mesh.cell_count();
    let mut signatures = Sequences::<R, usize, 8>::with_capacity(cells);
    let mut signature = Vec::new();
    for_each_cell_points(mesh, |cell, points| {
        signature.clear();
        signature.extend(points.iter().map(|point| ranks.of(*point)));
        signature.sort_unstable();
        signatures.push(&signature, cell);
    });
    digest.u64(cells as u64);
    let mut rank = vec![0_u64; cells];
    let mut position = 0_u64;
    signatures.visit_sorted(|cell, signature| {
        ranks.digest(&mut digest, signature);
        rank[cell] = position;
        position += 1;
    });
    digest_cycles(
        &mut digest,
        mesh,
        &ranks,
        (0..mesh.internal_face_count()).map(|face| (face, false)),
        false,
    );
    digest.u64(mesh.patches.len() as u64);
    for patch in &mesh.patches {
        digest.text(&patch.name);
        digest.text(&patch.patch_type);
        digest.text(patch.neighbour_patch.as_deref().unwrap_or(""));
        digest.text(patch.transform.as_deref().unwrap_or(""));
        digest.vector(patch.rotation_axis);
        digest.vector(patch.rotation_centre);
        digest.vector(patch.separation_vector);
        digest.bytes(&patch.match_tolerance.unwrap_or(0.0).to_bits().to_le_bytes());
        digest_cycles(
            &mut digest,
            mesh,
            &ranks,
            (patch.start_face..patch.start_face + patch.n_faces).map(|face| (face, false)),
            true,
        );
    }
    digest.u64(mesh.cell_zones.len() as u64);
    for (name, cells) in mesh.cell_zones.iter() {
        digest.text(name);
        let mut ranks = cells.iter().map(|cell| rank[*cell]).collect::<Vec<_>>();
        ranks.sort_unstable();
        digest.u64(ranks.len() as u64);
        for value in ranks {
            digest.u64(value);
        }
    }
    digest.u64(face_zones.len() as u64);
    for (name, zone) in face_zones {
        digest.text(name);
        digest_cycles(
            &mut digest,
            mesh,
            &ranks,
            zone.faces
                .iter()
                .copied()
                .zip(zone.flip_map.iter().copied()),
            true,
        );
    }
    digest.finish()
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct SetMatch {
    pub matched: usize,
    pub only_a: usize,
    pub only_b: usize,
}

impl SetMatch {
    pub(crate) fn equal(&self) -> bool {
        self.only_a == 0 && self.only_b == 0
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct PatchSummary {
    pub patch_type: String,
    pub n_faces: usize,
    pub neighbour_patch: Option<String>,
    pub transform: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct PatchDiff {
    pub name: String,
    pub a: Option<PatchSummary>,
    pub b: Option<PatchSummary>,
    /// Faces of `a`'s patch found, with their outward orientation, in `b`'s.
    pub faces: SetMatch,
    pub equal: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ZoneDiff {
    pub name: String,
    pub a: Option<usize>,
    pub b: Option<usize>,
    pub members: SetMatch,
    pub equal: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct PointMatch {
    pub matched: usize,
    pub unmatched_a: usize,
    pub unmatched_b: usize,
    /// Points of `a` that matched two different points of `b`.
    pub conflicts: usize,
    pub max_distance_m: f64,
}

/// The typed report of `opengrid diff`: `a` mapped into `b`'s numbering
/// through cells whose centroids and vertices agree within the tolerance.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MeshDiff {
    pub identical: bool,
    pub tolerance_m: f64,
    pub semantic_sha256_a: String,
    pub semantic_sha256_b: String,
    pub counts_a: MeshCounts,
    pub counts_b: MeshCounts,
    pub points: PointMatch,
    pub cells: SetMatch,
    pub internal_faces: SetMatch,
    pub patches: Vec<PatchDiff>,
    pub cell_zones: Vec<ZoneDiff>,
    pub face_zones: Vec<ZoneDiff>,
    pub differences: Vec<String>,
}

pub fn mesh_counts(mesh: &PolyMesh) -> MeshCounts {
    MeshCounts {
        points: mesh.points.len(),
        faces: mesh.face_count(),
        internal_faces: mesh.internal_face_count(),
        cells: mesh.cell_count(),
    }
}

fn summary(patch: &BoundaryPatch) -> PatchSummary {
    PatchSummary {
        patch_type: patch.patch_type.clone(),
        n_faces: patch.n_faces,
        neighbour_patch: patch.neighbour_patch.clone(),
        transform: patch.transform.clone(),
    }
}

fn vectors_agree(first: Option<Point3>, second: Option<Point3>, tolerance: f64) -> bool {
    match (first, second) {
        (Some(first), Some(second)) => (first - second).norm() <= tolerance,
        (None, None) => true,
        _ => false,
    }
}

/// Every cell's distinct point labels, ascending, in compressed rows (32-bit while the labels fit).
struct CellPoints {
    starts: Vec<usize>,
    narrow: Vec<u32>,
    wide: Vec<usize>,
}

impl CellPoints {
    fn new(mesh: &PolyMesh) -> Self {
        let narrow = mesh.points.len() <= u32::MAX as usize;
        let mut rows = Self {
            starts: Vec::with_capacity(mesh.cell_count() + 1),
            narrow: Vec::new(),
            wide: Vec::new(),
        };
        rows.starts.push(0);
        for_each_cell_points(mesh, |_, points| {
            if narrow {
                rows.narrow.extend(points.iter().map(|point| *point as u32));
            } else {
                rows.wide.extend_from_slice(points);
            }
            rows.starts.push(rows.narrow.len() + rows.wide.len());
        });
        rows
    }

    fn len(&self) -> usize {
        self.starts.len() - 1
    }

    #[inline]
    fn get(&self, cell: usize) -> FaceLabels<'_> {
        let range = self.starts[cell]..self.starts[cell + 1];
        if self.wide.is_empty() {
            FaceLabels::Narrow(&self.narrow[range])
        } else {
            FaceLabels::Wide(&self.wide[range])
        }
    }
}

/// Distinct label lists (faces by their sorted labels or by their canonical cycles): the
/// `BTreeSet<Vec<usize>>` the comparison used, as sorted keys padded to `W` labels with the largest
/// label `L` stores (never a point label), or as lists once one is longer.
enum LabelLists<L, const W: usize> {
    Fixed(Vec<[L; W]>),
    Lists(Vec<Vec<usize>>),
}

impl<L: Label, const W: usize> LabelLists<L, W> {
    fn new() -> Self {
        Self::Fixed(Vec::new())
    }

    fn insert(&mut self, list: &[usize]) {
        if let Self::Fixed(fixed) = self {
            if list.len() <= W {
                let mut key = [L::from_index(L::MAX); W];
                for (slot, label) in key.iter_mut().zip(list) {
                    *slot = L::from_index(*label);
                }
                fixed.push(key);
                return;
            }
            *self = Self::Lists(fixed.drain(..).map(|key| Self::unpadded(&key)).collect());
        }
        if let Self::Lists(lists) = self {
            lists.push(list.to_vec());
        }
    }

    fn unpadded(key: &[L; W]) -> Vec<usize> {
        key.iter()
            .map(|label| label.index())
            .take_while(|label| *label != L::MAX)
            .collect()
    }

    fn into_lists(self) -> Vec<Vec<usize>> {
        match self {
            Self::Fixed(fixed) => fixed.iter().map(Self::unpadded).collect(),
            Self::Lists(lists) => lists,
        }
    }

    /// `|a|`, `|b|` and `|a ∩ b|` as sets: the counts `BTreeSet::intersection` gave.
    fn compare(self, other: Self) -> SetMatch {
        match (self, other) {
            (Self::Fixed(first), Self::Fixed(second)) => compare_sorted(first, second),
            (first, second) => compare_sorted(first.into_lists(), second.into_lists()),
        }
    }
}

fn compare_sorted<T: Ord>(mut first: Vec<T>, mut second: Vec<T>) -> SetMatch {
    for values in [&mut first, &mut second] {
        values.sort_unstable();
        values.dedup();
    }
    let (mut left, mut right, mut matched) = (0, 0, 0);
    while left < first.len() && right < second.len() {
        match first[left].cmp(&second[right]) {
            std::cmp::Ordering::Less => left += 1,
            std::cmp::Ordering::Greater => right += 1,
            std::cmp::Ordering::Equal => {
                matched += 1;
                left += 1;
                right += 1;
            }
        }
    }
    SetMatch {
        matched,
        only_a: first.len() - matched,
        only_b: second.len() - matched,
    }
}

/// The sets of `b`-labelled lists the comparison keys faces by: 32-bit when `b`'s labels fit.
enum FaceKeys {
    Narrow(LabelLists<u32, 4>),
    Wide(LabelLists<usize, 4>),
}

impl FaceKeys {
    fn new(b: &PolyMesh) -> Self {
        if b.points.len() < u32::MAX as usize {
            Self::Narrow(LabelLists::new())
        } else {
            Self::Wide(LabelLists::new())
        }
    }

    fn insert(&mut self, list: &[usize]) {
        match self {
            Self::Narrow(lists) => lists.insert(list),
            Self::Wide(lists) => lists.insert(list),
        }
    }

    fn compare(self, other: Self) -> SetMatch {
        match (self, other) {
            (Self::Narrow(first), Self::Narrow(second)) => first.compare(second),
            (Self::Wide(first), Self::Wide(second)) => first.compare(second),
            (first, second) => compare_sorted(first.into_lists(), second.into_lists()),
        }
    }

    fn into_lists(self) -> Vec<Vec<usize>> {
        match self {
            Self::Narrow(lists) => lists.into_lists(),
            Self::Wide(lists) => lists.into_lists(),
        }
    }
}

/// Compare `a` with `b` semantically: counts, patch inventory and types,
/// zones, point coordinates within `tolerance_m`, and connectivity once `a`
/// is renumbered into `b`.
pub fn diff_poly_meshes(
    a: &PolyMesh,
    a_zones: &FaceZones,
    b: &PolyMesh,
    b_zones: &FaceZones,
    tolerance_m: f64,
) -> MeshDiff {
    let mut differences = Vec::new();
    let (counts_a, counts_b) = (mesh_counts(a), mesh_counts(b));
    if counts_a != counts_b {
        differences.push(format!("counts differ: {counts_a:?} vs {counts_b:?}"));
    }

    let cells_a = CellPoints::new(a);
    let cells_b = CellPoints::new(b);
    let centroid = |mesh: &PolyMesh, points: FaceLabels<'_>| {
        points
            .iter()
            .fold(Point3::ZERO, |sum, point| sum + mesh.points[point])
            / points.len().max(1) as f64
    };
    let centroids_b = (0..cells_b.len())
        .map(|cell| centroid(b, cells_b.get(cell)))
        .collect::<Vec<_>>();
    let mut sizes = centroids_b
        .iter()
        .enumerate()
        .map(|(cell, centre)| {
            cells_b
                .get(cell)
                .iter()
                .map(|point| (b.points[point] - *centre).norm())
                .fold(0.0, f64::max)
        })
        .collect::<Vec<_>>();
    sizes.sort_by(f64::total_cmp);
    let cell_size = sizes
        .get(sizes.len() / 2)
        .copied()
        .unwrap_or(1.0)
        .max(tolerance_m);
    drop(sizes);
    let grid = PointGrid::new(&centroids_b, cell_size);
    let mut cell_map = vec![None; cells_a.len()];
    let mut cell_taken = vec![false; cells_b.len()];
    let mut point_map = vec![None::<usize>; a.points.len()];
    let mut conflicts = 0;
    let mut max_distance = 0.0_f64;
    let mut pairs = Vec::new();
    for (cell, mapped) in cell_map.iter_mut().enumerate() {
        let points = cells_a.get(cell);
        let centre = centroid(a, points);
        let Some(mate) = grid
            .within(centre, tolerance_m)
            .into_iter()
            .map(|(index, _)| index)
            .find(|index| !cell_taken[*index] && cells_b.get(*index).len() == points.len())
        else {
            continue;
        };
        pairs.clear();
        for point in points.iter() {
            let nearest = cells_b
                .get(mate)
                .iter()
                .map(|other| (other, (b.points[other] - a.points[point]).norm()))
                .min_by(|left, right| left.1.total_cmp(&right.1));
            match nearest {
                Some((other, distance)) if distance <= tolerance_m => {
                    pairs.push((point, other, distance))
                }
                _ => break,
            }
        }
        if pairs.len() != points.len() {
            continue;
        }
        cell_taken[mate] = true;
        *mapped = Some(mate);
        for (point, other, distance) in pairs.iter().copied() {
            max_distance = max_distance.max(distance);
            match point_map[point] {
                Some(existing) if existing != other => conflicts += 1,
                _ => point_map[point] = Some(other),
            }
        }
    }
    let (cell_count_a, cell_count_b) = (cells_a.len(), cells_b.len());
    drop(grid);
    drop((centroids_b, cells_a, cells_b, cell_taken));
    let matched_cells = cell_map.iter().flatten().count();
    let cells = SetMatch {
        matched: matched_cells,
        only_a: cell_count_a - matched_cells,
        only_b: cell_count_b - matched_cells,
    };
    if !cells.equal() {
        differences.push(format!(
            "{} cells of a and {} of b have no mate within {tolerance_m:e} m",
            cells.only_a, cells.only_b
        ));
    }
    let mut imaged = vec![false; b.points.len()];
    let mut images = 0;
    for image in point_map.iter().flatten() {
        if !std::mem::replace(&mut imaged[*image], true) {
            images += 1;
        }
    }
    drop(imaged);
    let matched_points = point_map.iter().flatten().count();
    let points = PointMatch {
        matched: matched_points,
        unmatched_a: a.points.len() - matched_points,
        unmatched_b: b.points.len().saturating_sub(images),
        conflicts,
        max_distance_m: max_distance,
    };
    if points.unmatched_a + points.unmatched_b + points.conflicts > 0 || images != matched_points {
        differences.push(format!(
            "point matching is not a bijection: {} unmatched in a, {} in b, {} conflicts",
            points.unmatched_a, points.unmatched_b, points.conflicts
        ));
    }

    let mapped_face = |face: usize, mapped: &mut Vec<usize>| -> bool {
        mapped.clear();
        for point in a.face(face).iter() {
            match point_map[point] {
                Some(image) => mapped.push(image),
                None => return false,
            }
        }
        true
    };
    let mut list = Vec::new();
    let mut internal_a = FaceKeys::new(b);
    for face in 0..a.internal_face_count() {
        if mapped_face(face, &mut list) {
            list.sort_unstable();
            internal_a.insert(&list);
        }
    }
    let mut internal_b = FaceKeys::new(b);
    for face in 0..b.internal_face_count() {
        list.clear();
        list.extend(b.face(face).iter());
        list.sort_unstable();
        internal_b.insert(&list);
    }
    let internal_faces = internal_a.compare(internal_b);
    if !internal_faces.equal() || a.internal_face_count() != b.internal_face_count() {
        differences.push(format!(
            "internal faces differ: {} only in a, {} only in b",
            internal_faces.only_a, internal_faces.only_b
        ));
    }

    let mut patches = Vec::new();
    let names = a
        .patches
        .iter()
        .chain(&b.patches)
        .map(|patch| patch.name.clone())
        .collect::<BTreeSet<_>>();
    let order_a = a
        .patches
        .iter()
        .map(|patch| patch.name.as_str())
        .collect::<Vec<_>>();
    let order_b = b
        .patches
        .iter()
        .map(|patch| patch.name.as_str())
        .collect::<Vec<_>>();
    if order_a != order_b {
        differences.push(format!("patch order differs: {order_a:?} vs {order_b:?}"));
    }
    for name in names {
        let (first, second) = (a.patch(&name), b.patch(&name));
        let faces = match (first, second) {
            (Some(first), Some(second)) => {
                let mut from_a = FaceKeys::new(b);
                for face in first.start_face..first.start_face + first.n_faces {
                    if mapped_face(face, &mut list) {
                        from_a.insert(&canonical_cycle(&list, true));
                    }
                }
                let mut from_b = FaceKeys::new(b);
                for face in second.start_face..second.start_face + second.n_faces {
                    from_b.insert(&canonical_cycle(&b.face(face).to_vec(), true));
                }
                from_a.compare(from_b)
            }
            (Some(first), None) => SetMatch {
                only_a: first.n_faces,
                ..SetMatch::default()
            },
            (None, Some(second)) => SetMatch {
                only_b: second.n_faces,
                ..SetMatch::default()
            },
            (None, None) => SetMatch::default(),
        };
        let equal = match (first, second) {
            (Some(first), Some(second)) => {
                summary(first) == summary(second)
                    && vectors_agree(first.rotation_axis, second.rotation_axis, tolerance_m)
                    && vectors_agree(first.rotation_centre, second.rotation_centre, tolerance_m)
                    && vectors_agree(
                        first.separation_vector,
                        second.separation_vector,
                        tolerance_m,
                    )
                    && first.match_tolerance == second.match_tolerance
                    && faces.equal()
            }
            _ => false,
        };
        if !equal {
            differences.push(format!("patch {name} differs"));
        }
        patches.push(PatchDiff {
            name,
            a: first.map(summary),
            b: second.map(summary),
            faces,
            equal,
        });
    }

    let mut cell_zones = Vec::new();
    for name in a
        .cell_zones
        .keys()
        .chain(b.cell_zones.keys())
        .collect::<BTreeSet<_>>()
    {
        let first = a.cell_zones.get(name);
        let second = b.cell_zones.get(name);
        let mut mapped = first
            .map(|cells| {
                cells
                    .iter()
                    .filter_map(|cell| cell_map[*cell])
                    .collect::<Vec<_>>()
            })
            .unwrap_or_default();
        mapped.sort_unstable();
        mapped.dedup();
        let mapped_len = mapped.len();
        let members = compare_sorted(mapped, second.cloned().unwrap_or_default());
        let equal = first.is_some()
            && second.is_some()
            && members.equal()
            && mapped_len == first.map_or(0, Vec::len);
        if !equal {
            differences.push(format!("cell zone {name} differs"));
        }
        cell_zones.push(ZoneDiff {
            name: name.clone(),
            a: first.map(Vec::len),
            b: second.map(Vec::len),
            members,
            equal,
        });
    }

    let zone_cycles = |zones: &FaceZones, name: &str, map: &dyn Fn(usize) -> Option<Vec<usize>>| {
        zones.get(name).map(|zone| {
            zone.faces
                .iter()
                .zip(&zone.flip_map)
                .filter_map(|(face, flip)| {
                    map(*face).map(|mut cycle| {
                        if *flip {
                            cycle.reverse();
                        }
                        canonical_cycle(&cycle, true)
                    })
                })
                .collect::<BTreeSet<_>>()
        })
    };
    let mapped = |face: usize| -> Option<Vec<usize>> {
        a.face(face)
            .iter()
            .map(|point| point_map[point])
            .collect::<Option<Vec<_>>>()
    };
    let mut face_zones = Vec::new();
    for name in a_zones
        .keys()
        .chain(b_zones.keys())
        .collect::<BTreeSet<_>>()
    {
        let first = zone_cycles(a_zones, name, &mapped);
        let second = zone_cycles(b_zones, name, &|face| Some(b.face(face).to_vec()));
        let members = compare_sorted(
            first.iter().flatten().cloned().collect(),
            second.iter().flatten().cloned().collect(),
        );
        let sizes = (
            a_zones.get(name.as_str()).map(|zone| zone.faces.len()),
            b_zones.get(name.as_str()).map(|zone| zone.faces.len()),
        );
        let equal = sizes.0.is_some()
            && sizes.0 == sizes.1
            && first.as_ref().map(BTreeSet::len) == sizes.0
            && members.equal();
        if !equal {
            differences.push(format!("face zone {name} differs"));
        }
        face_zones.push(ZoneDiff {
            name: name.clone(),
            a: sizes.0,
            b: sizes.1,
            members,
            equal,
        });
    }

    if images != matched_points {
        differences.push("two points of a map onto one point of b".to_string());
    }
    drop((cell_map, point_map));
    MeshDiff {
        identical: differences.is_empty(),
        tolerance_m,
        semantic_sha256_a: poly_mesh_semantic_sha256(a, a_zones),
        semantic_sha256_b: poly_mesh_semantic_sha256(b, b_zones),
        counts_a,
        counts_b,
        points,
        cells,
        internal_faces,
        patches,
        cell_zones,
        face_zones,
        differences,
    }
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;

    use super::*;
    use crate::fixtures::{annular_sector, two_region_annulus};
    use crate::{HexMesh, PolyMesh};

    /// The same hexahedra with points and cells listed in another order.
    fn renumbered(mesh: &HexMesh) -> HexMesh {
        let count = mesh.points.len();
        let new_label = |point: usize| (point * 7919 + 13) % count;
        assert_eq!(
            (0..count).map(new_label).collect::<BTreeSet<_>>().len(),
            count
        );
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
                .map(|patch| crate::HexPatch {
                    name: patch.name.clone(),
                    kind: patch.kind.clone(),
                    faces: patch
                        .faces
                        .iter()
                        .rev()
                        .map(|face| face.map(new_label))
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
                .collect::<std::collections::BTreeMap<_, _>>()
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

    fn view(mesh: &HexMesh) -> (PolyMesh, FaceZones) {
        mesh.poly_mesh().unwrap()
    }

    #[test]
    fn semantic_hash_and_diff_ignore_numbering() {
        for mesh in [annular_sector([3, 4, 5]), two_region_annulus()] {
            let (first, first_zones) = view(&mesh);
            let (second, second_zones) = view(&renumbered(&mesh));
            assert_ne!(first.connectivity, second.connectivity);
            assert_eq!(
                poly_mesh_semantic_sha256(&first, &first_zones),
                poly_mesh_semantic_sha256(&second, &second_zones)
            );
            let report = diff_poly_meshes(&first, &first_zones, &second, &second_zones, 1e-12);
            assert!(report.identical, "{:?}", report.differences);
            assert_eq!(report.points.max_distance_m, 0.0);
        }
    }

    #[test]
    fn diff_reports_moved_points_types_and_zones() {
        let mesh = annular_sector([3, 4, 5]);
        let (first, zones) = view(&mesh);
        let mut moved = mesh.clone();
        let interior = moved.cells[17][6];
        moved.points[interior].z += 1e-9;
        let (second, _) = view(&moved);
        let strict = diff_poly_meshes(&first, &zones, &second, &zones, 1e-12);
        assert!(!strict.identical);
        assert!(strict.cells.only_a > 0);
        assert_ne!(strict.semantic_sha256_a, strict.semantic_sha256_b);
        assert!(diff_poly_meshes(&first, &zones, &second, &zones, 1e-8).identical);

        let mut retyped = mesh.clone();
        retyped.patches[2].kind = crate::PatchKind::Patch;
        let (third, _) = view(&retyped);
        let report = diff_poly_meshes(&first, &zones, &third, &zones, 1e-12);
        assert!(!report.identical);
        assert_eq!(
            report
                .patches
                .iter()
                .filter(|patch| !patch.equal)
                .map(|patch| patch.name.as_str())
                .collect::<Vec<_>>(),
            vec!["hub"]
        );

        let mut unzoned = mesh;
        unzoned.cell_zones.clear();
        let (fourth, _) = view(&unzoned);
        let report = diff_poly_meshes(&first, &zones, &fourth, &zones, 1e-12);
        assert!(
            report
                .differences
                .iter()
                .any(|line| line.contains("cell zone rotor"))
        );
    }

    use crate::diff_reference as reference;
    use crate::fixtures::synthetic_section;
    use crate::poly_mesh::read_poly_mesh;
    use crate::{BoundaryPatch, FaceZone};

    fn fixture(name: &str) -> PolyMesh {
        read_poly_mesh(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../tests/fixtures")
                .join(name)
                .join("constant/polyMesh"),
        )
        .unwrap()
    }

    fn patch(name: &str, start_face: usize, n_faces: usize) -> BoundaryPatch {
        BoundaryPatch {
            name: name.to_string(),
            patch_type: "patch".to_string(),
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

    /// Unvalidated poly views the general rows must take: a pentagon face and a cell of more than
    /// eight points, two points with the same rounded coordinates, a duplicated cell, a cell with
    /// no face, a patch listing one face twice and a zone listing one cell twice.
    fn irregular() -> Vec<(PolyMesh, FaceZones)> {
        let points = vec![
            Point3::new(0.0, 0.0, 0.0),
            Point3::new(1.0, 0.0, 0.0),
            Point3::new(1.0, 1.0, 0.0),
            Point3::new(0.0, 1.0, 0.0),
            Point3::new(0.5, 1.5, 0.0),
            Point3::new(0.0, 0.0, 1.0),
            Point3::new(1.0, 0.0, 1.0),
            Point3::new(1.0, 1.0, 1.0),
            Point3::new(0.0, 1.0, 1.0),
            Point3::new(0.5, 1.5, 1.0),
            Point3::new(0.0, 0.0, 1.0 + 1e-14),
        ];
        let pentagon = [vec![0, 1, 2, 4, 3], vec![5, 6, 7, 9, 8]];
        let sides = [
            vec![0, 1, 6, 5],
            vec![1, 2, 7, 6],
            vec![2, 4, 9, 7],
            vec![4, 3, 8, 9],
            vec![3, 0, 5, 8],
        ];
        let mut faces = vec![vec![0, 1, 10]];
        faces.extend(pentagon.iter().cloned());
        faces.extend(sides.iter().cloned());
        faces.push(vec![1, 2, 7, 6]);
        faces.push(vec![1, 2, 7, 6]);
        let owner = vec![0, 1, 1, 1, 1, 1, 1, 1, 3, 2];
        let neighbour = vec![1];
        let patches = vec![patch("prism", 1, 7), patch("twice", 8, 2)];
        let zones = BTreeMap::from([
            ("all".to_string(), vec![0, 1, 2, 3]),
            ("again".to_string(), vec![1, 1, 2]),
        ]);
        let first = PolyMesh::from_lists(
            points.clone(),
            &faces,
            &owner,
            &neighbour,
            patches.clone(),
            zones.clone(),
        );
        let face_zones = FaceZones::from([(
            "sides".to_string(),
            FaceZone {
                faces: vec![3, 4, 9],
                flip_map: vec![true, false, true],
            },
        )]);
        let mut moved = points;
        moved[10].z += 2e-12;
        let second = PolyMesh::from_lists(moved, &faces, &owner, &neighbour, patches, zones);
        vec![(first, face_zones.clone()), (second, face_zones)]
    }

    fn meshes() -> Vec<(PolyMesh, FaceZones)> {
        let mut meshes = vec![
            (fixture("order-097"), FaceZones::new()),
            (fixture("order-004-2d-determinant"), FaceZones::new()),
            (fixture("order-038-oracle/swap-nodes"), FaceZones::new()),
            (fixture("order-038-oracle/jitter-0.45"), FaceZones::new()),
            (fixture("order-038-oracle/twist-face"), FaceZones::new()),
        ];
        let (_, section) = synthetic_section();
        for hex in [
            HexMesh::from_section(&section).unwrap(),
            annular_sector([3, 4, 5]),
            renumbered(&annular_sector([3, 4, 5])),
            annular_sector([1, 1, 1]),
            two_region_annulus(),
            renumbered(&two_region_annulus()),
        ] {
            meshes.push(view(&hex));
        }
        meshes.extend(irregular());
        meshes
    }

    #[test]
    fn the_lean_semantic_hash_is_the_reference_hash() {
        for (index, (mesh, zones)) in meshes().iter().enumerate() {
            assert_eq!(
                poly_mesh_semantic_sha256(mesh, zones),
                reference::poly_mesh_semantic_sha256(mesh, zones),
                "mesh {index}"
            );
        }
    }

    #[test]
    fn the_lean_diff_reports_what_the_reference_diff_reported() {
        let meshes = meshes();
        let sector = annular_sector([3, 4, 5]);
        let mut moved = sector.clone();
        let interior = moved.cells[17][6];
        moved.points[interior].z += 1e-9;
        let mut retyped = sector.clone();
        retyped.patches[2].kind = crate::PatchKind::Patch;
        let mut unzoned = sector.clone();
        unzoned.cell_zones.clear();
        let extra = [view(&moved), view(&retyped), view(&unzoned)];
        let mut pairs = vec![
            (&meshes[1], &meshes[1], 1e-12),
            (&meshes[2], &meshes[3], 1e-12),
            (&meshes[3], &meshes[4], 1e-3),
            (&meshes[6], &meshes[7], 1e-12),
            (&meshes[7], &meshes[6], 1e-12),
            (&meshes[6], &meshes[8], 1e-12),
            (&meshes[9], &meshes[10], 1e-12),
            (&meshes[10], &meshes[9], 1e-12),
            (&meshes[9], &meshes[6], 1e-12),
            (&meshes[11], &meshes[12], 1e-12),
            (&meshes[11], &meshes[12], 1e-11),
            (&meshes[12], &meshes[11], 1e-11),
            (&meshes[11], &meshes[11], 1e-12),
        ];
        for other in &extra {
            pairs.push((&meshes[6], other, 1e-12));
            pairs.push((other, &meshes[6], 1e-8));
        }
        for (index, ((a, a_zones), (b, b_zones), tolerance)) in pairs.into_iter().enumerate() {
            let lean = diff_poly_meshes(a, a_zones, b, b_zones, tolerance);
            let expected = reference::diff_poly_meshes(a, a_zones, b, b_zones, tolerance);
            assert_eq!(
                serde_json::to_string(&lean).unwrap(),
                serde_json::to_string(&expected).unwrap(),
                "pair {index}"
            );
            assert_eq!(lean, expected, "pair {index}");
        }
    }
}
