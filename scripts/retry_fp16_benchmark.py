"""Retry the FP16 benchmark on the RTX 3090 with a tight billable-time safety
cap, per explicit user instruction (2026-12-19).

Unlike benchmark_fp16.py's 55-minute wait_ready() deadline, this aborts after
5 minutes of *billed* GPU time (lease.charged_ms from the Cloudflare guard,
not wall time since the script started - the allocation/image-pull window
before the instance is actually running and charging is not counted against
the cap). On that timeout, it collects diagnostics (guard status + recent
Salad system-logs) and stops the instance immediately.

If VoiceStudio comes up, it runs one cold call and one warm call (same short
text) and compares the measured RTF against the prior manual-session
baseline (~4).

If start-up fails again (exception or billable-time timeout), it rolls back
the live group to the stable image/gpu_classes via restore_stable.py, then
runs one more start/wait/stop cycle on the stable image to confirm it still
boots correctly, before reporting.
"""
import json, pathlib, subprocess, sys, time, urllib.error, urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from produce_voice import VoiceSession, load_env, load_profiles, produce_segment

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEST_DIR = ROOT / 'voice-data' / 'production' / 'FR' / 'benchmarks' / 'fp16_retry_2026-12-19'
REPORT_PATH = DEST_DIR / 'report.json'
DIAG_PATH = DEST_DIR / 'diagnostics.json'
BILLABLE_CAP_S = 300
OLD_RTF_BASELINE = 4.0
SHORT_TEXT_FR = "Bonjour, ceci est un test court."


def _request(url, headers, method='GET', data=None, timeout=12):
    q = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', **headers}, method=method, data=data)
    with urllib.request.urlopen(q, timeout=timeout) as r:
        body = r.read()
        return json.loads(body) if body else {}


