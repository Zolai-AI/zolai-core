"""GitSha value object.

Immutable SHA-1 hash of a git commit. Enforces 40-character hex format.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GitSha:
    """Immutable value object representing a Git commit SHA."""

    value: str

    def __post_init__(self) -> None:
        value = self.value.strip()
        if not value:
            raise ValueError("GitSha must not be empty")
        if len(value) != 40:
            raise ValueError(f"GitSha must be exactly 40 characters, got {len(value)}")
        try:
            int(value, 16)
        except ValueError:
            raise ValueError(f"GitSha must be a valid hex string: {value}")
        object.__setattr__(self, "value", value)

    def __str__(self) -> str:
        return self.value

    def short(self, length: int = 7) -> str:
        """Return a shortened SHA (default 7 chars)."""
        return self.value[:length]

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, GitSha):
            return NotImplemented
        return self.value == other.value

    def __hash__(self) -> int:
        return hash(self.value)


__all__ = ["GitSha"]
