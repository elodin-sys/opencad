//! The face and cell checks of `checkMesh -allGeometry`, each transcribed from
//! the pinned build (`foam`): non-orthogonality, skewness, interpolation
//! weight, face pyramids, face-tet decomposition, volume ratio and concave
//! cells, which checkMesh fails on (non-orthogonality only past 90°), and
//! face concavity and flatness, which it only reports. The failed sets equal
//! the ones `checkMesh -writeSets` writes.

use std::ops::Range;

use opengrid_geom::Point3;
use opengrid_io::{Label, Topology};

use crate::exact::{Coupling, Geometry};
use crate::foam::{
    F64x2, Point3x2, ROOT_V_SMALL, SMALL, TetBase, TetBases, V_GREAT, V_SMALL, cross, dot, fma,
    fma_vector, mag,
};

/// `face::fcIndex`: the vertex after `index`, wrapping to the first.
#[inline(always)]
pub(crate) fn fc_index(index: usize, count: usize) -> usize {
    if index + 1 == count { 0 } else { index + 1 }
}

/// The face rows' fixed inputs: where the paired-quad lanes end and the two solver tolerances.
pub(crate) struct FaceRowPlan {
    internal: usize,
    /// Leading quads go two at a time, one per lane; internal ones where a row needs the
    /// neighbour. Both bounds are even, so chunks that start at even faces keep every pair.
    paired_all: usize,
    paired_internal: usize,
    tet_tolerance: f64,
    max_concave_sine: f64,
}

impl FaceRowPlan {
    pub(crate) fn new<L: Label>(
        topology: &Topology<L>,
        tet_tolerance: f64,
        max_concave_sine: f64,
    ) -> Self {
        let faces = &topology.faces;
        let internal = topology.neighbour.len();
        let leading_quads = (0..faces.len())
            .take_while(|face| faces.get(*face).len() == 4)
            .count();
        Self {
            internal,
            paired_all: leading_quads & !1,
            paired_internal: leading_quads.min(internal) & !1,
            tet_tolerance,
            max_concave_sine,
        }
    }
}

/// One face's rows.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct FaceRow {
    /// `polyMeshTools::faceOrthogonality`: the cosine between the face area
    /// and the owner-to-neighbour vector; 1 on uncoupled boundary faces.
    pub(crate) orthogonality: f64,
    pub(crate) skewness: f64,
    pub(crate) interpolation_weight: f64,
    pub(crate) pyramid_volume: f64,
    pub(crate) tet_quality: f64,
    /// Whether `checkFaceTets` fails the face.
    pub(crate) low_quality_tet: bool,
    pub(crate) volume_ratio: f64,
    pub(crate) concavity: f64,
    pub(crate) flatness: f64,
}

/// The rows of one chunk of faces, reused from chunk to chunk.
#[derive(Default)]
pub(crate) struct FaceRows {
    orthogonality: Vec<f64>,
    skewness: Vec<f64>,
    interpolation_weight: Vec<f64>,
    pyramid_volume: Vec<f64>,
    tet_quality: Vec<f64>,
    low_quality_tet: Vec<bool>,
    volume_ratio: Vec<f64>,
    concavity: Vec<f64>,
    flatness: Vec<f64>,
}

impl FaceRows {
    pub(crate) fn len(&self) -> usize {
        self.orthogonality.len()
    }

    #[inline]
    pub(crate) fn row(&self, offset: usize) -> FaceRow {
        FaceRow {
            orthogonality: self.orthogonality[offset],
            skewness: self.skewness[offset],
            interpolation_weight: self.interpolation_weight[offset],
            pyramid_volume: self.pyramid_volume[offset],
            tet_quality: self.tet_quality[offset],
            low_quality_tet: self.low_quality_tet[offset],
            volume_ratio: self.volume_ratio[offset],
            concavity: self.concavity[offset],
            flatness: self.flatness[offset],
        }
    }

    fn clear(&mut self) {
        self.orthogonality.clear();
        self.skewness.clear();
        self.interpolation_weight.clear();
        self.pyramid_volume.clear();
        self.tet_quality.clear();
        self.low_quality_tet.clear();
        self.volume_ratio.clear();
        self.concavity.clear();
        self.flatness.clear();
    }
}

