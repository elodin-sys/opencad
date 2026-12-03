//! The stacked blade-row pipeline (M5, D46): `predict`, `mesh`, `check`, `write` and `repeat` for a
//! spec in the 3-D form, through `opengrid_grid::stack`. Every stage is a `tracing` span with its
//! wall time, work and rate in `perf` (GUIDE §6.3, §6.10): `normalize`, `plan_3d_row`,
//! `plan_3d_layout`, `plan_3d_probes`, `plan_3d_first_layer`, `section`, `plan_span`, `passage`,
//! `smooth_2d` (per span, ns per node-sweep), `stack`, `sliver`, `confirm`, `record`,
//! `audit_independent`, `audit_fidelity`, `audit_exact` and the writers. There is no `project`
//! stage: every wall node is evaluated on the spec surface. A 3-D refusal fails closed:
//! `refusal.json` records it with its recommendation and whether the confirmation rounds ran, and
//! no mesh is returned.

use std::collections::BTreeMap;
use std::fs;
use std::path::Path;
use std::time::Instant;

use opengrid_geom::BladeRowSpec;
use opengrid_grid::stack::{self, FirstLayers, RowMesh, StackError, StackParams, StackPlan};
use opengrid_io::{
    BuildInfo, CgnsBase, InputCounts, InputHash, Manifest, PerfCollector, PerfRecord, RowRecord,
    RowRefusalRecord, SectorCounts, StackRecord, StageLog, WriteRecord, poly_patch_faces,
    read_row_mesh, write_bulk_sets, write_cgns, write_openfoam, write_row_mesh, write_row_su2,
};
use opengrid_quality::{
    AuditedRow, QualityProfile, RowQualityReport, audit_row_mesh, quality_summary,
    retry_parity_ends, row_label_sets,
};
use opengrid_topo::{HubLeak, MeshSpec};
use serde::Serialize;
use serde_json::{Value, json};

pub type Error = Box<dyn std::error::Error>;

/// Every file the row writers produce, relative to the output directory.
pub const ROW_WRITTEN_FILES: [&str; 9] = [
    "constant/polyMesh/points",
    "constant/polyMesh/faces",
    "constant/polyMesh/owner",
    "constant/polyMesh/neighbour",
    "constant/polyMesh/boundary",
    "constant/polyMesh/cellZones",
    "mesh.su2",
    "config.cfg",
    "mesh.cgns",
];

/// Whether the spec at `path` is in the 3-D blade-row form.
pub fn is_row_spec(path: &Path) -> Result<bool, Error> {
    let value: Value = serde_json::from_str(&fs::read_to_string(path)?)?;
    Ok(value.get("row").is_some_and(|row| !row.is_null()))
}

/// A blade row (sealed, with its bytes) and a spec in the 3-D form.
#[derive(Debug, Clone)]
pub struct RowInputs {
    pub case: BladeRowSpec,
    pub case_bytes: Vec<u8>,
    pub spec: MeshSpec,
}

impl RowInputs {
    pub fn new(case_bytes: Vec<u8>, spec: MeshSpec) -> Result<Self, Error> {
        spec.validate()?;
        if spec.row.is_none() {
            return Err("the spec has no blade-row form (`row`)".into());
        }
        let case = BladeRowSpec::from_json(std::str::from_utf8(&case_bytes)?)?;
        Ok(Self {
            case,
            case_bytes,
            spec,
        })
    }

    /// The case and spec inputs of a manifest; the case by its canonical bytes without extraction
    /// telemetry, so a re-extraction of the same row seals the same manifest.
    pub fn input_hashes(&self) -> Result<Vec<InputHash>, Error> {
        Ok(vec![
            InputHash::of_bytes(
                "case",
                &self.case.canonical_bytes_without_telemetry()?,
                Some(self.case.semantic_sha256.clone()),
            ),
            InputHash::of_bytes(
                "mesh_spec",
                &serde_json::to_vec(&self.spec)?,
                Some(opengrid_grid::mesh::spec_semantic_sha256(&self.spec)),
            ),
        ])
    }
}

