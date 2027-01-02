# Protocol troubleshooting

| Symptom | First check |
|---|---|
| `unknown operation: v2` | Branch on `metadata` first, otherwise consume `v2` before reading the operation. |
| Empty stdin | Resource providers read argv. Only external backends read a request on stdin. |
| Invalid JSON reply | Send logs to stderr, not stdout. Do not print Python dict syntax. |
| Invalid manifest | Check the outer array and decode `config` exactly once. Use `fusion config validate ./config`. |
| `schema not advertised` | Discovery is optional. Use the provider's release documentation. |
| `bad interpreter` | Check executable permissions, LF line endings and shebang. |
| Unexpected create | Verify the selected stack, backend, namespace, logical ID and permissions before applying. |
| `does not support session-v1` | The session mode is `required`. Use `auto` or `off`, or update the provider. |
| `session ended without a complete reply` | The provider crashed, or exited between requests. It must run until stdin closes. |
| `session sent unexpected extra output` | Something printed to stdout. Send logs to stderr and reply once per request. |
| `timeout after` in a session | Flush stdout after each reply, and read one line at a time instead of waiting for EOF. |
| `exceeds the 1 MiB session frame limit` | Reduce the configuration, or set the session mode to `off`. |
| `provider ... changed during this command` | The binary was replaced mid-run. Nothing further was sent; run the command again. |
| Uncertain write | Stop; inspect [recovery guidance](../STATE.md). Do not force-unlock or repeat writes. |
