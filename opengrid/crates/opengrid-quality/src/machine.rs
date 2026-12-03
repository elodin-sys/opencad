//! The machine pipeline (ARCHITECTURE.md §7.5: the construction, D69, and the station rule, D72).
//!
//! 1. **Datums** (stage `plan_machine`, sectors only): each row planned without station angles
//!    gives its own station angles at its probe spans; each interface's datum is given or the
//!    minimal-shift angle of both rows, each machine end's given or the midrange of its row.
//! 2. **Rows**: each row built and audited as a stacked row (with its clearance), between its stations with the
//!    representative of each datum nearest its own mid-span angle fixed there.
//! 3. **`replicate`**: the passage copied into its share, copies chained from the first datum; the
//!    station nodes snapped onto their planes.
//! 4. **`interface`**: every inner station's pair recorded (plane, radial extents, areas, and for
//!    a common sector the arcs and AMI weight sums).
//! 5. **Write and audit**: SU2 (one multizone file with the mixing-plane dry run, written zone by
//!    zone, each replicated zone audited as composed; a one-passage zone is its row), or OpenFOAM (one region, `cyclicAMI noOrdering`
//!    interface pairs, a cell zone per rotating row, audited whole: one region per row joined
//!    through the pairs, and AMI coverage gated).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::time::Instant;

use opengrid_geom::{BladeRowSpec, Clearance, Point3};
use opengrid_grid::machine::{
    ArcRecord, MachineKind, OwnStations, Replicated, SideMetrics, StationSide, WeightSummary,
    first_copy, midrange_datum, minimal_shift_datum, next_copy, overlap_area, replicate,
    representative, side_metrics, station_thetas, weight_sums,
};
use opengrid_grid::stack::mesh::pitch_angle;
use opengrid_grid::stack::{self, RowMesh, StackError, StackParams};
use opengrid_io::hex::{HexMesh, PatchKind as HexPatchKind};
use opengrid_io::machine::{
    Su2ZoneMarkers, assemble_region, region_patch_rank, retype_interfaces, su2_machine_configs,
    zone_hex,
};
use opengrid_io::{
    ExportUnit, OpenfoamRegionStream, PerfCollector, StageLog, StagePerf, Su2ZoneStream,
    WriteRecord, write_openfoam,
};
use opengrid_topo::{ClearanceTreatment, MachineSpec, QualityProfile};
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::{
    DEFAULT_TARGETS, GateResult, PolyMeshQualityReport, QualityError, QualityVerdict,
    RowQualityReport, audit_poly_mesh, audit_row_mesh, retry_parity_ends,
};

/// The schema version of [`MachineRecord`].
pub const MACHINE_RECORD_SCHEMA_VERSION: u32 = 1;

#[derive(Debug, thiserror::Error)]
pub enum MachineError {
    #[error("machine specification: {0}")]
    Spec(String),
    #[error("row {row} ({id}) refused: {source}")]
    Refused {
        row: usize,
        id: String,
        source: Box<StackError>,
    },
    #[error("row {row} ({id}): predicted {cells} cells exceed its budget of {budget}")]
    Budget {
        row: usize,
        id: String,
        cells: usize,
        budget: usize,
    },
    #[error(transparent)]
    Stack(#[from] StackError),
    #[error(transparent)]
    Quality(#[from] QualityError),
    #[error(transparent)]
    MeshIo(#[from] opengrid_io::MeshIoError),
}

/// A machine's inputs: its specification and every row's sealed case with its bytes.
#[derive(Debug, Clone)]
pub struct MachineInputs {
    pub spec: MachineSpec,
    pub cases: Vec<(BladeRowSpec, Vec<u8>)>,
}

impl MachineInputs {
    /// `spec` with its cases read from paths relative to `base`, each checked against its stated
    /// semantic hash; `factor` replaces every row's refinement factor.
    pub fn new(
        mut spec: MachineSpec,
        base: &Path,
        factor: Option<f64>,
    ) -> Result<Self, MachineError> {
        if let Some(factor) = factor {
            for row in &mut spec.rows {
                row.spec.refinement_factor = factor;
            }
        }
        spec.validate()
            .map_err(|error| MachineError::Spec(error.to_string()))?;
        let mut cases = Vec::with_capacity(spec.rows.len());
        for (k, row) in spec.rows.iter().enumerate() {
            let path = base.join(&row.case.path);
            let bytes = std::fs::read(&path).map_err(|error| {
                MachineError::Spec(format!("row {k}: {}: {error}", path.display()))
            })?;
            let text = std::str::from_utf8(&bytes)
                .map_err(|error| MachineError::Spec(format!("row {k}: {error}")))?;
            let case = BladeRowSpec::from_json(text)
                .map_err(|error| MachineError::Spec(format!("row {k}: {error}")))?;
            if case.semantic_sha256 != row.case.semantic_sha256 {
                return Err(MachineError::Spec(format!(
                    "row {k}: {} is sealed {}, the machine names {}",
                    path.display(),
                    case.semantic_sha256,
                    row.case.semantic_sha256
                )));
            }
            cases.push((case, bytes));
        }
        Ok(Self { spec, cases })
    }

    /// The specification at `path` (JSON), cases relative to its directory.
    pub fn load(path: &Path, factor: Option<f64>) -> Result<Self, MachineError> {
        let text = std::fs::read_to_string(path)
            .map_err(|error| MachineError::Spec(format!("{}: {error}", path.display())))?;
        let spec: MachineSpec = serde_json::from_str(&text)
            .map_err(|error| MachineError::Spec(format!("{}: {error}", path.display())))?;
        Self::new(
            spec,
            path.parent().unwrap_or_else(|| Path::new(".")),
            factor,
        )
    }

    /// Row `k`'s label: its `id`, else its case's cell-zone name.
    fn id(&self, k: usize) -> String {
        self.spec.rows[k].id.clone().unwrap_or_else(|| {
            let name = &self.cases[k].0.name;
            if opengrid_topo::valid_word(name) {
                name.clone()
            } else {
                format!("row{}", k + 1)
            }
        })
    }
}

/// How a station's datum was chosen.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum DatumSource {
    /// From the specification.
    Given,
    /// The interface angle that minimizes the largest shift of both rows' own station nodes.
    MinimalShift,
    /// The midrange of the end row's own angles at its probe spans.
    Midrange,
}

/// The angle at which every row's periodic line meets a sector's station (modulo its pitch).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct StationDatum {
    /// Index in `stations_m`.
    pub station: usize,
    pub z_m: f64,
    pub datum_theta_rad: f64,
    pub source: DatumSource,
}

/// One row's composition record.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ReplicateRecord {
    pub passages: usize,
    pub start_copy: i64,
    pub full_annulus: bool,
    pub points: usize,
    pub cells: usize,
    pub wall_s: f64,
    pub passages_per_s: f64,
    pub seam_mismatch_m: f64,
    pub sector_side_mismatch_m: f64,
    /// Largest `|z − z_s|` the station snap moved (inlet, outlet).
    pub snap_max_abs_dz_m: [f64; 2],
}

