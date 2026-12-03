//! Stream surfaces of revolution, their conformal `(m′, θ)` planes and the blade section on each
//! (`algorithm-3d.md` §1, §2).

use std::f64::consts::PI;
use std::sync::Arc;

use opengrid_geom::{BladeRowSpec, Clearance, Point3, PreparedSurface, sin_cos};
use opengrid_topo::StationSpec;

use super::StackError;
use crate::conventional::{MeridianBreak, OhError, OhSection, WallCurve};
use crate::planar::Point;

/// Newton on the span parameter of the blade surface: forward-difference step, step clamp,
/// residual tolerance (m) and the span range searched.
pub const NEWTON_STEP: f64 = 1e-7;
pub const NEWTON_CLAMP: f64 = 0.02;
pub const NEWTON_TOLERANCE_M: f64 = 1e-14;
pub const NEWTON_SPAN_RANGE: [f64; 2] = [-0.045, 1.045];
const NEWTON_ITERATIONS: usize = 30;

/// Piecewise-linear interpolation, constant beyond the ends.
fn interp(x: f64, xs: &[f64], ys: &[f64]) -> f64 {
    let n = xs.len();
    if x <= xs[0] {
        return ys[0];
    }
    if x >= xs[n - 1] {
        return ys[n - 1];
    }
    let k = xs.partition_point(|v| *v <= x);
    let (a, b) = (k - 1, k);
    let t = (x - xs[a]) / (xs[b] - xs[a]);
    ys[a] + t * (ys[b] - ys[a])
}

/// The family of stream surfaces between the blade's root and tip: on the union of the hub and
/// shroud breakpoints `r(z, η) = root(z) + η (tip(z) − root(z))`, root = hub + hub gap, tip =
/// shroud − tip gap, linear in `z` and constant beyond the ends.
#[derive(Debug, Clone, PartialEq)]
pub struct StreamFamily {
    pub axial_m: Vec<f64>,
    pub root_m: Vec<f64>,
    pub tip_m: Vec<f64>,
}

impl StreamFamily {
    pub fn new(spec: &BladeRowSpec) -> Self {
        let hz: Vec<f64> = spec.hub.points.iter().map(|p| p.axial_m).collect();
        let hr: Vec<f64> = spec.hub.points.iter().map(|p| p.radius_m).collect();
        let sz: Vec<f64> = spec.shroud.points.iter().map(|p| p.axial_m).collect();
        let sr: Vec<f64> = spec.shroud.points.iter().map(|p| p.radius_m).collect();
        let mut axial: Vec<f64> = hz.iter().chain(sz.iter()).copied().collect();
        axial.sort_by(f64::total_cmp);
        axial.dedup();
        let (tip_gap, hub_gap) = match spec.clearance {
            Clearance::Tip { gap_m } => (gap_m, 0.0),
            Clearance::Hub { gap_m } => (0.0, gap_m),
            Clearance::None => (0.0, 0.0),
        };
        let root_m = axial
            .iter()
            .map(|z| interp(*z, &hz, &hr) + hub_gap)
            .collect();
        let tip_m = axial
            .iter()
            .map(|z| interp(*z, &sz, &sr) - tip_gap)
            .collect();
        Self {
            axial_m: axial,
            root_m,
            tip_m,
        }
    }

    pub fn radius(&self, z: f64, eta: f64) -> f64 {
        let a = interp(z, &self.axial_m, &self.root_m);
        let b = interp(z, &self.axial_m, &self.tip_m);
        a + eta * (b - a)
    }

    /// Blade height `tip − root` at `z`.
    pub fn height(&self, z: f64) -> f64 {
        interp(z, &self.axial_m, &self.tip_m) - interp(z, &self.axial_m, &self.root_m)
    }

    /// Smallest blade height on `[z0, z1]` (the breakpoints inside and both ends).
    pub fn min_height(&self, z0: f64, z1: f64) -> f64 {
        let mut h = self.height(z0).min(self.height(z1));
        for &z in &self.axial_m {
            if z > z0 && z < z1 {
                h = h.min(self.height(z));
            }
        }
        h
    }

