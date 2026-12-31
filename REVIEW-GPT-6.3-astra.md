# Fusion — IaC Engine Code Review

> **Protocol onboarding (pending review):** [Config validation](docs/configs.md), [provider handshake checks](docs/providers.md) and [optional schema discovery](PROTOCOL.md#optional-schema-discovery). No change to required v2 capabilities or backend roadmap.

> **Implementation tracker — Phases 1–4 and Phase 5 core merged. Phase 6A merged ([#7](https://github.com/jrosco/fusion/pull/7), `41ca0d0`). Phase 6B merged ([#8](https://github.com/jrosco/fusion/pull/8), `3e52792`). Phase 6C merged ([#9](https://github.com/jrosco/fusion/pull/9), `6d8181c`). Phase 6D merged ([AWS #3](https://github.com/jrosco/fusion-provider-aws/pull/3), `cb5777f`). Phase 6E merged ([example #2](https://github.com/jrosco/fusion-example/pull/2), `e04b15f`). SB-01–02 merged ([#12](https://github.com/jrosco/fusion/pull/12), `1052e0f`). SB-03–04 merged ([#13](https://github.com/jrosco/fusion/pull/13), `de44c95`). SB-05–06 merged ([#14](https://github.com/jrosco/fusion/pull/14), `5c1cdfe`). SB-07 merged ([#15](https://github.com/jrosco/fusion/pull/15), `e2a8b83`). SB-08–12 on hold.**
>
> [Phase 5 PR #5](https://github.com/jrosco/fusion/pull/5) · Merged at `273e96c` · See §11 for scope. Original findings and line numbers are historical.
>
> - **Phase 1:** Incremental checkpoints, reverse removals, drift repair, validation, backend overrides and atomic file writes.
> - **Phase 2:** Lock before refresh, exclusive file locks, Git ownership leases, fail-closed sync, private temp paths and Git-specific retention. See [STATE.md](STATE.md) for recovery after a failed push.
> - **Phase 3:** Shared executable plan and reconciliation, typed failure categories, injectable Blood provider service and explicit dependency edges. **Migration:** use `depends_on` or `tools/aws-config` for legacy AWS manifests. See [README](README.md).
> - **Phase 4:** The engine supports negotiated v1/v2, live property planning, provider outputs, guarded replacement, import and refresh, per-call timeouts and structured failures. [Wire contract](PROTOCOL.md#provider-protocol-v2) · [Recovery](STATE.md#provider-state-and-recovery-locks). AWS provider v0.9.0 now supports v2. No AWS or hosted state tests were run.
> - **Phase 4 verification:** Ubuntu WSL, Blood 0.0.25: 12 Blood tests and 51 offline integration tests passed; no lint findings.
> - **Phase 5 core verification:** Clean Ubuntu WSL export: Blood check and build, zero lint findings, 17 Blood tests and 77 offline integration tests passed. Includes file and local Git backends, actual parallel overlap, failed publication, stale source pins and saved-plan rejection. No live cloud operations.
> - **Style review:** [Blood style guide](https://github.com/anomalyco/blood/blob/9626f2a553db190f7fb5bee6fd7f8d636e3e43c6/docs/style.md) — explicit visibility, borrowed slices, `Error.Kind`, typed actions, paired JSON entries, plural test filename and lexicon linting. Preserved the `why` wire field. The CLI still uses manual UTF-8 argument parsing, not the guide’s raw-byte path model.
> - **Layout:** One `fusion` package with `cli/`, `engine/`, `state/` and `provider/` directories and sibling `*_tests.blood` files. See [source layout](README.md#source-layout).
> - **Phases 1–3 verification:** Clean staged export on Ubuntu WSL, Blood 0.0.25: check and native build passed, zero lint findings, 12 Blood tests and 25 offline integration tests passed. Tests use disposable local Git remotes and mock providers, not AWS or hosted Git state.
> - **Limits:** A crash between cloud success and checkpoint persistence can still require manual recovery. Additional state backends and CI/CD approval workflows remain separate.

**Overall assessment:** Fusion has a solid architectural foundation. The separation between the engine, configuration and provider binaries is a good design decision, and the content-addressed state model is worth keeping.

However, I found several correctness issues that could result in infrastructure being incorrectly managed, state being lost, or concurrent deployments interfering with each other.

**I would continue developing Fusion, but I would not yet trust it with production infrastructure or simultaneous deployments from multiple developers.**

I reviewed only `C:\Users\joel_\fusion-dev\fusion`, including your current uncommitted changes. I did not modify the repository, commit anything, push anything or interact with AWS.

---

## 1. Executive summary

| Area | Assessment | Priority |
|---|---|---|
| Overall architecture | 🟢 Good | Keep |
| Blood implementation | 🟢 Good foundation | Low |
| Provider architecture | 🟢 Good | Improve protocol |
| Execution engine | 🔴 Correctness issues | Critical |
| State management | 🔴 Potential state loss | Critical |
| Distributed locking | 🔴 Concurrency issues | Critical |
| Dependency management | 🟠 Incomplete | High |
| Drift detection | 🔴 Detection without reconciliation | High |
| Git backend | 🟠 Needs hardening | High |
| Configuration and CLI | 🟠 Parsing issues | Medium |
| Code organisation | 🟠 Refactoring recommended | Medium |
| Automated testing | 🟠 Insufficient coverage | High |
| Documentation | 🟡 Needs updating | Low |

### Verification performed

I built and exercised the current source in an isolated temporary directory under WSL using Blood 0.0.25.

| Check | Result |
|---|---|
| `blood check` | ✅ Passed |
| `blood build fusion.main` | ✅ Passed |
| `blood test` | ✅ 10/10 passed |
| `blood lint` | ❌ Exit code 1 |
| Offline mock provider testing | ✅ Completed |
| Live AWS testing | Not performed |
| Repository modifications | None |

The existing tests all pass, but I was able to reproduce several bugs using an offline mock provider that the existing tests do not cover.

---

# 2. Critical issues

## 🔴 C01 — Partial apply failures leave infrastructure unmanaged

**File:** `main.blood:660–676`

Fusion currently executes the provider operations and only writes the state snapshot after every operation completes successfully.

```blood
for r in desired {
    let prev: Option<str> = match find_by_id(state, r.id) {
        .Some(p) => Option.Some(p.config.clone()),
        .None => Option.None,
    }
    out.push(provider_apply(r, prev)?)
}
```

The snapshot is written afterwards.

### What happens

Imagine a deployment containing:

| Resource | Result |
|---|---|
| IAM role | Created successfully |
| S3 bucket | Created successfully |
| Bucket policy | Failed |

Fusion immediately exits when the bucket policy fails.

The IAM role and S3 bucket now exist in AWS, but Fusion has not recorded their successful creation.

### Verified

I simulated a successful first resource followed by a failing second resource.

```text
apply {"Item": {"name": "parent"}}
apply {"Item": {"name": "child"}}

fusion: provider 'mock' exited non-zero:
```

Running `fusion show dev` afterwards returned:

```text
no state yet — run `fusion apply` first
```

The state HEAD did not exist.

The same fundamental problem exists in `destroy` and `rollback`.

### Recommendation

Introduce incremental state checkpointing or a durable operation journal.

```text
Acquire lock
    ↓
Load state
    ↓
Create execution journal
    ↓
Apply resource A
    ↓
Record success
    ↓
Apply resource B
    ↓
Record success
    ↓
Apply resource C — FAILED
    ↓
Preserve partial state
    ↓
Release lock
```

A subsequent apply should know exactly which resources succeeded and which remain outstanding, with a refresh step for any operation whose outcome is uncertain.

**This is the first issue I would fix.**

---

## 🔴 C02 — State is read before acquiring the lock

**Files:**

- `main.blood:621–633`
- `main.blood:680–703`
- `main.blood:767–804`

The current apply sequence is approximately:

```text
Pull state
Read state
Compute plan
Acquire lock
Execute plan
Write state
Release lock
```

This leaves a window where another deployment can change the state after it has been read but before the lock is acquired.

### Example

```text
Developer A                  Developer B
───────────                  ───────────
Read state v1
                             Read state v1
Acquire lock
Apply changes
Write state v2
Release lock
                             Acquire lock
                             Execute plan based on v1
                             Write state v3
```

Developer B successfully obtains the lock but operates on outdated information.

The lock prevents overlapping execution in this scenario, but it does not prevent stale execution.

There is an additional problem in `rollback_run` around lines 789–792, where a state-only rollback updates HEAD without acquiring a lock at all.

### Recommendation

For mutating commands, use:

```text
Acquire lock
Pull latest state
Read state
Compute plan
Confirm
Execute
Persist state
Push state
Release lock
```

Alternatively, generate the preview before locking, then acquire the lock and verify that HEAD still matches the preview before executing.

The latter is preferable if you don't want a user confirmation prompt holding a distributed lock.

---

## 🔴 C03 — Git state synchronisation failures are treated as success

**File:** `state.blood:150–170`

Both `pull_state()` and `push_state()` catch errors, print a warning and continue.

```blood
try {
    backend_push(backend, stack)?
} catch {
    EngineError { why } => {
        let _ = std.sys.Stdio.eprintln(
            "fusion: state push skipped — $why"
        )
    },
}
```

This is particularly problematic after infrastructure has been modified.

### Example

```text
1. Fusion creates AWS resources successfully.
2. Fusion writes the local Git state.
3. Git push fails.
4. Fusion prints a warning.
5. Fusion reports that the deployment succeeded.
6. Fusion releases the distributed lock.
```

Another developer can now pull outdated remote state.

CI/CD will also interpret the successful exit code as a successful deployment.

### Recommendation

Distinguish between expected absence and actual failures.

| Condition | Expected behaviour |
|---|---|
| New stack with no remote state | Continue |
| Remote unavailable before apply | Abort |
| Authentication failure | Abort |
| State push rejected | Fail deployment |
| State push fails after cloud changes | Preserve recovery information and return non-zero |
| Unlock failure | Report explicitly |

For a shared Git backend, the remote state is part of the deployment transaction, not an optional synchronisation convenience.

---

## 🔴 C04 — Setting state retention to zero deletes the current state

**File:** `state.blood:113–130`

The retention algorithm starts pruning at HEAD when retention is zero.

Given:

```json
{
  "state_retention": 0,
  "backend": "file"
}
```

Fusion will delete the snapshot that HEAD currently references.

### Verified

My offline test successfully applied a resource:

```text
applied -> f59a956460b1e88ae76e26a6881a9851fcf0e1261c9a92ad838d9f9ab5885615
```

Immediately afterwards, `fusion show dev` returned:

```text
fusion: snapshot 'f59a956460b1e88ae76e26a6881a9851fcf0e1261c9a92ad838d9f9ab5885615' not found
```

### Recommendation

Either:

- Reject retention values below `1`.
- Define `0` as unlimited retention.

Regardless of configuration, enforce the invariant that the current HEAD snapshot can never be pruned.

---

## 🔴 C05 — Resources are removed in the wrong dependency order

**File:** `main.blood:668–672`

Your `destroy` command correctly reverses dependency order:

```blood
let ordered = order_resources(state)?
ordered.reverse()
```

However, `apply` removes resources in their original state order.

```blood
for r in state {
    if find_by_id(desired, r.id) is .None {
        out.push(provider_destroy(r)?)
    }
}
```

Rollback has the same issue around lines 814–818.

### Verified

I created two mock resources:

```text
parent
└── child
```

I then removed both from the desired configuration and ran apply.

Fusion executed:

```text
destroy {"Item": {"name": "parent"}}
destroy {"Item": {"name": "child"}}
```

The expected order is:

```text
destroy child
destroy parent
```

With real infrastructure this can produce dependency errors, particularly with IAM policies, networking resources, security groups and databases.

### Recommendation

All deletion operations should use a shared reverse dependency ordering algorithm.

Do not implement separate deletion logic for apply, destroy and rollback.

---

# 3. High-priority issues

## 🟠 H01 — Drift is detected but not repaired

**File:** `main.blood:610–628`

`plan_run()` checks whether tracked resources exist in the cloud.

```blood
for r in state {
    if !provider_exists(r)? {
        p.drift.push(r.clone())
    }
}
```

However, `apply_run()` does not perform the same check before returning early.

### Verified

I configured the mock provider to report that previously applied resources no longer existed.

Running plan returned:

```text
! drift  mock:parent (missing from cloud)
! drift  mock:child (missing from cloud)
```

Running apply immediately afterwards returned:

```text
no changes — state matches config
```

The missing resources were not recreated.

### Recommendation

Both commands should use the same planning function.

```text
Desired configuration
         +
Persisted state
         +
Observed infrastructure
         ↓
    Execution plan
```

A missing managed resource should produce an explicit `Recreate` operation.

Eventually, I would replace the provider's `exists` operation with a richer `read` or `refresh` operation so Fusion can identify changed properties as well as missing resources.

---

## 🟠 H02 — Apply executes resources that are not in the plan

**File:** `main.blood:661–667`

Once any change is detected, Fusion calls `provider_apply()` for every desired resource, including unchanged resources.

For example:

```text
100 resources managed
1 resource changed
99 resources unchanged
```

Fusion still invokes apply for all 100 resources.

Although providers receive previous configuration and may optimise internally, this creates unnecessary process launches and potentially unnecessary cloud API requests.

More importantly, the operations executed are not necessarily the operations displayed in the plan.

### Recommendation

Make the plan executable.

```blood
enum Action {
    Create,
    Update,
    Delete,
    Recreate,
    Import,
    NoOp,
}
```

The executor should consume planned operations rather than independently iterating through the desired configuration.

This would fix multiple issues simultaneously.

---

## 🟠 H03 — Duplicate resource IDs are accepted

**Files:**

- `main.blood:164–168`
- `main.blood:183–196`
- `main.blood:236–269`

`find_by_id()` returns the first matching resource, but there is no validation preventing duplicate IDs.

### Verified

I supplied two resources with the same ID.

Fusion accepted them and produced:

```text
+ mock:parent
    name: "parent"
+ mock:parent
    name: "parent"
```

The command exited successfully.

This creates ambiguity during planning, updates, dependency resolution and destruction.

### Recommendation

Add a validation stage before any provider operation.

Validate:

- Unique stack names.
- Unique resource IDs within each stack.
- Non-empty resource IDs.
- Non-empty provider names.
- Valid resource configuration.
- Existing dependency references.
- No self-dependencies.
- No dependency cycles.

Resource identity needs to be a guaranteed invariant.

---

## 🟠 H04 — Changing providers can orphan the old resource

**File:** `main.blood:183–196`

Resource matching is based exclusively on `id`.

Suppose the previous state contains:

```text
id:       storage
provider: aws/s3
```

The new configuration contains:

```text
id:       storage
provider: azure/blob
```

Fusion considers this a change rather than a replacement.

It then passes the previous AWS configuration to the Azure provider, and the old AWS resource is not scheduled for destruction.

### Recommendation

Explicitly distinguish between:

- In-place updates.
- Provider changes.
- Resource replacements.
- Resource identity changes.

A provider change should normally require a replacement or an explicit state migration.

This should be clearly visible in the plan before execution.

---

## 🟠 H05 — File backend locking is not atomic

**File:** `state_file.blood:80–89`

The implementation checks whether a lock exists and then creates it as a separate operation.

```blood
if std.sys.Fs.exists(path) ... {
    fail EngineError { ... }
}

std.sys.write_text(path, "locked") ...
```

Two processes can both check for the file before either creates it.

### Recommendation

Use an atomic exclusive-create operation or an atomic directory creation primitive, depending on what the Blood standard library exposes.

The lock should also carry ownership information:

```json
{
  "id": "unique-operation-id",
  "stack": "dev",
  "operation": "apply",
  "hostname": "workstation",
  "started_at": "timestamp"
}
```

Only the operation that acquired the lock should release it.

---

## 🟠 H06 — Git lock ownership is not enforced

**File:** `state_git.blood:179–307`

You have made a good architectural improvement by introducing dedicated lock references:

```text
refs/fusion-locks/<stack>
```

However, there are still several issues:

- The lock token is derived from the hostname rather than a unique operation.
- `git_unlock()` accepts a token but does not use it.
- Remote lock deletion does not verify that the current operation owns the lock.
- Failed remote lock lookups are treated as an absent lock.
- Lock acquisition uses a normal Git push rather than explicitly requiring an absent remote reference.
- Unlock errors are silently discarded by `unlock_quiet()`.

### Recommendation

Keep the Git ref approach, but implement explicit conditional updates:

1. Create a unique operation identity.
2. Acquire the remote lock only if no lock currently exists.
3. Store the acquired lock commit ID.
4. Release the lock only if its remote commit ID still matches.
5. Report stale or failed unlocks.

I have reviewed these paths statically; I did not perform a multi-client remote Git concurrency test.

---

## 🟠 H07 — File state writes are not atomic

**File:** `state_file.blood:34–40, 66–70`

Snapshots and HEAD are written directly to their final destinations.

```blood
std.sys.write_text("$dir/HEAD", hash)
```

An interrupted write, disk failure or unexpected process termination can leave the state pointer incomplete.

### Recommendation

Use an atomic replacement approach:

```text
Write snapshot to temporary file
Validate snapshot
Rename temporary file to final snapshot
Write HEAD.tmp
Atomically replace HEAD
```

The file backend should guarantee that a reader sees either the previous complete state or the new complete state.

Never an intermediate state.

---

## 🟠 H08 — Git backend retention does not actually prune history

**Files:**

- `state.blood:113–130`
- `state_git.blood:72–77`

The Git implementation of `git_remove_blob()` is effectively a no-op.

However, the engine still walks the historical snapshot chain when pruning.

Because previous commits remain reachable through Git commit ancestry, the historical snapshot objects remain retained.

This means:

- `state_retention` does not enforce the documented limit for Git.
- Historical state continues growing.
- Pruning becomes increasingly expensive as history grows.

### Recommendation

I would give the two backends explicitly different retention semantics.

| Backend | Recommended retention |
|---|---|
| File | Configurable snapshot retention |
| Git | Preserve Git history by default |
| Git displayed history | Configurable display depth |

Avoid rewriting Git history automatically just to enforce snapshot retention. That introduces additional coordination and recovery concerns.

---

## 🟠 H09 — Git backend temporary files are shared between operations

**File:** `state_git.blood`

The following temporary filenames are fixed:

```text
/tmp/fusion-git-hash
/tmp/fusion-git-blob
/tmp/fusion-git-tree-in
/tmp/fusion-git-lock
/tmp/fusion-git-lock-tree
```

Even when two deployments operate on completely different stacks, they can overwrite or remove each other's temporary files.

This undermines independent stack execution.

### Recommendation

Give every operation its own temporary working directory.

```text
/tmp/fusion-<operation-id>/
    snapshot.json
    tree-input
    lock.json
```

Use deferred cleanup so successful and unsuccessful operations both remove their temporary artifacts.

---

# 4. Configuration and CLI issues

## 🟠 M01 — `--state-backend file` does not work correctly

**File:** `main.blood:555–565, 865–870`

The backend selection logic currently checks:

```blood
if has_flag(args, "--state-backend") && has_flag(args, "git")
```

This does not properly associate the flag with its value.

In particular, when the configured backend is Git, an explicit `--state-backend file` override falls back to the configured Git backend.

Additionally, `nth_positional()` skips `git` but does not skip `file`.

### Verified

Running:

```bash
fusion show dev --state-backend file
```

produced:

```text
fusion: snapshot 'file' not found
```

The CLI interpreted `file` as a snapshot identifier.

### Recommendation

Replace the current set of argument helpers:

```text
has_flag()
find_flag_value()
first_positional()
nth_positional()
stack_of()
config_of()
rollback_target()
```

with a single typed CLI parser.

Blood supports derived CLI commands, which would be worth evaluating here.

The parser should produce a single validated command object containing the selected backend and command-specific arguments.

---

## 🟠 M02 — Invalid configuration silently falls back to defaults

**File:** `main.blood:492–501`

An unreadable or malformed `fusion.json` becomes:

```blood
EngineConfig {}
```

This means a project intended to use Git state could unexpectedly use local file state instead.

For an IaC tool, silently selecting another state backend is particularly undesirable.

### Recommendation

Distinguish these cases:

| Situation | Behaviour |
|---|---|
| `fusion.json` missing | Use defaults |
| Invalid JSON | Return error |
| Unknown backend | Return error |
| Invalid retention | Return error |
| File unreadable | Return error |

Use defaults for absent optional configuration, not for invalid configuration.

---

## 🟡 M03 — State schema version is written but not validated

**Files:**

- `main.blood:475–480`
- `state.blood:96–110`

Snapshots contain:

```blood
Snapshot {
    schema: 1,
    parent: ...,
    stack: ...,
}
```

However, the engine does not validate the schema version when reading the snapshot.

### Recommendation

Introduce a central snapshot decoder.

```text
decode_snapshot()
    ├── Decode JSON
    ├── Validate schema version
    ├── Migrate supported older versions
    ├── Validate resource identities
    └── Return snapshot
```

This will become increasingly important as Fusion evolves and users accumulate historical state.

---

## 🟡 M04 — An aborted deployment returns a successful exit code

**File:** `main.blood:649–658, 696–699, 797–800`

Cancelled operations return a string instead of a distinct execution result.

The dispatcher then returns `0`.

This makes it difficult for automation to distinguish between an operation that succeeded and one that never executed.

### Recommendation

Define explicit exit statuses for automation.

For example:

| Exit code | Meaning |
|---:|---|
| 0 | Success |
| 1 | Invalid command |
| 2 | Configuration error |
| 3 | State error |
| 4 | Provider failure |
| 5 | Lock conflict |
| 6 | Operation cancelled |
| 7 | Partial deployment |
| 8 | State synchronisation failure |

I would also consider a `--detailed-exitcode` option for `plan`, allowing CI to distinguish between no changes and pending changes.

---

# 5. Architectural improvements

## 5.1 Fusion is not completely provider-agnostic yet

One of the things I like most about Fusion is its opaque resource configuration design.

```blood
struct Resource {
    id: str,
    provider: str,
    config: str,
    depends_on: Vec<str> = [],
}
```

The engine does not need to know what an S3 bucket is.

However, AWS-specific knowledge is starting to enter the engine.

**File:** `main.blood:202–241`

```blood
if std.text.starts_with(value, "role:") {
    out.push(value.clone())
}
```

The engine explicitly understands IAM role references.

Other provider-specific knowledge appears in the configuration rendering and secret variant recognition code.

If this continues, adding Azure, GCP, Kubernetes or another provider will gradually turn the engine into a collection of provider-specific exceptions.

### Recommendation

Keep domain-specific knowledge in the provider or configuration model.

```text
Configuration / Provider Model
    ├── Resource definitions
    ├── Provider-specific references
    ├── Dependency extraction
    ├── Sensitive field metadata
    └── Provider-specific validation
                    │
                    ▼
             Generic manifest
                    │
                    ▼
               Fusion Engine
    ├── Dependency graph
    ├── Planning
    ├── Execution
    ├── State management
    └── Provider orchestration
```

The engine should understand a dependency relationship, but it should not need to understand the meaning of an AWS IAM role.

---

## 5.2 Introduce a proper execution plan

This is the most important architectural refactor I would recommend.

Currently, the plan is mainly used to present changes to the user.

Execution is implemented separately.

```text
Current architecture

compute_plan()
      │
      └── render_plan()

apply_run()
      │
      └── independently loops over resources
```

This separation is responsible for several of the reported bugs.

### Recommended architecture

```text
             Configuration
                   │
                   ▼
              Validation
                   │
                   ▼
            Dependency graph
                   │
                   ▼
State ────────► Planner ◄──────── Provider refresh
                   │
                   ▼
             Execution plan
              /          \
             ▼            ▼
         Renderer      Executor
                           │
                           ▼
                      Checkpoint
                           │
                           ▼
                        Backend
```

A conceptual Blood model could look like:

```blood
enum Action {
    Create,
    Update,
    Delete,
    Replace,
    Recreate,
    Import,
    NoOp,
}

struct Operation {
    action: Action,
    before: Option<Resource>,
    after: Option<Resource>,
}

struct ExecutionPlan {
    stack: str,
    base_snapshot: str,
    operations: Vec<Operation>,
}
```

The fundamental rule should be:

> Fusion executes exactly the operations shown in the approved plan.

This would also make future features such as saved plans, CI approvals, selective execution and parallel execution significantly easier.

---

## 5.3 Unify apply, destroy and rollback

Currently, these commands contain similar but separate execution paths:

| Function | Responsibility |
|---|---|
| `apply_run()` | Reconcile configuration |
| `destroy_run()` | Remove resources |
| `rollback_run()` | Reconcile historical configuration |

Conceptually, they are all the same operation with different target states.

| Command | Current state | Target state |
|---|---|---|
| Apply | Current snapshot | Desired configuration |
| Destroy | Current snapshot | Empty configuration |
| Rollback | Current snapshot | Historical snapshot |

### Recommendation

Introduce a shared reconciliation engine.

```text
apply ──────► Desired configuration ──┐
                                     │
destroy ────► Empty configuration ────┼──► reconcile()
                                     │
rollback ───► Historical snapshot ────┘
```

This would centralise:

- Lock acquisition.
- State refresh.
- Dependency ordering.
- Plan creation.
- Confirmation.
- Provider execution.
- Checkpointing.
- Failure handling.
- State publication.
- Lock release.

It would eliminate a substantial amount of duplicated logic and prevent fixes to one command being forgotten in another.

---

# 6. Provider protocol improvements

The subprocess plugin architecture is a good decision. I would retain it.

It gives Fusion the potential to support providers written in Blood, Go, Rust, Python or other languages without embedding those runtimes in the engine.

However, the protocol should evolve before too many providers depend upon it.

## Current operations

```text
exists
apply
destroy
```

## Recommended operations

| Operation | Purpose |
|---|---|
| `metadata` | Provider version and capabilities |
| `validate` | Validate provider configuration |
| `read` | Retrieve observed resource state |
| `plan` | Determine provider-specific changes |
| `apply` | Create or update a resource |
| `destroy` | Remove a resource |
| `import` | Retrieve existing resource configuration |

Additional improvements:

- Version the provider protocol.
- Return structured error codes.
- Distinguish retryable and permanent failures.
- Introduce operation timeouts.
- Support provider-returned resource attributes.
- Persist the actual provider resource identifier.
- Require explicit success responses.

The last point matters because the current response structure defaults to success:

```blood
struct Resp {
    ok: bool = true,
    exists: bool = false,
    output: str = "",
    why: str = "",
}
```

An incomplete response should not be interpreted as a successful infrastructure operation.

### Resource outputs

Currently Fusion stores the requested configuration rather than a complete representation of what the provider created.

Eventually, you will need to support resources with generated identifiers and attributes:

```text
VPC ID
Subnet ID
IAM role ARN
Database endpoint
Load balancer DNS name
```

These should be stored separately from the desired configuration.

That distinction is essential for implementing meaningful cross-resource references.

### 6.1 Provider sessions — reducing repeated process startup

The [provider sessions plan](docs/provider-sessions.md) (PS workstream) proposes an optional `session-v1` transport that keeps one provider subprocess alive per CLI invocation, reusing it for multiple operations instead of spawning a new process per call.

**Key design decisions (not yet implemented):**
- Keeps resource protocol v2 unchanged; adds `v2 serve` as an optional transport
- Mode gated: `off` (default), `auto`, `required` — never silently degrade
- One request in flight per process; no multiplexing
- No daemon, network listener, gRPC, or state schema changes
- **Decision gate:** deliver PS-01 (benchmark) and PS-02 (metadata cache) first. Measure the residual startup cost before building a session pool (PS-03+)

**Performance motivation (one sample, 10 lightweight offline resources):**

| Command | Metadata | Read | Plan | Apply | Processes | Wall time |
|---|---:|---:|---:|---:|---:|---:|
| Initial plan | 10 | 10 | 10 | 0 | 30 | 0.695s |
| Initial apply | 10 | 10 | 10 | 10 | 40 | 0.849s |
| Unchanged plan | 10 | 10 | 10 | 0 | 30 | 0.634s |

With a metadata cache (PS-02), the same workload drops from 70 to 52 process starts. Sessions would reduce further but require proving transport correctness (PS-04–PS-07) before enabling in deployments.

**Recovery semantics:** a crashed or timed-out session mid-write is treated as uncertain — the engine stops subsequent waves, retains the lock, and requires inspection. A successful reply followed by idle exit is checkpointed exactly once. Session termination never undoes cloud side effects.

The plan is independent of state backends (SB-08–SB-12 remain paused) and CI/CD approval workflows. See `docs/provider-sessions.md` for the full implementation sequence (PS-01 through PS-11) with acceptance gates.

---

# 7. Necessary code refactoring

## Current layout

| File | Lines | Responsibility |
|---|---:|---|
| `main.blood` | 1,088 | Almost everything |
| `state.blood` | 182 | Backend dispatch and snapshot management |
| `state_file.blood` | 94 | File backend |
| `state_git.blood` | 336 | Git backend |

The separation of the state backends is already a good start.

The main problem is `main.blood`. It currently handles:

- Data models.
- CLI parsing.
- Plugin installation.
- Provider discovery.
- Provider execution.
- Planning.
- Dependency resolution.
- JSON differencing.
- Output rendering.
- Engine configuration.
- Apply.
- Destroy.
- Rollback.
- State inspection.
- Unit tests.

That is too many responsibilities for one file.

## Recommended layout

I would keep everything in the existing Blood package initially.

```text
fusion/
├── package.blood
│
├── main.blood                 # Entry point
├── cli.blood                  # Argument parsing and dispatch
├── config.blood               # fusion.json
├── model.blood                # Shared engine types
├── errors.blood               # Typed engine errors
│
├── validation.blood           # Stack and resource validation
├── graph.blood                # Dependencies and ordering
├── planner.blood              # Execution plan generation
├── executor.blood             # Shared reconciliation
├── journal.blood              # Partial execution recovery
│
├── provider.blood             # Provider protocol and invocation
├── plugin.blood               # Installation and discovery
│
├── diff.blood                 # Structural JSON comparison
├── render.blood               # Human-readable output
│
├── state.blood                # Snapshot management
├── state_file.blood           # File implementation
├── state_git.blood            # Git implementation
├── locking.blood              # Lock lifecycle
│
├── planner_test.blood
├── graph_test.blood
├── executor_test.blood
├── state_test.blood
├── cli_test.blood
│
├── README.md
├── PROTOCOL.md
└── STATE.md
```

Blood's shared package namespace makes this relatively straightforward without introducing new package dependencies.

I would not introduce a multi-package workspace for the engine yet. The additional complexity is not justified at its current size.

---

## 7.1 Use Blood's typed effects more extensively

Fusion is already benefiting from Blood's capabilities:

```blood
needs {
    std.sys.Fs,
    std.sys.Env,
    std.sys.Process,
    std.sys.Stdio,
}
```

However, much of the application logic still directly depends on operating system capabilities.

I would consider introducing domain-level services for:

```text
StateStore
ProviderClient
LockManager
Confirmation
```

Conceptually:

```blood
service ProviderClient {
    fn exists(r: Resource) -> bool fails { ProviderError }

    fn apply(
        r: Resource,
        previous: Option<str>
    ) -> str fails { ProviderError }

    fn destroy(r: Resource) -> str fails { ProviderError }
}
```

With implementations such as:

```text
ProviderClient.Process
ProviderClient.Mock

StateStore.File
StateStore.Git
StateStore.Memory
```

This would let you test the executor without running binaries or connecting to AWS.

It is also an opportunity to make Fusion feel like a tool designed specifically around Blood's strengths rather than simply an IaC engine implemented in Blood.

I would evaluate this incrementally rather than replacing all the existing backend dispatch code at once.

---

## 7.2 Replace string-based errors with structured errors

Currently:

```blood
struct EngineError {
    why: str,
}
```

Most failures are reduced to a human-readable string.

Blood's typed failures give you a better alternative.

For example:

```blood
enum EngineError {
    InvalidConfiguration { detail: str },
    DuplicateResource { id: str },
    MissingDependency { id: str, dependency: str },
    DependencyCycle { detail: str },
    StateNotFound { stack: str },
    StateConflict { stack: str },
    LockConflict { stack: str },
    ProviderFailure { provider: str, detail: str },
    PartialApply { detail: str },
    SyncFailure { detail: str },
}
```

This would make it easier to:

- Return meaningful exit codes.
- Implement retry policies.
- Provide consistent CLI messages.
- Handle recoverable failures.
- Test specific failure conditions.
- Produce machine-readable diagnostics.

---

# 8. Performance and scalability

These are not the most urgent problems, but they are worth addressing before Fusion starts managing larger stacks.

| Current implementation | Improvement |
|---|---|
| Linear `find_by_id()` searches | Indexed resource lookup |
| Repeated resource cloning | Borrow where possible |
| Repeated dependency scans | Graph-based topological ordering |
| Plugin manifest loaded for every operation | Load once per command |
| JSON parsed repeatedly | Parse once per planning stage |
| Provider process per operation | Optional persistent provider sessions later |
| Sequential independent resources | Bounded parallel execution later |
| Raw JSON string equality | Structural JSON comparison |
| Full Git history traversal | Backend-specific retention policy |

### Dependency algorithm

`order_resources()` repeatedly scans the remaining resources and performs linear lookups to determine whether dependencies have been satisfied.

This is acceptable for small stacks, but it will become increasingly expensive for large dependency chains.

I would eventually use a dependency graph with:

- Resource ID index.
- Dependency counts.
- Dependent resource lists.
- A ready queue.
- Cycle reporting that identifies involved resources.

This would also create the foundation for parallel execution.

**Do not introduce parallel execution until locking, checkpointing and failure recovery are reliable.**

---

# 9. Testing recommendations

The existing ten unit tests are useful. They cover planning, diff rendering, basic CLI behaviour, dependency ordering and retention.

However, the most important parts of an IaC engine are its failure paths, and those currently have little automated coverage.

## Tests I would add first

| Test | Priority |
|---|---|
| Failed second resource preserves first resource state | Critical |
| Failed destroy preserves remaining resources | Critical |
| Failed rollback preserves progress | Critical |
| Retention zero cannot delete HEAD | Critical |
| Concurrent apply cannot use stale state | Critical |
| Failed Git push returns non-zero | Critical |
| Apply deletes dependents first | Critical |
| Rollback deletes dependents first | Critical |
| Missing resource is recreated | High |
| Unchanged resources are not applied | High |
| Duplicate IDs are rejected | High |
| Provider change requires replacement | High |
| Explicit file backend overrides Git | High |
| Invalid configuration fails explicitly | High |
| State schema mismatch is rejected | High |
| Malformed provider response is rejected | High |
| Cancelled apply does not modify state | Medium |
| Cyclic dependency identifies involved resources | Medium |
| Git state is readable from a fresh clone | High |
| Concurrent Git lock acquisition has one winner | Critical |

I recommend three levels of testing:

```text
Unit tests
    Pure planner, graph, diff and validation

Integration tests
    Mock providers and isolated file/Git backends

Acceptance tests
    Real cloud providers in explicitly approved test environments
```

Most development should be possible entirely offline.

---

# 10. Documentation improvements

There are discrepancies between the implementation and documentation.

For example:

- `STATE.md` still describes optimistic Git locking rather than the newer dedicated lock references.
- Git retention is documented more strongly than the implementation provides.
- Some README command examples do not match the current stack argument requirements.
- Rollback is described as a pointer movement, whereas the implementation also reconciles infrastructure.
- The distinction between desired state and observed infrastructure is not clearly defined.

I would add the following documents eventually:

```text
ARCHITECTURE.md
PROTOCOL.md
STATE.md
RECOVERY.md
CONTRIBUTING.md
```

`RECOVERY.md` is particularly important for an IaC tool. Users need to know what to do when a deployment is interrupted or state publication fails.

---

# 11. Recommended development roadmap

I would address these in separate, focused changes rather than attempting one large rewrite.

## Phase 1 — Correctness and reliability

**Do this before adding more AWS resources.**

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

See [usage](README.md#review-and-apply-a-saved-plan), [plan and manifest formats](PROTOCOL.md) and [state migration and recovery](STATE.md). Saved plans are local and verified by reference, not standalone CI approval artifacts. Lifecycle scope is `prevent_destroy` and `retain_on_delete`. Cross-stack references consume previously recorded public outputs; they do not deploy the source stack. Execution stays serial unless `--parallelism` is requested.

- [x] Saved execution plans.
- [x] JSON plan output.
- [x] Resource lifecycle rules.
- [x] Bounded parallel execution.
- [x] Cross-stack references.

### Separate feature plans

These three workstreams have their own plans and acceptance criteria. None is required to complete the Phase 5 core engine checklist.

| Workstream | Scope | Local plan in `.hermes/plans/` |
| --- | --- | --- |
| Additional state backends | Backend plugin protocol, state migration, S3 locking and storage compatibility (5C, 5D, 5H). | `2026-12-31_105153-fusion-pluggable-state-backends-feature-plan.md` |
| CI/CD approval workflows | Approved-plan execution, deployment policies, GitHub Actions, AWS OIDC and audit history (5F). | `2026-12-30_101518-fusion-phase-5f-cicd-approval-workflows-feature-plan.md` |
| Provider sessions | Optional `session-v1` transport to reduce repeated process startup (PS-01–PS-11). | `docs/provider-sessions.md` (committed to repo) |

The provider sessions plan proposes keeping one provider subprocess alive per CLI invocation instead of spawning per call. It is gated: PS-01 (benchmark) and PS-02 (metadata cache) must deliver measured evidence before any session pool work (PS-03+) begins. Sessions do not change resource protocol v2, state schema 3, or the backend protocol.

#### Pluggable state backends — SB-01–07 merged; SB-08–12 on hold

- [x] SB-01: [v1 specification](BACKEND_PROTOCOL.md), identity and history boundaries, and Blood ↔ Python transport probe (1 MiB, backpressure, failure and timeout).
- [x] SB-02: independent `fusion_backend_protocol` SDK (`caps: []`), negotiation and request-bound reply validation. Python vectors exercise every operation without the engine.
- [x] SB-03: separate backend registry, v1 negotiation, executable digest checks and named profiles. `init` selects a validated profile without creating a stack.
- [x] SB-04: [experimental adapter](STATE.md#experimental-external-backends), explicit stack initialization, conditional publication and disposable SQLite fixture. Offline cases cover serial checkpoints, rollback, failed acknowledgements, changed binaries, corrupt blobs and frame limits.
- [x] SB-05: [conditional publication conformance](tests/backend_contract.py), competing CLI clients, parallel checkpointing and recovery precedence on mixed failures. Tested with disposable SQLite only.
- [x] SB-06: external saved plans bind namespace, adapter digest, effective settings, base and producer heads. Rechecked after interactive approval; lock revisions excluded.
- [x] SB-07: [dependency-aware transfer](STATE.md#moving-state-between-backends-sb-07). File, local Git and disposable SQLite tested in both directions. Preview, exact historical pins, journalled resume, stale-plan rejection and manual cutover. External inventories require operator attestation. Pruned or untranslatable chains are refused, not silently shortened.

**Paused after SB-07 for hands-on testing.** Resume only on explicit request.
File and Git remain built in. External storage is experimental; use disposable
state. The [offline transfer suite](tests/backend_transfer.py) exercises the
merged features without running a real application or accessing AWS.

- [ ] SB-08 — Amazon S3 backend. Confirm language and repository before implementation. Test conditional writes, conflicts, access denial, lost acknowledgements and recovery offline. Live qualification requires separate approval.
- [ ] SB-09 — State export, import and recovery. Protect private bundles against overwrite, verify scope and graph before restore, require a stopped writer and matching owner/revision for manual unlock, and start with report-only pruning.
- [ ] SB-10 — MinIO and Cloudflare R2. Qualify each separately against the backend conformance suite; require native conditional writes.
- [ ] SB-11 — HTTP backend. Require atomic ownership checks and conditional publication, not just object storage.
- [ ] SB-12 — PostgreSQL backend. Test transaction isolation, competing writers and lost connections against the same contract.

The CI/CD plan builds on the core engine’s saved plans, JSON output and lifecycle rules. It does not require the S3 backend if suitable private state storage is already available.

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

Normal operations still require schema 3. See [state upgrade guidance](STATE.md#schema-2-to-3).

### 6B — Share configuration models (`fusion`)

- [x] Convert to a Blood workspace. Verify independent package imports and CLI builds; update build instructions, lint entry points and `AGENTS.md`.
- [x] Define `Resource`, `Options`, `Lifecycle`, `Stack`, stack construction and manifest emission in core. Keep provider payloads opaque. A config program must not need the engine or a cloud client to compile.
- [x] Compose `depends_on` with either `prevent_destroy` or `retain_on_delete`. Reject both guards together. The engine must enforce persisted protection on removal, replacement and rollback; clearing it requires a separate `apply --allow-unprotect`.
- [x] Decode the shared declarations in the engine. Keep snapshots, source pins, observed outputs, protocol selections and execution plans internal, not writable by configuration.
- [x] Define typed `StackOutput` references. Test literal and referenced inputs, including nested fields, missing outputs, cycles and stale source revisions.

The [`fusion` SDK](core/) and [standalone consumer](tests/sdk/main.blood) share
only the manifest contract with the engine. Build the CLI with `blood build
fusion_engine.main -o ./fusion`. AWS and application migrations remain separate.

### 6C — Share provider protocol types (`fusion`)

- [x] Extract capabilities, negotiation, operation requests, responses, generated attributes and structured errors into `fusion_protocol` without introducing cloud dependencies.
- [x] Use the same types in the engine and a minimal test provider. Test encoding in both directions, invalid responses, retryable reads and uncertain writes.
- [x] Publish a tested Fusion revision for downstream packages. Verify a clean consumer can resolve both SDK packages without importing CLI code.

Tested [review revision `8974cb6`](https://github.com/jrosco/fusion/commit/8974cb648bcace10736fcb3cf546431588731213)
with Blood 0.0.25 in Ubuntu WSL. Clean export: compiler and build passed, zero
lint findings or dead definitions, 25 Blood and 88 offline tests passed. A clean
external provider resolved both Git dependencies at that revision (`core/` and
`protocol/`) and built without the engine. See [SDK imports](PROTOCOL.md#blood-provider-sdk).
Use a merged revision for the AWS migration.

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

**Completion criteria:** Land separately reviewable changes in dependency order (6A–6C → 6D → 6E). Record the tested revisions and clean-build, lint, Blood and offline integration results for each repository. Verify file and local Git state, partial failure recovery and stale-plan rejection. No live infrastructure is required. Additional state backends and CI/CD approvals remain separate feature plans.

---

# 12. What I would keep

Despite the issues above, there are several design decisions I would deliberately retain.

| Design decision | Reason |
|---|---|
| Blood as the implementation language | Typed effects and explicit failures suit infrastructure orchestration |
| Configuration as compiled programs | Strong differentiation from declarative-only IaC tools |
| Standalone provider binaries | Language independence and clean separation |
| Opaque resource configuration | Keeps the engine independent of cloud schemas |
| Content-addressed snapshots | Useful history and reproducibility |
| File state backend | Simple local development |
| Git state backend | Interesting alternative to dedicated state infrastructure |
| Explicit dependency relationships | Foundation for deterministic execution |
| Import confirmation | Avoids unintended resource adoption |
| Separate engine and provider repositories | Independent development and release cycles |

---

# Final verdict

**Fusion needs targeted refactoring, not a rewrite.**

The biggest architectural weakness is that the planner, executor and state manager do not yet operate as a single coordinated system.

If I were maintaining this project, my immediate priorities would be:

1. **Guarantee that successful infrastructure changes are never forgotten after a failure.**
2. **Guarantee that deployments operate against the correct state.**
3. **Guarantee that Fusion executes exactly what it planned.**
4. **Consolidate apply, destroy and rollback into one reconciliation engine.**
5. **Use Blood's typed effects to make the entire execution engine testable offline.**

Once those foundations are established, Fusion will be in a much better position to grow into a serious Terraform/CDK alternative without accumulating architectural debt.

**I recommend pausing new provider features temporarily and treating the next development milestone as an engine reliability and refactoring release.**

No changes have been made to your source code.
