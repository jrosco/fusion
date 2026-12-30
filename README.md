# fusion

A shareable, schema-agnostic infrastructure-as-code engine.

Resources are opaque `{id, provider, config, depends_on}` records, diffs are by `id`, and all cloud
work is delegated to installed **provider plugins** — standalone binaries spoken to over a
JSON protocol over stdio. The engine has no idea what a "bucket" is.

Apply, destroy and rollback share one planner and executor. Each successful
provider operation is checkpointed. Read [state and recovery](STATE.md) before
using Git state or recovering an interrupted deployment.

> **Building a config or a plugin?** Start with the **[Protocol & Contract](PROTOCOL.md)** —
> the one spec that defines the resource model, the wire format, the plugin protocol, and the
> state rules.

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
fusion plan dev ./config
fusion apply dev ./config
fusion destroy dev
fusion show dev [snapshot-id]
fusion rollback dev [snapshot-id]
```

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

`--parallelism` accepts 1–32 for apply, rollback and destroy. The default is 1.
Independent operations may complete out of order. A failed wave stops the next
one, not its already running peers. See [execution and recovery](STATE.md).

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

## Source layout

Fusion is one Blood package. Run build and test commands from the repository
root. The directories group files in `namespace fusion`; they are not separate
packages and need no additional manifests.

| Location | Contents |
| --- | --- |
| Root | `package.blood`, `main.blood`, `model.blood` and `errors.blood` |
| `cli/` | Arguments, configuration, output rendering and state inspection |
| `engine/` | Dependency ordering, diffs, planning and execution |
| `state/` | Backend dispatch, file and Git persistence, locking |
| `provider/` | Provider client and plugin registry |
| `tests/` | Offline integration suite |
| `tools/` | Optional configuration adapters |

Place Blood tests beside the code they exercise, e.g. `engine/graph_tests.blood`
next to `engine/graph.blood`. Run `blood test --list` to check discovery.

## Offline verification (Ubuntu / WSL)

```sh
blood check && blood lint && blood test
python3 tests/offline.py
```

The integration suite builds its own binary and uses disposable HOME directories,
mock infrastructure and local Git remotes. No provider installation or AWS access
is required. See [the review tracker](REVIEW-GPT-6.3-astra.md) for scope.

## Building

```console
blood build fusion.main -o ./fusion
```

Written in [Blood](https://github.com/anomalyco/blood). Providers live in separate repos,
e.g. [fusion-provider-aws](https://github.com/jrosco/fusion-provider-aws).