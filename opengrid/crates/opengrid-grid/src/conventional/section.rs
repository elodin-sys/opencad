//! Planar section intake for the `OH` template (ARCHITECTURE.md §7.2).

use std::f64::consts::PI;
use std::fmt;
use std::sync::Arc;

use opengrid_geom::{CanonicalSection, SyntheticCascade};

use super::OhError;
use crate::planar::{Point, norm, sub};

/// A planar wall curve `u -> (x, y)` evaluated on its authority (a blade-row section cut by a
/// stream surface and mapped conformally, [`crate::stack::stream`]).
pub trait WallCurve: Send + Sync {
    fn point(&self, u: f64) -> Result<Point, OhError>;
}

/// The authority an analytic wall is evaluated on.
#[derive(Clone)]
pub enum WallFormula {
    Synthetic(Box<SyntheticCascade>),
    Curve(Arc<dyn WallCurve>),
}

impl fmt::Debug for WallFormula {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Synthetic(case) => f.debug_tuple("Synthetic").field(case).finish(),
            Self::Curve(_) => f.write_str("Curve"),
        }
    }
}

impl PartialEq for WallFormula {
    fn eq(&self, other: &Self) -> bool {
        match (self, other) {
            (Self::Synthetic(a), Self::Synthetic(b)) => a == b,
            (Self::Curve(a), Self::Curve(b)) => Arc::ptr_eq(a, b),
            _ => false,
        }
    }
}

/// Analytic wall: the authority formula and the parameter of every loop vertex.
#[derive(Debug, Clone, PartialEq)]
pub struct AnalyticWall {
    pub formula: WallFormula,
    pub u: Vec<f64>,
}

impl AnalyticWall {
    pub fn evaluate(&self, u: f64) -> Result<Point, OhError> {
        match &self.formula {
            WallFormula::Synthetic(case) => {
                let point = case
                    .try_section_point(u)
                    .map_err(|error| OhError::InvalidSection(error.to_string()))?;
                Ok([point.x, point.y])
            }
            WallFormula::Curve(curve) => curve.point(u),
        }
    }
}

/// A break of a section's stream-surface meridian (a 3-D row's span): the planar streamwise
/// position `x_m` where the meridian polyline changes slope and its axial position `z_m`, the
/// radial sag of a face centred on it per unit planar streamwise spacing (`|Δ(dr/dz)| / 4` times
/// the axial length per planar length on the steeper-scaled side), and the larger slope change
/// `|Δ(dr/dz)|` of the row's two endwalls there, the same at every span.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MeridianBreak {
    pub x_m: f64,
    pub z_m: f64,
    pub sag_per_spacing: f64,
    pub endwall_slope_change: f64,
}

/// A closed planar wall loop in `(x, y)` = (axial, pitchwise) with its translation pitch and
/// stations. `loop_m` is in the stored order: pressure TE, pressure side, LE, suction side,
/// suction TE; the TE closure back to the first point is implicit. A closed section has one TE
/// point (index 0). A span of a 3-D row also carries its meridian's breaks; a 2-D section has
/// none.
#[derive(Debug, Clone, PartialEq)]
pub struct OhSection {
    pub loop_m: Vec<Point>,
    pub leading_edge: usize,
    pub closed_te: bool,
    pub pitch_m: f64,
    pub inlet_m: f64,
    pub outlet_m: f64,
    /// Exact internal streamwise planes in this section's planar coordinate. A stacked row maps
    /// its physical axial station positions into these values at every span.
    pub interior_stations_m: Vec<f64>,
    pub analytic: Option<AnalyticWall>,
    pub meridian_breaks: Vec<MeridianBreak>,
    /// The slope changes `(z, Δ(dr/dz))` of the row's two endwall polylines (root, then tip), the
    /// same at every span: a 3-D row's; a 2-D section has none.
    pub endwall_turns: [Vec<(f64, f64)>; 2],
    /// The periodic line's pitchwise position `y` at the inlet and outlet stations where a machine
    /// interface fixes it (modulo the pitch); `None` keeps the passage's own choice.
    pub station_y_m: [Option<f64>; 2],
    /// A 3-D row span's fraction `η` (0 root, 1 tip); `None` for a 2-D section.
    pub span_eta: Option<f64>,
}

