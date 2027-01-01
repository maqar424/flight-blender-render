import sys
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.parse import Track, parse_file
from app.prep import prepare

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "render"))
from camera import camera_path, label_boxes, label_margin, project, visible  # noqa: E402

ASPECTS = [16 / 9, 9 / 16, 1, 4, 1 / 4]


def route(lat, lon) -> Track:
    return Track(np.arange(len(lat)) * 3600.0, np.array(lat, float), np.array(lon, float), np.full(len(lat), 1e4))


CASES = {
    "fra-sin": lambda: parse_file("a.csv", (ROOT / "samples/fra-sin.csv").read_bytes()),
    "cgn-pmi": lambda: parse_file("a.csv", (ROOT / "samples/cgn-pmi.csv").read_bytes()),
    "pacific": lambda: route([35.5, 45, 33.9], [139.8, -170, -118.4]),
    "polar": lambda: route([25.3, 70, 88, 70, 33.9], [55.4, 55, 60, -120, -118.4]),
    "short": lambda: route([50, 50.2], [8, 8.2]),
    "hop": lambda: route([40.75, 40.60, 40.64], [-74.0, -74.0, -73.78]),
}


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("name", CASES)
def test_camera_keeps_plane_and_final_route_in_frame(name, aspect):
    job = prepare(CASES[name](), Settings())
    points, progress = np.array(job["points"]), np.array(job["progress"])
    views = camera_path(points, progress, aspect)
    assert len(views) == job["frames"]
    for view, p in zip(views, progress):
        plane = points[round(p * (len(points) - 1))][None]
        assert np.abs(project(view, plane, aspect)).max() < 0.85
        assert visible(view, plane).all()
    assert np.abs(project(views[-1], points, aspect)).max() < 0.85
    assert visible(views[-1], points).all()
    # No sudden jumps or rolls between frames.
    turn = [np.arccos(np.clip(a.up.dot(b.up), -1, 1)) for a, b in zip(views, views[1:])]
    assert np.degrees(max(turn)) < 4
    move = [np.linalg.norm(b.position - a.position) / a.dist for a, b in zip(views, views[1:])]
    assert max(move) < 0.06


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("name", CASES)
def test_labels_are_inside_the_final_image_and_apart(name, aspect):
    points = np.array(prepare(CASES[name](), Settings())["points"])
    view = camera_path(points, np.array([0.0, 1.0]), aspect, label_margin(aspect))[-1]
    offsets, half = label_boxes(view, points, aspect)
    centres = project(view, points[[0, -1]], aspect) + offsets
    assert (np.abs(centres) + half < 1).all()
    assert (np.abs(centres[0] - centres[1]) > 2 * half).any()
