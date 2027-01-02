# Fusion — IaC Engine Code Review

This is the current status index. The [original review](planned/archive/original-review.md)
records earlier defects, not a list of open bugs. For commands and supported
behaviour, start with the [README](README.md), [protocol](PROTOCOL.md) or
[state guide](STATE.md).

## What needs a decision?

| Workstream | Status | Next decision |
| --- | --- | --- |
| [Provider sessions](planned/provider-sessions.md) | In remediation; PS-02 and PS-07 reopened | Remaining work is authorized: PR 1 (duplicate mutations) first, then the metadata cache, framing, serial reuse (PS-08a) and the parallel pool (PS-08b). Sessions stay off by default. |
| [State backends](planned/state-backends.md) | SB-01–07 merged; SB-08–12 on hold | Resume only on explicit request. S3 is not available. |
| [CI/CD approvals](planned/cicd-approvals.md) | Phase 5F proposed | Agree on trust boundaries, approvals and artifact handling before implementation. |

[PR #18](https://github.com/jrosco/fusion/pull/18) documents the proposal. It does
not ship a session transport, metadata cache or new CLI settings.

## What shipped?

| Area | Current behaviour | Evidence |
| --- | --- | --- |
| Reliability and reconciliation | Lock before authoritative reads, plan and execute through a shared path, checkpoint successes and remove dependents first. | [Phases 1–3, #2](https://github.com/jrosco/fusion/pull/2) |
| Resource providers | Protocol v2 only, with observed properties, replacement, import and refresh. State schema 3 is separate. | [#3](https://github.com/jrosco/fusion/pull/3), [#7](https://github.com/jrosco/fusion/pull/7) |
| Phase 5 core | Saved plans, JSON reports, lifecycle guards, bounded execution and cross-stack outputs. | [#5](https://github.com/jrosco/fusion/pull/5) |
| Phase 6 | Shared configuration and provider SDKs, AWS consumer and example migration. | [Phase history and verification](planned/archive/delivered.md) |
| Provider onboarding | `fusion config validate`, metadata-only `fusion plugin test`, optional `fusion plugin schema`. | [#17](https://github.com/jrosco/fusion/pull/17), `7519f04` |

## Limits that still matter

- A provider can mutate infrastructure before its checkpoint is durable. Treat
  uncertain writes as [recovery](STATE.md#provider-state-and-recovery-locks), not a reason to retry.
- File and Git are built in. External adapters remain experimental. A [state transfer](STATE.md#moving-state-between-backends-sb-07)
  copies and verifies state; it does not switch every client atomically.
- Resource providers still start a process per call. Optional schema discovery
  does not imply session support. See [provider calls](PROTOCOL.md#calls).
- Offline tests do not qualify hosted storage or production cloud deployments.

## Maintaining this index

Keep detailed milestones, acceptance tests and decisions in the linked plan.
Update this page only when a workstream changes status or its next decision
changes. See [planning conventions](planned/README.md) and the
[historical findings and disposition](planned/archive/delivered.md#original-findings).
