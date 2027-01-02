#!/usr/bin/env bash
# Im Render-Container ausführen: docker compose run --rm render-gpu bash scripts/gpu_check.sh
# Prüft nvidia-smi, EEVEE (1 Testframe, kein Software-Renderer) und das OptiX-Device für Cycles.
set -u
blender="${BLENDER_BIN:-/opt/blender/blender}"
backend=(); [ -n "${GPU_BACKEND:-}" ] && backend=(--gpu-backend "$GPU_BACKEND")
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
fails=0
ok()   { echo "OK      $*"; }
fail() { echo "FEHLER  $*"; fails=$((fails + 1)); }

if out=$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>&1); then ok "nvidia-smi: $out"
else fail "nvidia-smi: $out"; fi

cat > "$tmp/eevee.py" <<'PY'
import sys
import bpy, gpu
gpu.init()
print("RENDERER", gpu.platform.backend_type_get(), "/", gpu.platform.renderer_get(), flush=True)
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x, scene.render.resolution_y = 320, 180
scene.render.filepath = sys.argv[-1]
bpy.ops.render.render(write_still=True)
PY
timeout 120 "$blender" -b --factory-startup "${backend[@]}" --python-exit-code 1 --python "$tmp/eevee.py" \
  -- "$tmp/eevee.png" >"$tmp/eevee.log" 2>&1
code=$?
renderer=$(sed -n 's/^RENDERER //p' "$tmp/eevee.log")
if [ $code -ne 0 ] || [ ! -s "$tmp/eevee.png" ]; then fail "EEVEE (Code $code):"; tail -n 5 "$tmp/eevee.log"
elif grep -qiE 'llvmpipe|softpipe|lavapipe|swrast' <<<"$renderer"; then fail "EEVEE rendert in Software: $renderer"
else ok "EEVEE: $renderer"; fi

cat > "$tmp/cycles.py" <<'PY'
import bpy
prefs = bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type = "OPTIX"
prefs.refresh_devices()
for device in prefs.devices:
    if device.type == "OPTIX":
        print("OPTIX", device.name, flush=True)
PY
timeout 120 "$blender" -b --factory-startup --python-exit-code 1 --python "$tmp/cycles.py" >"$tmp/cycles.log" 2>&1
if devices=$(grep '^OPTIX ' "$tmp/cycles.log"); then ok "Cycles: $devices"
else fail "Cycles findet kein OptiX-Device"; tail -n 5 "$tmp/cycles.log"; fi

[ "$fails" -eq 0 ]
