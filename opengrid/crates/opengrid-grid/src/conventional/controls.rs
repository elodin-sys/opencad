//! Spacing controls of the elliptic solve (order-028 §8.3, §8.4).
//!
//! C1: `φ = -S''/S'` along the prescribed periodic line and the two hole edges, `ψ = -T''/T'` along
//! the prescribed crossing columns, the composite hole-side columns and the station distributions,
//! interpolated linearly across each region; nothing is taken from the TFI interior or the
//! evolving grid. C2 adds feedback that drives the first passage spacing off each hole edge toward
//! the prescribed target (the ring's next spacing).

use serde::{Deserialize, Serialize};

use super::passage::{CornerHandoff, PassageLayout, Prescribed};
use crate::elliptic::StructuredGrid;
use crate::planar::{Point, arclength, norm, sub};

/// Clamp of every control value.
pub const CLAMP: f64 = 1.5;
/// C2 gain and decay away from the edge.
pub const C2_GAIN: f64 = 0.3;
pub const C2_DECAY: f64 = 0.5;
/// Corner hand-off: nodes past each corner along the corner columns that continue the LE and TE
/// edges' feedback, and its decay into the inlet and outlet blocks.
pub const HANDOFF_NODES: usize = 8;
pub const HANDOFF_DECAY: f64 = 0.15;

/// `-s''/s'` at the interior points of a cumulative distribution (central differences).
fn curvature(s: &[f64]) -> Vec<f64> {
    s.windows(3)
        .map(|w| {
            let d2 = w[2] - 2.0 * w[1] + w[0];
            let d1 = 0.5 * (w[2] - w[0]);
            -d2 / d1
        })
        .collect()
}

/// `-T''/T'` at `j = 0..J-1` of a periodic distribution `T(0..=J)`, `T(J) = T(0) + period`.
fn periodic_curvature(t: &[f64], period: f64) -> Vec<f64> {
    let j = t.len() - 1;
    let mut extended = Vec::with_capacity(t.len() + 2);
    extended.push(t[j - 1] - period);
    extended.extend_from_slice(t);
    extended.push(t[1] + period);
    let mut out = curvature(&extended);
    out.truncate(j);
    out
}

