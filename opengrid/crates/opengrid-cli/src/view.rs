//! `opengrid view`: a review GLB of a mesh's boundary patches, colour-coded by patch kind, an
//! optional overlay of each quality set's worst cells, and a self-contained HTML viewer that loads
//! the GLB. Review artefacts only, never acceptance evidence (NFR-6, WA-10).
//!
//! Output size is bounded for meshes of any size: only boundary faces are drawn, fan-triangulated.
//! When they exceed `max_triangles`, every patch is decimated by vertex clustering on one uniform
//! grid of spacing `h`: a vertex moves to the mean of its grid cell's vertices in that patch, and
//! triangles that collapse or repeat are dropped. `h` starts at `sqrt(2 A / max_triangles)` for the
//! boundary area `A` and grows by [`SPACING_GROWTH`] until the kept triangles fit. The overlay is
//! never decimated. The GLB, the HTML and `view.json` depend only on the mesh, its stored report
//! and the options (no time, host or absolute path), so two runs write identical bytes.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use opengrid_geom::Point3;
use opengrid_io::{
    HexMesh, PolyMesh, Su2Element, is_row_mesh_path, read_poly_mesh, read_row_mesh, read_su2,
};
use opengrid_quality::{DEFAULT_TARGETS, QualityProfile, audit_poly_mesh};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

pub const DEFAULT_MAX_TRIANGLES: usize = 1_000_000;
pub const SPACING_GROWTH: f64 = 1.25;
pub const GLB_FILE: &str = "view.glb";
pub const HTML_FILE: &str = "view.html";
pub const RECORD_FILE: &str = "view.json";
const HTML_TEMPLATE: &str = include_str!("view.html");

/// What a patch is, for its colour: walls by role, the open boundaries, and the two couplings.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Blade,
    Hub,
    Shroud,
    Wall,
    Inlet,
    Outlet,
    Periodic,
    Interface,
    Empty,
    Patch,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Self::Blade => "blade",
            Self::Hub => "hub",
            Self::Shroud => "shroud",
            Self::Wall => "wall",
            Self::Inlet => "inlet",
            Self::Outlet => "outlet",
            Self::Periodic => "periodic",
            Self::Interface => "interface",
            Self::Empty => "empty",
            Self::Patch => "patch",
        }
    }

    /// Base colour, RGBA in [0, 1]; the casing and the couplings are translucent so the blades
    /// stay visible.
    pub fn colour(self) -> [f64; 4] {
        match self {
            Self::Blade => [0.85, 0.65, 0.13, 1.0],
            Self::Hub => [0.42, 0.48, 0.55, 1.0],
            Self::Shroud => [0.60, 0.65, 0.71, 0.25],
            Self::Wall => [0.55, 0.43, 0.31, 1.0],
            Self::Inlet => [0.23, 0.51, 0.96, 0.6],
            Self::Outlet => [0.55, 0.36, 0.96, 0.6],
            Self::Periodic => [0.06, 0.73, 0.51, 0.35],
            Self::Interface => [0.96, 0.62, 0.04, 0.5],
            Self::Empty => [0.80, 0.80, 0.80, 0.3],
            Self::Patch => [0.64, 0.64, 0.64, 0.6],
        }
    }
}

/// The overlay's colour (magenta, distinct from every patch kind).
const OVERLAY_COLOUR: [f64; 4] = [1.0, 0.0, 1.0, 1.0];

/// A patch's kind from its name and, when the format records one, its OpenFOAM type. Couplings
/// go by type first (`cyclic` periodic, `cyclicAMI` interface), then by the writers' names
/// (`periodic*`, `mix*` station markers); walls by role prefix.
pub fn classify(name: &str, patch_type: Option<&str>) -> Kind {
    match patch_type {
        Some("cyclic") => return Kind::Periodic,
        Some("cyclicAMI") => return Kind::Interface,
        Some("empty") => return Kind::Empty,
        _ => {}
    }
    let lower = name.to_ascii_lowercase();
    let stem = lower.trim_end_matches(|c: char| c.is_ascii_digit());
    if stem.starts_with("periodic") {
        Kind::Periodic
    } else if stem.starts_with("mix") || stem.contains("interface") {
        Kind::Interface
    } else if stem.starts_with("inlet") {
        Kind::Inlet
    } else if stem.starts_with("outlet") {
        Kind::Outlet
    } else if stem.contains("leak") || patch_type == Some("patch") {
        Kind::Patch
    } else if stem.starts_with("blade") {
        Kind::Blade
    } else if stem.starts_with("hub") {
        Kind::Hub
    } else if stem.starts_with("shroud") || stem.starts_with("casing") {
        Kind::Shroud
    } else if patch_type == Some("wall") {
        Kind::Wall
    } else {
        Kind::Patch
    }
}

/// Which stored quality report, if any, the overlay reads.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Overlay {
    None,
    /// The report beside the mesh (`quality.json`, `quality/region.json`, or the manifest's).
    Stored,
    /// A fresh audit of the poly view under this profile.
    Audit(QualityProfile),
}

#[derive(Debug, Clone)]
pub struct ViewOptions {
    pub max_triangles: usize,
    pub overlay: Overlay,
}

impl Default for ViewOptions {
    fn default() -> Self {
        Self {
            max_triangles: DEFAULT_MAX_TRIANGLES,
            overlay: Overlay::None,
        }
    }
}

