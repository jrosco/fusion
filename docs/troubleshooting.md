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
| Uncertain write | Stop; inspect [recovery guidance](../STATE.md). Do not force-unlock or repeat writes. |
