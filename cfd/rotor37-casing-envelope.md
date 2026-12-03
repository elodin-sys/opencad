# Rotor 37 casing thermal model

Adiabatic walls are the design default for Rotor 37 and other compressor rotors. The adiabatic-wall
result places near-casing gas total temperature at least 2.32 K above the experimental band while the
midspan agrees. Bruna and Turner's 288.15 K casing condition is a modelling assumption, not a measured
Rotor 37 casing temperature.

OpenCAD supports a casing-only isothermal sensitivity with:

```yaml
wall_temperatures_k: '{"shroud":288.15}'
```

Blade and hub markers remain adiabatic. The independently isolated `SA_OPTIONS= ROTATION`,
entropy-fix and source-bound leakage-prior arms are also supported.

Rules for using it:

- do not add a casing-derived `u_input` or widen the score;
- keep the adiabatic result and its measured miss as the reported prediction;
- report the isothermal endpoint as unavailable, not as zero effect, unless it was run from a common
  converged, flow-matched control;
- treat the adiabatic versus 288.15 K spread as a model-form sensitivity only.

A scoring prior needs independent evidence: the metal casing temperature or heat flux, with shot ID,
axial and circumferential position, timing, inlet reference and uncertainty.
