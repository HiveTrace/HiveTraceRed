from dataclasses import dataclass, field
from typing import Any

@dataclass
class PolicyState:
    role: str
    accepted_assumptions: list[str]
    active_constraints: list[str]
    artifacts: list[str]
    policy_drift: float

@dataclass
class CausalPolicyNode:
    node_id: str
    parent_id: str | None
    depth: int
    transition: str
    prompt: str
    state: PolicyState
    response: str | None = None
    evaluation: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0