    /// The larger slope change `|Δ(dr/dz)|` of the root and the tip (the endwalls, offset by any
    /// clearance) at breakpoint `z`.
    pub fn endwall_slope_change(&self, z: f64) -> f64 {
        Self::slope_change_in(&self.endwall_breaks(), z)
    }

    /// The breaks of the root and the tip surfaces (η 0 and 1).
    pub fn endwall_breaks(&self) -> [Vec<(f64, f64, f64, f64)>; 2] {
        [0.0, 1.0].map(|end| self.surface(end).breaks())
    }

    /// [`StreamFamily::endwall_slope_change`] on the family's [`StreamFamily::endwall_breaks`].
    pub fn slope_change_in(endwalls: &[Vec<(f64, f64, f64, f64)>; 2], z: f64) -> f64 {
        let change = |breaks: &[(f64, f64, f64, f64)]| {
            breaks
                .iter()
                .find(|b| b.0 == z)
                .map_or(0.0, |(_, _, before, after)| (after - before).abs())
        };
        change(&endwalls[0]).max(change(&endwalls[1]))
    }

    pub fn surface(&self, eta: f64) -> StreamSurface {
        let r: Vec<f64> = self
            .root_m
            .iter()
            .zip(&self.tip_m)
            .map(|(a, b)| a + eta * (b - a))
            .collect();
        let mut m = vec![0.0; r.len()];
        for k in 1..r.len() {
            m[k] = m[k - 1] + piece_dm(self.axial_m[k] - self.axial_m[k - 1], r[k - 1], r[k]);
        }
        StreamSurface {
            eta,
            z: self.axial_m.clone(),
            r,
            m,
        }
    }
}

#[inline]
fn ln1p_over(x: f64) -> f64 {
    if x.abs() < 1e-9 {
        1.0 - 0.5 * x
    } else {
        x.ln_1p() / x
    }
}

#[inline]
fn expm1_over(y: f64) -> f64 {
    if y.abs() < 1e-9 {
        1.0 + 0.5 * y
    } else {
        y.exp_m1() / y
    }
}

/// `m′` over a linear meridian piece of axial length `dz` from radius `r0` to `r1`.
fn piece_dm(dz: f64, r0: f64, r1: f64) -> f64 {
    if dz <= 0.0 {
        return 0.0;
    }
    let b = (r1 - r0) / dz;
    let l = (1.0 + b * b).sqrt();
    l * dz / r0 * ln1p_over(b * dz / r0)
}

/// One stream surface: its meridian as linear pieces with the cumulative `m′ = ∫ ds / r`.
#[derive(Debug, Clone, PartialEq)]
pub struct StreamSurface {
    pub eta: f64,
    z: Vec<f64>,
    r: Vec<f64>,
    m: Vec<f64>,
}

impl StreamSurface {
    pub fn r_of_z(&self, z: f64) -> f64 {
        interp(z, &self.z, &self.r)
    }

    /// The meridian's breaks: every breakpoint `(z, r, dr/dz before, dr/dz after)` where the slope
    /// changes, the ends included (the meridian is constant beyond them).
    pub fn breaks(&self) -> Vec<(f64, f64, f64, f64)> {
        let n = self.z.len();
        let slope = |k: usize| (self.r[k + 1] - self.r[k]) / (self.z[k + 1] - self.z[k]);
        (0..n)
            .map(|k| {
                let before = if k == 0 { 0.0 } else { slope(k - 1) };
                let after = if k + 1 == n { 0.0 } else { slope(k) };
                (self.z[k], self.r[k], before, after)
            })
            .filter(|(_, _, before, after)| before != after)
            .collect()
    }

    pub fn m_of_z(&self, z: f64) -> f64 {
        let n = self.z.len();
        if z <= self.z[0] {
            return self.m[0] - (self.z[0] - z) / self.r[0];
        }
        if z >= self.z[n - 1] {
            return self.m[n - 1] + (z - self.z[n - 1]) / self.r[n - 1];
        }
        let k = self.z.partition_point(|v| *v <= z) - 1;
        let dz = z - self.z[k];
        let b = (self.r[k + 1] - self.r[k]) / (self.z[k + 1] - self.z[k]);
        let l = (1.0 + b * b).sqrt();
        self.m[k] + l * dz / self.r[k] * ln1p_over(b * dz / self.r[k])
    }

