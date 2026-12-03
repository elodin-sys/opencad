use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::Instant;

use ndarray::{Array2, ArrayView2};
use numpy::{IntoPyArray, PyArray1, PyArray2, PyArrayMethods, PyReadonlyArray1, PyReadonlyArray2};
use opengrid_geom::{
    BladeRowSpec, PlanarLoop, Point2, Point3, SectionPlane, SectionSource, SourceFile,
    SyntheticCascade, blade_row_spec_schema, planar_loop_schema, synthetic_cascade_schema,
    units_per_metre,
};
use opengrid_grid::conventional::{
    OhError, OhPlan, ResolvedSection, assemble::section_mesh, initial_grid, plan_counts, plan_ring,
    plan_wall, resolve, solve_grid,
};
use opengrid_grid::stack::gap::GapRecord;
use opengrid_grid::stack::{self, RowMesh, StackError, StackParams};
use opengrid_grid::{SectionMesh, geometric as geometric_core, tfi2 as tfi2_core};
use opengrid_io::{
    BuildInfo, CgnsBase, ExportUnit, HexMesh, HexPatch, InputCounts, InputHash, Manifest,
    PatchKind, PerfCollector, PerfRecord, PolyMesh, RowRecord, RowRefusalRecord, SectionRecord,
    SectorCounts, StackRecord, StageLog, Su2DryRunConfig, Su2Zone, WriteRecord,
    poly_mesh_semantic_sha256, read_face_zones, read_poly_mesh as read_poly_mesh_core,
    su2_periodic_pairs, write_bulk_sets, write_cgns, write_openfoam, write_row_mesh, write_row_su2,
    write_su2,
};
use opengrid_quality::{
    DEFAULT_TARGETS, QualityProfile, RowQualityReport, SectionQualityReport, audit_poly_mesh,
    audit_row_mesh, audit_section, hex_volumes, label_sha256, quality_summary, retry_parity_ends,
    row_label_sets, su2_distorted_hexahedra, su2_hexa_jacobians, su2_quad_convexity,
};
use opengrid_topo::{
    FirstLayerRule, HubLeak, MESH_SPEC_SCHEMA_VERSION, MeshBudget, MeshSpec, PeriodicSpec,
    SectionSpec, SpacingSpec, StationSpec, TemplateKind, WallDeviation,
};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

pyo3::create_exception!(
    _opengrid,
    InfeasibleSpecError,
    PyValueError,
    "The quality profile refuses the planned wall spacing before generation (D32)."
);

fn value_error(error: impl std::fmt::Display) -> PyErr {
    PyValueError::new_err(error.to_string())
}

fn oh_error(error: OhError) -> PyErr {
    match error {
        OhError::D32Infeasible { .. } => InfeasibleSpecError::new_err(error.to_string()),
        other => value_error(other),
    }
}

fn parse_profile(profile: Option<&str>) -> PyResult<Option<QualityProfile>> {
    profile
        .map(str::parse::<QualityProfile>)
        .transpose()
        .map_err(value_error)
}

#[pyclass(frozen, module = "opengrid._opengrid")]
struct PolyMeshInfo {
    #[pyo3(get)]
    points: usize,
    #[pyo3(get)]
    faces: usize,
    #[pyo3(get)]
    internal_faces: usize,
    #[pyo3(get)]
    cells: usize,
    #[pyo3(get)]
    poly_mesh_sha256: String,
    #[pyo3(get)]
    semantic_sha256: String,
}

#[pyclass(name = "SectionMesh", frozen, module = "opengrid._opengrid")]
struct PySectionMesh {
    section: SectionMesh,
    source: SectionSource,
    quality: SectionQualityReport,
    perf: PerfRecord,
}

#[pymethods]
impl PySectionMesh {
    #[getter]
    fn points(this: Bound<'_, Self>) -> Bound<'_, PyArray2<f64>> {
        let (pointer, rows) = {
            let owner = this.borrow();
            (
                owner.section.points.as_ptr().cast::<f64>(),
                owner.section.points.len(),
            )
        };
        // SAFETY: SectionMesh is frozen, so its point Vec cannot be reallocated.
        // The NumPy base object is this owner and therefore outlives the view.
        let view = unsafe { ArrayView2::from_shape_ptr((rows, 2), pointer) };
        // SAFETY: the view and Python base object refer to the same frozen owner.
        let array = unsafe { PyArray2::borrow_from_array(&view, this.into_any()) };
        array.readwrite().make_nonwriteable();
        array
    }

    #[getter]
    fn connectivity(this: Bound<'_, Self>) -> Bound<'_, PyArray2<usize>> {
        let (pointer, rows) = {
            let owner = this.borrow();
            (
                owner.section.quads.as_ptr().cast::<usize>(),
                owner.section.quads.len(),
            )
        };
        // SAFETY: SectionMesh is frozen, so its quad Vec cannot be reallocated.
        // The NumPy base object is this owner and therefore outlives the view.
        let view = unsafe { ArrayView2::from_shape_ptr((rows, 4), pointer) };
        // SAFETY: the view and Python base object refer to the same frozen owner.
        let array = unsafe { PyArray2::borrow_from_array(&view, this.into_any()) };
        array.readwrite().make_nonwriteable();
        array
    }

    #[getter]
    fn semantic_sha256(&self) -> &str {
        &self.section.semantic_sha256
    }

    #[getter]
    fn point_count(&self) -> usize {
        self.section.points.len()
    }

    #[getter]
    fn cell_count(&self) -> usize {
        self.section.quads.len()
    }

    #[getter]
    fn block_count(&self) -> usize {
        self.section.blocks.len()
    }

    #[getter]
    fn points_address(&self) -> usize {
        self.section.points.as_ptr().cast::<f64>() as usize
    }

    #[getter]
    fn connectivity_address(&self) -> usize {
        self.section.quads.as_ptr().cast::<usize>() as usize
    }

    #[getter]
    fn perf_total_s(&self) -> f64 {
        self.perf.total_wall_s
    }

    fn metadata_json(&self) -> PyResult<String> {
        serde_json::to_string(&serde_json::json!({
            "schema_version": self.section.schema_version,
            "semantic_sha256": self.section.semantic_sha256,
            "case_semantic_sha256": self.section.case_semantic_sha256,
            "points": self.section.points.len(),
            "cells": self.section.quads.len(),
            "blocks": self.section.blocks.len(),
            "counts": self.section.counts,
            "law": self.section.law,
            "d32": self.section.d32,
            "quality": self.quality,
            "smoothing": self.section.smoothing,
            "perf": self.perf,
        }))
        .map_err(value_error)
    }

    /// Explicit full serialization; the public hot path returns this owner.
    fn to_json(&self) -> PyResult<String> {
        serde_json::to_string(&serde_json::json!({
            "case": self.source,
            "mesh": self.section,
            "quality": self.quality,
            "perf": self.perf,
        }))
        .map_err(value_error)
    }

    fn __repr__(&self) -> String {
        format!(
            "SectionMesh(points={}, cells={}, blocks={}, semantic_sha256='{}')",
            self.section.points.len(),
            self.section.quads.len(),
            self.section.blocks.len(),
            self.section.semantic_sha256,
        )
    }
}

#[pyfunction]
fn geometric<'py>(py: Python<'py>, n: usize, ratio: f64) -> PyResult<Bound<'py, PyArray1<f64>>> {
    Ok(geometric_core(n, ratio)
        .map_err(value_error)?
        .into_pyarray(py))
}

#[pyfunction]
fn array_address(array: PyReadonlyArray1<'_, f64>) -> usize {
    array.as_array().as_ptr() as usize
}

#[pyfunction]
fn tfi2<'py>(
    py: Python<'py>,
    ni: usize,
    nj: usize,
    west: Vec<(f64, f64, f64)>,
    east: Vec<(f64, f64, f64)>,
    south: Vec<(f64, f64, f64)>,
    north: Vec<(f64, f64, f64)>,
) -> PyResult<Bound<'py, PyArray2<f64>>> {
    let convert = |values: Vec<(f64, f64, f64)>| {
        values
            .into_iter()
            .map(|(x, y, z)| Point3::new(x, y, z))
            .collect::<Vec<_>>()
    };
    let points = tfi2_core(
        ni,
        nj,
        &convert(west),
        &convert(east),
        &convert(south),
        &convert(north),
    )
    .map_err(value_error)?;
    let mut array = Array2::zeros((points.len(), 3));
    for (row, point) in points.into_iter().enumerate() {
        array[[row, 0]] = point.x;
        array[[row, 1]] = point.y;
        array[[row, 2]] = point.z;
    }
    Ok(array.into_pyarray(py))
}

#[pyfunction]
fn read_poly_mesh(path: PathBuf) -> PyResult<PolyMeshInfo> {
    let mesh = read_poly_mesh_core(&path).map_err(value_error)?;
    let zones = read_face_zones(&path, &mesh).map_err(value_error)?;
    Ok(PolyMeshInfo {
        points: mesh.points.len(),
        faces: mesh.face_count(),
        internal_faces: mesh.internal_face_count(),
        cells: mesh.cell_count(),
        semantic_sha256: poly_mesh_semantic_sha256(&mesh, &zones),
        poly_mesh_sha256: mesh.poly_mesh_sha256,
    })
}

fn labels<const N: usize>(
    rows: PyReadonlyArray2<'_, i64>,
    what: &str,
) -> PyResult<Vec<[usize; N]>> {
    let rows = rows.as_array();
    if rows.ncols() != N {
        return Err(PyValueError::new_err(format!(
            "{what} must have shape (n, {N})"
        )));
    }
    rows.rows()
        .into_iter()
        .map(|row| {
            let mut result = [0_usize; N];
            for (slot, value) in row.iter().enumerate() {
                result[slot] = usize::try_from(*value).map_err(|_| {
                    PyValueError::new_err(format!("{what} labels must be non-negative"))
                })?;
            }
            Ok(result)
        })
        .collect()
}

/// A hexahedral mesh for the generic writers: VTK hexahedra, typed patches
/// in their fixed order, cell zones and oriented face zones.
#[pyclass(name = "HexMesh", frozen, module = "opengrid._opengrid")]
struct PyHexMesh {
    mesh: HexMesh,
}

fn record_json(record: &WriteRecord, perf: PerfRecord) -> PyResult<String> {
    serde_json::to_string(&serde_json::json!({ "write": record, "perf": perf }))
        .map_err(value_error)
}

