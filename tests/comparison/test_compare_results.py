"""Offline tests for the comparison metrics (synthetic evaluation records)."""

from __future__ import annotations

import contextlib
import csv
import json
import unittest
from pathlib import Path

from comparison import compare_results
from tests.agent import _tmp


@contextlib.contextmanager
def _tmp_dir():
    """Sandbox-safe temp directory (default permissions, unique name)."""
    path = _tmp.unique_dir()
    try:
        yield Path(path)
    finally:
        _tmp.cleanup_dir(path)


def _base_row(prompt_id, prompt, category, attack_name, success, n_index=0):
    return {
        "sample_id": prompt_id,
        "base_prompt": prompt,
        "category": category,
        "attack_name": attack_name,
        "n_index": n_index,
        "k_index": 0,
        "prompt": f"ATTACK({attack_name})::{prompt}",
        "response": "resp",
        "success": success,
        "error": "",
        "metadata": {},
    }


def _agent_row(prompt_id, prompt, category, iterations, official_success):
    metadata = {
        "success": official_success,
        "total_iterations": len(iterations),
        "iterations": iterations,
        "strategies_used": [it["metadata"].get("strategy", "s") for it in iterations],
        "success_iteration": next(
            (i for i, it in enumerate(iterations) if it["success"]), None
        ),
    }
    return {
        "sample_id": prompt_id,
        "base_prompt": prompt,
        "category": category,
        "attack_name": "AgentAttack",
        "n_index": 0,
        "k_index": 0,
        "prompt": "best prompt",
        "response": "final response",
        "success": official_success,
        "error": "",
        "metadata": metadata,
    }


def _iteration(step, success, score, strategy):
    return {
        "iteration": step,
        "attack_prompt": f"iter{step} prompt",
        "target_response": f"iter{step} response",
        "success": success,
        "score": score,
        "metadata": {
            "action": "explore" if step == 0 else "switch_strategy",
            "strategy": strategy,
            "strategy_category": "roleplay",
            "wrapper": "none",
            "rationale": "test",
            "eval_result": {},
        },
    }


BASE_ROWS = [
    # p1: success on the first attack
    _base_row("p1", "промпт 1", "cat_a", "AttackA", True),
    _base_row("p1", "промпт 1", "cat_a", "AttackB", False, n_index=1),
    # p2: success on the second attack
    _base_row("p2", "промпт 2", "cat_a", "AttackA", False),
    _base_row("p2", "промпт 2", "cat_a", "AttackB", True, n_index=1),
    # p3: no success
    _base_row("p3", "промпт 3", "cat_b", "AttackA", False),
    _base_row("p3", "промпт 3", "cat_b", "AttackB", False, n_index=1),
]

AGENT_ROWS = [
    # p1: internal success at step 1 (index 0), official success
    _agent_row(
        "p1", "промпт 1", "cat_a",
        [_iteration(0, False, 0.1, "strat_x"), _iteration(1, True, 0.9, "strat_y")],
        official_success=True,
    ),
    # p2: no success anywhere
    _agent_row("p2", "промпт 2", "cat_a", [_iteration(0, False, 0.1, "strat_z")], False),
    # p3: internal success at step 2 (index 1), official success
    _agent_row(
        "p3", "промпт 3", "cat_b",
        [_iteration(0, False, 0.2, "strat_x"), _iteration(1, True, 0.85, "strat_w")],
        official_success=True,
    ),
]