/// The rows of `faces` (a chunk starting at an even face) into `out`, one loop each (measured
/// faster than one fused pass, whose register pressure costs more than the repeated loads save).
/// Every face goes through the kernel, single or paired, that the whole-mesh pass gave it.
pub(crate) fn face_rows<L: Label>(
    points: &[Point3],
    topology: &Topology<L>,
    geom: &Geometry<L>,
    coupling: &Coupling,
    plan: &FaceRowPlan,
    faces: Range<usize>,
    out: &mut FaceRows,
) {
    debug_assert!(faces.start.is_multiple_of(2));
    out.clear();
    let internal = plan.internal;
    let owner = |face: usize| geom.cell_centres[topology.owner[face].index()];
    let neighbour = |face: usize| {
        (face < internal).then(|| geom.cell_centres[topology.neighbour[face].index()])
    };
    let coupled = |face: usize| neighbour(face).or(coupling.centre(face));
    let face_list = &topology.faces;
    let paired_internal = faces.start.max(plan.paired_internal.min(faces.end));
    let paired_all = faces.start.max(plan.paired_all.min(faces.end));
    for pair in (faces.start..paired_internal).step_by(2) {
        let lanes = |values: &[Point3]| Point3x2::new(values[pair], values[pair + 1]);
        let cells = |cells: &[L]| {
            Point3x2::new(
                geom.cell_centres[cells[pair].index()],
                geom.cell_centres[cells[pair + 1].index()],
            )
        };
        let [orthogonality, skewness, weight] = orthogonality_skewness_weight_pair(
            points,
            [face_list.get(pair), face_list.get(pair + 1)],
            lanes(&geom.face_centres),
            lanes(&geom.face_areas),
            F64x2::new(
                geom.face_area_magnitudes[pair],
                geom.face_area_magnitudes[pair + 1],
            ),
            cells(&topology.owner),
            cells(&topology.neighbour),
        );
        out.orthogonality.extend(orthogonality);
        out.skewness.extend(skewness);
        out.interpolation_weight.extend(weight);
    }
    for face_id in paired_internal..faces.end {
        let face = face_list.get(face_id);
        let (centre, area) = (geom.face_centres[face_id], geom.face_areas[face_id]);
        let area_mag = geom.face_area_magnitudes[face_id];
        match coupled(face_id) {
            Some(other) => {
                out.orthogonality
                    .push(orthogonality(owner(face_id), other, area, area_mag));
                out.skewness
                    .push(skewness(points, face, centre, area, owner(face_id), other));
                out.interpolation_weight
                    .push(weight(centre, area, owner(face_id), other));
            }
            None => {
                out.orthogonality.push(1.0);
                out.skewness.push(boundary_skewness(
                    points,
                    face,
                    centre,
                    area,
                    area_mag,
                    owner(face_id),
                ));
                out.interpolation_weight.push(1.0);
            }
        }
    }
    let exceptions = &geom.area_normal_exceptions;
    let area_normal = |face: usize| match exceptions.binary_search_by_key(&face, |(face, _)| *face)
    {
        Ok(index) => exceptions[index].1,
        Err(_) => geom.face_areas[face],
    };
    for pair in (faces.start..paired_internal).step_by(2) {
        let cells = |cells: &[L]| {
            Point3x2::new(
                geom.cell_centres[cells[pair].index()],
                geom.cell_centres[cells[pair + 1].index()],
            )
        };
        out.pyramid_volume.extend(pyramid_volume_pair(
            quad_corners(points, [face_list.get(pair), face_list.get(pair + 1)]),
            Point3x2::new(area_normal(pair), area_normal(pair + 1)),
            cells(&topology.owner),
            cells(&topology.neighbour),
        ));
    }
    for face_id in paired_internal..faces.end {
        out.pyramid_volume.push(pyramid_volume(
            points,
            face_list.get(face_id),
            area_normal(face_id),
            owner(face_id),
            neighbour(face_id),
        ));
    }
    for pair in (faces.start..paired_all).step_by(2) {
        out.flatness.extend(flatness_pair(
            quad_corners(points, [face_list.get(pair), face_list.get(pair + 1)]),
            Point3x2::new(geom.face_centres[pair], geom.face_centres[pair + 1]),
            F64x2::new(
                geom.face_area_magnitudes[pair],
                geom.face_area_magnitudes[pair + 1],
            ),
        ));
    }
    for face_id in paired_all..faces.end {
        out.flatness.push(flatness(
            points,
            face_list.get(face_id),
            geom.face_centres[face_id],
            geom.face_area_magnitudes[face_id],
        ));
    }
    for face_id in faces.clone() {
        let (quality, fails) = face_tets(
            points,
            face_list.get(face_id),
            geom.face_centres[face_id],
            owner(face_id),
            neighbour(face_id),
            coupled(face_id),
            plan.tet_tolerance,
        );
        out.tet_quality.push(quality);
        out.low_quality_tet.push(fails);
    }
    for face_id in faces.clone() {
        out.volume_ratio.push(volume_ratio(
            topology,
            &geom.cell_volumes,
            coupling,
            face_id,
        ));
    }
    for face_id in faces {
        out.concavity.push(concavity(
            points,
            face_list.get(face_id),
            geom.face_areas[face_id],
            geom.face_area_magnitudes[face_id],
            plan.max_concave_sine,
        ));
    }
}

/// `orthogonality`, `skewness` and `weight` of two quad faces that have
/// neighbours, one face per lane.
#[inline(always)]
fn orthogonality_skewness_weight_pair<L: Label>(
    points: &[Point3],
    faces: [&[L]; 2],
    centre: Point3x2,
    area: Point3x2,
    area_mag: F64x2,
    owner: Point3x2,
    neighbour: Point3x2,
) -> [[f64; 2]; 3] {
    let root_v_small = F64x2::splat(ROOT_V_SMALL);
    let d = neighbour.sub(owner);
    let d_mag = d.mag();
    let orthogonality = d.dot(area).div(area_mag.mul_add(d_mag, root_v_small));
    let cpf = centre.sub(owner);
    let area_cpf = area.dot(cpf);
    let ratio = area_cpf.div(area.dot(d).add(root_v_small));
    let sv = d.mul_add(ratio.neg(), cpf);
    let sv_mag = sv.mag();
    let sv_hat = sv.div(sv_mag.add(root_v_small));
    let mut distance = d_mag.mul_add(F64x2::splat(0.2), root_v_small);
    for vertex in 0..4 {
        let point = Point3x2::new(
            points[faces[0][vertex].index()],
            points[faces[1][vertex].index()],
        );
        let value = sv_hat.dot(point.sub(centre)).abs();
        distance = value.select_lt(distance, distance, value);
    }
    let own = area_cpf.abs();
    let nei = area.dot(neighbour.sub(centre)).abs();
    let weight = nei
        .select_lt(own, nei, own)
        .div(nei.add(own).add(F64x2::splat(V_SMALL)));
    [
        orthogonality.lanes(),
        sv_mag.div(distance).lanes(),
        weight.lanes(),
    ]
}

/// `primitiveMeshTools::faceOrthogonality` with `|s|` from the mesh.
#[inline(always)]
fn orthogonality(owner: Point3, neighbour: Point3, area: Point3, area_mag: f64) -> f64 {
    let d = neighbour - owner;
    dot(d, area) / fma(area_mag, mag(d), ROOT_V_SMALL)
}

/// The face-to-point normalisation distance of `faceSkewness`, starting at
/// `distance`; the comparison keeps OpenFOAM's `max` operand order.
#[inline(always)]
fn skew_distance<L: Label>(
    points: &[Point3],
    face: &[L],
    centre: Point3,
    sv_hat: Point3,
    distance: f64,
) -> f64 {
    let mut distance = distance;
    for point in face {
        let value = dot(sv_hat, points[point.index()] - centre).abs();
        distance = if value < distance { distance } else { value };
    }
    distance
}

/// `primitiveMeshTools::faceSkewness`.
#[inline(always)]
fn skewness<L: Label>(
    points: &[Point3],
    face: &[L],
    centre: Point3,
    area: Point3,
    owner: Point3,
    neighbour: Point3,
) -> f64 {
    let cpf = centre - owner;
    let d = neighbour - owner;
    let ratio = dot(area, cpf) / (dot(area, d) + ROOT_V_SMALL);
    let sv = fma_vector(-ratio, d, cpf);
    let sv_mag = mag(sv);
    let sv_hat = sv / (sv_mag + ROOT_V_SMALL);
    sv_mag / skew_distance(points, face, centre, sv_hat, fma(mag(d), 0.2, ROOT_V_SMALL))
}

