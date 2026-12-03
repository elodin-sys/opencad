mod bench;
mod devset;
mod devset3d;
mod devset_gap;
mod ledger;
mod machine;
mod native;
mod repeat_output;
mod row;
mod section;
mod view;

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use clap::{Parser, Subcommand, ValueEnum};
use opengrid_geom::{
    BladeRowSpec, PlanarLoop, SyntheticCascade, blade_row_spec_schema, planar_loop_schema,
    synthetic_cascade_schema,
};
use opengrid_grid::SectionMesh;
use opengrid_io::{
    BudgetUse, BuildInfo, FaceZones, InputCounts, InputHash, MANIFEST_SCHEMA_VERSION, Manifest,
    ManifestSubject, PerfCollector, PolyMesh, StagePerf, Versions, cell_zone_counts,
    diff_poly_meshes, manifest_schema, mesh_counts, not_evaluated, patch_counts, peak_rss_mib,
    poly_mesh_semantic_sha256, read_face_zones, read_poly_mesh, write_bulk_sets,
};
use opengrid_quality::{
    DEFAULT_TARGETS, QualityError, QualityProfile, QualityVerdict, SectionQualityReport,
    audit_poly_mesh, quality_summary,
};
use opengrid_topo::{HubLeak, MeshSpec};
use schemars::schema_for;
#[cfg(feature = "bench")]
use std::alloc::{GlobalAlloc, Layout, System};
#[cfg(feature = "bench")]
use std::sync::atomic::{AtomicU64, Ordering};
use tracing_subscriber::EnvFilter;

#[cfg(feature = "bench")]
struct CountingAllocator;

#[cfg(feature = "bench")]
static ALLOCATIONS: AtomicU64 = AtomicU64::new(0);

/// The live heap in bytes and its high-water since the last restart: the stages' `peak_mib`
/// in bench builds (`opengrid_io::HeapProbe`).
#[cfg(feature = "bench")]
static HEAP_LIVE: AtomicU64 = AtomicU64::new(0);
#[cfg(feature = "bench")]
static HEAP_HIGH: AtomicU64 = AtomicU64::new(0);

#[cfg(feature = "bench")]
fn heap_grew(bytes: usize) {
    let live = HEAP_LIVE.fetch_add(bytes as u64, Ordering::Relaxed) + bytes as u64;
    HEAP_HIGH.fetch_max(live, Ordering::Relaxed);
}

#[cfg(feature = "bench")]
fn heap_shrank(bytes: usize) {
    HEAP_LIVE.fetch_sub(bytes as u64, Ordering::Relaxed);
}

#[cfg(feature = "bench")]
unsafe impl GlobalAlloc for CountingAllocator {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        ALLOCATIONS.fetch_add(1, Ordering::Relaxed);
        // SAFETY: forwarding the allocator contract unchanged to System.
        let pointer = unsafe { System.alloc(layout) };
        if !pointer.is_null() {
            heap_grew(layout.size());
        }
        pointer
    }

    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        ALLOCATIONS.fetch_add(1, Ordering::Relaxed);
        // SAFETY: forwarding the allocator contract unchanged to System.
        let pointer = unsafe { System.alloc_zeroed(layout) };
        if !pointer.is_null() {
            heap_grew(layout.size());
        }
        pointer
    }

    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        heap_shrank(layout.size());
        // SAFETY: pointer/layout came from System through alloc/realloc.
        unsafe { System.dealloc(pointer, layout) }
    }

    unsafe fn realloc(&self, pointer: *mut u8, layout: Layout, size: usize) -> *mut u8 {
        ALLOCATIONS.fetch_add(1, Ordering::Relaxed);
        // SAFETY: forwarding the allocator contract unchanged to System.
        let moved = unsafe { System.realloc(pointer, layout, size) };
        if !moved.is_null() {
            if size >= layout.size() {
                heap_grew(size - layout.size());
            } else {
                heap_shrank(layout.size() - size);
            }
        }
        moved
    }
}

#[cfg(feature = "bench")]
fn heap_sample() -> (u64, u64) {
    (
        HEAP_LIVE.load(Ordering::Relaxed),
        HEAP_HIGH.load(Ordering::Relaxed),
    )
}

#[cfg(feature = "bench")]
fn heap_restart() {
    HEAP_HIGH.store(HEAP_LIVE.load(Ordering::Relaxed), Ordering::Relaxed);
}

#[cfg(feature = "bench")]
#[global_allocator]
static GLOBAL_ALLOCATOR: CountingAllocator = CountingAllocator;

pub(crate) fn allocation_count() -> Option<u64> {
    #[cfg(feature = "bench")]
    {
        Some(ALLOCATIONS.load(Ordering::Relaxed))
    }
    #[cfg(not(feature = "bench"))]
    {
        None
    }
}

