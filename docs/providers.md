# Implement a resource provider

Build a standalone executable. No Blood package is required. Start with
[the reference implementation](https://github.com/jrosco/fusion-provider-examples/blob/main/providers/python/file.py)
and the [call table](../PROTOCOL.md#calls). Fusion starts a fresh process for
each call. Ignore stdin. Write exactly one JSON response to stdout.

| Command | Python `sys.argv[1:]` / Node `process.argv.slice(2)` |
|---|---|
| `./provider metadata '{"protocols":[2]}'` | `["metadata", "{\"protocols\":[2]}"]` |
| `./provider v2 read '{"File":{...}}'` (shape only) | `["v2", "read", lookup]` |
| `./provider v2 plan "$desired" "$observed"` | `["v2", "plan", desired, observed]` |

In Python, the operation is `sys.argv[2]` **only after** checking
`sys.argv[1] == "v2"`. Each payload is one argument. Do not split on spaces,
read JSON from stdin or pass the entire manifest. `observed` is absent on
creation, not the string `null`. The metadata response advertises at least
`read`, `plan`, `apply`, `destroy`. Add `import` or `schema` only when implemented.

1. Run `fusion plugin test ./provider`. This checks only the required handshake,
   not support for negative cases, data operations or idempotence. It executes
   your binary, so only test code you trust.
2. Test unsupported offers, missing `v2`, wrong arity and malformed JSON directly.
   Reject invalid input before accessing the resource. Never turn access denied
   into `exists:false`.
3. Register the absolute path: `fusion plugin install example/file "$PWD/provider"`.
   If advertised, `fusion plugin schema example/file` prints a [payload schema](../PROTOCOL.md#optional-schema-discovery).
4. In a disposable environment check create → no-op → external drift → update →
   delete, including a second delete. Known refusals return `ok:false` and exit
   zero. If a write may have succeeded, exit nonzero; do not retry it blindly.

Never put credentials in argv, output or state. Schemas describe valid input;
they do not replace runtime validation. For storage plugins use the separate
[stdin contract](../BACKEND_PROTOCOL.md).

## Optional session transport

Providers that process many operations per command can opt into the session-v1
transport to avoid repeated process startup. See the full specification in
[PROTOCOL.md §5](../PROTOCOL.md#session-transport-v1-experimental) and the
shared SDK in `protocol/session.blood`.

### Advertising support

Add `session-v1` to your metadata capabilities:

```json
{"protocol":2,"ok":true,"capabilities":["read","plan","apply","destroy","import","session-v1"]}
```

The engine uses sessions only when `FUSION_SESSION=1` is set. `session-v1`
promises all four mandatory operations plus any advertised optional operations
through both argv and session transports. Do not advertise `session-v1` until
you implement `v2 serve`.

### Implementing `v2 serve`

```sh
./provider v2 serve
```

No arguments. Read JSON-lines from stdin, write JSON-lines to stdout. One
request per line, one response per line, LF-terminated. Keep stdin open
between requests. Flush every response. Exit 0 on clean EOF between frames.

**Request:** `{"request_id":"<id>","op":"<op>","args":["<arg>",...]}`  
**Response:** `{"request_id":"<id>","response":<existing v2 response>}`

The `args` are the same opaque strings as argv, in the same order (minus the
executable, `v2`, and `metadata` prefix). The `response` is the existing v2
reply object — do not re-encode it as a string.

### Provider driver rules

1. Parse and validate one line at a time. Separate decoding errors from
   execution errors.
2. A valid `request_id` with unknown `op` or wrong arity gets exactly one
   `InvalidRequest` refusal. Keep serving.
3. Malformed, oversized, truncated, or duplicate-key frames → terminate
   non-zero. Do not invent a reply ID.
4. Route both drivers through one dispatcher. On uncertain mutation, stop
   immediately without a success or refusal frame.
5. Cache imports, schemas, and connections only. Never rely on earlier
   request results or assumptions about prior writes.
6. Clean EOF between frames → exit 0. EOF mid-frame or broken pipe → end
   process. The engine decides whether to checkpoint.

### Python reference

```python
import json, sys

for line in sys.stdin:
    line = line.rstrip("\n")
    if "\n" in line:
        sys.exit(1)
    try:
        frame = json.loads(line)
    except json.JSONDecodeError:
        sys.exit(1)
    rid, op, args = frame["request_id"], frame["op"], frame["args"]

    if op not in ("read", "plan", "apply", "destroy", "import", "schema"):
        print(json.dumps({"request_id": rid, "response": {
            "protocol": 2, "ok": False,
            "error": {"code": "InvalidRequest", "message": "unknown op", "retryable": False}
        }}), flush=True)
        continue

    # ... dispatch to existing v2 handler ...
    response = handle_v2(op, *args)
    print(json.dumps({"request_id": rid, "response": response}), flush=True)
```

See `tests/session_vectors.py` for independent wire-format tests (no Blood SDK).
