"""AgentRepository interface.

Abstract base for persisting and retrieving Agent domain objects.
"""

from __future__ import annotations

from typing import Any, Optional

from ..model.entities.agent import Agent


class AgentRepository:
    """Abstract repository for Agent domain objects."""

    def save(self, agent: Agent) -> None:
        """Persist an Agent."""
        raise NotImplementedError

    def find_by_id(self, agent_id: str) -> Optional[Agent]:
        """Retrieve an Agent by its ID."""
        raise NotImplementedError

    def find_all(self) -> list[Agent]:
        """Retrieve all Agents."""
        raise NotImplementedError

    def delete(self, agent_id: str) -> bool:
        """Delete an Agent by ID. Returns True if deleted."""
        raise NotImplementedError

    def exists(self, agent_id: str) -> bool:
        """Check if an Agent exists."""
        raise NotImplementedError

    def count(self) -> int:
        """Count total Agents."""
        raise NotImplementedError


__all__ = ["AgentRepository"]
