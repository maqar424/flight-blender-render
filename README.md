# Flight Render Container

Flugdaten von Flightradar24 (CSV/KML) hochladen, kurzes MP4 mit animierter Flugroute über der Erde herunterladen.
Gerendert wird mit Blender 5.2 LTS, am besten auf einer NVIDIA-Grafikkarte. Proof of Concept.

## Aufbau

Es gibt zwei Docker-Container. Sie können auf demselben Rechner laufen oder auf zwei verschiedenen:

```
Rechner, der immer an ist                      Rechner mit Grafikkarte (darf aus sein)
┌─────────────────────────────┐                ┌─────────────────────────────┐
│ Website                     │ ◀── „Gibt es ──│ Renderer                    │
│ Formular, Warteschlange,    │    etwas zu    │ Blender und ffmpeg          │
│ fertige Videos              │      tun?“     │                             │
│ docker-compose.yml          │ ── Auftrag ──▶ │ docker-compose.render.yml   │
│                             │ ◀─── Video ─── │                             │
└─────────────────────────────┘                └─────────────────────────────┘
```

Der Renderer meldet sich bei der Website, nie umgekehrt. Er muss also nur ihre Adresse kennen und braucht selbst keinen offenen
Port. Ist gerade keiner verbunden, warten die Aufträge. Es dürfen auch mehrere Renderer verbunden sein, jeder bearbeitet dann einen
Auftrag. Beide Container entstehen aus diesem Repo, jeder Rechner baut nur den, den er braucht.

| | Website | Renderer |
|---|---|---|
| Rechner | Linux mit Docker und Compose v2 | dasselbe, dazu am besten NVIDIA-Grafikkarte, Treiber und NVIDIA Container Toolkit |
| Arbeitsspeicher | etwa 150 MB, beim allerersten Start einmal kurz 3,5 GB | 16 GB, davon vor jedem Video kurz 10 GB |
| Image | 1,2 GB | 2,7 GB |

Einrichtung eines Render-Rechners: [SETUP-VM.md](SETUP-VM.md) (ohne Proxmox gelten nur die Abschnitte ab 4). Danach darf
`bash scripts/check_host.sh` keinen FEHLER zeigen.

## Start

Auf jedem Rechner dieses Repo klonen. Was dort läuft, steht in der Datei `.env` im selben Ordner; der Befehl ist immer derselbe:

```bash
docker compose up -d --build
```

**Nur die Website:** keine `.env` nötig. Danach `http://<ip>:8000` öffnen.

**Nur der Renderer:**

```bash
COMPOSE_FILE=docker-compose.render.yml
COMPOSE_PROFILES=gpu
SERVER_URL=http://192.168.1.10:8000
WORKER_NAME=gpu
```

**Beides auf einem Rechner:**

```bash
COMPOSE_FILE=docker-compose.yml:docker-compose.render.yml
COMPOSE_PROFILES=gpu
SERVER_URL=http://web:8000
WORKER_NAME=gpu
```

