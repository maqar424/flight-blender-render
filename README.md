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

Beim ersten Start lädt der Container Erdtextur und Sternkarte nach `./assets` (rund 900 MB, dauert ein paar Minuten, danach
bleiben etwa 500 MB liegen). Klappt das bei der Erde nicht, die acht Dateien `world.topo.bathy.200412.3x21600x21600.A1.jpg` bis
`…D2.jpg` von der [NASA-Seite](https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/base-topography-bathymetry)
laden und als `A1.jpg` bis `D2.jpg` in `assets/earth/` ablegen. `earth_8k.jpg` und `earth_32k.jpg` aus älteren Versionen werden
nicht mehr gebraucht.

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
| `FPS` | 30 | Vorausgewählte Bildrate, 1 bis 120 |
| `CYCLES_SAMPLES` | 48 | Samples pro Pixel, nur Cycles |
| `EARTH_VRAM_MB` | 3500 | Grafikspeicher für die Erdtextur, siehe „Erdtextur“ |
| `DURATION_EXP`, `MIN_S`, `MAX_S` | 0.5, 4, 15 | Videolänge: `10 * (km / 10260) ^ EXP`, begrenzt auf MIN bis MAX |
| `START_HOLD_S` | 1 | Kamerafahrt vor dem Start in Sekunden, das Flugzeug steht noch |
| `ZOOM_OUT_S` | 4 | Zoom auf den ganzen Globus nach der Landung in Sekunden |
| `HOLD_S` | 0.5 | Standbild am Ende in Sekunden |
| `ALT_EXAGGERATION` | 20 | Überhöhung der Flughöhe (auf kurzen Strecken weniger) |

Die Blender-Version ist ein Build-Arg: `BLENDER_VERSION=5.2.6 docker compose build`.

## Flugdaten

Flightradar24 exportiert jeden Flug als CSV und als KML. Die Route ist in beiden gleich, die **KML** enthält zusätzlich Flugnummer
und Flughäfen. Daraus entstehen der Titel (z. B. „AA71 FRA–DFW“, falls keiner eingegeben ist) und die Fahnen an Start und Ziel.

Die KML allein genügt. Man kann auch beide Dateien zusammen auswählen: Dann nimmt das Programm die KML und prüft, ob die CSV zum
selben Flug gehört. Mit nur einer CSV entsteht das Video ohne Fahnen.

## Fahnen an Start und Ziel

An beiden Flughäfen steckt ein Mast mit der wehenden Landesflagge im Globus, darunter Stadt und Flughafencode. Code und Stadt
kommen aus der KML, das Land aus `app/airports.csv`. Die Städte heißen wie im Deutschen („München“ statt „Munich“), sofern
`app/city_names.csv` den Namen kennt. Ist ein Flughafen unbekannt, fehlt nur die Flagge. Die Masten sind immer gleich hoch. Die
Richtung der Fahnen wählt das Programm so, dass sie am Ende einander nicht verdecken und der Route und dem Flugzeug möglichst
wenig im Weg stehen.

Die Fahnen sind echte 3D-Objekte mit Schatten. Sie stecken senkrecht im Boden und bewegen sich nicht, nur das Tuch weht. Das Schild
ist auf beiden Seiten beschriftet. Mit Fahnen blickt die Kamera schräger auf die Erde als ohne. Auf Langstrecken neigen sich die Masten
im Bild nach außen, weil sie auf einer Kugel stehen.

`python scripts/build_airports.py` lädt Tabellen und Flaggen neu. Das ist nur nötig, um sie zu aktualisieren.

## Flugzeuge

Modell und Lackierung wählt man im Formular, per API mit `plane` und `livery`. Ohne Angabe fliegt ein A320 von Lufthansa.

| `plane` | Modell | `livery` |
|---|---|---|
| `a320` | Airbus A320 | `lufthansa`, `easyjet`, `condor` |
| `a340-600` | Airbus A340-600 | `lufthansa`, `virgin-atlantic`, `iberia` |
| `b747-8` | Boeing 747-8 | `lufthansa`, `lufthansa-retro`, `korean-air` |
| `global-7500` | Bombardier Global 7500 | `white-blue`, `midnight-gold`, `silver-red` |
| `citation` | Cessna Citation | `white-red`, `green-cream`, `black-yellow` |

Die Modelle sind vereinfacht und im Video alle gleich groß. Die Lackierungen zeigen nur die Farben der Airlines, keine Logos.
Maße und Farben stehen in `render/planes.py`. Nach einer Änderung dort die Vorschaubilder im Formular neu erzeugen:

```bash
docker compose run --rm -v ./render:/srv/render -v ./app/static/planes:/out render /opt/blender/blender -b --factory-startup \
  --python-exit-code 1 --python render/plane_previews.py -- /out
```

## Auflösung

Im Formular gibt es Vorlagen für Querformat (Full HD, WQHD, 4K), Hochformat fürs Smartphone (1080×1920, 2160×3840) und
Quadrat, oder man gibt Breite und Höhe selbst ein: gerade Zahlen von 320 bis 4096, insgesamt höchstens 4096×2160 Pixel,
Seitenverhältnis bis 4:1. „Preview“ behält das Seitenverhältnis und verkleinert die lange Seite auf höchstens 1280 Pixel.

## Bildrate

Zur Wahl stehen 30, 60 und 120 Bilder pro Sekunde (per API 1 bis 120). Die Renderzeit wächst mit: Ein 4K-Bild braucht auf einer
RTX 2070 Super etwa 1,3 s, 10 Sekunden Flug also rund 7 Minuten bei 30 fps und rund 30 Minuten bei 120 fps. „Preview“ rendert
höchstens 30 fps. 4K mit 120 fps spielen viele Geräte nicht flüssig ab.

