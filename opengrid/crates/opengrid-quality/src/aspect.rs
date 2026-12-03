//! The OpenFOAM determinant as an aspect-ratio test (D31) and the
//! feasibility check that refuses a wall spacing before generation (D32).

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

use crate::profile::{QualityProfile, profile_definition};
use crate::{QualityError, ROOT_V_SMALL};

/// `cellDeterminant` of an orthogonal cell given its coupled faces as
/// `(axis, area)`, each normal along its axis, scaled by the mean area as
/// OpenFOAM scales the real face vectors. A 2-D cell keeps axis 2 at one,
/// as OpenFOAM keeps the empty direction.
pub fn orthogonal_determinant(faces: &[(usize, f64)], dimension: usize) -> f64 {
    if faces.is_empty() {
        return 0.0;
    }
    let mean = faces.iter().map(|(_, area)| area).sum::<f64>() / faces.len() as f64;
    if mean < ROOT_V_SMALL {
        return 0.0;
    }
    let mut diagonal = [0.0; 3];
    for (axis, area) in faces {
        diagonal[*axis] += (area / mean).powi(2);
    }
    if dimension == 2 {
        diagonal[2] = 1.0;
    }
    diagonal.iter().product::<f64>() / 8.0
}

/// Largest tangential-to-normal aspect ratio an orthogonal cell may have
/// before its determinant falls below the threshold.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct AspectRatioCaps {
    /// Interior cell: four coupled faces in 2-D, a square pancake in 3-D.
    pub interior: f64,
    /// Wall-adjacent cell: the same with its wall face uncoupled.
    pub wall_adjacent: f64,
}

/// Faces of an orthogonal cell of aspect ratio `ratio` with unit height:
/// wall-parallel faces on axis 1 (2-D) or 2 (3-D).
fn aspect_cell(dimension: usize, ratio: f64, wall: bool) -> Vec<(usize, f64)> {
    let mut faces = if dimension == 2 {
        vec![(0, 1.0), (0, 1.0), (1, ratio), (1, ratio)]
    } else {
        vec![
            (0, ratio),
            (0, ratio),
            (1, ratio),
            (1, ratio),
            (2, ratio * ratio),
            (2, ratio * ratio),
        ]
    };
    if wall {
        faces.pop();
    }
    faces
}

/// Geometric bisection on `[1, 1e6]`, exactly as `determinant_aspect.py`.
fn bisect(function: impl Fn(f64) -> f64, threshold: f64) -> f64 {
    let (mut low, mut high) = (1.0_f64, 1.0e6_f64);
    for _ in 0..200 {
        let middle = (low * high).sqrt();
        if function(middle) > threshold {
            low = middle;
        } else {
            high = middle;
        }
    }
    low
}

pub fn aspect_ratio_caps(
    dimension: usize,
    determinant_threshold: f64,
) -> Result<AspectRatioCaps, QualityError> {
    if !matches!(dimension, 2 | 3) {
        return Err(QualityError::InvalidFeasibilityInput(format!(
            "dimension must be 2 or 3, got {dimension}"
        )));
    }
    if !determinant_threshold.is_finite() || determinant_threshold <= 0.0 {
        return Err(QualityError::InvalidFeasibilityInput(format!(
            "determinant threshold must be finite and positive, got {determinant_threshold}"
        )));
    }
    let cap = |wall: bool| {
        bisect(
            |ratio| orthogonal_determinant(&aspect_cell(dimension, ratio, wall), dimension),
            determinant_threshold,
        )
    };
    Ok(AspectRatioCaps {
        interior: cap(false),
        wall_adjacent: cap(true),
    })
}

/// The wall spacing a plan declares before any coordinate exists: the input of the
/// dimension-general aspect-ratio bound (a 2-D `OH` section applies the template's own D32
/// check, `opengrid_grid::conventional::d32_check`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct PlannedWallSpacing {
    pub first_layer_m: f64,
    /// Wall-normal growth at the refinement factor.
    pub growth: f64,
    pub max_tangential_spacing_m: f64,
    pub wall_perimeter_m: f64,
    pub wall_intervals: usize,
}

/// The bound one profile places on the planned wall spacing.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct AspectBound {
    pub determinant_threshold: f64,
    pub caps: AspectRatioCaps,
    /// `caps.wall_adjacent * first_layer_m`: the wall cell passes.
    pub wall_layer_bound_m: f64,
    /// `caps.interior * growth * first_layer_m`: the second layer, and so
    /// every thicker one, passes.
    pub interior_layer_bound_m: f64,
    /// Largest admissible tangential wall spacing, the smaller of the two.
    pub bound_m: f64,
    /// `bound_m - max_tangential_spacing_m`; negative when infeasible.
    pub margin_m: f64,
    /// `margin_m / bound_m`.
    pub margin_fraction: f64,
    /// Smallest first layer that admits the planned tangential spacing.
    pub minimum_first_layer_m: f64,
    /// Smallest wall interval count that admits the planned first layer,
    /// refining the planned tangential distribution uniformly.
    pub minimum_wall_intervals: usize,
    /// "first layer ≥ X µm or ≥ N intervals", X rounded up to 0.1 µm.
    pub recommendation: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct AspectFeasibility {
    pub profile: QualityProfile,
    pub dimension: usize,
    pub planned: PlannedWallSpacing,
    pub feasible: bool,
    /// `None` when the profile has no aspect-ratio bound (`su2`).
    pub bound: Option<AspectBound>,
}

