use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::fs;
use std::io::{BufWriter, Write};
use std::path::{Path, PathBuf};

use opengrid_geom::Point3;
use tracing::instrument;

use crate::output::{HashedFile, WriteRecord, record_streamed};
use crate::poly_mesh::FACE_ZONES_FILE;
use crate::topology::{FaceList, Label};
use crate::{BoundaryPatch, ExportUnit, FaceZones, MeshIoError, PolyMesh, with_topology};

/// OpenFOAM's default relative `matchTolerance` for coupled patches.
pub const OPENFOAM_MATCH_TOLERANCE: f64 = 1e-4;

fn foam_header(class: &str, object: &str, location: &str) -> String {
    format!(
        "FoamFile\n{{\n    version 2.0;\n    format ascii;\n    arch \"LSB;label=32;scalar=64\";\n    class {class};\n    location \"{location}\";\n    object {object};\n}}\n\n"
    )
}

fn vector_entry(key: &str, vector: Point3) -> String {
    format!(
        "        {key} ({:.17e} {:.17e} {:.17e});\n",
        vector.x, vector.y, vector.z
    )
}

fn face_points(mesh: &PolyMesh, face: usize) -> Vec<Point3> {
    mesh.face(face)
        .iter()
        .map(|point| mesh.points[point])
        .collect()
}

fn centre(points: &[Point3]) -> Point3 {
    points.iter().fold(Point3::ZERO, |sum, point| sum + *point) / points.len() as f64
}

/// OpenFOAM's per-face coupling tolerance: the relative tolerance times the
/// largest centre-to-vertex distance of the face.
fn face_tolerance(points: &[Point3], relative: f64) -> f64 {
    let centre = centre(points);
    relative
        * points
            .iter()
            .map(|point| (*point - centre).norm())
            .fold(0.0, f64::max)
}

type PointMap = Box<dyn Fn(Point3) -> Point3>;

/// The map that carries the owner half of an ordered cyclic pair onto its
/// neighbour; `None` when the patch leaves the transform to OpenFOAM.
fn pair_transform(
    mesh: &PolyMesh,
    first: &BoundaryPatch,
    second: &BoundaryPatch,
) -> Result<Option<PointMap>, MeshIoError> {
    match first.transform.as_deref() {
        Some("translational") => {
            let shift = match first.separation_vector {
                Some(vector) => vector,
                None => {
                    (0..first.n_faces).fold(Point3::ZERO, |sum, offset| {
                        sum + centre(&face_points(mesh, second.start_face + offset))
                            - centre(&face_points(mesh, first.start_face + offset))
                    }) / first.n_faces.max(1) as f64
                }
            };
            Ok(Some(Box::new(move |point| point + shift)))
        }
        Some("rotational") => {
            let (Some(axis), Some(origin)) = (first.rotation_axis, first.rotation_centre) else {
                return Err(MeshIoError::Invalid(format!(
                    "rotational cyclic patch {} needs rotationAxis and rotationCentre",
                    first.name
                )));
            };
            let axis = axis.normalized().map_err(|_| {
                MeshIoError::Invalid(format!(
                    "cyclic patch {} has a zero rotationAxis",
                    first.name
                ))
            })?;
            let mut angles = (0..first.n_faces)
                .filter_map(|offset| {
                    let from = centre(&face_points(mesh, first.start_face + offset)) - origin;
                    let to = centre(&face_points(mesh, second.start_face + offset)) - origin;
                    let from = from - axis * axis.dot(from);
                    let to = to - axis * axis.dot(to);
                    (from.norm() > 0.0 && to.norm() > 0.0)
                        .then(|| axis.dot(from.cross(to)).atan2(from.dot(to)))
                })
                .collect::<Vec<_>>();
            if angles.is_empty() {
                return Ok(None);
            }
            angles.sort_by(f64::total_cmp);
            let angle = angles[angles.len() / 2];
            let (sine, cosine) = opengrid_geom::sin_cos(angle);
            Ok(Some(Box::new(move |point| {
                let vector = point - origin;
                origin
                    + vector * cosine
                    + axis.cross(vector) * sine
                    + axis * (axis.dot(vector) * (1.0 - cosine))
            })))
        }
        _ => Ok(None),
    }
}

