"""Build the native benchmark CLI under the same advisory locks as bench::run."""
import fcntl
import os
from pathlib import Path
import stat
import sys


def take(path: Path, *, owner: int | None = None) -> int:
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                 0o600 if owner is not None else 0o666)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or (owner is not None and info.st_uid != owner):
            raise OSError(f"unexpected lock file {path}")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"another OpenGrid benchmark holds {path}", file=sys.stderr)
            raise SystemExit(3) from None
        os.set_inheritable(fd, True)
        return fd
    except BaseException:
        os.close(fd)
        raise


def build(output: Path) -> None:
    uid = os.geteuid()
    take(Path("/var/tmp") / f"opengrid-bench-{uid}.lock", owner=uid)
    output.mkdir(parents=True, exist_ok=True)
    take(output / ".opengrid-suite.lock")
    # exec keeps the locks in Cargo even if the calling Just recipe is killed.
    os.execvp("cargo", ["cargo", "build", "--release", "--features", "bench", "-p", "opengrid-cli"])


if __name__ == "__main__":
    build(Path(sys.argv[1]))
