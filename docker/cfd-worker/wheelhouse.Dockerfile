# Build a linux/amd64 wheelhouse for the managed SU2 worker.
#
# docker buildx build --platform linux/amd64 --target export \
#   --output type=local,dest=<output> -f docker/cfd-worker/wheelhouse.Dockerfile .
FROM rust:1.91-bookworm AS opengrid-wheel
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      cmake ninja-build python3 python3-pip python3-venv \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /venv \
 && /venv/bin/pip install --no-cache-dir cmake==3.31.6 maturin==1.12.6
ENV PATH=/venv/bin:$PATH
COPY opengrid /src/opengrid
RUN cd /src/opengrid \
 && PYO3_PYTHON=/venv/bin/python /venv/bin/maturin build --release --out /wheels

FROM python:3.12.13-slim-bookworm AS dependencies
COPY docker/cfd-worker/requirements-su2.txt /requirements.txt
COPY --from=opengrid-wheel /wheels /wheels
RUN python -m pip download --disable-pip-version-check --only-binary=:all: \
      --dest /wheels -r /requirements.txt

FROM scratch AS export
COPY --from=dependencies /wheels /
