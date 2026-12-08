"""Static design-review site built from results/<backend>/<design>/ (gates, handoff STEP/STL/GLB, viewers)."""

import shutil
from importlib.resources import files
from pathlib import Path

from opencad.workspace import guard_path

VIEWER_RUNTIME = "model-viewer.min.js"
MODEL_VIEWER_CDN = f"https://ajax.googleapis.com/ajax/libs/model-viewer/3.5.0/{VIEWER_RUNTIME}"


def install_viewer_runtime(directory: Path) -> str:
    """Copy the bundled viewer next to a standalone handoff page."""
    asset = files("opencad.site").joinpath("static", VIEWER_RUNTIME)
    target = guard_path(directory / VIEWER_RUNTIME)
    with asset.open("rb") as source, target.open("wb") as destination:
        shutil.copyfileobj(source, destination)
    return VIEWER_RUNTIME
