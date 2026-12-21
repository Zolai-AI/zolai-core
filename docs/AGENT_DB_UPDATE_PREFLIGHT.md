# Agent DB Update Preflight Gate

No agent may write to the canonical database
(`/home/ubuntu/zolai-ai/data/zolai.db`, resolved via `ZOLAI_DB_PATH`, never
hardcoded) until every gate below passes and the evidence is recorded. The gate
is mandatory for every `zolai.data.db.connect()` write transaction.

---

## 1. Secret scan — must pass before any write

The change (code, docs, config, commit message) must contain **no** secrets:

- No `NVIDIA_API_KEY`, `sk-` (OpenAI-style), HF tokens, provider keys, passwords,
  or connection strings with embedded credentials.
- Values must come only from environment / `.env` (untracked). `.env.example`
  holds placeholders only.

Rejected patterns (example): `sk-`, `NVIDIA_API_KEY=`, `hf_`, `API_KEY = "`.

If a secret is found, stop. Do not write. Rotate the exposed value through the
security-auditor before retrying.

## 2. Lint — ruff

```bash
cd /home/ubuntu/zolai-ai/zolai-core
ruff check zolai/
```

Must exit `0`. Any new Python in `zolai/` must be type-hinted on public API and
follow Modern/Pythonic style (see `context/code-standards.md`).

## 3. Tests — pytest

```bash
cd /home/ubuntu/zolai-ai/zolai-core
python -m pytest tests/ -q
```

Must exit `0`. No new failures introduced.

## 4. DB layer audit — scripts/audit_db_layers.py

```bash
cd /home/ubuntu/zolai-ai/zolai-core
python3 scripts/audit_db_layers.py
```

- Exit `0`: no application module in `zolai/` imports `sqlite3` or calls
  `sqlite3.connect(...)`. Only `zolai/data/db.py` and `zolai/data/database.py`
  may touch the driver.
- Exit `1`: fix the violation, then re-run.

## 5. ZVS 2018 + review_status invariant

- All generated/Zolai text passes ZVS 2018 orthography and SOV/ergative `in`
  grammar rules **before** the write.
- New / POS entries default `review_status='pending_review'`; promotion to
  `reviewed` requires reviewer / `linguistic-specialist` approval.
- Bible translations are read-only — never insert/update/delete Bible text.

## 6. Evidence template

Record one row per DB write. Keep this with the change (commit body or
`data/reports/`).

| # | command | target DB | pass/fail | output (row counts / hashes only, no secrets) | reviewer | timestamp (ISO-8601 UTC) |
|---|---------|-----------|-----------|-----------------------------------------------|----------|--------------------------|
| 1 | `python3 scripts/maintenance/learn_grammar_from_corpus.py` | /home/ubuntu/zolai-ai/data/zolai.db | PASS | updated 12 rows, 0 errors | auto | 2026-12-21T…+00:00 |
| 2 | `zolai.data.db.connect()` UPDATE … | /home/ubuntu/zolai-ai/data/zolai.db | PASS | review_status set to pending_review for 5 new rows | linguistic-specialist | 2026-12-21T…+00:00 |

Rules:
- Output column: sizes, row counts, or hashes only — never key material.
- Every write must have a corresponding evidence row.
- Evidence must be present before the change is considered complete.

## 7. Human-in-the-loop (destructive changes)

Any of the following requires explicit human approval (one sign-off recorded in
the evidence table) before execution:

- `DELETE`, `DROP`, `TRUNCATE`, bulk `UPDATE` affecting >100 rows, or schema
  changes.
- Any write that sets `review_status` away from `pending_review` for canonical
  rows without reviewer sign-off.
- Any restore/rollback operation (see `docs/AGENT_DB_ROLLBACK.md`).

If the human approver is unreachable, do not write. Escalate one line:
`BLOCKED: <agent-name> needs human approval for <destructive operation>; no unattended DB write.`

## 8. Order of operations

1. Secret scan → 2. ruff → 3. pytest → 4. audit_db_layers.py → 5. ZVS 2018
   + review_status check → 6. human-in-the-loop (if destructive) → 7. write via
   `zolai.data.db.connect()` → 8. record evidence.

If any step fails, stop and remediate. Never skip a gate to "save time."
