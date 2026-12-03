//! Analytic meshes shared by the crate's tests.

use std::collections::BTreeMap;
use std::f64::consts::TAU;

use opengrid_geom::{AnalyticSectionSource, LengthUnit, Point3, SectionSource, SyntheticCascade};
use opengrid_grid::SectionMesh;
use opengrid_grid::conventional::{SpacingLaw, assemble::section_mesh, build, resolve};
use opengrid_topo::{
    FirstLayerRule, MESH_SPEC_SCHEMA_VERSION, MeshBudget, MeshSpec, PeriodicSpec, QualityProfile,
    QualityTargets, SectionSpec, SpacingSpec, StationSpec, TemplateKind,
};

use crate::{CyclicTransform, HexMesh, HexPatch, PatchKind};

/// The sharp-TE synthetic authority and the development-set `su2` spec at its chord.
pub(crate) fn case_and_spec() -> (SyntheticCascade, MeshSpec) {
    let case = SyntheticCascade {
        schema_version: 1,
        semantic_sha256: String::new(),
        name: "synthetic-cascade".to_string(),
        chord_m: 0.1,
        thickness_ratio: 0.12,
        trailing_edge_thickness_m: 0.0,
        max_camber_ratio: None,
        max_camber_position: None,
        stagger_deg: 30.0,
        pitch_m: 0.08,
        inlet_station_m: -0.105,
        outlet_station_m: 0.205,
        extrusion_thickness_m: 0.002,
        length_unit: LengthUnit::Metre,
        source: AnalyticSectionSource {
            formula: "opengrid_cosine_naca_class".to_string(),
            version: "1".to_string(),
            authority: "OpenGrid M3a".to_string(),
        },
    }
    .seal()
    .unwrap();
    let chord = case.chord_m;
    let spec = MeshSpec {
        schema_version: MESH_SPEC_SCHEMA_VERSION,
        topology: TemplateKind::Oh,
        profile: QualityProfile::Su2,
        spacing: SpacingSpec {
            first_layer_m: SpacingLaw::FIRST_LAYER * chord,
            first_layer_rule: FirstLayerRule::Spacing,
            growth: SpacingLaw::GROWTH,
            le_te_m: SpacingLaw::LE_TE * chord,
            max_tangential_m: SpacingLaw::MAX_TANGENTIAL * chord,
            core_m: SpacingLaw::CORE * chord,
            inlet_outlet_m: SpacingLaw::INLET_OUTLET * chord,
        },
        stations: StationSpec::Source {
            min_axial_chords: 0.5,
        },
        refinement_factor: 1.0,
        periodic: PeriodicSpec::Translational { pitch_m: 0.08 },
        section: SectionSpec {
            wall_deviation: None,
            span_fraction: None,
            extrusion_thickness_m: None,
        },
        targets: QualityTargets {
            max_non_orthogonality_deg: 65.0,
            max_skewness: 2.0,
            min_determinant: 0.01,
            min_weight: 0.2,
            min_scaled_corner_jacobian: 0.2,
            max_periodic_mismatch_m: 1e-12,
        },
        budget: MeshBudget {
            max_cells: 100_000,
            wall_s: 5.0,
        },
        row: None,
    };
    (case, spec)
}

/// The synthetic `OH` section of the unit tests.
pub(crate) fn synthetic_section() -> (SyntheticCascade, SectionMesh) {
    let (case, spec) = case_and_spec();
    let resolved = resolve(&SectionSource::Synthetic(Box::new(case.clone())), &spec).unwrap();
    let grid = build(&resolved.section, &resolved.law, &resolved.params).unwrap();
    let mesh = section_mesh(&grid, &resolved, &spec);
    (case, mesh)
}

/// Points, VTK hexahedra and the quads of each named side.
pub(crate) type AnnularBlock = (
    Vec<Point3>,
    Vec<[usize; 8]>,
    BTreeMap<&'static str, Vec<[usize; 4]>>,
);

/// Point label of lattice node `(i, j, k)` (radius, angle, axial).
fn label(i: usize, j: usize, k: usize, nj: usize, nk: usize) -> usize {
    (i * nj + j) * nk + k
}

