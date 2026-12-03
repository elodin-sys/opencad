"""Replay historical Stage 35 expenses with the issued Rotor 37 #90 registration."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import runpy
import subprocess
import sys
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
M9 = ROOT / "results/_spikes/opengrid/_recovery-review/m9-takeover"
CASES = M9 / "failure-reproductions-20261129"
FINE = CASES / "stage35/followon-terminal/fine-tip-crosscheck/fine-limiter-recovery"
STATION = Path(__file__).with_name("stage35_historical_station.py").resolve()
RHS_PREDECESSOR = FINE / "rhs-location/owner/predecessor.py"
HOLD_SCIENCE = CASES / "rotor37/public-speedline/full-pressure-hold/science.py"
HOLD_SCIENCE_SHA = "2f77a27992215d1d02c09063bfed27985a4ddf307dab188e3a7dd25db5e398f0"
# These actual bytes end with the #90 entry whose digest is checked by its signed grant.
HOLD_LOG_BYTES = 647827
HOLD_LOG_SHA = "956bd7811f56cdfa7f699a7360febc3e4864e7c68124fa63acffef145e2db05f"
CHILDREN = {
    STATION: ("1576b3eaba3d9fe30ae62daeffc1cf27bb1a444de97ca2f5abdfe52abf60dc8c", [str(ROOT), str(FINE)]),
    RHS_PREDECESSOR: ("423fae7f81f7fcb9a36f31faf1547431b995a2798d0bf2c4213e44161b1c7107", []),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_child(argv):
    path = Path(argv[0])
    pin, args = CHILDREN[path]
    require(argv[1:] == args and path.resolve() == path and sha256(path.read_bytes()).hexdigest() == pin,
            "Unexpected historical expense verifier or arguments")
    return path


@contextmanager
def issued_registration():
    # The sealed #90 reader indexes every Rotor registration for a "change" column.
    # Scope its original log to the exact caller. Other readers still obtain the current log.
    if getattr(Path.read_bytes, "issued_registration_root", None) == ROOT:
        yield
        return
    registry = ROOT / "truth/calibration-log.yaml"
    original_read = Path.read_bytes
    original_run = subprocess.run

    def read(path):
        raw = original_read(path)
        if path == registry:
            caller = sys._getframe(1).f_code
            if caller.co_filename == str(HOLD_SCIENCE) and caller.co_name == "reg":
                require(sha256(original_read(HOLD_SCIENCE)).hexdigest() == HOLD_SCIENCE_SHA, "Unexpected #90 reader")
                prefix = raw[:HOLD_LOG_BYTES]
                require(sha256(prefix).hexdigest() == HOLD_LOG_SHA, "Different historical Rotor 37 registration prefix")
                return prefix
        return raw

    def run(argv, *args, **kwargs):
        if isinstance(argv, list) and argv[:2] == [sys.executable, "-IB"] and len(argv) > 2 and Path(argv[2]) in CHILDREN:
            check_child(argv[2:])
            argv = [*argv[:2], __file__, *argv[2:]]
        return original_run(argv, *args, **kwargs)

    read.issued_registration_root = ROOT
    with patch.object(Path, "read_bytes", read), patch.object(subprocess, "run", run):
        yield


_original_view = runpy.run_path(str(check_child([str(STATION), str(ROOT), str(FINE)])))["historical_station_view"]


@contextmanager
def historical_station_view(repo, fine, modules=()):
    with issued_registration(), _original_view(repo, fine, modules):
        yield


if __name__ == "__main__":
    if not (sys.flags.isolated and sys.dont_write_bytecode and len(sys.argv) >= 2):
        raise SystemExit("Use project Python -IB with the historical verifier and its original arguments")
    sys.argv = sys.argv[1:]
    target = check_child(sys.argv)
    with issued_registration():
        runpy.run_path(str(target), run_name="__main__")
