//! Planar primitives shared by the structured section kernels.
//!
//! The arithmetic is written operation by operation (no fused multiply-add, sequential cumulative
//! sums, pairwise array sums) so a kernel reproduces its reference implementation to roundoff.

pub type Point = [f64; 2];

#[inline]
pub fn add(a: Point, b: Point) -> Point {
    [a[0] + b[0], a[1] + b[1]]
}

#[inline]
pub fn sub(a: Point, b: Point) -> Point {
    [a[0] - b[0], a[1] - b[1]]
}

#[inline]
pub fn scale(a: Point, factor: f64) -> Point {
    [a[0] * factor, a[1] * factor]
}

#[inline]
pub fn dot(a: Point, b: Point) -> f64 {
    a[0] * b[0] + a[1] * b[1]
}

#[inline]
pub fn cross(a: Point, b: Point) -> f64 {
    a[0] * b[1] - a[1] * b[0]
}

#[inline]
pub fn norm(a: Point) -> f64 {
    (a[0] * a[0] + a[1] * a[1]).sqrt()
}

#[inline]
pub fn unit(a: Point) -> Point {
    let length = norm(a);
    [a[0] / length, a[1] / length]
}

/// Cumulative arclength of an open polyline, starting at 0.
pub fn arclength(points: &[Point]) -> Vec<f64> {
    let mut out = Vec::with_capacity(points.len());
    let mut total = 0.0;
    out.push(0.0);
    for pair in points.windows(2) {
        total += norm(sub(pair[1], pair[0]));
        out.push(total);
    }
    out
}

/// Sequential cumulative sum, `[v0, v0 + v1, ...]`.
pub fn cumsum(values: &[f64]) -> Vec<f64> {
    let mut total = 0.0;
    values
        .iter()
        .map(|value| {
            total += value;
            total
        })
        .collect()
}

/// Sum by pairwise (cascade) summation with eight-way unrolled leaves.
pub fn pairwise_sum(values: &[f64]) -> f64 {
    fn leaf(values: &[f64]) -> f64 {
        let n = values.len();
        if n < 8 {
            let mut total = 0.0;
            for value in values {
                total += value;
            }
            return total;
        }
        if n <= 128 {
            let mut partial = [0.0; 8];
            partial.copy_from_slice(&values[..8]);
            let full = n - n % 8;
            let mut index = 8;
            while index < full {
                for (lane, value) in partial.iter_mut().enumerate() {
                    *value += values[index + lane];
                }
                index += 8;
            }
            let mut total = ((partial[0] + partial[1]) + (partial[2] + partial[3]))
                + ((partial[4] + partial[5]) + (partial[6] + partial[7]));
            for value in &values[full..] {
                total += value;
            }
            return total;
        }
        let mut half = n / 2;
        half -= half % 8;
        leaf(&values[..half]) + leaf(&values[half..])
    }
    0.0 + leaf(values)
}

/// `count` evenly spaced values from `start` to `stop` inclusive (the last is `stop` exactly).
pub fn linspace(start: f64, stop: f64, count: usize) -> Vec<f64> {
    match count {
        0 => Vec::new(),
        1 => vec![start],
        _ => {
            let step = (stop - start) / (count - 1) as f64;
            let mut out = (0..count)
                .map(|index| index as f64 * step + start)
                .collect::<Vec<_>>();
            out[count - 1] = stop;
            out
        }
    }
}

/// Piecewise-linear interpolation of `(xp, fp)` at `x` (`xp` increasing), clamped to the end values.
/// `slope (x - x_j) + f_j` is one fused multiply-add, which is identical on every target.
pub fn interp(x: f64, xp: &[f64], fp: &[f64]) -> f64 {
    let n = xp.len();
    if x.is_nan() {
        return x;
    }
    if x < xp[0] {
        return fp[0];
    }
    if x > xp[n - 1] {
        return fp[n - 1];
    }
    let j = xp.partition_point(|value| *value <= x) - 1;
    if j == n - 1 || xp[j] == x {
        return fp[j];
    }
    let slope = (fp[j + 1] - fp[j]) / (xp[j + 1] - xp[j]);
    let value = slope.mul_add(x - xp[j], fp[j]);
    if value.is_nan() {
        let other = slope.mul_add(x - xp[j + 1], fp[j + 1]);
        if other.is_nan() && fp[j] == fp[j + 1] {
            return fp[j];
        }
        return other;
    }
    value
}

/// Median (mean of the two middle values for an even count).
pub fn median(values: &[f64]) -> f64 {
    let mut sorted = values.to_vec();
    sorted.sort_by(f64::total_cmp);
    let n = sorted.len();
    if n % 2 == 1 {
        sorted[n / 2]
    } else {
        (sorted[n / 2 - 1] + sorted[n / 2]) / 2.0
    }
}

fn nan_min(a: f64, b: f64) -> f64 {
    if a.is_nan() || b.is_nan() {
        f64::NAN
    } else {
        a.min(b)
    }
}

/// Scaled Jacobian (sine of the corner angle) at corner `p` with neighbours `next`, `previous`.
#[inline]
pub fn corner_jacobian(p: Point, next: Point, previous: Point) -> f64 {
    let e1 = sub(next, p);
    let e2 = sub(previous, p);
    cross(e1, e2) / (norm(e1) * norm(e2)).max(1e-300)
}

