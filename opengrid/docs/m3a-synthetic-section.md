# M3 synthetic section authorities

The M3 qualification authority is
`cases/synthetic-cascade/qualification-case.json`. It is the standard
NACA-0012 open-TE analytic case frozen by D12 before mesh generation. The
original `cases/synthetic-cascade/case.json` remains byte-for-byte unchanged
as the sharp-TE stress/HOLD fixture and is not a passing qualification
substitute. Neither authority depends on quality results. Order 030 added
the cambered vane `cases/synthetic-cascade/camber-case.json` (order 028's
syn-camber, sealed before any mesh) as the third synthetic authority.

The retained sharp-TE fixture uses the analytic clockwise parameterization

`x/c = (1 + cos(phi))/2`,
`y/c = 0.06 sin(phi) (1 - 0.12 cos(phi))`, `phi = -2 pi u`.

This is a smooth, closed NACA-0012-class cosine section. It replaces the
square-root leading-edge term of the tabulated NACA formula so both the
leading and trailing edges are analytic and the multiblock anchor is unique.
The recorded trailing-edge thickness is zero. The section is rotated 30
degrees about mid-chord; the inlet and outlet are each more than one chord
from the sampled section extrema.

Historical (orders 004–026): the planners described in the rest of this note
were removed in order 030 (D29); the `OH` template (D28) and its spacing law
are in `m3-oh-template.md`.

Each `H`, `OH`, or `CH` plan partitions every rectangle side into eight
deterministic sectors. The resulting 32 blade-band and 32 passage/wake blocks
keep the total angular lattice fixed while localizing rectangle-corner
transitions. Every block receives a ruled or Coons TFI. The global controlled
Winslow solve then updates blocks and shared O/H interfaces in fixed
block/point order: blade nodes are fixed, inlet/outlet nodes remain on their
stations, and periodic mates are projected as one translated unknown after
every sweep.

Refinement multiplies all tangential, blade-normal, and passage-normal
interval counts by one factor and replaces growth `g` by `g^(1/f)`. Prediction
occurs before allocation and rejects a count above `budget.max_cells`.
