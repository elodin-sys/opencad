//! OpenFOAM v2412 arithmetic in the evaluation order of the pinned checkMesh
//! (`opencfd/openfoam-default:2412`, `linuxARM64GccDPInt32Opt`, GCC 13.3 at
//! `-O3`). GCC keeps `-ffp-contract=fast` for C++, so the build fuses
//! multiply-adds that a literal reading of the source would round twice. Where
//! a face's triangle normals cancel, that rounding is the whole area vector,
//! so the solver's skewness, weight, non-orthogonality and flatness follow it.
//! Which product is fused differs between routines; every kernel follows the
//! routine's own machine code, and the tests compare the results with values
//! dumped from the pinned library.

use opengrid_geom::Point3;

pub(crate) const SMALL: f64 = 1e-15;
pub(crate) const ROOT_V_SMALL: f64 = 1e-150;
pub(crate) const V_SMALL: f64 = 1e-300;
pub(crate) const GREAT: f64 = 1e15;
pub(crate) const V_GREAT: f64 = 1e300;

/// `8.0/(9.0*sqrt(3.0))` in `tetrahedron::quality`.
const TET_QUALITY_SCALE: f64 = f64::from_bits(0x3fe0_6c22_e880_2d6f);
/// The denominator of `tetrahedron::quality` for a circumradius at or past
/// `GREAT`, which GCC folds into a constant.
const TET_QUALITY_GREAT_DENOMINATOR: f64 = f64::from_bits(0x4937_033f_f48d_8a65);

#[inline(always)]
pub(crate) fn fma(a: f64, b: f64, c: f64) -> f64 {
    a.mul_add(b, c)
}

/// `a & b` and `magSqr` as most routines compile them: the y product rounded,
/// then the x and z products fused.
#[inline(always)]
pub(crate) fn dot(a: Point3, b: Point3) -> f64 {
    fma(a.z, b.z, fma(a.x, b.x, a.y * b.y))
}

#[inline(always)]
pub(crate) fn mag(v: Point3) -> f64 {
    dot(v, v).sqrt()
}

/// `a ^ b`: in each component the first product fused, the second rounded.
#[inline(always)]
pub(crate) fn cross(a: Point3, b: Point3) -> Point3 {
    Point3::new(
        fma(a.y, b.z, -(a.z * b.y)),
        fma(a.z, b.x, -(a.x * b.z)),
        fma(a.x, b.y, -(a.y * b.x)),
    )
}

/// `add + scale * v`, each component fused.
#[inline(always)]
pub(crate) fn fma_vector(scale: f64, v: Point3, add: Point3) -> Point3 {
    Point3::new(
        fma(scale, v.x, add.x),
        fma(scale, v.y, add.y),
        fma(scale, v.z, add.z),
    )
}

/// `a & b` inside `circumRadius`: the x product rounded, then y and z fused.
#[inline(always)]
fn dot_x_first(a: Point3, b: Point3) -> f64 {
    fma(a.z, b.z, fma(a.y, b.y, a.x * b.x))
}

/// `tetrahedron::circumRadius` (out of line in the pinned build) of the tet
/// with edges `e = b - a`, `g = c - a`, `h = d - a`, given `ba = g ^ e` and
/// `mu = |g|² - e & g`.
#[inline(always)]
fn circum_radius(e: Point3, h: Point3, ba: Point3, mu: f64) -> f64 {
    let denominator = dot(h, ba);
    if denominator.abs() < ROOT_V_SMALL {
        return GREAT;
    }
    let lambda = dot_x_first(h, h) - dot_x_first(e, h);
    // `c ^ a` here fuses the second product of each component.
    let ca = Point3::new(
        fma(-h.z, e.y, h.y * e.z),
        fma(-h.x, e.z, h.z * e.x),
        fma(-h.y, e.x, h.x * e.y),
    );
    let numerator = Point3::new(
        fma(-mu, ca.x, lambda * ba.x),
        fma(-mu, ca.y, lambda * ba.y),
        fma(-mu, ca.z, lambda * ba.z),
    );
    mag(Point3::new(
        (e.x + numerator.x / denominator) * 0.5,
        (e.y + numerator.y / denominator) * 0.5,
        (e.z + numerator.z / denominator) * 0.5,
    ))
}

