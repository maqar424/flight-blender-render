# CLAUDE.md – Flight Render Container (Proof of Concept)

Dieses Repo baut einen Docker-Container, der Flugdaten von Flightradar24 (CSV/KML) per Web-Upload annimmt
und daraus mit Blender (headless, GPU) ein kurzes MP4 rendert: Erde mit Blue-Marble-Textur, wachsende
Flugroute, Flugzeug folgt der Route, einfache Kamerafahrt.

**Es ist ein Prototyp.** Funktion vor Schönheit, kleiner Scope, keine Nutzerverwaltung, keine Datenbank.

## Zielumgebung

- Physischer Rechner: Intel i5-9600K (6 Kerne, **kein** Hyper-Threading), 32 GB RAM, NVIDIA RTX 2070 Super (8 GB VRAM, Turing, OptiX-fähig)
- Darauf Proxmox VE mit einer Ubuntu-24.04-VM: 5 vCPU, 24 GB RAM (siehe `SETUP-VM.md`). Claude Code und Docker laufen **in der VM**.
- GPU per Passthrough in der VM, NVIDIA-Treiber in der VM, Docker + NVIDIA Container Toolkit
- Blender: **5.2 LTS** (Support bis Juli 2028), 4.5 LTS als Fallback. 5.3 ist neuer, aber keine LTS. Version als Build-Arg (Default
  `5.2.6`, neueste am 1.1.2027), nicht hart verdrahten.
- Budget: nur **ein** Render-Job gleichzeitig, ffmpeg erst nach dem Rendern. Die 8 GB VRAM dürfen voll genutzt werden
  (Langstrecke in 4K: etwa 6,5 GB).
- Start: `docker compose up --build` → Web-UI auf `http://<vm-ip>:8000`

## Architektur

```
Browser ──upload──▶ FastAPI (app/)
                     ├─ parse  (CSV/KML → DataFrame: t, lat, lon, alt_m)
                     ├─ prep   (Cleanup, Glättung, Resampling, Dauer berechnen) → job.json
                     ├─ render (subprocess: blender -b --python render/scene.py -- job.json)
                     └─ encode (ffmpeg PNG-Frames → H.264 MP4)
Browser ◀─download── /jobs/{id}/video.mp4
```

- Ein Job = ein Ordner unter `/data/jobs/<uuid>/` (Upload, job.json, frames/, video.mp4, log.txt).
- Jobs laufen nacheinander (eine GPU): einfache `asyncio.Queue` bzw. ein Worker-Thread reicht.
- Status per Polling: `GET /jobs/{id}` → `{state: queued|parsing|rendering|encoding|done|error, progress, message}`.
- Blender bekommt **nur** die vorverarbeitete `job.json` (Punkte in Weltkoordinaten + Parameter). Kein Parsing in bpy.

## Verzeichnisstruktur (Soll)

```
.
├── CLAUDE.md
├── Dockerfile
├── docker-compose.yml
├── app/
│   ├── config.py        # Env-Variablen mit Defaults (siehe .env.example)
│   ├── main.py          # FastAPI: Upload-Seite, Job-API, Download
│   ├── parse.py         # FR24 CSV + KML Parser
│   ├── prep.py          # Glättung, Resampling, Kugelkoordinaten, Dauerberechnung
│   ├── texture.py       # Erdtextur pro Job aus den NASA-Dateien zuschneiden
│   ├── airports.py      # Land und deutscher Stadtname zu einem Flughafen
│   ├── jobs.py          # Queue, Worker, Blender/ffmpeg-Aufrufe
│   ├── background.py    # kleine Texturen und grobe Flugzeugmodelle für den Seitenhintergrund
│   └── static/          # index.html, background.js (WebGL), Favicon, Vorschaubilder
├── render/
│   ├── scene.py         # bpy-Skript: Szene bauen, animieren, Frames rendern
│   ├── planes.py        # Flugzeugmodelle und Lackierungen (ohne bpy)
│   └── plane_previews.py # Vorschaubilder für das Formular
├── scripts/
│   ├── check_host.sh    # schon vorhanden: prüft VM, GPU, Docker
│   ├── fetch_texture.py # Blue Marble und Sternkarte laden
│   └── gpu_check.sh     # nvidia-smi + Blender-GPU-Test im Container
├── samples/             # Test-CSV (FRA–SIN, CGN–PMI)
└── tests/               # pytest für parse/prep (ohne Blender)
```

## Datenformat Flightradar24

