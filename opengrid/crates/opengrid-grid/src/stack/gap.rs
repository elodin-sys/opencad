//! Tip and hub clearance gaps of a stacked `OH` row: clearance construction v5 (D52, D54 and D64;
//! ARCHITECTURE.md §7.4).
//!
//! The gap continues the row's passage array and O-ring through the gap layers: every gap level
//! repeats the blade-end span's planar nodes at the radius of its gap surface (`r = tip(z) + ξ g`
//! over a tip, `r = root(z) − ξ g` under a cantilevered root), every `periodic2` node re-rotated
//! from its mate so the periodics stay exact. The blade footprint over the tip (under the root) is a
//! butterfly ([`butterfly`]): an inner O-ring of `L_f` layers whose columns leave the wall along
//! the outer ring's first-layer direction, fanned beside sharp convex wall nodes, inside it a
//! structured core with corners at count shoulders, diagonal corner columns, end sides at the
//! wall's arclength share, and a two-way wedge strip along the core's medial axis absorbing unequal
//! sides. Under `su2` the inner ring's first layer is [`NEAR_EDGE_FIRST`] × the outer ring's and the
//! ends without a wall corner span a physical arclength ([`InnerRing::NEAR_EDGE`]). Every cell is a
//! hexahedron. The butterfly is planar, so [`plan`] builds it once on the blade-end span before any
//! 3-D coordinate, with the gap layers of the D30 law, and records its near-edge screen
//! ([`NearEdge`]); under `openfoam` it first chooses the footprint's inner ring by its planned gap
//! prisms and planar weight ([`FootprintChoice`]). [`assemble`] stacks the gap onto the built
//! spans. The endwall split and the hub-leak strip ([`split_endwall`], [`leak_strip`]) take their
//! axial positions from the spec.

use std::collections::{BTreeMap, BTreeSet};
use std::time::Instant;

use opengrid_geom::{Clearance, Point3, sin_cos};
use opengrid_topo::QualityProfile;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use super::feasibility::{
    CellSite, DETERMINANT_THRESHOLD, HEIGHT_MARGIN, SliverReport, StackedCell, hex_determinant,
    min_prism_height, sliver_test,
};
use super::mesh::{
    CYCLIC_MATCH_TOLERANCE, Numbering, PatchKind, StackPatch, hex_volume, pitch_angle,
    rotate_about_z,
};
use super::stream::{PlaneMap, RowFrame, SpanSection};
use super::{FoldedSolve, StackError, at_span, c2_at, unfolded};
use crate::conventional::{
    C2State, HoleCorners, OhGrid, OhParams, OhPlan, Ring, RingStage, SpacingLaw, WallNodes,
    WallStage, Warm, initial_grid, plan_counts_with, plan_ring_with, plan_wall_with,
    solve_grid_warm,
};
use crate::elliptic::{EllipticOptions, NodeKind, StructuredGrid, Termination, solve};
use crate::planar::{Point, add, cross, dot, norm, point_segment_distance, scale, sub, unit};
use crate::spacing_law::{icount, seg_count, seg_nodes};

use super::layout::RowLayout;

/// Inset of the core boundary of the graded footprint (`su2`, and the graded `openfoam`
/// candidates): each side node moves this fraction of its distance to the opposite side inward
/// (§2.3).
pub const INSET_SU2: f64 = 0.3;
/// The inset of the chunky footprint, whose single inner layer stays chunky under thick gap
/// layers (the last `openfoam` candidate, v4 §4).
pub const INSET_OPENFOAM: f64 = 0.15;
/// Smallest core end width in wall intervals (§2.1); under `su2` an end without a wall corner also
/// spans this many of the spec's LE/TE wall intervals at factor 1 (v5 §3).
pub const MIN_END_WIDTH: usize = 4;
/// Wall turning (degrees) above which a wall node is a sharp corner (§2.1, §2.4).
pub const SHARP_CORNER_DEG: f64 = 30.0;
/// A square edge (§2.1, order 067 E4): a landmark on a wall corner turning at least
/// `SQUARE_CORNER_DEG`, joined by a straight run (every node between turning less than
/// `STRAIGHT_RUN_DEG`) of at most `SQUARE_FACE_SHARE` of the loop to another such corner.
pub const SQUARE_CORNER_DEG: f64 = 60.0;
pub const STRAIGHT_RUN_DEG: f64 = 1.0;
pub const SQUARE_FACE_SHARE: f64 = 0.15;
/// Sharp wall corners within this many nodes beyond a shoulder join the end (§2.1).
pub const ABSORB_NODES: usize = 4;
/// Diagonal corner columns (§2.4): the shift as a fraction of the corner's inset depth, and the
/// ramp length in units of that depth over the wall spacing.
pub const DIAGONAL_SHIFT: f64 = 0.25;
pub const DIAGONAL_RAMP: f64 = 3.0;
/// Inner-ring relaxation (§2.6): cells at or below this planar scaled Jacobian are folded, and the
/// relaxation stops after this many sweeps.
pub const RELAX_SCJ: f64 = 0.02;
pub const RELAX_SWEEPS: usize = 200;
/// Largest even wedge in long-side intervals (§2.7); odd wedges reach one more (v4 §2.1).
pub const WEDGE_UNIT: usize = 4;
/// [1 2 1]/4 smoothing passes of the core's medial polyline, its ends fixed (v4 §1).
pub const MEDIAL_PASSES: usize = 20;
/// Cost of one wedge in the strip plan, in squared mean long-side intervals of the normalized
/// stations (v4 §2.1); odd wedges cost the same.
pub const WEDGE_COST: f64 = 2.0;
/// A sharp-node fan reaches this many times the node's column lean along its side (v4 §3).
pub const FAN_REACH: f64 = 3.0;
/// Fixed-point passes of a block's arclength-blended TFI parameters (§2.7).
pub const TFI_PASSES: usize = 8;
/// A block's guarded Laplace sweeps, reverted and stopped when the worst scaled Jacobian falls
/// below `min(before, BLOCK_SCJ_FLOOR)` (§2.7).
pub const BLOCK_SWEEPS: usize = 30;
pub const BLOCK_SCJ_FLOOR: f64 = 0.05;
/// A block's D33 Winslow solve (boundary fixed, no feedback), kept when its worst scaled Jacobian
/// is larger (§2.7).
pub const BLOCK_WINSLOW_STEPS: usize = 300;
pub const BLOCK_WINSLOW_TOLERANCE: f64 = 1e-9;
pub const BLOCK_WINSLOW_UNTANGLE: usize = 300;
pub const BLOCK_WINSLOW_HALVINGS: usize = 12;
/// Edge-mean Laplace sweeps of the whole core, the best state kept (§2.7).
pub const CORE_SWEEPS: usize = 300;
/// Fewest gap layers (§3).
pub const MIN_GAP_LAYERS: usize = 2;
/// The nose block (order 097): an end whose apex is a single wall node with a wedge (π − turning)
/// narrower than `NOSE_WEDGE_DEG` degrees takes one apex cell across the tip; its far corner starts
/// on the apex bisector at `NOSE_REACH` × the depth of the apex's neighbours.
pub const NOSE_WEDGE_DEG: f64 = 30.0;
pub const NOSE_REACH: f64 = 1.4;
/// The nose's pattern search: local nodes within `NOSE_RADIUS` end arclengths of the apex move by
/// steps from `NOSE_STEP` × the end arclength, halved `NOSE_HALVINGS` times, in at most
/// `NOSE_SWEEPS` sweeps; a cell whose shortest edge falls below `NOSE_EDGE_FLOOR` × its starting
/// shortest edge, or whose planar scaled Jacobian falls below `NOSE_SCJ_FLOOR` (its starting one
/// when lower), counts as collapsed. Boundary-layer cells are thin, so the edge floor is relative.
pub const NOSE_RADIUS: f64 = 2.0;
pub const NOSE_STEP: f64 = 0.02;
pub const NOSE_HALVINGS: usize = 6;
pub const NOSE_SWEEPS: usize = 200;
pub const NOSE_EDGE_FLOOR: f64 = 0.25;
pub const NOSE_SCJ_FLOOR: f64 = 0.1;
/// The hub-leak band starts one gap wide and widens upstream by this fraction of the gap (§4).
pub const LEAK_WIDENING: f64 = 0.25;

/// Which end of the blade clears its endwall.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum GapEnd {
    Tip,
    Hub,
}

impl GapEnd {
    /// The end and the gap of a declared clearance.
    pub fn of(clearance: &Clearance) -> Option<(Self, f64)> {
        match *clearance {
            Clearance::Tip { gap_m } => Some((Self::Tip, gap_m)),
            Clearance::Hub { gap_m } => Some((Self::Hub, gap_m)),
            Clearance::None => None,
        }
    }

    /// Span fraction of the blade-end surface.
    pub fn eta(self) -> f64 {
        match self {
            Self::Tip => 1.0,
            Self::Hub => 0.0,
        }
    }

    /// The footprint's wall patch at the blade end.
    pub fn patch(self) -> &'static str {
        match self {
            Self::Tip => "blade_tip",
            Self::Hub => "blade_root",
        }
    }
}

/// The gap's fractions `ξ` (0 at the blade end, 1 at the endwall) by the D30 law: first spacings
/// `h_blade_end` and `h_wall`, the row's growth and the span cap, at least [`MIN_GAP_LAYERS`]; two
/// uniform layers when the two first spacings fill the gap (§3).
pub fn gap_fractions(gap_m: f64, h_blade_end: f64, h_wall: f64, growth: f64, cap: f64) -> Vec<f64> {
    if h_blade_end + h_wall >= gap_m {
        let n = MIN_GAP_LAYERS;
        return (0..=n).map(|k| k as f64 / n as f64).collect();
    }
    let n = icount(seg_count(
        gap_m,
        Some(h_blade_end),
        Some(h_wall),
        growth,
        cap,
    ))
    .max(MIN_GAP_LAYERS);
    let mut xi = seg_nodes(gap_m, n, Some(h_blade_end), Some(h_wall), growth, cap);
    xi[0] = 0.0;
    *xi.last_mut().expect("seg_nodes has both ends") = 1.0;
    xi
}

/// What the butterfly reads of the blade-end section: the wall loop (ring layer 0), the outer
/// ring's first layer (layer 1), each wall node's loop arclength and the hole corners' edge
/// extents.
#[derive(Debug, Clone, PartialEq)]
pub struct BladeEnd {
    pub wall: Vec<Point>,
    pub first_layer: Vec<Point>,
    /// Arclength of each wall node along the loop (`WallNodes::s_m`).
    pub s_m: Vec<f64>,
    pub length_m: f64,
    /// `[te_lo, te_up, le_lo, le_up]` (`HoleCorners::extents_m`).
    pub extents_m: [f64; 4],
    pub ring_layers: usize,
}

impl BladeEnd {
    /// The blade end of a planned section (its wall and ring stages).
    pub fn of(wall: &WallStage, ring: &RingStage) -> Self {
        Self::new(&ring.ring, &wall.wall_nodes, &wall.corners)
    }

    /// The blade end of a solved section.
    pub fn of_grid(grid: &OhGrid) -> Self {
        Self::new(&grid.ring, &grid.wall_nodes, &grid.corners)
    }

    fn new(ring: &Ring, wall_nodes: &WallNodes, corners: &HoleCorners) -> Self {
        Self {
            wall: (0..ring.nodes).map(|k| ring.at(k, 0)).collect(),
            first_layer: (0..ring.nodes).map(|k| ring.at(k, 1)).collect(),
            s_m: wall_nodes.s_m.clone(),
            length_m: wall_nodes.length_m,
            extents_m: corners.extents_m,
            ring_layers: ring.layers,
        }
    }
}

/// Why a footprint cannot be closed by the wedge strip; such a footprint is refused.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "reason", rename_all = "snake_case")]
pub enum FootprintReason {
    /// An odd wall loop has no paired sides.
    OddWallLoop,
    /// Widening the narrower end to the wider one's count left the corners out of order.
    UnequalEnds { corners: [usize; 4] },
    /// A core shorter than two intervals or with no end width.
    CoreTooSmall { length: usize, width: usize },
    /// No path of blocks and admissible wedges joins the strip's LE end to its TE end.
    NoStrip {
        short_side: usize,
        long_side: usize,
        end_width: usize,
    },
}

/// The refusal of a footprint the wedge strip cannot close: the blade end, its span fraction, the
/// wall nodes and the reason.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FootprintRefusal {
    pub end: GapEnd,
    pub eta: f64,
    pub wall_nodes: usize,
    pub reason: FootprintReason,
}

impl std::fmt::Display for FootprintRefusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "footprint: the {} footprint at η {} ({} wall nodes) cannot be closed by the wedge \
             strip: ",
            self.end.patch(),
            self.eta,
            self.wall_nodes
        )?;
        match &self.reason {
            FootprintReason::OddWallLoop => write!(f, "the wall loop has an odd node count"),
            FootprintReason::UnequalEnds { corners } => write!(
                f,
                "equalizing the LE and TE end widths leaves the corners {corners:?} out of order"
            ),
            FootprintReason::CoreTooSmall { length, width } => {
                write!(f, "the core is {length} × {width} intervals")
            }
            FootprintReason::NoStrip {
                short_side,
                long_side,
                end_width,
            } => write!(
                f,
                "no path of blocks and wedges joins sides of {short_side} and {long_side} \
                 intervals at end width {end_width}"
            ),
        }
    }
}

/// A footprint node: a wall-loop node (ring node `(k, 0)` of the same level) or a local node.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub enum FpNode {
    Wall(usize),
    Local(usize),
}

/// The inner ring's first layer under `su2` as a multiple of the outer ring's first layer at the
/// same wall node: the D42 target at the wall line, where the two first cells share the wall
/// interval (v5 §2).
pub const NEAR_EDGE_FIRST: f64 = 3.0;

/// The inner ring of a footprint: the core boundary's inset fraction, the inner-layer count, the
/// first layer and the ends' smallest arclength.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct InnerRing {
    /// Each side node's inset, as a fraction of its distance to the opposite side (§2.3).
    pub inset: f64,
    /// Inner layers; `None`: the graded law from the median inset, the median first layer and the
    /// growth (§2.6).
    pub layers: Option<usize>,
    /// The inner first layer as a multiple of the outer ring's first layer at the same wall node
    /// (1: mirrored across the wall line); the graded law reads the same multiple (v5 §2).
    pub first_factor: f64,
    /// The smallest wall arclength (m) of an end without a wall corner (v5 §3); `None`: the
    /// [`MIN_END_WIDTH`] intervals only.
    pub end_arc_m: Option<f64>,
    /// The side the narrower end widens on (§2.2).
    pub ends: EqualEnds,
}

/// The side the narrower end of a footprint widens on, one node at a time, until both ends are
/// equal (§2.2).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum EqualEnds {
    /// About its landmarks, on the side with the shorter wall arclength beyond them, so a round
    /// edge's end stays centred (E1, D73).
    #[default]
    Balanced,
    /// On the side chosen by the parity of the difference and then by the longer core side (the
    /// parity-ends fallback); a row whose balanced ends part from these and whose audit fails
    /// is rebuilt with them (`opengrid_quality::row::retry_parity_ends`).
    Parity,
}

impl InnerRing {
    /// The graded footprint with the law's layer count and the mirrored first layer: the basis of
    /// the `openfoam` candidates (v4 §4).
    pub const GRADED: Self = Self {
        inset: INSET_SU2,
        layers: None,
        first_factor: 1.0,
        end_arc_m: None,
        ends: EqualEnds::Balanced,
    };
    /// The chunky footprint: one inner layer at the thinner inset (v3's `openfoam` footprint).
    pub const CHUNKY: Self = Self {
        inset: INSET_OPENFOAM,
        layers: Some(1),
        first_factor: 1.0,
        end_arc_m: None,
        ends: EqualEnds::Balanced,
    };
    /// The `su2` near-edge footprint (v5 §2): the first layer [`NEAR_EDGE_FIRST`] × the outer one
    /// and the law's count from it; [`plan`] sets the ends' arclength from the row's law.
    pub const NEAR_EDGE: Self = Self {
        inset: INSET_SU2,
        layers: None,
        first_factor: NEAR_EDGE_FIRST,
        end_arc_m: None,
        ends: EqualEnds::Balanced,
    };
}

/// The butterfly over one blade-end section, in its plane.
#[derive(Debug, Clone, PartialEq)]
pub struct Butterfly {
    /// The wall loop it was built on.
    pub wall: Vec<Point>,
    pub inset: f64,
    pub inner_layers: usize,
    /// Core corners `c0` (lower, LE end), `c1` (lower, TE end), `c2` (upper, TE end), `c3` (upper,
    /// LE end) as wall-node indices, and the count shoulders they started from.
    pub corners: [usize; 4],
    pub shoulders: [usize; 4],
    /// Wall nodes whose neighbours' columns the sharp-node fan turned (v4 §3).
    pub fan_nodes: usize,
    /// Wall intervals of the bottom, the TE end, the top and the LE end between the corners.
    pub side_counts: [usize; 4],
    /// Core end width `w` and length `A` (intervals).
    pub end_width: usize,
    pub core_length: usize,
    /// The strip's wedges, those with their base on the short side, and the odd ones (v4 §2).
    pub wedges: usize,
    pub reverse_wedges: usize,
    pub odd_wedges: usize,
    /// Cells `a × b` of every core block in emission order (a wedge is three blocks).
    pub core_blocks: Vec<[usize; 2]>,
    /// Inner-ring cells still folded after the relaxation, and the sweeps it took.
    pub relaxed: [usize; 2],
    /// Local nodes: inner-ring layers `1..=L_f` (`(l − 1) n_w + k`), then the core interior.
    pub local: Vec<Point>,
    /// Counterclockwise quads: inner ring (`l`-major), then the core blocks LE to TE.
    pub quads: Vec<[FpNode; 4]>,
    pub sites: Vec<CellSite>,
    pub inner_first_layer_m: [f64; 2],
    pub inner_growth_max: f64,
    pub min_scj_inner: f64,
    pub min_scj_core: f64,
    pub nonpositive: usize,
    /// The rule that equalized the ends, and whether the other one gives other corners.
    pub ends: EqualEnds,
    pub parity_ends_differ: bool,
    /// The nose blocks (order 097), their apex cells after the core blocks.
    pub noses: Vec<NoseRecord>,
}

impl Butterfly {
    /// Planar position of a footprint node.
    pub fn at(&self, node: FpNode) -> Point {
        match node {
            FpNode::Wall(k) => self.wall[k],
            FpNode::Local(i) => self.local[i],
        }
    }

    /// The butterfly's record (its counts and quality, without coordinates).
    pub fn record(&self) -> FootprintRecord {
        FootprintRecord {
            wall_nodes: self.wall.len(),
            inset: self.inset,
            inner_layers: self.inner_layers,
            corners: self.corners,
            shoulders: self.shoulders,
            fan_nodes: self.fan_nodes,
            side_counts: self.side_counts,
            end_width: self.end_width,
            core_length: self.core_length,
            wedges: self.wedges,
            reverse_wedges: self.reverse_wedges,
            odd_wedges: self.odd_wedges,
            core_blocks: self.core_blocks.clone(),
            local_nodes: self.local.len(),
            quads: self.quads.len(),
            relaxed: self.relaxed,
            inner_first_layer_m: self.inner_first_layer_m,
            inner_growth_max: self.inner_growth_max,
            min_scj_inner: self.min_scj_inner,
            min_scj_core: self.min_scj_core,
            nonpositive: self.nonpositive,
            ends: self.ends,
            parity_ends_differ: self.parity_ends_differ,
            noses: self.noses.clone(),
        }
    }
}

