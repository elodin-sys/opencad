//! The audit of a stacked row, with or without its clearance gap: the OpenFOAM-exact rows and SU2's hexahedron rows on its
//! poly view, independent hexahedron positivity on its VTK cells, the exact periodic mismatch,
//! QT-6 on every wall patch and the per-span adjacent-cell ratio (D42, a reported target), judged
//! by the profile's hard gates; the worst face and cell are located by span and template site.

use std::collections::BTreeMap;
use std::time::Instant;

use opengrid_geom::{BladeRowSpec, Point3};
use opengrid_grid::stack::audit::{
    BladeFidelity, FootprintAdjacency, PatchFidelity, RowGeometry, SpanAdjacency, row_geometry_of,
};
use opengrid_grid::stack::feasibility::CellSite;
use opengrid_grid::stack::gap::EqualEnds;
use opengrid_grid::stack::mesh::Numbering;
use opengrid_grid::stack::{self, RowMesh, StackParams};
use opengrid_io::{FaceZones, HexMesh, PolyMesh, StageLog};
use opengrid_topo::MeshSpec;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::exact::exact_audit;
use crate::profile::{AuditKind, Gate, profile_definition};
use crate::{
    GateResult, MemberCell, QualityError, QualityProfile, QualityReport, QualityVerdict,
    TopologyAudit, WORST_MEMBERS, gate_name, gate_verdict, hex_volumes, label_sha256, locate_worst,
    non_orthogonality_deg, shared_gate, split_gates, su2_distorted_hexahedra, su2_hexa_jacobians,
    topology_audit,
};

/// QT-6's node-to-surface threshold (m).
pub const FIDELITY_NODE_THRESHOLD_M: f64 = 1e-6;

/// A cell of the stack: its spanwise layer (between levels `layer` and `layer + 1`), the span
/// fraction at its base (the blade end's in a gap layer, with the gap fraction `xi` of its base)
/// and its site in the layout's 2-D numbering or the footprint.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct RowCell {
    pub cell: usize,
    pub layer: usize,
    pub eta: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub xi: Option<f64>,
    pub site: CellSite,
}

/// A face of the poly view located in the stack: its two cells and whether it lies on a stream
/// surface (between two spanwise layers) or across one (a lateral face of one layer).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct RowFace {
    pub face: usize,
    pub value: f64,
    pub cells: Vec<RowCell>,
    pub stream_surface_face: bool,
    pub centre_m: Point3,
}

/// The independent hexahedron audit of the VTK cells; each set by its count and canonical hash.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct HexahedronAudit {
    pub cells: usize,
    pub minimum_volume_m3: f64,
    pub nonpositive_volume: usize,
    pub nonpositive_volume_sha256: String,
    /// Trilinear Jacobian at the eight corners and the centre: the smallest and the cells with a
    /// nonpositive one.
    pub minimum_jacobian: f64,
    pub nonpositive_jacobian: usize,
    pub nonpositive_jacobian_sha256: String,
    pub su2_distorted: usize,
    pub su2_distorted_sha256: String,
}

/// Faces of a failed set grouped by the template site of their owner cell and the span range.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FaceGroup {
    pub site: CellSite,
    pub faces: usize,
    pub eta_min: f64,
    pub eta_max: f64,
}

