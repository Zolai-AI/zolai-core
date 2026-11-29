"""ToolCallExecuted domain event.

Emitted when a ToolCall completes execution.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolCallExecuted:
    """Event emitted when a ToolCall completes execution."""

    tool_call_id: str
    tool_name: str
    status: str
    turn: int
    timestamp: str = ""
    version: int = 1

    def __post_init__(self) -> None:
        if not self.timestamp:
            from ...shared.clock import stamp

            object.__setattr__(self, "timestamp", stamp())

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": "ToolCallExecuted",
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "status": self.status,
            "turn": self.turn,
            "timestamp": self.timestamp,
            "version": self.version,
        }


__all__ = ["ToolCallExecuted"]
