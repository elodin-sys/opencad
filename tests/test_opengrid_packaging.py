"""OpenCAD owns its editable source pin while OpenGrid incubates here."""
import tomllib
from pathlib import Path


def test_opengrid_is_the_editable_workspace_dependency() -> None:
    repository = Path(__file__).resolve().parents[1]
    parent = tomllib.loads((repository / "pyproject.toml").read_text())
    assert "opengrid" in parent["project"]["dependencies"]
    assert parent["tool"]["uv"]["sources"]["opengrid"] == {
        "path": "opengrid",
        "editable": True,
    }
    assert "maturin==1.12.6" in parent["tool"]["uv"]["dev-dependencies"]
