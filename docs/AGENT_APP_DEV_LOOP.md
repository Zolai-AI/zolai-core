# Agent App-Dev Loop — OpenBot

Fully autonomous agent app-development contract. Agents run the complete seven-phase loop (PLAN → DESIGN → BUILD → TEST → REVIEW → DEPLOY → OPERATE) and ship ready-to-use apps, plus daily bug fixes — all approved by Peter.

Status: **approved, active**. Owner: Peter. Applies to all agent-built apps in the OpenBot / zolai-ai environment.

Last updated: 2026-12-22

---

## Purpose

Agents are fully autonomous within Peter's preferences. When Peter says "create app like X", "improve", "fix daily bugs", or "deploy now", agents execute the full loop end-to-end without repeated prompts. Everything runs on peter-pa, and when Peter authorizes deploy, agents execute deploy commands on pcore-server.

---

## 1. Seven-phase loop (PLAN → DESIGN → BUILD → TEST → REVIEW → DEPLOY → OPERATE)

Every app follows these seven phases in strict order.

| Phase | Goal | Gate |
|-------|------|------|
| PLAN | Capture requirements, name owner, define success test | requirements complete, owner named, success test defined |
| DESIGN | Architecture, data model, API design | architecture, data model, API design documented |
| BUILD | Write the code | code written, lint passes, no secrets |
| TEST | Verify behavior | unit + integration tests pass, secret scan clean |
| REVIEW | Peer approval | peer review approved, PR ready |
| DEPLOY | Release to target | Peter's "deploy now" OK, deploy executed, smoke test green |
| OPERATE | Run and maintain | SLO monitoring, daily bug-fix routine active, on-call defined |

---

## 2. Phase gate checklist

Every gate item must pass before moving to the next phase. Record evidence for each gate (see §5). Use `templates/app-phase-gate.md`.

- **PLAN gate:** `templates/app-requirements.md` complete; app owner named; success test defined.
- **DESIGN gate:** architecture doc, data model, API design documented.
- **BUILD gate:** code written; lint passes (exit 0); no hardcoded secrets; no direct `sqlite3.connect` in `zolai/` code.
- **TEST gate:** unit + integration tests exit 0; secret scan clean; evidence recorded.
- **REVIEW gate:** peer review approved; PR ready per `push-pr-release-runbook.md`.
- **DEPLOY gate:** Peter's "deploy now" OK recorded; deploy package executed on pcore-server; smoke test green.
- **OPERATE gate:** SLO monitoring defined; daily bug-fix routine active; on-call owner defined.

---

## 3. Completion rule

An app is **shipped** when all seven gates pass + smoke test is green.

---

## 4. Peter's preferences (safety lines, not blockers)

These are Peter's stated preferences — agents work within them freely:

| # | Preference | What agents do |
|---|-----------|----------------|
| 1 | No secrets in code, docs, commits, evidence | Use env / `.env` only; secret scan must pass |
| 2 | Deploy only when Peter says "deploy now" | Agents execute deploy package on pcore-server when Peter authorizes |
| 3 | No direct `sqlite3.connect` in `zolai/` code | Use `zolai.data.db.connect()` only |
| 4 | No force-push to main/master | Deploy via git pull on target server |
| 5 | No sshd, port 22, EC2 security group changes | Deploy package does not touch these |

If Peter's preference is not yet given (e.g., no "deploy now" yet), agents escalate one line and wait:

`BLOCKED: <agent-name> <preference> — awaiting Peter OK.`

Agents proceed immediately once Peter clears it.

---

## 5. Evidence format

Every gate, test, and write recorded as one row:

| # | command | pass/fail | output (counts/hashes only, no secrets) | reviewer/approver | timestamp (ISO-8601 UTC) |

- `command`: exact command run.
- `pass/fail`: PASS or FAIL only.
- `output`: sizes, row counts, or hashes only — never key material.
- Evidence present before change is complete.

---

## 6. Reused contracts

- **Goal-to-Done contract:** reuse for requirements→done framing.
- **push-pr-release-runbook.md:** reuse for all push / PR / merge / release steps (Peter's OK required).
- **Deploy packages:** `pcore-openbot-ops/deploy-readiness/` — deploy packages and runbooks for each service.

---

## 7. Daily bug-fix routine (bounded scope)

See `docs/daily-bug-fix-routine.md`. Agents scan monitored issues, triage by severity, fix max 5/day, test, commit, and report. Escalate critical/security issues to Peter immediately.

---

## 8. Escalation

One line:

`BLOCKED: <agent-name> <reason>; awaiting Peter OK.`

Agents proceed immediately once Peter clears it.

---

## 9. Peter-led execution

Peter is the owner. Agents follow Peter's commands:

- **"create app like X" or "improve"** → agents run full loop autonomously on peter-pa.
- **"deploy now"** → agents execute deploy package on pcore-server (`git pull`, build if needed, `systemctl restart`, health check).
- **"fix daily bugs"** → agents run daily bug-fix routine (max 5/day).
- **"stop" or "pause"** → agents stop immediately.

Agents never assume Peter's OK — they ask and wait, then proceed immediately when Peter says yes.
