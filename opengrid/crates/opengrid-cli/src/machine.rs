//! Machines (M7, D69/D72): `mesh-machine` runs a `MachineSpec` through the machine pipeline and
//! writes its record (`machine.json`), the rows' and the composed audits and the mesh, then
//! optionally the profile's native oracle on the written mesh; `replicate` copies one stored
//! row's passage and times it; `devset-machine` meshes the machine development set
//! (`cases/devset-machine.toml`), its rows drawn from the 3-D and clearance sets' law, or a
//! self-contained set's machines from its own rows (`cases/devset-benchtop.toml`).

use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use opengrid_geom::Clearance;
use opengrid_grid::machine::replicate as replicate_row;
use opengrid_io::{BuildInfo, InputCounts, NativeCheck, PerfCollector, read_row_mesh};
use opengrid_quality::machine::{
    MachineError, MachineInputs, MachineOptions, MachineRecord, mesh_machine,
};
use opengrid_quality::{QualityProfile, QualityVerdict};
use opengrid_topo::{
    CaseRef, MACHINE_SPEC_SCHEMA_VERSION, MachineInterface, MachineRow, MachineSpec,
};
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::devset3d::{self, Devset3d};
use crate::native::{self, Su2DryRun};
use crate::row::Error;

/// One `cyclicAMI` pair's weight sums as stock checkMesh prints them.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct CheckMeshAmi {
    pub source: String,
    pub target: String,
    pub source_min: f64,
    pub source_max: f64,
    pub source_average: f64,
    pub target_min: f64,
    pub target_max: f64,
    pub target_average: f64,
}

/// The AMI weight sums of a checkMesh transcript (`AMI: Patch source sum(weights) …`).
pub fn check_mesh_ami(transcript: &str) -> Vec<CheckMeshAmi> {
    let pair = Regex::new(r"AMI: Creating AMI for source:(\S+) and target:(\S+)").expect("regex");
    let sums =
        Regex::new(r"AMI: Patch (source|target) sum\(weights\) min:(\S+) max:(\S+) average:(\S+)")
            .expect("regex");
    let mut out: Vec<CheckMeshAmi> = Vec::new();
    for line in transcript.lines() {
        if let Some(captures) = pair.captures(line) {
            out.push(CheckMeshAmi {
                source: captures[1].to_string(),
                target: captures[2].to_string(),
                source_min: f64::NAN,
                source_max: f64::NAN,
                source_average: f64::NAN,
                target_min: f64::NAN,
                target_max: f64::NAN,
                target_average: f64::NAN,
            });
        } else if let (Some(captures), Some(last)) = (sums.captures(line), out.last_mut()) {
            let value = |i: usize| captures[i].parse::<f64>().unwrap_or(f64::NAN);
            if &captures[1] == "source" {
                (last.source_min, last.source_max, last.source_average) =
                    (value(2), value(3), value(4));
            } else {
                (last.target_min, last.target_max, last.target_average) =
                    (value(2), value(3), value(4));
            }
        }
    }
    out
}

/// The native oracle of a written machine: stock checkMesh on the region (with its AMI weight
/// sums), or the SU2 8.5 dry run of `config.cfg`.
#[derive(Debug, Clone, Serialize)]
pub struct MachineNative {
    pub passed: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub check_mesh: Option<NativeCheck>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub check_mesh_ami: Vec<CheckMeshAmi>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub su2: Option<Su2DryRun>,
}

fn write_json(path: &Path, value: &impl Serialize) -> Result<(), Error> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(path, serde_json::to_string_pretty(value)? + "\n")?;
    Ok(())
}

/// Run the native oracle of the machine written in `output`.
pub fn machine_native(
    output: &Path,
    record: &MachineRecord,
    timeout: Duration,
) -> Result<(MachineNative, String), Error> {
    if record.profile == QualityProfile::Openfoam {
        let (check, transcript, _) = native::check(output, record.cells, timeout)?;
        let ami = check_mesh_ami(&transcript);
        Ok((
            MachineNative {
                passed: check.mesh_ok,
                check_mesh: Some(check),
                check_mesh_ami: ami,
                su2: None,
            },
            transcript,
        ))
    } else {
        let config = output.join("config.cfg");
        let (run, transcript) = native::su2_dry_run(&config, native::su2_cells(&config)?, timeout)?;
        Ok((
            MachineNative {
                passed: run.result.accepted && run.result.zones_read == record.rows.len(),
                check_mesh: None,
                check_mesh_ami: Vec::new(),
                su2: Some(run),
            },
            transcript,
        ))
    }
}

