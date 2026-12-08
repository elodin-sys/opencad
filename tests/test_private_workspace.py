"""Workspace selection is process-scoped, including paths resolved by a child or a resumed order."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from opencad import workspace


def git(directory, *args):
    return subprocess.check_output(["git", "-C", str(directory), *args], text=True).strip()


@pytest.fixture
def repository(tmp_path, monkeypatch):
    code = workspace.CODE_ROOT
    root = tmp_path / "opencad"
    root.mkdir()
    git(root, "init", "-q")
    # Borrow an existing commit for the test gitlink without a remote, a new commit or a checkout of project files.
    git(root, "clone", "--quiet", "--no-checkout", "--shared", str(code), "ocad")
    private = root / "ocad"
    git(root, "update-index", "--add", "--cacheinfo", f"160000,{git(private, 'rev-parse', 'HEAD')},ocad")
    shutil.copytree(code / "designs" / "_template", root / "designs" / "_template")
    monkeypatch.delenv("OPENCAD_WORKSPACE", raising=False)
    monkeypatch.setattr(workspace, "CODE_ROOT", root)
    return root


def cli(root, *args, inherited=False):
    # The interpreter and installed code are shared by both checkouts. Each CLI invocation selects its own data trees.
    script = ("import sys; from pathlib import Path; from opencad import workspace; "
              "workspace.CODE_ROOT = Path(sys.argv.pop(1)); from opencad.cli import main; raise SystemExit(main())")
    env = os.environ.copy()
    if inherited:
        env["OPENCAD_WORKSPACE"] = "ocad"
    return subprocess.run([sys.executable, "-c", script, str(root), *map(str, args)], env=env, capture_output=True, text=True)


def test_root_lookup_and_foreground_logs(repository):
    private = repository / "ocad"
    assert cli(repository, "workspace").stdout.strip() == str(repository)
    assert cli(repository, "workspace", "--private").stdout.strip() == str(private)
    assert not (private / "results").exists()
    path = private / "results" / "_logs" / "example.log"
    assert cli(repository, "--private", "workspace", "--log", path.name).stdout.strip() == str(path)
    assert path.parent.is_dir() and not path.exists()
    path.symlink_to(repository / "public.log")
    assert cli(repository, "workspace", "--private", "--log", path.name).returncode == 2
    assert cli(repository, "workspace", "--private", "--log", "../oops").returncode == 2


def test_submodule_must_be_initialized_and_registered_before_writing(repository):
    private = repository / "ocad"
    (private / ".git").rename(repository / "old-child-git")
    result = cli(repository, "stage-bundle", "example", "--private")
    assert result.returncode == 2 and "initialized ocad submodule" in result.stderr
    assert not (private / "designs").exists()
    assert not (repository / "designs" / ".staging-example").exists()
    (repository / "old-child-git").rename(private / ".git")
    git(repository, "update-index", "--force-remove", "--", "ocad")
    assert cli(repository, "workspace", "--private").returncode == 2


def test_both_namespaces_stage_same_name_and_nested_members_resolve_independently(repository):
    private = repository / "ocad"
    for root, args in ((repository, []), (private, ["--private"])):
        p = cli(repository, "stage-bundle", "demo", *args)
        assert p.returncode == 0, p.stderr
        assert Path(p.stdout.strip()) == root / "designs" / ".staging-demo"
        assert (root / "designs" / ".staging-demo" / "contract.yaml").exists()
    assembly = private / "designs" / "set"
    assembly.mkdir()
    (assembly / "assembly.yaml").write_text("parts:\n  - design: set-leaf\n")
    result = cli(repository, "next", "ocad/designs/set/parts/leaf", "--private")
    assert result.returncode == 0, result.stderr
    assert cli(repository, "next", "designs/set/parts/leaf", inherited=True).returncode == 0
    assert cli(repository, "next", "ocad/designs/set/parts/leaf").returncode == 2
    assert cli(repository, "next", "designs/set/parts/leaf").returncode == 2


def test_explicit_path_cannot_switch_workspaces_and_public_cannot_ingest_private(repository):
    private = repository / "ocad"
    (private / "designs").mkdir()
    private_input = private / "drawing.md"
    private_input.write_text("synthetic")
    alias = repository / "drawing.md"
    alias.symlink_to(private_input)
    p = cli(repository, "assembly", "stage", "demo", "--intent", "sample", "--source", alias)
    assert p.returncode == 2 and "private" in p.stderr
    assert not (repository / "designs" / ".staging-demo").exists()
    result = cli(repository, "assembly", "drive", private / "designs" / "missing")
    assert result.returncode == 2 and not (repository / "results").exists()
    result = cli(repository, "publish", repository / "designs" / "_template", "--private", "--name", "demo")
    assert result.returncode == 2 and not (private / "designs" / "demo").exists()
    (private / "designs" / ".staging-demo").symlink_to(repository / "designs", target_is_directory=True)
    assert cli(repository, "stage-bundle", "demo", "--private").returncode == 2


def test_flag_stops_at_engine_separator_and_private_cannot_promote(repository, monkeypatch):
    assert workspace.bootstrap(["engine", "--", "run", "--private"]) == ["engine", "--", "run", "--private"]
    assert not workspace.private()
    assert cli(repository, "telemetry", "promote", "--tag", "demo", "--private").returncode == 2
    assert not (repository / "ocad" / "results").exists()
    monkeypatch.setenv("OPENCAD_WORKSPACE", "ocad")
    from opencad.assembly.parts import lane_argv

    assert "--private" in lane_argv("leaf", "cadquery")
