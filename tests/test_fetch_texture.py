"""The download itself needs the internet, so only what happens around it is checked."""
import importlib.util
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


@pytest.fixture
def script(tmp_path, monkeypatch):
    path = Path(__file__).parent.parent / "scripts" / "fetch_texture.py"
    spec = importlib.util.spec_from_file_location("fetch_texture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("ASSETS_DIR", str(tmp_path))
    return module


def test_website_and_renderer_download_only_once(script, tmp_path, monkeypatch):
    """They share the folder if they run on the same machine, and then they start at the same time."""
    downloads = []

    def stars(target: Path) -> None:
        downloads.append("stars")
        time.sleep(0.1)
        target.touch()

    def earth(target: Path) -> bool:
        downloads.append("earth")
        time.sleep(0.1)
        target.mkdir()
        (target / "base.png").touch()
        return True

    monkeypatch.setattr(script, "fetch_stars", stars)
    monkeypatch.setattr(script, "fetch_earth", earth)
    (tmp_path / ".download-interrupted" / "earth").mkdir(parents=True)
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda _: script.main(), range(2))) == [0, 0]
    assert downloads == ["stars", "earth"]
    assert sorted(path.name for path in tmp_path.iterdir()) == [".lock", "earth", "stars_16k.jpg"]


def test_missing_earth_is_an_error_but_missing_stars_are_not(script, tmp_path, monkeypatch):
    monkeypatch.setattr(script, "fetch_stars", lambda target: None)
    monkeypatch.setattr(script, "fetch_earth", lambda target: False)
    assert script.main() == 1
    (tmp_path / "earth").mkdir()
    (tmp_path / "earth" / "base.png").touch()
    assert script.main() == 0
