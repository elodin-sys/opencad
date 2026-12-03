"""Bounded VM reports and private Azure Blob storage for named scratch artifacts."""

import base64
import binascii
import datetime
import hashlib
import json
import os
import re
import selectors
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, quote

from opencad.sim import remote_artifact_guest as guest

MAX_FILES = 64
ARCHIVE_SECONDS = 15 * 60
INTERRUPTED_SECONDS = 120
MANIFEST = "compact-handback.json"
RECEIPTS = "compact-handback"


def identity(size, sha):
    if type(size) is not int or size < 0 or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ValueError("Expected a nonnegative byte count and a SHA-256 digest")


def configuration(raw):
    if not isinstance(raw, dict) or set(raw) - {"receipts", "native", "archive", "restore"}:
        raise ValueError("Invalid compact handback configuration")
    result = {}
    for key in ("receipts", "native", "restore"):
        items = raw.get(key, [])
        if not isinstance(items, list) or len(items) > MAX_FILES:
            raise ValueError(f"Invalid compact handback {key} list")
        result[key] = items.copy()
    names = [guest.exact_name(name) for name in result["receipts"] + result["native"]]
    if not names or len(set(names)) != len(names) or len(names) > MAX_FILES:
        raise ValueError("Provide unique exact receipt and native paths for compact handback")
    restores = []
    for row in result["restore"]:
        if not isinstance(row, dict) or set(row) != {"name", "bytes", "sha256"}:
            raise ValueError("Invalid pinned blob restore entry")
        restores.append(guest.exact_name(row["name"]))
        identity(row["bytes"], row["sha256"])
    for group in (names, restores):
        paths = {Path(name.casefold()) for name in group}
        if len(paths) != len(group) or any(set(path.parents) & paths for path in paths):
            raise ValueError("Artifact filenames must be unique and cannot contain one another")
    config = raw.get("archive")
    if result["native"] or restores:
        if not isinstance(config, dict) or set(config) - {"account", "container", "prefix", "max_bytes"}:
            raise ValueError("Named native artifacts require a private Blob storage account and container")
        account, container = config.get("account"), config.get("container")
        if (not isinstance(account, str) or not re.fullmatch(r"[a-z0-9]{3,24}", account)
                or not isinstance(container, str) or not re.fullmatch(r"(?!.*--)[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", container)):
            raise ValueError("Invalid Azure Blob storage account or container name")
        prefix = config.get("prefix", "opencad")
        guest.exact_name(prefix)
        if "max_bytes" in config and (type(config["max_bytes"]) is not int or config["max_bytes"] < 1):
            raise ValueError("Optional Blob archive byte budget must be positive")
        result["archive"] = {**config, "prefix": prefix}
    elif config is not None:
        raise ValueError("Blob storage requires at least one named native artifact or restore")
    return result


def blob_name(archive, sha):
    return f"{archive['prefix']}/sha256/{sha[:2]}/{sha}"


def _grant(azure, archive, sha, permissions):
    name = blob_name(archive, sha)
    end = datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=30)
    code = azure("storage", "blob", "generate-sas", "--as-user", "--auth-mode", "login", "--https-only",
                 "--account-name", archive["account"], "--container-name", archive["container"], "--name", name,
                 "--permissions", permissions, "--expiry", end.strftime("%Y-%m-%dT%H:%MZ"))
    if isinstance(code, str) and code.lstrip().startswith('"'):
        code = json.loads(code)
    token = code.lstrip("?") if isinstance(code, str) else ""
    query = parse_qs(token)
    if (query.get("sr") != ["b"] or query.get("sp") != [permissions] or query.get("spr") != ["https"]
            or not query.get("sig") or not query.get("skoid") or any(c.isspace() or c == "#" for c in token)):
        raise ValueError("Azure did not issue a restricted user-delegation grant")
    return f"https://{archive['account']}.blob.core.windows.net/{archive['container']}/{quote(name)}?{token}"


