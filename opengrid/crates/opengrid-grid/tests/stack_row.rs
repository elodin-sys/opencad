//! The stacked row (`opengrid_grid::stack`): an analytic annular sector with exact periodics,
//! span-consistency invariants, the count formula, bitwise determinism, the sliver refusal and the
//! folded-section refusal.

mod common;

use std::sync::OnceLock;

use common::{BLADES, HUB_M, SHROUD_M};
use opengrid_geom::{BladeRowSpec, Clearance};
use opengrid_grid::stack::mesh::{PatchKind, pitch_angle, rotate_about_z};
use opengrid_grid::stack::{
    self, FidelityScaling, FirstLayers, FoldedSolve, StackCounts, StackError, StackMesh,
    StackParams, StackPlan,
};
use opengrid_topo::StationSpec;
use opengrid_topo::{MeshSpec, QualityProfile};

fn case(relative: &str) -> BladeRowSpec {
    let path = common::opengrid_root().join("cases").join(relative);
    BladeRowSpec::from_json(&std::fs::read_to_string(path).expect("case")).expect("spec")
}

fn params(profile: QualityProfile, factor: f64) -> StackParams {
    StackParams {
        profile,
        factor,
        ..StackParams::default()
    }
}

/// Rotor 37 S-su2-3d at factor ½, built once for the invariant tests.
fn rotor_37() -> &'static (StackPlan, StackMesh) {
    static ROW: OnceLock<(StackPlan, StackMesh)> = OnceLock::new();
    ROW.get_or_init(|| {
        let plan = stack::plan(
            case("rotor-37/rotor.json"),
            &params(QualityProfile::Su2, 0.5),
        )
        .expect("plan");
        let mesh = stack::build(&plan).expect("build");
        (plan, mesh)
    })
}

#[test]
fn analytic_annular_sector_stack_is_exactly_periodic() {
    let plan = stack::plan(
        common::annular_sector(Clearance::None),
        &params(QualityProfile::Su2, 0.5),
    )
    .expect("plan");
    let mesh = stack::build(&plan).expect("build");
    let n2 = mesh.numbering.points;
    let angle = pitch_angle(BLADES);
    // Every node on its cylinder, and the stream-surface plane its development (s = z).
    for (k, span) in mesh.spans.iter().enumerate() {
        let radius = HUB_M + span.eta * (SHROUD_M - HUB_M);
        let planar = mesh.numbering.planar_points(&span.grid);
        for (p, q) in planar.iter().enumerate() {
            let x = mesh.points[k * n2 + p];
            assert!((x.x.hypot(x.y) - radius).abs() <= 1e-15 * radius, "{k} {p}");
            assert!(
                (x.z - q[0]).abs() <= 1e-15,
                "span {k} node {p}: z {} s {}",
                x.z,
                q[0]
            );
        }
        // The periodic side is the exact rotation; the planes' own row J agrees to roundoff.
        for [a, b] in &mesh.numbering.periodic_pairs {
            let rotated = rotate_about_z(mesh.points[k * n2 + a], angle);
            assert_eq!(rotated, mesh.points[k * n2 + b]);
            let mapped = span.map.inverse(planar[*b]);
            assert!(
                (rotated - mapped).norm() <= 1e-15,
                "{}",
                (rotated - mapped).norm()
            );
        }
    }
    assert_eq!(mesh.periodic_mismatch_m(), 0.0);
    assert_eq!(*plan.span_fractions.first().unwrap(), 0.0);
    assert_eq!(*plan.span_fractions.last().unwrap(), 1.0);
    // Positive hexahedra filling the sector less the blade (planar faces under the cylinders).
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
    let blade = 0.5 * (SHROUD_M.powi(2) - HUB_M.powi(2)) * area_t / HUB_M;
    let total: f64 = volumes.iter().sum();
    assert!(
        (total - (sector - blade)).abs() <= 1e-3 * sector,
        "{total} vs {}",
        sector - blade
    );
    // Patches in their fixed order; periodic halves rotate onto each other.
    let names: Vec<&str> = mesh.patches.iter().map(|p| p.name.as_str()).collect();
    assert_eq!(names, stack::mesh::PATCHES);
    match &mesh.patches[5].kind {
        PatchKind::Cyclic {
            neighbour,
            angle_rad,
            ..
        } => assert!(neighbour == "periodic2" && *angle_rad == angle),
        other => panic!("{other:?}"),
    }
}

