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

Config, CLI and plugins remain separate processes. Blood config programs and
the CLI share the `fusion` declaration types in `core/`. Other languages can
emit the same JSON without linking the SDK. The engine alone owns state.

---

## 2. The resource model

`fusion.Resource` wraps the provider-specific payload with identity, provider,
dependencies and lifecycle. The AWS model below illustrates a provider payload,
not a generic Fusion resource. Provider authors own its schema and validation.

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

A provider model should supply a stable logical ID (e.g. `bucket:my-bucket`)
and plugin name (e.g. `aws/s3`). Pass these, a typed payload and `fusion.Options`
to `fusion.resource`. Existing AWS `model.stamp` helpers produce compatible JSON
but are not the shared SDK types.

The engine **diffs on `id` alone** and **routes on `provider` alone** — it never knows
what a "bucket" is.

---

## 3. The wire format

`fusion.Resource` is the public declaration. The engine converts it to a private
record after decoding it. Unknown stack, resource, lifecycle and `StackOutput`
fields fail validation. Do not emit `protocol`, `outputs` or `sources`, even with
empty values. Provider-specific keys inside the opaque payload are unaffected.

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

### JSON Schema

Non-Blood config authors can validate their output against `core/schema.json`
before handing it to the engine:

```bash
python3 config.py | check-jsonschema --schemafile core/schema.json
```

The schema describes the full `Vec<Stack>` wire format: every required field,
every default, and the double-encoded `config` string. Blood configs using
`fusion.run()` satisfy this automatically.

## 4. Config contract

A config emits an array of `fusion.Stack` records. The shared SDK builds and
serializes the manifest. In this example `model.Resource` is the AWS payload,
not the engine declaration. Depend on the AWS model and the `fusion` SDK.

```blood
namespace config

pub fn main() -> u8 needs { std.sys.Stdio } {
    let bucket = model.Resource.Bucket { name: "my-bucket", reg: "ap-southeast-2" }
    let item = fusion.resource("bucket:my-bucket", "aws/s3", bucket, fusion.Options {
        lifecycle: fusion.Lifecycle { prevent_destroy: true },
    })
    fusion.run([fusion.stack("dev", [item])])
}
```

For a field that can accept either a literal string or a reference, declare it
as `fusion.Input`. Use `fusion.literal("text")` or
`fusion.output_ref(fusion.StackOutput { stack: "network", resource: "api", output: "url" })`.
A literal serializes as an ordinary string; a reference uses the single-key
object described in §3. Plain `str` fields do not accept an `Input`. See the
[compiled test consumer](tests/sdk/main.blood) for nested fields and dependencies.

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
3. Use fusion.run([fusion.stack("dev", resources)]) for main — it handles encode/write/exit-code.

### Plugin-ships-its-own-schema (recommended for plugin authors)

A plugin should ship a typed Blood schema alongside its binary so config authors
get compile-time safety without redefining types. The plugin directory includes
a model/ package; configs import it via a Git-tagged dependency:

```
my-plugin/
├── provider           # protocol v2 binary
└── model/             # typed schema (Blood package)
    ├── package.blood
    └── model.blood    # enum Resource { ... }, fn id(), fn provider()
```

Config authors write:

```blood
// package.blood
Dep { name: "my", source: .Git {
    url: "https://github.com/me/my-provider.git",
    tag: "v0.1.0", path: "my-plugin/model"
}, caps: [] }

// config.blood
let b = my.Resource.Bucket { name: "assets", reg: "ap-southeast-2" }
fusion.resource(my.id(b), "my/s3", b, fusion.Options {})
```

The schema lives with the plugin that owns it. The engine never sees the
schema — it routes on provider alone and treats config as an opaque string.
Non-Blood configs can reference the same model file as documentation and
produce equivalent JSON without the Blood dependency.

