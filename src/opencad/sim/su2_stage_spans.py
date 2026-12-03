"""Count the automatic SU2 span sections on each row of an OpenCAD multizone mesh."""

import mmap
from pathlib import Path


def _header(stream, name):
    line = stream.readline()
    while line and (not line.strip() or line.lstrip().startswith(b"%")):
        line = stream.readline()
    key, sep, value = line.partition(b"=")
    if not sep or key.strip() != name:
        raise ValueError(f"expected {name.decode()} in the multizone SU2 mesh")
    return value.strip()


def automatic_stage_spans(mesh: Path, zones: list[dict[str, str]]) -> list[tuple[int, int]]:
    """Mirror ComputeNSpan on the global, unpartitioned mesh, using each periodic pair's first marker."""
    counts = []
    with mesh.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as stream:
        if int(_header(stream, b"NZONE")) != len(zones):
            raise ValueError("stage mesh and configured row count differ")
        for index, names in enumerate(zones, 1):
            if int(_header(stream, b"IZONE")) != index or int(_header(stream, b"NDIME")) != 3:
                raise ValueError(f"expected three-dimensional SU2 zone {index}")
            # OpenCAD's two ASCII writers put the marker blocks after the cells and coordinates.
            # Skip the volume without allocating it or parsing millions of point/cell records.
            start = stream.tell()
            boundary = stream.find(b"\nNMARK=", start)
            if boundary < 0 or stream.find(b"\nIZONE=", start, boundary) >= 0:
                raise ValueError(f"missing boundary markers for SU2 zone {index}")
            stream.seek(boundary + 1)
            nodes = {}
            wanted = {names[side] for side in ("periodic1", "inlet", "outlet")}
            for _ in range(int(_header(stream, b"NMARK"))):
                tag = _header(stream, b"MARKER_TAG").decode("ascii")
                size = int(_header(stream, b"MARKER_ELEMS"))
                if size < 0:
                    raise ValueError(f"negative face count for {tag}")
                if tag in wanted:
                    if tag in nodes:
                        raise ValueError(f"duplicate boundary marker {tag} in zone {index}")
                    ids = set()
                    for _ in range(size):
                        row = stream.readline().split()
                        if not row or (row[0], len(row)) not in ((b"5", 4), (b"9", 5)):
                            raise ValueError(f"invalid triangular or quadrilateral face on {tag}")
                        ids.update(map(int, row[1:]))
                    nodes[tag] = ids
                else:
                    for _ in range(size):
                        if not stream.readline():
                            raise ValueError(f"incomplete boundary marker {tag} in zone {index}")
            if nodes.keys() != wanted:
                raise ValueError(f"missing SU2 zone {index} markers {sorted(wanted - nodes.keys())}")
            periodic = nodes[names["periodic1"]]
            counts.append(
                (len(periodic.intersection(nodes[names["inlet"]])), len(periodic.intersection(nodes[names["outlet"]])))
            )
    return counts


def check_automatic_stage_spans(mesh: Path, zones: list[dict[str, str]]) -> list[tuple[int, int]]:
    counts = automatic_stage_spans(mesh, zones)
    for index, ((inflow, outflow), markers) in enumerate(zip(counts, zones, strict=True), 1):
        if inflow == 0 or inflow != outflow:
            raise ValueError(
                f"SU2 automatic span sections in row {index}: {markers['inlet']} has {inflow}, "
                f"{markers['outlet']} has {outflow}; both ends require the same positive count"
            )
    return counts
