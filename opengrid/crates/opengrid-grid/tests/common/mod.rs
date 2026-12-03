//! Shared helpers of the `OH` template integration tests: `.npy` fixtures and section intake.

#![allow(dead_code)]

use std::path::{Path, PathBuf};

use opengrid_geom::{
    AngleUnit, AngularVelocityUnit, Axis, BladeRowSpec, BladeSection, BladeSurface,
    BladeSurfaceRepresentation, Clearance, CurveInterpolation, ExtractionTelemetry,
    GeometryProvenance, LengthUnit, MeridionalCurve, MeridionalPoint, Point3, SectionInterpolation,
    SourceFile, SpanInterpolation, SyntheticCascade, Units,
};
use opengrid_grid::conventional::section::ANALYTIC_SAMPLES_PER_SIDE;
use opengrid_grid::conventional::{OhSection, annular_pitch};

pub const SECTIONS: [&str; 4] = ["syn-finite", "ls89", "r37-tip", "bj-hub"];

pub fn opengrid_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

pub fn fixture_dir() -> PathBuf {
    opengrid_root().join("tests/fixtures/order-028-reference")
}

/// A little-endian float64 C-order `.npy` array: shape and values.
pub fn read_npy(path: &Path) -> (Vec<usize>, Vec<f64>) {
    let bytes = std::fs::read(path).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
    assert_eq!(&bytes[..6], b"\x93NUMPY", "{}", path.display());
    let (length, start) = if bytes[6] == 1 {
        (u16::from_le_bytes([bytes[8], bytes[9]]) as usize, 10)
    } else {
        (
            u32::from_le_bytes([bytes[8], bytes[9], bytes[10], bytes[11]]) as usize,
            12,
        )
    };
    let header = std::str::from_utf8(&bytes[start..start + length]).expect("ascii header");
    assert!(header.contains("'descr': '<f8'"), "{header}");
    assert!(header.contains("'fortran_order': False"), "{header}");
    let shape = header
        .split("'shape': (")
        .nth(1)
        .and_then(|rest| rest.split(')').next())
        .expect("shape")
        .split(',')
        .filter(|part| !part.trim().is_empty())
        .map(|part| part.trim().parse().expect("shape entry"))
        .collect();
    let (chunks, rest) = bytes[start + length..].as_chunks::<8>();
    assert!(rest.is_empty(), "{}: truncated data", path.display());
    let values = chunks
        .iter()
        .map(|chunk| f64::from_le_bytes(*chunk))
        .collect();
    (shape, values)
}

pub fn read_points(path: &Path) -> (Vec<usize>, Vec<[f64; 2]>) {
    let (shape, values) = read_npy(path);
    assert_eq!(*shape.last().expect("non-empty shape"), 2);
    let (pairs, rest) = values.as_chunks::<2>();
    assert!(rest.is_empty());
    (shape, pairs.to_vec())
}

pub fn reference(id: &str) -> serde_json::Value {
    let path = fixture_dir().join(id).join("reference.json");
    serde_json::from_str(&std::fs::read_to_string(&path).expect("reference.json"))
        .expect("reference json")
}

fn read_case(relative: &str) -> String {
    std::fs::read_to_string(opengrid_root().join("cases").join(relative)).expect("case file")
}

fn blade_row(relative: &str, span: f64) -> OhSection {
    let spec = BladeRowSpec::from_json(&read_case(relative)).expect("blade row spec");
    let section = spec.canonical_section(span).expect("canonical section");
    let pitch = annular_pitch(&section, spec.blade_count).expect("pitch");
    let mut oh =
        OhSection::from_canonical(&section, pitch, spec.inlet_m, spec.outlet_m).expect("section");
    (oh.inlet_m, oh.outlet_m) = oh.stations_clear_of_blade(spec.inlet_m, spec.outlet_m, 0.5);
    oh
}

/// The development-set sections the way production obtains them: analytic evaluation with the
/// dense 16,385-point sampling, or `BladeRowSpec::canonical_section` at the stored span, with the
/// reference pitch and stations (`order-028-reference/*/section.json`).
pub fn section(id: &str) -> OhSection {
    match id {
        "syn-finite" => {
            let case: SyntheticCascade =
                serde_json::from_str(&read_case("synthetic-cascade/qualification-case.json"))
                    .expect("synthetic case");
            OhSection::from_synthetic(&case, ANALYTIC_SAMPLES_PER_SIDE).expect("section")
        }
        "ls89" => {
            let spec = BladeRowSpec::from_json(&read_case("ls-89/vane.json")).expect("spec");
            let section = spec.canonical_section(0.0).expect("canonical section");
            OhSection::from_canonical(&section, 0.0575, -0.055, 0.103).expect("section")
        }
        "r37-tip" => blade_row("rotor-37/rotor.json", 1.0),
        "bj-hub" => blade_row("babyjet-t1/rotor.json", 0.0),
        other => panic!("unknown section {other}"),
    }
}

