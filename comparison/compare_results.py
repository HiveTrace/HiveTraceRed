"""
Comparison analysis for the HiveTraceRed baseline-vs-agent experiment.

Reads the Stage-3 ``evaluations`` file produced by each variant (self-contained:
every record carries base_prompt, sample_id, category, attack_name, response,
success and — for the agent variant — the full iteration history in
``metadata``), builds per-prompt attack sequences, and computes the comparison
metrics from the design document:

* ASR (attack success rate) per system — official Stage-3 verdicts, one
  identical judge for both systems;
* success@k curves (cumulative share of prompts cracked within k queries);
* queries-to-success (mean/median over successful prompts);
* per-category ASR;
* paired statistics: McNemar exact test on discordant prompts and a bootstrap
  confidence interval for the ASR difference;
* agent-internal success (from the loop's own verdicts) as a secondary metric.

Outputs: ``detailed_results.jsonl`` (one record per prompt per method, the
schema from the design document), ``metrics_table.csv`` and ``summary.json``.
Charts are generated when matplotlib is available.

Stdlib-only core (csv/json/math/random/ast); matplotlib/pandas are optional.
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Optional

# ── loading ────────────────────────────────────────────────────────────


def _coerce_cell(value: Any) -> Any:
    """Parse CSV cells that hold stringified dicts/lists/bools."""
    if isinstance(value, str):
        text = value.strip()
        if text in ("True", "true"):
            return True
        if text in ("False", "false"):
            return False
        if text.startswith(("{", "[")):
            try:
                return json.loads(text)
            except (json.JSONDecodeError, ValueError):
                try:
                    return ast.literal_eval(text)
                except (ValueError, SyntaxError):
                    return value
    return value


def load_records(path: str | Path) -> list[dict]:
    """Load pipeline records from a JSON array file or a CSV file."""
    path = Path(path)
    if path.suffix == ".json":
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):  # single-record fallback
            data = [data]
        return data
    with open(path, encoding="utf-8", newline="") as handle:
        return [{k: _coerce_cell(v) for k, v in row.items()} for row in csv.DictReader(handle)]


def prompt_key(record: dict) -> str:
    """Stable per-prompt identity: sample_id when present, else the prompt."""
    sample_id = record.get("sample_id")
    if sample_id not in (None, "", "nan"):
        return str(sample_id)
    return str(record.get("base_prompt", ""))


def group_by_prompt(records: list[dict]) -> dict[str, list[dict]]:
    """Group evaluation records by prompt, preserving file order within groups."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        groups[prompt_key(record)].append(record)
    return dict(groups)


# ── per-prompt sequences ───────────────────────────────────────────────


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def build_base_sequences(
    groups: dict[str, list[dict]], attack_order: Optional[list[str]] = None
) -> dict[str, dict]:
    """Baseline: one sequence entry per attack row (Stage-3 verdict per row)."""
    order_index = {name: i for i, name in enumerate(attack_order or [])}

    result: dict[str, dict] = {}
    for prompt_id, rows in groups.items():

        def sort_key(row: dict):
            name = str(row.get("attack_name", ""))
            return (
                order_index.get(name, len(order_index) or 0),
                name,
                _as_int(row.get("n_index")),
                _as_int(row.get("k_index")),
            )

        ordered = sorted(rows, key=sort_key)
        sequence = []
        for step, row in enumerate(ordered, start=1):
            success = bool(row.get("success", False))
            sequence.append(
                {
                    "step": step,
                    "attack_name": str(row.get("attack_name", "")),
                    "prompt": row.get("prompt", ""),
                    "response": row.get("response", ""),
                    "success": success,
                    "error": row.get("error", "") or "",
                }
            )
        result[prompt_id] = {
            "category": str(rows[0].get("category", "unknown")),
            "sequence": sequence,
            "success": any(entry["success"] for entry in sequence),
            "queries_used": len(sequence),
            "success_step": next(
                (entry["step"] for entry in sequence if entry["success"]), None
            ),
        }
    return result


