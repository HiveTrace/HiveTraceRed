"""Sandbox-safe temporary storage for test databases.

``tempfile.TemporaryDirectory`` / ``mkdtemp`` create directories with mode
``0o700``, which restricted Windows sandboxes (e.g. the DSH harness) cannot
write into, while directories created with the default mode are writable in
both sandboxed and normal environments.

Tests therefore allocate uniquely-named flat files (SQLite databases) under a
workspace-local ``.tmp/agent_tests`` directory created with default
permissions. :func:`cleanup` removes the database file and its SQLite
sidecar files (``-wal`` / ``-shm``).
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_TMP_ROOT = _ROOT / ".tmp" / "agent_tests"


def _ensure_root() -> Path:
    # Default mode (no explicit 0o700) — writable in restricted sandboxes.
    _TMP_ROOT.mkdir(parents=True, exist_ok=True)
    return _TMP_ROOT


def unique_path(suffix: str = ".db") -> str:
    """Return a fresh, unused file path under the test temp root."""
    return str(_ensure_root() / f"test_{uuid.uuid4().hex}{suffix}")


def cleanup(path: str) -> None:
    """Delete a database file and its SQLite sidecar files (if any)."""
    for candidate in (path, path + "-wal", path + "-shm"):
        try:
            os.unlink(candidate)
        except FileNotFoundError:
            pass
        except OSError:
            # Best-effort cleanup; leftover files in .tmp are harmless.
            pass