mod suite_lock;

use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, OpenOptions};
use std::hint::black_box;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use opengrid_geom::SectionSource;
use opengrid_grid::conventional::{
    OhPlan, assemble::section_mesh, initial_grid, plan_counts, plan_ring, plan_wall, resolve,
    solve_grid,
};
use opengrid_grid::machine::replicate as replicate_row;
use opengrid_io::{
    BuildInfo, HexMesh, InputCounts, MachineInfo, PerfCollector, PerfRecord, STAGE_HEAP_PEAK_RATE,
    STAGE_PEAK_RATE, STAGE_PEAK_RATES, StagePerf, peak_rss_mib, read_poly_mesh, stage_rates,
};
use opengrid_quality::{
    DEFAULT_TARGETS, QualityProfile, audit_poly_mesh, audit_section, su2_quad_convexity,
};
use opengrid_topo::MeshSpec;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use thiserror::Error;

/// Runtime capability in the producing process's BuildInfo, alongside its Cargo feature.
const D127_HEAP_PROBE: &str = "d127-rust-heap-probe-v1";

const NOISE_LIMIT: f64 = 0.05;
const WRITER_NOISE_LIMIT: f64 = 0.06;
const MESH_WRITER_STAGES: [&str; 3] = ["write_openfoam", "write_su2", "write_cgns"];
/// A stage's memory high-water (`STAGE_PEAK_RATE`) moves with page and allocator granularity
/// rather than with timing: a spread or change of at most this many MiB is neither noise nor a
/// regression (repeats of the suite's fixtures spread by up to 7.7 MiB).
const PEAK_FLOOR_MIB: f64 = 16.0;
/// A stage that runs for microseconds (`plan_machine` of a machine without sectors, 0.3 µs;
/// Stage 35's `assemble`, 31–38 µs) spreads with timer resolution and scheduling, not with
/// OpenGrid: a time rate whose stage wall spreads (MAD) by at most this many seconds is no noise
/// failure, at any repeat count, and one whose change adds at most this much wall over the
/// reference's is no regression. A stage of 1 ms at the 5 % limit spreads by this much.
const TIME_FLOOR_S: f64 = 50e-6;
/// The generation stage (TFI, AR-2) whose cost the synthetic ladder judges under D23: its time per
/// call follows T(N) = a + bN with a, b >= 0 within `SCALING_FIT_LIMIT`, its slope within
/// `SCALING_SLOPE_DRIFT_LIMIT` of the accepted baseline's; raw µs/cell flatness is a target note,
/// and a rate falling with refinement is no regression. The elliptic solve's sparse LU grows
/// faster than the cell count by design and is reported, not judged.
const SCALING_STAGE: &str = "passage";
const SCALING_FIT_LIMIT: f64 = 0.05;
const SCALING_SLOPE_DRIFT_LIMIT: f64 = 0.25;
const SCALING_FLATNESS_TARGET: f64 = 0.10;
const OVERHEAD_LIMIT: f64 = 0.01;
/// A `replicate` fixture's stages, `replicate_p01` … one per passage count.
const REPLICATE_STAGE_PREFIX: &str = "replicate_p";
/// `replicate` is judged from two passages up (§6.10): one passage's output pays a different
/// first-touch cost per copy, and the fixed per-call setup weighs most on it; it is recorded.
const REPLICATE_JUDGED_FROM: usize = 2;
/// `replicate`'s time per call follows T(p) = a + bp (a, b >= 0) within this at every judged
/// count p, as D38's law for TFI (a superlinear cost fails it).
const REPLICATE_FIT_LIMIT: f64 = 0.05;
/// M7's flatness: passages/s over the judged counts within this, (fastest − slowest) / slowest.
const REPLICATE_FLATNESS_LIMIT: f64 = 0.10;
const DEFAULT_PEAK_RSS_MIB: f64 = 8.0 * 1024.0;

/// Stages recorded but never judged (§6.10): the native oracle's container
/// wall measures the solver image, not OpenGrid.
const GATE_EXCLUDED_STAGES: [(&str, &str); 1] = [(
    "oracle_native",
    "container wall time of the pinned solver image; recorded, never gated (GUIDE §6.10)",
)];

fn gate_excluded(stage: &str) -> bool {
    GATE_EXCLUDED_STAGES.iter().any(|(name, _)| *name == stage)
}

#[derive(Debug, Error)]
pub enum BenchError {
    #[error("cannot read or write {path}: {source}")]
    Io {
        path: PathBuf,
        source: std::io::Error,
    },
    #[error("invalid TOML suite: {0}")]
    Toml(#[from] toml::de::Error),
    #[error("invalid JSON: {0}")]
    Json(#[from] serde_json::Error),
    #[error(transparent)]
    Mesh(#[from] opengrid_io::PolyMeshError),
    #[error(transparent)]
    Quality(#[from] opengrid_quality::QualityError),
    #[error("fixture {fixture}: {message}")]
    Fixture { fixture: String, message: String },
    #[error("--accept requires --order, --reason and --date")]
    MissingAcceptanceReason,
    #[error("benchmarks are judged only from release binaries")]
    ReleaseRequired,
    #[error("raw benchmark output already exists: {0}")]
    OutputExists(PathBuf),
    #[error("invalid {kind} {value:?}; use only ASCII letters, digits, '.', '_' or '-'")]
    InvalidIdentifier { kind: &'static str, value: String },
    #[error("benchmark child for {fixture} repeat {repeat} failed: {message}")]
    ChildFailed {
        fixture: String,
        repeat: usize,
        message: String,
    },
    #[error("attached and detached controls do not match: {0}")]
    DetachedMismatch(String),
    #[error("baseline history is invalid: {0}")]
    BaselineHistory(String),
    #[error("refusing baseline acceptance: {0}")]
    AcceptanceRefused(String),
}

fn io_error(path: &Path, source: std::io::Error) -> BenchError {
    BenchError::Io {
        path: path.to_path_buf(),
        source,
    }
}

fn read(path: &Path) -> Result<String, BenchError> {
    fs::read_to_string(path).map_err(|source| io_error(path, source))
}

fn read_bytes(path: &Path) -> Result<Vec<u8>, BenchError> {
    fs::read(path).map_err(|source| io_error(path, source))
}

fn write(path: &Path, contents: impl AsRef<[u8]>) -> Result<(), BenchError> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|source| io_error(parent, source))?;
    }
    fs::write(path, contents).map_err(|source| io_error(path, source))
}

fn write_new(path: &Path, contents: impl AsRef<[u8]>) -> Result<(), BenchError> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|source| io_error(parent, source))?;
    }
    let mut file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(path)
        .map_err(|source| {
            if source.kind() == std::io::ErrorKind::AlreadyExists {
                BenchError::OutputExists(path.to_path_buf())
            } else {
                io_error(path, source)
            }
        })?;
    file.write_all(contents.as_ref())
        .map_err(|source| io_error(path, source))
}

fn validate_identifier(kind: &'static str, value: &str) -> Result<(), BenchError> {
    if value.is_empty()
        || !value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-'))
    {
        Err(BenchError::InvalidIdentifier {
            kind,
            value: value.to_string(),
        })
    } else {
        Ok(())
    }
}

fn ensure_release() -> Result<(), BenchError> {
    if cfg!(debug_assertions) {
        Err(BenchError::ReleaseRequired)
    } else {
        Ok(())
    }
}

#[derive(Debug, Clone, Deserialize)]
struct Suite {
    schema_version: u32,
    fixture: Vec<Fixture>,
}

#[derive(Debug, Clone, Deserialize)]
struct Fixture {
    id: String,
    introduced: String,
    kind: String,
    path: PathBuf,
    operation: String,
    threads: usize,
    repeats: usize,
    budget_wall_s: f64,
    #[serde(default = "default_peak_rss_mib")]
    budget_peak_rss_mib: f64,
    #[serde(default)]
    expected_points: usize,
    #[serde(default)]
    expected_cells: usize,
    #[serde(default)]
    expected_faces: usize,
    #[serde(default)]
    expected_internal_faces: usize,
    #[serde(default)]
    expected_poly_mesh_sha256: String,
    #[serde(default)]
    case: Option<PathBuf>,
    #[serde(default)]
    spec: Option<PathBuf>,
    #[serde(default)]
    refinement_factor: Option<f64>,
    /// A `machine` or `replicate` fixture's machine in the machine development set (`path`);
    /// unset, `path` is a machine specification (JSON, cases relative to it).
    #[serde(default)]
    machine: Option<String>,
    /// A `replicate` fixture's row (its id in the machine).
    #[serde(default)]
    row: Option<String>,
    /// A `replicate` fixture's largest passage count (every count from 1 is timed); unset, the
    /// row's passages in the machine.
    #[serde(default)]
    passages: Option<usize>,
    /// Batch count of a stage too short to time alone (its work counts are multiplied too, so
    /// its rate is unchanged).
    #[serde(default)]
    stage_repeats: BTreeMap<String, usize>,
    /// Writes per writer stage (bytes and MB/s cover every write).
    #[serde(default = "default_write_repeats")]
    write_repeats: usize,
    /// Whether the detached run is a collector-overhead control; the Python binding always
    /// records its telemetry, and the development set aggregates per-mesh records.
    #[serde(default = "default_true")]
    detached_control: bool,
    notes: String,
}

fn default_peak_rss_mib() -> f64 {
    DEFAULT_PEAK_RSS_MIB
}

