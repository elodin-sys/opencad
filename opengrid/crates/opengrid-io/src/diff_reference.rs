//! The semantic hash and `diff` as they stood before order 049 (a `BTreeSet` and a `Vec` per
//! cell, a `Vec` per face cycle, `BTreeSet` keys of every face and zone member): the reference the
//! lean versions must equal byte for byte.

use std::collections::{BTreeSet, HashMap};

use opengrid_geom::Point3;
use sha2::{Digest, Sha256};

use crate::diff::{MeshDiff, PatchDiff, PatchSummary, PointMatch, SetMatch, ZoneDiff};
use crate::spatial::PointGrid;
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

fn cell_points(mesh: &PolyMesh) -> Vec<Vec<usize>> {
    let mut cells = vec![BTreeSet::new(); mesh.cell_count()];
    for face in 0..mesh.face_count() {
        cells[mesh.owner(face)].extend(mesh.face(face).iter());
    }
    for face in 0..mesh.internal_face_count() {
        cells[mesh.neighbour(face)].extend(mesh.face(face).iter());
    }
    cells
        .into_iter()
        .map(|points| points.into_iter().collect())
        .collect()
}

fn update_vector(digest: &mut Sha256, vector: Option<Point3>) {
    match vector {
        Some(vector) => {
            digest.update([1]);
            for value in quantized(vector) {
                digest.update(value.to_le_bytes());
            }
        }
        None => digest.update([0]),
    }
}

fn update_text(digest: &mut Sha256, value: &str) {
    digest.update((value.len() as u64).to_le_bytes());
    digest.update(value.as_bytes());
}

/// SHA-256 of the sorted canonical inventory: cells as sorted vertex
/// coordinates, internal faces as undirected vertex cycles, each patch's
/// type, coupling and outward vertex cycles, and zone memberships, all in
/// coordinates rounded to 1e-12 m. It is independent of point, face and cell
/// numbering and of face order inside a patch.
pub(crate) fn poly_mesh_semantic_sha256(mesh: &PolyMesh, face_zones: &FaceZones) -> String {
    let points = mesh
        .points
        .iter()
        .map(|point| quantized(*point))
        .collect::<Vec<_>>();
    let signatures = cell_points(mesh)
        .into_iter()
        .map(|cell| {
            let mut coordinates = cell
                .into_iter()
                .map(|point| points[point])
                .collect::<Vec<_>>();
            coordinates.sort_unstable();
            coordinates
        })
        .collect::<Vec<_>>();
    let mut order = (0..signatures.len()).collect::<Vec<_>>();
    order.sort_by(|left, right| signatures[*left].cmp(&signatures[*right]));
    let mut rank = vec![0_u64; signatures.len()];
    for (position, cell) in order.iter().enumerate() {
        rank[*cell] = position as u64;
    }
    let face_cycle = |face: usize, oriented: bool| {
        canonical_cycle(
            &mesh
                .face(face)
                .iter()
                .map(|point| points[point])
                .collect::<Vec<_>>(),
            oriented,
        )
    };
    let mut digest = Sha256::new();
    let update_cycles = |digest: &mut Sha256, mut cycles: Vec<Vec<[i64; 3]>>| {
        cycles.sort_unstable();
        digest.update((cycles.len() as u64).to_le_bytes());
        for cycle in cycles {
            digest.update((cycle.len() as u64).to_le_bytes());
            for value in cycle.into_iter().flatten() {
                digest.update(value.to_le_bytes());
            }
        }
    };
    digest.update(b"opengrid-poly-mesh-semantic-v1\0");
    digest.update((order.len() as u64).to_le_bytes());
    for cell in &order {
        let signature = &signatures[*cell];
        digest.update((signature.len() as u64).to_le_bytes());
        for value in signature.iter().flatten() {
            digest.update(value.to_le_bytes());
        }
    }
    update_cycles(
        &mut digest,
        (0..mesh.internal_face_count())
            .map(|face| face_cycle(face, false))
            .collect(),
    );
    digest.update((mesh.patches.len() as u64).to_le_bytes());
    for patch in &mesh.patches {
        update_text(&mut digest, &patch.name);
        update_text(&mut digest, &patch.patch_type);
        update_text(&mut digest, patch.neighbour_patch.as_deref().unwrap_or(""));
        update_text(&mut digest, patch.transform.as_deref().unwrap_or(""));
        update_vector(&mut digest, patch.rotation_axis);
        update_vector(&mut digest, patch.rotation_centre);
        update_vector(&mut digest, patch.separation_vector);
        digest.update(patch.match_tolerance.unwrap_or(0.0).to_bits().to_le_bytes());
        update_cycles(
            &mut digest,
            (patch.start_face..patch.start_face + patch.n_faces)
                .map(|face| face_cycle(face, true))
                .collect(),
        );
    }
    digest.update((mesh.cell_zones.len() as u64).to_le_bytes());
    for (name, cells) in mesh.cell_zones.iter() {
        update_text(&mut digest, name);
        let mut ranks = cells.iter().map(|cell| rank[*cell]).collect::<Vec<_>>();
        ranks.sort_unstable();
        digest.update((ranks.len() as u64).to_le_bytes());
        for value in ranks {
            digest.update(value.to_le_bytes());
        }
    }
    digest.update((face_zones.len() as u64).to_le_bytes());
    for (name, zone) in face_zones {
        update_text(&mut digest, name);
        update_cycles(
            &mut digest,
            zone.faces
                .iter()
                .zip(&zone.flip_map)
                .map(|(face, flip)| {
                    let mut cycle = mesh
                        .face(*face)
                        .iter()
                        .map(|point| points[point])
                        .collect::<Vec<_>>();
                    if *flip {
                        cycle.reverse();
                    }
                    canonical_cycle(&cycle, true)
                })
                .collect(),
        );
    }
    hex::encode(digest.finalize())
}

