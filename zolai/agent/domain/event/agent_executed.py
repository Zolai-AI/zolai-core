"""AgentExecuted domain event.

Emitted when an Agent completes execution successfully.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AgentExecuted:
    """Event emitted when an Agent completes execution successfully."""

    agent_id: str
    agent_name: str
    outcome: str
    turns: int
    latency_ms: float
    timestamp: str = ""
    version: int = 1

    def __post_init__(self) -> None:
        if not self.timestamp:
            from ...shared.clock import stamp

            object.__setattr__(self, "timestamp", stamp())

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": "AgentExecuted",
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "outcome": self.outcome,
            "turns": self.turns,
            "latency_ms": self.latency_ms,
            "timestamp": self.timestamp,
            "version": self.version,
        }


__all__ = ["AgentExecuted"]
