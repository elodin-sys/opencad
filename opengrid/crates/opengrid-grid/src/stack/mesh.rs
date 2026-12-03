//! The stacked hexahedral mesh (`algorithm-3d.md` §8): the layout's fixed 2-D numbering, the
//! spans mapped back to 3-D with the periodic side overwritten by the exact rotation, VTK
//! hexahedra between consecutive spans and the typed patches in their fixed order.

use std::collections::BTreeMap;
use std::f64::consts::PI;

use opengrid_geom::{Point3, sin_cos};
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use super::feasibility::CellSite;
use crate::conventional::{OhGrid, PassageLayout};
use crate::planar::Point;

/// OpenFOAM's relative `matchTolerance` of the cyclic pair.
pub const CYCLIC_MATCH_TOLERANCE: f64 = 1e-6;

/// The right-handed rotation about `+z` through the origin by `angle_rad`.
pub fn rotate_about_z(point: Point3, angle_rad: f64) -> Point3 {
    let axis = Point3::new(0.0, 0.0, 1.0);
    let axis = axis / axis.norm();
    let vector = point - Point3::ZERO;
    let (sine, cosine) = sin_cos(angle_rad);
    Point3::ZERO
        + vector * cosine
        + axis.cross(vector) * sine
        + axis * (axis.dot(vector) * (1.0 - cosine))
}

/// The pitch angle `2π / N`.
pub fn pitch_angle(blade_count: u32) -> f64 {
    2.0 * PI / blade_count as f64
}

/// The fixed 2-D numbering of one layout (as `assemble::section_mesh`): passage nodes `(i, j)`
/// i-major without the hole interior, then ring layers `l = 0..L−1` l-major with `k` inner (ring
/// layer `L` is the hole boundary); quads: ring cells l-major, then passage cells i-major.
#[derive(Debug, Clone, PartialEq)]
pub struct Numbering {
    pub layout: PassageLayout,
    pub wall_nodes: usize,
    pub layers: usize,
    /// Label of passage node `(i, j)` (`usize::MAX` inside the hole).
    label: Vec<usize>,
    ring_id: Vec<usize>,
    pub points: usize,
    pub quads: Vec<[usize; 4]>,
    /// `(i, j)` of each passage quad, `None` for ring quads.
    pub passage_cell: Vec<Option<(usize, usize)>>,
    /// `(k, l)` of each ring quad, `None` for passage quads.
    pub ring_cell: Vec<Option<(usize, usize)>>,
    /// Boundary edges oriented with the domain on their left.
    pub boundaries: BTreeMap<&'static str, Vec<[usize; 2]>>,
    /// `(row 0 node, row J node)` of every column.
    pub periodic_pairs: Vec<[usize; 2]>,
}

impl Numbering {
    pub fn new(layout: PassageLayout, wall_nodes: usize, layers: usize) -> Self {
        let (imax, jmax) = (layout.i_max, layout.j_max);
        let mut label = vec![usize::MAX; (imax + 1) * (jmax + 1)];
        let mut n = 0;
        for i in 0..=imax {
            for j in 0..=jmax {
                if !layout.in_hole_interior(i, j) {
                    label[layout.index(i, j)] = n;
                    n += 1;
                }
            }
        }
        let g = |i: usize, j: usize| label[layout.index(i, j)];
        let base = n;
        let mut ring_id = vec![0; wall_nodes * (layers + 1)];
        for k in 0..wall_nodes {
            for l in 0..layers {
                ring_id[k * (layers + 1) + l] = base + l * wall_nodes + k;
            }
        }
        for (i, j, k) in layout.hole_boundary() {
            ring_id[k * (layers + 1) + layers] = g(i, j);
        }
        let points = base + layers * wall_nodes;
        let r = |k: usize, l: usize| ring_id[(k % wall_nodes) * (layers + 1) + l];
        let mut quads = Vec::new();
        let mut ring_cell = Vec::new();
        let mut passage_cell = Vec::new();
        for l in 0..layers {
            for k in 0..wall_nodes {
                quads.push([r(k, l), r(k, l + 1), r(k + 1, l + 1), r(k + 1, l)]);
                ring_cell.push(Some((k, l)));
                passage_cell.push(None);
            }
        }
        for i in 0..imax {
            for j in 0..jmax {
                let hole = i >= layout.i_a && i < layout.i_b && j >= layout.j_a && j < layout.j_b;
                if hole {
                    continue;
                }
                quads.push([g(i, j), g(i + 1, j), g(i + 1, j + 1), g(i, j + 1)]);
                ring_cell.push(None);
                passage_cell.push(Some((i, j)));
            }
        }
        let mut boundaries = BTreeMap::new();
        boundaries.insert("inlet", (0..jmax).map(|j| [g(0, j + 1), g(0, j)]).collect());
        boundaries.insert(
            "outlet",
            (0..jmax).map(|j| [g(imax, j), g(imax, j + 1)]).collect(),
        );
        boundaries.insert(
            "blade",
            (0..wall_nodes).map(|k| [r(k + 1, 0), r(k, 0)]).collect(),
        );
        boundaries.insert(
            "periodic1",
            (0..imax).map(|i| [g(i, 0), g(i + 1, 0)]).collect(),
        );
        boundaries.insert(
            "periodic2",
            (0..imax).map(|i| [g(i + 1, jmax), g(i, jmax)]).collect(),
        );
        let periodic_pairs = (0..=imax).map(|i| [g(i, 0), g(i, jmax)]).collect();
        Self {
            layout,
            wall_nodes,
            layers,
            label,
            ring_id,
            points,
            quads,
            passage_cell,
            ring_cell,
            boundaries,
            periodic_pairs,
        }
    }

