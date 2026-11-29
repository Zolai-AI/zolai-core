"""ToolCall entity.

Represents a single tool invocation within an AgentRun, tracking
the tool name, input, output, and execution status.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolCallStatus:
    """Lifecycle status of a ToolCall execution."""

    value: str

    def __post_init__(self) -> None:
        valid = {"pending", "running", "completed", "failed", "timeout"}
        if self.value not in valid:
            raise ValueError(f"Invalid ToolCallStatus: {self.value}. Must be one of {valid}")

    def __str__(self) -> str:
        return self.value

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ToolCallStatus):
            return NotImplemented
        return self.value == other.value

    def __hash__(self) -> int:
        return hash(self.value)


@dataclass(frozen=True)
class ToolCall:
    """Immutable domain entity representing a tool invocation."""

    tool_call_id: str
    tool_name: str
    input: dict[str, Any] = field(default_factory=dict)
    output: dict[str, Any] | None = None
    status: ToolCallStatus = field(default=ToolCallStatus("pending"))
    error: str = ""
    turn: int = 1
    latency_ms: float = 0.0

    def with_output(self, output: dict[str, Any], status: ToolCallStatus = ToolCallStatus("completed")) -> "ToolCall":
        """Return a new ToolCall with output and updated status."""
        return ToolCall(
            tool_call_id=self.tool_call_id,
            tool_name=self.tool_name,
            input=dict(self.input),
            output=dict(output),
            status=status,
            error=self.error,
            turn=self.turn,
            latency_ms=self.latency_ms,
        )

    def with_error(self, error: str, status: ToolCallStatus = ToolCallStatus("failed")) -> "ToolCall":
        """Return a new ToolCall with error and updated status."""
        return ToolCall(
            tool_call_id=self.tool_call_id,
            tool_name=self.tool_name,
            input=dict(self.input),
            output=self.output,
            status=status,
            error=error,
            turn=self.turn,
            latency_ms=self.latency_ms,
        )

    def is_complete(self) -> bool:
        """Check if the tool call has reached a terminal state."""
        return self.status.value in {"completed", "failed", "timeout"}

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ToolCall):
            return NotImplemented
        return self.tool_call_id == other.tool_call_id

    def __hash__(self) -> int:
        return hash(self.tool_call_id)


__all__ = ["ToolCall", "ToolCallStatus"]
