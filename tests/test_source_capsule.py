import hashlib
import json
import os
import subprocess
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from opencad import source_capsule


def create_tree(root, contents):
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    for name, data in contents.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
    return root


def test_capsule_keeps_dirty_source_and_skips_native_outputs_and_symlinks(tmp_path):
    root = create_tree(tmp_path / "repo", {
        "pyproject.toml": "[project]\nname='fixture'\n", ".gitignore": "src/ignored.py\n",
        "src/opencad/change.py": "old value\n", "src/opencad/untracked.py": "new untracked source\n",
        "src/ignored.py": "ignored\n", "src/build/generated.py": "compiled support\n",
        "docker/cfd-worker/Dockerfile": "test recipe\n", "opengrid/crates/example/src/lib.rs": "rust source\n",
        "opengrid/Cargo.lock": "lockfile\n", "opengrid/target/compiled.rs": "not source\n",
        "opengrid/cases/example/assembly.toml": "case settings\n", "opengrid/cases/example/shape.json": "recorded geometry\n",
        "opengrid/crates/example/tests/fixtures/whole-field.json": "bulk fixture\n",
        "designs/example/assembly.yaml": "design settings\n", "designs/example/sources/blade.step": "geometry\n",
        "results/_spikes/old/run.py": "disposable recipe\n", "src/opencad/output.json.gz": "compressed output\n",
    })
    subprocess.run(["git", "-C", str(root), "add", "src/opencad/change.py"], check=True)
    (root / "src/opencad/change.py").write_text("dirty working source\n")
    (root / "src/opencad/link.py").symlink_to(root / "src/opencad/change.py")
    store = tmp_path / "capsules"
    receipt = source_capsule.capsule(root, store)
    assert not receipt["reused"]
    path = Path(receipt["archive"])
    assert path.name == receipt["revision_sha256"] + ".tar.gz"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == receipt["archive_sha256"]
    with tarfile.open(path) as archive:
        with archive.extractfile(source_capsule.MANIFEST_NAME) as file:
            manifest = file.read()
        assert hashlib.sha256(manifest).hexdigest() == receipt["revision_sha256"]
        expected = {".gitignore", "designs/example/assembly.yaml", "docker/cfd-worker/Dockerfile", "opengrid/Cargo.lock",
                    "opengrid/cases/example/assembly.toml", "opengrid/crates/example/src/lib.rs", "pyproject.toml",
                    "src/opencad/change.py", "src/opencad/untracked.py"}
        assert {record["path"] for record in json.loads(manifest)["files"]} == expected
        assert set(archive.getnames()) == expected | {source_capsule.MANIFEST_NAME}
        with archive.extractfile("src/opencad/change.py") as file:
            assert file.read() == b"dirty working source\n"
    os.utime(root / "src/opencad/change.py", (100, 100))
    (root / "results/_spikes/old/run.py").write_text("more unrelated scratch\n")
    assert source_capsule.capsule(root, store) == {**receipt, "reused": True}
    assert list(store.glob("*.tar.gz")) == [path]


def test_capsule_is_byte_identical_across_independent_trees_and_concurrent_calls(tmp_path):
    data = {"src/opencad/script.sh": "echo hello\n", "pyproject.toml": "[project]\nname='fixture'\n"}
    first = create_tree(tmp_path / "first", data)
    second = create_tree(tmp_path / "second", data)
    (first / "src/opencad/script.sh").chmod(0o700)
    (second / "src/opencad/script.sh").chmod(0o755)
    store = tmp_path / "shared"
    with ThreadPoolExecutor(max_workers=2) as executor:
        receipts = list(executor.map(lambda root: source_capsule.capsule(root, store), (first, second)))
    assert sorted(result["reused"] for result in receipts) == [False, True]
    assert len(list(store.glob("*.tar.gz"))) == 1
    independent = source_capsule.capsule(second, tmp_path / "independent")
    assert Path(independent["archive"]).read_bytes() == Path(receipts[0]["archive"]).read_bytes()

    (second / "src/opencad/script.sh").chmod(0o644)
    new = source_capsule.capsule(second, store)
    assert not new["reused"] and new["revision_sha256"] != independent["revision_sha256"]


def test_capsule_refuses_corrupt_existing_bytes_instead_of_overwriting(tmp_path):
    root = create_tree(tmp_path / "repo", {"src/opencad/example.py": "is_source = True\n"})
    store = tmp_path / "capsules"
    path = Path(source_capsule.capsule(root, store)["archive"])
    damaged = path.read_bytes()[:-1]
    path.write_bytes(damaged)
    with pytest.raises(EOFError):
        source_capsule.capsule(root, store)
    assert path.read_bytes() == damaged and list(store.glob("*.tar.gz")) == [path]
