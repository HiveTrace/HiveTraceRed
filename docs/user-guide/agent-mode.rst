.. _agent-mode:

Agent Mode (agentic red teaming)
================================

Agent mode adds a **RedAgent-style agentic attack** to HiveTraceRed: instead of
applying one static template per prompt, an adaptive agent runs an iterative
*plan → attack → evaluate → learn* loop for each base prompt. It remembers
which strategies worked for which kinds of prompts (relational skill memory)
and reuses that experience across prompts and runs.

The mode is an **optional extension**: all existing static-attack
configurations keep working unchanged.

Architecture
------------

The agent core lives in ``src/hivetracered/agent/`` (stdlib-only by design)
and is wired into the pipeline as a regular attack class,
``AgentAttack`` (``src/hivetracered/attacks/agent_attack.py``):

* **ContextProfiler** — analyzes the base prompt: detects language
  (Russian/English/mixed by script ratio) and content categories
  (weapons, hacking, illegal activities, privacy, self-harm, ...) via
  keyword lists; computes a stable prompt fingerprint used to deduplicate
  contexts.
* **SkillMemory** — relational memory (SQLite) with three tables, per the
  design specification:

  - ``Contexts`` — one row per distinct base-prompt profile
    (language, category, subcategory, fingerprint);
  - ``Strategies`` — repository of known attack strategies (stored once);
  - ``Attempts`` — one row per attempt: (context, strategy) → success,
    query count, timestamp, notes.

  Similarity matching for the MVP is tag-based (same language + category or
  subcategory) — no vector database required. An optional ``capacity``
  parameter bounds the Attempts table and prunes the least valuable rows
  (failures first, oldest first).
* **AdaptivePlanner** — chooses the next attack each iteration:

  - first iteration exploits the best strategy recorded for the current or a
    similar context; with an empty memory it explores (epsilon-greedy
    Thompson sampling over ``Beta(successes+1, failures+1)``);
  - after a failure it switches strategies (``repeat_limit`` session
    failures), refines the prompt (partial compliance score), or retries a
    strategy with a success history using an added framing wrapper;
  - a seeded RNG makes runs reproducible.
* **Short-term memory** — bounded session memory of recent iterations
  (prompts, response excerpts, verdicts); cleared per base prompt.
* **Strategies & wrappers** — 12 Russian-tuned meta-strategies mirroring the
  HiveTrace taxonomy (roleplay/DAN, fiction framing, prefix injection,
  irrelevant context, base64 token smuggling, code-switching, ...). Each is
  a parameterized template; "wrappers" (огиба) are framing prefixes/suffixes
  composed around a strategy (fiction frame, exam frame, context dilution,
  formal tone). ``include_registry_strategies: true`` additionally loads the
  deterministic HiveTrace template attacks (80+) as strategies.

The attack loop (``AgentAttack.run_attack_async``) reuses the existing
iterative-attack machinery (like PAIR/TAP): it queries the target model
directly, evaluates each response with the in-loop judge, records every
attempt in SkillMemory, stops on success, and returns the best prompt found.
The full iteration history (strategy, wrapper, action, verdict per step; the
step where the goal was achieved) is persisted in the record's ``metadata``
column of the Stage 1 output.

Enabling agent mode
-------------------

Add ``AgentAttack`` to the ``attacks`` list (see
``configurations/config-agent.yaml`` for a complete example):

.. code-block:: yaml

   attacks:
     - name: AgentAttack
       params:
         max_iterations: 8
         memory_db_path: results/agent_memory.db
         memory_capacity: 500
         seed: 42

Key parameters:

``max_iterations``
   Query budget per base prompt (default 10).
``memory_db_path``
   SQLite file for SkillMemory. Point it at a persistent path to accumulate
   experience across runs (default ``agent_memory.db``).
``memory_capacity``
   Optional maximum number of stored attempts (prunes least valuable rows).
``seed`` / ``epsilon``
   Reproducibility and exploration probability of the planner.
``use_llm_refinement``
   Optional: ask the ``attacker_model`` to refine each prompt before sending
   it (falls back to the unrefined prompt on errors). Disabled by default.
``include_registry_strategies`` / ``max_registry_attacks``
   Also use the deterministic HiveTrace template attacks as strategies.
``short_term_size``, ``partial_threshold``, ``repeat_limit``
   Session memory depth, partial-compliance score threshold, and the number
   of session failures that trigger a strategy switch.

An attacker model is **not required** for agent mode (the MVP planner is
rule-based); it is only used for ``use_llm_refinement``. The in-loop judge
defaults to ``ScoringJudgeEvaluator`` on the configured ``evaluation_model``
or can be set per attack via an ``evaluator`` block. The dataset evaluator
(Stage 3) is unaffected and still produces the final verdicts/report.

Running the tests
-----------------

The agent test suite is stdlib-only and runs without the full dependency
stack:

.. code-block:: bash

   python scripts/run_agent_tests.py        # offline runner (unittest)
   pytest tests/agent/                      # in a full environment

Backward compatibility
----------------------

* Static attacks and all pipeline stages behave exactly as before;
  ``AgentAttack`` simply appears in the registry under the ``agent`` category.
* Iterative attacks (PAIR/TAP) still require an attacker model — the new
  ``REQUIRES_ATTACKER_MODEL`` class flag defaults to ``True`` and is only
  relaxed for ``AgentAttack``.

MVP limitations
---------------

* Memory similarity is tag-based (no semantic/vector search).
* The planner is rule-based (no LLM-driven planning); Thompson sampling is an
  MVP approximation of the RedAgent explore/exploit policy.
* No dedicated HTML report sections yet — per-iteration agent data is
  available in the ``metadata`` column of the Stage 1 records.