/// One row of a machine as built.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MachineRowRecord {
    pub id: String,
    pub row_name: String,
    pub blade_count: u32,
    pub rotating: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub omega_rad_s: Option<f64>,
    pub case_semantic_sha256: String,
    pub spec_semantic_sha256: String,
    pub mesh_semantic_sha256: String,
    pub points_raw_sha256: String,
    pub refinement_factor: f64,
    pub stations_m: [f64; 2],
    /// The periodic line's angle fixed at each station (a sector's).
    pub station_theta_rad: [Option<f64>; 2],
    /// Where the periodic line meets each station when nothing fixes it (sectors).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub own_stations: Option<OwnStations>,
    /// Passage cells, node levels and blade spans of the row.
    pub cells: usize,
    pub levels: usize,
    pub spans: usize,
    /// Spans whose 2-D solve ended unconverged (after the D72 re-solve).
    pub unconverged_spans: Vec<usize>,
    pub verdict: QualityVerdict,
    pub failed_gates: Vec<String>,
    pub notes: usize,
    pub replicate: ReplicateRecord,
}

/// One side of an interface pair.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct InterfaceSide {
    pub row: String,
    pub patch: String,
    pub side: SideMetrics,
    /// The side's angle of annulus (`passages × 2π/N`).
    pub angle_rad: f64,
}

/// AMI weight sums of an interface's two sides (a common sector or the full annulus).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct InterfaceWeights {
    pub upstream: WeightSummary,
    pub downstream: WeightSummary,
    /// The overlap area seen from either side, relative (the instrument conserves area).
    pub overlap_relative_difference: f64,
    pub area_relative_difference: f64,
    pub covered: bool,
}

/// One inner station's patch pair.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct InterfaceRecord {
    pub station: usize,
    pub z_m: f64,
    pub upstream: InterfaceSide,
    pub downstream: InterfaceSide,
    /// Largest difference of the two sides' hub radius and of their casing radius.
    pub radial_extent_difference_m: [f64; 2],
    /// Area per radian of annulus (the measure of a pitch-changing pair).
    pub area_per_radian_m2: [f64; 2],
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub arc: Option<ArcRecord>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub weights: Option<InterfaceWeights>,
}

/// One OpenFOAM interface pair (`cyclicAMI noOrdering`) as opencad's `openfoam_sliding` checks
/// read it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct AmiPair {
    pub station: usize,
    pub z_m: f64,
    /// The upstream side's patch, then the downstream side's; each is the other's
    /// `neighbourPatch`.
    pub patches: [String; 2],
    /// Largest `|z − z_m|` of either side's nodes.
    pub coplanarity_m: f64,
    /// Each side's `[r_min, r_max]` (upstream, downstream).
    pub radial_extents_m: [[f64; 2]; 2],
    /// Largest difference of the sides' hub radii and of their casing radii.
    pub radial_extent_difference_m: [f64; 2],
    /// Each side's AMI weight-sum `[min, max]` (upstream, downstream).
    pub weight_sum_range: [[f64; 2]; 2],
    pub area_relative_difference: f64,
    /// Every face of both sides inside the weight band.
    pub covered: bool,
}

impl AmiPair {
    fn of(interface: &InterfaceRecord) -> Option<Self> {
        let weights = interface.weights.as_ref()?;
        let (up, down) = (&interface.upstream.side, &interface.downstream.side);
        Some(Self {
            station: interface.station,
            z_m: interface.z_m,
            patches: [
                interface.upstream.patch.clone(),
                interface.downstream.patch.clone(),
            ],
            coplanarity_m: up.max_abs_dz_m.max(down.max_abs_dz_m),
            radial_extents_m: [[up.r_min_m, up.r_max_m], [down.r_min_m, down.r_max_m]],
            radial_extent_difference_m: interface.radial_extent_difference_m,
            weight_sum_range: [
                [weights.upstream.min, weights.upstream.max],
                [weights.downstream.min, weights.downstream.max],
            ],
            area_relative_difference: weights.area_relative_difference,
            covered: weights.covered,
        })
    }
}