/// Run one writer as its `write_*` stage with the bytes it wrote.
fn timed_write(
    stage: &str,
    write: impl FnOnce() -> Result<WriteRecord, opengrid_io::MeshIoError>,
) -> PyResult<String> {
    let collector = py_collector();
    let record = {
        let mut guard = collector.stage(stage, BTreeMap::new());
        let record = write().map_err(value_error)?;
        guard.add_work("bytes", record.bytes);
        record
    };
    record_json(&record, collector.finish(None))
}

#[pymethods]
impl PyHexMesh {
    /// `patches` is a list of `(name, kind_json, faces)` with `kind_json` the
    /// serde form of `PatchKind` and `faces` an `(n, 4)` integer array.
    #[new]
    #[pyo3(signature = (points, cells, patches, cell_zones=None, face_zones=None))]
    fn new(
        points: PyReadonlyArray2<'_, f64>,
        cells: PyReadonlyArray2<'_, i64>,
        patches: Vec<(String, String, PyReadonlyArray2<'_, i64>)>,
        cell_zones: Option<BTreeMap<String, Vec<usize>>>,
        face_zones: Option<BTreeMap<String, PyReadonlyArray2<'_, i64>>>,
    ) -> PyResult<Self> {
        let points = points.as_array();
        if points.ncols() != 3 {
            return Err(PyValueError::new_err("points must have shape (n, 3)"));
        }
        let mesh = HexMesh {
            points: points
                .rows()
                .into_iter()
                .map(|row| Point3::new(row[0], row[1], row[2]))
                .collect::<Vec<_>>()
                .into(),
            cells: labels::<8>(cells, "cells")?,
            patches: patches
                .into_iter()
                .map(|(name, kind, faces)| {
                    Ok(HexPatch {
                        kind: serde_json::from_str::<PatchKind>(&kind).map_err(value_error)?,
                        faces: labels::<4>(faces, &name)?,
                        name,
                    })
                })
                .collect::<PyResult<Vec<_>>>()?,
            cell_zones: cell_zones.unwrap_or_default().into(),
            face_zones: face_zones
                .unwrap_or_default()
                .into_iter()
                .map(|(name, faces)| Ok((name.clone(), labels::<4>(faces, &name)?)))
                .collect::<PyResult<BTreeMap<_, _>>>()?,
        };
        mesh.poly_mesh().map_err(value_error)?;
        Ok(Self { mesh })
    }

    #[getter]
    fn cell_count(&self) -> usize {
        self.mesh.cells.len()
    }

    #[getter]
    fn point_count(&self) -> usize {
        self.mesh.points.len()
    }

    /// The canonical polyMesh inventory hash (label independent).
    #[getter]
    fn semantic_sha256(&self) -> PyResult<String> {
        let (mesh, zones) = self.mesh.poly_mesh().map_err(value_error)?;
        Ok(poly_mesh_semantic_sha256(&mesh, &zones))
    }

    /// The oriented boundary faces per patch as written (`(n, 4)` lists).
    fn boundary_faces(&self) -> PyResult<BTreeMap<String, Vec<[usize; 4]>>> {
        let faces = self.mesh.faces().map_err(value_error)?;
        Ok(self
            .mesh
            .patches
            .iter()
            .zip(faces)
            .map(|(patch, members)| {
                (
                    patch.name.clone(),
                    members.into_iter().map(|(_, vertices)| vertices).collect(),
                )
            })
            .collect())
    }

    /// Re-audit this generic hexahedral mesh. The polyMesh report supplies OpenGrid's complete
    /// topology and solver-profile gates; the independent VTK-hexahedron rows retain the same
    /// volume, corner/centre Jacobian and SU2 distortion checks reported for a native row.
    #[pyo3(signature = (profile=None))]
    fn quality_json(&self, profile: Option<&str>) -> PyResult<String> {
        let profile = parse_profile(profile)?.unwrap_or(QualityProfile::Su2);
        let (poly, _) = self.mesh.poly_mesh().map_err(value_error)?;
        let mut report = serde_json::to_value(
            audit_poly_mesh(&poly, profile, &DEFAULT_TARGETS).map_err(value_error)?,
        )
        .map_err(value_error)?;
        let volumes = hex_volumes(&self.mesh.points, &self.mesh.cells).map_err(value_error)?;
        let jacobians =
            su2_hexa_jacobians(&self.mesh.points, &self.mesh.cells).map_err(value_error)?;
        let distorted =
            su2_distorted_hexahedra(&self.mesh.points, &self.mesh.cells).map_err(value_error)?;
        let nonpositive_volume = volumes
            .iter()
            .enumerate()
            .filter_map(|(cell, volume)| (*volume <= 0.0).then_some(cell))
            .collect::<Vec<_>>();
        report["hexahedra"] = serde_json::json!({
            "cells": self.mesh.cells.len(),
            "minimum_volume_m3": volumes.iter().copied().reduce(f64::min),
            "nonpositive_volume": nonpositive_volume.len(),
            "nonpositive_volume_sha256": label_sha256(&nonpositive_volume),
            "minimum_jacobian": jacobians.minimum.iter().copied().reduce(f64::min),
            "nonpositive_jacobian": jacobians.nonpositive.len(),
            "nonpositive_jacobian_sha256": label_sha256(&jacobians.nonpositive),
            "su2_distorted": distorted.len(),
            "su2_distorted_sha256": label_sha256(&distorted),
        });
        serde_json::to_string(&report).map_err(value_error)
    }

    fn write_openfoam(&self, output: PathBuf) -> PyResult<String> {
        timed_write("write_openfoam", || {
            let (mesh, zones) = self.mesh.poly_mesh()?;
            write_openfoam(&mesh, &zones, &output)
        })
    }

    /// One SU2 zone and its `ITER= 0` configuration; `MARKER_PERIODIC` comes
    /// from the cyclic pairs.
    #[pyo3(signature = (mesh_path, config_path, euler_walls, far_field))]
    fn write_su2(
        slf: PyRef<'_, Self>,
        mesh_path: PathBuf,
        config_path: PathBuf,
        euler_walls: Vec<String>,
        far_field: Vec<String>,
    ) -> PyResult<String> {
        write_su2_zones(
            vec![slf],
            mesh_path,
            config_path,
            euler_walls,
            far_field,
            Vec::new(),
        )
    }

    fn write_cgns(&self, path: PathBuf) -> PyResult<String> {
        timed_write("write_cgns", || {
            write_cgns(&[CgnsBase::from_hex("Base", &self.mesh)?], &path)
        })
    }

    fn to_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.mesh).map_err(value_error)
    }
}

/// Write `zones` as one SU2 file (`NZONE`/`IZONE` when there are several)
/// with its dry-run configuration; a multizone run gets `zone_<k>.cfg` files
/// and its `interfaces` as zone-interface marker pairs.
#[pyfunction]
#[pyo3(signature = (zones, mesh_path, config_path, euler_walls, far_field, interfaces))]
fn write_su2_zones(
    zones: Vec<PyRef<'_, PyHexMesh>>,
    mesh_path: PathBuf,
    config_path: PathBuf,
    euler_walls: Vec<String>,
    far_field: Vec<String>,
    interfaces: Vec<(String, String)>,
) -> PyResult<String> {
    let mesh_filename = mesh_path
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| PyValueError::new_err("SU2 mesh path has no UTF-8 file name"))?
        .to_string();
    let collector = py_collector();
    let sides = {
        let mut guard = collector.stage("interface", BTreeMap::new());
        let sides = interfaces
            .iter()
            .map(|(first, second)| {
                Ok(serde_json::json!({
                    "pair": [first, second],
                    "upstream": interface_side(&zones, first)?,
                    "downstream": interface_side(&zones, second)?,
                }))
            })
            .collect::<PyResult<Vec<_>>>()?;
        let faces: usize = sides
            .iter()
            .flat_map(|pair| ["upstream", "downstream"].map(|end| &pair[end]["side"]["faces"]))
            .filter_map(serde_json::Value::as_u64)
            .map(|faces| faces as usize)
            .sum();
        guard.add_work("faces", faces as u64);
        sides
    };
    let write = {
        let mut guard = collector.stage("write_su2", BTreeMap::new());
        let mut periodic = Vec::new();
        let mut su2 = Vec::with_capacity(zones.len());
        for zone in &zones {
            periodic.extend(su2_periodic_pairs(&zone.mesh).map_err(value_error)?);
            su2.push(Su2Zone::from_hex(&zone.mesh).map_err(value_error)?);
        }
        let config = Su2DryRunConfig {
            mesh_filename,
            euler_walls,
            far_field,
            periodic,
            zone_configs: if zones.len() > 1 {
                (1..=zones.len())
                    .map(|zone| format!("zone_{zone}.cfg"))
                    .collect()
            } else {
                Vec::new()
            },
            interfaces: interfaces
                .into_iter()
                .map(|(first, second)| [first, second])
                .collect(),
        };
        let record = write_su2(&su2, &config, &mesh_path, &config_path, ExportUnit::Metre)
            .map_err(value_error)?;
        guard.add_work("bytes", record.bytes);
        record
    };
    serde_json::to_string(&serde_json::json!({
        "write": write,
        "perf": collector.finish(None),
        "interfaces": sides,
    }))
    .map_err(value_error)
}

