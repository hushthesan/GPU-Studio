"""Free, no-GPU, no-Docker coverage for gateway/cosyvoice_api.py: proves it
binds dual-stack (reachable over both IPv6 and IPv4 - Salad's edge reaches
containers over IPv6, which plain ThreadingHTTPServer never accepted),
enforces Bearer auth, and drives one job through the real async queue against
the stdlib-only fake sidecar (tests/fixtures/fake_cosyvoice_sidecar.py), never
the real CosyVoice model."""
import http.client
import json
import os
import pathlib
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
PORT = 39011
API_KEY = "test-only-key-not-a-secret"


class CosyvoiceGateway(unittest.TestCase):
    def setUp(self):
        env = os.environ.copy()
        env["OMNIVOICE_API_KEY"] = API_KEY
        env["OMNIVOICE_COSYVOICE_SIDECAR"] = str(ROOT / "tests" / "fixtures" / "fake_cosyvoice_sidecar.py")
        env["OMNIVOICE_COSYVOICE_VENV_PYTHON"] = sys.executable
        env["PORT"] = str(PORT)
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "gateway" / "cosyvoice_api.py")],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        deadline = time.monotonic() + 15
        ready = False
        while time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                break
            if "listening" in line:
                ready = True
                break
        if not ready:
            self.proc.kill()
            self.fail("cosyvoice_api.py never printed its listening line")

    def tearDown(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()

    def test_health_reachable_over_ipv4_and_ipv6(self):
        r4 = urllib.request.urlopen("http://127.0.0.1:%d/health" % PORT, timeout=5)
        self.assertEqual(r4.status, 200)
        conn6 = http.client.HTTPConnection("::1", PORT, timeout=5)
        try:
            conn6.request("GET", "/health")
            r6 = conn6.getresponse()
            self.assertEqual(r6.status, 200)
        finally:
            conn6.close()

    def test_unauthenticated_requests_are_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen("http://127.0.0.1:%d/v1/jobs/nope" % PORT, timeout=5)
        self.assertEqual(ctx.exception.code, 401)
        body = json.dumps({"text": "x"}).encode()
        req = urllib.request.Request("http://127.0.0.1:%d/v1/generate" % PORT, data=body, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx2.exception.code, 401)

    def test_async_job_completes_via_fake_sidecar(self):
        body = json.dumps({"text": "ceci est un test"}).encode()
        req = urllib.request.Request(
            "http://127.0.0.1:%d/v1/generate" % PORT, data=body, method="POST",
            headers={"Authorization": "Bearer " + API_KEY, "Content-Type": "application/json"},
        )
        resp = json.load(urllib.request.urlopen(req, timeout=5))
        job_id = resp["job_id"]
        state = None
        for _ in range(15):
            req2 = urllib.request.Request(
                "http://127.0.0.1:%d/v1/jobs/%s" % (PORT, job_id),
                headers={"Authorization": "Bearer " + API_KEY},
            )
            job = json.load(urllib.request.urlopen(req2, timeout=5))
            state = job.get("state")
            if state in ("done", "error"):
                break
            time.sleep(1)
        self.assertEqual(state, "done")
        with open(job["result_path"], encoding="utf-8") as f:
            result = json.load(f)
        self.assertEqual(result.get("sample_rate"), 24000)


if __name__ == "__main__":
    unittest.main()
