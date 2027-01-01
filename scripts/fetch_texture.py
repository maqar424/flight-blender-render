#!/usr/bin/env python3
"""Download the NASA textures once: Blue Marble for the earth and the Deep Star Map for the sky.

Existing files are kept. Exit code 1 if the earth texture is missing; the stars are optional.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

EARTH = "https://assets.science.nasa.gov/content/dam/science/esd/eo/images/bmng/bmng-topography-bathymetry/"
STARS = "https://svs.gsfc.nasa.gov/vis/a000000/a004800/a004851/starmap_2020_16k.exr"
SINGLE = [
    "december/world.topo.bathy.200412.3x21600x10800.jpg",
    "july/world.topo.bathy.200407.3x21600x10800.jpg",
    "december/world.topo.bathy.200412.3x5400x2700.jpg",
]
# 86400x43200 in total: columns A-D from west to east, rows 1-2 from north to south
TILED = [
    "december/world.topo.bathy.200412.3x21600x21600.{}.jpg",
    "july/world.topo.bathy.200407.3x21600x21600.{}.jpg",
]
SIZES = {"8k": (8192, 4096), "16k": (16384, 8192), "32k": (32768, 16384)}
MAX_BYTES = 600_000_000
Image.MAX_IMAGE_PIXELS = 21600 * 21600 + 1


def download(url: str, target: Path) -> Path:
    print(f"Downloading {url}", flush=True)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (texture download)"})
    with urllib.request.urlopen(request, timeout=60) as response, target.open("wb") as out:
        size = 0
        while chunk := response.read(1 << 20):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError("file is unexpectedly large")
            out.write(chunk)
    return target


def load(path: Path, ratio: int, size: tuple[int, int]) -> Image.Image:
    with Image.open(path, formats=["JPEG"]) as image:
        if image.width != ratio * image.height:
            raise ValueError(f"unexpected size {image.size}")
        return image.convert("RGB").resize(size, Image.Resampling.LANCZOS)


def earth_single(name: str, size: tuple[int, int], tmp: Path) -> Image.Image:
    return load(download(EARTH + name, tmp / "earth.jpg"), 2, size)


def earth_tiled(name: str, size: tuple[int, int], tmp: Path) -> Image.Image:
    side = size[1] // 2
    tiles = [(column, row) for row in range(2) for column in range(4)]

    def fetch(tile: tuple[int, int]) -> Path:
        label = "ABCD"[tile[0]] + str(tile[1] + 1)
        return download(EARTH + name.format(label), tmp / f"{label}.jpg")

    with ThreadPoolExecutor(4) as pool:
        files = list(pool.map(fetch, tiles))
    earth = Image.new("RGB", size)
    with ThreadPoolExecutor(2) as pool:  # a decoded tile takes 1.4 GB
        for (column, row), tile in zip(tiles, pool.map(lambda file: load(file, 1, (side, side)), files)):
            earth.paste(tile, (column * side, row * side))
    return earth


def fetch_earth(res: str, target: Path) -> bool:
    build, names = (earth_tiled, TILED) if res == "32k" else (earth_single, SINGLE)
    for name in names:
        try:
            # Same directory as the target, so the final rename is atomic.
            with tempfile.TemporaryDirectory(dir=target.parent, prefix=".download-") as tmp:
                scaled = Path(tmp) / "scaled.jpg"
                build(name, SIZES[res], Path(tmp)).save(scaled, quality=93)
                scaled.replace(target)
        except (OSError, ValueError) as exc:
            print(f"Failed: {exc}", file=sys.stderr, flush=True)
            continue
        print(f"Saved {target}", flush=True)
        return True
    print(f"No earth texture source worked. Place the file manually at {target}.", file=sys.stderr)
    return False


def fetch_stars(target: Path) -> None:
    ffmpeg = os.environ.get("FFMPEG_BIN") or "ffmpeg"
    try:
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".download-") as tmp:
            source, scaled = download(STARS, Path(tmp) / "stars.exr"), Path(tmp) / "scaled.jpg"
            # 8 bit instead of half float saves half of the video memory.
            subprocess.run([ffmpeg, "-v", "error", "-apply_trc", "iec61966_2_1", "-i", str(source),
                            "-q:v", "2", "-pix_fmt", "yuvj444p", str(scaled)], check=True, stdin=subprocess.DEVNULL)
            scaled.replace(target)
        print(f"Saved {target}", flush=True)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Star map not available, the sky stays black: {exc}", file=sys.stderr, flush=True)


def main() -> int:
    res = (os.environ.get("TEXTURE_RES") or "32k").lower()
    assets = Path(os.environ.get("ASSETS_DIR") or "/assets")
    assets.mkdir(parents=True, exist_ok=True)
    earth, stars = assets / f"earth_{res}.jpg", assets / "stars_16k.jpg"
    if not stars.exists():
        fetch_stars(stars)
    return 0 if earth.exists() or fetch_earth(res, earth) else 1


if __name__ == "__main__":
    sys.exit(main())
