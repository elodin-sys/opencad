//! The `OH` section pipeline: `predict`, `mesh`, `check`, `write` and `repeat`, every stage a
//! perf span (ARCHITECTURE.md §6.3, §6.10).

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use opengrid_geom::SectionSource;
use opengrid_grid::SectionMesh;
use opengrid_grid::conventional::{
    D32Check, OhCounts, OhError, OhGrid, OhPlan, PassageLayout, assemble::section_mesh,
    initial_grid, plan_counts, plan_ring, plan_wall, resolve, solve_grid,
};
use opengrid_io::{
    BuildInfo, CgnsBase, HexMesh, InputCounts, InputHash, Manifest, PerfCollector, PolyMesh,
    SectionRecord, WriteRecord, write_bulk_sets, write_cgns, write_openfoam, write_section_su2,
};
use opengrid_quality::{
    QualityProfile, SectionQualityReport, audit_section, quality_summary, su2_quad_convexity,
};
use opengrid_topo::MeshSpec;
use serde::Serialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

pub type Error = Box<dyn std::error::Error>;

/// Every file the section writers produce, relative to the output directory.
pub const WRITTEN_FILES: [&str; 10] = [
    "constant/polyMesh/points",
    "constant/polyMesh/faces",
    "constant/polyMesh/owner",
    "constant/polyMesh/neighbour",
    "constant/polyMesh/boundary",
    "constant/polyMesh/cellZones",
    "mesh.su2",
    "config.cfg",
    "mesh.cgns",
    "mesh-blocks.cgns",
];

pub type SectionWriter = fn(&SectionMesh, &PolyMesh, &Path) -> Result<WriteRecord, Error>;

fn write_openfoam_files(
    _: &SectionMesh,
    poly: &PolyMesh,
    output: &Path,
) -> Result<WriteRecord, Error> {
    Ok(write_openfoam(
        poly,
        &Default::default(),
        output.join("constant/polyMesh"),
    )?)
}

fn write_su2_files(
    section: &SectionMesh,
    _: &PolyMesh,
    output: &Path,
) -> Result<WriteRecord, Error> {
    Ok(write_section_su2(
        section,
        output.join("mesh.su2"),
        output.join("config.cfg"),
    )?)
}

/// The unstructured quad zone (`mesh.cgns`) and the structured regions with their 1-to-1
/// interfaces (`mesh-blocks.cgns`), recorded as one write.
fn write_cgns_files(
    section: &SectionMesh,
    _: &PolyMesh,
    output: &Path,
) -> Result<WriteRecord, Error> {
    let mut record = write_cgns(
        &[CgnsBase::from_section("Base", section)?],
        output.join("mesh.cgns"),
    )?;
    let blocks = write_cgns(
        &[CgnsBase::from_section_blocks("Blocks", section)?],
        output.join("mesh-blocks.cgns"),
    )?;
    record.files.extend(blocks.files);
    record.file_bytes.extend(blocks.file_bytes);
    record.bytes += blocks.bytes;
    Ok(record)
}

/// (record key, telemetry stage, writer) for every section format.
pub const SECTION_WRITERS: [(&str, &str, SectionWriter); 3] = [
    ("openfoam", "write_openfoam", write_openfoam_files),
    ("su2", "write_su2", write_su2_files),
    ("cgns", "write_cgns", write_cgns_files),
];

/// Run each section writer as its own `write_*` stage with the bytes it wrote.
pub fn write_section_formats(
    collector: &PerfCollector,
    section: &SectionMesh,
    poly: &PolyMesh,
    output: &Path,
) -> Result<BTreeMap<String, WriteRecord>, Error> {
    let mut records = BTreeMap::new();
    for (key, stage_name, writer) in SECTION_WRITERS {
        let mut stage = collector.stage(stage_name, BTreeMap::new());
        let record = writer(section, poly, output)?;
        stage.add_work("bytes", record.bytes);
        records.insert(key.to_string(), record);
    }
    Ok(records)
}

