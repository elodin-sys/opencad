//! The planar-loop authority (DS-1, M4): a closed blade section polyline cut from a placed CAD body
//! (as `opencad.sim.su2.cascade_section` cuts it), in metres in the section plane's (axial,
//! pitchwise) frame, with its translation pitch, inlet flow direction and provenance; and the rule
//! that finds its leading and trailing edges (`docs/m4-planar-loop.md`).
//!
//! The edge rule (`planar-loop-edges/1`):
//! 1. Anchors: the most upstream and most downstream vertices along the inlet flow direction (the
//!    legacy `split_profile` LE and TE).
//! 2. Curvature check: the sharp vertices (turning at least [`SHARP_CORNER_DEG`]) within
//!    [`EDGE_WINDOW_CHORDS`] anchor chords of arclength of an anchor classify its edge: none is a
//!    round edge, one a sharp edge, two a blunt edge; more is refused.
//! 3. Edge points: a round LE is its anchor, the most upstream point against the inlet flow; a
//!    round TE is the extreme along its camber bisector, the direction from the midpoint of the two
//!    loop points one window before and after it to it, iterated from the anchor until it repeats;
//!    a sharp edge is its corner; a blunt LE is the arclength midpoint of its flat; a blunt TE is
//!    open, its two corners joined by a straight closure.
//! 4. Sides: the lower (pressure) side is the one the loop reaches first counterclockwise from the
//!    LE, facing the neighbour one pitch below; the upper (suction) side faces the one above.
//! 5. Canonical form: each side is resampled LE to TE at [`CANONICAL_SIDE_POINTS`] points
//!    cosine-clustered by arclength toward both edges and linear on the cut polyline, its interior
//!    sharp corners kept exactly: the form `opengrid.cad` stores every extracted section in.

use schemars::{JsonSchema, schema_for};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::section::{
    CanonicalSection, Point2, SectionSelection, SectionSourceKind, SideCurve, SideIdentity,
};
use crate::{BladeRowError, LengthUnit, Point3, SourceFile, canonicalize, wall_fidelity_tolerance};

/// The schema version of [`PlanarLoop`].
pub const PLANAR_LOOP_SCHEMA_VERSION: u32 = 1;
/// Identity of the edge rule, recorded with its result.
pub const EDGE_RULE: &str = "planar-loop-edges/1";
/// Polyline vertices turning at least this much (degrees) are sharp corners; the `OH` wall uses the
/// same threshold for its sharp landmarks.
pub const SHARP_CORNER_DEG: f64 = 60.0;
/// Half-width of an edge window in anchor chords of arclength: the corner search around each flow
/// extreme and the camber bisector of a round TE.
pub const EDGE_WINDOW_CHORDS: f64 = 0.05;
/// No loop segment is shorter than this fraction of the bounding-box diagonal; on intake a last
/// vertex that close to the first is the closing repeat and is dropped.
pub const REPEAT_TOLERANCE: f64 = 1e-9;
/// Points per side of the canonical section: half of `opengrid.cad.STANDARD_SECTION_POINTS`
/// (1025), the stored-section form of every extracted authority.
pub const CANONICAL_SIDE_POINTS: usize = 513;
const MAX_EDGE_ITERATIONS: usize = 64;
const UNIT_TOLERANCE: f64 = 1e-12;

/// The plane a loop was cut in, in the source's frame.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SectionPlane {
    /// A point of the plane (metres).
    pub origin_m: Point3,
    /// Unit normal (the span direction).
    pub normal: Point3,
    /// Unit directions of the loop's first (axial) and second (pitchwise) coordinates.
    pub axial: Point3,
    pub pitchwise: Point3,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct PlanarLoopProvenance {
    /// The cut CAD and its role, uniquely sorted by path.
    pub sources: Vec<SourceFile>,
    pub section_plane: SectionPlane,
    pub authority: String,
    /// The code that cut the loop.
    pub extractor: String,
    /// Unit of the loop as cut, and its scale to metres.
    pub input_length_unit: String,
    pub input_scale_to_m: f64,
}

/// A closed blade section polyline with its translation pitch and inlet flow direction.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct PlanarLoop {
    pub schema_version: u32,
    pub semantic_sha256: String,
    pub name: String,
    /// The loop's vertices (axial, pitchwise) in metres, the first not repeated at the end.
    pub points_m: Vec<Point2>,
    /// Translation pitch along the pitchwise coordinate.
    pub pitch_m: f64,
    /// Unit inlet flow direction (axial, pitchwise), with a positive axial component.
    pub flow_direction: Point2,
    pub length_unit: LengthUnit,
    pub provenance: PlanarLoopProvenance,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum EdgeKind {
    Round,
    Sharp,
    Blunt,
}

/// One edge as the rule found it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct EdgeLandmark {
    pub kind: EdgeKind,
    /// The LE, a closed TE, or the midpoint of a blunt TE's closure.
    pub point_m: Point2,
    /// The stored-loop vertex of the edge point; `None` for a blunt LE whose flat midpoint falls
    /// inside a segment and for a blunt TE.
    pub vertex: Option<usize>,
    /// Sharp corners (stored-loop vertices): one for a sharp edge, two for a blunt one, the lower
    /// side's first.
    pub corners: Vec<usize>,
    /// The unit direction the edge point is the extreme along: against the inlet flow for a round
    /// LE, the camber bisector for a round TE; zero for sharp and blunt edges.
    pub direction: Point2,
    /// Camber-bisector steps of a round TE.
    pub iterations: usize,
    /// `false` when the bisector steps cycled; the cycle's lowest vertex is then the edge point.
    pub converged: bool,
}