#[derive(Debug, Parser)]
#[command(
    name = "opengrid",
    version,
    about = "Structured turbomachinery meshing"
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Predict deterministic block and cell counts and check the planned wall
    /// spacing against the profile before generation.
    Predict {
        #[arg(long)]
        case: PathBuf,
        #[arg(long)]
        spec: PathBuf,
        #[arg(long)]
        factor: Option<f64>,
        /// Quality profile (openfoam|su2); defaults to the spec's.
        #[arg(long)]
        profile: Option<QualityProfile>,
        #[command(flatten)]
        endwalls: EndwallArgs,
        #[arg(long)]
        output: Option<PathBuf>,
    },
    /// Generate, smooth and audit a 2-D section mesh, or a stacked blade row (a spec with the 3-D
    /// form, `row`).
    Mesh {
        #[arg(long)]
        case: PathBuf,
        #[arg(long)]
        spec: PathBuf,
        #[arg(long)]
        factor: Option<f64>,
        /// Quality profile (openfoam|su2); defaults to the spec's.
        #[arg(long)]
        profile: Option<QualityProfile>,
        #[command(flatten)]
        endwalls: EndwallArgs,
        #[arg(long)]
        output: PathBuf,
        /// Also write the native formats (OpenFOAM, SU2, CGNS) in the same run.
        #[arg(long)]
        write_formats: bool,
        /// Write every failed or noted set beside the manifest (`set-<name>.npy`), indexed in
        /// its `bulk_evidence` (NFR-5).
        #[arg(long)]
        bulk_evidence: bool,
    },
    /// Audit an OpenFOAM polyMesh with OpenGrid and optionally stock checkMesh;
    /// with `--native`, an SU2 configuration (`*.cfg`) gets the SU2 dry run.
    Check {
        path: PathBuf,
        #[arg(long)]
        native: bool,
        #[arg(long, default_value_t = 120)]
        timeout_s: u64,
        /// Quality profile (openfoam|su2); defaults to the mesh spec's, or
        /// openfoam for a polyMesh.
        #[arg(long)]
        profile: Option<QualityProfile>,
        #[arg(long)]
        output: Option<PathBuf>,
        /// Keep the native run's raw stdout/stderr here.
        #[arg(long)]
        transcript: Option<PathBuf>,
        /// Write every failed or noted set beside a polyMesh manifest (`--output`) as
        /// `set-<name>.npy`, indexed in its `bulk_evidence` (NFR-5).
        #[arg(long)]
        bulk_evidence: bool,
    },
    /// Write a section mesh as OpenFOAM, SU2 and CGNS.
    Write {
        path: PathBuf,
        #[arg(long)]
        output: PathBuf,
    },
    /// Compare two meshes semantically under one numbering (exit 0 when
    /// identical, 1 when different).
    Diff {
        a: PathBuf,
        b: PathBuf,
        /// Largest point distance (m) still counted as the same point.
        #[arg(long, default_value_t = 1e-12)]
        tolerance_m: f64,
        #[arg(long)]
        output: Option<PathBuf>,
    },
    /// Run two clean full pipelines and require identical substantive output.
    Repeat {
        #[arg(long)]
        case: PathBuf,
        #[arg(long)]
        spec: PathBuf,
        #[arg(long)]
        factor: Option<f64>,
        /// Quality profile (openfoam|su2); defaults to the spec's.
        #[arg(long)]
        profile: Option<QualityProfile>,
        #[command(flatten)]
        endwalls: EndwallArgs,
        /// A new or empty directory for both runs and their comparison.
        #[arg(long)]
        output: PathBuf,
    },
    /// Mesh the development set (`cases/devset.toml`) in both configurations and on its
    /// ladders, write every native format, run the profile gates and print one table.
    Devset {
        #[arg(long, default_value = "cases/devset.toml")]
        manifest: PathBuf,
        /// Evidence directory: `devset.json`, `devset.md`, per-mesh manifests and transcripts.
        #[arg(long)]
        output: Option<PathBuf>,
        /// Skip the stock checkMesh and SU2 dry runs (OpenGrid's own verdicts only).
        #[arg(long)]
        no_native: bool,
        /// Keep the written meshes under `<output>/meshes`.
        #[arg(long)]
        keep_meshes: bool,
        /// Skip the in-process bitwise repeat of every mesh.
        #[arg(long)]
        no_repeat: bool,
        /// Factor 1 only (no ladders).
        #[arg(long)]
        factor_one: bool,
        /// Restrict to these section ids (repeatable).
        #[arg(long = "section")]
        sections: Vec<String>,
        #[arg(long, default_value_t = 180)]
        timeout_s: u64,
        /// Measurement switch for the wall-node corner grading (order 030 decision).
        #[arg(long, hide = true)]
        corner_grading: Option<bool>,
        /// Write every mesh's failed and noted sets beside its manifest (NFR-5 bulk evidence).
        #[arg(long)]
        bulk_evidence: bool,
    },
    /// Mesh the 3-D development set (`cases/devset-3d.toml`) in both configurations at factor 1
    /// and on its ladders, write every native format, run each profile's native oracle and print
    /// one table.
    #[command(name = "devset-3d")]
    Devset3d {
        #[arg(long, default_value = "cases/devset-3d.toml")]
        manifest: PathBuf,
        /// Evidence directory: `devset-3d.json`, `devset-3d.md`, per-mesh manifests and transcripts.
        #[arg(long)]
        output: Option<PathBuf>,
        /// Skip the stock checkMesh and SU2 dry runs (OpenGrid's own verdicts only).
        #[arg(long)]
        no_native: bool,
        /// Keep the written meshes under `<output>/meshes`.
        #[arg(long)]
        keep_meshes: bool,
        /// Skip the in-process bitwise repeat of every mesh.
        #[arg(long)]
        no_repeat: bool,
        /// Restrict to these row ids (repeatable).
        #[arg(long = "row")]
        rows: Vec<String>,
        /// Restrict to these configuration ids (repeatable).
        #[arg(long = "configuration")]
        configurations: Vec<String>,
        /// Restrict to these refinement factors (repeatable; factor 1 for rows without a ladder).
        #[arg(long = "factor")]
        factors: Vec<f64>,
        /// Skip the fail-closed demos.
        #[arg(long)]
        no_demos: bool,
        #[arg(long, default_value_t = 1500)]
        timeout_s: u64,
        /// Write every row's factor-1 spec (both configurations) into this directory and stop.
        #[arg(long)]
        write_specs: Option<PathBuf>,
        /// Write every mesh's failed and noted sets beside its manifest (NFR-5 bulk evidence).
        #[arg(long)]
        bulk_evidence: bool,
    },
    /// Mesh the clearance development set (`cases/devset-gap.toml`, M6): every row's declared tip
    /// or hub gap in both configurations at factor 1 and on its ladders, every native format, each
    /// profile's native oracle, one table with order 050's columns.
    #[command(name = "devset-gap")]
    DevsetGap {
        #[arg(long, default_value = "cases/devset-gap.toml")]
        manifest: PathBuf,
        /// Evidence directory: `devset-gap.json`, `devset-gap.md`, per-mesh manifests, transcripts
        /// and refusal records.
        #[arg(long)]
        output: Option<PathBuf>,
        /// Skip the stock checkMesh and SU2 dry runs (OpenGrid's own verdicts only).
        #[arg(long)]
        no_native: bool,
        /// Keep the written meshes under `<output>/meshes`.
        #[arg(long)]
        keep_meshes: bool,
        /// Skip the in-process bitwise repeat of every mesh.
        #[arg(long)]
        no_repeat: bool,
        /// Restrict to these row ids (repeatable).
        #[arg(long = "row")]
        rows: Vec<String>,
        /// Restrict to these configuration ids (repeatable).
        #[arg(long = "configuration")]
        configurations: Vec<String>,
        /// Restrict to these refinement factors (repeatable; factor 1 for rows without a ladder).
        #[arg(long = "factor")]
        factors: Vec<f64>,
        #[arg(long, default_value_t = 1500)]
        timeout_s: u64,
        /// Write every mesh's failed and noted sets beside its manifest (NFR-5 bulk evidence).
        #[arg(long)]
        bulk_evidence: bool,
    },
    /// Mesh a machine (`MachineSpec`, M7): every row built and audited, its passage replicated
    /// into the sector or annulus, the station planes joined by patch pairs; one SU2 multizone
    /// file with its mixing-plane dry run, or one OpenFOAM region with `cyclicAMI` interface pairs
    /// and a cell zone per rotating row. Writes `machine.json`, the audits and the mesh.
    #[command(name = "mesh-machine")]
    MeshMachine {
        #[arg(long)]
        machine: PathBuf,
        #[arg(long)]
        output: PathBuf,
        /// Every row's refinement factor.
        #[arg(long)]
        factor: Option<f64>,
        /// The directory the rows' case paths are relative to (default: the specification's).
        #[arg(long)]
        base: Option<PathBuf>,
        /// Run the profile's native oracle on the written mesh (stock checkMesh, or the SU2 8.5
        /// dry run).
        #[arg(long)]
        native: bool,
        #[arg(long, default_value_t = 1500)]
        timeout_s: u64,
        /// Also write every zone's composed points, cells and station faces as `.npy`.
        #[arg(long)]
        arrays: bool,
        /// Write an OpenFOAM region zone by zone (`always`), whole (`never`), or zone by zone
        /// once its composed cells pass 8 M (`auto`); the files are the same bytes.
        #[arg(long, default_value = "auto", value_parser = ["auto", "always", "never"])]
        stream: String,
    },
    /// Replicate a stored row's passage (`row-mesh.json`) and report the copies and the time.
    Replicate {
        #[arg(long)]
        row: PathBuf,
        #[arg(long)]
        passages: usize,
        /// The first copy's index (copy `m` turns by `(m + start) 2π/N`).
        #[arg(long, default_value_t = 0, allow_hyphen_values = true)]
        start: i64,
    },
    /// Mesh the machine development set (`cases/devset-machine.toml`, M7) at its levels, each
    /// machine with its native oracle.
    #[command(name = "devset-machine")]
    DevsetMachine {
        #[arg(long, default_value = "cases/devset-machine.toml")]
        manifest: PathBuf,
        #[arg(long)]
        output: PathBuf,
        /// Skip the native oracles (OpenGrid's own verdicts only).
        #[arg(long)]
        no_native: bool,
        /// Keep the written meshes.
        #[arg(long)]
        keep_meshes: bool,
        /// Restrict to these machine ids (repeatable).
        #[arg(long = "machine")]
        machines: Vec<String>,
        /// These refinement factors instead of each machine's levels (repeatable).
        #[arg(long = "factor")]
        factors: Vec<f64>,
        #[arg(long, default_value_t = 1500)]
        timeout_s: u64,
    },
    /// Mesh the benchtop development set (`cases/devset-benchtop.toml`, M8): BabyJet's and
    /// BabyJet-T1's rows at opencad's adapter law on their ladders, then both machines as the
    /// full annulus at their levels, each mesh with its native oracle.
    #[command(name = "devset-benchtop")]
    DevsetBenchtop {
        #[arg(long, default_value = "cases/devset-benchtop.toml")]
        manifest: PathBuf,
        /// Evidence directory: the rows' records under `rows/`, the machines' under `machines/`.
        #[arg(long)]
        output: PathBuf,
        /// Skip the native oracles (OpenGrid's own verdicts only).
        #[arg(long)]
        no_native: bool,
        /// Keep the written meshes.
        #[arg(long)]
        keep_meshes: bool,
        /// Skip the in-process bitwise repeat of every row.
        #[arg(long)]
        no_repeat: bool,
        /// Restrict to these row ids (repeatable).
        #[arg(long = "row")]
        rows: Vec<String>,
        /// Restrict the rows to these refinement factors (repeatable).
        #[arg(long = "factor")]
        factors: Vec<f64>,
        /// Restrict to these machine ids (repeatable).
        #[arg(long = "machine")]
        machines: Vec<String>,
        /// These refinement factors instead of each machine's levels (repeatable).
        #[arg(long = "machine-factor")]
        machine_factors: Vec<f64>,
        /// Mesh no row (the machines only).
        #[arg(long)]
        no_rows: bool,
        /// Mesh no machine (the rows only).
        #[arg(long)]
        no_machines: bool,
        #[arg(long, default_value_t = 1500)]
        timeout_s: u64,
    },
    /// Write a review GLB of a mesh's boundary patches, colour-coded by patch kind, and a
    /// self-contained HTML viewer (`view.glb`, `view.html`, `view.json`); review only (NFR-6).
    View {
        /// A stored row (`row-mesh.json` or its directory), an OpenFOAM case or polyMesh
        /// directory, or an SU2 mesh (a `.su2` file or a directory holding one).
        path: PathBuf,
        #[arg(long)]
        output: PathBuf,
        /// Overlay each quality set's worst members, from the report beside the mesh
        /// (`quality.json`, `quality/region.json` or the manifest's `quality`).
        #[arg(long, conflicts_with = "audit")]
        quality: bool,
        /// Overlay the worst members of a fresh audit of the mesh under this profile.
        #[arg(long)]
        audit: Option<QualityProfile>,
        /// Decimate the boundary above this many triangles (vertex clustering, see `view.json`).
        #[arg(long, default_value_t = view::DEFAULT_MAX_TRIANGLES)]
        max_triangles: usize,
    },
    /// Run, compare and render the performance fixture suite.
    Bench {
        #[command(subcommand)]
        command: BenchCommand,
    },
    /// Write the generated JSON schema for the run manifest.
    Schema {
        #[arg(long, value_enum, default_value_t = SchemaKind::Manifest)]
        kind: SchemaKind,
        #[arg(long, default_value = "schemas/Manifest.json")]
        output: PathBuf,
    },
    /// Validate canonical row geometry and its deterministic semantic hash.
    Spec {
        #[command(subcommand)]
        command: SpecCommand,
    },
    /// Validate, hash, seal or sample a synthetic analytic authority.
    Case {
        #[command(subcommand)]
        command: CaseCommand,
    },
    /// Validate, hash or seal a planar-loop authority and report its edges.
    Loop {
        #[command(subcommand)]
        command: LoopCommand,
    },
}

