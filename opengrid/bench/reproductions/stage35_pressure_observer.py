"""Failure-only hook for a separately issued, bounded public pressure comparison."""

import csv
import hashlib
import json
import math
import os
import re
import stat
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

SCOPE = "public-stage35-fixed-all-in-band-engineering"
# history origin, first and last inspected outer, allowed targets
WINDOWS = {
    "native-short-44": (0, 0, 43, (100000,)),
    "public-warning-44": (8339, 8339, 8382, (100000,)),
}
MAX_LINE = 64 * 1024
COLS = ("Outer_Iter", "PressureOut_2[1]", "MassFlowIn_1[1]", "MassFlowOut_2[1]")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, indent=2, allow_nan=False)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())


@dataclass(frozen=True)
class Binding:
    scope: str
    window: str
    target_pa: int
    issue: str
    source_sha256: str
    donor_pair: tuple = ()  # Exact pair in the same authenticated issue, in rotor/stator order.

    def check(self):
        if self.scope != SCOPE or self.window not in WINDOWS:
            raise ValueError("Only the fixed inclusive all-in-band engineering comparison is supported.")
        if (
            self.target_pa not in WINDOWS[self.window][3]
            or not self.issue
            or not re.fullmatch("[0-9a-f]{64}", self.source_sha256)
        ):
            raise ValueError("Missing occurrence, source fingerprint or valid target.")
        if self.donor_pair and (
            len(self.donor_pair) != 2 or any(not re.fullmatch("[0-9a-f]{64}", h) for h in self.donor_pair)
        ):
            raise ValueError("Invalid same-issue donor references.")


class Observer:
    """The foreground issuer feeds new bytes from one newly opened history, reaps its own job and calls finish.

    on_excluded is optional. Only a dedicated 44-row engineering window can request a stop.
    The other named windows are file-only controls. This module neither opens a PID nor runs a command.
    """

    def __init__(self, binding, *, receipt_directory=None, on_excluded=None):
        binding.check()
        if on_excluded and (
            binding.window not in ("public-warning-44", "native-short-44") or receipt_directory is None
        ):
            raise ValueError("Only a dedicated 44-row diagnostic can request its own teardown.")
        self.binding = binding
        self.start, self.first, self.last, _ = WINDOWS[binding.window]
        self.expected = self.start
        self.request = on_excluded
        self.output = Path(receipt_directory) if receipt_directory else None
        if self.output:
            self.output.mkdir(exist_ok=False)
        self.started = time.monotonic()
        self.tail = b""
        self.header = None
        self.before = deque(maxlen=2)
        self.first_error = None
        self.after = []
        self.count = self.misses = 0
        self.worst = 0
        self.positive_inlet_outlet = True
        self.requested = False
        self.finished = False
        self.invalid = None

    def feed(self, chunk):
        if self.finished or self.invalid:
            raise ValueError("Closed or invalid observer.")
        try:
            rows = (self.tail + chunk).split(b"\n")
            self.tail = rows.pop()
            if len(self.tail) > MAX_LINE:
                raise ValueError("Oversize unfinished native row.")
            for row in rows:
                self._line(row + b"\n")
        except (ValueError, UnicodeError, csv.Error) as e:
            self.invalid = str(e)
            raise

    def _line(self, raw):
        if len(raw) > MAX_LINE:
            raise ValueError("Oversize native row.")
        # SU2 emits padded quoted cells. Strip individual decoded cells, allowing the native padding.
        text = raw.decode("ascii")
        if self.header is None:
            text = re.sub(r'(?<=")[ \t]+(?=,|\r?$)', "", text)
        cells = [cell.strip() for cell in next(csv.reader([text], skipinitialspace=True, strict=True))]
        if self.header is None:
            if any(cells.count(c) != 1 for c in COLS) or len(set(cells)) != len(cells):
                raise ValueError("Missing or ambiguous native pressure, iteration or flow column.")
            self.header, self.col = cells, [cells.index(c) for c in COLS]
            self.header_sha256 = digest(raw)
            return
        if len(cells) != len(self.header):
            raise ValueError("Incomplete or wrong-width native row.")
        i, p, inlet, outlet = (float(cells[k]) for k in self.col)
        if i != self.expected or i > self.last or not all(math.isfinite(x) for x in (p, inlet, outlet)) or p <= 0:
            raise ValueError("Out-of-sequence or nonphysical native pressure/flow observation.")
        self.expected += 1
        if i < self.first:
            return
        self.count += 1
        self.positive_inlet_outlet &= min(inlet, outlet) > 0
        error = p - self.binding.target_pa
        self.worst = max(self.worst, abs(error))
        record = {
            "outer": int(i),
            "pressure_Pa": p,
            "error_Pa": error,
            "inlet_kg_s": inlet,
            "outlet_kg_s": outlet,
            "raw_sha256": digest(raw),
        }
        if abs(error) > 250:
            self.misses += 1
            if self.first_error is None:
                self.first_error = {
                    "before": list(self.before),
                    "row": record,
                    "raw_native_line": raw.decode("ascii"),
                    "header": self.header,
                    "header_sha256": self.header_sha256,
                    "observed_elapsed_s": time.monotonic() - self.started,
                }
                if self.output:
                    save(self.output / "first-exclusion.json", {**self._identity(), **self.first_error})
                if self.request:
                    self.requested = True
                    self.request()  # The owner owns teardown; never delay for a subsequent row.
                return
        if self.first_error is None:
            self.before.append(record)
        elif len(self.after) < 2:
            self.after.append(record)

    def _identity(self):
        b = self.binding
        return {
            "scope": b.scope,
            "window": b.window,
            "bounds_inclusive": [self.first, self.last],
            "target_Pa": b.target_pa,
            "tolerance_Pa": 250,
            "issue": b.issue,
            "source_sha256": b.source_sha256,
            "phase_start_rotor_stator_sha256": list(b.donor_pair) or None,
            "fault_adjacent_restart_pair": {
                "status": "unavailable",
                "reason": "No exact pre-fault two-zone checkpoint authenticated by this reader.",
            },
        }

    def finish(self, *, reaped_exit_code=None):
        if self.finished or (reaped_exit_code is not None and type(reaped_exit_code) is not int):
            raise ValueError("Invalid or duplicate closure.")
        if self.requested and reaped_exit_code is None:
            raise ValueError("A teardown request requires the issuer's observed foreground wait status.")
        self.finished = True
        status = (
            "invalid_observation"
            if self.invalid
            else "fixed_window_excluded"
            if self.first_error
            else "fixed_pressure_subcheck_passed"
            if self.count == self.last - self.first + 1 and not self.tail
            else "open_incomplete"
        )
        result = {
            **self._identity(),
            "status": status,
            "input_error": self.invalid,
            "window_rows_observed": self.count,
            "misses_observed": self.misses,
            "worst_abs_seen_Pa": self.worst,
            "first_exclusion": self.first_error,
            "after_already_available": self.after,
            "unconsumed_partial_line_bytes": len(self.tail),
            "all_observed_window_inlet_outlet_positive": self.positive_inlet_outlet if self.count else None,
            "own_foreground_teardown_requested": self.requested,
            "reaped_exit_code": reaped_exit_code,
            "scientific_credit": False,
            "ordinary_case_disposition_changed": False,
        }
        if self.output:
            save(self.output / "termination.json", result)
        return result


