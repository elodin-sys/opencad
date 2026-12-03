"""Exercise the exact wire and Blob data plane without Azure jobs or network."""

import base64
import hashlib
import io
import json
import shlex
import subprocess
import sys
import urllib.error
import xml.etree.ElementTree as ET

import pytest

from opencad.sim import remote_artifact_guest as guest
from opencad.sim import remote_artifacts as artifacts


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("bad", ["*.json", "a/../x", "a//x", "a\\x", "/x"])
def test_only_relative_exact_names(bad):
    with pytest.raises(ValueError):
        artifacts.configuration({"receipts": [bad]})


def test_allowlist_rejects_case_aliases_and_conflicting_restore_paths():
    for paths in (["result", "RESULT"], ["case", "case/output"]):
        with pytest.raises(ValueError, match="cannot contain"):
            artifacts.configuration({"receipts": paths})
    with pytest.raises(ValueError, match="SHA-256"):
        artifacts.configuration({"receipts": ["receipt.json"], "restore": [{"name": "seed.dat", "bytes": 32, "sha256": "x"}]})


def test_guest_refuses_symlinks_and_does_not_return_native_bytes(tmp_path, monkeypatch):
    results = tmp_path / "results"
    results.mkdir()
    (results / "small").write_bytes(b"OK")
    (results / "larger").write_bytes(b"oversize")
    (results / "native.dat").write_bytes(b"abc123")
    (results / "link").symlink_to(results / "small")
    (tmp_path / "dirlink").symlink_to(results)
    monkeypatch.setattr(guest, "RECEIPT_LIMIT", 2)
    files = guest.collect(tmp_path, ["results/small", "results/larger", "results/link", "dirlink/small", "absent"], ["results/native.dat"])
    assert files["results/small"]["data"] == "T0s="
    assert files["results/larger"] == {"kind": "receipt", "status": "oversize", "bytes": 8}
    assert files["results/link"]["status"] == files["dirlink/small"]["status"] == "unsafe_or_incomplete"
    assert files["absent"]["status"] == "missing"
    assert files["results/native.dat"] == {"kind": "native", "status": "present", "bytes": 6, "sha256": sha(b"abc123")}


def test_transfer_bound_and_secret_free_transport_errors():
    command = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"]
    data = b"z" * 65537
    assert artifacts.bounded_command(command, payload=data, limit=len(data)) == data
    with pytest.raises(ValueError, match="exceeded"):
        artifacts.bounded_command(command, payload=data, limit=len(data) - 1)
    secret = b"do-not-log"
    command = [sys.executable, "-c", "import sys; print(sys.stdin.read(), file=sys.stderr); raise SystemExit(3)"]
    with pytest.raises(RuntimeError) as exc:
        artifacts.bounded_command(command, payload=secret)
    assert secret.decode() not in str(exc.value)
    with pytest.raises((TimeoutError, subprocess.TimeoutExpired)):
        artifacts.bounded_command([sys.executable, "-c", "import time; time.sleep(10)"], timeout=0.02)


def test_embedded_guest_program_uses_the_real_bounded_wire(tmp_path):
    (tmp_path / "receipt.json").write_bytes(b'{"ok": true}')
    native = b"native bytes must remain in the VM"
    (tmp_path / "state.dat").write_bytes(native)
    command, payload = artifacts.guest_command({"operation": "collect", "directory": str(tmp_path),
                                                "receipts": ["receipt.json"], "native": ["state.dat"]})
    wire = artifacts.bounded_command([sys.executable, *shlex.split(command)[1:]], payload=payload)
    files = json.loads(wire)["files"]
    assert native not in wire and base64.b64encode(native) not in wire
    assert files["state.dat"] == {"kind": "native", "status": "present", "bytes": len(native), "sha256": sha(native)}
    assert base64.b64decode(files["receipt.json"]["data"]) == b'{"ok": true}'


def fake_azure(*args):
    if args[:3] == ("storage", "container", "show"):
        return {"properties": {"publicAccess": None}}
    assert args[:3] == ("storage", "blob", "generate-sas")
    assert {"--as-user", "--auth-mode", "login", "--https-only"} <= set(args)
    permissions = args[args.index("--permissions") + 1]
    assert permissions in {"rw", "r"}
    return json.dumps(f"sp={permissions}&sr=b&spr=https&skoid=example&sig=unlogged-test-grant") + "\n"


class FakeReply(io.BytesIO):
    def __init__(self, data=b"", headers=None):
        super().__init__(data)
        self.headers = headers or {}


