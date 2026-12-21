# App Requirements — <app-name>

Gather requirements before any design or build work. Complete every section; mark N/A where a field does not apply.

Status: draft → approved (PLAN gate)

---

## 1. App identity

| Field | Value |
|-------|-------|
| App name | |
| Owner (Peter / agent / human) | |
| Created | (ISO-8601 UTC) |
| Repo / path | |
| Branch | |

---

## 2. Purpose

One paragraph: what the app does, who it serves, and why it exists.

---

## 3. Users

- Primary users:
- User roles / personas:

---

## 4. Features

| # | Feature | Description | Priority (P0/P1/P2) |
|---|---------|-------------|---------------------|
| 1 | | | |
| 2 | | | |

---

## 5. Tech stack

| Concern | Choice |
|-------|--------|
| Language / runtime | |
| Framework | |
| Database / store | |
| Deployment target | |
| CLI / tooling | |
| Test runner | |
| Linter | |

---

## 6. Data model

| Entity | Fields | Notes |
|---|--------|-------|
| | | |

(Attach or link the schema diagram / DDL if applicable.)

---

## 7. API endpoints

| # | Method | Path | Purpose | Auth required? |
|---|--------|------|---------|----------------|
| 1 | | | | |
| 2 | | | | |

---

## 8. Auth & secrets

- Authentication method:
- Authorization model (roles / scopes):
- Secrets handling (env / `.env` only — never hardcoded):

---

## 9. Deployment target

| Item | Value |
|------|-------|
| Target host / environment | |
| Rollback target (previous version / backup) | |
| Systemd unit name | |
| Health check URL | |
| Port | |

---

## 10. Success criteria

| # | Criterion | Pass/fail command |
|---|-----------|-------------------|
| 1 | | |
| 2 | | |

The success test must be a runnable command with a pass/fail result.

---

## 11. Rollback plan

- Trigger for rollback:
- Rollback steps:
- Rollback verification:

---

## Approval

- Requirements reviewed by: __________  Date: __________
- PLAN gate passed: ☐

