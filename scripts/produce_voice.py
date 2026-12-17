"""Automated, resumable VoiceStudio/CosyVoice3 audio production: no browser, no
manual text entry. Starts the guarded GPU, waits for real readiness, authenticates,
generates one or more segments via the existing /generate API, saves each file
locally with integrity checks, journals progress for safe resumption, and always
stops the GPU (collecting a configuration snapshot first) even on error.

Two modes:
  --test-variants   Hardcoded 3-variant tone test for segment 01 of J01-1-FR
                     (voice-data/production/FR/J01-1-FR/tests/). Stops the GPU
                     immediately after the 3 files are retrieved.
  --plan <file>      Run every pending task of a JSON production plan
                     (see voice-data/production_plans/*.json).
"""
import argparse, base64, json, os, pathlib, subprocess, sys, tempfile, time, urllib.parse, wave
import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROFILES_PATH = ROOT / 'scripts' / 'voice_profiles.json'
LOG_DIR = ROOT / 'voice-data' / 'production_logs'


def load_env():
    return dict(line.split('=', 1) for line in (ROOT / '.env').read_text(encoding='utf-8').splitlines()
                if '=' in line and not line.startswith('#'))


def load_profiles():
    return json.loads(PROFILES_PATH.read_text(encoding='utf-8'))


class VoiceSession:
    def __init__(self, env):
        self.env = env
        base = env['VOICE_GATEWAY_URL'].rstrip('/')
        parsed = urllib.parse.urlsplit(base)
        if parsed.scheme != 'https' or not parsed.hostname or not parsed.hostname.endswith('.salad.cloud') \
                or parsed.path or parsed.query or parsed.fragment:
            raise RuntimeError('Invalid gateway URL')
        self.base = base
        self.basic = 'Basic ' + base64.b64encode(('studio:' + env['STUDIO_PASSWORD']).encode()).decode()
        self.s = requests.Session()
        self.s.trust_env = False
        self.token = None
        self.started = False

    def start(self):
        subprocess.run([sys.executable, str(ROOT / 'scripts' / 'start_voice.py'), '--authorized'],
                        check=True, timeout=110)
        self.started = True

    def wait_ready(self, deadline_s=3300):
        snapshots = sorted((ROOT / 'voice-data' / 'configurations').glob('*.tar.gz'))
        if not snapshots:
            raise RuntimeError('No local snapshot to restore')
        anon = requests.Session()
        anon.trust_env = False
        restored = False
        deadline = time.monotonic() + deadline_s
        while time.monotonic() < deadline:
            try:
                a = anon.get(self.base + '/', timeout=8, allow_redirects=False)
                if a.status_code in (200, 201, 202, 204, 301, 302, 303, 307, 308):
                    raise RuntimeError('Gateway did not enforce authentication (HTTP %s)' % a.status_code)
                if a.status_code != 401:
                    time.sleep(5)
                    continue
                # Always resubmit the restore on every 401 (not gated by a local
                # one-shot flag) so a fresh/restarted container with no restore
                # marker yet still gets it; a 409 from an already-applied restore
                # counts as success too.
                if not restored:
                    with snapshots[-1].open('rb') as f:
                        rr = self.s.post(self.base + '/_studio/restore',
                                          headers={'Authorization': self.basic, 'Origin': self.base},
                                          data=f, timeout=120, allow_redirects=False)
                    if rr.status_code in (200, 409):
                        restored = True
                        print('Sauvegarde restaurée avant le démarrage de VoiceStudio.', flush=True)
                    else:
                        raise RuntimeError('Snapshot restoration failed: HTTP %s' % rr.status_code)
                r = self.s.get(self.base + '/', headers={'Authorization': self.basic},
                                timeout=8, allow_redirects=False)
                if r.status_code == 200:
                    return
            except requests.RequestException:
                pass
            time.sleep(5)
        raise RuntimeError('VoiceStudio unavailable before deadline')

    def authenticate(self):
        r = self.s.post(self.base + '/api/auth/session', json={'transport': 'bearer'},
                         headers={'Authorization': 'Bearer ' + self.env['OMNIVOICE_API_KEY'], 'Origin': self.base},
                         timeout=15, allow_redirects=False)
        r.raise_for_status()
        self.token = r.json()['token']
        print('Authentification native active.', flush=True)

    def generate(self, text, ref_audio_path, instruct, language, wav_bits='32', speed=1.0):
        with open(ref_audio_path, 'rb') as f:
            data = {'text': text, 'language': language, 'instruct': instruct,
                    'speed': str(speed), 'wav_bits': wav_bits, 'engine': 'cosyvoice'}
            files = {'ref_audio': (os.path.basename(ref_audio_path), f, 'application/octet-stream')}
            r = self.s.post(self.base + '/generate', data=data, files=files,
                             headers={'Authorization': 'Bearer ' + self.token, 'Origin': self.base},
                             timeout=600, allow_redirects=False)
        if not r.ok:
            detail = r.text[:500]
            raise RuntimeError('Génération refusée : HTTP %s %s' % (r.status_code, detail))
        return r.content

    def snapshot(self):
        from collect_voice import collect
        return collect(self.base, self.env['STUDIO_PASSWORD'], ROOT / 'voice-data' / 'configurations')

    def stop(self):
        if not self.started:
            return
        subprocess.run([sys.executable, str(ROOT / 'scripts' / 'stop_voice.py')], timeout=110, check=False)
        self.started = False