/// A structured annular block r ∈ [r0, r1], θ ∈ [0, sweep], z ∈ [0, length]
/// with `cells` = (radial, angular, axial) intervals; a full turn shares its
/// θ = 0 and θ = 2π nodes. Hexahedra are VTK-positive: (r, θ, z) is
/// right-handed.
pub(crate) fn annular_block(
    radii: [f64; 2],
    sweep_rad: f64,
    length_m: f64,
    cells: [usize; 3],
) -> AnnularBlock {
    let [ni, nj_cells, nk] = cells;
    let full = (sweep_rad - TAU).abs() < 1e-12;
    let nj = if full { nj_cells } else { nj_cells + 1 };
    let mut points = Vec::with_capacity((ni + 1) * nj * (nk + 1));
    for i in 0..=ni {
        let radius = radii[0] + (radii[1] - radii[0]) * i as f64 / ni as f64;
        for j in 0..nj {
            let angle = sweep_rad * j as f64 / nj_cells as f64;
            for k in 0..=nk {
                let z = length_m * k as f64 / nk as f64;
                points.push(Point3::new(radius * angle.cos(), radius * angle.sin(), z));
            }
        }
    }
    let at = |i: usize, j: usize, k: usize| label(i, j % nj, k, nj, nk + 1);
    let mut hexes = Vec::with_capacity(ni * nj_cells * nk);
    for i in 0..ni {
        for j in 0..nj_cells {
            for k in 0..nk {
                hexes.push([
                    at(i, j, k),
                    at(i + 1, j, k),
                    at(i + 1, j + 1, k),
                    at(i, j + 1, k),
                    at(i, j, k + 1),
                    at(i + 1, j, k + 1),
                    at(i + 1, j + 1, k + 1),
                    at(i, j + 1, k + 1),
                ]);
            }
        }
    }
    let mut faces = BTreeMap::<&'static str, Vec<[usize; 4]>>::new();
    for j in 0..nj_cells {
        for k in 0..nk {
            faces.entry("inner").or_default().push([
                at(0, j, k),
                at(0, j + 1, k),
                at(0, j + 1, k + 1),
                at(0, j, k + 1),
            ]);
            faces.entry("outer").or_default().push([
                at(ni, j, k),
                at(ni, j, k + 1),
                at(ni, j + 1, k + 1),
                at(ni, j + 1, k),
            ]);
        }
    }
    for i in 0..ni {
        for j in 0..nj_cells {
            faces.entry("inlet").or_default().push([
                at(i, j, 0),
                at(i + 1, j, 0),
                at(i + 1, j + 1, 0),
                at(i, j + 1, 0),
            ]);
            faces.entry("outlet").or_default().push([
                at(i, j, nk),
                at(i, j + 1, nk),
                at(i + 1, j + 1, nk),
                at(i + 1, j, nk),
            ]);
        }
    }
    if !full {
        for i in 0..ni {
            for k in 0..nk {
                faces.entry("start").or_default().push([
                    at(i, 0, k),
                    at(i, 0, k + 1),
                    at(i + 1, 0, k + 1),
                    at(i + 1, 0, k),
                ]);
                faces.entry("end").or_default().push([
                    at(i, nj_cells, k),
                    at(i + 1, nj_cells, k),
                    at(i + 1, nj_cells, k + 1),
                    at(i, nj_cells, k + 1),
                ]);
            }
        }
    }
    (points, hexes, faces)
}

/// The brief's 3-D annular sector: r ∈ [0.2, 0.25] m, θ ∈ [0, 2π/36],
/// z ∈ [0, 0.05] m, hub and shroud walls, inlet and outlet patches,
/// rotational cyclic sides and one cell zone.
pub(crate) fn annular_sector(cells: [usize; 3]) -> HexMesh {
    let sweep = TAU / 36.0;
    let (points, hexes, mut faces) = annular_block([0.2, 0.25], sweep, 0.05, cells);
    let rotation = CyclicTransform::Rotational {
        axis: Point3::new(0.0, 0.0, 1.0),
        centre_m: Point3::ZERO,
        angle_rad: sweep,
    };
    let patch = |name: &str, kind: PatchKind, faces: Vec<[usize; 4]>| HexPatch {
        name: name.to_string(),
        kind,
        faces,
    };
    let count = hexes.len();
    HexMesh {
        points: points.into(),
        cells: hexes,
        patches: vec![
            patch("inlet", PatchKind::Patch, faces.remove("inlet").unwrap()),
            patch("outlet", PatchKind::Patch, faces.remove("outlet").unwrap()),
            patch("hub", PatchKind::Wall, faces.remove("inner").unwrap()),
            patch("shroud", PatchKind::Wall, faces.remove("outer").unwrap()),
            patch(
                "periodic1",
                PatchKind::Cyclic {
                    neighbour: "periodic2".to_string(),
                    transform: rotation,
                    match_tolerance: Some(1e-9),
                },
                faces.remove("start").unwrap(),
            ),
            patch(
                "periodic2",
                PatchKind::Cyclic {
                    neighbour: "periodic1".to_string(),
                    transform: rotation.inverse(),
                    match_tolerance: Some(1e-9),
                },
                faces.remove("end").unwrap(),
            ),
        ],
        cell_zones: BTreeMap::from([("rotor".to_string(), (0..count).collect())]).into(),
        face_zones: BTreeMap::new(),
    }
}

