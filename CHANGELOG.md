# Changelog

All notable changes to **zolai-core** are documented here. This project adheres to

## [Unreleased] 2026-12-21 — Zolai Agent Learning Loop

### Added
- `docs/ZOLAI_AGENT_LEARNING_LOOP.md` — agent→script→tool→data→interval→DB-update contract for all 36 Zolai agents
- `config/agent_intervals.yaml` — SM-2 review cadence per agent (interval in days, script mapping)
- `docs/AGENT_DB_UPDATE_PREFLIGHT.md` — preflight gate (secret scan, lint, tests, DB layer audit, backup) before any DB write
- `docs/AGENT_DB_ROLLBACK.md` — DB rollback procedure for agent-initiated writes
- `agents/*/INSTRUCTIONS.md` (36 files) — per-agent paste-in instructions: invoke existing scripts only, update `/home/ubuntu/zolai-ai/data/zolai.db` via `zolai.data.db.connect()`, no direct `sqlite3`, `review_status='pending_review'` default, ZVS 2018 validation

### Contract
- Canonical DB: `/home/ubuntu/zolai-ai/data/zolai.db` only — never `zolai-core/data/` or any other path
- Storage by config `ZOLAI_DB_PATH`, never hardcoded
- No unattended cron DB writes; destructive changes need Peter's explicit OK
- Conventional commits only to `main`; no push/PR/merge/release without Peter's OK via push-pr-release-runbook.md
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.0.1] - 2026-12-21
- Agent learning loop contract: `docs/ZOLAI_AGENT_LEARNING_LOOP.md`,
  `config/agent_intervals.yaml`, `docs/AGENT_DB_UPDATE_PREFLIGHT.md`,
  `docs/AGENT_DB_ROLLBACK.md`.
- Agent paste-in instructions: `agents/*/INSTRUCTIONS.md` (36 agents) with
  `zolai.data.db.connect()` DB update contract, ZVS 2018 validation before
  writes, `review_status='pending_review'` default for new/POS entries, no
  direct `sqlite3`, canonical DB `/home/ubuntu/zolai-ai/data/zolai.db`.

## [2.0.0] - 2026-09-04
- Initial public snapshot of the **zolai-core** component (part of the Zolai-AI org release 2.0.0).
- Ships AGENTS.md authoring rules + the seven-file context set in `context/`.
