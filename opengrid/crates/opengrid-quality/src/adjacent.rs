//! In-plane adjacent-cell size ratio of a section mesh (order 040): the larger over the smaller
//! cell area across every internal and periodic edge. The ring's layer edges, across which the
//! wall-normal growth law sets the ratio, are reported apart from the bulk (ring tangential
//! neighbours, the passage array, block interfaces and hole corners). A reported target, not a
//! gate.

use std::collections::HashMap;

use opengrid_grid::{SectionMesh, StructuredBlock2};
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

/// Target of the bulk adjacent-cell area ratio (order 040; not a gate).
pub const BULK_ADJACENT_RATIO_TARGET: f64 = 3.0;

/// The worst face of one family: its ratio, the midpoint of the shared edge and the two cells
/// as `(block, i, j)` in their structured blocks.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct AdjacentFace {
    pub ratio: f64,
    pub location_m: [f64; 2],
    pub cells: [(String, usize, usize); 2],
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct AdjacentCellRatio {
    /// Worst bulk face; `None` without interior faces.
    pub bulk: Option<AdjacentFace>,
    pub bulk_target: f64,
    pub bulk_faces_above_target: usize,
    /// Worst face between two ring layers (governed by the growth law).
    pub wall_normal: Option<AdjacentFace>,
    pub faces: usize,
}

/// Unsigned area of a quad (block point order is counterclockwise in the passage blocks and
/// clockwise in the ring).
fn area(points: &[[f64; 2]], corners: [usize; 4]) -> f64 {
    let mut twice = 0.0;
    for k in 0..4 {
        let (p, q) = (points[corners[k]], points[corners[(k + 1) % 4]]);
        twice += p[0] * q[1] - p[1] * q[0];
    }
    0.5 * twice.abs()
}

struct Cells<'a> {
    block: &'a StructuredBlock2,
    areas: Vec<f64>,
}

impl Cells<'_> {
    fn label(&self, i: usize, j: usize) -> usize {
        self.block.point_labels[i * self.block.nj + j]
    }

    fn area(&self, i: usize, j: usize) -> f64 {
        self.areas[i * (self.block.nj - 1) + j]
    }
}

/// A cell as `(block index, i, j)`.
type Cell = (usize, usize, usize);

/// A face: its ratio, the shared edge's point labels and its two cells.
struct Face {
    ratio: f64,
    edge: [usize; 2],
    cells: [Cell; 2],
}

#[derive(Default)]
struct Worst {
    face: Option<Face>,
    above: usize,
}

impl Worst {
    fn add(&mut self, ratio: f64, edge: [usize; 2], cells: [Cell; 2]) {
        if ratio > BULK_ADJACENT_RATIO_TARGET {
            self.above += 1;
        }
        if self.face.as_ref().is_none_or(|face| ratio > face.ratio) {
            self.face = Some(Face { ratio, edge, cells });
        }
    }
}

/// The adjacent-cell area ratios of `section`, from its structured blocks: neighbours inside a
/// block by index, and across block interfaces, the ring's seam and the periodic line by shared
/// block-boundary edges.
pub fn adjacent_cell_ratio(section: &SectionMesh) -> AdjacentCellRatio {
    let points = &section.points;
    let blocks = section
        .blocks
        .iter()
        .map(|block| {
            let mut areas = Vec::with_capacity((block.ni - 1) * (block.nj - 1));
            for i in 0..block.ni - 1 {
                for j in 0..block.nj - 1 {
                    let at = |i: usize, j: usize| block.point_labels[i * block.nj + j];
                    areas.push(area(
                        points,
                        [at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)],
                    ));
                }
            }
            Cells { block, areas }
        })
        .collect::<Vec<_>>();
    let ratio = |a: f64, b: f64| a.max(b) / a.min(b);
    let (mut bulk, mut normal) = (Worst::default(), Worst::default());
    let mut faces = 0;
    // Block-boundary edges: (min, max) point labels → (block, i, j) of the cell inside.
    let mut boundary = HashMap::<(usize, usize), Cell>::new();
    let mut pairs = Vec::new();
    let mut boundary_edge =
        |a: usize, b: usize, cell: Cell| match boundary.remove(&(a.min(b), a.max(b))) {
            Some(other) => pairs.push(([a, b], other, cell)),
            None => {
                boundary.insert((a.min(b), a.max(b)), cell);
            }
        };
    for (index, cells) in blocks.iter().enumerate() {
        let (ni, nj) = (cells.block.ni - 1, cells.block.nj - 1);
        let ring = cells.block.name == "ring";
        for i in 0..ni {
            for j in 0..nj {
                let here = cells.area(i, j);
                if i + 1 < ni {
                    faces += 1;
                    let edge = [cells.label(i + 1, j), cells.label(i + 1, j + 1)];
                    bulk.add(
                        ratio(here, cells.area(i + 1, j)),
                        edge,
                        [(index, i, j), (index, i + 1, j)],
                    );
                }
                if j + 1 < nj {
                    faces += 1;
                    let edge = [cells.label(i, j + 1), cells.label(i + 1, j + 1)];
                    let worst = if ring { &mut normal } else { &mut bulk };
                    worst.add(
                        ratio(here, cells.area(i, j + 1)),
                        edge,
                        [(index, i, j), (index, i, j + 1)],
                    );
                }
            }
        }
        for i in 0..ni {
            boundary_edge(cells.label(i, 0), cells.label(i + 1, 0), (index, i, 0));
            boundary_edge(
                cells.label(i, nj),
                cells.label(i + 1, nj),
                (index, i, nj - 1),
            );
        }
        for j in 0..nj {
            boundary_edge(cells.label(0, j), cells.label(0, j + 1), (index, 0, j));
            boundary_edge(
                cells.label(ni, j),
                cells.label(ni, j + 1),
                (index, ni - 1, j),
            );
        }
    }
    // The periodic line: an edge of `periodic1` and its translated mate on `periodic2`.
    let mate = section
        .periodic_pairs
        .iter()
        .map(|[a, b]| (*a, *b))
        .collect::<HashMap<_, _>>();
    if let Some(low) = section.boundaries.get("periodic1") {
        for &[a, b] in low {
            let (Some(cell), Some(ma), Some(mb)) = (
                boundary.get(&(a.min(b), a.max(b))).copied(),
                mate.get(&a),
                mate.get(&b),
            ) else {
                continue;
            };
            if let Some(other) = boundary.get(&(*ma.min(mb), *ma.max(mb))).copied() {
                pairs.push(([a, b], cell, other));
            }
        }
    }
    for (edge, first, second) in pairs {
        faces += 1;
        let (a, b) = (
            blocks[first.0].area(first.1, first.2),
            blocks[second.0].area(second.1, second.2),
        );
        bulk.add(ratio(a, b), edge, [first, second]);
    }
    let face = |worst: &Worst| {
        worst.face.as_ref().map(|face| {
            let [a, b] = face.edge;
            AdjacentFace {
                ratio: face.ratio,
                location_m: [
                    0.5 * (points[a][0] + points[b][0]),
                    0.5 * (points[a][1] + points[b][1]),
                ],
                cells: face
                    .cells
                    .map(|(block, i, j)| (blocks[block].block.name.clone(), i, j)),
            }
        })
    };
    AdjacentCellRatio {
        bulk: face(&bulk),
        bulk_target: BULK_ADJACENT_RATIO_TARGET,
        bulk_faces_above_target: bulk.above,
        wall_normal: face(&normal),
        faces,
    }
}
