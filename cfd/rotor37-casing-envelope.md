# Rotor 37 casing thermal model envelope

Status: unavailable as a converged numerical envelope.

The retained matched-flow adiabatic-wall result places near-casing gas total
temperature at least 2.32 K above the experimental band while the midspan
control agrees. Bruna and Turner's 288.15 K casing condition is a modeling
assumption, not a measured Rotor 37 casing temperature.

OpenCAD now supports a casing-only sensitivity with:

```yaml
wall_temperatures_k: '{"shroud":288.15}'
```

Blade and hub markers remain adiabatic. It also supports the independently
isolated `SA_OPTIONS= ROTATION`, entropy-fix and source-bound leakage-prior
arms.

No converged extended-passage control exists from which to run those pairs.
The stock Giles near-stall coarse arm exhausted 13,830.5 solver seconds during
the first-order rotation ramp at update 650, before full speed or a terminal
restart. Running model variants from that transient would not define a casing
envelope.

Therefore:

- do not add a casing-derived `u_input` or widen the score;
- retain the adiabatic result and its measured miss;
- report the isothermal endpoint as unavailable, not zero effect;
- reopen only from a common converged, flow-matched control.

Independent evidence needed for a scoring prior remains the metal casing
temperature or heat flux, with shot ID, axial/circumferential position,
timing, inlet reference and uncertainty. Until then, the eventual adiabatic
versus 288.15 K spread is a model-form sensitivity only.
