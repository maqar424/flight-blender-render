"""The renderer: asks the website for work, renders it and delivers the video, one job after the other."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from .blender import SCENE, Device, detect
from .config import Settings
from .pipeline import Cancelled, JobError, Pipeline
from .website import Refused, Unreachable, Website

POLL_S = 3     # between two questions for work
REPORT_S = 2   # between two reports about the running job
RETRY_S = 5    # when the website is not reachable
TEXTURES_S = 600  # until the next try to download the textures
LOCAL = ("localhost", "127.0.0.1")
_last = ""


def say(message: str) -> None:
    """Print for `docker compose logs`, but do not repeat the same line every few seconds."""
    global _last
    if message != _last:
        _last = message
        print(f"{time.strftime('%H:%M:%S')} {message}", flush=True)


class Textures(threading.Thread):
    """Gets the NASA files once. Until they are here, the renderer is connected but takes no jobs."""

    def __init__(self) -> None:
        super().__init__(daemon=True, name="textures")
        self.problem = "lädt noch die Erdtextur"

    def run(self) -> None:
        script = SCENE.parent.parent / "scripts" / "fetch_texture.py"
        while subprocess.run([sys.executable, str(script)], stdin=subprocess.DEVNULL).returncode != 0:
            self.problem = "hat keine Erdtextur, der Grund steht im Log des Containers"
            time.sleep(TEXTURES_S)
        self.problem = ""


class Reporter(threading.Thread):
    """Tells the website every few seconds about the job. Without these signs of life the website gives it away again."""

    def __init__(self, website: Website, job_id: str, pipeline: Pipeline) -> None:
        super().__init__(daemon=True, name="reporter")
        self.website, self.job_id, self.pipeline = website, job_id, pipeline
        self.finished = threading.Event()
        self.lock = threading.Lock()
        self.logged = self.shown = 0  # characters of the log and number of the picture the website already has

    def run(self) -> None:
        while not self.finished.wait(REPORT_S):
            try:
                self.send()
            except Unreachable as exc:
                say(str(exc))  # goes on rendering, the next report contains everything that is missing
            except Refused:
                self.pipeline.cancel()
                return

    def send(self) -> None:
        job = self.pipeline
        with self.lock:
            log, frame = job.log[self.logged:], job.frame
            self.website.report(self.job_id, job.state, job.progress, job.message, log)
            self.logged += len(log)
            if frame != self.shown and (picture := job.picture()):
                self.website.show(self.job_id, frame, picture)
                self.shown = frame

    def unsent(self) -> str:
        return self.pipeline.log[self.logged:]


def insist(action: Callable[[], None], reporter: Reporter) -> None:
    """Repeat until the website has got it. It may be restarting, and hours of rendering should not be lost."""
    while True:
        try:
            return action()
        except Unreachable as exc:
            say(str(exc))
        time.sleep(RETRY_S)
        if not reporter.is_alive():  # the website is back and has refused the last report
            raise Cancelled


def work(cfg: Settings, device: Device, website: Website, job_id: str, spec: dict) -> None:
    say(f"Auftrag {job_id}: {spec['title'] or 'ohne Titel'}, {spec['frames']} Bilder mit {spec['width']} × {spec['height']}")
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="job-", dir=cfg.work_dir, ignore_cleanup_errors=True) as folder:
        pipeline = Pipeline(cfg, device, spec, Path(folder))
        reporter = Reporter(website, job_id, pipeline)
        reporter.start()
        try:
            video = pipeline.run()
            pipeline.message = "Video wird übertragen"
            insist(reporter.send, reporter)
            insist(lambda: website.deliver(job_id, video), reporter)
            say(f"Auftrag {job_id}: fertig nach {time.monotonic() - started:.0f} s")
        except Cancelled:
            say(f"Auftrag {job_id}: abgebrochen, die Website wartet nicht mehr darauf")
        except Exception as exc:
            message = str(exc) if isinstance(exc, (JobError, Refused)) else f"Interner Fehler: {exc}"
            say(f"Auftrag {job_id}: {message}")
            try:
                insist(lambda: website.fail(job_id, message, f"{reporter.unsent()}ERROR {type(exc).__name__}: {exc}\n"),
                       reporter)
            except (Cancelled, Refused):
                pass  # it is not ours any more
        finally:
            reporter.finished.set()


def main() -> None:
    cfg = Settings()
    if not cfg.server_url:
        sys.exit("SERVER_URL fehlt. In die .env gehört die Adresse der Website, z. B. SERVER_URL=http://192.168.1.10:8000")
    if urlsplit(cfg.server_url).hostname in LOCAL:
        say("Achtung: localhost ist hier der Container selbst, nicht der Rechner. Läuft die Website auf demselben Rechner, "
            "gehört http://web:8000 oder die IP des Rechners in SERVER_URL.")
    cfg.work_dir.mkdir(parents=True, exist_ok=True)
    for leftover in cfg.work_dir.glob("job-*"):  # of a renderer that was stopped in the middle of a job
        shutil.rmtree(leftover, ignore_errors=True)
    say("Prüft die Hardware …")
    device = detect(cfg)
    say(f"Rendert mit: {device.name}")
    textures = Textures()
    textures.start()
    textures.join(POLL_S)  # usually they are already here
    website = Website(cfg, device)
    while True:
        job = None
        try:
            job = website.claim(textures.problem)
            say(f"Verbunden mit {cfg.server_url} als „{cfg.name}“, {textures.problem or 'wartet auf Aufträge'}")
        except (Unreachable, Refused) as exc:
            say(str(exc))
        if job:
            work(cfg, device, website, *job)
        else:
            time.sleep(POLL_S)


if __name__ == "__main__":
    main()
