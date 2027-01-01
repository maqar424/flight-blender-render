#!/usr/bin/env bash
# Prüft, ob die VM bereit für den Container-Bau ist. Ändert nichts am System
# (lädt höchstens einmalig das kleine Test-Image ubuntu:24.04).
set -u

fails=0
ok()   { echo "OK      $*"; }
warn() { echo "WARNUNG $*"; }
fail() { echo "FEHLER  $*"; fails=$((fails + 1)); }
have() { command -v "$1" >/dev/null 2>&1; }

# shellcheck source=/dev/null
. /etc/os-release 2>/dev/null
if [ "${ID:-}" = ubuntu ] && [ "${VERSION_ID:-}" = 24.04 ]; then ok "Ubuntu 24.04"
else warn "Erwartet ist Ubuntu 24.04, gefunden: ${PRETTY_NAME:-unbekannt}"; fi

echo "INFO    CPU: $(lscpu | sed -n 's/^Model name: *//p' | head -1), $(nproc) Kerne"

ram_gb=$(awk '/MemTotal/ {printf "%d", $2 / 1000000}' /proc/meminfo)
if [ "$ram_gb" -ge 15 ]; then ok "RAM: ${ram_gb} GB"
else warn "RAM: nur ${ram_gb} GB, empfohlen sind 24 GB für die VM"; fi

disk_gb=$(df -Pk . | awk 'NR==2 {printf "%d", $4 / 1000000}')
if [ "$disk_gb" -ge 30 ]; then ok "Freier Platz: ${disk_gb} GB"
else warn "Freier Platz: nur ${disk_gb} GB, empfohlen sind mindestens 30 GB"; fi

if ! have nvidia-smi; then
  fail "nvidia-smi fehlt: NVIDIA-Treiber installieren (SETUP-VM.md, Abschnitt 4)"
elif gpu=$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>&1); then
  ok "GPU: $gpu"
else
  fail "nvidia-smi meldet: $gpu"
fi

if ! have docker; then
  fail "Docker fehlt (SETUP-VM.md, Abschnitt 5)"
elif ! docker info >/dev/null 2>&1; then
  fail "Docker nicht erreichbar: läuft der Dienst, und ist $(id -un) in der Gruppe docker (danach neu einloggen)?"
else
  ok "Docker läuft"
  if docker compose version >/dev/null 2>&1; then ok "Docker Compose vorhanden"
  else fail "Docker Compose v2 fehlt"; fi

  # Die Bibliotheken reicht das Container Toolkit durch: EGL für EEVEE, OptiX für Cycles.
  if out=$(docker run --rm --gpus all -e NVIDIA_DRIVER_CAPABILITIES=all ubuntu:24.04 \
      sh -c 'nvidia-smi -L && ldconfig -p' 2>&1); then
    ok "GPU im Container sichtbar"
    for lib in libEGL_nvidia libnvoptix; do
      if grep -q "$lib" <<<"$out"; then ok "$lib im Container"
      else warn "$lib fehlt im Container (EEVEE bzw. OptiX könnte scheitern)"; fi
    done
  else
    fail "GPU im Container nicht nutzbar (NVIDIA Container Toolkit, Abschnitt 5): $(tail -n 2 <<<"$out")"
  fi
fi

echo
if [ "$fails" -eq 0 ]; then echo "Bereit. Weiter mit: claude, dann: Lies PROMPT.md und setze es um."
else echo "$fails Punkt(e) fehlen noch."; exit 1; fi
