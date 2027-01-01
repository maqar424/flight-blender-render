# Flight Render Container

Flugdaten von Flightradar24 (CSV/KML) hochladen, kurzes MP4 mit animierter Flugroute über der Erde herunterladen.
Gerendert wird mit Blender 5.2 LTS headless auf der GPU, alles in einem Docker-Container. Proof of Concept.

## Voraussetzungen

Linux mit NVIDIA-GPU, NVIDIA-Treiber, Docker mit Compose v2 und NVIDIA Container Toolkit.
Einrichtung: [SETUP-VM.md](SETUP-VM.md) (ohne Proxmox gelten nur die Abschnitte ab 4).

```bash
bash scripts/check_host.sh      # darf keinen FEHLER zeigen
```

## Start

```bash
docker compose up --build       # danach http://<ip>:8000
docker compose run --rm render bash scripts/gpu_check.sh   # optional: GPU im Container prüfen
```

Beim ersten Start lädt der Container die Erdtextur (30 MB) nach `./assets`. Klappt das nicht, ein beliebiges
Equirectangular-Bild (Seitenverhältnis 2:1, Längengrad 0 in der Mitte) als `assets/earth_8k.jpg` ablegen, z. B. von der
[NASA-Seite](https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/base-topography-bathymetry).

Jeder Job liegt unter `data/jobs/<id>/` (Upload, `job.json`, `log.txt`, `video.mp4`). Alte Jobs löscht niemand automatisch.

> Nur im Heimnetz betreiben: Es gibt keine Anmeldung.

## Konfiguration

Alle Variablen sind optional. `.env.example` nach `.env` kopieren und anpassen, danach `docker compose up -d`.

| Variable | Default | Bedeutung |
|---|---|---|
| `PORT` | 8000 | Port auf dem Host |
| `PUID`, `PGID` | 1000 | Nutzer, dem `data/` und `assets/` gehören |
| `MAX_UPLOAD_MB` | 20 | Maximale Upload-Größe |
| `RENDER_ENGINE` | eevee | `eevee` oder `cycles` (OptiX) |
| `GPU_BACKEND` | leer | `opengl` oder `vulkan` erzwingen |
| `ALLOW_CPU` | 0 | 1 = ohne GPU rendern, sehr langsam |
| `WIDTH`, `HEIGHT` | 1920, 1080 | Vorausgewählte Auflösung |
| `FPS` | 30 | Bilder pro Sekunde |
| `CYCLES_SAMPLES` | 48 | Samples pro Pixel, nur Cycles |
| `TEXTURE_RES` | 8k | `8k` oder `16k` (braucht mehr VRAM) |
| `DURATION_EXP`, `MIN_S`, `MAX_S` | 0.5, 4, 15 | Videolänge: `10 * (km / 10260) ^ EXP`, begrenzt auf MIN bis MAX |
| `HOLD_S` | 1 | Standbild am Ende in Sekunden |
| `ALT_EXAGGERATION` | 40 | Überhöhung der Flughöhe |

Die Blender-Version ist ein Build-Arg: `BLENDER_VERSION=5.2.6 docker compose build`.

## Flugdaten

Flightradar24 exportiert jeden Flug als CSV und als KML. Die Route ist in beiden gleich, die **KML** enthält zusätzlich Flugnummer
und Flughäfen. Daraus entstehen der Titel (z. B. „AA71 FRA–DFW“, falls keiner eingegeben ist) und die Labels an Start und Ziel.

Die KML allein genügt. Man kann auch beide Dateien zusammen auswählen: Dann nimmt das Programm die KML und prüft, ob die CSV zum
selben Flug gehört. Mit nur einer CSV entsteht das Video ohne Labels.

## Auflösung

Im Formular gibt es Vorlagen für Querformat (Full HD, WQHD, 4K), Hochformat fürs Smartphone (1080×1920, 2160×3840) und
Quadrat, oder man gibt Breite und Höhe selbst ein: gerade Zahlen von 320 bis 4096, insgesamt höchstens 4096×2160 Pixel,
Seitenverhältnis bis 4:1. „Preview“ behält das Seitenverhältnis und verkleinert die lange Seite auf höchstens 1280 Pixel.

Für 4K lohnt sich `TEXTURE_RES=16k`, sonst wirkt die Erde in der Nahaufnahme weich. Die größere Textur wird beim nächsten Start
geladen. Ein 4K-Bild braucht auf einer RTX 2070 Super etwa 1,3 s, ein 10-Sekunden-Video also rund 7 Minuten.

## API

```bash
curl -F file=@samples/fra-sin.csv -F title="FRA-SIN" -F quality=full \
  -F width=1080 -F height=1920 http://localhost:8000/jobs
curl http://localhost:8000/jobs/<id>             # state, progress, message
curl -O http://localhost:8000/jobs/<id>/video.mp4
```

## Tests

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest
```

Ein einzelnes Testbild der Szene aus einer vorhandenen `job.json`:

```bash
docker compose run --rm render /opt/blender/blender -b --factory-startup --python-exit-code 1 \
  --python render/scene.py -- /data/jobs/<id>/job.json --still /data/still.png --frame 150
```

## Annahmen

- Die Labels stehen am ersten und letzten Punkt der Aufzeichnung. Beginnt sie erst in der Luft, liegen sie neben dem Flughafen.
- Lücken in den Flugdaten werden entlang des Großkreises gefüllt.
- Bei Rundflügen (Start ≈ Ziel) zählt für die Videolänge die Pfadlänge statt der Luftlinie.
- Routen unter 5 km werden abgelehnt.
- Flugzeug und Linie skalieren mit dem Kameraabstand, damit sie bei jedem Zoom lesbar bleiben.
- Die Steigung des Flugzeugs ist gedämpft, weil die überhöhte Flughöhe sonst fast senkrechte Steigflüge ergibt.
- Bekommt EEVEE keinen GPU-Kontext, rendert der Job automatisch mit Cycles. Ohne jede GPU bricht er mit einer Meldung ab.

## Bekannte Grenzen

- Es läuft immer nur ein Job. Ein Neustart des Containers bricht laufende und wartende Jobs ab.
- Bei Kurzstrecken ist die 8K-Textur sichtbar unscharf (ein Pixel entspricht etwa 5 km).
- Routen über mehr als den halben Globus passen am Ende nicht ganz ins Bild.
- Die Dateien in `samples/` sind synthetisch.

## Credits

Erdtextur: NASA Visible Earth / Blue Marble Next Generation.