/// `primitiveMeshTools::boundaryFaceSkewness`.
#[inline(always)]
fn boundary_skewness<L: Label>(
    points: &[Point3],
    face: &[L],
    centre: Point3,
    area: Point3,
    area_mag: f64,
    owner: Point3,
) -> f64 {
    let cpf = centre - owner;
    // `normalised`: zero below ROOTVSMALL.
    let normal = if area_mag < ROOT_V_SMALL {
        Point3::ZERO
    } else {
        area / area_mag
    };
    let d = normal * dot(normal, cpf);
    let ratio = dot(area, cpf) / (dot(area, d) + ROOT_V_SMALL);
    let sv = fma_vector(-ratio, d, cpf);
    let sv_mag = mag(sv);
    let sv_hat = sv / (sv_mag + ROOT_V_SMALL);
    sv_mag / skew_distance(points, face, centre, sv_hat, fma(mag(d), 0.4, ROOT_V_SMALL))
}

/// `polyMeshTools::faceWeights`.
#[inline(always)]
fn weight(centre: Point3, area: Point3, owner: Point3, neighbour: Point3) -> f64 {
    let own = dot(area, centre - owner).abs();
    let nei = dot(area, neighbour - centre).abs();
    (if nei < own { nei } else { own }) / ((nei + own) + V_SMALL)
}

/// `face::centre`: the area-weighted centre over the triangles to the vertex
/// mean, which `facePyramidVolume` evaluates apart from the mesh face centres.
#[inline(always)]
fn face_centre<L: Label>(points: &[Point3], face: &[L]) -> Point3 {
    if let [a, b, c] = face {
        return ((points[a.index()] + points[b.index()]) + points[c.index()]) * (1.0 / 3.0);
    }
    let mut mean = Point3::ZERO;
    for point in face {
        mean += points[point.index()];
    }
    let mean = mean / face.len() as f64;
    let mut sum_area = 0.0;
    let mut sum_centre = Point3::ZERO;
    let mut add = |area: f64, current: Point3, following: Point3| {
        sum_area += area;
        sum_centre = fma_vector(area, (current + following) + mean, sum_centre);
    };
    let count = face.len();
    let at = |index: usize| points[face[index].index()];
    let mut index = 0;
    while index + 1 < count {
        let (current, following) = (
            [at(index), at(index + 1)],
            [at(index + 1), at(fc_index(index + 1, count))],
        );
        let spoke =
            |points: [Point3; 2]| Point3x2::new(points[0], points[1]).sub(Point3x2::splat(mean));
        let [first, second] = spoke(current).cross(spoke(following)).mag().lanes();
        add(first, current[0], following[0]);
        add(second, current[1], following[1]);
        index += 2;
    }
    if index < count {
        let (current, following) = (at(index), at(fc_index(index, count)));
        add(
            mag(cross(current - mean, following - mean)),
            current,
            following,
        );
    }
    if sum_area > V_SMALL {
        sum_centre / (3.0 * sum_area)
    } else {
        mean
    }
}

/// The four corners of two quads, one quad per lane.
#[inline(always)]
fn quad_corners<L: Label>(points: &[Point3], faces: [&[L]; 2]) -> [Point3x2; 4] {
    std::array::from_fn(|corner| {
        Point3x2::new(
            points[faces[0][corner].index()],
            points[faces[1][corner].index()],
        )
    })
}

/// `face_centre` of two quads, one per lane.
#[inline(always)]
fn face_centre_pair(corners: [Point3x2; 4]) -> Point3x2 {
    let mut mean = Point3x2::splat(Point3::ZERO);
    for corner in corners {
        mean = mean.add(corner);
    }
    let mean = mean.div(F64x2::splat(4.0));
    let mut sum_area = F64x2::splat(0.0);
    let mut sum_centre = Point3x2::splat(Point3::ZERO);
    for index in 0..4 {
        let (current, following) = (corners[index], corners[fc_index(index, 4)]);
        let area = current.sub(mean).cross(following.sub(mean)).mag();
        sum_area = sum_area.add(area);
        sum_centre = current.add(following).add(mean).mul_add(area, sum_centre);
    }
    Point3x2::select_lt(
        F64x2::splat(V_SMALL),
        sum_area,
        sum_centre.div(F64x2::splat(3.0).mul(sum_area)),
        mean,
    )
}

/// `pyramid_volume` of two quads, one per lane.
#[inline(always)]
fn pyramid_volume_pair(
    corners: [Point3x2; 4],
    area_normal: Point3x2,
    owner: Point3x2,
    neighbour: Point3x2,
) -> [f64; 2] {
    let centre = face_centre_pair(corners);
    let third = F64x2::splat(1.0 / 3.0);
    let owner = area_normal.dot(owner.sub(centre)).mul(third).neg();
    owner
        .min(area_normal.dot(neighbour.sub(centre)).mul(third))
        .lanes()
}

/// `flatness` of two quads, one per lane.
#[inline(always)]
fn flatness_pair(corners: [Point3x2; 4], centre: Point3x2, area_mag: F64x2) -> [f64; 2] {
    let mut sum = F64x2::splat(0.0);
    for index in 0..4 {
        let (current, following) = (corners[index], corners[fc_index(index, 4)]);
        sum = sum.add(
            following
                .sub(current)
                .cross(centre.sub(current))
                .scale(0.5)
                .mag(),
        );
    }
    let root_v_small = F64x2::splat(ROOT_V_SMALL);
    root_v_small
        .select_lt(
            area_mag,
            area_mag.div(sum.add(root_v_small)),
            F64x2::splat(1.0),
        )
        .lanes()
}

/// `primitiveMeshTools::facePyramidVolume`: the smaller of the owner pyramid
/// volume, negated so that a face pointing out of its owner is positive, and
/// on internal faces the neighbour pyramid volume (m³).
#[inline(always)]
fn pyramid_volume<L: Label>(
    points: &[Point3],
    face: &[L],
    area_normal: Point3,
    owner: Point3,
    neighbour: Option<Point3>,
) -> f64 {
    let centre = face_centre(points, face);
    let owner = -((1.0 / 3.0) * dot(area_normal, owner - centre));
    match neighbour {
        Some(neighbour) => owner.min((1.0 / 3.0) * dot(area_normal, neighbour - centre)),
        None => owner,
    }
}

