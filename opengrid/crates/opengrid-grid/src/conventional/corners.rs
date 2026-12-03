//! Hole corners with the `facing` rule (ARCHITECTURE.md §7.2, D35).

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use super::wall::Wall;
use super::{FixedLayout, OhError, OhParams, SpacingLaw};
use crate::planar::{Point, dot, norm, sub};

/// Blends between the legacy cap end and the channel foot tried for each crossing pair.
pub const FACING_BETAS: [f64; 5] = [0.0, 0.25, 0.5, 0.75, 1.0];

/// Half-width of a continued channel-foot search, as a fraction of the side
/// (ARCHITECTURE.md §7.3).
pub const FOOT_WINDOW: f64 = 0.15;

/// Choice of one passage-crossing corner pair.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FacingChoice {
    pub beta: f64,
    /// Worst angle (degrees) between the crossing segment and the two wall normals, rounded to 1e-9.
    pub shear_deg: f64,
    pub s_m: [f64; 2],
}

/// Hole corners P1..P4 as loop arclengths, with the quantities that placed them.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct HoleCorners {
    /// P1 (lower start), P2 (lower end), P3 (upper start), P4 (upper end).
    pub s_m: [f64; 4],
    pub legacy_m: [f64; 4],
    pub channel_m: [f64; 4],
    pub le_cap_m: f64,
    pub te_cap_m: f64,
    pub le_radius_m: f64,
    pub te_radius_m: f64,
    /// `[te_lo, te_up, le_lo, le_up]`.
    pub extents_m: [f64; 4],
    /// Channel feet: lower LE, lower TE, upper TE, upper LE.
    pub feet_m: [f64; 4],
    pub le_pair: FacingChoice,
    pub te_pair: FacingChoice,
}

/// `x` rounded to `digits` decimals (correctly rounded decimal, ties to even).
fn round_decimals(x: f64, digits: usize) -> f64 {
    format!("{x:.digits$}")
        .parse()
        .expect("formatted float parses")
}

fn angle_deg(a: Point, b: Point) -> f64 {
    dot(a, b).clamp(-1.0, 1.0).acos().to_degrees()
}

/// Everything the facing rule decides from: TE/LE extents, edge radii and legacy caps, the channel
/// feet and the channel corners derived from them.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct CornerFrame {
    pub extents: [f64; 4],
    pub le_radius: f64,
    pub te_radius: f64,
    pub le_cap: f64,
    pub te_cap: f64,
    pub legacy: [f64; 4],
    pub feet: [f64; 4],
    pub channel: [f64; 4],
    half: f64,
    tau: Point,
}

/// The channel feet of `wall` (lower LE, lower TE, upper TE, upper LE): the points of each side
/// nearest the neighbouring blades' LE and TE, within ±[`FOOT_WINDOW`] of `foot_hints` (side
/// fractions) when given.
pub(crate) fn channel_feet(wall: &Wall<'_>, foot_hints: Option<[f64; 4]>) -> [f64; 4] {
    let tau = [0.0, wall.section.pitch_m];
    let hint = |k: usize| foot_hints.map(|h| h[k]);
    [
        wall.foot(sub(wall.le, tau), false, hint(0), FOOT_WINDOW),
        wall.foot(sub(wall.te_mid, tau), false, hint(1), FOOT_WINDOW),
        wall.foot(
            [wall.te_mid[0] + tau[0], wall.te_mid[1] + tau[1]],
            true,
            hint(2),
            FOOT_WINDOW,
        ),
        wall.foot(
            [wall.le[0] + tau[0], wall.le[1] + tau[1]],
            true,
            hint(3),
            FOOT_WINDOW,
        ),
    ]
}

/// Arclengths on `wall` as fractions of their side: the first two of the lower side from the LE,
/// the last two of the upper side from its TE landmark.
pub(crate) fn side_fractions(wall: &Wall<'_>, s: [f64; 4]) -> [f64; 4] {
    let (tel, teu, length) = (wall.s_tel, wall.s_teu, wall.length);
    [
        s[0] / tel,
        s[1] / tel,
        (s[2] - teu) / (length - teu),
        (s[3] - teu) / (length - teu),
    ]
}