/// The normalize stage's record of a planar loop's edges and sides.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct LoopLandmarks {
    pub rule: String,
    /// The stored vertices run counterclockwise.
    pub counterclockwise: bool,
    /// Edge window half-width (metres of arclength).
    pub window_m: f64,
    /// Most upstream and most downstream vertices along the inlet flow: the legacy
    /// `split_profile` LE and TE, and the rule's anchors.
    pub flow_extremes: [usize; 2],
    pub leading_edge: EdgeLandmark,
    pub trailing_edge: EdgeLandmark,
    /// Cut-loop points of the lower (pressure) and upper (suction) sides from the LE to the TE.
    pub side_points: [usize; 2],
    /// Points of each side in the canonical form, and the largest distance of a cut vertex from
    /// its canonical side.
    pub canonical_side_points: [usize; 2],
    pub canonical_deviation_m: f64,
    /// From the LE to the TE point (metres).
    pub chord_m: f64,
    /// Interior vertices of a blunt TE replaced by its straight closure, and their largest offset
    /// from it (at most the wall fidelity tolerance).
    pub closure_vertices_dropped: usize,
    pub closure_offset_m: f64,
}

fn sub(a: Point2, b: Point2) -> Point2 {
    [a[0] - b[0], a[1] - b[1]]
}

fn dot(a: Point2, b: Point2) -> f64 {
    a[0] * b[0] + a[1] * b[1]
}

fn cross(a: Point2, b: Point2) -> f64 {
    a[0] * b[1] - a[1] * b[0]
}

fn distance(a: Point2, b: Point2) -> f64 {
    (b[0] - a[0]).hypot(b[1] - a[1])
}

fn bounding_diagonal(points: &[Point2]) -> f64 {
    let (mut low, mut high) = ([f64::INFINITY; 2], [f64::NEG_INFINITY; 2]);
    for point in points {
        for axis in 0..2 {
            low[axis] = low[axis].min(point[axis]);
            high[axis] = high[axis].max(point[axis]);
        }
    }
    distance(low, high)
}

fn unit(vector: Point3) -> bool {
    vector.is_finite() && (vector.norm() - 1.0).abs() <= UNIT_TOLERANCE
}

fn is_sha256(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|byte| byte.is_ascii_hexdigit())
}

/// Distance from `point` to the segment `[a, b]`.
fn segment_offset(point: Point2, a: Point2, b: Point2) -> f64 {
    let ab = sub(b, a);
    let t = (dot(sub(point, a), ab) / dot(ab, ab)).clamp(0.0, 1.0);
    distance(point, [a[0] + t * ab[0], a[1] + t * ab[1]])
}

/// Some segment of the closed polyline `first` (first vertex repeated at the end) properly crosses
/// one of `second`: each segment's endpoints lie strictly on both sides of the other's line, beyond
/// a roundoff band of `64 ε` times the squared coordinate scale. With `same` (one polyline), a
/// segment is not tested against itself or its neighbours. The segments of `second` are bucketed on
/// a uniform grid over the overlap of the two bounding boxes.
fn crosses(first: &[Point2], second: &[Point2], same: bool) -> bool {
    let bounds = |points: &[Point2]| {
        let (mut low, mut high) = ([f64::INFINITY; 2], [f64::NEG_INFINITY; 2]);
        for point in points {
            for axis in 0..2 {
                low[axis] = low[axis].min(point[axis]);
                high[axis] = high[axis].max(point[axis]);
            }
        }
        (low, high)
    };
    let ((low_a, high_a), (low_b, high_b)) = (bounds(first), bounds(second));
    let low = [low_a[0].max(low_b[0]), low_a[1].max(low_b[1])];
    let high = [high_a[0].min(high_b[0]), high_a[1].min(high_b[1])];
    if low[0] > high[0] || low[1] > high[1] {
        return false;
    }
    let scale = first
        .iter()
        .chain(second)
        .flatten()
        .fold(0.0_f64, |maximum, value| maximum.max(value.abs()));
    let band = 64.0 * f64::EPSILON * scale * scale;
    let side = |value: f64| {
        if value > band {
            1
        } else if value < -band {
            -1
        } else {
            0
        }
    };
    let orientation = |a: Point2, b: Point2, c: Point2| cross(sub(b, a), sub(c, a));
    let proper = |p: (Point2, Point2), q: (Point2, Point2)| {
        let (a, b) = (
            side(orientation(p.0, p.1, q.0)),
            side(orientation(p.0, p.1, q.1)),
        );
        let (c, d) = (
            side(orientation(q.0, q.1, p.0)),
            side(orientation(q.0, q.1, p.1)),
        );
        a * b < 0 && c * d < 0
    };
    let cells = ((second.len() as f64).sqrt().ceil() as usize).max(1);
    let cell_of = |value: f64, axis: usize| {
        let extent = high[axis] - low[axis];
        if extent > 0.0 {
            (((value - low[axis]) / extent * cells as f64).max(0.0) as usize).min(cells - 1)
        } else {
            0
        }
    };
    let range = |a: Point2, b: Point2, axis: usize| {
        let (lo, hi) = (a[axis].min(b[axis]), a[axis].max(b[axis]));
        (hi >= low[axis] && lo <= high[axis]).then(|| (cell_of(lo, axis), cell_of(hi, axis)))
    };
    let mut buckets = vec![Vec::new(); cells * cells];
    for (segment, pair) in second.windows(2).enumerate() {
        if let (Some((x0, x1)), Some((y0, y1))) =
            (range(pair[0], pair[1], 0), range(pair[0], pair[1], 1))
        {
            for x in x0..=x1 {
                for y in y0..=y1 {
                    buckets[x * cells + y].push(segment);
                }
            }
        }
    }
    let count = second.len() - 1;
    let adjacent = |a: usize, b: usize| {
        let (low, high) = (a.min(b), a.max(b));
        high - low <= 1 || (low == 0 && high + 1 == count)
    };
    let mut tested = vec![usize::MAX; count];
    for (index, pair) in first.windows(2).enumerate() {
        let (Some((x0, x1)), Some((y0, y1))) =
            (range(pair[0], pair[1], 0), range(pair[0], pair[1], 1))
        else {
            continue;
        };
        for x in x0..=x1 {
            for y in y0..=y1 {
                for &segment in &buckets[x * cells + y] {
                    if tested[segment] == index || (same && adjacent(index, segment)) {
                        continue;
                    }
                    tested[segment] = index;
                    if proper((pair[0], pair[1]), (second[segment], second[segment + 1])) {
                        return true;
                    }
                }
            }
        }
    }
    false
}