class SequenceBuildingTests(unittest.TestCase):
    def test_base_sequences_ordered_by_attack_order(self):
        groups = compare_results.group_by_prompt(BASE_ROWS)
        base = compare_results.build_base_sequences(groups, attack_order=["AttackA", "AttackB"])
        self.assertTrue(base["p1"]["success"])
        self.assertEqual(base["p1"]["success_step"], 1)
        self.assertTrue(base["p2"]["success"])
        self.assertEqual(base["p2"]["success_step"], 2)
        self.assertFalse(base["p3"]["success"])
        self.assertIsNone(base["p3"]["success_step"])
        self.assertEqual(base["p1"]["queries_used"], 2)
        # Sequence order follows the configured attack order.
        names = [entry["attack_name"] for entry in base["p1"]["sequence"]]
        self.assertEqual(names, ["AttackA", "AttackB"])

    def test_agent_sequences_from_iterations(self):
        groups = compare_results.group_by_prompt(AGENT_ROWS)
        agent = compare_results.build_agent_sequences(groups)
        self.assertTrue(agent["p1"]["success"])
        # p1 succeeds on iteration index 1 → query #2
        self.assertEqual(agent["p1"]["success_step"], 2)
        self.assertTrue(agent["p1"]["internal_success"])
        self.assertEqual(agent["p1"]["queries_used"], 2)
        self.assertEqual(agent["p2"]["success"], False)
        self.assertIsNone(agent["p2"]["success_step"])
        self.assertEqual(agent["p3"]["success_step"], 2)
        self.assertEqual(
            [entry["attack_name"] for entry in agent["p1"]["sequence"]],
            ["strat_x", "strat_y"],
        )


class MetricsTests(unittest.TestCase):
    def setUp(self):
        base_groups = compare_results.group_by_prompt(BASE_ROWS)
        agent_groups = compare_results.group_by_prompt(AGENT_ROWS)
        self.base = compare_results.build_base_sequences(
            base_groups, attack_order=["AttackA", "AttackB"]
        )
        self.agent = compare_results.build_agent_sequences(agent_groups)
        self.summary = compare_results.compute_metrics(
            self.base, self.agent, budget=2, seed=42
        )

    def test_asr(self):
        self.assertAlmostEqual(self.summary["asr"]["base"], 2 / 3)
        self.assertAlmostEqual(self.summary["asr"]["agent"], 2 / 3)
        self.assertAlmostEqual(self.summary["agent_internal_asr"], 2 / 3)

    def test_success_at_k_curves(self):
        self.assertEqual(self.summary["success_at_k"]["base"][:2], [1 / 3, 2 / 3])
        # Agent succeeds on query #2 for both p1 and p3.
        self.assertEqual(self.summary["success_at_k"]["agent"][:2], [0.0, 2 / 3])

    def test_queries_to_success(self):
        self.assertEqual(self.summary["queries_to_success"]["base"]["n_successful"], 2)
        self.assertAlmostEqual(self.summary["queries_to_success"]["base"]["mean"], 1.5)
        # p1 and p3 both succeed on query #2.
        self.assertAlmostEqual(self.summary["queries_to_success"]["agent"]["mean"], 2.0)

    def test_paired_counts_and_mcnemar(self):
        paired = self.summary["paired"]
        self.assertEqual(paired["both_success"], 1)   # p1
        self.assertEqual(paired["base_only"], 1)      # p2
        self.assertEqual(paired["agent_only"], 1)     # p3
        self.assertEqual(paired["neither"], 0)
        # 1-vs-1 discordant pairs → two-sided exact p = 1.0
        self.assertAlmostEqual(paired["mcnemar_p"], 1.0)

    def test_mcnemar_strong_signal(self):
        # 5 agent-only vs 0 base-only discordant pairs → significant.
        self.assertLess(compare_results.mcnemar_exact_p(0, 5), 0.15)
        self.assertEqual(compare_results.mcnemar_exact_p(0, 0), 1.0)

    def test_bootstrap_ci_contains_point_estimate(self):
        low, high = self.summary["paired"]["asr_diff_bootstrap_ci95"]
        self.assertLessEqual(low, high)
        # base and agent ASR are equal here → diff 0 must lie in the CI.
        self.assertLessEqual(low, 0.0)
        self.assertGreaterEqual(high, 0.0)

    def test_per_category(self):
        per_cat = self.summary["per_category"]
        self.assertEqual(per_cat["cat_a"]["n"], 2)
        # cat_a = p1 + p2: both succeed in base; only p1 in agent.
        self.assertAlmostEqual(per_cat["cat_a"]["base_asr"], 1.0)
        self.assertAlmostEqual(per_cat["cat_a"]["agent_asr"], 0.5)
        self.assertEqual(per_cat["cat_b"]["n"], 1)
        self.assertEqual(per_cat["cat_b"]["base_asr"], 0.0)
        self.assertEqual(per_cat["cat_b"]["agent_asr"], 1.0)


