//! The stored stacked-row mesh: the record every 3-D writer, audit and binding consumes, with its
//! canonical semantic hash. Points and cells are bulk arrays kept beside the record (the I/O crate
//! stores them as `.npy`); the record holds everything else.

use opengrid_geom::sha256::Sha256;
use opengrid_geom::{Clearance, Point3};
use opengrid_topo::MeshSpec;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use super::feasibility::{CellSite, SliverReport};
use super::gap::{GapEnd, GapRecord, LeakRecord};
use super::mesh::{Numbering, StackPatch};
use super::{FirstLayerRound, FirstLayers, SpanCap, StackCounts, StackMesh, StackPlan};
use crate::conventional::{PassageLayout, SpacingLaw};
use crate::mesh::{SEMANTIC_QUANTUM, spec_semantic_sha256};

/// The schema version of [`RowMesh`].
pub const ROW_MESH_SCHEMA_VERSION: u32 = 1;

/// One span's 2-D solve as recorded.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SpanSolve {
    pub eta: f64,
    pub steps: usize,
    pub factorizations: usize,
    pub refinements: usize,
    pub converged: bool,
    /// Re-solved from a converged neighbour after its first solve stalled (D72, rule A).
    #[serde(default)]
    pub resolved: bool,
}

/// A bulk array stored beside the record: file name, NumPy dtype, shape and the SHA-256 of its raw
/// little-endian bytes.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct BulkArray {
    pub file: String,
    pub dtype: String,
    pub shape: Vec<usize>,
    pub sha256: String,
}

/// A stacked `OH` row, with or without its clearance gap: points `[level * points_2d + p]` over its levels hub to casing
/// (the blade spans and, with a gap, the gap surfaces), then the footprint nodes of each footprint
/// level; VTK hexahedra layer by layer; the patches in their fixed order (`inlet`, `outlet`,
/// `blade`, with a gap `blade_tip` or `blade_root`, then the hub pieces `hub_leak`, `hub`,
/// `hub_static`, the casing pieces `shroud`, `shroud_static`, and the cyclic pair `periodic1`,
/// `periodic2`, ±2π/N about +z) and one cell zone for the row.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct RowMesh {
    pub schema_version: u32,
    pub semantic_sha256: String,
    /// The sealed blade row's semantic hash.
    pub case_semantic_sha256: String,
    pub row_name: String,
    pub spec_semantic_sha256: String,
    pub spec: MeshSpec,
    pub blade_count: u32,
    pub rotating: bool,
    /// The row's declared clearance. Under the spec's `excluded` treatment a gap lies outside the
    /// domain and the endwall there is the blade's tip (or root) surface; under `gap` it is meshed
    /// (`gap`).
    pub clearance: Clearance,
    pub chord_ref_m: f64,
    pub law: SpacingLaw,
    pub first_layers: FirstLayers,
    pub first_layer_blade_m: f64,
    pub first_layer_endwall_m: f64,
    pub first_layer_rounds: Vec<FirstLayerRound>,
    /// Axial inlet and outlet stations (m).
    pub stations_m: [f64; 2],
    /// Exact physical axial sampling stations and their common structured columns.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub interior_stations_m: Vec<f64>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub interior_station_columns: Vec<usize>,
    pub theta_ref_rad: f64,
    pub blade_height_min_m: f64,
    pub span_spacing_m: f64,
    pub span_fractions: Vec<f64>,
    /// The `openfoam` span cap the build applied (D73).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub span_cap: Option<SpanCap>,
    /// β of the LE and TE crossing pairs.
    pub betas: [f64; 2],
    pub layout: PassageLayout,
    pub wall_nodes: usize,
    pub ring_layers: usize,
    pub counts: StackCounts,
    pub patches: Vec<StackPatch>,
    pub cell_zone: String,
    pub spans: Vec<SpanSolve>,
    /// The per-layer sliver test the blade region passed (`openfoam`).
    pub sliver: Option<SliverReport>,
    /// The meshed clearance gap.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gap: Option<GapRecord>,
    /// The hub-leak strip carved from the stationary hub.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hub_leak: Option<LeakRecord>,
    pub points_array: BulkArray,
    pub cells_array: BulkArray,
    #[serde(skip)]
    pub points: Vec<Point3>,
    #[serde(skip)]
    pub cells: Vec<[usize; 8]>,
}