fn mesh_counts(mesh: &PolyMesh) -> MeshCounts {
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

fn sorted(values: &[usize]) -> Vec<usize> {
    let mut values = values.to_vec();
    values.sort_unstable();
    values
}

fn compare_sets(first: &BTreeSet<Vec<usize>>, second: &BTreeSet<Vec<usize>>) -> SetMatch {
    let matched = first.intersection(second).count();
    SetMatch {
        matched,
        only_a: first.len() - matched,
        only_b: second.len() - matched,
    }
}

/// Compare `a` with `b` semantically: counts, patch inventory and types,
/// zones, point coordinates within `tolerance_m`, and connectivity once `a`
/// is renumbered into `b`.
pub(crate) fn diff_poly_meshes(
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

    let cells_a = cell_points(a);
    let cells_b = cell_points(b);
    let centroid = |mesh: &PolyMesh, points: &[usize]| {
        points
            .iter()
            .fold(Point3::ZERO, |sum, point| sum + mesh.points[*point])
            / points.len().max(1) as f64
    };
    let centroids_b = cells_b
        .iter()
        .map(|points| centroid(b, points))
        .collect::<Vec<_>>();
    let mut sizes = cells_b
        .iter()
        .zip(&centroids_b)
        .map(|(points, centre)| {
            points
                .iter()
                .map(|point| (b.points[*point] - *centre).norm())
                .fold(0.0, f64::max)
        })
        .collect::<Vec<_>>();
    sizes.sort_by(f64::total_cmp);
    let grid = PointGrid::new(
        &centroids_b,
        sizes
            .get(sizes.len() / 2)
            .copied()
            .unwrap_or(1.0)
            .max(tolerance_m),
    );
    let mut cell_map = vec![None; cells_a.len()];
    let mut cell_taken = vec![false; cells_b.len()];
    let mut point_map = vec![None::<usize>; a.points.len()];
    let mut conflicts = 0;
    let mut max_distance = 0.0_f64;
    for (cell, points) in cells_a.iter().enumerate() {
        let centre = centroid(a, points);
        let Some(mate) = grid
            .within(centre, tolerance_m)
            .into_iter()
            .map(|(index, _)| index)
            .find(|index| !cell_taken[*index] && cells_b[*index].len() == points.len())
        else {
            continue;
        };
        let mut pairs = Vec::with_capacity(points.len());
        for point in points {
            let nearest = cells_b[mate]
                .iter()
                .map(|other| (*other, (b.points[*other] - a.points[*point]).norm()))
                .min_by(|left, right| left.1.total_cmp(&right.1));
            match nearest {
                Some((other, distance)) if distance <= tolerance_m => {
                    pairs.push((*point, other, distance))
                }
                _ => break,
            }
        }
        if pairs.len() != points.len() {
            continue;
        }
        cell_taken[mate] = true;
        cell_map[cell] = Some(mate);
        for (point, other, distance) in pairs {
            max_distance = max_distance.max(distance);
            match point_map[point] {
                Some(existing) if existing != other => conflicts += 1,
                _ => point_map[point] = Some(other),
            }
        }
    }
    let matched_cells = cell_map.iter().flatten().count();
    let cells = SetMatch {
        matched: matched_cells,
        only_a: cells_a.len() - matched_cells,
        only_b: cells_b.len() - matched_cells,
    };
    if !cells.equal() {
        differences.push(format!(
            "{} cells of a and {} of b have no mate within {tolerance_m:e} m",
            cells.only_a, cells.only_b
        ));
    }
    let images = point_map.iter().flatten().copied().collect::<BTreeSet<_>>();
    let matched_points = point_map.iter().flatten().count();
    let points = PointMatch {
        matched: matched_points,
        unmatched_a: a.points.len() - matched_points,
        unmatched_b: b.points.len().saturating_sub(images.len()),
        conflicts,
        max_distance_m: max_distance,
    };
    if points.unmatched_a + points.unmatched_b + points.conflicts > 0
        || images.len() != matched_points
    {
        differences.push(format!(
            "point matching is not a bijection: {} unmatched in a, {} in b, {} conflicts",
            points.unmatched_a, points.unmatched_b, points.conflicts
        ));
    }

    let mapped_face = |face: usize| -> Option<Vec<usize>> {
        a.face(face)
            .iter()
            .map(|point| point_map[point])
            .collect::<Option<Vec<_>>>()
    };
    let internal_keys = |mesh: &PolyMesh, map: &dyn Fn(usize) -> Option<Vec<usize>>| {
        (0..mesh.internal_face_count())
            .filter_map(|face| map(face).map(|vertices| sorted(&vertices)))
            .collect::<BTreeSet<_>>()
    };
    let internal_faces = compare_sets(
        &internal_keys(a, &mapped_face),
        &internal_keys(b, &|face| Some(b.face(face).to_vec())),
    );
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
                let from_a = (first.start_face..first.start_face + first.n_faces)
                    .filter_map(|face| mapped_face(face).map(|cycle| canonical_cycle(&cycle, true)))
                    .collect::<BTreeSet<_>>();
                let from_b = (second.start_face..second.start_face + second.n_faces)
                    .map(|face| canonical_cycle(&b.face(face).to_vec(), true))
                    .collect::<BTreeSet<_>>();
                compare_sets(&from_a, &from_b)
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
        let mapped = first
            .map(|cells| {
                cells
                    .iter()
                    .filter_map(|cell| cell_map[*cell].map(|mate| vec![mate]))
                    .collect::<BTreeSet<_>>()
            })
            .unwrap_or_default();
        let theirs = second
            .map(|cells| {
                cells
                    .iter()
                    .map(|cell| vec![*cell])
                    .collect::<BTreeSet<_>>()
            })
            .unwrap_or_default();
        let members = compare_sets(&mapped, &theirs);
        let equal = first.is_some()
            && second.is_some()
            && members.equal()
            && mapped.len() == first.map_or(0, Vec::len);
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
    let mut face_zones = Vec::new();
    for name in a_zones
        .keys()
        .chain(b_zones.keys())
        .collect::<BTreeSet<_>>()
    {
        let first = zone_cycles(a_zones, name, &mapped_face);
        let second = zone_cycles(b_zones, name, &|face| Some(b.face(face).to_vec()));
        let members = compare_sets(
            first.as_ref().unwrap_or(&BTreeSet::new()),
            second.as_ref().unwrap_or(&BTreeSet::new()),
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

    let mut duplicates = HashMap::<usize, usize>::new();
    for image in point_map.iter().flatten() {
        *duplicates.entry(*image).or_default() += 1;
    }
    if duplicates.values().any(|count| *count > 1) {
        differences.push("two points of a map onto one point of b".to_string());
    }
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