def collect_diagnostics(env, reason):
    diag = {'reason': reason, 'collected_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    try:
        guard = 'https://gpu-studio-safety.' + env['GPU_WORKERS_SUBDOMAIN'] + '.workers.dev'
        gh = {'Authorization': 'Bearer ' + env['GUARD_TOKEN']}
        diag['guard_status'] = _request(guard + '/status', gh)
    except Exception as exc:
        diag['guard_status_error'] = str(exc)
    try:
        sh = {'Salad-Api-Key': env['SALAD_API_KEY']}
        logs = _request('https://api.salad.com/api/public/organizations/midas-voice/projects/default/'
                         'containers/gpu-voice-manual/system-logs', sh)
        items = sorted(logs.get('items', []), key=lambda x: x.get('event_time', ''))
        diag['recent_system_logs'] = items[-20:]
    except Exception as exc:
        diag['system_logs_error'] = str(exc)
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    DIAG_PATH.write_text(json.dumps(diag, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Diagnostics sauvegardés:', DIAG_PATH, flush=True)
    return diag


def wait_ready_billable_capped(session, env, cap_s=BILLABLE_CAP_S):
    guard = 'https://gpu-studio-safety.' + env['GPU_WORKERS_SUBDOMAIN'] + '.workers.dev'
    gh = {'Authorization': 'Bearer ' + env['GUARD_TOKEN']}
    snapshots = sorted((ROOT / 'voice-data' / 'configurations').glob('*.tar.gz'))
    if not snapshots:
        raise RuntimeError('No local snapshot to restore')
    anon = __import__('requests').Session()
    anon.trust_env = False
    restored = False
    last_charged_ms = 0
    while True:
        try:
            status = _request(guard + '/status', gh)
            last_charged_ms = (status.get('lease') or {}).get('charged_ms') or 0
        except Exception:
            pass
        if last_charged_ms > cap_s * 1000:
            raise RuntimeError('VoiceStudio still unreachable after %ds of billed GPU time' % cap_s)
        try:
            a = anon.get(session.base + '/', timeout=8, allow_redirects=False)
            if a.status_code in (200, 201, 202, 204, 301, 302, 303, 307, 308):
                raise RuntimeError('Gateway did not enforce authentication (HTTP %s)' % a.status_code)
            if a.status_code != 401:
                time.sleep(5)
                continue
            if not restored:
                with snapshots[-1].open('rb') as f:
                    rr = session.s.post(session.base + '/_studio/restore',
                                         headers={'Authorization': session.basic, 'Origin': session.base},
                                         data=f, timeout=120, allow_redirects=False)
                if rr.status_code in (200, 409):
                    restored = True
                    print('Sauvegarde restaurée avant le démarrage de VoiceStudio.', flush=True)
                else:
                    raise RuntimeError('Snapshot restoration failed: HTTP %s' % rr.status_code)
            r = session.s.get(session.base + '/', headers={'Authorization': session.basic},
                               timeout=8, allow_redirects=False)
            if r.status_code == 200:
                print('VoiceStudio prêt après %.0fs de temps facturé.' % (last_charged_ms / 1000), flush=True)
                return
        except __import__('requests').RequestException:
            pass
        time.sleep(5)


def run_cold_warm(session, profiles, rows):
    profile = profiles['THOMAS_FR']
    ref_audio = ROOT / profile['ref_audio']
    instruct = profile['default_instruct']
    language = profile['language']
    for pass_name, dest_name in (('froid', 'court_froid.wav'), ('chaud', 'court_chaud.wav')):
        dest = DEST_DIR / dest_name
        duration, gen_s, n_chunks = produce_segment(session, SHORT_TEXT_FR, ref_audio, instruct, language, dest)
        rtf = gen_s / duration if duration > 0 else None
        row = {'pass': pass_name, 'duration_s': round(duration, 2), 'generation_s': round(gen_s, 2),
               'rtf': round(rtf, 3) if rtf else None, 'chunks': n_chunks, 'file': str(dest)}
        rows.append(row)
        print('OK court %-6s: %.1fs audio, %.1fs calcul, RTF=%.2f (ancien RTF fp32 ~%.1f)'
              % (pass_name, duration, gen_s, rtf or -1, OLD_RTF_BASELINE), flush=True)


def attempt_fp16_run():
    env = load_env()
    profiles = load_profiles()
    session = VoiceSession(env)
    rows = []
    fatal_error = None
    t0 = time.monotonic()
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    diag = None
    try:
        print('Démarrage protégé de VoiceStudio (RTX 3090 forcée, image fp16)...', flush=True)
        session.start(mode='manual', gpu='3090')
        wait_ready_billable_capped(session, env)
        session.authenticate()
        run_cold_warm(session, profiles, rows)
    except Exception as exc:
        fatal_error = str(exc)
        print('ERREUR pendant la tentative fp16:', exc, flush=True)
        diag = collect_diagnostics(env, fatal_error)
    finally:
        session.stop()
        elapsed_s = time.monotonic() - t0
    report = {
        'attempt': 'fp16_3090_retry', 'image_digest': env.get('VOICE_IMAGE_DIGEST'), 'gpu_forced': '3090',
        'rows': rows, 'old_rtf_baseline': OLD_RTF_BASELINE, 'session_s': round(elapsed_s, 1),
        'fatal_error': fatal_error, 'diagnostics_file': str(DIAG_PATH) if diag else None,
    }
    return report


def verify_stable_boots():
    env = load_env()
    session = VoiceSession(env)
    t0 = time.monotonic()
    ok = False
    error = None
    try:
        print('Vérification du démarrage sur image stable...', flush=True)
        session.start(mode='auto')
        session.wait_ready(deadline_s=600)
        session.authenticate()
        ok = True
        print('Image stable: VoiceStudio opérationnel et authentifié.', flush=True)
    except Exception as exc:
        error = str(exc)
        print('ERREUR pendant la vérification de l\'image stable:', exc, flush=True)
    finally:
        session.stop()
        elapsed_s = time.monotonic() - t0
    return {'stable_boot_ok': ok, 'error': error, 'session_s': round(elapsed_s, 1)}


def main():
    report = attempt_fp16_run()
    if report['fatal_error']:
        print('Echec de la tentative fp16: repli vers la configuration stable...', flush=True)
        subprocess.run([sys.executable, str(ROOT / 'scripts' / 'restore_stable.py')], check=True)
        report['rollback'] = 'restore_stable.py executed'
        report['stable_verification'] = verify_stable_boots()
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Rapport complet:', REPORT_PATH, flush=True)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report['fatal_error']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