/// `8/(9√3) pow3(min(R, GREAT)) + ROOTVSMALL`, the fused form of the pinned build.
#[inline(always)]
pub(crate) fn quality_denominator(radius: f64) -> f64 {
    if radius < GREAT {
        fma(radius * radius * radius, TET_QUALITY_SCALE, ROOT_V_SMALL)
    } else {
        TET_QUALITY_GREAT_DENOMINATOR
    }
}

/// The terms of a tet `(a, b, c, d)` that depend on `a, b, c` only, shared by
/// tets on the same base triangle: `e = b - a`, `g = c - a`, the volume normal
/// `e ^ g`, and `circumRadius`'s `ba = g ^ e` and `mu` (with fused arithmetic
/// `ba` is not the negated volume normal).
#[derive(Clone, Copy)]
pub(crate) struct TetBase {
    a: Point3,
    e: Point3,
    normal: Point3,
    ba: Point3,
    mu: f64,
}

impl TetBase {
    #[inline(always)]
    pub(crate) fn new(a: Point3, b: Point3, c: Point3) -> Self {
        let (e, g) = (b - a, c - a);
        Self {
            a,
            e,
            normal: cross(e, g),
            ba: cross(g, e),
            mu: dot_x_first(g, g) - dot_x_first(e, g),
        }
    }

    /// `tetrahedron::quality` of `(a, b, c, d)`: the signed volume over that of
    /// the regular tet with the same circumradius.
    #[inline(always)]
    pub(crate) fn quality(&self, d: Point3) -> f64 {
        let h = d - self.a;
        let volume = dot(h, self.normal) * (1.0 / 6.0);
        volume / quality_denominator(circum_radius(self.e, h, self.ba, self.mu))
    }
}

/// Two `f64` lanes. Each lane goes through exactly the scalar operation
/// sequence (IEEE arithmetic is lane-wise), so a pair of tets evaluated
/// together equals the two evaluated apart bit for bit.
#[cfg(target_arch = "aarch64")]
mod lanes {
    use std::arch::aarch64::*;

    #[derive(Clone, Copy)]
    pub(crate) struct F64x2(float64x2_t);

    // SAFETY (every block below): NEON is part of the aarch64 baseline, and
    // the intrinsics only read and write their register operands.
    impl F64x2 {
        #[inline(always)]
        pub(crate) fn new(first: f64, second: f64) -> Self {
            Self(unsafe { vcombine_f64(vdup_n_f64(first), vdup_n_f64(second)) })
        }
        #[inline(always)]
        pub(crate) fn splat(value: f64) -> Self {
            Self(unsafe { vdupq_n_f64(value) })
        }
        #[inline(always)]
        pub(crate) fn lanes(self) -> [f64; 2] {
            unsafe { [vgetq_lane_f64(self.0, 0), vgetq_lane_f64(self.0, 1)] }
        }
        #[inline(always)]
        pub(crate) fn add(self, other: Self) -> Self {
            Self(unsafe { vaddq_f64(self.0, other.0) })
        }
        #[inline(always)]
        pub(crate) fn sub(self, other: Self) -> Self {
            Self(unsafe { vsubq_f64(self.0, other.0) })
        }
        #[inline(always)]
        pub(crate) fn mul(self, other: Self) -> Self {
            Self(unsafe { vmulq_f64(self.0, other.0) })
        }
        #[inline(always)]
        pub(crate) fn div(self, other: Self) -> Self {
            Self(unsafe { vdivq_f64(self.0, other.0) })
        }
        #[inline(always)]
        pub(crate) fn neg(self) -> Self {
            Self(unsafe { vnegq_f64(self.0) })
        }
        #[inline(always)]
        pub(crate) fn abs(self) -> Self {
            Self(unsafe { vabsq_f64(self.0) })
        }
        #[inline(always)]
        pub(crate) fn sqrt(self) -> Self {
            Self(unsafe { vsqrtq_f64(self.0) })
        }
        /// `self * b + c`, fused.
        #[inline(always)]
        pub(crate) fn mul_add(self, b: Self, c: Self) -> Self {
            Self(unsafe { vfmaq_f64(c.0, self.0, b.0) })
        }
        /// `f64::min` per lane (`fminnm`, as LLVM lowers it on aarch64).
        #[inline(always)]
        pub(crate) fn min(self, other: Self) -> Self {
            Self(unsafe { vminnmq_f64(self.0, other.0) })
        }
        /// Per lane `if self < bound { then } else { otherwise }`.
        #[inline(always)]
        pub(crate) fn select_lt(self, bound: Self, then: Self, otherwise: Self) -> Self {
            Self(unsafe { vbslq_f64(vcltq_f64(self.0, bound.0), then.0, otherwise.0) })
        }
    }
}

