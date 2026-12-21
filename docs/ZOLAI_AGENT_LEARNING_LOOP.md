# Zolai Agent → Script → Tool → Data → Interval → DB-Update Contract

This document is the single source of truth for how Zolai agents drive SM-2
learn/relearn cycles and persist results to the canonical database. Every agent
that touches data must follow this contract end-to-end.

Status: approved. Owner: orchestra. Applies to all `agents/*/` in zolai-core.

---

## 1. Canonical data store (never hardcode a path)

- Canonical DB: **`/home/ubuntu/zolai-ai/data/zolai.db`**
- The path is resolved **only** through configuration: `ZOLAI_DB_PATH`, falling
  back to `<zolai-core-parent>/data/zolai.db` (i.e.
  `/home/ubuntu/zolai-ai/data/zolai.db`) via `zolai.config`.
- **Never** treat `zolai-core/data/zolai.db` as the canonical store. That file
  is a local scratch copy, not the system of record.
- Agents obtain connections exclusively via **`zolai.data.db.connect()`** (no
  argument ⇒ configured store). Do **not** `import sqlite3` and do **not** call
  `sqlite3.connect(...)` anywhere in `zolai/` or in agent tooling.
- Storage engine is chosen by config, not code: SQLite by default, PostgreSQL
  when `ZOLAI_POSTGRES_URL` / `ZOLAI_PG_URL` is set.

## 2. Data layer contract

- `zolai.data.db.connect()` is the only connection factory (dual-engine facade;
  see `zolai/data/db.py`).
- All writes go through the connection returned by `connect()`.
- Placeholders are `?` / `:name` (translated to `%s` / `%(name)s` on PostgreSQL).
- Timestamps are ISO-8601 UTC with explicit offset (`zolai.shared.clock.stamp()`).
- Booleans stored as INTEGER 0/1; JSON stored as TEXT.
- **`review_status` for new / POS entries defaults to `pending_review`** until a
  reviewer or `linguistic-specialist` promotes it to `reviewed`.
- **Bible translations are read-only:** agents may read Bible verses/vocab but
  must never insert, update, or delete Bible text.
- No secrets in code, docs, or commit messages (`NVIDIA_API_KEY`, `sk-`, etc.).
- Conventional commits only, to `main` (`feat:`, `fix:`, `docs:`, `refactor:`,
  `chore:`, `security:`). No direct pushes to other branches.

## 3. SM-2 semantics (learn / relearn / re-extraction)

| Term | Meaning |
|------|---------|
| Review scheduling | The agent queues a review for an item at its next due date (`next_run`). |
| Relearn | A failed review (item not recalled / not validated) re-enters the learning pipeline at the beginning; interval resets and the item is re-queued immediately. |
| Re-extraction | Re-run the agent's gather scripts to refresh source data before the next review cycle. |

- Interval is stored in **days** (`unit=days`).
- Base formula: `next_run = last_run + interval_days`.
- On failure: interval resets to `1` (relearn), easiness factor drops, item re-enters pipeline.
- On success: interval grows per SM-2 (interval × easiness factor).

## 4. Invariant gates (checked before every write)

1. **ZVS 2018 orthography validation before writes** — all generated text must
   pass ZVS 2018 (Tedim) orthography and SOV/ergative `in` grammar rules.
2. **`review_status='pending_review'` default** for new/POS entries; human or
   `linguistic-specialist` approval required to promote to `reviewed`.
3. **Evidence accompanies every DB update** — command, pass/fail, and output
   (see `docs/AGENT_DB_UPDATE_PREFLIGHT.md`).
4. **Destructive changes require human-in-the-loop approval** (see preflight).
5. **No direct sqlite3; no hardcoded DB path; no secrets.**

## 5. Agent → script mapping table

Each agent calls scripts under `scripts/data_pipeline/`, `scripts/maintenance/`,
`scripts/pipelines/`, `scripts/bible/`, or `scripts/training/` and persists via
`zolai.data.db.connect()`.

