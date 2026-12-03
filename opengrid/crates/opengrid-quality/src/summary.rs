//! The manifest's verdict record of a typed quality report.

use std::collections::BTreeMap;

use opengrid_io::{MetricExtrema, QualitySummary};

use crate::{GateResult, QualityProfile, QualityReport, QualityVerdict};

fn verdict_text(verdict: QualityVerdict) -> String {
    serde_json::to_value(verdict)
        .ok()
        .and_then(|value| value.as_str().map(str::to_string))
        .unwrap_or_else(|| format!("{verdict:?}"))
}

fn gate_name(gate: &GateResult) -> String {
    serde_json::to_value(gate.gate)
        .ok()
        .and_then(|value| value.as_str().map(str::to_string))
        .unwrap_or_else(|| format!("{:?}", gate.gate))
}

/// The verdict under `profile`, its failed hard gates and the OpenFOAM-exact metric extrema.
pub fn quality_summary(
    profile: QualityProfile,
    verdict: QualityVerdict,
    hard_gates: &[GateResult],
    exact: &QualityReport,
) -> QualitySummary {
    let metrics = [
        ("cell_determinant", &exact.cell_determinant),
        ("interpolation_weight", &exact.interpolation_weight),
        ("skewness", &exact.skewness),
        ("non_orthogonality", &exact.non_orthogonality),
        ("non_orthogonality_errors", &exact.non_orthogonality_errors),
        ("face_pyramids", &exact.face_pyramids),
        ("face_tets", &exact.face_tets),
        ("concave_cells", &exact.concave_cells),
        ("volume_ratio", &exact.volume_ratio),
        ("face_concavity", &exact.face_concavity),
        ("face_flatness", &exact.face_flatness),
    ]
    .into_iter()
    .map(|(name, summary)| {
        (
            name.to_string(),
            MetricExtrema {
                minimum: summary.minimum,
                maximum: summary.maximum,
                threshold: summary.threshold,
                count_failed: summary.count_failed,
                failed_set_sha256: summary.failed_set_sha256.clone(),
            },
        )
    })
    .collect::<BTreeMap<_, _>>();
    QualitySummary {
        profile,
        verdict: verdict_text(verdict),
        failed_gates: hard_gates
            .iter()
            .filter(|gate| !gate.passed)
            .map(gate_name)
            .collect(),
        metrics,
        unsupported: None,
    }
}
