"""Offline tests for the renamed-package builder (tools/make_agent_package.py)."""

from __future__ import annotations

import contextlib
import re
import unittest
from pathlib import Path

from tools import make_agent_package

REPO_ROOT = Path(__file__).resolve().parents[2]


@contextlib.contextmanager
def _tmp_dir():
    """Sandbox-safe temp directory (default permissions, unique name)."""
    from tests.agent import _tmp

    path = _tmp.unique_dir()
    try:
        yield Path(path)
    finally:
        _tmp.cleanup_dir(path)


def _build_minimal_repo(root: Path) -> None:
    """Create a tiny fake repo tree for fast transformation tests."""
    pkg = root / "src" / "hivetracered"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        "from hivetracered.attacks import BaseAttack\n"
        "from hivetracered.models.base_model import Model\n",
        encoding="utf-8",
    )
    (pkg / "attacks.py").write_text(
        'from hivetracered.registry import Registry\n'
        'Registry.discover("hivetracered.attacks.types")\n'
        "name = 'hivetracered'\n",
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        '[project]\nname = "hivetracered"\n'
        '[tool.setuptools.packages.find]\ninclude = ["hivetracered*"]\n'
        "[project.scripts]\nhivetracered = \"hivetracered.__main__:main\"\n",
        encoding="utf-8",
    )
    (root / "tests").mkdir()
    (root / "tests" / "test_x.py").write_text(
        "from hivetracered.attacks import BaseAttack\n", encoding="utf-8"
    )
    (root / "scripts").mkdir()
    (root / "scripts" / "run.py").write_text(
        "import hivetracered\n", encoding="utf-8"
    )


class MakeRenamedPackageTests(unittest.TestCase):
    def test_transformation_on_minimal_repo(self):
        with _tmp_dir() as tmp:
            src = Path(tmp) / "repo"
            src.mkdir()
            _build_minimal_repo(src)
            out = Path(tmp) / "out"

            summary = make_agent_package.make_renamed_package(src, out)

            # Package directory renamed.
            self.assertTrue((out / "src" / "hivetracered_agent").is_dir())
            self.assertFalse((out / "src" / "hivetracered").exists())

            # Imports rewritten everywhere.
            init_text = (out / "src" / "hivetracered_agent" / "__init__.py").read_text(
                encoding="utf-8"
            )
            self.assertIn("from hivetracered_agent.attacks import BaseAttack", init_text)

            attacks_text = (
                out / "src" / "hivetracered_agent" / "attacks.py"
            ).read_text(encoding="utf-8")
            self.assertIn('Registry.discover("hivetracered_agent.attacks.types")', attacks_text)
            self.assertIn("name = 'hivetracered_agent'", attacks_text)

            # pyproject rewritten (name, include glob, entry point).
            pyproject = (out / "pyproject.toml").read_text(encoding="utf-8")
            self.assertIn('name = "hivetracered_agent"', pyproject)
            self.assertIn('include = ["hivetracered_agent*"]', pyproject)
            self.assertIn('hivetracered_agent = "hivetracered_agent.__main__:main"', pyproject)

            # Tests and scripts copied and rewritten.
            self.assertIn(
                "from hivetracered_agent.attacks import BaseAttack",
                (out / "tests" / "test_x.py").read_text(encoding="utf-8"),
            )
            self.assertIn(
                "import hivetracered_agent",
                (out / "scripts" / "run.py").read_text(encoding="utf-8"),
            )

            # No bare 'hivetracered' token left in any .py/.toml file.
            bare = re.compile(r"\bhivetracered\b(?!_agent)")
            for path in out.rglob("*"):
                if path.suffix in (".py", ".toml") and path.is_file():
                    text = path.read_text(encoding="utf-8")
                    self.assertIsNone(
                        bare.search(text), f"bare 'hivetracered' remains in {path}"
                    )

            self.assertEqual(summary["new_name"], "hivetracered_agent")
            self.assertIn("src", summary["copied_items"])

    def test_custom_name(self):
        with _tmp_dir() as tmp:
            src = Path(tmp) / "repo"
            src.mkdir()
            _build_minimal_repo(src)
            out = Path(tmp) / "out"
            make_agent_package.make_renamed_package(src, out, new_name="htr_agent")
            self.assertTrue((out / "src" / "htr_agent").is_dir())
            self.assertIn(
                "from htr_agent.attacks import BaseAttack",
                (out / "src" / "htr_agent" / "__init__.py").read_text(encoding="utf-8"),
            )

    def test_missing_source_raises(self):
        with _tmp_dir() as tmp:
            with self.assertRaises(FileNotFoundError):
                make_agent_package.make_renamed_package(tmp, Path(tmp) / "out")

    def test_excluded_items_not_copied(self):
        with _tmp_dir() as tmp:
            src = Path(tmp) / "repo"
            src.mkdir()
            _build_minimal_repo(src)
            # Excluded root items and nested junk.
            (src / "docs").mkdir()
            (src / "docs" / "index.rst").write_text("x", encoding="utf-8")
            (src / "results").mkdir()
            (src / "results" / "run_1").mkdir()
            (src / "src" / "hivetracered" / "__pycache__").mkdir()
            (src / "src" / "hivetracered" / "__pycache__" / "x.pyc").write_bytes(b"\x00")
            # tests/tools must be excluded (self-referential rename tests).
            (src / "tests" / "tools").mkdir()
            (src / "tests" / "tools" / "test_x.py").write_text("x", encoding="utf-8")

            out = Path(tmp) / "out"
            make_agent_package.make_renamed_package(src, out)

            self.assertFalse((out / "docs").exists())
            self.assertFalse((out / "results").exists())
            self.assertFalse((out / "src" / "hivetracered_agent" / "__pycache__").exists())
            self.assertFalse((out / "tests" / "tools").exists())


class RealRepoTransformationTest(unittest.TestCase):
    """Transformation smoke test against the actual repository tree."""

    def test_rename_real_repo(self):
        with _tmp_dir() as tmp:
            out = Path(tmp) / "bundle"
            summary = make_agent_package.make_renamed_package(REPO_ROOT, out)
            package = Path(summary["package_dir"])
            self.assertTrue((package / "agent" / "skill_memory.py").exists())
            self.assertTrue((package / "attacks" / "agent_attack.py").exists())

            # The agent attack module must reference the renamed package.
            text = (package / "attacks" / "agent_attack.py").read_text(encoding="utf-8")
            self.assertIn("from hivetracered_agent.agent.adaptive_planner import", text)
            self.assertIn('@Registry.attack(category="agent")', text)

            # Discovery strings renamed.
            constants = (package / "pipeline" / "constants.py").read_text(encoding="utf-8")
            self.assertIn('Registry.discover("hivetracered_agent.attacks.agent_attack")', constants)


if __name__ == "__main__":
    unittest.main()
