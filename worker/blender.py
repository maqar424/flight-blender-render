"""How to start Blender, and what it finds to render with on this machine."""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import Settings

SCENE = Path(__file__).resolve().parent.parent / "render" / "scene.py"
PROBE_S = 180  # the first start on a slow disk takes a while


def command(cfg: Settings, *arguments: str) -> list[str]:
    """Run render/scene.py."""
    backend = ["--gpu-backend", cfg.gpu_backend] if cfg.gpu_backend else []
    return [cfg.blender_bin, "-b", "--factory-startup", *backend, "--python-exit-code", "1",
            "--python", str(SCENE), "--", *arguments]


@dataclass(frozen=True)
class Device:
    name: str  # as shown on the website
    gpu: bool
    memory_mb: int

    @property
    def earth_mb(self) -> int:
        """Share of the memory for the earth texture: 3500 MB on a card with 8 GB, the picture itself needs the rest."""
        return self.memory_mb * 3500 // 8192


def detect(cfg: Settings) -> Device:
    """The graphics card if Blender can use it, otherwise the CPU."""
    result = subprocess.run(command(cfg, "--probe", cfg.render_engine), capture_output=True, text=True, errors="replace",
                            stdin=subprocess.DEVNULL, timeout=PROBE_S)
    match = re.search(r"^DEVICE (.+)$", result.stdout, re.MULTILINE)
    if not match:
        tail = "\n".join((result.stdout + result.stderr).splitlines()[-20:])
        raise RuntimeError(f"Blender lässt sich nicht starten (Code {result.returncode}):\n{tail}")
    found = json.loads(match[1])
    if found["kind"] == "CPU":
        half = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 2 // 2 ** 20  # others need memory, too
        return Device(f"CPU, {len(os.sched_getaffinity(0))} Kerne", False, half)
    name = found["name"].split("/")[0]  # without /PCIe/SSE2
    return Device(name if found["engine"] == "eevee" else f"{name}, Cycles", True, _card_memory())


def _card_memory() -> int:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=30).stdout
        return int(out.split()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return 8192
