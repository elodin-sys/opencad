from itertools import pairwise
from pathlib import Path

import pytest

from opencad.sim.su2 import zone_markers
from opencad.sim.su2_stage_spans import automatic_stage_spans, check_automatic_stage_spans


def station_mesh(path: Path, sides):
    # Each station contains ordered radial points on each of its two periodic edges.
    zones = [zone_markers(i + 1, len(sides)) for i in range(len(sides))]
    lines = [f"NZONE= {len(sides)}"]
    for i, ((inlet, outlet), z) in enumerate(zip(sides, zones, strict=True), 1):
        points = []
        groups = {}
        end_ids = []
        for j, (n, tag) in enumerate(zip((inlet, outlet), ("inlet", "outlet"), strict=True)):
            edge = []
            for k in range(n):
                edge.append(len(points))
                points.extend([f"{j} 0 {k}", f"{j} 1 {k}"])
            end_ids.append(edge)
            groups[z[tag]] = [[a, a + 1, b + 1, b] for a, b in pairwise(edge)]
        # Connect the primary seams with triangles, including the extra end vertex for a changed span.
        a, b = end_ids
        last = min(len(a), len(b)) - 1
        faces = [[a[k], b[k], b[k + 1], a[k + 1]] for k in range(last)]
        faces.extend([[a[last], b[k], b[k + 1]] for k in range(last, len(b) - 1)])
        faces.extend([[a[k], b[last], a[k + 1]] for k in range(last, len(a) - 1)])
        groups[z["periodic1"]] = faces
        groups[z["periodic2"]] = [[v + 1 for v in f] for f in faces]
        lines.extend([f"IZONE= {i}", "NDIME= 3", "NELEM= 0", f"NPOIN= {len(points)}", *points, f"NMARK= {len(groups)}"])
        for name, faces in groups.items():
            lines += [f"MARKER_TAG= {name}", f"MARKER_ELEMS= {len(faces)}"]
            lines.extend(f"{9 if len(f) == 4 else 5} " + " ".join(map(str, f)) for f in faces)
    path.write_text("\n".join(lines) + "\n")
    return zones


def test_native_constraint_is_within_each_row(tmp_path):
    mesh = tmp_path / "mesh.su2"
    zones = station_mesh(mesh, [(4, 4), (3, 3), (5, 5)])
    mesh.write_text(mesh.read_text().replace("IZONE= 2", "\n% next blade row\nIZONE= 2"))
    assert check_automatic_stage_spans(mesh, zones) == [(4, 4), (3, 3), (5, 5)]
    zones = station_mesh(mesh, [(4, 4), (5, 3)])
    assert automatic_stage_spans(mesh, zones) == [(4, 4), (5, 3)]
    with pytest.raises(ValueError, match="row 2: mixin2 has 5, outlet has 3"):
        check_automatic_stage_spans(mesh, zones)


def test_missing_boundary_cannot_borrow_from_next_zone(tmp_path):
    mesh = tmp_path / "mesh.su2"
    zones = station_mesh(mesh, [(3, 3), (3, 3)])
    mesh.write_text(mesh.read_text().replace("NMARK=", "% absent=", 1))
    with pytest.raises(ValueError, match="missing boundary markers for SU2 zone 1"):
        check_automatic_stage_spans(mesh, zones)
