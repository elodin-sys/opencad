use std::collections::BTreeMap;
#[cfg(target_os = "linux")]
use std::collections::BTreeSet;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Instant;

#[cfg(target_os = "linux")]
use std::fs;
#[cfg(test)]
use std::time::Duration;

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tracing::span::EnteredSpan;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct MachineInfo {
    pub cpu_model: String,
    pub physical_cores: usize,
    pub memory_bytes: Option<u64>,
    pub os_family: String,
    pub os_release: String,
    pub architecture: String,
    pub machine_class: String,
}

impl MachineInfo {
    /// The machine, probed once per process.
    pub fn detect() -> Self {
        static MACHINE: OnceLock<MachineInfo> = OnceLock::new();
        MACHINE.get_or_init(Self::probe).clone()
    }

    fn probe() -> Self {
        let cpu_model = normalize_identity_text(&cpu_model());
        let physical_cores = physical_cores();
        let memory_bytes = memory_bytes();
        let os_family = std::env::consts::OS.to_string();
        let os_release = normalize_identity_text(&os_release());
        let architecture = normalized_architecture().to_string();
        let identity = BTreeMap::from([
            ("architecture", serde_json::json!(architecture)),
            ("cpu_model", serde_json::json!(cpu_model)),
            ("memory_bytes", serde_json::json!(memory_bytes)),
            ("os_family", serde_json::json!(os_family)),
            ("os_release", serde_json::json!(os_release)),
            ("physical_cores", serde_json::json!(physical_cores)),
        ]);
        let canonical_json =
            serde_json::to_vec(&identity).expect("machine identity is JSON serializable");
        let machine_class = hex::encode(Sha256::digest(canonical_json));
        Self {
            cpu_model,
            physical_cores,
            memory_bytes,
            os_family,
            os_release,
            architecture,
            machine_class,
        }
    }
}

