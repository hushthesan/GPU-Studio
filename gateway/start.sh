#!/bin/sh
set -eu
[ "${#STUDIO_PASSWORD}" -ge 32 ] || { echo 'Missing gateway password' >&2; exit 1; }
export CMD='comfy --workspace /opt/ComfyUI launch -- --listen 127.0.0.1'
export HOST=127.0.0.1
/opt/ComfyUI/comfyui-api & api=$!
python /opt/gpu-studio/proxy.py & proxy=$!
trap 'kill "$api" "$proxy" 2>/dev/null || true' EXIT TERM INT
while kill -0 "$api" 2>/dev/null && kill -0 "$proxy" 2>/dev/null; do sleep 2; done
exit 1