/// The facing rule's frame of `wall`; `foot_hints` (side fractions) continue the channel feet
/// within ±[`FOOT_WINDOW`] of a neighbouring span's feet.
pub(crate) fn corner_frame(
    wall: &Wall<'_>,
    law: &SpacingLaw,
    params: &OhParams,
    foot_hints: Option<[f64; 4]>,
) -> Result<CornerFrame, OhError> {
    let chord = law.chord_m;
    let (te_lo, te_up, le_lo, le_up) = wall.extents(params.feature_reach * chord);
    let lower = te_lo - le_lo;
    let upper = le_up - te_up;
    let reach = params.cap_max_side * lower.min(upper);
    let le_radius = wall.edge_radius(le_up - wall.length, le_lo, reach / 3.0)?;
    let te_radius = wall.edge_radius(te_lo, te_up, reach / 3.0)?;
    let clip = |value: f64| value.max(params.cap_min_le * law.le_te_m).min(reach);
    let le_cap = clip(params.cap_factor * le_radius);
    let te_cap = clip(params.cap_factor * te_radius);
    let legacy = [
        le_lo + le_cap,
        te_lo - te_cap,
        te_up + te_cap,
        le_up - le_cap,
    ];
    let tau = [0.0, wall.section.pitch_m];
    let feet = channel_feet(wall, foot_hints);
    let min_arc = 0.1 * lower.min(upper);
    let mut s1 = feet[0].max(legacy[0]);
    let mut s2 = feet[1].min(legacy[1]);
    let mut s3 = feet[2].max(legacy[2]);
    let mut s4 = feet[3].min(legacy[3]);
    if s2 - s1 < min_arc {
        let mid = 0.5 * (s1 + s2);
        (s1, s2) = (
            legacy[0].max(mid - 0.5 * min_arc),
            legacy[1].min(mid + 0.5 * min_arc),
        );
    }
    if s4 - s3 < min_arc {
        let mid = 0.5 * (s3 + s4);
        (s3, s4) = (
            legacy[2].max(mid - 0.5 * min_arc),
            legacy[3].min(mid + 0.5 * min_arc),
        );
    }
    Ok(CornerFrame {
        extents: [te_lo, te_up, le_lo, le_up],
        le_radius,
        te_radius,
        le_cap,
        te_cap,
        legacy,
        feet,
        channel: [s1, s2, s3, s4],
        half: 0.005 * chord,
        tau,
    })
}

/// The worst angle (degrees) between the segment joining `sa` to the translated `sb` and the wall
/// normals at both ends.
fn crossing_angle(wall: &Wall<'_>, frame: &CornerFrame, sa: f64, sb: f64) -> Result<f64, OhError> {
    let pa = wall.eval(sa)?;
    let pb = sub(wall.eval(sb)?, frame.tau);
    let d = sub(pb, pa);
    let length = norm(d);
    let seg = [d[0] / length, d[1] / length];
    let at_a = angle_deg(seg, wall.normal(sa, frame.half)?);
    let at_b = angle_deg([-seg[0], -seg[1]], wall.normal(sb, frame.half)?);
    Ok(at_a.max(at_b))
}

/// The crossing pair `(a, b)` (corner indices) chosen among `betas`: smallest rounded worst
/// angle, ties to the larger β.
pub(crate) fn facing_pair(
    wall: &Wall<'_>,
    frame: &CornerFrame,
    a: usize,
    b: usize,
    betas: &[f64],
) -> Result<FacingChoice, OhError> {
    let (legacy, channel) = (frame.legacy, frame.channel);
    let mut best: Option<(f64, f64, f64, f64)> = None;
    for &beta in betas {
        let sa = legacy[a] + beta * (channel[a] - legacy[a]);
        let sb = legacy[b] + beta * (channel[b] - legacy[b]);
        let angle = crossing_angle(wall, frame, sa, sb)?;
        let candidate = (round_decimals(angle, 9), -beta, sa, sb);
        let better = match best {
            None => true,
            Some(current) => candidate.partial_cmp(&current) == Some(std::cmp::Ordering::Less),
        };
        if better {
            best = Some(candidate);
        }
    }
    let (shear_deg, negative_beta, sa, sb) = best.expect("at least one candidate");
    Ok(FacingChoice {
        beta: -negative_beta,
        shear_deg,
        s_m: [sa, sb],
    })
}