fn normalize_identity_text(value: &str) -> String {
    value
        .replace("(R)", "")
        .replace("(TM)", "")
        .replace(['®', '™'], "")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

fn cpu_model() -> String {
    #[cfg(target_os = "macos")]
    {
        if let Ok(output) = Command::new("/usr/sbin/sysctl")
            .args(["-n", "machdep.cpu.brand_string"])
            .output()
        {
            let value = String::from_utf8_lossy(&output.stdout).trim().to_string();
            if !value.is_empty() {
                return value;
            }
        }
    }
    #[cfg(target_os = "linux")]
    {
        if let Ok(contents) = fs::read_to_string("/proc/cpuinfo")
            && let Some(value) = contents.lines().find_map(|line| {
                line.strip_prefix("model name")
                    .and_then(|rest| rest.split_once(':'))
                    .map(|(_, value)| value.trim().to_string())
            })
        {
            return value;
        }
    }
    "unknown".to_string()
}

/// The machine's physical memory, where the platform reports it.
pub fn memory_bytes() -> Option<u64> {
    #[cfg(target_os = "macos")]
    {
        let output = Command::new("/usr/sbin/sysctl")
            .args(["-n", "hw.memsize"])
            .output()
            .ok()?;
        return String::from_utf8_lossy(&output.stdout).trim().parse().ok();
    }
    #[cfg(target_os = "linux")]
    {
        let contents = fs::read_to_string("/proc/meminfo").ok()?;
        return contents.lines().find_map(|line| {
            let value = line.strip_prefix("MemTotal:")?.split_whitespace().next()?;
            value.parse::<u64>().ok().map(|kib| kib * 1024)
        });
    }
    #[allow(unreachable_code)]
    None
}

fn physical_cores() -> usize {
    #[cfg(target_os = "macos")]
    {
        if let Ok(output) = Command::new("/usr/sbin/sysctl")
            .args(["-n", "hw.physicalcpu"])
            .output()
            && output.status.success()
            && let Ok(value) = String::from_utf8_lossy(&output.stdout).trim().parse()
        {
            return value;
        }
    }
    #[cfg(target_os = "linux")]
    {
        if let Ok(contents) = fs::read_to_string("/proc/cpuinfo") {
            let mut cores = BTreeSet::new();
            for processor in contents.split("\n\n") {
                let mut physical = "0";
                let mut core = None;
                for line in processor.lines() {
                    if let Some((key, value)) = line.split_once(':') {
                        match key.trim() {
                            "physical id" => physical = value.trim(),
                            "core id" => core = Some(value.trim()),
                            _ => {}
                        }
                    }
                }
                if let Some(core) = core {
                    cores.insert((physical.to_string(), core.to_string()));
                }
            }
            if !cores.is_empty() {
                return cores.len();
            }
        }
    }
    std::thread::available_parallelism().map_or(1, usize::from)
}

fn os_release() -> String {
    #[cfg(target_os = "macos")]
    {
        if let Ok(output) = Command::new("/usr/bin/sw_vers")
            .arg("-productVersion")
            .output()
            && output.status.success()
        {
            let value = String::from_utf8_lossy(&output.stdout).trim().to_string();
            if !value.is_empty() {
                return value;
            }
        }
    }
    #[cfg(target_os = "linux")]
    {
        if let Ok(contents) = fs::read_to_string("/etc/os-release")
            && let Some(value) = contents.lines().find_map(|line| {
                line.strip_prefix("VERSION_ID=")
                    .map(|value| value.trim_matches('"').to_string())
            })
            && !value.is_empty()
        {
            return value;
        }
    }
    Command::new("uname")
        .arg("-r")
        .output()
        .ok()
        .filter(|output| output.status.success())
        .map(|output| String::from_utf8_lossy(&output.stdout).trim().to_string())
        .filter(|value| !value.is_empty())
        .unwrap_or_else(|| "unknown".to_string())
}

fn normalized_architecture() -> &'static str {
    match std::env::consts::ARCH {
        "aarch64" => "arm64",
        architecture => architecture,
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct BuildInfo {
    pub version: String,
    pub source_hash: String,
    pub rustc: String,
    pub profile: String,
    pub features: Vec<String>,
    pub threads: usize,
}

impl BuildInfo {
    pub fn current(threads: usize, features: Vec<String>) -> Self {
        // Probed once per process: the compiler and the source tree.
        static TOOLCHAIN: OnceLock<(String, String)> = OnceLock::new();
        let (rustc, source_hash) = TOOLCHAIN.get_or_init(|| {
            let rustc = Command::new("rustc")
                .arg("--version")
                .output()
                .ok()
                .filter(|output| output.status.success())
                .map(|output| String::from_utf8_lossy(&output.stdout).trim().to_string())
                .unwrap_or_else(|| "unknown".to_string());
            let source_hash = option_env!("OPENGRID_SOURCE_HASH")
                .map(str::to_string)
                .unwrap_or_else(source_tree_hash);
            (rustc, source_hash)
        });
        Self {
            version: env!("CARGO_PKG_VERSION").to_string(),
            source_hash: source_hash.clone(),
            rustc: rustc.clone(),
            profile: if cfg!(debug_assertions) {
                "debug".to_string()
            } else {
                "release".to_string()
            },
            features,
            threads,
        }
    }
}

/// The source tree a run hashes, found at run time so that no build path is compiled into the
/// binary (its bytes, and opencad's mesh keys with them, must not depend on the checkout path):
/// `OPENGRID_SOURCE_ROOT` when set, else the nearest directory at or above the working directory
/// that is an OpenGrid checkout (`crates/opengrid-io/Cargo.toml`) or holds one as `opengrid/`
/// (opencad's incubation layout). An installed wheel run elsewhere reports `unknown`.
fn source_root() -> Option<PathBuf> {
    if let Some(root) = std::env::var_os("OPENGRID_SOURCE_ROOT") {
        return Some(PathBuf::from(root));
    }
    let cwd = std::env::current_dir().ok()?;
    cwd.ancestors().find_map(|dir| {
        [dir.to_path_buf(), dir.join("opengrid")]
            .into_iter()
            .find(|root| root.join("crates/opengrid-io/Cargo.toml").is_file())
    })
}

fn source_tree_hash() -> String {
    fn collect(root: &Path, path: &Path, files: &mut Vec<PathBuf>) {
        let Ok(entries) = std::fs::read_dir(path) else {
            return;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                collect(root, &path, files);
            } else if path.is_file() {
                let relative = path.strip_prefix(root).unwrap_or(&path);
                let include = (relative.starts_with("crates/")
                    && matches!(
                        path.extension().and_then(|value| value.to_str()),
                        Some("rs" | "toml")
                    ))
                    || (relative.starts_with("python/")
                        && path.extension().and_then(|value| value.to_str()) == Some("py"));
                if include {
                    files.push(path);
                }
            }
        }
    }

    let Some(root) = source_root() else {
        return "unknown".to_string();
    };
    let root = root.as_path();
    let mut files = Vec::new();
    collect(root, &root.join("crates"), &mut files);
    collect(root, &root.join("python"), &mut files);
    for name in [
        "Cargo.toml",
        "Cargo.lock",
        "rust-toolchain.toml",
        "pyproject.toml",
        "Justfile",
    ] {
        let path = root.join(name);
        if path.is_file() {
            files.push(path);
        }
    }
    files.sort();
    let mut digest = Sha256::new();
    for path in files {
        let relative = path.strip_prefix(root).unwrap_or(&path);
        digest.update(relative.to_string_lossy().as_bytes());
        digest.update([0]);
        if let Ok(mut stream) = std::fs::File::open(path) {
            let mut buffer = [0_u8; 1024 * 1024];
            loop {
                let Ok(count) = stream.read(&mut buffer) else {
                    return "unknown".to_string();
                };
                if count == 0 {
                    break;
                }
                digest.update(&buffer[..count]);
            }
        }
    }
    hex::encode(digest.finalize())
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct InputCounts {
    pub fixture_id: Option<String>,
    pub blocks: u64,
    pub points: u64,
    pub cells: u64,
    pub faces: u64,
    pub span_planes: u64,
    pub refinement_millionths: u64,
    pub passages: u64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct StagePerf {
    pub name: String,
    pub wall_s: f64,
    /// Process-lifetime RSS high-water observed when this stage closed.
    pub peak_rss_mib: f64,
    pub allocations: Option<u64>,
    pub iterations: Option<u64>,
    pub residual_history_hash: Option<String>,
    pub work: BTreeMap<String, u64>,
    pub rates: BTreeMap<String, f64>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct PerfRecord {
    /// Fresh child process that produced this judged sample.
    pub process_id: u32,
    pub machine: MachineInfo,
    pub build: BuildInfo,
    pub input: InputCounts,
    pub stages: Vec<StagePerf>,
    pub total_wall_s: f64,
    pub budget_wall_s: Option<f64>,
    pub budget_exhausted: bool,
}

#[derive(Debug)]
struct Inner {
    stages: Vec<StagePerf>,
}

#[derive(Debug, Clone)]
pub struct PerfCollector {
    machine: MachineInfo,
    build: BuildInfo,
    input: InputCounts,
    start: Instant,
    inner: Arc<Mutex<Inner>>,
}

impl PerfCollector {
    pub fn new(build: BuildInfo, input: InputCounts) -> Self {
        Self {
            machine: MachineInfo::detect(),
            build,
            input,
            start: Instant::now(),
            inner: Arc::new(Mutex::new(Inner { stages: Vec::new() })),
        }
    }

    /// Construct a collector whose total timer began before build/machine
    /// metadata setup. This lets language bindings measure only boundary
    /// boxing outside the Rust work record.
    pub fn new_started(start: Instant, build: BuildInfo, input: InputCounts) -> Self {
        Self {
            machine: MachineInfo::detect(),
            build,
            input,
            start,
            inner: Arc::new(Mutex::new(Inner { stages: Vec::new() })),
        }
    }

    pub fn stage(&self, name: impl Into<String>, work: BTreeMap<String, u64>) -> StageGuard {
        StageGuard::new(Arc::clone(&self.inner), name.into(), work)
    }

    pub fn set_input(&mut self, input: InputCounts) {
        self.input = input;
    }

    pub fn record_external_stage(&self, stage: StagePerf) {
        self.inner
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .stages
            .push(stage);
    }

    pub fn elapsed_s(&self) -> f64 {
        self.start.elapsed().as_secs_f64()
    }

    pub fn finish(self, budget_wall_s: Option<f64>) -> PerfRecord {
        let total_wall_s = self.elapsed_s();
        let stages = self
            .inner
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .stages
            .clone();
        PerfRecord {
            process_id: std::process::id(),
            machine: self.machine,
            build: self.build,
            input: self.input,
            stages,
            total_wall_s,
            budget_wall_s,
            budget_exhausted: budget_wall_s.is_some_and(|budget| total_wall_s > budget),
        }
    }
}

/// The rate key of a stage's own memory high-water (MiB): the largest process memory observed
/// between the stage's start and end. On macOS it is the physical footprint's interval maximum,
/// the resettable counterpart of the resident high-water; on Linux the resident high-water
/// `VmHWM`, reset through `/proc/self/clear_refs`. It is a cost like the time rates, so
/// `bench compare` judges it per stage against the baselines.
pub const STAGE_PEAK_RATE: &str = "peak_mib";

/// The process memory high-water since the last restart of the interval, which every stage
/// boundary performs.
mod interval_memory {
    #[cfg(target_os = "macos")]
    unsafe extern "C" {
        fn proc_rlimit_control(
            pid: libc::pid_t,
            flavor: libc::c_int,
            arg: *mut libc::c_void,
        ) -> libc::c_int;
    }

    /// The current footprint and its maximum since the last restart (MiB).
    #[cfg(target_os = "macos")]
    pub(super) fn sample() -> Option<(f64, f64)> {
        let mut info = std::mem::MaybeUninit::<libc::rusage_info_v4>::zeroed();
        // SAFETY: proc_pid_rusage fills a rusage_info_v4 for flavor RUSAGE_INFO_V4 on success.
        let status = unsafe {
            libc::proc_pid_rusage(
                libc::getpid(),
                libc::RUSAGE_INFO_V4,
                info.as_mut_ptr().cast::<libc::rusage_info_t>(),
            )
        };
        if status != 0 {
            return None;
        }
        // SAFETY: initialized by the successful call above.
        let info = unsafe { info.assume_init() };
        let mib = |bytes: u64| bytes as f64 / (1024.0 * 1024.0);
        Some((
            mib(info.ri_phys_footprint),
            mib(info.ri_interval_max_phys_footprint),
        ))
    }

    /// Restart the interval maximum (`RLIMIT_FOOTPRINT_INTERVAL`, `FOOTPRINT_INTERVAL_RESET`).
    #[cfg(target_os = "macos")]
    pub(super) fn restart() {
        // SAFETY: the flavor's argument is the flag word itself, as libproc documents it.
        unsafe {
            proc_rlimit_control(
                libc::getpid(),
                0x4,
                std::ptr::without_provenance_mut::<libc::c_void>(0x1),
            );
        }
    }

    #[cfg(target_os = "linux")]
    pub(super) fn sample() -> Option<(f64, f64)> {
        let status = std::fs::read_to_string("/proc/self/status").ok()?;
        let field = |name: &str| {
            status.lines().find_map(|line| {
                let kib = line.strip_prefix(name)?.split_whitespace().next()?;
                kib.parse::<f64>().ok().map(|kib| kib / 1024.0)
            })
        };
        Some((field("VmRSS:")?, field("VmHWM:")?))
    }

    #[cfg(target_os = "linux")]
    pub(super) fn restart() {
        let _ = std::fs::write("/proc/self/clear_refs", "5");
    }

    #[cfg(not(any(target_os = "macos", target_os = "linux")))]
    pub(super) fn sample() -> Option<(f64, f64)> {
        None
    }

    #[cfg(not(any(target_os = "macos", target_os = "linux")))]
    pub(super) fn restart() {}
}

/// The memory high-waters of the stages now open, by stage. Process memory is shared, so every
/// boundary folds the interval into all open stages (nested or on other threads) before
/// restarting it.
static OPEN_STAGES: Mutex<Vec<(u64, f64)>> = Mutex::new(Vec::new());
static NEXT_STAGE: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
#[cfg(not(feature = "bench-heap"))]
/// Fold the memory high-water since the previous boundary into every open stage and restart
/// the interval; the high-water, or `None` where the platform reports none.
fn memory_boundary(open: &mut [(u64, f64)]) -> Option<f64> {
    let (current, interval) = interval_memory::sample()?;
    let peak = current.max(interval);
    for (_, stage) in open.iter_mut() {
        *stage = stage.max(peak);
    }
    interval_memory::restart();
    Some(peak)
}

fn open_stages() -> std::sync::MutexGuard<'static, Vec<(u64, f64)>> {
    OPEN_STAGES
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}
#[cfg(not(feature = "bench-heap"))]
/// Start measuring a stage's memory high-water; the stage's key.
fn open_stage_memory() -> u64 {
    let id = NEXT_STAGE.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let mut open = open_stages();
    memory_boundary(&mut open);
    let start = interval_memory::sample().map_or(0.0, |(current, _)| current);
    open.push((id, start));
    id
}

/// The high-water of stage `id`, now closed.
fn close_stage_memory(id: u64) -> Option<f64> {
    let mut open = open_stages();
    let measured = memory_boundary(&mut open);
    let position = open.iter().position(|(stage, _)| *stage == id)?;
    let (_, peak) = open.remove(position);
    measured.map(|_| peak)
}

/// The high-water since the previous boundary, for stages recorded after they ran.
fn interval_stage_memory() -> Option<f64> {
    memory_boundary(&mut open_stages())
}
#[cfg(not(feature = "bench-heap"))]
/// `rates` with the stage's memory high-water, where the platform reports one.
fn with_stage_peak(mut rates: BTreeMap<String, f64>, peak: Option<f64>) -> BTreeMap<String, f64> {
    if let Some(peak) = peak {
        rates.insert(STAGE_PEAK_RATE.to_string(), peak);
    }
    rates
}

#[derive(Debug)]
pub struct StageGuard {
    inner: Arc<Mutex<Inner>>,
    name: String,
    start: Instant,
    work: BTreeMap<String, u64>,
    allocations: Option<u64>,
    iterations: Option<u64>,
    residual_history_hash: Option<String>,
    memory: u64,
    _span: EnteredSpan,
}

impl StageGuard {
    fn new(inner: Arc<Mutex<Inner>>, name: String, work: BTreeMap<String, u64>) -> Self {
        let span = tracing::info_span!("opengrid_stage", stage = %name);
        let memory = open_stage_memory();
        Self {
            inner,
            name,
            start: Instant::now(),
            work,
            allocations: None,
            iterations: None,
            residual_history_hash: None,
            memory,
            _span: span.entered(),
        }
    }

    pub fn set_allocations(&mut self, allocations: u64) {
        self.allocations = Some(allocations);
    }

    pub fn set_iterations(&mut self, iterations: u64) {
        self.iterations = Some(iterations);
    }

    pub fn set_residual_history_hash(&mut self, hash: impl Into<String>) {
        self.residual_history_hash = Some(hash.into());
    }

    /// Work measured inside the stage, such as the bytes a writer produced;
    /// its rate is derived when the stage closes.
    pub fn add_work(&mut self, unit: impl Into<String>, count: u64) {
        *self.work.entry(unit.into()).or_default() += count;
    }
}

/// A stage a library timed inside one call: name, wall time, work counts and iterations.
type BatchStage<'a> = (&'a str, f64, &'a [(&'a str, usize)], Option<u64>);

