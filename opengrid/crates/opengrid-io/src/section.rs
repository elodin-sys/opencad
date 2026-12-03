//! Section meshes through the generic writers: OpenFOAM as a one-cell `HexMesh` extrusion with
//! `empty` front and back, SU2 as a 2-D zone.

use std::path::Path;

use opengrid_geom::Point3;
use opengrid_grid::SectionMesh;

use crate::hex::{CyclicTransform, HexMesh, HexPatch, PatchKind};
use crate::output::{WriteRecord, file_name};
use crate::su2::{Su2DryRunConfig, Su2Periodic, Su2Zone, write_su2};
use crate::{ExportUnit, MeshIoError};

/// Relative `matchTolerance` of the translated periodic pair.
const PERIODIC_MATCH_TOLERANCE: f64 = 1e-12;

impl HexMesh {
    /// The section extruded one cell thick (front at `z = -t/2`, back at `+t/2`): VTK hexahedra
    /// from the counterclockwise quads, the five section patches (empty when the section has no
    /// such boundary) with `periodic1` carried onto `periodic2` by the pitch, `empty` front and
    /// back, and one cell zone per region.
    pub fn from_section(section: &SectionMesh) -> Result<Self, MeshIoError> {
        let thickness = section.extrusion_thickness_m;
        if !thickness.is_finite() || thickness <= 0.0 {
            return Err(MeshIoError::Invalid(
                "extrusion thickness must be finite and positive".to_string(),
            ));
        }
        let n = section.points.len();
        let half = 0.5 * thickness;
        let points = section
            .points
            .iter()
            .map(|p| Point3::new(p[0], p[1], -half))
            .chain(section.points.iter().map(|p| Point3::new(p[0], p[1], half)))
            .collect::<Vec<_>>();
        let cells = section
            .quads
            .iter()
            .map(|&[a, b, c, d]| [a, b, c, d, a + n, b + n, c + n, d + n])
            .collect();
        let side = |name: &str| -> Result<Vec<[usize; 4]>, MeshIoError> {
            Ok(section
                .boundaries
                .get(name)
                .into_iter()
                .flatten()
                .map(|&[p, q]| [p, q, q + n, p + n])
                .collect())
        };
        let separation = Point3::new(0.0, section.pitch_m, 0.0);
        let cyclic = |neighbour: &str, separation_m: Point3| PatchKind::Cyclic {
            neighbour: neighbour.to_string(),
            transform: CyclicTransform::Translational { separation_m },
            match_tolerance: Some(PERIODIC_MATCH_TOLERANCE),
        };
        let patches = vec![
            HexPatch {
                name: "inlet".to_string(),
                kind: PatchKind::Patch,
                faces: side("inlet")?,
            },
            HexPatch {
                name: "outlet".to_string(),
                kind: PatchKind::Patch,
                faces: side("outlet")?,
            },
            HexPatch {
                name: "blade".to_string(),
                kind: PatchKind::Wall,
                faces: side("blade")?,
            },
            HexPatch {
                name: "periodic1".to_string(),
                kind: cyclic("periodic2", separation),
                faces: side("periodic1")?,
            },
            HexPatch {
                name: "periodic2".to_string(),
                kind: cyclic("periodic1", -separation),
                faces: side("periodic2")?,
            },
            HexPatch {
                name: "front".to_string(),
                kind: PatchKind::Empty,
                faces: section
                    .quads
                    .iter()
                    .map(|&[a, b, c, d]| [a, d, c, b])
                    .collect(),
            },
            HexPatch {
                name: "back".to_string(),
                kind: PatchKind::Empty,
                faces: section
                    .quads
                    .iter()
                    .map(|&[a, b, c, d]| [a + n, b + n, c + n, d + n])
                    .collect(),
            },
        ];
        let mut cell_zones = std::collections::BTreeMap::<String, Vec<usize>>::new();
        for (cell, block) in section.quad_blocks.iter().enumerate() {
            cell_zones
                .entry(section.blocks[*block].name.clone())
                .or_default()
                .push(cell);
        }
        Ok(Self {
            points: points.into(),
            cells,
            patches,
            cell_zones: cell_zones.into(),
            face_zones: Default::default(),
        })
    }
}