#[test]
fn ordered_internal_stations_are_exact_common_structured_columns() {
    let stations = [-0.0419, 0.1067];
    let plan = stack::plan(
        common::annular_sector(Clearance::None),
        &StackParams {
            stations: StationSpec::Explicit {
                inlet_m: -0.060,
                outlet_m: 0.130,
                inlet_theta_rad: None,
                outlet_theta_rad: None,
            },
            interior_stations_m: stations.to_vec(),
            ..params(QualityProfile::Su2, 0.5)
        },
    )
    .expect("plan");
    assert_eq!(plan.layout.interior_station_columns.len(), stations.len());
    let mesh = stack::build(&plan).expect("build");
    let n2 = mesh.numbering.points;
    for (&station, &column) in stations.iter().zip(&plan.layout.interior_station_columns) {
        assert!(column > 0 && column < mesh.numbering.layout.i_max);
        for span in 0..mesh.spans.len() {
            for j in 0..=mesh.numbering.layout.j_max {
                let point = mesh.numbering.passage(column, j).expect("extension node");
                assert!(
                    (mesh.points[span * n2 + point].z - station).abs() <= 2e-14,
                    "station {station} span {span} row {j}: {}",
                    mesh.points[span * n2 + point].z
                );
            }
        }
    }
}

#[test]
fn every_span_shares_one_layout_with_monotone_spanwise_lines_and_no_corner_flip() {
    let (plan, mesh) = rotor_37();
    let layout = mesh.spans[0].grid.passage_initial.plan.layout;
    let counts = plan.layout.counts;
    let n2 = mesh.numbering.points;
    let mut previous_corners: Option<[f64; 4]> = None;
    for (k, span) in mesh.spans.iter().enumerate() {
        let grid = &span.grid;
        assert_eq!(grid.passage_initial.plan.layout, layout, "span {k}");
        assert_eq!(
            (grid.ring.layers, grid.wall_nodes.n_s, grid.wall_nodes.n_e),
            (counts.layers, counts.n_s, counts.n_e)
        );
        assert!(span.converged, "span {k}");
        // Corners keep their order on each side and move continuously between spans.
        let [tel, teu] = grid.wall_nodes.trailing_edge_m;
        let length = grid.wall_nodes.length_m;
        let s = grid.corners.s_m;
        let fractions = [
            s[0] / tel,
            s[1] / tel,
            (s[2] - teu) / (length - teu),
            (s[3] - teu) / (length - teu),
        ];
        assert!(
            fractions[0] < fractions[1] && fractions[2] < fractions[3],
            "span {k}"
        );
        if let Some(before) = previous_corners {
            let jump = (0..4)
                .map(|c| (fractions[c] - before[c]).abs())
                .fold(0.0, f64::max);
            assert!(jump < 0.02, "span {k}: corner fractions jump {jump}");
        }
        previous_corners = Some(fractions);
    }
    // Spanwise lines rise through the stream surfaces in span order.
    let family = &plan.frame.blade.family;
    for p in 0..n2 {
        let mut last = f64::NEG_INFINITY;
        for (k, span) in mesh.spans.iter().enumerate() {
            let x = mesh.points[k * n2 + p];
            let (root, height) = (family.radius(x.z, 0.0), family.height(x.z));
            let eta = (x.x.hypot(x.y) - root) / height;
            assert!((eta - span.eta).abs() <= 1e-9, "node {p} span {k}");
            assert!(eta > last, "node {p} span {k}");
            last = eta;
        }
    }
    assert!(mesh.volumes().iter().all(|v| *v > 0.0));
}

#[test]
fn counts_are_predicted_before_any_coordinate() {
    let (plan, mesh) = rotor_37();
    let c = plan.layout.counts;
    let formula = StackCounts::new(c, plan.span_fractions.len());
    assert_eq!(formula, plan.counts);
    let (i, j, n_w) = (
        c.n_in + c.n_s + c.n_out,
        2 * c.n_lo + c.n_e,
        2 * (c.n_s + c.n_e),
    );
    let cells_2d = n_w * c.layers + i * j - c.n_s * c.n_e;
    assert_eq!(mesh.cells.len(), (plan.span_fractions.len() - 1) * cells_2d);
    assert_eq!(mesh.points.len(), plan.counts.points);
    assert_eq!(mesh.numbering.quads.len(), cells_2d);
}

