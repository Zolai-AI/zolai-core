"""AgentRunRepository interface.

Abstract base for persisting and retrieving AgentRun domain objects.
"""

from __future__ import annotations

from typing import Any, Optional

from ..model.entities.agent_run import AgentRun


class AgentRunRepository:
    """Abstract repository for AgentRun domain objects."""

    def save(self, run: AgentRun) -> None:
        """Persist an AgentRun."""
        raise NotImplementedError

    def find_by_id(self, run_id: str) -> Optional[AgentRun]:
        """Retrieve an AgentRun by its ID."""
        raise NotImplementedError

    def find_by_agent(self, agent_id: str) -> list[AgentRun]:
        """Retrieve all AgentRuns for a given Agent."""
        raise NotImplementedError

    def find_by_status(self, status: str) -> list[AgentRun]:
        """Retrieve all AgentRuns with a given status."""
        raise NotImplementedError

    def delete(self, run_id: str) -> bool:
        """Delete an AgentRun by ID. Returns True if deleted."""
        raise NotImplementedError

    def count(self) -> int:
        """Count total AgentRuns."""
        raise NotImplementedError


__all__ = ["AgentRunRepository"]
