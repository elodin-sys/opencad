# Managed Azure CFD diagnostics

Use `opencad sim study` or the assembly simulation stage. The workstation prepares a packet of CAD
exports, model inputs, and a source digest. The pinned Azure worker runs the existing adapter to
make the mesh, advance the solver, and reduce the native fields. It returns a compact result and
failure diagnostics. An unavailable worker leaves the study on hold.

Set `OPENCAD_REMOTE` to the approved 368-core Azure runner or pass `--hosts`. Select a worker image
by immutable registry digest using `azure_worker_image` or `OPENCAD_AZURE_SU2_WORKER_IMAGE`,
`OPENCAD_AZURE_OPENFOAM_WORKER_IMAGE`, or `OPENCAD_AZURE_OPENFOAM_SLIDING_WORKER_IMAGE`. Set
`azure_run_seconds` to the run's time limit in seconds.
OpenFOAM routes mesh with OpenGrid (`blade_rows`) or cfMesh, so the OpenFOAM worker must carry cfMesh: build it with
`docker/cfd-worker/cfmesh.Dockerfile` (which also strips `snappyHexMesh` and `snappyRefineMesh`), then overlay the current `src/opencad` with `docker/cfd-worker/stage-overlay.sh`
and `overlay.Dockerfile` (the worker refuses a packet whose source revision differs from the image's). The image built
from the current tree (12 Dec 2026, src `0af1e369fe`, with `snappyHexMesh` removed and opt-in B-rep blade section cuts) is
`opencadhpc65eca3.azurecr.io/cfd-worker-openfoam@sha256:372b5ccd96d70a5cd938c2eb2b27551c2f7bdd68d7c9caca220cfde5181fb084`.
The SU2 worker overlaid the same way, on the 10 Dec 2026 SU2 worker `cfd-worker-su2@sha256:fc9cbda4b1cc8fafb879f9e42bbd2f1715303d528f13b8b2b9bb937a2b08796c`, is
`opencadhpc65eca3.azurecr.io/cfd-worker-su2@sha256:8c2cb7fd1f8ed106a2526f0fc77b177f0daa304fa0e833b324d7f22cc15c83a0`.
Any later source change needs a new overlay of both.
`--dry-run` lists the planned levels without generating a mesh or allocating a VM.
`OPENCAD_LOCAL_CFD=1` instead runs the adapter's own local container path on this host or a Prism machine (approved for
diagnostics and small validation ladders); unset, nothing changes.

The worker recipe is `docker/cfd-worker/Dockerfile`. Build it for linux/amd64 from the same source
revision, using the selected solver image and `uv` runner pinned by digest. Set `CFD_SOLVER` to the
adapter name. The image build fetches the pinned Python interpreter. Build the offline Linux
wheelhouse with `docker/cfd-worker/wheelhouse.Dockerfile`; it contains the OpenGrid wheel and the
explicit CFD-worker runtime in `requirements-su2.txt`. Supply it as the named `wheels` build
context (or as `wheels/` in an ACR staging context). Keep one published worker or source capsule per
content digest.
The worker rejects a different Python source digest before any meshing. Configure the OpenFOAM
image with the OpenFOAM solver and its installed development tools. A sliding case supplies
`azure_sliding_machine` with its sealed OpenGrid machine and row recipes, or references a named
Azure-restored native mesh. Slide restart paths must point to the restored content in the job.

The worker keeps arbitrary working files on its Azure volume and deletes the VM and its job-owned
disk after collection. Workstation handback is capped at 16 MiB in transit and 8 MiB of exact
allowlisted result files. Record hashes and short diagnostics for failed jobs too. `azure_retain`
lists any exact native output paths worth keeping. Provide `azure_archive` with the private account,
container, and optional prefix. The Azure client uses existing Entra authorization to issue narrow
blob grants. There is no native download to the workstation. In a later job, `azure_restore`
contains the file name, SHA-256 and size from that archive receipt. The VM verifies the restored
bytes before dispatch. Delete retained blobs once no active evidence manifest references their
digests.

Before using the worker for a long run, exercise the normal launcher with a short pilot. Check that
the entrypoint exposes 368 usable CPUs, the short physical diagnostic succeeds, the exact receipt
returns, and the owned Azure resources are gone. Also check one stopped or failed diagnostic.
