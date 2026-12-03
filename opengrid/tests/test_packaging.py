import os
from pathlib import Path
import shutil
import subprocess

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

import pytest


ROOT = Path(__file__).parents[1]


def test_maturin_is_pinned() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert project["build-system"]["requires"] == ["maturin==1.12.6"]


def test_internal_crates_are_not_publishable_and_tests_do_not_load_extension_module() -> None:
    manifests = sorted((ROOT / "crates").glob("*/Cargo.toml"))
    assert len(manifests) == 7
    for path in manifests:
        manifest = tomllib.loads(path.read_text())
        assert manifest["package"]["publish"] is False, path

    bindings = tomllib.loads((ROOT / "crates/opengrid-py/Cargo.toml").read_text())
    assert bindings["features"]["publish"] == [
        "pyo3/extension-module",
        "pyo3/abi3-py310",
    ]
    assert "default" not in bindings["features"]

    justfile = (ROOT / "Justfile").read_text()
    test_recipe = justfile.split("\nnative:", maxsplit=1)[0]
    assert "cargo test --workspace" in test_recipe
    assert "--all-features" not in test_recipe
    assert "--features publish" not in test_recipe


def test_every_dependency_is_justified_once_in_the_workspace() -> None:
    """NFR-11: each workspace dependency has a one-line comment directly above it, and the crates
    take every external dependency from the workspace (one place to read the justifications)."""
    lines = (ROOT / "Cargo.toml").read_text().split("[workspace.dependencies]\n", 1)[1]
    lines = lines.split("\n[", 1)[0].splitlines()
    names = []
    for previous, line in zip(["", *lines], lines):
        if line and not line.startswith("#"):
            names.append(line.split(" = ", 1)[0])
            assert previous.startswith("# "), f"unjustified dependency: {line}"
    assert sorted(names) == sorted(tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]["dependencies"])
    for path in sorted((ROOT / "crates").glob("*/Cargo.toml")):
        manifest = tomllib.loads(path.read_text())
        for table in ("dependencies", "dev-dependencies"):
            for name, spec in manifest.get(table, {}).items():
                assert isinstance(spec, dict) and (spec.get("workspace") or "path" in spec), (path, name)


def test_rustfmt_uses_the_workspace_edition() -> None:
    rustfmt = tomllib.loads((ROOT / "rustfmt.toml").read_text())
    assert rustfmt == {"edition": "2024"}


def test_install_recipes_use_the_named_environment_as_a_single_path(tmp_path: Path) -> None:
    just = shutil.which("just")
    if just is None:
        pytest.skip("Just is needed to exercise the release recipes")
    shutil.copy(ROOT / "Justfile", tmp_path / "Justfile")
    (tmp_path / "Cargo.toml").write_text('version = "0.1.0"\n')
    venv = tmp_path / "lab's build $HOME"
    tools = venv / "bin"
    tools.mkdir(parents=True)
    # Exercise both ordinary recipes without compiling Rust or installing into a real environment.
    maturin = tools / "maturin"
    maturin.write_text(
        '#!/bin/sh\nset -eu\n'
        'case "$1" in\n'
        '  --version) echo "maturin 1.12.6";;\n'
        '  develop) test "$VIRTUAL_ENV" = "$OPENGRID_VENV"; echo developed;;\n'
        '  build) test "$PYO3_PYTHON" = "$OPENGRID_VENV/bin/python"; '
        'test -f opengrid-0.1.0.data/scripts/opengrid; echo packaged;;\n'
        '  *) exit 1;;\nesac\n'
    )
    maturin.chmod(0o755)
    cargo = tools / "cargo"
    cargo.write_text(
        '#!/bin/sh\nset -eu\nmkdir -p "$CARGO_TARGET_DIR/release"\n'
        'touch "$CARGO_TARGET_DIR/release/opengrid"\n'
    )
    cargo.chmod(0o755)
    env = dict(
        os.environ,
        OPENGRID_VENV=str(venv),
        CARGO_TARGET_DIR=str(tmp_path / "target"),
        PATH=str(tools) + os.pathsep + os.environ["PATH"],
    )
    for recipe, expected in [("develop", "developed"), ("wheel", "packaged")]:
        result = subprocess.run(
            [just, recipe], cwd=tmp_path, env=env, check=True, capture_output=True, text=True
        )
        assert result.stdout.strip() == expected
    assert not (tmp_path / "opengrid-0.1.0.data").exists()