def preflight(azure, config):
    archive = config.get("archive")
    if archive is None:
        return
    target = azure("storage", "container", "show", "--auth-mode", "login",
                   "--account-name", archive["account"], "--name", archive["container"])
    properties = target.get("properties") if isinstance(target, dict) else None
    if not isinstance(properties, dict) or "publicAccess" not in properties or properties["publicAccess"] is not None:
        raise ValueError("Azure Blob destination must be an existing private container")
    _grant(azure, archive, "0" * 64, "rw" if config["native"] else "r")


def bounded_command(argv, *, payload=b"", timeout=120, limit=guest.WIRE_LIMIT):
    """Pump SSH without spooling output to the disk or logging grants on failure."""
    end = time.monotonic() + timeout
    output = bytearray()
    sent = 0
    with (subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child,
          selectors.DefaultSelector() as poll):
        try:
            poll.register(child.stdout, selectors.EVENT_READ)
            if payload:
                poll.register(child.stdin, selectors.EVENT_WRITE)
                os.set_blocking(child.stdin.fileno(), False)
            else:
                child.stdin.close()
            while poll.get_map():
                remaining = end - time.monotonic()
                if remaining <= 0 or not (ready := poll.select(remaining)):
                    raise TimeoutError("Compact Azure transport timed out")
                for key, event in ready:
                    if event == selectors.EVENT_WRITE:
                        try:
                            sent += os.write(key.fd, payload[sent:sent + 4096])
                        except BrokenPipeError as exc:
                            raise RuntimeError("Compact Azure transport did not accept its request") from exc
                        if sent == len(payload):
                            poll.unregister(key.fileobj)
                            child.stdin.close()
                    else:
                        chunk = os.read(key.fd, min(limit - len(output) + 1, 65536))
                        if not chunk:
                            poll.unregister(key.fileobj)
                        else:
                            output += chunk
                            if len(output) > limit:
                                raise ValueError("Compact Azure response exceeded its transfer limit")
            if child.wait(timeout=max(0, end - time.monotonic())):
                raise RuntimeError("Compact Azure transport failed")
            return bytes(output)
        finally:
            if child.poll() is None:
                child.kill()


def guest_command(config):
    script = Path(guest.__file__).read_text(encoding="utf-8")
    return shlex.join(["python3", "-c", script]), json.dumps(config, separators=(",", ":")).encode("ascii")


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("Compact Azure artifact deadline exceeded")
    return seconds


def _native(transport, azure, directory, archive, operation, name, row, deadline):
    _remaining(deadline)
    url = _grant(azure, archive, row["sha256"], "r" if operation == "restore" else "rw")
    reply = transport({"operation": operation, "directory": directory, "name": name, "url": url,
                       "bytes": row["bytes"], "sha256": row["sha256"]}, timeout=_remaining(deadline), limit=4096)
    expected = {"restored"} if operation == "restore" else {"archived", "reused"}
    if not isinstance(reply, dict) or reply.get("status") not in expected:
        reason = reply.get("reason", "invalid guest receipt") if isinstance(reply, dict) else "invalid guest receipt"
        if not isinstance(reason, str) or not re.fullmatch(r"[A-Za-z0-9 ,.-]{1,120}", reason):
            reason = "invalid guest receipt"
        raise ValueError(f"Could not {operation} named Azure artifact {name}: {reason}")
    if reply != {"status": reply["status"], "bytes": row["bytes"], "sha256": row["sha256"]}:
        raise ValueError("Named native artifact identity changed during Azure transfer")
    return {**reply, "blob": blob_name(archive, row["sha256"])}


def restore(transport, azure, directory, config):
    deadline = time.monotonic() + ARCHIVE_SECONDS
    return {row["name"]: _native(transport, azure, directory, config["archive"], "restore", row["name"], row, deadline)
            for row in config["restore"]}


