#!/bin/sh
set -eu
[ "${#VIDEO_STUDIO_PASSWORD}" -ge 32 ] || exit 1
mkdir -p /opt/ComfyUI/user/default/videostudio_data/inputs /opt/ComfyUI/user/default/videostudio_data/outputs
cd /opt/ComfyUI
python3 /opt/gpu-studio/video_proxy.py & proxy=$!
backend=''
trap 'kill "$proxy" ${backend:+"$backend"} 2>/dev/null || true' EXIT TERM INT
if [ "${STUDIO_RESTORE_REQUIRED:-0}" = 1 ]; then
  rm -f /tmp/videostudio-restore-ready
  while [ ! -f /tmp/videostudio-restore-ready ]; do
    kill -0 "$proxy" 2>/dev/null || exit 1
    sleep 1
  done
fi
comfy --workspace /opt/ComfyUI launch -- \
  --listen 127.0.0.1 --port 8188 \
  --input-directory /opt/ComfyUI/user/default/videostudio_data/inputs \
  --output-directory /opt/ComfyUI/user/default/videostudio_data/outputs \
  >> /opt/ComfyUI/user/default/videostudio_data/comfy.log 2>&1 \
  & backend=$!
while kill -0 "$backend" 2>/dev/null && kill -0 "$proxy" 2>/dev/null; do sleep 2; done
exit 1
