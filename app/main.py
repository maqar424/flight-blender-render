"""The website: page, job API and the queue for the renderers. It does not render itself."""
from __future__ import annotations

import hashlib
import logging
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.requests import ClientDisconnect

from render.planes import catalog, choose

from . import background, workers
from .config import Settings, check_fps, check_size
from .jobs import Gone, Job, JobManager
from .parse import ParseError

cfg = Settings()
manager = JobManager(cfg)
STATIC = Path(__file__).parent / "static"
FETCH_TEXTURE = Path(__file__).parent.parent / "scripts" / "fetch_texture.py"
NO_CACHE = {"Cache-Control": "no-cache"}  # keep a copy, but ask each time whether it is still current


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Renderers ask every few seconds, which would bury everything else in the log.
    logging.getLogger("uvicorn.access").addFilter(lambda record: " /worker" not in record.getMessage())
    # The animated background needs the NASA files, too. Existing ones are kept.
    threading.Thread(target=subprocess.run, args=([sys.executable, str(FETCH_TEXTURE)],), daemon=True).start()
    yield


class Static(StaticFiles):
    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers.update(NO_CACHE)
        return response


app = FastAPI(title="Flight Render", lifespan=lifespan)
app.mount("/static", Static(directory=STATIC))
app.include_router(workers.router(manager, cfg.worker_token))
app.add_exception_handler(Gone, workers.gone)
app.add_exception_handler(ClientDisconnect, lambda *_: Response(status_code=400))  # nobody reads it, but the log stays clean


def get_job(job_id: UUID) -> Job:
    job = manager.jobs.get(str(job_id))
    if job is None:
        raise HTTPException(404, "Job nicht gefunden.")
    return job


def revalidated(request: Request, data: bytes, media_type: str) -> Response:
    """Without this, an update of the app would mix new scripts with old data from the browser cache."""
    headers = {**NO_CACHE, "ETag": f'"{hashlib.sha256(data).hexdigest()[:32]}"'}
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    return Response(data, media_type=media_type, headers=headers)


def status(job: Job) -> dict:
    with manager.lock:
        message = manager.message(job)  # first, because it notices when a renderer is lost
        return {"id": job.id, "title": job.title, "filename": job.filename,
                "width": job.width, "height": job.height, "fps": job.fps,
                "plane": job.plane, "livery": job.livery, "state": job.state,
                "progress": job.progress, "frame": manager.pictures.get(job.id, (0, b""))[0],
                "message": message, "log_tail": job.log_tail, "worker": job.worker_name,
                "video": f"/jobs/{job.id}/video.mp4" if job.state == "done" else None}


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers=NO_CACHE)


@app.get("/config")
def config() -> dict:
    return {"width": cfg.width, "height": cfg.height, "fps": cfg.fps, "planes": catalog()}


@app.get("/workers")
def connected_workers() -> list[dict]:
    """The renderers that are connected right now."""
    return [{"name": worker.name, "device": worker.device, "problem": worker.problem, "busy": manager.is_busy(worker)}
            for worker in manager.connected()]


@app.exception_handler(FileNotFoundError)
def missing_file(*_) -> JSONResponse:
    return JSONResponse({"detail": "Die Datei gibt es (noch) nicht."}, 404)


@app.get("/background/earth.jpg")
def background_earth(request: Request) -> Response:
    return revalidated(request, background.earth(cfg.earth_path / "base.png"), "image/jpeg")


@app.get("/background/sky/{tile}.jpg")
def background_sky(request: Request, tile: int = PathParam(ge=0, lt=background.SKY_TILES)) -> Response:
    return revalidated(request, background.sky(cfg.stars_path, tile), "image/jpeg")


@app.get("/background/planes")
def background_planes(request: Request) -> Response:
    return revalidated(request, background.planes(), "application/json")


@app.post("/jobs", status_code=202)
def create_job(file: list[UploadFile] = File(), title: str = Form("", max_length=100),
               quality: Literal["preview", "full"] = Form("full"),
               width: int | None = Form(None), height: int | None = Form(None),
               fps: int | None = Form(None), plane: str = Form(""), livery: str = Form(""),
               worker: str = Form("", max_length=50)) -> dict:
    if (width is None) != (height is None):
        raise HTTPException(422, "Bitte Breite und Höhe angeben.")
    size = (cfg.width, cfg.height) if width is None else (width, height)
    fps = cfg.fps if fps is None else fps
    try:
        check_size(*size)
        check_fps(fps)
        aircraft = choose(plane, livery)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    names = [Path(upload.filename or "").name for upload in file]
    types = [Path(name).suffix.lower() for name in names]
    if not set(types) <= {".csv", ".kml"}:
        raise HTTPException(415, "Nur CSV- und KML-Dateien werden unterstützt.")
    if len(set(types)) < len(types):
        raise HTTPException(422, "Bitte höchstens eine CSV- und eine KML-Datei auswählen.")
    limit = cfg.max_upload_mb * 1024 * 1024
    files = {name: upload.file.read(limit + 1) for name, upload in zip(names, file)}
    if any(len(data) > limit for data in files.values()):
        raise HTTPException(413, f"Eine Datei darf höchstens {cfg.max_upload_mb} MB groß sein.")
    clean_title = "".join(c for c in title if c.isprintable()).strip()
    try:
        job = manager.create(files, clean_title, quality == "preview", size, fps, aircraft, worker.strip())
    except ParseError as exc:
        raise HTTPException(422, str(exc)) from exc
    return status(job)


@app.get("/jobs/{job_id}")
def read_job(job_id: UUID) -> dict:
    return status(get_job(job_id))


@app.get("/jobs/{job_id}/video.mp4")
def video(job_id: UUID, download: bool = False) -> FileResponse:
    job = get_job(job_id)
    path = manager.folder(job.id) / "video.mp4"
    if job.state != "done" or not path.is_file():
        raise HTTPException(404, "Das Video ist noch nicht fertig.")
    return FileResponse(path, media_type="video/mp4", filename=f"{job.title or Path(job.filename).stem}.mp4",
                        content_disposition_type="attachment" if download else "inline")


@app.get("/jobs/{job_id}/frame.jpg")
def frame(job_id: UUID) -> Response:
    """The newest rendered frame, reduced in size."""
    _, picture = manager.pictures.get(get_job(job_id).id, (0, b""))
    if not picture:
        raise HTTPException(404, "Gerade gibt es kein Bild.")
    return Response(picture, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/jobs/{job_id}/log.txt")
def log(job_id: UUID) -> FileResponse:
    path = manager.folder(get_job(job_id).id) / "log.txt"
    if not path.is_file():
        raise HTTPException(404, "Noch kein Log vorhanden.")
    return FileResponse(path, media_type="text/plain")
