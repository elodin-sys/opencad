//! The whole-text polyMesh reader as it stood before the streaming reader (order 049): every
//! object read whole, its comments stripped by two regexes, one `String` per token. It is the
//! reference the streaming reader must equal value for value and error for error.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;

use opengrid_geom::Point3;
use regex::Regex;
use sha2::{Digest, Sha256};

use crate::output::file_sha256;
use crate::poly_mesh::{
    BoundaryPatch, FACE_ZONES_FILE, FaceZone, FaceZones, POLY_MESH_FILES, PolyMesh, PolyMeshError,
};
use crate::topology::{Connectivity, FaceList, Topology};

fn read_text(path: &Path) -> Result<String, PolyMeshError> {
    let bytes = fs::read(path).map_err(|source| PolyMeshError::Read {
        path: path.to_path_buf(),
        source,
    })?;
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

fn parse_error(path: &Path, message: impl Into<String>) -> PolyMeshError {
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

fn tokens(path: &Path, text: &str) -> Result<Vec<String>, PolyMeshError> {
    let body = body_after_header(path, text)?;
    let mut result = Vec::new();
    let mut current = String::new();
    for character in body.chars() {
        if character.is_whitespace() {
            if !current.is_empty() {
                result.push(std::mem::take(&mut current));
            }
        } else if matches!(character, '(' | ')' | '{' | '}' | ';') {
            if !current.is_empty() {
                result.push(std::mem::take(&mut current));
            }
            result.push(character.to_string());
        } else {
            current.push(character);
        }
    }
    if !current.is_empty() {
        result.push(current);
    }
    if result.is_empty() {
        Err(parse_error(path, "empty OpenFOAM object"))
    } else {
        Ok(result)
    }
}

struct Cursor<'a> {
    path: &'a Path,
    values: Vec<String>,
    index: usize,
}

impl<'a> Cursor<'a> {
    fn new(path: &'a Path, text: &str) -> Result<Self, PolyMeshError> {
        Ok(Self {
            path,
            values: tokens(path, text)?,
            index: 0,
        })
    }

    fn next(&mut self) -> Result<&str, PolyMeshError> {
        let value = self
            .values
            .get(self.index)
            .ok_or_else(|| parse_error(self.path, "unexpected end of object"))?;
        self.index += 1;
        Ok(value)
    }

    fn peek(&self) -> Option<&str> {
        self.values.get(self.index).map(String::as_str)
    }

    fn expect(&mut self, expected: &str) -> Result<(), PolyMeshError> {
        let actual = self.next()?.to_string();
        if actual == expected {
            Ok(())
        } else {
            Err(parse_error(
                self.path,
                format!("expected {expected:?}, got {actual:?}"),
            ))
        }
    }

    fn usize(&mut self) -> Result<usize, PolyMeshError> {
        let value = self.next()?.to_string();
        value
            .parse()
            .map_err(|_| parse_error(self.path, format!("invalid label {value:?}")))
    }

    fn f64(&mut self) -> Result<f64, PolyMeshError> {
        let value = self.next()?.to_string();
        let parsed = value
            .parse()
            .map_err(|_| parse_error(self.path, format!("invalid scalar {value:?}")))?;
        if !f64::is_finite(parsed) {
            return Err(parse_error(
                self.path,
                format!("non-finite scalar {value:?}"),
            ));
        }
        Ok(parsed)
    }

    fn ensure_available(&self, minimum: usize, description: &str) -> Result<(), PolyMeshError> {
        if self.values.len().saturating_sub(self.index) < minimum {
            Err(parse_error(
                self.path,
                format!("declared {description} exceeds the remaining object"),
            ))
        } else {
            Ok(())
        }
    }

    fn finish(&mut self) -> Result<(), PolyMeshError> {
        while self
            .values
            .get(self.index)
            .is_some_and(|value| value == ";")
        {
            self.index += 1;
        }
        if let Some(value) = self.values.get(self.index) {
            Err(parse_error(
                self.path,
                format!("unexpected trailing token {value:?}"),
            ))
        } else {
            Ok(())
        }
    }
}

pub(crate) fn parse_points(path: &Path) -> Result<Vec<Point3>, PolyMeshError> {
    let text = strip_comments(&read_text(path)?);
    let mut cursor = Cursor::new(path, &text)?;
    let count = cursor.usize()?;
    cursor.ensure_available(count.saturating_mul(5).saturating_add(2), "point count")?;
    cursor.expect("(")?;
    let mut result = Vec::with_capacity(count);
    for _ in 0..count {
        cursor.expect("(")?;
        result.push(Point3::new(cursor.f64()?, cursor.f64()?, cursor.f64()?));
        cursor.expect(")")?;
    }
    cursor.expect(")")?;
    cursor.finish()?;
    Ok(result)
}

pub(crate) fn parse_faces(path: &Path) -> Result<FaceList<usize>, PolyMeshError> {
    let text = strip_comments(&read_text(path)?);
    let mut cursor = Cursor::new(path, &text)?;
    let count = cursor.usize()?;
    cursor.ensure_available(count.saturating_mul(6).saturating_add(2), "face count")?;
    cursor.expect("(")?;
    let mut starts = Vec::with_capacity(count + 1);
    let mut labels = Vec::with_capacity(4 * count);
    starts.push(0);
    for _ in 0..count {
        let vertices = cursor.usize()?;
        if vertices < 3 {
            return Err(parse_error(
                path,
                format!("face declares {vertices} vertices; at least three are required"),
            ));
        }
        cursor.ensure_available(vertices.saturating_add(2), "face vertex count")?;
        cursor.expect("(")?;
        for _ in 0..vertices {
            labels.push(cursor.usize()?);
        }
        cursor.expect(")")?;
        starts.push(labels.len());
    }
    cursor.expect(")")?;
    cursor.finish()?;
    Ok(FaceList::from_rows(starts, labels))
}

pub(crate) fn parse_labels(path: &Path) -> Result<Vec<usize>, PolyMeshError> {
    let text = strip_comments(&read_text(path)?);
    let mut cursor = Cursor::new(path, &text)?;
    let count = cursor.usize()?;
    cursor.ensure_available(count.saturating_add(2), "label count")?;
    cursor.expect("(")?;
    let mut result = Vec::with_capacity(count);
    for _ in 0..count {
        result.push(cursor.usize()?);
    }
    cursor.expect(")")?;
    cursor.finish()?;
    Ok(result)
}

fn scalar(text: &str, key: &str) -> Option<String> {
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

pub(crate) fn parse_boundary(path: &Path) -> Result<Vec<BoundaryPatch>, PolyMeshError> {
    let raw = strip_comments(&read_text(path)?);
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
    Ok(patches)
}

/// One zone dictionary: its `List<...>` entries by key, as (list type, raw values).
type ZoneLists = BTreeMap<String, (String, Vec<String>)>;

fn parse_zones(path: &Path) -> Result<Vec<(String, ZoneLists)>, PolyMeshError> {
    let text = strip_comments(&read_text(path)?);
    let mut cursor = Cursor::new(path, &text)?;
    let count = cursor.usize()?;
    cursor.ensure_available(count.saturating_mul(4).saturating_add(2), "zone count")?;
    cursor.expect("(")?;
    let mut result = Vec::with_capacity(count);
    let mut names = BTreeSet::new();
    for _ in 0..count {
        let name = cursor.next()?.to_string();
        cursor.expect("{")?;
        let mut lists = ZoneLists::new();
        let mut depth = 1_usize;
        while depth > 0 {
            let token = cursor.next()?.to_string();
            match token.as_str() {
                "{" => depth += 1,
                "}" => depth -= 1,
                key if depth == 1
                    && cursor.peek().is_some_and(|next| next.starts_with("List<")) =>
                {
                    let list_type = cursor.next()?.to_string();
                    let length = cursor.usize()?;
                    cursor.ensure_available(length.saturating_add(3), "zone list length")?;
                    cursor.expect("(")?;
                    let mut values = Vec::with_capacity(length);
                    for _ in 0..length {
                        values.push(cursor.next()?.to_string());
                    }
                    cursor.expect(")")?;
                    cursor.expect(";")?;
                    lists.insert(key.to_string(), (list_type, values));
                }
                _ => {}
            }
        }
        if !names.insert(name.clone()) {
            return Err(parse_error(path, format!("duplicate zone {name}")));
        }
        result.push((name, lists));
    }
    cursor.expect(")")?;
    cursor.finish()?;
    Ok(result)
}

fn zone_list<'a>(
    path: &Path,
    zone: &str,
    lists: &'a ZoneLists,
    key: &str,
    element: &str,
) -> Result<&'a [String], PolyMeshError> {
    let (list_type, values) = lists
        .get(key)
        .ok_or_else(|| parse_error(path, format!("zone {zone} has no {key}")))?;
    if !list_type.starts_with(&format!("List<{element}>")) {
        return Err(parse_error(
            path,
            format!("zone {zone} has unsupported {list_type}"),
        ));
    }
    Ok(values)
}

