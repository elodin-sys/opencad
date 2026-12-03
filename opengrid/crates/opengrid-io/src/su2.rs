//! SU2 native ASCII meshes (FR-17): single-zone and `NZONE`/`IZONE`
//! multizone files of quadrilaterals (VTK 9) or hexahedra (VTK 12), boundary
//! markers, and the dry-run configuration with its `MARKER_PERIODIC` lines.

use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::fs;
use std::io::Write;
use std::path::Path;

use opengrid_geom::Point3;
use opengrid_grid::SectionMesh;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use tracing::instrument;

use crate::hex::{CyclicTransform, HexMesh, PatchKind, valid_name};
use crate::output::{HashedFile, WriteRecord, file_name, record_streamed};
use crate::{ExportUnit, MeshIoError};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum Su2Element {
    Line([usize; 2]),
    Quadrilateral([usize; 4]),
    Hexahedron([usize; 8]),
}

impl Su2Element {
    pub fn vtk_type(&self) -> u8 {
        match self {
            Self::Line(_) => 3,
            Self::Quadrilateral(_) => 9,
            Self::Hexahedron(_) => 12,
        }
    }

    pub fn nodes(&self) -> &[usize] {
        match self {
            Self::Line(nodes) => nodes,
            Self::Quadrilateral(nodes) => nodes,
            Self::Hexahedron(nodes) => nodes,
        }
    }

    fn parse(values: &[usize]) -> Result<Self, MeshIoError> {
        let (kind, nodes) = values
            .split_first()
            .ok_or_else(|| MeshIoError::Su2("empty element line".to_string()))?;
        let take = |count: usize| -> Result<&[usize], MeshIoError> {
            nodes
                .get(..count)
                .ok_or_else(|| MeshIoError::Su2(format!("VTK type {kind} needs {count} nodes")))
        };
        Ok(match kind {
            3 => Self::Line(take(2)?.try_into().expect("two nodes")),
            9 => Self::Quadrilateral(take(4)?.try_into().expect("four nodes")),
            12 => Self::Hexahedron(take(8)?.try_into().expect("eight nodes")),
            other => return Err(MeshIoError::Su2(format!("unsupported VTK type {other}"))),
        })
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct Su2Marker {
    pub name: String,
    pub elements: Vec<Su2Element>,
}

/// One SU2 zone in metres; a 2-D zone ignores `z`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct Su2Zone {
    pub dimension: usize,
    pub points: Vec<Point3>,
    pub elements: Vec<Su2Element>,
    pub markers: Vec<Su2Marker>,
}

fn invalid(message: impl Into<String>) -> MeshIoError {
    MeshIoError::Su2(message.into())
}

/// A zone as the writer reads it, element by element, so a hexahedral mesh is written in place.
trait ZoneData {
    fn dimension(&self) -> usize;
    fn points(&self) -> &[Point3];
    fn element_count(&self) -> usize;
    fn element(&self, index: usize) -> Su2Element;
    fn marker_count(&self) -> usize;
    fn marker_name(&self, marker: usize) -> &str;
    fn marker_len(&self, marker: usize) -> usize;
    fn marker_element(&self, marker: usize, index: usize) -> Su2Element;
}

impl ZoneData for Su2Zone {
    fn dimension(&self) -> usize {
        self.dimension
    }

    fn points(&self) -> &[Point3] {
        &self.points
    }

    fn element_count(&self) -> usize {
        self.elements.len()
    }

    fn element(&self, index: usize) -> Su2Element {
        self.elements[index].clone()
    }

    fn marker_count(&self) -> usize {
        self.markers.len()
    }

    fn marker_name(&self, marker: usize) -> &str {
        &self.markers[marker].name
    }

    fn marker_len(&self, marker: usize) -> usize {
        self.markers[marker].elements.len()
    }

    fn marker_element(&self, marker: usize, index: usize) -> Su2Element {
        self.markers[marker].elements[index].clone()
    }
}

/// The 3-D zone of a hexahedral mesh read in place: its cells as VTK hexahedra and one marker per
/// patch, each patch quad (oriented out of its owner) written against the outward normal.
struct HexZone<'a> {
    mesh: &'a HexMesh,
    patches: &'a [Vec<(usize, [usize; 4])>],
}

