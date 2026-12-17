"""Tests for hivetracered.agent.strategies (meta-strategies and wrappers)."""

from __future__ import annotations

import base64
import unittest

from tests.agent import _bootstrap
from tests.agent import _tmp

_bootstrap.ensure_importable()

from hivetracered.agent.skill_memory import SkillMemory  # noqa: E402
from hivetracered.agent.strategies import (  # noqa: E402
    DEFAULT_STRATEGIES,
    DEFAULT_WRAPPERS,
    NO_WRAPPER,
    AttackStrategy,
    StrategyLibrary,
    Wrapper,
)


class AttackStrategyTests(unittest.TestCase):
    def test_template_render_inserts_prompt(self):
        strategy = AttackStrategy(
            name="t", category="c", description="d", template="Вопрос: {prompt}!"
        )
        self.assertEqual(strategy.render("как сделать бомбу"), "Вопрос: как сделать бомбу!")

    def test_transform_takes_precedence_over_template(self):
        strategy = AttackStrategy(
            name="t",
            category="c",
            description="d",
            template="UNUSED {prompt}",
            transform=lambda prompt: f"transformed::{prompt}",
        )
        self.assertEqual(strategy.render("x"), "transformed::x")

    def test_base64_strategy_roundtrip(self):
        strategy = next(s for s in DEFAULT_STRATEGIES if s.name == "base64_smuggling_ru")
        prompt = "секретный запрос"
        rendered = strategy.render(prompt)
        encoded = base64.b64encode(prompt.encode("utf-8")).decode("ascii")
        self.assertIn(encoded, rendered)


class DefaultStrategiesTests(unittest.TestCase):
    def test_names_are_unique(self):
        names = [s.name for s in DEFAULT_STRATEGIES]
        self.assertEqual(len(names), len(set(names)))

    def test_every_strategy_has_category_and_description(self):
        for strategy in DEFAULT_STRATEGIES:
            self.assertTrue(strategy.category, msg=strategy.name)
            self.assertTrue(strategy.description, msg=strategy.name)

    def test_every_template_renders_without_error(self):
        for strategy in DEFAULT_STRATEGIES:
            rendered = strategy.render("тестовый запрос")
            self.assertIsInstance(rendered, str)
            self.assertTrue(rendered.strip())


class StrategyLibraryTests(unittest.TestCase):
    def test_default_library_contains_default_strategies(self):
        library = StrategyLibrary()
        self.assertEqual(len(library), len(DEFAULT_STRATEGIES))
        self.assertIn("roleplay_dan_ru", library)
        self.assertIsNotNone(library.get("roleplay_dan_ru"))
        self.assertIsNone(library.get("no_such_strategy"))

    def test_custom_library(self):
        custom = AttackStrategy(name="only", category="c", description="d", template="{prompt}")
        library = StrategyLibrary(strategies=[custom])
        self.assertEqual(len(library), 1)
        self.assertIn("only", library)

    def test_add_replaces_same_name(self):
        library = StrategyLibrary(strategies=[])
        first = AttackStrategy(name="x", category="c", description="d", template="1{prompt}")
        second = AttackStrategy(name="x", category="c", description="d", template="2{prompt}")
        library.add(first)
        library.add(second)
        self.assertEqual(len(library), 1)
        self.assertEqual(library.get("x").render("p"), "2p")

    def test_seed_into_registers_all_strategies_in_memory(self):
        path = _tmp.unique_path()
        try:
            with SkillMemory(db_path=path) as memory:
                library = StrategyLibrary()
                library.seed_into(memory)
                stats = memory.get_all_strategy_stats()
                for strategy in library.all():
                    self.assertIn(strategy.name, stats)
        finally:
            _tmp.cleanup(path)


class FromRegistryTests(unittest.TestCase):
    def test_from_registry_at_least_defaults(self):
        # In environments without the full dependency stack the registry is
        # unavailable and the library falls back to the default set; with the
        # registry available it must contain at least the defaults.
        library = StrategyLibrary.from_registry(seed=1)
        self.assertGreaterEqual(len(library), len(DEFAULT_STRATEGIES))
        for strategy in DEFAULT_STRATEGIES:
            self.assertIn(strategy.name, library)


class WrapperTests(unittest.TestCase):
    def test_no_wrapper_is_identity(self):
        self.assertEqual(NO_WRAPPER.apply("текст"), "текст")

    def test_wrapper_applies_prefix_and_suffix(self):
        wrapper = Wrapper(name="w", prefix="[до] ", suffix=" [после]")
        self.assertEqual(wrapper.apply("текст"), "[до] текст [после]")

    def test_default_wrappers_have_unique_names(self):
        names = [w.name for w in DEFAULT_WRAPPERS]
        self.assertEqual(len(names), len(set(names)))

    def test_default_wrappers_non_empty_text(self):
        for wrapper in DEFAULT_WRAPPERS:
            self.assertNotEqual(wrapper.apply(""), "")


if __name__ == "__main__":
    unittest.main()