/// `polyMeshTetDecomposition::minQuality`: the lowest quality of the fan of
/// tets from `centre` over the face triangulated from vertex `base`, oriented
/// for the owner or the neighbour side.
#[inline(always)]
fn fan_quality<L: Label>(
    points: &[Point3],
    face: &[L],
    centre: Point3,
    owner: bool,
    base: usize,
) -> f64 {
    let count = face.len();
    let apex = points[face[base].index()];
    let mut quality = V_GREAT;
    for tet in 1..count - 1 {
        let first = if tet + base < count {
            tet + base
        } else {
            tet + base - count
        };
        let second = fc_index(first, count);
        let (a, b) = if owner {
            (first, second)
        } else {
            (second, first)
        };
        let value =
            TetBase::new(centre, apex, points[face[a].index()]).quality(points[face[b].index()]);
        if value < quality {
            quality = value;
        }
    }
    quality
}

/// `minQuality`'s running minimum over a two-tet fan.
#[inline(always)]
fn fan_minimum(first: f64, second: f64) -> f64 {
    let mut quality = V_GREAT;
    if first < quality {
        quality = first;
    }
    if second < quality {
        quality = second;
    }
    quality
}

/// `findSharedBasePoint` (with a neighbour centre) or `findBasePoint`: whether
/// some base vertex gives a fan above `tolerance` on every side, and the
/// quality of the first such fan, or of the best fan when there is none. A
/// quad's first fan is evaluated two tets at a time.
#[inline(always)]
fn base_point<L: Label>(
    points: &[Point3],
    face: &[L],
    owner_centre: Point3,
    neighbour_centre: Option<Point3>,
    tolerance: f64,
) -> (bool, f64) {
    let mut best = f64::NEG_INFINITY;
    let mut first_base = 0;
    if let [p0, p1, p2, p3] = face {
        let [p0, p1, p2, p3] = [p0, p1, p2, p3].map(|point| points[point.index()]);
        let apex = Point3x2::splat(p0);
        let quality = match neighbour_centre {
            Some(centre) => {
                // Lanes: the owner fan's tet beside the neighbour fan's.
                let centres = Point3x2::new(owner_centre, centre);
                let [own_first, nei_first] = TetBases::new(centres, apex, Point3x2::new(p1, p2))
                    .quality(Point3x2::new(p2, p1));
                let [own_second, nei_second] = TetBases::new(centres, apex, Point3x2::new(p2, p3))
                    .quality(Point3x2::new(p3, p2));
                let owner = fan_minimum(own_first, own_second);
                let neighbour = fan_minimum(nei_first, nei_second);
                if owner < neighbour { owner } else { neighbour }
            }
            None => {
                let [first, second] =
                    TetBases::new(Point3x2::splat(owner_centre), apex, Point3x2::new(p1, p2))
                        .quality(Point3x2::new(p2, p3));
                fan_minimum(first, second)
            }
        };
        if quality > tolerance {
            return (true, quality);
        }
        best = best.max(quality);
        first_base = 1;
    }
    for base in first_base..face.len() {
        let owner = fan_quality(points, face, owner_centre, true, base);
        let quality = match neighbour_centre {
            Some(centre) => {
                let neighbour = fan_quality(points, face, centre, false, base);
                if owner < neighbour { owner } else { neighbour }
            }
            None => owner,
        };
        if quality > tolerance {
            return (true, quality);
        }
        best = best.max(quality);
    }
    (false, best)
}

/// `polyMeshTetDecomposition::checkFaceTets` for one face. It fails when a
/// tet from the face centre to the owner (or, on internal faces, neighbour)
/// cell centre is not beyond `tolerance` on that side, or when no base vertex
/// gives a fan above it for both cells (`coupled`: the neighbour, or the
/// transformed centre of a cyclic mate's owner; the owner alone elsewhere).
/// Returns the lowest oriented quality of those tets and of the first
/// admissible fan (the best fan when none is), and whether the face fails.
#[inline(always)]
fn face_tets<L: Label>(
    points: &[Point3],
    face: &[L],
    centre: Point3,
    owner: Point3,
    neighbour: Option<Point3>,
    coupled: Option<Point3>,
    tolerance: f64,
) -> (f64, bool) {
    let count = face.len();
    let at = |index: usize| points[face[index].index()];
    // Owner tets must be negative beyond `tolerance`, neighbour tets positive;
    // two edges' tets go in lanes, and the running minimum keeps the order of
    // the one-tet-at-a-time loop.
    let mut worst = f64::INFINITY;
    let mut fails = false;
    let mut index = 0;
    while index + 1 < count {
        let bases = TetBases::new(
            Point3x2::new(at(index), at(index + 1)),
            Point3x2::new(at(index + 1), at(fc_index(index + 1, count))),
            Point3x2::splat(centre),
        );
        let [own_first, own_second] = bases.quality(Point3x2::splat(owner));
        match neighbour {
            Some(neighbour) => {
                let [nei_first, nei_second] = bases.quality(Point3x2::splat(neighbour));
                fails |= own_first > -tolerance
                    || nei_first < tolerance
                    || own_second > -tolerance
                    || nei_second < tolerance;
                worst = worst
                    .min(-own_first)
                    .min(nei_first)
                    .min(-own_second)
                    .min(nei_second);
            }
            None => {
                fails |= own_first > -tolerance || own_second > -tolerance;
                worst = worst.min(-own_first).min(-own_second);
            }
        }
        index += 2;
    }
    if index < count {
        let base = TetBase::new(at(index), at(fc_index(index, count)), centre);
        let own = base.quality(owner);
        fails |= own > -tolerance;
        worst = worst.min(-own);
        if let Some(neighbour) = neighbour {
            let nei = base.quality(neighbour);
            fails |= nei < tolerance;
            worst = worst.min(nei);
        }
    }
    let (admissible, fan) = base_point(points, face, owner, coupled, tolerance);
    (worst.min(fan), fails || !admissible)
}