/// The endwall options of a blade-row spec (order 050 §4), replacing the spec's own.
#[derive(Debug, Clone, Default, clap::Args)]
struct EndwallArgs {
    /// Rotating hub range `z0,z1` in metres (repeatable). Face centroids select the wall.
    /// If periodic neighbors disagree, both move only when rotating ranges cover more than
    /// half of each paired edge. Ties stay stationary (`row.hub_rotating_m`).
    #[arg(long = "hub-rotating", value_parser = axial_range)]
    hub_rotating: Vec<[f64; 2]>,
    /// A rotating casing range `z0,z1` in metres (repeatable): `shroud` inside, `shroud_static`
    /// outside (`row.shroud_rotating_m`).
    #[arg(long = "shroud-rotating", value_parser = axial_range)]
    shroud_rotating: Vec<[f64; 2]>,
    /// The hub-leak strip `z_end,gap` in metres (`row.hub_leak`).
    #[arg(long = "hub-leak", value_parser = hub_leak)]
    hub_leak: Option<HubLeak>,
}

fn two_floats(text: &str) -> Result<(f64, f64), String> {
    let (a, b) = text
        .split_once(',')
        .ok_or_else(|| format!("expected two comma-separated numbers, got {text:?}"))?;
    let parse = |v: &str| v.trim().parse::<f64>().map_err(|e| format!("{v:?}: {e}"));
    Ok((parse(a)?, parse(b)?))
}

fn axial_range(text: &str) -> Result<[f64; 2], String> {
    two_floats(text).map(|(a, b)| [a, b])
}

fn hub_leak(text: &str) -> Result<HubLeak, String> {
    two_floats(text).map(|(z_end_m, gap_m)| HubLeak { z_end_m, gap_m })
}

/// The row commands' overrides; the endwall options apply to the blade-row form only.
fn row_overrides(
    factor: Option<f64>,
    profile: Option<QualityProfile>,
    endwalls: EndwallArgs,
) -> row::Overrides {
    let ranges = |r: Vec<[f64; 2]>| (!r.is_empty()).then_some(r);
    row::Overrides {
        factor,
        profile,
        hub_rotating_m: ranges(endwalls.hub_rotating),
        shroud_rotating_m: ranges(endwalls.shroud_rotating),
        hub_leak: endwalls.hub_leak,
    }
}

fn section_only(overrides: &row::Overrides) -> Result<(), Box<dyn std::error::Error>> {
    if overrides.endwalls() {
        return Err("the endwall options apply to a blade-row spec (`row`)".into());
    }
    Ok(())
}

