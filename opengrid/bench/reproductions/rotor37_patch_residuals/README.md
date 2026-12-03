# Rotor 37 local mass, momentum and energy check

From the repository root, run the comparison of the original two attempted corrections with the ordinary solver update.

```sh
python3 -IB opengrid/bench/reproductions/rotor37_patch_residuals/check.py
```

The 4,711-byte fixture contains five signed gas-equation residuals at eight original fine-grid points in two independently numbered copies of the same mesh patch. A residual measures how far one equation is from balance. The check adds the squared residuals for seven neighbors separately for mass, each direction of momentum and energy. The eighth point records whether a correction disturbed a quiet upstream location.

| Treatment | Quiet upstream point | Neighboring equations that worsened |
| --- | --- | --- |
| Two successive corrections based on mass alone | Mass imbalance rose above the ordinary result | Sideways (y) momentum |
| Same correction limited to the shock region (`--arm masked_contact`) | All five residuals match the ordinary update exactly | Sideways (y) momentum |
| Full gas-equation correction in that region (`--arm masked_five`) | All five residuals match the ordinary update exactly | Axial (x) momentum |

The original two-step test checks for successive decreases in each sum and compares upstream mass against the original entering and advanced states and the registered tolerance. Both one-step tests require a strict decrease in each sum and exact agreement of all five upstream residuals with the ordinary advanced state. Each order is compared to its own baseline. Exit 1 identifies a measured regression. Exit 2 identifies an unusable return. Exit 0 covers the local equations and quiet control on both orders. The whole rotor, turbulence evolution and its measured operating points require separate checks. [Two-step native measurements](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-speedline/terminal-residual-location/passage-feature/stationary-shock/max-row/signed-budget/accepted-step/reconstruction-action/public-contact-corrector/public-neighbor-budget/fresh-second-sweep/native-quiet-observer/public-patch/RESULT.md) · [Shock-localized native measurements](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/rotor37/public-speedline/terminal-residual-location/passage-feature/stationary-shock/max-row/signed-budget/accepted-step/reconstruction-action/public-contact-corrector/public-neighbor-budget/fresh-second-sweep/native-quiet-observer/public-patch/masked-five-gas/result.json)

To compare one new correction measured on those two original mesh orderings, supply the native passive observer files and their independently recorded SHA-256 digests. This mode uses the one-step criteria and rechecks all eight node geometries, incident face identities and normals, fallback counters and positive gas states. Inputs must come from two distinct occurrences of the same spatial observer. The command rereads the two files locally. It grants no campaign admission.

```sh
python3 -IB opengrid/bench/reproductions/rotor37_patch_residuals/check.py \
  --native "$ASCENDING_FILE" "$ASCENDING_SHA" "$DESCENDING_FILE" "$DESCENDING_SHA"
```