/// The one-cell OpenFOAM view of a section (the single poly builder).
pub fn poly_view(section: &SectionMesh) -> Result<PolyMesh, Error> {
    Ok(HexMesh::from_section(section)?.poly_mesh()?.0)
}

fn work(unit: &str, count: usize) -> BTreeMap<String, u64> {
    BTreeMap::from([(unit.to_string(), count as u64)])
}

/// Refuse a prediction over the spec's cell budget, before any passage coordinate.
pub fn check_budget(spec: &MeshSpec, prediction: &OhCounts) -> Result<(), OhError> {
    if prediction.cells > spec.budget.max_cells {
        return Err(OhError::CellBudget {
            predicted: prediction.cells,
            budget: spec.budget.max_cells,
        });
    }
    Ok(())
}

/// Stages `normalize`, `wall`, `ring` and `plan`: everything known before the first passage
/// coordinate, with the D32 refusal, the throat check and the budget. `corner_grading`
/// overrides the template default (the development-set measurement of the grading rule).
pub fn plan_section(
    collector: &PerfCollector,
    source: &SectionSource,
    spec: &MeshSpec,
    corner_grading: Option<bool>,
) -> Result<(opengrid_grid::conventional::ResolvedSection, OhPlan), Error> {
    let resolved = {
        let _stage = collector.stage("normalize", BTreeMap::new());
        let mut resolved = resolve(source, spec)?;
        if let Some(grading) = corner_grading {
            resolved.params.corner_grading = grading;
        }
        resolved
    };
    let (section, law, params) = (&resolved.section, &resolved.law, &resolved.params);
    let wall = {
        let mut stage = collector.stage("wall", BTreeMap::new());
        let wall = plan_wall(section, law, params)?;
        stage.add_work("wall_nodes", wall.wall_nodes.points.len() as u64);
        wall
    };
    let ring = {
        let mut stage = collector.stage("ring", BTreeMap::new());
        let ring = plan_ring(section, &wall, params)?;
        stage.add_work("cells", (ring.ring.nodes * ring.ring.layers) as u64);
        ring
    };
    let counts = {
        let mut stage = collector.stage("plan", BTreeMap::new());
        let counts = plan_counts(section, &wall, &ring)?;
        check_budget(spec, &counts.prediction)?;
        stage.add_work("cells", counts.prediction.cells as u64);
        counts
    };
    if let Some(control) = params.wall_deviation {
        control.check_time(collector.elapsed_s())?;
    }
    Ok((resolved, OhPlan { wall, ring, counts }))
}

/// One section through the whole pipeline but the writers.
pub struct SectionRun {
    pub section: SectionMesh,
    pub grid: OhGrid,
    pub poly: PolyMesh,
    pub quality: SectionQualityReport,
}

/// Every pipeline stage of one section under `collector`; `fixture_id` labels the perf input.
pub fn run_section(
    collector: &mut PerfCollector,
    source: &SectionSource,
    spec: &MeshSpec,
    fixture_id: Option<String>,
    corner_grading: Option<bool>,
) -> Result<SectionRun, Error> {
    let (resolved, plan) = plan_section(collector, source, spec, corner_grading)?;
    let prediction = plan.counts.prediction;
    let input = |points: usize, faces: usize| InputCounts {
        fixture_id: fixture_id.clone(),
        blocks: 5,
        points: points as u64,
        cells: prediction.cells as u64,
        faces: faces as u64,
        span_planes: 1,
        refinement_millionths: (spec.refinement_factor * 1e6).round() as u64,
        passages: 1,
    };
    collector.set_input(input(prediction.points, 0));
    let initial = {
        let _stage = collector.stage("passage", work("cells", prediction.passage_cells));
        initial_grid(&resolved.section, &plan.wall, &plan.ring, &plan.counts)
    };
    let (grid, section) = {
        let mut stage = collector.stage("smooth_2d", BTreeMap::new());
        let grid = solve_grid(&resolved.section, &resolved.params, plan, initial)?;
        let section = section_mesh(&grid, &resolved, spec);
        let lay = grid.passage_initial.plan.layout;
        let nodes = (lay.i_max + 1) * lay.j_max;
        stage.add_work("node_sweeps", (nodes * grid.solve.iterations.max(1)) as u64);
        stage.set_iterations(grid.solve.iterations as u64);
        stage.set_residual_history_hash(grid.solve.history_sha256.clone());
        (grid, section)
    };
    {
        let _stage = collector.stage("audit_independent", work("cells", section.quads.len()));
        su2_quad_convexity(&section.points, &section.quads)?;
    }
    let (poly, quality) = {
        let _stage = collector.stage("audit_exact", work("cells", section.quads.len()));
        let poly = poly_view(&section)?;
        let quality = audit_section(&section, &poly, spec.profile)?;
        (poly, quality)
    };
    collector.set_input(input(poly.points.len(), poly.face_count()));
    if let Some(control) = resolved.params.wall_deviation {
        control.check_time(collector.elapsed_s())?;
    }
    Ok(SectionRun {
        section,
        grid,
        poly,
        quality,
    })
}