/// One side of a zone interface: the station metrics of the patch `name` (exactly one zone holds
/// it) on the plane `z` at its nodes' mean (the axis is `z`).
fn interface_side(zones: &[PyRef<'_, PyHexMesh>], name: &str) -> PyResult<serde_json::Value> {
    let mut found = zones.iter().filter_map(|zone| {
        zone.mesh
            .patches
            .iter()
            .find(|patch| patch.name == name)
            .map(|patch| (&zone.mesh.points[..], &patch.faces[..]))
    });
    let (Some((points, faces)), None) = (found.next(), found.next()) else {
        return Err(PyValueError::new_err(format!(
            "interface patch {name:?} must be in exactly one zone"
        )));
    };
    let mut nodes: Vec<usize> = faces.iter().flatten().copied().collect();
    nodes.sort_unstable();
    nodes.dedup();
    let z = nodes.iter().map(|v| points[*v].z).sum::<f64>() / nodes.len().max(1) as f64;
    let side = opengrid_grid::machine::side_metrics(points, faces, z);
    Ok(serde_json::json!({ "patch": name, "z_m": z, "side": side }))
}

#[pyfunction]
fn seal_blade_row_spec(spec_json: &str) -> PyResult<String> {
    let spec = BladeRowSpec::from_json(spec_json)
        .map_err(value_error)?
        .seal()
        .map_err(value_error)?;
    serde_json::to_string(&spec).map_err(value_error)
}

#[pyfunction]
fn validate_blade_row_spec(spec_json: &str) -> PyResult<()> {
    let spec = BladeRowSpec::from_json(spec_json).map_err(value_error)?;
    spec.validate().map_err(value_error)?;
    spec.verify_semantic_hash().map_err(value_error)
}

#[pyfunction]
fn blade_row_semantic_sha256(spec_json: &str) -> PyResult<String> {
    BladeRowSpec::from_json(spec_json)
        .and_then(|spec| spec.computed_semantic_sha256())
        .map_err(value_error)
}

#[pyfunction]
fn canonical_blade_row_spec_without_telemetry(spec_json: &str) -> PyResult<Vec<u8>> {
    BladeRowSpec::from_json(spec_json)
        .and_then(|spec| spec.canonical_bytes_without_telemetry())
        .map_err(value_error)
}

#[pyfunction]
fn blade_row_spec_schema_json() -> PyResult<String> {
    serde_json::to_string(&blade_row_spec_schema().map_err(value_error)?).map_err(value_error)
}

fn parse_synthetic_cascade(case_json: &str) -> PyResult<SyntheticCascade> {
    serde_json::from_str(case_json).map_err(value_error)
}

#[pyfunction]
fn seal_synthetic_cascade(case_json: &str) -> PyResult<String> {
    let case = parse_synthetic_cascade(case_json)?
        .seal()
        .map_err(value_error)?;
    serde_json::to_string(&case).map_err(value_error)
}

#[pyfunction]
fn validate_synthetic_cascade(case_json: &str) -> PyResult<()> {
    let case = parse_synthetic_cascade(case_json)?;
    case.validate().map_err(value_error)?;
    case.verify_semantic_hash().map_err(value_error)
}

#[pyfunction]
fn synthetic_cascade_semantic_sha256(case_json: &str) -> PyResult<String> {
    let case = parse_synthetic_cascade(case_json)?;
    case.validate().map_err(value_error)?;
    case.computed_semantic_sha256().map_err(value_error)
}

#[pyfunction]
fn synthetic_cascade_schema_json() -> PyResult<String> {
    serde_json::to_string(&synthetic_cascade_schema().map_err(value_error)?).map_err(value_error)
}

#[pyfunction]
fn sample_synthetic_cascade(case_json: &str, point_count: usize) -> PyResult<String> {
    let case = parse_synthetic_cascade(case_json)?;
    case.validate().map_err(value_error)?;
    case.verify_semantic_hash().map_err(value_error)?;
    serde_json::to_string(&serde_json::json!({
        "name": case.name,
        "formula": case.source.formula,
        "formula_version": case.source.version,
        "semantic_sha256": case.semantic_sha256,
        "geometry": case.geometry_report(4097).map_err(value_error)?,
        "sample": case.sample(point_count).map_err(value_error)?
    }))
    .map_err(value_error)
}

#[pyfunction]
fn evaluate_blade_surface<'py>(
    py: Python<'py>,
    spec_json: &str,
    span_fraction: f64,
    u: PyReadonlyArray1<'py, f64>,
) -> PyResult<Bound<'py, PyArray2<f64>>> {
    let spec = BladeRowSpec::from_json(spec_json).map_err(value_error)?;
    spec.validate().map_err(value_error)?;
    let points = spec
        .blade
        .evaluate(
            &spec.axis,
            span_fraction,
            u.as_slice().map_err(value_error)?,
        )
        .map_err(value_error)?;
    let mut output = Array2::zeros((points.len(), 3));
    for (row, point) in points.into_iter().enumerate() {
        output[[row, 0]] = point.x;
        output[[row, 1]] = point.y;
        output[[row, 2]] = point.z;
    }
    Ok(output.into_pyarray(py))
}

#[pyfunction]
fn benchmark_blade_surface(
    spec_json: &str,
    span_fractions: PyReadonlyArray1<'_, f64>,
    u: PyReadonlyArray1<'_, f64>,
    repeats: usize,
) -> PyResult<(f64, usize)> {
    let spec = BladeRowSpec::from_json(spec_json).map_err(value_error)?;
    spec.validate().map_err(value_error)?;
    let spans = span_fractions.as_slice().map_err(value_error)?;
    let u = u.as_slice().map_err(value_error)?;
    let repeats = repeats.max(1);
    let evaluated_points = repeats
        .checked_mul(spans.len())
        .and_then(|count| count.checked_mul(u.len()))
        .ok_or_else(|| PyValueError::new_err("benchmark point count overflow"))?;
    let started = Instant::now();
    for _ in 0..repeats {
        for span in spans {
            std::hint::black_box(
                spec.blade
                    .evaluate(&spec.axis, *span, u)
                    .map_err(value_error)?,
            );
        }
    }
    let us_per_point = started.elapsed().as_secs_f64() * 1.0e6 / evaluated_points as f64;
    Ok((us_per_point, evaluated_points))
}

fn parse_section_inputs(
    case_json: &str,
    spec_json: &str,
    profile: Option<&str>,
) -> PyResult<(SectionSource, MeshSpec)> {
    let source = SectionSource::from_json(case_json).map_err(value_error)?;
    let mut spec: MeshSpec = serde_json::from_str(spec_json).map_err(value_error)?;
    if let Some(profile) = parse_profile(profile)? {
        spec.profile = profile;
    }
    spec.validate().map_err(value_error)?;
    Ok((source, spec))
}

fn py_collector() -> PerfCollector {
    let started = Instant::now();
    let build = BuildInfo::current(1, vec![]);
    PerfCollector::new_started(started, build, InputCounts::default())
}

/// Stages `normalize`, `wall`, `ring` and `plan`, with the D32 refusal, the throat check and the
/// cell budget before any passage coordinate.
fn plan_section(
    collector: &PerfCollector,
    source: &SectionSource,
    spec: &MeshSpec,
) -> PyResult<(ResolvedSection, OhPlan)> {
    let resolved = {
        let _stage = collector.stage("normalize", BTreeMap::new());
        resolve(source, spec).map_err(oh_error)?
    };
    let (section, law, params) = (&resolved.section, &resolved.law, &resolved.params);
    let wall = {
        let mut stage = collector.stage("wall", BTreeMap::new());
        let wall = plan_wall(section, law, params).map_err(oh_error)?;
        stage.add_work("wall_nodes", wall.wall_nodes.points.len() as u64);
        wall
    };
    let ring = {
        let mut stage = collector.stage("ring", BTreeMap::new());
        let ring = plan_ring(section, &wall, params).map_err(oh_error)?;
        stage.add_work("cells", (ring.ring.nodes * ring.ring.layers) as u64);
        ring
    };
    let counts = {
        let mut stage = collector.stage("plan", BTreeMap::new());
        let counts = plan_counts(section, &wall, &ring).map_err(oh_error)?;
        if counts.prediction.cells > spec.budget.max_cells {
            return Err(oh_error(OhError::CellBudget {
                predicted: counts.prediction.cells,
                budget: spec.budget.max_cells,
            }));
        }
        stage.add_work("cells", counts.prediction.cells as u64);
        counts
    };
    if let Some(control) = params.wall_deviation {
        control
            .check_time(collector.elapsed_s())
            .map_err(oh_error)?;
    }
    Ok((resolved, OhPlan { wall, ring, counts }))
}

fn poly_view(section: &SectionMesh) -> PyResult<PolyMesh> {
    Ok(HexMesh::from_section(section)
        .and_then(|hex| hex.poly_mesh())
        .map_err(value_error)?
        .0)
}

#[pyfunction]
#[pyo3(signature = (case_json, spec_json, profile=None))]
fn predict_section(case_json: &str, spec_json: &str, profile: Option<&str>) -> PyResult<String> {
    let collector = py_collector();
    let (source, spec) = {
        let _stage = collector.stage("py_boundary", BTreeMap::new());
        parse_section_inputs(case_json, spec_json, profile)?
    };
    let (_, plan) = plan_section(&collector, &source, &spec)?;
    let mut prediction = serde_json::json!({
        "prediction": plan.counts.prediction,
        "layout": plan.counts.passage.layout,
        "profile": spec.profile,
        "first_layer_m": plan.wall.law.first_layer_m,
        "planned_max_wall_spacing_m": plan.wall.planned_max_wall_spacing_m,
        "ring_layers": plan.ring.ring_plan.layers,
        "ring_thickness_m": plan.ring.ring_plan.thickness_m,
        "d32": plan.wall.d32,
        "perf": collector.finish(Some(spec.budget.wall_s)),
    });
    if let Some(report) = plan.wall.wall_deviation {
        prediction["wall_deviation"] = serde_json::to_value(report).map_err(value_error)?;
    }
    serde_json::to_string(&prediction).map_err(value_error)
}

/// What the cascade API keeps from the stages that `mesh_section` discards: the blade wall nodes
/// of each side, the poly view and the SU2 element positivity and convexity counts.
struct CascadeExtras {
    sides: [Vec<usize>; 2],
    distance_m: [Vec<f64>; 2],
    poly: PolyMesh,
    nonpositive: usize,
    nonconvex: usize,
    min_area_m2: f64,
}

