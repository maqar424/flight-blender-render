# CLAUDE.md – Flight Render Container (Proof of Concept)

Dieses Repo baut zwei Docker-Container: eine Website, die Flugdaten von Flightradar24 (CSV/KML) per Upload annimmt, und einen
Renderer, der daraus mit Blender (headless, GPU) ein kurzes MP4 macht: Erde mit Blue-Marble-Textur, wachsende
Flugroute, Flugzeug folgt der Route, einfache Kamerafahrt.

**Es ist ein Prototyp.** Funktion vor Schönheit, kleiner Scope, keine Nutzerverwaltung, keine Datenbank.

## Zielumgebung

- **Website:** Heimserver, immer an, **ohne GPU**. Dort wird nie gerendert, und sie soll wenig Speicher belegen.
- **Renderer:** Intel i5-9600K (6 Kerne, **kein** Hyper-Threading), 32 GB RAM, NVIDIA RTX 2070 Super (8 GB VRAM, Turing, OptiX-fähig),
  darf jederzeit aus sein. Später vielleicht auch eine Cloud-VM mit GPU, dann nur über VPN.
- Darauf Proxmox VE mit einer Ubuntu-24.04-VM: 5 vCPU, 24 GB RAM (siehe `SETUP-VM.md`). Claude Code und Docker laufen **in der VM**.
- GPU per Passthrough in der VM, NVIDIA-Treiber in der VM, Docker + NVIDIA Container Toolkit
- Blender: **5.2 LTS** (Support bis Juli 2028), 4.5 LTS als Fallback. 5.3 ist neuer, aber keine LTS. Version als Build-Arg (Default
  `5.2.6`, neueste am 1.1.2027), nicht hart verdrahten.
- Budget: nur **ein** Auftrag gleichzeitig pro Renderer, ffmpeg erst nach dem Rendern. Die 8 GB VRAM dürfen voll genutzt werden
  (Langstrecke in 4K: etwa 6,5 GB).
- Start auf jedem Rechner: `docker compose up -d --build`. Was dort läuft (Website, Renderer oder beides), steht in dessen `.env`
  (`COMPOSE_FILE`, `COMPOSE_PROFILES`, `SERVER_URL`). Ohne `.env` startet nur die Website auf `http://<ip>:8000`.

## Architektur

```
Browser ──upload──▶ Website: FastAPI (app/)                      Renderer (worker/)
                     ├─ parse (CSV/KML → t, lat, lon, alt_m)      fragt alle 3 s nach Arbeit
                     ├─ prep  (Cleanup, Glättung, Resampling,
                     │         Dauer berechnen) → job.json ─────▶ texture (Erdtextur zuschneiden)
                     └─ Warteschlange ◀── Fortschritt, Log, Bild  render  (blender -b --python render/scene.py -- job.json)
Browser ◀─download── /jobs/{id}/video.mp4 ◀────────── MP4 ─────── encode  (ffmpeg PNG-Frames → H.264 MP4)
```

- Ein Job = ein Ordner unter `/data/jobs/<uuid>/` auf der Website (Upload, job.json, status.json, video.mp4, log.txt). Der Renderer
  arbeitet in einem temporären Ordner in seinem Container.
- Status per Polling: `GET /jobs/{id}` → `{state: queued|rendering|encoding|done|error, progress, message, worker}`. Fehler in den
  Flugdaten meldet schon `POST /jobs`.
- `job.json` beschreibt **nur das Video** und nichts vom Rechner. Was von der Hardware abhängt (Engine, Samples, Sternkarte, Kacheln),
  ergänzt der Renderer in seiner Kopie. Bei inkompatiblen Änderungen an `job.json` oder am Protokoll `FORMAT` in `app/config.py` erhöhen.
- Blender bekommt **nur** die vorverarbeitete `job.json` (Punkte in Weltkoordinaten + Parameter). Kein Parsing in bpy.

### Verbindung zwischen Website und Renderer

