//! The machine specification (FR-2, M7, D69): blade rows composed into a machine, one passage per
//! row (pitch-changing), a common sector or the full annulus, joined by patch pairs on axial
//! station planes. The machine's kind follows from each row's passages and blade count; rotation
//! comes from each row's `BladeRowSpec`, and the profile (which selects the writer) and endwall
//! options from each row's `MeshSpec`.

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::{MeshSpec, StationSpec, TopologyError};

/// The schema version of [`MachineSpec`].
pub const MACHINE_SPEC_SCHEMA_VERSION: u32 = 1;

/// A sealed blade row on disk: its path (relative to the machine specification's directory) and
/// its semantic hash.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct CaseRef {
    pub path: String,
    pub semantic_sha256: String,
}

/// One row of a machine, upstream to downstream.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MachineRow {
    /// The row's label in the machine record and, for a rotating row, its OpenFOAM cell zone;
    /// unset, the row mesh's own cell-zone name.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
    pub case: CaseRef,
    /// The row's mesh specification in the blade-row form; the machine replaces its stations.
    pub spec: MeshSpec,
    /// Copies of the row's passage in the machine, 1 to the blade count.
    pub passages: u32,
}

/// One inner station of a machine (between two consecutive rows).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MachineInterface {
    /// Sectors only: the angle (rad, about +z) at which every row's periodic line meets this
    /// station; unset, the datum that minimizes the largest station shift of both rows.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub datum_theta_rad: Option<f64>,
}

/// Rows composed into a machine. `stations_m` holds the machine inlet, the interfaces between
/// consecutive rows and the machine outlet; row `k` meshes between `stations_m[k]` and
/// `stations_m[k + 1]`. In a sector the periodic line of every row meets every station at a fixed
/// angle: an interface's datum, and at the machine's own inlet and outlet the end datums.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct MachineSpec {
    pub schema_version: u32,
    pub name: String,
    pub rows: Vec<MachineRow>,
    pub stations_m: Vec<f64>,
    /// One per inner station (`rows − 1`).
    pub interfaces: Vec<MachineInterface>,
    /// Sectors only: the angle at which the first row's periodic line meets the machine inlet;
    /// unset, the midrange of the row's own angles there at its probe spans.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub inlet_datum_theta_rad: Option<f64>,
    /// Sectors only: the same at the machine outlet for the last row.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub outlet_datum_theta_rad: Option<f64>,
}

/// OpenFOAM `word` characters that every writer accepts (a cell-zone or marker name).
pub fn valid_word(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 32
        && name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-' | b'.'))
        && !name.as_bytes()[0].is_ascii_digit()
}

impl MachineSpec {
    /// Structure only: the blade counts that decide the machine's kind are in the cases.
    pub fn validate(&self) -> Result<(), TopologyError> {
        let invalid = |message: String| Err(TopologyError::InvalidSpec(message));
        if self.schema_version != MACHINE_SPEC_SCHEMA_VERSION {
            return invalid(format!(
                "machine schema version must be {MACHINE_SPEC_SCHEMA_VERSION}, got {}",
                self.schema_version
            ));
        }
        if self.name.is_empty() {
            return invalid("the machine needs a name".to_string());
        }
        let n = self.rows.len();
        if n == 0 {
            return invalid("a machine needs at least one row".to_string());
        }
        if self.stations_m.len() != n + 1 {
            return invalid(format!(
                "{n} rows need {} stations, got {}",
                n + 1,
                self.stations_m.len()
            ));
        }
        if !self.stations_m.iter().all(|z| z.is_finite())
            || !self.stations_m.windows(2).all(|w| w[0] < w[1])
        {
            return invalid("stations must be finite and strictly increasing".to_string());
        }
        if self.interfaces.len() != n - 1 {
            return invalid(format!(
                "{n} rows need {} interfaces, got {}",
                n - 1,
                self.interfaces.len()
            ));
        }
        let datums = self
            .interfaces
            .iter()
            .map(|interface| interface.datum_theta_rad)
            .chain([self.inlet_datum_theta_rad, self.outlet_datum_theta_rad]);
        if datums.flatten().any(|datum| !datum.is_finite()) {
            return invalid("station datums must be finite".to_string());
        }
        let mut ids = std::collections::BTreeSet::new();
        for (k, row) in self.rows.iter().enumerate() {
            row.spec.validate()?;
            if row.spec.row.is_none() {
                return invalid(format!("row {k}: the spec has no blade-row form (`row`)"));
            }
            if row.spec.profile != self.rows[0].spec.profile {
                return invalid(format!(
                    "row {k}: every row's profile must agree (it selects the writer)"
                ));
            }
            if row.passages == 0 {
                return invalid(format!("row {k}: a row needs at least one passage"));
            }
            if let Some(id) = &row.id
                && (!valid_word(id) || !ids.insert(id.as_str()))
            {
                return invalid(format!("row {k}: invalid or duplicate id {id:?}"));
            }
        }
        Ok(())
    }

    /// Row `k`'s spec with the machine's stations and the periodic line's station angles.
    pub fn row_spec(&self, k: usize, theta_rad: [Option<f64>; 2]) -> MeshSpec {
        let mut spec = self.rows[k].spec.clone();
        spec.stations = StationSpec::Explicit {
            inlet_m: self.stations_m[k],
            outlet_m: self.stations_m[k + 1],
            inlet_theta_rad: theta_rad[0],
            outlet_theta_rad: theta_rad[1],
        };
        spec
    }
}
