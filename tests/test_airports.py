import csv
from pathlib import Path

import pytest

from app.airports import describe

ROOT = Path(__file__).parent.parent


@pytest.mark.parametrize("code,city,expected,country", [
    ("MUC", "Munich", "München", "de"), ("DUS", "Dusseldorf", "Düsseldorf", "de"), ("CGN", "Cologne", "Köln", "de"),
    ("BRU", "Brussels", "Brüssel", "be"), ("MXP", "Milan", "Mailand", "it"), ("ZRH", "Zurich", "Zürich", "ch"),
    ("DFW", "Dallas", "Dallas", "us"), ("LHR", "London", "London", "gb"), ("DFW", "", "", "us"),
    ("PMI", "Palma de Mallorca", "Palma de Mallorca", "es"), ("FRA", "Frankfurt", "Frankfurt", "de"), ("ANR", "Antwerp", "Antwerpen", "be"),
    ("ELT", "El Tor", "El Tor", "eg"),
])
def test_describe(code, city, expected, country):
    assert describe(code, city) == {"code": code, "city": expected, "country": country}


def test_unknown_airport_and_long_name():
    assert describe("QQQ", "Nowhere") == {"code": "QQQ", "city": "Nowhere", "country": ""}
    assert describe("QQQ", "x" * 99)["city"] == "x" * 29 + "…"


def test_every_country_has_a_flag():
    with (ROOT / "app/airports.csv").open(encoding="utf-8") as file:
        countries = {row["country"].lower() for row in csv.DictReader(file)}
    missing = {country for country in countries if not (ROOT / f"render/flags/{country}.png").is_file()}
    assert missing <= {"xp"}  # Paracel Islands, no country code of their own
