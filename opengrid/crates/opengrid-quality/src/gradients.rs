use std::collections::{BTreeMap, BTreeSet, HashMap};

use opengrid_geom::Point3;
use opengrid_io::PolyMesh;
use serde::{Deserialize, Serialize};

use crate::exact::{geometry, mesh_directions};
use crate::{QualityError, ROOT_V_SMALL, V_SMALL};

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MetricGradient {
    pub value: f64,
    pub nodes: BTreeMap<usize, [f64; 3]>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FaceMetricGradients {
    pub interpolation_weight: MetricGradient,
    pub skewness: MetricGradient,
    pub non_orthogonality: MetricGradient,
}

#[derive(Debug, Clone)]
struct Dual {
    value: f64,
    derivative: Vec<f64>,
}

impl Dual {
    fn constant(value: f64, variables: usize) -> Self {
        Self {
            value,
            derivative: vec![0.0; variables],
        }
    }

    fn variable(value: f64, variable: usize, variables: usize) -> Self {
        let mut derivative = vec![0.0; variables];
        derivative[variable] = 1.0;
        Self { value, derivative }
    }

    fn add(&self, other: &Self) -> Self {
        Self {
            value: self.value + other.value,
            derivative: self
                .derivative
                .iter()
                .zip(&other.derivative)
                .map(|(first, second)| first + second)
                .collect(),
        }
    }

    fn neg(&self) -> Self {
        Self {
            value: -self.value,
            derivative: self.derivative.iter().map(|value| -value).collect(),
        }
    }

    fn sub(&self, other: &Self) -> Self {
        self.add(&other.neg())
    }

    fn mul(&self, other: &Self) -> Self {
        Self {
            value: self.value * other.value,
            derivative: self
                .derivative
                .iter()
                .zip(&other.derivative)
                .map(|(first, second)| first * other.value + second * self.value)
                .collect(),
        }
    }

    fn scale(&self, value: f64) -> Self {
        Self {
            value: self.value * value,
            derivative: self
                .derivative
                .iter()
                .map(|derivative| derivative * value)
                .collect(),
        }
    }

    fn reciprocal(&self) -> Self {
        Self {
            value: 1.0 / self.value,
            derivative: self
                .derivative
                .iter()
                .map(|derivative| -derivative / self.value.powi(2))
                .collect(),
        }
    }

    fn div(&self, other: &Self) -> Self {
        self.mul(&other.reciprocal())
    }

    fn sqrt(&self) -> Self {
        let root = self.value.sqrt();
        Self {
            value: root,
            derivative: self
                .derivative
                .iter()
                .map(|derivative| derivative / (2.0 * root))
                .collect(),
        }
    }

    fn abs(&self) -> Self {
        let sign = self.value.signum();
        Self {
            value: self.value.abs(),
            derivative: self
                .derivative
                .iter()
                .map(|derivative| sign * derivative)
                .collect(),
        }
    }

    fn acos(&self) -> Self {
        let scale = -1.0 / (1.0 - self.value.powi(2)).sqrt();
        Self {
            value: self.value.acos(),
            derivative: self
                .derivative
                .iter()
                .map(|derivative| scale * derivative)
                .collect(),
        }
    }
}

#[derive(Debug, Clone)]
struct DualVec {
    values: [Dual; 3],
}

impl DualVec {
    fn constant(value: Point3, variables: usize) -> Self {
        Self {
            values: [
                Dual::constant(value.x, variables),
                Dual::constant(value.y, variables),
                Dual::constant(value.z, variables),
            ],
        }
    }

    fn variable(value: Point3, offset: usize, variables: usize) -> Self {
        Self {
            values: [
                Dual::variable(value.x, offset, variables),
                Dual::variable(value.y, offset + 1, variables),
                Dual::variable(value.z, offset + 2, variables),
            ],
        }
    }

    fn add(&self, other: &Self) -> Self {
        Self {
            values: std::array::from_fn(|index| self.values[index].add(&other.values[index])),
        }
    }

    fn sub(&self, other: &Self) -> Self {
        Self {
            values: std::array::from_fn(|index| self.values[index].sub(&other.values[index])),
        }
    }

    fn scale(&self, value: f64) -> Self {
        Self {
            values: std::array::from_fn(|index| self.values[index].scale(value)),
        }
    }

    fn mul(&self, value: &Dual) -> Self {
        Self {
            values: std::array::from_fn(|index| self.values[index].mul(value)),
        }
    }

    fn div(&self, value: &Dual) -> Self {
        Self {
            values: std::array::from_fn(|index| self.values[index].div(value)),
        }
    }

    fn dot(&self, other: &Self) -> Dual {
        let terms =
            std::array::from_fn::<_, 3, _>(|index| self.values[index].mul(&other.values[index]));
        terms[0].add(&terms[1]).add(&terms[2])
    }

    fn cross(&self, other: &Self) -> Self {
        Self {
            values: [
                self.values[1]
                    .mul(&other.values[2])
                    .sub(&self.values[2].mul(&other.values[1])),
                self.values[2]
                    .mul(&other.values[0])
                    .sub(&self.values[0].mul(&other.values[2])),
                self.values[0]
                    .mul(&other.values[1])
                    .sub(&self.values[1].mul(&other.values[0])),
            ],
        }
    }

    fn norm(&self) -> Dual {
        self.dot(self).sqrt()
    }
}

fn sum_scalars(values: impl IntoIterator<Item = Dual>, variables: usize) -> Dual {
    values
        .into_iter()
        .fold(Dual::constant(0.0, variables), |sum, value| sum.add(&value))
}

fn sum_vectors(values: impl IntoIterator<Item = DualVec>, variables: usize) -> DualVec {
    values
        .into_iter()
        .fold(DualVec::constant(Point3::ZERO, variables), |sum, value| {
            sum.add(&value)
        })
}

struct Context<'a> {
    mesh: &'a PolyMesh,
    cell_faces: Vec<Vec<usize>>,
    cell_signs: Vec<Vec<f64>>,
    node_ids: Vec<usize>,
    points: BTreeMap<usize, DualVec>,
    variables: usize,
    face_cache: HashMap<usize, (DualVec, DualVec)>,
    cell_cache: HashMap<usize, DualVec>,
}