#[derive(Debug, Clone, Copy, ValueEnum)]
enum SchemaKind {
    Manifest,
    BladeRow,
    MeshSpec,
    SyntheticCascade,
    PlanarLoop,
    SectionMesh,
    SectionQuality,
    RowMesh,
    RowQuality,
    RowRefusal,
    MachineSpec,
    MachineRecord,
}

/// The generated JSON schema of `kind` (`schemas/` holds them, never hand-written).
fn schema(kind: SchemaKind) -> Result<serde_json::Value, Box<dyn std::error::Error>> {
    Ok(match kind {
        SchemaKind::Manifest => manifest_schema()?,
        SchemaKind::BladeRow => blade_row_spec_schema()?,
        SchemaKind::MeshSpec => serde_json::to_value(schema_for!(MeshSpec))?,
        SchemaKind::SyntheticCascade => synthetic_cascade_schema()?,
        SchemaKind::PlanarLoop => planar_loop_schema()?,
        SchemaKind::SectionMesh => serde_json::to_value(schema_for!(SectionMesh))?,
        SchemaKind::SectionQuality => serde_json::to_value(schema_for!(SectionQualityReport))?,
        SchemaKind::RowMesh => serde_json::to_value(schema_for!(opengrid_grid::stack::RowMesh))?,
        SchemaKind::RowQuality => {
            serde_json::to_value(schema_for!(opengrid_quality::RowQualityReport))?
        }
        SchemaKind::RowRefusal => serde_json::to_value(schema_for!(opengrid_io::RowRefusalRecord))?,
        SchemaKind::MachineSpec => serde_json::to_value(schema_for!(opengrid_topo::MachineSpec))?,
        SchemaKind::MachineRecord => {
            serde_json::to_value(schema_for!(opengrid_quality::machine::MachineRecord))?
        }
    })
}

#[derive(Debug, Subcommand)]
enum SpecCommand {
    Validate { path: PathBuf },
}

#[derive(Debug, Subcommand)]
enum CaseCommand {
    /// Validate geometry, formula identity and the stored semantic hash.
    Validate { path: PathBuf },
    /// Compute and compare the semantic hash without changing the case.
    Hash { path: PathBuf },
    /// Recompute the semantic hash and write deterministic pretty JSON.
    Seal {
        path: PathBuf,
        #[arg(long)]
        output: PathBuf,
    },
    /// Sample the open parameter curve and explicit trailing-edge closure.
    Sample {
        path: PathBuf,
        #[arg(long, default_value_t = 129)]
        points: usize,
        #[arg(long)]
        output: Option<PathBuf>,
    },
}

#[derive(Debug, Subcommand)]
enum LoopCommand {
    /// Validate the loop, its edges and the stored semantic hash; print the edge rule's record.
    Validate { path: PathBuf },
    /// Compute and compare the semantic hash without changing the loop.
    Hash { path: PathBuf },
    /// Recompute the semantic hash and write deterministic pretty JSON.
    Seal {
        path: PathBuf,
        #[arg(long)]
        output: PathBuf,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, clap::ValueEnum)]
enum Collector {
    Attached,
    Detached,
}

#[derive(Debug, Subcommand)]
enum BenchCommand {
    /// Run the suite: `<run-id>-attached` and its collector-detached control `<run-id>-detached`,
    /// their fresh child processes interleaved fixture by fixture.
    Run {
        #[arg(long, default_value = "bench/fixtures.toml")]
        suite: PathBuf,
        #[arg(long, default_value = "../results/_spikes/opengrid/bench")]
        output_root: PathBuf,
        #[arg(long)]
        order: String,
        #[arg(long)]
        run_id: String,
    },
    #[command(hide = true)]
    Sample {
        #[arg(long)]
        suite: PathBuf,
        #[arg(long)]
        fixture: String,
        #[arg(long)]
        output: PathBuf,
        /// The two values spell alike in length, so the attached child and its detached control
        /// start from the same argument layout (the launch layout alone moved the 2-D solve by up
        /// to 4 %).
        #[arg(long, value_enum)]
        collector: Collector,
    },
    Compare {
        #[arg(long)]
        run: PathBuf,
        #[arg(long)]
        detached_run: PathBuf,
        /// Require the exact CLI and, for Python fixtures, native-extension SHA-256 from this JSON file.
        #[arg(long)]
        expect_producer: Option<PathBuf>,
        #[arg(long, default_value = "bench/baseline.json")]
        baseline: PathBuf,
        #[arg(long)]
        output: Option<PathBuf>,
        #[arg(long)]
        accept: bool,
        /// With --accept, accept only this fixture (repeatable).
        #[arg(long = "fixture")]
        fixtures: Vec<String>,
        /// Reset the drift reference when accepting the first run of a milestone.
        #[arg(long)]
        milestone_entry: bool,
        #[arg(long)]
        order: Option<String>,
        #[arg(long)]
        reason: Option<String>,
        #[arg(long)]
        date: Option<String>,
    },
    /// Render one attached run's medians beside the accepted rates (the cost ledger is `ledger`).
    Report {
        #[arg(long)]
        run: PathBuf,
        #[arg(long, default_value = "bench/baseline.json")]
        baseline: PathBuf,
        #[arg(long)]
        markdown: PathBuf,
        #[arg(long)]
        html: PathBuf,
    },
    /// Write the cost ledger (`docs/performance.md` and its HTML page) from `bench/` alone: the
    /// baseline history, the fixture list and the milestone table, M1–M10.
    Ledger {
        #[arg(long, default_value = "bench/baseline.json")]
        baseline: PathBuf,
        #[arg(long, default_value = "bench/fixtures.toml")]
        suite: PathBuf,
        #[arg(long, default_value = "bench/milestones.toml")]
        milestones: PathBuf,
        #[arg(long, default_value = "docs/performance.md")]
        markdown: PathBuf,
        #[arg(long, default_value = "docs/performance.html")]
        html: PathBuf,
    },
    /// Point a fixture's milestone entry at one of its accepted runs, recording why.
    MilestoneEntry {
        #[arg(long)]
        fixture: String,
        #[arg(long)]
        run_sha256: String,
        #[arg(long, default_value = "bench/baseline.json")]
        baseline: PathBuf,
        #[arg(long)]
        order: String,
        #[arg(long)]
        reason: String,
        #[arg(long)]
        date: String,
    },
}

fn poly_mesh_path(path: &Path) -> PathBuf {
    let nested = path.join("constant/polyMesh");
    if nested.is_dir() {
        nested
    } else {
        path.to_path_buf()
    }
}

fn write_json(path: Option<&Path>, value: &serde_json::Value) -> Result<(), std::io::Error> {
    let bytes = serde_json::to_vec_pretty(value).expect("JSON value is serializable");
    if let Some(path) = path {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        fs::write(path, bytes)?;
    } else {
        println!("{}", String::from_utf8_lossy(&bytes));
    }
    Ok(())
}

/// A polyMesh directory or case and its face zones; a section `mesh.json`
/// (or a directory with one and no written polyMesh) becomes its
/// one-cell-thick poly view.
fn load_mesh(path: &Path) -> Result<(PolyMesh, FaceZones), Box<dyn std::error::Error>> {
    if section::is_section_path(path) && !path.join("constant/polyMesh").is_dir() {
        return Ok((section::stored_poly_view(path)?, FaceZones::new()));
    }
    let root = poly_mesh_path(path);
    let mesh = read_poly_mesh(&root)?;
    let zones = read_face_zones(&root, &mesh)?;
    Ok((mesh, zones))
}

