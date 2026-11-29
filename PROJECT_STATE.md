# PROJECT_STATE.md — zolai-core session resumption

> Working state capture so work can resume after interruptions. Regenerate this
> file at the end of any session that changes the tree (commit, dirty work, or
> branch switch). All paths are `$ZOLAI_WORKSPACE`-relative; no personal paths.

## 1. Current state summary

**Status:** Active development on `main`. The repo is the Python-authoritative
language/data engine for the Zolai-AI org (Tedim Zolai, ZVS 2018 orthography,
SOV + ergative `in`). All major feature phases A–E plus post-phase work
(desktop bundling, multi-provider LLM, learning engine, observability/ACID,
API-key auth, RAG vector store, canonical sentence/paragraph lane, domain agent
runtime, teaching pipeline) are complete and committed to `main`.

- **Done:** Foundation pipeline (raw→staging→canonical), 13 foundation tables,
  adaptive verification loop, human review UI, ETL, canonical word/sentence/
  paragraph promotion, RAG vector store (274,264 vectors), ACID hardening,
  Prometheus metrics, API-key auth + rate limits, multi-provider LLM
  (OpenRouter free models pinned as default), learning engine (SM-2, CEFR,
  hierarchy, corpus learning), MCP server, domain agent runtime (36 manifests),
  teaching pipeline (ingestor/analyzer/provider exporters/MCP bridge/orchestra
  hook).
- **In progress:** None — tree is committed at `fb54228` with only dependency
  lockfile + pyproject additions (aiogram/aiohttp) dirty and two untracked
  feature dirs (`zolai/observer/`, `zolai/telegram/`) that are not yet merged.
- **Blocked:** Nothing technically blocked. Open items are owner-level decisions
  (rotate leaked admin keys then purge history; M4.13 book-code normalization;
  collapse legacy `disc_*` rows; Prometheus/Grafana native equivalent — retired
  container stack has no native replacement yet).

## 2. Active branches / commits

- **Branch:** `main` (active development; `master` is a preserved archive)
- **Latest commit:** `fb54228 feat(domain): complete DDD domain model layer`
- **Previous commits:** `bdf2318 feat(telegram): add orchestra model classes`,
  `b7c7062 feat(telegram): add DB migration for bot orchestration tables`
- **Remote:** `origin git@github.com:Zolai-AI/zolai-core.git` (push + fetch)
- **Dirty tracked files:**
  - `pyproject.toml` (+3 lines: `aiogram>=3.0.0`, `aiohttp>=3.0.0` deps)
  - `uv.lock` (+72 lines, lockfile regenerated)
- **Untracked:**
  - `zolai/observer/` (5 `.py` files: alerts, health, main, metrics)
  - `zolai/telegram/` (5 `.py` files + `__pycache__`: admin, bot, handlers, models)
- **Not yet committed:** `docs/` count edits (written but left uncommitted due to
  concurrent-session file sharing), two tracked model artifacts modified by the
  PUBLISHED cycle step (`models/pos_tagger_crf.pkl`, `models/crf_syllable.pkl`)
  awaiting an explicit commit decision.
- **Live deploy:** pcore-server `zolai-core-dev.service` on `127.0.0.1:8001`,
  nginx terminates TLS for `api.zolai.space`, live revision `a9a13dd` (deployed
  via `scripts/sync-and-deploy.sh`); DB pushed via `scripts/sync-db-to-server.sh`.
- **Not pushed / not deployed:** The dirty `pyproject.toml`/`uv.lock` and
  untracked `zolai/observer/` + `zolai/telegram/` are local-only.

## 3. Key contacts / files

**Entry points**
- `zolai/api/server.py` — FastAPI app + router registration (teaching router
  registered before catch-all)
- `zolai/cli/` — Typer CLI (`zolai` command group)
- `scripts/deploy.sh` — git-based deploy (fetch → merge → systemctl restart →
  poll `/health`)
- `scripts/install.sh` — provisions native systemd unit + `.venv-dev` + `.env.dev`
- `scripts/sync-env-to-server.sh` — env sync (dry-run by default, ssh stdin)
- `scripts/sync-db-to-server.sh` — DB push (backup → rsync → atomic replace)

**Config files**
- `.env.example` — tracked env template with placeholders only (real `.env`/
  `.env.dev` untracked, mode 600)
- `pyproject.toml` — project metadata + dependencies (hatchling build backend)
- `uv.lock` — dependency lockfile
- `zolai/core/settings.py` — user settings management (`data/settings.json`)
- `zolai/core/llm_providers.yaml` — provider defaults (no Python consumer;
  the `ai_providers` DB row is runtime authority)
