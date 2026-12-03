//! Piecewise-linear spacing law with exact integration and inversion.
//!
//! A target spacing `h(s) = min(cap, min_L(h_L + (g - 1)|s - s_L|))` over marks `(s_L, h_L)` is
//! linear between breakpoints, so the interval count `F = ∫ ds / h` of each piece is closed form
//! and node placement at equal increments of `F` inverts it exactly (ARCHITECTURE.md §7.2).

use crate::planar::{cumsum, pairwise_sum};

/// A spacing mark: position `s` and spacing `h` at that position.
pub type Mark = (f64, f64);

/// `max(1, ceil(x - 1e-9))`, the interval count that realises a continuous count `x`.
pub fn icount(x: f64) -> usize {
    ((x - 1e-9).ceil() as i64).max(1) as usize
}

/// `h(s)` on `[s[0], s[last]]`, linear between breakpoints.
#[derive(Debug, Clone, PartialEq)]
pub struct Spacing1D {
    pub s: Vec<f64>,
    pub h: Vec<f64>,
}

#[inline]
fn is_flat(ha: f64, hb: f64) -> bool {
    (hb - ha).abs() <= 1e-13 * ha.max(hb)
}

impl Spacing1D {
    /// Constant spacing on `[a, b]` (equal increments of arclength).
    pub fn uniform(a: f64, b: f64) -> Self {
        Self {
            s: vec![a, b],
            h: vec![1.0, 1.0],
        }
    }

    /// Continuous interval count of each linear piece.
    pub fn piece_counts(&self) -> Vec<f64> {
        (0..self.s.len() - 1)
            .map(|p| {
                let ds = self.s[p + 1] - self.s[p];
                let (ha, hb) = (self.h[p], self.h[p + 1]);
                if is_flat(ha, hb) {
                    ds / (0.5 * (ha + hb))
                } else {
                    ds * (hb / ha).ln() / (hb - ha)
                }
            })
            .collect()
    }

    /// Continuous interval count `∫ ds / h` over the whole range.
    pub fn count(&self) -> f64 {
        pairwise_sum(&self.piece_counts())
    }

    /// `n + 1` node positions at equal increments of the integrated count; the end nodes are the
    /// range ends exactly.
    pub fn nodes(&self, n: usize) -> Vec<f64> {
        let pieces = self.piece_counts();
        let mut cumulative = Vec::with_capacity(pieces.len() + 1);
        cumulative.push(0.0);
        cumulative.extend(cumsum(&pieces));
        let total = cumulative[pieces.len()];
        let mut out = vec![0.0; n + 1];
        out[0] = self.s[0];
        out[n] = self.s[self.s.len() - 1];
        for (k, value) in out.iter_mut().enumerate().take(n).skip(1) {
            let target = total * k as f64 / n as f64;
            let p = cumulative
                .partition_point(|c| *c <= target)
                .saturating_sub(1)
                .min(pieces.len() - 1);
            let local = target - cumulative[p];
            let (sa, sb, ha, hb) = (self.s[p], self.s[p + 1], self.h[p], self.h[p + 1]);
            let slope = (hb - ha) / (sb - sa);
            *value = if is_flat(ha, hb) {
                sa + local * 0.5 * (ha + hb)
            } else {
                sa + ha * (slope * local).exp_m1() / slope
            };
        }
        out
    }
}

fn mark_order(a: &Mark, b: &Mark) -> std::cmp::Ordering {
    a.0.partial_cmp(&b.0)
        .expect("finite mark position")
        .then(a.1.partial_cmp(&b.1).expect("finite mark spacing"))
}

