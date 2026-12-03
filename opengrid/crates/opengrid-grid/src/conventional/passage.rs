//! Passage array: counts, crossing columns and the TFI initial grid (ARCHITECTURE.md §7.2).

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use super::ring::{Ring, RingPlan};
use super::section::{MeridianBreak, OhSection};
use super::{OhError, SpacingLaw};
use crate::planar::{Point, add, arclength, interp, linspace, norm, sub};
use crate::spacing_law::{Mark, icount, seg_count, seg_law, seg_nodes_fit, seg_nodes_ramp};

/// Corner hand-off: the largest ratio of a hand-off spacing to the ring's outer-layer interval
/// it meets at a hole corner.
pub const HANDOFF_RATIO: f64 = 2.0;

/// Spacings that join the ring's outer layer to the passage array at the four hole corners
/// (`OhParams::corner_handoff`, order 040), each the passage's first spacing or, where the
/// outer-layer interval it meets is finer, `HANDOFF_RATIO` times that interval. Corners are P1,
/// P2, P3, P4.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct CornerHandoff {
    /// First passage spacing off the hole edges (the ring's next spacing).
    pub first_m: f64,
    /// Hole-end interval of the corner crossing column, which continues the LE or TE arc.
    pub column_m: [f64; 4],
    /// First passage spacing off the corner column on the inlet or outlet side, which continues
    /// the lower or upper arc.
    pub edge_m: [f64; 4],
}

impl CornerHandoff {
    /// The hand-off of an outer layer (ring index from P1, counterclockwise) with `n_s` lower and
    /// upper and `n_e` LE and TE intervals.
    pub fn plan(outer: &[Point], n_s: usize, n_e: usize, first: f64) -> Self {
        let nw = outer.len();
        let interval = |a: usize, b: usize| norm(sub(outer[b % nw], outer[a % nw]));
        let bound = |side: f64| first.min(HANDOFF_RATIO * side);
        let (p2, p3, p4) = (n_s, n_s + n_e, 2 * n_s + n_e);
        Self {
            first_m: first,
            column_m: [
                interval(nw - 1, nw),
                interval(p2, p2 + 1),
                interval(p3 - 1, p3),
                interval(p4, p4 + 1),
            ]
            .map(bound),
            edge_m: [
                interval(0, 1),
                interval(p2 - 1, p2),
                interval(p3, p3 + 1),
                interval(p4 - 1, p4),
            ]
            .map(bound),
        }
    }
}

/// The first passage spacing off the hole edges: the ring's next spacing, at most the core
/// spacing.
pub fn first_spacing(ring_plan: &RingPlan, law: &SpacingLaw) -> f64 {
    (ring_plan.growth * ring_plan.outer_layer_m).min(law.core_m)
}

/// Index layout of the passage array and its hole.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct PassageLayout {
    pub n_s: usize,
    pub n_e: usize,
    pub n_in: usize,
    pub n_out: usize,
    pub n_lo: usize,
    pub i_a: usize,
    pub i_b: usize,
    pub j_a: usize,
    pub j_b: usize,
    /// Last column index `I` (columns `0..=I`).
    pub i_max: usize,
    /// Period `J` in rows (rows `0..=J`, row `J` = row 0 + τ).
    pub j_max: usize,
}

impl PassageLayout {
    pub fn wall_nodes(&self) -> usize {
        2 * self.n_s + 2 * self.n_e
    }

    pub fn passage_cells(&self) -> usize {
        self.i_max * self.j_max - self.n_s * self.n_e
    }

    #[inline]
    pub fn index(&self, i: usize, j: usize) -> usize {
        i * (self.j_max + 1) + j
    }

    /// `(i, j, k)` of every hole-boundary node, `k` the ring index from P1, counterclockwise.
    pub fn hole_boundary(&self) -> Vec<(usize, usize, usize)> {
        let (n_s, n_e) = (self.n_s, self.n_e);
        let nw = self.wall_nodes();
        let mut out = Vec::with_capacity(nw);
        out.extend((0..n_s).map(|m| (self.i_a + m, self.j_a, m)));
        out.extend((0..n_e).map(|m| (self.i_b, self.j_a + m, n_s + m)));
        out.extend((0..n_s).map(|m| (self.i_b - m, self.j_b, n_s + n_e + m)));
        out.extend((0..n_e).map(|m| (self.i_a, self.j_b - m, (2 * n_s + n_e + m) % nw)));
        out
    }

    pub fn in_hole_interior(&self, i: usize, j: usize) -> bool {
        i > self.i_a && i < self.i_b && j > self.j_a && j < self.j_b
    }
}

/// Counts and the quantities that set them, known before any passage coordinate exists.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PassagePlan {
    pub layout: PassageLayout,
    pub first_spacing_m: f64,
    pub inlet_length_m: f64,
    pub outlet_length_m: f64,
    pub crossing_min_m: f64,
    pub crossing_max_m: f64,
    /// The curvature-mark tolerance the inlet and outlet laws resolve the meridian's breaks to.
    pub fidelity_tolerance_m: f64,
    /// `OhParams::outlet_break_columns`.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub outlet_break_columns: bool,
    /// Fixed streamwise column for each ordered internal station of a stacked row.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub interior_station_columns: Vec<usize>,
}