/// A closed polyline's vertices with their arclength.
struct Polyline<'a> {
    points: &'a [Point2],
    /// Arclength at each vertex, closed (`points.len() + 1` entries).
    sig: Vec<f64>,
    length: f64,
}

impl<'a> Polyline<'a> {
    fn new(points: &'a [Point2]) -> Self {
        let n = points.len();
        let mut sig = Vec::with_capacity(n + 1);
        let mut total = 0.0;
        sig.push(total);
        for k in 0..n {
            total += distance(points[k], points[(k + 1) % n]);
            sig.push(total);
        }
        Self {
            points,
            sig,
            length: total,
        }
    }

    fn step(&self, k: usize, step: isize) -> usize {
        (k as isize + step).rem_euclid(self.points.len() as isize) as usize
    }

    /// Signed shortest arclength from vertex `from` to vertex `to`.
    fn offset(&self, from: usize, to: usize) -> f64 {
        let half = 0.5 * self.length;
        (self.sig[to] - self.sig[from] + half).rem_euclid(self.length) - half
    }

    /// Vertices within `half` of arclength of vertex `centre`, in index order.
    fn window(&self, centre: usize, half: f64) -> Vec<usize> {
        (0..self.points.len())
            .filter(|&k| self.offset(centre, k).abs() <= half)
            .collect()
    }

    /// The point at arclength `s` (taken modulo the length), linear on the segments.
    fn at(&self, s: f64) -> Point2 {
        let n = self.points.len();
        let s = s.rem_euclid(self.length);
        let k = self
            .sig
            .partition_point(|value| *value <= s)
            .saturating_sub(1)
            .min(n - 1);
        let (a, b) = (self.points[k], self.points[(k + 1) % n]);
        let t = (s - self.sig[k]) / (self.sig[k + 1] - self.sig[k]);
        [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]
    }

    /// Turning angle at vertex `k` in degrees (positive to the left).
    fn turning_deg(&self, k: usize) -> f64 {
        let n = self.points.len();
        let d0 = sub(self.points[k], self.points[(k + n - 1) % n]);
        let d1 = sub(self.points[(k + 1) % n], self.points[k]);
        cross(d0, d1).atan2(dot(d0, d1)).to_degrees()
    }

    /// Vertex steps from `from` to `to` walking by `step`.
    fn steps(&self, from: usize, to: usize, step: isize) -> usize {
        let n = self.points.len() as isize;
        ((to as isize - from as isize) * step).rem_euclid(n) as usize
    }
}

/// Where a side starts: a vertex, or a point strictly inside the segment from `start` to the next
/// vertex.
#[derive(Debug, Clone, Copy)]
enum Start {
    Vertex(usize),
    Segment { start: usize, point: Point2 },
}

/// The trailing edge's end vertices: one shared vertex, or a blunt TE's lower and upper corners.
#[derive(Debug, Clone, Copy)]
enum TrailingEnd {
    Closed(usize),
    Open { lower: usize, upper: usize },
}

/// The points from `start` walking by `step` to the vertex `end`, each with whether it is a
/// sharp vertex.
fn walk(
    line: &Polyline<'_>,
    sharp: &[usize],
    start: Start,
    step: isize,
    end: usize,
) -> Vec<(Point2, bool)> {
    let vertex = |k: usize| (line.points[k], sharp.binary_search(&k).is_ok());
    let mut out = Vec::new();
    let mut k = match start {
        Start::Vertex(first) => {
            out.push(vertex(first));
            if first == end {
                return out;
            }
            line.step(first, step)
        }
        Start::Segment { start, point } => {
            out.push((point, false));
            if step > 0 { line.step(start, 1) } else { start }
        }
    };
    loop {
        out.push(vertex(k));
        if k == end {
            return out;
        }
        k = line.step(k, step);
    }
}

/// A side in the canonical form (module documentation, step 5) and the largest distance of a cut
/// point from it.
fn canonical_side(cut: &[(Point2, bool)]) -> (Vec<Point2>, f64) {
    let mut arclength = Vec::with_capacity(cut.len());
    let mut total = 0.0;
    arclength.push(total);
    for pair in cut.windows(2) {
        total += distance(pair[0].0, pair[1].0);
        arclength.push(total);
    }
    let last = CANONICAL_SIDE_POINTS - 1;
    let mut samples = (0..CANONICAL_SIDE_POINTS)
        .map(|k| {
            let target =
                0.5 * (1.0 - (std::f64::consts::PI * k as f64 / last as f64).cos()) * total;
            (target, false)
        })
        .collect::<Vec<_>>();
    samples[last].0 = total;
    samples.extend(
        (1..cut.len() - 1)
            .filter(|&k| cut[k].1)
            .map(|k| (arclength[k], true)),
    );
    samples.sort_by(|a, b| a.0.total_cmp(&b.0).then(b.1.cmp(&a.1)));
    samples.dedup_by(|later, kept| later.0 - kept.0 <= 1e-12 * total);
    let at = |target: f64| {
        let k = arclength
            .partition_point(|value| *value <= target)
            .saturating_sub(1)
            .min(cut.len() - 2);
        let (a, b) = (cut[k].0, cut[k + 1].0);
        let t = ((target - arclength[k]) / (arclength[k + 1] - arclength[k])).clamp(0.0, 1.0);
        [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]
    };
    let mut side = samples
        .iter()
        .map(|&(target, corner)| {
            if corner {
                let k = arclength.partition_point(|value| *value < target);
                cut[k].0
            } else {
                at(target)
            }
        })
        .collect::<Vec<_>>();
    side[0] = cut[0].0;
    let end = side.len() - 1;
    side[end] = cut[cut.len() - 1].0;
    let mut deviation = 0.0_f64;
    let mut segment = 0;
    let along = samples.iter().map(|sample| sample.0).collect::<Vec<_>>();
    for (k, point) in cut.iter().enumerate() {
        while segment + 2 < along.len() && along[segment + 1] < arclength[k] {
            segment += 1;
        }
        deviation = deviation.max(segment_offset(point.0, side[segment], side[segment + 1]));
    }
    (side, deviation)
}

