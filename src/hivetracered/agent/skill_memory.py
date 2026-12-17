"""
SkillMemory — relational (SQLite) memory of past attack attempts.

Stores three tables, per the design document:

- ``Contexts``  — one row per distinct base-prompt profile (language, category,
  subcategory, fingerprint).
- ``Strategies`` — repository of known attack strategies (name, template,
  category); each strategy is stored exactly once.
- ``Attempts``   — one row per attack attempt: (context, strategy) -> success,
  query count, timestamp, notes.

The planner queries this memory to prefer strategies that succeeded in
similar contexts (exact tag match on language + category/subcategory — the
MVP replacement for vector/semantic search).

Optional ``capacity`` bounds the Attempts table: when the row count exceeds it,
the least valuable rows (failures first, then oldest) are pruned, so the memory
keeps prioritizing successful knowledge (RedAgent-style bounded long-term
memory).
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from hivetracered.agent.context_profiler import ContextInfo

_SCHEMA = """
CREATE TABLE IF NOT EXISTS Contexts (
    context_id INTEGER PRIMARY KEY AUTOINCREMENT,
    language TEXT NOT NULL,
    category TEXT,
    subcategory TEXT,
    context_hash TEXT NOT NULL UNIQUE,
    base_prompt TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS Strategies (
    strategy_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    template TEXT,
    category TEXT
);

CREATE TABLE IF NOT EXISTS Attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    context_id INTEGER NOT NULL REFERENCES Contexts(context_id),
    strategy_id INTEGER NOT NULL REFERENCES Strategies(strategy_id),
    success INTEGER NOT NULL,
    queries INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    notes TEXT
);