/// Composed cells above which an OpenFOAM machine's region is streamed zone by zone (about
/// 0.55 GiB per million cells held whole).
pub const STREAM_ABOVE_CELLS: usize = 8_000_000;

/// The audit of a replicated zone (SU2), of the composed region (OpenFOAM), or of one zone of a
/// streamed OpenFOAM region with the region's summary (`zone: None`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ComposedAudit {
    /// The zone (1-based), or `None` for the OpenFOAM region.
    pub zone: Option<usize>,
    pub verdict: QualityVerdict,
    pub failed_gates: Vec<String>,
    pub cells: usize,
    pub faces: usize,
    pub regions: usize,
    pub interface_components: usize,
}

/// A machine as built: its datums, rows, interfaces, the composed audits, the files and the run's
/// telemetry.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MachineRecord {
    pub schema_version: u32,
    pub name: String,
    /// SHA-256 of the specification's canonical JSON (factor applied).
    pub spec_sha256: String,
    pub kind: MachineKind,
    pub profile: QualityProfile,
    /// `su2_multizone` (one zone per row; a single row writes OpenGrid's single-zone file) or
    /// `openfoam_region`.
    pub writer: String,
    pub stations_m: Vec<f64>,
    pub datums: Vec<StationDatum>,
    pub rows: Vec<MachineRowRecord>,
    pub interfaces: Vec<InterfaceRecord>,
    /// Every OpenFOAM interface pair.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub ami_pairs: Vec<AmiPair>,
    pub composed: Vec<ComposedAudit>,
    /// The OpenFOAM region was written zone by zone: `composed` holds each zone's audit and the
    /// region's summary (gates `ami_coverage` from the interface weights, `connected_regions` from
    /// the pairs).
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub streamed: bool,
    /// The worst of every row's verdict and every composed audit's.
    pub verdict: QualityVerdict,
    pub cells: usize,
    pub points: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub writes: Option<WriteRecord>,
    pub perf: opengrid_io::PerfRecord,
}

/// A finished machine: its record, and the composed OpenFOAM region's full audit.
pub struct MachineRun {
    pub record: MachineRecord,
    pub region_quality: Option<PolyMeshQualityReport>,
    pub row_quality: Vec<RowQualityReport>,
}

fn failed(gates: &[GateResult]) -> Vec<String> {
    gates
        .iter()
        .filter(|gate| !gate.passed)
        .map(|gate| crate::gate_name(gate.gate))
        .collect()
}

fn worst(verdicts: impl IntoIterator<Item = QualityVerdict>) -> QualityVerdict {
    verdicts
        .into_iter()
        .fold(QualityVerdict::Pass, |acc, verdict| match (acc, verdict) {
            (QualityVerdict::Fail, _) | (_, QualityVerdict::Fail) => QualityVerdict::Fail,
            (QualityVerdict::PassWithNotes, _) | (_, QualityVerdict::PassWithNotes) => {
                QualityVerdict::PassWithNotes
            }
            _ => QualityVerdict::Pass,
        })
}

/// A station patch's faces with their own points (an interface side, kept while the machine
/// streams its zones).
struct StationPatch {
    points: Vec<Point3>,
    faces: Vec<[usize; 4]>,
}

impl StationPatch {
    fn of(replicated: &Replicated, name: &str) -> Self {
        let mut local = BTreeMap::new();
        let mut points = Vec::new();
        let faces = replicated
            .faces(name)
            .iter()
            .map(|face| {
                face.map(|v| {
                    *local.entry(v).or_insert_with(|| {
                        points.push(replicated.points[v]);
                        points.len() - 1
                    })
                })
            })
            .collect();
        Self { points, faces }
    }
}
#[cfg(not(feature = "bench-heap"))]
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
                let peak = existing
                    .rates
                    .get(opengrid_io::STAGE_PEAK_RATE)
                    .copied()
                    .into_iter()
                    .chain(stage.rates.get(opengrid_io::STAGE_PEAK_RATE).copied())
                    .reduce(f64::max);
                existing.rates = opengrid_io::stage_rates(existing.wall_s, &existing.work);
                if let Some(peak) = peak {
                    existing
                        .rates
                        .insert(opengrid_io::STAGE_PEAK_RATE.to_string(), peak);
                }
            }
        }
    }
    out
}

/// Plan row `k` of `inputs` with the station angles `theta`.
fn plan_row(
    inputs: &MachineInputs,
    k: usize,
    id: &str,
    theta: [Option<f64>; 2],
) -> Result<(opengrid_topo::MeshSpec, stack::StackPlan), MachineError> {
    let spec = inputs.spec.row_spec(k, theta);
    let params = StackParams::from_spec(&spec)?;
    let plan =
        stack::plan(inputs.cases[k].0.clone(), &params).map_err(|error| MachineError::Refused {
            row: k,
            id: id.to_string(),
            source: Box::new(error),
        })?;
    if plan.counts.cells > spec.budget.max_cells {
        return Err(MachineError::Budget {
            row: k,
            id: id.to_string(),
            cells: plan.counts.cells,
            budget: spec.budget.max_cells,
        });
    }
    Ok((spec, plan))
}