/// The marks whose cone `h_L + k|s - s_L|` touches the lower envelope, sorted by position.
pub fn visible_marks(marks: &[Mark], k: f64) -> Vec<Mark> {
    let mut sorted = marks.to_vec();
    sorted.sort_by(mark_order);
    let n = sorted.len();
    if n <= 1 {
        return sorted;
    }
    let mut forward = vec![f64::INFINITY; n];
    let mut run = f64::INFINITY;
    for i in 0..n {
        if i > 0 {
            run += k * (sorted[i].0 - sorted[i - 1].0);
        }
        forward[i] = run;
        run = run.min(sorted[i].1);
    }
    let mut backward = vec![f64::INFINITY; n];
    run = f64::INFINITY;
    for i in (0..n).rev() {
        if i < n - 1 {
            run += k * (sorted[i + 1].0 - sorted[i].0);
        }
        backward[i] = run;
        run = run.min(sorted[i].1);
    }
    sorted
        .into_iter()
        .enumerate()
        .filter(|(i, mark)| mark.1 < forward[*i].min(backward[*i]) * (1.0 + 1e-12))
        .map(|(_, mark)| mark)
        .collect()
}

/// The law on `[a, b]` with growth `g` and plateau `cap`; `filtered` marks are already the sorted
/// visible set.
pub fn law_pieces(a: f64, b: f64, marks: &[Mark], g: f64, cap: f64, filtered: bool) -> Spacing1D {
    let k = g - 1.0;
    let owned;
    let ms: &[Mark] = if filtered {
        marks
    } else {
        owned = visible_marks(marks, k);
        &owned
    };
    if ms.is_empty() {
        return Spacing1D {
            s: vec![a, b],
            h: vec![cap, cap],
        };
    }
    // Only marks within a reach `2 cap / k` of `[a, b]` (and the first one outside on each side,
    // for the crossing of consecutive cones) place a breakpoint inside it or decide its envelope.
    let reach = 2.0 * (cap / k);
    let lo_m = ms.partition_point(|m| m.0 < a - reach);
    let hi_m = ms.partition_point(|m| m.0 <= b + reach);
    let ms = &ms[lo_m.saturating_sub(1)..(hi_m + 1).min(ms.len())];
    let mut candidates = Vec::with_capacity(4 * ms.len() + 2);
    candidates.push(a);
    candidates.push(b);
    candidates.extend(ms.iter().map(|m| m.0));
    candidates.extend(ms.iter().map(|m| m.0 - (cap - m.1) / k));
    candidates.extend(ms.iter().map(|m| m.0 + (cap - m.1) / k));
    candidates.extend(
        ms.windows(2)
            .map(|w| 0.5 * (w[0].0 + w[1].0) + (w[1].1 - w[0].1) / (2.0 * k)),
    );
    candidates.retain(|value| *value >= a && *value <= b);
    candidates.sort_by(|x, y| x.partial_cmp(y).expect("finite breakpoint"));
    candidates.dedup();
    let s = candidates;
    // The lower envelope of the cones `h_m + k|x - x_m|` by two sweeps: the best mark at or left
    // of each breakpoint (smallest `h_m - k x_m`) and at or right of it (smallest `h_m + k x_m`),
    // each evaluated at the breakpoint.
    let cone = |mark: Mark, x: f64| mark.1 + k * (x - mark.0).abs();
    let mut h = vec![cap; s.len()];
    let mut best = usize::MAX;
    let mut m = 0;
    for (value, &x) in h.iter_mut().zip(&s) {
        while m < ms.len() && ms[m].0 <= x {
            if best == usize::MAX || ms[m].1 - k * ms[m].0 < ms[best].1 - k * ms[best].0 {
                best = m;
            }
            m += 1;
        }
        if best != usize::MAX {
            *value = value.min(cone(ms[best], x));
        }
    }
    let mut best = usize::MAX;
    let mut m = ms.len();
    for (value, &x) in h.iter_mut().zip(&s).rev() {
        while m > 0 && ms[m - 1].0 >= x {
            m -= 1;
            if best == usize::MAX || ms[m].1 + k * ms[m].0 < ms[best].1 + k * ms[best].0 {
                best = m;
            }
        }
        if best != usize::MAX {
            *value = value.min(cone(ms[best], x));
        }
    }
    Spacing1D { s, h }
}