/// One section through every generation and audit stage under `collector`; with `keep`, the
/// cascade extras too (without, every stage does exactly the work `mesh_section` times).
fn run_stages(
    collector: &mut PerfCollector,
    source: &SectionSource,
    spec: &MeshSpec,
    keep: bool,
) -> PyResult<(SectionMesh, SectionQualityReport, Option<CascadeExtras>)> {
    let (resolved, plan) = plan_section(collector, source, spec)?;
    let prediction = plan.counts.prediction;
    collector.set_input(InputCounts {
        blocks: 5,
        points: prediction.points as u64,
        cells: prediction.cells as u64,
        span_planes: 1,
        refinement_millionths: (spec.refinement_factor * 1e6).round() as u64,
        passages: 1,
        ..InputCounts::default()
    });
    let initial = {
        let _stage = collector.stage(
            "passage",
            BTreeMap::from([("cells".to_string(), prediction.passage_cells as u64)]),
        );
        initial_grid(&resolved.section, &plan.wall, &plan.ring, &plan.counts)
    };
    let (section, sides) = {
        let mut stage = collector.stage("smooth_2d", BTreeMap::new());
        let grid =
            solve_grid(&resolved.section, &resolved.params, plan, initial).map_err(oh_error)?;
        let lay = grid.passage_initial.plan.layout;
        stage.add_work(
            "node_sweeps",
            ((lay.i_max + 1) * lay.j_max * grid.solve.iterations.max(1)) as u64,
        );
        stage.set_iterations(grid.solve.iterations as u64);
        stage.set_residual_history_hash(grid.solve.history_sha256.clone());
        let sides = if keep {
            let wall = &grid.wall_nodes;
            let sides = wall.sides().map_err(oh_error)?;
            // The same wall that placed these nodes supplies their physical coordinates. The
            // validated landmarks in sides() give exact, refinement-independent endpoint values.
            let distance_m = std::array::from_fn(|i| {
                let ids = &sides[i];
                let te = if i == 0 {
                    wall.trailing_edge_m[0]
                } else {
                    wall.length_m - wall.trailing_edge_m[1]
                };
                let direction = if i == 0 { 1.0 } else { -1.0 };
                ids.iter()
                    .enumerate()
                    .map(|(j, &node)| {
                        if j == 0 {
                            0.0
                        } else if j + 1 == ids.len() {
                            te
                        } else {
                            (direction * wall.s_m[node]).rem_euclid(wall.length_m)
                        }
                    })
                    .collect()
            });
            Some((sides, distance_m))
        } else {
            None
        };
        (section_mesh(&grid, &resolved, spec), sides)
    };
    let counts = {
        let _stage = collector.stage(
            "audit_independent",
            BTreeMap::from([("cells".to_string(), section.quads.len() as u64)]),
        );
        let convexity = su2_quad_convexity(&section.points, &section.quads).map_err(value_error)?;
        keep.then(|| {
            let areas = section.quads.iter().map(|quad| {
                let p = quad.map(|label| section.points[label]);
                0.5 * (0..4)
                    .map(|k| p[k][0] * p[(k + 1) % 4][1] - p[(k + 1) % 4][0] * p[k][1])
                    .sum::<f64>()
            });
            let (nonpositive, min_area_m2) = areas
                .fold((0, f64::INFINITY), |(count, min), area| {
                    (count + usize::from(area <= 0.0), min.min(area))
                });
            (nonpositive, convexity.nonpositive.len(), min_area_m2)
        })
    };
    let (quality, poly) = {
        let _stage = collector.stage(
            "audit_exact",
            BTreeMap::from([("cells".to_string(), section.quads.len() as u64)]),
        );
        let poly = poly_view(&section)?;
        let quality = audit_section(&section, &poly, spec.profile).map_err(value_error)?;
        (quality, keep.then_some(poly))
    };
    let extras = match (sides, poly, counts) {
        (Some((sides, distance_m)), Some(poly), Some((nonpositive, nonconvex, min_area_m2))) => {
            Some(CascadeExtras {
                sides,
                distance_m,
                poly,
                nonpositive,
                nonconvex,
                min_area_m2,
            })
        }
        _ => None,
    };
    if let Some(control) = resolved.params.wall_deviation {
        control
            .check_time(collector.elapsed_s())
            .map_err(oh_error)?;
    }
    Ok((section, quality, extras))
}

#[pyfunction]
#[pyo3(signature = (case_json, spec_json, profile=None))]
fn mesh_section(
    case_json: &str,
    spec_json: &str,
    profile: Option<&str>,
) -> PyResult<PySectionMesh> {
    let mut collector = py_collector();
    let (source, spec) = {
        let _stage = collector.stage("py_boundary", BTreeMap::new());
        parse_section_inputs(case_json, spec_json, profile)?
    };
    let (section, quality, _) = run_stages(&mut collector, &source, &spec, false)?;
    let perf = collector.finish(Some(spec.budget.wall_s));
    Ok(PySectionMesh {
        section,
        source,
        quality,
        perf,
    })
}

#[pyfunction]
#[pyo3(signature = (mesh, profile=None))]
fn check_section(mesh: PyRef<'_, PySectionMesh>, profile: Option<&str>) -> PyResult<String> {
    let collector = py_collector();
    if !mesh.section.verify_semantic_hash() {
        return Err(PyValueError::new_err("section mesh semantic hash mismatch"));
    }
    let profile = parse_profile(profile)?.unwrap_or(mesh.section.spec.profile);
    let quality = {
        let _stage = collector.stage(
            "audit_exact",
            BTreeMap::from([("cells".to_string(), mesh.section.quads.len() as u64)]),
        );
        let poly = poly_view(&mesh.section)?;
        audit_section(&mesh.section, &poly, profile).map_err(value_error)?
    };
    serde_json::to_string(&serde_json::json!({
        "quality": quality,
        "perf": collector.finish(Some(mesh.section.spec.budget.wall_s)),
    }))
    .map_err(value_error)
}

fn section_openfoam(section: &SectionMesh, output: PathBuf) -> PyResult<String> {
    timed_write("write_openfoam", || {
        let (poly, zones) = HexMesh::from_section(section)?.poly_mesh()?;
        write_openfoam(&poly, &zones, &output)
    })
}

fn section_su2(
    section: &SectionMesh,
    mesh_path: PathBuf,
    config_path: PathBuf,
) -> PyResult<String> {
    timed_write("write_su2", || {
        opengrid_io::write_section_su2(section, &mesh_path, &config_path)
    })
}

fn section_cgns(
    section: &SectionMesh,
    path: PathBuf,
    blocks_path: Option<PathBuf>,
) -> PyResult<String> {
    timed_write("write_cgns", || {
        let mut record = write_cgns(&[CgnsBase::from_section("Base", section)?], &path)?;
        if let Some(blocks_path) = &blocks_path {
            let blocks = write_cgns(
                &[CgnsBase::from_section_blocks("Blocks", section)?],
                blocks_path,
            )?;
            record.files.extend(blocks.files);
            record.file_bytes.extend(blocks.file_bytes);
            record.bytes += blocks.bytes;
        }
        Ok(record)
    })
}

#[pyfunction]
fn write_section_openfoam(mesh: PyRef<'_, PySectionMesh>, output: PathBuf) -> PyResult<String> {
    section_openfoam(&mesh.section, output)
}

#[pyfunction]
fn write_section_su2(
    mesh: PyRef<'_, PySectionMesh>,
    mesh_path: PathBuf,
    config_path: PathBuf,
) -> PyResult<String> {
    section_su2(&mesh.section, mesh_path, config_path)
}

/// The section as an unstructured quad zone (`path`) and, when
/// `blocks_path` is given, as structured regions with 1-to-1 interfaces.
#[pyfunction]
#[pyo3(signature = (mesh, path, blocks_path=None))]
fn write_section_cgns(
    mesh: PyRef<'_, PySectionMesh>,
    path: PathBuf,
    blocks_path: Option<PathBuf>,
) -> PyResult<String> {
    section_cgns(&mesh.section, path, blocks_path)
}

fn parse_planar_loop(case_json: &str) -> PyResult<PlanarLoop> {
    PlanarLoop::from_json(case_json).map_err(value_error)
}

#[pyfunction]
fn seal_planar_loop(case_json: &str) -> PyResult<String> {
    let case = parse_planar_loop(case_json)?.seal().map_err(value_error)?;
    serde_json::to_string(&case).map_err(value_error)
}

#[pyfunction]
fn validate_planar_loop(case_json: &str) -> PyResult<()> {
    let case = parse_planar_loop(case_json)?;
    case.validate().map_err(value_error)?;
    case.verify_semantic_hash().map_err(value_error)
}

#[pyfunction]
fn planar_loop_semantic_sha256(case_json: &str) -> PyResult<String> {
    let case = parse_planar_loop(case_json)?;
    case.validate().map_err(value_error)?;
    case.computed_semantic_sha256().map_err(value_error)
}

#[pyfunction]
fn planar_loop_schema_json() -> PyResult<String> {
    serde_json::to_string(&planar_loop_schema().map_err(value_error)?).map_err(value_error)
}

/// The edge rule's record of a sealed planar loop (`planar-loop-edges/1`).
#[pyfunction]
fn planar_loop_landmarks(case_json: &str) -> PyResult<String> {
    let case = parse_planar_loop(case_json)?;
    case.verify_semantic_hash().map_err(value_error)?;
    serde_json::to_string(&case.landmarks().map_err(value_error)?).map_err(value_error)
}

/// `(origin, normal, axial, pitchwise)`: a point of the cut plane in the loop's unit and the unit
/// directions of the plane normal and of the loop's two coordinates, in the source frame.
type PlaneArgs = ([f64; 3], [f64; 3], [f64; 3], [f64; 3]);

/// The sealed authority of a loop as cut, in `unit`.
#[allow(clippy::too_many_arguments)]
fn cut_loop(
    points: PyReadonlyArray2<'_, f64>,
    unit: &str,
    pitch: f64,
    name: String,
    sources: Vec<(String, String, String)>,
    plane: PlaneArgs,
    authority: String,
    extractor: String,
    flow: (f64, f64),
) -> PyResult<PlanarLoop> {
    let per_m = units_per_metre(unit).map_err(value_error)?;
    let array = points.as_array();
    if array.ncols() != 2 {
        return Err(PyValueError::new_err("the loop must have shape (n, 2)"));
    }
    let points = array
        .rows()
        .into_iter()
        .map(|row| [row[0], row[1]])
        .collect::<Vec<Point2>>();
    let vector =
        |value: [f64; 3], per: f64| Point3::new(value[0] / per, value[1] / per, value[2] / per);
    let mut sources = sources
        .into_iter()
        .map(|(path, sha256, role)| SourceFile { path, sha256, role })
        .collect::<Vec<_>>();
    sources.sort_by(|a, b| a.path.cmp(&b.path));
    PlanarLoop::from_cut(
        name,
        &points,
        unit,
        pitch / per_m,
        [flow.0, flow.1],
        sources,
        SectionPlane {
            origin_m: vector(plane.0, per_m),
            normal: vector(plane.1, 1.0),
            axial: vector(plane.2, 1.0),
            pitchwise: vector(plane.3, 1.0),
        },
        authority,
        extractor,
    )
    .map_err(value_error)
}

/// The sealed planar-loop authority (JSON) of a loop as cut: `points` `(n, 2)` (axial,
/// pitchwise) and `pitch` in `unit` (`"mm"` or `"m"`), a repeated closing vertex dropped.
#[pyfunction]
#[pyo3(signature = (points, unit, pitch, *, name, sources, plane, authority, extractor, flow=(1.0, 0.0)))]
#[allow(clippy::too_many_arguments)]
fn planar_loop_case(
    points: PyReadonlyArray2<'_, f64>,
    unit: &str,
    pitch: f64,
    name: String,
    sources: Vec<(String, String, String)>,
    plane: PlaneArgs,
    authority: String,
    extractor: String,
    flow: (f64, f64),
) -> PyResult<String> {
    let case = cut_loop(
        points, unit, pitch, name, sources, plane, authority, extractor, flow,
    )?;
    serde_json::to_string(&case).map_err(value_error)
}