/// A set's faces grouped by owner site: how many groups, and the [`WORST_MEMBERS`] largest,
/// largest first.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct FaceGroups {
    pub count: usize,
    pub largest: Vec<FaceGroup>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct RowQualityReport {
    pub profile: QualityProfile,
    pub verdict: QualityVerdict,
    pub hard_gates: Vec<GateResult>,
    pub reported_gates: Vec<GateResult>,
    pub exact_openfoam: QualityReport,
    pub topology: TopologyAudit,
    pub hexahedra: HexahedronAudit,
    pub periodic_mismatch_m: f64,
    pub periodic_threshold_m: f64,
    pub periodic_target_m: f64,
    pub fidelity: BladeFidelity,
    pub fidelity_node_threshold_m: f64,
    /// QT-6 of the wall patches beside the blade (the blade-end face and every endwall patch).
    pub walls: Vec<PatchFidelity>,
    /// Largest geometric interior corner on every physical wall patch, with moving ownership
    /// taken only from the sealed row and its endwall split.
    pub wall_corner_angles: crate::WallCornerAngleReport,
    /// Smallest (shortest edge / as-built first-cell height) over every physical wall patch's
    /// first cells, ownership as for the corner angles.
    pub wall_short_edges: crate::WallShortEdgeReport,
    /// Authoritative QT-6 chordal deviation divided by the smallest actual, as-built first-cell
    /// height on each physical wall patch.
    pub facet_sagitta_over_first_cell: crate::FacetSagittaReport,
    pub adjacency: SpanAdjacency,
    /// D42 at a clearance gap's blade end over the footprint, reported.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub footprint_adjacency: Option<FootprintAdjacency>,
    pub maximum_non_orthogonality: Option<RowFace>,
    /// The faces above 70° (`nonOrthoFaces`) by owner site.
    pub non_orthogonality_groups: FaceGroups,
    pub minimum_determinant: Option<RowCell>,
    pub notes: Vec<String>,
    /// The labels of the sets beside the exact audit's, ascending, by their bulk-evidence names
    /// (bulk evidence).
    #[serde(skip)]
    pub labels: std::collections::BTreeMap<String, Vec<usize>>,
}

/// Every set of a row's report and record with its labels, named as bulk evidence names them: the
/// exact audit's, the independent checks', and the sliver tests' of the blade region and the gap.
pub fn row_label_sets<'a>(
    row: &'a RowMesh,
    quality: &'a RowQualityReport,
) -> Vec<(String, &'a [usize])> {
    let slivers = [
        ("stack.sliver", row.sliver.as_ref()),
        (
            "stack.gap.sliver",
            row.gap.as_ref().and_then(|gap| gap.sliver.as_ref()),
        ),
    ];
    quality
        .exact_openfoam
        .label_sets()
        .chain(
            quality
                .labels
                .iter()
                .map(|(name, labels)| (name.clone(), labels.as_slice())),
        )
        .chain(slivers.into_iter().filter_map(|(name, sliver)| {
            sliver.map(|sliver| (name.to_string(), sliver.failed_cells.as_slice()))
        }))
        .collect()
}

/// The independent checks of a row's VTK hexahedra (stage `audit_independent`): signed volumes,
/// trilinear Jacobians at the corners and centre, SU2's test-tetrahedra distortion, and the exact
/// periodic mismatch.
#[derive(Debug, Clone, PartialEq)]
pub struct HexahedronChecks {
    pub audit: HexahedronAudit,
    pub nonpositive_volume: Vec<usize>,
    pub nonpositive_jacobian: Vec<usize>,
    pub distorted: Vec<usize>,
    pub periodic_mismatch_m: f64,
}

pub fn hexahedron_checks(row: &RowMesh) -> Result<HexahedronChecks, QualityError> {
    let volumes = hex_volumes(&row.points, &row.cells)?;
    let jacobians = su2_hexa_jacobians(&row.points, &row.cells)?;
    let distorted = su2_distorted_hexahedra(&row.points, &row.cells)?;
    let nonpositive_volume: Vec<usize> = volumes
        .iter()
        .enumerate()
        .filter_map(|(cell, volume)| (*volume <= 0.0).then_some(cell))
        .collect();
    Ok(HexahedronChecks {
        audit: HexahedronAudit {
            cells: row.cells.len(),
            minimum_volume_m3: volumes.iter().copied().fold(f64::INFINITY, f64::min),
            nonpositive_volume: nonpositive_volume.len(),
            nonpositive_volume_sha256: label_sha256(&nonpositive_volume),
            minimum_jacobian: jacobians
                .minimum
                .iter()
                .copied()
                .fold(f64::INFINITY, f64::min),
            nonpositive_jacobian: jacobians.nonpositive.len(),
            nonpositive_jacobian_sha256: label_sha256(&jacobians.nonpositive),
            su2_distorted: distorted.len(),
            su2_distorted_sha256: label_sha256(&distorted),
        },
        nonpositive_volume,
        nonpositive_jacobian: jacobians.nonpositive,
        distorted,
        periodic_mismatch_m: row.periodic_mismatch_m(),
    })
}

