"""Structured live monitoring and phase-aware watchdogs for foreground solver jobs.

The solver's ordinary stdout remains suitable for redirected audit logs.  When a
terminal is available, this module also maintains a compact dashboard on
``/dev/tty`` so ``> results/_logs/<run>.log 2>&1`` does not hide live progress.
Every observation is persisted beside the case as JSONL and as an atomic current
snapshot; the terminal is only a view of that evidence.
"""

from __future__ import annotations

import fcntl
import json
import os
import statistics
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, TextIO


@dataclass(frozen=True)
class WatchdogPolicy:
    """Conservative defaults; a job may override them through ``job["watchdog"]``."""

    warning_s: float = 300.0
    first_iteration_s: float = 1800.0
    no_progress_s: float = 1800.0
    preprocess_s: float = 3600.0
    # the job runner inspects, collects logs and repairs ownership between the container's exit and remote-done.json
    finalize_s: float = 360.0
    consecutive: int = 3

    @classmethod
    def from_job(cls, job: dict[str, Any]) -> WatchdogPolicy:
        raw = job.get("watchdog") or {}
        values = {k: raw[k] for k in cls.__dataclass_fields__ if k in raw}
        policy = cls(**values)
        if min(policy.warning_s, policy.first_iteration_s, policy.no_progress_s, policy.preprocess_s, policy.finalize_s) <= 0:
            raise ValueError("watchdog durations must be positive")
        if policy.consecutive < 2:
            raise ValueError("watchdog consecutive snapshots must be at least two")
        return policy


@dataclass(frozen=True)
class WatchdogDecision:
    state: str = "ok"  # ok | warning | abort
    reason: str | None = None
    stale_s: float = 0.0
    limit_s: float | None = None


def _phase(snapshot: dict[str, Any]) -> str:
    if snapshot.get("done"):
        return "complete"
    phase = str(snapshot.get("phase") or "").strip()
    if phase:
        return phase
    progress = str(snapshot.get("progress") or "")
    if snapshot.get("iteration") is not None or "Begin Solver" in progress:
        return "solver"
    if snapshot.get("container", {}).get("status") in ("created", "running"):
        return "startup"
    return "provision"