/// The recorded butterfly: corners, counts, the core blocks and the planar quality. The footprint
/// quads are the inner ring (`l`-major over `inner_layers × wall_nodes`) followed by the core
/// blocks, each `a`-major over its `a × b` cells, and the nose blocks' apex cells, so
/// [`FootprintRecord::site`] recovers every quad's site.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FootprintRecord {
    pub wall_nodes: usize,
    pub inset: f64,
    pub inner_layers: usize,
    pub corners: [usize; 4],
    pub shoulders: [usize; 4],
    pub fan_nodes: usize,
    pub side_counts: [usize; 4],
    pub end_width: usize,
    pub core_length: usize,
    pub wedges: usize,
    pub reverse_wedges: usize,
    pub odd_wedges: usize,
    pub core_blocks: Vec<[usize; 2]>,
    pub local_nodes: usize,
    pub quads: usize,
    pub relaxed: [usize; 2],
    pub inner_first_layer_m: [f64; 2],
    pub inner_growth_max: f64,
    pub min_scj_inner: f64,
    pub min_scj_core: f64,
    pub nonpositive: usize,
    /// The rule that equalized the ends (§2.2), and whether the other one gives other corners.
    #[serde(default)]
    pub ends: EqualEnds,
    #[serde(default)]
    pub parity_ends_differ: bool,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub noses: Vec<NoseRecord>,
}

impl FootprintRecord {
    /// The site of footprint quad `q`.
    pub fn site(&self, q: usize) -> CellSite {
        let inner = self.inner_layers * self.wall_nodes;
        if q < inner {
            return CellSite::Inner {
                k: q % self.wall_nodes,
                l: q / self.wall_nodes,
            };
        }
        let mut rest = q - inner;
        for (block, [a, b]) in self.core_blocks.iter().enumerate() {
            if rest < a * b {
                return CellSite::Core {
                    block,
                    a: rest / b,
                    b: rest % b,
                };
            }
            rest -= a * b;
        }
        if let Some(nose) = self.noses.get(rest) {
            return CellSite::Nose { k: nose.apex };
        }
        unreachable!(
            "footprint quad {q} beyond the record's {} quads",
            self.quads
        )
    }
}

fn md(x: isize, n: usize) -> usize {
    x.rem_euclid(n as isize) as usize
}

fn quad_area(p: [Point; 4]) -> f64 {
    let mut twice = 0.0;
    for k in 0..4 {
        twice += cross(p[k], p[(k + 1) % 4]);
    }
    0.5 * twice
}

fn quad_scj(p: [Point; 4]) -> f64 {
    let mut worst = f64::INFINITY;
    for v in 0..4 {
        let (q, next, prev) = (p[v], p[(v + 1) % 4], p[(v + 3) % 4]);
        let (a, b) = (sub(next, q), sub(prev, q));
        worst = worst.min(cross(a, b) / (norm(a) * norm(b)).max(1e-300));
    }
    worst
}

