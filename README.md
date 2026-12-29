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
fusion plugin install aws ./aws-provider
```

## Usage

```console
fusion plan dev ./config
fusion apply dev ./config
fusion destroy dev
fusion show dev [snapshot-id]
fusion rollback dev [snapshot-id]
```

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