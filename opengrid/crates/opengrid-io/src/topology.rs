//! The compact connectivity of a poly view: labels in 32 bits wherever every label of the mesh fits
//! (the wide 64-bit layout is the checked fallback, never a truncation), faces as fixed-arity quads
//! when every face is a quad, and data two views hold in common behind one shared allocation.

use std::borrow::Cow;
use std::fmt::Debug;
use std::hash::Hash;
use std::ops::{Deref, DerefMut};
use std::sync::Arc;

use schemars::{JsonSchema, Schema, SchemaGenerator};
use serde::{Deserialize, Deserializer, Serialize, Serializer};

/// A stored point, face or cell label.
pub trait Label: Copy + Ord + Hash + Debug + Default + Send + Sync + 'static {
    /// The largest label the type stores.
    const MAX: usize;
    fn index(self) -> usize;
    /// `index` as a label; callers have checked `index <= MAX`.
    fn from_index(index: usize) -> Self;
    /// The connectivity of this width.
    fn connectivity(topology: Topology<Self>) -> Connectivity;
}

impl Label for u32 {
    const MAX: usize = u32::MAX as usize;

    #[inline(always)]
    fn index(self) -> usize {
        self as usize
    }

    #[inline(always)]
    fn from_index(index: usize) -> Self {
        debug_assert!(index <= <Self as Label>::MAX);
        index as u32
    }

    fn connectivity(topology: Topology<Self>) -> Connectivity {
        Connectivity::Narrow(topology)
    }
}

impl Label for usize {
    const MAX: usize = usize::MAX;

    #[inline(always)]
    fn index(self) -> usize {
        self
    }

    #[inline(always)]
    fn from_index(index: usize) -> Self {
        index
    }

    fn connectivity(topology: Topology<Self>) -> Connectivity {
        Connectivity::Wide(topology)
    }
}

/// Face vertex lists.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FaceList<L> {
    /// Every face a quad (hexahedral meshes): four labels per face and no row index.
    Quads(Vec<[L; 4]>),
    /// Faces of any arity in compressed rows: face `f` is `labels[starts[f]..starts[f + 1]]`.
    Polygons { starts: Vec<usize>, labels: Vec<L> },
}

impl<L: Label> FaceList<L> {
    pub fn len(&self) -> usize {
        match self {
            Self::Quads(quads) => quads.len(),
            Self::Polygons { starts, .. } => starts.len().saturating_sub(1),
        }
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    #[inline(always)]
    pub fn get(&self, face: usize) -> &[L] {
        match self {
            Self::Quads(quads) => &quads[face],
            Self::Polygons { starts, labels } => &labels[starts[face]..starts[face + 1]],
        }
    }

    pub fn iter(&self) -> impl ExactSizeIterator<Item = &[L]> + '_ {
        (0..self.len()).map(|face| self.get(face))
    }

    /// Compressed rows, as quads when every row has four labels.
    pub fn from_rows(starts: Vec<usize>, labels: Vec<L>) -> Self {
        if starts.windows(2).all(|row| row[1] - row[0] == 4) {
            let (quads, _) = labels.as_chunks::<4>();
            return Self::Quads(quads.to_vec());
        }
        Self::Polygons { starts, labels }
    }

    /// The faces of `lists`, as quads when every list has four labels.
    fn from_lists<'a>(lists: impl ExactSizeIterator<Item = &'a [usize]> + Clone) -> Self {
        if lists.clone().all(|face| face.len() == 4) {
            return Self::Quads(
                lists
                    .map(|face| std::array::from_fn(|corner| L::from_index(face[corner])))
                    .collect(),
            );
        }
        let mut starts = Vec::with_capacity(lists.len() + 1);
        let mut labels = Vec::new();
        starts.push(0);
        for face in lists {
            labels.extend(face.iter().map(|label| L::from_index(*label)));
            starts.push(labels.len());
        }
        Self::Polygons { starts, labels }
    }
}

/// The faces, owners and neighbours of a poly view in one label width.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Topology<L> {
    pub faces: FaceList<L>,
    pub owner: Vec<L>,
    pub neighbour: Vec<L>,
}

impl<L: Label> Topology<L> {
    /// One more than the largest owner or neighbour label; zero without faces.
    pub fn cell_count(&self) -> usize {
        self.owner
            .iter()
            .chain(&self.neighbour)
            .max()
            .map_or(0, |largest| largest.index() + 1)
    }
}

/// The connectivity of a poly view: 32-bit labels when every face label, owner, neighbour and the
/// face count fit, 64-bit otherwise.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Connectivity {
    Narrow(Topology<u32>),
    Wide(Topology<usize>),
}

/// `$body` with `$topology` bound to the mesh's `Topology<L>` in its stored width, once per width.
#[macro_export]
macro_rules! with_topology {
    ($connectivity:expr, |$topology:ident| $body:expr) => {
        match $connectivity {
            $crate::Connectivity::Narrow($topology) => $body,
            $crate::Connectivity::Wide($topology) => $body,
        }
    };
}

