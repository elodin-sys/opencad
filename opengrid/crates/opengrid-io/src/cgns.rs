//! CGNS in Rust (FR-18, D2): the SIDS-to-HDF5 node layout written directly
//! through a statically built HDF5 (no cgnslib). Unstructured zones carry
//! `Elements_t` for the cells and one per boundary patch, and `ZoneBC` lists
//! each patch's elements; structured section blocks carry `ZoneBC` point
//! ranges and `GridConnectivity1to1_t` between blocks. Object timestamps are
//! off, so identical input writes identical bytes.

use std::borrow::Cow;
use std::collections::{BTreeMap, HashMap};
use std::path::Path;

use hdf5::plist::file_access::FileCloseDegree;
use hdf5::plist::file_create::LinkCreationOrder;
use hdf5::types::FixedAscii;
use hdf5::{Group, H5Type};
use opengrid_geom::Point3;
use opengrid_grid::SectionMesh;
use tracing::instrument;

use crate::hex::{HexMesh, PatchKind, valid_name};
use crate::output::{WriteRecord, file_name, record_files};
use crate::{ExportUnit, MeshIoError};

/// The `CGNSLibraryVersion` this layout follows.
pub const CGNS_VERSION: f32 = 4.2;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CgnsBcType {
    Wall,
    General,
    SymmetryPlane,
    UserDefined,
}

impl CgnsBcType {
    pub fn name(self) -> &'static str {
        match self {
            Self::Wall => "BCWall",
            Self::General => "BCGeneral",
            Self::SymmetryPlane => "BCSymmetryPlane",
            Self::UserDefined => "UserDefined",
        }
    }

    /// Coupled patches are `UserDefined` boundaries; their pairing lives in
    /// the polyMesh and SU2 writers.
    pub fn of(kind: &PatchKind) -> Self {
        match kind {
            PatchKind::Patch => Self::General,
            PatchKind::Wall => Self::Wall,
            PatchKind::Empty | PatchKind::SymmetryPlane => Self::SymmetryPlane,
            PatchKind::Cyclic { .. } | PatchKind::CyclicAmi { .. } => Self::UserDefined,
        }
    }
}