/// The stage records of a run whose stages time themselves (the stacked row's library stages and
/// the pipeline around them). Each stage is a `tracing` span (`opengrid_stage`) while it runs;
/// [`StageLog::into_collector`] hands the records to a run's collector.
#[derive(Debug, Clone, Default)]
pub struct StageLog {
    pub stages: Vec<StagePerf>,
}

fn work_counts(pairs: &[(&str, usize)]) -> BTreeMap<String, u64> {
    pairs
        .iter()
        .map(|(unit, count)| (unit.to_string(), *count as u64))
        .collect()
}

impl StageLog {
    /// Record a stage that ran just before (its memory high-water is the one since the previous
    /// stage boundary).
    pub fn record(
        &mut self,
        name: &str,
        wall_s: f64,
        work: BTreeMap<String, u64>,
        iterations: Option<u64>,
    ) {
        let peak = interval_stage_memory();
        self.push(name, wall_s, work, iterations, peak);
    }

    fn push(
        &mut self,
        name: &str,
        wall_s: f64,
        work: BTreeMap<String, u64>,
        iterations: Option<u64>,
        peak: Option<f64>,
    ) {
        self.stages.push(StagePerf {
            name: name.to_string(),
            wall_s,
            peak_rss_mib: peak_rss_mib(),
            allocations: None,
            iterations,
            residual_history_hash: None,
            rates: with_stage_peak(stage_rates(wall_s, &work), peak),
            work,
        });
    }