def save_wav_atomic(content: bytes, dest: pathlib.Path, min_seconds=0.3):
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix='.partial-')
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        with wave.open(tmp, 'rb') as w:
            frames = w.getnframes()
            rate = w.getframerate()
            if frames == 0 or rate == 0:
                raise ValueError('Audio vide ou invalide')
            duration = frames / rate
            if duration < min_seconds:
                raise ValueError('Audio anormalement court (%.2fs)' % duration)
        os.replace(tmp, dest)
        return duration
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def log_event(video_id: str, event: dict):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / (video_id + '.jsonl')
    event = {'ts': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), **event}
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(event, ensure_ascii=False) + '\n')


# -- test-variants mode -------------------------------------------------------

TEST_TEXT_FR = "Tu peux vendre des sites à mille cinq cents euros grâce à Claude."
TEST_VARIANTS = [
    ('V1_CALME', 'THOMAS_FR',
     "Speak naturally and calmly, like a person talking quietly to a friend, with "
     "no attempt to impress. Subtle, spontaneous intonation, realistic pacing, "
     "natural pauses, understated confidence. Maintain the exact vocal identity "
     "of the reference speaker. Avoid advertising delivery, exaggerated "
     "enthusiasm, dramatic emphasis, motivational speaking and audiobook narration."),
    ('V2_CHALEREUX', 'THOMAS_FR',
     "Speak naturally, relaxed and warm, with a slight smile audible in the voice, "
     "like someone sharing an interesting piece of information with a friend. "
     "Subtle, spontaneous intonation, realistic pacing, natural pauses. Maintain "
     "the exact vocal identity of the reference speaker. Avoid advertising "
     "delivery, exaggerated enthusiasm, dramatic emphasis, motivational speaking "
     "and audiobook narration."),
    ('V3_RYTHME', 'THOMAS_FR',
     "Speak naturally and calmly, but with a slightly quicker, more engaged pace "
     "suited to a short social-media video, without sounding artificially "
     "enthusiastic or rushed. Subtle, spontaneous intonation, natural pauses. "
     "Maintain the exact vocal identity of the reference speaker. Avoid "
     "advertising delivery, exaggerated enthusiasm, dramatic emphasis, "
     "motivational speaking and audiobook narration."),
]