fn read_json<T: serde::de::DeserializeOwned>(path: &Path) -> Result<T, Error> {
    Ok(serde_json::from_str(&fs::read_to_string(path)?)?)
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

/// Case and spec from disk with the CLI's factor and profile overrides.
pub fn load_case_spec(
    case_path: &Path,
    spec_path: &Path,
    factor: Option<f64>,
    profile: Option<QualityProfile>,
) -> Result<(SectionSource, MeshSpec), Error> {
    let source = SectionSource::from_json(&fs::read_to_string(case_path)?)?;
    let mut spec: MeshSpec = read_json(spec_path)?;
    if let Some(factor) = factor {
        spec.refinement_factor = factor;
    }
    if let Some(profile) = profile {
        spec.profile = profile;
    }
    spec.validate()?;
    Ok((source, spec))
}

#[derive(Debug, Serialize)]
struct PredictOutput {
    spec: MeshSpec,
    profile: QualityProfile,
    prediction: OhCounts,
    layout: PassageLayout,
    ring_layers: usize,
    ring_thickness_m: f64,
    first_layer_m: f64,
    planned_max_wall_spacing_m: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    wall_deviation: Option<opengrid_grid::conventional::WallDeviationReport>,
    d32: Option<D32Check>,
    perf: opengrid_io::PerfRecord,
}

pub fn predict(
    case_path: &Path,
    spec_path: &Path,
    factor: Option<f64>,
    profile: Option<QualityProfile>,
    output: Option<&Path>,
) -> Result<Value, Error> {
    let (source, spec) = load_case_spec(case_path, spec_path, factor, profile)?;
    let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let (_, plan) = plan_section(&collector, &source, &spec, None)?;
    let value = serde_json::to_value(PredictOutput {
        profile: spec.profile,
        prediction: plan.counts.prediction,
        layout: plan.counts.passage.layout,
        ring_layers: plan.ring.ring_plan.layers,
        ring_thickness_m: plan.ring.ring_plan.thickness_m,
        first_layer_m: plan.wall.law.first_layer_m,
        planned_max_wall_spacing_m: plan.wall.planned_max_wall_spacing_m,
        wall_deviation: plan.wall.wall_deviation,
        d32: plan.wall.d32,
        perf: collector.finish(Some(spec.budget.wall_s)),
        spec,
    })?;
    if let Some(output) = output {
        write_json(output, &value)?;
    }
    Ok(value)
}

#[derive(Debug)]
pub struct PipelineResult {
    pub section: SectionMesh,
    pub quality: SectionQualityReport,
    pub manifest: Manifest,
    pub writes: BTreeMap<String, WriteRecord>,
}

fn file_input(role: &str, path: &Path, semantic: String) -> Result<InputHash, Error> {
    Ok(InputHash::of_bytes(role, &fs::read(path)?, Some(semantic)))
}

/// The section manifest of a finished run.
pub fn section_manifest(
    run: &SectionRun,
    spec: &MeshSpec,
    inputs: Vec<InputHash>,
    writes: &BTreeMap<String, WriteRecord>,
    output: &Path,
    perf: opengrid_io::PerfRecord,
) -> Result<Manifest, Error> {
    let quality = &run.quality;
    Ok(Manifest::of_section(SectionRecord {
        section: &run.section,
        poly: &run.poly,
        spec,
        inputs,
        verdict: quality_summary(
            spec.profile,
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
        perf,
    })?)
}

/// `mesh`: the full pipeline, its manifest, the native formats and the failed and noted sets
/// beside the manifest (bulk evidence), each when requested.
pub fn run_pipeline(
    case_path: &Path,
    spec_path: &Path,
    factor: Option<f64>,
    profile: Option<QualityProfile>,
    output: &Path,
    write_native_formats: bool,
    bulk_evidence: bool,
) -> Result<PipelineResult, Error> {
    let mut collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let (source, spec) = load_case_spec(case_path, spec_path, factor, profile)?;
    let fixture_id = format!("{}-oh-{:.2}", source.name(), spec.refinement_factor);
    let run = run_section(&mut collector, &source, &spec, Some(fixture_id), None)?;
    fs::create_dir_all(output)?;
    let writes = if write_native_formats {
        write_section_formats(&collector, &run.section, &run.poly, output)?
    } else {
        BTreeMap::new()
    };
    let perf = collector.finish(Some(spec.budget.wall_s));
    if spec.section.wall_deviation.is_some() && perf.budget_exhausted {
        return Err(OhError::Spec(format!(
            "wall-deviation section exceeded its wall-time budget of {} s including requested writers ({} s elapsed)",
            spec.budget.wall_s, perf.total_wall_s
        )).into());
    }
    let inputs = vec![
        file_input("case", case_path, source.semantic_sha256().to_string())?,
        file_input(
            "mesh_spec",
            spec_path,
            run.section.spec_semantic_sha256.clone(),
        )?,
    ];
    let mut manifest = section_manifest(&run, &spec, inputs, &writes, output, perf)?;
    if bulk_evidence {
        manifest.bulk_evidence = Some(write_bulk_sets(output, run.quality.label_sets())?);
    }
    write_json(&output.join("case.json"), &source)?;
    write_json(&output.join("mesh.json"), &run.section)?;
    write_json(&output.join("quality.json"), &run.quality)?;
    write_json(&output.join("manifest.json"), &manifest)?;
    Ok(PipelineResult {
        section: run.section,
        quality: run.quality,
        manifest,
        writes,
    })
}

fn mesh_path(path: &Path) -> PathBuf {
    if path.is_dir() {
        path.join("mesh.json")
    } else {
        path.to_path_buf()
    }
}

fn stored_section(path: &Path) -> Result<SectionMesh, Error> {
    let section: SectionMesh = read_json(&mesh_path(path))?;
    if !section.verify_semantic_hash() {
        return Err("section mesh semantic hash mismatch".into());
    }
    Ok(section)
}

/// `check` of a stored section `mesh.json` (or the directory holding it).
pub fn check(
    path: &Path,
    profile: Option<QualityProfile>,
    output: Option<&Path>,
) -> Result<Value, Error> {
    let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let section = {
        let _stage = collector.stage("normalize", BTreeMap::new());
        stored_section(path)?
    };
    let quality = {
        let _stage = collector.stage("audit_exact", work("cells", section.quads.len()));
        let poly = poly_view(&section)?;
        audit_section(&section, &poly, profile.unwrap_or(section.spec.profile))?
    };
    let value = json!({
        "quality": quality,
        "perf": collector.finish(Some(section.spec.budget.wall_s)),
    });
    if let Some(output) = output {
        write_json(output, &value)?;
    }
    Ok(value)
}

/// The one-cell-thick poly view of a stored section `mesh.json` (or the directory holding it).
pub fn stored_poly_view(path: &Path) -> Result<PolyMesh, Error> {
    poly_view(&stored_section(path)?)
}

pub fn write(path: &Path, output: &Path) -> Result<Value, Error> {
    let section = stored_section(path)?;
    let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let poly = poly_view(&section)?;
    let writes = write_section_formats(&collector, &section, &poly, output)?;
    let value = json!({
        "writes": writes,
        "perf": collector.finish(Some(section.spec.budget.wall_s)),
    });
    write_json(&output.join("write-report.json"), &value)?;
    Ok(value)
}

fn file_hashes(root: &Path) -> Result<BTreeMap<String, String>, Error> {
    let mut hashes = BTreeMap::new();
    for relative in ["mesh.json", "quality.json"]
        .into_iter()
        .chain(WRITTEN_FILES)
    {
        hashes.insert(
            relative.to_string(),
            opengrid_io::file_sha256(&root.join(relative))?.0,
        );
    }
    Ok(hashes)
}

fn tree_hash(root: &Path) -> Result<String, Error> {
    let mut digest = Sha256::new();
    for relative in ["mesh.json", "quality.json"]
        .into_iter()
        .chain(WRITTEN_FILES)
    {
        digest.update(relative.as_bytes());
        digest.update([0]);
        std::io::copy(&mut fs::File::open(root.join(relative))?, &mut digest)?;
    }
    Ok(hex::encode(digest.finalize()))
}

/// Two clean full pipelines with every writer; byte hashes of every written
/// file and the mesh, polyMesh and manifest semantic hashes must agree.
pub fn repeat(
    case_path: &Path,
    spec_path: &Path,
    factor: Option<f64>,
    profile: Option<QualityProfile>,
    output: &Path,
) -> Result<Value, Error> {
    crate::repeat_output::prepare(output)?;
    let runs = ["a", "b"]
        .into_iter()
        .map(|run| {
            run_pipeline(
                case_path,
                spec_path,
                factor,
                profile,
                &output.join(run),
                true,
                false,
            )
        })
        .collect::<Result<Vec<_>, _>>()?;
    let trees = ["a", "b"]
        .into_iter()
        .map(|run| tree_hash(&output.join(run)))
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
        "identical": trees[0] == trees[1]
            && files[0] == files[1]
            && poly_semantic[0] == poly_semantic[1]
            && first.section.semantic_sha256 == second.section.semantic_sha256
            && first.manifest.semantic_sha256 == second.manifest.semantic_sha256
            && first.quality == second.quality
            && first.writes == second.writes,
        "tree_sha256_a": trees[0],
        "tree_sha256_b": trees[1],
        "file_sha256_a": files[0],
        "file_sha256_b": files[1],
        "mesh_semantic_sha256_a": first.section.semantic_sha256,
        "mesh_semantic_sha256_b": second.section.semantic_sha256,
        "poly_mesh_semantic_sha256_a": poly_semantic[0],
        "poly_mesh_semantic_sha256_b": poly_semantic[1],
        "manifest_semantic_sha256_a": first.manifest.semantic_sha256,
        "manifest_semantic_sha256_b": second.manifest.semantic_sha256,
        "quality_equal": first.quality == second.quality,
        "writes_equal": first.writes == second.writes,
    });
    if report["identical"] != Value::Bool(true) {
        return Err("repeat outputs are not identical".into());
    }
    crate::repeat_output::publish(output, &report)?;
    Ok(report)
}

