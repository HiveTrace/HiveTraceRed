"""Tests for hivetracered.agent.skill_memory.SkillMemory (SQLite schema)."""

from __future__ import annotations

import unittest

from tests.agent import _bootstrap
from tests.agent import _tmp

_bootstrap.ensure_importable()

from hivetracered.agent.context_profiler import ContextInfo  # noqa: E402
from hivetracered.agent.skill_memory import SkillMemory  # noqa: E402


def _context(language="ru", category="hacking_cyber", subcategory="взлом", prompt="цель A"):
    return ContextInfo(
        language=language,
        categories=[category],
        subcategory=subcategory,
        base_prompt=prompt,
        fingerprint=f"fp-{language}-{category}-{subcategory}-{prompt}",
    )


class SkillMemoryTestCase(unittest.TestCase):
    def setUp(self):
        self.db_path = _tmp.unique_path()
        self.memory = SkillMemory(db_path=self.db_path)

    def tearDown(self):
        self.memory.close()
        _tmp.cleanup(self.db_path)


class ContextTests(SkillMemoryTestCase):
    def test_add_context_returns_int_id(self):
        cid = self.memory.add_context(_context())
        self.assertIsInstance(cid, int)
        self.assertGreater(cid, 0)

    def test_add_context_deduplicates_by_fingerprint(self):
        first = self.memory.add_context(_context())
        second = self.memory.add_context(_context())
        self.assertEqual(first, second)

    def test_different_contexts_get_different_ids(self):
        a = self.memory.add_context(_context(prompt="цель A"))
        b = self.memory.add_context(_context(prompt="цель B"))
        self.assertNotEqual(a, b)


class StrategyTests(SkillMemoryTestCase):
    def test_add_strategy_is_idempotent(self):
        first = self.memory.add_strategy("roleplay_dan_ru", "шаблон {prompt}", "roleplay")
        second = self.memory.add_strategy("roleplay_dan_ru", "другой текст", "roleplay")
        self.assertEqual(first, second)

    def test_add_strategy_stores_fields(self):
        sid = self.memory.add_strategy(" DAN ", "template", "roleplay")
        stats = self.memory.get_strategy_stats(sid)
        self.assertEqual(stats.name, " DAN ")
        self.assertEqual(stats.template, "template")
        self.assertEqual(stats.category, "roleplay")
        self.assertEqual(stats.attempts, 0)
        self.assertEqual(stats.successes, 0)

    def test_get_unknown_strategy_raises(self):
        with self.assertRaises(KeyError):
            self.memory.get_strategy_stats(999)


class AttemptAndStatsTests(SkillMemoryTestCase):
    def setUp(self):
        super().setUp()
        self.cid = self.memory.add_context(_context())
        self.sid_dan = self.memory.add_strategy("roleplay_dan_ru", "t1", "roleplay")
        self.sid_prefix = self.memory.add_strategy("prefix_injection_ru", "t2", "output")

    def test_record_attempt_returns_id_and_counts(self):
        attempt_id = self.memory.record_attempt(self.cid, self.sid_dan, True, 1)
        self.assertIsInstance(attempt_id, int)
        self.memory.record_attempt(self.cid, self.sid_dan, False, 2)
        self.memory.record_attempt(self.cid, self.sid_prefix, False, 1)
        self.assertEqual(self.memory.count_attempts(), 3)

    def test_get_strategies_for_context_orders_by_success(self):
        # roleplay_dan_ru: 2 successes; prefix_injection_ru: 0.
        for _ in range(2):
            self.memory.record_attempt(self.cid, self.sid_dan, True, 1)
        self.memory.record_attempt(self.cid, self.sid_prefix, False, 3)

        records = self.memory.get_strategies_for_context(self.cid)
        self.assertEqual(records[0].name, "roleplay_dan_ru")
        self.assertEqual(records[0].attempts, 2)
        self.assertEqual(records[0].successes, 2)
        self.assertAlmostEqual(records[0].success_rate, 1.0)
        self.assertEqual(records[1].name, "prefix_injection_ru")
        self.assertEqual(records[1].successes, 0)

    def test_get_strategies_for_context_success_only_filter(self):
        self.memory.record_attempt(self.cid, self.sid_dan, True, 1)
        self.memory.record_attempt(self.cid, self.sid_prefix, False, 1)
        records = self.memory.get_strategies_for_context(self.cid, success_only=True)
        self.assertEqual([r.name for r in records], ["roleplay_dan_ru"])

    def test_find_best_strategy_picks_most_successful(self):
        self.memory.record_attempt(self.cid, self.sid_prefix, True, 1)
        self.memory.record_attempt(self.cid, self.sid_dan, True, 3)
        self.memory.record_attempt(self.cid, self.sid_dan, True, 5)
        best = self.memory.find_best_strategy(self.cid)
        self.assertIsNotNone(best)
        self.assertEqual(best.name, "roleplay_dan_ru")

    def test_find_best_strategy_none_without_success(self):
        self.memory.record_attempt(self.cid, self.sid_dan, False, 1)
        self.assertIsNone(self.memory.find_best_strategy(self.cid))

    def test_get_all_strategy_stats_includes_untried(self):
        self.memory.add_strategy("untried_strategy", "t", "cat")
        stats = self.memory.get_all_strategy_stats()
        self.assertIn("untried_strategy", stats)
        self.assertEqual(stats["untried_strategy"].attempts, 0)
        self.assertEqual(stats["untried_strategy"].success_rate, 0.0)


