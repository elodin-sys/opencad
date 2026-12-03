//! The planar-loop authority through the `OH` intake: the stored LS-89 cut loop
//! (`tests/fixtures/ls-89-legacy-loop`).

mod common;

use opengrid_geom::{EdgeKind, PlanarLoop, SectionSource, SectionSourceKind};
use opengrid_grid::conventional::{plan, resolve};
use opengrid_topo::{MeshSpec, PeriodicSpec};

fn fixture(name: &str) -> std::path::PathBuf {
    common::opengrid_root()
        .join("tests/fixtures/ls-89-legacy-loop")
        .join(name)
}

fn read(name: &str) -> String {
    std::fs::read_to_string(fixture(name)).unwrap()
}

#[test]
fn the_stored_loop_is_its_sealed_cut_and_meshes_with_its_edges() {
    let case = PlanarLoop::from_json(&read("loop.json")).unwrap();
    case.validate().unwrap();
    case.verify_semantic_hash().unwrap();
    let (shape, values) = common::read_npy(&fixture("loop-mm.npy"));
    assert_eq!(shape, vec![256, 2]);
    let cut = values
        .chunks(2)
        .map(|point| [point[0], point[1]])
        .collect::<Vec<_>>();
    let provenance = &case.provenance;
    let again = PlanarLoop::from_cut(
        case.name.clone(),
        &cut,
        "mm",
        57.5 / 1e3,
        case.flow_direction,
        provenance.sources.clone(),
        provenance.section_plane.clone(),
        provenance.authority.clone(),
        provenance.extractor.clone(),
    )
    .unwrap();
    assert_eq!(again, case);
    let landmarks = case.landmarks().unwrap();
    assert_eq!(landmarks.leading_edge.kind, EdgeKind::Round);
    assert_eq!(landmarks.trailing_edge.kind, EdgeKind::Round);
    assert_eq!(landmarks.flow_extremes, [1, 112]);
    assert_eq!(landmarks.leading_edge.vertex, Some(1));
    assert_eq!(landmarks.trailing_edge.vertex, Some(101));
    assert!(landmarks.trailing_edge.converged);

    let source = SectionSource::from_json(&read("loop.json")).unwrap();
    assert!(matches!(source, SectionSource::PlanarLoop(_)));
    let spec: MeshSpec = serde_json::from_str(&read("mesh-spec.json")).unwrap();
    let resolved = resolve(&source, &spec).unwrap();
    assert_eq!(
        resolved.selection.source_kind,
        SectionSourceKind::PlanarLoop
    );
    assert_eq!(resolved.selection.landmarks, Some(landmarks));
    assert!(resolved.section.closed_te);
    assert_eq!(
        (resolved.section.inlet_m, resolved.section.outlet_m),
        (-0.055, 0.103)
    );
    let planned = plan(&resolved.section, &resolved.law, &resolved.params).unwrap();
    assert_eq!(planned.counts.prediction.cells, 20_434);
    let [lower, upper] = planned.wall.wall_nodes.sides().unwrap();
    assert_eq!(lower[0], upper[0]);
    assert_eq!(lower.last(), upper.last());
    let points = &planned.wall.wall_nodes.points;
    assert!(points[lower[lower.len() / 2]][1] < points[upper[upper.len() / 2]][1]);
}

#[test]
fn a_planar_loop_spec_must_reproduce_the_authority() {
    let source = SectionSource::from_json(&read("loop.json")).unwrap();
    let spec: MeshSpec = serde_json::from_str(&read("mesh-spec.json")).unwrap();
    let refused = |change: &dyn Fn(&mut MeshSpec)| {
        let mut changed = spec.clone();
        change(&mut changed);
        resolve(&source, &changed).unwrap_err().to_string()
    };
    assert!(refused(&|s| s.section.span_fraction = Some(0.5)).contains("span"));
    assert!(refused(&|s| s.periodic = PeriodicSpec::BladeRow).contains("blade-row pitch"));
    assert!(
        refused(&|s| s.periodic = PeriodicSpec::Translational { pitch_m: 0.06 })
            .contains("does not reproduce")
    );
    assert!(refused(&|s| s.section.extrusion_thickness_m = None).contains("extrusion"));
}
