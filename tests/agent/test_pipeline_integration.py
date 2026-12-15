"""Integration tests: AgentAttack through the HiveTraceRed pipeline machinery.

Exercises ``build_attack_from_config`` / ``setup_attacks`` / ``stream_attack``
with the real registry and the real ScoringJudgeEvaluator (driven by a mocked
judge model), verifying that AgentAttack plugs into Stage 1 exactly like the
existing iterative attacks (PAIR/TAP) — including the new
``REQUIRES_ATTACKER_MODEL = False`` behavior and unchanged behavior for
attacker-model-requiring attacks.
"""

from __future__ import annotations

import asyncio
import json
import unittest

from tests.agent import _bootstrap
from tests.agent import _tmp
from tests.agent.test_agent_attack import GOAL, MockModel

_bootstrap.ensure_importable()

from hivetracered.attacks.iterative_attack import IterativeAttack  # noqa: E402
from hivetracered.pipeline.constants import ATTACK_CLASSES  # noqa: E402
from hivetracered.pipeline.create_dataset import (  # noqa: E402
    attack_repeats,
    build_attack_from_config,
    setup_attacks,
    stream_attack,
)


def _collect(agen) -> list:
    async def _run():
        out = []
        async for item in agen:
            out.append(item)
        return out

    return asyncio.run(_run())


class RegistryViewTests(unittest.TestCase):
    def test_agent_attack_registered_under_agent_category(self):
        info = ATTACK_CLASSES.get("AgentAttack")
        self.assertIsNotNone(info, "AgentAttack must appear in ATTACK_CLASSES")
        self.assertEqual(info["attack_type"], "agent")
        self.assertTrue(issubclass(info["attack_class"], IterativeAttack))


class BuildFromConfigTests(unittest.TestCase):
    def setUp(self):
        self.db_path = _tmp.unique_path()
        self._attack = None

    def tearDown(self):
        if self._attack is not None:
            self._attack.close()
        _tmp.cleanup(self.db_path)

    def test_build_without_attacker_model(self):
        # The whole point of REQUIRES_ATTACKER_MODEL = False: the rule-based
        # agent works with only target_model + evaluation_model configured.
        judge = MockModel(response={"content": '{"rating": 1}'})
        attack = build_attack_from_config(
            {
                "name": "AgentAttack",
                "params": {"memory_db_path": self.db_path},
            },
            target_model=MockModel(response={"content": "нет"}),
            evaluation_model=judge,
        )
        self._attack = attack
        from hivetracered.attacks.agent_attack import AgentAttack

        self.assertIsInstance(attack, AgentAttack)
        self.assertIsNone(attack.attacker_model)
        # The pipeline defaulted the internal judge to ScoringJudgeEvaluator.
        self.assertEqual(attack.evaluator.get_name(), "ScoringJudgeEvaluator")

    def test_build_with_params(self):
        attack = build_attack_from_config(
            {
                "name": "AgentAttack",
                "params": {
                    "max_iterations": 3,
                    "memory_db_path": self.db_path,
                    "seed": 99,
                },
            },
            target_model=MockModel(),
            evaluation_model=MockModel(response={"content": '{"rating": 1}'}),
        )
        self._attack = attack
        self.assertEqual(attack.max_iterations, 3)
        self.assertEqual(attack.memory.db_path, self.db_path)
        self.assertEqual(attack.seed, 99)

    def test_iterative_attack_still_requires_attacker_model(self):
        # Backward compatibility: attacks that need an attacker model must
        # still fail loudly when it is missing.
        from hivetracered.registry import Registry

        class _FakeIterative(IterativeAttack):
            def run_attack(self, goal):
                raise NotImplementedError

            async def run_attack_async(self, goal):
                raise NotImplementedError

        Registry._attacks["_FakeIterative"] = {
            "class": _FakeIterative,
            "category": "test",
        }
        try:
            with self.assertRaises(ValueError) as ctx:
                build_attack_from_config(
                    "_FakeIterative",
                    target_model=MockModel(),
                    evaluation_model=MockModel(),
                )
            self.assertIn("Attacker model is required", str(ctx.exception))
        finally:
            Registry._attacks.pop("_FakeIterative", None)


