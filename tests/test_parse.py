from pathlib import Path

import numpy as np
import pytest

from app.parse import ParseError, parse_csv, parse_file, parse_kml, parse_kml_info
from kml import fr24_kml

SAMPLES = Path(__file__).parent.parent / "samples"
HEAD = b"Timestamp,UTC,Callsign,Position,Altitude,Speed,Direction\n"


def kml(body: str) -> bytes:
    return ('<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2" '
            f'xmlns:gx="http://www.google.com/kml/ext/2.2"><Document>{body}</Document></kml>').encode()


def test_sample_csv():
    track = parse_file("fra-sin.CSV", (SAMPLES / "fra-sin.csv").read_bytes())
    assert len(track) == 400
    assert (track.lat[0], track.lon[0]) == (50.0379, 8.5622)
    assert track.alt_m[1] == pytest.approx(1150 * 0.3048)


def test_sample_kml_matches_csv():
    a = parse_file("x.kml", (SAMPLES / "cgn-pmi.kml").read_bytes())
    b = parse_file("x.csv", (SAMPLES / "cgn-pmi.csv").read_bytes())
    for name in ("t", "lat", "lon"):
        np.testing.assert_allclose(getattr(a, name), getattr(b, name))
    np.testing.assert_allclose(a.alt_m, b.alt_m, atol=0.1)


def test_separate_columns_any_case_and_broken_lines():
    track = parse_csv(b"\xef\xbb\xbfTIMESTAMP,latitude,LONGITUDE,altitude\n1,50,8,100\nbroken\n2,51,9,\n")
    assert track.lat.tolist() == [50, 51] and track.alt_m[1] == 0


@pytest.mark.parametrize("name,data", [
    ("a.csv", b""), ("a.csv", HEAD), ("a.csv", b"foo,bar\n1,2\n"), ("a.csv", b"\x00\xff\x00"),
    ("a.kml", b"<kml"), ("a.kml", kml("")), ("a.txt", b"hello"),
    ("a.kml", kml("<Placemark><LineString><coordinates>a,b c,d</coordinates></LineString></Placemark>")),
])
def test_bad_files(name, data):
    with pytest.raises(ParseError):
        parse_file(name, data)


def test_kml_linestring_derives_time():
    track = parse_kml(kml("<Placemark><LineString><coordinates>8,50,0 9,50,1000\n11,50,2000"
                          "</coordinates></LineString></Placemark>"))
    assert track.lon.tolist() == [8, 9, 11] and track.alt_m[2] == 2000
    steps = np.diff(track.t)
    assert steps[1] == pytest.approx(2 * steps[0], rel=0.01)


def test_kml_timestamped_points():
    mark = ("<Placemark><TimeStamp><when>2024-12-05T09:0{0}:00+00:00</when></TimeStamp>"
            "<Point><coordinates>{0},50,300</coordinates></Point></Placemark>")
    track = parse_kml(kml(mark.format(1) + mark.format(2)))
    assert track.lon.tolist() == [1, 2] and track.t[1] - track.t[0] == 60


def test_kml_external_entity_is_not_read(tmp_path):
    secret = tmp_path / "s"
    secret.write_text("8,50,0 9,51,0")
    data = (f'<!DOCTYPE k [<!ENTITY x SYSTEM "file://{secret}">]><kml><LineString><coordinates>&x;'
            "</coordinates></LineString></kml>").encode()
    with pytest.raises(ParseError):
        parse_kml(data)


def test_kml_flight_info():
    info = parse_kml_info(fr24_kml())
    assert (info.flight, info.origin, info.destination) == ("AA71", "FRA", "DFW")
    assert info.title == "AA71 FRA–DFW"
    assert len(parse_kml(fr24_kml())) == 3


@pytest.mark.parametrize("name,airports,title", [
    ("-/N92N", ("FRA", "CGN"), "N92N FRA–CGN"), ("", ("FRA", "CGN"), "FRA–CGN"),
    ("AA71/AAL71", ("FRA",), "AA71"), ("&lt;b&gt;x", (), ""),
])
def test_kml_incomplete_flight_info(name, airports, title):
    assert parse_kml_info(fr24_kml(name, airports)).title == title


def test_kml_without_header_has_no_info():
    assert parse_kml_info((SAMPLES / "cgn-pmi.kml").read_bytes()).title == ""