impl Connectivity {
    /// Whether every one of `labels` (and `count`, the face count) fits a 32-bit label.
    pub fn fits_narrow(largest_label: usize, faces: usize) -> bool {
        largest_label <= u32::MAX as usize && faces <= u32::MAX as usize
    }

    /// The layout of nested face lists: quads when every face has four vertices, 32-bit labels when
    /// they fit. Nothing is validated here.
    pub fn from_lists(faces: &[Vec<usize>], owner: &[usize], neighbour: &[usize]) -> Self {
        let largest = faces
            .iter()
            .flatten()
            .chain(owner)
            .chain(neighbour)
            .copied()
            .max()
            .unwrap_or(0);
        let lists = faces.iter().map(Vec::as_slice);
        if Self::fits_narrow(largest, faces.len()) {
            Self::Narrow(Topology {
                faces: FaceList::from_lists(lists),
                owner: owner.iter().map(|cell| *cell as u32).collect(),
                neighbour: neighbour.iter().map(|cell| *cell as u32).collect(),
            })
        } else {
            Self::Wide(Topology {
                faces: FaceList::from_lists(lists),
                owner: owner.to_vec(),
                neighbour: neighbour.to_vec(),
            })
        }
    }

    /// `topology` narrowed to 32-bit labels when they fit.
    pub fn from_wide(topology: Topology<usize>) -> Self {
        let largest = match &topology.faces {
            FaceList::Quads(quads) => quads.iter().flatten().copied().max(),
            FaceList::Polygons { labels, .. } => labels.iter().copied().max(),
        }
        .into_iter()
        .chain(topology.owner.iter().copied().max())
        .chain(topology.neighbour.iter().copied().max())
        .max()
        .unwrap_or(0);
        if !Self::fits_narrow(largest, topology.faces.len()) {
            return Self::Wide(topology);
        }
        let narrow = |labels: Vec<usize>| labels.into_iter().map(|label| label as u32).collect();
        Self::Narrow(Topology {
            faces: match topology.faces {
                FaceList::Quads(quads) => FaceList::Quads(
                    quads
                        .into_iter()
                        .map(|quad| quad.map(|v| v as u32))
                        .collect(),
                ),
                FaceList::Polygons { starts, labels } => FaceList::Polygons {
                    starts,
                    labels: narrow(labels),
                },
            },
            owner: narrow(topology.owner),
            neighbour: narrow(topology.neighbour),
        })
    }

    /// The same connectivity in the 64-bit layout.
    pub fn widened(&self) -> Self {
        let wide = |labels: &[u32]| labels.iter().map(|label| *label as usize).collect();
        match self {
            Self::Wide(_) => self.clone(),
            Self::Narrow(topology) => Self::Wide(Topology {
                faces: match &topology.faces {
                    FaceList::Quads(quads) => {
                        FaceList::Quads(quads.iter().map(|quad| quad.map(|v| v as usize)).collect())
                    }
                    FaceList::Polygons { starts, labels } => FaceList::Polygons {
                        starts: starts.clone(),
                        labels: wide(labels),
                    },
                },
                owner: wide(&topology.owner),
                neighbour: wide(&topology.neighbour),
            }),
        }
    }

    pub fn is_narrow(&self) -> bool {
        matches!(self, Self::Narrow(_))
    }

    pub fn face_count(&self) -> usize {
        with_topology!(self, |topology| topology.faces.len())
    }

    pub fn internal_face_count(&self) -> usize {
        with_topology!(self, |topology| topology.neighbour.len())
    }

    pub fn owner_count(&self) -> usize {
        with_topology!(self, |topology| topology.owner.len())
    }

    pub fn cell_count(&self) -> usize {
        with_topology!(self, |topology| topology.cell_count())
    }

    #[inline]
    pub fn owner(&self, face: usize) -> usize {
        with_topology!(self, |topology| topology.owner[face].index())
    }

    #[inline]
    pub fn neighbour(&self, face: usize) -> usize {
        with_topology!(self, |topology| topology.neighbour[face].index())
    }

    #[inline]
    pub fn face(&self, face: usize) -> FaceLabels<'_> {
        match self {
            Self::Narrow(topology) => FaceLabels::Narrow(topology.faces.get(face)),
            Self::Wide(topology) => FaceLabels::Wide(topology.faces.get(face)),
        }
    }
}