/// Prescribed 1-D distributions the controls are computed from.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Prescribed {
    /// The periodic line, columns `0..=I`.
    pub row0: Vec<Point>,
    /// Per hole column: arclength from the periodic line to the hole (rows `0..=ja`).
    pub col_lo: Vec<Vec<f64>>,
    /// Per hole column: arclength from the hole to row `J` (rows `jb..=J`).
    pub col_up: Vec<Vec<f64>>,
    /// Station node heights `p η_j` at the inlet and outlet, rows `0..=J`.
    pub eta_in: Vec<f64>,
    pub eta_out: Vec<f64>,
}

/// The TFI initial grid: `(I + 1) × (J + 1)` points (NaN strictly inside the hole).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Passage {
    pub plan: PassagePlan,
    pub points: Vec<Point>,
    pub x_in_m: f64,
    pub x_out_m: f64,
    pub y_in_m: f64,
    pub y_out_m: f64,
    pub prescribed: Prescribed,
    /// The outlet block's break columns pinned at this span (D77): each break's planar position and
    /// pin weight (`break_pin_weight`), applied after the solve.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub break_pins: Vec<(f64, f64)>,
    /// `(column, planar x)` for exact internal station columns.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub interior_station_pins: Vec<(usize, f64)>,
}

struct Outer {
    o: Vec<Point>,
    lo: Vec<Point>,
    up: Vec<Point>,
    p0: Vec<Point>,
}

fn outer_rows(ring: &Ring, n_s: usize, n_e: usize, pitch: f64) -> Outer {
    let o = ring.outer();
    let nw = o.len();
    let lo = (0..=n_s).map(|m| o[m]).collect::<Vec<_>>();
    let up = (0..=n_s)
        .map(|m| o[(2 * n_s + n_e + nw - m) % nw])
        .collect::<Vec<_>>();
    let p0 = lo
        .iter()
        .zip(&up)
        .map(|(a, b)| {
            let sum = add(*a, *b);
            [0.5 * (sum[0] - 0.0), 0.5 * (sum[1] - pitch)]
        })
        .collect();
    Outer { o, lo, up, p0 }
}

/// The axial extent `[min, max]` of the inlet block's hole-side column (the LE side of the hole
/// and its corner columns) and of the outlet block's (the TE side).
fn hole_columns_x(outer: &Outer, n_s: usize, n_e: usize) -> [[f64; 2]; 2] {
    let nw = outer.o.len();
    let extent = |xs: Vec<f64>| {
        [
            xs.iter().copied().fold(f64::INFINITY, f64::min),
            xs.iter().copied().fold(f64::NEG_INFINITY, f64::max),
        ]
    };
    [
        extent(
            (0..=n_e)
                .map(|m| outer.o[(nw - m) % nw][0])
                .chain(std::iter::once(outer.p0[0][0]))
                .collect(),
        ),
        extent(
            (0..=n_e)
                .map(|m| outer.o[n_s + m][0])
                .chain(std::iter::once(outer.p0[n_s][0]))
                .collect(),
        ),
    ]
}

/// Window positions per face length the joint sag of a break cluster is sampled at, beside the
/// windows centred on, ending at and starting at each turn and centred between two turns.
const JOINT_WINDOWS: usize = 512;

/// The largest sag off its chord of a face `length` long, over every window containing `z_b`, of
/// an endwall polyline that turns by `turns` `(z, Δ(dr/dz))` (the sag of a chord depends only on
/// the turns inside it, so the polyline is `Σ Δ max(0, z − z_i)`).
fn joint_sag(turns: &[(f64, f64)], z_b: f64, length: f64) -> f64 {
    let near: Vec<(f64, f64)> = turns
        .iter()
        .copied()
        .filter(|(z, d)| *d != 0.0 && (z - z_b).abs() < length)
        .collect();
    let f = |z: f64| -> f64 { near.iter().map(|(zi, d)| d * (z - zi).max(0.0)).sum() };
    let (lo, hi) = (z_b - length, z_b);
    let mut starts: Vec<f64> = (0..=JOINT_WINDOWS)
        .map(|k| lo + length * k as f64 / JOINT_WINDOWS as f64)
        .collect();
    for (i, &(zi, _)) in near.iter().enumerate() {
        starts.extend([zi - 0.5 * length, zi - length, zi]);
        for &(zj, _) in &near[i + 1..] {
            starts.push(0.5 * (zi + zj) - 0.5 * length);
        }
    }
    let mut sag = 0.0_f64;
    for a in starts.into_iter().filter(|a| (lo..=hi).contains(a)) {
        let (fa, fb) = (f(a), f(a + length));
        for &(zi, _) in &near {
            if zi > a && zi < a + length {
                let chord = fa + (fb - fa) * (zi - a) / length;
                sag = sag.max((f(zi) - chord).abs());
            }
        }
    }
    sag
}

/// The spacing `h_b = delta / s` a marked break's faces are held to ([`break_marks`]), `s` its
/// `sag_per_spacing` summed over the breaks within a cap of it; `None` for a break no face of the
/// law's cap would sag past the fidelity `screen` over, or whose `h_b` is not under the cap.
fn break_spacing(
    b: &MeridianBreak,
    breaks: &[MeridianBreak],
    turns: &[Vec<(f64, f64)>; 2],
    [delta, screen]: [f64; 2],
    cap: f64,
) -> Option<f64> {
    let cluster = breaks
        .iter()
        .filter(|o| o.z_m != b.z_m && (o.z_m - b.z_m).abs() < cap)
        .map(|o| o.sag_per_spacing)
        .fold(b.sag_per_spacing, |s, v| s + v);
    let h_b = Some(delta / cluster).filter(|h| *h < cap)?;
    let isolated = turns
        .iter()
        .flatten()
        .all(|&(z, d)| z == b.z_m || d == 0.0 || (z - b.z_m).abs() >= cap);
    let sag_at_cap = if isolated {
        0.25 * b.endwall_slope_change * cap
    } else {
        turns
            .iter()
            .map(|t| joint_sag(t, b.z_m, cap))
            .fold(0.0, f64::max)
    };
    (sag_at_cap > screen).then_some(h_b)
}