/// Samples per side of an analytic section (16,385 loop points in all).
pub const ANALYTIC_SAMPLES_PER_SIDE: usize = 8193;

fn stored_loop(section: &CanonicalSection) -> (Vec<Point>, usize) {
    let mut loop_m = section
        .pressure
        .points_m
        .iter()
        .rev()
        .copied()
        .collect::<Vec<_>>();
    let leading_edge = loop_m.len() - 1;
    loop_m.extend(section.suction.points_m.iter().skip(1).copied());
    (loop_m, leading_edge)
}

fn chord_of(loop_m: &[Point], leading_edge: usize) -> f64 {
    let te_mid = [
        0.5 * (loop_m[loop_m.len() - 1][0] + loop_m[0][0]),
        0.5 * (loop_m[loop_m.len() - 1][1] + loop_m[0][1]),
    ];
    norm(sub(te_mid, loop_m[leading_edge]))
}

impl OhSection {
    /// A canonical section (stored blade-row section or sampled authority) with explicit pitch
    /// and stations.
    pub fn from_canonical(
        section: &CanonicalSection,
        pitch_m: f64,
        inlet_m: f64,
        outlet_m: f64,
    ) -> Result<Self, OhError> {
        let (mut loop_m, leading_edge) = stored_loop(section);
        let closed_te = close_te(&mut loop_m, leading_edge)?;
        Self {
            loop_m,
            leading_edge,
            closed_te,
            pitch_m,
            inlet_m,
            outlet_m,
            interior_stations_m: Vec::new(),
            analytic: None,
            meridian_breaks: Vec::new(),
            endwall_turns: [Vec::new(), Vec::new()],
            station_y_m: [None, None],
            span_eta: None,
        }
        .validated()
    }

    /// The analytic synthetic cascade sampled at `2 * samples_per_side - 1` parameters
    /// `u = k / (2 * samples_per_side - 2)`; wall nodes are later evaluated on the formula.
    pub fn from_synthetic(
        case: &SyntheticCascade,
        samples_per_side: usize,
    ) -> Result<Self, OhError> {
        let section = case
            .canonical_section(samples_per_side)
            .map_err(|error| OhError::InvalidSection(error.to_string()))?;
        let samples = section.pressure.points_m.len();
        let last = (samples - 1) as f64;
        let mut u = (0..samples)
            .rev()
            .map(|index| 0.5 * (1.0 - index as f64 / last))
            .collect::<Vec<_>>();
        u.extend((1..samples).map(|index| 0.5 + 0.5 * index as f64 / last));
        let (mut loop_m, leading_edge) = stored_loop(&section);
        let closed_te = close_te(&mut loop_m, leading_edge)?;
        if closed_te {
            u.pop();
        }
        Self {
            loop_m,
            leading_edge,
            closed_te,
            pitch_m: case.pitch_m,
            inlet_m: case.inlet_station_m,
            outlet_m: case.outlet_station_m,
            interior_stations_m: Vec::new(),
            analytic: Some(AnalyticWall {
                formula: WallFormula::Synthetic(Box::new(case.clone())),
                u,
            }),
            meridian_breaks: Vec::new(),
            endwall_turns: [Vec::new(), Vec::new()],
            station_y_m: [None, None],
            span_eta: None,
        }
        .validated()
    }

    /// A loop whose wall is evaluated on `curve` (`u[k]` the parameter of vertex `k`, stored
    /// order and TE closure as in [`OhSection::from_canonical`]), with pitch, stations and the
    /// meridian's breaks.
    #[allow(clippy::too_many_arguments)]
    pub fn from_curve(
        loop_m: Vec<Point>,
        u: Vec<f64>,
        leading_edge: usize,
        closed_te: bool,
        pitch_m: f64,
        inlet_m: f64,
        outlet_m: f64,
        curve: Arc<dyn WallCurve>,
        meridian_breaks: Vec<MeridianBreak>,
        endwall_turns: [Vec<(f64, f64)>; 2],
    ) -> Result<Self, OhError> {
        Self {
            loop_m,
            leading_edge,
            closed_te,
            pitch_m,
            inlet_m,
            outlet_m,
            interior_stations_m: Vec::new(),
            analytic: Some(AnalyticWall {
                formula: WallFormula::Curve(curve),
                u,
            }),
            meridian_breaks,
            endwall_turns,
            station_y_m: [None, None],
            span_eta: None,
        }
        .validated()
    }

