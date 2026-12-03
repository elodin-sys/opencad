# Build from the checkout root with an amd64 wheelhouse supplied as the 'wheels' build context.
# Both base images are supplied as immutable image references by the release operator.
ARG SOLVER_IMAGE
ARG UV_IMAGE
FROM ${UV_IMAGE} AS uv
FROM ${SOLVER_IMAGE}
ARG PYTHON_VERSION=3.12.13
ARG CFD_SOLVER
USER root
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libgl1 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/opencad-python-dist
WORKDIR /opt/opencad-source
COPY pyproject.toml ./
COPY docker/cfd-worker/requirements-su2.txt /opt/opencad-source/requirements-worker.txt
COPY src/opencad ./src/opencad
RUN uv python install "$PYTHON_VERSION" \
 && uv venv --python "$PYTHON_VERSION" /opt/opencad-python
RUN --mount=from=wheels,target=/wheels,ro \
    uv pip install --offline --no-index --find-links /wheels --python /opt/opencad-python/bin/python \
      -r requirements-worker.txt opengrid \
 && uv pip install --offline --no-index --find-links /wheels --no-deps --python /opt/opencad-python/bin/python . \
 && /opt/opencad-python/bin/python -c 'import OCP, shapely, opencad.sim.azure_cfd, opengrid' \
 && command -v mpirun \
 && case "$CFD_SOLVER" in \
      su2) command -v SU2_CFD ;; \
      openfoam|openfoam_sliding) bash -c 'source /usr/lib/openfoam/openfoam2412/etc/bashrc && command -v checkMesh && command -v wmake' ;; \
      *) exit 2 ;; \
    esac \
 && if [ -d /case ]; then rmdir /case; fi \
 && ln -s /opencad-job/active-case /case
# The Azure launcher checks all 368 CPUs before the adapter applies its
# per-rank OMP limit. Setting OMP_NUM_THREADS here makes GNU nproc report one
# CPU and causes that preflight to reject an otherwise healthy node.
ENV OMPI_ALLOW_RUN_AS_ROOT=1 OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1