#[cfg(not(target_arch = "aarch64"))]
mod lanes {
    #[derive(Clone, Copy)]
    pub(crate) struct F64x2([f64; 2]);

    impl F64x2 {
        #[inline(always)]
        pub(crate) fn new(first: f64, second: f64) -> Self {
            Self([first, second])
        }
        #[inline(always)]
        pub(crate) fn splat(value: f64) -> Self {
            Self([value; 2])
        }
        #[inline(always)]
        pub(crate) fn lanes(self) -> [f64; 2] {
            self.0
        }
        #[inline(always)]
        fn map(self, other: Self, f: impl Fn(f64, f64) -> f64) -> Self {
            Self([f(self.0[0], other.0[0]), f(self.0[1], other.0[1])])
        }
        #[inline(always)]
        pub(crate) fn add(self, other: Self) -> Self {
            self.map(other, |a, b| a + b)
        }
        #[inline(always)]
        pub(crate) fn sub(self, other: Self) -> Self {
            self.map(other, |a, b| a - b)
        }
        #[inline(always)]
        pub(crate) fn mul(self, other: Self) -> Self {
            self.map(other, |a, b| a * b)
        }
        #[inline(always)]
        pub(crate) fn div(self, other: Self) -> Self {
            self.map(other, |a, b| a / b)
        }
        #[inline(always)]
        pub(crate) fn neg(self) -> Self {
            Self([-self.0[0], -self.0[1]])
        }
        #[inline(always)]
        pub(crate) fn abs(self) -> Self {
            Self([self.0[0].abs(), self.0[1].abs()])
        }
        #[inline(always)]
        pub(crate) fn sqrt(self) -> Self {
            Self([self.0[0].sqrt(), self.0[1].sqrt()])
        }
        #[inline(always)]
        pub(crate) fn mul_add(self, b: Self, c: Self) -> Self {
            Self([
                self.0[0].mul_add(b.0[0], c.0[0]),
                self.0[1].mul_add(b.0[1], c.0[1]),
            ])
        }
        #[inline(always)]
        pub(crate) fn min(self, other: Self) -> Self {
            self.map(other, f64::min)
        }
        #[inline(always)]
        pub(crate) fn select_lt(self, bound: Self, then: Self, otherwise: Self) -> Self {
            let pick = |lane: usize| {
                if self.0[lane] < bound.0[lane] {
                    then.0[lane]
                } else {
                    otherwise.0[lane]
                }
            };
            Self([pick(0), pick(1)])
        }
    }
}

pub(crate) use lanes::F64x2;

/// Two points, lane by lane.
#[derive(Clone, Copy)]
pub(crate) struct Point3x2 {
    pub(crate) x: F64x2,
    pub(crate) y: F64x2,
    pub(crate) z: F64x2,
}

