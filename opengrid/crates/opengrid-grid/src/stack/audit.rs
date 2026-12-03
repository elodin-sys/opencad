//! Geometric audits of a stacked row that need the blade surface or the stream surfaces: QT-6 on
//! every wall patch (the blade's wall nodes and face centres against the spec surface; the
//! blade-end face and every endwall patch against its surface of revolution) and the in-plane
//! adjacent-cell area ratio of every span (D42). They read only the stored points, the layout's
//! numbering and the span fractions, so a stored [`super::RowMesh`] is audited without its
//! solves.

use opengrid_geom::Point3;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use super::feasibility::CellSite;
use super::mesh::Numbering;
use super::stream::{BladeRow, PlaneMap, RowFrame, SpanSection};
use super::{StackError, at_span};
use crate::planar::Point;

/// Gauss–Newton steps of the projection onto the spec surface, the forward-difference step and the
/// parameter change at which it stops.
const PROJECTION_STEPS: usize = 12;
const PROJECTION_STEP: f64 = 1e-7;
const PROJECTION_TOLERANCE: f64 = 1e-13;
/// The D42 bulk adjacent-cell area ratio target (order 040; a note, not a gate).
pub const BULK_RATIO_TARGET: f64 = 3.0;
/// A blade face whose projection reports more than this fraction of the chordal threshold is
/// projected again from each of its corners' feet; a start that comes out more than
/// `RECHECK_GAIN` closer replaces the first foot.
pub const RECHECK_FRACTION: f64 = 0.25;
pub const RECHECK_GAIN: f64 = 1e-3;
/// A wall node whose projection reports more than this (a quarter of QT-6's 1 µm node threshold)
/// is projected again from its neighbour's foot and its own foot at the previous span.
pub const RECHECK_NODE_M: f64 = 0.25e-6;

/// The bracketed 1-D search in `u` of a projection whose rechecked Gauss–Newton foot is still far
/// (a stall at a slope break of the section, such as Candidate-A's nose/taper join, order 067 §12
/// item 5): `BRACKET_SAMPLES` samples over ±`BRACKET_U` around the foot on its own stream surface,
/// then `GOLDEN_STEPS` golden-section steps between the best sample's neighbours, polished by
/// Gauss–Newton.
const BRACKET_U: f64 = 0.01;
const BRACKET_SAMPLES: usize = 64;
const GOLDEN_STEPS: usize = 60;

/// [`project`]'s foot `(d, u, v)` of `x`, or the bracketed search's from it when that is nearer.
fn bracketed(
    blade: &BladeRow,
    x: Point3,
    newton_foot: (f64, f64, f64),
) -> Result<(f64, f64, f64), StackError> {
    let (_, u0, v0) = newton_foot;
    let distance = |u: f64| -> Result<f64, StackError> {
        Ok((blade.point(u, v0).map_err(at_span(v0))? - x).norm())
    };
    let at = |i: usize| {
        (u0 - BRACKET_U + 2.0 * BRACKET_U * i as f64 / BRACKET_SAMPLES as f64).clamp(0.0, 1.0)
    };
    let mut best = (f64::INFINITY, 0);
    for i in 0..=BRACKET_SAMPLES {
        let d = distance(at(i))?;
        if d < best.0 {
            best = (d, i);
        }
    }
    let (mut a, mut b) = (
        at(best.1.saturating_sub(1)),
        at((best.1 + 1).min(BRACKET_SAMPLES)),
    );
    let ratio = 0.5 * (5f64.sqrt() - 1.0);
    let (mut c, mut d) = (b - ratio * (b - a), a + ratio * (b - a));
    let (mut fc, mut fd) = (distance(c)?, distance(d)?);
    for _ in 0..GOLDEN_STEPS {
        if fc < fd {
            (b, d, fd) = (d, c, fc);
            c = b - ratio * (b - a);
            fc = distance(c)?;
        } else {
            (a, c, fc) = (c, d, fd);
            d = a + ratio * (b - a);
            fd = distance(d)?;
        }
    }
    let u1 = if fc < fd { c } else { d };
    let polished = project(blade, x, u1, v0)?;
    let searched = if polished.0 < fc.min(fd) {
        polished
    } else {
        (fc.min(fd), u1, v0)
    };
    Ok(if searched.0 < newton_foot.0 {
        searched
    } else {
        newton_foot
    })
}

