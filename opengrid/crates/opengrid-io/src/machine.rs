//! A machine's composed meshes (M7, D69): each row's replicated passage as a zone named by
//! opencad's `su2.zone_markers`, written as one SU2 multizone file with its mixing-plane dry run,
//! or assembled into one OpenFOAM region whose row interfaces are `cyclicAMI noOrdering` pairs,
//! with a cell zone per rotating row.

use std::collections::BTreeMap;

use opengrid_geom::Point3;
use opengrid_grid::machine::Replicated;
use opengrid_grid::stack::mesh::PatchKind as StackPatchKind;

use crate::hex::{CyclicTransform, HexMesh, HexPatch, PatchKind};
use crate::su2::{Su2DryRunConfig, Su2Periodic};
use crate::{BoundaryPatch, ExportUnit, MeshIoError};

/// Patch `patch` of zone `k` (1-based) of `n`, opencad's `su2.zone_markers(k, n)`: the machine's
/// `inlet` and `outlet`, `mixout{k}` / `mixin{k}` at the interfaces, `blade{k}` (joined by
/// `blade_tip` / `blade_root`), `periodic1_{k}` / `periodic2_{k}`, every other patch `{name}{k}`
/// (`shroud_static{k}` has no `zone_markers` name yet).
pub fn zone_name(patch: &str, k: usize, n: usize) -> String {
    match patch {
        "inlet" if k == 1 => "inlet".into(),
        "inlet" => format!("mixin{k}"),
        "outlet" if k == n => "outlet".into(),
        "outlet" => format!("mixout{k}"),
        "blade" | "blade_tip" | "blade_root" => format!("blade{k}"),
        "periodic1" | "periodic2" => format!("{patch}_{k}"),
        other => format!("{other}{k}"),
    }
}

/// Whether patch `patch` of zone `k` (1-based) of `n` is an interface side.
pub fn is_interface(patch: &str, k: usize, n: usize) -> bool {
    (patch == "outlet" && k < n) || (patch == "inlet" && k > 1)
}

/// Zone `k` (1-based) of `n`: the replicated row's points, cells and renamed patches (the sector's
/// cyclic pair rotational by ±Φ about +z); with `ami` its interface sides are `cyclicAMI` pairs
/// naming the facing zone's side.
pub fn zone_hex(replicated: Replicated, k: usize, n: usize, ami: bool) -> HexMesh {
    let mut patches: Vec<HexPatch> = Vec::new();
    for patch in replicated.patches {
        let name = zone_name(&patch.name, k, n);
        let kind = match &patch.kind {
            _ if ami && is_interface(&patch.name, k, n) => PatchKind::CyclicAmi {
                neighbour: if patch.name == "outlet" {
                    zone_name("inlet", k + 1, n)
                } else {
                    zone_name("outlet", k - 1, n)
                },
            },
            StackPatchKind::Patch => PatchKind::Patch,
            StackPatchKind::Wall => PatchKind::Wall,
            StackPatchKind::Cyclic {
                neighbour,
                angle_rad,
                match_tolerance,
            } => PatchKind::Cyclic {
                neighbour: zone_name(neighbour, k, n),
                transform: CyclicTransform::Rotational {
                    axis: Point3::new(0.0, 0.0, 1.0),
                    centre_m: Point3::ZERO,
                    angle_rad: *angle_rad,
                },
                match_tolerance: Some(*match_tolerance),
            },
        };
        match patches.iter_mut().find(|existing| existing.name == name) {
            Some(existing) => existing.faces.extend_from_slice(&patch.faces),
            None => patches.push(HexPatch {
                name,
                kind,
                faces: patch.faces,
            }),
        }
    }
    HexMesh {
        points: replicated.points.into(),
        cells: replicated.cells,
        patches,
        cell_zones: BTreeMap::new().into(),
        face_zones: BTreeMap::new(),
    }
}