fn keep_transcript(path: Option<&Path>, text: &str) -> Result<(), std::io::Error> {
    if let Some(path) = path {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        fs::write(path, text)?;
    }
    Ok(())
}

fn check(
    path: &Path,
    run_native: bool,
    timeout: Duration,
    profile: QualityProfile,
    output: Option<&Path>,
    transcript: Option<&Path>,
    bulk_evidence: bool,
) -> Result<(), Box<dyn std::error::Error>> {
    let evidence = match (bulk_evidence, output) {
        (false, _) => None,
        (true, Some(output)) => Some(output.parent().unwrap_or(Path::new(".")).to_path_buf()),
        (true, None) => {
            return Err("--bulk-evidence writes beside the manifest: give --output".into());
        }
    };
    let mut collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let (mesh, face_zones) = {
        let before = allocation_count();
        let mut stage = collector.stage("read_poly_mesh", BTreeMap::new());
        let root = poly_mesh_path(path);
        let mesh = read_poly_mesh(&root)?;
        let face_zones = read_face_zones(&root, &mesh)?;
        if let (Some(before), Some(after)) = (before, allocation_count()) {
            stage.set_allocations(after.saturating_sub(before));
        }
        (mesh, face_zones)
    };
    collector.set_input(InputCounts {
        fixture_id: None,
        points: mesh.points.len() as u64,
        cells: mesh.cell_count() as u64,
        faces: mesh.face_count() as u64,
        passages: 1,
        refinement_millionths: 1_000_000,
        ..InputCounts::default()
    });
    let (quality, verdict, report) = {
        let before = allocation_count();
        let mut work = BTreeMap::new();
        work.insert("faces".to_string(), mesh.face_count() as u64);
        work.insert("cells".to_string(), mesh.cell_count() as u64);
        let mut stage = collector.stage("audit_exact", work);
        let audited = match audit_poly_mesh(&mesh, profile, &DEFAULT_TARGETS) {
            Ok(report) => {
                let verdict = quality_summary(
                    profile,
                    report.verdict,
                    &report.hard_gates,
                    &report.exact_openfoam,
                );
                (serde_json::to_value(&report)?, verdict, Some(report))
            }
            Err(error @ QualityError::AmiPairGeometry { .. }) => {
                let reason = error.to_string();
                (
                    serde_json::json!({ "unsupported": reason }),
                    not_evaluated(profile, reason),
                    None,
                )
            }
            Err(error) => return Err(error.into()),
        };
        if let (Some(before), Some(after)) = (before, allocation_count()) {
            stage.set_allocations(after.saturating_sub(before));
        }
        audited
    };
    let native = if run_native {
        let (native, text, _) = native::check(path, mesh.cell_count(), timeout)?;
        keep_transcript(transcript, &text)?;
        collector.record_external_stage(StagePerf {
            name: "oracle_native".to_string(),
            wall_s: native.runtime_s,
            peak_rss_mib: peak_rss_mib(),
            allocations: None,
            iterations: None,
            residual_history_hash: Some(native.transcript_sha256.clone()),
            work: BTreeMap::new(),
            rates: BTreeMap::new(),
        });
        Some(native)
    } else {
        None
    };
    let perf = collector.finish(None);
    let semantic_sha256 = poly_mesh_semantic_sha256(&mesh, &face_zones);
    let mut manifest = Manifest {
        schema_version: MANIFEST_SCHEMA_VERSION,
        opengrid_version: env!("CARGO_PKG_VERSION").to_string(),
        semantic_sha256: String::new(),
        subject: ManifestSubject::PolyMesh,
        versions: Versions::current(),
        inputs: vec![InputHash {
            role: "poly_mesh".to_string(),
            sha256: mesh.poly_mesh_sha256.clone(),
            semantic_sha256: Some(semantic_sha256.clone()),
        }],
        spec: None,
        mesh_semantic_sha256: semantic_sha256,
        case_semantic_sha256: None,
        poly_mesh_sha256: Some(mesh.poly_mesh_sha256.clone()),
        topology: None,
        counts: mesh_counts(&mesh),
        blocks: Vec::new(),
        patches: patch_counts(&mesh),
        cell_zones: cell_zone_counts(&mesh),
        face_zones: face_zones
            .iter()
            .map(|(name, zone)| (name.clone(), zone.faces.len()))
            .collect(),
        profile,
        verdict,
        quality,
        smoothing: None,
        native,
        writes: BTreeMap::new(),
        budget: BudgetUse {
            cells: mesh.cell_count(),
            predicted_cells: None,
            max_cells: None,
            within_budget: true,
        },
        perf,
        landmarks: None,
        stack: None,
        bulk_evidence: None,
    }
    .seal()?;
    if let (Some(directory), Some(report)) = (&evidence, &report) {
        manifest.bulk_evidence = Some(write_bulk_sets(directory, report.label_sets())?);
    }
    write_json(output, &serde_json::to_value(manifest)?)?;
    Ok(())
}

fn diff(
    a: &Path,
    b: &Path,
    tolerance_m: f64,
    output: Option<&Path>,
) -> Result<i32, Box<dyn std::error::Error>> {
    if !tolerance_m.is_finite() || tolerance_m < 0.0 {
        return Err("--tolerance-m must be finite and non-negative".into());
    }
    let (first, first_zones) = load_mesh(a)?;
    let (second, second_zones) = load_mesh(b)?;
    let report = diff_poly_meshes(&first, &first_zones, &second, &second_zones, tolerance_m);
    let value = serde_json::to_value(&report)?;
    if let Some(output) = output {
        write_json(Some(output), &value)?;
    }
    println!("{}", serde_json::to_string_pretty(&value)?);
    Ok(i32::from(!report.identical))
}

