#!/bin/sh
# Stage the build context for overlay.Dockerfile and print the source revision it must hash to.
#
#   docker/cfd-worker/stage-overlay.sh <context dir> [linux/amd64 wheel ...]
#
# Run from the checkout root with the repo's .venv. The context holds overlay.Dockerfile, pyproject.toml, src/opencad without
# bytecode, and wheels/ with any wheels given (an OpenGrid build to force-reinstall without dependencies).
set -eu
out=${1:?context directory}
shift
rm -rf "$out"
mkdir -p "$out/src" "$out/wheels"
cp docker/cfd-worker/overlay.Dockerfile pyproject.toml "$out/"
rsync -a --exclude '__pycache__' --exclude '*.pyc' src/opencad "$out/src/"
for wheel in "$@"; do cp "$wheel" "$out/wheels/"; done
touch "$out/wheels/.keep"
.venv/bin/python -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from opencad.sim.azure_cfd import revision; print(revision(Path(sys.argv[1]) / "opencad"))' "$out/src"