- Der Renderer fragt immer die Website, nie umgekehrt. Er braucht nur `SERVER_URL`, keinen offenen Port und keinen gemeinsamen Ordner.
- Endpunkte in `app/workers.py`: `POST /worker/claim` (Auftrag oder 204, zugleich Lebenszeichen), `POST /worker/jobs/{id}/progress`,
  `PUT …/frame.jpg`, `PUT …/video.mp4`, `POST …/error`. 409 = der Auftrag gehört dem Renderer nicht mehr, dann bricht er ab.
- `GET /workers` listet für die Seite, wer in den letzten 15 s da war. Nach 60 s Stille geht ein Auftrag zurück in die Warteschlange, beim
  zweiten Mal wird er zum Fehler. Ohne Renderer wartet er unbegrenzt.
- Neustart der Website: Aufträge bleiben erhalten, Renderer rendern weiter und liefern nach. Ist die Website weg, versuchen sie es immer wieder.
- Mehrere Renderer sind erlaubt, jeder hat einen Auftrag. Bei „Automatisch“ bekommt einer ohne GPU nur Arbeit, wenn keiner mit GPU da ist.
- `WORKER_TOKEN` ist optional. Ist er gesetzt, muss der Renderer ihn mitschicken.

## Verzeichnisstruktur (Soll)

