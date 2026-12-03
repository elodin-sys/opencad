"""Read native OpenGrid SU2 rows and atomically write a verified sparse replacement."""

import os
import shutil
import tempfile
from itertools import islice
from pathlib import Path

import numpy as np


def _header(stream, name):
    line = stream.readline().strip()
    match = line.split(b"=", 1)
    if len(match) != 2 or match[0].strip() != name:
        raise ValueError(f"expected OpenGrid SU2 {name.decode()} header")
    return match[1].strip()


def _data(stream, n, width, dtype, *, tag=None, labels=False):
    if n <= 0:
        return np.empty((0, width), dtype=dtype), False
    data = np.empty((n, width), dtype=dtype)
    ids = None
    for start in range(0, n, 16384):
        size = min(16384, n - start)
        raw = b"".join(islice(stream, size))
        arr = np.fromstring(raw, sep=" ", dtype=dtype)
        has_ids = labels and arr.size == size * (width + (tag is not None) + 1)
        stride = width + int(tag is not None) + int(has_ids)
        if arr.size != size * stride or (ids is not None and has_ids != ids):
            raise ValueError("invalid OpenGrid SU2 data block")
        ids = has_ids
        arr = arr.reshape(size, stride)
        if tag is not None and not (arr[:, 0] == tag).all():
            raise ValueError("expected a purely hexahedral row with quadrilateral markers")
        if ids and not np.array_equal(arr[:, -1], np.arange(start, start + size)):
            raise ValueError("OpenGrid row labels are not in increasing order")
        data[start : start + size] = arr[:, int(tag is not None) : int(tag is not None) + width]
    return data, ids


def read(stream, requested, *, counts=None, geometry=True):
    """Check the selected row's layout and counts, optionally loading its geometry."""
    begin = stream.readline()
    multiple = begin.startswith(b"NZONE")
    if not multiple:
        stream.seek(0)
    count = int(begin.split(b"=")[1]) if multiple else 1
    if not 1 <= requested <= count:
        raise ValueError("SU2 zone is out of range")

    expected = {} if counts is None else {b"NELEM": counts["cells"], b"NPOIN": counts["points"]}

    def block(name, width, dtype, tag, labels):
        header = stream.tell()
        n = int(_header(stream, name))
        if n < 0:
            raise ValueError("negative OpenGrid SU2 section size")
        if chosen and name in expected and n != expected[name]:
            raise ValueError("mesh and row manifest counts differ")
        start = stream.tell()
        if chosen and geometry:
            array, has_ids = _data(stream, n, width, dtype, tag=tag, labels=labels)
            return array, (header, start, stream.tell(), has_ids)
        if n and next(islice(stream, n - 1, n), None) is None:
            raise ValueError("truncated SU2 data section")
        return None, None

    for i in range(1, requested + 1):
        chosen = i == requested
        if multiple and int(_header(stream, b"IZONE")) != i:
            raise ValueError("SU2 zones are out of order")
        if int(_header(stream, b"NDIME")) != 3:
            raise ValueError("expected a three-dimensional SU2 mesh")
        cells, ce = block(b"NELEM", 8, np.int64, 12, True)
        points, pe = block(b"NPOIN", 3, float, None, True)
        nmark = int(_header(stream, b"NMARK"))
        if nmark < 0:
            raise ValueError("negative OpenGrid SU2 marker count")
        tags, sections = {}, {}
        for _ in range(nmark):
            name = _header(stream, b"MARKER_TAG").decode()
            if name in tags:
                raise ValueError("duplicate SU2 marker")
            tags[name], sections[name] = block(b"MARKER_ELEMS", 4, np.int64, 9, False)
    if geometry:
        return points, cells, tags, ce, pe, sections


def _copy(source, dest, end):
    remain = end - source.tell()
    if remain < 0:
        raise ValueError("source blocks are out of order")
    while remain:
        block = source.read(min(1024 * 1024, remain))
        if not block:
            raise ValueError("truncated SU2 input")
        dest.write(block)
        remain -= len(block)


def _emit(source, dest, ce, pe, sections, cell_count, point_count, marker_rows, removed, new, added, edits):
    source.seek(0)

    def row(tag, values, suffix=None):
        tokens = [str(v) for v in values]
        if tag is not None:
            tokens.insert(0, str(tag))
        if suffix is not None:
            tokens.append(str(suffix))
        dest.write((" ".join(tokens) + "\n").encode())

    _copy(source, dest, ce[0])
    dest.write(f"NELEM= {cell_count + len(new) - len(removed)}\n".encode())
    source.seek(ce[1])
    # Reuse removed element IDs; every unaffected native cell retains its exact original row.
    replacement = dict(zip(removed, new))
    for i, line in enumerate(islice(source, cell_count)):
        if i in replacement:
            row(12, replacement[i], i if ce[3] else None)
        else:
            dest.write(line)
    for i, q in enumerate(new[len(removed) :], cell_count):
        row(12, q, i if ce[3] else None)
    _copy(source, dest, pe[0])
    dest.write(f"NPOIN= {point_count + len(added)}\n".encode())
    source.seek(pe[1])
    _copy(source, dest, pe[2])
    for i, xyz in enumerate(added, point_count):
        row(None, xyz, i if pe[3] else None)
    for name, (header, start, end, _) in sections.items():
        if name not in edits:
            continue
        drops, children = edits[name]
        _copy(source, dest, header)
        dest.write(f"MARKER_ELEMS= {len(marker_rows[name]) - len(drops) + len(children)}\n".encode())
        source.seek(start)
        for i, line in enumerate(islice(source, len(marker_rows[name]))):
            if i not in drops:
                dest.write(line)
        for q in children:
            row(9, q)
    shutil.copyfileobj(source, dest, 1024 * 1024)


def write(stream, dest, *args):
    with tempfile.NamedTemporaryFile(dir=dest.parent, prefix="." + dest.name + ".", delete=False) as tmp:
        name = Path(tmp.name)
        try:
            _emit(stream, tmp, *args)
            tmp.flush()
            # An existing result is never replaced, even when a concurrent caller wins the race.
            os.link(name, dest)
        finally:
            name.unlink(missing_ok=True)
