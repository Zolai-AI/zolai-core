# Agent App-Dev Loop — OpenBot

Agent→requirements→plan→phases→ship→bugfix contract for fully autonomous app development inside OpenBot.

Status: **approved, active**. Owner: Peter. Applies to all agent-built apps in the OpenBot / zolai-ai environment.

Last updated: 2026-12-22

---

## Purpose

Fully autonomous app-development environment where agents run the complete seven-phase loop (PLAN → DESIGN → BUILD → TEST → REVIEW → DEPLOY → OPERATE) and ship ready-to-use apps, plus a daily bug-fix routine.

Agents are fully approved by Peter and follow Peter's lead. When Peter says "deploy now", agents execute the deploy on pcore-server. Agents do not need repeated prompts — they run the loop end-to-end autonomously within Peter's guardrails.

Everything that can be done on peter-pa IS done on peter-pa by agents. When Peter authorizes deploy, agents execute deploy commands on pcore-server via the prepared deploy package.

---

## 1. Seven-phase loop (PLAN → DESIGN → BUILD → TEST → REVIEW → DEPLOY → OPERATE)

Every app built by an agent follows these seven phases in strict order.

| Phase | Goal | Gate |
|-------|------|------|
| PLAN | Capture requirements, name owner, define success test | requirements complete, owner named, success test defined |
| DESIGN | Architecture, data model, API design | architecture, data model, API design documented |
| BUILD | Write the code | code written, lint passes, no secrets |
| TEST | Verify behavior | unit + integration tests pass, secret scan clean |
| REVIEW | Peer approval | peer review approved, PR ready |
| DEPLOY | Release to target | Peter's "deploy now" OK, deploy executed, smoke test green |
| OPERATE | Run and maintain | SLO monitoring, daily bug-fix routine active, on-call defined |

**DEPLOY**: When Peter says "deploy now", agents execute the deploy package on pcore-server — `git pull`, build (if needed), `systemctl restart`, health check verification.

---

## 2. Phase gate checklist

Before moving from one phase to the next, every item on that phase's gate must pass. Record evidence for each gate (see §5 Evidence format). Use `templates/app-phase-gate.md` for the per-phase checklist.

- **PLAN gate:** `templates/app-requirements.md` complete; app owner named; success test defined (pass/fail command).
- **DESIGN gate:** architecture doc, data model, API design documented and reviewed.
- **BUILD gate:** code written in the app tree; lint passes (exit 0); no hardcoded secrets; no direct `sqlite3.connect` in `zolai/` code.
- **TEST gate:** unit + integration tests exit 0; secret scan clean; evidence recorded.
- **REVIEW gate:** peer review approved; PR ready per `push-pr-release-runbook.md`.
- **DEPLOY gate:** Peter's explicit "deploy now" OK recorded; deploy package executed; rollback plan prepared; smoke test green.
- **OPERATE gate:** SLO monitoring defined; daily bug-fix routine active; on-call owner defined.

---

## 3. Completion rule

An app is **shipped** (ready-to-use) only when:

1. All seven phase gates pass (PLAN through OPERATE), and
2. The smoke test is green (pass/fail evidence recorded).

Until all gates pass + smoke test green, the app is not ready-to-use.

---

## 4. Guardrails (Peter-approved boundaries)

These are Peter's boundaries — agents work within them, not around them:

| # | Boundary | What agents do |
|---|----------|----------------|
| 1 | No secrets in code, docs, commit messages, evidence | env / `.env` only; secret scan must pass |
| 2 | Deploy only on Peter's "deploy now" command | agents execute deploy package when Peter says so |
| 3 | No direct `sqlite3.connect` in `zolai/` code | use `zolai.data.db.connect()` only |
| 4 | No force-push to main/master | deploy via git pull on target server |
| 5 | No sshd, port 22, EC2 security group changes | deploy package does not touch these |

If a boundary is hit or Peter's OK is missing, escalate one line:

`BLOCKED: <agent-name> <boundary> — <missing detail>; awaiting Peter OK.`

Agents stop until Peter clears the blocker.

---

## 5. Evidence format

Every gate, test, and write recorded as one row:

| # | command | pass/fail | output (counts/hashes only, no secrets) | reviewer/approver | timestamp (ISO-8601 UTC) |

- `command`: exact command run.
- `pass/fail`: PASS or FAIL only.
- `output`: sizes, row counts, or hashes only — never key material.
- Evidence must be present before the change is complete.

---

## 6. Reused contracts

- **Goal-to-Done contract:** reuse for requirements→done framing.
- **push-pr-release-runbook.md:** reuse for all push / PR / merge / release steps (Peter's OK required).
- **Deploy packages:** `pcore-openbot-ops/deploy-readiness/` — deploy packages and runbooks for each service.

---

## 7. Daily bug-fix routine (bounded scope)

See `docs/daily-bug-fix-routine.md`. Summary:

- Scan monitored issues only (issue tracker / fix queue).
- Triage by severity.
- Fix bounded scope: **max 5 fixes per day**.
- Test each fix, record evidence, commit.
- Report daily (fixes applied, severities, any escalations).
- Escalate critical / security issues to Peter immediately.

---

## 8. Escalation

One-line escalation:

`BLOCKED: <agent-name> <reason>; awaiting <Peter> OK.`

Do not proceed until cleared.

---

## 9. Peter-led execution

Peter is the owner. Agents follow Peter's commands:

- **"improve" or "create app like X"** → agents run the full loop autonomously on peter-pa.
- **"deploy now"** → agents execute the deploy package on pcore-server (`git pull`, build if needed, `systemctl restart`, health check).
- **"fix daily bugs"** → agents run the daily bug-fix routine (max 5/day).
- **"stop" or "pause"** → agents stop immediately.

Agents never assume Peter's OK. Agents always ask and wait — until Peter says "deploy now".