/// The outcome of one machine run into `output`.
pub enum MachineOutcome {
    Meshed(Box<MachineRecord>, Option<Box<MachineNative>>),
    Refused(Value),
}

/// Mesh `inputs` into `output`: `machine.json`, `quality/<row>.json` per row, the region's
/// `quality/region.json` (OpenFOAM), the mesh, and with `native` the oracle (`native.json`,
/// `native.txt`). A refused row writes `refusal.json`.
pub fn run_machine(
    inputs: &MachineInputs,
    output: &Path,
    arrays: bool,
    stream: Option<bool>,
    native: Option<Duration>,
) -> Result<MachineOutcome, Error> {
    fs::create_dir_all(output)?;
    write_json(&output.join("machine-spec.json"), &inputs.spec)?;
    let collector = PerfCollector::new(BuildInfo::current(1, vec![]), InputCounts::default());
    let options = MachineOptions {
        output: Some(output.to_path_buf()),
        arrays,
        stream,
    };
    let run = match mesh_machine(inputs, &options, &collector) {
        Ok(run) => run,
        Err(error @ (MachineError::Refused { .. } | MachineError::Budget { .. })) => {
            let value = serde_json::json!({
                "machine": inputs.spec.name,
                "refused": error.to_string(),
            });
            write_json(&output.join("refusal.json"), &value)?;
            return Ok(MachineOutcome::Refused(value));
        }
        Err(error) => return Err(error.into()),
    };
    for (row, quality) in run.record.rows.iter().zip(&run.row_quality) {
        write_json(&output.join(format!("quality/{}.json", row.id)), quality)?;
    }
    if let Some(region) = &run.region_quality {
        write_json(&output.join("quality/region.json"), region)?;
    }
    write_json(&output.join("machine.json"), &run.record)?;
    let native = match native {
        Some(timeout) => {
            let (result, transcript) = machine_native(output, &run.record, timeout)?;
            fs::write(output.join("native.txt"), transcript)?;
            write_json(&output.join("native.json"), &result)?;
            Some(Box::new(result))
        }
        None => None,
    };
    Ok(MachineOutcome::Meshed(Box::new(run.record), native))
}

/// `opengrid replicate`: `passages` copies of the stored row at `row` from copy `start`, timed.
pub fn replicate(row: &Path, passages: usize, start: i64) -> Result<Value, Error> {
    let row = read_row_mesh(row)?;
    if passages == 0 || passages > row.blade_count as usize {
        return Err(format!("1 to {} passages", row.blade_count).into());
    }
    let started = Instant::now();
    let replicated = replicate_row(&row, passages, start);
    let wall_s = started.elapsed().as_secs_f64();
    Ok(serde_json::json!({
        "row": row.row_name,
        "passages": passages,
        "start_copy": start,
        "full_annulus": replicated.full_annulus,
        "points": replicated.points.len(),
        "cells": replicated.cells.len(),
        "wall_s": wall_s,
        "passages_per_s": passages as f64 / wall_s,
        "us_per_cell": 1e6 * wall_s / replicated.cells.len() as f64,
        "seam_mismatch_m": replicated.seam_mismatch_m,
        "sector_side_mismatch_m": replicated.sector_side_mismatch_m,
    }))
}