/// C1 control fields `(φ, ψ)` per solver node `(i, j)`, `i = 0..=I`, `j = 0..J-1`.
pub fn c1_controls(
    layout: &PassageLayout,
    prescribed: &Prescribed,
    outer: &[Point],
    pitch: f64,
) -> (Vec<f64>, Vec<f64>) {
    let (imax, jmax) = (layout.i_max, layout.j_max);
    let (ia, ib, ja, jb) = (layout.i_a, layout.i_b, layout.j_a, layout.j_b);
    let (n_s, n_e) = (layout.n_s, layout.n_e);
    let nw = outer.len();
    let idx = |i: usize, j: usize| i * jmax + j;
    let mut phi = vec![0.0; (imax + 1) * jmax];
    let mut psi = vec![0.0; (imax + 1) * jmax];
    let mut phi0 = vec![0.0; imax + 1];
    phi0[1..imax].copy_from_slice(&curvature(&arclength(&prescribed.row0)));
    for i in 0..=imax {
        for j in 0..jmax {
            phi[idx(i, j)] = phi0[i];
        }
    }
    let lower = (0..=n_s).map(|m| outer[m]).collect::<Vec<_>>();
    let upper = (0..=n_s)
        .map(|m| outer[(2 * n_s + n_e + nw - m) % nw])
        .collect::<Vec<_>>();
    let mut phi_b = vec![0.0; n_s + 1];
    let mut phi_t = vec![0.0; n_s + 1];
    phi_b[1..n_s].copy_from_slice(&curvature(&arclength(&lower)));
    phi_t[1..n_s].copy_from_slice(&curvature(&arclength(&upper)));
    for m in 1..n_s {
        let i = ia + m;
        for j in 0..=ja {
            let w = j as f64 / ja as f64;
            phi[idx(i, j)] = (1.0 - w) * phi0[i] + w * phi_b[m];
        }
        for j in jb..jmax {
            let w = (j - jb) as f64 / (jmax - jb) as f64;
            phi[idx(i, j)] = (1.0 - w) * phi_t[m] + w * phi0[i];
        }
    }
    for m in 0..=n_s {
        let t_lo = &prescribed.col_lo[m];
        let t_up = &prescribed.col_up[m];
        let mut column = vec![0.0; jmax];
        column[1..ja].copy_from_slice(&curvature(t_lo));
        let below = t_up[t_up.len() - 1] - t_up[t_up.len() - 2];
        let above = t_lo[1] - t_lo[0];
        column[0] = -(above - below) / (0.5 * (above + below));
        column[jb + 1..jmax].copy_from_slice(&curvature(t_up));
        for j in 0..jmax {
            psi[idx(ia + m, j)] = column[j];
        }
    }
    let composite = |hole: &[Point], t_lo: &[f64], t_up: &[f64]| -> Vec<f64> {
        let arc = arclength(hole);
        let base = t_lo[t_lo.len() - 1];
        let mut t = t_lo.to_vec();
        t.extend(arc[1..].iter().map(|a| base + a));
        let top = base + arc[arc.len() - 1];
        t.extend(t_up[1..].iter().map(|v| top + v));
        let total = t[t.len() - 1];
        periodic_curvature(&t, total)
    };
    let hole_left = (0..=n_e).map(|m| outer[(nw - m) % nw]).collect::<Vec<_>>();
    let hole_right = (0..=n_e).map(|m| outer[n_s + m]).collect::<Vec<_>>();
    let psi_a = composite(&hole_left, &prescribed.col_lo[0], &prescribed.col_up[0]);
    let psi_b = composite(
        &hole_right,
        &prescribed.col_lo[n_s],
        &prescribed.col_up[n_s],
    );
    let psi_in = periodic_curvature(&prescribed.eta_in, pitch);
    let psi_out = periodic_curvature(&prescribed.eta_out, pitch);
    for i in 0..=ia {
        let w = i as f64 / ia as f64;
        for j in 0..jmax {
            psi[idx(i, j)] = (1.0 - w) * psi_in[j] + w * psi_a[j];
        }
    }
    for i in ib..=imax {
        let w = (i - ib) as f64 / (imax - ib) as f64;
        for j in 0..jmax {
            psi[idx(i, j)] = (1.0 - w) * psi_b[j] + w * psi_out[j];
        }
    }
    for value in phi.iter_mut().chain(psi.iter_mut()) {
        *value = value.clamp(-CLAMP, CLAMP);
    }
    (phi, psi)
}

/// C2: additive hole-edge controls driven toward the prescribed first spacing; corner nodes are
/// excluded.
///
/// With a corner hand-off the corner columns join the lower and upper edges' feedback with the
/// hand-off column spacings as targets, and the LE and TE edges' feedback continues past each
/// corner along the corner column (from the corner row, `HANDOFF_NODES` nodes, the gain tapering
/// to zero) toward the hand-off edge spacing, relaxed to the first spacing along the column.
pub struct C2Feedback {
    layout: PassageLayout,
    phi1: Vec<f64>,
    psi1: Vec<f64>,
    target: f64,
    q_bottom: Vec<f64>,
    q_top: Vec<f64>,
    q_left: Vec<f64>,
    q_right: Vec<f64>,
    handoff: Option<CornerHandoff>,
    /// Nodes past each corner along the corner columns.
    reach: usize,
    /// Hand-off terms along the corner columns, `[P1, P2, P3, P4][e]`.
    q_corner: [Vec<f64>; 4],
}

/// The C2 hole-edge terms of a feedback: what a span-consistent stack solves at its probe spans,
/// interpolates in span and imposes, frozen, at every span (`algorithm-3d.md` §5).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct C2State {
    pub q_bottom: Vec<f64>,
    pub q_top: Vec<f64>,
    pub q_left: Vec<f64>,
    pub q_right: Vec<f64>,
    /// Hand-off terms along the corner columns, `[P1, P2, P3, P4][e]`.
    pub q_corner: [Vec<f64>; 4],
}

