"""AgentSpec domain specification.

Encapsulates specification objects for validating and querying Agent entities.
Implements the Specification pattern for composable business rules.
"""

from __future__ import annotations

from ..entities.agent import Agent, AgentStatus


class AgentSpec:
    """Specification for validating Agent entities."""

    @staticmethod
    def is_runnable(agent: Agent) -> bool:
        """Check if agent is in a runnable state."""
        return agent.status.value == "idle"

    @staticmethod
    def has_tools(agent: Agent) -> bool:
        """Check if agent has any tools declared."""
        return len(agent.tools) > 0

    @staticmethod
    def has_name(agent: Agent, name: str) -> bool:
        """Check if agent has the given name."""
        return agent.name.lower() == name.lower()

    @staticmethod
    def satisfies_all(agent: Agent, specs: list["AgentSpec"]) -> bool:
        """Check if agent satisfies all specifications."""
        return all(spec(agent) for spec in specs)

    def __call__(self, agent: Agent) -> bool:
        """Base call method - subclasses should override."""
        return True


class AgentStatusSpec(AgentSpec):
    """Specification for checking agent status."""

    def __init__(self, status: AgentStatus) -> None:
        self._status = status

    def __call__(self, agent: Agent) -> bool:
        return agent.status == self._status


__all__ = ["AgentSpec", "AgentStatusSpec"]
