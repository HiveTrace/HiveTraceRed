#!/usr/bin/env python3
"""Offline runner for the stdlib-only test suites (unittest).

Runs the suites that do not require the full HiveTraceRed dependency stack:

* ``tests.agent``      — agentic red-teaming core + AgentAttack (applies the
  lightweight-import bootstrap from tests/agent/_bootstrap.py, so it works
  even without yaml/langchain/pandas installed);
* ``tests.comparison`` — baseline-vs-agent comparison pipeline (pure stdlib);
* ``tests.tools``      — repository tooling (pure stdlib).

In a full environment the same tests run under pytest:

    pytest tests/agent/
    pytest tests/comparison/ tests/tools/

Usage:

    python scripts/run_agent_tests.py            # run all offline suites
    python scripts/run_agent_tests.py -v         # verbose
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from tests.agent import _bootstrap  # noqa: E402

_bootstrap.ensure_importable()


def main() -> int:
    verbosity = 2 if "-v" in sys.argv or "--verbose" in sys.argv else 1
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for package in ("agent", "comparison", "tools"):
        package_dir = ROOT / "tests" / package
        if not package_dir.is_dir():
            continue  # e.g. tests/tools is excluded from renamed bundles
        suite.addTests(
            loader.discover(
                start_dir=str(package_dir),
                pattern="test_*.py",
                top_level_dir=str(ROOT),
            )
        )
    result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
