# AI Workflow Rules

## Guardrails
- Scope work to this repo; read this `context/` set + `AGENTS.md` + README (not the whole tree).
- Never commit secrets; never git-ignore-override to force secrets.
- Work on `main`, commit with Conventional Commits, keep tree clean (0 dirty) before push.
- Push to `origin` (`Zolai-AI/...`) only; do not force-push.
- Run the repo test/verify step before reporting done.

---

## Agent App-Dev Loop — Autonomous App Development

This repo includes the fully autonomous Agent App-Dev Loop (7-phase SDLC):

- **Contract**: `docs/AGENT_APP_DEV_LOOP.md` — 7-phase loop (PLAN → DESIGN → BUILD → TEST → REVIEW → DEPLOY → OPERATE), completion rule, Peter's preferences, evidence format
- **Requirements template**: `templates/app-requirements.md` — gather requirements before any design/build
- **Phase gate checklist**: `templates/app-phase-gate.md` — per-phase gate checklist including DEPLOY gate
- **Daily bug-fix routine**: `docs/daily-bug-fix-routine.md` — max 5 fixes/day, monitored issues only
- **CLI setup**: `docs/opencode-kiro-agent-setup.md` — OpenCode/Kiro CLI invocation from agent context

Agents run this loop autonomously when Peter says "create app like X", "improve", or "fix daily bugs". Deploy executes when Peter says "deploy now".
