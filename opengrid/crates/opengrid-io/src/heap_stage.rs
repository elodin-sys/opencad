/// The live heap's bytes and their high-water since the last restart, kept by the binary's
/// global allocator. The footprint is no stage cost on its own: it keeps freed pages until the
/// kernel takes them back, so Stage 35's stator row entered its audits at 487 MiB in one process
/// and 1,114 MiB in the next with the same heap, and its `audit_fidelity` peak followed.
#[derive(Clone, Copy, Debug)]
pub struct HeapProbe {
    /// The live heap and its high-water since the last restart, in bytes.
    pub sample: fn() -> (u64, u64),
    /// Restart the high-water at the live heap.
    pub restart: fn(),
}

static HEAP_PROBE: OnceLock<HeapProbe> = OnceLock::new();

/// Measure stage memory with `probe` from now on; the first installation stays.
pub fn install_heap_probe(probe: HeapProbe) {
    let _ = HEAP_PROBE.set(probe);
}

/// The process memory and its high-water since the last restart (MiB).
fn memory_sample() -> Option<(f64, f64)> {
    match HEAP_PROBE.get() {
        Some(probe) => {
            let (live, high) = (probe.sample)();
            let mib = |bytes: u64| bytes as f64 / (1024.0 * 1024.0);
            Some((mib(live), mib(high)))
        }
        None => interval_memory::sample(),
    }
}

fn memory_restart() {
    match HEAP_PROBE.get() {
        Some(probe) => (probe.restart)(),
        None => interval_memory::restart(),
    }
}

/// Fold the memory high-water since the previous boundary into every open stage and restart
/// the interval; the high-water, or `None` where the platform reports none.
fn memory_boundary(open: &mut [(u64, f64)]) -> Option<f64> {
    let (current, interval) = memory_sample()?;
    let peak = current.max(interval);
    for (_, stage) in open.iter_mut() {
        *stage = stage.max(peak);
    }
    memory_restart();
    Some(peak)
}

/// Start measuring a stage's memory high-water; the stage's key.
fn open_stage_memory() -> u64 {
    let id = NEXT_STAGE.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let mut open = open_stages();
    memory_boundary(&mut open);
    let start = memory_sample().map_or(0.0, |(current, _)| current);
    open.push((id, start));
    id
}

/// The key the stages' memory high-water is recorded under in this process.
pub fn stage_peak_rate() -> &'static str {
    if HEAP_PROBE.get().is_some() {
        STAGE_HEAP_PEAK_RATE
    } else {
        STAGE_PEAK_RATE
    }
}

/// `rates` with the stage's memory high-water, where the platform reports one.
fn with_stage_peak(mut rates: BTreeMap<String, f64>, peak: Option<f64>) -> BTreeMap<String, f64> {
    if let Some(peak) = peak {
        rates.insert(stage_peak_rate().to_string(), peak);
    }
    rates
}
