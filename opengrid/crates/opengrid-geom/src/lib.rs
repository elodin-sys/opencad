//! CAD-kernel-free geometry primitives used by every OpenGrid crate.

mod planar_loop;
mod section;
pub mod sha256;

use std::cmp::Ordering;
use std::f64::consts::PI;
use std::ops::{Add, AddAssign, Div, Mul, Neg, Sub, SubAssign};

use schemars::{JsonSchema, schema_for};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use thiserror::Error;

pub use planar_loop::{
    CANONICAL_SIDE_POINTS, EDGE_RULE, EDGE_WINDOW_CHORDS, EdgeKind, EdgeLandmark, LoopLandmarks,
    PLANAR_LOOP_SCHEMA_VERSION, PlanarLoop, PlanarLoopProvenance, REPEAT_TOLERANCE,
    SHARP_CORNER_DEG, SectionPlane, planar_loop_schema, units_per_metre,
};
pub use section::{
    CanonicalSection, Point2, SectionSelection, SectionSource, SectionSourceKind, SideCurve,
    SideIdentity,
};

/// How far beyond `[0, 1]` [`BladeSurface::evaluate_extended`] extrapolates the end span pieces.
pub const SPAN_EXTRAPOLATION: f64 = 0.05;

/// `(sin x, cos x)` from one call. The optimizer fuses the pair into the platform's `sincos`, whose
/// sine can differ from `sin` in the last bit; this crate is optimized in every profile (the
/// workspace's `profile.dev` override) and the call is never inlined into a caller that is not, so
/// debug and release builds evaluate the same function and agree bit for bit.
#[inline(never)]
pub fn sin_cos(x: f64) -> (f64, f64) {
    x.sin_cos()
}

/// Wall fidelity tolerance of a section of chord `chord_m`: half of min(0.1 mm, 0.1 % chord). The
/// `OH` wall's curvature limit keeps its chords within it, and a planar loop's blunt-TE closure
/// replaces only vertices within it.
pub fn wall_fidelity_tolerance(chord_m: f64) -> f64 {
    const SCREEN_M: f64 = 1e-4;
    const RELATIVE: f64 = 1e-3;
    const MARGIN: f64 = 0.5;
    MARGIN * SCREEN_M.min(RELATIVE * chord_m)
}

#[derive(Debug, Error, PartialEq)]
pub enum GeometryError {
    #[error("at least {minimum} points are required, got {actual}")]
    TooFewPoints { minimum: usize, actual: usize },
    #[error("coordinates must be finite")]
    NonFinite,
    #[error("spline abscissae must be strictly increasing")]
    NonMonotone,
    #[error("x and y lengths differ ({x} != {y})")]
    LengthMismatch { x: usize, y: usize },
    #[error("cannot normalize a zero-length vector")]
    ZeroLength,
    #[error("meridional radius must be positive")]
    NonPositiveRadius,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct Point3 {
    pub x: f64,
    pub y: f64,
    pub z: f64,
}

impl Point3 {
    pub const ZERO: Self = Self::new(0.0, 0.0, 0.0);

    pub const fn new(x: f64, y: f64, z: f64) -> Self {
        Self { x, y, z }
    }

    pub fn is_finite(self) -> bool {
        self.x.is_finite() && self.y.is_finite() && self.z.is_finite()
    }

    pub fn dot(self, other: Self) -> f64 {
        self.x * other.x + self.y * other.y + self.z * other.z
    }

    pub fn cross(self, other: Self) -> Self {
        Self::new(
            self.y * other.z - self.z * other.y,
            self.z * other.x - self.x * other.z,
            self.x * other.y - self.y * other.x,
        )
    }

    pub fn norm_squared(self) -> f64 {
        self.dot(self)
    }

    pub fn norm(self) -> f64 {
        self.norm_squared().sqrt()
    }

    pub fn normalized(self) -> Result<Self, GeometryError> {
        let norm = self.norm();
        if norm == 0.0 {
            Err(GeometryError::ZeroLength)
        } else {
            Ok(self / norm)
        }
    }

    pub fn lerp(self, other: Self, t: f64) -> Self {
        self * (1.0 - t) + other * t
    }
}

impl Add for Point3 {
    type Output = Self;

    fn add(self, rhs: Self) -> Self::Output {
        Self::new(self.x + rhs.x, self.y + rhs.y, self.z + rhs.z)
    }
}

impl AddAssign for Point3 {
    fn add_assign(&mut self, rhs: Self) {
        *self = *self + rhs;
    }
}

impl Sub for Point3 {
    type Output = Self;

    fn sub(self, rhs: Self) -> Self::Output {
        Self::new(self.x - rhs.x, self.y - rhs.y, self.z - rhs.z)
    }
}

impl SubAssign for Point3 {
    fn sub_assign(&mut self, rhs: Self) {
        *self = *self - rhs;
    }
}

impl Mul<f64> for Point3 {
    type Output = Self;

    fn mul(self, rhs: f64) -> Self::Output {
        Self::new(self.x * rhs, self.y * rhs, self.z * rhs)
    }
}

impl Div<f64> for Point3 {
    type Output = Self;

    fn div(self, rhs: f64) -> Self::Output {
        Self::new(self.x / rhs, self.y / rhs, self.z / rhs)
    }
}

impl Neg for Point3 {
    type Output = Self;