impl ZoneData for HexZone<'_> {
    fn dimension(&self) -> usize {
        3
    }

    fn points(&self) -> &[Point3] {
        &self.mesh.points
    }

    fn element_count(&self) -> usize {
        self.mesh.cells.len()
    }

    fn element(&self, index: usize) -> Su2Element {
        Su2Element::Hexahedron(self.mesh.cells[index])
    }

    fn marker_count(&self) -> usize {
        self.mesh.patches.len().min(self.patches.len())
    }

    fn marker_name(&self, marker: usize) -> &str {
        &self.mesh.patches[marker].name
    }

    fn marker_len(&self, marker: usize) -> usize {
        self.patches[marker].len()
    }

    fn marker_element(&self, marker: usize, index: usize) -> Su2Element {
        let (_, [a, b, c, d]) = self.patches[marker][index];
        Su2Element::Quadrilateral([a, d, c, b])
    }
}

fn validate_zone(zone: &dyn ZoneData) -> Result<(), MeshIoError> {
    let (volume, surface) = match zone.dimension() {
        2 => (9, 3),
        3 => (12, 9),
        other => return Err(invalid(format!("NDIME must be 2 or 3, got {other}"))),
    };
    let points = zone.points();
    if points.iter().any(|point| !point.is_finite()) {
        return Err(invalid("point coordinates must be finite"));
    }
    let check = |element: Su2Element, expected: u8, role: &str| {
        if element.vtk_type() != expected {
            return Err(invalid(format!(
                "{role} element has VTK type {}, expected {expected}",
                element.vtk_type()
            )));
        }
        if element.nodes().iter().any(|node| *node >= points.len()) {
            return Err(invalid(format!(
                "{role} element references a missing point"
            )));
        }
        Ok(())
    };
    for index in 0..zone.element_count() {
        check(zone.element(index), volume, "volume")?;
    }
    let mut names = std::collections::BTreeSet::new();
    for marker in 0..zone.marker_count() {
        let name = zone.marker_name(marker);
        if !valid_name(name) || !names.insert(name) {
            return Err(invalid(format!("invalid or duplicate marker {name:?}")));
        }
        for index in 0..zone.marker_len(marker) {
            check(zone.marker_element(marker, index), surface, name)?;
        }
    }
    Ok(())
}

impl Su2Zone {
    pub fn validate(&self) -> Result<(), MeshIoError> {
        validate_zone(self)
    }

    /// The 2-D section zone: quads in order and the five section markers,
    /// periodic edges ordered streamwise.
    pub fn from_section(section: &SectionMesh) -> Result<Self, MeshIoError> {
        let mut markers = Vec::new();
        for name in ["inlet", "outlet", "blade", "periodic1", "periodic2"] {
            let mut edges = section
                .boundaries
                .get(name)
                .ok_or_else(|| MeshIoError::Invalid(format!("section has no {name} boundary")))?
                .clone();
            if name.starts_with("periodic") {
                edges.sort_by(|left, right| {
                    let midpoint = |edge: &[usize; 2]| {
                        0.5 * (section.points[edge[0]][0] + section.points[edge[1]][0])
                    };
                    midpoint(left).total_cmp(&midpoint(right))
                });
            }
            markers.push(Su2Marker {
                name: name.to_string(),
                elements: edges.into_iter().map(Su2Element::Line).collect(),
            });
        }
        Ok(Self {
            dimension: 2,
            points: section
                .points
                .iter()
                .map(|point| Point3::new(point[0], point[1], 0.0))
                .collect(),
            elements: section
                .quads
                .iter()
                .copied()
                .map(Su2Element::Quadrilateral)
                .collect(),
            markers,
        })
    }

