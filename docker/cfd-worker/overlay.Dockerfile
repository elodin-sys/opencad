# Overlay the current src/opencad, and optionally replacement wheels (an OpenGrid build), onto a pinned CFD worker image
# (cfd-worker-openfoam or cfd-worker-su2). Stage a context holding pyproject.toml, src/opencad (without __pycache__) and a
# wheels/ directory (empty, or the linux/amd64 wheels to force-reinstall without dependencies), then build for linux/amd64:
#
#   az acr build --registry <registry> --platform linux/amd64 \
#     --build-arg BASE_IMAGE=<registry>/<worker>@sha256:<digest> \
#     --build-arg SOURCE_SHA256=$(python -c 'from pathlib import Path; from opencad.sim.azure_cfd import revision; \
#        import opencad; print(revision(Path(opencad.__file__).parent))') \
#     [--build-arg OPENGRID_BUILD=<opencad.sim.su2.opengrid_build() expected after the wheel>] \
#     --image <worker>:<tag> -f overlay.Dockerfile <context>
#
# The build fails unless the installed package hashes to SOURCE_SHA256 (the revision the Azure worker checks before meshing)
# and, when OPENGRID_BUILD is given, the installed OpenGrid build identity equals it.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ARG SOURCE_SHA256
ARG OPENGRID_BUILD=
USER root
COPY pyproject.toml /opt/opencad-source/pyproject.toml
COPY src/opencad /opt/opencad-overlay/opencad
COPY wheels/ /opt/opencad-overlay/wheels/
RUN set -e; \
    test -n "$SOURCE_SHA256"; \
    rm -rf /opt/opencad-source/src/opencad; \
    cp -a /opt/opencad-overlay/opencad /opt/opencad-source/src/opencad; \
    if ls /opt/opencad-overlay/wheels/*.whl > /dev/null 2>&1; then \
      uv pip install --offline --no-index --no-deps --force-reinstall --python /opt/opencad-python/bin/python \
        /opt/opencad-overlay/wheels/*.whl; \
    fi; \
    site=$(/opt/opencad-python/bin/python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])'); \
    rm -rf "$site/opencad"; \
    cp -a /opt/opencad-overlay/opencad "$site/opencad"; \
    rm -rf /opt/opencad-overlay; \
    /opt/opencad-python/bin/python -c 'import os, sys, opencad; from pathlib import Path; from opencad.sim.azure_cfd import revision; got = revision(Path(opencad.__file__).parent); print("opencad", opencad.__file__, got); sys.exit(got != os.environ["SOURCE_SHA256"])'; \
    if [ -n "$OPENGRID_BUILD" ]; then \
      /opt/opencad-python/bin/python -c 'import os, sys; from opencad.sim.su2 import opengrid_build; got = opengrid_build(); print("opengrid", got); sys.exit(got != os.environ["OPENGRID_BUILD"])'; \
    fi; \
    /opt/opencad-python/bin/python -c 'import OCP, shapely, opencad.sim.azure_cfd'