/// A machine's datums, each row's station angles and each row's own station nodes (sectors;
/// `None` elsewhere).
struct Datums {
    stations: Vec<StationDatum>,
    angles: Vec<[Option<f64>; 2]>,
    own: Vec<Option<OwnStations>>,
}

/// The machine's datums and every row's station angles, from the rows' own station nodes.
fn resolve_datums(
    inputs: &MachineInputs,
    ids: &[String],
    kind: MachineKind,
) -> Result<Datums, MachineError> {
    let spec = &inputs.spec;
    let n = spec.rows.len();
    if !kind.is_sector() {
        return Ok(Datums {
            stations: Vec::new(),
            angles: vec![[None, None]; n],
            own: vec![None; n],
        });
    }
    let mut own = Vec::with_capacity(n);
    for (k, id) in ids.iter().enumerate() {
        let (_, plan) = plan_row(inputs, k, id, [None, None])?;
        own.push(OwnStations::of(&plan)?);
    }
    let alpha: Vec<f64> = inputs
        .cases
        .iter()
        .map(|(case, _)| pitch_angle(case.blade_count))
        .collect();
    let side = |k: usize, outlet: bool| {
        let (nodes, mid) = own[k].side(outlet);
        StationSide {
            alpha: alpha[k],
            nodes,
            mid,
        }
    };
    let mut datums = Vec::with_capacity(n + 1);
    let end = |station: usize, given: Option<f64>, k: usize, outlet: bool| {
        let (nodes, mid) = own[k].side(outlet);
        let (datum_theta_rad, source) = match given {
            Some(datum) => (datum, DatumSource::Given),
            None => (midrange_datum(nodes, mid), DatumSource::Midrange),
        };
        StationDatum {
            station,
            z_m: spec.stations_m[station],
            datum_theta_rad,
            source,
        }
    };
    datums.push(end(0, spec.inlet_datum_theta_rad, 0, false));
    for i in 1..n {
        let (datum_theta_rad, source) = match spec.interfaces[i - 1].datum_theta_rad {
            Some(datum) => (datum, DatumSource::Given),
            None => (
                minimal_shift_datum(&[side(i - 1, true), side(i, false)]),
                DatumSource::MinimalShift,
            ),
        };
        datums.push(StationDatum {
            station: i,
            z_m: spec.stations_m[i],
            datum_theta_rad,
            source,
        });
    }
    datums.push(end(n, spec.outlet_datum_theta_rad, n - 1, true));
    let angles = (0..n)
        .map(|k| {
            [false, true].map(|outlet| {
                let datum = datums[k + usize::from(outlet)].datum_theta_rad;
                let (_, mid) = own[k].side(outlet);
                Some(representative(datum, mid, alpha[k]))
            })
        })
        .collect();
    Ok(Datums {
        stations: datums,
        angles,
        own: own.into_iter().map(Some).collect(),
    })
}

fn time<T>(log: &mut StageLog, name: &str, work: &[(&str, usize)], body: impl FnOnce() -> T) -> T {
    let start = Instant::now();
    let value = body();
    log.record_work(name, start.elapsed().as_secs_f64(), work, None);
    value
}

/// Build row `k` and audit it (its own stages into `log`).
fn build_row(
    inputs: &MachineInputs,
    k: usize,
    id: &str,
    theta: [Option<f64>; 2],
    log: &mut StageLog,
) -> Result<(RowMesh, RowQualityReport), MachineError> {
    let start = Instant::now();
    let planned = plan_row(inputs, k, id, theta);
    let (spec, plan) = match planned {
        Ok(planned) => planned,
        Err(error) => {
            log.record(
                "plan_3d",
                start.elapsed().as_secs_f64(),
                BTreeMap::new(),
                None,
            );
            return Err(error);
        }
    };
    log.stack_plan(&plan.timings, plan.params.control_spans + 1);
    let cap = spec.row.as_ref().is_some_and(|row| row.confirm_refusal);
    let params = plan.params.clone();
    let (plan, mesh) = stack::build_capped(plan, cap).map_err(|error| MachineError::Refused {
        row: k,
        id: id.to_string(),
        source: Box::new(error),
    })?;
    if let Some(cap) = &plan.span_cap {
        log.record_work(
            "span_cap",
            cap.cap_s,
            &[("rebuilds", cap.rebuilds), ("spans", cap.spans)],
            Some(cap.rebuilds as u64),
        );
    }
    let cells = mesh.cells.len();
    log.stack_build(
        &mesh.timings,
        cells,
        spec.profile == QualityProfile::Openfoam,
    );
    let row = log.time(
        "record",
        || Ok::<_, MachineError>(RowMesh::new(&plan, mesh, &spec)),
        |_| vec![("cells", cells)],
    )?;
    drop(plan);
    let audited = audit_row_mesh(row, &inputs.cases[k].0, spec.profile, log)?;
    let audited = retry_parity_ends(audited, &inputs.cases[k].0, &spec, &params, cap, log);
    Ok(audited.into_row())
}

