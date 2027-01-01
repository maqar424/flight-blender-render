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
    texture_res: str = _env("TEXTURE_RES", "8k", str.lower)

    duration_exp: float = _env("DURATION_EXP", "0.5", float)
    min_s: float = _env("MIN_S", "4", float)
    max_s: float = _env("MAX_S", "15", float)
    hold_s: float = _env("HOLD_S", "1", float)
    alt_exaggeration: float = _env("ALT_EXAGGERATION", "40", float)

    def __post_init__(self) -> None:
        for name, allowed in (("render_engine", ("eevee", "cycles")), ("texture_res", ("8k", "16k")),
                              ("gpu_backend", ("", "opengl", "vulkan"))):
            if getattr(self, name) not in allowed:
                raise ValueError(f"{name.upper()} must be one of {allowed}, got {getattr(self, name)!r}")

    @property
    def texture_path(self) -> Path:
        return self.assets_dir / f"earth_{self.texture_res}.jpg"
