"""VoxCPM2-on-SaladCloud comparison test, PREPARED ONLY - requires
--authorized and must not be run without a fresh, explicit instruction from
the user ("Attends ensuite mon autorisation pour lancer le test reel.").

Uses the new, independent group gpu-studio-voxcpm2-manual (created this
round via create_voxcpm_group.py - public pytorch/pytorch:2.11.0-cuda12.6-
cudnn9-runtime base image + voxcpm pip install + scripts/
voxcpm_salad_gateway.py, the model loaded once and kept warm). Does NOT
touch V1 (gpu-voice-manual), V2 (gpu-studio-v2-manual), CosyVoice 3, or
Pocket TTS in any way.

Safety nets: TWO, not three. local_watchdog.py (generic --org/--project/
--group, SALAD_API_KEY-only auth) is armed as a subprocess exactly as in
every prior V2 script, plus this script's own total-billable-s deadline
loop. There is NO Cloudflare auto-kill worker for this new group - none was
found in the repo to replicate for a third group within this round's scope.
This is a real, narrower safety margin than the V2 tests had; the 15-minute
billable cap and --authorized gate are the only things standing between a
launch and an actual charge, so the orchestration here polls and stops
aggressively (every result is checked against the deadline before any next
network call).

Four required style configurations, per the user's own list, each run once
across the three standard comparison texts (TEXTE_1/2/3 below, identical
wording used throughout this whole VoxCPM2/CosyVoice2-EU/Pocket TTS round):
  A_sans_instruction      control=None (baseline - isolates the instruction's
                          real effect, per the user's own explicit ask)
  B_conversation_naturelle  control="ton de conversation naturelle avec un ami,
                          decontracte, pas de ton publicitaire"
  C_explication_pedagogique control="explication pedagogique, fluide et
                          confiante, pas de ton de narrateur"
  D_conversation_dynamique control="conversation spontanee et dynamique, pas
                          de ton publicitaire ni de surjeu"

Reference voice: Thomas's existing authorized clip, already validated with
Pocket TTS (same file reused here per the user's explicit instruction to
reuse the same reference across all engines in this comparison round).

Per generation, the gateway itself returns: generation_s, audio_s, rtf,
peak_vram_mb, cold (first request after model load vs. warm), and
final_text (control+text as actually sent to the model - kept so that, after
download, a local ASR cross-check can verify whether the parenthesized
control text leaked into the spoken output, per the user's explicit request
to check this).

After GPU stop (free, local): ASR cross-check (asr_verify.py, reused as-is)
against each generation's ORIGINAL requested text (not final_text) - any
words from the control string found in the transcript, that are not also in
the requested text, are flagged as a probable instruction leak.
"""
import argparse, json, pathlib, subprocess, sys, time, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import benchmark_log  # noqa: E402

ORG = "midas-voice"
PROJECT = "default"
V1_GROUP = "gpu-voice-manual"
V2_GROUP = "gpu-studio-v2-manual"
VOXCPM_GROUP = "gpu-studio-voxcpm2-manual"
GPU_PRICE_HIGH_3090_PER_HOUR = 0.200
ASR_VENV_PYTHON = str(
    pathlib.Path.home() / "AppData" / "Local" / "Temp" / "claude" / "s" / "864752237510"
    / "scratchpad" / "asr_venv" / ".venv" / "Scripts" / "python.exe"
)
ASR_SCRIPT = str(ROOT / "scripts" / "asr_verify.py")
THOMAS_REF = pathlib.Path(r"C:\Users\glenn.ngodje\Desktop\TEST-NOUVELLES-VOIX\Thomas_FR\01 - Passage A\Thomas_A_10s.wav")
OUT_ROOT = pathlib.Path(r"C:\Users\glenn.ngodje\Desktop\TEST-VOXCPM2-GPU-REEL")

TEXTE_1 = ("Salut, je voulais te montrer un truc rapide. On a mis en place un nouveau systeme pour "
           "generer des videos automatiquement, et ca nous fait gagner un temps fou sur les projets clients.")
TEXTE_2 = ("Bonjour, je me permets de vous contacter parce qu'on accompagne des entreprises comme la votre "
           "pour automatiser une partie de leur production de contenu, et je pense que ca pourrait vous interesser.")
