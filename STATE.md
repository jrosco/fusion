# State Backend

File and Git are built in. [External adapters](#experimental-external-backends) require explicit opt-in.

Fusion state is **content-addressed**: every apply writes a snapshot blob whose filename is its hash, and a `HEAD` pointer records the current tip. The engine supports two built-in backends controlled by `--state-backend`.

## Built-in architecture

```
                   fusion apply dev
                        │
               ┌────────▼────────┐
               │ backend.blood    │  dispatch: read_head / write_snapshot / prune_history
               │  StateBackend    │  File / Git dispatch
               └───┬──────────┬──┘
          ┌────────▼──┐  ┌────▼─────────┐
          │ file       │  │ git          │
          │ flat files │  │ git objects  │
          └────────────┘  └──────────────┘
```

Each snapshot is a JSON object:

```json
{
  "schema": 3,
  "parent": "<previous-hash-or-empty>",
  "stack": [ { "id": "role:app", "provider": "aws/iam", "protocol": 2, "config": "…" }, … ]
}
```

The `parent` field forms an immutable chain — every apply links to the previous state, making rollback a single pointer move.

## Configuring the Backend

The backend is persisted in `fusion.json` beside your config. Choose it once and every
command reads it from there — no flag needed.

```bash
fusion init           # show the current backend and retention settings
fusion init git       # persist: store state as git objects under refs/fusion/<stack>
fusion init file      # persist: store state as flat files under .fusion-state/<stack>/
```

You can also use the flag form:

```bash
fusion init --state-backend git
fusion init --state-backend file
```

The `--state-backend <backend>` CLI flag selects storage for state operations and **overrides** the
persisted value for a single run without changing `fusion.json`:

```bash
fusion plan dev --state-backend git   # use git this once, don't touch fusion.json
```

### `fusion.json`

Minimal built-in settings (both optional):

```json
{
  "state_retention": 10,
  "backend": "file"
}
```

| Field | Default | Description |
|-------|---------|-------------|
| `backend` | `"file"` | `"file"`, `"git"` or a named external profile |
| `state_retention` | `10` | How many snapshots to keep before pruning |

## Experimental external backends

**Disposable tests only (Linux/WSL).** Registration and validation execute trusted
local binaries. Use stable absolute paths and a private HOME, not an untrusted
checkout. Backends inherit the process environment; never give the fixture
production credentials. Install records a path and digest, not a copy or a
signature. Reinstall after reviewing a changed executable. Protect the executable
and registry against modification; verification on selection is not sandboxing.

Run `python3 tests/offline.py -k backend_` from the workspace to exercise the
compiled CLI, mock resource provider and [SQLite test backend](tests/backend_fixture.py)
in temporary homes. No daemon, installed CLI or live resources needed.

For manual checks **in an empty disposable project with an isolated HOME**,
place this in `fusion.json` (replace the root with an absolute scratch directory):

```json
{
  "backend": "file",
  "backends": {
    "lab": {"type": "local", "config": {"root": "/absolute/scratch/storage"}}
  }
}
```

```sh
# Use a private executable copy of tests/backend_fixture.py.
fusion backend install local /absolute/scratch/backend_fixture.py
fusion backend list
fusion backend info local
fusion backend validate lab
export FUSION_EXPERIMENTAL_BACKENDS=1
fusion backend init lab dev
fusion backend status lab dev
fusion init lab
fusion init file
fusion backend status lab dev
```

- Registration negotiates [backend v1](BACKEND_PROTOCOL.md) before replacing
  an entry in `$HOME/.fusion/backends/manifest.json`. `list` and `info` return
  registry JSON. They do not contact storage. `validate` checks a named profile
  and obtains its storage identity without creating a stack. `status` reads the
  selected stack's control record, not its contents. Both may access storage.
- Profile and type names use lowercase ASCII letters, digits, `_` and `-`, no
  leading hyphen. `file` and `git` are reserved. A profile has exactly `type`
  and an object `config`. Do not store credentials here. Invalid, duplicate or
  unknown settings fail closed. The plugin owns config-specific validation.
- `backend init lab dev` explicitly creates an empty stack and refuses existing
  state. `init lab` changes the active profile only; `--state-backend lab`
  selects it for a single state command. Neither copies state. Initialize each
  test stack separately. Never point an existing app at an empty store.
- External selection and initialization require the opt-in. Parallel apply,
  destroy and rollback accept `--parallelism 1..32` (default 1). A single
  checkpoint writer drains successful peers. If a peer fails and a checkpoint
  also fails, recovery takes precedence. Inspect every in-flight mutation.
- External saved plans (`plan --out`, `apply --plan`) bind the protocol,
  backend type, validated namespace, stack, executable digest and selected
  profile settings by digest, plus the usual project settings, base HEAD,
  observations and source pins. The engine rechecks the registry and identity
  under lock and after interactive approval. Use the same `--state-backend`
  selection for both commands. A profile alias is not a storage identity.
  Transient lock owners and revisions are excluded because acquiring a lock
  changes them. Regenerate plans after switching stores or binaries.
- This remains for disposable tests only.
  External pruning, manual unlock, cloud backends and
  production qualification are **not** provided. Do not use `state migrate`
  to move between stores. File and Git do not require an opt-in.
- Each checkpoint verifies ownership, stores an immutable SHA-256 snapshot and
  conditionally commits against the previous HEAD. The original run base remains
  the snapshot parent. Check the returned revision and receipt by reading control.
  Missing or corrupt blobs are errors, not empty state. Ambiguous writes stop
  execution; never replay a cloud mutation. Check status and inspect the fixture's
  `control` and `blobs` tables after stopping writers. An uncertain commit may
  already have advanced HEAD. Leave the lock in place during investigation.
- Preflight checks the encoded desired snapshot before dispatching mutations.
  Outputs and intermediate states can grow beyond that estimate. Every frame is
  checked again; an unpublishable post-mutation checkpoint requires recovery.

## Moving state between backends (SB-07)

`fusion backend migrate` **copies and verifies state**. It does not change
`fusion.json`, upgrade schemas, delete old state or run an application or
resource provider. It can contact Git origin and execute trusted backend plugins.
The resource provider's cloud account is not verified by this operation.

### Before copying

1. Back up the source including detached branches and archive them separately.
   Stop all writers, including automation and other checkouts, through cutover.
   The maintenance window is mandatory: per-stack locks cannot fence creation
   of a new stack or make publication across stacks atomic.
2. Verify the working directory, origin, profiles and storage permissions.
   Use local trusted paths on Linux/WSL and a private project directory. Never
   use a checkout with untrusted symlinks. Git's local state refs must already
   match origin; inspect `fusion show <stack> --state-backend git` separately
   to fetch published state. Resolve divergence before transferring. Use one
   fetch/push URL. Git transfers use the current repository, not a second origin.
3. The destination must be empty for every selected stack. A plugin needs an
   explicitly initialized empty stack (`fusion backend init lab dev`), not an
   absent database. External transfers still require the experimental opt-in and
   are for disposable tests only. Do not select the empty target for deployment.

### Preview and execute

```sh
# Single-stack File source. No locks, journal, ref updates or state writes in preview.
fusion backend migrate dev --from file --to git --dry-run
# Only after reviewing the preview and stopping all writers:
fusion backend migrate dev --from file --to git

# Entire built-in source, including producers and consumers:
fusion backend migrate --all --from git --to file --dry-run
# External source: supply the independently verified COMPLETE namespace inventory.
fusion backend migrate --all --from lab --to git --inventory network,app --dry-run
```

Keep argument order as shown. File and Git enumerate stacks, so a single-stack
request refuses even unrelated extra stacks. Protocol 1 has no listing operation:
`--inventory` is mandatory for external sources (even `--inventory dev`).
Verify reverse dependents out of band. Fusion cannot detect an omitted external
consumer that no listed stack references. Never infer inventory from app code.

Success prints JSON: `source` and `destination` are namespace digests, `heads`
lists source stack names and tips, `mapping` maps each `(stack, source)` snapshot
to its destination ID. The report omits resource values. Failures return nonzero;
fix the blocker and preview again. Preview is not a saved authorization. Execution
rebuilds the graph and checks inventory and heads under ordered locks.

Only schema 3 active heads are supported. Every parent and exact historical source
pin must resolve within the retained chains. Stale active pins, unknown or
noncanonical schema 3 records, missing ancestors (including pruned history),
unresolved pins, cycles, unsupported formats and lossy translations block copying.
An eligible schema 2 ancestor is preserved verbatim only if its links need no
rewriting; it remains ineligible for rollback or diff. Never truncate history or
edit schema numbers. Git writes actual commit ancestry so a fresh fetch retains
historical blobs. Each blob is read back before publishing any destination head.
Detached checkpoints outside active chains are not copied. Source heads and
snapshots are retained; storage locks and control revisions can change.

### Interruption and cutover

A private `.fusion-transfer/<plan-digest>/journal.json` tracks the mapping, lock
owners and publication progress. Keep it private and with the checkout. Before
publication, ordinary failures release owned locks. After a publication failure,
keep **both** stores offline. Do not force-unlock, delete the journal, or assume
no writes succeeded. Inspect the source, destination and recorded ownership.
Retry the same command with `--resume` instead of `--dry-run` only when the
original process has stopped. Resume recomputes the graph, requires the matching
journal, verifies recorded ownership and existing tips, then restages immutable
blobs and finishes missing publications. A completed journal cannot be reused.

A hard kill may leave a `running` directory. Only after verifying the original
process has exited and fencing all writers, remove that empty marker with `rmdir`.
A crash during lock acquisition/release or a Git push with a lost acknowledgement
can require manual reconciliation. Check local and remote Git refs before resume;
never discard divergent state. Changed source, mismatched destination or lost
ownership requires operator recovery, not a fresh transfer over partial data.

After success, keep maintenance mode on until every client has switched. Compare
returned mappings and inspect `fusion show <stack> --state-backend <destination>`.
Explicitly select the new backend with `fusion init <destination>` on each client,
retire source write access and generate new saved plans. Old plans do not authorize
the new location, but a still-writable old store is not automatically disabled.
Reverting selection is safe only before new writes; reconcile after that point.

## File backend (default)

`.fusion-state/<stack>/HEAD` contains a snapshot ID. `<id>.json` holds the
snapshot. Snapshot and HEAD writes use atomic replacement. A hard link creates
`.lock` exclusively. Use a local filesystem supporting hard links and atomic
rename. Linux/WSL requires `mktemp` and GNU `ln`. Do not remove a live lock.
`state_retention` must be at least 1 and counts the current snapshot. Pruning
follows the active parent chain, not detached rollback branches.

## Git backend

Requires a configured `origin`, Git, `sh`, and `mktemp`. State commits at
`refs/fusion/<stack>` contain `snapshot.json`. Snapshot IDs shown by Fusion
are blob IDs, not Git commit IDs. Git retains the entire commit history;
`state_retention` does not prune Git objects. Changing backend is not migration.

```sh
git ls-remote origin 'refs/fusion/*' 'refs/fusion-locks/*'
git log --oneline refs/fusion/dev
git show refs/fusion/dev:snapshot.json
```

Apply, destroy, rollback, import and refresh acquire a stack lock **before** refreshing state
and hold it through confirmation and publication. A unique lock commit is
published only if `refs/fusion-locks/<stack>` is absent. Release is conditional
on the exact acquired commit. Read-only plan and show refresh without a lock;
they are not approvals for later execution. No offline fallback: missing refs
on a reachable origin are different from network or authentication errors.

## Schema 2 to 3

Run the same Fusion build and backend selection throughout. Back up the stack's
state directory or Git state ref first. Upgrade all writers before resuming work.

```sh
fusion state version dev
fusion state migrate dev --dry-run
# Review the stack, snapshot ID and resource count before proceeding.
fusion state migrate dev
fusion state version dev
fusion show dev
```

Version inspection reads the current schema. Preview runs the migration checks
without acquiring a write lock, creating a snapshot or publishing anything.
Both commands can fetch and fast-forward the local Git state ref. The real
migration locks and re-reads authoritative state, so rerun the preview if another
writer has been active. Git requires access to origin. None of these state
commands runs the application's config program or any provider.

The only upgrade is schema 2 with **every** resource already on protocol 2.
It checks the dependency graph, opaque JSON objects and output names. It preserves
IDs, provider names, resource order, config strings, dependencies and outputs.
Both lifecycle guards default to false and source pins to empty. A new schema 3
snapshot links to the previous HEAD without pruning. Repeating the migration on
schema 3 does not create another snapshot. Generate fresh saved plans afterwards.

`show` lists older snapshot IDs, but rollback and diff still require schema 3
snapshots. Use a compatible engine on a backup to inspect older resources.
Unsupported schemas, mixed v1/v2 stacks and malformed input are not converted.
Preserve the original state for diagnosis. If publishing fails, keep the local
commit and recovery lock and follow the recovery instructions below; do not
retry from a different clone or overwrite the remote ref.

## Provider state and recovery locks

All snapshots, including empty stacks and partial checkpoints, use **schema 3**.
Every stored resource must declare `protocol: 2`. `outputs` contains public
name/value strings. Neither field belongs in the desired manifest.

Normal execution does not migrate state automatically. Schema 2 can be
[upgraded explicitly](#schema-2-to-3). Reinstalling a plugin is not a state
migration. Never delete state, reset HEAD or edit version numbers to bypass
validation.

Import and refresh lock and publish just like apply. Refresh is all-or-nothing:
a missing object, failed read or incompatible resource aborts before committing the new
snapshot. A replacement checkpoints the deletion before attempting creation.
If creation fails, inspect the partial state and re-plan. Rollback observes the
target resources again and writes a new snapshot if their outputs have changed.

On a mutation timeout, malformed v2 mutation response or invalid generated
outputs, Fusion reports a recovery error and retains the lock. The provider may
already have changed infrastructure. Inspect the real resource and the last
published snapshot before releasing the lock. Do not blindly replay a mutation.

## Lifecycle, references and parallel execution

Back up state before adopting schema 3. Older engines cannot enforce these
rules. The `lifecycle` record is attached to the logical ID, not copied into
provider arguments. In particular, removal from a manifest is not permission
to delete a protected resource. A retained resource is no longer tracked after
removal; retaining it does not automatically retain its dependencies.

`sources` records the stack and snapshot ID for each direct `StackOutput`
producer. Stored configuration contains the resolved public values. Apply checks
source heads after confirmation and before subsequent waves. Reconcile the
producer first when an upstream reference is stale. Rollback to a snapshot with
stale pins is refused. These checks do not lock producers or create a distributed
transaction: changes during a provider call are still possible. Plan again if
another stack changes. Consumers do not prevent destruction of producers.

`--parallelism N` limits concurrency, not operation order in logs. The default
is serial. Reads and plans run concurrently regardless of dependencies, since they
change nothing. For changes, the executor groups adjacent independent operations of equal graph
depth, including unchanged nodes in depth calculation. Creation and deletion
use separate graphs. Replacement, refresh-only steps and retention are barriers.
A single writer serializes checkpoint publication. A failed provider stops later
waves; all outstanding operations in its wave finish, and successful peers are
recorded. If checkpointing fails, the recovery lock remains; inspect every
in-flight resource, not just the last diagnostic, before recovery.

## Checkpoints and recovery

Each successful provider operation is checkpointed. Intermediate snapshots
link to the previous deployment, so ordinary rollback remains per deployment.
On failure check `fusion show dev`, then plan again. For a partial rollback,
retry with the **explicit target ID** from the original preview. A process
interruption between provider success and state persistence can still require
manual reconciliation. An existence check does not inspect changed attributes.

A rejected Git publication stops execution, retains the recovery lock and leaves
the local ref intact. Only clear the lock after resolving publication.
Stop other writers, preserve the local ref and compare local and remote history
and real infrastructure before publishing any recovery. Divergent and
unpublished local state blocks automatic replacement. Other clones cannot see
an unpublished commit. Never force-push over a newer deployment.

Interrupting Fusion does not stop a provider that is already working: it runs in
its own process group and may still finish a change. Check for a running provider
process before you treat the owner as stopped.

For stale locks first verify that the owner stopped and no recovery is in
progress. For file state remove only that stack's stale `.lock`. For Git use
the exact observed lock ID with a lease, not unconditional deletion:

```sh
git ls-remote origin refs/fusion-locks/dev
# Replace OBSERVED_OID only after verifying the holder is gone.
git push --force-with-lease=refs/fusion-locks/dev:OBSERVED_OID origin :refs/fusion-locks/dev
```

Configuration previews and diffs mask tagged `Plain`, `Env` and
`AwsSecretsManager` values recursively, including entries inside arrays. This
only affects rendering: it does not sanitize untagged strings, provider messages,
public outputs or serialized JSON. Never use `Plain` for sensitive values.

State stores provider configuration as submitted. Restrict access to local
state, Git history and logs. Prefer references instead of plaintext values.
