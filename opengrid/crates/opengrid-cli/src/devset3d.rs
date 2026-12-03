//! The 3-D development set as a product command (WA-15, M5): every row of `cases/devset-3d.toml`
//! in both configurations at factor 1 and on its ladders (D47), through the stacked-row pipeline,
//! written in every native format and judged by its profile's native oracle (`openfoam`: the
//! literal stock `checkMesh` verdict; `su2`: the SU2 8.5 dry run, D31), in one table with counts
//! predicted against built, worst metrics, QT-6 fidelity, the periodic mismatch, the D42 note,
//! stage times and the process's peak memory.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use opengrid_geom::BladeRowSpec;
use opengrid_grid::stack::{self, StackParams};
use opengrid_io::{
    BuildInfo, InputCounts, InputHash, PerfCollector, StageLog, peak_rss_mib, write_bulk_sets,
};
use opengrid_quality::{
    DEFAULT_TARGETS, QualityProfile, QualityVerdict, RowQualityReport, row_label_sets,
};
use opengrid_topo::{
    ClearanceTreatment, EndwallFirstLayer, FilletSpec, FirstLayerRule, MESH_SPEC_SCHEMA_VERSION,
    MeshBudget, MeshSpec, PeriodicSpec, RowSpec, SectionSpec, SpacingSpec, StationSpec,
    TemplateKind,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::native;
use crate::row::{self, Error, RowInputs, RowOutcome};

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct RelativeSpacing {
    pub first_layer: f64,
    pub le_te: f64,
    pub max_tangential: f64,
    pub core: f64,
    pub inlet_outlet: f64,
    pub growth: f64,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Configuration {
    pub id: String,
    pub profile: QualityProfile,
    pub first_layer_rule: FirstLayerRule,
    pub endwall_first_layer: EndwallFirstLayer,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Ladder {
    pub row: String,
    pub configuration: String,
    pub factors: Vec<f64>,
    #[serde(default)]
    pub diagnostic: Vec<f64>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Entry {
    pub id: String,
    pub case: PathBuf,
    pub stations: StationSpec,
    /// The spec's `row.outlet_break_columns` (D77).
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub outlet_break_columns: bool,
    /// The spec's `row.fillet` (FR-13).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fillet: Option<FilletSpec>,
}

/// The unit of a set's `[spacing]`: each row's reference chord (the development-set law), or
/// metres (a law stated absolutely, as opencad's DS-2 adapter states it for the benchtop rows).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum LawUnit {
    #[default]
    Chord,
    Metres,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Devset3d {
    pub schema_version: u32,
    /// How every row treats its declared clearance (`excluded` unless stated: the M5 set).
    #[serde(default = "excluded")]
    pub clearance: ClearanceTreatment,
    #[serde(default)]
    pub law: LawUnit,
    pub spacing: RelativeSpacing,
    pub budget: MeshBudget,
    pub configuration: Vec<Configuration>,
    #[serde(default)]
    pub ladder: Vec<Ladder>,
    pub row: Vec<Entry>,
}

fn excluded() -> ClearanceTreatment {
    ClearanceTreatment::Excluded
}

impl Devset3d {
    pub fn load(path: &Path) -> Result<Self, Error> {
        let devset: Self = toml::from_str(&fs::read_to_string(path)?)?;
        if devset.schema_version != 1 {
            return Err(format!("{}: schema version must be 1", path.display()).into());
        }
        Ok(devset)
    }

    pub fn configuration(&self, id: &str) -> Result<&Configuration, Error> {
        Ok(self
            .configuration
            .iter()
            .find(|configuration| configuration.id == id)
            .ok_or_else(|| format!("unknown configuration {id}"))?)
    }
}

/// A development-set row as meshed: its sealed case (with its bytes) and reference chord.
pub struct Loaded {
    pub entry: Entry,
    pub case_bytes: Vec<u8>,
    pub case: BladeRowSpec,
    pub chord_m: f64,
}

pub fn load_entry(root: &Path, entry: &Entry) -> Result<Loaded, Error> {
    let case_bytes = fs::read(root.join(&entry.case))?;
    let case = BladeRowSpec::from_json(std::str::from_utf8(&case_bytes)?)?;
    let params = StackParams {
        stations: entry.stations.clone(),
        ..StackParams::default()
    };
    let chord_m = stack::reference_chord(case.clone(), &params)?;
    Ok(Loaded {
        entry: entry.clone(),
        case_bytes,
        case,
        chord_m,
    })
}

/// The row's spec in `configuration` at `factor`: the set's law (at its reference chord, or in
/// metres when the set says so), the
/// blade-row form with the set's clearance treatment and refusals confirmed.
pub fn spec(
    devset: &Devset3d,
    loaded: &Loaded,
    configuration: &Configuration,
    factor: f64,
) -> MeshSpec {
    let relative = &devset.spacing;
    let chord = match devset.law {
        LawUnit::Chord => loaded.chord_m,
        LawUnit::Metres => 1.0,
    };
    MeshSpec {
        schema_version: MESH_SPEC_SCHEMA_VERSION,
        topology: TemplateKind::Oh,
        profile: configuration.profile,
        spacing: SpacingSpec {
            first_layer_m: relative.first_layer * chord,
            first_layer_rule: configuration.first_layer_rule,
            growth: relative.growth,
            le_te_m: relative.le_te * chord,
            max_tangential_m: relative.max_tangential * chord,
            core_m: relative.core * chord,
            inlet_outlet_m: relative.inlet_outlet * chord,
        },
        stations: loaded.entry.stations.clone(),
        refinement_factor: factor,
        periodic: PeriodicSpec::BladeRow,
        section: SectionSpec {
            wall_deviation: None,
            span_fraction: None,
            extrusion_thickness_m: None,
        },
        targets: DEFAULT_TARGETS,
        budget: devset.budget.clone(),
        row: Some(RowSpec {
            endwall_first_layer: configuration.endwall_first_layer,
            max_span_spacing_m: None,
            clearance: devset.clearance,
            interior_stations_m: Vec::new(),
            confirm_refusal: true,
            hub_rotating_m: None,
            shroud_rotating_m: None,
            hub_leak: None,
            outlet_break_columns: loaded.entry.outlet_break_columns,
            fillet: loaded.entry.fillet,
        }),
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct CheckMeshRow {
    pub mesh_ok: bool,
    pub failed_checks: usize,
    pub failures: Vec<String>,
    pub runtime_s: f64,
    /// The container's memory limit (the sizing law's, `native::ContainerMemory`).
    pub container_memory: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Su2Row {
    pub accepted: bool,
    pub volume_elements_oriented: bool,
    pub surface_reorientations: Vec<String>,
    pub periodic_matched_points: Option<usize>,
    pub periodic_max_distance_m: Option<f64>,
    pub runtime_s: f64,
    /// The container's memory limit (the sizing law's, `native::ContainerMemory`).
    pub container_memory: String,
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct Row {
    pub row: String,
    pub configuration: String,
    pub factor: f64,
    pub diagnostic: bool,
    pub profile: QualityProfile,
    pub case_semantic_sha256: String,
    /// The profile's verdict: `PASS`/`FAIL` from the native oracle, OpenGrid's own without it,
    /// `REFUSED` for a fail-closed refusal.
    pub verdict: String,
    pub opengrid_verdict: Option<String>,
    pub reason: Option<String>,
    pub refusal_confirmed: Option<bool>,
    pub chord_ref_m: f64,
    pub predicted_cells: Option<usize>,
    pub built_cells: Option<usize>,
    pub cells_2d: Option<usize>,
    pub layers: Option<usize>,
    pub first_layer_blade_m: Option<f64>,
    pub first_layer_endwall_m: Option<f64>,
    pub determinant_min: Option<f64>,
    pub determinant_failed: Option<usize>,
    pub weight_min: Option<f64>,
    pub skewness_max: Option<f64>,
    pub non_orthogonality_max: Option<f64>,
    pub non_orthogonality_over_70: Option<usize>,
    pub non_orthogonality_site: Option<String>,
    pub determinant_site: Option<String>,
    pub nonpositive: Option<usize>,
    pub distorted: Option<usize>,
    pub fidelity_node_m: Option<f64>,
    pub fidelity_chordal_m: Option<f64>,
    pub fidelity_chordal_threshold_m: Option<f64>,
    pub legacy_screen_m: Option<f64>,
    /// QT-6 on every wall patch, the blade first.
    pub qt6: Vec<Qt6Patch>,
    pub periodic_mismatch_m: Option<f64>,
    pub bulk_adjacent_ratio: Option<f64>,
    pub bulk_adjacent_above_target: Option<usize>,
    pub bulk_adjacent_site: Option<String>,
    pub picard_steps: Option<usize>,
    pub unconverged_spans: Option<usize>,
    /// Wall seconds of the planning, generation, audit and writer stages.
    pub plan_s: Option<f64>,
    pub generate_s: Option<f64>,
    pub audit_s: Option<f64>,
    pub write_s: Option<f64>,
    /// Generation (`section` to `sliver`) per built cell.
    pub generate_us_per_cell: Option<f64>,
    pub stages_s: BTreeMap<String, f64>,
    /// The process's `ru_maxrss` high-water when the row finished (MiB).
    pub peak_rss_mib: f64,
    pub mesh_semantic_sha256: Option<String>,
    pub points_raw_sha256: Option<String>,
    pub repeat_identical: Option<bool>,
    pub check_mesh: Option<CheckMeshRow>,
    pub su2: Option<Su2Row>,
}

/// QT-6 (§5.3) of one wall patch: its node and chordal maxima, the chordal p50 / p95 and the
/// chordal threshold.
#[derive(Debug, Clone, Serialize)]
pub struct Qt6Patch {
    pub patch: String,
    pub faces: usize,
    pub node_max_m: f64,
    pub chordal_p50_m: f64,
    pub chordal_p95_m: f64,
    pub chordal_max_m: f64,
    pub chordal_threshold_m: f64,
}

/// The QT-6 patches of a row's report: the blade, then the blade-end face and the endwalls.
pub(crate) fn qt6_patches(quality: &RowQualityReport) -> Vec<Qt6Patch> {
    let blade = &quality.fidelity;
    std::iter::once(Qt6Patch {
        patch: "blade".to_string(),
        faces: blade.faces,
        node_max_m: blade.node_max_m,
        chordal_p50_m: blade.chordal_p50_m,
        chordal_p95_m: blade.chordal_p95_m,
        chordal_max_m: blade.chordal_max_m,
        chordal_threshold_m: blade.chordal_threshold_m,
    })
    .chain(quality.walls.iter().map(|wall| Qt6Patch {
        patch: wall.patch.clone(),
        faces: wall.faces,
        node_max_m: wall.node_max_m,
        chordal_p50_m: wall.chordal_p50_m,
        chordal_p95_m: wall.chordal_p95_m,
        chordal_max_m: wall.chordal_max_m,
        chordal_threshold_m: wall.chordal_threshold_m,
    }))
    .collect()
}

/// One line of the per-patch QT-6: each patch's chordal maximum against its threshold (µm), and
/// the largest node distance.
pub(crate) fn qt6_text(patches: &[Qt6Patch]) -> String {
    let node = patches.iter().map(|p| p.node_max_m).fold(0.0, f64::max);
    let chordal: Vec<String> = patches
        .iter()
        .map(|p| {
            format!(
                "{} {:.1}{} ≤ {:.0}",
                p.patch,
                1e6 * p.chordal_max_m,
                if p.chordal_max_m > p.chordal_threshold_m {
                    " FAIL"
                } else {
                    ""
                },
                1e6 * p.chordal_threshold_m
            )
        })
        .collect();
    format!("chordal µm {}; node max {node:.1e} m", chordal.join(", "))
}

#[derive(Debug, Clone, Serialize)]
pub struct Demo {
    pub demo: String,
    pub row: String,
    pub refused: bool,
    pub message: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Report {
    pub devset_sha256: String,
    pub cases: Vec<InputHash>,
    pub rows: Vec<Row>,
    pub demos: Vec<Demo>,
    pub summary: Vec<String>,
}

pub struct Options {
    pub root: PathBuf,
    pub manifest: PathBuf,
    pub output: Option<PathBuf>,
    pub native: bool,
    pub keep_meshes: bool,
    pub repeat: bool,
    pub rows: Vec<String>,
    pub configurations: Vec<String>,
    pub factors: Vec<f64>,
    pub demos: bool,
    pub timeout: Duration,
    /// Write every mesh's failed and noted sets beside its evidence manifest.
    pub bulk_evidence: bool,
}

fn label(row: &Row) -> String {
    format!("{}/{}/f{:.4}", row.row, row.configuration, row.factor)
}

pub(crate) fn verdict_text(verdict: QualityVerdict) -> String {
    serde_json::to_value(verdict)
        .ok()
        .and_then(|value| value.as_str().map(str::to_string))
        .unwrap_or_default()
}

pub fn site_text(site: &opengrid_grid::stack::feasibility::CellSite) -> String {
    use opengrid_grid::stack::feasibility::CellSite;
    match site {
        CellSite::Passage { i, j } => format!("passage ({i}, {j})"),
        CellSite::Ring { k, l } => format!("ring (k {k}, l {l})"),
        CellSite::Inner { k, l } => format!("inner ring (k {k}, l {l})"),
        CellSite::Core { block, a, b } => format!("core block {block} (a {a}, b {b})"),
        CellSite::Nose { k } => format!("nose (k {k})"),
    }
}

pub(crate) fn write_json(path: &Path, value: &impl Serialize) -> Result<(), Error> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let mut file = std::io::BufWriter::new(fs::File::create(path)?);
    serde_json::to_writer_pretty(&mut file, value)?;
    std::io::Write::flush(&mut file)?;
    Ok(())
}

pub(crate) const PLAN_STAGES: [&str; 5] = [
    "plan_3d",
    "plan_3d_row",
    "plan_3d_layout",
    "plan_3d_probes",
    "plan_3d_first_layer",
];
pub(crate) const GENERATE_STAGES: [&str; 6] = [
    "section",
    "plan_span",
    "passage",
    "smooth_2d",
    "stack",
    "sliver",
];
pub(crate) const AUDIT_STAGES: [&str; 3] = ["audit_independent", "audit_fidelity", "audit_exact"];
pub(crate) const WRITE_STAGES: [&str; 3] = ["write_openfoam", "write_su2", "write_cgns"];

/// One mesh: pipeline, writers, repeat, the profile's native oracle and the row.
fn mesh_row(
    devset: &Devset3d,
    loaded: &Loaded,
    configuration: &Configuration,
    factor: f64,
    diagnostic: bool,
    options: &Options,
) -> Result<Row, Error> {
    let spec = spec(devset, loaded, configuration, factor);
    let mut row = Row {
        row: loaded.entry.id.clone(),
        configuration: configuration.id.clone(),
        factor,
        diagnostic,
        profile: configuration.profile,
        case_semantic_sha256: loaded.case.semantic_sha256.clone(),
        chord_ref_m: loaded.chord_m,
        ..Row::default()
    };
    let inputs = RowInputs::new(loaded.case_bytes.clone(), spec.clone())?;
    let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let evidence = options.output.as_ref().map(|output| {
        output
            .join("evidence")
            .join(&row.row)
            .join(format!("{}-f{:.4}", row.configuration, factor))
    });
    let run = match row::run_row(&inputs, &collector)? {
        RowOutcome::Meshed(run) => *run,
        RowOutcome::Refused(record) => {
            row.verdict = "REFUSED".to_string();
            row.reason = Some(record.message.clone());
            row.refusal_confirmed = record.sliver.as_ref().map(|s| s.verified);
            row.peak_rss_mib = peak_rss_mib();
            for stage in &record.perf.stages {
                *row.stages_s.entry(stage.name.clone()).or_default() += stage.wall_s;
            }
            if let Some(evidence) = &evidence {
                write_json(&evidence.join("refusal.json"), &record)?;
                write_json(&evidence.join("spec.json"), &spec)?;
            }
            return Ok(row);
        }
    };
    let scratch = tempfile::tempdir()?;
    let directory = match (&options.output, options.keep_meshes) {
        (Some(output), true) => output
            .join("meshes")
            .join(&row.row)
            .join(format!("{}-f{:.4}", row.configuration, factor)),
        _ => scratch.path().to_path_buf(),
    };
    fs::create_dir_all(&directory)?;
    let mut log = StageLog::default();
    let writes = row::write_formats(&run.audited, &directory, &mut log)?;
    log.into_collector(&collector);
    let perf = collector.clone().finish(Some(spec.budget.wall_s));
    for stage in &perf.stages {
        *row.stages_s.entry(stage.name.clone()).or_default() += stage.wall_s;
    }
    let sum = |names: &[&str]| -> f64 {
        names
            .iter()
            .filter_map(|name| row.stages_s.get(*name))
            .sum()
    };
    row.plan_s = Some(sum(&PLAN_STAGES));
    row.generate_s = Some(sum(&GENERATE_STAGES));
    row.audit_s = Some(sum(&AUDIT_STAGES));
    row.write_s = Some(sum(&WRITE_STAGES));
    let quality = run.quality();
    let built = run.row().counts.cells;
    let exact = &quality.exact_openfoam;
    row.opengrid_verdict = Some(verdict_text(quality.verdict));
    row.predicted_cells = Some(run.plan.counts.cells);
    row.built_cells = Some(run.audited.hex.cells.len());
    row.cells_2d = Some(run.row().counts.cells_2d);
    row.layers = Some(run.row().counts.spans.saturating_sub(1));
    row.first_layer_blade_m = Some(run.row().first_layer_blade_m);
    row.first_layer_endwall_m = Some(run.row().first_layer_endwall_m);
    row.determinant_min = exact.cell_determinant.minimum;
    row.determinant_failed = Some(exact.cell_determinant.count_failed);
    row.weight_min = exact.interpolation_weight.minimum;
    row.skewness_max = exact.skewness.maximum;
    row.non_orthogonality_max = exact.non_orthogonality.maximum;
    row.non_orthogonality_over_70 = exact.failed_sets.get("nonOrthoFaces").map(|set| set.count);
    row.non_orthogonality_site = quality.maximum_non_orthogonality.as_ref().map(|face| {
        let cell = &face.cells[0];
        format!(
            "{} face, layer {} (η {:.3}), {}",
            if face.stream_surface_face {
                "stream-surface"
            } else {
                "lateral"
            },
            cell.layer,
            cell.eta,
            site_text(&cell.site)
        )
    });
    row.determinant_site = quality.minimum_determinant.as_ref().map(|cell| {
        format!(
            "layer {} (η {:.3}), {}",
            cell.layer,
            cell.eta,
            site_text(&cell.site)
        )
    });
    row.nonpositive = Some(quality.hexahedra.nonpositive_jacobian);
    row.distorted = Some(quality.hexahedra.su2_distorted);
    row.fidelity_node_m = Some(quality.fidelity.node_max_m);
    row.fidelity_chordal_m = Some(quality.fidelity.chordal_max_m);
    row.fidelity_chordal_threshold_m = Some(quality.fidelity.chordal_threshold_m);
    row.legacy_screen_m = Some(quality.fidelity.legacy_screen_m);
    row.qt6 = qt6_patches(quality);
    row.periodic_mismatch_m = Some(quality.periodic_mismatch_m);
    let adjacency = &quality.adjacency;
    row.bulk_adjacent_ratio = adjacency.bulk.as_ref().map(|site| site.ratio);
    row.bulk_adjacent_above_target = Some(adjacency.bulk_faces_above_target);
    row.bulk_adjacent_site = adjacency.bulk.as_ref().map(|site| {
        format!(
            "span {} (η {:.3}): {} / {} at ({:.2}, {:.2}, {:.2}) mm",
            site.span,
            site.eta,
            site_text(&site.cells[0]),
            site_text(&site.cells[1]),
            1e3 * site.location_m.x,
            1e3 * site.location_m.y,
            1e3 * site.location_m.z
        )
    });
    row.picard_steps = Some(run.row().spans.iter().map(|span| span.steps).sum());
    row.unconverged_spans = Some(
        run.row()
            .spans
            .iter()
            .filter(|span| !span.converged)
            .count(),
    );
    row.generate_us_per_cell = row.generate_s.map(|seconds| 1e6 * seconds / built as f64);
    row.mesh_semantic_sha256 = Some(run.row().semantic_sha256.clone());
    row.points_raw_sha256 = Some(run.row().points_raw_sha256());
    let mut native_check = None;
    let mut transcripts = Vec::new();
    if options.native {
        match configuration.profile {
            QualityProfile::Openfoam => {
                let (check, transcript, memory) =
                    native::check(&directory, built, options.timeout)?;
                let failures = native::parse_check_mesh(&transcript)
                    .map(|parsed| parsed.failures)
                    .unwrap_or_default();
                row.check_mesh = Some(CheckMeshRow {
                    mesh_ok: check.mesh_ok,
                    failed_checks: check.failed_checks,
                    failures,
                    runtime_s: check.runtime_s,
                    container_memory: memory.limit,
                });
                transcripts.push(("checkMesh.log", transcript));
                native_check = Some(check);
            }
            QualityProfile::Su2 => {
                let (su2, transcript) =
                    native::su2_dry_run(&directory.join("config.cfg"), built, options.timeout)?;
                row.su2 = Some(Su2Row {
                    accepted: su2.result.accepted,
                    volume_elements_oriented: su2.result.volume_elements_oriented,
                    surface_reorientations: su2.result.surface_reorientations.clone(),
                    periodic_matched_points: su2
                        .result
                        .periodic
                        .iter()
                        .map(|matched| matched.matched_points)
                        .reduce(usize::max),
                    periodic_max_distance_m: su2
                        .result
                        .periodic
                        .iter()
                        .map(|matched| matched.max_distance_m)
                        .reduce(f64::max),
                    runtime_s: su2.runtime_s,
                    container_memory: su2.container_memory.limit.clone(),
                });
                transcripts.push(("su2.log", transcript));
            }
        }
    }
    row.verdict = match (configuration.profile, &row.check_mesh, &row.su2) {
        (QualityProfile::Openfoam, Some(check), _) => {
            if check.mesh_ok { "PASS" } else { "FAIL" }.to_string()
        }
        (QualityProfile::Su2, _, Some(su2)) => {
            if su2.accepted && quality.verdict != QualityVerdict::Fail {
                "PASS"
            } else {
                "FAIL"
            }
            .to_string()
        }
        _ => verdict_text(quality.verdict),
    };
    if let Some(evidence) = &evidence {
        let mut manifest = row::manifest(&run, inputs.input_hashes()?, &writes, &directory, perf)?;
        manifest.native = native_check;
        let mut manifest = manifest.seal()?;
        if options.bulk_evidence {
            manifest.bulk_evidence = Some(write_bulk_sets(
                evidence,
                row_label_sets(run.row(), run.quality()),
            )?);
        }
        write_json(&evidence.join("manifest.json"), &manifest)?;
        write_json(&evidence.join("spec.json"), &spec)?;
        for (name, text) in transcripts {
            fs::write(evidence.join(name), text)?;
        }
    }
    let first = (
        run.row().semantic_sha256.clone(),
        run.row().points_raw_sha256(),
        run.quality().clone(),
    );
    drop(run);
    drop(scratch);
    if options.repeat {
        let again = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
        row.repeat_identical = Some(match row::run_row(&inputs, &again)? {
            RowOutcome::Meshed(second) => {
                second.row().semantic_sha256 == first.0
                    && second.row().points_raw_sha256() == first.1
                    && *second.quality() == first.2
            }
            RowOutcome::Refused(_) => false,
        });
    }
    row.peak_rss_mib = peak_rss_mib();
    Ok(row)
}

/// The fail-closed demo: a law first layer under `openfoam` is refused by the 3-D D32 check before
/// any 3-D coordinate.
fn demos(devset: &Devset3d, loaded: &[Loaded]) -> Result<Vec<Demo>, Error> {
    let mut out = Vec::new();
    let su2 = devset.configuration("S-su2-3d")?;
    if let Some(s1) = loaded.iter().find(|row| row.entry.id == "lsrr-s1") {
        let law_under_openfoam = Configuration {
            id: "S-su2-3d law under openfoam".to_string(),
            profile: QualityProfile::Openfoam,
            ..su2.clone()
        };
        let spec = spec(devset, s1, &law_under_openfoam, 0.5);
        let params = StackParams::from_spec(&spec)?;
        let result = stack::plan(s1.case.clone(), &params);
        out.push(Demo {
            demo: "law_first_layer_under_openfoam_f0.5".to_string(),
            row: s1.entry.id.clone(),
            refused: matches!(result, Err(stack::StackError::FirstLayer(_))),
            message: match result {
                Err(error) => error.to_string(),
                Ok(_) => "not refused".to_string(),
            },
        });
    }
    Ok(out)
}

pub(crate) fn cell(value: Option<f64>, digits: usize) -> String {
    value.map_or_else(|| "–".to_string(), |v| format!("{v:.digits$}"))
}

pub(crate) fn sci(value: Option<f64>) -> String {
    value.map_or_else(|| "–".to_string(), |v| format!("{v:.2e}"))
}

pub(crate) fn count(value: Option<usize>) -> String {
    value.map_or_else(|| "–".to_string(), |v| v.to_string())
}

pub fn table(rows: &[Row]) -> String {
    let mut text = String::from(
        "| row | config | f | verdict | native | cells pred = built | 2-D cells × layers | first layer blade / endwall (m) | det min (fail) | weight min | skew max | non-ortho max (>70) | nonpos / distorted | QT-6 node µm | chordal µm (thr) | legacy screen µm | periodic m | D42 bulk (>3) | Picard (unconv.) | plan · gen · audit · write s | gen µs/cell | native s (container) | peak RSS MiB | repeat |\n\
         |---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n",
    );
    for row in rows {
        let native = row
            .check_mesh
            .as_ref()
            .map(|c| {
                if c.mesh_ok {
                    "`Mesh OK`".to_string()
                } else {
                    format!("Failed {}", c.failed_checks)
                }
            })
            .or_else(|| {
                row.su2.as_ref().map(|s| {
                    format!(
                        "SU2 {} ({})",
                        if s.accepted { "accepted" } else { "refused" },
                        s.surface_reorientations.len()
                    )
                })
            })
            .unwrap_or_else(|| "–".to_string());
        let native_s = row
            .check_mesh
            .as_ref()
            .map(|c| (c.runtime_s, c.container_memory.as_str()))
            .or_else(|| {
                row.su2
                    .as_ref()
                    .map(|s| (s.runtime_s, s.container_memory.as_str()))
            })
            .map_or("–".to_string(), |(seconds, memory)| {
                format!("{seconds:.1} ({memory})")
            });
        text.push_str(&format!(
            "| {} | {} | {}{} | **{}**{} | {} | {} = {} | {} × {} | {} / {} | {} ({}) | {} | {} | {} ({}) | {} / {} | {} | {} ({}) | {} | {} | {} ({}) | {} ({}) | {} · {} · {} · {} | {} | {} | {:.0} | {} |\n",
            row.row,
            row.configuration,
            row.factor,
            if row.diagnostic { " (diag.)" } else { "" },
            row.verdict,
            row.opengrid_verdict
                .as_ref()
                .map_or(String::new(), |v| format!(" (OpenGrid {v})")),
            native,
            count(row.predicted_cells),
            count(row.built_cells),
            count(row.cells_2d),
            count(row.layers),
            sci(row.first_layer_blade_m),
            sci(row.first_layer_endwall_m),
            sci(row.determinant_min),
            count(row.determinant_failed),
            cell(row.weight_min, 3),
            cell(row.skewness_max, 2),
            cell(row.non_orthogonality_max, 1),
            count(row.non_orthogonality_over_70),
            count(row.nonpositive),
            count(row.distorted),
            row.fidelity_node_m.map_or("–".to_string(), |v| format!("{:.2e}", 1e6 * v)),
            row.fidelity_chordal_m.map_or("–".to_string(), |v| format!("{:.1}", 1e6 * v)),
            row.fidelity_chordal_threshold_m.map_or("–".to_string(), |v| format!("≤ {:.0}", 1e6 * v)),
            row.legacy_screen_m.map_or("–".to_string(), |v| format!("{:.1}", 1e6 * v)),
            sci(row.periodic_mismatch_m),
            cell(row.bulk_adjacent_ratio, 2),
            count(row.bulk_adjacent_above_target),
            count(row.picard_steps),
            count(row.unconverged_spans),
            cell(row.plan_s, 1),
            cell(row.generate_s, 1),
            cell(row.audit_s, 1),
            cell(row.write_s, 1),
            cell(row.generate_us_per_cell, 2),
            native_s,
            row.peak_rss_mib,
            row.repeat_identical
                .map_or("–".to_string(), |same| if same { "identical" } else { "DIFFERS" }.to_string()),
        ));
        let qt6 = (!row.qt6.is_empty()).then(|| qt6_text(&row.qt6));
        for (what, note) in [
            ("refusal", &row.reason),
            ("QT-6", &qt6),
            ("D42 site", &row.bulk_adjacent_site),
            ("non-ortho site", &row.non_orthogonality_site),
            ("min det site", &row.determinant_site),
        ] {
            if let Some(note) = note {
                text.push_str(&format!("|  | ↳ {what}: {} |\n", note.replace('|', "/")));
            }
        }
    }
    text
}

fn passes(row: &Row) -> bool {
    row.verdict == "PASS" || row.verdict == "PASS_WITH_NOTES"
}

fn summary(devset: &Devset3d, rows: &[Row]) -> Vec<String> {
    let mut lines = Vec::new();
    for configuration in &devset.configuration {
        let selected: Vec<&Row> = rows
            .iter()
            .filter(|row| row.configuration == configuration.id && row.factor == 1.0)
            .collect();
        if selected.is_empty() {
            continue;
        }
        let failed: Vec<String> = selected
            .iter()
            .filter(|row| !passes(row))
            .map(|row| format!("{} ({})", row.row, row.verdict))
            .collect();
        lines.push(format!(
            "factor 1, {} ({} profile): {}/{} pass{}",
            configuration.id,
            configuration.profile,
            selected.len() - failed.len(),
            selected.len(),
            if failed.is_empty() {
                String::new()
            } else {
                format!("; not passing: {}", failed.join(", "))
            }
        ));
    }
    for ladder in &devset.ladder {
        let levels: Vec<&Row> = rows
            .iter()
            .filter(|row| row.row == ladder.row && row.configuration == ladder.configuration)
            .collect();
        let Some(base) = levels
            .iter()
            .find(|row| row.factor == 1.0)
            .and_then(|row| row.built_cells)
        else {
            continue;
        };
        let parts: Vec<String> = levels
            .iter()
            .filter_map(|row| {
                row.built_cells.map(|cells| {
                    let deviation = cells as f64 / (base as f64 * row.factor.powi(3)) - 1.0;
                    format!(
                        "f {}{} {} cells ({:+.2} % against f³, {}, {:.2} µs/cell, peak {:.0} MiB)",
                        row.factor,
                        if row.diagnostic { " (diag.)" } else { "" },
                        cells,
                        100.0 * deviation,
                        row.verdict,
                        row.generate_us_per_cell.unwrap_or(f64::NAN),
                        row.peak_rss_mib
                    )
                })
            })
            .collect();
        lines.push(format!(
            "ladder {} {}: {}",
            ladder.row,
            ladder.configuration,
            parts.join("; ")
        ));
    }
    let repeats: Vec<bool> = rows.iter().filter_map(|row| row.repeat_identical).collect();
    if !repeats.is_empty() {
        lines.push(format!(
            "repeats bitwise identical: {}/{}",
            repeats.iter().filter(|same| **same).count(),
            repeats.len()
        ));
    }
    if let Some(row) = rows
        .iter()
        .max_by(|a, b| a.peak_rss_mib.total_cmp(&b.peak_rss_mib))
    {
        lines.push(format!(
            "largest process peak RSS: {:.0} MiB after {} (ru_maxrss is a process high-water)",
            row.peak_rss_mib,
            label(row)
        ));
    }
    lines
}

/// Run the 3-D development set; returns the report and whether every profile verdict passed.
pub fn run(options: &Options) -> Result<(Report, bool), Error> {
    let manifest_bytes = fs::read(&options.manifest)?;
    let devset = Devset3d::load(&options.manifest)?;
    let mut loaded = Vec::new();
    for entry in &devset.row {
        if options.rows.is_empty() || options.rows.contains(&entry.id) {
            loaded.push(load_entry(&options.root, entry)?);
        }
    }
    let mut rows = Vec::new();
    for section in &loaded {
        for configuration in &devset.configuration {
            if !options.configurations.is_empty()
                && !options.configurations.contains(&configuration.id)
            {
                continue;
            }
            let ladder = devset
                .ladder
                .iter()
                .find(|l| l.row == section.entry.id && l.configuration == configuration.id);
            let mut levels: Vec<(f64, bool)> = match ladder {
                Some(ladder) => ladder
                    .factors
                    .iter()
                    .map(|f| (*f, false))
                    .chain(ladder.diagnostic.iter().map(|f| (*f, true)))
                    .collect(),
                None => vec![(1.0, false)],
            };
            if !options.factors.is_empty() {
                levels.retain(|(factor, _)| options.factors.contains(factor));
            }
            for (factor, diagnostic) in levels {
                let row = mesh_row(&devset, section, configuration, factor, diagnostic, options)?;
                eprintln!(
                    "devset-3d {}: {} ({} cells, plan {} s, gen {} s, peak {:.0} MiB)",
                    label(&row),
                    row.verdict,
                    count(row.built_cells),
                    cell(row.plan_s, 1),
                    cell(row.generate_s, 1),
                    row.peak_rss_mib
                );
                rows.push(row);
            }
        }
    }
    let demos = if options.demos {
        demos(&devset, &loaded)?
    } else {
        Vec::new()
    };
    let summary = summary(&devset, &rows);
    let cases = loaded
        .iter()
        .map(|section| {
            InputHash::of_bytes(
                &section.entry.case.display().to_string(),
                &section.case_bytes,
                Some(section.case.semantic_sha256.clone()),
            )
        })
        .collect();
    let passed = rows.iter().all(passes);
    let report = Report {
        devset_sha256: hex::encode(Sha256::digest(&manifest_bytes)),
        cases,
        rows,
        demos,
        summary,
    };
    if let Some(output) = &options.output {
        write_json(&output.join("devset-3d.json"), &report)?;
        fs::write(output.join("devset-3d.md"), render(&report))?;
    }
    Ok((report, passed))
}

/// The table, the summary and the demos as Markdown.
pub fn render(report: &Report) -> String {
    let mut text = table(&report.rows);
    text.push('\n');
    for line in &report.summary {
        text.push_str(&format!("- {line}\n"));
    }
    if !report.demos.is_empty() {
        text.push_str("\nFail-closed demos:\n");
        for demo in &report.demos {
            text.push_str(&format!(
                "- {} on {}: {} — {}\n",
                demo.demo,
                demo.row,
                if demo.refused {
                    "refused"
                } else {
                    "NOT REFUSED"
                },
                demo.message
            ));
        }
    }
    text.push_str("\nCases:\n");
    for case in &report.cases {
        text.push_str(&format!(
            "- {} semantic {} (bytes {})\n",
            case.role,
            case.semantic_sha256.as_deref().unwrap_or("–"),
            case.sha256
        ));
    }
    text
}

/// Every row's spec at factor 1 in both configurations, as JSON files in `directory`.
pub fn write_specs(options: &Options, directory: &Path) -> Result<Vec<PathBuf>, Error> {
    let devset = Devset3d::load(&options.manifest)?;
    let mut written = Vec::new();
    for entry in &devset.row {
        if !options.rows.is_empty() && !options.rows.contains(&entry.id) {
            continue;
        }
        let loaded = load_entry(&options.root, entry)?;
        for configuration in &devset.configuration {
            let path = directory.join(format!("{}-{}.json", entry.id, configuration.id));
            write_json(&path, &spec(&devset, &loaded, configuration, 1.0))?;
            written.push(path);
        }
    }
    Ok(written)
}

#[cfg(test)]
mod tests {
    use super::*;
    use opengrid_grid::stack::RowMesh;

    const GOLDEN: &str = "tests/fixtures/stack-golden.json";
    /// LSRR S1 and Rotor 37 in both configurations at factor ½ (order 044's parity sets, at the
    /// product's defaults).
    const SETS: [(&str, &str); 4] = [
        ("lsrr-s1", "S-su2-3d"),
        ("lsrr-s1", "S-foam-3d"),
        ("r37", "S-su2-3d"),
        ("r37", "S-foam-3d"),
    ];
    const FACTOR: f64 = 0.5;

    fn root() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    fn platform() -> String {
        format!("{}-{}", std::env::consts::OS, std::env::consts::ARCH)
    }

    /// `row/configuration` → the stacked row's counts, semantic hash (coordinates at 1e-12 chord,
    /// AR-8) and the raw SHA-256 of its points' bits on this platform.
    fn regenerate() -> BTreeMap<String, serde_json::Value> {
        let root = root();
        let devset = Devset3d::load(&root.join("cases/devset-3d.toml")).unwrap();
        let mut out = BTreeMap::new();
        for (row_id, configuration_id) in SETS {
            let entry = devset.row.iter().find(|e| e.id == row_id).unwrap();
            let loaded = load_entry(&root, entry).unwrap();
            let configuration = devset.configuration(configuration_id).unwrap();
            let spec = spec(&devset, &loaded, configuration, FACTOR);
            let params = StackParams::from_spec(&spec).unwrap();
            let plan = stack::plan(loaded.case.clone(), &params).unwrap();
            let mesh = stack::build(&plan).unwrap();
            let row = RowMesh::new(&plan, mesh, &spec);
            out.insert(
                format!("{row_id}/{configuration_id}"),
                serde_json::json!({
                    "case_semantic_sha256": row.case_semantic_sha256,
                    "cells": row.counts.cells,
                    "spans": row.counts.spans,
                    "mesh_semantic_sha256": row.semantic_sha256,
                    "points_raw_sha256": row.points_raw_sha256(),
                    "raw_platform": platform(),
                }),
            );
        }
        out
    }

    /// The stacked rows against the golden file; `OPENGRID_WRITE_GOLDEN=1` rewrites it from this
    /// run. The semantic hash is judged everywhere; the raw hash of the points' bits only on the
    /// platform that wrote it, where debug and release builds must both reproduce it.
    #[test]
    fn golden_hashes_of_the_stacked_rows_at_factor_one_half() {
        let rows = regenerate();
        let path = root().join(GOLDEN);
        if std::env::var("OPENGRID_WRITE_GOLDEN").as_deref() == Ok("1") {
            let golden = serde_json::json!({
                "schema_version": 1,
                "note": "Stacked rows of cases/devset-3d.toml at factor 0.5 through the product path (spec, StackParams::from_spec, plan, build, RowMesh): semantic hashes with coordinates at 1e-12 chord (AR-8) and, for the writing platform, the raw SHA-256 of the points' bits, which debug and release builds both reproduce (opengrid_geom::sin_cos). Re-sealed by order 055: at this factor Rotor 37's outlet law carries the endwall marks of its 7.2 degree hub break; LSRR S1 has no meridian break and is unchanged. Regenerate with OPENGRID_WRITE_GOLDEN=1 cargo test --release -p opengrid-cli golden_hashes_of_the_stacked_rows.",
                "rows": rows,
            });
            fs::write(&path, serde_json::to_string_pretty(&golden).unwrap() + "\n").unwrap();
        }
        let golden: serde_json::Value =
            serde_json::from_str(&fs::read_to_string(&path).unwrap()).unwrap();
        for (key, value) in &rows {
            let expected = &golden["rows"][key];
            for field in [
                "case_semantic_sha256",
                "cells",
                "spans",
                "mesh_semantic_sha256",
            ] {
                assert_eq!(expected[field], value[field], "{key} {field}");
            }
            if expected["raw_platform"] == value["raw_platform"] {
                assert_eq!(
                    expected["points_raw_sha256"], value["points_raw_sha256"],
                    "{key}: the points' bits differ from the golden build's"
                );
            }
        }
    }

    #[test]
    fn every_row_spec_is_a_valid_blade_row_form_with_the_clearance_excluded() {
        let root = root();
        let devset = Devset3d::load(&root.join("cases/devset-3d.toml")).unwrap();
        assert_eq!(devset.row.len(), 7);
        let entry = &devset.row[0];
        let loaded = Loaded {
            entry: entry.clone(),
            case_bytes: Vec::new(),
            case: BladeRowSpec::from_json(&fs::read_to_string(root.join(&entry.case)).unwrap())
                .unwrap(),
            chord_m: 0.2,
        };
        for configuration in &devset.configuration {
            let spec = spec(&devset, &loaded, configuration, 1.25);
            spec.validate().unwrap();
            let row = spec.row.as_ref().unwrap();
            assert_eq!(row.clearance, ClearanceTreatment::Excluded);
            assert!(row.confirm_refusal);
            assert_eq!(spec.spacing.first_layer_m, devset.spacing.first_layer * 0.2);
            StackParams::from_spec(&spec).unwrap();
        }
        let ladders: Vec<(&str, &str)> = devset
            .ladder
            .iter()
            .map(|l| (l.row.as_str(), l.configuration.as_str()))
            .collect();
        assert_eq!(ladders, [("lsrr-s1", "S-foam-3d"), ("r37", "S-su2-3d")]);
        assert!(
            devset
                .ladder
                .iter()
                .all(|l| l.factors == [1.0, 1.25, 1.5625])
        );
    }
}
