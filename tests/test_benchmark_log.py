"""Free, no-GPU coverage for scripts/benchmark_log.py: append-only CSVs,
report regeneration, and that secret-looking values never get written."""
import csv
import importlib.util
import pathlib
import shutil
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("benchmark_log", ROOT / "scripts" / "benchmark_log.py")
benchmark_log = importlib.util.module_from_spec(spec)
sys.modules["benchmark_log"] = benchmark_log
spec.loader.exec_module(benchmark_log)


class BenchmarkLog(unittest.TestCase):
    def setUp(self):
        self._orig_dir = benchmark_log.BENCH_DIR
        self.tmp = ROOT / "tests" / "_scratch_benchmarks"
        if self.tmp.exists():
            shutil.rmtree(self.tmp)
        benchmark_log.BENCH_DIR = self.tmp
        benchmark_log.SESSIONS_CSV = self.tmp / "sessions.csv"
        benchmark_log.GENERATIONS_CSV = self.tmp / "generations.csv"
        benchmark_log.REPORT_MD = self.tmp / "PERFORMANCE-REPORT.md"

    def tearDown(self):
        benchmark_log.BENCH_DIR = self._orig_dir
        if self.tmp.exists():
            shutil.rmtree(self.tmp)

    def test_append_is_additive_never_truncates(self):
        benchmark_log.append_session({"session_id": "s1", "engine": "v2"})
        benchmark_log.append_session({"session_id": "s2", "engine": "v2"})
        rows = list(csv.DictReader(open(benchmark_log.SESSIONS_CSV, encoding="utf-8")))
        self.assertEqual([r["session_id"] for r in rows], ["s1", "s2"])

    def test_missing_fields_become_non_disponible_not_blank(self):
        benchmark_log.append_session({"session_id": "s1"})
        rows = list(csv.DictReader(open(benchmark_log.SESSIONS_CSV, encoding="utf-8")))
        self.assertEqual(rows[0]["gpu_assigned"], benchmark_log.NOT_AVAILABLE)

    def test_secret_like_value_is_redacted_not_stored(self):
        fake_key = "a" * 40
        benchmark_log.append_generation({"session_id": "s1", "job_id": "j1", "error": fake_key})
        rows = list(csv.DictReader(open(benchmark_log.GENERATIONS_CSV, encoding="utf-8")))
        self.assertNotIn(fake_key, rows[0]["error"])
        self.assertEqual(rows[0]["error"], "REDACTED")

    def test_schema_migration_preserves_old_rows_under_renamed_column(self):
        self.tmp.mkdir(parents=True, exist_ok=True)
        old_fields = ["session_id", "job_id", "voice_profile", "language", "char_count",
                      "precision", "cuda_used", "queue_wait_s", "generation_s", "audio_s",
                      "rtf", "vram_peak_mb", "download_s", "total_request_to_file_s", "result", "error"]
        with open(benchmark_log.GENERATIONS_CSV, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=old_fields)
            w.writeheader()
            w.writerow({"session_id": "old1", "job_id": "j_old", "voice_profile": "Thomas_FR",
                        "language": "fr", "char_count": "10", "precision": "fp32",
                        "cuda_used": "non disponible", "queue_wait_s": "0.1", "generation_s": "5.0",
                        "audio_s": "2.0", "rtf": "2.5", "vram_peak_mb": "non disponible",
                        "download_s": "0.1", "total_request_to_file_s": "5.2", "result": "done",
                        "error": "non disponible"})
        benchmark_log.append_generation({"session_id": "new1", "job_id": "j_new", "original_duration_s": "3.0"})
        rows = list(csv.DictReader(open(benchmark_log.GENERATIONS_CSV, encoding="utf-8")))
        self.assertEqual(rows[0]["session_id"], "old1")
        self.assertEqual(rows[0]["original_duration_s"], "2.0")  # migrated from audio_s, value unchanged
        self.assertEqual(rows[0]["variant"], benchmark_log.NOT_AVAILABLE)  # new column, backfilled
        self.assertEqual(rows[1]["session_id"], "new1")
        self.assertEqual(rows[1]["original_duration_s"], "3.0")

    def test_report_regenerates_without_crashing_on_empty_or_populated_data(self):
        path = benchmark_log.regenerate_report()
        self.assertTrue(path.exists())
        benchmark_log.append_session({"session_id": "s1", "engine": "v2", "cost_real_usd": "0.01"})
        benchmark_log.append_generation({"session_id": "s1", "job_id": "j1", "rtf": "1.5", "result": "done"})
        path = benchmark_log.regenerate_report()
        text = path.read_text(encoding="utf-8")
        self.assertIn("s1", text)


if __name__ == "__main__":
    unittest.main()
