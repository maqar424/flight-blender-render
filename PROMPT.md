# Prompt für Claude Code

> Repo in der VM klonen, dort `claude` starten und eingeben: „Lies PROMPT.md und setze es um“.

---

Baue in diesem Repo den in `CLAUDE.md` beschriebenen **Flight Render Container** als Proof of Concept.
Lies zuerst `CLAUDE.md` vollständig. Die VM ist gemäß `SETUP-VM.md` eingerichtet (Ubuntu 24.04, 5 vCPU, 24 GB RAM, RTX 2070 Super,
NVIDIA-Treiber, Docker, NVIDIA Container Toolkit).

Arbeite in diesen Etappen und prüfe jede Etappe, bevor du weitermachst. Committe nach jeder Etappe.

### Etappe 0 – Umgebung prüfen
- `bash scripts/check_host.sh` ausführen. Es prüft RAM, Platz, GPU, Docker und die GPU im Container.
- Wenn das scheitert: stoppe und sag mir, was fehlt (nicht am Host-System herumbasteln ohne Rückfrage).
- Ermittle die neueste 5.2.x-Version und Download-URL unter https://download.blender.org/release/Blender5.2/ und prüfe den
  Download gegen die dort liegende SHA256-Datei.
- Prüfe, ob eine der Textur-URLs aus `CLAUDE.md` erreichbar ist. Wenn keine geht, suche die aktuelle NASA-Seite zu
  „Blue Marble Next Generation with Topography and Bathymetry“.

### Etappe 1 – Parser und Vorverarbeitung (ohne Blender)
- `app/parse.py`, `app/prep.py`, `app/config.py` + pytest-Tests in `tests/` mit `samples/*.csv`.
- Erwartung: FRA–SIN ergibt ~10 s, CGN–PMI ~4 s (Formel in CLAUDE.md). Datumsgrenzen-Test mit einer
  synthetischen Route über den Pazifik (z. B. Tokio → Los Angeles).
- Ergebnis ist `job.json` (Punkte als xyz auf Einheitskugel inkl. überhöhter Höhe, frames, fps, Parameter).

### Etappe 2 – Docker-Image mit Blender + GPU-Check
- `Dockerfile`, `docker-compose.yml`, `scripts/gpu_check.sh`, `scripts/fetch_texture.py`.
- `gpu_check.sh` im Container ausführen: EEVEE-Testframe (Renderer darf nicht `llvmpipe` sein) und Cycles/OptiX-Device-Liste.
- Wenn EEVEE headless keinen GPU-Kontext bekommt: Ansätze aus CLAUDE.md probieren (max. ~3 Versuche), sonst Default auf
  Cycles+OptiX stellen und mir das Ergebnis berichten.
- Textur laden und auf 8192×4096 skalieren.

### Etappe 3 – Blender-Szene
- `render/scene.py` gemäß CLAUDE.md. Zuerst nur ein Standbild (Erde + komplette Route + Flugzeug am Ziel) rendern und als PNG ablegen,
  damit wir Textur-Ausrichtung (Frankfurt liegt in Deutschland?) und Höhenüberhöhung beurteilen können.
- Dann Animation: Route wächst, Flugzeug folgt, Kamera folgt und zoomt heraus. Erst im Preview-Modus (1280×720, niedrige Qualität).
- Renderzeit pro Frame messen und im Log ausgeben.

### Etappe 4 – Web-App + Pipeline
- FastAPI mit Upload-Seite, Job-Queue (ein Worker), Statusabfrage, ffmpeg-Encoding (H.264, yuv420p, CRF 20, `+faststart`), Download.
- End-to-End-Test: beide Samples über die API hochladen (curl), MP4s erzeugen, Dauer mit `ffprobe` prüfen.

### Etappe 5 – README
- Das vorhandene `README.md` (Übergabe-Anleitung) durch eine kurze Projekt-README ersetzen: Voraussetzungen, Start, Konfig-Variablen, bekannte Grenzen, Credits (NASA Blue Marble).

## Abnahmekriterien

1. `docker compose up --build` startet ohne manuelle Zwischenschritte (außer evtl. Textur-Download beim ersten Start).
2. Upload von `samples/fra-sin.csv` im Browser → MP4 mit **10 s (±0,5 s) + 1 s Standbild**, 1920×1080, 30 fps.
3. Upload von `samples/cgn-pmi.csv` → MP4 mit **ca. 4 s + 1 s Standbild**.
4. Im Video sichtbar: texturierte Erde (Kontinente korrekt ausgerichtet), Route wächst vom Start zum Ziel, Flugzeug fährt an der Spitze
   mit, Kamera zoomt am Ende so weit heraus, dass die gesamte Route sichtbar ist.
5. Rendering läuft auf der GPU (Log zeigt NVIDIA-Renderer/OptiX-Device). Ziel: FRA–SIN-Full-HD in **unter 5 Minuten**
   (Richtwert, kein hartes Kriterium).
6. Eine KML-Datei von Flightradar24 wird ebenfalls verarbeitet (falls keine echte vorliegt: synthetische KML in `samples/` erzeugen).
7. Fehlerhafte Datei (z. B. leere CSV) → verständliche Fehlermeldung im Frontend, kein Absturz des Containers.
8. `pytest` für parse/prep ist grün.

## Nicht im Scope

Benutzerkonten, mehrere GPUs, Wetter/Wolken, Tag-Nacht-Grenze, 3D-Flugzeugmodelle aus dem Netz, Musik, Beschriftungen von Flughäfen
(nice-to-have für später: Start/Ziel-Marker mit IATA-Code als Text-Objekt).

## Wenn du unsicher bist

Triff eine vernünftige Annahme, dokumentiere sie im README unter „Annahmen“ und mach weiter. Frag nur bei Dingen nach, die das
Host-System verändern oder viel Zeit kosten würden.
