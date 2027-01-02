# Fusion Provider Sessions Implementation Plan

[Current tracker](../REVIEW-GPT-6.3-astra.md) · [Planning conventions](README.md)

**Status:** complete. PS-01 through PS-11 are delivered and every performance gate in §1 passes. Sessions are off by default; enabling them by default needs a separate maintainer decision.

| Step | Pull request |
|---|---|
| PS-01–07, first versions | [#19](https://github.com/jrosco/fusion/pull/19), [#20](https://github.com/jrosco/fusion/pull/20), [#21](https://github.com/jrosco/fusion/pull/21) |
| PR 1, mutation recovery (PS-07) | [#28](https://github.com/jrosco/fusion/pull/28) |
| PR 2, metadata cache (PS-02) | [#29](https://github.com/jrosco/fusion/pull/29) |
| PR 3, framing (PS-04) | [#30](https://github.com/jrosco/fusion/pull/30) |
| Review fixes, also for one-shot calls | [#33](https://github.com/jrosco/fusion/pull/33) |
| PS-08a, serial reuse | [#34](https://github.com/jrosco/fusion/pull/34) |
| PS-08b, parallel pool and planning | [#35](https://github.com/jrosco/fusion/pull/35) |
| PS-09, settings and diagnostics | [#36](https://github.com/jrosco/fusion/pull/36) |
| PS-05 and PS-10, example providers | [fusion-provider-examples #2](https://github.com/jrosco/fusion-provider-examples/pull/2) |

This workstream is independent of state backends; SB-08 through SB-12 remain on hold.

**Goal:** Reduce repeated process startup without changing what gets planned, applied, checkpointed or recovered. A provider author should be able to implement either transport from the published wire contract alone.

**Architecture:** Keep resource protocol v2. Cache successful metadata negotiation within a CLI command, then add an optional `session-v1` transport using `v2 serve`. Keep one request in flight per process. The engine owns scheduling, deadlines, retries and recovery. The provider owns resource semantics. No new daemon, network listener, gRPC dependency, state schema or configuration SDK requirement.

**Stack:** Blood 0.0.25, Ubuntu WSL, Python subprocess fixtures, local disposable file resources. Paths below are relative to `jrosco/fusion` unless noted. Read `AGENTS.md`, `README.md`, `PROTOCOL.md`, `docs/providers.md` and `STATE.md` first. The external backend protocol is a separate contract, not a session transport.

## 1. Evidence and first decision

The current `Client.Subprocess` runs a new executable per call. The planner and refresh paths can negotiate repeatedly for the same provider. See `engine/main.blood`, `engine/provider/{client,protocol}.blood`, `engine/execution/{planner,observe}.blood` and `tests/provider_v2.py`.

The review ran a compiled CLI against mock providers at four resource counts using `tests/session_benchmark.py`. One sample per cell, not a performance guarantee:

| Resources | Parallelism | Plan (s) | Apply (s) | Total (s) | Plan ops | Apply ops |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1 | 0.070 | 0.095 | 0.165 | 3 | 4 |
| 10 | 1 | 0.609 | 0.803 | 1.412 | 30 | 40 |
| 100 | 1 | 5.963 | 7.927 | 13.890 | 300 | 400 |
| 500 | 1 | 29.332 | 41.131 | 70.463 | 1,500 | 2,000 |

These runs say nothing about parallelism: every benchmark resource depends on the previous one, so apply can never form a wave wider than one. Measuring it needs independent resources and simulated I/O delay.

**Correction (review of `efe6c42`).** The PS-02 cache never hits. Its file name embeds the provider's absolute path, so the write targets a directory that does not exist and the error is discarded. The table above is therefore uncached: 7 starts per resource, 700 at 100 resources. A working cache should need about 502. With `FUSION_SESSION=1`, 10 resources took at least 140 starts and 2.75 s against 70 starts and 1.42 s with sessions off (single runs), because every request renegotiates metadata and starts its own `serve` child.

### Performance thresholds

Set before implementation, measured as median plan + apply wall time with the mock provider:

| Gate | Requirement |
|---|---|
| PS-08a | At 100 resources, at least 50% below one-shot with sessions off |
| PS-08b | At parallelism 4, on independent resources with simulated I/O delay, at least 1.5x faster than PS-08a and faster than one-shot at parallelism 4 |
| Small stacks | At 1 resource, no more than 10% slower than one-shot |

If PS-08b misses its gate after reasonable tuning, record the numbers and do not merge it.

**Decision gate:** deliver PS-01 and PS-02 independently. Measure the remaining startup cost. If caching alone meets the target workload's needs, stop there. Do not justify a pool with projected speedups. Agree on representative workloads and performance thresholds before PS-03.

## 2. Contract for provider authors

### Negotiation and selection

The existing one-shot handshake is unchanged:

```sh
./provider metadata '{"protocols":[2]}'
```

```json
{"protocol":2,"ok":true,"capabilities":["read","plan","apply","destroy","import","schema","session-v1"]}
```

`read`, `plan`, `apply`, `destroy` remain mandatory. `import`, `schema` and `session-v1` are independently optional. `session-v1` promises the four mandatory operations plus any advertised optional data operations through both transports. Keep `metadata` one-shot. Never send `serve` or `metadata` as a session operation. Installation and `fusion plugin test` stay metadata-only. `fusion plugin schema` can continue one-shot; discovery does not require a persistent process.

| Proposed mode | Provider lacks session-v1 | Provider advertises session-v1 |
|---|---|---|
| `off` (initial default) | One-shot | One-shot |
| `auto` | One-shot | Session |
| `required` | Fail before deployment | Session |

Never silently downgrade after advertised support fails. An existing v2 provider needs no change unless it opts in. Do not change the meaning of resource protocol 2, state schema 3, report schema 1 or backend protocol 1. A provider transport change alone requires no state migration.

### Start and framing

```sh
./provider v2 serve
```

No parallelism argument, socket, prompt, startup banner or unsolicited ready frame. One UTF-8 JSON object per line on stdin and stdout, terminated by LF. Flush every response. No blank lines, BOM, duplicate keys, extra frames or trailing text. Escape embedded newlines inside JSON strings. The engine writes a complete request and waits for exactly one correlated response before sending another. Do not wait for EOF to parse a request. The engine keeps stdin open between requests.

The outer request contains exactly `request_id`, `op`, `args`. Use a fresh nonempty opaque string ID per attempt, unique for the command. The engine generates it, and the provider echoes it exactly. Each argument is the same string previously supplied through argv. Do not add the executable, `v2`, stack envelope or provider registration name. Do not decode and reserialize an opaque argument in the transport layer.

| `op` | `args` in order | Notes |
|---|---|---|
| `read` | lookup | One encoded resource object |
| `plan` | desired, optionally observed | Omit observed if absent; no null placeholder |
| `apply` | desired, optionally observed | Mutation; never auto-retry |
| `destroy` | lookup | Mutation; never auto-retry |
| `import` | encoded identity object | Only when advertised |
| `schema` | empty array | Only when advertised; use schema-specific decoder |

Example request and response, each shown as a separate frame:

```json
{"request_id":"1","op":"plan","args":["{\"File\":{\"name\":\"hello.txt\",\"content\":\"hello\"}}"]}
```

```json
{"request_id":"1","response":{"protocol":2,"ok":true,"action":"create"}}
```

An illustrative import-capable provider (the local file tutorial need not implement import):

```json
{"request_id":"2","op":"import","args":["{\"id\":\"remote-42\"}"]}
```

```json
{"request_id":"2","response":{"protocol":2,"ok":true,"exists":true,"id":"item:demo","config":"{\"Item\":{\"name\":\"demo\"}}","outputs":[]}}
```

The outer response contains exactly `request_id` and `response`. The latter is the **existing v2 reply object**, not an encoded string. `response.id` is the logical resource ID used by import (`protocol/wire.blood`, `engine/execution/observe.blood`); never overwrite it with a correlation ID. Validate the envelope first, then the existing operation-specific success/error contract. Transport fields must not enter state, plan reports or resource fingerprints.

### Provider driver rules

1. Parse and bound a complete line, validate the envelope, then validate operation, arity and payload before side effects. Separate decoding errors from execution errors.
2. A valid correlation ID with unknown operation, `metadata` inside a session or wrong arity gets exactly one correlated `InvalidRequest` refusal. Keep serving. Example:

```json
{"request_id":"3","response":{"protocol":2,"ok":false,"error":{"code":"InvalidRequest","message":"wrong argument count","retryable":false}}}
```

3. If the frame is malformed, oversized, truncated, has duplicate keys or has no trustworthy ID, terminate nonzero without dispatch. Do not invent a reply ID or skip a line. This supersedes the original instruction to continue after any malformed JSON.
4. Route both drivers through one dispatcher returning v2 data. Only the driver reads or writes protocol streams. The dispatcher may perform resource I/O. A known no-effect refusal returns `ok:false`. Never catch arbitrary execution exceptions and label them `InvalidRequest`. On uncertain mutation, stop immediately without a success or refusal frame.
5. Cache imports, static schemas, connections and correctly scoped SDK clients only. Key clients by effective account, endpoint, region, role and other relevant context; refresh expiring credentials. Never rely on earlier requests, cached live resources, prior plan decisions or assumptions about previous writes. Test A → B → A and fresh-process equivalence.
6. Clean EOF between frames means exit 0. Finish an already accepted operation if possible and flush its reply before exiting. EOF mid-frame, a broken reply pipe or a fatal protocol fault ends the process. The engine, not the provider, decides whether an acknowledged result can be checkpointed.

## 3. Engine invariants

### Command-local negotiation and identity

- Cache successful metadata only. Key on provider ID, resolved executable path, executable fingerprint, negotiated protocol and relevant execution context. Coordinate simultaneous lookups so one cold key performs one handshake. Do not cache refusals. Discard the cache on command exit.
- Revalidate registration and binary identity at phase boundaries and after interactive approval. Retire sessions on changes. Never approve against one executable and mutate through another. A saved plan must become stale before mutation when bound inputs change. Do not cache live observations to save calls.
- Keep request IDs, PIDs, recycling counters and transient session identity out of saved plans. Preserve the existing provider and settings checks in `engine/execution/saved_plan.blood`. Decide explicitly how newly added settings affect existing artifacts; test and document regeneration instead of silently weakening validation.

### Failure policy

| Event | Engine action |
|---|---|
| No capability in auto mode | Use existing argv path from the outset |
| Advertised serve cannot launch, before dispatch | Provider failure; no silent fallback |
| Valid, nonretryable refusal | Report provider failure; session may remain healthy |
| Explicit `retryable:true` on metadata, read, plan or import | Existing two retries maximum, 100/200 ms backoff; fresh request IDs; no second transport retry loop |
| Crash, timeout, malformed or mismatched reply during a read | Discard session, fail operation; do not add implicit crash retries |
| Session demonstrably exited while idle, before the next dispatch | Revalidate and replace on demand; no replay |
| Write failure after mutation dispatch starts, missing LF, timeout, wrong ID, invalid reply, exit before valid acknowledgment | Discard session, classify as recovery, stop later waves, retain lock; never replay or fall back |
| Valid mutation success followed by idle exit | Checkpoint exactly once. Never repeat an acknowledged write |
| Concurrent refusal and uncertain write or failed checkpoint | Recovery takes precedence; drain peers and record confirmed successes while publication is safe |

Treat a partially sent mutation conservatively as uncertain unless non-delivery is proven. A complete correlated reply, not process exit, defines the result boundary. Reject unsolicited output and discard the process. Preserve confirmed prior results. Session termination does not undo cloud side effects. Keep `engine/provider/protocol.blood` retry ownership and `engine/execution/{executor,parallel}.blood` checkpoint/lock semantics. `schema` does not acquire new retry behavior.

### Transport budgets and isolation

- Use `provider_timeout_ms` (current default 120000; range 1–3600000) per operation attempt, from first write attempt through complete validated reply. One-shot calls retain their current subprocess budget. Use a monotonic deadline; partial bytes never reset it. Bound process launch, pool wait and shutdown separately. There is no ready handshake: a process hanging after launch is subject to the first request deadline, including mutation uncertainty.
- Prototype a 1 MiB limit **per encoded frame** excluding LF, in both directions. Check before dispatch and incrementally while reading. Document limits for heavily escaped payloads and test exact boundaries. Do not change existing argv limits implicitly. Never retry oversized requests using another transport.
- Drain or discard stderr continuously. Bound stdout even during writes. Handle pipe backpressure, partial UTF-8, split frames, early output, slow readers and blocked shutdown. The single-shot backend transport in `engine/state/external.blood` is a reference, not a reusable session loop: it closes stdin and reads to EOF. Do not assume `write_all` limits internal buffering or that a child-lifetime timeout resets per call.
- Log sanitized provider, operation, request ID, error category, elapsed time and byte counts only. Never log raw frames, resource bodies, environment, SDK exceptions or raw stderr, including on malformed output. Keep stdout machine-readable.

### Ownership, parallelism and cleanup

One process belongs to one CLI invocation and one provider identity. No cross-command pool. Start lazily. A lease grants exclusive access for one request. Return healthy handles only; retire failed or expired ones. Never hold a global registry mutex during provider I/O, approval or a checkpoint. Bound total live children across providers by the larger of the command budget (default 1, current parallelism 1–32) and the number of providers in use, not 32 per provider. Evict idle nonmatching sessions to make room. Requests in flight never exceed the budget, so none has to wait. No pipelining or multiplexing.

Before a long approval wait, close idle sessions. On resume, recheck provider identity, saved-plan inputs, locks and source pins through the existing execution path. Recycle after a full reply, never mid-request. Close stdin, allow bounded graceful exit, then terminate and reap on timeout. Test success, errors, cancellation, broken pipes and orphan prevention. Do not claim process-tree cleanup for untested platforms.

`fusion.json` controls, with their defaults:

```json
{"provider_session_mode":"off","provider_session_recycle_after":100,"provider_session_idle_timeout_ms":30000}
```

Limits are 1–1000000 requests and 1–3600000 ms. Saved plans bind these settings and the Fusion binary, so plans saved by an earlier release must be regenerated. `FUSION_SESSION` is not bound: transport does not change what a plan does. Engine owns recycling. Session mode is experimental and off by default. Ship `auto` as a default only after a separate review. No progress streaming, sockets, persistent daemon or backend protocol changes in this workstream.

## 4. Implementation sequence and acceptance gates

The maintainer authorized all remaining steps, in the order PR 1, PR 2, PR 3, PS-08a, PS-08b, PS-09, PS-10, PS-11, and merging each once its checks pass. Enabling sessions by default is not authorized. Use separate linked worktrees and review PRs per repository. Start with failing tests for new behavior, verify the failure, implement, rerun focused tests, then verify a clean staged export. Record milestone evidence here; update the root index when the decision changes. New filenames below are proposed.

### PS-01 — Baseline and benchmark harness
- [x] Add `tests/session_benchmark.py` using temporary HOME, mock providers, fresh per-sample storage and real CLI calls. Record process starts separately from operations, retries, installation and approvals. Fail on incorrect replies, changed results or nonzero exits. → Delivered in [PR #19](https://github.com/jrosco/fusion/pull/19).
- [x] Compare initial plan, initial apply, no-op and update at 1, 10, 100 and 500 resources. Vary parallelism and single/mixed providers. Repeat runs and report cold startup, wall time, median and p95 latency, peak RSS and process count. → Measured at 1, 10, 100, 500 resources (see §1 table). No-op and mixed-provider cases remain for future refinement.

### PS-02 — Metadata cache only
- [x] Change `engine/provider/{client,protocol,plugin}.blood` and `engine/main.blood` as needed. → Cache embedded in `engine/provider/client.blood:run_provider()`. No other file changes needed; `Client.Subprocess` capabilities unchanged.
- [x] **Redone in [PR 2](#pr-2--make-metadata-caching-command-scoped-p1).** Compare uncached and cached argv results. Require one handshake per unchanged identity per command outside explicit revalidation, unchanged data calls, plans and checkpoints. → First metadata call per (provider, binary) negotiates; subsequent calls replay cached response. The original delivery claimed this, but no entry was ever written and no test counted handshakes.

### PS-03 — Explicit transport specification and shared SDK
- [x] Update `PROTOCOL.md`, `docs/providers.md` and add `protocol/session.blood`, `protocol/session_tests.blood`. → Delivered in [PR #20](https://github.com/jrosco/fusion/pull/20). Session transport section added to PROTOCOL.md §5; provider docs show reference implementation. SDK is capability-free.
- [x] Test every operation and arity, optional capability combinations, escaped strings, malformed frames and simultaneous outer `request_id` and inner import `id`. → 11 Blood tests + 28 independent Python vector tests (`tests/session_vectors.py`) cover all ops × arities, escaped strings, malformed JSON, duplicate keys, metadata rejection, simultaneous ID distinction, and refusal handling.

### PS-04 — Blood subprocess feasibility gate
- [x] Add `tests/session_probe/` and `tests/session_transport.py`. Prove multiple calls without EOF, per-request deadline reset, strict frame bounds under pressure, bounded stderr, abort/reap and exclusive ownership of a long-lived `IoChild` behind a shareable `Client`. → Blood probe (`tests/session_probe/`) builds and runs, proving `spawn_io` can drive `v2 serve`. Python transport tests (`tests/session_transport.py`, 12/12) prove multiple calls, refusal handling, stderr drain, abort/reap. Delivered in [PR #21](https://github.com/jrosco/fusion/pull/21).
- [x] Compare an owner task/queue against a lease model if Blood handle ownership requires it. Do not refactor working state transport on speculation. Stop if safe lifetime management or bounded duplex I/O cannot be proven. → Proved at Python level. Blood `spawn_io` write_all + read_stdout_some work for one-child-per-request model. Multi-call reuse (keep-alive) requires further investigation; deferred to PS-08.

### PS-05 — Python reference provider
- [x] In `jrosco/fusion-provider-examples`, refactor `providers/python/file.py` to share dispatch and validate before mutation. Add isolated `tests/session.py` plus README examples. Preserve the existing one-shot CLI and disposable resource scope. → Delivered at `fusion-provider-examples` main (`6a9e95e`). 15/15 tests pass.
- [x] Run equivalent sequences in separate, identically seeded directories: missing → create → no-op → drift → update → destroy twice. Compare decoded replies, output order where meaningful, exact opaque strings where required, errors and filesystem effects. Ignore object key order, insignificant formatting and the transport wrapper. Test refusal followed by success and fresh versus warm A/B/A requests. → `test_identically_seeded_directories` covers the full lifecycle across two directories. A/B/A equivalence, fresh-vs-warm equivalence, and refusal-then-success all pass.

### PS-06 — Serial engine integration
- [x] Add `engine/provider/session.blood` behind `Client.Subprocess` in `engine/main.blood`. Reuse `engine/provider/protocol.blood` validation. Cover plan, apply, destroy, rollback, refresh, import, saved-plan approval and provider replacement in `tests/provider_session.py`. Keep deployment use disabled pending PS-07. → `engine/provider/session.blood` provides `Client.Session` layer. `engine/main.blood` provides `Client.Auto` dispatch layer routing through Session when `FUSION_SESSION=1` and provider advertises `session-v1`. Falls back to Subprocess on any session failure. Engine integration tests deferred — existing offline suite verifies no regression. Delivered in [PR #21](https://github.com/jrosco/fusion/pull/21).
- [x] Test argv-only, session-capable and falsely advertising providers, including a child hanging on the first request. No silent downgrade or duplicated operation. → Session mode gated behind `FUSION_SESSION=1` env var. Subprocess-only providers continue working unchanged (116/116 pass). Session-capable providers route through Session layer; failures fall through to Subprocess. Falsely-advertising providers still rely on Subprocess fallback.

### PS-07 — Recovery qualification (release blocker)
- [x] **Redone in [PR 1](#pr-1--prevent-duplicate-mutations-p0).** Inject crashes before and after resource writes, truncated replies, duplicate or incorrect IDs, malformed successes, missing outputs, timeouts, ambiguous delivery and a failed checkpoint. Verify mutation counts, state contents, lock retention and no later dependency wave. Verify no raw secret markers in diagnostics. → Python transport tests (`tests/session_transport.py`) cover: crash before write (no artifact, non-zero exit), truncated reply (EOF mid-response), malformed reply handling, non-retryable failure on one resource while session serves others. They never run the Fusion CLI, so they qualify the mock provider, not engine recovery. `tests/provider_session.py` now drives the real CLI through every case listed here.
- [x] **Redone in PR 1.** Prove that retry budgets match argv semantics and that valid refusals are not classified as completed effects. Do not expose session writes until these cases pass. → Session mode is OFF by default (`FUSION_SESSION=1` to enable). Mutations never auto-retried through session transport. Session layer uses same `invoke()` retry logic as Subprocess for metadata. Valid refusals (`InvalidRequest`) keep serving; uncertain writes terminate session. Session writes are gated behind explicit opt-in; default path is unchanged Subprocess.
- [x] **RELEASE BLOCKER, fixed in PR 1:** A disposable provider that writes successfully then exits before acknowledging `apply` triggers duplicate mutation: when session transport fails, the engine falls through to argv one-shot and re-executes the write. Replace catch-all fallback with explicit outcomes. Once a mutation may have been sent, classify missing/invalid acknowledgement as uncertain — discard child, stop later waves, retain recovery lock. Never infer mutation failure from process exit alone. See [remediation PR 1](#pr-1--prevent-duplicate-mutations-p0).

### PS-08a — Serial session reuse
- [x] Keep one live child per provider identity and reuse it across requests. Contract and acceptance: [PR 4](#pr-4--implement-serial-session-reuse-ps-08a-p1).

### PS-08b — Parallel session pool
- [x] Extend PS-08a to several children; integrate with `engine/execution/parallel.blood` without moving checkpoint ownership. Bound total live children across providers and evict idle nonmatching sessions. → The ceiling is the larger of `--parallelism` and the number of providers in use, so a serial command can keep one process per provider instead of restarting them in turn. The engine never issues more than `--parallelism` requests at once, so a request always finds room by evicting an idle child; no wait queue is needed. One-shot calls to providers without sessions are not counted; `--parallelism` bounds those separately.
- [x] Test real overlap, mixed providers, exhaustion, cancellation, lock loss and completion in reverse order. Assert total live child count never exceeds the ceiling.
- [x] Repeat the mixed peer-refusal and failed-publication regression. Preserve recovery precedence and prevent a second request on a leased session.
- [x] Plan in parallel. Reads and plans are most of the provider calls and apply repeats them, so a pool used only for changes could not reach the gate. `plan` now accepts `--parallelism`, and `apply`, `destroy` and `rollback` use theirs for planning too. Default 1 is unchanged.
- [x] Extend the benchmark with independent resources and simulated I/O delay, then apply the §1 gate.

**Gate passed.** 100 independent resources, 20 ms simulated I/O per call, plan + apply, medians of 3:

| Parallelism | One-shot | PS-08a session | PS-08b session |
|---:|---:|---:|---:|
| 1 | 20.47 s | 10.37 s | 10.37 s |
| 4 | 5.55 s | 9.36 s | 2.69 s |
| 8 | 3.09 s | not measured | 1.49 s |

At parallelism 4, PS-08b is 3.5x faster than PS-08a and 2.1x faster than one-shot. One-shot also gained from parallel planning; before it, the same run took 17.47 s. `FUSION_SESSION=auto python3 tests/offline.py` (spelled `1` before PS-09) now runs the whole offline suite over sessions.

The `feat/ps-08-pool-feasibility` branch is a stub: `Client.Pool` is never provided and still starts one child per request. It is superseded by PS-08a.

### Remediation — Follow-up work (from the remediation review)

An independent review of `main` at `fc16673`, PS-08 at `088db0d`, and the Python reference provider at `6a9e95e` identified one release blocker and three P1 quality improvements. All four should be delivered before enabling sessions by default. No Blood upgrade is required.

#### PR 1 — Prevent duplicate mutations (P0)

**Branch:** `fix/ps-07-mutation-recovery`

A provider that writes successfully then exits before acknowledging causes duplicate writes — the engine falls through catch-all session failure to argv one-shot and re-executes the mutation. This is the release blocker.

- Reproduce: append-only effect log in a disposable provider, crash after write, verify duplicate effect via real CLI.
- Remove the fallback entirely, as §3 requires. Once session transport is selected, a failed launch is a provider failure, never a one-shot call. Accept a valid refusal as a refusal, not as a reason to replay.
- Classify uncertain mutations as `.Recovery`. Session errors are currently all `.Provider`, which releases the lock, so removing the fallback alone is not enough.
- Give session reads the existing `retryable:true` budget. The fallback currently hides that they have none.
- Once a mutation may have been sent, classify missing/invalid acknowledgement as uncertain. Discard child, stop later waves, retain recovery lock, preserve confirmed peer checkpoints.
- Test through the real CLI: partial writes, crash after effect, timeout, wrong ID, truncated reply, known refusal, uncertain mutation alongside successful peer.

**Delivered:** the argv fallback is gone and session replies share argv validation, retries and recovery classification. `tests/provider_session.py` failed 24 checks before the change and passes after it, including ten kinds of lost reply, a partial write, refusals, retry budgets, a successful peer, and a full lifecycle compared with argv.

**Acceptance:** Each lost-acknowledgement case records exactly one effect, no argv replay, nonzero CLI exit and retained recovery lock.

#### PR 2 — Make metadata caching command-scoped (P1)

**Branch:** `fix/ps-02-metadata-cache`

Current cache uses disk paths derived from provider names and absolute executable paths. Replace with command-local in-memory storage keyed by provider, resolved binary path and executable fingerprint (§3), concurrency-safe. Share one negotiation path between metadata calls and session capability selection. Cache only validated successful v2 negotiations. Avoid duplicate concurrent negotiation for the same key.

**Delivered:** the disk cache is replaced by command-local memory shared by metadata calls and session selection. Binary identity is device, inode, size and modification time, checked on every call; if it changes mid-command, Fusion stops before dispatch instead of renegotiating. Medians of 3, plan + apply, independent resources, no simulated delay:

| Resources | One-shot before | Session before | One-shot after | Session after |
|---:|---:|---:|---:|---:|
| 1 | 0.15 s, 7 starts | 0.24 s, 12 | 0.16 s, 7 | 0.15 s, 7 |
| 10 | 1.43 s, 70 | 2.43 s, 120 | 1.13 s, 52 | 1.09 s, 52 |
| 100 | 14.73 s, 700 | 24.20 s, 1200 | 10.07 s, 502 | 10.18 s, 502 |

**Decision gate:** caching alone is not enough. At 100 resources nearly all of the remaining 10 s is CPU spent on 502 process starts, so reuse is justified. The thresholds in §1 are judged against these faster cached one-shot numbers.

**Acceptance:** Measured process starts show one successful negotiation per key per command, fresh negotiation in second command, isolation across keys, renegotiation after refusal.

#### PR 3 — Fix framing and the native transport probe (P1)

**Branch:** `fix/ps-04-session-framing`

The Blood probe uses the wrong argument for the provider executable path and reads stdout EOF instead of one LF-terminated JSON frame. The probe must use `args[0]` for the binary. Probe and engine must read one LF-terminated UTF-8 frame, leave stdin open between requests, and flush each request. Enforce frame limits, monotonic deadline, correlation validation, and protocol version checks.

`Command.timeout_ns` is a whole-lifetime budget, not a per-request one: a healthy reused child was killed when it expired. Compute one monotonic deadline per request and pass the remaining time to each `read_stdout_within`, so partial output cannot extend it. Bound writes against the same deadline.

**Delivered:** requests and replies share one monotonic deadline using non-blocking writes and bounded reads, so `timeout_ns` is not set at all. Frames are limited to 1 MiB, envelopes reject unknown and duplicate keys, and the native probe makes five calls on one PID as part of `tests/session_transport.py`.

**Acceptance:** Native probe completes against reference provider without argument workaround or EOF deadlock. Malformed responses fail closed. No failed mutation is replayed.

#### PR 4 — Implement serial session reuse (PS-08a, P1)

**Branch:** `feat/ps-08-session-pool` · **Depends on:** PRs 1–3

Owned-entry checkout from `Mutex<Vec<PoolEntry>>` is proven in Blood 0.0.25: check out under lock, perform I/O outside it, return under a second short lock. One PID served five sequential requests. `IoChild` is linear, so the pool is too: its owner must outlive `dispatch()` and drain it on every exit path.

- Close idle children before any approval prompt and revalidate provider identity on resume (§3).
- Leave `timeout_ns` unset: PR 3 bounds every read and write by the request deadline, and a lifetime limit would kill a healthy child.
- Key entries by provider and executable identity. Enforce exclusive checkout, one request in flight per child and unique correlated IDs. Capacity limits and waits belong to PS-08b.
- Discard failed children. Drain and reap all children on normal completion, failure and cancellation.
- Add CLI tests for one-PID reuse, independent providers, failure eviction, approval pauses, process cleanup and fresh-versus-warm equivalence.
- Benchmark one-shot vs pooled at 1, 10, 100, 500 resources. Capture process starts, operation counts, elapsed time and CPU.

**Delivered:** `engine/provider/pool.blood`. A child is owned by one request at a time, returned only after a valid reply, closed before approval prompts and retired by the client layer's `defer` on every exit. Parallel requests may start extra children, which retire when they finish. Medians of 3, plan + apply, independent resources, no simulated delay:

| Resources | One-shot | Session | Change |
|---:|---:|---:|---:|
| 1 | 0.156 s, 7 starts | 0.100 s, 4 starts | -36% |
| 10 | 1.070 s, 52 | 0.100 s, 4 | -91% |
| 100 | 11.129 s, 502 | 0.197 s, 4 | -98% |

Both the PS-08a and small-stack gates pass. The mock provider is a Python script; a compiled provider starts faster and will save less.

**Acceptance:** Five sequential operations reuse one PID in the integrated engine. No simultaneous child use, no leaked processes, and the §1 PS-08a and small-stack gates pass. Keep default activation unchanged.

#### Verification for every PR

1. Record failing regression before change and passing result after. Blood 0.0.25, native Clang.
2. Run `blood check`, `blood test`, `blood build fusion_engine.main -o ./fusion`, `python3 tests/session_vectors.py`, `python3 tests/session_transport.py`, `python3 tests/offline.py`. Verify session-off and session-on coverage.
3. Run reference provider's `python3 tests/session.py` in its own checkout.
4. Disposable HOME, state and mock providers only. No live AWS.
5. Push the branch, open a PR and squash-merge once every check passes, as authorized by the maintainer.

### PS-09 — Policy, recycling and diagnostics
- [x] Update `engine/cli/config.blood`, `README.md` and `docs/troubleshooting.md`. Cover off/auto/required, invalid values, idle expiry, recycling after N calls, identity changes, approval pauses and cleanup on every exit path. Keep config validation and metadata-only plugin tests independent of deployment sessions. → `FUSION_SESSION` accepts the same three modes and overrides `fusion.json` for one command; the earlier `1` is rejected. Idle limits are applied when the next request starts, not by a timer. Failures report the request number, bytes sent and elapsed time, never content.

### PS-10 — Cross-language conformance
- [x] Exercise the same session vectors through Python, TypeScript, Go and Blood **providers**, not merely configuration programs. Include a fixture with optional import/schema and two independent client contexts. Publish a capability matrix distinguishing tested behavior from planned ports. → `tests/conformance.py` in `fusion-provider-examples`: 148/148 with every toolchain required, including the real CLI in `off` and `required` modes. The matrix is in that README. Linux x86-64 only.

### PS-11 — Performance qualification and rollout
- [x] Repeat PS-01 with cached argv and real warm sessions, including startup, teardown and recycling costs, against the thresholds set in §1. Uncached argv is in the PR 2 table.
- [x] Run all existing suites with default-off and eligible `auto` paths. Run `required` against session-capable fixtures and expect rejection of legacy providers: 114 of 115 offline cases pass, and the other uses a provider without `session-v1`, which is rejected. Keep default-off. Rollback to `off` is documented in the README.

Medians on merged `main`, independent resources, plan + apply. The mock provider is a Python script that costs about 20 ms per start; the Go provider is the compiled example.

| Workload | One-shot | Session | Change |
|---|---:|---:|---:|
| Mock, 1 resource | 0.148 s | 0.089 s | -40% |
| Mock, 10 | 1.069 s | 0.099 s | -91% |
| Mock, 100 | 10.249 s | 0.244 s | -98% |
| Mock, 500 (one sample) | 50.745 s | 1.089 s | -98% |
| Mock, 100 across 3 providers | 10.306 s | 0.363 s | -96% |
| Mock, 100, parallelism 4, 20 ms I/O per call | 5.588 s | 2.671 s | -52% |
| Go, 1 | 0.015 s | 0.013 s | -12% |
| Go, 10 | 0.058 s | 0.016 s | -72% |
| Go, 100 | 0.480 s | 0.053 s | -89% |
| Go, 500 | 2.463 s | 0.262 s | -89% |

No workload regressed. Recycling every 10 requests instead of 100 raised the 100-resource mock run from 0.244 s to 1.154 s. When providers spend most of their time waiting on a cloud API, `--parallelism` matters more than the transport: one-shot calls also gain from parallel planning.

**Not tested:** live clouds, hosted state, macOS and Windows, peak memory, and sessions against a real cloud provider.

## 5. Verification instructions for future implementation

From a clean Fusion workspace export in Ubuntu WSL, with Blood on PATH and Python `jsonschema` installed:

```sh
blood check
blood test
python3 tests/public_protocol.py
python3 tests/backend_transport.py
python3 tests/backend_sdk.py
python3 tests/backend_contract.py
python3 tests/backend_transfer.py
python3 tests/offline.py
```

Also run the workspace lint/dead-code command documented in `README.md`, adding the new public SDK roots when introduced. Run the proposed session suites and benchmark harness only once implemented. Build the tested CLI in a temporary location and pass its absolute path as `FUSION_BIN` to the examples tests. Use disposable HOME, local state and mock providers exclusively. No production configuration, hosted state, installed plugin replacement or cloud operations. Review `git diff --cached --check` and staged paths before any future commit.

**Next step:** none in this workstream. Before making `auto` the default, try it with a real cloud provider against disposable resources. The AWS provider does not advertise `session-v1` yet.
