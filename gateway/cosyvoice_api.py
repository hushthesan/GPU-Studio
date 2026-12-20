"""Minimal async generation API for the GPU-Studio V2 engine worker.

Runs under the CosyVoice venv's own interpreter (Dockerfile.gpu-minimal's
ENTRYPOINT) and spawns the sidecar (cosyvoice_fp16_main.py) as a separate
child process with that same interpreter, talking to it over the
length-prefixed JSON wire protocol VoiceStudio's own subprocess backend
uses - this file does not reimplement any CosyVoice logic, only routes HTTP
requests to that one subprocess.

Deliberately stdlib-only (no Flask/FastAPI): this process itself has
nothing to do with the ML stack, so it needs nothing beyond the standard
library to route requests to the sidecar that does.

Endpoints:
  GET  /health                    - liveness, no auth
  POST /v1/generate               - {text, ref_audio (local path already on
                                     this worker), ref_text, instruct,
                                     language} -> {job_id}
  GET  /v1/jobs/<job_id>          - {state, error?, r2_key?}

Auth: Bearer token, compared with hmac.compare_digest against
OMNIVOICE_API_KEY (same credential convention as VoiceStudio's own API).
"""
from __future__ import annotations

import hmac
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_FRAME_BYTES = 64 * 1024 * 1024
API_KEY = os.environ.get("OMNIVOICE_API_KEY", "")
VENV_PYTHON = os.environ.get("OMNIVOICE_COSYVOICE_VENV_PYTHON", "/opt/cosyvoice-venv/bin/python3")
SIDECAR_SCRIPT = os.environ.get("OMNIVOICE_COSYVOICE_SIDECAR", "/opt/gpu-studio/cosyvoice_main.py")
PORT = int(os.environ.get("PORT", "3900"))

_jobs_lock = threading.Lock()
_jobs: dict[str, dict] = {}

_proc_lock = threading.Lock()
_proc: subprocess.Popen | None = None


def _send(stream, obj: dict) -> None:
    body = json.dumps(obj).encode("utf-8")
    stream.write(struct.pack("!I", len(body)))
    stream.write(body)
    stream.flush()


def _recv(stream) -> dict | None:
    header = stream.read(4)
    if len(header) < 4:
        return None
    (n,) = struct.unpack("!I", header)
    if n > MAX_FRAME_BYTES:
        raise IOError("frame too large: %d" % n)
    body = bytearray()
    while len(body) < n:
        chunk = stream.read(n - len(body))
        if not chunk:
            raise IOError("short read")
        body.extend(chunk)
    return json.loads(bytes(body).decode("utf-8"))


def _ensure_sidecar() -> subprocess.Popen:
    """One sidecar process, shared by all jobs (matches VoiceStudio's own
    model: a single loaded model in VRAM, not one per request)."""
    global _proc
    with _proc_lock:
        if _proc is not None and _proc.poll() is None:
            return _proc
        _proc = subprocess.Popen(
            [VENV_PYTHON, SIDECAR_SCRIPT],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr,
        )
        ready = _recv(_proc.stdout)
        if not ready or ready.get("op") != "ready":
            raise RuntimeError("Sidecar did not send a ready frame: %r" % (ready,))
        return _proc


def _run_job(job_id: str, payload: dict) -> None:
    with _jobs_lock:
        _jobs[job_id]["state"] = "running"
    try:
        proc = _ensure_sidecar()
        with _proc_lock:
            _send(proc.stdin, {"op": "synthesize", **payload})
            while True:
                frame = _recv(proc.stdout)
                if frame is None:
                    raise RuntimeError("Sidecar closed the connection unexpectedly")
                if frame.get("op") == "progress":
                    with _jobs_lock:
                        _jobs[job_id]["progress"] = frame
                    continue
                if frame.get("op") == "error":
                    raise RuntimeError(frame.get("message", "sidecar error"))
                if frame.get("op") == "audio":
                    break
        dest_dir = "/tmp/gpu-studio-outputs"
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, job_id + ".json")
        with open(dest, "w", encoding="utf-8") as f:
            json.dump({"audio_pcm_b64": frame["audio_pcm_b64"], "sample_rate": frame["sample_rate"],
                       "n_samples": frame["n_samples"]}, f)
        with _jobs_lock:
            _jobs[job_id].update(state="done", result_path=dest)
    except Exception as exc:  # noqa: BLE001
        with _jobs_lock:
            _jobs[job_id].update(state="error", error=str(exc))


class Handler(BaseHTTPRequestHandler):
    def _authorized(self) -> bool:
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or not API_KEY:
            return False
        return hmac.compare_digest(auth[len("Bearer "):], API_KEY)

    def _json(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            self._json(200, {"status": "ok"})
            return
        if self.path.startswith("/v1/jobs/"):
            if not self._authorized():
                self._json(401, {"error": "unauthorized"})
                return
            job_id = self.path[len("/v1/jobs/"):]
            with _jobs_lock:
                job = _jobs.get(job_id)
            if job is None:
                self._json(404, {"error": "not found"})
                return
            self._json(200, {k: v for k, v in job.items() if k != "payload"})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if self.path != "/v1/generate":
            self._json(404, {"error": "not found"})
            return
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            self._json(400, {"error": "invalid JSON body"})
            return
        if not isinstance(payload.get("text"), str) or not payload["text"]:
            self._json(400, {"error": "'text' is required"})
            return
        job_id = uuid.uuid4().hex
        with _jobs_lock:
            _jobs[job_id] = {"state": "queued", "created": time.time()}
        threading.Thread(target=_run_job, args=(job_id, payload), daemon=True).start()
        self._json(202, {"job_id": job_id})

    def log_message(self, fmt, *args):  # noqa: A002
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


class DualStackHTTPServer(ThreadingHTTPServer):
    """Salad's edge routes to containers over IPv6; VoiceStudio's own proxies
    (gateway/voice_proxy.py, gateway/video_proxy.py) already bind "::" for
    exactly this reason. ThreadingHTTPServer defaults to AF_INET (IPv4-only),
    which an IPv6-only edge can never reach - clearing IPV6_V6ONLY keeps it
    dual-stack so IPv4 callers (e.g. local testing) still work too."""
    address_family = socket.AF_INET6

    def server_bind(self):
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except (AttributeError, OSError):
            pass
        super().server_bind()


def main() -> None:
    if not API_KEY:
        raise SystemExit("OMNIVOICE_API_KEY must be set")
    server = DualStackHTTPServer(("::", PORT), Handler)
    print("cosyvoice_api listening on :%d" % PORT, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