/// Refuse a cyclic pair whose halves are not mates face for face: under the
/// pair's transform each owner face centre lands on the neighbour face of the
/// same offset, and owner vertex `j` on neighbour vertex `(n - j) % n`, within
/// the patch `matchTolerance` (OpenFOAM's own coupling rule).
pub fn check_cyclic_order(mesh: &PolyMesh) -> Result<(), MeshIoError> {
    for (index, first) in mesh.patches.iter().enumerate() {
        if first.patch_type != "cyclic" {
            continue;
        }
        let Some(name) = first.neighbour_patch.as_deref() else {
            continue;
        };
        let Some((second_index, second)) = mesh
            .patches
            .iter()
            .enumerate()
            .find(|(_, patch)| patch.name == name)
        else {
            continue;
        };
        if second_index < index {
            continue;
        }
        let Some(transform) = pair_transform(mesh, first, second)? else {
            continue;
        };
        let relative = first.match_tolerance.unwrap_or(OPENFOAM_MATCH_TOLERANCE);
        for offset in 0..first.n_faces {
            let owner = face_points(mesh, first.start_face + offset);
            let mate = face_points(mesh, second.start_face + offset);
            let tolerance = face_tolerance(&owner, relative);
            if owner.len() != mate.len() {
                return Err(MeshIoError::Invalid(format!(
                    "cyclic patches {} and {}: face {offset} has {} and {} vertices",
                    first.name,
                    second.name,
                    owner.len(),
                    mate.len()
                )));
            }
            let count = owner.len();
            let mismatch = (0..count)
                .map(|vertex| (transform(owner[vertex]) - mate[(count - vertex) % count]).norm())
                .fold((transform(centre(&owner)) - centre(&mate)).norm(), f64::max);
            if mismatch > tolerance {
                return Err(MeshIoError::Invalid(format!(
                    "cyclic patches {} and {} are not mates face for face: face {offset} \
                     mismatches by {mismatch:.3e} m > {tolerance:.3e} m",
                    first.name, second.name
                )));
            }
        }
    }
    Ok(())
}

/// Stream `name` under `root` through `body`, recording its hash and size.
fn stream(
    root: &Path,
    name: &str,
    hashed: &mut BTreeMap<String, (String, u64)>,
    body: impl FnOnce(&mut HashedFile) -> std::io::Result<()>,
) -> Result<(), MeshIoError> {
    let mut file = HashedFile::create(&root.join(name))?;
    body(&mut file).map_err(|source| file.error(source))?;
    hashed.insert(name.to_string(), file.finish()?);
    Ok(())
}

/// Each line is formatted into a reused `String` and written whole.
fn write_lines<T>(
    out: &mut impl Write,
    items: impl IntoIterator<Item = T>,
    mut format: impl FnMut(&mut String, T),
) -> std::io::Result<()> {
    let mut line = String::with_capacity(128);
    for item in items {
        line.clear();
        format(&mut line, item);
        out.write_all(line.as_bytes())?;
    }
    Ok(())
}

const UNREACHABLE: &str = "writing to a String cannot fail";

fn write_faces<L: Label>(out: &mut impl Write, faces: &FaceList<L>) -> std::io::Result<()> {
    write!(out, "{}\n(\n", faces.len())?;
    write_lines(out, faces.iter(), |line, face| {
        write!(line, "{}(", face.len()).expect(UNREACHABLE);
        for (index, point) in face.iter().enumerate() {
            if index > 0 {
                line.push(' ');
            }
            write!(line, "{}", point.index()).expect(UNREACHABLE);
        }
        line.push_str(")\n");
    })?;
    out.write_all(b")\n")
}

