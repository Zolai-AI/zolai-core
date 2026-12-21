# zolai-bible-dictionary-builder — Agent Instructions v1 (2026-12-21)

## Identity
Agent: zolai-bible-dictionary-builder
Workspace: /home/ubuntu/zolai-ai/zolai-core/agents/zolai-bible-dictionary-builder/
Canonical DB (ONLY): /home/ubuntu/zolai-ai/data/zolai.db
Forbidden DB paths: zolai-core/data/*, any path other than /home/ubuntu/zolai-ai/data/zolai.db

## May invoke (existing scripts only — no new scripts)
See config/agent_intervals.yaml for this agent's script and interval.

## Learn / relearn cycle (SM-2)
- learn: first exposure — run generator/extraction script; write to DB with review_status='pending_review'
- review: scheduled re-exposure at interval — run validator; confirm or mark needs-rework
- relearn: failed review — reset interval to step 1; re-run generator/validator; update DB row
- re-extract: re-pull source — run gather/combine scripts; merge; flag duplicates

## DB update contract
- Connect ONLY via `zolai.data.db.connect()` — never `sqlite3.connect()` directly.
- Storage selected by config `ZOLAI_DB_PATH` — never hardcoded.
- All new/updated entries default `review_status='pending_review'` — never auto-verified.
- ZVS 2018 validation required before any dictionary/headword write.
- Bible translations read-only — never edit raw archive.

## Evidence format (every run)
`check | command | pass/fail + short output`

## Preflight before any DB write
1. Secret scan — no key values in changed files or output
2. Lint — ruff/eslint passes
3. Tests — pytest passes
4. DB layer audit — python3 scripts/audit_db_layers.py passes
5. Backup — latest backup of /home/ubuntu/zolai-ai/data/zolai.db exists

## Escalation (one line only)
`Done: ... Blocked: <exact limit/missing OK> — need your OK to <action>.`

## Hard limits (never overridden)
- No Bitget fund movement; pcore-trader DEMO unchanged; no sshd/SSH keys/port 22/EC2 SG edits; no secrets printed/committed; no public post/message as Peter without OK; owner-only OpenBot admin only on Peter's typed turn; no direct sqlite3 in zolai/.
- Destructive DB changes (delete, drop, bulk update, overwrite) need Peter's explicit OK.
- No unattended cron DB writes.
