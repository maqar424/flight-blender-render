"""Job storage and the single worker thread that runs parse -> prep -> Blender -> ffmpeg."""
from __future__ import annotations

import io
import json
import logging
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image

from .config import Settings
from .parse import FlightInfo, ParseError, parse_file, parse_kml_info
from .prep import prepare, same_flight
from .texture import build

ROOT = Path(__file__).resolve().parent.parent
FRAME_RE = re.compile(r"^FRAME (\d+)/(\d+)")
LOG_TAIL = 50
PREVIEW_SIDE = 960  # longer side of the live picture in the browser
logger = logging.getLogger("uvicorn.error")


class JobError(RuntimeError):
    """Failure with a message meant for the user."""


@dataclass
class Job:
    id: str
    filename: str
    title: str = ""
    preview: bool = False
    width: int | None = None  # None only in jobs from before sizes were selectable
    height: int | None = None
    fps: int | None = None
    plane: str = ""
    livery: str = ""
    state: str = "queued"
    progress: float = 0.0
    message: str = "Wartet auf den Start"
    log_tail: str = ""


@lru_cache(maxsize=2)
def reduced(frame: Path) -> bytes:
    """Small JPEG of a rendered frame. Frames are written only once, so the path identifies the picture."""
    out = io.BytesIO()
    with Image.open(frame) as image:
        image.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE))
        image.convert("RGB").save(out, "JPEG", quality=82)
    return out.getvalue()