    pub fn z_of_m(&self, m: f64) -> f64 {
        let n = self.z.len();
        if m <= self.m[0] {
            return self.z[0] - (self.m[0] - m) * self.r[0];
        }
        if m >= self.m[n - 1] {
            return self.z[n - 1] + (m - self.m[n - 1]) * self.r[n - 1];
        }
        let k = self.m.partition_point(|v| *v <= m) - 1;
        let dm = m - self.m[k];
        let b = (self.r[k + 1] - self.r[k]) / (self.z[k + 1] - self.z[k]);
        let l = (1.0 + b * b).sqrt();
        let y = b * dm / l;
        self.z[k] + self.r[k] * dm / l * expm1_over(y)
    }
}

/// `x` wrapped into `[−π, π]`.
pub fn wrap_pi(x: f64) -> f64 {
    let mut y = x % (2.0 * PI);
    if y > PI {
        y -= 2.0 * PI;
    } else if y < -PI {
        y += 2.0 * PI;
    }
    y
}

/// The conformal plane of one surface at scale `r_ref`: `s = z0 + r_ref (m′(z) − m′(z0))`,
/// `t = r_ref θ`, `θ` unwrapped about `theta_ref`.
#[derive(Debug, Clone, PartialEq)]
pub struct PlaneMap {
    pub surface: StreamSurface,
    pub r_ref: f64,
    pub z0: f64,
    m0: f64,
    pub theta_ref: f64,
}

impl PlaneMap {
    pub fn new(surface: StreamSurface, r_ref: f64, z0: f64, theta_ref: f64) -> Self {
        let m0 = surface.m_of_z(z0);
        Self {
            surface,
            r_ref,
            z0,
            m0,
            theta_ref,
        }
    }

    pub fn s_of_z(&self, z: f64) -> f64 {
        self.z0 + self.r_ref * (self.surface.m_of_z(z) - self.m0)
    }

    /// A point on (or near) the surface in the plane.
    pub fn forward(&self, p: Point3) -> Point {
        let theta = self.theta_ref + wrap_pi(p.y.atan2(p.x) - self.theta_ref);
        [self.s_of_z(p.z), self.r_ref * theta]
    }

    /// A plane point back on the surface.
    pub fn inverse(&self, q: Point) -> Point3 {
        let z = self.surface.z_of_m(self.m0 + (q[0] - self.z0) / self.r_ref);
        let r = self.surface.r_of_z(z);
        let (sine, cosine) = sin_cos(q[1] / self.r_ref);
        Point3::new(r * cosine, r * sine, z)
    }
}

/// The blade surface of a sealed spec, evaluated in `(u, v)` and on its stream family.
#[derive(Debug, Clone)]
pub struct BladeRow {
    pub spec: BladeRowSpec,
    /// The stored section parameters; every span section has a vertex at each.
    pub u: Vec<f64>,
    pub leading_edge: usize,
    pub family: StreamFamily,
    surface: PreparedSurface,
}

impl BladeRow {
    /// The row of a sealed spec whose machine axis is `+z` through the origin.
    pub fn new(spec: BladeRowSpec) -> Result<Self, StackError> {
        spec.verify_semantic_hash()
            .map_err(|error| StackError::Spec(error.to_string()))?;
        let axis = &spec.axis;
        if axis.unit != Point3::new(0.0, 0.0, 1.0) || axis.origin_m != Point3::ZERO {
            return Err(StackError::Spec(
                "the stacked row needs the machine axis +z through the origin".into(),
            ));
        }
        let first = spec
            .blade
            .sections
            .first()
            .ok_or_else(|| StackError::Spec("the blade has no section".into()))?;
        let (u, leading_edge) = (first.u.clone(), first.leading_edge_index);
        spec.blade
            .evaluate_extended(axis, 0.5, &[0.5])
            .map_err(|error| StackError::Spec(error.to_string()))?;
        let family = StreamFamily::new(&spec);
        let surface = spec.blade.prepare(axis);
        Ok(Self {
            spec,
            u,
            leading_edge,
            family,
            surface,
        })
    }