/// The CLI's overrides of a row spec: the factor, the profile, and the endwall options (the rotating
/// hub and casing ranges and the hub-leak strip), each replacing the spec's own.
#[derive(Debug, Clone, Default)]
pub struct Overrides {
    pub factor: Option<f64>,
    pub profile: Option<QualityProfile>,
    pub hub_rotating_m: Option<Vec<[f64; 2]>>,
    pub shroud_rotating_m: Option<Vec<[f64; 2]>>,
    pub hub_leak: Option<HubLeak>,
}

impl Overrides {
    /// Whether any endwall option is set (they apply to the blade-row form only).
    pub fn endwalls(&self) -> bool {
        self.hub_rotating_m.is_some() || self.shroud_rotating_m.is_some() || self.hub_leak.is_some()
    }
}

/// The case and spec on disk with the CLI's overrides.
pub fn load_row(
    case_path: &Path,
    spec_path: &Path,
    overrides: &Overrides,
) -> Result<RowInputs, Error> {
    let mut spec: MeshSpec = serde_json::from_str(&fs::read_to_string(spec_path)?)?;
    if let Some(factor) = overrides.factor {
        spec.refinement_factor = factor;
    }
    if let Some(profile) = overrides.profile {
        spec.profile = profile;
    }
    if let Some(row) = spec.row.as_mut() {
        if let Some(ranges) = &overrides.hub_rotating_m {
            row.hub_rotating_m = Some(ranges.clone());
        }
        if let Some(ranges) = &overrides.shroud_rotating_m {
            row.shroud_rotating_m = Some(ranges.clone());
        }
        if let Some(leak) = overrides.hub_leak {
            row.hub_leak = Some(leak);
        }
    }
    RowInputs::new(fs::read(case_path)?, spec)
}

/// What `predict` reports and every run keeps from its plan.
#[derive(Debug, Clone, Serialize)]
pub struct PlanSummary {
    pub row_name: String,
    pub profile: QualityProfile,
    pub chord_ref_m: f64,
    pub law: opengrid_grid::conventional::SpacingLaw,
    pub first_layers: FirstLayers,
    pub first_layer_blade_m: f64,
    pub first_layer_endwall_m: f64,
    pub first_layer_rounds: Vec<stack::FirstLayerRound>,
    pub layout: opengrid_grid::conventional::LayoutCounts,
    pub betas: [f64; 2],
    pub stations_m: [f64; 2],
    pub blade_height_min_m: f64,
    pub span_spacing_m: f64,
    /// The `openfoam` span cap the build applied (order 067 §3).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub span_cap: Option<stack::SpanCap>,
    pub counts: stack::StackCounts,
    pub sector: SectorCounts,
    pub clearance: opengrid_geom::Clearance,
    /// The clearance gap decided before any 3-D coordinate (its sliver test is the build's).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub gap: Option<stack::gap::GapRecord>,
    /// Each declared fillet's clearance (FR-13): its bound against the thinnest planned ring.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub fillet: Vec<stack::FilletClearance>,
    pub timings: stack::PlanTimings,
}

impl PlanSummary {
    pub fn of(plan: &StackPlan) -> Self {
        let row = &plan.frame.blade.spec;
        Self {
            row_name: row.name.clone(),
            profile: plan.params.profile,
            chord_ref_m: plan.chord_ref_m,
            law: plan.law,
            first_layers: plan.first_layers,
            first_layer_blade_m: plan.first_layer_blade_m,
            first_layer_endwall_m: plan.first_layer_endwall_m,
            first_layer_rounds: plan.first_layer_rounds.clone(),
            layout: plan.layout.counts,
            betas: plan.layout.betas,
            stations_m: [plan.frame.z_in_m, plan.frame.z_out_m],
            blade_height_min_m: plan.blade_height_min_m,
            span_spacing_m: plan.span_spacing_m,
            span_cap: plan.span_cap.clone(),
            counts: plan.counts,
            sector: SectorCounts::new(plan.counts.cells, row.blade_count),
            clearance: row.clearance.clone(),
            gap: plan
                .gap
                .as_ref()
                .map(|gap| stack::gap::GapRecord::new(gap, None)),
            fillet: plan.fillet.clone(),
            timings: plan.timings,
        }
    }
}

