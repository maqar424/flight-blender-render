import json
from pathlib import Path

import numpy as np
import pytest

from app.airports import describe
from app.config import Settings, check_fps, check_size
from app.parse import ParseError, Track, parse_file, parse_kml, parse_kml_info
from app.prep import build_path, clean, ease, prepare, same_flight
from kml import fr24_kml
from render.camera import to_unit
from worker.config import Settings as WorkerSettings

SAMPLES = Path(__file__).parent.parent / "samples"


def load(name: str) -> Track:
    return parse_file(name, (SAMPLES / name).read_bytes())


def make(lat, lon, t=None, alt=None) -> Track:
    lat, lon = np.array(lat, float), np.array(lon, float)
    t = np.arange(len(lat)) * 600.0 if t is None else np.array(t, float)
    return Track(t, lat, lon, np.full(len(lat), 10_000.0) if alt is None else np.array(alt, float))


@pytest.mark.parametrize("name,seconds", [("fra-sin.csv", 10), ("cgn-pmi.csv", 4)])
def test_sample_duration(name, seconds):
    job = prepare(load(name), Settings())
    assert job["duration_s"] == pytest.approx(seconds, abs=0.2)
    assert job["frames"] == len(job["progress"]) == round(job["duration_s"] * 30) + 30 + 120
    assert (job["intro_frames"], job["outro_frames"]) == (30, 120)
    progress = np.array(job["progress"])
    assert (progress[:31] == 0).all() and (progress[-121:] == 1).all() and (np.diff(progress[32:-123]) > 0).all()
    json.dumps(job, allow_nan=False)


def test_path_is_even_and_keeps_endpoints():
    path = build_path(load("fra-sin.csv"), 40)
    steps = np.linalg.norm(np.diff(path, axis=0), axis=1)
    assert steps.max() / steps.min() < 1.05
    np.testing.assert_allclose(path[0], to_unit(50.0379, 8.5622), atol=1e-6)
    np.testing.assert_allclose(path[-1], to_unit(1.3644, 103.9915), atol=1e-6)
    radius = np.linalg.norm(path, axis=1)
    assert radius.min() >= 1 - 1e-9 and 1.05 < radius.max() < 1.09


def test_date_line():
    a, b = to_unit(35.55, 139.78), to_unit(33.94, -118.41)
    w = np.linspace(0, 1, 200)[:, None]
    v = a * (1 - w) + b * w
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    lat, lon = np.degrees(np.arcsin(v[:, 2])), np.degrees(np.arctan2(v[:, 1], v[:, 0]))
    assert np.abs(np.diff(lon)).max() > 300  # the input really wraps
    path = build_path(make(lat, lon), 40)
    unit = path / np.linalg.norm(path, axis=1, keepdims=True)
    out_lon = np.degrees(np.arctan2(unit[:, 1], unit[:, 0]))
    assert (np.abs(out_lon) > 118).all()  # stays over the Pacific
    angle = np.arccos(np.clip((unit[1:] * unit[:-1]).sum(1), -1, 1)).sum()
    assert angle * 6371 == pytest.approx(8800, rel=0.02)


def test_clean_drops_bad_points():
    track = clean(make([50, 50.1, 0, 80, 50.2, 50.2, 50.3], [8, 8.1, 0, 90, 8.2, 8.2, 8.3],
                       t=[0, 30, 40, 50, 60, 70, 90]))
    assert track.lat.tolist() == [50, 50.1, 50.2, 50.3]
    assert clean(make([10, 50, 50.1, 50.2], [0, 8, 8, 8], t=[0, 10, 20, 30])).lat[0] == 50
    assert clean(make([2, 1], [1, 1], t=[600, 0])).lat.tolist() == [1, 2]


def test_short_and_empty_routes_fail():
    for track in (make([50, 50.001], [8, 8]), make([0, 0], [0, 0])):
        with pytest.raises(ParseError):
            prepare(track, Settings())


def test_two_points_and_round_trip():
    job = prepare(make([50, 40], [8, 3]), Settings())
    assert np.isfinite(job["points"]).all()
    assert prepare(make([50, 40, 50], [8, 3, 8]), Settings())["distance_km"] > 2000