/// The two regions of the brief's AMI annulus as standalone zones: a full
/// turn, r ∈ [0.2, 0.225] with 36 angular cells inside and r ∈ [0.225, 0.25]
/// with 40 outside, z ∈ [0, 0.05] m; patch names are unique across both.
pub(crate) fn annulus_regions() -> [HexMesh; 2] {
    let region = |radii: [f64; 2],
                  angular: usize,
                  side: &str,
                  wall: (&str, &str),
                  interface: &str| {
        let (points, hexes, mut faces) = annular_block(radii, TAU, 0.05, [2, angular, 5]);
        let patch =
            |name: String, kind: PatchKind, faces: Vec<[usize; 4]>| HexPatch { name, kind, faces };
        let (wall_name, wall_side) = wall;
        let interface_side = if wall_side == "inner" {
            "outer"
        } else {
            "inner"
        };
        let count = hexes.len();
        HexMesh {
            points: points.into(),
            cells: hexes,
            patches: vec![
                patch(
                    format!("inlet_{side}"),
                    PatchKind::Patch,
                    faces.remove("inlet").unwrap(),
                ),
                patch(
                    format!("outlet_{side}"),
                    PatchKind::Patch,
                    faces.remove("outlet").unwrap(),
                ),
                patch(
                    wall_name.to_string(),
                    PatchKind::Wall,
                    faces.remove(wall_side).unwrap(),
                ),
                patch(
                    interface.to_string(),
                    PatchKind::Patch,
                    faces.remove(interface_side).unwrap(),
                ),
            ],
            cell_zones: BTreeMap::from([(side.to_string(), (0..count).collect())]).into(),
            face_zones: BTreeMap::new(),
        }
    };
    [
        region(
            [0.2, 0.225],
            36,
            "inner",
            ("hub", "inner"),
            "interface_inner",
        ),
        region(
            [0.225, 0.25],
            40,
            "outer",
            ("shroud", "outer"),
            "interface_outer",
        ),
    ]
}

/// The brief's AMI fixture: both regions in one polyMesh, their disconnected
/// cylindrical interface a `cyclicAMI noOrdering` pair, the inner region's
/// interface faces a face zone.
pub(crate) fn two_region_annulus() -> HexMesh {
    let [inner, outer] = annulus_regions();
    let offset = inner.points.len();
    let cells_offset = inner.cells.len();
    let mut patches = inner.patches.clone();
    patches.extend(outer.patches.iter().map(|patch| {
        HexPatch {
            name: patch.name.clone(),
            kind: patch.kind.clone(),
            faces: patch
                .faces
                .iter()
                .map(|face| face.map(|point| point + offset))
                .collect(),
        }
    }));
    for (name, neighbour) in [
        ("interface_inner", "interface_outer"),
        ("interface_outer", "interface_inner"),
    ] {
        patches
            .iter_mut()
            .find(|patch| patch.name == name)
            .unwrap()
            .kind = PatchKind::CyclicAmi {
            neighbour: neighbour.to_string(),
        };
    }
    let interface = inner
        .patches
        .iter()
        .find(|patch| patch.name == "interface_inner")
        .unwrap()
        .faces
        .clone();
    HexMesh {
        points: inner
            .points
            .iter()
            .chain(outer.points.iter())
            .copied()
            .collect::<Vec<_>>()
            .into(),
        cells: inner
            .cells
            .iter()
            .copied()
            .chain(
                outer
                    .cells
                    .iter()
                    .map(|cell| cell.map(|point| point + offset)),
            )
            .collect(),
        patches,
        cell_zones: BTreeMap::from([
            ("inner".to_string(), (0..cells_offset).collect()),
            (
                "outer".to_string(),
                (cells_offset..cells_offset + outer.cells.len()).collect(),
            ),
        ])
        .into(),
        face_zones: BTreeMap::from([("interface".to_string(), interface)]),
    }
}