def run_test_variants():
    env = load_env()
    profiles = load_profiles()
    session = VoiceSession(env)
    dest_dir = ROOT / 'voice-data' / 'production' / 'FR' / 'J01-1-FR' / 'tests'
    results = []
    t0 = time.monotonic()
    try:
        print('Démarrage protégé de VoiceStudio...', flush=True)
        session.start()
        session.wait_ready()
        session.authenticate()
        for suffix, profile_name, instruct in TEST_VARIANTS:
            profile = profiles[profile_name]
            ref_audio = ROOT / profile['ref_audio']
            if not ref_audio.is_file():
                raise RuntimeError('Référence vocale introuvable: %s' % ref_audio)
            t_gen0 = time.monotonic()
            audio = session.generate(TEST_TEXT_FR, ref_audio, instruct, profile['language'])
            gen_s = time.monotonic() - t_gen0
            dest = dest_dir / ('TEST_THOMAS_FR_' + suffix + '.wav')
            duration = save_wav_atomic(audio, dest)
            print('Généré:', dest, '(%.1fs audio, %.1fs calcul)' % (duration, gen_s), flush=True)
            results.append({'file': str(dest), 'duration_s': round(duration, 2), 'generation_s': round(gen_s, 2)})
        snap_path, snap_digest = session.snapshot()
        print('Snapshot de configuration sauvegardé:', snap_path, flush=True)
    finally:
        session.stop()
        elapsed_s = time.monotonic() - t0
        print('Temps total de session (calcul GPU inclus): %.1fs' % elapsed_s, flush=True)
    print(json.dumps({'results': results, 'session_s': round(elapsed_s, 1)}, ensure_ascii=False, indent=2))
    return results


# -- plan mode ------------------------------------------------------------

def run_plan(plan_path: pathlib.Path):
    env = load_env()
    profiles = load_profiles()
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    video_id = plan['video_id']
    tasks = plan['tasks']
    max_retries = plan.get('max_retries', 3)
    pending = [t for t in tasks if t.get('status') != 'done']
    for t in tasks:
        dest = ROOT / t['output_folder'] / t['output_filename']
        if dest.is_file() and t.get('status') != 'done':
            try:
                with wave.open(str(dest), 'rb') as w:
                    if w.getnframes() > 0:
                        t['status'] = 'done'
            except Exception:
                pass
    pending = [t for t in tasks if t.get('status') != 'done']
    if not pending:
        print('Tous les segments sont déjà générés.', flush=True)
        return tasks
    session = VoiceSession(env)
    try:
        print('Démarrage protégé de VoiceStudio...', flush=True)
        session.start()
        session.wait_ready()
        session.authenticate()
        for t in pending:
            profile = profiles[t['voice_profile']]
            ref_audio = ROOT / profile['ref_audio']
            instruct = t.get('tone_instructions') or profile['default_instruct']
            attempts = 0
            while True:
                attempts += 1
                try:
                    t_gen0 = time.monotonic()
                    audio = session.generate(t['text'], ref_audio, instruct, profile['language'])
                    gen_s = time.monotonic() - t_gen0
                    dest = ROOT / t['output_folder'] / t['output_filename']
                    duration = save_wav_atomic(audio, dest)
                    t['status'] = 'done'
                    log_event(video_id, {'segment_id': t['segment_id'], 'status': 'done',
                                          'duration_s': round(duration, 2), 'generation_s': round(gen_s, 2)})
                    print('OK', t['segment_id'], '->', dest, flush=True)
                    break
                except Exception as exc:
                    log_event(video_id, {'segment_id': t['segment_id'], 'status': 'error',
                                          'attempt': attempts, 'error': str(exc)})
                    print('Échec', t['segment_id'], 'tentative', attempts, ':', exc, flush=True)
                    if attempts >= max_retries:
                        t['status'] = 'failed'
                        break
                    time.sleep(5)
        plan['tasks'] = tasks
        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
        snap_path, snap_digest = session.snapshot()
        print('Snapshot de configuration sauvegardé:', snap_path, flush=True)
    finally:
        session.stop()
    return tasks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--test-variants', action='store_true')
    parser.add_argument('--plan', type=str)
    args = parser.parse_args()
    if args.test_variants:
        run_test_variants()
    elif args.plan:
        run_plan(pathlib.Path(args.plan))
    else:
        raise SystemExit('Spécifiez --test-variants ou --plan <fichier>')


if __name__ == '__main__':
    main()
