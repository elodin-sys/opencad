//! Counterclockwise wall loop from the LE, landmarks and evaluation (ARCHITECTURE.md §7.2).

use super::OhError;
use super::section::OhSection;
use crate::planar::{Point, cross, dot, linspace, median, norm, sub};

/// The wall loop processed counterclockwise (blade on the left) from the LE landmark.
#[derive(Debug, Clone)]
pub(crate) struct Wall<'a> {
    pub section: &'a OhSection,
    /// CCW vertices from the LE.
    pub points: Vec<Point>,
    /// Arclength at the vertices, closed (`points.len() + 1` entries).
    pub sig: Vec<f64>,
    pub length: f64,
    /// TE corner on the lower (pressure) side and on the upper (suction) side.
    pub s_tel: f64,
    pub s_teu: f64,
    /// Arclength of the sharp vertices, sorted.
    pub sharp: Vec<f64>,
    /// Turning angle (degrees, + convex) at each vertex.
    pub turning: Vec<f64>,
    /// Analytic parameter at both ends of each segment (NaN on the straight TE closure).
    pub u_seg: Option<Vec<[f64; 2]>>,
    pub te_mid: Point,
    pub le: Point,
}

impl<'a> Wall<'a> {
    pub fn new(section: &'a OhSection, sharp_deg: f64) -> Result<Self, OhError> {
        let n = section.loop_m.len();
        let le = section.leading_edge;
        let order = (0..=le).rev().chain((le + 1..n).rev()).collect::<Vec<_>>();
        let points = order.iter().map(|&k| section.loop_m[k]).collect::<Vec<_>>();
        let m = points.len();
        let mut sig = Vec::with_capacity(m + 1);
        sig.push(0.0);
        let mut total = 0.0;
        for k in 0..m {
            let length = norm(sub(points[(k + 1) % m], points[k]));
            if length.is_nan() || length <= 0.0 {
                return Err(OhError::InvalidSection(
                    "repeated vertex in the wall loop".into(),
                ));
            }
            total += length;
            sig.push(total);
        }
        let length = sig[m];
        let k_tel = le;
        let k_teu = if section.closed_te { le } else { le + 1 };
        let turning = (0..m)
            .map(|k| {
                let d0 = sub(points[k], points[(k + m - 1) % m]);
                let d1 = sub(points[(k + 1) % m], points[k]);
                cross(d0, d1).atan2(dot(d0, d1)).to_degrees()
            })
            .collect::<Vec<_>>();
        let mut sharp = (0..m)
            .filter(|&k| turning[k].abs() >= sharp_deg)
            .map(|k| sig[k])
            .collect::<Vec<_>>();
        sharp.sort_by(f64::total_cmp);
        let u_seg = section.analytic.as_ref().map(|analytic| {
            let u = order.iter().map(|&k| analytic.u[k]).collect::<Vec<_>>();
            let mut segments = (0..m).map(|k| [u[k], u[(k + 1) % m]]).collect::<Vec<_>>();
            if section.closed_te {
                segments[le][0] = 1.0;
            } else {
                segments[k_tel] = [f64::NAN, f64::NAN];
            }
            segments
        });
        let te_mid = [
            0.5 * (points[k_tel][0] + points[k_teu][0]),
            0.5 * (points[k_tel][1] + points[k_teu][1]),
        ];
        Ok(Self {
            section,
            le: points[0],
            points,
            sig,
            length,
            s_tel: 0.0,
            s_teu: 0.0,
            sharp,
            turning,
            u_seg,
            te_mid,
        }
        .with_te(k_tel, k_teu))
    }

    fn with_te(mut self, k_tel: usize, k_teu: usize) -> Self {
        self.s_tel = self.sig[k_tel];
        self.s_teu = self.sig[k_teu];
        self
    }

