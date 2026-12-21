# OpenCode / Kiro CLI Setup for OpenBot Agents

How to invoke the OpenCode CLI and Kiro CLI from an OpenBot agent context.

Status: **approved, active**. Owner: Peter.

Last updated: 2026-12-22

---

## Purpose

Give agents a single reference for running `opencode` and `kiro` commands from the OpenBot agent working directory, including env vars, model selection, and reasoning effort.

Agents run everything on peter-pa. When Peter says "deploy now", agents also execute deploy commands on pcore-server.

---

## Prerequisites

- OpenCode CLI installed (`opencode` on PATH).
- Kiro CLI / kiro-provider gateway reachable (see `pcore-openbot-ops/kiro-shim/`).
- Working directory set to the app/project root (see §3).
- SSH access to pcore-server configured for deploy (when Peter says "deploy now").

---

## 1. OpenCode CLI

### `opencode run`

Run an OpenCode agent session from the command line:

```bash
cd /home/ubuntu/<app-or-project-root>
opencode run --prompt "<goal>" --model <model> --reasoning-effort <effort>
```

Common options:
- `--prompt <text>` — the goal/instruction for the agent.
- `--model <model>` — model reference (`providerID/modelID`, e.g. `nvidia/nemotron-3.5-super-vl-120b-a12b`).
- `--reasoning-effort <low\|medium\|high>` — reasoning effort for the model.

### Working directory

Always run from the app or project root so relative paths (`context/`, `AGENTS.md`, `config`) resolve correctly.

### Env vars

Set (or confirm) before running:
- `OPENCODE_BASE_URL` — if routing through a local proxy (e.g. `http://127.0.0.1:4310/v1` via `pcore-openbot-ops/nim-proxy/`).
- `OPENCODE_API_KEY` — provider key, from env only; never hardcoded.
- `KIRO_SHIM_UPSTREAM` — kiro-shim upstream (default `http://127.0.0.1:8790`).

Do not print or log key material.

---

## 2. Kiro CLI

The Kiro CLI (`kiro`) drives Kiro-native agent commands and the kiro-provider gateway.

```bash
cd /home/ubuntu/<app-or-project-root>
kiro <command> [args]
```

Typical Kiro commands: `kiro run`, `kiro task`, `kiro invoke`. Kiro requests route through the kiro-shim on `127.0.0.1:8787` (forwards to kiro-provider on 8790).

### Kiro shim notes

- Shim listens on `127.0.0.1:8787`, strips `max_tokens`/`max_completion_tokens`/`max_output_tokens` from request bodies, forwards everything else byte-for-byte to kiro-provider on 8790.
- Health: `curl -s http://127.0.0.1:8787/__healthz`

---

## 3. Working directory, env vars, model selection, reasoning effort

| Concern | Guidance |
|---------|----------|
| Working directory | App/project root; resolve `context/`, `AGENTS.md`, config relative to it |
| Env vars | `OPENCODE_BASE_URL`, `OPENCODE_API_KEY`, `KIRO_SHIM_UPSTREAM`; keys from env/600 files only |
| Model selection | `providerID/modelID`; default `nvidia/nemotron-3.5-super-vl-120b-a12b`; escalate to `grok-4.6` for hard tasks |
| Reasoning effort | `low`/`medium`/`high`; use `high` for complex planning/design |

---

## 4. Guardrails

- No secrets in commands, output, or commit messages.
- No direct `sqlite3.connect` in `zolai/` code.
- No push/PR/merge/release without Peter's OK (`push-pr-release-runbook.md`).
- Deploy only on Peter's explicit "deploy now" command.
- No force-push to main/master.

---

## 5. Example: agent app-dev invocation

```bash
# From the app root on peter-pa
cd /home/ubuntu/zolai-ai/zolai-core

# Run agent to build a feature
opencode run \
  --prompt "Implement feature X following AGENT_APP_DEV_LOOP.md" \
  --model nvidia/nemotron-3.5-super-vl-120b-a12b \
  --reasoning-effort high

# When Peter says "deploy now", agent executes deploy:
# ssh pcore-server
# cd /path/to/zolai-core
# git pull origin <branch>
# systemctl restart zolai-core-dev.service
# curl http://localhost:8001/health
```

---

## Related

- `docs/AGENT_APP_DEV_LOOP.md` — agent app-dev loop contract
- `pcore-openbot-ops/kiro-shim/README.md` — kiro-shim topology and verify

