//! The 2-D section mesh every writer, audit and binding consumes.

use std::collections::BTreeMap;

use opengrid_geom::SectionSelection;
use opengrid_topo::MeshSpec;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::conventional::{
    D32Check, HoleCorners, OhCounts, PassageLayout, SpacingLaw, WallDeviationReport,
};
use crate::elliptic::Termination;

/// The schema version of [`SectionMesh`].
pub const SECTION_MESH_SCHEMA_VERSION: u32 = 2;

/// Coordinates enter the semantic hash rounded to this fraction of the chord (AR-8: canonical
/// inventory at 1e-12 relative, so platform-specific last bits of the solve do not change it).
pub const SEMANTIC_QUANTUM: f64 = 1e-12;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct StructuredBlock2 {
    pub name: String,
    pub ni: usize,
    pub nj: usize,
    /// Global point labels in deterministic `(i, j)` order.
    pub point_labels: Vec<usize>,
}

/// The elliptic solve as recorded in the mesh and its manifest.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SmoothingTelemetry {
    pub termination: Termination,
    pub converged: bool,
    pub iterations: usize,
    pub untangle_steps: usize,
    pub backtracks: usize,
    pub feedback_updates: usize,
    /// `ω max|ΔX| / chord` of the last step.
    pub final_step: f64,
    pub initial_min_scj: f64,
    pub max_relative_residual: f64,
    pub factorizations: usize,
    pub refinement_sweeps: usize,
    /// SHA-256 of the step history as little-endian binary64 (byte-exact, per platform).
    pub residual_history_sha256: String,
}

/// Ring layer plan and throat check of the section.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct RingSummary {
    pub layers: usize,
    pub thickness_m: f64,
    pub outer_layer_m: f64,
    pub growth: f64,
    pub throat_cap_m: Option<f64>,
    pub ring_gap_m: f64,
    pub wall_gap_m: f64,
    pub clearance_m: f64,
}

/// A section mesh of the `OH` template: points, counterclockwise quads, the five structured
/// regions (`ring`, `inlet`, `lower`, `upper`, `outlet`), boundary edges oriented with the domain
/// on their left, and the translated periodic pairs.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SectionMesh {
    pub schema_version: u32,
    pub semantic_sha256: String,
    pub case_semantic_sha256: String,
    pub source: SectionSelection,
    pub spec_semantic_sha256: String,
    pub spec: MeshSpec,
    pub chord_m: f64,
    pub pitch_m: f64,
    pub inlet_m: f64,
    pub outlet_m: f64,
    pub extrusion_thickness_m: f64,
    pub law: SpacingLaw,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub wall_deviation: Option<WallDeviationReport>,
    pub d32: Option<D32Check>,
    pub corners: HoleCorners,
    pub ring: RingSummary,
    pub layout: PassageLayout,
    pub counts: OhCounts,
    pub points: Vec<[f64; 2]>,
    pub quads: Vec<[usize; 4]>,
    pub quad_blocks: Vec<usize>,
    pub blocks: Vec<StructuredBlock2>,
    /// Pairs of blocks that share an edge (`[ring, ring]` is the ring's seam at P1).
    pub block_interfaces: Vec<[usize; 2]>,
    pub boundaries: BTreeMap<String, Vec<[usize; 2]>>,
    pub periodic_pairs: Vec<[usize; 2]>,
    pub smoothing: SmoothingTelemetry,
}

/// SHA-256 of the spec's canonical JSON (object keys sorted).
pub fn spec_semantic_sha256(spec: &MeshSpec) -> String {
    fn canonical(value: serde_json::Value) -> serde_json::Value {
        match value {
            serde_json::Value::Object(map) => {
                let mut entries = map.into_iter().collect::<Vec<_>>();
                entries.sort_by(|left, right| left.0.cmp(&right.0));
                serde_json::Value::Object(
                    entries
                        .into_iter()
                        .map(|(key, value)| (key, canonical(value)))
                        .collect(),
                )
            }
            serde_json::Value::Array(values) => {
                serde_json::Value::Array(values.into_iter().map(canonical).collect())
            }
            other => other,
        }
    }
    let value = canonical(serde_json::to_value(spec).expect("MeshSpec serializes"));
    hex::encode(Sha256::digest(
        serde_json::to_vec(&value).expect("canonical spec serializes"),
    ))
}

fn feed_labels(digest: &mut Sha256, tag: &str, labels: impl IntoIterator<Item = usize>) {
    digest.update(tag.as_bytes());
    digest.update([0]);
    for label in labels {
        digest.update((label as u64).to_le_bytes());
    }
}

impl SectionMesh {
    /// The canonical inventory hash (AR-8, NFR-2): source and spec identity, counts, layout,
    /// regions, connectivity, boundaries and periodic pairs, and every coordinate rounded to
    /// `SEMANTIC_QUANTUM × chord`. Solver telemetry is not part of it.
    pub fn computed_semantic_sha256(&self) -> String {
        let mut digest = Sha256::new();
        digest.update(format!(
            "opengrid-section-mesh/{}\0{}\0{}\0",
            self.schema_version, self.case_semantic_sha256, self.spec_semantic_sha256
        ));
        let counts = &self.counts;
        let layout = &self.layout;
        feed_labels(
            &mut digest,
            "counts",
            [
                counts.wall_nodes,
                counts.ring_layers,
                counts.cells,
                counts.points,
                layout.n_s,
                layout.n_e,
                layout.n_in,
                layout.n_out,
                layout.n_lo,
                layout.i_max,
                layout.j_max,
            ],
        );
        for block in &self.blocks {
            feed_labels(&mut digest, &block.name, [block.ni, block.nj]);
            feed_labels(&mut digest, "labels", block.point_labels.iter().copied());
        }
        feed_labels(&mut digest, "quads", self.quads.iter().flatten().copied());
        feed_labels(&mut digest, "regions", self.quad_blocks.iter().copied());
        for (name, edges) in &self.boundaries {
            feed_labels(&mut digest, name, edges.iter().flatten().copied());
        }
        feed_labels(
            &mut digest,
            "periodic",
            self.periodic_pairs.iter().flatten().copied(),
        );
        digest.update(b"points\0");
        let quantum = SEMANTIC_QUANTUM * self.chord_m;
        for point in &self.points {
            for value in point {
                digest.update(((value / quantum).round() as i64).to_le_bytes());
            }
        }
        hex::encode(digest.finalize())
    }

    pub fn seal(&mut self) {
        self.semantic_sha256 = self.computed_semantic_sha256();
    }

    pub fn verify_semantic_hash(&self) -> bool {
        self.semantic_sha256 == self.computed_semantic_sha256()
    }

    /// Largest distance between a `periodic1` node moved by the pitch and its `periodic2` mate.
    pub fn periodic_mismatch_m(&self) -> f64 {
        self.periodic_pairs
            .iter()
            .map(|pair| {
                let lower = self.points[pair[0]];
                let upper = self.points[pair[1]];
                (upper[0] - lower[0]).hypot(upper[1] - lower[1] - self.pitch_m)
            })
            .fold(0.0, f64::max)
    }

    /// Name of the block that owns cell `cell`.
    pub fn block_of(&self, cell: usize) -> Option<&str> {
        self.quad_blocks
            .get(cell)
            .map(|block| self.blocks[*block].name.as_str())
    }
}