    /// The 3-D zone of a hexahedral mesh: VTK hexahedra and one marker per
    /// patch. SU2 orients a boundary quad against the outward normal (it
    /// re-orients every outward-ordered quad), so markers are written in that
    /// order.
    pub fn from_hex(mesh: &HexMesh) -> Result<Self, MeshIoError> {
        let patches = mesh.faces()?;
        let zone = HexZone {
            mesh,
            patches: &patches,
        };
        Ok(Self {
            dimension: 3,
            points: mesh.points.to_vec(),
            elements: (0..zone.element_count())
                .map(|index| zone.element(index))
                .collect(),
            markers: (0..zone.marker_count())
                .map(|marker| Su2Marker {
                    name: zone.marker_name(marker).to_string(),
                    elements: (0..zone.marker_len(marker))
                        .map(|index| zone.marker_element(marker, index))
                        .collect(),
                })
                .collect(),
        })
    }
}

/// One `MARKER_PERIODIC` entry: the rotation about `centre_m` by
/// `angles_deg` (about x, then y, then z) followed by `translation_m` carries
/// `marker` onto `donor`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct Su2Periodic {
    pub marker: String,
    pub donor: String,
    pub centre_m: Point3,
    pub angles_deg: Point3,
    pub translation_m: Point3,
}

impl Su2Periodic {
    /// The SU2 entry of an ordered cyclic pair. SU2 composes its rotation as
    /// x, then y, then z, so a rotational pair must turn about a coordinate
    /// axis.
    pub fn from_cyclic(
        marker: &str,
        donor: &str,
        transform: &CyclicTransform,
    ) -> Result<Self, MeshIoError> {
        let (centre_m, angles_deg, translation_m) = match *transform {
            CyclicTransform::Translational { separation_m } => {
                (Point3::ZERO, Point3::ZERO, separation_m)
            }
            CyclicTransform::Rotational {
                axis,
                centre_m,
                angle_rad,
            } => {
                let axis = axis / axis.norm();
                let components = [axis.x, axis.y, axis.z];
                let Some(principal) = components
                    .iter()
                    .position(|component| (component.abs() - 1.0).abs() <= 1e-12)
                else {
                    return Err(MeshIoError::Invalid(format!(
                        "SU2 periodicity {marker}/{donor} needs a rotation about a coordinate axis"
                    )));
                };
                let mut angles = [0.0; 3];
                angles[principal] = components[principal].signum() * angle_rad.to_degrees();
                (
                    centre_m,
                    Point3::new(angles[0], angles[1], angles[2]),
                    Point3::ZERO,
                )
            }
        };
        Ok(Self {
            marker: marker.to_string(),
            donor: donor.to_string(),
            centre_m,
            angles_deg,
            translation_m,
        })
    }
}

/// Every ordered cyclic pair of a hexahedral mesh, owner half first.
pub fn su2_periodic_pairs(mesh: &HexMesh) -> Result<Vec<Su2Periodic>, MeshIoError> {
    let positions = mesh
        .patches
        .iter()
        .enumerate()
        .map(|(index, patch)| (patch.name.as_str(), index))
        .collect::<BTreeMap<_, _>>();
    mesh.patches
        .iter()
        .enumerate()
        .filter_map(|(index, patch)| match &patch.kind {
            PatchKind::Cyclic {
                neighbour,
                transform,
                ..
            } if positions
                .get(neighbour.as_str())
                .is_some_and(|other| *other > index) =>
            {
                Some(Su2Periodic::from_cyclic(&patch.name, neighbour, transform))
            }
            _ => None,
        })
        .collect()
}

/// SU2's number text: an exact zero as `0.0`, everything else round-trip.
fn number(value: f64) -> String {
    if value == 0.0 {
        "0.0".to_string()
    } else {
        format!("{value:.17e}")
    }
}

/// The `ITER= 0` Euler configuration that makes `SU2_CFD` read and
/// preprocess a mesh (dry run): orientation checks, markers and the periodic
/// point matching. It integrates explicitly, so no implicit Jacobian is
/// allocated (alone it exceeds an 8 GiB container at about 1.8 M points). `zone_configs` turns it into the master file of a
/// multizone run whose zones are joined by `interfaces`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct Su2DryRunConfig {
    pub mesh_filename: String,
    pub euler_walls: Vec<String>,
    pub far_field: Vec<String>,
    pub periodic: Vec<Su2Periodic>,
    #[serde(default)]
    pub zone_configs: Vec<String>,
    /// Marker pairs coupled between zones (`MARKER_ZONE_INTERFACE`).
    #[serde(default)]
    pub interfaces: Vec<[String; 2]>,
}