/// Endwall marks of an extension block's streamwise law (its law length `length`, from its
/// station). The block's rows run from the station to its hole-side column, `near_min` to `length`
/// long, and each takes the law's fractions, so a meridian break `near` from the station sits at
/// law distance `t = near · length / L` on a row of length `L`, whose spacing is the law's times
/// `L / length = near / t`; the rows map it to `t ∈ [near, min(length, near · length /
/// near_min)]`. A break at which a face of the law's cap would sag past the fidelity `screen` is
/// marked, the same decision at every span: `|Δ(dr/dz)| cap / 4` of the steeper endwall for a break
/// no other endwall turn comes within a cap of, else the joint turn, the largest sag a cap-long face
/// over the turns about it would have on either endwall (`turns`, root and tip), so a turn the
/// sampled flow path splits between samples is judged whole. A marked break's faces' sag at this
/// span is held to the curvature-mark tolerance `delta`, i.e. the law under `h_b t / near` with
/// `h_b = delta / s`, by marks one such spacing apart, `s` the break's `sag_per_spacing` summed
/// over this span's breaks within a cap of it. `outlet` measures the law from the hole side. Marks
/// at or above the cap are dropped; a break at one of the `columns` takes none.
#[allow(clippy::too_many_arguments)]
fn break_marks(
    breaks: &[MeridianBreak],
    turns: &[Vec<(f64, f64)>; 2],
    tolerances: [f64; 2],
    station: f64,
    toward: f64,
    length: f64,
    near_min: f64,
    outlet: bool,
    cap: f64,
    columns: &[f64],
) -> Vec<Mark> {
    let mut marks = Vec::new();
    for b in breaks {
        let near = toward * (b.x_m - station);
        if !(near > 0.0 && near < length) || columns.contains(&b.x_m) {
            continue;
        }
        let Some(h_b) = break_spacing(b, breaks, turns, tolerances, cap) else {
            continue;
        };
        let far = if near < near_min {
            length.min(near * length / near_min)
        } else {
            length
        };
        let mut t = near;
        loop {
            let h = h_b * t / near;
            if h >= cap {
                break;
            }
            marks.push((if outlet { length - t } else { t }, h));
            if t >= far {
                break;
            }
            t = (t + h).min(far);
        }
    }
    marks
}

/// The tolerances of the endwall marks: the curvature-mark tolerance `delta` and the fidelity
/// screen min(0.1 mm, 0.1 % chord).
fn break_tolerances(law: &SpacingLaw, delta: f64) -> [f64; 2] {
    [
        delta,
        2.0 * opengrid_geom::wall_fidelity_tolerance(law.chord_m),
    ]
}

/// Span fraction over which a break column's pin fades from its endwall (D77).
const BREAK_PIN_SPAN: f64 = 0.1;

/// The outlet block's endwall slope breaks held on a grid column (D77,
/// `OhParams::outlet_break_columns`), by planar position: each break the outlet law would mark
/// that lies past the block's hole-side column at every row and before the station. It takes no
/// marks at any span; on its endwall's span every row has a node on it, so no endwall face
/// straddles it, and over the spans next to it ([`break_pin_weight`]) the column returns to the
/// solved passage's nodes.
fn outlet_break_columns(
    outer: &Outer,
    n_s: usize,
    n_e: usize,
    section: &OhSection,
    law: &SpacingLaw,
    delta: f64,
) -> Vec<f64> {
    let [_, col_b] = hole_columns_x(outer, n_s, n_e);
    let breaks = &section.meridian_breaks;
    let mut columns = breaks
        .iter()
        .filter(|b| {
            b.x_m > col_b[1]
                && b.x_m < section.outlet_m
                && break_spacing(
                    b,
                    breaks,
                    &section.endwall_turns,
                    break_tolerances(law, delta),
                    law.inlet_outlet_m,
                )
                .is_some()
        })
        .map(|b| b.x_m)
        .collect::<Vec<_>>();
    columns.sort_by(f64::total_cmp);
    columns.dedup();
    columns
}

/// The weight of a break column's pin at span `η`: 1 on the endwall whose polyline turns at the
/// break's `z`, falling linearly to 0 at [`BREAK_PIN_SPAN`] from it, so the column the pin moves
/// returns to the solved passage's over the spans next to the endwall instead of shearing the
/// first layer.
fn break_pin_weight(section: &OhSection, x: f64) -> f64 {
    let Some(eta) = section.span_eta else {
        return 0.0;
    };
    let Some(b) = section.meridian_breaks.iter().find(|b| b.x_m == x) else {
        return 0.0;
    };
    [eta, 1.0 - eta]
        .iter()
        .zip(&section.endwall_turns)
        .filter(|(_, turns)| turns.iter().any(|&(z, d)| z == b.z_m && d != 0.0))
        .map(|(d, _)| (1.0 - d / BREAK_PIN_SPAN).max(0.0))
        .fold(0.0, f64::max)
}

