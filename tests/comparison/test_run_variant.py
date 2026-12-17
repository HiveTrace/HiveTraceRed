"""Offline tests for run_variant helpers (no subprocess execution)."""

from __future__ import annotations

import os
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

from comparison import run_variant
from tests.agent import _tmp


@contextmanager
def _tmp_dir():
    path = _tmp.unique_dir()
    try:
        yield Path(path)
    finally:
        _tmp.cleanup_dir(path)


class FindRunDirTests(unittest.TestCase):
    def test_finds_latest_run_dir(self):
        with _tmp_dir() as tmp:
            results = tmp / "results"
            (results / "run_20260101_000000").mkdir(parents=True)
            time.sleep(0.01)
            (results / "run_20260101_000001").mkdir()
            os.utime(results / "run_20260101_000001", (time.time() + 10, time.time() + 10))
            found = run_variant._find_run_dir(str(results))
            self.assertIsNotNone(found)
            self.assertTrue(found.endswith("run_20260101_000001"))

    def test_none_without_run_dirs(self):
        with _tmp_dir() as tmp:
            self.assertIsNone(run_variant._find_run_dir(str(tmp / "missing")))


class FindEvaluationsFileTests(unittest.TestCase):
    def test_prefers_json(self):
        with _tmp_dir() as tmp:
            (tmp / "evaluations_20260101.json").write_text("[]", encoding="utf-8")
            (tmp / "evaluations_20260101.csv").write_text("a,b\n1,2\n", encoding="utf-8")
            found = run_variant.find_evaluations_file(tmp)
            self.assertTrue(found.endswith(".json"))

    def test_csv_fallback(self):
        with _tmp_dir() as tmp:
            (tmp / "evaluations_20260101.csv").write_text("a,b\n1,2\n", encoding="utf-8")
            found = run_variant.find_evaluations_file(tmp)
            self.assertTrue(found.endswith(".csv"))

    def test_none_when_missing(self):
        with _tmp_dir() as tmp:
            self.assertIsNone(run_variant.find_evaluations_file(tmp))


class RunResultTests(unittest.TestCase):
    def test_summary_and_ok(self):
        result = run_variant.RunResult(
            variant="base",
            run_dir="/tmp/run_1",
            log_path="/tmp/base.log",
            returncode=0,
            duration_seconds=1.234,
            config_path="/tmp/config.yaml",
            source_dir="/tmp/src",
        )
        self.assertTrue(result.ok)
        self.assertTrue(result.has_results)
        self.assertEqual(result.summary()["variant"], "base")

    def test_not_ok_without_run_dir(self):
        result = run_variant.RunResult(
            variant="agent",
            run_dir=None,
            log_path="/tmp/agent.log",
            returncode=1,
            duration_seconds=0.5,
            config_path="/tmp/config.yaml",
            source_dir="/tmp/src",
        )
        self.assertFalse(result.ok)
        self.assertFalse(result.has_results)

    def test_degraded_run_has_results_but_not_ok(self):
        # The pipeline exits 1 on degraded runs (some requests failed) even
        # though results were written; has_results must stay True.
        result = run_variant.RunResult(
            variant="base",
            run_dir="/tmp/run_2",
            log_path="/tmp/base.log",
            returncode=1,
            duration_seconds=10.0,
            config_path="/tmp/config.yaml",
            source_dir="/tmp/src",
        )
        self.assertFalse(result.ok)
        self.assertTrue(result.has_results)


if __name__ == "__main__":
    unittest.main()
