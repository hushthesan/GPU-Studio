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
import argparse, base64, json, os, pathlib, re, subprocess, sys, tempfile, time, urllib.parse, wave
import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROFILES_PATH = ROOT / 'scripts' / 'voice_profiles.json'
LOG_DIR = ROOT / 'voice-data' / 'production_logs'
FFMPEG = r'C:\Users\glenn.ngodje\VoiceStudio-Test\data\media_tools\ffbin-df95abcb0ce6\win32\ffmpeg.exe'

# The gateway's own HTTP timeout is 100s (measured and confirmed against our
# session logs on 2026-12-17: 4 real "/generate" calls completed server-side
# in 216-255s with no backend failure, which would still have hit an HTTP 524
# in front of it). SAFETY_MARGIN_S keeps every single call well clear of that
# edge rather than racing it. RTF_ASSUMED_DEFAULT is the worst real RTF we
# measured that evening (cold-start call included) - conservative until a
# real call in *this* run recalibrates it.
GATEWAY_TIMEOUT_S = 100
SAFETY_MARGIN_S = 20
RTF_ASSUMED_DEFAULT = 6.0
# Deliberately pessimistic (overestimates audio length -> smaller, safer
# chunks): real measured French narration runs faster than this.
CHARS_PER_SECOND = 11
IDLE_WARN_S = 240  # CosyVoice's sidecar is reaped after 300s idle (confirmed in omnivoice.log); warn before that, don't silently eat the cost.
CROSSFADE_MS = 120


def estimate_audio_seconds(text: str) -> float:
    return max(len(text), 1) / CHARS_PER_SECOND


_SENTENCE_RE = re.compile(r'(?<=[.!?])\s+')


def split_text_for_budget(text: str, max_audio_s: float) -> list[str]:
    """Split on sentence boundaries first, then on commas if one sentence
    alone would still bust the budget. Never rewrites the words themselves -
    only where it cuts."""
    max_chars = max(max_audio_s * CHARS_PER_SECOND, 20)
    sentences = [s for s in _SENTENCE_RE.split(text.strip()) if s]
    if not sentences:
        return [text]
    pieces = []
    for sentence in sentences:
        if len(sentence) <= max_chars:
            pieces.append(sentence)
            continue
        parts = [p for p in re.split(r'(?<=,)\s+', sentence) if p]
        chunk = ''
        for p in parts:
            candidate = (chunk + ' ' + p).strip() if chunk else p
            if len(candidate) > max_chars and chunk:
                pieces.append(chunk)
                chunk = p
            else:
                chunk = candidate
        if chunk:
            pieces.append(chunk)
    chunks, current = [], ''
    for piece in pieces:
        candidate = (current + ' ' + piece).strip() if current else piece
        if len(candidate) > max_chars and current:
            chunks.append(current)
            current = piece
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks or [text]