/// The endwall marks of the inlet and outlet laws (law lengths `d_in`, `d_out`) under
/// [`break_tolerances`]; the outlet's breaks at `columns` take none.
#[allow(clippy::too_many_arguments)]
fn extension_marks(
    outer: &Outer,
    n_s: usize,
    n_e: usize,
    section: &OhSection,
    law: &SpacingLaw,
    delta: f64,
    [d_in, d_out]: [f64; 2],
    columns: &[f64],
) -> [Vec<Mark>; 2] {
    if section.meridian_breaks.is_empty() {
        return [Vec::new(), Vec::new()];
    }
    let [col_a, col_b] = hole_columns_x(outer, n_s, n_e);
    let (x_in, x_out) = (section.inlet_m, section.outlet_m);
    let cap = law.inlet_outlet_m;
    let tolerances = break_tolerances(law, delta);
    let breaks = &section.meridian_breaks;
    let turns = &section.endwall_turns;
    [
        break_marks(
            breaks,
            turns,
            tolerances,
            x_in,
            1.0,
            d_in,
            col_a[0] - x_in,
            false,
            cap,
            &[],
        ),
        break_marks(
            breaks,
            turns,
            tolerances,
            x_out,
            -1.0,
            d_out,
            x_out - col_b[1],
            true,
            cap,
            columns,
        ),
    ]
}

/// Counts of the passage array (§6.3–6.6) from the ring's outer layer; `fixed` imposes
/// `(n_lo, n_in, n_out)` instead (the stations are still checked). The inlet and outlet laws
/// carry the endwall marks of the section's meridian breaks under the curvature-mark tolerance
/// `delta`, but for the outlet's break columns when `break_columns`.
#[allow(clippy::too_many_arguments)]
pub(crate) fn plan_passage(
    ring: &Ring,
    ring_plan: &RingPlan,
    n_s: usize,
    n_e: usize,
    law: &SpacingLaw,
    section: &OhSection,
    fixed: Option<(usize, usize, usize)>,
    delta: f64,
    break_columns: bool,
    interior_station_columns: &[usize],
) -> Result<PassagePlan, OhError> {
    let (pitch, x_in, x_out) = (section.pitch_m, section.inlet_m, section.outlet_m);
    let outer = outer_rows(ring, n_s, n_e, pitch);
    let nw = outer.o.len();
    let crossings = outer
        .lo
        .iter()
        .zip(&outer.up)
        .map(|(a, b)| norm(sub(*a, [b[0] - 0.0, b[1] - pitch])))
        .collect::<Vec<_>>();
    let first = first_spacing(ring_plan, law);
    let lower_count = crossings
        .iter()
        .map(|d| seg_count(0.5 * d, None, Some(first), law.growth, law.core_m))
        .fold(f64::NEG_INFINITY, f64::max);
    let n_lo = icount(lower_count).max(1);
    let col_a_max = (0..=n_e)
        .map(|m| outer.o[(nw - m) % nw][0])
        .chain(std::iter::once(outer.p0[0][0]))
        .fold(f64::NEG_INFINITY, f64::max);
    let col_b_min = (0..=n_e)
        .map(|m| outer.o[n_s + m][0])
        .chain(std::iter::once(outer.p0[n_s][0]))
        .fold(f64::INFINITY, f64::min);
    let d_in = col_a_max - x_in;
    let d_out = x_out - col_b_min;
    if !(d_in > 0.0 && d_out > 0.0) {
        return Err(OhError::StationInsideRing {
            inlet_gap_m: d_in,
            outlet_gap_m: d_out,
        });
    }
    let columns = if break_columns && !section.meridian_breaks.is_empty() {
        outlet_break_columns(&outer, n_s, n_e, section, law, delta)
    } else {
        Vec::new()
    };
    let [marks_in, marks_out] = extension_marks(
        &outer,
        n_s,
        n_e,
        section,
        law,
        delta,
        [d_in, d_out],
        &columns,
    );
    let n_in = icount(
        seg_law(
            d_in,
            Some(law.inlet_outlet_m),
            Some(first),
            &marks_in,
            law.growth,
            law.inlet_outlet_m,
        )
        .count(),
    );
    let n_out = icount(
        seg_law(
            d_out,
            Some(first),
            Some(law.inlet_outlet_m),
            &marks_out,
            law.growth,
            law.inlet_outlet_m,
        )
        .count(),
    );
    let (n_lo, n_in, n_out) = fixed.unwrap_or((n_lo, n_in, n_out));
    let layout = PassageLayout {
        n_s,
        n_e,
        n_in,
        n_out,
        n_lo,
        i_a: n_in,
        i_b: n_in + n_s,
        j_a: n_lo,
        j_b: n_lo + n_e,
        i_max: n_in + n_s + n_out,
        j_max: 2 * n_lo + n_e,
    };
    if (!interior_station_columns.is_empty()
        && interior_station_columns.len() != section.interior_stations_m.len())
        || interior_station_columns
            .iter()
            .any(|i| !((0 < *i && *i < layout.i_a) || (layout.i_b < *i && *i < layout.i_max)))
        || !interior_station_columns
            .windows(2)
            .all(|pair| pair[0] < pair[1])
    {
        return Err(OhError::Spec(
            "internal station columns must be ordered, distinct extension columns".into(),
        ));
    }
    Ok(PassagePlan {
        layout,
        first_spacing_m: first,
        inlet_length_m: d_in,
        outlet_length_m: d_out,
        crossing_min_m: crossings.iter().copied().fold(f64::INFINITY, f64::min),
        crossing_max_m: crossings.iter().copied().fold(f64::NEG_INFINITY, f64::max),
        fidelity_tolerance_m: delta,
        outlet_break_columns: break_columns,
        interior_station_columns: interior_station_columns.to_vec(),
    })
}

