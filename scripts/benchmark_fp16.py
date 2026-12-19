"""One-shot fp16-vs-fp32 CosyVoice 3 benchmark, RTX 3090 forced for a stable
comparison baseline against the 2026-12-17 manual session's measured RTF.

Single guarded session, in order:
  1. cold call (short text) - first call on a just-(re)started sidecar
  2. warm call, same short text
  3. warm call, medium text
  4. warm call, long text (forces adaptive chunking; checks no HTTP 524)
  5. deliberate ~310s idle (past the 300s sidecar-reap threshold), then one
     more call - a second, controlled cold-after-reap data point
  6. the 3 Thomas FR tone variants, for the user to listen to and compare
  7. configuration snapshot, then always stop the GPU (even on error)

Saves every WAV plus a single JSON report with all timings locally under
voice-data/ (gitignored). Never touches Dockerfile.voice or the :voice tag;
only this group's live image/gpu_classes are patched for the duration, then
restored by restore_stable.py immediately after.
"""
import json, pathlib, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from produce_voice import (VoiceSession, load_env, load_profiles, save_wav_atomic,
                            produce_segment, IDLE_WARN_S, TEST_TEXT_FR, TEST_VARIANTS)

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEST_DIR = ROOT / 'voice-data' / 'production' / 'FR' / 'benchmarks' / 'fp16_2026-12-18'
REPORT_PATH = DEST_DIR / 'report.json'

SHORT_TEXT_FR = "Bonjour, ceci est un test court."
MEDIUM_TEXT_FR = (
    "Aujourd'hui, nous allons tester les performances du modèle CosyVoice trois "
    "en précision réduite, sur une phrase de longueur moyenne, afin de mesurer "
    "le temps de génération par rapport à la durée réelle de l'audio produit."
)
LONG_TEXT_FR = (
    "Ce texte est volontairement long afin de vérifier que le découpage automatique "
    "fonctionne correctement lorsque la durée audio estimée dépasse la marge de sécurité "
    "fixée par rapport au délai de cent secondes imposé par la passerelle. Chaque phrase "
    "doit être découpée proprement aux limites naturelles, sans jamais couper un mot au "
    "milieu, puis recomposée avec un fondu enchaîné discret afin que l'auditeur n'entende "
    "aucune coupure brutale entre les segments. Cette phrase finale sert uniquement à "
    "garantir que le texte complet dépasse largement le budget audio sûr calculé pour la "
    "RTX trois mille neuf cents, même avec un facteur temps réel pessimiste, et ainsi "
    "prouver que l'erreur HTTP cinq cent vingt-quatre ne se reproduit plus sur un texte long."
)


def run_one(session, label, pass_name, text, ref_audio, instruct, language, dest, rows):
    row = {'label': label, 'pass': pass_name, 'chars': len(text)}
    try:
        duration, gen_s, n_chunks = produce_segment(session, text, ref_audio, instruct, language, dest)
        row.update({'ok': True, 'duration_s': round(duration, 2), 'generation_s': round(gen_s, 2),
                    'rtf': round(gen_s / duration, 3) if duration > 0 else None, 'chunks': n_chunks,
                    'file': str(dest)})
        print('OK %-6s %-6s: %.1fs audio, %.1fs calcul, RTF=%.2f, %d sous-segment(s)'
              % (label, pass_name, duration, gen_s, row['rtf'] or -1, n_chunks), flush=True)
    except Exception as exc:
        row.update({'ok': False, 'error': str(exc)})
        print('ECHEC %-6s %-6s: %s' % (label, pass_name, exc), flush=True)
    rows.append(row)
    return row


def main():
    env = load_env()
    profiles = load_profiles()
    session = VoiceSession(env)
    profile = profiles['THOMAS_FR']
    ref_audio = ROOT / profile['ref_audio']
    if not ref_audio.is_file():
        raise RuntimeError('Référence vocale introuvable: %s' % ref_audio)
    instruct = profile['default_instruct']
    language = profile['language']

    rows = []
    variant_rows = []
    fatal_error = None
    t0 = time.monotonic()
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    try:
        print('Démarrage protégé de VoiceStudio (RTX 3090 forcée, image fp16)...', flush=True)
        session.start(mode='manual', gpu='3090')
        session.wait_ready()
        session.authenticate()

        run_one(session, 'court', 'froid', SHORT_TEXT_FR, ref_audio, instruct, language,
                DEST_DIR / 'court_froid.wav', rows)
        run_one(session, 'court', 'chaud', SHORT_TEXT_FR, ref_audio, instruct, language,
                DEST_DIR / 'court_chaud.wav', rows)
        run_one(session, 'moyen', 'chaud', MEDIUM_TEXT_FR, ref_audio, instruct, language,
                DEST_DIR / 'moyen_chaud.wav', rows)
        run_one(session, 'long', 'chaud', LONG_TEXT_FR, ref_audio, instruct, language,
                DEST_DIR / 'long_chaud.wav', rows)

        wait_s = IDLE_WARN_S + 70  # past the 300s sidecar-reap threshold, deliberately
        print('Attente volontaire de %ds (au-delà du seuil de 300s) pour un second point '
              '"à froid" (rechargement du sidecar)...' % wait_s, flush=True)
        time.sleep(wait_s)
        run_one(session, 'moyen', 'froid_apres_repos', MEDIUM_TEXT_FR, ref_audio, instruct, language,
                DEST_DIR / 'moyen_froid_apres_repos.wav', rows)

        for suffix, profile_name, v_instruct in TEST_VARIANTS:
            v_profile = profiles[profile_name]
            v_ref = ROOT / v_profile['ref_audio']
            t_gen0 = time.monotonic()
            audio = session.generate(TEST_TEXT_FR, v_ref, v_instruct, v_profile['language'])
            gen_s = time.monotonic() - t_gen0
            dest = DEST_DIR / ('TEST_THOMAS_FR_' + suffix + '.wav')
            duration = save_wav_atomic(audio, dest)
            print('Variante %s: %.1fs audio, %.1fs calcul' % (suffix, duration, gen_s), flush=True)
            variant_rows.append({'variant': suffix, 'duration_s': round(duration, 2),
                                  'generation_s': round(gen_s, 2), 'file': str(dest)})

        snap_path, snap_digest = session.snapshot()
        print('Snapshot de configuration sauvegardé:', snap_path, flush=True)
    except Exception as exc:
        fatal_error = str(exc)
        print('ERREUR FATALE pendant le benchmark:', exc, flush=True)
    finally:
        session.stop()
        elapsed_s = time.monotonic() - t0
        print('Temps total de session (calcul GPU inclus): %.1fs' % elapsed_s, flush=True)
        report = {
            'image_digest': env.get('VOICE_IMAGE_DIGEST'),
            'gpu_forced': '3090',
            'rows': rows,
            'thomas_fr_variants': variant_rows,
            'session_s': round(elapsed_s, 1),
            'fatal_error': fatal_error,
        }
        REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print('Rapport complet:', REPORT_PATH, flush=True)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    if fatal_error:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