class Blob:
    def __init__(self):
        self.blocks = {}
        self.data = None
        self.metadata = None
        self.ops = []

    def __call__(self, url, method, *, operation=None, data=None, headers=None):
        assert url.startswith("https://workspace123.blob.core.windows.net/private-archive/opencad/sha256/")
        self.ops.append((method, operation))
        if method in ("HEAD", "GET"):
            if self.data is None:
                raise urllib.error.HTTPError("https://sanitized/", 404, "Not Found", {}, None)
            return FakeReply(self.data, self.metadata)
        assert method == "PUT"
        assert headers["Content-MD5"] == base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode()
        if operation["comp"] == "block":
            self.blocks[operation["blockid"]] = data
        else:
            assert operation == {"comp": "blocklist"}
            assert headers["If-None-Match"] == "*"
            self.data = b"".join(self.blocks[row.text] for row in ET.fromstring(data))
            self.metadata = {"Content-Length": str(len(self.data)), "x-ms-meta-sha256": headers["x-ms-meta-sha256"]}
        return FakeReply()


def test_guest_archive_reuses_immutable_hash_and_restores_whole_file(tmp_path, monkeypatch):
    monkeypatch.setattr(guest, "CHUNK", 8)
    host = tmp_path / "host"
    host.mkdir()
    vm = tmp_path / "vm"
    vm.mkdir()
    data = b"the native archive input that must never land on the host"
    (vm / "native.dat").write_bytes(data)
    (vm / "receipt.json").write_bytes(b"{}")
    config = artifacts.configuration({"receipts": ["receipt.json"], "native": ["native.dat"],
                                       "archive": {"account": "workspace123", "container": "private-archive"},
                                       "restore": [{"name": "recovered/seed.dat", "bytes": len(data), "sha256": sha(data)}]})
    fake_storage = Blob()
    monkeypatch.setattr(guest, "request", fake_storage)

    def transfer(payload, *, limit, timeout):
        result = guest.handle(payload)
        assert len(json.dumps(result).encode()) <= limit
        return result

    artifacts.preflight(fake_azure, config)
    result = artifacts.collect(transfer, fake_azure, str(vm), host, config, native_exit=0, outcome="success", restores={})
    assert result["status"] == "complete"
    assert result["files"]["native.dat"]["status"] == "archived" and fake_storage.data == data
    assert (host / "compact-handback" / "receipt.json").read_bytes() == b"{}"
    assert not (host / "native.dat").exists() and not (host / "compact-handback" / "native.dat").exists()
    assert "unlogged-test-grant" not in (host / "compact-handback.json").read_text()
    out = artifacts.restore(transfer, fake_azure, str(vm), config)
    assert out["recovered/seed.dat"]["status"] == "restored"
    assert (vm / "recovered" / "seed.dat").read_bytes() == data
    second = tmp_path / "second"
    second.mkdir()
    result = artifacts.collect(transfer, fake_azure, str(vm), second, config, native_exit=137, outcome="failed", restores={})
    assert result["files"]["native.dat"]["status"] == "reused" and result["native_exit"] == 137
    assert len([1 for method, op in fake_storage.ops if method == "PUT" and op["comp"] == "blocklist"]) == 1
    fake_storage.data = b"!" + data[1:]
    config["restore"][0]["name"] = "corrupt.dat"
    with pytest.raises(ValueError, match="did not validate"):
        artifacts.restore(transfer, fake_azure, str(vm), config)
    assert not (vm / "corrupt.dat").exists()


def test_bad_receipt_content_and_extra_rows_fail_closed(tmp_path):
    config = artifacts.configuration({"receipts": ["receipt.json"]})
    row = {"kind": "receipt", "status": "present", "bytes": 4, "sha256": sha(b"nope"), "data": "dHJ1ZQ=="}
    for files in ({"receipt.json": row}, {"receipt.json": row, "unexpected.dat": row}):
        with pytest.raises(ValueError):
            artifacts.collect(lambda *args, files=files, **kw: {"files": files}, fake_azure, "/data/case", tmp_path, config,
                              native_exit=0, outcome="success", restores={})
        assert not list(tmp_path.iterdir())


def test_public_blob_container_and_account_key_grants_are_rejected():
    config = artifacts.configuration({"receipts": ["receipt.json"], "native": ["state.dat"],
                                       "archive": {"account": "workspace123", "container": "private-archive"}})
    with pytest.raises(ValueError, match="private container"):
        artifacts.preflight(lambda *args: {"properties": {"publicAccess": "blob"}}, config)

    def wrong_grant(*args):
        if args[:2] == ("storage", "container"):
            return fake_azure(*args)
        return "sp=rw&sr=b&spr=https&sig=account-key"

    with pytest.raises(ValueError, match="user-delegation"):
        artifacts.preflight(wrong_grant, config)
