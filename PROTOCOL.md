# Fusion — Protocol & Contract Specification

Choose the contract by **what your executable does**. Fusion starts a new
process for each call. A non-Blood author does not need to link the engine.

## 1. Who sends what?

| I am writing… | Fusion supplies | My executable writes to stdout |
| --- | --- | --- |
| [A configuration](docs/configs.md) | No arguments | One JSON array of named stacks |
| [A resource provider](docs/providers.md) | Separate argv strings, **not stdin** | One v2 JSON reply |
| [A storage backend](BACKEND_PROTOCOL.md) | One v1 JSON object on stdin, no arguments | One v1 JSON reply |

Keep logs on stderr. Never pass credentials in a payload. Executables are trusted
programs. **`metadata` has no prefix. All other resource provider calls start
with `v2`**, including optional `import` and `schema`. Backend protocol 1,
resource protocol 2, state schema 3 and JSON plan schema 1 are independent.

Start with the [local file walkthrough](docs/getting-started.md). Use the
[call table](#calls) as the reference when implementing a resource provider.

## 2. The resource model

`fusion.Resource` wraps the provider-specific payload with identity, provider,
dependencies and lifecycle. Its decoded shape and
validation belong to the provider. `id` is the stable logical identity within
a stack. `provider` selects an installed executable, not a language or package.
Changing the ID may schedule a deletion and creation. For the walkthrough the
payload **before** encoding is:

```json
{"File":{"name":"hello.txt","content":"hello from Fusion"}}
```

[AWS v0.12.0](https://github.com/jrosco/fusion-provider-aws/blob/v0.12.0/aws/resources.blood)
uses the same mechanism for `Bucket` and `IamRole`. Its package is `aws`, not
`model`. Use `aws.resource` to compute the logical ID and provider consistently.
AWS role placeholders use `role:<name>`, not a slash. AWS object expiration
belongs to the payload, not Fusion's resource deletion guards.

## 3. The wire format

`fusion.Resource` is the public declaration. The engine converts it to a private
record after decoding it. Unknown stack, resource, lifecycle and `StackOutput`
fields fail validation. Do not emit `protocol`, `outputs` or `sources`, even with
empty values. Provider-specific keys inside the opaque payload are unaffected.

A complete config stdout example (the optional defaults are shown):

```json
[
  {
    "name": "dev",
    "resources": [
      {
        "id": "file:hello.txt",
        "provider": "example/file",
        "config": "{\"File\":{\"name\":\"hello.txt\",\"content\":\"hello from Fusion\"}}",
        "depends_on": [],
        "lifecycle": {
          "prevent_destroy": false,
          "retain_on_delete": false
        }
      }
    ]
  }
]
```

`id` and `provider` are nonempty. `depends_on` lists IDs in the same stack.
Encode the provider object **once** into the `config` string, then serialize the
whole stack array. Fusion passes the inner JSON text as one argument after
resolving explicit references. The engine can compare fields for display;
the provider decides what the properties mean and how to reconcile them.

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

[core/schema.json](core/schema.json) is a Draft 2020-12 schema for the outer
manifest, not the provider payload. Run in a Fusion checkout with a trusted
`config.py` and `check-jsonschema` installed (`python3 -m pip install check-jsonschema`
in a virtual environment). Use a private directory for any saved manifest.

```bash
umask 077
python3 config.py > manifest.json && check-jsonschema --schemafile core/schema.json manifest.json
fusion config validate ./config.py
```

Defaults are annotations, not value insertion. Validators may ignore
`contentSchema`. The CLI executes the config, checks resource JSON, stack and
resource uniqueness, lifecycle rules, per-stack dependency graphs and reference
syntax without loading providers or state. Planning checks live producer pins;
the provider validates its own payload. Neither check proves a deployment safe.

## 4. Config contract

An executable in any language may emit §3. See [configuration examples](docs/configs.md).
This Blood example requires `fusion` Core and the `aws` package at `v0.12.0`:

```blood
namespace config

pub fn main() -> u8 needs { std.sys.Stdio } {
    let bucket = aws.Resource.Bucket { name: "my-bucket", reg: "ap-southeast-2" }
    let item = aws.resource(bucket, fusion.Options {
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

Build with `blood build config.main -o ./fusion-config`, then run
`fusion config validate ./fusion-config`. `fusion plan dev ./fusion-config`
requires an installed provider and can contact AWS. The program exits zero on
success and emits only JSON. `fusion.run()` handles this for Blood.

### Provider-owned schemas

Publishing a machine-readable payload schema is **strongly recommended, not
required**. Ship it with a versioned release, separate from the manifest schema.
Document identity, provider ID, supported fields, defaults and public outputs.
Offer typed constructors where useful. Blood model packages are optional;
Python, TypeScript, Go and other languages can produce exactly the same JSON.
Providers must still validate every request. See [schema discovery](#optional-schema-discovery).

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

### Optional schema discovery

Only advertise `schema` if you implement `v2 schema` with **no** payload.
`fusion plugin schema NAME` negotiates with the installed executable first.
Without that capability the command fails without sending a schema call.
Normal install, plan and apply do not request schemas. Return a JSON Schema
object, **not** an encoded string, for the decoded provider payload. Use Draft
2020-12. Multiple resource kinds can use `oneOf`. Example envelope:

```json
{"protocol":2,"ok":true,"schema":{"type":"object","required":["File"]}}
```

The CLI prints only the object. It validates the envelope, not the metaschema;
it never follows `$ref` URLs or enforces the document during deployment.
Prefer self-contained schemas. Use the usual structured failure on refusal.
Blood providers can check `is_schema_request` before `parse_request` and emit
`SchemaResponse` (raw JSON field); the existing `Request` enum is unchanged.
These helpers require the updated SDK. `fusion plugin test PATH` checks only
the handshake and required capabilities. It does not register or run data calls.

### Blood provider SDK

The `fusion_protocol` package has no cloud, CLI or host dependencies. For
workspace consumers, use a path dependency on `protocol/` with `caps: []`.
For Git consumers pin the same revision as `core/` if both are imported:

```blood
Dep { name: "fusion", source: .Git { url: "https://github.com/jrosco/fusion.git", rev: "17c97286f6b980d50740a0122d410f15d69d3c3a", path: "core" }, caps: [.Stdio] }
Dep { name: "fusion_protocol", source: .Git { url: "https://github.com/jrosco/fusion.git", rev: "17c97286f6b980d50740a0122d410f15d69d3c3a", path: "protocol" }, caps: [] }
```

These merged pins cover the base v2 contract, not the optional schema helpers.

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
| `v2 schema` | `schema` object | Optional, read-only; only when advertised. |
| `v2 import {"id":"remote-id"}` | `exists`; if true, `id`, `config`, `outputs` | Read-only. Return the logical ID and actual config. Optional `depends_on` lists managed IDs. |

`config` in a response is a JSON **string encoding an object**. `outputs` is an
array of unique, nonempty names and string values (`[]` if none). Example read:

```json
{"protocol":2,"ok":true,"exists":true,"config":"{\"Item\":{\"name\":\"demo\",\"version\":1}}","outputs":[{"name":"uid","value":"item-42"}]}
```

Return stable output ordering. Never return secrets in outputs, observed
configuration, diagnostics or human summaries. `fusion outputs STACK` prints
stored values; explicit cross-stack `StackOutput` references are supported (§3). A same-stack dependency orders work but does not substitute outputs.

### Session transport v1 (experimental)

Providers that advertise `session-v1` in their capabilities may also accept
operations over a persistent stdio session instead of one-shot argv invocations.
The protocol is specified in `protocol/session.blood`. The engine uses it only
when `provider_session_mode` or `FUSION_SESSION` enables it, and never by default.

Once the engine selects a session, it does not fall back to argv. A provider that
advertises `session-v1` but cannot serve it fails the command. If a mutation was
sent and no valid reply arrives, its outcome is unknown: Fusion stops and retains
the stack lock for recovery, exactly as for a lost argv reply.

**Start:** `./provider v2 serve` (no arguments, no startup banner, no ready frame).

**Framing:** one UTF-8 JSON object per line on stdin and stdout, LF-terminated.
Flush every response. No blank lines, BOM, duplicate keys, or extra frames.
The engine writes one complete request and waits for exactly one correlated
response before sending the next. A frame may be at most 1 MiB (1,048,576 bytes)
excluding its LF, in either direction. Configuration is a string inside JSON, so
quotes and backslashes are escaped again and count towards the limit. Fusion
rejects an oversized request before sending it. Planning sends desired and observed
configuration together, so a configuration is limited to roughly half a frame.

`provider_timeout_ms` covers one request, from its first byte to the complete
reply. Partial output does not extend it.

**Request envelope:**

```json
{"request_id":"1","op":"read","args":["{\"Item\":{\"name\":\"demo\"}}"]}
```

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `request_id` | string | yes | Fresh opaque ID per attempt, unique per command. Echoed verbatim. |
| `op` | string | yes | Same as argv: `read`, `plan`, `apply`, `destroy`, `import`, `schema`. |
| `args` | string[] | yes | Same opaque strings as argv arguments, in the same order. |

**Response envelope:**

```json
{"request_id":"1","response":{"protocol":2,"ok":true,"exists":true,"config":"...","outputs":[]}}
```

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `request_id` | string | yes | The engine's ID echoed back. |
| `response` | object | yes | The **existing v2 Response object** (same contract as §5 calls). |

**Lifetime:** the engine keeps one idle process per provider for the duration of a
command, and may start more for parallel work. Expect requests for different
resources on the same process, in any order, and do not rely on earlier ones.
Exit with status zero on EOF; a process still running one second later is killed.
Do not exit between requests: if a mutation was already being written, its
outcome is unknown. Processes are closed before Fusion waits for approval.

**Validation order:** parse the frame → validate `request_id`, `op`, and arity →
dispatch → return the v2 response. A malformed, oversized, or duplicate-key
frame must terminate non-zero without inventing a reply ID. A valid `request_id`
with unknown `op` or wrong arity gets exactly one `InvalidRequest` refusal:

```json
{"request_id":"3","response":{"protocol":2,"ok":false,"error":{"code":"InvalidRequest","message":"wrong argument count","retryable":false}}}
```

Keep serving after an `InvalidRequest`. `schema` takes zero args. Read-only ops
(`read`, `plan`, `import`, `schema`) use the existing retry budget.
Mutations (`apply`, `destroy`) are never auto-retried. See `fusion_protocol`
in `protocol/session.blood` for `read_session_frame`, `parse_session_frame`, `session_frame`,
`session_reply`, `session_refusal`, and `validate_session_op`. The SDK has no
cloud, CLI, or host dependencies.

**Metadata stays one-shot.** `v2 serve` never accepts a `metadata` operation.
Negotiate capabilities once via argv; the `session-v1` capability promises all
four mandatory ops plus any advertised optional ops through both transports.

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
fusion config validate <config-bin>
fusion plugin test <path>
fusion plugin schema <name>
fusion plan [stack] [config-bin] [--json] [--out FILE] [--parallelism N]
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

## 9. Implementation checklist

1. Emit a JSON array. Keep lifecycle and dependencies outside the encoded payload.
2. Match provider ID to registration and keep logical IDs stable.
3. Reply to `metadata` without a prefix. Use `v2 read`, `v2 plan`, `v2 apply`,
   `v2 destroy`, and optionally `v2 import` and `v2 schema`. See [Calls](#calls).
4. Plan from live observations, not last-applied state. Keep reads side-effect free.
5. Make writes idempotent. Distinguish definite refusals from uncertain writes.
6. Test the [local lifecycle](docs/getting-started.md), not just negotiation.