/// Evaluate the profile's aspect-ratio bound on a planned wall spacing
/// (D32). In 2-D `openfoam` admits `s ≤ min(L_w h_w, L_i g h_w)`; 3-D uses
/// the pancake caps.
pub fn aspect_feasibility(
    profile: QualityProfile,
    dimension: usize,
    planned: &PlannedWallSpacing,
) -> Result<AspectFeasibility, QualityError> {
    let positive = [
        ("first_layer_m", planned.first_layer_m),
        ("max_tangential_spacing_m", planned.max_tangential_spacing_m),
        ("wall_perimeter_m", planned.wall_perimeter_m),
    ];
    if let Some((name, value)) = positive
        .iter()
        .find(|(_, value)| !value.is_finite() || *value <= 0.0)
    {
        return Err(QualityError::InvalidFeasibilityInput(format!(
            "{name} must be finite and positive, got {value}"
        )));
    }
    if !planned.growth.is_finite() || planned.growth < 1.0 || planned.wall_intervals == 0 {
        return Err(QualityError::InvalidFeasibilityInput(format!(
            "growth must be at least 1 and the wall needs intervals, got {} and {}",
            planned.growth, planned.wall_intervals
        )));
    }
    let bound = match profile_definition(profile).aspect_bound_determinant {
        None => {
            if !matches!(dimension, 2 | 3) {
                return Err(QualityError::InvalidFeasibilityInput(format!(
                    "dimension must be 2 or 3, got {dimension}"
                )));
            }
            None
        }
        Some(determinant_threshold) => {
            let caps = aspect_ratio_caps(dimension, determinant_threshold)?;
            let spacing = planned.max_tangential_spacing_m;
            let wall_layer_bound_m = caps.wall_adjacent * planned.first_layer_m;
            let interior_layer_bound_m = caps.interior * planned.growth * planned.first_layer_m;
            let bound_m = wall_layer_bound_m.min(interior_layer_bound_m);
            let minimum_first_layer_m =
                spacing / caps.wall_adjacent.min(caps.interior * planned.growth);
            let minimum_wall_intervals =
                ((planned.wall_intervals as f64 * spacing / bound_m).ceil() as usize).max(1);
            Some(AspectBound {
                determinant_threshold,
                caps,
                wall_layer_bound_m,
                interior_layer_bound_m,
                bound_m,
                margin_m: bound_m - spacing,
                margin_fraction: (bound_m - spacing) / bound_m,
                minimum_first_layer_m,
                minimum_wall_intervals,
                recommendation: format!(
                    "first layer ≥ {:.1} µm or ≥ {minimum_wall_intervals} intervals",
                    (minimum_first_layer_m * 1.0e7).ceil() / 10.0
                ),
            })
        }
    };
    Ok(AspectFeasibility {
        profile,
        dimension,
        planned: planned.clone(),
        feasible: bound
            .as_ref()
            .is_none_or(|bound| planned.max_tangential_spacing_m <= bound.bound_m),
        bound,
    })
}

/// [`aspect_feasibility`], refusing an infeasible plan with a typed error.
pub fn require_feasible(
    profile: QualityProfile,
    dimension: usize,
    planned: &PlannedWallSpacing,
) -> Result<AspectFeasibility, QualityError> {
    let feasibility = aspect_feasibility(profile, dimension, planned)?;
    if feasibility.feasible {
        Ok(feasibility)
    } else {
        Err(QualityError::InfeasibleWallSpacing(Box::new(feasibility)))
    }
}

pub(crate) fn refusal_message(feasibility: &AspectFeasibility) -> String {
    let planned = &feasibility.planned;
    let Some(bound) = &feasibility.bound else {
        return format!(
            "{} has no aspect-ratio bound to refuse",
            feasibility.profile
        );
    };
    format!(
        "{} quality profile refuses the planned wall spacing before generation: largest \
         tangential wall spacing {:.2} µm over {} wall intervals exceeds the {}-D aspect-ratio \
         bound {:.2} µm = min({:.2}·h_w, {:.2}·g·h_w) at h_w = {:.3} µm, g = {:.4} (determinant \
         threshold {}); the smallest admissible first layer is {:.2} µm; {}",
        feasibility.profile,
        planned.max_tangential_spacing_m * 1.0e6,
        planned.wall_intervals,
        feasibility.dimension,
        bound.bound_m * 1.0e6,
        bound.caps.wall_adjacent,
        bound.caps.interior,
        planned.first_layer_m * 1.0e6,
        planned.growth,
        bound.determinant_threshold,
        bound.minimum_first_layer_m * 1.0e6,
        bound.recommendation
    )
}