def _received(reply, config):
    names = {name: kind for kind in ("receipts", "native") for name in config[kind]}
    if not isinstance(reply, dict) or set(reply) != {"files"} or not isinstance(reply["files"], dict) or set(reply["files"]) != set(names):
        raise ValueError("Compact Azure response did not match the exact allowed files")
    total = 0
    rows, receipts = {}, {}
    for name, original in reply["files"].items():
        expected_kind = "receipt" if names[name] == "receipts" else "native"
        if not isinstance(original, dict) or original.get("kind") != expected_kind:
            raise ValueError("Compact Azure response contained the wrong artifact kind")
        status = original.get("status")
        fields = {"status", "kind"}
        if status == "present":
            fields |= {"bytes", "sha256"}
            identity(original.get("bytes"), original.get("sha256"))
            if expected_kind == "receipt":
                fields.add("data")
                total += original["bytes"]
                data = original.get("data")
                if total > guest.RECEIPT_LIMIT or not isinstance(data, str) or len(data) != 4 * ((original["bytes"] + 2) // 3):
                    raise ValueError("Compact Azure receipt exceeded its declared size")
                try:
                    content = base64.b64decode(data, validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise ValueError("Invalid compact Azure receipt encoding") from exc
                if len(content) != original["bytes"] or hashlib.sha256(content).hexdigest() != original["sha256"]:
                    raise ValueError("Compact Azure receipt content failed its digest")
                receipts[name] = content
        elif status == "oversize" and expected_kind == "receipt":
            fields.add("bytes")
            if type(original.get("bytes")) is not int or original["bytes"] < 0:
                raise ValueError("Invalid oversized Azure receipt length")
        elif status not in ("missing", "unsafe_or_incomplete"):
            raise ValueError("Invalid compact Azure receipt status")
        if set(original) != fields:
            raise ValueError("Unexpected data in the compact Azure response")
        rows[name] = {k: v for k, v in original.items() if k != "data"}
    return rows, receipts


def collect(transport, azure, directory, case, config, *, native_exit, outcome, restores):
    deadline = time.monotonic() + (INTERRUPTED_SECONDS if outcome == "cancelled" else ARCHIVE_SECONDS)
    reply = transport({"operation": "collect", "directory": directory, "receipts": config["receipts"],
                       "native": config["native"]}, timeout=min(120, _remaining(deadline)), limit=guest.WIRE_LIMIT)
    rows, receipts = _received(reply, config)
    if receipts:
        with tempfile.TemporaryDirectory(prefix=".compact-handback-", dir=case) as storage:
            pending = Path(storage) / RECEIPTS
            for name, data in receipts.items():
                file = pending / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(data)
            pending.rename(case / RECEIPTS)
    archive = config.get("archive")
    archived_bytes = 0
    stored = {}
    for name, row in rows.items():
        if row["status"] != "present":
            continue
        if row["kind"] == "receipt":
            row["status"] = "retained"
            continue
        sha = row["sha256"]
        if sha in stored:
            if row["bytes"] != stored[sha]["bytes"]:
                raise ValueError("Conflicting byte counts for the same Azure artifact SHA-256")
            row.update(stored[sha], status="reused")
            continue
        limit = archive.get("max_bytes")
        if limit is not None and row["bytes"] > limit - archived_bytes:
            row["status"] = "archive_budget_exceeded"
            continue
        try:
            stored[sha] = _native(transport, azure, directory, archive, "archive", name, row, deadline)
            row.update(stored[sha])
            if row["status"] == "archived":
                archived_bytes += row["bytes"]
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            row["status"] = "archive_failed"
    result = {"schema": 1, "outcome": outcome, "native_exit": native_exit, "files": rows, "restored": restores,
              "status": "complete" if all(row["status"] in {"retained", "archived", "reused"} for row in rows.values()) else "incomplete"}
    if archive is not None:
        result["archive"] = {k: archive[k] for k in ("account", "container", "prefix")}
    publish_manifest(case, result, retained=sum(map(len, receipts.values())))
    return result


def publish_manifest(case, result, *, retained=0):
    manifest = (json.dumps(result, indent=2, allow_nan=False) + "\n").encode("ascii")
    if len(manifest) + retained > guest.DURABLE_LIMIT:
        raise ValueError("Compact Azure handback would exceed its durable size limit")
    with tempfile.TemporaryDirectory(prefix=".compact-handback-", dir=case) as storage:
        pending = Path(storage) / MANIFEST
        pending.write_bytes(manifest)
        os.link(pending, case / MANIFEST)