    /// Label of passage node `(i, j)`, `None` inside the hole.
    pub fn passage(&self, i: usize, j: usize) -> Option<usize> {
        let label = self.label[self.layout.index(i, j)];
        (label != usize::MAX).then_some(label)
    }

    /// Label of ring node `(k, l)`, `k` taken modulo the wall nodes.
    pub fn ring(&self, k: usize, l: usize) -> usize {
        self.ring_id[(k % self.wall_nodes) * (self.layers + 1) + l]
    }

    /// The site of quad `q`.
    pub fn site(&self, q: usize) -> CellSite {
        match (self.passage_cell[q], self.ring_cell[q]) {
            (Some((i, j)), _) => CellSite::Passage { i, j },
            (_, Some((k, l))) => CellSite::Ring { k, l },
            _ => unreachable!("every quad is a ring or a passage cell"),
        }
    }

    /// The planar points of one span's grid in this numbering.
    pub fn planar_points(&self, grid: &OhGrid) -> Vec<Point> {
        let lay = self.layout;
        let mut out = vec![[f64::NAN; 2]; self.points];
        for i in 0..=lay.i_max {
            for j in 0..=lay.j_max {
                if let Some(label) = self.passage(i, j) {
                    out[label] = grid.passage_final[lay.index(i, j)];
                }
            }
        }
        for k in 0..self.wall_nodes {
            for l in 0..self.layers {
                out[self.ring_id[k * (self.layers + 1) + l]] = grid.ring.at(k, l);
            }
        }
        out
    }
}

/// Signed hexahedron volume in VTK vertex order (the face-centre pyramid decomposition).
pub fn hex_volume(points: &[Point3], cell: &[usize; 8]) -> f64 {
    const FACES: [[usize; 4]; 6] = [
        [0, 3, 2, 1],
        [4, 5, 6, 7],
        [0, 1, 5, 4],
        [1, 2, 6, 5],
        [2, 3, 7, 6],
        [3, 0, 4, 7],
    ];
    let centre = cell
        .iter()
        .map(|point| points[*point])
        .fold(Point3::ZERO, |sum, point| sum + point)
        / 8.0;
    let mut volume = 0.0;
    for face in FACES {
        let face_points = face.map(|index| points[cell[index]]);
        let face_centre = face_points
            .into_iter()
            .fold(Point3::ZERO, |sum, point| sum + point)
            / 4.0;
        for edge in 0..4 {
            let first = face_points[edge];
            let second = face_points[(edge + 1) % 4];
            volume += (first - face_centre)
                .cross(second - face_centre)
                .dot(centre - face_centre)
                / 6.0;
        }
    }
    -volume
}

/// How a patch couples.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum PatchKind {
    Patch,
    Wall,
    /// One half of an ordered cyclic pair: rotating this half by `angle_rad` about `+z` through
    /// the origin gives `neighbour`, face for face.
    Cyclic {
        neighbour: String,
        angle_rad: f64,
        match_tolerance: f64,
    },
}

