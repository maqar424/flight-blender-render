"""Material for the animated background of the web page: small NASA textures and coarse aircraft models.

Everything is made on the first request and stays in memory, so there are no extra files to keep up to date.
"""
from __future__ import annotations

import io
import json
from base64 import b64encode
from functools import lru_cache
from pathlib import Path
from threading import Lock

import numpy as np
from PIL import Image

from render.planes import PLANES, build_with_lights

from . import texture  # noqa: F401  raises the pixel limit of Pillow for the NASA files

EARTH_SIZE = (4096, 2048)
SKY_ROWS = (0.31, 0.49)  # part of the star map from top to bottom, all the way around
SKY_TILES = 8  # graphics cards do not take the whole strip in one piece
STAR_GAMMA, STAR_GAIN = 1.5, 25.0  # as in render/scene.py
AIRBUS = {"a320", "a340-600"}
SIZE_EXP = 0.65  # 1 = true proportions, but then the Citation is hard to recognize; 0 = all the same
DETAIL = 0.12  # they are only about 30 pixels long


_lock = Lock()


def _encode(linear: np.ndarray) -> np.ndarray:
    """sRGB from 0 to 255."""
    return np.round(255 * np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055))


def _jpeg(image: Image.Image, quality: int) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality, progressive=True)
    return out.getvalue()


@lru_cache(maxsize=1)
def earth(base: Path) -> bytes:
    with Image.open(base) as image:
        return _jpeg(image.convert("RGB").resize(EARTH_SIZE, Image.Resampling.LANCZOS), 88)


def split_ring(strip: np.ndarray) -> list[np.ndarray]:
    """Cut a picture that goes all the way around into tiles, each with one more column of its neighbours."""
    ring = np.concatenate([strip[:, -1:], strip, strip[:, :1]], axis=1)
    width = strip.shape[1] // SKY_TILES
    return [ring[:, i * width:(i + 1) * width + 2] for i in range(SKY_TILES)]


@lru_cache(maxsize=1)
def _sky(path: Path) -> list[bytes]:
    levels = np.arange(256) / 255
    linear = np.where(levels <= 0.04045, levels / 12.92, ((levels + 0.055) / 1.055) ** 2.4)
    table = _encode(np.clip(linear ** STAR_GAMMA * STAR_GAIN, 0, 1)).astype(int).tolist()
    with Image.open(path) as image:
        top, bottom = (round(image.height * part) for part in SKY_ROWS)
        strip = image.convert("RGB").crop((0, top, image.width, bottom)).point(table * 3)
    return [_jpeg(Image.fromarray(tile), 82) for tile in split_ring(np.asarray(strip))]


def sky(path: Path, tile: int) -> bytes:
    with _lock:  # the browser asks for all tiles at once
        return _sky(path)[tile]


@lru_cache(maxsize=1)
def planes() -> bytes:
    """JSON with one entry per model, which flies once in each of its liveries.

    Little-endian buffers for WebGL: int16 positions, uint16 triangles and for each livery uint8 sRGB colours.

    Also the size relative to the largest one, the places of the lights and of the exhausts on the right, and how often
    the strobes flash in a row, which is twice at Airbus.
    """
    metres = {model: max(plane.length, 2 * max(section[0] for part in plane.surfaces for section in part.sections))
              for model, plane in PLANES.items()}
    largest = max(metres.values())

    def pack(values: np.ndarray, kind: str) -> str:
        return b64encode(values.astype(kind).tobytes()).decode()

    fleet = []
    for model, plane in PLANES.items():
        painted = [build_with_lights(model, livery, DETAIL) for livery in plane.liveries]
        vertices, quads, _, lights, exhausts = painted[0]  # the liveries differ only in the colours
        fleet.append({"positions": pack(vertices * 32767 / 1.1, "<i2"),
                      "colors": [pack(_encode(colors), "u1") for _, _, colors, *_ in painted],
                      "triangles": pack(quads[:, [0, 1, 2, 0, 2, 3]], "<u2"),
                      "size": round((metres[model] / largest) ** SIZE_EXP, 3), "lights": lights.round(4).tolist(),
                      "exhausts": exhausts.round(4).tolist(),
                      "flashes": 2 if model in AIRBUS else 1})
    return json.dumps(fleet).encode()