fn feed_labels(digest: &mut Sha256, tag: &str, labels: impl IntoIterator<Item = usize>) {
    digest.update(tag.as_bytes());
    digest.update([0]);
    for label in labels {
        digest.update((label as u64).to_le_bytes());
    }
}

/// SHA-256 of the raw little-endian bytes of `values`.
pub fn raw_f64_sha256(values: impl IntoIterator<Item = f64>) -> String {
    let mut digest = Sha256::new();
    for value in values {
        digest.update(value.to_le_bytes());
    }
    hex::encode(digest.finalize())
}

/// SHA-256 of `labels` as little-endian `i64`.
pub fn raw_labels_sha256(labels: impl IntoIterator<Item = usize>) -> String {
    let mut digest = Sha256::new();
    for label in labels {
        digest.update((label as i64).to_le_bytes());
    }
    hex::encode(digest.finalize())
}

/// The row's cell-zone name: the row name when it is a valid OpenFOAM word, else `row`.
fn zone_name(row: &str) -> String {
    let valid = !row.is_empty()
        && row.len() <= 32
        && row
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-' | b'.'))
        && !row.as_bytes()[0].is_ascii_digit();
    if valid {
        row.to_string()
    } else {
        "row".to_string()
    }
}

impl RowMesh {
    /// The record of `mesh`, built under `plan` from `spec`; the points and cells move in.
    pub fn new(plan: &StackPlan, mesh: StackMesh, spec: &MeshSpec) -> Self {
        let row = &plan.frame.blade.spec;
        let numbering = &mesh.numbering;
        let mut record = Self {
            schema_version: ROW_MESH_SCHEMA_VERSION,
            semantic_sha256: String::new(),
            case_semantic_sha256: row.semantic_sha256.clone(),
            row_name: row.name.clone(),
            spec_semantic_sha256: spec_semantic_sha256(spec),
            spec: spec.clone(),
            blade_count: row.blade_count,
            rotating: row.rotating,
            clearance: row.clearance.clone(),
            chord_ref_m: plan.chord_ref_m,
            law: plan.law,
            first_layers: plan.first_layers,
            first_layer_blade_m: plan.first_layer_blade_m,
            first_layer_endwall_m: plan.first_layer_endwall_m,
            first_layer_rounds: plan.first_layer_rounds.clone(),
            stations_m: [plan.frame.z_in_m, plan.frame.z_out_m],
            interior_stations_m: plan.frame.interior_stations_m.clone(),
            interior_station_columns: plan.layout.interior_station_columns.clone(),
            theta_ref_rad: plan.frame.theta_ref,
            blade_height_min_m: plan.blade_height_min_m,
            span_spacing_m: plan.span_spacing_m,
            span_fractions: plan.span_fractions.clone(),
            span_cap: plan.span_cap.clone(),
            betas: plan.layout.betas,
            layout: numbering.layout,
            wall_nodes: numbering.wall_nodes,
            ring_layers: numbering.layers,
            counts: mesh.counts,
            patches: mesh.patches,
            cell_zone: zone_name(&row.name),
            spans: mesh
                .spans
                .iter()
                .map(|span| SpanSolve {
                    eta: span.eta,
                    steps: span.steps,
                    factorizations: span.factorizations,
                    refinements: span.refinements,
                    converged: span.converged,
                    resolved: span.resolved,
                })
                .collect(),
            sliver: mesh.sliver,
            gap: plan
                .gap
                .as_ref()
                .map(|gap| GapRecord::new(gap, mesh.gap.and_then(|built| built.sliver))),
            hub_leak: mesh.hub_leak,
            points_array: BulkArray {
                file: String::new(),
                dtype: String::new(),
                shape: Vec::new(),
                sha256: String::new(),
            },
            cells_array: BulkArray {
                file: String::new(),
                dtype: String::new(),
                shape: Vec::new(),
                sha256: String::new(),
            },
            points: mesh.points,
            cells: mesh.cells,
        };
        record.seal();
        record
    }

    /// The fixed 2-D numbering of the record's layout.
    pub fn numbering(&self) -> Numbering {
        Numbering::new(self.layout, self.wall_nodes, self.ring_layers)
    }

