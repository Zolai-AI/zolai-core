"""AgentId value object.

Immutable identifier for an Agent. Enforces non-empty string invariant.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentId:
    """Immutable value object representing an Agent identifier."""

    value: str

    def __post_init__(self) -> None:
        if not self.value or not self.value.strip():
            raise ValueError("AgentId must not be empty")
        object.__setattr__(self, "value", self.value.strip())

    def __str__(self) -> str:
        return self.value

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, AgentId):
            return NotImplemented
        return self.value == other.value

    def __hash__(self) -> int:
        return hash(self.value)


__all__ = ["AgentId"]