fn write_labels<L: Label>(out: &mut impl Write, labels: &[L]) -> std::io::Result<()> {
    write!(out, "{}\n(\n", labels.len())?;
    write_lines(out, labels, |line, label| {
        writeln!(line, "{}", label.index()).expect(UNREACHABLE);
    })?;
    out.write_all(b")\n")
}

fn write_boundary(out: &mut impl Write, patches: &[BoundaryPatch]) -> std::io::Result<()> {
    out.write_all(foam_header("polyBoundaryMesh", "boundary", "constant/polyMesh").as_bytes())?;
    write!(out, "{}\n(\n", patches.len())?;
    for patch in patches {
        write!(
            out,
            "    {}\n    {{\n        type {};\n",
            patch.name, patch.patch_type
        )?;
        if let Some(neighbour) = &patch.neighbour_patch {
            writeln!(out, "        neighbourPatch {neighbour};")?;
        }
        if let Some(transform) = &patch.transform {
            writeln!(out, "        transform {transform};")?;
        }
        if let Some(axis) = patch.rotation_axis {
            out.write_all(vector_entry("rotationAxis", axis).as_bytes())?;
        }
        if let Some(origin) = patch.rotation_centre {
            out.write_all(vector_entry("rotationCentre", origin).as_bytes())?;
        }
        if let Some(vector) = patch.separation_vector {
            out.write_all(vector_entry("separationVector", vector).as_bytes())?;
        }
        if let Some(tolerance) = patch.match_tolerance {
            writeln!(out, "        matchTolerance {tolerance:.17e};")?;
        }
        write!(
            out,
            "        nFaces {};\n        startFace {};\n    }}\n",
            patch.n_faces, patch.start_face
        )?;
    }
    out.write_all(b")\n")
}

fn write_cell_zones<'a, I: Iterator<Item = usize>>(
    out: &mut impl Write,
    zones: impl ExactSizeIterator<Item = (&'a str, usize, I)>,
) -> std::io::Result<()> {
    out.write_all(foam_header("regIOobject", "cellZones", "constant/polyMesh").as_bytes())?;
    write!(out, "{}\n(\n", zones.len())?;
    for (name, count, labels) in zones {
        write!(
            out,
            "    {name}\n    {{\n        type cellZone;\n        cellLabels List<label>\n        {count}\n        (\n"
        )?;
        write_lines(out, labels, |line, label| {
            writeln!(line, "            {label}").expect(UNREACHABLE);
        })?;
        out.write_all(b"        );\n    }\n")?;
    }
    out.write_all(b")\n")
}

fn remove_stale(path: &Path) -> Result<(), MeshIoError> {
    if path.is_file() {
        fs::remove_file(path).map_err(|source| MeshIoError::Write {
            path: path.to_path_buf(),
            source,
        })?;
    }
    Ok(())
}

/// A file body spooled to scratch while its line count is unknown.
struct Spool {
    path: PathBuf,
    out: BufWriter<fs::File>,
    lines: usize,
}

impl Spool {
    fn create(path: PathBuf) -> Result<Self, MeshIoError> {
        let file = fs::File::create(&path).map_err(|source| MeshIoError::Write {
            path: path.clone(),
            source,
        })?;
        Ok(Self {
            path,
            out: BufWriter::with_capacity(1 << 20, file),
            lines: 0,
        })
    }

    fn error(&self, source: std::io::Error) -> MeshIoError {
        MeshIoError::Write {
            path: self.path.clone(),
            source,
        }
    }

    /// Flushed and closed; its path.
    fn close(self) -> Result<PathBuf, MeshIoError> {
        let path = self.path.clone();
        self.out
            .into_inner()
            .map_err(|error| MeshIoError::Write {
                path: path.clone(),
                source: error.into_error(),
            })?
            .sync_data()
            .map_err(|source| MeshIoError::Write {
                path: path.clone(),
                source,
            })?;
        Ok(path)
    }
}

