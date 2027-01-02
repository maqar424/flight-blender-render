import io
import json
from base64 import b64decode

import numpy as np
import pytest
from fastapi import Request
from PIL import Image

from app import background
from app.config import Settings
from app.jobs import PREVIEW_SIDE, JobManager
from render.planes import PLANES, build_with_lights


def opened(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def test_fleet_fits_into_the_buffers():
    fleet = json.loads(background.planes())
    assert len(fleet) == 5 and sum(len(plane["colors"]) for plane in fleet) == 15
    for plane in fleet:
        positions = np.frombuffer(b64decode(plane["positions"]), "<i2").reshape(-1, 3)
        liveries = [np.frombuffer(b64decode(colors), "u1").reshape(-1, 3) for colors in plane["colors"]]
        triangles = np.frombuffer(b64decode(plane["triangles"]), "<u2").reshape(-1, 3)
        assert {len(colors) for colors in liveries} == {len(positions)} == {triangles.max() + 1}
        assert len(positions) < 1 << 16
        assert np.ptp(positions[:, :2].astype(int), axis=0).max() == pytest.approx(2 * 32767 / 1.1, abs=2)
        assert all(np.ptp(colors) > 100 for colors in liveries)
        assert not np.array_equal(liveries[0], liveries[1]) and not np.array_equal(liveries[1], liveries[2])
        left, right, tail, top, bottom = plane["lights"]
        low, high = positions.min(axis=0) * 1.1 / 32767, positions.max(axis=0) * 1.1 / 32767
        assert left[0] == -right[0] and left[1:] == right[1:]
        assert 0.85 * low[0] > left[0] > 1.01 * low[0]  # at the left tip, near the winglet
        exhausts = np.array(plane["exhausts"])
        assert len(exhausts) in (1, 2) and (np.diff(exhausts[:, 0]) > 0).all()  # from the inside to the outside
        assert (exhausts[:, 0] > 0).all() and (exhausts[:, 0] < right[0]).all() and (exhausts[:, 1] > low[1]).all()
        assert tail[0] == 0 and tail[1] < 0.8 * low[1] and top[2] > 0 > bottom[2]
    assert dict(zip(PLANES, (plane["flashes"] for plane in fleet))) == {
        "a320": 2, "a340-600": 2, "b747-8": 1, "global-7500": 1, "citation": 1}


@pytest.mark.parametrize("model", PLANES)
def test_liveries_share_the_shape(model):
    first, *others = (build_with_lights(model, livery, background.DETAIL) for livery in PLANES[model].liveries)
    for other in others:
        for index in (0, 1, 3, 4):  # all but the colours
            np.testing.assert_array_equal(first[index], other[index])


def test_textures(tmp_path):
    with pytest.raises(FileNotFoundError):  # must work later, when the download is done
        background.earth(tmp_path / "base.png")
    Image.new("RGB", (540, 270), (10, 60, 120)).save(tmp_path / "base.png")
    earth = opened(background.earth(tmp_path / "base.png"))
    assert earth.size == background.EARTH_SIZE and np.allclose(earth.getpixel((9, 9)), (10, 60, 120), atol=3)
    Image.new("RGB", (1600, 800), (60, 60, 60)).save(tmp_path / "stars.jpg")
    sky = opened(background.sky(tmp_path / "stars.jpg", background.SKY_TILES - 1))
    assert sky.size == (202, 144) and sky.getpixel((9, 9))[0] > 60  # brighter than the map


def test_sky_has_no_beginning():
    strip = np.random.default_rng(1).integers(0, 255, (4, 80, 3))
    tiles = background.split_ring(strip)
    np.testing.assert_array_equal(np.concatenate([tile[:, 1:-1] for tile in tiles], axis=1), strip)
    for tile, following in zip(tiles, tiles[1:] + tiles[:1]):  # also from the last one to the first one
        np.testing.assert_array_equal(tile[:, -2:], following[:, :2])


def test_aircraft_differ_in_size():
    size = {model: plane["size"] for model, plane in zip(PLANES, json.loads(background.planes()))}
    assert size["b747-8"] == pytest.approx(1, abs=0.02) and size["a340-600"] == pytest.approx(1, abs=0.02)
    assert 0.3 < size["citation"] < 0.45 < size["global-7500"] < size["a320"] < 0.7


def test_live_picture(tmp_path):
    manager = JobManager(Settings(data_dir=tmp_path))
    frames = manager.folder("a") / "frames"
    frames.mkdir(parents=True)
    assert manager.live_picture("a") is None
    for number, color in ((1, "red"), (2, "blue")):
        Image.new("RGB", (1080, 1920), color).save(frames / f"{number:04d}.png")
    manager.frames["a"] = 2
    picture = opened(manager.live_picture("a"))
    assert picture.format == "JPEG" and picture.size == (540, PREVIEW_SIDE)
    assert picture.getpixel((5, 5))[2] > 200
    manager._clean(manager.folder("a"))
    assert manager.live_picture("a") is None and not frames.exists()


def test_browser_asks_for_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.main import revalidated

    def ask(data: bytes, known: str = ""):
        headers = [(b"if-none-match", known.encode())] if known else []
        return revalidated(Request({"type": "http", "headers": headers}), data, "application/json")

    first = ask(b"old")
    assert first.status_code == 200 and first.headers["cache-control"] == "no-cache"
    assert ask(b"old", first.headers["etag"]).status_code == 304
    update = ask(b"new", first.headers["etag"])
    assert update.status_code == 200 and update.body == b"new"
