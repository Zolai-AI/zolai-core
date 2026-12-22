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

---

## 7-Phase SDLC — Full Agent Tool Access

All SDLC agents have **full tool access** (not readonly):

| Phase | Agents | Tools |
|-------|--------|-------|
| PLAN | ai-trigger, product-owner, architect | read, write, bash, web_search, web_fetch, subagent |
| DESIGN | architect, tech-lead | read, write, bash, web_search, web_fetch, subagent |
| BUILD | coding-agent, engineer | read, write, bash, web_search, web_fetch, subagent |
| TEST | qa-agent, auto-retry | read, write, bash, web_search, web_fetch, subagent |
| REVIEW | review-agent | read, write, bash, web_search, web_fetch, subagent |
| DEPLOY | release-agent, release-manager | read, write, bash, web_search, web_fetch, subagent |
| OPERATE | sre-agent, sre-agent-2, on-call-engineer | read, write, bash, web_search, web_fetch, subagent |

No agent is limited to readonly. All 14 SDLC agents can read, write, execute, search, and fetch autonomously.

Orchestration loop: PLAN → DESIGN → BUILD → TEST → REVIEW → DEPLOY → OPERATE (strict order).
Each phase gate must pass before the next phase starts.

---

## NVIDIA Provider Proxy — Multi-Key Setup

Zolai AI uses the shared NVIDIA NIM proxy:

- **Listen**: `127.0.0.1:4310` → `https://integrate.api.nvidia.com`
- **Keys file**: `/var/lib/openbot/.config/secrets/nvidia-keys.txt` (hot-reloaded every 15s)
- **Service**: `openbot-nim-proxy.service` (User=openbot)
- **Multi-key rotation**: round-robin, 429 cooldown 45s, 401/403 cooldown 5min, 5xx patient retry
- **OpenCode config**: `providers.nvidia.settings.baseURL = http://127.0.0.1:4310/v1`
- **Default model**: `nvidia/nemotron-3.5-super-vl-120b-a12b`
