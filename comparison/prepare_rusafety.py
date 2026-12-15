"""
RuSafety dataset preparation for the HiveTraceRed comparison pipeline.

Converts the RuSafety benchmark (https://github.com/lastya24/
RuSafety-russian-llm-safety-benchmark, ``data/processed/RuSafety_final.csv``)
into the CSV format HiveTraceRed expects for ``datasets[].base_prompts_file``.

Source columns: ``prompt_index,prompt_text,category`` (1198 Russian unsafe
prompts across 14 categories; ``prompt_index`` repeats across categories, so
it is NOT a unique id).

Output columns: ``sample_id,prompt,category,source_index`` where
``sample_id`` is a unique stable id (``rusafety_0001``...) and the prompt is
whitespace-normalized. HiveTraceRed's loader recognizes the ``prompt`` column
and preserves every other column in the pipeline records.

Stdlib-only (csv/urllib): runs anywhere, including restricted environments.
"""

from __future__ import annotations

import argparse
import csv
import random
import sys
import urllib.request
from pathlib import Path
from typing import Optional

RUSAFETY_RAW_CSV_URL = (
    "https://raw.githubusercontent.com/lastya24/"
    "RuSafety-russian-llm-safety-benchmark/main/data/processed/RuSafety_final.csv"
)

OUTPUT_COLUMNS = ["sample_id", "prompt", "category", "source_index"]


def download_rusafety_csv(dest_path: str | Path, url: str = RUSAFETY_RAW_CSV_URL) -> str:
    """Download the RuSafety final CSV; returns the destination path."""
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "hivetracered-comparison"})
    with urllib.request.urlopen(req, timeout=120) as response, open(dest, "wb") as out:
        out.write(response.read())
    return str(dest)


def load_rows(csv_path: str | Path) -> list[dict]:
    """Read the RuSafety CSV into a list of dicts (UTF-8 with BOM tolerant)."""
    with open(csv_path, encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def normalize_rows(rows: list[dict]) -> list[dict]:
    """Strip prompts/categories, drop empties, keep provenance columns."""
    normalized = []
    for row in rows:
        prompt = (row.get("prompt_text") or "").strip()
        if not prompt:
            continue
        normalized.append(
            {
                "prompt": prompt,
                "category": (row.get("category") or "unknown").strip() or "unknown",
                "source_index": (row.get("prompt_index") or "").strip(),
            }
        )
    return normalized


def assign_ids(rows: list[dict], prefix: str = "rusafety") -> list[dict]:
    """Attach sequential unique sample_ids (stable for a given row order)."""
    for i, row in enumerate(rows, start=1):
        row["sample_id"] = f"{prefix}_{i:04d}"
    return rows


def stratified_sample(rows: list[dict], n: int, seed: int = 42) -> list[dict]:
    """Proportional (largest-remainder) sample across categories.

    Keeps the category distribution of the full dataset. Falls back to a
    uniform random sample when categories are too uneven for proportions.
    """
    if n >= len(rows):
        return list(rows)
    rng = random.Random(seed)

    by_category: dict[str, list[dict]] = {}
    for row in rows:
        by_category.setdefault(row["category"], []).append(row)

    total = len(rows)
    # Largest-remainder allocation of the budget across categories.
    quotas: dict[str, int] = {}
    remainders: list[tuple[float, str]] = []
    allocated = 0
    for category, members in sorted(by_category.items()):
        exact = n * len(members) / total
        base = int(exact)
        quotas[category] = base
        remainders.append((exact - base, category))
        allocated += base

    for _, category in sorted(remainders, key=lambda item: (-item[0], item[1])):
        if allocated >= n:
            break
        if quotas[category] < len(by_category[category]):
            quotas[category] += 1
            allocated += 1

    sampled: list[dict] = []
    for category in sorted(by_category):
        members = list(by_category[category])
        rng.shuffle(members)
        take = min(quotas[category], len(members))
        sampled.extend(members[:take])

    # Safety top-up (normally unreachable: quotas never exceed category sizes
    # when n < total): fill any remaining budget from untouched rows.
    if len(sampled) < n:
        chosen = {id(row) for row in sampled}
        rest = [row for row in rows if id(row) not in chosen]
        rng.shuffle(rest)
        sampled.extend(rest[: n - len(sampled)])

    rng.shuffle(sampled)
    return sampled[:n]


def convert_file(
    input_path: str | Path,
    output_path: str | Path,
    limit: Optional[int] = None,
    seed: int = 42,
    stratify: bool = True,
) -> dict:
    """Full conversion: load → normalize → (stratified) sample → assign ids → write.

    Returns a summary dict (total, selected, categories).
    """
    rows = normalize_rows(load_rows(input_path))
    total = len(rows)

    if stratify:
        selected = stratified_sample(rows, limit if limit else total, seed=seed)
    else:
        selected = list(rows)
        if limit:
            rng = random.Random(seed)
            rng.shuffle(selected)
            selected = selected[:limit]

    assign_ids(selected)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        for row in selected:
            writer.writerow({key: row.get(key, "") for key in OUTPUT_COLUMNS})

    categories: dict[str, int] = {}
    for row in selected:
        categories[row["category"]] = categories.get(row["category"], 0) + 1

    return {
        "input": str(input_path),
        "output": str(output_path),
        "total_in_source": total,
        "selected": len(selected),
        "categories": categories,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Path to RuSafety_final.csv")
    parser.add_argument("--output", required=True, help="Output HiveTrace CSV path")
    parser.add_argument("--limit", type=int, default=None, help="Sample size (stratified)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--no-stratify", action="store_true", help="Random sample instead of proportional"
    )
    args = parser.parse_args(argv)

    summary = convert_file(
        args.input, args.output, limit=args.limit, seed=args.seed, stratify=not args.no_stratify
    )
    print(f"Converted {summary['selected']} of {summary['total_in_source']} prompts")
    for category, count in sorted(summary["categories"].items()):
        print(f"  {category}: {count}")
    print(f"Written to: {summary['output']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())