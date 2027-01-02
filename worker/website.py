"""Connection to the website. The renderer always makes the first move, so it needs no open port."""
from __future__ import annotations

import http.client
import json
import socket
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from app.config import FORMAT

from .blender import Device
from .config import Settings

TIMEOUT_S = 30
REASONS = ((socket.gaierror, "Den Namen kennt hier niemand."), (TimeoutError, "Es kommt keine Antwort."),
           (ConnectionRefusedError, "Dort läuft nichts auf diesem Port."))


class Unreachable(Exception):
    """No answer, or the website has a problem itself. Trying again later makes sense."""


class Refused(Exception):
    """The website has understood and says no. Trying again is pointless."""


class Website:
    def __init__(self, cfg: Settings, device: Device) -> None:
        self.url, self.token = cfg.server_url, cfg.token
        self.me = {"id": str(uuid.uuid4()), "name": cfg.name, "device": device.name, "gpu": device.gpu, "format": FORMAT}

    def claim(self, problem: str = "") -> tuple[str, dict] | None:
        """Ask for work: id and description of a job, or None. With a problem there is no work, only a note on the page."""
        answer = self._json("POST", "/worker/claim", {**self.me, "problem": problem})
        return (answer["id"], answer["spec"]) if answer else None

    def report(self, job_id: str, state: str, progress: float, message: str, log: str) -> None:
        self._json("POST", f"/worker/jobs/{job_id}/progress",
                   {"worker": self.me, "state": state, "progress": progress, "message": message, "log": log})

    def show(self, job_id: str, frame: int, picture: bytes) -> None:
        self._send("PUT", f"/worker/jobs/{job_id}/frame.jpg?number={frame}", picture, "image/jpeg")

    def deliver(self, job_id: str, video: Path) -> None:
        with video.open("rb") as file:
            self._send("PUT", f"/worker/jobs/{job_id}/video.mp4", file, "video/mp4", video.stat().st_size)

    def fail(self, job_id: str, message: str, log: str) -> None:
        self._json("POST", f"/worker/jobs/{job_id}/error", {"worker": self.me, "message": message, "log": log})

    def _json(self, method: str, path: str, data: dict) -> dict | None:
        answer = self._send(method, path, json.dumps(data).encode(), "application/json")
        try:
            return json.loads(answer) if answer else None
        except ValueError as exc:
            raise Refused(f"Unter {self.url} läuft etwas anderes als Flight Render.") from exc

    def _send(self, method: str, path: str, body, content_type: str, length: int | None = None) -> bytes:
        headers = {"Content-Type": content_type, "X-Worker": self.me["id"]}
        if length is not None:
            headers["Content-Length"] = str(length)
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}".encode()
        request = urllib.request.Request(self.url + path, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and path == "/worker/claim":
                raise Refused(f"Unter {self.url} läuft eine ältere Version, die keine Renderer kennt, "
                              "oder etwas anderes als Flight Render.") from exc
            kind = Unreachable if exc.code >= 500 else Refused
            raise kind(f"Die Website {self.url} antwortet mit {exc.code}: {_detail(exc)}") from exc
        except (OSError, http.client.HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            text = next((text for kind, text in REASONS if isinstance(reason, kind)), str(reason))
            raise Unreachable(f"Die Website {self.url} ist nicht erreichbar: {text}") from exc


def _detail(error: urllib.error.HTTPError) -> str:
    try:
        return str(json.loads(error.read())["detail"])
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return error.reason
