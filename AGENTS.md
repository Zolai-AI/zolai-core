# AGENTS.md — Zolai Core (Zolai AI Community)

## Repository

Part of the `zolai-ai` community org. This repo is one component in a multi-repo
system (core / web / tauri / datasets / training / wiki). Read the six-file
`context/` set at session start — it is the ground truth for **this repo only**.



## Agent Tool Access — Full Permissions

All agents in this repo have **full tool access** (not readonly):

| Tool | Access | Purpose |
|------|--------|---------|
| Read | ✅ Full | Read any file in the repo |
| Write | ✅ Full | Create and edit any file in the repo |
| Shell | ✅ Full | Run any command (git, tests, deploy scripts) |
| Web Search | ✅ Full | Search the web for documentation, references, solutions |
| Web Fetch | ✅ Full | Fetch content from URLs |
| Subagent | ✅ Full | Spawn specialist agents (planner, implementer, verifier, reviewer) |

No agent is limited to readonly. Agents can read, write, execute, search, and fetch as needed to complete tasks autonomously.

## Shared Data
- Corpora, datasets, and bulk artifacts live in the container shared folder at `../data` (relative to this repo). This is **not** committed to this repo — it is a shared, gitignored directory across the Zolai-AI org repos. Small metadata pointer files may be tracked; large bulk data is not.
- See `../data/README.md` and `../data/DATA_INDEX.md` for data inventory.

## Scoping
- This is a **single-repo**. Scope all reads, globs, and searches to this repo root only. Do not scan sibling directories (especially `../data`, `../zolai-ai`, `../zolai-wiki` unless this repo is zolai-wiki). Use repo-relative paths.
- Respect `.ignore` and `.cursorignore` — use `rg` (respects them) instead of bare `find` or `grep -r`.

## Branch Layout

- **`main`** — active development branch (all changes land here).
- **`master`** — preserved archive (kept as-is when this repo was split from the monorepo).
- **`feature/*`** — short-lived topic branches merged into `main`.

## Six-File Context

| File | Purpose |
|------|---------|
| `context/project-overview.md` | Product, goals, scope, success criteria (repo-local) |
| `context/architecture.md` | Stack, boundaries, storage, auth, invariants |
| `context/code-standards.md` | Conventions, lint, commit style (repo-specific) |
| `context/project-setup.md` | Bootstrap + lifecycle |
| `context/ui-context.md` | Web theme/routes (zolai-web only) |
| `context/progress-tracker.md` | Current phase, decisions, open questions |
| `context/ai-workflow-rules.md` | Agent behavior + scoping (P-Core Orchestra) |

## Orchestration Loop (OpenCode/Cursor)

On build/fix/refactor prompts use the orchestra loop:
plan → implement → verify → review (→ FIX_REQUIRED on failure). Phases run
strictly sequentially; pass the plan inline every phase.

## Connect (this repo ↔ others)

State what this repo depends on / exposes (API version, package version, data
manifest version, RAG feed). See `README.md` > Connect.

## Commit Style

- Conventional commits: `feat:`, `fix:`, `docs:`, `refactor:`, `chore:`, `security:`.
- Commit only to `main`. Never commit secrets.

## Security Invariants

- Secrets come only from env/`.env`; `.env.example` has placeholders only.
- Never hardcode API keys, HF tokens, or provider keys in code/docs/wiki/scripts.

## Secret Hygiene (repo-specific)

- `.env.production.template` is the **only** tracked `.env*` file; real `.env`/`.env.production` stay untracked (verify with `git ls-files | grep -iE '(^|/)\.env($|\.)'`).
- `scripts/backup_nightly.py` JSONL backup log and any CLI/`--json` output must never include key material (sizes/hashes/row counts only).
- The server consumer-keys path (`/home/ubuntu/.zolai/consumer-keys.txt`) and its contents stay out of code, docs, and commit messages.
- Canonical rules: workspace-root `AGENTS.md` § Secret Hygiene. Full procedure: `../context/code-standards.md` § Secret Hygiene — Prevention. Staged-change scan gate: `secret-scan` subagent; checklist: `secret-hygiene` skill. Do not duplicate that block here.

## Data Access Invariants (2026-11-29)

- **No direct `sqlite3` in `zolai/`.** All connections go through the generic
  dual-engine layer `zolai.data.db` (`db.connect(path=None, timeout=…)` — the
  only sanctioned DB-API surface: `?`/`:name` placeholders translated per
  engine, dict-like rows, WAL/busy-timeout/FK pragmas on the SQLite path).
  Allowlisted driver files: `zolai/data/db.py` (driver layer) and
  `zolai/data/database.py` (SQLAlchemy engine wiring). Enforced by
  `python3 scripts/audit_db_layers.py` (fails on violations).
- **Storage is selected by configuration, never by code.** `connect()` with no
  path opens the configured store: `ZOLAI_PG_URL`/`ZOLAI_POSTGRES_URL` set →
  PostgreSQL (psycopg); unset → the canonical SQLite file (`ZOLAI_DB_PATH`).
  An explicit non-core file path is always that SQLite file (scratch/builder
  stores); `:memory:` always SQLite.
- **Routers and feature modules do not own SQL.** Domain queries live in
  repositories, obtained from the single factory
  `zolai.data.repositories.get_repository(name)` (SQLAlchemy family + the
  dual-engine `records`/`lexicon` driver family). The auth lanes follow the
  same rule: `zolai/api/auth.py` and `zolai/api/session_auth.py` keep the
  behaviour (caching, throttles, HMAC compare, role guards, audit policy) and
  delegate every statement to `api_keys` / `audit_trail` /
  `user_accounts` (`zolai/data/repositories/auth.py`, `accounts.py`); write
  primitives take the caller's open transaction so guarded multi-statement
  operations stay atomic. Services sit above repos;
  API layers keep HTTP concerns only (status codes, scopes, cache headers).