/// Geometric offsets `0 = e_0 < … < e_L = total` (as fractions) with first layer at most `first`
/// and growth ≥ 1, the growth solved by bisection; uniform when `first × L` covers the total or
/// the column is a single layer.
fn column_fractions(total: f64, first: f64, layers: usize) -> (Vec<f64>, f64, f64) {
    let first = first.min(total / layers as f64);
    if layers == 1 || first * layers as f64 >= total * (1.0 - 1e-12) {
        let f: Vec<f64> = (0..=layers).map(|l| l as f64 / layers as f64).collect();
        return (f, total / layers as f64, 1.0);
    }
    let sum = |g: f64| {
        if (g - 1.0).abs() < 1e-12 {
            first * layers as f64
        } else {
            first * (g.powi(layers as i32) - 1.0) / (g - 1.0)
        }
    };
    let (mut lo, mut hi) = (1.0_f64, 2.0_f64);
    while sum(hi) < total {
        hi *= 1.5;
    }
    for _ in 0..200 {
        let mid = 0.5 * (lo + hi);
        if sum(mid) < total {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    let g = 0.5 * (lo + hi);
    let mut e = vec![0.0; layers + 1];
    let mut h = first;
    for l in 1..=layers {
        e[l] = e[l - 1] + h;
        h *= g;
    }
    let last = e[layers];
    (e.iter().map(|v| v / last).collect(), first, g)
}

/// The nearest point of the polyline `poly` to `p`: its distance, the point and its fractional
/// vertex index; the first segment wins a tie (v4 §1 step 1).
fn polyline_foot(p: Point, poly: &[Point]) -> (f64, Point, f64) {
    let mut best = (f64::INFINITY, poly[0], 0.0);
    for i in 0..poly.len().saturating_sub(1) {
        let (a, b) = (poly[i], poly[i + 1]);
        let d = sub(b, a);
        let t = (dot(sub(p, a), d) / dot(d, d).max(1e-300)).clamp(0.0, 1.0);
        let q = add(a, scale(d, t));
        let dist = norm(sub(p, q));
        if dist < best.0 {
            best = (dist, q, i as f64 + t);
        }
    }
    best
}

/// Stations in `[0, 1]` of the two opposite core sides `short` and `long` (both LE → TE, corners
/// included) along the core's medial axis between the LE-end midpoint `le` and the TE-end midpoint
/// `te` (v4 §1): the midpoints of nearest-point opposition from either side ordered by their
/// short-side index, smoothed by [`MEDIAL_PASSES`] [1 2 1]/4 passes, each node's station the
/// arclength share of its foot on that polyline, held monotone along its side.
pub fn medial_stations(short: &[Point], long: &[Point], le: Point, te: Point) -> [Vec<f64>; 2] {
    let mut mids: Vec<(f64, Point)> = Vec::with_capacity(short.len() + long.len());
    for (i, p) in short.iter().enumerate() {
        let (_, q, _) = polyline_foot(*p, long);
        mids.push((i as f64, scale(add(*p, q), 0.5)));
    }
    for p in long {
        let (_, q, t) = polyline_foot(*p, short);
        mids.push((t, scale(add(*p, q), 0.5)));
    }
    mids.sort_by(|a, b| a.0.total_cmp(&b.0));
    let mut m: Vec<Point> = std::iter::once(le)
        .chain(mids.iter().map(|x| x.1))
        .chain(std::iter::once(te))
        .collect();
    for _ in 0..MEDIAL_PASSES {
        let old = m.clone();
        for i in 1..m.len() - 1 {
            m[i] = add(scale(old[i], 0.5), scale(add(old[i - 1], old[i + 1]), 0.25));
        }
    }
    let mut s = vec![0.0; m.len()];
    for i in 1..m.len() {
        s[i] = s[i - 1] + norm(sub(m[i], m[i - 1]));
    }
    let total = s[m.len() - 1].max(1e-300);
    let station = |p: Point| {
        let (_, _, t) = polyline_foot(p, &m);
        let i = (t.floor() as usize).min(m.len() - 2);
        (s[i] + (t - i as f64) * (s[i + 1] - s[i])) / total
    };
    let monotone = |side: &[Point]| {
        let mut out: Vec<f64> = side.iter().map(|p| station(*p)).collect();
        for i in 1..out.len() {
            out[i] = out[i].max(out[i - 1]);
        }
        out
    };
    [monotone(short), monotone(long)]
}

/// A wedge of the strip at short node `a` and long node `b`, `e` intervals: `forward` puts its
/// base on the long side (`b … b + e`, apex short node `a`), otherwise on the short side
/// (`a … a + e`, apex long node `b`). An odd wedge changes the strip's width between `w` and
/// `w + 1`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StripWedge {
    pub a: usize,
    pub b: usize,
    pub e: usize,
    pub forward: bool,
}

impl StripWedge {
    pub fn odd(&self) -> bool {
        !self.e.is_multiple_of(2)
    }
}

/// The two-way wedge strip between sides with stations `short` and `long` (v4 §2.1) at end width
/// `w`: the monotone path from `(0, 0)` to `(ns, nl)` through block steps `(1, 1)` and wedges
/// `(0, e)` / `(e, 0)`, each followed by a block step and none at an end node, minimizing the summed
/// squared station difference of the node pairs it visits plus `penalty` per wedge. Even wedges
/// `2 ≤ e ≤ min(2 (w + wf) − 2, e_max)` keep the width `w + wf`; odd ones `3 ≤ e ≤ min(2w − 1,
/// e_max + 1)` toggle `wf`; the path starts and ends at width `w`. States go by `a + b`, then `a`,
/// `wf` and the last-move flag, and a relaxation replaces only when strictly cheaper. `None` when
/// no path exists.
pub fn plan_strip(
    short: &[f64],
    long: &[f64],
    w: usize,
    e_max: usize,
    penalty: f64,
) -> Option<Vec<StripWedge>> {
    let (ns, nl) = (short.len() - 1, long.len() - 1);
    let wb = nl + 1;
    let idx = |a: usize, b: usize, wf: usize, f: usize| ((a * wb + b) * 2 + wf) * 2 + f;
    let size = (ns + 1) * wb * 4;
    let mut cost = vec![f64::INFINITY; size];
    // The move into each state: its predecessor `(a, b, wf, f)`, the wedge size (0: a block step)
    // and the wedge's direction.
    type Move = (usize, usize, usize, usize, usize, bool);
    let mut from: Vec<Move> = vec![(usize::MAX, 0, 0, 0, 0, false); size];
    let dev = |a: usize, b: usize| (long[b] - short[a]).powi(2);
    cost[idx(0, 0, 0, 0)] = 0.0;
    let odd_max = (2 * w).saturating_sub(1).min(e_max + 1);
    for sum in 0..=(ns + nl) {
        for a in sum.saturating_sub(nl)..=sum.min(ns) {
            let b = sum - a;
            for wf in 0..2 {
                for f in 0..2 {
                    let c = cost[idx(a, b, wf, f)];
                    if !c.is_finite() {
                        continue;
                    }
                    let mut relax = |t: usize, nc: f64, rec: Move| {
                        if nc < cost[t] {
                            cost[t] = nc;
                            from[t] = rec;
                        }
                    };
                    if a < ns && b < nl {
                        relax(
                            idx(a + 1, b + 1, wf, 0),
                            c + dev(a + 1, b + 1),
                            (a, b, wf, f, 0, false),
                        );
                    }
                    if f == 1 || a == 0 || b == 0 || a >= ns || b >= nl {
                        continue;
                    }
                    let even_max = (2 * (w + wf)).saturating_sub(2).min(e_max);
                    for e in 2..=even_max.max(odd_max) {
                        let odd = e % 2 == 1;
                        if (odd && (e < 3 || e > odd_max)) || (!odd && e > even_max) {
                            continue;
                        }
                        let wf2 = if odd { 1 - wf } else { wf };
                        if b + e < nl {
                            relax(
                                idx(a, b + e, wf2, 1),
                                c + dev(a, b + e) + penalty,
                                (a, b, wf, f, e, true),
                            );
                        }
                        if a + e < ns {
                            relax(
                                idx(a + e, b, wf2, 1),
                                c + dev(a + e, b) + penalty,
                                (a, b, wf, f, e, false),
                            );
                        }
                    }
                }
            }
        }
    }
    if !cost[idx(ns, nl, 0, 0)].is_finite() {
        return None;
    }
    let mut wedges = Vec::new();
    let (mut a, mut b, mut wf, mut f) = (ns, nl, 0usize, 0usize);
    while (a, b, wf, f) != (0, 0, 0, 0) {
        let (pa, pb, pwf, pf, e, forward) = from[idx(a, b, wf, f)];
        if e > 0 {
            wedges.push(StripWedge {
                a: pa,
                b: pb,
                e,
                forward,
            });
        }
        (a, b, wf, f) = (pa, pb, pwf, pf);
    }
    wedges.reverse();
    Some(wedges)
}

/// The butterfly over the blade end `end` with the inner ring `ring` and the row's growth (§2,
/// v4 §1–§3, v5 §2–§3).
pub fn butterfly(
    end: &BladeEnd,
    ring: InnerRing,
    growth: f64,
) -> Result<Butterfly, FootprintReason> {
    let wall = &end.wall;
    let n = wall.len();
    if !n.is_multiple_of(2) {
        return Err(FootprintReason::OddWallLoop);
    }
    let outward: Vec<Point> = (0..n)
        .map(|k| unit(sub(end.first_layer[k], wall[k])))
        .collect();
    let first: Vec<f64> = (0..n)
        .map(|k| norm(sub(end.first_layer[k], wall[k])))
        .collect();
    let span = |a: usize, b: usize| (b as isize - a as isize).rem_euclid(n as isize) as usize;
    let turning = |k: usize| {
        let (u, v) = (
            sub(wall[k], wall[md(k as isize - 1, n)]),
            sub(wall[md(k as isize + 1, n)], wall[k]),
        );
        cross(u, v).atan2(dot(u, v))
    };
    let sharp_corner = SHARP_CORNER_DEG.to_radians();
    let sharp = |k: usize| turning(k).abs() > sharp_corner;
    // §2.1 Shoulders by count: the wall nodes nearest the hole corners' edge extents; a round edge
    // (one landmark node) centres on its turning apex, a blunt edge's base corners widen to the
    // minimum end width, and sharp corners just beyond a shoulder join the end.
    let [te_lo, te_up, le_lo, le_up] = end.extents_m;
    let length = end.length_m;
    let nearest = |t: f64| {
        (0..n)
            .min_by(|a, b| {
                let d = |s: f64| ((s - t + 0.5 * length).rem_euclid(length) - 0.5 * length).abs();
                d(end.s_m[*a]).total_cmp(&d(end.s_m[*b]))
            })
            .expect("wall nodes")
    };
    let (mut te_a, mut te_b) = (nearest(te_lo), nearest(te_up));
    let (mut le_a, mut le_b) = (nearest(le_up), nearest(le_lo));
    let apex = |k0: usize| {
        let win = (n / 8) as isize;
        let total: f64 = (-win..=win)
            .map(|j| turning(md(k0 as isize + j, n)).max(0.0))
            .sum();
        let mut acc = 0.0;
        for j in -win..=win {
            let k = md(k0 as isize + j, n);
            acc += turning(k).max(0.0);
            if acc >= 0.5 * total {
                return k;
            }
        }
        k0
    };
    // §2.1 Square ends (order 067 E4): a square edge, a landmark on a wall corner of at least
    // SQUARE_CORNER_DEG joined by a straight run (every node between turning less than
    // STRAIGHT_RUN_DEG) of at most SQUARE_FACE_SHARE of the loop to another such corner, is its
    // face: the end spans both corners, as a blunt TE's base corners do.
    let square_face = |a: usize| -> Option<(usize, usize)> {
        if turning(a).abs() < SQUARE_CORNER_DEG.to_radians() {
            return None;
        }
        let total: f64 = (0..n)
            .map(|k| norm(sub(wall[md(k as isize + 1, n)], wall[k])))
            .sum();
        let mut best: Option<(f64, usize, isize)> = None;
        for dir in [-1_isize, 1] {
            let mut run = 0.0;
            let mut prev = a;
            for j in 1..(n / 4) as isize {
                let k = md(a as isize + dir * j, n);
                run += norm(sub(wall[k], wall[prev]));
                prev = k;
                if run > SQUARE_FACE_SHARE * total {
                    break;
                }
                let t = turning(k).abs();
                if t >= SQUARE_CORNER_DEG.to_radians() {
                    if best.is_none_or(|b| run < b.0) {
                        best = Some((run, k, dir));
                    }
                    break;
                }
                if t >= STRAIGHT_RUN_DEG.to_radians() {
                    break;
                }
            }
        }
        best.map(|(_, k, dir)| if dir > 0 { (a, k) } else { (k, a) })
    };
    if te_a == te_b {
        if let Some((a, b)) = square_face(te_a) {
            (te_a, te_b) = (a, b);
        } else {
            te_a = apex(te_a);
            te_b = te_a;
        }
    }
    if le_a == le_b {
        if let Some((a, b)) = square_face(le_a) {
            (le_a, le_b) = (a, b);
        } else {
            le_a = apex(le_a);
            le_b = le_a;
        }
    }
    let half = MIN_END_WIDTH / 2;
    let rest = MIN_END_WIDTH - half;
    let arc = |a: usize, b: usize| -> f64 {
        (0..span(a, b))
            .map(|j| {
                norm(sub(
                    wall[md((a + j + 1) as isize, n)],
                    wall[md((a + j) as isize, n)],
                ))
            })
            .sum()
    };
    let around = |a: usize, b: usize| {
        if a == b {
            (
                md(a as isize - half as isize, n),
                md((b + rest) as isize, n),
            )
        } else {
            let (mut a, mut b) = (a, b);
            while span(a, b) < MIN_END_WIDTH {
                a = md(a as isize - 1, n);
                if span(a, b) < MIN_END_WIDTH {
                    b = md(b as isize + 1, n);
                }
            }
            (a, b)
        }
    };
    let (c1, c2) = around(te_a, te_b);
    let (c3, c0) = around(le_a, le_b);
    let absorb = |c: usize, dir: isize| {
        let mut out = c;
        for j in 1..=ABSORB_NODES as isize {
            let k = md(c as isize + dir * j, n);
            if sharp(k) {
                out = k;
            }
        }
        out
    };
    let shoulders = [absorb(c0, 1), absorb(c1, -1), absorb(c2, 1), absorb(c3, -1)];
    let [mut c0, mut c1, mut c2, mut c3] = shoulders;
    while span(c1, c2) < MIN_END_WIDTH {
        c1 = md(c1 as isize - 1, n);
        if span(c1, c2) < MIN_END_WIDTH {
            c2 = md(c2 as isize + 1, n);
        }
    }
    while span(c3, c0) < MIN_END_WIDTH {
        c3 = md(c3 as isize - 1, n);
        if span(c3, c0) < MIN_END_WIDTH {
            c0 = md(c0 as isize + 1, n);
        }
    }
    // v5 §3 Ends of physical size: an end with no wall corner (a node turning more than
    // SHARP_CORNER_DEG and more than its two neighbours together, so not a discretized round nose)
    // widens one node at a time, on the side with the shorter wall arclength beyond its landmark
    // (the low side on a tie), until it spans the ring's end arclength or half the loop.
    if let Some(target) = ring.end_arc_m {
        let corner = |k: usize| {
            let t = turning(k).abs();
            t > sharp_corner
                && t > turning(md(k as isize - 1, n)).abs() + turning(md(k as isize + 1, n)).abs()
        };
        let widen = |lo: &mut usize, hi: &mut usize, a: usize, b: usize| {
            if (0..=span(*lo, *hi)).any(|j| corner(md((*lo + j) as isize, n))) {
                return;
            }
            while arc(*lo, *hi) < target && 2 * (span(*lo, *hi) + 1) < n {
                if arc(*lo, a) <= arc(b, *hi) {
                    *lo = md(*lo as isize - 1, n);
                } else {
                    *hi = md(*hi as isize + 1, n);
                }
            }
        };
        widen(&mut c1, &mut c2, te_a, te_b);
        widen(&mut c3, &mut c0, le_a, le_b);
    }
    // §2.2 Equal ends: the narrower end widens one node at a time, on the side `ring.ends` picks
    // (EqualEnds). Both rules run, so the footprint records whether they part.
    let equalize = |ends: EqualEnds, [mut c0, mut c1, mut c2, mut c3]: [usize; 4]| {
        while span(c1, c2) < span(c3, c0) {
            let low = match ends {
                EqualEnds::Balanced => arc(c1, te_a) <= arc(te_b, c2),
                EqualEnds::Parity => {
                    (span(c3, c0) - span(c1, c2)) % 2 == 1 || span(c0, c1) >= span(c2, c3)
                }
            };
            if low {
                c1 = md(c1 as isize - 1, n);
            } else {
                c2 = md(c2 as isize + 1, n);
            }
        }
        while span(c3, c0) < span(c1, c2) {
            let low = match ends {
                EqualEnds::Balanced => arc(c3, le_a) <= arc(le_b, c0),
                EqualEnds::Parity => {
                    (span(c1, c2) - span(c3, c0)) % 2 == 1 || span(c2, c3) >= span(c0, c1)
                }
            };
            if low {
                c3 = md(c3 as isize - 1, n);
            } else {
                c0 = md(c0 as isize + 1, n);
            }
        }
        [c0, c1, c2, c3]
    };
    let parity_ends_differ = equalize(EqualEnds::Balanced, [c0, c1, c2, c3])
        != equalize(EqualEnds::Parity, [c0, c1, c2, c3]);
    let [c0, c1, c2, c3] = equalize(ring.ends, [c0, c1, c2, c3]);
    let (cb, w, ct) = (span(c0, c1), span(c1, c2), span(c2, c3));
    if cb + w + ct + span(c3, c0) != n {
        return Err(FootprintReason::UnequalEnds {
            corners: [c0, c1, c2, c3],
        });
    }
    let a_len = cb.min(ct);
    if a_len < 2 || w < 1 {
        return Err(FootprintReason::CoreTooSmall {
            length: a_len,
            width: w,
        });
    }
    // §2.3 Core boundary: every side node moves inward along the outer ring's own first-layer
    // direction by the inset fraction of its distance to the opposite side.
    let alpha = ring.inset;
    let mut core_b = vec![[f64::NAN; 2]; n];
    let side_lo: Vec<Point> = (0..=cb).map(|a| wall[md((c0 + a) as isize, n)]).collect();
    let side_up: Vec<Point> = (0..=ct).map(|a| wall[md((c2 + a) as isize, n)]).collect();
    let distance_to = |q: Point, side: &[Point]| {
        side.windows(2)
            .map(|s| point_segment_distance(q, s[0], s[1]))
            .fold(f64::INFINITY, f64::min)
    };
    for a in 0..=cb {
        let k = md((c0 + a) as isize, n);
        let depth = alpha * distance_to(wall[k], &side_up);
        core_b[k] = add(wall[k], scale(outward[k], -depth));
    }
    for a in 0..=ct {
        let k = md((c2 + a) as isize, n);
        let depth = alpha * distance_to(wall[k], &side_lo);
        core_b[k] = add(wall[k], scale(outward[k], -depth));
    }
    // §2.4 Diagonal corner columns: at a corner that is not a sharp wall corner, the corner node and
    // the next side nodes shift along the wall tangent into the side, the shift ramping down from
    // a quarter of the corner's depth, so the corner column leans into the core's corner.
    let base_b = core_b.clone();
    for (c, dir) in [(c0, 1_isize), (c1, -1), (c2, 1), (c3, -1)] {
        if sharp(c) {
            continue;
        }
        let depth = norm(sub(base_b[c], wall[c]));
        let next = md(c as isize + dir, n);
        let spacing = norm(sub(wall[next], wall[c])).max(1e-300);
        let m = ((DIAGONAL_RAMP * depth / spacing).ceil() as usize).clamp(2, (a_len / 2).max(2));
        for j in 0..m {
            let k = md(c as isize + dir * j as isize, n);
            let k_in = md(c as isize + dir * (j as isize + 1), n);
            let t_in = unit(sub(wall[k_in], wall[k]));
            let shift = DIAGONAL_SHIFT * depth * (1.0 - j as f64 / m as f64);
            core_b[k] = add(base_b[k], scale(t_in, shift));
        }
    }
    let fan_nodes = sharp_node_fan(wall, [c0, c1, c2, c3], [cb, ct], &mut core_b);
    // §2.3 Rectangle core (order 067 E5): a footprint whose four corners are square wall corners
    // (a plate's tip with square ends) gets the rectangle O-grid core: each core corner mitered at
    // the median side inset from both adjacent faces, every side's core node at its wall node's
    // arclength share of the side, so no inner column crosses at a corner.
    let square = [c0, c1, c2, c3]
        .iter()
        .all(|&c| turning(c).abs() >= SQUARE_CORNER_DEG.to_radians());
    if square {
        let mut depths: Vec<f64> = (0..=cb)
            .map(|a| alpha * distance_to(wall[md((c0 + a) as isize, n)], &side_up))
            .chain((0..=ct).map(|a| alpha * distance_to(wall[md((c2 + a) as isize, n)], &side_lo)))
            .collect();
        depths.sort_by(f64::total_cmp);
        let depth = depths[depths.len() / 2];
        let inward = |a: usize, b: usize, k_ref: usize| {
            let d = unit(sub(wall[b], wall[a]));
            let left = [-d[1], d[0]];
            if dot(left, outward[k_ref]) > 0.0 {
                scale(left, -1.0)
            } else {
                left
            }
        };
        for &c in &[c0, c1, c2, c3] {
            let (prev, next) = (md(c as isize - 1, n), md(c as isize + 1, n));
            let (n1, n2) = (inward(prev, c, prev), inward(c, next, next));
            let miter = scale(add(n1, n2), depth / (1.0 + dot(n1, n2)));
            core_b[c] = add(wall[c], miter);
        }
        let side_share = |from: usize, count: usize, core_b: &mut Vec<Point>| {
            let ks: Vec<usize> = (0..=count).map(|a| md((from + a) as isize, n)).collect();
            let (p0, p1) = (core_b[ks[0]], core_b[ks[count]]);
            let mut s = vec![0.0; count + 1];
            for a in 1..=count {
                s[a] = s[a - 1] + norm(sub(wall[ks[a]], wall[ks[a - 1]]));
            }
            for a in 1..count {
                core_b[ks[a]] = add(p0, scale(sub(p1, p0), s[a] / s[count]));
            }
        };
        side_share(c0, cb, &mut core_b);
        side_share(c2, ct, &mut core_b);
    }
    // §2.5 End sides: straight segments between the corner insets, node `b` at the wall's
    // arclength share of the end.
    let end_side = |from: usize, count: usize, core_b: &mut Vec<Point>| {
        let ks: Vec<usize> = (0..=count).map(|b| md((from + b) as isize, n)).collect();
        let (p0, p1) = (core_b[ks[0]], core_b[ks[count]]);
        let d = sub(p1, p0);
        let mut s = vec![0.0; count + 1];
        for b in 1..=count {
            s[b] = s[b - 1] + norm(sub(wall[ks[b]], wall[ks[b - 1]]));
        }
        for b in 1..count {
            core_b[ks[b]] = add(p0, scale(d, s[b] / s[count]));
        }
    };
    end_side(c1, w, &mut core_b);
    end_side(c3, span(c3, c0), &mut core_b);
    // §2.6 Inner ring: `L_f` layers (the ring's count, else the graded law), straight columns from
    // each wall node to its core node with geometric offsets whose first layer is the ring's
    // first-layer factor × the outer ring's (v5 §2).
    let layers = match ring.layers {
        Some(layers) => layers.max(1),
        None => {
            let insets: Vec<f64> = (0..n).map(|k| norm(sub(core_b[k], wall[k]))).collect();
            let mut side: Vec<f64> = (0..=cb)
                .map(|a| insets[md((c0 + a) as isize, n)])
                .chain((0..=ct).map(|a| insets[md((c2 + a) as isize, n)]))
                .collect();
            side.sort_by(f64::total_cmp);
            let s_med = side[side.len() / 2];
            let mut f_med = first.clone();
            f_med.sort_by(f64::total_cmp);
            let h = ring.first_factor * f_med[n / 2];
            let l = ((1.0 + s_med * (growth - 1.0) / h).ln() / growth.ln()).ceil() as usize;
            l.clamp(2, end.ring_layers.max(2))
        }
    };
    let mut local = vec![[f64::NAN; 2]; n * layers];
    let (mut first_min, mut first_max, mut g_max) = (f64::INFINITY, 0.0_f64, 1.0_f64);
    for k in 0..n {
        let (a, b) = (wall[k], core_b[k]);
        let column = sub(b, a);
        let (f, h1, g) = column_fractions(norm(column), ring.first_factor * first[k], layers);
        first_min = first_min.min(h1);
        first_max = first_max.max(h1);
        g_max = g_max.max(g);
        for l in 1..layers {
            local[(l - 1) * n + k] = add(a, scale(column, f[l]));
        }
        local[(layers - 1) * n + k] = b;
    }
    // Relaxation of inner-ring nodes around folded inner cells: each marked node moves halfway to
    // its four neighbours' mean when that raises the smallest scaled Jacobian of its four cells.
    let ipos = |local: &[Point], k: usize, l: usize| -> Point {
        let k = k % n;
        if l == 0 {
            wall[k]
        } else {
            local[(l - 1) * n + k]
        }
    };
    let cell_scj = |local: &[Point], k: usize, l: usize| {
        quad_scj([
            ipos(local, k, l),
            ipos(local, k + 1, l),
            ipos(local, k + 1, l + 1),
            ipos(local, k, l + 1),
        ])
    };
    let mut relaxed = [0usize, 0usize];
    for sweep in 0..RELAX_SWEEPS {
        let folded: Vec<(usize, usize)> = (0..layers)
            .flat_map(|l| (0..n).map(move |k| (k, l)))
            .filter(|&(k, l)| cell_scj(&local, k, l) <= RELAX_SCJ)
            .collect();
        relaxed = [folded.len(), sweep];
        if folded.is_empty() {
            break;
        }
        let mut marks = BTreeSet::new();
        for &(k, l) in &folded {
            for dk in -3isize..=4 {
                for ll in l.saturating_sub(2)..=(l + 3).min(layers) {
                    if ll >= 1 && ll < layers {
                        marks.insert((md(k as isize + dk, n), ll));
                    }
                }
            }
        }
        for &(k, l) in &marks {
            let around = |local: &[Point]| {
                let km = md(k as isize - 1, n);
                [
                    cell_scj(local, km, l - 1),
                    cell_scj(local, k, l - 1),
                    cell_scj(local, km, l),
                    cell_scj(local, k, l),
                ]
                .into_iter()
                .fold(f64::INFINITY, f64::min)
            };
            let before = around(&local);
            let mean = scale(
                add(
                    add(
                        ipos(&local, md(k as isize - 1, n), l),
                        ipos(&local, k + 1, l),
                    ),
                    add(ipos(&local, k, l - 1), ipos(&local, k, l + 1)),
                ),
                0.25,
            );
            let old = local[(l - 1) * n + k];
            local[(l - 1) * n + k] = add(old, scale(sub(mean, old), 0.5));
            if around(&local) <= before {
                local[(l - 1) * n + k] = old;
            }
        }
    }
    let inner = |k: usize, l: usize| -> FpNode {
        if l == 0 {
            FpNode::Wall(k % n)
        } else {
            FpNode::Local((l - 1) * n + k % n)
        }
    };
    let mut fill = Fill {
        wall,
        local,
        quads: Vec::new(),
        sites: Vec::new(),
        blocks: Vec::new(),
    };
    for l in 0..layers {
        for k in 0..n {
            fill.quads.push([
                inner(k, l),
                inner(k + 1, l),
                inner(k + 1, l + 1),
                inner(k, l + 1),
            ]);
            fill.sites.push(CellSite::Inner { k, l });
        }
    }
    // §2.7 Core: a strip of blocks along the core's medial axis between cross segments (v4 §1,
    // §2); the long side's excess goes into wedges (three quads around a centre) with their base
    // on either side, planned together, odd ones changing the strip's width by one.
    let lp = |k: usize| inner(md(k as isize, n), layers);
    let seq =
        |from: usize, count: usize| -> Vec<FpNode> { (0..=count).map(|i| lp(from + i)).collect() };
    let rev = |v: &[FpNode]| -> Vec<FpNode> { v.iter().rev().copied().collect() };
    let top_long = ct > cb;
    let lower: Vec<usize> = (0..=cb).map(|a| md((c0 + a) as isize, n)).collect();
    let upper: Vec<usize> = (0..=ct).map(|a| md(c3 as isize - a as isize, n)).collect();
    let (short, long) = if top_long {
        (&lower, &upper)
    } else {
        (&upper, &lower)
    };
    let le_mid = scale(add(core_b[c3], core_b[c0]), 0.5);
    let te_mid = scale(add(core_b[c1], core_b[c2]), 0.5);
    let points = |side: &[usize]| side.iter().map(|k| core_b[*k]).collect::<Vec<Point>>();
    let [st_short, st_long] = medial_stations(&points(short), &points(long), le_mid, te_mid);
    let (ns, nl) = (short.len() - 1, long.len() - 1);
    let e_unit = (2 * w).saturating_sub(2).clamp(2, WEDGE_UNIT) & !1;
    let unit_station = 1.0 / nl.max(1) as f64;
    let wedges = plan_strip(
        &st_short,
        &st_long,
        w,
        e_unit,
        WEDGE_COST * unit_station * unit_station,
    )
    .ok_or(FootprintReason::NoStrip {
        short_side: ns,
        long_side: nl,
        end_width: w,
    })?;
    let side_short = |a: usize| lp(short[a]);
    let side_long = |b: usize| lp(long[b]);
    // Cross segment of `width` intervals from short index `a` to long index `b`, oriented lower →
    // upper.
    let cross_segment = |fill: &mut Fill<'_>, a: usize, b: usize, width: usize| -> Vec<FpNode> {
        let (lo, up) = if top_long {
            (side_short(a), side_long(b))
        } else {
            (side_long(b), side_short(a))
        };
        fill.segment(lo, up, width)
    };
    let sides = |a0: usize, a1: usize, b0: usize, b1: usize| -> [Vec<FpNode>; 2] {
        let (s, l) = (
            (a0..=a1).map(side_short).collect(),
            (b0..=b1).map(side_long).collect(),
        );
        if top_long { [s, l] } else { [l, s] }
    };
    let mut left_side = rev(&seq(c3, w));
    let (mut a_prev, mut b_prev, mut width) = (0usize, 0usize, w);
    for wedge in &wedges {
        let (a, b, e) = (wedge.a, wedge.b, wedge.e);
        debug_assert_eq!(
            a - a_prev,
            b - b_prev,
            "a block between wedges has equal sides"
        );
        let right = cross_segment(&mut fill, a, b, width);
        let [lower_nodes, upper_nodes] = sides(a_prev, a, b_prev, b);
        fill.block(&lower_nodes, &right, &upper_nodes, &left_side);
        let next_width = match (wedge.odd(), width == w) {
            (false, _) => width,
            (true, true) => w + 1,
            (true, false) => w,
        };
        let next_left;
        if wedge.forward {
            next_left = cross_segment(&mut fill, a, b + e, next_width);
            if top_long {
                // Apex V1 on the lower side, V2 upper at b + e, V3 upper at b.
                let p23: Vec<FpNode> = (b..=b + e).rev().map(side_long).collect();
                fill.wedge(&next_left, &p23, &rev(&right));
            } else {
                // Apex V1 on the upper side, V2 lower at b, V3 lower at b + e.
                let p23: Vec<FpNode> = (b..=b + e).map(side_long).collect();
                fill.wedge(&rev(&right), &p23, &next_left);
            }
            (a_prev, b_prev) = (a, b + e);
        } else {
            next_left = cross_segment(&mut fill, a + e, b, next_width);
            if top_long {
                // Apex V1 on the upper side (long b), V2 lower at a, V3 lower at a + e.
                let p23: Vec<FpNode> = (a..=a + e).map(side_short).collect();
                fill.wedge(&rev(&right), &p23, &next_left);
            } else {
                // Apex V1 on the lower side (long b), V2 upper at a + e, V3 upper at a.
                let p23: Vec<FpNode> = (a..=a + e).rev().map(side_short).collect();
                fill.wedge(&next_left, &p23, &rev(&right));
            }
            (a_prev, b_prev) = (a + e, b);
        }
        left_side = next_left;
        width = next_width;
    }
    debug_assert_eq!(width, w, "the strip ends at its end width");
    let right = seq(c1, w);
    let [lower_nodes, upper_nodes] = sides(a_prev, ns, b_prev, nl);
    fill.block(&lower_nodes, &right, &upper_nodes, &left_side);
    let Fill {
        mut local,
        quads,
        sites,
        blocks: core_blocks,
        ..
    } = fill;
    smooth_core(wall, &mut local, &quads, &sites, n * layers);
    let mut bf = Butterfly {
        wall: wall.clone(),
        inset: alpha,
        inner_layers: layers,
        corners: [c0, c1, c2, c3],
        shoulders,
        fan_nodes,
        side_counts: [cb, w, ct, span(c3, c0)],
        end_width: w,
        core_length: a_len,
        wedges: wedges.len(),
        reverse_wedges: wedges.iter().filter(|wedge| !wedge.forward).count(),
        odd_wedges: wedges.iter().filter(|wedge| wedge.odd()).count(),
        core_blocks,
        relaxed,
        local,
        quads,
        sites,
        inner_first_layer_m: [first_min, first_max],
        inner_growth_max: g_max,
        min_scj_inner: f64::INFINITY,
        min_scj_core: f64::INFINITY,
        nonpositive: 0,
        ends: ring.ends,
        parity_ends_differ,
        noses: Vec::new(),
    };
    planar_quality(&mut bf);
    Ok(bf)
}

/// The butterfly's folded quads and smallest planar scaled Jacobians, inner ring (nose apex cells
/// included) and core.
fn planar_quality(bf: &mut Butterfly) {
    (bf.nonpositive, bf.min_scj_inner, bf.min_scj_core) = (0, f64::INFINITY, f64::INFINITY);
    for (q, site) in bf.quads.iter().zip(&bf.sites) {
        let p = q.map(|v| bf.at(v));
        let scj = quad_scj(p);
        if quad_area(p) <= 0.0 || scj <= 0.0 {
            bf.nonpositive += 1;
        }
        match site {
            CellSite::Inner { .. } | CellSite::Nose { .. } => {
                bf.min_scj_inner = bf.min_scj_inner.min(scj)
            }
            _ => bf.min_scj_core = bf.min_scj_core.min(scj),
        }
    }
}

/// The planar gap prisms the nose's pattern search judges a footprint quad by: the
/// gap's thicker wall-adjacent layer with its wall face left out and, when the gap has interior
/// layers, the thickest of them with every face.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct NoseHeights {
    pub wall_m: f64,
    pub interior_m: Option<f64>,
}

impl NoseHeights {
    /// The heights of the gap layers at the fractions `xi` of the gap `gap_m`.
    pub fn of(xi: &[f64], gap_m: f64) -> Self {
        let h: Vec<f64> = xi.windows(2).map(|w| (w[1] - w[0]) * gap_m).collect();
        let last = h.len() - 1;
        Self {
            wall_m: h[0].max(h[last]),
            interior_m: (last > 1).then(|| h[1..last].iter().copied().fold(0.0, f64::max)),
        }
    }

    /// The smallest determinant of the straight prisms over the planar quad `p`.
    fn determinant(&self, p: [Point; 4]) -> f64 {
        let prism = |h: f64, skip_top: bool| {
            hex_determinant(
                p.map(|q| Point3::new(q[0], q[1], 0.0)),
                p.map(|q| Point3::new(q[0], q[1], h)),
                false,
                skip_top,
                [false; 4],
            )
        };
        let wall = prism(self.wall_m, true);
        self.interior_m.map_or(wall, |h| wall.min(prism(h, false)))
    }
}

/// A nose block of the footprint ([`nose_block`]).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct NoseRecord {
    /// The apex wall node, its wedge angle (degrees) and the apex cell's far corner (local node).
    pub apex: usize,
    pub wedge_deg: f64,
    pub far_corner: usize,
    pub heights: NoseHeights,
    /// The local nodes the pattern search could move, the moves it kept and its sweeps.
    pub free_nodes: usize,
    pub moves: usize,
    pub sweeps: usize,
    /// The smallest planar-prism determinant of the cells around the free nodes with the apex cell
    /// in, before and after the search.
    pub min_determinant: [f64; 2],
}