/// A finished row: its plan's summary and its audits (the record's bulk arrays are in the
/// audited row's `HexMesh` until [`RowRun::into_row`]).
pub struct RowRun {
    pub plan: PlanSummary,
    pub audited: AuditedRow,
}

impl RowRun {
    pub fn row(&self) -> &RowMesh {
        &self.audited.row
    }

    pub fn quality(&self) -> &RowQualityReport {
        &self.audited.quality
    }

    pub fn into_row(self) -> (RowMesh, RowQualityReport) {
        self.audited.into_row()
    }
}

/// The outcome of a run: a mesh, or a fail-closed refusal.
pub enum RowOutcome {
    Meshed(Box<RowRun>),
    Refused(Box<RowRefusalRecord>),
}

fn refusal_record(
    inputs: &RowInputs,
    error: StackError,
    requested: bool,
    perf: PerfRecord,
) -> Result<RowRefusalRecord, Error> {
    Ok(RowRefusalRecord::of_refusal(
        inputs.input_hashes()?,
        inputs.spec.clone(),
        error,
        requested,
        perf,
    )?)
}

/// Plan only (the counts and the planned-prism D32 bounds before any 3-D coordinate), refusing a
/// prediction over the spec's cell budget.
pub fn plan_row(
    inputs: &RowInputs,
    log: &mut StageLog,
) -> Result<Result<StackPlan, StackError>, Error> {
    let params = StackParams::from_spec(&inputs.spec)?;
    let start = Instant::now();
    let planned = stack::plan(inputs.case.clone(), &params);
    match &planned {
        Ok(plan) => {
            log.stack_plan(&plan.timings, params.control_spans + 1);
            if plan.counts.cells > inputs.spec.budget.max_cells {
                return Err(format!(
                    "predicted {} cells exceed the budget of {}",
                    plan.counts.cells, inputs.spec.budget.max_cells
                )
                .into());
            }
        }
        Err(_) => log.record(
            "plan_3d",
            start.elapsed().as_secs_f64(),
            BTreeMap::new(),
            None,
        ),
    }
    Ok(planned)
}