pub fn is_section_path(path: &Path) -> bool {
    path.is_file() && path.extension().and_then(|value| value.to_str()) == Some("json")
        || path.join("mesh.json").is_file()
}

#[cfg(test)]
mod tests {
    use opengrid_quality::QualityVerdict;

    use super::*;

    #[test]
    fn a_planar_loop_runs_the_section_pipeline_with_its_edges_in_the_manifest() {
        let fixture =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/ls-89-legacy-loop");
        let output = tempfile::tempdir().unwrap();
        let result = run_pipeline(
            &fixture.join("loop.json"),
            &fixture.join("mesh-spec.json"),
            None,
            None,
            output.path(),
            false,
            false,
        )
        .unwrap();
        assert_eq!(result.section.quads.len(), 20_434);
        assert_ne!(result.quality.verdict, QualityVerdict::Fail);
        let landmarks = result.manifest.landmarks.as_ref().unwrap();
        assert_eq!(landmarks.trailing_edge.vertex, Some(101));
        assert_eq!(result.section.source.landmarks.as_ref(), Some(landmarks));
        let stored: Manifest =
            serde_json::from_str(&fs::read_to_string(output.path().join("manifest.json")).unwrap())
                .unwrap();
        assert_eq!(stored.landmarks.as_ref(), Some(landmarks));
    }

