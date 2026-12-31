# Write a configuration in any language

Fusion runs your executable with no arguments. Print one UTF-8 array to stdout,
diagnostics to stderr, and exit nonzero on failure. No cloud SDK or provider
code is needed. Here is a complete `config.py` for [the tutorial](getting-started.md):

```python
#!/usr/bin/env python3
import json

payload = {"File": {"name": "hello.txt", "content": "hello from Fusion"}}
resource = {"id": "file:hello.txt", "provider": "example/file",
            "config": json.dumps(payload, separators=(",", ":"))}
print(json.dumps([{"name": "dev", "resources": [resource]}]))
```

```bash
chmod +x config.py
./config.py | jq '.[0].resources[0].config | fromjson'
fusion config validate ./config.py
```

Use `JSON.stringify` in TypeScript, `json.Marshal` in Go, or `fusion.resource`
in Blood. See [all four programs](https://github.com/jrosco/fusion-provider-examples/tree/main/configs).
Only the serialization differs. Use the [manifest schema](../core/schema.json)
for the outer array, and a provider's schema for the decoded payload.

`validate` runs the program, not a sandbox. It checks all declared stacks
without reading state or installing or contacting providers. It cannot check
remote permissions, resolve live cross-stack values or predict the provider's
plan. Run `fusion plan dev ./config.py` only after reviewing provider and state
selection. [Wire reference](../PROTOCOL.md#3-the-wire-format).