/// A row through its audits: the record (bulk arrays held by `hex`), its `HexMesh` and poly view
/// for the writers, the independent checks and the report.
pub struct AuditedRow {
    pub row: RowMesh,
    pub hex: HexMesh,
    pub poly: PolyMesh,
    pub face_zones: FaceZones,
    pub checks: HexahedronChecks,
    pub quality: RowQualityReport,
}

impl AuditedRow {
    /// The record with its bulk arrays back (the poly view, which shares the points, goes first).
    pub fn into_row(self) -> (RowMesh, RowQualityReport) {
        let Self {
            mut row,
            mut hex,
            poly,
            quality,
            ..
        } = self;
        drop(poly);
        hex.return_row_arrays(&mut row);
        (row, quality)
    }
}

/// A failing row whose footprint took the balanced ends (E1, D73) where the parity rule
/// gives other corners, re-planned from `params` with the parity ends, built (`cap`: the span
/// cap) and audited; the rebuild replaces `audited` when it does not fail, else `audited` stands.
/// LSRR R1's tip at f 0.5 fails with the balanced ends and passes with the parity ones, while
/// BabyJet-T1's tip at f 1 is the reverse (order 072). The rebuild is one stage, `parity_ends`.
pub fn retry_parity_ends(
    audited: AuditedRow,
    case: &BladeRowSpec,
    spec: &MeshSpec,
    params: &StackParams,
    cap: bool,
    log: &mut StageLog,
) -> AuditedRow {
    let parts = audited.row.gap.as_ref().is_some_and(|gap| {
        gap.footprint.ends == EqualEnds::Balanced && gap.footprint.parity_ends_differ
    });
    if audited.quality.verdict != QualityVerdict::Fail || !parts {
        return audited;
    }
    let start = Instant::now();
    let params = StackParams {
        ends: EqualEnds::Parity,
        ..params.clone()
    };
    let mut scratch = StageLog::default();
    let rebuilt = stack::plan(case.clone(), &params)
        .and_then(|plan| stack::build_capped(plan, cap))
        .ok()
        .and_then(|(plan, mesh)| {
            let row = RowMesh::new(&plan, mesh, spec);
            drop(plan);
            audit_row_mesh(row, case, spec.profile, &mut scratch).ok()
        });
    log.record_work(
        "parity_ends",
        start.elapsed().as_secs_f64(),
        &[("rebuilds", 1)],
        Some(1),
    );
    match rebuilt {
        Some(rebuilt) if rebuilt.quality.verdict != QualityVerdict::Fail => rebuilt,
        _ => audited,
    }
}

/// Every audit of `row` against its sealed `case`, each a stage of `log`: `audit_independent`
/// (hexahedra and periodics), `audit_fidelity` (QT-6, D42) and `audit_exact` (the poly view and
/// the exact rows). The bulk arrays move into the returned `HexMesh` rather than being copied.
pub fn audit_row_mesh(
    mut row: RowMesh,
    case: &BladeRowSpec,
    profile: QualityProfile,
    log: &mut StageLog,
) -> Result<AuditedRow, QualityError> {
    let cells = row.cells.len();
    let checks = log.time(
        "audit_independent",
        || hexahedron_checks(&row),
        |_| vec![("cells", cells)],
    )?;
    let geometry = log.time(
        "audit_fidelity",
        || row_geometry_of(&row, case.clone()).map_err(QualityError::from),
        |g| vec![("wall_nodes", g.fidelity.nodes + g.fidelity.closure_nodes)],
    )?;
    let points = std::mem::take(&mut row.points);
    let cell_labels = std::mem::take(&mut row.cells);
    let mut hex = HexMesh::from_row_arrays(&row, points, cell_labels);
    let audited = log
        .time(
            "poly_view",
            || hex.poly_mesh().map_err(QualityError::from),
            |(poly, _)| vec![("faces", poly.face_count())],
        )
        .and_then(|(poly, zones)| {
            let quality = log.time(
                "audit_exact",
                || audit_row_with_cells(&row, &poly, &hex.cells, &checks, &geometry, profile),
                |_| vec![("faces", poly.face_count()), ("cells", cells)],
            )?;
            Ok((poly, zones, quality))
        });
    match audited {
        Ok((poly, face_zones, quality)) => Ok(AuditedRow {
            row,
            hex,
            poly,
            face_zones,
            checks,
            quality,
        }),
        Err(error) => {
            hex.return_row_arrays(&mut row);
            Err(error)
        }
    }
}

