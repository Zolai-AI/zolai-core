"""AgentFactory domain factory.

Factory for creating Agent domain objects consistently.
"""

from __future__ import annotations

from typing import Any

from ..model.entities.agent import Agent, AgentStatus
from ..model.value_objects.agent_id import AgentId


class AgentFactory:
    """Factory for creating Agent domain objects."""

    @staticmethod
    def create(
        agent_id: str,
        name: str,
        version: str = "",
        description: str = "",
        role: str = "",
        **kwargs: Any,
    ) -> Agent:
        """Create a new Agent with validated identity."""
        agent_id_obj = AgentId(value=agent_id)
        return Agent(
            agent_id=agent_id_obj.value,
            name=name,
            version=version,
            description=description,
            role=role,
            status=AgentStatus("idle"),
            **kwargs,
        )

    @staticmethod
    def from_manifest(manifest: dict[str, Any]) -> Agent:
        """Create an Agent from a manifest dictionary."""
        return Agent(
            agent_id=manifest.get("agent_id", manifest.get("id", "")),
            name=manifest.get("name", manifest.get("agent_id", manifest.get("id", ""))),
            version=str(manifest.get("version", "")),
            description=str(manifest.get("description", "")),
            role=str(manifest.get("role", "")),
            department=str(manifest.get("department", "")),
            team=str(manifest.get("team", "")),
            trigger=list(manifest.get("trigger", [])),
            rules=list(manifest.get("rules", [])),
            tools=list(manifest.get("tools", [])),
            workflows=dict(manifest.get("workflows", {})),
            input_schema=dict(manifest.get("input_schema", {})),
            output_schema=dict(manifest.get("output_schema", {})),
            config=dict(manifest.get("config", {})),
            status=AgentStatus("idle"),
        )


__all__ = ["AgentFactory"]