    fn neg(self) -> Self::Output {
        Self::new(-self.x, -self.y, -self.z)
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct CubicSpline {
    x: Vec<f64>,
    a: Vec<f64>,
    b: Vec<f64>,
    c: Vec<f64>,
    d: Vec<f64>,
}

impl CubicSpline {
    /// Natural cubic spline with zero second derivative at both endpoints.
    pub fn natural(x: Vec<f64>, y: Vec<f64>) -> Result<Self, GeometryError> {
        if x.len() != y.len() {
            return Err(GeometryError::LengthMismatch {
                x: x.len(),
                y: y.len(),
            });
        }
        if x.len() < 2 {
            return Err(GeometryError::TooFewPoints {
                minimum: 2,
                actual: x.len(),
            });
        }
        if !x.iter().chain(y.iter()).all(|value| value.is_finite()) {
            return Err(GeometryError::NonFinite);
        }
        if x.windows(2).any(|pair| pair[1] <= pair[0]) {
            return Err(GeometryError::NonMonotone);
        }

        let n = x.len();
        let h: Vec<f64> = x.windows(2).map(|pair| pair[1] - pair[0]).collect();
        let mut alpha = vec![0.0; n];
        for i in 1..n - 1 {
            alpha[i] = 3.0 * (y[i + 1] - y[i]) / h[i] - 3.0 * (y[i] - y[i - 1]) / h[i - 1];
        }

        let mut l = vec![1.0; n];
        let mut mu = vec![0.0; n];
        let mut z = vec![0.0; n];
        for i in 1..n - 1 {
            l[i] = 2.0 * (x[i + 1] - x[i - 1]) - h[i - 1] * mu[i - 1];
            mu[i] = h[i] / l[i];
            z[i] = (alpha[i] - h[i - 1] * z[i - 1]) / l[i];
        }

        let mut b = vec![0.0; n - 1];
        let mut c = vec![0.0; n];
        let mut d = vec![0.0; n - 1];
        for j in (0..n - 1).rev() {
            c[j] = z[j] - mu[j] * c[j + 1];
            b[j] = (y[j + 1] - y[j]) / h[j] - h[j] * (c[j + 1] + 2.0 * c[j]) / 3.0;
            d[j] = (c[j + 1] - c[j]) / (3.0 * h[j]);
        }
        Ok(Self {
            x,
            a: y[..n - 1].to_vec(),
            b,
            c: c[..n - 1].to_vec(),
            d,
        })
    }

    pub fn evaluate(&self, value: f64) -> f64 {
        let last = self.x.len() - 2;
        let index = if value <= self.x[0] {
            0
        } else if value >= *self.x.last().expect("spline is nonempty") {
            last
        } else {
            self.x.partition_point(|x| *x <= value).saturating_sub(1)
        };
        let dx = value - self.x[index];
        self.a[index] + self.b[index] * dx + self.c[index] * dx * dx + self.d[index] * dx * dx * dx
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct Cylindrical {
    pub axial: f64,
    pub radius: f64,
    pub theta: f64,
}

impl Cylindrical {
    /// OpenGrid's canonical machine axis is +z.
    pub fn to_cartesian(self) -> Point3 {
        let (sine, cosine) = sin_cos(self.theta);
        Point3::new(self.radius * cosine, self.radius * sine, self.axial)
    }

    pub fn from_cartesian(point: Point3) -> Self {
        Self {
            axial: point.z,
            radius: point.x.hypot(point.y),
            theta: point.y.atan2(point.x),
        }
    }
}

/// Trapezoidal approximation of m' = integral(ds / r) along `(z, r)` points.
pub fn meridional_prime(points: &[(f64, f64)]) -> Result<Vec<f64>, GeometryError> {
    if points.len() < 2 {
        return Err(GeometryError::TooFewPoints {
            minimum: 2,
            actual: points.len(),
        });
    }
    if points
        .iter()
        .any(|(axial, radius)| !axial.is_finite() || !radius.is_finite())
    {
        return Err(GeometryError::NonFinite);
    }
    if points.iter().any(|(_, radius)| *radius <= 0.0) {
        return Err(GeometryError::NonPositiveRadius);
    }
    let mut result = Vec::with_capacity(points.len());
    result.push(0.0);
    for pair in points.windows(2) {
        let ds = (pair[1].0 - pair[0].0).hypot(pair[1].1 - pair[0].1);
        let inverse_radius = 0.5 * (1.0 / pair[0].1 + 1.0 / pair[1].1);
        result.push(result.last().copied().unwrap_or(0.0) + ds * inverse_radius);
    }
    Ok(result)
}

/// Errors raised while validating or evaluating the canonical row geometry.
#[derive(Debug, Error)]
pub enum BladeRowError {
    #[error("invalid BladeRowSpec: {0}")]
    Invalid(String),
    #[error("cannot encode or decode BladeRowSpec: {0}")]
    Json(#[from] serde_json::Error),
    #[error("surface representation {0} is declared but not evaluable yet")]
    UnsupportedRepresentation(String),
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct Axis {
    pub origin_m: Point3,
    pub unit: Point3,
}

impl Axis {
    fn frame(&self) -> Result<(Point3, Point3, Point3), BladeRowError> {
        let axis = self
            .unit
            .normalized()
            .map_err(|error| BladeRowError::Invalid(error.to_string()))?;
        let reference = if axis.x.abs() < 0.9 {
            Point3::new(1.0, 0.0, 0.0)
        } else {
            Point3::new(0.0, 1.0, 0.0)
        };
        let radial = (reference - axis * reference.dot(axis))
            .normalized()
            .map_err(|error| BladeRowError::Invalid(error.to_string()))?;
        let tangential = axis.cross(radial);
        Ok((axis, radial, tangential))
    }

    fn cylindrical(&self, point: Point3) -> Result<(f64, f64, f64), BladeRowError> {
        Ok(self.cylindrical_in(self.frame()?, point))
    }

    /// [`Axis::cylindrical`] in the axis's [`Axis::frame`].
    fn cylindrical_in(
        &self,
        (axis, radial, tangential): (Point3, Point3, Point3),
        point: Point3,
    ) -> (f64, f64, f64) {
        let relative = point - self.origin_m;
        let axial = relative.dot(axis);
        let x = relative.dot(radial);
        let y = relative.dot(tangential);
        (axial, x.hypot(y), y.atan2(x))
    }

    fn cartesian(
        &self,
        axial_m: f64,
        radius_m: f64,
        theta_rad: f64,
    ) -> Result<Point3, BladeRowError> {
        Ok(self.cartesian_in(self.frame()?, axial_m, radius_m, theta_rad))
    }

    /// [`Axis::cartesian`] in the axis's [`Axis::frame`].
    fn cartesian_in(
        &self,
        (axis, radial, tangential): (Point3, Point3, Point3),
        axial_m: f64,
        radius_m: f64,
        theta_rad: f64,
    ) -> Point3 {
        let (sine, cosine) = sin_cos(theta_rad);
        self.origin_m
            + axis * axial_m
            + radial * (radius_m * cosine)
            + tangential * (radius_m * sine)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum CurveInterpolation {
    Linear,
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MeridionalPoint {
    pub axial_m: f64,
    pub radius_m: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MeridionalCurve {
    pub interpolation: CurveInterpolation,
    pub points: Vec<MeridionalPoint>,
}

impl MeridionalCurve {
    pub fn radius_at(&self, axial_m: f64) -> Option<f64> {
        let first = *self.points.first()?;
        let last = *self.points.last()?;
        if axial_m <= first.axial_m {
            return Some(first.radius_m);
        }
        if axial_m >= last.axial_m {
            return Some(last.radius_m);
        }
        let upper = self
            .points
            .partition_point(|point| point.axial_m <= axial_m);
        let lower = upper.saturating_sub(1);
        let a = self.points[lower];
        let b = self.points[upper];
        let fraction = (axial_m - a.axial_m) / (b.axial_m - a.axial_m);
        Some(a.radius_m * (1.0 - fraction) + b.radius_m * fraction)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum SectionInterpolation {
    Linear,
    CubicHermite,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum SpanInterpolation {
    CubicHermite,
}

/// One fixed-identity blade section. `u=0` and `u=1` are the two TE anchors;
/// `u=0.5` is the LE anchor.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct BladeSection {
    pub span_fraction: f64,
    pub u: Vec<f64>,
    pub points_m: Vec<Point3>,
    pub leading_edge_index: usize,
    pub trailing_edge_indices: [usize; 2],
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum BladeSurfaceRepresentation {
    SampledCubicLoft {
        u_interpolation: SectionInterpolation,
        span_interpolation: SpanInterpolation,
    },
    /// Piecewise tensor-product loft.  Each interval stores power-basis
    /// coefficients in normalized span `t` at the common section `u` knots.
    /// Coefficient triples are `(axial_m, radius_m, theta_rad)` in the row
    /// axis frame.  Authority sections remain sparse and explicit.
    SampledSpanPolynomial {
        u_interpolation: SectionInterpolation,
        span_degree: u32,
        span_breaks: Vec<f64>,
        cylindrical_coefficients: Vec<Vec<Vec<[f64; 3]>>>,
    },
    /// Reserved in schema v1 so a later exact B-spline surface does not change
    /// the `BladeRowSpec` envelope.
    Bspline {
        u_degree: u32,
        span_degree: u32,
        u_knots: Vec<f64>,
        span_knots: Vec<f64>,
        control_points_m: Vec<Vec<Point3>>,
    },
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct BladeSurface {
    pub representation: BladeSurfaceRepresentation,
    pub sections: Vec<BladeSection>,
}

/// Sections a [`PreparedSurface`] evaluates on the stack; a loft with more takes the general path.
const PREPARED_SECTIONS: usize = 64;
/// How far below a half turn (rad) the θ window of a [`PreparedSurface`] stays, and how far inside
/// atan2's cut at ±π: far beyond the rounding of an interpolated section point's θ.
const THETA_WINDOW_MARGIN: f64 = 1e-3;

/// What [`BladeSurface::point_extended`] computes once per surface and axis: the axis frame, the
/// section span fractions and whether every section lies in one θ window narrower than a half
/// turn and clear of ±π. Each `u` interpolant between two stored points lies in the convex hull of its Bézier
/// control points, so then the θ of all sections at any common `u` differ by less than π, the span
/// unwrap never moves a value, and a point needs only the sections its span cubic reads.
#[derive(Debug, Clone, PartialEq)]
pub struct PreparedSurface {
    frame: Option<(Point3, Point3, Point3)>,
    spans: Vec<f64>,
    windowed: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Clearance {
    None,
    Tip { gap_m: f64 },
    Hub { gap_m: f64 },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub enum LengthUnit {
    #[serde(rename = "m")]
    Metre,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub enum AngleUnit {
    #[serde(rename = "rad")]
    Radian,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub enum AngularVelocityUnit {
    #[serde(rename = "rad_s")]
    RadianPerSecond,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct Units {
    pub length: LengthUnit,
    pub angle: AngleUnit,
    pub angular_velocity: AngularVelocityUnit,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct SourceFile {
    pub path: String,
    pub sha256: String,
    pub role: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ExtractionTelemetry {
    pub python_ocp_extraction_wall_s: f64,
    pub rust_surface_evaluation_us_per_point: f64,
    pub evaluated_points: usize,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct GeometryProvenance {
    pub sources: Vec<SourceFile>,
    pub branch_id: String,
    pub authority: String,
    pub extractor_version: String,
    pub schema_version: u32,
    pub input_length_unit: String,
    pub input_scale_to_m: f64,
    pub telemetry: ExtractionTelemetry,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct BladeRowSpec {
    pub schema_version: u32,
    pub semantic_sha256: String,
    pub name: String,
    pub axis: Axis,
    pub blade_count: u32,
    pub rotating: bool,
    pub omega_rad_s: Option<f64>,
    pub inlet_m: f64,
    pub outlet_m: f64,
    pub hub: MeridionalCurve,
    pub shroud: MeridionalCurve,
    pub blade: BladeSurface,
    pub clearance: Clearance,
    pub units: Units,
    pub provenance: GeometryProvenance,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub enum SyntheticCascadeFormula {
    #[serde(rename = "opengrid_cosine_naca_class")]
    CosineNacaClass,
    #[serde(rename = "naca_four_digit_symmetric_open_te")]
    NacaFourDigitSymmetricOpenTe,
    /// The cambered development-set vane: the cosine-class thickness laid normal to a parabolic
    /// camber line `y_c = 4 m c s (1 - s)` (maximum camber `m c` at mid-chord), sealed before
    /// meshing.
    #[serde(rename = "opengrid_028_cambered_cosine_class")]
    CamberedCosineClass,
}

impl SyntheticCascadeFormula {
    pub const fn identity(&self) -> &'static str {
        match self {
            Self::CosineNacaClass => "opengrid_cosine_naca_class",
            Self::NacaFourDigitSymmetricOpenTe => "naca_four_digit_symmetric_open_te",
            Self::CamberedCosineClass => "opengrid_028_cambered_cosine_class",
        }
    }

    pub const fn version(&self) -> &'static str {
        "1"
    }

    fn parse(identity: &str) -> Result<Self, BladeRowError> {
        match identity {
            "opengrid_cosine_naca_class" => Ok(Self::CosineNacaClass),
            "naca_four_digit_symmetric_open_te" => Ok(Self::NacaFourDigitSymmetricOpenTe),
            "opengrid_028_cambered_cosine_class" => Ok(Self::CamberedCosineClass),
            _ => Err(BladeRowError::Invalid(format!(
                "unsupported synthetic formula {identity:?}"
            ))),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct AnalyticSectionSource {
    #[schemars(with = "SyntheticCascadeFormula")]
    pub formula: String,
    pub version: String,
    pub authority: String,
}

/// Public analytic authority for a synthetic translation cascade.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SyntheticCascade {
    pub schema_version: u32,
    pub semantic_sha256: String,
    pub name: String,
    pub chord_m: f64,
    pub thickness_ratio: f64,
    pub trailing_edge_thickness_m: f64,
    /// Maximum camber over chord of the cambered formula; absent for symmetric sections.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_camber_ratio: Option<f64>,
    /// Chord fraction of the maximum camber (0.5 for the parabolic camber line).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_camber_position: Option<f64>,
    pub stagger_deg: f64,
    pub pitch_m: f64,
    pub inlet_station_m: f64,
    pub outlet_station_m: f64,
    pub extrusion_thickness_m: f64,
    pub length_unit: LengthUnit,
    pub source: AnalyticSectionSource,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SyntheticCascadeGeometryReport {
    pub formula: SyntheticCascadeFormula,
    pub formula_version: String,
    pub analytic_trailing_edge_thickness_m: f64,
    pub declared_trailing_edge_thickness_m: f64,
    pub lower_trailing_edge_endpoint_m: Point3,
    pub upper_trailing_edge_endpoint_m: Point3,
    pub endpoint_separation_m: f64,
    pub closure_length_m: f64,
    pub closure_flatness_error_m: f64,
    pub leading_edge_point_m: Point3,
    pub leading_edge_identity_error_m: f64,
    pub pressure_side_is_lower: bool,
    pub suction_side_is_upper: bool,
    pub signed_area_m2: f64,
    pub clockwise: bool,
    pub simple: bool,
    pub bounds_min_m: [f64; 2],
    pub bounds_max_m: [f64; 2],
    pub minimum_pitch_clearance_m: f64,
    pub inlet_offset_m: f64,
    pub outlet_offset_m: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SyntheticCascadeSample {
    pub parameter_u: Vec<f64>,
    pub section_points_m: Vec<Point3>,
    pub trailing_edge_closure_m: [Point3; 2],
    pub closed_loop_points_m: Vec<Point3>,
}

fn bounds_from_points(points: &[Point3]) -> ([f64; 2], [f64; 2]) {
    let mut minimum = [f64::INFINITY; 2];
    let mut maximum = [f64::NEG_INFINITY; 2];
    for point in points {
        minimum[0] = minimum[0].min(point.x);
        minimum[1] = minimum[1].min(point.y);
        maximum[0] = maximum[0].max(point.x);
        maximum[1] = maximum[1].max(point.y);
    }
    (minimum, maximum)
}

fn cross_2d(a: Point3, b: Point3, c: Point3) -> f64 {
    (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)
}

fn point_on_segment(point: Point3, start: Point3, end: Point3, tolerance: f64) -> bool {
    point.x >= start.x.min(end.x) - tolerance
        && point.x <= start.x.max(end.x) + tolerance
        && point.y >= start.y.min(end.y) - tolerance
        && point.y <= start.y.max(end.y) + tolerance
}

fn segments_intersect(
    first_start: Point3,
    first_end: Point3,
    second_start: Point3,
    second_end: Point3,
    tolerance: f64,
) -> bool {
    if first_start.x.max(first_end.x) + tolerance < second_start.x.min(second_end.x)
        || second_start.x.max(second_end.x) + tolerance < first_start.x.min(first_end.x)
        || first_start.y.max(first_end.y) + tolerance < second_start.y.min(second_end.y)
        || second_start.y.max(second_end.y) + tolerance < first_start.y.min(first_end.y)
    {
        return false;
    }
    let a = cross_2d(first_start, first_end, second_start);
    let b = cross_2d(first_start, first_end, second_end);
    let c = cross_2d(second_start, second_end, first_start);
    let d = cross_2d(second_start, second_end, first_end);
    if ((a > tolerance && b < -tolerance) || (a < -tolerance && b > tolerance))
        && ((c > tolerance && d < -tolerance) || (c < -tolerance && d > tolerance))
    {
        return true;
    }
    (a.abs() <= tolerance && point_on_segment(second_start, first_start, first_end, tolerance))
        || (b.abs() <= tolerance && point_on_segment(second_end, first_start, first_end, tolerance))
        || (c.abs() <= tolerance
            && point_on_segment(first_start, second_start, second_end, tolerance))
        || (d.abs() <= tolerance
            && point_on_segment(first_end, second_start, second_end, tolerance))
}

fn closed_polyline_is_simple(points: &[Point3], scale: f64) -> bool {
    if points.len() < 4 {
        return false;
    }
    let linear_tolerance = (scale * 1.0e-14).max(f64::EPSILON);
    let mut normalized = Vec::with_capacity(points.len());
    for point in points {
        if normalized
            .last()
            .is_none_or(|previous: &Point3| (*point - *previous).norm() > linear_tolerance)
        {
            normalized.push(*point);
        }
    }
    if normalized.len() < 4 {
        return false;
    }
    if (normalized[normalized.len() - 1] - normalized[0]).norm() <= linear_tolerance {
        let first = normalized[0];
        *normalized.last_mut().expect("normalized is non-empty") = first;
    } else {
        normalized.push(normalized[0]);
    }
    let segment_count = normalized.len() - 1;
    let tolerance = (scale * scale * 1.0e-14).max(f64::EPSILON);
    for first in 0..segment_count {
        for second in (first + 1)..segment_count {
            let adjacent = second == first + 1 || (first == 0 && second + 1 == segment_count);
            if adjacent {
                continue;
            }
            if segments_intersect(
                normalized[first],
                normalized[first + 1],
                normalized[second],
                normalized[second + 1],
                tolerance,
            ) {
                return false;
            }
        }
    }
    true
}

impl SyntheticCascade {
    pub fn formula(&self) -> Result<SyntheticCascadeFormula, BladeRowError> {
        SyntheticCascadeFormula::parse(&self.source.formula)
    }

    fn rotate_local(&self, chordwise: f64, half_thickness: f64) -> Point3 {
        let centre = 0.5 * self.chord_m;
        let (sine, cosine) = sin_cos(self.stagger_deg.to_radians());
        let local_x = chordwise - centre;
        Point3::new(
            centre + local_x * cosine - half_thickness * sine,
            local_x * sine + half_thickness * cosine,
            0.0,
        )
    }

    fn local_coordinates(&self, point: Point3) -> [f64; 2] {
        let centre = 0.5 * self.chord_m;
        let (sine, cosine) = sin_cos(self.stagger_deg.to_radians());
        let shifted_x = point.x - centre;
        [
            centre + shifted_x * cosine + point.y * sine,
            -shifted_x * sine + point.y * cosine,
        ]
    }

    fn naca_open_te_half_thickness(&self, chord_fraction: f64) -> f64 {
        let x = chord_fraction;
        5.0 * self.thickness_ratio
            * self.chord_m
            * (0.2969 * x.sqrt() - 0.1260 * x - 0.3516 * x.powi(2) + 0.2843 * x.powi(3)
                - 0.1015 * x.powi(4))
    }

    fn camber_ratio(&self) -> f64 {
        self.max_camber_ratio.unwrap_or(0.0)
    }

    /// Camber-line height at chordwise distance `chordwise` from the LE (zero when symmetric).
    fn camber_height(&self, chordwise: f64) -> f64 {
        let s = chordwise / self.chord_m;
        4.0 * self.camber_ratio() * self.chord_m * s * (1.0 - s)
    }

    pub fn analytic_trailing_edge_thickness_m(&self) -> Result<f64, BladeRowError> {
        Ok(match self.formula()? {
            SyntheticCascadeFormula::CosineNacaClass
            | SyntheticCascadeFormula::CamberedCosineClass => 0.0,
            SyntheticCascadeFormula::NacaFourDigitSymmetricOpenTe => {
                2.0 * self.naca_open_te_half_thickness(1.0)
            }
        })
    }

    pub fn try_section_point(&self, fraction: f64) -> Result<Point3, BladeRowError> {
        if !fraction.is_finite() || !(0.0..=1.0).contains(&fraction) {
            return Err(BladeRowError::Invalid(
                "synthetic section parameter u must be finite and in [0, 1]".to_string(),
            ));
        }
        Ok(match self.formula()? {
            SyntheticCascadeFormula::CosineNacaClass => {
                let (sine, cosine) = sin_cos(-2.0 * PI * fraction);
                let chordwise = 0.5 * self.chord_m * (1.0 + cosine);
                let half_thickness =
                    0.5 * self.thickness_ratio * self.chord_m * sine * (1.0 - 0.12 * cosine);
                self.rotate_local(chordwise, half_thickness)
            }
            SyntheticCascadeFormula::NacaFourDigitSymmetricOpenTe => {
                let chord_fraction = 0.5 * (1.0 + (2.0 * PI * fraction).cos());
                let side = if fraction < 0.5 { -1.0 } else { 1.0 };
                let half_thickness = side * self.naca_open_te_half_thickness(chord_fraction);
                self.rotate_local(self.chord_m * chord_fraction, half_thickness)
            }
            SyntheticCascadeFormula::CamberedCosineClass => {
                let (c, m) = (self.chord_m, self.camber_ratio());
                let (sine, cosine) = sin_cos(-2.0 * PI * fraction);
                let s = 0.5 * (1.0 + cosine);
                let half_thickness = 0.5 * self.thickness_ratio * c * sine * (1.0 - 0.12 * cosine);
                let camber = 4.0 * m * c * s * (1.0 - s);
                let (slope_sine, slope_cosine) = sin_cos((4.0 * m * (1.0 - 2.0 * s)).atan());
                self.rotate_local(
                    c * s - half_thickness * slope_sine,
                    camber + half_thickness * slope_cosine,
                )
            }
        })
    }

    /// Clockwise TE → pressure side → LE → suction side → TE curve.
    ///
    /// For the finite-TE formula, `u=0` and `u=1` are intentionally distinct.
    /// Call [`SyntheticCascade::sample`] when a closed loop is required; it
    /// records the straight `u=1 → u=0` closure as a separate edge.
    pub fn section_point(&self, fraction: f64) -> Point3 {
        self.try_section_point(fraction)
            .expect("SyntheticCascade must be validated before evaluation")
    }

    pub fn sample(&self, point_count: usize) -> Result<SyntheticCascadeSample, BladeRowError> {
        if point_count < 3 {
            return Err(BladeRowError::Invalid(
                "synthetic section sampling requires at least 3 points".to_string(),
            ));
        }
        let denominator = (point_count - 1) as f64;
        let parameter_u = (0..point_count)
            .map(|index| index as f64 / denominator)
            .collect::<Vec<_>>();
        let section_points_m = parameter_u
            .iter()
            .map(|fraction| self.try_section_point(*fraction))
            .collect::<Result<Vec<_>, _>>()?;
        let lower = section_points_m[0];
        let upper = section_points_m[section_points_m.len() - 1];
        let mut closed_loop_points_m = section_points_m.clone();
        closed_loop_points_m.push(lower);
        Ok(SyntheticCascadeSample {
            parameter_u,
            section_points_m,
            trailing_edge_closure_m: [upper, lower],
            closed_loop_points_m,
        })
    }

    pub fn bounds(&self, samples: usize) -> ([f64; 2], [f64; 2]) {
        let count = samples.max(64);
        let mut minimum = [f64::INFINITY; 2];
        let mut maximum = [f64::NEG_INFINITY; 2];
        for index in 0..count {
            let point = self.section_point(index as f64 / count as f64);
            minimum[0] = minimum[0].min(point.x);
            minimum[1] = minimum[1].min(point.y);
            maximum[0] = maximum[0].max(point.x);
            maximum[1] = maximum[1].max(point.y);
        }
        (minimum, maximum)
    }

    pub fn geometry_report(
        &self,
        samples: usize,
    ) -> Result<SyntheticCascadeGeometryReport, BladeRowError> {
        let sample = self.sample(samples.max(65))?;
        let lower = sample.section_points_m[0];
        let upper = sample.section_points_m[sample.section_points_m.len() - 1];
        let separation = (upper - lower).norm();
        let lower_local = self.local_coordinates(lower);
        let upper_local = self.local_coordinates(upper);
        let midpoint_local = [
            0.5 * (lower_local[0] + upper_local[0]),
            0.5 * (lower_local[1] + upper_local[1]),
        ];
        let closure_flatness_error_m = (lower_local[0] - self.chord_m)
            .abs()
            .max((upper_local[0] - self.chord_m).abs())
            .max((midpoint_local[0] - self.chord_m).abs())
            .max(midpoint_local[1].abs());
        let leading_edge = self.try_section_point(0.5)?;
        let expected_leading_edge = self.rotate_local(0.0, 0.0);
        let pressure_local = self.local_coordinates(self.try_section_point(0.25)?);
        let suction_local = self.local_coordinates(self.try_section_point(0.75)?);
        let side_offset = |local: [f64; 2]| local[1] - self.camber_height(local[0]);
        let signed_area_m2 = 0.5
            * sample
                .closed_loop_points_m
                .windows(2)
                .map(|edge| edge[0].x * edge[1].y - edge[1].x * edge[0].y)
                .sum::<f64>();
        let (bounds_min_m, bounds_max_m) = bounds_from_points(&sample.closed_loop_points_m);
        let maximum_pitch_coordinate = bounds_min_m[1].abs().max(bounds_max_m[1].abs());
        Ok(SyntheticCascadeGeometryReport {
            formula: self.formula()?,
            formula_version: self.source.version.clone(),
            analytic_trailing_edge_thickness_m: self.analytic_trailing_edge_thickness_m()?,
            declared_trailing_edge_thickness_m: self.trailing_edge_thickness_m,
            lower_trailing_edge_endpoint_m: lower,
            upper_trailing_edge_endpoint_m: upper,
            endpoint_separation_m: separation,
            closure_length_m: (sample.trailing_edge_closure_m[1]
                - sample.trailing_edge_closure_m[0])
                .norm(),
            closure_flatness_error_m,
            leading_edge_point_m: leading_edge,
            leading_edge_identity_error_m: (leading_edge - expected_leading_edge).norm(),
            pressure_side_is_lower: side_offset(pressure_local) < 0.0,
            suction_side_is_upper: side_offset(suction_local) > 0.0,
            signed_area_m2,
            clockwise: signed_area_m2 < 0.0,
            simple: closed_polyline_is_simple(&sample.closed_loop_points_m, self.chord_m),
            bounds_min_m,
            bounds_max_m,
            minimum_pitch_clearance_m: 0.5 * self.pitch_m - maximum_pitch_coordinate,
            inlet_offset_m: bounds_min_m[0] - self.inlet_station_m,
            outlet_offset_m: self.outlet_station_m - bounds_max_m[0],
        })
    }

    pub fn validate(&self) -> Result<(), BladeRowError> {
        let invalid = |message: &str| BladeRowError::Invalid(message.to_string());
        if self.schema_version != 1
            || self.name.trim().is_empty()
            || self.source.formula.trim().is_empty()
            || self.source.version.trim().is_empty()
            || self.source.authority.trim().is_empty()
        {
            return Err(invalid(
                "synthetic case needs schema version 1, name and source identity",
            ));
        }
        let values = [
            self.chord_m,
            self.thickness_ratio,
            self.trailing_edge_thickness_m,
            self.stagger_deg,
            self.pitch_m,
            self.inlet_station_m,
            self.outlet_station_m,
            self.extrusion_thickness_m,
        ];
        if values.iter().any(|value| !value.is_finite())
            || self.chord_m <= 0.0
            || !(0.01..=0.3).contains(&self.thickness_ratio)
            || self.trailing_edge_thickness_m < 0.0
            || self.pitch_m <= 0.0
            || self.extrusion_thickness_m <= 0.0
            || self.outlet_station_m <= self.inlet_station_m
        {
            return Err(invalid("synthetic dimensions are invalid"));
        }
        let formula = self.formula()?;
        if self.source.version != formula.version() {
            return Err(BladeRowError::Invalid(format!(
                "synthetic formula {} requires version {}, got {}",
                formula.identity(),
                formula.version(),
                self.source.version
            )));
        }
        let cambered = formula == SyntheticCascadeFormula::CamberedCosineClass;
        match (self.max_camber_ratio, self.max_camber_position) {
            (Some(ratio), Some(position)) if cambered => {
                if !(ratio.is_finite() && ratio > 0.0 && ratio <= 0.2) || position != 0.5 {
                    return Err(invalid(
                        "the cambered cosine class needs a camber ratio in (0, 0.2] at position 0.5",
                    ));
                }
            }
            (None, None) if !cambered => {}
            _ => {
                return Err(invalid(
                    "camber ratio and position are required by, and only by, the cambered formula",
                ));
            }
        }
        match formula {
            SyntheticCascadeFormula::CosineNacaClass
            | SyntheticCascadeFormula::CamberedCosineClass => {
                if self.trailing_edge_thickness_m != 0.0 {
                    return Err(invalid(
                        "analytic cosine-class sections have a recorded zero trailing-edge thickness",
                    ));
                }
            }
            SyntheticCascadeFormula::NacaFourDigitSymmetricOpenTe => {
                let analytic = self.analytic_trailing_edge_thickness_m()?;
                if (self.trailing_edge_thickness_m - analytic).abs() > 1.0e-15 {
                    return Err(BladeRowError::Invalid(format!(
                        "declared trailing-edge thickness {} differs from analytic {analytic}",
                        self.trailing_edge_thickness_m
                    )));
                }
            }
        }
        let (minimum, maximum) = self.bounds(4096);
        if self.inlet_station_m > minimum[0] - self.chord_m
            || self.outlet_station_m < maximum[0] + self.chord_m
        {
            return Err(invalid(
                "inlet and outlet must be at least one chord from the blade",
            ));
        }
        if minimum[1] <= -0.5 * self.pitch_m || maximum[1] >= 0.5 * self.pitch_m {
            return Err(invalid(
                "blade must lie strictly inside one translation pitch",
            ));
        }
        if !self.semantic_sha256.is_empty()
            && (self.semantic_sha256.len() != 64
                || !self
                    .semantic_sha256
                    .bytes()
                    .all(|byte| byte.is_ascii_hexdigit()))
        {
            return Err(invalid("semantic_sha256 must be empty or 64 hex digits"));
        }
        let geometry = self.geometry_report(1025)?;
        let identity_tolerance_m = 1.0e-15;
        if (geometry.endpoint_separation_m - geometry.analytic_trailing_edge_thickness_m).abs()
            > identity_tolerance_m
            || (geometry.closure_length_m - geometry.endpoint_separation_m).abs()
                > identity_tolerance_m
            || geometry.closure_flatness_error_m > identity_tolerance_m
        {
            return Err(invalid(
                "trailing-edge endpoints and explicit flat closure are inconsistent",
            ));
        }
        if geometry.leading_edge_identity_error_m > identity_tolerance_m {
            return Err(invalid(
                "pressure and suction sides must share one leading edge",
            ));
        }
        if !geometry.pressure_side_is_lower || !geometry.suction_side_is_upper {
            return Err(invalid("pressure and suction side orientation is reversed"));
        }
        if !geometry.clockwise {
            return Err(invalid("synthetic section orientation must be clockwise"));
        }
        if !geometry.simple {
            return Err(invalid("synthetic section must not self-intersect"));
        }
        Ok(())
    }

    pub fn computed_semantic_sha256(&self) -> Result<String, BladeRowError> {
        let mut value = serde_json::to_value(self)?;
        value
            .as_object_mut()
            .expect("SyntheticCascade serializes as an object")
            .remove("semantic_sha256");
        Ok(hex::encode(Sha256::digest(serde_json::to_vec(
            &canonicalize(value),
        )?)))
    }

    pub fn seal(mut self) -> Result<Self, BladeRowError> {
        self.semantic_sha256.clear();
        self.validate()?;
        self.semantic_sha256 = self.computed_semantic_sha256()?;
        Ok(self)
    }

    pub fn verify_semantic_hash(&self) -> Result<(), BladeRowError> {
        let computed = self.computed_semantic_sha256()?;
        if self.semantic_sha256 != computed {
            return Err(BladeRowError::Invalid(format!(
                "semantic_sha256 mismatch: stored {}, computed {computed}",
                self.semantic_sha256
            )));
        }
        Ok(())
    }

    pub fn schema() -> Result<Value, BladeRowError> {
        Ok(serde_json::to_value(schema_for!(SyntheticCascade))?)
    }
}

impl BladeSurface {
    fn sampled_sections(&self) -> Result<&[BladeSection], BladeRowError> {
        match self.representation {
            BladeSurfaceRepresentation::SampledCubicLoft { .. }
            | BladeSurfaceRepresentation::SampledSpanPolynomial { .. } => Ok(&self.sections),
            BladeSurfaceRepresentation::Bspline { .. } => Err(
                BladeRowError::UnsupportedRepresentation("bspline".to_string()),
            ),
        }
    }

    fn point_on_samples(
        u_values: &[f64],
        point_count: usize,
        interpolation: SectionInterpolation,
        u: f64,
        point: impl Fn(usize) -> Point3,
    ) -> Point3 {
        if u <= u_values[0] {
            return point(0);
        }
        let last = point_count - 1;
        if u >= u_values[last] {
            return point(last);
        }
        let upper = u_values.partition_point(|value| *value <= u);
        let lower = upper.saturating_sub(1);
        if u_values[lower] == u {
            return point(lower);
        }
        match interpolation {
            SectionInterpolation::Linear => {
                let fraction = (u - u_values[lower]) / (u_values[upper] - u_values[lower]);
                point(lower).lerp(point(upper), fraction)
            }
            SectionInterpolation::CubicHermite => {
                let slope = |index: usize| {
                    if index == 0 {
                        (point(1) - point(0)) / (u_values[1] - u_values[0])
                    } else if index + 1 == point_count {
                        (point(index) - point(index - 1)) / (u_values[index] - u_values[index - 1])
                    } else {
                        (point(index + 1) - point(index - 1))
                            / (u_values[index + 1] - u_values[index - 1])
                    }
                };
                let h = u_values[upper] - u_values[lower];
                let t = (u - u_values[lower]) / h;
                let t2 = t * t;
                let t3 = t2 * t;
                point(lower) * (2.0 * t3 - 3.0 * t2 + 1.0)
                    + slope(lower) * (h * (t3 - 2.0 * t2 + t))
                    + point(upper) * (-2.0 * t3 + 3.0 * t2)
                    + slope(upper) * (h * (t3 - t2))
            }
        }
    }

    fn point_on_section(
        section: &BladeSection,
        interpolation: SectionInterpolation,
        u: f64,
    ) -> Point3 {
        Self::point_on_samples(
            &section.u,
            section.points_m.len(),
            interpolation,
            u,
            |index| section.points_m[index],
        )
    }

    fn cubic(values: &[f64], spans: &[f64], span: f64) -> f64 {
        if values.len() == 2 {
            let fraction = (span - spans[0]) / (spans[1] - spans[0]);
            return values[0] * (1.0 - fraction) + values[1] * fraction;
        }
        let upper = spans.partition_point(|value| *value <= span);
        let lower = upper.saturating_sub(1).min(spans.len() - 2);
        let h = spans[lower + 1] - spans[lower];
        let t = (span - spans[lower]) / h;
        let slope = |index: usize| {
            if index == 0 {
                (values[1] - values[0]) / (spans[1] - spans[0])
            } else if index + 1 == values.len() {
                (values[index] - values[index - 1]) / (spans[index] - spans[index - 1])
            } else {
                (values[index + 1] - values[index - 1]) / (spans[index + 1] - spans[index - 1])
            }
        };
        let t2 = t * t;
        let t3 = t2 * t;
        let h00 = 2.0 * t3 - 3.0 * t2 + 1.0;
        let h10 = t3 - 2.0 * t2 + t;
        let h01 = -2.0 * t3 + 3.0 * t2;
        let h11 = t3 - t2;
        h00 * values[lower]
            + h10 * h * slope(lower)
            + h01 * values[lower + 1]
            + h11 * h * slope(lower + 1)
    }

    pub fn evaluate(
        &self,
        axis: &Axis,
        span_fraction: f64,
        u_values: &[f64],
    ) -> Result<Vec<Point3>, BladeRowError> {
        self.evaluate_within(axis, span_fraction, u_values, false)
    }

    /// [`BladeSurface::evaluate`] with the end span pieces extrapolated up to
    /// [`SPAN_EXTRAPOLATION`] beyond `[0, 1]`: a stream surface of a row whose stored iso-span
    /// cuts leave its hub or tip surface of revolution crosses the blade just outside them.
    pub fn evaluate_extended(
        &self,
        axis: &Axis,
        span_fraction: f64,
        u_values: &[f64],
    ) -> Result<Vec<Point3>, BladeRowError> {
        self.evaluate_within(axis, span_fraction, u_values, true)
    }

    /// The [`PreparedSurface`] of this surface about `axis`.
    pub fn prepare(&self, axis: &Axis) -> PreparedSurface {
        let frame = axis.frame().ok();
        let spans = self
            .sections
            .iter()
            .map(|section| section.span_fraction)
            .collect();
        let windowed = match (&self.representation, frame) {
            (
                BladeSurfaceRepresentation::SampledCubicLoft {
                    u_interpolation, ..
                },
                Some(frame),
            ) => {
                let (mut low, mut high) = (f64::INFINITY, f64::NEG_INFINITY);
                let mut off_axis = true;
                let mut ordered = true;
                for section in &self.sections {
                    ordered &= Self::control_points(section, *u_interpolation, |point| {
                        let (_, radius, theta) = axis.cylindrical_in(frame, point);
                        off_axis &= radius > 0.0 && theta.is_finite();
                        (low, high) = (low.min(theta), high.max(theta));
                    });
                }
                ordered
                    && off_axis
                    && high - low < PI - THETA_WINDOW_MARGIN
                    && low > -PI + THETA_WINDOW_MARGIN
                    && high < PI - THETA_WINDOW_MARGIN
            }
            _ => false,
        };
        PreparedSurface {
            frame,
            spans,
            windowed,
        }
    }

    /// Visits every stored point of `section` and, between cubic Hermite neighbours, the two inner
    /// Bézier control points `P_k + h m_k / 3` and `P_{k+1} − h m_{k+1} / 3`; false unless the
    /// section has a point per `u` and its `u` never decreases.
    fn control_points(
        section: &BladeSection,
        interpolation: SectionInterpolation,
        mut visit: impl FnMut(Point3),
    ) -> bool {
        let (u, points) = (&section.u, &section.points_m);
        let n = points.len();
        if n == 0
            || u.len() != n
            || u.windows(2).any(|pair| {
                !matches!(
                    pair[0].partial_cmp(&pair[1]),
                    Some(std::cmp::Ordering::Less | std::cmp::Ordering::Equal)
                )
            })
        {
            return false;
        }
        points.iter().copied().for_each(&mut visit);
        if interpolation == SectionInterpolation::Linear || n < 2 {
            return true;
        }
        let slope = |k: usize| {
            let (a, b) = (k.saturating_sub(1), (k + 1).min(n - 1));
            (points[b] - points[a]) / (u[b] - u[a])
        };
        for k in 0..n - 1 {
            let third = (u[k + 1] - u[k]) / 3.0;
            visit(points[k] + slope(k) * third);
            visit(points[k + 1] - slope(k + 1) * third);
        }
        true
    }

    /// `evaluate_extended(axis, span_fraction, &[u])[0]`, bit for bit, on the frame and spans of
    /// `prepared` (from [`BladeSurface::prepare`] of this surface about `axis`); in a θ window only
    /// the sections the span cubic reads are evaluated.
    pub fn point_extended(
        &self,
        axis: &Axis,
        prepared: &PreparedSurface,
        span_fraction: f64,
        u: f64,
    ) -> Result<Point3, BladeRowError> {
        let sections = &self.sections;
        let n = sections.len();
        let fast = match (&self.representation, prepared.frame) {
            (
                BladeSurfaceRepresentation::SampledCubicLoft {
                    u_interpolation, ..
                },
                Some(frame),
            ) if prepared.windowed
                && (2..=PREPARED_SECTIONS).contains(&n)
                && prepared.spans.len() == n
                && span_fraction.is_finite()
                && (-SPAN_EXTRAPOLATION..=1.0 + SPAN_EXTRAPOLATION).contains(&span_fraction)
                && u.is_finite()
                && (0.0..=1.0).contains(&u) =>
            {
                Some((*u_interpolation, frame))
            }
            _ => None,
        };
        let Some((interpolation, frame)) = fast else {
            return Ok(self.evaluate_extended(axis, span_fraction, &[u])?[0]);
        };
        if let Some(section) = sections
            .iter()
            .find(|section| (section.span_fraction - span_fraction).abs() <= 8.0 * f64::EPSILON)
        {
            return Ok(Self::point_on_section(section, interpolation, u));
        }
        let spans = &prepared.spans;
        // The pieces `cubic` reads: its interval's ends and their neighbours.
        let lower = if n == 2 {
            0
        } else {
            spans
                .partition_point(|value| *value <= span_fraction)
                .saturating_sub(1)
                .min(n - 2)
        };
        let mut axial = [0.0; PREPARED_SECTIONS];
        let mut radius = [0.0; PREPARED_SECTIONS];
        let mut theta = [0.0; PREPARED_SECTIONS];
        for k in lower.saturating_sub(1)..(lower + 3).min(n) {
            (axial[k], radius[k], theta[k]) = axis.cylindrical_in(
                frame,
                Self::point_on_section(&sections[k], interpolation, u),
            );
        }
        Ok(axis.cartesian_in(
            frame,
            Self::cubic(&axial[..n], spans, span_fraction),
            Self::cubic(&radius[..n], spans, span_fraction),
            Self::cubic(&theta[..n], spans, span_fraction),
        ))
    }

    fn evaluate_within(
        &self,
        axis: &Axis,
        span_fraction: f64,
        u_values: &[f64],
        extended: bool,
    ) -> Result<Vec<Point3>, BladeRowError> {
        let sections = self.sampled_sections()?;
        let u_interpolation = match &self.representation {
            BladeSurfaceRepresentation::SampledCubicLoft {
                u_interpolation, ..
            }
            | BladeSurfaceRepresentation::SampledSpanPolynomial {
                u_interpolation, ..
            } => *u_interpolation,
            BladeSurfaceRepresentation::Bspline { .. } => {
                return Err(BladeRowError::UnsupportedRepresentation(
                    "bspline".to_string(),
                ));
            }
        };
        if extended {
            let range = -SPAN_EXTRAPOLATION..=1.0 + SPAN_EXTRAPOLATION;
            if !range.contains(&span_fraction) || !span_fraction.is_finite() {
                return Err(BladeRowError::Invalid(format!(
                    "span_fraction must be finite and in [{}, {}]",
                    -SPAN_EXTRAPOLATION,
                    1.0 + SPAN_EXTRAPOLATION
                )));
            }
        } else if !(0.0..=1.0).contains(&span_fraction) || !span_fraction.is_finite() {
            return Err(BladeRowError::Invalid(
                "span_fraction must be finite and in [0, 1]".to_string(),
            ));
        }
        if u_values
            .iter()
            .any(|u| !u.is_finite() || !(0.0..=1.0).contains(u))
        {
            return Err(BladeRowError::Invalid(
                "all evaluation u values must be finite and in [0, 1]".to_string(),
            ));
        }
        if let Some(section) = sections
            .iter()
            .find(|section| (section.span_fraction - span_fraction).abs() <= 8.0 * f64::EPSILON)
        {
            return Ok(u_values
                .iter()
                .map(|u| Self::point_on_section(section, u_interpolation, *u))
                .collect());
        }

        if let BladeSurfaceRepresentation::SampledSpanPolynomial {
            span_degree,
            span_breaks,
            cylindrical_coefficients,
            ..
        } = &self.representation
        {
            let upper = span_breaks.partition_point(|value| *value <= span_fraction);
            let interval = upper
                .saturating_sub(1)
                .min(span_breaks.len().saturating_sub(2));
            let width = span_breaks[interval + 1] - span_breaks[interval];
            let t = (span_fraction - span_breaks[interval]) / width;
            let common_u = &sections[0].u;
            let coefficients = &cylindrical_coefficients[interval];
            let mut output = Vec::with_capacity(u_values.len());
            for u in u_values {
                let mut cylindrical = Point3::ZERO;
                for power in (0..=*span_degree as usize).rev() {
                    let coefficient = Self::point_on_samples(
                        common_u,
                        common_u.len(),
                        u_interpolation,
                        *u,
                        |index| {
                            let value = coefficients[power][index];
                            Point3::new(value[0], value[1], value[2])
                        },
                    );
                    cylindrical = cylindrical * t + coefficient;
                }
                output.push(axis.cartesian(cylindrical.x, cylindrical.y, cylindrical.z)?);
            }
            return Ok(output);
        }

        let spans = sections
            .iter()
            .map(|section| section.span_fraction)
            .collect::<Vec<_>>();
        let mut output = Vec::with_capacity(u_values.len());
        let mut frame = None;
        let mut axial = Vec::with_capacity(sections.len());
        let mut radius = Vec::with_capacity(sections.len());
        let mut theta = Vec::with_capacity(sections.len());
        for u in u_values {
            axial.clear();
            radius.clear();
            theta.clear();
            for section in sections {
                let frame = match frame {
                    Some(frame) => frame,
                    None => *frame.insert(axis.frame()?),
                };
                let point = Self::point_on_section(section, u_interpolation, *u);
                let (a, r, t) = axis.cylindrical_in(frame, point);
                axial.push(a);
                radius.push(r);
                theta.push(t);
            }
            for index in 1..theta.len() {
                while theta[index] - theta[index - 1] > PI {
                    theta[index] -= 2.0 * PI;
                }
                while theta[index] - theta[index - 1] < -PI {
                    theta[index] += 2.0 * PI;
                }
            }
            output.push(axis.cartesian(
                Self::cubic(&axial, &spans, span_fraction),
                Self::cubic(&radius, &spans, span_fraction),
                Self::cubic(&theta, &spans, span_fraction),
            )?);
        }
        Ok(output)
    }
}

fn canonicalize(value: Value) -> Value {
    match value {
        Value::Array(values) => Value::Array(values.into_iter().map(canonicalize).collect()),
        Value::Object(values) => {
            let mut entries = values.into_iter().collect::<Vec<_>>();
            entries.sort_by(|left, right| left.0.cmp(&right.0));
            let mut result = Map::new();
            for (key, value) in entries {
                result.insert(key, canonicalize(value));
            }
            Value::Object(result)
        }
        other => other,
    }
}

fn without_telemetry(mut value: Value, remove_hash: bool) -> Value {
    if let Some(object) = value.as_object_mut() {
        if remove_hash {
            object.remove("semantic_sha256");
        }
        if let Some(provenance) = object.get_mut("provenance").and_then(Value::as_object_mut) {
            provenance.remove("telemetry");
        }
    }
    canonicalize(value)
}

fn unwrap_section(
    axis: &Axis,
    section: &BladeSection,
) -> Result<Vec<(f64, f64, f64)>, BladeRowError> {
    let mut values = section
        .points_m
        .iter()
        .map(|point| axis.cylindrical(*point))
        .collect::<Result<Vec<_>, _>>()?;
    for index in 1..values.len() {
        while values[index].2 - values[index - 1].2 > PI {
            values[index].2 -= 2.0 * PI;
        }
        while values[index].2 - values[index - 1].2 < -PI {
            values[index].2 += 2.0 * PI;
        }
    }
    Ok(values)
}

fn orientation(a: (f64, f64), b: (f64, f64), c: (f64, f64)) -> f64 {
    (b.0 - a.0) * (c.1 - a.1) - (b.1 - a.1) * (c.0 - a.0)
}

fn proper_intersection(first: ((f64, f64), (f64, f64)), second: ((f64, f64), (f64, f64))) -> bool {
    let scale = first
        .0
        .0
        .abs()
        .max(first.0.1.abs())
        .max(first.1.0.abs())
        .max(first.1.1.abs())
        .max(second.0.0.abs())
        .max(second.0.1.abs())
        .max(second.1.0.abs())
        .max(second.1.1.abs())
        .max(1.0);
    let epsilon = 64.0 * f64::EPSILON * scale * scale;
    let a = orientation(first.0, first.1, second.0);
    let b = orientation(first.0, first.1, second.1);
    let c = orientation(second.0, second.1, first.0);
    let d = orientation(second.0, second.1, first.1);
    a * b < -epsilon && c * d < -epsilon
}

fn has_self_intersection(points: &[(f64, f64)]) -> bool {
    if points.len() < 4 {
        return false;
    }
    let segment_count = points.len() - 1;
    let mut order = (0..segment_count).collect::<Vec<_>>();
    order.sort_by(|left, right| {
        points[*left]
            .0
            .min(points[*left + 1].0)
            .partial_cmp(&points[*right].0.min(points[*right + 1].0))
            .unwrap_or(Ordering::Equal)
    });
    for (position, first_index) in order.iter().copied().enumerate() {
        let first = (points[first_index], points[first_index + 1]);
        let first_max_x = first.0.0.max(first.1.0);
        let first_min_y = first.0.1.min(first.1.1);
        let first_max_y = first.0.1.max(first.1.1);
        for second_index in order.iter().copied().skip(position + 1) {
            let second = (points[second_index], points[second_index + 1]);
            if second.0.0.min(second.1.0) > first_max_x {
                break;
            }
            if first_index.abs_diff(second_index) <= 1
                || (first_index == 0 && second_index + 1 == segment_count)
            {
                continue;
            }
            let second_min_y = second.0.1.min(second.1.1);
            let second_max_y = second.0.1.max(second.1.1);
            if second_min_y > first_max_y || second_max_y < first_min_y {
                continue;
            }
            if proper_intersection(first, second) {
                return true;
            }
        }
    }
    false
}

impl BladeRowSpec {
    pub fn from_json(text: &str) -> Result<Self, BladeRowError> {
        Ok(serde_json::from_str(text)?)
    }

    pub fn schema() -> Result<Value, BladeRowError> {
        Ok(serde_json::to_value(schema_for!(BladeRowSpec))?)
    }

    pub fn canonical_bytes_without_telemetry(&self) -> Result<Vec<u8>, BladeRowError> {
        Ok(serde_json::to_vec(&without_telemetry(
            serde_json::to_value(self)?,
            false,
        ))?)
    }

    pub fn computed_semantic_sha256(&self) -> Result<String, BladeRowError> {
        let semantic = without_telemetry(serde_json::to_value(self)?, true);
        Ok(hex::encode(Sha256::digest(serde_json::to_vec(&semantic)?)))
    }

    pub fn seal(mut self) -> Result<Self, BladeRowError> {
        self.semantic_sha256.clear();
        self.validate()?;
        self.semantic_sha256 = self.computed_semantic_sha256()?;
        Ok(self)
    }

    pub fn verify_semantic_hash(&self) -> Result<(), BladeRowError> {
        let computed = self.computed_semantic_sha256()?;
        if self.semantic_sha256 != computed {
            return Err(BladeRowError::Invalid(format!(
                "semantic_sha256 mismatch: stored {}, computed {computed}",
                self.semantic_sha256
            )));
        }
        Ok(())
    }

    pub fn validate(&self) -> Result<(), BladeRowError> {
        let invalid = |message: &str| BladeRowError::Invalid(message.to_string());
        if self.schema_version != 1 || self.provenance.schema_version != self.schema_version {
            return Err(invalid("schema_version must be 1 and match provenance"));
        }
        if self.name.trim().is_empty() {
            return Err(invalid("name must not be empty"));
        }
        if self.blade_count == 0 {
            return Err(invalid("blade_count must be positive"));
        }
        if !self.axis.origin_m.is_finite() || !self.axis.unit.is_finite() {
            return Err(invalid("axis coordinates must be finite"));
        }
        if (self.axis.unit.norm() - 1.0).abs() > 1e-12 {
            return Err(invalid("axis.unit must have unit length to 1e-12"));
        }
        if !self.inlet_m.is_finite() || !self.outlet_m.is_finite() || self.outlet_m <= self.inlet_m
        {
            return Err(invalid("inlet_m/outlet_m must be finite and increasing"));
        }
        if let Some(omega) = self.omega_rad_s
            && (!omega.is_finite() || !self.rotating)
        {
            return Err(invalid(
                "omega_rad_s must be finite and is only valid for a rotating row",
            ));
        }
        for (name, curve) in [("hub", &self.hub), ("shroud", &self.shroud)] {
            if curve.points.len() < 2 {
                return Err(BladeRowError::Invalid(format!(
                    "{name} needs at least two points"
                )));
            }
            if curve.points.iter().any(|point| {
                !point.axial_m.is_finite() || !point.radius_m.is_finite() || point.radius_m <= 0.0
            }) || curve
                .points
                .windows(2)
                .any(|pair| pair[1].axial_m <= pair[0].axial_m)
            {
                return Err(BladeRowError::Invalid(format!(
                    "{name} points must be finite, positive-radius, and strictly axial"
                )));
            }
        }
        for axial in self
            .hub
            .points
            .iter()
            .map(|point| point.axial_m)
            .chain(self.shroud.points.iter().map(|point| point.axial_m))
        {
            let hub = self.hub.radius_at(axial).expect("validated hub");
            let shroud = self.shroud.radius_at(axial).expect("validated shroud");
            if shroud <= hub {
                return Err(invalid("shroud radius must exceed hub radius"));
            }
        }
        match self.clearance {
            Clearance::None => {}
            Clearance::Tip { gap_m } | Clearance::Hub { gap_m }
                if !gap_m.is_finite() || gap_m <= 0.0 =>
            {
                return Err(invalid("clearance gap_m must be finite and positive"));
            }
            Clearance::Tip { .. } | Clearance::Hub { .. } => {}
        }
        if self.provenance.branch_id.trim().is_empty()
            || self.provenance.authority.trim().is_empty()
            || self.provenance.extractor_version.trim().is_empty()
        {
            return Err(invalid(
                "provenance branch, authority, and extractor versions are required",
            ));
        }
        if !self.provenance.input_scale_to_m.is_finite() || self.provenance.input_scale_to_m <= 0.0
        {
            return Err(invalid("input_scale_to_m must be finite and positive"));
        }
        let telemetry = &self.provenance.telemetry;
        if !telemetry.python_ocp_extraction_wall_s.is_finite()
            || telemetry.python_ocp_extraction_wall_s < 0.0
            || !telemetry.rust_surface_evaluation_us_per_point.is_finite()
            || telemetry.rust_surface_evaluation_us_per_point < 0.0
            || telemetry.evaluated_points == 0
        {
            return Err(invalid("provenance telemetry is invalid"));
        }
        if self.provenance.sources.is_empty() {
            return Err(invalid("at least one provenance source is required"));
        }
        if self
            .provenance
            .sources
            .windows(2)
            .any(|pair| pair[1].path <= pair[0].path)
        {
            return Err(invalid(
                "provenance sources must be uniquely sorted by path",
            ));
        }
        for source in &self.provenance.sources {
            if source.path.is_empty()
                || source.role.is_empty()
                || source.sha256.len() != 64
                || !source.sha256.bytes().all(|byte| byte.is_ascii_hexdigit())
            {
                return Err(invalid(
                    "every source needs a path, role, and 64-digit SHA-256",
                ));
            }
        }
        let sections = self.blade.sampled_sections()?;
        if sections.len() < 2
            || sections[0].span_fraction.abs() > 1e-12
            || (sections.last().expect("two sections").span_fraction - 1.0).abs() > 1e-12
            || sections
                .windows(2)
                .any(|pair| pair[1].span_fraction <= pair[0].span_fraction)
        {
            return Err(invalid(
                "sampled blade sections must span 0..1 in strict order",
            ));
        }
        let common_u = &sections[0].u;
        if common_u.len() < 5
            || common_u[0] != 0.0
            || *common_u.last().expect("five u values") != 1.0
            || common_u.windows(2).any(|pair| pair[1] <= pair[0])
        {
            return Err(invalid("section u must increase strictly from 0 to 1"));
        }
        if let BladeSurfaceRepresentation::SampledSpanPolynomial {
            span_degree,
            span_breaks,
            cylindrical_coefficients,
            ..
        } = &self.blade.representation
        {
            if !(1..=15).contains(span_degree)
                || span_breaks.len() != sections.len()
                || span_breaks
                    .iter()
                    .zip(sections)
                    .any(|(span, section)| span != &section.span_fraction)
                || cylindrical_coefficients.len() + 1 != sections.len()
            {
                return Err(invalid(
                    "span polynomial needs degree 1..15 and one interval per section pair",
                ));
            }
            for (interval, coefficients) in cylindrical_coefficients.iter().enumerate() {
                if coefficients.len() != *span_degree as usize + 1
                    || coefficients.iter().any(|power| {
                        power.len() != common_u.len()
                            || power.iter().flatten().any(|value| !value.is_finite())
                    })
                {
                    return Err(invalid(
                        "span polynomial coefficient dimensions or values are invalid",
                    ));
                }
                for point_index in 0..common_u.len() {
                    let start = coefficients[0][point_index];
                    let start_point = self.axis.cartesian(start[0], start[1], start[2])?;
                    let end = coefficients.iter().fold([0.0; 3], |mut sum, power| {
                        for axis in 0..3 {
                            sum[axis] += power[point_index][axis];
                        }
                        sum
                    });
                    let end_point = self.axis.cartesian(end[0], end[1], end[2])?;
                    if (start_point - sections[interval].points_m[point_index]).norm() > 1e-8
                        || (end_point - sections[interval + 1].points_m[point_index]).norm() > 1e-8
                    {
                        return Err(invalid(
                            "span polynomial endpoints must reproduce authority sections",
                        ));
                    }
                }
            }
        }
        for section in sections {
            if section.u != *common_u || section.points_m.len() != common_u.len() {
                return Err(invalid(
                    "all sections must use one common u and matching point counts",
                ));
            }
            if !section.points_m.iter().all(|point| point.is_finite()) {
                return Err(invalid("section points must be finite"));
            }
            let last = common_u.len() - 1;
            if section.leading_edge_index >= common_u.len()
                || section.trailing_edge_indices != [0, last]
                || (common_u[section.leading_edge_index] - 0.5).abs() > 1e-12
            {
                return Err(invalid(
                    "LE must be u=0.5 and TE anchors must be u=0 and u=1",
                ));
            }
            let unwrapped = unwrap_section(&self.axis, section)?;
            let axial = unwrapped.iter().map(|point| point.0).collect::<Vec<_>>();
            let minimum = axial.iter().copied().fold(f64::INFINITY, f64::min);
            let maximum = axial.iter().copied().fold(f64::NEG_INFINITY, f64::max);
            let chord = (maximum - minimum).max(1e-12);
            let anchor_tolerance = 0.05 * chord + 1e-10;
            let leading_axial = axial[section.leading_edge_index];
            let trailing_axial = 0.5 * (axial[0] + axial[last]);
            if leading_axial > minimum + anchor_tolerance
                || trailing_axial < maximum - anchor_tolerance
                || trailing_axial <= leading_axial + 0.5 * chord
            {
                return Err(invalid("LE/TE anchor identity is inconsistent"));
            }
            let side_a_mean = unwrapped[..=section.leading_edge_index]
                .iter()
                .map(|point| point.2)
                .sum::<f64>()
                / (section.leading_edge_index + 1) as f64;
            let side_b_mean = unwrapped[section.leading_edge_index..]
                .iter()
                .map(|point| point.2)
                .sum::<f64>()
                / (common_u.len() - section.leading_edge_index) as f64;
            if side_a_mean > side_b_mean + 1e-10 {
                return Err(invalid("blade side identity swapped"));
            }
            let planar = unwrapped
                .iter()
                .map(|point| (point.0, point.1 * point.2))
                .collect::<Vec<_>>();
            if has_self_intersection(&planar) {
                return Err(invalid("blade section self-intersects"));
            }
            for point in section.points_m.iter().step_by(32) {
                let (point_axial, radius, _) = self.axis.cylindrical(*point)?;
                let hub = self.hub.radius_at(point_axial).expect("validated hub");
                let shroud = self
                    .shroud
                    .radius_at(point_axial)
                    .expect("validated shroud");
                if radius < hub - 5e-6 || radius > shroud + 5e-6 {
                    return Err(invalid("blade point lies outside hub/shroud authority"));
                }
            }
        }
        if !self.semantic_sha256.is_empty()
            && (self.semantic_sha256.len() != 64
                || !self
                    .semantic_sha256
                    .bytes()
                    .all(|byte| byte.is_ascii_hexdigit()))
        {
            return Err(invalid("semantic_sha256 must be empty or 64 hex digits"));
        }
        Ok(())
    }
}

pub fn blade_row_spec_schema() -> Result<Value, BladeRowError> {
    BladeRowSpec::schema()
}

pub fn synthetic_cascade_schema() -> Result<Value, BladeRowError> {
    SyntheticCascade::schema()
}

#[cfg(test)]
mod tests {
    use super::*;
    use approx::assert_relative_eq;

    #[test]
    fn vector_and_cylindrical_round_trip() {
        let point = Point3::new(1.2, -0.7, 3.4);
        let round_trip = Cylindrical::from_cartesian(point).to_cartesian();
        assert_relative_eq!(round_trip.x, point.x, epsilon = 1e-15);
        assert_relative_eq!(round_trip.y, point.y, epsilon = 1e-15);
        assert_eq!(round_trip.z, point.z);
    }

    #[test]
    fn natural_spline_reproduces_linear_data() {
        let spline = CubicSpline::natural(vec![0.0, 1.0, 2.0], vec![1.0, 3.0, 5.0]).unwrap();
        assert_relative_eq!(spline.evaluate(0.25), 1.5, epsilon = 1e-14);
        assert_relative_eq!(spline.evaluate(1.75), 4.5, epsilon = 1e-14);
    }

    #[test]
    fn meridional_coordinate_is_exact_at_constant_radius() {
        let m_prime = meridional_prime(&[(0.0, 2.0), (1.0, 2.0), (3.0, 2.0)]).unwrap();
        assert_eq!(m_prime, vec![0.0, 0.5, 1.5]);
    }

    fn example_row(extraction_wall_s: f64) -> BladeRowSpec {
        let section = |span_fraction: f64, radius: f64| {
            let point = |axial: f64, theta: f64| {
                Point3::new(radius * theta.cos(), radius * theta.sin(), axial)
            };
            BladeSection {
                span_fraction,
                u: vec![0.0, 0.25, 0.5, 0.75, 1.0],
                points_m: vec![
                    point(1.0, 0.0),
                    point(0.5, -0.1),
                    point(0.0, 0.0),
                    point(0.5, 0.1),
                    point(1.0, 0.0),
                ],
                leading_edge_index: 2,
                trailing_edge_indices: [0, 4],
            }
        };
        BladeRowSpec {
            schema_version: 1,
            semantic_sha256: String::new(),
            name: "example".to_string(),
            axis: Axis {
                origin_m: Point3::ZERO,
                unit: Point3::new(0.0, 0.0, 1.0),
            },
            blade_count: 12,
            rotating: true,
            omega_rad_s: Some(100.0),
            inlet_m: -1.0,
            outlet_m: 2.0,
            hub: MeridionalCurve {
                interpolation: CurveInterpolation::Linear,
                points: vec![
                    MeridionalPoint {
                        axial_m: -1.0,
                        radius_m: 0.5,
                    },
                    MeridionalPoint {
                        axial_m: 2.0,
                        radius_m: 0.5,
                    },
                ],
            },
            shroud: MeridionalCurve {
                interpolation: CurveInterpolation::Linear,
                points: vec![
                    MeridionalPoint {
                        axial_m: -1.0,
                        radius_m: 2.0,
                    },
                    MeridionalPoint {
                        axial_m: 2.0,
                        radius_m: 2.0,
                    },
                ],
            },
            blade: BladeSurface {
                representation: BladeSurfaceRepresentation::SampledCubicLoft {
                    u_interpolation: SectionInterpolation::Linear,
                    span_interpolation: SpanInterpolation::CubicHermite,
                },
                sections: vec![section(0.0, 1.0), section(0.5, 1.2), section(1.0, 1.5)],
            },
            clearance: Clearance::Tip { gap_m: 0.5 },
            units: Units {
                length: LengthUnit::Metre,
                angle: AngleUnit::Radian,
                angular_velocity: AngularVelocityUnit::RadianPerSecond,
            },
            provenance: GeometryProvenance {
                sources: vec![SourceFile {
                    path: "source.step".to_string(),
                    sha256: "a".repeat(64),
                    role: "authority".to_string(),
                }],
                branch_id: "branch".to_string(),
                authority: "test".to_string(),
                extractor_version: "test-1".to_string(),
                schema_version: 1,
                input_length_unit: "m".to_string(),
                input_scale_to_m: 1.0,
                telemetry: ExtractionTelemetry {
                    python_ocp_extraction_wall_s: extraction_wall_s,
                    rust_surface_evaluation_us_per_point: 1.0,
                    evaluated_points: 10,
                },
            },
        }
    }

    fn synthetic_case() -> SyntheticCascade {
        SyntheticCascade {
            schema_version: 1,
            semantic_sha256: String::new(),
            name: "synthetic-cascade".to_string(),
            chord_m: 0.1,
            thickness_ratio: 0.12,
            trailing_edge_thickness_m: 0.0,
            max_camber_ratio: None,
            max_camber_position: None,
            stagger_deg: 30.0,
            pitch_m: 0.08,
            inlet_station_m: -0.105,
            outlet_station_m: 0.205,
            extrusion_thickness_m: 0.002,
            length_unit: LengthUnit::Metre,
            source: AnalyticSectionSource {
                formula: "opengrid_cosine_naca_class".to_string(),
                version: "1".to_string(),
                authority: "OpenGrid M3a public analytic authority".to_string(),
            },
        }
    }

    fn finite_te_synthetic_case() -> SyntheticCascade {
        SyntheticCascade {
            schema_version: 1,
            semantic_sha256: String::new(),
            name: "synthetic-cascade-finite-te".to_string(),
            chord_m: 0.1,
            thickness_ratio: 0.12,
            trailing_edge_thickness_m: 0.000252,
            max_camber_ratio: None,
            max_camber_position: None,
            stagger_deg: 30.0,
            pitch_m: 0.08,
            inlet_station_m: -0.105,
            outlet_station_m: 0.205,
            extrusion_thickness_m: 0.002,
            length_unit: LengthUnit::Metre,
            source: AnalyticSectionSource {
                formula: "naca_four_digit_symmetric_open_te".to_string(),
                version: "1".to_string(),
                authority: "OpenGrid M3 finite-TE qualification authority (D12)".to_string(),
            },
        }
    }

    #[test]
    fn sampled_surface_is_exact_at_source_knots() {
        let spec = example_row(1.0).seal().unwrap();
        let u = [0.0, 0.25, 0.5, 0.75, 1.0];
        let evaluated = spec.blade.evaluate(&spec.axis, 0.5, &u).unwrap();
        assert_eq!(evaluated, spec.blade.sections[1].points_m);
    }

    #[test]
    fn cubic_surface_preserves_common_side_identity_between_knots() {
        let spec = example_row(1.0).seal().unwrap();
        let point = spec.blade.evaluate(&spec.axis, 0.25, &[0.25]).unwrap()[0];
        let (_, radius, theta) = spec.axis.cylindrical(point).unwrap();
        assert!(radius > 1.0 && radius < 1.2);
        assert_relative_eq!(theta, -0.1, epsilon = 1e-14);
    }

    #[test]
    fn prepared_points_are_the_extended_evaluation_bit_for_bit() {
        let turned = |theta_offset: f64, interpolation: SectionInterpolation| {
            let mut spec = example_row(1.0);
            spec.blade.representation = BladeSurfaceRepresentation::SampledCubicLoft {
                u_interpolation: interpolation,
                span_interpolation: SpanInterpolation::CubicHermite,
            };
            spec.blade.sections = (0..6)
                .map(|k| {
                    let mut section = spec.blade.sections[k % 3].clone();
                    section.span_fraction = k as f64 / 5.0;
                    for point in &mut section.points_m {
                        let (axial, radius, theta) = spec.axis.cylindrical(*point).unwrap();
                        let theta = theta + theta_offset + 0.03 * k as f64;
                        *point = spec.axis.cartesian(axial, radius, theta).unwrap();
                    }
                    section
                })
                .collect();
            spec
        };
        for (offset, windowed) in [(0.4, true), (PI - 0.05, false)] {
            for interpolation in [
                SectionInterpolation::Linear,
                SectionInterpolation::CubicHermite,
            ] {
                let spec = turned(offset, interpolation);
                let prepared = spec.blade.prepare(&spec.axis);
                assert_eq!(prepared.windowed, windowed, "offset {offset}");
                for i in 0..=40 {
                    for j in -3..=43 {
                        let (u, v) = (i as f64 / 40.0, j as f64 / 40.0 + 1e-3);
                        for v in [v, (j as f64 / 5.0).min(1.0)] {
                            let general = spec.blade.evaluate_extended(&spec.axis, v, &[u]);
                            let prepared = spec.blade.point_extended(&spec.axis, &prepared, v, u);
                            match (general, prepared) {
                                (Ok(general), Ok(point)) => assert_eq!(
                                    [general[0].x, general[0].y, general[0].z].map(f64::to_bits),
                                    [point.x, point.y, point.z].map(f64::to_bits),
                                    "u {u} v {v}"
                                ),
                                (Err(general), Err(error)) => {
                                    assert_eq!(general.to_string(), error.to_string())
                                }
                                (general, prepared) => panic!("{general:?} vs {prepared:?}"),
                            }
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn span_polynomial_reproduces_sparse_authority_sections() {
        let mut spec = example_row(1.0);
        let breaks = spec
            .blade
            .sections
            .iter()
            .map(|section| section.span_fraction)
            .collect::<Vec<_>>();
        let coefficients = spec
            .blade
            .sections
            .windows(2)
            .map(|pair| {
                let endpoints = pair
                    .iter()
                    .map(|section| {
                        section
                            .points_m
                            .iter()
                            .map(|point| {
                                let (axial, radius, theta) = spec.axis.cylindrical(*point).unwrap();
                                [axial, radius, theta]
                            })
                            .collect::<Vec<_>>()
                    })
                    .collect::<Vec<_>>();
                vec![
                    endpoints[0].clone(),
                    endpoints[0]
                        .iter()
                        .zip(&endpoints[1])
                        .map(|(start, end)| {
                            [end[0] - start[0], end[1] - start[1], end[2] - start[2]]
                        })
                        .collect(),
                ]
            })
            .collect();
        spec.blade.representation = BladeSurfaceRepresentation::SampledSpanPolynomial {
            u_interpolation: SectionInterpolation::Linear,
            span_degree: 1,
            span_breaks: breaks,
            cylindrical_coefficients: coefficients,
        };
        let spec = spec.seal().unwrap();
        let point = spec.blade.evaluate(&spec.axis, 0.25, &[0.25]).unwrap()[0];
        let (_, radius, theta) = spec.axis.cylindrical(point).unwrap();
        assert_relative_eq!(radius, 1.1, epsilon = 1e-14);
        assert_relative_eq!(theta, -0.1, epsilon = 1e-14);
    }

    #[test]
    fn semantic_hash_excludes_runtime_telemetry() {
        let first = example_row(1.0).seal().unwrap();
        let second = example_row(99.0).seal().unwrap();
        assert_eq!(first.semantic_sha256, second.semantic_sha256);
        first.verify_semantic_hash().unwrap();
    }

    #[test]
    fn json_floats_parse_to_the_correctly_rounded_value() {
        // D39: lsrr-s1 span coefficients that serde_json's default parse reads one ulp off.
        for token in ["4.880929030779867e-10", "6.664949599442112e-10"] {
            let parsed = serde_json::from_str::<f64>(token).unwrap();
            assert_eq!(parsed.to_bits(), token.parse::<f64>().unwrap().to_bits());
        }
    }

    #[test]
    fn generated_schema_owns_blade_row_shape() {
        let schema = blade_row_spec_schema().unwrap();
        let required = schema["required"].as_array().unwrap();
        assert!(required.iter().any(|value| value == "blade"));
        assert!(schema["$defs"]["BladeSurfaceRepresentation"].is_object());
    }

    #[test]
    fn generated_synthetic_schema_names_both_formula_variants() {
        let schema = synthetic_cascade_schema().unwrap();
        let encoded = serde_json::to_string(&schema).unwrap();
        assert!(encoded.contains("opengrid_cosine_naca_class"));
        assert!(encoded.contains("naca_four_digit_symmetric_open_te"));
        assert!(encoded.contains("opengrid_028_cambered_cosine_class"));
    }

    fn cambered_case() -> SyntheticCascade {
        SyntheticCascade {
            schema_version: 1,
            semantic_sha256: String::new(),
            name: "synthetic-cascade-cambered-vane".to_string(),
            chord_m: 0.1,
            thickness_ratio: 0.12,
            trailing_edge_thickness_m: 0.0,
            max_camber_ratio: Some(0.08),
            max_camber_position: Some(0.5),
            stagger_deg: 25.0,
            pitch_m: 0.08,
            inlet_station_m: -0.105,
            outlet_station_m: 0.205,
            extrusion_thickness_m: 0.002,
            length_unit: LengthUnit::Metre,
            source: AnalyticSectionSource {
                formula: "opengrid_028_cambered_cosine_class".to_string(),
                version: "1".to_string(),
                authority: "OpenGrid order 028 frozen cambered vane (definition SHA-256 f49acda7d71fa0ee66b80142992ee9a4184b162bf6f6f5879a1b043674b57546)".to_string(),
            },
        }
    }

    #[test]
    fn cambered_vane_is_closed_cambered_and_oriented() {
        let case = cambered_case().seal().unwrap();
        println!("cambered vane semantic_sha256 {}", case.semantic_sha256);
        case.verify_semantic_hash().unwrap();
        let geometry = case.geometry_report(4097).unwrap();
        assert!(geometry.endpoint_separation_m <= 1.0e-15);
        assert!(geometry.leading_edge_identity_error_m <= 1.0e-15);
        assert!(geometry.pressure_side_is_lower && geometry.suction_side_is_upper);
        assert!(geometry.clockwise && geometry.simple);
        // Mid-chord: the camber line sits 0.08 c above the chord, the pressure side 0.02 c above.
        let mid = case.local_coordinates(case.section_point(0.25));
        assert!(
            (mid[0] - 0.05).abs() < 1e-15 && (mid[1] - 0.002).abs() < 1e-15,
            "{mid:?}"
        );

        let mut symmetric = cambered_case();
        symmetric.max_camber_ratio = None;
        assert!(symmetric.validate().is_err());
        let mut moved = cambered_case();
        moved.max_camber_position = Some(0.4);
        assert!(moved.validate().is_err());
        let mut stray = finite_te_synthetic_case();
        stray.max_camber_ratio = Some(0.08);
        assert!(stray.validate().is_err());
    }

    #[test]
    fn synthetic_section_is_closed_smooth_and_hash_stable() {
        let first = synthetic_case().seal().unwrap();
        let second = synthetic_case().seal().unwrap();
        assert_eq!(first.semantic_sha256, second.semantic_sha256);
        assert_eq!(
            first.semantic_sha256,
            "3ca514d35fc47cd31a6580e9705964e82321905b1f7952de3894dac92282dfc1"
        );
        first.verify_semantic_hash().unwrap();
        let start = first.section_point(0.0);
        let end = first.section_point(1.0);
        assert!((start - end).norm() < 1e-15);
        let (minimum, maximum) = first.bounds(4096);
        assert!(first.inlet_station_m <= minimum[0] - first.chord_m);
        assert!(first.outlet_station_m >= maximum[0] + first.chord_m);
        assert!(maximum[1] < 0.5 * first.pitch_m);
        assert!(minimum[1] > -0.5 * first.pitch_m);
    }

    #[test]
    fn finite_te_authority_has_exact_endpoints_flat_closure_and_orientation() {
        let first = finite_te_synthetic_case().seal().unwrap();
        let second = finite_te_synthetic_case().seal().unwrap();
        assert_eq!(first.semantic_sha256, second.semantic_sha256);
        assert_eq!(
            first.semantic_sha256,
            "3786ef28b20eca5d3dff5341f82abebfd876a9bc649f912f96626f7044561357"
        );
        first.verify_semantic_hash().unwrap();

        let geometry = first.geometry_report(4097).unwrap();
        assert_relative_eq!(
            geometry.analytic_trailing_edge_thickness_m,
            0.000252,
            epsilon = 1.0e-15
        );
        assert_relative_eq!(geometry.endpoint_separation_m, 0.000252, epsilon = 1.0e-15);
        assert_relative_eq!(geometry.closure_length_m, 0.000252, epsilon = 1.0e-15);
        assert!(geometry.closure_flatness_error_m <= 1.0e-15);
        assert!(geometry.leading_edge_identity_error_m <= 1.0e-15);
        assert!(geometry.pressure_side_is_lower);
        assert!(geometry.suction_side_is_upper);
        assert!(geometry.clockwise);
        assert!(geometry.simple);
        assert!(geometry.minimum_pitch_clearance_m > 0.0);
        assert!(geometry.inlet_offset_m >= first.chord_m);
        assert!(geometry.outlet_offset_m >= first.chord_m);

        let lower = first.section_point(0.0);
        let upper = first.section_point(1.0);
        assert!((upper - lower).norm() > 0.0);
        let sample = first.sample(129).unwrap();
        assert_eq!(sample.trailing_edge_closure_m, [upper, lower]);
        assert_eq!(sample.closed_loop_points_m.last(), Some(&lower));
        assert_eq!(sample.closed_loop_points_m.len(), 130);
    }

    #[test]
    fn finite_te_authority_rejects_formula_drift() {
        let mut wrong_version = finite_te_synthetic_case();
        wrong_version.source.version = "2".to_string();
        assert!(wrong_version.validate().is_err());

        let mut wrong_thickness = finite_te_synthetic_case();
        wrong_thickness.trailing_edge_thickness_m = 0.000251;
        assert!(wrong_thickness.validate().is_err());

        let mut unknown_formula = finite_te_synthetic_case();
        unknown_formula.source.formula = "unknown".to_string();
        assert!(unknown_formula.validate().is_err());
    }
}