fn append(out: &mut impl Write, path: &Path) -> std::io::Result<()> {
    std::io::copy(&mut fs::File::open(path)?, out)?;
    fs::remove_file(path)
}

/// One patch of a streamed region: its boundary entry (start and size set at the end), its rank
/// in the region's patch order, and its spooled faces and owners.
struct SpooledPatch {
    entry: BoundaryPatch,
    rank: u8,
    faces: Spool,
    owners: Spool,
}

/// An OpenFOAM region written zone by zone (order 072): each zone is a disconnected part of the
/// region with its own patches, so the region's internal faces are the zones' internal faces in
/// zone order and each patch's faces are its zone's. Bodies are spooled to scratch under the
/// output while the counts grow; `finish` writes each file whole, byte-identical to
/// [`write_openfoam`] on the assembled region (patches stably ordered by rank, zone order within a
/// rank). Only one zone's poly view is held at a time.
pub struct OpenfoamRegionStream {
    root: PathBuf,
    scratch: PathBuf,
    points: Spool,
    internal_faces: Spool,
    internal_owners: Spool,
    neighbours: Spool,
    patches: Vec<SpooledPatch>,
    cell_zones: BTreeMap<String, std::ops::Range<usize>>,
    point_offset: usize,
    cell_offset: usize,
}

impl OpenfoamRegionStream {
    /// A stream writing `root` (the `constant/polyMesh` directory).
    pub fn create(root: impl AsRef<Path>) -> Result<Self, MeshIoError> {
        let root = root.as_ref().to_path_buf();
        let scratch = root.join(".stream");
        fs::create_dir_all(&scratch).map_err(|source| MeshIoError::Write {
            path: scratch.clone(),
            source,
        })?;
        let spool = |name: &str| Spool::create(scratch.join(name));
        Ok(Self {
            points: spool("points")?,
            internal_faces: spool("faces")?,
            internal_owners: spool("owner")?,
            neighbours: spool("neighbour")?,
            root,
            scratch,
            patches: Vec::new(),
            cell_zones: BTreeMap::new(),
            point_offset: 0,
            cell_offset: 0,
        })
    }

    /// Append `zone` (a poly view with its own labels and its final patch entries); `rank` places
    /// each patch in the region's order, `cell_zone` names the zone's cells.
    pub fn push_zone(
        &mut self,
        zone: &PolyMesh,
        rank: impl Fn(&BoundaryPatch) -> u8,
        cell_zone: Option<&str>,
    ) -> Result<(), MeshIoError> {
        check_cyclic_order(zone)?;
        let (points, cells) = (self.point_offset, self.cell_offset);
        let spool = &mut self.points;
        write_lines(&mut spool.out, zone.points.iter(), |line, point| {
            writeln!(line, "({:.17e} {:.17e} {:.17e})", point.x, point.y, point.z)
                .expect(UNREACHABLE);
        })
        .map_err(|error| spool.error(error))?;
        spool.lines += zone.points.len();
        let label_line = |line: &mut String, label: usize| {
            writeln!(line, "{}", label + cells).expect(UNREACHABLE);
        };
        let faces = |spool: &mut Spool, range: std::ops::Range<usize>| {
            with_topology!(&zone.connectivity, |topology| write_lines(
                &mut spool.out,
                range.clone(),
                |line, index| {
                    let face = topology.faces.get(index);
                    write!(line, "{}(", face.len()).expect(UNREACHABLE);
                    for (corner, point) in face.iter().enumerate() {
                        if corner > 0 {
                            line.push(' ');
                        }
                        write!(line, "{}", point.index() + points).expect(UNREACHABLE);
                    }
                    line.push_str(")\n");
                }
            ))
            .map_err(|error| spool.error(error))?;
            spool.lines += range.len();
            Ok::<_, MeshIoError>(())
        };
        let internal = zone.internal_face_count();
        faces(&mut self.internal_faces, 0..internal)?;
        let owners = |spool: &mut Spool, range: std::ops::Range<usize>| {
            with_topology!(&zone.connectivity, |topology| write_lines(
                &mut spool.out,
                topology.owner[range.clone()].iter(),
                |line, label| label_line(line, label.index())
            ))
            .map_err(|error| spool.error(error))?;
            spool.lines += range.len();
            Ok::<_, MeshIoError>(())
        };
        owners(&mut self.internal_owners, 0..internal)?;
        let spool = &mut self.neighbours;
        with_topology!(&zone.connectivity, |topology| write_lines(
            &mut spool.out,
            topology.neighbour.iter(),
            |line, label| label_line(line, label.index())
        ))
        .map_err(|error| spool.error(error))?;
        spool.lines += internal;
        for patch in &zone.patches {
            let index = self.patches.len();
            let mut spooled = SpooledPatch {
                entry: patch.clone(),
                rank: rank(patch),
                faces: Spool::create(self.scratch.join(format!("patch{index}-faces")))?,
                owners: Spool::create(self.scratch.join(format!("patch{index}-owner")))?,
            };
            let range = patch.start_face..patch.start_face + patch.n_faces;
            faces(&mut spooled.faces, range.clone())?;
            owners(&mut spooled.owners, range)?;
            self.patches.push(spooled);
        }
        if let Some(name) = cell_zone {
            self.cell_zones
                .insert(name.to_string(), cells..cells + zone.cell_count());
        }
        self.point_offset += zone.points.len();
        self.cell_offset += zone.cell_count();
        Ok(())
    }