/// Gauss–Newton projection of `x` onto the spec surface from `(u, v)`: the distance and the foot.
fn project(
    blade: &BladeRow,
    x: Point3,
    mut u: f64,
    mut v: f64,
) -> Result<(f64, f64, f64), StackError> {
    let point = |u: f64, v: f64| blade.point(u, v).map_err(at_span(v));
    let mut p = point(u, v)?;
    for _ in 0..PROJECTION_STEPS {
        let r = p - x;
        let uu = if u + PROJECTION_STEP > 1.0 {
            u - PROJECTION_STEP
        } else {
            u + PROJECTION_STEP
        };
        let pu = (point(uu, v)? - p) / (uu - u);
        let pv = (point(u, v + PROJECTION_STEP)? - p) / PROJECTION_STEP;
        let (a, b, c) = (pu.dot(pu), pu.dot(pv), pv.dot(pv));
        let (gu, gv) = (pu.dot(r), pv.dot(r));
        let det = a * c - b * b;
        if det.abs() < 1e-300 {
            break;
        }
        let du = -(c * gu - b * gv) / det;
        let dv = -(a * gv - b * gu) / det;
        u = (u + du).clamp(0.0, 1.0);
        v = (v + dv).clamp(
            super::stream::NEWTON_SPAN_RANGE[0],
            super::stream::NEWTON_SPAN_RANGE[1],
        );
        p = point(u, v)?;
        if du.abs() < PROJECTION_TOLERANCE && dv.abs() < PROJECTION_TOLERANCE {
            break;
        }
    }
    Ok(((p - x).norm(), u, v))
}

/// `u` of a planar wall point from its section's loop; `None` on an open TE's closure segment.
fn u_guess(section: &SpanSection, q: Point) -> Option<f64> {
    let sec = &section.section;
    let u = &sec.analytic.as_ref()?.u;
    let pts = &sec.loop_m;
    let n = pts.len();
    let segment = |a: Point, b: Point| {
        let ab = [b[0] - a[0], b[1] - a[1]];
        let l2 = ab[0] * ab[0] + ab[1] * ab[1];
        let t = if l2 > 0.0 {
            (((q[0] - a[0]) * ab[0] + (q[1] - a[1]) * ab[1]) / l2).clamp(0.0, 1.0)
        } else {
            0.0
        };
        let d = [a[0] + t * ab[0] - q[0], a[1] + t * ab[1] - q[1]];
        (d[0] * d[0] + d[1] * d[1], t)
    };
    let mut best = (f64::INFINITY, 0usize, 0.0);
    let segments = if sec.closed_te { n } else { n - 1 };
    for k in 0..segments {
        let (d, t) = segment(pts[k], pts[(k + 1) % n]);
        if d < best.0 {
            best = (d, k, t);
        }
    }
    if !sec.closed_te && segment(pts[n - 1], pts[0]).0 < best.0 {
        return None;
    }
    let (_, k, t) = best;
    let ub = if k + 1 == n { 1.0 } else { u[k + 1] };
    Some(u[k] + t * (ub - u[k]))
}

fn percentile(values: &mut [f64], q: f64) -> f64 {
    if values.is_empty() {
        return 0.0;
    }
    values.sort_by(f64::total_cmp);
    values[((values.len() - 1) as f64 * q).round() as usize]
}

