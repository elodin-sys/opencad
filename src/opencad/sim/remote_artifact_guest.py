"""Standard-library artifact receiver executed on the Azure VM over SSH."""

import base64
import contextlib
import hashlib
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

WIRE_LIMIT = 16 * 1024**2
DURABLE_LIMIT = 8 * 1024**2
RECEIPT_LIMIT = DURABLE_LIMIT - 128 * 1024
CHUNK = 8 * 1024**2


def exact_name(name):
    if (not isinstance(name, str) or len(name) > 300
            or not all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]*", part) for part in name.split("/"))):
        raise ValueError("Expected an exact relative artifact filename")
    return name


@contextlib.contextmanager
def parent(directory, name, *, create=False):
    *parts, leaf = exact_name(name).split("/")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(directory, flags)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, dir_fd=descriptor)
                except FileExistsError:
                    pass
            next_descriptor = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        yield descriptor, leaf
    finally:
        os.close(descriptor)


@contextlib.contextmanager
def source(directory, name):
    with parent(directory, name) as (descriptor, leaf):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(leaf, flags, dir_fd=descriptor), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Artifact is not a regular file")
            yield stream, info.st_size


def copy_digest(stream, size, dest=None):
    sha = hashlib.sha256()
    left = size
    while left:
        data = stream.read(min(left, CHUNK))
        if not data:
            raise ValueError("Incomplete artifact")
        sha.update(data)
        if dest is not None:
            dest.write(data)
        left -= len(data)
    if stream.read(1):
        raise ValueError("Artifact exceeds its declared length")
    return sha.hexdigest()


def collect(directory, receipts, native):
    rows = {}
    retained = 0
    for kind, names in (("receipt", receipts), ("native", native)):
        for name in names:
            row = {"kind": kind}
            try:
                with source(directory, name) as (stream, size):
                    if kind == "receipt":
                        if size > RECEIPT_LIMIT - retained:
                            rows[name] = {**row, "status": "oversize", "bytes": size}
                            continue
                        data = stream.read(size + 1)
                        if len(data) != size:
                            raise ValueError("Receipt size changed")
                        row["data"] = base64.b64encode(data).decode("ascii")
                        sha = hashlib.sha256(data).hexdigest()
                        retained += size
                    else:
                        sha = copy_digest(stream, size)
                    rows[name] = {**row, "status": "present", "bytes": size, "sha256": sha}
            except FileNotFoundError:
                rows[name] = {"kind": kind, "status": "missing"}
            except (OSError, ValueError):
                rows[name] = {"kind": kind, "status": "unsafe_or_incomplete"}
    return rows


class RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(url, method, *, operation=None, data=None, headers=None):
    # Keep the grant on the original HTTPS host. Never emit the URL or a response body.
    origin = urllib.parse.urlsplit(url)
    if (origin.scheme != "https" or not re.fullmatch(r"[a-z0-9]{3,24}\.blob\.core\.windows\.net", origin.netloc)
            or not origin.query or origin.fragment):
        raise ValueError("Invalid private Azure Blob endpoint")
    if operation:
        url += "&" + urllib.parse.urlencode(operation)
    req = urllib.request.Request(url, method=method, data=data, headers={"x-ms-version": "2021-12-02", **(headers or {})})
    return urllib.request.build_opener(RefuseRedirect()).open(req, timeout=45)


def check_blob(url, size, sha, *, verify_bytes=False):
    with request(url, "GET" if verify_bytes else "HEAD") as blob:
        if int(blob.headers["Content-Length"]) != size or blob.headers["x-ms-meta-sha256"] != sha:
            raise ValueError("Blob does not match the expected identity")
        if verify_bytes and copy_digest(blob, size) != sha:
            raise ValueError("Blob content differs from its SHA-256")


def digest_header(data):
    return base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode("ascii")


def upload(directory, name, size, sha, url):
    try:
        check_blob(url, size, sha, verify_bytes=True)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        exc.close()
    else:
        return "reused"
    with source(directory, name) as (stream, actual_size):
        if actual_size != size:
            raise ValueError("Native artifact size changed")
        hash_during_upload = hashlib.sha256()
        blocks = []
        nonce = uuid.uuid4().hex
        block_size = max(CHUNK, (size + 49_999) // 50_000)
        left = size
        while left:
            block = stream.read(min(left, block_size))
            if not block:
                raise ValueError("Native artifact shrank")
            left -= len(block)
            hash_during_upload.update(block)
            block_id = base64.b64encode(f"{nonce}-{len(blocks):05d}".encode("ascii")).decode("ascii")
            with request(url, "PUT", operation={"comp": "block", "blockid": block_id}, data=block,
                         headers={"Content-MD5": digest_header(block)}):
                blocks.append(block_id)
        if stream.read(1) or hash_during_upload.hexdigest() != sha:
            raise ValueError("Native artifact changed between inventory and upload")
    metadata = {"If-None-Match": "*", "x-ms-meta-sha256": sha}
    try:
        if blocks:
            body = ('<?xml version="1.0" encoding="utf-8"?><BlockList>'
                    + "".join(f"<Uncommitted>{block}</Uncommitted>" for block in blocks) + "</BlockList>").encode("ascii")
            with request(url, "PUT", operation={"comp": "blocklist"}, data=body,
                         headers={"Content-Type": "application/xml", "Content-MD5": digest_header(body), **metadata}):
                pass
        else:
            with request(url, "PUT", data=b"", headers={"x-ms-blob-type": "BlockBlob", **metadata}):
                pass
    except urllib.error.HTTPError as exc:
        if exc.code not in (409, 412):
            raise
        exc.close()
        check_blob(url, size, sha, verify_bytes=True)
        return "reused"
    check_blob(url, size, sha)
    return "archived"


def recover(directory, name, size, sha, url):
    with parent(directory, name, create=True) as (descriptor, leaf):
        temporary = ".opencad-artifact-" + uuid.uuid4().hex
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(temporary, flags, 0o600, dir_fd=descriptor), "wb") as dest:
            try:
                with request(url, "GET") as blob:
                    if int(blob.headers["Content-Length"]) != size or blob.headers["x-ms-meta-sha256"] != sha:
                        raise ValueError("Blob does not match the expected identity")
                    if copy_digest(blob, size, dest) != sha:
                        raise ValueError("Restored blob content differs from its SHA-256")
                dest.flush()
                os.link(temporary, leaf, src_dir_fd=descriptor, dst_dir_fd=descriptor, follow_symlinks=False)
            finally:
                os.unlink(temporary, dir_fd=descriptor)
    return "restored"


def handle(config):
    directory = config["directory"]
    operation = config["operation"]
    if operation == "collect":
        return {"files": collect(directory, config["receipts"], config["native"])}
    action = {"archive": upload, "restore": recover}[operation]
    name, size, sha = (config[k] for k in ("name", "bytes", "sha256"))
    try:
        return {"status": action(directory, name, size, sha, config["url"]), "bytes": size, "sha256": sha}
    except urllib.error.HTTPError as exc:
        return {"status": "failed", "reason": f"Azure Blob request returned HTTP {exc.code}"}
    except urllib.error.URLError:
        return {"status": "failed", "reason": "Azure Blob connection failed"}
    except (OSError, KeyError, ValueError):
        return {"status": "failed", "reason": "Artifact data, identity or destination did not validate"}


if __name__ == "__main__":
    output = json.dumps(handle(json.load(sys.stdin)), separators=(",", ":")).encode("ascii")
    if len(output) > WIRE_LIMIT:
        raise SystemExit(2)
    sys.stdout.buffer.write(output)
