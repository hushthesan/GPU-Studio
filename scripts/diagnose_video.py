"""Controlled VideoStudio diagnostic session: polls /_studio/health and /_studio/diag
every 15s, saves progress locally, and ALWAYS stops the GPU (even on an unexpected
exception) once BILLABLE_LIMIT_S of running time is reached or ComfyUI answers healthy.
Never queues a generation. Never touches VoiceStudio.
"""
import base64, json, pathlib, subprocess, sys, time, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
POLL_S = 15
BILLABLE_LIMIT_S = 300  # 5 minutes, per the user's explicit authorization for this test

def load_env():
    return dict(x.split('=', 1) for x in (ROOT / '.env').read_text(encoding='utf-8').splitlines()
                if '=' in x and not x.startswith('#'))

def basic_auth(password):
    return 'Basic ' + base64.b64encode(('studio:' + password).encode()).decode()

def fetch(base, path, basic, timeout=10):
    req = urllib.request.Request(base + path, headers={'Authorization': basic, 'User-Agent': 'Mozilla/5.0'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as ex:
        return ex.code, ex.read()
    except Exception as ex:
        return None, str(ex).encode()

def salad_instance_metrics(salad_api_key, org, project, group):
    url = f'https://api.salad.com/api/public/organizations/{org}/projects/{project}/containers/{group}/instances'
    try:
        req = urllib.request.Request(url, headers={'Salad-Api-Key': salad_api_key})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
        insts = data.get('instances', [])
        if not insts:
            return None
        i = insts[0]
        return {'state': i.get('state'), 'ready': i.get('ready'), 'started': i.get('started'),
                'cpu_percent': i.get('cpu_percent'), 'memory_usage_mb': i.get('memory_usage_mb'),
                'memory_usage_percent': i.get('memory_usage_percent')}
    except Exception as ex:
        return {'error': str(ex)}

def run(base, basic, out_dir, running_since, stop_fn, limit_s=BILLABLE_LIMIT_S, poll_s=POLL_S, salad=None):
    """Returns (outcome, last_diag_bytes). outcome in {'healthy','timeout'}.
    salad, if given, is (api_key, org, project, group) for CPU/RAM instance metrics.
    ComfyUI's own VRAM figures are not available while it is unhealthy (they come
    from ComfyUI's own /system_stats, which requires ComfyUI itself to answer)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    progress_path = out_dir / 'progress.jsonl'
    last_diag = b''
    try:
        with open(progress_path, 'a', encoding='utf-8') as progress:
            while True:
                elapsed = time.monotonic() - running_since
                h_status, _ = fetch(base, '/_studio/health', basic)
                d_status, d_body = fetch(base, '/_studio/diag', basic)
                if d_status == 200:
                    last_diag = d_body
                    (out_dir / 'latest_diag.log').write_bytes(d_body)
                metrics = salad_instance_metrics(*salad) if salad else None
                record = {'t': round(elapsed, 1), 'health_status': h_status, 'diag_status': d_status,
                          'instance': metrics}
                progress.write(json.dumps(record) + '\n'); progress.flush()
                print(f"[{elapsed:5.1f}s] health={h_status} diag={d_status} "
                      f"cpu%={metrics.get('cpu_percent') if metrics else None} "
                      f"mem_mb={metrics.get('memory_usage_mb') if metrics else None}", flush=True)
                if h_status == 200:
                    return 'healthy', last_diag
                if elapsed >= limit_s:
                    return 'timeout', last_diag
                time.sleep(poll_s)
    finally:
        # Must run even if fetch()/json/write ever raised something fetch() didn't catch.
        stop_fn()

def wait_for_running(org, project, group, salad_api_key, stop_fn, deadline_s=2400):
    """A transient network error here must not crash the whole script without
    stopping the GPU first - that was a real gap (caught live: a read timeout
    on this exact call killed the process while the group was still
    downloading, before the exception-safe diagnostic loop was ever reached)."""
    url = f'https://api.salad.com/api/public/organizations/{org}/projects/{project}/containers/{group}'
    start = time.monotonic()
    last_status = None
    try:
        while time.monotonic() - start < deadline_s:
            try:
                req = urllib.request.Request(url, headers={'Salad-Api-Key': salad_api_key})
                with urllib.request.urlopen(req, timeout=10) as r:
                    status = json.load(r)['current_state']['status']
            except Exception as ex:
                print('wait_for_running transient error:', ex, flush=True)
                time.sleep(10)
                continue
            if status != last_status:
                print('salad status:', status, flush=True)
                last_status = status
            if status == 'running':
                return time.monotonic()
            if status == 'stopped':
                raise RuntimeError('Group stopped on its own before reaching running')
            time.sleep(10)
        raise RuntimeError('Instance never reached running within deadline')
    except BaseException:
        stop_fn()
        raise

def main_real():
    env = load_env()
    base = env['VIDEO_GATEWAY_URL'].rstrip('/')
    basic = basic_auth(env['VIDEO_STUDIO_PASSWORD'])
    org = env.get('SALAD_ORG', 'midas-voice'); project = env.get('SALAD_PROJECT', 'default')
    group = 'gpu-video-manual'
    def stop():
        subprocess.run([sys.executable, str(ROOT / 'scripts' / 'stop_video.py')], timeout=110, check=False)
        print('STOPPED', flush=True)
    try:
        subprocess.run([sys.executable, str(ROOT / 'scripts' / 'start_video.py'), '--authorized'], check=True, timeout=110)
    except subprocess.TimeoutExpired:
        # The client-side call timed out, but the server-side arm/start may
        # have gone through anyway - stop defensively rather than assume not.
        stop()
        raise
    print('start requested', flush=True)
    running_since = wait_for_running(org, project, group, env['SALAD_API_KEY'], stop)
    outcome, diag = run(base, basic, ROOT / 'video-data' / 'diagnostics', running_since, stop,
                         salad=(env['SALAD_API_KEY'], org, project, group))
    print('OUTCOME:', outcome)
    print('--- last diag ---')
    print(diag.decode('utf-8', 'replace'))

if __name__ == '__main__':
    # Self-test mode against the local mock gateway (video-data/mock_gateway.py);
    # no GPU is touched here.
    if '--selftest' in sys.argv:
        stopped = {'called': False}
        def fake_stop():
            stopped['called'] = True
            print('STOP_FN_CALLED', flush=True)
        outcome, diag = run('http://127.0.0.1:8910', 'Basic x', ROOT / 'video-data' / 'diagnostics_selftest',
                             time.monotonic(), fake_stop, limit_s=10, poll_s=2)
        assert stopped['called'], 'stop_fn was not called'
        assert outcome == 'timeout', outcome
        assert b'simulated comfy.log' in diag, diag
        assert (ROOT / 'video-data' / 'diagnostics_selftest' / 'latest_diag.log').exists()
        print('SELFTEST_OK')
    elif '--run' in sys.argv:
        main_real()