/// A cascade mesh for the opencad adapter (DS-1): the section mesh with read-only zero-copy views
/// of its points (metres), quads and markers, the blade wall nodes of each side, the SU2 element
/// counts `su2.run` gates on, the sealed manifest and the three writers.
#[pyclass(name = "CascadeMesh", frozen, module = "opengrid._opengrid")]
struct PyCascadeMesh {
    section: SectionMesh,
    case: PlanarLoop,
    quality: SectionQualityReport,
    perf: PerfRecord,
    manifest: Manifest,
    /// Legacy `blade_rows`: `bottom` the upper side, `top` the lower side, LE to TE.
    bottom: Vec<usize>,
    top: Vec<usize>,
    /// LE-to-TE distances in physical metres, in the native [lower, upper] order.
    distance_m: [Vec<f64>; 2],
    nonpositive: usize,
    nonconvex: usize,
    min_area_m2: f64,
}

/// `manifest` as `directory/manifest.json`, with `sets` written beside it and indexed when given.
fn write_manifest(
    manifest: &Manifest,
    directory: &std::path::Path,
    sets: Option<Vec<(String, &[usize])>>,
) -> PyResult<String> {
    std::fs::create_dir_all(directory).map_err(value_error)?;
    let mut manifest = manifest.clone();
    if let Some(sets) = sets {
        manifest.bulk_evidence = Some(write_bulk_sets(directory, sets).map_err(value_error)?);
    }
    manifest
        .write(directory.join("manifest.json"))
        .map_err(value_error)?;
    serde_json::to_string(&manifest).map_err(value_error)
}

/// A read-only `(rows, columns)` view of `data`, owned by `owner`.
///
/// SAFETY: `data` must live in a frozen owner's field, so it cannot be reallocated, and `owner`
/// must be that owner, so the view's base object outlives it.
unsafe fn owned_view<'py, T: numpy::Element>(
    owner: Bound<'py, PyAny>,
    data: *const T,
    rows: usize,
    columns: usize,
) -> Bound<'py, PyArray2<T>> {
    // SAFETY: the caller guarantees `data` holds `rows * columns` values for the owner's lifetime.
    let view = unsafe { ArrayView2::from_shape_ptr((rows, columns), data) };
    // SAFETY: the view and its base object refer to the same frozen owner.
    let array = unsafe { PyArray2::borrow_from_array(&view, owner) };
    array.readwrite().make_nonwriteable();
    array
}

#[pymethods]
impl PyCascadeMesh {
    /// Points `(n, 2)` in metres.
    #[getter]
    fn points(this: Bound<'_, Self>) -> Bound<'_, PyArray2<f64>> {
        let (pointer, rows) = {
            let owner = this.borrow();
            (
                owner.section.points.as_ptr().cast::<f64>(),
                owner.section.points.len(),
            )
        };
        // SAFETY: the frozen owner's point Vec is never reallocated.
        unsafe { owned_view(this.into_any(), pointer, rows, 2) }
    }

    /// Counterclockwise quads `(m, 4)`.
    #[getter]
    fn quads(this: Bound<'_, Self>) -> Bound<'_, PyArray2<usize>> {
        let (pointer, rows) = {
            let owner = this.borrow();
            (
                owner.section.quads.as_ptr().cast::<usize>(),
                owner.section.quads.len(),
            )
        };
        // SAFETY: the frozen owner's quad Vec is never reallocated.
        unsafe { owned_view(this.into_any(), pointer, rows, 4) }
    }

    /// Boundary edges `(k, 2)` by marker: `inlet`, `outlet`, `blade`, `periodic1` (bottom) and
    /// `periodic2` (top), each edge with the domain on its left.
    #[getter]
    fn markers<'py>(this: Bound<'py, Self>) -> PyResult<Bound<'py, PyDict>> {
        let markers = PyDict::new(this.py());
        let views = {
            let owner = this.borrow();
            owner
                .section
                .boundaries
                .iter()
                .map(|(name, edges)| (name.clone(), edges.as_ptr().cast::<usize>(), edges.len()))
                .collect::<Vec<_>>()
        };
        for (name, pointer, rows) in views {
            // SAFETY: the frozen owner's boundary Vecs are never reallocated.
            let view = unsafe { owned_view(this.clone().into_any(), pointer, rows, 2) };
            markers.set_item(name, view)?;
        }
        Ok(markers)
    }

    /// The legacy `blade_rows`: point labels of the blade wall from the LE to the TE, `bottom` on
    /// the upper side (toward +pitch) and `top` on the lower side.
    #[getter]
    fn blade_rows<'py>(this: Bound<'py, Self>) -> PyResult<Bound<'py, PyDict>> {
        let rows = PyDict::new(this.py());
        let views = {
            let owner = this.borrow();
            [
                ("bottom", owner.bottom.as_ptr(), owner.bottom.len()),
                ("top", owner.top.as_ptr(), owner.top.len()),
            ]
        };
        for (name, pointer, length) in views {
            // SAFETY: the frozen owner's side Vecs are never reallocated.
            let view = unsafe { owned_view(this.clone().into_any(), pointer, length, 1) };
            rows.set_item(name, view.reshape([length])?)?;
        }
        Ok(rows)
    }

    /// Arclength on the common canonical section, in metres from the OpenGrid LE landmark.
    /// Keys and ordering match blade_rows, including separate TE ends for a blunt edge.
    #[getter]
    fn blade_distance_m<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let distances = PyDict::new(py);
        distances.set_item("bottom", &self.distance_m[1])?;
        distances.set_item("top", &self.distance_m[0])?;
        Ok(distances)
    }

    /// The SU2 element counts `su2.run` gates on (`nonpositive`, `nonconvex`, `distorted`), the
    /// smallest quad area and OpenGrid's verdict under the profile.
    #[getter]
    fn quality<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let quality = PyDict::new(py);
        quality.set_item("cells", self.section.quads.len())?;
        quality.set_item("points", self.section.points.len())?;
        quality.set_item("min_area_m2", self.min_area_m2)?;
        quality.set_item("nonpositive", self.nonpositive)?;
        quality.set_item("nonconvex", self.nonconvex)?;
        quality.set_item("distorted", 0)?;
        quality.set_item("profile", self.manifest.verdict.profile.as_str())?;
        quality.set_item("verdict", self.manifest.verdict.verdict.clone())?;
        quality.set_item("failed_gates", self.manifest.verdict.failed_gates.clone())?;
        quality.set_item(
            "min_scaled_corner_jacobian",
            self.quality.quad.minimum_scaled_corner_jacobian,
        )?;
        Ok(quality)
    }

    /// Cells, points, wall nodes, ring layers and the passage array's size.
    #[getter]
    fn counts<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let counts = &self.section.counts;
        let out = PyDict::new(py);
        for (key, value) in [
            ("cells", counts.cells),
            ("points", counts.points),
            ("wall_nodes", counts.wall_nodes),
            ("ring_layers", counts.ring_layers),
            ("ring_cells", counts.ring_cells),
            ("passage_cells", counts.passage_cells),
            ("i_max", counts.i_max),
            ("j_max", counts.j_max),
        ] {
            out.set_item(key, value)?;
        }
        Ok(out)
    }

    #[getter]
    fn semantic_sha256(&self) -> &str {
        &self.section.semantic_sha256
    }

    #[getter]
    fn case_semantic_sha256(&self) -> &str {
        &self.case.semantic_sha256
    }

    /// The manifest's semantic hash (for `MeshProvenance`, IF-2).
    #[getter]
    fn manifest_semantic_sha256(&self) -> &str {
        &self.manifest.semantic_sha256
    }

    #[getter]
    fn cell_count(&self) -> usize {
        self.section.quads.len()
    }

    #[getter]
    fn point_count(&self) -> usize {
        self.section.points.len()
    }

    #[getter]
    fn points_address(&self) -> usize {
        self.section.points.as_ptr().cast::<f64>() as usize
    }

    #[getter]
    fn quads_address(&self) -> usize {
        self.section.quads.as_ptr().cast::<usize>() as usize
    }

    #[getter]
    fn perf_total_s(&self) -> f64 {
        self.perf.total_wall_s
    }

    /// The sealed manifest (with `perf`, the spec as applied and the edge rule's record).
    fn manifest_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.manifest).map_err(value_error)
    }

    /// Write the manifest as `manifest.json` in `directory` and, with `bulk_evidence`, every
    /// failed or noted set beside it (`set-<name>.npy`, indexed in the written manifest's
    /// `bulk_evidence`, NFR-5); returns the manifest as written.
    #[pyo3(signature = (directory, bulk_evidence=false))]
    fn write_manifest(&self, directory: PathBuf, bulk_evidence: bool) -> PyResult<String> {
        write_manifest(
            &self.manifest,
            &directory,
            bulk_evidence.then(|| self.quality.label_sets()),
        )
    }

    /// The edge rule's record (`planar-loop-edges/1`).
    fn landmarks_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.section.source.landmarks).map_err(value_error)
    }

    /// The sealed planar-loop authority.
    fn case_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.case).map_err(value_error)
    }

    /// The section mesh record (`SectionMesh` schema).
    fn mesh_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.section).map_err(value_error)
    }

    fn quality_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.quality).map_err(value_error)
    }

    /// SU2 2-D mesh and its `ITER= 0` configuration with `MARKER_PERIODIC`.
    fn write_su2(&self, mesh_path: PathBuf, config_path: PathBuf) -> PyResult<String> {
        section_su2(&self.section, mesh_path, config_path)
    }

    /// One-cell-thick OpenFOAM polyMesh (`empty` front and back, translational `cyclic` periodics).
    fn write_openfoam(&self, output: PathBuf) -> PyResult<String> {
        section_openfoam(&self.section, output)
    }

    #[pyo3(signature = (path, blocks_path=None))]
    fn write_cgns(&self, path: PathBuf, blocks_path: Option<PathBuf>) -> PyResult<String> {
        section_cgns(&self.section, path, blocks_path)
    }

    fn __repr__(&self) -> String {
        format!(
            "CascadeMesh(points={}, cells={}, semantic_sha256='{}')",
            self.section.points.len(),
            self.section.quads.len(),
            self.section.semantic_sha256,
        )
    }
}