/// One boundary patch as triangles over one of the source's point arrays.
struct SourcePatch {
    name: String,
    kind: Kind,
    zone: usize,
    faces: usize,
    triangles: Vec<[usize; 3]>,
}

/// The mesh as `view` reads it: point arrays (one per SU2 zone, else the poly view's), the
/// boundary patches, and the poly view itself when the format has one (the overlay's numbering).
struct Source {
    format: &'static str,
    poly: Option<PolyMesh>,
    zones: Vec<Vec<Point3>>,
    patches: Vec<SourcePatch>,
    report_dir: PathBuf,
}

impl Source {
    fn points(&self, zone: usize) -> &[Point3] {
        match &self.poly {
            Some(poly) => &poly.points,
            None => &self.zones[zone],
        }
    }
}

type ViewError = Box<dyn std::error::Error>;

fn fan(vertices: impl Iterator<Item = usize>, out: &mut Vec<[usize; 3]>) {
    let vertices: Vec<usize> = vertices.collect();
    for i in 1..vertices.len().saturating_sub(1) {
        out.push([vertices[0], vertices[i], vertices[i + 1]]);
    }
}

fn poly_patches(poly: &PolyMesh) -> Vec<SourcePatch> {
    poly.patches
        .iter()
        .map(|patch| {
            let mut triangles = Vec::with_capacity(2 * patch.n_faces);
            for face in patch.start_face..patch.start_face + patch.n_faces {
                fan(poly.face(face).iter(), &mut triangles);
            }
            SourcePatch {
                name: patch.name.clone(),
                kind: classify(&patch.name, Some(&patch.patch_type)),
                zone: 0,
                faces: patch.n_faces,
                triangles,
            }
        })
        .collect()
}

fn su2_file(path: &Path) -> Option<PathBuf> {
    if path.is_file() {
        return (path.extension().and_then(|e| e.to_str()) == Some("su2")).then(|| path.into());
    }
    if path.join("mesh.su2").is_file() {
        return Some(path.join("mesh.su2"));
    }
    let mut found: Vec<PathBuf> = fs::read_dir(path)
        .ok()?
        .flatten()
        .map(|entry| entry.path())
        .filter(|p| p.is_file() && p.extension().and_then(|e| e.to_str()) == Some("su2"))
        .collect();
    found.sort();
    (found.len() == 1).then(|| found.remove(0))
}

/// The mesh at `path`: a stored row (`row-mesh.json`), an OpenFOAM case or polyMesh directory, or
/// an SU2 mesh (a `.su2` file, or a directory holding `mesh.su2` or exactly one `.su2`).
fn read_source(path: &Path) -> Result<Source, ViewError> {
    if is_row_mesh_path(path) {
        let mut row = read_row_mesh(path)?;
        let points = std::mem::take(&mut row.points);
        let cells = std::mem::take(&mut row.cells);
        let (poly, _) = HexMesh::from_row_arrays(&row, points, cells).poly_mesh()?;
        let report_dir = if path.is_dir() {
            path.to_path_buf()
        } else {
            path.parent().unwrap_or(Path::new(".")).to_path_buf()
        };
        return Ok(Source {
            format: "row",
            patches: poly_patches(&poly),
            poly: Some(poly),
            zones: Vec::new(),
            report_dir,
        });
    }
    let nested = path.join("constant/polyMesh");
    let poly_dir = if nested.join("faces").is_file() {
        Some((nested, path.to_path_buf()))
    } else if path.join("faces").is_file() && path.join("boundary").is_file() {
        let case = match path.parent() {
            Some(parent) if parent.file_name().and_then(|n| n.to_str()) == Some("constant") => {
                parent.parent().unwrap_or(parent).to_path_buf()
            }
            Some(parent) => parent.to_path_buf(),
            None => path.to_path_buf(),
        };
        Some((path.to_path_buf(), case))
    } else {
        None
    };
    if let Some((poly_dir, report_dir)) = poly_dir {
        let poly = read_poly_mesh(&poly_dir)?;
        return Ok(Source {
            format: "polyMesh",
            patches: poly_patches(&poly),
            poly: Some(poly),
            zones: Vec::new(),
            report_dir,
        });
    }
    if let Some(file) = su2_file(path) {
        let zones = read_su2(&file, opengrid_io::ExportUnit::Metre)?;
        let multizone = zones.len() > 1;
        let mut patches = Vec::new();
        for (index, zone) in zones.iter().enumerate() {
            if zone.dimension != 3 {
                return Err(format!(
                    "{}: zone {index} is 2-D; view its OpenFOAM form instead",
                    file.display()
                )
                .into());
            }
            for marker in &zone.markers {
                let mut triangles = Vec::with_capacity(2 * marker.elements.len());
                for element in &marker.elements {
                    if let Su2Element::Quadrilateral(quad) = element {
                        fan(quad.iter().copied(), &mut triangles);
                    }
                }
                patches.push(SourcePatch {
                    name: if multizone {
                        format!("zone{}/{}", index + 1, marker.name)
                    } else {
                        marker.name.clone()
                    },
                    kind: classify(&marker.name, None),
                    zone: index,
                    faces: marker.elements.len(),
                    triangles,
                });
            }
        }
        let report_dir = if path.is_dir() {
            path.to_path_buf()
        } else {
            path.parent().unwrap_or(Path::new(".")).to_path_buf()
        };
        return Ok(Source {
            format: "su2",
            poly: None,
            zones: zones.into_iter().map(|zone| zone.points).collect(),
            patches,
            report_dir,
        });
    }
    Err(format!(
        "{}: no row-mesh.json, polyMesh or SU2 mesh to view",
        path.display()
    )
    .into())
}

