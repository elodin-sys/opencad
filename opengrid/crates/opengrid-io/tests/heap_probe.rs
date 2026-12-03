//! A process-wide `HeapProbe` replaces the footprint as the stages' memory high-water; its own
//! test binary, since the probe stays installed for the process.

use std::sync::atomic::{AtomicU64, Ordering};

use opengrid_io::{
    HeapProbe, STAGE_HEAP_PEAK_RATE, STAGE_PEAK_RATE, StageLog, install_heap_probe, stage_peak_rate,
};

const MIB: u64 = 1 << 20;

static LIVE: AtomicU64 = AtomicU64::new(0);
static HIGH: AtomicU64 = AtomicU64::new(0);

fn sample() -> (u64, u64) {
    (LIVE.load(Ordering::SeqCst), HIGH.load(Ordering::SeqCst))
}

fn restart() {
    HIGH.store(LIVE.load(Ordering::SeqCst), Ordering::SeqCst);
}

fn hold(bytes: u64) {
    LIVE.store(bytes, Ordering::SeqCst);
    HIGH.fetch_max(bytes, Ordering::SeqCst);
}

#[test]
fn stage_peaks_follow_the_installed_heap_probe() {
    assert_eq!(stage_peak_rate(), STAGE_PEAK_RATE);
    install_heap_probe(HeapProbe { sample, restart });
    assert_eq!(stage_peak_rate(), STAGE_HEAP_PEAK_RATE);
    hold(8 * MIB);
    let mut log = StageLog::default();
    log.time(
        "transient",
        || {
            hold(72 * MIB);
            hold(16 * MIB);
            Ok::<_, ()>(())
        },
        |_| Vec::new(),
    )
    .unwrap();
    log.time(
        "after",
        || {
            hold(4 * MIB);
            Ok::<_, ()>(())
        },
        |_| Vec::new(),
    )
    .unwrap();
    let peak = |name: &str| {
        let stage = log.stages.iter().find(|stage| stage.name == name).unwrap();
        assert!(!stage.rates.contains_key(STAGE_PEAK_RATE));
        stage.rates[STAGE_HEAP_PEAK_RATE]
    };
    assert_eq!(peak("transient"), 72.0);
    assert_eq!(peak("after"), 16.0);
}
