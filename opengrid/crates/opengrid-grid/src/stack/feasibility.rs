//! The 3-D `openfoam` feasibility of a stack (D32 in 3-D, ARCHITECTURE.md §5.3, §7.3): OpenFOAM's
//! `cellDeterminant` of planned cells extruded into prisms for the endwall and blade first layers
//! (before generation), and per spanwise layer of the solved spans' cells for in-plane slivers
//! under thick layers (before stacking: those slivers are cells of particular spans, which the
//! probe sections do not contain).

use opengrid_geom::Point3;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

/// OpenFOAM's `cellDeterminant` threshold.
pub const DETERMINANT_THRESHOLD: f64 = 1e-3;
/// Margin on the first-layer heights the prism bounds return.
pub const HEIGHT_MARGIN: f64 = 1.25;
/// Geometric bisection steps of a prism height on `[1e-12, sqrt(area)]`.
pub const HEIGHT_BISECTIONS: usize = 80;
/// 3-D determinant caps of an orthogonal square pancake: interior, wall-adjacent (ARCHITECTURE.md §5.3).
pub const CAP3_INTERIOR: f64 = 26.2;
pub const CAP3_WALL: f64 = 46.7;
/// Span offset of the section that sets the endwall cells' spanwise lines.
pub const ENDWALL_LINE_STEP: f64 = 1e-3;
/// First-layer rounds of the shear-aware bound.
pub const FIRST_LAYER_ROUNDS: usize = 3;

/// `cellDeterminant` of the hexahedron with bottom quad `base` and top quad `top` (vertices
/// above `base`'s), leaving out the bottom face when `skip_base`, the top face when `skip_top`
/// and the lateral face over base edge `e → e + 1` when `uncoupled[e]` (OpenFOAM counts coupled
/// faces only: a wall or an inlet/outlet patch face is not).
pub fn hex_determinant(
    base: [Point3; 4],
    top: [Point3; 4],
    skip_base: bool,
    skip_top: bool,
    uncoupled: [bool; 4],
) -> f64 {
    let area = |q: [Point3; 4]| (q[2] - q[0]).cross(q[3] - q[1]) * 0.5;
    let mut faces = [Point3::ZERO; 6];
    let mut count = 0;
    if !skip_top {
        faces[count] = area(top);
        count += 1;
    }
    if !skip_base {
        faces[count] = area([base[0], base[3], base[2], base[1]]);
        count += 1;
    }
    for e in 0..4 {
        if uncoupled[e] {
            continue;
        }
        let (a, b) = (base[e], base[(e + 1) % 4]);
        faces[count] = area([a, b, top[(e + 1) % 4], top[e]]);
        count += 1;
    }
    let faces = &faces[..count];
    let average = faces.iter().map(|s| s.norm()).sum::<f64>() / count as f64;
    let (mut xx, mut xy, mut xz, mut yy, mut yz, mut zz) = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
    for s in faces {
        let v = *s / average;
        xx += v.x * v.x;
        yy += v.y * v.y;
        zz += v.z * v.z;
        xy += v.x * v.y;
        xz += v.x * v.z;
        yz += v.y * v.z;
    }
    let det = xx * (yy * zz - yz * yz) - xy * (xy * zz - yz * xz) + xz * (xy * yz - yy * xz);
    det.abs() / 8.0
}

/// `cellDeterminant` of `base` extruded by `h` along each vertex's unit direction; the base face
/// is left out when `wall_adjacent`.
pub fn prism_determinant(
    base: [Point3; 4],
    dirs: [Point3; 4],
    h: f64,
    wall_adjacent: bool,
    uncoupled: [bool; 4],
) -> f64 {
    let top = [0, 1, 2, 3].map(|i| base[i] + dirs[i] * h);
    hex_determinant(base, top, wall_adjacent, false, uncoupled)
}

/// The smallest extrusion of `base` whose prism reaches the threshold (geometric bisection);
/// `None` when not even a prism `sqrt(area)` high does.
pub fn min_prism_height(
    base: [Point3; 4],
    dirs: [Point3; 4],
    wall_adjacent: bool,
    uncoupled: [bool; 4],
) -> Option<f64> {
    let area = ((base[2] - base[0]).cross(base[3] - base[1]) * 0.5).norm();
    let (mut lo, mut hi) = (1e-12_f64, area.sqrt().max(1e-12));
    if prism_determinant(base, dirs, hi, wall_adjacent, uncoupled) < DETERMINANT_THRESHOLD {
        return None;
    }
    for _ in 0..HEIGHT_BISECTIONS {
        let mid = (lo * hi).sqrt();
        if prism_determinant(base, dirs, mid, wall_adjacent, uncoupled) >= DETERMINANT_THRESHOLD {
            hi = mid;
        } else {
            lo = mid;
        }
    }
    Some(hi)
}

