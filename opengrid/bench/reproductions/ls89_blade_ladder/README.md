# LS-89 MUR43 blade Mach mesh refinement

The 27 KB fixture contains the native signed blade distances in millimetres and Mach numbers for all 253, 317 and 395 points on the three enrolled grids. They contained 20,434, 31,830 and 49,628 elements. OpenCAD tests their combined 951 locations using its ordinary spatial study at 5% tolerance and formal order 2. On the original result it found 86 unresolved stations. Of the 950 intervals, 113 touched a failed station, 675 were certified and 162 remained uncertified even though both ends passed. This numerical check reads no experimental measurements.

From the OpenCAD root, run the fixture in the project Python environment. It uses OpenCAD’s ordinary spatial and interval code and reads no archived result files.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_blade_ladder/check.py
```

## Test a returned candidate

For a different solver result at the same public operating point and on the same three meshes, give the checker a JSON index of the returned level directories and the independently obtained digest of that index. Each level entry contains its `label`, a `directory` relative to the index or absolute, and a `files` object with the receiver's SHA-256 values for `run.cfg`, `done.json`, `started.json`, `result.json` and `surface_flow.dat` under `MUR43/`. Keep the normal mesh, OpenGrid manifest, provenance, mesh points, blade rows and markers beside each `MUR43/` directory. An index has `case: ls-89`, `condition: MUR43` and three `levels` in coarse-to-fine order. [Complete native index example](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/candidate-short-controls/ls89-native-ladder-return.json)

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_blade_ladder/check.py \
  --candidate "$NATIVE_INDEX" --candidate-sha256 "$INDEX_SHA256"
```

The reader verifies the mesh identities, native node rows and coordinate digests, checks the public inlet, outlet and adiabatic wall, and re-extracts the Mach values from the candidate's surface pressures with the ordinary SU2 adapter. Each response includes all three mesh and surface digests. Exit 0 means mesh resolution passed, 1 means the supplied fields failed the numerical criterion, and 2 means the evidence was missing, different or unreadable. The MUR43 and MUR47 experimental loading scores are independent. [Multi-control candidate command](../../../docs/failure-reproductions.md#check-a-new-candidate)

## How the fixture was captured

The development replay of registered attempt 30 regenerated and verified each original mesh, checked the archive's ordered blade points, validated the native wall distances and confirmed that every Mach ordinate was byte-identical to the archived value. The extractor copied those three arrays at the call into the ordinary spatial study and verified that every scientific result agreed with the enrolled readback. It ran no flow solver. The bundled fixture records the mesh, source, archived-input and coordinate digests. To repeat the extraction in the evidence checkout, supply a fresh path to `extract.py --out` from the project Python environment. [Enrolled numerical method](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/canonical-wall-coordinate/PUBLIC-METHOD.md) · [Frozen attempt 30](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/canonical-wall-coordinate/mur43-replay.json)