/// One face's vertex labels as stored, read as `usize`.
#[derive(Debug, Clone, Copy)]
pub enum FaceLabels<'a> {
    Narrow(&'a [u32]),
    Wide(&'a [usize]),
}

impl<'a> FaceLabels<'a> {
    pub fn len(&self) -> usize {
        match self {
            Self::Narrow(labels) => labels.len(),
            Self::Wide(labels) => labels.len(),
        }
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    #[inline]
    pub fn get(&self, vertex: usize) -> usize {
        match self {
            Self::Narrow(labels) => labels[vertex] as usize,
            Self::Wide(labels) => labels[vertex],
        }
    }

    pub fn iter(self) -> impl ExactSizeIterator<Item = usize> + 'a {
        (0..self.len()).map(move |vertex| self.get(vertex))
    }

    pub fn to_vec(&self) -> Vec<usize> {
        self.iter().collect()
    }

    pub fn contains(&self, label: usize) -> bool {
        self.iter().any(|vertex| vertex == label)
    }
}

/// Data one view lends another without a copy (a `HexMesh`'s points and cell zones in its poly
/// view): copy-on-write when mutated, serialized and described as `T`.
#[derive(Debug, Default)]
pub struct Shared<T>(Arc<T>);

impl<T> Shared<T> {
    pub fn new(value: T) -> Self {
        Self(Arc::new(value))
    }
}

impl<T: Clone> Shared<T> {
    /// The value, copied only when another view still holds it.
    pub fn into_inner(self) -> T {
        Arc::try_unwrap(self.0).unwrap_or_else(|shared| (*shared).clone())
    }
}

impl<T> Clone for Shared<T> {
    fn clone(&self) -> Self {
        Self(Arc::clone(&self.0))
    }
}

impl<T> Deref for Shared<T> {
    type Target = T;

    fn deref(&self) -> &T {
        &self.0
    }
}

impl<T: Clone> DerefMut for Shared<T> {
    fn deref_mut(&mut self) -> &mut T {
        Arc::make_mut(&mut self.0)
    }
}

impl<T> From<T> for Shared<T> {
    fn from(value: T) -> Self {
        Self::new(value)
    }
}

impl<T: PartialEq> PartialEq for Shared<T> {
    fn eq(&self, other: &Self) -> bool {
        *self.0 == *other.0
    }
}

impl<T: Serialize> Serialize for Shared<T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.0.serialize(serializer)
    }
}

impl<'de, T: Deserialize<'de>> Deserialize<'de> for Shared<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        T::deserialize(deserializer).map(Self::new)
    }
}

impl<T: JsonSchema> JsonSchema for Shared<T> {
    fn inline_schema() -> bool {
        T::inline_schema()
    }

    fn schema_name() -> Cow<'static, str> {
        T::schema_name()
    }

    fn schema_id() -> Cow<'static, str> {
        T::schema_id()
    }

    fn json_schema(generator: &mut SchemaGenerator) -> Schema {
        T::json_schema(generator)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn labels_narrow_only_when_every_label_and_the_face_count_fit() {
        let faces = vec![vec![0, 1, 2, 3], vec![1, 2, 3]];
        let narrow = Connectivity::from_lists(&faces, &[0, 0], &[1]);
        assert!(narrow.is_narrow());
        assert!(matches!(
            narrow,
            Connectivity::Narrow(Topology {
                faces: FaceList::Polygons { .. },
                ..
            })
        ));
        assert_eq!(narrow.face(1).to_vec(), vec![1, 2, 3]);
        assert_eq!(narrow.widened().face(0).to_vec(), vec![0, 1, 2, 3]);
        let quads = Connectivity::from_lists(&faces[..1], &[0], &[]);
        assert!(matches!(
            quads,
            Connectivity::Narrow(Topology {
                faces: FaceList::Quads(_),
                ..
            })
        ));
        let large = u32::MAX as usize + 1;
        let wide = Connectivity::from_lists(&[vec![0, 1, large, 3]], &[0], &[]);
        assert!(!wide.is_narrow());
        assert_eq!(wide.face(0).get(2), large);
        assert!(!Connectivity::from_lists(&faces, &[0, large], &[1]).is_narrow());
        assert!(Connectivity::fits_narrow(
            u32::MAX as usize,
            u32::MAX as usize
        ));
        assert!(!Connectivity::fits_narrow(0, u32::MAX as usize + 1));
        assert_eq!(
            Connectivity::from_wide(narrow.widened().into_wide()),
            narrow
        );
    }

    impl Connectivity {
        fn into_wide(self) -> Topology<usize> {
            match self {
                Self::Wide(topology) => topology,
                Self::Narrow(_) => unreachable!("widened above"),
            }
        }
    }

    #[test]
    fn shared_values_copy_on_write_and_serialize_as_the_value() {
        let first = Shared::new(vec![1, 2, 3]);
        let mut second = first.clone();
        assert!(std::ptr::eq(first.as_ptr(), second.as_ptr()));
        second.push(4);
        assert_eq!((first.len(), second.len()), (3, 4));
        assert_eq!(serde_json::to_string(&first).unwrap(), "[1,2,3]");
        let read: Shared<Vec<i32>> = serde_json::from_str("[5]").unwrap();
        assert_eq!(read.into_inner(), vec![5]);
    }
}