/// QT-6 on the blade patch.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct BladeFidelity {
    /// Wall nodes projected (the open-TE closure nodes are not on the blade surface).
    pub nodes: usize,
    pub closure_nodes: usize,
    pub node_max_m: f64,
    pub node_p50_m: f64,
    pub node_p95_m: f64,
    /// Blade face centres projected (faces spanning the closure excluded).
    pub faces: usize,
    pub chordal_max_m: f64,
    pub chordal_p50_m: f64,
    pub chordal_p95_m: f64,
    /// max(0.1 % chord, 0.1 × the blade first layer).
    pub chordal_threshold_m: f64,
    /// The legacy 0.1 mm screen value: the larger of the node and chordal maxima.
    pub legacy_screen_m: f64,
    /// Largest |v − η| of the projected feet (the span parameter's offset from the surface).
    pub span_offset_max: f64,
}

/// The worst bulk face of the per-span adjacent-cell ratio.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct AdjacentSite {
    pub ratio: f64,
    pub span: usize,
    pub eta: f64,
    pub cells: [CellSite; 2],
    /// Midpoint of the shared edge at that span.
    pub location_m: Point3,
}

/// D42 over every span: the larger over the smaller planar cell area across each internal and
/// periodic edge, the ring's layer edges apart (wall-normal family, set by the growth law).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SpanAdjacency {
    pub bulk: Option<AdjacentSite>,
    pub bulk_target: f64,
    /// Bulk faces above the target, summed over the spans.
    pub bulk_faces_above_target: usize,
    pub wall_normal_max: f64,
    /// Faces per span.
    pub faces: usize,
    /// Worst bulk ratio of each span.
    pub per_span: Vec<f64>,
}

/// The geometric audits of a stack: QT-6 of the blade and of every other wall patch, D42 over the
/// spans and, with a clearance gap, D42 at the blade end over the footprint (a reported target).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct RowGeometry {
    pub fidelity: BladeFidelity,
    pub walls: Vec<PatchFidelity>,
    pub adjacency: SpanAdjacency,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub footprint_adjacency: Option<FootprintAdjacency>,
}

/// QT-6 on a wall patch beside the blade (the blade-end face `blade_tip` / `blade_root` and every
/// `hub*` and `shroud*` patch) against its surface of revolution `r = r_s(z)`: the blade-end
/// stream surface (the specification has no tip face), or the hub or casing. Nodes and face
/// centres (the chordal deviation) by `|r − r_s(z)|`. The threshold is max(0.1 % local chord, 0.1
/// × the first layer off the patch), the local chord the nearest blade section's: the tip section
/// on the casing side, the root section on the hub side.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct PatchFidelity {
    pub patch: String,
    pub faces: usize,
    pub node_max_m: f64,
    pub node_p50_m: f64,
    pub node_p95_m: f64,
    pub chordal_max_m: f64,
    pub chordal_p50_m: f64,
    pub chordal_p95_m: f64,
    pub local_chord_m: f64,
    pub first_layer_m: f64,
    pub chordal_threshold_m: f64,
    /// The face centre of the largest chordal deviation.
    pub worst_face_centre_m: Option<Point3>,
}

/// The worst footprint edge of D42 at the blade end.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FootprintAdjacency {
    pub ratio: f64,
    pub cells: [CellSite; 2],
    /// Midpoint of the shared edge.
    pub location_m: Point3,
    pub edges: usize,
    pub edges_above_target: usize,
}

fn quad_area(points: &[Point], q: [usize; 4]) -> f64 {
    let mut twice = 0.0;
    for k in 0..4 {
        let (a, b) = (points[q[k]], points[q[(k + 1) % 4]]);
        twice += a[0] * b[1] - a[1] * b[0];
    }
    0.5 * twice.abs()
}

/// A cell side: the cell, whether it is a ring layer edge, and its two node labels.
type CellSide = (usize, bool, [usize; 2]);