/// One drawn node: positions (f32 xyz) and triangle indices.
struct Node {
    name: String,
    colour: [f64; 4],
    positions: Vec<[f32; 3]>,
    indices: Vec<u32>,
    extras: Value,
}

fn triangle_area(a: Point3, b: Point3, c: Point3) -> f64 {
    0.5 * (b - a).cross(c - a).norm()
}

/// The patch's triangles with every vertex in its cluster (`spacing` None: each vertex its own),
/// collapsed and repeated triangles dropped; positions are the clusters' means, accumulated in
/// first-use order.
fn cluster(points: &[Point3], triangles: &[[usize; 3]], spacing: Option<f64>) -> Node {
    let mut slot: HashMap<usize, u32> = HashMap::new();
    let mut by_key: HashMap<[i64; 3], u32> = HashMap::new();
    let mut sums: Vec<[f64; 3]> = Vec::new();
    let mut counts: Vec<u32> = Vec::new();
    let mut seen: HashSet<[u32; 3]> = HashSet::new();
    let mut kept: Vec<[u32; 3]> = Vec::new();
    for triangle in triangles {
        let ids = triangle.map(|vertex| {
            *slot.entry(vertex).or_insert_with(|| {
                let p = points[vertex];
                let key = match spacing {
                    Some(h) => [
                        (p.x / h).floor() as i64,
                        (p.y / h).floor() as i64,
                        (p.z / h).floor() as i64,
                    ],
                    None => [vertex as i64, 0, 0],
                };
                let id = *by_key.entry(key).or_insert_with(|| {
                    sums.push([0.0; 3]);
                    counts.push(0);
                    (sums.len() - 1) as u32
                });
                let sum = &mut sums[id as usize];
                sum[0] += p.x;
                sum[1] += p.y;
                sum[2] += p.z;
                counts[id as usize] += 1;
                id
            })
        });
        if ids[0] == ids[1] || ids[1] == ids[2] || ids[0] == ids[2] {
            continue;
        }
        let mut sorted = ids;
        sorted.sort_unstable();
        if seen.insert(sorted) {
            kept.push(ids);
        }
    }
    let mut compact = vec![u32::MAX; sums.len()];
    let mut positions = Vec::new();
    let mut indices = Vec::with_capacity(3 * kept.len());
    for triangle in &kept {
        for &id in triangle {
            let slot = &mut compact[id as usize];
            if *slot == u32::MAX {
                *slot = positions.len() as u32;
                let n = f64::from(counts[id as usize]);
                let s = sums[id as usize];
                positions.push([(s[0] / n) as f32, (s[1] / n) as f32, (s[2] / n) as f32]);
            }
            indices.push(*slot);
        }
    }
    Node {
        name: String::new(),
        colour: [0.0; 4],
        positions,
        indices,
        extras: Value::Null,
    }
}

/// The patches' nodes under the size bound, and the clustering spacing used (None: undecimated).
fn patch_nodes(source: &Source, max_triangles: usize) -> (Vec<Node>, Option<f64>) {
    let total: usize = source.patches.iter().map(|p| p.triangles.len()).sum();
    let mut spacing = None;
    if total > max_triangles {
        let area: f64 = source
            .patches
            .iter()
            .map(|patch| {
                let points = source.points(patch.zone);
                patch
                    .triangles
                    .iter()
                    .map(|t| triangle_area(points[t[0]], points[t[1]], points[t[2]]))
                    .sum::<f64>()
            })
            .sum();
        spacing = Some((2.0 * area / max_triangles.max(1) as f64).sqrt());
    }
    loop {
        let nodes: Vec<Node> = source
            .patches
            .iter()
            .map(|patch| {
                let mut node = cluster(source.points(patch.zone), &patch.triangles, spacing);
                node.name = patch.name.clone();
                node.colour = patch.kind.colour();
                node.extras = json!({
                    "patch": patch.name,
                    "kind": patch.kind.name(),
                    "faces": patch.faces,
                    "triangles_in": patch.triangles.len(),
                    "triangles": node.indices.len() / 3,
                });
                node
            })
            .collect();
        let kept: usize = nodes.iter().map(|n| n.indices.len() / 3).sum();
        match spacing {
            Some(h) if kept > max_triangles => spacing = Some(h * SPACING_GROWTH),
            _ => return (nodes, spacing),
        }
    }
}

/// Every set record (`count`, `sha256`, non-empty `worst`) in a quality report, by its JSON path,
/// with whether its labels are faces (the record's key names faces) and its worst members.
type ReportSet = (String, bool, Vec<(usize, Option<f64>)>);