/// The rounded worst crossing angle of each pair at every β of [`FACING_BETAS`]:
/// `[β][LE pair, TE pair]`.
pub(crate) fn facing_angles(
    wall: &Wall<'_>,
    frame: &CornerFrame,
) -> Result<[[f64; 2]; 5], OhError> {
    let mut out = [[0.0; 2]; 5];
    for (row, beta) in out.iter_mut().zip(FACING_BETAS) {
        *row = [
            facing_pair(wall, frame, 0, 3, &[beta])?.shear_deg,
            facing_pair(wall, frame, 1, 2, &[beta])?.shear_deg,
        ];
    }
    Ok(out)
}

/// The hole corners of `frame`: each pair by the facing rule (or at the imposed β), or at the
/// imposed side fractions of `fixed`.
pub(crate) fn corners_in_frame(
    wall: &Wall<'_>,
    frame: &CornerFrame,
    fixed: &FixedLayout,
) -> Result<HoleCorners, OhError> {
    let betas = |pair: usize| match fixed.betas {
        Some(betas) => vec![betas[pair]],
        None => FACING_BETAS.to_vec(),
    };
    let mut le_pair = facing_pair(wall, frame, 0, 3, &betas(0))?;
    let mut te_pair = facing_pair(wall, frame, 1, 2, &betas(1))?;
    if let Some(fractions) = fixed.corner_fractions {
        let lower = wall.s_tel;
        let upper_len = wall.length - wall.s_teu;
        let mut s = [
            fractions[0] * lower,
            fractions[1] * lower,
            wall.s_teu + fractions[2] * upper_len,
            wall.s_teu + fractions[3] * upper_len,
        ];
        // A hole corner attached to a sharp wall vertex (both bracketing controls place it there:
        // a channel foot on a square edge's corner) is placed on the vertex; its interpolated
        // side fraction would miss it by up to a micron (order 067 E3).
        if let Some(attached) = fixed.corner_sharp {
            for (value, rank) in s.iter_mut().zip(attached) {
                if let Some(rank) = rank
                    && let Some(&corner) = wall.sharp.get(rank)
                {
                    *value = corner;
                }
            }
        }
        le_pair = FacingChoice {
            beta: le_pair.beta,
            shear_deg: crossing_angle(wall, frame, s[0], s[3])?,
            s_m: [s[0], s[3]],
        };
        te_pair = FacingChoice {
            beta: te_pair.beta,
            shear_deg: crossing_angle(wall, frame, s[1], s[2])?,
            s_m: [s[1], s[2]],
        };
    }
    let [te_lo, te_up, le_lo, le_up] = frame.extents;
    Ok(HoleCorners {
        s_m: [
            le_pair.s_m[0],
            te_pair.s_m[0],
            te_pair.s_m[1],
            le_pair.s_m[1],
        ],
        legacy_m: frame.legacy,
        channel_m: frame.channel,
        le_cap_m: frame.le_cap,
        te_cap_m: frame.te_cap,
        le_radius_m: frame.le_radius,
        te_radius_m: frame.te_radius,
        extents_m: [te_lo, te_up, le_lo, le_up],
        feet_m: frame.feet,
        le_pair,
        te_pair,
    })
}

pub(crate) fn place_corners(
    wall: &Wall<'_>,
    law: &SpacingLaw,
    params: &OhParams,
    fixed: &FixedLayout,
) -> Result<HoleCorners, OhError> {
    let frame = corner_frame(wall, law, params, fixed.foot_hints)?;
    corners_in_frame(wall, &frame, fixed)
}