def _docker_time(value: Any) -> float | None:
    """Seconds since the epoch of a Docker RFC 3339 timestamp (nanoseconds and the zone dropped: Docker reports UTC)."""
    from datetime import UTC, datetime

    try:
        return datetime.strptime(str(value)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


def _rebooted(snapshot: dict[str, Any]) -> str | None:
    """The reason when the host booted after the container started: the VM restarted under the job (a crash or a host event),
    so no job runner is left to write remote-done.json and waiting for it only delays the teardown."""
    boot = (snapshot.get("host") or {}).get("boot_time")
    started = _docker_time((snapshot.get("container") or {}).get("started_at"))
    if boot is None or started is None or float(boot) <= started + 1.0:
        return None
    from datetime import UTC, datetime

    def at(t: float) -> str:
        return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    return f"VM restarted at {at(float(boot))} while the container ran (started {at(started)}); the job runner did not survive it"


def _fingerprint(snapshot: dict[str, Any]) -> tuple[Any, ...]:
    """Only evidence of useful work; CPU activity alone must never reset staleness."""

    files = snapshot.get("files") or {}
    search = snapshot.get("search") or {}
    return (
        _phase(snapshot),
        snapshot.get("case"),
        snapshot.get("config"),
        snapshot.get("attempt"),
        snapshot.get("iteration"),
        snapshot.get("history_rows"),
        files.get("history", {}).get("size"),
        files.get("history", {}).get("mtime"),
        files.get("log", {}).get("size"),
        files.get("log", {}).get("mtime"),
        files.get("restart", {}).get("size"),
        files.get("restart", {}).get("mtime"),
        search.get("steps"),
        search.get("stall_pressure"),
        snapshot.get("latest"),
    )


class JobMonitor:
    """Persist observations and decide whether a remote solver is demonstrably stuck."""

    def __init__(
        self,
        case_dir: Path,
        label: str,
        *,
        policy: WatchdogPolicy | None = None,
        metadata: dict[str, Any] | None = None,
        now: float | None = None,
    ):
        self.case_dir = Path(case_dir)
        self.label = label
        self.policy = policy or WatchdogPolicy()
        self.metadata = metadata or {}
        self.started = self.phase_started = self.last_progress = time.monotonic() if now is None else now
        self.last_fingerprint: tuple[Any, ...] | None = None
        self.last_phase: str | None = None
        self.unchanged = 0
        self.iteration_events: list[tuple[float, float]] = []
        self.last_iteration: float | None = None
        self.exited_at: float | None = None
        self.path = self.case_dir / "monitor.jsonl"
        self.current = self.case_dir / "monitor-current.json"

    def _limit(self, phase: str, snapshot: dict[str, Any]) -> float | None:
        if phase == "solver":
            if snapshot.get("iteration") is None:
                return self.policy.first_iteration_s
            intervals = [b[0] - a[0] for a, b in zip(self.iteration_events, self.iteration_events[1:]) if b[1] > a[1]]
            adaptive = 10.0 * statistics.median(intervals[-20:]) if intervals else 0.0
            return max(self.policy.no_progress_s, adaptive)
        if phase in ("mesh", "preprocess", "startup"):
            return self.policy.preprocess_s
        return None

    def observe(self, snapshot: dict[str, Any], *, now: float | None = None) -> WatchdogDecision:
        now = time.monotonic() if now is None else now
        phase = _phase(snapshot)
        fingerprint = _fingerprint(snapshot)
        if phase != self.last_phase:
            self.phase_started = self.last_progress = now
            self.unchanged = 0
            self.last_phase = phase
            self.last_fingerprint = None
        if fingerprint != self.last_fingerprint:
            self.last_progress = now
            self.unchanged = 0
            self.last_fingerprint = fingerprint
        else:
            self.unchanged += 1
        iteration = snapshot.get("iteration")
        if iteration is not None:
            try:
                value = float(iteration)
            except (TypeError, ValueError):
                value = None
            if value is not None and value != self.last_iteration:
                self.iteration_events.append((now, value))
                self.iteration_events = self.iteration_events[-32:]
                self.last_iteration = value
        total = snapshot.get("total_iterations")
        if total is not None and iteration is not None and len(self.iteration_events) >= 2:
            rates = [
                (b[0] - a[0]) / (b[1] - a[1])
                for a, b in zip(self.iteration_events, self.iteration_events[1:])
                if b[1] > a[1]
            ]
            if rates:
                snapshot["eta_s"] = max(0.0, (float(total) - float(iteration)) * statistics.median(rates[-20:]))

        stale = max(0.0, now - self.last_progress)
        limit = self._limit(phase, snapshot)
        container = snapshot.get("container") or {}
        exited = not snapshot.get("done") and container.get("status") in ("dead", "exited")
        rebooted = _rebooted(snapshot) if exited else None
        if not exited:
            self.exited_at = None
        elif self.exited_at is None:
            self.exited_at = now
        if rebooted:
            decision = WatchdogDecision("abort", rebooted, stale, self.policy.finalize_s)
        elif exited and now - self.exited_at >= self.policy.finalize_s:
            decision = WatchdogDecision(
                "abort", f"container {container['status']} without remote-done.json for {now - self.exited_at:.0f} s", stale,
                self.policy.finalize_s,
            )
        elif exited:
            decision = WatchdogDecision("warning", f"container {container['status']}, awaiting remote-done.json", stale,
                                        self.policy.finalize_s)
        elif limit is not None and stale >= limit and self.unchanged >= self.policy.consecutive:
            what = "no first solver iteration" if phase == "solver" and snapshot.get("iteration") is None else f"no {phase} progress"
            decision = WatchdogDecision("abort", f"{what} for {stale:.0f} s", stale, limit)
        elif stale >= self.policy.warning_s and self.unchanged >= 1:
            decision = WatchdogDecision("warning", f"{phase} unchanged for {stale:.0f} s", stale, limit)
        else:
            decision = WatchdogDecision(stale_s=stale, limit_s=limit)
        self._record(snapshot, decision, now)
        _DASHBOARD.update(self.label, snapshot, decision, self.metadata)
        return decision

    def event(self, phase: str, **fields: Any) -> None:
        self.observe({"phase": phase, **fields})

    def _record(self, snapshot: dict[str, Any], decision: WatchdogDecision, now: float) -> None:
        self.case_dir.mkdir(parents=True, exist_ok=True)
        row = {
            "schema": 1,
            "ts": time.time(),
            "elapsed_s": round(now - self.started, 3),
            "job": self.label,
            "metadata": self.metadata,
            "snapshot": snapshot,
            "watchdog": asdict(decision),
        }
        with self.path.open("a", encoding="utf-8") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            stream.write(json.dumps(row, default=str, separators=(",", ":")) + "\n")
        tmp = self.current.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(row, indent=2, default=str) + "\n", encoding="utf-8")
        tmp.replace(self.current)

    def close(self, snapshot: dict[str, Any] | None = None) -> None:
        if snapshot is not None:
            _DASHBOARD.update(self.label, snapshot, WatchdogDecision(), self.metadata)
        _DASHBOARD.close(self.label)