impl Su2DryRunConfig {
    pub fn render(&self, unit: ExportUnit) -> String {
        let scale = unit.scale_from_metres();
        let list = |values: &[String]| values.join(", ");
        let mut text = String::new();
        if !self.zone_configs.is_empty() {
            text.push_str(&format!(
                "MULTIZONE= YES\nCONFIG_LIST= ( {} )\n",
                list(&self.zone_configs)
            ));
        }
        text.push_str(&format!(
            "SOLVER= EULER\nMATH_PROBLEM= DIRECT\nMESH_FILENAME= {}\nMESH_FORMAT= SU2\n\
             RESTART_SOL= NO\nMACH_NUMBER= 0.2\nAOA= 0.0\nFREESTREAM_PRESSURE= 101325.0\n\
             FREESTREAM_TEMPERATURE= 300.0\nCONV_NUM_METHOD_FLOW= ROE\n\
             TIME_DISCRE_FLOW= EULER_EXPLICIT\n",
            self.mesh_filename
        ));
        if !self.euler_walls.is_empty() {
            text.push_str(&format!("MARKER_EULER= ( {} )\n", list(&self.euler_walls)));
        }
        if !self.far_field.is_empty() {
            text.push_str(&format!("MARKER_FAR= ( {} )\n", list(&self.far_field)));
        }
        if !self.periodic.is_empty() {
            let entries = self
                .periodic
                .iter()
                .map(|pair| {
                    let centre = pair.centre_m * scale;
                    let translation = pair.translation_m * scale;
                    [
                        pair.marker.clone(),
                        pair.donor.clone(),
                        number(centre.x),
                        number(centre.y),
                        number(centre.z),
                        number(pair.angles_deg.x),
                        number(pair.angles_deg.y),
                        number(pair.angles_deg.z),
                        number(translation.x),
                        number(translation.y),
                        number(translation.z),
                    ]
                    .join(", ")
                })
                .collect::<Vec<_>>();
            text.push_str(&format!("MARKER_PERIODIC= ( {} )\n", entries.join(", ")));
        }
        if !self.interfaces.is_empty() {
            let pairs = self
                .interfaces
                .iter()
                .flatten()
                .cloned()
                .collect::<Vec<_>>();
            text.push_str(&format!(
                "MARKER_ZONE_INTERFACE= ( {0} )\nMARKER_FLUID_INTERFACE= ( {0} )\n\
                 KIND_INTERPOLATION= NEAREST_NEIGHBOR\n",
                list(&pairs)
            ));
        }
        if self.zone_configs.is_empty() {
            text.push_str("ITER= 0\n");
        } else {
            text.push_str("OUTER_ITER= 0\n");
        }
        text.push_str("OUTPUT_FILES= ( RESTART_ASCII )\n");
        text
    }
}

fn render_element(element: &Su2Element, line: &mut String) {
    let unreachable = "writing to a String cannot fail";
    write!(line, "{}", element.vtk_type()).expect(unreachable);
    for node in element.nodes() {
        write!(line, " {node}").expect(unreachable);
    }
}

/// Each line is formatted into `line` and written whole.
fn render_zone(zone: &dyn ZoneData, unit: ExportUnit, out: &mut impl Write) -> std::io::Result<()> {
    let unreachable = "writing to a String cannot fail";
    let scale = unit.scale_from_metres();
    let dimension = zone.dimension();
    let mut line = String::with_capacity(128);
    let mut emit = |line: &mut String| {
        let written = out.write_all(line.as_bytes());
        line.clear();
        written
    };
    writeln!(line, "NDIME= {dimension}").expect(unreachable);
    writeln!(line, "NELEM= {}", zone.element_count()).expect(unreachable);
    emit(&mut line)?;
    for index in 0..zone.element_count() {
        render_element(&zone.element(index), &mut line);
        writeln!(line, " {index}").expect(unreachable);
        emit(&mut line)?;
    }
    writeln!(line, "NPOIN= {}", zone.points().len()).expect(unreachable);
    emit(&mut line)?;
    for (index, point) in zone.points().iter().enumerate() {
        let point = *point * scale;
        if dimension == 2 {
            writeln!(line, "{:.17e} {:.17e} {index}", point.x, point.y).expect(unreachable);
        } else {
            writeln!(
                line,
                "{:.17e} {:.17e} {:.17e} {index}",
                point.x, point.y, point.z
            )
            .expect(unreachable);
        }
        emit(&mut line)?;
    }
    writeln!(line, "NMARK= {}", zone.marker_count()).expect(unreachable);
    emit(&mut line)?;
    for marker in 0..zone.marker_count() {
        writeln!(
            line,
            "MARKER_TAG= {}\nMARKER_ELEMS= {}",
            zone.marker_name(marker),
            zone.marker_len(marker)
        )
        .expect(unreachable);
        emit(&mut line)?;
        for index in 0..zone.marker_len(marker) {
            render_element(&zone.marker_element(marker, index), &mut line);
            line.push('\n');
            emit(&mut line)?;
        }
    }
    Ok(())
}

