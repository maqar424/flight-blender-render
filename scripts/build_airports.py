#!/usr/bin/env python3
"""Rebuild app/airports.csv, app/city_names.csv and render/flags/ from public data. Only needed for an update.

Countries of airports: OurAirports (public domain). German city names: Wikidata (CC0). Flags: flagcdn.com (public domain).
"""
from __future__ import annotations

import csv
import io
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.airports import fold  # noqa: E402

AIRPORTS = "https://davidmegginson.github.io/ourairports-data/airports.csv"
FLAGS = "https://flagcdn.com/w320.zip"
WIKIDATA = "https://query.wikidata.org/sparql?query="
CITIES = """SELECT DISTINCT ?iata ?city ?cityLabel WHERE { ?airport wdt:P238 ?iata; wdt:P931 ?city.
  SERVICE wikibase:label { bd:serviceParam wikibase:language "%s". } }"""
TYPES = ["large_airport", "medium_airport", "small_airport", "seaplane_base", "heliport", "closed"]


def download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (data download)", "Accept": "text/csv, */*"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return response.read()
        except urllib.error.HTTPError as exc:  # Wikidata limits the number of queries
            if attempt == 4 or exc.code not in (429, 500, 502, 503, 504):
                raise
            wait = exc.headers.get("Retry-After", "")
            wait = max(65, int(wait) if wait.isdigit() else 0)
            print(f"HTTP {exc.code}, next try in {wait} s", flush=True)
            time.sleep(wait)
    raise AssertionError


def city_names(language: str) -> dict[tuple[str, str], str]:
    """(airport code, city id) -> name of the city the airport serves."""
    rows = csv.DictReader(io.StringIO(download(WIKIDATA + urllib.parse.quote(CITIES % language)).decode("utf-8")))
    return {(row["iata"], row["city"]): row["cityLabel"] for row in rows if not re.fullmatch(r"Q\d+", row["cityLabel"])}


def is_translation(english: str, german: str) -> bool:
    """False for longer or shorter forms of the same name ('Frankfurt am Main') and for descriptions."""
    a, b = (set(re.findall(r"\w+", fold(name).casefold())) for name in (english, german))
    return german != english and not (a < b or b < a) and not re.search(r"[\d()]", german) and len(german) <= 30


def write(path: Path, header: list[str], rows: list[tuple]) -> None:
    with path.open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerows([header, *rows])
    print(f"{path.relative_to(ROOT)}: {len(rows)} rows")


def main() -> None:
    best: dict[str, tuple] = {}
    for row in csv.DictReader(io.StringIO(download(AIRPORTS).decode("utf-8"))):
        code = row["iata_code"]
        if re.fullmatch("[A-Z]{3}", code) and row["type"] in TYPES:
            rank = (row["scheduled_service"] != "yes", TYPES.index(row["type"]))
            if code not in best or rank < best[code][0]:
                best[code] = (rank, row["iso_country"])
    write(ROOT / "app/airports.csv", ["iata", "country"], sorted((code, country) for code, (_, country) in best.items()))

    english, german = city_names("en"), city_names("de")
    names: dict[tuple[str, str], set[str]] = {}
    for (code, city), name in english.items():
        if code in best and (code, city) in german:
            names.setdefault((best[code][1], fold(name)), set()).add(german[code, city])
    write(ROOT / "app/city_names.csv", ["country", "en", "de"],
          sorted((*key, *german) for key, german in names.items() if len(german) == 1 and is_translation(key[1], *german)))

    folder = ROOT / "render/flags"
    folder.mkdir(exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(download(FLAGS))) as archive:
        flags = [name for name in archive.namelist() if re.fullmatch("[a-z]{2}[.]png", name)]
        for name in flags:
            (folder / name).write_bytes(archive.read(name))
    print(f"render/flags: {len(flags)} files")


if __name__ == "__main__":
    main()
