"""Limited comparative tone/hesitation test for V2 (SHORT_DYNAMIC profile).

For each of Thomas_FR and Alex_EN: 3 tone-instruction variants, same text,
same voice reference, generated via inference_instruct2 (explicit anti-
hesitation + conversational-tone instructions, not the plain zero-shot/
cross-lingual path used in the previous duration test - that path is what
let filler words and narrator-style delivery through uncontrolled).

For every one of the 6 generations: download the original-speed WAV, then
apply a LOCAL, CPU-only ffmpeg atempo=1.3 pass (never on the GPU, never
applied twice, pitch preserved - this is why native CosyVoice `speed=` was
rejected: confirmed by reading cosyvoice/cli/model.py, it time-stretches the
mel spectrogram via plain linear interpolation before the vocoder, with no
pitch-correction step, so it also shifts pitch, unlike ffmpeg's atempo).
Keeps both the original-speed and the 1.3x file. Logs every measurement via
benchmark_log.py, with GPU model/CUDA/VRAM honestly left as NOT_AVAILABLE
(no code was added inside the container this round - see the chat decision
not to rebuild for this).

Always stops the GPU in finally. Never retries on its own."""
import argparse, json, pathlib, subprocess, sys, time, urllib.error, urllib.request, uuid, wave

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import benchmark_log  # noqa: E402

ORG = "midas-voice"
PROJECT = "default"
V1_GROUP = "gpu-voice-manual"
V2_GROUP = "gpu-studio-v2-manual"
GPU_PRICE_HIGH_3090_PER_HOUR = 0.200  # confirmed live from /gpu-classes on 2026-12-21, priority=high
FFMPEG = r"C:\Users\glenn.ngodje\VoiceStudio-Test\data\media_tools\ffbin-df95abcb0ce6\win32\ffmpeg.exe"
FINAL_SPEED = 1.3

THOMAS_BASE_INSTRUCT = (
    "Parle comme si tu expliquais une methode simple a un ami, dans une "
    "conversation reelle. Adopte un ton naturel, calme, confiant et direct, "
    "avec une energie maitrisee. Utilise des variations naturelles "
    "d'intonation et des pauses courtes. Ne prends pas une voix de "
    "narrateur, de presentateur ou de publicite. N'ajoute aucune "
    "hesitation, aucun mot de remplissage ni aucune repetition. Prononce "
    "uniquement le texte fourni."
)
ALEX_BASE_INSTRUCT = (
    "Speak as if you were explaining a simple method to a friend in a real "
    "conversation. Sound relaxed, confident, direct and naturally engaging. "
    "Use natural conversational intonation and brief pauses. Avoid "
    "documentary narration, announcer delivery, exaggerated enthusiasm and "
    "sales-like delivery. No hesitation, filler words, stuttering or "
    "unnecessary repetition. Speak only the supplied text, in natural "
    "American English."
)

VARIANT_SUFFIX = {
    "v1_calm": {
        "fr": " Reste tres calme et pose, presque confidentiel, comme en tete-a-tete.",
        "en": " Stay very calm and measured, almost confidential, as in a one-on-one chat.",
    },
    "v2_dynamic": {
        "fr": " Ajoute un peu plus de dynamisme et d'energie dans la voix, sans forcer.",
        "en": " Add a bit more energy and liveliness to the delivery, without forcing it.",
    },
    "v3_confident_pedagogical": {
        "fr": " Sois direct, confiant et pedagogue, comme quelqu'un qui montre une methode qui marche vraiment.",
        "en": " Be direct, confident and instructive, like someone showing a method that genuinely works.",
    },
}

CHARACTERS = {
    "Thomas_FR": {
        "language": "fr", "ref_file": "voix francaise - 5 secondes.mp3",
        "text": "Tu peux vendre des sites a mille cinq cents euros grace a Claude. Et le meilleur, c'est que tu n'as meme pas besoin de savoir coder pour te lancer. Regarde, je vais te montrer comment faire.",
        "base_instruct": THOMAS_BASE_INSTRUCT,
    },
    "Alex_EN": {
        "language": "en", "ref_file": "voix anglaise - 5 secondes.mp3",
        "text": "You can sell websites for fifteen hundred dollars using Claude. And the best part is, you don't even need to know how to code. Let me show you how it works.",
        "base_instruct": ALEX_BASE_INSTRUCT,
    },
}


def log(t0, msg):
    print("[+%7.1fs] %s" % (time.monotonic() - t0, msg), flush=True)


def req(url, headers, method="GET", body=None, timeout=15, raw_body=None):
    data = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else None)
    h = dict(headers)
    if raw_body is None and data is not None:
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        raw = resp.read()
        ctype = resp.headers.get("Content-Type", "")
        if "application/json" in ctype:
            return json.loads(raw) if raw else {}
        return raw