fn locate_cell(row: &RowMesh, numbering: &Numbering, cell: usize) -> RowCell {
    let (layer, site) = row.cell_location(numbering, cell);
    let (eta, xi) = row.level_fractions(layer);
    RowCell {
        cell,
        layer,
        eta,
        xi,
        site,
    }
}

/// Motion ownership of a physical wall patch from the sealed row/spec only. A rotating row owns
/// its blade and exposed blade end; `hub` / `shroud` move only when their corresponding rotating
/// ranges were declared and produced those moving pieces. Static pieces never move.
fn wall_motion(row: &RowMesh, patch: &str) -> Option<bool> {
    let row_spec = row.spec.row.as_ref();
    match patch {
        "blade" | "blade_tip" | "blade_root" => Some(row.rotating),
        "hub" => Some(row_spec.is_some_and(|spec| spec.hub_rotating_m.is_some())),
        "shroud" => Some(row_spec.is_some_and(|spec| spec.shroud_rotating_m.is_some())),
        "hub_static" | "shroud_static" => Some(false),
        _ => None,
    }
}

/// Audit `row` on its poly view `poly` with its independent `checks` and geometric audits
/// `geometry`, judged by `profile`. The row's cells supply actual first-cell heights.
pub fn audit_row(
    row: &RowMesh,
    poly: &PolyMesh,
    checks: &HexahedronChecks,
    geometry: &RowGeometry,
    profile: QualityProfile,
) -> Result<RowQualityReport, QualityError> {
    audit_row_with_cells(row, poly, &row.cells, checks, geometry, profile)
}