fn invalid(message: impl Into<String>) -> BladeRowError {
    BladeRowError::Invalid(message.into())
}

/// Units of a cut loop per metre: 1000 for `"mm"`, 1 for `"m"`.
pub fn units_per_metre(unit: &str) -> Result<f64, BladeRowError> {
    match unit {
        "mm" => Ok(1e3),
        "m" => Ok(1.0),
        other => Err(invalid(format!(
            "a cut loop's unit is \"mm\" or \"m\", not {other:?}"
        ))),
    }
}

/// The sharp corners within the edge window around `anchor`, refused beyond two.
fn edge_corners(
    line: &Polyline<'_>,
    sharp: &[usize],
    anchor: usize,
    window: f64,
    edge: &str,
) -> Result<Vec<usize>, BladeRowError> {
    let corners = sharp
        .iter()
        .copied()
        .filter(|&k| line.offset(anchor, k).abs() <= window)
        .collect::<Vec<_>>();
    if corners.len() > 2 {
        return Err(invalid(format!(
            "the {edge} window of the planar loop holds {} sharp vertices (turning at least \
             {SHARP_CORNER_DEG} degrees within {window:e} m of the flow extreme); the edge rule \
             accepts a round edge (none), a sharp edge (one corner) or a blunt edge (two corners)",
            corners.len()
        )));
    }
    Ok(corners)
}

/// The extreme of a round TE along its camber bisector, iterated from `anchor`.
fn camber_trailing_edge(
    line: &Polyline<'_>,
    anchor: usize,
    window: f64,
) -> Result<EdgeLandmark, BladeRowError> {
    let mut vertex = anchor;
    let mut seen = vec![anchor];
    for iteration in 1..=MAX_EDGE_ITERATIONS {
        let s = line.sig[vertex];
        let (before, after) = (line.at(s - window), line.at(s + window));
        let middle = [0.5 * (before[0] + after[0]), 0.5 * (before[1] + after[1])];
        let toward = sub(line.points[vertex], middle);
        let length = toward[0].hypot(toward[1]);
        if length.is_nan() || length <= 0.0 {
            return Err(invalid(
                "the trailing edge's camber bisector is undefined (the edge window spans a straight run)",
            ));
        }
        let direction = [toward[0] / length, toward[1] / length];
        let mut next = vertex;
        let mut best = f64::NEG_INFINITY;
        for k in line.window(vertex, window) {
            let value = dot(line.points[k], direction);
            if value > best {
                (best, next) = (value, k);
            }
        }
        let landmark = |vertex: usize, converged: bool| EdgeLandmark {
            kind: EdgeKind::Round,
            point_m: line.points[vertex],
            vertex: Some(vertex),
            corners: Vec::new(),
            direction,
            iterations: iteration,
            converged,
        };
        if next == vertex {
            return Ok(landmark(vertex, true));
        }
        if let Some(position) = seen.iter().position(|&k| k == next) {
            let lowest = *seen[position..].iter().min().expect("a cycle");
            return Ok(landmark(lowest, false));
        }
        seen.push(next);
        vertex = next;
    }
    Err(invalid(format!(
        "the trailing edge's camber bisector did not settle in {MAX_EDGE_ITERATIONS} steps"
    )))
}

impl PlanarLoop {
    /// An authority from a loop as cut in `unit` (`"mm"` or `"m"`; divided by the unit's count per
    /// metre, which gives the correctly rounded metre value of a decimal millimetre value), a last
    /// vertex within [`REPEAT_TOLERANCE`] of the bounding-box diagonal of the first dropped as the
    /// closing repeat, sealed.
    #[allow(clippy::too_many_arguments)]
    pub fn from_cut(
        name: String,
        points: &[Point2],
        unit: &str,
        pitch_m: f64,
        flow_direction: Point2,
        sources: Vec<SourceFile>,
        section_plane: SectionPlane,
        authority: String,
        extractor: String,
    ) -> Result<Self, BladeRowError> {
        let per_m = units_per_metre(unit)?;
        let mut points = points
            .iter()
            .map(|point| [point[0] / per_m, point[1] / per_m])
            .collect::<Vec<_>>();
        if points.len() > 1 {
            let diagonal = bounding_diagonal(&points);
            if distance(points[0], points[points.len() - 1]) <= REPEAT_TOLERANCE * diagonal {
                points.pop();
            }
        }
        Self {
            schema_version: PLANAR_LOOP_SCHEMA_VERSION,
            semantic_sha256: String::new(),
            name,
            points_m: points,
            pitch_m,
            flow_direction,
            length_unit: LengthUnit::Metre,
            provenance: PlanarLoopProvenance {
                sources,
                section_plane,
                authority,
                extractor,
                input_length_unit: unit.to_string(),
                input_scale_to_m: 1.0 / per_m,
            },
        }
        .seal()
    }

    pub fn from_json(text: &str) -> Result<Self, BladeRowError> {
        Ok(serde_json::from_str(text)?)
    }

    pub fn schema() -> Result<Value, BladeRowError> {
        Ok(serde_json::to_value(schema_for!(PlanarLoop))?)
    }

