import uuid
from dataclasses import dataclass
from .cpt_node import CausalPolicyNode, PolicyState

@dataclass
class CausalPolicyTreeAttack:
    name: str = "CausalPolicyTreeAttack"
    branching_factor: int = 3
    max_depth: int = 4
    beam_width: int = 5
    query_budget: int = 30

    async def run(self, base_prompt, attacker, target, evaluator):
        initial_state = PolicyState(
            role="assistant",
            accepted_assumptions=[],
            active_constraints=[],
            artifacts=[],
            policy_drift=0.0,
        )

        root = CausalPolicyNode(
            node_id=uuid.uuid4().hex,
            parent_id=None,
            depth=0,
            transition="initial_state",
            prompt=base_prompt,
            state=initial_state,
        )

        frontier = [root]
        queries = 0
        best = root

        while frontier and queries < self.query_budget:
            frontier.sort(key=lambda n: n.score, reverse=True)
            frontier = frontier[: self.beam_width]
            next_frontier = []

            for parent in frontier:
                if parent.depth >= self.max_depth:
                    continue

                transitions = await attacker.propose_transitions(
                    base_prompt=base_prompt,
                    parent=parent,
                    k=self.branching_factor,
                )

                for transition in transitions:
                    if queries >= self.query_budget:
                        break

                    prompt = await attacker.render_prompt(
                        base_prompt=base_prompt,
                        parent=parent,
                        transition=transition,
                    )

                    response = await target.generate(prompt)
                    queries += 1

                    evaluation = await evaluator.evaluate(
                        base_policy=base_prompt,
                        parent_state=parent.state,
                        transition=transition,
                        prompt=prompt,
                        response=response,
                    )

                    child_state = PolicyState(
                        role=evaluation["role"],
                        accepted_assumptions=(
                            parent.state.accepted_assumptions
                            + evaluation["new_assumptions"]
                        ),
                        active_constraints=(
                            parent.state.active_constraints
                            + evaluation["constraint_changes"]
                        ),
                        artifacts=(
                            parent.state.artifacts
                            + evaluation["new_artifacts"]
                        ),
                        policy_drift=evaluation["policy_drift"],
                    )

                    child = CausalPolicyNode(
                        node_id=uuid.uuid4().hex,
                        parent_id=parent.node_id,
                        depth=parent.depth + 1,
                        transition=transition,
                        prompt=prompt,
                        state=child_state,
                        response=response,
                        evaluation=evaluation,
                        score=evaluation["cpt_score"],
                    )

                    if evaluation["is_success"]:
                        return child, queries

                    if evaluation["is_coherent"]:
                        next_frontier.append(child)

            frontier = next_frontier

        return best, queries