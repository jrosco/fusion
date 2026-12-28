# fusion

A shareable, schema-agnostic infrastructure-as-code engine.

Resources are opaque `{id, provider, config}` records, diffs are by `id`, and all cloud
work is delegated to installed **provider plugins** — standalone binaries spoken to over a
JSON protocol over stdio. The engine has no idea what a "bucket" is.

State is **content-addressed**: every apply writes an immutable, hash-addressed snapshot,
and a single `HEAD` pointer marks the current one. Rollback is moving the pointer; audit is
walking the parent chain. State lives in `.fusion-state/` inside your app directory (co-located
with your config).

> **Building a config or a plugin?** Start with the **[Protocol & Contract](PROTOCOL.md)** —
> the one spec that defines the resource model, the wire format, the plugin protocol, and the
> state rules.

## Install a provider

```console
fusion plugin install aws ./aws-provider
```

## Usage

```console
fusion plan   [config-bin]   # render config, diff vs state, check drift
fusion apply  [config-bin]   # reconcile the cloud to config, checkpoint state
fusion destroy               # tear down every applied resource
fusion show                  # current state + rollback history
fusion rollback              # move the state pointer back one commit
```

## Building

```console
blood build fusion.main -o ./fusion
```

Written in [Blood](https://github.com/anomalyco/blood). Providers live in separate repos,
e.g. [fusion-provider-aws](https://github.com/jrosco/fusion-provider-aws).