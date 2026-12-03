//! The clearance gap of a stacked row (`opengrid_grid::stack::gap`, M6): analytic annular sectors
//! with a tip and a hub gap (exact periodics, the gap surfaces on their cylinders, positive
//! hexahedra, the fluid volume, the patch contract and its face counts), the `su2` near-edge ring
//! and its screen, bitwise A/B determinism, the endwall split and the hub-leak strip from the spec.

mod common;

use std::collections::HashMap;

use common::{BLADES, HUB_M, SHROUD_M};
use opengrid_geom::{BladeRowSpec, Clearance};
use opengrid_grid::stack::feasibility::CellSite;
use opengrid_grid::stack::gap::{self, GapEnd};
use opengrid_grid::stack::mesh::{PatchKind, pitch_angle, rotate_about_z};
use opengrid_grid::stack::{self, StackError, StackMesh, StackParams};
use opengrid_topo::{ClearanceTreatment, HubLeak, QualityProfile};

const GAP_M: f64 = 1.0e-3;

fn gap_params(profile: QualityProfile, factor: f64) -> StackParams {
    StackParams {
        profile,
        factor,
        clearance: ClearanceTreatment::Gap {},
        ..StackParams::default()
    }
}

fn case(relative: &str) -> BladeRowSpec {
    let path = common::opengrid_root().join("cases").join(relative);
    BladeRowSpec::from_json(&std::fs::read_to_string(path).expect("case")).expect("spec")
}

/// Boundary faces of the hexahedra (faces of one cell only), as sorted vertex keys.
fn boundary_faces(cells: &[[usize; 8]]) -> HashMap<[usize; 4], usize> {
    const FACES: [[usize; 4]; 6] = [
        [0, 3, 2, 1],
        [4, 5, 6, 7],
        [0, 1, 5, 4],
        [1, 2, 6, 5],
        [2, 3, 7, 6],
        [3, 0, 4, 7],
    ];
    let mut count: HashMap<[usize; 4], usize> = HashMap::new();
    for cell in cells {
        for face in FACES {
            let mut key = face.map(|v| cell[v]);
            key.sort_unstable();
            *count.entry(key).or_default() += 1;
        }
    }
    count.retain(|_, n| *n == 1);
    count
}