/// Elements of one section, borrowed from the mesh they describe where possible.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CgnsCells<'a> {
    Bar2(Cow<'a, [[usize; 2]]>),
    Quad4(Cow<'a, [[usize; 4]]>),
    Hexa8(Cow<'a, [[usize; 8]]>),
}

/// Values of one connectivity or coordinate array written per HDF5 hyperslab.
const BLOCK_VALUES: usize = 1 << 16;

impl CgnsCells<'_> {
    /// `ElementType_t` value.
    pub fn element_type(&self) -> i32 {
        match self {
            Self::Bar2(_) => 3,
            Self::Quad4(_) => 7,
            Self::Hexa8(_) => 17,
        }
    }

    pub fn len(&self) -> usize {
        match self {
            Self::Bar2(cells) => cells.len(),
            Self::Quad4(cells) => cells.len(),
            Self::Hexa8(cells) => cells.len(),
        }
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    fn nodes_per_element(&self) -> usize {
        match self {
            Self::Bar2(_) => 2,
            Self::Quad4(_) => 4,
            Self::Hexa8(_) => 8,
        }
    }

    /// The one-based connectivity in blocks of whole elements: `write(offset, values)`.
    fn connectivity_blocks(
        &self,
        mut write: impl FnMut(usize, &[i64]) -> Result<(), MeshIoError>,
    ) -> Result<(), MeshIoError> {
        fn blocks<const N: usize>(
            cells: &[[usize; N]],
            write: &mut impl FnMut(usize, &[i64]) -> Result<(), MeshIoError>,
        ) -> Result<(), MeshIoError> {
            // Larger contiguous slabs reduce raw HDF5 writes on large hexahedral zones.
            let block_values = if N == 8 {
                4 * BLOCK_VALUES
            } else {
                BLOCK_VALUES
            };
            let capacity = if N == 8 {
                block_values.min(cells.len().saturating_mul(N))
            } else {
                block_values
            };
            let mut values = Vec::with_capacity(capacity);
            let mut offset = 0;
            for block in cells.chunks(block_values / N) {
                values.clear();
                values.extend(block.iter().flatten().map(|node| *node as i64 + 1));
                write(offset, &values)?;
                offset += values.len();
            }
            Ok(())
        }
        match self {
            Self::Bar2(cells) => blocks(cells, &mut write),
            Self::Quad4(cells) => blocks(cells, &mut write),
            Self::Hexa8(cells) => blocks(cells, &mut write),
        }
    }

    fn max_node(&self) -> Option<usize> {
        match self {
            Self::Bar2(cells) => cells.iter().flatten().copied().max(),
            Self::Quad4(cells) => cells.iter().flatten().copied().max(),
            Self::Hexa8(cells) => cells.iter().flatten().copied().max(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CgnsBoundary<'a> {
    pub name: String,
    pub bc_type: CgnsBcType,
    /// `Bar2` in a 2-D zone, `Quad4` in a 3-D zone.
    pub faces: CgnsCells<'a>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct CgnsUnstructuredZone<'a> {
    pub name: String,
    pub points: Cow<'a, [Point3]>,
    pub cells: CgnsCells<'a>,
    pub boundaries: Vec<CgnsBoundary<'a>>,
}

/// A one-based vertex range `[begin (i, j), end (i, j)]` of a 2-D block.
pub type IndexRange2 = [[usize; 2]; 2];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CgnsStructuredBoundary {
    pub name: String,
    pub bc_type: CgnsBcType,
    pub range: IndexRange2,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CgnsInterface {
    pub name: String,
    pub donor: String,
    pub range: IndexRange2,
    pub donor_range: IndexRange2,
    /// SIDS short-form index transform (±1 = donor i, ±2 = donor j).
    pub transform: [i32; 2],
}

/// A 2-D structured block: `size` vertices with `points` in i-fastest order.
#[derive(Debug, Clone, PartialEq)]
pub struct CgnsStructuredZone {
    pub name: String,
    pub size: [usize; 2],
    pub points: Vec<Point3>,
    pub boundaries: Vec<CgnsStructuredBoundary>,
    pub interfaces: Vec<CgnsInterface>,
}

#[derive(Debug, Clone, PartialEq)]
pub enum CgnsZone<'a> {
    Unstructured(CgnsUnstructuredZone<'a>),
    Structured(CgnsStructuredZone),
}

impl CgnsZone<'_> {
    fn name(&self) -> &str {
        match self {
            Self::Unstructured(zone) => &zone.name,
            Self::Structured(zone) => &zone.name,
        }
    }
}

/// A base whose zones borrow the points and cells of the mesh they describe.
#[derive(Debug, Clone, PartialEq)]
pub struct CgnsBase<'a> {
    pub name: String,
    pub cell_dimension: usize,
    pub physical_dimension: usize,
    pub zones: Vec<CgnsZone<'a>>,
}

fn invalid(message: impl Into<String>) -> MeshIoError {
    MeshIoError::Cgns(message.into())
}

fn hdf5_error(error: hdf5::Error) -> MeshIoError {
    MeshIoError::Cgns(error.to_string())
}

impl<'a> CgnsBase<'a> {
    /// One unstructured `HEXA_8` zone named `Zone1` with a `QUAD_4` section
    /// and a `BC_t` per patch (faces oriented out of the domain).
    pub fn from_hex(name: &str, mesh: &'a HexMesh) -> Result<Self, MeshIoError> {
        Ok(Self::from_hex_patches(name, mesh, &mesh.faces()?))
    }

    /// [`CgnsBase::from_hex`] with the patches' faces already oriented out of their owners
    /// ([`crate::poly_patch_faces`] of the mesh's poly view); points and cells are borrowed.
    pub fn from_hex_patches(
        name: &str,
        mesh: &'a HexMesh,
        patches: &[Vec<(usize, [usize; 4])>],
    ) -> Self {
        Self {
            name: name.to_string(),
            cell_dimension: 3,
            physical_dimension: 3,
            zones: vec![CgnsZone::Unstructured(CgnsUnstructuredZone {
                name: "Zone1".to_string(),
                points: Cow::Borrowed(&mesh.points),
                cells: CgnsCells::Hexa8(Cow::Borrowed(&mesh.cells)),
                boundaries: mesh
                    .patches
                    .iter()
                    .zip(patches)
                    .map(|(patch, members)| CgnsBoundary {
                        name: patch.name.clone(),
                        bc_type: CgnsBcType::of(&patch.kind),
                        faces: CgnsCells::Quad4(Cow::Owned(
                            members.iter().map(|(_, vertices)| *vertices).collect(),
                        )),
                    })
                    .collect(),
            })],
        }
    }

    /// The section's quads as one unstructured `QUAD_4` zone with a `BAR_2`
    /// section per boundary (cell dimension 2 in 3-D space, z = 0).
    pub fn from_section(name: &str, section: &'a SectionMesh) -> Result<Self, MeshIoError> {
        Ok(Self {
            name: name.to_string(),
            cell_dimension: 2,
            physical_dimension: 3,
            zones: vec![CgnsZone::Unstructured(CgnsUnstructuredZone {
                name: "Zone1".to_string(),
                points: Cow::Owned(section_points(section)),
                cells: CgnsCells::Quad4(Cow::Borrowed(&section.quads)),
                boundaries: section_boundaries(section)
                    .into_iter()
                    .map(|(name, edges)| CgnsBoundary {
                        bc_type: section_bc_type(&name),
                        name,
                        faces: CgnsCells::Bar2(Cow::Owned(edges)),
                    })
                    .collect(),
            })],
        })
    }

    /// The section's structured blocks, one zone each, with point-range
    /// boundaries and the 1-to-1 interfaces their shared edges define.
    pub fn from_section_blocks(name: &str, section: &SectionMesh) -> Result<Self, MeshIoError> {
        Ok(Self {
            name: name.to_string(),
            cell_dimension: 2,
            physical_dimension: 3,
            zones: section_block_zones(section)?
                .into_iter()
                .map(CgnsZone::Structured)
                .collect(),
        })
    }

    fn validate(&self) -> Result<(), MeshIoError> {
        if !valid_name(&self.name) {
            return Err(invalid(format!("invalid base name {:?}", self.name)));
        }
        if !(1..=3).contains(&self.cell_dimension) || self.physical_dimension < self.cell_dimension
        {
            return Err(invalid(
                "cell dimension must not exceed the physical dimension",
            ));
        }
        let mut names = std::collections::BTreeSet::new();
        for zone in &self.zones {
            if !valid_name(zone.name()) || !names.insert(zone.name()) {
                return Err(invalid(format!(
                    "invalid or duplicate zone {:?}",
                    zone.name()
                )));
            }
            match zone {
                CgnsZone::Unstructured(zone) => {
                    let expected = match self.cell_dimension {
                        2 => (7, 3),
                        3 => (17, 7),
                        _ => return Err(invalid("unstructured zones are 2-D or 3-D")),
                    };
                    if zone.cells.element_type() != expected.0 {
                        return Err(invalid(format!(
                            "zone {} has the wrong cell type",
                            zone.name
                        )));
                    }
                    let mut boundary_names = std::collections::BTreeSet::new();
                    for boundary in &zone.boundaries {
                        if !valid_name(&boundary.name)
                            || matches!(
                                boundary.name.as_str(),
                                "GridElements" | "GridCoordinates" | "ZoneBC" | "ZoneType"
                            )
                            || !boundary_names.insert(boundary.name.as_str())
                            || boundary.faces.element_type() != expected.1
                        {
                            return Err(invalid(format!(
                                "zone {} has an invalid boundary {:?}",
                                zone.name, boundary.name
                            )));
                        }
                    }
                    let largest = std::iter::once(zone.cells.max_node())
                        .chain(
                            zone.boundaries
                                .iter()
                                .map(|boundary| boundary.faces.max_node()),
                        )
                        .flatten()
                        .max();
                    if largest.is_some_and(|node| node >= zone.points.len()) {
                        return Err(invalid(format!(
                            "zone {} references a missing point",
                            zone.name
                        )));
                    }
                }
                CgnsZone::Structured(zone) => {
                    if self.cell_dimension != 2 || zone.points.len() != zone.size[0] * zone.size[1]
                    {
                        return Err(invalid(format!(
                            "structured zone {} needs 2-D sizes matching its points",
                            zone.name
                        )));
                    }
                }
            }
        }
        Ok(())
    }
}

fn section_points(section: &SectionMesh) -> Vec<Point3> {
    section
        .points
        .iter()
        .map(|point| Point3::new(point[0], point[1], 0.0))
        .collect()
}

fn section_bc_type(name: &str) -> CgnsBcType {
    match name {
        "blade" => CgnsBcType::Wall,
        name if name.starts_with("periodic") => CgnsBcType::UserDefined,
        _ => CgnsBcType::General,
    }
}

/// The section boundaries in the SU2/OpenFOAM patch order, then any others.
fn section_boundaries(section: &SectionMesh) -> Vec<(String, Vec<[usize; 2]>)> {
    let order = ["inlet", "outlet", "blade", "periodic1", "periodic2"];
    let mut result = order
        .iter()
        .filter_map(|name| {
            section
                .boundaries
                .get(*name)
                .map(|edges| (name.to_string(), edges.clone()))
        })
        .collect::<Vec<_>>();
    result.extend(
        section
            .boundaries
            .iter()
            .filter(|(name, _)| !order.contains(&name.as_str()))
            .map(|(name, edges)| (name.clone(), edges.clone())),
    );
    result
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Edge {
    IMin,
    IMax,
    JMin,
    JMax,
}

impl Edge {
    const ALL: [Self; 4] = [Self::IMin, Self::IMax, Self::JMin, Self::JMax];

    /// One-based (i, j) of vertex `position` along this edge.
    fn vertex(self, position: usize, size: [usize; 2]) -> [usize; 2] {
        match self {
            Self::IMin => [1, position + 1],
            Self::IMax => [size[0], position + 1],
            Self::JMin => [position + 1, 1],
            Self::JMax => [position + 1, size[1]],
        }
    }

    fn length(self, size: [usize; 2]) -> usize {
        match self {
            Self::IMin | Self::IMax => size[1],
            Self::JMin | Self::JMax => size[0],
        }
    }

    /// (normal axis, tangent axis), 1-based.
    fn axes(self) -> (i32, i32) {
        match self {
            Self::IMin | Self::IMax => (1, 2),
            Self::JMin | Self::JMax => (2, 1),
        }
    }

    fn is_max(self) -> bool {
        matches!(self, Self::IMax | Self::JMax)
    }
}

fn block_edge_labels(block: &opengrid_grid::StructuredBlock2, edge: Edge) -> Vec<usize> {
    let at = |i: usize, j: usize| block.point_labels[i * block.nj + j];
    match edge {
        Edge::IMin => (0..block.nj).map(|j| at(0, j)).collect(),
        Edge::IMax => (0..block.nj).map(|j| at(block.ni - 1, j)).collect(),
        Edge::JMin => (0..block.ni).map(|i| at(i, 0)).collect(),
        Edge::JMax => (0..block.ni).map(|i| at(i, block.nj - 1)).collect(),
    }
}

fn segment(first: usize, second: usize) -> [usize; 2] {
    if first < second {
        [first, second]
    } else {
        [second, first]
    }
}

fn section_block_zones(section: &SectionMesh) -> Result<Vec<CgnsStructuredZone>, MeshIoError> {
    let mut boundary_of = HashMap::<[usize; 2], &str>::new();
    for (name, edges) in &section.boundaries {
        for edge in edges {
            boundary_of.insert(segment(edge[0], edge[1]), name);
        }
    }
    let edges = section
        .blocks
        .iter()
        .map(|block| {
            Edge::ALL
                .iter()
                .map(|edge| block_edge_labels(block, *edge))
                .collect::<Vec<_>>()
        })
        .collect::<Vec<_>>();
    let mut sharing = HashMap::<[usize; 2], Vec<(usize, usize, usize)>>::new();
    for (block, block_edges) in edges.iter().enumerate() {
        for (edge, labels) in block_edges.iter().enumerate() {
            for position in 0..labels.len().saturating_sub(1) {
                sharing
                    .entry(segment(labels[position], labels[position + 1]))
                    .or_default()
                    .push((block, edge, position));
            }
        }
    }
    let mut zones = Vec::with_capacity(section.blocks.len());
    for (block_index, block) in section.blocks.iter().enumerate() {
        if !valid_name(&block.name) {
            return Err(invalid(format!(
                "block name {:?} is not a CGNS name",
                block.name
            )));
        }
        let size = [block.ni, block.nj];
        let mut points = Vec::with_capacity(block.ni * block.nj);
        for j in 0..block.nj {
            for i in 0..block.ni {
                let point = section.points[block.point_labels[i * block.nj + j]];
                points.push(Point3::new(point[0], point[1], 0.0));
            }
        }
        let mut boundaries = Vec::new();
        let mut interfaces = Vec::new();
        let mut boundary_runs = BTreeMap::<String, usize>::new();
        for (edge_index, edge) in Edge::ALL.iter().copied().enumerate() {
            let labels = &edges[block_index][edge_index];
            #[derive(PartialEq)]
            enum Partner {
                Boundary(String),
                Block(usize, usize),
            }
            let partner_of = |position: usize| -> Result<Partner, MeshIoError> {
                let key = segment(labels[position], labels[position + 1]);
                let others = sharing[&key]
                    .iter()
                    .filter(|other| **other != (block_index, edge_index, position))
                    .collect::<Vec<_>>();
                match (boundary_of.get(&key), others.as_slice()) {
                    (Some(name), []) => Ok(Partner::Boundary(name.to_string())),
                    (None, [other]) => Ok(Partner::Block(other.0, other.1)),
                    _ => Err(invalid(format!(
                        "block {} edge segment {key:?} is neither one boundary nor one interface",
                        block.name
                    ))),
                }
            };
            let mut position = 0;
            while position + 1 < labels.len() {
                let partner = partner_of(position)?;
                let start = position;
                while position + 1 < labels.len() && partner_of(position)? == partner {
                    position += 1;
                }
                let range = [edge.vertex(start, size), edge.vertex(position, size)];
                match partner {
                    Partner::Boundary(name) => {
                        let count = boundary_runs.entry(name.clone()).or_default();
                        *count += 1;
                        boundaries.push(CgnsStructuredBoundary {
                            bc_type: section_bc_type(&name),
                            name: if *count == 1 {
                                name
                            } else {
                                format!("{name}_{count}")
                            },
                            range,
                        });
                    }
                    Partner::Block(donor, donor_edge_index) => {
                        let donor_block = &section.blocks[donor];
                        let donor_edge = Edge::ALL[donor_edge_index];
                        let donor_labels = &edges[donor][donor_edge_index];
                        // Locate the run on the donor edge by its shared segments, not by vertex
                        // labels: a periodic block's edge repeats its seam vertex.
                        let donor_segment = |at: usize| {
                            let key = segment(labels[at], labels[at + 1]);
                            sharing[&key]
                                .iter()
                                .find(|other| **other != (block_index, edge_index, at))
                                .expect("an interface segment has one partner")
                                .2
                        };
                        let (first, last) = (donor_segment(start), donor_segment(position - 1));
                        let (begin, end) = if donor_labels[first] == labels[start] {
                            (first, last + 1)
                        } else {
                            (first + 1, last)
                        };
                        let donor_size = [donor_block.ni, donor_block.nj];
                        let (normal, tangent) = edge.axes();
                        let (donor_normal, donor_tangent) = donor_edge.axes();
                        let normal_sign = if edge.is_max() == !donor_edge.is_max() {
                            1
                        } else {
                            -1
                        };
                        let tangent_sign = if end > begin { 1 } else { -1 };
                        let mut transform = [0; 2];
                        transform[(normal - 1) as usize] = normal_sign * donor_normal;
                        transform[(tangent - 1) as usize] = tangent_sign * donor_tangent;
                        interfaces.push(CgnsInterface {
                            name: format!("Interface{:02}", interfaces.len() + 1),
                            donor: donor_block.name.clone(),
                            range,
                            donor_range: [
                                donor_edge.vertex(begin, donor_size),
                                donor_edge.vertex(end, donor_size),
                            ],
                            transform,
                        });
                    }
                }
            }
            debug_assert_eq!(labels.len(), edge.length(size));
        }
        zones.push(CgnsStructuredZone {
            name: block.name.clone(),
            size,
            points,
            boundaries,
            interfaces,
        });
    }
    Ok(zones)
}

struct Node(Group);

impl Node {
    fn child(&self, name: &str, label: &str, kind: &str) -> Result<Node, MeshIoError> {
        if name.len() > 32 || label.len() > 32 {
            return Err(invalid(format!(
                "CGNS name or label too long: {name:?} {label:?}"
            )));
        }
        let group = self
            .0
            .create_group_builder()
            .obj_track_times(false)
            .with_gcpl(|gcpl| gcpl.link_creation_order(LinkCreationOrder::Indexed))
            .create(name)
            .map_err(hdf5_error)?;
        let text = |value: &str| {
            FixedAscii::<33>::from_ascii(value.as_bytes())
                .map_err(|error| invalid(error.to_string()))
        };
        group
            .new_attr::<FixedAscii<33>>()
            .create("name")
            .and_then(|attr| attr.write_scalar(&text(name).expect("checked length")))
            .map_err(hdf5_error)?;
        group
            .new_attr::<FixedAscii<33>>()
            .create("label")
            .and_then(|attr| attr.write_scalar(&text(label).expect("checked length")))
            .map_err(hdf5_error)?;
        group
            .new_attr::<FixedAscii<3>>()
            .create("type")
            .and_then(|attr| {
                attr.write_scalar(
                    &FixedAscii::<3>::from_ascii(kind.as_bytes()).expect("two-letter data type"),
                )
            })
            .map_err(hdf5_error)?;
        group
            .new_attr::<i32>()
            .shape(1)
            .create("flags")
            .and_then(|attr| attr.write(&[1]))
            .map_err(hdf5_error)?;
        Ok(Node(group))
    }

    /// The node's ` data` array; `shape` is the HDF5 (C-order) shape, the
    /// reverse of the SIDS (Fortran-order) dimensions.
    fn data<T: H5Type>(&self, shape: &[usize], values: &[T]) -> Result<(), MeshIoError> {
        dataset(&self.0, " data", shape, values)
    }

    /// The node's 1-D ` data` array of `count` values, `blocks(write)` calling
    /// `write(offset, values)` for consecutive hyperslabs, so the array is never held whole.
    fn data_blocks<T: H5Type>(
        &self,
        count: usize,
        blocks: impl FnOnce(
            &mut dyn FnMut(usize, &[T]) -> Result<(), MeshIoError>,
        ) -> Result<(), MeshIoError>,
    ) -> Result<(), MeshIoError> {
        let dataset = self
            .0
            .new_dataset::<T>()
            .obj_track_times(false)
            .shape(&[count][..])
            .create(" data")
            .map_err(hdf5_error)?;
        if count == 0 {
            let empty: &[T] = &[];
            return dataset.write_raw(empty).map_err(hdf5_error);
        }
        blocks(&mut |offset, values| {
            dataset
                .write_slice(values, offset..offset + values.len())
                .map_err(hdf5_error)
        })
    }

    fn text(&self, value: &str) -> Result<(), MeshIoError> {
        self.data(&[value.len()], &characters(value))
    }

    fn leaf_text(&self, name: &str, label: &str, value: &str) -> Result<(), MeshIoError> {
        self.child(name, label, "C1")?.text(value)
    }
}

fn characters(value: &str) -> Vec<i8> {
    value.bytes().map(|byte| byte as i8).collect()
}

fn dataset<T: H5Type>(
    group: &Group,
    name: &str,
    shape: &[usize],
    values: &[T],
) -> Result<(), MeshIoError> {
    group
        .new_dataset::<T>()
        .obj_track_times(false)
        .shape(shape)
        .create(name)
        .and_then(|dataset| dataset.write_raw(values))
        .map_err(hdf5_error)
}

fn write_coordinates(node: &Node, points: &[Point3], shape: &[usize]) -> Result<(), MeshIoError> {
    let coordinates = node.child("GridCoordinates", "GridCoordinates_t", "MT")?;
    for (name, component) in [("CoordinateX", 0), ("CoordinateY", 1), ("CoordinateZ", 2)] {
        let value = |point: &Point3| [point.x, point.y, point.z][component];
        let array = coordinates.child(name, "DataArray_t", "R8")?;
        if let [count] = shape {
            array.data_blocks::<f64>(*count, |write| {
                let mut values = Vec::with_capacity(BLOCK_VALUES);
                for (index, block) in points.chunks(BLOCK_VALUES).enumerate() {
                    values.clear();
                    values.extend(block.iter().map(value));
                    write(index * BLOCK_VALUES, &values)?;
                }
                Ok(())
            })?;
        } else {
            array.data(shape, &points.iter().map(value).collect::<Vec<_>>())?;
        }
    }
    Ok(())
}

fn range_values(range: &IndexRange2) -> Vec<i64> {
    range.iter().flatten().map(|value| *value as i64).collect()
}

fn write_unstructured(base: &Node, zone: &CgnsUnstructuredZone) -> Result<(), MeshIoError> {
    let node = base.child(&zone.name, "Zone_t", "I8")?;
    node.data(
        &[3, 1],
        &[zone.points.len() as i64, zone.cells.len() as i64, 0],
    )?;
    node.leaf_text("ZoneType", "ZoneType_t", "Unstructured")?;
    write_coordinates(&node, &zone.points, &[zone.points.len()])?;
    let mut next = 1_i64;
    let mut section = |name: &str, cells: &CgnsCells| -> Result<[i64; 2], MeshIoError> {
        let elements = node.child(name, "Elements_t", "I4")?;
        elements.data(&[2], &[cells.element_type(), 0])?;
        let range = [next, next + cells.len() as i64 - 1];
        elements
            .child("ElementRange", "IndexRange_t", "I8")?
            .data(&[2], &range)?;
        elements
            .child("ElementConnectivity", "DataArray_t", "I8")?
            .data_blocks::<i64>(cells.len() * cells.nodes_per_element(), |write| {
                cells.connectivity_blocks(write)
            })?;
        next += cells.len() as i64;
        Ok(range)
    };
    section("GridElements", &zone.cells)?;
    let mut ranges = Vec::with_capacity(zone.boundaries.len());
    for boundary in &zone.boundaries {
        ranges.push(section(&boundary.name, &boundary.faces)?);
    }
    let zone_bc = node.child("ZoneBC", "ZoneBC_t", "MT")?;
    let location = if matches!(zone.cells, CgnsCells::Quad4(_)) {
        "EdgeCenter"
    } else {
        "FaceCenter"
    };
    for (boundary, range) in zone.boundaries.iter().zip(ranges) {
        let bc = zone_bc.child(&boundary.name, "BC_t", "C1")?;
        bc.text(boundary.bc_type.name())?;
        bc.leaf_text("GridLocation", "GridLocation_t", location)?;
        let elements = (range[0]..=range[1]).collect::<Vec<_>>();
        bc.child("PointList", "IndexArray_t", "I8")?
            .data(&[elements.len(), 1], &elements)?;
    }
    Ok(())
}

fn write_structured(base: &Node, zone: &CgnsStructuredZone) -> Result<(), MeshIoError> {
    let node = base.child(&zone.name, "Zone_t", "I8")?;
    let [ni, nj] = zone.size;
    node.data(
        &[3, 2],
        &[ni as i64, nj as i64, ni as i64 - 1, nj as i64 - 1, 0, 0],
    )?;
    node.leaf_text("ZoneType", "ZoneType_t", "Structured")?;
    write_coordinates(&node, &zone.points, &[nj, ni])?;
    if !zone.boundaries.is_empty() {
        let zone_bc = node.child("ZoneBC", "ZoneBC_t", "MT")?;
        for boundary in &zone.boundaries {
            let bc = zone_bc.child(&boundary.name, "BC_t", "C1")?;
            bc.text(boundary.bc_type.name())?;
            bc.child("PointRange", "IndexRange_t", "I8")?
                .data(&[2, 2], &range_values(&boundary.range))?;
        }
    }
    if !zone.interfaces.is_empty() {
        let connectivity = node.child("ZoneGridConnectivity", "ZoneGridConnectivity_t", "MT")?;
        for interface in &zone.interfaces {
            let link = connectivity.child(&interface.name, "GridConnectivity1to1_t", "C1")?;
            link.text(&interface.donor)?;
            link.child("Transform", "int[IndexDimension]", "I4")?
                .data(&[2], &interface.transform)?;
            link.child("PointRange", "IndexRange_t", "I8")?
                .data(&[2, 2], &range_values(&interface.range))?;
            link.child("PointRangeDonor", "IndexRange_t", "I8")?
                .data(&[2, 2], &range_values(&interface.donor_range))?;
        }
    }
    Ok(())
}

/// Write the bases as one CGNS/HDF5 file (metres).
#[instrument(level = "info", skip_all, fields(stage = "write_cgns"))]
pub fn write_cgns(bases: &[CgnsBase], path: impl AsRef<Path>) -> Result<WriteRecord, MeshIoError> {
    let path = path.as_ref();
    for base in bases {
        base.validate()?;
    }
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|source| MeshIoError::Write {
            path: parent.to_path_buf(),
            source,
        })?;
    }
    {
        let file = hdf5::File::with_options()
            // No flock: a child process spawned meanwhile inherits HDF5's
            // descriptor and would hold the lock after this file is closed.
            .with_fapl(|fapl| {
                fapl.fclose_degree(FileCloseDegree::Strong)
                    .file_locking(false)
            })
            .with_fcpl(|fcpl| {
                fcpl.obj_track_times(false)
                    .link_creation_order(LinkCreationOrder::Indexed)
            })
            .create(path)
            .map_err(hdf5_error)?;
        let root: &Group = &file;
        for (key, value) in [
            ("name", "HDF5 MotherNode"),
            ("label", "Root Node of HDF5 File"),
        ] {
            root.new_attr::<FixedAscii<33>>()
                .create(key)
                .and_then(|attr| {
                    attr.write_scalar(
                        &FixedAscii::<33>::from_ascii(value.as_bytes()).expect("short"),
                    )
                })
                .map_err(hdf5_error)?;
        }
        root.new_attr::<FixedAscii<3>>()
            .create("type")
            .and_then(|attr| attr.write_scalar(&FixedAscii::<3>::from_ascii(b"MT").expect("short")))
            .map_err(hdf5_error)?;
        dataset(root, " format", &[14], &characters("IEEE_LITTLE_32"))?;
        let (major, minor, release) = hdf5::library_version();
        let mut version = characters(&format!("HDF5 Version {major}.{minor}.{release}"));
        version.resize(33, 0);
        dataset(root, " hdf5version", &[33], &version)?;
        let root = Node(root.clone());
        root.child("CGNSLibraryVersion", "CGNSLibraryVersion_t", "R4")?
            .data(&[1], &[CGNS_VERSION])?;
        for base in bases {
            let node = root.child(&base.name, "CGNSBase_t", "I4")?;
            node.data(
                &[2],
                &[base.cell_dimension as i32, base.physical_dimension as i32],
            )?;
            for zone in &base.zones {
                match zone {
                    CgnsZone::Unstructured(zone) => write_unstructured(&node, zone)?,
                    CgnsZone::Structured(zone) => write_structured(&node, zone)?,
                }
            }
        }
        drop(root);
        file.flush().map_err(hdf5_error)?;
        file.close().map_err(hdf5_error)?;
    }
    record_files(
        "cgns-hdf5-sids",
        ExportUnit::Metre,
        &BTreeMap::from([(file_name(path)?, path.to_path_buf())]),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fixtures::{annular_sector, synthetic_section};
    use tempfile::tempdir;

    fn text(group: &Group, attribute: &str) -> String {
        group
            .attr(attribute)
            .unwrap()
            .read_scalar::<FixedAscii<33>>()
            .unwrap()
            .as_str()
            .to_string()
    }

    fn values<T: H5Type>(file: &hdf5::File, path: &str) -> Vec<T> {
        file.dataset(&format!("{path}/ data"))
            .unwrap()
            .read_raw::<T>()
            .unwrap()
    }

    fn characters_at(file: &hdf5::File, path: &str) -> String {
        values::<i8>(file, path)
            .into_iter()
            .map(|byte| byte as u8 as char)
            .collect()
    }

    #[test]
    fn hex_connectivity_writes_whole_cells_and_the_last_partial_slab() {
        let full = 4 * BLOCK_VALUES;
        let cells: Vec<_> = (0..=full / 8)
            .map(|cell| std::array::from_fn(|node| 8 * cell + node))
            .collect();
        let mut slabs = Vec::new();
        CgnsCells::Hexa8(Cow::Borrowed(&cells))
            .connectivity_blocks(|offset, values| {
                assert!(
                    values
                        .iter()
                        .enumerate()
                        .all(|(i, &v)| v == (offset + i + 1) as i64)
                );
                slabs.push((offset, values.len()));
                Ok(())
            })
            .unwrap();
        assert_eq!(slabs, [(0, full), (full, 8)]);
    }

    #[test]
    fn hexahedral_zone_reads_back_through_hdf5_with_identical_connectivity() {
        let sector = annular_sector([3, 4, 5]);
        let directory = tempdir().unwrap();
        let path = directory.path().join("mesh.cgns");
        let record = write_cgns(&[CgnsBase::from_hex("Base", &sector).unwrap()], &path).unwrap();
        let file = hdf5::File::open(&path).unwrap();
        assert_eq!(text(&file, "label"), "Root Node of HDF5 File");
        assert_eq!(
            values::<f32>(&file, "CGNSLibraryVersion"),
            vec![CGNS_VERSION]
        );
        assert_eq!(values::<i32>(&file, "Base"), vec![3, 3]);
        let zone = file.group("Base/Zone1").unwrap();
        assert_eq!(text(&zone, "label"), "Zone_t");
        assert_eq!(
            values::<i64>(&file, "Base/Zone1"),
            vec![sector.points.len() as i64, 60, 0]
        );
        assert_eq!(characters_at(&file, "Base/Zone1/ZoneType"), "Unstructured");
        let x = values::<f64>(&file, "Base/Zone1/GridCoordinates/CoordinateX");
        assert_eq!(
            x,
            sector
                .points
                .iter()
                .map(|point| point.x)
                .collect::<Vec<_>>()
        );
        assert_eq!(values::<i32>(&file, "Base/Zone1/GridElements"), vec![17, 0]);
        let connectivity = values::<i64>(&file, "Base/Zone1/GridElements/ElementConnectivity");
        let expected = sector
            .cells
            .iter()
            .flatten()
            .map(|node| *node as i64 + 1)
            .collect::<Vec<_>>();
        assert_eq!(connectivity, expected);
        let faces = sector.faces().unwrap();
        let mut next = 61_i64;
        for (patch, members) in sector.patches.iter().zip(&faces) {
            let base = format!("Base/Zone1/{}", patch.name);
            let range = values::<i64>(&file, &format!("{base}/ElementRange"));
            assert_eq!(range, vec![next, next + members.len() as i64 - 1]);
            let quads = values::<i64>(&file, &format!("{base}/ElementConnectivity"));
            let written = members
                .iter()
                .flat_map(|(_, vertices)| vertices.map(|node| node as i64 + 1))
                .collect::<Vec<_>>();
            assert_eq!(quads, written);
            let bc = format!("Base/Zone1/ZoneBC/{}", patch.name);
            assert_eq!(
                characters_at(&file, &bc),
                CgnsBcType::of(&patch.kind).name()
            );
            assert_eq!(
                characters_at(&file, &format!("{bc}/GridLocation")),
                "FaceCenter"
            );
            assert_eq!(
                values::<i64>(&file, &format!("{bc}/PointList")),
                (range[0]..=range[1]).collect::<Vec<_>>()
            );
            next = range[1] + 1;
        }
        let again = directory.path().join("again.cgns");
        let repeated = write_cgns(&[CgnsBase::from_hex("Base", &sector).unwrap()], &again).unwrap();
        assert_eq!(record.files["mesh.cgns"], repeated.files["again.cgns"]);
    }

    #[test]
    fn section_blocks_are_structured_zones_with_reciprocal_one_to_one_interfaces() {
        let (_, section) = synthetic_section();
        let base = CgnsBase::from_section_blocks("Blocks", &section).unwrap();
        assert_eq!(base.zones.len(), section.blocks.len());
        let zones = base
            .zones
            .iter()
            .map(|zone| match zone {
                CgnsZone::Structured(zone) => (zone.name.clone(), zone),
                CgnsZone::Unstructured(_) => unreachable!(),
            })
            .collect::<BTreeMap<_, _>>();
        let at = |zone: &CgnsStructuredZone, index: [usize; 2]| {
            zone.points[(index[1] - 1) * zone.size[0] + index[0] - 1]
        };
        let mut interfaces = 0;
        let mut boundary_vertices = BTreeMap::<String, usize>::new();
        for zone in zones.values() {
            for boundary in &zone.boundaries {
                let span = (boundary.range[1][0] - boundary.range[0][0])
                    + (boundary.range[1][1] - boundary.range[0][1]);
                *boundary_vertices
                    .entry(boundary.name.split('_').next().unwrap().to_string())
                    .or_default() += span;
            }
            for interface in &zone.interfaces {
                interfaces += 1;
                let donor = zones[&interface.donor];
                for corner in 0..2 {
                    let mine = at(zone, interface.range[corner]);
                    let theirs = at(donor, interface.donor_range[corner]);
                    assert_eq!(mine, theirs);
                }
                // The reciprocal interface pairs the same corners, possibly listed in reverse.
                assert!(
                    donor.interfaces.iter().any(|back| {
                        back.donor == zone.name
                            && (0..2).all(|c| {
                                (0..2).any(|d| {
                                    back.range[d] == interface.donor_range[c]
                                        && back.donor_range[d] == interface.range[c]
                                })
                            })
                    }),
                    "{} -> {:?}; donor has {:?}",
                    zone.name,
                    interface,
                    donor.interfaces
                );
                let normal = interface
                    .transform
                    .iter()
                    .map(|value| value.abs())
                    .collect::<std::collections::BTreeSet<_>>();
                assert_eq!(normal.len(), 2);
            }
        }
        assert!(interfaces > 0);
        for (name, edges) in &section.boundaries {
            assert_eq!(boundary_vertices[name], edges.len(), "{name}");
        }
        let directory = tempdir().unwrap();
        write_cgns(&[base], directory.path().join("blocks.cgns")).unwrap();
        let file = hdf5::File::open(directory.path().join("blocks.cgns")).unwrap();
        let first = &section.blocks[0];
        assert_eq!(
            values::<i64>(&file, &format!("Blocks/{}", first.name)),
            vec![
                first.ni as i64,
                first.nj as i64,
                first.ni as i64 - 1,
                first.nj as i64 - 1,
                0,
                0
            ]
        );
        let shape = file
            .dataset(&format!(
                "Blocks/{}/GridCoordinates/CoordinateX/ data",
                first.name
            ))
            .unwrap()
            .shape();
        assert_eq!(shape, vec![first.nj, first.ni]);
    }

    #[test]
    fn section_quads_are_one_unstructured_zone_with_edge_boundaries() {
        let (_, section) = synthetic_section();
        let base = CgnsBase::from_section("Base", &section).unwrap();
        let directory = tempdir().unwrap();
        let path = directory.path().join("mesh.cgns");
        write_cgns(&[base], &path).unwrap();
        let file = hdf5::File::open(&path).unwrap();
        assert_eq!(values::<i32>(&file, "Base"), vec![2, 3]);
        assert_eq!(values::<i32>(&file, "Base/Zone1/GridElements"), vec![7, 0]);
        assert_eq!(
            characters_at(&file, "Base/Zone1/ZoneBC/blade/GridLocation"),
            "EdgeCenter"
        );
        assert_eq!(
            values::<i64>(&file, "Base/Zone1/blade/ElementConnectivity").len(),
            2 * section.boundaries["blade"].len()
        );
    }
}
