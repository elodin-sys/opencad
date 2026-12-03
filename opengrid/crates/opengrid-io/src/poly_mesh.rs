use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};

use opengrid_geom::Point3;
use regex::Regex;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use thiserror::Error;
use tracing::instrument;

use crate::foam_text::{hash_file, parse_object};
use crate::topology::{Connectivity, FaceLabels, FaceList, Label, Shared, Topology};
use crate::with_topology;

pub const POLY_MESH_FILES: [&str; 6] = [
    "points",
    "faces",
    "owner",
    "neighbour",
    "boundary",
    "cellZones",
];

/// Optional polyMesh object; it joins the file and aggregate hashes only when
/// written, so meshes without face zones keep their hashes.
pub const FACE_ZONES_FILE: &str = "faceZones";

/// An OpenFOAM `faceZone`: face labels and, per face, whether the zone's
/// orientation is opposite to the face's.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct FaceZone {
    pub faces: Vec<usize>,
    pub flip_map: Vec<bool>,
}

pub type FaceZones = BTreeMap<String, FaceZone>;

#[derive(Debug, Error)]
pub enum PolyMeshError {
    #[error("cannot read {path}: {source}")]
    Read {
        path: PathBuf,
        source: std::io::Error,
    },
    #[error("{path}: {message}")]
    Parse { path: PathBuf, message: String },
    #[error("polyMesh invariant failed: {0}")]
    Invariant(String),
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct BoundaryPatch {
    pub name: String,
    pub patch_type: String,
    pub start_face: usize,
    pub n_faces: usize,
    pub neighbour_patch: Option<String>,
    pub transform: Option<String>,
    pub rotation_axis: Option<Point3>,
    pub rotation_centre: Option<Point3>,
    pub separation_vector: Option<Point3>,
    pub match_tolerance: Option<f64>,
}

/// An OpenFOAM poly view: points (shared with the `HexMesh` it was derived from), the compact
/// connectivity (32-bit labels and fixed-arity quads where the mesh allows), boundary patches in
/// their fixed order and cell zones.
#[derive(Debug, Clone, PartialEq)]
pub struct PolyMesh {
    pub points: Shared<Vec<Point3>>,
    pub connectivity: Connectivity,
    pub patches: Vec<BoundaryPatch>,
    pub cell_zones: Shared<BTreeMap<String, Vec<usize>>>,
    pub file_sha256: BTreeMap<String, String>,
    pub poly_mesh_sha256: String,
}

impl PolyMesh {
    /// A mesh from nested face lists, stored compactly (quads when every face has four vertices,
    /// 32-bit labels when they fit). Nothing is validated.
    pub fn from_lists(
        points: Vec<Point3>,
        faces: &[Vec<usize>],
        owner: &[usize],
        neighbour: &[usize],
        patches: Vec<BoundaryPatch>,
        cell_zones: BTreeMap<String, Vec<usize>>,
    ) -> Self {
        Self {
            points: points.into(),
            connectivity: Connectivity::from_lists(faces, owner, neighbour),
            patches,
            cell_zones: cell_zones.into(),
            file_sha256: BTreeMap::new(),
            poly_mesh_sha256: String::new(),
        }
    }

    pub fn face_count(&self) -> usize {
        self.connectivity.face_count()
    }

    pub fn internal_face_count(&self) -> usize {
        self.connectivity.internal_face_count()
    }

    /// One more than the largest owner or neighbour label (a scan of both lists).
    pub fn cell_count(&self) -> usize {
        self.connectivity.cell_count()
    }

    #[inline]
    pub fn owner(&self, face: usize) -> usize {
        self.connectivity.owner(face)
    }

    #[inline]
    pub fn neighbour(&self, face: usize) -> usize {
        self.connectivity.neighbour(face)
    }

    #[inline]
    pub fn face(&self, face: usize) -> FaceLabels<'_> {
        self.connectivity.face(face)
    }

    pub fn patch(&self, name: &str) -> Option<&BoundaryPatch> {
        self.patches.iter().find(|patch| patch.name == name)
    }

    /// The structural invariants every reader and writer relies on. Its working memory is one
    /// flag per cell (and one sorted copy of the largest face over 16 vertices); no check allocates
    /// per face or per label.
    pub fn validate(&self) -> Result<(), PolyMeshError> {
        if self.points.iter().any(|point| !point.is_finite()) {
            return Err(PolyMeshError::Invariant(
                "point coordinates must be finite".to_string(),
            ));
        }
        with_topology!(&self.connectivity, |topology| self
            .validate_topology(topology))
    }

    fn validate_topology<L: Label>(&self, topology: &Topology<L>) -> Result<(), PolyMeshError> {
        let Topology {
            faces,
            owner,
            neighbour,
        } = topology;
        if faces.len() != owner.len() {
            return Err(PolyMeshError::Invariant(format!(
                "{} faces but {} owner labels",
                faces.len(),
                owner.len()
            )));
        }
        if neighbour.len() > faces.len() {
            return Err(PolyMeshError::Invariant(format!(
                "{} neighbour labels but {} faces",
                neighbour.len(),
                faces.len()
            )));
        }
        let mut sorted = Vec::new();
        for face in 0..faces.len() {
            let vertices = faces.get(face);
            if vertices.len() < 3 {
                return Err(PolyMeshError::Invariant(format!(
                    "face {face} has {} vertices; at least three are required",
                    vertices.len()
                )));
            }
            if let Some(point) = vertices
                .iter()
                .map(|point| point.index())
                .find(|point| *point >= self.points.len())
            {
                return Err(PolyMeshError::Invariant(format!(
                    "face {face} references point {point}, but only {} points exist",
                    self.points.len()
                )));
            }
            if repeats_a_label(vertices, &mut sorted) {
                return Err(PolyMeshError::Invariant(format!(
                    "face {face} contains duplicate point labels"
                )));
            }
        }
        let mut previous_pair = None;
        for face in 0..neighbour.len() {
            let pair = (owner[face].index(), neighbour[face].index());
            if pair.0 >= pair.1 {
                return Err(PolyMeshError::Invariant(format!(
                    "internal face {face} requires owner < neighbour, got {} >= {}",
                    pair.0, pair.1
                )));
            }
            if previous_pair.is_some_and(|previous| previous > pair) {
                return Err(PolyMeshError::Invariant(format!(
                    "internal face {face} is not in upper-triangular order: {pair:?} follows {previous_pair:?}"
                )));
            }
            previous_pair = Some(pair);
        }
        let cells = topology.cell_count();
        if cells == 0 {
            return Err(PolyMeshError::Invariant(
                "mesh must contain at least one cell".to_string(),
            ));
        }
        let mut cell_flags = vec![false; cells];
        for label in owner.iter().chain(neighbour) {
            cell_flags[label.index()] = true;
        }
        if let Some(cell) = cell_flags.iter().position(|referenced| !referenced) {
            return Err(PolyMeshError::Invariant(format!(
                "cell label range is sparse; cell {cell} is unreferenced"
            )));
        }
        let mut expected_start = neighbour.len();
        for (index, patch) in self.patches.iter().enumerate() {
            if self.patches[..index]
                .iter()
                .any(|earlier| earlier.name == patch.name)
            {
                return Err(PolyMeshError::Invariant(format!(
                    "duplicate boundary patch name {}",
                    patch.name
                )));
            }
            if patch.start_face != expected_start {
                return Err(PolyMeshError::Invariant(format!(
                    "patch {} starts at {}, expected {}",
                    patch.name, patch.start_face, expected_start
                )));
            }
            expected_start = expected_start.checked_add(patch.n_faces).ok_or_else(|| {
                PolyMeshError::Invariant(format!("patch {} face range overflows", patch.name))
            })?;
            if patch
                .match_tolerance
                .is_some_and(|value| !value.is_finite() || value <= 0.0)
            {
                return Err(PolyMeshError::Invariant(format!(
                    "patch {} matchTolerance must be finite and positive",
                    patch.name
                )));
            }
        }
        if expected_start != faces.len() {
            return Err(PolyMeshError::Invariant(format!(
                "patch inventory ends at {expected_start}, expected {}",
                faces.len()
            )));
        }
        for patch in self
            .patches
            .iter()
            .filter(|patch| patch.patch_type.starts_with("cyclic"))
        {
            let neighbour_name = patch.neighbour_patch.as_deref().ok_or_else(|| {
                PolyMeshError::Invariant(format!(
                    "cyclic patch {} is missing neighbourPatch",
                    patch.name
                ))
            })?;
            let neighbour = self
                .patches
                .iter()
                .find(|candidate| candidate.name == neighbour_name)
                .ok_or_else(|| {
                    PolyMeshError::Invariant(format!(
                        "cyclic patch {} names missing neighbourPatch {neighbour_name}",
                        patch.name
                    ))
                })?;
            if neighbour.neighbour_patch.as_deref() != Some(patch.name.as_str()) {
                return Err(PolyMeshError::Invariant(format!(
                    "cyclic patches {} and {} are not reciprocal",
                    patch.name, neighbour.name
                )));
            }
            if neighbour.patch_type != patch.patch_type {
                return Err(PolyMeshError::Invariant(format!(
                    "coupled patches {} and {} have types {} and {}",
                    patch.name, neighbour.name, patch.patch_type, neighbour.patch_type
                )));
            }
            // An AMI pair interpolates between independent lattices; only an
            // ordered cyclic pair couples face for face.
            if patch.patch_type != "cyclicAMI" && patch.n_faces != neighbour.n_faces {
                return Err(PolyMeshError::Invariant(format!(
                    "cyclic patches {} and {} have different face counts",
                    patch.name, neighbour.name
                )));
            }
        }
        for (zone, labels) in self.cell_zones.iter() {
            cell_flags.fill(false);
            for label in labels {
                if *label >= cells {
                    return Err(PolyMeshError::Invariant(format!(
                        "cell zone {zone} references cell {label}, but only {cells} cells exist"
                    )));
                }
                if std::mem::replace(&mut cell_flags[*label], true) {
                    return Err(PolyMeshError::Invariant(format!(
                        "cell zone {zone} contains duplicate cell label {label}"
                    )));
                }
            }
        }
        Ok(())
    }

    pub fn validate_face_zones(&self, zones: &FaceZones) -> Result<(), PolyMeshError> {
        for (name, zone) in zones {
            if zone.faces.len() != zone.flip_map.len() {
                return Err(PolyMeshError::Invariant(format!(
                    "face zone {name} has {} faces but {} flip flags",
                    zone.faces.len(),
                    zone.flip_map.len()
                )));
            }
            let mut distinct = BTreeSet::new();
            for face in &zone.faces {
                if *face >= self.face_count() {
                    return Err(PolyMeshError::Invariant(format!(
                        "face zone {name} references face {face}, but only {} faces exist",
                        self.face_count()
                    )));
                }
                if !distinct.insert(*face) {
                    return Err(PolyMeshError::Invariant(format!(
                        "face zone {name} contains duplicate face label {face}"
                    )));
                }
            }
        }
        Ok(())
    }
}

/// Whether `labels` repeats a label: pairwise for faces of up to 16 vertices, otherwise by sorting
/// a copy into `sorted`, which is reused across faces.
fn repeats_a_label<L: Label>(labels: &[L], sorted: &mut Vec<L>) -> bool {
    if labels.len() <= 16 {
        return (1..labels.len()).any(|index| labels[..index].contains(&labels[index]));
    }
    sorted.clear();
    sorted.extend_from_slice(labels);
    sorted.sort_unstable();
    sorted.windows(2).any(|pair| pair[0] == pair[1])
}