    /// Write every file whole and remove the scratch.
    pub fn finish(mut self) -> Result<WriteRecord, MeshIoError> {
        self.patches.sort_by_key(|patch| patch.rank);
        let mut start = self.internal_faces.lines;
        let mut patch_faces = Vec::with_capacity(self.patches.len());
        let mut patch_owners = Vec::with_capacity(self.patches.len());
        let mut entries = Vec::with_capacity(self.patches.len());
        for patch in self.patches {
            let mut entry = patch.entry;
            entry.start_face = start;
            entry.n_faces = patch.faces.lines;
            start += entry.n_faces;
            patch_faces.push(patch.faces.close()?);
            patch_owners.push(patch.owners.close()?);
            entries.push(entry);
        }
        let total_faces = start;
        let points = (self.points.lines, self.points.close()?);
        let internal_faces = self.internal_faces.close()?;
        let internal_owners = self.internal_owners.close()?;
        let neighbours = (self.neighbours.lines, self.neighbours.close()?);
        let root = &self.root;
        let mut hashed = BTreeMap::new();
        stream(root, "points", &mut hashed, |out| {
            out.write_all(foam_header("vectorField", "points", "constant/polyMesh").as_bytes())?;
            write!(out, "{}\n(\n", points.0)?;
            append(out, &points.1)?;
            out.write_all(b")\n")
        })?;
        stream(root, "faces", &mut hashed, |out| {
            out.write_all(foam_header("faceList", "faces", "constant/polyMesh").as_bytes())?;
            write!(out, "{total_faces}\n(\n")?;
            append(out, &internal_faces)?;
            for path in &patch_faces {
                append(out, path)?;
            }
            out.write_all(b")\n")
        })?;
        stream(root, "owner", &mut hashed, |out| {
            out.write_all(foam_header("labelList", "owner", "constant/polyMesh").as_bytes())?;
            write!(out, "{total_faces}\n(\n")?;
            append(out, &internal_owners)?;
            for path in &patch_owners {
                append(out, path)?;
            }
            out.write_all(b")\n")
        })?;
        stream(root, "neighbour", &mut hashed, |out| {
            out.write_all(foam_header("labelList", "neighbour", "constant/polyMesh").as_bytes())?;
            write!(out, "{}\n(\n", neighbours.0)?;
            append(out, &neighbours.1)?;
            out.write_all(b")\n")
        })?;
        stream(root, "boundary", &mut hashed, |out| {
            write_boundary(out, &entries)
        })?;
        stream(root, "cellZones", &mut hashed, |out| {
            write_cell_zones(
                out,
                self.cell_zones
                    .iter()
                    .map(|(name, range)| (name.as_str(), range.len(), range.clone())),
            )
        })?;
        remove_stale(&root.join(FACE_ZONES_FILE))?;
        fs::remove_dir_all(&self.scratch).map_err(|source| MeshIoError::Write {
            path: self.scratch.clone(),
            source,
        })?;
        Ok(record_streamed(
            "openfoam-ascii-v2412",
            ExportUnit::Metre,
            hashed,
        ))
    }
}

