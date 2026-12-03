//! Elliptic grid solve on a structured planar array (D33).
//!
//! `α(x_ξξ + φ x_ξ) − 2β x_ξη + γ(x_ηη + ψ x_η) = 0`, `α = |x_η|²`, `β = x_ξ·x_η`, `γ = |x_ξ|²`, on
//! unit logical spacing. Each Picard step freezes the coefficients at the current iterate and
//! solves the 9-point system (x and y share the matrix) by a sparse LU whose symbolic analysis is
//! done once per grid. The array may wrap periodically in `j` by a translation `τ` (row `nj` is row
//! 0 moved by `τ`); nodes are inactive (a hole), fixed, free, or sliding (`x` fixed, `y` free with
//! `y_ξ = 0` against the adjacent interior column). Controls `φ`, `ψ` are prescribed per node and may
//! be updated by a feedback callback before the first `feedback_steps` accepted steps.
//!
//! Iteration: if the start has a cell with SCJ ≤ 0, full steps until every guarded cell is
//! positive (phase 1, `untangle_max` steps); then each step `X + ωΔX` is accepted only if every
//! guarded cell keeps SCJ > 0, halving `ω` up to `halvings` times. Converged when
//! `ω·max|ΔX| / length_scale < tolerance` and the feedback steps are done.

use faer::dyn_stack::{MemBuffer, MemStack};
use faer::sparse::linalg::lu::{
    LuRef, LuSymbolicParams, NumericLu, SymbolicLu, factorize_symbolic_lu,
};
use faer::sparse::{SparseColMatRef, SymbolicSparseColMatRef};
use faer::{Conj, MatMut, Par};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use thiserror::Error;

use crate::planar::{Point, quad_min_scj};

#[derive(Debug, Error, PartialEq)]
pub enum EllipticError {
    #[error("invalid elliptic grid: {0}")]
    InvalidGrid(String),
    #[error("sparse LU failed: {0}")]
    Factorization(String),
    #[error("linear solve residual {residual:e} exceeds the 1e-12 relative bound")]
    Residual { residual: f64 },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum NodeKind {
    /// Not part of the grid (hole interior); its coordinates are ignored.
    Inactive,
    /// Boundary node held at its initial position.
    Fixed,
    /// Unknown of the solve.
    Free,
    /// First or last column node with `x` fixed and `y` equal to the adjacent interior column's.
    SlidingY,
}

/// Logical layout of the array: node `(i, j)` is entry `i * nj + j`.
#[derive(Debug, Clone, PartialEq)]
pub struct StructuredGrid {
    pub ni: usize,
    pub nj: usize,
    /// Translation `τ` when `j` is periodic (row `nj` is row 0 plus `τ`).
    pub period: Option<Point>,
    pub kinds: Vec<NodeKind>,
    /// Cells `(i, j)`, `i < ni - 1`, `j < cell_rows()`, whose positivity guards the iteration.
    pub cell_mask: Vec<bool>,
}

impl StructuredGrid {
    pub fn cell_rows(&self) -> usize {
        if self.period.is_some() {
            self.nj
        } else {
            self.nj - 1
        }
    }

    #[inline]
    pub fn index(&self, i: usize, j: usize) -> usize {
        i * self.nj + j
    }

    /// Node `(i, j)` with `j` possibly one past either end: the wrapped node and its period shift.
    fn wrap(&self, i: usize, j: isize) -> Option<(usize, f64)> {
        let nj = self.nj as isize;
        if (0..nj).contains(&j) {
            return Some((self.index(i, j as usize), 0.0));
        }
        self.period?;
        if j < 0 {
            Some((self.index(i, (j + nj) as usize), -1.0))
        } else {
            Some((self.index(i, (j - nj) as usize), 1.0))
        }
    }

    /// Coordinates of node `(i, j)` with `j` in `-1..=nj`, translated by the period when wrapped.
    pub fn point(&self, points: &[Point], i: usize, j: isize) -> Point {
        let (index, shift) = self.wrap(i, j).expect("node inside the array");
        shifted(points[index], shift, self.period)
    }

