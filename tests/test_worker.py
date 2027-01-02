"""Website and renderer together over a real connection. Only Blender and ffmpeg are replaced by short scripts."""
import importlib
import io
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import uvicorn
from PIL import Image

from app.config import FORMAT
from render.planes import choose
from worker import main as renderer
from worker import pipeline
from worker.blender import Device, detect
from worker.config import Settings
from worker.pipeline import PICTURE_SIDE, Pipeline, complete
from worker.website import Refused, Unreachable, Website

CSV = (Path(__file__).parent.parent / "samples" / "cgn-pmi.csv").read_bytes()
GPU = Device("RTX", True, 8192)
TOKEN = "größer als 5 €"

# Renders three pictures. The title of the job says what happens then.
BLENDER = """
import json, os, pathlib, sys, time
if sys.argv[-2] == "--probe":
    print("noise\\nDEVICE " + os.environ["FAKE_DEVICE"])
    sys.exit()
from PIL import Image
folder = pathlib.Path(sys.argv[-1]).parent
title = json.loads((folder / "job.json").read_text())["title"]
(folder / "frames").mkdir()
for n in (1, 2, 3):
    Image.new("RGB", (1920, 1080), (0, 0, 80 * n)).save(folder / "frames" / f"{n:04d}.png")
    print(f"FRAME {n}/3", flush=True)
while title == "wait" and not pathlib.Path(os.environ["FAKE_GO"]).exists():
    time.sleep(0.02)
if title == "break":
    print("Traceback\\nRuntimeError: Kaputt: ganz und gar\\nBlender quit", flush=True)
    sys.exit(1)
"""
FFMPEG = "import sys; open(sys.argv[-1], 'wb').write(b'mp4' * 500_000); print('encoded')"


