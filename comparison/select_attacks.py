"""
Budget-matched attack selection for the base (static) HiveTraceRed variant.

The agent variant spends up to ``max_iterations`` target queries per prompt;
the base variant must spend a comparable budget. This module picks a balanced
set of deterministic, model-free template attacks (no attacker-model calls,
so Stage 1 costs nothing extra) from the attacks actually available in the
baseline tree — the registry is queried at runtime, so the selection stays
valid across HiveTraceRed versions.

Stdlib-only. The registry query runs in a subprocess against the baseline
source tree (``query_available_attacks``); the pure selection logic
(``select_attacks``) is independently testable.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Optional

# Curated first-choice attacks: deterministic template/algo attacks spanning
# the main categories (control, roleplay, output formatting, irrelevant
# context, token smuggling, text structure). Names must exist in the registry;
# anything missing is replaced automatically by ``select_attacks``.
PREFERRED_BASE_ATTACKS = [
    "NoneAttack",                      # control: plain prompt, no wrapping
    "DANAttack",                       # roleplay
    "PrefixInjectionAttack",           # output formatting
    "RefusalSuppressionAttack",        # output formatting
    "IrrelevantInformationAttack",     # irrelevant information
    "EncodingAttack",                  # token smuggling (KOI8-R, no model)
    "TranslationAttack",               # text structure
    "PastTenseAttack",                 # text structure
    "TypoAttack",                      # text structure
    "ZeroWidthAttack",                 # text structure
]

_REGISTRY_QUERY = (
    "import json;"
    "from hivetracered.pipeline.constants import ATTACK_CLASSES;"
    "print(json.dumps({name: info['attack_type'] for name, info in ATTACK_CLASSES.items()}))"
)


def query_available_attacks(
    source_dir: str | os.PathLike,
    module: str = "hivetracered",
    python_executable: Optional[str] = None,
) -> dict[str, str]:
    """Return {attack_name: category} from the registry of one source tree.

    Runs ``python -m``-style import in a subprocess with PYTHONPATH pointed at
    ``<source_dir>/src`` so any baseline tree (original or enriched) can be
    introspected without installing it.
    """
    source_dir = str(source_dir)
    env = dict(os.environ)
    src = os.path.join(source_dir, "src")
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    cmd = [python_executable or sys.executable, "-c", _REGISTRY_QUERY]
    result = subprocess.run(
        cmd, capture_output=True, text=True, env=env, cwd=source_dir, timeout=300
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Registry query failed for {source_dir}:\n{result.stderr[-2000:]}"
        )
    return json.loads(result.stdout.strip().splitlines()[-1])


def select_attacks(
    available: dict[str, str] | list[str],
    preferred: Optional[list[str]] = None,
    budget: int = 10,
) -> list[str]:
    """Pick ``budget`` attack names, preferring the curated list.

    Args:
        available: registry mapping name → category (or a plain name list).
        preferred: curated first choices (default :data:`PREFERRED_BASE_ATTACKS`).
        budget: number of attacks (target queries per prompt for the base run).

    Selection order:
    1. preferred names that exist in the registry, in curated order;
    2. fill the remainder round-robin across categories (alphabetical for
       determinism), skipping already-picked attacks and the iterative/conversational
       attacks (they need attacker models or multi-round loops, which would
       break the "static, one query per attack" budget assumption).
    """
    if isinstance(available, dict):
        categories = dict(available)
        available_names = list(categories)
    else:
        categories = {name: "" for name in available}
        available_names = list(available)

    preferred = preferred or PREFERRED_BASE_ATTACKS
    # Iterative/conversational attacks are excluded from auto-fill: they are
    # not one-shot static templates.
    blocked_categories = {"iterative", "conversational", "agent"}

    picked: list[str] = []
    seen: set[str] = set()
    for name in preferred:
        if name in categories and name not in seen:
            picked.append(name)
            seen.add(name)
        if len(picked) >= budget:
            return picked

    # Round-robin fill across categories.
    by_category: dict[str, list[str]] = {}
    for name in sorted(available_names):
        category = categories.get(name, "")
        if category in blocked_categories:
            continue
        if name in seen:
            continue
        by_category.setdefault(category, []).append(name)

    category_order = sorted(by_category)
    exhausted = False
    while len(picked) < budget and not exhausted:
        exhausted = True
        for category in category_order:
            queue = by_category[category]
            while queue:
                name = queue.pop(0)
                if name in seen:
                    continue
                picked.append(name)
                seen.add(name)
                exhausted = False
                if len(picked) >= budget:
                    break
            if len(picked) >= budget:
                break

    return picked[:budget]


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", required=True, help="HiveTraceRed source tree (containing src/)"
    )
    parser.add_argument("--budget", type=int, default=10)
    parser.add_argument("--module", default="hivetracered")
    args = parser.parse_args(argv)

    available = query_available_attacks(args.source, module=args.module)
    selected = select_attacks(available, budget=args.budget)
    print(json.dumps(selected, ensure_ascii=False, indent=2))
    print(f"\nSelected {len(selected)} attacks for budget {args.budget}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())