/// The text of an OpenFOAM object read whole (`boundary`): ASCII, with a `FoamFile` header whose
/// format is `ascii`.
fn ascii_text(path: &Path, bytes: Vec<u8>) -> Result<String, PolyMeshError> {
    if !bytes.is_ascii() {
        return Err(parse_error(path, "OpenFOAM objects must be ASCII"));
    }
    let text = String::from_utf8(bytes).expect("ASCII is valid UTF-8");
    let clean = strip_comments(&text);
    let header_end = foam_header_end(path, &clean)?;
    if scalar(&clean[..header_end], "format").as_deref() != Some("ascii") {
        return Err(parse_error(path, "FoamFile format must be ascii"));
    }
    Ok(text)
}

pub(crate) fn parse_error(path: &Path, message: impl Into<String>) -> PolyMeshError {
    PolyMeshError::Parse {
        path: path.to_path_buf(),
        message: message.into(),
    }
}

fn strip_comments(text: &str) -> String {
    let block = Regex::new(r"(?s)/\*.*?\*/").expect("valid block-comment regex");
    let line = Regex::new(r"(?m)//.*$").expect("valid line-comment regex");
    line.replace_all(&block.replace_all(text, ""), "")
        .into_owned()
}

fn foam_header_end(path: &Path, text: &str) -> Result<usize, PolyMeshError> {
    let foam = text
        .find("FoamFile")
        .ok_or_else(|| parse_error(path, "missing FoamFile header"))?;
    let open = text[foam..]
        .find('{')
        .map(|index| foam + index)
        .ok_or_else(|| parse_error(path, "missing FoamFile opening brace"))?;
    let mut depth = 0_i32;
    for (offset, byte) in text[open..].bytes().enumerate() {
        match byte {
            b'{' => depth += 1,
            b'}' => {
                depth -= 1;
                if depth == 0 {
                    return Ok(open + offset + 1);
                }
            }
            _ => {}
        }
    }
    Err(parse_error(path, "unterminated FoamFile header"))
}

fn body_after_header<'a>(path: &Path, text: &'a str) -> Result<&'a str, PolyMeshError> {
    Ok(&text[foam_header_end(path, text)?..])
}

fn parse_points(
    path: &Path,
    aggregate: Option<&mut Sha256>,
) -> Result<(Vec<Point3>, String), PolyMeshError> {
    parse_object(path, aggregate, |tokens| {
        let count = tokens.usize()?;
        tokens.ensure_available(
            count.saturating_mul(5).saturating_add(2),
            "point count",
            false,
        );
        tokens.expect("(")?;
        let mut result = Vec::with_capacity(tokens.fit(count, 7));
        for _ in 0..count {
            tokens.expect("(")?;
            let x = tokens.f64()?;
            let y = tokens.f64()?;
            let z = tokens.f64()?;
            result.push(Point3::new(x, y, z));
            tokens.expect(")")?;
        }
        tokens.expect(")")?;
        tokens.finish()?;
        Ok(result)
    })
}

/// Face rows in one label width: quads while every face has four vertices, compressed rows once
/// one does not.
enum Rows<L> {
    Quads(Vec<[L; 4]>),
    Polygons { starts: Vec<usize>, labels: Vec<L> },
}

impl<L: Label> Rows<L> {
    fn len(&self) -> usize {
        match self {
            Self::Quads(quads) => quads.len(),
            Self::Polygons { starts, .. } => starts.len() - 1,
        }
    }

    /// Append `face`, whose labels fit `L`.
    fn push(&mut self, face: &[usize]) {
        if let Self::Quads(quads) = self {
            if face.len() == 4 {
                quads.push(std::array::from_fn(|corner| L::from_index(face[corner])));
                return;
            }
            let starts = (0..=quads.len()).map(|row| 4 * row).collect();
            let labels = quads.iter().flatten().copied().collect();
            *self = Self::Polygons { starts, labels };
        }
        if let Self::Polygons { starts, labels } = self {
            labels.extend(face.iter().map(|label| L::from_index(*label)));
            starts.push(labels.len());
        }
    }

    fn relabel<M: Label>(self) -> Rows<M> {
        let relabel = |label: L| M::from_index(label.index());
        match self {
            Self::Quads(quads) => {
                Rows::Quads(quads.into_iter().map(|quad| quad.map(relabel)).collect())
            }
            Self::Polygons { starts, labels } => Rows::Polygons {
                starts,
                labels: labels.into_iter().map(relabel).collect(),
            },
        }
    }

    fn into_list(self) -> FaceList<L> {
        match self {
            Self::Quads(quads) => FaceList::Quads(quads),
            Self::Polygons { starts, labels } => FaceList::Polygons { starts, labels },
        }
    }
}

/// The `faces` object as parsed, stored as `Connectivity::from_wide` lays out its 64-bit rows:
/// 32-bit labels until one does not fit, quads until a face is not one.
struct FaceRows {
    narrow: Option<Rows<u32>>,
    wide: Option<Rows<usize>>,
    largest: usize,
}

impl FaceRows {
    fn with_capacity(capacity: usize) -> Self {
        Self {
            narrow: Some(Rows::Quads(Vec::with_capacity(capacity))),
            wide: None,
            largest: 0,
        }
    }

    fn len(&self) -> usize {
        self.narrow
            .as_ref()
            .map_or_else(|| self.wide.as_ref().map_or(0, Rows::len), Rows::len)
    }

    fn push(&mut self, face: &[usize]) {
        let largest = face.iter().copied().max().unwrap_or(0);
        self.largest = self.largest.max(largest);
        if largest > u32::MAX as usize
            && let Some(narrow) = self.narrow.take()
        {
            self.wide = Some(narrow.relabel());
        }
        match (&mut self.narrow, &mut self.wide) {
            (Some(rows), _) => rows.push(face),
            (None, Some(rows)) => rows.push(face),
            (None, None) => unreachable!("face rows are narrow or wide"),
        }
    }

    fn into_rows<L: Label>(self) -> Rows<L> {
        match (self.narrow, self.wide) {
            (Some(rows), _) => rows.relabel(),
            (None, Some(rows)) => rows.relabel(),
            (None, None) => unreachable!("face rows are narrow or wide"),
        }
    }
}

/// An `owner` or `neighbour` list as parsed: 32-bit labels until one does not fit.
enum LabelList {
    Narrow(Vec<u32>),
    Wide(Vec<usize>),
}

impl LabelList {
    fn push(&mut self, label: usize) {
        if let Self::Narrow(labels) = self {
            if label <= u32::MAX as usize {
                labels.push(label as u32);
                return;
            }
            *self = Self::Wide(labels.iter().map(|label| *label as usize).collect());
        }
        if let Self::Wide(labels) = self {
            labels.push(label);
        }
    }

    fn largest(&self) -> usize {
        match self {
            Self::Narrow(labels) => labels.iter().max().map_or(0, |label| *label as usize),
            Self::Wide(labels) => labels.iter().max().copied().unwrap_or(0),
        }
    }

    fn into_labels<L: Label>(self) -> Vec<L> {
        match self {
            Self::Narrow(labels) => labels
                .into_iter()
                .map(|label| L::from_index(label as usize))
                .collect(),
            Self::Wide(labels) => labels.into_iter().map(L::from_index).collect(),
        }
    }
}

/// The compact connectivity of the parsed lists: the layout `Connectivity::from_wide` gives the
/// same faces, owners and neighbours in 64 bits.
fn connectivity(faces: FaceRows, owner: LabelList, neighbour: LabelList) -> Connectivity {
    let largest = faces.largest.max(owner.largest()).max(neighbour.largest());
    if Connectivity::fits_narrow(largest, faces.len()) {
        Connectivity::Narrow(Topology {
            faces: faces.into_rows::<u32>().into_list(),
            owner: owner.into_labels(),
            neighbour: neighbour.into_labels(),
        })
    } else {
        Connectivity::Wide(Topology {
            faces: faces.into_rows::<usize>().into_list(),
            owner: owner.into_labels(),
            neighbour: neighbour.into_labels(),
        })
    }
}

fn parse_faces(
    path: &Path,
    aggregate: Option<&mut Sha256>,
) -> Result<(FaceRows, String), PolyMeshError> {
    parse_object(path, aggregate, |tokens| {
        let count = tokens.usize()?;
        tokens.ensure_available(
            count.saturating_mul(6).saturating_add(2),
            "face count",
            false,
        );
        tokens.expect("(")?;
        let mut faces = FaceRows::with_capacity(tokens.fit(count, 8));
        let mut face = Vec::new();
        for _ in 0..count {
            let vertices = tokens.usize()?;
            if vertices < 3 {
                return Err(parse_error(
                    tokens.path(),
                    format!("face declares {vertices} vertices; at least three are required"),
                ));
            }
            tokens.ensure_available(vertices.saturating_add(2), "face vertex count", true);
            tokens.expect("(")?;
            face.clear();
            for _ in 0..vertices {
                face.push(tokens.usize()?);
            }
            tokens.expect(")")?;
            faces.push(&face);
        }
        tokens.expect(")")?;
        tokens.finish()?;
        Ok(faces)
    })
}

fn parse_labels(
    path: &Path,
    aggregate: Option<&mut Sha256>,
) -> Result<(LabelList, String), PolyMeshError> {
    parse_object(path, aggregate, |tokens| {
        let count = tokens.usize()?;
        tokens.ensure_available(count.saturating_add(2), "label count", false);
        tokens.expect("(")?;
        let mut result = LabelList::Narrow(Vec::with_capacity(tokens.fit(count, 2)));
        for _ in 0..count {
            result.push(tokens.usize()?);
        }
        tokens.expect(")")?;
        tokens.finish()?;
        Ok(result)
    })
}

pub(crate) fn scalar(text: &str, key: &str) -> Option<String> {
    let expression = Regex::new(&format!(r"(?m)\b{}\s+([^;]+);", regex::escape(key))).ok()?;
    expression
        .captures(text)
        .and_then(|capture| capture.get(1))
        .map(|value| value.as_str().trim().to_string())
}

fn vector(path: &Path, text: &str, key: &str) -> Result<Option<Point3>, PolyMeshError> {
    let expression = Regex::new(&format!(
        r"(?m)\b{}\s*\(\s*([^\s()]+)\s+([^\s()]+)\s+([^\s()]+)\s*\)\s*;",
        regex::escape(key)
    ))
    .expect("valid vector regex");
    let Some(capture) = expression.captures(text) else {
        return Ok(None);
    };
    let parse = |index: usize| -> Result<f64, PolyMeshError> {
        let value = capture
            .get(index)
            .expect("vector regex has three captures")
            .as_str();
        let parsed = value
            .parse::<f64>()
            .map_err(|_| parse_error(path, format!("invalid {key} component {value:?}")))?;
        if !parsed.is_finite() {
            return Err(parse_error(
                path,
                format!("non-finite {key} component {value:?}"),
            ));
        }
        Ok(parsed)
    };
    Ok(Some(Point3::new(parse(1)?, parse(2)?, parse(3)?)))
}

