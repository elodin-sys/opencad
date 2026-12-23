"""SU2 adapter: steady compressible RANS of one blade passage (SU2 v8, SST or SA, walls resolved to y+ about 1).

The passage is meshed from the placed geometry, never from the fluid body's tessellation: a cascade by OpenGrid's OH template
(`opengrid.mesh_cascade`) from the mid-span section of its blade body (2-D, translation-periodic), a single rotor by OpenGrid's
stacked OH row (`opengrid.mesh_row`, on the spec `opengrid.intake` seals from `rotor_geometry`'s stream-surface cuts of its blade
body, the hub surfaces of every other solid in the simulation and the shroud's inner surface; 3-D, rotation-periodic, the tip
clearance meshed as a gap), and a stage's rows the same way, one OpenGrid row per zone between the stage's stations. The fluid
body bounds the analysis: its inlet and outlet boundaries are the inlet and outlet planes.
Each mesh level runs as one container job that marches through the operating cases in order, each case restarting from the
previous one's solution (a compressor speedline from choke toward stall), with Giles boundaries (total pressure and
temperature in; average static pressure or a target mass flow out), rotationally or translationally periodic sides, and the
rotor in a rotating frame (shroud and stationary hub held still). Observables are computed from the converged surface data:
energy-averaged total pressure and mass-averaged total temperature on the outlet and inlet planes (as NASA reduces Rotor 37),
blade-surface isentropic Mach number and heat-transfer coefficient, and spanwise profiles along an observable's line. Each
value carries the spread of its last TAIL of iterations and the mesh ladder's grid-convergence index (opencad.sim.study)."""

from __future__ import annotations

import csv
import hashlib
import itertools
import json
import math
import os
import re
import shutil
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from opencad.io import dump_json, load_json
from opencad.sim import su2_checkpoints, su2_leak_endpoint
from opencad.sim import su2_terminal, su2_trials
from opencad.sim import (
    FORMAL_ORDER,
    TAIL,
    failed,
    predict,
    refinement,
    runtime,
    study,
    su2_boundary,
    tail,
    unavailable,
)
from opencad.sim.series_resolution import series_study

DOC = """`su2` — physics cfd_compressible (steady compressible RANS of one blade passage, SU2 v8, SST or SA, walls resolved to
y+ about 1): bodies [fluid, blade body, (hub bodies, shroud body)]. The adapter builds a structured passage mesh itself from the
placed bodies (it never meshes the fluid body), so the fluid body only bounds the analysis: name its inlet and outlet boundaries
as planes normal to the flow direction (the inlet plane where the inlet conditions hold, the outlet where the exit pressure is
set or measured).
settings.stage_checkpoints optionally retains a nominated native pair on fresh two-row SST cases. See cfd/su2-stage-checkpoints.md.
settings.stage_tip_refinement is an explicit stage-only JSON object in a string such as '{"row":"rotor"}' (optional split_fraction): after
OpenGrid writes the ordinary multizone mesh and row manifests, subdivide that rotating row's qualified two-ring tip cap and
adjoining passage fan, re-audit the resulting SU2 zone with OpenGrid, and refuse an unsupported or failed candidate before solve setup.
settings.passage: `cascade` (2-D linear cascade: settings.blade_body the vane, settings.pitch_mm the pitch, settings.pitch_axis and
settings.span_axis among x|y|z; the vane's mid-span section is meshed by OpenGrid's OH template, an O-ring of wall layers in
one pitch-periodic passage block, translation-periodic) or `rotor` (3-D: settings.blade_body
the rotating body carrying the blades and its hub, settings.shroud_body the stationary casing, settings.blade_count N; every other
solid in `bodies` is a hub piece, rotating when its joint rotates; the joint of blade_body gives the axis and speed; the tip
clearance is measured from the geometry; rotationally periodic 360/N, rotating frame; meshed by OpenGrid's stacked OH row, the
clearance as a gap that continues the passage and the O-ring over a hexahedral blade footprint) or `stage` (3-D, several rows in
flow order: settings.rows the blade bodies, settings.shroud_bodies the bodies whose bands form the casing (the casing, and a vane
ring's outer band), both a JSON list in a string or comma-separated names, settings.blade_counts optional; the first row that
turns with a rotating joint (its own or one up its chain, a disc rigid on a turning drum) gives the axis and speed; one
passage per row, each OpenGrid's stacked OH row between its own stations, each in its own zone (rotating frame or fixed, a turning
drum under a fixed row a moving wall), joined by mixing planes at settings.interfaces_mm or mid-way across each axial gap;
the whole-annulus mass flow is conserved across them). A compressor-map stage may instead declare all N+1
settings.station_planes_mm and unique station_ids, plus one row_clearances_mm value per named row; its output records both
sides of every mixing plane and every row's PR/TR/efficiency.
For a single rotor, settings.interior_station_planes_mm and matching unique interior_station_ids declare ordered planes
strictly inside the physical inlet/outlet boundaries. OpenGrid holds one structured column on each exact plane; they are not
SU2 boundary markers. Native conservative restart fields produce a separate station mass/pressure/temperature/velocity and
PR/TR/efficiency report; the registered sparse rake remains a diagnostic beside it. By default scored observables retain their
boundary reductions. settings.observable_station_source=interior requires exactly two configured interior planes and selects
their conservative scalar mass flow, PR, TR, efficiency and exit angle instead; physical-boundary mass conservation remains
separate. Without an exact conservative interior radial profile (currently unavailable), a declared line observable remains
in the result as an explicit unavailable/censored prediction; it is never sampled from the physical outlet and relabelled.
For stage interfaces, settings.interface_conservation_tolerance is the inclusive relative flux-error limit (default 0.001).
settings.interface_mass_tolerance, settings.interface_total_enthalpy_tolerance and settings.interface_tangential_momentum_tolerance
override the common limit for those station fluxes when specified. The measured defects always use the last 20% of the
history. That tail is judged only when every contributing solve converged; an unconverged tail stays reported and unjudged.
The hub is the outermost surface of revolution under the blades on any solid (a vane ring's inner band too), turning
where the body bounding the flow turns; a cavity mouth narrower than settings.cavity_bridge_mm (6) is bridged. A row's gap is
measured (under 0.05 mm is attached): a tip gap at the casing, or a cantilevered row's gap at the hub (not both).
Inputs (SI, optional, air by default): gamma (1.4), gasConstant (287.058 J/kg/K), muRef (1.716e-5 Pa s) at tRef (273.15 K) with
sutherlandConstant (110.4 K), prandtl (0.72).
Operating case values (names configurable): inletTotalPressurePa (settings.p0_key), inletTotalTemperatureK (settings.t0_key),
speedRpm (settings.speed_key; else the joint drive), and the outlet: outletStaticPressurePa (settings.outlet_key; the
circumferentially and spanwise averaged static pressure) or massFlowKgs (settings.mass_flow_key; the whole annulus for a rotor,
per metre of span for a cascade: the outlet pressure is searched for, stepped up from the previous case's or from
settings.back_pressure_start (default the inlet total pressure) by back_pressure_step (4 % of it, growing to
back_pressure_step_max, 15 %) in warm-started runs of step_iterations (1500) until settled steps bracket the target, then
regula falsi (Illinois) to mass_flow_tolerance (0.2 %) in at most max_steps (14); a step whose inlet or outlet mass flow still
drifts, or whose outlet flow still differs from its inlet flow, by more than the tolerance runs on, up to settle_steps (3) more
times (within three tolerances of the target it also has to hold from one run to the next), and a step that never settles
only says which way to go, never bounds the search (a choked rotor's inlet flow holds while its outlet flow recovers); every
step starts from the solution at the highest back pressure not above its own, so a separation from a higher one is never
carried down, and ramps the outlet pressure up from that solution's over back_pressure_ramp_iterations (300; a converged
passage near stall diverges on a jump of a kilopascal); a stage matches its first row's inlet flow (the orifice's) and
balances each row on its own, since its mixing planes lose some mass in steady state; the long final solve is held on the
target: when it settles outside the tolerance, the back pressure is corrected with the characteristic's slope from the settled
steps and the solve continued for half its iterations, final_corrections (2) times at most; a case with no solution to start
from is throttled up from back_pressure_start, never dropped at a coarser level's pressure; past a step that stalls the passage
the search bisects toward the stall pressure from the highest one that held (within 2 % of it at most 0.5 % at a time, within
1 % with twice the settling), and a target beyond the stall stops the search at the stall resolved to 0.1 % (done.json
stall_pressure); on
a ladder the coarsest level searches first and its converged pressures start the finer levels' searches with
back_pressure_step_hinted (1 %); a near-choke compressor passes the same mass flow over a wide range of back pressures, so a
mass flow never sets the pressure in one solve), inletTurbulencePct (default 3), inletFlowAngleDeg
(default 0, from the axial direction toward the pitch direction), wallTemperatureK (settings.wall_temperature_key: an isothermal
all-wall condition, needed for heat transfer; otherwise adiabatic walls). On a rotor or stage,
settings.wall_temperatures_k may instead be a JSON mapping from logical wall markers (blade, hub, hub_static, shroud,
shroud_static, or a stage's suffixed marker) to positive finite kelvin values; unlisted walls remain adiabatic. List a rotor's
cases in the order the speedline is marched, from
choke toward stall: each case starts from the previous case's solution. settings.back_pressure_fixed (Pa) holds a
target-mass-flow case at that outlet static pressure instead of searching: it is throttled up to it as its search opens
(cold from back_pressure_start, else on from the previous case's pressure; steps of back_pressure_step growing to
back_pressure_step_max, one run of step_iterations each from the solution below, the outlet ramped) and converged there, its
mass flow reported, not targeted; its configuration is the target case's but for that outlet value (a ladder at one back
pressure: `sim study <asm> <sim> --case <id> --set back_pressure_fixed=<Pa>`; a case with its own outlet pressure refuses it).
When a single-row or two-row target search exhausts its short trials, search.json records the untested pressure proposal
and identifies the last usable trial under pressure-search-recovery. The same recovery is available when the upper
pressure is a solver error and the credible measurements all exceed the final flow band. A measured flow collapse and
an interrupted or unavailable solver process have their own outcomes. The long solve requires a completed search.
For target-flow cases a terminal flow outside twice mass_flow_tolerance is recorded at its measured operating point and
excluded from the requested point's scalar and profile mesh studies. Fixed-pressure cases report their achieved flow.
The static-pressure search remains the default target-flow treatment. For a later solver diagnostic only,
settings.giles_mass_flow_outlet=true plus a finite positive settings.giles_mass_flow_gain selects stock SU2 8.5's Giles
MASS_FLOW_OUTLET instead. Its target is written in the outlet row's one-passage convention (including any hub leak added
downstream of the rig inlet); it is isolated from prediction scoring and cache identity, and is not a claim that SU2's
controller reaches the requested flow.
For single-row rotor target searches, search_evidence_bytes is an optional per-case, per-level byte limit (default 0).
New runs retain the raw applied configuration, terminal surface and history from the last native pass of each settled
search step, with provenance and compact station geometry in search-evidence/. The receipt reports missing or capped
trials. Enabling it does not rerun a cached solve or give a search step final-result credit.

A held case's run spans its jobs: raising `iterations` (its ceiling) continues it from its own last solution (a remote level
brings it back), each job's history kept (history_<n>.csv); a held level with no run of its own starts from the same
case's last solution under an earlier mesh key when its mesh.su2 is byte-identical to this level's (SHA-256) and holds the
same solution fields (kind same-mesh: the source's solve key, held iterations, settled flag and restart hash and the mesh hash
recorded in the start; a remesh sets every case's last solution aside in <sim>/same-mesh/<level>/<case>/ until the level's own
run has a result). A held case may use a read-only archive named by settings.same_mesh_from even at the current mesh key.
It starts a fresh history and keeps its full iteration ceiling. Any other case (a cascade,
a rotor or a stage, at an outlet pressure or searching for a target mass flow) with no run of its own starts the same way, before
the previous case's solution, when the source also ran at the same settings (its solve key, recomputed with this case's
configuration under its own mesh key); a search's first step is then at the back pressure the source converged at. A held
rotor level with no such start starts from the nearest coarser level whose same case has settled (settings.carry_from: the named coarser level's
latest solution instead, settled or not, its label, held iterations, settled flag and restart hash recorded in the start),
its solution carried to this level's points (inverse-distance weights of the 4 nearest points, periodic images included).
For a held rotor, settings.carry_wall_conditions=true preserves compatible heat-flux SA wall velocity and verified zero
wall turbulence during a new cross-grid carry. Its wall receipt records protected and unresolved junctions. Legacy
archives without the required geometry or compatible wall metadata use the ordinary carry. This optional startup choice
does not invalidate an existing solved case or alter same-mesh restarts. Inspect start.carry.wall_conditions for actual
coverage or the reason why the default carry was used.
For selected shared-fluid points of a held rotor, settings.carry_cell_points names a repository-relative or absolute JSON file
with version 1, source_mesh_sha256, target_mesh_sha256 and target_ids (1–32 distinct native target vertex IDs). On that target
a new cross-grid start scans the native source mesh for those points only. A uniquely certified strict hex interior uses
all eight shape weights. Boundary, ambiguous and outside points keep ordinary transfer. Inspect start.carry.cell_points for
per-point outcomes. The matching target solve key binds the registration; all other ladder levels retain their ordinary keys.
Each held run reports the settle test: over the whole held run each monitor's
change per 1,000 iterations and identifiable remaining change below 1e-5 in efficiency, 5e-5 in total-pressure ratio, 1e-5
in total-temperature ratio and 1e-3 kg/s in mass flow, and from its job before to its last the reduced efficiency and
total-pressure ratio within 5e-5.
Ladder: a cascade meshes every level from 2.5 to 0.5 with convex, SU2-accepted cells (1.0, 0.8, 0.64 is the tested ladder). A
single rotor's level 1.0 is about 1.8 million cells (Rotor 37), a level f being OpenGrid's refinement factor 1/f.
Settings (level 1.0; a level factor f scales every spacing by f): wall_um (first cell, 2), hmax_mm (largest passage cell, 1.0),
max_tangential_mm (largest along-blade spacing, defaults to hmax_mm), growth (1.18), le_mm (streamwise cell at the edges, 0.05),
inlet_mm (2.0), span_hmax_mm (1.5) (an OpenGrid row's gap layers
follow its spacing, as every OpenGrid count does),
iterations (8000 at level 1.0, scaled by 1/f), min_iterations (1500), cauchy_window (1000) and cauchy_eps (2e-7).
For a 2-D cascade, set at most one of wall_deviation_m (absolute metres) and wall_deviation_first_layer (multiple of the
level's first-cell height) to limit straight blade-face deviation from the canonical section at corresponding arclength.
cascade_mesh_wall_s optionally sets OpenGrid's planar mesh wall-clock budget per level in seconds (native default 5).
SU2 8.5 treats the legacy turbomachinery outlet flow as a reporting field and does not test its Cauchy convergence.
A positive integer cascade_surface_interval saves the full blade, inlet and outlet Tecplot surface at each positive native
inner index divisible by the interval and at the final index. The first update has index zero. Restart files retain their
ordinary frequency. The reported surface_samples belong to the surviving invocation, whose indices restart on a new solve.
For a stationary cascade, cascade_surface_convergence=true selects integrated outlet mass flow and both blade-force
components. An isothermal blade also requires total blade heat flux. SU2 tests each coefficient's mean relative
change over cauchy_window updates and writes its value to history.csv. The result records each terminal criterion.
adaptive_terminal_case (one operating-case name, default unset) optionally requires final adaptive convergence for its single-row rotor
target-flow search before their observed scalar or profile can qualify. Missing proof on a cached case leaves its terminal
state unverified without repeating the solve. The mesh-only verdict and finite terminal values are retained separately.
settle_stop (off; true, or a mapping of window 1000, hits 3, noise 0.5, every 100, start 2000: the driver stops a final solve
once its monitors' window means hold, settle_stop()), ramp_iterations (1000), limiter_freeze (the iteration the slope
limiter is frozen at on level 1.0, a level f at 1/f of it, and a retry after a divergence later still: never by default;
the edge-based limiter remains live on every passage), processes (local ranks per level; by default the levels run side by
side with the cores shared between them), timeout_s, cfl (10), cfl_max (20: higher ceilings
destabilise the finer levels), cfl_min (cfl / 4: SU2 halves the CFL down to it whenever the residual flip-flops, which a
plateaued residual always does, so the last stretch of every solve ran at 2.5; order 105: floor = ceiling = 100 settled
Rotor 37 levels 1 and 0.8 to 1e-7 per 1,000 iterations, while a 200 ceiling stalled level 0.8's cold start), cfl_linear_tol (unset: SU2's 1e-3; the linear residual under
which the CFL may rise, CFL_ADAPT_PARAM's fifth entry), linear_solver_error (1e-4), linear_solver_iter (10), multigrid (off;
a level count, or a mapping of levels, cycle V | W (V), pre_smooth, post_smooth, correction_smooth (a count per level, SU2's
when unset), damp_restriction, damp_prolongation (SU2's when unset) and giles_coarse (FROZEN_STATE | NONE, FROZEN_STATE): the
coarse levels' boundary flux at Giles markers; it runs on PATCHED_IMAGE, multigrid_lines()), machine
(compressor | turbine, for the efficiency definition), image, turbulence_model (SST | SA, SST), transition_model (none | LM:
Langtry-Menter on SST, for a laminar boundary layer at low freestream turbulence; it moves loss and heat transfer, not the
blade pressure distribution), sa_options (supported SU2 SA options, currently ROTATION; valid only with SA),
outlet_extension_mm (a cascade's passage continued this far past the fluid body's outlet plane
before the outlet pressure is imposed, 0: a transonic exit's trailing-edge shocks cross a plane close to the trailing edge,
and a one-dimensional outlet there displaces the suction-side shock; LS89 MUR47 needed 50 mm), gradient (GREEN_GAUSS for
rotor and stage passages, WEIGHTED_LEAST_SQUARES for cascades: chosen on the deleted H-grid rotor passage, at whose leading
edge weighted least squares let the blade's wall nodes by the tip and hub fall to a few kelvin, and every restart from such
a solution diverged), entropy_fix (Roe entropy fix, 0.2 for rotor and stage passages, 0.05 for cascades), limiter
(VAN_ALBADA_EDGE: the node-based Venkatakrishnan limiter made curved-wall cascades first order and mesh-dependent, while on
Rotor 37 it cooled leading-edge wall nodes to a few kelvin and diverged. VENKATAKRISHNAN and BARTH_JESPERSEN remain available
by explicit selection), moving_wall_rothalpy_energy (boolean; defaults to true on rotor and stage passages, false on
stationary cascades: writes SU2 8.5.0-oc1 patch 0010's MOVING_WALL_ROTHALPY_ENERGY= YES on rotating adiabatic walls,
eliminating the discarded u_grid . R_mom wall-work source that caused second-order tip-leading-edge dipoles on Stage 35
and coupling the implicit moving-wall no-slip row; set false only to reproduce stock SU2 8.5.0 or use an unpatched image),
hub_leakage (a net leak into a rotor
passage through the gap between the stationary hub upstream and the rotating one, a JSON object in a string: mass_flow_kgs (the whole annulus), gap_mm,
swirl (its absolute tangential speed over the disk's, 1.0), density_kgm3 (the case's inlet stagnation density), z_mm (the
upstream end of the rotating hub), row (a stage's row, 1); it enters as a mass-flow inlet on the stationary hub ending at
the gap, radially with the swirl, through the nominal strip, the gap times the passage's share of the hub's circumference
there, at the passage's leak over the density and that area, filled from the rotating hub upstream over the wall-free nodes
of the narrowest band of whole stationary faces clear of the rotating hub that carries it, so its mass flow and momentum do
not change with the mesh (a single rotor's and a stage row's alike); the reported and targeted mass
flow is then the inlet's, as an orifice upstream measures it, and every balance counts the leak).
Quantities: total_pressure_ratio (energy-averaged outlet total pressure over mass-averaged inlet total pressure),
total_temperature_ratio (mass-averaged), isentropic_efficiency (total to total: (PR^((g-1)/g) - 1)/(TR - 1) for a compressor),
mass_flow (kg/s through the outlet: the annulus for a rotor, per metre of span for a cascade), exit_flow_angle (deg, mass-averaged
absolute angle from axial at the outlet), isentropic_mach and heat_transfer_coefficient (W/m2/K = wall heat flux / (inlet total
temperature - wall temperature)) as series along the blade surface (a cascade; x = signed surface distance from the leading edge in
mm, positive on the suction side; the leading edge is the section's most upstream point along the axial direction and each side
ends at the trailing edge on its camber bisector, OpenGrid's planar-loop-edges/1, whose chord mesh.json records), and
total_pressure_ratio, total_temperature_ratio, isentropic_efficiency, exit_flow_angle as a
spanwise series at the outlet when the observable gives `line` (from the hub point to the casing point; x = % span; a rotor's or
stage's outlet is binned by radius between the line's end radii, wherever the line lies round the axis, each outlet face shared
among the bins its radial extent overlaps)."""

LEAK_PROFILE = "inlet_leak.dat"
IMAGE = "opencad/su2:8.5.0-oc1"  # one maintained patch set on the Studio and Azure
REMOTE_IMAGE = ("opencadhpc65eca3.azurecr.io/su2:8.5.0-oc1-amd64-v3"
                "@sha256:031787984d6ce5ac6726c3a422755271637961a2246b3a2eabebdde6b4ea890f")
QUALIFICATION_REMOTE_IMAGE = REMOTE_IMAGE
# Compatibility aliases: every OpenCAD SU2 run uses the same source-visible
# patch set; multigrid no longer selects a second image.
PATCHED_IMAGE = IMAGE
PATCHED_REMOTE_IMAGE = REMOTE_IMAGE
PATCHSET = {"name": "8.5.0-oc1", "base": "v8.5.0 12eb826f049ef7f67df974dfcb44cf36ee07c0f8",
            "sha256sums": "9bf9c4ea765f4515a27a90963e9fb4701756b313a0d028788e0863d0c82832a1",
            "patches": {"0001-mg-rotate-periodic.patch": "a47df96ea1585db5d555727bd325b3b6860196ea7b925dc5bdcc56ab74a34c10",
                        "0002-mg-giles-coarse-bc.patch": "6f555499b4f0aecd52a8979a3a38d4fa0c189d4eebde1fe6767c12b586d407c9",
                        "0003-sliding-quad-dual.patch": "f1c57d7ca2e7ef5ef2df1bc052e83c09a24a870f66ff38176c2b0c1b62019d7b",
                        "0004-sliding-periodic-image.patch": "7c24355cc1e744c65622d429b769b45c5e47411f072d83206fe517f2933ac784",
                        "0005-stage35-outlet-ring-selector.patch": "9ffef9d7ada5f420a5afe350385f4f22f59fba8b7bf16879a4fc9e72cd731234",
                        "0006-static-station-temperature-output.patch": "fac0006fd73dd8060953bea3dd0a3c1772845de4b87990e22b6d00a3816b8c6f",
                        "0007-steady-outlet-ramp-offset.patch": "a691374c579c9c2ad672e162aac1b24e8688d63c6bad22b3b13b1b5feb0fe277",
                        "0008-stage35-coupled-restart.patch": "0a996077e250d0bb67282085b3f443778e6123ac540c7389dddfa428c4de07e7",
                        "0009-fgmres-on-demand-basis.patch": "f0af1f34deafa54f0e6a112724f0c44f2eea4f10888048f5ac6f91b7db190257",
                        "0010-moving-wall-rothalpy-energy.patch": "1da8f7b88dcd4eb2562bc6d535b41154a42757b20a6d73b287696e0c63e83581",
                        "0011-mixing-plane-conservative-bias.patch": "4729c601495617a867c58b1eee387d42f6dc6b1673e5fa0a288ebc232935b82a"}}
PATCH_KEYS = ("MG_GILES_COARSE_BC", "MOVING_WALL_ROTHALPY_ENERGY", "MIXING_PLANE_CONSERVATIVE_BIAS")  # config keys stock SU2 8.5.0 refuses
# per passage kind: bump a kind's when its meshes change for the same inputs
MESH_REV = {"cascade": "7", "rotor": "9", "stage": "7"}
OG_STAGE_REV = "og-1"  # an OpenGrid stage's composition (zones, names, leak strip); OpenGrid's own build is in its mesh key
TIP_REFINEMENT_METHOD = "opengrid.tip-refinement/1"
CASCADE_MARKERS = ("inlet", "outlet", "blade", "periodic1", "periodic2")
SOLVE_REV = "1"
STAGE_TARGET_REV = "2"  # a stage's target cases: matched on the first row's inlet flow, balanced row by row
TWO_ROW_TARGET_REV = "4"  # reject an unresolved proposal from an exhausted two-row search
# what a remote level brings back: a stage writes one surface file per zone (surface_flow_<zone>.dat); a case's last solution,
# so a held case can be continued and a finer level started from it
PULL = ["log.*", "*.json", "*/", "*/log.su2", "*/history.csv", "*/surface_flow.dat", "*/surface_flow_*.dat", "*/done.json", "*/started.json",
        "*/failed-attempt-*/*",
        "*/fields*.f32", "*/restart.dat", "*/pressure-search-recovery*/manifest.json", "*/pressure-search-recovery*/step.cfg",
        "*/pressure-search-recovery*/step.csv", "*/pressure-search-recovery*/history.csv", "*/pressure-search-recovery*/zone_*.cfg",
        "*/pressure-search-recovery*/restart.dat", "*/pressure-search-recovery*/restart_[01].dat"]
FAILED_ATTEMPT_UPLOAD_EXCLUDE = ["failed-attempt-*", ".failed-attempt-*"]
PULL_EXCLUDE = [".failed-attempt-*", "*/initial*.dat", "*/good*.dat", "*/step*.dat", "*/seed*.dat", "mesh.su2", "*/flow*"]
MM = 1e-3
AXES = {"x": 0, "y": 1, "z": 2}
SCALARS = ("total_pressure_ratio", "total_temperature_ratio", "isentropic_efficiency", "mass_flow", "exit_flow_angle")
SURFACE_SERIES = ("isentropic_mach", "heat_transfer_coefficient")
INTERIOR_PROFILE_UNAVAILABLE = "exact conservative interior radial profile unavailable"


# ------------------------------------------------------------------------------------------------------------------ fluid


def gas(sim: Any) -> dict[str, float]:
    def v(key: str, default: float) -> float:
        return float(sim.inputs[key].value) if key in sim.inputs else default
    g, R = v("gamma", 1.4), v("gasConstant", 287.058)
    return {"gamma": g, "R": R, "cp": g * R / (g - 1), "mu_ref": v("muRef", 1.716e-5), "t_ref": v("tRef", 273.15),
            "sutherland": v("sutherlandConstant", 110.4), "prandtl": v("prandtl", 0.72)}


def case_values(sim: Any, case: Any, geom: Any, rotor: str | None) -> dict[str, Any]:
    """The operating point one case sets: inlet totals, outlet condition (its outlet pressure, or its target mass flow with
    settings.back_pressure_fixed as p_fixed), speed, turbulence, wall temperature."""
    s = sim.settings
    vals = dict(case.values) if case is not None else {}
    out: dict[str, Any] = {
        "p0": vals.get(str(s.get("p0_key", "inletTotalPressurePa"))),
        "t0": vals.get(str(s.get("t0_key", "inletTotalTemperatureK"))),
        "p_out": vals.get(str(s.get("outlet_key", "outletStaticPressurePa"))),
        "mdot": vals.get(str(s.get("mass_flow_key", "massFlowKgs"))),
        "tu": vals.get(str(s.get("turbulence_key", "inletTurbulencePct")), 3.0),
        "angle": vals.get(str(s.get("flow_angle_key", "inletFlowAngleDeg")), 0.0),
        "t_wall": vals.get(str(s.get("wall_temperature_key", "wallTemperatureK"))),
        "rpm": vals.get(str(s.get("speed_key", "speedRpm"))),
    }
    if out["rpm"] is None and rotor is not None:
        j = geom.joint_of(rotor)
        d = j.drive if j is not None else None
        if d is not None:
            out["rpm"] = d.speed if d.speed is not None else (vals.get(d.case_value) if d.case_value else None)
    missing = [k for k in ("p0", "t0") if out[k] is None]
    if out["p_out"] is None and out["mdot"] is None:
        missing.append("outlet static pressure or mass flow")
    if rotor is not None and out["rpm"] is None:
        missing.append("rotor speed")
    if missing:
        raise KeyError(f"case {getattr(case, 'id', None)}: missing {', '.join(missing)}")
    if s.get("back_pressure_fixed") is not None:
        if out["p_out"] is not None:
            raise KeyError(f"case {getattr(case, 'id', None)}: back_pressure_fixed holds a target-mass-flow case, and this case "
                           "sets its own outlet pressure")
        out["p_fixed"] = float(s["back_pressure_fixed"])
    return out


# --------------------------------------------------------------------------------------------------------------- geometry


def _shape(geom: Any, body: str) -> Any:
    return geom.shape(body)


def _edges_points(shape: Any, deflection: float = 0.002) -> list[np.ndarray]:
    """Points along every edge of a shape (mm), ordered along each edge."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GCPnts import GCPnts_QuasiUniformDeflection
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out = []
    ex = TopExp_Explorer(shape, TopAbs_EDGE)
    while ex.More():
        c = BRepAdaptor_Curve(TopoDS.Edge_s(ex.Current()))
        d = GCPnts_QuasiUniformDeflection(c, deflection)
        if d.IsDone() and d.NbPoints() > 1:
            out.append(np.array([[d.Value(i).X(), d.Value(i).Y(), d.Value(i).Z()] for i in range(1, d.NbPoints() + 1)]))
        ex.Next()
    return out


def _chain(pieces: list[np.ndarray], tol: float = 1e-4) -> list[np.ndarray]:
    """Join edge polylines end to end into closed loops."""
    pieces = [p for p in pieces if len(p) > 1]
    loops = []
    while pieces:
        cur = pieces.pop(0)
        changed = True
        while changed and pieces:
            changed = False
            for k, p in enumerate(pieces):
                if np.linalg.norm(cur[-1] - p[0]) < tol:
                    cur = np.vstack([cur, p[1:]])
                elif np.linalg.norm(cur[-1] - p[-1]) < tol:
                    cur = np.vstack([cur, p[::-1][1:]])
                elif np.linalg.norm(cur[0] - p[-1]) < tol:
                    cur = np.vstack([p, cur[1:]])
                elif np.linalg.norm(cur[0] - p[0]) < tol:
                    cur = np.vstack([p[::-1], cur[1:]])
                else:
                    continue
                pieces.pop(k)
                changed = True
                break
        loops.append(cur)
    return loops


def _section(shape: Any, face: Any) -> list[np.ndarray]:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section

    sec = BRepAlgoAPI_Section(shape, face)
    sec.Approximation(True)
    sec.Build()
    if not sec.IsDone():
        raise RuntimeError("section failed")
    return [lp for lp in _chain(_edges_points(sec.Shape())) if len(lp) > 8]


def _mid_span(geom: Any, body: str, span_axis: int) -> list[float]:
    """The point of the blade body's mid-span plane on the span axis (mm)."""
    lo, hi = geom.bbox(body)
    p = [0.0, 0.0, 0.0]
    p[span_axis] = 0.5 * (lo[span_axis] + hi[span_axis])
    return p


def cascade_section(geom: Any, body: str, span_axis: int, pitch_axis: int, axial_axis: int) -> np.ndarray:
    """The blade body's mid-span section as a closed loop in (axial, pitch) mm."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

    shape = _shape(geom, body)
    n = [0.0, 0.0, 0.0]
    n[span_axis] = 1.0
    face = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(*_mid_span(geom, body, span_axis)), gp_Dir(*n)), -1e4, 1e4, -1e4, 1e4).Face()
    loops = _section(shape, face)
    if not loops:
        raise ValueError(f"{body}: no section at mid-span")
    loop = max(loops, key=len)
    return loop[:, [axial_axis, pitch_axis]]


def cascade_provenance(geom: Any, body: str, span_axis: int, pitch_axis: int, axial_axis: int, axial_sign: float = 1.0) -> dict[str, Any]:
    """What OpenGrid seals with a cascade_section loop: the blade body's STEP, the mid-span plane in the assembly frame (mm; the
    loop's axial column runs along axial_sign times the axial axis) and how the loop was cut."""
    from opencad.paths import REPO_ROOT

    step = Path(geom.step(body)).resolve()
    path = step.relative_to(REPO_ROOT).as_posix() if step.is_relative_to(REPO_ROOT) else str(step)
    normal, pitchwise = np.eye(3)[span_axis].tolist(), np.eye(3)[pitch_axis].tolist()
    axial = (axial_sign * np.eye(3)[axial_axis] + 0.0).tolist()
    return {"name": f"{body}-mid-span", "sources": [(path, _file_hash(step), f"placed blade body {body}")],
            "plane": (_mid_span(geom, body, span_axis), normal, axial, pitchwise),
            "authority": f"mid-span section of the placed blade body {body}, as the opencad su2 cascade adapter cuts it",
            "extractor": ("opencad.sim.su2.cascade_section: OCP BRepAlgoAPI_Section with the mid-span plane (approximation on), "
                          "GCPnts_QuasiUniformDeflection 0.002 mm, chain tolerance 1e-4 mm, longest loop, (axial, pitch) columns")}


def _revolution_points(shape: Any, o: np.ndarray, ax: np.ndarray, n: int = 241, below: float | None = None,
                       above: float | None = None, min_span: float = 0.0) -> list[np.ndarray]:
    """The meridian (z, r) of every face of a shape that is a surface of revolution about the axis (o, ax), ordered by z; only
    faces with a mean radius under `below` / over `above` when given (a bladed hub's trimmed blade tips are faces of
    revolution too, and so is a vane ring's hub), spanning at least `min_span` radians about the axis (a cantilevered vane's
    tip spans its thickness, the endwall between blades most of a pitch). Only a shape with no analytic face about the axis
    (supplied CAD that went through IGES or a NURBS-only exporter) has its other faces read by _numeric_meridian."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_SurfaceOfRevolution, GeomAbs_Torus
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out, coaxial = [], 0
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        f = TopoDS.Face_s(ex.Current())
        s = BRepAdaptor_Surface(f)
        if s.GetType() in (GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_SurfaceOfRevolution, GeomAbs_Torus):
            u0, u1 = s.FirstUParameter(), s.LastUParameter()
            vs = np.linspace(s.FirstVParameter(), s.LastVParameter(), n)
            meridians = []
            for uu in (u0 + 0.25 * (u1 - u0), u0 + 0.75 * (u1 - u0)):  # U is the angle about the surface's own axis
                w = np.array([[s.Value(uu, vv).X(), s.Value(uu, vv).Y(), s.Value(uu, vv).Z()] for vv in vs]) - o
                z = w @ ax
                meridians.append(np.column_stack([z, np.linalg.norm(w - np.outer(z, ax), axis=1)]))
            a, b = meridians
            same_axis = float(np.max(np.abs(a - b))) < 1e-4 * max(float(np.max(a[:, 1])), 1.0)
            r_mean = float(np.mean(a[:, 1]))
            if same_axis and np.ptp(a[:, 0]) > 1e-6 and (below is None or r_mean < below) and (above is None or r_mean > above) \
                    and u1 - u0 >= min_span:
                out.append(a[np.argsort(a[:, 0])])  # (np.ptp: an end face has no axial extent)
            coaxial += same_axis
        ex.Next()
    if coaxial:
        return out
    for f in _numeric_faces(shape):
        found = _numeric_meridian(f, o, ax)
        if found is not None:
            a, turn = found
            r_mean = float(np.mean(a[:, 1]))
            if np.ptp(a[:, 0]) > 1e-6 and (below is None or r_mean < below) and (above is None or r_mean > above) \
                    and turn >= min_span:
                out.append(a[np.argsort(a[:, 0], kind="stable")])
    return out


REVOLUTION_SAMPLES = 33  # a non-analytic face's (u, v) grid for the numeric surface-of-revolution test, each way
REVOLUTION_TOLERANCE = 1e-4  # the samples' largest distance from the meridian, relative to the face's largest radius


def _numeric_faces(shape: Any) -> list[Any]:
    """The faces of a shape that are neither planes nor analytic surfaces of revolution (B-spline, Bezier, offset, ...)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_SurfaceOfRevolution, GeomAbs_Torus
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    plain = (GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_SurfaceOfRevolution, GeomAbs_Torus)
    out, ex = [], TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        f = TopoDS.Face_s(ex.Current())
        if BRepAdaptor_Surface(f).GetType() not in plain:
            out.append(f)
        ex.Next()
    return out


def _numeric_meridian(face: Any, o: np.ndarray, ax: np.ndarray) -> tuple[np.ndarray, float] | None:
    """A face of any surface type as a surface of revolution about the axis (o, ax): its meridian (z, r) mm and the angle it
    spans about the axis (rad), when the REVOLUTION_SAMPLES-square grid over its (u, v) bounds collapses onto one meridian
    within REVOLUTION_TOLERANCE of its largest radius; else None. The meridian is the iso-line, at the middle of the other
    parameter, of the parameter that moves the samples most in (z, r), on a grid holding the samples' own parameters (a
    surface whose parameters are not along and about the axis is refused, never misread), or, for samples on one plane
    normal to the axis, the radial segment they span."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    from opencad.sim.sector import basis

    s = BRepAdaptor_Surface(face)
    m, dense = REVOLUTION_SAMPLES, 8 * (REVOLUTION_SAMPLES - 1) + 1
    bounds = ((s.FirstUParameter(), s.LastUParameter()), (s.FirstVParameter(), s.LastVParameter()))

    def zr(uv: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        w = np.array([[q.X(), q.Y(), q.Z()] for q in (s.Value(a, b) for a, b in uv)]) - o
        z = w @ ax
        return np.column_stack([z, np.linalg.norm(w - np.outer(z, ax), axis=1)]), w

    g = [np.linspace(*b, m) for b in bounds]
    pts, w = zr(np.array([(a, b) for a in g[0] for b in g[1]]))
    grid = pts.reshape(m, m, 2)
    motion = [float(np.linalg.norm(np.diff(grid, axis=k), axis=2).sum(axis=k).max()) for k in (0, 1)]
    k = int(np.argmax(motion))  # the meridian runs along parameter k
    tolerance = REVOLUTION_TOLERANCE * max(float(pts[:, 1].max()), 1.0)
    if motion[k] < 1e-6 or float(pts[:, 1].max()) < 1e-6:
        return None
    if np.ptp(pts[:, 0]) <= tolerance:  # a plane normal to the axis, whatever its parameters: a radial meridian
        meridian = np.column_stack([np.full(dense, float(np.mean(pts[:, 0]))), np.linspace(pts[:, 1].min(), pts[:, 1].max(), dense)])
    else:
        line, mid = np.linspace(*bounds[k], dense), 0.5 * sum(bounds[1 - k])
        meridian, _ = zr(np.column_stack([line, np.full(dense, mid)][:: 1 if k == 0 else -1]))
    a, b = meridian[:-1], meridian[1:]
    ab = b - a
    t = np.clip(np.einsum("pij,ij->pi", pts[:, None] - a[None], ab) / np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-300), 0, 1)
    if float(np.linalg.norm(pts[:, None] - (a[None] + t[..., None] * ab[None]), axis=2).min(axis=1).max()) > tolerance:
        return None
    e1, e2 = basis(ax)
    th = np.sort(np.mod(np.arctan2(w @ e2, w @ e1), 2 * math.pi))
    return meridian, float(2 * math.pi - np.max(np.diff(np.r_[th, th[0] + 2 * math.pi])))  # the largest gap is outside it


def _coaxial_count(shape: Any, o: np.ndarray, ax: np.ndarray, n: int = 241) -> int:
    """How many analytic faces of revolution (cylinder, cone, torus, surface of revolution) of the shape turn about the axis
    (o, ax), as _revolution_points tests them: none is the numeric test's trigger, which every analytic hub or casing skips."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_SurfaceOfRevolution, GeomAbs_Torus
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    count, ex = 0, TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        s = BRepAdaptor_Surface(TopoDS.Face_s(ex.Current()))
        ex.Next()
        if s.GetType() not in (GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_SurfaceOfRevolution, GeomAbs_Torus):
            continue
        u0, u1 = s.FirstUParameter(), s.LastUParameter()
        vs = np.linspace(s.FirstVParameter(), s.LastVParameter(), n)
        meridians = []
        for uu in (u0 + 0.25 * (u1 - u0), u0 + 0.75 * (u1 - u0)):
            w = np.array([[s.Value(uu, vv).X(), s.Value(uu, vv).Y(), s.Value(uu, vv).Z()] for vv in vs]) - o
            z = w @ ax
            meridians.append(np.column_stack([z, np.linalg.norm(w - np.outer(z, ax), axis=1)]))
        a, b = meridians
        count += float(np.max(np.abs(a - b))) < 1e-4 * max(float(np.max(a[:, 1])), 1.0)
    return count


def _blade_components(shape: Any, axis: tuple[np.ndarray, np.ndarray] | None = None) -> list[list[Any]]:
    """A bladed body's blades: its faces that are neither planes nor surfaces of revolution, grouped into the sets
    connected through shared edges (one set per blade; the hub between them is a surface of revolution). Given the machine
    `axis` (origin, direction), which rotor_geometry passes only for a shape with no analytic face about it (_coaxial_count),
    a face _numeric_meridian finds revolved about it is not a blade face either."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_SurfaceOfRevolution, GeomAbs_Torus
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape, TopTools_IndexedMapOfShape

    fmap = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, fmap)
    emap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, emap)
    plain = (GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_SurfaceOfRevolution, GeomAbs_Torus)
    blade = {i for i in range(1, fmap.Extent() + 1) if BRepAdaptor_Surface(TopoDS.Face_s(fmap.FindKey(i))).GetType() not in plain}
    if axis is not None:
        blade = {i for i in blade if _numeric_meridian(TopoDS.Face_s(fmap.FindKey(i)), *axis) is None}
    parent = {i: i for i in blade}

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for k in range(1, emap.Extent() + 1):
        ids = [j for j in (fmap.FindIndex(f) for f in emap.FindFromIndex(k)) if j in blade]
        for j in ids[1:]:
            a, b = find(ids[0]), find(j)
            if a != b:
                parent[a] = b
    groups: dict[int, list[int]] = {}
    for i in sorted(blade):
        groups.setdefault(find(i), []).append(i)
    return [[TopoDS.Face_s(fmap.FindKey(i)) for i in g] for g in groups.values()]


def _copies(faces: list[Any]) -> list[Any]:
    """Copies of faces without their triangulation, so a tessellation of them never reuses one cached on the originals."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.TopoDS import TopoDS

    return [TopoDS.Face_s(BRepBuilderAPI_Copy(f, True, False).Shape()) for f in faces]


def _triangulation(faces: list[Any], deflection: float = 0.005, angular: float = 0.1) -> tuple[np.ndarray, np.ndarray]:
    """Faces tessellated together: (points (n, 3) mm, triangles (m, 3)), shared vertices merged."""
    import tempfile

    from OCP.BRep import BRep_Builder
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.StlAPI import StlAPI_Writer
    from OCP.TopoDS import TopoDS_Compound

    comp = TopoDS_Compound()
    bld = BRep_Builder()
    bld.MakeCompound(comp)
    for f in faces:
        bld.Add(comp, f)
    BRepMesh_IncrementalMesh(comp, deflection, False, angular, True)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "blade.stl"
        w = StlAPI_Writer()
        w.ASCIIMode = False
        if not w.Write(comp, str(path)):
            raise RuntimeError("blade tessellation failed")
        raw = path.read_bytes()
    n = int(np.frombuffer(raw[80:84], "<u4")[0])
    rec = np.frombuffer(raw[84:84 + 50 * n], np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    v = rec["v"].astype(float).reshape(-1, 3)
    _, first, inv = np.unique(np.round(v / 1e-5).astype(np.int64), axis=0, return_index=True, return_inverse=True)
    tris = inv.reshape(-1, 3)
    tris = tris[(tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 0] != tris[:, 2])]
    return v[first], tris


def _iso_loops(points: np.ndarray, tris: np.ndarray, f: np.ndarray) -> list[np.ndarray]:
    """The lines f = 0 of a nodal function on a triangulated surface, as point polylines (closed ones repeat no point)."""
    pos = f > 0
    k = pos[tris].sum(axis=1)
    cut = tris[(k == 1) | (k == 2)]
    if not len(cut):
        return []
    edges = np.stack([cut[:, [0, 1]], cut[:, [1, 2]], cut[:, [2, 0]]], axis=1)  # (m, 3, 2)
    crossing = pos[edges[:, :, 0]] != pos[edges[:, :, 1]]
    lo, hi = np.minimum(edges[:, :, 0], edges[:, :, 1]), np.maximum(edges[:, :, 0], edges[:, :, 1])
    keys = lo.astype(np.int64) * len(points) + hi
    seg = keys[crossing].reshape(-1, 2)
    nbr: dict[int, list[int]] = {}
    for s_i, (a, b) in enumerate(seg.tolist()):
        nbr.setdefault(a, []).append(s_i)
        nbr.setdefault(b, []).append(s_i)

    def point(key: int) -> np.ndarray:
        i, j = divmod(key, len(points))
        t = f[i] / (f[i] - f[j])
        return points[i] + t * (points[j] - points[i])

    used = np.zeros(len(seg), bool)
    loops = []
    for start in range(len(seg)):
        if used[start]:
            continue
        used[start] = True
        chain = [int(seg[start, 0]), int(seg[start, 1])]
        for end in (1, 0):  # grow forward from the second key, then backward from the first
            while True:
                tip = chain[-1] if end else chain[0]
                nxt = [s_i for s_i in nbr.get(tip, []) if not used[s_i]]
                if not nxt:
                    break
                used[nxt[0]] = True
                a, b = (int(x) for x in seg[nxt[0]])
                other = b if a == tip else a
                if end:
                    chain.append(other)
                else:
                    chain.insert(0, other)
        if chain[0] == chain[-1]:
            chain = chain[:-1]
        loops.append(np.array([point(c) for c in chain]))
    return loops


SECTION_CUTS = ("tessellation", "brep")  # settings.section_cuts: how rotor_geometry samples its stream-surface cuts
SECTION_SPACING_DEFLECTIONS = 10.0  # a brep cut's chord, in intake deflections (sag under a deflection down to 12.5 of them)
BREP_EDGE_SAMPLES = 257  # parameter samples per blade edge for its sign changes against a stream surface


def _stream_fraction(o: np.ndarray, ax: np.ndarray, fp: Any, hub_gap: float, clearance: float) -> Any:
    """rotor_geometry's blade-vertex fraction as a field: points (n, 3) mm -> (eta (n,), d eta / d point (n, 3)), with eta
    0 on the hub plus its gap and 1 on the casing less the clearance, both linear in z between the flow path's samples."""
    hz, hr, cz, cr = (np.asarray(a, float) for a in (fp.hub_z, fp.hub_r, fp.case_z, fp.case_r))

    def slope(zq: np.ndarray, z: np.ndarray, r: np.ndarray) -> np.ndarray:
        k = np.clip(np.searchsorted(z, zq, side="right") - 1, 0, len(z) - 2)
        return np.where((zq < z[0]) | (zq > z[-1]), 0.0, (r[k + 1] - r[k]) / (z[k + 1] - z[k]))

    def field(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        w = np.atleast_2d(p) - o
        z = w @ ax
        radial = w - np.outer(z, ax)
        r = np.linalg.norm(radial, axis=1)
        a = np.interp(z, hz, hr) + hub_gap
        d = np.interp(z, cz, cr) - clearance - a
        da, db = slope(z, hz, hr), slope(z, cz, cr)
        grad = radial / np.maximum(r, 1e-300)[:, None] / d[:, None] + np.outer((-da * d - (r - a) * (db - da)) / d**2, ax)
        return (r - a) / d, grad

    return field


class _CutFace:
    """One blade face for a brep cut: its surface (placed, with the face's location), (u, v) projection and the Newton step
    onto a cut."""

    def __init__(self, face: Any):
        from OCP.BRep import BRep_Tool
        from OCP.ShapeAnalysis import ShapeAnalysis_Surface

        self.face = face
        self.surface = BRep_Tool.Surface_s(face)
        self.analysis = ShapeAnalysis_Surface(self.surface)

    def d1(self, u: float, v: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        from OCP.gp import gp_Pnt, gp_Vec

        p, su, sv = gp_Pnt(), gp_Vec(), gp_Vec()
        self.surface.D1(float(u), float(v), p, su, sv)
        return np.array([p.X(), p.Y(), p.Z()]), np.array([su.X(), su.Y(), su.Z()]), np.array([sv.X(), sv.Y(), sv.Z()])

    def uv(self, p: np.ndarray, previous: np.ndarray | None = None) -> np.ndarray:
        """(u, v) of the surface point nearest p, continued from `previous` (a periodic surface's u stays on its branch)."""
        from OCP.gp import gp_Pnt, gp_Pnt2d

        q = gp_Pnt(*(float(x) for x in p))
        r = self.analysis.ValueOfUV(q, 1e-9) if previous is None else self.analysis.NextValueOfUV(gp_Pnt2d(*map(float, previous)), q, 1e-9, -1.0)
        return np.array([r.X(), r.Y()])

    def onto(self, q: np.ndarray, uv: np.ndarray, field: Any, frac: float) -> tuple[np.ndarray, np.ndarray]:
        """The point of the cut eta = frac on this surface level with q along the cut (Newton on (u, v) from uv: on the stream
        surface, and q - p normal to the cut's tangent there): (point, uv)."""
        u, v = float(uv[0]), float(uv[1])
        for _ in range(50):
            p, su, sv = self.d1(u, v)
            eta, grad = field(p)
            t = np.cross(np.cross(su, sv), grad[0])
            t /= np.linalg.norm(t)
            jac = np.array([[grad[0] @ su, grad[0] @ sv], [t @ su, t @ sv]])
            du, dv = np.linalg.solve(jac, -np.array([float(eta[0]) - frac, (p - q) @ t]))
            u, v = u + du, v + dv
            if float(np.linalg.norm(du * su + dv * sv)) < 1e-11:
                return self.d1(u, v)[0], np.array([u, v])
        raise ValueError(f"brep cut at fraction {frac:.6g}: the projection of {np.round(q, 6).tolist()} did not converge")


class _BrepCut:
    """Stream-surface cuts of a blade's B-rep (settings.section_cuts: brep), which a tessellation's rounding cannot move:
    the cut's crossings of the blade's edges (sign changes of the fraction over BREP_EDGE_SAMPLES parameters per edge,
    then Brent) are its vertices, and between two crossings, on the face the tessellation cut runs over there, equal chords
    of at most `spacing` with every point on the face and the stream surface (Newton). The tessellation cut only orders the
    crossings, picks each piece's face and seeds the first pass; three re-spacing passes make the chords equal."""

    PASSES = 3

    def __init__(self, faces: list[Any], field: Any, deflection: float):
        from OCP.BRep import BRep_Builder, BRep_Tool
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.TopAbs import TopAbs_EDGE
        from OCP.TopExp import TopExp
        from OCP.TopoDS import TopoDS, TopoDS_Compound
        from OCP.TopTools import TopTools_IndexedMapOfShape

        self.faces = [_CutFace(f) for f in faces]
        self.field, self.deflection = field, deflection
        comp = TopoDS_Compound()
        bld = BRep_Builder()
        bld.MakeCompound(comp)
        for f in faces:
            bld.Add(comp, f)
        emap = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(comp, TopAbs_EDGE, emap)
        self.edges = []
        for i in range(1, emap.Extent() + 1):
            e = TopoDS.Edge_s(emap.FindKey(i))
            if BRep_Tool.Degenerated_s(e):
                continue
            c = BRepAdaptor_Curve(e)
            t = np.linspace(c.FirstParameter(), c.LastParameter(), BREP_EDGE_SAMPLES)
            self.edges.append((c, t, np.array([[q.X(), q.Y(), q.Z()] for q in (c.Value(float(x)) for x in t)])))

    def crossings(self, frac: float) -> list[np.ndarray]:
        from scipy.optimize import brentq

        out: list[np.ndarray] = []
        for c, t, pts in self.edges:
            g = self.field(pts)[0] - frac

            def h(x: float, c: Any = c) -> float:
                q = c.Value(float(x))
                return float(self.field(np.array([q.X(), q.Y(), q.Z()]))[0][0]) - frac

            for k in np.flatnonzero(np.sign(g[:-1]) * np.sign(g[1:]) < 0):
                q = c.Value(float(brentq(h, t[k], t[k + 1], xtol=1e-15, rtol=4 * np.finfo(float).eps, maxiter=200)))
                out.append(np.array([q.X(), q.Y(), q.Z()]))
            out.extend(pts[k] for k in np.flatnonzero(g == 0.0))
        unique: list[np.ndarray] = []
        for p in out:
            if all(float(np.linalg.norm(p - q)) > 1e-7 for q in unique):
                unique.append(p)
        return unique

    def face_near(self, p: np.ndarray) -> _CutFace:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape
        from OCP.gp import gp_Pnt

        vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*(float(x) for x in p))).Vertex()
        distance = []
        for f in self.faces:
            ext = BRepExtrema_DistShapeShape(vertex, f.face)
            distance.append(ext.Value() if ext.IsDone() else math.inf)
        return self.faces[int(np.argmin(distance))]

    def __call__(self, loop: np.ndarray, frac: float, spacing: float) -> np.ndarray:
        """The cut at `frac` along the tessellation's closed cut `loop` (n, 3) mm (no repeated point), in its direction."""
        step = np.linalg.norm(np.roll(loop, -1, axis=0) - loop, axis=1)
        arc = np.concatenate([[0.0], np.cumsum(step)])
        total = float(arc[-1])
        ab = np.roll(loop, -1, axis=0) - loop
        anchors = []
        for p in self.crossings(frac):
            t = np.clip(np.einsum("ij,ij->i", p - loop, ab) / np.maximum(step * step, 1e-300), 0.0, 1.0)
            d = np.linalg.norm(p - (loop + t[:, None] * ab), axis=1)
            k = int(np.argmin(d))
            if d[k] <= 10.0 * self.deflection + 1e-3:  # a crossing of this cut, not of another loop of the same surface
                anchors.append((float(arc[k] + t[k] * step[k]), p))
        if not anchors:
            raise ValueError(f"brep cut at fraction {frac:.6g}: no blade edge crosses the cut")
        anchors.sort(key=lambda x: x[0])
        pieces = []
        for i, (s0, a) in enumerate(anchors):
            s1, b = anchors[(i + 1) % len(anchors)]
            span = (s1 - s0) % total if len(anchors) > 1 else total
            offset = (arc[:-1] - s0) % total
            inside = np.flatnonzero((offset > 0.0) & (offset < span))
            interior = loop[inside[np.argsort(offset[inside], kind="stable")]]
            face = self.face_near(interior[len(interior) // 2] if len(interior) else 0.5 * (a + b))
            start = previous = face.uv(a)
            pts, uvs = [], []
            for q in interior:  # the tessellation cut's points onto the exact cut, (u, v) continued along the piece
                p, previous = face.onto(q, face.uv(q, previous), self.field, frac)
                pts.append(p)
                uvs.append(previous)
            uv_b = face.uv(b, previous)
            uv_a = face.uv(a, uvs[0]) if uvs else start
            pts, uvs = np.array([a, *pts, b]), np.array([uv_a, *uvs, uv_b])
            for _ in range(self.PASSES):
                chord = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))])
                n = max(1, math.ceil(chord[-1] / spacing - 1e-9))
                new_p, new_uv = [pts[0]], [uvs[0]]
                for target in chord[-1] * np.arange(1, n) / n:
                    q = np.array([np.interp(target, chord, pts[:, j]) for j in range(3)])
                    p, uv = face.onto(q, np.array([np.interp(target, chord, uvs[:, j]) for j in range(2)]), self.field, frac)
                    new_p.append(p)
                    new_uv.append(uv)
                pts, uvs = np.array([*new_p, pts[-1]]), np.array([*new_uv, uvs[-1]])
            pieces.append(pts[:-1])
        # start after the piece with the shortest last chord, so the loop's closing segment is never its longest
        last = [float(np.linalg.norm(p[-1] - pieces[(i + 1) % len(pieces)][0])) for i, p in enumerate(pieces)]
        first = (int(np.argmin(last)) + 1) % len(pieces)
        return np.vstack(pieces[first:] + pieces[:first])


ATTACHED_MM = 0.05  # a blade end closer than this to its endwall is attached (a root blend, not a gap)


def cad_tolerance(geom: Any, bodies: list[str]) -> float:
    """The largest BRep tolerance over the vertices and edges of the bodies (mm): how far apart their faces' boundaries may
    lie, the tolerance supplied CAD was sewn at (an analytic build123d body's is about 1e-7)."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out = 0.0
    for b in bodies:
        for kind, cast in ((TopAbs_VERTEX, TopoDS.Vertex_s), (TopAbs_EDGE, TopoDS.Edge_s)):
            ex = TopExp_Explorer(_shape(geom, b), kind)
            while ex.More():
                out = max(out, BRep_Tool.Tolerance_s(cast(ex.Current())))
                ex.Next()
    return out


def _row_solids(sim: Any, geom: Any, blade_body: str) -> list[str]:
    fluid = sim.settings.get("fluid") or next(b for b in sim.bodies if geom.contract.part(b).role == "fluid")
    return sorted({blade_body, *(b for b in sim.bodies if b != fluid)})


INTAKE_TOLERANCES = 1.0  # the intake reads a row's cuts at no finer than this many CAD tolerances


def row_tolerances(geom: Any, sim: Any, blade_body: str) -> tuple[float, float]:
    """A row's (attached, intake deflection) in mm, from the CAD tolerance of its solids: a blade end closer than `attached`
    to its endwall is attached (settings.attached_mm, else ATTACHED_MM or twice the tolerance, whichever is larger), and the
    row intake reads the blade's cuts at chordal deflection `intake deflection` (settings.intake_deflection_mm, else the
    blade tessellation's blade_deflection_mm or INTAKE_TOLERANCES tolerances, whichever is larger)."""
    s = sim.settings
    tol = 0.0 if "attached_mm" in s and "intake_deflection_mm" in s else cad_tolerance(geom, _row_solids(sim, geom, blade_body))
    attached = float(s["attached_mm"]) if "attached_mm" in s else max(ATTACHED_MM, 2.0 * tol)
    deflection = float(s.get("blade_deflection_mm", 0.005))
    return attached, float(s["intake_deflection_mm"]) if "intake_deflection_mm" in s else max(deflection, INTAKE_TOLERANCES * tol)


def _names(value: Any) -> list[str]:
    """Body names from a setting: a list, a JSON list in a string, or comma-separated (settings hold numbers and strings)."""
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    text = str(value).strip()
    return [str(v) for v in json.loads(text)] if text.startswith("[") else [t.strip() for t in text.split(",") if t.strip()]


def sa_options(settings: dict[str, Any], turbulence_model: str) -> list[str]:
    """Canonical SU2 SA option spellings; absence preserves the historical deck bytes."""
    raw = _names(settings.get("sa_options", []))
    supported = {"ROTATION": "ROTATION"}
    if any(name.upper() not in supported for name in raw):
        raise ValueError(f"sa_options need supported SU2 SA keywords (ROTATION), not {raw}")
    options = [supported[name.upper()] for name in raw]
    if len(options) != len(set(options)):
        raise ValueError(f"sa_options must not repeat an option, not {raw}")
    if options and turbulence_model != "SA":
        raise ValueError(f"sa_options are valid only on the SA model, not {turbulence_model}")
    return options


def _kelvin(value: Any, setting: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{setting} temperatures must be finite and greater than zero kelvin")
    try:
        temperature = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{setting} temperatures must be finite and greater than zero kelvin") from None
    if not math.isfinite(temperature) or temperature <= 0.0:
        raise ValueError(f"{setting} temperatures must be finite and greater than zero kelvin")
    return temperature


def thermal_wall_lines(
    case: dict[str, Any],
    settings: dict[str, Any],
    walls: list[str],
    *,
    stage: bool = False,
) -> list[str]:
    """SU2 wall thermal markers, preserving the legacy absent/all-wall forms exactly.

    ``wall_temperatures_k`` is a JSON mapping. On a stage, an unsuffixed logical name selects every present zone marker
    in that family; an explicitly suffixed marker selects only that zone.
    """
    all_wall = case.get("t_wall")
    if all_wall is not None:
        all_wall = _kelvin(all_wall, str(settings.get("wall_temperature_key", "wallTemperatureK")))
    if "wall_temperatures_k" not in settings:
        if all_wall is not None:
            return ["MARKER_ISOTHERMAL= ( " + ", ".join(f"{wall}, {all_wall:.9g}" for wall in walls) + " )"]
        return ["MARKER_HEATFLUX= ( " + ", ".join(f"{wall}, 0.0" for wall in walls) + " )"]

    raw = settings["wall_temperatures_k"]
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("wall_temperatures_k must be a JSON mapping from logical wall markers to kelvin") from exc
    if not isinstance(raw, dict) or isinstance(raw, bool):
        raise TypeError("wall_temperatures_k must be a JSON mapping from logical wall markers to kelvin")
    if all_wall is not None and raw:
        raise ValueError("wall_temperatures_k cannot be combined with the all-wall wallTemperatureK operating-case value")
    if not raw:
        if all_wall is not None:
            return ["MARKER_ISOTHERMAL= ( " + ", ".join(f"{wall}, {all_wall:.9g}" for wall in walls) + " )"]
        return ["MARKER_HEATFLUX= ( " + ", ".join(f"{wall}, 0.0" for wall in walls) + " )"]
    if str(settings.get("passage", "cascade")) not in ("rotor", "stage"):
        raise ValueError("wall_temperatures_k is supported only for rotor and stage passages")

    logical = ("blade", "hub", "hub_static", "shroud", "shroud_static")
    temperatures: dict[str, float] = {}
    for name, value in raw.items():
        if not isinstance(name, str) or not name or name != name.strip():
            raise ValueError("wall_temperatures_k keys must be logical wall marker names")
        selected = [name] if name in walls else []
        if stage and name in logical:
            selected = [wall for wall in walls if re.fullmatch(re.escape(name) + r"\d+", wall)]
        if not selected:
            raise ValueError(f"wall_temperatures_k marker {name!r} is not a present logical wall marker")
        overlap = set(selected) & temperatures.keys()
        if overlap:
            raise ValueError(f"wall_temperatures_k selects markers more than once: {sorted(overlap)}")
        temperature = _kelvin(value, "wall_temperatures_k")
        temperatures.update(dict.fromkeys(selected, temperature))

    isothermal = [wall for wall in walls if wall in temperatures]
    adiabatic = [wall for wall in walls if wall not in temperatures]
    lines = ["MARKER_ISOTHERMAL= ( " + ", ".join(f"{wall}, {temperatures[wall]:.9g}" for wall in isothermal) + " )"]
    if adiabatic:
        lines.append("MARKER_HEATFLUX= ( " + ", ".join(f"{wall}, 0.0" for wall in adiabatic) + " )")
    return lines


def _spin_joint(geom: Any, body: str) -> Any:
    """The rotating joint a body turns with: its own or the nearest up its chain (a disc rigid on a turning drum)."""
    seen: set[str] = set()
    while body is not None and body not in seen:
        seen.add(body)
        j = geom.joint_of(body)
        if j is None or j.rotates:
            return j
        body = j.parent
    return None


def _profile(meridians: list[np.ndarray], owners: list[int], z: np.ndarray, pick: str, bridge_mm: float = 0.0
             ) -> tuple[np.ndarray, np.ndarray]:
    """The outermost (pick max: a hub) or innermost (min: a casing) radius of the meridians at each z, and the owner of the
    meridian that bounds the flow there (-1 where none does). A cavity mouth narrower than bridge_mm (the axial gap between
    a disc rim and the next ring) and deeper than 0.2 mm is bridged by a morphological closing; its z have no owner."""
    from scipy.ndimage import label, maximum_filter1d, minimum_filter1d

    if not meridians:
        raise ValueError("no surface of revolution found")
    R = np.array([np.where((z >= m[0, 0] - 1e-9) & (z <= m[-1, 0] + 1e-9), np.interp(z, m[:, 0], m[:, 1]), np.nan) for m in meridians])
    ok = ~np.isnan(R).all(axis=0)
    if not ok.any():
        raise ValueError("no surface of revolution spans the passage")
    Rf = np.where(np.isnan(R), -np.inf if pick == "max" else np.inf, R)
    idx = (np.argmax if pick == "max" else np.argmin)(Rf, axis=0)
    out = np.interp(z, z[ok], Rf[idx[ok], np.flatnonzero(ok)])
    who = np.where(ok, np.asarray(owners)[idx], -1)
    if bridge_mm > 0 and len(z) > 4:
        w = max(3, round(bridge_mm / max(float(np.median(np.diff(z))), 1e-9)) | 1)
        k = min(w, len(z) - 1)
        ext = np.concatenate([2 * out[0] - out[1:k + 1][::-1], out, 2 * out[-1] - out[-k - 1:-1][::-1]])  # ramps run on
        closed = (minimum_filter1d(maximum_filter1d(ext, w), w) if pick == "max" else maximum_filter1d(minimum_filter1d(ext, w), w))[k:-k]
        touched, n_runs = label(np.abs(closed - out) > 1e-6)
        mouths = np.isin(touched, [i for i in range(1, n_runs + 1) if np.abs(closed - out)[touched == i].max() > 0.2])
        who = np.where(mouths, -1, who)
        out = np.where(mouths, closed, out)
    return out, who


def rotor_geometry(geom: Any, sim: Any, blade_body: str, shroud_body: str | list[str], z_in: float, z_out: float, *,
                   frame: tuple[np.ndarray, np.ndarray] | None = None, blade_count: int | None = None,
                   clearance_override: float | None = None) -> dict[str, Any]:
    """Flow path, rotating hub ranges, blade sections (at span fractions between hub and tip) and tip clearance of a blade row.
    The blade nearest angle 0 is tessellated once and sliced by the surfaces between hub and casing. The machine axis is the
    joint the row turns with, or `frame` (origin, axis) for a stationary row of a stage. The hub is the outermost surface of
    revolution under the blades on any solid (a vane ring's inner band too), the casing the innermost over them on the shroud
    bodies; a hub face turns when the body bounding the flow there turns with a rotating joint. A blade end closer than
    row_tolerances' attached to its endwall is attached; the output carries `attached_mm` and `intake_deflection_mm` where they
    differ from ATTACHED_MM and blade_deflection_mm (rotor_provenance records them). A blade body with no analytic face about the axis (supplied CAD that went through
    IGES or a NURBS-only exporter) has its faces of revolution found by _numeric_meridian, its reference blade tessellated
    from copies of its faces, and an end attached where its closest vertex is. The cuts are the tessellation's iso-lines by
    default; settings.section_cuts: brep (opt-in, recorded as section_cuts and section_spacing_mm) re-cuts the chosen
    fractions on the B-rep (_BrepCut) at settings.section_spacing_mm (default SECTION_SPACING_DEFLECTIONS intake
    deflections), so a rounding-level change of the tessellation (a copy-transformed body) cannot move a cut or the edge the
    intake reads from it."""
    from opencad.sim.sector import basis

    mode = str(sim.settings.get("section_cuts", "tessellation"))
    if mode not in SECTION_CUTS:
        raise ValueError(f"section_cuts must be one of {list(SECTION_CUTS)}, not {mode!r}")
    if frame is None:
        o, ax = geom.joint_axis(_spin_joint(geom, blade_body).name)
    else:
        o, ax = frame
    o, ax = np.asarray(o, float), np.asarray(ax, float) / np.linalg.norm(ax)
    u, v = basis(ax)
    numeric = not _coaxial_count(_shape(geom, blade_body), o, ax)  # supplied CAD: no analytic face turns about the axis
    blades = _blade_components(_shape(geom, blade_body), (o, ax) if numeric else None)
    if not blades:
        raise ValueError(f"{blade_body}: no blade faces (every face is a plane or a surface of revolution)")
    n_blades = int(blade_count or sim.settings.get("blade_count") or len(blades))
    shrouds = [shroud_body] if isinstance(shroud_body, str) else list(shroud_body)

    def zrt(p: np.ndarray) -> np.ndarray:
        w = p - o
        z = w @ ax
        return np.column_stack([z, np.linalg.norm(w - np.outer(z, ax), axis=1), np.arctan2(w @ v, w @ u)])

    def centre(th: np.ndarray) -> float:
        return float(np.angle(np.mean(np.exp(1j * th))))

    def face_angle(faces: list[Any]) -> float:
        from OCP.BRepAdaptor import BRepAdaptor_Surface

        pts = []
        for f in faces:
            a = BRepAdaptor_Surface(f)
            for pu in np.linspace(a.FirstUParameter(), a.LastUParameter(), 5):
                for pv in np.linspace(a.FirstVParameter(), a.LastVParameter(), 5):
                    q = a.Value(pu, pv)
                    pts.append([q.X(), q.Y(), q.Z()])
        return centre(zrt(np.array(pts))[:, 2])

    ref_faces = min(blades, key=lambda fs: abs(face_angle(fs)))
    pts, tris = _triangulation(_copies(ref_faces) if numeric else ref_faces, float(sim.settings.get("blade_deflection_mm", 0.005)))
    q = zrt(pts)
    r_blade = float(np.median(q[:, 1]))
    fluid = sim.settings.get("fluid") or next(b for b in sim.bodies if geom.contract.part(b).role == "fluid")
    solids = [b for b in sim.bodies if b != fluid]
    zs = np.linspace(z_in, z_out, 241)
    span = 0.4 * 2 * math.pi / n_blades
    bridge = float(sim.settings.get("cavity_bridge_mm", 6.0))
    hub_m, hub_o, case_m, case_o = [], [], [], []
    for i, b in enumerate(solids):
        found = _revolution_points(_shape(geom, b), o, ax, below=r_blade, min_span=span)
        hub_m, hub_o = hub_m + found, hub_o + [i] * len(found)
        if b in shrouds:
            found = _revolution_points(_shape(geom, b), o, ax, above=r_blade, min_span=span)
            case_m, case_o = case_m + found, case_o + [i] * len(found)
    hub_r, hub_who = _profile(hub_m, hub_o, zs, "max", bridge)
    case_r, _ = _profile(case_m, case_o, zs, "min", bridge)
    turns = np.array([_spin_joint(geom, b) is not None for b in solids])
    known = np.flatnonzero(hub_who >= 0)
    owner = hub_who[known[np.abs(known[None, :] - np.arange(len(zs))[:, None]).argmin(axis=1)]] if len(known) else np.zeros(len(zs), int)
    turning = turns[owner].copy()  # a bridged mouth or an extrapolated end turns with the nearest wall that bounds the flow
    if len(turning) >= 2:  # ignore single-sample butt-seam tie-breaks at exact row interfaces z_in / z_out
        if turning[0] != turning[1]:
            turning[0] = turning[1]
        if turning[-1] != turning[-2]:
            turning[-1] = turning[-2]
    rot_ranges, dz = [], float(zs[1] - zs[0])
    for k in np.flatnonzero(turning & ~np.r_[False, turning[:-1]]):
        end = k + int(np.argmin(turning[k:])) - 1 if not turning[k:].all() else len(zs) - 1
        rot_ranges.append((float(zs[k] - 0.5 * dz), float(zs[end] + 0.5 * dz)))
    fp = Flowpath(zs, hub_r, zs, case_r)
    h, c = fp.hub(q[:, 0]), fp.casing(q[:, 0])
    e = (q[:, 1] - h) / np.maximum(c - h, 1e-9)  # hub-to-casing fraction of every blade vertex
    tip_e = float(e.max())
    clearance = float(np.median((c - q[:, 1])[e >= tip_e - 2e-3]))
    hub_gap = float(np.median((q[:, 1] - h)[e <= float(e.min()) + 2e-3]))
    if clearance_override is not None:
        clearance = float(clearance_override)
    elif "tip_clearance_mm" in sim.settings:
        clearance = float(sim.settings["tip_clearance_mm"])
    if clearance < 0:
        raise ValueError(f"{blade_body}: tip clearance must be nonnegative")
    attached, deflection = row_tolerances(geom, sim, blade_body)
    if numeric:  # supplied CAD: an end whose closest vertex touches its endwall is attached, where a tangent root blend
        # lifts the median of the end band above the threshold
        hub_gap = hub_gap if float((q[:, 1] - h).min()) >= attached else 0.0
        if clearance_override is None and "tip_clearance_mm" not in sim.settings:
            clearance = clearance if float((c - q[:, 1]).min()) >= attached else 0.0
    clearance = clearance if clearance >= attached else 0.0  # a row fixed to the casing: no gap block
    hub_gap = hub_gap if hub_gap >= attached else 0.0  # a cantilevered row clears the hub instead
    if clearance and hub_gap:
        raise ValueError(f"{blade_body}: the blade clears both the hub ({hub_gap:.3f} mm) and the casing ({clearance:.3f} mm); "
                         "the passage mesher builds one gap")
    # the blade's own span fraction between its local root and tip radii, as the mesh's span surfaces place it (a fraction
    # of the whole annulus height missed a cantilevered vane's foot where a stage's annulus is lower than its median)
    eta = (q[:, 1] - (h + hub_gap)) / np.maximum((c - clearance) - (h + hub_gap), 1e-9)

    def cut(frac: float) -> np.ndarray:
        loops = _iso_loops(pts, tris, eta - frac)
        if not loops:
            raise ValueError(f"{blade_body}: no blade section at span fraction {frac:.3f}")
        return max(loops, key=len)

    def section(frac: float) -> np.ndarray:
        return zrt(cut(frac))

    def whole(frac: float, toward: float) -> tuple[float, np.ndarray]:
        """An end section, stepped toward its neighbour while it is shorter than it: there the blade's end leaves the
        constant-gap surface and the cut misses part of the blade."""
        ref = float(np.ptp(section(toward)[:, 0]))
        for f in np.linspace(frac, toward, 11)[:-1]:
            lp = section(float(f))
            if float(np.ptp(lp[:, 0])) >= 0.97 * ref:
                return float(f), lp
        return toward, section(toward)

    th_ref = centre(section(0.5)[:, 2])
    fracs = np.concatenate([[0.002], np.linspace(0.04, 0.96, 24), [0.998]])
    ends = {0: whole(float(fracs[0]), float(fracs[1])), len(fracs) - 1: whole(float(fracs[-1]), float(fracs[-2]))}
    fracs = np.array([ends[i][0] if i in ends else f for i, f in enumerate(fracs)])
    brep, cuts = None, {}
    if mode == "brep":  # the chosen cuts again, from the B-rep: crossings and equal chords no tessellation moves
        spacing = float(sim.settings.get("section_spacing_mm", SECTION_SPACING_DEFLECTIONS * deflection))
        if not (math.isfinite(spacing) and spacing > 0.0):
            raise ValueError(f"{blade_body}: section_spacing_mm must be finite and positive, not {spacing!r}")
        exact = _BrepCut(ref_faces, _stream_fraction(o, ax, fp, hub_gap, clearance), deflection)
        brep = {"section_cuts": "brep", "section_spacing_mm": spacing}
        cuts = {i: zrt(exact(cut(float(frac)), float(frac), spacing)) for i, frac in enumerate(fracs)}
    sections = []
    for i, frac in enumerate(fracs):
        lp = cuts[i] if i in cuts else ends[i][1].copy() if i in ends else section(float(frac))
        lp[:, 2] = np.angle(np.exp(1j * (lp[:, 2] - th_ref))) + th_ref
        sections.append(lp)
    tolerances = {k: x for k, x, default in (("attached_mm", attached, ATTACHED_MM), ("intake_deflection_mm", deflection,
                  float(sim.settings.get("blade_deflection_mm", 0.005)))) if x != default}
    return {"origin": o, "axis": ax, "u": u, "v": v, "flowpath": fp, "rotating": rot_ranges, "clearance": clearance,
            "hub_clearance": hub_gap, "fractions": fracs, "sections": sections, "blade_count": n_blades, "theta_ref": th_ref,
            **tolerances, **(brep or {})}


# ------------------------------------------------------------------------------------------------------------------- mesh


@dataclass
class Spacing:
    """Grid spacings in mm at refinement factor 1.0; a level scales lengths by its factor and growth ratios by its power."""

    wall: float = 0.002  # first cell off every wall (y+ about 1)
    hmax: float = 1.0  # largest cell in the passage core
    growth: float = 1.18  # cell-to-cell growth off walls
    le: float = 0.02  # streamwise cell at the leading and trailing edges
    inlet: float = 2.0  # streamwise cell at the inlet and outlet planes
    max_tangential_mm: float | None = None  # independent along-blade spacing when different from hmax
    cascade_wall_deviation: dict[str, float] | None = None
    cascade_mesh_wall_s: float | None = None

    def __post_init__(self) -> None:
        if self.max_tangential_mm is None:
            return
        message = "max_tangential_mm must be a finite positive spacing in mm"
        try:
            value = float(self.max_tangential_mm)
        except (ValueError, TypeError, OverflowError):
            raise ValueError(message) from None
        if isinstance(self.max_tangential_mm, bool) or not math.isfinite(value) or value <= 0:
            raise ValueError(message)
        self.max_tangential_mm = None if value == self.hmax else value

    @property
    def tangential(self) -> float:
        return self.hmax if self.max_tangential_mm is None else self.max_tangential_mm

    def at(self, f: float) -> Spacing:
        return Spacing(self.wall * f, self.hmax * f, self.growth ** f, self.le * f, self.inlet * f,
                       max_tangential_mm=None if self.max_tangential_mm is None else self.max_tangential_mm * f,
                       cascade_wall_deviation=self.cascade_wall_deviation, cascade_mesh_wall_s=self.cascade_mesh_wall_s)


@dataclass
class Flowpath:
    """Meridional flow path of a rotor (mm, about the axis): hub and casing radius against axial position."""

    hub_z: np.ndarray
    hub_r: np.ndarray
    case_z: np.ndarray
    case_r: np.ndarray

    def hub(self, z: np.ndarray) -> np.ndarray:
        return np.interp(z, self.hub_z, self.hub_r)

    def casing(self, z: np.ndarray) -> np.ndarray:
        return np.interp(z, self.case_z, self.case_r)


def _positive_mesh_setting(key: str, value: Any) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{key} must be finite and positive") from None
    if isinstance(value, bool) or not math.isfinite(numeric) or numeric <= 0:
        raise ValueError(f"{key} must be finite and positive")
    return numeric


def _spacing(sim: Any, *, planar_cascade: bool = False) -> Spacing:
    s = sim.settings
    control = {key: _positive_mesh_setting(key, s[key]) for key in ("wall_deviation_m", "wall_deviation_first_layer") if s.get(key) is not None}
    budget = s.get("cascade_mesh_wall_s")
    if (control or budget is not None) and not planar_cascade:
        raise ValueError("cascade mesh budget and wall deviation are supported only for the SU2 planar cascade")
    if len(control) > 1:
        raise ValueError("specify only one of wall_deviation_m and wall_deviation_first_layer")
    return Spacing(wall=float(s.get("wall_um", 2.0)) * 1e-3, hmax=float(s.get("hmax_mm", 1.0)), growth=float(s.get("growth", 1.18)),
                   le=float(s.get("le_mm", 0.05)), inlet=float(s.get("inlet_mm", 2.0)), max_tangential_mm=s.get("max_tangential_mm"),
                   cascade_wall_deviation=control or None,
                   cascade_mesh_wall_s=_positive_mesh_setting("cascade_mesh_wall_s", budget) if budget is not None else None)


def _topology(sim: Any, kind: str) -> str:
    """The passage grid's topology, "oh": an O-ring round the blade inside H blocks, periodic lines at mid-passage. A cascade, a
    single rotor and a stage's rows are OpenGrid's OH template, so they take no topology setting, nor a row the deleted legacy
    builder's section closing, footprint rows or mesher choice."""
    if kind == "cascade":
        if sim is not None and "topology" in sim.settings:
            raise ValueError("a cascade passage is OpenGrid's OH template; it takes no topology")
        return "oh"
    legacy = [k for k in ("topology", "section_closing_mm", "gap_rows", "mesher") if sim is not None and k in sim.settings]
    if legacy:
        raise ValueError(f"{'a single rotor' if kind == 'rotor' else 'a stage row'} is OpenGrid's OH template with its "
                         f"clearance as a gap; it takes no {', '.join(legacy)} (settings of the deleted legacy O-H builder)")
    return "oh"


def stage_tip_refinement_option(settings: dict[str, Any], kind: str) -> dict[str, Any] | None:
    """Normalize the explicit post-write stage tip-fan request without selecting its row yet."""
    raw = settings.get("stage_tip_refinement")
    if raw is None or raw is False:
        return None
    if kind != "stage":
        raise ValueError("stage_tip_refinement is supported only for an SU2 stage passage")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("stage_tip_refinement must be a JSON mapping with a rotating row name") from exc
    if not isinstance(raw, dict) or isinstance(raw, bool):
        raise TypeError("stage_tip_refinement must be a JSON mapping with a rotating row name")
    unknown = set(raw) - {"row", "split_fraction"}
    if unknown:
        raise ValueError(f"stage_tip_refinement takes only row and split_fraction, not {sorted(unknown)}")
    row = raw.get("row")
    if not isinstance(row, str) or not row.strip():
        raise ValueError("stage_tip_refinement.row must name one rotating stage row")
    option: dict[str, Any] = {"row": row.strip()}
    if raw.get("split_fraction") is not None:
        value = raw["split_fraction"]
        try:
            fraction = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("stage_tip_refinement.split_fraction must be finite and strictly between zero and one half") from None
        if isinstance(value, bool) or not math.isfinite(fraction) or not 0 < fraction < 0.5:
            raise ValueError("stage_tip_refinement.split_fraction must be finite and strictly between zero and one half")
        option["split_fraction"] = fraction
    return option


def resolve_stage_tip_refinement(
    option: dict[str, Any] | None, rows: list[str], rotating_rows: list[str]
) -> dict[str, Any] | None:
    """Bind a normalized request to one moving stage zone; fixed and unknown rows are refused."""
    if option is None:
        return None
    row = option["row"]
    if row not in rows:
        raise ValueError(f"stage_tip_refinement.row {row!r} is not one of the stage rows {rows}")
    if row not in rotating_rows:
        raise ValueError(f"stage_tip_refinement.row {row!r} is not a rotating stage row")
    return {**option, "zone": rows.index(row) + 1}


def stage_tip_refinement_identity(option: dict[str, Any] | None) -> dict[str, Any]:
    """The opt-in's canonical mesh-key contribution; an absent option preserves existing identities."""
    if option is None:
        return {}
    return {"stage_tip_refinement": {k: option[k] for k in ("row", "split_fraction") if k in option}}


def method_metadata(
    sim: Any, kind: str, image: str, *, leak: dict[str, Any] | None = None, clearance_mm: float | None = None
) -> tuple[str, list[str]]:
    """Human-readable provenance from the effective settings, never a hard-coded default."""

    settings = sim.settings
    turbulence = str(settings.get("turbulence_model", "SST")).upper()
    transition = str(settings.get("transition_model", "none")).upper()
    turbulence_name = "Spalart-Allmaras (SA)" if turbulence == "SA" else "k-omega SST"
    if turbulence == "SST" and settings.get("sst_options"):
        turbulence_name += " [" + ", ".join(_names(settings["sst_options"])) + "]"
    effective_sa_options = sa_options(settings, turbulence)
    if effective_sa_options:
        turbulence_name += " [" + ", ".join(effective_sa_options) + "]"
    transition_name = " with Langtry-Menter transition" if transition == "LM" else ""
    match = re.search(r"(?:^|/)su2:([^@/]+)", image, re.IGNORECASE)
    version = match.group(1) if match else "v8"
    passage_name = {
        "cascade": "2-D cascade passage (OpenGrid OH grid), translation-periodic",
        "rotor": "rotating-frame single passage (OpenGrid OH grid), rotationally periodic",
        "stage": "multizone rotor/stator passages with a mixing plane, rotationally periodic",
    }[kind]
    grid = {
        "cascade": (
            "structured O-H grid from OpenGrid's OH template (opengrid.mesh_cascade: an O-ring of wall layers in one pitch-periodic "
            "passage block, elliptic smoothing) on the placed blade's mid-span section (not the fluid body's tessellation); its "
            "leading edge is the section's most upstream point along the axial direction, its trailing edge the extreme on the "
            "trailing-edge camber bisector (planar-loop-edges/1)"
        ),
        "rotor": (
            "structured O-H grid from OpenGrid's OH template stacked hub to casing (opengrid.mesh_row: one elliptically smoothed OH "
            "section per stream surface, warm-started from its neighbour) on the blade-row spec opengrid.intake seals from the "
            "stream-surface cuts of the placed blade and the hub and casing surfaces (not the fluid body's tessellation); the "
            "clearance by OpenGrid's v5 construction: the passage array and the O-ring continue through the gap over a hexahedral "
            "butterfly footprint, its layers following the spacing, with thicker near-edge cells at the blade end"
        ),
        "stage": (
            "structured O-H grid per row from OpenGrid's OH template stacked hub to casing (opengrid.mesh_row) on the blade-row "
            "spec opengrid.intake seals from each row's stream-surface cuts of its placed blade and the hub and casing surfaces "
            "(not the fluid body's tessellation), between the row's own stations (the stage's inlet, mixing planes and outlet), "
            "the rows written as one SU2 multizone mesh by OpenGrid's writer; each clearance by OpenGrid's v5 gap construction"
        ),
    }[kind]
    model = f"steady compressible RANS (SU2 {version}), {turbulence_name}{transition_name}, walls resolved, {passage_name}"
    assumptions = [
        f"steady RANS with {turbulence_name}{transition_name} (SU2 {version}), walls resolved to y+ about 1 (no wall functions)",
        "ideal gas with Sutherland viscosity and constant Prandtl number",
        grid,
        "Giles boundary conditions: inlet total pressure, total temperature and flow angle; outlet average static pressure or a target mass flow",
        (
            "scalar values are the exact-plane native conservative interior-station reductions"
            if kind == "rotor" and str(settings.get("observable_station_source", "")).lower() == "interior"
            else "scalar values are the converged boundary-surface averages "
                 "(energy-averaged total pressure, mass-averaged total temperature)"
        ) + f"; u_iteration is the spread of the solver's own mixed-out monitor over its last {TAIL:.0%} of iterations",
        "a series observable's ladder uses its mean; its u_numerical applies to every point",
    ]
    if kind == "stage":
        assumptions.append("rotor and stator zones exchange circumferentially mixed states at a steady mixing plane")
    if kind == "rotor" and settings.get("interior_station_planes_mm") is not None:
        planes, ids = rotor_interior_stations(float("-inf"), float("inf"), settings)
        assumptions.append(
            "named interior station results are reduced from SU2's native conservative restart on exact structured "
            f"face layers ({', '.join(f'{name}: {plane:g} mm' for name, plane in zip(ids, planes))}); "
            "the physical inlet/outlet boundaries and their mass-conservation check remain separate; "
            "the registered sparse rake is diagnostic and cannot replace the conservative result"
        )
        if str(settings.get("observable_station_source", "")).lower() == "interior":
            assumptions.append(
                "a declared line observable remains unavailable/censored until an exact conservative interior radial "
                "profile exists; no physical-outlet profile is relabelled as an interior station"
            )
    outlet_treatment = su2_boundary.from_settings(settings)
    if outlet_treatment.kind == "giles-mass-flow":
        assumptions.append(
            f"diagnostic-only stock SU2 8.5 Giles MASS_FLOW_OUTLET with gain {outlet_treatment.mass_flow_gain:.6g}; "
            "adapter support does not qualify the controller's physical behavior"
        )
    if clearance_mm is not None:
        assumptions.append(f"the blade-row clearance is resolved by a gap block; minimum supplied radial gap {clearance_mm:.6g} mm")
    if leak:
        assumptions.append(
            f"hub leakage is a mass-flow inlet on row {leak['row']} with whole-annulus flow "
            f"{leak['mass_flow_kgs']:.6g} kg/s, gap {leak['gap_mm']:.6g} mm, swirl factor {leak.get('swirl', 1.0):.6g}, "
            f"and meridional injection angle {leak.get('radial_angle_deg', 90.0):.6g} deg from the downstream axis"
            + (", through the nominal strip's area (the gap times the passage's hub circumference) at its speed, placed from the "
               "rotating hub upstream on the stationary hub's whole faces" if kind in ("rotor", "stage") else "")
        )
    if moving_wall_rothalpy_energy(settings, rotating=kind in ("rotor", "stage")):
        assumptions.append(
            "rotating adiabatic heat-flux walls use the rothalpy energy boundary condition "
            f"(MOVING_WALL_ROTHALPY_ENERGY= YES, SU2 patch set {PATCHSET['name']})"
        )
    mg = {ln.split("=", 1)[0]: ln.split("=", 1)[1].strip() for ln in multigrid_lines(settings)}
    if mg:
        assumptions.append(f"agglomeration multigrid, {mg['MGLEVEL']} coarse levels in a {mg['MGCYCLE'].replace('_', ' ')}; the "
                           f"coarse levels' Giles boundaries {mg['MG_GILES_COARSE_BC']} (SU2 patch set {PATCHSET['name']}); "
                           "the converged answer is the finest grid's")
    return model, assumptions


BLADE_COORDINATE = "opengrid-canonical-wall-arclength/1"


def _blade_coordinate_digest(mesh_id, case_id, points, rows, distances):
    """Bind the metre-valued arrays to this section, mesh, point table and ordered wall markers."""
    h = hashlib.sha256()
    h.update(f"{BLADE_COORDINATE}\n{case_id}\n{mesh_id}\n".encode())
    h.update(np.asarray(points, dtype="<f8").tobytes())
    for side in ("bottom", "top"):
        h.update(np.asarray([len(rows[side])], dtype="<u8").tobytes())
        h.update(np.asarray(rows[side], dtype="<u8").tobytes())
        h.update(np.asarray(distances[side], dtype="<f8").tobytes())
    return h.hexdigest()


def _blade_coordinate_record(mesh):
    """New meshes carry the native side coordinates. Older wheels retain their original readback."""
    if not hasattr(mesh, "blade_distance_m"):
        return {}
    distances = mesh.blade_distance_m
    mesh_id, case_id = mesh.semantic_sha256, mesh.case_semantic_sha256
    digest = _blade_coordinate_digest(mesh_id, case_id, mesh.points, mesh.blade_rows, distances)
    return {"case_semantic_sha256": case_id, "blade_coordinate": {
        "basis": BLADE_COORDINATE, "distance_m": distances, "sha256": digest}}


def _blade_coordinate_basis(meta):
    if "blade_coordinate" not in meta:
        if "case_semantic_sha256" in meta:
            raise ValueError("canonical blade coordinate missing from section-identified mesh")
        return ("mesh-polyline-arclength/1", None)
    rec = meta["blade_coordinate"]
    if (not isinstance(rec, dict) or rec.get("basis") != BLADE_COORDINATE
            or any(not re.fullmatch(r"[0-9a-f]{64}", str(meta.get(key)))
                   for key in ("mesh_semantic_sha256", "case_semantic_sha256"))):
        raise ValueError("invalid native blade-coordinate basis or section identity")
    return BLADE_COORDINATE, meta["case_semantic_sha256"]


def _blade_distances(meta, points, rows):
    basis, case_id = _blade_coordinate_basis(meta)
    if basis != BLADE_COORDINATE:
        return None
    rec = meta["blade_coordinate"]
    distances = rec.get("distance_m")
    if points.ndim != 2 or points.shape[1] != 2:
        raise ValueError("native blade coordinate needs the original planar mesh point table")
    if not isinstance(distances, dict) or set(distances) != {"bottom", "top"} or set(rows) != set(distances):
        raise ValueError("blade coordinate requires the two original wall markers")
    for side, values in distances.items():
        ids, arc = np.asarray(rows[side]), np.asarray(values, dtype=float)
        if (ids.ndim != 1 or arc.shape != ids.shape or len(ids) < 2 or ids.dtype.kind not in "ui"
                or ids.min() < 0 or ids.max() >= len(points) or not np.isfinite(arc).all()
                or arc[0] != 0.0 or not (np.diff(arc) > 0).all()):
            raise ValueError(f"invalid blade coordinate or wall row on {side}")
    if rows["bottom"][0] != rows["top"][0]:
        raise ValueError("blade sides have different leading-edge nodes")
    expected = _blade_coordinate_digest(meta.get("mesh_semantic_sha256"), case_id, points, rows, distances)
    if rec.get("sha256") != expected:
        raise ValueError("native blade coordinate does not match the recorded mesh and ordered rows")
    return distances


def _check_blade_checkpoint(meta: dict[str, Any], directory: Path, mesh_sha256: str) -> None:
    """Bind the native coordinate to the solver mesh, stored OpenGrid manifest and original wall labels."""
    manifest = load_json(directory / "manifest.json")
    hashes = load_json(directory / "provenance.json")["files"]
    if (mesh_sha256 != hashes["mesh.su2"] or _file_hash(directory / "manifest.json") != hashes["manifest.json"]
            or meta.get("mesh_semantic_sha256") != manifest["mesh_semantic_sha256"]
            or meta.get("case_semantic_sha256") != manifest["case_semantic_sha256"]
            or meta.get("manifest_semantic_sha256") != manifest["semantic_sha256"]):
        raise ValueError("native blade coordinate does not match the saved SU2 mesh and OpenGrid manifest")
    rows = load_json(directory / "blade_rows.json")
    blade = set(load_json(directory / "markers.json")["blade"])
    if rows != meta["blade_rows"] or any(node not in blade for side in rows.values() for node in side):
        raise ValueError("blade-coordinate rows differ from the stored blade marker")
    _blade_distances(meta, np.load(directory / "points.npy", mmap_mode="r"), rows)


def _check_cascade_wall_deviation(report: Any, sp: Spacing, level: float) -> None:
    """Verify OpenGrid measured its final straight faces against the requested physical allowance."""
    control = sp.cascade_wall_deviation
    assert control
    expected = (control["wall_deviation_m"] if "wall_deviation_m" in control
                else control["wall_deviation_first_layer"] * sp.wall * level * MM)
    if not isinstance(report, dict) or report.get("basis") != "canonical_planar_polyline_at_equal_arclength":
        raise ValueError("OpenGrid lacks the requested canonical planar wall-deviation measurement")
    limit, maximum = report.get("limit_m"), report.get("maximum_m")
    if (any(type(x) not in (int, float) or not 0 <= x <= sys.float_info.max for x in (limit, maximum))
            or limit <= 0 or not math.isclose(limit, expected, rel_tol=1e-12) or not 0 <= maximum <= limit):
        raise ValueError("OpenGrid wall-deviation measurement does not satisfy the requested limit")


def _check_cascade_mesh_budget(manifest: dict, requested: float) -> None:
    returned = manifest.get("spec", {}).get("budget", {}).get("wall_s")
    if type(returned) not in (int, float) or returned != requested:
        raise ValueError("OpenGrid manifest does not record the requested cascade_mesh_wall_s")


def cascade_mesh(loop: np.ndarray, s_in: float, s_out: float, pitch: float, sp: Spacing, level: float = 1.0, *,
                 source: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    """A cascade's passage: OpenGrid's OH template on the section loop (axial, pitch) mm between the stations s_in and s_out. sp
    is the level-1 spacing and level the factor f that scales it (OpenGrid refinement 1/f); source is cascade_provenance's
    record of the cut. Returns the opengrid.CascadeMesh and its mesh.json record, whose blade_rows list the blade's node ids
    from the shared leading-edge node to the trailing edge (bottom the +pitch side, top the other)."""
    import opengrid

    override = {} if sp.max_tangential_mm is None else {"max_tangential_mm": sp.max_tangential_mm}
    control = sp.cascade_wall_deviation or {}
    if sp.cascade_mesh_wall_s is not None:
        override["wall_s"] = sp.cascade_mesh_wall_s
    # OpenGrid's default cell budget of 100,000 refuses levels finer than about f = 0.45.
    try:
        m = opengrid.mesh_cascade(np.ascontiguousarray(loop, dtype=float), "mm", s_in, s_out, pitch,
                                  (sp.wall, sp.hmax, sp.growth, sp.le, sp.inlet), level, "su2",
                                  max_cells=1_000_000, **override, **control, **source)
    except TypeError as exc:
        if control and "keyword" in str(exc) and next(iter(control)) in str(exc):
            raise ValueError(f"installed OpenGrid does not accept the requested {next(iter(control))} control") from exc
        raise
    measured = {}
    if sp.cascade_mesh_wall_s is not None:
        _check_cascade_mesh_budget(json.loads(m.manifest_json()), sp.cascade_mesh_wall_s)
        measured["cascade_mesh_wall_s"] = sp.cascade_mesh_wall_s
    if control:
        quality = json.loads(m.quality_json()) if hasattr(m, "quality_json") else {}
        report = quality.get("wall_deviation")
        _check_cascade_wall_deviation(report, sp, level)
        measured["wall_deviation"] = report
    edges = json.loads(m.landmarks_json())
    ends = {k: {"kind": edges[k]["kind"], "point_mm": [x / MM for x in edges[k]["point_m"]]} for k in ("leading_edge", "trailing_edge")}
    return m, {"passage": "cascade", "topology": "oh", "mesher": f"opengrid {opengrid.__version__} OH", "pitch_mm": pitch,
               **_blade_coordinate_record(m), **measured, "counts": m.counts, "blade_rows": {k: v.tolist() for k, v in m.blade_rows.items()}, "quality": m.quality,
               "edges": {"rule": edges["rule"], "chord_mm": edges["chord_m"] / MM, **ends}, "opengrid_seconds": m.perf_total_s,
               "manifest_semantic_sha256": m.manifest_semantic_sha256, "mesh_semantic_sha256": m.semantic_sha256}


def write_cascade(mesh: Any, ldir: Path) -> dict[str, list[int]]:
    """A cascade level's files beside its mesh.json: mesh.su2 (OpenGrid's SU2 writer), points.npy (m), OpenGrid's manifest
    (manifest.json) and the level's MeshProvenance (provenance.json). Returns each marker's node ids (markers.json)."""
    import opengrid
    from opencad.sim.interchange import MeshProvenance

    check = ldir / "opengrid-check.cfg"
    record = json.loads(mesh.write_su2(ldir / "mesh.su2", check))
    check.unlink()
    np.save(ldir / "points.npy", np.asarray(mesh.points))
    manifest = mesh.manifest_json()
    (ldir / "manifest.json").write_text(manifest)
    provenance = MeshProvenance(generator="opengrid", version=opengrid.__version__, topology="OH", native_to_solver=True,
                                files={"mesh.su2": record["write"]["files"]["mesh.su2"], "manifest.json": _file_hash(ldir / "manifest.json")},
                                cells=mesh.cell_count, points=mesh.point_count, manifest_semantic_sha256=mesh.manifest_semantic_sha256,
                                perf=json.loads(manifest)["perf"])
    dump_json(ldir / "provenance.json", provenance.model_dump(mode="json", exclude_none=True))
    return {k: np.unique(mesh.markers[k]).tolist() for k in CASCADE_MARKERS}


def hub_leakage(sim: Any, rg: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Checked leak settings; ``radial_angle_deg`` is measured from downstream axial to outward radial (90 = radial)."""
    hl = sim.settings.get("hub_leakage")
    if not hl:
        return None
    hl = json.loads(hl) if isinstance(hl, str) else dict(hl)
    unknown = set(hl) - {"mass_flow_kgs", "gap_mm", "swirl", "radial_angle_deg", "density_kgm3", "z_mm", "row"}
    if unknown or "mass_flow_kgs" not in hl or "gap_mm" not in hl:
        raise ValueError(f"hub_leakage needs mass_flow_kgs and gap_mm (and takes swirl, density_kgm3, z_mm, row), not {sorted(hl)}")
    out = {"mass_flow_kgs": float(hl["mass_flow_kgs"]), "gap_mm": float(hl["gap_mm"]), "swirl": float(hl.get("swirl", 1.0)),
           "radial_angle_deg": float(hl.get("radial_angle_deg", 90.0)),
           "density_kgm3": None if hl.get("density_kgm3") is None else float(hl["density_kgm3"]), "row": int(hl.get("row", 1)),
           "z_mm": None if hl.get("z_mm") is None else float(hl["z_mm"])}
    if out["mass_flow_kgs"] <= 0 or out["gap_mm"] <= 0:
        raise ValueError("hub_leakage mass_flow_kgs and gap_mm must be positive")
    if not 0 < out["radial_angle_deg"] <= 90:
        raise ValueError("hub_leakage radial_angle_deg must be in (0, 90], measured from the downstream axial direction")
    if rg is not None and out["z_mm"] is None:
        if not rg.get("rotating"):
            raise ValueError("hub_leakage: the row has no rotating hub to leak past")
        out["z_mm"] = float(min(a for a, _ in rg["rotating"]))
    return out


def edge_regularization(geom: Any, sim: Any, blade_body: str) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    """Source-backed circular analysis-edge radii for one row.

    ``edge_elements_csv`` is a JSON mapping from row body to a design-relative
    CSV. The source tables state inlet/outlet thickness; the circular radius is
    half that value.
    """
    raw = sim.settings.get("edge_elements_csv")
    if not raw:
        return None, None
    mapping = json.loads(raw) if isinstance(raw, str) else dict(raw)
    if not isinstance(mapping, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()):
        raise ValueError("edge_elements_csv must be a JSON mapping from selected row bodies to design-relative CSV files")
    if blade_body not in mapping:
        return None, None
    relative = Path(mapping[blade_body])
    path = (geom.actx.design_dir / relative).resolve(strict=True)
    if relative.is_absolute() or not path.is_relative_to(geom.actx.design_dir.resolve()):
        raise ValueError("edge thickness tables must be inside the design bundle")
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    required = {"percent_span_from_tip", "inlet_thickness_cm", "outlet_thickness_cm"}
    if not rows or not required <= set(rows[0]):
        raise ValueError(f"{relative}: edge table needs {sorted(required)}")
    try:
        values = sorted((float(row["percent_span_from_tip"]), 5.0 * float(row["inlet_thickness_cm"]),
                         5.0 * float(row["outlet_thickness_cm"])) for row in rows)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{relative}: edge thickness values must be numeric") from exc
    percent, leading, trailing = map(list, zip(*values, strict=True))
    if percent[0] != 0.0 or percent[-1] != 100.0 or any(b <= a for a, b in itertools.pairwise(percent)):
        raise ValueError(f"{relative}: percent_span_from_tip must increase from 0 to 100")
    if not bool(sim.settings.get("edge_round_leading", True)):
        leading = [0.0] * len(leading)
    if not bool(sim.settings.get("edge_round_trailing", True)):
        trailing = [0.0] * len(trailing)
    record = {"percent_span_from_tip": percent, "leading_radius_mm": leading, "trailing_radius_mm": trailing,
              "blend_mm": float(sim.settings.get("edge_blend_mm", 2.54))}
    source = {"path": path.relative_to(geom.actx.design_dir.resolve()).as_posix(),
              "sha256": _file_hash(path), "role": f"{blade_body} source blade-element edge thicknesses"}
    return record, source


def rotor_provenance(geom: Any, sim: Any, blade_body: str, shroud: str | list[str], fluid: str, joint: str, z_in: float,
                     z_out: float, *, blade_count: int | None = None, clearance: float | None = None,
                     geometry: dict[str, Any] | None = None) -> dict[str, Any]:
    """What OpenGrid's row intake seals with a row's rotor_geometry output `geometry` (a single rotor's, or a stage row's with
    its blade_count and clearance overrides): the placed bodies it read (path, SHA-256, role), the chordal deflection the
    intake reads the cuts at (the output's intake_deflection_mm, else blade_deflection_mm) and the extraction call, with the
    blade tessellation's deflection and the output's attached_mm where the CAD's tolerance or a setting moved them, and the
    output's section_cuts and section_spacing_mm where the opt-in brep cuts made it."""
    from opencad.paths import REPO_ROOT

    sources = []
    for b in sorted(sim.bodies):
        if b == fluid:
            continue
        step = Path(geom.step(b)).resolve()
        path = step.relative_to(REPO_ROOT).as_posix() if step.is_relative_to(REPO_ROOT) else str(step)
        sources.append({"path": path, "sha256": _file_hash(step), "role": f"placed body {b} read by rotor_geometry"})
    s = sim.settings
    extraction = {"function": "opencad.sim.su2.rotor_geometry", "simulation": sim.id, "blade_body": blade_body,
                  "shroud_bodies": [shroud] if isinstance(shroud, str) else list(shroud), "z_range_mm": [z_in, z_out],
                  "frame_joint": joint, "clearance_override_mm": s.get("tip_clearance_mm") if clearance is None else clearance,
                  "cavity_bridge_mm": float(s.get("cavity_bridge_mm", 6.0))}
    if blade_count is not None:
        extraction["blade_count"] = blade_count
    deflection = float(s.get("blade_deflection_mm", 0.005))
    if "intake_deflection_mm" in (geometry or {}):  # recorded only where they differ from the defaults
        extraction["blade_deflection_mm"], deflection = deflection, float(geometry["intake_deflection_mm"])
    if "attached_mm" in (geometry or {}):
        extraction["attached_mm"] = float(geometry["attached_mm"])
    if "section_cuts" in (geometry or {}):  # recorded only for the opt-in brep cuts
        extraction["section_cuts"] = str(geometry["section_cuts"])
        extraction["section_spacing_mm"] = float(geometry["section_spacing_mm"])
    edges, edge_source = edge_regularization(geom, sim, blade_body)
    if edge_source is not None:
        sources.append(edge_source)
    return {"name": f"{sim.id}-{blade_body}", "sources": sources, "deflection_mm": deflection,
            "extraction": extraction, **({"edge_regularization": edges} if edges else {})}


@dataclass
class RotorPassage:
    """A single rotor's OpenGrid row as opencad writes it: the opengrid.RowMesh, its points in the assembly frame (m), its
    patches under the marker names downstream readers use (a gap's blade_tip or blade_root joins blade), each with its OpenGrid
    patch kind, the row intake (opengrid.intake.RowIntake) and the mesh spec it was meshed with."""

    row: Any
    points: np.ndarray
    patches: dict[str, tuple[dict[str, Any], np.ndarray]]
    intake: Any
    spec: dict[str, Any]


def _maximum_face_angle(points: np.ndarray, faces: np.ndarray) -> float:
    """Largest interior angle on a set of ordered polygon faces."""
    if not len(faces):
        return 0.0
    polygon = np.asarray(points, float)[np.asarray(faces, np.int64)]
    incoming = np.roll(polygon, 1, axis=1) - polygon
    outgoing = np.roll(polygon, -1, axis=1) - polygon
    scale = np.linalg.norm(incoming, axis=2) * np.linalg.norm(outgoing, axis=2)
    cosine = np.einsum("fvi,fvi->fv", incoming, outgoing) / np.maximum(scale, 1e-300)
    return float(np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0))).max())


def _row_spec(
    sp: Spacing,
    level: float,
    sim: Any,
    z_in: float,
    z_out: float,
    interior_station_planes_mm: list[float] | None = None,
) -> dict[str, Any]:
    """The OpenGrid row spec of a level: the level-1 spacing in metres (first layer, growth, edge, core and tangential, inlet and
    outlet, the span cap) at refinement factor 1/level, which scales each length by level and the growth to its level-th
    power as Spacing.at does; the fluid body's planes as the stations; the clearance meshed as a gap."""
    row = {"endwall_first_layer": {"kind": "blade"}, "max_span_spacing_m": float(sim.settings.get("span_hmax_mm", 1.5)) * MM,
           "clearance": {"kind": "gap"}, "confirm_refusal": True}
    if interior_station_planes_mm:
        row["interior_stations_m"] = [float(value) * MM for value in interior_station_planes_mm]
    return {"schema_version": 2, "topology": "OH", "profile": "su2",
            "spacing": {"first_layer_m": sp.wall * MM, "first_layer_rule": {"kind": "spacing"}, "growth": sp.growth,
                        "le_te_m": sp.le * MM, "max_tangential_m": sp.tangential * MM, "core_m": sp.hmax * MM, "inlet_outlet_m": sp.inlet * MM},
            "stations": {"kind": "explicit", "inlet_m": z_in * MM, "outlet_m": z_out * MM},
            "refinement_factor": 1.0 / level, "periodic": {"kind": "blade_row"},
            "section": {"span_fraction": None, "extrusion_thickness_m": None},
            "targets": {"max_non_orthogonality_deg": 65.0, "max_skewness": 2.0, "min_determinant": 0.01, "min_weight": 0.2,
                        "min_scaled_corner_jacobian": 0.2, "max_periodic_mismatch_m": 1e-12},
            "budget": {"max_cells": 20_000_000, "wall_s": 120.0},
            "row": row}


def rotor_mesh(rg: dict[str, Any], z_in: float, z_out: float, sp: Spacing, level: float, sim: Any, *,
               leak: dict[str, Any] | None = None, source: dict[str, Any],
               interior_stations: tuple[list[float], list[str]] | None = None) -> tuple[RotorPassage, dict[str, Any]]:
    """A single rotor's passage: OpenGrid's stacked OH row (opengrid.mesh_row) between the stations z_in and z_out mm, on the
    blade-row spec opengrid.intake seals from rotor_geometry's output rg. sp is the level-1 spacing and level the factor f that
    scales it (OpenGrid refinement 1/f); the clearance is meshed as a gap, the rotating hub ranges split the hub into hub and
    hub_static, and leak (the row's hub_leakage) carves the hub_leak strip, OpenGrid's band re-carved as the nominal strip
    (nominal_strip; periodic_strip: a periodic node injects on both sides or on neither). source is rotor_provenance's
    record. Returns the passage and its mesh.json record, whose leak lists the strip's nodes (xyz in the assembly frame, m),
    which of them are free (on no wall, and on a periodic line only with a free image) and each one's injecting fraction,
    with the free nodes' dual area (a quarter of each strip face per node), the nominal area (gap_area_mm2) and OpenGrid's
    band."""
    from opengrid.intake import row_spec_from_geometry

    import opengrid

    station_planes, station_ids = (
        rotor_interior_stations(z_in, z_out, sim.settings) if interior_stations is None else interior_stations
    )
    intake = row_spec_from_geometry(rg, name=source["name"], stations_mm=(z_in, z_out), rotating=bool(rg.get("rotates", True)),
                                    sources=source["sources"], deflection_mm=source["deflection_mm"], extraction=source["extraction"],
                                    hub_leak_mm=(leak["z_mm"], leak["gap_mm"]) if leak else None,
                                    edge_regularization=source.get("edge_regularization"))
    spec = _row_spec(sp, level, sim, z_in, z_out, station_planes)
    row = opengrid.mesh_row(intake.spec_json, json.dumps(spec), hub_rotating=intake.hub_rotating_m, hub_leak=intake.hub_leak_m)
    record, quality = json.loads(row.record_json()), json.loads(row.quality_json())
    frame = intake.record["frame"]
    about = {"kind": "rotational", "axis": dict(zip("xyz", frame["axis"])), "centre_m": {k: x * MM for k, x in zip("xyz", frame["origin_mm"])}}
    patches: dict[str, tuple[dict[str, Any], np.ndarray]] = {}
    for p in record["patches"]:
        name, kind = ("blade" if p["name"] in ("blade_tip", "blade_root") else p["name"]), p["kind"]
        if kind["type"] == "cyclic":  # OpenGrid's pair turns about +z through the origin of the spec frame
            kind = {"type": "cyclic", "neighbour": kind["neighbour"], "match_tolerance": kind["match_tolerance"],
                    "transform": {**about, "angle_rad": kind["angle_rad"]}}
        faces = np.asarray(row.patches[p["name"]], dtype=np.int64)
        patches[name] = (patches[name][0], np.vstack([patches[name][1], faces])) if name in patches else (kind, faces)
    points = intake.to_assembly(np.asarray(row.points))
    hexes = quality["hexahedra"]
    q = {"cells": row.cell_count, "points": row.point_count, "min_volume_m3": hexes["minimum_volume_m3"],
         "nonpositive": hexes["nonpositive_volume"], "nonpositive_jacobian": hexes["nonpositive_jacobian"],
         "distorted": hexes["su2_distorted"], "profile": quality["profile"], "verdict": row.verdict,
         "failed_gates": [g["gate"] for g in quality["hard_gates"] if not g["passed"]],
         "walls": [{"patch": "blade", **{k: quality["fidelity"][k] for k in ("chordal_max_m", "chordal_threshold_m", "node_max_m")}}]
         + [{k: w.get(k) for k in ("patch", "chordal_max_m", "chordal_threshold_m", "node_max_m")} for w in quality.get("walls", [])]}
    for wall in q["walls"]:
        if wall["patch"] in patches:
            wall["max_face_angle_deg"] = _maximum_face_angle(points, patches[wall["patch"]][1])
    counts, n = dict(row.counts), int(rg["blade_count"])
    meta = {"passage": "rotor", "topology": "oh", "mesher": f"opengrid {opengrid.__version__} OH", "clearance_construction": "v5",
            "counts": counts, "blade_layers": counts["spans"] - 1, "gap_layers": counts.get("gap_layers", 0),
            "clearance_mm": rg["clearance"], "hub_clearance_mm": float(rg.get("hub_clearance", 0.0)), "blade_count": n,
            "pitch_deg": 360.0 / n, "quality": q, "blade_patches": [p for p in row.patches if p in ("blade", "blade_tip", "blade_root")],
            "frame": frame, "row_spec_semantic_sha256": intake.semantic_sha256, "row_intake_record_sha256": intake.record["record_sha256"],
            "opengrid_seconds": row.perf_total_s, "manifest_semantic_sha256": row.manifest_semantic_sha256,
            "mesh_semantic_sha256": row.semantic_sha256}
    if station_planes:
        meta.update(interior_station_planes_mm=station_planes, interior_station_ids=station_ids)
    if leak:
        strip, own = patches["hub_leak"][1], record["hub_leak"]
        nodes = np.unique(strip)
        free = ~np.isin(nodes, np.concatenate([f.ravel() for kind, f in patches.values() if kind["type"] == "wall"]))
        X = points[strip]
        dual = np.zeros(len(points))
        np.add.at(dual, strip.ravel(), np.repeat(0.125 * np.linalg.norm(np.cross(X[:, 2] - X[:, 0], X[:, 3] - X[:, 1]), axis=1), 4))
        area = float(dual[nodes[free]].sum())
        if len(nodes) != own["nodes"] or int(free.sum()) != own["free_nodes"] or abs(area - own["free_area_m2"]) > 1e-9 * own["free_area_m2"]:
            raise ValueError(f"the hub-leak strip's free nodes ({int(free.sum())} of {len(nodes)}, {area:.6g} m2) disagree with "
                             f"OpenGrid's record ({own['free_nodes']} of {own['nodes']}, {own['free_area_m2']:.6g} m2)")
        # OpenGrid carves the legacy band (free area at least the gap times the band's area over its axial extent); the
        # leak enters through the nominal strip instead, re-carved from the same stationary faces (D66)
        nominal = leak["gap_mm"] * 2 * math.pi * float(rg["flowpath"].hub(np.array([leak["z_mm"]]))[0]) / n
        walls = [f for name, (kind, f) in patches.items() if kind["type"] == "wall" and name not in ("hub", "hub_static")]
        still = np.vstack([patches["hub_static"][1], strip])
        cyclic = patches["periodic1"][0]
        images = periodic_images(points, patches["periodic1"][1], patches["periodic2"][1], np.union1d(still, patches["hub"][1]),
                                 np.array([about["axis"][k] for k in "xyz"]), np.array([about["centre_m"][k] for k in "xyz"]),
                                 cyclic["transform"]["angle_rad"], cyclic["match_tolerance"])
        band, rest, s = periodic_strip(points, still, patches["hub"][1], np.concatenate([f.ravel() for f in walls]),
                                       leak["z_mm"], leak["gap_mm"], nominal, images,
                                       cyclic_faces=(patches["periodic1"][1], patches["periodic2"][1]))
        patches["hub_leak"] = (patches["hub_leak"][0], band)
        patches["hub_static"] = (patches["hub_static"][0], rest)
        inward = leak_dual_normals(points, band, np.asarray(frame["origin_mm"]) * MM, np.asarray(frame["axis"]))
        meta["leak"] = {"z_mm": leak["z_mm"], "gap_mm": leak["gap_mm"], "rule": "nominal strip (D66)", "band_mm": s["band_mm"],
                        "faces": len(band), "nodes": len(s["nodes"]), "free": int(s["free"].sum()), "area_mm2": s["area_m2"] / MM ** 2,
                        "gap_area_mm2": nominal, "injecting": int((s["fraction"] > 0).sum()),
                        "opengrid_band": {"band_mm": [z / MM for z in own["band_m"]], "faces": own["faces"], "nodes": len(nodes),
                                          "free": int(free.sum()), "area_mm2": area / MM ** 2, "gap_area_mm2": own["gap_area_m2"] / MM ** 2},
                        "xyz": points[s["nodes"]].tolist(), "dual_normals_m2": inward.tolist(), "free_mask": s["free"].astype(int).tolist(),
                        "fraction": s["fraction"].tolist()}
    return RotorPassage(row, points, patches, intake, spec), meta


def leak_dual_normals(points: np.ndarray, faces: np.ndarray, origin: np.ndarray, axis: np.ndarray) -> np.ndarray:
    """Inward SU2 median-dual area vectors of the sorted hub-strip nodes, in square metres."""
    nodes, local = np.unique(faces, return_inverse=True)
    xyz = points[faces]
    center = xyz.mean(axis=1)[:, None, :]
    forward = (np.roll(xyz, -1, axis=1) - xyz) / 2
    backward = (np.roll(xyz, 1, axis=1) - xyz) / 2
    corner = (np.cross(forward, center - xyz) + np.cross(center - xyz, backward)) / 2
    radial = center[:, 0] - origin
    radial -= (radial @ axis)[:, None] * axis
    projection = np.einsum("ij,ij->i", corner.sum(axis=1), radial)
    if np.any(projection == 0):
        raise ValueError("hub-leak face has no inward radial projection")
    corner *= np.sign(projection)[:, None, None]
    normals = np.zeros((len(nodes), 3))
    np.add.at(normals, local.ravel(), corner.reshape(-1, 3))
    return normals


def nominal_strip(points: np.ndarray, still: np.ndarray, moving: np.ndarray, walls: np.ndarray, z_mm: float, gap_mm: float,
                  area_mm2: float, *, paired_faces: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """A row's hub-leak strip (D66; D70: a single rotor's and a stage row's): the nominal strip's area_mm2 (the gap times the
    passage's share of the hub's circumference at z_mm) placed as close to the rotating hub as whole faces allow. Among the
    stationary hub faces `still` that touch no rotating-hub node (SU2 drains the energy of an inlet node on a rotating wall), the band is the narrowest
    one ending at z_mm, widened upstream from one gap a quarter gap at a time, whose free nodes (on no other stationary face,
    rotating face of `moving` or node of `walls`) carry that area in dual area (a quarter of each band face per node). The free
    nodes nearest the rotating hub then take the area, the last of them (all those at its axial position, so a row of nodes
    fills round the pitch together) a fraction of their dual area. Returns the band, the other stationary faces and the
    record: the band's nodes (sorted), which are free, each one's injecting fraction, the free area (m2) and the band's axial
    extent (mm). Where faces meet a cyclic edge, both sides must qualify for the band."""
    from opencad.sim.su2_leak_faces import keep_paired_faces

    z_end, gap = z_mm * MM, gap_mm * MM
    zc = points[still][..., 2]
    lo, hi = zc.min(axis=1), zc.max(axis=1)
    clear = ~np.isin(still, moving).any(axis=1)
    other = np.concatenate([moving.ravel(), walls.ravel()])
    h = gap
    while True:
        sel = (hi > z_end - h) & (lo < z_end + 1e-9) & clear
        if paired_faces is not None:
            # The opposing side can belong to the rotating hub. Its faces stay closed.
            allowed = np.concatenate((sel, np.zeros(len(moving), dtype=bool)))
            keep_paired_faces(allowed, paired_faces)
            sel = allowed[:len(still)]
        if sel.any():
            band = still[sel]
            nodes = np.unique(band)
            free = ~np.isin(nodes, np.concatenate([still[~sel].ravel(), other]))
            X = points[band]
            dual = np.zeros(len(points))
            np.add.at(dual, band.ravel(), np.repeat(0.125 * np.linalg.norm(np.cross(X[:, 2] - X[:, 0], X[:, 3] - X[:, 1]), axis=1), 4))
            area = float(dual[nodes[free]].sum())
            if area >= area_mm2 * MM ** 2:
                break
        if z_end - h < lo.min():
            raise ValueError(f"no band of the stationary hub upstream of z = {z_mm:.3f} mm carries the nominal strip's "
                             f"{area_mm2:.4g} mm2")
        h += 0.25 * gap
    fraction = np.zeros(len(nodes))
    left = area_mm2 * MM ** 2
    zf = np.round(points[nodes, 2], 9)
    for zk in np.unique(zf[free])[::-1]:
        group = free & (zf == zk)
        a = float(dual[nodes[group]].sum())
        fraction[group] = min(1.0, max(0.0, left / a))
        left -= a * fraction[group][0]
    z = points[nodes, 2] / MM
    return band, still[~sel], {"nodes": nodes, "free": free, "fraction": fraction, "area_m2": area,
                               "band_mm": [float(z.min()), float(z.max())]}


def periodic_strip(points: np.ndarray, still: np.ndarray, moving: np.ndarray, walls: np.ndarray, z_mm: float, gap_mm: float,
                   area_mm2: float, images: dict[int, int], *,
                   cyclic_faces: tuple[np.ndarray, np.ndarray] | None = None) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """nominal_strip on a rotation-periodic passage: a strip node on a periodic line and its image (`images`) are one node
    to SU2, so a free node whose image is not free (its side's band ends on a stationary face there, a wall) is held as a
    wall node and the strip is placed again, until every injecting periodic node's image injects too: a node would otherwise
    be a mass-flow inlet on one side and a wall on the other, which diverges as the frame's rotation ramps up.
    For a native mesh the cyclic patches also pair the actual leak faces so that both images carry the same wall law."""
    from opencad.sim.su2_leak_faces import periodic_hub_face_pairs

    pairs = periodic_hub_face_pairs(np.vstack((still, moving)), images, *cyclic_faces) if cyclic_faces is not None else None
    held = walls
    while True:
        band, rest, s = nominal_strip(points, still, moving, held, z_mm, gap_mm, area_mm2, paired_faces=pairs)
        free = set(s["nodes"][s["free"]].tolist())
        lone = [n for n in free if images.get(n, n) not in free]
        if not lone:
            return band, rest, s
        held = np.concatenate([held, np.asarray(lone, dtype=held.dtype)])


def periodic_images(points: np.ndarray, first: np.ndarray, second: np.ndarray, among: np.ndarray, axis: np.ndarray,
                    centre: np.ndarray, angle: float, tolerance: float) -> dict[int, int]:
    """Each node of `among` on the periodic faces `first` or `second` and its image on the other, the node `angle` rad (either
    way) about the axis through centre away, within tolerance (m)."""
    nodes = [np.intersect1d(np.unique(f), among) for f in (first, second)]
    k = axis / np.linalg.norm(axis)
    images: dict[int, int] = {}
    for a, b in (nodes, nodes[::-1]):
        if not len(a) or not len(b):
            continue
        for sign in (1.0, -1.0):
            c, s = math.cos(sign * angle), math.sin(sign * angle)
            d = points[a] - centre
            rotated = centre + d * c + np.cross(k, d) * s + np.outer(d @ k, k) * (1 - c)
            gap = np.linalg.norm(rotated[:, None, :] - points[b][None, :, :], axis=2)
            hit = gap.min(axis=1) <= tolerance
            images.update(zip(a[hit].tolist(), b[gap.argmin(axis=1)[hit]].tolist()))
    return images


_HEX_FACES = np.asarray(
    ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)),
    dtype=np.int64,
)


def rotor_interior_station_surfaces(
    mesh: RotorPassage, planes_mm: list[float], station_ids: list[str]
) -> dict[str, Any]:
    """Internal hexahedral faces on each exact named row station, separate from boundary patches."""

    if len(planes_mm) != len(station_ids):
        raise ValueError("interior station planes and ids must match")
    frame = mesh.intake.record["frame"]
    origin = np.asarray(frame["origin_mm"], float) * MM
    axis = np.asarray(frame["axis"], float)
    axis /= np.linalg.norm(axis)
    axial_mm = (mesh.points - origin) @ axis / MM
    cells = np.asarray(mesh.row.cells, dtype=np.int64)
    row_record = json.loads(mesh.row.record_json())
    columns = list(row_record.get("interior_station_columns") or [])
    stations = []
    for index, (plane, station_id) in enumerate(zip(planes_mm, station_ids)):
        distance = np.abs(axial_mm - plane)
        on_plane = distance <= 1e-9
        crossing = cells[on_plane[cells].sum(axis=1) >= 4]
        candidates = crossing[:, _HEX_FACES].reshape(-1, 4) if len(crossing) else np.empty((0, 4), dtype=np.int64)
        faces = candidates[on_plane[candidates].all(axis=1)]
        if len(faces):
            canonical = np.sort(faces, axis=1)
            _, first = np.unique(canonical, axis=0, return_index=True)
            faces = faces[np.sort(first)]
        if not len(faces):
            raise ValueError(f"structured row has no exact face layer at interior station {station_id!r} ({plane:g} mm)")
        nodes = np.unique(faces)
        error = float(distance[nodes].max())
        if error > 1e-9:
            raise ValueError(f"interior station {station_id!r} misses its requested plane by {error:.6g} mm")
        stations.append({
            "id": station_id,
            "plane_mm": float(plane),
            **({"structured_column": int(columns[index])} if index < len(columns) else {}),
            "nodes": nodes.tolist(),
            "faces": faces.tolist(),
            "max_plane_error_mm": error,
        })
    return {
        "schema": 1,
        "kind": "structured-interior-stations",
        "origin_m": origin.tolist(),
        "axis": axis.tolist(),
        "stations": stations,
    }


def write_rotor(
    mesh: RotorPassage,
    ldir: Path,
    interior_stations: tuple[list[float], list[str]] | None = None,
) -> dict[str, list[int]]:
    """A single rotor level's files beside its mesh.json: mesh.su2 (OpenGrid's SU2 writer on the assembly-frame points and the
    legacy marker names), points.npy (m), OpenGrid's manifest (manifest.json), the sealed blade-row spec (row-spec.json) and
    its intake record (row-intake.json), and the level's MeshProvenance (provenance.json). Returns each marker's node ids
    (markers.json)."""
    import opengrid
    from opencad.sim.interchange import MeshProvenance

    hexmesh = opengrid.HexMesh(np.ascontiguousarray(mesh.points), np.asarray(mesh.row.cells, dtype=np.int64),
                               [(name, json.dumps(kind), faces) for name, (kind, faces) in mesh.patches.items()])
    check = ldir / "opengrid-check.cfg"
    record = json.loads(hexmesh.write_su2(ldir / "mesh.su2", check, [n for n, (k, _) in mesh.patches.items() if k["type"] == "wall"],
                                          [n for n, (k, _) in mesh.patches.items() if k["type"] == "patch"]))
    check.unlink()
    np.save(ldir / "points.npy", mesh.points)
    manifest = mesh.row.write_manifest(ldir)
    (ldir / "row-spec.json").write_text(mesh.intake.spec_json)
    dump_json(ldir / "row-intake.json", mesh.intake.record)
    extra_files: dict[str, str] = {}
    if interior_stations and interior_stations[0]:
        station_file = ldir / "interior-stations.json"
        dump_json(station_file, rotor_interior_station_surfaces(mesh, *interior_stations))
        extra_files[station_file.name] = _file_hash(station_file)
    provenance = MeshProvenance(generator="opengrid", version=opengrid.__version__, topology="OH", native_to_solver=True,
                                files={"mesh.su2": record["write"]["files"]["mesh.su2"],
                                       **{f: _file_hash(ldir / f) for f in ("manifest.json", "row-spec.json", "row-intake.json")},
                                       **extra_files},
                                cells=mesh.row.cell_count, points=mesh.row.point_count,
                                manifest_semantic_sha256=mesh.row.manifest_semantic_sha256, perf=json.loads(manifest)["perf"])
    dump_json(ldir / "provenance.json", provenance.model_dump(mode="json", exclude_none=True))
    return {name: np.unique(faces).tolist() for name, (_, faces) in mesh.patches.items()}


@dataclass
class StageZone:
    """One row of an OpenGrid stage as write_stage writes it, its OpenGrid row let go once meshed (a stage holds every row
    at once): the zone's opengrid.HexMesh, its points in the assembly frame (m), its patches under zone_markers' names with
    their OpenGrid patch kinds, OpenGrid's manifest as its writer wrote it, the row intake, and the row's counts and manifest
    semantic hash."""

    hexmesh: Any
    points: np.ndarray
    patches: dict[str, tuple[dict[str, Any], np.ndarray]]
    manifest: bytes
    intake: Any
    cells: int
    point_count: int
    manifest_semantic_sha256: str


def stage_mesh(rgs: list[dict[str, Any]], zb: list[float], sp: Spacing, level: float, sim: Any, *,
               leak: dict[str, Any] | None, sources: list[dict[str, Any]]) -> list[tuple[StageZone, dict[str, Any]]]:
    """A stage's rows through OpenGrid, in flow order: row k's stacked OH passage (rotor_mesh) between its own stations zb[k]
    and zb[k + 1] mm (explicit: the stage's inlet, mixing planes and outlet), on the spec opengrid.intake seals from that row's
    rotor_geometry output and its provenance sources[k]; the hub leak on its row, as the nominal strip. sp is the level-1
    spacing and level the factor f (OpenGrid refinement 1/f), as for a single rotor. Each row becomes its zone (StageZone)
    before the next is meshed."""
    import tempfile

    import opengrid

    out = []
    for k, g in enumerate(rgs):
        mesh, info = rotor_mesh(g, zb[k], zb[k + 1], sp, level, sim, leak=leak if leak and leak["row"] == k + 1 else None,
                                source=sources[k], interior_stations=([], []))
        names = zone_markers(k + 1, len(rgs))
        patches = {names.get(name, name): ({**kind, "neighbour": names[kind["neighbour"]]} if kind["type"] == "cyclic" else kind, faces)
                   for name, (kind, faces) in mesh.patches.items()}
        hexmesh = opengrid.HexMesh(np.ascontiguousarray(mesh.points), np.asarray(mesh.row.cells, dtype=np.int64),
                                   [(name, json.dumps(kind), faces) for name, (kind, faces) in patches.items()])
        with tempfile.TemporaryDirectory() as d:
            mesh.row.write_manifest(Path(d))
            manifest = (Path(d) / "manifest.json").read_bytes()
        out.append((StageZone(hexmesh, mesh.points, patches, manifest, mesh.intake, mesh.row.cell_count, mesh.row.point_count,
                              mesh.row.manifest_semantic_sha256), info))
        del mesh
    return out


def write_stage(zones: list[StageZone], ldir: Path) -> dict[str, list[int]]:
    """An OpenGrid stage level's files beside its mesh.json: mesh.su2 (OpenGrid's SU2 multizone writer, one zone per row in
    flow order), points_<k>.npy (m), per zone OpenGrid's manifest (manifest_<k>.json), the sealed blade-row spec
    (row-spec_<k>.json) and its intake record (row-intake_<k>.json), and the level's MeshProvenance (provenance.json: those
    files' SHA-256, the zones' cells and points, the hash of the zones' manifest semantic hashes in flow order, each
    manifest's perf and the writer's own: the interface build and write_su2 stages). Returns each marker's zone-local node
    ids (markers.json)."""
    import opengrid
    from opencad.sim.interchange import MeshProvenance

    n = len(zones)
    walls, far, markers, files, perf = [], [], {}, {}, []
    for k, zone in enumerate(zones):
        walls += [name for name, (kind, _) in zone.patches.items() if kind["type"] == "wall"]
        far += [name for name, (kind, _) in zone.patches.items() if kind["type"] == "patch"]
        markers.update({name: np.unique(faces).tolist() for name, (_, faces) in zone.patches.items()})
        np.save(ldir / f"points_{k}.npy", zone.points)
        (ldir / f"manifest_{k}.json").write_bytes(zone.manifest)
        perf.append(json.loads(zone.manifest)["perf"])
        (ldir / f"row-spec_{k}.json").write_text(zone.intake.spec_json)
        dump_json(ldir / f"row-intake_{k}.json", zone.intake.record)
        files |= {f"{stem}_{k}.json": _file_hash(ldir / f"{stem}_{k}.json") for stem in ("manifest", "row-spec", "row-intake")}
    pairs = [(zone_markers(k + 1, n)["outlet"], zone_markers(k + 2, n)["inlet"]) for k in range(n - 1)]
    coupled = {m for pair in pairs for m in pair}
    check = ldir / "opengrid-check.cfg"
    record = json.loads(opengrid.write_su2_zones([z.hexmesh for z in zones], ldir / "mesh.su2", check, walls,
                                                 [m for m in far if m not in coupled], pairs))
    for name in [check.name, *(f"zone_{k + 1}.cfg" for k in range(n) if n > 1)]:
        (ldir / name).unlink()
    semantic = hashlib.sha256("".join(f"{z.manifest_semantic_sha256}\n" for z in zones).encode()).hexdigest()
    provenance = MeshProvenance(generator="opengrid", version=opengrid.__version__, topology="OH", native_to_solver=True,
                                files={"mesh.su2": record["write"]["files"]["mesh.su2"], **files},
                                cells=sum(z.cells for z in zones), points=sum(z.point_count for z in zones),
                                manifest_semantic_sha256=semantic, perf={"zones": perf, "stage": record["perf"]})
    dump_json(ldir / "provenance.json", provenance.model_dump(mode="json", exclude_none=True))
    return markers


def _seal_tip_refinement_record(record: dict[str, Any]) -> dict[str, Any]:
    sealed = dict(record)
    sealed["record_sha256"] = hashlib.sha256(
        json.dumps(sealed, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()
    return sealed


def _refined_stage_zone(
    mesh_path: Path, zone_number: int, source: StageZone, source_quality: dict[str, Any]
) -> tuple[Any, np.ndarray, np.ndarray, dict[str, np.ndarray], dict[str, Any]]:
    """Read and independently audit one post-write SU2 zone, restoring native patch orientation."""
    import opengrid
    from opengrid import _tip_su2

    with mesh_path.open("rb") as stream:
        points, cells, marker_rows, *_ = _tip_su2.read(stream, zone_number)
    if set(marker_rows) != set(source.patches):
        raise ValueError(
            f"refined zone markers differ from the ordinary OpenGrid row: "
            f"missing {sorted(set(source.patches) - set(marker_rows))}, extra {sorted(set(marker_rows) - set(source.patches))}"
        )
    native_patches = {
        name: (source.patches[name][0], np.ascontiguousarray(rows[:, ::-1]))
        for name, rows in marker_rows.items()
    }
    hexmesh = opengrid.HexMesh(
        np.ascontiguousarray(points),
        np.ascontiguousarray(cells),
        [(name, json.dumps(kind, sort_keys=True), faces) for name, (kind, faces) in native_patches.items()],
    )
    audit = json.loads(hexmesh.quality_json("su2"))
    hexahedra = audit["hexahedra"]
    failed = [gate["gate"] for gate in audit["hard_gates"] if not gate["passed"]]
    quality = {
        **source_quality,
        "cells": len(cells),
        "points": len(points),
        "min_volume_m3": hexahedra["minimum_volume_m3"],
        "nonpositive": hexahedra["nonpositive_volume"],
        "nonpositive_jacobian": hexahedra["nonpositive_jacobian"],
        "distorted": hexahedra["su2_distorted"],
        "profile": audit["profile"],
        "verdict": audit["verdict"],
        "failed_gates": list(dict.fromkeys([*source_quality.get("failed_gates", []), *failed])),
        "opengrid": audit,
    }
    names = zone_markers(zone_number, max(2, zone_number))
    walls = [dict(wall) for wall in source_quality.get("walls", [])]
    for wall in walls:
        local = "blade" if wall.get("patch") in ("blade", "blade_tip", "blade_root") else wall.get("patch")
        marker = names.get(str(local), str(local))
        if marker in marker_rows:
            wall["max_face_angle_deg"] = _maximum_face_angle(points, marker_rows[marker])
    quality["walls"] = walls
    return hexmesh, points, cells, marker_rows, quality


def _write_tip_refinement_record(
    ldir: Path, record: dict[str, Any], *, cells: int, points: int
) -> dict[str, Any]:
    sealed = _seal_tip_refinement_record(record)
    record_path = ldir / "tip-refinement.json"
    dump_json(record_path, sealed)
    provenance = load_json(ldir / "provenance.json")
    provenance["cells"], provenance["points"] = int(cells), int(points)
    provenance["files"]["mesh.su2"] = _file_hash(ldir / "mesh.su2")
    provenance["files"][record_path.name] = _file_hash(record_path)
    dump_json(ldir / "provenance.json", provenance)
    return sealed


def apply_stage_tip_refinement(
    ldir: Path,
    zones: list[StageZone],
    infos: list[dict[str, Any]],
    markers: dict[str, list[int]],
    option: dict[str, Any],
) -> dict[str, Any]:
    """Apply one qualified fan after the ordinary stage write, then replace every derived stage artefact."""
    import opengrid

    zone_number = int(option["zone"])
    index = zone_number - 1
    source_path = ldir / "mesh.su2"
    candidate = ldir / ".mesh-tip-refined.su2"
    candidate.unlink(missing_ok=True)
    manifest = ldir / f"manifest_{index}.json"
    source_sha256 = _file_hash(source_path)
    source_manifest_sha256 = _file_hash(manifest)
    result = opengrid.refine_tip_mesh(
        source_path,
        manifest,
        candidate,
        zone=zone_number,
        split_fraction=option.get("split_fraction"),
    )
    base = {
        "schema_version": 1,
        "method": TIP_REFINEMENT_METHOD,
        "row": option["row"],
        "zone": zone_number,
        "changed": bool(result.changed),
        "reason": str(result.reason),
        "before_angles_deg": [float(value) for value in result.original_angles_deg],
        "after_angles_deg": [float(value) for value in result.refined_angles_deg],
        "added_points": int(result.added_points),
        "added_cells": int(result.added_cells),
        "minimum_jacobian_bound": (
            None if result.minimum_jacobian_bound is None else float(result.minimum_jacobian_bound)
        ),
        "split_fraction": None if result.split_fraction is None else float(result.split_fraction),
        "source_mesh_sha256": source_sha256,
        "row_manifest_sha256": source_manifest_sha256,
    }
    provenance = load_json(ldir / "provenance.json")
    if not result.changed:
        if candidate.exists() or Path(result.path).resolve() != source_path.resolve():
            raise ValueError("a refused tip refinement did not return the untouched source mesh")
        record = _write_tip_refinement_record(
            ldir,
            {**base, "mesh_sha256": source_sha256},
            cells=int(provenance["cells"]),
            points=int(provenance["points"]),
        )
        infos[index]["tip_refinement"] = record
        return record
    if Path(result.path).resolve() != candidate.resolve() or not candidate.is_file():
        raise ValueError("a changed tip refinement did not produce its requested candidate mesh")

    try:
        hexmesh, points, cells, marker_rows, quality = _refined_stage_zone(
            candidate, zone_number, zones[index], infos[index]["quality"]
        )
    except (OSError, KeyError, TypeError, ValueError):
        candidate.unlink(missing_ok=True)
        raise
    if len(points) - zones[index].point_count != int(result.added_points) or len(cells) - zones[index].cells != int(result.added_cells):
        candidate.unlink()
        raise ValueError("refined zone counts disagree with the tip-refinement result")
    failed = list(quality.get("failed_gates", []))
    if quality.get("nonpositive_jacobian"):
        failed.append("nonpositive_jacobian")
    before_wall = next(
        (wall.get("max_face_angle_deg") for wall in infos[index]["quality"].get("walls", []) if wall.get("patch") == "blade"),
        None,
    )
    after_wall = next(
        (wall.get("max_face_angle_deg") for wall in quality.get("walls", []) if wall.get("patch") == "blade"),
        None,
    )
    if before_wall is None or after_wall is None:
        candidate.unlink()
        raise ValueError("refined rotating row has no before/after blade-wall corner angle")
    candidate_sha256 = _file_hash(candidate)
    if quality.get("verdict") == "FAIL" or failed:
        candidate.unlink()
        reason = "refined zone fails OpenGrid's SU2 profile"
        if failed:
            reason += f": {', '.join(dict.fromkeys(failed))}"
        record = _write_tip_refinement_record(
            ldir,
            {
                **base,
                "changed": False,
                "reason": reason,
                "candidate_mesh_sha256": candidate_sha256,
                "mesh_sha256": source_sha256,
                "wall_max_face_angle_deg": {"before": before_wall, "after": after_wall},
                "quality": quality,
            },
            cells=int(provenance["cells"]),
            points=int(provenance["points"]),
        )
        infos[index]["tip_refinement"] = record
        return record

    candidate.replace(source_path)
    np.save(ldir / f"points_{index}.npy", points)
    for name, rows in marker_rows.items():
        markers[name] = np.unique(rows).tolist()
    source_semantic = infos[index].get("mesh_semantic_sha256")
    infos[index]["quality"] = quality
    infos[index]["source_mesh_semantic_sha256"] = source_semantic
    infos[index]["mesh_semantic_sha256"] = hexmesh.semantic_sha256
    zones[index].hexmesh = hexmesh
    zones[index].points = points
    zones[index].patches = {
        name: (zones[index].patches[name][0], np.ascontiguousarray(rows[:, ::-1]))
        for name, rows in marker_rows.items()
    }
    zones[index].cells = len(cells)
    zones[index].point_count = len(points)
    total_cells = int(provenance["cells"]) + int(result.added_cells)
    total_points = int(provenance["points"]) + int(result.added_points)
    record = _write_tip_refinement_record(
        ldir,
        {
            **base,
            "mesh_sha256": candidate_sha256,
            "mesh_semantic_sha256": infos[index]["mesh_semantic_sha256"],
            "wall_max_face_angle_deg": {"before": before_wall, "after": after_wall},
            "quality": quality,
        },
        cells=total_cells,
        points=total_points,
    )
    infos[index]["tip_refinement"] = record
    return record


# ---------------------------------------------------------------------------------------------------------------- config

MULTIGRID = {"levels": 0, "cycle": "V", "pre_smooth": None, "post_smooth": None, "correction_smooth": None,
             "damp_restriction": None, "damp_prolongation": None, "giles_coarse": "FROZEN_STATE"}


def multigrid_lines(s: dict[str, Any]) -> list[str]:
    """SU2's agglomeration multigrid from settings.multigrid (off, a level count or a mapping over MULTIGRID); none when off,
    so a configuration without it is the single-grid one byte for byte. Stock SU2 8.5.0 gives Giles markers no boundary flux
    on the coarse levels (an inflow face acts as a fixed-flux wall there: order 105's MGLEVEL 3 aborted at Rotor 37's inlet)
    and leaves periodic momentum unrotated on them, so multigrid always writes MG_GILES_COARSE_BC, a patch key: the case
    runs on PATCHED_IMAGE."""
    raw = s.get("multigrid")
    if not raw:
        return []
    if raw is True:
        raise ValueError("multigrid needs a level count or a mapping, not true")
    over = raw if isinstance(raw, dict) else {"levels": raw}
    unknown = set(over) - set(MULTIGRID)
    if unknown:
        raise ValueError(f"multigrid takes {sorted(MULTIGRID)}, not {sorted(unknown)}")
    mg = {**MULTIGRID, **over}
    levels, cycle, coarse = int(mg["levels"]), str(mg["cycle"]).upper(), str(mg["giles_coarse"]).upper()
    if not 1 <= levels <= 4 or cycle not in ("V", "W") or coarse not in ("FROZEN_STATE", "NONE"):
        raise ValueError(f"multigrid needs levels 1..4, cycle V or W and giles_coarse FROZEN_STATE or NONE, not {over}")
    lines = [f"MGLEVEL= {levels}", f"MGCYCLE= {cycle}_CYCLE"]
    for key, name in (("pre_smooth", "MG_PRE_SMOOTH"), ("post_smooth", "MG_POST_SMOOTH"), ("correction_smooth", "MG_CORRECTION_SMOOTH")):
        if mg[key] is not None:
            counts = [int(mg[key])] * (levels + 1) if isinstance(mg[key], int | float) else [int(x) for x in mg[key]]
            if len(counts) != levels + 1 or min(counts) < 0:
                raise ValueError(f"multigrid {key} needs {levels + 1} counts >= 0 (one per level), not {mg[key]}")
            lines.append(f"{name}= ( " + ", ".join(map(str, counts)) + " )")
    for key, name in (("damp_restriction", "MG_DAMP_RESTRICTION"), ("damp_prolongation", "MG_DAMP_PROLONGATION")):
        if mg[key] is not None:
            if not 0.0 < float(mg[key]) <= 1.0:
                raise ValueError(f"multigrid {key} must lie in (0, 1], not {mg[key]}")
            lines.append(f"{name}= {float(mg[key]):.6g}")
    return [*lines, f"MG_GILES_COARSE_BC= {coarse}"]


def moving_wall_rothalpy_energy(s: dict[str, Any], *, rotating: bool) -> bool:
    """Whether rotating adiabatic heat-flux walls use SU2 patch 0010's rothalpy energy BC.

    Defaults to True on rotating passages (`rotor`, `stage`) and False on stationary cascades
    so cascade configurations stay free of patch-only keys unless explicitly opted in.
    """
    raw = s.get("moving_wall_rothalpy_energy")
    if raw is None:
        return rotating
    if not isinstance(raw, bool):
        raise TypeError(f"moving_wall_rothalpy_energy must be a boolean, not {raw!r}")
    return raw


def patched(cfg: str) -> bool:
    """Whether a configuration needs PATCHSET's SU2: it writes a key stock 8.5.0 refuses."""
    return any(re.search(r"^" + key + r"\s*=", cfg, re.MULTILINE) for key in PATCH_KEYS)


def solver_image(s: dict[str, Any], remote: bool, needs_patch: bool) -> str:
    """The image a passage's solves run on. OpenCAD has one maintained patch
    set on both architectures; an explicit image that lacks it cannot run a
    configuration containing a patch-only key."""
    image = str(s.get("image") or (REMOTE_IMAGE if remote else IMAGE))
    if needs_patch and patchset_of(image) is None:
        raise ValueError(f"configuration writes a patch-only key ({', '.join(PATCH_KEYS)}), which requires the OpenCAD SU2 patch set")
    return image


def patchset_of(image: str) -> dict[str, Any] | None:
    """PATCHSET when an image is the solver image or its managed worker."""
    name = image.split("@", 1)[0]
    repo = name.rsplit(":", 1)[0] if ":" in name.rsplit("/", 1)[-1] else name
    maintained = {IMAGE, REMOTE_IMAGE.split("@", 1)[0]}
    return PATCHSET if name in maintained or repo.endswith("/cfd-worker-su2") else None


def cascade_surface_interval(settings: dict[str, Any], passage: str) -> int | None:
    """A positive native update interval for numbered, full stationary cascade surfaces."""
    if "cascade_surface_interval" not in settings:
        return None
    interval = settings["cascade_surface_interval"]
    if passage != "cascade" or type(interval) is not int or not 1 <= interval <= 2**64 - 1:
        raise ValueError("cascade_surface_interval requires a positive unsigned integer on a stationary cascade")
    return interval


def giles_mass_flow_target(case: dict[str, Any], sim: Any, rows: list[dict[str, Any]]) -> float | None:
    """Stock SU2 8.5 Giles MASS_FLOW_OUTLET's Var1, in the outlet marker's passage kg/s.

    COptionGiles parses nine fields per marker as marker, kind, Var1, Var2, three direction values, average relaxation and
    Fourier relaxation. CEulerSolver::BC_Giles reads MASS_FLOW_OUTLET Var1 as the target and Var2 as the pressure-update
    gain (SU2 v8.5.0 commit 12eb826f049ef7f67df974dfcb44cf36ee07c0f8). The requested machine flow is the first-row
    inlet/orifice flow; an injected hub leak therefore has to be added before converting to the outlet row's passage.
    """
    treatment = su2_boundary.from_settings(sim.settings)
    if treatment.kind != "giles-mass-flow":
        return None
    kind = str(sim.settings.get("passage", "cascade"))
    if kind not in ("rotor", "stage") or not rows:
        raise ValueError("giles_mass_flow_outlet is supported only for rotor or stage target-flow diagnostics")
    if case.get("p_out") is not None or case.get("p_fixed") is not None:
        raise ValueError("giles_mass_flow_outlet requires a target-flow case, not a fixed outlet pressure")
    counts = [int(row["blade_count"]) for row in rows]
    if any(count <= 0 for count in counts):
        raise ValueError("giles_mass_flow_outlet requires positive blade counts for every row")
    requested = case.get("mdot")
    if requested is None:
        passage = case.get("mdot_passage")
        requested = None if passage is None else float(passage) * counts[0]
    requested = float(requested) if requested is not None else float("nan")
    leak = hub_leakage(sim)
    if leak and not 1 <= int(leak["row"]) <= len(rows):
        raise ValueError(f"giles_mass_flow_outlet hub leakage row {leak['row']} is outside the {len(rows)} blade rows")
    outlet_whole = requested + (float(leak["mass_flow_kgs"]) if leak else 0.0)
    target = outlet_whole / counts[-1]
    if not math.isfinite(target) or target <= 0.0:
        raise ValueError("giles_mass_flow_outlet requires a finite positive whole-annulus target flow")
    return target


def config(case: dict[str, Any], meta: dict[str, Any], sim: Any, gs: dict[str, float], *, warm: bool, rotor: dict[str, Any] | None,
           level: float = 1.0, outlet_rows: list[dict[str, Any]] | None = None) -> str:
    s = sim.settings
    surface_interval = cascade_surface_interval(s, str(s.get("passage", "cascade")) if rotor is None else "rotor")
    surface_stop = s.get("cascade_surface_convergence", False)
    if not isinstance(surface_stop, bool) or (surface_stop and rotor is not None):
        raise ValueError("cascade_surface_convergence requires a boolean on a stationary cascade")
    n_it = math.ceil(int(s.get("iterations", 8000)) / min(level, 1.0))
    ramp = int(s.get("ramp_iterations", 1000)) if rotor is not None and not warm else 0
    start_it = max(int(s.get("min_iterations", 1500)), ramp + int(s.get("cauchy_window", 1000)))
    p0, t0 = float(case["p0"]), float(case["t0"])
    p_init = float(case["p_out"]) if case["p_out"] is not None else p0 * 0.9
    tu = float(case["tu"]) / 100.0
    a = math.radians(float(case["angle"]))
    turb = str(s.get("turbulence_model", "SST")).upper()
    if turb not in ("SST", "SA"):
        raise ValueError(f"turbulence_model must be SST or SA, not {turb}")
    trans = str(s.get("transition_model", "none")).upper()
    if trans not in ("NONE", "LM") or (trans == "LM" and turb != "SST"):
        raise ValueError(f"transition_model must be none, or LM on the SST model (not {trans} on {turb})")
    sst_names = {
        "V2003M": "V2003m", "V1994M": "V1994m", "VORTICITY": "VORTICITY", "KATO-LAUNDER": "KATO-LAUNDER",
        "SUSTAINING": "SUSTAINING", "COMPRESSIBILITY-WILCOX": "COMPRESSIBILITY-WILCOX",
        "COMPRESSIBILITY-SARKAR": "COMPRESSIBILITY-SARKAR", "DIMENSIONLESS_LIMIT": "DIMENSIONLESS_LIMIT", "UQ": "UQ",
    }
    sst_raw = _names(s.get("sst_options", []))
    if any(x.upper() not in sst_names for x in sst_raw) or (sst_raw and turb != "SST"):
        raise ValueError(f"sst_options need supported SU2 SST keywords on the SST model, not {sst_raw} on {turb}")
    sst_options = [sst_names[x.upper()] for x in sst_raw]
    effective_sa_options = sa_options(s, turb)
    uq_lines = []
    if "UQ" in sst_options:
        component = int(s.get("uq_component", 1))
        urlx, delta = float(s.get("uq_urlx", 0.1)), float(s.get("uq_delta_b", 1.0))
        if component not in (1, 2, 3) or not 0 <= urlx <= 1 or not 0 <= delta <= 1:
            raise ValueError("EQUiPS needs uq_component 1..3 and uq_urlx/uq_delta_b in [0,1]")
        uq_lines = ["USING_UQ= YES", f"UQ_COMPONENT= {component}",
                    f"UQ_PERMUTE= {'YES' if bool(s.get('uq_permute', False)) else 'NO'}",
                    f"UQ_URLX= {urlx:.6g}", f"UQ_DELTA_B= {delta:.6g}"]
    # Green-Gauss for blade rows was chosen on the deleted H-grid rotor passage, whose leading edge, where the periodic lines
    # met the blade, gave weighted least squares a degenerate stencil: its wall nodes there drifted to near-zero temperature
    # and any restart diverged
    grad = str(s.get("gradient", "GREEN_GAUSS" if rotor is not None else "WEIGHTED_LEAST_SQUARES")).upper()
    if grad not in ("GREEN_GAUSS", "WEIGHTED_LEAST_SQUARES"):
        raise ValueError(f"gradient must be GREEN_GAUSS or WEIGHTED_LEAST_SQUARES, not {grad}")
    entropy_fix = float(s.get("entropy_fix", 0.2 if rotor is not None else 0.05))
    # on a rotor's O-H ring Venkatakrishnan lets the leading-edge stagnation wall nodes over the outer span cool to a few
    # kelvin at the end of the rotation ramp and the run diverges; the edge-based Van Albada limiter converges there
    limiter = str(s.get("limiter", "VAN_ALBADA_EDGE")).upper()
    if limiter not in ("VENKATAKRISHNAN", "VAN_ALBADA_EDGE", "BARTH_JESPERSEN"):
        raise ValueError(f"limiter must be VENKATAKRISHNAN, VAN_ALBADA_EDGE or BARTH_JESPERSEN, not {limiter}")
    outlet_treatment = su2_boundary.from_settings(s)
    if outlet_treatment.role != "prediction" and outlet_treatment.kind != "giles-mass-flow":
        raise ValueError("measured outlet profiles are isolated in the diagnostics cache and cannot run through the prediction adapter")
    mass_flow_target = giles_mass_flow_target(
        case, sim, outlet_rows if outlet_rows is not None else ([rotor] if rotor is not None else [])
    )
    spatial_fourier = outlet_treatment.kind == "giles-fourier"
    giles_average, giles_fourier = outlet_treatment.average_relaxation, outlet_treatment.fourier_relaxation
    moving_wall_rothalpy = moving_wall_rothalpy_energy(s, rotating=rotor is not None)
    lines = [
        "SOLVER= RANS", f"KIND_TURB_MODEL= {turb}", "MATH_PROBLEM= DIRECT",
        *([f"SST_OPTIONS= {', '.join(sst_options)}"] if sst_options else []),
        *([f"SA_OPTIONS= {', '.join(effective_sa_options)}"] if effective_sa_options else []),
        *uq_lines,
        *(["KIND_TRANS_MODEL= LM", "LM_OPTIONS= ( MENTER_LANGTRY )"] if trans == "LM" else []),
        f"RESTART_SOL= {'YES' if warm else 'NO'}",
        "MACH_NUMBER= 0.1", "AOA= 0.0", f"FREESTREAM_PRESSURE= {p_init:.9g}", f"FREESTREAM_TEMPERATURE= {t0:.9g}",
        "FREESTREAM_OPTION= TEMPERATURE_FS", f"FREESTREAM_TURBULENCEINTENSITY= {tu:.6g}",
        f"FREESTREAM_TURB2LAMVISCRATIO= {float(s.get('viscosity_ratio', 10.0)):.6g}", "INIT_OPTION= TD_CONDITIONS",
        "REF_DIMENSIONALIZATION= DIMENSIONAL", "FLUID_MODEL= IDEAL_GAS", f"GAMMA_VALUE= {gs['gamma']:.9g}", f"GAS_CONSTANT= {gs['R']:.9g}",
        "VISCOSITY_MODEL= SUTHERLAND", f"MU_REF= {gs['mu_ref']:.9g}", f"MU_T_REF= {gs['t_ref']:.9g}", f"SUTHERLAND_CONSTANT= {gs['sutherland']:.9g}",
        "CONDUCTIVITY_MODEL= CONSTANT_PRANDTL", f"PRANDTL_LAM= {gs['prandtl']:.6g}", "PRANDTL_TURB= 0.9",
    ]
    walls = ["blade"] + (["hub", "hub_static", "shroud"] if rotor is not None else [])
    walls = [w for w in walls if w in meta["markers"]]
    if str(s.get("passage", "cascade")) == "stage":
        # stage_config replaces this placeholder after it has the suffixed wall roster.
        wall_temperature = case.get("t_wall")
        if wall_temperature is not None:
            wall_temperature = _kelvin(wall_temperature, str(s.get("wall_temperature_key", "wallTemperatureK")))
            lines.append("MARKER_ISOTHERMAL= ( " + ", ".join(f"{w}, {wall_temperature:.9g}" for w in walls) + " )")
        else:
            lines.append("MARKER_HEATFLUX= ( " + ", ".join(f"{w}, 0.0" for w in walls) + " )")
    else:
        lines.extend(thermal_wall_lines(case, s, walls))
    if rotor is not None:
        pitch = 360.0 / rotor["blade_count"]
        o = rotor["origin"] * MM
        ax = rotor["axis"]
        rot = pitch * ax
        lines.append(f"MARKER_PERIODIC= ( periodic1, periodic2, {o[0]:.9g}, {o[1]:.9g}, {o[2]:.9g}, {rot[0]:.12g}, {rot[1]:.12g}, {rot[2]:.12g}, 0.0, 0.0, 0.0 )")
        omega = float(case["rpm"]) * 2 * math.pi / 60.0
        w = omega * ax
        lines += ["GRID_MOVEMENT= ROTATING_FRAME", f"MOTION_ORIGIN= {o[0]:.9g} {o[1]:.9g} {o[2]:.9g}",
                  f"ROTATION_RATE= {w[0]:.9g} {w[1]:.9g} {w[2]:.9g}", "MACH_MOTION= 0.35"]
        still = [m for m in ("shroud", "hub_static") if m in meta["markers"]]
        if still:
            lines.append("MARKER_SHROUD= ( " + ", ".join(still) + " )")
        if not warm:
            lines += ["RAMP_MOTION_FRAME= YES", f"RAMP_MOTION_FRAME_COEFF= (0.0, 20.0, {int(s.get('ramp_iterations', 1000))})"]
    else:
        t = [0.0, 0.0, 0.0]
        t[AXES[str(s.get("pitch_axis", "y"))]] = float(meta["pitch_mm"]) * MM
        lines.append(f"MARKER_PERIODIC= ( periodic1, periodic2, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, {t[0]:.12g}, {t[1]:.12g}, {t[2]:.12g} )")
    convergence_fields = ["MassFlowOut_1"]
    history_fields = ["ITER", "RMS_RES", "TURBO_PERF"]
    if surface_stop:
        # SU2 evaluates Cauchy changes on globally reduced coefficients. Its
        # turbo station columns are master-only reports of type DEFAULT.
        lines.append("MARKER_ANALYZE= ( outlet )")
        convergence_fields = ["SURFACE_MASSFLOW", "FORCE_X", "FORCE_Y"]
        if case["t_wall"] is not None:
            convergence_fields.append("TOTAL_HEATFLUX")
        history_fields.extend([*convergence_fields, "CAUCHY"])
    out_kind = (
        f"MASS_FLOW_OUTLET, {mass_flow_target:.9g}, {outlet_treatment.mass_flow_gain:.9g}"
        if mass_flow_target is not None
        else f"STATIC_PRESSURE_1D, {outlet_pressure(case, sim):.9g}, 0.0"
    )
    lines += [
        (f"MARKER_GILES= ( inlet, TOTAL_CONDITIONS_PT, {p0:.9g}, {t0:.9g}, {math.cos(a):.9g}, {math.sin(a):.9g}, 0.0, "
         f"{giles_average:.6g}, {giles_fourier:.6g}, outlet, {out_kind}, 0.0, 0.0, 0.0, "
         f"{giles_average:.6g}, {giles_fourier:.6g} )"),
        "MARKER_TURBOMACHINERY= ( inlet, outlet )", "TURBOMACHINERY_KIND= AXIAL",
        f"TURBO_PERF_KIND= {'COMPRESSOR' if str(s.get('machine', 'compressor' if rotor is not None else 'turbine')) == 'compressor' else 'TURBINE'}",
        f"SPATIAL_FOURIER= {'YES' if spatial_fourier else 'NO'}", "NUM_SPANWISE_SECTIONS= 1",
        "AVERAGE_PROCESS_KIND= MIXEDOUT", "PERFORMANCE_AVERAGE_PROCESS_KIND= MIXEDOUT",
        "MIXEDOUT_COEFF= (1.0, 1.0E-05, 15)", "MARKER_PLOTTING= ( blade, inlet, outlet )", "MARKER_MONITORING= ( blade )",
        f"NUM_METHOD_GRAD= {grad}", f"CFL_NUMBER= {float(s.get('cfl', 10.0)):.6g}", "CFL_ADAPT= YES",
        f"CFL_ADAPT_PARAM= ( 0.5, 1.1, {float(s.get('cfl_min', float(s.get('cfl', 10.0)) / 4)):.6g}, {float(s.get('cfl_max', 20.0)):.6g}"
        + (f", {float(s['cfl_linear_tol']):.6g} )" if s.get("cfl_linear_tol") is not None else " )"),
        "LINEAR_SOLVER= FGMRES", "LINEAR_SOLVER_PREC= ILU",
        "LINEAR_SOLVER_ERROR= " + ("1E-4" if s.get("linear_solver_error") is None else f"{float(s['linear_solver_error']):.6g}"),
        f"LINEAR_SOLVER_ITER= {int(s.get('linear_solver_iter', 10))}",
        *multigrid_lines(s),
        "CONV_NUM_METHOD_FLOW= ROE", "MUSCL_FLOW= YES", f"SLOPE_LIMITER_FLOW= {limiter}", "VENKAT_LIMITER_COEFF= 0.05",
        f"LIMITER_ITER= {math.ceil(int(s.get('limiter_freeze', 999999)) / min(level, 1.0))}",
        f"ENTROPY_FIX_COEFF= {entropy_fix:.6g}",
        *(["MOVING_WALL_ROTHALPY_ENERGY= YES"] if moving_wall_rothalpy else []),
        "TIME_DISCRE_FLOW= EULER_IMPLICIT", "CONV_NUM_METHOD_TURB= SCALAR_UPWIND", "MUSCL_TURB= NO",
        "TIME_DISCRE_TURB= EULER_IMPLICIT", "CFL_REDUCTION_TURB= 1.0",
        f"ITER= {n_it}", f"CONV_FIELD= ( {', '.join(convergence_fields)} )", f"CONV_CAUCHY_ELEMS= {int(s.get('cauchy_window', 1000))}",
        f"CONV_CAUCHY_EPS= {float(s.get('cauchy_eps', 2e-7)):.3g}", f"CONV_STARTITER= {start_it}",
        "MESH_FILENAME= ../mesh.su2", "MESH_FORMAT= SU2", "TABULAR_FORMAT= CSV", "CONV_FILENAME= history",
        "RESTART_FILENAME= restart.dat", "SOLUTION_FILENAME= initial.dat", "SURFACE_FILENAME= surface_flow", "VOLUME_FILENAME= flow",
        "OUTPUT_FILES= ( RESTART, SURFACE_TECPLOT_ASCII )", "VOLUME_OUTPUT= ( COORDINATES, SOLUTION, PRIMITIVE )",
        f"HISTORY_OUTPUT= ( {', '.join(history_fields)} )",
        f"OUTPUT_WRT_FREQ= ( {n_it}, {surface_interval} )" if surface_interval else f"OUTPUT_WRT_FREQ= {n_it}",
        *(["WRT_SURFACE_OVERWRITE= NO"] if surface_interval else []),
        "SCREEN_OUTPUT= ( INNER_ITER, RMS_DENSITY, RMS_ENERGY, MassFlowOut_1, TotPressureOut_1 )", "SCREEN_WRT_FREQ_INNER= 50",
    ]
    if rotor is not None and meta.get("leak"):
        lines = _with_leak(lines, leak_state(case, meta["leak"], sim, gs, rotor), "hub_leak")
    planes = [float(value) for value in meta.get("interior_station_planes_mm") or []]
    ids = [str(value) for value in meta.get("interior_station_ids") or []]
    if planes:
        lines.append("% INTERIOR_STATIONS= " + json.dumps({"planes_mm": planes, "ids": ids}, separators=(",", ":")))
        operator = rotor_measurement_operator(planes)
        if operator is not None:
            lines.append(f"% MEASUREMENT_OPERATOR= {operator.id}@{operator.version} {operator.hash}")
    source = observable_station_source(str(s.get("passage", "cascade")), s, planes)
    if source == "interior":
        lines.append("% OBSERVABLE_STATION_SOURCE= interior native-conservative-exact-plane/1")
    return "\n".join(lines) + "\n"


def leak_state(case: dict[str, Any], lm: dict[str, Any], sim: Any, gs: dict[str, float], row: dict[str, Any]) -> dict[str, Any]:
    """The hub leak's state at each node of its strip (lm, the mesh's leak record): radially out of the hub at the row's
    passage share of the leak flow integrated on the native inward dual areas at the leak density, each node
    over its injecting fraction, plus the swirl's share of the disk's speed. Nodes that inject nothing (on a wall, or past the
    nominal area) get no speed. Turbulence as SU2's free stream (SA) or the inlet's intensity (SST)."""
    hl = hub_leakage(sim)
    rho = hl["density_kgm3"] or float(case["p0"]) / (gs["R"] * float(case["t0"]))
    X = np.asarray(lm["xyz"], float)
    o, ax = np.asarray(row["origin"], float) * MM, np.asarray(row["axis"], float)
    d = X - o
    radial = d - np.outer(d @ ax, ax)
    r = np.linalg.norm(radial, axis=1)
    er = radial / r[:, None]
    et = np.cross(ax, er)
    omega = float(case["rpm"]) * 2 * math.pi / 60.0
    fraction = np.asarray(lm["fraction"], float)
    free = fraction > 0
    angle = math.radians(hl["radial_angle_deg"])
    axial_ratio = 1.0 / math.tan(angle) if angle < math.pi / 2 else 0.0
    injection = fraction[:, None] * (er + axial_ratio * ax)
    swirl = (hl["swirl"] * omega * r)[:, None] * et
    normals = np.asarray(lm["dual_normals_m2"], float)
    projected = float(np.einsum("ij,ij->", injection, normals))
    swirl_flux = float(np.einsum("ij,ij->", swirl[free], normals[free]))
    if projected <= 0.0:
        raise ValueError("hub-leak profile has no positive injecting area")
    vr = (hl["mass_flow_kgs"] / int(row["blade_count"]) / rho - swirl_flux) / projected
    if vr <= 0.0:
        raise ValueError("prescribed swirl exceeds the requested positive hub-leak flow")
    va = vr * axial_ratio
    v = vr * injection + swirl
    speed = np.linalg.norm(v, axis=1)
    t0 = float(case["t0"])
    mu = gs["mu_ref"] * (t0 / gs["t_ref"]) ** 1.5 * (gs["t_ref"] + gs["sutherland"]) / (t0 + gs["sutherland"])
    if str(sim.settings.get("turbulence_model", "SST")).upper() == "SA":
        turb = np.full((len(X), 1), 3.0 * mu / rho)
    else:
        k = 1.5 * (float(case["tu"]) / 100.0 * speed) ** 2
        turb = np.column_stack([k, rho * k / (float(sim.settings.get("viscosity_ratio", 10.0)) * mu)])
    mean = v[free].mean(axis=0)
    return {"xyz": X, "rho": rho, "speed": np.where(free, speed, 0.0), "dir": np.divide(v, speed[:, None], out=er.copy(), where=speed[:, None] > 0), "turb": turb,
            "mean_speed": float(speed[free].mean()), "mean_dir": mean / np.linalg.norm(mean), "vr": vr, "va": va,
            "kgs": hl["mass_flow_kgs"] / int(row["blade_count"])}


def leak_profile(state: dict[str, Any], marker: str) -> str:
    """SU2's inlet profile file for the leak strip: coordinates, density, speed, direction, turbulence per node."""
    rows = np.column_stack([state["xyz"], np.full(len(state["xyz"]), state["rho"]), state["speed"], state["dir"], state["turb"]])
    body = "\n".join(" ".join(f"{x:.12e}" for x in r) for r in rows)
    return f"NMARK= 1\nMARKER_TAG= {marker}\nNROW= {len(rows)}\nNCOL= {rows.shape[1]}\n{body}\n"


def _with_leak(lines: list[str], state: dict[str, Any], marker: str) -> list[str]:
    d = state["mean_dir"]
    out = [ln.replace("HISTORY_OUTPUT= ( ITER, RMS_RES, TURBO_PERF )", "HISTORY_OUTPUT= ( ITER, RMS_RES, TURBO_PERF, FLOW_COEFF )")
           for ln in lines]
    return out + ["INLET_TYPE= MASS_FLOW", "SPECIFIED_INLET_PROFILE= YES", f"INLET_FILENAME= {LEAK_PROFILE}",
                  f"MARKER_INLET= ( {marker}, {state['rho']:.9g}, {state['mean_speed']:.9g}, {d[0]:.9g}, {d[1]:.9g}, {d[2]:.9g} )",
                  f"MARKER_ANALYZE= ( {marker} )", "MARKER_ANALYZE_AVERAGE= MASSFLUX"]


def stage_interfaces(rgs: list[dict[str, Any]], s: dict[str, Any]) -> list[float]:
    """Axial positions (mm) of the mixing planes between consecutive rows: settings.interfaces_mm, or the middle of each
    axial gap between one row's trailing edge and the next row's leading edge."""
    if s.get("interfaces_mm"):
        return [float(z) for z in s["interfaces_mm"]]
    out = []
    for k, (a, b) in enumerate(itertools.pairwise(rgs)):
        te = max(float(sec[:, 0].max()) for sec in a["sections"])
        le = min(float(sec[:, 0].min()) for sec in b["sections"])
        if le <= te:
            raise ValueError(f"rows {k + 1} and {k + 2} overlap axially (trailing edge {te:.2f} mm, next leading edge {le:.2f} mm)")
        out.append(0.5 * (te + le))
    return out


def stage_station_planes(default_inlet: float, default_outlet: float, rows: list[str], settings: dict[str, Any]) -> tuple[list[float], list[str]]:
    """Explicit compressor stations for a multi-row map, excluding upstream rig hardware from the passage reduction."""
    raw = settings.get("station_planes_mm")
    planes = [default_inlet, *([float(x) for x in settings.get("interfaces_mm", [])]), default_outlet] if raw is None else [float(x) for x in raw]
    if raw is None and len(planes) != len(rows) + 1:
        planes = [default_inlet] + [float("nan")] * (len(rows) - 1) + [default_outlet]
    if len(planes) != len(rows) + 1:
        raise ValueError(f"station_planes_mm needs {len(rows) + 1} values for {len(rows)} rows")
    if any(not math.isfinite(x) for x in planes):
        raise ValueError("station_planes_mm is required when interfaces_mm does not define every inter-row station")
    if any(b <= a for a, b in itertools.pairwise(planes)):
        raise ValueError("station_planes_mm must be strictly increasing in the flow direction")
    tol = float(settings.get("station_boundary_tolerance_mm", 0.05))
    if planes[0] < default_inlet - tol or planes[-1] > default_outlet + tol:
        raise ValueError(
            f"station planes {planes[0]:.6g}..{planes[-1]:.6g} lie outside the fluid boundaries "
            f"{default_inlet:.6g}..{default_outlet:.6g} mm"
        )
    ids = list(settings.get("station_ids") or ["inlet", *[f"row{k + 1}_exit" for k in range(len(rows) - 1)], "outlet"])
    if len(ids) != len(planes) or len(set(ids)) != len(ids):
        raise ValueError("station_ids must be unique and match station_planes_mm")
    return planes, [str(x) for x in ids]


def rotor_interior_stations(
    boundary_inlet: float, boundary_outlet: float, settings: dict[str, Any]
) -> tuple[list[float], list[str]]:
    """Ordered named sampling planes strictly inside a single rotor's physical passage boundaries."""

    raw_planes = settings.get("interior_station_planes_mm")
    raw_ids = settings.get("interior_station_ids")
    if raw_planes is None and raw_ids is None:
        return [], []
    if raw_planes is None or raw_ids is None:
        raise ValueError("interior_station_planes_mm and interior_station_ids must be specified together")
    if isinstance(raw_planes, (str, bytes)) or not isinstance(raw_planes, (list, tuple)):
        raise TypeError("interior_station_planes_mm must be an ordered list")
    if isinstance(raw_ids, str):
        raw_ids = _names(raw_ids)
    if not isinstance(raw_ids, (list, tuple)):
        raise TypeError("interior_station_ids must be an ordered list")
    if any(not isinstance(value, str) for value in raw_ids):
        raise ValueError("interior_station_ids must contain names")
    try:
        planes = [float(value) for value in raw_planes]
    except (TypeError, ValueError, OverflowError):
        raise ValueError("interior_station_planes_mm must contain finite numbers") from None
    ids = [str(value).strip() for value in raw_ids]
    if not planes or len(planes) != len(ids):
        raise ValueError("interior_station_ids must match interior_station_planes_mm")
    if any(not math.isfinite(value) for value in planes):
        raise ValueError("interior_station_planes_mm must contain finite numbers")
    if len(set(planes)) != len(planes):
        raise ValueError("interior_station_planes_mm must not contain duplicate planes")
    if any(b <= a for a, b in itertools.pairwise(planes)):
        raise ValueError("interior_station_planes_mm must be strictly increasing in the flow direction")
    if any(not name for name in ids) or len(set(ids)) != len(ids):
        raise ValueError("interior_station_ids must be nonempty and unique")
    if any(not boundary_inlet < value < boundary_outlet for value in planes):
        raise ValueError(
            f"interior station planes must lie strictly inside the passage boundaries "
            f"{boundary_inlet:.6g}..{boundary_outlet:.6g} mm"
        )
    return planes, ids


def observable_station_source(
    kind: str,
    settings: dict[str, Any],
    interior_planes_mm: list[float],
) -> str:
    """Select physical boundaries by default, or fail closed onto exactly two conservative rotor stations."""

    raw = settings.get("observable_station_source")
    if raw is None:
        return "boundary"
    if not isinstance(raw, str) or raw.lower() not in ("boundary", "interior"):
        raise ValueError("observable_station_source must be boundary or interior")
    source = raw.lower()
    if source == "interior":
        if kind != "rotor":
            raise ValueError("observable_station_source=interior is supported only for a single rotor")
        if len(interior_planes_mm) != 2:
            raise ValueError("observable_station_source=interior requires exactly two configured interior station planes")
    return source


def observable_station_identity(source: str) -> dict[str, str]:
    """Opt-in reduction identity; the absent/default boundary method remains byte-identical."""

    return (
        {"observable_station_source": "interior", "observable_station_reduction": "native-conservative-exact-plane/1"}
        if source == "interior"
        else {}
    )


def stage_row_clearances(rows: list[str], settings: dict[str, Any]) -> list[float | None]:
    raw = settings.get("row_clearances_mm")
    if raw is None:
        return [None] * len(rows)
    if isinstance(raw, dict):
        unknown = set(raw) - set(rows)
        if unknown or set(raw) != set(rows):
            raise ValueError(f"row_clearances_mm mapping must name exactly {rows}, not {sorted(raw)}")
        values = [float(raw[row]) for row in rows]
    else:
        values = [float(x) for x in raw]
        if len(values) != len(rows):
            raise ValueError(f"row_clearances_mm needs {len(rows)} values")
    if any(x < 0 for x in values):
        raise ValueError("row_clearances_mm values must be nonnegative")
    return values


def zone_markers(k: int, n: int) -> dict[str, str]:
    """Marker names of zone k (1-based) of n: the stage keeps `inlet` and `outlet`, a mixing plane joins mixout<k> to mixin<k+1>;
    `shroud_static` is a stationary casing piece beside a rotating one (OpenGrid's casing split)."""
    names = {m: f"{m}{k}" for m in ("blade", "hub", "hub_static", "hub_leak", "shroud", "shroud_static")}
    names.update(periodic1=f"periodic1_{k}", periodic2=f"periodic2_{k}", inlet="inlet" if k == 1 else f"mixin{k}",
                 outlet="outlet" if k == n else f"mixout{k}")
    return names


def mixing_plane_relaxation(sim: Any, *, start: bool = False) -> tuple[float, float]:
    """The mixing planes' relaxation (faces, endwalls): the target the final settle runs at (mixing_plane_relax,
    mixing_plane_endwall_relax), or the start the start-up and the back-pressure search run at (mixing_plane_start_relax,
    mixing_plane_start_endwall_relax). A cold second-order step on OpenGrid's Stage 35 level 0.64 diverged at relaxation 1.0
    and passed at 0.3 (orders 082, 091)."""
    s = sim.settings
    prefix = "mixing_plane_start_" if start else "mixing_plane_"
    relax, endwall_relax = float(s.get(prefix + "relax", 0.3)), float(s.get(prefix + "endwall_relax", 0.05))
    if not (0.0 < relax <= 1.0 and 0.0 < endwall_relax <= 1.0):
        raise ValueError(f"{prefix}relax and {prefix}endwall_relax must lie in (0, 1], not {relax}, {endwall_relax}")
    return relax, endwall_relax


def stage_config(case: dict[str, Any], meta: dict[str, Any], sim: Any, gs: dict[str, float], *, warm: bool,
                 rows: list[dict[str, Any]], level: float = 1.0, start: bool = False) -> tuple[str, dict[str, str]]:
    """The multizone configuration of a multi-row passage: the master file and one file per zone (its frame motion), the
    zones joined by mixing planes (circumferentially averaged, spanwise resolved) at their target relaxation, or with start at
    their start relaxation."""
    single = config(case, {**meta, "markers": []}, sim, gs, warm=warm, rotor=rows[0], level=level, outlet_rows=rows)
    drop = r"(MARKER_|GRID_MOVEMENT|MOTION_ORIGIN|ROTATION_RATE|MACH_MOTION|RAMP_MOTION|TURBOMACHINERY_KIND|TURBO_PERF_KIND|ITER=|CONV_FIELD|CONV_CAUCHY|SCREEN_OUTPUT|SCREEN_WRT)"
    lines = [ln for ln in single.splitlines() if not re.match(drop, ln)]
    if not moving_wall_rothalpy_energy(sim.settings, rotating=any(r.get("rotates") for r in rows)):
        lines = [ln for ln in lines if not ln.startswith("MOVING_WALL_ROTHALPY_ENERGY=")]
    s, n = sim.settings, len(rows)
    zones = [zone_markers(k + 1, n) for k in range(n)]
    present = set(meta["markers"])
    walls = [z[w] for z in zones for w in ("blade", "hub", "hub_static", "shroud", "shroud_static") if z[w] in present]
    lines.extend(thermal_wall_lines(case, s, walls, stage=True))
    periodic = []
    for z, row in zip(zones, rows):
        o, rot = row["origin"] * MM, 360.0 / row["blade_count"] * row["axis"]
        periodic.append(f"{z['periodic1']}, {z['periodic2']}, {o[0]:.9g}, {o[1]:.9g}, {o[2]:.9g}, {rot[0]:.12g}, {rot[1]:.12g}, "
                        f"{rot[2]:.12g}, 0.0, 0.0, 0.0")
    lines.append("MARKER_PERIODIC= ( " + ", ".join(periodic) + " )")
    still = [z[m] for z, row in zip(zones, rows) if row["rotates"] for m in ("shroud", "shroud_static", "hub_static") if z[m] in present]
    if still:
        lines.append("MARKER_SHROUD= ( " + ", ".join(still) + " )")
    p0, t0, a = float(case["p0"]), float(case["t0"]), math.radians(float(case["angle"]))
    # The Giles mixing BCs settle with a standing characteristic jump of about mean(node jump) / relaxation between the donor's
    # and the target's mixed-out states, so the interface's flux defect falls as the relaxation rises.
    mixing_plane_relaxation(sim, start=not start)  # a bad setting fails every file, not only the one that carries it
    relax, endwall_relax = mixing_plane_relaxation(sim, start=start)
    endwall_span = float(s.get("mixing_plane_endwall_span", 0.05))
    if not 0.0 < endwall_span < 0.5:  # BC_Giles divides by it
        raise ValueError(f"mixing_plane_endwall_span must lie in (0, 0.5), not {endwall_span}")
    mixing_kind = str(s.get("mixing_plane_kind", "LINEAR_INTERPOLATION")).upper()
    if mixing_kind not in ("LINEAR_INTERPOLATION", "NEAREST_SPAN", "MATCHING"):
        raise ValueError(f"mixing_plane_kind must be LINEAR_INTERPOLATION, NEAREST_SPAN or MATCHING, not {mixing_kind}")
    giles = [f"inlet, TOTAL_CONDITIONS_PT, {p0:.9g}, {t0:.9g}, {math.cos(a):.9g}, {math.sin(a):.9g}, 0.0, 1.0, 0.0"]
    for z_a, z_b in itertools.pairwise(zones):
        giles += [f"{z_a['outlet']}, MIXING_OUT, 0.0, 0.0, 0.0, 0.0, 0.0, {relax:.6g}, 0.0",
                  f"{z_b['inlet']}, MIXING_IN, 0.0, 0.0, 0.0, 0.0, 0.0, {relax:.6g}, 0.0"]
    outlet_treatment = su2_boundary.from_settings(s)
    mass_flow_target = giles_mass_flow_target(case, sim, rows)
    if mass_flow_target is None:
        outlet = f"outlet, STATIC_PRESSURE_1D, {outlet_pressure(case, sim):.9g}, 0.0"
    else:
        outlet = f"outlet, MASS_FLOW_OUTLET, {mass_flow_target:.9g}, {outlet_treatment.mass_flow_gain:.9g}"
    giles.append(f"{outlet}, 0.0, 0.0, 0.0, 1.0, 0.0")
    pairs = [m for z_a, z_b in itertools.pairwise(zones) for m in (z_a["outlet"], z_b["inlet"])]
    machine = "COMPRESSOR" if str(s.get("machine", "compressor")) == "compressor" else "TURBINE"
    n_it = math.ceil(int(s.get("iterations", 8000)) / min(level, 1.0))
    lines += [
        "MULTIZONE= YES", "CONFIG_LIST= ( " + ", ".join(f"zone_{k + 1}{'_warm' if warm else ''}.cfg" for k in range(n)) + " )",
        "MARKER_GILES= ( " + ", ".join(giles) + " )",
        "MARKER_TURBOMACHINERY= ( " + ", ".join(m for z in zones for m in (z["inlet"], z["outlet"])) + " )",
        "MARKER_MIXINGPLANE_INTERFACE= ( " + ", ".join(pairs) + " )", "MARKER_ZONE_INTERFACE= ( " + ", ".join(pairs) + " )",
        f"MIXINGPLANE_INTERFACE_KIND= {mixing_kind}", "TURBULENT_MIXINGPLANE= YES",
        *(["MIXING_PLANE_CONSERVATIVE_BIAS= YES"] if not start and bool(s.get("mixing_plane_conservative_bias", False)) else []),
        f"GILES_EXTRA_RELAXFACTOR= ( {endwall_relax:.6g}, {endwall_span:.6g} )", "TURBOMACHINERY_KIND= " + " ".join(["AXIAL"] * n), "TURBO_PERF_KIND= ( " + ", ".join([machine] * n) + " )",
        "MARKER_PLOTTING= ( " + ", ".join(["inlet", "outlet", *pairs] + [z["blade"] for z in zones]) + " )",
        "MARKER_MONITORING= ( " + ", ".join(z["blade"] for z in zones) + " )",
        f"OUTER_ITER= {n_it}", f"CONV_FIELD= ( MassFlowOut_{n}[{n - 1}] )", f"CONV_CAUCHY_ELEMS= {int(s.get('cauchy_window', 1000))}",
        f"CONV_CAUCHY_EPS= {float(s.get('cauchy_eps', 2e-7)):.3g}", "WRT_ZONE_HIST= YES",
        "SCREEN_OUTPUT= ( OUTER_ITER, RMS_DENSITY[0], RMS_DENSITY[1] )", "SCREEN_WRT_FREQ_OUTER= 50",
    ]
    for k, (z, row, info) in enumerate(zip(zones, rows, meta.get("zones") or [{}] * n)):
        if info.get("leak"):
            lines = _with_leak(lines, leak_state(case, info["leak"], sim, gs, row), z["hub_leak"])
    zone_files = {}
    for k, (z, row) in enumerate(zip(zones, rows)):
        o, w = row["origin"] * MM, float(case["rpm"]) * 2 * math.pi / 60.0 * row["axis"]
        if row["rotates"]:
            body = ["GRID_MOVEMENT= ROTATING_FRAME", f"MOTION_ORIGIN= {o[0]:.9g} {o[1]:.9g} {o[2]:.9g}",
                    f"ROTATION_RATE= {w[0]:.9g} {w[1]:.9g} {w[2]:.9g}", "MACH_MOTION= 0.35"]
            if moving_wall_rothalpy_energy(s, rotating=True):
                body.append("MOVING_WALL_ROTHALPY_ENERGY= YES")
            if not warm:
                body += ["RAMP_MOTION_FRAME= YES", f"RAMP_MOTION_FRAME_COEFF= (0.0, 20.0, {int(s.get('ramp_iterations', 1000))})"]
        else:
            body = ["GRID_MOVEMENT= NONE"]
            if z["hub"] in present:  # a turning drum under a stationary row
                body += ["SURFACE_MOVEMENT= MOVING_WALL", f"MARKER_MOVING= ( {z['hub']} )",
                         f"SURFACE_MOTION_ORIGIN= {o[0]:.9g} {o[1]:.9g} {o[2]:.9g}", f"SURFACE_ROTATION_RATE= {w[0]:.9g} {w[1]:.9g} {w[2]:.9g}",
                         "SURFACE_TRANSLATION_RATE= 0.0 0.0 0.0", "SURFACE_PLUNGING_AMPL= 0.0 0.0 0.0", "SURFACE_PITCHING_AMPL= 0.0 0.0 0.0"]
        zone_files[f"zone_{k + 1}{'_warm' if warm else ''}.cfg"] = "\n".join(body) + "\n"
    return "\n".join(lines) + "\n", zone_files


def stage_case(case: dict[str, Any], meta: dict[str, Any], sim: Any, gs: dict[str, float], *, rows: list[dict[str, Any]],
               level: float = 1.0) -> tuple[dict[str, str], str]:
    """A stage case's files and the configuration its solve key hashes. The start-up and the back-pressure search run case.cfg
    and warm.cfg at the mixing planes' start relaxation; when the target relaxation differs, final.cfg carries it for the final
    settle, continued from the search's solution, and the key hashes the target's configuration, not the start's."""
    cold, zones_cold = stage_config(case, meta, sim, gs, warm=False, rows=rows, level=level, start=True)
    hot, zones_hot = stage_config(case, meta, sim, gs, warm=True, rows=rows, level=level, start=True)
    target, _ = stage_config(case, meta, sim, gs, warm=False, rows=rows, level=level)
    final, _ = stage_config(case, meta, sim, gs, warm=True, rows=rows, level=level)
    files = {**zones_cold, **zones_hot, "case.cfg": cold, "warm.cfg": hot, **({"final.cfg": final} if final != hot else {})}
    return files, target + "".join(zones_cold[k] for k in sorted(zones_cold))


def back_pressure_start(case: dict[str, Any], sim: Any) -> float:
    """The outlet static pressure a target-mass-flow case starts its search from when no earlier case gives one (Pa)."""
    return float(sim.settings.get("back_pressure_start", case["p0"]))


def outlet_pressure(case: dict[str, Any], sim: Any) -> float:
    """The outlet static pressure a case's configuration states (Pa): its own, its fixed back pressure, or the start of its
    search (the driver sets each step's)."""
    if case["p_out"] is not None:
        return float(case["p_out"])
    return float(case["p_fixed"]) if case.get("p_fixed") is not None else back_pressure_start(case, sim)


def first_order_iterations(sim: Any, kind: str) -> int:
    """Iterations a blade row's cold case (an outlet-pressure case, or the first step of a back-pressure search or throttle)
    first runs at first order (through the rotation ramp and 1000 more) before its second-order run continues from that
    solution, 0 for none. Stage 35's rotor diverged at second order once the ramp passed about 72 % of its speed (at any CFL
    and with a ramp twice as long), at its tip-gap leading edge; first order converged there."""
    if kind == "cascade":
        return 0
    s = sim.settings
    return int(s.get("first_order_iterations", int(s.get("ramp_iterations", 1000)) + 1000))


def target_controls(case: dict[str, Any], sim: Any) -> dict[str, Any]:
    """The default back-pressure search for a target-flow case, the throttle for a fixed-pressure hold, or the requested
    inlet target and diagnostic identity for an opt-in stock Giles mass-flow outlet (which runs without a pressure search)."""
    s = sim.settings
    treatment = su2_boundary.from_settings(s)
    if treatment.kind == "giles-mass-flow" and (case["p_out"] is not None or case.get("p_fixed") is not None):
        raise ValueError("giles_mass_flow_outlet requires a target-flow case, not a fixed outlet pressure")
    if case["p_out"] is not None:
        return {"p_out": float(case["p_out"])}
    if case.get("p_fixed") is not None:
        return {"fixed": float(case["p_fixed"]), "p_start": back_pressure_start(case, sim),
                "dp": float(s.get("back_pressure_step", 0.04 * case["p0"])),
                "dp_max": float(s.get("back_pressure_step_max", 0.15 * case["p0"])), "step_iterations": int(s.get("step_iterations", 1500)),
                "ramp": int(s.get("ramp_iterations", 1000)), "ramp_outlet": int(s.get("back_pressure_ramp_iterations", 300))}
    if treatment.kind == "giles-mass-flow":
        if str(s.get("passage", "cascade")) not in ("rotor", "stage"):
            raise ValueError("giles_mass_flow_outlet is supported only for rotor or stage target-flow diagnostics")
        target = float(case["mdot_passage"])
        if not math.isfinite(target) or target <= 0.0:
            raise ValueError("giles_mass_flow_outlet requires a finite positive target flow")
        return {"diagnostic_target": target, "tolerance": float(s.get("mass_flow_tolerance", 0.002)),
                "outlet_treatment": treatment.record()}
    return {"target": float(case["mdot_passage"]), "tolerance": float(s.get("mass_flow_tolerance", 0.002)),
            "p_start": back_pressure_start(case, sim), "dp": float(s.get("back_pressure_step", 0.04 * case["p0"])),
            "dp_hint": float(s.get("back_pressure_step_hinted", 0.01 * case["p0"])),
            "dp_max": float(s.get("back_pressure_step_max", 0.15 * case["p0"])), "step_iterations": int(s.get("step_iterations", 1500)),
            "settle": int(s.get("settle_steps", 3)), "max_steps": int(s.get("max_steps", 14)), "ramp": int(s.get("ramp_iterations", 1000)),
            "ramp_outlet": int(s.get("back_pressure_ramp_iterations", 300))}


def single_row_key_text(cold: str, case: dict[str, Any], sim: Any) -> str:
    """Include the target search policy in reuse keys for single-row target-flow cases."""
    controls = target_controls(case, sim)
    if "target" in controls:
        station = " flow_station=inlet" if sim.settings.get("hub_leakage") else ""
        return cold + f"\n% SINGLE_ROW_SEARCH_REV= 2 target={controls['target']!r} tolerance={controls['tolerance']!r}{station}"
    return cold


def terminal_flow_check(case: dict[str, Any], scale: float, measured_flow: float) -> dict[str, Any] | None:
    """Check terminal flow against the final (twice search) tolerance, in whole-machine kg/s."""
    passage_target = case.get("target", case.get("diagnostic_target"))
    if passage_target is None:
        return None
    target = passage_target * scale
    tolerance = 2 * case["tolerance"]
    low, high = target * (1 - tolerance), target * (1 + tolerance)
    return {"target_kg_s": target, "measured_kg_s": measured_flow, "min_kg_s": low, "max_kg_s": high,
            "ok": low <= measured_flow <= high}


def _local_cores() -> int:
    """Cores an MPI job can use here: the performance cores on Apple silicon (a rank on an efficiency core paces every rank),
    one left for the host."""
    import subprocess

    n = os.cpu_count() or 2
    if sys.platform == "darwin":
        r = subprocess.run(["sysctl", "-n", "hw.perflevel0.physicalcpu"], capture_output=True, text=True, check=False)
        if r.returncode == 0 and r.stdout.strip().isdigit():
            n = int(r.stdout.strip())
    return max(1, n - 1)


def _rank_split(cells: list[float], cores: int) -> list[int]:
    """Ranks per concurrent job in proportion to its cells, at least one each, summing to at most the cores."""
    if not cells:
        return []
    total = sum(cells)
    ranks = [max(1, int(cores * c / total)) for c in cells]
    while sum(ranks) > max(cores, len(cells)):
        i = max((k for k in range(len(cells)) if ranks[k] > 1), key=lambda k: ranks[k] / cells[k])
        ranks[i] -= 1
    while sum(ranks) < cores:
        i = max(range(len(cells)), key=lambda k: cells[k] / ranks[k])
        ranks[i] += 1
    return ranks


def case_failure(done: dict, last_solver_log: str) -> tuple[str, str]:
    """Classify the controller outcome before using the last solver's log as a fallback."""
    if done.get("code") == 3:
        return "numerical_stall", "the passage stalled at every back pressure tried"
    unresolved = done.get("unresolved")
    if done.get("code") == 5 and isinstance(unresolved, dict):
        reason = unresolved.get("reason")
        if reason == "target_beyond_numerical_boundary":
            return reason, "the upper pressure returned a solver error without a reliable target-flow measurement or bracket"
        if reason == "insufficient_credible_flow":
            return reason, "the upper pressure returned a solver error and no successful trial reliably established whether flow was above or below target"
        if reason == "no_usable_pressure_below_failure":
            return reason, "no successful lower-pressure trial supports a final at the failed pressure"
        if reason == "pressure_trial_incomplete":
            return reason, f"pressure trial interrupted or unavailable (process status {unresolved.get('native_code', 'unknown')})"
        if reason == "pressure_search_exhausted":
            detail = "the pressure search exhausted its short-step budget"
            pending = unresolved.get("pending_pressure_pa")
            if pending is not None:
                detail += f" before testing {pending} Pa for the final run"
            return reason, detail
    return "numerical_failure", last_solver_log


def solve_key(mesh_key: str, cfg: str, *, image: str | None = IMAGE) -> str:
    """Everything that decides the converged answer: the mesh and the configuration with its convergence criterion, without the
    iteration ceiling, pseudo-time step and warm start (a steady solution does not depend on how it got there)."""
    path = r"(ITER=|OUTER_ITER=|CONV_STARTITER|CFL_NUMBER|CFL_ADAPT|RESTART_SOL|SOLUTION_FILENAME|OUTPUT_WRT_FREQ|SCREEN_|RAMP_MOTION_FRAME|CONFIG_LIST)"
    keep = [ln for ln in cfg.splitlines() if not re.match(path, ln)]
    if "WRT_SURFACE_OVERWRITE= NO" in cfg:
        # The restart frequency follows the iteration ceiling. Only the requested surface cadence defines this output.
        interval = re.search(r"^OUTPUT_WRT_FREQ= *\( *[0-9]+ *, *([0-9]+) *\) *$", cfg, re.M)
        if interval:
            keep.append("% CASCADE_SURFACE_INTERVAL= " + interval[1])
    if "CONV_FIELD= ( SURFACE_MASSFLOW," in cfg:
        keep.extend(line for line in cfg.splitlines() if line.startswith("CONV_STARTITER="))
    if image:
        keep.append("% SOLVER_IMAGE= " + image.rsplit("@", 1)[-1])
    return hashlib.sha256(f"{SOLVE_REV}\n{mesh_key}\n".encode() + "\n".join(keep).encode()).hexdigest()


DRIVER = r'''"""Run the passage's operating cases in order, each warm-started from the previous case's solution (opencad su2 adapter),
or from its own same-mesh solution when one is in place (same_mesh: a search then steps from that solution's back pressure).
A case that diverges is rerun from the same start with the pseudo-time step halved, twice at most. A case with a target mass
flow is run at fixed outlet static pressures, stepped from the previous case's back pressure until settled steps bracket the
target (then regula falsi, Illinois-weighted), each step started from the solution at the highest back pressure not above
its own with the outlet pressure ramped up from that solution's; past a step that stalls the passage the search bisects toward
the stall from the highest pressure that held, and stops there once the stall is resolved to 0.1 %. search.json holds the
steps so far. The last pressure is then converged. A case held at a fixed back pressure is throttled up to it in the
search's opening steps, one run each, then converged there; continued from its own last solution, or started from a coarser
level's carried to its mesh, it runs at that pressure from the solution for the iterations still due. A cold outlet-pressure
case of a blade row first runs at first order through its rotation ramp (start.cfg) and continues at second order from that
solution. A case with a final.cfg (a stage whose mixing planes' target relaxation differs from its start relaxation) starts up
and searches at the start relaxation and runs its last solve and its corrections from final.cfg, continued from the search's
solution; a cold outlet-pressure case first goes on at second order at the start relaxation from its first-order solution."""
import array, csv, hashlib, json, math, os, re, shutil, signal, struct, subprocess, sys, tempfile, time
import contextlib, fcntl, stat
from pathlib import Path
cfg = json.load(open("cases.json"))
ranks = os.environ.get("OPENCAD_RANKS") or str(os.cpu_count() or 1)
trial_recorder = None

def progress(phase, **fields):
    """Atomic state for the foreground remote monitor; solver history remains the iteration authority."""
    value = {"phase": phase, "updated": time.time(), **fields}
    tmp = "progress.json.tmp"
    with open(tmp, "w") as fh:
        json.dump(value, fh)
    os.replace(tmp, "progress.json")


def slower(text, k):
    """The pseudo-time step scaled by k and the limiter frozen 1/k later (a solution frozen before it settles diverges)."""
    text = re.sub(r"^CFL_NUMBER= *([0-9.eE+-]+)", lambda m: "CFL_NUMBER= %g" % (float(m.group(1)) * k), text, flags=re.M)
    text = re.sub(r"^LIMITER_ITER= *([0-9]+)", lambda m: "LIMITER_ITER= %d" % min(999999, round(int(m.group(1)) / k)), text, flags=re.M)
    def adapt(m):
        v = [x.strip() for x in m.group(1).split(",")]
        v[2], v[3] = "%g" % (float(v[2]) * k), "%g" % (float(v[3]) * k)
        return "CFL_ADAPT_PARAM= ( " + ", ".join(v) + " )"
    return re.sub(r"^CFL_ADAPT_PARAM= *\((.*)\)", adapt, text, flags=re.M)


def outlet(text, p):
    return re.sub(r"(outlet, STATIC_PRESSURE_1D, )([0-9.eE+-]+)", lambda m: m.group(1) + "%.9g" % p, text)


def iters(text, n):
    return re.sub(r"^(OUTER_)?ITER= *[0-9]+", lambda m: "%sITER= %d" % (m.group(1) or "", n), text, flags=re.M)


def ramped(text, p_from, p, n):
    """The outlet pressure ramped over n iterations from p_from, the start solution's, to p: a converged passage near stall
    goes to NaN on a back-pressure jump of a kilopascal that it takes in a ramp."""
    text = re.sub(r"^RAMP_OUTLET(_COEFF)?=.*\n?", "", text, flags=re.M)
    if p_from is None or abs(p_from) > 1e30 or abs(p - p_from) < 1e-6 or n <= 0:
        return text
    return text.rstrip("\n") + "\nRAMP_OUTLET= YES\nRAMP_OUTLET_COEFF= (%.9g, 10, %d)\n" % (p_from, n)


def monitors(path, stop):
    """The settle monitors of a running solve, from its history so far: total-pressure and total-temperature ratio,
    efficiency, annulus mass flow and exit flow angle, and a stage's mixing-plane flux defects (mass, total enthalpy, axial and
    tangential momentum, each |upstream - downstream| over the larger); a monitor whose columns the history lacks is left out."""
    try:
        with open(path) as fh:
            lines = list(csv.reader(fh))
    except OSError:
        return {}
    if len(lines) < 2:
        return {}
    head = [h.strip().strip('"').strip() for h in lines[0]]
    rows = []
    for r in lines[1:]:
        try:
            rows.append([float(x) for x in r])
        except ValueError:
            break
        if len(r) != len(head):
            rows.pop()
            break

    def col(kind, k):
        try:
            i = row_column(head, kind, k)
        except StopIteration:
            return None
        return [r[i] for r in rows]

    g, last, out = stop["gamma"], len(stop["rows"]), {}
    p_in, p_out, t_in, t_out = col("TotPressureIn", 1), col("TotPressureOut", last), col("TotTemperatureIn", 1), col("TotTemperatureOut", last)
    if p_in and p_out and t_in and t_out:
        out["total_pressure_ratio"] = [b / a for a, b in zip(p_in, p_out)]
        out["total_temperature_ratio"] = [b / a for a, b in zip(t_in, t_out)]
        if stop["machine"] == "compressor":
            out["isentropic_efficiency"] = [(pr ** ((g - 1) / g) - 1) / (tr - 1 if abs(tr - 1) > 1e-12 else 1e-12)
                                            for pr, tr in zip(out["total_pressure_ratio"], out["total_temperature_ratio"])]
        else:
            out["isentropic_efficiency"] = [(1 - tr) / (1 - pr ** ((g - 1) / g) if abs(1 - pr ** ((g - 1) / g)) > 1e-12 else 1e-12)
                                            for pr, tr in zip(out["total_pressure_ratio"], out["total_temperature_ratio"])]
    m = col(stop["mass"][0], 1)
    if m:
        out["mass_flow"] = [abs(x) * stop["mass"][1] for x in m]
    a = col("AbsFlowAngleOut", last)
    if a:
        out["exit_flow_angle"] = a
    for k in range(1, last):
        sides = []
        for side, row in (("Out", k), ("In", k + 1)):
            n = stop["rows"][row - 1]
            mf, rho, vn, p, vt = (col(q + side, row) for q in ("MassFlow", "Density", "NormalVelocity", "Pressure", "TangentialVelocity"))
            h0 = col("TotalEnthalpy" + side, row) or col("TotalEntahalpy" + side, row)  # SU2 8.5 misspells the inlet's
            if not (mf and rho and vn and p and vt and h0):
                sides = None
                break
            mm = [abs(x) * n for x in mf]
            area = [x / max(r_ * abs(v), 1e-30) for x, r_, v in zip(mm, rho, vn)]
            sides.append({"mass": mm, "total_enthalpy": [x * h for x, h in zip(mm, h0)],
                          "axial_momentum": [x * v + q * ar for x, v, q, ar in zip(mm, vn, p, area)],
                          "tangential_momentum": [x * v for x, v in zip(mm, vt)]})
        for q in (("mass", "total_enthalpy", "axial_momentum", "tangential_momentum") if sides else ()):
            out["defect_%s_%d" % (q, k)] = [abs(u - w) / max(abs(u), abs(w), 1e-30) for u, w in zip(sides[0][q], sides[1][q])]
    return out


def residual(path):
    """The log10 RMS density residual of a history (a single zone's, or a multizone case's first zone's history_0.csv), as
    far as it is written; [] without one."""
    try:
        with open(path) as fh:
            lines = list(csv.reader(fh))
    except OSError:
        return []
    if not lines:
        return []
    head = [h.strip().strip('"').strip() for h in lines[0]]
    if "rms[Rho]" not in head:
        return []
    i, out = head.index("rms[Rho]"), []
    for r in lines[1:]:
        if len(r) != len(head):
            break
        try:
            out.append(float(r[i]))
        except ValueError:
            break
    return out


def settled_at(series, stop, res=None):
    """Whether the settle stop passes at the end of a history: every `every` iterations from max(start, 2 window), each
    monitor's mean over the last window differs from the window before by less than the larger of its bound per 1,000
    iterations times window / 1,000 and noise times its iterates' standard deviation over the last window, and (drop > 0)
    the residual res's mean over the last window lies `drop` decades under its peak since the case's cold start (stop's
    peak, from the solves before, or this one's); `hits` passes in a row. (passed, iterations)."""
    n = min((len(v) for v in series.values()), default=0)
    w, run, sums = stop["window"], 0, []
    for q, y in series.items():
        b = stop["bounds"].get(q, stop["bounds"].get(q.rsplit("_", 1)[0]))
        if b is not None:
            s1, s2, ref = [0.0], [0.0], y[n - 1]  # prefix sums about the last value (the window variances are tiny)
            for x in y[:n]:
                s1.append(s1[-1] + x - ref)
                s2.append(s2[-1] + (x - ref) ** 2)
            sums.append((b, s1, s2))
    if not sums:
        return False, n
    drop, res = float(stop.get("drop") or 0.0), res or []
    for i in range(max(stop["start"], 2 * w), n + 1, stop["every"]):
        ok = True
        if drop > 0:
            r = res[max(0, min(i, len(res)) - w):min(i, len(res))]
            peak = max([*res[:i], *([stop["peak"]] if stop.get("peak") is not None else [])], default=None)
            ok = bool(r) and peak is not None and sum(r) / len(r) <= peak - drop
        for b, s1, s2 in sums if ok else ():
            mean, before = (s1[i] - s1[i - w]) / w, (s1[i - w] - s1[i - 2 * w]) / w
            sd = max(0.0, (s2[i] - s2[i - w]) / w - mean ** 2) ** 0.5
            if not abs(mean - before) < max(b * w / 1000, stop["noise"] * sd):
                ok = False
                break
        run = run + 1 if ok else 0
        if run >= stop["hits"]:
            return True, i
    return False, n


def terminate(p):
    """SU2's SIGTERM handler marks the run converged on every rank and writes its files on the next iteration; mpirun is only
    signalled when no rank is found (a stand-in)."""
    if subprocess.call(["pkill", "-TERM", "-x", "SU2_CFD"]) != 0:
        p.send_signal(signal.SIGTERM)


STOPS = []
TERMINALS = {}  # qualifying final occurrence, restored with its output files if a pressure correction fails
PEAK = {}  # per case directory, the highest residual of its solves so far: the settle stop's drop counts from it


def output_stamp(path):
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns) if st.st_size else None


def pressure_history_name():
    return "history.csv" if checkpoint_suffixes() == [""] else "step.csv"


def pressure_step_files(d):
    names = [pressure_history_name()] + ["restart" + suffix + ".dat" for suffix in checkpoint_suffixes()]
    return tuple(output_stamp(Path(d, name)) for name in names)


def restart_shape(path):
    if not path.is_file():
        return None
    with path.open("rb") as fh:
        head = fh.read(20)
    if len(head) != 20:
        return None
    magic, fields, points, _, _ = struct.unpack("<5i", head)
    if magic == 535532 and fields > 0 and points > 0 and path.stat().st_size == 20 + fields * (33 + 8 * points):
        return fields, points
    return None


def complete_pressure_restart(d):
    for suffix in checkpoint_suffixes():
        shape = restart_shape(Path(d, "restart" + suffix + ".dat"))
        previous = restart_shape(Path(d, "initial" + suffix + ".dat"))
        if shape is None or (previous is not None and shape[1] != previous[1]):
            return False
    return True


def capture_step(d):
    master = Path(d, "step.cfg").read_bytes()
    history = pressure_history_name()
    evidence = {"step.cfg": master, history: Path(d, history).read_bytes()}
    zones = re.search(rb"^CONFIG_LIST=\s*\(([^)]+)\)", master, re.M)
    if zones:
        for item in zones.group(1).split(b","):
            name = item.strip().decode()
            if Path(name).name != name or not name.endswith(".cfg") or name in evidence:
                raise ValueError("unexpected zone configuration name: " + name)
            evidence[name] = Path(d, name).read_bytes()
    return evidence


def retain_pressure_step(d, saved, steps):
    if saved is None:
        return None
    k, evidence = saved
    case = Path(d)
    # Stage in the same directory. Hard links keep the existing numbered fields
    # through the ordinary cleanup without another full-volume copy.
    with tempfile.TemporaryDirectory(dir=case) as staging:
        out = Path(staging, "recovery")
        out.mkdir()
        for suffix in checkpoint_suffixes():
            os.link(case / ("step%d%s.dat" % (k, suffix)), out / ("restart%s.dat" % suffix))
        for name, raw in evidence.items():
            (out / name).write_bytes(raw)
        files = {}
        for path in sorted(out.iterdir()):
            h = hashlib.sha256()
            with path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            files[path.name] = {"bytes": path.stat().st_size, "sha256": h.hexdigest()}
        manifest = {"role": "search_restart_only", "selection_index": k, "measurement": steps[k],
                    "commanded_pressure_pa": float("%.9g" % steps[k]["p"]), "files": files}
        raw = json.dumps(manifest, sort_keys=True).encode()
        (out / "manifest.json").write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        target = case / "pressure-search-recovery"
        if target.exists():
            target = case / ("pressure-search-recovery-" + digest)
        if target.exists():
            if target.is_symlink() or (target / "manifest.json").read_bytes() != raw:
                raise ValueError("existing search recovery differs")
            for name, record in files.items():
                existing = target / name
                if existing.is_symlink() or not existing.is_file() or existing.stat().st_size != record["bytes"]:
                    raise ValueError("existing search recovery is incomplete")
                with existing.open("rb") as stream:
                    check = hashlib.sha256()
                    for block in iter(lambda: stream.read(1 << 20), b""):
                        check.update(block)
                if check.hexdigest() != record["sha256"]:
                    raise ValueError("existing search recovery changed")
        else:
            os.rename(out, target)
    return {"path": target.name + "/manifest.json", "sha256": digest}


# One artifact per case and phase of this driver invocation, including when older runs share the directory.
import uuid
FAILURE_RUN = uuid.uuid4().hex


def history_stamp(path):
    if path.is_symlink() or not path.is_file():
        return None
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def failure_inputs(directory, name, text):
    stem = Path(name).stem
    target = Path(directory) / ("failed-attempt-" + FAILURE_RUN + "-" + stem)
    if target.exists():
        return target, {}
    config = re.search(r"^\s*CONFIG_LIST\s*=\s*\(([^)]+)\)", text, re.M)
    if config:
        paths = [stem + ".csv"] + ["history_%d.csv" % i for i, _ in enumerate(config[1].split(","))]
    else:
        paths = ["history.csv"]
    before = {}
    for file in paths:
        path = Path(directory) / file
        stamp = history_stamp(path)
        previous = None
        if stamp:
            with path.open("rb") as stream:
                head = stream.read(2048)
                stream.seek(max(0, stamp[2] - 128))
                previous = (stamp, head, stream.read(128))
        before[file] = previous
    return target, before


def failed_history_prefix(path, previous, destination, cap):
    stamp = history_stamp(path)
    if stamp is None:
        return {"status": "missing"}
    if previous and stamp == previous[0]:
        return {"status": "unchanged"}
    with path.open("rb") as stream:
        offset, header = 0, b""
        if previous and stamp[:2] == previous[0][:2] and stamp[2] >= previous[0][2] > 0:
            old, head, tail = previous
            same_head = stream.read(len(head)) == head
            stream.seek(old[2] - len(tail))
            if same_head and stream.read(len(tail)) == tail:
                if stamp[2] == old[2]:
                    return {"status": "prior_bytes_indistinguishable"}
                # SU2 normally truncates steady histories. For an append retain only the new complete rows.
                stream.seek(0)
                header = stream.readline(cap)
                stream.seek(old[2])
                if not tail.endswith(b"\n") and not stream.readline(cap).endswith(b"\n"):
                    return {"status": "no_complete_append_boundary"}
                offset = stream.tell()
        stream.seek(offset)
        data = header + stream.read(cap - len(header))
    destination.write_bytes(data)
    return {"status": "new_suffix" if offset else "captured", "source_bytes": stamp[2], "data_offset": offset,
            "saved_bytes": len(data), "complete_rows": max(0, data.count(b"\n") - 1),
            "truncated": stamp[2] - offset + len(header) > len(data)}


def native_error_excerpt(stream, size):
    # Native errors often precede generic MPI shutdown messages. Limit extra reads on large logs.
    pattern = re.compile(rb'Error in (?:function\b|")|SU2 has diverged|\bNaN (?:was |has been )?detected\b|floating.point exception', re.I)
    window = 2 * 1024 * 1024
    offsets = (0,) if size <= window else (0, max(window, size - window))
    for offset in offsets:
        stream.seek(offset)
        data = stream.read(window)
        found = pattern.search(data)
        if found:
            start = max(0, data.rfind(b"\n", max(0, found.start() - 180), found.start()) + 1, found.start() - 180)
            lines = data[start:start+1536].splitlines()[:7]
            return {"offset": offset + start, "text": b"\n".join(lines).decode("utf-8", "replace")}
    return None


def retain_first_failure(directory, name, attempt, code, ranks, watched):
    target, before = watched
    if not before or target.exists():
        return
    log = Path(directory) / "log.su2"
    log_size = log.stat().st_size
    # Preserve raw bytes. Split large logs so the two excerpts cannot be mistaken for adjacent native lines.
    with tempfile.TemporaryDirectory(dir=directory, prefix=".failed-attempt-") as temp:
        out = Path(temp) / "packet"
        out.mkdir()
        with log.open("rb") as stream:
            if log_size <= 256 * 1024:
                (out / "log.su2").write_bytes(stream.read())
                parts = {"log.su2": 0}
            else:
                (out / "log.su2.head").write_bytes(stream.read(64 * 1024))
                stream.seek(-192 * 1024, os.SEEK_END)
                (out / "log.su2.tail").write_bytes(stream.read())
                parts = {"log.su2.head": 0, "log.su2.tail": log_size - 192 * 1024}
            diagnostic = native_error_excerpt(stream, log_size)
        cap = min(64 * 1024, (512 * 1024) // len(before))
        histories = {file: failed_history_prefix(Path(directory) / file, prior, out / file, cap)
                     for file, prior in before.items()}
        record = {"case": Path(directory).name, "config": name, "attempt": attempt, "exit_code": code,
                  "ranks": int(ranks), "deck_sha256": hashlib.sha256((Path(directory)/name).read_bytes()).hexdigest(),
                  "log": {"source_bytes": log_size, "saved_offsets": parts, "native_error_excerpt": diagnostic},
                  "histories": histories}
        (out / "manifest.json").write_text(json.dumps(record, indent=2))
        out.rename(target)


def solve(d, text, name, stop=None, terminal_identity=None):
    """SU2 on one configuration, retried with a halved pseudo-time step after a divergence; (exit code, retries). With a settle
    stop, the history is read every OPENCAD_SETTLE_POLL_S seconds and the solve is stopped once it passes (STOPS records where
    and the residual's drop under the case's peak)."""
    watch_step = name == "step.cfg" and guard_search
    if checkpoint_suffixes() != [""] and re.search(r"^\s*RESTART_SOL\s*=\s*YES\b", text, re.M):
        selected = re.search(r"^\s*SOLUTION_FILENAME\s*=\s*([A-Za-z0-9_-]+)(?:[.]dat)?\s*$", text, re.M)
        if not selected and re.search(r"^\s*SOLUTION_FILENAME\s*=", text, re.M):
            raise ValueError("unrecognized warm restart filename")
        if not has(d, selected[1] if selected else "solution"):
            raise ValueError("missing complete warm restart before solver launch")
    for attempt in range(3):
        before = pressure_step_files(d) if watch_step else None
        actual_deck = slower(text, 0.5 ** attempt) if attempt else text
        with open(os.path.join(d, name), "w") as fh:
            fh.write(actual_deck)
        binary = "SU2_CFD"
        if name == "step.cfg" and trial_recorder is not None:
            binary = trial_recorder.before(attempt, actual_deck) or binary
        if attempt:
            os.replace(os.path.join(d, "log.su2"), os.path.join(d, "log.su2.%d" % (attempt - 1)))
        count = re.search(r"^(?:OUTER_)?ITER= *([0-9]+)", text, re.M)
        progress("solver", case=d, config=name, attempt=attempt, ranks=int(ranks),
                 total_iterations=int(count.group(1)) if count else None)
        try:
            watched = failure_inputs(d, name, text)
        except OSError as error:
            watched = None
            print("Could not inspect prior SU2 history:", error, file=sys.stderr, flush=True)
        with open(os.path.join(d, "log.su2"), "w") as log:
            p = subprocess.Popen(["mpirun", "-np", ranks, binary, name], cwd=d, stdout=log, stderr=subprocess.STDOUT)
            hist = os.path.join(d, os.path.splitext(name)[0] + ".csv" if "MULTIZONE= YES" in text else "history.csv")
            res_path = os.path.join(d, "history_0.csv" if "MULTIZONE= YES" in text else "history.csv")
            stopped = None
            while stop and p.poll() is None:
                time.sleep(float(os.environ.get("OPENCAD_SETTLE_POLL_S", "30")))
                if stopped is None and p.poll() is None:
                    res = residual(res_path)
                    passed, at = settled_at(monitors(hist, stop), {**stop, "peak": PEAK.get(d)}, res)
                    if passed:
                        stopped = at
                        tail = res[max(0, min(at, len(res)) - stop["window"]):min(at, len(res))]
                        drop = max([*res[:at], PEAK.get(d, -1e30)]) - sum(tail) / len(tail) if tail else None
                        terminate(p)
            code = p.wait()
        if code and watched and stopped is None:
            try:
                retain_first_failure(d, name, attempt, code, ranks, watched)
            except OSError as error:
                print("Could not retain failed SU2 history:", error, file=sys.stderr, flush=True)
        if name == "step.cfg" and trial_recorder is not None:
            trial_recorder.after(code)
        res = residual(res_path)
        if name == "run.cfg" and code == 0 and terminal_identity:
            from su2_terminal import capture
            TERMINALS[d] = capture(d, terminal_identity, stop, PEAK.get(d), stopped, attempt)
        if res:
            PEAK[d] = max(PEAK.get(d, res[0]), max(res))
        if stopped is not None:
            STOPS.append({"config": name, "attempt": attempt, "settled_at": stopped, "residual_drop": drop})
        progress("postprocess", case=d, config=name, attempt=attempt, code=code, ranks=int(ranks))
        if watch_step and incomplete_pressure_trial(code):
            return code, attempt
        multizone = os.path.join(d, os.path.splitext(name)[0] + ".csv")  # a multizone history is named after its configuration
        if os.path.exists(multizone) and re.search(r"^\s*(?:MULTIZONE\s*=\s*YES\b|CONFIG_LIST\s*=)", text, re.M):
            shutil.copy(multizone, os.path.join(d, "history.csv"))
        if code == 0:
            if watch_step:
                after = pressure_step_files(d)
                if not all(stamp is not None and stamp != prior for stamp, prior in zip(after, before)) or not complete_pressure_restart(d):
                    raise ValueError("successful pressure step did not write a fresh complete history and restart")
            return code, attempt
    return code, attempt


def column(head, kind, last):
    """Index of a turbomachinery history column: <kind>_<row>, or <kind>_<row>[<zone>] in a multizone history; the first or
    last row."""
    rows = sorted((int(m.group(1)), i) for i, h in enumerate(head) for m in [re.fullmatch(kind + r"_([0-9]+)(\[[0-9]+\])?", h)] if m)
    return rows[-1 if last else 0][1]


def row_column(head, kind, k):
    """Index of row k's <kind>_<k> or <kind>_<k>[<zone>] column."""
    return next(i for i, h in enumerate(head) if re.fullmatch(kind + "_%d" % k + r"(\[[0-9]+\])?", h))


def checkpoint_suffixes():
    """The expected roster comes from the running case, never from the files that happened to survive."""
    rows = c.get("row_scales")
    deck = os.path.join(c["dir"], "case.cfg")
    if os.path.isfile(deck):
        with open(deck) as text:
            config = text.read()
        match = re.search(r"^\s*CONFIG_LIST\s*=\s*\(([^)]+)\)", config, re.M)
        if match:
            names = [name.strip() for name in match[1].split(",")]
            if not all(names) or (rows and len(names) != len(rows)):
                raise ValueError("zone configuration and row roster disagree")
            return ["_%d" % i for i in range(len(names))]
        if re.search(r"^\s*MULTIZONE\s*=\s*YES\b", config, re.M) and not rows:
            raise ValueError("multizone case has no known zone roster")
    return ["_%d" % i for i in range(len(rows))] if rows else [""]


def checkpoint_paths(directory, stem, suffixes):
    return [os.path.join(directory, stem + suffix + ".dat") for suffix in suffixes]


def checkpoint_stamp(path):
    """Check the complete native binary extent with a fixed-size read."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("non-regular restart: " + path)
        header = stream.read(20)
    if len(header) != 20:
        raise ValueError("missing restart header: " + path)
    magic, fields, points, _, _ = struct.unpack("<5i", header)
    if magic != 535532 or min(fields, points) < 1 or st.st_size != 20 + 33 * fields + 8 * fields * points:
        raise ValueError("incomplete binary restart: " + path)
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def checkpoint_names(directory, stem):
    return {os.path.join(directory, f) for f in os.listdir(directory)
            if re.fullmatch(re.escape(stem) + r"(_[0-9]+)?[.]dat", f)}


def checkpoint_files(directory, stem, suffixes):
    expected = checkpoint_paths(directory, stem, suffixes)
    found = checkpoint_names(directory, stem)
    if not found:
        return {}
    if found != set(expected):
        raise ValueError("incomplete or unexpected restart zone roster: " + os.path.join(directory, stem))
    files = {path: checkpoint_stamp(path) for path in expected}
    if len({stamp[:2] for stamp in files.values()}) != len(files):
        raise ValueError("two restart zones reference the same file")
    return files


def checkpoint_recover(directory, stem, suffixes):
    """Recover an interrupted multi-file replacement before a required restart can be used."""
    journal = os.path.join(directory, ".carry-" + stem)
    if not os.path.lexists(journal):
        return
    if os.path.islink(journal) or not os.path.isdir(journal):
        raise ValueError("invalid carry journal: " + journal)
    with open(os.path.join(journal, "state.json")) as fh:
        state = json.load(fh)
    previous = state.get("previous")
    if (not isinstance(previous, list) or len(previous) != len(suffixes) or not all(type(x) is bool for x in previous)
            or state != dict(stem=stem, suffixes=suffixes, previous=previous)):
        raise ValueError("carry journal roster mismatch")
    for i, had_file in enumerate(previous):
        old = os.path.join(journal, "old%d" % i)
        if had_file != os.path.lexists(old) or (had_file and not stat.S_ISREG(os.lstat(old).st_mode)):
            raise ValueError("carry journal backup mismatch")
    for i, path in enumerate(checkpoint_paths(directory, stem, suffixes)):
        if previous[i]:
            old = os.path.join(journal, "old%d" % i)
            restore = os.path.join(journal, "restore")
            if os.path.lexists(restore):
                os.unlink(restore)
            os.link(old, restore)
            os.replace(restore, path)
        elif os.path.lexists(path):
            os.unlink(path)
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        os.rename(journal, os.path.join(temp, "restored"))


@contextlib.contextmanager
def checkpoint_locks(*directories):
    handles = []
    try:
        for directory in sorted({os.path.realpath(v) for v in directories}):
            fd = os.open(directory, os.O_RDONLY)
            handles.append(fd)
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        for fd in reversed(handles):
            os.close(fd)


def carry(src_dir, src, dst_dir, dst):
    """Publish only complete checkpoint copies. Failure raises before the next solver launch."""
    suffixes = checkpoint_suffixes()
    if suffixes == [""]:
        source = os.path.join(src_dir, src + ".dat")
        if not os.path.isfile(source):
            return False
        shutil.copy(source, os.path.join(dst_dir, dst + ".dat"))
        return True
    with checkpoint_locks(src_dir, dst_dir):
        checkpoint_recover(src_dir, src, suffixes)
        source = checkpoint_files(src_dir, src, suffixes)
        if not source:
            raise ValueError("missing required restart: " + os.path.join(src_dir, src))
        checkpoint_recover(dst_dir, dst, suffixes)
        destinations = checkpoint_paths(dst_dir, dst, suffixes)
        if checkpoint_names(dst_dir, dst) - set(destinations):
            raise ValueError("unexpected destination zone roster")
        if list(source) == destinations:
            return True
        with tempfile.TemporaryDirectory(prefix=".stage-carry-", dir=dst_dir) as temp:
            pending = os.path.join(temp, "pending")
            os.mkdir(pending)
            for i, path in enumerate(source):
                staged = os.path.join(pending, "new%d" % i)
                shutil.copy(path, staged)
                if checkpoint_stamp(staged)[2] != source[path][2]:
                    raise ValueError("short restart copy: " + path)
            if checkpoint_files(src_dir, src, suffixes) != source:
                raise ValueError("restart source changed during carry")
            previous = [os.path.lexists(target) for target in destinations]
            for i, target in enumerate(destinations):
                if previous[i]:
                    if os.path.islink(target) or not os.path.isfile(target):
                        raise ValueError("unexpected restart destination: " + target)
                    os.link(target, os.path.join(pending, "old%d" % i))
            with open(os.path.join(pending, "state.json"), "x") as fh:
                json.dump(dict(stem=dst, suffixes=suffixes, previous=previous), fh)
            journal = os.path.join(dst_dir, ".carry-" + dst)
            os.rename(pending, journal)
            try:
                for i, target in enumerate(destinations):
                    os.replace(os.path.join(journal, "new%d" % i), target)
                os.rename(journal, os.path.join(temp, "published"))
            except BaseException:
                checkpoint_recover(dst_dir, dst, suffixes)
                raise
    return True


def has(d, name):
    if not os.path.isdir(d):
        return False
    suffixes = checkpoint_suffixes()
    if suffixes == [""]:
        return os.path.isfile(os.path.join(d, name + ".dat"))
    with checkpoint_locks(d):
        checkpoint_recover(d, name, suffixes)
        return bool(checkpoint_files(d, name, suffixes))


FIELDS = ("Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy")


def reduce_fields(d):
    """The conserved fields of each SU2 restart in float32 (fields[_<zone>].f32: point and field counts, 33-byte names,
    then the values one field after another), small enough to bring back from a remote node for the flow page."""
    for f in os.listdir(d):
        m = re.fullmatch(r"restart(_[0-9]+)?[.]dat", f)
        if not m:
            continue
        with open(os.path.join(d, f), "rb") as fh:
            raw = fh.read()
        if len(raw) < 20 or struct.unpack("<i", raw[:4])[0] != 535532:
            continue
        nvar, npt = struct.unpack("<3i", raw[:12])[1:]
        names = [raw[20 + 33 * k:20 + 33 * (k + 1)].split(b"\0")[0].decode() for k in range(nvar)]
        values = memoryview(raw)[20 + 33 * nvar:20 + 33 * nvar + 8 * nvar * npt].cast("d")
        kept = [n for n in FIELDS if n in names]
        with open(os.path.join(d, "fields" + (m.group(1) or "") + ".f32"), "wb") as out:
            out.write(struct.pack("<2i", npt, len(kept)) + b"".join(n.encode().ljust(33, b"\0") for n in kept))
            for n in kept:
                array.array("f", values[names.index(n)::nvar]).tofile(out)


RESULTS = r"(restart(_[0-9]+)?[.]dat|history(_[0-9]+)?[.]csv|run[.](csv|cfg)|surface_flow(_[0-9]+)?[.]dat|log[.]su2)"
INITIAL = r"initial(_[0-9]+)?[.]dat"


def keep(d):
    """Preserve the winning deck, starting fields and returned files before a pressure correction."""
    kept = os.path.join(d, "kept")
    shutil.rmtree(kept, ignore_errors=True)
    os.makedirs(kept)
    for name in os.listdir(d):
        source, backup = os.path.join(d, name), os.path.join(kept, name)
        if re.fullmatch(RESULTS, name):
            shutil.copy(source, backup)
        elif re.fullmatch(INITIAL, name):
            os.link(source, backup)
    return kept


def restore(d, kept):
    for name in os.listdir(d):
        if (re.fullmatch(RESULTS, name) or re.fullmatch(INITIAL, name)) and not os.path.exists(os.path.join(kept, name)):
            os.remove(os.path.join(d, name))
    for name in os.listdir(kept):
        os.replace(os.path.join(kept, name), os.path.join(d, name))
    shutil.rmtree(kept)


def try_correction(d, inputs, target, previous, text, stop, terminal_identity):
    kept = keep(d)
    try:
        # Detach the old input before carry writes the correction's seed. Both full-size fields
        # are then recoverable without copying the old seed or changing its backed-up inode.
        for name in os.listdir(kept):
            if re.fullmatch(INITIAL, name):
                os.remove(os.path.join(d, name))
        if not carry(d, "restart", d, "initial"):
            raise ValueError("missing final restart for pressure correction")
        code, retries = solve(d, text, "run.cfg", stop, terminal_identity)
        trial = {"code": code, "retries": retries, "accepted": False}
        if code == 0:
            measured, drift, stalled = flow(d, *inputs)
            trial.update(mass_flow=measured if math.isfinite(measured) else None,
                         drift=drift if math.isfinite(drift) else None, stalled=stalled)
            trial["accepted"] = not stalled and math.isfinite(drift) and abs(measured - target) < abs(previous - target)
    except Exception:
        restore(d, kept)
        raise
    if not trial["accepted"]:
        restore(d, kept)
    return trial


def start_for(starts, p):
    """The (back pressure, solution) a step at p starts from: the latest at the highest pressure not above p, else the one
    closest above it."""
    below = [i for i, s in enumerate(starts) if s[0] <= p]
    if below:
        return starts[max(below, key=lambda i: (starts[i][0], i))]
    return min(starts, key=lambda s: s[0]) if starts else None


def first_order(d, text, n):
    """A cold blade row's first-order run of n iterations through its rotation ramp from its cold configuration text, its
    solution kept as "first" for the second-order run to continue from; the exit code (0 only with that solution)."""
    code, _ = solve(d, iters(re.sub(r"^MUSCL_FLOW= *YES", "MUSCL_FLOW= NO", text, flags=re.M), n), "start.cfg")
    return 0 if code == 0 and carry(d, "restart", d, "first") else (code or 1)


def incomplete_pressure_trial(code):
    # Shell timeout/launcher errors and signal statuses carry no pressure measurement.
    return code < 0 or code >= 124


def credible_flow(step, target, band):
    return (not step["stalled"] and (step["settled"]
            or abs(step["mass_flow"] - target) > 3 * step["drift"] + band))


def pressure_boundary_reason(steps, selected, upper, target, tolerance):
    """Explain a refusal at a closely bounded solver failure when the measured flows cannot support the final."""
    if upper is None or not (0 < upper - selected <= 0.001 * selected):
        return None
    at_upper = [step for step in steps if step["p"] == upper]
    if not at_upper or any(step["code"] == 0 or incomplete_pressure_trial(step["code"]) for step in at_upper):
        return None
    measured = [step for step in steps if not step["stalled"] and step["code"] == 0]
    if not any(step["p"] == selected for step in measured):
        return None
    credible = [step for step in measured if credible_flow(step, target, tolerance * target)]
    if not credible:
        return "insufficient_credible_flow"
    if all(step["mass_flow"] > target * (1 + 2 * tolerance) for step in credible):
        return "target_beyond_numerical_boundary"
    return None


def flow(d, scale=1.0, rows=None, leak=None):
    """A step's passage mass flow (mean of inlet and outlet over its last quarter), how far it is from steady (the larger of
    either flow's drift, last twentieth against the third quarter, and the inlet-outlet imbalance: a choked rotor's inlet
    flow holds while its outlet flow recovers from a back-pressure step for a thousand iterations) and whether it was
    collapsing (a stall). scale turns the last row's passage flow into the first row's. A stage (rows: each row's blade
    count over the first's) passes its first row's inlet flow and balances each row on its own: a zone conserves mass, the
    mixing planes between them lose some in steady state. leak: a hub leak into one row ({row, kgs}: its passage flow),
    which that row's outlet passes on top of its inlet's; the flow counted is the inlet's."""
    add = leak["kgs"] if leak else 0.0
    with open(os.path.join(d, "history.csv")) as fh:
        lines = list(csv.reader(fh))
    head = [h.strip().strip('"') for h in lines[0]]
    data = [[float(x) for x in r] for r in lines[1:] if len(r) == len(head)]
    i_in, i_out = column(head, "MassFlowIn", False), column(head, "MassFlowOut", True)
    m_in = [r[i_in] for r in data]
    m_out = [r[i_out] * scale for r in data]
    n = len(m_in)

    def mean(xs, a, b):
        return sum(xs[a:b]) / max(1, b - a)

    q, t = n - max(1, n // 4), n - max(1, n // 20)
    mi, mo = mean(m_in, q, n), mean(m_out, q, n)
    drift = max(abs(mean(m_in, t, n) - mean(m_in, n // 2, q)), abs(mean(m_out, t, n) - mean(m_out, n // 2, q)))
    stalled = min(m_out[q:]) < 0 or mean(m_in, t, n) < 0.85 * mean(m_in, n // 2, q)
    if not rows:
        measured = mi if leak else 0.5 * (mi + mo)
        return measured, max(drift, abs(mi + add - mo)), stalled
    balance = 0.0
    for k, s in enumerate(rows, 1):
        a, b = row_column(head, "MassFlowIn", k), row_column(head, "MassFlowOut", k)
        extra = add if leak and leak["row"] == k else 0.0
        balance = max(balance, abs(mean([r[a] for r in data], q, n) + extra - mean([r[b] for r in data], q, n)) * s)
    return mi, max(drift, balance), stalled


prev, prev_p = None, None
for c in cfg["cases"]:
    d = c["dir"]
    guard_search = bool(c.get("target")) and len(checkpoint_suffixes()) in (1, 2)
    trial_recorder = None
    evidence = c.get("search_evidence")
    if c["run"] and evidence:
        from su2_trials import TrialRecorder
        trial_recorder = TrialRecorder(d, evidence, ranks)
    saved_step, stop_reason, unresolved = None, None, None
    del STOPS[:]
    progress("case", case=d, run=bool(c["run"]))
    if c["run"]:
        # a held case continued from its own last solution (resume "restart") or started from a coarser level's, carried to
        # this mesh (resume "initial", already in place), takes no start from the previous case
        resume = c.get("resume") if c.get("fixed") else None
        # a case not held with no run of its own may start from its same-mesh solution (already in place as initial), at the
        # back pressure that solution ran at, before the previous case's
        seeded = not resume and bool(c.get("same_mesh")) and has(d, "initial")
        warm = not resume and not seeded and prev is not None and has(prev, "restart")
        if warm:
            carry(prev, "restart", d, "initial")
            if prev in PEAK:
                PEAK[d] = PEAK[prev]
        if resume == "restart" and has(d, "restart"):
            carry(d, "restart", d, "initial")
        conf = "warm.cfg" if warm or resume or seeded else "case.cfg"
        t0 = time.time()
        with open(os.path.join(d, conf)) as fh:
            base = fh.read()
        final, relax_step = None, None
        if os.path.exists(os.path.join(d, "final.cfg")):
            with open(os.path.join(d, "final.cfg")) as fh:
                final = fh.read()
        steps, p, first = [], None, None
        p_stall = None  # the lowest back pressure that stalled the passage: the search stays below it
        if c.get("target"):
            with open(os.path.join(d, "warm.cfg")) as fh:
                hot = fh.read()
            target, tol = c["target"], c["tolerance"]
            band = tol * target
            p = c.get("p_hint") or prev_p or c["p_start"]
            dp = c["dp_hint"] if c.get("p_hint") else c["dp"]
            if seeded and c.get("same_mesh_pressure") is not None:  # its first step where its same-mesh solution ran
                p, dp = c["same_mesh_pressure"], c["dp_hint"]
            elif not warm and not seeded:  # a cold passage started against a high back pressure collapses or reverses: it is throttled up from p_start
                p, dp = c["p_start"], c["dp"]
            # the solutions a step may start from, by back pressure: the one at the highest pressure not above its own, as a rig
            # is throttled (one from a higher back pressure can carry a separation that outlasts many steps at the lower one)
            seed_p = c.get("same_mesh_pressure") if seeded else prev_p
            starts = [(seed_p if seed_p is not None else float("-inf"), "seed")] if (warm or seeded) and carry(d, "initial", d, "seed") else []
            weight, last_side = {"hi": 1.0, "lo": 1.0}, None

            def held():
                return max((s["p"] for s in steps if not s["stalled"] and s["p"] < p_stall), default=None)

            def below_stall(p):
                # a pressure at or above a stall is bisected toward it from the highest one that held, within 2 % of it at most
                # 0.5 % at a time (a passage near stall collapses on a jump of a few kilopascals)
                if p_stall is None or p < p_stall:
                    return p
                top = held()
                return min(0.5 * (top + p_stall), 1.005 * top) if p_stall - top <= 0.02 * top else 0.5 * (top + p_stall)

            for k in range(c["max_steps"]):
                start = start_for(starts, p)
                if not start and first is None and c.get("first_order"):
                    # a cold blade row spins up at first order; its step goes on at second order from that solution at p
                    first = first_order(d, outlet(base, p), c["first_order"])
                    start = (p, "first") if first == 0 else None
                if start:
                    carry(d, start[1], d, "initial")
                text = iters(outlet(hot if start else base, p), c["step_iterations"] + (0 if start else c["ramp"]))
                code, _ = solve(d, ramped(text, start[0] if start else None, p, c.get("ramp_outlet", 0)), "step.cfg")
                m, drift, stalled = flow(d, c.get("outlet_scale", 1.0), c.get("row_scales"), c.get("leak")) if code == 0 else (None, None, True)
                passes, settled = 1, False
                while not stalled:
                    # steady: the flow holds within the run, and near the target it also holds from one run to the next
                    near = abs(m - target) <= 3 * band
                    settled = drift <= band and (not near or (passes > 1 and abs(m - m_prev) <= band))
                    if settled or passes > c["settle"] * (2 if p_stall is not None and p >= 0.99 * p_stall else 1):
                        break
                    m_prev = m
                    carry(d, "restart", d, "initial")
                    code, _ = solve(d, iters(outlet(hot, p), c["step_iterations"]), "step.cfg")
                    m, drift, stalled = flow(d, c.get("outlet_scale", 1.0), c.get("row_scales"), c.get("leak")) if code == 0 else (None, None, True)
                    passes += 1
                steps.append({"p": p, "mass_flow": m, "drift": drift, "stalled": stalled, "settled": settled, "passes": passes,
                              "start": start[0] if start else None, "code": code})
                if trial_recorder is not None:
                    steps[-1]["evidence"] = trial_recorder.retain(k, steps[-1])
                print(d, "step", k, "p", round(p, 1), "mass flow", m, "drift", drift, "settled", settled, "stalled", stalled, flush=True)
                json.dump({"steps": steps, "stall_pressure": p_stall,
                           **({"trial_occurrence": evidence["occurrence"]} if evidence else {})}, open(os.path.join(d, "search.json"), "w"))
                progress("pressure_search", case=d, step=k, pressure=p, mass_flow=m, drift=drift, stalled=stalled,
                         settled=settled, passes=passes)
                if stalled:
                    if guard_search and incomplete_pressure_trial(code):
                        stop_reason = "pressure_trial_incomplete"
                        break
                    ok = [s for s in steps if not s["stalled"]]
                    if not ok:
                        if guard_search and code != 0:
                            stop_reason = "no_usable_pressure_below_failure"
                        break
                    p_stall = p if p_stall is None else min(p_stall, p)
                    top = held()
                    if top is None:
                        if guard_search and code != 0:
                            stop_reason = "no_usable_pressure_below_failure"
                        elif guard_search and k + 1 == c["max_steps"]:
                            stop_reason = "pressure_search_exhausted"
                        break
                    if p_stall - top <= 0.001 * top:  # the stall is resolved to 0.1 %: the target lies beyond it
                        p = top
                        break
                    dp *= 0.5
                    p = below_stall(p_stall)
                    continue
                carry(d, "restart", d, "step%d" % k)
                starts.append((p, "step%d" % k))
                if guard_search:
                    saved_step = (k, capture_step(d))
                # the bracket holds the steps whose side of the target is certain (settled, or still moving by much less than
                # their distance from it), a newer one evicting any older one on the wrong side of it
                hi, lo = [], []
                for s in steps:
                    if credible_flow(s, target, band):
                        if s["mass_flow"] > target:
                            hi, lo = hi + [s], [x for x in lo if x["p"] > s["p"]]
                        else:
                            hi, lo = [x for x in hi if x["p"] < s["p"]], lo + [s]
                if credible_flow(steps[-1], target, band):  # Illinois: an end kept for a second step in a row counts half
                    side = "hi" if m > target else "lo"
                    if side == last_side:
                        weight["lo" if side == "hi" else "hi"] *= 0.5
                    else:
                        weight = {"hi": 1.0, "lo": 1.0}
                    last_side = side
                if settled and abs(m - target) <= band and hi and lo:
                    break
                p_floor = max(1000.0, 0.25 * c["p_start"])
                if not hi and len(lo) >= 2:
                    by_p = sorted(lo, key=lambda s: s["p"])
                    low_s, prev_s = by_p[0], by_p[1]
                    if (prev_s["p"] - low_s["p"] >= max(3000.0, 0.03 * c["p_start"])
                            and low_s["mass_flow"] < target - band
                            and (low_s["mass_flow"] - prev_s["mass_flow"]) <= max(0.25 * band, 0.0005 * target)):
                        print(d, "abort: target_above_choke", "p", round(low_s["p"], 1),
                              "mass flow", low_s["mass_flow"], "target", target, flush=True)
                        stop_reason = "target_above_choke"
                        break
                if hi and lo:
                    a, b = max(hi, key=lambda s: s["p"]), min(lo, key=lambda s: s["p"])
                    fa, fb = (a["mass_flow"] - target) * weight["hi"], (b["mass_flow"] - target) * weight["lo"]
                    w = b["p"] - a["p"]
                    p = min(max(a["p"] + fa * w / (fa - fb), a["p"] + 0.05 * w), b["p"] - 0.05 * w)
                else:  # an uncertain step still says which way to go
                    if m <= target and p <= p_floor and any(s["p"] <= p_floor + 1.0 for s in lo):
                        print(d, "abort: target_above_choke at floor", "p", round(p, 1),
                              "mass flow", m, "target", target, flush=True)
                        stop_reason = "target_above_choke"
                        break
                    p = p + dp if m > target else max(p_floor, p - dp)
                    dp = min(dp * 1.5, c["dp_max"])
                p = below_stall(p)
                if p_stall is not None and not lo and p_stall - held() <= 0.001 * held():
                    p = held()  # every step that held still passes more than the target, within 0.1 % of the stall
                    break
            else:
                if guard_search and steps:
                    stop_reason = "pressure_search_exhausted"
            if guard_search and stop_reason is None:
                stop_reason = pressure_boundary_reason(steps, p, p_stall, target, tol)
            if stop_reason:
                unresolved = {"reason": stop_reason, "last_attempted_pa": steps[-1]["p"],
                              "pending_pressure_pa": p, "restart_manifest": retain_pressure_step(d, saved_step, steps)}
                if stop_reason == "pressure_trial_incomplete":
                    unresolved["native_code"] = steps[-1]["code"]
                with open(os.path.join(d, "search.json"), "w") as fh:
                    json.dump({"steps": steps, "stall_pressure": p_stall, **unresolved}, fh)
                # Working restart files can be partial or left over from a failed attempt.
                # A subsequent case must not pick them up as a completed long result.
                for suffix in checkpoint_suffixes():
                    Path(d, "restart" + suffix + ".dat").unlink(missing_ok=True)
                p = None
            else:
                start = start_for(starts, p)
                if start:
                    carry(d, start[1], d, "initial")
                base = ramped(outlet((final or hot) if start else base, p), start[0] if start else None, p, c.get("ramp_outlet", 0))
        elif resume:
            # continued at its held pressure from that solution for the iterations still due: no throttle; a solution held at
            # another back pressure (resume_from) takes the outlet ramp from it
            p = c["fixed"]
            base = ramped(iters(outlet(final or base, p), c["resume_iterations"]), c.get("resume_from"), p, c.get("ramp_outlet", 0))
        elif c.get("fixed"):
            # held at one back pressure: throttled up to it as the search opens (cold from p_start, else on from the previous
            # case's pressure), each step from the solution below it, then converged there
            with open(os.path.join(d, "warm.cfg")) as fh:
                hot = fh.read()
            p = c["fixed"]
            starts = [(prev_p if prev_p is not None else float("-inf"), "seed")] if warm and carry(d, "initial", d, "seed") else []
            if not starts:
                q, dq = c["p_start"], c["dp"]
            elif prev_p is not None:
                q, dq = prev_p + c["dp"], min(1.5 * c["dp"], c["dp_max"])
            else:
                q, dq = p, 0.0
            k = 0
            while q < p and dq > 0:
                start = start_for(starts, q)
                if not start and first is None and c.get("first_order"):
                    first = first_order(d, outlet(base, q), c["first_order"])
                    start = (q, "first") if first == 0 else None
                if start:
                    carry(d, start[1], d, "initial")
                text = iters(outlet(hot if start else base, q), c["step_iterations"] + (0 if start else c["ramp"]))
                code, _ = solve(d, ramped(text, start[0] if start else None, q, c.get("ramp_outlet", 0)), "step.cfg")
                m, drift, stalled = flow(d, c.get("outlet_scale", 1.0), c.get("row_scales"), c.get("leak")) if code == 0 else (None, None, True)
                steps.append({"p": q, "mass_flow": m, "drift": drift, "stalled": stalled, "settled": None, "passes": 1,
                              "start": start[0] if start else None, "code": code})
                print(d, "throttle", k, "p", round(q, 1), "mass flow", m, "drift", drift, "stalled", stalled, flush=True)
                json.dump({"steps": steps, "stall_pressure": None}, open(os.path.join(d, "search.json"), "w"))
                progress("throttle", case=d, step=k, pressure=q, mass_flow=m, drift=drift, stalled=stalled)
                if stalled:
                    break
                carry(d, "restart", d, "step%d" % k)
                starts.append((q, "step%d" % k))
                q, dq, k = q + dq, min(1.5 * dq, c["dp_max"]), k + 1
            start = start_for(starts, p)
            if start:
                carry(d, start[1], d, "initial")
            base = ramped(outlet((final or hot) if start else base, p), start[0] if start else None, p, c.get("ramp_outlet", 0))
        elif final is not None and (warm or seeded):
            base = final  # an outlet-pressure case continued from a solution (the previous case's, or its same-mesh one) settles at once
        if not c.get("target") and not resume and not warm and not seeded and not steps and first is None and c.get("first_order"):
            # a cold blade row runs first order through its rotation ramp, then second order on from that solution
            first = first_order(d, base, c["first_order"])
            if first == 0:
                carry(d, "first", d, "initial")
                with open(os.path.join(d, "warm.cfg")) as fh:
                    base = fh.read() if p is None else outlet(fh.read(), p)
        if final is not None and not c.get("target") and not resume and not warm and not seeded and not steps:
            # a cold case goes on at second order at the start relaxation (from its first-order solution, else from rest
            # through its rotation ramp), then settles from that solution; from the first-order one if that step diverged
            relax_step, _ = solve(d, iters(base, c.get("start_relax_iterations", 1500)) if first == 0 else base, "step.cfg")
            if relax_step == 0:
                if c.get("retain_stage_states"):
                    carry(d, "restart", d, "relax")
                carry(d, "restart", d, "initial")
            if relax_step == 0 or first == 0:
                base = final if p is None else outlet(final, p)
        if unresolved:
            code, attempt = 5, 0
        elif resume and (not has(d, resume) or not has(d, "initial")):
            code, attempt = 4, 0  # no solution to continue from
        elif c.get("target") and not any(not s["stalled"] for s in steps):
            code, attempt = 3, 0  # the passage stalled at every back pressure tried
        elif c.get("fixed") and steps and not any(not s["stalled"] for s in steps):
            code, attempt = 3, 0  # every throttle step stalled: nothing to hold the pressure from
        elif relax_step not in (None, 0) and first != 0:
            code, attempt = relax_step, 0  # no start-up solution to settle from
        else:
            code, attempt = solve(d, base, "run.cfg", c.get("settle_stop"), c.get("terminal_identity"))
        corrections = []
        if c.get("target") and code == 0:
            # a settled step still moves a little over a long run: the final solve is held on the target with the
            # characteristic's slope from the settled steps, starting each correction from the last long run
            n_long = int(re.search(r"^(?:OUTER_)?ITER= *([0-9]+)", base, re.M).group(1))
            for _ in range(c.get("final_corrections", 2)):
                m, drift, stalled = flow(d, c.get("outlet_scale", 1.0), c.get("row_scales"), c.get("leak"))
                corrections.append({"p": p, "mass_flow": m, "drift": drift, "stalled": stalled})
                if stalled or abs(m - target) <= band:
                    break
                good = sorted((s for s in steps if s["settled"] and not s["stalled"]), key=lambda s: abs(s["p"] - p))[:2]
                if len(good) < 2 or good[0]["p"] == good[1]["p"] or good[0]["mass_flow"] == good[1]["mass_flow"]:
                    break
                slope = (good[0]["mass_flow"] - good[1]["mass_flow"]) / (good[0]["p"] - good[1]["p"])
                p_new = min(max(p + (target - m) / slope, 0.97 * p), 1.03 * p)
                if p_stall is not None:
                    p_new = min(p_new, held())
                if abs(p_new - p) <= 1e-6 * p:
                    break
                prior_terminal = TERMINALS.get(d)
                corrected = iters(ramped(outlet(final or hot, p_new), p, p_new, c.get("ramp_outlet", 0)), max(n_long // 2, 1))
                inputs = (c.get("outlet_scale", 1.0), c.get("row_scales"), c.get("leak"))
                trial = try_correction(d, inputs, target, m, corrected, c.get("settle_stop"), c.get("terminal_identity"))
                corrections[-1]["trial"] = {"p": p_new, **trial}
                if not trial["accepted"]:
                    if prior_terminal is not None:
                        TERMINALS[d] = prior_terminal
                    else:
                        TERMINALS.pop(d, None)
                    break
                p, attempt = p_new, trial["retries"]
        shutil.rmtree(os.path.join(d, "kept"), ignore_errors=True)
        for f in os.listdir(d):
            if re.fullmatch(r"(step[0-9]+|seed|first)(_[0-9]+)?[.]dat", f) and not (
                c.get("retain_stage_states") and re.fullmatch(r"first(_[0-9]+)?[.]dat", f)
            ):
                os.remove(os.path.join(d, f))
        if c.get("fields"):
            reduce_fields(d)
        endpoint = {}
        if "hub_injection" in cfg:
            from su2_leak_endpoint import capture
            measured = (capture(d, cfg["hub_injection"]) if code == 0 and not unresolved else
                        {"status": "unavailable", "reason": "no successful terminal solve"})
            endpoint["hub_injection_endpoint"] = {**measured, "solve_key": c["hub_injection_key"]}
        json.dump({"code": code, "seconds": round(time.time() - t0, 1), "warm": warm or bool(resume) or seeded, "resume": resume,
                   **endpoint,
                   "same_mesh": seeded, "first_order": first,
                   **({"retained_states": [name for name in ("first", "relax", "restart") if has(d, name)]}
                      if c.get("retain_stage_states") else {}),
                   "ranks": int(ranks), "retries": attempt, "cfl_scale": 0.5 ** attempt, "outlet_pressure": p, "steps": steps,
                   "corrections": corrections, "stall_pressure": p_stall,
                   **({"trial_occurrence": evidence["occurrence"]} if evidence else {}),
                   **({"unresolved": unresolved} if unresolved else {}),
                   **({"final": {"start_relax_step": relax_step}} if final is not None else {}),
                   **({"terminal_admission": {**TERMINALS[d], "outlet_pressure": p}} if c.get("terminal_identity") and d in TERMINALS else {}),
                   **({"settle_stops": list(STOPS)} if c.get("settle_stop") else {})},
                  open(os.path.join(d, "done.json"), "w"))
        progress("case_complete", case=d, code=code, retries=attempt)
        print(d, "exit", code, "retries", attempt, round(time.time() - t0, 1), "s", flush=True)
        if unresolved:
            prev, prev_p = None, None
            continue
        prev_p = p if p is not None else c.get("p_out")
    else:
        done = os.path.join(d, "done.json")
        prev_p = (json.load(open(done)).get("outlet_pressure") if os.path.exists(done) else None) or c.get("p_out")
    prev = d
progress("complete")
'''

ALLRUN = """set -e
cd /case
export OMPI_ALLOW_RUN_AS_ROOT=1 OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 OMPI_MCA_osc=pt2pt OMP_NUM_THREADS=1{shm}
export OPENCAD_RANKS={ranks}
python3 drive.py > log.drive 2>&1
"""
LOCAL_SHM = " OMPI_MCA_btl_vader_backing_directory=/tmp"  # Apple container's /dev/shm is too small; a Linux node's is sized by the runner


# --------------------------------------------------------------------------------------------------------------- results


def cascade_surface_criteria(cfg: str) -> tuple[bool, int, int, float]:
    """Read the stationary cascade stop policy from the applied deck."""
    required = {"GRID_MOVEMENT", "MARKER_ANALYZE", "MARKER_MONITORING", "MARKER_ISOTHERMAL", "MARKER_HEATFLUX",
                "CONV_FIELD", "CONV_STARTITER", "CONV_CAUCHY_ELEMS", "CONV_CAUCHY_EPS"}
    settings = {}
    for line in cfg.splitlines():
        key, sep, value = line.partition("%")[0].partition("=")
        key = key.strip()
        if sep and key in required:
            if key in settings:
                raise ValueError(f"duplicate surface convergence setting {key}")
            settings[key] = value.strip()

    def group(key):
        return [part.strip() for part in settings.get(key, "").strip("() ").split(",")]

    hot = "MARKER_ISOTHERMAL" in settings
    wall = group("MARKER_ISOTHERMAL" if hot else "MARKER_HEATFLUX")
    names = ["SURFACE_MASSFLOW", "FORCE_X", "FORCE_Y"] + (["TOTAL_HEATFLUX"] if hot else [])
    if (settings.get("GRID_MOVEMENT", "NONE") != "NONE" or group("MARKER_ANALYZE") != ["outlet"]
            or group("MARKER_MONITORING") != ["blade"] or group("CONV_FIELD") != names
            or hot == ("MARKER_HEATFLUX" in settings) or len(wall) != 2 or wall[0] != "blade"):
        raise ValueError("surface convergence requires the outlet flow, blade force and the configured wall heat")
    temperature_or_flux = float(wall[1])
    start = int(settings.get("CONV_STARTITER", ""))
    window = int(settings.get("CONV_CAUCHY_ELEMS", ""))
    epsilon = float(settings.get("CONV_CAUCHY_EPS", ""))
    if (not math.isfinite(temperature_or_flux) or (temperature_or_flux <= 0 if hot else temperature_or_flux != 0)
            or start < 0 or window < 1 or not math.isfinite(epsilon) or epsilon <= 0):
        raise ValueError("invalid stationary cascade wall or convergence limits")
    return hot, start, window, epsilon


def cascade_surface_report(log: str, history: dict[str, np.ndarray], *, isothermal: bool,
                           criteria: tuple[int, int, float], terminal_only: bool = False) -> dict[str, Any]:
    """Check the requested window and SU2's individual, full-precision pass marks at the returned update."""
    start, window, epsilon = criteria
    number = r"(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
    logged_start = re.search(r"Begin convergence monitoring at iteration (\d+)", log)
    logged_window = re.search(r"Number of Cauchy elements:\s*(\d+)", log)
    logged_epsilon = re.search(rf"Cauchy series min\. value:\s*({number})", log)
    policy_matches = bool(logged_start and int(logged_start[1]) == start and logged_window and int(logged_window[1]) == window
                          and logged_epsilon and math.isclose(float(logged_epsilon[1]), epsilon, rel_tol=5.1e-6))
    indices = np.asarray(history.get("Inner_Iter", []))
    last = float(indices[-1]) if len(indices) else math.nan
    contiguous = bool(len(indices) == 1) if terminal_only else np.array_equal(indices, np.arange(len(indices)))
    eligible = bool(policy_matches and contiguous and math.isfinite(last) and last.is_integer() and last >= max(start, window))
    summary = log.rpartition("Solver Exit")[2] if "Solver Exit" in log else ""
    fields = {}
    names = ("Avg_Massflow", "CFx", "CFy", "HF") if isothermal else ("Avg_Massflow", "CFx", "CFy")
    for name in names:
        label = f"Cauchy[{name}]"
        rows = re.findall(rf"(?m)^\|\s*{re.escape(label)}\s*\|\s*({number})\s*\|\s*<\s*({number})\s*\|\s*(Yes|No)\s*\|", summary)
        values = history.get(label, [])
        value = float(values[-1]) if len(values) else math.nan
        matched = (len(values) == len(indices) and len(rows) == 1 and math.isfinite(value) and value >= 0
                   and math.isclose(value, float(rows[0][0]), rel_tol=5.1e-6)
                   and math.isclose(float(rows[0][1]), epsilon, rel_tol=5.1e-6))
        # The native marker resolves equality at printed precision using SU2's original binary values.
        fields[name] = {"cauchy": value if math.isfinite(value) else None, "limit": epsilon,
                        "passed": bool(matched and value <= epsilon and rows[0][2] == "Yes")}
    passed = eligible and "All convergence criteria satisfied." in summary and all(f["passed"] for f in fields.values())
    return {"passed": passed, "eligible": eligible, "matches_requested_policy": policy_matches,
            "iteration": int(last) if math.isfinite(last) else None, "fields": fields}


def read_history(path: Path) -> dict[str, np.ndarray]:
    import csv

    with path.open() as fh:
        rows = list(csv.reader(fh))
    head = [h.strip().strip('"') for h in rows[0]]
    data = np.array([[float(x) for x in r] for r in rows[1:] if len(r) == len(head)], float)
    return {h: data[:, i] for i, h in enumerate(head)} if len(data) else {}


def _terminal_monitors(path: Path, history: dict[str, np.ndarray], policy: dict[str, Any]) -> dict[str, np.ndarray]:
    """Reduce the five single-row native monitors only from a complete, unambiguous final CSV."""
    import csv

    totals = ("TotPressureIn_1", "TotPressureOut_1", "TotTemperatureIn_1", "TotTemperatureOut_1")
    mass_name, scale = policy["mass"]
    mass_column = f"{mass_name}_1"
    required = (*totals, mass_column, "AbsFlowAngleOut_1", "Inner_Iter", "rms[Rho]")
    with path.open() as stream:
        reader = csv.reader(stream)
        header = [name.strip().strip('"') for name in next(reader, [])]
        if any(header.count(name) != 1 or name not in history for name in required):
            return {}
        if any(len(row) != len(header) for row in reader):
            return {}
    if any(not np.isfinite(history[name]).all() for name in required) or any(np.any(history[name] <= 0) for name in totals):
        return {}
    p_in, p_out, t_in, t_out = (history[name] for name in totals)
    pr, tr = p_out / p_in, t_out / t_in
    isentropic_tr = pr ** ((policy["gamma"] - 1) / policy["gamma"])
    numerator, denominator = ((isentropic_tr - 1, tr - 1) if policy["machine"] == "compressor"
                              else (1 - tr, 1 - isentropic_tr))
    return {"total_pressure_ratio": pr, "total_temperature_ratio": tr,
            "isentropic_efficiency": numerator / np.where(np.abs(denominator) > 1e-12, denominator, 1e-12),
            "mass_flow": np.abs(history[mass_column]) * scale, "exit_flow_angle": history["AbsFlowAngleOut_1"]}


def _check_cascade_surface(path: Path) -> None:
    """Check SU2's numbered point-packed line zones without allocating the field arrays."""
    variables = 0
    saw_zone = False
    with path.open("rb") as stream:
        for line in stream:
            if line.startswith(b"VARIABLES"):
                variables = len(re.findall(rb'"[^"]+"', line))
            elif line.startswith(b"ZONE"):
                header = re.match(rb"ZONE\s+NODES=\s*(\d+),\s*ELEMENTS=\s*(\d+)\b.*\bZONETYPE=FELINESEG\b", line)
                if not header or not variables:
                    raise ValueError(f"invalid native cascade surface header in {path.name}")
                nodes, edges = map(int, header.groups())
                if min(nodes, edges) < 1:
                    raise ValueError(f"empty native cascade surface zone in {path.name}")
                for _ in range(nodes):
                    if len(stream.readline().split()) != variables:
                        raise ValueError(f"incomplete native cascade surface point in {path.name}")
                for _ in range(edges):
                    face = stream.readline()
                    vertices = face.split()
                    # A write cut inside the second ID can still leave two valid-looking integers.
                    if (not face.endswith(b"\n") or len(vertices) != 2
                            or any(not v.isdigit() or not 1 <= int(v) <= nodes for v in vertices)):
                        raise ValueError(f"incomplete native cascade surface face in {path.name}")
                saw_zone = True
            elif saw_zone and line.strip() and not line.startswith(b"TITLE"):
                raise ValueError(f"unexpected records after native cascade surface zone in {path.name}")
    if not saw_zone:
        raise ValueError(f"missing native cascade surface zone in {path.name}")


def cascade_surface_samples(directory: Path, interval: int, history: dict[str, np.ndarray] | None = None) -> list[str]:
    """Required samples for the surviving native invocation. SU2 numbers steady output by zero-based inner index."""
    if history is None:
        history = read_history(directory / "history.csv")
    indices = history.get("Inner_Iter", [])
    if len(indices) == 0 or not np.array_equal(indices, np.arange(len(indices))):
        raise ValueError("cascade surface samples require consecutive native inner indices beginning at zero")
    end = len(indices) - 1
    names = [f"surface_flow_{i:06d}.dat" for i in [*range(interval, end, interval), end]]
    for name in names:
        if not (directory / name).is_file() or (directory / name).stat().st_size == 0:
            raise ValueError(f"missing or empty requested cascade surface {name}")
        _check_cascade_surface(directory / name)
    if _file_hash(directory / names[-1]) != _file_hash(directory / "surface_flow.dat"):
        raise ValueError("terminal numbered cascade surface differs from surface_flow.dat")
    return names


def _job_number(path: Path, stem: str) -> int | None:
    m = re.fullmatch(re.escape(stem) + r"_([0-9]+)" + re.escape(path.suffix), path.name)
    return int(m.group(1)) if m else None


def held_history(cdir: Path) -> dict[str, np.ndarray]:
    """A held case's history over its whole held run: each finished job's (history_<n>.csv, kept when the next job continued
    it) and the last job's, in order, on the columns they share (SU2 numbers each job's iterations from 0)."""
    parts = sorted((p for p in cdir.glob("history_*.csv") if _job_number(p, "history") is not None), key=lambda p: _job_number(p, "history"))
    hs = [h for h in (read_history(p) for p in [*parts, cdir / "history.csv"] if p.exists()) if h]
    if not hs:
        return {}
    return {k: np.concatenate([h[k] for h in hs]) for k in hs[-1] if all(k in h for h in hs)}


def keep_job(cdir: Path) -> int:
    """A held case's finished job, kept under its number before the next job continues it (history_<n>.csv, result_<n>.json,
    done_<n>.json, log_<n>.su2); returns n."""
    n = 1 + sum(1 for p in cdir.glob("history_*.csv") if _job_number(p, "history") is not None)
    for name in ("history.csv", "result.json", "done.json", "log.su2"):
        if (cdir / name).exists():
            (cdir / name).replace(cdir / f"{Path(name).stem}_{n}{Path(name).suffix}")
    return n


SAME_MESH = "same-mesh"  # beside the levels: a remeshed level's last solutions, kept until its new key has a result


def solution_fields(cfg: str) -> list[str]:
    """The configuration lines that decide which fields a solution file holds (the turbulence and transition models)."""
    return [ln.strip() for ln in cfg.splitlines() if re.match(r"KIND_(TURB|TRANS)_MODEL=", ln)]


def solution_files(d: Path, stem: str = "restart") -> list[Path]:
    """Canonical solution files. SU2 pads iteration numbers to at least six digits and writes zone indices unpadded."""
    if not d.is_dir():
        return []
    zone_name = re.compile(re.escape(stem) + r"_(0|[1-9][0-9]{0,4})\.dat")
    files = []
    for p in d.iterdir():
        zone = zone_name.fullmatch(p.name)
        # The zone count is an unsigned short, so the last possible zero-based index is 65534.
        if (p.name == f"{stem}.dat" or (zone and int(zone[1]) < 65535)) and p.is_file():
            files.append(p)
    return sorted(files)


def solution_hash(files: list[Path]) -> str:
    """One solution file's SHA-256; a multizone solution's over its files' names and SHA-256s."""
    if len(files) == 1:
        return _file_hash(files[0])
    h = hashlib.sha256()
    for p in files:
        h.update(p.name.encode() + b"\0" + bytes.fromhex(_file_hash(p)))
    return h.hexdigest()


def copy_solution(files: list[Path], dest: Path, stem: str, *, move: bool = False) -> list[Path]:
    """A solution's files under another name in dest (restart_1.dat as <stem>_1.dat), copied or moved."""
    out = []
    for p in files:
        target = dest / (stem + re.search(r"(_[0-9]+)?[.]dat$", p.name).group(0))
        if move:
            p.replace(target)
        else:
            shutil.copyfile(p, target)
        out.append(target)
    return out


def stash_solutions(ldir: Path, dest: Path, cases: set[str]) -> list[str]:
    """Before a level's stale files go for a new mesh: each named case's last solution (restart.dat, or one per zone) moved to
    dest/<case>/ with source.json (the old mesh.su2's SHA-256 and key, the solve's key, held iterations, settled flag, outlet
    pressure and solution fields), so a new key on byte-identical mesh bytes can start from it. Returns the cases kept."""
    meta, kept = load_json(ldir / "mesh.json"), []
    mesh_sha256 = _file_hash(ldir / "mesh.su2")
    for name in sorted(cases):
        cdir = ldir / name
        files = solution_files(cdir)
        if not files or not all((cdir / f).exists() for f in ("result.json", "case.cfg")):
            continue
        res, d = load_json(cdir / "result.json"), dest / name
        target = solved_target(ldir, name, res)
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        copy_solution(files, d, "restart", move=True)
        dump_json(d / "source.json", {"mesh_sha256": mesh_sha256, "mesh_key": meta.get("key"), "key": res.get("hash"),
                                      "image_digest": res.get("image_digest"), "iterations": res.get("iterations"), "settled": bool((res.get("settle") or {}).get("settled")),
                                      "outlet_pressure": res.get("outlet_pressure"),
                                      "fields": solution_fields((cdir / "case.cfg").read_text()),
                                      **({"target": target} if target is not None else {})})
        kept.append(name)
    return kept


def solved_target(ldir: Path, name: str, res: dict[str, Any]) -> float | None:
    """The passage mass flow a solved case searched for (its solve key does not hold it): its result's, else its level's
    cases.json's (the driver's input); None for a case at an outlet pressure, or when neither records one."""
    if res.get("target", res.get("diagnostic_target")) is not None:
        return float(res.get("target", res.get("diagnostic_target")))
    entry = next((c for c in load_json(ldir / "cases.json").get("cases", []) if c.get("dir") == name), {}) \
        if (ldir / "cases.json").exists() else {}
    target = entry.get("target", entry.get("diagnostic_target"))
    return float(target) if target is not None else None


def drop_stash(dest: Path) -> None:
    """A stashed solution no longer needed, and its level's and the stash's directories once empty."""
    shutil.rmtree(dest, ignore_errors=True)
    for d in (dest.parent, dest.parent.parent):
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()


# order 063's settle test of a held run (D68): each monitor's change per 1,000 iterations, and between its last two jobs the
# reduced efficiency and total-pressure ratio
SETTLE_PER_1000 = {"isentropic_efficiency": 1e-5, "total_pressure_ratio": 5e-5, "total_temperature_ratio": 1e-5, "mass_flow": 1e-3}
SETTLE_JOBS = 5e-5
# order 105's settle stop: the driver stops a final solve once every monitor's window mean holds (the driver's settled_at)
# and the density residual's window mean lies `drop` decades under the case's peak since its cold start (D118): Rotor 37
# level 1 settled 5.2 decades under its first-order start's peak (105's c2), a carried level 0.8 5.3 (d2), Stage 35's first
# zone 3.5 (g2), while d1's limit cycle, which the scalars alone passed, sat 2.3 under
SETTLE_STOP = {"window": 1000, "hits": 3, "noise": 0.5, "every": 100, "start": 2000, "drop": 3.0}
SETTLE_STOP_BOUNDS = {**SETTLE_PER_1000, "exit_flow_angle": 0.01, "defect_mass": 1e-5, "defect_total_enthalpy": 1e-5,
                      "defect_axial_momentum": 1e-5, "defect_tangential_momentum": 1e-5}


def settle_stop(sim: Any, rows: list[dict[str, Any]], gs: dict[str, float], inlet_flow: bool) -> dict[str, Any] | None:
    """The driver's settle stop for a passage's final solves (settings.settle_stop: true, or a mapping overriding window, hits,
    noise, every, start and drop), None when off. It reads the history while SU2 runs and stops the solve once each monitor's
    mean over the last window differs from the window before by less than the larger of its bound per 1,000 iterations
    (SETTLE_PER_1000, 0.01 deg of exit flow angle, 1e-5 of each mixing-plane flux defect) times window / 1,000 and noise times
    its standard deviation over that window, and the RMS density residual's mean over that window (a stage's first zone) lies
    drop decades (3; 0 turns it off) under its peak since the case's cold start in this driver run, at `hits` checks in a row.
    The annulus mass flow is the first row's inlet flow (inlet_flow: a stage or a hub leak) or the last row's outlet flow, as
    the reduction counts it."""
    raw = sim.settings.get("settle_stop")
    if not raw:
        return None
    if isinstance(raw, str):
        over = json.loads(raw)
        if not isinstance(over, dict):
            raise ValueError(f"settle_stop JSON string must decode to a mapping, not {over!r}")
    else:
        over = raw if isinstance(raw, dict) else {}
    unknown = set(over) - set(SETTLE_STOP)
    if unknown:
        raise ValueError(f"settle_stop takes {sorted(SETTLE_STOP)}, not {sorted(unknown)}")
    stop = {**SETTLE_STOP, **{k: type(SETTLE_STOP[k])(v) for k, v in over.items()}}
    if stop["window"] < 100 or stop["hits"] < 1 or stop["noise"] < 0 or stop["every"] < 1 or stop["drop"] < 0:
        raise ValueError(f"settle_stop needs window >= 100, hits >= 1, noise >= 0, every >= 1 and drop >= 0, not {stop}")
    counts = [int(r["blade_count"]) for r in rows] or [1]
    machine = str(sim.settings.get("machine", "compressor" if rows else "turbine"))
    return {**stop, "bounds": SETTLE_STOP_BOUNDS, "rows": counts, "gamma": gs["gamma"], "machine": machine,
            "mass": ["MassFlowIn", counts[0]] if inlet_flow else ["MassFlowOut", counts[-1]]}


def iterative_change(y: np.ndarray) -> dict[str, Any]:
    """How a monitor still moves at the end of a run: ten window means, the last window's change per 1,000 iterations, and the
    remaining change to its limit wherever the run identifies one: Aitken's delta-squared on the last three window means
    (their differences of one sign, shrinking by q < 0.95) and an exponential fit over the last half (its time constant
    under the half run, its residual under a tenth of the change it extrapolates)."""
    import warnings

    from scipy.optimize import curve_fit

    n = len(y)
    w = n // 10
    means = [float(y[i * w:(i + 1) * w].mean()) for i in range(10)]
    d0, d1, d2 = means[7] - means[6], means[8] - means[7], means[9] - means[8]
    out: dict[str, Any] = {"window": w, "means": means, "change_per_1000": d2 * 1000 / w, "last": float(y[-1]),
                           "one_sign": bool(np.sign(d0) == np.sign(d1) == np.sign(d2) != 0)}
    q = d2 / d1 if d1 else None
    if q is not None and 0 < q < 1:
        out["aitken"] = {"q": q, "limit": means[9] + d2 * q / (1 - q), "identifiable": out["one_sign"] and q < 0.95}
    x = np.arange(n, dtype=float)
    half = slice(n // 2, n)
    try:
        y0, y1 = float(y[half][0]), float(y[-1])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            p, _ = curve_fit(lambda t, a, b, tau: a + b * np.exp(-(t - n / 2) / tau), x[half], y[half], p0=(y1 + (y1 - y0), y0 - y1, n / 4),
                             maxfev=20000)
            if p[2] > 0:
                rms = float(np.sqrt(np.mean((y[half] - (p[0] + p[1] * np.exp(-(x[half] - n / 2) / p[2]))) ** 2)))
                out["exponential"] = {"limit": float(p[0]), "tau": float(p[2]), "rms_residual": rms,
                                      "identifiable": bool(p[2] < n / 2 and rms < 0.1 * abs(float(p[0]) - y0))}
    except (RuntimeError, ValueError):
        pass
    out["remaining"] = [float(r["limit"] - out["last"]) for r in (out.get("aitken"), out.get("exponential")) if r and r["identifiable"]]
    return out


# D76: a held monitor's oscillation is sought in its last half's OSC_MEAN-iteration means; it is identified when that half holds
# OSC_CYCLES of its periods and its sinusoid explains OSC_FIT of their variance about a quadratic trend
OSC_MEAN = 50
OSC_CYCLES = 4.0
OSC_FIT = 0.5


def oscillation(y: np.ndarray) -> dict[str, Any]:
    """A held monitor's oscillation (D76): over the run's last half, the OSC_MEAN-iteration means less a quadratic trend, and
    the frequency of their spectrum's peak refined to the sinusoid that fits them best. Identified when the last half holds at
    least OSC_CYCLES of its periods and that sinusoid explains at least OSC_FIT of the detrended variance. Its period
    (iterations) and the half peak-to-peak of the run's last period."""
    n = len(y)
    m = y[n // 2:][: (n - n // 2) // OSC_MEAN * OSC_MEAN].reshape(-1, OSC_MEAN).mean(axis=1)
    if len(m) < 4 * OSC_CYCLES:
        return {"identified": False}
    t = np.arange(len(m), dtype=float)
    det = m - np.polyval(np.polyfit(t, m, 2), t)
    var = float(np.sum((det - det.mean()) ** 2))
    if not var > 0:
        return {"identified": False}
    k = 1 + int(np.argmax(np.abs(np.fft.rfft(det * np.hanning(len(det))))[1:]))
    fit, cycles = -math.inf, float(k)
    for c in np.linspace(max(k - 0.5, 0.5), k + 0.5, 101):
        w = 2 * math.pi * c / len(m)
        basis = np.column_stack([np.sin(w * t), np.cos(w * t), np.ones_like(t)])
        r = det - basis @ np.linalg.lstsq(basis, det, rcond=None)[0]
        if 1 - float(r @ r) / var > fit:
            fit, cycles = 1 - float(r @ r) / var, float(c)
    period = round(OSC_MEAN * len(m) / cycles)
    return {"identified": bool(cycles >= OSC_CYCLES and fit >= OSC_FIT), "period": period, "cycles": cycles, "fit": fit,
            "half_ptp": float(np.ptp(y[-period:])) / 2}


def period_change(y: np.ndarray, period: int) -> dict[str, Any]:
    """iterative_change's measures on a held oscillation's one-period means (D76): the run cut into whole periods from its end;
    the last mean's change from the one before, per 1,000 iterations; the remaining change from the last mean to the limit
    wherever the means identify one: Aitken's delta-squared on the last four means (their differences of one sign, shrinking
    by q < 0.95) and an exponential fit over the means in the run's last half (its time constant under the half run, its
    residual under a tenth of the change it extrapolates)."""
    import warnings

    from scipy.optimize import curve_fit

    n, k = len(y), len(y) // period
    means = y[n - k * period:].reshape(k, period).mean(axis=1)
    x = n - k * period + period * (np.arange(k) + 0.5)
    d0, d1, d2 = np.diff(means[-4:])
    out: dict[str, Any] = {"period": period, "means": means.tolist(), "change_per_1000": float(d2) * 1000 / period, "last": float(y[-1]),
                           "period_mean": float(means[-1]), "one_sign": bool(np.sign(d0) == np.sign(d1) == np.sign(d2) != 0)}
    q = d2 / d1 if d1 else None
    if q is not None and 0 < q < 1:
        out["aitken"] = {"q": float(q), "limit": float(means[-1] + d2 * q / (1 - q)), "identifiable": out["one_sign"] and q < 0.95}
    half = x >= n / 2
    if half.sum() >= 4:
        xs, ys = x[half], means[half]
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                p, _ = curve_fit(lambda t, a, b, tau: a + b * np.exp(-(t - xs[0]) / tau), xs, ys,
                                 p0=(ys[-1] + (ys[-1] - ys[0]), ys[0] - ys[-1], n / 4), maxfev=20000)
            if p[2] > 0:
                rms = float(np.sqrt(np.mean((ys - (p[0] + p[1] * np.exp(-(xs - xs[0]) / p[2]))) ** 2)))
                out["exponential"] = {"limit": float(p[0]), "tau": float(p[2]), "rms_residual": rms,
                                      "identifiable": bool(p[2] < n / 2 and rms < 0.1 * abs(float(p[0]) - float(ys[0])))}
        except (RuntimeError, ValueError):
            pass
    out["remaining"] = [float(r["limit"] - out["period_mean"]) for r in (out.get("aitken"), out.get("exponential")) if r and r["identifiable"]]
    return out


def settle(hist: dict[str, np.ndarray], final: dict[str, float] | None = None, previous: dict[str, float] | None = None,
           previous_end: int | None = None) -> dict[str, Any]:
    """Whether a held run has settled (order 063's test): over the whole held run, each monitor's change per 1,000 iterations
    over its last tenth and every identifiable remaining change lie below its bound (efficiency 1e-5, total-pressure ratio
    5e-5, total-temperature ratio 1e-5, annulus mass flow 1e-3 kg/s); and once the run spans two jobs, the reduced efficiency
    and total-pressure ratio (final) moved less than 5e-5 from the job before (previous). With one job that check is open
    (last_jobs_within None). A monitor holding an identifiable oscillation (D76) is judged on its one-period means instead
    (period_change), its last period's half peak-to-peak recorded as u_oscillation; when the job before ended at held
    iteration previous_end, its change between the jobs is that of its period means at the two ends, scaled to the reduced
    value."""
    monitors, within = {}, True
    for q, bound in SETTLE_PER_1000.items():
        y = np.asarray(hist.get(q, []), float)
        if len(y) < 100 or not np.isfinite(y).all():
            monitors[q] = {"iterations": len(y), "bound_per_1000": bound, "within": False}
            within = False
            continue
        osc = oscillation(y)
        a = period_change(y, osc["period"]) if osc["identified"] else iterative_change(y)
        ok = abs(a["change_per_1000"]) < bound and all(abs(r) < bound for r in a["remaining"])
        monitors[q] = {"last": a["last"], "change_per_1000": a["change_per_1000"], "remaining": a["remaining"], "aitken": a.get("aitken"),
                       "exponential": a.get("exponential"), "bound_per_1000": bound, "within": ok, "oscillation": osc}
        if osc["identified"]:
            monitors[q] |= {"period_mean": a["period_mean"], "u_oscillation": osc["half_ptp"]}
        within &= ok
    jobs = None
    if final and previous:
        jobs = {}
        for q in ("isentropic_efficiency", "total_pressure_ratio"):
            y, osc = np.asarray(hist.get(q, []), float), (monitors[q].get("oscillation") or {})
            if osc.get("identified") and previous_end is not None and osc["period"] <= previous_end < len(y) and y[-1]:
                p = osc["period"]
                jobs[q] = float((y[-p:].mean() - y[previous_end - p:previous_end].mean()) * final[q] / y[-1])
            else:
                jobs[q] = float(final[q] - previous[q])
    jobs_ok = None if jobs is None else all(abs(x) < SETTLE_JOBS for x in jobs.values())
    return {"monitors": monitors, "monitors_within": bool(within), "last_jobs_change": jobs, "last_jobs_within": jobs_ok,
            "settled": bool(within and jobs_ok is not False), "iterations": len(np.asarray(hist.get("mass_flow", [])))}


RESTART_MAGIC = 535532


def read_restart(path: Path) -> tuple[list[str], np.ndarray]:
    """An SU2 binary restart's field names and values (points x fields)."""
    import struct

    raw = Path(path).read_bytes()
    magic, nvar, npt = struct.unpack("<3i", raw[:12])
    if magic != RESTART_MAGIC:
        raise ValueError(f"{path}: not an SU2 binary restart")
    names = [raw[20 + 33 * k:20 + 33 * (k + 1)].split(b"\0")[0].decode() for k in range(nvar)]
    return names, np.frombuffer(raw, "<f8", count=nvar * npt, offset=20 + 33 * nvar).reshape(npt, nvar).copy()


def write_restart(path: Path, names: list[str], vals: np.ndarray) -> None:
    import struct

    npt, nvar = vals.shape
    Path(path).write_bytes(struct.pack("<5i", RESTART_MAGIC, nvar, npt, 0, 0) + b"".join(n.encode().ljust(33, b"\0") for n in names)
                           + np.ascontiguousarray(vals, "<f8").tobytes())


def restart_primitive_fields(path: Path, points: np.ndarray, gs: dict[str, float]) -> dict[str, np.ndarray]:
    """Primitive fields reconstructed from SU2's native conservative restart at the mesh nodes."""

    names, values = read_restart(path)
    if len(values) != len(points):
        raise ValueError(f"{path}: restart has {len(values)} points, mesh has {len(points)}")
    index = {name: k for k, name in enumerate(names)}
    required = ("Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy")
    missing = [name for name in required if name not in index]
    if missing:
        raise ValueError(f"{path}: native restart lacks {', '.join(missing)}")
    rho = values[:, index["Density"]]
    momentum = np.column_stack([values[:, index[f"Momentum_{axis}"]] for axis in "xyz"])
    velocity = momentum / rho[:, None]
    speed2 = np.einsum("ij,ij->i", velocity, velocity)
    pressure = (float(gs["gamma"]) - 1.0) * (values[:, index["Energy"]] - 0.5 * rho * speed2)
    temperature = pressure / (rho * float(gs["R"]))
    if not all(np.isfinite(field).all() for field in (rho, momentum, velocity, pressure, temperature)):
        raise ValueError(f"{path}: native station fields are nonfinite")
    if np.any(rho <= 0) or np.any(pressure <= 0) or np.any(temperature <= 0):
        raise ValueError(f"{path}: native station fields have nonpositive density, pressure or temperature")
    return {
        "Density": rho,
        "Momentum_x": momentum[:, 0],
        "Momentum_y": momentum[:, 1],
        "Momentum_z": momentum[:, 2],
        "Energy": values[:, index["Energy"]],
        "Pressure": pressure,
        "Temperature": temperature,
        "Velocity_x": velocity[:, 0],
        "Velocity_y": velocity[:, 1],
        "Velocity_z": velocity[:, 2],
        "x": points[:, 0],
        "y": points[:, 1],
        "z": points[:, 2],
    }


def conservative_station_average(
    points: np.ndarray,
    faces: np.ndarray,
    fields: dict[str, np.ndarray],
    gs: dict[str, float],
    axis: np.ndarray,
    origin: np.ndarray,
) -> dict[str, Any]:
    """Mass-flux reduction of one exact internal face layer from native conservative node fields."""

    faces = np.asarray(faces, dtype=np.int64)
    if faces.ndim != 2 or faces.shape[1] not in (3, 4) or not len(faces):
        raise ValueError("an interior station needs triangular or quadrilateral faces")
    xyz = np.asarray(points, float)[faces]
    if faces.shape[1] == 4:
        area_vectors = 0.5 * np.cross(xyz[:, 2] - xyz[:, 0], xyz[:, 3] - xyz[:, 1])
    else:
        area_vectors = 0.5 * np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
    a = np.asarray(axis, float)
    a /= np.linalg.norm(a)
    area_vectors *= np.where(area_vectors @ a < 0, -1.0, 1.0)[:, None]
    area = np.linalg.norm(area_vectors, axis=1)
    if np.any(area <= 0):
        raise ValueError("interior station has a zero-area face")
    rho = np.asarray(fields["Density"])[faces].mean(axis=1)
    momentum = np.column_stack([
        np.asarray(fields[f"Momentum_{component}"])[faces].mean(axis=1) for component in "xyz"
    ])
    energy = np.asarray(fields["Energy"])[faces].mean(axis=1)
    velocity = momentum / rho[:, None]
    speed2 = np.einsum("ij,ij->i", velocity, velocity)
    pressure = (float(gs["gamma"]) - 1.0) * (energy - 0.5 * rho * speed2)
    temperature = pressure / (rho * float(gs["R"]))
    total_temperature = temperature + speed2 / (2.0 * float(gs["cp"]))
    total_pressure = pressure * (total_temperature / temperature) ** (float(gs["gamma"]) / (float(gs["gamma"]) - 1.0))
    flux = np.einsum("ij,ij->i", momentum, area_vectors)
    forward = np.clip(flux, 0.0, None)
    reverse = np.clip(-flux, 0.0, None)
    weight = float(forward.sum())
    if not weight > 0:
        raise ValueError("interior station has no forward mass flux")
    center = xyz.mean(axis=1)
    radial = center - origin - np.outer((center - origin) @ a, a)
    radial_norm = np.linalg.norm(radial, axis=1)
    radial_unit = np.divide(radial, radial_norm[:, None], out=np.zeros_like(radial), where=radial_norm[:, None] > 0)
    tangential_unit = np.cross(a, radial_unit)
    exponent = (float(gs["gamma"]) - 1.0) / float(gs["gamma"])

    def mass_average(values_: np.ndarray) -> float:
        return float(np.sum(forward * values_) / weight)

    velocity_mean = np.sum(forward[:, None] * velocity, axis=0) / weight
    axial_velocity = mass_average(velocity @ a)
    radial_velocity = mass_average(np.einsum("ij,ij->i", velocity, radial_unit))
    tangential_velocity = mass_average(np.einsum("ij,ij->i", velocity, tangential_unit))
    return {
        "faces": len(faces),
        "area_m2": float(area.sum()),
        "mass_flow_per_passage_kgs": float(flux.sum()),
        "forward_mass_flow_per_passage_kgs": weight,
        "reverse_mass_flow_per_passage_kgs": float(reverse.sum()),
        "p0_pa": float((np.sum(forward * total_pressure ** exponent) / weight) ** (1.0 / exponent)),
        "t0_k": mass_average(total_temperature),
        "velocity_m_s": velocity_mean.tolist(),
        "axial_velocity_m_s": axial_velocity,
        "radial_velocity_m_s": radial_velocity,
        "tangential_velocity_m_s": tangential_velocity,
        "absolute_flow_angle_deg": math.degrees(math.atan2(tangential_velocity, axial_velocity)),
    }


def _station_performance(
    inlet: dict[str, Any], outlet: dict[str, Any], gamma: float, machine: str
) -> dict[str, Any]:
    pr = float(outlet["p0_pa"]) / float(inlet["p0_pa"])
    tr = float(outlet["t0_k"]) / float(inlet["t0_k"])
    if machine == "compressor":
        efficiency = (pr ** ((gamma - 1.0) / gamma) - 1.0) / (tr - 1.0) if tr > 1.0 else None
    else:
        denominator = 1.0 - pr ** ((gamma - 1.0) / gamma)
        efficiency = (1.0 - tr) / denominator if denominator != 0 else None
    return {
        "inlet_id": inlet["id"],
        "outlet_id": outlet["id"],
        "mass_flow_in_kgs": float(inlet["mass_flow_kgs"]),
        "mass_flow_out_kgs": float(outlet["mass_flow_kgs"]),
        "total_pressure_ratio": pr,
        "total_temperature_ratio": tr,
        "isentropic_efficiency": efficiency,
    }


def interior_observable_values(
    station_report: dict[str, Any],
    *,
    gamma: float,
    machine: str,
    inlet_scale: float,
    outlet_scale: float,
    inlet_flow: bool,
) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
    """Scored scalar values from exactly two conservative stations; diagnostic rakes are never consulted."""

    stations = list((station_report.get("conservative") or {}).get("stations") or [])
    if len(stations) != 2:
        raise ValueError("interior observable reduction requires exactly two conservative station results")
    inlet, outlet = stations
    performance = _station_performance(inlet, outlet, gamma, machine)
    efficiency = performance["isentropic_efficiency"]
    required = [
        performance["total_pressure_ratio"],
        performance["total_temperature_ratio"],
        efficiency,
        performance["mass_flow_in_kgs"],
        performance["mass_flow_out_kgs"],
        outlet.get("absolute_flow_angle_deg"),
    ]
    if any(value is None or not math.isfinite(float(value)) for value in required):
        raise ValueError("interior conservative station reduction is incomplete or nonfinite")
    selected_inlet = {
        "p0": float(inlet["p0_pa"]),
        "t0": float(inlet["t0_k"]),
        "mass_flow": float(inlet["mass_flow_kgs"]) / inlet_scale,
    }
    selected_outlet = {
        "p0": float(outlet["p0_pa"]),
        "t0": float(outlet["t0_k"]),
        "mass_flow": float(outlet["mass_flow_kgs"]) / outlet_scale,
        "angle": float(outlet["absolute_flow_angle_deg"]),
    }
    final = {
        "total_pressure_ratio": float(performance["total_pressure_ratio"]),
        "total_temperature_ratio": float(performance["total_temperature_ratio"]),
        "isentropic_efficiency": float(efficiency),
        "mass_flow": float(performance["mass_flow_in_kgs"] if inlet_flow else performance["mass_flow_out_kgs"]),
        "exit_flow_angle": selected_outlet["angle"],
    }
    return final, selected_inlet, selected_outlet


def boundary_mass_conservation(
    inlet_kgs: float, outlet_kgs: float, hub_leak_kgs: float = 0.0
) -> dict[str, float] | None:
    """Physical inlet/outlet accounting kept separate from any interior station mass reduction."""

    if not (math.isfinite(inlet_kgs) and math.isfinite(outlet_kgs) and math.isfinite(hub_leak_kgs)) or inlet_kgs <= 0:
        return None
    return {
        "inlet_kgs": inlet_kgs,
        "outlet_kgs": outlet_kgs,
        "hub_leak_kgs": hub_leak_kgs,
        "relative_balance": abs(inlet_kgs + hub_leak_kgs - outlet_kgs) / inlet_kgs,
    }


def _measurement_station_report(
    fields: dict[str, np.ndarray],
    station_geometry: dict[str, Any],
    blade_count: int,
    gs: dict[str, float],
    axis: np.ndarray,
    origin: np.ndarray,
    operator: Any,
    machine: str,
) -> dict[str, Any]:
    from opencad.sim import measurement

    sampled_stations = []
    for station in station_geometry["stations"]:
        sampled, hub, tip = measurement.sample_annular_surface(
            fields,
            np.asarray(station["nodes"], dtype=np.int64),
            operator,
            axis=axis,
            origin=origin,
            blade_count=blade_count,
            gamma=float(gs["gamma"]),
            cp=float(gs["cp"]),
        )
        reduced = measurement.reduce_rake(
            sampled,
            operator.radial_spans,
            hub,
            tip,
            gamma=float(gs["gamma"]),
            operator=operator,
        )
        sampled_stations.append({"id": station["id"], "plane_mm": float(station["plane_mm"]), **reduced})
    performance = _station_performance(
        sampled_stations[0], sampled_stations[-1], float(gs["gamma"]), machine
    )
    required = [
        performance["total_pressure_ratio"],
        performance["total_temperature_ratio"],
        performance["isentropic_efficiency"],
        *(station.get("coverage") for station in sampled_stations),
    ]
    if any(value is None or not math.isfinite(float(value)) for value in required):
        raise ValueError("measurement rake reduction is incomplete or nonfinite")
    return {
        "status": "ok",
        "operator": operator.record(),
        "stations": sampled_stations,
        "performance": performance,
    }


def rotor_station_report(
    points: np.ndarray,
    restart: Path,
    station_geometry: dict[str, Any],
    blade_count: int,
    gs: dict[str, float],
    *,
    machine: str = "compressor",
    measurement_operator: Any = None,
    strict_measurement: bool = False,
) -> dict[str, Any]:
    """Conservative exact-plane station reduction and, when requested, a registered virtual-rake reduction."""

    axis = np.asarray(station_geometry["axis"], float)
    origin = np.asarray(station_geometry["origin_m"], float)
    fields = restart_primitive_fields(restart, points, gs)
    conservative = []
    for station in station_geometry["stations"]:
        reduced = conservative_station_average(
            points, np.asarray(station["faces"], dtype=np.int64), fields, gs, axis, origin
        )
        conservative.append({
            "id": station["id"],
            "plane_mm": float(station["plane_mm"]),
            "mass_flow_kgs": abs(float(reduced["mass_flow_per_passage_kgs"])) * blade_count,
            "forward_mass_flow_kgs": float(reduced["forward_mass_flow_per_passage_kgs"]) * blade_count,
            "reverse_mass_flow_kgs": float(reduced["reverse_mass_flow_per_passage_kgs"]) * blade_count,
            **{key: value for key, value in reduced.items() if "mass_flow" not in key},
        })
    if len(conservative) < 2:
        raise ValueError("a rotor station report needs at least two interior stations")
    report: dict[str, Any] = {
        "source": {
            "kind": "su2-native-conservative-restart",
            "file": str(restart),
            "sha256": _file_hash(restart),
        },
        "conservative": {
            "stations": conservative,
            "performance": _station_performance(conservative[0], conservative[-1], float(gs["gamma"]), machine),
        },
    }
    if measurement_operator is not None:
        try:
            report["measurement"] = _measurement_station_report(
                fields,
                station_geometry,
                blade_count,
                gs,
                axis,
                origin,
                measurement_operator,
                machine,
            )
        except Exception as exc:  # noqa: BLE001 -- a diagnostic operator cannot suppress conservative/scored results
            if strict_measurement:
                raise
            report["measurement"] = {
                "status": "unavailable",
                "operator": measurement_operator.record(),
                "reason": f"{type(exc).__name__}: {exc}",
            }
    return report


def rotor_measurement_operator(planes_mm: list[float]) -> Any | None:
    """The registered exact-plane operator applicable to these single-rotor stations."""

    if not planes_mm:
        return None
    from opencad.sim import measurement

    positions = []
    for station in measurement.ROTOR37_RAKE.stations:
        match = re.search(r"\bz=([+-]?[0-9.]+)\s*mm\b", station)
        if not match:
            return None
        positions.append(float(match.group(1)))
    return measurement.ROTOR37_RAKE if planes_mm == positions else None


def carry_solution(source: Path, points: np.ndarray, out: Path, *, blade_count: int, origin: np.ndarray, axis: np.ndarray,
                   chunk: int = 1_000_000, wall_boundaries: Any = None, cell_transfer: Any = None) -> dict[str, Any]:
    """A coarser mesh's settled SU2 restart of the same passage carried to this mesh's points (m) as its start (order 063's
    method): each point takes the inverse-squared-distance mean of its 4 nearest source points, the source extended by its two
    periodic images (360/N either way about the axis through origin, m; every vector field turned with them). Every field
    but the coordinates is carried, the coordinates are this mesh's. Only a start: the solve converges from it under its own
    configuration."""
    from scipy.spatial import cKDTree

    names, vals = read_restart(source)
    ix = {n: i for i, n in enumerate(names)}
    xyz = [ix["x"], ix["y"], ix["z"]]
    vectors = [[ix[n[:-2] + "_" + c] for c in "xyz"] for n in names if n.endswith("_x") and all(n[:-2] + "_" + c in ix for c in "yz")]
    a = np.asarray(axis, float) / np.linalg.norm(axis)
    o = np.asarray(origin, float)
    k = np.array([[0.0, -a[2], a[1]], [a[2], 0.0, -a[0]], [-a[1], a[0], 0.0]])
    images, rotations = [], []
    for turn in (0.0, -2 * math.pi / blade_count, 2 * math.pi / blade_count):
        rot = np.eye(3) + math.sin(turn) * k + (1 - math.cos(turn)) * k @ k
        im = vals.copy()
        im[:, xyz] = (vals[:, xyz] - o) @ rot.T + o
        for v in vectors:
            im[:, v] = vals[:, v] @ rot.T
        images.append(im)
        rotations.append(rot)
    src = np.vstack(images)
    tree = cKDTree(src[:, xyz])
    target = np.asarray(points, float)
    carried = np.empty((len(target), len(names)))
    nearest = np.empty(len(target))
    for lo in range(0, len(target), chunk):
        d, idx = tree.query(target[lo:lo + chunk], k=4)
        w = 1.0 / np.maximum(d, 1e-12) ** 2
        carried[lo:lo + chunk] = np.einsum("ij,ijk->ik", w / w.sum(axis=1, keepdims=True), src[idx])
        nearest[lo:lo + chunk] = d[:, 0]
    details = {}
    if cell_transfer is not None:
        details["cell_points"] = cell_transfer.apply(names, vals, target, carried, images, rotations, o)
    carried[:, xyz] = target
    if wall_boundaries is not None:
        from opencad.sim.su2_carry_walls import protect

        details["wall_conditions"] = protect(names, vals, target, carried, wall_boundaries, origin=o, axis=a,
                                             blade_count=blade_count)
    write_restart(out, names, carried)
    return {"source": str(source), "source_sha256": _file_hash(Path(source)), "source_points": len(vals), "points": len(target),
            "fields": names, "nearest_mm": {"median": float(np.median(nearest) / MM), "max": float(nearest.max() / MM)},
            "sha256": _file_hash(Path(out)), **details}


def read_tecplot_surface(path: Path) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Point fields and element connectivity (0-based) of an SU2 SURFACE_TECPLOT_ASCII file (all its zones merged)."""
    text = path.read_text().splitlines()
    names: list[str] = []
    fields: list[np.ndarray] = []
    elems: list[np.ndarray] = []
    base = 0
    i = 0
    while i < len(text):
        line = text[i]
        if line.startswith("VARIABLES"):
            names = re.findall(r'"([^"]+)"', line)
        m = re.match(r"ZONE NODES=\s*(\d+), ELEMENTS=\s*(\d+)", line)
        if m:
            nn, ne = int(m.group(1)), int(m.group(2))
            pts = np.loadtxt(text[i + 1:i + 1 + nn], ndmin=2)
            con = np.loadtxt(text[i + 1 + nn:i + 1 + nn + ne], dtype=np.int64, ndmin=2) - 1 + base
            fields.append(pts)
            elems.append(con)
            base += nn
            i += 1 + nn + ne
            continue
        i += 1
    data = np.vstack(fields)
    return {n: data[:, k] for k, n in enumerate(names)}, np.vstack(elems) if elems else np.empty((0, 2), int)


def _marker_points(mesh_points: np.ndarray, marker_ids: np.ndarray, surf: dict[str, np.ndarray], dim: int) -> np.ndarray:
    """Indices (into the surface data) of the points that belong to a marker, matched by coordinates."""
    from scipy.spatial import cKDTree

    xyz = np.column_stack([surf[c] for c in ("x", "y", "z")[:dim]])
    tree = cKDTree(xyz)
    q = mesh_points[marker_ids]
    d, idx = tree.query(q)
    tol = np.maximum(5e-7, 2e-6 * np.linalg.norm(q, axis=1))  # the Tecplot file prints seven significant digits
    return idx[d < tol]


def plane_averages(surf: dict[str, np.ndarray], elems: np.ndarray, pts_idx: np.ndarray, gs: dict[str, float], axis: np.ndarray,
                   dim: int, origin: np.ndarray | None = None, line: tuple[np.ndarray, np.ndarray] | None = None,
                   bins: int = 20) -> dict[str, Any]:
    """Mass flow, mass-averaged total temperature, energy-averaged total pressure and mass-averaged flow angle over the faces of a
    plane marker (faces whose nodes all belong to it); with `line`, the same per span bin along it. A row round `axis` through
    `origin` bins by radius about the axis between the line's end radii, wherever the passage and the line lie round it (a
    periodic passage is one sector anywhere in the annulus): each face is shared among the bins its nodes' radial extent
    overlaps, in proportion to the overlap (its fluxes taken as uniform over that extent), so bins about one mesh row wide do
    not alias with the mesh and the bins' totals are the plane's. A straight passage (no `origin`) bins each face by its
    centroid's projection on the line."""
    g, cp = gs["gamma"], gs["cp"]
    member = np.zeros(len(surf["x"]), bool)
    member[pts_idx] = True
    faces = elems[member[elems].all(axis=1)]
    xyz = np.column_stack([surf[c] for c in ("x", "y", "z")[:dim]])
    if dim == 2:
        xyz = np.column_stack([xyz, np.zeros(len(xyz))])
        vel = np.column_stack([surf["Velocity_x"], surf["Velocity_y"], np.zeros(len(xyz))])
    else:
        vel = np.column_stack([surf["Velocity_x"], surf["Velocity_y"], surf["Velocity_z"]])
    p, T, rho = surf["Pressure"], surf["Temperature"], surf["Density"]
    t0 = T + np.einsum("ij,ij->i", vel, vel) / (2 * cp)
    p0 = p * (t0 / T) ** (g / (g - 1))
    a = axis / np.linalg.norm(axis)
    rows = []
    for f in faces:
        P = xyz[f]
        if dim == 2:
            d = P[1] - P[0]
            area = float(np.linalg.norm(d))
            nrm = np.array([d[1], -d[0], 0.0]) / max(area, 1e-30)
        else:
            nv = 0.5 * np.cross(P[2] - P[0], P[3] - P[1]) if len(f) == 4 else 0.5 * np.cross(P[1] - P[0], P[2] - P[0])
            area = float(np.linalg.norm(nv))
            nrm = nv / max(area, 1e-30)
        if nrm @ a < 0:
            nrm = -nrm
        V = vel[f].mean(axis=0)
        mf = float(rho[f].mean() * (V @ nrm) * area)
        rows.append((mf, float(t0[f].mean()), float(p0[f].mean()), V, P.mean(axis=0)))
    if not rows:
        raise ValueError("no faces on the plane marker")
    m = np.array([r[0] for r in rows])
    T0 = np.array([r[1] for r in rows])
    P0 = np.array([r[2] for r in rows])
    V = np.array([r[3] for r in rows])
    C = np.array([r[4] for r in rows])
    va = V @ a
    vt = np.linalg.norm(V - np.outer(va, a), axis=1)
    if origin is not None:  # the signed tangential component about the axis
        rr = C - origin - np.outer((C - origin) @ a, a)
        th = np.cross(a, rr)
        th /= np.maximum(np.linalg.norm(th, axis=1, keepdims=True), 1e-30)
        vt = np.einsum("ij,ij->i", V, th)
    ang = np.degrees(np.arctan2(vt, va))
    k = (g - 1) / g

    def avg(sel: np.ndarray) -> dict[str, float]:
        w = np.clip(m[sel], 0.0, None)
        W = float(w.sum())
        if W <= 0:
            return {"mass_flow": float(m[sel].sum()), "t0": float("nan"), "p0": float("nan"), "angle": float("nan")}
        return {"mass_flow": float(m[sel].sum()), "t0": float((w * T0[sel]).sum() / W),
                "p0": float(((w * P0[sel] ** k).sum() / W) ** (1 / k)), "angle": float((w * ang[sel]).sum() / W)}

    def shared(wf: np.ndarray) -> dict[str, float]:
        """avg over every face, each counted with its share wf of its fluxes."""
        w = wf * np.clip(m, 0.0, None)
        W = float(w.sum())
        if W <= 0:
            return {"mass_flow": float((wf * m).sum()), "t0": float("nan"), "p0": float("nan"), "angle": float("nan")}
        return {"mass_flow": float((wf * m).sum()), "t0": float((w * T0).sum() / W), "p0": float(((w * P0 ** k).sum() / W) ** (1 / k)),
                "angle": float((w * ang).sum() / W)}

    out = avg(np.ones(len(m), bool))
    if line is not None:
        A, B = line
        edges = np.linspace(0.0, 1.0, bins + 1)
        prof = []
        if origin is None:
            AB = B - A
            f = np.clip(((C - A) @ AB) / float(AB @ AB), 0.0, 1.0)
            for b in range(bins):
                sel = (f >= edges[b]) & (f < edges[b + 1] + (1e-12 if b == bins - 1 else 0))
                if sel.any():
                    prof.append({"span_pct": 50 * (edges[b] + edges[b + 1]), **avg(sel)})
        else:

            def radius(X: np.ndarray) -> np.ndarray:
                d = np.atleast_2d(X) - origin
                return np.linalg.norm(d - np.outer(d @ a, a), axis=1)

            (r_a,), (r_b,) = radius(A), radius(B)
            if not abs(r_b - r_a) > 1e-9 * max(r_a, r_b):
                raise ValueError(f"the line's ends lie at one radius about the axis ({r_a:.6g}): it has no radial extent to bin")
            fn = (radius(xyz) - r_a) / (r_b - r_a)
            lo, hi = np.clip(fn[faces].min(axis=1), 0.0, 1.0), np.clip(fn[faces].max(axis=1), 0.0, 1.0)
            share = np.clip(np.minimum(hi[:, None], edges[None, 1:]) - np.maximum(lo[:, None], edges[None, :-1]), 0.0, None)
            span = share.sum(axis=1)
            # a face with no radial extent inside the line (or outside it) keeps its centroid's bin
            point = span <= 0
            fc = np.clip((radius(C[point]) - r_a) / (r_b - r_a), 0.0, 1.0)
            share[point] = 0.0
            share[np.flatnonzero(point), np.clip(np.searchsorted(edges, fc, side="right") - 1, 0, bins - 1)] = 1.0
            share /= share.sum(axis=1, keepdims=True)
            for b in range(bins):
                if share[:, b].any():
                    prof.append({"span_pct": 50 * (edges[b] + edges[b + 1]), **shared(share[:, b])})
        out["profile"] = prof
    return out


def blade_series(surf: dict[str, np.ndarray], mesh_meta: dict[str, Any], mesh_points: np.ndarray, rows: dict[str, np.ndarray],
                 p0: float, t0: float, t_wall: float | None, gs: dict[str, float]) -> dict[str, dict[str, list[float]]]:
    """Isentropic Mach number and heat-transfer coefficient along a cascade blade: x = signed surface distance from the leading
    edge (mm), positive on the suction side (the side of lower mean pressure)."""
    from scipy.spatial import cKDTree

    g = gs["gamma"]
    xyz = np.column_stack([surf["x"], surf["y"]])
    tree = cKDTree(xyz)
    out_sides = {}
    distances = _blade_distances(mesh_meta, mesh_points, rows)
    for name, ids in rows.items():
        d, idx = tree.query(mesh_points[ids])
        if (d > np.maximum(5e-7, 2e-6 * np.linalg.norm(mesh_points[ids], axis=1))).any():
            raise ValueError(f"blade {name} side not in the surface output")
        if distances is None:
            pts = mesh_points[ids] / MM
            s = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))])
        else:
            s = np.asarray(distances[name], dtype=float) / MM
        out_sides[name] = (s, surf["Pressure"][idx], surf.get("Heat_Flux", np.zeros(len(surf["x"])))[idx])
    (sa, pa, qa), (sb, pb, qb) = out_sides["bottom"], out_sides["top"]
    suction_first = float(np.mean(pa)) < float(np.mean(pb))
    ss, ps = ((sa, pa, qa), (sb, pb, qb)) if suction_first else ((sb, pb, qb), (sa, pa, qa))
    x = np.concatenate([-ps[0][::-1], ss[0][1:]])
    p = np.concatenate([ps[1][::-1], ss[1][1:]])
    q = np.concatenate([ps[2][::-1], ss[2][1:]])
    mis = np.sqrt(np.clip(2 / (g - 1) * ((p0 / p) ** ((g - 1) / g) - 1), 0.0, None))
    out = {"isentropic_mach": {"x": x.tolist(), "y": mis.tolist()}}
    if t_wall is not None:
        out["heat_transfer_coefficient"] = {"x": x.tolist(), "y": (np.abs(q) / max(t0 - t_wall, 1e-9)).tolist()}
    return out


# ------------------------------------------------------------------------------------------------------------------ run


def _boundary_position(geom: Any, fluid: str, role: str, axis: np.ndarray, origin: np.ndarray) -> float:
    """Axial position (mm, along `axis` from `origin`) of the fluid body's inlet or outlet plane."""
    cands = [b for b in geom.contract.boundaries if b.body == fluid and b.role == role]
    for b in cands:
        if b.select == "plane" and b.point is not None:
            return float((np.asarray(b.point, float) - origin) @ axis)
    faces = (geom.boundaries(fluid) or {}).get("faces") or []
    labels = {b.name for b in cands}
    pts = [f["centroid"] for f in faces if f.get("label") in labels]
    if not pts:
        raise ValueError(f"the fluid body has no {role} plane")
    return float(np.mean([(np.asarray(p, float) - origin) @ axis for p in pts]))


def stage_history(h: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """A multizone history names each row's quantities <name>_<row>[<zone>]: the stage's inlet values are the first row's,
    its outlet values the last row's, under the single-row names <name>_1."""
    rows: dict[str, list[tuple[int, str]]] = {}
    for k in h:
        m = re.fullmatch(r"(\w+?)_(\d+)\[\d+\]", k)
        if m:
            rows.setdefault(m.group(1), []).append((int(m.group(2)), k))
    out = dict(h)
    for base, found in rows.items():
        found.sort()
        out[f"{base}_1"] = h[found[-1 if "Out" in base else 0][1]]
    return out


def stage_interface_balance(h: dict[str, np.ndarray], blade_counts: list[int], tail_fraction: float = TAIL) -> list[dict[str, float]]:
    """Independent mixed-out mass, total-enthalpy and momentum flux defects between adjacent row histories."""

    def column(names: tuple[str, ...], row: int, side: str) -> np.ndarray:
        for base in names:
            matches = [value for key, value in h.items() if re.fullmatch(rf"{base}{side}_{row}(\[\d+\])?", key)]
            if matches:
                return np.asarray(matches[0], float)
        raise KeyError(f"no {names[0]}{side}_{row} in stage history")

    def mean(values: np.ndarray) -> float:
        n = max(1, round(len(values) * tail_fraction))
        return float(np.mean(values[-n:]))

    out = []
    for k, (n_up, n_down) in enumerate(itertools.pairwise(blade_counts), 1):
        m_up = abs(mean(column(("MassFlow",), k, "Out"))) * n_up
        m_down = abs(mean(column(("MassFlow",), k + 1, "In"))) * n_down
        h_up = mean(column(("TotalEnthalpy", "TotalEntahalpy"), k, "Out"))
        h_down = mean(column(("TotalEnthalpy", "TotalEntahalpy"), k + 1, "In"))
        p_up, p_down = mean(column(("Pressure",), k, "Out")), mean(column(("Pressure",), k + 1, "In"))
        rho_up, rho_down = mean(column(("Density",), k, "Out")), mean(column(("Density",), k + 1, "In"))
        vn_up = mean(column(("NormalVelocity",), k, "Out"))
        vn_down = mean(column(("NormalVelocity",), k + 1, "In"))
        vt_up = mean(column(("TangentialVelocity",), k, "Out"))
        vt_down = mean(column(("TangentialVelocity",), k + 1, "In"))
        area_up = m_up / max(rho_up * abs(vn_up), 1e-30)
        area_down = m_down / max(rho_down * abs(vn_down), 1e-30)
        energy_up, energy_down = m_up * h_up, m_down * h_down
        axial_up, axial_down = m_up * vn_up + p_up * area_up, m_down * vn_down + p_down * area_down
        tangential_up, tangential_down = m_up * vt_up, m_down * vt_down
        tangential_floor = 0.25 * max(
            m_up * math.hypot(vn_up, vt_up),
            m_down * math.hypot(vn_down, vt_down),
            1e-30,
        )

        def defect(a: float, b: float, floor: float = 1e-30) -> float:
            return abs(a - b) / max(abs(a), abs(b), floor)

        out.append({
            "interface": k,
            "mass": defect(m_up, m_down),
            "total_enthalpy": defect(energy_up, energy_down),
            "axial_momentum": defect(axial_up, axial_down),
            "tangential_momentum": defect(tangential_up, tangential_down, tangential_floor),
            "mass_upstream_kgs": m_up,
            "mass_downstream_kgs": m_down,
            "total_enthalpy_upstream_w": energy_up,
            "total_enthalpy_downstream_w": energy_down,
        })
    return out


def stage_interface_checks(rows: list[dict[str, float]], settings: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Compare each measured row-to-row flux defect to its inclusive relative-error limit.

    The numbers are the last 20% of each history. A missing ``history_converged`` flag keeps the historical
    judgement. A recorded false flag leaves the measurement visible and refuses the pass: startup is not the
    converged state.
    """
    common = float(settings.get("interface_conservation_tolerance", 0.001))
    mass = float(settings.get("interface_mass_tolerance", common))
    energy = float(settings.get("interface_total_enthalpy_tolerance", common))
    tangential = float(settings.get("interface_tangential_momentum_tolerance", common))
    tolerances = {"mass": mass, "total_enthalpy": energy, "axial_momentum": common, "tangential_momentum": tangential}
    converged = all(bool(row.get("history_converged", True)) for row in rows)
    checks = {}
    for name, tolerance in tolerances.items():
        values = [row[name] for row in rows]
        within = all(math.isfinite(value) and value <= tolerance for value in values)
        checks[name] = {
            "value": max(values),
            "tolerance": tolerance,
            "window": "last_20_percent",
            "judged_at": "converged_state" if converged else "not_converged",
            "ok": converged and within,
            "reason": None if converged else "interface conservation is judged only after every contributing solve converged",
        }
    return checks


def _zone_surface(ldir: Path, cdir: Path, meta: dict[str, Any], marker: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Mesh points and surface solution of the zone holding a marker (a multizone run writes one surface file per zone)."""
    if meta.get("passage") != "stage":
        return (np.load(ldir / "points.npy"), *read_tecplot_surface(cdir / "surface_flow.dat"))
    k = int(meta["zone_of"][marker])
    return (np.load(ldir / f"points_{k}.npy"), *read_tecplot_surface(cdir / f"surface_flow_{k}.dat"))


def stage_reductions(
    ldir: Path,
    cdir: Path,
    meta: dict[str, Any],
    markers: dict[str, Any],
    rows: list[dict[str, Any]],
    gs: dict[str, float],
    axis: np.ndarray,
    origin: np.ndarray,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Continuous reductions on every side of every stage row and mixing plane."""

    n = len(rows)

    def reduce(marker: str, blade_count: int) -> dict[str, Any]:
        points, surface, elements = _zone_surface(ldir, cdir, meta, marker)
        ids = _marker_points(points, np.asarray(markers[marker]), surface, 3)
        value = plane_averages(surface, elements, ids, gs, axis, 3, origin=origin * MM)
        return {
            "marker": marker,
            "p0_pa": float(value["p0"]),
            "t0_k": float(value["t0"]),
            "mass_flow_kgs": abs(float(value["mass_flow"])) * blade_count,
            "absolute_flow_angle_deg": float(value["angle"]),
            "profile": value.get("profile") or [],
        }

    inlet_sides, outlet_sides = [], []
    for k, row in enumerate(rows):
        names = zone_markers(k + 1, n)
        count = int(row["blade_count"])
        inlet_sides.append(reduce(names["inlet"], count))
        outlet_sides.append(reduce(names["outlet"], count))
    gamma = float(gs["gamma"])
    row_records = []
    for k, (row, inlet, outlet) in enumerate(zip(rows, inlet_sides, outlet_sides)):
        pr = outlet["p0_pa"] / inlet["p0_pa"]
        tr = outlet["t0_k"] / inlet["t0_k"]
        row_records.append(
            {
                "row": k + 1,
                "body": row.get("name"),
                "rotates": bool(row.get("rotates")),
                "blade_count": int(row["blade_count"]),
                "clearance_mm": float(row.get("clearance") or 0.0),
                "hub_clearance_mm": float(row.get("hub_clearance") or 0.0),
                "inlet": inlet,
                "outlet": outlet,
                "total_pressure_ratio": pr,
                "total_temperature_ratio": tr,
                "isentropic_efficiency": (pr ** ((gamma - 1.0) / gamma) - 1.0) / (tr - 1.0) if tr > 1.0 else None,
            }
        )
    planes = [float(x) for x in meta.get("station_planes_mm") or []]
    ids = [str(x) for x in meta.get("station_ids") or []]
    station_records = [{"id": ids[0], "z_mm": planes[0], "downstream": inlet_sides[0]}]
    for k in range(n - 1):
        station_records.append(
            {
                "id": ids[k + 1],
                "z_mm": planes[k + 1],
                "upstream": outlet_sides[k],
                "downstream": inlet_sides[k + 1],
            }
        )
    station_records.append({"id": ids[-1], "z_mm": planes[-1], "upstream": outlet_sides[-1]})
    return station_records, row_records


def _file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def opengrid_build() -> dict[str, str]:
    """OpenGrid's build identity, in every OpenGrid mesh's key (cascade, rotor, stage) so that a product change rebuilds its
    meshes: the version (which does
    not move with the product) and the SHA-256 over the installed package's files, the compiled extension and the Python
    modules beside it (opengrid.intake seals the row spec). A mesh's own perf.build.source_hash is no key: it is read after
    meshing, from the source tree on disk, not the binary that ran."""
    import opengrid

    root = Path(opengrid.__file__).parent
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix in (".py", ".so", ".pyd")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return {"version": opengrid.__version__, "sha256": digest.hexdigest()}


def recorded_solver(ldir: Path) -> dict[str, Any]:
    """The solver a level's last job ran on, as its remote run recorded it (remote.json: image, digest, host); empty for a
    level solved locally, which records none."""
    path = ldir / "remote.json"
    if not path.exists():
        return {}
    r = load_json(path)
    return {"runtime": "remote", "image": r.get("image"), "digest": r.get("digest"),
            "host": {"spec": r.get("spec"), "region": r.get("region"), "size": r.get("size"), "vm": r.get("vm"),
                     "provision_s": r.get("provision_s"), "wall_s": r.get("wall_s")}}


SETTLED_MONITORS = ("mass_flow", "total_pressure_ratio", "total_temperature_ratio", "isentropic_efficiency")
SETTLED_DRIFT_MAX = 1e-3
SETTLED_SPREAD_MAX = 1e-3


def run_settled(numerical: dict[str, Any], *, values: dict[str, Any], iterations: int, min_iterations: int = 1500,
                code: int = 0) -> bool:
    """True when a completed finite SU2 run settled across all primary scalar monitors (low tail drift and spread),
    distinguishing a machine-precision steady state from a startup transient or oscillating failure."""
    if code != 0 or iterations < max(int(min_iterations), 1000):
        return False
    checked = 0
    for key in SETTLED_MONITORS:
        stats = numerical.get(key)
        val = values.get(key)
        if not isinstance(stats, dict) or val is None:
            continue
        drift = stats.get("drift")
        u_it = stats.get("u_iteration")
        if drift is None or u_it is None:
            return False
        try:
            d_val, u_val, v_val = float(drift), float(u_it), float(val)
        except (TypeError, ValueError):
            return False
        if not (math.isfinite(d_val) and math.isfinite(u_val) and math.isfinite(v_val)):
            return False
        if abs(d_val) > SETTLED_DRIFT_MAX or abs(u_val) / max(abs(v_val), 1e-12) > SETTLED_SPREAD_MAX:
            return False
        checked += 1
    return checked > 0


def observable_mesh_study(observable_id: str, records: list[dict[str, Any]], profiles: dict[str, Any] | None,
                          solver_settings: dict[str, Any], *, expected: int, quantity: str | None = None) -> dict[str, Any]:
    """Classify a scalar or profile ladder using its simulation's numerical settings."""
    from opencad.sim.series_resolution import ABSOLUTE_FLOOR

    settings = {"expected": expected, "tolerance": float(solver_settings.get("refinement_tolerance", 0.05)),
                "formal_order": float(solver_settings.get("formal_order", FORMAL_ORDER))}
    ref_scale = 15.0 if quantity == "exit_flow_angle" else None
    if profiles is not None:
        return series_study(records, profiles, **settings, absolute_floor=ABSOLUTE_FLOOR.get(quantity or ""),
                            ref_scale=ref_scale)
    limit = solver_settings.get(f"mesh_spread_limit_{observable_id}")
    return study(records, **settings, mesh_spread_limit=float(limit) if limit is not None else None, ref_scale=ref_scale)


def _mesh_summary(prepared: dict[str, Any]) -> dict[str, Any]:
    """The mesh_only/dry-run row, extended only for an applied tip refinement."""
    meta, level = prepared["meta"], prepared["level"]
    summary = {
        "label": level.label,
        "factor": level.factor,
        "cells": meta.get("cells"),
        "built": prepared["built"],
        "seconds": meta.get("mesh_seconds"),
        "mesher_seconds": meta.get("opengrid_seconds"),
    }
    if meta.get("tip_refinement"):
        summary["tip_refinement"] = meta["tip_refinement"]
        summary["quality"] = meta.get("quality")
    if meta.get("interior_station_planes_mm"):
        summary["interior_station_planes_mm"] = meta["interior_station_planes_mm"]
        summary["interior_station_ids"] = meta.get("interior_station_ids")
        summary["interior_stations"] = load_json(prepared["src"] / "interior-stations.json")
        summary["quality"] = meta.get("quality")
    return summary


def run(sim: Any, obs: list[Any], geom: Any, cases: dict[str, Any], *, dry_root: Path | None = None) -> dict[str, Any]:
    s = sim.settings
    remote_spec = str(s.get("remote") or os.environ.get("OPENCAD_REMOTE") or "")
    rt = "remote" if remote_spec else (None if dry_root else runtime.detect())
    if rt is None and not dry_root:
        return unavailable("no container runtime is running (Apple `container system start`, or Docker)")
    kind = str(s.get("passage", "cascade"))
    try:
        moving_wall_rothalpy = moving_wall_rothalpy_energy(s, rotating=kind in ("rotor", "stage"))
    except TypeError as e:
        return failed(str(e))
    try:
        image = solver_image(s, bool(remote_spec), bool(multigrid_lines(s)) or moving_wall_rothalpy)
    except ValueError as e:
        return failed(str(e))
    if rt not in (None, "remote") and not runtime.has_image(image, rt):
        build = f"--build-arg SU2_VERSION=v8.5.0 --build-arg SU2_PATCHSET={PATCHSET['name']} " if patchset_of(image) else ""
        return unavailable(f"image {image} is not built (`container build --arch arm64 -t {image} {build}docker/su2`)")
    try:
        outlet_treatment = su2_boundary.from_settings(s)
        if outlet_treatment.kind == "giles-mass-flow" and kind not in ("rotor", "stage"):
            raise ValueError("giles_mass_flow_outlet is supported only for rotor or stage target-flow diagnostics")
        if kind != "rotor" and any(key in s for key in ("interior_station_planes_mm", "interior_station_ids")):
            raise ValueError("interior_station_planes_mm and interior_station_ids are supported only for a single rotor")
        raw_station_source = s.get("observable_station_source")
        if raw_station_source is not None and (
            not isinstance(raw_station_source, str) or raw_station_source.lower() not in ("boundary", "interior")
        ):
            raise ValueError("observable_station_source must be boundary or interior")
        if isinstance(raw_station_source, str) and raw_station_source.lower() == "interior" and kind != "rotor":
            raise ValueError("observable_station_source=interior is supported only for a single rotor")
        if isinstance(raw_station_source, str) and raw_station_source.lower() == "interior":
            raw_planes = s.get("interior_station_planes_mm")
            if not isinstance(raw_planes, (list, tuple)) or len(raw_planes) != 2:
                raise ValueError("observable_station_source=interior requires exactly two configured interior station planes")
        surface_interval = cascade_surface_interval(s, kind)
        tip_refinement = stage_tip_refinement_option(s, kind)
    except (TypeError, ValueError) as exc:
        return failed(str(exc))
    terminal_case = s.get("adaptive_terminal_case")
    if terminal_case is not None and (not isinstance(terminal_case, str) or terminal_case not in cases or kind != "rotor" or not s.get("settle_stop")):
        return failed("adaptive_terminal_case requires a named rotor operating case with settle_stop enabled")
    # Optional per-case budget for retaining raw settled pressure-search trials, independent of the solve key.
    trial_bytes = s.get("search_evidence_bytes", 0)
    if type(trial_bytes) is not int or trial_bytes < 0:
        return failed("search_evidence_bytes must be a nonnegative integer per single-row rotor target case")
    if kind not in MESH_REV:
        return failed(f"passage must be one of {sorted(MESH_REV)}, not {kind}")
    if remote_spec and not re.search(r"@sha256:[a-f0-9]{64}$", image):
        return failed(f"remote SU2 image must specify its immutable SHA-256 digest: {image}")
    try:
        _topology(sim, kind)
        sp0 = _spacing(sim, planar_cascade=kind == "cascade")
    except ValueError as e:
        return failed(str(e))
    gs = gas(sim)
    fluid = str(s.get("fluid") or next(b for b in sim.bodies if geom.contract.part(b).role == "fluid"))
    blade_body = str(s.get("blade_body") or next(b for b in sim.bodies if b != fluid))
    rotor_body = blade_body if kind == "rotor" else None
    rgs: list[dict[str, Any]] = []
    zb: list[float] = []
    station_ids: list[str] = []
    interior_station_planes: list[float] = []
    interior_station_ids: list[str] = []
    try:
        if kind in ("rotor", "stage"):
            rows = [blade_body] if kind == "rotor" else _names(s["rows"])
            shroud = _names(s["shroud_bodies"]) if "shroud_bodies" in s else str(s["shroud_body"])
            turning = [r for r in rows if _spin_joint(geom, r) is not None]
            if not turning:
                return failed(f"no blade row of {rows} turns with a rotating joint")
            tip_refinement = resolve_stage_tip_refinement(tip_refinement, rows, turning)
            spin = _spin_joint(geom, turning[0])
            rotor_body = spin.child
            o, ax = geom.joint_axis(spin.name)
            o, ax = np.asarray(o, float), np.asarray(ax, float) / np.linalg.norm(ax)
            default_in, default_out = (_boundary_position(geom, fluid, r, ax, o) for r in ("inlet", "outlet"))
            if kind == "rotor":
                interior_station_planes, interior_station_ids = rotor_interior_stations(default_in, default_out, s)
            if kind == "stage" and s.get("station_planes_mm") is not None:
                zb, station_ids = stage_station_planes(default_in, default_out, rows, s)
                z_in, z_out = zb[0], zb[-1]
            else:
                z_in, z_out = default_in, default_out
                zb, station_ids = [], []
            counts = list(s.get("blade_counts") or [None] * len(rows))
            clearances = stage_row_clearances(rows, s) if kind == "stage" else [None]
            for r, c, clearance in zip(rows, counts, clearances):
                g = rotor_geometry(
                    geom,
                    sim,
                    r,
                    shroud,
                    z_in,
                    z_out,
                    frame=(o, ax),
                    blade_count=c if kind == "stage" else None,
                    clearance_override=clearance,
                )
                g["rotates"] = r in turning
                g["name"] = r
                rgs.append(g)
            rg = rgs[0]
            if kind == "stage" and not zb:
                zb = [z_in, *stage_interfaces(rgs, s), z_out]
                station_ids = list(s.get("station_ids") or ["inlet", *[f"row{k + 1}_exit" for k in range(len(rows) - 1)], "outlet"])
                if len(station_ids) != len(zb) or len(set(station_ids)) != len(station_ids):
                    raise ValueError("station_ids must be unique and match the derived stage stations")
            elif kind != "stage":
                zb, station_ids = [z_in, z_out], ["inlet", "outlet"]
                row_source = rotor_provenance(geom, sim, blade_body, shroud, fluid, spin.name, z_in, z_out, geometry=rg)
            if kind == "stage":
                row_sources = [rotor_provenance(geom, sim, r, shroud, fluid, spin.name, z_in, z_out, blade_count=c, clearance=clearance,
                                                geometry=g) for r, c, clearance, g in zip(rows, counts, clearances, rgs)]
            geo_inputs = [_file_hash(geom.step(b)) for b in sorted(sim.bodies) if b != fluid]
            axis_vec, origin = ax, o
        else:
            span_axis, pitch_axis = AXES[str(s.get("span_axis", "z"))], AXES[str(s.get("pitch_axis", "y"))]
            axial_axis = 3 - span_axis - pitch_axis
            axis_vec = np.eye(3)[axial_axis]
            origin = np.zeros(3)
            z_in, z_out = (_boundary_position(geom, fluid, r, axis_vec, origin) for r in ("inlet", "outlet"))
            if z_out < z_in:
                axis_vec, z_in, z_out = -axis_vec, -z_in, -z_out
            # a transonic exit's trailing-edge shocks cross a plane this close: the outlet pressure is imposed further down
            z_out += float(s.get("outlet_extension_mm", 0.0))
            loop = cascade_section(geom, blade_body, span_axis, pitch_axis, axial_axis)
            if axis_vec[axial_axis] < 0:
                loop[:, 0] = -loop[:, 0]
            cut = cascade_provenance(geom, blade_body, span_axis, pitch_axis, axial_axis, float(axis_vec[axial_axis]))
            pitch = float(s["pitch_mm"])
            geo_inputs = [_file_hash(geom.step(blade_body))]
            rg = None
            zb, station_ids = [z_in, z_out], ["inlet", "outlet"]
    except Exception as e:  # noqa: BLE001 -- geometry the passage mesher cannot read is a failed analysis, recorded
        return failed(f"passage geometry: {type(e).__name__}: {e}")
    try:
        station_source = observable_station_source(kind, s, interior_station_planes)
    except (TypeError, ValueError) as exc:
        return failed(str(exc))
    levels = sim.levels()
    case_ids = list(sim.cases) or [None]
    try:
        checkpoint_requests = su2_checkpoints.options(s.get("stage_checkpoints"), kind, case_ids,
                                                       [lv.label for lv in levels], len(rgs))
    except ValueError as exc:
        return failed(str(exc))
    try:
        values = {cid: case_values(sim, cases.get(cid) if cid else None, geom, rotor_body) for cid in case_ids}
    except KeyError as e:
        return failed(str(e))
    try:
        leak = hub_leakage(sim) if s.get("hub_leakage") else None
        if leak:
            if not rgs or not 1 <= leak["row"] <= len(rgs):
                raise ValueError(f"hub_leakage needs a rotor or stage passage with a row {leak['row']}")
            leak = hub_leakage(sim, rgs[leak["row"] - 1])
    except ValueError as e:
        return failed(str(e))
    leak_row = rgs[leak["row"] - 1] if leak else None
    n_blades = rg["blade_count"] if rg else 1
    n_out = rgs[-1]["blade_count"] if rgs else n_blades  # each zone reports one passage of its own row
    for v in values.values():
        if v["mdot"] is not None:
            v["mdot_passage"] = float(v["mdot"]) / n_blades if rg else float(v["mdot"])
    if outlet_treatment.kind == "giles-mass-flow":
        try:
            for v in values.values():
                giles_mass_flow_target(v, sim, rgs)
        except (KeyError, TypeError, ValueError) as exc:
            return failed(str(exc))
    live = geom.work_dir(sim.id)
    root = (Path(dry_root) / sim.id) if dry_root else live
    build = opengrid_build()  # every kind is OpenGrid-meshed: cascade, rotor, stage

    def key_for_image(mesh_key: str, cfg: str) -> str:
        return solve_key(mesh_key, cfg, image=image)

    def key_at(f: float) -> str:
        sp = sp0.at(f)
        return hashlib.sha256(json.dumps({"rev": MESH_REV[kind], "kind": kind, "geo": geo_inputs, "z": [round(z_in, 6), round(z_out, 6)],
                                          "sp": [sp.wall, sp.hmax, sp.growth, sp.le, sp.inlet], "set": {k: s.get(k) for k in
                                          ("pitch_mm", "pitch_axis", "span_axis", "blade_count", "gap_cells", "gap_rows", "span_hmax_mm",
                                           "tip_clearance_mm", "outlet_turn", "outlet_extension_mm",
                                           "edge_elements_csv", "edge_blend_mm", "edge_round_leading", "edge_round_trailing")}
                                         | {k: s[k] for k in ("rows", "blade_counts", "shroud_bodies", "interfaces_mm", "station_planes_mm",
                                                              "station_ids", "row_clearances_mm", "cavity_bridge_mm",
                                                              "interior_station_planes_mm", "interior_station_ids") if k in s}}
                                         | ({"max_tangential_mm": sp0.max_tangential_mm} if sp0.max_tangential_mm is not None else {})
                                         | (sp0.cascade_wall_deviation or {})
                                         | ({"cascade_mesh_wall_s": sp0.cascade_mesh_wall_s} if sp0.cascade_mesh_wall_s is not None else {})
                                         | ({"stage_rev": OG_STAGE_REV, "mesher": "opengrid"} if kind == "stage" else {})
                                         | ({"deflection": s.get("blade_deflection_mm"), "opengrid": build} if build else {})
                                         | stage_tip_refinement_identity(tip_refinement)
                                         | ({"leak": {k: leak[k] for k in ("z_mm", "gap_mm", "row")}, "leak_profile_rev": 2, "leak_face_rev": 1} if leak else {}),
                                         sort_keys=True).encode()).hexdigest()

    def settled_source(f: float, case_dir: str, v: dict[str, Any]) -> dict[str, Any] | None:
        """A held rotor level's start: the nearest coarser level of this study (its current mesh) whose same case is settled at
        this study's settings (the solve key it gives that level), with its last solution."""
        found = {}
        for base in (root, live):
            for d in base.glob("level-*"):
                try:
                    f2 = float(d.name[len("level-"):])
                except ValueError:
                    continue
                if f2 > f and (d / "mesh.json").exists() and (d / case_dir / "result.json").exists() and (d / case_dir / "restart.dat").exists():
                    found.setdefault(d.resolve(), (f2, d))
        for f2, d in sorted(found.values(), key=lambda x: x[0]):
            meta2, res2 = load_json(d / "mesh.json"), load_json(d / case_dir / "result.json")
            if meta2.get("key") != key_at(f2) or not (res2.get("settle") or {}).get("settled"):
                continue
            if res2.get("hash") == key_for_image(meta2["key"], config(v, meta2, sim, gs, warm=False, rotor=rg, level=f2)):
                return {"label": d.name[len("level-"):], "restart": d / case_dir / "restart.dat", "iterations": res2.get("iterations")}
        return None

    def named_source(f: float, named: Any, case_dir: str, v: dict[str, Any]) -> dict[str, Any]:
        """A held rotor level's start named by settings.carry_from (D84): that coarser level's latest solution of the same case at
        this study's settings (its current mesh, the solve key it gives that level), settled or not. A named level that cannot
        give one is an error, never a fallback to another start."""
        try:
            f2 = float(named)
        except (TypeError, ValueError):
            raise ValueError(f"carry_from names a coarser level by its factor, not {named!r}") from None
        if not f2 > f:
            raise ValueError(f"carry_from {f2:g} is not coarser than level {f:g}")
        for base in (root, live):
            for d in sorted(base.glob("level-*")):
                try:
                    if abs(float(d.name[len("level-"):]) - f2) > 1e-9:
                        continue
                except ValueError:
                    continue
                if not ((d / "mesh.json").exists() and (d / case_dir / "result.json").exists() and (d / case_dir / "restart.dat").exists()):
                    continue
                meta2, res2 = load_json(d / "mesh.json"), load_json(d / case_dir / "result.json")
                if meta2.get("key") == key_at(f2) and res2.get("hash") == key_for_image(meta2["key"], config(v, meta2, sim, gs, warm=False, rotor=rg, level=f2)):
                    return {"label": d.name[len("level-"):], "restart": d / case_dir / "restart.dat", "iterations": res2.get("iterations"),
                            "settled": bool((res2.get("settle") or {}).get("settled"))}
        raise ValueError(f"carry_from {f2:g}: no level with a solution of case {case_dir} at this study's settings")

    def own_run(f: float, rdir: Path, ldir_name: str, v: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any] | None:
        """A held rotor level's own held run at another back pressure (this study's settings at that pressure, the same mesh):
        in the level, or set aside beside the levels (held-<Pa>/level-<label>/) when an earlier run moved off it; the nearest
        pressure, with its last solution."""
        found = []
        for d in [rdir, *sorted(live.glob(f"held-*/{ldir_name}/{rdir.name}"))]:
            res2 = load_json(d / "result.json") if (d / "result.json").exists() else {}
            p2 = res2.get("outlet_pressure")
            if p2 is None or p2 == v["p_fixed"] or not (d / "restart.dat").exists():
                continue
            if res2.get("hash") == key_for_image(meta["key"], config({**v, "p_fixed": p2}, meta, sim, gs, warm=False, rotor=rg, level=f)):
                found.append({"dir": d, "pressure": float(p2), "iterations": res2.get("iterations"),
                              "settled": bool((res2.get("settle") or {}).get("settled"))})
        return min(found, key=lambda x: abs(x["pressure"] - v["p_fixed"])) if found else None

    hashes: dict[Path, str] = {}

    def mesh_hash(path: Path) -> str:
        if path.resolve() not in hashes:
            hashes[path.resolve()] = _file_hash(path)
        return hashes[path.resolve()]

    from opencad.paths import REPO_ROOT

    cell_request = None
    if "carry_cell_points" in s:
        from opencad.sim.su2_carry_cells import CellRequest, CellTransfer

        try:
            path = s["carry_cell_points"]
            if not isinstance(path, str) or not path.strip():
                raise ValueError("carry_cell_points requires a JSON file path")
            cell_request = CellRequest.read(REPO_ROOT / path)
        except (ValueError, OSError) as exc:
            return failed(f"carry_cell_points: {exc}")
    matched_cell_mesh = False

    # settings.same_mesh_from: directories of earlier solves a same-mesh start may read (a path, or a JSON list of paths, relative
    # to the repository), never written
    named_dirs = [Path(p) for p in _names(s.get("same_mesh_from") or "")]
    named_dirs = [p if p.is_absolute() else REPO_ROOT / p for p in named_dirs]

    def level_mesh_sha256(lvl: Path) -> str | None:
        """A level's mesh.su2 SHA-256: hashed where the file lies, else from a mesh.su2.sha256 beside it (an archive)."""
        if (lvl / "mesh.su2").exists():
            return mesh_hash(lvl / "mesh.su2")
        if (lvl / "mesh.su2.sha256").exists():
            return (lvl / "mesh.su2.sha256").read_text().split()[0]
        return None

    def same_mesh_source(ldir_name: str, case_dir: str, mesh_key: str, mesh_sha256: str, cfg: str,
                         key_text: str | None = None, target: float | None = None) -> dict[str, Any] | None:
        """A level whose key has no run of its own: the same case's last solution under an earlier key whose mesh.su2 has the
        same SHA-256 as this level's, and the same solution fields (a steady solution does not depend on its start; the run
        still converges or settles on its own). key_text, for a case not held: the configuration its solve key hashes, which
        the source's key must hash to under its own mesh key, and target its passage mass flow, which the source must have
        searched for (the same operating settings). Set aside beside the levels when a run remeshed the level, else in a level
        still holding the old mesh: the live one a dry run reads, or the previous attempt's that a stage restart set aside;
        then settings.same_mesh_from's directories (a sim directory or an archive of its levels, read only, in their order)."""
        fields, prev = solution_fields(cfg), geom.previous_dir(sim.id)

        def matches(rec: dict[str, Any], named: bool) -> bool:
            if rec.get("mesh_sha256") != mesh_sha256 or rec.get("fields") != fields:
                return False
            if rec.get("mesh_key") == mesh_key and not (named and key_text is None):
                return False
            if key_text is None:
                return not remote_spec or rec.get("image_digest") == image.rsplit("@", 1)[-1]
            if rec.get("key") is None or rec["key"] != key_for_image(str(rec.get("mesh_key")), key_text):
                return False
            return target is None or (rec.get("target") is not None and abs(float(rec["target"]) - target) <= 1e-9 * abs(target))

        places = [("stash", root, False), ("stash", live, False), ("stash", prev, False), ("level", live, False), ("level", prev, False),
                  *((where, p, True) for p in named_dirs for where in ("stash", "level"))]
        for where, base, named in places:
            if where == "stash":
                d = base / SAME_MESH / ldir_name / case_dir
                if not (solution_files(d) and (d / "source.json").exists()):
                    continue
                rec = load_json(d / "source.json")
            else:
                lvl = base / ldir_name
                d = lvl / case_dir
                if not (solution_files(d) and all(p.exists() for p in (lvl / "mesh.json", d / "result.json", d / "case.cfg"))):
                    continue
                meta2, res2 = load_json(lvl / "mesh.json"), load_json(d / "result.json")
                rec = {"mesh_sha256": level_mesh_sha256(lvl), "mesh_key": meta2.get("key"), "key": res2.get("hash"),
                       "image_digest": res2.get("image_digest"), "iterations": res2.get("iterations"), "settled": bool((res2.get("settle") or {}).get("settled")),
                       "outlet_pressure": res2.get("outlet_pressure"), "fields": solution_fields((d / "case.cfg").read_text())}
                if solved_target(lvl, case_dir, res2) is not None:
                    rec["target"] = solved_target(lvl, case_dir, res2)
            if matches(rec, named):
                return {**rec, "dir": d, "files": solution_files(d), "named": named}
        return None

    def same_mesh_start(same: dict[str, Any], ldir: Path, cdir: Path, ceiling: int) -> tuple[dict[str, Any], dict[str, Any]]:
        """A same-mesh source as the case's initial solution, and its start record. A source in sim.prev or a live level is
        kept beside the levels first (the stage's end drops sim.prev before this case may have a result); a named one is
        read where it lies."""
        keep = root / SAME_MESH / ldir.name / cdir.name
        if not dry_root and not same["named"] and same["dir"] != keep:
            keep.mkdir(parents=True, exist_ok=True)
            for p in solution_files(keep):
                p.unlink()
            files = copy_solution(same["files"], keep, "restart")
            dump_json(keep / "source.json", {k: v_ for k, v_ in same.items() if k not in ("dir", "files", "named")})
            same = {**same, "dir": keep, "files": files}
        start = {"kind": "same-mesh", "source_key": same["key"], "source_iterations": same["iterations"], "settled": same["settled"],
                 "source_sha256": solution_hash(same["files"]), "mesh_sha256": same["mesh_sha256"], "source": str(same["dir"]),
                 "iterations": ceiling}
        if not dry_root:
            for p in solution_files(cdir, "initial"):
                p.unlink()
            copy_solution(same["files"], cdir, "initial")
        return same, start

    def set_aside(cdir: Path, ldir: Path, pressure: float) -> Path:
        """A held case's run at another back pressure moved out of its level, whole (its jobs, its level's VM records), so the
        case starts a held run of its own here."""
        dest = live / f"held-{pressure:.2f}" / ldir.name / cdir.name
        if dest.exists():
            dest = dest.with_name(f"{cdir.name}-{1 + len(list(dest.parent.glob(cdir.name + '*')))}")
        dest.mkdir(parents=True)
        keep = {"case.cfg", "warm.cfg", LEAK_PROFILE, f"{Path(LEAK_PROFILE).stem}_0.dat"}
        for p in list(cdir.iterdir()):
            if p.is_file() and p.name not in keep:
                p.replace(dest / p.name)
        for p in ldir.glob("remote*.json"):
            p.replace(dest.parent / p.name)
        return dest

    prepared = []
    for lv in levels:
        f = lv.factor
        ldir = root / f"level-{lv.label}"
        ldir.mkdir(parents=True, exist_ok=True)
        mesh_key = key_at(f)
        meta_path = ldir / "mesh.json"
        meta = load_json(meta_path) if meta_path.exists() else {}
        # the level whose mesh and finished cases this run keeps: a run adopts the previous attempt's, a dry run reads the
        # live or previous level where it lies and writes only its case files aside
        src = ldir
        if meta.get("key") != mesh_key:
            for cand in ([live / ldir.name] if dry_root else []) + [geom.previous_dir(sim.id) / ldir.name]:
                if (cand / "mesh.json").exists() and load_json(cand / "mesh.json").get("key") == mesh_key:
                    if dry_root:
                        src, meta = cand, load_json(cand / "mesh.json")
                    else:
                        shutil.rmtree(ldir)
                        shutil.copytree(cand, ldir)
                        meta = load_json(meta_path)
                    break
        built_now = (
            meta.get("key") != mesh_key
            or not (src / "mesh.su2").exists()
            or (tip_refinement is not None and (meta.get("tip_refinement") or {}).get("changed") is not True)
        )
        if built_now:
            src = ldir
            t0 = time.perf_counter()
            try:
                if kind == "stage":
                    built = stage_mesh(rgs, zb, sp0, f, sim, leak=leak, sources=row_sources)
                else:
                    built = [rotor_mesh(
                        rg,
                        z_in,
                        z_out,
                        sp0,
                        f,
                        sim,
                        leak=leak,
                        source=row_source,
                        interior_stations=(interior_station_planes, interior_station_ids),
                    ) if rg else
                             cascade_mesh(loop, z_in, z_out, pitch, sp0, f, source=cut)]
            except Exception as e:  # noqa: BLE001 -- a mesh that cannot be built is a failed analysis, recorded
                return failed(f"passage mesh at level {lv.label}: {type(e).__name__}: {e}")
            for k, (mesh, info) in enumerate(built):
                where = f"level {lv.label}" + (f" row {k + 1}" if kind == "stage" else "")
                if info["quality"].get("nonpositive"):
                    return failed(f"passage mesh at {where} has {info['quality']['nonpositive']} inverted cells")
                if info["quality"].get("nonconvex"):
                    return failed(f"passage mesh at {where} has {info['quality']['nonconvex']} non-convex cells (SU2 diverges on them)")
                if info["quality"].get("distorted"):
                    return failed(f"passage mesh at {where} has {info['quality']['distorted']} distorted hexahedra (SU2 diverges on them)")
                if info["quality"].get("failed_gates"):
                    return failed(f"passage mesh at {where} fails OpenGrid's {info['quality'].get('profile')} profile: "
                                  f"{', '.join(info['quality']['failed_gates'])}")
            build_s = time.perf_counter() - t0
            # each case's last solution outlives the old mesh's files, kept for a start on byte-identical mesh bytes
            if not dry_root and meta.get("key") and (ldir / "mesh.su2").exists():
                stash_solutions(ldir, root / SAME_MESH / ldir.name, {cid or "case" for cid in case_ids})
            for p in ldir.iterdir():
                (shutil.rmtree if p.is_dir() else Path.unlink)(p)
            t0 = time.perf_counter()
            tip_refusal = None
            if kind == "stage":
                stage_zones, stage_infos = [z for z, _ in built], [i for _, i in built]
                markers = write_stage(stage_zones, ldir)
                tip_record = None
                if tip_refinement is not None:
                    try:
                        tip_record = apply_stage_tip_refinement(ldir, stage_zones, stage_infos, markers, tip_refinement)
                    except (OSError, KeyError, TypeError, ValueError) as exc:
                        return failed(f"passage mesh at level {lv.label} tip refinement: {exc}")
                    if not tip_record["changed"]:
                        tip_refusal = tip_record["reason"]
                cells = sum(z.cells for z in stage_zones)
                zone_of = {n: k for k, (z, _) in enumerate(built) for n in z.patches}
                row_quality = [info["quality"] for info in stage_infos]
                meta = {"key": mesh_key, "passage": "stage", "mesher": "opengrid", "zones": stage_infos, "interfaces_mm": zb[1:-1],
                        "station_planes_mm": zb, "station_ids": station_ids, "row_names": rows, "cells": cells,
                        "markers": list(markers), "zone_of": zone_of,
                        "quality": {"cells": cells, "nonpositive": sum(int(q.get("nonpositive", 0)) for q in row_quality), "rows": row_quality},
                        "opengrid_build": build, "opengrid_seconds": round(sum(i["opengrid_seconds"] for _, i in built), 3)}
                if tip_record is not None:
                    meta["tip_refinement"] = tip_record
            elif kind == "cascade":
                mesh, info = built[0]
                markers = write_cascade(mesh, ldir)
                meta = {"key": mesh_key, **info, "cells": mesh.cell_count, "markers": list(markers), "opengrid_build": build}
            else:
                mesh, info = built[0]
                markers = (
                    write_rotor(mesh, ldir, (interior_station_planes, interior_station_ids))
                    if interior_station_planes
                    else write_rotor(mesh, ldir)
                )
                meta = {"key": mesh_key, **info, "cells": mesh.row.cell_count, "markers": list(markers), "opengrid_build": build}
            dump_json(ldir / "markers.json", markers)
            if info["passage"] == "cascade":
                dump_json(ldir / "blade_rows.json", info["blade_rows"])
            meta["mesh_seconds"] = round(build_s + time.perf_counter() - t0, 3)  # build and write, not the stale files' removal
            dump_json(meta_path, meta)
            if tip_refusal is not None:
                refusal = failed(f"passage mesh at level {lv.label} tip refinement refused: {tip_refusal}")
                refusal["tip_refinement"] = tip_record
                return refusal
            stash = root / SAME_MESH / ldir.name
            for d in sorted(stash.iterdir()) if stash.is_dir() and not dry_root else []:
                if not (d / "source.json").exists() or load_json(d / "source.json").get("mesh_sha256") != mesh_hash(ldir / "mesh.su2"):
                    drop_stash(d)  # other mesh bytes: never a start
        if kind == "stage":
            from opencad.sim.su2_stage_spans import check_automatic_stage_spans

            try:
                check_automatic_stage_spans(src / "mesh.su2", [zone_markers(k + 1, len(rgs)) for k in range(len(rgs))])
            except (OSError, ValueError) as exc:
                return failed(f"passage mesh at level {lv.label}: {exc}")
        if kind == "stage" and leak:
            zone = leak["row"] - 1
            strip = meta["zones"][zone].get("leak")
            if strip and strip.get("dual_normals_m2") is None:
                su2_leak_endpoint.recover_normals(src, zone, strip, np.asarray(rgs[zone]["origin"]) * MM,
                                                  np.asarray(rgs[zone]["axis"]), leak_dual_normals)
                if strip.get("dual_normals_m2") is None:  # the physical inlet profile also requires these areas
                    return failed(f"level {lv.label} hub inlet geometry: {strip.get('hub_area_unavailable')}")
        run_cases = []
        for cid in case_ids:
            v = values[cid]
            cdir = ldir / (cid or "case")
            cdir.mkdir(exist_ok=True)
            ramp: dict[str, Any] = {}
            if kind == "stage":
                files, keyed = stage_case(v, meta, sim, gs, rows=rgs, level=f)
                cold, hot = files.pop("case.cfg"), files.pop("warm.cfg")
                for name, text in files.items():
                    (cdir / name).write_text(text)
                if "final.cfg" not in files:
                    (cdir / "final.cfg").unlink(missing_ok=True)
                elif v["p_out"] is not None or v.get("p_fixed") is not None or outlet_treatment.kind == "giles-mass-flow":
                    # Cold fixed-pressure and diagnostic mass-flow cases settle first at the start relaxation.
                    ramp = {"start_relax_iterations": int(s.get("start_relax_iterations", s.get("step_iterations", 1500)))}
                key_text = keyed
                if v["p_out"] is None and v.get("p_fixed") is None:
                    revision = TWO_ROW_TARGET_REV if len(rgs) == 2 else STAGE_TARGET_REV
                    key_text += f"\nSTAGE_TARGET_REV= {revision}"
            else:
                cold = config(v, meta, sim, gs, warm=False, rotor=rg, level=f)
                hot = config(v, meta, sim, gs, warm=True, rotor=rg, level=f)
                key_text = single_row_key_text(cold, v, sim)
            stop = settle_stop(sim, rgs, gs, kind == "stage" or bool(leak))
            if terminal_case is not None and cid == terminal_case and "target" not in target_controls(v, sim):
                return failed(f"adaptive_terminal_case requires a single-row target-flow search: {cid}")
            if stop:  # a run stopped once settled ends elsewhere than one run to its ceiling
                key_text += "\n% SETTLE_STOP= " + json.dumps(stop, sort_keys=True)
            active_cells = (cell_request is not None and kind == "rotor" and v.get("p_fixed") is not None
                            and level_mesh_sha256(src) == cell_request.target_mesh_sha256)
            if active_cells:
                matched_cell_mesh = True
                key_text += "\n% CARRY_CELL_POINTS= " + cell_request.key()
            key = key_for_image(mesh_key, key_text)
            (cdir / "case.cfg").write_text(cold)
            (cdir / "warm.cfg").write_text(hot)
            if leak:
                lm = meta["zones"][leak["row"] - 1]["leak"] if kind == "stage" else meta["leak"]
                marker = zone_markers(leak["row"], len(rgs))["hub_leak"] if kind == "stage" else "hub_leak"
                profile = leak_profile(leak_state(v, lm, sim, gs, leak_row), marker)
                for name in (LEAK_PROFILE, *([f"{Path(LEAK_PROFILE).stem}_{leak['row'] - 1}.dat"] if kind == "stage" else [])):
                    (cdir / name).write_text(profile)
            rdir = src / cdir.name
            res = load_json(rdir / "result.json") if (rdir / "result.json").exists() else {}
            ceiling = math.ceil(int(s.get("iterations", 8000)) / min(f, 1.0))
            held = v.get("p_fixed") is not None and kind != "stage"
            done_its = int(res.get("iterations") or 0)
            if held:  # its run spans its jobs: done at its ceiling, or once SU2 stopped it and it is settled
                reuse = res.get("hash") == key and (done_its >= ceiling or bool(res.get("converged") and (res.get("settle") or {}).get("settled")))
            else:
                reuse = res.get("hash") == key and bool(res.get("converged") or done_its >= ceiling)
            started = load_json(rdir / "started.json") if (rdir / "started.json").exists() else {}
            if not reuse and not (held and res.get("hash") == key) and started.get("hash") == key and (rdir / "done.json").exists() \
                    and (rdir / "history.csv").exists():
                reuse = load_json(rdir / "done.json").get("code") == 0  # finished without its driver, or on another host
            if reuse and surface_interval:
                try:
                    cascade_surface_samples(rdir, surface_interval)
                except (OSError, ValueError, IndexError):
                    reuse = False
            if not dry_root and res.get("hash") == key:
                drop_stash(root / SAME_MESH / ldir.name / cdir.name)
            # a held case continues from its own last solution up to its ceiling; a held rotor level with a held run of its own at
            # another back pressure starts from that run's last solution (the run set aside whole), ramped to this pressure; one
            # with no run of its own from the same case's last solution under an earlier key on byte-identical mesh bytes; else
            # from the nearest coarser level's settled solution (or settings.carry_from's) carried to its points; else it is
            # throttled up cold. A case not held with no run of its own starts from its same-mesh solution at the same settings
            # before the previous case's (its search, if it has one, from that solution's back pressure)
            start: dict[str, Any] | None = res.get("start") if reuse else None
            resume: dict[str, Any] = {}
            if not held and not reuse and res.get("hash") != key:
                same = same_mesh_source(ldir.name, cdir.name, mesh_key, mesh_hash(src / "mesh.su2"), cold, key_text,
                                        target_controls(v, sim).get("target"))
                if same:
                    same, start = same_mesh_start(same, ldir, cdir, ceiling)
                    resume = {"same_mesh": True, "same_mesh_pressure": same["outlet_pressure"]}
            if held and not reuse:
                own = own_run(f, rdir, ldir.name, v, meta) if kind == "rotor" and res.get("hash") != key and not active_cells else None
                same = source = None
                if res.get("hash") != key and not own and not active_cells:
                    same = same_mesh_source(ldir.name, cdir.name, mesh_key, mesh_hash(src / "mesh.su2"), cold)
                if kind == "rotor" and res.get("hash") != key and not own and not same:
                    try:
                        source = settled_source(f, cdir.name, v) if s.get("carry_from") is None else named_source(f, s["carry_from"], cdir.name, v)
                    except ValueError as e:
                        return failed(f"level {lv.label}: {e}")
                    if active_cells and (not source or level_mesh_sha256(source["restart"].parent.parent) != cell_request.source_mesh_sha256):
                        return failed(f"level {lv.label}: carry_cell_points requires the registered source mesh and cross-grid restart")
                if res.get("hash") == key and (rdir / "restart.dat").exists() and done_its < ceiling:
                    resume = {"resume": "restart", "resume_iterations": ceiling - done_its}
                    start = {"kind": "continued", "held_iterations": done_its, "iterations": ceiling - done_its}
                elif own:
                    resume = {"resume": "initial", "resume_iterations": ceiling, "resume_from": own["pressure"]}
                    start = {"kind": "rebased", "from_pressure": own["pressure"], "source_iterations": own["iterations"],
                             "settled": own["settled"], "iterations": ceiling}
                    if not dry_root:
                        aside = set_aside(cdir, ldir, own["pressure"]) if own["dir"] == cdir else own["dir"]
                        shutil.copyfile(aside / "restart.dat", cdir / "initial.dat")
                        start |= {"source": str(aside), "source_sha256": _file_hash(cdir / "initial.dat")}
                elif same:
                    same, start = same_mesh_start(same, ldir, cdir, ceiling)
                    resume = {"resume": "initial", "resume_iterations": ceiling}
                    if same["outlet_pressure"] is not None and same["outlet_pressure"] != v["p_fixed"]:
                        resume["resume_from"] = start["from_pressure"] = same["outlet_pressure"]
                elif source:
                    resume = {"resume": "initial", "resume_iterations": ceiling}
                    start = {"kind": "carried", "from_level": source["label"], "source_iterations": source["iterations"], "iterations": ceiling}
                    if active_cells:
                        start["cell_points_request"] = cell_request.key()
                    if "settled" in source:  # named by carry_from
                        start |= {"source": "carry_from", "settled": source["settled"], "source_sha256": _file_hash(source["restart"])}
                    if not dry_root:
                        walls = cells = None
                        if active_cells:
                            source_cfg = source["restart"].parent / "warm.cfg"
                            cells = CellTransfer(cell_request, source["restart"].parent.parent, ldir,
                                                 source_cfg.read_text() if source_cfg.is_file() else "", hot)
                        requested_walls = s.get("carry_wall_conditions", False)
                        if not isinstance(requested_walls, bool):
                            return failed("carry_wall_conditions must be true or false")
                        try:
                            reason = "selected solver image has unqualified wall semantics"
                            if requested_walls and image in (IMAGE, REMOTE_IMAGE):
                                from opencad.sim.su2_carry_walls import from_level

                                walls, reason = from_level(source["restart"], ldir, hot, origin=rg["origin"] * MM,
                                                           axis=rg["axis"], blade_count=n_blades)
                            start["carry"] = carry_solution(source["restart"], np.load(ldir / "points.npy"), cdir / "initial.dat",
                                                            blade_count=n_blades, origin=rg["origin"] * MM, axis=rg["axis"],
                                                            wall_boundaries=walls, cell_transfer=cells)
                        except (KeyError, OSError, ValueError) as exc:
                            return failed(f"level {lv.label} cross-grid restart: {exc}")
                        if requested_walls and walls is None:
                            start["carry"]["wall_conditions"] = {"scope": "legacy", "protected": 0,
                                                                 "reason": reason}
                else:
                    start = {"kind": "throttled", "iterations": ceiling}
            run_cases.append({"id": cid, "dir": cdir.name, "key": key, "run": not reuse, "held": held, "start": start, **resume,
                              **({"hub_injection_key": key} if kind == "stage" and leak else {}),
                              "outlet_scale": n_out / n_blades,
                              "row_scales": [g["blade_count"] / n_blades for g in rgs] if kind == "stage" else None,
                              "leak": {"row": leak["row"], "kgs": leak["mass_flow_kgs"] / leak_row["blade_count"]} if leak else None,
                              "first_order": first_order_iterations(sim, kind),
                              "retain_stage_states": bool(s.get("retain_stage_states", False)) and kind == "stage",
                              **target_controls(v, sim), **ramp,
                              **({"settle_stop": stop} if stop else {}),
                              # the finest remote level brings back its solutions reduced, for handoff/flow.html
                              "fields": bool(remote_spec) and kind != "cascade" and f == min(lv_.factor for lv_ in levels)})
        prepared.append({"level": lv, "dir": ldir, "src": src, "meta": meta, "cases": run_cases, "built": built_now})
    if cell_request is not None and not matched_cell_mesh:
        return failed("carry_cell_points target mesh is absent from the requested held rotor levels")
    meshes = [_mesh_summary(p) for p in prepared]
    if kind == "cascade" and (sp0.cascade_wall_deviation or sp0.cascade_mesh_wall_s is not None or any(o.quantity in SURFACE_SERIES for o in obs)):
        try:
            bases = {_blade_coordinate_basis(p["meta"]) for p in prepared}
            if len(bases) != 1:
                raise ValueError("cascade curve levels have different section identities or coordinate bases")
            basis, _ = bases.pop()
            for mesh_info in meshes:
                mesh_info["blade_coordinate_basis"] = basis
            for p, mesh_info in zip(prepared, meshes, strict=True):
                meta, src = p["meta"], p["src"]
                if "blade_coordinate" in meta:
                    _check_blade_checkpoint(meta, src, mesh_hash(src / "mesh.su2"))
                if sp0.cascade_mesh_wall_s is not None:
                    _check_cascade_mesh_budget(load_json(src / "manifest.json"), sp0.cascade_mesh_wall_s)
                    if meta.get("cascade_mesh_wall_s") != sp0.cascade_mesh_wall_s:
                        raise ValueError("cascade mesh budget checkpoint does not agree with the request")
                    mesh_info["cascade_mesh_wall_s"] = sp0.cascade_mesh_wall_s
                if sp0.cascade_wall_deviation:
                    measured = load_json(src / "manifest.json")["quality"].get("wall_deviation")
                    _check_cascade_wall_deviation(measured, sp0, p["level"].factor)
                    if basis != BLADE_COORDINATE or measured != meta.get("wall_deviation"):
                        raise ValueError("canonical mesh and wall-deviation checkpoint do not agree")
                    mesh_info["wall_deviation"] = measured
        except (OSError, KeyError, ValueError, TypeError) as exc:
            return failed(f"cascade curve coordinate preflight: {exc}")
    if dry_root:
        return {"status": "dry-run", "observables": {}, "meshes": meshes, "runs": [{"case": c["id"], "level": p["level"].factor, "label": p["level"].label,
                "reuse": None if c["run"] else str(p["src"] / c["dir"]), "cells_estimate": p["meta"].get("cells"), "start": c["start"]}
                for p in prepared for c in p["cases"]]}
    # write the drivers and run every level that has work (remote: all at once, one node each; local: side by side with the
    # performance cores split in proportion to the cells, so the levels finish together)
    pending = [p for p in prepared if any(c["run"] for c in p["cases"])]
    runs_meta: dict[str, dict[str, Any]] = {}

    def launch(wave: list[dict[str, Any]]) -> None:
        if "processes" in s:
            split = [int(s["processes"])] * len(wave)
            lanes = max(1, min(len(wave), _local_cores() // split[0]))
        else:
            split = _rank_split([float(p["meta"].get("cells") or 1) for p in wave], _local_cores())
            lanes = max(1, len(wave))
        jobs = []
        for p, local_ranks in zip(wave, split):
            ldir = p["dir"]
            guest_driver, checkpoint_pull = su2_checkpoints.stage(
                ldir, p["cases"], checkpoint_requests, p["level"].label, image, mesh_hash, DRIVER)
            trial_pull = []
            surface_pull = [f"{c['dir']}/run.cfg" for c in p["cases"] if c["run"]] if s.get("cascade_surface_convergence") else []
            for c in p["cases"]:
                if c["run"]:
                    cdir = ldir / c["dir"]
                    if s.get("cascade_surface_convergence"):
                        (cdir / "run.cfg").unlink(missing_ok=True)
                    if terminal_case is not None and c["id"] == terminal_case:
                        c["terminal_identity"] = {"occurrence": uuid.uuid4().hex, "case": c["dir"],
                                                  "key": c["key"], "level": p["level"].label}
                        shutil.copyfile(su2_terminal.__file__, ldir / "su2_terminal.py")
                        trial_pull.append(f"{c['dir']}/run.cfg")
                    if trial_bytes and kind == "rotor" and c.get("target") and not c.get("held"):
                        token = uuid.uuid4().hex
                        mesh_id = mesh_hash(ldir / "mesh.su2")
                        geometry = su2_trials.station_support(ldir, root / "search-evidence", trial_bytes)
                        c["search_evidence"] = {"occurrence": token, "case": c["dir"], "key": c["key"], "level": p["level"].label,
                                                "mesh_sha256": mesh_id, "stations": geometry, "image": image, "inlet": su2_trials.expected_inlet(cdir),
                                                "blade_count": n_blades,
                                                "axis": axis_vec.tolist(), "origin_m": (origin * MM).tolist(), "gas": gs,
                                                "target_per_passage": c["target"], "byte_limit": trial_bytes}
                        trial_pull.append(f"{c['dir']}/searchtrial-{token}-*.tar")
                    if surface_interval:
                        for prior_surface in cdir.glob("surface_flow_*.dat"):
                            if re.fullmatch(r"surface_flow_[0-9]{6,}\.dat", prior_surface.name):
                                prior_surface.unlink()
                    if c.get("resume") == "restart":
                        keep_job(cdir)  # the held run's finished jobs stay part of it
                    for name in ("done.json", "result.json", "log.su2", "history.csv", "surface_flow.dat"):
                        (cdir / name).unlink(missing_ok=True)
                    dump_json(cdir / "started.json", {"hash": c["key"],
                                                      **({"stage_checkpoint": c["stage_checkpoint"]} if c.get("stage_checkpoint") else {}),
                                                      **({"terminal_identity": c["terminal_identity"]} if c.get("terminal_identity") else {}),
                                                      **({"search_evidence": c["search_evidence"]} if c.get("search_evidence") else {})})
            if any(c.get("search_evidence") for c in p["cases"]):
                shutil.copyfile(su2_trials.__file__, ldir / "su2_trials.py")
            case_list = {"cases": [{k: v for k, v in c.items() if k not in ("id", "key", "start")} for c in p["cases"]]}
            if kind == "stage" and leak:
                zone = leak["row"] - 1
                case_list["hub_injection"] = su2_leak_endpoint.stage(ldir, zone, rgs[zone]["blade_count"], p["meta"]["zones"])
            dump_json(ldir / "cases.json", case_list)
            if (ldir / "remote.json").exists() and any(c["run"] and c.get("resume") == "restart" for c in p["cases"]):
                (ldir / "remote.json").replace(ldir / f"remote_{1 + len(list(ldir.glob('remote_*.json')))}.json")
            (ldir / "remote.json").unlink(missing_ok=True)  # an earlier job's record; a remote job writes its own
            (ldir / "drive.py").write_text(guest_driver)
            ranks = "$(nproc)" if remote_spec else str(local_ranks)
            (ldir / "Allrun").write_text(ALLRUN.format(ranks=ranks, shm=LOCAL_SHM if rt == "container" else ""))
            # every rank reads and partitions the whole mesh before it holds its share; a remote node is the job's alone
            mem = None if remote_spec else f"{max(6, math.ceil(p['meta'].get('cells', 0) * 6e-6 + 0.25 * local_ranks) + 4)}G"
            jobs.append({"case_dir": ldir, "image": image, "argv": ["bash", "/case/Allrun"], "cpus": None if remote_spec else int(ranks),
                         # a finer level's cases take as much longer as it has more cells: 12 h at level 1.0
                         "memory": mem, "timeout": float(s.get("timeout_s") or 43200 / min(p["level"].factor, 1.0) ** 3), "log": ldir / "log.container",
                         "pull": PULL + trial_pull + checkpoint_pull + surface_pull, "exclude": PULL_EXCLUDE, "upload_exclude": [*FAILED_ATTEMPT_UPLOAD_EXCLUDE, "stage-checkpoint-*", "pressure-search-recovery", "pressure-search-recovery-*", "searchtrial-*.tar", ".trial-*.tmp"],
                         "monitor": {"solver": "su2", "simulation": sim.id, "level": p["level"].label,
                                     "cells": p["meta"].get("cells"), "cases": [c["dir"] for c in p["cases"] if c["run"]]}})
        if remote_spec:
            from opencad.sim import remote

            results = remote.run_many(jobs, remote_spec)
        else:
            from concurrent.futures import ThreadPoolExecutor

            def local(j: dict[str, Any]) -> dict[str, Any]:
                return runtime.run(j["image"], j["argv"], mounts={j["case_dir"]: "/case"}, workdir="/case", rt=rt, cpus=j["cpus"],
                                   memory=j["memory"], timeout=j["timeout"], log=j["log"])

            with ThreadPoolExecutor(max_workers=lanes) as pool:
                results = list(pool.map(local, jobs))
        for j, r in zip(jobs, results):
            runs_meta[str(j["case_dir"])] = r

    def pressures(p: dict[str, Any]) -> dict[str, float]:
        out = {}
        for c in p["cases"]:
            done = p["dir"] / c["dir"] / "done.json"
            d = load_json(done) if done.exists() else {}
            if d.get("code") == 0 and d.get("outlet_pressure"):
                out[c["id"]] = float(d["outlet_pressure"])
        return out

    # a back-pressure search from scratch is the slow part of a target-mass-flow case: when one is due, the coarsest level runs
    # first and each case's converged back pressure starts the finer levels' searches
    known: dict[str, float] = {}
    for p in prepared:
        if p not in pending:
            known.update(pressures(p))
    searching = any(c.get("target") and c["run"] and c["id"] not in known for p in pending for c in p["cases"])
    first = min(pending, key=lambda p: float(p["meta"].get("cells") or 0)) if pending else None
    waves = [[first], [p for p in pending if p is not first]] if searching and len(pending) > 1 else [pending]
    for wave in waves:
        if not wave:
            continue
        for p in wave:
            for c in p["cases"]:
                if c.get("target") and c["id"] in known:
                    c["p_hint"] = known[c["id"]]
        launch(wave)
        for p in wave:
            known.update(pressures(p))
    # parse
    rows: dict[str, list[dict[str, Any]]] = {}
    series: dict[str, dict[str, Any]] = {}
    runs, errors, balances, interface_balances = [], [], [], []
    terminal_evidence: dict[str, list[dict[str, Any]]] = {}
    obs_by_case: dict[Any, list[Any]] = {}
    for o in obs:
        obs_by_case.setdefault(o.case, []).append(o)
    solvers: dict[str, dict[str, Any]] = {}
    for p in prepared:
        lv, ldir, meta = p["level"], p["dir"], p["meta"]
        markers = load_json(ldir / "markers.json")
        # a level none of whose solves ran now keeps the solver its job recorded, not this invocation's image
        r_job = runs_meta.get(str(ldir)) or ({} if p in pending else recorded_solver(ldir))
        solvers[lv.label] = r_job
        for c in p["cases"]:
            cid, cdir = c["id"], ldir / c["dir"]
            done = load_json(cdir / "done.json") if (cdir / "done.json").exists() else {}
            conditions = {
                "speed_rpm": values[cid].get("rpm"),
                "inlet_total_pressure_pa": values[cid].get("p0"),
                "inlet_total_temperature_k": values[cid].get("t0"),
            }
            search_steps = done.get("steps") or []
            search_boundary = next(
                (
                    {"pressure_pa": step.get("p"), "mass_flow": step.get("mass_flow")}
                    for step in reversed(search_steps)
                    if step.get("stalled") and step.get("mass_flow") is not None
                ),
                None,
            )
            if search_boundary and rg:
                search_boundary["mass_flow"] = float(search_boundary["mass_flow"]) * n_blades
            jobs = 1 + sum(1 for q in cdir.glob("history_*.csv") if _job_number(q, "history") is not None) if c.get("held") else 1
            rec = {"case": cid, "level": lv.factor, "label": lv.label, "cells": meta.get("cells"), "reused": not c["run"],
                   **({"unresolved": done["unresolved"]} if done.get("unresolved") else {}),
                   "code": done.get("code"), "seconds": done.get("seconds"), "warm": done.get("warm"), "retries": done.get("retries"),
                   "start": c.get("start"), "jobs": jobs,
                   "image": r_job.get("image"), "digest": r_job.get("digest"),
                   "runtime": r_job.get("runtime"), "host": r_job.get("host"), "mesh": {k: meta.get(k) for k in ("passage", "counts", "blade_layers",
                   "gap_layers", "clearance_mm", "quality", "tip_refinement", "mesh_seconds", "manifest_semantic_sha256",
                   "interior_station_planes_mm", "interior_station_ids")}, "conditions": conditions,
                   "search_boundary": search_boundary}
            if trial_bytes and kind == "rotor" and c.get("target") and not c.get("held"):
                rec["search_evidence"] = su2_trials.report(cdir, root / "search-evidence", c, lv.label, done)
            if (cid, lv.label) in checkpoint_requests:
                rec["stage_checkpoint"] = (su2_checkpoints.report(cdir, c["stage_checkpoint"], root / "stage-checkpoints") if c.get("stage_checkpoint")
                                           else {"status": "cached_without_new_occurrence"})
            lm = (meta["zones"][leak["row"] - 1] if kind == "stage" else meta).get("leak") if leak else None
            if kind == "stage" and leak:
                zone = leak["row"] - 1
                support = su2_leak_endpoint.geometry(zone, rgs[zone]["blade_count"], meta["zones"], markers)
                rec["hub_injection_endpoint"] = su2_leak_endpoint.reported(cdir, done, c["key"], support)
            if lm:
                rec["mesh"]["leak"] = {k: lm[k] for k in ("z_mm", "gap_mm", "band_mm", "nodes", "free", "area_mm2", "gap_area_mm2")}
            if c["run"] and (done.get("code") != 0 or not (cdir / "history.csv").exists()):
                tail_log = (cdir / "log.su2").read_text(errors="replace")[-1200:] if (cdir / "log.su2").exists() else (ldir / "log.container").read_text(errors="replace")[-1200:] if (ldir / "log.container").exists() else ""
                branch_status, why = case_failure(done, tail_log)
                errors.append(f"SU2 case {cid} level {lv.label} failed (exit {done.get('code')}, job {r_job.get('code')}): {why}")
                result_hashes = {
                    path.name: _file_hash(path)
                    for path in sorted(cdir.iterdir())
                    if path.is_file()
                    and (
                        path.name in ("history.csv", "done.json", "result.json")
                        or path.name.startswith("surface_flow")
                    )
                }
                runs.append({**rec, "status": "failed", "branch_status": branch_status,
                             "branch_reason": why, "result_hashes": result_hashes})
                continue
            try:
                h = held_history(cdir) if c.get("held") else read_history(cdir / "history.csv")
                if surface_interval:
                    rec["surface_samples"] = cascade_surface_samples(cdir, surface_interval, None if c.get("held") else h)
                if meta.get("passage") == "stage":
                    interface = stage_interface_balance(h, [int(row["blade_count"]) for row in meta["zones"]])
                    for row in interface:
                        row["history_converged"] = False
                    rec["interface_conservation"] = interface
                    interface_balances.extend(interface)
                    h = stage_history(h)
                v = values[cid]
                dim = 3 if rg else 2
                a = axis_vec
                pts_in, surf_in, elems_in = _zone_surface(ldir, cdir, meta, "inlet")
                pin = plane_averages(surf_in, elems_in, _marker_points(pts_in, np.asarray(markers["inlet"]), surf_in, dim), gs, a, dim,
                                     origin=origin * MM if rg else None)
                pout_lines = (
                    {}
                    if station_source == "interior"
                    else {
                        o.id: (np.asarray(o.line[0], float) * MM, np.asarray(o.line[1], float) * MM)
                        for o in obs_by_case.get(cid, []) + obs_by_case.get(None, [])
                        if getattr(o, "line", None) is not None
                    }
                )
                points, surf, elems = _zone_surface(ldir, cdir, meta, "outlet")
                pout = plane_averages(surf, elems, _marker_points(points, np.asarray(markers["outlet"]), surf, dim), gs, a, dim,
                                      origin=origin * MM if rg else None, line=next(iter(pout_lines.values()), None))
                if kind == "stage":
                    station_rows, row_rows = stage_reductions(ldir, cdir, meta, markers, rgs, gs, a, origin)
                else:
                    station_rows, row_rows = [], []
                station_report = None
                if kind == "rotor" and meta.get("interior_station_planes_mm"):
                    station_geometry = load_json(ldir / "interior-stations.json")
                    station_report = rotor_station_report(
                        np.load(ldir / "points.npy"),
                        cdir / "restart.dat",
                        station_geometry,
                        int(rg["blade_count"]),
                        gs,
                        machine=str(s.get("machine", "compressor")),
                        measurement_operator=rotor_measurement_operator(
                            [float(value) for value in meta["interior_station_planes_mm"]]
                        ),
                    )
            except Exception as e:  # noqa: BLE001 -- one unreadable case is reported, the others still count
                errors.append(f"SU2 case {cid} level {lv.label}: results unreadable: {type(e).__name__}: {e}")
                runs.append({**rec, "status": "failed"})
                continue
            g = gs["gamma"]
            pr = pout["p0"] / pin["p0"]
            tr = pout["t0"] / pin["t0"]
            machine = str(s.get("machine", "compressor" if rg else "turbine"))
            eff = (pr ** ((g - 1) / g) - 1) / (tr - 1) if machine == "compressor" else (1 - tr) / (1 - pr ** ((g - 1) / g))
            scale, scale_out = (n_blades, n_out) if rg else (1.0, 1.0)
            # a stage's flow is its inlet's, as an orifice upstream measures it: the mixing planes lose some on the way out,
            # and a hub leak adds some
            stage = kind == "stage" or bool(leak)
            mdot = abs(pin["mass_flow"]) * scale if stage else abs(pout["mass_flow"]) * scale_out
            final = {"total_pressure_ratio": pr, "total_temperature_ratio": tr, "isentropic_efficiency": eff, "mass_flow": mdot,
                     "exit_flow_angle": pout["angle"]}
            selected_inlet = {k: pin[k] for k in ("p0", "t0", "mass_flow")}
            selected_outlet = {k: pout[k] for k in ("p0", "t0", "mass_flow", "angle")}
            physical_boundaries = None
            if station_source == "interior":
                physical_boundaries = {"inlet": selected_inlet, "outlet": selected_outlet}
                try:
                    final, selected_inlet, selected_outlet = interior_observable_values(
                        station_report or {},
                        gamma=float(g),
                        machine=machine,
                        inlet_scale=scale,
                        outlet_scale=scale_out,
                        inlet_flow=stage,
                    )
                except (KeyError, TypeError, ValueError) as exc:
                    errors.append(f"SU2 case {cid} level {lv.label}: interior observable reduction refused: {exc}")
                    runs.append({**rec, "status": "failed", "interior_station_report": station_report})
                    continue
                mdot = final["mass_flow"]
            hist = {"total_pressure_ratio": h.get("TotPressureOut_1", np.array([])) / np.maximum(h.get("TotPressureIn_1", np.array([1.0])), 1e-30),
                    "total_temperature_ratio": h.get("TotTemperatureOut_1", np.array([])) / np.maximum(h.get("TotTemperatureIn_1", np.array([1.0])), 1e-30),
                    "mass_flow": np.abs(h.get("MassFlowIn_1" if stage else "MassFlowOut_1", np.array([]))) * (scale if stage else scale_out)}
            hp, ht = hist["total_pressure_ratio"], hist["total_temperature_ratio"]
            if len(hp) and len(ht):
                hist["isentropic_efficiency"] = (hp ** ((g - 1) / g) - 1) / np.where(np.abs(ht - 1) > 1e-12, ht - 1, 1e-12) if machine == "compressor" \
                    else (1 - ht) / np.where(np.abs(1 - hp ** ((g - 1) / g)) > 1e-12, 1 - hp ** ((g - 1) / g), 1e-12)
            if "AbsFlowAngleOut_1" in h:
                hist["exit_flow_angle"] = h["AbsFlowAngleOut_1"]
            if terminal_case is not None and cid == terminal_case:
                started_path = cdir / "started.json"
                terminal_series = _terminal_monitors(cdir / "history.csv", h, c["settle_stop"])
                admission = su2_terminal.verify(cdir, done, load_json(started_path) if started_path.is_file() else {},
                                                c["key"], cdir.name, lv.label, c["settle_stop"],
                                                terminal_series, h.get("rms[Rho]", []), h.get("Inner_Iter", []))
                rec["terminal_admission"] = admission
                for o in obs_by_case.get(cid, []) + obs_by_case.get(None, []):
                    terminal_evidence.setdefault(o.id, []).append({"case": cid, "level": lv.label, **admission})
            m_in = abs(float(np.mean(h.get("MassFlowIn_1", [np.nan])[-50:]))) * scale
            m_out = abs(float(np.mean(h.get("MassFlowOut_1", [np.nan])[-50:]))) * scale_out
            boundary_mass = boundary_mass_conservation(
                m_in, m_out, float(leak["mass_flow_kgs"]) if leak else 0.0
            )
            if boundary_mass is not None:
                balances.append(boundary_mass["relative_balance"])
            n_it = len(h.get("Inner_Iter", []))
            solve_log = (cdir / "log.su2").read_text(errors="replace") if (cdir / "log.su2").is_file() else ""
            conv = "convergence criteria satisfied" in solve_log.lower()
            if s.get("cascade_surface_convergence"):
                try:
                    applied = cascade_surface_criteria((cdir / "run.cfg").read_text())
                    requested = cascade_surface_criteria((cdir / "case.cfg").read_text())
                    if applied != requested or applied[0] != (v["t_wall"] is not None):
                        raise ValueError("applied surface convergence policy differs from the requested cascade")
                    surface_report = cascade_surface_report(solve_log, h, isothermal=applied[0], criteria=applied[1:])
                except (OSError, ValueError) as error:
                    surface_report = {"passed": False, "reason": str(error)}
                rec["surface_convergence"] = surface_report
                conv = surface_report["passed"]
            for row in rec.get("interface_conservation") or []:
                row["history_converged"] = bool(conv)
            settled = None
            if c.get("held"):  # over its whole held run, and against the job before for the reduced values
                kept = sorted((q for q in cdir.glob("result_*.json") if _job_number(q, "result") is not None), key=lambda q: _job_number(q, "result"))
                last_job = len(read_history(cdir / "history.csv").get("Inner_Iter", []))
                settled = settle(hist, final, load_json(kept[-1]).get("values") if kept else None,
                                 previous_end=n_it - last_job if kept else None)
                rec["settle"] = settled
            # a held oscillation's last half peak-to-peak (D76), scaled to the reduced value, bounds its iterative u from below
            osc_u = {q: abs(m["u_oscillation"] * final[q] / m["last"]) for q, m in ((settled or {}).get("monitors") or {}).items()
                     if "u_oscillation" in m and m.get("last")}
            target_flow = terminal_flow_check(c, scale, mdot)
            if target_flow is not None:
                rec["target_flow"] = target_flow
            dump_json(cdir / "result.json", {"hash": c["key"], "iterations": n_it, "converged": conv, "code": done.get("code", 0),
                                              **({"hub_injection_endpoint": rec["hub_injection_endpoint"]} if "hub_injection_endpoint" in rec else {}),
                                              **({"surface_samples": rec["surface_samples"]} if surface_interval else {}),
                                              **({"surface_convergence": rec["surface_convergence"]} if "surface_convergence" in rec else {}),
                                              **({"image_digest": image.rsplit("@", 1)[-1]} if remote_spec else {}),
                                              **({"target_flow": target_flow} if target_flow is not None else {}),
                                              "values": final, "inlet": selected_inlet, "outlet": selected_outlet,
                                              **(observable_station_identity(station_source)),
                                              **({"physical_boundary_reductions": physical_boundaries} if physical_boundaries is not None else {}),
                                              **({"boundary_mass_conservation": boundary_mass} if boundary_mass is not None else {}),
                                              **({"interior_station_report": station_report} if station_report is not None else {}),
                                              "outlet_pressure": done.get("outlet_pressure"), "steps": done.get("steps"),
                                              **({"search_evidence": rec["search_evidence"]} if "search_evidence" in rec else {}),
                                              **({"target": c["target"]} if c.get("target") is not None else {}),
                                              **({"diagnostic_target": c["diagnostic_target"]} if c.get("diagnostic_target") is not None else {}),
                                              **({"settle": settled, "jobs": jobs, "start": c.get("start")} if c.get("held") else
                                                 {"start": c["start"]} if c.get("start") else {})})
            if c["run"]:
                drop_stash(root / SAME_MESH / ldir.name / c["dir"])  # the level's own run has a result: its start is no longer needed
            numerical = {}
            for quantity, value in final.items():
                hseries = hist.get(quantity)
                tail_stats = tail(hseries) if hseries is not None and len(hseries) > 10 else {"std": 0.0, "drift": None}
                mean = float(np.mean(hseries[-max(1, round(len(hseries) * TAIL)):])) if hseries is not None and len(hseries) else float(value)
                ratio = float(value) / mean if mean and math.isfinite(mean) else 1.0
                u_it = abs(float(tail_stats["std"]) * ratio)
                numerical[quantity] = {"u_iteration": max(u_it, osc_u[quantity]) if quantity in osc_u else u_it, "drift": tail_stats.get("drift")}
            if (
                not conv
                and not s.get("cascade_surface_convergence")
                and run_settled(
                    numerical,
                    values=final,
                    iterations=n_it,
                    min_iterations=int(s.get("min_iterations", 1500)),
                    code=int(done.get("code", 0)),
                )
            ):
                conv = True
                for row in rec.get("interface_conservation") or []:
                    row["history_converged"] = True
                cached_res = load_json(cdir / "result.json")
                cached_res["converged"] = True
                dump_json(cdir / "result.json", cached_res)
            result_hashes = {
                path.name: _file_hash(path)
                for path in sorted(cdir.iterdir())
                if path.is_file()
                and (
                    path.name in ("history.csv", "done.json", "result.json")
                    or path.name.startswith("surface_flow")
                    or _job_number(path, "history") is not None
                )
            }
            terminal = rec.get("terminal_admission")
            stable = (terminal["status"] == "admitted") if terminal else conv
            reason = terminal["reason"] if terminal else ("convergence criteria satisfied" if conv else "finite run did not satisfy convergence criteria")
            off_target = target_flow is not None and not target_flow["ok"]
            if off_target:
                reason = (f"terminal mass flow {mdot:.8g} kg/s is outside the target range "
                          f"[{target_flow['min_kg_s']:.8g}, {target_flow['max_kg_s']:.8g}] kg/s")
                errors.append(f"SU2 case {cid} level {lv.label}: {reason} (outlet {done.get('outlet_pressure')} Pa)")
            runs.append({**rec, "status": "failed" if off_target else "ok", "branch_status": "stable" if stable and not off_target else "censored",
                         "branch_reason": reason,
                         "iterations": n_it, "converged": conv, "values": final, "inlet": selected_inlet,
                         "outlet": selected_outlet,
                         **(observable_station_identity(station_source)),
                         **({"physical_boundary_reductions": physical_boundaries} if physical_boundaries is not None else {}),
                         **({"boundary_mass_conservation": boundary_mass} if boundary_mass is not None else {}),
                         **({"interior_station_report": station_report} if station_report is not None else {}),
                         "numerical": numerical, "station_reductions": station_rows, "row_reductions": row_rows,
                         "result_hashes": result_hashes,
                         "outlet_pressure": done.get("outlet_pressure"), "search_steps": len(search_steps)})
            if off_target:  # Retain the measured run at its actual flow and exclude it from this target's ladder.
                continue
            for o in obs_by_case.get(cid, []) + ([] if cid is None else obs_by_case.get(None, [])):
                qty = o.quantity
                if station_source == "interior" and getattr(o, "line", None) is not None:
                    continue
                if getattr(o, "line", None) is not None and qty in ("total_pressure_ratio", "total_temperature_ratio", "isentropic_efficiency", "exit_flow_angle"):
                    prof = pout.get("profile") or []
                    xs = [b["span_pct"] for b in prof]
                    ys = []
                    for b in prof:
                        bpr, btr = b["p0"] / pin["p0"], b["t0"] / pin["t0"]
                        ys.append({"total_pressure_ratio": bpr, "total_temperature_ratio": btr, "exit_flow_angle": b["angle"],
                                   "isentropic_efficiency": (bpr ** ((g - 1) / g) - 1) / (btr - 1) if btr != 1 else float("nan")}[qty])
                    if xs:
                        series.setdefault(o.id, {})[lv.label] = {"x": xs, "y": ys}
                        val = float(np.average(ys))
                        rows.setdefault(o.id, []).append({"label": lv.label, "factor": lv.factor, "regions": {}, "value": val, "last": val,
                                                          "u_iteration": 0.0, "drift": None, "samples": 1, "cells": meta.get("cells"), "iterations": n_it,
                                                          "dim": dim})
                elif qty in SURFACE_SERIES and not rg:
                    rows_ids = load_json(ldir / "blade_rows.json")
                    ser = blade_series(surf, meta, points, {k: np.asarray(v_) for k, v_ in rows_ids.items()}, float(v["p0"]), float(v["t0"]), v["t_wall"], gs)
                    if qty in ser:
                        series.setdefault(o.id, {})[lv.label] = ser[qty]
                        xs, ys = np.asarray(ser[qty]["x"]), np.asarray(ser[qty]["y"])
                        k = np.argsort(xs)
                        # the ladder follows the series' mean along the surface: a mean over its nodes moves with where the finer
                        # level puts them
                        val = float(np.trapezoid(ys[k], xs[k]) / max(float(xs[k][-1] - xs[k][0]), 1e-12))
                        rows.setdefault(o.id, []).append({"label": lv.label, "factor": lv.factor, "regions": {}, "value": val, "last": val,
                                                          "u_iteration": 0.0, "drift": None, "samples": 1, "cells": meta.get("cells"), "iterations": n_it,
                                                          "dim": dim})
                elif qty in SCALARS:
                    hseries = hist.get(qty)
                    st = tail(hseries) if hseries is not None and len(hseries) > 10 else {"mean": final[qty], "std": 0.0, "drift": None, "samples": 1, "last": final[qty]}
                    ratio = final[qty] / st["mean"] if st["mean"] not in (0, None) and math.isfinite(st["mean"]) and st["mean"] != 0 else 1.0
                    rows.setdefault(o.id, []).append({"label": lv.label, "factor": lv.factor, "regions": {}, "value": float(final[qty]),
                                                      "last": float(final[qty]), "u_iteration": max(abs(float(st["std"]) * ratio), osc_u.get(qty, 0.0)),
                                                      "drift": st.get("drift"), "samples": st.get("samples"), "cells": meta.get("cells"), "iterations": n_it,
                                                      "dim": dim})
    if not any(r.get("status") == "ok" for r in runs):
        return failed("; ".join(errors) or "no SU2 case ran", runs=runs, meshes=meshes)
    tol = float(s.get("refinement_tolerance", 0.05))
    studies, out = {}, {}
    for o in obs:
        records = rows.get(o.id, [])
        if station_source == "interior" and getattr(o, "line", None) is not None:
            censored = observable_mesh_study(o.id, [], None, s, expected=len(levels))
            censored.update(
                resolved=False,
                unresolved_because=[INTERIOR_PROFILE_UNAVAILABLE],
                mesh_levels=[],
                values=[],
            )
            prediction = predict([], censored, o.unit, o.case)
            prediction.update(
                reason=INTERIOR_PROFILE_UNAVAILABLE,
                branch_status="censored",
                scorable=False,
                resolved=False,
                unresolved_because=[INTERIOR_PROFILE_UNAVAILABLE],
            )
            out[o.id] = prediction
            continue
        studies[o.id] = observable_mesh_study(o.id, records, series.get(o.id), s, expected=len(levels), quantity=o.quantity)
        qualified_case = terminal_case is not None and terminal_case in case_ids and o.case in (None, terminal_case)
        admission = terminal_evidence.get(o.id, [])
        if qualified_case:
            studies[o.id] = su2_terminal.qualify(studies[o.id], admission, [lv.label for lv in levels])
        pr_ = predict(records, studies[o.id], o.unit, o.case)
        if outlet_treatment.role == "diagnostic":
            pr_.update(scorable=False, cache_namespace="diagnostics")
        if qualified_case:
            pr_.update(mesh_resolved=studies[o.id]["mesh_resolved"], terminal_admission=admission)
        if o.id in series and pr_.get("status") == "ok":
            finest = rows[o.id][-1]["label"]
            pr_["series"] = series[o.id].get(finest)
            pr_["series_levels"] = series[o.id]
            pr_["series_discretisation"] = studies[o.id]["series_discretisation"]
        out[o.id] = pr_
    worst = max(balances, default=None)
    mb_tol = float(s.get("mass_balance_tolerance", 0.005))
    # the study's solver is the one every solve ran on, a reused level's as its job recorded it; when they differ, this
    # invocation's, each run keeping its own
    ran_on = {(j.get("image"), j.get("runtime"), j.get("digest")) for j in solvers.values() if j.get("image")}
    if len(ran_on) == 1:
        image, rt, digest = next(iter(ran_on))
    else:
        digest = next((r.get("digest") for r in runs_meta.values() if r.get("digest")), None)
    clearances = [float(row["clearance"]) for row in ([rg] if rg else rgs) if row and row.get("clearance") is not None]
    model, assumptions = method_metadata(sim, kind, image, leak=leak, clearance_mm=min(clearances) if clearances else None)
    conservation = {"mass_balance": {"value": worst, "tolerance": mb_tol, "ok": worst is not None and worst <= mb_tol}} if balances else {}
    if interface_balances:
        for quantity, check in stage_interface_checks(interface_balances, s).items():
            conservation[f"interface_{quantity}"] = check
    turbulence_model = str(s.get("turbulence_model", "SST")).upper()
    effective_sa_options = sa_options(s, turbulence_model)
    turbulence = turbulence_model
    if s.get("sst_options"):
        turbulence += "-" + "-".join(_names(s["sst_options"]))
    if effective_sa_options:
        turbulence += "-" + "-".join(effective_sa_options)
    return {"status": "ok", "solver": {"name": "su2", "image": image, "runtime": rt, "digest": digest,
                                       **({"patchset": patchset_of(image)} if patchset_of(image) else {})},
            "method_identity": {"image": image.split("@", 1)[0], "digest": digest or (image.split("@", 1)[1] if "@" in image else None),
                                "mesh_rev": MESH_REV[kind], "solve_rev": SOLVE_REV,
                                "oh_rev": OG_STAGE_REV if kind == "stage" else None,
                                **({"stage_tip_refinement": tip_refinement} if tip_refinement is not None else {}),
                                **({"outlet_treatment": outlet_treatment.record()} if outlet_treatment.role == "diagnostic" else {}),
                                "turbulence": turbulence,
                                **({"sa_options": effective_sa_options} if effective_sa_options else {}),
                                "station_planes_mm": zb if kind == "stage" else [z_in, z_out],
                                "station_ids": station_ids,
                                **({"interior_station_planes_mm": interior_station_planes,
                                    "interior_station_ids": interior_station_ids} if interior_station_planes else {}),
                                **observable_station_identity(station_source),
                                **({"measurement_operator": f"{operator.id}@{operator.version}",
                                    "measurement_operator_hash": operator.hash}
                                   if (operator := rotor_measurement_operator(interior_station_planes)) is not None else {}),
                                **({"patchset": patchset_of(image)["sha256sums"]} if patchset_of(image) else {})},
            "model": model, "observables": out, "meshes": meshes, "runs": runs, "errors": errors,
            "conservation": conservation,
            "refinement": refinement(studies, tol, []) if len(levels) > 1 else None,
            "assumptions": assumptions}
