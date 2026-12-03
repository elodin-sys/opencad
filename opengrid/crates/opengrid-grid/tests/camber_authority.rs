//! The sealed cambered vane (`cases/synthetic-cascade/camber-case.json`) against its stored
//! definition and dense sampled loop (`tests/fixtures/order-028-reference/syn-camber`).

mod common;

use common::{fixture_dir, max_distance, opengrid_root, read_points};
use opengrid_geom::SyntheticCascade;
use opengrid_grid::conventional::OhSection;
use opengrid_grid::conventional::section::ANALYTIC_SAMPLES_PER_SIDE;

#[test]
fn camber_case_reproduces_the_stored_definition_and_sampled_loop() {
    let case: SyntheticCascade = serde_json::from_str(
        &std::fs::read_to_string(opengrid_root().join("cases/synthetic-cascade/camber-case.json"))
            .expect("camber case"),
    )
    .expect("synthetic case");
    case.validate().expect("valid authority");
    case.verify_semantic_hash().expect("sealed authority");
    let dir = fixture_dir().join("syn-camber");
    let definition: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(dir.join("definition.json")).expect("definition"),
    )
    .expect("definition json");
    let number = |key: &str| definition[key].as_f64().expect(key);
    assert_eq!(case.source.formula, definition["formula"].as_str().unwrap());
    assert_eq!(
        case.source.version,
        definition["formula_version"].as_str().unwrap()
    );
    assert!(
        case.source
            .authority
            .contains(definition["definition_sha256"].as_str().unwrap())
    );
    assert_eq!(case.chord_m, number("chord_m"));
    assert_eq!(case.thickness_ratio, number("thickness_ratio"));
    assert_eq!(case.max_camber_ratio, Some(number("max_camber_ratio")));
    assert_eq!(
        case.max_camber_position,
        Some(number("max_camber_position"))
    );
    assert_eq!(case.stagger_deg, number("stagger_deg"));
    assert_eq!(case.pitch_m, number("pitch_m"));
    assert_eq!(case.inlet_station_m, number("inlet_station_m"));
    assert_eq!(case.outlet_station_m, number("outlet_station_m"));
    assert_eq!(case.extrusion_thickness_m, number("extrusion_thickness_m"));

    let section = OhSection::from_synthetic(&case, ANALYTIC_SAMPLES_PER_SIDE).expect("section");
    let (shape, loop_points) = read_points(&dir.join("loop.npy"));
    assert_eq!(shape[0], section.loop_m.len());
    let difference = max_distance(&section.loop_m, &loop_points);
    println!(
        "syn-camber loop: {} points, max distance to the spike loop {difference:e} m",
        shape[0]
    );
    assert!(difference <= 1e-15, "{difference:e} m");
}