/// Minimum scaled corner Jacobian of the counterclockwise quad `a, b, c, d` (NaN propagates).
#[inline]
pub fn quad_min_scj(a: Point, b: Point, c: Point, d: Point) -> f64 {
    nan_min(
        nan_min(corner_jacobian(a, b, d), corner_jacobian(b, c, a)),
        nan_min(corner_jacobian(c, d, b), corner_jacobian(d, a, c)),
    )
}

/// True if a segment of closed polyline `a` properly crosses a segment of closed polyline `b`.
pub fn polylines_cross(a: &[Point], b: &[Point]) -> bool {
    let (na, nb) = (a.len(), b.len());
    for i in 0..na {
        let p = a[i];
        let q = a[(i + 1) % na];
        let pq = sub(q, p);
        for j in 0..nb {
            let b0 = b[j];
            let b1 = b[(j + 1) % nb];
            let d1 = cross(pq, sub(b0, p));
            let d2 = cross(pq, sub(b1, p));
            let edge = sub(b1, b0);
            let d3 = cross(edge, sub(p, b0));
            let d4 = cross(edge, sub(q, b0));
            if d1 * d2 < 0.0 && d3 * d4 < 0.0 {
                return true;
            }
        }
    }
    false
}

/// Distance of `q` to the segment `a`-`b`.
#[inline]
pub fn point_segment_distance(q: Point, a: Point, b: Point) -> f64 {
    let ab = sub(b, a);
    let t = (dot(sub(q, a), ab) / dot(ab, ab).max(1e-300)).clamp(0.0, 1.0);
    norm(sub(add(a, scale(ab, t)), q))
}

/// Gap between two closed polylines: 0 if they cross, else the smallest vertex-to-segment
/// distance both ways.
pub fn polyline_gap(a: &[Point], b: &[Point]) -> f64 {
    if polylines_cross(a, b) {
        return 0.0;
    }
    let one_way = |from: &[Point], to: &[Point]| {
        let n = to.len();
        let mut best = f64::INFINITY;
        for q in from {
            for j in 0..n {
                best = best.min(point_segment_distance(*q, to[j], to[(j + 1) % n]));
            }
        }
        best
    };
    one_way(a, b).min(one_way(b, a))
}

/// Where two closed polylines come closest: the first proper crossing, or the midpoint between
/// the nearest vertex and its foot on the other polyline.
pub fn closest_approach(a: &[Point], b: &[Point]) -> Point {
    let (na, nb) = (a.len(), b.len());
    for i in 0..na {
        let (p, q) = (a[i], a[(i + 1) % na]);
        let pq = sub(q, p);
        for j in 0..nb {
            let (b0, b1) = (b[j], b[(j + 1) % nb]);
            let (d1, d2) = (cross(pq, sub(b0, p)), cross(pq, sub(b1, p)));
            let edge = sub(b1, b0);
            if d1 * d2 < 0.0 && cross(edge, sub(p, b0)) * cross(edge, sub(q, b0)) < 0.0 {
                return add(b0, scale(edge, d1 / (d1 - d2)));
            }
        }
    }
    let mut best = (f64::INFINITY, [0.0; 2]);
    for (from, to) in [(a, b), (b, a)] {
        let n = to.len();
        for q in from {
            for j in 0..n {
                let (s, e) = (to[j], to[(j + 1) % n]);
                let se = sub(e, s);
                let t = (dot(sub(*q, s), se) / dot(se, se).max(1e-300)).clamp(0.0, 1.0);
                let foot = add(s, scale(se, t));
                let distance = norm(sub(foot, *q));
                if distance < best.0 {
                    best = (distance, scale(add(foot, *q), 0.5));
                }
            }
        }
    }
    best.1
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pairwise_sum_matches_cascade_structure() {
        let values = (0..1000)
            .map(|i| 1.0 / (1.0 + i as f64))
            .collect::<Vec<_>>();
        let reference = values.iter().sum::<f64>();
        assert!((pairwise_sum(&values) - reference).abs() < 1e-13);
        assert_eq!(pairwise_sum(&[1.0, 2.0, 3.0]), 6.0);
        assert_eq!(pairwise_sum(&[]), 0.0);
    }

    #[test]
    fn interp_and_linspace_endpoints_are_exact() {
        let x = linspace(0.0, 1.0, 11);
        assert_eq!(x[10], 1.0);
        assert_eq!(x[5], 5.0 * 0.1);
        let f = x.iter().map(|v| 2.0 * v).collect::<Vec<_>>();
        assert_eq!(interp(1.0, &x, &f), 2.0);
        assert_eq!(interp(-1.0, &x, &f), 0.0);
        assert!((interp(0.55, &x, &f) - 1.1).abs() < 1e-15);
    }

    #[test]
    fn square_scj_and_gap() {
        let scj = quad_min_scj([0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]);
        assert!((scj - 1.0).abs() < 1e-15);
        let square = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]];
        let moved = square.map(|p| [p[0], p[1] + 3.0]);
        assert!((polyline_gap(&square, &moved) - 2.0).abs() < 1e-15);
        let overlapping = square.map(|p| [p[0] + 0.5, p[1] + 0.5]);
        assert_eq!(polyline_gap(&square, &overlapping), 0.0);
    }
}
