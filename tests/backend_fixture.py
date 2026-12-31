#!/usr/bin/python3
"""Disposable SQLite backend v1 fixture; never use with live state."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import uuid


def reply(tag, **fields):
    if os.getenv('DROP_REPLY') == tag:
        sys.exit(2)
    print(json.dumps(dict(protocol=1, result={tag: fields}), ensure_ascii=False))
    sys.exit(0)


def fail(code):
    reply('Failure', code=code, message='fixture refusal', retryable=False)


def token():
    return uuid.uuid4().hex


assert len(sys.argv) == 1
call = json.load(sys.stdin)
assert call['protocol'] == 1
(op, args), = call['operation'].items()
if op == 'Metadata':
    if 1 not in args['protocols']:
        fail('UnsupportedProtocol')
    reply('Metadata', capabilities=['validate', 'init', 'read_head', 'read_snapshot',
                                    'write_snapshot', 'lock', 'verify_lock', 'commit', 'unlock'])
target = args.get('target', args)
config = json.loads(target['config'])
if set(config) != {'root'} or not Path(config['root']).is_absolute():
    fail('InvalidConfig')
root = Path(config['root']).resolve()
identity = 'fixture:' + str(root)
if op == 'Validate':
    reply('Validated', identity=identity)
if target['identity'] != identity:
    fail('IdentityMismatch')
stack = target['stack']
if not re.fullmatch(r'[a-zA-Z0-9_.-]+', stack) or stack in ('.', '..'):
    fail('InvalidRequest')
path = root / (stack + '.db')
if op == 'Init':
    root.mkdir(parents=True, exist_ok=True)
elif not path.exists():
    fail('Absent')
db = sqlite3.connect(path)
query = db.execute
query('BEGIN IMMEDIATE')
if op == 'Init':
    if query("SELECT name FROM sqlite_master WHERE name='control'").fetchone():
        fail('AlreadyExists')
    revision = token()
    query('CREATE TABLE control(head, revision, owner, receipt)')
    query('CREATE TABLE blobs(id TEXT PRIMARY KEY, data TEXT)')
    query('INSERT INTO control VALUES (?, ?, ?, ?)', ('', revision, '', ''))
    db.commit()
    reply('Initialized', revision=revision)
head, revision, owner, receipt = query('SELECT * FROM control').fetchone()
if op == 'ReadHead':
    reply('Control', head=head, revision=revision, owner=owner, receipt=receipt)
snapshot = args.get('snapshot')
blob = query('SELECT data FROM blobs WHERE id=?', (snapshot,)).fetchone()
if op == 'ReadSnapshot':
    if not blob:
        fail('MissingSnapshot')
    reply('Snapshot', snapshot=snapshot, data=blob[0])
new = token()
if op == 'Lock':
    if owner or revision != args['revision']:
        fail('Busy')
    owner = args['owner']
    result = ('Locked', dict(guard=dict(owner=owner, revision=new)))
elif not owner or args['guard'] != dict(owner=owner, revision=revision):
    fail('LostLock')
elif op == 'VerifyLock':
    reply('Verified', guard=args['guard'])
elif op == 'WriteSnapshot':
    data = args['data']
    if hashlib.sha256(data.encode()).hexdigest() != snapshot or (blob and blob[0] != data):
        fail('CorruptSnapshot')
    query('INSERT OR IGNORE INTO blobs VALUES (?, ?)', (snapshot, data))
    db.commit()
    reply('Stored', snapshot=snapshot)
elif op == 'Commit':
    if os.getenv('REFUSE_COMMIT') or args['expected'] != head or not blob:
        fail('RevisionConflict')
    head, receipt = snapshot, args['receipt']
    result = ('Committed', dict(guard=dict(owner=owner, revision=new), head=head, receipt=receipt))
elif op == 'Unlock':
    owner = ''
    result = ('Unlocked', dict(revision=new))
else:
    fail('InvalidRequest')
query('UPDATE control SET head=?,revision=?,owner=?,receipt=?', (head, new, owner, receipt))
db.commit()
reply(result[0], **result[1])