/// Nose blocks (order 097) on a single-layer butterfly: at every end whose apex is a single wall
/// node `A` with a wedge narrower than [`NOSE_WEDGE_DEG`], the apex column goes and one apex cell
/// `A − 1, A, A + 1, F` spans the tip, its far corner `F` on the apex bisector at [`NOSE_REACH`] ×
/// the neighbours' depth; the inner cells beside it take `F` for `A` (`A − 1, F, c_A, c_{A − 1}`
/// and `F, A + 1, c_{A + 1}, c_A`, `c` the core boundary). Then a pattern search moves the local
/// nodes within [`NOSE_RADIUS`] end arclengths of the apex: each node in turn tries eight steps and
/// keeps each that raises the smallest determinant of its cells' prisms at `heights` (a collapsed
/// cell, [`NOSE_EDGE_FLOOR`] and [`NOSE_SCJ_FLOOR`], ranks below every other by how far it fell
/// short), the step halving when a sweep moves no node. Returns the noses built.
pub fn nose_block(bf: &mut Butterfly, heights: NoseHeights) -> usize {
    const DIRECTIONS: [[f64; 2]; 8] = [
        [1.0, 0.0],
        [-1.0, 0.0],
        [0.0, 1.0],
        [0.0, -1.0],
        [1.0, 1.0],
        [1.0, -1.0],
        [-1.0, 1.0],
        [-1.0, -1.0],
    ];
    if bf.inner_layers != 1 {
        return 0;
    }
    let wall = bf.wall.clone();
    let n = wall.len();
    let span = |a: usize, b: usize| (b as isize - a as isize).rem_euclid(n as isize) as usize;
    let turning = |k: usize| {
        let (u, v) = (
            sub(wall[k], wall[md(k as isize - 1, n)]),
            sub(wall[md(k as isize + 1, n)], wall[k]),
        );
        cross(u, v).atan2(dot(u, v))
    };
    let [c0, c1, c2, c3] = bf.corners;
    let mut built = 0;
    for (from, to) in [(c3, c0), (c1, c2)] {
        let Some(apex) = (1..span(from, to))
            .map(|j| md((from + j) as isize, n))
            .max_by(|a, b| turning(*a).total_cmp(&turning(*b)))
        else {
            continue;
        };
        let wedge_deg = 180.0 - turning(apex).to_degrees();
        if wedge_deg >= NOSE_WEDGE_DEG {
            continue;
        }
        let (before, after) = (md(apex as isize - 1, n), md(apex as isize + 1, n));
        let (u, v) = (sub(wall[before], wall[apex]), sub(wall[after], wall[apex]));
        let axis = unit(add(unit(u), unit(v)));
        let depth = 0.5 * (dot(u, axis) + dot(v, axis));
        bf.local
            .push(add(wall[apex], scale(axis, NOSE_REACH * depth)));
        let far = bf.local.len() - 1;
        // A single inner layer: column k's core node is local node k, its inner cell quad k.
        bf.quads[before] = [
            FpNode::Wall(before),
            FpNode::Local(far),
            FpNode::Local(apex),
            FpNode::Local(before),
        ];
        bf.quads[apex] = [
            FpNode::Local(far),
            FpNode::Wall(after),
            FpNode::Local(after),
            FpNode::Local(apex),
        ];
        bf.quads.push([
            FpNode::Wall(before),
            FpNode::Wall(apex),
            FpNode::Wall(after),
            FpNode::Local(far),
        ]);
        bf.sites.push(CellSite::Nose { k: apex });
        let arc: f64 = (0..span(from, to))
            .map(|j| {
                let k = md((from + j) as isize, n);
                norm(sub(wall[md(k as isize + 1, n)], wall[k]))
            })
            .sum();
        let free: Vec<usize> = (0..bf.local.len())
            .filter(|&i| norm(sub(bf.local[i], wall[apex])) < NOSE_RADIUS * arc)
            .collect();
        let incident: Vec<Vec<usize>> = free
            .iter()
            .map(|&i| {
                (0..bf.quads.len())
                    .filter(|&q| bf.quads[q].contains(&FpNode::Local(i)))
                    .collect()
            })
            .collect();
        let quads = &bf.quads;
        let shape = |local: &[Point], q: usize| {
            let p = quads[q].map(|v| fp_pos(&wall, local, v));
            let edge = [0, 1, 2, 3]
                .map(|e| norm(sub(p[(e + 1) % 4], p[e])))
                .into_iter()
                .fold(f64::INFINITY, f64::min);
            (p, edge, quad_scj(p))
        };
        let floors: Vec<[f64; 2]> = (0..quads.len())
            .map(|q| {
                let (_, edge, scj) = shape(&bf.local, q);
                [
                    (NOSE_EDGE_FLOOR * edge).max(f64::MIN_POSITIVE),
                    scj.clamp(f64::EPSILON, NOSE_SCJ_FLOOR),
                ]
            })
            .collect();
        let quality = |local: &[Point], q: usize| {
            let (p, edge, scj) = shape(local, q);
            let [edge_floor, scj_floor] = floors[q];
            let kept = (edge / edge_floor).min(scj / scj_floor);
            if kept < 1.0 {
                kept - 2.0
            } else {
                heights.determinant(p)
            }
        };
        let worst = |local: &[Point], cells: &[usize]| {
            cells
                .iter()
                .map(|&q| quality(local, q))
                .fold(f64::INFINITY, f64::min)
        };
        let around: Vec<usize> = incident
            .iter()
            .flatten()
            .copied()
            .collect::<BTreeSet<usize>>()
            .into_iter()
            .collect();
        let start = worst(&bf.local, &around);
        let (mut step, mut halvings, mut sweeps, mut moves) = (NOSE_STEP * arc, 0, 0, 0);
        while sweeps < NOSE_SWEEPS {
            sweeps += 1;
            let mut moved = false;
            for (slot, &i) in free.iter().enumerate() {
                let mut best = worst(&bf.local, &incident[slot]);
                for d in DIRECTIONS {
                    let old = bf.local[i];
                    bf.local[i] = add(old, scale(d, step));
                    let now = worst(&bf.local, &incident[slot]);
                    if now > best {
                        best = now;
                        moves += 1;
                        moved = true;
                    } else {
                        bf.local[i] = old;
                    }
                }
            }
            if !moved {
                if halvings == NOSE_HALVINGS {
                    break;
                }
                halvings += 1;
                step *= 0.5;
            }
        }
        let end = worst(&bf.local, &around);
        bf.noses.push(NoseRecord {
            apex,
            wedge_deg,
            far_corner: far,
            heights,
            free_nodes: free.len(),
            moves,
            sweeps,
            min_determinant: [start, end],
        });
        built += 1;
    }
    if built > 0 {
        planar_quality(bf);
    }
    built
}

/// The sharp-node fan (v4 §3) on the core boundary `core_b` of the sides between the corners
/// `[c0, c1, c2, c3]` (`[bottom, top]` intervals): beside every convex wall node that turns more
/// than [`SHARP_CORNER_DEG`], or whose neighbours' columns would cross its own within its inset
/// (inset × tan(τ/2) above the smaller adjacent wall spacing), the columns along its side turn
/// progressively: over [`FAN_REACH`] × the node's column lean, the column angle from the local
/// wall normal ramps linearly in wall arclength from the node's own to the fan end's, each core
/// point keeping its normal depth. Where fans overlap the larger correction wins (the first on a
/// tie). Returns the nodes that fanned a side.
fn sharp_node_fan(
    wall: &[Point],
    [c0, c1, c2, c3]: [usize; 4],
    [cb, ct]: [usize; 2],
    core_b: &mut [Point],
) -> usize {
    let n = wall.len();
    let span = |a: usize, b: usize| (b as isize - a as isize).rem_euclid(n as isize) as usize;
    let on_lower = |k: usize| span(c0, k) <= cb;
    let on_upper = |k: usize| span(c2, k) <= ct;
    let turning = |k: usize| {
        let (u, v) = (
            sub(wall[k], wall[md(k as isize - 1, n)]),
            sub(wall[md(k as isize + 1, n)], wall[k]),
        );
        cross(u, v).atan2(dot(u, v))
    };
    let sharp_corner = SHARP_CORNER_DEG.to_radians();
    let base_b = core_b.to_vec();
    let mut shift = vec![[0.0, 0.0]; n];
    let mut fanned = 0;
    for kc in 0..n {
        let tau = turning(kc);
        let spacing = norm(sub(wall[md(kc as isize + 1, n)], wall[kc]))
            .min(norm(sub(wall[kc], wall[md(kc as isize - 1, n)])));
        let crosses = tau > 0.0 && norm(sub(base_b[kc], wall[kc])) * (0.5 * tau).tan() > spacing;
        if !(tau > sharp_corner || crosses) || !(on_lower(kc) || on_upper(kc)) {
            continue;
        }
        let mut fans = false;
        for dir in [-1isize, 1] {
            // Only along a side: from a core corner, away from its end.
            let k1 = md(kc as isize + dir, n);
            let same_side =
                |k: usize| (on_lower(kc) && on_lower(k)) || (on_upper(kc) && on_upper(k));
            let corner_end = (kc == c0 && dir < 0)
                || (kc == c1 && dir > 0)
                || (kc == c2 && dir < 0)
                || (kc == c3 && dir > 0);
            if corner_end || !same_side(k1) {
                continue;
            }
            let t0 = unit(sub(wall[k1], wall[kc]));
            let lean = dot(sub(base_b[kc], wall[kc]), t0);
            if lean <= 0.0 {
                continue;
            }
            let reach = FAN_REACH * lean;
            // The fan's nodes with their wall arclength from the node: up to the first at the
            // reach, stopping before a core corner or the side's end.
            let mut fan: Vec<(usize, f64)> = Vec::new();
            let (mut x, mut k) = (0.0, kc);
            loop {
                let next = md(k as isize + dir, n);
                x += norm(sub(wall[next], wall[k]));
                k = next;
                if !same_side(k) || k == c0 || k == c1 || k == c2 || k == c3 {
                    break;
                }
                fan.push((k, x));
                if x >= reach {
                    break;
                }
            }
            let Some(&(k_end, x_last)) = fan.last() else {
                continue;
            };
            fans = true;
            // Local frame at a fan node: the tangent away from the node and the normal toward its
            // inset; a column's angle is the inset's direction from that normal.
            let frame = |k: usize| {
                let t = unit(sub(
                    wall[md(k as isize + dir, n)],
                    wall[md(k as isize - dir, n)],
                ));
                let mut normal = [-t[1], t[0]];
                if dot(normal, sub(base_b[k], wall[k])) < 0.0 {
                    normal = scale(normal, -1.0);
                }
                (t, normal)
            };
            let angle = |k: usize, t: Point, normal: Point| {
                let inset = sub(base_b[k], wall[k]);
                dot(inset, t).atan2(dot(inset, normal).max(1e-300))
            };
            let n0 = {
                let mut v = [-t0[1], t0[0]];
                if dot(v, sub(base_b[kc], wall[kc])) < 0.0 {
                    v = scale(v, -1.0);
                }
                v
            };
            let theta_c = angle(kc, t0, n0);
            let theta_end = if x_last >= reach {
                let (t, normal) = frame(k_end);
                angle(k_end, t, normal)
            } else {
                0.0
            };
            let x_end = x_last.max(reach);
            for &(k, x) in &fan {
                if x >= x_end {
                    break;
                }
                let (t, normal) = frame(k);
                let inset = sub(base_b[k], wall[k]);
                let theta = theta_c + (theta_end - theta_c) * x / x_end;
                let target = dot(inset, normal) * theta.tan();
                let s = scale(t, target - dot(inset, t));
                if norm(s) > norm(shift[k]) {
                    shift[k] = s;
                }
            }
        }
        fanned += usize::from(fans);
    }
    for k in 0..n {
        if norm(shift[k]) > 0.0 {
            core_b[k] = add(base_b[k], shift[k]);
        }
    }
    fanned
}

/// Edge-mean Laplace over the core's own topology (valence-3 centres included): every core node off
/// the core loop moves; the state with the fewest folded core cells, then the largest smallest
/// scaled Jacobian, is kept.
fn smooth_core(
    wall: &[Point],
    local: &mut Vec<Point>,
    quads: &[[FpNode; 4]],
    sites: &[CellSite],
    core_first: usize,
) {
    let core_quads: Vec<usize> = (0..quads.len())
        .filter(|&q| matches!(sites[q], CellSite::Core { .. }))
        .collect();
    let mut neighbours: Vec<Vec<usize>> = vec![Vec::new(); local.len()];
    for &q in &core_quads {
        for v in 0..4 {
            let (a, b) = (quads[q][v], quads[q][(v + 1) % 4]);
            if let (FpNode::Local(i), FpNode::Local(j)) = (a, b) {
                if i >= core_first && !neighbours[i].contains(&j) {
                    neighbours[i].push(j);
                }
                if j >= core_first && !neighbours[j].contains(&i) {
                    neighbours[j].push(i);
                }
            }
        }
    }
    let state = |local: &[Point]| {
        let (mut folded, mut worst) = (0usize, f64::INFINITY);
        for &q in &core_quads {
            let p = quads[q].map(|v| fp_pos(wall, local, v));
            let scj = quad_scj(p);
            if quad_area(p) <= 0.0 || scj <= 0.0 {
                folded += 1;
            }
            worst = worst.min(scj);
        }
        (folded, worst)
    };
    let mut best = (state(local), local.clone());
    for _ in 0..CORE_SWEEPS {
        let old = local.clone();
        for i in core_first..local.len() {
            if neighbours[i].is_empty() {
                continue;
            }
            let mut m = [0.0, 0.0];
            for &j in &neighbours[i] {
                m = add(m, old[j]);
            }
            let m = scale(m, 1.0 / neighbours[i].len() as f64);
            local[i] = add(old[i], scale(sub(m, old[i]), 0.5));
        }
        let now = state(local);
        if now.0 < best.0.0 || (now.0 == best.0.0 && now.1 > best.0.1) {
            best = (now, local.clone());
        }
    }
    *local = best.1;
}

/// Spoke counts `(s12, s23, s31)` of a triangle with side counts `(l12, l23, l31)` filled by
/// three quads around a centre: `l12 = s31 + s23`, `l23 = s12 + s31`, `l31 = s23 + s12`.
pub fn triangle_split(l12: usize, l23: usize, l31: usize) -> Option<[usize; 3]> {
    let (a, b, c) = (l12 as isize, l23 as isize, l31 as isize);
    if (a + b + c) % 2 != 0 {
        return None;
    }
    let (s12, s23, s31) = ((b + c - a) / 2, (a + c - b) / 2, (a + b - c) / 2);
    (s12 >= 1 && s23 >= 1 && s31 >= 1).then_some([s12 as usize, s23 as usize, s31 as usize])
}

fn fp_pos(wall: &[Point], local: &[Point], node: FpNode) -> Point {
    match node {
        FpNode::Wall(k) => wall[k],
        FpNode::Local(i) => local[i],
    }
}

/// A straight segment of `m` uniform intervals from `a` to `b` (interior nodes appended).
fn fp_segment(
    wall: &[Point],
    local: &mut Vec<Point>,
    a: FpNode,
    b: FpNode,
    m: usize,
) -> Vec<FpNode> {
    let (pa, pb) = (fp_pos(wall, local, a), fp_pos(wall, local, b));
    let mut out = vec![a];
    for i in 1..m {
        local.push(add(pa, scale(sub(pb, pa), i as f64 / m as f64)));
        out.push(FpNode::Local(local.len() - 1));
    }
    out.push(b);
    out
}

/// The core under construction: its local nodes, quads, sites and block shapes.
struct Fill<'a> {
    wall: &'a [Point],
    local: Vec<Point>,
    quads: Vec<[FpNode; 4]>,
    sites: Vec<CellSite>,
    blocks: Vec<[usize; 2]>,
}

impl Fill<'_> {
    fn segment(&mut self, a: FpNode, b: FpNode, m: usize) -> Vec<FpNode> {
        fp_segment(self.wall, &mut self.local, a, b, m)
    }

    /// A block on `bottom`, `right` (bottom to top), `top` and `left` (bottom to top).
    fn block(&mut self, bottom: &[FpNode], right: &[FpNode], top: &[FpNode], left: &[FpNode]) {
        let shape = fill_block(
            self.wall,
            &mut self.local,
            [bottom, right, top, left],
            self.blocks.len(),
            &mut self.quads,
            &mut self.sites,
        );
        self.blocks.push(shape);
    }

    /// A wedge `V1 → V2 → V3` (sides `p12`, `p23`, `p31`, counterclockwise): three quads around a
    /// centre, the best of 48 centre candidates by the smallest scaled Jacobian. Every admissible
    /// strip wedge (v4 §2.1) has a split with spokes of at least one interval.
    fn wedge(&mut self, p12: &[FpNode], p23: &[FpNode], p31: &[FpNode]) {
        let wall = self.wall;
        let (l12, l23, l31) = (p12.len() - 1, p23.len() - 1, p31.len() - 1);
        let [s12, s23, s31] =
            triangle_split(l12, l23, l31).expect("an admissible wedge splits into three quads");
        let (m12, m23, m31) = (p12[s31], p23[s12], p31[s23]);
        let pm = |local: &[Point], v: FpNode| fp_pos(wall, local, v);
        let mids = [
            pm(&self.local, m12),
            pm(&self.local, m23),
            pm(&self.local, m31),
        ];
        let spokes = [s12, s23, s31];
        let sides: [&[FpNode]; 3] = [p12, p23, p31];
        let at_mid = [s31, s12, s23];
        let mut candidates = vec![scale(add(add(mids[0], mids[1]), mids[2]), 1.0 / 3.0)];
        let inv: f64 = spokes.iter().map(|s| 1.0 / *s as f64).sum();
        candidates.push(scale(
            add(
                add(
                    scale(mids[0], 1.0 / s12 as f64),
                    scale(mids[1], 1.0 / s23 as f64),
                ),
                scale(mids[2], 1.0 / s31 as f64),
            ),
            1.0 / inv,
        ));
        let (v1, v2, v3) = (
            pm(&self.local, p12[0]),
            pm(&self.local, p23[0]),
            pm(&self.local, p31[0]),
        );
        for i in 1..10 {
            for j in 1..(10 - i) {
                let (a, b) = (i as f64 / 10.0, j as f64 / 10.0);
                candidates.push(add(add(scale(v1, a), scale(v2, b)), scale(v3, 1.0 - a - b)));
            }
        }
        for i in 0..3 {
            let side = sides[i];
            let j = at_mid[i];
            let (a, b) = (
                pm(&self.local, side[j.saturating_sub(1)]),
                pm(&self.local, side[(j + 1).min(side.len() - 1)]),
            );
            let t = unit(sub(b, a));
            let inward = [-t[1], t[0]];
            let h = 0.5 * norm(sub(b, a));
            for f in [0.5, 1.0, 1.5] {
                candidates.push(add(mids[i], scale(inward, f * spokes[i] as f64 * h)));
            }
        }
        let rev = |v: &[FpNode]| -> Vec<FpNode> { v.iter().rev().copied().collect() };
        type Candidate = (
            f64,
            Vec<Point>,
            Vec<[FpNode; 4]>,
            Vec<CellSite>,
            [[usize; 2]; 3],
        );
        let mut best: Option<Candidate> = None;
        let block = self.blocks.len();
        for o in candidates {
            let mut lc = self.local.clone();
            let (mut qc, mut sc) = (Vec::new(), Vec::new());
            lc.push(o);
            let centre = FpNode::Local(lc.len() - 1);
            let sp12 = fp_segment(wall, &mut lc, centre, m12, s12);
            let sp23 = fp_segment(wall, &mut lc, centre, m23, s23);
            let sp31 = fp_segment(wall, &mut lc, centre, m31, s31);
            let shapes = [
                fill_block(
                    wall,
                    &mut lc,
                    [&p12[..=s31], &rev(&sp12), &rev(&sp31), &rev(&p31[s23..])],
                    block,
                    &mut qc,
                    &mut sc,
                ),
                fill_block(
                    wall,
                    &mut lc,
                    [&p23[..=s12], &rev(&sp23), &rev(&sp12), &rev(&p12[s31..])],
                    block + 1,
                    &mut qc,
                    &mut sc,
                ),
                fill_block(
                    wall,
                    &mut lc,
                    [&p31[..=s23], &rev(&sp31), &rev(&sp23), &rev(&p23[s12..])],
                    block + 2,
                    &mut qc,
                    &mut sc,
                ),
            ];
            let worst = qc
                .iter()
                .map(|q| quad_scj(q.map(|v| fp_pos(wall, &lc, v))))
                .fold(f64::INFINITY, f64::min);
            if best.as_ref().is_none_or(|b| worst > b.0) {
                best = Some((worst, lc, qc, sc, shapes));
            }
        }
        let (_, lc, qc, sc, shapes) = best.expect("48 candidates");
        self.local = lc;
        self.quads.extend(qc);
        self.sites.extend(sc);
        self.blocks.extend(shapes);
    }
}