CSV-Export (Spalten, Kopfzeile vorhanden):
```
Timestamp,UTC,Callsign,Position,Altitude,Speed,Direction
1733389200,2024-12-05T09:00:00Z,DLH778,"50.0379,8.5622",0,0,250
```
- `Timestamp`: Unix-Sekunden. `Position`: **ein** gequotetes Feld `"lat,lon"`. `Altitude`: Fuß. `Speed`: Knoten.
- Parser tolerant bauen: Spaltennamen case-insensitive, alternativ getrennte `Latitude`/`Longitude`-Spalten akzeptieren.
- KML: `<gx:Track>` (when + gx:coord "lon lat alt") **oder** `<LineString><coordinates>`; Höhe in KML ist Meter.
  Ohne Zeitstempel: Zeit aus kumulierter Distanz ableiten.

## Verarbeitungsregeln (prep.py)

1. Sortieren nach Zeit, Duplikate und Punkte mit 0/0-Koordinaten entfernen, Ausreißer (Sprung > 50 km zwischen
   aufeinanderfolgenden Punkten bei < 60 s Abstand) verwerfen.
2. Datumsgrenze: Längengrade vor dem Glätten **entwrappen** (`numpy.unwrap` in Radiant), sonst gibt es einen Strich quer über die Erde.
3. Glättung: Konvertierung in 3D-Einheitsvektoren, dann Savitzky-Golay oder gleitender Mittelwert, danach renormieren.
   Höhe separat glätten.
4. Resampling auf gleichmäßige Abstände entlang der Route (z. B. 500–2000 Punkte), damit die Animation gleichmäßig läuft
   (Zeit des echten Flugs ist egal, Bewegung soll ruhig sein; optional leichtes Ease-in/out am Anfang/Ende).
5. Kugelkoordinaten: Erdradius in Blender = 1.0. Position = Einheitsvektor × (1 + alt_m / 6_371_000 × **ALT_EXAGGERATION**).
   Default `ALT_EXAGGERATION = 20` (11 km Reiseflughöhe → ~3,5 % über der Oberfläche). Konfigurierbar.
   Auf kurzen Strecken begrenzt auf 15 % der Routenlänge (`MAX_STEEPNESS`), sonst steigt das Flugzeug wie eine Rakete.
6. Dauer: `great_circle_km = haversine(start, ende)` (bzw. Pfadlänge),
   `duration_s = clamp(10 * (dist_km / 10_260) ** DURATION_EXP, MIN_S, MAX_S)`
   mit Defaults `DURATION_EXP = 0.5`, `MIN_S = 4`, `MAX_S = 15`. Referenz: FRA–SIN ≈ 10 260 km → 10 s.
   CGN–PMI ≈ 1 300 km → ~4 s. Davor `START_HOLD_S = 1` s: Das Flugzeug steht, die Kamera fährt im Bogen heran.
   Danach `ZOOM_OUT_S = 4` s: Das Flugzeug steht, die Kamera zoomt auf den ganzen Globus heraus, Zoomgeschwindigkeit parabelförmig.
   Zum Schluss `HOLD_S = 0.5` s Standbild. Nur dieses nicht rendern, sondern in ffmpeg verlängern (`tpad=stop_mode=clone`).
7. `frames = round(START_HOLD_S * FPS) + round(duration_s * FPS) + round(ZOOM_OUT_S * FPS)`, Default `FPS = 30`.

## Blender-Szene (render/scene.py)

- Aufruf: `blender -b --factory-startup --python render/scene.py -- /data/jobs/<id>/job.json`
- Alles im Skript erzeugen (kein .blend-Template nötig).
- **Erde:** Kugel mit einem Material pro Texturkachel (`job["earth"]`, siehe „Textur“), smooth shading. Keine Mipmaps verwenden, die machen die
  Erde sichtbar weicher. Achtung Mapping: Längengrad-Offset prüfen (lon=0 muss bei Greenwich liegen)
  und mit einem Testpunkt (z. B. FRA 50.04 N, 8.56 E) verifizieren. Optional leichte Atmosphäre (zweite Kugel r=1.015, Fresnel-Emission blau).
- **Licht:** Sun-Lamp, grob aus Richtung der Kamera versetzt, damit die Route im Hellen liegt. Welt: NASA-Sternkarte
  (Deep Star Maps 2020), nur für die Kamera sichtbar.
- **Route:** Curve-Objekt (POLY) aus den Punkten, `bevel_depth` ~0.003, Emission-Material (z. B. Orange/Gelb).
  Wachsen per Keyframe auf `bevel_factor_end` 0 → 1 (`bevel_factor_mapping_end = 'SPLINE'`).
- **Flugzeug:** 5 Modelle mit je 3 Lackierungen aus `render/planes.py` (reines numpy, Farben als Vertex Colors), im Formular wählbar.
  Keine Logos. Vorschaubilder in `app/static/planes/` mit `render/plane_previews.py` erzeugen.
  Pro Frame Position aus den Punkten setzen und Ausrichtung entlang Tangente, „oben“ = Normale der Kugel (Keyframes setzen,
  kein Follow-Path-Constraint nötig – direkt keyframen ist robuster).