/// Plan, build and audit one row in memory (no writers): the shared pipeline of `mesh`, `repeat`,
/// the development set and the bench. A refusal comes back as [`RowOutcome::Refused`] with the
/// run's telemetry; `collector` receives every stage.
pub fn run_row(inputs: &RowInputs, collector: &PerfCollector) -> Result<RowOutcome, Error> {
    let mut log = StageLog::default();
    let row_spec = inputs.spec.row.as_ref().ok_or("not a blade-row spec")?;
    let refused = |log: StageLog, error: StackError| -> Result<RowOutcome, Error> {
        let scratch = collector.clone();
        log.into_collector(&scratch);
        let record = refusal_record(
            inputs,
            error,
            row_spec.confirm_refusal,
            scratch.finish(Some(inputs.spec.budget.wall_s)),
        )?;
        Ok(RowOutcome::Refused(Box::new(record)))
    };
    let plan = match plan_row(inputs, &mut log)? {
        Ok(plan) => plan,
        Err(
            error @ (StackError::FirstLayer(_)
            | StackError::Folded(_)
            | StackError::Footprint(_)
            | StackError::SpanFidelity(_)
            | StackError::Fillet(_)),
        ) => {
            return refused(log, error);
        }
        Err(error) => return Err(error.into()),
    };
    let params = plan.params.clone();
    let (plan, mesh) = match stack::build_capped(plan, row_spec.confirm_refusal) {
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
            return refused(log, StackError::Infeasible(refusal));
        }
        Err(error @ (StackError::Folded(_) | StackError::HubLeak(_))) => {
            return refused(log, error);
        }
        Err(error) => return Err(error.into()),
    };
    if let Some(cap) = &plan.span_cap {
        log.record_work(
            "span_cap",
            cap.cap_s,
            &[("rebuilds", cap.rebuilds), ("spans", cap.spans)],
            Some(cap.rebuilds as u64),
        );
    }
    let summary = PlanSummary::of(&plan);
    let cells = mesh.cells.len();
    log.stack_build(
        &mesh.timings,
        cells,
        inputs.spec.profile == QualityProfile::Openfoam,
    );
    let row = log.time(
        "record",
        || Ok::<_, Error>(RowMesh::new(&plan, mesh, &inputs.spec)),
        |_| vec![("cells", cells)],
    )?;
    drop(plan);
    let audited = audit_row_mesh(row, &inputs.case, inputs.spec.profile, &mut log)?;
    let audited = retry_parity_ends(
        audited,
        &inputs.case,
        &inputs.spec,
        &params,
        row_spec.confirm_refusal,
        &mut log,
    );
    log.into_collector(collector);
    Ok(RowOutcome::Meshed(Box::new(RowRun {
        plan: summary,
        audited,
    })))
}

/// The perf input counts of a run.
pub fn input_counts(fixture_id: Option<String>, run: &RowRun) -> InputCounts {
    let audited = &run.audited;
    InputCounts {
        fixture_id,
        blocks: 2,
        points: audited.hex.points.len() as u64,
        cells: audited.hex.cells.len() as u64,
        faces: audited.poly.face_count() as u64,
        span_planes: audited.row.counts.spans as u64,
        refinement_millionths: (audited.row.spec.refinement_factor * 1e6).round() as u64,
        passages: 1,
    }
}

/// The three native formats, each its own `write_*` stage with the bytes it wrote.
pub fn write_formats(
    audited: &AuditedRow,
    output: &Path,
    log: &mut StageLog,
) -> Result<BTreeMap<String, WriteRecord>, Error> {
    let bytes = |record: &WriteRecord| vec![("bytes", record.bytes as usize)];
    let mut records = BTreeMap::new();
    let record = log.time(
        "write_openfoam",
        || {
            write_openfoam(
                &audited.poly,
                &audited.face_zones,
                output.join("constant/polyMesh"),
            )
        },
        bytes,
    )?;
    records.insert("openfoam".to_string(), record);
    let patches = poly_patch_faces(&audited.poly)?;
    let record = log.time(
        "write_su2",
        || {
            write_row_su2(
                &audited.hex,
                &patches,
                output.join("mesh.su2"),
                output.join("config.cfg"),
            )
        },
        bytes,
    )?;
    records.insert("su2".to_string(), record);
    let record = log.time(
        "write_cgns",
        || {
            write_cgns(
                &[CgnsBase::from_hex_patches("Base", &audited.hex, &patches)],
                output.join("mesh.cgns"),
            )
        },
        bytes,
    )?;
    records.insert("cgns".to_string(), record);
    Ok(records)
}

/// The sealed manifest of a run.
pub fn manifest(
    run: &RowRun,
    inputs: Vec<InputHash>,
    writes: &BTreeMap<String, WriteRecord>,
    output: &Path,
    perf: PerfRecord,
) -> Result<Manifest, Error> {
    let quality = run.quality();
    Ok(Manifest::of_row(RowRecord {
        row: run.row(),
        poly: &run.audited.poly,
        inputs,
        verdict: quality_summary(
            quality.profile,
            quality.verdict,
            &quality.hard_gates,
            &quality.exact_openfoam,
        ),
        quality: serde_json::to_value(quality)?,
        writes: writes.clone(),
        poly_mesh_sha256: writes
            .get("openfoam")
            .map(|_| opengrid_io::aggregate_poly_mesh_sha256(&output.join("constant/polyMesh")))
            .transpose()?,
        stack: StackRecord::new(run.row(), run.audited.checks.periodic_mismatch_m),
        perf,
    })?)
}