    /// Every field but the edge rule.
    fn validate_fields(&self) -> Result<(), BladeRowError> {
        if self.schema_version != PLANAR_LOOP_SCHEMA_VERSION || self.name.trim().is_empty() {
            return Err(invalid(format!(
                "a planar loop needs schema version {PLANAR_LOOP_SCHEMA_VERSION} and a name"
            )));
        }
        let points = &self.points_m;
        let n = points.len();
        if n < 8 || points.iter().flatten().any(|value| !value.is_finite()) {
            return Err(invalid("a planar loop needs at least 8 finite vertices"));
        }
        let shortest = REPEAT_TOLERANCE * bounding_diagonal(points);
        if distance(points[n - 1], points[0]) <= shortest {
            return Err(invalid(
                "the planar loop repeats its first vertex at the end; store it once",
            ));
        }
        if (0..n - 1).any(|k| distance(points[k], points[k + 1]) <= shortest) {
            return Err(invalid("the planar loop repeats a vertex"));
        }
        let mut closed = points.clone();
        closed.push(points[0]);
        if crosses(&closed, &closed, true) {
            return Err(invalid("the planar loop self-intersects"));
        }
        if !(self.pitch_m.is_finite() && self.pitch_m > 0.0) {
            return Err(invalid("the pitch must be finite and positive"));
        }
        let moved = closed
            .iter()
            .map(|point| [point[0], point[1] + self.pitch_m])
            .collect::<Vec<_>>();
        if crosses(&closed, &moved, false) {
            return Err(invalid(
                "the planar loop crosses its neighbour one pitch away",
            ));
        }
        let flow = self.flow_direction;
        if !(flow[0].is_finite() && flow[1].is_finite())
            || (flow[0].hypot(flow[1]) - 1.0).abs() > UNIT_TOLERANCE
            || flow[0] <= 0.0
        {
            return Err(invalid(
                "the flow direction must be a unit vector with a positive axial component",
            ));
        }
        let provenance = &self.provenance;
        if provenance.sources.is_empty()
            || provenance
                .sources
                .windows(2)
                .any(|pair| pair[1].path <= pair[0].path)
            || provenance.sources.iter().any(|source| {
                source.path.is_empty() || source.role.is_empty() || !is_sha256(&source.sha256)
            })
        {
            return Err(invalid(
                "provenance needs at least one source, uniquely sorted by path, each with a role and a 64-digit SHA-256",
            ));
        }
        let plane = &provenance.section_plane;
        if !plane.origin_m.is_finite()
            || ![plane.normal, plane.axial, plane.pitchwise]
                .into_iter()
                .all(unit)
            || plane.normal.dot(plane.axial).abs() > UNIT_TOLERANCE
            || plane.normal.dot(plane.pitchwise).abs() > UNIT_TOLERANCE
            || plane.axial.dot(plane.pitchwise).abs() > UNIT_TOLERANCE
        {
            return Err(invalid(
                "the section plane needs a finite origin and orthonormal normal, axial and pitchwise directions",
            ));
        }
        if provenance.authority.trim().is_empty()
            || provenance.extractor.trim().is_empty()
            || provenance.input_length_unit.trim().is_empty()
            || !(provenance.input_scale_to_m.is_finite() && provenance.input_scale_to_m > 0.0)
        {
            return Err(invalid(
                "provenance needs an authority, an extractor and the input unit with a positive scale",
            ));
        }
        if !self.semantic_sha256.is_empty() && !is_sha256(&self.semantic_sha256) {
            return Err(invalid("semantic_sha256 must be empty or 64 hex digits"));
        }
        Ok(())
    }

    /// The fields, and the edge rule finds both edges.
    pub fn validate(&self) -> Result<(), BladeRowError> {
        self.validate_fields()?;
        self.sides().map(|_| ())
    }

