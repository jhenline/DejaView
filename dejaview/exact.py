from __future__ import annotations

import hashlib
from collections import defaultdict
from pathlib import Path
from typing import Callable

from PIL import Image

from dejaview.scanner import register_heif_opener

register_heif_opener()


def _sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _pixel_fingerprint(path: Path) -> tuple[int, int, str, str] | None:
    """
    Returns (width, height, mode, sha256_of_pixels) or None if unreadable.
    Pixels are normalized to RGB bytes for comparison.
    """
    try:
        with Image.open(path) as img:
            img.load()
            w, h = img.size
            mode = img.mode
            rgb = img.convert("RGB")
            data = rgb.tobytes()
            ph = hashlib.sha256(data).hexdigest()
            return (w, h, mode, ph)
    except OSError:
        return None


def find_exact_byte_duplicates(
    paths: list[Path],
    progress: Callable[[int, int], None] | None = None,
) -> list[list[Path]]:
    """Groups of paths that share the same SHA-256 of raw file bytes."""
    buckets: dict[str, list[Path]] = defaultdict(list)
    n = len(paths)
    for i, p in enumerate(paths):
        if progress:
            progress(i, n)
        try:
            buckets[_sha256_file(p)].append(p)
        except OSError:
            continue
    if progress:
        progress(n, n)
    return [sorted(g) for g in buckets.values() if len(g) > 1]


def find_exact_pixel_duplicates(
    paths: list[Path],
    progress: Callable[[int, int], None] | None = None,
) -> list[list[Path]]:
    """
    Groups with identical decoded dimensions and identical RGB pixel data.
    Different file bytes (e.g. PNG vs JPEG) can still match here.
    """
    key_to_paths: dict[tuple[int, int, str, str], list[Path]] = defaultdict(list)
    n = len(paths)
    for i, p in enumerate(paths):
        if progress:
            progress(i, n)
        fp = _pixel_fingerprint(p)
        if fp is None:
            continue
        key_to_paths[fp].append(p)
    if progress:
        progress(n, n)
    return [sorted(g) for g in key_to_paths.values() if len(g) > 1]
