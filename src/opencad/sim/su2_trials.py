"""Optional raw records for settled single-row pressure-search trials, independent of final admission."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tarfile
import tempfile


FILES = ("step.cfg", "history.csv", "surface_flow.dat")


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _stamp(path, *, input_file=False):
    try:
        s = path.stat() if input_file else path.lstat()
    except FileNotFoundError:
        return None
    _need(stat.S_ISREG(s.st_mode), f"{path.name} is not a regular solver file")
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def _digest(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(chunk)
    return h.hexdigest()


def _sha(path):
    with path.open("rb") as stream:
        return _digest(stream)


def inlet_input(deck):
    if not re.search(rb"^\s*SPECIFIED_INLET_PROFILE\s*=\s*YES\s*$", deck, re.M):
        return None
    match = re.search(rb"^\s*INLET_FILENAME\s*=\s*([A-Za-z0-9_.-]+)\s*$", deck, re.M)
    _need(match and match[1] not in (b".", b".."), "unbound specified inlet")
    return match[1].decode()


def expected_inlet(directory):
    try:
        name = inlet_input((directory / "case.cfg").read_bytes())
        if name is None:
            return None
        path = directory / name
        before = _stamp(path, input_file=True)
        _need(before is not None and before[2], "missing prescribed inlet")
        hx = _sha(path)
        _need(before == _stamp(path, input_file=True), "changing prescribed inlet")
        return {"name": name, "sha256": hx}
    except (OSError, ValueError) as exc:
        return {"error": str(exc)}


def _name(occurrence, step):
    _need(re.fullmatch(r"[0-9a-f]{32}", occurrence) and type(step) is int and step >= 0, "invalid trial identity")
    return f"searchtrial-{occurrence}-{step}.tar"


def eligible(row):
    return row.get("code") == 0 and row.get("settled") is True and row.get("stalled") is False


def _controller(row):
    values = {k: v for k, v in row.items() if k != "evidence"}
    if values.get("start") == float("-inf"):
        values["start"] = "seed_without_known_pressure"
    return values


class TrialRecorder:
    def __init__(self, directory, spec, ranks):
        self.directory = Path(directory)
        self.spec = spec
        self.ranks = int(ranks)
        self.used = spec["stations"]["bytes"]
        self.start = None
        self.inputs = {}

    def before(self, retry, actual_deck):
        """Snapshot each real native invocation, including the slower retry and repeated same-pressure passes."""
        self.start = None
        self.finished = None
        try:
            paths = [self.directory / n for n in FILES]
            deck = actual_deck.encode()
            _need(paths[0].read_bytes() == deck, "issued deck differs")
            warm = re.search(rb"^\s*RESTART_SOL\s*=\s*YES\s*$", deck, re.M)
            initial = None
            if warm:
                field = re.search(rb"^\s*SOLUTION_FILENAME\s*=\s*([A-Za-z0-9_-]+)(?:\.dat)?\s*$", deck, re.M)
                _need(field is not None, "unbound initial solution")
                initial = self.directory / (field[1].decode() + ".dat")
            profile = inlet_input(deck)
            expected = self.spec.get("inlet")
            _need((not profile and expected is None) or (profile and expected and expected.get("name") == profile),
                  "applied inlet differs from issued input")
            binary = shutil.which("SU2_CFD")
            _need(binary, "native executable unavailable")
            binary = Path(binary).resolve(strict=True)
            inputs = {"binary": binary, "mesh": self.directory.parent / "mesh.su2"}
            if initial:
                inputs["restart"] = initial
            if profile:
                inputs["inlet"] = self.directory / profile
            stamps = {k: _stamp(p, input_file=True) for k, p in inputs.items()}
            _need(all(s and s[2] > 0 for s in stamps.values()), "missing active physical input")
            self.start = (retry, hashlib.sha256(deck).hexdigest(), [_stamp(p) for p in paths], inputs, stamps)
            # Use the same resolved binary whose stable bytes identify this invocation.
            return str(binary)
        except (OSError, ValueError) as exc:
            self.start_error = str(exc)

    def after(self, code):
        # Observe the native files before the driver's multizone-history compatibility copy.
        if code == 0 and self.start is not None:
            try:
                paths = [self.directory / n for n in FILES]
                self.finished = [_stamp(p) for p in paths]
            except (OSError, ValueError) as exc:
                self.start, self.start_error = None, str(exc)

    def retain(self, step, row):
        """Return an explicit failure reason while preserving the solver's own search/return behavior."""
        if not eligible(row):
            return {"status": "not_search_settled"}
        try:
            info = self.spec["stations"]
            if "sha256" not in info:
                return {"status": info["status"], "reason": info["reason"]}
            _need(self.start is not None, getattr(self, "start_error", "missing native invocation"))
            retry, deck_hash, before, inputs, input_stamps = self.start
            paths = [self.directory / n for n in FILES]
            after = [_stamp(p) for p in paths]
            _need(self.finished == after and all(s and s[2] > 0 for s in after) and after[0] == before[0], "missing output or changed step deck")
            _need(all(a != b for a, b in zip(after[1:], before[1:])), "stale native surface/history")
            limit = self.spec["byte_limit"] - self.used
            raw_names = list(FILES)
            if "inlet" in inputs:
                raw_names.append("inlet-profile.dat")
                paths.append(inputs["inlet"])
            sizes = [s[2] for s in after] + ([input_stamps["inlet"][2]] if "inlet" in inputs else [])
            if sum(sizes) > limit:
                return {"status": "byte_limit"}
            pressure = re.search(rb"outlet, STATIC_PRESSURE_1D,\s*([0-9.eE+-]+)", paths[0].read_bytes())
            _need(pressure and float(pressure[1]) == float("%.9g" % row["p"]), "controller pressure differs from applied deck")
            hashes = {name: _sha(p) for name, p in zip(raw_names, paths)}
            bound = {}
            for key, file in inputs.items():
                stamp = input_stamps[key]
                if stamp not in self.inputs:
                    self.inputs[stamp] = hashes["inlet-profile.dat"] if key == "inlet" else _sha(file)
                bound[key] = {"name": file.name, "sha256": self.inputs[stamp]}
            bound["binary"]["path"] = str(inputs["binary"])
            _need(bound["mesh"]["sha256"] == self.spec["mesh_sha256"], "guest mesh differs from request")
            _need(bound.get("inlet") == self.spec.get("inlet"), "actual prescribed inlet bytes differ")
            _need(hashes["step.cfg"] == deck_hash, "wrong applied configuration")
            manifest = dict(schema=1, request=self.spec, step=step, controller=_controller(row), ranks=self.ranks,
                            retry=retry, inputs=bound, hashes=hashes, role="search_settled_only")
            body = json.dumps(manifest, sort_keys=True, allow_nan=False).encode()
            name = _name(self.spec["occurrence"], step)
            blocks = 2 + sum(1 + (n + 511) // 512 for n in [*sizes, len(body)])
            if (blocks * 512 + tarfile.RECORDSIZE - 1) // tarfile.RECORDSIZE * tarfile.RECORDSIZE > limit:
                return {"status": "byte_limit"}
            with tempfile.NamedTemporaryFile(dir=self.directory, prefix=".trial-", suffix=".tmp") as temp:
                with tarfile.open(fileobj=temp, mode="w", format=tarfile.USTAR_FORMAT) as tar:
                    for name_in_tar, path, nbytes in zip(raw_names, paths, sizes):
                        item = tarfile.TarInfo(name_in_tar)
                        item.size = nbytes
                        with path.open("rb") as source:
                            tar.addfile(item, source)
                    item = tarfile.TarInfo("manifest.json")
                    item.size = len(body)
                    tar.addfile(item, io.BytesIO(body))
                temp.flush()
                size = os.fstat(temp.fileno()).st_size
                if size > limit:
                    return {"status": "byte_limit"}
                _need([_stamp(self.directory / n) for n in FILES] == after and
                      all(_stamp(file, input_file=True) == input_stamps[key] for key, file in inputs.items()),
                      "solver file changed during capture")
                digest = _sha(Path(temp.name))
                os.link(temp.name, self.directory / name)
            self.used += size
            return {"status": "recorded", "bytes": size, "sha256": digest}
        except (OSError, ValueError, tarfile.TarError) as exc:
            return {"status": "capture_failed", "reason": str(exc)}


def inspect_return(directory, archive, spec, source, *, cached):
    """Only the case's own execution record can identify a trial. A cache hit never reruns the search."""
    if not isinstance(spec, dict) or not re.fullmatch(r"[0-9a-f]{32}", str(spec.get("occurrence", ""))) or source.get("trial_occurrence") != spec["occurrence"]:
        return {"status": "cached_without_evidence" if cached else "unavailable", "records": []}
    rows = []
    complete = True
    support = spec["stations"]
    used = support["bytes"]
    if "sha256" in support:
        name = "stations-" + support["sha256"] + ".npz"
        path = archive / name
        try:
            _need(re.fullmatch(r"[0-9a-f]{64}", support["sha256"]) and path.is_file() and _sha(path) == support["sha256"],
                  "missing or changed matching station geometry")
        except (OSError, ValueError) as exc:
            complete = False
            support = {**support, "status": "unavailable", "reason": str(exc)}
    for step, row in enumerate(source.get("steps", [])):
        if not eligible(row):
            continue
        claim = row.get("evidence") or {"status": "unavailable"}
        item = {"step": step, "pressure_pa": row["p"], "status": claim["status"]}
        try:
            if claim["status"] == "recorded":
                name = _name(spec["occurrence"], step)
                dest = archive / name
                path = dest if dest.exists() else directory / name
                stamp = _stamp(path, input_file=True)
                _need(stamp and 0 < stamp[2] == claim["bytes"] <= spec["byte_limit"] - used, "missing or oversized trial")
                _need(_sha(path) == claim["sha256"], "trial archive digest")
                raw_names = [*FILES, *(["inlet-profile.dat"] if spec.get("inlet") else [])]
                with tarfile.open(path, "r:") as tar:
                    _need([m.name for m in tar] == [*raw_names, "manifest.json"] and all(m.isfile() for m in tar), "unexpected archive members")
                    member = tar.getmember("manifest.json")
                    _need(member.size <= 65536, "oversized trial manifest")
                    manifest = json.load(tar.extractfile(member))
                    for raw in raw_names:
                        with tar.extractfile(raw) as f:
                            _need(_digest(f) == manifest["hashes"][raw], "changed native archive member")
                _need(manifest["inputs"].get("inlet") == spec.get("inlet") and
                      (not spec.get("inlet") or manifest["hashes"]["inlet-profile.dat"] == spec["inlet"]["sha256"]) and
                      manifest["inputs"]["mesh"]["sha256"] == spec["mesh_sha256"] and
                      re.fullmatch(r"[0-9a-f]{64}", manifest["inputs"]["binary"]["sha256"]), "unbound mesh, inlet or executable")
                _need(manifest.get("role") == "search_settled_only" and manifest.get("schema") == 1 and
                      manifest["request"] == spec and manifest["step"] == step and
                      manifest["controller"] == _controller(row), "different pressure-search occurrence")
                _need(_stamp(path, input_file=True) == stamp, "changed trial in receiver")
                if path != dest:
                    archive.mkdir(parents=True, exist_ok=True)
                    try:
                        os.link(path.resolve(strict=True), dest)
                    except FileExistsError:
                        _need(_stamp(dest, input_file=True) and _sha(dest) == claim["sha256"], "different existing archive")
                    path.unlink(missing_ok=True)
                used += stamp[2]
                item.update(sha256=claim["sha256"], bytes=stamp[2], path=f"search-evidence/{name}")
        except (OSError, ValueError, TypeError, KeyError, EOFError, tarfile.TarError) as exc:
            item.update(status="unavailable", reason=str(exc))
        if item["status"] != "recorded":
            complete = False
            if "reason" in claim:
                item.setdefault("reason", claim["reason"])
        rows.append(item)
    status = "partial" if not complete else "complete" if rows else "no_settled_trials"
    return {"status": status, "occurrence": spec["occurrence"], "station_support": support, "records": rows, "bytes": used,
            "source": "completed_controller" if "code" in source else "partial_search", "role": "search_settled_only"}


def station_support(level, archive, limit):
    """Save the two small physical station rosters once, including mesh point IDs and XYZ on that mesh."""
    import numpy as np
    try:
        markers = json.loads((level / "markers.json").read_bytes())
        xyz = np.load(level / "points.npy", mmap_mode="r", allow_pickle=False)
        arrays = {}
        for name in ("inlet", "outlet"):
            ids = np.asarray(markers[name], dtype="int64")
            _need(ids.ndim == 1 and len(ids) and np.all((0 <= ids) & (ids < len(xyz))), "bad station IDs")
            arrays[name + "_ids"] = ids
            arrays[name + "_xyz"] = xyz[ids]
        if sum(a.nbytes for a in arrays.values()) > limit:
            return {"status": "byte_limit", "reason": "station support exceeds requested cap", "bytes": 0}
        archive.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(dir=archive, prefix=".stations-") as tmp:
            np.savez(tmp, **arrays)
            tmp.flush()
            size = os.fstat(tmp.fileno()).st_size
            if size > limit:
                return {"status": "byte_limit", "reason": "station support exceeds requested cap", "bytes": 0}
            hx = _sha(Path(tmp.name))
            dest = archive / ("stations-" + hx + ".npz")
            try:
                os.link(tmp.name, dest)
            except FileExistsError:
                _need(_stamp(dest, input_file=True) and _sha(dest) == hx, "changed stored station geometry")
        return {"sha256": hx, "bytes": size, "path": "search-evidence/" + dest.name}
    except (OSError, KeyError, ValueError) as exc:
        return {"status": "unavailable", "reason": str(exc), "bytes": 0}


def report(directory, archive, case, level, done):
    """Optional evidence status must not turn a valid ordinary result into a postprocessing error."""
    cached = not case["run"]
    try:
        started_path = directory / "started.json"
        started = json.loads(started_path.read_bytes()) if started_path.is_file() else {}
        spec = started.get("search_evidence") if cached else case.get("search_evidence")
        if not spec or started.get("hash") != case["key"] or started.get("search_evidence") != spec or (
            spec["key"], spec["case"], spec["level"]
        ) != (case["key"], case["dir"], level):
            return {"status": "cached_without_evidence" if cached else "unavailable", "records": []}
        source = done
        if source.get("trial_occurrence") != spec["occurrence"] and (directory / "search.json").is_file():
            source = json.loads((directory / "search.json").read_bytes())
        return inspect_return(directory, archive, spec, source, cached=cached)
    except (OSError, TypeError, ValueError, KeyError, AttributeError, EOFError) as exc:
        return {"status": "partial", "reason": str(exc), "records": []}