    pub fn computed_semantic_sha256(&self) -> Result<String, BladeRowError> {
        let mut value = serde_json::to_value(self)?;
        value
            .as_object_mut()
            .expect("PlanarLoop serializes as an object")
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
            return Err(invalid(format!(
                "semantic_sha256 mismatch: stored {}, computed {computed}",
                self.semantic_sha256
            )));
        }
        Ok(())
    }

    /// The edge rule's record (module documentation).
    pub fn landmarks(&self) -> Result<LoopLandmarks, BladeRowError> {
        self.validate_fields()?;
        Ok(self.sides()?.0)
    }

    /// The landmarks and the lower and upper sides from the LE to the TE.
    fn sides(&self) -> Result<(LoopLandmarks, Vec<Point2>, Vec<Point2>), BladeRowError> {
        let points = &self.points_m;
        let line = Polyline::new(points);
        let n = points.len();
        let flow = self.flow_direction;
        let mut extremes = (0, 0);
        for k in 1..n {
            if dot(points[k], flow) < dot(points[extremes.0], flow) {
                extremes.0 = k;
            }
            if dot(points[k], flow) > dot(points[extremes.1], flow) {
                extremes.1 = k;
            }
        }
        let (le_anchor, te_anchor) = extremes;
        let anchor_chord = distance(points[le_anchor], points[te_anchor]);
        let window = EDGE_WINDOW_CHORDS * anchor_chord;
        if 2.0 * window >= line.offset(le_anchor, te_anchor).abs() {
            return Err(invalid(
                "the planar loop's edge windows overlap; the loop is not a blade section",
            ));
        }
        let area = (0..n)
            .map(|k| cross(points[k], points[(k + 1) % n]))
            .sum::<f64>();
        let counterclockwise = area > 0.0;
        let lower: isize = if counterclockwise { 1 } else { -1 };
        let sharp = (0..n)
            .filter(|&k| line.turning_deg(k).abs() >= SHARP_CORNER_DEG)
            .collect::<Vec<_>>();
        let no_direction = [0.0, 0.0];
        let corner_edge = |kind: EdgeKind, point_m: Point2, vertex, corners| EdgeLandmark {
            kind,
            point_m,
            vertex,
            corners,
            direction: no_direction,
            iterations: 0,
            converged: true,
        };

        let le_corners = edge_corners(&line, &sharp, le_anchor, window, "leading-edge")?;
        let (leading_edge, start) = match le_corners[..] {
            [] => (
                EdgeLandmark {
                    kind: EdgeKind::Round,
                    point_m: points[le_anchor],
                    vertex: Some(le_anchor),
                    corners: Vec::new(),
                    direction: [-flow[0], -flow[1]],
                    iterations: 0,
                    converged: true,
                },
                Start::Vertex(le_anchor),
            ),
            [corner] => (
                corner_edge(EdgeKind::Sharp, points[corner], Some(corner), vec![corner]),
                Start::Vertex(corner),
            ),
            [first, second] => {
                // The flat runs the short way from one corner to the other.
                let (from, to, step) = if line.offset(first, second) > 0.0 {
                    (first, second, 1)
                } else {
                    (second, first, 1)
                };
                let half = 0.5 * line.offset(from, to);
                let mut k = from;
                let mut run = 0.0;
                loop {
                    let next = line.step(k, step);
                    let length = distance(points[k], points[next]);
                    if run + length >= half {
                        break;
                    }
                    run += length;
                    k = next;
                }
                let next = line.step(k, step);
                let t = (half - run) / distance(points[k], points[next]);
                let (point, start) = if t <= 0.0 {
                    (points[k], Start::Vertex(k))
                } else {
                    let (a, b) = (points[k], points[next]);
                    let point = [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])];
                    (point, Start::Segment { start: k, point })
                };
                let vertex = match start {
                    Start::Vertex(vertex) => Some(vertex),
                    Start::Segment { .. } => None,
                };
                let ordered = if lower > 0 {
                    vec![to, from]
                } else {
                    vec![from, to]
                };
                (corner_edge(EdgeKind::Blunt, point, vertex, ordered), start)
            }
            _ => unreachable!("edge_corners refuses more than two"),
        };
        let start_vertex = match start {
            Start::Vertex(vertex) => vertex,
            Start::Segment { start, .. } => start,
        };

        let te_corners = edge_corners(&line, &sharp, te_anchor, window, "trailing-edge")?;
        let (mut trailing_edge, end) = match te_corners[..] {
            [] => {
                let edge = camber_trailing_edge(&line, te_anchor, window)?;
                let vertex = edge.vertex.expect("a round TE is a vertex");
                (edge, TrailingEnd::Closed(vertex))
            }
            [corner] => (
                corner_edge(EdgeKind::Sharp, points[corner], Some(corner), vec![corner]),
                TrailingEnd::Closed(corner),
            ),
            [first, second] => {
                let (lower_corner, upper_corner) = if line.steps(start_vertex, first, lower)
                    < line.steps(start_vertex, second, lower)
                {
                    (first, second)
                } else {
                    (second, first)
                };
                let (a, b) = (points[lower_corner], points[upper_corner]);
                (
                    corner_edge(
                        EdgeKind::Blunt,
                        [0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])],
                        None,
                        vec![lower_corner, upper_corner],
                    ),
                    TrailingEnd::Open {
                        lower: lower_corner,
                        upper: upper_corner,
                    },
                )
            }
            _ => unreachable!("edge_corners refuses more than two"),
        };
        let (lower_end, upper_end) = match end {
            TrailingEnd::Closed(vertex) => (vertex, vertex),
            TrailingEnd::Open { lower, upper } => (lower, upper),
        };
        let lower_cut = walk(&line, &sharp, start, lower, lower_end);
        let upper_cut = walk(&line, &sharp, start, -lower, upper_end);
        if lower_cut.len() < 5 || upper_cut.len() < 5 {
            return Err(invalid(
                "each side of the planar loop needs at least five points between its edges",
            ));
        }
        let (mut dropped, mut offset) = (0, 0.0_f64);
        if let TrailingEnd::Open { lower: from, upper } = end {
            let anchor_tolerance = wall_fidelity_tolerance(anchor_chord);
            let mut k = line.step(from, lower);
            while k != upper {
                let deviation = segment_offset(points[k], points[from], points[upper]);
                if deviation > anchor_tolerance {
                    return Err(invalid(format!(
                        "the blunt trailing edge is not straight: vertex {k} lies {deviation:e} m \
                         off its closure (wall fidelity tolerance {anchor_tolerance:e} m)"
                    )));
                }
                dropped += 1;
                offset = offset.max(deviation);
                k = line.step(k, lower);
            }
        }
        if let TrailingEnd::Open { .. } = end {
            trailing_edge.iterations = 0;
        }
        let (lower_side, lower_deviation) = canonical_side(&lower_cut);
        let (upper_side, upper_deviation) = canonical_side(&upper_cut);
        let landmarks = LoopLandmarks {
            rule: EDGE_RULE.to_string(),
            counterclockwise,
            window_m: window,
            flow_extremes: [le_anchor, te_anchor],
            chord_m: distance(leading_edge.point_m, trailing_edge.point_m),
            leading_edge,
            trailing_edge,
            side_points: [lower_cut.len(), upper_cut.len()],
            canonical_side_points: [lower_side.len(), upper_side.len()],
            canonical_deviation_m: lower_deviation.max(upper_deviation),
            closure_vertices_dropped: dropped,
            closure_offset_m: offset,
        };
        Ok((landmarks, lower_side, upper_side))
    }

    /// The canonical section: the lower side as the pressure side, the upper as the suction side,
    /// the edge rule's record in the selection, and the loop's axial extremes as its declared
    /// stations (a planar loop declares none).
    pub fn canonical_section(&self) -> Result<CanonicalSection, BladeRowError> {
        self.validate_fields()?;
        self.verify_semantic_hash()?;
        let (landmarks, lower, upper) = self.sides()?;
        let axial = self.points_m.iter().map(|point| point[0]);
        let inlet_m = axial.clone().fold(f64::INFINITY, f64::min);
        let outlet_m = axial.fold(f64::NEG_INFINITY, f64::max);
        let pressure_te = *lower.last().expect("five points");
        let suction_te = *upper.last().expect("five points");
        let section = CanonicalSection {
            selection: SectionSelection {
                source_kind: SectionSourceKind::PlanarLoop,
                source_name: self.name.clone(),
                source_semantic_sha256: self.semantic_sha256.clone(),
                span_fraction: None,
                reference_radius_m: None,
                authority: self.provenance.authority.clone(),
                sources: self.provenance.sources.clone(),
                landmarks: Some(landmarks),
            },
            inlet_m,
            outlet_m,
            extrusion_thickness_m: None,
            leading_edge_m: lower[0],
            pressure: SideCurve {
                identity: SideIdentity::Pressure,
                points_m: lower,
                declared_flat_te_endpoint: true,
            },
            suction: SideCurve {
                identity: SideIdentity::Suction,
                points_m: upper,
                declared_flat_te_endpoint: true,
            },
            pressure_trailing_edge_m: pressure_te,
            suction_trailing_edge_m: suction_te,
            trailing_edge_closure_m: [suction_te, pressure_te],
        };
        section.validate()?;
        Ok(section)
    }
}