impl C2State {
    /// `self + w (other - self)`, term by term.
    pub fn lerp(&self, other: &Self, w: f64) -> Self {
        let mix = |x: &[f64], y: &[f64]| {
            x.iter()
                .zip(y)
                .map(|(u, v)| u + w * (v - u))
                .collect::<Vec<_>>()
        };
        Self {
            q_bottom: mix(&self.q_bottom, &other.q_bottom),
            q_top: mix(&self.q_top, &other.q_top),
            q_left: mix(&self.q_left, &other.q_left),
            q_right: mix(&self.q_right, &other.q_right),
            q_corner: std::array::from_fn(|c| mix(&self.q_corner[c], &other.q_corner[c])),
        }
    }
}

impl C2Feedback {
    /// The current edge terms.
    pub fn state(&self) -> C2State {
        C2State {
            q_bottom: self.q_bottom.clone(),
            q_top: self.q_top.clone(),
            q_left: self.q_left.clone(),
            q_right: self.q_right.clone(),
            q_corner: self.q_corner.clone(),
        }
    }

    /// Replace the edge terms by `state` when it has this layout's sizes; returns whether it did.
    pub fn set_state(&mut self, state: &C2State) -> bool {
        let fits = state.q_bottom.len() == self.q_bottom.len()
            && state.q_top.len() == self.q_top.len()
            && state.q_left.len() == self.q_left.len()
            && state.q_right.len() == self.q_right.len()
            && state
                .q_corner
                .iter()
                .zip(&self.q_corner)
                .all(|(a, b)| a.len() == b.len());
        if fits {
            self.q_bottom.clone_from(&state.q_bottom);
            self.q_top.clone_from(&state.q_top);
            self.q_left.clone_from(&state.q_left);
            self.q_right.clone_from(&state.q_right);
            self.q_corner.clone_from(&state.q_corner);
        }
        fits
    }

    pub fn new(layout: PassageLayout, phi1: Vec<f64>, psi1: Vec<f64>, target: f64) -> Self {
        Self::with_handoff(layout, phi1, psi1, target, None)
    }

    pub fn with_handoff(
        layout: PassageLayout,
        phi1: Vec<f64>,
        psi1: Vec<f64>,
        target: f64,
        handoff: Option<CornerHandoff>,
    ) -> Self {
        let reach = handoff.map_or(0, |_| HANDOFF_NODES.min(layout.n_lo.saturating_sub(1)));
        Self {
            layout,
            phi1,
            psi1,
            target,
            q_bottom: vec![0.0; layout.n_s + 1],
            q_top: vec![0.0; layout.n_s + 1],
            q_left: vec![0.0; layout.n_e + 1],
            q_right: vec![0.0; layout.n_e + 1],
            handoff,
            reach,
            q_corner: std::array::from_fn(|_| vec![0.0; reach + 1]),
        }
    }

    /// Feedback terms continued along the corner columns: rows `ja - e` (P1, P2) and `jb + e`
    /// (P4, P3) for `e = 0..=reach`.
    fn update_corners(&mut self, handoff: &CornerHandoff, at: impl Fn(usize, usize) -> Point) {
        let lay = self.layout;
        let (ia, ib, ja, jb) = (lay.i_a, lay.i_b, lay.j_a, lay.j_b);
        let t = self.target;
        let span = (self.reach + 1) as f64;
        for e in 0..=self.reach {
            let gain = C2_GAIN * (span - e as f64) / span;
            let along = |corner: f64| t * (corner / t).powf(1.0 - e as f64 / span);
            for (c, i, j, side) in [
                (0, ia, ja - e, -1.0),
                (1, ib, ja - e, 1.0),
                (2, ib, jb + e, 1.0),
                (3, ia, jb + e, -1.0),
            ] {
                let outside = if side < 0.0 { i - 1 } else { i + 1 };
                let d = norm(sub(at(outside, j), at(i, j)));
                let q = self.q_corner[c][e] - side * gain * (d / along(handoff.edge_m[c])).ln();
                self.q_corner[c][e] = q.clamp(-CLAMP, CLAMP);
            }
        }
    }

