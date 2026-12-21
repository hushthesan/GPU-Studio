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
  GET  /health                       - liveness, no auth
  POST /v1/voices/<name>?ext=wav|mp3|flac|ogg|m4a
                                      - upload a reference clip once per
                                        session, body = raw audio bytes.
                                        Reused by name in later /v1/generate
                                        calls on the same container - never
                                        retransmitted twice in one session.
  POST /v1/generate                  - {text, voice? (a name uploaded via
                                        /v1/voices), ref_audio? (local path
                                        already on this worker - ops/testing
                                        only), ref_text?, instruct?,
                                        language?} -> {job_id}
  GET  /v1/jobs/<job_id>             - {state, error?, audio_s?,
                                        sample_rate?}
  GET  /v1/jobs/<job_id>/audio       - the finished WAV file, binary,
                                        audio/wav. 404 unknown job, 409 job
                                        not done (queued/running/error).

Auth: Bearer token, compared with hmac.compare_digest against
OMNIVOICE_API_KEY (same credential convention as VoiceStudio's own API), on
every endpoint except /health.

No result ever reaches Cloudflare R2 from here yet (no service subscribed,
nothing to keep deployment-simple about today) - each job dict carries
r2_key=None as a stable placeholder field so a later uploader can fill it in
without a response-shape change.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_FRAME_BYTES = 64 * 1024 * 1024
MAX_VOICE_UPLOAD_BYTES = 20 * 1024 * 1024  # reference clips are a few seconds; generous but bounded
API_KEY = os.environ.get("OMNIVOICE_API_KEY", "")
VENV_PYTHON = os.environ.get("OMNIVOICE_COSYVOICE_VENV_PYTHON", "/opt/cosyvoice-venv/bin/python3")
SIDECAR_SCRIPT = os.environ.get("OMNIVOICE_COSYVOICE_SIDECAR", "/opt/gpu-studio/cosyvoice_main.py")
PORT = int(os.environ.get("PORT", "3900"))
OUTPUT_DIR = "/tmp/gpu-studio-outputs"
VOICES_DIR = "/tmp/gpu-studio-voices"
VOICE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
VOICE_EXT_WHITELIST = {"wav", "mp3", "flac", "ogg", "m4a"}

_jobs_lock = threading.Lock()
_jobs: dict[str, dict] = {}

_voices_lock = threading.Lock()
_voices: dict[str, str] = {}  # uploaded voice name -> local file path, this session only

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
        import base64  # noqa: PLC0415 - only needed on this one path, not at module import time

        os.makedirs(OUTPUT_DIR, exist_ok=True)
        pcm = base64.b64decode(frame["audio_pcm_b64"])
        sample_rate = int(frame["sample_rate"])
        n_samples = int(frame["n_samples"])
        dest = os.path.join(OUTPUT_DIR, job_id + ".wav")
        tmp = dest + ".partial"
        with wave.open(tmp, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes(pcm)
        os.replace(tmp, dest)
        audio_s = n_samples / sample_rate if sample_rate else 0.0
        with _jobs_lock:
            _jobs[job_id].update(state="done", result_path=dest, sample_rate=sample_rate,
                                  n_samples=n_samples, audio_s=round(audio_s, 3), r2_key=None)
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

    def _file(self, code: int, path: str, content_type: str) -> None:
        size = os.path.getsize(path)
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.end_headers()
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            self._json(200, {"status": "ok"})
            return
        if self.path.startswith("/v1/jobs/"):
            if not self._authorized():
                self._json(401, {"error": "unauthorized"})
                return
            rest = self.path[len("/v1/jobs/"):]
            job_id, _, suffix = rest.partition("/")
            with _jobs_lock:
                job = _jobs.get(job_id)
            if job is None:
                self._json(404, {"error": "not found"})
                return
            if suffix == "audio":
                if job.get("state") != "done":
                    self._json(409, {"error": "job is not done", "state": job.get("state")})
                    return
                path = job.get("result_path")
                if not path or not os.path.isfile(path):
                    # Confirmed "done" in memory but the file is gone (e.g. a
                    # restarted worker) - never claim a delivery that cannot
                    # actually happen.
                    self._json(410, {"error": "result file no longer available"})
                    return
                self._file(200, path, "audio/wav")
                return
            if suffix:
                self._json(404, {"error": "not found"})
                return
            self._json(200, {k: v for k, v in job.items() if k != "payload"})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return
        if self.path == "/v1/generate":
            self._handle_generate()
            return
        if self.path.startswith("/v1/voices/"):
            self._handle_voice_upload()
            return
        self._json(404, {"error": "not found"})

    def _handle_generate(self):
        length = int(self.headers.get("Content-Length", "0"))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            self._json(400, {"error": "invalid JSON body"})
            return
        if not isinstance(payload.get("text"), str) or not payload["text"]:
            self._json(400, {"error": "'text' is required"})
            return
        voice = payload.get("voice")
        if voice:
            with _voices_lock:
                resolved = _voices.get(voice)
            if not resolved:
                self._json(400, {"error": "unknown voice %r - upload it first via POST /v1/voices/<name>" % voice})
                return
            payload = {**payload, "ref_audio": resolved}
            payload.pop("voice", None)
        job_id = uuid.uuid4().hex
        with _jobs_lock:
            _jobs[job_id] = {"state": "queued", "created": time.time(), "voice": voice, "r2_key": None}
        threading.Thread(target=_run_job, args=(job_id, payload), daemon=True).start()
        self._json(202, {"job_id": job_id})

    def _handle_voice_upload(self):
        split = urllib.parse.urlsplit(self.path)
        name = split.path[len("/v1/voices/"):].split("/", 1)[0]
        name = urllib.parse.unquote(name)
        if not VOICE_NAME_RE.match(name):
            self._json(400, {"error": "voice name must match ^[A-Za-z0-9_-]{1,64}$"})
            return
        query = urllib.parse.parse_qs(split.query)
        ext = (query.get("ext") or [""])[0].lower()
        if ext not in VOICE_EXT_WHITELIST:
            self._json(400, {"error": "query param 'ext' is required, one of: " + ", ".join(sorted(VOICE_EXT_WHITELIST))})
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            self._json(400, {"error": "empty body"})
            return
        if length > MAX_VOICE_UPLOAD_BYTES:
            self._json(413, {"error": "voice clip too large (max %d bytes)" % MAX_VOICE_UPLOAD_BYTES})
            return
        body = self.rfile.read(length)
        os.makedirs(VOICES_DIR, exist_ok=True)
        dest = os.path.join(VOICES_DIR, name + "." + ext)
        tmp = dest + ".partial"
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, dest)
        with _voices_lock:
            _voices[name] = dest
        self._json(200, {"voice": name, "bytes": len(body)})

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
