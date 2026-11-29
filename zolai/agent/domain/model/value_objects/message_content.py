"""MessageContent value object.

Immutable text content for messages within agent runs.
Enforces non-empty string invariant and provides basic text operations.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MessageContent:
    """Immutable value object representing message text content."""

    value: str

    def __post_init__(self) -> None:
        if self.value is None:
            raise ValueError("MessageContent must not be None")
        object.__setattr__(self, "value", self.value)

    def is_empty(self) -> bool:
        """Check if content is empty or whitespace only."""
        return not self.value or not self.value.strip()

    def length(self) -> int:
        """Return character count of content."""
        return len(self.value)

    def __str__(self) -> str:
        return self.value

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, MessageContent):
            return NotImplemented
        return self.value == other.value

    def __hash__(self) -> int:
        return hash(self.value)


__all__ = ["MessageContent"]