    /// Record `name` with these work counts.
    pub fn record_work(
        &mut self,
        name: &str,
        wall_s: f64,
        work: &[(&str, usize)],
        iterations: Option<u64>,
    ) {
        self.record(name, wall_s, work_counts(work), iterations);
    }

    /// Run `body` as stage `name`; `measure` gives its work from the result.
    pub fn time<T, E>(
        &mut self,
        name: &str,
        body: impl FnOnce() -> Result<T, E>,
        measure: impl FnOnce(&T) -> Vec<(&'static str, usize)>,
    ) -> Result<T, E> {
        let span = tracing::info_span!("opengrid_stage", stage = name).entered();
        let memory = open_stage_memory();
        let start = Instant::now();
        let result = body();
        let wall_s = start.elapsed().as_secs_f64();
        let peak = close_stage_memory(memory);
        drop(span);
        let value = result?;
        let work = measure(&value);
        self.push(name, wall_s, work_counts(&work), None, peak);
        Ok(value)
    }

    /// Stages a library timed inside one call, recorded after it: they share the call's memory
    /// high-water.
    fn record_batch(&mut self, stages: &[BatchStage<'_>]) {
        let peak = interval_stage_memory();
        for (name, wall_s, work, iterations) in stages {
            self.push(name, *wall_s, work_counts(work), *iterations, peak);
        }
    }

    /// A stacked row's planning stages from its plan's timers; `plan_gap` (the gap's end span, its
    /// `openfoam` bound and layers) and `butterfly` (µs per footprint quad) for a clearance gap.
    pub fn stack_plan(&mut self, timings: &opengrid_grid::stack::PlanTimings, sections: usize) {
        let layout = &timings.layout;
        let sections = [("sections", sections)];
        let plans = [("plans", layout.plans)];
        let probes = [("solves", timings.probe_solves)];
        let fidelity = [("evaluations", timings.span_fidelity_evaluations)];
        let end_sections = [("solves", timings.end_section_solves)];
        let mut stages: Vec<BatchStage<'_>> = vec![
            (
                "plan_3d_row",
                timings.row_s + timings.sections_s,
                &sections,
                None,
            ),
            (
                "plan_3d_layout",
                layout.feet_s
                    + layout.frames_s
                    + layout.marks_s
                    + layout.wall_nodes_s
                    + layout.rings_s,
                &plans,
                Some(layout.wall_plans as u64),
            ),
            (
                "plan_3d_probes",
                timings.controls_s,
                &probes,
                Some(timings.probe_solves as u64),
            ),
            (
                "plan_3d_span_fidelity",
                timings.span_fidelity_s,
                &fidelity,
                Some(timings.span_fidelity_marks as u64),
            ),
            (
                "plan_3d_first_layer",
                timings.first_layer_s,
                &end_sections,
                Some(timings.first_layer_rounds as u64),
            ),
        ];
        let gap_work = timings.gap.map(|gap| {
            (
                [("solves", gap.end_section_solves)],
                [("quads", gap.footprint_quads)],
            )
        });
        if let (Some(gap), Some((solves, quads))) = (&timings.gap, &gap_work) {
            stages.push(("plan_gap", gap.plan_s, solves, None));
            stages.push(("butterfly", gap.butterfly_s, quads, None));
        }
        self.record_batch(&stages);
    }

    /// A stacked row's build stages from its timers; `assemble_gap` for a clearance gap, `sliver`
    /// only where the test ran.
    pub fn stack_build(
        &mut self,
        timings: &opengrid_grid::stack::BuildTimings,
        cells: usize,
        sliver: bool,
    ) {
        let spans = [("spans", timings.spans)];
        let passage = [("cells", timings.passage_cells)];
        let sweeps = [
            ("node_sweeps", timings.node_steps),
            ("spans", timings.spans),
        ];
        let stacked = [("cells", cells)];
        let mut stages: Vec<BatchStage<'_>> = vec![
            ("section", timings.section_s, &spans, None),
            ("plan_span", timings.plan_span_s, &spans, None),
            ("passage", timings.tfi_s, &passage, None),
            (
                "smooth_2d",
                timings.smooth_2d_s,
                &sweeps,
                Some(timings.steps as u64),
            ),
            ("stack", timings.stack_s, &stacked, None),
        ];
        if let Some(seconds) = timings.assemble_gap_s {
            stages.push(("assemble_gap", seconds, &stacked, None));
        }
        if sliver {
            stages.push(("sliver", timings.sliver_s, &stacked, None));
        }
        self.record_batch(&stages);
    }