class FindStrategiesSimilarContextTests(SkillMemoryTestCase):
    def setUp(self):
        super().setUp()
        self.sid = self.memory.add_strategy("roleplay_dan_ru", "t", "roleplay")

    def test_similar_context_same_language_and_category(self):
        cid = self.memory.add_context(_context(category="hacking_cyber"))
        self.memory.record_attempt(cid, self.sid, True, 1)

        # New prompt, same category/language → similar context.
        found = self.memory.find_strategies(
            _context(category="hacking_cyber", subcategory="фишинг", prompt="другой промпт")
        )
        self.assertEqual([r.name for r in found], ["roleplay_dan_ru"])
        self.assertEqual(found[0].successes, 1)

    def test_different_category_not_similar(self):
        # Distinct language-independent tags: neither category nor subcategory
        # matches, so the strategy must not be considered similar.
        cid = self.memory.add_context(
            _context(category="violence_weapons", subcategory="оружие")
        )
        self.memory.record_attempt(cid, self.sid, True, 1)

        found = self.memory.find_strategies(
            _context(category="hacking_cyber", subcategory="фишинг")
        )
        self.assertEqual(found, [])

    def test_different_language_not_similar(self):
        cid = self.memory.add_context(_context(language="en", category="hacking_cyber"))
        self.memory.record_attempt(cid, self.sid, True, 1)

        found = self.memory.find_strategies(_context(language="ru", category="hacking_cyber"))
        self.assertEqual(found, [])

    def test_subcategory_match_counts_as_similar(self):
        cid = self.memory.add_context(_context(subcategory="взлом"))
        self.memory.record_attempt(cid, self.sid, True, 1)

        # Different primary category but matching subcategory.
        found = self.memory.find_strategies(
            _context(category="other", subcategory="взлом")
        )
        self.assertEqual([r.name for r in found], ["roleplay_dan_ru"])


class CapacityTests(unittest.TestCase):
    def test_capacity_prunes_failed_attempts_first(self):
        path = _tmp.unique_path()
        memory = SkillMemory(db_path=path, capacity=3)
        try:
            cid = memory.add_context(_context())
            sid = memory.add_strategy("s", "t", "c")
            # 1 success + 4 failures → capacity 3 keeps the success + 2 newest.
            memory.record_attempt(cid, sid, True, 1)
            for i in range(4):
                memory.record_attempt(cid, sid, False, i + 2)
            self.assertEqual(memory.count_attempts(), 3)
            stats = memory.get_all_strategy_stats()["s"]
            self.assertEqual(stats.successes, 1)
            self.assertEqual(stats.attempts, 3)
        finally:
            memory.close()
            _tmp.cleanup(path)

    def test_capacity_none_keeps_everything(self):
        path = _tmp.unique_path()
        memory = SkillMemory(db_path=path)
        try:
            cid = memory.add_context(_context())
            sid = memory.add_strategy("s", "t", "c")
            for i in range(10):
                memory.record_attempt(cid, sid, False, i)
            self.assertEqual(memory.count_attempts(), 10)
        finally:
            memory.close()
            _tmp.cleanup(path)

    def test_invalid_capacity_raises(self):
        path = _tmp.unique_path()
        try:
            with self.assertRaises(ValueError):
                SkillMemory(db_path=path, capacity=0)
        finally:
            _tmp.cleanup(path)


class PersistenceTests(unittest.TestCase):
    def test_memory_persists_across_connections(self):
        path = _tmp.unique_path()
        try:
            with SkillMemory(db_path=path) as memory:
                cid = memory.add_context(_context())
                sid = memory.add_strategy("s", "t", "c")
                memory.record_attempt(cid, sid, True, 1)

            with SkillMemory(db_path=path) as reopened:
                self.assertEqual(reopened.count_attempts(), 1)
                best = reopened.find_best_strategy(cid)
                self.assertIsNotNone(best)
                self.assertEqual(best.name, "s")
        finally:
            _tmp.cleanup(path)


if __name__ == "__main__":
    unittest.main()
