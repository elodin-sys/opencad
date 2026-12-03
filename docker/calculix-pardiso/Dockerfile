# CalculiX 2.22 with Intel MKL PARDISO (multithreaded direct solver) and SPOOLES; linux/amd64 only (MKL has no arm64 build).
# Apple silicon runs it under Rosetta: container build --arch amd64 -t opencad/calculix-pardiso:2.22 docker/calculix-pardiso
# On the allocated Standard_HB368rs_v5 with Docker authenticated to the registry:
#   test "$(nproc)" -eq 368 && \
#   docker build --platform linux/amd64 --build-arg JOBS=368 -t "$REGISTRY/calculix-pardiso:$BUILD_TAG" docker/calculix-pardiso && \
#   docker push "$REGISTRY/calculix-pardiso:$BUILD_TAG"
# Record the registry digest associated with the unique BUILD_TAG.
FROM debian:bookworm-slim
ARG JOBS=8
ARG CCX_SHA256=3a94dcc775a31f570229734b341d6b06301ebdc759863df901c8b9bf1854c0bc
RUN set -eu; test "$(dpkg --print-architecture)" = amd64; \
    sed -i 's/^Components: main$/Components: main contrib non-free non-free-firmware/' /etc/apt/sources.list.d/debian.sources; \
    apt-get update; DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      ca-certificates curl bzip2 build-essential gfortran python3 libmkl-dev libspooles-dev libarpack2-dev; \
    rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN set -eu; \
    curl --fail --location --retry 3 https://www.dhondt.de/ccx_2.22.src.tar.bz2 -o ccx.tar.bz2; \
    echo "$CCX_SHA256  ccx.tar.bz2" | sha256sum -c -; \
    tar -xjf ccx.tar.bz2
WORKDIR /src/CalculiX/ccx_2.22/src
# LP64 throughout (MKL gf_lp64, Debian's ARPACK and SPOOLES); PARDISO threads follow CCX_NPROC_EQUATION_SOLVER / OMP_NUM_THREADS.
COPY Makefile.container smoke.py ./
RUN make -f Makefile.container -j "$JOBS" && install -D ccx /opt/ccx/bin/ccx && \
    mkdir -p /opt/ccx/share && cp gpl-2.0.txt Makefile.container smoke.py /opt/ccx/share/ && \
    printf '%s\n' "CalculiX=2.22 sha256=$CCX_SHA256" "Intel MKL PARDISO (Debian libmkl-dev, gf_lp64, GNU OpenMP) and SPOOLES; LP64" \
      > /opt/ccx/share/BUILDINFO
ENV PATH=/opt/ccx/bin:$PATH
ENV OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 CCX_NPROC_EQUATION_SOLVER=4
RUN python3 /opt/ccx/share/smoke.py && rm -rf /src
WORKDIR /work
# No ENTRYPOINT: opencad.sim.runtime supplies ["ccx", "-i", "job"].
CMD ["ccx", "-v"]
