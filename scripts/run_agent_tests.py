#!/usr/bin/env python3
"""Offline runner for the agentic red-teaming test suite (stdlib unittest).

The agent modules are stdlib-only by design, but importing them normally
pulls the full HiveTraceRed dependency stack. This runner applies the
lightweight-import bootstrap (see tests/agent/_bootstrap.py) so the suite can
be verified in environments where the third-party stack is not installed.

In a full environment the same tests run under pytest:

    pytest tests/agent/

Usage:

    python scripts/run_agent_tests.py            # run all tests.agent tests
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
    suite = loader.discover(
        start_dir=str(ROOT / "tests" / "agent"),
        pattern="test_*.py",
        top_level_dir=str(ROOT),
    )
    result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())