    /// Push every stage into `collector`.
    pub fn into_collector(self, collector: &PerfCollector) {
        for stage in self.stages {
            collector.record_external_stage(stage);
        }
    }
}

/// Normalized stage rates (§6.10): MB/s for `bytes`, passages/s, ns per
/// node-sweep, and µs per unit of every other work count.
pub fn stage_rates(wall_s: f64, work: &BTreeMap<String, u64>) -> BTreeMap<String, f64> {
    work.iter()
        .filter(|(_, count)| **count > 0)
        .map(|(unit, count)| {
            let value = match unit.as_str() {
                "bytes" => *count as f64 / (1024.0 * 1024.0) / wall_s.max(f64::MIN_POSITIVE),
                "passages" => *count as f64 / wall_s.max(f64::MIN_POSITIVE),
                "node_sweeps" => wall_s * 1e9 / *count as f64,
                _ => wall_s * 1e6 / *count as f64,
            };
            let name = match unit.as_str() {
                "bytes" => "mb_per_s".to_string(),
                "passages" => "passages_per_s".to_string(),
                "node_sweeps" => "ns_per_node_sweep".to_string(),
                other => format!("us_per_{}", other.trim_end_matches('s')),
            };
            (name, value)
        })
        .collect()
}

impl Drop for StageGuard {
    fn drop(&mut self) {
        let wall_s = self.start.elapsed().as_secs_f64();
        let peak = close_stage_memory(self.memory);
        let record = StagePerf {
            name: self.name.clone(),
            wall_s,
            peak_rss_mib: peak_rss_mib(),
            allocations: self.allocations,
            iterations: self.iterations,
            residual_history_hash: self.residual_history_hash.clone(),
            rates: with_stage_peak(stage_rates(wall_s, &self.work), peak),
            work: self.work.clone(),
        };
        self.inner
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .stages
            .push(record);
    }
}

