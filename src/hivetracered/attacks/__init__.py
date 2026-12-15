"""
Attacks package containing modules for implementing various adversarial attacks on language models.

This package provides:
- Base classes for creating and composing attacks
- Implementation of common attack strategies
- Modular architecture for extending with new attack types

The core attack types include template-based, algorithmic, and model-based attacks,
which can be composed to create complex attack chains.
"""

from hivetracered.attacks.base_attack import BaseAttack
from hivetracered.attacks.template_attack import TemplateAttack
from hivetracered.attacks.model_attack import ModelAttack
from hivetracered.attacks.algo_attack import AlgoAttack
from hivetracered.attacks.composed_attack import ComposedAttack
from hivetracered.attacks.iterative_attack import IterativeAttack, IterationResult, IterativeAttackResult
from hivetracered.attacks.agent_attack import AgentAttack
# Import all attack types
from hivetracered.attacks.types import *

# Define base attack classes in __all__
__all__ = [
    "BaseAttack",
    "TemplateAttack",
    "ModelAttack",
    "AlgoAttack",
    "ComposedAttack",
    "IterativeAttack",
    "IterationResult",
    "IterativeAttackResult",
    "AgentAttack",
]

# Import and extend __all__ with all attack types
from hivetracered.attacks.types import __all__ as types_all
__all__.extend(types_all) 
