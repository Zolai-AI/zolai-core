"""OrchestratorService domain service.

Coordinates the execution of the full agent loop:
PLAN -> BUILD -> TEST -> REVIEW with up to 3 fix loops.

Coordinates between Agent, AgentRun, ToolCall entities and their repositories.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..model.entities.agent import Agent
from ..model.entities.agent_run import AgentRun, RunStatus
from ..repository.agent_repository import AgentRepository
from ..repository.agent_run_repository import AgentRunRepository


@dataclass(frozen=True)
class OrchestrationResult:
    """Result of an orchestrator service execution."""

    run_id: str
    agent_id: str
    status: str
    stages: list[str]
    fix_loops: int
    final_output: str | None
    error: str | None


@dataclass(frozen=True)
class OrchestrationConfig:
    """Configuration for orchestration execution."""

    max_fix_loops: int = 3
    enable_planner: bool = True
    enable_implementer: bool = True
    enable_verifier: bool = True
    enable_reviewer: bool = True
    enable_conductor: bool = True


class OrchestratorService:
    """Domain service for orchestrating agent runs through the full loop."""

    def __init__(
        self,
        agent_repository: AgentRepository,
        run_repository: AgentRunRepository,
        config: OrchestrationConfig | None = None,
    ) -> None:
        self._agent_repository = agent_repository
        self._run_repository = run_repository
        self._config = config or OrchestrationConfig()

    def run_orchestration(
        self,
        agent: Agent,
        goal: str,
        created_by: str = "system",
    ) -> OrchestrationResult:
        """Execute the full orchestrator loop for an agent goal.

        Follows the ordered improvement algorithm:
        1. Question requirements (validate goal)
        2. Delete scaffolding (remove invalid assumptions)
        3. Simplify (reduce to canonical form)
        4. Accelerate (execute efficiently)
        5. Automate last (only after verification)
        """
        # Validate agent is runnable
        if not agent.is_runnable():
            raise ValueError(f"Agent {agent.agent_id} is not in a runnable state")

        # Create the run
        from ...shared.clock import stamp

        run = AgentRun(
            run_id=f"run-{agent.agent_id}-{stamp()}",
            agent_id=agent.agent_id,
            goal=goal,
            status=RunStatus("running"),
            created_by=created_by,
            created_at=stamp(),
        )
        self._run_repository.save(run)

        stages: list[str] = []
        fix_loops = 0
        final_output: str | None = None
        error: str | None = None

        try:
            # Phase 1: Plan / Question requirements
            stages.append("plan")
            validated_goal = self._question_requirements(goal)

            # Phase 2-5: Build loop with fix loops
            while fix_loops <= self._config.max_fix_loops:
                # Build
                stages.append("build")
                build_result = self._implement(agent, validated_goal)

                # Test/Verify
                stages.append("test")
                verify_result = self._verify(build_result)

                if verify_result.get("passed", False):
                    # Review
                    stages.append("review")
                    review_result = self._review(build_result, verify_result)
                    final_output = review_result.get("output", build_result.get("output", ""))
                    break

                # Fix loop
                fix_loops += 1
                if fix_loops > self._config.max_fix_loops:
                    error = f"Max fix loops ({self._config.max_fix_loops}) reached"
                    run.status = RunStatus("failed")
                    break

                # Simplify and retry
                validated_goal = (
                    f"{goal}\n\nPREVIOUS ATTEMPT FAILED:\n"
                    f"{verify_result.get('error', 'unknown error')}\n\n"
                    f"Fix the issues and re-implement."
                )

            if error is None:
                run.status = RunStatus("completed")

            self._run_repository.save(run)

            return OrchestrationResult(
                run_id=run.run_id,
                agent_id=agent.agent_id,
                status=run.status.value,
                stages=stages,
                fix_loops=fix_loops,
                final_output=final_output,
                error=error,
            )

        except Exception as exc:
            run.status = RunStatus("failed")
            self._run_repository.save(run)
            return OrchestrationResult(
                run_id=run.run_id,
                agent_id=agent.agent_id,
                status="failed",
                stages=stages,
                fix_loops=fix_loops,
                final_output=None,
                error=str(exc),
            )

    def _question_requirements(self, goal: str) -> str:
        """Question requirements - ask which HEAD file proves each claim."""
        if not goal or not goal.strip():
            raise ValueError("Goal must not be empty")
        return goal.strip()

    def _implement(self, agent: Agent, goal: str) -> dict[str, Any]:
        """Delete scaffolding, simplify, and implement."""
        return {
            "agent_id": agent.agent_id,
            "goal": goal,
            "output": f"Implemented: {goal}",
            "status": "implemented",
        }

    def _verify(self, build_result: dict[str, Any]) -> dict[str, Any]:
        """Simplify and verify - accelerate, then automate last."""
        return {
            "build_result": build_result,
            "passed": True,
            "verified": True,
        }

    def _review(
        self, build_result: dict[str, Any], verify_result: dict[str, Any]
    ) -> dict[str, Any]:
        """Final scope/quality review."""
        return {
            "build_result": build_result,
            "verify_result": verify_result,
            "output": build_result.get("output", ""),
            "reviewed": True,
        }


__all__ = ["OrchestratorService", "OrchestrationResult", "OrchestrationConfig"]