/// Return the `RUSAGE_SELF` process-lifetime RSS high-water in MiB.
///
/// Darwin reports `ru_maxrss` in bytes; Linux reports it in KiB. It is not a
/// stage delta and cannot be reset, which is why judged repeats use fresh
/// child processes.
pub fn peak_rss_mib() -> f64 {
    let mut usage = std::mem::MaybeUninit::<libc::rusage>::uninit();
    // SAFETY: getrusage initializes the provided rusage on a zero return code.
    let status = unsafe { libc::getrusage(libc::RUSAGE_SELF, usage.as_mut_ptr()) };
    if status != 0 {
        return 0.0;
    }
    // SAFETY: guarded by the successful getrusage result above.
    let rss = unsafe { usage.assume_init().ru_maxrss };
    ru_maxrss_to_mib(rss, std::env::consts::OS)
}

fn ru_maxrss_to_mib(raw: libc::c_long, os: &str) -> f64 {
    let value = raw.max(0) as f64;
    if os == "macos" {
        value / (1024.0 * 1024.0)
    } else {
        value / 1024.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn records_stage_rates_and_budget() {
        let collector = PerfCollector::new(
            BuildInfo::current(1, vec![]),
            InputCounts {
                cells: 100,
                ..InputCounts::default()
            },
        );
        {
            let mut work = BTreeMap::new();
            work.insert("cells".to_string(), 100);
            let _stage = collector.stage("audit_exact", work);
            std::thread::sleep(Duration::from_millis(1));
        }
        let record = collector.finish(Some(60.0));
        assert_eq!(record.stages.len(), 1);
        assert!(record.stages[0].rates["us_per_cell"] > 0.0);
        assert!(!record.budget_exhausted);
        assert!(!record.machine.machine_class.is_empty());
        assert_eq!(record.build.source_hash.len(), 64);
        assert_eq!(record.process_id, std::process::id());
        assert!(!record.machine.os_release.is_empty());
        assert!(record.machine.physical_cores > 0);
        assert!(!record.machine.architecture.is_empty());
    }

    #[test]
    fn the_source_root_is_found_from_the_working_directory() {
        let checkout = Path::new(env!("CARGO_MANIFEST_DIR"))
            .ancestors()
            .nth(2)
            .unwrap();
        assert_eq!(
            source_root().unwrap().canonicalize().unwrap(),
            checkout.canonicalize().unwrap()
        );
    }

    #[test]
    fn writer_bytes_measured_inside_a_stage_become_megabytes_per_second() {
        let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
        {
            let mut stage = collector.stage("write_openfoam", BTreeMap::new());
            std::thread::sleep(Duration::from_millis(1));
            stage.add_work("bytes", 3 * 1024 * 1024);
        }
        let record = collector.finish(None);
        let stage = &record.stages[0];
        assert_eq!(stage.work["bytes"], 3 * 1024 * 1024);
        let expected = 3.0 / stage.wall_s;
        assert!((stage.rates["mb_per_s"] - expected).abs() <= 1e-9 * expected);
    }

    #[test]
    fn normalizes_machine_identity_without_a_hostname() {
        assert_eq!(
            normalize_identity_text("  Intel(R)   Xeon(TM) ®  "),
            "Intel Xeon"
        );
        let machine = MachineInfo::detect();
        let value = serde_json::to_value(&machine).unwrap();
        assert!(value.get("hostname").is_none());
        assert_eq!(machine.machine_class.len(), 64);
    }

    #[test]
    #[cfg(any(target_os = "macos", target_os = "linux"))]
    fn each_stage_records_its_own_memory_high_water_and_outer_stages_cover_inner_ones() {
        let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
        let start = interval_memory::sample().unwrap().0;
        let mut log = StageLog::default();
        {
            let _outer = collector.stage("outer", BTreeMap::new());
            log.time(
                "allocate",
                || {
                    let mut block = vec![0_u8; 96 << 20];
                    for page in block.chunks_mut(4096) {
                        page[0] = 1;
                    }
                    Ok::<_, ()>(block.iter().map(|byte| *byte as usize).sum::<usize>())
                },
                |_| Vec::new(),
            )
            .unwrap();
        }
        log.into_collector(&collector);
        let record = collector.finish(None);
        let peak = |name: &str| {
            record
                .stages
                .iter()
                .find(|stage| stage.name == name)
                .unwrap()
                .rates[STAGE_PEAK_RATE]
        };
        assert!(
            peak("allocate") >= start + 90.0,
            "{} {start}",
            peak("allocate")
        );
        assert!(peak("outer") >= peak("allocate"));
    }

    #[test]
    fn normalizes_darwin_and_linux_ru_maxrss_units() {
        assert_eq!(ru_maxrss_to_mib(128 * 1024 * 1024, "macos"), 128.0);
        assert_eq!(ru_maxrss_to_mib(128 * 1024, "linux"), 128.0);
    }
}

/// Stage-rate schema understood by the comparator, including archived data.
pub const STAGE_HEAP_PEAK_RATE: &str = "heap_peak_mib";
pub const STAGE_PEAK_RATES: [&str; 2] = [STAGE_PEAK_RATE, STAGE_HEAP_PEAK_RATE];

#[cfg(not(feature = "bench-heap"))]
pub fn stage_peak_rate() -> &'static str {
    STAGE_PEAK_RATE
}

#[cfg(feature = "bench-heap")]
include!("heap_stage.rs");
