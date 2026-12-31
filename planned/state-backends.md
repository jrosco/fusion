# State backends (SB)

**SB-01–07 merged. SB-08–12 on hold.** Resume only on explicit maintainer
request. [Tracker](../REVIEW-GPT-6.3-astra.md) · [Current state guide](../STATE.md)

This is the shared backlog for the former 5C, 5D and 5H work. File and Git
are built in. External adapters require explicit opt-in for disposable tests.
The resource provider for S3 buckets is not a state backend.

## Remaining milestones

- [ ] SB-08 — Amazon S3 backend. Confirm language and repository before implementation. Test conditional writes, conflicts, access denial, lost acknowledgements and recovery offline. Live qualification requires separate approval.
- [ ] SB-09 — State export, import and recovery. Protect private bundles against overwrite, verify scope and graph before restore, require a stopped writer and matching owner/revision for manual unlock, and start with report-only pruning.
- [ ] SB-10 — MinIO and Cloudflare R2. Qualify each separately against the backend conformance suite; require native conditional writes.
- [ ] SB-11 — HTTP backend. Require atomic ownership checks and conditional publication, not just object storage.
- [ ] SB-12 — PostgreSQL backend. Test transaction isolation, competing writers and lost connections against the same contract.

## Delivered and verified offline

[SB-01–02, #12](https://github.com/jrosco/fusion/pull/12) `1052e0f` ·
[SB-03–04, #13](https://github.com/jrosco/fusion/pull/13) `de44c95` ·
[SB-05–06, #14](https://github.com/jrosco/fusion/pull/14) `5c1cdfe` ·
[SB-07, #15](https://github.com/jrosco/fusion/pull/15) `e2a8b83`.

- [x] SB-01: [v1 specification](../BACKEND_PROTOCOL.md), identity and history boundaries, and Blood ↔ Python transport probe (1 MiB, backpressure, failure and timeout).
- [x] SB-02: independent `fusion_backend_protocol` SDK (`caps: []`), negotiation and request-bound reply validation. Python vectors exercise every operation without the engine.
- [x] SB-03: separate backend registry, v1 negotiation, executable digest checks and named profiles. `init` selects a validated profile without creating a stack.
- [x] SB-04: [experimental adapter](../STATE.md#experimental-external-backends), explicit stack initialization, conditional publication and disposable SQLite fixture. Offline cases cover serial checkpoints, rollback, failed acknowledgements, changed binaries, corrupt blobs and frame limits.
- [x] SB-05: [conditional publication conformance](../tests/backend_contract.py), competing CLI clients, parallel checkpointing and recovery precedence on mixed failures. Tested with disposable SQLite only.
- [x] SB-06: external saved plans bind namespace, adapter digest, effective settings, base and producer heads. Rechecked after interactive approval; lock revisions excluded.
- [x] SB-07: [dependency-aware transfer](../STATE.md#moving-state-between-backends-sb-07). File, local Git and disposable SQLite tested in both directions. Preview, exact historical pins, journalled resume, stale-plan rejection and manual cutover. External inventories require operator attestation. Pruned or untranslatable chains are refused, not silently shortened.

The [transfer suite](../tests/backend_transfer.py) covers disposable File, local
Git and SQLite stores. These results do not qualify remote object storage.
