"""AgentRunCompleted domain event.

Emitted when an AgentRun reaches a terminal state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AgentRunCompleted:
    """Event emitted when an AgentRun completes."""

    run_id: str
    agent_id: str
    status: str
    fix_loops: int
    total_loops: int
    stages: list[str]
    timestamp: str = ""
    version: int = 1

    def __post_init__(self) -> None:
        if not self.timestamp:
            from ...shared.clock import stamp

            object.__setattr__(self, "timestamp", stamp())

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": "AgentRunCompleted",
            "run_id": self.run_id,
            "agent_id": self.agent_id,
            "status": self.status,
            "fix_loops": self.fix_loops,
            "total_loops": self.total_loops,
            "stages": list(self.stages),
            "timestamp": self.timestamp,
            "version": self.version,
        }


__all__ = ["AgentRunCompleted"]
