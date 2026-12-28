# iac

A shareable, schema-agnostic infrastructure-as-code engine.

Resources are opaque `{id, provider, config}` records, diffs are by `id`, and all cloud
work is delegated to installed **provider plugins** — standalone binaries spoken to over a
JSON protocol over stdio. The engine has no idea what a "bucket" is.

State is **content-addressed**: every apply writes an immutable, hash-addressed snapshot,
and a single `HEAD` pointer marks the current one. Rollback is moving the pointer; audit is
walking the parent chain. State lives in `.iac-state/` inside your app directory (co-located
with your config).

## Install a provider

```console
iac plugin install aws ./aws-provider
```

## Usage

```console
iac plan   [config-bin]   # render config, diff vs state, check drift
iac apply  [config-bin]   # reconcile the cloud to config, checkpoint state
iac destroy               # tear down every applied resource
iac show                  # current state + rollback history
iac rollback              # move the state pointer back one commit
```

## Building

```console
blood build iac.main -o ./iac
```

Written in [Blood](https://github.com/anomalyco/blood). Providers live in separate repos,
e.g. [iac-provider-aws](https://github.com/jrosco/iac-provider-aws).