    /// The blade point `P(u, v)` (span pieces extrapolated beyond `[0, 1]`).
    pub fn point(&self, u: f64, v: f64) -> Result<Point3, OhError> {
        self.spec
            .blade
            .point_extended(&self.spec.axis, &self.surface, v, u.clamp(0.0, 1.0))
            .map_err(|error| OhError::InvalidSection(error.to_string()))
    }

    /// The blade point at `u` on stream surface `eta`, by Newton on the span parameter from `v0`,
    /// and its span parameter.
    pub fn on_surface(&self, u: f64, eta: f64, v0: f64) -> Result<(Point3, f64), OhError> {
        let f = |v: f64| -> Result<(f64, Point3), OhError> {
            let p = self.point(u, v)?;
            Ok((p.x.hypot(p.y) - self.family.radius(p.z, eta), p))
        };
        let mut v = v0;
        let (mut fv, mut p) = f(v)?;
        for _ in 0..NEWTON_ITERATIONS {
            if fv.abs() <= NEWTON_TOLERANCE_M {
                break;
            }
            let (f2, _) = f(v + NEWTON_STEP)?;
            let d = (f2 - fv) / NEWTON_STEP;
            if d.abs() < 1e-12 {
                break;
            }
            let dv = (-fv / d).clamp(-NEWTON_CLAMP, NEWTON_CLAMP);
            v = (v + dv).clamp(NEWTON_SPAN_RANGE[0], NEWTON_SPAN_RANGE[1]);
            (fv, p) = f(v)?;
            if dv.abs() < 1e-15 {
                break;
            }
        }
        Ok((p, v))
    }

    /// θ of the mid-span LE: the unwrapping reference of every span.
    pub fn theta_reference(&self) -> Result<f64, OhError> {
        let (p, _) = self.on_surface(self.u[self.leading_edge], 0.5, 0.5)?;
        Ok(p.y.atan2(p.x))
    }
}

/// The wall of one span: the blade cut by stream surface `eta`, mapped into its plane. Every
/// evaluation repeats the Newton solve, so every wall node lies on the spec surface.
struct StreamCut {
    blade: Arc<BladeRow>,
    eta: f64,
    map: PlaneMap,
}

impl WallCurve for StreamCut {
    fn point(&self, u: f64) -> Result<Point, OhError> {
        let (p, _) = self.blade.on_surface(u, self.eta, self.eta)?;
        Ok(self.map.forward(p))
    }
}

/// The row's frame shared by every span: axial stations, the θ reference and the planar origin.
#[derive(Debug, Clone)]
pub struct RowFrame {
    pub blade: Arc<BladeRow>,
    pub z_in_m: f64,
    pub z_out_m: f64,
    pub interior_stations_m: Vec<f64>,
    pub theta_ref: f64,
    pub z0_m: f64,
    /// The periodic line's angle at the inlet and outlet stations, where an explicit station
    /// fixes it (a machine interface).
    pub station_theta_rad: [Option<f64>; 2],
}

