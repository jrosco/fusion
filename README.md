# ichor

A shareable, schema-agnostic infrastructure-as-code engine.

Resources are opaque `{id, provider, config}` records, diffs are by `id`, and all cloud
work is delegated to installed **provider plugins** — standalone binaries spoken to over a
JSON protocol over stdio. The engine has no idea what a "bucket" is.

State is **content-addressed**: every apply writes an immutable, hash-addressed snapshot,
and a single `HEAD` pointer marks the current one. Rollback is moving the pointer; audit is
walking the parent chain. State lives in `.ichor-state/` inside your app directory (co-located
with your config).

## Install a provider

```console
ichor plugin install aws ./aws-provider
```

## Usage

```console
ichor plan   [config-bin]   # render config, diff vs state, check drift
ichor apply  [config-bin]   # reconcile the cloud to config, checkpoint state
ichor destroy               # tear down every applied resource
ichor show                  # current state + rollback history
ichor rollback              # move the state pointer back one commit
```

## Building

```console
blood build ichor.main -o ./ichor
```

Written in [Blood](https://github.com/anomalyco/blood). Providers live in separate repos,
e.g. [ichor-provider-aws](https://github.com/jrosco/ichor-provider-aws).