/// The internal and periodic edges of the 2-D numbering as `(cell, cell, edge, wall-normal)`.
fn edge_pairs(numbering: &Numbering) -> Vec<(usize, usize, [usize; 2], bool)> {
    use std::collections::HashMap;
    // A periodic row-J node stands for its row-0 mate.
    let mut alias: Vec<usize> = (0..numbering.points).collect();
    for [a, b] in &numbering.periodic_pairs {
        alias[*b] = *a;
    }
    let mut edges: HashMap<(usize, usize), Vec<CellSide>> = HashMap::new();
    for (c, q) in numbering.quads.iter().enumerate() {
        for k in 0..4 {
            let (p, r) = (q[k], q[(k + 1) % 4]);
            let (a, b) = (alias[p], alias[r]);
            // A ring layer edge joins two nodes of one ring layer.
            let layer_edge = numbering.ring_cell[c].is_some() && (k == 1 || k == 3);
            edges
                .entry((a.min(b), a.max(b)))
                .or_default()
                .push((c, layer_edge, [p, r]));
        }
    }
    let mut pairs: Vec<(usize, usize, [usize; 2], bool)> = edges
        .values()
        .filter(|v| v.len() == 2)
        .map(|v| (v[0].0, v[1].0, v[0].2, v[0].1 && v[1].1))
        .collect();
    pairs.sort_unstable();
    pairs
}

/// The geometric audits of a stored row against the blade surface of its sealed `case`, with the
/// QT-6 chordal threshold max(0.1 % chord, 0.1 × the blade first layer).
pub fn row_geometry_of(
    row: &super::RowMesh,
    case: opengrid_geom::BladeRowSpec,
) -> Result<RowGeometry, StackError> {
    if case.semantic_sha256 != row.case_semantic_sha256 {
        return Err(StackError::Spec(
            "the blade row is not the row mesh's case".to_string(),
        ));
    }
    let params = super::StackParams::from_spec(&row.spec)?;
    let blade = std::sync::Arc::new(BladeRow::new(case)?);
    let frame = RowFrame::new(
        blade,
        &params.probe_spans,
        &params.stations,
        &params.interior_stations_m,
    )
    .map_err(at_span(0.5))?;
    let threshold = (1e-3 * row.chord_ref_m).max(0.1 * row.first_layer_blade_m);
    let numbering = row.numbering();
    let n2 = numbering.points;
    let first = row.blade_level_offset() * n2;
    let mut geometry = row_geometry(
        &frame,
        &numbering,
        &row.span_fractions,
        &row.points[first..first + row.counts.spans * n2],
        threshold,
    )?;
    geometry.walls = wall_fidelity(&frame, row)?;
    geometry.footprint_adjacency = match row.gap.as_ref() {
        Some(gap) => footprint_adjacency(&frame, row, &numbering, gap)?,
        None => None,
    };
    Ok(geometry)
}

fn sorted_percentiles(values: &mut [f64]) -> [f64; 3] {
    let max = values.iter().copied().fold(0.0, f64::max);
    [percentile(values, 0.5), percentile(values, 0.95), max]
}

