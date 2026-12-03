# Refined sliding-annulus development fixture

This OpenFOAM 2412 fixture starts from the two annular volumes in `tests/test_sim_openfoam_sliding.py`. Their inner and outer walls are cylinders of 10 and 30 mm radius about (10, 20) mm in the xy plane. Each starts with 16 sectors. Three ordinary `refineMesh` passes divide the straight sides, placing new wall vertices along the original chords. After `renumberMesh`, the fixture returns just the named cylinder-wall vertices to their specified radii. The interior vertices, axial coordinates, faces and zone membership are preserved.

Run from the repository root with the cached OpenFOAM 2412 image and a fresh output path. The result includes an aligned `polyMesh`, its measured `machine.json`, raw native logs and `geometry.json`. The optional angle check runs on a temporary copy. It returns exit code 1 when either side's native coupling weights are outside the ordinary sliding-interface range.

```sh
P=tests/fixtures/sliding-annulus/prepare.py
.venv/bin/python -B "$P" results/_spikes/annulus-round --check-angle 9.878048780487802
.venv/bin/python -B "$P" results/_spikes/annulus-chordal --chordal --check-angle 9.878048780487802
```

The circular version passes the angle check. The explicit `--chordal` variant reproduces the historical geometry and its failure at this angle. Omit `--check-angle` to generate either mesh alone. At the tested angle the smallest coupling weights are about 0.998990 for the circular rims and 0.804640 for the historical chords. The 16,384-cell geometry also supplies a clean starting point for an independent flow test. A mesh-only result measures coverage and topology.
