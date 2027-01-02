"""The queue of the website: who gets which job, and what happens when a renderer disappears."""
import json
import shutil
from pathlib import Path

import pytest

from app.config import FORMAT, Settings
from app.jobs import CONNECTED_S, LEASE_S, Gone, Job, JobManager, Worker
from app.parse import ParseError
from kml import fr24_kml
from render.planes import choose

CSV = (Path(__file__).parent.parent / "samples" / "cgn-pmi.csv").read_bytes()
KML = (Path(__file__).parent.parent / "samples" / "cgn-pmi.kml").read_bytes()


def worker(name="gpu", gpu=True, **more) -> Worker:
    return Worker(**{"id": f"id-{name}", "name": name, "device": "RTX" if gpu else "CPU", "gpu": gpu, "format": FORMAT, **more})


@pytest.fixture
def manager(tmp_path) -> JobManager:
    return JobManager(Settings(data_dir=tmp_path))


def order(manager: JobManager, target="", files=None) -> Job:
    return manager.create(files or {"flight.csv": CSV}, "", True, (1280, 720), 30, choose(), target)


def silence(manager: JobManager, who: Worker, seconds: float) -> None:
    manager.seen[who.id] -= seconds
    manager.started -= seconds


def test_the_first_order_comes_first(manager):
    first, second = order(manager), order(manager)
    a, b = worker("a"), worker("b")
    assert manager.claim(a) is first and manager.claim(b) is second and manager.claim(worker("c")) is None
    assert first.state == "rendering" and first.worker_name == "a (RTX)" and manager.is_busy(a)
    manager.report(first.id, a, "rendering", 0.5, "Bild 5 von 10", "one\n")
    manager.report(first.id, a, "encoding", 0.97, "Video wird kodiert", "two\n")
    assert (first.state, first.progress, manager.message(first)) == ("encoding", 0.97, "Video wird kodiert")
    manager.show(first.id, a.id, 10, b"jpeg")
    video = manager.root / "video"
    video.write_bytes(b"mp4")
    manager.finish(first.id, a.id, video)
    assert first.state == "done" and not manager.is_busy(a) and not manager.pictures
    assert (manager.folder(first.id) / "video.mp4").read_bytes() == b"mp4"
    assert (manager.folder(first.id) / "log.txt").read_text() == "one\ntwo\n"


def test_job_says_what_it_waits_for(manager):
    job, special = order(manager), order(manager, target="gpu")
    assert manager.message(job) == "Wartet auf einen Renderer, gerade ist keiner verbunden."
    assert manager.message(special) == "Wartet auf den Renderer „gpu“, er ist gerade nicht verbunden."
    manager.claim(worker("other", problem="lädt noch die Erdtextur"))
    assert manager.message(job) == "Der Renderer „other“ lädt noch die Erdtextur."
    gpu = worker()
    manager.claim(gpu)
    assert manager.message(special) == "Wartet, bis der Renderer frei ist."
    silence(manager, gpu, CONNECTED_S + 1)
    assert manager.message(special) == "Wartet auf den Renderer „gpu“, er ist gerade nicht verbunden."


def test_cpu_leaves_the_work_to_a_connected_gpu(manager):
    jobs = [order(manager) for _ in range(3)]
    cpu, gpu = worker("cpu", gpu=False), worker()
    manager.claim(gpu)
    assert manager.claim(cpu) is None  # although the graphics card is busy
    wanted = order(manager, target="cpu")
    assert manager.claim(cpu) is wanted
    silence(manager, gpu, CONNECTED_S + 1)
    assert manager.claim(worker("cpu2", gpu=False)) is jobs[1]
    manager.claim(worker("gpu2", problem="lädt noch die Erdtextur"))  # cannot help either
    assert manager.claim(worker("cpu3", gpu=False)) is jobs[2]


def test_renderer_with_a_problem_gets_nothing(manager):
    job = order(manager)
    assert manager.claim(worker(problem="lädt noch die Erdtextur")) is None
    assert [known.problem for known in manager.connected()] == ["lädt noch die Erdtextur"]
    assert manager.claim(worker()) is job


