# Agent App-Dev Loop — OpenBot

Agent→requirements→plan→phases→ship→bugfix contract for building ready-to-use apps inside OpenBot.

Status: approved. Owner: orchestra. Applies to all agent-built apps in the OpenBot / zolai-ai environment.

---

## Purpose

Autonomous app-development environment inside OpenBot where agents run requirements→plan→design→build→test→review→deploy→operate and ship ready-to-use apps, plus a daily bug-fix routine.

---

## 1. Seven-phase loop (PLAN → DESIGN → BUILD → TEST → REVIEW → DEPLOY → OPERATE)

Every app built by an agent follows these seven phases in strict order. No phase may be skipped; no phase may start before the previous phase's gate passes.

| Phase | Goal | Gate |
|-------|------|------|
| PLAN | Capture requirements, name owner, define success test | requirements complete, owner named, success test defined |
| DESIGN | Architecture, data model, API design | architecture, data model, API design approved |
| BUILD | Write the code | code written, lint passes, no secrets |
| TEST | Verify behavior | unit + integration tests pass, secret scan clean |
| REVIEW | Peer approval | peer review approved, PR ready |
| DEPLOY | Release to target | Peter explicit OK, rollback prepared, smoke test green |
| OPERATE | Run and maintain | SLO monitoring, daily bug-fix routine active, on-call defined |

---

## 2. Phase gate checklist

Before moving from one phase to the next, every item on that phase's gate must pass. Record evidence for each gate (see §4 Evidence format). A phase is complete only when all its gate items pass and evidence is on file. Use `templates/app-phase-gate.md` for the per-phase checklist.

- **PLAN gate:** `templates/app-requirements.md` complete; app owner named; success test defined (pass/fail command).
- **DESIGN gate:** architecture doc, data model, API design reviewed and approved.
- **BUILD gate:** code written in the app tree; project lint passes; no hardcoded secrets; no direct `sqlite3.connect` in `zolai/` code.
- **TEST gate:** unit + integration tests exit 0; secret scan clean; evidence recorded.
- **REVIEW gate:** peer review approved; PR ready per `push-pr-release-runbook.md`.
- **DEPLOY gate:** Peter's explicit OK recorded; rollback plan prepared; smoke test green.
- **OPERATE gate:** SLO monitoring defined; daily bug-fix routine active; on-call owner defined.

---

## 3. Completion rule

An app is **shipped** (ready-to-use) only when:

1. All seven phase gates pass (PLAN through OPERATE), and
2. The smoke test is green (pass/fail evidence recorded), and
3. No hard-limit violation (§4) is open.

Until all gates pass + smoke test green, the app is not ready-to-use and must not be deployed or announced.

---

## 4. Hard limits (never violated)

| # | Limit | Enforcement |
|---|-------|-------------|
| 1 | No secrets in code, docs, commit messages, or evidence | env / `.env` only; secret scan must pass |
| 2 | No deploy without Peter's explicit OK | recorded in DEPLOY gate evidence |
| 3 | No direct `sqlite3.connect` in `zolai/` code | use `zolai.data.db.connect()` only |
| 4 | No push / PR / merge / release without Peter's OK | via `push-pr-release-runbook.md` |
| 5 | No unattended DB writes | destructive changes need human-in-the-loop |
| 6 | No bypassing a phase gate | gates run strictly in order |

If a hard limit is hit or a required OK is missing, escalate one line and stop:

`BLOCKED: <agent-name> <hard-limit> — <missing OK or detail>; no unattended action.`

Do not work around the limit.

---

## 5. Evidence format

Every gate, test, and write must be recorded as one row:

| # | command | pass/fail | output (counts/hashes only, no secrets) | reviewer/approver | timestamp (ISO-8601 UTC) |

Rules:
- `command`: the exact command run.
- `pass/fail`: PASS or FAIL only.
- `output`: sizes, row counts, or hashes only — never key material.
- Evidence must be present before the change is considered complete.
- Keep evidence with the change (commit body or `data/reports/`).

---

## 6. Reused contracts

- **Goal-to-Done contract:** reuse the project's Goal-to-Done contract for the requirements→done framing.
- **push-pr-release-runbook.md:** reuse for all push / PR / merge / release steps (Peter's OK required).

---

## 7. Daily bug-fix routine (bounded scope)

See `docs/daily-bug-fix-routine.md` for the full workflow. Summary:

- Scan monitored issues only (the issue tracker / fix queue).
- Triage by severity.
- Fix bounded scope: **max 5 fixes per day**.
- Test each fix, record evidence, commit.
- Report daily (fixes applied, severities, any escalations).
- Escalate critical / security issues to Peter immediately; do not fix them in the routine.

---

## 8. Escalation

One-line escalation for any hard-limit hit or missing OK:

`BLOCKED: <agent-name> <reason>; awaiting <Peter/human> OK.`

Do not proceed until the blocker is cleared.
