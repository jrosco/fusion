# Fusion — Protocol & Contract Specification

This is the single contract that defines how **configs**, **the engine**, and **plugins**
talk to each other. Read this before writing a config, a plugin, or touching the engine.

Fusion is an Infrastructure-as-Code engine: you declare the *desired* state as typed
values, and the engine reconciles the cloud to it, tracking everything through an
append-only, content-addressed history.

---

## 1. The three artifacts

| Artifact | What it is | Where it lives | Authority |
|---|---|---|---|
| **config** | Your infrastructure, declared as typed Blood | your app repo (`config.blood`) | compiled to a binary |
| **engine** | The schema-agnostic reconciler (`fusion`) | one frozen binary | shipped separately |
| **plugin** | A binary per resource kind that does the real work | installed globally | one binary per resource |

They meet only through **JSON on stdio / argv** — there is no shared code and no
in-memory coupling. The config is authored, the engine is downloaded, the plugin is
installed. This separation is the whole point.

---

## 2. The resource model

Resources are declared in the `model/` package of the
[`fusion-provider-aws`](https://github.com/jrosco/fusion-provider-aws) workspace. To add a
resource kind, add a variant to `Resource`; the engine and the diff pipeline pick it up
automatically.

```blood
pub enum Resource {
    Bucket {
        name: str,
        reg: str,
        versioning: Option<str> = Option.None,          // "Enabled" | "Suspended"
        lifecycle: Option<Vec<LifecycleRule>> = Option.None,
        policy: Option<PolicyDocument> = Option.None,   // typed policy document
        encryption: Option<str> = Option.None,          // "AES256" | "aws:kms"
        kms_key_id: Option<str> = Option.None,          // required for "aws:kms"
        tags: Option<Vec<Tag>> = Option.None,
        public_access_block: Option<PublicAccessBlock> = Option.None,
    },
    // ...future kinds append here
}
```

**Every field is optional except `name` and `reg`.** `Option.None` serializes to JSON
`null`. Only the fields you set are sent to the cloud.

**Policies are typed, not raw JSON.** `policy` (and a role's `assume_role_policy`) are
`PolicyDocument { version, statements: [PolicyStatement { effect, actions, resources,
aws_principal?, service_principal? }] }` — the provider serialises and structurally
validates them. A `role/<name>` value in `aws_principal` (and `{account}` anywhere) is
resolved to a real ARN by the provider at apply time. Beyond `Bucket`, the AWS schema
adds `IamRole { name, assume_role_policy, policy, path }`.

Every resource must derive three functions (the model package provides these; a new
variant adds one `match` arm each):

| Function | Meaning | Contract |
|---|---|---|
| `id(r) -> str` | stable identity, unique within a stack | `"<kind>:<key>"`, e.g. `"bucket:my-bucket"` |
| `provider(r) -> str` | which plugin manages it | maps to a plugin `name` in the manifest |
| `stamp(r) -> Stamped` | the wire record | `{ id, provider, config }` |

The engine **diffs on `id` alone** and **routes on `provider` alone** — it never knows
what a "bucket" is.

---

## 3. The wire format

`stamp()` produces `Stamped`, the only record the config emits and the engine carries:

```json
{ "id": "bucket:my-bucket", "provider": "aws/s3", "config": "{ … }" }
```

- `id`, `provider`: non-empty strings. IDs must be unique within a stack.
- `depends_on`: optional list of resource IDs, default `[]`. Emit explicit edges;
  config strings have no dependency semantics in the engine.
- `config`: a **JSON string** whose value is `std.json.encode(Resource)` — i.e. a
  JSON-encoded resource body. It is *double-encoded* on purpose so the engine can carry
  it as an opaque string.

```json
"config": "{\"Bucket\":{\"name\":\"my-bucket\",\"reg\":\"ap-southeast-2\",\"versioning\":\"Enabled\",\"tags\":[{\"key\":\"env\",\"value\":\"prod\"}],\"lifecycle\":null}}"
```

> **The diff contract.** Because `config` is a JSON object whose *keys are the
> parameter names*, the engine diffs old-vs-new `config` **generically** and prints
> `field: old -> new` for every field that changed. This is why plugins get detailed
> diffs for free: nothing plugin-side to implement. Keep parameter names meaningful —
> they are the strings users see in `plan`/`apply`/`destroy`.

---

### Engine metadata, lifecycle and cross-stack references

`lifecycle` is an optional top-level member of a resource stamp, distinct from
provider-specific fields such as S3 `Bucket.lifecycle` inside the config string.
Both flags default to false. Set at most one:

| Rule | Removal from config, destroy or rollback removal | Replacement |
| --- | --- | --- |
| `prevent_destroy` | Refuse the plan | Refuse |
| `retain_on_delete` | Forget the state entry without a provider destroy | Refuse |

Unknown rule names fail validation. A stored guard remains effective even when
the stamp is absent. Clearing a guard requires `apply --allow-unprotect`; neither
`--auto-apply` nor `--allow-replace` is an override. Re-adding a retained object
requires normal adoption. Other lifecycle strategies are not implemented.

Inside the decoded `config` object, use a single-key object in place of a
string-valued field, including within arrays:

```json
{"StackOutput":{"stack":"network","resource":"gateway","output":"url"}}
```

The engine resolves this reserved form to a JSON string before contacting the
consumer provider. Only recorded public `outputs` are available, not arbitrary
state fields. Use the exact logical ID and output name. The producer must already
be deployed and reachable on the selected backend. Resolution does not deploy
or refresh the producer. Self-references, cycles, missing outputs and stale
transitive pins fail closed. Reconcile upstream stacks first. `sources`,
`outputs` and `protocol` are maintained by the engine, not config inputs.

## 4. Config contract

A config is a Blood program in your app repo. Its entire job is to print a JSON array of
`{name, resources: [Stamped, ...]}` stack records to stdout; the engine reads that stdout.

```blood
namespace config

fn stack() -> Vec<model.Stamped> {
    [
        model.stamp(model.Resource.Bucket {
            name: "my-bucket",
            reg: "ap-southeast-2",
            versioning: Option.Some("Enabled"),
            tags: Option.Some([model.Tag { key: "env", value: "prod" }]),
        }),
    ]
}

pub fn main() -> u8 needs { std.sys.Stdio } {
    model.run([model.stack("dev", stack())])
}
```

Build it and hand it to the engine:

```bash
blood build config.main -o ./fusion-config
fusion plan ./fusion-config
```

**Rules:**

1. The compiled binary prints a JSON array of named stacks and exits `0`. Nothing else on
   stdout (logs go to stderr).
2. Config is the **source of truth**. The engine never mutates it; it only reverses the
   cloud to match it. State is a *record of what it did*, not a second source of truth.
3. Use `model.run([model.stack("dev", stack())])` for `main` — it handles encode/write/exit-code.

---

## 5. Plugin contract (v1)

A plugin is a standalone executable that speaks a three-op protocol. **One binary per
resource kind** — `provider` is `<vendor>/<resource>` (e.g. `aws/s3`, `aws/iam`), and each
resolution maps to its own binary, so an app that only uses S3 never loads the IAM binary.
It receives the op
and the resource's `config` **as argv arguments** (not stdin) and answers with **one
JSON line on stdout**.

```
<plugin> <op> <config-json> [<previous-config-json>]
```

`<op>` is one of `exists`, `apply`, `destroy`. `<config-json>` is the `config` field
from `Stamped` (the JSON-encoded resource body). For `apply`, the engine also passes
`<previous-config-json>` — the resource's config from the last applied snapshot — so the
provider can apply only the sub-resources that changed (diff-aware apply). It is absent
on the first apply of a resource.

**Response** — one line, this shape (all fields optional, defaults shown):

```json
{ "ok": true, "exists": false, "output": "", "why": "" }
```

| Op | Read/write | Success response |
|---|---|---|
| `exists` | read-only (a HEAD, never creates) | `{"ok":true,"exists":<bool>}` |
| `apply` | idempotent reconcile to `config` | `{"ok":true,"output":"<human summary>"}` |
| `destroy` | delete the resource | `{"ok":true,"output":"<human summary>"}` |

On any failure, return `{"ok":false,"why":"<reason>"}` — the engine surfaces `why`
verbatim. Never exit non-zero with a message hidden on stderr: the engine maps non-zero
exits and non-JSON stdout to opaque errors, so put the explanation in the JSON.

**Writer's contract:**

- `apply` must be **idempotent** — running twice is running once. Create-if-missing,
  then set each configured sub-resource.
- `exists` must be **free of side effects**. The engine uses it for drift checks and
  import detection, so it must not create, modify, or fail on "not found" (404 = `exists:false`).
- `destroy` must be idempotent too (deleting an already-gone resource is success).
- Credentials come from the environment / standard locations (`~/.aws/credentials`,
  env vars). **Never** bake them into configs or state.

**Discovery.** Plugins are registered by name in the manifest (see §8); the engine looks
up `provider` → binary path there and spawns it per op.

---

## Provider protocol v2

### Installation and compatibility

`fusion plugin install NAME PATH` assumes v1 and never probes the executable.
Old registry entries without `protocol` are v1. Add `--negotiate` at the end to
invoke `PATH metadata '{"protocols":[2,1]}'`. Return one JSON object on stdout:

```json
{"ok":true,"protocol":2,"capabilities":["read","plan","apply","destroy","import"]}
```

Select an offered version. For v2 the first four capabilities are mandatory;
`import` is optional. An explicit v1 selection requires `exists`, `apply` and
`destroy`. Missing or incompatible declarations fail without replacing the old
installation. Before planning work with a v2 plugin Fusion requests metadata
again with `{"protocols":[2]}`. It will not silently fall back to v1.

### Calls

Each row lists the argv **after** the executable. JSON arguments are single
strings. `desired`, `lookup` and `observed` are provider config JSON, not the
stack envelope. v2 data calls have a literal `v2` prefix. Every successful
response includes `"protocol":2,"ok":true` in addition to these fields:

| Arguments | Required result | Semantics |
| --- | --- | --- |
| `v2 read lookup` | `exists`; if true, `config` and `outputs` | Read using stored config, or desired config when untracked. |
| `v2 plan desired [observed]` | `action` | Read-only. Return `create` if absent; otherwise `noop`, `update` or `replace`. |
| `v2 apply desired [observed]` | `outputs` | Reconcile. Create has no previous config. Optional `output` is human-readable text. |
| `v2 destroy lookup` | No additional fields | Idempotent deletion. Optional `output` is human-readable text. |
| `v2 import {"id":"remote-id"}` | `exists`; if true, `id`, `config`, `outputs` | Read-only. Return the logical ID and actual config. Optional `depends_on` lists managed IDs. |

`config` in a response is a JSON **string encoding an object**. `outputs` is an
array of unique, nonempty names and string values (`[]` if none). Example read:

```json
{"protocol":2,"ok":true,"exists":true,"config":"{\"Item\":{\"name\":\"demo\",\"version\":1}}","outputs":[{"name":"uid","value":"item-42"}]}
```

Return stable output ordering. Never return secrets in outputs, observed
configuration, diagnostics or human summaries. `fusion outputs STACK` prints
stored values; automatic substitution into other resources is not supported.

The provider owns semantic comparison, normalization and immutable-property
rules. A `noop` can still update recorded outputs. The provider must reject an
occupied replacement destination and unsafe operations. Replacement is two
separate calls: destroy observed, checkpoint absence, apply desired. Fusion
requires `--allow-replace`, refuses replacement during adoption or with tracked
dependents, and does not implement create-before-destroy. Changing provider
names under one logical ID still requires migration.

### Failures and timeouts

Report a known rejection with exit status zero and a structured response:

```json
{"protocol":2,"ok":false,"error":{"code":"Busy","message":"try later","retryable":true}}
```

Only retryable v2 errors from `metadata`, `read`, `plan` and `import` are
retried, at most twice, after 100 ms and 200 ms. No automatic mutation retries.
Set `provider_timeout_ms` in `fusion.json` (default 120000, range 1–3600000)
for each provider subprocess, including v1. This is not a whole-plan timeout.
Use a nonzero exit for unknown mutation outcomes, not a known rejection;
see [recovery locks](STATE.md#provider-state-and-recovery-locks).

See [the offline provider fixture](tests/provider_v2.py) and its
[integration tests](tests/offline.py) for executable examples.

---

## 6. Engine commands

```
fusion plan [stack] [config-bin] [--json] [--out FILE]
fusion plan show FILE [--json]
fusion apply [stack] [config-bin] [--plan FILE] [--parallelism N]
    [--auto-apply] [--auto-import] [--allow-replace] [--allow-unprotect]
fusion destroy <stack> [--auto-apply]
fusion show <stack> [hash]                       # current state + rollback history
fusion rollback <stack> [hash]                   # reconcile to an earlier snapshot
fusion plugin install <name> <binary-path> [--negotiate]
fusion import <stack> <provider> <id> [--auto-import]
fusion refresh <stack> [--auto-apply]
fusion outputs <stack>
```

- `plan` is **read-only**. It prints the diff and what would change.
- `apply` and `destroy` **prompt for confirmation before mutating**, print a
  `[y/N]` prompt and read one line; anything but `y`/`yes` aborts, and **non-interactive
  runs (piped/EOF stdin) answer `no`** — so unattended use *requires* a flag.
- `--auto-apply` skips the apply, destroy or rollback confirmation.
- `--auto-import` skips the import confirmation (§7).

---

### Plan reports and saved artifacts

`plan --json` emits one schema-1 JSON report on stdout. Diagnostics are on
stderr and errors exit nonzero. The report includes `stack`, `sources` (producer
stack and snapshot ID), `summary` and ordered logical `operations`. Actions are
`create`, `update`, `recreate`, `replace`, `delete`, `retain` and `refresh`.
A destroy/create replacement counts once. `unchanged` counts desired resources
with no operation. `imports` counts adoptions and overlaps the action counts.
Each row includes `id`, `provider`, `action`, `adopting`, `drift` and
`removes_protection`. Reports omit raw configs and output values, but IDs may
still be sensitive. `--json` alone does not produce an applicable file.

`--out FILE` creates a versioned, owner-only file on Linux using an exclusive
hard link. The saved file contains the report plus ordered operation digests,
observations, input and binary fingerprints, stack, backend identity, snapshot,
issue time and a checksum. This is **not** a signature or CI approval mechanism.
Keep plans private and only use trusted local config and providers. No claim is
made about the target cloud account, since providers do not expose a common
account identity. Use a new plan after changing credentials or environment.

`apply --plan FILE` re-runs the config, observes resources and compares the
reconstructed operations under the stack lock. It rejects altered, expired,
wrong-stack or stale plans before mutation. V1 observations are existence-only;
v2 supports live properties. File plans bind to the working directory and Git
plans to the origin URL. Use explicit executable paths and the same Linux/WSL
engine build (`/proc/self/exe`). The 24-hour expiry and checksum detect mistakes,
not malicious edits. This is not a portable standalone deployment bundle.

## 7. Import (taking control of pre-existing resources)

On `apply`, if a resource is in the config but **not in state yet** and **already exists
in the cloud** (detected via `exists`), the engine flags it as an import — adopting
someone else's resource — and asks before writing it to state. `--auto-import` adopts
without asking. A `no` answer aborts; the resource is left unmanaged.

This is the safety guard against silently taking over a bucket (or anything) that
already exists.

---

## 8. State & provider discovery

**State** is checkpointed after each successful provider mutation. File state
lives under `.fusion-state/<stack>/`. Git state uses `refs/fusion/<stack>`.
See [STATE.md](STATE.md) for locking, publication, retention and recovery.

**Provider discovery** is global (`~/.fusion/plugins/manifest.json`), mapping provider
name → binary path:

```json
[ { "name": "aws/s3",  "bin": "/home/me/fusion-provider-aws/s3-provider" },
  { "name": "aws/iam", "bin": "/home/me/fusion-provider-aws/iam-provider" } ]
```

---

## 9. The strict standard (bullet summary for an AI agent)

1. **Declare** resources as typed values (`model.Resource.<Kind> { … }`); `@derive(std.Json)`.
2. **Emit** named stacks containing `{id, provider, config, depends_on}` where `config` is `std.json.encode(Resource)`.
3. **Implement** one plugin binary per resource kind (`provider` = `<vendor>/<resource>`, e.g.
   `aws/s3`), answering `exists` / `apply` / `destroy` on `<op> <config-json>`, one JSON
   line back: `{ok, exists, output, why}`.
4. **Diffs are automatic** — the engine does them from the JSON `config`. Do nothing.
5. **State is a record, not a source of truth.** Config leads; engine follows.
6. **Idempotent apply, read-only exists, side-effect-free.** Credentials out of the wire.

If you can follow those six rules, you can build a config or a plugin that works with the
engine exactly the same as the built-in AWS/S3 one.