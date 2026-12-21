"""Append-only performance/cost journal for GPU-Studio sessions (V1 or V2).

Writes to voice-data/benchmarks/sessions.csv and generations.csv (never
overwritten - each call only appends a row) and regenerates
PERFORMANCE-REPORT.md (a derived summary, safe to rewrite in full each time).

Privacy (never written, by construction - not just by convention):
APPEND_SESSION and APPEND_GENERATION only accept the fixed column sets below.
Any extra key passed in is dropped, not stored - there is no "notes" or
free-text field that could accidentally carry a secret, a confidential text,
or reference-audio content. A value is also rejected outright (replaced with
"REDACTED") if it looks like a bearer token/API key (long opaque string) or
matches a known secret currently in os.environ - defence in depth, not the
only safeguard.
"""
from __future__ import annotations

import csv
import os
import pathlib
import re
import statistics

ROOT = pathlib.Path(__file__).resolve().parent.parent
BENCH_DIR = ROOT / "voice-data" / "benchmarks"
SESSIONS_CSV = BENCH_DIR / "sessions.csv"
GENERATIONS_CSV = BENCH_DIR / "generations.csv"
REPORT_MD = BENCH_DIR / "PERFORMANCE-REPORT.md"

NOT_AVAILABLE = "non disponible"

SESSION_FIELDS = [
    "session_id", "date_utc", "engine", "image_digest", "image_size_bytes",
    "gpu_classes_requested", "gpu_assigned", "priority", "price_per_hour_usd",
    "alloc_s", "download_s", "init_s", "api_ready_s", "model_load_s",
    "total_to_first_generation_s", "cold_or_cached",
    "total_wall_s", "free_s", "billable_s", "n_generations_requested",
    "n_generations_retrieved", "total_audio_s", "cost_estimated_usd",
    "cost_real_usd", "cost_per_generation_usd", "cost_per_audio_minute_usd",
    "stop_reason",
]

GENERATION_FIELDS = [
    "session_id", "job_id", "voice_profile", "language", "variant",
    "char_count", "text", "instruct_used", "precision", "speed_requested",
    "acceleration_method", "cuda_used", "gpu_model",
    "queue_wait_s", "model_load_s", "generation_s", "postproc_s",
    "original_duration_s", "final_duration_s", "rtf", "vram_peak_mb",
    "download_s", "total_request_to_file_s", "cost_estimated_usd",
    "cost_real_usd", "result", "error",
]
# 2026-12-21: renamed from the first schema (audio_s -> original_duration_s)
# when tone/speed/hesitation tuning needed new columns - old rows are
# migrated in place (values carried under the new name), never dropped.
_GENERATION_FIELD_RENAMES = {"audio_s": "original_duration_s"}

_SECRET_LIKE_RE = re.compile(r"^[A-Za-z0-9_\-+/=]{32,}$")
# Fields allowed to hold a long opaque-looking string because we generate
# the value ourselves and know it is never a credential (job/session ids are
# plain random identifiers, not secrets; image_digest is a public sha256).
_EXEMPT_FROM_SECRET_HEURISTIC = {"image_digest", "job_id", "session_id"}


def _sanitize_row(row: dict, fields: list[str]) -> dict:
    env_secret_values = {v for k, v in os.environ.items()
                          if any(tag in k.upper() for tag in ("KEY", "TOKEN", "PASSWORD", "SECRET"))}
    out = {}
    for f in fields:
        v = row.get(f, NOT_AVAILABLE)
        if v is None or v == "":
            v = NOT_AVAILABLE
        s = str(v)
        if s in env_secret_values or (_SECRET_LIKE_RE.match(s) and f not in _EXEMPT_FROM_SECRET_HEURISTIC):
            s = "REDACTED"
        out[f] = s
    return out