/// Select one common streamwise extension column for each exact station on a reference TFI grid.
/// The common column nearest the station in the reference TFI is selected; the elliptic solve
/// holds it on the plane and the ordinary folded-cell and 3-D quality audits judge the result.
pub(crate) fn select_interior_station_columns(
    lay: &PassageLayout,
    points: &[Point],
    stations: &[f64],
) -> Result<Vec<usize>, OhError> {
    if stations.is_empty() {
        return Ok(Vec::new());
    }
    let column = |i: usize| {
        (0..=lay.j_max)
            .map(|j| points[lay.index(i, j)][0])
            .collect::<Vec<_>>()
    };
    let inlet_edge = column(lay.i_a);
    let outlet_edge = column(lay.i_b);
    let mut selected = Vec::with_capacity(stations.len());
    for &station in stations {
        let candidates: Box<dyn Iterator<Item = usize>> =
            if station < inlet_edge.iter().copied().fold(f64::INFINITY, f64::min) {
                Box::new(1..lay.i_a)
            } else if station
                > outlet_edge
                    .iter()
                    .copied()
                    .fold(f64::NEG_INFINITY, f64::max)
            {
                Box::new(lay.i_b + 1..lay.i_max)
            } else {
                return Err(OhError::Spec(format!(
                    "interior station {station:e} m intersects the blade O-ring block"
                )));
            };
        let previous = selected.last().copied();
        let mut eligible = candidates
            .filter(|i| previous.is_none_or(|prior| *i > prior))
            .map(|i| {
                let own = column(i);
                let distance =
                    own.iter().map(|x| (x - station).abs()).sum::<f64>() / own.len() as f64;
                (i, distance)
            })
            .collect::<Vec<_>>();
        eligible.sort_by(|a, b| a.1.total_cmp(&b.1).then(a.0.cmp(&b.0)));
        let Some((chosen, _)) = eligible.first() else {
            return Err(OhError::Spec(format!(
                "no structured extension column can carry interior station {station:e} m"
            )));
        };
        selected.push(*chosen);
    }
    Ok(selected)
}

fn fractions(points: &[Point]) -> Vec<f64> {
    let a = arclength(points);
    let total = a[a.len() - 1];
    a.iter().map(|v| v / total).collect()
}

/// Coons TFI of a block from its boundary rows `bottom`, `top` (along `i`) and `left`, `right`
/// (along `j`); interior parameters from the boundary arclength fractions. Returns `[i][j]`.
pub fn coons(bottom: &[Point], top: &[Point], left: &[Point], right: &[Point]) -> Vec<Vec<Point>> {
    let (ni, nj) = (bottom.len(), left.len());
    let (sb, st, tl, tr) = (
        fractions(bottom),
        fractions(top),
        fractions(left),
        fractions(right),
    );
    let (b0, bn, t0, tn) = (bottom[0], bottom[ni - 1], top[0], top[ni - 1]);
    let mut out = vec![vec![[0.0; 2]; nj]; ni];
    for i in 0..ni {
        for j in 0..nj {
            let den = 1.0 - (st[i] - sb[i]) * (tr[j] - tl[j]);
            let xi = (sb[i] + tl[j] * (st[i] - sb[i])) / den;
            let eta = (tl[j] + sb[i] * (tr[j] - tl[j])) / den;
            let mut p = [0.0; 2];
            for c in 0..2 {
                p[c] = (1.0 - xi) * left[j][c]
                    + xi * right[j][c]
                    + (1.0 - eta) * bottom[i][c]
                    + eta * top[i][c]
                    - (1.0 - xi) * (1.0 - eta) * b0[c]
                    - xi * (1.0 - eta) * bn[c]
                    - (1.0 - xi) * eta * t0[c]
                    - xi * eta * tn[c];
            }
            out[i][j] = p;
        }
    }
    for (i, row) in out.iter_mut().enumerate() {
        row[0] = bottom[i];
        row[nj - 1] = top[i];
    }
    out[0].copy_from_slice(left);
    out[ni - 1].copy_from_slice(right);
    out
}

/// Points at arclength fractions `fr` of the cubic Hermite `a → b` with end tangents `ta`, `tb`
/// (sampled at 2001 uniform parameters).
fn hermite(a: Point, b: Point, ta: Point, tb: Point, fr: &[f64]) -> Vec<Point> {
    let samples = linspace(0.0, 1.0, 2001)
        .into_iter()
        .map(|u| {
            let u3 = u.powf(3.0);
            let u2 = u * u;
            let h00 = 2.0 * u3 - 3.0 * u2 + 1.0;
            let h10 = u3 - 2.0 * u2 + u;
            let h01 = -2.0 * u3 + 3.0 * u2;
            let h11 = u3 - u2;
            [
                h00 * a[0] + h10 * ta[0] + h01 * b[0] + h11 * tb[0],
                h00 * a[1] + h10 * ta[1] + h01 * b[1] + h11 * tb[1],
            ]
        })
        .collect::<Vec<_>>();
    let s = arclength(&samples);
    let total = s[s.len() - 1];
    let xs = samples.iter().map(|p| p[0]).collect::<Vec<_>>();
    let ys = samples.iter().map(|p| p[1]).collect::<Vec<_>>();
    fr.iter()
        .map(|f| {
            let at = f * total;
            [interp(at, &s, &xs), interp(at, &s, &ys)]
        })
        .collect()
}