    /// Point at arclength `s` (taken modulo the loop length): linear on the polyline, on the
    /// formula for analytic segments, vertices bit-exact.
    pub fn eval(&self, s: f64) -> Result<Point, OhError> {
        let m = self.points.len();
        let s = s.rem_euclid(self.length);
        let seg = self
            .sig
            .partition_point(|v| *v <= s)
            .saturating_sub(1)
            .min(m - 1);
        let a = self.points[seg];
        let b = self.points[(seg + 1) % m];
        let t = (s - self.sig[seg]) / (self.sig[seg + 1] - self.sig[seg]);
        if t == 0.0 {
            return Ok(a);
        }
        if let (Some(u_seg), Some(analytic)) = (&self.u_seg, &self.section.analytic) {
            let [ua, ub] = u_seg[seg];
            if !ua.is_nan() {
                return analytic.evaluate(ua + t * (ub - ua));
            }
        }
        Ok([a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])])
    }

    /// Arclength of the point of the lower (`upper == false`) or upper side nearest to `q`; with
    /// `hint`, nearest within ±`window` (fractions of the side) of the side fraction `hint`.
    pub fn foot(&self, q: Point, upper: bool, hint: Option<f64>, window: f64) -> f64 {
        let (mut lo, mut hi) = if upper {
            (self.s_teu, self.length)
        } else {
            (0.0, self.s_tel)
        };
        if let Some(hint) = hint {
            let side = hi - lo;
            let centre = lo + hint * side;
            (lo, hi) = (
                (centre - window * side).max(lo),
                (centre + window * side).min(hi),
            );
        }
        let m = self.points.len();
        let i0 = self.sig.partition_point(|v| *v < lo);
        let i1 = self.sig.partition_point(|v| *v < hi);
        let mut best = (f64::INFINITY, 0usize, 0.0);
        for index in i0..i1.max(i0 + 1) {
            let a = self.points[index % m];
            let b = self.points[(index + 1) % m];
            let ab = sub(b, a);
            let t = (dot(sub(q, a), ab) / dot(ab, ab).max(1e-300)).clamp(0.0, 1.0);
            let d = norm(sub([a[0] + t * ab[0], a[1] + t * ab[1]], q));
            if d < best.0 {
                best = (d, index, t);
            }
        }
        let (_, index, t) = best;
        let s = self.sig[index] + t * (self.sig[index + 1] - self.sig[index]);
        s.max(lo).min(hi)
    }

    /// Outward unit normal from the chord over `±half` around `s`.
    pub fn normal(&self, s: f64, half: f64) -> Result<Point, OhError> {
        let a = self.eval(s - half)?;
        let b = self.eval(s + half)?;
        let d = sub(b, a);
        let length = norm(d);
        let t = [d[0] / length, d[1] / length];
        Ok([t[1], -t[0]])
    }

    /// Smallest circumradius of `(P(s0 - s), P(mid), P(s1 + s))` for `s` in `[2 ds, max(reach, 3 ds)]`.
    pub fn edge_radius(&self, s0: f64, s1: f64, reach: f64) -> Result<f64, OhError> {
        let diffs = self.sig.windows(2).map(|w| w[1] - w[0]).collect::<Vec<_>>();
        let ds = median(&diffs);
        let offsets = linspace(2.0 * ds, reach.max(3.0 * ds), 200);
        let o = if s1 > s0 {
            self.eval(0.5 * (s0 + s1))?
        } else {
            self.eval(s0)?
        };
        let mut best = f64::INFINITY;
        for offset in offsets {
            let p = self.eval(s0 - offset)?;
            let q = self.eval(s1 + offset)?;
            let (po, qo) = (sub(p, o), sub(q, o));
            let (u, v, w) = (norm(po), norm(qo), norm(sub(p, q)));
            let area = cross(po, qo).abs();
            best = best.min(u * v * w / (2.0 * area).max(1e-300));
        }
        Ok(best)
    }

    /// TE region `[te_lo, te_up]` and LE anchors `le_lo`, `le_up` (§2.3).
    pub fn extents(&self, reach: f64) -> (f64, f64, f64, f64) {
        let (mut te_lo, mut te_up) = (self.s_tel, self.s_teu);
        for &s in &self.sharp {
            if self.s_tel - reach <= s && s < self.s_tel {
                te_lo = te_lo.min(s);
            }
            if self.s_teu < s && s <= self.s_teu + reach {
                te_up = te_up.max(s);
            }
        }
        let (mut le_lo, mut le_up) = (0.0_f64, self.length);
        for &s in &self.sharp {
            if 0.0 < s && s <= reach {
                le_lo = le_lo.max(s);
            }
            if self.length - reach <= s && s < self.length {
                le_up = le_up.min(s);
            }
        }
        (te_lo, te_up, le_lo, le_up)
    }
}