/// The boundary patches (a small object, read whole) and the file's SHA-256, its bytes also fed
/// to `aggregate`.
fn parse_boundary(
    path: &Path,
    aggregate: &mut Sha256,
) -> Result<(Vec<BoundaryPatch>, String), PolyMeshError> {
    let bytes = fs::read(path).map_err(|source| PolyMeshError::Read {
        path: path.to_path_buf(),
        source,
    })?;
    aggregate.update(&bytes);
    let sha256 = hex::encode(Sha256::digest(&bytes));
    let raw = strip_comments(&ascii_text(path, bytes)?);
    let body = body_after_header(path, &raw)?;
    let count_expression = Regex::new(r"^\s*(\d+)\s*\(").expect("valid count regex");
    let count: usize = count_expression
        .captures(body)
        .and_then(|capture| capture.get(1))
        .ok_or_else(|| parse_error(path, "missing boundary patch count"))?
        .as_str()
        .parse()
        .map_err(|_| parse_error(path, "invalid boundary patch count"))?;
    let patch_expression = Regex::new(r"(?ms)^\s*([A-Za-z_][A-Za-z0-9_.:-]*)\s*\{(.*?)^\s*\}")
        .expect("valid patch regex");
    let mut patches = Vec::with_capacity(count);
    for capture in patch_expression.captures_iter(body) {
        let name = capture[1].to_string();
        let block = capture[2].to_string();
        let required_usize = |key: &str| -> Result<usize, PolyMeshError> {
            scalar(&block, key)
                .ok_or_else(|| parse_error(path, format!("patch {name} has no {key}")))?
                .parse()
                .map_err(|_| parse_error(path, format!("patch {name} has invalid {key}")))
        };
        let match_tolerance = scalar(&block, "matchTolerance")
            .map(|value| {
                value.parse::<f64>().map_err(|_| {
                    parse_error(
                        path,
                        format!("patch {name} has invalid matchTolerance {value:?}"),
                    )
                })
            })
            .transpose()?;
        if match_tolerance.is_some_and(|value| !value.is_finite()) {
            return Err(parse_error(
                path,
                format!("patch {name} has non-finite matchTolerance"),
            ));
        }
        patches.push(BoundaryPatch {
            name: name.clone(),
            patch_type: scalar(&block, "type")
                .ok_or_else(|| parse_error(path, format!("patch {name} has no type")))?,
            start_face: required_usize("startFace")?,
            n_faces: required_usize("nFaces")?,
            neighbour_patch: scalar(&block, "neighbourPatch"),
            transform: scalar(&block, "transform"),
            rotation_axis: vector(path, &block, "rotationAxis")?,
            rotation_centre: vector(path, &block, "rotationCentre")?,
            separation_vector: vector(path, &block, "separationVector")?,
            match_tolerance,
        });
    }
    if patches.len() != count {
        return Err(parse_error(
            path,
            format!("declares {count} patches but parsed {}", patches.len()),
        ));
    }
    Ok((patches, sha256))
}

/// The element type a zone list must declare (`List<label>`, `List<bool>`).
#[derive(Debug, Clone, Copy)]
enum ZoneElement {
    Label,
    Bool,
}

impl ZoneElement {
    fn name(self) -> &'static str {
        match self {
            Self::Label => "label",
            Self::Bool => "bool",
        }
    }
}

#[derive(Debug)]
enum ZoneValues {
    Labels(Vec<usize>),
    Flags(Vec<bool>),
}

/// The last list of one wanted key in a zone: its declared type, its values read as the element
/// the key needs, and the first value that is not one.
#[derive(Debug)]
struct ZoneList {
    list_type: String,
    values: ZoneValues,
    invalid: Option<String>,
}

/// Zones in file order, each with the last list of every wanted key.
type Zones = Vec<(String, Vec<Option<ZoneList>>)>;

/// The zones of a `cellZones` or `faceZones` object in file order, each with the last list of
/// every key in `keys` (absent when the zone has none); any other list is read and dropped. The
/// lists' types and values are judged afterwards, in zone order, as they always were.
fn parse_zones(
    path: &Path,
    aggregate: Option<&mut Sha256>,
    keys: &[(&str, ZoneElement)],
) -> Result<(Zones, String), PolyMeshError> {
    parse_object(path, aggregate, |tokens| {
        let count = tokens.usize()?;
        tokens.ensure_available(
            count.saturating_mul(4).saturating_add(2),
            "zone count",
            false,
        );
        tokens.expect("(")?;
        let mut result = Vec::with_capacity(tokens.fit(count, 4));
        let mut names = BTreeSet::new();
        let mut key = Vec::new();
        for _ in 0..count {
            let name = String::from_utf8_lossy(tokens.next()?).into_owned();
            tokens.expect("{")?;
            let mut lists: Vec<Option<ZoneList>> = keys.iter().map(|_| None).collect();
            let mut depth = 1_usize;
            while depth > 0 {
                let token = tokens.next()?;
                match token {
                    b"{" => depth += 1,
                    b"}" => depth -= 1,
                    _ if depth == 1 => {
                        key.clear();
                        key.extend_from_slice(token);
                        if !tokens
                            .peek()?
                            .is_some_and(|next| next.starts_with(b"List<"))
                        {
                            continue;
                        }
                        let list_type = String::from_utf8_lossy(tokens.next()?).into_owned();
                        let length = tokens.usize()?;
                        tokens.ensure_available(length.saturating_add(3), "zone list length", true);
                        tokens.expect("(")?;
                        let wanted = keys.iter().position(|(name, _)| name.as_bytes() == key);
                        let mut list = wanted.map(|slot| ZoneList {
                            list_type,
                            values: match keys[slot].1 {
                                ZoneElement::Label => {
                                    ZoneValues::Labels(Vec::with_capacity(tokens.fit(length, 2)))
                                }
                                ZoneElement::Bool => {
                                    ZoneValues::Flags(Vec::with_capacity(tokens.fit(length, 2)))
                                }
                            },
                            invalid: None,
                        });
                        for _ in 0..length {
                            let value = tokens.next()?;
                            let Some(list) = list.as_mut().filter(|list| list.invalid.is_none())
                            else {
                                continue;
                            };
                            let read = match &mut list.values {
                                ZoneValues::Labels(labels) => match std::str::from_utf8(value)
                                    .ok()
                                    .and_then(|text| text.parse().ok())
                                {
                                    Some(label) => {
                                        labels.push(label);
                                        true
                                    }
                                    None => false,
                                },
                                ZoneValues::Flags(flags) => match value {
                                    b"0" | b"false" => {
                                        flags.push(false);
                                        true
                                    }
                                    b"1" | b"true" => {
                                        flags.push(true);
                                        true
                                    }
                                    _ => false,
                                },
                            };
                            if !read {
                                list.invalid = Some(String::from_utf8_lossy(value).into_owned());
                            }
                        }
                        tokens.expect(")")?;
                        tokens.expect(";")?;
                        if let (Some(slot), Some(list)) = (wanted, list) {
                            lists[slot] = Some(list);
                        }
                    }
                    _ => {}
                }
            }
            if !names.insert(name.clone()) {
                return Err(parse_error(tokens.path(), format!("duplicate zone {name}")));
            }
            result.push((name, lists));
        }
        tokens.expect(")")?;
        tokens.finish()?;
        Ok(result)
    })
}

/// A zone's list of `key`, checked to declare `List<element>` and to hold only such values.
fn zone_list(
    path: &Path,
    zone: &str,
    list: Option<ZoneList>,
    key: &str,
    element: ZoneElement,
) -> Result<ZoneValues, PolyMeshError> {
    let list = list.ok_or_else(|| parse_error(path, format!("zone {zone} has no {key}")))?;
    if !list
        .list_type
        .starts_with(&format!("List<{}>", element.name()))
    {
        return Err(parse_error(
            path,
            format!("zone {zone} has unsupported {}", list.list_type),
        ));
    }
    if let Some(value) = list.invalid {
        return Err(parse_error(
            path,
            match element {
                ZoneElement::Label => format!("zone {zone} has invalid label {value:?}"),
                ZoneElement::Bool => format!("zone {zone} has invalid flip flag {value:?}"),
            },
        ));
    }
    Ok(list.values)
}

fn zone_labels(values: ZoneValues) -> Vec<usize> {
    match values {
        ZoneValues::Labels(labels) => labels,
        ZoneValues::Flags(_) => unreachable!("a label list holds labels"),
    }
}

fn parse_cell_zones(
    path: &Path,
    aggregate: Option<&mut Sha256>,
) -> Result<(BTreeMap<String, Vec<usize>>, String), PolyMeshError> {
    let (zones, sha256) = parse_zones(path, aggregate, &[("cellLabels", ZoneElement::Label)])?;
    let mut result = BTreeMap::new();
    for (name, mut lists) in zones {
        let values = zone_list(
            path,
            &name,
            lists[0].take(),
            "cellLabels",
            ZoneElement::Label,
        )?;
        result.insert(name, zone_labels(values));
    }
    Ok((result, sha256))
}

fn parse_face_zones(path: &Path) -> Result<FaceZones, PolyMeshError> {
    let keys = [
        ("faceLabels", ZoneElement::Label),
        ("flipMap", ZoneElement::Bool),
    ];
    let (zones, _) = parse_zones(path, None, &keys)?;
    let mut result = FaceZones::new();
    for (name, mut lists) in zones {
        let faces = zone_labels(zone_list(
            path,
            &name,
            lists[0].take(),
            "faceLabels",
            ZoneElement::Label,
        )?);
        let flip_map = match zone_list(path, &name, lists[1].take(), "flipMap", ZoneElement::Bool)?
        {
            ZoneValues::Flags(flags) => flags,
            ZoneValues::Labels(_) => unreachable!("a bool list holds flags"),
        };
        result.insert(name, FaceZone { faces, flip_map });
    }
    Ok(result)
}

/// The polyMesh objects present under `root`, in hash order: the six
/// required files, then `faceZones` when it exists.
pub fn poly_mesh_files(root: &Path) -> Vec<&'static str> {
    let mut names = POLY_MESH_FILES.to_vec();
    if root.join(FACE_ZONES_FILE).is_file() {
        names.push(FACE_ZONES_FILE);
    }
    names
}

pub fn aggregate_poly_mesh_sha256(root: &Path) -> Result<String, PolyMeshError> {
    let mut digest = Sha256::new();
    for name in poly_mesh_files(root) {
        digest.update(name.as_bytes());
        digest.update([0]);
        let path = root.join(name);
        fs::File::open(&path)
            .and_then(|mut file| std::io::copy(&mut file, &mut digest))
            .map_err(|source| PolyMeshError::Read { path, source })?;
    }
    Ok(hex::encode(digest.finalize()))
}

/// Face zones written beside a polyMesh; empty when it has no `faceZones`.
pub fn read_face_zones(
    root: impl AsRef<Path>,
    mesh: &PolyMesh,
) -> Result<FaceZones, PolyMeshError> {
    let path = root.as_ref().join(FACE_ZONES_FILE);
    if !path.is_file() {
        return Ok(FaceZones::new());
    }
    let zones = parse_face_zones(&path)?;
    mesh.validate_face_zones(&zones)?;
    Ok(zones)
}

/// Open `path` and read its first byte: the errors hashing every file first gave, in file order.
fn probe(path: &Path) -> Result<(), PolyMeshError> {
    fs::File::open(path)
        .and_then(|mut file| std::io::Read::read(&mut file, &mut [0_u8; 1]))
        .map(|_| ())
        .map_err(|source| PolyMeshError::Read {
            path: path.to_path_buf(),
            source,
        })
}