/// Node fractions of a crossing column of length `d` with spacing `hole` at its hole end (the
/// last node when `hole_last`) under the corner hand-off: a column whose `n` intervals do not fit
/// even at uniform spacing `hole` keeps that spacing and falls with the law's growth
/// (`seg_nodes_ramp`) instead of the whole law being scaled down; otherwise the law is fitted as
/// without the hand-off.
fn handoff_crossing(d: f64, n: usize, hole: f64, law: &SpacingLaw, hole_last: bool) -> Vec<f64> {
    let (head, tail) = if hole_last {
        (None, Some(hole))
    } else {
        (Some(hole), None)
    };
    // Uniform spacing `hole` holding fewer than `n` intervals is when the law has too few.
    if d / hole < n as f64 - 1e-12
        && let Some(from_hole) = seg_nodes_ramp(d, n, hole, law.growth)
    {
        return if hole_last {
            from_hole.iter().rev().map(|f| 1.0 - f).collect()
        } else {
            from_hole
        };
    }
    seg_nodes_fit(d, n, head, tail, law.growth, law.core_m)
}

/// The periodic line's station position: the passage's own `own`, or the fixed `target` (the
/// machine chose its representative modulo the pitch once for the whole row).
fn station_phase(own: f64, target: Option<f64>) -> f64 {
    target.unwrap_or(own)
}