    /// Measure the first spacing off each hole edge in `x` (solver layout), update the edge
    /// controls and write C1 plus the decaying edge terms into `phi`, `psi`.
    pub fn update(&mut self, grid: &StructuredGrid, x: &[Point], phi: &mut [f64], psi: &mut [f64]) {
        let lay = self.layout;
        let (ia, ib, ja, jb) = (lay.i_a, lay.i_b, lay.j_a, lay.j_b);
        let at = |i: usize, j: usize| grid.point(x, i, j as isize);
        let t = self.target;
        let clamp = |v: f64| v.clamp(-CLAMP, CLAMP);
        // With a hand-off the corner columns take part, toward their hand-off spacings.
        let columns = match self.handoff {
            Some(_) => 0..lay.n_s + 1,
            None => 1..lay.n_s,
        };
        let targets = |m: usize| match self.handoff {
            Some(handoff) if m == 0 => (handoff.column_m[0], handoff.column_m[3]),
            Some(handoff) if m == lay.n_s => (handoff.column_m[1], handoff.column_m[2]),
            _ => (t, t),
        };
        for m in columns.clone() {
            let (tb, tt) = targets(m);
            let db = norm(sub(at(ia + m, ja - 1), at(ia + m, ja)));
            let dt = norm(sub(at(ia + m, jb + 1), at(ia + m, jb)));
            self.q_bottom[m] = clamp(self.q_bottom[m] + C2_GAIN * (db / tb).ln());
            self.q_top[m] = clamp(self.q_top[m] - C2_GAIN * (dt / tt).ln());
        }
        for n in 1..lay.n_e {
            let dl = norm(sub(at(ia - 1, ja + n), at(ia, ja + n)));
            let dr = norm(sub(at(ib + 1, ja + n), at(ib, ja + n)));
            self.q_left[n] = clamp(self.q_left[n] + C2_GAIN * (dl / t).ln());
            self.q_right[n] = clamp(self.q_right[n] - C2_GAIN * (dr / t).ln());
        }
        if let Some(handoff) = self.handoff {
            self.update_corners(&handoff, at);
        }
        self.apply(phi, psi);
    }

    /// Write C1 plus the decaying edge terms into `phi`, `psi` without measuring a grid.
    pub fn apply(&self, phi: &mut [f64], psi: &mut [f64]) {
        let lay = self.layout;
        let (ia, ib, ja, jb) = (lay.i_a, lay.i_b, lay.j_a, lay.j_b);
        let (imax, jmax) = (lay.i_max, lay.j_max);
        let columns = match self.handoff {
            Some(_) => 0..lay.n_s + 1,
            None => 1..lay.n_s,
        };
        phi.copy_from_slice(&self.phi1);
        psi.copy_from_slice(&self.psi1);
        let idx = |i: usize, j: usize| i * jmax + j;
        let k = C2_DECAY;
        for jj in 0..ja {
            let decay = (-k * (ja - jj) as f64).exp();
            for m in columns.clone() {
                psi[idx(ia + m, jj)] += self.q_bottom[m] * decay;
            }
        }
        for jj in jb + 1..jmax {
            let decay = (-k * (jj - jb) as f64).exp();
            for m in columns.clone() {
                psi[idx(ia + m, jj)] += self.q_top[m] * decay;
            }
        }
        if self.handoff.is_some() {
            for e in 0..=self.reach {
                for (c, j) in [(0, ja - e), (3, jb + e)] {
                    for ii in 0..ia {
                        let decay = (-HANDOFF_DECAY * (ia - ii) as f64).exp();
                        phi[idx(ii, j)] += self.q_corner[c][e] * decay;
                    }
                }
                for (c, j) in [(1, ja - e), (2, jb + e)] {
                    for ii in ib + 1..=imax {
                        let decay = (-HANDOFF_DECAY * (ii - ib) as f64).exp();
                        phi[idx(ii, j)] += self.q_corner[c][e] * decay;
                    }
                }
            }
        }
        for ii in 0..ia {
            let decay = (-k * (ia - ii) as f64).exp();
            for n in 1..lay.n_e {
                phi[idx(ii, ja + n)] += self.q_left[n] * decay;
            }
        }
        for ii in ib + 1..=imax {
            let decay = (-k * (ii - ib) as f64).exp();
            for n in 1..lay.n_e {
                phi[idx(ii, ja + n)] += self.q_right[n] * decay;
            }
        }
        for value in phi.iter_mut().chain(psi.iter_mut()) {
            *value = value.clamp(-CLAMP, CLAMP);
        }
    }
}
