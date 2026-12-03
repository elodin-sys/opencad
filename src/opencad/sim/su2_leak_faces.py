"""Pair whole stationary-hub faces where the leak strip meets a periodic boundary."""
import numpy as np


def _edge(a: int, b: int) -> tuple[int, int]:
    return (int(a), int(b)) if a < b else (int(b), int(a))


def _hub_edges(still: np.ndarray, patch: np.ndarray) -> dict[tuple[int, int], int]:
    """Index actual edges shared by a stationary-hub and a cyclic quadrilateral."""
    on_hub = np.isin(patch, np.unique(still))
    at, corner = np.nonzero(on_hub & np.roll(on_hub, -1, axis=1))
    boundary = {_edge(patch[i, j], patch[i, (j + 1) % 4]) for i, j in zip(at, corner)}
    on_patch = np.isin(still, np.unique(patch))
    at, corner = np.nonzero(on_patch & np.roll(on_patch, -1, axis=1))
    faces = {}
    for i, j in zip(at, corner):
        edge = _edge(still[i, j], still[i, (j + 1) % 4])
        if edge in boundary:
            if edge in faces:
                raise ValueError("two stationary hub faces share one cyclic boundary edge")
            faces[edge] = int(i)
    return faces


def periodic_hub_face_pairs(
    still: np.ndarray, images: dict[int, int], first: np.ndarray, second: np.ndarray,
) -> np.ndarray:
    """Return pairs of stationary-hub face indices incident to corresponding seam edges."""
    left = _hub_edges(still, first)
    right = _hub_edges(still, second)
    pairs = set()
    for (a, b), face in left.items():
        if a not in images or b not in images or images.get(images[a]) != a or images.get(images[b]) != b:
            raise ValueError("missing reciprocal periodic image at a stationary hub edge")
        opposite = _edge(images[a], images[b])
        if opposite not in right:
            raise ValueError("stationary hub edge has no unique opposing periodic face")
        pairs.add((face, right.pop(opposite)))
    if right:
        raise ValueError("unpaired stationary hub edge on the second cyclic patch")
    return np.array(sorted(pairs), dtype=np.intp).reshape(-1, 2)


def keep_paired_faces(eligible: np.ndarray, pairs: np.ndarray) -> None:
    """Only open a seam face when its neighbors across all paired edges can also open."""
    left, right = pairs.T
    differing = eligible[left] != eligible[right]
    while differing.any():
        eligible[pairs[differing].ravel()] = False
        differing = eligible[left] != eligible[right]
