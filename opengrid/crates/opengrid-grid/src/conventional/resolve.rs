//! A section source and a [`MeshSpec`] resolved into the `OH` inputs: the planar section with
//! its pitch and stations, the spacing law as used and the template parameters.

use opengrid_geom::{SectionSelection, SectionSource, SectionSourceKind};
use opengrid_topo::{FirstLayerRule, MeshSpec, PeriodicSpec, StationSpec};

use super::section::ANALYTIC_SAMPLES_PER_SIDE;
use super::{
    FirstLayer, OhError, OhParams, OhSection, SpacingLaw, WallDeviationControl, annular_pitch,
};

/// Relative tolerance within which a declared pitch must reproduce an analytic authority's.
const PITCH_TOLERANCE: f64 = 1e-12;

#[derive(Debug, Clone, PartialEq)]
pub struct ResolvedSection {
    pub section: OhSection,
    pub selection: SectionSelection,
    pub law: SpacingLaw,
    pub params: OhParams,
    pub extrusion_thickness_m: f64,
}

fn spec_error(message: impl Into<String>) -> OhError {
    OhError::Spec(message.into())
}

/// The planar section `source` and `spec` select, the law and the parameters.
pub fn resolve(source: &SectionSource, spec: &MeshSpec) -> Result<ResolvedSection, OhError> {
    spec.validate()
        .map_err(|error| spec_error(error.to_string()))?;
    if spec.section.wall_deviation.is_some() && !matches!(source, SectionSource::PlanarLoop(_)) {
        return Err(spec_error(
            "wall-deviation correction requires a sealed planar-loop source",
        ));
    }
    let invalid = |error: opengrid_geom::BladeRowError| OhError::InvalidSection(error.to_string());
    let (mut section, selection, declared_stations, extrusion) = match source {
        SectionSource::Synthetic(case) => {
            if spec.section.span_fraction.is_some() {
                return Err(spec_error("an analytic section takes no span fraction"));
            }
            let section = OhSection::from_synthetic(case, ANALYTIC_SAMPLES_PER_SIDE)?;
            let pitch = match spec.periodic {
                PeriodicSpec::Translational { pitch_m } => pitch_m,
                PeriodicSpec::Rotational {
                    radius_m,
                    angle_rad,
                } => radius_m * angle_rad,
                PeriodicSpec::BladeRow => {
                    return Err(spec_error("an analytic cascade has no blade-row pitch"));
                }
            };
            if (pitch - case.pitch_m).abs() > PITCH_TOLERANCE * case.pitch_m {
                return Err(spec_error(format!(
                    "declared pitch {pitch} m does not reproduce the authority's {} m",
                    case.pitch_m
                )));
            }
            let section = OhSection {
                pitch_m: pitch,
                ..section
            };
            let selection = SectionSelection {
                source_kind: SectionSourceKind::SyntheticCascade,
                source_name: case.name.clone(),
                source_semantic_sha256: case.semantic_sha256.clone(),
                span_fraction: None,
                reference_radius_m: None,
                authority: case.source.authority.clone(),
                sources: Vec::new(),
                landmarks: None,
            };
            let stations = (case.inlet_station_m, case.outlet_station_m);
            let extrusion = spec
                .section
                .extrusion_thickness_m
                .unwrap_or(case.extrusion_thickness_m);
            (section, selection, stations, extrusion)
        }
        SectionSource::BladeRow(row) => {
            let span = spec
                .section
                .span_fraction
                .ok_or_else(|| spec_error("a blade-row section needs a span fraction"))?;
            let canonical = row.canonical_section(span).map_err(invalid)?;
            let pitch = match spec.periodic {
                PeriodicSpec::Translational { pitch_m } => pitch_m,
                PeriodicSpec::Rotational {
                    radius_m,
                    angle_rad,
                } => radius_m * angle_rad,
                PeriodicSpec::BladeRow => annular_pitch(&canonical, row.blade_count)?,
            };
            let extrusion = spec.section.extrusion_thickness_m.ok_or_else(|| {
                spec_error("a blade-row section needs an explicit extrusion thickness")
            })?;
            let section = OhSection::from_canonical(
                &canonical,
                pitch,
                canonical.inlet_m,
                canonical.outlet_m,
            )?;
            let stations = (canonical.inlet_m, canonical.outlet_m);
            (section, canonical.selection, stations, extrusion)
        }
        SectionSource::PlanarLoop(case) => {
            if spec.section.span_fraction.is_some() {
                return Err(spec_error("a planar loop takes no span fraction"));
            }
            let canonical = case.canonical_section().map_err(invalid)?;
            let pitch = match spec.periodic {
                PeriodicSpec::Translational { pitch_m } => pitch_m,
                PeriodicSpec::Rotational {
                    radius_m,
                    angle_rad,
                } => radius_m * angle_rad,
                PeriodicSpec::BladeRow => {
                    return Err(spec_error("a planar loop has no blade-row pitch"));
                }
            };
            if (pitch - case.pitch_m).abs() > PITCH_TOLERANCE * case.pitch_m {
                return Err(spec_error(format!(
                    "declared pitch {pitch} m does not reproduce the authority's {} m",
                    case.pitch_m
                )));
            }
            let extrusion = spec.section.extrusion_thickness_m.ok_or_else(|| {
                spec_error("a planar-loop section needs an explicit extrusion thickness")
            })?;
            // The loop's axial extremes stand for the stations it does not declare.
            let stations = (canonical.inlet_m, canonical.outlet_m);
            let section = OhSection::from_canonical(&canonical, pitch, stations.0, stations.1)?;
            (section, canonical.selection, stations, extrusion)
        }
    };
    let (inlet, outlet) = match spec.stations {
        StationSpec::Explicit {
            inlet_m, outlet_m, ..
        } => (inlet_m, outlet_m),
        StationSpec::Source { min_axial_chords } => section.stations_clear_of_blade(
            declared_stations.0,
            declared_stations.1,
            min_axial_chords,
        ),
    };
    section.inlet_m = inlet;
    section.outlet_m = outlet;
    let spacing = &spec.spacing;
    let law = SpacingLaw::from_spec(section.chord_m(), spec.refinement_factor, spacing);
    let params = OhParams {
        wall_deviation: spec
            .section
            .wall_deviation
            .map(|tolerance| WallDeviationControl {
                tolerance,
                max_cells: spec.budget.max_cells,
                wall_s: spec.budget.wall_s,
            }),
        profile: spec.profile,
        first_layer: match spacing.first_layer_rule {
            FirstLayerRule::Spacing => FirstLayer::Law,
            FirstLayerRule::D32Margin { margin } => FirstLayer::D32Margin(margin),
        },
        ..OhParams::default()
    };
    Ok(ResolvedSection {
        section,
        selection,
        law,
        params,
        extrusion_thickness_m: extrusion,
    })
}
