"""Test-only stand-in for the real CosyVoice sidecar.

Speaks the exact same length-prefixed JSON wire protocol as
gateway/cosyvoice_fp16_main.py, but does no model loading and needs no GPU
or ML libraries - stdlib only, runs with the base image's own system
python3. Used by CI to exercise cosyvoice_api.py's async job queue
end-to-end (queued -> running -> done) without ever touching the real
model, so the check has nothing to do with GPU/model correctness - only
with the API's own plumbing.

Never shipped in Dockerfile.gpu-minimal; only bind-mounted into the
container at test time.
"""
import json
import struct
import sys


def _send(stream, obj):
    body = json.dumps(obj).encode("utf-8")
    stream.write(struct.pack("!I", len(body)))
    stream.write(body)
    stream.flush()


def _recv(stream):
    header = stream.read(4)
    if len(header) < 4:
        return None
    (n,) = struct.unpack("!I", header)
    body = bytearray()
    while len(body) < n:
        chunk = stream.read(n - len(body))
        if not chunk:
            raise IOError("short read")
        body.extend(chunk)
    return json.loads(bytes(body).decode("utf-8"))


def main():
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    _send(stdout, {"op": "ready", "engine": "fake-cosyvoice", "sample_rate": 24000})
    while True:
        msg = _recv(stdin)
        if msg is None:
            return 0
        if msg.get("op") == "synthesize":
            _send(stdout, {"op": "progress", "stage": "loading_model", "percent": 50})
            # 1 second of silence at 24kHz, 16-bit PCM, base64-encoded - just
            # enough to exercise the real response shape, not real audio.
            import base64

            pcm = (b"\x00\x00") * 24000
            _send(stdout, {"op": "audio", "audio_pcm_b64": base64.b64encode(pcm).decode("ascii"),
                            "sample_rate": 24000, "n_samples": 24000})
        else:
            _send(stdout, {"op": "error", "stage": "dispatch", "message": "fake sidecar only supports synthesize"})


if __name__ == "__main__":
    sys.exit(main())
