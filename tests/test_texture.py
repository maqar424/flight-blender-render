import json

import numpy as np
import pytest
from PIL import Image

from app.config import Settings
from app.parse import Track
from app.prep import prepare, to_unit
from app.texture import COLS, GUTTER, HEADROOM, ROWS, TILE_DEG, Mosaic, Tile, build, cut, plan_tiles, visible_detail
from render.camera import camera_path, label_margin, project

SIDE = 96  # per file; a tile is 16 pixels wide
FULL = 3600  # pixels per tile in the real NASA files


@pytest.fixture(scope="module")
def world() -> np.ndarray:
    return np.random.default_rng(1).integers(0, 256, (2 * SIDE, 4 * SIDE, 3), np.uint8)


@pytest.fixture(scope="module")
def source(world, tmp_path_factory):
    folder = tmp_path_factory.mktemp("earth")
    for c, column in enumerate("ABCD"):
        for r in range(2):  # PNG content, so that the comparison is exact
            part = world[r * SIDE:(r + 1) * SIDE, c * SIDE:(c + 1) * SIDE]
            Image.fromarray(part).save(folder / f"{column}{r + 1}.jpg", format="PNG")
    return folder


def route(lat, lon, **kwargs) -> dict:
    n = len(lat)
    return prepare(Track(np.arange(n) * 600.0, np.array(lat, float), np.array(lon, float), np.full(n, 10_000.0)),
                   Settings(), **kwargs)


def detail_of(job: dict) -> np.ndarray:
    return visible_detail(np.array(job["points"]), np.array(job["progress"]), job["width"], job["height"])


SHORT = ([51.28, 50.7, 50.04], [6.77, 7.6, 8.56])
PACIFIC = ([35.5, 48, 50, 33.9], [139.8, 170, -150, -118.4])


def test_tiles_are_exact_copies_of_the_source(world, source, tmp_path):
    padded = np.pad(np.pad(world, ((0, 0), (GUTTER, GUTTER), (0, 0)), "wrap"), ((GUTTER, GUTTER), (0, 0), (0, 0)), "edge")
    mosaic = Mosaic(source)
    mosaic.load([(-GUTTER, -GUTTER, 4 * SIDE + GUTTER, 2 * SIDE + GUTTER)])
    for row in range(ROWS):
        for col in range(COLS):
            cut(mosaic, Tile(row, col, 0, 0), tmp_path / "tile.tif")
            expected = padded[row * 16:(row + 1) * 16 + 2 * GUTTER, col * 16:(col + 1) * 16 + 2 * GUTTER]
            np.testing.assert_array_equal(np.asarray(Image.open(tmp_path / "tile.tif")), expected)


def test_reduced_tile_keeps_gutter_and_brightness(source, world, tmp_path):
    mosaic = Mosaic(source)
    tile = Tile(5, 0, 2, 1)
    mosaic.load([(-GUTTER * 4, 0, 16 + GUTTER * 4, 2 * SIDE)])
    cut(mosaic, tile, tmp_path / "tile.tif")
    image = Image.open(tmp_path / "tile.tif")
    assert tile.size(16) == (4, 8) and image.size == (4 + 2 * GUTTER, 8 + 2 * GUTTER)
    assert np.asarray(image).mean() == pytest.approx(world.mean(), abs=3)


def test_short_flight_in_4k_uses_source_resolution():
    detail = detail_of(route(*SHORT, size=(3840, 2160)))
    tiles, headroom = plan_tiles(detail, FULL, 3500)
    assert headroom == HEADROOM
    assert all(tile.level_x == tile.level_y == 0 for tile in tiles)
    assert (int((90 - 50) // TILE_DEG), int((180 + 8) // TILE_DEG)) in {(tile.row, tile.col) for tile in tiles}


def test_detail_follows_the_video_size():
    small, large = (detail_of(route(*SHORT, size=size)) for size in ((1920, 1080), (3840, 2160)))
    np.testing.assert_allclose(large, 2 * small)


@pytest.mark.parametrize("points", [SHORT, PACIFIC, ([60, 85, 60], [10, 90, 170])])
def test_everything_in_the_picture_has_a_tile(points):
    job = route(*points)
    detail = detail_of(job)
    aspect = job["width"] / job["height"]
    lat, lon = np.meshgrid(np.arange(-89.9, 90, 0.7), np.arange(-180, 180, 0.7), indexing="ij")
    ground = to_unit(lat, lon).reshape(-1, 3)
    tile = (((90 - lat) // TILE_DEG).astype(int).ravel(), ((lon + 180) // TILE_DEG).astype(int).ravel())
    views = camera_path(np.array(job["points"]), np.array(job["progress"]), aspect, label_margin(aspect))
    for view in views[::7]:
        on_screen = np.nan_to_num(np.abs(project(view, ground, aspect)), nan=9).max(axis=1) <= 1
        seen = on_screen & (ground @ view.position > 1)
        assert seen.any() and np.all(detail[tile][seen] > 0)


@pytest.mark.parametrize("budget", [50, 500, 3500])
def test_budget_is_kept(budget):
    tiles, headroom = plan_tiles(detail_of(route(*PACIFIC, size=(3840, 2160))), FULL, budget)
    assert sum(tile.memory_mb(FULL) for tile in tiles) <= budget
    assert headroom <= HEADROOM


def test_build_adds_the_tiles_to_the_job(source, tmp_path):
    job = route(*SHORT)
    (tmp_path / "job.json").write_text(json.dumps(job))
    assert build(tmp_path / "job.json", source, 3500).startswith("EARTH ")
    earth = json.loads((tmp_path / "job.json").read_text())["earth"]
    assert earth["base"] == str(source / "base.png") and earth["tiles"]
    for tile in earth["tiles"]:
        assert Image.open(tile["file"]).size == tuple(side + 2 * GUTTER for side in tile["size"])
