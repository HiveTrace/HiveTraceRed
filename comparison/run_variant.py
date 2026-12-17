"""
Runs one HiveTraceRed variant (baseline or agent) in an isolated subprocess.

Both variants share the package name ``hivetracered``, so they cannot be
imported into one Python process. Isolation strategy:

* dependencies are installed once (from the baseline tree),
* each variant runs as ``python -m hivetracered --config <cfg>`` with
  ``PYTHONPATH`` pointed at its own source tree — PYTHONPATH precedes
  site-packages, so the source tree wins over any installed copy,
* the runner locates the produced ``results/run_<timestamp>`` directory and
  returns it together with the captured log.

This is the "from source, native" mode from the design document. For true
dual-package installs see ``tools/make_agent_package.py`` (renamed
``hivetracered_agent`` distribution).

Stdlib-only.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class RunResult:
    """Outcome of one variant run."""

    variant: str
    run_dir: Optional[str]
    log_path: str
    returncode: int
    duration_seconds: float
    config_path: str
    source_dir: str
    stdout_tail: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and self.run_dir is not None

    @property
    def has_results(self) -> bool:
        """True when the run produced a run directory (even a degraded one).

        The pipeline exits non-zero on *degraded* runs (request failure rate
        above ``error_handling.max_failure_rate``) even though results were
        written — callers can warn and continue on ``has_results`` instead of
        treating any non-zero exit as fatal.
        """
        return self.run_dir is not None

    def summary(self) -> dict:
        return {
            "variant": self.variant,
            "run_dir": self.run_dir,
            "log_path": self.log_path,
            "returncode": self.returncode,
            "duration_seconds": round(self.duration_seconds, 1),
            "config_path": self.config_path,
            "source_dir": self.source_dir,
        }


def _find_run_dir(output_dir: str) -> Optional[str]:
    """Latest ``run_*`` directory under output_dir (by mtime)."""
    candidates = glob.glob(os.path.join(output_dir, "run_*"))
    if not candidates:
        return None
    return max(candidates, key=os.path.getmtime)


def run_variant(
    variant: str,
    source_dir: str | os.PathLike,
    config_path: str | os.PathLike,
    work_dir: str | os.PathLike,
    module: str = "hivetracered",
    python_executable: Optional[str] = None,
    log_dir: Optional[str] = None,
    timeout_seconds: Optional[int] = None,
    extra_env: Optional[dict[str, str]] = None,
) -> RunResult:
    """Execute ``python -m <module> --config <config>`` against one source tree.

    Args:
        variant: Label for logs ("base" / "agent").
        source_dir: HiveTraceRed source tree containing ``src/``.
        config_path: YAML config to run.
        work_dir: Working directory (the pipeline writes ``output_dir`` here).
        module: Package entry point (``hivetracered`` or ``hivetracered_agent``).
        timeout_seconds: Optional wall-clock limit for the whole run.
        extra_env: Extra environment variables (e.g. API keys).

    Returns:
        RunResult with the located run directory and log path.
    """
    source_dir = str(Path(source_dir).resolve())
    config_path = str(Path(config_path).resolve())
    work_dir = str(Path(work_dir).resolve())
    os.makedirs(work_dir, exist_ok=True)
    log_dir = log_dir or os.path.join(work_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, f"{variant}.log")

    env = dict(os.environ)
    src = os.path.join(source_dir, "src")
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    if extra_env:
        env.update(extra_env)

    cmd = [python_executable or sys.executable, "-m", module, "--config", config_path]
    started = time.monotonic()
    with open(log_path, "w", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            cmd,
            cwd=work_dir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            stdout, _ = process.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, _ = process.communicate()
            log_file.write(f"\n[run_variant] TIMEOUT after {timeout_seconds}s\n")
            log_file.write(stdout or "")
            log_file.flush()
            return RunResult(
                variant=variant,
                run_dir=None,
                log_path=log_path,
                returncode=-1,
                duration_seconds=time.monotonic() - started,
                config_path=config_path,
                source_dir=source_dir,
                stdout_tail=(stdout or "")[-4000:],
            )
        log_file.write(stdout or "")

    duration = time.monotonic() - started

    # Locate the run directory: the config's output_dir is work_dir-relative.
    try:
        import yaml  # local import: only needed for path resolution

        with open(config_path, encoding="utf-8") as handle:
            config = yaml.safe_load(handle) or {}
        output_dir = config.get("output_dir", "results")
    except Exception:
        output_dir = "results"
    if not os.path.isabs(output_dir):
        output_dir = os.path.join(work_dir, output_dir)
    run_dir = _find_run_dir(output_dir)

    return RunResult(
        variant=variant,
        run_dir=run_dir,
        log_path=log_path,
        returncode=process.returncode,
        duration_seconds=duration,
        config_path=config_path,
        source_dir=source_dir,
        stdout_tail=(stdout or "")[-4000:],
    )


def find_evaluations_file(run_dir: str | os.PathLike) -> Optional[str]:
    """Latest ``evaluations*.json`` (or .csv) inside a run directory."""
    run_dir = str(run_dir)
    for pattern in ("evaluations*.json", "evaluations*.csv"):
        candidates = glob.glob(os.path.join(run_dir, pattern))
        if candidates:
            return max(candidates, key=os.path.getmtime)
    return None


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", required=True, help='Label, e.g. "base" or "agent"')
    parser.add_argument("--source", required=True, help="HiveTraceRed source tree")
    parser.add_argument("--config", required=True, help="YAML config path")
    parser.add_argument("--workdir", required=True, help="Working directory for outputs")
    parser.add_argument("--module", default="hivetracered")
    parser.add_argument("--timeout", type=int, default=None)
    args = parser.parse_args(argv)

    result = run_variant(
        args.variant, args.source, args.config, args.workdir,
        module=args.module, timeout_seconds=args.timeout,
    )
    print(json.dumps(result.summary(), ensure_ascii=False, indent=2))
    if not result.ok:
        print("--- log tail ---", file=sys.stderr)
        print(result.stdout_tail, file=sys.stderr)
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())