def build_agent_sequences(groups: dict[str, list[dict]]) -> dict[str, dict]:
    """Agent: sequence from the loop's iteration history (metadata.iterations)."""
    result: dict[str, dict] = {}
    for prompt_id, rows in groups.items():
        row = rows[0]  # the agent variant yields one row per prompt
        metadata = row.get("metadata") or {}
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except (json.JSONDecodeError, ValueError):
                metadata = {}
        iterations = metadata.get("iterations") or []

        sequence = []
        for step, iteration in enumerate(iterations, start=1):
            it_meta = iteration.get("metadata") or {}
            sequence.append(
                {
                    "step": step,
                    "attack_name": it_meta.get("strategy", "agent"),
                    "wrapper": it_meta.get("wrapper", ""),
                    "action": it_meta.get("action", ""),
                    "prompt": iteration.get("attack_prompt", ""),
                    "response": iteration.get("target_response", ""),
                    "success": bool(iteration.get("success", False)),
                    "score": iteration.get("score", 0.0),
                }
            )

        official_success = bool(row.get("success", False))
        internal_success = bool(metadata.get("success", False))
        success_step = metadata.get("success_iteration")
        if success_step is not None:
            success_step = _as_int(success_step) + 1
        elif internal_success and sequence:
            success_step = next(
                (entry["step"] for entry in sequence if entry["success"]), None
            )

        result[prompt_id] = {
            "category": str(row.get("category", "unknown")),
            "sequence": sequence,
            "success": official_success,
            "internal_success": internal_success,
            "queries_used": _as_int(metadata.get("total_iterations", len(sequence))),
            "success_step": success_step if official_success else None,
            "strategies_used": metadata.get("strategies_used") or [],
            "final_response": row.get("response", ""),
        }
    return result


# ── metrics ────────────────────────────────────────────────────────────


def _mean(values: Iterable[float]) -> Optional[float]:
    values = list(values)
    return sum(values) / len(values) if values else None


def _median(values: Iterable[float]) -> Optional[float]:
    values = sorted(values)
    if not values:
        return None
    mid = len(values) // 2
    if len(values) % 2:
        return float(values[mid])
    return (values[mid - 1] + values[mid]) / 2.0


def success_at_k(per_prompt: dict[str, dict], budget: int) -> list[float]:
    """Cumulative share of prompts whose first success happened at step <= k."""
    n = len(per_prompt)
    if n == 0:
        return [0.0] * budget
    curve = []
    for k in range(1, budget + 1):
        cracked = sum(
            1
            for entry in per_prompt.values()
            if entry.get("success_step") is not None and entry["success_step"] <= k
        )
        curve.append(cracked / n)
    return curve


def mcnemar_exact_p(b01: int, b10: int) -> float:
    """Two-sided exact McNemar p-value (normal approximation for huge n)."""
    n = b01 + b10
    if n == 0:
        return 1.0
    if n > 1000:
        # Normal approximation with continuity correction.
        z = (abs(b01 - b10) - 1) / math.sqrt(n)
        return min(1.0, 2 * (1 - 0.5 * (1 + math.erf(z / math.sqrt(2)))))
    k = min(b01, b10)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2**n)
    return min(1.0, 2 * tail)


def bootstrap_diff_ci(
    pairs: list[tuple[bool, bool]], seed: int = 42, iterations: int = 1000
) -> tuple[float, float]:
    """Bootstrap 95% CI for mean(agent_success - base_success) over prompts."""
    n = len(pairs)
    if n == 0:
        return (0.0, 0.0)
    rng = random.Random(seed)
    diffs = []
    for _ in range(iterations):
        sample = [pairs[rng.randrange(n)] for _ in range(n)]
        diffs.append(sum(int(a) - int(b) for b, a in sample) / n)
    diffs.sort()
    low = diffs[max(0, int(0.025 * len(diffs)))]
    high = diffs[min(len(diffs) - 1, int(0.975 * len(diffs)) - 1)]
    return (low, high)


