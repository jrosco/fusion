# Fusion state backend protocol 1

The [experimental CLI adapter](STATE.md#experimental-external-backends) implements
this protocol for disposable tests. File and Git remain built in. This interface is independent of [provider
v2](PROTOCOL.md), snapshot schema 3 and report schema 1. No provider calls,
credentials, deployment policy or snapshot decoding belong in the wire SDK.

## Framing and failure

One trusted executable per call, no arguments. Write one UTF-8 JSON object to
stdin and close it. Read one UTF-8 JSON object on stdout through EOF. Each
body is a single line, at most 1,048,576 **encoded bytes** excluding one optional
final LF. No embedded physical CR/LF, BOM, duplicate names, trailing records or
unknown fields. Member order is immaterial. Reject oversized requests before
launch, and preflight snapshot size including JSON escaping before mutation.
No chunking, truncation or argv fallback. Adapters must consume input before
writing. Never log bodies. Discard stderr; diagnostics must be sanitized.

Use a finite whole-call deadline (initial engine budget: 30 seconds), bound
both pipes and kill/reap on failure. Exit 0 for a valid result including a
structured refusal. A timeout, signal, nonzero exit, missing, malformed,
mismatched or oversized result after dispatch makes a write **uncertain**.
Stop scheduling, preserve recovery evidence and reconcile via read_head and
immutable reads. Never infer success or retry a write from a transport error.
Only retry explicitly transient reads with a bounded budget.

`python3 tests/backend_transport.py` builds a test-only Blood 0.0.25 parent
using `spawn_io`, piped stdin, `write_all`, close, drain and wait with a 1.5 s
child deadline. It exercises a Python child, a full-size body, early output
larger than a pipe, overflow, timeout and failed exit. This proves transport
feasibility on Ubuntu, **not** production sandboxing: `write_all` can internally
buffer early output. The engine instead uses nonblocking `write_some`, checks for
early output under backpressure, discards stderr and stops reading when the
frame limit is exceeded. It never puts snapshot bytes in argv.

## JSON grammar

Every request has `protocol:1` and `operation` (one tagged object). Every
reply has `protocol:1` and `result` (one tagged object). Tags are case-sensitive.
All listed keys are required. No nulls. Names below denote nonempty strings
unless otherwise specified. IDs and revisions are opaque, compared exactly.

```json
{"protocol":1,"operation":{"Metadata":{"protocols":[1]}}}
```
```json
{"protocol":1,"result":{"Metadata":{"capabilities":["validate","init","read_head","read_snapshot","write_snapshot","lock","verify_lock","commit","unlock"]}}}
```

Metadata requires no environment or storage. `protocols` is a nonempty array
of unsigned version numbers; offer 1 or receive UnsupportedProtocol. The outer
version identifies this envelope. Require all nine distinct string capabilities
above. Allow at most 64 names. Ignore additional capability names; listing and pruning are not v1 calls.

`config` is an opaque string containing a JSON object (adapter validates keys
and rejects duplicates; no embedded credentials). `target` is an object with
`config`, `identity` and `stack`. Recompute identity against config and refuse
mismatch **before** touching state. `guard` is an object with `owner` (unique
operation ID, not a username) and `revision` (current storage token). `head`
and `expected` use the empty string only for an initialized empty stack.

| Request tag | Fields | Success tag and fields |
|---|---|---|
| Validate | config | Validated: identity (no creation) |
| Init | target | Initialized: revision (create empty, absent only) |
| ReadHead | target | Control: head, revision, owner, receipt |
| ReadSnapshot | target, snapshot | Snapshot: snapshot, data |
| WriteSnapshot | target, guard, snapshot, data | Stored: snapshot |
| Lock | target, revision, owner | Locked: guard |
| VerifyLock | target, guard | Verified: guard (unchanged) |
| Commit | target, guard, expected, snapshot, receipt | Committed: guard, head, receipt |
| Unlock | target, guard | Unlocked: revision |

`data` is a string of exact UTF-8 snapshot text, including whitespace. The
engine computes the lowercase SHA-256 hex ID of the bytes for external writes
and verifies after reads; the storage adapter must verify before storing. The
SDK treats both as opaque. Only identical bytes can reuse an ID. Never return
an empty stack for a missing snapshot. A successful read echoes the requested
ID. Writes of blobs do not advance the control revision.

```json
{"protocol":1,"operation":{"Commit":{"target":{"config":"{}","identity":"fixture:west","stack":"dev"},"guard":{"owner":"op1","revision":"r2"},"expected":"","snapshot":"s1","receipt":"c1"}}}
```
```json
{"protocol":1,"result":{"Committed":{"guard":{"owner":"op1","revision":"r3"},"head":"s1","receipt":"c1"}}}
```
```json
{"protocol":1,"result":{"Failure":{"code":"RevisionConflict","message":"Refresh the control record","retryable":false}}}
```

Examples abbreviate snapshot IDs. Failure is valid for any operation and
asserts **no side effect**, except `Uncertain` which mandates recovery. Stable
codes: UnsupportedProtocol, InvalidRequest, InvalidConfig, IdentityMismatch,
Absent, AlreadyExists, MissingSnapshot, CorruptSnapshot, AccessDenied, Busy,
LostLock, RevisionConflict, Unavailable, TooLarge, Uncertain. Unknown codes
are terminal; `retryable` is boolean, true only for Unavailable on Validate,
ReadHead, ReadSnapshot or VerifyLock. Only Absent on ReadHead permits explicit
initialization. Never automatically initialize during a failed read.

## Identity, ownership and publication

Storage identity is adapter-defined, deterministic, non-secret and independent
of aliases and credentials. Compare `(type, identity, stack)` tuples, not joined
paths. Stack is one nonempty ASCII segment `[A-Za-z0-9_.-]+`, excluding `.` and `..`. Reject ambiguous aliases,
empty or traversal segments and unverified equivalence. File uses a physical
state root; Git needs a verified repository identity, not just the remote name.
For S3 canonicalize endpoint, partition, region, verified bucket owner, bucket
and application prefix. Equivalent profiles point to the same namespace. Never
infer a provider account from storage credentials. Future saved plans bind this
identity, base HEAD, adapter executable and effective settings, not a transient
lock revision. No fallback to File on lookup or validation failure.

Control always exists after Init. Empty owner means unlocked; empty receipt
means no publication yet. Keep the last commit receipt across locks. Lock only
when unlocked at the supplied revision. Verify both fields of guard. Every
control change issues a fresh, never reused revision. Commit atomically checks
owner, revision, expected HEAD and available immutable blob, then records the
new HEAD and caller's unique receipt. Echo owner, new revision, HEAD and receipt.
Unlock conditionally clears only that owner, never deleting control. No TTL.
A storage implementation must enforce these conditions, not check then overwrite.
For example S3 can CAS one generation-bearing control object with If-Match and
create with If-None-Match: *. Treat ETags as revisions, not snapshot IDs.

One serialized writer advances the guard after each success, including parallel
peer completions. Stop dispatch on failure, drain outstanding results, checkpoint
only while safe. A lost acknowledgement needs matching durable evidence including
receipt and HEAD; if unresolved keep the recovery lock. Stop the original writer
before manual intervention. This protocol fences publication, not cloud actions.

## History and transfer boundary

[Current state rules](STATE.md) remain authoritative. Preserve active HEAD,
partial checkpoints and all retained parent and producer-pin edges. Git commit,
Git blob, File digest and control revision are distinct. No destructive pruning
in v1. Detached history is outside the active chain: inventory and archive it
separately before cutover. A missing parent is not proof of pruning. Require a
verified source boundary record (namespace, stack, last retained child and
missing parent ID) or refuse transfer; legacy stores without proof must not be
guessed at. Never truncate a chain to make it validate.

[Backend transfer](STATE.md#moving-state-between-backends-sb-07) requires operators to fence all writers, inventory both directions of references,
order locks deterministically and journal `(namespace,stack,old ID) → new ID`.
Map retained parents and exact `sources[].head` pins before consumers, never
substitute a newer head. Block incomplete scope, cycles, stale active pins and
unresolved historical references. Preserve raw legacy history and provenance;
refuse if links cannot be represented without reinterpretation. Require schema 3
active heads; `state migrate` is an explicit same-store upgrade, not transfer.
Read back all mappings and bytes before publishing. Partial multi-stack publication
is not atomic: keep destinations inactive and writers fenced until verified
resume and explicit cutover. Invalidate prior plans. No provider or config calls.

## Blood SDK (SB-02)

Depend on `fusion_backend_protocol` at path `backend_protocol` with `caps: []`.
Use `std.json.encode` on `Request` or `Response`. Strip the optional final LF
before `parse_request(body)` or `parse_response(request, body)`. Both return
`Option`: None is invalid, **not** an absent namespace. A parsed `Failure` is
still an error. Use `negotiate(protocols)` for Metadata. For other operations
the caller supplies storage semantics, including config validation, digest
verification, identity and atomic ownership checks. The codec checks shape,
version, field constraints and matching replies, not the remote state itself.

Run `python3 tests/backend_sdk.py` to build [a consumer](tests/backend_consumer/main.blood)
with only this package and exercise every operation against Python vectors,
including the examples above. Its two-input harness is not an adapter.
