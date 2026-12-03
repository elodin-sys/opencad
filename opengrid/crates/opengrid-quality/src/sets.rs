//! Failed and noted sets as reports and manifests record them (NFR-5): the count, the SHA-256 of
//! the canonical encoding and the few worst members with their locators. The labels stay with the
//! report in memory (serde skips them) and are written beside a manifest only on request, as bulk
//! evidence.

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::{RowCell, label_sha256};

/// How many of its worst members a set's record keeps.
pub const WORST_MEMBERS: usize = 3;

/// One failed or noted set.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SetRecord {
    pub count: usize,
    /// SHA-256 of the labels in ascending order, each a little-endian u64: the data bytes of the
    /// set's bulk-evidence array (the empty set hashes no bytes, `e3b0c442…b855`).
    pub sha256: String,
    /// At most [`WORST_MEMBERS`] members, the worst first (equal values by label); none for a set
    /// without one metric.
    pub worst: Vec<SetMember>,
}

impl SetRecord {
    /// The record of `labels` without worst members.
    pub fn of(labels: &[usize]) -> Self {
        Self {
            count: labels.len(),
            sha256: label_sha256(labels),
            worst: Vec::new(),
        }
    }
}

/// One of a set's worst members.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct SetMember {
    /// Its cell or face label in the poly view (the written polyMesh's numbering).
    pub label: usize,
    /// Its value in the units of the set's metric summary.
    pub value: Option<f64>,
    /// Its cells in the mesh's template (a face: its owner, then its neighbour); empty for a bare
    /// polyMesh.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub cells: Vec<MemberCell>,
}

/// A member's cell located in the mesh's template.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
#[serde(untagged)]
pub enum MemberCell {
    /// A row cell: its layer, span (and gap) fraction and site.
    Row(RowCell),
    /// A section cell: its block.
    Section { cell: usize, block: String },
}

/// The [`WORST_MEMBERS`] smallest `(key, label)` pairs pushed, smallest first (`total_cmp`, then
/// label): a set's worst members as the audit folds its rows.
#[derive(Debug, Clone, Default)]
pub(crate) struct Worst {
    members: Vec<(f64, usize)>,
}

impl Worst {
    #[inline]
    pub(crate) fn push(&mut self, label: usize, key: f64) {
        let entry = (key, label);
        let precedes =
            |a: &(f64, usize), b: &(f64, usize)| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)).is_lt();
        if let Some(last) = self.members.get(WORST_MEMBERS - 1) {
            if !precedes(&entry, last) {
                return;
            }
            self.members.pop();
        }
        let at = self
            .members
            .partition_point(|member| precedes(member, &entry));
        self.members.insert(at, entry);
    }

    /// The members as `(label, key)`, worst first.
    pub(crate) fn members(&self) -> impl Iterator<Item = (usize, f64)> + '_ {
        self.members.iter().map(|(key, label)| (*label, *key))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_tracker_keeps_the_smallest_keys_with_ties_by_label_whatever_the_order() {
        let pushes = [
            (9, 0.5),
            (2, 0.25),
            (7, -1.0),
            (4, 0.25),
            (1, f64::INFINITY),
            (3, 0.25),
            (8, -1.0),
            (0, 2.0),
        ];
        let mut expected: Vec<(f64, usize)> = pushes.iter().map(|(l, k)| (*k, *l)).collect();
        expected.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)));
        let expected: Vec<(usize, f64)> = expected
            .into_iter()
            .take(WORST_MEMBERS)
            .map(|(k, l)| (l, k))
            .collect();
        for order in [
            [0, 1, 2, 3, 4, 5, 6, 7],
            [7, 6, 5, 4, 3, 2, 1, 0],
            [3, 7, 0, 5, 1, 6, 2, 4],
        ] {
            let mut worst = Worst::default();
            for index in order {
                let (label, key) = pushes[index];
                worst.push(label, key);
            }
            assert_eq!(worst.members().collect::<Vec<_>>(), expected, "{order:?}");
        }
        assert_eq!(expected, vec![(7, -1.0), (8, -1.0), (2, 0.25)]);
    }

    #[test]
    fn a_record_of_labels_hashes_them_ascending_as_u64() {
        let record = SetRecord::of(&[5, 1, 3]);
        assert_eq!(record.count, 3);
        let mut bytes = Vec::new();
        for label in [1_u64, 3, 5] {
            bytes.extend_from_slice(&label.to_le_bytes());
        }
        use sha2::{Digest, Sha256};
        assert_eq!(record.sha256, hex::encode(Sha256::digest(&bytes)));
        assert_eq!(
            SetRecord::of(&[]).sha256,
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
    }
}