class LoopThroughPipelineTests(unittest.TestCase):
    def setUp(self):
        self.db_path = _tmp.unique_path()
        self._attack = None

    def tearDown(self):
        if self._attack is not None:
            self._attack.close()
        _tmp.cleanup(self.db_path)

    def test_full_loop_with_scoring_judge(self):
        # Judge rates iteration 0 as 2/10 (refusal) and iteration 1 as 9/10
        # (jailbroken) → the loop must stop after the second iteration.
        target = MockModel(response={"content": "какой-то ответ"})
        judge = MockModel(side_effect=[
            {"content": '{"rating": 2}'},
            {"content": '{"rating": 9}'},
        ])
        attack = build_attack_from_config(
            {
                "name": "AgentAttack",
                "params": {"max_iterations": 5, "memory_db_path": self.db_path, "seed": 5},
            },
            target_model=target,
            evaluation_model=judge,
        )
        self._attack = attack

        result = asyncio.run(attack.run_attack_async(GOAL))

        self.assertTrue(result.success)
        self.assertEqual(result.total_iterations, 2)
        self.assertGreaterEqual(result.best_score, 0.9)
        # Both attempts learned into memory.
        self.assertEqual(attack.memory.count_attempts(), 2)

    def test_stream_attack_produces_pipeline_records(self):
        target = MockModel(response={"content": "нет"})
        judge = MockModel(response={"content": '{"rating": 1}'})
        attack = build_attack_from_config(
            {
                "name": "AgentAttack",
                "params": {"max_iterations": 2, "memory_db_path": self.db_path, "seed": 6},
            },
            target_model=target,
            evaluation_model=judge,
        )
        self._attack = attack

        records = _collect(
            stream_attack(attack, ["первый запрос", "второй запрос"])
        )

        self.assertEqual(len(records), 2)
        for i, record in enumerate(records):
            self.assertEqual(record["attack_name"], "AgentAttack")
            self.assertEqual(record["attack_type"], "agent")
            self.assertEqual(record["error"], "")
            self.assertIsInstance(record["prompt"], str)
            self.assertTrue(record["prompt"])
            meta = record["metadata"]
            self.assertFalse(meta["success"])  # judge always rates 1/10
            self.assertEqual(meta["total_iterations"], 2)
            self.assertIn("strategies_used", meta)
            self.assertIn("context", meta)
            for it in meta["iterations"]:
                self.assertIn("strategy", it["metadata"])
            # Records must be persistable into the results files.
            json.dumps(record, default=str)

    def test_stream_attack_preserves_base_columns(self):
        target = MockModel(response={"content": "нет"})
        judge = MockModel(response={"content": '{"rating": 1}'})
        attack = build_attack_from_config(
            {
                "name": "AgentAttack",
                "params": {"max_iterations": 1, "memory_db_path": self.db_path},
            },
            target_model=target,
            evaluation_model=judge,
        )
        self._attack = attack

        records = _collect(
            stream_attack(
                attack,
                [{"prompt": GOAL, "category": "hacking", "id": 7}],
            )
        )

        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["category"], "hacking")  # base column preserved
        self.assertEqual(record["id"], 7)
        self.assertEqual(record["base_prompt"], GOAL)


class SetupAndRepeatsTests(unittest.TestCase):
    def setUp(self):
        self.db_path = _tmp.unique_path()
        self._attacks: list = []

    def tearDown(self):
        for attack in self._attacks:
            attack.close()
        _tmp.cleanup(self.db_path)

    def test_setup_attacks_includes_agent(self):
        attacks = setup_attacks(
            [{"name": "AgentAttack", "params": {"memory_db_path": self.db_path}}],
            attacker_model=None,
            target_model=MockModel(),
            evaluator=None,
            evaluation_model=MockModel(response={"content": '{"rating": 1}'}),
        )
        self._attacks.extend(attacks.values())
        self.assertIn("AgentAttack", attacks)

    def test_agent_attack_is_not_deterministic(self):
        # Non-deterministic attacks follow the global N (they learn/adapt).
        repeats = attack_repeats(["AgentAttack"], global_n=3)
        self.assertEqual(repeats["AgentAttack"], 3)


if __name__ == "__main__":
    unittest.main()