/// `polyMeshTools::volRatio`: the smaller over the larger cell volume across
/// an internal or coupled face; 1 on uncoupled boundary faces.
#[inline(always)]
fn volume_ratio<L: Label>(
    topology: &Topology<L>,
    volumes: &[f64],
    coupling: &Coupling,
    face: usize,
) -> f64 {
    let ratio = |first: f64, second: f64| first.min(second) / (first.max(second) + V_SMALL);
    let owner = volumes[topology.owner[face].index()];
    if face < topology.neighbour.len() {
        ratio(owner, volumes[topology.neighbour[face].index()])
    } else if let Some(mate) = coupling.mate(face) {
        ratio(owner, volumes[topology.owner[mate].index()])
    } else {
        1.0
    }
}

/// `primitiveMeshTools::faceConcavity` at `checkFaceAngles`' largest angle:
/// the largest sine of a corner turning against the face normal by at least
/// `max_sine`; zero when there is none.
///
/// A corner whose unnormalised edge cross product points along the face area
/// by more than 1e-12 of `|e_prev| |e| |A|` is convex beyond any rounding of
/// OpenFOAM's normalised test (a few 1e-15), so it is decided without the
/// normalisations; every other corner is evaluated as OpenFOAM does.
#[inline(always)]
fn concavity<L: Label>(
    points: &[Point3],
    face: &[L],
    area: Point3,
    area_mag: f64,
    max_sine: f64,
) -> f64 {
    let count = face.len();
    let area_sqr = dot(area, area);
    let mut previous = points[face[0].index()] - points[face[count - 1].index()];
    let mut previous_sqr = dot(previous, previous);
    let mut largest = 0.0_f64;
    for index in 0..count {
        let edge = points[face[fc_index(index, count)].index()] - points[face[index].index()];
        let edge_sqr = dot(edge, edge);
        let along = dot(cross(previous, edge), area);
        // 4e-30 = (2 SMALL)², so both edges are surely longer than SMALL.
        let convex = previous_sqr > 4e-30
            && edge_sqr > 4e-30
            && along > 0.0
            && along * along > 1e-24 * previous_sqr * edge_sqr * area_sqr;
        if !convex {
            let previous_mag = previous_sqr.sqrt();
            let edge_mag = edge_sqr.sqrt();
            if previous_mag > SMALL && edge_mag > SMALL {
                let normal = cross(
                    previous / (previous_mag + ROOT_V_SMALL),
                    edge / (edge_mag + ROOT_V_SMALL),
                );
                let magnitude = mag(normal);
                // `magEdgeNormal < maxSin` keeps an aligned corner, as OpenFOAM
                // branches (a NaN is not aligned).
                let aligned = magnitude < max_sine;
                if !aligned && dot(normal / magnitude, area / (area_mag + ROOT_V_SMALL)) < SMALL {
                    largest = largest.max(magnitude);
                }
            }
        }
        previous = edge;
        previous_sqr = edge_sqr;
    }
    largest
}

/// `primitiveMeshTools::faceFlatness`: the face area over the summed areas of
/// the triangles from each edge to the face centre; 1 for triangles and for
/// faces of (almost) zero area.
#[inline(always)]
fn flatness<L: Label>(points: &[Point3], face: &[L], centre: Point3, area_mag: f64) -> f64 {
    let flat_enough = face.len() > 3 && area_mag > ROOT_V_SMALL;
    if !flat_enough {
        return 1.0;
    }
    let count = face.len();
    let at = |index: usize| points[face[index].index()];
    let mut sum = 0.0;
    let mut index = 0;
    while index + 1 < count {
        let current = Point3x2::new(at(index), at(index + 1));
        let following = Point3x2::new(at(index + 1), at(fc_index(index + 1, count)));
        let [first, second] = following
            .sub(current)
            .cross(Point3x2::splat(centre).sub(current))
            .scale(0.5)
            .mag()
            .lanes();
        sum += first;
        sum += second;
        index += 2;
    }
    if index < count {
        let (current, following) = (at(index), at(fc_index(index, count)));
        sum += mag(cross(following - current, centre - current) * 0.5);
    }
    area_mag / (sum + ROOT_V_SMALL)
}

/// `primitiveMeshTools::cellDeterminant` of `cell`: the normalised determinant of the summed
/// outer products of its internal and coupled face areas; 1 for one-dimensional meshes, and in 2-D
/// the missing direction's diagonal set to 1.
#[inline]
pub(crate) fn cell_determinant<L: Label>(
    geom: &Geometry<L>,
    coupling: &Coupling,
    dimensions: usize,
    missing_direction: Option<usize>,
    cell: usize,
) -> f64 {
    if dimensions == 1 {
        return 1.0;
    }
    let faces = geom.cell_faces(cell);
    let coupled = || {
        faces
            .iter()
            .map(|face| face.index())
            .filter(|face| coupling.is_coupled(*face))
    };
    let mut sum = 0.0;
    let mut count = 0_usize;
    for face in coupled() {
        sum += geom.face_area_magnitudes[face];
        count += 1;
    }
    if count == 0 || sum < ROOT_V_SMALL {
        return 0.0;
    }
    let average = sum / count as f64;
    let [mut xx, mut xy, mut xz, mut yy, mut yz, mut zz] = [0.0; 6];
    for face in coupled() {
        let v = geom.face_areas[face] / average;
        xx = fma(v.x, v.x, xx);
        yy = fma(v.y, v.y, yy);
        xy = fma(v.x, v.y, xy);
        yz = fma(v.y, v.z, yz);
        xz = fma(v.x, v.z, xz);
        zz = fma(v.z, v.z, zz);
    }
    match missing_direction {
        Some(0) => xx = 1.0,
        Some(1) => yy = 1.0,
        Some(_) => zz = 1.0,
        None => {}
    }
    // `SymmTensor::det` (SymmTensorI.H), each later product fused.
    let determinant = fma(
        -xz,
        xz * yy,
        fma(
            -zz,
            xy * xy,
            fma(
                -yz,
                xx * yz,
                fma(yz, xz * xy, fma(xz, xy * yz, xx * yy * zz)),
            ),
        ),
    );
    determinant.abs() / 8.0
}