fn report_sets(value: &Value, path: &str, out: &mut Vec<ReportSet>) {
    match value {
        Value::Object(map) => {
            if map.contains_key("count") && map.contains_key("sha256") {
                if let Some(Value::Array(worst)) = map.get("worst") {
                    let members: Vec<(usize, Option<f64>)> = worst
                        .iter()
                        .filter_map(|m| {
                            Some((m.get("label")?.as_u64()? as usize, m.get("value")?.as_f64()))
                        })
                        .collect();
                    if !members.is_empty() {
                        let key = path.rsplit('.').next().unwrap_or(path).to_ascii_lowercase();
                        out.push((path.to_string(), key.contains("face"), members));
                    }
                }
                return;
            }
            for (key, child) in map {
                let child_path = if path.is_empty() {
                    key.clone()
                } else {
                    format!("{path}.{key}")
                };
                report_sets(child, &child_path, out);
            }
        }
        Value::Array(items) => {
            for (index, child) in items.iter().enumerate() {
                report_sets(child, &format!("{path}[{index}]"), out);
            }
        }
        _ => {}
    }
}

/// The stored report beside the mesh: `quality.json`, `quality/region.json`, else the manifest's
/// `quality`, with the file it came from.
fn stored_report(dir: &Path) -> Option<(String, Value)> {
    for name in ["quality.json", "quality/region.json"] {
        if let Ok(text) = fs::read(dir.join(name))
            && let Ok(value) = serde_json::from_slice::<Value>(&text)
        {
            return Some((name.to_string(), value));
        }
    }
    let text = fs::read(dir.join("manifest.json")).ok()?;
    let manifest: Value = serde_json::from_slice(&text).ok()?;
    let quality = manifest.get("quality")?.clone();
    quality
        .is_object()
        .then(|| ("manifest.json#quality".to_string(), quality))
}

/// The overlay nodes (one per set, its members' cells drawn whole) and its record.
fn overlay_nodes(
    poly: &PolyMesh,
    report: &Value,
    source: &str,
) -> Result<(Vec<Node>, Value), ViewError> {
    let mut sets = Vec::new();
    report_sets(report, "", &mut sets);
    let cells = poly.cell_count();
    let faces = poly.face_count();
    let internal = poly.internal_face_count();
    let mut wanted: BTreeMap<usize, Vec<usize>> = BTreeMap::new();
    let mut resolved = Vec::new();
    let mut skipped = 0;
    for (name, is_face, members) in &sets {
        let mut set_cells = Vec::new();
        let mut set_members = Vec::new();
        for &(label, value) in members {
            let member_cells: Vec<usize> = if *is_face {
                if label >= faces {
                    skipped += 1;
                    continue;
                }
                let mut c = vec![poly.owner(label)];
                if label < internal {
                    c.push(poly.neighbour(label));
                }
                c
            } else {
                if label >= cells {
                    skipped += 1;
                    continue;
                }
                vec![label]
            };
            for &cell in &member_cells {
                wanted.entry(cell).or_default();
                if !set_cells.contains(&cell) {
                    set_cells.push(cell);
                }
            }
            set_members.push((label, value, member_cells));
        }
        resolved.push((name.clone(), *is_face, set_cells, set_members));
    }
    for face in 0..faces {
        let owner = poly.owner(face);
        if let Some(list) = wanted.get_mut(&owner) {
            list.push(face);
        }
        if face < internal
            && let Some(list) = wanted.get_mut(&poly.neighbour(face))
        {
            list.push(face);
        }
    }
    let centroid = |cell: usize| -> [f64; 3] {
        let mut vertices: Vec<usize> = wanted[&cell]
            .iter()
            .flat_map(|&face| poly.face(face).iter())
            .collect();
        vertices.sort_unstable();
        vertices.dedup();
        let n = vertices.len().max(1) as f64;
        let s = vertices.iter().fold([0.0; 3], |s, &v| {
            let p = poly.points[v];
            [s[0] + p.x, s[1] + p.y, s[2] + p.z]
        });
        [s[0] / n, s[1] / n, s[2] / n]
    };
    let mut nodes = Vec::new();
    let mut records = Vec::new();
    for (name, is_face, set_cells, set_members) in resolved {
        let mut triangles = Vec::new();
        for cell in &set_cells {
            for &face in &wanted[cell] {
                fan(poly.face(face).iter(), &mut triangles);
            }
        }
        let members: Vec<Value> = set_members
            .iter()
            .map(|(label, value, member_cells)| {
                json!({
                    "label": label,
                    "value": value,
                    "cells": member_cells,
                    "centroid_m": centroid(member_cells[0]),
                })
            })
            .collect();
        let extras = json!({
            "overlay": name,
            "labels": if is_face { "faces" } else { "cells" },
            "members": members,
        });
        let mut node = cluster(&poly.points, &triangles, None);
        node.name = format!("quality:{name}");
        node.colour = OVERLAY_COLOUR;
        node.extras = extras.clone();
        records.push(extras);
        nodes.push(node);
    }
    Ok((
        nodes,
        json!({
            "report": source,
            "sets": records,
            "members_out_of_range": skipped,
        }),
    ))
}

fn pad(bytes: &mut Vec<u8>, fill: u8) {
    while !bytes.len().is_multiple_of(4) {
        bytes.push(fill);
    }
}