impl<'a> Context<'a> {
    fn new(
        mesh: &'a PolyMesh,
        node_ids: Vec<usize>,
        cell_faces: Vec<Vec<usize>>,
        cell_signs: Vec<Vec<f64>>,
    ) -> Self {
        let variables = 3 * node_ids.len();
        let points = node_ids
            .iter()
            .enumerate()
            .map(|(index, node)| {
                (
                    *node,
                    DualVec::variable(mesh.points[*node], 3 * index, variables),
                )
            })
            .collect();
        Self {
            mesh,
            cell_faces,
            cell_signs,
            node_ids,
            points,
            variables,
            face_cache: HashMap::new(),
            cell_cache: HashMap::new(),
        }
    }

    fn point(&self, node: usize) -> DualVec {
        self.points
            .get(&node)
            .cloned()
            .unwrap_or_else(|| DualVec::constant(self.mesh.points[node], self.variables))
    }

    fn face_geometry(&mut self, face: usize) -> (DualVec, DualVec) {
        if let Some(value) = self.face_cache.get(&face) {
            return value.clone();
        }
        let vertices = self
            .mesh
            .face(face)
            .iter()
            .map(|node| self.point(node))
            .collect::<Vec<_>>();
        let estimate = sum_vectors(vertices.iter().cloned(), self.variables)
            .scale(1.0 / vertices.len() as f64);
        let mut normals = Vec::with_capacity(vertices.len());
        let mut weighted_centres = Vec::with_capacity(vertices.len());
        let mut magnitudes = Vec::with_capacity(vertices.len());
        for (index, vertex) in vertices.iter().enumerate() {
            let following = &vertices[(index + 1) % vertices.len()];
            let normal = following.sub(vertex).cross(&estimate.sub(vertex));
            let magnitude = normal.norm();
            weighted_centres.push(vertex.add(following).add(&estimate).mul(&magnitude));
            normals.push(normal);
            magnitudes.push(magnitude);
        }
        let total_magnitude = sum_scalars(magnitudes, self.variables);
        let centre = sum_vectors(weighted_centres, self.variables).div(&total_magnitude.scale(3.0));
        let area = sum_vectors(normals, self.variables).scale(0.5);
        self.face_cache.insert(face, (centre.clone(), area.clone()));
        (centre, area)
    }

