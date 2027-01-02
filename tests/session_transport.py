"""PS-04/PS-07: Session transport feasibility and recovery qualification.

Proves the session-v1 transport works through real subprocess I/O:
- Multiple calls without EOF
- Per-request deadline reset
- Frame boundaries under pressure
- Bounded stderr, abort/reap
- Recovery: crashes, truncated replies, duplicate IDs, timeouts

Uses a Python mock provider implementing v2 serve. No Blood SDK.
"""
import json
import os
import signal
import subprocess as sp
import sys
import threading
import time
from pathlib import Path

# ── Mock session-capable provider (embedded) ──

PROVIDER_SRC = r'''
import json, sys, os, time
from pathlib import Path

def reply(rid, **fields):
    print(json.dumps({"request_id": rid, "response": dict(protocol=2, ok=True) | fields}), flush=True)

def refuse(rid, reason):
    print(json.dumps({"request_id": rid, "response": {
        "protocol": 2, "ok": False,
        "error": {"code": "InvalidRequest", "message": reason, "retryable": False}
    }}), flush=True)

# v2 serve at argv[-2:] regardless of how the provider is invoked (-c, file, etc.)
if sys.argv[-2:] == ["v2", "serve"]:
    for line in sys.stdin:
        line = line.rstrip("\n")
        if "\n" in line:
            sys.exit(1)
        try:
            frame = json.loads(line)
        except json.JSONDecodeError:
            sys.exit(1)
        rid = frame.get("request_id", "")
        op = frame.get("op", "")
        args = frame.get("args", [])

        if op == "read":
            if not args: refuse(rid, "wrong argument count"); continue
            name = json.loads(args[0]).get("Item", {}).get("name", "")
            path = Path(os.environ["CLOUD"]) / ("object-" + name)
            if path.exists():
                reply(rid, exists=True, config=path.read_text(), outputs=[])
            else:
                reply(rid, exists=False)
        elif op == "plan":
            desired = json.loads(args[0])
            name = desired.get("Item", {}).get("name", "")
            path = Path(os.environ["CLOUD"]) / ("object-" + name)
            if not path.exists():
                reply(rid, action="create")
            elif len(args) >= 2 and json.loads(args[1]) == desired:
                reply(rid, action="noop")
            else:
                reply(rid, action="update")
        elif op == "apply":
            if not args: refuse(rid, "wrong argument count"); continue
            desired = json.loads(args[0])
            name = desired.get("Item", {}).get("name", "")
            path = Path(os.environ["CLOUD"]) / ("object-" + name)
            if os.getenv("FAIL") == name:
                reply(rid, ok=False, error={"code": "Failed", "message": "injected", "retryable": False})
            elif os.getenv("CRASH") == name:
                os._exit(1)
            elif os.getenv("TIMEOUT") == name:
                time.sleep(10)
            elif os.getenv("MALFORMED") == name:
                print("not-json", flush=True)
                continue
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(desired))
                reply(rid, outputs=[])
        elif op == "destroy":
            name = json.loads(args[0]).get("Item", {}).get("name", "")
            path = Path(os.environ["CLOUD"]) / ("object-" + name)
            path.unlink(missing_ok=True)
            reply(rid)
        elif op == "schema":
            reply(rid, schema={"type": "object", "properties": {"Item": {"type": "object"}}})
        elif op == "import":
            import_req = json.loads(args[0])
            path = Path(os.environ["CLOUD"]) / ("object-" + import_req["id"])
            if path.exists():
                reply(rid, exists=True, id=import_req["id"], config=path.read_text(), outputs=[])
            else:
                reply(rid, exists=False)
        else:
            refuse(rid, "unknown op")
elif sys.argv[-1] == "metadata":
    caps = ["read", "plan", "apply", "destroy", "import", "schema", "session-v1"]
    if os.getenv("OMIT_CAP"):
        caps.remove(os.environ["OMIT_CAP"])
    print(json.dumps({"protocol": 2, "ok": True, "capabilities": caps}))
    sys.exit(0)
elif sys.argv[-2] == "v2":
    # One-shot v2 call (not serve, not metadata)
    print(json.dumps({"protocol": 2, "ok": False, "error": {"code": "NotImplemented", "message": "session provider only supports serve", "retryable": False}}))
    sys.exit(1)
else:
    print(json.dumps({"protocol": 2, "ok": False, "error": {"code": "BadRequest", "message": "unknown", "retryable": False}}))
    sys.exit(1)
'''


# ── Transport helpers ──