/// A block on its four sides `[bottom, right, top, left]` (right and left bottom to top): TFI with
/// arclength-blended parameters, guarded Laplace sweeps, then the D33 Winslow solve when its
/// smallest scaled Jacobian is larger; counterclockwise quads `a`-major with site `block`. Returns
/// the block's cells `a × b`.
fn fill_block(
    wall: &[Point],
    local: &mut Vec<Point>,
    [bottom, right, top, left]: [&[FpNode]; 4],
    block: usize,
    quads: &mut Vec<[FpNode; 4]>,
    sites: &mut Vec<CellSite>,
) -> [usize; 2] {
    let (na, nb) = (bottom.len() - 1, left.len() - 1);
    debug_assert_eq!(top.len(), na + 1);
    debug_assert_eq!(right.len(), nb + 1);
    let p = |v: &[FpNode]| {
        v.iter()
            .map(|x| fp_pos(wall, local, *x))
            .collect::<Vec<Point>>()
    };
    let (pb, pr, pt, pl) = (p(bottom), p(right), p(top), p(left));
    let frac = |q: &[Point]| {
        let mut s = vec![0.0; q.len()];
        for i in 1..q.len() {
            s[i] = s[i - 1] + norm(sub(q[i], q[i - 1]));
        }
        let t = s[q.len() - 1].max(1e-300);
        s.iter().map(|v| v / t).collect::<Vec<f64>>()
    };
    let (xb, xt, el, er) = (frac(&pb), frac(&pt), frac(&pl), frac(&pr));
    let gi = |a: usize, b: usize| a * (nb + 1) + b;
    let mut g = vec![[0.0; 2]; (na + 1) * (nb + 1)];
    for a in 0..=na {
        for b in 0..=nb {
            let (mut xi, mut eta) = (xb[a], el[b]);
            for _ in 0..TFI_PASSES {
                let xi2 = (1.0 - eta) * xb[a] + eta * xt[a];
                let eta2 = (1.0 - xi) * el[b] + xi * er[b];
                xi = xi2;
                eta = eta2;
            }
            let q = add(
                add(scale(pl[b], 1.0 - xi), scale(pr[b], xi)),
                add(scale(pb[a], 1.0 - eta), scale(pt[a], eta)),
            );
            let corr = add(
                add(
                    scale(pb[0], (1.0 - xi) * (1.0 - eta)),
                    scale(pb[na], xi * (1.0 - eta)),
                ),
                add(scale(pt[0], (1.0 - xi) * eta), scale(pt[na], xi * eta)),
            );
            g[gi(a, b)] = sub(q, corr);
        }
    }
    for a in 0..=na {
        g[gi(a, 0)] = pb[a];
        g[gi(a, nb)] = pt[a];
    }
    for b in 0..=nb {
        g[gi(0, b)] = pl[b];
        g[gi(na, b)] = pr[b];
    }
    let worst = |g: &[Point]| {
        let mut w = f64::INFINITY;
        for a in 0..na {
            for b in 0..nb {
                w = w.min(quad_scj([
                    g[gi(a, b)],
                    g[gi(a + 1, b)],
                    g[gi(a + 1, b + 1)],
                    g[gi(a, b + 1)],
                ]));
            }
        }
        w
    };
    for _ in 0..BLOCK_SWEEPS {
        let before = worst(&g);
        let old = g.clone();
        for a in 1..na {
            for b in 1..nb {
                let avg = scale(
                    add(
                        add(old[gi(a - 1, b)], old[gi(a + 1, b)]),
                        add(old[gi(a, b - 1)], old[gi(a, b + 1)]),
                    ),
                    0.25,
                );
                g[gi(a, b)] = add(old[gi(a, b)], scale(sub(avg, old[gi(a, b)]), 0.5));
            }
        }
        if worst(&g) < before.min(BLOCK_SCJ_FLOOR) {
            g = old;
            break;
        }
    }
    if na >= 2 && nb >= 2 {
        let mut kinds = vec![NodeKind::Free; (na + 1) * (nb + 1)];
        for a in 0..=na {
            kinds[gi(a, 0)] = NodeKind::Fixed;
            kinds[gi(a, nb)] = NodeKind::Fixed;
        }
        for b in 0..=nb {
            kinds[gi(0, b)] = NodeKind::Fixed;
            kinds[gi(na, b)] = NodeKind::Fixed;
        }
        let grid = StructuredGrid {
            ni: na + 1,
            nj: nb + 1,
            period: None,
            kinds,
            cell_mask: vec![true; na * nb],
        };
        let diagonal = norm(sub(g[gi(na, nb)], g[gi(0, 0)])).max(1e-12);
        let mut w = g.clone();
        let (mut phi, mut psi) = (vec![0.0; w.len()], vec![0.0; w.len()]);
        let options = EllipticOptions {
            max_steps: BLOCK_WINSLOW_STEPS,
            tolerance: BLOCK_WINSLOW_TOLERANCE,
            length_scale: diagonal,
            untangle_max: BLOCK_WINSLOW_UNTANGLE,
            halvings: BLOCK_WINSLOW_HALVINGS,
            feedback_steps: 0,
        };
        if let Ok(report) = solve(&grid, &mut w, &mut phi, &mut psi, &options, None)
            && report.termination != Termination::UntangleFailed
            && worst(&w) > worst(&g)
        {
            g = w;
        }
    }
    let mut node = vec![FpNode::Wall(0); (na + 1) * (nb + 1)];
    for a in 0..=na {
        node[gi(a, 0)] = bottom[a];
        node[gi(a, nb)] = top[a];
    }
    for b in 0..=nb {
        node[gi(0, b)] = left[b];
        node[gi(na, b)] = right[b];
    }
    for a in 1..na {
        for b in 1..nb {
            local.push(g[gi(a, b)]);
            node[gi(a, b)] = FpNode::Local(local.len() - 1);
        }
    }
    for a in 0..na {
        for b in 0..nb {
            quads.push([
                node[gi(a, b)],
                node[gi(a + 1, b)],
                node[gi(a + 1, b + 1)],
                node[gi(a, b + 1)],
            ]);
            sites.push(CellSite::Core { block, a, b });
        }
    }
    [na, nb]
}

/// The planned prisms of the gap's `openfoam` bound: `margin ×` the heights the gap's first layers
/// need. At the blade-end surface the passage and ring cells are interior (coupled on both
/// spanwise faces) and the footprint cells sit on the blade-end wall; at the endwall every cell is
/// wall-adjacent with its second layer interior (§3). Cells whose prism passes at no height are
/// counted, and the law proceeds.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct GapBound {
    /// First gap layer (and last blade layer) at the blade-end surface.
    pub blade_end_m: f64,
    /// Endwall first layer of the gap.
    pub endwall_m: f64,
    pub margin: f64,
    pub impossible: usize,
}

/// The bound of the solved end section `end_points` (in `numbering`) with the butterfly `bf`.
pub fn gap_bound(
    numbering: &Numbering,
    end_points: &[Point3],
    end: GapEnd,
    end_map: &PlaneMap,
    bf: &Butterfly,
    growth: f64,
    margin: f64,
) -> GapBound {
    let i_max = numbering.layout.i_max;
    let radial = |p: Point3| {
        let r = p.x.hypot(p.y);
        let d = Point3::new(p.x / r, p.y / r, 0.0);
        match end {
            GapEnd::Tip => d,
            GapEnd::Hub => d * -1.0,
        }
    };
    let local: Vec<Point3> = bf.local.iter().map(|q| end_map.inverse(*q)).collect();
    let fp = |node: FpNode| match node {
        FpNode::Wall(k) => end_points[numbering.ring(k, 0)],
        FpNode::Local(i) => local[i],
    };
    let (mut blade_end, mut endwall, mut impossible) = (0.0_f64, 0.0_f64, 0usize);
    let mut take = |base: [Point3; 4], uncoupled: [bool; 4], on_wall_at_end: bool| {
        let dirs = base.map(radial);
        let at_end = min_prism_height(base, dirs, on_wall_at_end, uncoupled);
        let wall = min_prism_height(base, dirs, true, uncoupled);
        let interior = min_prism_height(base, dirs, false, uncoupled);
        match (at_end, wall, interior) {
            (Some(e), Some(w), Some(i)) => {
                blade_end = blade_end.max(e);
                endwall = endwall.max(w.max(i / growth));
            }
            _ => impossible += 1,
        }
    };
    for (c, q) in numbering.quads.iter().enumerate() {
        let uncoupled = match numbering.passage_cell[c] {
            Some((i, _)) => [false, i + 1 == i_max, false, i == 0],
            None => [false; 4],
        };
        take(q.map(|v| end_points[v]), uncoupled, false);
    }
    for q in &bf.quads {
        take(q.map(fp), [false; 4], true);
    }
    GapBound {
        blade_end_m: margin * blade_end,
        endwall_m: margin * endwall,
        margin,
        impossible,
    }
}

/// The smallest OpenFOAM interpolation weight `min(d_o, d_n) / (d_o + d_n)` (`d` the distances of
/// the two quads' area centroids from the edge's line) over the footprint's internal edges and the
/// wall line, each inner first-layer quad against the outer ring's first cell of `end` (v4 §4).
/// The gap cells are prisms of these quads, so their lateral faces carry these weights.
pub fn footprint_min_weight(bf: &Butterfly, end: &BladeEnd) -> f64 {
    let n = bf.wall.len();
    let centroid = |p: [Point; 4]| {
        let (mut a, mut cx, mut cy) = (0.0, 0.0, 0.0);
        for k in 0..4 {
            let (q, r) = (p[k], p[(k + 1) % 4]);
            let c = cross(q, r);
            a += c;
            cx += (q[0] + r[0]) * c;
            cy += (q[1] + r[1]) * c;
        }
        if a.abs() < 1e-300 {
            scale(add(add(p[0], p[1]), add(p[2], p[3])), 0.25)
        } else {
            [cx / (3.0 * a), cy / (3.0 * a)]
        }
    };
    let key = |v: FpNode| match v {
        FpNode::Wall(k) => (0usize, k),
        FpNode::Local(i) => (1usize, i),
    };
    type Edge = ((usize, usize), (usize, usize));
    let mut edges: BTreeMap<Edge, Vec<Point>> = BTreeMap::new();
    let mut ends: BTreeMap<Edge, (Point, Point)> = BTreeMap::new();
    for q in &bf.quads {
        let p = q.map(|v| bf.at(v));
        let c = centroid(p);
        for e in 0..4 {
            let (a, b) = (key(q[e]), key(q[(e + 1) % 4]));
            let k = if a < b { (a, b) } else { (b, a) };
            edges.entry(k).or_default().push(c);
            ends.insert(k, (p[e], p[(e + 1) % 4]));
        }
    }
    for k in 0..n {
        let k1 = (k + 1) % n;
        let p = [
            end.wall[k],
            end.wall[k1],
            end.first_layer[k1],
            end.first_layer[k],
        ];
        let (a, b) = ((0usize, k), (0usize, k1));
        let e = if a < b { (a, b) } else { (b, a) };
        edges.entry(e).or_default().push(centroid(p));
    }
    let mut worst = 1.0_f64;
    for (k, cs) in &edges {
        if cs.len() != 2 {
            continue;
        }
        let (a, b) = ends[k];
        let mid = scale(add(a, b), 0.5);
        let t = unit(sub(b, a));
        let normal = [-t[1], t[0]];
        let (d0, d1) = (
            dot(sub(cs[0], mid), normal).abs(),
            dot(sub(cs[1], mid), normal).abs(),
        );
        worst = worst.min(d0.min(d1) / (d0 + d1).max(1e-300));
    }
    worst
}

/// The gap layers' cells planned at the fractions `xi` before the build (v4 §4): the end section's
/// passage and ring cells and the footprint's, between consecutive gap surfaces, with the coupling
/// [`assemble`] gives them (passage cells uncoupled at the inlet and outlet; the endwall, and the
/// blade-end wall under the footprint, outside the determinant).
#[allow(clippy::too_many_arguments)]
pub fn gap_prisms(
    frame: &RowFrame,
    numbering: &Numbering,
    end_points: &[Point3],
    end: GapEnd,
    gap_m: f64,
    xi: &[f64],
    end_map: &PlaneMap,
    bf: &Butterfly,
) -> Vec<StackedCell> {
    let n = xi.len() - 1;
    let i_max = numbering.layout.i_max;
    let local: Vec<Point3> = bf.local.iter().map(|q| end_map.inverse(*q)).collect();
    let place = |p: Point3, x: f64| at_radius(p, gap_radius(frame, end, gap_m, p.z, x));
    let fp = |node: FpNode| match node {
        FpNode::Wall(k) => end_points[numbering.ring(k, 0)],
        FpNode::Local(i) => local[i],
    };
    let mut out = Vec::with_capacity(n * (numbering.quads.len() + bf.quads.len()));
    for layer in 0..n {
        // Base and top fractions, hub to casing, with the end flags `assemble` sets.
        let (xb, xt, skip_base, skip_top, fp_skip_base, fp_skip_top) = match end {
            GapEnd::Tip => (
                xi[layer],
                xi[layer + 1],
                false,
                layer + 1 == n,
                layer == 0,
                layer + 1 == n,
            ),
            GapEnd::Hub => (
                xi[n - layer],
                xi[n - layer - 1],
                layer == 0,
                false,
                layer == 0,
                layer + 1 == n,
            ),
        };
        for (c, q) in numbering.quads.iter().enumerate() {
            let (site, uncoupled) = match (numbering.passage_cell[c], numbering.ring_cell[c]) {
                (Some((i, j)), _) => (
                    CellSite::Passage { i, j },
                    [false, i + 1 == i_max, false, i == 0],
                ),
                (_, Some((k, l))) => (CellSite::Ring { k, l }, [false; 4]),
                _ => unreachable!("every quad is a ring or a passage cell"),
            };
            out.push(StackedCell {
                layer,
                site,
                base: q.map(|v| place(end_points[v], xb)),
                top: q.map(|v| place(end_points[v], xt)),
                skip_base,
                skip_top,
                uncoupled,
            });
        }
        for (q, site) in bf.quads.iter().zip(&bf.sites) {
            out.push(StackedCell {
                layer,
                site: *site,
                base: q.map(|v| place(fp(v), xb)),
                top: q.map(|v| place(fp(v), xt)),
                skip_base: fp_skip_base,
                skip_top: fp_skip_top,
                uncoupled: [false; 4],
            });
        }
    }
    out
}

/// One candidate of the `openfoam` footprint choice (ARCHITECTURE.md §7.4): its inner ring, its smallest planar
/// interpolation weight ([`footprint_min_weight`]) and the sliver test of its planned gap prisms at
/// the determinant threshold, `None` when a heavier candidate passed before it was reached.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FootprintCandidate {
    pub inset: f64,
    pub inner_layers: usize,
    pub min_weight: f64,
    pub prisms: Option<SliverReport>,
    /// Its nose blocks.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub noses: usize,
}

fn is_zero(n: &usize) -> bool {
    *n == 0
}

/// The `openfoam` footprint choice (ARCHITECTURE.md §7.4): the graded footprint with `L_f = law_layers, …, 2`
/// inner layers, then the chunky one, in candidate order; the chosen is the one with the largest
/// weight whose planned gap prisms all pass (the earliest on a tie), else the chunky footprint.
/// The candidates' prisms are tested in decreasing weight up to the first that passes.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FootprintChoice {
    pub law_layers: usize,
    pub candidates: Vec<FootprintCandidate>,
    pub chosen: usize,
    /// The gap layers' spacing cap the chosen candidate passes with, when no candidate passes
    /// under the row's span cap (E6, D73); omitted when unused.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gap_cap_m: Option<f64>,
}

/// The gap's first spacings from a bound, each at least the row's endwall first layer `h_end`.
fn bound_spacings(bound: &GapBound, h_end: f64) -> (f64, f64) {
    (bound.blade_end_m.max(h_end), bound.endwall_m.max(h_end))
}

/// The solved end section the `openfoam` bound and the footprint choice read: its numbering, its
/// points in 3-D, its plane map, the end, the gap and the law's inputs.
struct EndSection<'a> {
    frame: &'a RowFrame,
    numbering: &'a Numbering,
    points: &'a [Point3],
    map: &'a PlaneMap,
    end: GapEnd,
    gap_m: f64,
    growth: f64,
    margin: f64,
    endwall_first_layer_m: f64,
    span_cap_m: f64,
}

impl EndSection<'_> {
    fn bound(&self, bf: &Butterfly) -> GapBound {
        gap_bound(
            self.numbering,
            self.points,
            self.end,
            self.map,
            bf,
            self.growth,
            self.margin,
        )
    }

    /// The sliver test of `bf`'s planned gap prisms under its own bound and gap law.
    fn prisms(&self, bf: &Butterfly, bound: &GapBound) -> SliverReport {
        self.prisms_capped(bf, bound, self.span_cap_m)
    }

    /// [`EndSection::prisms`] with the gap layers capped at `cap`.
    fn prisms_capped(&self, bf: &Butterfly, bound: &GapBound, cap: f64) -> SliverReport {
        let (h_blade_end, h_wall) = bound_spacings(bound, self.endwall_first_layer_m);
        let xi = gap_fractions(self.gap_m, h_blade_end, h_wall, self.growth, cap);
        let prisms = gap_prisms(
            self.frame,
            self.numbering,
            self.points,
            self.end,
            self.gap_m,
            &xi,
            self.map,
            bf,
        );
        sliver_test(&prisms, DETERMINANT_THRESHOLD)
    }
}

/// The thinner single-layer insets tried when no v4 candidate passes (order 067 E8): a single
/// inner layer of depth δ against the outer ring's first cell h has the wall-line weight
/// ≈ h / (h + δ), which clears 0.05 only when δ ≤ 19 h.
pub const THIN_CHUNKY_INSETS: [f64; 3] = [0.10, 0.07, 0.05];

/// The gap-layer caps tried when no candidate passes under the row's span cap, as fractions of it
/// (E6, D73).
pub const GAP_CAP_FRACTIONS: [f64; 4] = [0.75, 0.5, 0.35, 0.25];

