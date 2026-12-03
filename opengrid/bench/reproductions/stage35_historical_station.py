"""Use the issued station reader for the two historical Stage 35 fine-grid release manifests."""
from contextlib import contextmanager, ExitStack
from functools import lru_cache
import hashlib
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import runpy
import subprocess
import sys
from types import FunctionType, SimpleNamespace


STATION = Path("opengrid/bench/reproductions/stage35_mature_interface/check.py")
STATION_SHA = "d273fab991b2786e0bf616700b08fb6a28d441f9f700fbfda54b8a49629370f5"
ISSUED = Path("candidate-failure-capture-v2/coordinator-20261130T2123Z/prepared")
ISSUE_SHA = "e1ac792ce38ac15bd7a199e6a12d77c37ff31cb1befa7286c19fd4857ca4ebab"
MANIFESTS = {
    "release.json": "4059f5868dd9271ac49d4b40222ceb654a4adcfcf8443c93b1ea3e8f9954070b",
    "rehearsal-release.json": "48c4fb360846ab568706f8c98720ecc52d834f75236ce61e0f41da31d6d980f6",
}
# The reader paths and digests are taken from the sealed #187 and #191 owner releases.
CONTRACTS = {
    "fine_contract": ("owner/fine_contract.py", "2acffaa0d9d3b51e92bce48c9973b4d91f2a59022ecf989b9ccbc21aab142fba"),
    "fixed_contract": ("fixed-cfl10/owner/fixed_contract.py", "354dc6ce0a3305a63a76fc326fe78e4437f1c892ab9d9d1307bb1d1ad86cba83"),
}
CHILD = Path("fixed-cfl10/owner/predecessor.py")
CHILD_SHA = "48e39de427fde6b685cd99ca7acdb386d6e0d645ae694f8d68966184cce3d680"


def _bytes(path, digest):
    if path != path.resolve() or not path.is_file():
        raise ValueError(f"Missing original Stage 35 source {path}")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Changed original Stage 35 source {path}")
    return data


def _rebind(function, **bindings):
    return FunctionType(function.__code__, {**function.__globals__, **bindings},
                        function.__name__, function.__defaults__, function.__closure__)


class _History:
    def __init__(self, repo, fine, undo):
        self.repo, self.fine, self.undo = repo, fine, undo
        self.active = True
        self.bound = set()

    def find_spec(self, fullname, path=None, target=None):
        if fullname not in CONTRACTS:
            return None
        source = self.fine / CONTRACTS[fullname][0]
        selected = importlib.machinery.PathFinder.find_spec(fullname, path)
        if selected and selected.origin == str(source):
            return importlib.util.spec_from_file_location(fullname, source, loader=self)
        return None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        name, digest = CONTRACTS[module.__name__]
        path = self.fine / name
        exec(compile(_bytes(path, digest), str(path), "exec"), module.__dict__)
        self.bind(module)

    def bind(self, module):
        name, digest = CONTRACTS[module.__name__]
        if module in self.bound or Path(getattr(module, "__file__", "") or "") != self.fine / name:
            return
        _bytes(self.fine / name, digest)
        if module.__name__ == "fine_contract":
            key, reader = "pinned_science", self.station_reader(module)
            # This historical reader caches the validation of both input manifests.
            self.undo.callback(module.source.cache_clear)
        else:
            key, reader = "predecessor", self.child_reader(module)
        self.undo.callback(setattr, module, key, getattr(module, key))
        setattr(module, key, reader)
        self.bound.add(module)

    def station_reader(self, module):
        original = module.pinned_science
        manifests = [json.loads(_bytes(self.fine/"comparator"/name, sha)) for name, sha in MANIFESTS.items()]

        def checked(path, digest):
            if path == self.repo / STATION and digest == STATION_SHA:
                folder = self.fine / ISSUED
                issue = json.loads(_bytes(folder/"issue.json", ISSUE_SHA))
                if issue["files"]["station.py"] != digest:
                    raise ValueError("Historical station reader differs from its issued payload")
                return module.checked(folder/"station.py", digest)
            return module.checked(path, digest)

        archived = _rebind(original, checked=checked)

        def read(manifest):
            return (archived if self.active and manifest in manifests else original)(manifest)
        return read

    def child_reader(self, module):
        original = module.predecessor
        child = self.fine / CHILD

        def run(command, **kwargs):
            if command != [sys.executable, "-IB", str(child)]:
                raise ValueError("Unexpected Stage 35 predecessor command")
            _bytes(child, CHILD_SHA)
            return subprocess.run([sys.executable, "-IB", __file__, str(self.repo), str(self.fine)], **kwargs)

        archived = lru_cache(maxsize=1)(_rebind(original.__wrapped__, subprocess=SimpleNamespace(run=run)))
        self.undo.callback(archived.cache_clear)

        def read():
            return archived() if self.active else original()
        return read


@contextmanager
def historical_station_view(repo_root, fine_root, modules=()):
    """Scope historical owners to their original receiver. Current station code remains independently loadable."""
    repo, fine = Path(repo_root).resolve(), Path(fine_root).resolve()
    for hook in sys.meta_path:
        if isinstance(hook, _History) and (hook.repo, hook.fine) == (repo, fine):
            for module in modules:
                hook.bind(module)
            yield
            return
    with ExitStack() as undo:
        view = _History(repo, fine, undo)
        sys.meta_path.insert(0, view)
        undo.callback(sys.meta_path.remove, view)
        undo.callback(setattr, view, "active", False)
        for name in CONTRACTS:
            if name in sys.modules:
                view.bind(sys.modules[name])
        for module in modules:
            view.bind(module)
        yield


if __name__ == "__main__":
    if len(sys.argv) != 3 or not (sys.flags.isolated and sys.dont_write_bytecode):
        raise SystemExit("Use python -IB with the repository and fine archive roots")
    repo, fine = (Path(a).resolve() for a in sys.argv[1:])
    child = fine / CHILD
    _bytes(child, CHILD_SHA)
    with historical_station_view(repo, fine):
        sys.argv = [str(child)]
        runpy.run_path(str(child), run_name="__main__")