    fn cell_centre(&mut self, cell: usize) -> DualVec {
        if let Some(value) = self.cell_cache.get(&cell) {
            return value.clone();
        }
        let faces = self.cell_faces[cell].clone();
        let signs = self.cell_signs[cell].clone();
        let geometries = faces
            .iter()
            .map(|face| self.face_geometry(*face))
            .collect::<Vec<_>>();
        let estimate = sum_vectors(
            geometries.iter().map(|(centre, _)| centre.clone()),
            self.variables,
        )
        .scale(1.0 / geometries.len() as f64);
        let mut volumes = Vec::with_capacity(geometries.len());
        let mut centres = Vec::with_capacity(geometries.len());
        for (sign, (face_centre, face_area)) in signs.into_iter().zip(geometries) {
            let volume = face_area.dot(&face_centre.sub(&estimate)).scale(sign);
            centres.push(
                face_centre
                    .scale(0.75)
                    .add(&estimate.scale(0.25))
                    .mul(&volume),
            );
            volumes.push(volume);
        }
        let volume_sum = sum_scalars(volumes, self.variables);
        let centre = sum_vectors(centres, self.variables).div(&volume_sum);
        self.cell_cache.insert(cell, centre.clone());
        centre
    }

    fn gradient(&self, value: Dual) -> MetricGradient {
        let nodes = self
            .node_ids
            .iter()
            .enumerate()
            .map(|(index, node)| {
                (
                    *node,
                    [
                        value.derivative[3 * index],
                        value.derivative[3 * index + 1],
                        value.derivative[3 * index + 2],
                    ],
                )
            })
            .collect();
        MetricGradient {
            value: value.value,
            nodes,
        }
    }
}

fn cell_incidence(mesh: &PolyMesh) -> (Vec<Vec<usize>>, Vec<Vec<f64>>) {
    let mut cell_faces = vec![Vec::new(); mesh.cell_count()];
    let mut cell_signs = vec![Vec::new(); mesh.cell_count()];
    for face in 0..mesh.face_count() {
        cell_faces[mesh.owner(face)].push(face);
        cell_signs[mesh.owner(face)].push(1.0);
    }
    for face in 0..mesh.internal_face_count() {
        cell_faces[mesh.neighbour(face)].push(face);
        cell_signs[mesh.neighbour(face)].push(-1.0);
    }
    (cell_faces, cell_signs)
}

fn determinant3(matrix: &[[Dual; 3]; 3]) -> Dual {
    matrix[0][0]
        .mul(
            &matrix[1][1]
                .mul(&matrix[2][2])
                .sub(&matrix[1][2].mul(&matrix[2][1])),
        )
        .sub(
            &matrix[0][1].mul(
                &matrix[1][0]
                    .mul(&matrix[2][2])
                    .sub(&matrix[1][2].mul(&matrix[2][0])),
            ),
        )
        .add(
            &matrix[0][2].mul(
                &matrix[1][0]
                    .mul(&matrix[2][1])
                    .sub(&matrix[1][1].mul(&matrix[2][0])),
            ),
        )
}

pub fn analytic_cell_determinant_gradient(
    mesh: &PolyMesh,
    cell: usize,
) -> Result<MetricGradient, QualityError> {
    let mesh_d = opengrid_io::with_topology!(&mesh.connectivity, |topology| {
        let primal_geometry = geometry(&mesh.points, topology, |_| {})?;
        mesh_directions(mesh, &primal_geometry.face_areas)?
    });
    let dimensions = mesh_d.iter().filter(|value| **value).count();
    let missing_direction = (dimensions == 2)
        .then(|| mesh_d.iter().position(|value| !*value))
        .flatten();
    let (cell_faces, cell_signs) = cell_incidence(mesh);
    let node_ids = cell_faces[cell]
        .iter()
        .flat_map(|face| mesh.face(*face).iter())
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect::<Vec<_>>();
    let mut context = Context::new(mesh, node_ids, cell_faces, cell_signs);
    if dimensions == 1 {
        return Ok(context.gradient(Dual::constant(1.0, context.variables)));
    }
    let coupled = |face: usize| {
        face < mesh.internal_face_count()
            || mesh.patches.iter().any(|patch| {
                patch.patch_type.starts_with("cyclic")
                    && face >= patch.start_face
                    && face < patch.start_face + patch.n_faces
            })
    };
    let areas = context.cell_faces[cell]
        .clone()
        .into_iter()
        .filter(|face| coupled(*face))
        .map(|face| context.face_geometry(face).1)
        .collect::<Vec<_>>();
    if areas.is_empty() {
        return Ok(context.gradient(Dual::constant(0.0, context.variables)));
    }
    let average = sum_scalars(areas.iter().map(DualVec::norm), context.variables)
        .scale(1.0 / areas.len() as f64);
    if average.value < ROOT_V_SMALL {
        return Ok(context.gradient(Dual::constant(0.0, context.variables)));
    }
    let mut tensor: [[Dual; 3]; 3] =
        std::array::from_fn(|_| std::array::from_fn(|_| Dual::constant(0.0, context.variables)));
    for area in &areas {
        let normalized = area.div(&average);
        for (row, values) in tensor.iter_mut().enumerate() {
            for (column, value) in values.iter_mut().enumerate() {
                *value = value.add(&normalized.values[row].mul(&normalized.values[column]));
            }
        }
    }
    if let Some(direction) = missing_direction {
        tensor[direction][direction] = Dual::constant(1.0, context.variables);
    }
    let determinant = determinant3(&tensor).abs().scale(1.0 / 8.0);
    Ok(context.gradient(determinant))
}

