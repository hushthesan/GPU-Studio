"""Minimal, stdlib-only HTTP gateway for VoxCPM2, run INSIDE the Salad
container. Mirrors the project's existing "no GUI, no extra framework"
philosophy (gpu-studio's own cosyvoice_api.py is also stdlib http.server).

Unlike the CosyVoice gateway (async job queue, because CosyVoice reloads
per-request state), this one is SYNCHRONOUS: VoxCPM2 is loaded exactly once
at process start and kept warm in memory, so every request directly reuses
the already-loaded model - this is what lets us measure a genuine
cold-vs-warm generation time difference, which a reload-per-request design
could not.

Endpoints:
  GET  /health                      -> 200 once the model is loaded and warm
  POST /v1/voices/<name>?ext=wav    -> raw body = reference audio bytes
  POST /v1/generate                 -> JSON body, synchronous, returns JSON
       body: {"text": str, "voice": str, "control": str|null}
       control, if present, is prepended exactly as VoxCPM2's own official
       CLI does it (voxcpm/cli.py build_final_text): "(control)text" - this
       is the ONLY documented tone-control mechanism for this model.
       response: {"audio_b64", "sample_rate", "audio_s", "generation_s",
                  "peak_vram_mb", "cold"}

Auth: Bearer token in OMNIVOICE_API_KEY_VOXCPM, checked on every request
except /health - same convention as the existing V2 gateway.
"""
import base64, json, os, socket, sys, time, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VOICES_DIR = "/data/voices"
API_KEY = os.environ.get("OMNIVOICE_API_KEY_VOXCPM", "")
PORT = int(os.environ.get("PORT", "8000"))

os.makedirs(VOICES_DIR, exist_ok=True)

print("[STAGE=import] Loading torch/voxcpm...", file=sys.stderr, flush=True)
import numpy as np  # noqa: E402
import torch  # noqa: E402
from voxcpm import VoxCPM  # noqa: E402

if not torch.cuda.is_available():
    # Fail loudly and immediately rather than letting VoxCPM silently fall
    # back to CPU - device="cuda" below would raise anyway, but this gives
    # an explicit, unambiguous log line before any heavier work starts.
    print("[STAGE=fatal] torch.cuda.is_available() is False - no silent CPU fallback", file=sys.stderr, flush=True)
    raise SystemExit(1)
print("[STAGE=import] CUDA available: %s" % torch.cuda.get_device_name(0), file=sys.stderr, flush=True)

_MODEL_ID = os.environ.get("VOXCPM_HF_MODEL_ID", "openbmb/VoxCPM2")
_IS_LOCAL = os.path.isdir(_MODEL_ID)
_t0 = time.monotonic()
print("[STAGE=model_load] Loading VoxCPM2 (optimize=False - no torch.compile warmup)...", file=sys.stderr, flush=True)
_MODEL = VoxCPM.from_pretrained(
    hf_model_id=_MODEL_ID,
    device="cuda",
    # optimize=True triggers a torch.compile JIT warmup (10 full generation
    # iterations) which took several minutes on a cold Salad GPU and blew
    # past the API-wait budget before the HTTP server even started -
    # confirmed via real container logs from the prior GPU run. optimize=False
    # skips that JIT compile+warmup entirely; the model still runs on CUDA,
    # just without the compiled-kernel speedup.
    optimize=False,
    # No denoiser: it pulls a separate modelscope model
    # (iic/speech_zipenhancer_ans_multiloss_16k_base) over the network at
    # load time, which would be a real download happening during billable
    # GPU time even with the main model baked into the image. Not needed
    # for voice-cloning quality comparison; skip it entirely.
    load_denoiser=False,
    **({"local_files_only": True} if _IS_LOCAL else {}),
)
_LOAD_S = round(time.monotonic() - _t0, 2)
_SAMPLE_RATE = getattr(_MODEL.tts_model, "sample_rate", 16000)
print("[STAGE=model_load] Model loaded in %.2fs, sample_rate=%s, device=%s" % (
    _LOAD_S, _SAMPLE_RATE, next(_MODEL.tts_model.parameters()).device
), file=sys.stderr, flush=True)

_request_count = 0


