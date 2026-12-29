#!/usr/bin/env python3
"""Local v2 example provider. Only accesses its disposable test directory."""
import json
import os
from pathlib import Path
import sys
import time

root = Path(os.environ['CLOUD'])
operation = sys.argv[1]
with (root/'v2.calls').open('a') as log:
    print(operation, file=log)


def reply(**fields):
    print(json.dumps(dict(protocol=2, ok=True) | fields))
    sys.exit(0)


if os.getenv('SLOW') == operation:
    time.sleep(5)
if os.getenv('ERROR_OP') == operation:
    reply(ok=False, error=dict(code='Busy', message='try later', retryable=True))
if operation == 'metadata':
    assert 2 in json.loads(sys.argv[2])['protocols']
    caps = ['read', 'plan', 'apply', 'destroy', 'import']
    if os.getenv('OMIT'):
        caps.remove(os.environ['OMIT'])
    reply(protocol=int(os.getenv('VERSION', '2')), capabilities=caps)
raise AssertionError(operation)