- `context/` — six-file context set (architecture, code-standards,
  project-overview, project-setup, progress-tracker, ai-workflow-rules)

**Test commands**
- `uv run pytest` — full test suite
- `uv run pytest tests/test_<name>.py` — targeted suite
- `uv run ruff check zolai/` — lint
- `uv run ruff format .` — format
- `python3 scripts/audit_db_layers.py` — enforces no direct `sqlite3` in `zolai/`
- `zolai api serve --host 0.0.0.0 --port 8000` — dev server
- `uv run uvicorn zolai.api.server:app --reload --port 8000` — dev server (uv)
- `uv run python -m zolai.api.mcp_server` — stdio MCP server
- `python -m zolai.eval.cli --set smoke --json --baseline report/eval-baseline.json --gate` — eval smoke gate

## 4. Recent session summary (this session)

Created `PROJECT_STATE.md` (this file) per P0 priority ZAI-P0-003 "Create
PROJECT_STATE.md" (NOT STARTED → now done). No code changes were made to
zolai-core in this session; the file documents the state captured from
`context/progress-tracker.md` (1875 lines, through 2026-11-29), `context/
architecture.md`, `context/project-overview.md`, `context/code-standards.md`,
`context/project-setup.md`, `AGENTS.md`, `pyproject.toml`, and `git log` /
`git status`.

Latest committed work on `main` (2026-11-29): Zolai Knowledge Ingestion &
Teaching Pipeline — `zolai/teaching/` package (ingestor, analyzer, provider
exporter, MCP bridge, orchestra hook), `zolai/api/teaching_router.py` with
`POST /teaching/ingest`, `POST /teaching/analyze`, `GET /teaching/export`,
`GET /teaching/artifacts`, `GET /teaching/status`, readiness guards
(`HTTP 409` when `foundation_raw_corpus` missing), `tests/test_teaching.py`
(passing), ruff clean. All constraints honored: no direct `sqlite3`, timestamps
via `clock.stamp()`, tool name regex `^[A-Za-z0-9_-]{1,64}$`, non-destructive
orchestra hook, no secrets, no personal paths.

## 5. Next actions (from P0/P1/P2 priorities)

**P0 — security/ops (owner-gated):**
1. Rotate leaked admin password (`API_KEY_ADMIN`/`API_KEY_DEV`) and the 3x-ui
   panel password, then purge history (rotate first, purge after — never reverse).
2. M4.13 owner decision on book-code normalization before any zba merge
   (skip-list at `data/conductor/r2a-skiplist-zba.json`; 706 zba dup groups are
   book-code dialect collisions).

**P1 — data quality:**
3. Collapse legacy `disc_*` rows (278 of 781 have `evidence_ids = '[]'`), their
   765 evidence rows and `knowledge_vectors` entries — one owner-approved
   migration against `v2026.10.31.3` snapshot.
4. 74 pure-space timestamp columns (~1.76 M rows) flip to MIXED on first
   canonical insert; run `scripts/normalize_timestamps.py --apply` after such a
   change.
5. 34 news rows tagged `language='zolai'` are English/mixed (owner decision).

**P2 — observability/infra:**
6. Prometheus/Grafana native equivalent — container stack retired 2026-10-18,
   `ops/` provisioning files remain source of truth; no native replacement yet.
7. MCP: cursor pagination, `outputSchema` per tool, progress notifications for
   `kb_research`, per-tool rate buckets, RFC 8707 audience binding, MCP
   Inspector/conformance gate in CI.

**P3 — docs:**
8. Workspace `docs/` count edits (written but left uncommitted due to concurrent
   session file sharing).
9. Explicit commit decision for `models/pos_tagger_crf.pkl` and
   `models/crf_syllable.pkl` (modified by PUBLISHED cycle step).

**P0 (this repo):**
- ZAI-P0-003 "Create PROJECT_STATE.md" — DONE (this file).

## 6. Environment setup

**Bootstrap** (from repo root):
```bash
uv sync                    # install deps (hatchling build backend)
# copy .env.example to .env if needed; set secrets via env vars only
cp .env.example .env       # placeholders only; never commit real .env
```

**Run API (dev):**
```bash
uv run uvicorn zolai.api.server:app --reload --port 8000
# or: zolai api serve --host 0.0.0.0 --port 8000
```

**Run MCP (stdio):**
```bash
uv run python -m zolai.api.mcp_server
```

**Validation:**
```bash
uv run pytest              # full suite
uv run ruff check zolai/   # lint
python3 scripts/audit_db_layers.py  # DB layer invariant (no direct sqlite3)
```

