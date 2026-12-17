"""Launch only a prevalidated, explicitly authorised VoiceStudio test."""
import argparse, hmac, json, pathlib, subprocess, sys, time, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
GROUP = 'gpu-voice-manual'
GPU_CLASSES = {
    '3090': 'a5db5c50-cbcb-4596-ae80-6a0c8090d80f',    # RTX 3090 24GB - cheapest, tried first
    '3090ti': '9998fe42-04a5-4807-b3a5-849943f16c38',  # RTX 3090 Ti 24GB - 2nd choice
    '4090': 'ed563892-aacd-40f5-80b7-90c9be6c759b',    # RTX 4090 24GB - 3rd choice
}
AUTO_GPU_CLASSES = [GPU_CLASSES['3090'], GPU_CLASSES['3090ti'], GPU_CLASSES['4090']]
IMAGE_PREFIX = 'ghcr.io/hushthesan/gpu-studio@sha256:'

def request(url, headers, method='GET'):
    q = urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0', **headers}, method=method)
    with urllib.request.urlopen(q, timeout=12) as response:
        body = response.read(); return json.loads(body) if body else {}

def validate(group, digest, expected_classes):
    c = group.get('container', {}); network = group.get('networking', {}); state = group.get('current_state', {})
    counts = state.get('instance_status_counts', {})
    if group.get('name') != GROUP or group.get('priority') != 'high' or group.get('replicas') != 1 or group.get('autostart_policy') is not False: raise ValueError('Unsafe group configuration')
    if c.get('image') != IMAGE_PREFIX + digest or c.get('resources', {}).get('gpu_classes') != expected_classes: raise ValueError('Unexpected image or GPU')
    if network.get('port') != 3900 or network.get('auth') is not False or not network.get('dns', '').endswith('.salad.cloud'): raise ValueError('Unexpected gateway')
    if group.get('pending_change') is not False or state.get('status') != 'stopped' or any(counts.get(k) != 0 for k in ('allocating_count','creating_count','running_count','stopping_count')): raise ValueError('Group not fully stopped or update pending')

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--authorized', action='store_true')
    parser.add_argument('--mode', choices=['auto', 'manual'], default='auto', help='auto: let Salad pick the first available of 3090/3090Ti/4090 (default). manual: pin one GPU class.')
    parser.add_argument('--gpu', choices=list(GPU_CLASSES), help='required with --mode manual')
    args = parser.parse_args()
    if not args.authorized: raise SystemExit('Explicit authorisation required')
    if args.mode == 'manual' and not args.gpu: raise SystemExit('--gpu is required with --mode manual')
    expected_classes = AUTO_GPU_CLASSES if args.mode == 'auto' else [GPU_CLASSES[args.gpu]]
    env = dict(line.split('=',1) for line in (ROOT/'.env').read_text(encoding='utf-8').splitlines() if '=' in line and not line.startswith('#'))
    digest = env.get('VOICE_IMAGE_DIGEST', '')
    if not digest.startswith('sha256:') or len(digest) != 71: raise SystemExit('Verified image digest required')
    salad = 'https://api.salad.com/api/public/organizations/midas-voice/projects/default/containers/' + GROUP
    guard = 'https://gpu-studio-safety.' + env['GPU_WORKERS_SUBDOMAIN'] + '.workers.dev'
    sh = {'Salad-Api-Key':env['SALAD_API_KEY']}; gh = {'Authorization':'Bearer '+env['GUARD_TOKEN']}
    settings = request('https://api.cloudflare.com/client/v4/accounts/'+env['CLOUDFLARE_ACCOUNT_ID']+'/workers/scripts/gpu-studio-safety/settings', {'Authorization':'Bearer '+env['CLOUDFLARE_API_TOKEN']})
    bindings = settings.get('result',{}).get('bindings',[])
    if not any(b.get('name')=='SALAD_GROUP' and b.get('text')==GROUP for b in bindings): raise SystemExit('Remote guard targets a different group')
    groups = request('https://api.salad.com/api/public/organizations/midas-voice/projects/default/containers', sh).get('items', [])
    if not groups or any(x.get('name') != GROUP and (x.get('autostart_policy') is not False or x.get('current_state', {}).get('status') != 'stopped') for x in groups): raise SystemExit('Another group is not safely stopped')
    group = request(salad, sh); validate(group, digest[7:], expected_classes)
    configured = group.get('container', {}).get('environment_variables', {})
    if configured.get('STUDIO_RESTORE_REQUIRED') != '1': raise SystemExit('Automatic restoration is not enabled')
    if not list((ROOT/'voice-data'/'configurations').glob('*.tar.gz')): raise SystemExit('Local snapshot required')
    for key in ('STUDIO_PASSWORD', 'OMNIVOICE_API_KEY'):
        if len(env.get(key, '')) < 32 or not hmac.compare_digest(configured.get(key, ''), env[key]):
            raise SystemExit('Gateway or VoiceStudio credential is not confirmed')
    armed = False; watcher = None
    try:
        # The guard's own alarm confirms a prior stop asynchronously (one
        # POLL cycle behind Salad). Salad itself is already confirmed
        # genuinely stopped above (validate()), so a 409 here just means the
        # guard's confirmation hasn't caught up yet — retry briefly instead
        # of treating it as a real double-start.
        arm = None
        for attempt in range(12):
            try:
                arm = request(guard+'/arm', gh, 'POST'); break
            except urllib.error.HTTPError as ex:
                if ex.code != 409 or attempt == 11: raise
                time.sleep(6)
        armed = bool(arm.get('armed'))
        if arm.get('run_limit_ms') != 3600000: raise ValueError('Remote runtime limit is not 60 minutes')
        status = request(guard+'/status', gh); now = status.get('server_now'); alarm = status.get('alarm'); lease = status.get('lease') or {}
        if not armed or not isinstance(now,int) or not isinstance(alarm,int) or not now < alarm <= now+30000 or lease.get('stop_requested') is not False: raise ValueError('Remote alarm unavailable')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        watcher = subprocess.Popen([sys.executable, str(ROOT/'scripts'/'local_watchdog.py'), '--org','midas-voice','--project','default','--group',GROUP], creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1)
        if watcher.poll() is not None: raise ValueError('Local watchdog unavailable')
        request(salad+'/start', sh, 'POST')
        print('Start requested with both guards active.')
    except Exception:
        # A watchdog that is already alive (spawned above, or still exiting
        # from a failed poll() check) must never be left behind: it would
        # keep running unsupervised with standing authority to stop this
        # group on its own later, with no session left to explain it (#1803).
        if watcher is not None and watcher.poll() is None:
            try:
                watcher.terminate(); watcher.wait(timeout=5)
            except Exception:
                try: watcher.kill()
                except Exception: pass
        if armed:
            try: request(guard+'/stop', gh, 'POST')
            except Exception: pass
            try: request(salad+'/stop', sh, 'POST')
            except Exception: pass
        raise

if __name__ == '__main__': main()