/// The TFI initial grid of the planned passage (§7); with a corner hand-off the corner columns
/// start at its column spacings and over-counted columns keep their hole-end spacing.
pub(crate) fn build_passage(
    ring: &Ring,
    plan: &PassagePlan,
    law: &SpacingLaw,
    section: &OhSection,
    handoff: Option<&CornerHandoff>,
) -> Passage {
    let (pitch, x_in, x_out) = (section.pitch_m, section.inlet_m, section.outlet_m);
    let lay = plan.layout;
    let (n_s, n_e, n_lo) = (lay.n_s, lay.n_e, lay.n_lo);
    let (ia, ib, ja, jb, imax, jmax) = (lay.i_a, lay.i_b, lay.j_a, lay.j_b, lay.i_max, lay.j_max);
    let tau = [0.0, pitch];
    let outer = outer_rows(ring, n_s, n_e, pitch);
    let first = plan.first_spacing_m;
    let mut h = vec![[f64::NAN; 2]; (imax + 1) * (jmax + 1)];
    let at = |i: usize, j: usize| lay.index(i, j);
    for (i, j, k) in lay.hole_boundary() {
        h[at(i, j)] = outer.o[k];
    }
    let mut col_lo = Vec::with_capacity(n_s + 1);
    let mut col_up = Vec::with_capacity(n_s + 1);
    for m in 0..=n_s {
        let (a, b) = (outer.p0[m], outer.lo[m]);
        let d = norm(sub(b, a));
        let fr = match handoff {
            None => seg_nodes_fit(d, n_lo, None, Some(first), law.growth, law.core_m),
            Some(handoff) => {
                let hole = match m {
                    0 => handoff.column_m[0],
                    _ if m == n_s => handoff.column_m[1],
                    _ => first,
                };
                handoff_crossing(d, n_lo, hole, law, true)
            }
        };
        let ab = sub(b, a);
        for (j, f) in fr.iter().enumerate() {
            h[at(ia + m, j)] = [a[0] + f * ab[0], a[1] + f * ab[1]];
        }
        let (a2, b2) = (outer.up[m], add(outer.p0[m], tau));
        let d2 = norm(sub(b2, a2));
        let fr2 = match handoff {
            None => seg_nodes_fit(d2, n_lo, Some(first), None, law.growth, law.core_m),
            Some(handoff) => {
                let hole = match m {
                    0 => handoff.column_m[3],
                    _ if m == n_s => handoff.column_m[2],
                    _ => first,
                };
                handoff_crossing(d2, n_lo, hole, law, false)
            }
        };
        let ab2 = sub(b2, a2);
        for (j, f) in fr2.iter().enumerate() {
            h[at(ia + m, jb + j)] = [a2[0] + f * ab2[0], a2[1] + f * ab2[1]];
        }
        col_lo.push(fr.iter().map(|f| f * d).collect::<Vec<_>>());
        col_up.push(fr2.iter().map(|f| f * d2).collect::<Vec<_>>());
    }
    let column = |h: &[Point], i: usize, j0: usize, j1: usize| -> Vec<Point> {
        (j0..=j1).map(|j| h[at(i, j)]).collect()
    };
    let row = |h: &[Point], j: usize, i0: usize, i1: usize| -> Vec<Point> {
        (i0..=i1).map(|i| h[at(i, j)]).collect()
    };
    let lower = coons(
        &row(&h, 0, ia, ib),
        &row(&h, ja, ia, ib),
        &column(&h, ia, 0, ja),
        &column(&h, ib, 0, ja),
    );
    for (di, values) in lower.iter().enumerate() {
        for (j, p) in values.iter().enumerate() {
            h[at(ia + di, j)] = *p;
        }
    }
    let upper = coons(
        &row(&h, jb, ia, ib),
        &row(&h, jmax, ia, ib),
        &column(&h, ia, jb, jmax),
        &column(&h, ib, jb, jmax),
    );
    for (di, values) in upper.iter().enumerate() {
        for (dj, p) in values.iter().enumerate() {
            h[at(ia + di, jb + dj)] = *p;
        }
    }
    let p0 = &outer.p0;
    let d0 = {
        let d = sub(p0[0], p0[1]);
        let length = norm(d);
        [d[0] / length, d[1] / length]
    };
    let slope0 = if d0[0] < -1e-6 { d0[1] / d0[0] } else { 0.0 };
    let y_in = station_phase(
        p0[0][1] + 0.5 * slope0 * (x_in - p0[0][0]),
        section.station_y_m[0],
    );
    let a_in = [x_in, y_in];
    let lh = norm(sub(p0[0], a_in));
    let columns = if plan.outlet_break_columns && !section.meridian_breaks.is_empty() {
        outlet_break_columns(&outer, n_s, n_e, section, law, plan.fidelity_tolerance_m)
    } else {
        Vec::new()
    };
    let [marks_in, marks_out] = extension_marks(
        &outer,
        n_s,
        n_e,
        section,
        law,
        plan.fidelity_tolerance_m,
        [plan.inlet_length_m, plan.outlet_length_m],
        &columns,
    );
    let fractions_of = |length: f64, n: usize, start: f64, end: f64, marks: &[Mark]| {
        seg_law(
            length,
            Some(start),
            Some(end),
            marks,
            law.growth,
            law.inlet_outlet_m,
        )
        .nodes(n)
        .into_iter()
        .map(|s| s / length)
        .collect::<Vec<f64>>()
    };
    let fr_in = fractions_of(
        plan.inlet_length_m,
        lay.n_in,
        law.inlet_outlet_m,
        first,
        &marks_in,
    );
    let mut row0_in = hermite(a_in, p0[0], [lh, 0.0], [-d0[0] * lh, -d0[1] * lh], &fr_in);
    let last_in = row0_in.len() - 1;
    row0_in[last_in] = p0[0];
    let d1 = {
        let d = sub(p0[n_s], p0[n_s - 1]);
        let length = norm(d);
        [d[0] / length, d[1] / length]
    };
    let slope1 = if d1[0] > 1e-6 { d1[1] / d1[0] } else { 0.0 };
    let y_out = station_phase(
        p0[n_s][1] + 0.5 * slope1 * (x_out - p0[n_s][0]),
        section.station_y_m[1],
    );
    let b_out = [x_out, y_out];
    let lh2 = norm(sub(b_out, p0[n_s]));
    let fr_out = fractions_of(
        plan.outlet_length_m,
        lay.n_out,
        first,
        law.inlet_outlet_m,
        &marks_out,
    );
    let mut row0_out = hermite(
        p0[n_s],
        b_out,
        [d1[0] * lh2, d1[1] * lh2],
        [lh2, 0.0],
        &fr_out,
    );
    row0_out[0] = p0[n_s];
    let station = |column: &[Point], x: f64, y: f64| -> (Vec<Point>, Vec<f64>) {
        let s = arclength(column);
        let total = s[jmax];
        let eta = (0..=jmax)
            .map(|j| 0.5 * j as f64 / jmax as f64 + 0.5 * s[j] / total)
            .collect::<Vec<_>>();
        let nodes = eta.iter().map(|e| [x, y + pitch * e]).collect();
        (nodes, eta.iter().map(|e| e * pitch).collect())
    };
    let shifted = |points: &[Point]| -> Vec<Point> {
        points
            .iter()
            .map(|p| [p[0] + tau[0], p[1] + tau[1]])
            .collect()
    };
    let col_a = column(&h, ia, 0, jmax);
    let (left, eta_in) = station(&col_a, x_in, y_in);
    let inlet = coons(&row0_in, &shifted(&row0_in), &left, &col_a);
    for (i, values) in inlet.iter().enumerate() {
        for (j, p) in values.iter().enumerate() {
            h[at(i, j)] = *p;
        }
    }
    let col_b = column(&h, ib, 0, jmax);
    let (right, eta_out) = station(&col_b, x_out, y_out);
    let outlet = coons(&row0_out, &shifted(&row0_out), &col_b, &right);
    for (di, values) in outlet.iter().enumerate() {
        for (j, p) in values.iter().enumerate() {
            h[at(ib + di, j)] = *p;
        }
    }
    for (i, j, k) in lay.hole_boundary() {
        h[at(i, j)] = outer.o[k];
    }
    for i in ia + 1..ib {
        for j in ja + 1..jb {
            h[at(i, j)] = [f64::NAN; 2];
        }
    }
    for i in 0..=imax {
        let p = h[at(i, 0)];
        h[at(i, jmax)] = [p[0] + tau[0], p[1] + tau[1]];
    }
    let mut row0 = row0_in[..last_in].to_vec();
    row0.extend_from_slice(p0);
    row0.extend_from_slice(&row0_out[1..]);
    Passage {
        plan: plan.clone(),
        points: h,
        x_in_m: x_in,
        x_out_m: x_out,
        y_in_m: y_in,
        y_out_m: y_out,
        prescribed: Prescribed {
            row0,
            col_lo,
            col_up,
            eta_in,
            eta_out,
        },
        break_pins: columns
            .iter()
            .map(|&x| (x, break_pin_weight(section, x)))
            .filter(|&(_, w)| w > 0.0)
            .collect(),
        interior_station_pins: plan
            .interior_station_columns
            .iter()
            .copied()
            .zip(section.interior_stations_m.iter().copied())
            .collect(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const CAP: f64 = 1.75e-3;
    const TOLERANCES: [f64; 2] = [2.8e-5, 5.6e-5];
    const NO_TURNS: [Vec<(f64, f64)>; 2] = [Vec::new(), Vec::new()];

    fn steep(x_m: f64) -> MeridianBreak {
        MeridianBreak {
            x_m,
            z_m: x_m,
            sag_per_spacing: 0.04,
            endwall_slope_change: 0.16,
        }
    }

    /// A break 25 mm into a 40 mm inlet block whose rows are 30 to 40 mm long, steep enough at an
    /// endwall to sag past the screen at the cap: the rows map it to law distances 25 … 33.3 mm,
    /// where the marks hold the law under `h_b t / 25 mm`; the outlet measures the same distances
    /// from its hole side.
    #[test]
    fn a_break_past_the_screen_is_marked_along_the_rows_it_crosses() {
        let h_b = TOLERANCES[0] / 0.04;
        let marks = break_marks(
            &[steep(0.025)],
            &NO_TURNS,
            TOLERANCES,
            0.0,
            1.0,
            0.04,
            0.03,
            false,
            CAP,
            &[],
        );
        let far = 0.025 * 0.04 / 0.03;
        assert!((marks[0].0 - 0.025).abs() < 1e-15 && (marks[0].1 - h_b).abs() < 1e-15);
        assert!((marks.last().unwrap().0 - far).abs() < 1e-15);
        for (t, h) in &marks {
            assert!((h - h_b * t / 0.025).abs() < 1e-15, "{t} {h}");
        }
        for w in marks.windows(2) {
            assert!((w[1].0 - w[0].0) <= w[0].1 * (1.0 + 1e-12), "{w:?}");
        }
        let outlet = break_marks(
            &[steep(0.015)],
            &NO_TURNS,
            TOLERANCES,
            0.04,
            -1.0,
            0.04,
            0.03,
            true,
            CAP,
            &[],
        );
        assert_eq!(outlet.len(), marks.len());
        for (a, b) in outlet.iter().zip(&marks) {
            assert!((a.0 - (0.04 - b.0)).abs() < 1e-15 && (a.1 - b.1).abs() < 1e-15);
        }
    }

    /// A break whose endwalls turn too little to sag past the screen at the cap, one outside the
    /// block, and a flat meridian are not marked, so the law and its nodes are the unmarked law's
    /// to the bit.
    #[test]
    fn a_break_under_the_screen_leaves_the_law_unchanged() {
        let gentle = MeridianBreak {
            endwall_slope_change: 0.9 * 4.0 * TOLERANCES[1] / CAP,
            ..steep(0.025)
        };
        let marks = break_marks(
            &[gentle, steep(0.05)],
            &NO_TURNS,
            TOLERANCES,
            0.0,
            1.0,
            0.04,
            0.03,
            false,
            CAP,
            &[],
        );
        assert!(marks.is_empty());
        let plain = seg_law(0.04, Some(CAP), Some(2e-4), &[], 1.18, CAP);
        let marked = seg_law(0.04, Some(CAP), Some(2e-4), &marks, 1.18, CAP);
        assert_eq!(plain, marked);
        let n = icount(plain.count());
        assert_eq!(plain.nodes(n), marked.nodes(n));
    }

    /// A turn the sampled flow path splits between two samples 0.56 mm apart is judged whole: each
    /// half alone sags under the screen at the cap, the two together past it, so both halves are
    /// marked, at the spacing their summed sag allows; the same turn in one sample is marked by the
    /// per-break rule.
    #[test]
    fn a_turn_split_between_two_samples_is_judged_whole() {
        let half = |z_m: f64, change: f64| MeridianBreak {
            x_m: z_m,
            z_m,
            sag_per_spacing: 0.25 * change,
            endwall_slope_change: change,
        };
        let (cap, tolerances) = (2e-3, [2.8e-5, 5e-5]);
        let (z1, z2) = (0.02475, 0.02531);
        let split = [half(z1, 0.0817), half(z2, 0.0653)];
        let turns = [vec![(z1, -0.0817), (z2, -0.0653)], Vec::new()];
        for b in &split {
            assert!(0.25 * b.endwall_slope_change * cap < tolerances[1]);
        }
        assert!(joint_sag(&turns[0], z1, cap) > tolerances[1]);
        let marks = break_marks(
            &split,
            &turns,
            tolerances,
            0.0,
            1.0,
            0.04,
            0.03,
            false,
            cap,
            &[],
        );
        let h_b = tolerances[0] / (0.25 * (0.0817 + 0.0653));
        assert!(!marks.is_empty());
        assert!((marks[0].1 - h_b).abs() < 1e-15, "{:?}", marks[0]);
        let whole = [half(0.025, 0.147)];
        let one = [vec![(0.025, -0.147)], Vec::new()];
        assert!(
            !break_marks(
                &whole,
                &one,
                tolerances,
                0.0,
                1.0,
                0.04,
                0.03,
                false,
                cap,
                &[]
            )
            .is_empty()
        );
        assert!(
            break_marks(
                &split,
                &NO_TURNS,
                tolerances,
                0.0,
                1.0,
                0.04,
                0.03,
                false,
                cap,
                &[]
            )
            .is_empty()
        );
    }

    /// A break column takes none of its break's marks; the law's other breaks keep theirs.
    #[test]
    fn a_break_column_takes_no_marks() {
        let breaks = [steep(0.015), steep(0.03)];
        let all = break_marks(
            &breaks,
            &NO_TURNS,
            TOLERANCES,
            0.04,
            -1.0,
            0.04,
            0.03,
            true,
            CAP,
            &[],
        );
        let rest = break_marks(
            &breaks,
            &NO_TURNS,
            TOLERANCES,
            0.04,
            -1.0,
            0.04,
            0.03,
            true,
            CAP,
            &[0.015],
        );
        let only = break_marks(
            &breaks[1..],
            &NO_TURNS,
            TOLERANCES,
            0.04,
            -1.0,
            0.04,
            0.03,
            true,
            CAP,
            &[],
        );
        assert!(rest.len() < all.len() && !rest.is_empty());
        assert_eq!(rest, only);
    }
}