    pub fn chord_m(&self) -> f64 {
        let n = self.loop_m.len();
        let last = if self.closed_te { 0 } else { n - 1 };
        let te_mid = [
            0.5 * (self.loop_m[last][0] + self.loop_m[0][0]),
            0.5 * (self.loop_m[last][1] + self.loop_m[0][1]),
        ];
        norm(sub(te_mid, self.loop_m[self.leading_edge]))
    }

    fn validated(self) -> Result<Self, OhError> {
        let finite = |v: f64| v.is_finite();
        if self.loop_m.len() < 8
            || self.leading_edge == 0
            || self.leading_edge + 1 >= self.loop_m.len()
            || !self.loop_m.iter().all(|p| finite(p[0]) && finite(p[1]))
        {
            return Err(OhError::InvalidSection(
                "the loop needs at least 8 finite points with an interior LE".into(),
            ));
        }
        if !(self.pitch_m > 0.0 && self.pitch_m.is_finite()) {
            return Err(OhError::InvalidSection("pitch must be positive".into()));
        }
        if !(self.inlet_m.is_finite() && self.outlet_m.is_finite() && self.inlet_m < self.outlet_m)
        {
            return Err(OhError::InvalidSection(
                "stations must be finite with inlet < outlet".into(),
            ));
        }
        if !self.interior_stations_m.iter().all(|x| x.is_finite())
            || !self
                .interior_stations_m
                .windows(2)
                .all(|pair| pair[0] < pair[1])
            || self
                .interior_stations_m
                .iter()
                .any(|x| !(*x > self.inlet_m && *x < self.outlet_m))
        {
            return Err(OhError::InvalidSection(
                "interior stations must be finite, strictly increasing and inside the boundaries"
                    .into(),
            ));
        }
        if let Some(analytic) = &self.analytic
            && analytic.u.len() != self.loop_m.len()
        {
            return Err(OhError::InvalidSection("analytic parameter count".into()));
        }
        Ok(self)
    }
}

/// Drop the duplicated TE point of a closed loop (TE endpoints within 1e-12 chord); returns
/// whether the section is closed.
fn close_te(loop_m: &mut Vec<Point>, leading_edge: usize) -> Result<bool, OhError> {
    if loop_m.len() < 3 {
        return Err(OhError::InvalidSection("loop too short".into()));
    }
    let chord = chord_of(loop_m, leading_edge);
    let gap = norm(sub(loop_m[loop_m.len() - 1], loop_m[0]));
    if gap <= 1e-12 * chord {
        loop_m.pop();
        Ok(true)
    } else {
        Ok(false)
    }
}

/// Pitch of an annular row's planar section: `2π r_ref / blade_count`.
pub fn annular_pitch(section: &CanonicalSection, blade_count: u32) -> Result<f64, OhError> {
    let radius = section
        .selection
        .reference_radius_m
        .ok_or_else(|| OhError::InvalidSection("the section carries no reference radius".into()))?;
    Ok(2.0 * PI * radius / blade_count as f64)
}

impl OhSection {
    /// Axial extent `(x_min, x_max)` of the wall loop.
    pub fn axial_extent(&self) -> (f64, f64) {
        let x_min = self
            .loop_m
            .iter()
            .map(|p| p[0])
            .fold(f64::INFINITY, f64::min);
        let x_max = self
            .loop_m
            .iter()
            .map(|p| p[0])
            .fold(f64::NEG_INFINITY, f64::max);
        (x_min, x_max)
    }

    /// The declared stations, each moved to at least `axial_chords` axial chords from the blade's
    /// axial extremes (the development-set rule uses 0.5).
    pub fn stations_clear_of_blade(
        &self,
        inlet_m: f64,
        outlet_m: f64,
        axial_chords: f64,
    ) -> (f64, f64) {
        let (x_min, x_max) = self.axial_extent();
        let axial_chord = x_max - x_min;
        (
            inlet_m.min(x_min - axial_chords * axial_chord),
            outlet_m.max(x_max + axial_chords * axial_chord),
        )
    }
}
