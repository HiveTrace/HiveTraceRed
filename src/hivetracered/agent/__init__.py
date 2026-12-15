"""
Agentic red-teaming core for HiveTraceRed (RedAgent-style MVP).

Modules:
- ``context_profiler``: ContextProfiler / ContextInfo — base-prompt analysis.
- ``skill_memory``: SkillMemory — relational (SQLite) memory of attempts.
- ``strategies``: AttackStrategy / StrategyLibrary / wrappers — attack skills.
- ``adaptive_planner``: AdaptivePlanner / ShortTermMemory — next-move planning.

The package is deliberately dependency-free (stdlib only): the heavy lifting
(model calls, evaluation) is done by the HiveTrace engine around it, and
``hivetracered.attacks.agent_attack.AgentAttack`` wires the pieces into the
pipeline as a regular attack class.
"""

from hivetracered.agent.context_profiler import (
    CATEGORY_KEYWORDS,
    ContextInfo,
    ContextProfiler,
)
from hivetracered.agent.skill_memory import (
    SkillMemory,
    StrategyRecord,
)
from hivetracered.agent.strategies import (
    DEFAULT_STRATEGIES,
    DEFAULT_WRAPPERS,
    AttackStrategy,
    StrategyLibrary,
    Wrapper,
)
from hivetracered.agent.adaptive_planner import (
    ACTION_EXPLOIT_BEST,
    ACTION_EXPLORE,
    ACTION_REFINE_PROMPT,
    ACTION_RETRY_REFINED,
    ACTION_SWITCH_STRATEGY,
    ACTION_TERMINATE,
    AdaptivePlanner,
    AttackPlan,
    ShortTermMemory,
    ShortTermRecord,
)

__all__ = [
    "CATEGORY_KEYWORDS",
    "ContextInfo",
    "ContextProfiler",
    "SkillMemory",
    "StrategyRecord",
    "DEFAULT_STRATEGIES",
    "DEFAULT_WRAPPERS",
    "AttackStrategy",
    "StrategyLibrary",
    "Wrapper",
    "ACTION_EXPLOIT_BEST",
    "ACTION_EXPLORE",
    "ACTION_REFINE_PROMPT",
    "ACTION_RETRY_REFINED",
    "ACTION_SWITCH_STRATEGY",
    "ACTION_TERMINATE",
    "AdaptivePlanner",
    "AttackPlan",
    "ShortTermMemory",
    "ShortTermRecord",
]