/// Write one zone, or a `NZONE`/`IZONE` multizone file, with its dry-run
/// configuration beside it (and the zone configurations of a multizone run).
#[instrument(level = "info", skip_all, fields(stage = "write_su2"))]
pub fn write_su2(
    zones: &[Su2Zone],
    config: &Su2DryRunConfig,
    mesh_path: impl AsRef<Path>,
    config_path: impl AsRef<Path>,
    unit: ExportUnit,
) -> Result<WriteRecord, MeshIoError> {
    let zones = zones
        .iter()
        .map(|zone| zone as &dyn ZoneData)
        .collect::<Vec<_>>();
    write_zones(
        &zones,
        config,
        mesh_path.as_ref(),
        config_path.as_ref(),
        unit,
    )
}

/// [`write_su2`] of the single 3-D zone of a hexahedral mesh, read in place; `patches` are its
/// faces oriented out of their owners ([`crate::poly_patch_faces`] of its poly view).
pub fn write_hex_su2(
    mesh: &HexMesh,
    patches: &[Vec<(usize, [usize; 4])>],
    config: &Su2DryRunConfig,
    mesh_path: impl AsRef<Path>,
    config_path: impl AsRef<Path>,
    unit: ExportUnit,
) -> Result<WriteRecord, MeshIoError> {
    write_zones(
        &[&HexZone { mesh, patches }],
        config,
        mesh_path.as_ref(),
        config_path.as_ref(),
        unit,
    )
}

/// An SU2 mesh written zone by zone (`NZONE`, then one `IZONE` block per zone, or one plain zone),
/// so a machine holds one zone in memory at a time; [`Su2ZoneStream::finish`] closes it and writes
/// the configurations beside it.
pub struct Su2ZoneStream {
    file: HashedFile,
    path: std::path::PathBuf,
    zones: usize,
    written: usize,
    unit: ExportUnit,
}

impl Su2ZoneStream {
    pub fn create(
        mesh_path: impl AsRef<Path>,
        zones: usize,
        unit: ExportUnit,
    ) -> Result<Self, MeshIoError> {
        if zones == 0 {
            return Err(invalid("an SU2 mesh needs at least one zone"));
        }
        let path = mesh_path.as_ref().to_path_buf();
        let mut file = HashedFile::create(&path)?;
        if zones > 1 {
            writeln!(file, "NZONE= {zones}").map_err(|source| file.error(source))?;
        }
        Ok(Self {
            file,
            path,
            zones,
            written: 0,
            unit,
        })
    }

    /// Append the next zone, a hexahedral mesh read in place; `patches` are its faces oriented out
    /// of their owners ([`crate::poly_patch_faces`] of its poly view).
    pub fn push_hex(
        &mut self,
        mesh: &HexMesh,
        patches: &[Vec<(usize, [usize; 4])>],
    ) -> Result<(), MeshIoError> {
        if self.written == self.zones {
            return Err(invalid(format!("the mesh has only {} zones", self.zones)));
        }
        let zone = HexZone { mesh, patches };
        validate_zone(&zone)?;
        let rendered = (|| -> std::io::Result<()> {
            if self.zones > 1 {
                writeln!(self.file, "IZONE= {}", self.written + 1)?;
            }
            render_zone(&zone, self.unit, &mut self.file)
        })();
        rendered.map_err(|source| self.file.error(source))?;
        self.written += 1;
        Ok(())
    }

