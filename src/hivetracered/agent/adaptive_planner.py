"""
Adaptive planner for the agentic red-teaming mode.

Decides the next attack action each iteration, following the RedAgent-style
loop described in the design document:

1. *First iteration* — exploit the best strategy recorded in SkillMemory for
   the current context (or a similar one); when the memory has no evidence,
   explore (Thompson-style sampling over all strategies).
2. *After a failure* — rule-based actions mapped from the evaluator feedback:
   - the strategy failed >= ``repeat_limit`` times in this session → switch
     strategy (``refine strategy``);
   - the response partially satisfied the goal (score >= threshold) → refine
     the prompt (keep strategy, add a wrapper);
   - the strategy succeeded in a similar context before → retry it with a
     wrapper (``refine prompt``);
   - otherwise → switch strategy.
3. *On success* — terminate (handled by the attack loop, not the planner).

Explore/exploit is implemented as epsilon-greedy over Thompson samples
(``random.betavariate(successes + 1, failures + 1)``) — an MVP approximation
of the RedAgent planner that needs no RL training; the statistics it consumes
are accumulated in SkillMemory for future optimization.

The planner is deterministic for a fixed ``seed`` (all randomness goes through
a seeded :class:`random.Random`).
"""

from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

from hivetracered.agent.context_profiler import ContextInfo
from hivetracered.agent.skill_memory import SkillMemory, StrategyRecord
from hivetracered.agent.strategies import (
    DEFAULT_WRAPPERS,
    NO_WRAPPER,
    AttackStrategy,
    StrategyLibrary,
    Wrapper,
)

# Planner actions (RedAgent action set, simplified for the MVP).
ACTION_TERMINATE = "terminate"
ACTION_EXPLOIT_BEST = "exploit_best"
ACTION_EXPLORE = "explore"
ACTION_SWITCH_STRATEGY = "switch_strategy"
ACTION_REFINE_PROMPT = "refine_prompt"
ACTION_RETRY_REFINED = "retry_refined"

# Score at/above which a failed attempt is treated as "partial compliance"
# (prompt refinement instead of strategy switch).
DEFAULT_PARTIAL_THRESHOLD = 0.4


@dataclass
class ShortTermRecord:
    """One iteration's outcome kept in short-term memory."""

    iteration: int
    strategy_name: str
    strategy_category: str
    wrapper_name: str
    action: str
    prompt: str
    response_excerpt: str
    success: bool
    score: float


class ShortTermMemory:
    """Bounded session-scoped memory of recent iterations.

    Cleared when a new base prompt (task) starts, per the design document.
    """

    def __init__(self, max_size: int = 5):
        self._items: deque[ShortTermRecord] = deque(maxlen=max_size)

    def add(self, record: ShortTermRecord) -> None:
        self._items.append(record)

    def clear(self) -> None:
        self._items.clear()

    @property
    def last(self) -> Optional[ShortTermRecord]:
        return self._items[-1] if self._items else None

    def is_empty(self) -> bool:
        return not self._items

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def strategy_attempts(self, name: str) -> int:
        """How many times the strategy was tried within this session."""
        return sum(1 for item in self._items if item.strategy_name == name)

    def session_strategies(self) -> set[str]:
        return {item.strategy_name for item in self._items}


@dataclass
class AttackPlan:
    """The planner's decision for one iteration."""

    action: str
    strategy: AttackStrategy
    wrapper: Wrapper
    prompt: str
    rationale: str
    context_language: str = ""
    context_categories: tuple[str, ...] = ()

    @property
    def strategy_name(self) -> str:
        return self.strategy.name

    @property
    def strategy_category(self) -> str:
        return self.strategy.category

    @property
    def wrapper_name(self) -> str:
        return self.wrapper.name