/// Choose the `openfoam` footprint (v4 §4, order 067 E8 and E6) among the butterflies `build`
/// returns for the graded inner ring at the law's count and each count below it to two, then the
/// chunky ring: the chosen butterfly, its bound and the record. When none of them passes its
/// planned gap prisms at the row's span cap, single-layer rings at [`THIN_CHUNKY_INSETS`] join
/// the test, best planar weight first; when none of either set passes, the best-weight candidate
/// that passes with the gap layers capped at a [`GAP_CAP_FRACTIONS`] fraction of the span cap;
/// when none passes that either, the chunky ring with its [`nose_block`]s at the gap layers of the
/// chunky ring's bound, at the span cap and then at each cap fraction (order 097).
fn choose_footprint(
    section: &EndSection<'_>,
    blade_end: &BladeEnd,
    mut build: impl FnMut(InnerRing) -> Result<Butterfly, StackError>,
) -> Result<(Butterfly, GapBound, FootprintChoice), StackError> {
    let graded = build(InnerRing::GRADED)?;
    let law_layers = graded.inner_layers;
    let mut built = vec![graded];
    for layers in (2..law_layers).rev() {
        built.push(build(InnerRing {
            layers: Some(layers),
            ..InnerRing::GRADED
        })?);
    }
    built.push(build(InnerRing::CHUNKY)?);
    let chunky = built.len() - 1;
    let candidate = |bf: &Butterfly| FootprintCandidate {
        inset: bf.inset,
        inner_layers: bf.inner_layers,
        min_weight: footprint_min_weight(bf, blade_end),
        prisms: None,
        noses: bf.noses.len(),
    };
    let mut candidates: Vec<FootprintCandidate> = built.iter().map(candidate).collect();
    let by_weight = |candidates: &[FootprintCandidate], range: std::ops::Range<usize>| {
        let mut order: Vec<usize> = range.collect();
        order.sort_by(|a, b| {
            candidates[*b]
                .min_weight
                .total_cmp(&candidates[*a].min_weight)
        });
        order
    };
    let mut chunky_bound = None;
    let mut test = |order: &[usize],
                    built: &[Butterfly],
                    candidates: &mut [FootprintCandidate]|
     -> Option<(usize, GapBound)> {
        for &c in order {
            let bound = section.bound(&built[c]);
            let report = section.prisms(&built[c], &bound);
            let passed = report.failed == 0;
            candidates[c].prisms = Some(report);
            if passed {
                return Some((c, bound));
            }
            if c == chunky {
                chunky_bound = Some(bound);
            }
        }
        None
    };
    let v4 = by_weight(&candidates, 0..built.len());
    let mut chosen = test(&v4, &built, &mut candidates);
    if chosen.is_none() {
        for inset in THIN_CHUNKY_INSETS {
            let bf = build(InnerRing {
                inset,
                ..InnerRing::CHUNKY
            })?;
            candidates.push(candidate(&bf));
            built.push(bf);
        }
        let thin = by_weight(&candidates, chunky + 1..built.len());
        chosen = test(&thin, &built, &mut candidates);
    }
    let mut gap_cap_m = None;
    if chosen.is_none() {
        'search: for &c in &by_weight(&candidates, 0..built.len()) {
            let bound = section.bound(&built[c]);
            for fraction in GAP_CAP_FRACTIONS {
                let cap = fraction * section.span_cap_m;
                if section.prisms_capped(&built[c], &bound, cap).failed == 0 {
                    chosen = Some((c, bound));
                    gap_cap_m = Some(cap);
                    break 'search;
                }
            }
        }
    }
    if chosen.is_none() {
        let bound = chunky_bound.expect("every candidate is tested when none passes");
        let (h_blade_end, h_wall) = bound_spacings(&bound, section.endwall_first_layer_m);
        let xi = gap_fractions(
            section.gap_m,
            h_blade_end,
            h_wall,
            section.growth,
            section.span_cap_m,
        );
        let mut bf = build(InnerRing::CHUNKY)?;
        if nose_block(&mut bf, NoseHeights::of(&xi, section.gap_m)) > 0 {
            candidates.push(candidate(&bf));
            built.push(bf);
            let c = built.len() - 1;
            let bound = section.bound(&built[c]);
            let report = section.prisms(&built[c], &bound);
            let passed = report.failed == 0;
            candidates[c].prisms = Some(report);
            if passed {
                chosen = Some((c, bound));
            } else {
                for fraction in GAP_CAP_FRACTIONS {
                    let cap = fraction * section.span_cap_m;
                    if section.prisms_capped(&built[c], &bound, cap).failed == 0 {
                        chosen = Some((c, bound));
                        gap_cap_m = Some(cap);
                        break;
                    }
                }
            }
        }
    }
    let (chosen, bound) = match chosen {
        Some(choice) => choice,
        None => (
            chunky,
            chunky_bound.expect("every candidate is tested when none passes"),
        ),
    };
    let butterfly = built.swap_remove(chosen);
    Ok((
        butterfly,
        bound,
        FootprintChoice {
            law_layers,
            candidates,
            chosen,
            gap_cap_m,
        },
    ))
}

/// Wall time of the gap's planning (seconds): the end span (and, for the `openfoam` bound, its
/// solve, and the footprint choice's planned prisms), the butterflies, and the gap law with the
/// blade region's re-spacing.
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct GapTimings {
    pub plan_s: f64,
    pub butterfly_s: f64,
    /// End-section solves of the `openfoam` bound (0 or 1).
    pub end_section_solves: usize,
    /// The butterflies built (the `openfoam` footprint choice's candidates, else one), their quads
    /// summed, and the candidates whose planned gap prisms were tested.
    pub butterflies: usize,
    pub footprint_quads: usize,
    pub prism_tests: usize,
}

/// One located value of the near-edge screen: ρ of the inner first-layer cell `(k, 0)`, its site
/// and the midpoint of its wall interval on the blade-end surface.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct NearEdgeCell {
    pub rho: f64,
    pub site: CellSite,
    pub location_m: Point3,
}

/// The near-edge screen of a footprint (D64, ARCHITECTURE.md §7.4), recorded and not gated: ρ(k), the depth of
/// the inner ring's first cell `(k, 0)` across the blade edge (its planar area over its wall
/// interval) over the gap's first layer at the blade end. At the LE apex (the LE end's wall node
/// farthest from the TE end's midpoint) and its minimum over the ends' cells: `(k, 0)` for every
/// wall node `k` of an end, `c3 … c0` at the LE and `c1 … c2` at the TE; each cell runs from its
/// node to the next, so an end's last cell is the first beyond `c0` or `c2`, the range the screen
/// was validated on (the first strictly smaller value wins, LE before TE).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct NearEdge {
    pub apex: NearEdgeCell,
    pub ends_min: NearEdgeCell,
}

/// The near-edge screen of `bf` under the gap's first layer `h_gap`, its cells located through
/// the blade-end span's plane `map`.
fn near_edge(bf: &Butterfly, h_gap: f64, map: &PlaneMap) -> NearEdge {
    let (wall, n) = (&bf.wall, bf.wall.len());
    // `local[k]` is column `k`'s first inner node (its core boundary node for a single layer).
    let rho = |k: usize| {
        let k1 = (k + 1) % n;
        quad_area([wall[k], wall[k1], bf.local[k1], bf.local[k]])
            / norm(sub(wall[k1], wall[k])).max(1e-300)
            / h_gap
    };
    let cell = |k: usize| NearEdgeCell {
        rho: rho(k),
        site: CellSite::Inner { k, l: 0 },
        location_m: map.inverse(scale(add(wall[k], wall[(k + 1) % n]), 0.5)),
    };
    let [c0, c1, c2, c3] = bf.corners;
    let run = |a: usize, b: usize| (0..=(b + n - a) % n).map(move |j| (a + j) % n);
    let te_mid = scale(add(wall[c1], wall[c2]), 0.5);
    let distance = |k: usize| norm(sub(wall[k], te_mid));
    let apex = run(c3, c0).fold(c3, |best, k| {
        if distance(k) > distance(best) {
            k
        } else {
            best
        }
    });
    let low = run(c3, c0)
        .chain(run(c1, c2))
        .fold(c3, |best, k| if rho(k) < rho(best) { k } else { best });
    NearEdge {
        apex: cell(apex),
        ends_min: cell(low),
    }
}

/// The gap decided before any 3-D coordinate: its end, the butterfly on the blade-end span, the
/// layers and both first spacings, and the bound that set them under `openfoam`.
#[derive(Debug, Clone)]
pub struct GapPlan {
    pub end: GapEnd,
    pub gap_m: f64,
    /// ξ of the gap surfaces, 0 at the blade end to 1 at the endwall.
    pub fractions: Vec<f64>,
    pub blade_end_spacing_m: f64,
    pub endwall_spacing_m: f64,
    pub bound: Option<GapBound>,
    /// The blade-end span's wall and ring the butterfly was built on (the built end span must
    /// reproduce them).
    pub blade_end: BladeEnd,
    pub butterfly: Butterfly,
    /// The butterfly's near-edge screen under the blade-end spacing.
    pub near_edge: NearEdge,
    /// The `openfoam` footprint choice under the bound rule.
    pub footprint_choice: Option<FootprintChoice>,
    /// Largest ratio of adjacent spanwise layers through the gap, the step across the blade-end
    /// surface included.
    pub expansion_max: f64,
    pub timings: GapTimings,
}

impl GapPlan {
    pub fn layers(&self) -> usize {
        self.fractions.len() - 1
    }
}

/// The recorded gap of a row: its end, layers, fractions and first spacings, the expansion, the
/// `openfoam` planned-prism bound (the feasibility record before generation), the footprint with
/// its near-edge screen and `openfoam` choice, and the gap cells' per-layer sliver test after it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct GapRecord {
    pub end: GapEnd,
    pub gap_m: f64,
    pub layers: usize,
    /// ξ of the gap surfaces, 0 at the blade end to 1 at the endwall.
    pub fractions: Vec<f64>,
    pub blade_end_spacing_m: f64,
    pub endwall_spacing_m: f64,
    pub expansion_max: f64,
    pub bound: Option<GapBound>,
    pub footprint: FootprintRecord,
    pub near_edge: NearEdge,
    pub footprint_choice: Option<FootprintChoice>,
    pub sliver: Option<SliverReport>,
}

impl GapRecord {
    pub fn new(plan: &GapPlan, sliver: Option<SliverReport>) -> Self {
        Self {
            end: plan.end,
            gap_m: plan.gap_m,
            layers: plan.layers(),
            fractions: plan.fractions.clone(),
            blade_end_spacing_m: plan.blade_end_spacing_m,
            endwall_spacing_m: plan.endwall_spacing_m,
            expansion_max: plan.expansion_max,
            bound: plan.bound,
            footprint: plan.butterfly.record(),
            near_edge: plan.near_edge,
            footprint_choice: plan.footprint_choice.clone(),
            sliver,
        }
    }
}

/// What the gap's planning reads of the row's plan.
pub(crate) struct GapInputs<'a> {
    pub frame: &'a RowFrame,
    pub layout: &'a RowLayout,
    pub law: &'a SpacingLaw,
    pub oh: &'a OhParams,
    pub c2_controls: &'a [(f64, C2State)],
    pub tolerance_master: f64,
    pub profile: QualityProfile,
    /// The endwall margin of the `openfoam` bound rule; `None` under the law's first layers.
    pub bound_margin: Option<f64>,
    /// The row's endwall first layer.
    pub endwall_first_layer_m: f64,
    pub blade_height_m: f64,
    pub span_cap_m: f64,
    pub ends: EqualEnds,
    /// The spec's near-edge first factor under `su2`; `None`: [`NEAR_EDGE_FIRST`].
    pub near_edge_first_factor: Option<f64>,
    /// The spec's near-edge end arclength (m) under `su2`; `None`: [`MIN_END_WIDTH`] × the law's
    /// LE/TE spacing at factor 1.
    pub near_edge_end_arc_m: Option<f64>,
}

/// Plan the gap of `end` (`gap_m`) and re-space the blade fractions `etas` to meet it (§2.8, §3):
/// the butterfly on the blade-end span's wall and ring (the near-edge ring under `su2`, its ends at
/// least [`MIN_END_WIDTH`] × the law's LE/TE spacing at factor 1 of wall arclength, v5 §2–§3; the
/// chunky ring under `openfoam`); under the bound rule the end span solved (frozen interpolated
/// C2, the master tolerance) for the planned prisms, and under `openfoam` the footprint chosen by
/// them (v4 §4); then the gap law and the footprint's near-edge screen.
pub(crate) fn plan(
    inputs: &GapInputs<'_>,
    end: GapEnd,
    gap_m: f64,
    etas: &mut Vec<f64>,
) -> Result<GapPlan, StackError> {
    let start = Instant::now();
    let eta = end.eta();
    let growth = inputs.law.growth;
    let span = SpanSection::new(inputs.frame, eta).map_err(at_span(eta))?;
    let fixed = inputs.layout.fixed_at(eta);
    let params = OhParams {
        c2_steps: 0,
        tolerance: inputs.tolerance_master,
        ..*inputs.oh
    };
    let wall = plan_wall_with(&span.section, inputs.law, &params, &fixed).map_err(at_span(eta))?;
    let ring = plan_ring_with(&span.section, &wall, &params, &fixed).map_err(at_span(eta))?;
    let blade_end = BladeEnd::of(&wall, &ring);
    let (mut butterfly_s, mut butterflies, mut footprint_quads) = (0.0, 0, 0);
    let mut build = |inner: InnerRing| {
        let timer = Instant::now();
        let inner = InnerRing {
            ends: inputs.ends,
            ..inner
        };
        let bf = butterfly(&blade_end, inner, growth).map_err(|reason| {
            StackError::Footprint(Box::new(FootprintRefusal {
                end,
                eta,
                wall_nodes: blade_end.wall.len(),
                reason,
            }))
        })?;
        butterfly_s += timer.elapsed().as_secs_f64();
        butterflies += 1;
        footprint_quads += bf.quads.len();
        Ok::<Butterfly, StackError>(bf)
    };
    let profile_ring = match inputs.profile {
        QualityProfile::Su2 => InnerRing {
            first_factor: inputs.near_edge_first_factor.unwrap_or(NEAR_EDGE_FIRST),
            end_arc_m: Some(
                inputs
                    .near_edge_end_arc_m
                    .unwrap_or(MIN_END_WIDTH as f64 * inputs.law.le_te_m * inputs.law.factor),
            ),
            ..InnerRing::NEAR_EDGE
        },
        QualityProfile::Openfoam => InnerRing::CHUNKY,
    };
    let h_end = inputs.endwall_first_layer_m;
    let (butterfly, h_blade_end, h_wall, bound, footprint_choice, solves) =
        match inputs.bound_margin {
            None => (build(profile_ring)?, h_end, h_end, None, None, 0),
            Some(margin) => {
                let counts = plan_counts_with(&span.section, &wall, &ring, &params, &fixed)
                    .map_err(at_span(eta))?;
                let initial = initial_grid(&span.section, &wall, &ring, &counts);
                let state = c2_at(inputs.c2_controls, eta);
                let (grid, _) = solve_grid_warm(
                    &span.section,
                    &params,
                    OhPlan { wall, ring, counts },
                    initial,
                    Warm {
                        c2: Some(&state),
                        ..Warm::default()
                    },
                )
                .map_err(at_span(eta))?;
                unfolded(&grid, FoldedSolve::EndSection, eta)?;
                let lay = grid.passage_initial.plan.layout;
                let numbering = Numbering::new(lay, grid.ring.nodes, grid.ring.layers);
                let end_points: Vec<Point3> = numbering
                    .planar_points(&grid)
                    .iter()
                    .map(|q| span.map.inverse(*q))
                    .collect();
                let section = EndSection {
                    frame: inputs.frame,
                    numbering: &numbering,
                    points: &end_points,
                    map: &span.map,
                    end,
                    gap_m,
                    growth,
                    margin: margin.max(HEIGHT_MARGIN),
                    endwall_first_layer_m: h_end,
                    span_cap_m: inputs.span_cap_m,
                };
                let (butterfly, bound, choice) = match inputs.profile {
                    QualityProfile::Su2 => {
                        let butterfly = build(profile_ring)?;
                        let bound = section.bound(&butterfly);
                        (butterfly, bound, None)
                    }
                    QualityProfile::Openfoam => {
                        let (butterfly, bound, choice) =
                            choose_footprint(&section, &blade_end, &mut build)?;
                        (butterfly, bound, Some(choice))
                    }
                };
                let (h_blade_end, h_wall) = bound_spacings(&bound, h_end);
                (butterfly, h_blade_end, h_wall, Some(bound), choice, 1)
            }
        };
    let prism_tests = footprint_choice.as_ref().map_or(0, |choice| {
        choice
            .candidates
            .iter()
            .filter(|candidate| candidate.prisms.is_some())
            .count()
    });
    let screen = near_edge(&butterfly, h_blade_end, &span.map);
    // The blade region keeps the row's endwall spacing at its free end and takes the gap's blade-end
    // spacing at the gap end.
    let (height, cap) = (inputs.blade_height_m, inputs.span_cap_m);
    if (h_blade_end - h_end).abs() > 1e-15 {
        let (h0, h1) = match end {
            GapEnd::Tip => (h_end, h_blade_end),
            GapEnd::Hub => (h_blade_end, h_end),
        };
        let n = icount(seg_count(height, Some(h0), Some(h1), growth, cap));
        *etas = seg_nodes(height, n, Some(h0), Some(h1), growth, cap);
    }
    let gap_cap = footprint_choice
        .as_ref()
        .and_then(|choice| choice.gap_cap_m)
        .unwrap_or(cap);
    let fractions = gap_fractions(gap_m, h_blade_end, h_wall, growth, gap_cap);
    let expansion_max = {
        let h: Vec<f64> = fractions
            .windows(2)
            .map(|w| (w[1] - w[0]) * gap_m)
            .collect();
        let mut worst: f64 = 1.0;
        for w in h.windows(2) {
            worst = worst.max(w[1] / w[0]).max(w[0] / w[1]);
        }
        let hb = match end {
            GapEnd::Tip => (etas[etas.len() - 1] - etas[etas.len() - 2]) * height,
            GapEnd::Hub => (etas[1] - etas[0]) * height,
        };
        worst.max(hb / h[0]).max(h[0] / hb)
    };
    let timings = GapTimings {
        plan_s: start.elapsed().as_secs_f64() - butterfly_s,
        butterfly_s,
        end_section_solves: solves,
        butterflies,
        footprint_quads,
        prism_tests,
    };
    Ok(GapPlan {
        end,
        gap_m,
        fractions,
        blade_end_spacing_m: h_blade_end,
        endwall_spacing_m: h_wall,
        bound,
        blade_end,
        butterfly,
        near_edge: screen,
        footprint_choice,
        expansion_max,
        timings,
    })
}

/// The assembled stack with its gap: points (levels hub to casing, `[level n2 + p]`, then the
/// footprint nodes of each footprint level in ascending level order), cells layer by layer
/// (passage and ring quads, then the footprint quads on the footprint layers), the patches, and,
/// under `openfoam`, every cell with its coupling split into the blade region (layers counted
/// from the blade's first span) and the gap.
#[derive(Debug, Clone)]
pub struct GapStack {
    pub levels: usize,
    pub points: Vec<Point3>,
    pub cells: Vec<[usize; 8]>,
    pub patches: Vec<StackPatch>,
    pub blade_cells: Vec<StackedCell>,
    pub gap_cells: Vec<StackedCell>,
}

/// One spanwise node surface of the gap stack.
#[derive(Debug, Clone, Copy, PartialEq)]
enum Level {
    /// Blade span `k`.
    Blade(usize),
    /// Gap surface `ξ`.
    Gap(f64),
}

/// Radius of gap surface `ξ` at axial `z` beyond the blade end `end`.
fn gap_radius(frame: &RowFrame, end: GapEnd, gap_m: f64, z: f64, xi: f64) -> f64 {
    let family = &frame.blade.family;
    match end {
        GapEnd::Tip => family.radius(z, 1.0) + xi * gap_m,
        GapEnd::Hub => family.radius(z, 0.0) - xi * gap_m,
    }
}