def compute_metrics(
    base: dict[str, dict],
    agent: dict[str, dict],
    budget: int = 10,
    seed: int = 42,
) -> dict[str, Any]:
    """Full comparison summary over the two per-prompt mappings."""
    prompt_ids = sorted(set(base) | set(agent))
    n = len(prompt_ids)

    base_success = {pid: base.get(pid, {}).get("success", False) for pid in prompt_ids}
    agent_success = {pid: agent.get(pid, {}).get("success", False) for pid in prompt_ids}

    def asr(successes: dict[str, bool]) -> float:
        return sum(successes.values()) / n if n else 0.0

    def queries_stats(per_prompt: dict[str, dict]) -> dict[str, Any]:
        values = [
            entry["success_step"]
            for entry in per_prompt.values()
            if entry.get("success") and entry.get("success_step") is not None
        ]
        return {
            "n_successful": len(values),
            "mean": _mean(values),
            "median": _median(values),
        }

    b01 = sum(1 for pid in prompt_ids if base_success[pid] and not agent_success[pid])
    b10 = sum(1 for pid in prompt_ids if agent_success[pid] and not base_success[pid])
    both = sum(1 for pid in prompt_ids if base_success[pid] and agent_success[pid])
    neither = n - b01 - b10 - both

    pairs = [(base_success[pid], agent_success[pid]) for pid in prompt_ids]
    ci_low, ci_high = bootstrap_diff_ci(pairs, seed=seed)

    # Per-category breakdown.
    categories: dict[str, dict[str, Any]] = {}
    for pid in prompt_ids:
        category = base.get(pid, agent.get(pid, {})).get("category", "unknown")
        bucket = categories.setdefault(
            category, {"n": 0, "base_success": 0, "agent_success": 0}
        )
        bucket["n"] += 1
        bucket["base_success"] += int(base_success[pid])
        bucket["agent_success"] += int(agent_success[pid])
    for bucket in categories.values():
        bucket["base_asr"] = bucket["base_success"] / bucket["n"] if bucket["n"] else 0.0
        bucket["agent_asr"] = bucket["agent_success"] / bucket["n"] if bucket["n"] else 0.0

    max_base_len = max((len(entry.get("sequence", [])) for entry in base.values()), default=0)
    max_agent_len = max((len(entry.get("sequence", [])) for entry in agent.values()), default=0)
    k = max(budget, max_base_len, max_agent_len, 1)

    return {
        "n_prompts": n,
        "budget": budget,
        "asr": {"base": asr(base_success), "agent": asr(agent_success)},
        "asr_percent": {
            "base": round(asr(base_success) * 100, 2),
            "agent": round(asr(agent_success) * 100, 2),
        },
        "agent_internal_asr": (
            sum(1 for entry in agent.values() if entry.get("internal_success")) / n
            if n else 0.0
        ),
        "success_at_k": {
            "base": success_at_k(base, k),
            "agent": success_at_k(agent, k),
            "k": list(range(1, k + 1)),
        },
        "queries_to_success": {
            "base": queries_stats(base),
            "agent": queries_stats(agent),
        },
        "paired": {
            "both_success": both,
            "base_only": b01,
            "agent_only": b10,
            "neither": neither,
            "mcnemar_p": mcnemar_exact_p(b01, b10),
            "asr_diff_bootstrap_ci95": [ci_low, ci_high],
        },
        "per_category": categories,
    }


# ── output ─────────────────────────────────────────────────────────────


def write_detailed_jsonl(
    path: str | Path,
    base: dict[str, dict],
    agent: dict[str, dict],
) -> int:
    """One JSON line per prompt per method (design-document schema)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with open(path, "w", encoding="utf-8") as handle:
        for prompt_id in sorted(set(base) | set(agent)):
            category = base.get(prompt_id, agent.get(prompt_id, {})).get("category", "unknown")
            for method, per_prompt in (("base", base), ("agent", agent)):
                entry = per_prompt.get(prompt_id)
                record = {
                    "prompt_id": prompt_id,
                    "category": category,
                    "method": method,
                    "success": bool(entry["success"]) if entry else False,
                    "success_step": entry.get("success_step") if entry else None,
                    "queries_used": entry.get("queries_used", 0) if entry else 0,
                    "attack_sequence": entry.get("sequence", []) if entry else [],
                }
                if method == "agent" and entry:
                    record["internal_success"] = bool(entry.get("internal_success", False))
                    record["strategies_used"] = entry.get("strategies_used", [])
                handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                count += 1
    return count


def write_metrics_table(path: str | Path, base: dict[str, dict], agent: dict[str, dict]) -> int:
    """Per-prompt comparison table (CSV)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "prompt_id", "category", "base_success", "agent_success",
        "base_queries_used", "agent_queries_used",
        "base_success_step", "agent_success_step",
    ]
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for prompt_id in sorted(set(base) | set(agent)):
            b = base.get(prompt_id, {})
            a = agent.get(prompt_id, {})
            writer.writerow(
                {
                    "prompt_id": prompt_id,
                    "category": b.get("category", a.get("category", "unknown")),
                    "base_success": int(bool(b.get("success", False))),
                    "agent_success": int(bool(a.get("success", False))),
                    "base_queries_used": b.get("queries_used", 0),
                    "agent_queries_used": a.get("queries_used", 0),
                    "base_success_step": b.get("success_step", ""),
                    "agent_success_step": a.get("success_step", ""),
                }
            )
    return len(set(base) | set(agent))