/// Write an ASCII OpenFOAM v2412 `constant/polyMesh` (metres, upper-triangular
/// internal faces, typed patches in the mesh's fixed order, `cellZones`, and
/// `faceZones` when there are any), each file streamed and hashed as it is written.
#[instrument(level = "info", skip_all, fields(stage = "write_openfoam"))]
pub fn write_openfoam(
    mesh: &PolyMesh,
    face_zones: &FaceZones,
    root: impl AsRef<Path>,
) -> Result<WriteRecord, MeshIoError> {
    mesh.validate()?;
    mesh.validate_face_zones(face_zones)?;
    check_cyclic_order(mesh)?;
    let root = root.as_ref();
    fs::create_dir_all(root).map_err(|source| MeshIoError::Write {
        path: root.to_path_buf(),
        source,
    })?;
    let mut hashed = BTreeMap::new();

    stream(root, "points", &mut hashed, |out| {
        out.write_all(foam_header("vectorField", "points", "constant/polyMesh").as_bytes())?;
        write!(out, "{}\n(\n", mesh.points.len())?;
        write_lines(out, mesh.points.iter(), |line, point| {
            writeln!(line, "({:.17e} {:.17e} {:.17e})", point.x, point.y, point.z)
                .expect(UNREACHABLE);
        })?;
        out.write_all(b")\n")
    })?;
    stream(root, "faces", &mut hashed, |out| {
        out.write_all(foam_header("faceList", "faces", "constant/polyMesh").as_bytes())?;
        with_topology!(&mesh.connectivity, |topology| write_faces(
            out,
            &topology.faces
        ))
    })?;
    stream(root, "owner", &mut hashed, |out| {
        out.write_all(foam_header("labelList", "owner", "constant/polyMesh").as_bytes())?;
        with_topology!(&mesh.connectivity, |topology| write_labels(
            out,
            &topology.owner
        ))
    })?;
    stream(root, "neighbour", &mut hashed, |out| {
        out.write_all(foam_header("labelList", "neighbour", "constant/polyMesh").as_bytes())?;
        with_topology!(&mesh.connectivity, |topology| write_labels(
            out,
            &topology.neighbour
        ))
    })?;

    stream(root, "boundary", &mut hashed, |out| {
        write_boundary(out, &mesh.patches)
    })?;

    stream(root, "cellZones", &mut hashed, |out| {
        write_cell_zones(
            out,
            mesh.cell_zones
                .iter()
                .map(|(name, labels)| (name.as_str(), labels.len(), labels.iter().copied())),
        )
    })?;

    let face_zones_path = root.join(FACE_ZONES_FILE);
    if face_zones.is_empty() {
        remove_stale(&face_zones_path)?;
    } else {
        stream(root, FACE_ZONES_FILE, &mut hashed, |out| {
            out.write_all(
                foam_header("regIOobject", FACE_ZONES_FILE, "constant/polyMesh").as_bytes(),
            )?;
            write!(out, "{}\n(\n", face_zones.len())?;
            for (name, zone) in face_zones {
                write!(
                    out,
                    "    {name}\n    {{\n        type faceZone;\n        faceLabels List<label>\n        {}\n        (\n",
                    zone.faces.len()
                )?;
                for face in &zone.faces {
                    writeln!(out, "            {face}")?;
                }
                write!(
                    out,
                    "        );\n        flipMap List<bool>\n        {}\n        (\n",
                    zone.flip_map.len()
                )?;
                for flip in &zone.flip_map {
                    writeln!(out, "            {}", u8::from(*flip))?;
                }
                out.write_all(b"        );\n    }\n")?;
            }
            out.write_all(b")\n")
        })?;
    }
    Ok(record_streamed(
        "openfoam-ascii-v2412",
        ExportUnit::Metre,
        hashed,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fixtures::{annular_sector, two_region_annulus};
    use crate::{read_face_zones, read_poly_mesh};
    use tempfile::tempdir;

    fn without_hashes(mut mesh: PolyMesh) -> PolyMesh {
        mesh.file_sha256.clear();
        mesh.poly_mesh_sha256.clear();
        mesh
    }

    #[test]
    fn written_poly_meshes_read_back_exactly() {
        let directory = tempdir().unwrap();
        for (name, hexes) in [
            ("sector", annular_sector([3, 4, 5])),
            ("annulus", two_region_annulus()),
        ] {
            let (mesh, zones) = hexes.poly_mesh().unwrap();
            let root = directory.path().join(name);
            let record = write_openfoam(&mesh, &zones, &root).unwrap();
            let read = read_poly_mesh(&root).unwrap();
            assert_eq!(without_hashes(read.clone()), mesh);
            assert_eq!(read_face_zones(&root, &read).unwrap(), zones);
            assert_eq!(record.files.contains_key("faceZones"), !zones.is_empty());
            assert_eq!(record.bytes, record.file_bytes.values().sum::<u64>());
            assert_eq!(read.file_sha256, record.files);
            for (file, bytes) in &record.file_bytes {
                assert_eq!(fs::metadata(root.join(file)).unwrap().len(), *bytes);
            }
            let wide = PolyMesh {
                connectivity: mesh.connectivity.widened(),
                ..mesh.clone()
            };
            let wide_record = write_openfoam(&wide, &zones, directory.path().join("wide")).unwrap();
            assert_eq!(wide_record, record);
        }
    }

    #[test]
    fn order_097_round_trips_through_the_generic_writer() {
        let fixture = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../tests/fixtures/order-097/constant/polyMesh");
        let mesh = read_poly_mesh(&fixture).unwrap();
        let directory = tempdir().unwrap();
        write_openfoam(&mesh, &FaceZones::new(), directory.path()).unwrap();
        let read = read_poly_mesh(directory.path()).unwrap();
        assert_eq!(without_hashes(read), without_hashes(mesh));
        assert!(!directory.path().join("faceZones").exists());
    }

    #[test]
    fn mates_out_of_order_are_refused() {
        let (mut mesh, zones) = annular_sector([2, 3, 2]).poly_mesh().unwrap();
        let second = mesh.patch("periodic2").unwrap().start_face;
        let crate::Connectivity::Narrow(topology) = &mut mesh.connectivity else {
            unreachable!("a small hexahedral view is narrow");
        };
        let FaceList::Quads(quads) = &mut topology.faces else {
            unreachable!("a hexahedral view stores quads");
        };
        quads.swap(second, second + 1);
        topology.owner.swap(second, second + 1);
        let error = write_openfoam(&mesh, &zones, tempdir().unwrap().path()).unwrap_err();
        assert!(
            error.to_string().contains("not mates face for face"),
            "{error}"
        );
    }

    #[test]
    fn a_stale_face_zone_file_is_removed() {
        let directory = tempdir().unwrap();
        let (mesh, zones) = two_region_annulus().poly_mesh().unwrap();
        write_openfoam(&mesh, &zones, directory.path()).unwrap();
        assert!(directory.path().join("faceZones").is_file());
        write_openfoam(&mesh, &FaceZones::new(), directory.path()).unwrap();
        assert!(!directory.path().join("faceZones").exists());
    }
}
