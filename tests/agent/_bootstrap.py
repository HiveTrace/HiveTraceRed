"""Lightweight-import bootstrap for the agent test suite.

The agent modules (``hivetracered.agent.*``, ``hivetracered.attacks.agent_attack``
and their dependencies) are stdlib-only by design. But importing any
``hivetracered.*`` submodule normally executes ``hivetracered/__init__.py``,
which pulls the full dependency stack (yaml, langchain, pandas, ...).

In environments where that stack is NOT installed (e.g. offline verification
of this workspace), :func:`ensure_importable` shadows the heavy parent packages
with lightweight namespace stubs whose ``__path__`` points at the real source
directories. Real submodules (``base_attack``, ``iterative_attack``,
``agent_attack``, ``agent.*``, ``models.base_model``, ``evaluators.base_evaluator``,
``registry``) then load from source without executing the heavy package
``__init__`` files.

In a full environment (dependencies present) this module is a no-op, so the
same tests run unchanged under pytest.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

# Repo layout: <root>/tests/agent/_bootstrap.py and <root>/src/hivetracered/...
_ROOT = Path(__file__).resolve().parents[2]
_SRC = _ROOT / "src"

# Representative third-party deps of the full hivetracered import chain.
_FULL_ENV_DEPS = ("yaml", "langchain_core", "dotenv", "pandas", "tqdm", "aiohttp")

# Parent packages shadowed when the full stack is unavailable. Values are the
# real source directories, so submodule imports still resolve to real files.
_STUB_PACKAGES = (
    ("hivetracered", _SRC / "hivetracered"),
    ("hivetracered.attacks", _SRC / "hivetracered" / "attacks"),
    ("hivetracered.models", _SRC / "hivetracered" / "models"),
    ("hivetracered.evaluators", _SRC / "hivetracered" / "evaluators"),
    ("hivetracered.pipeline", _SRC / "hivetracered" / "pipeline"),
)


def _full_env_available() -> bool:
    for dep in _FULL_ENV_DEPS:
        try:
            if importlib.util.find_spec(dep) is None:
                return False
        except (ImportError, ValueError):
            return False
    return True


def ensure_importable() -> None:
    """Make stdlib-only hivetracered submodules importable. No-op in full envs."""
    if _full_env_available():
        return
    if str(_SRC) not in sys.path:
        sys.path.insert(0, str(_SRC))
    for name, path in _STUB_PACKAGES:
        if name in sys.modules:
            continue
        if not path.is_dir():
            raise RuntimeError(f"Source directory missing: {path}")
        mod = types.ModuleType(name)
        mod.__path__ = [str(path)]  # type: ignore[attr-defined]
        sys.modules[name] = mod
    _expose_pipeline_helpers()


def _expose_pipeline_helpers() -> None:
    """Bridge the two non-stdlib pieces ``create_dataset`` needs offline.

    1. ``from hivetracered.attacks import ModelAttack`` — the stubbed parent
       package has no ``__init__`` attributes, so load the real submodule and
       attach the class.
    2. ``from tqdm import tqdm`` — replace with an identity iterator when the
       real package is missing (progress bars are irrelevant in tests).
    """
    import importlib

    attacks_stub = sys.modules.get("hivetracered.attacks")
    if attacks_stub is not None and not hasattr(attacks_stub, "ModelAttack"):
        try:
            model_attack_mod = importlib.import_module("hivetracered.attacks.model_attack")
            attacks_stub.ModelAttack = model_attack_mod.ModelAttack
        except Exception:
            pass

    try:
        if importlib.util.find_spec("tqdm") is None:
            tqdm_stub = types.ModuleType("tqdm")

            def _identity(iterable=None, *args, **kwargs):
                return iterable if iterable is not None else []

            tqdm_stub.tqdm = _identity  # type: ignore[attr-defined]
            sys.modules["tqdm"] = tqdm_stub
    except (ImportError, ValueError):
        pass