    /// Minimum SCJ over the guarded cells (infinite when none is guarded).
    pub fn min_cell_scj(&self, points: &[Point]) -> f64 {
        let rows = self.cell_rows();
        let mut minimum = f64::INFINITY;
        for i in 0..self.ni - 1 {
            for j in 0..rows {
                if !self.cell_mask[i * rows + j] {
                    continue;
                }
                let scj = self.cell_scj(points, i, j);
                if scj.is_nan() {
                    return f64::NAN;
                }
                minimum = minimum.min(scj);
            }
        }
        minimum
    }

    fn cell_scj(&self, points: &[Point], i: usize, j: usize) -> f64 {
        let a = points[self.index(i, j)];
        let b = points[self.index(i + 1, j)];
        let c = self.point(points, i + 1, j as isize + 1);
        let d = self.point(points, i, j as isize + 1);
        quad_min_scj(a, b, c, d)
    }
}

#[inline]
fn shifted(p: Point, shift: f64, period: Option<Point>) -> Point {
    match period {
        Some(tau) if shift != 0.0 => [p[0] + shift * tau[0], p[1] + shift * tau[1]],
        _ => p,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct EllipticOptions {
    pub max_steps: usize,
    /// Step criterion on `ω·max|ΔX| / length_scale`.
    pub tolerance: f64,
    pub length_scale: f64,
    pub untangle_max: usize,
    pub halvings: usize,
    /// Steps (after any untangling) before which the feedback callback updates the controls.
    pub feedback_steps: usize,
}

impl Default for EllipticOptions {
    fn default() -> Self {
        Self {
            max_steps: 400,
            tolerance: 1e-11,
            length_scale: 1.0,
            untangle_max: 200,
            halvings: 12,
            feedback_steps: 60,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, schemars::JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum Termination {
    Converged,
    MaxIterations,
    UntangleFailed,
    PositivityLimited,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EllipticReport {
    pub iterations: usize,
    pub termination: Termination,
    pub untangle_steps: usize,
    pub backtracks: usize,
    pub feedback_updates: usize,
    /// `ω·max|ΔX| / length_scale` of every step.
    pub step_history: Vec<f64>,
    pub min_scj_history: Vec<f64>,
    /// SHA-256 of the step history as little-endian binary64.
    pub history_sha256: String,
    /// Largest `‖b − Ax‖∞ / ‖b‖∞` over every linear solve.
    pub max_relative_residual: f64,
    pub initial_min_scj: f64,
    /// Numeric LU factorizations and iterative-refinement sweeps over all steps.
    pub factorizations: usize,
    pub refinement_sweeps: usize,
}

/// Feedback callback: current grid, then the control fields to update in place.
pub type ControlFeedback<'a> = dyn FnMut(&[Point], &mut [f64], &mut [f64]) + 'a;

const OFFSETS: [(isize, isize); 8] = [
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
];

/// Relative residual a refined solve must reach to be accepted without refactoring (a fresh
/// factorization reaches 5e-15 to 9e-15 on the development set).
const REFINE_TARGET: f64 = 2e-14;
/// Refinement sweeps tried with a previous factorization, and the per-sweep residual reduction
/// below which they are abandoned for a fresh factorization.
const REFINE_SWEEPS: usize = 6;
const REFINE_RATE: f64 = 0.25;
/// Relative residual every accepted linear solve must reach.
const RESIDUAL_BOUND: f64 = 1e-12;

/// One sparse system with a fixed pattern: CSC structure, symbolic LU (computed once), the latest
/// numeric factorization and workspace.
struct LuSystem {
    n: usize,
    col_ptr: Vec<usize>,
    row_idx: Vec<usize>,
    values: Vec<f64>,
    /// `row_slots[r]`: value positions of the row's entries, in the order they were declared.
    row_slots: Vec<Vec<usize>>,
    symbolic: SymbolicLu<usize>,
    numeric: NumericLu<usize, f64>,
    memory: MemBuffer,
    factored: bool,
    factorizations: usize,
    refinements: usize,
}

impl LuSystem {
    fn new(row_cols: Vec<Vec<usize>>) -> Result<Self, EllipticError> {
        let n = row_cols.len();
        let mut columns = vec![Vec::new(); n];
        for (row, cols) in row_cols.iter().enumerate() {
            for &col in cols {
                columns[col].push(row);
            }
        }
        let mut col_ptr = Vec::with_capacity(n + 1);
        let mut row_idx = Vec::new();
        col_ptr.push(0);
        for column in &mut columns {
            column.sort_unstable();
            if column.windows(2).any(|w| w[0] == w[1]) {
                return Err(EllipticError::InvalidGrid(
                    "duplicate matrix entry (periodic direction needs at least 3 rows)".into(),
                ));
            }
            row_idx.extend_from_slice(column);
            col_ptr.push(row_idx.len());
        }
        let row_slots = row_cols
            .iter()
            .enumerate()
            .map(|(row, cols)| {
                cols.iter()
                    .map(|&col| {
                        let start = col_ptr[col];
                        start
                            + row_idx[start..col_ptr[col + 1]]
                                .binary_search(&row)
                                .expect("entry in its column")
                    })
                    .collect()
            })
            .collect();
        let pattern = SymbolicSparseColMatRef::new_checked(n, n, &col_ptr, None, &row_idx);
        let symbolic = factorize_symbolic_lu(pattern, LuSymbolicParams::default())
            .map_err(|error| EllipticError::Factorization(format!("{error:?}")))?;
        let memory = MemBuffer::new(
            symbolic
                .factorize_numeric_lu_scratch::<f64>(Par::Seq, Default::default())
                .or(symbolic.solve_in_place_scratch::<f64>(2, Par::Seq)),
        );
        let values = vec![0.0; row_idx.len()];
        Ok(Self {
            n,
            col_ptr,
            row_idx,
            values,
            row_slots,
            symbolic,
            numeric: NumericLu::new(),
            memory,
            factored: false,
            factorizations: 0,
            refinements: 0,
        })
    }

    fn factor(&mut self) -> Result<(), EllipticError> {
        let n = self.n;
        let pattern =
            SymbolicSparseColMatRef::new_checked(n, n, &self.col_ptr, None, &self.row_idx);
        self.symbolic
            .factorize_numeric_lu(
                &mut self.numeric,
                SparseColMatRef::new(pattern, &self.values),
                Par::Seq,
                MemStack::new(&mut self.memory),
                Default::default(),
            )
            .map_err(|error| EllipticError::Factorization(format!("{error:?}")))?;
        self.factored = true;
        self.factorizations += 1;
        Ok(())
    }

    /// Apply the latest factorization in place (column-major, `columns` columns).
    fn apply(&mut self, rhs: &mut [f64], columns: usize) {
        LuRef::new_unchecked(&self.symbolic, &self.numeric).solve_in_place_with_conj(
            Conj::No,
            MatMut::from_column_major_slice_mut(rhs, self.n, columns),
            Par::Seq,
            MemStack::new(&mut self.memory),
        );
    }

    /// `residual = b − A x` for the current values; returns `max_c ‖r_c‖∞ / ‖b_c‖∞`.
    fn residual(&self, b: &[f64], x: &[f64], columns: usize, residual: &mut [f64]) -> f64 {
        let n = self.n;
        residual.copy_from_slice(b);
        let mut worst: f64 = 0.0;
        for column in 0..columns {
            let offset = column * n;
            for col in 0..n {
                let value = x[offset + col];
                for slot in self.col_ptr[col]..self.col_ptr[col + 1] {
                    residual[offset + self.row_idx[slot]] -= self.values[slot] * value;
                }
            }
            let scale = b[offset..offset + n]
                .iter()
                .fold(0.0_f64, |m, v| m.max(v.abs()));
            let error = residual[offset..offset + n]
                .iter()
                .fold(0.0_f64, |m, v| m.max(v.abs()));
            let relative = if scale > 0.0 {
                error / scale
            } else if error > 0.0 {
                f64::INFINITY
            } else {
                0.0
            };
            worst = if relative.is_nan() {
                f64::NAN
            } else {
                worst.max(relative)
            };
        }
        worst
    }

    /// Overwrite `rhs` (column-major, `columns` columns) with the solution for the current values;
    /// returns the relative residual. The previous factorization is reused with iterative
    /// refinement from `guess` while that reaches `REFINE_TARGET`; otherwise the values are
    /// refactored and solved directly.
    fn solve(
        &mut self,
        rhs: &mut [f64],
        columns: usize,
        guess: &[f64],
    ) -> Result<f64, EllipticError> {
        let b = rhs.to_vec();
        let mut residual = vec![0.0; b.len()];
        if self.factored {
            let mut x = guess.to_vec();
            let mut previous = f64::INFINITY;
            for sweep in 0..=REFINE_SWEEPS {
                let relative = self.residual(&b, &x, columns, &mut residual);
                if relative <= REFINE_TARGET {
                    rhs.copy_from_slice(&x);
                    return Ok(relative);
                }
                if sweep == REFINE_SWEEPS || relative.is_nan() || relative >= REFINE_RATE * previous
                {
                    break;
                }
                previous = relative;
                self.apply(&mut residual, columns);
                for (value, correction) in x.iter_mut().zip(&residual) {
                    *value += correction;
                }
                self.refinements += 1;
            }
        }
        self.factor()?;
        self.apply(rhs, columns);
        let relative = self.residual(&b, rhs, columns, &mut residual);
        if relative.is_nan() || relative > RESIDUAL_BOUND {
            return Err(EllipticError::Residual { residual: relative });
        }
        Ok(relative)
    }
}

/// Neighbour of an unknown: its node index and period shift.
#[derive(Debug, Clone, Copy)]
struct Neighbour {
    node: usize,
    shift: f64,
}

/// Index bookkeeping and linear systems of one grid (independent of the iterate).
struct Picard {
    unknowns: Vec<usize>,
    neighbours: Vec<[Neighbour; 8]>,
    x_system: LuSystem,
    /// x unknown id of each node (Free only).
    x_id: Vec<Option<usize>>,
    /// y-system when sliding nodes exist: y unknown id of each node (Free and SlidingY), the
    /// sliding nodes in node order, their partner nodes, and the system.
    y_id: Vec<Option<usize>>,
    sliding: Vec<(usize, usize)>,
    y_system: Option<LuSystem>,
}

impl Picard {
    fn new(grid: &StructuredGrid) -> Result<Self, EllipticError> {
        let (ni, nj) = (grid.ni, grid.nj);
        if grid.kinds.len() != ni * nj {
            return Err(EllipticError::InvalidGrid("kinds length".into()));
        }
        if grid.cell_mask.len() != (ni.max(1) - 1) * grid.cell_rows() {
            return Err(EllipticError::InvalidGrid("cell mask length".into()));
        }
        if grid.period.is_some() && nj < 3 {
            return Err(EllipticError::InvalidGrid(
                "a periodic direction needs at least 3 rows".into(),
            ));
        }
        let mut x_id = vec![None; ni * nj];
        let mut unknowns = Vec::new();
        let mut neighbours = Vec::new();
        for i in 0..ni {
            for j in 0..nj {
                let node = grid.index(i, j);
                if grid.kinds[node] != NodeKind::Free {
                    continue;
                }
                if i == 0 || i + 1 == ni {
                    return Err(EllipticError::InvalidGrid(format!(
                        "free node ({i}, {j}) on a first/last column"
                    )));
                }
                let mut stencil = [Neighbour {
                    node: 0,
                    shift: 0.0,
                }; 8];
                for (slot, (di, dj)) in OFFSETS.iter().enumerate() {
                    let i2 = (i as isize + di) as usize;
                    let (nb, shift) = grid.wrap(i2, j as isize + dj).ok_or_else(|| {
                        EllipticError::InvalidGrid(format!(
                            "free node ({i}, {j}) on a non-periodic boundary row"
                        ))
                    })?;
                    if grid.kinds[nb] == NodeKind::Inactive {
                        return Err(EllipticError::InvalidGrid(format!(
                            "free node ({i}, {j}) next to an inactive node"
                        )));
                    }
                    stencil[slot] = Neighbour { node: nb, shift };
                }
                x_id[node] = Some(unknowns.len());
                unknowns.push(node);
                neighbours.push(stencil);
            }
        }
        let rows = |id: &[Option<usize>]| -> Vec<Vec<usize>> {
            unknowns
                .iter()
                .enumerate()
                .map(|(r, _)| {
                    let mut cols = vec![r];
                    cols.extend(neighbours[r].iter().filter_map(|nb| id[nb.node]));
                    cols
                })
                .collect()
        };
        let x_system = LuSystem::new(rows(&x_id))?;
        let mut sliding = Vec::new();
        for i in 0..ni {
            for j in 0..nj {
                let node = grid.index(i, j);
                if grid.kinds[node] != NodeKind::SlidingY {
                    continue;
                }
                let partner_i = if i == 0 {
                    1
                } else if i + 1 == ni {
                    ni - 2
                } else {
                    return Err(EllipticError::InvalidGrid(format!(
                        "sliding node ({i}, {j}) not on a first/last column"
                    )));
                };
                let partner = grid.index(partner_i, j);
                if grid.kinds[partner] == NodeKind::Inactive {
                    return Err(EllipticError::InvalidGrid(format!(
                        "sliding node ({i}, {j}) next to an inactive node"
                    )));
                }
                sliding.push((node, partner));
            }
        }
        let mut y_id = x_id.clone();
        let y_system = if sliding.is_empty() {
            None
        } else {
            for (k, (node, _)) in sliding.iter().enumerate() {
                y_id[*node] = Some(unknowns.len() + k);
            }
            let mut y_rows = rows(&y_id);
            for (k, (_, partner)) in sliding.iter().enumerate() {
                let mut cols = vec![unknowns.len() + k];
                cols.extend(y_id[*partner]);
                y_rows.push(cols);
            }
            Some(LuSystem::new(y_rows)?)
        };
        Ok(Self {
            unknowns,
            neighbours,
            x_system,
            x_id,
            y_id,
            sliding,
            y_system,
        })
    }

    /// Stencil weights of unknown `r` in `OFFSETS` order.
    fn weights(
        &self,
        grid: &StructuredGrid,
        points: &[Point],
        r: usize,
        phi: f64,
        psi: f64,
    ) -> [f64; 8] {
        let nb = &self.neighbours[r];
        let value = |slot: usize| shifted(points[nb[slot].node], nb[slot].shift, grid.period);
        let (east, west, north, south) = (value(6), value(1), value(4), value(3));
        let x_xi = [0.5 * (east[0] - west[0]), 0.5 * (east[1] - west[1])];
        let x_eta = [0.5 * (north[0] - south[0]), 0.5 * (north[1] - south[1])];
        let alpha = x_eta[0] * x_eta[0] + x_eta[1] * x_eta[1];
        let beta = x_xi[0] * x_eta[0] + x_xi[1] * x_eta[1];
        let gamma = x_xi[0] * x_xi[0] + x_xi[1] * x_xi[1];
        let den = 2.0 * (alpha + gamma);
        let cross_minus = -0.5 * beta / den;
        let cross_plus = 0.5 * beta / den;
        [
            cross_minus,
            alpha * (1.0 - 0.5 * phi) / den,
            cross_plus,
            gamma * (1.0 - 0.5 * psi) / den,
            gamma * (1.0 + 0.5 * psi) / den,
            cross_plus,
            alpha * (1.0 + 0.5 * phi) / den,
            cross_minus,
        ]
    }

    /// One frozen-coefficient step: the solution of the linear system (all other nodes copied).
    fn step(
        &mut self,
        grid: &StructuredGrid,
        points: &[Point],
        phi: &[f64],
        psi: &[f64],
    ) -> Result<(Vec<Point>, f64), EllipticError> {
        let n = self.unknowns.len();
        let tau = grid.period.unwrap_or([0.0, 0.0]);
        let mut rhs_x = vec![0.0; 2 * n];
        let mut rhs_y = self
            .y_system
            .as_ref()
            .map(|system| vec![0.0; system.n])
            .unwrap_or_default();
        for r in 0..n {
            let node = self.unknowns[r];
            let w = self.weights(grid, points, r, phi[node], psi[node]);
            let slots = &self.x_system.row_slots[r];
            self.x_system.values[slots[0]] = 1.0;
            let mut position = 1;
            for (slot, nb) in self.neighbours[r].iter().enumerate() {
                let wv = w[slot];
                if self.x_id[nb.node].is_some() {
                    self.x_system.values[slots[position]] = -wv;
                    position += 1;
                    if nb.shift != 0.0 {
                        rhs_x[r] += (wv * nb.shift) * tau[0];
                        rhs_x[n + r] += (wv * nb.shift) * tau[1];
                    }
                } else {
                    let value = shifted(points[nb.node], nb.shift, grid.period);
                    rhs_x[r] += wv * value[0];
                    rhs_x[n + r] += wv * value[1];
                }
            }
            if let Some(system) = self.y_system.as_mut() {
                let slots = &system.row_slots[r];
                system.values[slots[0]] = 1.0;
                let mut position = 1;
                for (slot, nb) in self.neighbours[r].iter().enumerate() {
                    let wv = w[slot];
                    if self.y_id[nb.node].is_some() {
                        system.values[slots[position]] = -wv;
                        position += 1;
                        if nb.shift != 0.0 {
                            rhs_y[r] += (wv * nb.shift) * tau[1];
                        }
                    } else {
                        let value = shifted(points[nb.node], nb.shift, grid.period);
                        rhs_y[r] += wv * value[1];
                    }
                }
            }
        }
        let mut residual = 0.0_f64;
        let mut out = points.to_vec();
        if let Some(system) = self.y_system.as_mut() {
            for (k, (_, partner)) in self.sliding.iter().enumerate() {
                let row = n + k;
                let slots = &system.row_slots[row];
                system.values[slots[0]] = 1.0;
                if self.y_id[*partner].is_some() {
                    system.values[slots[1]] = -1.0;
                } else {
                    rhs_y[row] = points[*partner][1];
                }
            }
            let mut x_only = rhs_x[..n].to_vec();
            let guess_x = self
                .unknowns
                .iter()
                .map(|&u| points[u][0])
                .collect::<Vec<_>>();
            let guess_y = self
                .unknowns
                .iter()
                .chain(self.sliding.iter().map(|(node, _)| node))
                .map(|&u| points[u][1])
                .collect::<Vec<_>>();
            residual = residual.max(self.x_system.solve(&mut x_only, 1, &guess_x)?);
            residual = residual.max(system.solve(&mut rhs_y, 1, &guess_y)?);
            for (r, node) in self.unknowns.iter().enumerate() {
                out[*node] = [x_only[r], rhs_y[r]];
            }
            for (k, (node, _)) in self.sliding.iter().enumerate() {
                out[*node][1] = rhs_y[n + k];
            }
        } else {
            let guess = (0..2)
                .flat_map(|c| self.unknowns.iter().map(move |&u| points[u][c]))
                .collect::<Vec<_>>();
            residual = residual.max(self.x_system.solve(&mut rhs_x, 2, &guess)?);
            for (r, node) in self.unknowns.iter().enumerate() {
                out[*node] = [rhs_x[r], rhs_x[n + r]];
            }
        }
        Ok((out, residual))
    }

    fn factorizations(&self) -> usize {
        self.x_system.factorizations + self.y_system.as_ref().map_or(0, |s| s.factorizations)
    }

    fn refinements(&self) -> usize {
        self.x_system.refinements + self.y_system.as_ref().map_or(0, |s| s.refinements)
    }

    fn moving(&self) -> impl Iterator<Item = usize> + '_ {
        self.unknowns
            .iter()
            .copied()
            .chain(self.sliding.iter().map(|(node, _)| *node))
    }
}

/// A grid whose minimum guarded SCJ is not positive (NaN included) is folded.
fn folded_by(min_scj: f64) -> bool {
    min_scj.is_nan() || min_scj <= 0.0
}

/// Solve the grid in place. `phi`, `psi` hold one control value per node and are updated in place
/// by `feedback` (if any) before each of the first `options.feedback_steps` positivity-guarded
/// steps; afterwards they stay frozen.
pub fn solve(
    grid: &StructuredGrid,
    points: &mut [Point],
    phi: &mut [f64],
    psi: &mut [f64],
    options: &EllipticOptions,
    feedback: Option<&mut ControlFeedback<'_>>,
) -> Result<EllipticReport, EllipticError> {
    solve_cached(grid, points, phi, psi, options, feedback, None)
}

/// The Picard bookkeeping of one grid layout (symbolic LU and the last numeric factorization),
/// reusable by every grid with the same layout: the spans of a span-consistent stack.
pub struct PicardCache {
    picard: Picard,
    ni: usize,
    nj: usize,
    kinds: Vec<NodeKind>,
}

/// [`solve`] reusing the Picard bookkeeping in `cache` when it holds the same layout (the
/// previous factorization then starts the iterative refinement), and leaving this grid's in it.
/// The report counts only this solve's factorizations and refinement sweeps.
pub fn solve_cached(
    grid: &StructuredGrid,
    points: &mut [Point],
    phi: &mut [f64],
    psi: &mut [f64],
    options: &EllipticOptions,
    mut feedback: Option<&mut ControlFeedback<'_>>,
    cache: Option<&mut Option<PicardCache>>,
) -> Result<EllipticReport, EllipticError> {
    let node_count = grid.ni * grid.nj;
    if points.len() != node_count || phi.len() != node_count || psi.len() != node_count {
        return Err(EllipticError::InvalidGrid(
            "points/controls do not match the array".into(),
        ));
    }
    let reusable = |c: &PicardCache| c.ni == grid.ni && c.nj == grid.nj && c.kinds == grid.kinds;
    let (mut picard, mut slot) = match cache {
        Some(slot) => match slot.take() {
            Some(cached) if reusable(&cached) => (cached.picard, Some(slot)),
            _ => (Picard::new(grid)?, Some(slot)),
        },
        None => (Picard::new(grid)?, None),
    };
    let factorizations_before = picard.factorizations();
    let refinements_before = picard.refinements();
    let moving = picard.moving().collect::<Vec<_>>();
    let mut x = points.to_vec();
    let initial_min_scj = grid.min_cell_scj(&x);
    let mut folded = folded_by(initial_min_scj);
    let mut history = Vec::new();
    let mut scj_history = Vec::new();
    let (mut untangle, mut backtracks, mut feedback_updates) = (0, 0, 0);
    let mut termination = Termination::MaxIterations;
    let mut iterations = 0;
    let mut max_residual = 0.0_f64;
    let mut delta = vec![[0.0; 2]; node_count];
    for step_index in 1..=options.max_steps {
        iterations = step_index;
        if let Some(callback) = feedback.as_mut()
            && !folded
            && feedback_updates < options.feedback_steps
        {
            callback(&x, phi, psi);
            feedback_updates += 1;
        }
        let (x_new, residual) = picard.step(grid, &x, phi, psi)?;
        max_residual = max_residual.max(residual);
        let mut largest = 0.0_f64;
        for &node in &moving {
            let d = [x_new[node][0] - x[node][0], x_new[node][1] - x[node][1]];
            largest = largest.max(d[0].abs()).max(d[1].abs());
            delta[node] = d;
        }
        if folded {
            x = x_new;
            untangle += 1;
            let scj = grid.min_cell_scj(&x);
            folded = folded_by(scj);
            history.push(largest / options.length_scale);
            scj_history.push(scj);
            if folded && untangle >= options.untangle_max {
                termination = Termination::UntangleFailed;
                break;
            }
            continue;
        }
        let mut omega = 1.0;
        let mut accepted = None;
        let mut trial = x.clone();
        for _ in 0..options.halvings {
            for &node in &moving {
                trial[node] = [
                    x[node][0] + omega * delta[node][0],
                    x[node][1] + omega * delta[node][1],
                ];
            }
            let scj = grid.min_cell_scj(&trial);
            if scj > 0.0 {
                accepted = Some(scj);
                break;
            }
            omega *= 0.5;
            backtracks += 1;
        }
        let Some(scj) = accepted else {
            termination = Termination::PositivityLimited;
            break;
        };
        std::mem::swap(&mut x, &mut trial);
        let step = omega * largest / options.length_scale;
        history.push(step);
        scj_history.push(scj);
        if step < options.tolerance
            && (feedback.is_none() || feedback_updates >= options.feedback_steps)
        {
            termination = Termination::Converged;
            break;
        }
    }
    points.copy_from_slice(&x);
    let mut hasher = Sha256::new();
    for value in &history {
        hasher.update(value.to_le_bytes());
    }
    let factorizations = picard.factorizations() - factorizations_before;
    let refinement_sweeps = picard.refinements() - refinements_before;
    if let Some(slot) = slot.as_mut() {
        **slot = Some(PicardCache {
            picard,
            ni: grid.ni,
            nj: grid.nj,
            kinds: grid.kinds.clone(),
        });
    }
    Ok(EllipticReport {
        iterations,
        termination,
        untangle_steps: untangle,
        backtracks,
        feedback_updates,
        step_history: history,
        min_scj_history: scj_history,
        history_sha256: hex::encode(hasher.finalize()),
        max_relative_residual: max_residual,
        initial_min_scj,
        factorizations,
        refinement_sweeps,
    })
}
