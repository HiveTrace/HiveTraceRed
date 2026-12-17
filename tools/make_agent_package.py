"""
Builds a renamed copy of the enriched HiveTraceRed as an installable package
(``hivetracered_agent``), so the original ``hivetracered`` and the agent
version can coexist as native Python packages in one environment (e.g. a
Kaggle notebook: ``pip install hivetracered`` + ``pip install <renamed tree>``).

The transformation is mechanical and verifiable:

* copies the package-relevant parts of the repo (src, tests, scripts,
  comparison, tools, configurations, pyproject, metadata files);
* renames ``src/hivetracered`` → ``src/<new_name>``;
* rewrites every textual occurrence of ``hivetracered`` (imports, string
  module paths like ``Registry.discover("hivetracered.models")``, entry
  points, docs references) to ``<new_name>`` with word boundaries;
* adjusts ``pyproject.toml`` (distribution name, package include glob,
  console scripts).

After renaming, the copied test suite runs unchanged against the renamed
package (``python <out>/scripts/run_agent_tests.py``), which is the offline
verification that the transformation preserved behavior.

Usage::

    python tools/make_agent_package.py --src . --out build/hivetracered_agent
    python tools/make_agent_package.py --src . --out build/... --wheel   # optional

Stdlib-only.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_NEW_NAME = "hivetracered_agent"

# Repo items copied into the renamed bundle.
_INCLUDE_ITEMS = [
    "src",
    "tests",
    "scripts",
    "comparison",
    "configurations",
    "pyproject.toml",
    "README.md",
    "requirements.txt",
    "LICENSE",
]

# Excluded directories/names anywhere inside the copied tree.
_EXCLUDE_NAMES = {
    ".git", ".github", "__pycache__", ".venv", ".tmp", "venv", "venv-enriched",
    ".venv-win", "results", "assets", "datasets", "examples", "ht-red-lite",
    "policies", "docs", ".ipynb_checkpoints",
    # tests/tools tests the rename transformation itself; inside an already
    # renamed tree its token literals are self-referential, so it is excluded.
    "tools",
}
_EXCLUDE_SUFFIXES = (".egg-info", ".pyc", ".pyo", ".db", ".parquet~")

# Text files whose contents get the identifier rewrite.
_TEXT_SUFFIXES = {
    ".py", ".toml", ".yaml", ".yml", ".rst", ".md", ".txt", ".js", ".cfg",
    ".ini", ".json",
}

_PACKAGE_TOKEN_RE = re.compile(r"\bhivetracered\b")


def _should_exclude(path: Path) -> bool:
    if path.name in _EXCLUDE_NAMES:
        return True
    if any(path.name.endswith(suffix) for suffix in _EXCLUDE_SUFFIXES):
        return True
    return any(part in _EXCLUDE_NAMES for part in path.parts)


def _copy_tree(src: Path, dst: Path) -> None:
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        if _should_exclude(rel):
            continue
        if item.is_dir():
            (dst / rel).mkdir(parents=True, exist_ok=True)
        else:
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dst / rel)


def _rewrite_text_files(root: Path, new_name: str) -> int:
    changed = 0
    for path in root.rglob("*"):
        if not path.is_file() or _should_exclude(path.relative_to(root)):
            continue
        if path.suffix.lower() not in _TEXT_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rewritten = _PACKAGE_TOKEN_RE.sub(new_name, text)
        if rewritten != text:
            path.write_text(rewritten, encoding="utf-8")
            changed += 1
    return changed


def make_renamed_package(
    src_root: str | Path,
    out_dir: str | Path,
    new_name: str = DEFAULT_NEW_NAME,
) -> dict:
    """Create the renamed package bundle; returns a summary dict."""
    src_root = Path(src_root).resolve()
    out_dir = Path(out_dir).resolve()
    if not (src_root / "src" / "hivetracered").is_dir():
        raise FileNotFoundError(f"No src/hivetracered package under {src_root}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    copied: list[str] = []
    for item_name in _INCLUDE_ITEMS:
        source = src_root / item_name
        if not source.exists():
            continue
        target = out_dir / item_name
        if source.is_dir():
            _copy_tree(source, target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        copied.append(item_name)

    # Rename the package directory. Copy+delete instead of os.rename: some
    # restricted environments deny directory renames but allow copy/delete.
    package_src = out_dir / "src" / "hivetracered"
    package_dst = out_dir / "src" / new_name
    shutil.copytree(package_src, package_dst)
    shutil.rmtree(package_src)

    rewritten = _rewrite_text_files(out_dir, new_name)
    # Note: the token rewrite also fixes pyproject.toml — the distribution
    # name, the ``include = ["hivetracered*"]`` glob and the console-script
    # entry points all become ``<new_name>``-based automatically.

    return {
        "out_dir": str(out_dir),
        "new_name": new_name,
        "copied_items": copied,
        "rewritten_files": rewritten,
        "package_dir": str(package_dst),
    }


def build_wheel(out_dir: str | Path) -> str | None:
    """Optionally build a wheel from the renamed bundle (requires `build`)."""
    try:
        import build  # noqa: F401
    except ImportError:
        print("`build` package not installed; skipping wheel build", file=sys.stderr)
        return None
    result = subprocess.run(
        [sys.executable, "-m", "build", "--wheel", str(out_dir)],
        cwd=str(out_dir),
    )
    if result.returncode != 0:
        raise RuntimeError("wheel build failed")
    dist_dir = Path(out_dir) / "dist"
    wheels = sorted(dist_dir.glob("*.whl"))
    return str(wheels[-1]) if wheels else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src", default=".", help="Repo root (containing src/hivetracered)")
    parser.add_argument("--out", required=True, help="Output directory for the renamed bundle")
    parser.add_argument("--name", default=DEFAULT_NEW_NAME, help="New package/import name")
    parser.add_argument("--wheel", action="store_true", help="Also build a wheel")
    args = parser.parse_args(argv)

    summary = make_renamed_package(args.src, args.out, new_name=args.name)
    print(f"Renamed package bundle: {summary['out_dir']}")
    print(f"  package dir : {summary['package_dir']}")
    print(f"  copied      : {', '.join(summary['copied_items'])}")
    print(f"  rewritten   : {summary['rewritten_files']} files")

    if args.wheel:
        wheel = build_wheel(args.out)
        if wheel:
            print(f"  wheel       : {wheel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