/// A patch's place in a region's patch order: the machine's `inlet`, its `outlet`, every other
/// patch, then the interface sides (zone order within each rank).
fn region_rank(name: &str, ami: bool) -> u8 {
    match (name, ami) {
        ("inlet", _) => 0,
        ("outlet", _) => 1,
        (_, true) => 3,
        _ => 2,
    }
}

/// The region rank of a written patch entry ([`assemble_region`]'s order).
pub fn region_patch_rank(patch: &BoundaryPatch) -> u8 {
    region_rank(&patch.name, patch.patch_type == "cyclicAMI")
}

/// Zone `k` (1-based) of `n`'s patch entries as its region writes them: the interface sides of
/// a zone built without AMI typing (`zone_hex(.., false)`, whose own poly view cannot name a
/// facing zone) become `cyclicAMI noOrdering` pairs naming the facing side.
pub fn retype_interfaces(patches: &mut [BoundaryPatch], k: usize, n: usize) {
    for patch in patches {
        let neighbour = if k < n && patch.name == zone_name("outlet", k, n) {
            zone_name("inlet", k + 1, n)
        } else if k > 1 && patch.name == zone_name("inlet", k, n) {
            zone_name("outlet", k - 1, n)
        } else {
            continue;
        };
        patch.patch_type = PatchKind::CyclicAmi {
            neighbour: neighbour.clone(),
        }
        .openfoam_type()
        .to_string();
        patch.neighbour_patch = Some(neighbour);
        patch.transform = Some("noOrdering".to_string());
    }
}

/// One OpenFOAM region of every zone, disconnected at the interfaces (no shared points): points
/// and cells zone by zone, the patches in a fixed order (the machine's `inlet` and `outlet`, each
/// zone's walls and cyclic pair, then the interface pairs) and a cell zone for every zone with a
/// name in `rotating` (a rotating row).
pub fn assemble_region(
    zones: Vec<HexMesh>,
    rotating: &[Option<String>],
) -> Result<HexMesh, MeshIoError> {
    let mut points: Vec<Point3> = Vec::new();
    let mut cells: Vec<[usize; 8]> = Vec::new();
    let mut patches: Vec<HexPatch> = Vec::new();
    let mut cell_zones: BTreeMap<String, Vec<usize>> = BTreeMap::new();
    for (zone, name) in zones.into_iter().zip(rotating) {
        let offset = points.len();
        let first_cell = cells.len();
        points.extend_from_slice(&zone.points);
        cells.extend(zone.cells.iter().map(|cell| cell.map(|v| v + offset)));
        for mut patch in zone.patches {
            for face in &mut patch.faces {
                *face = face.map(|v| v + offset);
            }
            patches.push(patch);
        }
        if let Some(name) = name {
            cell_zones.insert(name.clone(), (first_cell..cells.len()).collect());
        }
    }
    patches.sort_by_key(|patch| {
        region_rank(
            &patch.name,
            matches!(patch.kind, PatchKind::CyclicAmi { .. }),
        )
    });
    let hex = HexMesh {
        points: points.into(),
        cells,
        patches,
        cell_zones: cell_zones.into(),
        face_zones: BTreeMap::new(),
    };
    hex.validate()?;
    Ok(hex)
}

/// What a zone's SU2 configuration needs: its marker names by kind, its cyclic pairs and its
/// rotation.
#[derive(Debug, Clone, PartialEq)]
pub struct Su2ZoneMarkers {
    pub walls: Vec<String>,
    /// `patch` markers other than the machine's inlet and outlet and the interface sides.
    pub open: Vec<String>,
    pub periodic: Vec<Su2Periodic>,
    pub omega_rad_s: Option<f64>,
}