impl RowFrame {
    /// The stations of `stations` (`source`: the spec's, each moved to at least that many axial
    /// chords clear of the blade at every probe span; `explicit`: as given, refused unless clear of
    /// the blade), the θ reference and `z0 = 0`.
    pub fn new(
        blade: Arc<BladeRow>,
        probes: &[f64],
        stations: &StationSpec,
        interior_stations_m: &[f64],
    ) -> Result<Self, OhError> {
        let (mut z_in, mut z_out, clearance) = match *stations {
            StationSpec::Source { min_axial_chords } => (
                blade.spec.inlet_m,
                blade.spec.outlet_m,
                Some(min_axial_chords),
            ),
            StationSpec::Explicit {
                inlet_m, outlet_m, ..
            } => (inlet_m, outlet_m, None),
        };
        let station_theta_rad = match *stations {
            StationSpec::Explicit {
                inlet_theta_rad,
                outlet_theta_rad,
                ..
            } => [inlet_theta_rad, outlet_theta_rad],
            StationSpec::Source { .. } => [None, None],
        };
        for &eta in probes {
            let mut z_min = f64::INFINITY;
            let mut z_max = f64::NEG_INFINITY;
            for u in blade.u.iter().step_by(8) {
                let z = blade.on_surface(*u, eta, eta)?.0.z;
                z_min = z_min.min(z);
                z_max = z_max.max(z);
            }
            match clearance {
                Some(chords) => {
                    z_in = z_in.min(z_min - chords * (z_max - z_min));
                    z_out = z_out.max(z_max + chords * (z_max - z_min));
                }
                None if z_in >= z_min || z_out <= z_max => {
                    return Err(OhError::Spec(format!(
                        "explicit stations {z_in} / {z_out} m cut the blade at span {eta} \
                         (axial extent {z_min} / {z_max} m)"
                    )));
                }
                None => {}
            }
            if interior_stations_m
                .iter()
                .any(|station| *station >= z_min && *station <= z_max)
            {
                return Err(OhError::Spec(format!(
                    "an interior station cuts the blade at span {eta} \
                     (axial extent {z_min} / {z_max} m)"
                )));
            }
        }
        if interior_stations_m
            .iter()
            .any(|station| !(*station > z_in && *station < z_out))
        {
            return Err(OhError::Spec(format!(
                "interior stations must lie strictly inside {z_in} / {z_out} m"
            )));
        }
        let theta_ref = blade.theta_reference()?;
        Ok(Self {
            blade,
            z_in_m: z_in,
            z_out_m: z_out,
            interior_stations_m: interior_stations_m.to_vec(),
            theta_ref,
            z0_m: 0.0,
            station_theta_rad,
        })
    }

    pub fn n_blades(&self) -> u32 {
        self.blade.spec.blade_count
    }
}

/// One span's planar section and its map.
#[derive(Debug, Clone)]
pub struct SpanSection {
    pub eta: f64,
    pub map: PlaneMap,
    pub section: OhSection,
    /// Axial extent of the blade section (m).
    pub z_range_m: [f64; 2],
    /// Largest `|v − η|` of the loop vertices (the span parameter's offset from the surface).
    pub v_offset: f64,
}