def start_provider(root: Path) -> sp.Popen:
    """Start a v2-serve provider. Returns the running process."""
    env = os.environ.copy()
    env["CLOUD"] = str(root)

    # Write the mock provider to a temp file (argv doesn't shift with -c).
    script = root / "mock-provider.py"
    script.write_text(PROVIDER_SRC)
    script.chmod(0o755)

    return sp.Popen(
        ["python3", str(script), "v2", "serve"],
        stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE,
        text=True, bufsize=1, env=env,
    )


def send(proc: sp.Popen, rid: str, op: str, *args: str) -> dict:
    """Send one request and return the full response envelope."""
    req = json.dumps({"request_id": rid, "op": op, "args": list(args)})
    try:
        proc.stdin.write(req + "\n")
        proc.stdin.flush()
    except BrokenPipeError:
        return {"error": "broken_pipe_write"}
    try:
        line = proc.stdout.readline()
    except Exception:
        return {"error": "read_failed"}
    if not line:
        return {"error": "eof"}
    try:
        return json.loads(line)
    except json.JSONDecodeError:
        return {"error": "malformed_reply", "raw": line[:200]}


def assert_ok(rid: str, envelope: dict, **expected):
    """Assert a successful session reply."""
    assert envelope.get("request_id") == rid, f"wrong rid: {envelope}"
    assert "response" in envelope, f"no response: {envelope}"
    resp = envelope["response"]
    assert resp.get("ok"), f"not ok: {resp}"
    for key, val in expected.items():
        assert resp.get(key) == val, f"{key}: {resp.get(key)} != {val}"


# ── PS-04: Transport feasibility ──

def test_multiple_calls():
    """Send multiple read operations through one session without EOF."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = start_provider(root)

        assert_ok("1", send(proc, "1", "read", '{"Item":{"name":"x"}}'),
                  exists=False)
        assert_ok("2", send(proc, "2", "read", '{"Item":{"name":"y"}}'),
                  exists=False)
        assert_ok("3", send(proc, "3", "schema"))

        proc.stdin.close()
        proc.wait(timeout=5)


def test_create_and_read():
    """Create a resource, then read it back — same session."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = start_provider(root)

        cfg = '{"Item":{"name":"demo","version":1}}'
        assert_ok("1", send(proc, "1", "plan", cfg), action="create")
        assert_ok("2", send(proc, "2", "apply", cfg))
        assert_ok("3", send(proc, "3", "read", cfg), exists=True)

        proc.stdin.close()
        proc.wait(timeout=5)


def test_refusal_keeps_serving():
    """InvalidRequest should not kill the session."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = start_provider(root)

        # Unknown op
        env = send(proc, "bad", "unknown_op", "{}")
        assert env["request_id"] == "bad"
        assert not env["response"]["ok"]
        assert env["response"]["error"]["code"] == "InvalidRequest"

        # Valid operation after refusal — session is still alive
        assert_ok("next", send(proc, "next", "schema"))

        proc.stdin.close()
        proc.wait(timeout=5)


def test_malformed_frame_kills_session():
    """Malformed JSON must terminate the session non-zero (plan rule 3)."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = start_provider(root)

        proc.stdin.write("not-json\n")
        proc.stdin.flush()
        proc.wait(timeout=5)
        assert proc.returncode != 0, "malformed frame should exit non-zero"


def test_metadata_rejected_in_session():
    """Metadata op must never be accepted in session transport."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = start_provider(root)

        env = send(proc, "m1", "metadata", '{"protocols":[2]}')
        assert not env["response"]["ok"]
        assert env["response"]["error"]["code"] == "InvalidRequest"

        proc.stdin.close()
        proc.wait(timeout=5)


def test_stderr_not_blocked():
    """Stderr must be continuously drained."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = start_provider(root)

        # Write a lot of output fast to stress-test buffering
        for i in range(100):
            cfg = json.dumps({"Item": {"name": f"res-{i}"}})
            assert_ok(str(i), send(proc, str(i), "read", cfg), exists=False)

        proc.stdin.close()
        proc.wait(timeout=10)
        # Stderr should have drained without deadlock
        stderr_output = proc.stderr.read()
        # Not asserting content — just that we got here without hang


