# SU2 runtime image for opencad's su2 adapter (src/opencad/sim/su2.py).
#
# OpenCAD intentionally ships one patch-set build on both architectures. The
# patch set is source-visible, hash checked and applied to the exact upstream
# commit before compilation. Build it locally with:
#
#   container build -c 12 -m 24G --arch arm64 \
#     -t opencad/su2:8.5.0-oc1 docker/su2
#
# Build and push the x86-64-v3 image with Azure Container Registry:
#
#   az acr build --registry opencadhpc65eca3 --platform linux/amd64 \
#     -t su2:8.5.0-oc1-amd64-v3 --build-arg SU2_MARCH=x86-64-v3 docker/su2
#
# Pin the resulting registry digest in src/opencad/sim/su2.py and in the
# Azure VM image list. Tags alone never authorize a remote run.
# The published digest currently identifies the amd64 manifest only; the
# multi-architecture tag is required for the local arm64 build.
ARG BUILDER=ghcr.io/su2code/su2/build-su2:261011-1107
ARG SU2_VERSION=v8.5.0
ARG SU2_COMMIT=12eb826f049ef7f67df974dfcb44cf36ee07c0f8
ARG SU2_PATCHSET=8.5.0-oc1
ARG SU2_PATCHSET_SHA256=9e439801a3b7841d8ec0fffa069c8562558ea5514351349fe06a7f1dd7a8988b
FROM ${BUILDER} AS build
ARG SU2_VERSION
ARG SU2_COMMIT
ARG SU2_PATCHSET
ARG SU2_PATCHSET_SHA256
ARG SU2_MARCH=""
RUN git clone --depth 1 --branch ${SU2_VERSION} https://github.com/su2code/SU2.git /src/SU2
WORKDIR /src/SU2
RUN test "$(git rev-parse HEAD)" = "${SU2_COMMIT}"
COPY patches/${SU2_PATCHSET}/ /src/patchset/
RUN cd /src/patchset \
 && sha256sum -c SHA256SUMS \
 && echo "${SU2_PATCHSET_SHA256}  SHA256SUMS" | sha256sum -c - \
 && test "$(wc -l < series)" -gt 0 \
 && while IFS= read -r patch; do \
      test -n "$patch"; \
      git -C /src/SU2 apply --check "/src/patchset/$patch"; \
      git -C /src/SU2 apply "/src/patchset/$patch"; \
    done < series \
 && git -C /src/SU2 diff --check
RUN FLAGS="${SU2_MARCH:+-O3 -march=${SU2_MARCH} -mtune=znver4}" \
 && CXXFLAGS="$FLAGS" CFLAGS="$FLAGS" ./meson.py setup build --prefix=/opt/su2 --buildtype=release \
      -Dwith-mpi=enabled -Denable-pywrapper=false \
 && ./ninja -C build install

FROM ubuntu:24.04
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends openmpi-bin libopenmpi3t64 python3 ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/su2 /opt/su2
ENV PATH=/opt/su2/bin:$PATH \
    OMPI_ALLOW_RUN_AS_ROOT=1 \
    OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 \
    OMPI_MCA_btl_vader_single_copy_mechanism=none
RUN ! ldd /opt/su2/bin/SU2_CFD | grep -q "not found"
ARG SU2_VERSION
ARG SU2_COMMIT
ARG SU2_PATCHSET
ARG SU2_PATCHSET_SHA256
LABEL org.opencontainers.image.title="opencad-su2" org.opencontainers.image.version="${SU2_VERSION}" \
      org.opencontainers.image.source="https://github.com/su2code/SU2/tree/${SU2_COMMIT}" \
      org.opencontainers.image.revision="${SU2_COMMIT}" \
      io.opencad.su2.patchset="${SU2_PATCHSET}" \
      io.opencad.su2.patchset.sha256="${SU2_PATCHSET_SHA256}"
WORKDIR /case