def _wav_bytes_from_float(samples: "np.ndarray", sr: int) -> bytes:
    import io
    arr = np.clip(samples.astype(np.float32), -1.0, 1.0)
    pcm = (arr * 32767.0).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), file=sys.stderr, flush=True)

    def _authed(self):
        if self.path == "/health":
            return True
        got = self.headers.get("Authorization", "")
        return API_KEY and got == "Bearer " + API_KEY

    def _send_json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"status": "ok", "model_load_s": _LOAD_S, "sample_rate": _SAMPLE_RATE})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        global _request_count
        if not self._authed():
            self._send_json(401, {"error": "unauthorized"})
            return
        try:
            if self.path.startswith("/v1/voices/"):
                name_ext = self.path[len("/v1/voices/"):]
                name = name_ext.split("?")[0]
                ext = "wav"
                if "ext=" in self.path:
                    ext = self.path.split("ext=", 1)[1]
                length = int(self.headers.get("Content-Length", "0"))
                data = self.rfile.read(length)
                path = os.path.join(VOICES_DIR, "%s.%s" % (name, ext))
                with open(path, "wb") as f:
                    f.write(data)
                self._send_json(200, {"saved": path, "bytes": len(data)})
                return

            if self.path == "/v1/generate":
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                text = payload["text"]
                control = payload.get("control")
                voice = payload.get("voice")
                ref_path = None
                if voice:
                    for ext in ("wav", "mp3"):
                        cand = os.path.join(VOICES_DIR, "%s.%s" % (voice, ext))
                        if os.path.isfile(cand):
                            ref_path = cand
                            break
                    if ref_path is None:
                        self._send_json(400, {"error": "voice not found: " + voice})
                        return
                final_text = "(%s)%s" % (control, text) if control else text

                cold = _request_count == 0
                _request_count += 1
                stage = "first_generation" if cold else "subsequent_generation"
                print("[STAGE=%s] #%d starting" % (stage, _request_count), file=sys.stderr, flush=True)
                torch.cuda.reset_peak_memory_stats()
                t_gen0 = time.monotonic()
                wav = _MODEL.generate(
                    text=final_text,
                    reference_wav_path=ref_path,
                    cfg_value=2.0,
                    inference_timesteps=10,
                    normalize=False,
                    denoise=False,
                )
                gen_s = round(time.monotonic() - t_gen0, 3)
                print("[STAGE=%s] #%d done in %.3fs" % (stage, _request_count, gen_s), file=sys.stderr, flush=True)
                peak_vram_mb = round(torch.cuda.max_memory_allocated() / (1024 * 1024), 1)
                wav_bytes = _wav_bytes_from_float(wav, _SAMPLE_RATE)
                audio_s = round(len(wav) / _SAMPLE_RATE, 3)
                self._send_json(200, {
                    "audio_b64": base64.b64encode(wav_bytes).decode("ascii"),
                    "sample_rate": _SAMPLE_RATE,
                    "audio_s": audio_s,
                    "generation_s": gen_s,
                    "rtf": round(gen_s / audio_s, 3) if audio_s else None,
                    "peak_vram_mb": peak_vram_mb,
                    "cold": cold,
                    "final_text": final_text,
                })
                return

            self._send_json(404, {"error": "not found"})
        except Exception as ex:  # noqa: BLE001
            self._send_json(500, {"error": str(ex)})


class DualStackHTTPServer(ThreadingHTTPServer):
    """Salad's edge routes to containers over IPv6 (the same issue already
    fixed for CosyVoice3's own gateway - gateway/cosyvoice_api.py's
    DualStackHTTPServer, same reasoning, reused verbatim here).
    ThreadingHTTPServer defaults to AF_INET (IPv4-only), which an IPv6-only
    edge can never reach; clearing IPV6_V6ONLY keeps it dual-stack so IPv4
    callers (local testing) still work too."""
    address_family = socket.AF_INET6

    def server_bind(self):
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except (AttributeError, OSError):
            pass
        super().server_bind()


if __name__ == "__main__":
    server = DualStackHTTPServer(("::", PORT), Handler)
    print("[STAGE=api_start] Serving on [::]:%d (dual-stack)" % PORT, file=sys.stderr, flush=True)
    server.serve_forever()
