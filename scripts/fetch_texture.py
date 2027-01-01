#!/usr/bin/env python3
"""Download NASA Blue Marble once and scale it to the configured size. Does nothing if the file exists."""
from __future__ import annotations

import os
import sys
import tempfile
import urllib.request
from pathlib import Path

from PIL import Image

BASE = "https://assets.science.nasa.gov/content/dam/science/esd/eo/images/bmng/bmng-topography-bathymetry/"
CANDIDATES = [
    "december/world.topo.bathy.200412.3x21600x10800.jpg",
    "july/world.topo.bathy.200407.3x21600x10800.jpg",
    "december/world.topo.bathy.200412.3x5400x2700.jpg",
]
SIZES = {"8k": (8192, 4096), "16k": (16384, 8192)}
MAX_BYTES = 200_000_000
Image.MAX_IMAGE_PIXELS = 21600 * 10800 + 1


def download(url: str, target: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (texture download)"})
    with urllib.request.urlopen(request, timeout=60) as response, target.open("wb") as out:
        size = 0
        while chunk := response.read(1 << 20):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError("file is unexpectedly large")
            out.write(chunk)


def main() -> int:
    res = (os.environ.get("TEXTURE_RES") or "8k").lower()
    assets = Path(os.environ.get("ASSETS_DIR") or "/assets")
    target = assets / f"earth_{res}.jpg"
    if target.exists():
        return 0
    assets.mkdir(parents=True, exist_ok=True)
    for name in CANDIDATES:
        print(f"Downloading {BASE}{name}", flush=True)
        try:
            # Same directory as the target, so the final rename is atomic.
            with tempfile.TemporaryDirectory(dir=assets, prefix=".download-") as tmp:
                source, scaled = Path(tmp) / "source.jpg", Path(tmp) / "scaled.jpg"
                download(BASE + name, source)
                with Image.open(source, formats=["JPEG"]) as image:
                    if image.width != 2 * image.height:
                        raise ValueError(f"unexpected size {image.size}")
                    image.convert("RGB").resize(SIZES[res], Image.Resampling.LANCZOS).save(scaled, quality=93)
                scaled.replace(target)
        except (OSError, ValueError) as exc:
            print(f"Failed: {exc}", file=sys.stderr, flush=True)
            continue
        print(f"Saved {target}", flush=True)
        return 0
    print(f"No texture source worked. Place the file manually at {target}.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