- **Fahnen:** An Start und Ziel ein Mast mit wehender Landesflagge, Stadt und IATA-Code (`job["airports"]`), als 3D-Objekte
  mit Schatten. Sie stecken senkrecht im Globus und sind unbewegt (kein Mitdrehen, Neigen oder Skalieren mit der Kamera), nur das
  Tuch weht. Alle Masten sind gleich hoch. Schild beidseitig beschriftet. Maße und Platzierung in `render/camera.py`, Flaggen in `render/flags/`,
  Tabellen in `app/` (`scripts/build_airports.py`).
- **Kamera:** Startet nah über dem Abflugort, folgt dem Flugzeug mit Abstand (Blick zur Erdmitte leicht versetzt),
  zoomt im Laufe des Flugs heraus, sodass bei der Landung die gesamte Route im Bild ist (Distanz aus Ausdehnung der Route ableiten),
  und danach auf den ganzen Globus.
  Kamerapfad glätten (Keyframes nur alle N Frames + Bezier), sonst ruckelt es.
- **Render:** Default EEVEE, 1920×1080, 30 fps, Ausgabe PNG-Sequenz nach `frames/`. Preview-Modus 1280×720 per Option.
  Engine-ID je nach Version prüfen (`'BLENDER_EEVEE'` vs. `'BLENDER_EEVEE_NEXT'` in 4.2–4.5) – zur Laufzeit gegen
  `bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items` abfragen.
- **Fallback:** Cycles mit OptiX (`cycles` Preferences → `compute_device_type = 'OPTIX'`, alle GPU-Devices aktivieren),
  niedrige Samples (32–64) + Denoiser. Umschaltbar per `RENDER_ENGINE=eevee|cycles`.
- **API-Änderungen in Blender 5.x** (ältere Beispiele im Netz laufen nicht mehr):
  - `action.fcurves` ist entfernt. F-Curves über `bpy_extras.anim_utils.action_ensure_channelbag_for_slot(action, slot)` → `channelbag.fcurves`.
    `obj.keyframe_insert(...)` bleibt der einfachste Weg.
  - Engine heißt wieder `'BLENDER_EEVEE'`.
  - Bei `image_settings` zuerst `media_type` setzen, dann `file_format`.
  - `material.use_nodes` / `world.use_nodes` sind deprecated, neue Materialien haben automatisch einen Node-Tree.
  - Im Zweifel: https://developer.blender.org/docs/release_notes/ bzw. im Container per `dir()`/`bl_rna` nachsehen.
- Fortschritt: pro Frame eine Zeile `FRAME n/N` auf stdout, die der Worker parst.

## Headless-GPU – wichtig

- EEVEE braucht einen OpenGL/Vulkan-Kontext. Headless im Container funktioniert über **EGL** des NVIDIA-Treibers.
  Dafür im Container: `NVIDIA_DRIVER_CAPABILITIES=all` (mind. `graphics,compute,utility,video`) und `libegl1`, `libglvnd0`, `libgl1`.
- Wenn EEVEE kein GPU-Kontext bekommt (Fehler wie „Unable to open a display“ / Software-Rendering mit llvmpipe):
  1) `--gpu-backend opengl` bzw. `vulkan` explizit probieren (Vulkan ist in 5.2 auf Linux noch nicht Standard), 2) als letzte Option Xvfb (läuft dann aber auf CPU → zu langsam),
  3) Cycles + OptiX nutzen (braucht nur CUDA/OptiX, kein Display). Cycles ist der garantierte Weg.
- `scripts/gpu_check.sh` muss prüfen: `nvidia-smi` im Container, Blender rendert 1 Testframe mit EEVEE und meldet das verwendete
  GPU-Backend/Renderer-String (nicht „llvmpipe“), Cycles listet ein OPTIX-Device.

## Textur

- Quelle: NASA Blue Marble Next Generation mit Topografie und Bathymetrie, Dezember (Ersatz: Juli), 8 Dateien mit je 21600×21600:
  `https://assets.science.nasa.gov/content/dam/science/esd/eo/images/bmng/bmng-topography-bathymetry/december/world.topo.bathy.200412.3x21600x21600.{A1–D2}.jpg`
- Übersichtsseite: https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/base-topography-bathymetry
  Die alten Links auf `eoimages.gsfc.nasa.gov` haben beim Test am 1.1.2027 nicht geantwortet.
- `fetch_texture.py` legt die Originale unverändert in `./assets/earth/` ab. Hinweis im README, wie man das manuell macht.
- `app/texture.py` schneidet pro Job nur die sichtbaren Kacheln (15°) zu: mindestens 2 Texturpixel pro Videopixel, sonst exakte Kopie der
  Vorlage. Kein zweites JPEG, kein Qualitätsverlust. Obergrenze `EARTH_VRAM_MB` (Default 3500).