fn at_radius(p: Point3, r: f64) -> Point3 {
    let theta = p.y.atan2(p.x);
    let (s, c) = sin_cos(theta);
    Point3::new(r * c, r * s, p.z)
}

/// Assemble the blade stack `blade_points` (`[k n2 + p]`) with the gap of `gap`, the butterfly
/// mapped by the blade-end span's plane `end_map`; `coupling` keeps every cell for the sliver test.
pub fn assemble(
    frame: &RowFrame,
    numbering: &Numbering,
    blade_points: Vec<Point3>,
    gap: &GapPlan,
    end_map: &PlaneMap,
    coupling: bool,
) -> GapStack {
    let n2 = numbering.points;
    let blade_spans = blade_points.len() / n2;
    let (end, gap_m, xi, bf) = (gap.end, gap.gap_m, &gap.fractions, &gap.butterfly);
    let n_gap = xi.len() - 1;
    let angle = pitch_angle(frame.n_blades());
    let levels: Vec<Level> = match end {
        GapEnd::Tip => (0..blade_spans)
            .map(Level::Blade)
            .chain(xi[1..].iter().map(|x| Level::Gap(*x)))
            .collect(),
        GapEnd::Hub => xi[1..]
            .iter()
            .rev()
            .map(|x| Level::Gap(*x))
            .chain((0..blade_spans).map(Level::Blade))
            .collect(),
    };
    let (end_span, blade_end_level, blade_offset) = match end {
        GapEnd::Tip => (blade_spans - 1, blade_spans - 1, 0),
        GapEnd::Hub => (0, n_gap, n_gap),
    };
    let mut points = Vec::with_capacity(levels.len() * n2 + (n_gap + 1) * bf.local.len());
    {
        let end_points = &blade_points[end_span * n2..(end_span + 1) * n2];
        for level in &levels {
            match *level {
                Level::Blade(k) => points.extend_from_slice(&blade_points[k * n2..(k + 1) * n2]),
                Level::Gap(x) => {
                    let start = points.len();
                    points.extend(
                        end_points
                            .iter()
                            .map(|p| at_radius(*p, gap_radius(frame, end, gap_m, p.z, x))),
                    );
                    for [a, b] in &numbering.periodic_pairs {
                        points[start + b] = rotate_about_z(points[start + a], angle);
                    }
                }
            }
        }
    }
    drop(blade_points);
    // Footprint levels from the blade end outward, their nodes in ascending level order.
    let footprint: Vec<usize> = match end {
        GapEnd::Tip => (blade_end_level..levels.len()).collect(),
        GapEnd::Hub => (0..=blade_end_level).collect(),
    };
    let level_xi = |level: usize| match levels[level] {
        Level::Gap(x) => x,
        Level::Blade(_) => 0.0,
    };
    let local_on_end: Vec<Point3> = bf.local.iter().map(|q| end_map.inverse(*q)).collect();
    let n_fp = bf.local.len();
    let fp_base = points.len();
    let mut fp_index = vec![usize::MAX; levels.len()];
    for (slot, &level) in footprint.iter().enumerate() {
        fp_index[level] = fp_base + slot * n_fp;
        let x = level_xi(level);
        points.extend(
            local_on_end
                .iter()
                .map(|p| at_radius(*p, gap_radius(frame, end, gap_m, p.z, x))),
        );
    }
    let at = |level: usize, p: usize| level * n2 + p;
    let fp_label = |level: usize, node: FpNode| match node {
        FpNode::Wall(k) => at(level, numbering.ring(k, 0)),
        FpNode::Local(i) => fp_index[level] + i,
    };
    // Orientation from one passage cell of the first layer.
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
    let flip = hex_volume(&points, &probe_cell) < 0.0;
    let orient = |q: [usize; 4]| {
        if flip { [q[0], q[3], q[2], q[1]] } else { q }
    };
    let layers = levels.len() - 1;
    let is_blade_layer = |layer: usize| {
        matches!(levels[layer], Level::Blade(_)) && matches!(levels[layer + 1], Level::Blade(_))
    };
    let i_max = numbering.layout.i_max;
    let mut cells = Vec::with_capacity(layers * numbering.quads.len() + n_gap * bf.quads.len());
    let (mut blade_cells, mut gap_cells) = (Vec::new(), Vec::new());
    for layer in 0..layers {
        let blade_layer = is_blade_layer(layer);
        for (c, q) in numbering.quads.iter().enumerate() {
            let o = orient(*q);
            cells.push([
                at(layer, o[0]),
                at(layer, o[1]),
                at(layer, o[2]),
                at(layer, o[3]),
                at(layer + 1, o[0]),
                at(layer + 1, o[1]),
                at(layer + 1, o[2]),
                at(layer + 1, o[3]),
            ]);
            if coupling {
                let (site, uncoupled) = match (numbering.passage_cell[c], numbering.ring_cell[c]) {
                    (Some((i, j)), _) => (
                        CellSite::Passage { i, j },
                        [false, i + 1 == i_max, false, i == 0],
                    ),
                    (_, Some((k, l))) => (
                        CellSite::Ring { k, l },
                        [false, false, false, l == 0 && blade_layer],
                    ),
                    _ => unreachable!("every quad is a ring or a passage cell"),
                };
                let cell = StackedCell {
                    layer: if blade_layer {
                        layer - blade_offset
                    } else {
                        layer
                    },
                    site,
                    base: q.map(|v| points[at(layer, v)]),
                    top: q.map(|v| points[at(layer + 1, v)]),
                    skip_base: layer == 0,
                    skip_top: layer + 1 == layers,
                    uncoupled,
                };
                if blade_layer {
                    blade_cells.push(cell);
                } else {
                    gap_cells.push(cell);
                }
            }
        }
        let (lo, hi) = (layer, layer + 1);
        if fp_index[lo] != usize::MAX && fp_index[hi] != usize::MAX {
            for (q, site) in bf.quads.iter().zip(&bf.sites) {
                let base = q.map(|v| fp_label(lo, v));
                let top = q.map(|v| fp_label(hi, v));
                let (ob, ot) = (orient(base), orient(top));
                cells.push([ob[0], ob[1], ob[2], ob[3], ot[0], ot[1], ot[2], ot[3]]);
                if coupling {
                    gap_cells.push(StackedCell {
                        layer,
                        site: *site,
                        base: base.map(|v| points[v]),
                        top: top.map(|v| points[v]),
                        skip_base: lo == 0 || lo == blade_end_level && end == GapEnd::Tip,
                        skip_top: hi == layers || hi == blade_end_level && end == GapEnd::Hub,
                        uncoupled: [false; 4],
                    });
                }
            }
        }
    }
    // Patches (§4).
    let side = |name: &str, blade_only: bool| -> Vec<[usize; 4]> {
        let mut out = Vec::new();
        for layer in 0..layers {
            if blade_only && !is_blade_layer(layer) {
                continue;
            }
            for [p, q] in &numbering.boundaries[name] {
                out.push([
                    at(layer, *p),
                    at(layer, *q),
                    at(layer + 1, *q),
                    at(layer + 1, *p),
                ]);
            }
        }
        out
    };
    let footprint_quads = |level: usize| -> Vec<[usize; 4]> {
        bf.quads
            .iter()
            .map(|q| q.map(|v| fp_label(level, v)))
            .collect()
    };
    let level_quads = |level: usize| -> Vec<[usize; 4]> {
        let mut out: Vec<[usize; 4]> = numbering
            .quads
            .iter()
            .map(|q| q.map(|v| at(level, v)))
            .collect();
        if fp_index[level] != usize::MAX {
            out.extend(footprint_quads(level));
        }
        out
    };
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
        patch("inlet", PatchKind::Patch, side("inlet", false)),
        patch("outlet", PatchKind::Patch, side("outlet", false)),
        patch("blade", PatchKind::Wall, side("blade", true)),
        patch(
            end.patch(),
            PatchKind::Wall,
            footprint_quads(blade_end_level),
        ),
        patch("hub", PatchKind::Wall, level_quads(0)),
        patch("shroud", PatchKind::Wall, level_quads(layers)),
        patch(
            "periodic1",
            cyclic("periodic2", angle),
            side("periodic1", false),
        ),
        patch(
            "periodic2",
            cyclic("periodic1", -angle),
            side("periodic2", false),
        ),
    ];
    GapStack {
        levels: levels.len(),
        points,
        cells,
        patches,
        blade_cells,
        gap_cells,
    }
}

fn face_rotates(points: &[Point3], f: &[usize; 4], ranges: &[[f64; 2]]) -> bool {
    let z = f.iter().map(|v| points[*v].z).sum::<f64>() / 4.0;
    ranges.iter().any(|[a, b]| *a <= z && z <= *b)
}

/// The faces of `faces` whose centroid `z` lies in one of the axial `ranges` (inclusive), and the
/// rest (§4's endwall split).
pub fn split_endwall(
    points: &[Point3],
    faces: &[[usize; 4]],
    ranges: &[[f64; 2]],
) -> (Vec<[usize; 4]>, Vec<[usize; 4]>) {
    faces
        .iter()
        .copied()
        .partition(|f| face_rotates(points, f, ranges))
}

// A tie stays stationary, including roundoff at a physical half. Compute a lower bound on
// coverage and an upper bound on edge length using one adjacent f64 per input endpoint.
// next_down on each sum/difference bounds the arithmetic as well as the input representation.
fn rotating_edge(a: f64, b: f64, ranges: &[[f64; 2]]) -> bool {
    let (lo, hi) = (a.min(b), a.max(b));
    if lo == hi {
        return ranges.iter().any(|[l, r]| *l <= lo && lo <= *r);
    }
    let mut intervals: Vec<_> = ranges
        .iter()
        .map(|[l, r]| {
            [
                l.next_up().max(lo.next_up()),
                r.next_down().min(hi.next_down()),
            ]
        })
        .filter(|[l, r]| l < r)
        .collect();
    intervals.sort_unstable_by(|a, b| a[0].total_cmp(&b[0]));
    let (mut end, mut covered) = (lo, 0.0_f64);
    for [l, r] in intervals {
        if r > l.max(end) {
            let length = (r - l.max(end)).next_down();
            covered = (covered + length).next_down().max(0.0);
        }
        end = end.max(r);
    }
    let longest = (hi.next_up() - lo.next_down()).next_up();
    covered > 0.5 * longest
}

/// Resolve only conflicting hub face centroids on paired periodic edges. The numberer's
/// consecutive column pairs identify the two copies of each physical edge on the hub level.
pub(super) fn split_periodic_hub(
    points: &[Point3],
    faces: &[[usize; 4]],
    pairs: &[[usize; 2]],
    ranges: &[[f64; 2]],
) -> Result<(Vec<[usize; 4]>, Vec<[usize; 4]>), super::StackError> {
    if ranges.is_empty() {
        return Ok((Vec::new(), faces.to_vec()));
    }
    let key = |a: usize, b: usize| [a.min(b), a.max(b)];
    let mut owners = BTreeMap::new();
    for w in pairs.windows(2) {
        for side in 0..2 {
            owners.insert(key(w[0][side], w[1][side]), None);
        }
    }
    let mut moving: Vec<_> = faces
        .iter()
        .map(|f| face_rotates(points, f, ranges))
        .collect();
    for (i, f) in faces.iter().enumerate() {
        for e in 0..4 {
            if let Some(owner) = owners.get_mut(&key(f[e], f[(e + 1) % 4])) {
                if owner.replace(i).is_some() {
                    return Err(super::StackError::Invariant(
                        "duplicate hub owner on a periodic edge".into(),
                    ));
                }
            }
        }
    }
    for w in pairs.windows(2) {
        let [Some(left), Some(right)] = [0, 1].map(|s| owners[&key(w[0][s], w[1][s])]) else {
            return Err(super::StackError::Invariant(
                "unmatched hub face on a periodic edge".into(),
            ));
        };
        if moving[left] != moving[right] {
            let motion = (0..2)
                .all(|side| rotating_edge(points[w[0][side]].z, points[w[1][side]].z, ranges));
            moving[left] = motion;
            moving[right] = motion;
        }
    }
    let (mut inside, mut outside) = (Vec::new(), Vec::new());
    for (f, rotates) in faces.iter().zip(moving) {
        if rotates {
            inside.push(*f);
        } else {
            outside.push(*f);
        }
    }
    Ok((inside, outside))
}

/// A carved hub-leak strip: the band, the remaining stationary faces and the record.
pub type LeakBand = (Vec<[usize; 4]>, Vec<[usize; 4]>, LeakRecord);

/// The hub-leak strip as carved: the band's axial extent, its nodes and free nodes, and the free
/// nodes' dual area against the gap's area over the band.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct LeakRecord {
    pub z_end_m: f64,
    pub gap_m: f64,
    pub band_m: [f64; 2],
    pub faces: usize,
    pub nodes: usize,
    pub free_nodes: usize,
    pub free_area_m2: f64,
    pub gap_area_m2: f64,
}

/// The refusal of a hub-leak strip: no band of the stationary hub ending at `z_end_m` carries the
/// gap's area before it reaches the stationary hub's upstream end (the inlet).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct LeakRefusal {
    pub z_end_m: f64,
    pub gap_m: f64,
    /// Stationary hub faces clear of the rotating hub.
    pub stationary_faces: usize,
    /// The widest band tried: its axial extent and its free nodes' area against the gap's area.
    pub band_m: Option<[f64; 2]>,
    pub free_area_m2: f64,
    pub gap_area_m2: f64,
}

impl std::fmt::Display for LeakRefusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "hub leak: no band of the stationary hub ({} faces) upstream of z = {} m carries the \
             gap's area for a {} m gap before reaching the inlet",
            self.stationary_faces, self.z_end_m, self.gap_m
        )?;
        if let Some([lo, hi]) = self.band_m {
            write!(
                f,
                " (widest band z {lo:e} … {hi:e} m: free area {:e} m² against {:e} m²)",
                self.free_area_m2, self.gap_area_m2
            )?;
        }
        Ok(())
    }
}

