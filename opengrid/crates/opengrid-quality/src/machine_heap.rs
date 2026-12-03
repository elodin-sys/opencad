/// Merge stages of the same name (the rows' stages): wall time and work summed, the largest
/// memory high-water kept, rates recomputed.
fn merged(stages: Vec<StagePerf>) -> Vec<StagePerf> {
    let mut out: Vec<StagePerf> = Vec::new();
    for stage in stages {
        match out.iter_mut().find(|s| s.name == stage.name) {
            None => out.push(stage),
            Some(existing) => {
                existing.wall_s += stage.wall_s;
                existing.peak_rss_mib = existing.peak_rss_mib.max(stage.peak_rss_mib);
                for (unit, count) in stage.work {
                    *existing.work.entry(unit).or_default() += count;
                }
                existing.iterations = match (existing.iterations, stage.iterations) {
                    (Some(a), Some(b)) => Some(a + b),
                    (a, b) => a.or(b),
                };
                let peaks: Vec<(&str, f64)> = opengrid_io::STAGE_PEAK_RATES
                    .into_iter()
                    .filter_map(|key| {
                        let peak = existing
                            .rates
                            .get(key)
                            .copied()
                            .into_iter()
                            .chain(stage.rates.get(key).copied())
                            .reduce(f64::max)?;
                        Some((key, peak))
                    })
                    .collect();
                existing.rates = opengrid_io::stage_rates(existing.wall_s, &existing.work);
                for (key, peak) in peaks {
                    existing.rates.insert(key.to_string(), peak);
                }
            }
        }
    }
    out
}
