"""Run with python3 tests/offline.py on Linux. No cloud or network required."""
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

BUILD = tempfile.TemporaryDirectory()
BIN = Path(BUILD.name) / 'fusion'
sp.run(['blood', 'build', 'fusion.main', '-o', BIN], check=True)


def resource(name, *deps, version=1):
    return dict(id=name, provider='mock', depends_on=list(deps),
                config=json.dumps({'Item': dict(name=name, version=version)}))


P = resource('parent')
C = resource('child', 'parent')


class Engine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = dict(PATH='/usr/bin:/bin', HOME=tmp.name, CLOUD=tmp.name,
                        GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file')
        self.script('config', '#!/bin/sh\ncat desired\n')
        self.script('provider', """#!/usr/bin/python3
import os, sys, json, pathlib
root = pathlib.Path(os.environ['CLOUD'])
op = sys.argv[1]
item = json.loads(sys.argv[2])['Item']
name = item['name']
path = root / ('live-' + name)
with (root/'calls').open('a') as log:
    print(op, name, file=log)
if os.getenv('FAIL') == op + ':' + name:
    sys.exit(1)
if op == 'apply':
    path.write_text(str(item['version']))
if op == 'destroy':
    path.unlink(missing_ok=True)
print(json.dumps({'ok':True,'exists':path.exists()}))
""")
        self.cli('plugin', 'install', 'mock', self.root/'provider')
        self.desired(P, C)

    def script(self, name, text):
        path = self.root/name
        path.write_text(text)
        path.chmod(0o755)

    def desired(self, *rs):
        (self.root/'desired').write_text(json.dumps([dict(name='dev', resources=rs)]))

    def cli(self, *args, ok=True, **env):
        p = sp.run([BIN, *args], env={**self.env, **env}, cwd=self.root,
                   text=True, capture_output=True, timeout=15, stdin=sp.DEVNULL)
        self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def apply(self, **kw):
        return self.cli('apply', 'dev', '--auto-apply', **kw)

    def calls(self):
        return [s for s in (self.root/'calls').read_text().splitlines()
                if not s.startswith('exists ')]

    def test_invalid_config(self):
        for value in ('{', '{"backend":"bad"}', '{"state_retention":0}'):
            with self.subTest(value=value):
                (self.root/'fusion.json').write_text(value)
                self.apply(ok=False)
                self.assertFalse((self.root/'calls').exists())

    def test_override(self):
        (self.root/'fusion.json').write_text('{"backend":"git"}')
        self.cli('apply', '--state-backend', 'file', 'dev', '--auto-apply')
        self.assertIn('mock:child', self.cli('show','dev','--state-backend','file'))
        self.cli('show','dev','--state-backend','oops',ok=False)

    def test_duplicates(self):
        self.desired(P, P)
        self.apply(ok=False)
        self.assertFalse((self.root/'calls').exists())

    def test_partial_apply(self):
        self.apply(ok=False, FAIL='apply:child')
        self.assertIn('mock:parent', self.cli('show','dev'))
        self.apply()
        self.assertEqual(self.calls(), ['apply parent','apply child','apply child'])

    def test_partial_destroy(self):
        self.apply()
        self.cli('destroy','dev','--auto-apply',ok=False,FAIL='destroy:parent')
        self.assertNotIn('mock:child', self.cli('show','dev'))

    def test_partial_rollback(self):
        self.apply()
        self.cli('destroy','dev','--auto-apply')
        self.cli('rollback','dev','--auto-apply',ok=False,FAIL='apply:child')
        self.assertIn('mock:parent', self.cli('show','dev'))

    def test_order(self):
        self.apply()
        self.desired()
        self.apply()
        self.assertEqual(self.calls()[-2:], ['destroy child','destroy parent'])

    def test_repair(self):
        self.apply()
        (self.root/'live-child').unlink()
        self.assertIn('drift', self.cli('plan','dev'))
        self.apply()
        self.assertEqual(self.calls()[2:], ['apply child'])

    def test_unchanged(self):
        self.apply()
        self.desired(P, resource('child','parent',version=2))
        self.apply()
        self.assertEqual(self.calls()[2:], ['apply child'])

    def test_atomic_head(self):
        self.apply()
        head = self.root/'.fusion-state/dev/HEAD'
        with head.open() as pinned:
            old = head.read_text()
            self.desired(P)
            self.apply()
            self.assertEqual(pinned.read(), old)
            self.assertNotEqual(head.read_text(), old)

unittest.main()