fn default_write_repeats() -> usize {
    1
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SampleStats {
    pub median: f64,
    pub mad: f64,
    pub relative_mad: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct StageStats {
    pub wall_s: SampleStats,
    pub peak_rss_mib: SampleStats,
    pub rates: BTreeMap<String, SampleStats>,
}

/// The bytes used to execute a benchmark child. Historical samples predate this field.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BenchmarkProducer {
    pub cli_sha256: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub python_extension_sha256: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BenchSample {
    #[serde(flatten)]
    pub perf: PerfRecord,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub producer: Option<BenchmarkProducer>,
}

impl std::ops::Deref for BenchSample {
    type Target = PerfRecord;
    fn deref(&self) -> &PerfRecord {
        &self.perf
    }
}

#[cfg(test)]
impl std::ops::DerefMut for BenchSample {
    fn deref_mut(&mut self) -> &mut PerfRecord {
        &mut self.perf
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FixtureRun {
    pub id: String,
    pub introduced: String,
    #[serde(default = "default_true")]
    pub detached_control: bool,
    pub budget_wall_s: f64,
    pub budget_peak_rss_mib: f64,
    pub peak_rss_mib: f64,
    pub notes: String,
    pub total_wall_s: SampleStats,
    pub stages: BTreeMap<String, StageStats>,
    pub samples: Vec<BenchSample>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BenchRun {
    pub schema_version: u32,
    pub created_unix_s: u64,
    pub order: String,
    pub run_id: String,
    pub suite: String,
    pub collector_attached: bool,
    /// The other half of the attached/detached pair whose children ran interleaved, repeat by
    /// repeat; absent on runs recorded as two separate suite passes.
    #[serde(default)]
    pub paired_run_id: Option<String>,
    pub fixtures: BTreeMap<String, FixtureRun>,
}

fn stats(values: &[f64]) -> SampleStats {
    let mut sorted = values.to_vec();
    sorted.sort_by(f64::total_cmp);
    let median = median_sorted(&sorted);
    let mut deviations = sorted
        .iter()
        .map(|value| (value - median).abs())
        .collect::<Vec<_>>();
    deviations.sort_by(f64::total_cmp);
    let mad = median_sorted(&deviations);
    SampleStats {
        median,
        mad,
        relative_mad: if median.abs() > f64::MIN_POSITIVE {
            mad / median.abs()
        } else {
            0.0
        },
    }
}

fn median_sorted(values: &[f64]) -> f64 {
    let middle = values.len() / 2;
    if values.len().is_multiple_of(2) {
        0.5 * (values[middle - 1] + values[middle])
    } else {
        values[middle]
    }
}

fn allocation_count() -> Option<u64> {
    crate::allocation_count()
}

fn record_detached_stage(
    stages: &mut Vec<StagePerf>,
    name: &str,
    started: Instant,
    work: BTreeMap<String, u64>,
    iterations: Option<u64>,
    residual_history_hash: Option<String>,
    allocations_before: Option<u64>,
) {
    let wall_s = started.elapsed().as_secs_f64();
    stages.push(StagePerf {
        name: name.to_string(),
        wall_s,
        peak_rss_mib: peak_rss_mib(),
        allocations: allocations_before
            .zip(allocation_count())
            .map(|(before, after)| after.saturating_sub(before)),
        iterations,
        residual_history_hash,
        rates: stage_rates(wall_s, &work),
        work,
    });
}

fn bench_build(fixture: &Fixture) -> BuildInfo {
    let mut features = Vec::new();
    if cfg!(feature = "bench") {
        features.push("bench".to_string());
        if opengrid_io::stage_peak_rate() == STAGE_HEAP_PEAK_RATE {
            features.push(D127_HEAP_PROBE.to_string());
        }
    }
    BuildInfo::current(fixture.threads, features)
}

/// Stages recorded through the collector, or as plain records in the detached control.
struct Stages {
    collector: Option<PerfCollector>,
    detached: Vec<StagePerf>,
}

/// A stage's value with the work, iterations and residual hash it measured.
struct Timed<T> {
    value: T,
    work: BTreeMap<String, u64>,
    iterations: Option<u64>,
    residual_history_hash: Option<String>,
}

impl<T> Timed<T> {
    fn new(value: T, work: BTreeMap<String, u64>) -> Self {
        Self {
            value,
            work,
            iterations: None,
            residual_history_hash: None,
        }
    }

    /// A stage run `count` times: its work covers every run and `iterations` holds the count.
    fn batched(value: T, work: BTreeMap<String, u64>, count: usize) -> Self {
        Self {
            iterations: (count > 1).then_some(count as u64),
            ..Self::new(value, work)
        }
    }
}

impl Stages {
    fn new(build: &BuildInfo, attached: bool) -> Self {
        Self {
            collector: attached.then(|| PerfCollector::new(build.clone(), InputCounts::default())),
            detached: Vec::new(),
        }
    }

    fn stage<T>(
        &mut self,
        name: &str,
        run: impl FnOnce() -> Result<Timed<T>, BenchError>,
    ) -> Result<T, BenchError> {
        let start = Instant::now();
        let before = allocation_count();
        let guard = self
            .collector
            .as_ref()
            .map(|collector| collector.stage(name, BTreeMap::new()));
        let timed = run()?;
        match guard {
            Some(mut guard) => {
                for (unit, count) in &timed.work {
                    guard.add_work(unit.clone(), *count);
                }
                if let Some(iterations) = timed.iterations {
                    guard.set_iterations(iterations);
                }
                if let Some(hash) = timed.residual_history_hash {
                    guard.set_residual_history_hash(hash);
                }
                if let (Some(before), Some(after)) = (before, allocation_count()) {
                    guard.set_allocations(after.saturating_sub(before));
                }
            }
            None => record_detached_stage(
                &mut self.detached,
                name,
                start,
                timed.work,
                timed.iterations,
                timed.residual_history_hash,
                before,
            ),
        }
        Ok(timed.value)
    }

    fn finish(
        self,
        build: BuildInfo,
        input: InputCounts,
        start: Instant,
        budget_wall_s: f64,
    ) -> PerfRecord {
        match self.collector {
            Some(mut collector) => {
                collector.set_input(input);
                collector.finish(Some(budget_wall_s))
            }
            None => {
                let total_wall_s = start.elapsed().as_secs_f64();
                PerfRecord {
                    process_id: std::process::id(),
                    machine: MachineInfo::detect(),
                    build,
                    input,
                    stages: self.detached,
                    total_wall_s,
                    budget_wall_s: Some(budget_wall_s),
                    budget_exhausted: total_wall_s > budget_wall_s,
                }
            }
        }
    }
}

fn fixture_failure(fixture: &Fixture, message: impl ToString) -> BenchError {
    BenchError::Fixture {
        fixture: fixture.id.clone(),
        message: message.to_string(),
    }
}

fn case_and_spec(root: &Path, fixture: &Fixture) -> Result<(SectionSource, MeshSpec), BenchError> {
    let (case, spec) = fixture
        .case
        .as_ref()
        .zip(fixture.spec.as_ref())
        .ok_or_else(|| fixture_failure(fixture, "a section fixture needs a case and a spec"))?;
    let source = SectionSource::from_json(&read(&root.join(case))?)
        .map_err(|error| fixture_failure(fixture, error))?;
    let mut spec: MeshSpec = serde_json::from_str(&read(&root.join(spec))?)?;
    spec.refinement_factor = fixture.refinement_factor.unwrap_or(spec.refinement_factor);
    spec.validate()
        .map_err(|error| fixture_failure(fixture, error))?;
    Ok((source, spec))
}

fn cells_work(count: usize, repeats: usize) -> BTreeMap<String, u64> {
    BTreeMap::from([("cells".to_string(), (count * repeats) as u64)])
}

/// An `OH` section through every pipeline stage and the two basic writers, the CLI's path.
fn execute_oh_fixture(
    root: &Path,
    fixture: &Fixture,
    collector_attached: bool,
) -> Result<PerfRecord, BenchError> {
    if fixture.operation != "pipeline" || fixture.threads != 1 {
        return Err(fixture_failure(
            fixture,
            "oh-section fixtures run the pipeline on one thread",
        ));
    }
    let fail = |error: &dyn std::fmt::Display| fixture_failure(fixture, error);
    let repeats = |stage: &str| {
        fixture
            .stage_repeats
            .get(stage)
            .copied()
            .unwrap_or(1)
            .max(1)
    };
    let build = bench_build(fixture);
    let start = Instant::now();
    let mut stages = Stages::new(&build, collector_attached);
    let (source, spec, resolved) = stages.stage("normalize", || {
        let (source, spec) = case_and_spec(root, fixture)?;
        let mut resolved = None;
        for _ in 0..repeats("normalize") {
            resolved = Some(black_box(resolve(&source, &spec).map_err(|e| fail(&e))?));
        }
        let resolved = resolved.expect("at least one repeat");
        Ok(Timed::new((source, spec, resolved), BTreeMap::new()))
    })?;
    black_box(&source);
    let (section, law, params) = (&resolved.section, &resolved.law, &resolved.params);
    let wall = stages.stage("wall", || {
        let count = repeats("wall");
        let mut wall = None;
        for _ in 0..count {
            wall = Some(black_box(
                plan_wall(section, law, params).map_err(|e| fail(&e))?,
            ));
        }
        let wall = wall.expect("at least one repeat");
        let nodes = wall.wall_nodes.points.len() * count;
        Ok(Timed::batched(
            wall,
            BTreeMap::from([("wall_nodes".to_string(), nodes as u64)]),
            count,
        ))
    })?;
    let ring = stages.stage("ring", || {
        let count = repeats("ring");
        let mut ring = None;
        for _ in 0..count {
            ring = Some(black_box(
                plan_ring(section, &wall, params).map_err(|e| fail(&e))?,
            ));
        }
        let ring = ring.expect("at least one repeat");
        let cells = ring.ring.nodes * ring.ring.layers;
        Ok(Timed::batched(ring, cells_work(cells, count), count))
    })?;
    let counts = stages.stage("plan", || {
        let count = repeats("plan");
        let mut counts = None;
        for _ in 0..count {
            counts = Some(black_box(
                plan_counts(section, &wall, &ring).map_err(|e| fail(&e))?,
            ));
        }
        let counts = counts.expect("at least one repeat");
        crate::section::check_budget(&spec, &counts.prediction).map_err(|e| fail(&e))?;
        let work = cells_work(counts.prediction.cells, count);
        Ok(Timed::batched(counts, work, count))
    })?;
    let prediction = counts.prediction;
    if fixture.expected_cells != 0 && prediction.cells != fixture.expected_cells {
        return Err(fixture_failure(
            fixture,
            format!(
                "predicted {} cells, expected {}",
                prediction.cells, fixture.expected_cells
            ),
        ));
    }
    let initial = stages.stage("passage", || {
        let count = repeats("passage");
        let mut initial = None;
        for _ in 0..count {
            initial = Some(black_box(initial_grid(section, &wall, &ring, &counts)));
        }
        let initial = initial.expect("at least one repeat");
        Ok(Timed::batched(
            initial,
            cells_work(prediction.passage_cells, count),
            count,
        ))
    })?;
    let mesh = stages.stage("smooth_2d", || {
        let plan = OhPlan { wall, ring, counts };
        let grid = solve_grid(section, params, plan, initial).map_err(|e| fail(&e))?;
        let mesh = section_mesh(&grid, &resolved, &spec);
        let lay = grid.passage_initial.plan.layout;
        let nodes = (lay.i_max + 1) * lay.j_max;
        Ok(Timed {
            value: mesh,
            work: BTreeMap::from([(
                "node_sweeps".to_string(),
                (nodes * grid.solve.iterations.max(1)) as u64,
            )]),
            iterations: Some(grid.solve.iterations as u64),
            residual_history_hash: Some(grid.solve.history_sha256.clone()),
        })
    })?;
    stages.stage("audit_independent", || {
        let count = repeats("audit_independent");
        for _ in 0..count {
            let audit = su2_quad_convexity(&mesh.points, &mesh.quads)?;
            if !audit.nonpositive.is_empty() {
                return Err(fixture_failure(fixture, "generated non-convex quads"));
            }
            black_box(audit);
        }
        Ok(Timed::batched(
            (),
            cells_work(mesh.quads.len(), count),
            count,
        ))
    })?;
    let poly = stages.stage("audit_exact", || {
        let (poly, _) = HexMesh::from_section(&mesh)
            .and_then(|hex| hex.poly_mesh())
            .map_err(|e| fail(&e))?;
        black_box(audit_section(&mesh, &poly, spec.profile)?);
        Ok(Timed::new(poly, cells_work(mesh.quads.len(), 1)))
    })?;
    // The section fixtures keep their two basic writers; the writer fixture carries CGNS.
    let output = tempfile::tempdir().map_err(|source| io_error(Path::new("<tempdir>"), source))?;
    run_writers(
        fixture,
        &crate::section::SECTION_WRITERS[..2],
        &mut stages,
        &mesh,
        &poly,
        output.path(),
        fixture.write_repeats.max(1),
    )?;
    let input = InputCounts {
        fixture_id: Some(fixture.id.clone()),
        blocks: mesh.blocks.len() as u64,
        points: poly.points.len() as u64,
        cells: poly.cell_count() as u64,
        faces: poly.face_count() as u64,
        span_planes: 1,
        refinement_millionths: (spec.refinement_factor * 1e6).round() as u64,
        passages: 1,
    };
    Ok(stages.finish(build, input, start, fixture.budget_wall_s))
}

/// Each writer as its own stage, `repeats` writes each, with the bytes
/// written as the stage's work (MB/s).
fn run_writers(
    fixture: &Fixture,
    writers: &[(&str, &str, crate::section::SectionWriter)],
    stages: &mut Stages,
    mesh: &opengrid_grid::SectionMesh,
    poly: &opengrid_io::PolyMesh,
    output: &Path,
    repeats: usize,
) -> Result<(), BenchError> {
    for (_, stage_name, writer) in writers.iter().copied() {
        stages.stage(stage_name, || {
            let mut bytes = 0;
            for _ in 0..repeats {
                bytes += black_box(
                    writer(mesh, poly, output).map_err(|error| fixture_failure(fixture, error))?,
                )
                .bytes;
            }
            Ok(Timed {
                value: (),
                work: BTreeMap::from([("bytes".to_string(), bytes)]),
                iterations: Some(repeats as u64),
                residual_history_hash: None,
            })
        })?;
    }
    Ok(())
}

/// The writer fixture: the section is generated before the collector starts, so the record
/// holds only the writers.
fn execute_writer_fixture(
    root: &Path,
    fixture: &Fixture,
    collector_attached: bool,
) -> Result<PerfRecord, BenchError> {
    if fixture.operation != "write" || fixture.threads != 1 || fixture.write_repeats == 0 {
        return Err(fixture_failure(
            fixture,
            "writer fixtures require write/one thread/write_repeats >= 1",
        ));
    }
    let (source, spec) = case_and_spec(root, fixture)?;
    let mut scratch = PerfCollector::new(bench_build(fixture), InputCounts::default());
    let run = crate::section::run_section(&mut scratch, &source, &spec, None, None)
        .map_err(|error| fixture_failure(fixture, error))?;
    if fixture.expected_cells != 0 && run.section.quads.len() != fixture.expected_cells {
        return Err(fixture_failure(
            fixture,
            format!(
                "generated {} cells, expected {}",
                run.section.quads.len(),
                fixture.expected_cells
            ),
        ));
    }
    let build = bench_build(fixture);
    let input = InputCounts {
        fixture_id: Some(fixture.id.clone()),
        blocks: run.section.blocks.len() as u64,
        points: run.poly.points.len() as u64,
        cells: run.poly.cell_count() as u64,
        faces: run.poly.face_count() as u64,
        span_planes: 1,
        refinement_millionths: (spec.refinement_factor * 1e6).round() as u64,
        passages: 1,
    };
    let output = tempfile::tempdir().map_err(|source| io_error(Path::new("<tempdir>"), source))?;
    let start = Instant::now();
    let mut stages = Stages::new(&build, collector_attached);
    run_writers(
        fixture,
        &crate::section::SECTION_WRITERS,
        &mut stages,
        &run.section,
        &run.poly,
        output.path(),
        fixture.write_repeats,
    )?;
    Ok(stages.finish(build, input, start, fixture.budget_wall_s))
}

/// Stages of the Python record whose rates are judged. A single call of a sub-millisecond planning
/// stage is below the timer's resolution across fresh interpreters; the CLI fixture judges those
/// stages batched, and here they keep their wall time without a rate.
const PYTHON_JUDGED_STAGES: [&str; 2] = ["smooth_2d", "audit_exact"];

/// The LS-89 section through `opengrid.mesh_section`: case and spec JSON, the factor, the record
/// path.
const SECTION_SCRIPT: &str = "import json, sys\n\
    import opengrid\n\
    case, spec, factor, out = sys.argv[1:5]\n\
    spec = json.loads(open(spec).read())\n\
    spec['refinement_factor'] = float(factor)\n\
    mesh = opengrid.mesh_section(open(case).read(), json.dumps(spec))\n\
    open(out, 'w').write(json.dumps(json.loads(mesh.metadata_json())['perf']))\n";

/// A cut loop through `opengrid.mesh_cascade` as the DS-1 adapter calls it: the sealed loop (for
/// its name and provenance), the adapter's inputs (the cut loop file, unit, stations, pitch, legacy
/// spacing and profile), the OpenGrid factor (level `1 / factor`), the record path.
const CASCADE_SCRIPT: &str = "import json, os, sys\n\
    import numpy as np\n\
    import opengrid\n\
    case, inputs, factor, out = sys.argv[1:5]\n\
    case, given = json.loads(open(case).read()), json.loads(open(inputs).read())\n\
    p = case['provenance']\n\
    plane = [given['plane_origin'], *(list(p['section_plane'][k].values()) for k in ('normal', 'axial', 'pitchwise'))]\n\
    loop = np.load(os.path.join(os.path.dirname(inputs), given['loop']))\n\
    mesh = opengrid.mesh_cascade(loop, given['unit'], given['inlet'], given['outlet'], given['pitch'], tuple(given['spacing']), 1.0 / float(factor), given['profile'], name=case['name'], sources=[(s['path'], s['sha256'], s['role']) for s in p['sources']], plane=tuple(plane), authority=p['authority'], extractor=p['extractor'])\n\
    open(out, 'w').write(json.dumps(json.loads(mesh.manifest_json())['perf']))\n";

// Keep the loaded extension open across the measurement, then hash it after the native clocks stop.
const PYTHON_OPEN_PRODUCER: &str =
    "from opengrid import _opengrid\nextension = open(_opengrid.__file__, 'rb')";
const PYTHON_PRODUCER: &str = r#"
import hashlib
with extension:
    digest = hashlib.sha256()
    for block in iter(lambda: extension.read(1 << 20), b''):
        digest.update(block)
with open(sys.argv[5], 'w') as receipt:
    receipt.write(digest.hexdigest())
"#;

/// A section through the Python binding in a fresh interpreter (`oh-python`: `mesh_section`;
/// `cascade-python`: `mesh_cascade`): the record is the one the binding returns (its
/// `py_boundary` stage included).
fn execute_python_fixture(
    root: &Path,
    fixture: &Fixture,
    script: &str,
) -> Result<(PerfRecord, String), BenchError> {
    if fixture.operation != "python" {
        return Err(fixture_failure(
            fixture,
            "Python fixtures run the Python binding",
        ));
    }
    let python = std::env::var_os("OPENGRID_PYTHON")
        .map(PathBuf::from)
        .unwrap_or_else(|| root.join("../.venv/bin/python"));
    let (case, spec) = fixture
        .case
        .as_ref()
        .zip(fixture.spec.as_ref())
        .ok_or_else(|| fixture_failure(fixture, "a Python fixture needs a case and a spec"))?;
    let output = tempfile::tempdir().map_err(|source| io_error(Path::new("<tempdir>"), source))?;
    let record_path = output.path().join("perf.json");
    let producer_path = output.path().join("extension.sha256");
    let factor = fixture.refinement_factor.unwrap_or(1.0);
    let status = Command::new(&python)
        .arg("-c")
        .arg(format!(
            "{PYTHON_OPEN_PRODUCER}\n{script}\n{PYTHON_PRODUCER}"
        ))
        .arg(root.join(case))
        .arg(root.join(spec))
        .arg(factor.to_string())
        .arg(&record_path)
        .arg(&producer_path)
        .output()
        .map_err(|source| io_error(&python, source))?;
    if !status.status.success() {
        return Err(fixture_failure(
            fixture,
            String::from_utf8_lossy(&status.stderr).trim().to_string(),
        ));
    }
    let mut record: PerfRecord = serde_json::from_str(&read(&record_path)?)?;
    if fixture.expected_cells != 0 && record.input.cells != fixture.expected_cells as u64 {
        return Err(fixture_failure(
            fixture,
            format!(
                "generated {} cells, expected {}",
                record.input.cells, fixture.expected_cells
            ),
        ));
    }
    for stage in &mut record.stages {
        if !PYTHON_JUDGED_STAGES.contains(&stage.name.as_str()) {
            stage.rates.clear();
        }
    }
    record.input.fixture_id = Some(fixture.id.clone());
    record.budget_wall_s = Some(fixture.budget_wall_s);
    record.budget_exhausted = record.total_wall_s > fixture.budget_wall_s;
    let digest = read(&producer_path)?;
    if !valid_digest(&digest) {
        return Err(fixture_failure(fixture, "missing Python extension digest"));
    }
    Ok((record, digest))
}

/// The development set at factor 1, both configurations: every mesh through the pipeline (no
/// writers), its stages summed by name. Its stages carry no memory high-water: in one process
/// meshing all 32, a stage's high-water is set by what the earlier meshes left in the allocator
/// (117.8–160.2 MiB across fresh processes on an idle machine, order 049), not by the stage; the
/// process peak still meets the fixture's memory budget, and the single-mesh fixtures judge the
/// stages' memory.
fn execute_devset_fixture(
    root: &Path,
    fixture: &Fixture,
    collector_attached: bool,
) -> Result<PerfRecord, BenchError> {
    let devset = crate::devset::Devset::load(&root.join(&fixture.path))
        .map_err(|error| fixture_failure(fixture, error))?;
    let build = bench_build(fixture);
    let start = Instant::now();
    let collector =
        collector_attached.then(|| PerfCollector::new(build.clone(), InputCounts::default()));
    let mut totals = BTreeMap::<String, StagePerf>::new();
    let (mut cells, mut points, mut meshes) = (0_u64, 0_u64, 0_u64);
    for entry in &devset.section {
        let loaded = crate::devset::load_entry(root, entry)
            .map_err(|error| fixture_failure(fixture, error))?;
        for configuration in &devset.configuration {
            let spec = crate::devset::spec(&devset, &loaded, configuration, 1.0);
            let mut scratch = PerfCollector::new(build.clone(), InputCounts::default());
            let run = crate::section::run_section(&mut scratch, &loaded.source, &spec, None, None)
                .map_err(|error| fixture_failure(fixture, format!("{}: {error}", entry.id)))?;
            cells += run.section.quads.len() as u64;
            points += run.section.points.len() as u64;
            meshes += 1;
            for stage in scratch.finish(None).stages {
                let total = totals
                    .entry(stage.name.clone())
                    .or_insert_with(|| StagePerf {
                        name: stage.name.clone(),
                        wall_s: 0.0,
                        peak_rss_mib: 0.0,
                        allocations: None,
                        iterations: None,
                        residual_history_hash: None,
                        work: BTreeMap::new(),
                        rates: BTreeMap::new(),
                    });
                total.wall_s += stage.wall_s;
                total.peak_rss_mib = total.peak_rss_mib.max(stage.peak_rss_mib);
                if let Some(iterations) = stage.iterations {
                    *total.iterations.get_or_insert(0) += iterations;
                }
                for (unit, count) in stage.work {
                    *total.work.entry(unit).or_default() += count;
                }
            }
        }
    }
    if fixture.expected_cells != 0 && cells != fixture.expected_cells as u64 {
        return Err(fixture_failure(
            fixture,
            format!(
                "generated {cells} cells, expected {}",
                fixture.expected_cells
            ),
        ));
    }
    let stages = totals
        .into_values()
        .map(|mut stage| {
            stage.rates = stage_rates(stage.wall_s, &stage.work);
            stage
        })
        .collect::<Vec<_>>();
    let input = InputCounts {
        fixture_id: Some(fixture.id.clone()),
        blocks: 5 * meshes,
        points,
        cells,
        faces: 0,
        span_planes: 1,
        refinement_millionths: 1_000_000,
        passages: meshes,
    };
    Ok(match collector {
        Some(mut collector) => {
            for stage in stages {
                collector.record_external_stage(stage);
            }
            collector.set_input(input);
            collector.finish(Some(fixture.budget_wall_s))
        }
        None => {
            let total_wall_s = start.elapsed().as_secs_f64();
            PerfRecord {
                process_id: std::process::id(),
                machine: MachineInfo::detect(),
                build,
                input,
                stages,
                total_wall_s,
                budget_wall_s: Some(fixture.budget_wall_s),
                budget_exhausted: total_wall_s > fixture.budget_wall_s,
            }
        }
    })
}

/// Stages of the stacked-row fixture whose rates are judged. At factor ½ the section cuts, span
/// planning, TFI, stacking, the sliver test, the record's hashes and the independent checks take
/// 3–50 ms each, below the timer's resolution across fresh processes; they keep their wall time
/// without a rate (the development set's ladders report them at factors 1 to 1.5625).
const STACK_JUDGED_STAGES: [&str; 9] = [
    "plan_3d_layout",
    "plan_3d_probes",
    "plan_3d_first_layer",
    "smooth_2d",
    "audit_fidelity",
    "audit_exact",
    "write_openfoam",
    "write_su2",
    "write_cgns",
];

/// The stages a `machine` fixture judges: the rows' (summed by name) and the machine's own, the
/// interface build among them.
const MACHINE_JUDGED_STAGES: [&str; 13] = [
    "plan_3d_layout",
    "plan_3d_probes",
    "plan_3d_first_layer",
    "smooth_2d",
    "audit_fidelity",
    "audit_exact",
    "plan_machine",
    "replicate",
    "interface",
    "assemble",
    "audit_machine",
    "write_openfoam",
    "write_su2",
];

/// A machine fixture's inputs: the machine `machine` of the machine development set at `path` at
/// the fixture's factor (else the machine's first level), or the machine specification at `path`
/// (its cases relative to it) at the fixture's factor (else its rows' own).
fn machine_inputs(
    root: &Path,
    fixture: &Fixture,
) -> Result<opengrid_quality::machine::MachineInputs, BenchError> {
    let fail = |error: &dyn std::fmt::Display| fixture_failure(fixture, error);
    let path = root.join(&fixture.path);
    let Some(id) = fixture.machine.as_deref() else {
        return opengrid_quality::machine::MachineInputs::load(&path, fixture.refinement_factor)
            .map_err(|e| fail(&e));
    };
    let set = crate::machine::DevsetMachines::load(&path).map_err(|e| fail(&e))?;
    let machine = set
        .machine
        .iter()
        .find(|machine| machine.id == id)
        .ok_or_else(|| fixture_failure(fixture, format!("no machine {id}")))?;
    let factor = fixture.refinement_factor.unwrap_or(machine.factors[0]);
    let spec = set.spec(root, machine, factor).map_err(|e| fail(&e))?;
    opengrid_quality::machine::MachineInputs::new(spec, root, None).map_err(|e| fail(&e))
}

/// A machine of the machine development set (`path`, `machine`) or a machine specification
/// (`path`) at the fixture's factor through the machine pipeline and its writer (`opengrid
/// devset-machine` without the oracle). Its stages time themselves, so the record is the same with
/// the collector attached or not.
fn execute_machine_fixture(root: &Path, fixture: &Fixture) -> Result<PerfRecord, BenchError> {
    if fixture.operation != "pipeline" || fixture.threads != 1 {
        return Err(fixture_failure(
            fixture,
            "machine fixtures run the pipeline on one thread",
        ));
    }
    let fail = |error: &dyn std::fmt::Display| fixture_failure(fixture, error);
    let collector = PerfCollector::new(bench_build(fixture), InputCounts::default());
    let mut log = opengrid_io::StageLog::default();
    let inputs = log.time(
        "normalize",
        || machine_inputs(root, fixture),
        |_| Vec::new(),
    )?;
    log.into_collector(&collector);
    let factor = inputs.spec.rows[0].spec.refinement_factor;
    let output = tempfile::tempdir().map_err(|source| io_error(Path::new("<tempdir>"), source))?;
    let options = opengrid_quality::machine::MachineOptions {
        output: Some(output.path().to_path_buf()),
        arrays: false,
        stream: None,
    };
    let run = opengrid_quality::machine::mesh_machine(&inputs, &options, &collector)
        .map_err(|e| fail(&e))?;
    if fixture.expected_cells != 0 && run.record.cells != fixture.expected_cells {
        return Err(fixture_failure(
            fixture,
            format!(
                "built {} cells, expected {}",
                run.record.cells, fixture.expected_cells
            ),
        ));
    }
    let mut record = collector.finish(Some(fixture.budget_wall_s));
    record.input = InputCounts {
        fixture_id: Some(fixture.id.clone()),
        blocks: 2 * run.record.rows.len() as u64,
        points: run.record.points as u64,
        cells: run.record.cells as u64,
        faces: run
            .record
            .composed
            .iter()
            .map(|audit| audit.faces as u64)
            .sum(),
        span_planes: run.record.rows.iter().map(|row| row.spans as u64).sum(),
        refinement_millionths: (factor * 1e6).round() as u64,
        passages: run
            .record
            .rows
            .iter()
            .map(|row| row.replicate.passages as u64)
            .sum(),
    };
    for stage in &mut record.stages {
        if !MACHINE_JUDGED_STAGES.contains(&stage.name.as_str()) {
            stage.rates.clear();
        }
    }
    Ok(record)
}

/// A `replicate` fixture's stage at `passages` copies.
fn replicate_stage(passages: usize) -> String {
    format!("{REPLICATE_STAGE_PREFIX}{passages:02}")
}

/// One machine row (`path`, `machine`, `row`) built as the machine builds it, then `replicate` at
/// every passage count from 1 to `passages`, each count its own stage (`replicate_pNN`) batched to
/// at least `passages` copies: the samples of M7's linearity check. Each call is timed alone and
/// its copy freed outside the timer, after one untimed call at every count, so no timed call is
/// the first of its size (a first call maps the allocator's new regions, up to 75 % slower per
/// passage; in a fresh process the first replication instead lands in pages the input parse
/// freed and runs about 13 % faster at one passage); the counts take turns, call by call, so drift
/// during the loop falls on all of them. The calls share one
/// memory interval, so the stages carry no `peak_mib` rate (the record's peak is the fixture's).
fn execute_replicate_fixture(root: &Path, fixture: &Fixture) -> Result<PerfRecord, BenchError> {
    if fixture.operation != "pipeline" || fixture.threads != 1 {
        return Err(fixture_failure(
            fixture,
            "replicate fixtures run the pipeline on one thread",
        ));
    }
    let fail = |error: &dyn std::fmt::Display| fixture_failure(fixture, error);
    let id = fixture
        .row
        .as_deref()
        .ok_or_else(|| fixture_failure(fixture, "a replicate fixture names its row"))?;
    let collector = PerfCollector::new(bench_build(fixture), InputCounts::default());
    let mut log = opengrid_io::StageLog::default();
    let inputs = log.time(
        "normalize",
        || machine_inputs(root, fixture),
        |_| Vec::new(),
    )?;
    let k = inputs
        .spec
        .rows
        .iter()
        .position(|row| row.id.as_deref() == Some(id))
        .ok_or_else(|| fixture_failure(fixture, format!("no row {id}")))?;
    let mut row_log = opengrid_io::StageLog::default();
    let row = log
        .time(
            "build_row",
            || opengrid_quality::machine::machine_row(&inputs, k, &mut row_log),
            |row| vec![("cells", row.cells.len())],
        )
        .map_err(|e| fail(&e))?;
    if fixture.expected_cells != 0 && row.cells.len() != fixture.expected_cells {
        return Err(fixture_failure(
            fixture,
            format!(
                "built {} cells per passage, expected {}",
                row.cells.len(),
                fixture.expected_cells
            ),
        ));
    }
    let top = fixture
        .passages
        .unwrap_or(inputs.spec.rows[k].passages as usize);
    if !(1..=row.blade_count as usize).contains(&top) {
        return Err(fixture_failure(
            fixture,
            format!("1 to {} passages, got {top}", row.blade_count),
        ));
    }
    for passages in 1..=top {
        drop(black_box(replicate_row(&row, passages, 0)));
    }
    let calls = |passages: usize| top.div_ceil(passages);
    let mut timed = vec![(0.0, 0); top + 1];
    for round in 0..top {
        for passages in (1..=top).filter(|passages| round < calls(*passages)) {
            let started = Instant::now();
            let replicated = black_box(replicate_row(&row, passages, 0));
            timed[passages].0 += started.elapsed().as_secs_f64();
            timed[passages].1 += replicated.cells.len();
            drop(replicated);
        }
    }
    for (passages, (wall_s, cells)) in timed.into_iter().enumerate().skip(1) {
        let calls = calls(passages);
        log.record_work(
            &replicate_stage(passages),
            wall_s,
            &[("passages", passages * calls), ("cells", cells)],
            (calls > 1).then_some(calls as u64),
        );
    }
    log.into_collector(&collector);
    let mut record = collector.finish(Some(fixture.budget_wall_s));
    record.input = InputCounts {
        fixture_id: Some(fixture.id.clone()),
        cells: row.cells.len() as u64,
        points: row.points.len() as u64,
        span_planes: row.counts.spans as u64,
        refinement_millionths: (inputs.spec.rows[k].spec.refinement_factor * 1e6).round() as u64,
        passages: top as u64,
        ..InputCounts::default()
    };
    for stage in &mut record.stages {
        if stage.name.starts_with(REPLICATE_STAGE_PREFIX) {
            for key in STAGE_PEAK_RATES {
                stage.rates.remove(key);
            }
        } else {
            stage.rates.clear();
        }
    }
    Ok(record)
}

/// A stacked row through the 3-D pipeline and its three writers (the CLI's `mesh
/// --write-formats`). Its stages time themselves inside the library, so the record is the same
/// with the collector attached or not (`detached_control = false`).
fn execute_stack_fixture(root: &Path, fixture: &Fixture) -> Result<PerfRecord, BenchError> {
    if fixture.operation != "pipeline" || fixture.threads != 1 {
        return Err(fixture_failure(
            fixture,
            "stack-3d fixtures run the pipeline on one thread",
        ));
    }
    let fail = |error: &dyn std::fmt::Display| fixture_failure(fixture, error);
    let (case, spec) = fixture
        .case
        .as_ref()
        .zip(fixture.spec.as_ref())
        .ok_or_else(|| fixture_failure(fixture, "a stack-3d fixture needs a case and a spec"))?;
    let collector = PerfCollector::new(bench_build(fixture), InputCounts::default());
    let mut log = opengrid_io::StageLog::default();
    let inputs = log
        .time(
            "normalize",
            || -> Result<crate::row::RowInputs, crate::row::Error> {
                let mut spec: MeshSpec = serde_json::from_str(&read(&root.join(spec))?)?;
                spec.refinement_factor =
                    fixture.refinement_factor.unwrap_or(spec.refinement_factor);
                crate::row::RowInputs::new(read_bytes(&root.join(case))?, spec)
            },
            |_| Vec::new(),
        )
        .map_err(|e| fail(&e))?;
    log.into_collector(&collector);
    let run = match crate::row::run_row(&inputs, &collector).map_err(|e| fail(&e))? {
        crate::row::RowOutcome::Meshed(run) => *run,
        crate::row::RowOutcome::Refused(record) => return Err(fail(&record.message)),
    };
    if fixture.expected_cells != 0 && run.row().counts.cells != fixture.expected_cells {
        return Err(fixture_failure(
            fixture,
            format!(
                "built {} cells, expected {}",
                run.row().counts.cells,
                fixture.expected_cells
            ),
        ));
    }
    let output = tempfile::tempdir().map_err(|source| io_error(Path::new("<tempdir>"), source))?;
    let mut log = opengrid_io::StageLog::default();
    crate::row::write_formats(&run.audited, output.path(), &mut log).map_err(|e| fail(&e))?;
    log.into_collector(&collector);
    let input = crate::row::input_counts(Some(fixture.id.clone()), &run);
    let mut record = collector.finish(Some(fixture.budget_wall_s));
    record.input = input;
    for stage in &mut record.stages {
        if !STACK_JUDGED_STAGES.contains(&stage.name.as_str()) {
            stage.rates.clear();
        }
    }
    Ok(record)
}

fn execute_fixture(
    root: &Path,
    fixture: &Fixture,
    collector_attached: bool,
) -> Result<PerfRecord, BenchError> {
    match fixture.kind.as_str() {
        "stack-3d" => return execute_stack_fixture(root, fixture),
        "machine" => return execute_machine_fixture(root, fixture),
        "replicate" => return execute_replicate_fixture(root, fixture),
        "oh-section" => return execute_oh_fixture(root, fixture, collector_attached),
        "writers" => return execute_writer_fixture(root, fixture, collector_attached),
        "devset" => return execute_devset_fixture(root, fixture, collector_attached),
        _ => {}
    }
    if fixture.kind != "openfoam-poly-mesh" || fixture.operation != "quality" {
        return Err(BenchError::Fixture {
            fixture: fixture.id.clone(),
            message: format!(
                "M1 supports only openfoam-poly-mesh/quality, got {}/{}",
                fixture.kind, fixture.operation
            ),
        });
    }
    if fixture.threads != 1 {
        return Err(BenchError::Fixture {
            fixture: fixture.id.clone(),
            message: "the gated M1 fixture must use one thread".to_string(),
        });
    }
    let input = InputCounts {
        fixture_id: Some(fixture.id.clone()),
        points: fixture.expected_points as u64,
        cells: fixture.expected_cells as u64,
        faces: fixture.expected_faces as u64,
        passages: 1,
        refinement_millionths: 1_000_000,
        ..InputCounts::default()
    };
    let build = bench_build(fixture);
    let mut collector =
        collector_attached.then(|| PerfCollector::new(build.clone(), input.clone()));
    let total_start = Instant::now();
    let mut detached_stages = Vec::new();
    let poly_mesh = root.join(&fixture.path);
    let mesh = {
        let before = allocation_count();
        let mut work = BTreeMap::new();
        work.insert("faces".to_string(), fixture.expected_faces as u64);
        let start = Instant::now();
        let mut stage = collector
            .as_ref()
            .map(|collector| collector.stage("read_poly_mesh", work.clone()));
        let mesh = read_poly_mesh(&poly_mesh)?;
        if let (Some(stage), Some(before), Some(after)) =
            (stage.as_mut(), before, allocation_count())
        {
            stage.set_allocations(after.saturating_sub(before));
        }
        drop(stage);
        if !collector_attached {
            let wall_s = start.elapsed().as_secs_f64();
            detached_stages.push(StagePerf {
                name: "read_poly_mesh".to_string(),
                wall_s,
                peak_rss_mib: peak_rss_mib(),
                allocations: before
                    .zip(allocation_count())
                    .map(|(before, after)| after.saturating_sub(before)),
                iterations: None,
                residual_history_hash: None,
                rates: stage_rates(wall_s, &work),
                work,
            });
        }
        mesh
    };
    if mesh.points.len() != fixture.expected_points
        || mesh.cell_count() != fixture.expected_cells
        || mesh.face_count() != fixture.expected_faces
        || mesh.internal_face_count() != fixture.expected_internal_faces
        || mesh.poly_mesh_sha256 != fixture.expected_poly_mesh_sha256
    {
        return Err(BenchError::Fixture {
            fixture: fixture.id.clone(),
            message: "fixture inventory or hash changed".to_string(),
        });
    }
    {
        let before = allocation_count();
        let mut work = BTreeMap::new();
        work.insert("faces".to_string(), mesh.face_count() as u64);
        work.insert("cells".to_string(), mesh.cell_count() as u64);
        let start = Instant::now();
        let mut stage = collector
            .as_ref()
            .map(|collector| collector.stage("audit_exact", work.clone()));
        black_box(audit_poly_mesh(
            &mesh,
            QualityProfile::Openfoam,
            &DEFAULT_TARGETS,
        )?);
        if let (Some(stage), Some(before), Some(after)) =
            (stage.as_mut(), before, allocation_count())
        {
            stage.set_allocations(after.saturating_sub(before));
        }
        drop(stage);
        if !collector_attached {
            let wall_s = start.elapsed().as_secs_f64();
            detached_stages.push(StagePerf {
                name: "audit_exact".to_string(),
                wall_s,
                peak_rss_mib: peak_rss_mib(),
                allocations: before
                    .zip(allocation_count())
                    .map(|(before, after)| after.saturating_sub(before)),
                iterations: None,
                residual_history_hash: None,
                rates: stage_rates(wall_s, &work),
                work,
            });
        }
    }
    Ok(if let Some(collector) = collector.take() {
        collector.finish(Some(fixture.budget_wall_s))
    } else {
        let total_wall_s = total_start.elapsed().as_secs_f64();
        PerfRecord {
            process_id: std::process::id(),
            machine: MachineInfo::detect(),
            build,
            input,
            stages: detached_stages,
            total_wall_s,
            budget_wall_s: Some(fixture.budget_wall_s),
            budget_exhausted: total_wall_s > fixture.budget_wall_s,
        }
    })
}

fn summarize(fixture: &Fixture, samples: Vec<BenchSample>) -> FixtureRun {
    let total_wall_s = stats(
        &samples
            .iter()
            .map(|record| record.total_wall_s)
            .collect::<Vec<_>>(),
    );
    let peak_rss_mib = samples
        .iter()
        .flat_map(|sample| sample.stages.iter())
        .map(|stage| stage.peak_rss_mib)
        .reduce(f64::max)
        .unwrap_or(0.0);
    let mut stage_names = BTreeSet::new();
    for sample in &samples {
        stage_names.extend(sample.stages.iter().map(|stage| stage.name.clone()));
    }
    let mut stages = BTreeMap::new();
    for name in stage_names {
        let rows = samples
            .iter()
            .map(|sample| {
                sample
                    .stages
                    .iter()
                    .find(|stage| stage.name == name)
                    .expect("every repeat has every stage")
            })
            .collect::<Vec<_>>();
        let rate_names = rows
            .iter()
            .flat_map(|row| row.rates.keys().cloned())
            .collect::<BTreeSet<_>>();
        let stage_rates = rate_names
            .into_iter()
            .map(|rate| {
                (
                    rate.clone(),
                    stats(&rows.iter().map(|row| row.rates[&rate]).collect::<Vec<_>>()),
                )
            })
            .collect();
        stages.insert(
            name,
            StageStats {
                wall_s: stats(&rows.iter().map(|row| row.wall_s).collect::<Vec<_>>()),
                peak_rss_mib: stats(&rows.iter().map(|row| row.peak_rss_mib).collect::<Vec<_>>()),
                rates: stage_rates,
            },
        );
    }
    FixtureRun {
        id: fixture.id.clone(),
        introduced: fixture.introduced.clone(),
        detached_control: fixture.detached_control,
        budget_wall_s: fixture.budget_wall_s,
        budget_peak_rss_mib: fixture.budget_peak_rss_mib,
        peak_rss_mib,
        notes: fixture.notes.clone(),
        total_wall_s,
        stages,
        samples,
    }
}

fn validate_repeat_inventory(samples: &[BenchSample]) -> Result<(), String> {
    let inventory = |sample: &PerfRecord| -> BTreeSet<(String, Option<String>)> {
        let mut values = BTreeSet::new();
        for stage in &sample.stages {
            values.insert((stage.name.clone(), None));
            values.extend(
                stage
                    .rates
                    .keys()
                    .map(|rate| (stage.name.clone(), Some(rate.clone()))),
            );
        }
        values
    };
    if let Some(first) = samples.first() {
        let expected = inventory(first);
        for sample in &samples[1..] {
            let actual = inventory(sample);
            if let Some(item) = expected.symmetric_difference(&actual).next() {
                return Err(format!(
                    "stage/rate inventory differs between sample processes {} and {} at {item:?}",
                    first.process_id, sample.process_id
                ));
            }
        }
    }
    Ok(())
}

fn validate_fresh_processes(samples: &[BenchSample], parent: u32) -> Result<(), String> {
    let mut process_ids = BTreeSet::new();
    for sample in samples {
        if sample.process_id == parent {
            return Err(format!(
                "judged sample ran in parent process {}",
                sample.process_id
            ));
        }
        if !process_ids.insert(sample.process_id) {
            return Err(format!(
                "judged repeats reused process {}",
                sample.process_id
            ));
        }
    }
    Ok(())
}

pub fn sample(
    suite_path: &Path,
    fixture_id: &str,
    output: &Path,
    collector_attached: bool,
) -> Result<(), BenchError> {
    ensure_release()?;
    let suite: Suite = toml::from_str(&read(suite_path)?)?;
    let fixture = suite
        .fixture
        .iter()
        .find(|fixture| fixture.id == fixture_id)
        .ok_or_else(|| BenchError::Fixture {
            fixture: fixture_id.to_string(),
            message: "fixture is absent from the suite".to_string(),
        })?;
    let root = suite_path
        .parent()
        .and_then(Path::parent)
        .unwrap_or_else(|| Path::new("."));
    let executable = std::env::current_exe()
        .map_err(|source| io_error(Path::new("current executable"), source))?;
    // Keep this inode open across the sample in case another build replaces the executable.
    let mut binary = fs::File::open(&executable).map_err(|source| io_error(&executable, source))?;
    let script = match fixture.kind.as_str() {
        "oh-python" => Some(SECTION_SCRIPT),
        "cascade-python" => Some(CASCADE_SCRIPT),
        _ => None,
    };
    let (perf, python_extension_sha256) = if let Some(script) = script {
        let (perf, digest) = execute_python_fixture(root, fixture, script)?;
        (perf, Some(digest))
    } else {
        (execute_fixture(root, fixture, collector_attached)?, None)
    };
    let mut hash = opengrid_geom::sha256::Sha256::new();
    std::io::copy(&mut binary, &mut hash).map_err(|source| io_error(&executable, source))?;
    let sample = BenchSample {
        perf,
        producer: Some(BenchmarkProducer {
            cli_sha256: hex::encode(hash.finalize()),
            python_extension_sha256,
        }),
    };
    write_new(output, serde_json::to_vec_pretty(&sample)?)
}

/// One judged repeat in a fresh `bench sample` child process.
fn run_child(
    executable: &Path,
    locks: &[fs::File; 2],
    suite_path: &Path,
    fixture: &Fixture,
    repeat: usize,
    collector_attached: bool,
    sample_path: &Path,
) -> Result<BenchSample, BenchError> {
    let mut command = Command::new(executable);
    command
        .arg("bench")
        .arg("sample")
        .arg("--suite")
        .arg(suite_path)
        .arg("--fixture")
        .arg(&fixture.id)
        .arg("--output")
        .arg(sample_path)
        .arg("--collector")
        .arg(if collector_attached {
            "attached"
        } else {
            "detached"
        });
    suite_lock::inherit(&mut command, locks);
    let output = command
        .output()
        .map_err(|source| io_error(executable, source))?;
    if !output.status.success() {
        return Err(BenchError::ChildFailed {
            fixture: fixture.id.clone(),
            repeat,
            message: String::from_utf8_lossy(&output.stderr).trim().to_string(),
        });
    }
    Ok(serde_json::from_str(&read(sample_path)?)?)
}

/// The attached run `<run-id>-attached` and its collector-detached control `<run-id>-detached`,
/// in that order.
pub fn run(
    suite_path: &Path,
    output_root: &Path,
    order: &str,
    run_id: &str,
) -> Result<Vec<(BenchRun, PathBuf)>, BenchError> {
    ensure_release()?;
    let locks = suite_lock::acquire(output_root).map_err(|source| io_error(output_root, source))?;
    let executable =
        std::env::current_exe().map_err(|source| io_error(Path::new("<exe>"), source))?;
    run_interleaved(
        suite_path,
        output_root,
        order,
        run_id,
        &mut |suite, fixture, repeat, attached, sample| {
            run_child(
                &executable,
                &locks,
                suite,
                fixture,
                repeat,
                attached,
                sample,
            )
        },
    )
}

/// Runs one judged repeat: (suite, fixture, repeat, collector attached, sample path).
type ChildRunner<'a> =
    dyn FnMut(&Path, &Fixture, usize, bool, &Path) -> Result<BenchSample, BenchError> + 'a;

/// Every fixture's attached and detached children alternate (A/B/A/B), so load that drifts
/// during the suite falls on both halves of the 1 % overhead control alike.
fn run_interleaved(
    suite_path: &Path,
    output_root: &Path,
    order: &str,
    run_id: &str,
    child: &mut ChildRunner<'_>,
) -> Result<Vec<(BenchRun, PathBuf)>, BenchError> {
    validate_identifier("order", order)?;
    validate_identifier("run id", run_id)?;
    let suite_path = fs::canonicalize(suite_path).map_err(|source| io_error(suite_path, source))?;
    let suite: Suite = toml::from_str(&read(&suite_path)?)?;
    let ids = [format!("{run_id}-attached"), format!("{run_id}-detached")];
    let dirs = ids.clone().map(|id| output_root.join(order).join(id));
    if let Some(existing) = dirs.iter().find(|dir| dir.exists()) {
        return Err(BenchError::OutputExists(existing.clone()));
    }
    for dir in &dirs {
        fs::create_dir_all(dir.join("samples")).map_err(|source| io_error(dir, source))?;
    }
    let parent = std::process::id();
    let mut fixtures = [BTreeMap::new(), BTreeMap::new()];
    for fixture in &suite.fixture {
        validate_identifier("fixture id", &fixture.id)?;
        if fixture.repeats < 3 {
            return Err(BenchError::Fixture {
                fixture: fixture.id.clone(),
                message: "at least three repeats are required".to_string(),
            });
        }
        let mut samples: [Vec<BenchSample>; 2] = Default::default();
        for repeat in 0..fixture.repeats {
            for (half, attached) in [true, false].into_iter().enumerate() {
                let sample_path = dirs[half]
                    .join("samples")
                    .join(format!("{}-{repeat:02}.json", fixture.id));
                samples[half].push(child(&suite_path, fixture, repeat, attached, &sample_path)?);
            }
        }
        for (half, samples) in samples.into_iter().enumerate() {
            validate_fresh_processes(&samples, parent).map_err(|message| BenchError::Fixture {
                fixture: fixture.id.clone(),
                message,
            })?;
            validate_repeat_inventory(&samples).map_err(|message| BenchError::Fixture {
                fixture: fixture.id.clone(),
                message,
            })?;
            let fixture_run = summarize(fixture, samples);
            write_new(
                &dirs[half].join(format!("{}.json", fixture.id)),
                serde_json::to_vec_pretty(&fixture_run)?,
            )?;
            fixtures[half].insert(fixture.id.clone(), fixture_run);
        }
    }
    let created_unix_s = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let mut runs = Vec::with_capacity(2);
    for (half, fixtures) in fixtures.into_iter().enumerate() {
        let run = BenchRun {
            schema_version: suite.schema_version,
            created_unix_s,
            order: order.to_string(),
            run_id: ids[half].clone(),
            suite: suite_path.display().to_string(),
            collector_attached: half == 0,
            paired_run_id: Some(ids[1 - half].clone()),
            fixtures,
        };
        let path = dirs[half].join("run.json");
        write_new(&path, serde_json::to_vec_pretty(&run)?)?;
        runs.push((run, path));
    }
    Ok(runs)
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BaselineSummary {
    pub total_wall_s: f64,
    pub peak_rss_mib: f64,
    pub stage_rates: BTreeMap<String, BTreeMap<String, f64>>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Acceptance {
    pub run_sha256: String,
    pub source_hash: String,
    pub order: String,
    pub reason: String,
    pub date: String,
    pub summary: BaselineSummary,
}

/// The milestone-entry pointer moved to an acceptance already in the history, and why.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MilestoneEntryChange {
    pub from_run_sha256: String,
    pub to_run_sha256: String,
    pub order: String,
    pub reason: String,
    pub date: String,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct MachineBaseline {
    pub current_accepted_run_sha256: String,
    pub milestone_entry_run_sha256: String,
    pub acceptances: Vec<Acceptance>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub milestone_entry_changes: Vec<MilestoneEntryChange>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Baseline {
    pub schema_version: u32,
    /// fixture id -> machine class -> append-only baseline history
    pub fixtures: BTreeMap<String, BTreeMap<String, MachineBaseline>>,
}

impl MachineBaseline {
    fn acceptance(&self, run_hash: &str) -> Result<&Acceptance, BenchError> {
        self.acceptances
            .iter()
            .find(|acceptance| acceptance.run_sha256 == run_hash)
            .ok_or_else(|| {
                BenchError::BaselineHistory(format!("pointer {run_hash} has no acceptance"))
            })
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Regression {
    pub fixture: String,
    pub stage: String,
    pub rate: String,
    pub relative_change: f64,
    pub reference: String,
    pub verdict: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct InstrumentationOverhead {
    pub fixture: String,
    pub attached_median_s: f64,
    pub detached_median_s: f64,
    pub relative_overhead: f64,
    /// The overhead's standard error from both medians' spreads ([`overhead_standard_error`]).
    #[serde(default)]
    pub standard_error: f64,
    pub limit: f64,
    pub verdict: String,
}

/// The collector's overhead over every fixture with a detached control: their unweighted mean
/// and its standard error. The collector costs the same per span on every fixture, so the mean
/// resolves what one sub-second fixture's samples cannot.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PooledOverhead {
    pub fixtures: usize,
    pub mean_overhead: f64,
    pub standard_error: f64,
    pub limit: f64,
    pub verdict: String,
}

/// Standard deviations per MAD (normal samples) times the median's standard error per sample
/// deviation (`sqrt(pi / 2)` over `sqrt(n)`).
const MEDIAN_STANDARD_ERROR_PER_MAD: f64 = 1.4826 * 1.2533;
/// Standard errors an overhead must clear the limit by to fail, or stay under it by to pass.
const OVERHEAD_RESOLUTION: f64 = 2.0;

/// The mean collector overhead over the fixtures with a detached control: `FAIL` when it clears
/// the limit by `OVERHEAD_RESOLUTION` standard errors, `PASS` when it stays under by as many,
/// `UNRESOLVED` (a noise failure: repeat the run) in between; `None` without such fixtures.
fn pooled_overhead(rows: &[InstrumentationOverhead]) -> Option<PooledOverhead> {
    let judged: Vec<&InstrumentationOverhead> = rows
        .iter()
        .filter(|row| row.verdict != "NOT_APPLICABLE")
        .collect();
    if judged.is_empty() {
        return None;
    }
    let count = judged.len() as f64;
    let mean_overhead = judged.iter().map(|row| row.relative_overhead).sum::<f64>() / count;
    let standard_error = judged
        .iter()
        .map(|row| row.standard_error.powi(2))
        .sum::<f64>()
        .sqrt()
        / count;
    let margin = OVERHEAD_RESOLUTION * standard_error;
    let verdict = if mean_overhead - margin > OVERHEAD_LIMIT {
        "FAIL"
    } else if mean_overhead + margin > OVERHEAD_LIMIT {
        "UNRESOLVED"
    } else {
        "PASS"
    };
    Some(PooledOverhead {
        fixtures: judged.len(),
        mean_overhead,
        standard_error,
        limit: OVERHEAD_LIMIT,
        verdict: verdict.to_string(),
    })
}

/// The standard error of `attached / detached - 1` from the two runs' relative MADs.
/// The suite's sub-second fixtures spread by 1-2 % per sample (M10's clone benches), so
/// one fixture's overhead moves by more than the 1 % limit from run to run: 17 fixtures read
/// -1.18 to +1.64 % across five runs, each run failing a different one.
fn overhead_standard_error(attached: &FixtureRun, detached: &FixtureRun) -> f64 {
    let side = |run: &FixtureRun| {
        MEDIAN_STANDARD_ERROR_PER_MAD * run.total_wall_s.relative_mad
            / (run.samples.len().max(1) as f64).sqrt()
    };
    side(attached).hypot(side(detached))
}

/// One ladder level of the scaling stage: cells and median time of one call.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScalingPoint {
    pub cells: f64,
    pub us_per_call: f64,
    pub us_per_cell: f64,
}

/// D23 judgment of the generation stage over the synthetic ladder.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SectionRateScaling {
    pub stage: String,
    pub points: BTreeMap<String, ScalingPoint>,
    pub intercept_us: f64,
    pub slope_us_per_cell: f64,
    pub fit_residual: f64,
    pub fit_limit: f64,
    pub accepted_slope_us_per_cell: Option<f64>,
    pub slope_drift: Option<f64>,
    pub slope_drift_limit: f64,
    /// Raw µs/cell spread (slowest − fastest) / fastest: a target, never the verdict.
    pub relative_spread: f64,
    pub flatness_target: f64,
    pub flatness_note: Option<String>,
    pub verdict: String,
}

/// A `replicate` fixture's linearity (M7): its time per call against the passage count and its
/// passages/s spread, both judged from two passages up; one passage's is recorded beside them.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReplicateScaling {
    pub fixture: String,
    /// Passage count → median passages/s.
    pub passages_per_s: BTreeMap<usize, f64>,
    /// The smallest judged count.
    pub judged_from: usize,
    /// T(p) = a + bp over the judged counts' median time per call, fitted as T/p = b + a/p so
    /// every count weighs alike: a (ms), b (ms per passage), the largest relative residual and
    /// its limit.
    pub fixed_cost_ms: f64,
    pub per_passage_ms: f64,
    pub fit_residual: f64,
    pub fit_limit: f64,
    /// (fastest − slowest) / slowest over the judged counts, and its limit.
    pub spread: f64,
    pub flatness_limit: f64,
    /// Passage count → its median passages/s over one passage's, minus one (recorded).
    pub deviation: BTreeMap<usize, f64>,
    pub max_abs_deviation: f64,
    pub one_passage_note: Option<String>,
    pub verdict: String,
}

/// A machine fixture's interface build, its own stage (M7).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct InterfaceStage {
    pub fixture: String,
    pub wall_s_median: f64,
    /// Station faces of every interface pair, both sides.
    pub faces: u64,
    pub us_per_face_median: Option<f64>,
}

/// A recorded stage the gate does not judge, with its median wall.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExcludedStage {
    pub fixture: String,
    pub stage: String,
    pub wall_s_median: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Comparison {
    pub verdict: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub producer: Option<BenchmarkProducer>,
    /// Whether the detached control is the attached run's interleaved pair.
    pub interleaved_control: bool,
    /// Stage → why the gate never judges it.
    pub gate_exclusions: BTreeMap<String, String>,
    pub excluded_stages: Vec<ExcludedStage>,
    pub regressions: Vec<Regression>,
    pub instrumentation_overhead: Vec<InstrumentationOverhead>,
    #[serde(default)]
    pub pooled_overhead: Option<PooledOverhead>,
    pub section_rate_scaling: Option<SectionRateScaling>,
    #[serde(default)]
    pub replicate_scaling: Vec<ReplicateScaling>,
    #[serde(default)]
    pub interface_stages: Vec<InterfaceStage>,
    pub noise_failures: Vec<String>,
    pub budget_failures: Vec<String>,
    pub memory_failures: Vec<String>,
    /// A present memory metric without a same-name historical value for this reference.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub unbaselined_memory_rates: Vec<String>,
    /// Historical OS rate superseded by the explicitly identified D127 producer for this run.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub retired_memory_rates: Vec<String>,
    pub overhead_failures: Vec<String>,
    pub scaling_failures: Vec<String>,
    pub profile_failures: Vec<String>,
    pub missing_baselines: Vec<String>,
}

/// JSON carries the raw child values and the separately rounded medians/deviations.
fn same_measurement(a: f64, b: f64, scale: f64) -> bool {
    a.is_finite()
        && b.is_finite()
        && (a - b).abs() <= 16. * f64::EPSILON * scale.max(a.abs()).max(b.abs())
}

fn matches_samples(summary: &SampleStats, values: &[f64]) -> bool {
    let raw = stats(values);
    let scale = values.iter().copied().fold(1.0, f64::max);
    same_measurement(summary.median, raw.median, scale)
        && same_measurement(summary.mad, raw.mad, scale)
        && same_measurement(summary.relative_mad, raw.relative_mad, 1.)
}

/// The writer gate uses both throughput scatter and the wall-clock floor. Reconstruct both
/// from the child records before replaying an acquisition or accepting it into the baseline.
fn check_writer_samples(fixture: &FixtureRun) -> Result<(), BenchError> {
    for name in MESH_WRITER_STAGES {
        let summary = fixture.stages.get(name);
        let rate_summary = summary.and_then(|stage| stage.rates.get("mb_per_s"));
        let raw_rate_present = fixture.samples.iter().any(|sample| {
            sample
                .stages
                .iter()
                .any(|row| row.name == name && row.rates.contains_key("mb_per_s"))
        });
        // Some historical stages record a clock without an evaluated throughput.
        if rate_summary.is_none() && !raw_rate_present {
            continue;
        }
        let invalid = |why: &str| BenchError::Fixture {
            fixture: fixture.id.clone(),
            message: format!("{name}: {why}"),
        };
        let (Some(summary), Some(rate_summary)) = (summary, rate_summary) else {
            return Err(invalid(
                "missing writer throughput summary for the raw children",
            ));
        };
        if fixture.samples.len() < 3 {
            return Err(invalid("fewer than three writer repeats"));
        }
        let mut walls = Vec::with_capacity(fixture.samples.len());
        let mut rates = Vec::with_capacity(fixture.samples.len());
        for sample in &fixture.samples {
            let mut matches = sample.stages.iter().filter(|row| row.name == name);
            let row = matches
                .next()
                .ok_or_else(|| invalid("missing writer stage in a child"))?;
            if matches.next().is_some() || !row.wall_s.is_finite() || row.wall_s <= 0. {
                return Err(invalid("duplicate writer stage or invalid child clock"));
            }
            let rates_from_work = stage_rates(row.wall_s, &row.work);
            let Some(&computed) = rates_from_work.get("mb_per_s") else {
                return Err(invalid("missing positive byte count in a child"));
            };
            if !computed.is_finite()
                || !row
                    .rates
                    .get("mb_per_s")
                    .is_some_and(|&saved| same_measurement(saved, computed, computed))
            {
                return Err(invalid(
                    "child throughput differs from its bytes and wall time",
                ));
            }
            walls.push(row.wall_s);
            rates.push(computed);
        }
        if !matches_samples(&summary.wall_s, &walls) || !matches_samples(rate_summary, &rates) {
            return Err(invalid(
                "writer summary differs from raw child bytes and wall times",
            ));
        }
    }
    Ok(())
}

/// The writer exception covers throughput of the three mesh formats only.
fn stage_rate_is_noisy(
    stage_name: &str,
    rate_name: &str,
    rate: &SampleStats,
    stage: &StageStats,
) -> bool {
    let writer = rate_name == "mb_per_s" && MESH_WRITER_STAGES.contains(&stage_name);
    let limit = if writer {
        WRITER_NOISE_LIMIT
    } else {
        NOISE_LIMIT
    };
    rate.relative_mad > limit
        && !within_peak_floor(rate_name, rate.mad)
        && !within_time_floor(rate_name, stage)
}

fn within_peak_floor(rate: &str, mib: f64) -> bool {
    STAGE_PEAK_RATES.contains(&rate) && mib <= PEAK_FLOOR_MIB
}

fn within_time_floor(rate: &str, stage: &StageStats) -> bool {
    !STAGE_PEAK_RATES.contains(&rate) && stage.wall_s.mad <= TIME_FLOOR_S
}

/// The stage wall a time rate's change adds over the reference's, at most `TIME_FLOOR_S`.
fn within_time_regression_floor(
    rate: &str,
    stage: &StageStats,
    current: f64,
    reference: f64,
) -> bool {
    if STAGE_PEAK_RATES.contains(&rate) {
        return false;
    }
    let slowdown = if rate.ends_with("_per_s") {
        reference / current
    } else {
        current / reference
    };
    stage.wall_s.median * (1.0 - 1.0 / slowdown) <= TIME_FLOOR_S
}

pub(crate) fn rate_regression(current: f64, reference: f64, rate: &str) -> f64 {
    if rate.ends_with("_per_s") {
        1.0 - current / reference
    } else {
        current / reference - 1.0
    }
}

fn machine_class(run: &FixtureRun) -> &str {
    &run.samples
        .first()
        .expect("a fixture has at least three samples")
        .machine
        .machine_class
}

fn source_hash(run: &FixtureRun) -> &str {
    &run.samples
        .first()
        .expect("a fixture has at least three samples")
        .build
        .source_hash
}

fn baseline_summary(run: &FixtureRun) -> BaselineSummary {
    BaselineSummary {
        total_wall_s: run.total_wall_s.median,
        peak_rss_mib: run.peak_rss_mib,
        stage_rates: run
            .stages
            .iter()
            .map(|(stage, values)| {
                (
                    stage.clone(),
                    values
                        .rates
                        .iter()
                        .map(|(name, value)| (name.clone(), value.median))
                        .collect(),
                )
            })
            .collect(),
    }
}

fn d127_pair(
    fixture: &FixtureRun,
    control: &FixtureRun,
    reciprocal_pair: bool,
) -> Result<bool, String> {
    let halves = [fixture, control];
    let marked = |build: &BuildInfo| {
        build
            .features
            .iter()
            .any(|feature| feature == D127_HEAP_PROBE)
    };
    let claims_heap = halves.iter().any(|half| {
        half.stages
            .values()
            .any(|row| row.rates.contains_key(STAGE_HEAP_PEAK_RATE))
            || half.samples.iter().any(|sample| {
                marked(&sample.build)
                    || sample
                        .stages
                        .iter()
                        .any(|row| row.rates.contains_key(STAGE_HEAP_PEAK_RATE))
            })
    });
    if !claims_heap {
        return Ok(false);
    }
    let first = fixture
        .samples
        .first()
        .ok_or("no primary samples for D127")?;
    let build = &first.build;
    if fixture.samples.len() < 3
        || control.samples.len() != fixture.samples.len()
        || !marked(build)
        || !build.features.iter().any(|feature| feature == "bench")
        || build.source_hash.len() != 64
        || !build
            .source_hash
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit())
    {
        return Err("missing D127 producer provenance or incomplete paired repeats".to_string());
    }
    if !reciprocal_pair {
        return Err("D127 requires reciprocal links between two distinct run IDs".to_string());
    }
    let mut processes = BTreeSet::new();
    for (name, half) in [("attached", fixture), ("detached", control)] {
        for sample in &half.samples {
            if !processes.insert(sample.process_id) {
                return Err(format!(
                    "{name} D127 repeats reuse process {}",
                    sample.process_id
                ));
            }
            if sample.build != *build
                || sample.machine.machine_class != first.machine.machine_class
                || sample.input.fixture_id.as_ref() != Some(&fixture.id)
            {
                return Err(format!(
                    "{name} process {} has different D127 build, fixture or machine",
                    sample.process_id
                ));
            }
            for row in &sample.stages {
                if row.rates.contains_key(STAGE_PEAK_RATE)
                    || (row.rates.contains_key(STAGE_HEAP_PEAK_RATE)
                        && !half
                            .stages
                            .get(&row.name)
                            .is_some_and(|stage| stage.rates.contains_key(STAGE_HEAP_PEAK_RATE)))
                {
                    return Err(format!(
                        "{name}:{} has a mixed meter or a raw heap value missing from the summary",
                        row.name
                    ));
                }
            }
        }
        for (stage, row) in &half.stages {
            if row.rates.contains_key(STAGE_PEAK_RATE) {
                return Err(format!(
                    "{name}:{stage} mixes an OS summary with the D127 producer"
                ));
            }
            let Some(summary) = row.rates.get(STAGE_HEAP_PEAK_RATE) else {
                continue;
            };
            let mut values = Vec::with_capacity(half.samples.len());
            for sample in &half.samples {
                let mut rows = sample.stages.iter().filter(|row| row.name == *stage);
                let value = rows
                    .next()
                    .and_then(|row| row.rates.get(STAGE_HEAP_PEAK_RATE))
                    .copied();
                if let Some(value) = value.filter(|value| value.is_finite() && *value >= 0.)
                    && rows.next().is_none()
                {
                    values.push(value);
                } else {
                    return Err(format!(
                        "{name}:{stage} lacks one valid raw heap value in process {}",
                        sample.process_id
                    ));
                }
            }
            if !matches_samples(summary, &values) {
                return Err(format!(
                    "{name}:{stage} heap summary differs from its raw repeats"
                ));
            }
        }
    }
    Ok(true)
}

/// The primary run owns the historical stage-rate comparison. Genuine detached controls
/// can omit collector-only measurements. Their separate RSS and overhead gates still apply.
fn check_memory_coverage(
    comparison: &mut Comparison,
    fixture: &FixtureRun,
    reference: &BaselineSummary,
    reference_name: &str,
    d127: bool,
) {
    for (stage, rates) in &reference.stage_rates {
        if gate_excluded(stage) {
            continue;
        }
        for key in STAGE_PEAK_RATES {
            if !rates.contains_key(key) {
                continue;
            }
            let measured = fixture.stages.get(stage).and_then(|row| row.rates.get(key));
            let measured_samples = fixture
                .samples
                .iter()
                .filter(|sample| {
                    sample
                        .stages
                        .iter()
                        .any(|row| row.name == *stage && row.rates.contains_key(key))
                })
                .count();
            if d127
                && key == STAGE_PEAK_RATE
                && measured.is_none()
                && measured_samples == 0
                && fixture
                    .stages
                    .get(stage)
                    .is_some_and(|row| row.rates.contains_key(STAGE_HEAP_PEAK_RATE))
            {
                comparison.retired_memory_rates.push(format!(
                    "{}:{stage}:{key}:{reference_name} (D127 -> {STAGE_HEAP_PEAK_RATE})",
                    fixture.id
                ));
                continue;
            }
            if measured.is_none()
                || measured_samples != fixture.samples.len()
                || measured_samples == 0
            {
                comparison.memory_failures.push(format!(
                    "{}:{stage}:{key} required by {reference_name}; summary {}, {measured_samples}/{} samples",
                    fixture.id, measured.is_some(), fixture.samples.len()
                ));
            }
        }
    }
    for (stage, row) in &fixture.stages {
        if gate_excluded(stage) {
            continue;
        }
        for key in STAGE_PEAK_RATES {
            if row.rates.contains_key(key)
                && !reference
                    .stage_rates
                    .get(stage)
                    .is_some_and(|rates| rates.contains_key(key))
            {
                comparison
                    .unbaselined_memory_rates
                    .push(format!("{}:{stage}:{key}:{reference_name}", fixture.id));
            }
        }
    }
}

fn add_regressions(
    comparison: &mut Comparison,
    fixture: &FixtureRun,
    reference: &BaselineSummary,
    reference_name: &str,
    limit: f64,
    d127: bool,
) {
    check_memory_coverage(comparison, fixture, reference, reference_name, d127);
    let total_change = fixture.total_wall_s.median / reference.total_wall_s - 1.0;
    if total_change > 0.10 {
        comparison.regressions.push(Regression {
            fixture: fixture.id.clone(),
            stage: "total".to_string(),
            rate: "wall_s".to_string(),
            relative_change: total_change,
            reference: reference_name.to_string(),
            verdict: if total_change > limit { "FAIL" } else { "NOTE" }.to_string(),
        });
    }
    for (stage_name, stage) in &fixture.stages {
        if gate_excluded(stage_name) {
            continue;
        }
        for (rate_name, rate) in &stage.rates {
            if let Some(reference_rate) = reference
                .stage_rates
                .get(stage_name)
                .and_then(|rates| rates.get(rate_name))
            {
                if within_peak_floor(rate_name, rate.median - reference_rate)
                    || within_time_regression_floor(rate_name, stage, rate.median, *reference_rate)
                {
                    continue;
                }
                let change = rate_regression(rate.median, *reference_rate, rate_name);
                if change > 0.10 {
                    comparison.regressions.push(Regression {
                        fixture: fixture.id.clone(),
                        stage: stage_name.clone(),
                        rate: rate_name.clone(),
                        relative_change: change,
                        reference: reference_name.to_string(),
                        verdict: if change > limit { "FAIL" } else { "NOTE" }.to_string(),
                    });
                }
            }
        }
    }
}

fn empty_comparison() -> Comparison {
    Comparison {
        verdict: "PASS".to_string(),
        producer: None,
        interleaved_control: false,
        gate_exclusions: GATE_EXCLUDED_STAGES
            .iter()
            .map(|(stage, reason)| (stage.to_string(), reason.to_string()))
            .collect(),
        excluded_stages: Vec::new(),
        regressions: Vec::new(),
        instrumentation_overhead: Vec::new(),
        pooled_overhead: None,
        section_rate_scaling: None,
        replicate_scaling: Vec::new(),
        interface_stages: Vec::new(),
        noise_failures: Vec::new(),
        budget_failures: Vec::new(),
        memory_failures: Vec::new(),
        unbaselined_memory_rates: Vec::new(),
        retired_memory_rates: Vec::new(),
        overhead_failures: Vec::new(),
        scaling_failures: Vec::new(),
        profile_failures: Vec::new(),
        missing_baselines: Vec::new(),
    }
}

fn valid_digest(value: &str) -> bool {
    value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit())
}

/// All repeats and both controls must have used the same native programs. Old pairs may lack
/// identities throughout. A partially identified pair cannot certify which binaries it timed.
fn check_producers(
    run: &BenchRun,
    detached: &BenchRun,
) -> Result<Option<BenchmarkProducer>, BenchError> {
    let mut cli = None;
    let mut extension = None;
    let mut unidentified = false;
    for fixture in run.fixtures.values().chain(detached.fixtures.values()) {
        for sample in &fixture.samples {
            let Some(producer) = &sample.producer else {
                unidentified = true;
                continue;
            };
            let invalid = |what: &str| {
                BenchError::DetachedMismatch(format!(
                    "{} child {}: {what} producer digest is missing, malformed or differs",
                    fixture.id, sample.process_id
                ))
            };
            if !valid_digest(&producer.cli_sha256)
                || *cli.get_or_insert(producer.cli_sha256.as_str()) != producer.cli_sha256
            {
                return Err(invalid("CLI"));
            }
            let python = sample
                .stages
                .iter()
                .any(|stage| stage.name == "py_boundary");
            if python != producer.python_extension_sha256.is_some() {
                return Err(invalid("Python extension"));
            }
            if let Some(digest) = &producer.python_extension_sha256
                && (!valid_digest(digest) || *extension.get_or_insert(digest.as_str()) != digest)
            {
                return Err(invalid("Python extension"));
            }
        }
    }
    if unidentified && cli.is_some() {
        return Err(BenchError::DetachedMismatch(
            "only some sample producers are identified".into(),
        ));
    }
    Ok(cli.map(|cli_sha256| BenchmarkProducer {
        cli_sha256: cli_sha256.to_owned(),
        python_extension_sha256: extension.map(str::to_owned),
    }))
}

fn score(
    run: &BenchRun,
    detached: &BenchRun,
    baseline: &Baseline,
    allow_missing_baseline: &dyn Fn(&str) -> bool,
) -> Result<Comparison, BenchError> {
    if !run.collector_attached || detached.collector_attached {
        return Err(BenchError::DetachedMismatch(
            "the primary run must be attached and the control detached".to_string(),
        ));
    }
    if run.order != detached.order {
        return Err(BenchError::DetachedMismatch(format!(
            "orders differ ({} != {})",
            run.order, detached.order
        )));
    }
    let interleaved = run.paired_run_id.is_some() || detached.paired_run_id.is_some();
    if interleaved
        && (run.paired_run_id.as_deref() != Some(detached.run_id.as_str())
            || detached.paired_run_id.as_deref() != Some(run.run_id.as_str()))
    {
        return Err(BenchError::DetachedMismatch(format!(
            "{} is not the interleaved control of {}",
            detached.run_id, run.run_id
        )));
    }
    // Any links have already been checked in both directions. New D127 producer records
    // also require that the links identify two real, distinct runs.
    let reciprocal_pair = interleaved
        && !run.run_id.is_empty()
        && !detached.run_id.is_empty()
        && run.run_id != detached.run_id;
    let mut comparison = empty_comparison();
    comparison.interleaved_control = interleaved;
    comparison.producer = check_producers(run, detached)?;
    for (id, fixture) in &run.fixtures {
        let control = detached.fixtures.get(id).ok_or_else(|| {
            BenchError::DetachedMismatch(format!("detached run has no fixture {id}"))
        })?;
        if fixture.samples.is_empty() || control.samples.is_empty() {
            return Err(BenchError::DetachedMismatch(format!(
                "{id}: missing raw samples"
            )));
        }
        check_writer_samples(fixture)?;
        check_writer_samples(control)?;
        let d127 = d127_pair(fixture, control, reciprocal_pair).unwrap_or_else(|why| {
            comparison.memory_failures.push(format!("{id}: {why}"));
            false
        });
        if fixture.total_wall_s.relative_mad > NOISE_LIMIT {
            comparison.noise_failures.push(format!("{id}:total"));
        }
        for (stage_name, stage) in &fixture.stages {
            if gate_excluded(stage_name) {
                comparison.excluded_stages.push(ExcludedStage {
                    fixture: id.clone(),
                    stage: stage_name.clone(),
                    wall_s_median: stage.wall_s.median,
                });
                continue;
            }
            for (rate_name, rate) in &stage.rates {
                if stage_rate_is_noisy(stage_name, rate_name, rate, stage) {
                    comparison
                        .noise_failures
                        .push(format!("{id}:{stage_name}:{rate_name}"));
                }
            }
        }
        if let Some(stage) = fixture.stages.get("interface") {
            comparison.interface_stages.push(InterfaceStage {
                fixture: id.clone(),
                wall_s_median: stage.wall_s.median,
                faces: fixture
                    .samples
                    .first()
                    .and_then(|sample| sample.stages.iter().find(|s| s.name == "interface"))
                    .and_then(|stage| stage.work.get("faces").copied())
                    .unwrap_or(0),
                us_per_face_median: stage.rates.get("us_per_face").map(|rate| rate.median),
            });
        }
        if let Some(scaling) = replicate_scaling(fixture) {
            if scaling.fit_residual > REPLICATE_FIT_LIMIT {
                comparison.scaling_failures.push(format!(
                    "{id}: replicate time per call off T = a + bp by {:.1}% (limit {:.0}%)",
                    100.0 * scaling.fit_residual,
                    100.0 * REPLICATE_FIT_LIMIT
                ));
            }
            if scaling.spread > REPLICATE_FLATNESS_LIMIT {
                comparison.scaling_failures.push(format!(
                    "{id}: replicate passages/s spread {:.1}% from {} passages (limit {:.0}%)",
                    100.0 * scaling.spread,
                    scaling.judged_from,
                    100.0 * REPLICATE_FLATNESS_LIMIT
                ));
            }
            comparison.replicate_scaling.push(scaling);
        }
        if fixture.total_wall_s.median > fixture.budget_wall_s {
            comparison.budget_failures.push(format!(
                "{id}: {:.6}s > {:.6}s",
                fixture.total_wall_s.median, fixture.budget_wall_s
            ));
        }
        if fixture.peak_rss_mib > fixture.budget_peak_rss_mib {
            comparison.memory_failures.push(format!(
                "{id}: {:.3} MiB > {:.3} MiB",
                fixture.peak_rss_mib, fixture.budget_peak_rss_mib
            ));
        }
        if fixture
            .samples
            .iter()
            .any(|sample| sample.build.profile != "release")
        {
            comparison.profile_failures.push(id.clone());
        }
        if let Some(history) = baseline
            .fixtures
            .get(id)
            .and_then(|machines| machines.get(machine_class(fixture)))
        {
            let accepted = history.acceptance(&history.current_accepted_run_sha256)?;
            let milestone = history.acceptance(&history.milestone_entry_run_sha256)?;
            add_regressions(
                &mut comparison,
                fixture,
                &accepted.summary,
                "accepted",
                0.20,
                d127,
            );
            add_regressions(
                &mut comparison,
                fixture,
                &milestone.summary,
                "milestone_entry",
                0.25,
                d127,
            );
        } else if !allow_missing_baseline(id) {
            comparison
                .missing_baselines
                .push(format!("{id}:{}", machine_class(fixture)));
        }

        if control.total_wall_s.relative_mad > NOISE_LIMIT {
            comparison
                .noise_failures
                .push(format!("{id}:detached_total"));
        }
        if machine_class(control) != machine_class(fixture)
            || source_hash(control) != source_hash(fixture)
        {
            return Err(BenchError::DetachedMismatch(format!(
                "{id} machine class or source hash differs"
            )));
        }
        if control
            .samples
            .iter()
            .any(|sample| sample.build.profile != "release")
        {
            comparison.profile_failures.push(format!("{id}:detached"));
        }
        if control.peak_rss_mib > control.budget_peak_rss_mib {
            comparison.memory_failures.push(format!(
                "{id}:detached {:.3} MiB > {:.3} MiB",
                control.peak_rss_mib, control.budget_peak_rss_mib
            ));
        }
        let overhead =
            fixture.total_wall_s.median / control.total_wall_s.median.max(f64::MIN_POSITIVE) - 1.0;
        let standard_error = overhead_standard_error(fixture, control);
        let overhead_verdict = if !fixture.detached_control {
            "NOT_APPLICABLE"
        } else if overhead - OVERHEAD_RESOLUTION * standard_error > OVERHEAD_LIMIT {
            comparison.overhead_failures.push(format!(
                "{id}: {:.3}% ± {:.3}% > {:.3}%",
                100.0 * overhead,
                100.0 * standard_error,
                100.0 * OVERHEAD_LIMIT
            ));
            "FAIL"
        } else if overhead > OVERHEAD_LIMIT {
            "UNRESOLVED"
        } else {
            "PASS"
        };
        comparison
            .instrumentation_overhead
            .push(InstrumentationOverhead {
                fixture: id.clone(),
                attached_median_s: fixture.total_wall_s.median,
                detached_median_s: control.total_wall_s.median,
                relative_overhead: overhead,
                standard_error,
                limit: OVERHEAD_LIMIT,
                verdict: overhead_verdict.to_string(),
            });
    }
    comparison.pooled_overhead = pooled_overhead(&comparison.instrumentation_overhead);
    if let Some(pooled) = &comparison.pooled_overhead {
        let summary = format!(
            "pooled over {} fixtures: {:.3}% ± {:.3}% vs {:.3}%",
            pooled.fixtures,
            100.0 * pooled.mean_overhead,
            100.0 * pooled.standard_error,
            100.0 * OVERHEAD_LIMIT
        );
        match pooled.verdict.as_str() {
            "FAIL" => comparison.overhead_failures.push(summary),
            "UNRESOLVED" => comparison.noise_failures.push(summary),
            _ => {}
        }
    }
    if detached.fixtures.len() != run.fixtures.len() {
        return Err(BenchError::DetachedMismatch(
            "fixture inventories differ".to_string(),
        ));
    }
    if let Some(scaling) = section_rate_scaling(run, baseline) {
        if scaling.verdict == "FAIL" {
            comparison.scaling_failures.push(format!(
                "{SCALING_STAGE}: fit residual {:.3}% (limit {:.0}%), slope drift {}",
                100.0 * scaling.fit_residual,
                100.0 * SCALING_FIT_LIMIT,
                scaling
                    .slope_drift
                    .map_or("n/a".to_string(), |drift| format!("{:.3}%", 100.0 * drift)),
            ));
        }
        comparison.section_rate_scaling = Some(scaling);
    }
    let absolute_failure = !comparison.budget_failures.is_empty()
        || !comparison.memory_failures.is_empty()
        || !comparison.overhead_failures.is_empty()
        || !comparison.scaling_failures.is_empty()
        || !comparison.profile_failures.is_empty()
        || !comparison.missing_baselines.is_empty();
    if absolute_failure {
        comparison.verdict = "FAIL".to_string();
    } else if !comparison.noise_failures.is_empty() {
        comparison.verdict = "INVALID_NOISE".to_string();
    } else if comparison
        .regressions
        .iter()
        .any(|regression| regression.verdict == "FAIL")
    {
        comparison.verdict = "FAIL".to_string();
    } else if !comparison.regressions.is_empty()
        || !comparison.unbaselined_memory_rates.is_empty()
        || !comparison.retired_memory_rates.is_empty()
    {
        comparison.verdict = "PASS_WITH_NOTES".to_string();
    }
    Ok(comparison)
}

/// The `replicate_pNN` stages' linearity and spread from two passages up, and their passages/s
/// against `replicate_p01`'s, when the fixture has them.
fn replicate_scaling(fixture: &FixtureRun) -> Option<ReplicateScaling> {
    let passages_per_s: BTreeMap<usize, f64> = fixture
        .stages
        .iter()
        .filter_map(|(name, stage)| {
            let count = name.strip_prefix(REPLICATE_STAGE_PREFIX)?.parse().ok()?;
            Some((count, stage.rates.get("passages_per_s")?.median))
        })
        .collect();
    let one = *passages_per_s.get(&1)?;
    let judged = || passages_per_s.range(REPLICATE_JUDGED_FROM..);
    let per_passage: Vec<(f64, f64)> = judged()
        .map(|(count, rate)| (1.0 / *count as f64, 1e3 / rate))
        .collect();
    if per_passage.len() < 2 {
        return None;
    }
    let (per_passage_ms, fixed_cost_ms, fit_residual) = fixed_cost_fit(&per_passage);
    let fastest = judged().map(|(_, rate)| *rate).fold(0.0, f64::max);
    let slowest = judged()
        .map(|(_, rate)| *rate)
        .fold(f64::INFINITY, f64::min);
    let spread = fastest / slowest - 1.0;
    let deviation: BTreeMap<usize, f64> = passages_per_s
        .iter()
        .map(|(count, rate)| (*count, rate / one - 1.0))
        .collect();
    let max_abs_deviation = deviation.values().fold(0.0, |max: f64, d| max.max(d.abs()));
    Some(ReplicateScaling {
        fixture: fixture.id.clone(),
        passages_per_s,
        judged_from: REPLICATE_JUDGED_FROM,
        fixed_cost_ms,
        per_passage_ms,
        fit_residual,
        fit_limit: REPLICATE_FIT_LIMIT,
        spread,
        flatness_limit: REPLICATE_FLATNESS_LIMIT,
        deviation,
        max_abs_deviation,
        one_passage_note: (max_abs_deviation > REPLICATE_FLATNESS_LIMIT).then(|| {
            format!(
                "passages/s up to {:.1}% from one passage's {:.1} (recorded, not judged)",
                100.0 * max_abs_deviation,
                one
            )
        }),
        verdict: if fit_residual <= REPLICATE_FIT_LIMIT && spread <= REPLICATE_FLATNESS_LIMIT {
            "PASS"
        } else {
            "FAIL"
        }
        .to_string(),
    })
}

/// Least-squares `T = a + bN` with `a, b >= 0`, and the largest relative residual.
fn fixed_cost_fit(points: &[(f64, f64)]) -> (f64, f64, f64) {
    let n = points.len() as f64;
    let (sx, sy, sxx, sxy) = points
        .iter()
        .fold((0.0, 0.0, 0.0, 0.0), |(sx, sy, sxx, sxy), (x, y)| {
            (sx + x, sy + y, sxx + x * x, sxy + x * y)
        });
    let det = n * sxx - sx * sx;
    let (mut a, mut b) = if det > 0.0 {
        ((sy * sxx - sx * sxy) / det, (n * sxy - sx * sy) / det)
    } else {
        (sy / n, 0.0)
    };
    if a < 0.0 {
        (a, b) = (0.0, sxy / sxx);
    }
    if b < 0.0 {
        (a, b) = (sy / n, 0.0);
    }
    let residual = points
        .iter()
        .map(|(x, y)| (a + b * x - y).abs() / y.abs().max(f64::MIN_POSITIVE))
        .fold(0.0, f64::max);
    (a, b, residual)
}

/// The scaling stage over the synthetic `OH` ladder (at least three levels), against the
/// accepted baselines' rates at the same cell counts when every level has one.
fn section_rate_scaling(run: &BenchRun, baseline: &Baseline) -> Option<SectionRateScaling> {
    let mut points = BTreeMap::new();
    let mut accepted = Vec::new();
    for (id, fixture) in run
        .fixtures
        .iter()
        .filter(|(id, _)| id.starts_with("synthetic-cascade-oh-"))
    {
        let stage = fixture.stages.get(SCALING_STAGE)?;
        let us_per_cell = stage.rates.get("us_per_cell")?.median;
        let record = fixture
            .samples
            .first()?
            .stages
            .iter()
            .find(|stage| stage.name == SCALING_STAGE)?;
        let cells =
            *record.work.get("cells")? as f64 / record.iterations.unwrap_or(1).max(1) as f64;
        points.insert(
            id.clone(),
            ScalingPoint {
                cells,
                us_per_call: us_per_cell * cells,
                us_per_cell,
            },
        );
        accepted.push(
            baseline
                .fixtures
                .get(id)
                .and_then(|machines| machines.get(machine_class(fixture)))
                .and_then(|history| {
                    history
                        .acceptance(&history.current_accepted_run_sha256)
                        .ok()
                })
                .and_then(|acceptance| acceptance.summary.stage_rates.get(SCALING_STAGE))
                .and_then(|rates| rates.get("us_per_cell"))
                .map(|rate| (cells, rate * cells)),
        );
    }
    if points.len() < 3 {
        return None;
    }
    let pairs = points
        .values()
        .map(|point| (point.cells, point.us_per_call))
        .collect::<Vec<_>>();
    let (intercept_us, slope_us_per_cell, fit_residual) = fixed_cost_fit(&pairs);
    let accepted_slope_us_per_cell = accepted
        .into_iter()
        .collect::<Option<Vec<_>>>()
        .map(|pairs| fixed_cost_fit(&pairs).1)
        .filter(|slope| *slope > 0.0);
    let slope_drift = accepted_slope_us_per_cell.map(|accepted| slope_us_per_cell / accepted - 1.0);
    let rates = points.values().map(|point| point.us_per_cell);
    let fastest = rates.clone().fold(f64::INFINITY, f64::min);
    let slowest = rates.fold(0.0, f64::max);
    let relative_spread = (slowest - fastest) / fastest.max(f64::MIN_POSITIVE);
    let pass = fit_residual <= SCALING_FIT_LIMIT
        && slope_drift.is_none_or(|drift| drift <= SCALING_SLOPE_DRIFT_LIMIT);
    Some(SectionRateScaling {
        stage: SCALING_STAGE.to_string(),
        points,
        intercept_us,
        slope_us_per_cell,
        fit_residual,
        fit_limit: SCALING_FIT_LIMIT,
        accepted_slope_us_per_cell,
        slope_drift,
        slope_drift_limit: SCALING_SLOPE_DRIFT_LIMIT,
        relative_spread,
        flatness_target: SCALING_FLATNESS_TARGET,
        flatness_note: (relative_spread > SCALING_FLATNESS_TARGET).then(|| {
            format!(
                "raw µs/cell spread {:.1}% exceeds the {:.0}% flatness target (fixed cost {:.1} µs per call)",
                100.0 * relative_spread,
                100.0 * SCALING_FLATNESS_TARGET,
                intercept_us
            )
        }),
        verdict: if pass { "PASS" } else { "FAIL" }.to_string(),
    })
}

fn valid_date(value: &str) -> bool {
    let bytes = value.as_bytes();
    bytes.len() == 10
        && bytes[4] == b'-'
        && bytes[7] == b'-'
        && bytes
            .iter()
            .enumerate()
            .all(|(index, byte)| matches!(index, 4 | 7) || byte.is_ascii_digit())
        && value[5..7]
            .parse::<u8>()
            .is_ok_and(|month| (1..=12).contains(&month))
        && value[8..10]
            .parse::<u8>()
            .is_ok_and(|day| (1..=31).contains(&day))
}

fn append_acceptance(
    history: &mut MachineBaseline,
    acceptance: Acceptance,
    reset_milestone_entry: bool,
) {
    let run_hash = acceptance.run_sha256.clone();
    if !history
        .acceptances
        .iter()
        .any(|existing| existing == &acceptance)
    {
        history.acceptances.push(acceptance);
    }
    history.current_accepted_run_sha256 = run_hash.clone();
    if reset_milestone_entry || history.milestone_entry_run_sha256.is_empty() {
        history.milestone_entry_run_sha256 = run_hash;
    }
}

pub struct CompareOptions<'a> {
    pub run_path: &'a Path,
    pub detached_run_path: &'a Path,
    pub expect_producer: Option<&'a Path>,
    pub baseline_path: &'a Path,
    pub accept: bool,
    /// Accept only these fixtures (every fixture when empty); the others keep
    /// their baselines and are judged against them.
    pub accept_fixtures: &'a [String],
    pub reset_milestone_entry: bool,
    pub order: Option<&'a str>,
    pub reason: Option<&'a str>,
    pub date: Option<&'a str>,
    pub output: Option<&'a Path>,
}

pub fn compare(options: CompareOptions<'_>) -> Result<Comparison, BenchError> {
    let run: BenchRun = serde_json::from_str(&read(options.run_path)?)?;
    let detached: BenchRun = serde_json::from_str(&read(options.detached_run_path)?)?;
    let mut baseline: Baseline = if options.baseline_path.exists() {
        serde_json::from_str(&read(options.baseline_path)?)?
    } else {
        Baseline {
            schema_version: 2,
            fixtures: BTreeMap::new(),
        }
    };
    if baseline.schema_version != 2 {
        return Err(BenchError::BaselineHistory(format!(
            "expected schema version 2, got {}",
            baseline.schema_version
        )));
    }
    let accepted = |id: &str| {
        options.accept
            && (options.accept_fixtures.is_empty()
                || options.accept_fixtures.iter().any(|fixture| fixture == id))
    };
    if let Some(unknown) = options
        .accept_fixtures
        .iter()
        .find(|fixture| !run.fixtures.contains_key(*fixture))
    {
        return Err(BenchError::AcceptanceRefused(format!(
            "fixture {unknown} is not in the run"
        )));
    }
    let comparison = score(&run, &detached, &baseline, &accepted)?;
    if let Some(path) = options.expect_producer {
        let expected: BenchmarkProducer = serde_json::from_str(&read(path)?)?;
        if comparison.producer.as_ref() != Some(&expected) {
            return Err(BenchError::DetachedMismatch(format!(
                "benchmark producer differs from the identity in {}",
                path.display()
            )));
        }
    }
    if options.accept {
        let (order, reason, date) = options
            .order
            .zip(options.reason)
            .zip(options.date)
            .map(|((order, reason), date)| (order, reason, date))
            .ok_or(BenchError::MissingAcceptanceReason)?;
        if order != run.order {
            return Err(BenchError::AcceptanceRefused(format!(
                "accepting order {order} does not match run order {}",
                run.order
            )));
        }
        if !valid_date(date) {
            return Err(BenchError::AcceptanceRefused(format!(
                "date {date:?} is not YYYY-MM-DD"
            )));
        }
        if !comparison.noise_failures.is_empty()
            || !comparison.budget_failures.is_empty()
            || !comparison.memory_failures.is_empty()
            || !comparison.overhead_failures.is_empty()
            || !comparison.scaling_failures.is_empty()
            || !comparison.profile_failures.is_empty()
        {
            return Err(BenchError::AcceptanceRefused(format!(
                "absolute gate verdict is {}",
                comparison.verdict
            )));
        }
        let run_sha256 = hex::encode(Sha256::digest(read_bytes(options.run_path)?));
        for (id, fixture) in run.fixtures.iter().filter(|(id, _)| accepted(id)) {
            let acceptance = Acceptance {
                run_sha256: run_sha256.clone(),
                source_hash: source_hash(fixture).to_string(),
                order: order.to_string(),
                reason: reason.to_string(),
                date: date.to_string(),
                summary: baseline_summary(fixture),
            };
            let history = baseline
                .fixtures
                .entry(id.clone())
                .or_default()
                .entry(machine_class(fixture).to_string())
                .or_default();
            append_acceptance(history, acceptance, options.reset_milestone_entry);
        }
        write(options.baseline_path, serde_json::to_vec_pretty(&baseline)?)?;
    }
    if let Some(output) = options.output {
        write(output, serde_json::to_vec_pretty(&comparison)?)?;
    }
    Ok(comparison)
}

/// Points `fixture`'s milestone entry (the drift reference) at the acceptance of `run_sha256` on
/// every machine class whose history holds it, recording the change; returns those classes.
pub fn set_milestone_entry(
    baseline_path: &Path,
    fixture: &str,
    run_sha256: &str,
    order: &str,
    reason: &str,
    date: &str,
) -> Result<Vec<String>, BenchError> {
    validate_identifier("order", order)?;
    if !valid_date(date) {
        return Err(BenchError::AcceptanceRefused(format!(
            "date {date:?} is not YYYY-MM-DD"
        )));
    }
    let mut baseline: Baseline = serde_json::from_str(&read(baseline_path)?)?;
    let machines = baseline
        .fixtures
        .get_mut(fixture)
        .ok_or_else(|| BenchError::BaselineHistory(format!("fixture {fixture} has no baseline")))?;
    let mut classes = Vec::new();
    for (machine, history) in machines {
        if history.acceptance(run_sha256).is_err() {
            continue;
        }
        if history.milestone_entry_run_sha256 != run_sha256 {
            history.milestone_entry_changes.push(MilestoneEntryChange {
                from_run_sha256: history.milestone_entry_run_sha256.clone(),
                to_run_sha256: run_sha256.to_string(),
                order: order.to_string(),
                reason: reason.to_string(),
                date: date.to_string(),
            });
            history.milestone_entry_run_sha256 = run_sha256.to_string();
        }
        classes.push(machine.clone());
    }
    if classes.is_empty() {
        return Err(BenchError::BaselineHistory(format!(
            "no {fixture} history accepted run {run_sha256}"
        )));
    }
    write(baseline_path, serde_json::to_vec_pretty(&baseline)?)?;
    Ok(classes)
}

fn html_escape(value: &str) -> String {
    value
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

fn render_report(run: &BenchRun, baseline: &Baseline) -> (String, String) {
    let mut markdown = String::from(
        "# OpenGrid performance ledger\n\nGenerated deterministically by `opengrid bench report`; raw runs remain the authority.\n\n",
    );
    let mut html = String::from(
        "<!doctype html><meta charset=\"utf-8\"><title>OpenGrid performance</title>\
         <style>body{font:14px system-ui;max-width:1100px;margin:2rem auto}table{border-collapse:collapse}\
         th,td{border:1px solid #ccc;padding:.4rem;text-align:right}th:first-child,td:first-child{text-align:left}</style>\
         <h1>OpenGrid performance ledger</h1>",
    );
    for (id, fixture) in &run.fixtures {
        let history = baseline
            .fixtures
            .get(id)
            .and_then(|machines| machines.get(machine_class(fixture)));
        let accepted = history.and_then(|history| {
            history
                .acceptance(&history.current_accepted_run_sha256)
                .ok()
        });
        let entry = history
            .and_then(|history| history.acceptance(&history.milestone_entry_run_sha256).ok());
        markdown.push_str(&format!(
            "## `{id}`\n\nTotal median: {:.6} s (MAD {:.2}%). Peak RSS: {:.3} MiB. Budget: {:.3} s / {:.0} MiB. Current acceptance: `{}` — {}. Milestone entry: `{}` ({}).\n\n\
             | Stage | Rate | Median | MAD | Accepted |\n|---|---:|---:|---:|---:|\n",
            fixture.total_wall_s.median,
            100.0 * fixture.total_wall_s.relative_mad,
            fixture.peak_rss_mib,
            fixture.budget_wall_s,
            fixture.budget_peak_rss_mib,
            accepted.map_or("unaccepted", |value| value.order.as_str()),
            accepted.map_or("no baseline", |value| value.reason.as_str()),
            entry.map_or("none", |value| value.order.as_str()),
            entry.map_or("no baseline", |value| value.date.as_str()),
        ));
        html.push_str(&format!(
            "<h2>{}</h2><p>Total median: {:.6} s; peak RSS {:.3} MiB; budget {:.3} s / {:.0} MiB.</p>\
             <table><tr><th>Stage</th><th>Rate</th><th>Median</th><th>MAD</th><th>Accepted</th></tr>",
            html_escape(id),
            fixture.total_wall_s.median,
            fixture.peak_rss_mib,
            fixture.budget_wall_s,
            fixture.budget_peak_rss_mib
        ));
        for (stage_name, stage) in &fixture.stages {
            for (rate_name, rate) in &stage.rates {
                let accepted_rate = accepted
                    .and_then(|value| value.summary.stage_rates.get(stage_name))
                    .and_then(|rates| rates.get(rate_name))
                    .copied();
                let accepted_text = accepted_rate
                    .map(|value| format!("{value:.6}"))
                    .unwrap_or_else(|| "—".to_string());
                markdown.push_str(&format!(
                    "| {stage_name} | {rate_name} | {:.6} | {:.2}% | {accepted_text} |\n",
                    rate.median,
                    100.0 * rate.relative_mad
                ));
                html.push_str(&format!(
                    "<tr><td>{}</td><td>{}</td><td>{:.6}</td><td>{:.2}%</td><td>{accepted_text}</td></tr>",
                    html_escape(stage_name),
                    html_escape(rate_name),
                    rate.median,
                    100.0 * rate.relative_mad
                ));
            }
        }
        markdown.push_str("\n### Acceptance history\n\n| Machine class | Date | Order | Run SHA-256 | Source SHA-256 | Reason |\n|---|---|---|---|---|---|\n");
        html.push_str("</table><h3>Acceptance history</h3><table><tr><th>Machine class</th><th>Date</th><th>Order</th><th>Run SHA-256</th><th>Source SHA-256</th><th>Reason</th></tr>");
        if let Some(machines) = baseline.fixtures.get(id) {
            for (machine, history) in machines {
                for acceptance in &history.acceptances {
                    markdown.push_str(&format!(
                        "| `{machine}` | {} | `{}` | `{}` | `{}` | {} |\n",
                        acceptance.date,
                        acceptance.order,
                        acceptance.run_sha256,
                        acceptance.source_hash,
                        acceptance.reason.replace('|', "\\|")
                    ));
                    html.push_str(&format!(
                        "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>",
                        html_escape(machine),
                        html_escape(&acceptance.date),
                        html_escape(&acceptance.order),
                        html_escape(&acceptance.run_sha256),
                        html_escape(&acceptance.source_hash),
                        html_escape(&acceptance.reason)
                    ));
                }
            }
        }
        markdown.push('\n');
        html.push_str("</table>");
        let changes = baseline
            .fixtures
            .get(id)
            .into_iter()
            .flatten()
            .flat_map(|(machine, history)| {
                history
                    .milestone_entry_changes
                    .iter()
                    .map(move |change| (machine, change))
            })
            .collect::<Vec<_>>();
        if !changes.is_empty() {
            markdown.push_str("### Milestone entry changes\n\n| Machine class | Date | Order | From run | To run | Reason |\n|---|---|---|---|---|---|\n");
            html.push_str("<h3>Milestone entry changes</h3><table><tr><th>Machine class</th><th>Date</th><th>Order</th><th>From run</th><th>To run</th><th>Reason</th></tr>");
            for (machine, change) in changes {
                markdown.push_str(&format!(
                    "| `{machine}` | {} | `{}` | `{}` | `{}` | {} |\n",
                    change.date,
                    change.order,
                    change.from_run_sha256,
                    change.to_run_sha256,
                    change.reason.replace('|', "\\|")
                ));
                html.push_str(&format!(
                    "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>",
                    html_escape(machine),
                    html_escape(&change.date),
                    html_escape(&change.order),
                    html_escape(&change.from_run_sha256),
                    html_escape(&change.to_run_sha256),
                    html_escape(&change.reason)
                ));
            }
            markdown.push('\n');
            html.push_str("</table>");
        }
    }
    html.push_str("<p>Review aid only; JSON runs and baselines are authoritative.</p>");
    (markdown, html)
}

pub fn report(
    run_path: &Path,
    baseline_path: &Path,
    markdown_path: &Path,
    html_path: &Path,
) -> Result<(), BenchError> {
    let run: BenchRun = serde_json::from_str(&read(run_path)?)?;
    let baseline: Baseline = serde_json::from_str(&read(baseline_path)?)?;
    let (markdown, html) = render_report(&run, &baseline);
    write(markdown_path, markdown)?;
    write(html_path, html)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture() -> Fixture {
        Fixture {
            id: "fixture".to_string(),
            introduced: "M1".to_string(),
            kind: "openfoam-poly-mesh".to_string(),
            path: PathBuf::new(),
            operation: "quality".to_string(),
            threads: 1,
            repeats: 5,
            budget_wall_s: 2.0,
            budget_peak_rss_mib: DEFAULT_PEAK_RSS_MIB,
            expected_points: 0,
            expected_cells: 1_000_000,
            expected_faces: 1_000_000,
            expected_internal_faces: 0,
            expected_poly_mesh_sha256: String::new(),
            case: None,
            spec: None,
            refinement_factor: None,
            machine: None,
            row: None,
            passages: None,
            stage_repeats: BTreeMap::new(),
            write_repeats: 1,
            detached_control: true,
            notes: String::new(),
        }
    }

    fn record(pid: u32, total: f64, rate: f64, rss: f64) -> BenchSample {
        let perf = PerfRecord {
            process_id: pid,
            machine: MachineInfo {
                cpu_model: "Test CPU".to_string(),
                physical_cores: 8,
                memory_bytes: Some(16 * 1024 * 1024 * 1024),
                os_family: "test".to_string(),
                os_release: "1".to_string(),
                architecture: "arm64".to_string(),
                machine_class: "machine".to_string(),
            },
            build: BuildInfo {
                version: "0.1.0".to_string(),
                source_hash: "source".to_string(),
                rustc: "rustc".to_string(),
                profile: "release".to_string(),
                features: vec!["bench".to_string()],
                threads: 1,
            },
            input: InputCounts::default(),
            stages: vec![StagePerf {
                name: "audit_exact".to_string(),
                wall_s: rate,
                peak_rss_mib: rss,
                allocations: None,
                iterations: None,
                residual_history_hash: None,
                work: BTreeMap::from([("faces".to_string(), 1_000_000)]),
                rates: BTreeMap::from([("us_per_face".to_string(), rate)]),
            }],
            total_wall_s: total,
            budget_wall_s: Some(2.0),
            budget_exhausted: false,
        };
        BenchSample {
            perf,
            producer: None,
        }
    }

    fn run(attached: bool, totals: &[f64], rates: &[f64], rss: f64) -> BenchRun {
        let samples = totals
            .iter()
            .zip(rates)
            .enumerate()
            .map(|(index, (total, rate))| record(100 + index as u32, *total, *rate, rss))
            .collect();
        BenchRun {
            schema_version: 1,
            created_unix_s: 0,
            order: "order".to_string(),
            run_id: if attached { "attached" } else { "detached" }.to_string(),
            suite: "suite".to_string(),
            collector_attached: attached,
            paired_run_id: None,
            fixtures: BTreeMap::from([("fixture".to_string(), summarize(&fixture(), samples))]),
        }
    }

    fn acceptance(run_hash: &str, reason: &str) -> Acceptance {
        Acceptance {
            run_sha256: run_hash.to_string(),
            source_hash: "source".to_string(),
            order: "001-m1-rust-foundation".to_string(),
            reason: reason.to_string(),
            date: "2026-11-08".to_string(),
            summary: BaselineSummary {
                total_wall_s: 1.0,
                peak_rss_mib: 128.0,
                stage_rates: BTreeMap::from([(
                    "audit_exact".to_string(),
                    BTreeMap::from([("us_per_face".to_string(), 1.0)]),
                )]),
            },
        }
    }

    fn baseline() -> Baseline {
        let old = acceptance("old", "original reason");
        Baseline {
            schema_version: 2,
            fixtures: BTreeMap::from([(
                "fixture".to_string(),
                BTreeMap::from([(
                    "machine".to_string(),
                    MachineBaseline {
                        current_accepted_run_sha256: "old".to_string(),
                        milestone_entry_run_sha256: "old".to_string(),
                        acceptances: vec![old],
                        milestone_entry_changes: Vec::new(),
                    },
                )]),
            )]),
        }
    }

    /// A stage of [`with_stages`]: name, wall s, work, rates.
    type TestStage<'a> = (&'a str, f64, &'a [(&'a str, u64)], &'a [(&'a str, f64)]);

    /// A run whose fixture also holds `stages`, equal in every sample.
    fn with_stages(stages: &[TestStage]) -> BenchRun {
        let mut attached = run(true, &[1.0; 5], &[1.0; 5], 128.0);
        let fixture_run = attached.fixtures.get_mut("fixture").unwrap();
        let mut samples = fixture_run.samples.clone();
        for sample in &mut samples {
            for (name, wall_s, work, rates) in stages {
                sample.stages.push(StagePerf {
                    name: name.to_string(),
                    wall_s: *wall_s,
                    peak_rss_mib: 128.0,
                    allocations: None,
                    iterations: None,
                    residual_history_hash: None,
                    work: work.iter().map(|(k, v)| (k.to_string(), *v)).collect(),
                    rates: rates.iter().map(|(k, v)| (k.to_string(), *v)).collect(),
                });
            }
        }
        attached
            .fixtures
            .insert("fixture".to_string(), summarize(&fixture(), samples));
        attached
    }

    #[test]
    fn replicate_is_judged_from_two_passages_and_records_one_passage() {
        let detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        // time per call (ms) at p passages: a fixed setup, a per-passage cost, a superlinear term
        let judged = |fixed: f64, quadratic: f64| {
            let names: Vec<String> = (1..=14).map(replicate_stage).collect();
            let rates: Vec<[(&str, f64); 1]> = (1..=14)
                .map(|p| {
                    let t = fixed + 1.35 * p as f64 + quadratic * (p * p) as f64;
                    [("passages_per_s", 1e3 * p as f64 / t)]
                })
                .collect();
            let stages: Vec<TestStage> = names
                .iter()
                .zip(&rates)
                .map(|(name, rate)| (name.as_str(), 0.02, &[][..], &rate[..]))
                .collect();
            score(&with_stages(&stages), &detached, &baseline(), &|_| false).unwrap()
        };
        // a fixed setup of 18 % of a passage: one passage 17 % slower, recorded; 2–14 within 8 %
        let affine = judged(0.25, 0.0);
        assert_eq!(affine.verdict, "PASS");
        let scaling = &affine.replicate_scaling[0];
        assert_eq!(scaling.passages_per_s.len(), 14);
        assert_eq!(scaling.judged_from, 2);
        assert!((scaling.fixed_cost_ms - 0.25).abs() < 1e-9);
        assert!((scaling.per_passage_ms - 1.35).abs() < 1e-9);
        assert!(scaling.fit_residual < 1e-9 && scaling.spread < REPLICATE_FLATNESS_LIMIT);
        assert!(scaling.max_abs_deviation > 0.15);
        assert!(scaling.one_passage_note.is_some());
        assert!(
            judged(0.0, 0.0).replicate_scaling[0]
                .one_passage_note
                .is_none()
        );
        // a seam cost growing with the passages already merged is superlinear and not flat
        let superlinear = judged(0.0, 0.08);
        assert_eq!(superlinear.verdict, "FAIL");
        assert_eq!(superlinear.replicate_scaling[0].verdict, "FAIL");
        assert_eq!(superlinear.scaling_failures.len(), 2);
        // a setup as large as a passage stays affine but is not flat from two passages
        let unflat = judged(1.35, 0.0);
        assert_eq!(unflat.verdict, "FAIL");
        assert!(unflat.replicate_scaling[0].fit_residual < 1e-9);
        assert_eq!(unflat.scaling_failures.len(), 1);
        assert!(unflat.scaling_failures[0].contains("spread"));
        let none = score(&with_stages(&[]), &detached, &baseline(), &|_| false).unwrap();
        assert!(none.replicate_scaling.is_empty() && none.scaling_failures.is_empty());
    }

    #[test]
    fn the_interface_build_is_its_own_stage_in_the_comparison() {
        let detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        let attached = with_stages(&[(
            "interface",
            0.004,
            &[("faces", 2000)],
            &[("us_per_face", 2.0)],
        )]);
        let result = score(&attached, &detached, &baseline(), &|_| false).unwrap();
        assert_eq!(result.interface_stages.len(), 1);
        let stage = &result.interface_stages[0];
        assert_eq!((stage.fixture.as_str(), stage.faces), ("fixture", 2000));
        assert_eq!(stage.us_per_face_median, Some(2.0));
        assert!((stage.wall_s_median - 0.004).abs() < 1e-15);
    }

    #[test]
    fn the_suite_parses_and_its_m7_fixtures_load_their_machines() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let suite: Suite =
            toml::from_str(&read(&root.join("bench/fixtures.toml")).unwrap()).unwrap();
        let kinds = [
            "openfoam-poly-mesh",
            "oh-section",
            "writers",
            "oh-python",
            "cascade-python",
            "devset",
            "stack-3d",
            "machine",
            "replicate",
        ];
        for fixture in &suite.fixture {
            assert!(kinds.contains(&fixture.kind.as_str()), "{}", fixture.id);
        }
        let by_id = |id: &str| suite.fixture.iter().find(|f| f.id == id).unwrap();
        let production = machine_inputs(&root, by_id("stage35-ds3-l1")).unwrap();
        assert_eq!(production.spec.stations_m, [-0.025, 0.0435, 0.11]);
        assert_eq!(
            production
                .cases
                .iter()
                .map(|(case, _)| case.blade_count)
                .collect::<Vec<_>>(),
            [36, 46]
        );
        assert_eq!(by_id("stage35-ds3-l1").budget_wall_s, 120.0);
        let replicate = by_id("lsrr-r1-replicate-f0.445");
        let sector = machine_inputs(&root, replicate).unwrap();
        let k = sector
            .spec
            .rows
            .iter()
            .position(|row| row.id.as_deref() == replicate.row.as_deref())
            .unwrap();
        assert_eq!(sector.spec.rows[k].spec.refinement_factor, 0.445);
        assert_eq!(
            replicate.passages,
            Some(sector.spec.rows[k].passages as usize)
        );
        assert_eq!(by_id("lsrr-sector-f0.445").budget_wall_s, 600.0);
    }

    #[test]
    fn regression_direction_handles_cost_and_throughput_rates() {
        assert!((rate_regression(1.25, 1.0, "us_per_face") - 0.25).abs() < 1e-15);
        assert!((rate_regression(75.0, 100.0, "mb_per_s") - 0.25).abs() < 1e-15);
    }

    #[test]
    fn fixed_cost_law_accepts_amortized_rates_and_refuses_superlinear_ones() {
        let amortized = [(7413.0, 178.8), (14463.0, 261.2), (28818.0, 429.1)];
        let (a, b, residual) = fixed_cost_fit(&amortized);
        assert!(a > 90.0 && (b - 0.0117).abs() < 2e-4 && residual < 0.01);
        let superlinear = [(14252.0, 31.4), (28032.0, 62.9), (56622.0, 144.0)];
        let (a, _, residual) = fixed_cost_fit(&superlinear);
        assert_eq!(a, 0.0);
        assert!(residual > SCALING_FIT_LIMIT);
    }

    #[test]
    fn median_and_mad_are_deterministic() {
        let result = stats(&[1.0, 1.1, 0.9, 1.0, 1.0]);
        assert_eq!(result.median, 1.0);
        assert_eq!(result.mad, 0.0);
        assert_eq!(result.relative_mad, 0.0);
    }

    #[test]
    fn requires_distinct_fresh_child_processes() {
        let samples = vec![
            record(101, 1.0, 1.0, 100.0),
            record(102, 1.0, 1.0, 100.0),
            record(103, 1.0, 1.0, 100.0),
        ];
        assert!(validate_fresh_processes(&samples, 100).is_ok());
        let mut reused = samples.clone();
        reused[2].process_id = 101;
        assert!(validate_fresh_processes(&reused, 100).is_err());
        let mut parent = samples;
        parent[1].process_id = 100;
        assert!(validate_fresh_processes(&parent, 100).is_err());
    }

    #[test]
    fn writer_throughput_uses_six_percent_and_the_absolute_timer_floor() {
        let attached = run(true, &[1.0; 5], &[1.0; 5], 128.0);
        let mut stage = attached.fixtures["fixture"].stages["audit_exact"].clone();
        let mut rate = SampleStats {
            median: 100.0,
            mad: 30.0,
            relative_mad: 0.06,
        };
        stage.wall_s.mad = 0.001;
        for writer in ["write_openfoam", "write_su2", "write_cgns"] {
            assert!(!stage_rate_is_noisy(writer, "mb_per_s", &rate, &stage));
            assert!(stage_rate_is_noisy(writer, STAGE_PEAK_RATE, &rate, &stage));
        }
        assert!(stage_rate_is_noisy("non_writer", "mb_per_s", &rate, &stage));
        rate.relative_mad = 0.06 + f64::EPSILON;
        assert!(stage_rate_is_noisy("write_cgns", "mb_per_s", &rate, &stage));
        stage.wall_s.mad = 50e-6;
        assert!(!stage_rate_is_noisy(
            "write_cgns",
            "mb_per_s",
            &rate,
            &stage
        ));
        stage.wall_s.mad += f64::EPSILON;
        assert!(stage_rate_is_noisy("write_cgns", "mb_per_s", &rate, &stage));
    }

    #[test]
    fn writer_replay_requires_both_raw_measurements_and_its_summary() {
        let write = |attached: bool| {
            let mut result = run(attached, &[1.; 5], &[1.; 5], 128.);
            let mut raw = result.fixtures["fixture"].samples.clone();
            for (child, seconds) in raw.iter_mut().zip([0.10, 0.20, 0.30, 0.40, 0.50]) {
                let row = &mut child.stages[0];
                row.name = "write_cgns".into();
                row.wall_s = seconds;
                row.work = BTreeMap::from([("bytes".into(), 2_u64.pow(20))]);
                row.rates = stage_rates(seconds, &row.work);
            }
            result
                .fixtures
                .insert("fixture".into(), summarize(&fixture(), raw));
            result
        };
        let control = write(false);
        let mut probe = write(true);
        let compare =
            |left: &BenchRun, right: &BenchRun| score(left, right, &Baseline::default(), &|_| true);
        let outcome = compare(&probe, &control).unwrap();
        assert!(
            outcome
                .noise_failures
                .iter()
                .any(|s| s == "fixture:write_cgns:mb_per_s")
        );

        let source = probe.fixtures["fixture"].clone();
        for defect in [
            "dispersion",
            "wall_floor",
            "missing_summary",
            "first_child_bytes",
            "missing_child",
            "duplicate_child_stage",
        ] {
            let mut changed = source.clone();
            let summary = changed.stages.get_mut("write_cgns").unwrap();
            match defect {
                "dispersion" => summary.rates.get_mut("mb_per_s").unwrap().relative_mad = 0.,
                "wall_floor" => summary.wall_s.mad = 0.,
                "missing_summary" => {
                    summary.rates.remove("mb_per_s");
                }
                "first_child_bytes" => {
                    changed.samples[0].stages[0].work.insert("bytes".into(), 1);
                }
                "missing_child" => changed.samples[0].stages.clear(),
                _ => {
                    let row = changed.samples[0].stages[0].clone();
                    changed.samples[0].stages.push(row);
                }
            }
            probe.fixtures.insert("fixture".into(), changed);
            assert!(
                matches!(compare(&probe, &control), Err(BenchError::Fixture { .. })),
                "{defect}"
            );
        }
        let mut detached = control.clone();
        detached.fixtures.get_mut("fixture").unwrap().samples[0].stages[0].wall_s = 0.;
        assert!(matches!(
            compare(&write(true), &detached),
            Err(BenchError::Fixture { .. })
        ));
    }

    #[test]
    fn invalid_noise_is_not_performance_fail() {
        let attached = run(
            true,
            &[0.8, 0.9, 1.0, 1.1, 1.2],
            &[0.8, 0.9, 1.0, 1.1, 1.2],
            128.0,
        );
        let detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        let result = score(&attached, &detached, &baseline(), &|_| false).unwrap();
        assert_eq!(result.verdict, "INVALID_NOISE");
    }

    #[test]
    fn a_microsecond_stage_spreads_under_the_timer_floor_and_a_millisecond_one_does_not() {
        let detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        // 069's plan_machine: 0.25–0.5 µs, a fifth of its median apart (MAD 85 ns)
        let micro = run(
            true,
            &[1.0; 5],
            &[2.5e-7, 2.9e-7, 3.75e-7, 4.6e-7, 5.0e-7],
            128.0,
        );
        let stage = &micro.fixtures["fixture"].stages["audit_exact"];
        assert!(stage.rates["us_per_face"].relative_mad > NOISE_LIMIT);
        let result = score(&micro, &detached, &baseline(), &|_| false).unwrap();
        assert!(result.noise_failures.is_empty());
        assert_ne!(result.verdict, "INVALID_NOISE");
        // a 2 ms stage spreading by 150 µs (7.5 %) is above the floor and still judged
        let milli = run(
            true,
            &[1.0; 5],
            &[1.7e-3, 1.85e-3, 2.0e-3, 2.15e-3, 2.3e-3],
            128.0,
        );
        let result = score(&milli, &detached, &baseline(), &|_| false).unwrap();
        assert_eq!(result.verdict, "INVALID_NOISE");
        assert_eq!(
            result.noise_failures,
            vec!["fixture:audit_exact:us_per_face"]
        );
    }

    #[test]
    fn a_regression_of_microseconds_is_under_the_timer_floor_and_one_of_a_millisecond_is_not() {
        let detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        let accepted_at = |rate: f64| {
            let mut baseline = baseline();
            for history in baseline.fixtures.values_mut().flat_map(|c| c.values_mut()) {
                for acceptance in &mut history.acceptances {
                    acceptance.summary.stage_rates.insert(
                        "audit_exact".to_string(),
                        BTreeMap::from([("us_per_face".to_string(), rate)]),
                    );
                }
            }
            baseline
        };
        // 099's plan_machine: accepted at 0.375 µs, measured 1.6 µs (+330 %, 1.2 µs of wall)
        let micro = run(true, &[1.0; 5], &[1.6e-6; 5], 128.0);
        let result = score(&micro, &detached, &accepted_at(3.75e-7), &|_| false).unwrap();
        assert!(result.regressions.is_empty());
        assert_eq!(result.verdict, "PASS");
        // a 1 ms stage 30 % slower adds 300 µs and is judged
        let milli = run(true, &[1.0; 5], &[1.3e-3; 5], 128.0);
        let result = score(&milli, &detached, &accepted_at(1e-3), &|_| false).unwrap();
        assert_eq!(result.verdict, "FAIL");
        assert!(
            result
                .regressions
                .iter()
                .any(|regression| regression.stage == "audit_exact")
        );
    }

    #[test]
    fn collector_overhead_point_nine_percent_passes_and_one_point_one_fails() {
        let detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        let pass = run(true, &[1.009; 5], &[1.0; 5], 128.0);
        let fail = run(true, &[1.011; 5], &[1.0; 5], 128.0);
        assert_eq!(
            score(&pass, &detached, &baseline(), &|_| false)
                .unwrap()
                .verdict,
            "PASS"
        );
        let result = score(&fail, &detached, &baseline(), &|_| false).unwrap();
        assert_eq!(result.verdict, "FAIL");
        assert_eq!(result.instrumentation_overhead[0].verdict, "FAIL");
        assert_eq!(result.pooled_overhead.unwrap().verdict, "FAIL");
        assert_eq!(result.overhead_failures.len(), 2);
    }

    #[test]
    fn an_overhead_within_its_samples_spread_is_unresolved_not_failed() {
        let detached = run(false, &[0.98, 1.0, 1.02, 0.99, 1.01], &[1.0; 5], 128.0);
        let attached = run(true, &[0.996, 1.016, 1.036, 1.0, 1.03], &[1.0; 5], 128.0);
        let result = score(&attached, &detached, &baseline(), &|_| false).unwrap();
        let row = &result.instrumentation_overhead[0];
        assert!(row.relative_overhead > OVERHEAD_LIMIT);
        assert!(row.relative_overhead - OVERHEAD_RESOLUTION * row.standard_error < OVERHEAD_LIMIT);
        assert_eq!(row.verdict, "UNRESOLVED");
        assert!(result.overhead_failures.is_empty());
        assert_eq!(result.pooled_overhead.unwrap().verdict, "UNRESOLVED");
        assert_eq!(result.verdict, "INVALID_NOISE");
    }

    #[test]
    fn the_pooled_overhead_resolves_what_single_fixtures_cannot() {
        let row = |overhead: f64, standard_error: f64| InstrumentationOverhead {
            fixture: "fixture".to_string(),
            attached_median_s: 1.0 + overhead,
            detached_median_s: 1.0,
            relative_overhead: overhead,
            standard_error,
            limit: OVERHEAD_LIMIT,
            verdict: if overhead > OVERHEAD_LIMIT {
                "UNRESOLVED"
            } else {
                "PASS"
            }
            .to_string(),
        };
        let scattered: Vec<_> = [0.016, -0.008, 0.011, 0.002, -0.012, 0.004, 0.001, 0.0]
            .into_iter()
            .map(|overhead| row(overhead, 0.01))
            .collect();
        let pooled = pooled_overhead(&scattered).unwrap();
        assert_eq!(pooled.fixtures, 8);
        assert!((pooled.standard_error - 0.01 / 8_f64.sqrt()).abs() < 1e-12);
        assert_eq!(pooled.verdict, "PASS");

        let systematic: Vec<_> = (0..8).map(|_| row(0.02, 0.01)).collect();
        assert_eq!(pooled_overhead(&systematic).unwrap().verdict, "FAIL");

        let mut excluded = scattered.clone();
        excluded[0].verdict = "NOT_APPLICABLE".to_string();
        assert_eq!(pooled_overhead(&excluded).unwrap().fixtures, 7);
        assert!(pooled_overhead(&[]).is_none());
    }

    #[test]
    fn synthetic_twenty_five_percent_and_memory_records_fail() {
        let detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        let rate = run(true, &[1.0; 5], &[1.25; 5], 128.0);
        let result = score(&rate, &detached, &baseline(), &|_| false).unwrap();
        assert_eq!(result.verdict, "FAIL");
        assert!(result.regressions.iter().any(|row| row.verdict == "FAIL"));

        let memory = run(true, &[1.0; 5], &[1.0; 5], DEFAULT_PEAK_RSS_MIB + 0.001);
        let result = score(&memory, &detached, &baseline(), &|_| false).unwrap();
        assert_eq!(result.verdict, "FAIL");
        assert_eq!(result.memory_failures.len(), 1);
    }

    #[test]
    fn stage_memory_is_judged_like_time_above_the_allocator_floor() {
        for key in STAGE_PEAK_RATES {
            judge_stage_memory(key);
        }
    }

    #[test]
    fn a_heap_peak_is_never_judged_against_a_footprint_baseline() {
        let mut attached = run(true, &[1.0; 5], &[1.0; 5], 128.0);
        let fixture_run = attached.fixtures.get_mut("fixture").unwrap();
        for sample in &mut fixture_run.samples {
            sample.stages[0]
                .rates
                .insert(STAGE_HEAP_PEAK_RATE.to_string(), 400.0);
        }
        let samples = fixture_run.samples.clone();
        attached
            .fixtures
            .insert("fixture".to_string(), summarize(&fixture(), samples));
        let mut accepted = baseline();
        accepted
            .fixtures
            .get_mut("fixture")
            .and_then(|machines| machines.get_mut("machine"))
            .unwrap()
            .acceptances[0]
            .summary
            .stage_rates
            .get_mut("audit_exact")
            .unwrap()
            .insert(STAGE_PEAK_RATE.to_string(), 100.0);
        let detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        let result = score(&attached, &detached, &accepted, &|_| false).unwrap();
        assert_eq!(result.verdict, "FAIL");
        assert_eq!(result.memory_failures.len(), 3);
        assert_eq!(
            result
                .memory_failures
                .iter()
                .filter(|failure| failure.contains(":peak_mib required by")
                    && failure.contains("0/5 samples"))
                .count(),
            2
        );
        assert!(result.retired_memory_rates.is_empty());
        assert_eq!(result.unbaselined_memory_rates.len(), 2);
        assert!(
            result
                .unbaselined_memory_rates
                .iter()
                .all(|note| note.contains("heap_peak_mib"))
        );
        assert!(result.regressions.is_empty());
    }

    #[cfg(feature = "bench")]
    #[test]
    fn only_the_process_with_the_installed_probe_marks_its_native_records() {
        // The probe is process-wide and cannot be uninstalled; isolate it from other unit tests.
        const CHILD: &str = "OPENGRID_D127_PROBE_TEST_CHILD";
        if std::env::var_os(CHILD).is_none() {
            let output = Command::new(std::env::current_exe().unwrap())
                .args(["--exact","bench::tests::only_the_process_with_the_installed_probe_marks_its_native_records","--nocapture"])
                .env(CHILD,"1").output().unwrap();
            assert!(
                output.status.success(),
                "{}",
                String::from_utf8_lossy(&output.stderr)
            );
            println!("{}", String::from_utf8_lossy(&output.stdout));
            return;
        }
        assert_eq!(bench_build(&fixture()).features, ["bench"]);
        opengrid_io::install_heap_probe(opengrid_io::HeapProbe {
            sample: crate::heap_sample,
            restart: crate::heap_restart,
        });
        let build = bench_build(&fixture());
        assert_eq!(build.features, ["bench", D127_HEAP_PROBE]);
        let collector = PerfCollector::new(build, InputCounts::default());
        {
            let _guard = collector.stage("heap_test", BTreeMap::new());
            black_box(vec![0_u8; 8192]);
        }
        let record = collector.finish(None);
        let rates = &record.stages[0].rates;
        assert!(rates[STAGE_HEAP_PEAK_RATE] > 0.);
        assert!(!rates.contains_key(STAGE_PEAK_RATE));
        println!(
            "D127_NATIVE_PROOF {}",
            serde_json::to_string(&record).unwrap()
        );
    }

    fn mark_d127(run: &mut BenchRun) {
        let (other_id, pid_offset) = if run.collector_attached {
            ("detached", 0)
        } else {
            ("attached", 100)
        };
        run.paired_run_id = Some(other_id.to_string());
        let fixture = run.fixtures.get_mut("fixture").unwrap();
        for sample in &mut fixture.samples {
            sample.process_id += pid_offset;
            sample.input.fixture_id = Some(fixture.id.clone());
            sample.build.features.push(D127_HEAP_PROBE.to_string());
            sample.build.source_hash = "a".repeat(64);
        }
    }

    #[test]
    fn d127_requires_reciprocal_runs_and_fresh_processes_across_the_pair() {
        let mut attached = run(true, &[1.; 5], &[1.; 5], 128.);
        let mut detached = run(false, &[1.; 5], &[1.; 5], 128.);
        // Legacy records commonly have neither link and only validate PIDs within one run.
        let old = score(&attached, &detached, &baseline(), &|_| false).unwrap();
        assert_eq!(old.verdict, "PASS");
        assert!(!old.interleaved_control);

        let mut samples = attached.fixtures["fixture"].samples.clone();
        for sample in &mut samples {
            sample.stages[0]
                .rates
                .insert(STAGE_HEAP_PEAK_RATE.into(), 100.);
        }
        attached
            .fixtures
            .insert("fixture".into(), summarize(&fixture(), samples));
        mark_d127(&mut attached);
        mark_d127(&mut detached);
        let mut historical = baseline();
        historical
            .fixtures
            .get_mut("fixture")
            .unwrap()
            .get_mut("machine")
            .unwrap()
            .acceptances[0]
            .summary
            .stage_rates
            .get_mut("audit_exact")
            .unwrap()
            .insert(STAGE_PEAK_RATE.into(), 100.);
        let compare = |a: &BenchRun, d: &BenchRun| score(a, d, &historical, &|_| false);
        let positive = compare(&attached, &detached).unwrap();
        assert_eq!(positive.verdict, "PASS_WITH_NOTES");
        assert_eq!(positive.retired_memory_rates.len(), 2);

        let mut collision = detached.clone();
        collision.fixtures.get_mut("fixture").unwrap().samples[1].process_id =
            attached.fixtures["fixture"].samples[3].process_id;
        let reused = compare(&attached, &collision).unwrap();
        assert_eq!(reused.verdict, "FAIL");
        assert!(
            reused
                .memory_failures
                .iter()
                .any(|message| message.contains("reuse process"))
        );
        assert!(reused.retired_memory_rates.is_empty());

        let mut separate_a = attached.clone();
        let mut separate_d = detached.clone();
        separate_a.paired_run_id = None;
        separate_d.paired_run_id = None;
        let unpaired = compare(&separate_a, &separate_d).unwrap();
        assert_eq!(unpaired.verdict, "FAIL");
        assert!(
            unpaired
                .memory_failures
                .iter()
                .any(|message| message.contains("reciprocal"))
        );
        assert!(unpaired.retired_memory_rates.is_empty());
        assert!(matches!(
            compare(&separate_a, &detached),
            Err(BenchError::DetachedMismatch(_))
        ));

        let mut self_a = attached.clone();
        let mut self_d = detached.clone();
        self_d.run_id = self_a.run_id.clone();
        self_a.paired_run_id = Some(self_a.run_id.clone());
        self_d.paired_run_id = Some(self_a.run_id.clone());
        assert_eq!(compare(&self_a, &self_d).unwrap().verdict, "FAIL");
    }

    #[test]
    fn selective_first_acceptance_rejects_noise_masked_by_a_missing_other_reference() {
        let dir = tempfile::tempdir().unwrap();
        let run_path = dir.path().join("attached.json");
        let detached_run_path = dir.path().join("detached.json");
        let baseline_path = dir.path().join("baseline.json");
        let initial = baseline();
        let original_bytes = serde_json::to_vec_pretty(&initial).unwrap();
        fs::write(&baseline_path, &original_bytes).unwrap();

        let make = |attached: bool, totals: &[f64]| {
            let mut halves = run(attached, totals, &[1.; 5], 128.);
            let fresh = halves.fixtures.remove("fixture").unwrap();
            let other = run(attached, &[1.; 5], &[1.; 5], 128.)
                .fixtures
                .remove("fixture")
                .unwrap();
            for (name, mut row) in [("fresh", fresh), ("unselected", other)] {
                row.id = name.into();
                for sample in &mut row.samples {
                    sample.input.fixture_id = Some(name.into());
                }
                halves.fixtures.insert(name.into(), row);
            }
            halves
        };
        let detached = make(false, &[1.; 5]);
        fs::write(&detached_run_path, serde_json::to_vec(&detached).unwrap()).unwrap();
        let noisy = make(true, &[0.8, 0.9, 1., 1.1, 1.2]);
        fs::write(&run_path, serde_json::to_vec(&noisy).unwrap()).unwrap();
        let masked = score(&noisy, &detached, &initial, &|name| name == "fresh").unwrap();
        assert_eq!(masked.verdict, "FAIL");
        assert!(
            masked
                .noise_failures
                .iter()
                .any(|failure| failure == "fresh:total")
        );
        assert_eq!(masked.missing_baselines, ["unselected:machine"]);
        let selected = ["fresh".to_string()];
        let options = || CompareOptions {
            run_path: &run_path,
            detached_run_path: &detached_run_path,
            expect_producer: None,
            baseline_path: &baseline_path,
            accept: true,
            accept_fixtures: &selected,
            reset_milestone_entry: false,
            order: Some("order"),
            reason: Some("test first fixture acceptance"),
            date: Some("2026-11-26"),
            output: None,
        };
        assert!(matches!(
            compare(options()),
            Err(BenchError::AcceptanceRefused(_))
        ));
        assert_eq!(fs::read(&baseline_path).unwrap(), original_bytes);

        fs::write(
            &run_path,
            serde_json::to_vec(&make(true, &[1.; 5])).unwrap(),
        )
        .unwrap();
        let clean = compare(options()).unwrap();
        assert!(clean.noise_failures.is_empty());
        assert_eq!(clean.missing_baselines, ["unselected:machine"]);
        let stored: Baseline = serde_json::from_slice(&fs::read(&baseline_path).unwrap()).unwrap();
        assert_eq!(stored.fixtures["fixture"], initial.fixtures["fixture"]);
        let first = &stored.fixtures["fresh"]["machine"];
        assert_eq!(first.acceptances.len(), 1);
        assert_eq!(
            first.current_accepted_run_sha256,
            first.milestone_entry_run_sha256
        );
        assert!(!stored.fixtures.contains_key("unselected"));
    }

    fn judge_stage_memory(key: &str) {
        let with_peaks = |peaks: &[f64]| -> BenchRun {
            let mut attached = run(true, &[1.0; 5], &[1.0; 5], 128.0);
            let fixture_run = attached.fixtures.get_mut("fixture").unwrap();
            for (sample, peak) in fixture_run.samples.iter_mut().zip(peaks) {
                sample.stages[0].rates.insert(key.to_string(), *peak);
            }
            let samples = fixture_run.samples.clone();
            attached
                .fixtures
                .insert("fixture".to_string(), summarize(&fixture(), samples));
            if key == STAGE_HEAP_PEAK_RATE {
                mark_d127(&mut attached);
            }
            attached
        };
        let mut accepted = baseline();
        let history = accepted
            .fixtures
            .get_mut("fixture")
            .and_then(|machines| machines.get_mut("machine"))
            .unwrap();
        history.acceptances[0]
            .summary
            .stage_rates
            .get_mut("audit_exact")
            .unwrap()
            .insert(key.to_string(), 100.0);
        let mut detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        if key == STAGE_HEAP_PEAK_RATE {
            mark_d127(&mut detached);
        }
        let judge = |peaks: &[f64]| score(&with_peaks(peaks), &detached, &accepted, &|_| false);

        let spread_within_floor = judge(&[80.0, 90.0, 100.0, 110.0, 120.0]).unwrap();
        assert_eq!(spread_within_floor.verdict, "PASS");
        let spread_above_floor = judge(&[60.0, 80.0, 100.0, 120.0, 140.0]).unwrap();
        assert_eq!(spread_above_floor.verdict, "INVALID_NOISE");
        assert_eq!(
            spread_above_floor.noise_failures,
            vec![format!("fixture:audit_exact:{key}")]
        );

        let growth_within_floor = judge(&[116.0; 5]).unwrap();
        assert_eq!(growth_within_floor.verdict, "PASS");
        assert!(growth_within_floor.regressions.is_empty());
        let growth_above_floor = judge(&[130.0; 5]).unwrap();
        assert_eq!(growth_above_floor.verdict, "FAIL");
        assert!(
            growth_above_floor.regressions.iter().any(|row| {
                row.rate == key && row.verdict == "FAIL" && row.stage == "audit_exact"
            })
        );
    }

    #[test]
    fn oracle_native_wall_is_recorded_but_never_gated() {
        let mut attached = run(true, &[1.0; 5], &[1.0; 5], 128.0);
        for sample in &mut attached.fixtures.get_mut("fixture").unwrap().samples {
            let wall_s = 3.0 + 0.5 * sample.process_id as f64;
            sample.stages.push(StagePerf {
                name: "oracle_native".to_string(),
                wall_s,
                peak_rss_mib: 128.0,
                allocations: None,
                iterations: None,
                residual_history_hash: None,
                work: BTreeMap::new(),
                rates: BTreeMap::from([("us_per_check".to_string(), 1e6)]),
            });
        }
        let samples = attached.fixtures["fixture"].samples.clone();
        attached
            .fixtures
            .insert("fixture".to_string(), summarize(&fixture(), samples));
        let detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        let result = score(&attached, &detached, &baseline(), &|_| false).unwrap();
        assert_eq!(result.verdict, "PASS");
        assert!(result.gate_exclusions.contains_key("oracle_native"));
        assert_eq!(result.excluded_stages.len(), 1);
        assert_eq!(result.excluded_stages[0].stage, "oracle_native");
        assert!(result.noise_failures.is_empty());
    }

    #[test]
    fn benchmark_pair_identifies_the_cli_and_the_loaded_python_extension() {
        let mut attached = run(true, &[1.0; 3], &[1.0; 3], 128.0);
        let mut detached = run(false, &[1.0; 3], &[1.0; 3], 128.0);
        assert_eq!(check_producers(&attached, &detached).unwrap(), None); // Original raw format.
        let cli = "1".repeat(64);
        let extension = "2".repeat(64);
        for half in [&mut attached, &mut detached] {
            let native = half.fixtures.get_mut("fixture").unwrap();
            for sample in &mut native.samples {
                sample.producer = Some(BenchmarkProducer {
                    cli_sha256: cli.clone(),
                    python_extension_sha256: None,
                });
            }
            let mut python = native.clone();
            python.id = "python".into();
            for sample in &mut python.samples {
                sample.stages[0].name = "py_boundary".into();
                sample.producer.as_mut().unwrap().python_extension_sha256 = Some(extension.clone());
            }
            half.fixtures.insert("python".into(), python);
        }
        assert_eq!(
            check_producers(&attached, &detached).unwrap(),
            Some(BenchmarkProducer {
                cli_sha256: cli,
                python_extension_sha256: Some(extension.clone())
            })
        );
        let check_changed = |id: &str, producer: Option<BenchmarkProducer>| {
            let mut changed = detached.clone();
            changed.fixtures.get_mut(id).unwrap().samples[1].producer = producer;
            assert!(matches!(
                score(&attached, &changed, &baseline(), &|_| false),
                Err(BenchError::DetachedMismatch(_))
            ));
        };
        let original = detached.fixtures["python"].samples[1]
            .producer
            .as_ref()
            .unwrap();
        check_changed(
            "python",
            Some(BenchmarkProducer {
                python_extension_sha256: Some("3".repeat(64)),
                ..original.clone()
            }),
        );
        check_changed(
            "python",
            Some(BenchmarkProducer {
                python_extension_sha256: None,
                ..original.clone()
            }),
        );
        check_changed(
            "fixture",
            Some(BenchmarkProducer {
                cli_sha256: "3".repeat(64),
                python_extension_sha256: None,
            }),
        );
        check_changed("fixture", None);
    }

    #[test]
    fn debug_profile_is_rejected() {
        let mut attached = run(true, &[1.0; 5], &[1.0; 5], 128.0);
        attached.fixtures.get_mut("fixture").unwrap().samples[0]
            .build
            .profile = "debug".to_string();
        let detached = run(false, &[1.0; 5], &[1.0; 5], 128.0);
        let result = score(&attached, &detached, &baseline(), &|_| false).unwrap();
        assert_eq!(result.verdict, "FAIL");
        assert_eq!(result.profile_failures, vec!["fixture"]);
    }

    #[test]
    fn baseline_history_is_append_only_and_report_is_deterministic() {
        let mut baseline = baseline();
        let history = baseline
            .fixtures
            .get_mut("fixture")
            .unwrap()
            .get_mut("machine")
            .unwrap();
        let mut next = acceptance("new", "hardening reason");
        next.order = "003-m1-portability-telemetry-hardening".to_string();
        next.date = "2026-11-09".to_string();
        append_acceptance(history, next, false);
        assert_eq!(history.acceptances.len(), 2);
        assert_eq!(history.acceptances[0].reason, "original reason");
        assert_eq!(history.current_accepted_run_sha256, "new");
        assert_eq!(history.milestone_entry_run_sha256, "old");

        let run = run(true, &[1.0; 5], &[1.0; 5], 128.0);
        let first = render_report(&run, &baseline);
        let second = render_report(&run, &baseline);
        assert_eq!(first, second);
        assert!(first.0.contains("original reason"));
        assert!(first.0.contains("hardening reason"));
    }

    #[test]
    fn run_interleaves_attached_and_detached_children_and_pairs_the_halves() {
        let directory = tempfile::tempdir().unwrap();
        let suite = directory.path().join("bench/fixtures.toml");
        fs::create_dir_all(suite.parent().unwrap()).unwrap();
        let fixture = |id: &str| {
            format!(
                "[[fixture]]\nid = \"{id}\"\nintroduced = \"M1\"\nkind = \"openfoam-poly-mesh\"\n\
                 path = \".\"\noperation = \"quality\"\nthreads = 1\nrepeats = 3\n\
                 budget_wall_s = 2.0\nnotes = \"\"\n"
            )
        };
        fs::write(
            &suite,
            format!(
                "schema_version = 1\n{}{}",
                fixture("first"),
                fixture("second")
            ),
        )
        .unwrap();
        let mut calls = Vec::new();
        let runs = run_interleaved(
            &suite,
            &directory.path().join("raw"),
            "order",
            "run",
            &mut |_, fixture, repeat, attached, _| {
                calls.push((fixture.id.clone(), repeat, attached));
                Ok(record(1000 + calls.len() as u32, 1.0, 1.0, 128.0))
            },
        )
        .unwrap();
        let expected = ["first", "second"]
            .into_iter()
            .flat_map(|id| {
                (0..3).flat_map(move |repeat| {
                    [true, false].map(|attached| (id.to_string(), repeat, attached))
                })
            })
            .collect::<Vec<_>>();
        assert_eq!(calls, expected);
        let ((attached, attached_path), (detached, detached_path)) = (&runs[0], &runs[1]);
        assert!(attached.collector_attached && !detached.collector_attached);
        assert_eq!(attached.paired_run_id.as_deref(), Some("run-detached"));
        assert_eq!(detached.paired_run_id.as_deref(), Some("run-attached"));
        assert!(attached_path.ends_with("raw/order/run-attached/run.json"));
        assert!(detached_path.ends_with("raw/order/run-detached/run.json"));
        assert_eq!(attached.fixtures["second"].samples.len(), 3);

        let pair = score(attached, detached, &Baseline::default(), &|_| true).unwrap();
        assert!(pair.interleaved_control);
        let mut foreign = detached.clone();
        foreign.run_id = "other-detached".to_string();
        foreign.paired_run_id = Some("other-attached".to_string());
        assert!(matches!(
            score(attached, &foreign, &Baseline::default(), &|_| true),
            Err(BenchError::DetachedMismatch(_))
        ));
        let separate = score(
            &run(true, &[1.0; 5], &[1.0; 5], 128.0),
            &run(false, &[1.0; 5], &[1.0; 5], 128.0),
            &baseline(),
            &|_| false,
        )
        .unwrap();
        assert!(!separate.interleaved_control);
    }

    #[test]
    fn milestone_entry_moves_only_to_an_accepted_run_and_is_recorded() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("baseline.json");
        let mut baseline = baseline();
        let history = baseline
            .fixtures
            .get_mut("fixture")
            .unwrap()
            .get_mut("machine")
            .unwrap();
        append_acceptance(history, acceptance("new", "later reason"), false);
        history.milestone_entry_run_sha256 = "stale".to_string();
        history.acceptances.push(acceptance("stale", "stale entry"));
        fs::write(&path, serde_json::to_vec_pretty(&baseline).unwrap()).unwrap();

        let refuse = |run: &str| {
            set_milestone_entry(&path, "fixture", run, "037-order", "reason", "2026-11-13")
                .unwrap_err()
        };
        assert!(matches!(refuse("unknown"), BenchError::BaselineHistory(_)));
        assert!(matches!(
            set_milestone_entry(&path, "fixture", "old", "037-order", "reason", "13/11/2026"),
            Err(BenchError::AcceptanceRefused(_))
        ));

        let classes = set_milestone_entry(
            &path,
            "fixture",
            "new",
            "037-order",
            "entry is the later acceptance",
            "2026-11-13",
        )
        .unwrap();
        assert_eq!(classes, vec!["machine"]);
        let written: Baseline = serde_json::from_str(&fs::read_to_string(&path).unwrap()).unwrap();
        let history = &written.fixtures["fixture"]["machine"];
        assert_eq!(history.milestone_entry_run_sha256, "new");
        assert_eq!(history.current_accepted_run_sha256, "new");
        assert_eq!(history.acceptances.len(), 3);
        assert_eq!(
            history.milestone_entry_changes,
            vec![MilestoneEntryChange {
                from_run_sha256: "stale".to_string(),
                to_run_sha256: "new".to_string(),
                order: "037-order".to_string(),
                reason: "entry is the later acceptance".to_string(),
                date: "2026-11-13".to_string(),
            }]
        );
        let report = render_report(&run(true, &[1.0; 5], &[1.0; 5], 128.0), &written).0;
        assert!(report.contains("Milestone entry: `001-m1-rust-foundation`"));
        assert!(report.contains("| `machine` | 2026-11-13 | `037-order` | `stale` | `new` |"));
    }
}