def summary(snapshot: dict[str, Any], decision: WatchdogDecision | None = None) -> str:
    phase = _phase(snapshot)
    bits = [phase]
    if snapshot.get("case"):
        bits.append(str(snapshot["case"]))
    if snapshot.get("iteration") is not None:
        bits.append(f"iter {snapshot['iteration']}")
    container = snapshot.get("container") or {}
    if container.get("cpu"):
        bits.append(f"cpu {container['cpu']}")
    if container.get("memory"):
        bits.append(f"mem {container['memory']}")
    host = snapshot.get("host") or {}
    if host.get("disk_free_gb") is not None:
        bits.append(f"disk {host['disk_free_gb']:g} GiB free")
    if snapshot.get("ranks"):
        bits.append(f"{snapshot['ranks']} ranks")
    metrics = snapshot.get("metrics") or {}
    for name, value in metrics.items():
        if any(key in name.lower() for key in ("massflow", "pressureratio", "efficiency")):
            bits.append(f"{name} {value:.5g}")
            break
    if snapshot.get("eta_s") is not None:
        eta = float(snapshot["eta_s"])
        bits.append(f"eta {eta / 3600:.1f}h" if eta >= 3600 else f"eta {eta / 60:.0f}m")
    if decision and decision.state != "ok":
        bits.append(f"{decision.state.upper()}: {decision.reason}")
    elif snapshot.get("progress"):
        bits.append(str(snapshot["progress"])[-100:])
    return " | ".join(bits)


def lifecycle(root: Path, label: str, phase: str, **fields: Any) -> None:
    """Record and display a short-lived pipeline/worker lifecycle event."""

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    snapshot = {"phase": phase, "progress": fields.pop("progress", phase), **fields}
    row = {"schema": 1, "ts": time.time(), "job": label, "snapshot": snapshot, "watchdog": asdict(WatchdogDecision())}
    with (root / "monitor.jsonl").open("a", encoding="utf-8") as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        stream.write(json.dumps(row, default=str, separators=(",", ":")) + "\n")
    _DASHBOARD.update(label, snapshot, WatchdogDecision(), {})


class _TerminalDashboard:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.states: dict[str, str] = {}
        self.stream: TextIO | None = None
        self.lines = 0

    def _open(self) -> TextIO | None:
        mode = os.environ.get("OPENCAD_MONITOR", "auto").lower()
        if mode in ("off", "plain") or os.environ.get("PYTEST_CURRENT_TEST"):
            return None
        if mode == "auto" and not (sys.stderr.isatty() or sys.stdout.isatty()):
            try:
                fd = os.open("/dev/tty", os.O_WRONLY | os.O_NOCTTY)
            except OSError:
                return None
            return os.fdopen(fd, "w", buffering=1, closefd=True)
        try:
            return open("/dev/tty", "w", buffering=1)
        except OSError:
            return sys.stderr if sys.stderr.isatty() else None

    def update(
        self, label: str, snapshot: dict[str, Any], decision: WatchdogDecision, metadata: dict[str, Any]
    ) -> None:
        with self.lock:
            if self.stream is None:
                self.stream = self._open()
            if self.stream is None:
                return
            prefix = " ".join(
                str(metadata.get(k)) for k in ("simulation", "level", "region", "size") if metadata.get(k) is not None
            )
            self.states[label] = f"{label}{' ' + prefix if prefix else ''}: {summary(snapshot, decision)}"
            self._render()

    def close(self, label: str) -> None:
        with self.lock:
            if label in self.states and self.stream is not None:
                self._render()

    def _render(self) -> None:
        assert self.stream is not None
        rows = [f"[opencad] {line}" for _, line in sorted(self.states.items())]
        if self.lines:
            self.stream.write(f"\x1b[{self.lines}F")
        for row in rows:
            self.stream.write("\x1b[2K" + row + "\n")
        for _ in range(max(0, self.lines - len(rows))):
            self.stream.write("\x1b[2K\n")
        self.stream.flush()
        self.lines = len(rows)


_DASHBOARD = _TerminalDashboard()