fn write_json(path: &Path, value: &impl Serialize) -> Result<(), Error> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let mut file = std::io::BufWriter::new(fs::File::create(path)?);
    serde_json::to_writer_pretty(&mut file, value)?;
    std::io::Write::flush(&mut file)?;
    Ok(())
}

fn normalize(
    case_path: &Path,
    spec_path: &Path,
    overrides: &Overrides,
    log: &mut StageLog,
) -> Result<RowInputs, Error> {
    log.time(
        "normalize",
        || load_row(case_path, spec_path, overrides),
        |_| Vec::new(),
    )
}

/// `predict` in the 3-D form.
pub fn predict(
    case_path: &Path,
    spec_path: &Path,
    overrides: &Overrides,
    output: Option<&Path>,
) -> Result<Value, Error> {
    let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let mut log = StageLog::default();
    let inputs = normalize(case_path, spec_path, overrides, &mut log)?;
    let planned = plan_row(&inputs, &mut log)?;
    log.into_collector(&collector);
    let perf = collector.finish(Some(inputs.spec.budget.wall_s));
    let value = match planned {
        Ok(plan) => json!({
            "spec": inputs.spec,
            "prediction": PlanSummary::of(&plan),
            "perf": perf,
        }),
        Err(
            error @ (StackError::FirstLayer(_)
            | StackError::Folded(_)
            | StackError::Footprint(_)
            | StackError::SpanFidelity(_)
            | StackError::Fillet(_)),
        ) => {
            let record = refusal_record(&inputs, error, false, perf)?;
            if let Some(output) = output {
                write_json(output, &record)?;
            }
            return Err(record.message.into());
        }
        Err(error) => return Err(error.into()),
    };
    if let Some(output) = output {
        write_json(output, &value)?;
    }
    Ok(value)
}

/// The result of `mesh`.
pub struct PipelineResult {
    pub row: RowMesh,
    pub quality: RowQualityReport,
    pub manifest: Manifest,
    pub writes: BTreeMap<String, WriteRecord>,
}

/// `mesh` in the 3-D form: the pipeline, the stored record (`row-mesh.json`, `points.npy`,
/// `cells.npy`, `case.json`), `quality.json` and `manifest.json`, and the native formats and the
/// failed and noted sets beside the manifest (bulk evidence) when requested. A refusal writes
/// `refusal.json` and fails.
pub fn run_pipeline(
    case_path: &Path,
    spec_path: &Path,
    overrides: &Overrides,
    output: &Path,
    write_native_formats: bool,
    bulk_evidence: bool,
) -> Result<PipelineResult, Error> {
    let mut collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let mut log = StageLog::default();
    let inputs = normalize(case_path, spec_path, overrides, &mut log)?;
    log.into_collector(&collector);
    fs::create_dir_all(output)?;
    let run = match run_row(&inputs, &collector)? {
        RowOutcome::Meshed(run) => *run,
        RowOutcome::Refused(record) => {
            write_json(&output.join("refusal.json"), &record)?;
            return Err(record.message.into());
        }
    };
    let fixture_id = format!(
        "{}-oh3d-{:.4}",
        run.row().row_name,
        inputs.spec.refinement_factor
    );
    collector.set_input(input_counts(Some(fixture_id), &run));
    let mut log = StageLog::default();
    let writes = if write_native_formats {
        write_formats(&run.audited, output, &mut log)?
    } else {
        BTreeMap::new()
    };
    log.into_collector(&collector);
    let perf = collector.finish(Some(inputs.spec.budget.wall_s));
    let mut manifest = manifest(&run, inputs.input_hashes()?, &writes, output, perf)?;
    if bulk_evidence {
        manifest.bulk_evidence = Some(write_bulk_sets(
            output,
            row_label_sets(run.row(), run.quality()),
        )?);
    }
    let (row, quality) = run.into_row();
    write_row_mesh(output, &row)?;
    fs::write(output.join("case.json"), &inputs.case_bytes)?;
    write_json(&output.join("quality.json"), &quality)?;
    write_json(&output.join("manifest.json"), &manifest)?;
    Ok(PipelineResult {
        row,
        quality,
        manifest,
        writes,
    })
}

