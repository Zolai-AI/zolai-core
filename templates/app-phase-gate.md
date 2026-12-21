# App Phase Gate Checklist

Use one checklist per phase. Every item must pass before the phase is complete. Record evidence for each gate (evidence format: see `docs/AGENT_APP_DEV_LOOP.md` §5).

App: <app-name>    Phase: <PLAN\|DESIGN\|BUILD\|TEST\|REVIEW\|DEPLOY-PREPARE\|OPERATE>    Date: <ISO-8601 UTC>

---

## PLAN gate

- [ ] `templates/app-requirements.md` complete (all sections filled)
- [ ] App owner named (Peter or designated agent)
- [ ] Success test defined (pass/fail command identified)
- [ ] Evidence recorded

## DESIGN gate

- [ ] Architecture documented
- [ ] Data model designed and reviewed
- [ ] API design documented and approved
- [ ] Evidence recorded

## BUILD gate

- [ ] Code written in the app tree
- [ ] Lint passes (exit 0)
- [ ] No hardcoded secrets (secret scan clean)
- [ ] No direct `sqlite3.connect` in `zolai/` code
- [ ] Evidence recorded

## TEST gate

- [ ] Unit tests pass (exit 0)
- [ ] Integration tests pass (exit 0)
- [ ] Secret scan clean
- [ ] Evidence recorded

## REVIEW gate

- [ ] Peer review approved
- [ ] PR ready (per `push-pr-release-runbook.md`)
- [ ] Evidence recorded

## DEPLOY-PREPARE gate

- [ ] Peter's explicit OK recorded
- [ ] Deploy package commands documented (`pcore-openbot-ops/deploy-readiness/`)
- [ ] Rollback plan prepared
- [ ] Smoke test / health check URL identified
- [ ] Evidence recorded

## OPERATE gate

- [ ] SLO monitoring defined
- [ ] Daily bug-fix routine active
- [ ] On-call owner defined
- [ ] Evidence recorded

---

## Completion

All gates PLAN → OPERATE pass + smoke test green ⇒ app is ready-to-use.

| Gate | Status (pass/fail) | Evidence ref | Approver | Timestamp (ISO-8601 UTC) |
|------|-------------------|--------------|----------|--------------------------|
| PLAN | | | | |
| DESIGN | | | | |
| BUILD | | | | |
| TEST | | | | |
| REVIEW | | | | |
| DEPLOY-PREPARE | | | | |
| OPERATE | | | | |