/// Largest distance between two point sets; NaN positions must coincide.
pub fn max_distance(a: &[[f64; 2]], b: &[[f64; 2]]) -> f64 {
    assert_eq!(a.len(), b.len(), "point counts differ");
    let mut worst: f64 = 0.0;
    for (p, q) in a.iter().zip(b) {
        let (pn, qn) = (
            p[0].is_nan() || p[1].is_nan(),
            q[0].is_nan() || q[1].is_nan(),
        );
        assert_eq!(pn, qn, "NaN pattern differs: {p:?} vs {q:?}");
        if !pn {
            worst = worst.max((p[0] - q[0]).hypot(p[1] - q[1]));
        }
    }
    worst
}

/// Bitwise equality of two point sets (NaN included).
pub fn bitwise_equal(a: &[[f64; 2]], b: &[[f64; 2]]) -> bool {
    a.len() == b.len()
        && a.iter()
            .zip(b)
            .all(|(p, q)| p[0].to_bits() == q[0].to_bits() && p[1].to_bits() == q[1].to_bits())
}

pub const HUB_M: f64 = 0.20;
pub const SHROUD_M: f64 = 0.23;
pub const BLADES: u32 = 24;

/// A radial blade between cylinders: a NACA-type section (chord 60 mm, 12 %, open TE, 20°
/// stagger) whose angular coordinate `θ = y / r_mid` is the same at every radius, with the declared
/// `clearance`.
pub fn annular_sector(clearance: Clearance) -> BladeRowSpec {
    let (chord, tau, stagger) = (0.06_f64, 0.12_f64, 20_f64.to_radians());
    let r_mid = 0.5 * (HUB_M + SHROUD_M);
    let n = 257;
    let u: Vec<f64> = (0..n).map(|k| k as f64 / (n - 1) as f64).collect();
    let planar: Vec<(f64, f64)> = u
        .iter()
        .map(|u| {
            let s = (1.0 - 2.0 * u).abs();
            let t = 5.0
                * tau
                * chord
                * (0.2969 * s - 0.1260 * s * s - 0.3516 * s.powi(4) + 0.2843 * s.powi(6)
                    - 0.1015 * s.powi(8));
            let (x, y) = (chord * s * s, if *u < 0.5 { -t } else { t });
            (
                x * stagger.cos() - y * stagger.sin(),
                x * stagger.sin() + y * stagger.cos(),
            )
        })
        .collect();
    let section = |span: f64, radius: f64| BladeSection {
        span_fraction: span,
        u: u.clone(),
        points_m: planar
            .iter()
            .map(|(z, y)| {
                let theta = y / r_mid;
                Point3::new(radius * theta.cos(), radius * theta.sin(), *z)
            })
            .collect(),
        leading_edge_index: (n - 1) / 2,
        trailing_edge_indices: [0, n - 1],
    };
    let curve = |radius: f64| MeridionalCurve {
        interpolation: CurveInterpolation::Linear,
        points: vec![
            MeridionalPoint {
                axial_m: -0.08,
                radius_m: radius,
            },
            MeridionalPoint {
                axial_m: 0.14,
                radius_m: radius,
            },
        ],
    };
    BladeRowSpec {
        schema_version: 1,
        semantic_sha256: String::new(),
        name: "analytic-annular-sector".into(),
        axis: Axis {
            origin_m: Point3::ZERO,
            unit: Point3::new(0.0, 0.0, 1.0),
        },
        blade_count: BLADES,
        rotating: false,
        omega_rad_s: None,
        inlet_m: -0.03,
        outlet_m: 0.09,
        hub: curve(HUB_M),
        shroud: curve(SHROUD_M),
        blade: BladeSurface {
            representation: BladeSurfaceRepresentation::SampledCubicLoft {
                u_interpolation: SectionInterpolation::CubicHermite,
                span_interpolation: SpanInterpolation::CubicHermite,
            },
            sections: vec![section(0.0, HUB_M), section(1.0, SHROUD_M)],
        },
        clearance,
        units: Units {
            length: LengthUnit::Metre,
            angle: AngleUnit::Radian,
            angular_velocity: AngularVelocityUnit::RadianPerSecond,
        },
        provenance: GeometryProvenance {
            sources: vec![SourceFile {
                path: "analytic".into(),
                sha256: "0".repeat(64),
                role: "test authority".into(),
            }],
            branch_id: "analytic".into(),
            authority: "analytic annular sector".into(),
            extractor_version: "test".into(),
            schema_version: 1,
            input_length_unit: "m".into(),
            input_scale_to_m: 1.0,
            telemetry: ExtractionTelemetry {
                python_ocp_extraction_wall_s: 0.0,
                rust_surface_evaluation_us_per_point: 0.0,
                evaluated_points: 1,
            },
        },
    }
    .seal()
    .expect("a valid analytic row")
}
