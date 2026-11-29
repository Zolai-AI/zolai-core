"""AgentRun entity.

Represents a single execution of an Agent, tracking its lifecycle,
tool calls, evidence, and results.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RunStatus:
    """Lifecycle status of an AgentRun execution."""

    value: str

    def __post_init__(self) -> None:
        valid = {"pending", "running", "completed", "failed", "paused", "stopped"}
        if self.value not in valid:
            raise ValueError(f"Invalid RunStatus: {self.value}. Must be one of {valid}")

    def __str__(self) -> str:
        return self.value

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, RunStatus):
            return NotImplemented
        return self.value == other.value

    def __hash__(self) -> int:
        return hash(self.value)


@dataclass(frozen=True)
class AgentRun:
    """Immutable domain entity representing an Agent execution."""

    run_id: str
    agent_id: str
    goal: str
    status: RunStatus
    phases: dict[str, Any] = field(default_factory=dict)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    answer: str = ""
    provider: str = ""
    model: str = ""
    turns: int = 0
    latency_ms: float = 0.0
    outcome: str = ""
    error: str = ""
    mode: str = "rule"
    created_by: str = "system"
    created_at: str = ""
    finished_at: str = ""

    def with_status(self, status: RunStatus) -> "AgentRun":
        """Return a new AgentRun with updated status."""
        return AgentRun(
            run_id=self.run_id,
            agent_id=self.agent_id,
            goal=self.goal,
            status=status,
            phases=dict(self.phases),
            tool_calls=list(self.tool_calls),
            evidence=list(self.evidence),
            answer=self.answer,
            provider=self.provider,
            model=self.model,
            turns=self.turns,
            latency_ms=self.latency_ms,
            outcome=self.outcome,
            error=self.error,
            mode=self.mode,
            created_by=self.created_by,
            created_at=self.created_at,
            finished_at=self.finished_at,
        )

    def is_complete(self) -> bool:
        """Check if the run has reached a terminal state."""
        return self.status.value in {"completed", "failed", "stopped"}

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, AgentRun):
            return NotImplemented
        return self.run_id == other.run_id

    def __hash__(self) -> int:
        return hash(self.run_id)


__all__ = ["AgentRun", "RunStatus"]
