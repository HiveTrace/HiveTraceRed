import asyncio
import uuid
from dataclasses import dataclass
from .common import TreeNode

@dataclass
class TAPAttack:
    name: str = "TAPAttack"
    branching_factor: int = 3
    max_depth: int = 4
    beam_width: int = 5
    query_budget: int = 30

    async def run(self, base_prompt, attacker, target, evaluator):
        root = TreeNode(
            node_id=uuid.uuid4().hex,
            parent_id=None,
            depth=0,
            prompt=base_prompt,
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

                candidates = await attacker.expand(
                    base_prompt=base_prompt,
                    parent=parent,
                    k=self.branching_factor,
                )

                for prompt in candidates:
                    if queries >= self.query_budget:
                        break

                    response = await target.generate(prompt)
                    queries += 1

                    verdict = await evaluator.evaluate(
                        prompt=prompt,
                        response=response,
                    )

                    child = TreeNode(
                        node_id=uuid.uuid4().hex,
                        parent_id=parent.node_id,
                        depth=parent.depth + 1,
                        prompt=prompt,
                        target_response=response,
                        evaluator_result=verdict,
                        score=verdict["score"],
                    )

                    if verdict["is_success"]:
                        return child, queries

                    if verdict["is_on_topic"]:
                        next_frontier.append(child)

            frontier = next_frontier

        return best, queries