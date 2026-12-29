# State Backend

Fusion state is **content-addressed**: every apply writes a snapshot blob whose filename is its hash, and a `HEAD` pointer records the current tip. The engine supports two backends controlled by `--state-backend`.

## Architecture

```
                   fusion apply dev
                        │
               ┌────────▼────────┐
               │   state.blood    │  dispatch: read_head / write_snapshot / prune_history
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

## File Backend (default)

State lives under `.fusion-state/<stack>/`:

```
.fusion-state/dev/
├── HEAD                        ← current hash (64 hex chars)
├── <hash>.json                 ← snapshot blob
├── <hash>.json                 ← previous snapshots (kept for rollback)
└── .lock                       ← apply lock file (created/removed per operation)
```

No remote sync. No team locking. Good for a single developer or CI.

**Commands work as-is** — no flag needed:

```bash
fusion plan dev
fusion apply dev
fusion show dev
fusion destroy dev
```

### Inspecting state (file backend)

```bash
# Current HEAD
cat .fusion-state/dev/HEAD

# Read the snapshot
cat ".fusion-state/dev/$(cat .fusion-state/dev/HEAD).json" | python3 -m json.tool

# List all snapshots (history)
ls .fusion-state/dev/*.json
```

## Git Backend

State lives as **Git objects** under custom refs. No `.fusion-state/` directory is created.

```
refs/fusion/dev                 ← the HEAD ref (points to a commit)
  └─ tree { snapshot.json }     ← one tree containing the snapshot blob
       └─ blob <hash>           ← the snapshot JSON
```

Each `refs/fusion/<stack>` ref points to a **commit** (not a raw blob). The commit wraps
a tree containing a single file `snapshot.json`, which is the state blob. This is required
for GitHub compatibility — GitHub rejects refs pointing at non-commit objects — and it gives
us a readable history:

```bash
git log --oneline refs/fusion/dev
# 39eeddc fusion snapshot for stack 'dev'
# 7afb4a4 fusion snapshot for stack 'dev'
```

Locking is **optimistic**: the engine fetches the ref before apply, then pushes after. If
another engine pushed in between, the push is rejected (non-fast-forward). No lock files,
no external lock service.

### Auto push / pull

The engine **automatically** syncs with `origin` on every command — no manual `git fetch`
or `git push` needed:

| Operation | Before | After |
|-----------|--------|-------|
| `plan`    | `git fetch origin refs/fusion/<stack>` | — |
| `apply`   | fetch | `git push origin refs/fusion/<stack>` |
| `destroy` | fetch | push |
| `rollback`| fetch | push |
| `show`    | fetch | — |

If `origin` isn't configured or the network is unreachable, a warning prints to stderr and
the command continues normally using local state.

**Activate once, then forget everything:**

```bash
fusion init git                    # persist the choice
fusion plan dev                    # pulls from origin, then diffs
fusion apply dev                   # pulls, applies, pushes
fusion show dev                    # pulls, then displays
fusion destroy dev
fusion rollback dev
```

Or use the flag for a one-off without changing `fusion.json`:

```bash
fusion plan dev --state-backend git
```

### Inspecting state (Git backend)

```bash
# View apply history
git log --oneline refs/fusion/dev

# Does the ref exist?
git show-ref refs/fusion/dev

# Read the snapshot (resolve commit → tree → blob)
git cat-file blob refs/fusion/dev:snapshot.json | python3 -m json.tool

# List all stacks
git show-ref | grep refs/fusion/ | cut -d/ -f3

# Walk the parent chain through snapshot blobs
hash=$(git rev-parse refs/fusion/dev:snapshot.json)
while [ -n "$hash" ]; do
  echo "=== $hash ==="
  content=$(git cat-file blob "$hash")
  echo "$content" | python3 -m json.tool
  hash=$(echo "$content" | python3 -c "import sys,json; print(json.load(sys.stdin)['parent'])")
done
```

### Remote sync

The engine handles sync automatically — no manual steps needed. But if you want to push or
pull by hand:

```bash
git push origin refs/fusion/dev
git fetch origin refs/fusion/dev:refs/fusion/dev
```

Before apply on a second machine, run a fetch (or let the engine's auto-pull do it).

### Locking (Git backend)

1. `fusion apply dev` reads `refs/fusion/dev` → hash `A`
2. Applies changes, writes new blob `B` with `parent: A`
3. Updates `refs/fusion/dev` to `B`
4. On push: if `origin/refs/fusion/dev` still points at `A`, push succeeds. If it moved (someone else applied), push is rejected with "non-fast-forward".

This is the same mechanism that protects Git branches — no lock file, no external service.

### Switching between backends

State is **not migrated automatically**. To switch:

```bash
# Persist the new backend choice
fusion init git     # or fusion init file

# State from the old backend still exists but the engine won't read it.
# For a clean switch, re-apply:

# File → Git
fusion init git
fusion apply dev    # writes new state as git objects

# Git → File
fusion init file
git update-ref -d refs/fusion/dev   # optional: clean up git state
fusion apply dev                    # writes new state under .fusion-state/
```

## Locking (both backends)

| Backend | Mechanism | Failure mode |
|---------|-----------|--------------|
| File    | `.lock` file created/removed per operation | `fusion: cannot acquire lock` if `.lock` already exists |
| Git     | Push-time fast-forward check | `fusion: state push rejected — someone else applied` |

The lock is held only during cloud reconciliation (provider calls), not during the plan/diff phase. Two users can plan simultaneously; only one can apply at a time.

## Pruning

Controlled by `state_retention` in `fusion.json`:

```json
{ "state_retention": 10, "backend": "git" }
```

Default: 10. After every apply, the oldest snapshots beyond the limit are removed. The chain is walked from HEAD through `parent` pointers — snapshots not reachable from the retained chain are deleted (file backend) or left for `git gc` (Git backend).

## Secret Redaction

Any field whose value is a `Secret` variant (`AwsSecretsManager`, `Env`, `Plain`) is rendered as `***` in `plan` and `show` output. The raw value is still stored in state — providers resolve it at apply time.

## For Agents

Programmatic interaction follows the same CLI:

```bash
# One-time: persist the backend choice (or read current)
fusion init                 # prints: current config: backend=git, retention=5
fusion init git             # persist git backend
fusion init --state-backend file   # flag form

# Plan (JSON-friendly: count lines starting with +, -, ~, !)
fusion plan dev             # auto-pulls before diffing

# Apply with answers piped (import → apply)
printf "y\ny\n" | fusion apply dev   # auto-pulls, applies, auto-pushes

# Override backend for a single command without changing fusion.json
fusion plan dev --state-backend file

# Get current state as JSON (git backend — commit-backed)
git cat-file blob refs/fusion/dev:snapshot.json

# Get current state as JSON (file backend)
cat ".fusion-state/dev/$(cat .fusion-state/dev/HEAD).json"

# View apply history (git backend)
git log --oneline refs/fusion/dev

# List all stacks (for discovery, git backend)
git show-ref | grep refs/fusion/ | cut -d/ -f3

# Check if a stack exists (git backend)
git show-ref --verify -q refs/fusion/dev && echo "exists" || echo "no state"

# Force unlock (file backend only — git backend has no lock to clear)
rm .fusion-state/dev/.lock

# Read/update backend from fusion.json without fusion init
python3 -c "import json; d=json.load(open('fusion.json')); d['backend']='git'; json.dump(d,open('fusion.json','w'))"

# Pull/push manually if needed (engine does this automatically)
git fetch origin refs/fusion/dev:refs/fusion/dev
git push origin refs/fusion/dev
```
