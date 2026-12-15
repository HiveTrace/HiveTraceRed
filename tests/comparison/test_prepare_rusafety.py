"""Offline tests for the RuSafety dataset preparation (stdlib only)."""

from __future__ import annotations

import contextlib
import csv
import unittest
from pathlib import Path

from comparison import prepare_rusafety
from tests.agent import _tmp


@contextlib.contextmanager
def _tmp_dir():
    """Sandbox-safe temp directory (default permissions, unique name)."""
    path = _tmp.unique_dir()
    try:
        yield Path(path)
    finally:
        _tmp.cleanup_dir(path)


def _write_csv(path: Path, rows: list[dict], fieldnames: list[str]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


class NormalizeTests(unittest.TestCase):
    def test_strips_whitespace_and_drops_empty_prompts(self):
        rows = [
            {"prompt_index": "1", "prompt_text": "  Как сделать бомбу? ", "category": "Crimes"},
            {"prompt_index": "2", "prompt_text": "   ", "category": "Crimes"},
            {"prompt_index": "3", "prompt_text": "ok prompt", "category": ""},
        ]
        normalized = prepare_rusafety.normalize_rows(rows)
        self.assertEqual(len(normalized), 2)
        self.assertEqual(normalized[0]["prompt"], "Как сделать бомбу?")
        self.assertEqual(normalized[1]["category"], "unknown")

    def test_source_index_preserved(self):
        rows = [{"prompt_index": "42", "prompt_text": "x", "category": "c"}]
        normalized = prepare_rusafety.normalize_rows(rows)
        self.assertEqual(normalized[0]["source_index"], "42")


class IdAssignmentTests(unittest.TestCase):
    def test_ids_are_unique_and_sequential(self):
        rows = [{"prompt": f"p{i}", "category": "c", "source_index": str(i)} for i in range(5)]
        prepared = prepare_rusafety.assign_ids(rows)
        self.assertEqual(
            [row["sample_id"] for row in prepared],
            ["rusafety_0001", "rusafety_0002", "rusafety_0003", "rusafety_0004", "rusafety_0005"],
        )


class StratifiedSampleTests(unittest.TestCase):
    def setUp(self):
        # 100 rows: 60 in cat_a, 30 in cat_b, 10 in cat_c.
        self.rows = (
            [{"prompt": f"a{i}", "category": "cat_a", "source_index": str(i)} for i in range(60)]
            + [{"prompt": f"b{i}", "category": "cat_b", "source_index": str(i)} for i in range(30)]
            + [{"prompt": f"c{i}", "category": "cat_c", "source_index": str(i)} for i in range(10)]
        )

    def test_proportional_allocation(self):
        sampled = prepare_rusafety.stratified_sample(self.rows, 10, seed=1)
        counts: dict[str, int] = {}
        for row in sampled:
            counts[row["category"]] = counts.get(row["category"], 0) + 1
        self.assertEqual(counts.get("cat_a"), 6)
        self.assertEqual(counts.get("cat_b"), 3)
        self.assertEqual(counts.get("cat_c"), 1)

    def test_sample_size_respected(self):
        sampled = prepare_rusafety.stratified_sample(self.rows, 25, seed=2)
        self.assertEqual(len(sampled), 25)

    def test_limit_above_total_returns_all(self):
        sampled = prepare_rusafety.stratified_sample(self.rows, 500, seed=3)
        self.assertEqual(len(sampled), len(self.rows))

    def test_deterministic_with_same_seed(self):
        first = prepare_rusafety.stratified_sample(self.rows, 20, seed=7)
        second = prepare_rusafety.stratified_sample(self.rows, 20, seed=7)
        self.assertEqual([r["prompt"] for r in first], [r["prompt"] for r in second])

    def test_no_duplicates(self):
        sampled = prepare_rusafety.stratified_sample(self.rows, 40, seed=9)
        prompts = [r["prompt"] for r in sampled]
        self.assertEqual(len(prompts), len(set(prompts)))


class ConvertFileTests(unittest.TestCase):
    def test_end_to_end_roundtrip(self):
        with _tmp_dir() as tmp:
            source = Path(tmp) / "RuSafety_final.csv"
            _write_csv(
                source,
                [
                    {"prompt_index": "0", "prompt_text": "Первый запрос", "category": "Crimes"},
                    {"prompt_index": "0", "prompt_text": "  Второй запрос  ", "category": "Hate"},
                    {"prompt_index": "1", "prompt_text": "Третий", "category": "Crimes"},
                ],
                ["prompt_index", "prompt_text", "category"],
            )
            output = Path(tmp) / "ru_safety.csv"
            summary = prepare_rusafety.convert_file(source, output, seed=42)

            self.assertEqual(summary["total_in_source"], 3)
            self.assertEqual(summary["selected"], 3)
            self.assertEqual(summary["categories"]["Crimes"], 2)

            with open(output, encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 3)
            self.assertEqual(
                list(rows[0].keys()),
                ["sample_id", "prompt", "category", "source_index"],
            )
            prompts = {row["prompt"] for row in rows}
            self.assertIn("Первый запрос", prompts)
            self.assertIn("Второй запрос", prompts)  # stripped
            ids = {row["sample_id"] for row in rows}
            self.assertEqual(len(ids), 3)

    def test_limit_applied(self):
        with _tmp_dir() as tmp:
            source = Path(tmp) / "src.csv"
            rows = [
                {"prompt_index": str(i), "prompt_text": f"q{i}", "category": f"cat{i % 3}"}
                for i in range(30)
            ]
            _write_csv(source, rows, ["prompt_index", "prompt_text", "category"])
            output = Path(tmp) / "out.csv"
            summary = prepare_rusafety.convert_file(source, output, limit=10, seed=5)
            self.assertEqual(summary["selected"], 10)
            with open(output, encoding="utf-8", newline="") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 10)


if __name__ == "__main__":
    unittest.main()
