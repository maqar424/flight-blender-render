"""The jobs and who renders them. Renderers ask for work (claim) and report back, see app/workers.py."""
from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from .config import FORMAT, Settings
from .parse import FlightInfo, ParseError, parse_file, parse_kml_info
from .prep import prepare, same_flight

LOG_TAIL = 50
CONNECTED_S = 15   # a renderer that is silent for longer counts as switched off
LEASE_S = 60       # and after this time it loses its job, which then starts again
MAX_ATTEMPTS = 2
RUNNING = ("rendering", "encoding")


class Gone(Exception):
    """This renderer does not have the job (any more)."""


class Worker(BaseModel):
    """A renderer as it introduces itself. Older and newer versions have to understand this part, too."""
    id: str = Field(max_length=50)
    name: str = Field(min_length=1, max_length=50)
    device: str = Field(max_length=200)
    gpu: bool
    format: int
    problem: str = Field("", max_length=300)  # why it cannot render at the moment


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
    message: str = ""
    log_tail: str = ""
    created: float = 0.0
    target: str = ""        # name of the renderer that was asked for, empty = any
    worker: str = ""        # id of the renderer that has the job or had it last
    worker_name: str = ""   # the same for humans
    attempts: int = 0


class JobManager:
    def __init__(self, cfg: Settings) -> None:
        self.cfg = cfg
        self.root = cfg.data_dir / "jobs"
        self.root.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, Job] = {}
        self.workers: dict[str, Worker] = {}
        self.seen: dict[str, float] = {}  # renderer -> time of its last sign of life
        self.pictures: dict[str, tuple[int, bytes]] = {}  # running job -> number and JPEG of its newest picture
        self.lock = threading.RLock()  # several renderers and browsers at the same time
        self.started = time.monotonic()
        self._load()

    def folder(self, job_id: str) -> Path:
        return self.root / job_id

    # --- for the page ---

    def create(self, files: dict[str, bytes], title: str, preview: bool, size: tuple[int, int],
               fps: int, plane: tuple[str, str], target: str = "") -> Job:
        """files: name -> content, at most one per type. Raises ParseError."""
        uploads = {Path(name).suffix.lower(): data for name, data in files.items()}
        tracks = {suffix: parse_file(f"upload{suffix}", data) for suffix, data in uploads.items()}
        if len(tracks) == 2 and not same_flight(*tracks.values()):
            raise ParseError("Die CSV- und die KML-Datei gehören nicht zum selben Flug.")
        # The KML holds everything the CSV does and more, so it represents the job.
        main = ".kml" if ".kml" in tracks else ".csv"
        info = parse_kml_info(uploads[main]) if main == ".kml" else FlightInfo()
        title = title or info.title
        spec = prepare(tracks[main], self.cfg, title, preview, size, info, fps, plane)

        job = Job(id=str(uuid.uuid4()), filename=next(name for name in files if name.lower().endswith(main)),
                  title=title, preview=preview, width=size[0], height=size[1], fps=fps, plane=plane[0], livery=plane[1],
                  created=time.time(), target=target)
        folder = self.folder(job.id)
        folder.mkdir()
        for suffix, data in uploads.items():
            (folder / f"upload{suffix}").write_bytes(data)
        (folder / "job.json").write_text(json.dumps(spec))
        with self.lock:
            self._update(job)
            self.jobs[job.id] = job
        return job

    def connected(self) -> list[Worker]:
        with self.lock:
            now = time.monotonic()
            return sorted((worker for worker in self.workers.values() if now - self.seen[worker.id] < CONNECTED_S),
                          key=lambda worker: worker.name)

    def is_busy(self, worker: Worker) -> bool:
        with self.lock:
            return any(job.worker == worker.id and job.state in RUNNING for job in self.jobs.values())

    def message(self, job: Job) -> str:
        """What the user has to know about the job right now."""
        with self.lock:
            self._expire()
            if job.state != "queued":
                return job.message
            candidates = [worker for worker in self.connected() if job.target in ("", worker.name)]
            if any(not worker.problem for worker in candidates):
                wait = "Wartet, bis der Renderer frei ist."
            elif candidates:
                wait = f"Der Renderer „{candidates[0].name}“ {candidates[0].problem.rstrip('.')}."
            elif job.target:
                wait = f"Wartet auf den Renderer „{job.target}“, er ist gerade nicht verbunden."
            else:
                wait = "Wartet auf einen Renderer, gerade ist keiner verbunden."
            return f"{job.message} {wait}".strip()

    # --- for the renderers ---

    def claim(self, worker: Worker) -> Job | None:
        """The next job for this renderer, None if there is nothing to do for it."""
        with self.lock:
            self._meet(worker)
            self._expire()
            for job in list(self.jobs.values()):
                if job.worker == worker.id and job.state in RUNNING:  # it knows nothing about it: our answer got lost
                    self._update(job, state="queued", message="", attempts=job.attempts - 1)
            if worker.problem:
                return None
            # A CPU takes so much longer that waiting for a graphics card is worth it, even if that is busy.
            leave = not worker.gpu and any(other.gpu and not other.problem for other in self.connected())
            for job in sorted(self.jobs.values(), key=lambda job: job.created):
                if job.state == "queued" and (job.target == worker.name or not job.target and not leave):
                    self._update(job, state="rendering", progress=0.0, message="Renderer übernimmt den Auftrag",
                                 worker=worker.id, worker_name=f"{worker.name} ({worker.device})", attempts=job.attempts + 1)
                    if job.id in self.jobs:
                        return job
            return None

    def report(self, job_id: str, worker: Worker, state: str, progress: float, message: str, log: str) -> None:
        with self.lock:
            self._meet(worker)  # also after a restart of the website
            job = self.owned(job_id, worker.id)
            self._append(job, log)
            self._update(job, state=state, progress=progress, message=message)

    def show(self, job_id: str, worker_id: str, number: int, picture: bytes) -> None:
        with self.lock:
            self.owned(job_id, worker_id)
            self.pictures[job_id] = (number, picture)

    def finish(self, job_id: str, worker_id: str, video: Path) -> None:
        with self.lock:
            job = self.owned(job_id, worker_id)
            video.replace(self.folder(job_id) / "video.mp4")
            self.pictures.pop(job_id, None)
            self._update(job, state="done", progress=1.0, message="Fertig")

    def fail(self, job_id: str, worker_id: str, message: str, log: str) -> None:
        with self.lock:
            job = self.owned(job_id, worker_id)
            self._append(job, log)
            self._give_up(job, message)

    def owned(self, job_id: str, worker_id: str) -> Job:
        """The job, if this renderer may still work on it. A lost one may be continued as long as nobody else has it."""
        job = self.jobs.get(job_id)
        if job is None or job.worker != worker_id or job.state not in ("queued", *RUNNING):
            raise Gone
        return job

    def _meet(self, worker: Worker) -> None:
        now = time.monotonic()
        self.workers[worker.id], self.seen[worker.id] = worker, now
        for old in [key for key, seen in self.seen.items() if now - seen > LEASE_S]:
            del self.workers[old], self.seen[old]

    def _expire(self) -> None:
        """Take the jobs away from renderers that have been silent for too long."""
        now = time.monotonic()
        for job in list(self.jobs.values()):
            if job.state in RUNNING and now - self.seen.get(job.worker, self.started) > LEASE_S:
                if job.attempts < MAX_ATTEMPTS:
                    self.pictures.pop(job.id, None)
                    self._update(job, state="queued", progress=0.0, message="Die Verbindung zum Renderer ist abgerissen.")
                else:
                    self._give_up(job, f"Der Renderer hat sich {MAX_ATTEMPTS}-mal mitten im Auftrag nicht mehr gemeldet.")

    def _give_up(self, job: Job, message: str) -> None:
        self.pictures.pop(job.id, None)
        log = self.folder(job.id) / "log.txt"
        tail = log.read_text(errors="replace").splitlines()[-LOG_TAIL:] if log.is_file() else []
        self._update(job, state="error", message=message, log_tail="\n".join(tail))

    def _append(self, job: Job, text: str) -> None:
        if text and self.folder(job.id).is_dir():
            with (self.folder(job.id) / "log.txt").open("a") as log:
                log.write(text)

    # --- storage ---

    def _load(self) -> None:
        """Bring back the jobs from earlier runs. Renderers simply go on with theirs."""
        for file in self.root.glob("*/status.json"):
            try:
                job = Job(**json.loads(file.read_text()))
            except (OSError, ValueError, TypeError):
                continue
            self.jobs[job.id] = job
            if job.state not in ("done", "error") and not self._is_current(job):
                for name in ("frames", "earth"):  # from the time when the website rendered itself
                    shutil.rmtree(file.parent / name, ignore_errors=True)
                self._update(job, state="error", message="Die Website wurde inzwischen aktualisiert. Bitte noch einmal hochladen.")

    def _is_current(self, job: Job) -> bool:
        try:
            return json.loads((self.folder(job.id) / "job.json").read_text())["format"] == FORMAT
        except (OSError, ValueError, KeyError):
            return False

    def _update(self, job: Job, **changes) -> None:
        if not self.folder(job.id).is_dir():  # deleted by hand, which is the way to cancel a job
            self.jobs.pop(job.id, None)
            self.pictures.pop(job.id, None)
            return
        for name, value in changes.items():
            setattr(job, name, value)
        file = self.folder(job.id) / "status.json"
        tmp = file.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(job), ensure_ascii=False))
        tmp.replace(file)
