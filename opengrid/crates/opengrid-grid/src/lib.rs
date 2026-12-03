//! Deterministic grid kernels and the `OH` section template.

pub mod conventional;
pub mod elliptic;
pub mod machine;
pub mod mesh;
pub mod planar;
pub mod spacing_law;
pub mod stack;

use opengrid_geom::Point3;
use thiserror::Error;
use tracing::instrument;

pub use mesh::{SECTION_MESH_SCHEMA_VERSION, SectionMesh, SmoothingTelemetry, StructuredBlock2};

#[derive(Debug, Error, PartialEq)]
pub enum GridError {
    #[error("at least one interval is required")]
    NoIntervals,
    #[error("distribution parameters must be finite and positive")]
    InvalidDistribution,
    #[error("boundary {name} has {actual} points, expected {expected}")]
    BoundaryLength {
        name: &'static str,
        expected: usize,
        actual: usize,
    },
    #[error("grid dimensions must each contain at least two points")]
    InvalidDimensions,
}

/// One-sided geometric distribution normalized to `[0, 1]`.
#[instrument(level = "trace")]
pub fn geometric(n: usize, ratio: f64) -> Result<Vec<f64>, GridError> {
    if n == 0 {
        return Err(GridError::NoIntervals);
    }
    if !ratio.is_finite() || ratio <= 0.0 {
        return Err(GridError::InvalidDistribution);
    }
    if (ratio - 1.0).abs() < 1e-14 {
        return Ok((0..=n).map(|index| index as f64 / n as f64).collect());
    }
    let denominator = ratio.powi(n as i32) - 1.0;
    let mut result: Vec<f64> = (0..=n)
        .map(|index| (ratio.powi(index as i32) - 1.0) / denominator)
        .collect();
    result[0] = 0.0;
    result[n] = 1.0;
    Ok(result)
}

fn expect_len(name: &'static str, values: &[Point3], expected: usize) -> Result<(), GridError> {
    if values.len() == expected {
        Ok(())
    } else {
        Err(GridError::BoundaryLength {
            name,
            expected,
            actual: values.len(),
        })
    }
}

/// Two-dimensional Coons-patch TFI in `i`-major, then `j`, order.
#[instrument(level = "trace", skip_all, fields(ni, nj))]
pub fn tfi2(
    ni: usize,
    nj: usize,
    west: &[Point3],
    east: &[Point3],
    south: &[Point3],
    north: &[Point3],
) -> Result<Vec<Point3>, GridError> {
    if ni < 2 || nj < 2 {
        return Err(GridError::InvalidDimensions);
    }
    expect_len("west", west, nj)?;
    expect_len("east", east, nj)?;
    expect_len("south", south, ni)?;
    expect_len("north", north, ni)?;

    let corners = [west[0], east[0], west[nj - 1], east[nj - 1]];
    let mut points = Vec::with_capacity(ni * nj);
    for i in 0..ni {
        let u = i as f64 / (ni - 1) as f64;
        for j in 0..nj {
            let v = j as f64 / (nj - 1) as f64;
            let face_blend =
                west[j] * (1.0 - u) + east[j] * u + south[i] * (1.0 - v) + north[i] * v;
            let corner_blend = corners[0] * ((1.0 - u) * (1.0 - v))
                + corners[1] * (u * (1.0 - v))
                + corners[2] * ((1.0 - u) * v)
                + corners[3] * (u * v);
            points.push(face_blend - corner_blend);
        }
    }
    Ok(points)
}

#[derive(Debug, Clone, Copy)]
pub struct Tfi3Boundaries<'a> {
    /// `u = 0/1`, each indexed `(v, w)`.
    pub i0: &'a [Point3],
    pub i1: &'a [Point3],
    /// `v = 0/1`, each indexed `(u, w)`.
    pub j0: &'a [Point3],
    pub j1: &'a [Point3],
    /// `w = 0/1`, each indexed `(u, v)`.
    pub k0: &'a [Point3],
    pub k1: &'a [Point3],
}

fn blend2(c00: Point3, c10: Point3, c01: Point3, c11: Point3, a: f64, b: f64) -> Point3 {
    c00 * ((1.0 - a) * (1.0 - b)) + c10 * (a * (1.0 - b)) + c01 * ((1.0 - a) * b) + c11 * (a * b)
}