/// The hub-leak strip of legacy `passage.leak_strip` (§4): among the stationary hub faces `still`
/// that touch no rotating-hub node (`moving`), the narrowest band `z_end − h < z_face,max`,
/// `z_face,min < z_end` whose free nodes (on no other stationary face, rotating-hub face or wall
/// face of `walls`) carry dual area (a quarter of each band face per node) at least the gap's area
/// over the band (`gap × band area / band axial length`); `h` starts at one gap and widens
/// upstream by [`LEAK_WIDENING`] gaps. Returns the band, the remaining stationary faces and the
/// record; refused when the band reaches the stationary hub's upstream end.
pub fn leak_strip(
    points: &[Point3],
    still: &[[usize; 4]],
    moving: &[[usize; 4]],
    walls: &[[usize; 4]],
    z_end: f64,
    gap_m: f64,
) -> Result<LeakBand, LeakRefusal> {
    let zc = |f: &[usize; 4]| f.map(|v| points[v].z);
    let moving_nodes: BTreeSet<usize> = moving.iter().flatten().copied().collect();
    let wall_nodes: BTreeSet<usize> = walls.iter().flatten().copied().collect();
    let z_min = still.iter().flat_map(&zc).fold(f64::INFINITY, f64::min);
    let area = |f: &[usize; 4]| {
        let p = f.map(|v| points[v]);
        ((p[2] - p[0]).cross(p[3] - p[1]) * 0.5).norm()
    };
    let mut refusal = LeakRefusal {
        z_end_m: z_end,
        gap_m,
        stationary_faces: still
            .iter()
            .filter(|f| !f.iter().any(|v| moving_nodes.contains(v)))
            .count(),
        band_m: None,
        free_area_m2: 0.0,
        gap_area_m2: 0.0,
    };
    let mut h = gap_m;
    loop {
        let sel: Vec<bool> = still
            .iter()
            .map(|f| {
                let z = zc(f);
                let hi = z.iter().copied().fold(f64::NEG_INFINITY, f64::max);
                let lo = z.iter().copied().fold(f64::INFINITY, f64::min);
                hi > z_end - h && lo < z_end + 1e-9 && !f.iter().any(|v| moving_nodes.contains(v))
            })
            .collect();
        if sel.iter().any(|s| *s) {
            let band: Vec<[usize; 4]> = still
                .iter()
                .zip(&sel)
                .filter(|(_, s)| **s)
                .map(|(f, _)| *f)
                .collect();
            let rest: BTreeSet<usize> = still
                .iter()
                .zip(&sel)
                .filter(|(_, s)| !**s)
                .flat_map(|(f, _)| f.iter().copied())
                .chain(moving_nodes.iter().copied())
                .chain(wall_nodes.iter().copied())
                .collect();
            let nodes: BTreeSet<usize> = band.iter().flatten().copied().collect();
            let mut dual = BTreeMap::new();
            for f in &band {
                let a = area(f) / 4.0;
                for v in f {
                    *dual.entry(*v).or_insert(0.0) += a;
                }
            }
            let free: Vec<usize> = nodes
                .iter()
                .copied()
                .filter(|v| !rest.contains(v))
                .collect();
            let free_area: f64 = free.iter().map(|v| dual[v]).sum();
            let zs: Vec<f64> = nodes.iter().map(|v| points[*v].z).collect();
            let (zlo, zhi) = (
                zs.iter().copied().fold(f64::INFINITY, f64::min),
                zs.iter().copied().fold(f64::NEG_INFINITY, f64::max),
            );
            let gap_area = gap_m * band.iter().map(area).sum::<f64>() / (zhi - zlo).max(1e-300);
            if free_area >= gap_area {
                let remaining = still
                    .iter()
                    .zip(&sel)
                    .filter(|(_, s)| !**s)
                    .map(|(f, _)| *f)
                    .collect();
                let record = LeakRecord {
                    z_end_m: z_end,
                    gap_m,
                    band_m: [zlo, zhi],
                    faces: band.len(),
                    nodes: nodes.len(),
                    free_nodes: free.len(),
                    free_area_m2: free_area,
                    gap_area_m2: gap_area,
                };
                return Ok((band, remaining, record));
            }
            refusal.band_m = Some([zlo, zhi]);
            refusal.free_area_m2 = free_area;
            refusal.gap_area_m2 = gap_area;
        }
        if z_end - h < z_min {
            return Err(refusal);
        }
        h += LEAK_WIDENING * gap_m;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A counterclockwise rectangle `length × height` from the origin with `lower`, `te`, `upper`
    /// and `le` intervals on its four sides; the edge extents at its corners (blunt ends).
    fn rectangle(length: f64, height: f64, counts: [usize; 4]) -> BladeEnd {
        let [lower, te, upper, le] = counts;
        let corners = [[0.0, 0.0], [length, 0.0], [length, height], [0.0, height]];
        let mut wall = Vec::new();
        for (side, n) in counts.iter().enumerate() {
            let (a, b) = (corners[side], corners[(side + 1) % 4]);
            for i in 0..*n {
                wall.push(add(a, scale(sub(b, a), i as f64 / *n as f64)));
            }
        }
        let n = wall.len();
        let mut s_m = vec![0.0; n];
        for k in 1..n {
            s_m[k] = s_m[k - 1] + norm(sub(wall[k], wall[k - 1]));
        }
        let length_m = s_m[n - 1] + norm(sub(wall[0], wall[n - 1]));
        let first_layer = (0..n)
            .map(|k| {
                let (p, q) = (wall[(k + n - 1) % n], wall[(k + 1) % n]);
                let t = unit(sub(q, p));
                add(wall[k], scale([t[1], -t[0]], 1e-4))
            })
            .collect();
        let at = |k: usize| s_m[k % n];
        BladeEnd {
            wall,
            first_layer,
            s_m: s_m.clone(),
            length_m,
            extents_m: [
                at(lower),
                at(lower + te),
                at(lower + te + upper + le),
                at(lower + te + upper),
            ],
            ring_layers: 20,
        }
    }

    #[test]
    fn periodic_hub_uses_shared_edge_coverage_only_for_conflicting_centroids() {
        // Two successive edges on either side of a slit, plus one unaffected interior face.
        let z = [
            0., 0., 1., 1., 3., 3., 0.8, 0.2, 0.9, 0.1, 3.8, 1.8, 4., 4., 5., 5.,
        ];
        let pitch = std::f64::consts::FRAC_PI_6;
        let theta = [
            0.,
            pitch,
            0.,
            pitch,
            0.,
            pitch,
            0.07,
            0.07,
            pitch - 0.05,
            pitch - 0.05,
            0.07,
            pitch - 0.05,
            0.2,
            0.3,
            0.3,
            0.2,
        ];
        let points: [Point3; 16] =
            std::array::from_fn(|i| Point3::new(theta[i].cos(), theta[i].sin(), z[i]));
        let faces = [
            [0, 2, 6, 7],
            [1, 3, 8, 9],
            [2, 4, 10, 6],
            [3, 5, 11, 8],
            [12, 13, 14, 15],
        ];
        let pairs = [[0, 1], [2, 3], [4, 5]];
        let ranges = [[-1., 2.125]];
        let old = split_endwall(&points, &faces, &ranges);
        assert_eq!(old.0, [faces[0], faces[1], faces[3]]);
        assert_eq!(old.1, [faces[2], faces[4]]);
        for seam in [pairs, [[5, 4], [3, 2], [1, 0]]] {
            let (moving, still) = split_periodic_hub(&points, &faces, &seam, &ranges).unwrap();
            assert_eq!(moving, faces[..4]);
            assert_eq!(still, faces[4..]);
            let tie = split_periodic_hub(&points, &faces, &seam, &[[-1., 2.]]).unwrap();
            assert_eq!(tie.0, faces[..2]);
            assert_eq!(tie.1, faces[2..]);
        }
        // Overlapping intervals count their intersection once. A constant-z edge uses inclusion.
        assert!(!rotating_edge(1., 3., &[[1.5, 1.9], [1., 1.8]]));
        assert!(rotating_edge(3., 1., &[[2.5, 3.], [1., 1.7]]));
        assert!(rotating_edge(2., 2., &[[1., 2.]]));
        // Decimal half-coverage in metres, with representably distinct cuts on both sides.
        let center = 0.02_f64;
        let above = f64::from_bits(center.to_bits() + 16);
        let below = f64::from_bits(center.to_bits() - 16);
        for (a, b) in [(0.01, 0.03), (0.03, 0.01)] {
            assert!(!rotating_edge(a, b, &[[0.0, center]]));
            assert!(!rotating_edge(a, b, &[[0.0, below]]));
            assert!(rotating_edge(a, b, &[[0.0, above]]));
        }
    }

    #[test]
    fn a_rectangle_with_unequal_sides_closes_with_wedges_and_positive_quads() {
        for ring in [InnerRing::GRADED, InnerRing::NEAR_EDGE, InnerRing::CHUNKY] {
            let end = rectangle(0.05, 0.004, [20, 4, 32, 4]);
            let bf = butterfly(&end, ring, 1.2).expect("a closable footprint");
            assert_eq!(bf.corners, [0, 20, 24, 56]);
            assert_eq!(bf.side_counts, [20, 4, 32, 4]);
            assert_eq!((bf.end_width, bf.core_length), (4, 20));
            assert_eq!(bf.inset, ring.inset);
            // Uniform stations on both sides pair 1.6 long intervals with each short one, so the
            // plan spreads the 12 excess intervals over six forward wedges of two, every block
            // of 2 to 4 intervals; the four 90° corners fan their sides.
            assert_eq!(
                (bf.wedges, bf.reverse_wedges, bf.odd_wedges, bf.fan_nodes),
                (6, 0, 0, 4)
            );
            assert_eq!(bf.core_blocks.len(), 1 + 4 * bf.wedges);
            let short_intervals: Vec<usize> =
                bf.core_blocks.iter().step_by(4).map(|b| b[0]).collect();
            assert_eq!(short_intervals, [2, 3, 3, 4, 3, 3, 2]);
            assert_eq!(
                bf.nonpositive,
                0,
                "{:?}",
                (bf.min_scj_inner, bf.min_scj_core)
            );
            let record = bf.record();
            let inner = bf.inner_layers * bf.wall.len();
            assert_eq!(record.quads, bf.quads.len());
            for (q, site) in bf.sites.iter().enumerate() {
                assert_eq!(record.site(q), *site);
            }
            assert!(matches!(
                record.site(inner),
                CellSite::Core {
                    block: 0,
                    a: 0,
                    b: 0
                }
            ));
            if ring == InnerRing::CHUNKY {
                assert_eq!(bf.inner_layers, 1);
            }
            // Every recorded value is finite (a single inner layer has growth 1), so the stored
            // record reads back.
            assert!(record.inner_growth_max.is_finite() && record.inner_growth_max >= 1.0);
            let text = serde_json::to_string(&record).unwrap();
            assert_eq!(
                serde_json::from_str::<FootprintRecord>(&text).unwrap(),
                record
            );
        }
    }

    /// A counterclockwise ellipse with semi-axes `a` along `x` and `b`, at `n` equal parameter steps
    /// from its TE apex (`+x`), with both extents of each end on its apex node (round ends).
    fn ellipse(a: f64, b: f64, n: usize) -> BladeEnd {
        let wall: Vec<Point> = (0..n)
            .map(|k| {
                let t = 2.0 * std::f64::consts::PI * k as f64 / n as f64;
                [a * t.cos(), b * t.sin()]
            })
            .collect();
        let mut s_m = vec![0.0; n];
        for k in 1..n {
            s_m[k] = s_m[k - 1] + norm(sub(wall[k], wall[k - 1]));
        }
        let length_m = s_m[n - 1] + norm(sub(wall[0], wall[n - 1]));
        let first_layer = (0..n)
            .map(|k| {
                let t = unit(sub(wall[(k + 1) % n], wall[(k + n - 1) % n]));
                add(wall[k], scale([t[1], -t[0]], 1e-5))
            })
            .collect();
        let (te, le) = (s_m[0], s_m[n / 2]);
        BladeEnd {
            wall,
            first_layer,
            s_m,
            length_m,
            extents_m: [te, te, le, le],
            ring_layers: 20,
        }
    }

    /// v5 §2–§3 on a discretized round nose (about 45° of turning at each apex node, its neighbours
    /// alike, so no wall corner): the near-edge ring's first layer is three times the outer one and
    /// its law counts fewer layers than the mirrored ring's; given an end arclength, both ends widen
    /// until they span it. An end holding a wall corner (the rectangle's 90° corners) keeps its
    /// count width under any end arclength.
    #[test]
    fn an_end_without_a_wall_corner_spans_the_end_arclength() {
        let end = ellipse(0.025, 0.002, 96);
        let n = end.wall.len();
        let arc = |a: usize, b: usize| -> f64 {
            (0..(b + n - a) % n)
                .map(|j| norm(sub(end.wall[(a + j + 1) % n], end.wall[(a + j) % n])))
                .sum()
        };
        let mirrored = butterfly(&end, InnerRing::GRADED, 1.2).expect("mirrored ring");
        let count = butterfly(&end, InnerRing::NEAR_EDGE, 1.2).expect("count ends");
        assert!(count.inner_layers < mirrored.inner_layers);
        assert!((count.inner_first_layer_m[1] / (NEAR_EDGE_FIRST * 1e-5) - 1.0).abs() < 1e-9);
        assert_eq!(count.corners, mirrored.corners);
        let [_, c1, c2, _] = count.corners;
        let target = 1.25 * arc(c1, c2);
        let wide = butterfly(
            &end,
            InnerRing {
                end_arc_m: Some(target),
                ..InnerRing::NEAR_EDGE
            },
            1.2,
        )
        .expect("ends of physical size");
        let [c0, c1, c2, c3] = wide.corners;
        assert!(
            arc(c1, c2) >= target && arc(c3, c0) >= target,
            "{:?}",
            wide.corners
        );
        assert!(wide.end_width > count.end_width);
        assert_eq!(wide.nonpositive, 0);
        let rectangle = rectangle(0.05, 0.004, [20, 4, 32, 4]);
        let cornered = butterfly(
            &rectangle,
            InnerRing {
                end_arc_m: Some(1.0),
                ..InnerRing::NEAR_EDGE
            },
            1.2,
        )
        .expect("count ends");
        assert_eq!(cornered.corners, [0, 20, 24, 56]);
    }

    /// v3's fallback (end triangles, else a least-squares block) is not ported: a short side of 6
    /// intervals cannot absorb the 40 excess intervals of a 46-interval long side, since each wedge
    /// takes at most 5 and needs a block step after it, so the footprint is refused with the
    /// reason.
    #[test]
    fn a_footprint_the_wedge_strip_cannot_close_is_refused() {
        let end = rectangle(0.05, 0.004, [6, 4, 46, 4]);
        let reason = butterfly(&end, InnerRing::GRADED, 1.2).expect_err("refused");
        assert_eq!(
            reason,
            FootprintReason::NoStrip {
                short_side: 6,
                long_side: 46,
                end_width: 4
            }
        );
        let refusal = FootprintRefusal {
            end: GapEnd::Tip,
            eta: 1.0,
            wall_nodes: end.wall.len(),
            reason,
        };
        let text = refusal.to_string();
        assert!(
            text.contains("blade_tip") && text.contains("no path of blocks and wedges"),
            "{text}"
        );
        let odd = rectangle(0.05, 0.004, [21, 4, 32, 4]);
        assert_eq!(
            butterfly(&odd, InnerRing::GRADED, 1.2).expect_err("odd"),
            FootprintReason::OddWallLoop
        );
    }

    /// A flat hub strip `x = 1 mm × j` (j = 0 … 4), `z = 1 mm × i` (i = 0 … 20): stationary for
    /// z < 10 mm, rotating beyond, a wall along j = 0. A 1 mm leak ending at 10 mm: the band of
    /// rows touching the rotating hub is excluded, the narrowest band that holds is rows 6–8 (z 6 …
    /// 9 mm) with 8 free nodes (z 7 and 8 mm, j 1 … 4: dual areas 1 mm² inside, ½ mm² on the free
    /// side edge) carrying 7 mm² against 1 mm × 12 mm² / 3 mm = 4 mm².
    #[test]
    fn the_leak_strip_follows_the_legacy_rule_and_refuses_at_the_inlet() {
        let mm = 1e-3;
        let id = |i: usize, j: usize| i * 5 + j;
        let mut points: Vec<Point3> = (0..=20)
            .flat_map(|i| (0..=4).map(move |j| Point3::new(j as f64 * mm, 0.0, i as f64 * mm)))
            .collect();
        let row = |i: usize| -> Vec<[usize; 4]> {
            (0..4)
                .map(|j| [id(i, j), id(i, j + 1), id(i + 1, j + 1), id(i + 1, j)])
                .collect()
        };
        let still: Vec<[usize; 4]> = (0..10).flat_map(row).collect();
        let moving: Vec<[usize; 4]> = (10..20).flat_map(row).collect();
        let base = points.len();
        points.extend((0..=20).map(|i| Point3::new(0.0, mm, i as f64 * mm)));
        let walls: Vec<[usize; 4]> = (0..20)
            .map(|i| [id(i, 0), id(i + 1, 0), base + i + 1, base + i])
            .collect();
        let (band, rest, record) =
            leak_strip(&points, &still, &moving, &walls, 10.0 * mm, mm).expect("a band holds");
        assert_eq!(band, (6..9).flat_map(row).collect::<Vec<_>>());
        assert_eq!(rest.len(), still.len() - band.len());
        assert_eq!((record.faces, record.nodes, record.free_nodes), (12, 20, 8));
        assert!((record.band_m[0] - 6.0 * mm).abs() < 1e-15);
        assert!((record.band_m[1] - 9.0 * mm).abs() < 1e-15);
        assert!(
            (record.free_area_m2 - 7.0 * mm * mm).abs() < 1e-18,
            "{record:?}"
        );
        assert!(
            (record.gap_area_m2 - 4.0 * mm * mm).abs() < 1e-18,
            "{record:?}"
        );
        // A 10 mm leak needs 40 mm² of free area; the nine clear rows carry 29.75 mm² (their inlet
        // row is free too).
        let refusal = leak_strip(&points, &still, &moving, &walls, 10.0 * mm, 10.0 * mm)
            .expect_err("refused");
        assert_eq!(refusal.stationary_faces, 36);
        assert_eq!(refusal.band_m, Some([0.0, 9.0 * mm]));
        assert!(
            (refusal.free_area_m2 - 29.75 * mm * mm).abs() < 1e-18,
            "{refusal:?}"
        );
        assert!(refusal.to_string().contains("before reaching the inlet"));
    }

    /// The D30 law on the gap: the count from both first spacings, the growth and the cap, the
    /// nodes placed by the law (equal end spacings give a symmetric distribution growing to the
    /// middle); two uniform layers when the first spacings fill the gap.
    #[test]
    fn the_gap_law_follows_the_spacing_and_takes_two_uniform_layers_when_the_ends_fill_the_gap() {
        assert_eq!(
            gap_fractions(1e-4, 6e-5, 6e-5, 1.2, 1e-3),
            vec![0.0, 0.5, 1.0]
        );
        let (gap, h_end) = (3.56e-4, 2e-6);
        let xi = gap_fractions(gap, h_end, h_end, 1.2, 1e-3);
        let n = icount(seg_count(gap, Some(h_end), Some(h_end), 1.2, 1e-3));
        assert_eq!(xi.len() - 1, n.max(MIN_GAP_LAYERS));
        assert!(xi[0] == 0.0 && *xi.last().unwrap() == 1.0);
        let h: Vec<f64> = xi.windows(2).map(|w| (w[1] - w[0]) * gap).collect();
        assert!((h[0] / h_end - 1.0).abs() < 0.1, "{h:?}");
        for k in 0..h.len() / 2 {
            assert!((h[k] / h[h.len() - 1 - k] - 1.0).abs() < 1e-9, "{h:?}");
            assert!(k == 0 || h[k] > h[k - 1], "{h:?}");
        }
    }

    /// A counterclockwise lens of two circular arcs over the chord `-chord/2 … chord/2`, each
    /// `n/2` equal-angle intervals from its TE apex (`+x`), its tips' wedge `wedge_deg`, with both
    /// extents of each end on its apex node.
    fn lens(chord: f64, wedge_deg: f64, n: usize) -> BladeEnd {
        let h = 0.5 * chord;
        let s = h * (0.25 * wedge_deg.to_radians()).tan();
        let r = (h * h + s * s) / (2.0 * s);
        let alpha = (h / r).asin();
        let half = n / 2;
        let arc = |centre: f64, from: f64, j: usize| {
            let phi = from + 2.0 * alpha * j as f64 / half as f64;
            [r * phi.cos(), centre + r * phi.sin()]
        };
        let mut wall: Vec<Point> = (0..half)
            .map(|j| arc(s - r, std::f64::consts::FRAC_PI_2 - alpha, j))
            .collect();
        wall.extend((0..half).map(|j| arc(r - s, 1.5 * std::f64::consts::PI - alpha, j)));
        let mut s_m = vec![0.0; n];
        for k in 1..n {
            s_m[k] = s_m[k - 1] + norm(sub(wall[k], wall[k - 1]));
        }
        let length_m = s_m[n - 1] + norm(sub(wall[0], wall[n - 1]));
        let first_layer = (0..n)
            .map(|k| {
                let t = unit(sub(wall[(k + 1) % n], wall[(k + n - 1) % n]));
                add(wall[k], scale([t[1], -t[0]], 1e-5))
            })
            .collect();
        let (te, le) = (s_m[0], s_m[half]);
        BladeEnd {
            wall,
            first_layer,
            s_m,
            length_m,
            extents_m: [te, te, le, le],
            ring_layers: 20,
        }
    }

    /// The smallest planar-prism determinant at `heights` over the quads within `radius` of the
    /// wall node `k`.
    fn determinant_near(bf: &Butterfly, heights: NoseHeights, k: usize, radius: f64) -> f64 {
        bf.quads
            .iter()
            .map(|q| q.map(|v| bf.at(v)))
            .filter(|p| p.iter().any(|x| norm(sub(*x, bf.wall[k])) < radius))
            .map(|p| heights.determinant(p))
            .fold(f64::INFINITY, f64::min)
    }

    /// Order 097: the nose block triggers only at a single-node apex narrower than
    /// `NOSE_WEDGE_DEG` on a single-layer ring. A 20° lens takes one at each end: the apex cell
    /// spans `A − 1, A, A + 1, F`, the sites read back, no quad folds, and the planar prisms near
    /// the tip clear the determinant threshold the chunky ring's inner cells there miss. Blunt
    /// corners (the rectangle's 90°), a round nose (the ellipse) and a graded ring are left as
    /// they are.
    #[test]
    fn a_sharp_apex_takes_a_nose_block_whose_cells_clear_the_determinant_threshold() {
        let heights = NoseHeights {
            wall_m: 4e-3,
            interior_m: Some(6e-3),
        };
        let end = lens(0.05, 20.0, 96);
        let chunky = butterfly(&end, InnerRing::CHUNKY, 1.2).expect("a closable footprint");
        let mut bf = chunky.clone();
        assert_eq!(nose_block(&mut bf, heights), 2);
        assert_eq!(bf.nonpositive, 0);
        assert_eq!(bf.quads.len(), chunky.quads.len() + 2);
        assert_eq!(bf.local.len(), chunky.local.len() + 2);
        let n = bf.wall.len();
        for (nose, apex) in bf.noses.iter().zip([n / 2, 0]) {
            assert_eq!(nose.apex, apex);
            assert!((nose.wedge_deg - 20.0).abs() < 1.0, "{nose:?}");
            assert!(
                nose.min_determinant[1] >= nose.min_determinant[0],
                "{nose:?}"
            );
            assert!(nose.min_determinant[1] > DETERMINANT_THRESHOLD, "{nose:?}");
            let (before, after) = ((apex + n - 1) % n, (apex + 1) % n);
            assert!(bf.quads.contains(&[
                FpNode::Wall(before),
                FpNode::Wall(apex),
                FpNode::Wall(after),
                FpNode::Local(nose.far_corner),
            ]));
            let reach = norm(sub(bf.wall[after], bf.wall[before]));
            let [old, new] =
                [&chunky, &bf].map(|b| determinant_near(b, heights, apex, 2.0 * reach));
            assert!(
                old < DETERMINANT_THRESHOLD && new > DETERMINANT_THRESHOLD,
                "{old} {new}"
            );
        }
        let record = bf.record();
        assert_eq!(record.quads, bf.quads.len());
        for (q, site) in bf.sites.iter().enumerate() {
            assert_eq!(record.site(q), *site);
        }
        assert_eq!(record.site(bf.quads.len() - 1), CellSite::Nose { k: 0 });
        let text = serde_json::to_string(&record).unwrap();
        assert_eq!(
            serde_json::from_str::<FootprintRecord>(&text).unwrap(),
            record
        );
        for (end, ring) in [
            (rectangle(0.05, 0.004, [20, 4, 32, 4]), InnerRing::CHUNKY),
            (ellipse(0.025, 0.002, 96), InnerRing::CHUNKY),
            (lens(0.05, 20.0, 96), InnerRing::GRADED),
        ] {
            let plain = butterfly(&end, ring, 1.2).expect("a closable footprint");
            let mut bf = plain.clone();
            assert_eq!(nose_block(&mut bf, heights), 0);
            assert_eq!(bf.record(), plain.record());
            assert_eq!(bf.local, plain.local);
        }
    }
}
