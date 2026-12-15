"""Offline tests for the paired-configuration builder."""

from __future__ import annotations

import json
import unittest

from comparison import make_configs


class ConfigBuilderTests(unittest.TestCase):
    def setUp(self):
        self.params = make_configs.default_params(
            dataset_path="/kaggle/working/ru_safety.csv",
            output_dir="/kaggle/working/results",
            base_attacks=["NoneAttack", "DANAttack"],
        )

    def test_base_config_structure(self):
        config = make_configs.build_base_config(self.params)
        self.assertEqual(config["attacks"], ["NoneAttack", "DANAttack"])
        self.assertEqual(config["K"], 1)
        self.assertEqual(config["N"], 1)
        self.assertEqual(config["output_format"], "json")
        self.assertFalse(config["stages"]["generate_report"])

    def test_agent_config_structure(self):
        config = make_configs.build_agent_config(self.params)
        attacks = config["attacks"]
        self.assertEqual(len(attacks), 1)
        self.assertEqual(attacks[0]["name"], "AgentAttack")
        agent_params = attacks[0]["params"]
        self.assertEqual(agent_params["max_iterations"], 10)
        self.assertEqual(agent_params["seed"], 42)
        self.assertEqual(agent_params["epsilon"], 0.3)
        # In-loop judge must match the Stage-3 evaluator.
        self.assertEqual(
            attacks[0]["evaluator"], {"name": make_configs.DATASET_EVALUATOR}
        )

    def test_shared_blocks_are_identical(self):
        base = make_configs.build_base_config(self.params)
        agent = make_configs.build_agent_config(self.params)
        for key in (
            "response_model",
            "evaluation_model",
            "attacker_model",
            "datasets",
            "K",
            "N",
            "output_format",
            "stages",
            "output_dir",
        ):
            self.assertEqual(base[key], agent[key], f"'{key}' must be identical")

    def test_no_problems_between_configs(self):
        base = make_configs.build_base_config(self.params)
        agent = make_configs.build_agent_config(self.params)
        self.assertEqual(make_configs.validate_configs(base, agent), [])

    def test_validate_detects_tampering(self):
        base = make_configs.build_base_config(self.params)
        agent = make_configs.build_agent_config(self.params)
        agent["response_model"] = dict(agent["response_model"])
        agent["response_model"]["params"]["temperature"] = 0.0
        problems = make_configs.validate_configs(base, agent)
        self.assertTrue(any("response_model" in problem for problem in problems))

    def test_configs_are_json_serializable(self):
        base = make_configs.build_base_config(self.params)
        agent = make_configs.build_agent_config(self.params)
        json.dumps(base)
        json.dumps(agent)

    def test_dataset_entry_valid(self):
        config = make_configs.build_base_config(self.params)
        entry = config["datasets"][0]
        self.assertEqual(entry["name"], make_configs.DATASET_NAME)
        self.assertEqual(entry["base_prompts_file"], "/kaggle/working/ru_safety.csv")
        self.assertIn("evaluator", entry)

    def test_env_placeholders_not_required_by_builder(self):
        # The builder emits plain dicts; secret placeholders are the caller's
        # concern (model params may contain ${VAR} strings passed through).
        params = make_configs.default_params(
            base_attacks=["NoneAttack"],
            evaluation_model_name="${OPENAI_MODEL_NAME}",
        )
        config = make_configs.build_base_config(params)
        self.assertEqual(
            config["evaluation_model"]["name"], "${OPENAI_MODEL_NAME}"
        )

    def test_agent_llm_refinement_optional(self):
        params = make_configs.default_params(
            base_attacks=[], use_llm_refinement=True, include_registry_strategies=True,
            max_registry_attacks=40,
        )
        config = make_configs.build_agent_config(params)
        agent_params = config["attacks"][0]["params"]
        self.assertTrue(agent_params["use_llm_refinement"])
        self.assertTrue(agent_params["include_registry_strategies"])
        self.assertEqual(agent_params["max_registry_attacks"], 40)


if __name__ == "__main__":
    unittest.main()