/// Three-dimensional Gordon-Hall TFI in `(i, j, k)` order.
#[instrument(level = "trace", skip_all, fields(ni, nj, nk))]
pub fn tfi3(
    ni: usize,
    nj: usize,
    nk: usize,
    boundary: Tfi3Boundaries<'_>,
) -> Result<Vec<Point3>, GridError> {
    if ni < 2 || nj < 2 || nk < 2 {
        return Err(GridError::InvalidDimensions);
    }
    expect_len("i0", boundary.i0, nj * nk)?;
    expect_len("i1", boundary.i1, nj * nk)?;
    expect_len("j0", boundary.j0, ni * nk)?;
    expect_len("j1", boundary.j1, ni * nk)?;
    expect_len("k0", boundary.k0, ni * nj)?;
    expect_len("k1", boundary.k1, ni * nj)?;

    let ivw = |values: &[Point3], j: usize, k: usize| values[j * nk + k];
    let juw = |values: &[Point3], i: usize, k: usize| values[i * nk + k];
    let kuv = |values: &[Point3], i: usize, j: usize| values[i * nj + j];

    let corners = [
        ivw(boundary.i0, 0, 0),
        ivw(boundary.i1, 0, 0),
        ivw(boundary.i0, nj - 1, 0),
        ivw(boundary.i1, nj - 1, 0),
        ivw(boundary.i0, 0, nk - 1),
        ivw(boundary.i1, 0, nk - 1),
        ivw(boundary.i0, nj - 1, nk - 1),
        ivw(boundary.i1, nj - 1, nk - 1),
    ];

    let mut points = Vec::with_capacity(ni * nj * nk);
    for i in 0..ni {
        let u = i as f64 / (ni - 1) as f64;
        for j in 0..nj {
            let v = j as f64 / (nj - 1) as f64;
            for k in 0..nk {
                let w = k as f64 / (nk - 1) as f64;
                let surfaces = ivw(boundary.i0, j, k) * (1.0 - u)
                    + ivw(boundary.i1, j, k) * u
                    + juw(boundary.j0, i, k) * (1.0 - v)
                    + juw(boundary.j1, i, k) * v
                    + kuv(boundary.k0, i, j) * (1.0 - w)
                    + kuv(boundary.k1, i, j) * w;

                let edges_w = blend2(
                    ivw(boundary.i0, 0, k),
                    ivw(boundary.i1, 0, k),
                    ivw(boundary.i0, nj - 1, k),
                    ivw(boundary.i1, nj - 1, k),
                    u,
                    v,
                );
                let edges_v = blend2(
                    ivw(boundary.i0, j, 0),
                    ivw(boundary.i1, j, 0),
                    ivw(boundary.i0, j, nk - 1),
                    ivw(boundary.i1, j, nk - 1),
                    u,
                    w,
                );
                let edges_u = blend2(
                    juw(boundary.j0, i, 0),
                    juw(boundary.j1, i, 0),
                    juw(boundary.j0, i, nk - 1),
                    juw(boundary.j1, i, nk - 1),
                    v,
                    w,
                );

                let lower = blend2(corners[0], corners[1], corners[2], corners[3], u, v);
                let upper = blend2(corners[4], corners[5], corners[6], corners[7], u, v);
                let corner_volume = lower * (1.0 - w) + upper * w;
                points.push(surfaces - edges_w - edges_v - edges_u + corner_volume);
            }
        }
    }
    Ok(points)
}

#[cfg(test)]
mod tests {
    use super::*;
    use approx::assert_relative_eq;

    #[test]
    fn geometric_uniform_limit() {
        assert_eq!(geometric(4, 1.0).unwrap(), vec![0.0, 0.25, 0.5, 0.75, 1.0]);
    }

    #[test]
    fn tfi2_reproduces_a_bilinear_map() {
        let point = |u: f64, v: f64| Point3::new(u, v, u * v);
        let west = (0..4)
            .map(|j| point(0.0, j as f64 / 3.0))
            .collect::<Vec<_>>();
        let east = (0..4)
            .map(|j| point(1.0, j as f64 / 3.0))
            .collect::<Vec<_>>();
        let south = (0..5)
            .map(|i| point(i as f64 / 4.0, 0.0))
            .collect::<Vec<_>>();
        let north = (0..5)
            .map(|i| point(i as f64 / 4.0, 1.0))
            .collect::<Vec<_>>();
        let mesh = tfi2(5, 4, &west, &east, &south, &north).unwrap();
        for i in 0..5 {
            for j in 0..4 {
                let expected = point(i as f64 / 4.0, j as f64 / 3.0);
                let actual = mesh[i * 4 + j];
                assert_relative_eq!(actual.x, expected.x, epsilon = 1e-14);
                assert_relative_eq!(actual.y, expected.y, epsilon = 1e-14);
                assert_relative_eq!(actual.z, expected.z, epsilon = 1e-14);
            }
        }
    }

    #[test]
    fn tfi3_reproduces_a_trilinear_map() {
        let (ni, nj, nk) = (4, 5, 3);
        let point =
            |u: f64, v: f64, w: f64| Point3::new(u + 0.2 * v * w, v + 0.1 * u * w, w + 0.3 * u * v);
        let i0 = (0..nj)
            .flat_map(|j| (0..nk).map(move |k| point(0.0, j as f64 / 4.0, k as f64 / 2.0)))
            .collect::<Vec<_>>();
        let i1 = (0..nj)
            .flat_map(|j| (0..nk).map(move |k| point(1.0, j as f64 / 4.0, k as f64 / 2.0)))
            .collect::<Vec<_>>();
        let j0 = (0..ni)
            .flat_map(|i| (0..nk).map(move |k| point(i as f64 / 3.0, 0.0, k as f64 / 2.0)))
            .collect::<Vec<_>>();
        let j1 = (0..ni)
            .flat_map(|i| (0..nk).map(move |k| point(i as f64 / 3.0, 1.0, k as f64 / 2.0)))
            .collect::<Vec<_>>();
        let k0 = (0..ni)
            .flat_map(|i| (0..nj).map(move |j| point(i as f64 / 3.0, j as f64 / 4.0, 0.0)))
            .collect::<Vec<_>>();
        let k1 = (0..ni)
            .flat_map(|i| (0..nj).map(move |j| point(i as f64 / 3.0, j as f64 / 4.0, 1.0)))
            .collect::<Vec<_>>();
        let mesh = tfi3(
            ni,
            nj,
            nk,
            Tfi3Boundaries {
                i0: &i0,
                i1: &i1,
                j0: &j0,
                j1: &j1,
                k0: &k0,
                k1: &k1,
            },
        )
        .unwrap();
        for i in 0..ni {
            for j in 0..nj {
                for k in 0..nk {
                    let expected = point(i as f64 / 3.0, j as f64 / 4.0, k as f64 / 2.0);
                    let actual = mesh[(i * nj + j) * nk + k];
                    assert_relative_eq!(actual.x, expected.x, epsilon = 1e-13);
                    assert_relative_eq!(actual.y, expected.y, epsilon = 1e-13);
                    assert_relative_eq!(actual.z, expected.z, epsilon = 1e-13);
                }
            }
        }
    }
}