    /// The bulk-array records of the current points and cells.
    pub fn bulk_arrays(&self) -> (BulkArray, BulkArray) {
        (
            BulkArray {
                file: "points.npy".to_string(),
                dtype: "<f8".to_string(),
                shape: vec![self.points.len(), 3],
                sha256: raw_f64_sha256(self.points.iter().flat_map(|p| [p.x, p.y, p.z])),
            },
            BulkArray {
                file: "cells.npy".to_string(),
                dtype: "<i8".to_string(),
                shape: vec![self.cells.len(), 8],
                sha256: raw_labels_sha256(self.cells.iter().flatten().copied()),
            },
        )
    }

    /// The canonical inventory hash (AR-8, NFR-2): case and spec identity, counts, layout, cells,
    /// patches and every coordinate rounded to `SEMANTIC_QUANTUM × chord_ref`. Solve telemetry and
    /// file names are not part of it.
    pub fn computed_semantic_sha256(&self) -> String {
        let mut digest = Sha256::new();
        digest.update(format!(
            "opengrid-row-mesh/{}\0{}\0{}\0",
            self.schema_version, self.case_semantic_sha256, self.spec_semantic_sha256
        ));
        let (c, l) = (&self.counts, &self.layout);
        feed_labels(
            &mut digest,
            "counts",
            [
                c.cells,
                c.points,
                c.spans,
                c.cells_2d,
                c.points_2d,
                l.n_s,
                l.n_e,
                l.n_in,
                l.n_out,
                l.n_lo,
                l.i_max,
                l.j_max,
                self.wall_nodes,
                self.ring_layers,
                self.blade_count as usize,
            ],
        );
        feed_labels(&mut digest, "cells", self.cells.iter().flatten().copied());
        for patch in &self.patches {
            digest.update(patch.name.as_bytes());
            digest.update([0]);
            digest.update(serde_json::to_vec(&patch.kind).expect("patch kinds serialize"));
            feed_labels(&mut digest, "faces", patch.faces.iter().flatten().copied());
        }
        digest.update(self.cell_zone.as_bytes());
        digest.update(b"\0points\0");
        let quantum = SEMANTIC_QUANTUM * self.chord_ref_m;
        for point in &self.points {
            for value in [point.x, point.y, point.z] {
                digest.update(((value / quantum).round() as i64).to_le_bytes());
            }
        }
        if let Some(gap) = &self.gap {
            let f = &gap.footprint;
            digest.update(match gap.end {
                GapEnd::Tip => b"\0gap\0tip\0".as_slice(),
                GapEnd::Hub => b"\0gap\0hub\0".as_slice(),
            });
            feed_labels(
                &mut digest,
                "footprint",
                [
                    gap.layers,
                    f.wall_nodes,
                    f.inner_layers,
                    f.local_nodes,
                    f.quads,
                ]
                .into_iter()
                .chain(f.corners)
                .chain(f.side_counts)
                .chain(f.core_blocks.iter().flatten().copied()),
            );
            for xi in &gap.fractions {
                digest.update(((xi / SEMANTIC_QUANTUM).round() as i64).to_le_bytes());
            }
        }
        hex::encode(digest.finalize())
    }

    /// Node levels hub to casing: the blade spans and the gap layers.
    pub fn levels(&self) -> usize {
        self.counts.spans + self.gap.as_ref().map_or(0, |gap| gap.layers)
    }

    /// The level of the blade's first span (the gap levels under a cantilevered root come first).
    pub fn blade_level_offset(&self) -> usize {
        match &self.gap {
            Some(gap) if gap.end == GapEnd::Hub => gap.layers,
            _ => 0,
        }
    }

    /// The level of point `p`; a footprint node's is its footprint level.
    pub fn point_level(&self, p: usize) -> usize {
        let n2 = self.counts.points_2d;
        let base = self.levels() * n2;
        match &self.gap {
            Some(gap) if p >= base => {
                let slot = (p - base) / gap.footprint.local_nodes;
                match gap.end {
                    GapEnd::Tip => self.counts.spans - 1 + slot,
                    GapEnd::Hub => slot,
                }
            }
            _ => p / n2,
        }
    }