**Production (pcore-server):** native systemd unit (not containerised — Docker
artifacts retired 2026-10-18):
```bash
systemctl status zolai-core-dev
# ExecStart: $ZOLAI_WORKSPACE/zolai-core/.venv-dev/bin/uvicorn zolai.api.server:app \
#   --host 127.0.0.1 --port 8001
# WorkingDirectory: $ZOLAI_WORKSPACE/zolai-core
# EnvironmentFile: .env.dev
# User: ubuntu
./scripts/deploy.sh   # git fetch → merge origin/main → systemctl restart → poll /health
```
Startup is ~13s; readiness is polled against `/health`, never assumed with a
fixed sleep.

**Env vars:**
- `ZOLAI_PG_URL` / `ZOLAI_POSTGRES_URL` — PostgreSQL (prod); unset → SQLite
- `ZOLAI_DB_PATH` — canonical SQLite path (`data/zolai.db`)
- `ZOLAI_DATA_ROOT` — data root (defaults to workspace `data/`)
- `ZOLAI_API_AUTH` — `warn` (default) → `enforce` → `off`
- `ZOLAI_VECTOR_SEARCH` — `0` disables vector search pass
- `GEMINI_API_KEY`, `OPENAI_API_KEY` — secrets from env only (never hardcoded)

## 7. Data layer

**Engine:** Dual-engine via `zolai.data.db` (`db.connect()` — the only
sanctioned DB-API surface; `?`/`:name` placeholders translated per engine,
dict-like rows, WAL/busy-timeout/FK pragmas on SQLite path). Allowlisted driver
files: `zolai/data/db.py`, `zolai/data/database.py`. Enforced by
`scripts/audit_db_layers.py`. No module imports `sqlite3` directly.

**Storage selection:** By configuration, never by code. `connect()` with no
path opens the configured store: `ZOLAI_PG_URL`/`ZOLAI_POSTGRES_URL` set →
PostgreSQL (psycopg); unset → canonical SQLite file (`ZOLAI_DB_PATH`).
Explicit non-core file path → SQLite scratch/builder store; `:memory:` →
SQLite.

**Canonical DB:** `data/zolai.db` (SQLite WAL, ~2.96 GB after full build,
~128 user tables). Resolver asserts: with `ZOLAI_DB_PATH`/`ZOLAI_DATA_ROOT`
cleared, `Paths().db` must be `<workspace>/data/zolai.db` and must not be
`<checkout>/data/zolai.db` (tested by `tests/test_db_source_of_truth.py`).
Stray checkout store (`zolai-core/data/zolai.db`, 16 KB empty `import_log`)
was deleted 2026-10-31.

**Repository layer:** `zolai.data.repositories.get_repository(name)` — the only
entry point for domain data access (SQLAlchemy family + dual-engine `records`/
`lexicon` driver family). Routers and feature modules do not own SQL; domain
queries live in repositories. Services sit above repos; API layers keep HTTP
concerns only.

**Portability rules:** `?` placeholders (translated to `%s` for Postgres);
booleans as `INTEGER` 0/1; timestamps as ISO-8601 UTC TEXT via
`zolai.shared.clock.stamp()` — never `strftime()`, `datetime('now')`, or
`CURRENT_TIMESTAMP` in SQL; JSON as TEXT; upserts via `INSERT … ON CONFLICT`;
only `substr()`/`COALESCE`/aggregates as SQL expressions; SQLite-only PRAGMAs
marked `# sqlite-only`.

**Schema:** 72+ core tables + 13 foundation tables (raw/staging/canonical/
evidence/consensus/meta layers). Key table row counts (post full build):
- `dictionary` 103,303 · `dictionary_en_zo` 113,750 · `bible_verses` 62,751
- `canonical_words` 28,445 · `canonical_sentences` 30,776 ·
  `canonical_paragraphs` 8,451 · `foundation_evidence` 172,415 ·
  `foundation_consensus` 67,672 · `grammar_patterns` 6,744 ·
  `vocabulary` 104,906 · `translations` 212,754 · `word_alignments` 384,801 ·
  `knowledge_claims` 172 · `hypotheses` 6,180 · `ai_providers` 7

## 8. Auth / RBAC

**Roles (4):** `anonymous` → `member` → `admin` → `superadmin` (least to
greatest). `role:manage` makes a credential a superadmin.

**Scopes (33, frozen v1 vocabulary):** `require_scope` dependency enforces
minimum scope per route. `ZOLAI_API_AUTH` is `warn` (default) → `enforce` →
`off`. In `warn`, unauthenticated callers are still answered on public paths;
privileged routes 401 without a credential.

