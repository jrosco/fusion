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

- `id`, `provider`: plain strings.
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

## 4. Config contract

A config is a Blood program in your app repo. Its entire job is to print a JSON array of
`Stamped` records to stdout; the engine reads that stdout.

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
    model.run(stack())               // prints `std.json.encode(stack)` to stdout
}
```

Build it and hand it to the engine:

```bash
blood build config.main -o ./fusion-config
fusion plan ./fusion-config
```

**Rules:**

1. The compiled binary prints a JSON array of `Stamped` and exits `0`. Nothing else on
   stdout (logs go to stderr).
2. Config is the **source of truth**. The engine never mutates it; it only reverses the
   cloud to match it. State is a *record of what it did*, not a second source of truth.
3. Use `model.run(stack())` for `main` — it handles encode/write/exit-code.

---

## 5. Plugin contract

A plugin is a standalone executable that speaks a three-op protocol. **One binary per
resource kind** — `provider` is `<vendor>/<resource>` (e.g. `aws/s3`, `aws/iam`), and each
resolution maps to its own binary, so an app that only uses S3 never loads the IAM binary.
It receives the op
and the resource's `config` **as two argv arguments** (not stdin) and answers with **one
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

## 6. Engine commands

```
fusion plan [config-bin]                         # render plan + field diffs + drift
fusion apply [config-bin] [--auto-apply] [--auto-import]
fusion destroy [--auto-apply]
fusion show                                      # current state + rollback history
fusion rollback                                  # rewind the state pointer one commit
fusion plugin install <name> <binary-path>       # register a provider
```

- `plan` is **read-only**. It prints the diff and what would change.
- `apply` and `destroy` **prompt for confirmation before mutating**, print a
  `[y/N]` prompt and read one line; anything but `y`/`yes` aborts, and **non-interactive
  runs (piped/EOF stdin) answer `no`** — so unattended use *requires* a flag.
- `--auto-apply` skips the apply and destroy confirmation.
- `--auto-import` skips the import confirmation (§7).

---

## 7. Import (taking control of pre-existing resources)

On `apply`, if a resource is in the config but **not in state yet** and **already exists
in the cloud** (detected via `exists`), the engine flags it as an import — adopting
someone else's resource — and asks before writing it to state. `--auto-import` adopts
without asking. A `no` answer aborts; the resource is left unmanaged.

This is the safety guard against silently taking over a bucket (or anything) that
already exists.

---

## 8. State & provider discovery

**State** lives beside the config, in `.fusion-state/` (per-app, co-located, portable —
not a global home). It is an append-only chain of **content-addressed snapshots**:

```
.fusion-state/
  HEAD                          # the sha256 of the current snapshot
  8f2a…c09.json                 # snapshot: {"schema":1,"parent":"<hash>","stack":[…]}
```

- `apply`/`destroy` write a new snapshot, set `HEAD` to it, and **prune history to
  `state_retention`** checkpoints (default 10). `fusion show` lists the kept chain;
  `fusion rollback` rewinds `HEAD` by one (bounded by what's retained).
- Retention is overridable per-app in `fusion.json` beside `config.blood`:

```json
{ "state_retention": 10 }
```

**Provider discovery** is global (`~/.fusion/plugins/manifest.json`), mapping provider
name → binary path:

```json
[ { "name": "aws/s3",  "bin": "/home/me/fusion-provider-aws/s3-provider" },
  { "name": "aws/iam", "bin": "/home/me/fusion-provider-aws/iam-provider" } ]
```

---

## 9. The strict standard (bullet summary for an AI agent)

1. **Declare** resources as typed values (`model.Resource.<Kind> { … }`); `@derive(std.Json)`.
2. **Emit** a JSON array of `{id, provider, config}` where `config` is `std.json.encode(Resource)`.
3. **Implement** one plugin binary per resource kind (`provider` = `<vendor>/<resource>`, e.g.
   `aws/s3`), answering `exists` / `apply` / `destroy` on `<op> <config-json>`, one JSON
   line back: `{ok, exists, output, why}`.
4. **Diffs are automatic** — the engine does them from the JSON `config`. Do nothing.
5. **State is a record, not a source of truth.** Config leads; engine follows.
6. **Idempotent apply, read-only exists, side-effect-free.** Credentials out of the wire.

If you can follow those six rules, you can build a config or a plugin that works with the
engine exactly the same as the built-in AWS/S3 one.