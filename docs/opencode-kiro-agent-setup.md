# OpenCode / Kiro CLI Setup for OpenBot Agents

How to invoke the OpenCode CLI and Kiro CLI from an OpenBot agent context.

Status: **approved, active**. Owner: Peter (orchestra support).

Last updated: 2026-12-21

---

## Purpose

Give agents a single reference for running `opencode` and `kiro` commands from the OpenBot agent working directory, including env vars, model selection, and reasoning effort.

Everything runs on peter-pa. Agents do not connect to pcore-server.

---

## Prerequisites

- OpenCode CLI installed (`opencode` on PATH).
- Kiro CLI / kiro-provider gateway reachable (see `pcore-openbot-ops/kiro-shim/`).
- Working directory set to the app/project root (see §3).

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

Always run from the app or project root so relative paths (`context/`, `AGENTS.md`, `config`) resolve correctly. Do not run from `/` or `$HOME` unless the task targets system config.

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

Typical Kiro commands (context-dependent): `kiro run`, `kiro task`, `kiro invoke`. Use the working directory and env vars from §1/§3. Kiro requests route through the kiro-shim on `127.0.0.1:8787` (forwards to kiro-provider on 8790).

### Kiro shim notes

- Shim listens on `127.0.0.1:8787`, strips `max_tokens`/`max_completion_tokens`/`max_output_tokens` from request bodies, forwards everything else byte-for-byte to kiro-provider on 8790.
- Health: `curl -s http://127.0.0.1:8787/__healthz`
- The shim is stateless and requires kiro-provider (`kiro-provider.service`, port 8790); if absent it returns 502.
- Rollback: stop kiro-shim, restore kiro-provider to 8787, restart it.

---

## 3. Working directory, env vars, model selection, reasoning effort

| Concern | Guidance |
|---------|----------|
| Working directory | App/project root; resolve `context/`, `AGENTS.md`, config relative to it |
| Env vars | `OPENCODE_BASE_URL`, `OPENCODE_API_KEY`, `KIRO_SHIM_UPSTREAM`; keys from env/600 files only |
| Model selection | `providerID/modelID`; default strong agent `nvidia/nemotron-3.5-super-vl-120b-a12b` (standard, not Fast); escalate to `grok-4.6` (standard, effort high) for hard/long-horizon tasks |
| Reasoning effort | `low`/`medium`/`high`; use `high` for complex planning/design; keep `low`/`medium` for routine builds |

---

## 4. Safety

- No secrets in commands, output, or commit messages.
- No direct `sqlite3.connect` in `zolai/` code.
- No push/PR/merge/release without Peter's OK (`push-pr-release-runbook.md`).
- No deploy to pcore-server by agents.
- No unattended SSH, port 22, EC2 security group, or sshd changes.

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

# Or via Kiro for multi-repo coordination
kiro run --task "coordinate app build across zolai-core and pcore-openbot-ops"
```

---

## Related

- `docs/AGENT_APP_DEV_LOOP.md` — agent app-dev loop contract
- `pcore-openbot-ops/kiro-shim/README.md` — kiro-shim topology and verify