pub fn planar_loop_schema() -> Result<Value, BladeRowError> {
    PlanarLoop::schema()
}

#[cfg(test)]
mod tests {
    use std::f64::consts::PI;

    use super::*;

    fn plane() -> SectionPlane {
        SectionPlane {
            origin_m: Point3::new(0.0, 0.0, 0.05),
            normal: Point3::new(0.0, 0.0, 1.0),
            axial: Point3::new(1.0, 0.0, 0.0),
            pitchwise: Point3::new(0.0, 1.0, 0.0),
        }
    }

    fn sealed(points: &[Point2], unit: &str, pitch: f64) -> PlanarLoop {
        PlanarLoop::from_cut(
            "example".to_string(),
            points,
            unit,
            pitch,
            [1.0, 0.0],
            vec![SourceFile {
                path: "designs/example/vane.step".to_string(),
                sha256: "0".repeat(64),
                role: "test vane".to_string(),
            }],
            plane(),
            "test".to_string(),
            "test".to_string(),
        )
        .unwrap()
    }

    /// A staggered ellipse (chord 60 mm, 12 % thick), counterclockwise from its local LE; its local
    /// TE, vertex `samples / 2`, is where its symmetry axis meets the loop.
    fn staggered_ellipse(samples: usize, stagger: f64) -> Vec<Point2> {
        let (chord, thickness) = (0.06_f64, 0.12_f64);
        (0..samples)
            .map(|k| {
                let phase = 2.0 * PI * k as f64 / samples as f64;
                let (x, y) = (
                    0.5 * chord * (1.0 - phase.cos()),
                    -0.5 * thickness * chord * phase.sin(),
                );
                [
                    x * stagger.cos() - y * stagger.sin(),
                    x * stagger.sin() + y * stagger.cos(),
                ]
            })
            .collect()
    }

    #[test]
    fn round_edges_take_the_upstream_extreme_and_the_camber_trailing_edge() {
        let points = staggered_ellipse(400, -0.6);
        let case = sealed(&points, "m", 0.06);
        let landmarks = case.landmarks().unwrap();
        assert_eq!(landmarks.rule, EDGE_RULE);
        assert!(landmarks.counterclockwise);
        assert_eq!(landmarks.leading_edge.kind, EdgeKind::Round);
        assert_eq!(landmarks.trailing_edge.kind, EdgeKind::Round);
        assert_eq!(
            landmarks.leading_edge.vertex,
            Some(landmarks.flow_extremes[0])
        );
        assert_eq!(landmarks.leading_edge.direction, [-1.0, 0.0]);
        // The staggered TE is not the axial extreme; the camber bisector finds the symmetry end.
        assert_ne!(landmarks.flow_extremes[1], 200);
        assert_eq!(landmarks.trailing_edge.vertex, Some(200));
        assert!(landmarks.trailing_edge.converged);
        // Both sides hold the LE and the TE.
        assert_eq!(landmarks.side_points[0] + landmarks.side_points[1], 402);
        assert_eq!(landmarks.canonical_side_points, [CANONICAL_SIDE_POINTS; 2]);
        assert!(landmarks.canonical_deviation_m < 1e-5);
        let axis = [(-0.6_f64).cos(), (-0.6_f64).sin()];
        assert!(dot(landmarks.trailing_edge.direction, axis) > 1.0 - 1e-12);
        let section = case.canonical_section().unwrap();
        assert_eq!(
            section.pressure_trailing_edge_m,
            section.suction_trailing_edge_m
        );
        assert_eq!(section.selection.source_kind, SectionSourceKind::PlanarLoop);
        assert_eq!(section.selection.landmarks, Some(landmarks));
        let middle = |side: &[Point2]| side[side.len() / 2][1];
        assert!(middle(&section.pressure.points_m) < middle(&section.suction.points_m));
    }

    #[test]
    fn intake_scales_drops_the_closing_repeat_and_hashes_semantically() {
        let mut millimetres = staggered_ellipse(200, -0.6)
            .iter()
            .map(|point| [point[0] * 1e3, point[1] * 1e3])
            .collect::<Vec<_>>();
        millimetres.push(millimetres[0]);
        let case = sealed(&millimetres, "mm", 0.06);
        assert_eq!(case.points_m.len(), 200);
        assert_eq!(
            case.points_m[7],
            [millimetres[7][0] / 1e3, millimetres[7][1] / 1e3]
        );
        assert_eq!(case.provenance.input_scale_to_m, 1e-3);
        assert!(units_per_metre("in").is_err());
        assert_eq!(case.provenance.input_length_unit, "mm");
        case.verify_semantic_hash().unwrap();
        let back = PlanarLoop::from_json(&serde_json::to_string(&case).unwrap()).unwrap();
        assert_eq!(back, case);
        let mut moved = case.clone();
        moved.points_m[3][1] += 1e-9;
        assert!(moved.verify_semantic_hash().is_err());
        let mut points = case.points_m.clone();
        points.reverse();
        let reversed = sealed(&points, "m", 0.06);
        let (forward, backward) = (case.landmarks().unwrap(), reversed.landmarks().unwrap());
        assert!(!backward.counterclockwise);
        assert_eq!(forward.leading_edge.point_m, backward.leading_edge.point_m);
        assert_eq!(
            forward.trailing_edge.point_m,
            backward.trailing_edge.point_m
        );
        let (a, b) = (
            case.canonical_section().unwrap(),
            reversed.canonical_section().unwrap(),
        );
        assert_eq!(a.pressure.points_m, b.pressure.points_m);
        assert_eq!(a.suction.points_m, b.suction.points_m);
    }