/// A planned cell extruded along its vertices' spanwise lines, with its uncoupled lateral faces.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PlannedPrism {
    pub base: [Point3; 4],
    pub dirs: [Point3; 4],
    pub uncoupled: [bool; 4],
}

/// The first layer a wall needs over `prisms`: `margin ×` the largest of the wall-adjacent minimum
/// height and the interior minimum height over `growth` (the second layer); the prism that sets it
/// and the count no height can pass.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FirstLayerBound {
    pub first_layer_m: f64,
    /// The smallest first layer every prism passes with (`first_layer_m / margin`).
    pub min_first_layer_m: f64,
    pub margin: f64,
    pub worst: usize,
    /// Centre of the base of the prism that sets the bound.
    pub worst_centre_m: Point3,
    pub impossible: usize,
}

pub fn first_layer_bound(prisms: &[PlannedPrism], growth: f64, margin: f64) -> FirstLayerBound {
    let mut worst = (0.0_f64, 0usize);
    let mut impossible = 0;
    for (index, prism) in prisms.iter().enumerate() {
        match (
            min_prism_height(prism.base, prism.dirs, true, prism.uncoupled),
            min_prism_height(prism.base, prism.dirs, false, prism.uncoupled),
        ) {
            (Some(wall), Some(interior)) => {
                let need = wall.max(interior / growth);
                if need > worst.0 {
                    worst = (need, index);
                }
            }
            _ => impossible += 1,
        }
    }
    FirstLayerBound {
        first_layer_m: margin * worst.0,
        min_first_layer_m: worst.0,
        margin,
        worst: worst.1,
        worst_centre_m: prisms.get(worst.1).map_or(Point3::ZERO, |prism| {
            prism.base.iter().fold(Point3::ZERO, |sum, q| sum + *q) / 4.0
        }),
        impossible,
    }
}

/// Where a cell of the stack is: `(i, j)` of a passage cell or `(k, l)` of a ring cell; over a
/// clearance gap, `(k, l)` of the butterfly's inner ring (`k` along the wall loop, `l` inward) or
/// cell `(a, b)` of core block `block` (`a` along its bottom side, `b` across), or the apex cell
/// of the nose block at wall node `k`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum CellSite {
    Passage { i: usize, j: usize },
    Ring { k: usize, l: usize },
    Inner { k: usize, l: usize },
    Core { block: usize, a: usize, b: usize },
    Nose { k: usize },
}

/// One hexahedron of the stack between spans `layer` and `layer + 1`: its planar quad at both spans
/// (the quad's own orientation) and the faces OpenFOAM does not couple.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct StackedCell {
    pub layer: usize,
    pub site: CellSite,
    pub base: [Point3; 4],
    pub top: [Point3; 4],
    /// The base face is the hub, the top face the shroud.
    pub skip_base: bool,
    pub skip_top: bool,
    /// Lateral faces over base edges: station faces of the first and last passage columns, the
    /// blade face of the first ring layer.
    pub uncoupled: [bool; 4],
}

impl StackedCell {
    pub fn determinant(&self) -> f64 {
        hex_determinant(
            self.base,
            self.top,
            self.skip_base,
            self.skip_top,
            self.uncoupled,
        )
    }

    /// The determinant with the spanwise extrusion scaled by `span`.
    fn scaled(&self, span: f64) -> f64 {
        let top = [0, 1, 2, 3].map(|v| self.base[v] + (self.top[v] - self.base[v]) * span);
        hex_determinant(
            self.base,
            top,
            self.skip_base,
            self.skip_top,
            self.uncoupled,
        )
    }

    /// The largest scale `s ≤ 1` of the spanwise extrusion at which the cell reaches `required`,
    /// when thinner layers are what it needs; `None` otherwise.
    pub fn passing_span_scale(&self, required: f64) -> Option<f64> {
        if self.scaled(0.5) <= self.scaled(1.0) {
            return None;
        }
        let mut lo = 0.5;
        while self.scaled(lo) < required {
            lo *= 0.5;
            if lo < 1e-3 {
                return None;
            }
        }
        let mut hi = 1.0;
        for _ in 0..HEIGHT_BISECTIONS {
            let mid = 0.5 * (lo + hi);
            if self.scaled(mid) >= required {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        Some(lo)
    }
}

/// The worst hexahedron of the per-layer sliver test.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SliverCell {
    pub cell: usize,
    pub layer: usize,
    pub site: CellSite,
    pub determinant: f64,
    /// Mean spanwise edge (m).
    pub layer_height_m: f64,
    /// Shortest edge of the base quad (m).
    pub shortest_edge_m: f64,
    /// The base quad's centre (m).
    pub centre_m: Point3,
}

/// The per-layer sliver test: OpenFOAM's `cellDeterminant` of every stacked hexahedron, its
/// in-plane cells against its spanwise layer (§11).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SliverReport {
    /// Determinant every cell must reach (threshold × margin).
    pub required_determinant: f64,
    pub cells_tested: usize,
    pub failed: usize,
    /// SHA-256 of the failed cells, numbered as `worst.cell` numbers them (the tested cells in
    /// stack order), ascending, each a little-endian u64.
    pub failed_sha256: String,
    pub worst: Option<SliverCell>,
    /// Layers with a failed cell.
    pub failed_layers: Vec<usize>,
    /// The failed cells, ascending (bulk evidence).
    #[serde(skip)]
    pub failed_cells: Vec<usize>,
}