/// QT-6 of `row`'s wall patches beside the blade on `frame` ([`PatchFidelity`]), in patch order.
fn wall_fidelity(frame: &RowFrame, row: &super::RowMesh) -> Result<Vec<PatchFidelity>, StackError> {
    use super::gap::GapEnd;
    let family = &frame.blade.family;
    let gap = row.gap.as_ref();
    let meshed = |end: GapEnd| gap.filter(|g| g.end == end);
    let chord = |eta: f64| -> Result<f64, StackError> {
        Ok(SpanSection::new(frame, eta)
            .map_err(at_span(eta))?
            .section
            .chord_m())
    };
    let (tip_chord, root_chord) = (chord(1.0)?, chord(0.0)?);
    let endwall_layer =
        |end: GapEnd| meshed(end).map_or(row.first_layer_endwall_m, |g| g.endwall_spacing_m);
    let mut out = Vec::new();
    for patch in &row.patches {
        let name = patch.name.as_str();
        // The surface, the local chord and the first layer off the patch.
        let (radius, local_chord, first_layer): (Box<dyn Fn(f64) -> f64>, f64, f64) =
            if name.starts_with("shroud") {
                let g = meshed(GapEnd::Tip).map_or(0.0, |g| g.gap_m);
                (
                    Box::new(move |z| family.radius(z, 1.0) + g),
                    tip_chord,
                    endwall_layer(GapEnd::Tip),
                )
            } else if name.starts_with("hub") {
                let g = meshed(GapEnd::Hub).map_or(0.0, |g| g.gap_m);
                (
                    Box::new(move |z| family.radius(z, 0.0) - g),
                    root_chord,
                    endwall_layer(GapEnd::Hub),
                )
            } else if let Some(g) = gap.filter(|g| name == g.end.patch()) {
                let eta = g.end.eta();
                (
                    Box::new(move |z| family.radius(z, eta)),
                    if g.end == GapEnd::Tip {
                        tip_chord
                    } else {
                        root_chord
                    },
                    g.blade_end_spacing_m,
                )
            } else {
                continue;
            };
        let mut nodes = Vec::with_capacity(4 * patch.faces.len());
        let mut chordal = Vec::with_capacity(patch.faces.len());
        let mut worst: Option<(f64, Point3)> = None;
        for face in &patch.faces {
            for v in face {
                let p = row.points[*v];
                nodes.push((p.x.hypot(p.y) - radius(p.z)).abs());
            }
            let c = face.iter().fold(Point3::ZERO, |s, v| s + row.points[*v]) / 4.0;
            let d = (c.x.hypot(c.y) - radius(c.z)).abs();
            chordal.push(d);
            if worst.is_none_or(|(w, _)| d > w) {
                worst = Some((d, c));
            }
        }
        let [node_p50_m, node_p95_m, node_max_m] = sorted_percentiles(&mut nodes);
        let [chordal_p50_m, chordal_p95_m, chordal_max_m] = sorted_percentiles(&mut chordal);
        out.push(PatchFidelity {
            patch: patch.name.clone(),
            faces: patch.faces.len(),
            node_max_m,
            node_p50_m,
            node_p95_m,
            chordal_max_m,
            chordal_p50_m,
            chordal_p95_m,
            local_chord_m: local_chord,
            first_layer_m: first_layer,
            chordal_threshold_m: (1e-3 * local_chord).max(0.1 * first_layer),
            worst_face_centre_m: worst.map(|(_, c)| c),
        });
    }
    Ok(out)
}

/// D42 at the blade end of `row`'s gap on `frame`: the footprint cells of the gap layer on the
/// blade-end level (their base quads over a tip, their top quads under a root) and the outer
/// ring's first-layer cells there.
fn footprint_adjacency(
    frame: &RowFrame,
    row: &super::RowMesh,
    numbering: &Numbering,
    gap: &super::gap::GapRecord,
) -> Result<Option<FootprintAdjacency>, StackError> {
    use super::gap::GapEnd;
    let eta = gap.end.eta();
    let map = SpanSection::new(frame, eta).map_err(at_span(eta))?.map;
    let (nq, fq) = (numbering.quads.len(), gap.footprint.quads);
    let (level, first, top) = match gap.end {
        GapEnd::Tip => {
            let level = row.counts.spans - 1;
            (level, level * nq + nq, false)
        }
        GapEnd::Hub => (gap.layers, (gap.layers - 1) * (nq + fq) + nq, true),
    };
    let n2 = numbering.points;
    let planar = |v: usize| map.forward(row.points[v]);
    let mut edges: EdgeCells = std::collections::BTreeMap::new();
    let mut push = |quad: [usize; 4], site: CellSite| {
        let area = quad_area_of(quad.map(planar));
        for k in 0..4 {
            let (a, b) = (quad[k], quad[(k + 1) % 4]);
            edges
                .entry((a.min(b), a.max(b)))
                .or_default()
                .push((area, site, [a, b]));
        }
    };
    for q in 0..fq {
        let cell = row.cells[first + q];
        let quad = if top {
            [cell[4], cell[5], cell[6], cell[7]]
        } else {
            [cell[0], cell[1], cell[2], cell[3]]
        };
        push(quad, gap.footprint.site(q));
    }
    for k in 0..numbering.wall_nodes {
        let quad = [
            numbering.ring(k, 0),
            numbering.ring(k, 1),
            numbering.ring(k + 1, 1),
            numbering.ring(k + 1, 0),
        ]
        .map(|p| level * n2 + p);
        push(quad, CellSite::Ring { k, l: 0 });
    }
    let mut adjacency: Option<FootprintAdjacency> = None;
    let (mut shared, mut above) = (0, 0);
    for entries in edges.values().filter(|v| v.len() == 2) {
        let (a, b) = (&entries[0], &entries[1]);
        let ratio = a.0.max(b.0) / a.0.min(b.0);
        shared += 1;
        if ratio > BULK_RATIO_TARGET {
            above += 1;
        }
        if adjacency.as_ref().is_none_or(|w| ratio > w.ratio) {
            adjacency = Some(FootprintAdjacency {
                ratio,
                cells: [a.1, b.1],
                location_m: (row.points[a.2[0]] + row.points[a.2[1]]) * 0.5,
                edges: 0,
                edges_above_target: 0,
            });
        }
    }
    if let Some(worst) = adjacency.as_mut() {
        worst.edges = shared;
        worst.edges_above_target = above;
    }
    Ok(adjacency)
}