/// A binary glTF 2.0 file: one mesh node per drawn node, each with its own material, positions
/// and `u32` indices in one buffer; node extras carry the patch or overlay records.
fn glb(nodes: &[Node], scene_extras: Value) -> Vec<u8> {
    let mut bin: Vec<u8> = Vec::new();
    let mut buffer_views = Vec::new();
    let mut accessors = Vec::new();
    let mut materials = Vec::new();
    let mut meshes = Vec::new();
    let mut gltf_nodes = Vec::new();
    for node in nodes.iter().filter(|n| !n.indices.is_empty()) {
        let mut min = [f32::INFINITY; 3];
        let mut max = [f32::NEG_INFINITY; 3];
        let position_offset = bin.len();
        for p in &node.positions {
            for axis in 0..3 {
                min[axis] = min[axis].min(p[axis]);
                max[axis] = max[axis].max(p[axis]);
                bin.extend_from_slice(&p[axis].to_le_bytes());
            }
        }
        let position_length = bin.len() - position_offset;
        let index_offset = bin.len();
        for index in &node.indices {
            bin.extend_from_slice(&index.to_le_bytes());
        }
        let index_length = bin.len() - index_offset;
        let view = buffer_views.len();
        buffer_views.push(json!({"buffer": 0, "byteOffset": position_offset, "byteLength": position_length, "target": 34962}));
        buffer_views.push(json!({"buffer": 0, "byteOffset": index_offset, "byteLength": index_length, "target": 34963}));
        let accessor = accessors.len();
        accessors.push(json!({"bufferView": view, "componentType": 5126, "count": node.positions.len(), "type": "VEC3", "min": min, "max": max}));
        accessors.push(json!({"bufferView": view + 1, "componentType": 5125, "count": node.indices.len(), "type": "SCALAR"}));
        let material = materials.len();
        let [r, g, b, a] = node.colour;
        let mut material_json = json!({
            "name": node.name,
            "pbrMetallicRoughness": {"baseColorFactor": [r, g, b, a], "metallicFactor": 0.0, "roughnessFactor": 0.8},
            "doubleSided": true,
        });
        if a < 1.0 {
            material_json["alphaMode"] = json!("BLEND");
        }
        materials.push(material_json);
        let mesh = meshes.len();
        meshes.push(json!({"name": node.name, "primitives": [{"attributes": {"POSITION": accessor}, "indices": accessor + 1, "material": material, "mode": 4}]}));
        gltf_nodes.push(json!({"name": node.name, "mesh": mesh, "extras": node.extras}));
    }
    let document = json!({
        "asset": {"version": "2.0", "generator": format!("opengrid {}", env!("CARGO_PKG_VERSION"))},
        "scene": 0,
        "scenes": [{"name": "opengrid view", "nodes": (0..gltf_nodes.len()).collect::<Vec<_>>(), "extras": scene_extras}],
        "nodes": gltf_nodes,
        "meshes": meshes,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": bin.len()}],
    });
    let mut json_chunk = serde_json::to_vec(&document).expect("JSON value is serializable");
    pad(&mut json_chunk, b' ');
    pad(&mut bin, 0);
    let total = 12 + 8 + json_chunk.len() + 8 + bin.len();
    let mut out = Vec::with_capacity(total);
    out.extend_from_slice(b"glTF");
    out.extend_from_slice(&2_u32.to_le_bytes());
    out.extend_from_slice(&(total as u32).to_le_bytes());
    out.extend_from_slice(&(json_chunk.len() as u32).to_le_bytes());
    out.extend_from_slice(b"JSON");
    out.extend_from_slice(&json_chunk);
    out.extend_from_slice(&(bin.len() as u32).to_le_bytes());
    out.extend_from_slice(b"BIN\0");
    out.extend_from_slice(&bin);
    out
}