impl Su2ZoneMarkers {
    /// The markers of zone `k` (1-based) of `n`; `omega_rad_s` for a rotating row.
    pub fn of(
        hex: &HexMesh,
        k: usize,
        n: usize,
        omega_rad_s: Option<f64>,
    ) -> Result<Self, MeshIoError> {
        let named = |keep: &dyn Fn(&HexPatch) -> bool| {
            hex.patches
                .iter()
                .filter(|patch| keep(patch))
                .map(|patch| patch.name.clone())
                .collect::<Vec<_>>()
        };
        let station = |name: &str| {
            name == "inlet"
                || name == "outlet"
                || name == zone_name("inlet", k, n)
                || name == zone_name("outlet", k, n)
        };
        Ok(Self {
            walls: named(&|patch| patch.kind == PatchKind::Wall),
            open: named(&|patch| patch.kind == PatchKind::Patch && !station(&patch.name)),
            periodic: crate::su2_periodic_pairs(hex)?,
            omega_rad_s,
        })
    }
}

fn periodic_entry(pair: &Su2Periodic) -> String {
    format!(
        "{}, {}, 0.0, 0.0, 0.0, {:.17e}, {:.17e}, {:.17e}, 0.0, 0.0, 0.0",
        pair.marker, pair.donor, pair.angles_deg.x, pair.angles_deg.y, pair.angles_deg.z
    )
}

/// A rotating zone's frame and the casing pieces that stand still in it (`MARKER_SHROUD`).
fn zone_config(markers: &Su2ZoneMarkers) -> String {
    let Some(omega) = markers.omega_rad_s else {
        return "GRID_MOVEMENT= NONE\n".to_string();
    };
    let still: Vec<&str> = markers
        .walls
        .iter()
        .map(String::as_str)
        .filter(|name| name.starts_with("shroud") || name.starts_with("hub_static"))
        .collect();
    let mut text = format!(
        "GRID_MOVEMENT= ROTATING_FRAME\nMOTION_ORIGIN= 0.0 0.0 0.0\n\
         ROTATION_RATE= 0.0 0.0 {omega:.17e}\nMACH_MOTION= 0.35\n"
    );
    if !still.is_empty() {
        text.push_str(&format!("MARKER_SHROUD= ( {} )\n", still.join(", ")));
    }
    text
}

