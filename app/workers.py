"""Endpoints for the renderers. They ask for work and report back; the website never calls them."""
from __future__ import annotations

import json
import secrets
import uuid
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import FORMAT
from .jobs import JobManager, Worker

MAX_PICTURE = 5 * 2 ** 20
MAX_VIDEO = 4 * 2 ** 30
OTHER_VERSION = ("passt nicht zur Version der Website. Bitte auf beiden Rechnern „git pull“ ausführen "
                 "und die Container neu bauen.")
WorkerId = Annotated[str, Header(alias="X-Worker")]


class Progress(BaseModel):
    worker: Worker
    state: Literal["rendering", "encoding"]
    progress: float = Field(ge=0, le=1)
    message: str = Field(max_length=300)
    log: str = ""


class Failure(BaseModel):
    worker: Worker
    message: str = Field(max_length=2000)
    log: str = ""


def router(manager: JobManager, token: str) -> APIRouter:
    def check_token(authorization: Annotated[str, Header()] = "") -> None:
        if token and not secrets.compare_digest(authorization.encode("latin-1"), f"Bearer {token}".encode()):
            raise HTTPException(401, "WORKER_TOKEN ist auf Website und Renderer verschieden.")

    api = APIRouter(prefix="/worker", dependencies=[Depends(check_token)])

    @api.post("/claim")
    def claim(worker: Worker) -> Response:
        """Also shows that the renderer is there. 204 = nothing to do."""
        if worker.format != FORMAT:
            worker.problem = OTHER_VERSION
        job = manager.claim(worker)
        if worker.format != FORMAT:
            raise HTTPException(409, f"Der Renderer {OTHER_VERSION}")
        if job is None:
            return Response(status_code=204)
        spec = json.loads((manager.folder(job.id) / "job.json").read_text())
        return JSONResponse({"id": job.id, "spec": spec})

    @api.post("/jobs/{job_id}/progress", status_code=204)
    def progress(job_id: UUID, report: Progress) -> None:
        manager.report(str(job_id), report.worker, report.state, report.progress, report.message, report.log)

    @api.post("/jobs/{job_id}/error", status_code=204)
    def error(job_id: UUID, failure: Failure) -> None:
        manager.fail(str(job_id), failure.worker.id, failure.message, failure.log)

    @api.put("/jobs/{job_id}/frame.jpg", status_code=204)
    async def frame(job_id: UUID, number: int, request: Request, worker_id: WorkerId) -> None:
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_PICTURE:
                raise HTTPException(413, "Das Bild ist zu groß.")
        manager.show(str(job_id), worker_id, number, bytes(data))

    @api.put("/jobs/{job_id}/video.mp4", status_code=204)
    async def video(job_id: UUID, request: Request, worker_id: WorkerId) -> None:
        part = manager.folder(manager.owned(str(job_id), worker_id).id) / f"{uuid.uuid4()}.part"
        size = 0
        try:
            with part.open("wb") as file:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_VIDEO:
                        raise HTTPException(413, "Das Video ist zu groß.")
                    file.write(chunk)
            manager.finish(str(job_id), worker_id, part)
        finally:
            part.unlink(missing_ok=True)

    return api


def gone(*_) -> JSONResponse:
    """Answer to the exception Gone."""
    return JSONResponse({"detail": "Der Auftrag gehört diesem Renderer nicht mehr."}, 409)

