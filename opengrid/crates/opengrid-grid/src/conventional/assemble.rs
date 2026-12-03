//! Global assembly of an `OH` grid into a [`SectionMesh`] (ARCHITECTURE.md §7.2).
//!
//! Points: passage nodes `H[i, j]` (i-major, `j = 0..=J`, hole interior skipped), then ring nodes
//! `R[k, l]` for `l = 0..L-1` (l-major, `k` inner); ring layer `L` is the hole boundary. Quads
//! (counterclockwise): ring cells l-major, then passage cells i-major. Regions: `ring`, `inlet`
//! (`i < iA`), `lower`, `upper`, `outlet` (`i >= iB`). Boundary edges keep the domain on their
//! left (the orientation SU2 checks): inlet column 0, outlet column `I`, blade ring layer 0,
//! `periodic1` row 0 and `periodic2` row `J`.

use std::collections::BTreeMap;

use opengrid_topo::MeshSpec;

use super::{OhGrid, ResolvedSection};
use crate::mesh::{
    RingSummary, SECTION_MESH_SCHEMA_VERSION, SectionMesh, SmoothingTelemetry, StructuredBlock2,
    spec_semantic_sha256,
};

/// Region names in block order.
pub const REGIONS: [&str; 5] = ["ring", "inlet", "lower", "upper", "outlet"];
const RING: usize = 0;
const INLET: usize = 1;
const LOWER: usize = 2;
const UPPER: usize = 3;
const OUTLET: usize = 4;

