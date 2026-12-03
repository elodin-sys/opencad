# Managed Azure CFD diagnostics

Use `opencad sim study` or the assembly simulation stage. The workstation prepares a packet of CAD
exports, model inputs, and a source digest. The pinned Azure worker runs the existing adapter to
make the mesh, advance the solver, and reduce the native fields. It returns a compact result and
failure diagnostics. An unavailable worker leaves the study on hold.

Set `OPENCAD_REMOTE` to the approved 368-core Azure runner or pass `--hosts`. Select a worker image
by immutable registry digest using `azure_worker_image` or `OPENCAD_AZURE_SU2_WORKER_IMAGE`,
`OPENCAD_AZURE_OPENFOAM_WORKER_IMAGE`, or `OPENCAD_AZURE_OPENFOAM_SLIDING_WORKER_IMAGE`. Set
`azure_diagnostic_seconds` to the registered limit (1–900 seconds). A longer standalone study
sets `azure_run_seconds` and `azure_run_registration`; the latter must name exactly one
prospective `truth/calibration-log.yaml` entry with the same machine, a sufficient
`max_seconds`, and `max_vm_hours`. The dispatcher also checks the generated campaign ledger's
remaining balance. Full public validation still uses its separately enrolled campaign owners.
`--dry-run` lists the planned levels without generating a mesh or allocating a VM.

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

Before using the worker for a long run, exercise the normal launcher with an authorized bounded
pilot. Check that the entrypoint exposes 368 usable CPUs, the short physical diagnostic succeeds,
the exact receipt returns, and the owned Azure resources are gone. Also check one stopped or
failed diagnostic. Storage placement does not alter compute approvals or time limits.