#[test]
fn the_stack_is_bitwise_deterministic() {
    let (_, first) = rotor_37();
    let plan = stack::plan(
        case("rotor-37/rotor.json"),
        &params(QualityProfile::Su2, 0.5),
    )
    .expect("plan");
    let second = stack::build(&plan).expect("build");
    let bits = |m: &StackMesh| {
        m.points
            .iter()
            .flat_map(|p| [p.x.to_bits(), p.y.to_bits(), p.z.to_bits()])
            .collect::<Vec<_>>()
    };
    assert!(
        bits(first) == bits(&second),
        "points differ between repeats"
    );
    assert_eq!(first.cells, second.cells);
    assert_eq!(first.patches, second.patches);
    let steps = |m: &StackMesh| m.spans.iter().map(|s| s.steps).collect::<Vec<_>>();
    assert_eq!(steps(first), steps(&second));
}

#[test]
fn the_curvature_tolerance_follows_the_factor_up_to_the_fidelity_screen() {
    let chord = 0.05;
    let base = opengrid_geom::wall_fidelity_tolerance(chord);
    let scaled = |f: f64| FidelityScaling::Scaled.tolerance_m(chord, f);
    assert_eq!(scaled(1.0), base);
    assert!((scaled(2.0) - base / 4.0).abs() <= 1e-18);
    assert!((scaled(0.71) - base / 0.5041).abs() <= 1e-18);
    assert_eq!(scaled(0.5), 2.0 * base);
    assert_eq!(2.0 * base, 1e-4_f64.min(1e-3 * chord));
    assert_eq!(FidelityScaling::Fixed.tolerance_m(chord, 0.5), base);
}

/// The sliver test refuses a stack below the required determinant with an estimated spanwise
/// count, and [`stack::confirm`] names the count a rebuild passed: Rotor 37 S-foam-3d at factor ½
/// (minimum 0.00197) required to reach 0.002.
#[test]
fn a_sliver_refusal_names_a_spanwise_count_that_passes() {
    let strict = StackParams {
        sliver_margin: 2.0,
        ..params(QualityProfile::Openfoam, 0.5)
    };
    let plan = stack::plan(case("rotor-37/rotor.json"), &strict).expect("plan");
    let refusal = match stack::build(&plan) {
        Err(StackError::Infeasible(refusal)) => refusal,
        Ok(mesh) => panic!("not refused: {:?}", mesh.sliver),
        Err(other) => panic!("{other}"),
    };
    let worst = refusal.report.worst.expect("worst cell");
    assert!(worst.determinant < 2e-3 && refusal.report.failed > 0);
    // Without confirmation the refusal names its estimate and says so.
    assert!(!refusal.confirmation_ran && !refusal.verified && refusal.rebuilds == 0);
    let estimate = refusal.passing_span_spacing_m.expect("an estimate");
    let message = refusal.to_string();
    assert!(message.contains("confirmation skipped"), "{message}");
    let refusal = stack::confirm(&plan, *refusal);
    assert!(refusal.confirmation_ran && refusal.verified, "{refusal}");
    assert!(refusal.confirm_s > 0.0 && refusal.rebuilds >= 1);
    let spans = refusal.passing_spans.expect("a spanwise count");
    let spacing = refusal.passing_span_spacing_m.expect("a spanwise spacing");
    assert!(spans > plan.span_fractions.len() && spacing < plan.span_spacing_m);
    assert!(spacing <= estimate);
    let message = refusal.to_string();
    assert!(message.contains(&format!("{spans} spans")), "{message}");
    assert!(message.contains("confirmed by"), "{message}");
}

