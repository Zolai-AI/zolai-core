"""Domain repository interfaces.

Repositories mediate between the domain and data mapping layers,
providing collection-like access to domain objects.
"""

from .agent_repository import AgentRepository
from .agent_run_repository import AgentRunRepository

__all__ = [
    "AgentRepository",
    "AgentRunRepository",
]