- `SERVER_URL` ist die Adresse der Website, vom Render-Rechner aus gesehen: IP oder Name im Heimnetz, oder bei
  [Tailscale](https://tailscale.com) die 100er-IP oder der volle MagicDNS-Name (`http://heimserver.mein-tailnet.ts.net:8000`).
  Tailscale läuft dabei auf den Rechnern selbst, nicht in den Containern. `localhost` geht nicht, damit meint der Container sich
  selbst; `web` ist der Name des anderen Containers und gilt nur, wenn beide zusammen starten.
- `WORKER_NAME` ist frei wählbar und erscheint auf der Website.
- Ohne NVIDIA-Grafikkarte heißt das Profil `cpu`. Das ist viel langsamer, siehe „Renderzeiten“. Meldet Docker beim Start mit `gpu`
  `could not select device driver "nvidia"`, fehlt das NVIDIA Container Toolkit.

Zeigt `id -u` auf einem der Rechner etwas anderes als 1000, gehören dort auch `PUID=` und `PGID=` mit den Zahlen von `id -u` und
`id -g` in die `.env`. Sonst darf der Container nicht in `data/` und `assets/` schreiben (`Permission denied` im Log).

Ob die Verbindung steht, zeigt die Website unter dem Knopf „Rendern“, und der Renderer schreibt es in sein Log, samt Grund, wenn es
nicht klappt:

```bash
docker compose logs -f
docker compose run --rm render-gpu bash scripts/gpu_check.sh   # optional: Grafikkarte im Container prüfen
```

**Aktualisieren:** auf allen Rechnern `git pull` und wieder `docker compose up -d --build`. Passen die Versionen nicht zusammen, sagt
die Website das.

**Umstellen:** Soll auf einem Rechner etwas anderes laufen als bisher, zuerst `docker compose down`, dann `.env` ändern und neu starten.
Das gilt auch für den Umstieg von Version 1.0, in der alles in einem Container lief: `docker compose down` **vor** dem `git pull`, sonst
blockiert der alte Container den Port. Videos und Texturen bleiben dabei erhalten.

Beim ersten Start laden beide Container Erdtextur und Sternkarte nach `./assets` (rund 900 MB, dauert ein paar Minuten, danach
bleiben etwa 500 MB liegen). Die Website braucht sie nur für ihren Hintergrund und ist solange schon benutzbar. Auf demselben Rechner
teilen sich beide die Dateien, auf einen anderen kann man den fertigen Ordner `assets/` auch einfach kopieren. Das erspart einem
kleinen Server die 3,5 GB Arbeitsspeicher, die das Umwandeln der Sternkarte kurz braucht.

Klappt das Herunterladen der Erde nicht, die acht Dateien `world.topo.bathy.200412.3x21600x21600.A1.jpg` bis
`…D2.jpg` von der [NASA-Seite](https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/base-topography-bathymetry)
laden und als `A1.jpg` bis `D2.jpg` in `assets/earth/` ablegen. `earth_8k.jpg` und `earth_32k.jpg` aus älteren Versionen werden
nicht mehr gebraucht.

Jeder Auftrag liegt auf dem Rechner der Website unter `data/jobs/<id>/` (Upload, `job.json`, `log.txt`, `video.mp4`). Alte
Aufträge löscht niemand automatisch. Löscht man den Ordner eines wartenden oder laufenden Auftrags, ist dieser abgebrochen.

> Nur im Heimnetz oder über ein VPN wie Tailscale betreiben: Es gibt keine Anmeldung, und die Verbindung ist nicht verschlüsselt.
> Wer nicht möchte, dass sich jeder im Netz als Renderer verbinden kann, trägt auf allen Rechnern denselben `WORKER_TOKEN` ein.

## Konfiguration

Nur `SERVER_URL` beim Renderer ist Pflicht. Alle Werte stehen in `.env.example`, die Datei kann als Vorlage für `.env` dienen. Nach
einer Änderung `docker compose up -d`.

| Variable | Default | Bedeutung |
|---|---|---|
| **Beide** | | |
| `PUID`, `PGID` | 1000 | Nutzer, dem `data/` und `assets/` gehören |
| `WORKER_TOKEN` | leer | Gemeinsames Passwort, damit sich nur eigene Renderer verbinden |
| **Renderer** | | |
| `SERVER_URL` | – | Adresse der Website |
| `WORKER_NAME` | renderer | Name auf der Website |
| `RENDER_ENGINE` | eevee | `eevee` oder `cycles` (OptiX) |
| `GPU_BACKEND` | leer | `opengl` oder `vulkan` erzwingen |
| `CYCLES_SAMPLES` | 48 | Samples pro Pixel, nur Cycles |
| `EARTH_VRAM_MB` | leer | Grafikspeicher für die Erdtextur, leer = passend zur Karte, siehe „Erdtextur“ |
| **Website** | | |
| `PORT` | 8000 | Port auf dem Host |
| `MAX_UPLOAD_MB` | 20 | Maximale Upload-Größe |
| `WIDTH`, `HEIGHT` | 1920, 1080 | Vorausgewählte Auflösung |
| `FPS` | 30 | Vorausgewählte Bildrate, 1 bis 120 |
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
docker compose run --rm -v ./render:/srv/render -v ./app/static/planes:/out render-gpu /opt/blender/blender -b --factory-startup \
  --python-exit-code 1 --python render/plane_previews.py -- /out
```

## Auflösung

Im Formular gibt es Vorlagen für Querformat (Full HD, WQHD, 4K), Hochformat fürs Smartphone (1080×1920, 2160×3840) und
Quadrat, oder man gibt Breite und Höhe selbst ein: gerade Zahlen von 320 bis 4096, insgesamt höchstens 4096×2160 Pixel,
Seitenverhältnis bis 4:1. „Preview“ behält das Seitenverhältnis und verkleinert die lange Seite auf höchstens 1280 Pixel.

## Bildrate

Zur Wahl stehen 30, 60 und 120 Bilder pro Sekunde (per API 1 bis 120). Die Renderzeit wächst mit. „Preview“ rendert höchstens 30 fps.
4K mit 120 fps spielen viele Geräte nicht flüssig ab.

## Renderzeiten

Gemessen mit einer RTX 2070 Super und, ohne Grafikkarte, auf den 6 Kernen eines i5-9600K, bei 30 fps und für das ganze Video:

| | Kurzstrecke (Köln–Mallorca) | Langstrecke (Frankfurt–Singapur) | pro Bild |
|---|---|---|---|
| Grafikkarte, Preview | gut 1 min | knapp 2 min | 0,16 s |
| Grafikkarte, Full HD | 2½ min | knapp 4 min | 0,36 s |
| Grafikkarte, 4K | 7 min | 11 min | 1,3 s |
| CPU, Preview | 40 min | gut 1 h | 9 s |
| CPU, Full HD | knapp 2 h | gut 3 h | 25 s |

Davon gehen etwa 30 s für die Erdtextur und den Start von Blender ab, bevor das erste Bild erscheint.

## Erdtextur

Die NASA-Vorlage hat 86400×43200 Pixel (500 m pro Pixel) und würde komplett rund 20 GB Grafikspeicher brauchen. Deshalb rechnet
jeder Job aus, welche Teile der Erde die Kamera wie nah sieht, und schneidet nur diese in Kacheln von 15° aus:

- Jede Kachel hat mindestens zwei Texturpixel pro Videopixel, mehr ist nicht sichtbar. Hat die Vorlage nicht so viele, ist die Kachel
  eine exakte Kopie der Vorlage.
- Die Kacheln sind unkomprimiert, es gibt also keinen zweiten JPEG-Verlust. Sie liegen während des Auftrags im Renderer-Container
  (bis etwa 2 GB) und werden danach gelöscht.
- Das Zuschneiden dauert 20 bis 25 s und braucht bis zu 10 GB Arbeitsspeicher.

Brauchen die Kacheln mehr als `EARTH_VRAM_MB`, werden alle etwas gröber; `log.txt` zeigt das in der Zeile `EARTH` als `headroom`
unter 2. Ohne Angabe richtet sich der Wert nach der Grafikkarte: Bei 8 GB sind es 3500 MB, ein Langstrecken-Render in 4K belegt dann
insgesamt etwa 6,5 GB.

## Weboberfläche

Unter dem Knopf „Rendern“ stehen die verbundenen Renderer mit ihrer Hardware. Sind es mehrere, kann man einen auswählen.
„Automatisch“ nimmt den nächsten freien, einen ohne Grafikkarte aber nur, wenn keiner mit Grafikkarte verbunden ist.

Fehler in den Flugdaten zeigt die Seite sofort. Danach wartet der Auftrag auf einen Renderer. Man kann die Seite schließen, unter
ihrer Adresse geht es später weiter. Während des Renderns zeigt sie etwa alle zwei Sekunden das zuletzt fertige Bild, am Ende steht
dort das Video.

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
curl http://localhost:8000/workers               # verbundene Renderer; Auswahl beim Hochladen mit -F worker=<name>
curl http://localhost:8000/jobs/<id>             # state, progress, message, frame
curl -O http://localhost:8000/jobs/<id>/frame.jpg # zuletzt gerendertes Bild, nur während des Renderns
curl -O http://localhost:8000/jobs/<id>/video.mp4
```

## Tests

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest
```

Ein einzelnes Testbild aus einer vorhandenen `job.json`, hier Bild 150, auf dem Render-Rechner:

```bash
docker compose run --rm -v ./data:/data render-gpu python -m worker.still /data/job.json /data/still.png 150
```

## Annahmen

- Die Fahnen stehen am ersten und letzten Punkt der Aufzeichnung. Beginnt sie erst in der Luft, stehen sie neben dem Flughafen.
- Lücken in den Flugdaten werden entlang des Großkreises gefüllt.
- Bei Rundflügen (Start ≈ Ziel) zählt für die Videolänge die Pfadlänge statt der Luftlinie.
- Routen unter 5 km werden abgelehnt.
- Flugzeug und Linie skalieren mit dem Kameraabstand, damit sie bei jedem Zoom lesbar bleiben.
- Die Steigung des Flugzeugs ist gedämpft, weil die überhöhte Flughöhe sonst fast senkrechte Steigflüge ergibt.
- Der Renderer nimmt beim Start die beste Hardware, die Blender findet: EEVEE auf der Grafikkarte, sonst Cycles auf der Grafikkarte
  (OptiX, CUDA), sonst EEVEE auf der CPU. Die Videos sehen überall gleich aus. Fällt die Grafikkarte später aus, bricht der Auftrag
  mit einer Meldung ab, statt unbemerkt auf der CPU weiterzurechnen.
- Meldet sich ein Renderer eine Minute lang nicht, beginnt sein Auftrag bei einem anderen oder nach dem Neustart von vorn, aber nur
  einmal. Startet die Website neu, rendern die Renderer einfach weiter und liefern danach ab.

## Bekannte Grenzen

- Ein Renderer bearbeitet immer nur einen Auftrag. Startet er mittendrin neu, beginnt dieser von vorn.
- Unterstützt werden nur Grafikkarten von NVIDIA. Die anderer Hersteller bleiben ungenutzt, dann rendert die CPU.
- Die Website zeigt nur den Auftrag aus ihrer Adresse, es gibt keine Liste aller Aufträge.
- Bei kurzen Strecken in 4K ist die NASA-Vorlage selbst die Grenze: Ein Texturpixel (500 m) ist dort bis zu 2,5 Videopixel breit.
- Routen über mehr als den halben Globus passen am Ende nicht ganz ins Bild.
- Die Dateien in `samples/` sind synthetisch.

## Credits

Erdtextur: NASA Visible Earth / Blue Marble Next Generation.
Sterne: Deep Star Maps 2020, NASA/Goddard Space Flight Center Scientific Visualization Studio.
Flughäfen: OurAirports. Städtenamen: Wikidata. Flaggen: flagcdn.com.