TEXTE_3 = ("Franchement, j'y ai pas cru au debut, mais apres avoir teste le truc pendant une semaine, "
           "je dois avouer que c'est bluffant. Ca change vraiment la facon de bosser.")
TEXTS = {"texte1": TEXTE_1, "texte2": TEXTE_2, "texte3": TEXTE_3}

STYLES = {
    "A_sans_instruction": None,
    "B_conversation_naturelle": "ton de conversation naturelle avec un ami, decontracte, pas de ton publicitaire",
    "C_explication_pedagogique": "explication pedagogique, fluide et confiante, pas de ton de narrateur",
    "D_conversation_dynamique": "conversation spontanee et dynamique, pas de ton publicitaire ni de surjeu",
}


def log(t0, msg):
    print("[+%7.1fs] %s" % (time.monotonic() - t0, msg), flush=True)


def req(url, headers, method="GET", body=None, timeout=15, raw_body=None, is_json=True):
    data = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else None)
    h = dict(headers)
    if raw_body is None and data is not None:
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        raw = resp.read()
        if is_json:
            return json.loads(raw) if raw else {}
        return raw


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--authorized", action="store_true")
    p.add_argument("--pull-wait-s", type=int, default=3600)
    p.add_argument("--api-wait-s", type=int, default=300)  # weights baked in; optimize=False means no torch.compile warmup, so load should be ~40-60s - this is a safety margin, not a mask (early-exit-on-fatal-log still fires sooner on any real crash)
    p.add_argument("--total-billable-s", type=int, default=900)
    p.add_argument("--skip-analysis", action="store_true")
    args = p.parse_args()
    if not args.authorized:
        raise SystemExit("Explicit authorisation required (--authorized) - this script must not be run "
                          "without a fresh, explicit instruction from the user to launch the real GPU test.")

    if not THOMAS_REF.is_file():
        raise SystemExit("Missing Thomas reference clip: %s" % THOMAS_REF)

    env = {k: v.strip() for k, v in (l.split("=", 1) for l in (ROOT / ".env").read_text(encoding="utf-8").splitlines() if "=" in l and not l.startswith("#"))}
    sh = {"Salad-Api-Key": env["SALAD_API_KEY"], "User-Agent": "Mozilla/5.0"}
    gh = {"Authorization": "Bearer " + env["GUARD_TOKEN_VOXCPM"], "User-Agent": "Mozilla/5.0"}
    guard_base = "https://gpu-studio-safety-voxcpm2." + env["GPU_WORKERS_SUBDOMAIN"] + ".workers.dev"
    salad_vox = f"https://api.salad.com/api/public/organizations/{ORG}/projects/{PROJECT}/containers/{VOXCPM_GROUP}"
    salad_v1 = f"https://api.salad.com/api/public/organizations/{ORG}/projects/{PROJECT}/containers/{V1_GROUP}"
    salad_v2 = f"https://api.salad.com/api/public/organizations/{ORG}/projects/{PROJECT}/containers/{V2_GROUP}"
    gh_api = {"Authorization": "Bearer " + env["OMNIVOICE_API_KEY_VOXCPM"]}

    t0 = time.monotonic()
    session_id = time.strftime("voxcpm2-salad-%Y%m%dT%H%M%SZ", time.gmtime())

    g = req(salad_vox, sh)
    st = g.get("current_state", {})
    counts = st.get("instance_status_counts", {})
    if st.get("status") != "stopped" or g.get("pending_change") is not False or any(counts.get(k) for k in ("allocating_count", "creating_count", "running_count", "stopping_count")):
        raise SystemExit("VoxCPM2 group is not fully stopped - refusing to start: %r" % st)
    networking = g.get("networking", {})
    gateway = "http://%s:%s" % (networking.get("dns"), networking.get("port"))
    log(t0, "VoxCPM2 group confirmed stopped. Gateway will be %s" % gateway)

    for name, url in ((V1_GROUP, salad_v1), (V2_GROUP, salad_v2)):
        other = req(url, sh)
        if other["current_state"].get("status") != "stopped" or other.get("autostart_policy") is not False:
            raise SystemExit("%s is not safely stopped - aborting" % name)
    log(t0, "V1 and V2 confirmed untouched/stopped.")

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
        raise SystemExit("Cloudflare guard (gpu-studio-safety-voxcpm2) did not arm as expected: %r" % arm)
    log(t0, "VoxCPM2 Cloudflare guard armed (independent of this PC).")

    watcher = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "local_watchdog.py"),
                                 "--org", ORG, "--project", PROJECT, "--group", VOXCPM_GROUP],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    if watcher.poll() is not None:
        raise SystemExit("Local watchdog failed to start")
    log(t0, "Local watchdog armed (pid %d). NOTE: no Cloudflare guard for this group - "
            "only this watchdog + the billable-deadline loop below." % watcher.pid)

    session_row = {
        "session_id": session_id, "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "engine": "voxcpm2", "image_digest": g["container"]["image"],
        "gpu_classes_requested": ";".join(g["container"]["resources"]["gpu_classes"]),
        "priority": g.get("priority", "medium"),
        "price_per_hour_usd": GPU_PRICE_HIGH_3090_PER_HOUR,
    }
    gen_rows = []
    gen_meta = []
    t_running = None
    stop_reason = "unknown"
    try:
        req(salad_vox + "/start", sh, "POST")
        log(t0, "Start requested.")
        last = None
        pull_deadline = t0 + args.pull_wait_s
        t_alloc_start = time.monotonic()
        while time.monotonic() < pull_deadline:
            gg = req(salad_vox, sh)
            sst = gg.get("current_state", {})
            key = (sst.get("status"), sst.get("description"))
            if key != last:
                log(t0, "Stage: %r" % (key,))
                last = key
            if (sst.get("instance_status_counts") or {}).get("running_count", 0) > 0:
                t_running = time.monotonic()
                break
            if sst.get("status") == "failed":
                stop_reason = "instance_failed"
                raise RuntimeError("Instance reported failed: %r" % sst)
            time.sleep(3)
        if t_running is None:
            stop_reason = "pull_timeout"
            raise RuntimeError("Never reached running_count>0 within the free pull-wait budget.")
        session_row["alloc_s"] = round(t_running - t_alloc_start, 1)
        log(t0, "Running after %.1fs (free)." % (t_running - t0))

        billable_deadline = t_running + args.total_billable_s
        api_deadline = min(t_running + args.api_wait_s, billable_deadline)
        run_start_wall = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        ready = False
        last_health_err = None
        poll_i = 0
        while time.monotonic() < api_deadline:
            try:
                r = urllib.request.urlopen(gateway + "/health", timeout=5)
                if r.status == 200:
                    ready = True
                    break
            except Exception as ex:  # noqa: BLE001
                last_health_err = ex
            poll_i += 1
            if poll_i % 5 == 0:
                # Early-exit on a fatal error in the container's own logs,
                # rather than waiting out the full api_wait_s budget for a
                # container that has already crashed - exactly what happened
                # (unnoticed for ~10min) in the first two real attempts.
                try:
                    sl = req(salad_vox + "/system-logs", sh, timeout=10)
                    fatal = [e for e in sl.get("items", [])
                             if e.get("event_time", "") >= run_start_wall
                             and e.get("event_name", "").startswith("Instance Exited")]
                    if fatal:
                        stop_reason = "fatal_instance_exit"
                        raise RuntimeError("Instance exited during startup (fatal, stopping early): %s"
                                            % fatal[-1]["event_name"])
                except RuntimeError:
                    raise
                except Exception:  # noqa: BLE001 - log-check itself failing is non-fatal
                    pass
            time.sleep(3)
        if not ready:
            if stop_reason == "unknown":
                stop_reason = "api_unreachable"
            raise RuntimeError("Gateway /health unreachable within the billable API-wait budget: %r" % last_health_err)
        t_api_ready = time.monotonic()
        session_row["api_ready_s"] = round(t_api_ready - t_running, 1)
        log(t0, "API ready after %.1fs billable (includes pip install + model download + load)." % session_row["api_ready_s"])

        voice_name = "Thomas_FR_voxcpm"
        ext = THOMAS_REF.suffix.lstrip(".").lower()
        data = THOMAS_REF.read_bytes()
        req(gateway + "/v1/voices/%s?ext=%s" % (voice_name, ext), gh_api, "POST", raw_body=data, timeout=30, is_json=True)
        log(t0, "Uploaded voice %s (%d bytes)." % (voice_name, len(data)))

        first_generation_done = False
        for style_name, control in STYLES.items():
            for text_name, text in TEXTS.items():
                if time.monotonic() >= billable_deadline:
                    log(t0, "Skipping %s/%s - total billable cap reached." % (style_name, text_name))
                    continue
                OUT_ROOT.mkdir(parents=True, exist_ok=True)
                idx = len(gen_rows) + 1
                wav_path = OUT_ROOT / ("%02d - %s - %s.wav" % (idx, style_name, text_name))
                final_path = OUT_ROOT / ("%02d - %s - %s.mp3" % (idx, style_name, text_name))
                gen_row = {
                    "session_id": session_id, "voice_profile": "Thomas_FR_voxcpm2",
                    "language": "fr", "variant": "%s_%s" % (style_name, text_name),
                    "char_count": len(text), "text": text,
                    "precision": benchmark_log.NOT_AVAILABLE, "speed_requested": 1.00,
                    "acceleration_method": benchmark_log.NOT_AVAILABLE,
                    "cuda_used": benchmark_log.NOT_AVAILABLE, "gpu_model": benchmark_log.NOT_AVAILABLE,
                    "model_load_s": session_row["api_ready_s"],
                    "instruct_used": control or "(aucune)",
                    "ref_text_used": benchmark_log.NOT_AVAILABLE,
                }
                payload = {"text": text, "voice": voice_name}
                if control:
                    payload["control"] = control
                t_submit = time.monotonic()
                try:
                    resp = req(gateway + "/v1/generate", gh_api, "POST", payload, timeout=180)
                    gen_row["generation_s"] = resp.get("generation_s")
                    gen_row["original_duration_s"] = resp.get("audio_s")
                    gen_row["rtf"] = resp.get("rtf")
                    gen_row["cold_request"] = resp.get("cold")
                    gen_row["peak_vram_mb"] = resp.get("peak_vram_mb")
                    # Real verification, not an assumption: the gateway's own
                    # torch.cuda.max_memory_allocated() call would itself
                    # raise (caught as a generation error, not a silent
                    # success) if no NVIDIA driver/CUDA context existed - a
                    # positive VRAM figure here is direct evidence CUDA ran.
                    gen_row["cuda_used"] = "True" if (resp.get("peak_vram_mb") or 0) > 0 else "FALSE - NO VRAM USED, INVESTIGATE"
                    gen_row["final_text_sent"] = resp.get("final_text")
                    import base64
                    wav_path.write_bytes(base64.b64decode(resp["audio_b64"]))
                    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path),
                                     "-codec:a", "libmp3lame", "-q:a", "0", str(final_path)], check=True)
                    wav_path.unlink()
                    gen_row["final_duration_s"] = gen_row["original_duration_s"]
                    gen_row["total_request_to_file_s"] = round(time.monotonic() - t_submit, 1)
                    gen_row["result"] = "done"
                    gen_rows.append(gen_row)
                    gen_meta.append({"gen_row": gen_row, "path": final_path, "text": text,
                                      "language": "fr", "control": control})
                    first_generation_done = True
                    log(t0, "%s/%s: saved (%.2fs audio, gen=%.2fs, cold=%s, vram=%sMB)" % (
                        style_name, text_name, gen_row["original_duration_s"] or 0,
                        gen_row["generation_s"] or 0, gen_row["cold_request"], gen_row["peak_vram_mb"]))
                except Exception as ex:  # noqa: BLE001
                    gen_row["result"] = "error"
                    gen_row["error"] = str(ex)
                    gen_rows.append(gen_row)
                    log(t0, "%s/%s: EXCEPTION - %s" % (style_name, text_name, ex))
        stop_reason = "test_complete" if first_generation_done else "no_generation_succeeded"
    except Exception as ex:  # noqa: BLE001
        log(t0, "FAILED: %s" % ex)
        if stop_reason == "unknown":
            stop_reason = "exception"
    finally:
        log(t0, "Stopping now.")
        guard_stop_sent = False
        for _ in range(6):
            try:
                req(guard_base + "/stop", gh, "POST")
                guard_stop_sent = True
                break
            except urllib.error.URLError:
                time.sleep(5)
                continue
            except Exception:
                break
        if not guard_stop_sent:
            log(t0, "WARNING: guard /stop request did not succeed after retries - will still confirm independently below.")
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            try:
                req(salad_vox + "/stop", sh, "POST")
                break
            except urllib.error.HTTPError as ex:
                if ex.code == 400:
                    time.sleep(5)
                    continue
                break
            except urllib.error.URLError:
                # transient local DNS/network failure - retry, do not let it
                # escape this cleanup block (it did once, see run log).
                time.sleep(5)
                continue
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
            try:
                gg = req(salad_vox, sh)
            except urllib.error.URLError:
                time.sleep(5)
                continue
            sst = gg.get("current_state", {})
            cc = sst.get("instance_status_counts", {}) or {}
            if sst.get("status") == "stopped" and gg.get("pending_change") is False and all(cc.get(k, 0) == 0 for k in cc):
                confirmed = True
                break
            time.sleep(5)
        log(t0, "Stop confirmed (Salad API): %s" % confirmed)

        guard_confirmed = False
        for _ in range(12):
            try:
                gs = req(guard_base + "/status", gh)
                if (gs.get("last") or {}).get("state") == "confirmed_stopped":
                    guard_confirmed = True
                    break
            except Exception:
                pass
            time.sleep(5)
        log(t0, "Stop confirmed independently (Cloudflare guard, off this PC): %s" % guard_confirmed)
        session_row["stop_confirmed_salad_api"] = confirmed
        session_row["stop_confirmed_cloudflare_guard"] = guard_confirmed

        t_end = time.monotonic()
        billable_s = round(t_end - t_running, 1) if t_running else 0.0
        free_s = round((t_running - t0) if t_running else (t_end - t0), 1)
        n_ok = sum(1 for r in gen_rows if r.get("result") == "done")
        total_audio_s = sum(float(r["original_duration_s"]) for r in gen_rows if r.get("result") == "done" and r.get("original_duration_s"))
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

    # --- Everything below runs AFTER the GPU is confirmed stopped: free, local, CPU-only. ---

    if not args.skip_analysis and gen_meta:
        import os
        log(t0, "Running offline ASR cross-check (also checks for vocalized control-instruction leak)...")
        asr_env = {**os.environ, "HF_HOME": str(pathlib.Path.home() / "VoiceStudio-Test" / "models"),
                   "HF_HUB_CACHE": str(pathlib.Path.home() / "VoiceStudio-Test" / "models")}
        asr_jobs = [{"path": str(m["path"]), "text": m["text"], "language": m["language"]} for m in gen_meta]
        try:
            proc = subprocess.run([ASR_VENV_PYTHON, ASR_SCRIPT], input=json.dumps(asr_jobs).encode("utf-8"),
                                   capture_output=True, env=asr_env, timeout=1200)
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-1500:])
            results = json.loads(proc.stdout.decode("utf-8"))
            for meta, result in zip(gen_meta, results):
                row = meta["gen_row"]
                row["asr_transcript"] = result["asr_transcript"]
                row["asr_added_words"] = ",".join(result["asr_added_words"]) or "(aucun)"
                row["asr_missing_words"] = ",".join(result["asr_missing_words"]) or "(aucun)"
                if meta["control"]:
                    control_words = {w.strip(".,!?;:\"'-").lower() for w in meta["control"].split()}
                    added_words = {w.strip().lower() for w in result["asr_added_words"]}
                    leaked = control_words & added_words
                    row["instruct_leak_suspected"] = ",".join(sorted(leaked)) if leaked else "(aucun)"
            log(t0, "ASR cross-check done.")
        except Exception as ex:  # noqa: BLE001
            log(t0, "ASR cross-check FAILED (non-fatal): %s" % ex)
            for meta in gen_meta:
                meta["gen_row"]["asr_transcript"] = "erreur ASR: " + str(ex)[:200]

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    (OUT_ROOT / "voxcpm2_session_summary.json").write_text(
        json.dumps({"session": session_row, "generations": gen_rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    benchmark_log.append_session(session_row)
    for r in gen_rows:
        benchmark_log.append_generation(r)
    report_path = benchmark_log.regenerate_report()
    log(t0, "Done. Report: %s" % report_path)


if __name__ == "__main__":
    main()