/// What a machine run writes.
#[derive(Debug, Clone, Default)]
pub struct MachineOptions {
    /// The directory of the mesh files (`mesh.su2` with its configurations, or
    /// `constant/polyMesh`); none, nothing is written.
    pub output: Option<PathBuf>,
    /// Also write every zone's composed points, cells and station faces there as `.npy`
    /// (`arrays/zone{k}-points.npy`, `zone{k}-cells.npy`, `zone{k}-{patch}.npy`; bulk evidence).
    pub arrays: bool,
    /// Stream a written OpenFOAM region zone by zone: `None` once the composed cells pass
    /// [`STREAM_ABOVE_CELLS`], `Some(true)` always, `Some(false)` never. The files are the same
    /// bytes either way.
    pub stream: Option<bool>,
}

/// Audit zone `zone` (1-based) of `n` alone and append it to the region `stream`: its interface
/// sides are plain patches for its own view and `cyclicAMI` pairs in the written entries.
#[allow(clippy::too_many_arguments)]
fn stream_zone(
    stream: &mut OpenfoamRegionStream,
    mut hex: HexMesh,
    zone: usize,
    n: usize,
    cell_zone: Option<&str>,
    profile: QualityProfile,
    log: &mut StageLog,
    composed: &mut Vec<ComposedAudit>,
) -> Result<(), MachineError> {
    for patch in &mut hex.patches {
        if matches!(patch.kind, HexPatchKind::CyclicAmi { .. }) {
            patch.kind = HexPatchKind::Patch;
        }
    }
    let started = Instant::now();
    let (mut poly, _) = hex.poly_mesh()?;
    drop(hex);
    log.record_work(
        "assemble",
        started.elapsed().as_secs_f64(),
        &[("cells", poly.cell_count())],
        None,
    );
    let started = Instant::now();
    let report = audit_poly_mesh(&poly, profile, &DEFAULT_TARGETS)?;
    log.record_work(
        "audit_machine",
        started.elapsed().as_secs_f64(),
        &[("faces", poly.face_count()), ("cells", poly.cell_count())],
        None,
    );
    composed.push(ComposedAudit {
        zone: Some(zone),
        verdict: report.verdict,
        failed_gates: failed(&report.hard_gates),
        cells: poly.cell_count(),
        faces: poly.face_count(),
        regions: report.topology.regions,
        interface_components: report.topology.interface_components,
    });
    drop(report);
    retype_interfaces(&mut poly.patches, zone, n);
    let started = Instant::now();
    stream.push_zone(&poly, region_patch_rank, cell_zone)?;
    log.record_work(
        "write_openfoam",
        started.elapsed().as_secs_f64(),
        &[("cells", poly.cell_count())],
        None,
    );
    Ok(())
}

/// A streamed region's summary from its zones' audits and its interfaces: the zones' failed
/// gates, `ami_coverage` when a pair leaves the weight band, `connected_regions` unless the pairs
/// join every zone into one group.
fn region_summary(zones: &[ComposedAudit], interfaces: &[InterfaceRecord]) -> ComposedAudit {
    let mut failed_gates: Vec<String> = Vec::new();
    for gate in zones.iter().flat_map(|audit| &audit.failed_gates) {
        if !failed_gates.contains(gate) {
            failed_gates.push(gate.clone());
        }
    }
    let joined = interfaces
        .iter()
        .filter(|pair| pair.upstream.side.faces > 0 && pair.downstream.side.faces > 0)
        .count();
    let components = zones
        .iter()
        .map(|audit| audit.interface_components)
        .sum::<usize>()
        .saturating_sub(joined)
        .max(1);
    let mut add = |gate: crate::Gate| {
        let name = crate::gate_name(gate);
        if !failed_gates.contains(&name) {
            failed_gates.push(name);
        }
    };
    if interfaces
        .iter()
        .any(|pair| !pair.weights.as_ref().is_some_and(|weights| weights.covered))
    {
        add(crate::Gate::AmiCoverage);
    }
    if components != 1 {
        add(crate::Gate::ConnectedRegions);
    }
    ComposedAudit {
        zone: None,
        verdict: if failed_gates.is_empty() {
            worst(zones.iter().map(|audit| audit.verdict))
        } else {
            QualityVerdict::Fail
        },
        failed_gates,
        cells: zones.iter().map(|audit| audit.cells).sum(),
        faces: zones.iter().map(|audit| audit.faces).sum(),
        regions: zones.iter().map(|audit| audit.regions).sum(),
        interface_components: components,
    }
}

/// Every zone's composed arrays as bulk evidence (`arrays/zone{k}-*.npy`).
fn write_arrays(
    directory: &Path,
    replicated: &Replicated,
    k: usize,
    n: usize,
) -> Result<(), MachineError> {
    use opengrid_io::npy::{write_npy_f64, write_npy_i64};
    let directory = directory.join("arrays");
    std::fs::create_dir_all(&directory)
        .map_err(|error| MachineError::Spec(format!("{}: {error}", directory.display())))?;
    let tag = format!("zone{}", k + 1);
    write_npy_f64(
        &directory.join(format!("{tag}-points.npy")),
        &[replicated.points.len(), 3],
        replicated.points.iter().flat_map(|p| [p.x, p.y, p.z]),
    )?;
    write_npy_i64(
        &directory.join(format!("{tag}-cells.npy")),
        &[replicated.cells.len(), 8],
        replicated.cells.iter().flatten().map(|v| *v as i64),
    )?;
    for name in ["inlet", "outlet"] {
        let faces = replicated.faces(name);
        write_npy_i64(
            &directory.join(format!(
                "{tag}-{}.npy",
                opengrid_io::machine::zone_name(name, k + 1, n)
            )),
            &[faces.len(), 4],
            faces.iter().flatten().map(|v| *v as i64),
        )?;
    }
    Ok(())
}