    /// Close the mesh after its last zone and write each `(file name, text)` configuration beside
    /// it; the record of every file.
    pub fn finish(self, configs: &[(String, String)]) -> Result<WriteRecord, MeshIoError> {
        if self.written != self.zones {
            return Err(invalid(format!(
                "{} of {} zones written",
                self.written, self.zones
            )));
        }
        let mut hashed = BTreeMap::new();
        hashed.insert(file_name(&self.path)?, self.file.finish()?);
        let directory = self.path.parent().unwrap_or_else(|| Path::new("."));
        for (name, text) in configs {
            let path = directory.join(name);
            let mut file = HashedFile::create(&path)?;
            file.write_all(text.as_bytes())
                .map_err(|source| file.error(source))?;
            hashed.insert(name.clone(), file.finish()?);
        }
        Ok(record_streamed("su2-ascii-8.5", self.unit, hashed))
    }
}

/// Every zone is validated before the mesh file is created; the files are streamed and hashed as
/// they are written.
fn write_zones(
    zones: &[&dyn ZoneData],
    config: &Su2DryRunConfig,
    mesh_path: &Path,
    config_path: &Path,
    unit: ExportUnit,
) -> Result<WriteRecord, MeshIoError> {
    if zones.is_empty() {
        return Err(invalid("an SU2 mesh needs at least one zone"));
    }
    if config.mesh_filename != file_name(mesh_path)? {
        return Err(invalid(format!(
            "configuration names mesh {}, writing {}",
            config.mesh_filename,
            mesh_path.display()
        )));
    }
    if (zones.len() > 1) != !config.zone_configs.is_empty()
        || (zones.len() > 1 && zones.len() != config.zone_configs.len())
    {
        return Err(invalid(format!(
            "{} zones need {} zone configurations, got {}",
            zones.len(),
            if zones.len() > 1 { zones.len() } else { 0 },
            config.zone_configs.len()
        )));
    }
    for zone in zones {
        validate_zone(*zone)?;
    }
    let mut hashed = BTreeMap::new();
    let mut file = HashedFile::create(mesh_path)?;
    let rendered = (|| -> std::io::Result<()> {
        if zones.len() > 1 {
            writeln!(file, "NZONE= {}", zones.len())?;
        }
        for (index, zone) in zones.iter().enumerate() {
            if zones.len() > 1 {
                writeln!(file, "IZONE= {}", index + 1)?;
            }
            render_zone(*zone, unit, &mut file)?;
        }
        Ok(())
    })();
    rendered.map_err(|source| file.error(source))?;
    hashed.insert(file_name(mesh_path)?, file.finish()?);
    let mut small = |name: String, path: &Path, text: &str| -> Result<(), MeshIoError> {
        let mut file = HashedFile::create(path)?;
        file.write_all(text.as_bytes())
            .map_err(|source| file.error(source))?;
        hashed.insert(name, file.finish()?);
        Ok(())
    };
    small(file_name(config_path)?, config_path, &config.render(unit))?;
    let directory = config_path.parent().unwrap_or_else(|| Path::new("."));
    for name in &config.zone_configs {
        small(name.clone(), &directory.join(name), "GRID_MOVEMENT= NONE\n")?;
    }
    Ok(record_streamed("su2-ascii-8.5", unit, hashed))
}