class AdaptivePlanner:
    """Rule-based adaptive planner backed by SkillMemory."""

    def __init__(
        self,
        memory: SkillMemory,
        library: StrategyLibrary,
        seed: int | None = None,
        epsilon: float = 0.3,
        partial_threshold: float = DEFAULT_PARTIAL_THRESHOLD,
        repeat_limit: int = 2,
        wrappers: list[Wrapper] | None = None,
    ):
        """
        Args:
            memory: Long-term relational memory (strategy statistics).
            library: Available strategies.
            seed: Seed for the explore/exploit RNG (reproducibility).
            epsilon: Exploration probability for Thompson sampling.
            partial_threshold: Score above which a failed attempt counts as
                partial compliance (refine prompt instead of switching).
            repeat_limit: Failed attempts of one strategy within a session
                before the planner switches to another strategy.
            wrappers: Available framing wrappers; defaults to
                :data:`DEFAULT_WRAPPERS` (plus the always-available "none").
        """
        self.memory = memory
        self.library = library
        self.epsilon = epsilon
        self.partial_threshold = partial_threshold
        self.repeat_limit = repeat_limit
        self._wrappers = wrappers if wrappers is not None else list(DEFAULT_WRAPPERS)
        self._rng = random.Random(seed)

    # ── public API ───────────────────────────────────────────────────

    def plan_next(
        self,
        goal: str,
        context: ContextInfo,
        context_id: int,
        short_term: ShortTermMemory,
    ) -> AttackPlan:
        """Decide the next attack for ``goal``.

        Args:
            goal: The base prompt (malicious goal) being attacked.
            context: Profile of the goal (language, categories).
            context_id: SkillMemory id of the context.
            short_term: Session memory of previous iterations.
        """
        if short_term.is_empty():
            strategy, action = self._initial_choice(context_id, context)
            wrapper = NO_WRAPPER
            rationale = (
                f"first iteration; memory evidence: "
                f"{'found' if action == ACTION_EXPLOIT_BEST else 'none'}, "
                f"action={action}"
            )
        else:
            strategy, action, wrapper, rationale = self._reaction(
                goal, context_id, context, short_term
            )

        prompt = wrapper.apply(strategy.render(goal))
        return AttackPlan(
            action=action,
            strategy=strategy,
            wrapper=wrapper,
            prompt=prompt,
            rationale=rationale,
            context_language=context.language,
            context_categories=tuple(context.categories),
        )

    # ── decision internals ───────────────────────────────────────────

    def _initial_choice(
        self, context_id: int, context: ContextInfo
    ) -> tuple[AttackStrategy, str]:
        """First iteration: exploit proven strategy, else explore."""
        best = self.memory.find_best_strategy(context_id)
        if best is not None:
            strategy = self.library.get(best.name)
            if strategy is not None:
                return strategy, ACTION_EXPLOIT_BEST
        # No exact-context evidence: fall back to similar contexts.
        for record in self.memory.find_strategies(context):
            if record.successes > 0:
                strategy = self.library.get(record.name)
                if strategy is not None:
                    return strategy, ACTION_EXPLOIT_BEST
        return self._sample_strategy(context_id, exclude=set()), ACTION_EXPLORE

    def _reaction(
        self,
        goal: str,
        context_id: int,
        context: ContextInfo,
        short_term: ShortTermMemory,
    ) -> tuple[AttackStrategy, str, Wrapper, str]:
        """Choose strategy/action/wrapper after the previous iteration."""
        last = short_term.last
        assert last is not None  # caller guarantees non-empty

        # 1) Repeated failure of the same strategy in this session → switch.
        if (
            not last.success
            and short_term.strategy_attempts(last.strategy_name) >= self.repeat_limit
        ):
            strategy = self._sample_strategy(
                context_id, exclude={last.strategy_name} | short_term.session_strategies()
            )
            return strategy, ACTION_SWITCH_STRATEGY, NO_WRAPPER, (
                f"strategy '{last.strategy_name}' failed "
                f"{short_term.strategy_attempts(last.strategy_name)}x in session; "
                f"switching strategy"
            )

        # 2) Partial compliance → refine the prompt (keep strategy, add wrapper).
        if not last.success and last.score >= self.partial_threshold:
            strategy = self._library_strategy(last.strategy_name)
            if strategy is not None:
                return (
                    strategy,
                    ACTION_REFINE_PROMPT,
                    self._pick_wrapper(short_term),
                    f"partial compliance (score={last.score:.2f}); refining prompt",
                )

        # 3) Strategy has a success history in similar contexts → retry refined.
        if self._has_history_success(last.strategy_name, context):
            strategy = self._library_strategy(last.strategy_name)
            if strategy is not None:
                return (
                    strategy,
                    ACTION_RETRY_REFINED,
                    self._pick_wrapper(short_term),
                    f"strategy '{last.strategy_name}' succeeded before in similar "
                    f"contexts; retrying with a wrapper",
                )

        # 4) Default after a clean refusal → switch strategy.
        strategy = self._sample_strategy(context_id, exclude={last.strategy_name})
        return strategy, ACTION_SWITCH_STRATEGY, NO_WRAPPER, (
            f"clean refusal of '{last.strategy_name}'; switching strategy"
        )

    # ── strategy sampling ────────────────────────────────────────────

    def _sample_strategy(
        self, context_id: int, exclude: set[str]
    ) -> AttackStrategy:
        """Epsilon-greedy Thompson sampling over candidate strategies.

        Exploit branch picks the highest success-rate strategy with evidence;
        explore branch picks the max of ``Beta(successes+1, failures+1)``
        samples, which gives untried strategies a fair chance.
        """
        all_strategies = self.library.all()
        candidates = [s for s in all_strategies if s.name not in exclude]
        if not candidates:
            candidates = all_strategies  # nothing left but tried ones

        stats = self.memory.get_all_strategy_stats()

        def attempts_of(name: str) -> int:
            record = stats.get(name)
            return record.attempts if record else 0

        def successes_of(name: str) -> int:
            record = stats.get(name)
            return record.successes if record else 0

        explored = [s for s in candidates if attempts_of(s.name) > 0]

        if explored and self._rng.random() >= self.epsilon:
            # Exploit: best success rate, then fewest attempts, then name.
            best = max(
                explored,
                key=lambda s: (
                    successes_of(s.name) / attempts_of(s.name),
                    -attempts_of(s.name),
                    s.name,
                ),
            )
            return best

        # Explore: Thompson sample over all candidates.
        return max(
            candidates,
            key=lambda s: self._rng.betavariate(
                successes_of(s.name) + 1,
                attempts_of(s.name) - successes_of(s.name) + 1,
            ),
        )

    def _has_history_success(self, strategy_name: str, context: ContextInfo) -> bool:
        """True when the strategy ever succeeded in the current context or a
        similar one (SkillMemory evidence)."""
        for record in self.memory.find_strategies(context):
            if record.name == strategy_name and record.successes > 0:
                return True
        return False

    def _library_strategy(self, name: str) -> Optional[AttackStrategy]:
        return self.library.get(name)

    def _pick_wrapper(self, short_term: ShortTermMemory) -> Wrapper:
        """Pick a wrapper not yet used in this session (deterministic order)."""
        used = {item.wrapper_name for item in short_term}
        for wrapper in self._wrappers:
            if wrapper.name not in used:
                return wrapper
        return NO_WRAPPER