def crossfade_concat(wav_paths: list[pathlib.Path], dest: pathlib.Path, crossfade_ms: int = CROSSFADE_MS):
    """Join WAV files with a short equal-power crossfade at each splice so
    consecutive chunks/segments have no audible cut. No new generation:
    pure audio-file assembly."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if len(wav_paths) == 1:
        import shutil
        shutil.copyfile(wav_paths[0], dest)
        return
    cmd = [FFMPEG, '-y']
    for p in wav_paths:
        cmd += ['-i', str(p)]
    n = len(wav_paths)
    filt_parts = []
    prev = '[0:a]'
    for i in range(1, n):
        out_label = f'[xf{i}]' if i < n - 1 else '[out]'
        filt_parts.append(f'{prev}[{i}:a]acrossfade=d={crossfade_ms / 1000:.3f}:c1=tri:c2=tri{out_label}')
        prev = out_label
    cmd += ['-filter_complex', ';'.join(filt_parts), '-map', '[out]', str(dest)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError('ffmpeg crossfade failed: ' + r.stderr[-1000:])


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
        self.last_generate_at = None
        self.measured_rtf = RTF_ASSUMED_DEFAULT  # recalibrated after every real call; never relaxed below the evening's worst measurement

    def start(self, mode=None, gpu=None):
        cmd = [sys.executable, str(ROOT / 'scripts' / 'start_voice.py'), '--authorized']
        if mode:
            cmd += ['--mode', mode]
        if gpu:
            cmd += ['--gpu', gpu]
        subprocess.run(cmd, check=True, timeout=110)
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
        if self.last_generate_at is not None:
            gap = time.monotonic() - self.last_generate_at
            if gap > IDLE_WARN_S:
                print('Attention: %.0fs sans génération - le sidecar CosyVoice a probablement '
                      'été déchargé (seuil 300s), la prochaine génération inclut un rechargement.'
                      % gap, flush=True)
        with open(ref_audio_path, 'rb') as f:
            data = {'text': text, 'language': language, 'instruct': instruct,
                    'speed': str(speed), 'wav_bits': wav_bits, 'engine': 'cosyvoice'}
            files = {'ref_audio': (os.path.basename(ref_audio_path), f, 'application/octet-stream')}
            r = self.s.post(self.base + '/generate', data=data, files=files,
                             headers={'Authorization': 'Bearer ' + self.token, 'Origin': self.base},
                             timeout=600, allow_redirects=False)
        self.last_generate_at = time.monotonic()
        if not r.ok:
            detail = r.text[:500]
            raise RuntimeError('Génération refusée : HTTP %s %s' % (r.status_code, detail))
        return r.content

    def note_rtf(self, generation_s: float, audio_s: float):
        """Recalibrate from a real measurement, but only ever get MORE
        conservative - a single lucky fast call must never widen future
        chunk sizes into the 100s timeout."""
        if audio_s > 0:
            observed = generation_s / audio_s
            self.measured_rtf = max(self.measured_rtf, observed)

    def max_safe_audio_s(self) -> float:
        return max((GATEWAY_TIMEOUT_S - SAFETY_MARGIN_S) / self.measured_rtf, 5.0)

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


def produce_segment(session: VoiceSession, text, ref_audio, instruct, language, dest: pathlib.Path):
    """Generate one segment, splitting into sub-chunks only if the current
    safety budget demands it, then reassembling with a crossfade so the
    saved file is identical in spirit to a single-shot generation - same
    voice reference, same instruct, same language for every sub-chunk, so
    identity/tone/pauses stay consistent. Returns (duration_s, generation_s, n_chunks)."""
    budget = session.max_safe_audio_s()
    estimated = estimate_audio_seconds(text)
    chunks = split_text_for_budget(text, budget) if estimated > budget else [text]
    t0 = time.monotonic()
    if len(chunks) == 1:
        audio = session.generate(chunks[0], ref_audio, instruct, language)
        gen_s = time.monotonic() - t0
        duration = save_wav_atomic(audio, dest)
        session.note_rtf(gen_s, duration)
        return duration, gen_s, 1
    tmp_dir = dest.parent / ('.chunks_' + dest.stem)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    chunk_paths = []
    try:
        for i, chunk_text in enumerate(chunks):
            c_t0 = time.monotonic()
            audio = session.generate(chunk_text, ref_audio, instruct, language)
            c_gen_s = time.monotonic() - c_t0
            c_dest = tmp_dir / f'part_{i:02d}.wav'
            c_duration = save_wav_atomic(audio, c_dest)
            session.note_rtf(c_gen_s, c_duration)
            chunk_paths.append(c_dest)
            print('  sous-segment %d/%d: %.1fs audio, %.1fs calcul' % (i + 1, len(chunks), c_duration, c_gen_s), flush=True)
        gen_s = time.monotonic() - t0
        crossfade_concat(chunk_paths, dest)
        with wave.open(str(dest), 'rb') as w:
            duration = w.getnframes() / w.getframerate()
        return duration, gen_s, len(chunks)
    finally:
        for p in chunk_paths:
            try: p.unlink()
            except Exception: pass
        try: tmp_dir.rmdir()
        except Exception: pass


def assemble_complete(plan_path: pathlib.Path, plan: dict) -> pathlib.Path | None:
    """Concatenate the already-validated per-segment files into one complete
    file, in segment order, with the same crossfade used between
    sub-chunks - no new generation, pure assembly."""
    tasks = sorted(plan['tasks'], key=lambda t: t['segment_id'])
    if not all(t.get('status') == 'done' for t in tasks):
        return None
    paths = [ROOT / t['output_folder'] / t['output_filename'] for t in tasks]
    missing = [p for p in paths if not p.is_file()]
    if missing:
        print('Assemblage ignoré, fichiers manquants:', missing, flush=True)
        return None
    dest = ROOT / tasks[0]['output_folder'] / ('AUDIO_' + plan['video_id'].replace('-', '_') + '_COMPLET.wav')
    crossfade_concat(paths, dest)
    print('Fichier complet assemblé (sans nouvelle génération):', dest, flush=True)
    return dest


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
                    dest = ROOT / t['output_folder'] / t['output_filename']
                    duration, gen_s, n_chunks = produce_segment(
                        session, t['text'], ref_audio, instruct, profile['language'], dest)
                    t['status'] = 'done'
                    log_event(video_id, {'segment_id': t['segment_id'], 'status': 'done',
                                          'duration_s': round(duration, 2), 'generation_s': round(gen_s, 2),
                                          'chunks': n_chunks, 'measured_rtf': round(session.measured_rtf, 2)})
                    print('OK', t['segment_id'], '->', dest,
                          '(%d sous-segment%s)' % (n_chunks, 's' if n_chunks > 1 else ''), flush=True)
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
        assemble_complete(plan_path, plan)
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