## Erdtextur

Die NASA-Vorlage hat 86400×43200 Pixel (500 m pro Pixel) und würde komplett rund 20 GB Grafikspeicher brauchen. Deshalb rechnet
jeder Job aus, welche Teile der Erde die Kamera wie nah sieht, und schneidet nur diese in Kacheln von 15° aus:

- Jede Kachel hat mindestens zwei Texturpixel pro Videopixel, mehr ist nicht sichtbar. Hat die Vorlage nicht so viele, ist die Kachel
  eine exakte Kopie der Vorlage.
- Die Kacheln sind unkomprimiert, es gibt also keinen zweiten JPEG-Verlust. Sie liegen während des Jobs in `data/jobs/<id>/earth`
  (bis etwa 2 GB) und werden danach gelöscht.
- Das Zuschneiden dauert 3 s (Kurzstrecke) bis 25 s (Langstrecke in 4K) und braucht bis zu 8 GB Arbeitsspeicher.

Brauchen die Kacheln mehr als `EARTH_VRAM_MB`, werden alle etwas gröber; `log.txt` zeigt das in der Zeile `EARTH` als `headroom`
unter 2. Mit dem Default belegt ein Langstrecken-Render in 4K etwa 6,5 GB. Auf kleineren Karten den Wert senken.

## Weboberfläche

Während des Renderns zeigt die Seite etwa alle zwei Sekunden das zuletzt fertige Bild, am Ende steht dort das Video.

Der Schalter „Weltraum“ oben rechts zeigt im Hintergrund die Erde vor einem sehr langsam ziehenden Sternenhimmel, umkreist von 15
Flugzeugen (jedes Modell in jeder Lackierung), die jedes Mal woanders starten. Sie fliegen relativ zur Erde, drehen sich also mit
ihr mit, und ziehen Kondensstreifen hinter sich her, die nach 36 Sekunden verschwunden sind. Wie in echt beginnen diese erst etwa
eine Spannweite hinter den Triebwerken, und jedes Triebwerk zieht seinen eigenen, bis sie zu einem einzigen zusammenlaufen. Beim
Laden der Seite ist der Schalter aus. Ist er an, blendet „Plane Spotting“ alles außer dem Titel aus; ein laufender Render geht
dabei weiter. Die Lichter der Flugzeuge arbeiten wie in echt: links Rot und rechts Grün leuchten dauerhaft, geblinkt wird in Weiß
an den Flügelspitzen (bei Airbus doppelt) und in Rot am Rumpf.

Das alles zeichnet der Browser selbst (WebGL 2), den Server kostet es nichts. Ist im Betriebssystem „Bewegung reduzieren“ eingestellt,
steht das Bild still. Beim allerersten Start geht der Schalter erst, wenn die Erdtextur geladen ist.

## API

```bash
curl -F file=@samples/fra-sin.csv -F title="FRA-SIN" -F quality=full \
  -F width=1080 -F height=1920 -F fps=60 -F plane=b747-8 -F livery=korean-air http://localhost:8000/jobs
curl http://localhost:8000/jobs/<id>             # state, progress, message, frame
curl -O http://localhost:8000/jobs/<id>/frame.jpg # zuletzt gerendertes Bild, nur während des Renderns
curl -O http://localhost:8000/jobs/<id>/video.mp4
```

## Tests

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest
```

Ein einzelnes Testbild der Szene aus einer vorhandenen `job.json` (der erste Befehl schneidet die Erdtextur neu zu):

```bash
docker compose run --rm render python -m app.texture /data/jobs/<id>/job.json
docker compose run --rm render /opt/blender/blender -b --factory-startup --python-exit-code 1 \
  --python render/scene.py -- /data/jobs/<id>/job.json --still /data/still.png --frame 150
```

## Annahmen

- Die Fahnen stehen am ersten und letzten Punkt der Aufzeichnung. Beginnt sie erst in der Luft, stehen sie neben dem Flughafen.
- Lücken in den Flugdaten werden entlang des Großkreises gefüllt.
- Bei Rundflügen (Start ≈ Ziel) zählt für die Videolänge die Pfadlänge statt der Luftlinie.
- Routen unter 5 km werden abgelehnt.
- Flugzeug und Linie skalieren mit dem Kameraabstand, damit sie bei jedem Zoom lesbar bleiben.
- Die Steigung des Flugzeugs ist gedämpft, weil die überhöhte Flughöhe sonst fast senkrechte Steigflüge ergibt.
- Bekommt EEVEE keinen GPU-Kontext, rendert der Job automatisch mit Cycles. Ohne jede GPU bricht er mit einer Meldung ab.

## Bekannte Grenzen

- Es läuft immer nur ein Job. Ein Neustart des Containers bricht laufende und wartende Jobs ab.
- Bei kurzen Strecken in 4K ist die NASA-Vorlage selbst die Grenze: Ein Texturpixel (500 m) ist dort bis zu 2,5 Videopixel breit.
- Routen über mehr als den halben Globus passen am Ende nicht ganz ins Bild.
- Die Dateien in `samples/` sind synthetisch.

## Credits

Erdtextur: NASA Visible Earth / Blue Marble Next Generation.
Sterne: Deep Star Maps 2020, NASA/Goddard Space Flight Center Scientific Visualization Studio.
Flughäfen: OurAirports. Städtenamen: Wikidata. Flaggen: flagcdn.com.
