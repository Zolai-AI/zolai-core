# Project Setup — zolai-core

## Stack
- Python 3.14+, uv, FastAPI, SQLite

## Setup
- `uv sync --python 3.14` (3.14 interpreter)
- Copy `.env.example` to `.env` if needed; set secrets via env vars.

## Development
- `uv run uvicorn zolai.api.server:app --reload`
- `uv run python -m zolai.api.mcp_server` (stdio MCP)

## Validation
- `uv run pytest -q tests`
- `uv run ruff check .`

## Notes
- Read `zolai-core/AGENTS.md` before editing.
- Keep secrets in env vars/secret stores; never commit `.env`.
- Use Conventional Commits and verify changes before handoff.
