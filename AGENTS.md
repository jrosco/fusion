# Working on Fusion

Fusion is a provider-neutral infrastructure engine written in Blood. Start in the
repository root. Read [README.md](README.md) for usage — especially the
[design principles](README.md#design-principles) — [PROTOCOL.md](PROTOCOL.md)
for the wire contract and [STATE.md](STATE.md) before changing state or locking.

## Working agreements

- Check `git status -sb` and the active branch first. Preserve unrelated changes.
  Use a feature branch and a separate worktree for substantial work. Never commit
  directly to `main` or merge a pull request without explicit approval.
- For review-only requests, report findings without changing files. For changes,
  keep commits focused and report what was tested and what remains unverified.
- Update [the review tracker](REVIEW-GPT-6.3-astra.md) when completing tracked
  work. Keep the original findings as history, not a description of current code.
- Do not run against live AWS, hosted state refs or real app configurations without
  explicit permission. Even `plan` runs a config binary and queries providers.
  Never commit credentials, state snapshots, compiled binaries or local manifests.

## Code layout and style

Keep `backend_protocol/` independent (`caps: []`). Its v1 wire contract is
[BACKEND_PROTOCOL.md](BACKEND_PROTOCOL.md), not the provider argv interface.

Run Blood commands from the workspace root. `core/` (`namespace fusion`) is
an independently consumable configuration SDK. Keep it free of engine and
provider dependencies. `protocol/` (`namespace fusion_protocol`) is the shared
v2 wire contract and must keep `caps: []`. Do not duplicate request/response
types in the engine. Keep subprocess execution, timeout, recovery and retry
policy in the engine. `engine/` (`namespace fusion_engine`) owns the binary,
private state records and runtime services. Its subdirectories are `cli/`,
`execution/`, `state/` and `provider/`. Declare public manifest fields in core;
never accept protocol selections, pins or generated outputs from config.

Follow the [Blood style guide](https://github.com/anomalyco/blood/blob/dev/docs/style.md).
Use live APIs supported by the installed compiler, not unshipped target syntax.
Use LF line endings, explicit visibility, full names, borrowed slices for read-only
sequences, and typed `needs` and `fails`. Put tests next to the implementation in
`*_tests.blood`. Keep the naming checks in `blood-lint.json` enabled.

## Invariants to protect

- Treat provider configuration as opaque. Dependencies come from `depends_on`;
  provider-specific inference belongs in config code or adapters such as
  `tools/aws-config`. Preserve protocol keys, including `why` on provider errors.
- Plan and execute the same operations. Apply dependencies first and delete
  dependents first. Keep apply, destroy and rollback on the shared executor.
- Acquire the stack lock before refreshing authoritative state for a mutation.
  Checkpoint each successful operation. Never prune the active snapshot.
- Preserve atomic file replacement, Git ownership checks and conditional ref
  updates. Failed publication must stop execution and preserve recovery state.
  Do not clear a lock or overwrite divergent state to make a test pass.

## Verification

Use Ubuntu WSL on Windows. Run from the package root with Blood on `PATH`.
For a Windows-created linked worktree, run repository Git commands on Windows;
the Linux tests create their own disposable Git repositories.

```sh
blood check && blood test && python3 tests/offline.py
blood lint --dead --entry fusion_engine.main --entry fusion.run --entry fusion.stack --entry fusion.resource --entry fusion.literal --entry fusion.output_ref --entry fusion_protocol.parse_request --entry fusion_protocol.negotiate --entry fusion_backend_protocol.parse_request --entry fusion_backend_protocol.parse_response --entry fusion_backend_protocol.negotiate
python3 tests/backend_transport.py
python3 tests/backend_sdk.py
python3 tests/provider_session.py
FUSION_SESSION=auto python3 tests/offline.py
```

The offline suite builds `fusion_engine.main` in a temporary directory and uses mock
providers, isolated home directories and local Git remotes. It needs no cloud
credentials. Use `blood test --list` after moving tests. For bug fixes, reproduce
the failure before changing the implementation, then add regression coverage.
Run `git diff --cached --check` and inspect the staged paths before committing.
