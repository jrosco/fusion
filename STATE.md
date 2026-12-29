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
# one-time setup
fusion init git     # store state as git objects under refs/fusion/<stack>
fusion init file    # store state as flat files under .fusion-state/<stack>/ (default)
```

This writes `{"state_retention":10,"backend":"git"}` to `fusion.json`. The `--state-backend`
CLI flag still works and **overrides** the persisted value for a single command:

```bash
fusion plan dev --state-backend git   # use git this once, don't change fusion.json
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
refs/fusion/dev                 ← the HEAD ref (points to a blob hash)
.git/objects/<xx>/<hash>        ← blob objects (unreachable from branches — git gc will not collect
                                  them while the ref points at them)
```

The ref `refs/fusion/dev` points directly at a *blob object* (not a commit, not a tree). This is a lightweight technique Git itself uses for `git notes` and `git stash`.

Locking is **optimistic**: the engine fetches the ref before apply, then pushes after. If another engine pushed in between, the push is rejected (non-fast-forward). No lock files, no external lock service.

**Activate once, then forget the flag:**

```bash
fusion init git                    # persist the choice
fusion plan dev                    # reads backend from fusion.json
fusion apply dev
fusion show dev
fusion destroy dev
fusion rollback dev
```

Or use the flag for a one-off without changing `fusion.json`:

```bash
fusion plan dev --state-backend git
```

### Inspecting state (Git backend)

```bash
# Does the ref exist?
git show-ref refs/fusion/dev

# Read the HEAD pointer (blob hash)
git show-ref --hash refs/fusion/dev

# Read the snapshot (blob hash from above)
git cat-file blob <hash>

# Or in one command
git cat-file blob $(git show-ref --hash refs/fusion/dev) | python3 -m json.tool

# List all fusion refs
git show-ref | grep refs/fusion

# Walk the parent chain to see history
hash=$(git show-ref --hash refs/fusion/dev)
while [ -n "$hash" ]; do
  echo "=== $hash ==="
  content=$(git cat-file blob "$hash")
  echo "$content" | python3 -m json.tool
  hash=$(echo "$content" | python3 -c "import sys,json; print(json.load(sys.stdin)['parent'])")
done
```

### Remote sync

The Git backend uses `origin` — make sure it's configured:

```bash
git remote -v   # must show origin
```

After apply, push state to your team's repo:

```bash
git push origin refs/fusion/dev
```

Before apply on another machine, pull:

```bash
git fetch origin refs/fusion/dev:refs/fusion/dev
```

The engine does **not** push/pull automatically. This is deliberate: an apply doesn't force-push state over someone else's changes. Use `git fetch` + `git push` around apply, or script it.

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
# One-time: persist the backend choice
fusion init git

# Plan (JSON-friendly: count lines starting with +, -, ~, !)
fusion plan dev

# Apply with answers piped (import → apply)
printf "y\ny\n" | fusion apply dev

# Override backend for a single command without changing fusion.json
fusion plan dev --state-backend file

# Get current state as JSON (git backend)
hash=$(git show-ref --hash refs/fusion/dev)
git cat-file blob "$hash"

# Get current state as JSON (file backend)
cat ".fusion-state/dev/$(cat .fusion-state/dev/HEAD).json"

# List all stacks (for discovery, git backend)
git show-ref | grep refs/fusion/ | cut -d/ -f3

# Check if a stack exists (git backend)
git show-ref --verify -q refs/fusion/dev && echo "exists" || echo "no state"

# Force unlock (file backend only — git backend has no lock to clear)
rm .fusion-state/dev/.lock

# Read/update backend from fusion.json without fusion init
python3 -c "import json; d=json.load(open('fusion.json')); d['backend']='git'; json.dump(d,open('fusion.json','w'))"
```