fn zone_labels(path: &Path, zone: &str, values: &[String]) -> Result<Vec<usize>, PolyMeshError> {
    values
        .iter()
        .map(|value| {
            value
                .parse()
                .map_err(|_| parse_error(path, format!("zone {zone} has invalid label {value:?}")))
        })
        .collect()
}

pub(crate) fn parse_cell_zones(path: &Path) -> Result<BTreeMap<String, Vec<usize>>, PolyMeshError> {
    parse_zones(path)?
        .into_iter()
        .map(|(name, lists)| {
            let values = zone_list(path, &name, &lists, "cellLabels", "label")?;
            Ok((name.clone(), zone_labels(path, &name, values)?))
        })
        .collect()
}

pub(crate) fn parse_face_zones(path: &Path) -> Result<FaceZones, PolyMeshError> {
    parse_zones(path)?
        .into_iter()
        .map(|(name, lists)| {
            let faces = zone_labels(
                path,
                &name,
                zone_list(path, &name, &lists, "faceLabels", "label")?,
            )?;
            let flip_map = zone_list(path, &name, &lists, "flipMap", "bool")?
                .iter()
                .map(|value| match value.as_str() {
                    "0" | "false" => Ok(false),
                    "1" | "true" => Ok(true),
                    other => Err(parse_error(
                        path,
                        format!("zone {name} has invalid flip flag {other:?}"),
                    )),
                })
                .collect::<Result<Vec<_>, _>>()?;
            Ok((name, FaceZone { faces, flip_map }))
        })
        .collect()
}