    /// Bulk evidence round trip (NFR-5): every nonempty set of the report is a file beside the
    /// manifest whose labels re-hash to the index entry and to the report's record, and asking
    /// for the evidence leaves the manifest's seal as it is without.
    #[test]
    fn bulk_evidence_re_hashes_to_the_manifest_and_the_report() {
        let cases = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../cases/synthetic-cascade");
        let run = |directory: &Path, evidence: bool| {
            run_pipeline(
                &cases.join("case.json"),
                &cases.join("mesh-spec.json"),
                None,
                None,
                directory,
                false,
                evidence,
            )
            .unwrap()
        };
        let output = tempfile::tempdir().unwrap();
        let result = run(output.path(), true);
        let index = result.manifest.bulk_evidence.as_ref().unwrap();
        let quality = &result.quality;
        assert!(
            quality.exact_openfoam.failed_sets["underdeterminedCells"].count > 1000,
            "the su2 law fails the OpenFOAM determinant in the wall layers"
        );
        let sets = quality.label_sets();
        for (name, labels) in &sets {
            assert_eq!(index.contains_key(name), !labels.is_empty(), "{name}");
        }
        assert_eq!(
            index.len(),
            sets.iter().filter(|(_, labels)| !labels.is_empty()).count()
        );
        for (name, entry) in index {
            let (shape, labels, data_sha256) =
                opengrid_io::npy::read_npy_u64(&output.path().join(&entry.file)).unwrap();
            assert_eq!(shape, vec![entry.count], "{name}");
            assert!(labels.is_sorted(), "{name}");
            let labels: Vec<usize> = labels.into_iter().map(|label| label as usize).collect();
            assert_eq!(
                opengrid_quality::label_sha256(&labels),
                entry.sha256,
                "{name}"
            );
            assert_eq!(data_sha256, entry.sha256, "{name}");
        }
        for (name, record) in &quality.exact_openfoam.failed_sets {
            let key = format!("exact_openfoam.{name}");
            match index.get(&key) {
                Some(entry) => {
                    assert_eq!((entry.count, &entry.sha256), (record.count, &record.sha256))
                }
                None => assert_eq!(record.count, 0, "{name}"),
            }
        }
        for gate in quality.hard_gates.iter().chain(&quality.reported_gates) {
            if gate.failed > 0
                && let Some(sha256) = &gate.failed_sha256
            {
                assert!(
                    index.values().any(|entry| &entry.sha256 == sha256),
                    "{:?}",
                    gate.gate
                );
            }
        }
        let stored: Manifest =
            serde_json::from_str(&fs::read_to_string(output.path().join("manifest.json")).unwrap())
                .unwrap();
        assert_eq!(stored.bulk_evidence.as_ref(), Some(index));
        let plain = tempfile::tempdir().unwrap();
        let without = run(plain.path(), false);
        assert_eq!(
            without.manifest.semantic_sha256,
            result.manifest.semantic_sha256
        );
        assert!(without.manifest.bulk_evidence.is_none());
        assert!(!fs::read_dir(plain.path()).unwrap().any(|entry| {
            entry
                .unwrap()
                .file_name()
                .to_string_lossy()
                .starts_with("set-")
        }));
    }
}
