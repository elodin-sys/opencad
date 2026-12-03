//! AMI coverage of a polyMesh's `cyclicAMI` interface pairs (ARCHITECTURE.md §7.5): every face's
//! weight sum, its overlap area with the other side over its own area, by exact convex clipping
//! on the pair's common axial plane (the machine's station planes). checkMesh's verdict does not
//! see broken coverage (order 065's unaligned control: `Mesh OK` with sums down to 0), so the audit
//! gates it.

use std::collections::BTreeSet;

use opengrid_geom::Point3;
use opengrid_grid::machine::{WeightSummary, overlap_area, weight_sums};
use opengrid_io::PolyMesh;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::QualityError;

/// A pair's faces lie on one axial plane within this fraction of the pair's radial extent.
const PLANE_TOLERANCE: f64 = 1e-9;

/// The coverage of one `cyclicAMI` pair.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct AmiPairCoverage {
    pub patch: String,
    pub neighbour: String,
    /// The common axial plane and its nodes' largest distance from it.
    pub plane_z_m: f64,
    pub max_abs_dz_m: f64,
    pub patch_weights: WeightSummary,
    pub neighbour_weights: WeightSummary,
    /// The overlap area summed from either side, relative (the instrument conserves area).
    pub overlap_relative_difference: f64,
}

impl AmiPairCoverage {
    pub fn covered(&self) -> bool {
        self.patch_weights.covered() && self.neighbour_weights.covered()
    }

    /// Faces outside the band on both sides.
    pub fn outside_band(&self) -> usize {
        self.patch_weights.outside_band + self.neighbour_weights.outside_band
    }

    /// The weight sum farthest from 1 on either side.
    pub fn worst(&self) -> f64 {
        [
            self.patch_weights.min,
            self.patch_weights.max,
            self.neighbour_weights.min,
            self.neighbour_weights.max,
        ]
        .into_iter()
        .max_by(|a, b| (a - 1.0).abs().total_cmp(&(b - 1.0).abs()))
        .unwrap_or(f64::NAN)
    }
}

fn quads(
    mesh: &PolyMesh,
    start: usize,
    count: usize,
    patch: &str,
) -> Result<Vec<[usize; 4]>, QualityError> {
    (start..start + count)
        .map(|face| {
            let labels = mesh.face(face);
            if labels.len() != 4 {
                return Err(QualityError::AmiPairGeometry {
                    patch: patch.to_string(),
                    reason: format!("face {face} has {} vertices, not four", labels.len()),
                });
            }
            Ok([labels.get(0), labels.get(1), labels.get(2), labels.get(3)])
        })
        .collect()
}

/// Every `cyclicAMI` pair of `mesh` with its weight sums; a pair whose faces are not quads on one
/// axial plane is refused (its coverage is not evaluated there).
pub fn ami_coverage(mesh: &PolyMesh) -> Result<Vec<AmiPairCoverage>, QualityError> {
    let mut seen = BTreeSet::new();
    let mut pairs = Vec::new();
    let points: &[Point3] = &mesh.points;
    for patch in mesh.patches.iter().filter(|p| p.patch_type == "cyclicAMI") {
        let neighbour_name = patch.neighbour_patch.as_deref().ok_or_else(|| {
            QualityError::MissingNeighbourPatch {
                patch: patch.name.clone(),
            }
        })?;
        let key = if patch.name.as_str() < neighbour_name {
            (patch.name.clone(), neighbour_name.to_string())
        } else {
            (neighbour_name.to_string(), patch.name.clone())
        };
        if !seen.insert(key) {
            continue;
        }
        let neighbour = mesh.patch(neighbour_name).ok_or_else(|| {
            QualityError::MissingNeighbourPatchDefinition {
                patch: patch.name.clone(),
                neighbour: neighbour_name.to_string(),
            }
        })?;
        let a = quads(mesh, patch.start_face, patch.n_faces, &patch.name)?;
        let b = quads(
            mesh,
            neighbour.start_face,
            neighbour.n_faces,
            &neighbour.name,
        )?;
        let nodes: Vec<usize> = a.iter().chain(&b).flatten().copied().collect();
        if nodes.is_empty() {
            continue;
        }
        let z_mean = nodes.iter().map(|v| points[*v].z).sum::<f64>() / nodes.len() as f64;
        let max_abs_dz_m = nodes
            .iter()
            .map(|v| (points[*v].z - z_mean).abs())
            .fold(0.0, f64::max);
        let extent = nodes
            .iter()
            .map(|v| points[*v].x.hypot(points[*v].y))
            .fold(0.0, f64::max);
        if max_abs_dz_m > PLANE_TOLERANCE * extent {
            return Err(QualityError::AmiPairGeometry {
                patch: patch.name.clone(),
                reason: format!(
                    "its faces leave the axial plane z = {z_mean} m by {max_abs_dz_m} m; coverage \
                     is evaluated on axial station planes"
                ),
            });
        }
        let wa = weight_sums(points, &a, points, &b);
        let wb = weight_sums(points, &b, points, &a);
        let (oa, ob) = (overlap_area(points, &a, &wa), overlap_area(points, &b, &wb));
        pairs.push(AmiPairCoverage {
            patch: patch.name.clone(),
            neighbour: neighbour.name.clone(),
            plane_z_m: z_mean,
            max_abs_dz_m,
            patch_weights: WeightSummary::of(&wa),
            neighbour_weights: WeightSummary::of(&wb),
            overlap_relative_difference: (oa - ob) / ob,
        });
    }
    Ok(pairs)
}