fn segment_marks(length: f64, start: Option<f64>, end: Option<f64>, cap: f64) -> Vec<Mark> {
    let mut marks = Vec::with_capacity(2);
    if let Some(value) = start {
        marks.push((0.0, value.min(cap)));
    }
    if let Some(value) = end {
        marks.push((length, value.min(cap)));
    }
    marks
}

/// The law of a segment of length `length` with spacing `start` at 0 and `end` at `length`
/// (`None`: free end), the interior `marks`, growth `g` and plateau `cap`.
pub fn seg_law(
    length: f64,
    start: Option<f64>,
    end: Option<f64>,
    marks: &[Mark],
    g: f64,
    cap: f64,
) -> Spacing1D {
    let mut all = segment_marks(length, start, end, cap);
    all.extend_from_slice(marks);
    law_pieces(0.0, length, &all, g, cap, false)
}

/// Continuous interval count of a segment of length `length` with spacing `start` at 0 and `end`
/// at `length` (`None`: free end), growth `g` and plateau `cap`.
pub fn seg_count(length: f64, start: Option<f64>, end: Option<f64>, g: f64, cap: f64) -> f64 {
    law_pieces(
        0.0,
        length,
        &segment_marks(length, start, end, cap),
        g,
        cap,
        false,
    )
    .count()
}

/// Node fractions in `[0, 1]` of an `n`-interval segment placed by the law.
pub fn seg_nodes(
    length: f64,
    n: usize,
    start: Option<f64>,
    end: Option<f64>,
    g: f64,
    cap: f64,
) -> Vec<f64> {
    law_pieces(
        0.0,
        length,
        &segment_marks(length, start, end, cap),
        g,
        cap,
        false,
    )
    .nodes(n)
    .into_iter()
    .map(|s| s / length)
    .collect()
}

