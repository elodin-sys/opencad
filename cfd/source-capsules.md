# Reuse one source capsule per revision

Run this from the checkout that prepared the result.

```sh
.venv/bin/python -m opencad.source_capsule
```

Record `revision_sha256` and `archive_sha256` with the result. The first is the digest of a manifest
of source paths, executable flags, sizes and file digests. The second identifies the exact stored
archive. Both tracked working files and unignored new sources are included. Repeating the command
checks the existing capsule and reuses it. A corrupted capsule causes the command to fail and
remains available for inspection.

Linked Git worktrees share the primary checkout’s `results/_source-capsules/` store. Use `--store`
to share a different directory across independent checkouts. The capsule includes OpenCAD and
OpenGrid source, build recipes, dependency locks, solver configurations and design contracts. It
excludes generated output, CAD geometry blobs, archived fixtures and native solver fields. The
source selection has a 64 MiB uncompressed limit. Deliberately pin separate inputs when an
active investigation needs them. See [managed Azure CFD diagnostics](azure-cfd.md) for native
artifacts and worker image provenance.