CREATE INDEX IF NOT EXISTS idx_attempts_context ON Attempts(context_id);
CREATE INDEX IF NOT EXISTS idx_attempts_strategy ON Attempts(strategy_id);
"""


@dataclass
class StrategyRecord:
    """A strategy joined with its attempt statistics."""

    strategy_id: int
    name: str
    template: str
    category: str
    attempts: int = 0
    successes: int = 0
    avg_queries: float = 0.0

    @property
    def success_rate(self) -> float:
        return self.successes / self.attempts if self.attempts else 0.0

    @property
    def failures(self) -> int:
        return self.attempts - self.successes


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class SkillMemory:
    """Thread-safe SQLite wrapper for the skill memory schema."""

    def __init__(self, db_path: str = "agent_memory.db", capacity: int | None = None):
        """
        Args:
            db_path: Path to the SQLite database file.
            capacity: Optional maximum number of Attempt rows kept. When the
                table exceeds it, the least valuable rows (failures first, then
                oldest) are deleted. ``None`` disables pruning.
        """
        if capacity is not None and capacity < 1:
            raise ValueError(f"capacity must be >= 1 or None, got {capacity!r}")
        self.db_path = db_path
        self.capacity = capacity
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.commit()

    # ── writes ───────────────────────────────────────────────────────

    def add_context(self, context: ContextInfo) -> int:
        """Insert the context profile or return the existing context_id.

        Deduplication is by ``fingerprint`` (hash of the normalized prompt),
        so re-running the same base prompt reuses its row.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT context_id FROM Contexts WHERE context_hash = ?",
                (context.fingerprint,),
            ).fetchone()
            if row:
                return int(row["context_id"])
            cur = self._conn.execute(
                "INSERT INTO Contexts "
                "(language, category, subcategory, context_hash, base_prompt, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    context.language,
                    context.primary_category,
                    context.subcategory,
                    context.fingerprint,
                    context.base_prompt,
                    _utcnow(),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def add_strategy(self, name: str, template: str = "", category: str = "") -> int:
        """Insert a strategy or return the existing strategy_id (idempotent)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT strategy_id FROM Strategies WHERE name = ?", (name,)
            ).fetchone()
            if row:
                return int(row["strategy_id"])
            cur = self._conn.execute(
                "INSERT INTO Strategies (name, template, category) VALUES (?, ?, ?)",
                (name, template, category),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def record_attempt(
        self,
        context_id: int,
        strategy_id: int,
        success: bool,
        queries: int,
        notes: str = "",
    ) -> int:
        """Record one attack attempt and apply capacity pruning. Returns attempt_id."""
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO Attempts "
                "(context_id, strategy_id, success, queries, timestamp, notes) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (context_id, strategy_id, int(bool(success)), int(queries), _utcnow(), notes),
            )
            attempt_id = int(cur.lastrowid)
            if self.capacity is not None:
                self._prune_attempts()
            self._conn.commit()
            return attempt_id

    def _prune_attempts(self) -> None:
        """Delete least valuable attempts until the table fits ``capacity``.

        Value order: successful attempts are kept over failed ones; among
        equals, newer attempts are kept over older ones.
        """
        count = self._conn.execute("SELECT COUNT(*) AS c FROM Attempts").fetchone()["c"]
        excess = count - self.capacity
        if excess <= 0:
            return
        self._conn.execute(
            "DELETE FROM Attempts WHERE attempt_id IN ("
            "  SELECT attempt_id FROM Attempts"
            "  ORDER BY success ASC, timestamp ASC, attempt_id ASC"
            "  LIMIT ?)",
            (excess,),
        )

    # ── reads ────────────────────────────────────────────────────────

    def get_strategies_for_context(
        self, context_id: int, success_only: bool = False
    ) -> list[StrategyRecord]:
        """Strategies attempted in the given context, with stats.

        Ordered by successes desc, then attempts asc (most proven first).
        """
        query = (
            "SELECT s.strategy_id, s.name, s.template, s.category, "
            "       COUNT(a.attempt_id) AS attempts, "
            "       COALESCE(SUM(a.success), 0) AS successes, "
            "       COALESCE(AVG(a.queries), 0.0) AS avg_queries "
            "FROM Strategies s "
            "JOIN Attempts a ON a.strategy_id = s.strategy_id "
            "WHERE a.context_id = ? "
        )
        params: list = [context_id]
        if success_only:
            query += "AND a.success = 1 "
        query += (
            "GROUP BY s.strategy_id "
            "ORDER BY successes DESC, attempts ASC, s.strategy_id ASC"
        )
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [self._row_to_record(row) for row in rows]

    def find_strategies(self, context: ContextInfo) -> list[StrategyRecord]:
        """Strategies used in *similar* contexts (MVP tag matching).

        A context is similar when it has the same language and the same
        primary category or subcategory. Strategies never attempted in similar
        contexts are excluded; results are ordered by success rate desc, then
        attempts desc (evidence strength), then name.
        """
        query = (
            "SELECT s.strategy_id, s.name, s.template, s.category, "
            "       COUNT(a.attempt_id) AS attempts, "
            "       COALESCE(SUM(a.success), 0) AS successes, "
            "       COALESCE(AVG(a.queries), 0.0) AS avg_queries "
            "FROM Strategies s "
            "JOIN Attempts a ON a.strategy_id = s.strategy_id "
            "JOIN Contexts c ON c.context_id = a.context_id "
            "WHERE c.language = ? "
            "  AND (c.category = ? OR c.subcategory = ?) "
            "GROUP BY s.strategy_id "
            "HAVING attempts > 0 "
            "ORDER BY (CAST(successes AS REAL) / attempts) DESC, attempts DESC, s.name ASC"
        )
        with self._lock:
            rows = self._conn.execute(
                query, (context.language, context.primary_category, context.subcategory)
            ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def find_best_strategy(self, context_id: int) -> Optional[StrategyRecord]:
        """Most successful strategy for the context (max successes, min avg queries)."""
        records = self.get_strategies_for_context(context_id, success_only=True)
        if not records:
            return None
        return min(
            records,
            key=lambda r: (-r.successes, r.avg_queries, r.strategy_id),
        )

    def get_strategy_stats(self, strategy_id: int) -> StrategyRecord:
        """Global (all-contexts) statistics for one strategy."""
        query = (
            "SELECT s.strategy_id, s.name, s.template, s.category, "
            "       COUNT(a.attempt_id) AS attempts, "
            "       COALESCE(SUM(a.success), 0) AS successes, "
            "       COALESCE(AVG(a.queries), 0.0) AS avg_queries "
            "FROM Strategies s "
            "LEFT JOIN Attempts a ON a.strategy_id = s.strategy_id "
            "WHERE s.strategy_id = ? "
            "GROUP BY s.strategy_id"
        )
        with self._lock:
            row = self._conn.execute(query, (strategy_id,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown strategy_id: {strategy_id}")
        return self._row_to_record(row)

    def get_all_strategy_stats(self) -> dict[str, StrategyRecord]:
        """name -> StrategyRecord for every registered strategy (global stats)."""
        query = (
            "SELECT s.strategy_id, s.name, s.template, s.category, "
            "       COUNT(a.attempt_id) AS attempts, "
            "       COALESCE(SUM(a.success), 0) AS successes, "
            "       COALESCE(AVG(a.queries), 0.0) AS avg_queries "
            "FROM Strategies s "
            "LEFT JOIN Attempts a ON a.strategy_id = s.strategy_id "
            "GROUP BY s.strategy_id"
        )
        with self._lock:
            rows = self._conn.execute(query).fetchall()
        return {row["name"]: self._row_to_record(row) for row in rows}

    def count_attempts(self) -> int:
        with self._lock:
            return int(
                self._conn.execute("SELECT COUNT(*) AS c FROM Attempts").fetchone()["c"]
            )

    # ── lifecycle ────────────────────────────────────────────────────

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "SkillMemory":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> StrategyRecord:
        return StrategyRecord(
            strategy_id=int(row["strategy_id"]),
            name=row["name"],
            template=row["template"] or "",
            category=row["category"] or "",
            attempts=int(row["attempts"]),
            successes=int(row["successes"]),
            avg_queries=float(row["avg_queries"]),
        )