//! Stacked blade rows through the generic writers: the `HexMesh` of a [`RowMesh`] (its patches,
//! the rotational cyclic pair about +z and one cell zone for the row), the SU2 dry-run
//! configuration with rotational `MARKER_PERIODIC`, and the stored record (`row-mesh.json` with
//! `points.npy` and `cells.npy`).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use opengrid_geom::Point3;
use opengrid_grid::stack::RowMesh;
use opengrid_grid::stack::mesh::PatchKind as StackPatchKind;
use opengrid_grid::stack::record::BulkArray;

use crate::hex::{CyclicTransform, HexMesh, HexPatch, PatchKind};
use crate::npy::{read_npy_f64, read_npy_i64, write_npy_f64, write_npy_i64};
use crate::output::{WriteRecord, file_name, record_files, write_file};
use crate::su2::{Su2DryRunConfig, su2_periodic_pairs, write_hex_su2};
use crate::{ExportUnit, MeshIoError};

/// The stored record's file name.
pub const ROW_MESH_FILE: &str = "row-mesh.json";

impl HexMesh {
    /// The row's hexahedra and patches, the cyclic pair a rotation by ±2π/N about +z through the
    /// origin with the row's match tolerance, and one cell zone holding every cell.
    pub fn from_row(row: &RowMesh) -> Self {
        Self::from_row_arrays(row, row.points.clone(), row.cells.clone())
    }

    /// [`HexMesh::from_row`] with the bulk arrays handed over (moved out of the row, so a large
    /// row is not held twice; [`HexMesh::return_row_arrays`] gives them back).
    pub fn from_row_arrays(row: &RowMesh, points: Vec<Point3>, cells: Vec<[usize; 8]>) -> Self {
        let patches = row
            .patches
            .iter()
            .map(|patch| HexPatch {
                name: patch.name.clone(),
                kind: match &patch.kind {
                    StackPatchKind::Patch => PatchKind::Patch,
                    StackPatchKind::Wall => PatchKind::Wall,
                    StackPatchKind::Cyclic {
                        neighbour,
                        angle_rad,
                        match_tolerance,
                    } => PatchKind::Cyclic {
                        neighbour: neighbour.clone(),
                        transform: CyclicTransform::Rotational {
                            axis: Point3::new(0.0, 0.0, 1.0),
                            centre_m: Point3::ZERO,
                            angle_rad: *angle_rad,
                        },
                        match_tolerance: Some(*match_tolerance),
                    },
                },
                faces: patch.faces.clone(),
            })
            .collect();
        let zone = (0..cells.len()).collect();
        Self {
            points: points.into(),
            cells,
            patches,
            cell_zones: BTreeMap::from([(row.cell_zone.clone(), zone)]).into(),
            face_zones: BTreeMap::new(),
        }
    }

    /// Move the bulk arrays back into `row` (the points are copied only if a poly view of this
    /// mesh is still alive).
    pub fn return_row_arrays(&mut self, row: &mut RowMesh) {
        row.points = std::mem::take(&mut self.points).into_inner();
        row.cells = std::mem::take(&mut self.cells);
    }
}

/// The dry-run configuration of a row: every wall patch Euler (blade, the blade-end footprint, the
/// endwall pieces), every `patch` patch far-field (inlet, outlet, a hub-leak strip; a run assigns
/// the leak its own condition), and the rotational cyclic pair as `MARKER_PERIODIC`.
pub fn row_su2_config(hex: &HexMesh, mesh_filename: &str) -> Result<Su2DryRunConfig, MeshIoError> {
    let named = |kind: PatchKind| {
        hex.patches
            .iter()
            .filter(|patch| patch.kind == kind)
            .map(|patch| patch.name.clone())
            .collect()
    };
    Ok(Su2DryRunConfig {
        mesh_filename: mesh_filename.to_string(),
        euler_walls: named(PatchKind::Wall),
        far_field: named(PatchKind::Patch),
        periodic: su2_periodic_pairs(hex)?,
        zone_configs: Vec::new(),
        interfaces: Vec::new(),
    })
}

/// The row's 3-D SU2 mesh (metres) and its dry-run configuration; `patches` are its faces oriented
/// out of their owners ([`crate::poly_patch_faces`] of its poly view).
pub fn write_row_su2(
    hex: &HexMesh,
    patches: &[Vec<(usize, [usize; 4])>],
    mesh_path: impl AsRef<Path>,
    config_path: impl AsRef<Path>,
) -> Result<WriteRecord, MeshIoError> {
    let mesh_path = mesh_path.as_ref();
    write_hex_su2(
        hex,
        patches,
        &row_su2_config(hex, &file_name(mesh_path)?)?,
        mesh_path,
        config_path,
        ExportUnit::Metre,
    )
}