fn analytic_sector_with_a_gap(clearance: Clearance) {
    let plan = stack::plan(
        common::annular_sector(clearance.clone()),
        &gap_params(QualityProfile::Su2, 0.5),
    )
    .expect("plan");
    let gap = plan.gap.as_ref().expect("the declared gap is planned");
    let (end, gap_m) = GapEnd::of(&clearance).expect("a clearance");
    assert_eq!((gap.end, gap.gap_m), (end, gap_m));
    assert!(gap.layers() >= 2 && gap.butterfly.nonpositive == 0);
    let mesh = stack::build(&plan).expect("build");
    assert_eq!(mesh.cells.len(), plan.counts.cells);
    assert_eq!(mesh.points.len(), plan.counts.points);
    let counts = plan.counts.gap.expect("gap counts");
    let n2 = mesh.numbering.points;
    let spans = mesh.spans.len();
    let levels = spans + counts.layers;
    assert_eq!(mesh.gap.as_ref().map(|g| g.levels), Some(levels));
    // Every periodic2 node of every level is the exact rotation of its periodic1 mate.
    let angle = pitch_angle(BLADES);
    for level in 0..levels {
        for [a, b] in &mesh.numbering.periodic_pairs {
            assert_eq!(
                rotate_about_z(mesh.points[level * n2 + a], angle),
                mesh.points[level * n2 + b],
                "level {level}"
            );
        }
    }
    assert_eq!(mesh.periodic_mismatch_m(), 0.0);
    // The gap surfaces are cylinders between the blade end and the endwall.
    let (root, tip) = match end {
        GapEnd::Tip => (HUB_M, SHROUD_M - gap_m),
        GapEnd::Hub => (HUB_M + gap_m, SHROUD_M),
    };
    let first_gap_level = match end {
        GapEnd::Tip => spans,
        GapEnd::Hub => 0,
    };
    for g in 0..counts.layers {
        let xi = match end {
            GapEnd::Tip => gap.fractions[g + 1],
            GapEnd::Hub => gap.fractions[counts.layers - g],
        };
        let radius = match end {
            GapEnd::Tip => tip + xi * gap_m,
            GapEnd::Hub => root - xi * gap_m,
        };
        let level = first_gap_level + g;
        for p in &mesh.points[level * n2..(level + 1) * n2] {
            assert!(
                (p.x.hypot(p.y) - radius).abs() <= 1e-15 * radius,
                "level {level}"
            );
        }
    }
    // Footprint nodes lie between the blade end and the endwall.
    let footprint = &mesh.points[levels * n2..];
    assert_eq!(
        footprint.len(),
        (counts.layers + 1) * counts.footprint_nodes
    );
    let (inside, outside) = match end {
        GapEnd::Tip => (tip, SHROUD_M),
        GapEnd::Hub => (HUB_M, root),
    };
    for p in footprint {
        let r = p.x.hypot(p.y);
        assert!(
            r >= inside * (1.0 - 1e-15) && r <= outside * (1.0 + 1e-15),
            "{r}"
        );
    }
    // Positive hexahedra filling the sector less the blade between its root and tip.
    let volumes = mesh.volumes();
    assert!(volumes.iter().all(|v| *v > 0.0));
    let (z_in, z_out) = (plan.frame.z_in_m, plan.frame.z_out_m);
    let sector = 0.5 * (SHROUD_M.powi(2) - HUB_M.powi(2)) * angle * (z_out - z_in);
    let section = &mesh.spans[0].grid.wall_nodes.points;
    let area_t = 0.5
        * (0..section.len())
            .map(|k| {
                let (a, b) = (section[k], section[(k + 1) % section.len()]);
                a[0] * b[1] - a[1] * b[0]
            })
            .sum::<f64>()
            .abs();
    let blade = 0.5 * (tip.powi(2) - root.powi(2)) * area_t / root;
    let total: f64 = volumes.iter().sum();
    assert!(
        (total - (sector - blade)).abs() <= 1e-3 * sector,
        "{total} vs {}",
        sector - blade
    );
    // The patch contract (order 050 §4) and its face counts; every boundary face on one patch.
    let names: Vec<&str> = mesh.patches.iter().map(|p| p.name.as_str()).collect();
    assert_eq!(
        names,
        [
            "inlet",
            "outlet",
            "blade",
            end.patch(),
            "hub",
            "shroud",
            "periodic1",
            "periodic2"
        ]
    );
    let faces = |name: &str| {
        mesh.patches
            .iter()
            .find(|p| p.name == name)
            .map_or(0, |p| p.faces.len())
    };
    let lay = mesh.numbering.layout;
    let layers = levels - 1;
    let quads = mesh.numbering.quads.len();
    assert_eq!(faces("inlet"), lay.j_max * layers);
    assert_eq!(faces("outlet"), lay.j_max * layers);
    assert_eq!(faces("periodic1"), lay.i_max * layers);
    assert_eq!(faces("blade"), mesh.numbering.wall_nodes * (spans - 1));
    assert_eq!(faces(end.patch()), counts.footprint_quads);
    let (hub, shroud) = match end {
        GapEnd::Tip => (quads, quads + counts.footprint_quads),
        GapEnd::Hub => (quads + counts.footprint_quads, quads),
    };
    assert_eq!((faces("hub"), faces("shroud")), (hub, shroud));
    let kinds: Vec<&PatchKind> = mesh.patches.iter().map(|p| &p.kind).collect();
    assert_eq!(kinds[3], &PatchKind::Wall);
    let boundary = boundary_faces(&mesh.cells);
    let patched: usize = mesh.patches.iter().map(|p| p.faces.len()).sum();
    assert_eq!(boundary.len(), patched);
    for patch in &mesh.patches {
        for face in &patch.faces {
            let mut key = *face;
            key.sort_unstable();
            assert!(boundary.contains_key(&key), "{} face {face:?}", patch.name);
        }
    }
}