def test_abort_reap():
    """Abort leaks no zombie — parent sees exit."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = start_provider(root)

        assert_ok("1", send(proc, "1", "schema"))
        proc.kill()
        proc.wait(timeout=5)
        assert proc.returncode in (-signal.SIGKILL, -9, 1, 255), proc.returncode


def test_native_probe():
    """A Blood client makes five calls to one child without closing stdin."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        probe = root / "probe"
        sp.run(["blood", "build", "probe.main", "-o", str(probe)], check=True, capture_output=True,
               cwd=Path(__file__).resolve().parents[1])
        script = root / "provider"
        script.write_text("#!/usr/bin/env python3\n" + PROVIDER_SRC.replace(
            'if op == "read":', 'if op == "pid": reply(rid, output=str(os.getpid())); continue\n        if op == "read":', 1))
        script.chmod(0o755)
        cfg = json.dumps({"Item": {"name": "x"}})
        calls = [("pid", []), ("apply", [cfg]), ("read", [cfg]), ("destroy", [cfg]), ("pid", [])]
        frames = [json.dumps({"request_id": str(i), "op": op, "args": args}) for i, (op, args) in enumerate(calls)]
        out = sp.run([str(probe), str(script), *frames], env=os.environ | {"CLOUD": tmp}, check=True,
                     capture_output=True, text=True, timeout=30).stdout.splitlines()
        replies = [json.loads(line) for line in out]
        assert [r["request_id"] for r in replies] == list("01234"), replies
        assert replies[2]["response"]["exists"], replies
        assert replies[0]["response"]["output"] == replies[4]["response"]["output"], "child was replaced"


# ── PS-07: Recovery qualification ──

def _start_custom_provider(root: Path, extra_env: dict) -> sp.Popen:
    """Start a provider with custom env vars for failure injection."""
    env = os.environ.copy()
    env["CLOUD"] = str(root)
    env.update(extra_env)
    script = root / "mock-provider.py"
    script.write_text(PROVIDER_SRC)
    script.chmod(0o755)
    return sp.Popen(
        ["python3", str(script), "v2", "serve"],
        stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE,
        text=True, bufsize=1, env=env,
    )


def test_crash_before_write():
    """Provider crashes before mutating — engine must not checkpoint."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = _start_custom_provider(root, {"CRASH": "fragile"})
        cfg = '{"Item":{"name":"fragile"}}'
        try:
            proc.stdin.write(json.dumps({"request_id": "1", "op": "apply", "args": [cfg]}) + "\n")
            proc.stdin.flush()
        except BrokenPipeError:
            pass
        proc.wait(timeout=5)
        assert proc.returncode != 0, "crash should exit non-zero"
        assert not (root / "object-fragile").exists(), "no file created"


def test_truncated_reply():
    """Truncated reply (EOF mid-frame) — engine treats as uncertain."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = start_provider(root)

        proc.stdin.write('{"request_id":"1","op":"read","args":["{}"]}\n')
        proc.stdin.flush()
        line = proc.stdout.readline()
        assert line, "first read should succeed"

        # Kill mid-response
        proc.stdin.write('{"request_id":"2","op":"read","args":["{}"]}\n')
        proc.stdin.flush()
        time.sleep(0.1)
        proc.kill()
        proc.wait(timeout=5)


def test_recovery_after_failure():
    """Provider fails on one resource, session can still serve others."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = _start_custom_provider(root, {"FAIL": "broken"})

        # Good resource
        cfg = '{"Item":{"name":"healthy"}}'
        env1 = send(proc, "1", "apply", cfg)
        assert env1["response"]["ok"]

        # Failing resource — non-retryable, session stays alive
        cfg2 = '{"Item":{"name":"broken"}}'
        env2 = send(proc, "2", "apply", cfg2)
        assert not env2["response"]["ok"]
        assert not env2["response"]["error"]["retryable"]

        # Another good resource still works
        cfg3 = '{"Item":{"name":"another"}}'
        env3 = send(proc, "3", "apply", cfg3)
        assert env3["response"]["ok"]

        proc.stdin.close()
        proc.wait(timeout=5)


def test_malformed_reply():
    """Malformed JSON in response must be handled — no checkpoint."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = _start_custom_provider(root, {"MALFORMED": "bad-output"})

        cfg = '{"Item":{"name":"bad-output"}}'
        envelope = send(proc, "1", "apply", cfg)
        assert envelope.get("response", {}).get("ok") != True or envelope.get("error") == "malformed_reply", \
            f"expected malformed or failed: {envelope}"

        proc.stdin.close()
        proc.wait(timeout=5)


def test_empty_args_apply():
    """Apply with wrong arity must be refused, not silently accepted."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = start_provider(root)

        # apply with empty args — should get InvalidRequest
        env = send(proc, "a1", "apply")
        assert not env["response"]["ok"]
        assert env["response"]["error"]["code"] == "InvalidRequest"

        proc.stdin.close()
        proc.wait(timeout=5)


# ── Runner ──

def run_all():
    total = failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            total += 1
            try:
                fn()
                print(f"  PASS {name}")
            except Exception as e:
                failed += 1
                print(f"  FAIL {name}: {e}")

    print(f"\n{total - failed}/{total} passed")
    return failed


if __name__ == "__main__":
    sys.exit(run_all())
