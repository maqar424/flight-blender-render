"""The way of one job to its video: cut the earth texture, render with Blender, encode with ffmpeg."""
from __future__ import annotations

import io
import json
import re
import subprocess
import time
from collections import deque
from pathlib import Path

from PIL import Image

from . import blender
from .config import Settings
from .texture import build

FRAME_RE = re.compile(r"^FRAME (\d+)/(\d+)")
PICTURE_SIDE = 960  # longer side of the live picture on the website


class JobError(RuntimeError):
    """Failure with a message meant for the user."""


class Cancelled(Exception):
    """The website does not wait for this video any more."""


def complete(spec: dict, cfg: Settings, device: blender.Device) -> dict:
    """Add to the job what depends on this machine and not on the video."""
    preview = spec["quality"] == "preview"
    return {**spec, "engine": cfg.render_engine, "gpu": device.gpu, "stars": str(cfg.stars_path),
            "eevee_samples": 16 if preview else 32,
            "cycles_samples": min(16, cfg.cycles_samples) if preview else cfg.cycles_samples}


class Pipeline:
    """Works in a folder of its own. Other threads may read the public attributes at any time and call cancel()."""

    def __init__(self, cfg: Settings, device: blender.Device, spec: dict, folder: Path) -> None:
        self.cfg, self.device, self.spec, self.folder = cfg, device, spec, folder
        self.state, self.progress, self.message = "rendering", 0.0, "Erdtextur wird zugeschnitten"
        self.frame = 0  # newest complete picture
        self.log = ""   # only ever gets longer
        self._cancelled = False
        self._process: subprocess.Popen | None = None

    def run(self) -> Path:
        """Return the finished video."""
        started = time.monotonic()
        self.prepare()
        self.message = "Blender startet"
        self._render()
        self.state, self.progress, self.message = "encoding", 0.97, "Video wird kodiert"
        video = self._encode()
        self.log += f"TOTAL {time.monotonic() - started:.1f} s\n"
        return video

    def prepare(self) -> Path:
        """Write the job for Blender, with the earth texture."""
        job = self.folder / "job.json"
        job.write_text(json.dumps(complete(self.spec, self.cfg, self.device)))
        self.log += build(job, self.cfg.earth_path, self.cfg.earth_vram_mb or self.device.earth_mb) + "\n"
        return job

    def picture(self) -> bytes | None:
        """The newest complete picture as a small JPEG, if there is one."""
        out = io.BytesIO()
        try:
            with Image.open(self.folder / "frames" / f"{self.frame:04d}.png") as image:
                image.thumbnail((PICTURE_SIDE, PICTURE_SIDE))
                image.convert("RGB").save(out, "JPEG", quality=82)
        except OSError:  # before the first or after the last one
            return None
        return out.getvalue()

    def cancel(self) -> None:
        self._cancelled = True
        if process := self._process:
            process.kill()

    def _render(self) -> None:
        def on_line(line: str) -> None:
            if match := FRAME_RE.match(line):
                self.frame, total = int(match[1]), int(match[2])
                self.progress, self.message = round(0.95 * self.frame / total, 4), f"Bild {self.frame} von {total}"

        code, tail = self._stream(blender.command(self.cfg, str(self.folder / "job.json")), on_line)
        if code != 0:
            reason = next((line.split(": ", 1)[1] for line in reversed(tail) if line.startswith("RuntimeError: ")),
                          f"Blender wurde mit Code {code} beendet.")
            raise JobError(f"Rendern fehlgeschlagen: {reason}")

    def _encode(self) -> Path:
        video = self.folder / "video.mp4"
        code, _ = self._stream([
            self.cfg.ffmpeg_bin, "-y", "-hide_banner", "-nostats", "-framerate", str(self.spec["fps"]),
            "-i", str(self.folder / "frames" / "%04d.png"),
            "-vf", f"tpad=stop_mode=clone:stop_duration={self.spec['hold_s']},"
                   "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-c:v", "libx264", "-crf", "17", "-preset", "medium",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-metadata", f"title={self.spec['title']}", "-movflags", "+faststart", str(video)])
        if code != 0:
            raise JobError(f"ffmpeg wurde mit Code {code} beendet.")
        return video

    def _stream(self, command: list[str], on_line=None) -> tuple[int, deque[str]]:
        """Run a command, copy its output to the log and return exit code and last lines."""
        tail: deque[str] = deque(maxlen=50)
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, text=True, errors="replace")
        except OSError as exc:
            raise JobError(f"{command[0]} lässt sich nicht starten: {exc.strerror}") from exc
        with process:
            self._process = process
            if self._cancelled:  # before there was a process to stop
                process.kill()
            for line in process.stdout:
                self.log += line
                tail.append(line.rstrip())
                if on_line:
                    on_line(line)
        self._process = None
        if self._cancelled:
            raise Cancelled
        return process.returncode, tail