/// The cells (planar area, site, oriented edge) on each edge `(min, max)` of the blade-end level.
type EdgeCells = std::collections::BTreeMap<(usize, usize), Vec<(f64, CellSite, [usize; 2])>>;

fn quad_area_of(p: [Point; 4]) -> f64 {
    let mut twice = 0.0;
    for k in 0..4 {
        twice += p[k][0] * p[(k + 1) % 4][1] - p[k][1] * p[(k + 1) % 4][0];
    }
    0.5 * twice.abs()
}

/// QT-6 fidelity and the per-span D42 ratios of the stack `points` (`[k * n2 + p]`) over the spans
/// `etas` of `frame`, the chordal threshold `chordal_threshold_m`.
pub fn row_geometry(
    frame: &RowFrame,
    numbering: &Numbering,
    etas: &[f64],
    points: &[Point3],
    chordal_threshold_m: f64,
) -> Result<RowGeometry, StackError> {
    let blade = &frame.blade;
    let n2 = numbering.points;
    let pairs = edge_pairs(numbering);
    let mut node_d = Vec::new();
    let mut face_d = Vec::new();
    let mut closure = 0;
    let mut span_offset: f64 = 0.0;
    let mut feet: Vec<Vec<Option<(f64, f64)>>> = Vec::with_capacity(etas.len());
    let mut adjacency = SpanAdjacency {
        bulk: None,
        bulk_target: BULK_RATIO_TARGET,
        bulk_faces_above_target: 0,
        wall_normal_max: 0.0,
        faces: pairs.len(),
        per_span: Vec::with_capacity(etas.len()),
    };
    for (k, &eta) in etas.iter().enumerate() {
        let section = SpanSection::new(frame, eta).map_err(at_span(eta))?;
        let map: &PlaneMap = &section.map;
        let planar: Vec<Point> = points[k * n2..(k + 1) * n2]
            .iter()
            .map(|x| map.forward(*x))
            .collect();
        let mut row = Vec::with_capacity(numbering.wall_nodes);
        for kw in 0..numbering.wall_nodes {
            let id = numbering.ring(kw, 0);
            match u_guess(&section, planar[id]) {
                Some(u0) => {
                    let x = points[k * n2 + id];
                    let (mut d, mut u, mut v) = project(blade, x, u0, eta)?;
                    if d > RECHECK_NODE_M {
                        // A wall node is a point of the surface; a far foot is the projection's
                        // (see the faces below): start again from the neighbouring feet.
                        let starts = [
                            row.last().copied().flatten(),
                            feet.last().and_then(|r: &Vec<Option<(f64, f64)>>| r[kw]),
                        ];
                        for (us, vs) in starts.into_iter().flatten() {
                            let (dc, uc, vc) = project(blade, x, us, vs)?;
                            if dc < (1.0 - RECHECK_GAIN) * d {
                                (d, u, v) = (dc, uc, vc);
                            }
                        }
                    }
                    if d > RECHECK_NODE_M {
                        (d, u, v) = bracketed(blade, x, (d, u, v))?;
                    }
                    span_offset = span_offset.max((v - eta).abs());
                    node_d.push(d);
                    row.push(Some((u, v)));
                }
                None => {
                    closure += 1;
                    row.push(None);
                }
            }
        }
        feet.push(row);
        let areas: Vec<f64> = numbering
            .quads
            .iter()
            .map(|q| quad_area(&planar, *q))
            .collect();
        let mut worst: f64 = 0.0;
        for &(a, b, edge, normal) in &pairs {
            let ratio = areas[a].max(areas[b]) / areas[a].min(areas[b]);
            if normal {
                adjacency.wall_normal_max = adjacency.wall_normal_max.max(ratio);
                continue;
            }
            worst = worst.max(ratio);
            if ratio > BULK_RATIO_TARGET {
                adjacency.bulk_faces_above_target += 1;
            }
            if adjacency.bulk.as_ref().is_none_or(|s| ratio > s.ratio) {
                adjacency.bulk = Some(AdjacentSite {
                    ratio,
                    span: k,
                    eta,
                    cells: [numbering.site(a), numbering.site(b)],
                    location_m: (points[k * n2 + edge[0]] + points[k * n2 + edge[1]]) * 0.5,
                });
            }
        }
        adjacency.per_span.push(worst);
    }
    for k in 0..etas.len().saturating_sub(1) {
        for kw in 0..numbering.wall_nodes {
            let (Some(a), Some(b)) = (feet[k][kw], feet[k + 1][(kw + 1) % numbering.wall_nodes])
            else {
                continue;
            };
            if (a.0 - b.0).abs() > 0.5 {
                continue;
            }
            let ids = [
                k * n2 + numbering.ring(kw, 0),
                k * n2 + numbering.ring(kw + 1, 0),
                (k + 1) * n2 + numbering.ring(kw + 1, 0),
                (k + 1) * n2 + numbering.ring(kw, 0),
            ];
            let centre = ids.iter().fold(Point3::ZERO, |s, i| s + points[*i]) / 4.0;
            let mut foot = project(blade, centre, 0.5 * (a.0 + b.0), 0.5 * (a.1 + b.1))?;
            if foot.0 > RECHECK_FRACTION * chordal_threshold_m {
                // The surface is only C0 at a sharp edge and folds in D36 zones, where the
                // projection from the mean foot can stop on a far stationary point; the face's
                // corners lie on the surface, so their feet start the projection near the
                // nearest point.
                let corners = [
                    feet[k][kw],
                    feet[k][(kw + 1) % numbering.wall_nodes],
                    feet[k + 1][(kw + 1) % numbering.wall_nodes],
                    feet[k + 1][kw],
                ];
                for (u, v) in corners.into_iter().flatten() {
                    let corner_foot = project(blade, centre, u, v)?;
                    if corner_foot.0 < (1.0 - RECHECK_GAIN) * foot.0 {
                        foot = corner_foot;
                    }
                }
            }
            if foot.0 > RECHECK_FRACTION * chordal_threshold_m {
                foot = bracketed(blade, centre, foot)?;
            }
            face_d.push(foot.0);
        }
    }
    let (nodes, faces) = (node_d.len(), face_d.len());
    let [node_p50, node_p95, node_max] = sorted_percentiles(&mut node_d);
    let [chordal_p50, chordal_p95, chordal_max] = sorted_percentiles(&mut face_d);
    let fidelity = BladeFidelity {
        nodes,
        closure_nodes: closure,
        node_max_m: node_max,
        node_p50_m: node_p50,
        node_p95_m: node_p95,
        faces,
        chordal_max_m: chordal_max,
        chordal_p50_m: chordal_p50,
        chordal_p95_m: chordal_p95,
        chordal_threshold_m,
        legacy_screen_m: node_max.max(chordal_max),
        span_offset_max: span_offset,
    };
    Ok(RowGeometry {
        fidelity,
        walls: Vec::new(),
        adjacency,
        footprint_adjacency: None,
    })
}