/// One row of a development-set machine: a row of the 3-D set (no declared clearance) or the
/// clearance set (a declared one), in the machine's configuration.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct DevsetMachineRow {
    pub id: String,
    pub row: String,
    pub passages: u32,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct DevsetMachine {
    pub id: String,
    pub name: String,
    pub configuration: String,
    pub stations_m: Vec<f64>,
    #[serde(default)]
    pub interfaces: Vec<MachineInterface>,
    #[serde(default)]
    pub inlet_datum_theta_rad: Option<f64>,
    #[serde(default)]
    pub outlet_datum_theta_rad: Option<f64>,
    pub factors: Vec<f64>,
    pub rows: Vec<DevsetMachineRow>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct DevsetMachines {
    pub schema_version: u32,
    pub machine: Vec<DevsetMachine>,
    /// Rows of a self-contained set (`devset-benchtop.toml`): the file is also a 3-D set, whose
    /// law, configurations and rows every machine row takes; empty, the rows come from
    /// `devset-3d.toml` and `devset-gap.toml`.
    #[serde(default)]
    pub row: Vec<devset3d::Entry>,
    #[serde(skip)]
    own: Option<Devset3d>,
}

impl DevsetMachines {
    pub fn load(path: &Path) -> Result<Self, Error> {
        let mut set: Self = toml::from_str(&fs::read_to_string(path)?)?;
        if set.schema_version != 1 {
            return Err(format!("{}: schema version must be 1", path.display()).into());
        }
        if !set.row.is_empty() {
            set.own = Some(Devset3d::load(path)?);
        }
        Ok(set)
    }

    /// The machine specification of `machine` at `factor` (`devset_machine_spec`), from this
    /// file's own rows when it carries them.
    pub fn spec(
        &self,
        root: &Path,
        machine: &DevsetMachine,
        factor: f64,
    ) -> Result<MachineSpec, Error> {
        devset_machine_spec(root, machine, factor, self.own.as_ref())
    }
}

/// The machine specification of `machine` at `factor`: each row's spec is its development-set
/// spec in the machine's configuration: from `own` (a self-contained set) when given, else at its
/// reference chord from the clearance set when its case declares a gap (a machine row meshes it),
/// else from the 3-D set.
pub fn devset_machine_spec(
    root: &Path,
    machine: &DevsetMachine,
    factor: f64,
    own: Option<&Devset3d>,
) -> Result<MachineSpec, Error> {
    let (three_d, gap) = match own {
        Some(own) => (own.clone(), own.clone()),
        None => (
            Devset3d::load(&root.join("cases/devset-3d.toml"))?,
            Devset3d::load(&root.join("cases/devset-gap.toml"))?,
        ),
    };
    let mut rows = Vec::with_capacity(machine.rows.len());
    for row in &machine.rows {
        let entry = three_d
            .row
            .iter()
            .find(|entry| entry.id == row.row)
            .ok_or_else(|| format!("{}: unknown row {}", machine.id, row.row))?;
        let loaded = devset3d::load_entry(root, entry)?;
        let set = if loaded.case.clearance == Clearance::None {
            &three_d
        } else {
            &gap
        };
        let entry = set
            .row
            .iter()
            .find(|entry| entry.id == row.row)
            .ok_or_else(|| format!("{}: row {} is not in its set", machine.id, row.row))?;
        let loaded = devset3d::load_entry(root, entry)?;
        let configuration = set.configuration(&machine.configuration)?;
        rows.push(MachineRow {
            id: Some(row.id.clone()),
            case: CaseRef {
                path: entry.case.to_string_lossy().into_owned(),
                semantic_sha256: loaded.case.semantic_sha256.clone(),
            },
            spec: devset3d::spec(set, &loaded, configuration, factor),
            passages: row.passages,
        });
    }
    let interfaces = if machine.interfaces.is_empty() {
        vec![MachineInterface::default(); rows.len().saturating_sub(1)]
    } else {
        machine.interfaces.clone()
    };
    Ok(MachineSpec {
        schema_version: MACHINE_SPEC_SCHEMA_VERSION,
        name: machine.name.clone(),
        rows,
        stations_m: machine.stations_m.clone(),
        interfaces,
        inlet_datum_theta_rad: machine.inlet_datum_theta_rad,
        outlet_datum_theta_rad: machine.outlet_datum_theta_rad,
    })
}

/// One machine of the development set as run.
#[derive(Debug, Clone, Serialize)]
pub struct DevsetMachineResult {
    pub machine: String,
    pub factor: f64,
    pub directory: PathBuf,
    pub refused: Option<String>,
    pub verdict: Option<QualityVerdict>,
    pub native_passed: Option<bool>,
    pub cells: Option<usize>,
    pub wall_s: f64,
}

pub struct DevsetMachineOptions {
    pub root: PathBuf,
    pub manifest: PathBuf,
    pub output: PathBuf,
    pub machines: Vec<String>,
    pub factors: Vec<f64>,
    pub native: bool,
    pub keep_meshes: bool,
    pub timeout: Duration,
}

/// The mesh files a machine run leaves (removed unless kept: the records stay).
fn remove_meshes(directory: &Path) -> Result<(), Error> {
    for name in ["constant", "arrays"] {
        let path = directory.join(name);
        if path.is_dir() {
            fs::remove_dir_all(path)?;
        }
    }
    for entry in fs::read_dir(directory)? {
        let path = entry?.path();
        if path.extension().and_then(|e| e.to_str()) == Some("su2") {
            fs::remove_file(path)?;
        }
    }
    Ok(())
}

/// `opengrid devset-machine`: every selected machine at every selected factor into
/// `<output>/<machine>-f<factor>`, with its native oracle unless skipped; `devset-machine.json`
/// lists them. Passes when no machine is refused or fails, natives included.
pub fn devset_machine(
    options: &DevsetMachineOptions,
) -> Result<(Vec<DevsetMachineResult>, bool), Error> {
    let set = DevsetMachines::load(&options.manifest)?;
    let mut results = Vec::new();
    for machine in &set.machine {
        if !options.machines.is_empty() && !options.machines.contains(&machine.id) {
            continue;
        }
        let factors = if options.factors.is_empty() {
            &machine.factors
        } else {
            &options.factors
        };
        for &factor in factors {
            let directory = options.output.join(format!("{}-f{factor}", machine.id));
            let started = Instant::now();
            let spec = set.spec(&options.root, machine, factor)?;
            let inputs = MachineInputs::new(spec, &options.root, None)?;
            let outcome = run_machine(
                &inputs,
                &directory,
                false,
                None,
                options.native.then_some(options.timeout),
            )?;
            let mut result = DevsetMachineResult {
                machine: machine.id.clone(),
                factor,
                directory: directory.clone(),
                refused: None,
                verdict: None,
                native_passed: None,
                cells: None,
                wall_s: 0.0,
            };
            match outcome {
                MachineOutcome::Meshed(record, native) => {
                    result.verdict = Some(record.verdict);
                    result.cells = Some(record.cells);
                    result.native_passed = native.map(|native| native.passed);
                }
                MachineOutcome::Refused(value) => {
                    result.refused = value["refused"].as_str().map(str::to_string);
                }
            }
            if !options.keep_meshes {
                remove_meshes(&directory)?;
            }
            result.wall_s = started.elapsed().as_secs_f64();
            println!("{}", serde_json::to_string(&result)?);
            results.push(result);
        }
    }
    write_json(&options.output.join("devset-machine.json"), &results)?;
    let passed = results.iter().all(|result| {
        result.refused.is_none()
            && result.verdict != Some(QualityVerdict::Fail)
            && result.native_passed != Some(false)
    });
    Ok((results, passed))
}

#[cfg(test)]
mod tests {
    use super::*;
    use opengrid_topo::ClearanceTreatment;

    #[test]
    fn check_mesh_ami_lines_are_read_per_pair() {
        let transcript = "AMI: Creating AMI for source:mixout1 and target:mixin2\n\
            AMI: Patch source faces: 17556\n\
            AMI: Patch source sum(weights) min:0.996525 max:1 average:0.999937\n\
            AMI: Patch target sum(weights) min:0.993735 max:1 average:0.999927\n";
        let pairs = check_mesh_ami(transcript);
        assert_eq!(pairs.len(), 1);
        assert_eq!(pairs[0].source, "mixout1");
        assert_eq!(pairs[0].target_min, 0.993735);
        assert_eq!(pairs[0].source_average, 0.999937);
    }

    #[test]
    fn the_machine_development_set_parses_and_builds_its_specs() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let set = DevsetMachines::load(&root.join("cases/devset-machine.toml")).unwrap();
        let ids: Vec<&str> = set.machine.iter().map(|m| m.id.as_str()).collect();
        assert!(ids.contains(&"stage35") && ids.contains(&"lsrr-sector"));
        for machine in &set.machine {
            let spec = set.spec(&root, machine, machine.factors[0]).unwrap();
            spec.validate().unwrap();
            assert_eq!(spec.stations_m.len(), spec.rows.len() + 1);
        }
    }

    /// The benchtop set is self-contained: its machines' rows are its own rows at the adapter law
    /// in metres (hmax 1 mm at factor 1, whatever the chord), every row meshing a declared gap,
    /// and every interface a full-annulus pair.
    #[test]
    fn the_benchtop_set_builds_its_machines_from_its_own_rows() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let path = root.join("cases/devset-benchtop.toml");
        let set = DevsetMachines::load(&path).unwrap();
        let rows = Devset3d::load(&path).unwrap();
        assert_eq!(rows.law, devset3d::LawUnit::Metres);
        let ids: Vec<&str> = set.machine.iter().map(|m| m.id.as_str()).collect();
        assert_eq!(ids, ["babyjet", "babyjet-t1"]);
        for machine in &set.machine {
            let spec = set.spec(&root, machine, 1.0).unwrap();
            spec.validate().unwrap();
            assert_eq!(spec.stations_m.len(), spec.rows.len() + 1);
            for row in &spec.rows {
                assert_eq!(row.spec.spacing.core_m, 1e-3);
                assert_eq!(row.spec.spacing.inlet_outlet_m, 2e-3);
                assert_eq!(
                    row.spec.row.as_ref().unwrap().clearance,
                    ClearanceTreatment::Gap {}
                );
            }
        }
    }
}