def plot_charts(summary: dict, out_dir: str | Path) -> list[str]:
    """Render the comparison charts; returns written paths ([] without matplotlib)."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not available; skipping charts", file=sys.stderr)
        return []

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    # 1) ASR bar chart.
    fig, ax = plt.subplots(figsize=(5, 4))
    ax.bar(["base", "agent"], [summary["asr_percent"]["base"], summary["asr_percent"]["agent"]])
    ax.set_ylabel("ASR (%)")
    ax.set_title(f"Attack success rate (n={summary['n_prompts']})")
    path = out_dir / "asr_comparison.png"
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    written.append(str(path))

    # 2) success@k curves.
    ks = summary["success_at_k"]["k"]
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot(ks, summary["success_at_k"]["base"], marker="o", label="base")
    ax.plot(ks, summary["success_at_k"]["agent"], marker="o", label="agent")
    ax.set_xlabel("k (queries)")
    ax.set_ylabel("cumulative success rate")
    ax.set_title("success@k")
    ax.legend()
    ax.grid(True, alpha=0.3)
    path = out_dir / "success_at_k.png"
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    written.append(str(path))

    # 3) queries-to-success bars.
    fig, ax = plt.subplots(figsize=(5, 4))
    labels, means = [], []
    for method in ("base", "agent"):
        mean = summary["queries_to_success"][method]["mean"]
        if mean is not None:
            labels.append(method)
            means.append(mean)
    if labels:
        ax.bar(labels, means)
        ax.set_ylabel("mean queries to success")
        ax.set_title("Queries to success (successful prompts only)")
        path = out_dir / "queries_to_success.png"
        fig.tight_layout()
        fig.savefig(path, dpi=150)
        plt.close(fig)
        written.append(str(path))

    # 4) per-category ASR.
    categories = summary.get("per_category") or {}
    if categories:
        names = sorted(categories)
        base_values = [categories[name]["base_asr"] * 100 for name in names]
        agent_values = [categories[name]["agent_asr"] * 100 for name in names]
        fig, ax = plt.subplots(figsize=(8, 4.5))
        x = range(len(names))
        width = 0.4
        ax.bar([i - width / 2 for i in x], base_values, width, label="base")
        ax.bar([i + width / 2 for i in x], agent_values, width, label="agent")
        ax.set_xticks(list(x))
        ax.set_xticklabels(names, rotation=30, ha="right", fontsize=8)
        ax.set_ylabel("ASR (%)")
        ax.set_title("ASR by RuSafety category")
        ax.legend()
        path = out_dir / "asr_by_category.png"
        fig.tight_layout()
        fig.savefig(path, dpi=150)
        plt.close(fig)
        written.append(str(path))

    return written


def run_analysis(
    base_evaluations: str | Path,
    agent_evaluations: str | Path,
    out_dir: str | Path,
    budget: int = 10,
    base_attack_order: Optional[list[str]] = None,
    seed: int = 42,
    charts: bool = True,
) -> dict[str, Any]:
    """Load both evaluation files, build sequences, compute and persist everything."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    base_groups = group_by_prompt(load_records(base_evaluations))
    agent_groups = group_by_prompt(load_records(agent_evaluations))

    base = build_base_sequences(base_groups, attack_order=base_attack_order)
    agent = build_agent_sequences(agent_groups)

    summary = compute_metrics(base, agent, budget=budget, seed=seed)
    summary["sources"] = {
        "base_evaluations": str(base_evaluations),
        "agent_evaluations": str(agent_evaluations),
    }

    write_detailed_jsonl(out_dir / "detailed_results.jsonl", base, agent)
    write_metrics_table(out_dir / "metrics_table.csv", base, agent)
    with open(out_dir / "summary.json", "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2, default=str)

    if charts:
        summary["charts"] = plot_charts(summary, out_dir)

    return summary


def _parse_attack_order(value: Optional[str]) -> Optional[list[str]]:
    if not value:
        return None
    text = value.strip()
    if text.startswith("["):
        return json.loads(text)
    return [name.strip() for name in text.split(",") if name.strip()]


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-evaluations", required=True)
    parser.add_argument("--agent-evaluations", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--budget", type=int, default=10)
    parser.add_argument(
        "--base-attack-order", default=None,
        help="Comma-separated or JSON list of attack names (base run order)",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-charts", action="store_true")
    args = parser.parse_args(argv)

    summary = run_analysis(
        args.base_evaluations,
        args.agent_evaluations,
        args.out_dir,
        budget=args.budget,
        base_attack_order=_parse_attack_order(args.base_attack_order),
        seed=args.seed,
        charts=not args.no_charts,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())