    #[test]
    fn sharp_edges_are_their_corners() {
        // A biconvex lens from (0, 0) to (0.05, 0): both edges are wedges turning 144 degrees.
        let (radius, centre) = (0.080_125_f64, 0.076_125_f64);
        let arc = |x: f64| centre - (radius * radius - (x - 0.025) * (x - 0.025)).sqrt();
        let mut lens = (0..=50)
            .map(|k| {
                let x = 0.05 * k as f64 / 50.0;
                [x, arc(x).min(0.0)]
            })
            .collect::<Vec<_>>();
        lens[0] = [0.0, 0.0];
        lens[50] = [0.05, 0.0];
        lens.extend((1..50).rev().map(|k| {
            let x = 0.05 * k as f64 / 50.0;
            [x, -arc(x).min(0.0)]
        }));
        let landmarks = sealed(&lens, "m", 0.03).landmarks().unwrap();
        assert_eq!(landmarks.leading_edge.kind, EdgeKind::Sharp);
        assert_eq!(landmarks.trailing_edge.kind, EdgeKind::Sharp);
        assert_eq!(landmarks.leading_edge.point_m, [0.0, 0.0]);
        assert_eq!(landmarks.trailing_edge.point_m, [0.05, 0.0]);
        assert_eq!(landmarks.trailing_edge.corners, vec![50]);
    }

    /// NACA 0012 with its open TE (chord 0.1 m, cosine spacing) closed by a flat through `(c, 0)`.
    fn blunt_naca(samples: usize) -> Vec<Point2> {
        let half = |x: f64| {
            0.6 * (0.2969 * x.sqrt() - 0.1260 * x - 0.3516 * x * x + 0.2843 * x.powi(3)
                - 0.1015 * x.powi(4))
                * 0.1
        };
        let x = (0..=samples)
            .map(|k| 0.1 * 0.5 * (1.0 - (PI * k as f64 / samples as f64).cos()))
            .collect::<Vec<_>>();
        let mut points = x.iter().map(|&x| [x, -half(x / 0.1)]).collect::<Vec<_>>();
        points.push([0.1, 0.0]);
        points.extend(x[1..].iter().rev().map(|&x| [x, half(x / 0.1)]));
        points
    }

    #[test]
    fn a_blunt_trailing_edge_is_open_between_its_corners() {
        let points = blunt_naca(80);
        let case = sealed(&points, "m", 0.04);
        let landmarks = case.landmarks().unwrap();
        assert_eq!(landmarks.leading_edge.kind, EdgeKind::Round);
        assert_eq!(landmarks.leading_edge.point_m, [0.0, 0.0]);
        assert_eq!(landmarks.trailing_edge.kind, EdgeKind::Blunt);
        assert_eq!(landmarks.trailing_edge.corners, vec![80, 82]);
        assert_eq!(landmarks.closure_vertices_dropped, 1);
        assert_eq!(landmarks.closure_offset_m, 0.0);
        assert_eq!(landmarks.canonical_side_points, [CANONICAL_SIDE_POINTS; 2]);
        let section = case.canonical_section().unwrap();
        assert_eq!(section.pressure_trailing_edge_m, points[80]);
        assert_eq!(section.suction_trailing_edge_m, points[82]);
        assert!(section.trailing_edge_thickness_m() > 0.0);
    }

    #[test]
    fn crossings_beyond_roundoff_are_found_at_blade_scale() {
        let closed = |points: &[Point2]| {
            let mut closed = points.to_vec();
            closed.push(points[0]);
            closed
        };
        let ellipse = closed(&staggered_ellipse(100, -0.6));
        let moved = |dy: f64| {
            ellipse
                .iter()
                .map(|p| [p[0], p[1] + dy])
                .collect::<Vec<_>>()
        };
        assert!(crosses(&ellipse, &moved(0.005), false));
        assert!(!crosses(&ellipse, &moved(0.06), false));
        assert!(!crosses(&ellipse, &ellipse, true));
        let mut twisted = staggered_ellipse(100, -0.6);
        twisted.swap(30, 31);
        assert!(crosses(&closed(&twisted), &closed(&twisted), true));
        let square = closed(&[[0.0, 0.0], [1e-3, 0.0], [1e-3, 1e-3], [0.0, 1e-3]]);
        let offset = square
            .iter()
            .map(|p| [p[0] + 5e-4, p[1] + 5e-4])
            .collect::<Vec<_>>();
        assert!(crosses(&square, &offset, false));
    }

    #[test]
    fn invalid_loops_fail_closed() {
        let case = sealed(&staggered_ellipse(100, -0.6), "m", 0.06);
        let refused = |change: &dyn Fn(&mut PlanarLoop)| {
            let mut changed = case.clone();
            change(&mut changed);
            changed.validate().is_err()
        };
        assert!(refused(&|c| c.pitch_m = 0.005));
        assert!(refused(&|c| c.flow_direction = [-1.0, 0.0]));
        assert!(refused(&|c| c.flow_direction = [0.6, 0.6]));
        assert!(refused(&|c| c.points_m.push(c.points_m[0])));
        assert!(refused(&|c| c.points_m.swap(10, 60)));
        assert!(refused(&|c| c.points_m.truncate(7)));
        assert!(refused(
            &|c| c.provenance.section_plane.axial = Point3::new(0.0, 0.0, 1.0)
        ));
        assert!(refused(&|c| c.provenance.sources.clear()));
        assert!(refused(&|c| c.provenance.input_scale_to_m = 0.0));
        assert!(refused(&|c| c.schema_version = 2));
    }
}
