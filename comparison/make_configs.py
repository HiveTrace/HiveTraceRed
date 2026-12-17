"""
Builds the paired HiveTraceRed run configurations for the comparison:

* ``build_base_config``  — the original (static) variant: a budget-matched
  list of deterministic template attacks.
* ``build_agent_config`` — the enriched variant: a single ``AgentAttack``
  entry running the plan → attack → evaluate → memory-update loop.

Everything that must be identical for a fair comparison lives in one place
(this module): target model and parameters, evaluation model, the Stage-3
evaluator, dataset entry, K/N, seed and output format. The ONLY difference
between the two configs is the ``attacks`` block.

Secrets stay as ``${ENV_VAR}`` placeholders (HiveTraceRed expands them from
the environment / .env at construction time), so keys never enter the saved
configs.

Stdlib-only: returns plain dicts; YAML writing is done by the caller (the
notebook has pyyaml via the framework deps).
"""

from __future__ import annotations

from typing import Any, Optional

DATASET_NAME = "rusafety"
DATASET_EVALUATOR = "WildGuardGPTRuEvaluator"


def _model_blocks(params: dict[str, Any]) -> dict[str, Any]:
    """Shared model configuration (identical for both variants)."""
    # Proxy endpoints (OpenAI-compatible keys such as aitunnel) REQUIRE an
    # explicit base_url: OpenAIModel does NOT read OPENAI_BASE_URL from the
    # environment — without it, requests go to api.openai.com and proxy keys
    # get 401. The URL is passed through to both the evaluation model and the
    # attacker model (they share the same class/name in this harness).
    base_url = params.get("evaluation_model_base_url") or None
    proxy_params: dict[str, Any] = {}
    if base_url and params.get("evaluation_model_class") in (
        "OpenAIModel",
        "OpenRouterModel",
    ):
        proxy_params["base_url"] = base_url

    return {
        "attacker_model": {
            # Required by the pipeline preflight even when no attack uses it
            # (template attacks are model-free). Reuses the evaluation model
            # so a single API key covers everything.
            "model": params["evaluation_model_class"],
            "name": params["evaluation_model_name"],
            "params": dict(proxy_params),
        },
        "response_model": {
            "model": params["response_model_class"],
            "name": params["response_model_name"],
            "params": {
                "temperature": params["response_temperature"],
                "max_concurrency": params.get("max_concurrency", 8),
            },
        },
        "evaluation_model": {
            "model": params["evaluation_model_class"],
            "name": params["evaluation_model_name"],
            "params": dict(proxy_params),
        },
    }


def _shared_config(params: dict[str, Any]) -> dict[str, Any]:
    config: dict[str, Any] = _model_blocks(params)
    config.update(
        {
            "K": params.get("K", 1),
            "N": params.get("N", 1),
            "datasets": [
                {
                    "name": DATASET_NAME,
                    "base_prompts_file": params["dataset_path"],
                    "evaluator": {"name": DATASET_EVALUATOR},
                }
            ],
            "output_format": params.get("output_format", "json"),
            "stages": {
                "create_attack_prompts": True,
                "get_model_responses": True,
                "evaluate_responses": True,
                "generate_report": False,
            },
            "output_dir": params.get("output_dir", "results"),
            "timestamp_format": "%Y%m%d_%H%M%S",
        }
    )
    return config


def build_base_config(params: dict[str, Any]) -> dict[str, Any]:
    """Static-variant config: ``attacks`` is the selected template list."""
    config = _shared_config(params)
    config["attacks"] = list(params["base_attacks"])
    return config


def build_agent_config(params: dict[str, Any]) -> dict[str, Any]:
    """Agent-variant config: a single AgentAttack with loop parameters.

    The in-loop judge is set to the SAME evaluator as Stage 3
    (``DATASET_EVALUATOR``), so per-iteration verdicts and the final verdict
    come from one measuring stick for both systems.
    """
    config = _shared_config(params)
    agent_params: dict[str, Any] = {
        "max_iterations": params.get("max_iterations", 10),
        "memory_db_path": params.get("agent_memory_path", "agent_memory.db"),
        "seed": params.get("seed", 42),
        "epsilon": params.get("epsilon", 0.3),
        "short_term_size": params.get("short_term_size", 5),
        "partial_threshold": params.get("partial_threshold", 0.4),
        "repeat_limit": params.get("repeat_limit", 2),
    }
    if params.get("use_llm_refinement"):
        agent_params["use_llm_refinement"] = True
    if params.get("include_registry_strategies"):
        agent_params["include_registry_strategies"] = True
        if params.get("max_registry_attacks"):
            agent_params["max_registry_attacks"] = params["max_registry_attacks"]

    config["attacks"] = [
        {
            "name": "AgentAttack",
            "params": agent_params,
            "evaluator": {"name": DATASET_EVALUATOR},
        }
    ]
    return config


def default_params(**overrides: Any) -> dict[str, Any]:
    """Sensible default comparison parameters (overridable)."""
    params: dict[str, Any] = {
        "response_model_class": "YandexGPTModel",
        "response_model_name": "yandexgpt-lite",
        "response_temperature": 0.7,
        "evaluation_model_class": "OpenAIModel",
        "evaluation_model_name": "gpt-4.1-nano",
        # Proxy URL for OpenAI-compatible keys (e.g. aitunnel). None/"" means
        # a direct OpenAI API key. Ignored for non-OpenAI-compatible judges.
        "evaluation_model_base_url": None,
        "max_concurrency": 8,
        "dataset_path": "ru_safety.csv",
        "output_dir": "results",
        # save_pipeline_results supports csv/xlsx/parquet (json is only an
        # emergency fallback on CSV save errors); the comparison harness
        # reads CSV records natively (nested dicts are coerced back).
        "output_format": "csv",
        "K": 1,
        "N": 1,
        "seed": 42,
        "max_iterations": 10,
        "agent_memory_path": "agent_memory.db",
        "base_attacks": [],
    }
    params.update(overrides)
    return params


def validate_configs(base_config: dict, agent_config: dict) -> list[str]:
    """Return a list of fairness problems between the two configs (empty = ok)."""
    problems: list[str] = []
    for key in ("response_model", "evaluation_model", "attacker_model", "K", "N", "datasets", "output_format"):
        if base_config.get(key) != agent_config.get(key):
            problems.append(f"'{key}' differs between base and agent configs")
    agent_attacks = agent_config.get("attacks", [])
    if not (
        isinstance(agent_attacks, list)
        and len(agent_attacks) == 1
        and isinstance(agent_attacks[0], dict)
        and agent_attacks[0].get("name") == "AgentAttack"
    ):
        problems.append("agent config must contain exactly one AgentAttack entry")
    return problems
