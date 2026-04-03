from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

from dejaview.exact import _sha256_file, find_exact_byte_duplicates, find_exact_pixel_duplicates
from dejaview.scanner import iter_image_paths
from dejaview.similar import find_similar_groups


class DuplicateKind(str, Enum):
    EXACT_BYTES = "exact_bytes"
    EXACT_PIXELS = "exact_pixels"
    SIMILAR = "similar"


@dataclass(frozen=True)
class DuplicateGroup:
    kind: DuplicateKind
    paths: tuple[Path, ...]


def collect_duplicate_groups(
    root: Path,
    max_hamming: int = 8,
    progress: Callable[[str, int, int], None] | None = None,
) -> list[DuplicateGroup]:
    """
    Walk root, find byte / pixel / similar groups. Pixel groups identical to a
    byte group (same path set) are omitted. Similar groups where all files share
    one byte hash are omitted.
    """
    paths = sorted(iter_image_paths(root), key=lambda p: str(p))
    if not paths:
        return []

    def p(label: str, cur: int, total: int) -> None:
        if progress:
            progress(label, cur, total)

    p("Hashing files (exact bytes)", 0, 1)
    byte_groups = find_exact_byte_duplicates(
        paths, progress=lambda c, t: p("Hashing files (exact bytes)", c, t)
    )
    byte_sets = {frozenset(g) for g in byte_groups}

    p("Comparing pixels", 0, 1)
    pixel_groups = find_exact_pixel_duplicates(
        paths, progress=lambda c, t: p("Comparing pixels", c, t)
    )
    pixel_groups = [g for g in pixel_groups if frozenset(g) not in byte_sets]

    p("Perceptual hash (similar)", 0, 1)
    similar_groups = find_similar_groups(
        paths,
        max_hamming=max_hamming,
        progress=lambda c, t: p("Perceptual hash (similar)", c, t),
    )

    def all_same_byte_hash(group: list[Path]) -> bool:
        hashes: list[str] = []
        for x in group:
            try:
                hashes.append(_sha256_file(x))
            except OSError:
                return False
        return len(set(hashes)) == 1

    similar_groups = [g for g in similar_groups if not all_same_byte_hash(g)]

    out: list[DuplicateGroup] = []
    for g in byte_groups:
        out.append(DuplicateGroup(DuplicateKind.EXACT_BYTES, tuple(g)))
    for g in pixel_groups:
        out.append(DuplicateGroup(DuplicateKind.EXACT_PIXELS, tuple(g)))
    for g in similar_groups:
        out.append(DuplicateGroup(DuplicateKind.SIMILAR, tuple(g)))
    return out