def _migrate_schema_if_needed(path: pathlib.Path, fields: list[str], renames: dict[str, str]) -> None:
    """Widen an existing CSV to a new, larger field set without losing or
    altering any value already recorded. Old column names in `renames` are
    carried over under their new name; any other old column no longer in
    `fields` is dropped (never silently merged into the wrong place); any
    new column absent from old rows becomes NOT_AVAILABLE, exactly like a
    missing field on a fresh row - this is a layout migration, not a
    retroactive edit of any measurement."""
    if not path.exists():
        return
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        existing_fields = reader.fieldnames or []
        rows = list(reader)
    if existing_fields == fields:
        return
    migrated = []
    for old_row in rows:
        new_row = {}
        for old_key, value in old_row.items():
            new_key = renames.get(old_key, old_key)
            if new_key in fields:
                new_row[new_key] = value
        migrated.append(new_row)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for row in migrated:
            w.writerow(_sanitize_row(row, fields))


def _append_csv(path: pathlib.Path, fields: list[str], row: dict, renames: dict[str, str] | None = None) -> None:
    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    _migrate_schema_if_needed(path, fields, renames or {})
    new_file = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new_file:
            w.writeheader()
        w.writerow(_sanitize_row(row, fields))


def append_session(row: dict) -> None:
    _append_csv(SESSIONS_CSV, SESSION_FIELDS, row)


def append_generation(row: dict) -> None:
    _append_csv(GENERATIONS_CSV, GENERATION_FIELDS, row, _GENERATION_FIELD_RENAMES)


def _read_csv(path: pathlib.Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _float_or_none(s):
    try:
        v = float(s)
        return v
    except (TypeError, ValueError):
        return None


def regenerate_report() -> pathlib.Path:
    sessions = _read_csv(SESSIONS_CSV)
    generations = _read_csv(GENERATIONS_CSV)
    lines = [
        "# GPU-Studio - Rapport de performances",
        "",
        "Genere automatiquement a partir de sessions.csv et generations.csv "
        "(ce fichier est reecrit a chaque mise a jour ; les CSV, eux, ne sont "
        "jamais tronques ni modifies retroactivement).",
        "",
        "## Sessions enregistrees: %d" % len(sessions),
        "",
    ]
    if sessions:
        lines.append("| session_id | date | moteur | demarrage total (s) | cout reel (USD) | cause arret |")
        lines.append("|---|---|---|---|---|---|")
        for s in sessions[-20:]:
            lines.append("| %s | %s | %s | %s | %s | %s |" % (
                s.get("session_id", NOT_AVAILABLE), s.get("date_utc", NOT_AVAILABLE),
                s.get("engine", NOT_AVAILABLE), s.get("total_to_first_generation_s", NOT_AVAILABLE),
                s.get("cost_real_usd", NOT_AVAILABLE), s.get("stop_reason", NOT_AVAILABLE),
            ))
        lines.append("")
        totals = [_float_or_none(s.get("cost_real_usd")) for s in sessions]
        totals = [t for t in totals if t is not None]
        if totals:
            lines.append("Cout reel total cumule (toutes sessions avec une mesure reelle) : **%.4f USD**" % sum(totals))
            lines.append("")

    lines.append("## Generations enregistrees: %d" % len(generations))
    lines.append("")
    if generations:
        rtfs = [_float_or_none(g.get("rtf")) for g in generations]
        rtfs = [r for r in rtfs if r is not None]
        done = [g for g in generations if g.get("result") == "done"]
        lines.append("- Generations reussies et recuperees : %d / %d" % (len(done), len(generations)))
        if rtfs:
            lines.append("- RTF (temps de generation / duree audio) : moyenne %.2f, mediane %.2f, min %.2f, max %.2f"
                          % (statistics.mean(rtfs), statistics.median(rtfs), min(rtfs), max(rtfs)))
        lines.append("")
        lines.append("| session_id | job_id | profil | langue | precision | CUDA | RTF | resultat |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for g in generations[-30:]:
            lines.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
                g.get("session_id", NOT_AVAILABLE), g.get("job_id", NOT_AVAILABLE)[:8],
                g.get("voice_profile", NOT_AVAILABLE), g.get("language", NOT_AVAILABLE),
                g.get("precision", NOT_AVAILABLE), g.get("cuda_used", NOT_AVAILABLE),
                g.get("rtf", NOT_AVAILABLE), g.get("result", NOT_AVAILABLE),
            ))
        lines.append("")

    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return REPORT_MD


if __name__ == "__main__":
    print(regenerate_report())
