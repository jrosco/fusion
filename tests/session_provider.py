#!/usr/bin/env python3
"""Disposable provider serving the same operations over argv and v2 serve.

Every start is logged to `starts`, every operation to `ops` as
`<transport> <pid> <operation> <name>`, and every resource write to `effects`.
MODE injects one fault, limited to operation FAULT_OP and resource FAULT_NAME.
"""
import json
import os
from pathlib import Path
import sys
import time

root = Path(os.environ['CLOUD'])
mode = os.getenv('MODE', '')
fault_op = os.getenv('FAULT_OP', 'apply')
fault_name = os.getenv('FAULT_NAME', '')
serving = sys.argv[1:] == ['v2', 'serve']
transport = 'session' if serving else 'argv'


def log(name, text):
    with (root/name).open('a') as stream:
        stream.write(text + '\n')


def refusal(code, message, retryable=False):
    return dict(protocol=2, ok=False, error=dict(code=code, message=message, retryable=retryable))


def handle(operation, args):
    """Run one operation and return its v2 response."""
    config = json.loads(args[0])
    name = config['id'] if operation == 'import' else config['Item']['name']
    log('ops', f'{transport} {os.getpid()} {operation} {name}')
    time.sleep(float(os.getenv('IO_DELAY', '0')))
    if os.getenv('SLOW_NAME') == name:
        time.sleep(0.3)
    path = root/('object-' + name)
    faulty = operation == fault_op and fault_name in ('', name)
    if faulty and mode == 'refuse':
        return refusal('Denied', 'not allowed')
    if faulty and mode == 'transient':
        seen = [line.split()[2:] for line in (root/'ops').read_text().splitlines()]
        if seen.count([operation, name]) == 1:
            return refusal('Busy', 'try later', retryable=True)
    if faulty and mode == 'busy':
        return refusal('Busy', 'try later', retryable=True)
    ok = dict(protocol=2, ok=True)
    outputs = [dict(name='uid', value='generated-' + name)]
    if operation == 'read':
        if not path.exists():
            return ok | dict(exists=False)
        return ok | dict(exists=True, config=path.read_text(), outputs=outputs)
    if operation == 'import':
        if not path.exists():
            return ok | dict(exists=False)
        return ok | dict(exists=True, id=name, config=path.read_text(), outputs=outputs)
    if operation == 'plan':
        if len(args) == 1:
            return ok | dict(action='create')
        return ok | dict(action='noop' if json.loads(args[1]) == config else 'update')
    log('effects', f'{transport} {operation} {name}')
    if operation == 'apply':
        path.write_text(args[0])
        return ok | dict(outputs=outputs)
    path.unlink(missing_ok=True)
    return ok


def send(text):
    sys.stdout.write(text)
    sys.stdout.flush()


def serve():
    log('serves', str(os.getpid()))
    if mode == 'noserve':
        sys.exit(3)
    if mode == 'banner':
        send('ready\n')
    if mode == 'deaf':
        time.sleep(60)
    for line in sys.stdin:
        frame = json.loads(line)
        log('ids', frame['request_id'])
        operation = frame['op']
        config = json.loads(frame['args'][0])
        name = config['id'] if operation == 'import' else config['Item']['name']
        faulty = operation == fault_op and fault_name in ('', name)
        response = handle(operation, frame['args'])
        reply = json.dumps(dict(request_id=frame['request_id'], response=response))
        if faulty and mode == 'crash':
            sys.stderr.write('SECRET-MARKER\n')
            os._exit(1)
        elif faulty and mode == 'hang':
            time.sleep(60)
        elif faulty and mode == 'wrongid':
            send(json.dumps(dict(request_id='other', response=response)) + '\n')
        elif faulty and mode == 'truncated':
            send(reply[:-5])
            os._exit(0)
        elif faulty and mode == 'nolf':
            send(reply)
            os._exit(0)
        elif faulty and mode == 'malformed':
            send('SECRET-MARKER not json\n')
        elif faulty and mode == 'badversion':
            send(json.dumps(dict(request_id=frame['request_id'], response=dict(response, protocol=1))) + '\n')
        elif faulty and mode == 'inconsistent':
            broken = dict(response, error=dict(code='X', message='x', retryable=False))
            send(json.dumps(dict(request_id=frame['request_id'], response=broken)) + '\n')
        elif faulty and mode == 'extra':
            send(reply + '\n' + reply + '\n')
        elif faulty and mode == 'nonutf8':
            sys.stdout.buffer.write(b'\xff\xfe\n')
            sys.stdout.buffer.flush()
        elif faulty and mode == 'dupkey':
            send('{"request_id":"other",' + reply[1:] + '\n')
        elif faulty and mode == 'dupnested':
            send(reply.replace('"protocol": 2', '"protocol": 2, "protocol": 2') + '\n')
        elif faulty and mode == 'extrafield':
            send(json.dumps(dict(json.loads(reply), note='x')) + '\n')
        elif faulty and mode == 'drip':
            for char in reply:
                send(char)
                time.sleep(0.2)
        elif faulty and mode == 'flood':
            while True:
                send('x' * 65536)
        elif faulty and mode in ('limit', 'overlimit'):
            send(reply.ljust(1048576 + (mode == 'overlimit')) + '\n')
        elif faulty and mode == 'split':
            sys.stderr.write('SECRET-MARKER' * 50000)
            data = json.dumps(json.loads(reply), ensure_ascii=False).encode() + b'\n'
            for start in range(0, len(data), 7):
                sys.stdout.buffer.write(data[start:start + 7])
                sys.stdout.buffer.flush()
                time.sleep(0.001)
        elif faulty and mode == 'partial':
            # Answer, then take only part of the next request.
            send(reply + '\n')
            os.read(0, 10)
            os._exit(1)
        elif faulty and mode == 'exitafter':
            # Exit first and let a fork deliver the reply, so the engine always
            # finds this process gone before its next request.
            serving_pid = os.getpid()
            if os.fork():
                os._exit(7)
            while os.getppid() == serving_pid:
                time.sleep(0.001)
            send(reply + '\n')
            os._exit(0)
        elif faulty and mode == 'late':
            send(reply + '\n')
            time.sleep(0.02)
            send(reply + '\n')
        elif faulty and mode == 'chatty':
            send(reply + '\n')
            time.sleep(0.05)
            while True:
                send('x' * 65536)
        else:
            send(reply + '\n')
    if mode == 'linger':
        time.sleep(60)


if __name__ == '__main__':
    log('starts', 'serve' if serving else ' '.join(sys.argv[1:3]) if sys.argv[1] == 'v2' else sys.argv[1])
    if sys.argv[1] == 'metadata':
        capabilities = ['read', 'plan', 'apply', 'destroy', 'import']
        if not os.getenv('LEGACY'):
            capabilities.append('session-v1')
        print(json.dumps(dict(protocol=2, ok=True, capabilities=capabilities)))
    elif serving:
        serve()
    else:
        response = handle(sys.argv[2], sys.argv[3:])
        if mode == 'verbose' and sys.argv[2] == fault_op:
            sys.stdout.write(' ' * (130 << 20))
        print(json.dumps(response))