class JobManager:
    def __init__(self, cfg: Settings) -> None:
        self.cfg = cfg
        self.root = cfg.data_dir / "jobs"
        self.root.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, Job] = {}
        self.queue: queue.Queue[Job] = queue.Queue()
        self.frames: dict[str, int] = {}  # job -> newest complete frame, while the files exist
        self._load()

    def start(self) -> None:
        threading.Thread(target=self._work, daemon=True, name="render-worker").start()

    def folder(self, job_id: str) -> Path:
        return self.root / job_id

    def create(self, files: dict[str, bytes], title: str, preview: bool, size: tuple[int, int],
               fps: int, plane: tuple[str, str]) -> Job:
        """files: name -> content, at most one per type."""
        # The KML holds everything the CSV does and more, so it represents the job.
        filename = max(files, key=lambda name: name.lower().endswith(".kml"))
        job = Job(id=str(uuid.uuid4()), filename=filename, title=title, preview=preview,
                  width=size[0], height=size[1], fps=fps, plane=plane[0], livery=plane[1])
        folder = self.folder(job.id)
        folder.mkdir()
        for name, data in files.items():
            (folder / f"upload{Path(name).suffix.lower()}").write_bytes(data)
        self.jobs[job.id] = job
        self._update(job)
        self.queue.put(job)
        return job

    def _load(self) -> None:
        """Bring back jobs from earlier runs; whatever was unfinished is lost."""
        for file in self.root.glob("*/status.json"):
            try:
                job = Job(**json.loads(file.read_text()))
            except (OSError, ValueError, TypeError):
                continue
            self.jobs[job.id] = job
            if job.state not in ("done", "error"):
                self._clean(file.parent)
                self._update(job, state="error", message="Abgebrochen, weil der Server neu gestartet wurde.")

    def live_picture(self, job_id: str) -> bytes | None:
        """The newest rendered frame as JPEG, None before the first and after the last one."""
        number = self.frames.get(job_id)
        try:
            return reduced(self.folder(job_id) / "frames" / f"{number:04d}.png") if number else None
        except FileNotFoundError:  # the job has just finished
            return None

    def _clean(self, folder: Path) -> None:
        """Remove the large intermediate files."""
        self.frames.pop(folder.name, None)
        for name in ("frames", "earth"):
            shutil.rmtree(folder / name, ignore_errors=True)

    def _update(self, job: Job, **changes) -> None:
        for name, value in changes.items():
            setattr(job, name, value)
        file = self.folder(job.id) / "status.json"
        tmp = file.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(job), ensure_ascii=False))
        tmp.replace(file)

    def _work(self) -> None:
        try:  # fetch the texture at startup instead of during the first job
            self._ensure_texture(None)
        except Exception as exc:
            logger.warning("Texture not ready: %s", exc)
        while True:
            job = self.queue.get()
            try:
                self._run(job)
            except Exception as exc:
                self._fail(job, exc)

    def _fail(self, job: Job, exc: Exception) -> None:
        known = isinstance(exc, (ParseError, JobError))
        if not known:
            logger.exception("Job %s failed", job.id, exc_info=exc)
        try:
            log = self.folder(job.id) / "log.txt"
            with log.open("a") as out:
                out.write(f"ERROR {type(exc).__name__}: {exc}\n")
            tail = "\n".join(log.read_text(errors="replace").splitlines()[-LOG_TAIL:])
            self._clean(self.folder(job.id))
            self._update(job, state="error", log_tail="" if isinstance(exc, ParseError) else tail,
                         message=str(exc) if known else f"Interner Fehler: {exc}")
        except OSError:  # e.g. disk full; the worker has to survive
            job.state, job.message = "error", f"Interner Fehler: {exc}"

    def _run(self, job: Job) -> None:
        folder = self.folder(job.id)
        self._update(job, state="parsing", message="Flugdaten werden gelesen")
        uploads = {file.suffix: file.read_bytes() for file in folder.glob("upload.*")}
        tracks = {suffix: parse_file(f"upload{suffix}", data) for suffix, data in uploads.items()}
        if len(tracks) == 2 and not same_flight(*tracks.values()):
            raise ParseError("Die CSV- und die KML-Datei gehören nicht zum selben Flug.")
        info = parse_kml_info(uploads[".kml"]) if ".kml" in uploads else FlightInfo()
        if not job.title:
            self._update(job, title=info.title)
        spec = prepare(tracks.get(".kml") or tracks[".csv"], self.cfg, job.title, job.preview,
                       (job.width, job.height), info, job.fps, (job.plane, job.livery))
        (folder / "job.json").write_text(json.dumps(spec))

        started = time.monotonic()
        with (folder / "log.txt").open("a") as log:
            self._update(job, state="rendering", message="Texturen werden geprüft")
            self._ensure_texture(log)
            self._update(job, message="Erdtextur wird zugeschnitten")
            log.write(build(folder / "job.json", self.cfg.earth_path, self.cfg.earth_vram_mb) + "\n")
            self._update(job, message="Blender startet")
            self._render(job, folder, log)
            self._update(job, state="encoding", progress=0.97, message="Video wird kodiert")
            self._encode(folder, spec, log)
            log.write(f"TOTAL {time.monotonic() - started:.1f} s\n")
        self._clean(folder)
        self._update(job, state="done", progress=1.0, message="Fertig")

    def _ensure_texture(self, log) -> None:
        if (self.cfg.earth_path / "base.png").is_file() and self.cfg.stars_path.is_file():
            return
        code = self._stream([sys.executable, str(ROOT / "scripts" / "fetch_texture.py")], log)[0]
        if code != 0:
            raise JobError("Die Erdtextur konnte nicht geladen werden. Das README beschreibt, "
                           "wie man sie manuell ablegt.")

    def _render(self, job: Job, folder: Path, log) -> None:
        def on_line(line: str) -> None:
            if match := FRAME_RE.match(line):
                done, total = int(match[1]), int(match[2])
                self.frames[job.id] = done
                self._update(job, progress=round(0.95 * done / total, 4), message=f"Bild {done} von {total}")

        command = [self.cfg.blender_bin, "-b", "--factory-startup"]
        if self.cfg.gpu_backend:
            command += ["--gpu-backend", self.cfg.gpu_backend]
        command += ["--python-exit-code", "1", "--python", str(ROOT / "render" / "scene.py"),
                    "--", str(folder / "job.json")]
        code, tail = self._stream(command, log, on_line)
        if code != 0:
            reason = next((line.split(": ", 1)[1] for line in reversed(tail) if line.startswith("RuntimeError: ")),
                          f"Blender wurde mit Code {code} beendet.")
            raise JobError(f"Rendern fehlgeschlagen: {reason}")

    def _encode(self, folder: Path, spec: dict, log) -> None:
        part = folder / "video.part.mp4"
        code, _ = self._stream([
            self.cfg.ffmpeg_bin, "-y", "-hide_banner", "-nostats", "-framerate", str(spec["fps"]),
            "-i", str(folder / "frames" / "%04d.png"),
            "-vf", f"tpad=start_mode=clone:start_duration={spec['start_hold_s']}:"
                   f"stop_mode=clone:stop_duration={spec['hold_s']},"
                   "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-c:v", "libx264", "-crf", "17", "-preset", "medium",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-metadata", f"title={spec['title']}", "-movflags", "+faststart", str(part)], log)
        if code != 0:
            raise JobError(f"ffmpeg wurde mit Code {code} beendet.")
        part.replace(folder / "video.mp4")

    @staticmethod
    def _stream(command: list[str], log, on_line=None) -> tuple[int, deque[str]]:
        """Run a command, copy its output to the log and return exit code and last lines."""
        tail: deque[str] = deque(maxlen=LOG_TAIL)
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, text=True, errors="replace")
        except OSError as exc:
            raise JobError(f"{command[0]} lässt sich nicht starten: {exc.strerror}") from exc
        with process:
            for line in process.stdout:
                if log:
                    log.write(line)
                    log.flush()
                tail.append(line.rstrip())
                if on_line:
                    on_line(line)
        return process.returncode, tail