def test_lost_job_starts_again_once(manager):
    job, a, b = order(manager), worker("a"), worker("b")
    manager.claim(a)
    manager.show(job.id, a.id, 7, b"jpeg")
    silence(manager, a, LEASE_S - 5)
    manager.message(job)
    assert job.state == "rendering"
    silence(manager, a, 10)
    assert manager.message(job) == ("Die Verbindung zum Renderer ist abgerissen. "
                                    "Wartet auf einen Renderer, gerade ist keiner verbunden.")
    assert job.state == "queued" and job.progress == 0 and not manager.pictures
    assert manager.claim(b) is job and set(manager.workers) == {b.id}  # the other one is forgotten
    with pytest.raises(Gone):  # too late
        manager.report(job.id, a, "rendering", 0.9, "", "")
    silence(manager, b, LEASE_S + 1)
    assert "2-mal" in manager.message(job) and job.state == "error"
    with pytest.raises(Gone):
        manager.finish(job.id, b.id, Path("nothing"))


def test_renderer_may_go_on_if_nobody_else_has_the_job(manager):
    job, a = order(manager), worker("a")
    manager.claim(a)
    silence(manager, a, LEASE_S + 1)
    manager.message(job)
    assert job.state == "queued"
    manager.report(job.id, a, "rendering", 0.4, "Bild 4 von 10", "")
    assert job.state == "rendering" and manager.claim(worker("b")) is None


def test_answer_got_lost(manager):
    """The renderer asks again, so it cannot know that it already has the job."""
    job, a = order(manager), worker("a")
    for _ in range(5):
        assert manager.claim(a) is job and job.attempts == 1
    manager.claim(worker("a", problem="lädt noch die Erdtextur"))
    assert job.state == "queued" and manager.message(job) == "Der Renderer „a“ lädt noch die Erdtextur."


def test_restart_of_the_website(manager):
    running, waiting, a = order(manager), order(manager), worker("a")
    manager.claim(a)
    again = JobManager(manager.cfg)
    running, waiting = again.jobs[running.id], again.jobs[waiting.id]
    assert running.state == "rendering" and waiting.state == "queued"
    again.report(running.id, a, "rendering", 0.5, "Bild 5 von 10", "")  # as if nothing had happened
    assert again.claim(worker("b")) is waiting
    third = JobManager(manager.cfg)
    third.started -= LEASE_S + 1  # the renderer does not come back
    assert third.claim(worker("c")) is third.jobs[running.id]


def test_jobs_of_an_older_version_end_with_a_message(manager):
    job, done = order(manager), order(manager)
    spec = manager.folder(job.id) / "job.json"
    spec.write_text(json.dumps({**json.loads(spec.read_text()), "format": FORMAT - 1}))
    manager._update(done, state="done")
    (manager.folder(done.id) / "job.json").unlink()
    old = manager.folder("old")
    (old / "frames").mkdir(parents=True)
    (old / "status.json").write_text(json.dumps({"id": "old", "filename": "a.csv", "state": "parsing"}))
    again = JobManager(manager.cfg)
    assert [again.jobs[key].state for key in (job.id, "old", done.id)] == ["error", "error", "done"]
    assert "noch einmal hochladen" in again.jobs["old"].message and not (old / "frames").exists()


def test_deleting_the_folder_cancels_a_job(manager):
    waiting, running, a = order(manager), order(manager), worker("a")
    shutil.rmtree(manager.folder(waiting.id))
    assert manager.claim(a) is running and waiting.id not in manager.jobs
    shutil.rmtree(manager.folder(running.id))
    manager.report(running.id, a, "rendering", 0.5, "", "text")
    with pytest.raises(Gone):
        manager.report(running.id, a, "rendering", 0.6, "", "text")
    assert not manager.jobs and not list(manager.root.iterdir())


def test_title_and_name_come_from_the_kml(manager):
    both = order(manager, files={"a.CSV": CSV, "b.KML": KML})
    assert both.filename == "b.KML"
    assert sorted(path.name for path in manager.folder(both.id).iterdir()) == [
        "job.json", "status.json", "upload.csv", "upload.kml"]
    job = order(manager, files={"c.kml": fr24_kml()})
    spec = json.loads((manager.folder(job.id) / "job.json").read_text())
    assert spec["format"] == FORMAT and spec["title"] == job.title == "AA71 FRA–DFW"


def test_bad_files_leave_nothing_behind(manager):
    with pytest.raises(ParseError):
        order(manager, files={"a.csv": b"nothing"})
    other = CSV.replace(b"50.8", b"40.8")
    assert other != CSV
    with pytest.raises(ParseError, match="nicht zum selben Flug"):
        order(manager, files={"a.csv": other, "b.kml": KML})
    assert not manager.jobs and not list(manager.root.iterdir())
