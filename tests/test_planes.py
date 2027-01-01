from pathlib import Path

import numpy as np
import pytest

from render.planes import PLANES, build, catalog, choose

ALL = [(model, livery) for model, plane in PLANES.items() for livery in plane.liveries]
PREVIEWS = Path(__file__).parent.parent / "app/static/planes"


def test_five_models_with_three_liveries_each():
    assert len(PLANES) == 5
    assert all(len(plane["liveries"]) == 3 for plane in catalog())


@pytest.mark.parametrize("model,livery", ALL)
def test_mesh(model, livery):
    vertices, faces, colors = build(model, livery)
    assert np.isfinite(vertices).all() and np.isfinite(colors).all()
    assert vertices.shape == colors.shape and 0 <= colors.min() and colors.max() <= 1
    assert faces.min() == 0 and faces.max() == len(vertices) - 1
    size = np.ptp(vertices, axis=0)
    assert max(size[:2]) == pytest.approx(2) and min(size[:2]) > 1.5  # all fill about the same space
    assert vertices[:, 0].min() == pytest.approx(-vertices[:, 0].max())
    tail = vertices[vertices[:, 2] > 0.9 * vertices[:, 2].max()]
    assert tail[:, 1].max() < -0.5  # the fin is at the back, so the nose is +Y


@pytest.mark.parametrize("model", PLANES)
def test_liveries_differ(model):
    colors = [build(model, livery)[2] for livery in PLANES[model].liveries]
    for a, b in ((0, 1), (0, 2), (1, 2)):
        assert np.mean(np.abs(colors[a] - colors[b]).max(axis=1) > 0.1) > 0.05


def test_every_variant_has_a_preview():
    assert {file.name for file in PREVIEWS.iterdir()} == {f"{model}-{livery}.webp" for model, livery in ALL}


def test_choose():
    assert choose() == ("a320", "lufthansa")
    assert choose("citation") == ("citation", "white-red")
    assert choose("b747-8", "korean-air") == ("b747-8", "korean-air")
    with pytest.raises(ValueError, match="Unbekanntes Flugzeug"):
        choose("concorde")
    with pytest.raises(ValueError, match="Unbekannte Lackierung für Cessna Citation"):
        choose("citation", "lufthansa")
