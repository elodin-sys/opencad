//! The development set as a product command (WA-15, GUIDE M3): every section of
//! `cases/devset.toml` in both configurations and on its ladder, written in every native format
//! and judged by its profile's gate (`su2`: the SU2 8.5 dry run; `openfoam`: the literal stock
//! `checkMesh` verdict, D31), in one table.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use opengrid_geom::SectionSource;
use opengrid_grid::conventional::{OhError, OhGrid, plan_ring, plan_wall, resolve};
use opengrid_grid::planar::{norm, sub};
use opengrid_io::{BuildInfo, InputCounts, InputHash, PerfCollector, write_bulk_sets};
use opengrid_quality::{DEFAULT_TARGETS, QualityProfile, QualityVerdict};
use opengrid_topo::{
    FirstLayerRule, MESH_SPEC_SCHEMA_VERSION, MeshBudget, MeshSpec, PeriodicSpec, SectionSpec,
    SpacingSpec, StationSpec, TemplateKind,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::native;
use crate::section::{self, Error};

/// Span distance within which a stored section answers a nominal span.
const SPAN_TOLERANCE: f64 = 1e-3;

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct RelativeSpacing {
    pub first_layer: f64,
    pub le_te: f64,
    pub max_tangential: f64,
    pub core: f64,
    pub inlet_outlet: f64,
    pub growth: f64,
    pub extrusion: f64,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Configuration {
    pub id: String,
    pub profile: QualityProfile,
    pub first_layer_rule: FirstLayerRule,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Entry {
    pub id: String,
    pub case: PathBuf,
    #[serde(default)]
    pub span: Option<f64>,
    pub stations: StationSpec,
    pub periodic: PeriodicSpec,
    #[serde(default)]
    pub ladder: Option<String>,
    #[serde(default)]
    pub legacy_cells: Option<Vec<usize>>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Devset {
    pub schema_version: u32,
    pub spacing: RelativeSpacing,
    pub budget: MeshBudget,
    pub configuration: Vec<Configuration>,
    pub ladders: BTreeMap<String, Vec<f64>>,
    pub section: Vec<Entry>,
}

impl Devset {
    pub fn load(path: &Path) -> Result<Self, Error> {
        let devset: Self = toml::from_str(&fs::read_to_string(path)?)?;
        if devset.schema_version != 1 {
            return Err(format!("{}: schema version must be 1", path.display()).into());
        }
        Ok(devset)
    }

    pub fn factors(&self, entry: &Entry) -> Result<Vec<f64>, Error> {
        match &entry.ladder {
            None => Ok(vec![1.0]),
            Some(name) => Ok(self
                .ladders
                .get(name)
                .ok_or_else(|| format!("{}: unknown ladder {name}", entry.id))?
                .clone()),
        }
    }

    pub fn configuration(&self, id: &str) -> Result<&Configuration, Error> {
        Ok(self
            .configuration
            .iter()
            .find(|configuration| configuration.id == id)
            .ok_or_else(|| format!("unknown configuration {id}"))?)
    }
}

/// A development-set section as meshed: its source, the stored span and the chord.
pub struct Loaded {
    pub entry: Entry,
    pub source: SectionSource,
    pub span: Option<f64>,
    pub span_note: Option<String>,
    pub chord_m: f64,
}

/// The stored span that answers a nominal one (see `cases/devset.toml`).
fn stored_span(
    source: &SectionSource,
    nominal: Option<f64>,
) -> Result<(Option<f64>, Option<String>), Error> {
    let (row, nominal) = match (source, nominal) {
        (SectionSource::Synthetic(_), None) => return Ok((None, None)),
        (SectionSource::Synthetic(_), Some(_)) => {
            return Err("an analytic case takes no span".into());
        }
        (SectionSource::BladeRow(_), None) => return Err("a blade-row entry needs a span".into()),
        (SectionSource::BladeRow(row), Some(nominal)) => (row, nominal),
        (SectionSource::PlanarLoop(_), None) => return Ok((None, None)),
        (SectionSource::PlanarLoop(_), Some(_)) => return Err("a planar loop takes no span".into()),
    };
    let spans = row
        .blade
        .sections
        .iter()
        .map(|section| section.span_fraction)
        .collect::<Vec<_>>();
    let nearest = spans
        .iter()
        .copied()
        .min_by(|a, b| (a - nominal).abs().total_cmp(&(b - nominal).abs()))
        .ok_or("the blade row stores no section")?;
    if (nearest - nominal).abs() <= SPAN_TOLERANCE {
        return Ok((Some(nearest), None));
    }
    let end = match nominal {
        0.0 => spans.iter().copied().fold(f64::INFINITY, f64::min),
        1.0 => spans.iter().copied().fold(f64::NEG_INFINITY, f64::max),
        _ => {
            return Err(
                format!("no stored section within {SPAN_TOLERANCE} of span {nominal}").into(),
            );
        }
    };
    let side = if nominal == 0.0 {
        "innermost"
    } else {
        "outermost"
    };
    Ok((
        Some(end),
        Some(format!(
            "{side} stored span {end} (no section at {nominal})"
        )),
    ))
}

fn provisional_spec(entry: &Entry, span: Option<f64>) -> MeshSpec {
    MeshSpec {
        schema_version: MESH_SPEC_SCHEMA_VERSION,
        topology: TemplateKind::Oh,
        profile: QualityProfile::Su2,
        spacing: SpacingSpec {
            first_layer_m: 1.0,
            first_layer_rule: FirstLayerRule::Spacing,
            growth: 1.18,
            le_te_m: 1.0,
            max_tangential_m: 1.0,
            core_m: 1.0,
            inlet_outlet_m: 1.0,
        },
        stations: entry.stations.clone(),
        refinement_factor: 1.0,
        periodic: entry.periodic.clone(),
        section: SectionSpec {
            wall_deviation: None,
            span_fraction: span,
            extrusion_thickness_m: Some(1.0),
        },
        targets: DEFAULT_TARGETS,
        budget: MeshBudget {
            max_cells: 1,
            wall_s: 1.0,
        },
        row: None,
    }
}

pub fn load_entry(root: &Path, entry: &Entry) -> Result<Loaded, Error> {
    let source = SectionSource::from_json(&fs::read_to_string(root.join(&entry.case))?)?;
    let (span, span_note) = stored_span(&source, entry.span)?;
    let chord_m = resolve(&source, &provisional_spec(entry, span))?
        .section
        .chord_m();
    Ok(Loaded {
        entry: entry.clone(),
        source,
        span,
        span_note,
        chord_m,
    })
}

/// The section's spec in `configuration` at `factor`: the relative law at its chord.
pub fn spec(
    devset: &Devset,
    loaded: &Loaded,
    configuration: &Configuration,
    factor: f64,
) -> MeshSpec {
    let (relative, chord) = (&devset.spacing, loaded.chord_m);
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
        periodic: loaded.entry.periodic.clone(),
        section: SectionSpec {
            wall_deviation: None,
            span_fraction: loaded.span,
            extrusion_thickness_m: match loaded.source {
                SectionSource::Synthetic(_) => None,
                SectionSource::BladeRow(_) | SectionSource::PlanarLoop(_) => {
                    Some(relative.extrusion * chord)
                }
            },
        },
        targets: DEFAULT_TARGETS,
        budget: devset.budget.clone(),
        row: None,
    }
}

/// Largest ratio of adjacent tangential wall intervals (both ways).
pub fn wall_tangential_ratio(grid: &OhGrid) -> f64 {
    let points = &grid.wall_nodes.points;
    let n = points.len();
    let length = |k: usize| norm(sub(points[(k + 1) % n], points[k]));
    (0..n)
        .map(|k| {
            let (a, b) = (length((k + n - 1) % n), length(k));
            (a / b).max(b / a)
        })
        .fold(0.0, f64::max)
}

/// First passage spacing off the hole edges against the prescribed target (the ring's next
/// spacing), corners excluded: the largest ratio (both ways) and the fraction within 5 %.
pub fn hole_edge_spacing(grid: &OhGrid) -> (f64, f64) {
    let lay = grid.passage_initial.plan.layout;
    let target = grid.passage_initial.plan.first_spacing_m;
    let at = |i: usize, j: usize| grid.passage_final[lay.index(i, j)];
    let mut ratios = Vec::new();
    for m in 1..lay.n_s {
        let i = lay.i_a + m;
        ratios.push(norm(sub(at(i, lay.j_a - 1), at(i, lay.j_a))) / target);
        ratios.push(norm(sub(at(i, lay.j_b + 1), at(i, lay.j_b))) / target);
    }
    for n in 1..lay.n_e {
        let j = lay.j_a + n;
        ratios.push(norm(sub(at(lay.i_a - 1, j), at(lay.i_a, j))) / target);
        ratios.push(norm(sub(at(lay.i_b + 1, j), at(lay.i_b, j))) / target);
    }
    let worst = ratios.iter().map(|r| r.max(1.0 / r)).fold(0.0, f64::max);
    let within = ratios.iter().filter(|r| (*r - 1.0).abs() <= 0.05).count();
    (worst, within as f64 / ratios.len().max(1) as f64)
}

/// Minimum scaled corner Jacobian of the ring cells and of the passage cells.
fn min_scj_by_region(section: &opengrid_grid::SectionMesh) -> (f64, f64) {
    let (mut ring, mut bulk) = (f64::INFINITY, f64::INFINITY);
    for (quad, block) in section.quads.iter().zip(&section.quad_blocks) {
        let [a, b, c, d] = quad.map(|label| section.points[label]);
        let scj = opengrid_grid::planar::quad_min_scj(a, b, c, d);
        if *block == 0 {
            ring = ring.min(scj);
        } else {
            bulk = bulk.min(scj);
        }
    }
    (ring, bulk)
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
    pub periodic_max_distance_m: Option<f64>,
    pub runtime_s: f64,
    /// The container's memory limit (the sizing law's, `native::ContainerMemory`).
    pub container_memory: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Row {
    pub section: String,
    pub configuration: String,
    pub factor: f64,
    pub profile: QualityProfile,
    pub case_semantic_sha256: String,
    pub span: Option<f64>,
    pub span_note: Option<String>,
    /// The profile's verdict: `PASS`/`FAIL` from the native gate, OpenGrid's own without it,
    /// `REFUSED` for a fail-closed refusal.
    pub verdict: String,
    pub opengrid_verdict: Option<String>,
    pub reason: Option<String>,
    pub predicted_cells: Option<usize>,
    pub built_cells: Option<usize>,
    pub wall_nodes: Option<usize>,
    pub ring_layers: Option<usize>,
    pub picard_steps: Option<usize>,
    pub termination: Option<String>,
    pub min_scj_ring: Option<f64>,
    pub min_scj_bulk: Option<f64>,
    pub nonpositive: Option<usize>,
    pub determinant_min: Option<f64>,
    pub determinant_failed: Option<usize>,
    pub weight_min: Option<f64>,
    pub weight_failed: Option<usize>,
    pub skewness_max: Option<f64>,
    pub skewness_failed: Option<usize>,
    pub non_orthogonality_max: Option<f64>,
    pub non_orthogonality_over_70: Option<usize>,
    pub wall_tangential_ratio: Option<f64>,
    pub hole_edge_ratio_max: Option<f64>,
    pub hole_edge_within_5_percent: Option<f64>,
    /// Bulk adjacent-cell area ratio (order 040) and its ring wall-normal counterpart.
    pub bulk_adjacent_ratio: Option<f64>,
    pub bulk_adjacent_site: Option<String>,
    pub wall_normal_adjacent_ratio: Option<f64>,
    pub first_layer_m: Option<f64>,
    pub planned_max_wall_spacing_m: Option<f64>,
    pub ring_thickness_m: Option<f64>,
    pub periodic_mismatch_m: Option<f64>,
    pub mesh_semantic_sha256: Option<String>,
    pub repeat_identical: Option<bool>,
    pub check_mesh: Option<CheckMeshRow>,
    pub su2: Option<Su2Row>,
    pub generate_s: Option<f64>,
    pub write_s: Option<f64>,
}

impl Row {
    fn new(loaded: &Loaded, configuration: &Configuration, factor: f64) -> Self {
        Self {
            section: loaded.entry.id.clone(),
            configuration: configuration.id.clone(),
            factor,
            profile: configuration.profile,
            case_semantic_sha256: loaded.source.semantic_sha256().to_string(),
            span: loaded.span,
            span_note: loaded.span_note.clone(),
            verdict: String::new(),
            opengrid_verdict: None,
            reason: None,
            predicted_cells: None,
            built_cells: None,
            wall_nodes: None,
            ring_layers: None,
            picard_steps: None,
            termination: None,
            min_scj_ring: None,
            min_scj_bulk: None,
            nonpositive: None,
            determinant_min: None,
            determinant_failed: None,
            weight_min: None,
            weight_failed: None,
            skewness_max: None,
            skewness_failed: None,
            non_orthogonality_max: None,
            non_orthogonality_over_70: None,
            wall_tangential_ratio: None,
            hole_edge_ratio_max: None,
            hole_edge_within_5_percent: None,
            bulk_adjacent_ratio: None,
            bulk_adjacent_site: None,
            wall_normal_adjacent_ratio: None,
            first_layer_m: None,
            planned_max_wall_spacing_m: None,
            ring_thickness_m: None,
            periodic_mismatch_m: None,
            mesh_semantic_sha256: None,
            repeat_identical: None,
            check_mesh: None,
            su2: None,
            generate_s: None,
            write_s: None,
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Demo {
    pub demo: String,
    pub section: String,
    pub refused: bool,
    pub message: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Report {
    pub devset_sha256: String,
    pub corner_grading: Option<bool>,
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
    pub factor_one_only: bool,
    pub sections: Vec<String>,
    pub timeout: Duration,
    pub corner_grading: Option<bool>,
    /// Write every mesh's failed and noted sets beside its evidence manifest.
    pub bulk_evidence: bool,
}

fn verdict_text(verdict: QualityVerdict) -> String {
    serde_json::to_value(verdict)
        .ok()
        .and_then(|value| value.as_str().map(str::to_string))
        .unwrap_or_default()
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

fn label(row: &Row) -> String {
    format!("{}/{}/f{:.4}", row.section, row.configuration, row.factor)
}

/// One mesh: pipeline, writers, repeat, native gates and the row.
fn mesh_row(
    devset: &Devset,
    loaded: &Loaded,
    configuration: &Configuration,
    factor: f64,
    options: &Options,
) -> Result<Row, Error> {
    let mut row = Row::new(loaded, configuration, factor);
    let spec = spec(devset, loaded, configuration, factor);
    let fixture = label(&row);
    let mut collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let run = match section::run_section(
        &mut collector,
        &loaded.source,
        &spec,
        Some(fixture.clone()),
        options.corner_grading,
    ) {
        Ok(run) => run,
        Err(error) => {
            row.verdict = if error.downcast_ref::<OhError>().is_some() {
                "REFUSED".to_string()
            } else {
                "ERROR".to_string()
            };
            row.reason = Some(error.to_string());
            return Ok(row);
        }
    };
    let generate_s = collector_total(&collector);
    let scratch = tempfile::tempdir()?;
    let directory = match (&options.output, options.keep_meshes) {
        (Some(output), true) => output
            .join("meshes")
            .join(&row.section)
            .join(format!("{}-f{:.4}", row.configuration, factor)),
        _ => scratch.path().to_path_buf(),
    };
    fs::create_dir_all(&directory)?;
    let writes = section::write_section_formats(&collector, &run.section, &run.poly, &directory)?;
    let perf = collector.finish(Some(spec.budget.wall_s));
    row.write_s = Some(perf.total_wall_s - generate_s);
    row.generate_s = Some(generate_s);
    if options.repeat {
        let mut again = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
        let second = section::run_section(
            &mut again,
            &loaded.source,
            &spec,
            Some(fixture.clone()),
            options.corner_grading,
        )?;
        row.repeat_identical = Some(second.section == run.section && second.quality == run.quality);
    }
    let quality = &run.quality;
    let exact = &quality.exact_openfoam;
    let section = &run.section;
    let (ring_scj, bulk_scj) = min_scj_by_region(section);
    let (hole_ratio, hole_within) = hole_edge_spacing(&run.grid);
    row.opengrid_verdict = Some(verdict_text(quality.verdict));
    row.predicted_cells = Some(run.grid.prediction.cells);
    row.built_cells = Some(section.quads.len());
    row.wall_nodes = Some(section.counts.wall_nodes);
    row.ring_layers = Some(section.counts.ring_layers);
    row.picard_steps = Some(section.smoothing.iterations);
    row.termination = Some(
        serde_json::to_value(section.smoothing.termination)?
            .as_str()
            .unwrap_or_default()
            .to_string(),
    );
    row.min_scj_ring = Some(ring_scj);
    row.min_scj_bulk = Some(bulk_scj);
    row.nonpositive = Some(quality.quad.nonpositive_count);
    row.determinant_min = exact.cell_determinant.minimum;
    row.determinant_failed = Some(exact.cell_determinant.count_failed);
    row.weight_min = exact.interpolation_weight.minimum;
    row.weight_failed = Some(exact.interpolation_weight.count_failed);
    row.skewness_max = exact.skewness.maximum;
    row.skewness_failed = Some(exact.skewness.count_failed);
    row.non_orthogonality_max = exact.non_orthogonality.maximum;
    row.non_orthogonality_over_70 = exact.failed_sets.get("nonOrthoFaces").map(|set| set.count);
    row.wall_tangential_ratio = Some(wall_tangential_ratio(&run.grid));
    row.hole_edge_ratio_max = Some(hole_ratio);
    row.hole_edge_within_5_percent = Some(hole_within);
    let adjacent = &quality.adjacent_cell_ratio;
    row.bulk_adjacent_ratio = adjacent.bulk.as_ref().map(|face| face.ratio);
    row.bulk_adjacent_site = adjacent.bulk.as_ref().map(|face| {
        format!(
            "{}/{} ({:.2}, {:.2}) mm",
            face.cells[0].0,
            face.cells[1].0,
            1e3 * face.location_m[0],
            1e3 * face.location_m[1]
        )
    });
    row.wall_normal_adjacent_ratio = adjacent.wall_normal.as_ref().map(|face| face.ratio);
    row.first_layer_m = Some(section.law.first_layer_m);
    row.planned_max_wall_spacing_m = Some(run.grid.planned_max_wall_spacing_m);
    row.ring_thickness_m = Some(section.ring.thickness_m);
    row.periodic_mismatch_m = Some(quality.periodic_mismatch_m);
    row.mesh_semantic_sha256 = Some(section.semantic_sha256.clone());
    let mut native_check = None;
    let mut transcripts = Vec::new();
    if options.native {
        let (check, transcript, memory) =
            native::check(&directory, section.quads.len(), options.timeout)?;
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
        let (su2, transcript) = native::su2_dry_run(
            &directory.join("config.cfg"),
            section.quads.len(),
            options.timeout,
        )?;
        row.su2 = Some(Su2Row {
            accepted: su2.result.accepted,
            volume_elements_oriented: su2.result.volume_elements_oriented,
            surface_reorientations: su2.result.surface_reorientations.clone(),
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
    if let Some(output) = &options.output {
        let evidence = output
            .join("evidence")
            .join(&row.section)
            .join(format!("{}-f{:.4}", row.configuration, factor));
        let inputs = vec![InputHash::of_bytes(
            "case",
            &fs::read(options.root.join(&loaded.entry.case))?,
            Some(row.case_semantic_sha256.clone()),
        )];
        let mut manifest =
            section::section_manifest(&run, &spec, inputs, &writes, &directory, perf)?;
        manifest.native = native_check;
        let mut manifest = manifest.seal()?;
        if options.bulk_evidence {
            manifest.bulk_evidence = Some(write_bulk_sets(&evidence, run.quality.label_sets())?);
        }
        write_json(&evidence.join("manifest.json"), &manifest)?;
        write_json(&evidence.join("spec.json"), &spec)?;
        for (name, text) in transcripts {
            fs::write(evidence.join(name), text)?;
        }
    }
    Ok(row)
}

fn collector_total(collector: &PerfCollector) -> f64 {
    collector.clone().finish(None).total_wall_s
}

/// The fail-closed demos: every section's S-foam spec with the margin halved is refused by the
/// D32 check before any ring coordinate; a ring forced to four core spacings on `bj-hub` fails the
/// throat check with its admissible thickness.
fn demos(devset: &Devset, loaded: &[Loaded]) -> Result<Vec<Demo>, Error> {
    let foam = devset.configuration("S-foam")?;
    let halved = Configuration {
        id: "S-foam/2".to_string(),
        profile: QualityProfile::Openfoam,
        first_layer_rule: match foam.first_layer_rule {
            FirstLayerRule::D32Margin { margin } => FirstLayerRule::D32Margin {
                margin: 0.5 * margin,
            },
            FirstLayerRule::Spacing => return Err("S-foam must use a D32 margin".into()),
        },
    };
    let mut out = Vec::new();
    for section in loaded {
        let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
        let result = section::plan_section(
            &collector,
            &section.source,
            &spec(devset, section, &halved, 1.0),
            None,
        );
        out.push(Demo {
            demo: "d32_halved_s_foam_first_layer".to_string(),
            section: section.entry.id.clone(),
            refused: result.is_err(),
            message: match result {
                Err(error) => error.to_string(),
                Ok(_) => "not refused".to_string(),
            },
        });
    }
    if let Some(bj) = loaded.iter().find(|section| section.entry.id == "bj-hub") {
        let su2 = devset.configuration("S-su2")?;
        let mut resolved = resolve(&bj.source, &spec(devset, bj, su2, 1.0))?;
        resolved.params.ring_outer_layer_m = Some(4.0 * resolved.law.core_m);
        let wall = plan_wall(&resolved.section, &resolved.law, &resolved.params)?;
        let result = plan_ring(&resolved.section, &wall, &resolved.params);
        out.push(Demo {
            demo: "throat_ring_forced_to_four_core_spacings".to_string(),
            section: bj.entry.id.clone(),
            refused: matches!(result, Err(OhError::ThroatClearance { .. })),
            message: match result {
                Err(error) => error.to_string(),
                Ok(_) => "not refused".to_string(),
            },
        });
    }
    Ok(out)
}

fn cell(value: Option<f64>, digits: usize) -> String {
    value.map_or_else(|| "–".to_string(), |v| format!("{v:.digits$}"))
}

fn sci(value: Option<f64>) -> String {
    value.map_or_else(|| "–".to_string(), |v| format!("{v:.2e}"))
}

fn count(value: Option<usize>) -> String {
    value.map_or_else(|| "–".to_string(), |v| v.to_string())
}

pub fn table(rows: &[Row]) -> String {
    let mut text = String::from(
        "| section | config | f | profile | verdict | cells pred = built | min SCJ ring / bulk | \
         det min (fail) | weight min (fail) | skew max (fail) | non-ortho max (>70) | checkMesh | \
         SU2 (reorient.) | wall tang. | hole edge (≤5 %) | adj. bulk (ring ⊥) | Picard | t gen / write (s) | \
         t native (s) | repeat |\n\
         |---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n",
    );
    for row in rows {
        let native_s = row
            .check_mesh
            .as_ref()
            .map(|c| c.runtime_s)
            .into_iter()
            .chain(row.su2.as_ref().map(|s| s.runtime_s))
            .map(|v| format!("{v:.1}"))
            .collect::<Vec<_>>()
            .join(" / ");
        text.push_str(&format!(
            "| {}{} | {} | {} | {} | **{}**{} | {} = {} | {} / {} | {} ({}) | {} ({}) | {} ({}) | {} ({}) | {} | {} | {} | {} ({}) | {} ({}) | {} {} | {} / {} | {} | {} |\n",
            row.section,
            row.span_note.as_ref().map_or(String::new(), |note| format!(" ({note})")),
            row.configuration,
            row.factor,
            row.profile,
            row.verdict,
            row.opengrid_verdict
                .as_ref()
                .map_or(String::new(), |v| format!(" (OpenGrid {v})")),
            count(row.predicted_cells),
            count(row.built_cells),
            cell(row.min_scj_ring, 3),
            cell(row.min_scj_bulk, 3),
            sci(row.determinant_min),
            count(row.determinant_failed),
            cell(row.weight_min, 3),
            count(row.weight_failed),
            cell(row.skewness_max, 2),
            count(row.skewness_failed),
            cell(row.non_orthogonality_max, 1),
            count(row.non_orthogonality_over_70),
            row.check_mesh.as_ref().map_or("–".to_string(), |c| if c.mesh_ok {
                "Mesh OK".to_string()
            } else {
                format!("Failed {}", c.failed_checks)
            }),
            row.su2.as_ref().map_or("–".to_string(), |s| format!(
                "{} ({})",
                if s.accepted { "accepted" } else { "refused" },
                s.surface_reorientations.len()
            )),
            cell(row.wall_tangential_ratio, 2),
            cell(row.hole_edge_ratio_max, 2),
            row.hole_edge_within_5_percent
                .map_or("–".to_string(), |v| format!("{:.0} %", 100.0 * v)),
            cell(row.bulk_adjacent_ratio, 2),
            cell(row.wall_normal_adjacent_ratio, 2),
            count(row.picard_steps),
            row.termination.as_deref().unwrap_or(""),
            cell(row.generate_s, 2),
            cell(row.write_s, 2),
            if native_s.is_empty() { "–".to_string() } else { native_s },
            row.repeat_identical
                .map_or("–".to_string(), |same| if same { "identical" } else { "DIFFERS" }.to_string()),
        ));
        if let Some(reason) = &row.reason {
            text.push_str(&format!("|  | ↳ {} |\n", reason.replace('|', "/")));
        }
    }
    text
}

/// A profile verdict that passes (`PASS_WITH_NOTES` included, GUIDE §5.3).
fn passes(row: &Row) -> bool {
    row.verdict == "PASS" || row.verdict == "PASS_WITH_NOTES"
}

fn summary(devset: &Devset, rows: &[Row]) -> Vec<String> {
    let mut lines = Vec::new();
    let at_one = |config: &str| {
        let selected = rows
            .iter()
            .filter(|row| row.configuration == config && row.factor == 1.0)
            .collect::<Vec<_>>();
        let passed = selected.iter().filter(|row| passes(row)).count();
        let failed = selected
            .iter()
            .filter(|row| !passes(row))
            .map(|row| row.section.clone())
            .collect::<Vec<_>>();
        (passed, selected.len(), failed)
    };
    for configuration in &devset.configuration {
        let (passed, total, failed) = at_one(&configuration.id);
        lines.push(format!(
            "factor 1, {} ({} profile): {passed}/{total} pass{}",
            configuration.id,
            configuration.profile,
            if failed.is_empty() {
                String::new()
            } else {
                format!("; not passing: {}", failed.join(", "))
            }
        ));
    }
    for entry in devset.section.iter().filter(|entry| entry.ladder.is_some()) {
        for configuration in &devset.configuration {
            let ladder = rows
                .iter()
                .filter(|row| row.section == entry.id && row.configuration == configuration.id)
                .collect::<Vec<_>>();
            let Some(base) = ladder
                .iter()
                .find(|row| row.factor == 1.0)
                .and_then(|row| row.built_cells)
            else {
                continue;
            };
            let parts = ladder
                .iter()
                .filter_map(|row| {
                    row.built_cells.map(|cells| {
                        let deviation =
                            cells as f64 / (base as f64 * row.factor * row.factor) - 1.0;
                        format!(
                            "f {} {} cells ({:+.2} %, {})",
                            row.factor,
                            cells,
                            100.0 * deviation,
                            row.verdict
                        )
                    })
                })
                .collect::<Vec<_>>();
            lines.push(format!(
                "ladder {} {}: {}",
                entry.id,
                configuration.id,
                parts.join("; ")
            ));
        }
        if let Some(legacy) = &entry.legacy_cells {
            let su2 = rows
                .iter()
                .filter(|row| row.section == entry.id && row.profile == QualityProfile::Su2)
                .filter_map(|row| row.built_cells)
                .collect::<Vec<_>>();
            let pairs = su2
                .iter()
                .zip(legacy)
                .map(|(cells, legacy)| {
                    format!(
                        "{cells} vs {legacy} ({:+.1} %)",
                        100.0 * (*cells as f64 / *legacy as f64 - 1.0)
                    )
                })
                .collect::<Vec<_>>();
            lines.push(format!(
                "{} S-su2 beside the legacy levels: {}",
                entry.id,
                pairs.join("; ")
            ));
        }
    }
    let repeats = rows
        .iter()
        .filter_map(|row| row.repeat_identical)
        .collect::<Vec<_>>();
    if !repeats.is_empty() {
        lines.push(format!(
            "repeats bitwise identical: {}/{}",
            repeats.iter().filter(|same| **same).count(),
            repeats.len()
        ));
    }
    let su2 = rows
        .iter()
        .filter_map(|row| row.su2.as_ref())
        .collect::<Vec<_>>();
    if !su2.is_empty() {
        lines.push(format!(
            "SU2 dry runs: {}/{} accepted, {} surface re-orientation lines",
            su2.iter().filter(|s| s.accepted).count(),
            su2.len(),
            su2.iter()
                .map(|s| s.surface_reorientations.len())
                .sum::<usize>()
        ));
    }
    let slowest = rows
        .iter()
        .filter_map(|row| Some((row.generate_s? + row.write_s?, label(row))))
        .max_by(|a, b| a.0.total_cmp(&b.0));
    if let Some((seconds, which)) = slowest {
        lines.push(format!(
            "slowest end to end (generation, audits, writers): {seconds:.2} s ({which}); budget 5 s"
        ));
    }
    lines
}

/// Run the development set; returns the report and whether every profile verdict passed.
pub fn run(options: &Options) -> Result<(Report, bool), Error> {
    let manifest_bytes = fs::read(&options.manifest)?;
    let devset = Devset::load(&options.manifest)?;
    let mut loaded = Vec::new();
    for entry in &devset.section {
        if options.sections.is_empty() || options.sections.contains(&entry.id) {
            loaded.push(load_entry(&options.root, entry)?);
        }
    }
    let mut rows = Vec::new();
    for section in &loaded {
        for configuration in &devset.configuration {
            let factors = if options.factor_one_only {
                vec![1.0]
            } else {
                devset.factors(&section.entry)?
            };
            for factor in factors {
                let row = mesh_row(&devset, section, configuration, factor, options)?;
                eprintln!(
                    "devset {}: {} ({} cells, {} s)",
                    label(&row),
                    row.verdict,
                    count(row.built_cells),
                    cell(row.generate_s, 2)
                );
                rows.push(row);
            }
        }
    }
    let demos = demos(&devset, &loaded)?;
    let summary = summary(&devset, &rows);
    let mut cases = BTreeMap::new();
    for section in &loaded {
        cases
            .entry(section.entry.case.clone())
            .or_insert_with(|| section.source.semantic_sha256().to_string());
    }
    let cases = cases
        .into_iter()
        .map(|(path, semantic)| {
            Ok(InputHash::of_bytes(
                &path.display().to_string(),
                &fs::read(options.root.join(&path))?,
                Some(semantic),
            ))
        })
        .collect::<Result<Vec<_>, Error>>()?;
    let passed = rows.iter().all(passes);
    let report = Report {
        devset_sha256: hex::encode(Sha256::digest(&manifest_bytes)),
        corner_grading: options.corner_grading,
        cases,
        rows,
        demos,
        summary,
    };
    if let Some(output) = &options.output {
        write_json(&output.join("devset.json"), &report)?;
        fs::write(output.join("devset.md"), render(&report))?;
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
    text.push_str("\nFail-closed demos:\n");
    for demo in &report.demos {
        text.push_str(&format!(
            "- {} on {}: {} — {}\n",
            demo.demo,
            demo.section,
            if demo.refused {
                "refused"
            } else {
                "NOT REFUSED"
            },
            demo.message
        ));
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

#[cfg(test)]
mod tests {
    use super::*;
    use opengrid_grid::conventional::{assemble::section_mesh, build};

    const GOLDEN: &str = "tests/fixtures/devset-golden.json";
    const FAST: [&str; 4] = ["syn-finite", "ls89", "r37-tip", "bj-hub"];

    fn root() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    /// `section/configuration` → (case semantic hash, cells, mesh semantic hash) at factor 1.
    fn regenerate(
        sections: &[&str],
        configurations: &[&str],
    ) -> BTreeMap<String, serde_json::Value> {
        let root = root();
        let devset = Devset::load(&root.join("cases/devset.toml")).unwrap();
        let mut out = BTreeMap::new();
        for entry in devset
            .section
            .iter()
            .filter(|e| sections.contains(&e.id.as_str()))
        {
            let loaded = load_entry(&root, entry).unwrap();
            for id in configurations {
                let configuration = devset.configuration(id).unwrap();
                let spec = spec(&devset, &loaded, configuration, 1.0);
                let resolved = resolve(&loaded.source, &spec).unwrap();
                let grid = build(&resolved.section, &resolved.law, &resolved.params).unwrap();
                let mesh = section_mesh(&grid, &resolved, &spec);
                out.insert(
                    format!("{}/{id}", entry.id),
                    serde_json::json!({
                        "case_semantic_sha256": mesh.case_semantic_sha256,
                        "cells": mesh.quads.len(),
                        "mesh_semantic_sha256": mesh.semantic_sha256,
                    }),
                );
            }
        }
        out
    }

    /// Compare with the golden file; `OPENGRID_WRITE_GOLDEN=1` rewrites it from this run.
    fn check(sections: &[&str], configurations: &[&str]) {
        let meshes = regenerate(sections, configurations);
        let path = root().join(GOLDEN);
        if std::env::var("OPENGRID_WRITE_GOLDEN").as_deref() == Ok("1") {
            let golden = serde_json::json!({
                "schema_version": 1,
                "note": "Mesh semantic hashes of the development set at factor 1 (cases/devset.toml); coordinates rounded to 1e-12 chord (AR-8). Re-sealed by order 068 (the M7 port of order 066, D72): corner grading at the hole corners (F4.1) changes s35s-mid S-foam; every other mesh is unchanged. Regenerate with OPENGRID_WRITE_GOLDEN=1 cargo test --release -p opengrid-cli golden_hashes_of_the_full_set -- --ignored (the fast subset alone would write only its meshes).",
                "meshes": meshes,
            });
            fs::write(&path, serde_json::to_string_pretty(&golden).unwrap() + "\n").unwrap();
        }
        let golden: serde_json::Value =
            serde_json::from_str(&fs::read_to_string(&path).unwrap()).unwrap();
        for (key, value) in &meshes {
            assert_eq!(&golden["meshes"][key], value, "{key}");
        }
    }

    #[test]
    fn golden_hashes_of_the_fast_subset() {
        check(&FAST, &["S-su2"]);
    }

    #[test]
    #[ignore = "the full development set (16 sections, both configurations); run with --ignored"]
    fn golden_hashes_of_the_full_set() {
        let devset = Devset::load(&root().join("cases/devset.toml")).unwrap();
        let sections = devset
            .section
            .iter()
            .map(|e| e.id.as_str())
            .collect::<Vec<_>>();
        let configurations = devset
            .configuration
            .iter()
            .map(|c| c.id.as_str())
            .collect::<Vec<_>>();
        check(&sections, &configurations);
    }

    #[test]
    fn stored_spans_answer_nominal_ones_and_name_end_substitutes() {
        let root = root();
        let rotor = SectionSource::from_json(
            &fs::read_to_string(root.join("cases/rotor-37/rotor.json")).unwrap(),
        )
        .unwrap();
        let (span, note) = stored_span(&rotor, Some(0.503)).unwrap();
        assert!((span.unwrap() - 0.503).abs() <= SPAN_TOLERANCE && note.is_none());
        assert!(stored_span(&rotor, Some(0.3)).is_err());
        let (tip, note) = stored_span(&rotor, Some(1.0)).unwrap();
        assert_eq!((tip, note), (Some(1.0), None));
        let synthetic = SectionSource::from_json(
            &fs::read_to_string(root.join("cases/synthetic-cascade/case.json")).unwrap(),
        )
        .unwrap();
        assert_eq!(stored_span(&synthetic, None).unwrap(), (None, None));
        assert!(stored_span(&synthetic, Some(0.5)).is_err());
    }

    /// The planar-loop edge rule (`planar-loop-edges/1`) finds both edges of every
    /// development-set section's canonical loop; the table compares them with the authority's own
    /// LE and TE anchors (distances in chords).
    #[test]
    #[ignore = "every development-set section; run with --ignored --nocapture for the table"]
    fn planar_loop_edges_on_the_development_set() {
        use opengrid_geom::{PlanarLoop, Point3, SectionPlane, SourceFile};
        let root = root();
        let devset = Devset::load(&root.join("cases/devset.toml")).unwrap();
        println!(
            "| section | loop points | LE, TE kind | LE rule − authority | TE rule − authority | TE flow extreme − authority | TE steps |"
        );
        println!("|---|---|---|---|---|---|---|");
        for entry in &devset.section {
            let loaded = load_entry(&root, entry).unwrap();
            let resolved = resolve(
                &loaded.source,
                &spec(&devset, &loaded, &devset.configuration[0], 1.0),
            )
            .unwrap();
            let section = &resolved.section;
            let n = section.loop_m.len();
            let chord = section.chord_m();
            let le = section.loop_m[section.leading_edge];
            let te = if section.closed_te {
                section.loop_m[0]
            } else {
                let (a, b) = (section.loop_m[0], section.loop_m[n - 1]);
                [0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])]
            };
            let case = PlanarLoop::from_cut(
                entry.id.clone(),
                &section.loop_m,
                "m",
                section.pitch_m,
                [1.0, 0.0],
                vec![SourceFile {
                    path: entry.case.display().to_string(),
                    sha256: "0".repeat(64),
                    role: "development-set authority".to_string(),
                }],
                SectionPlane {
                    origin_m: Point3::ZERO,
                    normal: Point3::new(0.0, 0.0, 1.0),
                    axial: Point3::new(1.0, 0.0, 0.0),
                    pitchwise: Point3::new(0.0, 1.0, 0.0),
                },
                "development set".to_string(),
                "canonical section".to_string(),
            );
            let rule = case
                .and_then(|case| case.landmarks())
                .unwrap_or_else(|error| panic!("{}: {error}", entry.id));
            let off = |a: [f64; 2], b: [f64; 2]| (a[0] - b[0]).hypot(a[1] - b[1]) / chord;
            let extreme = section.loop_m[rule.flow_extremes[1]];
            println!(
                "| {} | {n} | {:?}, {:?} | {:.2e} | {:.2e} | {:.2e} | {} |",
                entry.id,
                rule.leading_edge.kind,
                rule.trailing_edge.kind,
                off(rule.leading_edge.point_m, le),
                off(rule.trailing_edge.point_m, te),
                off(extreme, te),
                rule.trailing_edge.iterations,
            );
        }
    }
}
