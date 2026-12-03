# Release control mapping for sign-off

Status: not enrolled. The method freeze stays unfrozen. This mapping is the
re-baseline of the 24 short controls on the archived mixed candidate, read
again on 2026-12-02. It does not change an official score. The replay exited
2 after 28.9 s: 11 passed, 10 failed, 3 missing.

The archived mesh and executable pins inside the historical readers stay the
pins for those saved packets. They are not re-pinned to an unissued mesh or
solver. A new packet has to carry its own mesh and executable hashes.

## What changed against the 1 December inventory

`ls-89/blade-mach-ladder` now passes the engineering station check. All 951
stations meet `max(5% of local Mach, 0.005 Mach)` on the archived candidate.
The finest-pair maximum change is 0.00844. Eighty-six stations still have an
ill-conditioned three-level GCI, reported separately. The official experimental
pressure score was not assessed.

The other 20 controls that had inputs kept their previous pass or fail.

## Stage 35

| Control | Result | Sign-off reading |
| --- | --- | --- |
| periodic-leak-wall | passed | Retained. |
| mature-interface | passed | Retained. |
| checkpoint-temperature | passed | Retained. |
| portable-images | passed | Retained. |
| mature-peak-eight-update | failed | Fine-grid cold-tip failure remains open. |
| five-update-tip-flow | failed | Startup cold-tip failure remains open. |
| final-start | failed | Outlet-pressure window on the historical fine peak still misses. |
| outlet-window | failed | Same historical series. |
| paired-interface | failed | Startup interface comparison remains open. |
| prepared-checkpoint | failed | The prepared fine input is already cold. |
| nearstall-first-final | missing | Not a current-method baseline. See below. |
| pressure-repeat | missing | Not a current-method baseline. See below. |
| final-entrance-packet | missing | Not a current-method baseline. See below. |

The three missing controls were tied to the deleted 100 kPa fine-grid final.
A later file search of 9,334 paths and 539 archive members did not recover the
entering rotor. A 100 to 90 kPa outlet sweep moved inlet flow by 0.00553%, so
that final is not a flow-matched operating point. The readers still replay a
packet when one is supplied, and they now label these three controls
`current_method_baseline: false`. A replacement must be a prospectively
enrolled, flow-matched final that brings its own mesh, executable and final
hashes. The acquisition note for that search left with the spike archive.

`stage35_admission.py` cannot enrol a case. The thermal-admission guard
(`release.json` pin `132b1937…`), `two_cap_route.py`, and
`fine-terminal.json` are absent from this checkout. They are gitignored spike
files and were not recoverable. The five-public-conservation bundle is still
present. No admission command was given a substitute input.

## Rotor 37

| Control | Result | Sign-off reading |
| --- | --- | --- |
| steady-restart-pair | passed | Retained. |
| peak-pressure-ladder | passed | Peak mesh spread on the archived candidate. |
| hub-inlet | passed | Retained. |
| wall-startup | passed | Retained. |
| moving-wall-step | passed | Retained. |
| first-write | passed | Retained. |
| matched-thermal | failed | Casing temperature remains outside the experimental band. No casing prior is enrolled. |

Peak efficiency and the near-stall ladder are outside these short checks.
Both stay unresolved.

## LS-89

| Control | Result | Sign-off reading |
| --- | --- | --- |
| blade-mach-ladder | passed | Engineering station limit only. Official score unchanged. |
| pressure-load | failed | Decided model-form failure. Do not relabel PASS. |
| outlet-station | failed | Decided source gap. Do not relabel PASS. |
| mean-heat-ladder | failed | Archived candidate still fails this reader. The registered limiter ladder is a separate repair and is not this row. |

## What this mapping does not authorize

- No release enrolment.
- No `m9_run.py run` and no new Azure validation wave.
- No `truth score` or `truth report` that could relabel a failed official row.
- Rotor 67 stays scheduled, not released. Moving the hashed path keys to
  `cfd/` rehashed the unfrozen freeze to
  `6393bfddf04cd25591334dc8be9acdae04bd4f93ccd547ef73ff2f7bb0fbd9f7`.
  The previous hash `1ac7680d…` is in `rescheduled_from`, and `74d07003…`
  remains the hash before that. Solve-key identities inside the freeze were
  not re-derived. `m9_run.py identity` recomputes this hash.
