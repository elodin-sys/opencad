//! Canonical two-dimensional section intake shared by analytic and sampled
//! blade-row authorities.

use std::f64::consts::PI;

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::{
    BladeRowError, BladeRowSpec, LoopLandmarks, PlanarLoop, Point3, SourceFile, SyntheticCascade,
};

pub type Point2 = [f64; 2];

#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize, JsonSchema,
)]
#[serde(rename_all = "snake_case")]
pub enum SideIdentity {
    Pressure,
    Suction,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SideCurve {
    pub identity: SideIdentity,
    /// Exact LE-to-TE points in one common streamwise orientation.
    pub points_m: Vec<Point2>,
    pub declared_flat_te_endpoint: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum SectionSourceKind {
    SyntheticCascade,
    BladeRowSpec,
    PlanarLoop,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SectionSelection {
    pub source_kind: SectionSourceKind,
    pub source_name: String,
    pub source_semantic_sha256: String,
    pub span_fraction: Option<f64>,
    pub reference_radius_m: Option<f64>,
    pub authority: String,
    pub sources: Vec<SourceFile>,
    /// The edge rule's record of a planar loop (the LE, the TE and the sides as identified).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub landmarks: Option<LoopLandmarks>,
}

/// Pressure and suction sides are both oriented LE-to-TE. The explicit
/// closure is suction-TE to pressure-TE.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct CanonicalSection {
    pub selection: SectionSelection,
    pub inlet_m: f64,
    pub outlet_m: f64,
    pub extrusion_thickness_m: Option<f64>,
    pub pressure: SideCurve,
    pub suction: SideCurve,
    pub leading_edge_m: [f64; 2],
    pub pressure_trailing_edge_m: [f64; 2],
    pub suction_trailing_edge_m: [f64; 2],
    pub trailing_edge_closure_m: [[f64; 2]; 2],
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(untagged)]
pub enum SectionSource {
    Synthetic(Box<SyntheticCascade>),
    BladeRow(Box<BladeRowSpec>),
    PlanarLoop(Box<PlanarLoop>),
}

fn distance(first: [f64; 2], second: [f64; 2]) -> f64 {
    (second[0] - first[0]).hypot(second[1] - first[1])
}

fn orientation(a: [f64; 2], b: [f64; 2], c: [f64; 2]) -> f64 {
    (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
}

fn proper_intersection(
    first: ([f64; 2], [f64; 2]),
    second: ([f64; 2], [f64; 2]),
    epsilon: f64,
) -> bool {
    let a = orientation(first.0, first.1, second.0);
    let b = orientation(first.0, first.1, second.1);
    let c = orientation(second.0, second.1, first.0);
    let d = orientation(second.0, second.1, first.1);
    a * b < -epsilon && c * d < -epsilon
}

/// No two non-adjacent segments of the closed polyline properly cross. Segments are bucketed on a
/// uniform grid over the bounding box, so only segments sharing a cell are tested.
fn loop_is_simple(points: &[[f64; 2]]) -> bool {
    let segment_count = points.len() - 1;
    let scale = points
        .iter()
        .flatten()
        .fold(1.0_f64, |maximum, value| maximum.max(value.abs()));
    let epsilon = 256.0 * f64::EPSILON * scale * scale;
    let (mut low, mut high) = ([f64::INFINITY; 2], [f64::NEG_INFINITY; 2]);
    for point in points {
        for axis in 0..2 {
            low[axis] = low[axis].min(point[axis]);
            high[axis] = high[axis].max(point[axis]);
        }
    }
    let cells = ((segment_count as f64).sqrt().ceil() as usize).max(1);
    let cell_of = |value: f64, axis: usize| {
        let extent = high[axis] - low[axis];
        if extent > 0.0 {
            (((value - low[axis]) / extent * cells as f64) as usize).min(cells - 1)
        } else {
            0
        }
    };
    let mut buckets = vec![Vec::new(); cells * cells];
    for segment in 0..segment_count {
        let (a, b) = (points[segment], points[segment + 1]);
        let (x0, x1) = (cell_of(a[0].min(b[0]), 0), cell_of(a[0].max(b[0]), 0));
        let (y0, y1) = (cell_of(a[1].min(b[1]), 1), cell_of(a[1].max(b[1]), 1));
        for x in x0..=x1 {
            for y in y0..=y1 {
                buckets[x * cells + y].push(segment);
            }
        }
    }
    for bucket in &buckets {
        for (index, &first) in bucket.iter().enumerate() {
            for &second in &bucket[index + 1..] {
                let (first, second) = (first.min(second), first.max(second));
                if second == first + 1 || (first == 0 && second + 1 == segment_count) {
                    continue;
                }
                if proper_intersection(
                    (points[first], points[first + 1]),
                    (points[second], points[second + 1]),
                    epsilon,
                ) {
                    return false;
                }
            }
        }
    }
    true
}

impl CanonicalSection {
    pub fn validate(&self) -> Result<(), BladeRowError> {
        let invalid = |message: &str| BladeRowError::Invalid(message.to_string());
        if self.selection.source_name.trim().is_empty()
            || self.selection.source_semantic_sha256.len() != 64
            || !self
                .selection
                .source_semantic_sha256
                .bytes()
                .all(|byte| byte.is_ascii_hexdigit())
        {
            return Err(invalid(
                "canonical section requires named, semantically hashed provenance",
            ));
        }
        if self.pressure.identity != SideIdentity::Pressure
            || self.suction.identity != SideIdentity::Suction
            || self.pressure.points_m.len() < 5
            || self.suction.points_m.len() < 5
        {
            return Err(invalid(
                "canonical section requires explicit pressure/suction identities and at least five points per side",
            ));
        }
        if !self.inlet_m.is_finite()
            || !self.outlet_m.is_finite()
            || self.outlet_m <= self.inlet_m
            || self
                .pressure
                .points_m
                .iter()
                .chain(&self.suction.points_m)
                .flatten()
                .any(|coordinate| !coordinate.is_finite())
        {
            return Err(invalid(
                "canonical coordinates and inlet/outlet stations must be finite and ordered",
            ));
        }
        let scale = self
            .pressure
            .points_m
            .iter()
            .chain(&self.suction.points_m)
            .flatten()
            .fold(1.0_f64, |maximum, value| maximum.max(value.abs()));
        let tolerance = 64.0 * f64::EPSILON * scale;
        if distance(self.pressure.points_m[0], self.suction.points_m[0]) > tolerance
            || distance(self.leading_edge_m, self.pressure.points_m[0]) > tolerance
        {
            return Err(invalid(
                "pressure and suction sides must share one exact leading-edge anchor",
            ));
        }
        if self.pressure_trailing_edge_m != *self.pressure.points_m.last().expect("five points")
            || self.suction_trailing_edge_m != *self.suction.points_m.last().expect("five points")
            || self.trailing_edge_closure_m
                != [self.suction_trailing_edge_m, self.pressure_trailing_edge_m]
        {
            return Err(invalid(
                "trailing-edge anchors and explicit flat closure disagree",
            ));
        }
        let mut profile = self
            .pressure
            .points_m
            .iter()
            .rev()
            .copied()
            .collect::<Vec<_>>();
        profile.extend(self.suction.points_m.iter().skip(1).copied());
        profile.push(self.pressure_trailing_edge_m);
        if !loop_is_simple(&profile) {
            return Err(invalid("selected canonical section self-intersects"));
        }
        if let Some(thickness) = self.extrusion_thickness_m
            && (!thickness.is_finite() || thickness <= 0.0)
        {
            return Err(invalid(
                "section extrusion thickness must be finite and positive",
            ));
        }
        Ok(())
    }

    pub fn trailing_edge_thickness_m(&self) -> f64 {
        distance(self.pressure_trailing_edge_m, self.suction_trailing_edge_m)
    }
}

impl BladeRowSpec {
    pub fn canonical_section(&self, span_fraction: f64) -> Result<CanonicalSection, BladeRowError> {
        self.validate()?;
        self.verify_semantic_hash()?;
        if !span_fraction.is_finite() || !(0.0..=1.0).contains(&span_fraction) {
            return Err(BladeRowError::Invalid(
                "section span_fraction must be finite and in [0, 1]".to_string(),
            ));
        }
        let sections = self.blade.sampled_sections()?;
        let u = &sections[0].u;
        let leading_edge_index = sections[0].leading_edge_index;
        let points = self.blade.evaluate(&self.axis, span_fraction, u)?;
        let mut cylindrical = points
            .iter()
            .map(|point| self.axis.cylindrical(*point))
            .collect::<Result<Vec<_>, _>>()?;
        for index in 1..cylindrical.len() {
            while cylindrical[index].2 - cylindrical[index - 1].2 > PI {
                cylindrical[index].2 -= 2.0 * PI;
            }
            while cylindrical[index].2 - cylindrical[index - 1].2 < -PI {
                cylindrical[index].2 += 2.0 * PI;
            }
        }
        let reference_radius_m =
            cylindrical.iter().map(|point| point.1).sum::<f64>() / cylindrical.len() as f64;
        let planar = cylindrical
            .iter()
            .map(|(axial, radius, theta)| [*axial, radius * theta])
            .collect::<Vec<_>>();
        let pressure_points = planar[..=leading_edge_index]
            .iter()
            .rev()
            .copied()
            .collect::<Vec<_>>();
        let suction_points = planar[leading_edge_index..].to_vec();
        let leading_edge_m = planar[leading_edge_index];
        let pressure_trailing_edge_m = planar[0];
        let suction_trailing_edge_m = *planar.last().expect("validated section");
        let section = CanonicalSection {
            selection: SectionSelection {
                source_kind: SectionSourceKind::BladeRowSpec,
                source_name: self.name.clone(),
                source_semantic_sha256: self.semantic_sha256.clone(),
                span_fraction: Some(span_fraction),
                reference_radius_m: Some(reference_radius_m),
                authority: self.provenance.authority.clone(),
                sources: self.provenance.sources.clone(),
                landmarks: None,
            },
            inlet_m: self.inlet_m,
            outlet_m: self.outlet_m,
            extrusion_thickness_m: None,
            pressure: SideCurve {
                identity: SideIdentity::Pressure,
                points_m: pressure_points,
                declared_flat_te_endpoint: true,
            },
            suction: SideCurve {
                identity: SideIdentity::Suction,
                points_m: suction_points,
                declared_flat_te_endpoint: true,
            },
            leading_edge_m,
            pressure_trailing_edge_m,
            suction_trailing_edge_m,
            trailing_edge_closure_m: [suction_trailing_edge_m, pressure_trailing_edge_m],
        };
        section.validate()?;
        Ok(section)
    }
}

impl SyntheticCascade {
    pub fn canonical_section(&self, samples: usize) -> Result<CanonicalSection, BladeRowError> {
        self.validate()?;
        self.verify_semantic_hash()?;
        let samples = samples.max(9) | 1;
        let to_planar = |point: Point3| [point.x, point.y];
        let pressure_points = (0..samples)
            .map(|index| {
                let fraction = index as f64 / (samples - 1) as f64;
                self.try_section_point(0.5 * (1.0 - fraction))
                    .map(to_planar)
            })
            .collect::<Result<Vec<_>, _>>()?;
        let suction_points = (0..samples)
            .map(|index| {
                let fraction = index as f64 / (samples - 1) as f64;
                self.try_section_point(0.5 + 0.5 * fraction).map(to_planar)
            })
            .collect::<Result<Vec<_>, _>>()?;
        let leading_edge_m = pressure_points[0];
        let pressure_trailing_edge_m = *pressure_points.last().expect("validated sample");
        let suction_trailing_edge_m = *suction_points.last().expect("validated sample");
        let section = CanonicalSection {
            selection: SectionSelection {
                source_kind: SectionSourceKind::SyntheticCascade,
                source_name: self.name.clone(),
                source_semantic_sha256: self.semantic_sha256.clone(),
                span_fraction: None,
                reference_radius_m: None,
                authority: self.source.authority.clone(),
                sources: Vec::new(),
                landmarks: None,
            },
            inlet_m: self.inlet_station_m,
            outlet_m: self.outlet_station_m,
            extrusion_thickness_m: Some(self.extrusion_thickness_m),
            pressure: SideCurve {
                identity: SideIdentity::Pressure,
                points_m: pressure_points,
                declared_flat_te_endpoint: true,
            },
            suction: SideCurve {
                identity: SideIdentity::Suction,
                points_m: suction_points,
                declared_flat_te_endpoint: true,
            },
            leading_edge_m,
            pressure_trailing_edge_m,
            suction_trailing_edge_m,
            trailing_edge_closure_m: [suction_trailing_edge_m, pressure_trailing_edge_m],
        };
        section.validate()?;
        Ok(section)
    }
}

impl SectionSource {
    pub fn from_json(text: &str) -> Result<Self, BladeRowError> {
        Ok(serde_json::from_str(text)?)
    }

    pub fn canonical_section(
        &self,
        span_fraction: Option<f64>,
        analytic_samples: usize,
    ) -> Result<CanonicalSection, BladeRowError> {
        match self {
            Self::Synthetic(case) => {
                if span_fraction.is_some() {
                    return Err(BladeRowError::Invalid(
                        "analytic synthetic sections do not accept span_fraction".to_string(),
                    ));
                }
                case.canonical_section(analytic_samples)
            }
            Self::BladeRow(spec) => spec.canonical_section(span_fraction.ok_or_else(|| {
                BladeRowError::Invalid(
                    "BladeRowSpec section intake requires an explicit span_fraction".to_string(),
                )
            })?),
            Self::PlanarLoop(case) => {
                if span_fraction.is_some() {
                    return Err(BladeRowError::Invalid(
                        "a planar loop does not accept span_fraction".to_string(),
                    ));
                }
                case.canonical_section()
            }
        }
    }

    pub fn semantic_sha256(&self) -> &str {
        match self {
            Self::Synthetic(case) => &case.semantic_sha256,
            Self::BladeRow(spec) => &spec.semantic_sha256,
            Self::PlanarLoop(case) => &case.semantic_sha256,
        }
    }

    pub fn name(&self) -> &str {
        match self {
            Self::Synthetic(case) => &case.name,
            Self::BladeRow(spec) => &spec.name,
            Self::PlanarLoop(case) => &case.name,
        }
    }
}
