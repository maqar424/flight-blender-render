"""Settings from environment variables. Keep names and defaults in sync with .env.example."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str, cast=str):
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


def _bool(raw: str) -> bool:
    return raw.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path = _env("DATA_DIR", "/data", Path)
    assets_dir: Path = _env("ASSETS_DIR", "/assets", Path)
    blender_bin: str = _env("BLENDER_BIN", "/opt/blender/blender")
    ffmpeg_bin: str = _env("FFMPEG_BIN", "ffmpeg")
    max_upload_mb: int = _env("MAX_UPLOAD_MB", "20", int)

    render_engine: str = _env("RENDER_ENGINE", "eevee", str.lower)
    gpu_backend: str = _env("GPU_BACKEND", "", str.lower)
    allow_cpu: bool = _env("ALLOW_CPU", "0", _bool)
    width: int = _env("WIDTH", "1920", int)
    height: int = _env("HEIGHT", "1080", int)
    fps: int = _env("FPS", "30", int)
    cycles_samples: int = _env("CYCLES_SAMPLES", "48", int)
    earth_vram_mb: int = _env("EARTH_VRAM_MB", "3500", int)

    duration_exp: float = _env("DURATION_EXP", "0.5", float)
    min_s: float = _env("MIN_S", "4", float)
    max_s: float = _env("MAX_S", "15", float)
    start_hold_s: float = _env("START_HOLD_S", "1", float)
    zoom_out_s: float = _env("ZOOM_OUT_S", "4", float)
    hold_s: float = _env("HOLD_S", "0.5", float)
    alt_exaggeration: float = _env("ALT_EXAGGERATION", "20", float)

    def __post_init__(self) -> None:
        for name, allowed in (("render_engine", ("eevee", "cycles")), ("gpu_backend", ("", "opengl", "vulkan"))):
            if getattr(self, name) not in allowed:
                raise ValueError(f"{name.upper()} must be one of {allowed}, got {getattr(self, name)!r}")
        check_size(self.width, self.height)
        check_fps(self.fps)

    @property
    def earth_path(self) -> Path:
        """Folder with the original NASA files; base.png is written last."""
        return self.assets_dir / "earth"

    @property
    def stars_path(self) -> Path:
        return self.assets_dir / "stars_16k.jpg"