See [fusion-provider-examples](https://github.com/jrosco/fusion-provider-examples)
for a complete Python plugin with a Blood schema package.

---

## 5. Plugin contract

A plugin is a standalone executable registered by provider ID (e.g. `aws/s3`).
Pass arguments via argv and return one JSON line on stdout. Keep credentials
out of configuration and state. `read`, `plan`, `metadata` and `import` must
not change infrastructure. `apply` and `destroy` must be idempotent.

### Provider protocol v2

`fusion plugin install NAME PATH` runs `PATH metadata '{"protocols":[2]}'`.
The same handshake runs before planning. Only v2 is supported. Example reply:

```json
{"ok":true,"protocol":2,"capabilities":["read","plan","apply","destroy","import"]}
```

The first four capabilities are mandatory; `import` is optional. A failed
handshake does not replace the previous registration. Reinstall legacy or
unversioned entries with a v2 binary. There is no fallback to v1.

### Blood provider SDK

The `fusion_protocol` package has no cloud, CLI or host dependencies. For
workspace consumers, use a path dependency on `protocol/` with `caps: []`.
For Git consumers pin the same revision as `core/` if both are imported:

```blood
Dep { name: "fusion", source: .Git { url: "https://github.com/jrosco/fusion.git", rev: "8974cb648bcace10736fcb3cf546431588731213", path: "core" }, caps: [.Stdio] }
Dep { name: "fusion_protocol", source: .Git { url: "https://github.com/jrosco/fusion.git", rev: "8974cb648bcace10736fcb3cf546431588731213", path: "protocol" }, caps: [] }
```

These are the tested Phase 6C review pins. Prefer a merged revision or release
tag when adopting the packages after review.

- `parse_request(std.os.args())` returns an optional `Request` without running
  any operation. Invalid prefixes, arity, non-object payloads and missing import
  IDs are rejected. The provider must still decode and validate its own model.
- `arguments(request)` produces the inverse argv (no executable). `Plan` and
  `Apply` carry the desired JSON and optional observed JSON separately.
- Reply to `Metadata` using `negotiate(offer, allow_import)`. Use `Response`
  with explicit `protocol: 2, ok: true` and the operation-specific fields below.
  `outputs: .Some([])` is distinct from missing outputs. Public output pairs are
  `Attribute` records. `rejection(code, message, retryable)` creates a failure.
- `valid_response` checks the version and success/error envelope only. The
  engine checks required capabilities, observed data and action semantics.
  `mutates` identifies apply and destroy so they are never automatically retried.

The [test provider](tests/protocol_provider/main.blood) is stateless and for
contract tests only. It builds independently of `fusion_engine`.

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
for each provider subprocess. This is not a whole-plan timeout.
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
fusion state version <stack>                    # inspect HEAD without a provider
fusion state migrate <stack> [--dry-run]         # explicit schema 2 to 3 upgrade
fusion show <stack> [hash]                       # current state + rollback history
fusion rollback <stack> [hash]                   # reconcile to an earlier snapshot
fusion plugin install <name> <binary-path>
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
wrong-stack or stale plans before mutation. File plans bind to the working directory and Git
plans to the origin URL. Use explicit executable paths and the same Linux/WSL
engine build (`/proc/self/exe`). The 24-hour expiry and checksum detect mistakes,
not malicious edits. This is not a portable standalone deployment bundle.

## 7. Import (taking control of pre-existing resources)

On `apply`, if a resource is in the config but **not in state yet** and **already exists
in the cloud** (detected via `v2 read`), the engine flags it as an import — adopting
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
[ { "name": "aws/s3",  "bin": "/home/me/fusion-provider-aws/s3-provider", "protocol": 2 },
  { "name": "aws/iam", "bin": "/home/me/fusion-provider-aws/iam-provider", "protocol": 2 } ]
```

---

## 9. The strict standard (bullet summary for an AI agent)

1. **Declare** resources as typed values (`model.Resource.<Kind> { … }`); `@derive(std.Json)`.
2. **Emit** named stacks containing `{id, provider, config, depends_on}` where `config` is `std.json.encode(Resource)`.
3. **Implement** one plugin binary per resource kind (`provider` = `<vendor>/<resource>`, e.g.
   `aws/s3`). The metadata handshake receives no prefix
   (`metadata '{"protocols":[2]}'`); data ops use `v2`
   (`v2 apply`, `v2 read`, `v2 plan`, `v2 destroy`). Full contract in §5.
4. **Plan from observations** — the provider compares desired and live properties.
5. **State is a record, not a source of truth.** Config leads; engine follows.
6. **Idempotent writes, side-effect-free reads.** Credentials out of the wire.

If you can follow those six rules, you can build a config or a plugin that works with the
engine exactly the same as the built-in AWS/S3 one.