/// Like [`seg_nodes`] with exactly `n` intervals; when the law needs fewer, the plateau is lowered
/// (bisection on the cap) so the end spacings are kept, and only when even a plateau at the end
/// spacing is too coarse are the nodes the law's.
pub fn seg_nodes_fit(
    length: f64,
    n: usize,
    start: Option<f64>,
    end: Option<f64>,
    g: f64,
    cap: f64,
) -> Vec<f64> {
    let target = n as f64;
    if seg_count(length, start, end, g, cap) >= target - 1e-12 {
        return seg_nodes(length, n, start, end, g, cap);
    }
    let mut lo = match (start, end) {
        (None, None) => length / target,
        (Some(a), None) => a,
        (None, Some(b)) => b,
        (Some(a), Some(b)) => a.max(b),
    };
    if seg_count(length, start, end, g, lo) < target {
        return seg_nodes(length, n, start, end, g, cap);
    }
    let mut hi = cap;
    for _ in 0..200 {
        let mid = 0.5 * (lo + hi);
        if seg_count(length, start, end, g, mid) >= target {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    seg_nodes(length, n, start, end, g, lo)
}

/// Node fractions in `[0, 1]` of an `n`-interval segment that starts with spacing `start` and has
/// more intervals than the law needs: the spacing falls from `start` with the law's growth to a
/// plateau solved so the count is `n`, instead of the whole law being scaled down.
/// `None` when even uniform spacing `start` holds `n` intervals or a fall over the whole length
/// cannot.
pub fn seg_nodes_ramp(length: f64, n: usize, start: f64, g: f64) -> Option<Vec<f64>> {
    let k = g - 1.0;
    let target = n as f64;
    if length / start >= target {
        return None;
    }
    // With x = ln(start / p) for plateau p, the count of a fall over `reach` and the plateau,
    // x / k + (length - reach) / p, rises with x up to the fall spanning the whole length; Newton
    // inside the bracket [lo, hi] (count(lo) < target ≤ count(hi)), bisecting when a step leaves
    // it.
    let floor = (start - k * length).max(1e-6 * start);
    let state = |x: f64| {
        let p = start * (-x).exp();
        let reach = (start - p) / k;
        (p, reach, x / k + (length - reach) / p)
    };
    let (mut lo, mut hi) = (0.0, (start / floor).ln());
    if state(hi).2 < target {
        return None;
    }
    let mut x = 0.0;
    for _ in 0..200 {
        let (p, reach, count) = state(x);
        let residual = count - target;
        if residual.abs() <= 1e-13 * target {
            break;
        }
        if residual < 0.0 {
            lo = x;
        } else {
            hi = x;
        }
        if hi - lo <= 4.0 * f64::EPSILON * hi {
            break;
        }
        let newton = x - residual * p / (length - reach);
        x = if newton > lo && newton < hi {
            newton
        } else {
            0.5 * (lo + hi)
        };
    }
    let (plateau, reach, _) = state(x);
    let law = if reach < length {
        Spacing1D {
            s: vec![0.0, reach, length],
            h: vec![start, plateau, plateau],
        }
    } else {
        Spacing1D {
            s: vec![0.0, length],
            h: vec![start, start - k * length],
        }
    };
    Some(law.nodes(n).into_iter().map(|s| s / length).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn uniform_law_places_equal_intervals() {
        let law = law_pieces(0.0, 1.0, &[], 1.2, 0.1, false);
        assert!((law.count() - 10.0).abs() < 1e-12);
        let nodes = law.nodes(10);
        for (k, s) in nodes.iter().enumerate() {
            assert!((s - 0.1 * k as f64).abs() < 1e-14);
        }
    }

    #[test]
    fn geometric_law_is_inverted_exactly() {
        let g = 1.2;
        let fractions = seg_nodes(1.0, 8, Some(0.01), None, g, 1.0);
        assert_eq!(fractions[0], 0.0);
        assert_eq!(fractions[8], 1.0);
        let first = fractions[1] - fractions[0];
        let second = fractions[2] - fractions[1];
        assert!(second > first);
        let law = law_pieces(0.0, 1.0, &[(0.0, 0.01)], g, 1.0, false);
        let total = law.count();
        let pieces = law.piece_counts();
        assert!((pieces.iter().sum::<f64>() - total).abs() < 1e-12);
    }

    #[test]
    fn hidden_marks_are_removed() {
        let marks = [(0.0, 0.01), (0.01, 0.5), (1.0, 0.02)];
        let visible = visible_marks(&marks, 0.18);
        assert_eq!(visible, vec![(0.0, 0.01), (1.0, 0.02)]);
    }

    #[test]
    fn fit_keeps_the_end_spacing() {
        let fractions = seg_nodes_fit(1.0, 40, None, Some(0.01), 1.18, 0.2);
        let last = fractions[40] - fractions[39];
        let exact = 0.01 * (0.18_f64.exp() - 1.0) / 0.18;
        assert!((last - exact).abs() < 1e-12, "{last} vs {exact}");
        assert_eq!(icount(3.0000000001), 3);
        assert_eq!(icount(3.01), 4);
        assert_eq!(icount(0.2), 1);
    }

    #[test]
    fn ramp_keeps_the_start_spacing_of_an_over_counted_segment() {
        let (length, n, start, g) = (3.77e-3, 21, 6.17e-4, 1.18);
        assert!(seg_count(length, Some(start), None, g, 1e-3) < n as f64);
        let fractions = seg_nodes_ramp(length, n, start, g).unwrap();
        assert_eq!((fractions[0], fractions[n]), (0.0, 1.0));
        let spacing = fractions
            .windows(2)
            .map(|w| (w[1] - w[0]) * length)
            .collect::<Vec<_>>();
        assert!(
            spacing[0] <= start && spacing[0] >= start / g,
            "{spacing:?}"
        );
        // A spacing falling linearly, sampled at unit count increments, steps by e^(g - 1).
        for w in spacing.windows(2) {
            assert!(w[1] <= w[0] * (1.0 + 1e-12), "{w:?}");
            assert!(w[0] / w[1] <= (g - 1.0).exp() * (1.0 + 1e-9), "{w:?}");
        }
        assert!(seg_nodes_ramp(length, 4, start, g).is_none());
    }
}
