# Daily Bug-Fix Routine

Daily issue monitoring and bounded-scope fix workflow for OpenBot / zolai-ai apps.

Status: **approved, active**. Owner: Peter (orchestra support).

Last updated: 2026-12-21

---

## Purpose

Keep apps healthy by fixing a bounded number of monitored issues each day, testing each fix, committing, and reporting. Escalate critical / security issues to Peter.

Everything runs autonomously on peter-pa. Agents do not deploy to pcore-server during the daily routine.

---

## Scope

- In scope: monitored issues only (issue tracker / fix queue / reported bugs).
- Out of scope: new features, refactors, deployments without Peter's OK.
- Hard bound: **max 5 fixes per day**.

---

## Daily workflow (agent-autonomous on peter-pa)

1. **Scan issues.** Review the monitored issue tracker and fix queue for new or open bugs.
2. **Triage severity.** Classify each issue (critical / high / medium / low). Security issues are always critical.
3. **Select fixes.** Pick up to 5 fixes for the day, prioritizing critical then high.
4. **Implement.** Follow the agent app-dev loop (`docs/AGENT_APP_DEV_LOOP.md`) bounded to the fix: PLAN→DESIGN→BUILD→TEST→REVIEW. No direct `sqlite3.connect`; no secrets.
5. **Test.** Run unit + integration tests for the touched area; secret scan clean; record evidence.
6. **Commit.** Conventional commit (`fix:`) to `main`. No push/PR/merge/release without Peter's OK (`push-pr-release-runbook.md`).
7. **Report.** Summarize fixes applied, severities, evidence refs, and any escalations.

---

## Severity levels

| Severity | Meaning | Action |
|----------|---------|--------|
| Critical | Data loss, security exposure, app down | Fix same day; escalate to Peter immediately |
| High | Major feature broken, no workaround | Fix today (within max 5) |
| Medium | Degraded behavior, workaround exists | Fix today if within bound; else schedule |
| Low | Cosmetic / minor | Schedule; do not consume daily bound unless capacity remains |

---

## Evidence

Record one row per fix:

| # | issue | severity | command | pass/fail | output (counts/hashes only) | commit SHA | timestamp (ISO-8601 UTC) |

---

## Escalation

Escalate to Peter immediately for:

- Critical or security issues
- Any issue exceeding the daily bound of 5
- Any hard-limit hit (no Peter OK for deploy, secrets found, direct sqlite3, push/PR/merge/release without OK)

One-line escalation:

`BLOCKED: <agent-name> <reason>; awaiting Peter OK.`

Do not proceed until cleared.

---

## Reporting

End-of-day report (to Peter / team):

- Fixes applied (count, issue refs, severities)
- Evidence refs + commit SHAs
- Escalations (if any)
- Remaining open issues carried to tomorrow