/// The polyMesh under `root`: each object streamed once, its bytes hashed (file and aggregate
/// SHA-256) as they are parsed into the compact poly view, then validated.
#[instrument(level = "info", skip_all, fields(stage = "read_poly_mesh"))]
pub fn read_poly_mesh(root: impl AsRef<Path>) -> Result<PolyMesh, PolyMeshError> {
    let root = root.as_ref();
    let names = poly_mesh_files(root);
    for name in &names {
        probe(&root.join(name))?;
    }
    let mut aggregate = Sha256::new();
    let mut file_sha256 = BTreeMap::new();
    let object = |aggregate: &mut Sha256, name: &str| {
        aggregate.update(name.as_bytes());
        aggregate.update([0]);
        root.join(name)
    };
    let path = object(&mut aggregate, "points");
    let (points, sha256) = parse_points(&path, Some(&mut aggregate))?;
    file_sha256.insert("points".to_string(), sha256);
    let path = object(&mut aggregate, "faces");
    let (faces, sha256) = parse_faces(&path, Some(&mut aggregate))?;
    file_sha256.insert("faces".to_string(), sha256);
    let path = object(&mut aggregate, "owner");
    let (owner, sha256) = parse_labels(&path, Some(&mut aggregate))?;
    file_sha256.insert("owner".to_string(), sha256);
    let path = object(&mut aggregate, "neighbour");
    let (neighbour, sha256) = parse_labels(&path, Some(&mut aggregate))?;
    file_sha256.insert("neighbour".to_string(), sha256);
    let path = object(&mut aggregate, "boundary");
    let (patches, sha256) = parse_boundary(&path, &mut aggregate)?;
    file_sha256.insert("boundary".to_string(), sha256);
    let path = object(&mut aggregate, "cellZones");
    let (cell_zones, sha256) = parse_cell_zones(&path, Some(&mut aggregate))?;
    file_sha256.insert("cellZones".to_string(), sha256);
    if names.contains(&FACE_ZONES_FILE) {
        let path = object(&mut aggregate, FACE_ZONES_FILE);
        file_sha256.insert(
            FACE_ZONES_FILE.to_string(),
            hash_file(&path, &mut aggregate)?,
        );
    }
    let mesh = PolyMesh {
        points: points.into(),
        connectivity: connectivity(faces, owner, neighbour),
        patches,
        cell_zones: cell_zones.into(),
        file_sha256,
        poly_mesh_sha256: hex::encode(aggregate.finalize()),
    };
    mesh.validate()?;
    Ok(mesh)
}

