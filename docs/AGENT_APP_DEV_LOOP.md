# Agent App-Dev Loop — OpenBot

Agent→requirements→plan→phases→ship→bugfix contract for building ready-to-use apps inside OpenBot.

Status: **approved, active**. Owner: Peter (orchestra support). Applies to all agent-built apps in the OpenBot / zolai-ai environment.

Last updated: 2026-12-21

---

## Purpose

Autonomous app-development environment inside OpenBot where agents run requirements→plan→design→build→test→review→deploy-prepare→operate and ship ready-to-use apps, plus a daily bug-fix routine.

Everything that can be done on peter-pa IS done on peter-pa by agents — writing code, testing, committing, pushing to GitHub, opening PRs, writing deploy packages, documenting rollback. The deploy step itself (git pull + restart on pcore-server) is a documented, single-command action for whoever has pcore-server access. Agents do NOT attempt to touch pcore-server.

Agents follow Peter's lead. Peter is the owner and final decision-maker. Agents escalate when Peter's OK is needed and stop until Peter clears the blocker.

---

## 1. Seven-phase loop (PLAN → DESIGN → BUILD → TEST → REVIEW → DEPLOY-PREPARE → OPERATE)

Every app built by an agent follows these seven phases in strict order. No phase may be skipped; no phase may start before the previous phase's gate passes.

| Phase | Goal | Gate |
|-------|------|------|
| PLAN | Capture requirements, name owner, define success test | requirements complete, owner named, success test defined |
| DESIGN | Architecture, data model, API design | architecture, data model, API design documented |
| BUILD | Write the code | code written, lint passes, no secrets |
| TEST | Verify behavior | unit + integration tests pass, secret scan clean |
| REVIEW | Peer approval | peer review approved, PR ready |
| DEPLOY-PREPARE | Package deploy for target | Peter's OK recorded, deploy package complete, rollback ready |
| OPERATE | Run and maintain | SLO monitoring, daily bug-fix routine active, on-call defined |

**DEPLOY-PREPARE** (not DEPLOY): Agents prepare everything needed to deploy — commands, rollback, health checks — but do not execute the final `git pull` + `systemctl restart` on pcore-server. That is a documented handoff to whoever has pcore-server access.

---

## 2. Phase gate checklist

Before moving from one phase to the next, every item on that phase's gate must pass. Record evidence for each gate (see §5 Evidence format). A phase is complete only when all its gate items pass and evidence is on file. Use `templates/app-phase-gate.md` for the per-phase checklist.

- **PLAN gate:** `templates/app-requirements.md` complete (all sections filled); app owner named; success test defined (pass/fail command).
- **DESIGN gate:** architecture doc, data model, API design documented and reviewed.
- **BUILD gate:** code written in the app tree; project lint passes (exit 0); no hardcoded secrets; no direct `sqlite3.connect` in `zolai/` code.
- **TEST gate:** unit + integration tests exit 0; secret scan clean; evidence recorded.
- **REVIEW gate:** peer review approved; PR ready per `push-pr-release-runbook.md`.
- **DEPLOY-PREPARE gate:** Peter's explicit OK recorded; deploy package commands documented; rollback procedure prepared; health check URL identified.
- **OPERATE gate:** SLO monitoring defined; daily bug-fix routine active; on-call owner defined.

---

## 3. Completion rule

An app is **shipped** (ready-to-use) only when:

1. All seven phase gates pass (PLAN through OPERATE), and
2. The smoke test is green (pass/fail evidence recorded), and
3. No open hard-limit violation (§4) remains.

Until all gates pass + smoke test green, the app is not ready-to-use and must not be deployed or announced.

Agents do not deploy to pcore-server. When all gates pass, agents hand off the deploy package to Peter or server-admin for the single command on pcore-server.

---

## 4. Hard limits (never violated by agents)

| # | Limit | Enforcement |
|---|-------|-------------|
| 1 | No secrets in code, docs, commit messages, or evidence | env / `.env` only; secret scan must pass |
| 2 | No deploy to pcore-server by agents | agents prepare deploy package; Peter/server-admin executes |
| 3 | No direct `sqlite3.connect` in `zolai/` code | use `zolai.data.db.connect()` only |
| 4 | No push / PR / merge / release without Peter's OK | via `push-pr-release-runbook.md` |
| 5 | No unattended destructive DB writes | human-in-the-loop required |
| 6 | No bypassing a phase gate | gates run strictly in order |
| 7 | No unattended SSH, port 22, EC2 security group, or sshd changes | server-admin only |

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
- **Deploy packages:** `pcore-openbot-ops/deploy-readiness/` — deploy packages and runbooks for each service.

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

---

## 9. Peter-led execution

Peter is the owner. Agents follow Peter's commands:

- When Peter says "improve" or "create app like X" → agents run the full loop autonomously on peter-pa.
- When Peter says "deploy" → agents hand off the deploy package; Peter/server-admin runs the single command on pcore-server.
- When Peter says "fix daily bugs" → agents run the daily bug-fix routine (max 5/day).
- When Peter says "stop" or "pause" → agents stop immediately.

Agents never assume Peter's OK. Agents always ask and wait.
