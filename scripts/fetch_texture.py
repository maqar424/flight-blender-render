#!/usr/bin/env python3
"""Download the NASA textures once: Blue Marble for the earth and the Deep Star Map for the sky.

The eight earth files are kept exactly as NASA publishes them (86400x43200 pixels in total, 500 m per pixel);
worker/texture.py cuts the parts a video needs out of them. Existing files are kept. Exit code 1 if the earth is
missing; the stars are optional.
"""
from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

EARTH = "https://assets.science.nasa.gov/content/dam/science/esd/eo/images/bmng/bmng-topography-bathymetry/"
MONTHS = ["december/world.topo.bathy.200412.3x21600x21600.{}.jpg", "july/world.topo.bathy.200407.3x21600x21600.{}.jpg"]
STARS = "https://svs.gsfc.nasa.gov/vis/a000000/a004800/a004851/starmap_2020_16k.exr"
# Columns A-D from west to east, rows 1-2 from north to south
NAMES = [column + row for row in "12" for column in "ABCD"]
SIDE = 21600
BASE_SIDE = 1350  # per file, for the parts of the globe that are never in the picture
MAX_BYTES = 600_000_000
Image.MAX_IMAGE_PIXELS = SIDE * SIDE + 1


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


def load_small(path: Path) -> Image.Image:
    """Reduced copy; decoding it also proves that the file is complete."""
    with Image.open(path, formats=["JPEG"]) as image:
        if image.size != (SIDE, SIDE):
            raise ValueError(f"unexpected size {image.size}")
        image.draft("RGB", (BASE_SIDE, BASE_SIDE))
        return image.convert("RGB").resize((BASE_SIDE, BASE_SIDE), Image.Resampling.LANCZOS)


def write_base(folder: Path) -> None:
    """Coarse picture of the whole earth out of the eight files."""
    base = Image.new("RGB", (4 * BASE_SIDE, 2 * BASE_SIDE))
    with ThreadPoolExecutor(4) as pool:
        for i, small in enumerate(pool.map(load_small, [folder / f"{name}.jpg" for name in NAMES])):
            base.paste(small, (i % 4 * BASE_SIDE, i // 4 * BASE_SIDE))
    base.save(folder / "base.tmp", format="PNG")
    (folder / "base.tmp").replace(folder / "base.png")


def fetch_earth(target: Path) -> bool:
    if target.is_dir() and any(target.iterdir()):  # files placed by hand
        try:
            write_base(target)
            return True
        except (OSError, ValueError) as exc:
            print(f"{target} needs the files {', '.join(f'{name}.jpg' for name in NAMES)}: {exc}", file=sys.stderr)
            return False
    for month in MONTHS:
        try:
            # Same directory as the target, so the final rename is atomic.
            with tempfile.TemporaryDirectory(dir=target.parent, prefix=".download-") as tmp:
                folder = Path(tmp) / "earth"
                folder.mkdir()
                with ThreadPoolExecutor(4) as pool:
                    list(pool.map(lambda n: download(EARTH + month.format(n), folder / f"{n}.jpg"), NAMES))
                write_base(folder)
                folder.replace(target)
        except (OSError, ValueError) as exc:
            print(f"Failed: {exc}", file=sys.stderr, flush=True)
            continue
        print(f"Saved {target}", flush=True)
        return True
    print("No earth texture source worked.", file=sys.stderr)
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
    assets = Path(os.environ.get("ASSETS_DIR") or "/assets")
    assets.mkdir(parents=True, exist_ok=True)
    earth, stars = assets / "earth", assets / "stars_16k.jpg"
    if (earth / "base.png").is_file() and stars.exists():
        return 0
    with (assets / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # website and renderer share the folder if they run on the same machine
        for leftover in assets.glob(".download-*"):  # the container was stopped in the middle of it
            shutil.rmtree(leftover, ignore_errors=True)
        if not stars.exists():
            fetch_stars(stars)
        return 0 if (earth / "base.png").is_file() or fetch_earth(earth) else 1


if __name__ == "__main__":
    sys.exit(main())