/// The stored record and its case (`case.json` beside it, its seal matching the record's).
fn stored(path: &Path) -> Result<(RowMesh, BladeRowSpec), Error> {
    let row = read_row_mesh(path)?;
    let directory = if path.is_dir() {
        path.to_path_buf()
    } else {
        path.parent().map(Path::to_path_buf).unwrap_or_default()
    };
    let case = BladeRowSpec::from_json(&fs::read_to_string(directory.join("case.json"))?)?;
    if case.semantic_sha256 != row.case_semantic_sha256 {
        return Err("case.json does not match the row mesh's case".into());
    }
    Ok((row, case))
}

/// `check` of a stored row (its directory or record).
pub fn check(
    path: &Path,
    profile: Option<QualityProfile>,
    output: Option<&Path>,
) -> Result<Value, Error> {
    let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let mut log = StageLog::default();
    let (row, case) = log.time("normalize", || stored(path), |_| Vec::new())?;
    let profile = profile.unwrap_or(row.spec.profile);
    let audited = audit_row_mesh(row, &case, profile, &mut log)?;
    log.into_collector(&collector);
    let value = json!({
        "quality": audited.quality,
        "perf": collector.finish(None),
    });
    if let Some(output) = output {
        write_json(output, &value)?;
    }
    Ok(value)
}

/// `write` of a stored row: the native formats into `output`.
pub fn write(path: &Path, output: &Path) -> Result<Value, Error> {
    let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let mut log = StageLog::default();
    let (row, case) = log.time("normalize", || stored(path), |_| Vec::new())?;
    let profile = row.spec.profile;
    let audited = audit_row_mesh(row, &case, profile, &mut log)?;
    let writes = write_formats(&audited, output, &mut log)?;
    log.into_collector(&collector);
    let value = json!({
        "writes": writes,
        "perf": collector.finish(None),
    });
    write_json(&output.join("write-report.json"), &value)?;
    Ok(value)
}

fn file_hashes(root: &Path) -> Result<BTreeMap<String, String>, Error> {
    let mut hashes = BTreeMap::new();
    for relative in [
        opengrid_io::ROW_MESH_FILE,
        "points.npy",
        "cells.npy",
        "quality.json",
    ]
    .into_iter()
    .chain(ROW_WRITTEN_FILES)
    {
        hashes.insert(
            relative.to_string(),
            opengrid_io::file_sha256(&root.join(relative))?.0,
        );
    }
    Ok(hashes)
}

/// What `repeat` compares of one run; the row's bulk arrays are not kept for the second run.
struct RepeatRun {
    row_semantic_sha256: String,
    points_raw_sha256: String,
    manifest: Manifest,
    quality: RowQualityReport,
    writes: BTreeMap<String, WriteRecord>,
}

impl RepeatRun {
    fn of(result: PipelineResult) -> Self {
        Self {
            row_semantic_sha256: result.row.semantic_sha256.clone(),
            points_raw_sha256: result.row.points_raw_sha256(),
            manifest: result.manifest,
            quality: result.quality,
            writes: result.writes,
        }
    }
}