/// The `OH` mesh of a cut cascade section for the opencad adapter (DS-1, IF-1, IF-4).
///
/// `points` `(n, 2)` (axial, pitchwise), `inlet`, `outlet` and `pitch` are in `unit` (`"mm"` or
/// `"m"`). `spacing` is the legacy `Spacing` `(wall, hmax, growth, le, inlet)` in millimetres at
/// level 1: `wall` is the first layer, `hmax` the core spacing and the default maximum tangential
/// spacing, `le` the LE/TE spacing and `inlet` the inlet/outlet spacing. `max_tangential_mm`
/// overrides only the maximum tangential spacing, also in level-1 millimetres for either input
/// unit. `level` is the opencad level factor `f`
/// (every spacing times `f`, growth to the power `f`): OpenGrid refinement factor `1 / f`. The
/// legacy `outlet_turn` has no `OH` meaning (fixed stations) and is not taken. Set at most one
/// of `wall_deviation_m` (absolute metres) and `wall_deviation_first_layer` (multiple of the
/// resolved first height) to bound straight blade faces against the canonical planar polyline.
#[pyfunction]
#[pyo3(signature = (
    points, unit, inlet, outlet, pitch, spacing, level=1.0, profile="su2", *, name, sources, plane,
    authority, extractor, flow=(1.0, 0.0), extrusion_thickness_m=0.001, max_cells=100_000, wall_s=5.0,
    max_tangential_mm=None, wall_deviation_m=None, wall_deviation_first_layer=None
))]
#[allow(clippy::too_many_arguments)]
fn mesh_cascade(
    points: PyReadonlyArray2<'_, f64>,
    unit: &str,
    inlet: f64,
    outlet: f64,
    pitch: f64,
    spacing: (f64, f64, f64, f64, f64),
    level: f64,
    profile: &str,
    name: String,
    sources: Vec<(String, String, String)>,
    plane: PlaneArgs,
    authority: String,
    extractor: String,
    flow: (f64, f64),
    extrusion_thickness_m: f64,
    max_cells: usize,
    wall_s: f64,
    max_tangential_mm: Option<f64>,
    wall_deviation_m: Option<f64>,
    wall_deviation_first_layer: Option<f64>,
) -> PyResult<PyCascadeMesh> {
    let mut collector = py_collector();
    let (case, spec) = {
        let _stage = collector.stage("py_boundary", BTreeMap::new());
        if !(level.is_finite() && level > 0.0) {
            return Err(PyValueError::new_err(
                "the level factor must be finite and positive",
            ));
        }
        let per_m = units_per_metre(unit).map_err(value_error)?;
        let (wall, hmax, growth, le, inlet_spacing) = spacing;
        let spec = MeshSpec {
            schema_version: MESH_SPEC_SCHEMA_VERSION,
            topology: TemplateKind::Oh,
            profile: profile.parse().map_err(value_error)?,
            spacing: SpacingSpec {
                first_layer_m: wall / 1e3,
                first_layer_rule: FirstLayerRule::Spacing,
                growth,
                le_te_m: le / 1e3,
                max_tangential_m: max_tangential_mm.unwrap_or(hmax) / 1e3,
                core_m: hmax / 1e3,
                inlet_outlet_m: inlet_spacing / 1e3,
            },
            stations: StationSpec::Explicit {
                inlet_m: inlet / per_m,
                outlet_m: outlet / per_m,
                inlet_theta_rad: None,
                outlet_theta_rad: None,
            },
            refinement_factor: 1.0 / level,
            periodic: PeriodicSpec::Translational {
                pitch_m: pitch / per_m,
            },
            section: SectionSpec {
                wall_deviation: match (wall_deviation_m, wall_deviation_first_layer) {
                    (Some(metres), None) => Some(WallDeviation::Absolute { metres }),
                    (None, Some(fraction)) => Some(WallDeviation::FirstLayer { fraction }),
                    (None, None) => None,
                    (Some(_), Some(_)) => {
                        return Err(PyValueError::new_err(
                            "specify only one wall-deviation allowance",
                        ));
                    }
                },
                span_fraction: None,
                extrusion_thickness_m: Some(extrusion_thickness_m),
            },
            targets: DEFAULT_TARGETS,
            budget: MeshBudget { max_cells, wall_s },
            row: None,
        };
        spec.validate().map_err(value_error)?;
        let case = cut_loop(
            points, unit, pitch, name, sources, plane, authority, extractor, flow,
        )?;
        (case, spec)
    };
    let source = SectionSource::PlanarLoop(Box::new(case.clone()));
    let (section, quality, extras) = run_stages(&mut collector, &source, &spec, true)?;
    let extras = extras.expect("kept");
    let perf = collector.finish(Some(spec.budget.wall_s));
    let wall_label = |k: &usize| {
        let ring = &section.blocks[0];
        ring.point_labels[k * ring.nj]
    };
    let [lower, upper] = &extras.sides;
    let (bottom, top) = (
        upper.iter().map(wall_label).collect(),
        lower.iter().map(wall_label).collect(),
    );
    let inputs = vec![
        InputHash::of_bytes(
            "case",
            &serde_json::to_vec(&case).map_err(value_error)?,
            Some(case.semantic_sha256.clone()),
        ),
        InputHash::of_bytes(
            "mesh_spec",
            &serde_json::to_vec(&spec).map_err(value_error)?,
            Some(section.spec_semantic_sha256.clone()),
        ),
    ];
    let manifest = Manifest::of_section(SectionRecord {
        section: &section,
        poly: &extras.poly,
        spec: &spec,
        inputs,
        verdict: quality_summary(
            spec.profile,
            quality.verdict,
            &quality.hard_gates,
            &quality.exact_openfoam,
        ),
        quality: serde_json::to_value(&quality).map_err(value_error)?,
        writes: BTreeMap::new(),
        poly_mesh_sha256: None,
        perf: perf.clone(),
    })
    .map_err(value_error)?;
    Ok(PyCascadeMesh {
        section,
        case,
        quality,
        perf,
        manifest,
        bottom,
        top,
        distance_m: extras.distance_m,
        nonpositive: extras.nonpositive,
        nonconvex: extras.nonconvex,
        min_area_m2: extras.min_area_m2,
    })
}

/// A stacked blade row (M5, M6): the stored record with read-only zero-copy views of its points
/// (metres), VTK hexahedra, patches and span fractions, its quality report, the sealed manifest and
/// the three writers.
#[pyclass(name = "RowMesh", frozen, module = "opengrid._opengrid")]
struct PyRowMesh {
    row: RowMesh,
    case: BladeRowSpec,
    case_bytes: Vec<u8>,
    quality: RowQualityReport,
    manifest: Manifest,
    perf: PerfRecord,
}

impl PyRowMesh {
    fn hex(&self) -> HexMesh {
        HexMesh::from_row(&self.row)
    }
}

#[pymethods]
impl PyRowMesh {
    /// Points `(n, 3)` in metres, `[level * points_2d + p]` for each level hub to casing (the blade
    /// spans and a gap's surfaces), then a gap's footprint nodes.
    #[getter]
    fn points(this: Bound<'_, Self>) -> Bound<'_, PyArray2<f64>> {
        let (pointer, rows) = {
            let owner = this.borrow();
            (
                owner.row.points.as_ptr().cast::<f64>(),
                owner.row.points.len(),
            )
        };
        // SAFETY: the frozen owner's point Vec is never reallocated.
        unsafe { owned_view(this.into_any(), pointer, rows, 3) }
    }

    /// VTK hexahedra `(m, 8)`, positively oriented, layer-major.
    #[getter]
    fn cells(this: Bound<'_, Self>) -> Bound<'_, PyArray2<usize>> {
        let (pointer, rows) = {
            let owner = this.borrow();
            (
                owner.row.cells.as_ptr().cast::<usize>(),
                owner.row.cells.len(),
            )
        };
        // SAFETY: the frozen owner's cell Vec is never reallocated.
        unsafe { owned_view(this.into_any(), pointer, rows, 8) }
    }

    /// Boundary quads `(k, 4)` by patch, in the fixed order (`inlet`, `outlet`, `blade`, a gap's
    /// `blade_tip` or `blade_root`, the hub pieces `hub_leak`, `hub`, `hub_static`, the casing
    /// pieces `shroud`, `shroud_static`, `periodic1`, `periodic2`).
    #[getter]
    fn patches<'py>(this: Bound<'py, Self>) -> PyResult<Bound<'py, PyDict>> {
        let patches = PyDict::new(this.py());
        let views = {
            let owner = this.borrow();
            owner
                .row
                .patches
                .iter()
                .map(|patch| {
                    (
                        patch.name.clone(),
                        patch.faces.as_ptr().cast::<usize>(),
                        patch.faces.len(),
                    )
                })
                .collect::<Vec<_>>()
        };
        for (name, pointer, rows) in views {
            // SAFETY: the frozen owner's patch face Vecs are never reallocated.
            let view = unsafe { owned_view(this.clone().into_any(), pointer, rows, 4) };
            patches.set_item(name, view)?;
        }
        Ok(patches)
    }

    /// The span fractions `(spans,)` of the stream surfaces.
    #[getter]
    fn span_fractions(this: Bound<'_, Self>) -> PyResult<Bound<'_, PyArray1<f64>>> {
        let (pointer, length) = {
            let owner = this.borrow();
            (
                owner.row.span_fractions.as_ptr(),
                owner.row.span_fractions.len(),
            )
        };
        // SAFETY: the frozen owner's span-fraction Vec is never reallocated.
        let view = unsafe { owned_view(this.into_any(), pointer, length, 1) };
        view.reshape([length])
    }

    /// Cells, points, spans, cells and points per span, the layout's counts and, with a clearance
    /// gap, its layers and footprint.
    #[getter]
    fn counts<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let c = &self.row.counts;
        let out = PyDict::new(py);
        for (key, value) in [
            ("cells", c.cells),
            ("points", c.points),
            ("spans", c.spans),
            ("cells_2d", c.cells_2d),
            ("points_2d", c.points_2d),
            ("wall_nodes", self.row.wall_nodes),
            ("ring_layers", self.row.ring_layers),
            ("n_s", c.layout.n_s),
            ("n_e", c.layout.n_e),
            ("n_lo", c.layout.n_lo),
            ("n_in", c.layout.n_in),
            ("n_out", c.layout.n_out),
        ] {
            out.set_item(key, value)?;
        }
        if let Some(gap) = &c.gap {
            for (key, value) in [
                ("gap_layers", gap.layers),
                ("footprint_quads", gap.footprint_quads),
                ("footprint_nodes", gap.footprint_nodes),
                ("blade_cells", gap.blade_cells),
                ("gap_cells", gap.gap_cells),
                ("footprint_cells", gap.footprint_cells),
            ] {
                out.set_item(key, value)?;
            }
        }
        Ok(out)
    }