pub fn parse_scalar_field(path: impl AsRef<Path>) -> Result<Vec<f64>, PolyMeshError> {
    let path = path.as_ref();
    let (values, _) = parse_object(path, None, |tokens| {
        while tokens.next()? != b"internalField" {}
        tokens.expect("nonuniform")?;
        let list_type = String::from_utf8_lossy(tokens.next()?).into_owned();
        if !list_type.starts_with("List<scalar>") {
            return Err(parse_error(path, format!("unsupported field {list_type}")));
        }
        let count = tokens.usize()?;
        tokens.ensure_available(count.saturating_add(3), "scalar-field count", false);
        tokens.expect("(")?;
        let mut values = Vec::with_capacity(tokens.fit(count, 2));
        for _ in 0..count {
            values.push(tokens.f64()?);
        }
        tokens.expect(")")?;
        tokens.expect(";")?;
        Ok(values)
    })?;
    Ok(values)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::HexMesh;
    use crate::fixtures::{annular_sector, synthetic_section, two_region_annulus};
    use tempfile::tempdir;

    /// A poly view as nested lists: the form the validation cases edit.
    #[derive(Debug, Clone)]
    struct Parts {
        points: Vec<Point3>,
        faces: Vec<Vec<usize>>,
        owner: Vec<usize>,
        neighbour: Vec<usize>,
        patches: Vec<BoundaryPatch>,
        cell_zones: BTreeMap<String, Vec<usize>>,
    }

    impl Parts {
        fn of(mesh: &PolyMesh) -> Self {
            Self {
                points: mesh.points.to_vec(),
                faces: (0..mesh.face_count())
                    .map(|face| mesh.face(face).to_vec())
                    .collect(),
                owner: (0..mesh.connectivity.owner_count())
                    .map(|face| mesh.owner(face))
                    .collect(),
                neighbour: (0..mesh.internal_face_count())
                    .map(|face| mesh.neighbour(face))
                    .collect(),
                patches: mesh.patches.clone(),
                cell_zones: (*mesh.cell_zones).clone(),
            }
        }

        fn mesh(&self) -> PolyMesh {
            PolyMesh::from_lists(
                self.points.clone(),
                &self.faces,
                &self.owner,
                &self.neighbour,
                self.patches.clone(),
                self.cell_zones.clone(),
            )
        }

        fn cell_count(&self) -> usize {
            self.owner
                .iter()
                .chain(&self.neighbour)
                .max()
                .map_or(0, |maximum| maximum + 1)
        }
    }

    /// `PolyMesh::validate` before order 037 (a `BTreeSet` per face and per cell zone, nested
    /// face lists), the reference the allocation-free version must match decision for decision
    /// and message for message in both label widths.
    fn validate_reference(mesh: &Parts) -> Result<(), PolyMeshError> {
        if mesh.points.iter().any(|point| !point.is_finite()) {
            return Err(PolyMeshError::Invariant(
                "point coordinates must be finite".to_string(),
            ));
        }
        if mesh.faces.len() != mesh.owner.len() {
            return Err(PolyMeshError::Invariant(format!(
                "{} faces but {} owner labels",
                mesh.faces.len(),
                mesh.owner.len()
            )));
        }
        if mesh.neighbour.len() > mesh.faces.len() {
            return Err(PolyMeshError::Invariant(format!(
                "{} neighbour labels but {} faces",
                mesh.neighbour.len(),
                mesh.faces.len()
            )));
        }
        for (face, vertices) in mesh.faces.iter().enumerate() {
            if vertices.len() < 3 {
                return Err(PolyMeshError::Invariant(format!(
                    "face {face} has {} vertices; at least three are required",
                    vertices.len()
                )));
            }
            if let Some(point) = vertices
                .iter()
                .copied()
                .find(|point| *point >= mesh.points.len())
            {
                return Err(PolyMeshError::Invariant(format!(
                    "face {face} references point {point}, but only {} points exist",
                    mesh.points.len()
                )));
            }
            let distinct = vertices.iter().copied().collect::<BTreeSet<_>>();
            if distinct.len() != vertices.len() {
                return Err(PolyMeshError::Invariant(format!(
                    "face {face} contains duplicate point labels"
                )));
            }
        }
        let mut previous_pair = None;
        for face in 0..mesh.neighbour.len() {
            let pair = (mesh.owner[face], mesh.neighbour[face]);
            if pair.0 >= pair.1 {
                return Err(PolyMeshError::Invariant(format!(
                    "internal face {face} requires owner < neighbour, got {} >= {}",
                    pair.0, pair.1
                )));
            }
            if previous_pair.is_some_and(|previous| previous > pair) {
                return Err(PolyMeshError::Invariant(format!(
                    "internal face {face} is not in upper-triangular order: {pair:?} follows {previous_pair:?}"
                )));
            }
            previous_pair = Some(pair);
        }
        let cells = mesh.cell_count();
        if cells == 0 {
            return Err(PolyMeshError::Invariant(
                "mesh must contain at least one cell".to_string(),
            ));
        }
        let mut referenced_cells = vec![false; cells];
        for label in mesh.owner.iter().chain(&mesh.neighbour) {
            referenced_cells[*label] = true;
        }
        if let Some(cell) = referenced_cells.iter().position(|referenced| !referenced) {
            return Err(PolyMeshError::Invariant(format!(
                "cell label range is sparse; cell {cell} is unreferenced"
            )));
        }
        let mut expected_start = mesh.neighbour.len();
        let mut patch_names = BTreeSet::new();
        for patch in &mesh.patches {
            if !patch_names.insert(patch.name.as_str()) {
                return Err(PolyMeshError::Invariant(format!(
                    "duplicate boundary patch name {}",
                    patch.name
                )));
            }
            if patch.start_face != expected_start {
                return Err(PolyMeshError::Invariant(format!(
                    "patch {} starts at {}, expected {}",
                    patch.name, patch.start_face, expected_start
                )));
            }
            expected_start = expected_start.checked_add(patch.n_faces).ok_or_else(|| {
                PolyMeshError::Invariant(format!("patch {} face range overflows", patch.name))
            })?;
            if patch
                .match_tolerance
                .is_some_and(|value| !value.is_finite() || value <= 0.0)
            {
                return Err(PolyMeshError::Invariant(format!(
                    "patch {} matchTolerance must be finite and positive",
                    patch.name
                )));
            }
        }
        if expected_start != mesh.faces.len() {
            return Err(PolyMeshError::Invariant(format!(
                "patch inventory ends at {expected_start}, expected {}",
                mesh.faces.len()
            )));
        }
        let patches_by_name = mesh
            .patches
            .iter()
            .map(|patch| (patch.name.as_str(), patch))
            .collect::<BTreeMap<_, _>>();
        for patch in mesh
            .patches
            .iter()
            .filter(|patch| patch.patch_type.starts_with("cyclic"))
        {
            let neighbour_name = patch.neighbour_patch.as_deref().ok_or_else(|| {
                PolyMeshError::Invariant(format!(
                    "cyclic patch {} is missing neighbourPatch",
                    patch.name
                ))
            })?;
            let neighbour = patches_by_name.get(neighbour_name).ok_or_else(|| {
                PolyMeshError::Invariant(format!(
                    "cyclic patch {} names missing neighbourPatch {neighbour_name}",
                    patch.name
                ))
            })?;
            if neighbour.neighbour_patch.as_deref() != Some(patch.name.as_str()) {
                return Err(PolyMeshError::Invariant(format!(
                    "cyclic patches {} and {} are not reciprocal",
                    patch.name, neighbour.name
                )));
            }
            if neighbour.patch_type != patch.patch_type {
                return Err(PolyMeshError::Invariant(format!(
                    "coupled patches {} and {} have types {} and {}",
                    patch.name, neighbour.name, patch.patch_type, neighbour.patch_type
                )));
            }
            if patch.patch_type != "cyclicAMI" && patch.n_faces != neighbour.n_faces {
                return Err(PolyMeshError::Invariant(format!(
                    "cyclic patches {} and {} have different face counts",
                    patch.name, neighbour.name
                )));
            }
        }
        for (zone, labels) in &mesh.cell_zones {
            let mut distinct = BTreeSet::new();
            for label in labels {
                if *label >= cells {
                    return Err(PolyMeshError::Invariant(format!(
                        "cell zone {zone} references cell {label}, but only {cells} cells exist"
                    )));
                }
                if !distinct.insert(*label) {
                    return Err(PolyMeshError::Invariant(format!(
                        "cell zone {zone} contains duplicate cell label {label}"
                    )));
                }
            }
        }
        Ok(())
    }

    /// The reference's result, which the compact mesh must give in the 32-bit and the 64-bit
    /// layout (same variant and message); the error text.
    fn same_decision(parts: &Parts) -> Option<String> {
        let reference = validate_reference(parts).map_err(|error| format!("{error:?}"));
        let narrow = parts.mesh();
        let wide = PolyMesh {
            connectivity: narrow.connectivity.widened(),
            ..narrow.clone()
        };
        assert!(narrow.connectivity.is_narrow() && !wide.connectivity.is_narrow());
        for mesh in [narrow, wide] {
            assert_eq!(
                mesh.validate().map_err(|error| format!("{error:?}")),
                reference
            );
        }
        reference.err()
    }

    /// An `nx × ny × nz` hex block with its x faces as an ordered cyclic pair, the rest as walls,
    /// every cell in one zone and the internal faces in upper-triangular order.
    fn block(nx: usize, ny: usize, nz: usize) -> Parts {
        let point = |i: usize, j: usize, k: usize| i + (nx + 1) * (j + (ny + 1) * k);
        let cell = |i: usize, j: usize, k: usize| i + nx * (j + ny * k);
        let x_face = |i, j, k| {
            vec![
                point(i, j, k),
                point(i, j + 1, k),
                point(i, j + 1, k + 1),
                point(i, j, k + 1),
            ]
        };
        let y_face = |i, j, k| {
            vec![
                point(i, j, k),
                point(i, j, k + 1),
                point(i + 1, j, k + 1),
                point(i + 1, j, k),
            ]
        };
        let z_face = |i, j, k| {
            vec![
                point(i, j, k),
                point(i + 1, j, k),
                point(i + 1, j + 1, k),
                point(i, j + 1, k),
            ]
        };
        let mut points = Vec::new();
        for k in 0..=nz {
            for j in 0..=ny {
                for i in 0..=nx {
                    points.push(Point3::new(i as f64, j as f64, k as f64));
                }
            }
        }
        let (mut faces, mut owner, mut neighbour) = (Vec::new(), Vec::new(), Vec::new());
        for k in 0..nz {
            for j in 0..ny {
                for i in 0..nx {
                    for (inside, face, next) in [
                        (i + 1 < nx, x_face(i + 1, j, k), (i + 1, j, k)),
                        (j + 1 < ny, y_face(i, j + 1, k), (i, j + 1, k)),
                        (k + 1 < nz, z_face(i, j, k + 1), (i, j, k + 1)),
                    ] {
                        if inside {
                            faces.push(face);
                            owner.push(cell(i, j, k));
                            neighbour.push(cell(next.0, next.1, next.2));
                        }
                    }
                }
            }
        }
        let (mut low, mut high, mut walls) = (Vec::new(), Vec::new(), Vec::new());
        for k in 0..nz {
            for j in 0..ny {
                low.push((x_face(0, j, k), cell(0, j, k)));
                high.push((x_face(nx, j, k), cell(nx - 1, j, k)));
            }
            for i in 0..nx {
                walls.push((y_face(i, 0, k), cell(i, 0, k)));
                walls.push((y_face(i, ny, k), cell(i, ny - 1, k)));
            }
        }
        for j in 0..ny {
            for i in 0..nx {
                walls.push((z_face(i, j, 0), cell(i, j, 0)));
                walls.push((z_face(i, j, nz), cell(i, j, nz - 1)));
            }
        }
        let mut patches = Vec::new();
        for (name, patch_type, mate, side) in [
            ("periodic1", "cyclic", Some("periodic2"), low),
            ("periodic2", "cyclic", Some("periodic1"), high),
            ("walls", "wall", None, walls),
        ] {
            patches.push(BoundaryPatch {
                name: name.to_string(),
                patch_type: patch_type.to_string(),
                start_face: faces.len(),
                n_faces: side.len(),
                neighbour_patch: mate.map(str::to_string),
                ..boundary_patch(0, 0)
            });
            for (face, cell) in side {
                faces.push(face);
                owner.push(cell);
            }
        }
        Parts {
            points,
            faces,
            owner,
            neighbour,
            patches,
            cell_zones: BTreeMap::from([("block".to_string(), (0..nx * ny * nz).collect())]),
        }
    }

    #[test]
    fn allocation_free_validate_accepts_every_valid_fixture_as_before() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures");
        let mut meshes = [
            "order-097",
            "order-004-2d-determinant",
            "order-038-oracle/swap-nodes",
            "order-038-oracle/jitter-0.45",
            "order-038-oracle/twist-face",
        ]
        .map(|fixture| read_poly_mesh(root.join(fixture).join("constant/polyMesh")).unwrap())
        .to_vec();
        let (_, section) = synthetic_section();
        meshes.push(
            HexMesh::from_section(&section)
                .unwrap()
                .poly_mesh()
                .unwrap()
                .0,
        );
        meshes.push(annular_sector([3, 4, 5]).poly_mesh().unwrap().0);
        meshes.push(two_region_annulus().poly_mesh().unwrap().0);
        let mut parts = meshes.iter().map(Parts::of).collect::<Vec<_>>();
        for (mesh, parts) in meshes.iter().zip(&parts) {
            assert_eq!(parts.mesh().connectivity, mesh.connectivity);
        }
        parts.push(block(1, 1, 1));
        parts.push(block(3, 4, 5));
        for parts in &parts {
            assert_eq!(same_decision(parts), None);
        }
    }

    #[test]
    fn allocation_free_validate_rejects_every_invalid_mesh_with_the_same_error() {
        type Mutation = fn(&mut Parts);
        let cells = block(3, 4, 5).cell_count();
        let internal = block(3, 4, 5).neighbour.len();
        let cases: [(&str, Mutation, Option<&str>); 33] = [
            (
                "non-finite point",
                |m| m.points[5].x = f64::NAN,
                Some("must be finite"),
            ),
            ("owner count", |m| _ = m.owner.pop(), Some("owner labels")),
            (
                "neighbour count",
                |m| m.neighbour.resize(m.faces.len() + 1, 0),
                Some("neighbour labels but"),
            ),
            (
                "two-vertex face",
                |m| m.faces[2].truncate(2),
                Some("at least three are required"),
            ),
            (
                "out-of-range label",
                |m| m.faces[7][1] = m.points.len() + 3,
                Some("references point"),
            ),
            (
                "duplicate label in a quad",
                |m| m.faces[4][3] = m.faces[4][0],
                Some("duplicate point labels"),
            ),
            (
                "duplicate label in a 20-gon",
                |m| m.faces[9] = (0..19).chain([5]).collect(),
                Some("face 9 contains duplicate"),
            ),
            ("distinct 20-gon", |m| m.faces[9] = (0..20).collect(), None),
            (
                "owner not below neighbour",
                |m| (m.owner[0], m.neighbour[0]) = (m.neighbour[0], m.owner[0]),
                Some("requires owner < neighbour"),
            ),
            (
                "unordered internal faces",
                |m| {
                    let last = m.neighbour.len() - 1;
                    m.faces.swap(0, last);
                    m.owner.swap(0, last);
                    m.neighbour.swap(0, last);
                },
                Some("upper-triangular order"),
            ),
            (
                "duplicate internal face, patches shifted",
                |m| {
                    m.faces.insert(2, m.faces[1].clone());
                    m.owner.insert(2, m.owner[1]);
                    m.neighbour.insert(2, m.neighbour[1]);
                    m.patches.iter_mut().for_each(|patch| patch.start_face += 1);
                },
                None,
            ),
            (
                "duplicate internal face, patches unshifted",
                |m| {
                    m.faces.insert(2, m.faces[1].clone());
                    m.owner.insert(2, m.owner[1]);
                    m.neighbour.insert(2, m.neighbour[1]);
                },
                Some("patch periodic1 starts at"),
            ),
            (
                "duplicate boundary face",
                |m| {
                    m.faces.push(m.faces.last().unwrap().clone());
                    m.owner.push(*m.owner.last().unwrap());
                    m.patches[2].n_faces += 1;
                },
                None,
            ),
            (
                "open cell, one wall face removed",
                |m| {
                    m.faces.pop();
                    m.owner.pop();
                    m.patches[2].n_faces -= 1;
                },
                None,
            ),
            (
                "open cell, unreferenced",
                |m| {
                    m.owner
                        .iter_mut()
                        .chain(&mut m.neighbour)
                        .for_each(|cell| *cell += 1);
                },
                Some("cell 0 is unreferenced"),
            ),
            (
                "no cells",
                |m| {
                    m.faces.clear();
                    m.owner.clear();
                    m.neighbour.clear();
                },
                Some("at least one cell"),
            ),
            (
                "duplicate patch name",
                |m| m.patches[2].name = "periodic1".to_string(),
                Some("duplicate boundary patch name periodic1"),
            ),
            (
                "patch start",
                |m| m.patches[1].start_face += 1,
                Some("patch periodic2 starts at"),
            ),
            (
                "patch range overflow",
                |m| m.patches[2].n_faces = usize::MAX,
                Some("face range overflows"),
            ),
            (
                "NaN matchTolerance",
                |m| m.patches[0].match_tolerance = Some(f64::NAN),
                Some("matchTolerance"),
            ),
            (
                "zero matchTolerance",
                |m| m.patches[0].match_tolerance = Some(0.0),
                Some("matchTolerance"),
            ),
            (
                "positive matchTolerance",
                |m| m.patches[0].match_tolerance = Some(1e-4),
                None,
            ),
            (
                "inventory end",
                |m| m.patches[2].n_faces -= 1,
                Some("patch inventory ends at"),
            ),
            (
                "cyclic without neighbourPatch",
                |m| m.patches[0].neighbour_patch = None,
                Some("is missing neighbourPatch"),
            ),
            (
                "cyclic names a missing patch",
                |m| m.patches[0].neighbour_patch = Some("nowhere".to_string()),
                Some("names missing neighbourPatch nowhere"),
            ),
            (
                "cyclic not reciprocal",
                |m| m.patches[1].neighbour_patch = Some("walls".to_string()),
                Some("are not reciprocal"),
            ),
            (
                "coupled types differ",
                |m| m.patches[1].patch_type = "cyclicAMI".to_string(),
                Some("have types cyclic and cyclicAMI"),
            ),
            (
                "unmatched cyclic halves",
                |m| {
                    m.patches[1].n_faces -= 1;
                    m.patches[2].start_face -= 1;
                    m.patches[2].n_faces += 1;
                },
                Some("have different face counts"),
            ),
            (
                "unmatched AMI halves",
                |m| {
                    m.patches[1].n_faces -= 1;
                    m.patches[2].start_face -= 1;
                    m.patches[2].n_faces += 1;
                    m.patches[0].patch_type = "cyclicAMI".to_string();
                    m.patches[1].patch_type = "cyclicAMI".to_string();
                },
                None,
            ),
            (
                "zone label out of range",
                |m| m.cell_zones.get_mut("block").unwrap().push(1_000),
                Some("references cell 1000"),
            ),
            (
                "zone label equal to the cell count",
                |m| {
                    let cells = m.cell_count();
                    m.cell_zones.get_mut("block").unwrap().push(cells);
                },
                Some("but only 60 cells exist"),
            ),
            (
                "zone duplicate",
                |m| m.cell_zones.get_mut("block").unwrap().push(3),
                Some("duplicate cell label 3"),
            ),
            (
                "second zone duplicate",
                |m| _ = m.cell_zones.insert("second".to_string(), vec![5, 1, 5]),
                Some("zone second contains duplicate cell label 5"),
            ),
        ];
        assert_eq!((cells, internal), (60, 133));
        for (name, mutate, expected) in cases {
            let mut mesh = block(3, 4, 5);
            mutate(&mut mesh);
            let error = same_decision(&mesh);
            match expected {
                Some(fragment) => assert!(
                    error
                        .as_deref()
                        .is_some_and(|error| error.contains(fragment)),
                    "{name}: {error:?}"
                ),
                None => assert_eq!(error, None, "{name}"),
            }
        }

        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/fixtures/order-097/constant/polyMesh");
        let order_097 = Parts::of(&read_poly_mesh(root).unwrap());
        let large: [(&str, Mutation, Option<&str>); 5] = [
            (
                "late duplicate label",
                |m| m.faces[300_000][2] = m.faces[300_000][0],
                Some("face 300000 contains duplicate"),
            ),
            (
                "late owner swap",
                |m| {
                    (m.owner[342_000], m.neighbour[342_000]) =
                        (m.neighbour[342_000], m.owner[342_000])
                },
                Some("internal face 342000"),
            ),
            (
                "duplicated face in each periodic half",
                |m| {
                    let index = m
                        .patches
                        .iter()
                        .position(|patch| patch.name == "periodic1")
                        .unwrap();
                    let end = m.patches[index].start_face + m.patches[index].n_faces;
                    m.faces.insert(end, m.faces[end - 1].clone());
                    m.owner.insert(end, m.owner[end - 1]);
                    m.patches[index].n_faces += 1;
                    m.patches[index + 1].start_face += 1;
                    m.faces.push(m.faces.last().unwrap().clone());
                    m.owner.push(*m.owner.last().unwrap());
                    m.patches[index + 1].n_faces += 1;
                },
                None,
            ),
            (
                "periodic halves unmatched",
                |m| {
                    let index = m
                        .patches
                        .iter()
                        .position(|patch| patch.name == "periodic1")
                        .unwrap();
                    m.patches[index].n_faces -= 1;
                    m.patches[index + 1].start_face -= 1;
                    m.patches[index + 1].n_faces += 1;
                },
                Some("different face counts"),
            ),
            (
                "zone duplicate",
                |m| {
                    let zone = m.cell_zones.get_mut("passageCells").unwrap();
                    zone.push(zone[117_000]);
                },
                Some("duplicate cell label"),
            ),
        ];
        for (name, mutate, expected) in large {
            let mut mesh = order_097.clone();
            mutate(&mut mesh);
            let error = same_decision(&mesh);
            match expected {
                Some(fragment) => assert!(
                    error
                        .as_deref()
                        .is_some_and(|error| error.contains(fragment)),
                    "{name}: {error:?}"
                ),
                None => assert_eq!(error, None, "{name}"),
            }
        }
    }

    fn fixture() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/fixtures/order-097/constant/polyMesh")
    }

    fn boundary_patch(start_face: usize, n_faces: usize) -> BoundaryPatch {
        BoundaryPatch {
            name: "walls".to_string(),
            patch_type: "wall".to_string(),
            start_face,
            n_faces,
            neighbour_patch: None,
            transform: None,
            rotation_axis: None,
            rotation_centre: None,
            separation_vector: None,
            match_tolerance: None,
        }
    }

    fn small_mesh() -> Parts {
        Parts {
            points: vec![
                Point3::new(0.0, 0.0, 0.0),
                Point3::new(1.0, 0.0, 0.0),
                Point3::new(0.0, 1.0, 0.0),
                Point3::new(0.0, 0.0, 1.0),
                Point3::new(1.0, 1.0, 1.0),
            ],
            faces: vec![vec![0, 1, 2], vec![0, 2, 3], vec![0, 1, 4]],
            owner: vec![0, 0, 1],
            neighbour: vec![1],
            patches: vec![boundary_patch(1, 2)],
            cell_zones: BTreeMap::new(),
        }
    }

    fn foam_object(format: &str, body: &str) -> String {
        format!(
            "FoamFile\n{{\nversion 2.0;\nformat {format};\nclass vectorField;\nobject test;\n}}\n{body}\n"
        )
    }

    #[test]
    fn reads_order_097_inventory_and_hashes() {
        let mesh = read_poly_mesh(fixture()).unwrap();
        assert_eq!(mesh.points.len(), 129_066);
        assert_eq!(mesh.face_count(), 364_664);
        assert!(matches!(
            &mesh.connectivity,
            Connectivity::Narrow(Topology {
                faces: FaceList::Quads(_),
                ..
            })
        ));
        assert_eq!(mesh.internal_face_count(), 342_664);
        assert_eq!(mesh.cell_count(), 117_888);
        assert_eq!(
            mesh.poly_mesh_sha256,
            "cc6f2538d741c0870c133fb00af8e372c7e8b6be44459a686c87e3153410f86f"
        );
        assert_eq!(mesh.patch("blade").unwrap().n_faces, 7_392);
        assert_eq!(mesh.patch("periodic1").unwrap().patch_type, "cyclic");
        assert_eq!(mesh.cell_zones["passageCells"].len(), 117_888);
    }

    #[test]
    fn reads_pinned_scalar_fields() {
        let root =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/order-107/constant");
        let determinant = parse_scalar_field(root.join("cellDeterminant")).unwrap();
        assert_eq!(determinant.len(), 117_888);
        assert_eq!(
            determinant.iter().copied().reduce(f64::min).unwrap(),
            2.124029535224074e-05
        );
    }

    #[test]
    fn rejects_non_ascii_binary_and_malformed_counts() {
        let directory = tempdir().unwrap();
        let path = directory.path().join("points");

        fs::write(&path, foam_object("ascii", "1\n(\n(0 0 0)\n)\n// café")).unwrap();
        assert!(
            parse_points(&path, None)
                .unwrap_err()
                .to_string()
                .contains("ASCII")
        );

        fs::write(&path, foam_object("binary", "1\n(\n(0 0 0)\n)")).unwrap();
        assert!(
            parse_points(&path, None)
                .unwrap_err()
                .to_string()
                .contains("format must be ascii")
        );

        fs::write(&path, foam_object("ascii", "2\n(\n(0 0 0)\n)")).unwrap();
        assert!(
            parse_points(&path, None)
                .unwrap_err()
                .to_string()
                .contains("point count")
        );
    }

    #[test]
    fn rejects_duplicate_face_labels_and_invalid_cell_ranges() {
        let mut duplicate = small_mesh();
        duplicate.faces[0] = vec![0, 0, 2];
        assert!(
            duplicate
                .mesh()
                .validate()
                .unwrap_err()
                .to_string()
                .contains("duplicate point labels")
        );

        let mut sparse = small_mesh();
        sparse.owner[2] = 3;
        assert!(
            sparse
                .mesh()
                .validate()
                .unwrap_err()
                .to_string()
                .contains("cell label range is sparse")
        );

        let mut zone = small_mesh();
        zone.cell_zones.insert("bad".to_string(), vec![0, 2]);
        assert!(
            zone.mesh()
                .validate()
                .unwrap_err()
                .to_string()
                .contains("references cell 2")
        );
    }

    #[test]
    fn rejects_non_upper_triangular_internal_faces() {
        let mut owner_order = small_mesh();
        owner_order.owner[0] = 1;
        owner_order.neighbour[0] = 0;
        assert!(
            owner_order
                .mesh()
                .validate()
                .unwrap_err()
                .to_string()
                .contains("owner < neighbour")
        );

        let mut face_order = small_mesh();
        face_order.faces.insert(1, face_order.faces[0].clone());
        face_order.owner = vec![0, 0, 0, 1];
        face_order.neighbour = vec![2, 1];
        face_order.patches[0].start_face = 2;
        assert!(
            face_order
                .mesh()
                .validate()
                .unwrap_err()
                .to_string()
                .contains("upper-triangular order")
        );
    }

    #[test]
    fn rejects_duplicate_and_nonreciprocal_boundary_patches() {
        let mut duplicate = small_mesh();
        duplicate.patches = vec![boundary_patch(1, 1), boundary_patch(2, 1)];
        assert!(
            duplicate
                .mesh()
                .validate()
                .unwrap_err()
                .to_string()
                .contains("duplicate boundary patch")
        );

        let mut cyclic = small_mesh();
        cyclic.patches[0].name = "periodic1".to_string();
        cyclic.patches[0].patch_type = "cyclic".to_string();
        cyclic.patches[0].neighbour_patch = Some("periodic2".to_string());
        assert!(
            cyclic
                .mesh()
                .validate()
                .unwrap_err()
                .to_string()
                .contains("missing neighbourPatch periodic2")
        );
    }
}