```
.
├── CLAUDE.md
├── Dockerfile           # zwei Ziele: web und render
├── docker-compose.yml   # Website
├── docker-compose.render.yml # Renderer, Profile gpu und cpu
├── app/                 # Website
│   ├── config.py        # Env-Variablen der Website mit Defaults (siehe .env.example), FORMAT
│   ├── main.py          # FastAPI: Upload-Seite, Job-API, Download
│   ├── parse.py         # FR24 CSV + KML Parser
│   ├── prep.py          # Glättung, Resampling, Kugelkoordinaten, Dauerberechnung
│   ├── airports.py      # Land und deutscher Stadtname zu einem Flughafen
│   ├── jobs.py          # Aufträge, Warteschlange, wer rendert was
│   ├── workers.py       # Endpunkte für die Renderer
│   ├── background.py    # kleine Texturen und grobe Flugzeugmodelle für den Seitenhintergrund
│   └── static/          # index.html, background.js (WebGL), Favicon, Vorschaubilder
├── worker/              # Renderer
│   ├── config.py        # Env-Variablen des Renderers mit Defaults
│   ├── main.py          # Schleife: Auftrag holen, rendern, abliefern
│   ├── website.py       # HTTP-Verbindung zur Website
│   ├── blender.py       # Blender-Aufruf, Hardware erkennen
│   ├── pipeline.py      # ein Auftrag: Textur, Blender, ffmpeg
│   ├── texture.py       # Erdtextur pro Job aus den NASA-Dateien zuschneiden
│   └── still.py         # einzelnes Testbild
├── render/              # läuft in Blender; camera.py und planes.py nutzen auch Website und Renderer
│   ├── scene.py         # bpy-Skript: Szene bauen, animieren, Frames rendern
│   ├── planes.py        # Flugzeugmodelle und Lackierungen (ohne bpy)
│   └── plane_previews.py # Vorschaubilder für das Formular
├── scripts/
│   ├── check_host.sh    # schon vorhanden: prüft VM, GPU, Docker
│   ├── fetch_texture.py # Blue Marble und Sternkarte laden
│   └── gpu_check.sh     # nvidia-smi + Blender-GPU-Test im Container
├── samples/             # Test-CSV (FRA–SIN, CGN–PMI)
└── tests/               # pytest ohne Blender, Website und Renderer auch zusammen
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
- **Ohne GPU:** EEVEE in Software (llvmpipe). Das ist mindestens doppelt so schnell wie Cycles auf der CPU und sieht aus wie auf der GPU.
- **Hardware:** Der Renderer fragt beim Start mit `--probe`, womit Blender rendern würde, und meldet das der Website. War dabei eine GPU
  da und fehlt sie später, bricht der Auftrag ab, statt unbemerkt auf der CPU zu laufen.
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
- Wenn EEVEE trotz GPU keinen GPU-Kontext bekommt (Fehler wie „Unable to open a display“ / Software-Rendering mit llvmpipe):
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
- `worker/texture.py` schneidet pro Job nur die sichtbaren Kacheln (15°) zu: mindestens 2 Texturpixel pro Videopixel, sonst exakte Kopie der
  Vorlage. Kein zweites JPEG, kein Qualitätsverlust. Obergrenze `EARTH_VRAM_MB` (leer = aus dem Grafikspeicher, 3500 bei 8 GB).
- Textur **nicht ins Image backen**, sondern beim ersten Start in ein Volume `./assets` laden (Image bleibt klein, Download einmalig).
  Website (für den Hintergrund) und Renderer laden sie jeweils selbst; auf demselben Rechner teilen sie sich den Ordner.
- Credit „NASA Visible Earth / Blue Marble“ im Frontend-Footer.

## Docker

- Ein `Dockerfile` mit den Zielen `web` (Python, ffmpeg nur für die Sternkarte) und `render` (dazu Blender). Jeder Rechner baut nur sein Ziel.
- Base: `ubuntu:24.04`. Ein CUDA-Image ist nicht nötig: Blender bringt seine Kernel mit, die Treiber-Bibliotheken reicht das
  NVIDIA Container Toolkit durch. Blender als offizielles Linux-Tarball von download.blender.org
  (Version per `ARG BLENDER_VERSION`), dazu: `ca-certificates xz-utils ffmpeg python3 python3-venv libegl1 libgl1 libglvnd0 libxi6 libxxf86vm1 libxfixes3
  libxrender1 libxkbcommon0 libsm6 libice6`.
- Python-Pakete in ein venv `/opt/venv` (Ubuntu 24.04 blockiert `pip` ins System-Python; nicht ins Blender-Python). Website
  (`requirements.txt`): `fastapi uvicorn[standard] python-multipart numpy scipy lxml pillow`, Renderer (`worker/requirements.txt`): nur `numpy pillow`.
- `docker-compose.yml`: Service `web`, Volumes `./data:/data`, `./assets:/assets`, Port 8000.
- `docker-compose.render.yml`: Services `render-gpu` (Profil `gpu`) mit GPU-Reservierung
  (`deploy.resources.reservations.devices: [{driver: nvidia, count: all, capabilities: [gpu]}]`) und `render-cpu` (Profil `cpu`) ohne, denn
  mit Reservierung startet der Container auf einem Rechner ohne GPU nicht. Env `NVIDIA_DRIVER_CAPABILITIES=all`, Volume `./assets:/assets`.
- Container mit `user: "${PUID:-1000}:${PGID:-1000}"` laufen lassen, sonst gehören `data/` und `assets/` root. `HOME` auf ein beschreibbares
  Verzeichnis setzen (Blender legt dort Shader-Cache und Config ab).
- Nur im Heimnetz betreiben, es gibt keine Anmeldung. Upload-Größe begrenzen (`MAX_UPLOAD_MB`), XML ohne externe Entities parsen.

## Frontend

- Eine statische Seite: Datei-Upload (CSV/KML), optional Felder „Titel“ und „Qualität (Preview/Full)“, Button „Rendern“.
  Darunter die verbundenen Renderer mit Hardware und Zustand; eine Auswahl erscheint nur bei mehreren.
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

- Python 3.10+, Typ-Hints, kleine Module. Konfiguration über Env-Variablen mit Defaults in `app/config.py` und `worker/config.py`;
  Namen und Defaults stehen in `.env.example`, beides synchron halten. Die Website muss auch **ohne** `.env` starten.
- `worker/` benutzt von `app/` nur `config.py`, damit der Renderer ohne FastAPI, scipy und lxml auskommt.
- Mit Kolja Deutsch sprechen. Code, Bezeichner und Commits auf Englisch.
- Am VM-System (apt, Treiber, Docker-Konfiguration) nichts ohne Rückfrage ändern.
- `parse.py` und `prep.py` ohne Blender-Abhängigkeit → mit pytest testbar (`tests/`), die Samples aus `samples/` benutzen.
- Fehler sauber in `log.txt` des Jobs und im Status-JSON zurückgeben (inkl. letzter 50 Zeilen Blender-Output). Was die Verbindung angeht,
  steht im Log des Renderer-Containers, mit Grund und einem Hinweis, was zu tun ist.
- Nichts überengineeren: keine Auth, kein Celery/Redis, keine DB.