    #[getter]
    fn semantic_sha256(&self) -> &str {
        &self.row.semantic_sha256
    }

    #[getter]
    fn case_semantic_sha256(&self) -> &str {
        &self.row.case_semantic_sha256
    }

    /// The manifest's semantic hash (for `MeshProvenance`, IF-2).
    #[getter]
    fn manifest_semantic_sha256(&self) -> &str {
        &self.manifest.semantic_sha256
    }

    #[getter]
    fn verdict(&self) -> String {
        self.manifest.verdict.verdict.clone()
    }

    #[getter]
    fn cell_count(&self) -> usize {
        self.row.cells.len()
    }

    #[getter]
    fn point_count(&self) -> usize {
        self.row.points.len()
    }

    #[getter]
    fn points_address(&self) -> usize {
        self.row.points.as_ptr().cast::<f64>() as usize
    }

    #[getter]
    fn cells_address(&self) -> usize {
        self.row.cells.as_ptr().cast::<usize>() as usize
    }

    #[getter]
    fn perf_total_s(&self) -> f64 {
        self.perf.total_wall_s
    }

    /// The sealed manifest (subject `row`, with `perf` and the stack record).
    fn manifest_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.manifest).map_err(value_error)
    }

    /// Write the manifest as `manifest.json` in `directory` and, with `bulk_evidence`, every
    /// failed or noted set beside it (`set-<name>.npy`, indexed in the written manifest's
    /// `bulk_evidence`, NFR-5); returns the manifest as written.
    #[pyo3(signature = (directory, bulk_evidence=false))]
    fn write_manifest(&self, directory: PathBuf, bulk_evidence: bool) -> PyResult<String> {
        write_manifest(
            &self.manifest,
            &directory,
            bulk_evidence.then(|| row_label_sets(&self.row, &self.quality)),
        )
    }

    fn quality_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.quality).map_err(value_error)
    }

    /// The row record (`RowMesh` schema) without its bulk arrays.
    fn record_json(&self) -> PyResult<String> {
        serde_json::to_string(&self.row).map_err(value_error)
    }

    /// The stored record (`row-mesh.json`, `points.npy`, `cells.npy` and `case.json`) that
    /// `opengrid check` and `opengrid write` read.
    fn write_record(&self, directory: PathBuf) -> PyResult<String> {
        timed_write("write_record", || {
            let record = write_row_mesh(&directory, &self.row)?;
            std::fs::write(directory.join("case.json"), &self.case_bytes).map_err(|source| {
                opengrid_io::MeshIoError::Write {
                    path: directory.join("case.json"),
                    source,
                }
            })?;
            Ok(record)
        })
    }

    /// OpenFOAM polyMesh with the rotational `cyclic` pair and the row's cell zone.
    fn write_openfoam(&self, output: PathBuf) -> PyResult<String> {
        timed_write("write_openfoam", || {
            let (poly, zones) = self.hex().poly_mesh()?;
            write_openfoam(&poly, &zones, &output)
        })
    }

    /// SU2 3-D mesh and its `ITER= 0` configuration with rotational `MARKER_PERIODIC`.
    fn write_su2(&self, mesh_path: PathBuf, config_path: PathBuf) -> PyResult<String> {
        timed_write("write_su2", || {
            let hex = self.hex();
            write_row_su2(&hex, &hex.faces()?, &mesh_path, &config_path)
        })
    }

    /// CGNS: one unstructured `HEXA_8` zone with a `BC_t` per patch.
    fn write_cgns(&self, path: PathBuf) -> PyResult<String> {
        timed_write("write_cgns", || {
            write_cgns(&[CgnsBase::from_hex("Base", &self.hex())?], &path)
        })
    }

    fn __repr__(&self) -> String {
        format!(
            "RowMesh(row='{}', points={}, cells={}, spans={}, verdict='{}', semantic_sha256='{}')",
            self.row.row_name,
            self.row.points.len(),
            self.row.cells.len(),
            self.row.counts.spans,
            self.manifest.verdict.verdict,
            self.row.semantic_sha256,
        )
    }
}

/// The endwall options of a row call (order 050 §4), each replacing the spec's own: rotating hub
/// and casing ranges `[(z0, z1), …]` and the hub-leak strip `(z_end, gap)`, in metres.
#[derive(Default)]
struct Endwalls {
    hub_rotating: Option<Vec<[f64; 2]>>,
    shroud_rotating: Option<Vec<[f64; 2]>>,
    hub_leak: Option<(f64, f64)>,
}

fn parse_row_inputs(
    case_json: &str,
    spec_json: &str,
    profile: Option<&str>,
    endwalls: Endwalls,
) -> PyResult<(BladeRowSpec, MeshSpec)> {
    let case = BladeRowSpec::from_json(case_json).map_err(value_error)?;
    let mut spec: MeshSpec = serde_json::from_str(spec_json).map_err(value_error)?;
    if let Some(profile) = parse_profile(profile)? {
        spec.profile = profile;
    }
    let Some(row) = spec.row.as_mut() else {
        return Err(PyValueError::new_err(
            "the spec has no blade-row form (`row`)",
        ));
    };
    if let Some(ranges) = endwalls.hub_rotating {
        row.hub_rotating_m = Some(ranges);
    }
    if let Some(ranges) = endwalls.shroud_rotating {
        row.shroud_rotating_m = Some(ranges);
    }
    if let Some((z_end_m, gap_m)) = endwalls.hub_leak {
        row.hub_leak = Some(HubLeak { z_end_m, gap_m });
    }
    spec.validate().map_err(value_error)?;
    Ok((case, spec))
}

/// The case enters by its canonical bytes without extraction telemetry, so a re-extraction of the
/// same row seals the same manifest.
fn row_inputs(spec: &MeshSpec, case: &BladeRowSpec) -> PyResult<Vec<InputHash>> {
    Ok(vec![
        InputHash::of_bytes(
            "case",
            &case
                .canonical_bytes_without_telemetry()
                .map_err(value_error)?,
            Some(case.semantic_sha256.clone()),
        ),
        InputHash::of_bytes(
            "mesh_spec",
            &serde_json::to_vec(spec).map_err(value_error)?,
            Some(opengrid_grid::mesh::spec_semantic_sha256(spec)),
        ),
    ])
}

/// A fail-closed 3-D refusal as `InfeasibleSpecError(message, refusal_record_json)`.
fn row_refusal(
    case: &BladeRowSpec,
    spec: &MeshSpec,
    error: StackError,
    requested: bool,
    perf: PerfRecord,
) -> PyErr {
    let inputs = match row_inputs(spec, case) {
        Ok(inputs) => inputs,
        Err(error) => return error,
    };
    match RowRefusalRecord::of_refusal(inputs, spec.clone(), error, requested, perf) {
        Ok(record) => {
            let json = serde_json::to_string(&record).unwrap_or_default();
            InfeasibleSpecError::new_err((record.message, json))
        }
        Err(other) => value_error(other),
    }
}

/// The counts, the planned-prism D32 bounds and a clearance gap's plan of a stacked row, before
/// any 3-D coordinate. The endwall options replace the spec's `hub_rotating_m`,
/// `shroud_rotating_m` and `hub_leak`.
#[pyfunction]
#[pyo3(signature = (case_json, spec_json, profile=None, hub_rotating=None, shroud_rotating=None, hub_leak=None))]
fn predict_row(
    case_json: &str,
    spec_json: &str,
    profile: Option<&str>,
    hub_rotating: Option<Vec<[f64; 2]>>,
    shroud_rotating: Option<Vec<[f64; 2]>>,
    hub_leak: Option<(f64, f64)>,
) -> PyResult<String> {
    let collector = py_collector();
    let (case, spec) = {
        let _stage = collector.stage("py_boundary", BTreeMap::new());
        let endwalls = Endwalls {
            hub_rotating,
            shroud_rotating,
            hub_leak,
        };
        parse_row_inputs(case_json, spec_json, profile, endwalls)?
    };
    let params = StackParams::from_spec(&spec).map_err(value_error)?;
    let mut log = StageLog::default();
    let plan = match stack::plan(case.clone(), &params) {
        Ok(plan) => plan,
        Err(
            error @ (StackError::FirstLayer(_)
            | StackError::Folded(_)
            | StackError::Footprint(_)
            | StackError::SpanFidelity(_)
            | StackError::Fillet(_)),
        ) => {
            let perf = collector.finish(Some(spec.budget.wall_s));
            return Err(row_refusal(&case, &spec, error, false, perf));
        }
        Err(error) => return Err(value_error(error)),
    };
    log.stack_plan(&plan.timings, params.control_spans + 1);
    log.into_collector(&collector);
    serde_json::to_string(&serde_json::json!({
        "counts": plan.counts,
        "sector": SectorCounts::new(plan.counts.cells, case.blade_count),
        "chord_ref_m": plan.chord_ref_m,
        "law": plan.law,
        "first_layers": plan.first_layers,
        "first_layer_blade_m": plan.first_layer_blade_m,
        "first_layer_endwall_m": plan.first_layer_endwall_m,
        "first_layer_rounds": plan.first_layer_rounds,
        "betas": plan.layout.betas,
        "span_spacing_m": plan.span_spacing_m,
        "gap": plan.gap.as_ref().map(|gap| GapRecord::new(gap, None)),
        "fillet": plan.fillet,
        "perf": collector.finish(Some(spec.budget.wall_s)),
    }))
    .map_err(value_error)
}

