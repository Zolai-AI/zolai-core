# Agent DB Rollback Procedure

Use this procedure when a DB write produces incorrect, corrupt, or unauthorized
changes to the canonical database
(`/home/ubuntu/zolai-ai/data/zolai.db`, resolved via `ZOLAI_DB_PATH`, never
hardcoded). All restores go through `zolai.data.db.backup_file()` /
`restore_file()` — never raw driver file manipulation outside the layer.

---

## 1. Locate the latest backup

Backups live in `zolai-core/data/../backups`, i.e.
`/home/ubuntu/zolai-ai/zolai-core/backups/`.

```bash
cd /home/ubuntu/zolai-ai/zolai-core
ls -1t backups/*.db backups/*.bak 2>/dev/null | head -5
```

Pick the most recent dated backup (`zolai.db.bak-<YYYYMMDD>-<HHMM>.db` or
`<file>.YYYYMMDD.bak`). If no backup exists, stop — do not guess; escalate to
the security-auditor / ops-monitor.

## 2. Restore from backup (sqlite file-level restore)

```bash
cd /home/ubuntu/zolai-ai/zolai-core
python3 - <<'PY'
from zolai.data.db import restore_file
restore_file(
    src_backup="/home/ubuntu/zolai-ai/zolai-core/backups/<latest>.db",
    dst="/home/ubuntu/zolai-ai/data/zolai.db",
)
print("restored")
PY
```

- Human-in-the-loop approval is required before restoring (destructive operation).
- Record evidence: backup used, target DB, timestamp (ISO-8601 UTC), row counts
  before/after (hashes only, no secrets).
- PostgreSQL deployments: restore via `pg_dump`/`pg_restore` outside the app,
  same approval rule.

## 3. Revert code via git

If the bad write was caused by a code change, revert the offending commit(s) on
`main` with a conventional-commit revert (`feat:`, `fix:`, `docs:`, …).
Conventional commits only to `main`. Do not force-push.

```bash
git revert <bad-commit-sha>
```

## 4. Mark affected entries for re-review

After restore, flag every affected row so it re-enters the review pipeline:

```sql
UPDATE <affected_table>
SET review_status = 'pending_review'
WHERE <rows touched by the bad write>;
```

Run through `zolai.data.db.connect()` (parameterized `?`/`:name` bindings).
New / POS entries default `review_status='pending_review'`; promotion to
`reviewed` needs reviewer / `linguistic-specialist` sign-off.

## 5. Verify integrity

```bash
cd /home/ubuntu/zolai-ai/zolai-core
python3 scripts/audit_db_layers.py          # exit 0: no direct sqlite3 in zolai/
python -m pytest tests/ -q                   # exit 0
python3 - <<'PY'
from zolai.data.db import connect
con = connect()
# spot-check: pending_review rows present, no unexpected review_status values
print(list(con.execute(
    "SELECT review_status, COUNT(*) FROM <affected_table> GROUP BY review_status"
)))
con.close()
PY
```

- `audit_db_layers.py` must exit `0`.
- Tests must exit `0`.
- Canonical DB path confirmed as `/home/ubuntu/zolai-ai/data/zolai.db` (not
  `zolai-core/data/zolai.db`).
- `review_status='pending_review'` set on all affected entries.

## 6. Rollback evidence template

| # | step | command | pass/fail | output (counts/hashes only) | approver | timestamp (ISO-8601 UTC) |
|---|------|---------|-----------|-----------------------------|----------|--------------------------|
| 1 | locate backup | `ls -1t backups/` | PASS | latest = zolai.db.bak-… | human | 2026-12-21T…+00:00 |
| 2 | restore | `restore_file(...)` | PASS | rows restored = N | human | 2026-12-21T…+00:00 |
| 3 | git revert | `git revert <sha>` | PASS | revert commit created | human | 2026-12-21T…+00:00 |
| 4 | mark pending_review | `UPDATE … review_status='pending_review'` | PASS | N rows marked | human | 2026-12-21T…+00:00 |
| 5 | verify integrity | audit + pytest + spot-check | PASS | exit 0 | human | 2026-12-21T…+00:00 |

If any step fails, stop and escalate. Never perform unattended DB writes.
