# State Backend

File and Git are the only selectable backends. The [external backend contract](BACKEND_PROTOCOL.md)
and isolated SDK do not enable remote plugins, transfer or any new state command.

Fusion state is **content-addressed**: every apply writes a snapshot blob whose filename is its hash, and a `HEAD` pointer records the current tip. The engine supports two backends controlled by `--state-backend`.

## Architecture

```
                   fusion apply dev
                        │
               ┌────────▼────────┐
               │ backend.blood    │  dispatch: read_head / write_snapshot / prune_history
               │  StateBackend    │  enum { File, Git }
               └───┬──────────┬──┘
          ┌────────▼──┐  ┌────▼─────────┐
          │ file       │  │ git          │
          │ flat files │  │ git objects  │
          └────────────┘  └──────────────┘
```

Each snapshot is a JSON object:

```json
{
  "schema": 1,
  "parent": "<previous-hash-or-empty>",
  "stack": [ { "id": "role:app", "provider": "aws/iam", "config": "…" }, … ]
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

The `--state-backend <backend>` CLI flag works on any command and **overrides** the
persisted value for a single run without changing `fusion.json`:

```bash
fusion plan dev --state-backend git   # use git this once, don't touch fusion.json
```

### `fusion.json`

The full engine configuration (both fields are optional):

```json
{
  "state_retention": 10,
  "backend": "file"
}
```

| Field | Default | Description |
|-------|---------|-------------|
| `backend` | `"file"` | `"file"` or `"git"` — which backend to use |
| `state_retention` | `10` | How many snapshots to keep before pruning |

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
is serial. The executor groups adjacent independent operations of equal graph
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