class Site:
    """The website in a thread. It can be stopped and started again at the same address."""
    port = 0

    def start(self) -> None:
        sys.modules.pop("app.main", None)
        self.main = importlib.import_module("app.main")
        self.main.FETCH_TEXTURE = os.devnull
        self.server = uvicorn.Server(uvicorn.Config(self.main.app, host="127.0.0.1", port=self.port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        until(lambda: self.server.started)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join()

    def order(self, title: str = "") -> str:
        return self.main.manager.create({"flight.csv": CSV}, title, False, (1920, 1080), 30, choose()).id

    def get(self, path: str):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as response:
            data = response.read()
            return json.loads(data) if response.headers["content-type"] == "application/json" else data


def until(condition, seconds: float = 20):
    end = time.monotonic() + seconds
    while not (result := condition()):
        assert time.monotonic() < end, "timeout"
        time.sleep(0.01)
    return result


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("WORKER_TOKEN", TOKEN)
    site = Site()
    site.start()
    yield site
    site.stop()


@pytest.fixture
def cfg(tmp_path, monkeypatch) -> Settings:
    for name, code in (("blender", BLENDER), ("ffmpeg", FFMPEG)):
        script = tmp_path / name
        script.write_text(f"#!{sys.executable}\n{code}")
        script.chmod(0o755)
        monkeypatch.setenv(f"{name.upper()}_BIN", str(script))
    monkeypatch.setenv("FAKE_GO", str(tmp_path / "go"))
    monkeypatch.setenv("WORK_DIR", str(tmp_path / "work"))
    (tmp_path / "work").mkdir()
    monkeypatch.setattr(pipeline, "build", lambda job, source, budget: f"EARTH {budget} MB")
    monkeypatch.setattr(renderer, "REPORT_S", 0.03)
    monkeypatch.setattr(renderer, "RETRY_S", 0.03)
    return Settings()


@pytest.fixture
def website(site, cfg) -> Website:
    return connect(site, cfg)


def connect(site: Site, cfg: Settings, **changes) -> Website:
    return Website(Settings(**{"server_url": f"http://127.0.0.1:{site.port}", "name": "gpu", "token": TOKEN, **changes}), GPU)


def start(cfg: Settings, website: Website) -> threading.Thread:
    thread = threading.Thread(target=renderer.work, args=(cfg, GPU, website, *website.claim()), daemon=True)
    thread.start()
    return thread


def test_from_the_order_to_the_video(site, cfg, website):
    job = site.order("My flight")
    assert site.get("/workers") == []
    renderer.work(cfg, GPU, website, *website.claim())
    status = site.get(f"/jobs/{job}")
    assert (status["state"], status["progress"], status["worker"]) == ("done", 1, "gpu (RTX)")
    assert site.get(status["video"]) == b"mp4" * 500_000
    log = site.get(f"/jobs/{job}/log.txt").decode().splitlines()
    assert log[:4] == ["EARTH 3500 MB", "FRAME 1/3", "FRAME 2/3", "FRAME 3/3"]
    assert log[4] == "encoded" and log[5].startswith("TOTAL")
    assert website.claim() is None and site.get("/workers") == [
        {"name": "gpu", "device": "RTX", "problem": "", "busy": False}]
    assert not list(cfg.work_dir.iterdir()) and not list(site.main.manager.folder(job).glob("*.part"))


def test_website_restarts_while_rendering(site, cfg, website):
    job = site.order("wait")
    thread = start(cfg, website)
    status = until(lambda: (status := site.get(f"/jobs/{job}"))["frame"] == 3 and status)
    assert (status["state"], status["message"], status["progress"]) == ("rendering", "Bild 3 von 3", 0.95)
    with Image.open(io.BytesIO(site.get(f"/jobs/{job}/frame.jpg"))) as picture:
        assert picture.format == "JPEG" and picture.size == (PICTURE_SIDE, 540)
    site.stop()
    Path(os.environ["FAKE_GO"]).touch()  # finished while nobody listens
    time.sleep(0.3)
    assert thread.is_alive()
    site.start()
    thread.join(20)
    assert site.get(f"/jobs/{job}")["state"] == "done"
    assert "FRAME 3/3" in site.get(f"/jobs/{job}/log.txt").decode()


def test_renderer_stops_when_the_job_is_gone(site, cfg, website, capsys):
    job = site.order("wait")
    thread = start(cfg, website)
    until(lambda: site.get(f"/jobs/{job}")["frame"] == 3)
    site.main.manager.jobs[job].worker = "somebody else"
    thread.join(20)
    assert not thread.is_alive() and not list(cfg.work_dir.iterdir())
    assert "wartet nicht mehr darauf" in capsys.readouterr().out
    assert site.get(f"/jobs/{job}")["state"] == "rendering"


def test_incomplete_videos_leave_nothing_behind(site, website, tmp_path, monkeypatch, caplog):
    job = site.order()
    website.claim()
    folder = site.main.manager.folder(job)
    with socket.create_connection(("127.0.0.1", site.port)) as connection:
        connection.sendall(f"PUT /worker/jobs/{job}/video.mp4 HTTP/1.1\r\nHost: x\r\nX-Worker: {website.me['id']}\r\n"
                           f"Authorization: Bearer {TOKEN}\r\nContent-Length: 1000\r\n\r\nbeginning".encode())
        until(lambda: list(folder.glob("*.part")))
    until(lambda: not list(folder.glob("*.part")))
    monkeypatch.setattr(site.main.workers, "MAX_VIDEO", 1000)
    (tmp_path / "video").write_bytes(bytes(1001))
    with pytest.raises(Refused, match="zu groß"):
        website.deliver(job, tmp_path / "video")
    assert site.get(f"/jobs/{job}")["state"] == "rendering" and not list(folder.glob("*.[pm][ap]*"))
    assert not caplog.records


def test_failure_is_shown_on_the_website(site, cfg, website):
    job = site.order("break")
    renderer.work(cfg, GPU, website, *website.claim())
    status = site.get(f"/jobs/{job}")
    assert (status["state"], status["message"]) == ("error", "Rendern fehlgeschlagen: Kaputt: ganz und gar")
    assert "Blender quit" in status["log_tail"] and website.claim() is None


def test_wrong_token(site, cfg):
    site.order()
    for token in ("", "wrong"):
        with pytest.raises(Refused, match="WORKER_TOKEN"):
            connect(site, cfg, token=token).claim()
    assert site.get("/workers") == []


def test_other_version(site, website):
    job = site.order()
    website.me["format"] = FORMAT + 1
    with pytest.raises(Refused, match="git pull"):
        website.claim()
    assert "passt nicht zur Version" in site.get("/workers")[0]["problem"]
    assert "git pull" in site.get(f"/jobs/{job}")["message"]


def test_reasons_for_no_connection(site, cfg, monkeypatch):
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        with pytest.raises(Unreachable, match="läuft nichts"):
            connect(site, cfg, server_url=f"http://127.0.0.1:{unused.getsockname()[1]}").claim()
    with pytest.raises(Refused, match="ältere Version"):
        connect(site, cfg, server_url=f"http://127.0.0.1:{site.port}/elsewhere").claim()

    def unknown(*_, **__):
        raise socket.gaierror(-2, "Name or service not known")
    monkeypatch.setattr(socket, "getaddrinfo", unknown)
    with pytest.raises(Unreachable, match="Namen kennt"):
        connect(site, cfg, server_url="http://server").claim()


def test_bad_files_are_refused_at_once(site):
    def upload(data: bytes) -> dict:
        body = (b'--x\r\nContent-Disposition: form-data; name="worker"\r\n\r\ngpu\r\n'
                b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.csv"\r\n\r\n' + data + b"\r\n--x--\r\n")
        request = urllib.request.Request(f"http://127.0.0.1:{site.port}/jobs", body,
                                         {"Content-Type": "multipart/form-data; boundary=x"})
        with urllib.request.urlopen(request) as response:
            return json.load(response)

    assert upload(CSV)["message"] == "Wartet auf den Renderer „gpu“, er ist gerade nicht verbunden."
    with pytest.raises(urllib.error.HTTPError) as error:
        upload(b"nothing")
    assert error.value.code == 422 and "CSV-Format" in json.load(error.value)["detail"]


@pytest.mark.parametrize("found,name,gpu", [
    ({"engine": "eevee", "kind": "OPENGL", "name": "RTX 2070/PCIe/SSE2"}, "RTX 2070", True),
    ({"engine": "cycles", "kind": "OPTIX", "name": "RTX 2070"}, "RTX 2070, Cycles", True),
    ({"engine": "eevee", "kind": "CPU", "name": "llvmpipe"}, f"CPU, {len(os.sched_getaffinity(0))} Kerne", False),
])
def test_hardware(cfg, monkeypatch, found, name, gpu):
    monkeypatch.setenv("FAKE_DEVICE", json.dumps(found))
    device = detect(cfg)
    assert (device.name, device.gpu) == (name, gpu) and device.earth_mb > 200


def test_hardware_without_blender(cfg, monkeypatch):
    monkeypatch.setenv("BLENDER_BIN", "false")
    with pytest.raises(RuntimeError, match="lässt sich nicht starten"):
        detect(Settings())


def test_settings_of_this_machine_are_added():
    spec = {"quality": "full", "title": "x"}
    full = complete(spec, Settings(render_engine="cycles"), GPU)
    assert (full["engine"], full["gpu"], full["eevee_samples"], full["cycles_samples"]) == ("cycles", True, 32, 48)
    assert full["title"] == "x" and full["stars"].endswith(".jpg") and "engine" not in spec
    preview = complete({"quality": "preview"}, Settings(), GPU)
    assert (preview["eevee_samples"], preview["cycles_samples"]) == (16, 16)


def test_picture_is_reduced(tmp_path):
    job = Pipeline(Settings(), GPU, {}, tmp_path)
    assert job.picture() is None
    (tmp_path / "frames").mkdir()
    for number, color in ((1, "red"), (2, "blue")):
        Image.new("RGB", (1080, 1920), color).save(tmp_path / "frames" / f"{number:04d}.png")
    job.frame = 2
    with Image.open(io.BytesIO(job.picture())) as picture:
        assert picture.format == "JPEG" and picture.size == (540, PICTURE_SIDE) and picture.getpixel((5, 5))[2] > 200


@pytest.mark.parametrize("raw,url", [("", ""), ("server:8000", "http://server:8000"), ("https://server/", "https://server")])
def test_server_url(monkeypatch, raw, url):
    monkeypatch.setenv("SERVER_URL", raw)
    assert Settings().server_url == url


def test_wrong_engine(monkeypatch):
    monkeypatch.setenv("RENDER_ENGINE", "magic")
    with pytest.raises(ValueError, match="RENDER_ENGINE"):
        Settings()