class FreshHistory:
    """Bind before starting the independently enrolled foreground child; poll from its existing wait loop."""

    def __init__(
        self, enrollment, externally_enrolled_sha256, history, receipt_dir, stop_owned, *, closed_file_replay=False
    ):
        data = Path(enrollment).read_bytes()
        if digest(data) != externally_enrolled_sha256:
            raise ValueError("Independent prospective enrollment fingerprint mismatch.")
        e = json.loads(data)
        if (
            e.get("scope") != SCOPE
            or e.get("mode") != "engineering-failure-only"
            or e.get("window") not in ("native-short-44", "public-warning-44")
            or e.get("steps") != 44
            or e.get("fixed_bounds") != list(WINDOWS[e["window"]][1:3])
            or e.get("tolerance_Pa") != 250
            or e.get("ordinary_job") is not False
            or e.get("formal_arm") is not False
        ):
            raise ValueError("Unsupported ordinary, formal, variable-window or relative comparison.")
        self.path = Path(history)
        if self.path.is_symlink() or self.path.exists() or not self.path.parent.is_dir():
            raise ValueError("History must start absent in the dedicated foreground occurrence.")
        pair = e.get("initial_fields_sha256")
        if pair is None and closed_file_replay:
            initial = ()
        elif isinstance(pair, dict) and set(pair) == {"rotor", "stator"}:
            initial = (pair["rotor"], pair["stator"])
        else:
            raise ValueError("Both enrolled initial fields are required.")
        self.observer = Observer(
            Binding(e["scope"], e["window"], e["target_Pa"], e["issue"], externally_enrolled_sha256, initial),
            receipt_directory=receipt_dir,
            on_excluded=stop_owned,
        )
        self.file = None

    def poll(self):
        if self.file is None:
            try:
                fd = os.open(self.path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
            except FileNotFoundError:
                return
            self.file = os.fdopen(fd, "rb")
        source = os.fstat(self.file.fileno())
        try:
            actual = self.path.lstat()
            if (
                not stat.S_ISREG(source.st_mode)
                or not os.path.samestat(source, actual)
                or actual.st_size < self.file.tell()
            ):
                raise ValueError("Native history rotated, was replaced, or shrank.")
            while chunk := self.file.read(64 * 1024):
                self.observer.feed(chunk)
        except (OSError, ValueError) as e:
            self.observer.invalid = str(e)
            raise

    def finish(self, observed_child_returncode):
        if type(observed_child_returncode) is not int:
            raise ValueError("The foreground child must be reaped before closing.")
        try:
            if self.observer.invalid is None:
                self.poll()  # Recover complete context already flushed at exit, without waiting.
        except (OSError, ValueError) as exc:
            self.observer.invalid = str(exc)
        finally:
            if self.file is not None:
                self.file.close()
        return self.observer.finish(reaped_exit_code=observed_child_returncode)