impl Point3x2 {
    #[inline(always)]
    pub(crate) fn new(first: Point3, second: Point3) -> Self {
        Self {
            x: F64x2::new(first.x, second.x),
            y: F64x2::new(first.y, second.y),
            z: F64x2::new(first.z, second.z),
        }
    }
    #[inline(always)]
    pub(crate) fn splat(point: Point3) -> Self {
        Self {
            x: F64x2::splat(point.x),
            y: F64x2::splat(point.y),
            z: F64x2::splat(point.z),
        }
    }
    #[inline(always)]
    pub(crate) fn lanes(self) -> [Point3; 2] {
        let [x, y, z] = [self.x.lanes(), self.y.lanes(), self.z.lanes()];
        [Point3::new(x[0], y[0], z[0]), Point3::new(x[1], y[1], z[1])]
    }
    #[inline(always)]
    pub(crate) fn sub(self, other: Self) -> Self {
        Self {
            x: self.x.sub(other.x),
            y: self.y.sub(other.y),
            z: self.z.sub(other.z),
        }
    }
    #[inline(always)]
    pub(crate) fn add(self, other: Self) -> Self {
        Self {
            x: self.x.add(other.x),
            y: self.y.add(other.y),
            z: self.z.add(other.z),
        }
    }
    /// Each component divided by its lane's `divisor`.
    #[inline(always)]
    pub(crate) fn div(self, divisor: F64x2) -> Self {
        Self {
            x: self.x.div(divisor),
            y: self.y.div(divisor),
            z: self.z.div(divisor),
        }
    }
    /// `add + scale * self` per component, fused (`fma_vector`).
    #[inline(always)]
    pub(crate) fn mul_add(self, scale: F64x2, add: Self) -> Self {
        Self {
            x: scale.mul_add(self.x, add.x),
            y: scale.mul_add(self.y, add.y),
            z: scale.mul_add(self.z, add.z),
        }
    }
    /// Per lane `if value < bound { then } else { otherwise }`.
    #[inline(always)]
    pub(crate) fn select_lt(value: F64x2, bound: F64x2, then: Self, otherwise: Self) -> Self {
        Self {
            x: value.select_lt(bound, then.x, otherwise.x),
            y: value.select_lt(bound, then.y, otherwise.y),
            z: value.select_lt(bound, then.z, otherwise.z),
        }
    }
    #[inline(always)]
    pub(crate) fn scale(self, factor: f64) -> Self {
        let factor = F64x2::splat(factor);
        Self {
            x: self.x.mul(factor),
            y: self.y.mul(factor),
            z: self.z.mul(factor),
        }
    }
    /// `dot` lane by lane.
    #[inline(always)]
    pub(crate) fn dot(self, other: Self) -> F64x2 {
        self.z
            .mul_add(other.z, self.x.mul_add(other.x, self.y.mul(other.y)))
    }
    /// `mag` lane by lane.
    #[inline(always)]
    pub(crate) fn mag(self) -> F64x2 {
        self.dot(self).sqrt()
    }
    /// `dot_x_first` lane by lane.
    #[inline(always)]
    fn dot_x_first(self, other: Self) -> F64x2 {
        self.z
            .mul_add(other.z, self.y.mul_add(other.y, self.x.mul(other.x)))
    }
    /// `cross` lane by lane.
    #[inline(always)]
    pub(crate) fn cross(self, other: Self) -> Self {
        Self {
            x: self.y.mul_add(other.z, self.z.mul(other.y).neg()),
            y: self.z.mul_add(other.x, self.x.mul(other.z).neg()),
            z: self.x.mul_add(other.y, self.y.mul(other.x).neg()),
        }
    }
}

/// Two `TetBase`s, lane by lane.
#[derive(Clone, Copy)]
pub(crate) struct TetBases {
    a: Point3x2,
    e: Point3x2,
    normal: Point3x2,
    ba: Point3x2,
    mu: F64x2,
}

impl TetBases {
    /// `TetBase::new(a[k], b[k], c[k])` in lane `k`.
    #[inline(always)]
    pub(crate) fn new(a: Point3x2, b: Point3x2, c: Point3x2) -> Self {
        let (e, g) = (b.sub(a), c.sub(a));
        Self {
            a,
            e,
            normal: e.cross(g),
            ba: g.cross(e),
            mu: g.dot_x_first(g).sub(e.dot_x_first(g)),
        }
    }

    /// `TetBase::quality(d[k])` in lane `k`.
    #[inline(always)]
    pub(crate) fn quality(&self, d: Point3x2) -> [f64; 2] {
        let (e, ba) = (self.e, self.ba);
        let h = d.sub(self.a);
        let volume = h.dot(self.normal).mul(F64x2::splat(1.0 / 6.0));
        let denominator = h.dot(ba);
        let lambda = h.dot_x_first(h).sub(e.dot_x_first(h));
        let ca = Point3x2 {
            x: h.z.neg().mul_add(e.y, h.y.mul(e.z)),
            y: h.x.neg().mul_add(e.z, h.z.mul(e.x)),
            z: h.y.neg().mul_add(e.x, h.x.mul(e.y)),
        };
        let minus_mu = self.mu.neg();
        let half = F64x2::splat(0.5);
        let w = Point3x2 {
            x: e.x
                .add(minus_mu.mul_add(ca.x, lambda.mul(ba.x)).div(denominator))
                .mul(half),
            y: e.y
                .add(minus_mu.mul_add(ca.y, lambda.mul(ba.y)).div(denominator))
                .mul(half),
            z: e.z
                .add(minus_mu.mul_add(ca.z, lambda.mul(ba.z)).div(denominator))
                .mul(half),
        };
        let great = F64x2::splat(GREAT);
        let radius = denominator
            .abs()
            .select_lt(F64x2::splat(ROOT_V_SMALL), great, w.mag());
        let cube = radius.mul(radius).mul(radius);
        let scaled = cube.mul_add(F64x2::splat(TET_QUALITY_SCALE), F64x2::splat(ROOT_V_SMALL));
        volume
            .div(radius.select_lt(great, scaled, F64x2::splat(TET_QUALITY_GREAT_DENOMINATOR)))
            .lanes()
    }
}

