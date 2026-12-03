# LS-89 pressure-port coverage

Read the public MUR43 blade pressure at the 27 physical instrument positions on the archived planar and half-span wall charts. The original signed arc covers 26 ports on every return. The trailing port falls at +86.463 mm on the instrument sheet. These older charts end at +85.613 mm, at a different point on the curved blade.

The nominal original planar vertices and native row IDs place the physical trailing port on the other chart branch at −65.2641 mm, within 0.00121 mm of its printed x/y. The three returns bound to that geometry yield all 27 pressures. The two extended-inlet returns have the same arc knots and a different planar mesh key. Their geometry cannot independently locate the physical port, so the checker returns 26 readings and one unavailable pressure. Both outcomes are reproducible in a clean checkout. [Registered investigation](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/pressure-force/passage/half-span/RESULT.md)

| Original return | Command argument | Signed arc | Physical landmark | Unsupported |
|---|---|---:|---:|---:|
| Planar, half-span, or profiled half-span at nominal inlet | `plain2d`, `ew0p`, `bl25` | 26 | 1 | 0 |
| Planar or half-span with inlet extended 300 mm | `plain2d300`, `ew300p` | 26 | 0 | 1 |

From the repository root, the first example returns exit 0 and the second returns exit 1. Exit 2 identifies invalid or inconsistent evidence. All five processes took 0.06–0.07 s each in the original checkout. A complete result confirms numerical pressure coverage. It does not certify experimental agreement, conservation, or steady convergence.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_pressure_ports/check.py --arm ew0p
.venv/bin/python -IB opengrid/bench/reproductions/ls89_pressure_ports/check.py --arm ew300p
```

Each port reports the requested and actually sampled coordinates and a coverage reason. The reader converts native positive isentropic Mach knots to static pressure in Pa using the original 143,500 Pa total pressure and γ=1.4, then interpolates in pressure between bracketing knots. A clipped zero Mach knot only bounds local pressure from below. The JSON leaves the exact pressure empty where it cannot be recovered. Raw laboratory pressures are excluded from the bundled fixture.

## Check the pressure load

Add `--pressure-load` to compare the total force from the port pressures with the original MUR43 experimental uncertainty intervals. It uses pressure carried by the polygon through all 27 physical ports. The axial interval is 2,836.41–2,978.44 N/m and the pitchwise interval is 1,262.56–1,354.33 N/m. The nominal half-span model gives 2,770.92 and 1,237.91 N/m. The extended-inlet models lack the geometry to locate the final port and return exit 2. Exit 1 records a physical miss and exit 0 means both components fell within their intervals. The official blade profile still requires its own pointwise score. [Public measurement and uncertainty](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/pressure-force/RESULT.md) · [Independent replay on five returns](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/pressure-force/passage/half-span/maintained-public-load.json)

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_pressure_ports/check.py --arm ew0p --pressure-load
```

## Read another return on an original chart

Use `--candidate PATH --candidate-sha256 SHA256` with a manifest independently authenticated by whoever issued the run. The manifest maps one original arm to its directory. Its `files` object must pin all five relative paths below. Replace the placeholders with the SHA-256 values of the actual returned files. Directory paths resolve from the manifest.

```json
{
  "case": "ls-89",
  "condition": "MUR43",
  "arm": "ew0p",
  "directory": "returned-ew0p",
  "files": {
    "micro3d.json": "<digest>",
    "level-1/mesh.json": "<digest>",
    "level-1/blade_rows.json": "<digest>",
    "level-1/MUR43/case.cfg": "<digest>",
    "level-1/MUR43/done.json": "<digest>"
  }
}
```

The pressure field comes from the return's `micro3d.json` native-reduced `series.x` in mm and `series.y` in isentropic Mach. The reader authenticates the archive arm's original deck, mesh metadata, native wall order, numerical termination and exact versioned knots. The issuer's manifest binds the field to that run. Out-of-support stops on any other port remain unsupported. The landmark exception requires the bound nominal geometry, the actual two side paths and exactly one segment in the registered geometric tolerance.

The historical extraction authenticated the original raw instrument coordinates, native reduced curves and separate nominal planar geometry. With the evidence checkout available, run `extract.py --out NEW.json.gz` to recreate the byte-identical 19 KB fixture. Its uncompressed SHA-256 is `491fae523e3e410df991dc00ebe746554c59e6aea8047121f327c13417b10c56`. [Five original coverage returns](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/pressure-force/passage/half-span/maintained-readback.json)

## Compare the two public pressure settings

Run the following from the repository root. The first command replays the six archived MUR45 surfaces against their original MUR43 control in about 0.05 s. The second reads a new SU2 surface on the same coarse mesh. Both commands use the Python standard library.

