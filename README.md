# fusion

Current release: **0.0.2-alpha**.

A shareable, schema-agnostic infrastructure-as-code engine.

Resources are opaque `{id, provider, config, depends_on}` records, diffs are by `id`, and all cloud
work is delegated to installed **provider plugins** — standalone binaries spoken to over a
JSON protocol using argv and stdout. The engine has no idea what a "bucket" is.

Apply, destroy and rollback share one planner and executor. Each successful
provider operation is checkpointed. Read [state and recovery](STATE.md) before
using Git state or recovering an interrupted deployment.

## Start here

| I want to… | Guide |
|---|---|
| Try Fusion without AWS | [Local file walkthrough](docs/getting-started.md) |
| Declare infrastructure in my language | [Write a config](docs/configs.md) |
| Add a cloud service | [Write a provider](docs/providers.md) |
| Implement storage | [Backend v1](BACKEND_PROTOCOL.md) |
| Look up exact arguments and replies | [Protocol reference](PROTOCOL.md#calls) |
| Diagnose unexpected results | [Troubleshooting](docs/troubleshooting.md) |

## Design principles

These principles drive every design decision. Read them before proposing changes.

- **Agent-first.** AI agents consume Fusion (generate configs, run plans, read `--json` output)
  and extend it (author providers against the JSON/stdio protocol, compose the SDKs with clean
  capability boundaries). The protocol spec is the interface; an agent should build a provider
  or drive a deployment loop without reading engine internals.
- **Schema agnostic.** Provider-specific knowledge never enters the engine. Diffs on `id`
  alone, routes on `provider` alone.
- **Config is the source of truth.** State is a record of what happened. The engine never
  mutates configuration.
- **Fail closed.** Silent fallbacks, default-true booleans, and swallowed errors are
  anti-patterns. Non-interactive runs say no. Unknown fields reject.
- **Explicit over implicit.** Dependencies are declared. Lifecycle guards are opt-in.
  Provider negotiation is explicit. Migration steps are explicit.
- **Correctness before features.** Reliability work (checkpoints, locking, atomic writes)
  ships before new capabilities.
- **Offline verifiability.** If it can't be tested without cloud credentials, it's not done.
- **Breaking changes over compatibility debt (pre-1.0).** Update everything together.
  No deprecated helpers. But never discard state silently.
- **Atomicity and idempotence.** Atomic file replacement, conditional Git refs, checkpoint
  each operation. A partial deployment leaves a recoverable trail, not a silent hole.
- **Transparent planning.** Plan shows exactly what will change. Fusion executes exactly the
  operations shown in the approved plan.
- **Minimal host surface.** SDK packages declare only the capabilities they need. Only the
  engine binary touches files, processes, and the network.

## Install a provider

```console
fusion plugin install aws/s3 /absolute/path/to/s3-provider
fusion plugin install aws/iam /absolute/path/to/iam-provider
```

Installation runs the provider to [negotiate v2](PROTOCOL.md#provider-protocol-v2).
Use trusted binaries. Reinstall any v1 or unversioned entry with a v2 provider;
`--negotiate` is no longer needed or accepted. A failed handshake leaves the
previous registration intact.

**State upgrade:** Normal operations require schema 3 and v2 providers. Back up
state first. For schema 2 snapshots containing only v2 resources, run these
commands from your application directory, reviewing the preview before migration:

```console
fusion state version dev
fusion state migrate dev --dry-run
fusion state migrate dev
fusion show dev
```

Migration writes a new snapshot, not cloud resources. Never delete state or edit
version numbers to bypass validation. See [upgrade and recovery](STATE.md#schema-2-to-3).

## Usage

```console
fusion --version
fusion plan dev ./config
fusion apply dev ./config
fusion destroy dev
fusion show dev [snapshot-id]
fusion rollback dev [snapshot-id]
```

See [moving state between backends](STATE.md#moving-state-between-backends-sb-07) for `fusion backend migrate`, dry runs, maintenance requirements and recovery. This is not a schema upgrade or an automatic cutover.

### Review and apply a saved plan

```sh
fusion plan dev ./config --json
fusion plan dev ./config --out dev.fplan
fusion plan show dev.fplan --json
fusion apply dev ./config --plan dev.fplan --parallelism 4
```

Plans are **local and by reference**. Keep the original configuration program,
providers, engine and state available. The plan records the ordered operation
fingerprints and a report, not raw resource settings. Apply reconstructs operations
under the lock and refuses a mismatch. It does not run commands from the plan file.
Plans expire after 24 hours and cannot be overwritten. Create a new plan rather
than editing one. `--plan` does not skip import, replacement or apply confirmation.

`--parallelism` accepts 1–32 for plan, apply, rollback and destroy. It limits
concurrent provider calls, including reads and plans. The default is 1.
Independent operations may complete out of order. A failed wave stops the next
one, not its already running peers. See [execution and recovery](STATE.md).

### Provider sessions (experimental)

By default Fusion starts a provider process for every call. Providers that
advertise `session-v1` can instead serve a whole command from a few processes.
Enable it in `fusion.json`:

```json
{"provider_session_mode":"auto"}
```

| Mode | Provider without `session-v1` | Provider with `session-v1` |
|---|---|---|
| `off` (default) | One process per call | One process per call |
| `auto` | One process per call | Session |
| `required` | Fails before any change | Session |

`FUSION_SESSION=off|auto|required` overrides the mode for one command. To roll
back, set the mode to `off`; state and provider installations do not change. If a
command reported an uncertain write, follow [recovery](STATE.md) first. Changing
the mode does not resolve it.

Two optional limits replace provider processes between requests:
`provider_session_recycle_after` (requests, default 100) and
`provider_session_idle_timeout_ms` (default 30000).

### Protect resources and read another stack’s outputs

These fields belong to the **engine manifest**, not a provider’s typed resource.
For example, the following synthetic stamp protects `app` and reads a public
output from a previously deployed `network` stack in the same backend:

```json
{
  "id": "app",
  "provider": "example/service",
  "lifecycle": {"prevent_destroy": true},
  "config": "{\"Service\":{\"endpoint\":{\"StackOutput\":{\"stack\":\"network\",\"resource\":\"gateway\",\"output\":\"url\"}}}}"
}
```

Use `retain_on_delete` instead to remove the resource from tracking without
deleting it. These are mutually exclusive. To disable a guard, leave the resource
in the manifest, remove its guard, review the plan and explicitly apply with
`--allow-unprotect` before removing or replacing it. AWS model v0.11.1 offers `stamp_protected` and
`stamp_retained` for these guards. S3 expiration rules do not protect buckets.
See [the manifest contract](PROTOCOL.md).

### Using v2 providers

`plan` and `apply` read live properties and ask the provider to decide between
create, update, no-op and replacement. A `-/+` step **destroys before creating**.
It requires `--allow-replace` in addition to normal confirmation, even with
`--auto-apply`. Fusion refuses to replace resources with tracked dependents.

```console
fusion import dev vendor/resource remote-id
fusion refresh dev
fusion outputs dev
```

`import` records one existing resource without applying configuration. Add its
logical ID and configuration to the desired stack **before the next apply**, or
Fusion will plan its removal. `refresh` records observed properties and outputs
for a fully v2 stack without changing the cloud. `outputs` displays recorded
public attributes; it does not invoke providers. The next `plan` still compares
live infrastructure against the desired configuration.

### Migration: explicit dependencies

The engine no longer scans provider data for `role:` strings. Before applying
an existing AWS stack, encode dependencies in the config, e.g.
`model.stamp_depends(bucket, ["role:app"])`. Otherwise resource order may change.
Existing snapshot dependencies remain readable. For older configs, use the
optional Python 3 adapter instead of handing `./config` directly to Fusion:

```sh
fusion plan dev /absolute/path/to/fusion/tools/aws-config
fusion apply dev /absolute/path/to/fusion/tools/aws-config
```

The adapter reads `./config` in the app directory, or the executable set in
`FUSION_AWS_CONFIG`. It preserves explicit edges and adds legacy role references.
Review the plan before applying. This does not change the provider protocol.

## Configuration SDK

Use the `fusion` package in `core/` from an application or provider model.
It only needs standard I/O for `fusion.run`; it does not import the engine or a
cloud client. For a local workspace with `core/` and a sibling application,
add this dependency to the application’s `package.blood`:

```blood
Dep { name: "fusion", source: .Path { path: "../core" }, caps: [.Stdio] }
```

For a Git dependency, select `path: "core"` at a revision containing the SDK.
Use `fusion.resource(id, provider, typed_payload, options)` with a provider
payload that implements `std.Json`. For example, an application can protect a
resource and declare a dependency in the same call:

```blood
fusion.resource("app", "mock", data, fusion.Options {
    depends_on: ["peer"],
    lifecycle: fusion.Lifecycle { prevent_destroy: true },
})
```

Use `fusion.Options {}` for default behaviour. `retain_on_delete` is an
alternative to protection, not an additional flag. See the [complete offline
example](tests/sdk/main.blood) and [manifest contract](PROTOCOL.md#4-config-contract).
The fixture uses a mock provider. The AWS provider (v0.12.0+) uses the shared SDK;
see [fusion-provider-aws](https://github.com/jrosco/fusion-provider-aws).

## Provider SDK

Provider authors can depend on `fusion_protocol` (`protocol/`, `caps: []`)
without linking the CLI or importing a cloud model. Use `parse_request` for
argv, `negotiate` for metadata, `Response` for successful results and
`rejection` for structured errors. The SDK has no host permissions. Your
executable owns process I/O, resource validation and cloud calls.

See the [v2 contract](PROTOCOL.md#provider-protocol-v2) and [standalone Blood
provider fixture](tests/protocol_provider/main.blood). The fixture also consumes
`core/` to exercise both packages; real providers need it only if they use the
configuration API. This does not change provider installation or state versions.

## Source layout

Run commands from the workspace root. The CLI binary is still named `fusion`.

| Location | Contents |
| --- | --- |
| `core/` | Public `fusion` SDK: declarations, inputs and manifest emission |
| `protocol/` | Public `fusion_protocol` SDK: v2 requests, negotiation, replies and errors |
| `engine/` | `fusion_engine` entry point, internal resources, snapshots and errors |
| `engine/cli/` | Arguments, config decoding and rendering |
| `engine/execution/` | Dependencies, references, planning and execution |
| `backend_protocol/` | [State backend v1 wire SDK](BACKEND_PROTOCOL.md); [experimental external adapter](STATE.md#experimental-external-backends) |
| `engine/state/` | File and Git persistence, locking and migrations |
| `engine/provider/` | Provider client and plugin registry |
| `tests/` | Offline integration suite and isolated SDK consumer |
| `tools/` | Optional configuration adapters |

Place Blood tests beside the code they exercise. Run `blood test --list` to check discovery.

## Offline verification (Ubuntu / WSL)

```sh
blood check && blood test
blood lint --dead --entry fusion_engine.main --entry fusion.run --entry fusion.stack --entry fusion.resource --entry fusion.literal --entry fusion.output_ref --entry fusion_protocol.parse_request --entry fusion_protocol.negotiate --entry fusion_protocol.is_schema_request --entry fusion_backend_protocol.parse_request --entry fusion_backend_protocol.parse_response --entry fusion_backend_protocol.negotiate
python3 tests/backend_transport.py
python3 tests/backend_sdk.py
python3 tests/backend_contract.py
python3 tests/backend_transfer.py
python3 tests/offline.py
# Additional schema and CLI checks (Python jsonschema 4.x):
python3 tests/public_protocol.py
```

The integration suite builds its own binary and uses disposable HOME directories,
mock infrastructure and local Git remotes. No provider installation or AWS access
is required. See [the review tracker](REVIEW-GPT-6.3-astra.md) for scope.

## Building

```console
blood build fusion_engine.main -o ./fusion
```

Written in [Blood](https://github.com/anomalyco/blood). Providers live in separate repos,
e.g. [fusion-provider-aws](https://github.com/jrosco/fusion-provider-aws).
