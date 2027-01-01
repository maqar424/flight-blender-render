# Flight Render Container

Flugdaten von Flightradar24 (CSV/KML) hochladen, kurzes MP4 mit animierter Flugroute über der Erde herunterladen.
Gerendert wird mit Blender headless auf der GPU, alles in einem Docker-Container. Proof of Concept.

**Stand:** Der Container ist noch nicht gebaut. Dieses Repo ist die Übergabe an Claude Code.

## Loslegen

1. Rechner und VM nach [SETUP-VM.md](SETUP-VM.md) einrichten (Proxmox, Ubuntu 24.04, GPU-Passthrough, Docker).
2. Dieses Repo in die VM bringen und `bash scripts/check_host.sh` ausführen, bis kein `FEHLER` mehr erscheint.
3. Im Repo `claude` starten und eingeben:

   > Lies PROMPT.md und setze es um.

Claude Code arbeitet in Etappen, committet nach jeder und stoppt, wenn an der Umgebung etwas fehlt.

## Inhalt

| Datei | Zweck |
|---|---|
| `PROMPT.md` | Auftrag in Etappen mit Abnahmekriterien |
| `CLAUDE.md` | Technische Spezifikation, liest Claude Code bei jedem Start |
| `SETUP-VM.md` | Einrichtung für i5-9600K, 32 GB RAM, RTX 2070 Super |
| `scripts/check_host.sh` | Prüft RAM, Platz, GPU, Docker und GPU im Container |
| `.env.example` | Alle Einstellungen mit Defaults |
| `samples/` | Zwei **synthetische** Testflüge: FRA–SIN (ca. 10 s Video), CGN–PMI (ca. 4 s) |

Echte FR24-Exporte am besten zusätzlich in `samples/` legen, sobald vorhanden.