/// A boundary patch: its quads (any vertex order) in the mesh's point labels.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct StackPatch {
    pub name: String,
    pub kind: PatchKind,
    pub faces: Vec<[usize; 4]>,
}

/// Patch names of a row without a gap or endwall split, in their fixed order.
pub const PATCHES: [&str; 7] = [
    "inlet",
    "outlet",
    "blade",
    "hub",
    "shroud",
    "periodic1",
    "periodic2",
];

/// The stacked points `[k * n2 + p]` (span `k`, planar label `p`), each span mapped back from its
/// plane, every `periodic2` node overwritten by the exact rotation of its `periodic1` mate.
pub fn stack_points(
    numbering: &Numbering,
    spans: &[(&OhGrid, &super::stream::PlaneMap)],
    blade_count: u32,
) -> Vec<Point3> {
    let angle = pitch_angle(blade_count);
    let mut points = Vec::with_capacity(numbering.points * spans.len());
    for (grid, map) in spans {
        let planar = numbering.planar_points(grid);
        let start = points.len();
        points.extend(planar.iter().map(|q| map.inverse(*q)));
        for [a, b] in &numbering.periodic_pairs {
            points[start + b] = rotate_about_z(points[start + a], angle);
        }
    }
    points
}

/// VTK hexahedra between consecutive spans (positive: the planar quads reversed when the probe
/// cell of the first layer is negative) and the seven patches.
pub fn hexahedra(
    points: &[Point3],
    numbering: &Numbering,
    spans: usize,
    blade_count: u32,
) -> (Vec<[usize; 8]>, Vec<StackPatch>) {
    let n2 = numbering.points;
    let layers = spans - 1;
    let at = |k: usize, p: usize| k * n2 + p;
    let probe = numbering.quads[numbering.quads.len() / 2];
    let probe_cell = [
        at(0, probe[0]),
        at(0, probe[1]),
        at(0, probe[2]),
        at(0, probe[3]),
        at(1, probe[0]),
        at(1, probe[1]),
        at(1, probe[2]),
        at(1, probe[3]),
    ];
    let flip = hex_volume(points, &probe_cell) < 0.0;
    let orient = |q: [usize; 4]| {
        if flip { [q[0], q[3], q[2], q[1]] } else { q }
    };
    let mut cells = Vec::with_capacity(numbering.quads.len() * layers);
    for k in 0..layers {
        for q in &numbering.quads {
            let q = orient(*q);
            cells.push([
                at(k, q[0]),
                at(k, q[1]),
                at(k, q[2]),
                at(k, q[3]),
                at(k + 1, q[0]),
                at(k + 1, q[1]),
                at(k + 1, q[2]),
                at(k + 1, q[3]),
            ]);
        }
    }
    let side = |name: &str| -> Vec<[usize; 4]> {
        let mut out = Vec::new();
        for k in 0..layers {
            for [p, q] in &numbering.boundaries[name] {
                out.push([at(k, *p), at(k, *q), at(k + 1, *q), at(k + 1, *p)]);
            }
        }
        out
    };
    let layer = |k: usize| -> Vec<[usize; 4]> {
        numbering
            .quads
            .iter()
            .map(|q| [at(k, q[0]), at(k, q[1]), at(k, q[2]), at(k, q[3])])
            .collect()
    };
    let angle = pitch_angle(blade_count);
    let cyclic = |neighbour: &str, angle_rad: f64| PatchKind::Cyclic {
        neighbour: neighbour.to_string(),
        angle_rad,
        match_tolerance: CYCLIC_MATCH_TOLERANCE,
    };
    let patch = |name: &str, kind: PatchKind, faces: Vec<[usize; 4]>| StackPatch {
        name: name.to_string(),
        kind,
        faces,
    };
    let patches = vec![
        patch("inlet", PatchKind::Patch, side("inlet")),
        patch("outlet", PatchKind::Patch, side("outlet")),
        patch("blade", PatchKind::Wall, side("blade")),
        patch("hub", PatchKind::Wall, layer(0)),
        patch("shroud", PatchKind::Wall, layer(layers)),
        patch("periodic1", cyclic("periodic2", angle), side("periodic1")),
        patch("periodic2", cyclic("periodic1", -angle), side("periodic2")),
    ];
    (cells, patches)
}