/// The streamed reader against the whole-text reader it replaced (`poly_mesh_reference`): the same
/// values bit for bit and the same errors, with read blocks small enough to split every token,
/// comment and header.
#[cfg(test)]
mod stream_tests {
    use std::fmt::Debug;

    use super::*;
    use crate::HexMesh;
    use crate::fixtures::{annular_sector, synthetic_section, two_region_annulus};
    use crate::foam_text::TEST_BLOCK;
    use crate::openfoam::write_openfoam;
    use crate::poly_mesh_reference as reference;
    use tempfile::tempdir;

    const BLOCKS: [usize; 5] = [1, 2, 3, 8, 1 << 20];

    fn with_block<T>(block: usize, run: impl FnOnce() -> T) -> T {
        let previous = TEST_BLOCK.with(|cell| cell.replace(block));
        let value = run();
        TEST_BLOCK.with(|cell| cell.set(previous));
        value
    }

    fn fixture_root() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures")
    }

    fn point_bits(points: &[Point3]) -> Vec<[u64; 3]> {
        points
            .iter()
            .map(|point| [point.x.to_bits(), point.y.to_bits(), point.z.to_bits()])
            .collect()
    }

    /// The whole-text reader's mesh and face zones under `root`.
    fn reference_read(root: &Path) -> (PolyMesh, FaceZones) {
        let mesh = reference::read_poly_mesh(root).unwrap();
        let zones = reference::read_face_zones(root, &mesh).unwrap();
        (mesh, zones)
    }

    fn assert_same_read(root: &Path, (expected, expected_zones): &(PolyMesh, FaceZones)) {
        let mesh = read_poly_mesh(root).unwrap();
        let name = root.display();
        assert_eq!(
            point_bits(&mesh.points),
            point_bits(&expected.points),
            "{name}"
        );
        assert_eq!(mesh.connectivity, expected.connectivity, "{name}");
        assert_eq!(
            format!("{:?}", mesh.patches),
            format!("{:?}", expected.patches),
            "{name}"
        );
        assert_eq!(mesh.cell_zones, expected.cell_zones, "{name}");
        assert_eq!(mesh.file_sha256, expected.file_sha256, "{name}");
        assert_eq!(mesh.poly_mesh_sha256, expected.poly_mesh_sha256, "{name}");
        assert_eq!(
            &read_face_zones(root, &mesh).unwrap(),
            expected_zones,
            "{name}"
        );
    }

    #[test]
    fn the_streamed_reader_reads_every_fixture_as_the_whole_text_reader_did() {
        let fixtures = fixture_root();
        let large = [
            "order-097",
            "order-004-2d-determinant",
            "order-038-oracle/swap-nodes",
            "order-038-oracle/jitter-0.45",
            "order-038-oracle/twist-face",
        ]
        .map(|fixture| fixtures.join(fixture).join("constant/polyMesh"));
        let written = tempdir().unwrap();
        let (_, section) = synthetic_section();
        let mut small = Vec::new();
        for (name, hex) in [
            ("section", HexMesh::from_section(&section).unwrap()),
            ("sector", annular_sector([3, 4, 5])),
            ("annulus", two_region_annulus()),
        ] {
            let (poly, zones) = hex.poly_mesh().unwrap();
            let root = written.path().join(name);
            write_openfoam(&poly, &zones, &root).unwrap();
            small.push(root);
        }
        assert!(small[2].join(FACE_ZONES_FILE).is_file());
        for root in &large {
            let expected = reference_read(root);
            for block in [65_537, 1 << 20] {
                with_block(block, || assert_same_read(root, &expected));
            }
        }
        for root in &small[1..] {
            let expected = reference_read(root);
            for block in BLOCKS {
                with_block(block, || assert_same_read(root, &expected));
            }
        }
        let expected = reference_read(&small[0]);
        with_block(4_099, || assert_same_read(&small[0], &expected));
    }

    #[test]
    fn the_streamed_scalar_field_reads_the_order_107_fields_bit_for_bit() {
        let root = fixture_root().join("order-107/constant");
        for name in [
            "cellDeterminant",
            "face_faceWeight",
            "face_nonOrthoAngle",
            "face_skewness",
        ] {
            let path = root.join(name);
            let bits = |values: Vec<f64>| values.into_iter().map(f64::to_bits).collect::<Vec<_>>();
            assert_eq!(
                bits(parse_scalar_field(&path).unwrap()),
                bits(reference::parse_scalar_field(&path).unwrap()),
                "{name}"
            );
        }
    }

    #[derive(Debug, Clone, Copy)]
    enum Kind {
        Points,
        Faces,
        Labels,
        CellZones,
        FaceZones,
        ScalarField,
    }

    fn outcome<T: Debug>(result: Result<T, PolyMeshError>) -> String {
        match result {
            Ok(value) => format!("ok {value:?}"),
            Err(error) => format!("error {error}"),
        }
    }

    fn bits(values: Vec<f64>) -> Vec<u64> {
        values.into_iter().map(f64::to_bits).collect()
    }

    /// The whole-text reader's outcome on one object, as comparable text: the values (floats by
    /// their bits) or the error's message.
    fn reference_outcome(kind: Kind, path: &Path) -> String {
        match kind {
            Kind::Points => {
                outcome(reference::parse_points(path).map(|points| point_bits(&points)))
            }
            Kind::Faces => outcome(reference::parse_faces(path)),
            Kind::Labels => outcome(reference::parse_labels(path)),
            Kind::CellZones => outcome(reference::parse_cell_zones(path)),
            Kind::FaceZones => outcome(reference::parse_face_zones(path)),
            Kind::ScalarField => outcome(reference::parse_scalar_field(path).map(bits)),
        }
    }

    /// The streamed reader's outcome, in the same form; a streamed file hash must be the file's.
    fn streamed_outcome(kind: Kind, path: &Path) -> String {
        let hashed = |hash: String| {
            assert_eq!(
                hash,
                crate::output::file_sha256(path).unwrap().0,
                "{}",
                path.display()
            )
        };
        match kind {
            Kind::Points => outcome(parse_points(path, None).map(|(points, hash)| {
                hashed(hash);
                point_bits(&points)
            })),
            Kind::Faces => outcome(parse_faces(path, None).map(|(faces, hash)| {
                hashed(hash);
                faces.into_rows::<usize>().into_list()
            })),
            Kind::Labels => outcome(parse_labels(path, None).map(|(labels, hash)| {
                hashed(hash);
                labels.into_labels::<usize>()
            })),
            Kind::CellZones => outcome(parse_cell_zones(path, None).map(|(zones, hash)| {
                hashed(hash);
                zones
            })),
            Kind::FaceZones => outcome(parse_face_zones(path)),
            Kind::ScalarField => outcome(parse_scalar_field(path).map(bits)),
        }
    }

    /// Both readers agree on `bytes` as `kind` at every block size; the outcome.
    fn assert_same_outcome(kind: Kind, path: &Path, bytes: &[u8]) -> String {
        fs::write(path, bytes).unwrap();
        let expected = reference_outcome(kind, path);
        for block in BLOCKS {
            assert_eq!(
                with_block(block, || streamed_outcome(kind, path)),
                expected,
                "{kind:?}, block {block}, text {:?}",
                String::from_utf8_lossy(bytes)
            );
        }
        expected
    }

    const BANNER: &str = "/*--------------------------------*- C++ -*----------------------------------*\\\n\
                          | =========                 |                                                 |\n\
                          \\*---------------------------------------------------------------------------*/\n";

    fn object(class: &str, body: &str) -> String {
        format!(
            "{BANNER}FoamFile\n{{\n    version     2.0;\n    format      ascii;\n    class       {class};\n    \
             object      test;\n}}\n// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //\n\n\
             {body}\n\n// ************************************************************************* //\n"
        )
    }

    #[test]
    fn comments_headers_and_counts_read_as_the_whole_text_reader_read_them() {
        let directory = tempdir().unwrap();
        let path = directory.path().join("object");
        let points = |body: &str| object("vectorField", body);
        let cases = [
            points("2\n(\n(0 0 0)\n(1.5 -2e-3 3)\n)"),
            points("2\r\n(\r\n(0 0 0)\r\n(1.5\t-2e-3\x0b3)\x0c\r\n)"),
            points("1 ( (0 0/**/1 2) )"),
            points("1 ( (0 0 1/* 2 ) ) */ 2) )"),
            points("1 ( (0 0 1) ) /* unterminated"),
            points("1 ( (0 0 1) ) /* unterminated // x\n ;"),
            points("1 ( (0 0 1 /* unterminated ) )"),
            points("/* // */ 1 ( (0 0 0) )"),
            points("// x /* \n */ 1 ( (0 0 0) )"),
            points("// x /* \n */ 1 ( (0 0 0) )\n2 ((0 0 0) (1 1 1))"),
            points("1 ( (0 0 0) )/"),
            points("1 ( (0 0 0) )//*x*/"),
            points("1 ( (0 0 0) ) //**/ ;"),
            points("1 ( (0 0 0) ) /*/ x */ ;"),
            points("1 ( (0 0 0) ) /**/ ;;;"),
            points("1 ( (0 0 0) ) */"),
            points("1 ( (0 0 0) ) ; ; x"),
            points("2 ( (0 0 0) )"),
            points("1 ( (0 0 0) (1 1 1) )"),
            points("1 ( (0 0 inf) )"),
            points("1 ( (0 0 1e999) )"),
            points("1 ( (0 0 +1.5) )"),
            points("1 ( (0 0 0x1) )"),
            points("+1 ( (0 0 0) )"),
            points("-1 ( (0 0 0) )"),
            points(""),
            points("/* only a comment */"),
            points("1 ( (0 0 0) ) // café"),
            "FoamFile { format ascii; } 1 ( (0 0 0) )".to_string(),
            "FoamFile{format ascii;}1((0 0 0))".to_string(),
            "/* FoamFile { format ascii; } */ 1 ( (0 0 0) )".to_string(),
            "// FoamFile { format ascii; }\n1 ( (0 0 0) )".to_string(),
            "FoamFile { format binary; } 1 ( (0 0 0) )".to_string(),
            "FoamFile { format ascii; { } 1 ( (0 0 0) )".to_string(),
            "FoamFile format ascii; 1 ( (0 0 0) )".to_string(),
            "format binary; FoamFile { format ascii; } 1 ( (0 0 0) )".to_string(),
            "FoamFoamFile { format ascii; } 1 ( (0 0 0) )".to_string(),
            "FoamFile { fo/**/rmat ascii; } 1 ( (0 0 0) )".to_string(),
            "FoamFile { format ascii; }".to_string(),
            "FoamFile { format ascii; } ;".to_string(),
            "1 ( (0 0 0) )".to_string(),
            String::new(),
        ];
        for case in &cases {
            assert_same_outcome(Kind::Points, &path, case.as_bytes());
        }
        let label = |body: &str| object("labelList", body);
        for case in [
            label("3 ( 0 1 2 )"),
            label("3 ( 0 1 )"),
            label("3 ( 0 1 2 3 )"),
            label("1 ( 18446744073709551616 )"),
            label("1 ( 4294967296 )"),
            label("99999999999999999999 ( 0 )"),
            label("2 ( 0 1 ) ;"),
        ] {
            assert_same_outcome(Kind::Labels, &path, case.as_bytes());
        }
        let faces = |body: &str| object("faceList", body);
        for case in [
            faces("2 ( 4(0 1 2 3) 3(1 2 4) )"),
            faces("2 ( 4(0 1 2 3) 4(4 5 6 7) )"),
            faces("2 ( 4(0 1 2 3) 2(4 5) )"),
            faces("2 ( 4(0 1 2 3) 5(4 5) )"),
            faces("1 ( 1000000(0 1 2) )"),
            faces("1 ( 4(0 1 2 4294967296) )"),
            faces("1 ( 4(0 1 2) 3 )"),
            faces("0 ( )"),
        ] {
            assert_same_outcome(Kind::Faces, &path, case.as_bytes());
        }
        let zones = |body: &str| object("regIOobject", body);
        for case in [
            zones("1 ( z { type cellZone; cellLabels List<label> 3(0 1 2); } )"),
            zones("1 ( z { } )"),
            zones("1 ( z { cellLabels List<label> 3(0 1 2); cellLabels List<label> 1(5); } )"),
            zones("1 ( z { cellLabels List<scalar> 1(0.5); } )"),
            zones("1 ( z { cellLabels List<label> 2(0 x); } )"),
            zones("2 ( z { cellLabels List<label> 1(x); } y { cellLabels List<label> 1( ; } )"),
            zones("2 ( z { cellLabels List<label> 1(0); } z { cellLabels List<label> 1(1); } )"),
            zones(
                "1 ( z { inner { cellLabels List<label> 1(9); } cellLabels List<label> 1(2); } )",
            ),
            zones("1 ( z { other List<label> 2(x y); cellLabels List<label> 1(2); } )"),
            zones("1 ( z { cellLabels List<label> 9(0 1); } )"),
            zones("1 ( z { cellLabels 3(0 1 2); } )"),
            zones("1 ( ( { cellLabels List<label> 1(0); } )"),
        ] {
            assert_same_outcome(Kind::CellZones, &path, case.as_bytes());
        }
        for case in [
            zones("1 ( f { faceLabels List<label> 2(0 1); flipMap List<bool> 2(0 true); } )"),
            zones("1 ( f { faceLabels List<label> 2(0 1); flipMap List<bool> 2(0 yes); } )"),
            zones("1 ( f { faceLabels List<label> 2(0 x); flipMap List<bool> 2(0 yes); } )"),
            zones("1 ( f { faceLabels List<label> 2(0 1); } )"),
            zones("1 ( f { flipMap List<bool> 1(1); } )"),
        ] {
            assert_same_outcome(Kind::FaceZones, &path, case.as_bytes());
        }
        let field = |body: &str| object("volScalarField", body);
        for case in [
            field(
                "dimensions [0 0 0 0 0 0 0];\ninternalField nonuniform List<scalar> 2(1 2.5);\nboundaryField { }",
            ),
            field("internalField nonuniform List<scalar> 3(1 2.5);"),
            field("internalField nonuniform List<label> 1(1);"),
            field("internalField uniform 0;"),
            field("dimensions [0 0 0 0 0 0 0];"),
            field("internalField nonuniform List<scalar> 1(nan);"),
        ] {
            assert_same_outcome(Kind::ScalarField, &path, case.as_bytes());
        }
    }

    /// xorshift64*: a fixed stream of cases, the same on every run.
    struct Random(u64);

    impl Random {
        fn next(&mut self) -> u64 {
            self.0 ^= self.0 >> 12;
            self.0 ^= self.0 << 25;
            self.0 ^= self.0 >> 27;
            self.0.wrapping_mul(0x2545_f491_4f6c_dd1d)
        }

        fn below(&mut self, count: usize) -> usize {
            (self.next() % count as u64) as usize
        }

        fn pick<'a>(&mut self, items: &[&'a str]) -> &'a str {
            items[self.below(items.len())]
        }
    }

    fn number(random: &mut Random) -> String {
        match random.below(6) {
            0 => format!("{}", random.below(10)),
            1 => format!("{}", random.next() as i64 as f64 / 1e15),
            2 => format!("{:e}", random.next() as f64 / 7e17),
            3 => format!("-{}.{}", random.below(100), random.below(1000)),
            4 => format!("{}", (random.next() % 1_000_000) as f64 * 1e-9),
            _ => format!("{:.17}", random.next() as f64 / u64::MAX as f64),
        }
    }

    fn valid_body(kind: Kind, random: &mut Random) -> String {
        let count = random.below(5);
        let label = |random: &mut Random| random.below(40).to_string();
        match kind {
            Kind::Points => format!(
                "{count}\n(\n{})",
                (0..count)
                    .map(|_| format!(
                        "({} {} {})\n",
                        number(random),
                        number(random),
                        number(random)
                    ))
                    .collect::<String>()
            ),
            Kind::Faces => format!(
                "{count}\n(\n{})",
                (0..count)
                    .map(|_| {
                        let vertices = 3 + random.below(3) * random.below(2);
                        let labels = (0..vertices).map(|_| label(random)).collect::<Vec<_>>();
                        format!("{vertices}({})\n", labels.join(" "))
                    })
                    .collect::<String>()
            ),
            Kind::Labels => format!(
                "{count}\n(\n{})",
                (0..count).map(|_| format!("{}\n", label(random))).collect::<String>()
            ),
            Kind::CellZones | Kind::FaceZones => format!(
                "{count}\n(\n{})",
                (0..count)
                    .map(|zone| {
                        let length = random.below(4);
                        let labels = (0..length).map(|_| label(random)).collect::<Vec<_>>();
                        let flips = (0..length)
                            .map(|_| random.pick(&["0", "1", "true", "false"]))
                            .collect::<Vec<_>>();
                        if matches!(kind, Kind::CellZones) {
                            format!(
                                "zone{zone}\n{{\n    type cellZone;\ncellLabels      List<label> {length}({});\n}}\n",
                                labels.join(" ")
                            )
                        } else {
                            format!(
                                "zone{zone}\n{{\n    type faceZone;\nfaceLabels      List<label> {length}({});\nflipMap         List<bool> {length}({});\n}}\n",
                                labels.join(" "),
                                flips.join(" ")
                            )
                        }
                    })
                    .collect::<String>()
            ),
            Kind::ScalarField => format!(
                "dimensions      [0 0 0 0 0 0 0];\n\ninternalField   nonuniform List<scalar> {count}({});\n\nboundaryField\n{{\n}}",
                (0..count).map(|_| number(random)).collect::<Vec<_>>().join(" ")
            ),
        }
    }

    const SNIPPETS: [&str; 40] = [
        "/*",
        "*/",
        "//",
        "/* c */",
        "// c\n",
        "\n",
        " ",
        "\t",
        "\r\n",
        "\x0b",
        "\x0c",
        "(",
        ")",
        "{",
        "}",
        ";",
        "0",
        "1",
        "-",
        "+",
        ".",
        "e",
        "nan",
        "inf",
        "x",
        "List<label>",
        "List<bool>",
        "List<scalar>",
        "FoamFile",
        "format binary;",
        "\u{e9}",
        "/",
        "*",
        "**/",
        "/**/",
        "//*",
        "*//",
        "4(",
        "internalField",
        "\u{1}",
    ];

    fn mutate(text: &mut Vec<u8>, random: &mut Random) {
        let position = |random: &mut Random, text: &Vec<u8>| random.below(text.len() + 1);
        match random.below(7) {
            5 | 6 => {
                let runs = (0..text.len())
                    .filter(|&at| {
                        text[at].is_ascii_digit() && (at == 0 || !text[at - 1].is_ascii_digit())
                    })
                    .collect::<Vec<_>>();
                if let Some(&at) = runs.get(random.below(runs.len().max(1))) {
                    let end = (at..text.len())
                        .find(|&end| !text[end].is_ascii_digit())
                        .unwrap_or(text.len());
                    let value = random.pick(&[
                        "inf",
                        "nan",
                        "1e999",
                        "-inf",
                        "2",
                        "1",
                        "0",
                        "99",
                        "-1",
                        "+3",
                        "4294967296",
                        "6",
                    ]);
                    text.splice(at..end, value.bytes());
                }
            }
            0 | 1 => {
                let at = position(random, text);
                let snippet = random.pick(&SNIPPETS);
                text.splice(at..at, snippet.bytes());
            }
            2 => {
                let at = position(random, text);
                let end = (at + 1 + random.below(5)).min(text.len());
                text.drain(at.min(end)..end);
            }
            3 => {
                let at = position(random, text);
                text.truncate(at);
            }
            _ => {
                let at = position(random, text);
                let end = (at + 1 + random.below(12)).min(text.len());
                let copy = text[at.min(end)..end].to_vec();
                let to = position(random, text);
                text.splice(to..to, copy);
            }
        }
    }

    #[test]
    fn mutated_objects_of_every_kind_read_as_the_whole_text_reader_read_them() {
        let directory = tempdir().unwrap();
        let path = directory.path().join("object");
        let mut random = Random(0x0049_5eed_cafe_f00d);
        let mut reached = std::collections::BTreeSet::new();
        for kind in [
            Kind::Points,
            Kind::Faces,
            Kind::Labels,
            Kind::CellZones,
            Kind::FaceZones,
            Kind::ScalarField,
        ] {
            for case in 0..300 {
                let body = valid_body(kind, &mut random);
                let mut text = object("test", &body).into_bytes();
                for _ in 0..(case % 4) {
                    mutate(&mut text, &mut random);
                }
                let outcome = assert_same_outcome(kind, &path, &text);
                let kind_of = outcome.rsplit(": ").next().unwrap_or_default();
                reached.insert(if outcome.starts_with("ok") {
                    "ok".to_string()
                } else {
                    kind_of
                        .split(['"', '0', '1', '2', '3', '4', '5', '6', '7', '8', '9'])
                        .next()
                        .unwrap_or_default()
                        .trim()
                        .to_string()
                });
            }
        }
        for expected in [
            "ok",
            "OpenFOAM objects must be ASCII",
            "missing FoamFile header",
            "FoamFile format must be ascii",
            "unterminated FoamFile header",
            "empty OpenFOAM object",
            "unexpected end of object",
            "unexpected trailing token",
            "expected",
            "invalid label",
            "invalid scalar",
            "non-finite scalar",
            "declared point count exceeds the remaining object",
            "declared face count exceeds the remaining object",
            "declared face vertex count exceeds the remaining object",
            "declared label count exceeds the remaining object",
            "declared zone count exceeds the remaining object",
            "declared zone list length exceeds the remaining object",
            "declared scalar-field count exceeds the remaining object",
            "face declares",
        ] {
            assert!(
                reached.contains(expected),
                "no case reached {expected:?}: {reached:?}"
            );
        }
    }
}

