# Delivered work and original review findings

[Current tracker](../../REVIEW-GPT-6.3-astra.md) · [Historical report](original-review.md)

These are historical milestones. Test counts below belong to their stated
revisions, not the latest build. A merged change is not production qualification.

## Original findings

| Review IDs | What changed | Where to check today |
| --- | --- | --- |
| C01–C02 | Checkpoint partial progress; acquire the mutation lock before reading authoritative state. A crash before persistence can still require recovery. | [Executor](../../engine/execution/executor.blood), [checkpoint writer](../../engine/execution/parallel.blood) |
| C03, H06, H09 | Git synchronization, ownership checks and private temporary files. | [Git state](../../engine/state/git.blood) |
| C04, H08 | Reject zero retention. File pruning and reachable Git history have different policies by design. | [State](../../STATE.md#file-backend-default) |
| C05, H01–H04 | Explicit dependencies, reverse removal, live-property planning, duplicate-ID validation and rejection of implicit provider changes. | [Graph](../../engine/execution/graph.blood), [planner](../../engine/execution/planner.blood) |
| H05, H07 | Exclusive File locks and atomic state writes. | [Locking](../../engine/state/locking.blood), [File state](../../engine/state/file.blood) |
| M01–M04 | Backend overrides, invalid settings, schema checks and cancellation handling. | [CLI](../../engine/cli/arguments.blood), [state validation](../../engine/state/backend.blood), [offline tests](../../tests/offline.py) |

## Merge record

| Work | Reviewed outcome |
| --- | --- |
| Phases 1–3 | [#2](https://github.com/jrosco/fusion/pull/2) `4c5cd46` |
| Phase 4 and nested redaction | [#3](https://github.com/jrosco/fusion/pull/3) `ce90001`, [#4](https://github.com/jrosco/fusion/pull/4) `763a8e8`. Phase 6A later removed v1. |
| Phase 5 core | [#5](https://github.com/jrosco/fusion/pull/5) `273e96c`. CI/CD approvals were not included. |
| Phase 6A–C | [#7](https://github.com/jrosco/fusion/pull/7) `41ca0d0`, [#8](https://github.com/jrosco/fusion/pull/8) `3e52792`, [#9](https://github.com/jrosco/fusion/pull/9) `6d8181c` |
| Phase 6D–E | [AWS #3](https://github.com/jrosco/fusion-provider-aws/pull/3) `cb5777f`, [example #2](https://github.com/jrosco/fusion-example/pull/2) `e04b15f` |
| State backends | [SB-01–07 and the paused backlog](../state-backends.md) |
| Protocol onboarding | [#17](https://github.com/jrosco/fusion/pull/17) `7519f04`. See [config validation](../../docs/configs.md), [provider checks](../../docs/providers.md) and [schema discovery](../../PROTOCOL.md#optional-schema-discovery). |

## Recorded checks

> - **Phases 1–3 verification:** Clean staged export on Ubuntu WSL, Blood 0.0.25: check and native build passed, zero lint findings, 12 Blood tests and 25 offline integration tests passed. Tests use disposable local Git remotes and mock providers, not AWS or hosted Git state.
> - **Phase 4 verification:** Ubuntu WSL, Blood 0.0.25: 12 Blood tests and 51 offline integration tests passed; no lint findings.
> - **Phase 5 core verification:** Clean Ubuntu WSL export: Blood check and build, zero lint findings, 17 Blood tests and 77 offline integration tests passed. Includes file and local Git backends, actual parallel overlap, failed publication, stale source pins and saved-plan rejection. No live cloud operations.
> - **Style review:** [Blood style guide](https://github.com/anomalyco/blood/blob/9626f2a553db190f7fb5bee6fd7f8d636e3e43c6/docs/style.md) — explicit visibility, borrowed slices, `Error.Kind`, typed actions, paired JSON entries, plural test filename and lexicon linting. Preserved the `why` wire field. The CLI still uses manual UTF-8 argument parsing, not the guide’s raw-byte path model.

## Phase 1 — Correctness and reliability

- [x] Preserve partial execution state.
- [x] Prevent retention from deleting HEAD.
- [x] Fix dependency deletion ordering.
- [x] Fix drift reconciliation.
- [x] Reject duplicate resource IDs.
- [x] Fix backend CLI parsing.
- [x] Reject invalid engine configuration.
- [x] Make file state writes atomic.
- [x] Add regression tests for each issue.

## Phase 2 — State coordination

- [x] Refactor lock lifecycle.
- [x] Read authoritative state under lock.
- [x] Enforce Git lock ownership.
- [x] Handle Git synchronisation failures correctly.
- [x] Isolate temporary working files.
- [x] Define Git-specific retention behaviour.
- [x] Add concurrent deployment integration tests.

## Phase 3 — Engine refactoring

- [x] Split `main.blood` into focused files.
- [x] Introduce an executable plan.
- [x] Unify apply, destroy and rollback.
- [x] Introduce structured error types.
- [x] Move provider-specific dependency inference outside the engine.
- [x] Introduce testable provider abstractions.

## Phase 4 — Provider protocol v2

- [x] Protocol version negotiation.
- [x] Resource refresh.
- [x] Provider-generated outputs.
- [x] Explicit replacement semantics.
- [x] Resource imports.
- [x] Timeouts and structured provider failures.

## Phase 5 — Advanced functionality

### Core engine checklist

See [usage](../../README.md#review-and-apply-a-saved-plan), [plan and manifest formats](../../PROTOCOL.md) and [state migration and recovery](../../STATE.md). Saved plans are local and verified by reference, not standalone CI approval artifacts. Lifecycle scope is `prevent_destroy` and `retain_on_delete`. Cross-stack references consume previously recorded public outputs; they do not deploy the source stack. Execution stays serial unless `--parallelism` is requested.

- [x] Saved execution plans.
- [x] JSON plan output.
- [x] Resource lifecycle rules.
- [x] Bounded parallel execution.
- [x] Cross-stack references.

## Phase 6 — Architecture and SDK standardisation

**6A–6E merged.** Define resource management once in Fusion. Providers define cloud resources and translate them to API calls. An application should be able to put resources from different providers in one stack and give any of them dependencies and deletion protection without learning provider-specific helpers.

**Pre-1.0 policy:** Breaking changes are acceptable. Update the engine, AWS provider and example together rather than maintaining deprecated helpers, compatibility adapters or historical binaries. Version the contracts and reject unsupported input before mutation. Never treat unreadable or incompatible state as an empty stack, discard a stored guard silently or reset a user’s state during an upgrade.

| Package in `jrosco/fusion` | Consumers | Owns |
| --- | --- | --- |
| `core/` → `fusion` | Config programs, provider models, engine | Public resource declarations, options, stacks and manifest encoding |
| `protocol/` → `fusion_protocol` | Engine and provider executables | Version negotiation, requests, responses and diagnostics |
| `engine/` → `fusion_engine` | CLI users (binary remains `fusion`) | Planning, guard enforcement, execution, locks, state and recovery |

### 6A — Simplify the engine (`fusion`)

- [x] Require provider protocol v2. Remove v1 dispatch and fallback; retain negotiation and report unsupported versions clearly.
- [x] Write schema 3 for every new snapshot, including empty stacks. Define the supported read versions explicitly and reject unsupported snapshots with recovery guidance.
- [x] Replace legacy success fixtures with v2 fixtures and rejection tests. Verify failed negotiation or state decoding causes no provider mutations or state replacement.
- [x] Add `state version` and explicit `state migrate` with `--dry-run` for schema 2 snapshots containing only v2 resources. Verify file and Git history, no provider calls, repeat runs, contention and publication recovery.

Normal operations still require schema 3. See [state upgrade guidance](../../STATE.md#schema-2-to-3).

### 6B — Share configuration models (`fusion`)

- [x] Convert to a Blood workspace. Verify independent package imports and CLI builds; update build instructions, lint entry points and `AGENTS.md`.
- [x] Define `Resource`, `Options`, `Lifecycle`, `Stack`, stack construction and manifest emission in core. Keep provider payloads opaque. A config program must not need the engine or a cloud client to compile.
- [x] Compose `depends_on` with either `prevent_destroy` or `retain_on_delete`. Reject both guards together. The engine must enforce persisted protection on removal, replacement and rollback; clearing it requires a separate `apply --allow-unprotect`.
- [x] Decode the shared declarations in the engine. Keep snapshots, source pins, observed outputs, protocol selections and execution plans internal, not writable by configuration.
- [x] Define typed `StackOutput` references. Test literal and referenced inputs, including nested fields, missing outputs, cycles and stale source revisions.

The [`fusion` SDK](../../core/) and [standalone consumer](../../tests/sdk/main.blood) share
only the manifest contract with the engine. Build the CLI with `blood build
fusion_engine.main -o ./fusion`. AWS and application migrations landed in their own repositories.

### 6C — Share provider protocol types (`fusion`)

- [x] Extract capabilities, negotiation, operation requests, responses, generated attributes and structured errors into `fusion_protocol` without introducing cloud dependencies.
- [x] Use the same types in the engine and a minimal test provider. Test encoding in both directions, invalid responses, retryable reads and uncertain writes.
- [x] Publish a tested Fusion revision for downstream packages. Verify a clean consumer can resolve both SDK packages without importing CLI code.

Tested [review revision `8974cb6`](https://github.com/jrosco/fusion/commit/8974cb648bcace10736fcb3cf546431588731213)
with Blood 0.0.25 in Ubuntu WSL. Clean export: compiler and build passed, zero
lint findings or dead definitions, 25 Blood and 88 offline tests passed. A clean
external provider resolved both Git dependencies at that revision (`core/` and
`protocol/`) and built without the engine. See [SDK imports](../../PROTOCOL.md#blood-provider-sdk).
The AWS migration used merged revision `6d8181c`.

### 6D — Migrate AWS (`fusion-provider-aws`)

- [x] Pin the Fusion SDK revision. Rename the public `model` namespace to `aws`; return shared resources instead of maintaining separate stamps, stacks and lifecycle helpers.
- [x] Keep S3 object lifecycle rules, IAM policies and AWS API handling in AWS. Test that protecting a bucket does not change its expiration policy or logical ID.
- [x] Move S3 and IAM executables to the shared protocol package. Build and run offline provider contract tests before tagging the AWS revision for the example.

[AWS provider PR #3](https://github.com/jrosco/fusion-provider-aws/pull/3) (`8c33f97`)
pins both SDKs to the merged Fusion revision `6d8181c`. Clean Ubuntu WSL
export with Blood 0.0.25: 39 tests passed; the S3 and IAM binaries built and
negotiated v2 with Fusion. Offline checks covered invalid requests, plan actions
and missing credentials. Lint reported four parameter-order advisories in the
existing AWS helpers. A standalone consumer resolved both repositories by Git
revision and verified the generated IDs, dependency, guards and 30-day S3 rule.
No live AWS operations. AWS `v0.12.0` points to the merged revision `cb5777f`.

### 6E — Demonstrate the public API (`fusion-example`)

- [x] Pin matching `fusion` and `aws` packages. Show a protected bucket with an explicit role dependency, a retained resource and a normal resource.
- [x] Document the two-step unprotect workflow and demonstrate cross-stack outputs, JSON reports, saved-plan verification and bounded parallel execution.
- [x] Run the compiled example against isolated mock providers. Verify protected removal fails, retention skips provider deletion, dependency order holds and a second unchanged apply plans no mutations.

[Example PR #2](https://github.com/jrosco/fusion-example/pull/2) (`15bad3c`)
pins Fusion Core `6d8181c` and AWS `v0.12.0`. The `lifecycle` stack combines a
role dependency with bucket protection, retention and normal deletion. The
`reports` stack consumes the recorded `dev` bucket ARN. The README explains
saved plans, bounded execution and the separate apply required to clear a guard.

Verified a clean export with Blood 0.0.25 in Ubuntu WSL against Fusion `fcf1c7e`:
engine and config builds passed, no lint findings or dead definitions, two Blood
tests and five offline scenarios passed. The tests used isolated mock providers,
file and local Git backends, and exercised partial recovery, stale plans and
no-op reapply. No live AWS or hosted state operations.

**Original completion criteria:** Land separately reviewable changes in dependency order (6A–6C → 6D → 6E). Record the tested revisions and clean-build, lint, Blood and offline integration results for each repository. Verify file and local Git state, partial failure recovery and stale-plan rejection. No live infrastructure is required. Additional state backends and CI/CD approvals remain separate feature plans.