- Textur **nicht ins Image backen**, sondern beim ersten Start in ein Volume `./assets` laden (Image bleibt klein, Download einmalig).
- Credit „NASA Visible Earth / Blue Marble“ im Frontend-Footer.

## Docker

- Base: `ubuntu:24.04`. Ein CUDA-Image ist nicht nötig: Blender bringt seine Kernel mit, die Treiber-Bibliotheken reicht das
  NVIDIA Container Toolkit durch. Blender als offizielles Linux-Tarball von download.blender.org
  (Version per `ARG BLENDER_VERSION`), dazu: `ca-certificates xz-utils ffmpeg python3 python3-venv libegl1 libgl1 libglvnd0 libxi6 libxxf86vm1 libxfixes3
  libxrender1 libxkbcommon0 libsm6 libice6`.
- Python-Pakete für die App in ein venv `/opt/venv` (Ubuntu 24.04 blockiert `pip` ins System-Python; nicht ins Blender-Python): `fastapi uvicorn[standard] python-multipart numpy scipy lxml pillow`.
- `docker-compose.yml`: GPU-Reservierung (`deploy.resources.reservations.devices: [{driver: nvidia, count: all, capabilities: [gpu]}]`),
  Env `NVIDIA_DRIVER_CAPABILITIES=all`, Volumes `./data:/data`, `./assets:/assets`, Port 8000.
- Container mit `user: "${PUID:-1000}:${PGID:-1000}"` laufen lassen, sonst gehören `data/` und `assets/` root. `HOME` auf ein beschreibbares
  Verzeichnis setzen (Blender legt dort Shader-Cache und Config ab).
- Nur im Heimnetz betreiben, es gibt keine Anmeldung. Upload-Größe begrenzen (`MAX_UPLOAD_MB`), XML ohne externe Entities parsen.

## Frontend

- Eine statische Seite: Datei-Upload (CSV/KML), optional Felder „Titel“ und „Qualität (Preview/Full)“, Button „Rendern“.
- Danach Fortschrittsanzeige (Polling alle 2 s) mit dem zuletzt gerenderten Bild (`GET /jobs/{id}/frame.jpg`, verkleinert), am Ende
  an derselben Stelle `<video>`-Player + Download-Link. Kein Framework nötig.
- Hintergrund: schlicht dunkel. Der Schalter „Weltraum“ (beim Laden immer aus) zeigt eine langsam drehende Erde vor Sternen
  (360°-Streifen der Sternkarte, zieht nahtlos in 90 min einmal herum), 15 Flugzeuge kreisen darum (`background.js`, reines WebGL 2
  ohne Bibliothek). Dezent halten. Fehlen WebGL oder die Texturen, geht der Schalter wieder aus.
- Flugzeuge dort: alle 5 Modelle in allen 3 Lackierungen, Größen nach den echten Maßen, aber abgeschwächt (`SIZE_EXP`). Zufällige
  Großkreise **im Bezugssystem der Erde**: Die Erddrehung trägt sie mit, wer nach Westen fliegt, steht im Bild fast still. Dahinter
  dezente Kondensstreifen, die verblassen (`TRAIL_LIFE`): einer je Triebwerk, sichtbar erst eine Spannweite dahinter
  (`TRAIL_GAP`), weil der Wasserdampf erst abkühlen muss, und danach laufen sie zu einem zusammen (`TRAIL_MERGED`).
  Lichter wie in echt:
  Rot/Grün/Weiß dauerhaft, weiße Strobes und rote Beacons blinken.
- Nur wenn der Weltraum an ist, gibt es den Schalter „Plane Spotting“: Er blendet alles außer dem Titel und sich selbst aus.

## Konventionen

- Python 3.10+, Typ-Hints, kleine Module. Konfiguration über Env-Variablen mit Defaults in einer `config.py`;
  Namen und Defaults stehen in `.env.example`, beides synchron halten. Der Start muss auch **ohne** `.env` klappen.
- Mit Kolja Deutsch sprechen. Code, Bezeichner und Commits auf Englisch.
- Am VM-System (apt, Treiber, Docker-Konfiguration) nichts ohne Rückfrage ändern.
- `parse.py` und `prep.py` ohne Blender-Abhängigkeit → mit pytest testbar (`tests/`), die Samples aus `samples/` benutzen.
- Fehler sauber in `log.txt` des Jobs und im Status-JSON zurückgeben (inkl. letzter 50 Zeilen Blender-Output).
- Nichts überengineeren: keine Auth, kein Celery/Redis, keine DB.