/// `tetrahedron::quality` of `(a, b, c, d)`, each term evaluated afresh.
#[cfg(test)]
pub(crate) fn tet_quality(a: Point3, b: Point3, c: Point3, d: Point3) -> f64 {
    let (e, g, h) = (b - a, c - a, d - a);
    let volume = dot(h, cross(e, g)) * (1.0 / 6.0);
    let mu = dot_x_first(g, g) - dot_x_first(e, g);
    volume / quality_denominator(circum_radius(e, h, cross(g, e), mu))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn constants_are_the_pinned_builds() {
        assert_eq!(8.0 / (9.0 * 3.0_f64.sqrt()), TET_QUALITY_SCALE);
        assert_eq!(
            fma(GREAT * GREAT * GREAT, TET_QUALITY_SCALE, ROOT_V_SMALL),
            TET_QUALITY_GREAT_DENOMINATOR
        );
    }

    #[test]
    fn regular_tet_has_quality_one_and_a_flat_tet_zero() {
        let [a, b, c, d] = [
            Point3::new(1.0, 1.0, 1.0),
            Point3::new(1.0, -1.0, -1.0),
            Point3::new(-1.0, 1.0, -1.0),
            Point3::new(-1.0, -1.0, 1.0),
        ];
        let quality = tet_quality(a, b, c, d);
        assert!((quality.abs() - 1.0).abs() < 1e-14, "{quality}");
        assert!((tet_quality(a, c, b, d) + quality).abs() < 1e-14);
        let flat = tet_quality(
            Point3::ZERO,
            Point3::new(1.0, 0.0, 0.0),
            Point3::new(0.0, 1.0, 0.0),
            Point3::new(1.0, 1.0, 0.0),
        );
        assert_eq!(flat, 0.0);
    }

    #[test]
    fn shared_tet_terms_reproduce_the_tet_evaluated_afresh_bit_for_bit() {
        let mut state = 0x2545_f491_4f6c_dd1d_u64;
        let mut coordinate = || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            (state >> 11) as f64 / (1u64 << 53) as f64 - 0.5
        };
        for _ in 0..100_000 {
            let mut point = || Point3::new(coordinate(), coordinate(), coordinate());
            let [a, b, c, d] = [point(), point(), point(), point()];
            assert_eq!(
                TetBase::new(a, b, c).quality(d).to_bits(),
                tet_quality(a, b, c, d).to_bits()
            );
        }
    }

    #[test]
    fn tets_evaluated_in_lanes_equal_the_scalar_evaluation_bit_for_bit() {
        let mut state = 0x9e37_79b9_7f4a_7c15_u64;
        let mut coordinate = || {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            (state >> 11) as f64 / (1u64 << 53) as f64 - 0.5
        };
        let mut tets = Vec::new();
        for _ in 0..50_000 {
            let mut point = || Point3::new(coordinate(), coordinate(), coordinate());
            tets.push([point(), point(), point(), point()]);
        }
        // Flat (zero circumradius denominator), nearly flat (radius past
        // GREAT) and coincident tets.
        let flat = [
            Point3::ZERO,
            Point3::new(1.0, 0.0, 0.0),
            Point3::new(0.0, 1.0, 0.0),
            Point3::new(1.0, 1.0, 0.0),
        ];
        tets.push(flat);
        tets.push([flat[0], flat[1], flat[2], Point3::new(0.3, 0.3, 1e-17)]);
        tets.push([flat[0], flat[1], flat[2], Point3::new(0.5, 0.5, 1e-200)]);
        tets.push([Point3::ZERO; 4]);
        let bits = |values: [f64; 2]| values.map(f64::to_bits);
        for pair in tets.windows(2) {
            let [[a, b, c, d], [e, f, g, h]] = [pair[0], pair[1]];
            let bases = TetBases::new(
                Point3x2::new(a, e),
                Point3x2::new(b, f),
                Point3x2::new(c, g),
            );
            assert_eq!(
                bits(bases.quality(Point3x2::new(d, h))),
                bits([
                    TetBase::new(a, b, c).quality(d),
                    TetBase::new(e, f, g).quality(h)
                ])
            );
        }
    }
}
