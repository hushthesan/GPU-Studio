"""Build-time only: drive VoiceStudio's own one-click sidecar installer for
CosyVoice 3 against a throwaway loopback backend, so the Docker image ships
with the engine already installed. Never run against the production data
directory; never run against a non-loopback backend."""
import json, os, signal, subprocess, sys, time, urllib.error, urllib.request

HOST = '127.0.0.1'
PORT = '3901'
BASE = f'http://{HOST}:{PORT}'
READY_DEADLINE = 180
INSTALL_DEADLINE = 3000
POLL = 5

def get(path, timeout=10):
    with urllib.request.urlopen(urllib.request.Request(BASE + path, headers={'User-Agent': 'build'}), timeout=timeout) as r:
        return json.loads(r.read() or b'{}')

def post(path, timeout=15):
    req = urllib.request.Request(BASE + path, method='POST', data=b'', headers={'User-Agent': 'build'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b'{}')

def main():
    data_dir = os.environ.get('OMNIVOICE_DATA_DIR', '').rstrip('/')
    if data_dir in ('', '/app/omnivoice_data'):
        raise SystemExit('Refusing to run against the production data directory')
    # The base image bakes HF_HOME=/app/omnivoice_data/huggingface as a
    # persistent ENV. Booting the real backend to drive the install (even
    # though CosyVoice's own weights go straight into its checkout via
    # local_dir=, bypassing this cache entirely) still has huggingface_hub
    # initialize its default cache dir as a side effect — at that real,
    # baked-in path unless redirected here, stranding a "huggingface" folder
    # in the volume that voice_restore.py's fresh-directory check then trips
    # on. Keep it under the same throwaway root so one rm -rf covers both.
    env = {**os.environ, 'HF_HOME': data_dir + '/huggingface', 'HF_HUB_CACHE': data_dir + '/huggingface/hub'}
    backend = subprocess.Popen(
        [sys.executable, 'backend/docker_entrypoint.py', '--host', HOST, '--port', PORT],
        cwd='/app', env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        deadline = time.monotonic() + READY_DEADLINE
        while time.monotonic() < deadline:
            if backend.poll() is not None:
                raise SystemExit('Backend exited before becoming ready:\n' + backend.stdout.read())
            try:
                get('/system/info', timeout=5)
                break
            except Exception:
                time.sleep(2)
        else:
            raise SystemExit('Backend did not become ready in time')
        print('Backend ready; starting CosyVoice install …', flush=True)
        started = post('/engines/sidecar/cosyvoice/install')
        print('Install request:', started, flush=True)
        if started.get('status') not in ('started', 'already_installed', 'already_running'):
            raise SystemExit('Unexpected install response: ' + json.dumps(started))
        deadline = time.monotonic() + INSTALL_DEADLINE
        last_log_len = 0
        while time.monotonic() < deadline:
            status = get('/engines/sidecar/cosyvoice/install/status', timeout=15)
            job = status.get('job') or {}
            log = job.get('log') or []
            if len(log) > last_log_len:
                for line in log[last_log_len:]:
                    print('install:', line, flush=True)
                last_log_len = len(log)
            if status.get('installed'):
                print('CosyVoice install confirmed by the app:', json.dumps(status), flush=True)
                stray = os.listdir('/app/omnivoice_data') if os.path.isdir('/app/omnivoice_data') else []
                if stray:
                    raise SystemExit('Production data directory is not empty after install: ' + repr(stray))
                return
            if job and job.get('state') not in ('running', None):
                raise SystemExit('Install job ended without success: ' + json.dumps(status))
            time.sleep(POLL)
        raise SystemExit('CosyVoice install did not finish before the deadline')
    finally:
        if backend.poll() is None:
            backend.send_signal(signal.SIGTERM)
            try:
                backend.wait(timeout=30)
            except subprocess.TimeoutExpired:
                backend.kill()

if __name__ == '__main__':
    main()