/// The pipeline variant after the bulk cell array has moved from `row` into its writer mesh.
fn audit_row_with_cells(
    row: &RowMesh,
    poly: &PolyMesh,
    cells: &[[usize; 8]],
    checks: &HexahedronChecks,
    geometry: &RowGeometry,
    profile: QualityProfile,
) -> Result<RowQualityReport, QualityError> {
    poly.validate()?;
    let definition = profile_definition(profile);
    let thresholds = &definition.thresholds;
    let targets = &row.spec.targets;
    let mut audit = exact_audit(poly, profile, targets)?;
    let (topology, open_cells) = topology_audit(poly, &mut audit);
    let (largest_angle_face, minimum_determinant_cell) =
        (audit.largest_angle_face, audit.minimum_determinant_cell);
    let numbering = row.numbering();
    let mut exact = audit.report;
    locate_worst(&mut exact, poly, |cell| {
        MemberCell::Row(locate_cell(row, &numbering, cell))
    });
    let hexahedra = checks.audit.clone();
    let periodic_mismatch_m = checks.periodic_mismatch_m;
    let periodic_threshold_m = thresholds.periodic_mismatch_m;
    let fidelity = &geometry.fidelity;
    // Every wall patch's QT-6 maxima and chordal threshold, the blade first.
    let walls: Vec<(f64, f64, f64)> = std::iter::once((
        fidelity.node_max_m,
        fidelity.chordal_max_m,
        fidelity.chordal_threshold_m,
    ))
    .chain(
        geometry
            .walls
            .iter()
            .map(|w| (w.node_max_m, w.chordal_max_m, w.chordal_threshold_m)),
    )
    .collect();
    let wall_corner_angles = crate::wall_corner_angles(poly, |patch| wall_motion(row, patch));
    let actual_heights = crate::wall::actual_first_cell_heights(poly, cells);
    let wall_short_edges =
        crate::wall_short_edge_ratios(poly, cells, |patch| wall_motion(row, patch));
    let mut sagittas = BTreeMap::from([(
        "blade".to_string(),
        (
            fidelity.chordal_max_m,
            crate::FacetSagittaBasis::SealedBladeSurfaceProjection,
        ),
    )]);
    sagittas.extend(geometry.walls.iter().map(|patch| {
        (
            patch.patch.clone(),
            (
                patch.chordal_max_m,
                crate::FacetSagittaBasis::SealedSurfaceOfRevolution,
            ),
        )
    }));
    let facet_sagitta_over_first_cell =
        crate::wall::facet_sagitta_report(&wall_corner_angles, &sagittas, &actual_heights, |_| {
            "authoritative QT-6 chordal deviation is unavailable for this physical wall patch"
                .to_string()
        });
    let gates = definition.gates_for(AuditKind::Row);
    let (hard_gates, reported_gates) = split_gates(&gates, |gate| {
        if let Some(result) = shared_gate(gate, &exact, &topology, &open_cells, thresholds) {
            return Ok(result);
        }
        let scalar = |passed: bool, worst: f64, threshold: f64| GateResult {
            gate,
            passed,
            failed: usize::from(!passed),
            worst: Some(worst),
            threshold: Some(threshold),
            failed_sha256: None,
        };
        Ok(match gate {
            Gate::NonpositiveGeometry => GateResult::labels(
                gate,
                &checks.nonpositive_jacobian,
                Some(hexahedra.minimum_jacobian),
                Some(0.0),
            ),
            Gate::Su2HexahedronPositive => GateResult::labels(
                gate,
                &checks.nonpositive_volume,
                Some(hexahedra.minimum_volume_m3),
                Some(0.0),
            ),
            Gate::Su2HexahedronUndistorted => {
                GateResult::labels(gate, &checks.distorted, None, None)
            }
            Gate::PeriodicMismatch => scalar(
                periodic_mismatch_m <= periodic_threshold_m,
                periodic_mismatch_m,
                periodic_threshold_m,
            ),
            // Failed patches; the worst value and its threshold are the patch's whose value is
            // largest against its own threshold.
            Gate::WallFidelityNode => {
                let worst = walls.iter().map(|w| w.0).fold(0.0, f64::max);
                GateResult {
                    gate,
                    passed: worst <= FIDELITY_NODE_THRESHOLD_M,
                    failed: walls
                        .iter()
                        .filter(|w| w.0 > FIDELITY_NODE_THRESHOLD_M)
                        .count(),
                    worst: Some(worst),
                    threshold: Some(FIDELITY_NODE_THRESHOLD_M),
                    failed_sha256: None,
                }
            }
            Gate::WallFidelityChordal => {
                let (_, worst, threshold) = walls
                    .iter()
                    .copied()
                    .max_by(|a, b| (a.1 / a.2).total_cmp(&(b.1 / b.2)))
                    .expect("the blade is a wall patch");
                let failed = walls.iter().filter(|w| w.1 > w.2).count();
                GateResult {
                    gate,
                    passed: failed == 0,
                    failed,
                    worst: Some(worst),
                    threshold: Some(threshold),
                    failed_sha256: None,
                }
            }
            Gate::MovingWallCornerAngle => crate::moving_wall_corner_gate(&wall_corner_angles),
            Gate::MovingWallShortEdge => crate::moving_wall_short_edge_gate(&wall_short_edges),
            other => unreachable!("{other:?} does not apply to a row audit"),
        })
    })?;
    let maximum_non_orthogonality = largest_angle_face.map(|(face, cosine)| {
        let mut cells = vec![poly.owner(face)];
        if face < poly.internal_face_count() {
            cells.push(poly.neighbour(face));
        }
        let cells: Vec<RowCell> = cells
            .into_iter()
            .map(|cell| locate_cell(row, &numbering, cell))
            .collect();
        let vertices = poly.face(face);
        let first = row.point_level(vertices.get(0));
        let stream_surface_face = vertices.iter().all(|v| row.point_level(v) == first);
        let centre_m = vertices
            .iter()
            .fold(Point3::ZERO, |sum, v| sum + poly.points[v])
            / vertices.len() as f64;
        RowFace {
            face,
            value: non_orthogonality_deg(cosine),
            cells,
            stream_surface_face,
            centre_m,
        }
    });
    let mut groups: Vec<FaceGroup> = Vec::new();
    for face in exact.set_labels("nonOrthoFaces") {
        let cell = locate_cell(row, &numbering, poly.owner(*face));
        match groups.iter_mut().find(|group| group.site == cell.site) {
            Some(group) => {
                group.faces += 1;
                group.eta_min = group.eta_min.min(cell.eta);
                group.eta_max = group.eta_max.max(cell.eta);
            }
            None => groups.push(FaceGroup {
                site: cell.site,
                faces: 1,
                eta_min: cell.eta,
                eta_max: cell.eta,
            }),
        }
    }
    groups.sort_by_key(|group| std::cmp::Reverse(group.faces));
    let non_orthogonality_groups = FaceGroups {
        count: groups.len(),
        largest: groups.into_iter().take(WORST_MEMBERS).collect(),
    };
    let minimum_determinant =
        minimum_determinant_cell.map(|cell| locate_cell(row, &numbering, cell));
    let mut notes = Vec::new();
    if exact.verdict == QualityVerdict::PassWithNotes {
        notes.push("one or more OpenFOAM-exact metrics are above target".to_string());
    }
    if periodic_mismatch_m > targets.max_periodic_mismatch_m {
        notes.push(format!(
            "periodic mismatch {periodic_mismatch_m:e} m above the {:e} m target",
            targets.max_periodic_mismatch_m
        ));
    }
    if let Some(site) = geometry
        .adjacency
        .bulk
        .as_ref()
        .filter(|site| site.ratio > geometry.adjacency.bulk_target)
    {
        notes.push(format!(
            "bulk adjacent-cell ratio {:.2} at span {} (η {:.4}) between {:?} and {:?} above the \
             {} target (D42)",
            site.ratio,
            site.span,
            site.eta,
            site.cells[0],
            site.cells[1],
            geometry.adjacency.bulk_target
        ));
    }
    if let Some(site) = geometry
        .footprint_adjacency
        .as_ref()
        .filter(|site| site.ratio > geometry.adjacency.bulk_target)
    {
        notes.push(format!(
            "footprint adjacent-cell ratio {:.2} at the blade end between {:?} and {:?} above the \
             {} target (D42; {} of {} edges)",
            site.ratio,
            site.cells[0],
            site.cells[1],
            geometry.adjacency.bulk_target,
            site.edges_above_target,
            site.edges
        ));
    }
    Ok(RowQualityReport {
        profile,
        verdict: gate_verdict(&hard_gates, &notes),
        hard_gates,
        reported_gates,
        exact_openfoam: exact,
        topology,
        hexahedra,
        periodic_mismatch_m,
        periodic_threshold_m,
        periodic_target_m: targets.max_periodic_mismatch_m,
        fidelity: geometry.fidelity.clone(),
        fidelity_node_threshold_m: FIDELITY_NODE_THRESHOLD_M,
        walls: geometry.walls.clone(),
        wall_corner_angles,
        wall_short_edges,
        facet_sagitta_over_first_cell,
        adjacency: geometry.adjacency.clone(),
        footprint_adjacency: geometry.footprint_adjacency.clone(),
        maximum_non_orthogonality,
        non_orthogonality_groups,
        minimum_determinant,
        notes,
        labels: [
            (Gate::NonpositiveGeometry, &checks.nonpositive_jacobian),
            (Gate::Su2HexahedronPositive, &checks.nonpositive_volume),
            (Gate::Su2HexahedronUndistorted, &checks.distorted),
            (Gate::ClosedCells, &open_cells),
        ]
        .into_iter()
        .map(|(gate, labels)| (gate_name(gate), labels.clone()))
        .collect(),
    })
}