```sh
python3 -IB opengrid/bench/reproductions/ls89_pressure_ports/operating_response.py
python3 -IB opengrid/bench/reproductions/ls89_pressure_ports/operating_response.py --surface path/to/surface_flow.dat
```

The reader integrates blade load from the 27 instrument positions, checks one suction tap and seven pressure-side controls, and includes the pressure range on the mesh nodes supporting each tap. The original six observations covered two separate stable windows. Their higher-setting axial and sideways loads missed the measured lower bounds by at least 101.34 and 17.14 N/m. The *increase* in both load components from MUR43 to MUR45 overlapped the experiment. The pressure drop at +50.747 mm was too small. [Native study and limits](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/pressure-force/operating-response/static-pressure/native-pair/continuation/RESULT.md)

Exit 1 means a measured interval disagrees, exit 0 means the reported intervals overlap, and exit 2 identifies unavailable or incompatible inputs. A supplied snapshot assumes the original MUR45 conditions and the unchanged MUR43 reference. Check operating conditions, steady behavior and the full field in the issuing run before interpreting a new surface. The command compares the entire native surface connectivity and coordinates while allowing node reordering. A different mesh requires a new association between its nodes and the instrument positions. The 7,402-byte fixture stores the signed public observations and native static pressures needed for this comparison. [Rebuild it from the seven original native surfaces](../../../../results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/pressure-force/operating-response/static-pressure/native-pair/continuation/portable.py)

## Replay the factor-0.5 cold-start failure window

The first October MUR43 run printed native index 700 and then diverged. Its two reduced-CFL retries last printed 3,950 and 4,400. The last retry retained finite history through index 4,411. On the current 82,042-cell mesh the original first-arm settings survived both requested windows. The 751-update return took 42.80 seconds and the 4,413-update return took 219.67 seconds on 15 MPI ranks. Both reached their iteration caps before convergence. The deck uses 90,405 Pa outlet pressure, 143,500 Pa inlet total pressure and initial CFL 10. The nominal November comparison used 90,400 Pa. The bundled original native logs, histories, returned surface fields, rank observations and archive hashes support a file-only replay in a clean checkout. The fixture uses standard-library ZIP_LZMA compression and occupies 867,516 bytes. All 14 members retain their original uncompressed SHA-256 digests, and the bundle fits the normal source snapshot.

```sh
.venv/bin/python -IB opengrid/bench/reproductions/ls89_pressure_ports/check.py --startup-window 751
.venv/bin/python -IB opengrid/bench/reproductions/ls89_pressure_ports/check.py --startup-window 4413 --pressure-load
```

The first command exits 0 when the native row window succeeds. The second exits 1 on the authentic longer return because both measured force components miss their MUR43 intervals. Both commands report the two results. At update 4,413 the 27-tap circuit gave 2,784.49 N/m axial and 1,251.72 N/m pitchwise. At update 751 it gave 3,196.77 and 1,348.30 N/m while exit flow still differed from inlet by 16.35%. Neither observation supplies an official score.

The reader checks the exact issued cold deck, original mesh, issuer-specified executable, 15 separately bound advancing ranks, native stop and zero-based row sequence. Every physical history row is checked. SU2 8.5.0 leaves the two station static-temperature columns at zero. The report counts these as unavailable and recovers static temperature from the recorded pressure and density, alongside the populated total-temperature channel. It reports the last independently timed row and native wall duration. A clean full-window return also needs the terminal printed row and the complete original surface coordinates and connectivity. A malformed or unverified return exits 2. A located native failure or short physical trajectory exits 1.

For a fresh candidate, add `--candidate PATH --candidate-sha256 SHA256` to either command. The issuer must independently authorize the hash of a JSON manifest with `case: "ls-89"`, `condition: "MUR43"`, `updates: 751` or `4413`, `solver_sha256` and `files`. Each file entry maps a native name to a relative path and the SHA-256 of the stored bytes, for example `"history.csv": {"path": "return/history.csv.gz", "sha256": "..."}`. Paths resolve under the manifest's directory and may refer to raw or gzip-compressed bytes.

Include `run.cfg`, `guest.json`, `native.log`, `history.csv` and the successful return's `surface_flow.dat`. The guest JSON follows the enrolled public carrier, including MPI command, ELF/mesh hashes, exit, timeout, observed row counts paired with elapsed seconds, wall time, per-rank affinity and advancing CPU ticks. A failed run can omit its terminal surface. Include `restart.dat` for a full 82,782-point conserved-state scan. Its absence is reported explicitly for a candidate. The authentic bundled returns identify the separate signed full-volume scans performed before compaction.