fn execute(cli: Cli) -> Result<i32, Box<dyn std::error::Error>> {
    match cli.command {
        Command::Predict {
            case,
            spec,
            factor,
            profile,
            endwalls,
            output,
        } => {
            let overrides = row_overrides(factor, profile, endwalls);
            let value = if row::is_row_spec(&spec)? {
                row::predict(&case, &spec, &overrides, output.as_deref())?
            } else {
                section_only(&overrides)?;
                section::predict(&case, &spec, factor, profile, output.as_deref())?
            };
            println!("{}", serde_json::to_string_pretty(&value)?);
            Ok(0)
        }
        Command::Mesh {
            case,
            spec,
            factor,
            profile,
            endwalls,
            output,
            write_formats,
            bulk_evidence,
        } => {
            let overrides = row_overrides(factor, profile, endwalls);
            if row::is_row_spec(&spec)? {
                let result = row::run_pipeline(
                    &case,
                    &spec,
                    &overrides,
                    &output,
                    write_formats,
                    bulk_evidence,
                )?;
                println!("{}", serde_json::to_string_pretty(&result.manifest)?);
                return Ok(i32::from(result.quality.verdict == QualityVerdict::Fail));
            }
            section_only(&overrides)?;
            let result = section::run_pipeline(
                &case,
                &spec,
                factor,
                profile,
                &output,
                write_formats,
                bulk_evidence,
            )?;
            println!("{}", serde_json::to_string_pretty(&result.manifest)?);
            Ok(i32::from(result.quality.verdict == QualityVerdict::Fail))
        }
        Command::Check {
            path,
            native,
            timeout_s,
            profile,
            output,
            transcript,
            bulk_evidence,
        } => {
            let no_manifest = || -> Result<(), Box<dyn std::error::Error>> {
                if bulk_evidence {
                    return Err(
                        "--bulk-evidence applies to the manifest of a polyMesh check".into(),
                    );
                }
                Ok(())
            };
            if path.extension().and_then(|value| value.to_str()) == Some("cfg") {
                no_manifest()?;
                if !native {
                    return Err(
                        "an SU2 configuration is checked by the native dry run (--native)".into(),
                    );
                }
                let (report, text) = native::su2_dry_run(
                    &path,
                    native::su2_cells(&path)?,
                    Duration::from_secs(timeout_s),
                )?;
                keep_transcript(transcript.as_deref(), &text)?;
                write_json(output.as_deref(), &serde_json::to_value(report)?)?;
            } else if opengrid_io::is_row_mesh_path(&path)
                && !(native && path.join("constant/polyMesh").is_dir())
            {
                no_manifest()?;
                if native {
                    return Err(
                        "--native applies to a written OpenFOAM case (opengrid write first)".into(),
                    );
                }
                let value = row::check(&path, profile, output.as_deref())?;
                println!("{}", serde_json::to_string_pretty(&value)?);
            } else if section::is_section_path(&path)
                && !(native && path.join("constant/polyMesh").is_dir())
            {
                no_manifest()?;
                if native {
                    return Err("--native applies to a written OpenFOAM case, not mesh.json".into());
                }
                let value = section::check(&path, profile, output.as_deref())?;
                println!("{}", serde_json::to_string_pretty(&value)?);
            } else {
                check(
                    &path,
                    native,
                    Duration::from_secs(timeout_s),
                    profile.unwrap_or_default(),
                    output.as_deref(),
                    transcript.as_deref(),
                    bulk_evidence,
                )?;
            }
            Ok(0)
        }
        Command::Write { path, output } => {
            let value = if opengrid_io::is_row_mesh_path(&path) {
                row::write(&path, &output)?
            } else {
                section::write(&path, &output)?
            };
            println!("{}", serde_json::to_string_pretty(&value)?);
            Ok(0)
        }
        Command::Diff {
            a,
            b,
            tolerance_m,
            output,
        } => diff(&a, &b, tolerance_m, output.as_deref()),
        Command::Repeat {
            case,
            spec,
            factor,
            profile,
            endwalls,
            output,
        } => {
            let overrides = row_overrides(factor, profile, endwalls);
            let value = if row::is_row_spec(&spec)? {
                row::repeat(&case, &spec, &overrides, &output)?
            } else {
                section_only(&overrides)?;
                section::repeat(&case, &spec, factor, profile, &output)?
            };
            println!("{}", serde_json::to_string_pretty(&value)?);
            Ok(0)
        }
        Command::Devset {
            manifest,
            output,
            no_native,
            keep_meshes,
            no_repeat,
            factor_one,
            sections,
            timeout_s,
            corner_grading,
            bulk_evidence,
        } => {
            let root = manifest
                .canonicalize()?
                .parent()
                .and_then(Path::parent)
                .map(Path::to_path_buf)
                .ok_or("the development-set manifest must sit in <root>/cases")?;
            let (report, passed) = devset::run(&devset::Options {
                root,
                manifest,
                output,
                native: !no_native,
                keep_meshes,
                repeat: !no_repeat,
                factor_one_only: factor_one,
                sections,
                timeout: Duration::from_secs(timeout_s),
                corner_grading,
                bulk_evidence,
            })?;
            println!("{}", devset::render(&report));
            Ok(i32::from(!passed))
        }
        Command::Devset3d {
            manifest,
            output,
            no_native,
            keep_meshes,
            no_repeat,
            rows,
            configurations,
            factors,
            no_demos,
            timeout_s,
            write_specs,
            bulk_evidence,
        } => {
            let root = manifest
                .canonicalize()?
                .parent()
                .and_then(Path::parent)
                .map(Path::to_path_buf)
                .ok_or("the development-set manifest must sit in <root>/cases")?;
            let options = devset3d::Options {
                root,
                manifest,
                output,
                native: !no_native,
                keep_meshes,
                repeat: !no_repeat,
                rows,
                configurations,
                factors,
                demos: !no_demos,
                timeout: Duration::from_secs(timeout_s),
                bulk_evidence,
            };
            if let Some(directory) = write_specs {
                for path in devset3d::write_specs(&options, &directory)? {
                    println!("{}", path.display());
                }
                return Ok(0);
            }
            let (report, passed) = devset3d::run(&options)?;
            println!("{}", devset3d::render(&report));
            Ok(i32::from(!passed))
        }
        Command::DevsetGap {
            manifest,
            output,
            no_native,
            keep_meshes,
            no_repeat,
            rows,
            configurations,
            factors,
            timeout_s,
            bulk_evidence,
        } => {
            let root = manifest
                .canonicalize()?
                .parent()
                .and_then(Path::parent)
                .map(Path::to_path_buf)
                .ok_or("the development-set manifest must sit in <root>/cases")?;
            let options = devset_gap::Options {
                root,
                manifest,
                output,
                native: !no_native,
                keep_meshes,
                repeat: !no_repeat,
                rows,
                configurations,
                factors,
                timeout: Duration::from_secs(timeout_s),
                bulk_evidence,
            };
            let (report, passed) = devset_gap::run(&options)?;
            println!("{}", devset_gap::render(&report));
            Ok(i32::from(!passed))
        }
        Command::MeshMachine {
            machine,
            output,
            factor,
            base,
            native,
            timeout_s,
            arrays,
            stream,
        } => {
            let stream = match stream.as_str() {
                "always" => Some(true),
                "never" => Some(false),
                _ => None,
            };
            let inputs = match base {
                Some(base) => {
                    let spec: opengrid_topo::MachineSpec =
                        serde_json::from_str(&fs::read_to_string(&machine)?)?;
                    opengrid_quality::machine::MachineInputs::new(spec, &base, factor)?
                }
                None => opengrid_quality::machine::MachineInputs::load(&machine, factor)?,
            };
            let native = native.then(|| Duration::from_secs(timeout_s));
            match machine::run_machine(&inputs, &output, arrays, stream, native)? {
                machine::MachineOutcome::Meshed(record, native) => {
                    println!(
                        "{}",
                        serde_json::to_string_pretty(&serde_json::json!({
                            "machine": record.name,
                            "kind": record.kind,
                            "verdict": record.verdict,
                            "cells": record.cells,
                            "rows": record.rows.iter().map(|row| serde_json::json!({
                                "id": row.id, "verdict": row.verdict,
                                "failed_gates": row.failed_gates, "cells": row.replicate.cells,
                            })).collect::<Vec<_>>(),
                            "composed": record.composed,
                            "native_passed": native.as_ref().map(|n| n.passed),
                        }))?
                    );
                    let failed = record.verdict == QualityVerdict::Fail
                        || native.is_some_and(|native| !native.passed);
                    Ok(i32::from(failed))
                }
                machine::MachineOutcome::Refused(value) => {
                    println!("{}", serde_json::to_string_pretty(&value)?);
                    Ok(2)
                }
            }
        }
        Command::View {
            path,
            output,
            quality,
            audit,
            max_triangles,
        } => {
            let overlay = match (quality, audit) {
                (_, Some(profile)) => view::Overlay::Audit(profile),
                (true, None) => view::Overlay::Stored,
                (false, None) => view::Overlay::None,
            };
            let started = std::time::Instant::now();
            let record = view::view(
                &path,
                &output,
                &view::ViewOptions {
                    max_triangles,
                    overlay,
                },
            )?;
            println!(
                "{}",
                serde_json::json!({
                    "output": output,
                    "glb": record["glb"],
                    "html": record["html"],
                    "decimation": record["decimation"],
                    "overlay_sets": record["overlay"]["sets"].as_array().map_or(0, Vec::len),
                    "wall_s": started.elapsed().as_secs_f64(),
                })
            );
            Ok(0)
        }
        Command::Replicate {
            row,
            passages,
            start,
        } => {
            let value = machine::replicate(&row, passages, start)?;
            println!("{}", serde_json::to_string(&value)?);
            Ok(0)
        }
        Command::DevsetMachine {
            manifest,
            output,
            no_native,
            keep_meshes,
            machines,
            factors,
            timeout_s,
        } => {
            let root = manifest
                .canonicalize()?
                .parent()
                .and_then(Path::parent)
                .map(Path::to_path_buf)
                .ok_or("the development-set manifest must sit in <root>/cases")?;
            let (_, passed) = machine::devset_machine(&machine::DevsetMachineOptions {
                root,
                manifest,
                output,
                machines,
                factors,
                native: !no_native,
                keep_meshes,
                timeout: Duration::from_secs(timeout_s),
            })?;
            Ok(i32::from(!passed))
        }
        Command::DevsetBenchtop {
            manifest,
            output,
            no_native,
            keep_meshes,
            no_repeat,
            rows,
            factors,
            machines,
            machine_factors,
            no_rows,
            no_machines,
            timeout_s,
        } => {
            let root = manifest
                .canonicalize()?
                .parent()
                .and_then(Path::parent)
                .map(Path::to_path_buf)
                .ok_or("the development-set manifest must sit in <root>/cases")?;
            let timeout = Duration::from_secs(timeout_s);
            let mut passed = true;
            if !no_rows {
                let (report, rows_passed) = devset3d::run(&devset3d::Options {
                    root: root.clone(),
                    manifest: manifest.clone(),
                    output: Some(output.join("rows")),
                    native: !no_native,
                    keep_meshes,
                    repeat: !no_repeat,
                    rows,
                    configurations: Vec::new(),
                    factors,
                    demos: false,
                    timeout,
                    bulk_evidence: false,
                })?;
                println!("{}", devset3d::render(&report));
                passed &= rows_passed;
            }
            if !no_machines {
                let (_, machines_passed) =
                    machine::devset_machine(&machine::DevsetMachineOptions {
                        root,
                        manifest,
                        output: output.join("machines"),
                        machines,
                        factors: machine_factors,
                        native: !no_native,
                        keep_meshes,
                        timeout,
                    })?;
                passed &= machines_passed;
            }
            Ok(i32::from(!passed))
        }
        Command::Bench { command } => match command {
            BenchCommand::Run {
                suite,
                output_root,
                order,
                run_id,
            } => {
                let runs = bench::run(&suite, &output_root, &order, &run_id)?;
                println!(
                    "{}",
                    serde_json::to_string_pretty(&serde_json::json!({
                        "attached_run_path": runs[0].1,
                        "detached_run_path": runs[1].1,
                        "attached": runs[0].0,
                        "detached": runs[1].0,
                    }))?
                );
                Ok(0)
            }
            BenchCommand::Sample {
                suite,
                fixture,
                output,
                collector,
            } => {
                bench::sample(&suite, &fixture, &output, collector == Collector::Attached)?;
                Ok(0)
            }
            BenchCommand::Compare {
                run,
                detached_run,
                expect_producer,
                baseline,
                output,
                accept,
                fixtures,
                milestone_entry,
                order,
                reason,
                date,
            } => {
                let result = bench::compare(bench::CompareOptions {
                    run_path: &run,
                    detached_run_path: &detached_run,
                    expect_producer: expect_producer.as_deref(),
                    baseline_path: &baseline,
                    accept,
                    accept_fixtures: &fixtures,
                    reset_milestone_entry: milestone_entry,
                    order: order.as_deref(),
                    reason: reason.as_deref(),
                    date: date.as_deref(),
                    output: output.as_deref(),
                })?;
                println!("{}", serde_json::to_string_pretty(&result)?);
                Ok(match result.verdict.as_str() {
                    "FAIL" => 1,
                    "INVALID_NOISE" => 3,
                    _ => 0,
                })
            }
            BenchCommand::Report {
                run,
                baseline,
                markdown,
                html,
            } => {
                bench::report(&run, &baseline, &markdown, &html)?;
                Ok(0)
            }
            BenchCommand::Ledger {
                baseline,
                suite,
                milestones,
                markdown,
                html,
            } => {
                let ids = ledger::ledger(&baseline, &suite, &milestones, &markdown, &html)?;
                println!(
                    "{}",
                    serde_json::json!({"markdown": markdown, "html": html, "milestones": ids})
                );
                Ok(0)
            }
            BenchCommand::MilestoneEntry {
                fixture,
                run_sha256,
                baseline,
                order,
                reason,
                date,
            } => {
                let classes = bench::set_milestone_entry(
                    &baseline,
                    &fixture,
                    &run_sha256,
                    &order,
                    &reason,
                    &date,
                )?;
                println!(
                    "{}",
                    serde_json::to_string_pretty(&serde_json::json!({
                        "fixture": fixture,
                        "milestone_entry_run_sha256": run_sha256,
                        "machine_classes": classes,
                    }))?
                );
                Ok(0)
            }
        },
        Command::Schema { kind, output } => {
            write_json(Some(&output), &schema(kind)?)?;
            Ok(0)
        }
        Command::Spec { command } => match command {
            SpecCommand::Validate { path } => {
                let text = fs::read_to_string(&path)?;
                let spec = BladeRowSpec::from_json(&text)?;
                spec.validate()?;
                spec.verify_semantic_hash()?;
                println!(
                    "{}",
                    serde_json::to_string_pretty(&serde_json::json!({
                        "path": path,
                        "name": spec.name,
                        "semantic_sha256": spec.semantic_sha256,
                        "sections": spec.blade.sections.len(),
                        "points_per_section": spec.blade.sections.first().map(|section| section.points_m.len()).unwrap_or(0),
                        "valid": true
                    }))?
                );
                Ok(0)
            }
        },
        Command::Case { command } => match command {
            CaseCommand::Validate { path } => {
                let text = fs::read_to_string(&path)?;
                let case: SyntheticCascade = serde_json::from_str(&text)?;
                case.validate()?;
                case.verify_semantic_hash()?;
                let geometry = case.geometry_report(4097)?;
                println!(
                    "{}",
                    serde_json::to_string_pretty(&serde_json::json!({
                        "path": path,
                        "name": case.name,
                        "formula": case.source.formula,
                        "formula_version": case.source.version,
                        "semantic_sha256": case.semantic_sha256,
                        "geometry": geometry,
                        "valid": true
                    }))?
                );
                Ok(0)
            }
            CaseCommand::Hash { path } => {
                let text = fs::read_to_string(&path)?;
                let case: SyntheticCascade = serde_json::from_str(&text)?;
                case.validate()?;
                let computed = case.computed_semantic_sha256()?;
                let matches = computed == case.semantic_sha256;
                println!(
                    "{}",
                    serde_json::to_string_pretty(&serde_json::json!({
                        "path": path,
                        "stored_semantic_sha256": case.semantic_sha256,
                        "computed_semantic_sha256": computed,
                        "matches": matches
                    }))?
                );
                Ok(i32::from(!matches))
            }
            CaseCommand::Seal { path, output } => {
                let text = fs::read_to_string(&path)?;
                let case: SyntheticCascade = serde_json::from_str(&text)?;
                let case = case.seal()?;
                if let Some(parent) = output.parent() {
                    fs::create_dir_all(parent)?;
                }
                fs::write(&output, serde_json::to_vec_pretty(&case)?)?;
                println!(
                    "{}",
                    serde_json::to_string_pretty(&serde_json::json!({
                        "output": output,
                        "name": case.name,
                        "semantic_sha256": case.semantic_sha256
                    }))?
                );
                Ok(0)
            }
            CaseCommand::Sample {
                path,
                points,
                output,
            } => {
                let text = fs::read_to_string(&path)?;
                let case: SyntheticCascade = serde_json::from_str(&text)?;
                case.validate()?;
                case.verify_semantic_hash()?;
                let value = serde_json::json!({
                    "name": case.name,
                    "formula": case.source.formula,
                    "formula_version": case.source.version,
                    "semantic_sha256": case.semantic_sha256,
                    "geometry": case.geometry_report(4097)?,
                    "sample": case.sample(points)?
                });
                write_json(output.as_deref(), &value)?;
                if output.is_some() {
                    println!("{}", serde_json::to_string_pretty(&value)?);
                }
                Ok(0)
            }
        },
        Command::Loop { command } => match command {
            LoopCommand::Validate { path } => {
                let case = PlanarLoop::from_json(&fs::read_to_string(&path)?)?;
                case.validate()?;
                case.verify_semantic_hash()?;
                println!(
                    "{}",
                    serde_json::to_string_pretty(&serde_json::json!({
                        "path": path,
                        "name": case.name,
                        "semantic_sha256": case.semantic_sha256,
                        "points": case.points_m.len(),
                        "pitch_m": case.pitch_m,
                        "landmarks": case.landmarks()?,
                        "valid": true
                    }))?
                );
                Ok(0)
            }
            LoopCommand::Hash { path } => {
                let case = PlanarLoop::from_json(&fs::read_to_string(&path)?)?;
                case.validate()?;
                let computed = case.computed_semantic_sha256()?;
                let matches = computed == case.semantic_sha256;
                println!(
                    "{}",
                    serde_json::to_string_pretty(&serde_json::json!({
                        "path": path,
                        "stored_semantic_sha256": case.semantic_sha256,
                        "computed_semantic_sha256": computed,
                        "matches": matches
                    }))?
                );
                Ok(i32::from(!matches))
            }
            LoopCommand::Seal { path, output } => {
                let case = PlanarLoop::from_json(&fs::read_to_string(&path)?)?.seal()?;
                if let Some(parent) = output.parent() {
                    fs::create_dir_all(parent)?;
                }
                fs::write(&output, serde_json::to_vec_pretty(&case)?)?;
                println!(
                    "{}",
                    serde_json::to_string_pretty(&serde_json::json!({
                        "output": output,
                        "name": case.name,
                        "semantic_sha256": case.semantic_sha256
                    }))?
                );
                Ok(0)
            }
        },
    }
}

fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("warn")),
        )
        .with_writer(std::io::stderr)
        .init();
    #[cfg(feature = "bench")]
    opengrid_io::install_heap_probe(opengrid_io::HeapProbe {
        sample: heap_sample,
        restart: heap_restart,
    });
    let code = match execute(Cli::parse()) {
        Ok(code) => code,
        Err(error) => {
            eprintln!("opengrid: {error}");
            2
        }
    };
    if code != 0 {
        std::process::exit(code);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every schema under `schemas/` is the one the types generate (NFR-11), so validating a
    /// manifest against `schemas/Manifest.json` checks the current layout.
    #[test]
    fn the_stored_schemas_are_the_generated_ones() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schemas");
        for (kind, file) in [
            (SchemaKind::Manifest, "Manifest.json"),
            (SchemaKind::BladeRow, "BladeRowSpec.json"),
            (SchemaKind::MeshSpec, "MeshSpec.json"),
            (SchemaKind::SyntheticCascade, "SyntheticCascade.json"),
            (SchemaKind::PlanarLoop, "PlanarLoop.json"),
            (SchemaKind::SectionMesh, "SectionMesh.json"),
            (SchemaKind::SectionQuality, "SectionQuality.json"),
            (SchemaKind::RowMesh, "RowMesh.json"),
            (SchemaKind::RowQuality, "RowQuality.json"),
            (SchemaKind::RowRefusal, "RowRefusal.json"),
            (SchemaKind::MachineSpec, "MachineSpec.json"),
            (SchemaKind::MachineRecord, "MachineRecord.json"),
        ] {
            let stored: serde_json::Value =
                serde_json::from_str(&fs::read_to_string(root.join(file)).unwrap()).unwrap();
            assert_eq!(
                stored,
                schema(kind).unwrap(),
                "{file}: regenerate with `opengrid schema`"
            );
        }
    }

    fn verbs(command: &clap::Command, prefix: &str, out: &mut Vec<String>) {
        for sub in command.get_subcommands() {
            if sub.get_name() == "help" {
                continue;
            }
            let path = format!("{prefix} {}", sub.get_name());
            out.push(path.clone());
            verbs(sub, &path, out);
        }
    }

    /// `docs/api.md` has one `### \`opengrid <verb>\`` entry per subcommand, nested ones
    /// included, and none for a verb the CLI does not have.
    #[test]
    fn every_verb_is_documented() {
        use clap::CommandFactory;
        let mut cli = Vec::new();
        verbs(&Cli::command(), "opengrid", &mut cli);
        let api =
            fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("../../docs/api.md"))
                .unwrap();
        let documented: Vec<String> = api
            .lines()
            .filter_map(|line| line.strip_prefix("### `opengrid"))
            .map(|rest| format!("opengrid{}", rest.trim_end_matches('`')))
            .collect();
        let missing: Vec<&String> = cli.iter().filter(|v| !documented.contains(v)).collect();
        let extra: Vec<&String> = documented.iter().filter(|v| !cli.contains(v)).collect();
        assert!(missing.is_empty(), "undocumented verbs: {missing:?}");
        assert!(
            extra.is_empty(),
            "documented verbs the CLI lacks: {extra:?}"
        );
    }
}