fn base64(bytes: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let b = [
            chunk[0],
            *chunk.get(1).unwrap_or(&0),
            *chunk.get(2).unwrap_or(&0),
        ];
        let n = (u32::from(b[0]) << 16) | (u32::from(b[1]) << 8) | u32::from(b[2]);
        for (i, shift) in [18, 12, 6, 0].into_iter().enumerate() {
            if i <= chunk.len() {
                out.push(TABLE[((n >> shift) & 63) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

fn html_escape(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

/// The viewer: the GLB embedded (base64) so the page opens offline from disk, rendered by a small
/// WebGL2 program with no external script.
fn html(title: &str, glb: &[u8]) -> String {
    HTML_TEMPLATE
        .replace("__OPENGRID_TITLE__", &html_escape(title))
        .replace("__OPENGRID_GLB_BASE64__", &base64(glb))
}

fn sha256_hex(bytes: &[u8]) -> String {
    hex::encode(Sha256::digest(bytes))
}

/// Write `view.glb`, `view.html` and `view.json` for the mesh at `path` into `output`; returns
/// the record (`view.json`'s content).
pub fn view(path: &Path, output: &Path, options: &ViewOptions) -> Result<Value, ViewError> {
    let source = read_source(path)?;
    let (mut nodes, spacing) = patch_nodes(&source, options.max_triangles);
    let triangles_in: usize = source.patches.iter().map(|p| p.triangles.len()).sum();
    let triangles_out: usize = nodes.iter().map(|n| n.indices.len() / 3).sum();
    let patches: Vec<Value> = nodes.iter().map(|n| n.extras.clone()).collect();
    let overlay = match options.overlay {
        Overlay::None => Value::Null,
        overlay => {
            let poly = source
                .poly
                .as_ref()
                .ok_or("the quality overlay needs a poly view (a row or a polyMesh)")?;
            let (name, report) = match overlay {
                Overlay::Audit(profile) => (
                    format!("audit:{}", serde_json::to_value(profile)?.as_str().unwrap_or("")),
                    serde_json::to_value(audit_poly_mesh(poly, profile, &DEFAULT_TARGETS)?)?,
                ),
                _ => stored_report(&source.report_dir).ok_or_else(|| {
                    format!(
                        "{}: no quality.json, quality/region.json or manifest quality beside the mesh",
                        source.report_dir.display()
                    )
                })?,
            };
            let (overlay_nodes, record) = overlay_nodes(poly, &report, &name)?;
            nodes.extend(overlay_nodes);
            record
        }
    };
    let title = path
        .canonicalize()
        .ok()
        .and_then(|p| p.file_name().map(|n| n.to_string_lossy().into_owned()))
        .unwrap_or_else(|| "mesh".to_string());
    let decimation = json!({
        "max_triangles": options.max_triangles,
        "triangles_in": triangles_in,
        "triangles_out": triangles_out,
        "cluster_spacing_m": spacing,
        "rule": "vertex clustering per patch on one uniform grid; h0 = sqrt(2 A / max_triangles), times 1.25 until the kept triangles fit",
    });
    let kinds: Vec<Value> = [
        Kind::Blade,
        Kind::Hub,
        Kind::Shroud,
        Kind::Wall,
        Kind::Inlet,
        Kind::Outlet,
        Kind::Periodic,
        Kind::Interface,
        Kind::Empty,
        Kind::Patch,
    ]
    .iter()
    .map(|k| json!({"kind": k.name(), "colour": k.colour()}))
    .collect();
    let scene_extras = json!({
        "title": title,
        "format": source.format,
        "decimation": decimation,
        "kinds": kinds,
    });
    let glb_bytes = glb(&nodes, scene_extras);
    let html_text = html(&title, &glb_bytes);
    fs::create_dir_all(output)?;
    fs::write(output.join(GLB_FILE), &glb_bytes)?;
    fs::write(output.join(HTML_FILE), &html_text)?;
    let record = json!({
        "schema": "opengrid-view/1",
        "title": title,
        "format": source.format,
        "glb": {"file": GLB_FILE, "bytes": glb_bytes.len(), "sha256": sha256_hex(&glb_bytes)},
        "html": {"file": HTML_FILE, "bytes": html_text.len(), "sha256": sha256_hex(html_text.as_bytes())},
        "patches": patches,
        "decimation": decimation,
        "overlay": overlay,
    });
    let mut text = serde_json::to_vec_pretty(&record)?;
    text.push(b'\n');
    fs::write(output.join(RECORD_FILE), text)?;
    Ok(record)
}

#[cfg(test)]
mod tests {
    use super::*;
    use opengrid_io::{CyclicTransform, HexPatch, PatchKind, write_openfoam};

    /// An `n × n × n` block of cubes of side `d`: x faces inlet / outlet, y faces a translational
    /// cyclic pair, z faces the blade and hub (bottom) and the shroud (top).
    fn block(n: usize, d: f64) -> HexMesh {
        let id = |i: usize, j: usize, k: usize| (k * (n + 1) + j) * (n + 1) + i;
        let mut points = Vec::new();
        for k in 0..=n {
            for j in 0..=n {
                for i in 0..=n {
                    points.push(Point3::new(i as f64 * d, j as f64 * d, k as f64 * d));
                }
            }
        }
        let mut cells = Vec::new();
        for k in 0..n {
            for j in 0..n {
                for i in 0..n {
                    cells.push([
                        id(i, j, k),
                        id(i + 1, j, k),
                        id(i + 1, j + 1, k),
                        id(i, j + 1, k),
                        id(i, j, k + 1),
                        id(i + 1, j, k + 1),
                        id(i + 1, j + 1, k + 1),
                        id(i, j + 1, k + 1),
                    ]);
                }
            }
        }
        let mut faces: BTreeMap<&str, Vec<[usize; 4]>> = BTreeMap::new();
        for a in 0..n {
            for b in 0..n {
                let x = |i| {
                    [
                        id(i, a, b),
                        id(i, a + 1, b),
                        id(i, a + 1, b + 1),
                        id(i, a, b + 1),
                    ]
                };
                let y = |j| {
                    [
                        id(a, j, b),
                        id(a + 1, j, b),
                        id(a + 1, j, b + 1),
                        id(a, j, b + 1),
                    ]
                };
                let z = |k| {
                    [
                        id(a, b, k),
                        id(a + 1, b, k),
                        id(a + 1, b + 1, k),
                        id(a, b + 1, k),
                    ]
                };
                faces.entry("inlet").or_default().push(x(0));
                faces.entry("outlet").or_default().push(x(n));
                faces.entry("periodic1").or_default().push(y(0));
                faces.entry("periodic2").or_default().push(y(n));
                let bottom = if a < n / 2 { "blade" } else { "hub" };
                faces.entry(bottom).or_default().push(z(0));
                faces.entry("shroud").or_default().push(z(n));
            }
        }
        let shift = Point3::new(0.0, n as f64 * d, 0.0);
        let patch = |name: &str, kind: PatchKind| HexPatch {
            name: name.to_string(),
            kind,
            faces: faces[name].clone(),
        };
        let cyclic = |neighbour: &str, sign: f64| PatchKind::Cyclic {
            neighbour: neighbour.to_string(),
            transform: CyclicTransform::Translational {
                separation_m: shift * sign,
            },
            match_tolerance: Some(1e-4),
        };
        HexMesh {
            points: points.into(),
            cells,
            patches: vec![
                patch("inlet", PatchKind::Patch),
                patch("outlet", PatchKind::Patch),
                patch("blade", PatchKind::Wall),
                patch("hub", PatchKind::Wall),
                patch("shroud", PatchKind::Wall),
                patch("periodic1", cyclic("periodic2", 1.0)),
                patch("periodic2", cyclic("periodic1", -1.0)),
            ],
            cell_zones: BTreeMap::new().into(),
            face_zones: BTreeMap::new(),
        }
    }

    fn case(n: usize) -> tempfile::TempDir {
        let dir = tempfile::tempdir().expect("temporary directory");
        let (poly, zones) = block(n, 1e-3).poly_mesh().expect("poly view");
        write_openfoam(&poly, &zones, dir.path().join("constant/polyMesh")).expect("written");
        dir
    }

    fn document(glb: &[u8]) -> Value {
        assert_eq!(&glb[0..4], b"glTF");
        assert_eq!(u32::from_le_bytes(glb[4..8].try_into().unwrap()), 2);
        assert_eq!(
            u32::from_le_bytes(glb[8..12].try_into().unwrap()) as usize,
            glb.len()
        );
        let length = u32::from_le_bytes(glb[12..16].try_into().unwrap()) as usize;
        assert_eq!(&glb[16..20], b"JSON");
        serde_json::from_slice(&glb[20..20 + length]).expect("glTF JSON")
    }

    #[test]
    fn patch_kinds_follow_types_then_names() {
        assert_eq!(classify("periodic1", Some("cyclic")), Kind::Periodic);
        assert_eq!(classify("mixout1", Some("cyclicAMI")), Kind::Interface);
        assert_eq!(classify("mixin2", None), Kind::Interface);
        assert_eq!(classify("periodic2", None), Kind::Periodic);
        assert_eq!(classify("blade_tip", Some("wall")), Kind::Blade);
        assert_eq!(classify("hub_static", Some("wall")), Kind::Hub);
        assert_eq!(classify("hub_leak", Some("patch")), Kind::Patch);
        assert_eq!(classify("hub_leak", None), Kind::Patch);
        assert_eq!(classify("shroud2", Some("wall")), Kind::Shroud);
        assert_eq!(classify("inlet", Some("patch")), Kind::Inlet);
        assert_eq!(classify("outlet", None), Kind::Outlet);
        assert_eq!(classify("frontAndBack", Some("empty")), Kind::Empty);
        assert_eq!(classify("strut", Some("wall")), Kind::Wall);
    }

    #[test]
    fn base64_matches_the_rfc_vectors() {
        for (text, encoded) in [
            ("", ""),
            ("f", "Zg=="),
            ("fo", "Zm8="),
            ("foo", "Zm9v"),
            ("foob", "Zm9vYg=="),
            ("fooba", "Zm9vYmE="),
            ("foobar", "Zm9vYmFy"),
        ] {
            assert_eq!(base64(text.as_bytes()), encoded);
        }
    }

    /// Every boundary face drawn once, one node per patch with its kind, and the same bytes from
    /// two runs into different directories.
    #[test]
    fn a_poly_mesh_views_every_patch_deterministically() {
        let mesh = case(4);
        let options = ViewOptions::default();
        let a = tempfile::tempdir().unwrap();
        let b = tempfile::tempdir().unwrap();
        let record = view(mesh.path(), a.path(), &options).expect("view");
        view(mesh.path(), b.path(), &options).expect("view");
        for file in [GLB_FILE, HTML_FILE, RECORD_FILE] {
            assert_eq!(
                fs::read(a.path().join(file)).unwrap(),
                fs::read(b.path().join(file)).unwrap(),
                "{file}"
            );
        }
        let glb = fs::read(a.path().join(GLB_FILE)).unwrap();
        let doc = document(&glb);
        let kinds: Vec<(String, String)> = doc["nodes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|n| {
                (
                    n["extras"]["patch"].as_str().unwrap().to_string(),
                    n["extras"]["kind"].as_str().unwrap().to_string(),
                )
            })
            .collect();
        let expect = [
            ("inlet", "inlet"),
            ("outlet", "outlet"),
            ("blade", "blade"),
            ("hub", "hub"),
            ("shroud", "shroud"),
            ("periodic1", "periodic"),
            ("periodic2", "periodic"),
        ];
        assert_eq!(
            kinds,
            expect
                .iter()
                .map(|(a, b)| (a.to_string(), b.to_string()))
                .collect::<Vec<_>>()
        );
        // 4 × 4 quads on each of six sides, two triangles each, none decimated.
        assert_eq!(record["decimation"]["triangles_in"], 6 * 16 * 2);
        assert_eq!(record["decimation"]["triangles_out"], 6 * 16 * 2);
        assert!(record["decimation"]["cluster_spacing_m"].is_null());
        assert_eq!(record["glb"]["sha256"], sha256_hex(&glb));
        let html = fs::read_to_string(a.path().join(HTML_FILE)).unwrap();
        assert!(html.contains(&base64(&glb)));
        assert!(!html.contains("__OPENGRID_"));
        assert!(!html.contains("http://") && !html.contains("https://"));
    }

    /// Above the bound every patch is clustered on one grid, the kept triangles fit, and the
    /// decimated output is still deterministic.
    #[test]
    fn a_large_boundary_is_decimated_under_the_bound() {
        let mesh = case(24);
        let options = ViewOptions {
            max_triangles: 600,
            overlay: Overlay::None,
        };
        let a = tempfile::tempdir().unwrap();
        let b = tempfile::tempdir().unwrap();
        let record = view(mesh.path(), a.path(), &options).expect("view");
        view(mesh.path(), b.path(), &options).expect("view");
        assert_eq!(
            fs::read(a.path().join(GLB_FILE)).unwrap(),
            fs::read(b.path().join(GLB_FILE)).unwrap()
        );
        assert_eq!(record["decimation"]["triangles_in"], 6 * 24 * 24 * 2);
        let out = record["decimation"]["triangles_out"].as_u64().unwrap();
        assert!(out > 0 && out <= 600, "{out}");
        assert!(record["decimation"]["cluster_spacing_m"].as_f64().unwrap() > 1e-3);
        let doc = document(&fs::read(a.path().join(GLB_FILE)).unwrap());
        assert_eq!(doc["nodes"].as_array().unwrap().len(), 7);
    }

    /// The overlay draws each stored set's worst members whole, faces through their cells, and
    /// records where they are.
    #[test]
    fn the_overlay_draws_the_reports_worst_members() {
        let mesh = case(4);
        let report = json!({
            "profile": "openfoam",
            "exact_openfoam": {"failed_sets": {
                "nonOrthoFaces": {"count": 2, "sha256": "x", "worst": [{"label": 0, "value": 71.0}]},
                "underdeterminedCells": {"count": 1, "sha256": "y", "worst": [{"label": 63, "value": 1e-4}]},
                "skewFaces": {"count": 0, "sha256": "z", "worst": []},
            }},
        });
        fs::write(
            mesh.path().join("quality.json"),
            serde_json::to_vec(&report).unwrap(),
        )
        .unwrap();
        let out = tempfile::tempdir().unwrap();
        let options = ViewOptions {
            max_triangles: DEFAULT_MAX_TRIANGLES,
            overlay: Overlay::Stored,
        };
        let record = view(mesh.path(), out.path(), &options).expect("view");
        let sets = record["overlay"]["sets"].as_array().unwrap();
        assert_eq!(sets.len(), 2);
        assert_eq!(
            sets[0]["overlay"],
            "exact_openfoam.failed_sets.nonOrthoFaces"
        );
        assert_eq!(sets[0]["labels"], "faces");
        // Face 0 is internal: its owner and neighbour cells.
        assert_eq!(sets[0]["members"][0]["cells"].as_array().unwrap().len(), 2);
        assert_eq!(sets[1]["labels"], "cells");
        let centroid = sets[1]["members"][0]["centroid_m"].as_array().unwrap();
        // Cell 63 of the poly view is a cube of side 1 mm inside the 4 mm block.
        for value in centroid {
            let v = value.as_f64().unwrap();
            assert!(v > 0.0 && v < 4e-3);
        }
        let doc = document(&fs::read(out.path().join(GLB_FILE)).unwrap());
        let overlay: Vec<&Value> = doc["nodes"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|n| n["name"].as_str().unwrap().starts_with("quality:"))
            .collect();
        assert_eq!(overlay.len(), 2);
        // Two cubes sharing face 0: 11 faces, 22 triangles; one cube: 12 triangles.
        let accessor = |node: &Value| {
            let mesh = &doc["meshes"][node["mesh"].as_u64().unwrap() as usize];
            let index = mesh["primitives"][0]["indices"].as_u64().unwrap() as usize;
            doc["accessors"][index]["count"].as_u64().unwrap() / 3
        };
        assert_eq!(accessor(overlay[0]), 22);
        assert_eq!(accessor(overlay[1]), 12);
    }

    /// A fresh audit stands in for a missing report, and an SU2 mesh (no poly view) views its
    /// markers but refuses the overlay.
    #[test]
    fn an_su2_mesh_views_its_markers() {
        let dir = tempfile::tempdir().unwrap();
        let text = "NDIME= 3\nNELEM= 1\n12 0 1 2 3 4 5 6 7 0\nNPOIN= 8\n\
            0 0 0 0\n1 0 0 1\n1 1 0 2\n0 1 0 3\n0 0 1 4\n1 0 1 5\n1 1 1 6\n0 1 1 7\n\
            NMARK= 2\nMARKER_TAG= hub\nMARKER_ELEMS= 1\n9 0 3 2 1\n\
            MARKER_TAG= mixout1\nMARKER_ELEMS= 1\n9 4 5 6 7\n";
        fs::write(dir.path().join("mesh.su2"), text).unwrap();
        let out = tempfile::tempdir().unwrap();
        let record = view(dir.path(), out.path(), &ViewOptions::default()).expect("view");
        assert_eq!(record["format"], "su2");
        let kinds: Vec<&str> = record["patches"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| p["kind"].as_str().unwrap())
            .collect();
        assert_eq!(kinds, ["hub", "interface"]);
        let refused = view(
            dir.path(),
            out.path(),
            &ViewOptions {
                max_triangles: DEFAULT_MAX_TRIANGLES,
                overlay: Overlay::Stored,
            },
        );
        assert!(refused.is_err());
        let mesh = case(3);
        let audited = view(
            mesh.path(),
            out.path(),
            &ViewOptions {
                max_triangles: DEFAULT_MAX_TRIANGLES,
                overlay: Overlay::Audit(QualityProfile::Openfoam),
            },
        )
        .expect("view");
        assert_eq!(audited["overlay"]["report"], "audit:openfoam");
    }
}