/// Store `row` in `directory`: the record (compact JSON) and its two bulk arrays.
pub fn write_row_mesh(directory: &Path, row: &RowMesh) -> Result<WriteRecord, MeshIoError> {
    let points_path = directory.join(&row.points_array.file);
    let cells_path = directory.join(&row.cells_array.file);
    let points_sha256 = write_npy_f64(
        &points_path,
        &row.points_array.shape,
        row.points.iter().flat_map(|p| [p.x, p.y, p.z]),
    )?;
    let cells_sha256 = write_npy_i64(
        &cells_path,
        &row.cells_array.shape,
        row.cells.iter().flatten().map(|label| *label as i64),
    )?;
    if points_sha256 != row.points_array.sha256 || cells_sha256 != row.cells_array.sha256 {
        return Err(MeshIoError::Invalid(
            "the row mesh's bulk arrays changed after sealing".to_string(),
        ));
    }
    let record_path = directory.join(ROW_MESH_FILE);
    let text = serde_json::to_vec(row).map_err(|error| MeshIoError::Invalid(error.to_string()))?;
    write_file(&record_path, text)?;
    let paths = BTreeMap::from([
        (ROW_MESH_FILE.to_string(), record_path),
        (row.points_array.file.clone(), points_path),
        (row.cells_array.file.clone(), cells_path),
    ]);
    record_files("opengrid-row-mesh-1", ExportUnit::Metre, &paths)
}

fn check_array(
    path: &Path,
    array: &BulkArray,
    shape: &[usize],
    sha256: &str,
) -> Result<(), MeshIoError> {
    if array.shape != shape || array.sha256 != sha256 {
        return Err(MeshIoError::Invalid(format!(
            "{} does not match its record (shape {:?}, SHA-256 {})",
            path.display(),
            array.shape,
            array.sha256
        )));
    }
    Ok(())
}

/// The record at `path` (the record file or its directory) with its bulk arrays, their hashes and
/// the semantic hash verified.
pub fn read_row_mesh(path: &Path) -> Result<RowMesh, MeshIoError> {
    let record_path: PathBuf = if path.is_dir() {
        path.join(ROW_MESH_FILE)
    } else {
        path.to_path_buf()
    };
    let directory = record_path.parent().unwrap_or_else(|| Path::new("."));
    let text = std::fs::read(&record_path).map_err(|source| MeshIoError::Read {
        path: record_path.clone(),
        source,
    })?;
    let mut row: RowMesh =
        serde_json::from_slice(&text).map_err(|error| MeshIoError::Invalid(error.to_string()))?;
    let points_path = directory.join(&row.points_array.file);
    let (shape, values, sha256) = read_npy_f64(&points_path)?;
    check_array(&points_path, &row.points_array, &shape, &sha256)?;
    let (chunks, _) = values.as_chunks::<3>();
    row.points = chunks
        .iter()
        .map(|p| Point3::new(p[0], p[1], p[2]))
        .collect();
    let cells_path = directory.join(&row.cells_array.file);
    let (shape, labels, sha256) = read_npy_i64(&cells_path)?;
    check_array(&cells_path, &row.cells_array, &shape, &sha256)?;
    let (chunks, _) = labels.as_chunks::<8>();
    row.cells = chunks
        .iter()
        .map(|cell| {
            let mut out = [0_usize; 8];
            for (slot, label) in out.iter_mut().zip(cell) {
                *slot = usize::try_from(*label).map_err(|_| {
                    MeshIoError::Invalid(format!("{} has a negative label", cells_path.display()))
                })?;
            }
            Ok(out)
        })
        .collect::<Result<_, MeshIoError>>()?;
    if !row.verify_semantic_hash() {
        return Err(MeshIoError::Invalid(format!(
            "{} semantic hash mismatch",
            record_path.display()
        )));
    }
    Ok(row)
}

/// Whether `path` is a stored row mesh (its record file or a directory holding one).
pub fn is_row_mesh_path(path: &Path) -> bool {
    path.join(ROW_MESH_FILE).is_file()
        || (path.is_file()
            && path.file_name().and_then(|name| name.to_str()) == Some(ROW_MESH_FILE))
}