def wav_duration_s(path: pathlib.Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def apply_atempo(src: pathlib.Path, dest: pathlib.Path, factor: float) -> float:
    t0 = time.monotonic()
    r = subprocess.run([FFMPEG, "-y", "-i", str(src), "-filter:a", "atempo=%.3f" % factor, str(dest)],
                        capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg atempo failed: " + r.stderr[-800:])
    return time.monotonic() - t0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--authorized", action="store_true")
    p.add_argument("--voices-dir", default=r"C:\Users\glenn.ngodje\Desktop\Personnage")
    p.add_argument("--pull-wait-s", type=int, default=3600)
    p.add_argument("--api-wait-s", type=int, default=300)
    p.add_argument("--total-billable-s", type=int, default=900)
    args = p.parse_args()
    if not args.authorized:
        raise SystemExit("Explicit authorisation required (--authorized)")

    env = {k: v.strip() for k, v in (l.split("=", 1) for l in (ROOT / ".env").read_text(encoding="utf-8").splitlines() if "=" in l and not l.startswith("#"))}
    sh = {"Salad-Api-Key": env["SALAD_API_KEY"], "User-Agent": "Mozilla/5.0"}
    gh = {"Authorization": "Bearer " + env["GUARD_TOKEN_V2"], "User-Agent": "Mozilla/5.0"}
    salad_v2 = f"https://api.salad.com/api/public/organizations/{ORG}/projects/{PROJECT}/containers/{V2_GROUP}"
    salad_v1 = f"https://api.salad.com/api/public/organizations/{ORG}/projects/{PROJECT}/containers/{V1_GROUP}"
    guard_base = "https://gpu-studio-safety-v2." + env["GPU_WORKERS_SUBDOMAIN"] + ".workers.dev"
    gateway = env["V2_GATEWAY_URL"].rstrip("/")
    gh_api = {"Authorization": "Bearer " + env["OMNIVOICE_API_KEY_V2"]}

    voices_dir = pathlib.Path(args.voices_dir)
    for name, cfg in CHARACTERS.items():
        path = voices_dir / cfg["ref_file"]
        if not path.is_file():
            raise SystemExit("Missing reference clip for %s: %s" % (name, path))
        cfg["ref_path"] = path

    t0 = time.monotonic()
    session_id = time.strftime("v2-tone-%Y%m%dT%H%M%SZ", time.gmtime())
    out_dir = ROOT / "voice-data" / "productions" / session_id

    g = req(salad_v2, sh)
    st = g.get("current_state", {})
    counts = st.get("instance_status_counts", {})
    if st.get("status") != "stopped" or g.get("pending_change") is not False or any(counts.get(k) for k in ("allocating_count", "creating_count", "running_count", "stopping_count")):
        raise SystemExit("V2 is not fully stopped - refusing to start: %r" % st)
    image_digest = g["container"]["image"].rsplit("@", 1)[-1]
    image_size = g["container"].get("size")
    gpu_classes = g["container"]["resources"]["gpu_classes"]
    log(t0, "V2 confirmed stopped, image=%s" % image_digest)

    v1 = req(salad_v1, sh)
    if v1["current_state"].get("status") != "stopped" or v1.get("autostart_policy") is not False:
        raise SystemExit("V1 is not safely stopped - aborting")
    log(t0, "V1 confirmed untouched/stopped.")

    arm = None
    for attempt in range(12):
        try:
            arm = req(guard_base + "/arm", gh, "POST")
            break
        except urllib.error.HTTPError as ex:
            if ex.code != 409 or attempt == 11:
                raise
            time.sleep(5)
    if not arm.get("armed") or arm.get("run_limit_ms") != 3600000:
        raise SystemExit("Guard did not arm as expected: %r" % arm)
    log(t0, "V2 Cloudflare guard armed.")

    watcher = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "local_watchdog.py"),
                                 "--org", ORG, "--project", PROJECT, "--group", V2_GROUP],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    if watcher.poll() is not None:
        raise SystemExit("Local watchdog failed to start")
    log(t0, "Local watchdog armed (pid %d)." % watcher.pid)

    session_row = {
        "session_id": session_id, "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "engine": "v2", "image_digest": image_digest, "image_size_bytes": image_size,
        "gpu_classes_requested": ";".join(gpu_classes), "priority": "high",
        "price_per_hour_usd": GPU_PRICE_HIGH_3090_PER_HOUR,
    }
    gen_rows = []
    t_running = None
    stop_reason = "unknown"
    try:
        req(salad_v2 + "/start", sh, "POST")
        log(t0, "Start requested.")
        last = None
        pull_deadline = t0 + args.pull_wait_s
        t_alloc_start = time.monotonic()
        while time.monotonic() < pull_deadline:
            gg = req(salad_v2, sh)
            sst = gg.get("current_state", {})
            key = (sst.get("status"), sst.get("description"))
            if key != last:
                log(t0, "Stage: %r" % (key,))
                last = key
            if (sst.get("instance_status_counts") or {}).get("running_count", 0) > 0:
                t_running = time.monotonic()
                break
            time.sleep(3)
        if t_running is None:
            stop_reason = "pull_timeout"
            raise RuntimeError("Never reached running_count>0 within the free pull-wait budget.")
        session_row["alloc_s"] = round(t_running - t_alloc_start, 1)
        log(t0, "Running after %.1fs (free)." % (t_running - t0))

        billable_deadline = t_running + args.total_billable_s
        api_deadline = min(t_running + args.api_wait_s, billable_deadline)
        ready = False
        while time.monotonic() < api_deadline:
            try:
                r = urllib.request.urlopen(gateway + "/health", timeout=5)
                if r.status == 200:
                    ready = True
                    break
            except Exception:
                pass
            time.sleep(2)
        if not ready:
            stop_reason = "api_unreachable"
            raise RuntimeError("Gateway /health unreachable within the billable API-wait budget.")
        t_api_ready = time.monotonic()
        session_row["api_ready_s"] = round(t_api_ready - t_running, 1)
        log(t0, "API ready after %.1fs billable." % session_row["api_ready_s"])

        for name, cfg in CHARACTERS.items():
            ext = cfg["ref_path"].suffix.lstrip(".").lower()
            data = cfg["ref_path"].read_bytes()
            req(gateway + "/v1/voices/%s?ext=%s" % (name, ext), gh_api, "POST", raw_body=data, timeout=30)
            log(t0, "Uploaded voice %s (%d bytes)." % (name, len(data)))

        first_generation_done = False
        for char_name, cfg in CHARACTERS.items():
            lang = cfg["language"]
            for variant, suffix_map in VARIANT_SUFFIX.items():
                if time.monotonic() >= billable_deadline:
                    log(t0, "Skipping %s/%s - total billable cap reached." % (char_name, variant))
                    continue
                instruct = cfg["base_instruct"] + suffix_map[lang]
                gen_row = {
                    "session_id": session_id, "voice_profile": char_name, "language": lang,
                    "variant": variant, "char_count": len(cfg["text"]), "text": cfg["text"],
                    "instruct_used": instruct, "precision": "fp32", "speed_requested": FINAL_SPEED,
                    "acceleration_method": "ffmpeg atempo (local, CPU, pitch-preserving)",
                    "cuda_used": benchmark_log.NOT_AVAILABLE, "gpu_model": benchmark_log.NOT_AVAILABLE,
                    "model_load_s": benchmark_log.NOT_AVAILABLE,
                }
                t_submit = time.monotonic()
                try:
                    resp = req(gateway + "/v1/generate", gh_api, "POST",
                               {"text": cfg["text"], "voice": char_name, "instruct": instruct, "language": lang},
                               timeout=15)
                    job_id = resp["job_id"]
                    gen_row["job_id"] = job_id
                    t_running_state = None
                    job = None
                    while time.monotonic() < billable_deadline:
                        job = req(gateway + "/v1/jobs/" + job_id, gh_api, timeout=15)
                        if job.get("state") == "running" and t_running_state is None:
                            t_running_state = time.monotonic()
                        if job.get("state") in ("done", "error"):
                            break
                        time.sleep(2)
                    else:
                        gen_row["result"] = "cap_reached"
                        gen_rows.append(gen_row)
                        log(t0, "%s/%s: total billable cap reached while waiting." % (char_name, variant))
                        continue
                    t_done = time.monotonic()
                    gen_row["queue_wait_s"] = round((t_running_state or t_done) - t_submit, 1)
                    gen_row["generation_s"] = round(t_done - (t_running_state or t_submit), 1)
                    if job.get("state") != "done":
                        gen_row["result"] = "error"
                        gen_row["error"] = job.get("error")
                        gen_rows.append(gen_row)
                        log(t0, "%s/%s: FAILED - %s" % (char_name, variant, job.get("error")))
                        continue
                    gen_row["original_duration_s"] = job.get("audio_s")
                    gen_row["rtf"] = round(gen_row["generation_s"] / job["audio_s"], 2) if job.get("audio_s") else None
                    t_dl_start = time.monotonic()
                    audio_bytes = req(gateway + "/v1/jobs/%s/audio" % job_id, gh_api, timeout=30)
                    gen_row["download_s"] = round(time.monotonic() - t_dl_start, 1)

                    out_dir.mkdir(parents=True, exist_ok=True)
                    normal_path = out_dir / ("%s_%s_normal.wav" % (char_name, variant))
                    normal_path.write_bytes(audio_bytes)
                    with wave.open(str(normal_path), "rb") as w:
                        if w.getnframes() == 0:
                            raise RuntimeError("Downloaded WAV is empty")

                    final_path = out_dir / ("%s_%s_1.3x.wav" % (char_name, variant))
                    postproc_s = apply_atempo(normal_path, final_path, FINAL_SPEED)
                    gen_row["postproc_s"] = round(postproc_s, 2)
                    gen_row["final_duration_s"] = round(wav_duration_s(final_path), 2)

                    gen_row["total_request_to_file_s"] = round(time.monotonic() - t_submit, 1)
                    gen_row["result"] = "done"
                    gen_rows.append(gen_row)
                    first_generation_done = True
                    log(t0, "%s/%s: saved %s (%.2fs) and %s (%.2fs), RTF=%s" % (
                        char_name, variant, normal_path.name, gen_row["original_duration_s"],
                        final_path.name, gen_row["final_duration_s"], gen_row["rtf"]))
                except Exception as ex:  # noqa: BLE001
                    gen_row["result"] = "error"
                    gen_row["error"] = str(ex)
                    gen_rows.append(gen_row)
                    log(t0, "%s/%s: EXCEPTION - %s" % (char_name, variant, ex))
        stop_reason = "test_complete" if first_generation_done else "no_generation_succeeded"
    except Exception as ex:  # noqa: BLE001
        log(t0, "FAILED: %s" % ex)
        if stop_reason == "unknown":
            stop_reason = "exception"
    finally:
        log(t0, "Stopping...")
        try:
            req(guard_base + "/stop", gh, "POST")
        except Exception:
            pass
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            try:
                req(salad_v2 + "/stop", sh, "POST")
                break
            except urllib.error.HTTPError as ex:
                if ex.code == 400:
                    time.sleep(5)
                    continue
                break
        if watcher.poll() is None:
            try:
                watcher.terminate()
                watcher.wait(timeout=5)
            except Exception:
                try:
                    watcher.kill()
                except Exception:
                    pass
        confirmed = False
        for _ in range(60):
            gg = req(salad_v2, sh)
            sst = gg.get("current_state", {})
            cc = sst.get("instance_status_counts", {}) or {}
            if sst.get("status") == "stopped" and gg.get("pending_change") is False and all(cc.get(k, 0) == 0 for k in cc):
                confirmed = True
                break
            time.sleep(5)
        log(t0, "Stop confirmed: %s" % confirmed)

        t_end = time.monotonic()
        billable_s = round(t_end - t_running, 1) if t_running else 0.0
        free_s = round((t_running - t0) if t_running else (t_end - t0), 1)
        n_ok = sum(1 for r in gen_rows if r.get("result") == "done")
        total_audio_s = sum(float(r["final_duration_s"]) for r in gen_rows if r.get("result") == "done" and r.get("final_duration_s"))
        cost_est = round(billable_s / 3600 * session_row["price_per_hour_usd"], 4)
        session_row.update({
            "total_wall_s": round(t_end - t0, 1), "free_s": free_s, "billable_s": billable_s,
            "n_generations_requested": len(gen_rows), "n_generations_retrieved": n_ok,
            "total_audio_s": round(total_audio_s, 1),
            "cost_estimated_usd": cost_est, "cost_real_usd": benchmark_log.NOT_AVAILABLE,
            "cost_per_generation_usd": round(cost_est / n_ok, 4) if n_ok else benchmark_log.NOT_AVAILABLE,
            "cost_per_audio_minute_usd": round(cost_est / (total_audio_s / 60), 4) if total_audio_s else benchmark_log.NOT_AVAILABLE,
            "stop_reason": stop_reason,
        })
        for r in gen_rows:
            r["cost_estimated_usd"] = round(cost_est / max(len(gen_rows), 1), 4)
            r["cost_real_usd"] = benchmark_log.NOT_AVAILABLE
        benchmark_log.append_session(session_row)
        for r in gen_rows:
            benchmark_log.append_generation(r)
        report_path = benchmark_log.regenerate_report()
        print("\n=== SESSION SUMMARY ===")
        print(json.dumps(session_row, ensure_ascii=False, indent=2))
        print("\n=== GENERATIONS ===")
        print(json.dumps(gen_rows, ensure_ascii=False, indent=2))
        print("\nReport updated:", report_path)
        print("Audio files saved under:", out_dir)


if __name__ == "__main__":
    main()
