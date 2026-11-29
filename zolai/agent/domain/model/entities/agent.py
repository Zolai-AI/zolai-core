"""Agent entity.

Represents an autonomous agent with identity, capabilities, and lifecycle state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AgentStatus:
    """Lifecycle status of an Agent."""

    value: str

    def __post_init__(self) -> None:
        valid = {"idle", "running", "completed", "failed", "paused", "stopped"}
        if self.value not in valid:
            raise ValueError(f"Invalid AgentStatus: {self.value}. Must be one of {valid}")

    def __str__(self) -> str:
        return self.value

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, AgentStatus):
            return NotImplemented
        return self.value == other.value

    def __hash__(self) -> int:
        return hash(self.value)


@dataclass(frozen=True)
class Agent:
    """Immutable domain entity representing an autonomous agent."""

    agent_id: str
    name: str
    version: str = ""
    description: str = ""
    role: str = ""
    department: str = ""
    team: str = ""
    trigger: list[str] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    workflows: dict[str, list[Any]] = field(default_factory=dict)
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)
    status: AgentStatus = field(default=AgentStatus("idle"))
    created_at: str = ""

    def with_status(self, status: AgentStatus) -> "Agent":
        """Return a new Agent with updated status."""
        return Agent(
            agent_id=self.agent_id,
            name=self.name,
            version=self.version,
            description=self.description,
            role=self.role,
            department=self.department,
            team=self.team,
            trigger=list(self.trigger),
            rules=list(self.rules),
            tools=list(self.tools),
            workflows=dict(self.workflows),
            input_schema=dict(self.input_schema),
            output_schema=dict(self.output_schema),
            config=dict(self.config),
            status=status,
            created_at=self.created_at,
        )

    def is_runnable(self) -> bool:
        """Check if the agent is in a runnable state."""
        return self.status.value == "idle"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Agent):
            return NotImplemented
        return self.agent_id == other.agent_id

    def __hash__(self) -> int:
        return hash(self.agent_id)


__all__ = ["Agent", "AgentStatus"]