/// The 3-D D32 refusal of a law first layer under `openfoam`: the planned endwall and blade prisms
/// need a thicker first layer, so the plan fails closed before any 3-D coordinate and names it.
#[test]
fn a_law_first_layer_below_the_3d_bound_is_refused_before_any_coordinate() {
    let law = StackParams {
        first_layers: Some(FirstLayers::Law),
        ..params(QualityProfile::Openfoam, 0.5)
    };
    let refusal = match stack::plan(case("rotor-37/rotor.json"), &law) {
        Err(StackError::FirstLayer(refusal)) => refusal,
        Ok(plan) => panic!("not refused: {:?}", plan.first_layer_rounds),
        Err(other) => panic!("{other}"),
    };
    let passing = refusal.passing_first_layer_m();
    assert!(refusal.first_layer_m < passing, "{refusal}");
    assert!(refusal.to_string().contains("a first layer of at least"));
    // The bound with margin 1 sits below the S-foam-3d first layers (margin 1.25).
    let foam = stack::plan(
        case("rotor-37/rotor.json"),
        &params(QualityProfile::Openfoam, 0.5),
    )
    .expect("plan");
    assert!(passing < foam.first_layer_blade_m.max(foam.first_layer_endwall_m));
}

/// LSRR S1 S-foam-3d at factor `factor`.
fn lsrr_s1_foam(factor: f64) -> StackParams {
    let path = common::opengrid_root().join("cases/lsrr/s1-foam-3d.json");
    let mut spec: MeshSpec =
        serde_json::from_str(&std::fs::read_to_string(path).expect("spec")).expect("spec json");
    spec.refinement_factor = factor;
    StackParams::from_spec(&spec).expect("params")
}

/// A 2-D solve that does not untangle refuses the stack at plan time as a folded section: LSRR S1
/// S-foam-3d at factor 1.5625 under order 028's ring march, whose ring loops over the concave dip
/// aft of the blunt LE so that the mid-span probe settles on a folded grid (the C2 terms play no
/// part) that the stack used to build on and the sliver test misread as a spacing limit.
#[test]
fn a_probe_solve_that_does_not_untangle_refuses_the_stack_as_folded() {
    let params = StackParams {
        ring_bridge: false,
        ..lsrr_s1_foam(1.5625)
    };
    let refusal = match stack::plan(case("lsrr/s1.json"), &params) {
        Err(StackError::Folded(refusal)) => refusal,
        Ok(plan) => panic!("not refused: {} spans", plan.span_fractions.len()),
        Err(other) => panic!("{other}"),
    };
    assert_eq!(refusal.solve, FoldedSolve::Probe);
    assert!((refusal.eta - 0.5).abs() < 1e-12, "{refusal}");
    assert!(refusal.final_min_scj <= 0.0, "{refusal}");
    assert!(
        refusal.to_string().contains("did not untangle"),
        "{refusal}"
    );
}

/// The same row under the default ring march (order 047: the dip's run is bridged and the outer
/// layer faired) plans and builds at factor 1.5625, the finest D47 ladder level, and passes the
/// per-layer sliver test.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "a 2.8 M-cell stack; judged on a release build"
)]
fn lsrr_s1_s_foam_plans_and_builds_at_the_finest_ladder_level() {
    let plan = stack::plan(case("lsrr/s1.json"), &lsrr_s1_foam(1.5625)).expect("plan");
    let mesh = stack::build(&plan).expect("build");
    assert_eq!(mesh.cells.len(), plan.counts.cells);
    assert!(mesh.sliver.is_some(), "the openfoam sliver test ran");
    println!(
        "LSRR S1 S-foam-3d f 1.5625: {} cells, {} spans",
        mesh.cells.len(),
        plan.span_fractions.len()
    );
}

/// BabyJet-T1 S-foam-3d at factor 1 (order 043's single `openfoam` failure: TE rows of ~40 µm
/// under ~0.45 mm spanwise layers behind the TE near the hub) is refused with a confirmed count.
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "a factor-1 row with a refusal rebuild; judged on a release build"
)]
fn babyjet_t1_s_foam_is_refused_with_a_confirmed_spanwise_count() {
    let plan = stack::plan(
        case("babyjet-t1/rotor.json"),
        &params(QualityProfile::Openfoam, 1.0),
    )
    .expect("plan");
    let refusal = match stack::build(&plan) {
        Err(StackError::Infeasible(refusal)) => stack::confirm(&plan, *refusal),
        Ok(_) => panic!("BabyJet-T1 S-foam-3d at factor 1 must be refused"),
        Err(other) => panic!("{other}"),
    };
    let worst = refusal.report.worst.expect("worst cell");
    assert!(worst.determinant < 7e-4, "{refusal}");
    assert!(
        worst.shortest_edge_m < 5e-5 && worst.layer_height_m > 4e-4,
        "{refusal}"
    );
    assert!(refusal.verified, "{refusal}");
    println!("{refusal}");
}
