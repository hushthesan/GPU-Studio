#!/bin/sh
set -eu
[ "${#STUDIO_PASSWORD}" -ge 32 ] || exit 1
[ "${#OMNIVOICE_API_KEY}" -ge 32 ] || exit 1
export OMNIVOICE_BIND_HOST=127.0.0.1 OMNIVOICE_PORT=3901
cd /app
python3 /opt/gpu-studio/voice_proxy.py & proxy=$!
backend=''
trap 'kill "$proxy" ${backend:+"$backend"} 2>/dev/null || true' EXIT TERM INT
if [ "${STUDIO_RESTORE_REQUIRED:-0}" = 1 ]; then
  rm -f /tmp/voicestudio-restore-ready
  while [ ! -f /tmp/voicestudio-restore-ready ]; do
    kill -0 "$proxy" 2>/dev/null || exit 1
    sleep 1
  done
fi
python3 /opt/gpu-studio/voice_prefetch.py
python3 backend/docker_entrypoint.py --host 127.0.0.1 --port 3901 & backend=$!
while kill -0 "$backend" 2>/dev/null && kill -0 "$proxy" 2>/dev/null; do sleep 2; done
exit 1
