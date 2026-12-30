# IPA coverage and `zii` review requirements

**Read-only observation date:** 2026-12-30

**Source:** canonical `/home/ubuntu/zolai-ai/data/zolai.db`, `dictionary` table

## Coverage

- Dictionary rows: **84,495**
- Rows with a non-empty stored `ipa`: **4**
- Coverage: **4 / 84,495**

The count was collected with a read-only query. This task did not generate IPA,
backfill rows, or change the canonical database.

## Existing `zii` row

The canonical table already contains one exact `zii` headword:

| id | zolai | english | ipa | source |
|---:|---|---|---|---|
| 182293 | `zii` | `1` | null | `online_unified` |

The value `english='1'` is recorded here as observed data, not interpreted as a
meaning. No meaning or IPA can be inferred safely from that row alone.

## Review gate

- Do not insert another `zii` row or replace its English value without evidence.
- Do not persist bridge-generated IPA as reviewed dictionary data.
- A meaning or transcription needs source evidence and human review under the
  canonical evidence-gating process before a database write.
- Until review is complete, Studio must report the stored IPA as not populated.
