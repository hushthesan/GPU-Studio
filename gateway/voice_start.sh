#!/bin/sh
set -eu
[ "${#STUDIO_PASSWORD}" -ge 32 ] || exit 1
[ "${#OMNIVOICE_API_KEY}" -ge 32 ] || exit 1
export OMNIVOICE_BIND_HOST=127.0.0.1 OMNIVOICE_PORT=3901
cd /app
python3 backend/docker_entrypoint.py --host 127.0.0.1 --port 3901 & backend=$!
python3 /opt/gpu-studio/voice_proxy.py & proxy=$!
trap 'kill "$backend" "$proxy" 2>/dev/null || true' EXIT TERM INT
while kill -0 "$backend" 2>/dev/null && kill -0 "$proxy" 2>/dev/null; do sleep 2; done
exit 1