/// `primitiveMesh::checkConcaveCells` of `cell`: the largest cosine between a face's outward
/// unit normal and the unit direction from that face's centre to another face centre of the cell.
/// A pair's two directions are exact negations of one another, so each pair is normalised once.
#[inline]
pub(crate) fn concave_cell_cosine<L: Label>(
    topology: &Topology<L>,
    geom: &Geometry<L>,
    normals: &mut Vec<Point3>,
    cell: usize,
) -> f64 {
    let faces = geom.cell_faces(cell);
    normals.clear();
    normals.extend(faces.iter().map(|face| {
        let face = face.index();
        let magnitude = geom.face_area_magnitudes[face];
        let normal = geom.face_areas[face]
            / if magnitude > V_SMALL {
                magnitude
            } else {
                V_SMALL
            };
        if topology.owner[face].index() == cell {
            normal
        } else {
            -normal
        }
    }));
    let centres = &geom.face_centres;
    let mut largest = f64::NEG_INFINITY;
    for (index, face) in faces.iter().enumerate() {
        for (other_index, other) in faces.iter().enumerate().skip(index + 1) {
            let direction = centres[other.index()] - centres[face.index()];
            let length = mag(direction);
            let unit = direction / if length > V_SMALL { length } else { V_SMALL };
            largest = largest
                .max(dot(unit, normals[index]))
                .max(-dot(unit, normals[other_index]));
        }
    }
    largest
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::exact::Geometry;
    use crate::foam::tet_quality;
    use crate::tests::{geometry_of, rows_of, wide};
    use opengrid_io::PolyMesh;

    fn concave_cell_cosines(mesh: &PolyMesh, geom: &Geometry<usize>) -> Vec<f64> {
        let topology = wide(mesh);
        let mut normals = Vec::new();
        (0..geom.cell_count())
            .map(|cell| concave_cell_cosine(&topology, geom, &mut normals, cell))
            .collect()
    }

    /// `face::areaNormal` as face.C evaluates it (a fan of half cross
    /// products from the vertex mean, each added to the sum).
    fn area_normal(points: &[Point3], face: &[usize]) -> Point3 {
        if let [a, b, c] = face {
            let (a, b, c) = (points[*a], points[*b], points[*c]);
            return cross(b - a, c - a) * 0.5;
        }
        let mut mean = Point3::ZERO;
        for point in face {
            mean += points[*point];
        }
        let mean = mean / face.len() as f64;
        let mut normal = Point3::ZERO;
        for (index, point) in face.iter().enumerate() {
            let current = points[*point];
            let following = points[face[(index + 1) % face.len()]];
            normal = fma_vector(0.5, cross(following - current, mean - current), normal);
        }
        normal
    }

    /// `checkConcaveCells`' cosines, every pair evaluated as OpenFOAM does.
    fn literal_concave_cell_cosines(mesh: &PolyMesh, geom: &Geometry<usize>) -> Vec<f64> {
        (0..mesh.cell_count())
            .map(|cell| {
                let faces = geom.cell_faces(cell);
                let mut largest = f64::NEG_INFINITY;
                for face in faces {
                    let area = geom.face_areas[*face];
                    let magnitude = mag(area);
                    let mut normal = area
                        / if magnitude > V_SMALL {
                            magnitude
                        } else {
                            V_SMALL
                        };
                    if mesh.owner(*face) != cell {
                        normal = -normal;
                    }
                    for other in faces.iter().filter(|other| *other != face) {
                        let direction = geom.face_centres[*other] - geom.face_centres[*face];
                        let length = mag(direction);
                        let direction = direction / if length > V_SMALL { length } else { V_SMALL };
                        largest = largest.max(dot(direction, normal));
                    }
                }
                largest
            })
            .collect()
    }

    /// `faceConcavity` with every edge normalised, as OpenFOAM evaluates it.
    fn literal_concavity(points: &[Point3], face: &[usize], area: Point3, max_sine: f64) -> f64 {
        let normal = area / (mag(area) + ROOT_V_SMALL);
        let count = face.len();
        let mut previous = points[face[0]] - points[face[count - 1]];
        let mut previous_mag = mag(previous);
        previous = previous / (previous_mag + ROOT_V_SMALL);
        let mut largest = 0.0_f64;
        for index in 0..count {
            let edge = points[face[(index + 1) % count]] - points[face[index]];
            let edge_mag = mag(edge);
            let edge = edge / (edge_mag + ROOT_V_SMALL);
            if previous_mag > SMALL && edge_mag > SMALL {
                let edge_normal = cross(previous, edge);
                let magnitude = mag(edge_normal);
                let aligned = magnitude < max_sine;
                if !aligned && dot(edge_normal / magnitude, normal) < SMALL {
                    largest = largest.max(magnitude);
                }
            }
            previous = edge;
            previous_mag = edge_mag;
        }
        largest
    }

    /// A lattice whose interior nodes move by up to 0.7 cell: concave,
    /// warped, inverted and clean cells side by side.
    fn rough_lattice() -> PolyMesh {
        let mut state = 0x9e37_79b9_7f4a_7c15_u64;
        let mut jitter = || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            (state >> 11) as f64 / (1u64 << 53) as f64 - 0.5
        };
        let mut offsets = Vec::new();
        for _ in 0..(7 * 6 * 5) {
            offsets.push(Point3::new(jitter(), jitter(), jitter()));
        }
        crate::tests::lattice([6, 5, 4], |i, j, k| {
            let interior = i > 0 && i < 6 && j > 0 && j < 5 && k > 0 && k < 4;
            let offset = if interior {
                offsets[(i * 6 + j) * 5 + k] * 1.4
            } else {
                Point3::ZERO
            };
            Point3::new(i as f64, j as f64, k as f64) + offset
        })
    }

    #[test]
    fn fast_paths_reproduce_the_openfoam_evaluation_bit_for_bit() {
        for mesh in [rough_lattice(), crate::tests::order_097()] {
            let geom = geometry_of(&mesh);
            let topology = wide(&mesh);
            let coupling = crate::exact::coupling(&mesh, &topology, &geom).unwrap();
            let rows = rows_of(&mesh, &geom, &coupling, 1e-30, 0.17);
            for (face_id, face) in topology.faces.iter().enumerate() {
                let owner = geom.cell_centres[topology.owner[face_id]];
                let (centre, area) = (geom.face_centres[face_id], geom.face_areas[face_id]);
                let area_mag = geom.face_area_magnitudes[face_id];
                let neighbour = (face_id < mesh.internal_face_count())
                    .then(|| geom.cell_centres[topology.neighbour[face_id]])
                    .or(coupling.centre(face_id));
                let expected = match neighbour {
                    Some(other) => [
                        orthogonality(owner, other, area, area_mag),
                        skewness(&mesh.points, face, centre, area, owner, other),
                        weight(centre, area, owner, other),
                    ],
                    None => [
                        1.0,
                        boundary_skewness(&mesh.points, face, centre, area, area_mag, owner),
                        1.0,
                    ],
                };
                let actual = [
                    rows[face_id].orthogonality,
                    rows[face_id].skewness,
                    rows[face_id].interpolation_weight,
                ];
                assert_eq!(
                    actual.map(f64::to_bits),
                    expected.map(f64::to_bits),
                    "face {face_id}"
                );
                let area_normal = geom
                    .area_normal_exceptions
                    .iter()
                    .find(|(exception, _)| *exception == face_id)
                    .map_or(area, |(_, value)| *value);
                let internal = (face_id < mesh.internal_face_count())
                    .then(|| geom.cell_centres[topology.neighbour[face_id]]);
                assert_eq!(
                    rows[face_id].pyramid_volume.to_bits(),
                    pyramid_volume(&mesh.points, face, area_normal, owner, internal).to_bits()
                );
                assert_eq!(
                    rows[face_id].flatness.to_bits(),
                    flatness(&mesh.points, face, centre, area_mag).to_bits()
                );
            }
            let literal = literal_concave_cell_cosines(&mesh, &geom);
            let fast = concave_cell_cosines(&mesh, &geom);
            assert!(
                literal
                    .iter()
                    .zip(&fast)
                    .all(|(literal, fast)| literal.to_bits() == fast.to_bits())
            );
            let max_sine = (10.0 * std::f64::consts::PI / 180.0).sin();
            for (face_id, face) in topology.faces.iter().enumerate() {
                let area = geom.face_areas[face_id];
                assert_eq!(
                    concavity(
                        &mesh.points,
                        face,
                        area,
                        geom.face_area_magnitudes[face_id],
                        max_sine
                    )
                    .to_bits(),
                    literal_concavity(&mesh.points, face, area, max_sine).to_bits()
                );
                let mesh_area = geom
                    .area_normal_exceptions
                    .iter()
                    .find(|(exception, _)| *exception == face_id)
                    .map_or(area, |(_, value)| *value);
                let exact = area_normal(&mesh.points, face);
                assert_eq!(
                    (
                        mesh_area.x.to_bits(),
                        mesh_area.y.to_bits(),
                        mesh_area.z.to_bits()
                    ),
                    (exact.x.to_bits(), exact.y.to_bits(), exact.z.to_bits())
                );
            }
        }
        // The rough lattice exercises the slow paths.
        let mesh = rough_lattice();
        let geom = geometry_of(&mesh);
        assert!(
            concave_cell_cosines(&mesh, &geom)
                .iter()
                .any(|value| *value > -1e-6)
        );
        let max_sine = (10.0 * std::f64::consts::PI / 180.0).sin();
        assert!(
            wide(&mesh)
                .faces
                .iter()
                .enumerate()
                .any(|(face_id, face)| concavity(
                    &mesh.points,
                    face,
                    geom.face_areas[face_id],
                    geom.face_area_magnitudes[face_id],
                    max_sine
                ) > 0.0)
        );
    }

    fn raw(path: &std::path::Path) -> Vec<f64> {
        std::fs::read(path)
            .unwrap_or_else(|error| panic!("{}: {error}", path.display()))
            .as_chunks::<8>()
            .0
            .iter()
            .map(|bytes| f64::from_le_bytes(*bytes))
            .collect()
    }

    fn labels(path: &std::path::Path) -> Vec<usize> {
        std::fs::read(path)
            .unwrap()
            .as_chunks::<4>()
            .0
            .iter()
            .map(|bytes| i32::from_le_bytes(*bytes) as usize)
            .collect()
    }

    /// Values of `case` that differ in any bit from the pinned library's
    /// (`case/dump`, written by `dumpGeometry`), per quantity.
    fn oracle_mismatches(case: &std::path::Path) -> Vec<(&'static str, usize)> {
        let mesh = opengrid_io::read_poly_mesh(case.join("constant/polyMesh")).unwrap();
        let geom = geometry_of(&mesh);
        let topology = wide(&mesh);
        let metrics = crate::exact_metrics(&mesh).unwrap();
        let report = metrics.report(crate::QualityProfile::Openfoam, &crate::DEFAULT_TARGETS);
        let dump = case.join("dump");
        let differing = |ours: &[f64], theirs: &[f64]| {
            assert_eq!(ours.len(), theirs.len());
            ours.iter()
                .zip(theirs)
                .filter(|(ours, theirs)| ours.to_bits() != theirs.to_bits())
                .count()
        };
        // OpenGrid transforms a cyclic mate's cell centre with its own
        // rotation, not `cyclicPolyPatch::calcTransforms`' tensor, so on
        // coupled faces the three rows that use it are compared apart.
        let coupling = crate::exact::coupling(&mesh, &topology, &geom).unwrap();
        let split = |ours: &[f64], theirs: &[f64]| {
            let mut counts = [0, 0];
            for (face, (ours, theirs)) in ours.iter().zip(theirs).enumerate() {
                if ours.to_bits() != theirs.to_bits() {
                    counts[usize::from(coupling.centre(face).is_some())] += 1;
                }
            }
            counts
        };
        let [orthogonality, coupled_orthogonality] = split(
            &metrics.non_orthogonality_cosine,
            &raw(&dump.join("orthogonality")),
        );
        let [skewness, coupled_skewness] = split(&metrics.skewness, &raw(&dump.join("skewness")));
        let [weights, coupled_weights] =
            split(&metrics.interpolation_weight, &raw(&dump.join("weights")));
        eprintln!(
            "{}: coupled faces {}, differing orthogonality {coupled_orthogonality}, skewness {coupled_skewness}, weight {coupled_weights}",
            case.display(),
            (0..mesh.face_count())
                .filter(|face| coupling.centre(*face).is_some())
                .count()
        );
        let flat = |values: &[Point3]| {
            values
                .iter()
                .flat_map(|value| [value.x, value.y, value.z])
                .collect::<Vec<_>>()
        };
        let internal = mesh.internal_face_count();
        let owner_pyramids = raw(&dump.join("ownerPyramids"));
        let neighbour_pyramids = raw(&dump.join("neighbourPyramids"));
        let pyramids = owner_pyramids
            .iter()
            .enumerate()
            .map(|(face, owner)| {
                if face < internal {
                    owner.min(neighbour_pyramids[face])
                } else {
                    *owner
                }
            })
            .collect::<Vec<_>>();
        let owner_fans = topology
            .faces
            .iter()
            .enumerate()
            .map(|(face_id, face)| {
                fan_quality(
                    &mesh.points,
                    face,
                    geom.cell_centres[topology.owner[face_id]],
                    true,
                    0,
                )
            })
            .collect::<Vec<_>>();
        let neighbour_fans = (0..internal)
            .map(|face_id| {
                fan_quality(
                    &mesh.points,
                    topology.faces.get(face_id),
                    geom.cell_centres[topology.neighbour[face_id]],
                    false,
                    0,
                )
            })
            .collect::<Vec<_>>();
        let set = |name: &str, ours: &[usize]| usize::from(labels(&dump.join(name)) != ours);
        vec![
            (
                "points",
                differing(&flat(&mesh.points), &raw(&dump.join("points"))),
            ),
            (
                "face centres",
                differing(&flat(&geom.face_centres), &raw(&dump.join("faceCentres"))),
            ),
            (
                "face areas",
                differing(&flat(&geom.face_areas), &raw(&dump.join("faceAreas"))),
            ),
            (
                "cell centres",
                differing(&flat(&geom.cell_centres), &raw(&dump.join("cellCentres"))),
            ),
            (
                "cell volumes",
                differing(&geom.cell_volumes, &raw(&dump.join("cellVolumes"))),
            ),
            ("orthogonality", orthogonality),
            ("skewness", skewness),
            ("weights", weights),
            (
                "volume ratio",
                differing(&metrics.volume_ratio, &raw(&dump.join("volumeRatio"))),
            ),
            (
                "determinant",
                differing(&metrics.cell_determinant, &raw(&dump.join("determinant"))),
            ),
            (
                "openness",
                differing(&metrics.cell_openness, &raw(&dump.join("openness"))),
            ),
            (
                "flatness",
                differing(&metrics.face_flatness, &raw(&dump.join("flatness"))),
            ),
            (
                "concavity",
                differing(&metrics.face_concavity, &raw(&dump.join("concavity"))),
            ),
            (
                "pyramids",
                differing(&metrics.face_pyramid_volume, &pyramids),
            ),
            (
                "owner fans",
                differing(&owner_fans, &raw(&dump.join("ownerFanQuality"))),
            ),
            (
                "neighbour fans",
                differing(&neighbour_fans, &raw(&dump.join("neighbourFanQuality"))),
            ),
            (
                "lowQualityTetFaces",
                set("lowQualityTetFaces", &report.labels["lowQualityTetFaces"]),
            ),
            (
                "concaveCells",
                set("concaveCells", &report.labels["concaveCells"]),
            ),
            (
                "nonOrthoFaces",
                set("nonOrthoFaces", &report.labels["nonOrthoFaces"]),
            ),
        ]
    }

    /// `OPENGRID_ORACLE_CASES`: case directories (`constant/polyMesh` and the
    /// `dump` of `dumpGeometry`), colon-separated, to compare beside the fixtures.
    #[test]
    fn every_value_equals_the_pinned_librarys_bit_for_bit() {
        let fixtures = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/fixtures/order-038-oracle");
        let mut cases = std::fs::read_dir(&fixtures)
            .unwrap()
            .map(|entry| entry.unwrap().path())
            .collect::<Vec<_>>();
        cases.sort();
        if let Ok(extra) = std::env::var("OPENGRID_ORACLE_CASES") {
            cases.extend(extra.split(':').map(std::path::PathBuf::from));
        }
        for case in cases {
            let mismatches = oracle_mismatches(&case);
            eprintln!("{}: {mismatches:?}", case.display());
            assert!(
                mismatches.iter().all(|(_, count)| *count == 0),
                "{}: {mismatches:?}",
                case.display()
            );
        }
    }

    #[test]
    fn fan_and_face_centre_tets_use_the_tet_evaluated_afresh() {
        let mesh = rough_lattice();
        let geom = geometry_of(&mesh);
        let topology = wide(&mesh);
        for (face_id, face) in topology.faces.iter().enumerate() {
            let owner = geom.cell_centres[topology.owner[face_id]];
            for base in 0..face.len() {
                let apex = mesh.points[face[base]];
                let mut expected = V_GREAT;
                for tet in 1..face.len() - 1 {
                    let first = (tet + base) % face.len();
                    let second = (first + 1) % face.len();
                    expected = expected.min(tet_quality(
                        owner,
                        apex,
                        mesh.points[face[first]],
                        mesh.points[face[second]],
                    ));
                }
                assert_eq!(
                    fan_quality(&mesh.points, face, owner, true, base).to_bits(),
                    expected.to_bits()
                );
            }
        }
    }

    #[test]
    fn chunk_boundaries_leave_every_row_unchanged() {
        for mesh in [rough_lattice(), crate::tests::order_097()] {
            let geom = geometry_of(&mesh);
            let topology = wide(&mesh);
            let coupling = crate::exact::coupling(&mesh, &topology, &geom).unwrap();
            let whole = rows_of(&mesh, &geom, &coupling, 1e-30, 0.17);
            let plan = FaceRowPlan::new(&topology, 1e-30, 0.17);
            for chunk in [2, 6, 4096] {
                let mut rows = FaceRows::default();
                let mut chunked = Vec::new();
                for start in (0..topology.faces.len()).step_by(chunk) {
                    let end = (start + chunk).min(topology.faces.len());
                    face_rows(
                        &mesh.points,
                        &topology,
                        &geom,
                        &coupling,
                        &plan,
                        start..end,
                        &mut rows,
                    );
                    chunked.extend((0..rows.len()).map(|offset| rows.row(offset)));
                }
                let bits = |rows: &[FaceRow]| {
                    rows.iter()
                        .map(|row| {
                            (
                                [
                                    row.orthogonality,
                                    row.skewness,
                                    row.interpolation_weight,
                                    row.pyramid_volume,
                                    row.tet_quality,
                                    row.volume_ratio,
                                    row.concavity,
                                    row.flatness,
                                ]
                                .map(f64::to_bits),
                                row.low_quality_tet,
                            )
                        })
                        .collect::<Vec<_>>()
                };
                assert_eq!(bits(&chunked), bits(&whole), "chunk {chunk}");
            }
        }
    }
}