#[test]
fn an_analytic_sector_with_a_tip_gap_is_exactly_periodic_with_positive_hexahedra() {
    analytic_sector_with_a_gap(Clearance::Tip { gap_m: GAP_M });
}

#[test]
fn an_analytic_sector_with_a_hub_gap_is_exactly_periodic_with_positive_hexahedra() {
    analytic_sector_with_a_gap(Clearance::Hub { gap_m: GAP_M });
}

#[test]
fn periodic_hub_preserves_a_healthy_analytic_sector_and_its_leak_strip() {
    let ranges = [[-0.005, 0.070]];
    let leak = HubLeak {
        z_end_m: -0.005,
        gap_m: 0.00075,
    };
    let params = StackParams {
        hub_rotating_m: Some(ranges.to_vec()),
        hub_leak: Some(leak),
        ..gap_params(QualityProfile::Su2, 0.5)
    };
    let plan = stack::plan(
        common::annular_sector(Clearance::Tip { gap_m: GAP_M }),
        &params,
    )
    .unwrap();
    let mesh = stack::build(&plan).unwrap();
    let patch = |name: &str| &mesh.patches.iter().find(|p| p.name == name).unwrap().faces;
    let (old_moving, old_still) = gap::split_endwall(&mesh.points, &mesh.numbering.quads, &ranges);
    let walls: Vec<_> = mesh
        .patches
        .iter()
        .filter(|p| p.kind == PatchKind::Wall && !p.name.starts_with("hub"))
        .flat_map(|p| p.faces.iter().copied())
        .collect();
    let (band, still, record) = gap::leak_strip(
        &mesh.points,
        &old_still,
        &old_moving,
        &walls,
        leak.z_end_m,
        leak.gap_m,
    )
    .unwrap();
    assert!(!old_moving.is_empty() && !still.is_empty() && !band.is_empty());
    assert_eq!(patch("hub"), &old_moving);
    assert_eq!(patch("hub_static"), &still);
    assert_eq!(patch("hub_leak"), &band);
    assert_eq!(mesh.hub_leak, Some(record));
}

/// The gap is a per-row option: a declared clearance under `excluded` is the M5 row, and the gap
/// treatment of a case without a clearance plans no gap.
#[test]
fn a_row_without_a_meshed_clearance_is_the_m5_row() {
    let excluded = stack::plan(
        common::annular_sector(Clearance::Tip { gap_m: GAP_M }),
        &StackParams {
            factor: 0.5,
            ..StackParams::default()
        },
    )
    .expect("plan");
    assert!(excluded.gap.is_none() && excluded.counts.gap.is_none());
    let none = stack::plan(
        common::annular_sector(Clearance::None),
        &gap_params(QualityProfile::Su2, 0.5),
    )
    .expect("plan");
    assert!(none.gap.is_none() && none.timings.gap.is_none());
}

