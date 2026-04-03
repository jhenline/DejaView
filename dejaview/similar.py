from __future__ import annotations

from pathlib import Path
from typing import Callable

import imagehash
from PIL import Image

from dejaview.scanner import register_heif_opener

register_heif_opener()


class UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))
        self.rank = [0] * n

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1


def _phash_for_path(path: Path) -> imagehash.ImageHash | None:
    try:
        with Image.open(path) as img:
            img.load()
            return imagehash.phash(img)
    except OSError:
        return None


def find_similar_groups(
    paths: list[Path],
    max_hamming: int = 8,
    progress: Callable[[int, int], None] | None = None,
) -> list[list[Path]]:
    """
    Cluster images by perceptual hash (pHash). Two images are linked if Hamming
    distance <= max_hamming. Transitive closure forms each group.
    """
    hashes: list[imagehash.ImageHash | None] = []
    n = len(paths)
    for i, p in enumerate(paths):
        if progress:
            progress(i, n)
        hashes.append(_phash_for_path(p))
    if progress:
        progress(n, n)

    valid_indices = [i for i, h in enumerate(hashes) if h is not None]
    if len(valid_indices) < 2:
        return []

    uf = UnionFind(len(valid_indices))
    # Map position in valid_indices -> uf index is same
    for a in range(len(valid_indices)):
        ha = hashes[valid_indices[a]]
        assert ha is not None
        for b in range(a + 1, len(valid_indices)):
            hb = hashes[valid_indices[b]]
            assert hb is not None
            if ha - hb <= max_hamming:
                uf.union(a, b)

    comp: dict[int, list[Path]] = {}
    for idx, vi in enumerate(valid_indices):
        root = uf.find(idx)
        comp.setdefault(root, []).append(paths[vi])

    return [sorted(g) for g in comp.values() if len(g) > 1]