- **sqlite-only features stay marked.** PRAGMA tuning, file backups/restore,
  `create_function` migrations and version probes live inside `zolai.data.db`
  helpers (`db.pragma`, `db.backup_file`) or carry an explicit
  `# sqlite-only` comment — never a half-ported equivalent.
- Portability rules for SQL are the workspace standard (`?` placeholders, no
  `strftime()`/`datetime('now')`/`CURRENT_TIMESTAMP` in SQL, ISO-8601 TEXT
  timestamps via `zolai.shared.clock.stamp()`, `INSERT … ON CONFLICT` upserts).

## Zolai AI Script Rules (2026-12-20)

Applies to all scripts in `scripts/cleansing/`, `scripts/data_pipeline/`,
`scripts/maintenance/`, `scripts/migration/`, `scripts/backup_nightly.py`, and
any new script that touches Zolai data.

### 1. Database access
- **No direct `sqlite3.connect()` in any script.** All connections go through
  `zolai.data.db.connect()` — the sanctioned dual-engine layer.
- **Single trust source:** `/home/ubuntu/zolai-ai/data/zolai.db` is the
  canonical Zolai dictionary DB. All scripts default to this path. Do not write
  to `zolai-core/data/zolai.db` or any other copy.
- Storage selected by configuration (`ZOLAI_DB_PATH`/`ZOLAI_DATA_ROOT`), never
  hardcoded per-script unless an explicit scratch file is needed.

### 2. Dictionary POS proposals

- All POS proposals are written directly to the `dictionary` table in
  `/home/ubuntu/zolai-ai/data/zolai.db` — no JSONL staging files.
- All proposals written as `review_status='pending_review'` — **never**
  auto-verified or marked `verified`.
- `pos_evidence='gemini_browser'` for Gemini-proposed POS.
- Human/Gemini reviewer sign-off required before any verification.
- `fill_staging_to_db.py` is retired; new scripts write proposals directly to DB.

### 3. ZVS 2018 compliance
- All Zolai headwords and example sentences must use ZVS 2018 spelling
  (`zolai-zvs` validator): `Pasian` not `Pathian`, `gam` not `ram`, no `ti`
  cluster, compounds joined, correct apostrophe placement.
- `zolai-zvs validate --jsonl --json` checks orthography compliance before
  writes.

### 4. Bible verse processing

- **Full Bibles for study and context:** Bibles are used in full (all verses, no cap)
  to study Zolai and provide context for improving Zolai AI data quality.
- **No license or allocation policy:** no per-task verse caps, no 1000-verse limits,
  no allocation tracking. All Bible verses are available for study.
- **Do not translate Bibles:** scripts must not translate Bible verses
  (Gemini EN→ZO or any other engine). Bible translation is not done through
  zolai-core scripts or tools.
- Existing Bible translations (`zo_tedim1932`, `zo_tedim2010`, `zo_tdb77`,
  `zo_hcl06`, `zo_fcl`, `en_kJV`) in `data/zolai.db` are read-only — never
  overwritten, deleted, or generated by script.
- All new entries: `review_status='pending_review'`; never "verified" without a
  human reviewer.
- Generation scripts write directly to the `dictionary` table in
  `/home/ubuntu/zolai-ai/data/zolai.db` — no JSONL staging files.

### 5. Script conventions
- Conventional commits: `feat:`, `fix:`, `docs:`, `refactor:`, `chore:`,
  `security:`. Commit only to `main`.
- No hardcoded API keys, HF tokens, or provider keys.
- No secrets printed or committed; keep in chmod 600 files.

## Workspace alignment (2026-11-24)

`zolai-core` is the Python-authoritative language/data engine. This repo follows the
workspace-canonical 7-stage SDLC and document map; no stage gate is skipped.

### ALIGNMENT RECORD — zolai-core

- Canonical SDLC: [`../docs/SDLC.md`](../docs/SDLC.md)
- Canonical source-of-truth: [`../docs/governance/source-of-truth.md`](../docs/governance/source-of-truth.md)
- Status: aligned 2026-11-24; existing architecture unchanged. Hono stays in `zolai-web`;
  the Cloudflare Worker in `zolai-mcp-server` is legacy.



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

### BACKEND/CORE ALIGNMENT RECORD — zolai-core

- Framework: Python/FastAPI + Typer remain authoritative; `no @nestjs dependency found — do not add`.
- Rust/Cargo: Cargo is Tauri native layer only (`../zolai-tauri/src-tauri/Cargo.toml`); no Rust service layer added.
- No database migration, dependency edit, or new component was introduced by this alignment pass.

---

## NVIDIA Provider Proxy — Multi-Key Setup

Zolai AI agents use the shared NVIDIA NIM proxy:

- **Listen**: `127.0.0.1:4310` (loopback only)
- **Upstream**: `https://integrate.api.nvidia.com`
- **Keys file**: `/var/lib/openbot/.config/secrets/nvidia-keys.txt` (hot-reloaded every 15s)
- **Service**: `openbot-nim-proxy.service` (User=openbot)
- **Multi-key rotation**: round-robin, 429 cooldown 45s, 401/403 cooldown 5min, 5xx patient retry
- **Docs**: `../pcore/pcore-openbot-ops/nim-proxy/NVIDIA-PROXY-PLATFORM-SETUP.md`

OpenCode config routes NVIDIA provider through the proxy:
`providers.nvidia.settings.baseURL = http://127.0.0.1:4310/v1`
Default model: `nvidia/nemotron-3.5-super-vl-120b-a12b`

