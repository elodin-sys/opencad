//! Native mesh I/O, manifests and performance records.

pub mod cgns;
pub mod diff;
#[cfg(test)]
mod diff_reference;
#[cfg(test)]
mod fixtures;
mod foam_text;
pub mod hex;
pub mod machine;
pub mod manifest;
pub mod npy;
pub mod openfoam;
mod output;
pub mod perf;
pub mod poly_mesh;
#[cfg(test)]
mod poly_mesh_reference;
pub mod row;
pub mod section;
mod spatial;
pub mod su2;
pub mod topology;

use std::path::PathBuf;

use thiserror::Error;

pub use cgns::{
    CgnsBase, CgnsBcType, CgnsBoundary, CgnsCells, CgnsInterface, CgnsStructuredBoundary,
    CgnsStructuredZone, CgnsUnstructuredZone, CgnsZone, write_cgns,
};
pub use diff::{MeshDiff, diff_poly_meshes, mesh_counts, poly_mesh_semantic_sha256};
pub use hex::{
    CyclicTransform, HEX_FACES, HexMesh, HexPatch, PatchFaces, PatchKind, poly_patch_faces,
};
pub use manifest::{
    BlockCount, BudgetUse, BulkSet, InputHash, MANIFEST_SCHEMA_VERSION, Manifest, ManifestError,
    ManifestSubject, MeshCounts, MetricExtrema, NativeCheck, NativeMetric, NativeSet, PatchCount,
    QualitySummary, RowRecord, RowRefusalRecord, SectionRecord, SectorCounts, StackRecord,
    Versions, cell_zone_counts, manifest_schema, not_evaluated, patch_counts, write_bulk_sets,
};
pub use openfoam::{OpenfoamRegionStream, check_cyclic_order, write_openfoam};
pub use output::{ExportUnit, WriteRecord, file_sha256};
pub use perf::{
    BuildInfo, InputCounts, MachineInfo, PerfCollector, PerfRecord, STAGE_PEAK_RATE, StageGuard,
    StageLog, StagePerf, memory_bytes, peak_rss_mib, stage_rates,
};
pub use poly_mesh::{
    BoundaryPatch, FaceZone, FaceZones, PolyMesh, PolyMeshError, aggregate_poly_mesh_sha256,
    parse_scalar_field, read_face_zones, read_poly_mesh,
};
pub use row::{
    ROW_MESH_FILE, is_row_mesh_path, read_row_mesh, row_su2_config, write_row_mesh, write_row_su2,
};
pub use section::{section_su2_config, write_section_su2};
pub use su2::{
    Su2DryRunConfig, Su2Element, Su2Marker, Su2Periodic, Su2Zone, Su2ZoneStream, read_su2,
    su2_periodic_pairs, write_hex_su2, write_su2,
};
pub use topology::{Connectivity, FaceLabels, FaceList, Label, Shared, Topology};

#[derive(Debug, Error)]
pub enum MeshIoError {
    #[error(transparent)]
    Mesh(#[from] PolyMeshError),
    #[error("invalid mesh: {0}")]
    Invalid(String),
    #[error("cannot write {path}: {source}")]
    Write {
        path: PathBuf,
        source: std::io::Error,
    },
    #[error("cannot read {path}: {source}")]
    Read {
        path: PathBuf,
        source: std::io::Error,
    },
    #[error("invalid SU2 mesh: {0}")]
    Su2(String),
    #[error("CGNS/HDF5: {0}")]
    Cgns(String),
}

#[cfg(feature = "bench-heap")]
pub use perf::{HeapProbe, install_heap_probe};
pub use perf::{STAGE_HEAP_PEAK_RATE, STAGE_PEAK_RATES, stage_peak_rate};