/// The sealed section mesh of `grid`, built from `resolved` under `spec`.
pub fn section_mesh(grid: &OhGrid, resolved: &ResolvedSection, spec: &MeshSpec) -> SectionMesh {
    let lay = grid.passage_initial.plan.layout;
    let (imax, jmax) = (lay.i_max, lay.j_max);
    let (ia, ib, ja, jb) = (lay.i_a, lay.i_b, lay.j_a, lay.j_b);
    let ring = &grid.ring;
    let (nw, layers) = (ring.nodes, ring.layers);

    let mut points = Vec::with_capacity(grid.counts.points);
    let mut label = vec![usize::MAX; (imax + 1) * (jmax + 1)];
    for i in 0..=imax {
        for j in 0..=jmax {
            if !lay.in_hole_interior(i, j) {
                label[lay.index(i, j)] = points.len();
                points.push(grid.passage_final[lay.index(i, j)]);
            }
        }
    }
    let g = |i: usize, j: usize| label[lay.index(i, j)];
    let base = points.len();
    for l in 0..layers {
        for k in 0..nw {
            points.push(ring.at(k, l));
        }
    }
    let mut ring_id = vec![0; nw * (layers + 1)];
    for k in 0..nw {
        for l in 0..layers {
            ring_id[k * (layers + 1) + l] = base + l * nw + k;
        }
    }
    for (i, j, k) in lay.hole_boundary() {
        ring_id[k * (layers + 1) + layers] = g(i, j);
    }
    let r = |k: usize, l: usize| ring_id[(k % nw) * (layers + 1) + l];

    let mut quads = Vec::with_capacity(grid.counts.cells);
    let mut quad_blocks = Vec::with_capacity(grid.counts.cells);
    for l in 0..layers {
        for k in 0..nw {
            quads.push([r(k, l), r(k, l + 1), r(k + 1, l + 1), r(k + 1, l)]);
            quad_blocks.push(RING);
        }
    }
    for i in 0..imax {
        for j in 0..jmax {
            let block = if i < ia {
                INLET
            } else if i >= ib {
                OUTLET
            } else if j < ja {
                LOWER
            } else if j >= jb {
                UPPER
            } else {
                continue;
            };
            quads.push([g(i, j), g(i + 1, j), g(i + 1, j + 1), g(i, j + 1)]);
            quad_blocks.push(block);
        }
    }

    let passage_block = |name: &str, i0: usize, i1: usize, j0: usize, j1: usize| {
        let mut point_labels = Vec::with_capacity((i1 - i0 + 1) * (j1 - j0 + 1));
        for i in i0..=i1 {
            for j in j0..=j1 {
                point_labels.push(g(i, j));
            }
        }
        StructuredBlock2 {
            name: name.to_string(),
            ni: i1 - i0 + 1,
            nj: j1 - j0 + 1,
            point_labels,
        }
    };
    let mut ring_labels = Vec::with_capacity((nw + 1) * (layers + 1));
    for k in 0..=nw {
        for l in 0..=layers {
            ring_labels.push(r(k, l));
        }
    }
    let blocks = vec![
        StructuredBlock2 {
            name: REGIONS[RING].to_string(),
            ni: nw + 1,
            nj: layers + 1,
            point_labels: ring_labels,
        },
        passage_block(REGIONS[INLET], 0, ia, 0, jmax),
        passage_block(REGIONS[LOWER], ia, ib, 0, ja),
        passage_block(REGIONS[UPPER], ia, ib, jb, jmax),
        passage_block(REGIONS[OUTLET], ib, imax, 0, jmax),
    ];
    let block_interfaces = vec![
        [RING, RING],
        [RING, INLET],
        [RING, LOWER],
        [RING, UPPER],
        [RING, OUTLET],
        [INLET, LOWER],
        [INLET, UPPER],
        [LOWER, OUTLET],
        [UPPER, OUTLET],
    ];

    let mut boundaries = BTreeMap::new();
    boundaries.insert(
        "inlet".to_string(),
        (0..jmax).map(|j| [g(0, j + 1), g(0, j)]).collect(),
    );
    boundaries.insert(
        "outlet".to_string(),
        (0..jmax).map(|j| [g(imax, j), g(imax, j + 1)]).collect(),
    );
    boundaries.insert(
        "blade".to_string(),
        (0..nw).map(|k| [r(k + 1, 0), r(k, 0)]).collect(),
    );
    boundaries.insert(
        "periodic1".to_string(),
        (0..imax).map(|i| [g(i, 0), g(i + 1, 0)]).collect(),
    );
    boundaries.insert(
        "periodic2".to_string(),
        (0..imax).map(|i| [g(i + 1, jmax), g(i, jmax)]).collect(),
    );
    let periodic_pairs = (0..=imax).map(|i| [g(i, 0), g(i, jmax)]).collect();

    let report = &grid.solve;
    let mut mesh = SectionMesh {
        schema_version: SECTION_MESH_SCHEMA_VERSION,
        semantic_sha256: String::new(),
        case_semantic_sha256: resolved.selection.source_semantic_sha256.clone(),
        source: resolved.selection.clone(),
        spec_semantic_sha256: spec_semantic_sha256(spec),
        spec: spec.clone(),
        chord_m: grid.law.chord_m,
        pitch_m: resolved.section.pitch_m,
        inlet_m: resolved.section.inlet_m,
        outlet_m: resolved.section.outlet_m,
        extrusion_thickness_m: resolved.extrusion_thickness_m,
        law: grid.law,
        wall_deviation: grid.wall_deviation,
        d32: grid.d32,
        corners: grid.corners,
        ring: RingSummary {
            layers,
            thickness_m: grid.ring_plan.thickness_m,
            outer_layer_m: grid.ring_plan.outer_layer_m,
            growth: grid.ring_plan.growth,
            throat_cap_m: grid.ring_plan.throat_cap_m,
            ring_gap_m: grid.throat.ring_gap_m,
            wall_gap_m: grid.throat.wall_gap_m,
            clearance_m: grid.throat.clearance_m,
        },
        layout: lay,
        counts: grid.counts,
        points,
        quads,
        quad_blocks,
        blocks,
        block_interfaces,
        boundaries,
        periodic_pairs,
        smoothing: SmoothingTelemetry {
            termination: report.termination,
            converged: report.termination == crate::elliptic::Termination::Converged,
            iterations: report.iterations,
            untangle_steps: report.untangle_steps,
            backtracks: report.backtracks,
            feedback_updates: report.feedback_updates,
            final_step: report.step_history.last().copied().unwrap_or(0.0),
            initial_min_scj: report.initial_min_scj,
            max_relative_residual: report.max_relative_residual,
            factorizations: report.factorizations,
            refinement_sweeps: report.refinement_sweeps,
            residual_history_sha256: report.history_sha256.clone(),
        },
    };
    mesh.seal();
    mesh
}