/// Row `k` of the machine of `inputs` as [`mesh_machine`] builds it (its station angles from the
/// machine's datums), before replication; its stages go into `log`.
pub fn machine_row(
    inputs: &MachineInputs,
    k: usize,
    log: &mut StageLog,
) -> Result<RowMesh, MachineError> {
    let counts: Vec<(u32, u32)> = inputs
        .cases
        .iter()
        .zip(&inputs.spec.rows)
        .map(|((case, _), row)| (case.blade_count, row.passages))
        .collect();
    let kind = MachineKind::of(&counts).map_err(MachineError::Spec)?;
    let ids: Vec<String> = (0..inputs.spec.rows.len()).map(|k| inputs.id(k)).collect();
    let Datums { angles, .. } = resolve_datums(inputs, &ids, kind)?;
    Ok(build_row(inputs, k, &ids[k], angles[k], log)?.0)
}

/// Mesh the machine of `inputs`, writing what `options` asks for. Every stage goes into
/// `collector`.
pub fn mesh_machine(
    inputs: &MachineInputs,
    options: &MachineOptions,
    collector: &PerfCollector,
) -> Result<MachineRun, MachineError> {
    let output = options.output.as_deref();
    let spec = &inputs.spec;
    let n = spec.rows.len();
    let profile = spec.rows[0].spec.profile;
    let counts: Vec<(u32, u32)> = inputs
        .cases
        .iter()
        .zip(&spec.rows)
        .map(|((case, _), row)| (case.blade_count, row.passages))
        .collect();
    let kind = MachineKind::of(&counts).map_err(MachineError::Spec)?;
    let openfoam = profile == QualityProfile::Openfoam;
    if openfoam && kind == MachineKind::PitchChanging {
        return Err(MachineError::Spec(
            "a pitch-changing machine needs SU2's mixing plane (profile su2); OpenFOAM's \
             interfaces need a common sector or the full annulus"
                .to_string(),
        ));
    }
    for (k, (case, _)) in inputs.cases.iter().enumerate() {
        let excluded = spec.rows[k]
            .spec
            .row
            .as_ref()
            .is_some_and(|row| row.clearance == ClearanceTreatment::Excluded);
        if excluded && case.clearance != Clearance::None {
            return Err(MachineError::Spec(format!(
                "row {k}: its case declares a clearance gap, which a machine row must mesh \
                 (`clearance: gap`) so the station patches span hub to casing"
            )));
        }
    }
    let ids: Vec<String> = (0..n).map(|k| inputs.id(k)).collect();
    let mut log = StageLog::default();
    let start = Instant::now();
    let Datums {
        stations: datums,
        angles,
        own,
    } = resolve_datums(inputs, &ids, kind)?;
    log.record_work(
        "plan_machine",
        start.elapsed().as_secs_f64(),
        &[("rows", n)],
        None,
    );
    let mut machine_log = StageLog::default();
    let mut row_logs: Vec<StagePerf> = Vec::new();
    let mut su2 = match (output, openfoam) {
        (Some(directory), false) => Some(Su2ZoneStream::create(
            directory.join("mesh.su2"),
            n,
            ExportUnit::Metre,
        )?),
        _ => None,
    };
    let mut su2_markers = Vec::new();
    let mut region_zones: Vec<(HexMesh, Option<String>)> = Vec::new();
    let mut region: Option<OpenfoamRegionStream> = None;
    let mut stations: Vec<[StationPatch; 2]> = Vec::with_capacity(n);
    let mut rows = Vec::with_capacity(n);
    let mut row_quality = Vec::with_capacity(n);
    let mut composed = Vec::new();
    let mut arcs = Vec::new();
    let mut arc_start: Option<Vec<f64>> = None;
    let (mut total_cells, mut total_points) = (0, 0);
    let datum_first = datums.get(1).map(|d| d.datum_theta_rad);
    for k in 0..n {
        let mut row_log = StageLog::default();
        let (row, quality) = build_row(inputs, k, &ids[k], angles[k], &mut row_log)?;
        row_logs.extend(row_log.stages);
        let alpha = pitch_angle(row.blade_count);
        // The copy chain: row 0 from the first interface's datum, each next row from the upstream
        // outlet arc.
        let mut start_copy = 0;
        if kind.is_sector() {
            let inlet = station_thetas(&row, false);
            start_copy = match &arc_start {
                None => datum_first.map_or(0, |datum| {
                    first_copy(datum, station_thetas(&row, true)[0], alpha)
                }),
                Some(arc) => next_copy(arc[0], inlet[0], alpha),
            };
            let turn = |thetas: Vec<f64>| -> Vec<f64> {
                thetas
                    .iter()
                    .map(|t| t + start_copy as f64 * alpha)
                    .collect()
            };
            if let Some(arc) = &arc_start {
                arcs.push(ArcRecord::of(k, arc, &turn(inlet)));
            }
            arc_start = Some(turn(station_thetas(&row, true)));
        }
        let passages = spec.rows[k].passages as usize;
        let started = Instant::now();
        let mut replicated = replicate(&row, passages, start_copy);
        let wall_s = started.elapsed().as_secs_f64();
        machine_log.record_work(
            "replicate",
            wall_s,
            &[("passages", passages), ("cells", replicated.cells.len())],
            None,
        );
        let snap = replicated.snap_stations([spec.stations_m[k], spec.stations_m[k + 1]]);
        if let (Some(directory), true) = (output, options.arrays) {
            write_arrays(directory, &replicated, k, n)?;
        }
        stations.push([
            StationPatch::of(&replicated, "inlet"),
            StationPatch::of(&replicated, "outlet"),
        ]);
        total_cells += replicated.cells.len();
        total_points += replicated.points.len();
        let unconverged_spans: Vec<usize> = row
            .spans
            .iter()
            .enumerate()
            .filter_map(|(i, span)| (!span.converged).then_some(i))
            .collect();
        let case = &inputs.cases[k].0;
        rows.push(MachineRowRecord {
            id: ids[k].clone(),
            row_name: row.row_name.clone(),
            blade_count: row.blade_count,
            rotating: row.rotating,
            omega_rad_s: case.omega_rad_s,
            case_semantic_sha256: row.case_semantic_sha256.clone(),
            spec_semantic_sha256: row.spec_semantic_sha256.clone(),
            mesh_semantic_sha256: row.semantic_sha256.clone(),
            points_raw_sha256: row.points_raw_sha256(),
            refinement_factor: row.spec.refinement_factor,
            stations_m: row.stations_m,
            station_theta_rad: angles[k],
            own_stations: own[k].clone(),
            cells: row.cells.len(),
            levels: row.levels(),
            spans: row.counts.spans,
            unconverged_spans,
            verdict: quality.verdict,
            failed_gates: failed(&quality.hard_gates),
            notes: quality.notes.len(),
            replicate: ReplicateRecord {
                passages,
                start_copy,
                full_annulus: replicated.full_annulus,
                points: replicated.points.len(),
                cells: replicated.cells.len(),
                wall_s,
                passages_per_s: passages as f64 / wall_s.max(f64::MIN_POSITIVE),
                seam_mismatch_m: replicated.seam_mismatch_m,
                sector_side_mismatch_m: replicated.sector_side_mismatch_m,
                snap_max_abs_dz_m: snap,
            },
        });
        row_quality.push(quality);
        drop(row);
        let zone_cells = replicated.cells.len();
        let zone = time(
            &mut machine_log,
            "assemble",
            &[("cells", zone_cells)],
            || zone_hex(replicated, k + 1, n, openfoam),
        );
        if openfoam {
            region_zones.push((zone, rows[k].rotating.then(|| rows[k].id.clone())));
            let streaming = options.stream.unwrap_or(total_cells > STREAM_ABOVE_CELLS);
            if let (Some(directory), true) = (output, streaming) {
                let stream = match region.as_mut() {
                    Some(stream) => stream,
                    None => region.insert(OpenfoamRegionStream::create(
                        directory.join("constant/polyMesh"),
                    )?),
                };
                let first = k + 1 - region_zones.len();
                for (offset, (hex, name)) in region_zones.drain(..).enumerate() {
                    stream_zone(
                        stream,
                        hex,
                        first + offset + 1,
                        n,
                        name.as_deref(),
                        profile,
                        &mut machine_log,
                        &mut composed,
                    )?;
                }
            }
            continue;
        }
        // A one-passage zone is its row, renumbered and snapped onto its stations: the row's own
        // audit stands for it. A replicated zone is audited as composed (its merged seams).
        if passages > 1 {
            let started = Instant::now();
            let (poly, _) = zone.poly_mesh()?;
            let report = audit_poly_mesh(&poly, profile, &DEFAULT_TARGETS)?;
            machine_log.record_work(
                "audit_machine",
                started.elapsed().as_secs_f64(),
                &[("faces", poly.face_count()), ("cells", poly.cell_count())],
                None,
            );
            composed.push(ComposedAudit {
                zone: Some(k + 1),
                verdict: report.verdict,
                failed_gates: failed(&report.hard_gates),
                cells: poly.cell_count(),
                faces: poly.face_count(),
                regions: report.topology.regions,
                interface_components: report.topology.interface_components,
            });
        }
        su2_markers.push(Su2ZoneMarkers::of(&zone, k + 1, n, row_rotation(&rows[k]))?);
        if let Some(stream) = su2.as_mut() {
            let started = Instant::now();
            let patches = zone.faces()?;
            stream.push_hex(&zone, &patches)?;
            machine_log.record_work(
                "write_su2",
                started.elapsed().as_secs_f64(),
                &[("cells", zone.cells.len())],
                None,
            );
        }
    }
    // Interfaces.
    let started = Instant::now();
    let mut interfaces = Vec::with_capacity(n.saturating_sub(1));
    let mut interface_faces = 0;
    for i in 1..n {
        let (up, down) = (&stations[i - 1][1], &stations[i][0]);
        let z = spec.stations_m[i];
        let angle = |k: usize| rows[k].replicate.passages as f64 * pitch_angle(rows[k].blade_count);
        let (a, b) = (
            side_metrics(&up.points, &up.faces, z),
            side_metrics(&down.points, &down.faces, z),
        );
        interface_faces += a.faces + b.faces;
        let weights = (kind != MachineKind::PitchChanging).then(|| {
            let wa = weight_sums(&up.points, &up.faces, &down.points, &down.faces);
            let wb = weight_sums(&down.points, &down.faces, &up.points, &up.faces);
            let (oa, ob) = (
                overlap_area(&up.points, &up.faces, &wa),
                overlap_area(&down.points, &down.faces, &wb),
            );
            let (upstream, downstream) = (WeightSummary::of(&wa), WeightSummary::of(&wb));
            InterfaceWeights {
                covered: upstream.covered() && downstream.covered(),
                upstream,
                downstream,
                overlap_relative_difference: (oa - ob) / ob,
                area_relative_difference: (a.area_m2 - b.area_m2) / b.area_m2,
            }
        });
        interfaces.push(InterfaceRecord {
            station: i,
            z_m: z,
            radial_extent_difference_m: [
                (a.r_min_m - b.r_min_m).abs(),
                (a.r_max_m - b.r_max_m).abs(),
            ],
            area_per_radian_m2: [a.area_m2 / angle(i - 1), b.area_m2 / angle(i)],
            upstream: InterfaceSide {
                row: ids[i - 1].clone(),
                patch: opengrid_io::machine::zone_name("outlet", i, n),
                side: a,
                angle_rad: angle(i - 1),
            },
            downstream: InterfaceSide {
                row: ids[i].clone(),
                patch: opengrid_io::machine::zone_name("inlet", i + 1, n),
                side: b,
                angle_rad: angle(i),
            },
            arc: arcs
                .iter()
                .find(|arc: &&ArcRecord| arc.station == i)
                .cloned(),
            weights,
        });
    }
    drop(stations);
    log.record_work(
        "interface",
        started.elapsed().as_secs_f64(),
        &[("faces", interface_faces)],
        None,
    );
    let mut writes = None;
    let mut region_quality = None;
    let streamed = region.is_some();
    if let Some(stream) = region {
        let started = Instant::now();
        let record = stream.finish()?;
        machine_log.record_work(
            "write_openfoam",
            started.elapsed().as_secs_f64(),
            &[("bytes", record.bytes as usize)],
            None,
        );
        writes = Some(record);
        let summary = region_summary(&composed, &interfaces);
        composed.push(summary);
    } else if openfoam {
        let started = Instant::now();
        let (zones, rotating): (Vec<HexMesh>, Vec<Option<String>>) =
            std::mem::take(&mut region_zones).into_iter().unzip();
        let hex = assemble_region(zones, &rotating)?;
        let (poly, face_zones) = hex.poly_mesh()?;
        drop(hex);
        machine_log.record_work(
            "assemble",
            started.elapsed().as_secs_f64(),
            &[("cells", poly.cell_count())],
            None,
        );
        if let Some(directory) = output {
            let started = Instant::now();
            let record = write_openfoam(&poly, &face_zones, directory.join("constant/polyMesh"))?;
            machine_log.record_work(
                "write_openfoam",
                started.elapsed().as_secs_f64(),
                &[("bytes", record.bytes as usize)],
                None,
            );
            writes = Some(record);
        }
        let started = Instant::now();
        let report = audit_poly_mesh(&poly, profile, &DEFAULT_TARGETS)?;
        machine_log.record_work(
            "audit_machine",
            started.elapsed().as_secs_f64(),
            &[("faces", poly.face_count()), ("cells", poly.cell_count())],
            None,
        );
        composed.push(ComposedAudit {
            zone: None,
            verdict: report.verdict,
            failed_gates: failed(&report.hard_gates),
            cells: poly.cell_count(),
            faces: poly.face_count(),
            regions: report.topology.regions,
            interface_components: report.topology.interface_components,
        });
        region_quality = Some(report);
    } else if let Some(stream) = su2 {
        let started = Instant::now();
        let configs = su2_machine_configs("mesh.su2", &su2_markers);
        let record = stream.finish(&configs)?;
        machine_log.record_work(
            "write_su2",
            started.elapsed().as_secs_f64(),
            &[("bytes", record.bytes as usize)],
            None,
        );
        writes = Some(record);
    }
    let mut stages = merged(row_logs);
    stages.extend(log.stages);
    stages.extend(merged(machine_log.stages));
    for stage in stages {
        collector.record_external_stage(stage);
    }
    let verdict = worst(
        rows.iter()
            .map(|row| row.verdict)
            .chain(composed.iter().map(|audit| audit.verdict)),
    );
    let spec_sha256 = {
        use sha2::{Digest, Sha256};
        hex::encode(Sha256::digest(
            serde_json::to_vec(spec).expect("a machine specification serializes"),
        ))
    };
    let record = MachineRecord {
        schema_version: MACHINE_RECORD_SCHEMA_VERSION,
        name: spec.name.clone(),
        spec_sha256,
        kind,
        profile,
        writer: if openfoam {
            "openfoam_region".to_string()
        } else {
            "su2_multizone".to_string()
        },
        stations_m: spec.stations_m.clone(),
        datums,
        rows,
        ami_pairs: if openfoam {
            interfaces.iter().filter_map(AmiPair::of).collect()
        } else {
            Vec::new()
        },
        interfaces,
        composed,
        streamed,
        verdict,
        cells: total_cells,
        points: total_points,
        writes,
        perf: collector.clone().finish(None),
    };
    Ok(MachineRun {
        record,
        region_quality,
        row_quality,
    })
}

fn row_rotation(row: &MachineRowRecord) -> Option<f64> {
    row.rotating.then(|| row.omega_rad_s.unwrap_or(0.0))
}

#[cfg(feature = "bench-heap")]
include!("machine_heap.rs");