**Auth lane:** `zolai/api/auth.py` — SHA-256-at-rest hashes, `require_scope`
dependency, bounded auth cache (prunes expired + hard cap 4096), strict
`require_scope(..., strict=True)` on admin minting routes in warn and enforce
(only `off` bypasses). Middleware `zolai/api/auth_middleware.py` gates only
`/api/v1` (exempt: `/health`, `/metrics`, `/api/v1/health`), per-key token
bucket 60 rpm → 429 + `Retry-After` + `X-RateLimit-*`.

**Admin key endpoints:** `GET/POST /api/v1/admin/api-keys`,
`.../{id}/rotate|revoke` (scope `apikey:manage`, plaintext returned once,
`data_audit_log` rows). CLI: `zolai apikey create|list|rotate|revoke`.

**Versioned v2 scope (draft, not enforced):** `SCOPE_VOCABULARY_V2 =
"2.0.0-draft"` with 11 proposed actions (cost, observer, telemetry, learning,
contribution). `validate_scopes_v2()` / `scope_allows_v2()` are pure, opt-in,
not imported by any route. Ratification owner unknown; no enforcement change.
Frozen v1 33-action vocabulary unchanged.

**Secrets:** From env/`.env` only; `.env.example` placeholders; real `.env`/
`.env.production` untracked. Verify: `git ls-files | grep -iE '(^|/)\.env($|\.)'`.
`scripts/backup_nightly.py` JSONL backup log never includes key material
(sizes/hashes/row counts only).

## 9. Agent system

**Domain agent runtime:** `zolai/agent/domain/*` — manifest/team loading,
binding reports, runner modes (goal/workflow/batch/manual), audit events, queue
worker. 36 domain agent manifests runtime-runnable.

**Orchestra loop:** plan → implement → verify → review (→ FIX_REQUIRED on
failure, max 3 fix loops, then escalate). Phases run strictly sequentially;
plan passed inline every phase.

**Autonomous gate:** `ZOLAI_AGENT_AUTONOMOUS` env gate + admin-only
authorization across API/CLI/runner; unauthorized requests return clear
blocked/403 status. Scope escalation prevented: domain API derives effective
tool tier from authenticated record (`tool_tier_for_record`) and clamps
requested scope; runner applies granted-scope narrowing via
`allow_list(scope, granted=...)`.

**Batch mode:** MVP synchronous bounded fan-out (`MAX_BATCH_ITEMS`), not
per-item queued.

**Learning engine:** `zolai/learning/` — data manager, grammar editor,
dictionary manager, translation engine, progress tracker (SM-2 spaced
repetition, CEFR levels), trainer (user corrections → improved context prompts,
RAG-first). Online search, batch translation, learning statistics endpoints.

## 10. RAG / vector store

**Vectors:** 274,264 total (all-MiniLM-L6-v2, 384 dims, base64 float32,
~2,050 chars/row, ~1.126 GB by `dbstat` = 38% of 2.96 GB DB).

| Source | Vectors |
|--------|---------|
| dictionary | 84,490 |
| dictionary_en_zo | 64,025 |
| bible_verses | 60,560 |
| wiki_content | 28,738 |
| word_observation_stats | 18,811 |
| phrases | 10,722 |
| grammar_patterns | 6,746 |
| knowledge_claims | 172 |
| **total** | **274,264** |

**Build:** `zolai rag build` (8 tables / 9 specs, resume-capable by id, scoped
purge per source type, locked-insert retry with backoff). Full rebuild took
~17,962 s with zero errors.

**Retrieval:** `zolai/rag/retrieve.UnifiedRetriever` (scores cosine over
DB-resident matrix; cosine ≥ 0.35; `ZOLAI_VECTOR_SEARCH=0` disables) and
`zolai/knowledge/retrieve.load_index` (`/knowledge/search`). Both lazy-load and
cache per process. Matrix cache keyed by `(db_url, COUNT(*), MAX(id))`
(index-only); invalidated after `index_wiki` upserts. Cold load ~12 s at
240k rows; warm semantic query ~0.8 s. First `/knowledge/search` after restart
is ~192 s (one-time matrix hydration); warm requests 0.15 s.

**Versioning:** `create_knowledge_version(content_manifest=True)` hashes table
content via `sqlite3` CLI `.sha3sum`; `verify_knowledge_version` /
`zolai knowledge verify-version` exit 1 on drift. Current baseline:
`v2026.10.31.2` (id 43) → `ok: true`, `drift {}` (19 tables, content mode).
`knowledge_versions` = 43.

**Vector search search notes:** FTS5 BM25 over wiki chunk text returns
insertion order at constant 0.95 (weighted RRF fusion is deferred work).
Single-word lookups that hit lexically never load the matrix.

---

*End of PROJECT_STATE.md — regenerate at end of any session that changes the tree.*