/// The dry-run configurations of a machine's SU2 mesh `mesh_filename` as `(file name, text)`: one
/// zone, OpenGrid's explicit Euler dry run (`config.cfg`); several, the multizone master
/// `config.cfg` with opencad `stage_config`'s turbomachinery block (mixing-plane and zone
/// interfaces on every `(mixout{k}, mixin{k+1})`, Giles boundaries, every zone's `(inlet, outlet)`
/// turbomachinery markers, `MARKER_PERIODIC` in zone order with each zone's `periodic1_k` first,
/// which SU2 8.5's spanwise detection reads) and one `zone_k.cfg` per zone.
pub fn su2_machine_configs(mesh_filename: &str, zones: &[Su2ZoneMarkers]) -> Vec<(String, String)> {
    let n = zones.len();
    let walls: Vec<String> = zones.iter().flat_map(|z| z.walls.clone()).collect();
    let open: Vec<String> = zones.iter().flat_map(|z| z.open.clone()).collect();
    let periodic: Vec<Su2Periodic> = zones.iter().flat_map(|z| z.periodic.clone()).collect();
    if n == 1 {
        let config = Su2DryRunConfig {
            mesh_filename: mesh_filename.to_string(),
            euler_walls: walls,
            far_field: ["inlet".to_string(), "outlet".to_string()]
                .into_iter()
                .chain(open)
                .collect(),
            periodic,
            zone_configs: Vec::new(),
            interfaces: Vec::new(),
        };
        return vec![("config.cfg".to_string(), config.render(ExportUnit::Metre))];
    }
    let list = |values: &[String]| values.join(", ");
    let zone_files: Vec<String> = (1..=n).map(|k| format!("zone_{k}.cfg")).collect();
    let pairs: Vec<String> = (1..n)
        .flat_map(|k| [format!("mixout{k}"), format!("mixin{}", k + 1)])
        .collect();
    let mut giles =
        vec!["inlet, TOTAL_CONDITIONS_PT, 101325.0, 288.15, 1.0, 0.0, 0.0, 1.0, 0.0".to_string()];
    for k in 1..n {
        giles.push(format!(
            "mixout{k}, MIXING_OUT, 0.0, 0.0, 0.0, 0.0, 0.0, 0.3, 0.0"
        ));
        giles.push(format!(
            "mixin{}, MIXING_IN, 0.0, 0.0, 0.0, 0.0, 0.0, 0.3, 0.0",
            k + 1
        ));
    }
    giles.push("outlet, STATIC_PRESSURE_1D, 100000.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0".to_string());
    let turbo: Vec<String> = (1..=n)
        .flat_map(|k| [zone_name("inlet", k, n), zone_name("outlet", k, n)])
        .collect();
    let mut text = format!(
        "MULTIZONE= YES\nCONFIG_LIST= ( {} )\nSOLVER= EULER\nMATH_PROBLEM= DIRECT\n\
         MESH_FILENAME= {mesh_filename}\nMESH_FORMAT= SU2\nRESTART_SOL= NO\nMACH_NUMBER= 0.2\n\
         AOA= 0.0\nFREESTREAM_PRESSURE= 101325.0\nFREESTREAM_TEMPERATURE= 288.15\n\
         FREESTREAM_OPTION= TEMPERATURE_FS\nINIT_OPTION= TD_CONDITIONS\n\
         CONV_NUM_METHOD_FLOW= ROE\nTIME_DISCRE_FLOW= EULER_EXPLICIT\nMARKER_EULER= ( {} )\n",
        list(&zone_files),
        list(&walls)
    );
    if !open.is_empty() {
        text.push_str(&format!("MARKER_FAR= ( {} )\n", list(&open)));
    }
    if !periodic.is_empty() {
        let entries: Vec<String> = periodic.iter().map(periodic_entry).collect();
        text.push_str(&format!("MARKER_PERIODIC= ( {} )\n", entries.join(", ")));
    }
    text.push_str(&format!(
        "MARKER_GILES= ( {} )\nMARKER_TURBOMACHINERY= ( {} )\n\
         MARKER_MIXINGPLANE_INTERFACE= ( {} )\nMARKER_ZONE_INTERFACE= ( {} )\n\
         MIXINGPLANE_INTERFACE_KIND= LINEAR_INTERPOLATION\nGILES_EXTRA_RELAXFACTOR= ( 0.05, 0.05 )\n\
         TURBOMACHINERY_KIND= {}\nTURBO_PERF_KIND= ( {} )\nSPATIAL_FOURIER= NO\n\
         AVERAGE_PROCESS_KIND= MIXEDOUT\nPERFORMANCE_AVERAGE_PROCESS_KIND= MIXEDOUT\n\
         MIXEDOUT_COEFF= (1.0, 1.0E-05, 15)\nOUTER_ITER= 0\nOUTPUT_FILES= ( RESTART_ASCII )\n",
        giles.join(", "),
        list(&turbo),
        list(&pairs),
        list(&pairs),
        vec!["AXIAL"; n].join(" "),
        vec!["COMPRESSOR"; n].join(", ")
    ));
    let mut files = vec![("config.cfg".to_string(), text)];
    for (k, markers) in zones.iter().enumerate() {
        files.push((zone_files[k].clone(), zone_config(markers)));
    }
    files
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn zone_names_follow_opencads_zone_markers() {
        assert_eq!(zone_name("inlet", 1, 2), "inlet");
        assert_eq!(zone_name("outlet", 1, 2), "mixout1");
        assert_eq!(zone_name("inlet", 2, 2), "mixin2");
        assert_eq!(zone_name("outlet", 2, 2), "outlet");
        assert_eq!(zone_name("blade_tip", 2, 2), "blade2");
        assert_eq!(zone_name("periodic1", 3, 3), "periodic1_3");
        assert_eq!(zone_name("shroud_static", 1, 2), "shroud_static1");
        assert!(is_interface("outlet", 1, 3) && is_interface("inlet", 3, 3));
        assert!(!is_interface("inlet", 1, 3) && !is_interface("outlet", 3, 3));
    }

    /// Zone `k` of `n`: an annular sector named as a machine zone, its interface sides
    /// `cyclicAMI` when `ami`.
    fn sector_zone(k: usize, n: usize, ami: bool) -> HexMesh {
        let mut hex = crate::fixtures::annular_sector([2, 2 + k, 3]);
        for patch in &mut hex.patches {
            let stack = patch.name.clone();
            patch.name = zone_name(&stack, k, n);
            patch.kind = match &patch.kind {
                _ if ami && is_interface(&stack, k, n) => PatchKind::CyclicAmi {
                    neighbour: if stack == "outlet" {
                        zone_name("inlet", k + 1, n)
                    } else {
                        zone_name("outlet", k - 1, n)
                    },
                },
                PatchKind::Cyclic {
                    neighbour,
                    transform,
                    match_tolerance,
                } => PatchKind::Cyclic {
                    neighbour: zone_name(neighbour, k, n),
                    transform: *transform,
                    match_tolerance: *match_tolerance,
                },
                other => other.clone(),
            };
        }
        hex
    }

    #[test]
    fn a_streamed_region_is_byte_identical_to_the_assembled_one() {
        let n = 3;
        let rotating = [None, Some("rotor".to_string()), None];
        let directory = tempfile::tempdir().unwrap();
        let assembled = assemble_region(
            (1..=n).map(|k| sector_zone(k, n, true)).collect(),
            &rotating,
        )
        .unwrap();
        let (poly, face_zones) = assembled.poly_mesh().unwrap();
        let whole =
            crate::write_openfoam(&poly, &face_zones, directory.path().join("whole")).unwrap();
        let mut stream =
            crate::OpenfoamRegionStream::create(directory.path().join("streamed")).unwrap();
        for k in 1..=n {
            let (mut zone, _) = sector_zone(k, n, false).poly_mesh().unwrap();
            retype_interfaces(&mut zone.patches, k, n);
            stream
                .push_zone(&zone, region_patch_rank, rotating[k - 1].as_deref())
                .unwrap();
        }
        let streamed = stream.finish().unwrap();
        assert_eq!(streamed, whole);
        for file in whole.files.keys() {
            assert_eq!(
                std::fs::read(directory.path().join("whole").join(file)).unwrap(),
                std::fs::read(directory.path().join("streamed").join(file)).unwrap(),
                "{file}"
            );
        }
        assert!(!directory.path().join("streamed/.stream").exists());
    }

    #[test]
    fn a_two_zone_configuration_pairs_the_mixing_plane_in_zone_order() {
        let pair = |k: usize| Su2Periodic {
            marker: format!("periodic1_{k}"),
            donor: format!("periodic2_{k}"),
            centre_m: Point3::ZERO,
            angles_deg: Point3::new(0.0, 0.0, 10.0),
            translation_m: Point3::ZERO,
        };
        let zone = |k: usize, omega: Option<f64>| Su2ZoneMarkers {
            walls: vec![format!("blade{k}"), format!("hub{k}"), format!("shroud{k}")],
            open: Vec::new(),
            periodic: vec![pair(k)],
            omega_rad_s: omega,
        };
        let files = su2_machine_configs("mesh.su2", &[zone(1, Some(1800.0)), zone(2, None)]);
        let names: Vec<&str> = files.iter().map(|f| f.0.as_str()).collect();
        assert_eq!(names, ["config.cfg", "zone_1.cfg", "zone_2.cfg"]);
        let master = &files[0].1;
        assert!(master.contains("MARKER_MIXINGPLANE_INTERFACE= ( mixout1, mixin2 )"));
        assert!(master.contains("MARKER_TURBOMACHINERY= ( inlet, mixout1, mixin2, outlet )"));
        let first = master.find("periodic1_1").unwrap();
        assert!(first < master.find("periodic1_2").unwrap());
        assert!(files[1].1.contains("MARKER_SHROUD= ( shroud1 )"));
        assert_eq!(files[2].1, "GRID_MOVEMENT= NONE\n");
    }
}
