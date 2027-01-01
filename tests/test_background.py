import io
from base64 import b64decode

import numpy as np
import pytest
from PIL import Image

from app import background
from app.config import Settings
from app.jobs import PREVIEW_SIDE, JobManager


def opened(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def test_fleet_fits_into_the_buffers():
    fleet = background.planes()
    assert len(fleet) == 5
    for plane in fleet:
        positions = np.frombuffer(b64decode(plane["positions"]), "<i2").reshape(-1, 3)
        colors = np.frombuffer(b64decode(plane["colors"]), "u1").reshape(-1, 3)
        triangles = np.frombuffer(b64decode(plane["triangles"]), "<u2").reshape(-1, 3)
        assert len(positions) == len(colors) == triangles.max() + 1 < 1 << 16
        assert np.ptp(positions[:, :2].astype(int), axis=0).max() == pytest.approx(2 * 32767 / 1.1, abs=2)
        assert np.ptp(colors) > 100


def test_textures(tmp_path):
    with pytest.raises(FileNotFoundError):  # must work later, when the download is done
        background.earth(tmp_path / "base.png")
    Image.new("RGB", (540, 270), (10, 60, 120)).save(tmp_path / "base.png")
    earth = opened(background.earth(tmp_path / "base.png"))
    assert earth.size == background.EARTH_SIZE and np.allclose(earth.getpixel((9, 9)), (10, 60, 120), atol=3)
    Image.new("RGB", (1600, 800), (60, 60, 60)).save(tmp_path / "stars.jpg")
    stars = opened(background.stars(tmp_path / "stars.jpg"))
    assert stars.size == (256, 144) and stars.getpixel((9, 9))[0] > 60  # 16:9 and brighter than the map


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
