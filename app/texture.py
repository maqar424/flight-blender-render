"""Cut the earth texture for one job out of the original NASA files.

The full mosaic has 86400x43200 pixels and would take 20 GB of video memory. So the globe is divided into 15 degree
tiles, and every tile the camera gets to see is stored just as fine as the picture needs it, at best as an exact copy
of the source pixels. Tiles are written uncompressed, nothing is lost to a second JPEG compression.
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from render.camera import FOV, job_views, project

from .config import Settings
from .prep import to_unit

COLS, ROWS = 24, 12
TILE_DEG = 15
GUTTER = 16        # pixels shared with the neighbours, so that filtering shows no seams
MAX_LEVEL = 4      # coarsest tile: 1/16 of the source resolution
HEADROOM = 2.0     # texture pixels per video pixel; more is not visible
ZOOM_OUT_DETAIL = 0.75  # the zoom to the whole globe needs less, otherwise it takes memory away from the flight
SCREEN_MARGIN = 1.06
MEMORY_PER_PIXEL = 4 * 4 / 3  # RGBA plus mipmaps
Box = tuple[int, int, int, int]  # left, top, right, bottom in source pixels
Image.MAX_IMAGE_PIXELS = 21600 * 21600 + 1


@dataclass(frozen=True)
class Tile:
    row: int
    col: int
    level_x: int  # source pixels are averaged in blocks of 2**level
    level_y: int

    def size(self, side: int) -> tuple[int, int]:
        """Width and height without gutter; `side` is the size of a tile in the source."""
        return side >> self.level_x, side >> self.level_y

    def memory_mb(self, side: int) -> float:
        width, height = self.size(side)
        return (width + 2 * GUTTER) * (height + 2 * GUTTER) * MEMORY_PER_PIXEL / 1e6


def visible_detail(job: dict) -> np.ndarray:
    """Finest detail the video shows per tile (rows from the north), in video pixels per radian of ground.

    0 means that the tile is never in the picture.
    """
    width, height = job["width"], job["height"]
    aspect = width / height
    focal = max(width, height) / (2 * np.tan(FOV / 2))
    lat, lon = np.meshgrid(np.arange(90, -91, -1), np.arange(-180, 180), indexing="ij")
    ground = to_unit(lat, lon).reshape(-1, 3)
    views = job_views(job)
    detail = np.zeros(len(ground))
    for i in np.unique(np.linspace(0, len(views) - 1, 150).round().astype(int)):
        view = views[i]
        offset = ground - view.position
        depth = offset @ view.forward
        seen = ((ground @ view.position > 0.99) & (depth > 0)
                & (np.nan_to_num(np.abs(project(view, ground, aspect)), nan=9).max(axis=1) < SCREEN_MARGIN))
        scale = focal * np.linalg.norm(offset[seen], axis=1) / depth[seen] ** 2
        if i >= len(views) - job["outro_frames"]:
            scale = scale * ZOOM_OUT_DETAIL
        detail[seen] = np.maximum(detail[seen], scale)
    detail = detail.reshape(lat.shape)
    detail = np.concatenate([detail, detail[:, :1]], axis=1)
    return np.array([[detail[r * TILE_DEG:(r + 1) * TILE_DEG + 1, c * TILE_DEG:(c + 1) * TILE_DEG + 1].max()
                      for c in range(COLS)] for r in range(ROWS)])


def plan_tiles(detail: np.ndarray, side: int, budget_mb: float) -> tuple[list[Tile], float]:
    """Tiles with the lowest resolution that still offers `headroom` texture pixels per video pixel."""
    density = side / np.radians(TILE_DEG)  # source pixels per radian, north to south

    def level(available: float, needed: float) -> int:
        return int(np.clip(np.floor(np.log2(available / needed)), 0, MAX_LEVEL))

    headroom = HEADROOM
    while True:
        tiles = []
        for row, col in zip(*np.nonzero(detail)):
            needed = detail[row, col] * headroom
            # Meridians converge, so there are more source pixels per km from west to east.
            latitude = np.radians(min(abs(90 - row * TILE_DEG), abs(90 - (row + 1) * TILE_DEG)))
            tiles.append(Tile(int(row), int(col), level(density / np.cos(latitude), needed), level(density, needed)))
        if sum(tile.memory_mb(side) for tile in tiles) <= budget_mb or headroom < 0.05:
            return tiles, headroom
        headroom *= 0.9


class Mosaic:
    """The eight source files as one picture. Columns A-D from west to east, rows 1-2 from north to south."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        with Image.open(folder / "A1.jpg") as image:
            self.side = image.width
        self.files: dict[tuple[int, int], Image.Image] = {}

    def _decode(self, key: tuple[int, int]) -> Image.Image:
        image = Image.open(self.folder / f"{'ABCD'[key[0]]}{key[1] + 1}.jpg")
        image.load()
        return image if image.mode == "RGB" else image.convert("RGB")

    def _parts(self, box: Box):
        """Split a box that may cross file borders and the date line: (file, box in that file, position in the box)."""
        x0, y0, x1, y1 = box
        for col in range(x0 // self.side, (x1 - 1) // self.side + 1):
            for row in range(max(0, y0 // self.side), min(1, (y1 - 1) // self.side) + 1):
                left, top = col * self.side, row * self.side
                part = (max(x0, left), max(y0, top), min(x1, left + self.side), min(y1, top + self.side))
                yield ((col % 4, row), (part[0] - left, part[1] - top, part[2] - left, part[3] - top),
                       (part[0] - x0, part[1] - y0))

    def load(self, boxes: list[Box]) -> None:
        """Keep exactly the files that the boxes need in memory: 1.9 GB each, at most four for one tile column."""
        needed = {key for box in boxes for key, _, _ in self._parts(box)}
        self.files = {key: image for key, image in self.files.items() if key in needed}
        missing = sorted(needed - self.files.keys())
        with ThreadPoolExecutor(4) as pool:
            self.files.update(zip(missing, pool.map(self._decode, missing)))

    def read(self, box: Box) -> Image.Image:
        height = box[3] - box[1]
        out = Image.new("RGB", (box[2] - box[0], height))
        for key, part, position in self._parts(box):
            out.paste(self.files[key].crop(part), position)
        # Beyond the poles there is nothing: repeat the last row.
        above, below = max(0, -box[1]), max(0, box[3] - 2 * self.side)
        if above or below:
            pixels = np.array(out)
            pixels[:above] = pixels[above]
            pixels[height - below:] = pixels[height - below - 1]
            out = Image.fromarray(pixels)
        return out


def cut(mosaic: Mosaic, tile: Tile, target: Path) -> None:
    side = mosaic.side * 4 // COLS
    box = _box(tile, side)
    image = mosaic.read(box)
    if tile.level_x or tile.level_y:
        width, height = tile.size(side)
        image = image.resize((width + 2 * GUTTER, height + 2 * GUTTER), Image.Resampling.LANCZOS)
    image.save(target, compression=None)


def _box(tile: Tile, side: int) -> Box:
    gutter_x, gutter_y = GUTTER << tile.level_x, GUTTER << tile.level_y
    return (tile.col * side - gutter_x, tile.row * side - gutter_y,
            (tile.col + 1) * side + gutter_x, (tile.row + 1) * side + gutter_y)


def build(job_file: Path, source: Path, budget_mb: float) -> str:
    """Write the tiles next to job.json, add them to it and return a line for the log."""
    job = json.loads(job_file.read_text())
    detail = visible_detail(job)
    mosaic = Mosaic(source)
    side = mosaic.side * 4 // COLS
    tiles, headroom = plan_tiles(detail, side, budget_mb)
    folder = job_file.parent / "earth"
    folder.mkdir(exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        for col in sorted({tile.col for tile in tiles}):
            column = [tile for tile in tiles if tile.col == col]
            mosaic.load([_box(tile, side) for tile in column])
            list(pool.map(lambda tile: cut(mosaic, tile, folder / f"{tile.row}_{tile.col}.tif"), column))
    job["earth"] = {
        "cols": COLS, "rows": ROWS, "gutter": GUTTER, "base": str(source / "base.png"),
        "tiles": [{"row": t.row, "col": t.col, "size": t.size(side), "file": str(folder / f"{t.row}_{t.col}.tif")}
                  for t in tiles],
    }
    job_file.write_text(json.dumps(job))
    exact = sum(tile.level_y == 0 for tile in tiles)
    return (f"EARTH {len(tiles)} tiles, {exact} of them at source resolution, "
            f"{sum(tile.memory_mb(side) for tile in tiles):.0f} MB, headroom {headroom:.2f}")


if __name__ == "__main__":
    settings = Settings()
    print(build(Path(sys.argv[1]), settings.earth_path, settings.earth_vram_mb))