/// The `openfoam` footprint choice (v4 §4) on Rotor 37 at factor ½ under the bound rule: the
/// graded candidates from the law's count down to two, then the chunky footprint; their prisms are
/// tested in decreasing planar weight up to the first that passes, and the plan's butterfly is the
/// chosen one.
#[test]
fn the_openfoam_footprint_is_chosen_by_its_planned_prisms_and_weight() {
    let params = StackParams {
        first_layers: Some(stack::FirstLayers::Bound {
            blade_margin: 1.25,
            endwall_margin: 1.25,
        }),
        ..gap_params(QualityProfile::Openfoam, 0.5)
    };
    let plan = stack::plan(case("rotor-37/rotor.json"), &params).expect("plan");
    let gap = plan.gap.as_ref().expect("gap");
    let choice = gap.footprint_choice.as_ref().expect("an openfoam choice");
    let candidates = &choice.candidates;
    assert_eq!(candidates.len(), choice.law_layers);
    for (c, layers) in candidates.iter().zip((2..=choice.law_layers).rev()) {
        assert_eq!((c.inset, c.inner_layers), (gap::INSET_SU2, layers));
    }
    let chunky = candidates.last().unwrap();
    assert_eq!(
        (chunky.inset, chunky.inner_layers),
        (gap::INSET_OPENFOAM, 1)
    );
    let chosen = &candidates[choice.chosen];
    let tested: Vec<_> = candidates.iter().filter(|c| c.prisms.is_some()).collect();
    for c in &tested {
        let failed = c.prisms.as_ref().unwrap().failed;
        assert!(
            failed > 0 || std::ptr::eq(*c, chosen) || c.min_weight <= chosen.min_weight,
            "{c:?}"
        );
    }
    if chosen.prisms.as_ref().unwrap().failed == 0 {
        for c in candidates.iter().filter(|c| c.prisms.is_none()) {
            assert!(c.min_weight <= chosen.min_weight, "{c:?}");
        }
    }
    assert_eq!(gap.butterfly.inner_layers, chosen.inner_layers);
    assert_eq!(gap.butterfly.inset, chosen.inset);
    let timings = plan.timings.gap.expect("gap timings");
    assert_eq!(timings.butterflies, candidates.len());
    assert_eq!(timings.prism_tests, tested.len());
}

fn bits(mesh: &StackMesh) -> Vec<u64> {
    mesh.points
        .iter()
        .flat_map(|p| [p.x.to_bits(), p.y.to_bits(), p.z.to_bits()])
        .collect()
}

/// v5's `su2` near-edge ring (order 061, D64) on Rotor 37 at factor ½: the inner first layer is
/// three times the outer ring's in every column it does not overfill, the law counts 9 inner
/// layers from it (v4: 12), the ends keep their 4 intervals (their count floor is longer than the
/// end arclength at this factor), and the near-edge screen records order 061's values: ρ 2.67 at
/// the LE apex cell (85, 0) and 1.46 at the LE corner cell (83, 0).
#[test]
fn the_su2_footprint_has_near_edge_cells_three_times_the_outer_first_layer() {
    let plan = stack::plan(
        case("rotor-37/rotor.json"),
        &gap_params(QualityProfile::Su2, 0.5),
    )
    .expect("plan");
    let gap = plan.gap.as_ref().expect("gap");
    let (bf, end) = (&gap.butterfly, &gap.blade_end);
    assert_eq!(
        (bf.inner_layers, bf.end_width, bf.corners, bf.relaxed[0]),
        (9, 4, [87, 29, 33, 83], 0)
    );
    let n = bf.wall.len();
    let distance = |a: [f64; 2], b: [f64; 2]| (a[0] - b[0]).hypot(a[1] - b[1]);
    let mut held = 0;
    for k in 0..n {
        let outer = distance(end.first_layer[k], end.wall[k]);
        let inner = distance(bf.local[k], bf.wall[k]);
        let column = distance(bf.local[(bf.inner_layers - 1) * n + k], bf.wall[k]);
        let expected = if gap::NEAR_EDGE_FIRST * outer * bf.inner_layers as f64 >= column {
            column / bf.inner_layers as f64
        } else {
            held += 1;
            gap::NEAR_EDGE_FIRST * outer
        };
        assert!(
            (inner / expected - 1.0).abs() < 1e-9,
            "column {k}: {inner} vs {expected}"
        );
    }
    assert!(held > n / 2, "{held} of {n} columns hold the first layer");
    let screen = &gap.near_edge;
    assert_eq!(screen.apex.site, CellSite::Inner { k: 85, l: 0 });
    assert_eq!(screen.ends_min.site, CellSite::Inner { k: 83, l: 0 });
    assert!((screen.apex.rho - 2.6689).abs() < 1e-4, "{screen:?}");
    assert!((screen.ends_min.rho - 1.4633).abs() < 1e-4, "{screen:?}");
    let r = screen.apex.location_m.x.hypot(screen.apex.location_m.y);
    assert!(r > 0.24 && r < 0.26, "the apex lies on the tip: r {r}");
}