/// Test `cells` (in stack order).
pub fn sliver_test(cells: &[StackedCell], required: f64) -> SliverReport {
    let mut report = SliverReport {
        required_determinant: required,
        cells_tested: cells.len(),
        failed: 0,
        failed_sha256: String::new(),
        worst: None,
        failed_layers: Vec::new(),
        failed_cells: Vec::new(),
    };
    let mut failed = Vec::new();
    for (index, cell) in cells.iter().enumerate() {
        let det = cell.determinant();
        if det < required {
            failed.push(index);
            if report.failed_layers.last() != Some(&cell.layer) {
                report.failed_layers.push(cell.layer);
            }
        }
        if report.worst.is_none_or(|w| det < w.determinant) {
            let height = (0..4)
                .map(|v| (cell.top[v] - cell.base[v]).norm())
                .sum::<f64>()
                / 4.0;
            let shortest = (0..4)
                .map(|e| (cell.base[(e + 1) % 4] - cell.base[e]).norm())
                .fold(f64::INFINITY, f64::min);
            report.worst = Some(SliverCell {
                cell: index,
                layer: cell.layer,
                site: cell.site,
                determinant: det,
                layer_height_m: height,
                shortest_edge_m: shortest,
                centre_m: cell.base.iter().fold(Point3::ZERO, |s, q| s + *q) / 4.0,
            });
        }
    }
    report.failed = failed.len();
    report.failed_sha256 = super::record::raw_labels_sha256(failed.iter().copied());
    report.failed_cells = failed;
    report
}

#[cfg(test)]
mod tests {
    use super::*;

    fn square(side: f64) -> [Point3; 4] {
        [
            Point3::new(0.0, 0.0, 0.0),
            Point3::new(side, 0.0, 0.0),
            Point3::new(side, side, 0.0),
            Point3::new(0.0, side, 0.0),
        ]
    }

    #[test]
    fn a_cube_has_determinant_one_and_a_pancake_follows_the_cap() {
        let up = [Point3::new(0.0, 0.0, 1.0); 4];
        let cube = prism_determinant(square(1.0), up, 1.0, false, [false; 4]);
        assert!((cube - 1.0).abs() < 1e-14, "{cube}");
        // A square pancake of aspect 26.2 sits at the interior threshold (ARCHITECTURE.md §5.3).
        let pancake = prism_determinant(square(CAP3_INTERIOR), up, 1.0, false, [false; 4]);
        assert!(
            (pancake / DETERMINANT_THRESHOLD - 1.0).abs() < 0.01,
            "{pancake}"
        );
        let wall = prism_determinant(square(CAP3_WALL), up, 1.0, true, [false; 4]);
        assert!((wall / DETERMINANT_THRESHOLD - 1.0).abs() < 0.01, "{wall}");
    }

    #[test]
    fn the_minimum_height_of_a_square_meets_the_orthogonal_cap() {
        let up = [Point3::new(0.0, 0.0, 1.0); 4];
        let h = min_prism_height(square(1.0), up, false, [false; 4]).expect("feasible");
        assert!((h * CAP3_INTERIOR - 1.0).abs() < 0.01, "{h}");
    }

    #[test]
    fn a_thin_plate_under_a_thick_layer_fails_and_a_thin_layer_passes() {
        // A 15 µm x 556 µm in-plane sliver with a 24.5° corner: a needle in 2-D, a sheared
        // pancake under a 0.416 mm spanwise layer.
        let shear = 24.5_f64.to_radians();
        let (a, b) = (15e-6, 556e-6);
        let base = [
            Point3::new(0.0, 0.0, 0.0),
            Point3::new(b, 0.0, 0.0),
            Point3::new(b + a / shear.tan(), a, 0.0),
            Point3::new(a / shear.tan(), a, 0.0),
        ];
        let up = [Point3::new(0.0, 0.0, 1.0); 4];
        let thick = prism_determinant(base, up, 416e-6, false, [false; 4]);
        let thin = prism_determinant(base, up, 60e-6, false, [false; 4]);
        assert!(
            thick < DETERMINANT_THRESHOLD && thin > DETERMINANT_THRESHOLD,
            "{thick} {thin}"
        );
    }
}