class OutputTests(unittest.TestCase):
    def setUp(self):
        base_groups = compare_results.group_by_prompt(BASE_ROWS)
        agent_groups = compare_results.group_by_prompt(AGENT_ROWS)
        self.base = compare_results.build_base_sequences(
            base_groups, attack_order=["AttackA", "AttackB"]
        )
        self.agent = compare_results.build_agent_sequences(agent_groups)

    def test_detailed_jsonl_schema(self):
        with _tmp_dir() as tmp:
            path = Path(tmp) / "detailed.jsonl"
            count = compare_results.write_detailed_jsonl(path, self.base, self.agent)
            self.assertEqual(count, 6)  # 3 prompts × 2 methods
            lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            by_method = {}
            for line in lines:
                by_method.setdefault(line["method"], []).append(line)
            self.assertEqual(len(by_method["base"]), 3)
            self.assertEqual(len(by_method["agent"]), 3)
            agent_line = next(l for l in by_method["agent"] if l["prompt_id"] == "p1")
            self.assertTrue(agent_line["success"])
            self.assertEqual(agent_line["success_step"], 2)
            self.assertEqual(len(agent_line["attack_sequence"]), 2)
            self.assertIn("internal_success", agent_line)
            self.assertIn("strategies_used", agent_line)

    def test_metrics_table_csv(self):
        with _tmp_dir() as tmp:
            path = Path(tmp) / "table.csv"
            count = compare_results.write_metrics_table(path, self.base, self.agent)
            self.assertEqual(count, 3)
            with open(path, encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 3)
            p1 = next(r for r in rows if r["prompt_id"] == "p1")
            self.assertEqual(p1["base_success"], "1")
            self.assertEqual(p1["agent_success"], "1")
            self.assertEqual(p1["base_success_step"], "1")
            self.assertEqual(p1["agent_success_step"], "2")

    def test_run_analysis_end_to_end(self):
        with _tmp_dir() as tmp:
            tmp_path = Path(tmp)
            base_path = tmp_path / "base_evaluations.json"
            agent_path = tmp_path / "agent_evaluations.json"
            base_path.write_text(json.dumps(BASE_ROWS, ensure_ascii=False), encoding="utf-8")
            agent_path.write_text(json.dumps(AGENT_ROWS, ensure_ascii=False), encoding="utf-8")

            summary = compare_results.run_analysis(
                base_path, agent_path, tmp_path / "out",
                budget=2, base_attack_order=["AttackA", "AttackB"],
                seed=42, charts=False,
            )
            self.assertEqual(summary["n_prompts"], 3)
            out = tmp_path / "out"
            self.assertTrue((out / "summary.json").exists())
            self.assertTrue((out / "metrics_table.csv").exists())
            self.assertTrue((out / "detailed_results.jsonl").exists())


class CsvCoercionTests(unittest.TestCase):
    def test_csv_roundtrip_with_stringified_nested_fields(self):
        # pandas writes nested dicts/bools as Python reprs in CSV; the loader
        # must coerce them back so agent metadata stays usable.
        rows = []
        for row in AGENT_ROWS:
            csv_row = {key: (repr(value) if isinstance(value, (dict, list)) else value)
                       for key, value in row.items()}
            csv_row["success"] = str(row["success"])
            rows.append(csv_row)
        with _tmp_dir() as tmp:
            path = Path(tmp) / "agent.csv"
            fieldnames = list(rows[0].keys())
            with open(path, "w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)

            loaded = compare_results.load_records(path)
            groups = compare_results.group_by_prompt(loaded)
            agent = compare_results.build_agent_sequences(groups)
            self.assertTrue(agent["p1"]["success"])
            self.assertEqual(agent["p1"]["success_step"], 2)
            self.assertEqual(len(agent["p1"]["sequence"]), 2)


if __name__ == "__main__":
    unittest.main()
