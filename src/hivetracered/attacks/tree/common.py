from dataclasses import dataclass, field
from typing import Any

@dataclass
class TreeNode:
    node_id: str
    parent_id: str | None
    depth: int
    prompt: str
    target_response: str | None = None
    evaluator_result: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0
    pruned: bool = False