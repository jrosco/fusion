# CI/CD approval workflows (Phase 5F)

**Proposed, not authorized for implementation.** This is the public scope
summary, not a deployment guide. [Return to the tracker](../REVIEW-GPT-6.3-astra.md).

## Starting point

Fusion can produce a [JSON report and private saved plan](../PROTOCOL.md#plan-reports-and-saved-artifacts).
The report cannot be executed. The engine rechecks saved plans against current
inputs and state. That check does not prove that a reviewer approved a deployment.
Neither persistent provider sessions nor an S3 backend is a prerequisite.

## Decisions before implementation

- Who may plan, approve and apply for each environment? Separate untrusted PR
  code from privileged runners, credentials and deployment jobs.
- What binds the reviewed commit, executable versions, stack, target identity
  and plan to a single approval? Define expiry and invalidate stale approvals.
- Where are private artifacts kept, for how long and with what access? Keep
  credentials and raw provider settings out of public summaries and logs.
- What remains manual for adoption, replacement, unprotection and recovery?
  Decide how scheduled drift detection reports changes without applying them.

## Acceptance criteria for a future design

Demonstrate a disposable approved run and rejection of changed artifacts,
wrong targets, stale inputs, expired approvals and unauthorized callers.
Record who approved what without disclosing private inputs. Define an audit and
recovery procedure before connecting a real deployment environment.
