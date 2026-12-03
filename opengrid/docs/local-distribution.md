# Local OpenGrid package

The December 1 macOS arm64 wheel contains the OpenGrid command and the Python extension used by OpenCAD. It installs on CPython 3.10 or newer. The reviewed file is 10,620,199 bytes. A new checkout can generate its own distribution directory by running `just wheel` in `opengrid`. [Download the wheel](../dist/opengrid-0.1.0-cp310-abi3-macosx_11_0_arm64.whl) · [Build or install from source](../README.md#install)

```text
SHA-256  f76e6141d83b1dd6bf585b3144740ca86968a13e08555a912cb2cf3100463c3c
```

From the OpenCAD repository root, verify the download and install it into the Python environment that will use it.

```sh
shasum -a 256 opengrid/dist/opengrid-0.1.0-cp310-abi3-macosx_11_0_arm64.whl
python -m pip install opengrid/dist/opengrid-0.1.0-cp310-abi3-macosx_11_0_arm64.whl
opengrid --version
```

Successive local builds currently share version 0.1.0. To replace an earlier wheel of that version in an environment that already has its dependencies, add `--force-reinstall --no-deps` to the install command. OpenCAD includes the installed extension digest in its mesh cache key. An environment upgraded to this wheel will rebuild an OpenGrid mesh the next time that mesh is requested.

The local build accepts Python environment paths containing spaces. A cached offline wheel build using such a path took 28.39 s. Its installed command exported a 14,252-cell cascade in 0.52 s. That build reproduced the command, native extension and three Python files from wheel `50870fa4…` byte for byte. [Build and clean-install evidence](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/quoted-local-venv-20261201/RESULT.md)

## Use the editable build in OpenCAD

For a fresh source checkout, run these commands from the OpenCAD root. The first sync installs the parent project and its dependencies. The native build then uses the same compiler settings as the wheel. The final sync records the editable installation.

```sh
uv sync --locked
(cd opengrid && just develop)
uv sync --locked
```

After a Rust change, repeat the last two commands. A working checkout that built the extension before its first parent sync saw that sync replace the binary. Following the order above restored the wheel’s exact extension bytes. Two subsequent ordinary syncs preserved them. [Editable install verification](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/working-product-delivery-20261201/working-editable-persistence/RESULT.md)

Both existing OpenCAD editable environments use the new spacing control. A clean install reproduced four LS-89 solver meshes and their writer configurations byte for byte, including both default meshes. Both editable checkouts passed the ordinary mesh-reuse regression. [Local release verification](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/independent-blade-spacing-20261201/product/RESULT.md)

## Identify the programs a benchmark timed

Each new `opengrid bench run` sample produced by the current source build records the SHA-256 of its CLI. Python fixtures also record the native extension loaded by that child. The stage clocks stop before either file is hashed. A source build can obtain `build.source_hash` from the checkout at runtime, so two different binaries launched from that directory can report the same source hash. The ordinary comparator checks that every repeat in both halves used the same programs and reports their hashes under `producer`. Historical reports can still be replayed.

To verify an installed-wheel run, obtain the expected hashes directly from the wheel. From `opengrid/`, use the wheel you installed in the first command. For a CLI-only suite, omit `python_extension_sha256` from the expected JSON.

```sh
python - dist/opengrid-0.1.0-cp310-abi3-macosx_11_0_arm64.whl > producer.json <<'PYTHON'
import hashlib, json, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as wheel:
    cli, = (n for n in wheel.namelist() if n.endswith(".data/scripts/opengrid"))
    ext, = (n for n in wheel.namelist() if n.startswith("opengrid/_opengrid.") and n.endswith((".so", ".pyd")))
    print(json.dumps({"cli_sha256": hashlib.sha256(wheel.read(cli)).hexdigest(),
                      "python_extension_sha256": hashlib.sha256(wheel.read(ext)).hexdigest()}))
PYTHON
opengrid bench compare --run "$ATTACHED" --detached-run "$DETACHED" --expect-producer producer.json
```

An explicit identity requires matching measurements. Historical reports without producer hashes cannot satisfy this check. `just bench` builds a separate command with heap instrumentation. Its CLI digest belongs to that build. Set `OPENGRID_PYTHON` to the interpreter containing the binding you intend to time.

## Checks on the installed wheel

The command in wheel `e272f6af…` re-exported both Rotor 37 benchmark meshes. The current wheel contains that same executable. All 18 native CGNS, SU2 and OpenFOAM files matched the original stock files byte for byte. Independent readers checked every CGNS coordinate, hexahedron and named boundary face against SU2. The installed Python extension reproduced the 14,252-cell cascade. The installed benchmark checker also reproduced the original 462-process verdict and rejected three altered summaries. [Clean-install checks](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/cgns-hex-block-delivery-20261201/RESULT.md)

On wheel `e272f6af…`, a separate quiet 20-process Rotor 37 check measured 12.13% CGNS throughput variation with tip clearance and 25.03% without it. Both exceed the 6% rule. All 20 native outputs met the measured byte totals, and both fixtures met their time and memory budgets. [Installed timing check](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/cgns-hex-block-delivery-20261201/two-fixture-quiet/RESULT.md)

Wheel `e272f6af…` also passed all four installed native tests in 76.52 seconds. OpenFOAM accepted five meshes and agreed with OpenGrid on all 42 defect verdicts. SU2 accepted three meshes, including a two-zone annulus. The first native check took 2.44 seconds. [Current native qualification](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/cgns-hex-block-delivery-20261201/native-oracles/RESULT.md)

The earlier installation checks below were run on wheel `50870fa4…`. The file-writing row includes the subsequent replay of the original benchmark.

| Check | Measured result |
| --- | --- |
| Mesh acceptance | OpenFOAM accepted five valid meshes. SU2 read three cases, including a two-zone mesh. |
| Defect detection | OpenGrid and OpenFOAM agreed on all 42 verdicts and every reported set of failing faces or cells. Repeated exports matched byte for byte. |
| Mesh generation | The command and Python binding both reproduced the repaired Rotor 37 hub labels and the blade-coordinate checks. Building from the two source checkouts produced identical command, extension and Python module bytes. |
| Sliding interface | The installed command reports the approved minimum face coverage of 94.5%. The round-annulus control measured 100%. |
| File writing | The installed benchmark checker verifies the saved throughput and timing statistics against every child measurement. Of 24 measured writer streams, only CGNS on the plain Rotor 37 mesh exceeded the 6% limit, at 14.794%. All 17 fixtures met the time and memory budgets in the recorded full benchmark. |

The working source checkout also passed 264 Rust tests, 82 OpenGrid Python tests and 334 OpenCAD solver-adapter tests. Its ordinary authority check verified all 12 external public inputs. The qualification report lists the skipped and separately exercised tests. [Working-checkout test report](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/working-product-delivery-20261201/working-source-tests/RESULT.md)

The four native mesh tests on wheel `50870fa4…` took 75.86 s, including a 2.31 s OpenFOAM preflight. The full benchmark values above come from rechecking the saved 462 samples. Machine accuracy has its own remaining criteria. [Installed-package results](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/local-writer-policy-wheel-20261201/final-qualification/RESULT.md) · [Source-build comparison](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/working-product-delivery-20261201/wheel-source-parity.json) · [Writer measurements](writer-repeatability-2026-11-30.md) · [Public machine validation](failure-reproductions.md)

This checkout retains the spacing wheel documented above. The working checkout has a later local release with benchmark identities and guarded tip-refinement selection. [Working release verification](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/benchmark-product-identity-20261201/RESULT.md). [Current publication](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/independent-blade-spacing-20261201/product/publication.json) · [Earlier full package](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/cgns-hex-block-delivery-20261201/candidate/opengrid-0.1.0-cp310-abi3-macosx_11_0_arm64.whl) · [Earlier release verification](../../results/_spikes/opengrid/_recovery-review/m10-release-candidate/cgns-hex-block-delivery-20261201/RESULT.md)