/// `repeat` in the 3-D form: two clean full pipelines with every writer; the byte hashes of every
/// written file and the row, polyMesh and manifest semantic hashes must agree.
pub fn repeat(
    case_path: &Path,
    spec_path: &Path,
    overrides: &Overrides,
    output: &Path,
) -> Result<Value, Error> {
    crate::repeat_output::prepare(output)?;
    let runs = ["a", "b"]
        .into_iter()
        .map(|run| {
            run_pipeline(
                case_path,
                spec_path,
                overrides,
                &output.join(run),
                true,
                false,
            )
            .map(RepeatRun::of)
        })
        .collect::<Result<Vec<_>, _>>()?;
    let files = ["a", "b"]
        .into_iter()
        .map(|run| file_hashes(&output.join(run)))
        .collect::<Result<Vec<_>, _>>()?;
    let poly_semantic = ["a", "b"]
        .into_iter()
        .map(|run| {
            let root = output.join(run).join("constant/polyMesh");
            let mesh = opengrid_io::read_poly_mesh(&root)?;
            let zones = opengrid_io::read_face_zones(&root, &mesh)?;
            Ok(opengrid_io::poly_mesh_semantic_sha256(&mesh, &zones))
        })
        .collect::<Result<Vec<_>, Error>>()?;
    let (first, second) = (&runs[0], &runs[1]);
    let report = json!({
        "identical": files[0] == files[1]
            && poly_semantic[0] == poly_semantic[1]
            && first.row_semantic_sha256 == second.row_semantic_sha256
            && first.points_raw_sha256 == second.points_raw_sha256
            && first.manifest.semantic_sha256 == second.manifest.semantic_sha256
            && first.quality == second.quality
            && first.writes == second.writes,
        "file_sha256_a": files[0],
        "file_sha256_b": files[1],
        "row_semantic_sha256_a": first.row_semantic_sha256,
        "row_semantic_sha256_b": second.row_semantic_sha256,
        "points_raw_sha256_a": first.points_raw_sha256,
        "points_raw_sha256_b": second.points_raw_sha256,
        "poly_mesh_semantic_sha256_a": poly_semantic[0],
        "poly_mesh_semantic_sha256_b": poly_semantic[1],
        "manifest_semantic_sha256_a": first.manifest.semantic_sha256,
        "manifest_semantic_sha256_b": second.manifest.semantic_sha256,
        "quality_equal": first.quality == second.quality,
        "writes_equal": first.writes == second.writes,
        "total_wall_s": [first.manifest.perf.total_wall_s, second.manifest.perf.total_wall_s],
    });
    crate::repeat_output::publish(output, &report)?;
    if report["identical"] != Value::Bool(true) {
        return Err("repeat outputs are not identical".into());
    }
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn inputs(edit: impl Fn(&mut Value)) -> Vec<InputHash> {
        let cases = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../cases/lsrr");
        let mut case: Value =
            serde_json::from_str(&fs::read_to_string(cases.join("s1.json")).unwrap()).unwrap();
        edit(&mut case);
        let spec: MeshSpec =
            serde_json::from_str(&fs::read_to_string(cases.join("s1-foam-3d.json")).unwrap())
                .unwrap();
        RowInputs::new(serde_json::to_vec_pretty(&case).unwrap(), spec)
            .unwrap()
            .input_hashes()
            .unwrap()
    }

    #[test]
    fn the_case_input_ignores_extraction_telemetry_and_follows_the_row() {
        let stored = inputs(|_| {});
        let reextracted = inputs(|case| {
            case["provenance"]["telemetry"] = json!({
                "python_ocp_extraction_wall_s": 99.0,
                "rust_surface_evaluation_us_per_point": 7.0,
                "evaluated_points": 1,
            });
        });
        assert_eq!(stored, reextracted);
        let moved = inputs(|case| {
            case["inlet_m"] = json!(case["inlet_m"].as_f64().unwrap() - 1e-4);
        });
        assert_ne!(stored[0].sha256, moved[0].sha256);
        assert_eq!(stored[1], moved[1]);
    }
}
