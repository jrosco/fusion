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