pub fn analytic_face_gradients(
    mesh: &PolyMesh,
    face: usize,
) -> Result<FaceMetricGradients, QualityError> {
    if face >= mesh.internal_face_count() {
        return Err(QualityError::Mesh(opengrid_io::PolyMeshError::Invariant(
            format!("face gradient requires an internal face, got {face}"),
        )));
    }
    let (cell_faces, cell_signs) = cell_incidence(mesh);
    let owner = mesh.owner(face);
    let neighbour = mesh.neighbour(face);
    let node_ids = [owner, neighbour]
        .into_iter()
        .flat_map(|cell| cell_faces[cell].iter().copied())
        .flat_map(|face| mesh.face(face).iter())
        .chain(mesh.face(face).iter())
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect::<Vec<_>>();
    let mut context = Context::new(mesh, node_ids, cell_faces, cell_signs);
    let (face_centre, face_area) = context.face_geometry(face);
    let owner_centre = context.cell_centre(owner);
    let neighbour_centre = context.cell_centre(neighbour);

    let owner_distance = face_area.dot(&face_centre.sub(&owner_centre)).abs();
    let neighbour_distance = face_area.dot(&neighbour_centre.sub(&face_centre)).abs();
    let minimum = if owner_distance.value <= neighbour_distance.value {
        owner_distance.clone()
    } else {
        neighbour_distance.clone()
    };
    let weight = minimum.div(
        &owner_distance
            .add(&neighbour_distance)
            .add(&Dual::constant(V_SMALL, context.variables)),
    );

    let owner_offset = face_centre.sub(&owner_centre);
    let direction = neighbour_centre.sub(&owner_centre);
    let fraction = face_area.dot(&owner_offset).div(
        &face_area
            .dot(&direction)
            .add(&Dual::constant(ROOT_V_SMALL, context.variables)),
    );
    let skew_vector = owner_offset.sub(&direction.mul(&fraction));
    let skew_magnitude = skew_vector.norm();
    let skew_hat =
        skew_vector.div(&skew_magnitude.add(&Dual::constant(ROOT_V_SMALL, context.variables)));
    let mut distances = vec![direction.norm().scale(0.2)];
    for node in mesh.face(face).iter() {
        distances.push(skew_hat.dot(&context.point(node).sub(&face_centre)).abs());
    }
    let face_distance = distances
        .into_iter()
        .max_by(|first, second| first.value.total_cmp(&second.value))
        .expect("face has distances");
    let skewness =
        skew_magnitude.div(&face_distance.add(&Dual::constant(ROOT_V_SMALL, context.variables)));
    let cosine = direction.dot(&face_area).div(
        &direction
            .norm()
            .mul(&face_area.norm())
            .add(&Dual::constant(ROOT_V_SMALL, context.variables)),
    );
    let non_orthogonality = cosine.acos().scale(180.0 / std::f64::consts::PI);

    Ok(FaceMetricGradients {
        interpolation_weight: context.gradient(weight),
        skewness: context.gradient(skewness),
        non_orthogonality: context.gradient(non_orthogonality),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use opengrid_io::read_poly_mesh;
    use std::path::{Path, PathBuf};

    fn fixture() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/fixtures/order-097/constant/polyMesh")
    }

    fn fixture_2d() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/fixtures/order-004-2d-determinant/constant/polyMesh")
    }

    fn direction(gradient: &MetricGradient) -> BTreeMap<usize, [f64; 3]> {
        let mut result = BTreeMap::new();
        let mut norm2 = 0.0;
        for (index, node) in gradient.nodes.keys().copied().enumerate() {
            let value = [
                ((3 * index + 1) as f64).sin(),
                ((3 * index + 2) as f64).cos(),
                ((3 * index + 3) as f64).sin(),
            ];
            norm2 += value
                .iter()
                .map(|component| component * component)
                .sum::<f64>();
            result.insert(node, value);
        }
        let norm = norm2.sqrt();
        for value in result.values_mut() {
            for component in value {
                *component /= norm;
            }
        }
        result
    }

    fn analytic_directional(
        gradient: &MetricGradient,
        direction: &BTreeMap<usize, [f64; 3]>,
    ) -> f64 {
        gradient
            .nodes
            .iter()
            .map(|(node, gradient)| {
                gradient
                    .iter()
                    .zip(direction[node])
                    .map(|(gradient, direction)| gradient * direction)
                    .sum::<f64>()
            })
            .sum()
    }

    fn perturb(mesh: &PolyMesh, direction: &BTreeMap<usize, [f64; 3]>, scale: f64) -> PolyMesh {
        let mut result = mesh.clone();
        for (node, vector) in direction {
            result.points[*node].x += scale * vector[0];
            result.points[*node].y += scale * vector[1];
            result.points[*node].z += scale * vector[2];
        }
        result
    }

    fn relative_error(analytic: f64, numeric: f64) -> f64 {
        (analytic - numeric).abs() / analytic.abs().max(1e-30)
    }

    fn check_cell(mesh: &PolyMesh, cell: usize, step: f64) -> f64 {
        let analytic = analytic_cell_determinant_gradient(mesh, cell).unwrap();
        let direction = direction(&analytic);
        let analytic_value = analytic_directional(&analytic, &direction);
        [0.5, 1.0, 2.0]
            .into_iter()
            .map(|factor| {
                let step = factor * step;
                let first = perturb(mesh, &direction, step);
                let second = perturb(mesh, &direction, -step);
                let numeric = (analytic_cell_determinant_gradient(&first, cell)
                    .unwrap()
                    .value
                    - analytic_cell_determinant_gradient(&second, cell)
                        .unwrap()
                        .value)
                    / (2.0 * step);
                relative_error(analytic_value, numeric)
            })
            .reduce(f64::max)
            .unwrap()
    }

    fn check_face(
        mesh: &PolyMesh,
        face: usize,
        step: f64,
        select: impl Fn(&FaceMetricGradients) -> &MetricGradient,
    ) -> f64 {
        let gradients = analytic_face_gradients(mesh, face).unwrap();
        let analytic = select(&gradients);
        let direction = direction(analytic);
        let analytic_value = analytic_directional(analytic, &direction);
        [0.5, 1.0, 2.0]
            .into_iter()
            .map(|factor| {
                let step = factor * step;
                let first = perturb(mesh, &direction, step);
                let second = perturb(mesh, &direction, -step);
                let numeric = (select(&analytic_face_gradients(&first, face).unwrap()).value
                    - select(&analytic_face_gradients(&second, face).unwrap()).value)
                    / (2.0 * step);
                relative_error(analytic_value, numeric)
            })
            .reduce(f64::max)
            .unwrap()
    }

    #[test]
    fn analytic_native_gradients_match_order_107_central_differences() {
        let mesh = read_poly_mesh(fixture()).unwrap();
        let checks = [
            check_cell(&mesh, 116_216, 6.55062185591468e-09),
            check_cell(&mesh, 36_488, 2.279701920769908e-08),
            check_face(&mesh, 339_164, 5.409094537434473e-09, |row| {
                &row.interpolation_weight
            }),
            check_face(&mesh, 131_382, 2.2795453336402813e-08, |row| {
                &row.interpolation_weight
            }),
            check_face(&mesh, 138_459, 2.0441731012425347e-08, |row| &row.skewness),
            check_face(&mesh, 145_638, 2.0903725834158276e-08, |row| &row.skewness),
            check_face(&mesh, 56_196, 5.1688466048151086e-08, |row| {
                &row.non_orthogonality
            }),
            check_face(&mesh, 300_488, 2.6360466664654083e-08, |row| {
                &row.non_orthogonality
            }),
        ];
        eprintln!("order-107 native gradient relative errors: {checks:?}");
        assert!(
            checks.iter().all(|error| *error <= 1e-5),
            "relative errors: {checks:?}"
        );
    }

    #[test]
    fn analytic_native_2d_determinant_gradient_matches_central_difference() {
        let mesh = read_poly_mesh(fixture_2d()).unwrap();
        let error = check_cell(&mesh, 2_048, 1e-9);
        eprintln!("order-004 native 2-D determinant gradient relative error: {error:e}");
        assert!(error <= 1e-5, "relative error: {error:e}");
    }
}