def test_ease_and_preview():
    p = ease(300)
    assert p[0] == 0 and p[-1] == 1 and (np.diff(p) >= 0).all() and p[1] < 1 / 300
    job = prepare(load("cgn-pmi.csv"), Settings(), preview=True)
    assert (job["width"], job["height"]) == (1280, 720)


@pytest.mark.parametrize("size,preview,expected", [
    ((3840, 2160), False, (3840, 2160)), ((3840, 2160), True, (1280, 720)),
    ((1080, 1920), False, (1080, 1920)), ((1080, 1920), True, (720, 1280)),
    ((640, 480), True, (640, 480)), ((1000, 4000), True, (320, 1280)),
])
def test_output_size(size, preview, expected):
    job = prepare(load("cgn-pmi.csv"), Settings(), preview=preview, size=size)
    assert (job["width"], job["height"]) == expected


@pytest.mark.parametrize("size", [(3840, 2160), (2160, 3840), (4096, 2160), (320, 320), (1280, 320)])
def test_valid_sizes(size):
    check_size(*size)


@pytest.mark.parametrize("size", [(0, 0), (-1920, 1080), (1921, 1080), (318, 318), (4098, 2160), (3840, 3840),
                                  (4096, 320)])
def test_invalid_sizes(size):
    with pytest.raises(ValueError):
        check_size(*size)


@pytest.mark.parametrize("fps,preview,expected", [
    (30, False, 30), (60, False, 60), (120, False, 120), (120, True, 30), (24, True, 24), (None, False, 30)])
def test_fps(fps, preview, expected):
    job = prepare(load("fra-sin.csv"), Settings(), preview=preview, fps=fps)
    assert job["fps"] == expected
    assert job["frames"] == len(job["progress"]) == round(job["duration_s"] * expected) + expected + 4 * expected


@pytest.mark.parametrize("fps", [0, -30, 121])
def test_invalid_fps(fps):
    with pytest.raises(ValueError):
        check_fps(fps)


def test_env_example_in_sync(monkeypatch):
    text = (SAMPLES.parent / ".env.example").read_text()
    default = Settings(), WorkerSettings()
    for line in text.splitlines():
        if "=" in line and not line.startswith("#"):
            monkeypatch.setenv(*line.split("=", 1))
    assert (Settings(), WorkerSettings()) == default


def test_same_flight():
    csv, kml = load("cgn-pmi.csv"), load("cgn-pmi.kml")
    assert same_flight(csv, kml)
    assert not same_flight(load("fra-sin.csv"), kml)
    assert not same_flight(parse_kml(fr24_kml()), parse_kml(fr24_kml(start=5)))  # same route, other time
    no_time = Track(csv.t - csv.t[0], csv.lat, csv.lon, csv.alt_m)
    assert same_flight(no_time, kml)


def test_airports():
    data = fr24_kml()
    assert prepare(parse_kml(data), Settings(), info=parse_kml_info(data))["airports"] == [
        {"code": "FRA", "city": describe("FRA", "Frankfurt")["city"], "country": "de"},
        {"code": "DFW", "city": "Dallas", "country": "us"}]
    assert prepare(parse_kml(data), Settings())["airports"] == []
    data = fr24_kml(airports=("MUC", "MUC"))
    assert [airport["code"] for airport in prepare(parse_kml(data), Settings(), info=parse_kml_info(data))["airports"]] == ["MUC"]


def test_plane_ends_up_in_the_job():
    assert prepare(load("cgn-pmi.csv"), Settings())["plane"] == {"model": "a320", "livery": "lufthansa"}
    job = prepare(load("cgn-pmi.csv"), Settings(), plane=("citation", "white-red"))
    assert job["plane"] == {"model": "citation", "livery": "white-red"}


def test_short_flights_are_drawn_lower():
    def height(lat) -> float:
        track = Track(np.arange(3) * 600.0, np.array(lat, float), np.full(3, 8.0), np.array([0, 1e4, 0], float))
        return float(np.linalg.norm(prepare(track, Settings())["points"], axis=1).max() - 1)

    assert height([50, 51, 52]) < 0.15 * 223 / 6371
    assert height([20, 35, 50]) == pytest.approx(20 * 1e4 / 6_371_000, rel=0.1)