/// Rotor 37 S-su2-3d with its tip gap at factor ½ (order 061's v5 reference set), built twice from
/// two plans: identical bits, cells and patches.
#[test]
fn the_gap_stack_is_bitwise_deterministic() {
    let build = || {
        let plan = stack::plan(
            case("rotor-37/rotor.json"),
            &gap_params(QualityProfile::Su2, 0.5),
        )
        .expect("plan");
        let gap = plan.gap.as_ref().expect("gap");
        assert_eq!((gap.layers(), plan.counts.cells), (16, 316_810));
        stack::build(&plan).expect("build")
    };
    let (a, b) = (build(), build());
    assert!(bits(&a) == bits(&b), "points differ between repeats");
    assert_eq!(a.cells, b.cells);
    assert_eq!(a.patches, b.patches);
}

/// The endwall split and the hub-leak strip take their axial positions from the spec: Rotor 37
/// S-su2-3d at factor ½ with the rotating hub at −5 … 70 mm and a 0.75 mm leak ending at −5 mm
/// (order 050's demonstration: `hub_leak` 52 faces, 10 of 97 band nodes free; `hub` 3,052 and
/// `hub_static` 1,078 faces, order 050's 3,002 and 976 plus the four outlet columns the endwall
/// marks put at the hub's 7.2° break); a leak whose band reaches the inlet is refused.
#[test]
fn the_hub_split_and_the_leak_strip_follow_the_spec() {
    let params = StackParams {
        hub_rotating_m: Some(vec![[-0.005, 0.07]]),
        hub_leak: Some(HubLeak {
            z_end_m: -0.005,
            gap_m: 7.5e-4,
        }),
        ..gap_params(QualityProfile::Su2, 0.5)
    };
    let plan = stack::plan(case("rotor-37/rotor.json"), &params).expect("plan");
    let mesh = stack::build(&plan).expect("build");
    let names: Vec<(&str, usize)> = mesh
        .patches
        .iter()
        .map(|p| (p.name.as_str(), p.faces.len()))
        .collect();
    let at = |name: &str| names.iter().position(|n| n.0 == name).expect(name);
    assert_eq!(names[at("hub")].1, 3052);
    assert_eq!(names[at("hub_static")].1, 1078);
    assert_eq!(names[at("hub_leak")].1, 52);
    assert!(at("blade_tip") < at("hub_leak") && at("hub_leak") < at("hub"));
    assert!(at("hub") < at("hub_static") && at("hub_static") < at("shroud"));
    assert_eq!(mesh.patches[at("hub_leak")].kind, PatchKind::Patch);
    let leak = mesh.hub_leak.as_ref().expect("leak record");
    assert_eq!((leak.nodes, leak.free_nodes, leak.faces), (97, 10, 52));
    assert!(leak.free_area_m2 >= leak.gap_area_m2, "{leak:?}");
    assert!((leak.free_area_m2 - 1.508e-5).abs() < 1e-8, "{leak:?}");
    assert!((leak.band_m[0] + 0.012416).abs() < 1e-6 && (leak.band_m[1] + 0.006436).abs() < 1e-6);
    // The leak's gap is the leak's: a 50 mm leak finds no band before the inlet.
    let wide = StackParams {
        hub_leak: Some(HubLeak {
            z_end_m: -0.005,
            gap_m: 0.05,
        }),
        ..params
    };
    let plan = stack::plan(case("rotor-37/rotor.json"), &wide).expect("plan");
    match stack::build(&plan) {
        Err(StackError::HubLeak(refusal)) => {
            assert!(
                refusal.to_string().contains("before reaching the inlet"),
                "{refusal}"
            );
            assert!(refusal.free_area_m2 < refusal.gap_area_m2);
        }
        Ok(_) => panic!("a band reaching the inlet must be refused"),
        Err(other) => panic!("{other}"),
    }
}
