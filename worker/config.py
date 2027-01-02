"""Settings of the renderer from environment variables. Keep names and defaults in sync with .env.example."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.config import Assets, env


def _url(raw: str) -> str:
    return (raw if "://" in raw else f"http://{raw}").rstrip("/") if raw else ""


@dataclass(frozen=True)
class Settings(Assets):
    server_url: str = env("SERVER_URL", "", _url)
    name: str = env("WORKER_NAME", "renderer")
    token: str = env("WORKER_TOKEN", "")
    work_dir: Path = env("WORK_DIR", "/work", Path)
    blender_bin: str = env("BLENDER_BIN", "/opt/blender/blender")
    ffmpeg_bin: str = env("FFMPEG_BIN", "ffmpeg")

    render_engine: str = env("RENDER_ENGINE", "eevee", str.lower)
    gpu_backend: str = env("GPU_BACKEND", "", str.lower)
    cycles_samples: int = env("CYCLES_SAMPLES", "48", int)
    earth_vram_mb: int = env("EARTH_VRAM_MB", "0", int)  # 0 = as much as suits the graphics card

    def __post_init__(self) -> None:
        for name, allowed in (("render_engine", ("eevee", "cycles")), ("gpu_backend", ("", "opengl", "vulkan"))):
            if getattr(self, name) not in allowed:
                raise ValueError(f"{name.upper()} must be one of {allowed}, got {getattr(self, name)!r}")
