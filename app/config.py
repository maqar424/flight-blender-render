"""Settings of the website from environment variables. Keep names and defaults in sync with .env.example.

The renderer has its own ones in worker/config.py and uses only FORMAT, env and Assets from here.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Of job.json and of the requests between website and renderer. Raise it with every incompatible change.
FORMAT = 1


def env(name: str, default: str, cast=str):
    def read():
        raw = os.environ.get(name, "").strip() or default
        try:
            return cast(raw)
        except ValueError as exc:
            raise ValueError(f"Invalid value for {name}: {raw!r}") from exc
    return field(default_factory=read)


MIN_SIDE, MAX_SIDE = 320, 4096
MAX_PIXELS = 4096 * 2160  # H.264 level 5.1, the limit of most hardware decoders
MAX_ASPECT = 4
MAX_FPS = 120


def check_size(width: int, height: int) -> None:
    """Raise ValueError with a message for the user if the video size is not supported."""
    if not all(MIN_SIDE <= side <= MAX_SIDE for side in (width, height)):
        raise ValueError(f"Breite und Höhe müssen zwischen {MIN_SIDE} und {MAX_SIDE} Pixeln liegen.")
    if width % 2 or height % 2:
        raise ValueError("Breite und Höhe müssen gerade Zahlen sein.")
    if width * height > MAX_PIXELS:
        raise ValueError("Die Auflösung ist zu groß, möglich ist höchstens 4K (z. B. 3840 × 2160 oder 2160 × 3840).")
    if max(width, height) > MAX_ASPECT * min(width, height):
        raise ValueError(f"Das Seitenverhältnis darf höchstens {MAX_ASPECT}:1 sein.")


def check_fps(fps: int) -> None:
    if not 1 <= fps <= MAX_FPS:
        raise ValueError(f"Die Bildrate muss zwischen 1 und {MAX_FPS} liegen.")


@dataclass(frozen=True)
class Assets:
    """The NASA files. Website and renderer have their own copies."""
    assets_dir: Path = env("ASSETS_DIR", "/assets", Path)

    @property
    def earth_path(self) -> Path:
        """Folder with the original NASA files; base.png is written last."""
        return self.assets_dir / "earth"

    @property
    def stars_path(self) -> Path:
        return self.assets_dir / "stars_16k.jpg"


@dataclass(frozen=True)
class Settings(Assets):
    data_dir: Path = env("DATA_DIR", "/data", Path)
    max_upload_mb: int = env("MAX_UPLOAD_MB", "20", int)
    worker_token: str = env("WORKER_TOKEN", "")

    width: int = env("WIDTH", "1920", int)
    height: int = env("HEIGHT", "1080", int)
    fps: int = env("FPS", "30", int)

    duration_exp: float = env("DURATION_EXP", "0.5", float)
    min_s: float = env("MIN_S", "4", float)
    max_s: float = env("MAX_S", "15", float)
    start_hold_s: float = env("START_HOLD_S", "1", float)
    zoom_out_s: float = env("ZOOM_OUT_S", "4", float)
    hold_s: float = env("HOLD_S", "0.5", float)
    alt_exaggeration: float = env("ALT_EXAGGERATION", "20", float)

    def __post_init__(self) -> None:
        check_size(self.width, self.height)
        check_fps(self.fps)