/// The dry-run configuration of a translational section: Euler blade,
/// far-field inlet and outlet, `periodic1` carried onto `periodic2` by the
/// pitch.
pub fn section_su2_config(section: &SectionMesh, mesh_filename: &str) -> Su2DryRunConfig {
    Su2DryRunConfig {
        mesh_filename: mesh_filename.to_string(),
        euler_walls: vec!["blade".to_string()],
        far_field: vec!["inlet".to_string(), "outlet".to_string()],
        periodic: vec![Su2Periodic {
            marker: "periodic1".to_string(),
            donor: "periodic2".to_string(),
            centre_m: Point3::ZERO,
            angles_deg: Point3::ZERO,
            translation_m: Point3::new(0.0, section.pitch_m, 0.0),
        }],
        zone_configs: Vec::new(),
        interfaces: Vec::new(),
    }
}

/// The section's SU2 mesh (metres) and its dry-run configuration.
pub fn write_section_su2(
    section: &SectionMesh,
    mesh_path: impl AsRef<Path>,
    config_path: impl AsRef<Path>,
) -> Result<WriteRecord, MeshIoError> {
    let mesh_path = mesh_path.as_ref();
    write_su2(
        &[Su2Zone::from_section(section)?],
        &section_su2_config(section, &file_name(mesh_path)?),
        mesh_path,
        config_path,
        ExportUnit::Metre,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fixtures::synthetic_section;
    use crate::su2::read_su2;
    use crate::{read_poly_mesh, write_openfoam};
    use tempfile::tempdir;

    #[test]
    fn openfoam_and_su2_writers_round_trip_counts_and_markers() {
        let (_, section) = synthetic_section();
        let (poly, zones) = HexMesh::from_section(&section)
            .unwrap()
            .poly_mesh()
            .unwrap();
        assert_eq!(poly.cell_count(), section.quads.len());
        assert_eq!(poly.cell_zones.len(), 5);
        let directory = tempdir().unwrap();
        let root = directory.path().join("polyMesh");
        write_openfoam(&poly, &zones, &root).unwrap();
        let read_back = read_poly_mesh(&root).unwrap();
        assert_eq!(read_back.cell_count(), section.quads.len());
        assert_eq!(read_back.patch("front").unwrap().patch_type, "empty");
        assert_eq!(read_back.patch("periodic1").unwrap().patch_type, "cyclic");
        crate::check_cyclic_order(&read_back).unwrap();

        let su2 = directory.path().join("mesh.su2");
        let config = directory.path().join("config.cfg");
        let record = write_section_su2(&section, &su2, &config).unwrap();
        assert_eq!(record.length_unit, ExportUnit::Metre);
        let zones = read_su2(&su2, ExportUnit::Metre).unwrap();
        assert_eq!(zones, vec![Su2Zone::from_section(&section).unwrap()]);
        let markers = &zones[0].markers;
        assert_eq!(markers[3].elements.len(), markers[4].elements.len());
        let config = std::fs::read_to_string(config).unwrap();
        assert!(config.contains(
            "MARKER_PERIODIC= ( periodic1, periodic2, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 8.00000000000000017e-2, 0.0 )"
        ));
    }

    #[test]
    fn stored_section_mesh_re_reads_exactly_and_verifies_its_hash() {
        let (_, section) = synthetic_section();
        for json in [
            serde_json::to_string(&section).unwrap(),
            serde_json::to_string_pretty(&section).unwrap(),
        ] {
            let stored: SectionMesh = serde_json::from_str(&json).unwrap();
            assert_eq!(stored.chord_m.to_bits(), section.chord_m.to_bits());
            assert!(
                stored
                    .points
                    .iter()
                    .zip(&section.points)
                    .all(|(a, b)| a[0].to_bits() == b[0].to_bits()
                        && a[1].to_bits() == b[1].to_bits())
            );
            assert_eq!(stored.computed_semantic_sha256(), section.semantic_sha256);
        }
    }

    #[test]
    fn section_boundary_edges_keep_the_domain_on_their_left() {
        let (_, section) = synthetic_section();
        let mut owner = std::collections::HashMap::new();
        for quad in &section.quads {
            for corner in 0..4 {
                owner.insert([quad[corner], quad[(corner + 1) % 4]], *quad);
            }
        }
        for (name, edges) in &section.boundaries {
            for edge in edges {
                assert!(
                    owner.contains_key(edge),
                    "{name} edge {edge:?} is not a CCW cell edge"
                );
            }
        }
    }
}
