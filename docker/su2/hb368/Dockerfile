# Build the two comparisons with --target counter-reference and --target counter-memory.
FROM ghcr.io/su2code/su2/build-su2:261011-1107@sha256:fb5108a5cb8044e7d5c24bc6a442be6b68a4d9b60017dcb667a1bd98011cd255 AS counter-build
RUN git clone --depth 1 --branch v8.5.0 https://github.com/su2code/SU2.git /src/SU2
WORKDIR /src/SU2
COPY mixing-plane-buffer-index.patch compressor-stage-loss-output.patch /src/
RUN test "$(git rev-parse HEAD)" = 12eb826f049ef7f67df974dfcb44cf36ee07c0f8 \
 && echo 'a594ceccc16ab5f2972fc182d6ce58fbae182c7b0b9d1a0ffadc9f8cdcb577ec  SU2_CFD/src/interfaces/CInterface.cpp' | sha256sum -c - \
 && echo 'dd8de28ffdd366574d59360026d458a854e4020ecdee819e2789f6cfc4cd6372  SU2_CFD/src/solvers/CEulerSolver.cpp' | sha256sum -c - \
 && echo '3cff97f7c26459464e04a883cdaa37680ccbd873a0b69436f8676194a34c2c04  /src/mixing-plane-buffer-index.patch' | sha256sum -c - \
 && git apply /src/mixing-plane-buffer-index.patch \
 && echo '7bc28e411fca7194984ffac1392a7488e1733bff26c4db63992be222f6fb37d8  SU2_CFD/src/interfaces/CInterface.cpp' | sha256sum -c - \
 && echo 'a7c0809303b7649c1b094d28212ad530192f09db2cc9507f4ef8855770738be8  SU2_CFD/src/output/CTurboOutput.cpp' | sha256sum -c - \
 && echo '0b7d29bcc8aba3f31feb7995fdda3d98c11a72ed6bcaa3cd6586a0da87b40bfd  /src/compressor-stage-loss-output.patch' | sha256sum -c - \
 && git apply /src/compressor-stage-loss-output.patch \
 && echo 'b555e1230dc6498f85251b9c04c312c55e264b18be28e2034e8ececed2de41f4  SU2_CFD/src/output/CTurboOutput.cpp' | sha256sum -c -
RUN CXXFLAGS='-O3 -march=x86-64-v3 -mtune=znver4' CFLAGS='-O3 -march=x86-64-v3 -mtune=znver4' \
    ./meson.py setup build --prefix=/opt/su2 --buildtype=release -Dwith-mpi=enabled -Denable-pywrapper=false \
 && ./ninja -C build -j "$(nproc)" SU2_CFD/src/SU2_CFD \
 && mkdir -p /opt/su2/bin \
 && cp build/SU2_CFD/src/SU2_CFD /opt/su2/bin/SU2_CFD \
 && sha256sum /opt/su2/bin/SU2_CFD > /src/SU2_CFD.sha256

# Reuse the same compiled reference, changing only the send-buffer cleanup.
FROM counter-build AS memory-build
COPY free-turboperf-send-buffers.patch /src/
RUN echo '5d1a7eaec81811373ac5480c799e1098265010436a1d097c5720d1bfc37ab25f  /src/free-turboperf-send-buffers.patch' | sha256sum -c - \
 && git apply /src/free-turboperf-send-buffers.patch \
 && echo '8bed41ea985bf0489a54379c8e8c3521abb20fc31a9a69bdb2ce03d42bf176be  SU2_CFD/src/solvers/CEulerSolver.cpp' | sha256sum -c - \
 && ./ninja -C build -j "$(nproc)" SU2_CFD/src/SU2_CFD \
 && ! cmp -s build/SU2_CFD/src/SU2_CFD /opt/su2/bin/SU2_CFD \
 && cp build/SU2_CFD/src/SU2_CFD /opt/su2/bin/SU2_CFD \
 && sha256sum /opt/su2/bin/SU2_CFD > /src/SU2_CFD.sha256

FROM opencadhpc65eca3.azurecr.io/su2:8.5.0-amd64-v3@sha256:2dd43e0c2ad1424dea814a9509f1569b0b703c36e43569d962815cab142e8c9c AS stock-runtime
FROM stock-runtime AS counter-reference
COPY --from=counter-build /opt/su2/bin/SU2_CFD /opt/su2/bin/SU2_CFD
COPY --from=counter-build /src/SU2_CFD.sha256 /opt/su2/SU2_CFD.sha256
RUN sha256sum -c /opt/su2/SU2_CFD.sha256 && ldd /opt/su2/bin/SU2_CFD > /opt/su2/SU2_CFD.ldd \
 && ! grep -q 'not found' /opt/su2/SU2_CFD.ldd
LABEL org.opencontainers.image.revision="12eb826f049ef7f67df974dfcb44cf36ee07c0f8" \
      io.opencad.su2.counter-patch.sha256="3cff97f7c26459464e04a883cdaa37680ccbd873a0b69436f8676194a34c2c04" \
      io.opencad.su2.compressor-loss-output-patch.sha256="0b7d29bcc8aba3f31feb7995fdda3d98c11a72ed6bcaa3cd6586a0da87b40bfd" \
      io.opencad.su2.memory-patch.sha256="none"

FROM stock-runtime AS counter-memory
COPY --from=memory-build /opt/su2/bin/SU2_CFD /opt/su2/bin/SU2_CFD
COPY --from=memory-build /src/SU2_CFD.sha256 /opt/su2/SU2_CFD.sha256
RUN sha256sum -c /opt/su2/SU2_CFD.sha256 && ldd /opt/su2/bin/SU2_CFD > /opt/su2/SU2_CFD.ldd \
 && ! grep -q 'not found' /opt/su2/SU2_CFD.ldd
LABEL org.opencontainers.image.revision="12eb826f049ef7f67df974dfcb44cf36ee07c0f8" \
      io.opencad.su2.counter-patch.sha256="3cff97f7c26459464e04a883cdaa37680ccbd873a0b69436f8676194a34c2c04" \
      io.opencad.su2.compressor-loss-output-patch.sha256="0b7d29bcc8aba3f31feb7995fdda3d98c11a72ed6bcaa3cd6586a0da87b40bfd" \
      io.opencad.su2.memory-patch.sha256="5d1a7eaec81811373ac5480c799e1098265010436a1d097c5720d1bfc37ab25f"