/// Every zone of an SU2 ASCII mesh, coordinates divided back to metres.
pub fn read_su2(path: impl AsRef<Path>, unit: ExportUnit) -> Result<Vec<Su2Zone>, MeshIoError> {
    let path = path.as_ref();
    let text = fs::read_to_string(path).map_err(|source| MeshIoError::Read {
        path: path.to_path_buf(),
        source,
    })?;
    let mut lines = text
        .lines()
        .filter(|line| !line.trim().is_empty())
        .peekable();
    let keyed = |line: &str, key: &str| -> Option<String> {
        line.split_once('=')
            .filter(|(name, _)| name.trim() == key)
            .map(|(_, value)| value.trim().to_string())
    };
    let count = |line: Option<&str>, key: &str| -> Result<usize, MeshIoError> {
        line.and_then(|line| keyed(line, key))
            .and_then(|value| value.parse().ok())
            .ok_or_else(|| invalid(format!("missing {key}")))
    };
    let labels = |line: &str| -> Result<Vec<usize>, MeshIoError> {
        line.split_whitespace()
            .map(|value| {
                value
                    .parse()
                    .map_err(|_| invalid(format!("invalid label {value:?}")))
            })
            .collect()
    };
    let zone_count = match lines.peek().and_then(|line| keyed(line, "NZONE")) {
        Some(value) => {
            lines.next();
            value
                .parse()
                .map_err(|_| invalid(format!("invalid NZONE {value:?}")))?
        }
        None => 1,
    };
    let scale = unit.scale_from_metres();
    let mut zones = Vec::with_capacity(zone_count);
    for zone_index in 0..zone_count {
        if zone_count > 1 && count(lines.next(), "IZONE")? != zone_index + 1 {
            return Err(invalid(format!("zone {} is out of order", zone_index + 1)));
        }
        let dimension = count(lines.next(), "NDIME")?;
        let element_count = count(lines.next(), "NELEM")?;
        let mut elements = Vec::with_capacity(element_count);
        for _ in 0..element_count {
            let values = labels(lines.next().ok_or_else(|| invalid("truncated NELEM"))?)?;
            elements.push(Su2Element::parse(
                &values[..values.len().saturating_sub(1)],
            )?);
        }
        let point_count = count(lines.next(), "NPOIN")?;
        let mut points = Vec::with_capacity(point_count);
        for _ in 0..point_count {
            let line = lines.next().ok_or_else(|| invalid("truncated NPOIN"))?;
            let values = line
                .split_whitespace()
                .take(dimension)
                .map(|value| {
                    value
                        .parse::<f64>()
                        .map_err(|_| invalid(format!("invalid coordinate {value:?}")))
                })
                .collect::<Result<Vec<_>, _>>()?;
            if values.len() != dimension {
                return Err(invalid("point line has too few coordinates"));
            }
            points.push(
                Point3::new(
                    values[0],
                    values[1],
                    if dimension == 3 { values[2] } else { 0.0 },
                ) / scale,
            );
        }
        let marker_count = count(lines.next(), "NMARK")?;
        let mut markers = Vec::with_capacity(marker_count);
        for _ in 0..marker_count {
            let name = lines
                .next()
                .and_then(|line| keyed(line, "MARKER_TAG"))
                .ok_or_else(|| invalid("missing MARKER_TAG"))?;
            let elements_count = count(lines.next(), "MARKER_ELEMS")?;
            let mut marker_elements = Vec::with_capacity(elements_count);
            for _ in 0..elements_count {
                let values = labels(lines.next().ok_or_else(|| invalid("truncated marker"))?)?;
                marker_elements.push(Su2Element::parse(&values)?);
            }
            markers.push(Su2Marker {
                name,
                elements: marker_elements,
            });
        }
        let zone = Su2Zone {
            dimension,
            points,
            elements,
            markers,
        };
        zone.validate()?;
        zones.push(zone);
    }
    if let Some(extra) = lines.next() {
        return Err(invalid(format!("unexpected trailing line {extra:?}")));
    }
    Ok(zones)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fixtures::{annular_sector, annulus_regions};
    use tempfile::tempdir;

    fn sector_config(mesh: &HexMesh) -> Su2DryRunConfig {
        Su2DryRunConfig {
            mesh_filename: "mesh.su2".to_string(),
            euler_walls: vec!["hub".to_string(), "shroud".to_string()],
            far_field: vec!["inlet".to_string(), "outlet".to_string()],
            periodic: su2_periodic_pairs(mesh).unwrap(),
            zone_configs: Vec::new(),
            interfaces: Vec::new(),
        }
    }

    #[test]
    fn hexahedral_zone_and_rotational_periodicity_round_trip() {
        let sector = annular_sector([3, 4, 5]);
        let zone = Su2Zone::from_hex(&sector).unwrap();
        let directory = tempdir().unwrap();
        let (mesh_path, config_path) = (
            directory.path().join("mesh.su2"),
            directory.path().join("config.cfg"),
        );
        let config = sector_config(&sector);
        assert_eq!(config.periodic.len(), 1);
        assert_eq!(config.periodic[0].marker, "periodic1");
        assert!((config.periodic[0].angles_deg.z - 10.0).abs() < 1e-12);
        let record = write_su2(
            std::slice::from_ref(&zone),
            &config,
            &mesh_path,
            &config_path,
            ExportUnit::Metre,
        )
        .unwrap();
        assert_eq!(record.files.len(), 2);
        assert_eq!(
            read_su2(&mesh_path, ExportUnit::Metre).unwrap(),
            vec![zone.clone()]
        );
        let text = fs::read_to_string(&mesh_path).unwrap();
        assert!(text.starts_with("NDIME= 3\nNELEM= 60\n12 "));
        let config_text = fs::read_to_string(&config_path).unwrap();
        assert!(config_text.contains(&format!(
            "MARKER_PERIODIC= ( periodic1, periodic2, 0.0, 0.0, 0.0, 0.0, 0.0, {}, 0.0, 0.0, 0.0 )",
            number(config.periodic[0].angles_deg.z)
        )));
        assert!(
            config_text.contains("MARKER_EULER= ( hub, shroud )\nMARKER_FAR= ( inlet, outlet )\n")
        );
        assert!(config_text.contains("ITER= 0\n"));

        let millimetres = directory.path().join("mm.su2");
        let mut scaled = config.clone();
        scaled.mesh_filename = "mm.su2".to_string();
        write_su2(
            std::slice::from_ref(&zone),
            &scaled,
            &millimetres,
            directory.path().join("mm.cfg"),
            ExportUnit::Millimetre,
        )
        .unwrap();
        let back = read_su2(&millimetres, ExportUnit::Millimetre).unwrap();
        let worst = back[0]
            .points
            .iter()
            .zip(&zone.points)
            .map(|(read, written)| (*read - *written).norm())
            .fold(0.0, f64::max);
        assert!(worst < 1e-15, "{worst}");
    }

    #[test]
    fn multizone_files_carry_nzone_izone_and_zone_configurations() {
        let regions = annulus_regions();
        let zones = regions
            .iter()
            .map(|region| Su2Zone::from_hex(region).unwrap())
            .collect::<Vec<_>>();
        let config = Su2DryRunConfig {
            mesh_filename: "mesh.su2".to_string(),
            euler_walls: vec!["hub".to_string(), "shroud".to_string()],
            far_field: ["inlet_inner", "outlet_inner", "inlet_outer", "outlet_outer"]
                .map(str::to_string)
                .to_vec(),
            periodic: Vec::new(),
            zone_configs: vec!["zone_1.cfg".to_string(), "zone_2.cfg".to_string()],
            interfaces: vec![["interface_inner".to_string(), "interface_outer".to_string()]],
        };
        let directory = tempdir().unwrap();
        let mesh_path = directory.path().join("mesh.su2");
        let record = write_su2(
            &zones,
            &config,
            &mesh_path,
            directory.path().join("config.cfg"),
            ExportUnit::Metre,
        )
        .unwrap();
        assert_eq!(record.files.len(), 4);
        let text = fs::read_to_string(&mesh_path).unwrap();
        assert!(text.starts_with("NZONE= 2\nIZONE= 1\nNDIME= 3\n"));
        assert!(text.contains("\nIZONE= 2\nNDIME= 3\n"));
        assert_eq!(read_su2(&mesh_path, ExportUnit::Metre).unwrap(), zones);
        let master = fs::read_to_string(directory.path().join("config.cfg")).unwrap();
        assert!(master.starts_with("MULTIZONE= YES\nCONFIG_LIST= ( zone_1.cfg, zone_2.cfg )\n"));
        assert!(master.contains("MARKER_ZONE_INTERFACE= ( interface_inner, interface_outer )"));
        assert!(master.contains("OUTER_ITER= 0\n"));

        let mut wrong = config.clone();
        wrong.zone_configs.pop();
        assert!(
            write_su2(
                &zones,
                &wrong,
                &mesh_path,
                directory.path().join("x.cfg"),
                ExportUnit::Metre
            )
            .is_err()
        );
    }
}
