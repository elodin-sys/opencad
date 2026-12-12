# Add cfMesh (OpenCFD's integration-cfmesh module, the commit released with OpenFOAM v2412) to a pinned OpenFOAM worker image.
# The OpenFOAM route's general mesher (`settings.mesher: cfmesh`, src/opencad/sim/openfoam_cfmesh.py) runs its `cartesianMesh`
# and `surfaceFeatureEdges` from the image's OpenFOAM PATH. Build for linux/amd64 from an empty context:
#
#   az acr build --registry <registry> --platform linux/amd64 --timeout 7200 \
#     --build-arg BASE_IMAGE=<registry>/cfd-worker-openfoam@sha256:<digest> \
#     --image cfd-worker-openfoam:<tag> -f cfmesh.Dockerfile <empty dir holding this file>
#
# Then overlay the current src/opencad (overlay.Dockerfile) and pin the resulting digest.
#
# The local (Apple silicon) image the adapter runs, opencad.sim.openfoam.IMAGE, is this recipe on the stock arm64 OpenFOAM image:
#
#   container build --platform linux/arm64 -f cfmesh.Dockerfile \
#     --build-arg BASE_IMAGE=docker.io/opencfd/openfoam-default@sha256:1ba02114b1c025c370f2e269a07677c16c9bea8d990fcd75ac8378aff9d41b50 \
#     -t opencad/openfoam-cfmesh:2412-cfmesh3ff8555 <directory holding this file>
#
# (about 1.5 min; `docker build` takes the same arguments).
#
# snappyHexMesh is retired: the last step deletes `snappyHexMesh` and `snappyRefineMesh` from the OpenFOAM platform bin
# directory, so no case, not even a hand-written one, can call them; the libraries stay (other tools link them). The build
# fails unless both are gone from the sourced PATH and cartesianMesh still resolves every library and runs.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ARG CFMESH_COMMIT=3ff8555514827646c34cacfe5f0f691e49cdbc96
ARG CFMESH_REPOSITORY=https://develop.openfoam.com/Community/integration-cfmesh.git
USER root
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && git clone --quiet "$CFMESH_REPOSITORY" /opt/cfmesh-src \
 && git -C /opt/cfmesh-src checkout --quiet --detach "$CFMESH_COMMIT" \
 && test "$(git -C /opt/cfmesh-src rev-parse HEAD)" = "$CFMESH_COMMIT" \
 && echo "$CFMESH_COMMIT" > /opt/cfmesh-src/COMMIT \
 && bash -c 'source /usr/lib/openfoam/openfoam2412/etc/bashrc \
      && cd /opt/cfmesh-src \
      && export WM_NCOMPPROCS=$(nproc) \
      && { ./Allwmake -prefix=openfoam > log.Allwmake 2>&1 || { tail -60 log.Allwmake; exit 1; }; } \
      && tail -8 log.Allwmake \
      && command -v cartesianMesh && command -v surfaceFeatureEdges && command -v FMSToSurface' \
 && find /opt/cfmesh-src -type d -path '*/Make/linux*' -prune -exec rm -rf {} + \
 && rm -rf /opt/cfmesh-src/.git
RUN bash -c 'source /usr/lib/openfoam/openfoam2412/etc/bashrc \
      && rm -f "$FOAM_APPBIN/snappyHexMesh" "$FOAM_APPBIN/snappyRefineMesh" \
      && hash -r \
      && ! command -v snappyHexMesh && ! command -v snappyRefineMesh \
      && ! ldd "$(command -v cartesianMesh)" | grep "not found" \
      && cartesianMesh -help > /dev/null \
      && echo "snappyHexMesh removed; cartesianMesh $(command -v cartesianMesh) runs"'
