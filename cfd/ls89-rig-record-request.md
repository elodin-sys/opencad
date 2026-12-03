# LS-89 records needed to close the pressure comparisons

The periodic two-dimensional calculation is now numerically resolved. Its
remaining blade-pressure/load and downstream-station errors are treated as
model-form or source-identification failures until these independent records
are available.

## Blade-pressure shots MUR43 and MUR47

For each shot, provide:

- acquisition/run ID and run sheet;
- calibrated blade static pressure for each of the 27 taps, before conversion
  to isentropic Mach;
- calibration curve and uncertainty for each channel;
- tap centre and finite hole dimensions on the as-built vane, with position
  uncertainty along the surface;
- the exact common inlet-total-pressure channel, its calibration and time
  alignment, so its correlated contribution is not counted 27 times;
- sample rate, averaging interval and synchronisation with the exit condition;
- inlet total temperature, gas composition or viscosity convention, and the
  turbulence-grid configuration.

## Exit condition for those same shots

Provide:

- the individual downstream pressure readings used to reduce the scalar exit
  condition, not only the reported mean Mach;
- the absolute pitch origin, number of channels, weights and end corrections;
- endwall span location and probe/tap geometry;
- tailboard position, five-vane rig outlet geometry and any blockage or
  leakage correction;
- uncertainty and shared-reference covariance;
- evidence that each traverse belongs to the same MUR43 or MUR47 blade shot.

## MUR43 24-channel outlet comparison

Provide its shot ID, channel map, pitch origin, calibration and timing. The
published traverse cannot currently be tied to the blade-pressure acquisition,
and six channels miss on every grid for every coordinate-consistent
interpolation.

These records would permit a source-backed finite-cascade model or an input
uncertainty fixed before scoring. The development-tap inverse fit to an
effective exit Mach of 0.864 is a diagnostic and is not an admissible prior.