/// Evidence over meshes on disk: the reader, the semantic hash and a self-`diff` against their
/// references on every polyMesh directory listed (one per line) in the file named by
/// `OPENGRID_PROOF_MESHES`. The whole-text reader and the reference `diff` need several times the
/// memory, so they run only up to `OPENGRID_PROOF_REFERENCE_CELLS` cells (default 3 million) and
/// `OPENGRID_PROOF_DIFF_CELLS` cells (default 1.2 million).
#[cfg(test)]
mod proof_tests {
    use super::*;
    use crate::diff::{diff_poly_meshes, poly_mesh_semantic_sha256};
    use crate::{diff_reference, poly_mesh_reference};

    fn limit(name: &str, default: usize) -> usize {
        std::env::var(name).map_or(default, |value| value.parse().expect("a cell count"))
    }

    #[test]
    #[ignore = "evidence over meshes on disk (OPENGRID_PROOF_MESHES)"]
    fn the_reader_hash_and_diff_equal_their_references_on_the_listed_meshes() {
        let list = std::env::var("OPENGRID_PROOF_MESHES").expect("OPENGRID_PROOF_MESHES");
        let reference_cells = limit("OPENGRID_PROOF_REFERENCE_CELLS", 3_000_000);
        let diff_cells = limit("OPENGRID_PROOF_DIFF_CELLS", 1_200_000);
        for root in fs::read_to_string(list).unwrap().lines().map(Path::new) {
            let mesh = read_poly_mesh(root).unwrap();
            let zones = read_face_zones(root, &mesh).unwrap();
            let cells = mesh.cell_count();
            let mut checked = vec!["semantic_hash"];
            if cells <= reference_cells {
                let expected = poly_mesh_reference::read_poly_mesh(root).unwrap();
                let points = |mesh: &PolyMesh| {
                    mesh.points
                        .iter()
                        .map(|point| [point.x.to_bits(), point.y.to_bits(), point.z.to_bits()])
                        .collect::<Vec<_>>()
                };
                assert_eq!(points(&mesh), points(&expected));
                assert_eq!(mesh.connectivity, expected.connectivity);
                assert_eq!(
                    format!("{:?}", mesh.patches),
                    format!("{:?}", expected.patches)
                );
                assert_eq!(mesh.cell_zones, expected.cell_zones);
                assert_eq!(mesh.file_sha256, expected.file_sha256);
                assert_eq!(mesh.poly_mesh_sha256, expected.poly_mesh_sha256);
                assert_eq!(
                    zones,
                    poly_mesh_reference::read_face_zones(root, &expected).unwrap()
                );
                checked.push("reader");
            }
            let semantic = poly_mesh_semantic_sha256(&mesh, &zones);
            assert_eq!(
                semantic,
                diff_reference::poly_mesh_semantic_sha256(&mesh, &zones)
            );
            if cells <= diff_cells {
                let lean = diff_poly_meshes(&mesh, &zones, &mesh, &zones, 1e-12);
                let expected =
                    diff_reference::diff_poly_meshes(&mesh, &zones, &mesh, &zones, 1e-12);
                assert_eq!(
                    serde_json::to_string(&lean).unwrap(),
                    serde_json::to_string(&expected).unwrap()
                );
                checked.push("self_diff");
            }
            println!(
                "PROOF {} cells={cells} faces={} connectivity={} semantic={semantic} poly_mesh_sha256={} checked={}",
                root.display(),
                mesh.face_count(),
                if mesh.connectivity.is_narrow() {
                    "narrow"
                } else {
                    "wide"
                },
                mesh.poly_mesh_sha256,
                checked.join("+"),
            );
        }
    }
}