| Agent | Directory | Callable scripts | Team |
|-------|-----------|------------------|------|
| zolai-learner | agents/zolai-learner/ | scripts/maintenance/learn_grammar_from_corpus.py | education |
| zolai-learning-runner | agents/zolai-learning-runner/ | scripts/pipelines/run.py | training |
| zolai-grammar-learner | agents/zolai-grammar-learner/ | scripts/maintenance/learn_grammar_from_corpus.py | language |
| zolai-dpo-builder | agents/zolai-dpo-builder/ | scripts/training/prepare_train.py | training |
| zolai-bible-dictionary-builder | agents/zolai-bible-dictionary-builder/ | scripts/bible/build_bible_dictionary.py | data |
| zomi-dictionary-builder | agents/zomi-dictionary-builder/ | scripts/data_pipeline/build_corpus_dictionary.py | data |
| zomi-cleaner-bot | agents/zomi-cleaner-bot/ | scripts/data_pipeline/clean_training_data.py | data |
| zomi-crawler-bot | agents/zomi-crawler-bot/ | scripts/data_pipeline/gather_all_sources.py | data |
| zomi-evaluator | agents/zomi-evaluator/ | scripts/maintenance/evaluate_model.py | training |
| zomi-trainer-bot | agents/zomi-trainer-bot/ | scripts/training/train_llm.py | training |
| zolai-data-quality | agents/zolai-data-quality/ | scripts/data_pipeline/clean_training_data.py | data |
| zolai-pipeline-team | agents/zolai-pipeline-team/ | scripts/pipelines/run.py | pipeline |
| zolai-rag-assistant | agents/zolai-rag-assistant/ | scripts/pipelines/ingest_v2.py | language |
| zolai-research-tracker | agents/zolai-research-tracker/ | scripts/maintenance/knowledge_quality_report.py | training |
| zolai-pronunciation-guide | agents/zolai-pronunciation-guide/ | scripts/maintenance/train_fasttext_lid.py | education |
| zolai-phrasebook-builder | agents/zolai-phrasebook-builder/ | scripts/data_pipeline/generate_simple_examples.py | education |
| zolai-cultural-content | agents/zolai-cultural-content/ | scripts/data_pipeline/generate_simple_examples.py | language |
| zolai-dialect-classifier | agents/zolai-dialect-classifier/ | scripts/maintenance/train_fasttext_lid.py | language |
| zolai-hf-publisher | agents/zolai-hf-publisher/ | scripts/pipelines/export.py | pipeline |
| zolai-kaggle-publisher | agents/zolai-kaggle-publisher/ | scripts/pipelines/export.py | pipeline |
| zolai-github-manager | agents/zolai-github-manager/ | scripts/maintenance/validate_project.py | infrastructure |
| zolai-notebook-manager | agents/zolai-notebook-manager/ | scripts/maintenance/knowledge_quality_report.py | infrastructure |
| zolai-open-source-manager | agents/zolai-open-source-manager/ | scripts/maintenance/validate_project.py | infrastructure |
| zolai-security-auditor | agents/zolai-security-auditor/ | scripts/maintenance/quick_security_audit.py | infrastructure |
| zolai-lesson-tutor | agents/zolai-lesson-tutor/ | scripts/maintenance/learn_grammar_from_corpus.py | education |
| zolai-docs-syncer | agents/zolai-docs-syncer/ | scripts/maintenance/knowledge_quality_report.py | language |
| linguistic-specialist | agents/linguistic-specialist/ | scripts/maintenance/test_grammar_rules.py | language |
| zomi-bible-aligner | agents/zomi-bible-aligner/ | scripts/pipelines/align.py | data |
| zomi-bible-vocab-builder | agents/zomi-bible-vocab-builder/ | scripts/bible/bible_vocab_pipeline.py | data |
| zomi-data | agents/zomi-data/ | scripts/data_pipeline/doublecheck_master.py | data |
| zomi-ops-monitor | agents/zomi-ops-monitor/ | scripts/maintenance/validate_project.py | infrastructure |
| zomi-philosopher | agents/zomi-philosopher/ | scripts/maintenance/study_bible_chapter.py | language |
| zomi-server-ops | agents/zomi-server-ops/ | scripts/maintenance/analyze_disk_usage.py | infrastructure |
| zomi-synthesizer | agents/zomi-synthesizer/ | scripts/training/synthesize_instructions.py | data |
| zomi-wiki-manager | agents/zomi-wiki-manager/ | scripts/maintenance/knowledge_quality_report.py | language |
| zolai-grammar-checker | agents/zolai-grammar-checker/ | scripts/maintenance/test_grammar_rules.py | language |

Total: 36 agents.

## 6. Per-agent paste-in instructions

Each agent directory contains `agents/<name>/INSTRUCTIONS.md` with: agent
identity, callable scripts, interval cadence, DB update contract via
`zolai.data.db.connect()`, evidence format, escalation one-line, the no-direct-
sqlite3 rule, ZVS 2018 before writes, and `review_status='pending_review'` as
the default for new/POS entries.

## 7. Related documents

- `config/agent_intervals.yaml` — per-agent review cadence (SM-2 interval,
  `unit=days`, `next_run` formula).
- `docs/AGENT_DB_UPDATE_PREFLIGHT.md` — preflight gate before any DB write.
- `docs/AGENT_DB_ROLLBACK.md` — rollback and integrity verification procedure.
- `scripts/audit_db_layers.py` — verifies no direct `sqlite3` use in `zolai/`.