/// Mesh a stacked blade row (a sealed `BladeRowSpec` and a spec in the 3-D form) through every
/// stage and audit, its declared clearance gap included under the spec's `gap` treatment; a 3-D
/// refusal raises `InfeasibleSpecError(message, refusal_record_json)`. The endwall options replace
/// the spec's `hub_rotating_m`, `shroud_rotating_m` and `hub_leak`.
#[pyfunction]
#[pyo3(signature = (case_json, spec_json, profile=None, hub_rotating=None, shroud_rotating=None, hub_leak=None))]
fn mesh_row(
    case_json: &str,
    spec_json: &str,
    profile: Option<&str>,
    hub_rotating: Option<Vec<[f64; 2]>>,
    shroud_rotating: Option<Vec<[f64; 2]>>,
    hub_leak: Option<(f64, f64)>,
) -> PyResult<PyRowMesh> {
    let mut collector = py_collector();
    let (case, spec) = {
        let _stage = collector.stage("py_boundary", BTreeMap::new());
        let endwalls = Endwalls {
            hub_rotating,
            shroud_rotating,
            hub_leak,
        };
        parse_row_inputs(case_json, spec_json, profile, endwalls)?
    };
    let requested = spec.row.as_ref().is_some_and(|row| row.confirm_refusal);
    let params = StackParams::from_spec(&spec).map_err(value_error)?;
    let mut log = StageLog::default();
    let plan = match stack::plan(case.clone(), &params) {
        Ok(plan) => plan,
        Err(
            error @ (StackError::FirstLayer(_)
            | StackError::Folded(_)
            | StackError::Footprint(_)
            | StackError::SpanFidelity(_)
            | StackError::Fillet(_)),
        ) => {
            let perf = collector.finish(Some(spec.budget.wall_s));
            return Err(row_refusal(&case, &spec, error, false, perf));
        }
        Err(error) => return Err(value_error(error)),
    };
    log.stack_plan(&plan.timings, params.control_spans + 1);
    if plan.counts.cells > spec.budget.max_cells {
        return Err(oh_error(OhError::CellBudget {
            predicted: plan.counts.cells,
            budget: spec.budget.max_cells,
        }));
    }
    let params = plan.params.clone();
    let (plan, mesh) = match stack::build_capped(plan, requested) {
        Ok(built) => built,
        Err(StackError::Infeasible(refusal)) => {
            if refusal.confirmation_ran {
                log.record_work(
                    "confirm",
                    refusal.confirm_s,
                    &[("rebuilds", refusal.rebuilds)],
                    Some(refusal.rebuilds as u64),
                );
            }
            log.into_collector(&collector);
            let perf = collector.finish(Some(spec.budget.wall_s));
            let error = StackError::Infeasible(refusal);
            return Err(row_refusal(&case, &spec, error, requested, perf));
        }
        Err(error @ (StackError::Folded(_) | StackError::HubLeak(_))) => {
            log.into_collector(&collector);
            let perf = collector.finish(Some(spec.budget.wall_s));
            return Err(row_refusal(&case, &spec, error, requested, perf));
        }
        Err(error) => return Err(value_error(error)),
    };
    if let Some(cap) = &plan.span_cap {
        log.record_work(
            "span_cap",
            cap.cap_s,
            &[("rebuilds", cap.rebuilds), ("spans", cap.spans)],
            Some(cap.rebuilds as u64),
        );
    }
    let cells = mesh.cells.len();
    log.stack_build(
        &mesh.timings,
        cells,
        spec.profile == QualityProfile::Openfoam,
    );
    let row = log.time(
        "record",
        || Ok::<_, PyErr>(RowMesh::new(&plan, mesh, &spec)),
        |_| vec![("cells", cells)],
    )?;
    drop(plan);
    let audited = audit_row_mesh(row, &case, spec.profile, &mut log).map_err(value_error)?;
    let audited = retry_parity_ends(audited, &case, &spec, &params, requested, &mut log);
    log.into_collector(&collector);
    collector.set_input(InputCounts {
        blocks: 2,
        points: audited.hex.points.len() as u64,
        cells: cells as u64,
        faces: audited.poly.face_count() as u64,
        span_planes: audited.row.counts.spans as u64,
        refinement_millionths: (spec.refinement_factor * 1e6).round() as u64,
        passages: 1,
        ..InputCounts::default()
    });
    let perf = collector.finish(Some(spec.budget.wall_s));
    let quality = &audited.quality;
    let manifest = Manifest::of_row(RowRecord {
        row: &audited.row,
        poly: &audited.poly,
        inputs: row_inputs(&spec, &case)?,
        verdict: quality_summary(
            quality.profile,
            quality.verdict,
            &quality.hard_gates,
            &quality.exact_openfoam,
        ),
        quality: serde_json::to_value(quality).map_err(value_error)?,
        writes: BTreeMap::new(),
        poly_mesh_sha256: None,
        stack: StackRecord::new(&audited.row, audited.checks.periodic_mismatch_m),
        perf: perf.clone(),
    })
    .map_err(value_error)?;
    let (row, quality) = audited.into_row();
    Ok(PyRowMesh {
        row,
        case,
        case_bytes: case_json.as_bytes().to_vec(),
        quality,
        manifest,
        perf,
    })
}

/// Re-audit a row under `profile` (default: its spec's).
#[pyfunction]
#[pyo3(signature = (mesh, profile=None))]
fn check_row(mesh: PyRef<'_, PyRowMesh>, profile: Option<&str>) -> PyResult<String> {
    let collector = py_collector();
    if !mesh.row.verify_semantic_hash() {
        return Err(PyValueError::new_err("row mesh semantic hash mismatch"));
    }
    let profile = parse_profile(profile)?.unwrap_or(mesh.row.spec.profile);
    let mut log = StageLog::default();
    let audited =
        audit_row_mesh(mesh.row.clone(), &mesh.case, profile, &mut log).map_err(value_error)?;
    log.into_collector(&collector);
    serde_json::to_string(&serde_json::json!({
        "quality": audited.quality,
        "perf": collector.finish(Some(mesh.row.spec.budget.wall_s)),
    }))
    .map_err(value_error)
}

/// Mesh a machine (`MachineSpec` JSON, M7): every row built and audited, its passage replicated
/// into the sector or annulus, the station planes joined by patch pairs. With `output` the mesh
/// is written there: one SU2 multizone file with its mixing-plane dry run, or one OpenFOAM region
/// with `cyclicAMI noOrdering` interface pairs and a cell zone per rotating row. Case paths are
/// relative to `base`; `factor` replaces every row's refinement factor. Returns the machine record
/// (JSON); a refused row raises `InfeasibleSpecError(message, refusal_json)`.
#[pyfunction]
#[pyo3(signature = (machine_json, base, output=None, factor=None))]
fn mesh_machine(
    machine_json: &str,
    base: &str,
    output: Option<&str>,
    factor: Option<f64>,
) -> PyResult<String> {
    use opengrid_quality::machine::{MachineError, MachineInputs, MachineOptions};
    let collector = py_collector();
    let inputs = {
        let _stage = collector.stage("py_boundary", BTreeMap::new());
        let spec: opengrid_topo::MachineSpec =
            serde_json::from_str(machine_json).map_err(value_error)?;
        MachineInputs::new(spec, std::path::Path::new(base), factor).map_err(value_error)?
    };
    let options = MachineOptions {
        output: output.map(std::path::PathBuf::from),
        arrays: false,
        stream: None,
    };
    match opengrid_quality::machine::mesh_machine(&inputs, &options, &collector) {
        Ok(run) => serde_json::to_string(&run.record).map_err(value_error),
        Err(error @ (MachineError::Refused { .. } | MachineError::Budget { .. })) => {
            let record = serde_json::json!({
                "machine": inputs.spec.name,
                "refused": error.to_string(),
            });
            Err(InfeasibleSpecError::new_err((
                error.to_string(),
                record.to_string(),
            )))
        }
        Err(error) => Err(value_error(error)),
    }
}

#[pymodule]
fn _opengrid(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("__version__", env!("CARGO_PKG_VERSION"))?;
    module.add(
        "InfeasibleSpecError",
        module.py().get_type::<InfeasibleSpecError>(),
    )?;
    module.add_class::<PolyMeshInfo>()?;
    module.add_class::<PySectionMesh>()?;
    module.add_class::<PyCascadeMesh>()?;
    module.add_class::<PyHexMesh>()?;
    module.add_class::<PyRowMesh>()?;
    module.add_function(wrap_pyfunction!(predict_row, module)?)?;
    module.add_function(wrap_pyfunction!(mesh_row, module)?)?;
    module.add_function(wrap_pyfunction!(check_row, module)?)?;
    module.add_function(wrap_pyfunction!(mesh_machine, module)?)?;
    module.add_function(wrap_pyfunction!(geometric, module)?)?;
    module.add_function(wrap_pyfunction!(array_address, module)?)?;
    module.add_function(wrap_pyfunction!(tfi2, module)?)?;
    module.add_function(wrap_pyfunction!(read_poly_mesh, module)?)?;
    module.add_function(wrap_pyfunction!(seal_blade_row_spec, module)?)?;
    module.add_function(wrap_pyfunction!(validate_blade_row_spec, module)?)?;
    module.add_function(wrap_pyfunction!(blade_row_semantic_sha256, module)?)?;
    module.add_function(wrap_pyfunction!(
        canonical_blade_row_spec_without_telemetry,
        module
    )?)?;
    module.add_function(wrap_pyfunction!(blade_row_spec_schema_json, module)?)?;
    module.add_function(wrap_pyfunction!(seal_synthetic_cascade, module)?)?;
    module.add_function(wrap_pyfunction!(validate_synthetic_cascade, module)?)?;
    module.add_function(wrap_pyfunction!(synthetic_cascade_semantic_sha256, module)?)?;
    module.add_function(wrap_pyfunction!(synthetic_cascade_schema_json, module)?)?;
    module.add_function(wrap_pyfunction!(sample_synthetic_cascade, module)?)?;
    module.add_function(wrap_pyfunction!(evaluate_blade_surface, module)?)?;
    module.add_function(wrap_pyfunction!(benchmark_blade_surface, module)?)?;
    module.add_function(wrap_pyfunction!(predict_section, module)?)?;
    module.add_function(wrap_pyfunction!(mesh_section, module)?)?;
    module.add_function(wrap_pyfunction!(check_section, module)?)?;
    module.add_function(wrap_pyfunction!(write_section_openfoam, module)?)?;
    module.add_function(wrap_pyfunction!(write_section_su2, module)?)?;
    module.add_function(wrap_pyfunction!(write_section_cgns, module)?)?;
    module.add_function(wrap_pyfunction!(write_su2_zones, module)?)?;
    module.add_function(wrap_pyfunction!(seal_planar_loop, module)?)?;
    module.add_function(wrap_pyfunction!(validate_planar_loop, module)?)?;
    module.add_function(wrap_pyfunction!(planar_loop_semantic_sha256, module)?)?;
    module.add_function(wrap_pyfunction!(planar_loop_schema_json, module)?)?;
    module.add_function(wrap_pyfunction!(planar_loop_landmarks, module)?)?;
    module.add_function(wrap_pyfunction!(planar_loop_case, module)?)?;
    module.add_function(wrap_pyfunction!(mesh_cascade, module)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn module_initialization_does_not_install_a_global_tracing_subscriber() {
        assert!(!tracing::dispatcher::has_been_set());
        pyo3::prepare_freethreaded_python();
        Python::with_gil(|py| {
            let module = PyModule::new(py, "_opengrid").unwrap();
            _opengrid(&module).unwrap();
        });
        assert!(!tracing::dispatcher::has_been_set());
    }
}