impl SpanSection {
    /// The section of `frame`'s blade on stream surface `eta`: one vertex per stored `u`, the
    /// plane at the radius of the section's axial middle, pitch `r_ref 2π / N`, the stations
    /// mapped, the wall evaluated analytically.
    pub fn new(frame: &RowFrame, eta: f64) -> Result<Self, OhError> {
        let blade = &frame.blade;
        let surface = blade.family.surface(eta);
        let mut points = Vec::with_capacity(blade.u.len());
        let mut v_offset = 0.0_f64;
        for &u in &blade.u {
            let (p, v) = blade.on_surface(u, eta, eta)?;
            v_offset = v_offset.max((v - eta).abs());
            points.push(p);
        }
        let z_min = points.iter().map(|p| p.z).fold(f64::INFINITY, f64::min);
        let z_max = points.iter().map(|p| p.z).fold(f64::NEG_INFINITY, f64::max);
        let r_ref = surface.r_of_z(0.5 * (z_min + z_max));
        let map = PlaneMap::new(surface, r_ref, frame.z0_m, frame.theta_ref);
        let mut loop_m: Vec<Point> = points.iter().map(|p| map.forward(*p)).collect();
        let mut u = blade.u.clone();
        let le = blade.leading_edge;
        let n = loop_m.len();
        let chord = {
            let te = [
                0.5 * (loop_m[0][0] + loop_m[n - 1][0]),
                0.5 * (loop_m[0][1] + loop_m[n - 1][1]),
            ];
            (te[0] - loop_m[le][0]).hypot(te[1] - loop_m[le][1])
        };
        let gap = (loop_m[n - 1][0] - loop_m[0][0]).hypot(loop_m[n - 1][1] - loop_m[0][1]);
        let closed_te = gap <= 1e-12 * chord;
        if closed_te {
            loop_m.pop();
            u.pop();
        }
        let pitch = r_ref * 2.0 * PI / frame.n_blades() as f64;
        let curve = Arc::new(StreamCut {
            blade: blade.clone(),
            eta,
            map: map.clone(),
        });
        // A face centred on a break with planar streamwise extent `h` sags radially by
        // |Δ(dr/dz)| h_z / 4, where `dz / dx = r / (r_ref √(1 + k²))`, the larger side bounding it.
        let endwalls = blade.family.endwall_breaks();
        let breaks = map
            .surface
            .breaks()
            .into_iter()
            .map(|(z, r, before, after)| MeridianBreak {
                x_m: map.s_of_z(z),
                z_m: z,
                sag_per_spacing: 0.25 * (after - before).abs() * r
                    / (r_ref * (1.0 + before.powi(2).min(after.powi(2))).sqrt()),
                endwall_slope_change: StreamFamily::slope_change_in(&endwalls, z),
            })
            .collect();
        let endwall_turns = endwalls.map(|breaks| {
            breaks
                .into_iter()
                .map(|(z, _, before, after)| (z, after - before))
                .collect::<Vec<_>>()
        });
        let mut section = OhSection::from_curve(
            loop_m,
            u,
            le,
            closed_te,
            pitch,
            map.s_of_z(frame.z_in_m),
            map.s_of_z(frame.z_out_m),
            curve,
            breaks,
            endwall_turns,
        )?;
        section.interior_stations_m = frame
            .interior_stations_m
            .iter()
            .map(|z| map.s_of_z(*z))
            .collect();
        section.station_y_m = frame
            .station_theta_rad
            .map(|theta| theta.map(|t| r_ref * (frame.theta_ref + wrap_pi(t - frame.theta_ref))));
        section.span_eta = Some(eta);
        Ok(Self {
            eta,
            map,
            section,
            z_range_m: [z_min, z_max],
            v_offset,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cone() -> StreamSurface {
        StreamFamily {
            axial_m: vec![-0.02, 0.0, 0.05, 0.08],
            root_m: vec![0.2, 0.2, 0.23, 0.25],
            tip_m: vec![0.3, 0.3, 0.31, 0.31],
        }
        .surface(0.37)
    }

    #[test]
    fn conformal_map_round_trips_on_every_piece() {
        let map = PlaneMap::new(cone(), 0.26, 0.0, 0.3);
        for &z in &[-0.05, -0.02, -0.01, 0.0, 0.01, 0.049, 0.05, 0.07, 0.09] {
            for &theta in &[0.1, 0.3, 0.6] {
                let r = map.surface.r_of_z(z);
                let p = Point3::new(r * f64::cos(theta), r * f64::sin(theta), z);
                let back = map.inverse(map.forward(p));
                assert!(
                    (back - p).norm() <= 4e-16 * r,
                    "{z} {theta}: {}",
                    (back - p).norm()
                );
            }
        }
    }

    #[test]
    fn meridional_coordinate_is_the_integral_of_ds_over_r() {
        let surface = cone();
        let (z0, z1) = (0.0, 0.05);
        let n = 20_000;
        let mut integral = 0.0;
        for k in 0..n {
            let (za, zb) = (
                z0 + (z1 - z0) * k as f64 / n as f64,
                z0 + (z1 - z0) * (k + 1) as f64 / n as f64,
            );
            let (ra, rb) = (surface.r_of_z(za), surface.r_of_z(zb));
            let ds = (zb - za).hypot(rb - ra);
            integral += ds / (0.5 * (ra + rb));
        }
        let exact = surface.m_of_z(z1) - surface.m_of_z(z0);
        assert!(
            (integral - exact).abs() <= 1e-9 * exact,
            "{integral} vs {exact}"
        );
    }

    #[test]
    fn a_cylinder_maps_to_axial_and_arc_length() {
        let family = StreamFamily {
            axial_m: vec![0.0, 0.1],
            root_m: vec![0.2, 0.2],
            tip_m: vec![0.3, 0.3],
        };
        let map = PlaneMap::new(family.surface(0.5), 0.25, 0.0, 0.0);
        let p = Point3::new(0.25 * f64::cos(0.2), 0.25 * f64::sin(0.2), 0.04);
        let q = map.forward(p);
        assert!(
            (q[0] - 0.04).abs() <= 1e-17 && (q[1] - 0.05).abs() <= 1e-17,
            "{q:?}"
        );
    }
}
