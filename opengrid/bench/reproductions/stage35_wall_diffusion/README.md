# Reproduce the Stage 35 blade-tip diffusion failure

From the repository root, run this command with Python 3.10 or later.

```sh
python3 -IB opengrid/bench/reproductions/stage35_wall_diffusion/check.py
```

The command reads 8,497 bytes of captured double-precision inputs. It took about 0.026 seconds including Python startup on the development Mac. It requires only Python’s standard library. Exit 1 reproduces the physical failure. Exit 2 indicates that the evidence could not be read or did not match the native measurement.

The original program recorded two fluid-to-wall edges at the fifth and sixth solver updates (native indices 4 and 5). The Python calculation recomputes the signed SST diffusion term from each edge’s two endpoints and face normal, then compares it with SU2’s output. It also exchanges only the two recorded molecular viscosities on the failing wall edge and recomputes both results.

| Observation | Fifth update | Sixth update |
|---|---:|---:|
| Target wall temperature | 22.34 K | −15.66 K |
| Molecular viscosity at target wall | 1.160 × 10⁻⁶ Pa·s | NaN |
| Target diffusion term | +4.565 × 10⁻¹¹ | NaN |
| Target term after exchanging the two wall viscosities | NaN | +3.788 × 10⁻¹¹ |
| Healthy wall temperature | 228.63 K | 216.66 K |
| Healthy diffusion term | +4.631 × 10⁻¹⁰ | +4.378 × 10⁻¹⁰ |

Both target temperatures fall below the existing 100 K temperature requirement. In a separate trial using the original SU2 gas routines, preserving internal energy as gas reached blade speed recovered 22.34 K and finite viscosity. The cold starting temperature and physical energy balance still require a repair. A new whole-machine candidate goes through the ordinary short qualification. [Input packet](original.json) · [Campaign qualification](../CAMPAIGN-QUALIFICATION.md)

The original full native log has SHA-256 `8cdd19d44e0b751bc01562254d4b9337c2a664c6805e8d1f6030ab54b575acea`. Experiment 196 captured the log on 368 advancing solver ranks. A separate local replay using SU2’s compiled edge operator verified the four observed terms and both substitutions in 1.06 seconds. The gas-cell trial is experiment 197. The project archive contains the full native log, source join, compiled-operator results and measured clocks.

## Can the neighboring gas supply the missing heat?

Run `python3 -IB opengrid/bench/reproductions/stage35_wall_diffusion/pair_energy.py` from the repository root. It uses the same captured bytes and conserves the mass, momentum and total energy of each wall–fluid pair. Even converting all relative motion and turbulence to heat gives at most **28.53 K** on the failing pair before the crash and **−7.56 K** at the crash. The healthy pair permits **273.70 K** and **265.19 K**. An exit status of 1 reproduces the shortage. An exit status of 2 indicates a problem with the inputs. This check tests whether a proposed repair confined to these two cells has enough energy to work.

## Replay the density and energy equations at the blade

```sh
python3 -IB opengrid/bench/reproductions/stage35_wall_diffusion/gas_rows.py
```

This reads the 57 numerical records from the fifth update of the 368-core run. They occupy 7,676 bytes. The replay took 0.035 seconds including Python startup (median of five local runs). Exit 1 means at least one wall point falls below 100 K. Exit 2 means the packet or equations could not be verified.

| Temperature at blade speed | Originally cold point | Warm control |
| --- | ---: | ---: |
| Original solver update | −15.66348 K | 256.19960 K |
| Solve the two mass and two energy equations exactly | −15.66342 K | 256.20046 K |
| Also impose blade speed in those equations | 4.47956 K | 147.48963 K |

Both trials freeze the surrounding nine points at their measured updates. The second trial changes the momentum at the two selected blade points. These calculations test specific changes on the saved state. Whole-machine temperature and convergence require a new solver measurement. The [packet](fifth-update.rows) contains the original hexadecimal floating-point records, selected by the line prefix `GAS_ROW1 ` from native log SHA-256 `57a768b3783087f9468c5d0a7062bf538dbf302129baf29b896f9abe515a3686`. The [replay](gas_rows.py) checks the packet hash before doing arithmetic.

## Test a face flux at the ninth coarse update

For the coarse moving-wall run (#243), the three captured density and energy equations can be replayed in standard Python. Each site contributes a two-by-two matrix block. The linear-solve remainder and neighboring solution increments stay fixed. A positive input means additional mass or energy leaving the selected control volume.

```sh
python3 -IB opengrid/bench/reproductions/stage35_wall_diffusion/coarse_flux.py
python3 -IB opengrid/bench/reproductions/stage35_wall_diffusion/coarse_flux.py --zero
```

| Rotor blade point | Measured U9 | Proposed cap-face flux on the frozen block |
|---|---:|---:|
| 2406669 | 98.7144 K | 97.7781 K |
| 2406412 | 99.2783 K | 102.7785 K |
| 2406161, warm control | 114.8894 K | 114.8894 K |

With zero flux change, the calculation reproduces all three measurements. The default uses fluxes independently reconstructed from the original U8 field. To test another physically specified change, pass `--flux FILE.json`. Each entry gives the change in **net outward** mass flow in kg/s and total-energy flow in W at one site. Omitted sites receive zero change. This example is the measured cap-face proposal at 2406669.

```json
{"2406669": {"outward_mass_kg_s": 3.2205510643110066e-11, "outward_energy_W": 4.640175217221682e-06}}
```

The replay holds wall momentum, turbulence, relaxation and the measured Jacobian fixed. The neighbors can respond in a full solve. Exit 0 means all three conditional temperatures reach 100 K within the original 20% component-update guard. Exit 1 means at least one misses. Exit 2 identifies invalid inputs or a nonpositive trial density. The packet binds the original rank-7 capture, rotor history and reconstructed cap-face fluxes by SHA-256. [Input packet](ninth-update.json) · [Replay](coarse_flux.py)

