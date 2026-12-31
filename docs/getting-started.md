# Try Fusion without a cloud account

Use an absolute `fusion` executable on PATH (not an alias pointing to another
checkout), Python 3 and Bash on Linux or WSL. Clone the [reference examples](https://github.com/jrosco/fusion-provider-examples)
next to Fusion, then start a fresh shell in `fusion-provider-examples`.

```bash
git clone https://github.com/jrosco/fusion-provider-examples.git
cd fusion-provider-examples
```


Use a CLI build containing `fusion config validate` and `fusion plugin schema`.
Read trusted example code before executing it.

## 1. Talk to a provider

Run these blocks in the **same Bash shell**. Use a separate shell so changing HOME
does not affect your normal plugin registry. Use a brand-new directory: the
provider owns `hello.txt` in `FUSION_DEMO_DIR` and destroy removes that file.

```bash
set -eu
repo="$PWD"
provider="$repo/providers/python/file.py"
config="$repo/configs/python/config.py"
work=$(mktemp -d)
export HOME="$work" FUSION_DEMO_DIR="$work"
cd "$work"
echo "Disposable demo: $work"
body='{"File":{"name":"hello.txt","content":"hello from Fusion"}}'
"$provider" metadata '{"protocols":[2]}'
"$provider" v2 schema
"$provider" v2 read "$body"
"$provider" v2 plan "$body"
```

Only `metadata` omits `v2`. Each call prints one JSON object. Expect the
capabilities, a payload schema, `"exists":false` and `"action":"create"`.
None of those calls writes a resource. The quoted body is one argument, not
stdin. Do not send the stack or the outer string's JSON escapes.

## 2. Let Fusion make those calls

```bash
"$config"
fusion config validate "$config"
fusion plugin test "$provider"
fusion plugin install example/file "$provider"
fusion plugin schema example/file
fusion plan dev "$config" --json
fusion apply dev "$config" --auto-apply
cat hello.txt; echo
fusion show dev
fusion plan dev "$config" --json
```

The config prints a stack array. Its `provider` must match the installed name.
`config` is a string inside that array. The first plan proposes creation;
the second has an empty `operations` array. `--auto-apply` skips confirmation
only for this disposable demonstration. Omit it for interactive review.

## 3. Repair drift and remove the example

```bash
printf 'changed outside Fusion' > hello.txt
fusion plan dev "$config"
fusion apply dev "$config" --auto-apply
test "$(cat hello.txt)" = 'hello from Fusion'
fusion destroy dev --auto-apply
test ! -e hello.txt
echo "Done. Remove the disposable directory printed above when finished."
```

Close the disposable shell to restore your normal HOME. If you see a bad
interpreter error, use LF line endings and make the scripts executable.
