"""Country and German city name of airports, from the tables built by scripts/build_airports.py."""
from __future__ import annotations

import csv
import unicodedata
from functools import lru_cache
from pathlib import Path

MAX_NAME = 30


@lru_cache
def _table(name: str) -> dict[tuple[str, ...], str]:
    """The last column by all columns before it."""
    with (Path(__file__).parent / name).open(encoding="utf-8", newline="") as file:
        return {tuple(row[:-1]): row[-1] for row in list(csv.reader(file))[1:]}


def fold(name: str) -> str:
    """Without accents, as Flightradar24 writes city names: 'Düsseldorf' -> 'Dusseldorf'."""
    return "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))


def describe(code: str, city: str = "") -> dict[str, str]:
    """What the pin at an airport shows. `city` is the English name from the KML; country is "" if unknown."""
    country = _table("airports.csv").get((code,), "")
    city = _table("city_names.csv").get((country, fold(city)), city)
    if len(city) > MAX_NAME:
        city = city[:MAX_NAME - 1].rstrip() + "…"
    return {"code": code, "city": city, "country": country.lower()}
