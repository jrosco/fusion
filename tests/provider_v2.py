#!/usr/bin/env python3
"""Local v2 example provider. Only accesses its disposable test directory."""
import json
import os
from pathlib import Path
import sys
import time

root = Path(os.environ['CLOUD'])
if sys.argv[1:] == ['v2', 'serve']:
    # Run each request as a one-shot call, so both transports behave identically.
    import subprocess
    for line in sys.stdin:
        frame = json.loads(line)
        done = subprocess.run([sys.executable, __file__, 'v2', frame['op'], *frame['args']],
                              stdout=subprocess.PIPE, text=True)
        if done.returncode:
            sys.exit(1)
        print('{"request_id":%s,"response":%s}' % (json.dumps(frame['request_id']), done.stdout.strip()), flush=True)
    sys.exit(0)
if sys.argv[1] != 'metadata':
    assert sys.argv.pop(1) == 'v2'
operation = sys.argv[1]
with (root/'v2.calls').open('a') as log:
    print(operation, file=log)


def reply(**fields):
    print(json.dumps(dict(protocol=2, ok=True) | fields))
    sys.exit(0)


if os.getenv('SLOW') == operation:
    time.sleep(5)
if os.getenv('TRANSIENT') == operation and (root/'v2.calls').read_text().splitlines().count(operation) == 1:
    reply(ok=False, error=dict(code='Retry', message='transient', retryable=True))
if os.getenv('ERROR_OP') == operation:
    reply(ok=False, error=dict(code='Busy', message='try later', retryable=True))
if operation == 'metadata':
    assert json.loads(sys.argv[2])['protocols'] == [2]
    if os.getenv('VERSION') == '1':
        reply(protocol=1, capabilities=['exists','apply','destroy'])
    caps = ['read', 'plan', 'apply', 'destroy', 'import']
    if os.getenv('FUSION_SESSION', 'off') != 'off':
        caps.append('session-v1')
    if os.getenv('OMIT'):
        caps.remove(os.environ['OMIT'])
    reply(protocol=int(os.getenv('VERSION', '2')), capabilities=caps)
if os.getenv('WRONG') == operation:
    reply(protocol=1)
config = json.loads(sys.argv[2])
if operation == 'import':
    name = config['id']
    path = root / ('object-' + name)
    if not path.exists():
        reply(exists=False)
    reply(exists=True, id=name, config=path.read_text(),
          outputs=[dict(name='uid',value='generated-' + name)])
name = config['Item']['name']
path = root / ('object-' + name)
outputs = [{'name':'uid', 'value':os.getenv('UID_VALUE', 'generated-' + name)}]
if os.getenv('DUPLICATE'):
    outputs *= 2
if operation == 'read':
    if not path.exists():
        reply(exists=False)
    if os.getenv('INCOMPLETE'):
        reply(exists=True)
    reply(exists=True, config=path.read_text(), outputs=outputs)
if operation == 'plan':
    if len(sys.argv) == 3:
        action = 'create'
    else:
        observed = json.loads(sys.argv[3])
        old = root / ('object-' + observed['Item']['name'])
        assert observed == json.loads(old.read_text())
        action = 'noop' if observed == config else 'update'
        if observed['Item']['name'] != name:
            if path.exists():
                reply(ok=False,error=dict(code='Conflict',message='occupied',retryable=False))
            action = 'replace'
    reply(action=os.getenv('ACTION', action))
if operation in ('apply', 'destroy'):
    with (root/'calls').open('a') as log:
        print(operation, name, file=log)
    if os.getenv('TRACE'):
        for event in ('start','finish'):
            with (root/'events').open('a') as events:
                print(event,name,file=events)
            if event == 'start':
                if os.getenv('BARRIER') and name in ('parent', 'peer'):
                    expected = 'finish peer' if name == 'parent' else 'start parent'
                    deadline = time.monotonic() + 5
                    while expected not in (root/'events').read_text().splitlines():
                        assert time.monotonic() < deadline
                        time.sleep(0.01)
                else:
                    time.sleep(0.25)
    if os.getenv('FAIL') == operation + ':' + name:
        reply(ok=False,error=dict(code='Failed',message='forced failure',retryable=False))
if operation == 'apply':
    if len(sys.argv) == 4:
        assert json.loads(sys.argv[3]) == json.loads(path.read_text())
    path.write_text(json.dumps(config))
    if os.getenv('UNCERTAIN') == 'timeout':
        time.sleep(5)
    if os.getenv('UNCERTAIN') == 'malformed':
        reply()
    reply(outputs=outputs)
if operation == 'destroy':
    path.unlink(missing_ok=True)
    reply()
raise AssertionError(operation)