fn sha256(path: &Path) -> Result<String, PolyMeshError> {
    file_sha256(path)
        .map(|(sha256, _)| sha256)
        .map_err(|source| PolyMeshError::Read {
            path: path.to_path_buf(),
            source,
        })
}

/// The polyMesh objects present under `root`, in hash order: the six
/// required files, then `faceZones` when it exists.
pub(crate) fn poly_mesh_files(root: &Path) -> Vec<&'static str> {
    let mut names = POLY_MESH_FILES.to_vec();
    if root.join(FACE_ZONES_FILE).is_file() {
        names.push(FACE_ZONES_FILE);
    }
    names
}

pub(crate) fn aggregate_poly_mesh_sha256(root: &Path) -> Result<String, PolyMeshError> {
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
pub(crate) fn read_face_zones(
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

pub(crate) fn read_poly_mesh(root: impl AsRef<Path>) -> Result<PolyMesh, PolyMeshError> {
    let root = root.as_ref();
    let mut file_sha256 = BTreeMap::new();
    for name in poly_mesh_files(root) {
        file_sha256.insert(name.to_string(), sha256(&root.join(name))?);
    }
    let points = parse_points(&root.join("points"))?;
    let topology = Topology {
        faces: parse_faces(&root.join("faces"))?,
        owner: parse_labels(&root.join("owner"))?,
        neighbour: parse_labels(&root.join("neighbour"))?,
    };
    let mesh = PolyMesh {
        points: points.into(),
        connectivity: Connectivity::from_wide(topology),
        patches: parse_boundary(&root.join("boundary"))?,
        cell_zones: parse_cell_zones(&root.join("cellZones"))?.into(),
        file_sha256,
        poly_mesh_sha256: aggregate_poly_mesh_sha256(root)?,
    };
    mesh.validate()?;
    Ok(mesh)
}

pub(crate) fn parse_scalar_field(path: impl AsRef<Path>) -> Result<Vec<f64>, PolyMeshError> {
    let path = path.as_ref();
    let text = strip_comments(&read_text(path)?);
    let mut cursor = Cursor::new(path, &text)?;
    while cursor.index < cursor.values.len() && cursor.values[cursor.index] != "internalField" {
        cursor.index += 1;
    }
    cursor.expect("internalField")?;
    cursor.expect("nonuniform")?;
    let list_type = cursor.next()?.to_string();
    if !list_type.starts_with("List<scalar>") {
        return Err(parse_error(path, format!("unsupported field {list_type}")));
    }
    let count = cursor.usize()?;
    cursor.ensure_available(count.saturating_add(3), "scalar-field count")?;
    cursor.expect("(")?;
    let mut values = Vec::with_capacity(count);
    for _ in 0..count {
        values.push(cursor.f64()?);
    }
    cursor.expect(")")?;
    cursor.expect(";")?;
    Ok(values)
}