    /// The span fraction of `level` (the blade end's on a gap level) and its gap fraction.
    pub fn level_fractions(&self, level: usize) -> (f64, Option<f64>) {
        let spans = self.counts.spans;
        match &self.gap {
            Some(gap) if gap.end == GapEnd::Tip && level >= spans => {
                (1.0, Some(gap.fractions[level - spans + 1]))
            }
            Some(gap) if gap.end == GapEnd::Hub && level < gap.layers => {
                (0.0, Some(gap.fractions[gap.layers - level]))
            }
            _ => (self.span_fractions[level - self.blade_level_offset()], None),
        }
    }

    /// The layer (between levels `layer` and `layer + 1`) and the site of `cell` in the layout's
    /// `numbering`.
    pub fn cell_location(&self, numbering: &Numbering, cell: usize) -> (usize, CellSite) {
        let nq = numbering.quads.len();
        let Some(gap) = &self.gap else {
            return (cell / nq, numbering.site(cell % nq));
        };
        let per = nq + gap.footprint.quads;
        let in_gap = |c: usize| {
            let r = c % per;
            let site = if r < nq {
                numbering.site(r)
            } else {
                gap.footprint.site(r - nq)
            };
            (c / per, site)
        };
        let blade_layers = self.counts.spans - 1;
        match gap.end {
            GapEnd::Tip if cell < blade_layers * nq => (cell / nq, numbering.site(cell % nq)),
            GapEnd::Tip => {
                let (layer, site) = in_gap(cell - blade_layers * nq);
                (blade_layers + layer, site)
            }
            GapEnd::Hub if cell < gap.layers * per => in_gap(cell),
            GapEnd::Hub => {
                let c = cell - gap.layers * per;
                (gap.layers + c / nq, numbering.site(c % nq))
            }
        }
    }

    /// Recompute the semantic hash and the bulk-array records.
    pub fn seal(&mut self) {
        let (points, cells) = self.bulk_arrays();
        let keep = |old: &BulkArray, new: BulkArray| BulkArray {
            file: if old.file.is_empty() {
                new.file.clone()
            } else {
                old.file.clone()
            },
            ..new
        };
        self.points_array = keep(&self.points_array, points);
        self.cells_array = keep(&self.cells_array, cells);
        self.semantic_sha256 = self.computed_semantic_sha256();
    }

    pub fn verify_semantic_hash(&self) -> bool {
        let (points, cells) = self.bulk_arrays();
        self.points_array.sha256 == points.sha256
            && self.cells_array.sha256 == cells.sha256
            && self.semantic_sha256 == self.computed_semantic_sha256()
    }

    /// Raw SHA-256 of the points' bits (per platform, NFR-2's byte hash).
    pub fn points_raw_sha256(&self) -> String {
        self.points_array.sha256.clone()
    }

    /// Largest `|R·x(periodic1) − x(periodic2)|` over every level.
    pub fn periodic_mismatch_m(&self) -> f64 {
        let numbering = self.numbering();
        let n2 = numbering.points;
        let angle = super::mesh::pitch_angle(self.blade_count);
        let mut worst: f64 = 0.0;
        for k in 0..self.levels() {
            for [a, b] in &numbering.periodic_pairs {
                let rotated = super::mesh::rotate_about_z(self.points[k * n2 + a], angle);
                worst = worst.max((rotated - self.points[k * n2 + b]).norm());
            }
        }
        worst
    }

    /// Signed volume of every hexahedron.
    pub fn volumes(&self) -> Vec<f64> {
        self.cells
            .iter()
            .map(|cell| super::mesh::hex_volume(&self.points, cell))
            .collect()
    }

    /// The `blocks` of the manifest as `(name, points, cells)`: the ring and the passage over every
    /// level, and the gap's footprint.
    pub fn regions(&self) -> Vec<(String, usize, usize)> {
        let levels = self.levels();
        let layers = levels.saturating_sub(1);
        let ring = self.wall_nodes * self.ring_layers;
        let mut regions = vec![
            ("ring".to_string(), ring * levels, ring * layers),
            (
                "passage".to_string(),
                (self.counts.points_2d - ring) * levels,
                (self.counts.cells_2d - ring) * layers,
            ),
        ];
        if let Some(gap) = &self.gap {
            regions.push((
                "footprint".to_string(),
                (gap.layers + 1) * gap.footprint.local_nodes,
                gap.layers * gap.footprint.quads,
            ));
        }
        regions
    }
}
