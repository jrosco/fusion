"""Disposable local state only. Never run the app or a cloud provider."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess as sp
import tempfile
import unittest

BUILD = tempfile.TemporaryDirectory()
BIN = Path(BUILD.name) / 'fusion'
sp.run(['blood', 'build', 'fusion_engine.main', '-o', BIN], check=True)


class Transfer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = dict(HOME=tmp.name, PATH='/usr/bin:/bin', GIT_ALLOW_PROTOCOL='file',
                        GIT_CONFIG_NOSYSTEM='1', FUSION_EXPERIMENTAL_BACKENDS='1')
        self.git('init', '-q')
        self.git('init', '--bare', '-q', 'remote.git')
        self.git('remote', 'add', 'origin', str(self.root/'remote.git'))
        self.app = self.root/'fusion.json'
        self.app.write_text(json.dumps(dict(backend='file', backends=dict(
            lab=dict(type='local', config=dict(root=str(self.root/'storage')))))))
        for name in ('config', 'provider'):
            path = self.root/name
            path.write_text('#!/bin/sh\ntouch called\nexit 1\n')
            path.chmod(0o700)
        plugins = self.root/'.fusion/plugins'
        plugins.mkdir(parents=True)
        (plugins/'manifest.json').write_text(json.dumps([
            dict(id='mock', bin=str(self.root/'provider'), protocol=2)]))
        store = self.root/'store'
        shutil.copyfile(Path(__file__).with_name('backend_fixture.py'), store)
        store.chmod(0o700)
        self.cli('backend','install','local',store)
        self.config = self.app.read_bytes()

    def tearDown(self):
        self.assertFalse((self.root/'called').exists())
        self.assertEqual(self.config, self.app.read_bytes())

    def git(self, *args):
        return sp.check_output(['git', *args], cwd=self.root, env=self.env, text=True).strip()

    def cli(self, *args, ok=True, **env):
        r = sp.run([BIN, *args], cwd=self.root, env=self.env | env, capture_output=True,
                   text=True, timeout=35, stdin=sp.DEVNULL)
        self.assertEqual(r.returncode == 0, ok, r.stdout+r.stderr)
        return r.stdout+r.stderr

    def seed(self, name, parent='', pins=(), schema=3):
        folder = self.root/'.fusion-state'/name
        folder.mkdir(parents=True, exist_ok=True)
        resources = [dict(id=name, provider='mock', config='{"Item": {"name":"secret-fixture"}}',
                          depends_on=[], lifecycle=dict(prevent_destroy=True, retain_on_delete=False),
                          sources=[dict(stack=k, head=v) for k,v in pins], protocol=2,
                          outputs=[dict(name='uid', value='stable')])]
        data = json.dumps(dict(schema=schema, parent=parent, stack=resources), separators=(',', ':')).encode()
        key = hashlib.sha256(data).hexdigest()
        (folder/(key+'.json')).write_bytes(data)
        (folder/'HEAD').write_text(key)
        return key

    def move(self, scope='dev', src='file', dst='git', *flags, **kw):
        return self.cli('backend','migrate',scope,'--from',src,'--to',dst,*flags,**kw)

    def test_preview(self):
        first = self.seed('dev')
        self.seed('dev', first)
        refs = self.git('for-each-ref')
        report = json.loads(self.move('dev','file','git','--dry-run'))
        self.assertEqual(len(report['mapping']), 2)
        self.assertNotIn('secret-fixture', str(report))
        self.assertEqual(refs, self.git('for-each-ref'))
        self.assertFalse((self.root/'.fusion-transfer').exists())
        self.assertFalse((self.root/'.fusion-state/dev/.lock').exists())

    def test_graph(self):
        old = self.seed('network')
        app = self.seed('app', pins=[('network',old)])
        current = self.seed('network', old)
        app2 = self.seed('app', app, [('network',current)])
        self.seed('reports', pins=[('app',app2)])
        before = {p:p.read_bytes() for p in (self.root/'.fusion-state').glob('*/*')}
        self.assertIn('incomplete', self.move('network', ok=False))
        preview = self.move('--all','file','git','--dry-run')
        self.assertEqual(self.move('--all'), preview)
        self.assertEqual(before, {p:p.read_bytes() for p in (self.root/'.fusion-state').glob('*/*')})
        self.assertFalse(self.git('ls-remote','origin','refs/fusion-locks/*'))
        fresh = self.root/'second'
        self.git('init','-q',fresh)
        self.git('-C',fresh,'remote','add','origin',self.root/'remote.git')
        self.git('-C',fresh,'fetch','-q','origin','refs/fusion/*:refs/fusion/*')
        def load(ref):
            return json.loads(self.git('-C',fresh,'cat-file','blob',ref))
        tip = load('refs/fusion/app:snapshot.json')
        network = self.git('-C',fresh,'rev-parse','refs/fusion/network:snapshot.json')
        self.assertEqual(tip['stack'][0]['sources'][0]['head'], network)
        self.assertEqual(load(tip['parent'])['stack'][0]['sources'][0]['head'], load(network)['parent'])
        self.assertTrue(tip['stack'][0]['lifecycle']['prevent_destroy'])
        self.assertEqual(load('refs/fusion/reports:snapshot.json')['stack'][0]['sources'][0]['head'],
                         self.git('-C',fresh,'rev-parse','refs/fusion/app:snapshot.json'))
        self.move('--all',ok=False)
        (self.root/'.fusion-state').rename(self.root/'archive')
        self.move('--all','git','file')
        self.assertEqual(before, {p:p.read_bytes() for p in (self.root/'.fusion-state').glob('*/*')})

    def test_resume_after_lost_ack(self):
        self.seed('dev')
        self.seed('prod')
        for name in ('dev','prod'):
            self.cli('backend','init','lab',name)
        args = ('--all','file','lab')
        self.assertIn('[recovery]', self.move(*args, ok=False, DROP_REPLY='Committed'))
        path, = (self.root/'.fusion-transfer').glob('*/journal.json')
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.assertNotIn('secret-fixture', path.read_text())
        self.assertEqual(self.cli('backend','status','lab','dev').strip(),'populated locked')
        self.assertEqual(self.cli('backend','status','lab','prod').strip(),'empty locked')
        head = self.root/'.fusion-state/prod/HEAD'
        original = head.read_text()
        self.seed('prod', original)
        self.move(*args,'--resume',ok=False)
        head.write_text(original)
        self.move(*args,'--resume')
        self.assertTrue(json.loads(path.read_text())['finished'])
        for name in ('dev','prod'):
            self.assertEqual(self.cli('backend','status','lab',name).strip(),'populated unlocked')
            self.assertFalse((self.root/'.fusion-state'/name/'.lock').exists())
        self.move(*args,'--resume',ok=False)
        self.move('--all','lab','git',ok=False)
        self.move('--all','lab','git','--inventory','prod,dev')
        self.assertIn('schema 3', self.cli('state','version','prod','--state-backend','git'))

    def test_git_external_file(self):
        self.seed('dev')
        self.move()
        (self.root/'.fusion-state').rename(self.root/'old')
        self.cli('backend','init','lab','dev')
        self.move('dev','git','lab')
        self.move('dev','lab','file','--inventory','dev')
        self.assertEqual((self.root/'old/dev/HEAD').read_bytes(), (self.root/'.fusion-state/dev/HEAD').read_bytes())
        self.assertIn('schema 3', self.cli('state','version','dev'))

    def test_legacy_history(self):
        folder = self.root/'.fusion-state/dev'
        folder.mkdir(parents=True)
        raw = b'{"schema":2,"parent":"","stack":[]}'
        old = hashlib.sha256(raw).hexdigest()
        (folder/(old+'.json')).write_bytes(raw)
        self.seed('dev',old)
        self.move()
        snap = json.loads(self.git('cat-file','blob','refs/fusion/dev:snapshot.json'))
        self.assertEqual(self.git('cat-file','blob',snap['parent']).encode(),raw)
        self.assertIn('schema 2', self.cli('show','dev',snap['parent'],'--state-backend','git',ok=False))

    def test_refuse_corruption_and_stale_pins(self):
        old = self.seed('network')
        self.seed('dev',pins=[('network', old)])
        self.seed('network',old)
        self.assertIn('stale', self.move('--all',ok=False))
        self.seed('dev', pins=[('missing', old)])
        self.assertIn('incomplete', self.move('--all',ok=False))
        self.seed('dev',parent='f'*64)
        self.move('--all',ok=False)
        self.seed('dev',schema=2)
        self.move('--all',ok=False)
        self.seed('dev',parent='../bad')
        self.move('--all',ok=False)
        self.move('--all','file','file',ok=False)
        self.assertFalse(self.git('ls-remote','origin'))
        self.assertFalse((self.root/'.fusion-transfer').exists())

    def test_locked_preview_and_conflicting_destination(self):
        self.seed('dev')
        lock = self.root/'.fusion-state/dev/.lock'
        lock.write_text('existing')
        self.move('dev','file','git','--dry-run',ok=False)
        self.move(ok=False)
        self.assertEqual(lock.read_text(),'existing')
        self.assertFalse(self.git('ls-remote','origin','refs/fusion-locks/*'))
        lock.unlink()
        self.move()
        self.move(ok=False)

    def test_tampered_resume(self):
        self.seed('dev')
        self.cli('backend','init','lab','dev')
        args = ('dev','file','lab')
        self.move(*args,ok=False,DROP_REPLY='Committed')
        with sqlite3.connect(self.root/'storage/dev.db') as db:
            db.execute("UPDATE control SET owner='another', revision='next'")
        self.move(*args,'--resume',ok=False)
        self.assertEqual(db.execute('SELECT owner FROM control').fetchone(), ('another',))
        db.close()

    def test_explicit_cli_and_opaque_retention(self):
        # Use a canonical snapshot with retention and generated outputs.
        self.seed('dev')
        folder = self.root/'.fusion-state/dev'
        data = json.loads(next(folder.glob('*.json')).read_text())
        data['stack'][0]['lifecycle'] = dict(prevent_destroy=False, retain_on_delete=True)
        body = json.dumps(data, separators=(',',':')).encode()
        tip = hashlib.sha256(body).hexdigest()
        (folder/(tip+'.json')).write_bytes(body)
        (folder/'HEAD').write_text(tip)
        for flags in [('--from','file'),('--dry-run','--resume'),('--inventory','dev'),('--auto-apply',)]:
            self.move('dev','file','git',*flags,ok=False)
        self.move()
        self.assertEqual(self.git('cat-file','blob','refs/fusion/dev:snapshot.json').encode(),body)

unittest.main()
