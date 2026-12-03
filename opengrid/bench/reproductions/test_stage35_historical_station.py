"""Small archive-backed and unrelated-module controls for the Stage 35 administrative read view."""
import hashlib
import importlib
import json
from pathlib import Path
import sys
from types import ModuleType

import pytest

import stage35_historical_station as history


def write(root, name, data):
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    contents = data if isinstance(data, bytes) else json.dumps(data).encode()
    p.write_bytes(contents)
    return hashlib.sha256(contents).hexdigest()


@pytest.mark.parametrize("already_loaded", [True, False])
def test_two_historical_manifests_with_live_policy(tmp_path, monkeypatch, already_loaded):
    repo = tmp_path/"repo"
    fine = repo/"archive"
    archive = fine/history.ISSUED
    original = write(archive,"station.py",b"old issued receiver\n")
    live = write(repo,history.STATION,b"current station rule\n")
    issue = write(archive,"issue.json",{"files":{"station.py":original}})
    manifests = {}
    for name in ("release.json","rehearsal-release.json"):
        keep = name+".cfg"
        h = write(fine/"comparator",keep,name.encode())
        records = {str(repo/history.STATION):original, str(fine/"comparator"/keep):h}
        manifests[name] = write(fine/"comparator",name,records)
    source = b'''from pathlib import Path
from hashlib import sha256
from functools import lru_cache
def checked(path, digest):
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("wrong input")
    return path
def pinned_science(manifest):
    return [checked(Path(p), h) for p, h in manifest.items()]
source = lru_cache()(lambda: None)
'''
    pin = write(fine,"owner/fine_contract.py",source)
    monkeypatch.setattr(history,"CONTRACTS",{"fine_contract":("owner/fine_contract.py",pin)})
    monkeypatch.setattr(history,"STATION_SHA",original)
    monkeypatch.setattr(history,"MANIFESTS",manifests)
    monkeypatch.setattr(history,"ISSUE_SHA",issue)
    monkeypatch.syspath_prepend(str(fine/"owner"))
    monkeypatch.delitem(sys.modules,"fine_contract",raising=False)
    if already_loaded:
        module = importlib.import_module("fine_contract")
    try:
        with history.historical_station_view(repo,fine):
            module = importlib.import_module("fine_contract")
            outer = module.pinned_science
            with history.historical_station_view(repo,fine):
                assert outer is module.pinned_science
                for file in manifests:
                    manifest = json.loads((fine/"comparator"/file).read_bytes())
                    assert module.pinned_science(manifest)[0] == archive/"station.py"
                assert module.checked(repo/history.STATION,live) == repo/history.STATION
                with pytest.raises(ValueError):
                    module.pinned_science({str(repo/history.STATION):original})
                write(archive,"station.py",b"tampered")
                with pytest.raises(ValueError):
                    module.pinned_science(manifest)
            assert module.pinned_science is outer
        with pytest.raises(ValueError):
            module.pinned_science(manifest)
        with pytest.raises(ValueError):
            outer(manifest)
        assert (repo/history.STATION).read_bytes() == b"current station rule\n"
    finally:
        sys.modules.pop("fine_contract",None)


def test_unrelated_import_is_preserved(tmp_path, monkeypatch):
    other = ModuleType("fixed_contract")
    other.__file__ = str(tmp_path/"another/fixed_contract.py")
    monkeypatch.setitem(sys.modules,other.__name__,other)
    old_hooks = list(sys.meta_path)
    with history.historical_station_view(tmp_path,tmp_path/"archive"):
        assert sys.modules[other.__name__] is other
        assert not hasattr(other,"predecessor")
    assert sys.meta_path == old_hooks
