"""Domain specification layer.

Contains specification objects that encapsulate business rules
and can be composed for complex queries and validations.
"""

from .agent_spec import AgentSpec, AgentStatusSpec

__all__ = [
    "AgentSpec",
    "AgentStatusSpec",
]
