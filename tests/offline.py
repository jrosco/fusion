"""Run with python3 tests/offline.py on Linux. No cloud or network required.

Set FUSION_SESSION=auto to run every case over provider sessions instead of argv.
"""
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

BUILD = tempfile.TemporaryDirectory()
BIN = Path(BUILD.name) / 'fusion'
sp.run(['blood', 'build', 'fusion_engine.main', '-o', BIN], check=True)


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
                        GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file',
                        FUSION_SESSION=os.getenv('FUSION_SESSION', 'off'))
        self.script('config', '#!/bin/sh\ncat desired\n')
        self.script('provider', Path(__file__).with_name('provider_v2.py').read_text())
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
        log = self.root/'calls'
        return log.read_text().splitlines() if log.exists() else []

    def test_secret_rendering(self):
        def item(marker):
            data = dict(name='parent', version=1, key={'Plain': {'value': marker}},
                        nested=[{'ref': {'Env': {'name': 'synthetic-name'}}}])
            return dict(P, config=json.dumps({'Item': data}))

        self.desired(item('synthetic-old'))
        previews = [self.cli('plan', 'dev'), self.apply()]
        first = (self.root/'.fusion-state/dev/HEAD').read_text()
        self.desired(item('synthetic-new'))
        previews.extend([self.cli('plan', 'dev'), self.apply(), self.cli('show', 'dev', first),
                         self.cli('rollback', 'dev', '--auto-apply'),
                         self.cli('destroy', 'dev', '--auto-apply')])
        for text in previews:
            self.assertIn('***', text)
            self.assertNotIn('synthetic-', text)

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
        (self.root/'object-child').unlink()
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

    def git(self, *args, cwd=None):
        return sp.check_output(['git', *args], cwd=cwd or self.root,
                               env=self.env, text=True).strip()

    def remote(self):
        self.git('init','-q')
        self.git('init','-q','--bare','origin.git')
        self.git('remote','add','origin',self.root/'origin.git')
        (self.root/'fusion.json').write_text('{"backend":"git","state_retention":1}')
        self.other = self.root/'other'
        self.git('init','-q',self.other)
        self.git('remote','add','origin',self.root/'origin.git',cwd=self.other)
        for f in ('fusion.json','desired','config'):
            (self.other/f).symlink_to(self.root/f)

    def hold(self):
        p = sp.Popen([BIN,'apply','dev'],cwd=self.root,env=self.env,
                     stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.PIPE,text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        import select
        self.assertTrue(select.select([p.stdout],[],[],5)[0])
        self.assertIn('mock:parent', p.stdout.readline())
        return p

    def test_file_contention(self):
        p = self.hold()
        self.assertIn('lock',self.apply(ok=False))
        p.communicate('y\n',timeout=10)
        self.assertEqual(p.returncode,0)
        self.apply()

    def test_git_contention_and_refresh(self):
        self.remote()
        p = self.hold()
        self.root = self.other
        self.assertIn('lock',self.apply(ok=False))
        p.communicate('y\n',timeout=10)
        self.assertEqual(p.returncode,0)
        self.assertIn('mock:child',self.cli('show','dev'))
        self.desired(P)
        self.apply()
        self.root = self.other.parent
        self.assertIn('no changes', self.apply())
        self.cli('rollback','dev','--auto-apply')
        self.assertTrue((self.root/'object-child').exists())
        self.assertEqual(self.git('ls-remote','origin','refs/fusion-locks/dev'),'')

    def test_git_push_failure(self):
        self.remote()
        self.script('origin.git/hooks/update', '#!/bin/sh\n[ "$1" != refs/fusion/dev ]\n')
        self.apply(ok=False)
        self.assertEqual(self.calls(), ['apply parent'])
        self.assertTrue(self.git('rev-parse','refs/fusion/dev'))
        self.assertTrue(self.git('ls-remote','origin','refs/fusion-locks/dev'))
        self.git('update-ref','-d','refs/fusion-locks/dev',cwd=self.root/'origin.git')
        self.apply(ok=False)  # never overwrite unpublished local state
        self.assertEqual(self.calls(), ['apply parent'])

    def test_git_unavailable(self):
        self.remote()
        self.git('remote','remove','origin')
        self.cli('show','dev',ok=False)
        self.apply(ok=False)
        self.assertFalse((self.root/'calls').exists())

    def test_lock_owner(self):
        self.remote()
        p = self.hold()
        ref = 'refs/fusion-locks/dev'
        repo = self.root/'origin.git'
        holder = self.git('rev-parse',ref,cwd=repo)
        tree = self.git('rev-parse',holder+'^{tree}',cwd=repo)
        other = self.git('-c','user.name=test','-c','user.email=test@test',
                         'commit-tree',tree,'-m','other',cwd=repo)
        self.git('update-ref',ref,other,cwd=repo)
        p.communicate('y\n',timeout=10)
        self.assertEqual(self.git('rev-parse',ref,cwd=repo), other)
        self.assertNotEqual(p.returncode,0)

    def test_opaque_config(self):
        r = resource('note')
        r['config'] = json.dumps({'Item':dict(name='note',version=1,label='role:not-a-dependency')})
        self.desired(r)
        self.apply()
        self.assertEqual(self.calls(), ['apply note'])

    def test_bad_response(self):
        self.script('provider', '#!/bin/sh\nprintf "{}"\n')
        self.assertIn('[provider]', self.apply(ok=False))
        self.assertFalse((self.root/'.fusion-state/dev/HEAD').exists())

    def test_error_kinds(self):
        self.desired(C)
        self.assertIn('[validation]', self.apply(ok=False))
        self.desired(P)
        self.assertIn('[cancelled]', self.cli('apply','dev',ok=False))
        self.assertIn('[provider]', self.apply(ok=False, FAIL='apply:parent'))

    def test_duplicate_stack(self):
        data = json.loads((self.root/'desired').read_text())
        (self.root/'desired').write_text(json.dumps(data + data))
        self.apply(ok=False)

    def test_provider_migration(self):
        self.apply()
        self.desired(dict(P, provider='other'))
        self.assertIn('migration', self.apply(ok=False))
        self.assertEqual(self.calls(), ['apply parent','apply child'])

    def test_legacy_adapter(self):
        import shutil
        shutil.copy(Path(__file__).resolve().parents[1]/'tools/aws-config', self.root/'adapter')
        (self.root/'adapter').chmod(0o755)
        r = resource('bucket')
        r['config'] = json.dumps({'Item':dict(name='bucket',version=1,principal=['role:app'])})
        self.desired(r,resource('role:app'))
        self.cli('apply','dev','./adapter','--auto-apply')
        self.assertEqual(self.calls(), ['apply role:app','apply bucket'])

    def test_incomplete_metadata(self):
        self.script('provider', "#!/bin/sh\nprintf '{\"ok\":true}'\n")
        self.apply(ok=False)
        self.assertFalse((self.root/'.fusion-state/dev/HEAD').exists())

    def test_empty_head(self):
        self.apply()
        (self.root/'.fusion-state/dev/HEAD').write_text('')
        self.cli('show','dev',ok=False)

    def test_rollback_deletion_order(self):
        self.desired()
        self.apply()
        self.desired(P)
        self.apply()
        self.cli('destroy','dev','--auto-apply')
        self.desired(P,C)
        self.apply()
        self.cli('rollback','dev','--auto-apply')
        self.assertEqual(self.calls()[-2:], ['destroy child','destroy parent'])

    def test_state_only_rollback_lock(self):
        self.apply()
        head = (self.root/'.fusion-state/dev/HEAD').read_text()
        (self.root/'.fusion-state/dev/.lock').write_text('in-use')
        self.cli('rollback','dev',head,'--auto-apply',ok=False)
        self.assertEqual((self.root/'.fusion-state/dev/.lock').read_text(),'in-use')

    def install_v2(self, **kwargs):
        self.script('v2', Path(__file__).with_name('provider_v2.py').read_text())
        self.desired(P)
        return self.cli('plugin','install','mock',self.root/'v2',**kwargs)

    def test_negotiation(self):
        self.assertIn('protocol 2', self.install_v2())
        manifest = json.loads((self.root/'.fusion/plugins/manifest.json').read_text())
        self.assertEqual(manifest[0]['protocol'], 2)

    def test_rejected_negotiation(self):
        self.assertIn('unsupported', self.install_v2(ok=False, VERSION='3'))
        self.assertIn('plan', self.install_v2(ok=False, OMIT='plan'))
        self.apply()  # original v2 installation remains usable
        before = self.snapshot(), self.calls()
        self.desired()
        self.assertIn('unsupported',self.apply(ok=False,VERSION='1'))
        self.assertEqual((self.snapshot(),self.calls()),before)

    def test_protocol_error(self):
        msg = self.install_v2(ok=False, ERROR_OP='metadata')
        for field in ('mock', 'metadata', 'Busy', 'try later', 'retryable=true'):
            self.assertIn(field, msg)

    def test_timeout(self):
        (self.root/'fusion.json').write_text('{"provider_timeout_ms":250}')
        self.cli('init','file')
        self.assertIn('timeout', self.install_v2(ok=False, SLOW='metadata'))

    def snapshot(self):
        base = self.root/'.fusion-state/dev'
        return json.loads((base/((base/'HEAD').read_text()+'.json')).read_text())

    def operations(self):
        return (self.root/'v2.calls').read_text().splitlines()

    def test_v2_refresh(self):
        self.install_v2()
        self.apply()
        snap = self.snapshot()
        self.assertEqual(snap['schema'], 3)
        self.assertEqual(snap['stack'][0]['outputs'], [{'name':'uid','value':'generated-parent'}])
        obj = self.root/'object-parent'
        obj.write_text(resource('parent',version=8)['config'])
        plan = self.cli('plan','dev')
        self.assertIn('drift',plan)
        self.assertIn('version: 8 -> 1',plan)
        self.assertEqual(self.snapshot(),snap)
        self.assertEqual(self.operations().count('apply'),1)
        self.apply()
        self.assertEqual(json.loads(obj.read_text())['Item']['version'],1)
        self.assertIn('no changes', self.apply())
        self.assertEqual(self.operations().count('apply'),2)
        obj.unlink()
        self.apply()
        self.assertTrue(obj.exists())

    def test_v2_output_only_change(self):
        self.install_v2()
        self.apply()
        self.assertIn('refresh', self.apply(UID_VALUE='new-id'))
        self.assertIn('new-id', self.cli('outputs','dev'))
        self.assertNotIn('new-id', self.cli('show','dev'))
        self.assertEqual(self.operations().count('apply'),1)
        self.cli('rollback','dev','--auto-apply',UID_VALUE='fresh-id')
        self.assertIn('fresh-id',self.cli('outputs','dev'))

    def test_v2_validation(self):
        self.install_v2()
        self.apply()
        snap = self.snapshot()
        for env in [dict(INCOMPLETE='yes'), dict(WRONG='read'), dict(ACTION='delete'),
                    dict(DUPLICATE='yes'), dict(ACTION='create'), dict(OMIT='read')]:
            self.apply(ok=False,**env)
        self.assertEqual(self.snapshot(),snap)
        self.assertEqual(self.operations().count('apply'),1)
        self.assertNotIn('destroy',self.operations())

    def test_v2_provider_failure(self):
        self.install_v2()
        self.assertIn('Busy',self.apply(ok=False,ERROR_OP='apply'))
        self.assertEqual(self.operations().count('apply'),1)
        self.assertFalse((self.root/'.fusion-state/dev/HEAD').exists())

    def test_v2_downgrade(self):
        self.apply()
        before = self.snapshot(), self.calls()
        path = self.root/'.fusion/plugins/manifest.json'
        records = json.loads(path.read_text())
        records[0]['protocol'] = 1
        path.write_text(json.dumps(records))
        self.assertIn('protocol',self.cli('destroy','dev','--auto-apply',ok=False))
        self.assertEqual((self.snapshot(),self.calls()),before)

    def test_replace(self):
        self.install_v2()
        self.apply()
        self.desired(dict(resource('destination'),id='parent'))
        self.assertIn('replace',self.cli('plan','dev'))
        self.assertIn('--allow-replace',self.apply(ok=False))
        self.assertNotIn('destroy',self.operations())
        self.cli('apply','dev','--auto-apply','--allow-replace')
        self.assertFalse((self.root/'object-parent').exists())
        self.assertTrue((self.root/'object-destination').exists())
        self.assertIn('generated-destination',self.cli('outputs','dev'))
        self.cli('rollback','dev','--auto-apply','--allow-replace')
        self.assertTrue((self.root/'object-parent').exists())
        self.assertFalse((self.root/'object-destination').exists())

    def test_failed_replace(self):
        self.install_v2()
        self.apply()
        self.desired(dict(resource('destination'),id='parent'))
        self.cli('apply','dev','--allow-replace','--auto-apply',ok=False,ERROR_OP='apply')
        self.assertEqual(self.snapshot()['stack'],[])
        self.apply()
        self.assertEqual(self.operations().count('destroy'),1)

    def test_replace_dependency_guard(self):
        self.install_v2()
        self.desired(P,C)
        self.apply()
        self.desired(dict(resource('destination'),id='parent'),C)
        msg = self.cli('apply','dev','--auto-apply','--allow-replace',ok=False)
        self.assertIn('child',msg)
        self.assertNotIn('destroy',self.operations())

    def test_no_replace_unmanaged(self):
        self.install_v2()
        (self.root/'object-parent').write_text(P['config'])
        msg = self.cli('apply','dev','--auto-apply','--auto-import','--allow-replace',
                       ok=False,ACTION='replace')
        self.assertIn("invalid plan action 'replace'",msg)
        self.assertNotIn('destroy',self.operations())

    def test_import(self):
        self.install_v2()
        actual = resource('parent',version=7)['config']
        (self.root/'object-parent').write_text(actual)
        args = ('import','dev','mock','parent')
        self.cli(*args,ok=False)
        self.assertFalse((self.root/'.fusion-state/dev/HEAD').exists())
        self.cli(*args,'--auto-import')
        snap = self.snapshot()
        self.assertEqual(snap['stack'][0]['config'],actual)
        self.assertIn('generated-parent', self.cli('outputs','dev'))
        self.cli(*args,'--auto-import',ok=False)
        self.assertEqual(self.snapshot(),snap)
        self.assertIn('version: 7 -> 1', self.cli('plan','dev'))
        self.assertNotIn('apply',self.operations())
        self.assertNotIn('destroy',self.operations())

    def test_import_refusal(self):
        args = ('import','dev','mock','parent','--auto-import')
        self.assertIn('not found',self.cli(*args,ok=False))
        self.assertIn('support',self.cli(*args,ok=False,OMIT='import'))
        self.assertFalse((self.root/'.fusion-state/dev/HEAD').exists())

    def test_git_outputs_and_refresh(self):
        self.remote()
        self.install_v2()
        self.apply()
        (self.root/'object-parent').write_text(resource('parent',version=3)['config'])
        self.cli('refresh','dev','--auto-apply',UID_VALUE='updated')
        self.assertEqual(self.operations().count('apply'),1)
        self.root = self.other
        self.assertIn('updated',self.cli('outputs','dev'))
        self.assertIn('version: 3 -> 1',self.cli('plan','dev'))

    def test_missing_refresh(self):
        self.install_v2()
        self.apply()
        snap = self.snapshot()
        (self.root/'object-parent').unlink()
        self.assertIn('missing',self.cli('refresh','dev','--auto-apply',ok=False))
        self.assertEqual(self.snapshot(),snap)

    def test_uncertain_timeout(self):
        self.install_v2()
        (self.root/'fusion.json').write_text('{"provider_timeout_ms":400}')
        msg = self.apply(ok=False,UNCERTAIN='timeout')
        self.assertIn('timeout', msg)
        self.assertIn('[recovery]',msg)
        self.assertTrue((self.root/'object-parent').exists())
        self.assertTrue((self.root/'.fusion-state/dev/.lock').exists())
        self.assertEqual(self.operations().count('apply'),1)

    def test_uncertain_outputs(self):
        self.install_v2()
        self.assertIn('[recovery]',self.apply(ok=False,UNCERTAIN='malformed'))
        self.assertTrue((self.root/'.fusion-state/dev/.lock').exists())

    def test_mixed_providers(self):
        self.cli('plugin','install','second',self.root/'provider')
        self.desired(P, dict(C,provider='second'))
        self.apply()
        self.assertEqual(self.calls(),['apply parent','apply child'])
        self.assertIn('no changes',self.apply())
        self.cli('destroy','dev','--auto-apply')
        self.assertEqual(self.snapshot()['stack'],[])
        self.assertEqual(self.snapshot()['schema'],3)

    def test_unsupported_state(self):
        self.apply()
        base = self.root/'.fusion-state/dev'
        head = (base/'HEAD').read_text()
        path = base/(head+'.json')
        initial = self.snapshot()
        self.desired()
        for schema, protocol in [(1,1),(2,2),(4,2),(3,1),(3,None)]:
            with self.subTest(schema=schema, protocol=protocol):
                state = dict(initial, schema=schema)
                item = state['stack'][0]
                if protocol is None:
                    del item['protocol']
                else:
                    item['protocol'] = protocol
                path.write_text(json.dumps(state))
                before = self.calls(), path.read_bytes(), self.operations()
                self.assertIn('unsupported',self.apply(ok=False))
                self.assertEqual((base/'HEAD').read_text(),head)
                self.assertEqual((self.calls(),path.read_bytes(),self.operations()),before)

    def test_automatic_adoption(self):
        self.install_v2()
        (self.root/'object-parent').write_text(P['config'])
        self.apply(ok=False)
        self.assertFalse((self.root/'.fusion-state/dev/HEAD').exists())
        self.cli('apply','dev','--auto-import','--auto-apply')
        self.assertEqual(self.snapshot()['stack'][0]['id'],'parent')
        self.assertNotIn('apply',self.operations())

    def test_retry_only_reads(self):
        self.install_v2()
        self.apply(TRANSIENT='read')
        self.assertEqual(self.operations().count('read'),2)
        self.apply(ok=False,ERROR_OP='plan')
        self.assertEqual(self.operations().count('plan'),4)
        self.assertEqual(self.operations().count('apply'),1)

    def test_reject_v1_selection(self):
        manifest = self.root/'.fusion/plugins/manifest.json'
        before = manifest.read_bytes()
        self.assertIn('unsupported',self.install_v2(VERSION='1',ok=False))
        self.assertEqual(manifest.read_bytes(),before)
        self.assertEqual(self.calls(),[])

    def test_no_silent_fallback(self):
        self.install_v2()
        self.assertIn('protocol', self.apply(ok=False,VERSION='1'))
        self.assertEqual(self.operations(), ['metadata','metadata','metadata'])

    def test_legacy_manifest(self):
        path = self.root/'.fusion/plugins/manifest.json'
        records = json.loads(path.read_text())
        del records[0]['protocol']
        path.write_text(json.dumps(records))
        self.assertIn('protocol',self.apply(ok=False))
        self.assertEqual(self.calls(),[])
        self.assertFalse((self.root/'.fusion-state/dev/HEAD').exists())

    def test_protection(self):
        self.desired(dict(P,lifecycle={'prevent_destroy':True}))
        self.apply()
        self.desired()
        self.assertIn('prevent_destroy',self.apply(ok=False))
        self.cli('destroy','dev','--auto-apply',ok=False)
        self.assertEqual(self.calls(),['apply parent'])
        self.desired(P)
        self.apply(ok=False)
        self.cli('apply','dev','--auto-apply','--allow-unprotect')
        self.assertEqual(self.calls(),['apply parent'])
        self.cli('destroy','dev','--auto-apply')
        self.assertEqual(self.calls()[-1],'destroy parent')

    def test_protect_rollback_replace(self):
        self.install_v2()
        self.apply()
        self.desired(dict(P,lifecycle={'prevent_destroy':True}))
        self.apply()
        self.cli('rollback','dev','--auto-apply',ok=False)
        self.desired(dict(resource('other'),id='parent',lifecycle={'prevent_destroy':True}))
        self.cli('apply','dev','--allow-replace','--auto-apply',ok=False)
        self.assertNotIn('destroy',self.operations())

    def test_retain(self):
        self.desired(dict(P,lifecycle={'retain_on_delete':True}))
        self.apply()
        self.desired()
        self.assertIn('retain', self.apply())
        self.assertTrue((self.root/'object-parent').exists())
        self.assertEqual(self.snapshot()['stack'],[])

    def test_bad_lifecycle(self):
        for rules in [{'prevent_destroy':True,'retain_on_delete':True}, {'prevent_destory':True}]:
            self.desired(dict(P,lifecycle=rules))
            self.apply(ok=False)
        self.assertFalse((self.root/'calls').exists())

    def test_blood_protocol_consumer(self):
        # This workspace intentionally contains neither engine nor AWS code.
        import shutil
        tests = Path(__file__).resolve().parent
        lab = self.root/'consumer'
        for src,dest in [(tests.parent/'core','core'),(tests.parent/'protocol','protocol'),
                         (tests/'protocol_provider','fixture')]:
            shutil.copytree(src,lab/dest)
        (lab/'workspace.blood').write_text('Workspace { members: ["core","protocol","fixture"] }\n')
        binary = self.root/'fixture'
        sp.run(['blood','build','fixture.main','-o',binary],cwd=lab,check=True)
        self.cli('plugin','install','mock',binary)
        self.desired(P)
        self.apply()
        self.assertEqual(self.snapshot()['stack'][0]['outputs'],[dict(name='uid',value='parent')])
        self.cli('destroy','dev','--auto-apply')
        self.assertEqual(self.snapshot()['stack'],[])
        rejected = self.cli('import','dev','mock','missing','--auto-import',ok=False)
        self.assertIn('NotFound',rejected)
        bad = json.loads(sp.check_output([binary,'v2','destroy','{}','{}'],env=self.env,cwd=self.root))
        self.assertEqual(bad['error']['code'],'InvalidRequest')
        self.assertFalse(bad['ok'])

    def test_independent_sdk(self):
        # Build in a workspace with just the SDK and consumer, not the CLI.
        import shutil
        tests = Path(__file__).resolve().parent
        lab = self.root/'standalone'
        shutil.copytree(tests.parent/'core', lab/'core')
        shutil.copytree(tests/'sdk', lab/'example')
        (lab/'workspace.blood').write_text('Workspace { members: ["core", "example"] }\n')
        sp.run(['blood','build','example.main','-o',self.root/'config'],cwd=lab,check=True)
        self.cli('apply','network','--auto-apply',UID_VALUE='published')
        self.apply()
        self.assertEqual(self.calls(),['apply parent','apply peer','apply app'])
        for name,value in [('app','published'),('peer','backup')]:
            payload = json.loads((self.root/('object-'+name)).read_text())['Item']
            self.assertEqual(payload['settings'],[{'endpoint':value}])
            self.assertNotIn('lifecycle',payload)
        peer,app = self.snapshot()['stack']
        self.assertTrue(peer['lifecycle']['retain_on_delete'])
        self.assertTrue(app['lifecycle']['prevent_destroy'])
        self.assertEqual(app['depends_on'],['peer'])
        self.assertEqual(app['sources'][0]['stack'],'network')
        self.assertIn('no changes',self.apply())
        self.assertIn('prevent_destroy',self.cli('destroy','dev','--auto-apply',ok=False))
        self.assertNotIn('destroy',self.operations())

    def test_stale_transitive_reference(self):
        self.source()
        self.consumer()
        self.apply()
        self.cli('refresh','network','--auto-apply',UID_VALUE='updated')
        ref = {'StackOutput':dict(stack='dev',resource='app',output='uid')}
        leaf = dict(resource('leaf'),config=json.dumps({'Item':dict(name='leaf',version=1,endpoint=ref)}))
        (self.root/'desired').write_text(json.dumps([dict(name='downstream',resources=[leaf])]))
        before = self.calls()
        self.assertIn('stale upstream',self.cli('apply','downstream','--auto-apply',ok=False))
        self.assertEqual(self.calls(),before)

    def test_manifest_boundary(self):
        for extra in [dict(protocol=0),dict(outputs=[]),dict(sources=[]),
                      dict(lifecyle={'prevent_destroy':True})]:
            with self.subTest(extra=extra):
                self.desired(P|extra)
                self.cli('plan','dev',ok=False)
                self.assertEqual(self.operations(),['metadata'])

    def test_reference_typo(self):
        self.source()
        ref = dict(stack='network',resource='parent',output='uid',ouput='typo')
        self.desired(dict(P,config=json.dumps({'Item':dict(name='parent',version=1,
                          endpoint={'StackOutput':ref})})))
        self.assertIn('invalid StackOutput',self.cli('plan','dev',ok=False))

    def source(self):
        self.install_v2()
        (self.root/'desired').write_text(json.dumps([dict(name='network',resources=[P])]))
        self.cli('apply','network','--auto-apply',UID_VALUE='test-output')

    def consumer(self, stack='network', key='uid'):
        ref = {'StackOutput':dict(stack=stack,resource='parent',output=key)}
        value = dict(name='app', version=1, settings=[dict(endpoint=ref)])
        self.desired(dict(resource('app'),config=json.dumps({'Item':value})))

    def test_cross_stack(self):
        self.source()
        self.consumer()
        self.apply()
        value = json.loads((self.root/'object-app').read_text())['Item']
        self.assertEqual(value['settings'][0]['endpoint'],'test-output')
        self.assertIn('no changes',self.apply())
        self.cli('refresh','network','--auto-apply',UID_VALUE='new-output')
        self.apply()
        self.assertIn('new-output',(self.root/'object-app').read_text())

    def test_missing_reference(self):
        self.source()
        for name,key in [('network','absent'),('unknown','uid'),('dev','uid')]:
            self.consumer(name,key)
            self.apply(ok=False)
        self.assertFalse((self.root/'object-app').exists())

    def test_reference_cycle(self):
        self.source()
        self.consumer()
        self.apply()
        data = json.loads((self.root/'desired').read_text())
        data[0]['name'] = 'network'
        data[0]['resources'][0]['config'] = json.dumps({'Item':{'name':'app','version':1,
            'from':{'StackOutput':{'stack':'dev','resource':'app','output':'uid'}}}})
        (self.root/'desired').write_text(json.dumps(data))
        self.assertIn('cycle',self.cli('plan','network',ok=False))

    def report(self):
        return json.loads(self.cli('plan','--json','dev'))

    def test_json_plan(self):
        data = self.report()
        self.assertEqual(data['schema'],1)
        self.assertEqual(data['stack'],'dev')
        self.assertEqual(data['summary']['create'],2)
        self.assertEqual([op['id'] for op in data['operations']], ['parent','child'])
        self.assertEqual(self.calls(),[])
        self.apply()
        self.assertEqual(self.report()['summary']['unchanged'],2)
        self.desired(dict(P,config=json.dumps({'Item':dict(name='parent',version=2,
                     nested=[{'Plain':{'value':'secret-marker'}}])})))
        changed = self.report()
        self.assertNotIn('secret-marker',json.dumps(changed))
        self.assertEqual([op['action'] for op in changed['operations']],['update','delete'])
        self.cli('apply','dev','--json',ok=False)

    def test_json_replacement_and_drift(self):
        self.install_v2()
        self.apply()
        (self.root/'object-parent').write_text(resource('parent',version=3)['config'])
        self.assertTrue(self.report()['operations'][0]['drift'])
        self.desired(dict(resource('destination'),id='parent'))
        data = self.report()
        self.assertEqual(len(data['operations']),1)
        self.assertEqual(data['summary']['replace'],1)
        self.assertNotIn('destroy',self.operations())

    def save_plan(self, path='deploy.fplan'):
        return json.loads(self.cli('plan','dev','--out',path,'--json'))

    def apply_plan(self, path='deploy.fplan', **kwargs):
        return self.cli('apply','dev','--plan',path,'--auto-apply',**kwargs)

    def test_saved_plan(self):
        self.install_v2()
        report = self.save_plan()
        path = self.root/'deploy.fplan'
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertEqual(json.loads(self.cli('plan','show',path,'--json')),report)
        self.assertIn('parent',self.cli('plan','show',path))
        self.apply_plan()
        self.assertIn('stale',self.apply_plan(ok=False))
        self.assertEqual(self.operations().count('apply'),1)

    def test_plan_modified(self):
        self.save_plan()
        path = self.root/'deploy.fplan'
        raw = path.read_text()
        self.cli('plan','dev','--out',path,ok=False)
        self.assertEqual(path.read_text(),raw)
        path.write_text(raw.replace('parent','edited'))
        self.apply_plan(ok=False)
        path.write_text(raw)
        self.desired(P)
        self.apply_plan(ok=False)
        self.desired(P,C)
        with (self.root/'provider').open('a') as f:
            f.write('# different build\n')
        self.apply_plan(ok=False)
        self.assertEqual(self.calls(),[])

    def test_plan_live_drift(self):
        self.install_v2()
        self.apply()
        self.desired(resource('parent',version=2))
        self.save_plan()
        (self.root/'object-parent').write_text(resource('parent',version=9)['config'])
        self.assertIn('stale',self.apply_plan(ok=False))
        self.assertEqual(self.operations().count('apply'),1)

    def test_saved_source_change(self):
        self.source()
        self.consumer()
        self.save_plan()
        self.cli('refresh','network','--auto-apply',UID_VALUE='new-id')
        self.apply_plan(ok=False)
        self.assertFalse((self.root/'object-app').exists())

    def test_git_saved_plan(self):
        self.remote()
        self.save_plan()
        self.apply_plan()
        self.assertEqual(self.calls(),['apply parent','apply child'])

    def test_plan_flags(self):
        for args in [('apply','dev','--out','x'),('plan','dev','--plan','x'),
                     ('plan','dev','--out'),('apply','dev','--plan','absent'),
                     ('apply','dev','--plan','--auto-apply'),('destroy','dev','--plan','x')]:
            self.cli(*args,ok=False)
        self.assertFalse((self.root/'calls').exists())

    def test_plan_time_tamper(self):
        self.save_plan()
        path = self.root/'deploy.fplan'
        original = path.read_text()
        stamp = json.loads(original)['issued_ns']
        path.write_text(original.replace(str(stamp),str(stamp-1000)))
        self.apply_plan(ok=False)
        self.assertEqual(self.calls(),[])

    def test_plan_value_privacy(self):
        desired = dict(P,config=json.dumps({'Item':dict(name='parent',version=1,
                       password={'Plain':dict(value='synthetic-secret')})}))
        self.desired(desired)
        self.save_plan()
        self.assertNotIn('synthetic-secret',(self.root/'deploy.fplan').read_text())
        self.assertNotIn('synthetic-secret',self.cli('plan','show','deploy.fplan'))
        self.desired(dict(P,config=desired['config'].replace('synthetic-secret','changed')))
        self.apply_plan(ok=False)
        self.assertEqual(self.calls(),[])

    def test_parallel_waves(self):
        self.desired(P, resource('peer'), resource('third'), C)
        for op in ('apply','destroy'):
            self.cli(op,'dev','--parallelism','2','--auto-apply',TRACE='1')
            active = set()
            peak = 0
            events = self.root/'events'
            lines = events.read_text().splitlines()
            for line in lines:
                event,name = line.split()
                if event == 'start':
                    active.add(name)
                    peak = max(peak,len(active))
                else:
                    active.remove(name)
            self.assertEqual(peak,2,lines)
            self.assertFalse(active)
            first,last = ('parent','child') if op=='apply' else ('child','parent')
            self.assertLess(lines.index('finish '+first),lines.index('start '+last))
            events.unlink()

    def test_parallel_partial_failure(self):
        self.desired(P,resource('peer'),C)
        self.cli('apply','dev','--parallelism','2','--auto-apply',ok=False,FAIL='apply:parent',TRACE='1')
        self.assertEqual([r['id'] for r in self.snapshot()['stack']],['peer'])
        self.assertNotIn('apply child',self.calls())
        self.apply()
        self.assertEqual(self.calls().count('apply peer'),1)

    def test_parallel_limits(self):
        for value in ['0','33','bad','-3']:
            self.cli('apply','dev','--parallelism',value,'--auto-apply',ok=False)
        self.assertFalse((self.root/'calls').exists())

    def test_parallel_git(self):
        self.remote()
        self.desired(P,resource('peer'),C)
        self.cli('apply','dev','--parallelism','2','--auto-apply',TRACE='1')
        self.root = self.other
        self.assertIn('resources (3)',self.cli('show','dev'))

    def test_parallel_publish_failure(self):
        self.remote()
        self.desired(P,resource('peer'),C)
        self.script('origin.git/hooks/update', '#!/bin/sh\n[ "$1" != refs/fusion/dev ]\n')
        msg = self.cli('apply','dev','--parallelism','2','--auto-apply',ok=False,TRACE='1')
        self.assertIn('[recovery]',msg)
        self.assertNotIn('apply child',self.calls())
        self.assertTrue(self.git('ls-remote','origin','refs/fusion-locks/dev'))

    def test_recheck_source_during_approval(self):
        self.source()
        self.consumer()
        p = sp.Popen([BIN,'apply','dev'],cwd=self.root,env=self.env,
                     stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.PIPE,text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        import select
        self.assertTrue(select.select([p.stdout],[],[],5)[0])
        self.assertIn('mock:app',p.stdout.readline())
        self.cli('refresh','network','--auto-apply',UID_VALUE='changed')
        _,err = p.communicate('y\n',timeout=10)
        self.assertNotEqual(p.returncode,0)
        self.assertIn('changed',err)
        self.assertFalse((self.root/'object-app').exists())

    def test_final_checkpoint_failure(self):
        self.desired(P)
        self.script('provider', (self.root/'provider').read_text().replace(
            "path.write_text(json.dumps(config))",
            "path.write_text(json.dumps(config))\n    (root/'.fusion-state/dev/HEAD').mkdir()"))
        msg = self.apply(ok=False)
        self.assertIn('[recovery]',msg)
        self.assertTrue((self.root/'object-parent').exists())
        self.assertTrue((self.root/'.fusion-state/dev/.lock').exists())

    def test_unchanged_dependency_barrier(self):
        self.desired(P,C,resource('leaf','child'))
        self.apply()
        self.desired(resource('parent',version=2),C,resource('leaf','child',version=2))
        self.cli('apply','dev','--auto-apply','--parallelism','4',TRACE='1')
        self.assertEqual((self.root/'events').read_text().splitlines(),
            ['start parent','finish parent','start leaf','finish leaf'])

    def legacy_snapshot(self):
        self.script('config', '#!/bin/sh\ntouch config-ran; exit 1\n')
        records = [dict(r, protocol=2, outputs=[dict(name='uid', value='private-marker')])
                   for r in (P,C)]
        return dict(schema=2, parent='', stack=records)

    def seed_file(self, data):
        import hashlib
        base = self.root/'.fusion-state/dev'
        base.mkdir(parents=True,exist_ok=True)
        raw = json.dumps(data).encode()
        tip = hashlib.sha256(raw).hexdigest()
        (base/(tip+'.json')).write_bytes(raw)
        (base/'HEAD').write_text(tip)
        return base,tip

    def untouched(self):
        self.assertFalse((self.root/'config-ran').exists())
        self.assertEqual(self.operations(),['metadata'])  # setup registration only
        self.assertEqual(self.calls(),[])

    def test_migration_file(self):
        data = self.legacy_snapshot()
        base,tip = self.seed_file(data)
        before = {p:p.read_bytes() for p in base.iterdir()}
        self.assertIn('schema 2',self.cli('state','version','dev'))
        self.assertIn('unsupported',self.cli('show','dev',ok=False))
        preview = self.cli('state','migrate','dev','--dry-run')
        self.assertIn('2 -> 3',preview)
        self.assertNotIn('private-marker',preview)
        self.assertEqual(before,{p:p.read_bytes() for p in base.iterdir()})
        (base/'.lock').write_text('busy')
        self.cli('state','migrate','dev',ok=False)
        self.assertEqual((base/'HEAD').read_text(),tip)
        (base/'.lock').unlink()
        self.assertIn('2 -> 3',self.cli('state','migrate','dev'))
        self.assertIn('schema 3',self.cli('state','version','dev'))
        self.assertIn(tip,self.cli('show','dev'))
        self.assertEqual((base/(tip+'.json')).read_bytes(),before[base/(tip+'.json')])
        expected = [dict(r,lifecycle=dict(prevent_destroy=False,retain_on_delete=False),sources=[])
                    for r in data['stack']]
        self.assertEqual(self.snapshot(),dict(schema=3,parent=tip,stack=expected))
        head = (base/'HEAD').read_text()
        self.assertIn('already',self.cli('state','migrate','dev'))
        self.assertEqual((base/'HEAD').read_text(),head)
        self.untouched()

    def test_migration_history(self):
        data = self.legacy_snapshot()
        base,ancestor = self.seed_file(dict(data,stack=[]))
        for r in data['stack']:
            r.update(lifecycle=dict(prevent_destroy=False,retain_on_delete=False),sources=[])
        _,old = self.seed_file(dict(data,parent=ancestor))
        self.cli('state','migrate','dev')
        history = self.cli('show','dev')
        self.assertIn(old,history)
        self.assertIn(ancestor,history)
        self.assertIn('unsupported',self.cli('rollback','dev','--auto-apply',ok=False))
        self.untouched()
        self.script('config', '#!/bin/sh\ncat desired\n')
        for r in data['stack']:
            (self.root/('object-'+r['id'])).write_text(r['config'])
        self.apply()
        self.assertEqual(self.calls(),[])
        self.assertTrue((base/(old+'.json')).exists())

    def test_migration_corrupt_file(self):
        base,tip = self.seed_file(self.legacy_snapshot())
        (base/(tip+'.json')).write_text('{}')
        self.assertIn('HEAD',self.cli('state','migrate','dev',ok=False))
        self.assertEqual((base/'HEAD').read_text(),tip)
        self.untouched()

    def test_migration_invalid(self):
        data = self.legacy_snapshot()
        for args in [('version',),('version','dev','--dry-run'),('migrate','dev','extra'),
                     ('migrate','dev','--auto-apply'),('migrate','absent')]:
            self.cli('state',*args,ok=False)
        for change in [dict(schema=1),dict(schema=4),dict(stack=[P]),
                       dict(stack=[dict(P,protocol=1)]),dict(stack=[dict(C,protocol=2)]),
                       dict(stack=[dict(P,config='broken',protocol=2)]),
                       dict(stack=[dict(P,protocol=2,lifecycle={'prevent_destory':True})])]:
            base,tip = self.seed_file(data | change)
            for flags in [[],['--dry-run']]:
                self.cli('state','migrate','dev',*flags,ok=False)
                self.assertEqual((base/'HEAD').read_text(),tip)
                self.assertFalse((base/'.lock').exists())
        self.untouched()

    def seed_git(self):
        data = self.legacy_snapshot()
        self.remote()
        (self.root/'snapshot.json').write_text(json.dumps(data))
        self.git('add','snapshot.json')
        self.git('-c','user.name=test','-c','user.email=test@localhost','commit','-qm','fixture')
        self.git('push','-q','origin','HEAD:refs/fusion/dev')
        return self.git('rev-parse','HEAD')

    def test_migration_git(self):
        tip = self.seed_git()
        ref = 'refs/fusion/dev'
        self.assertIn('schema 2',self.cli('state','version','dev'))
        self.cli('state','migrate','dev','--dry-run')
        self.assertFalse(self.git('ls-remote','origin','refs/fusion-locks/dev'))
        self.assertEqual(self.git('ls-remote','origin',ref).split()[0],tip)
        self.cli('state','migrate','dev')
        self.assertEqual(self.git('rev-parse',ref+'^'),tip)
        new = self.git('rev-parse',ref)
        self.assertEqual(self.git('ls-remote','origin',ref).split()[0],new)
        self.assertFalse(self.git('ls-remote','origin','refs/fusion-locks/dev'))
        self.untouched()
        self.root = self.other
        self.assertIn('resources (2)',self.cli('show','dev'))
        self.cli('state','migrate','dev')
        self.assertEqual(self.git('rev-parse',ref),new)

    def test_migration_recovery(self):
        tip = self.seed_git()
        self.script('origin.git/hooks/update', '#!/bin/sh\n[ "$1" != refs/fusion/dev ]\n')
        self.assertIn('[recovery]',self.cli('state','migrate','dev',ok=False))
        self.assertTrue(self.git('ls-remote','origin','refs/fusion-locks/dev'))
        self.assertEqual(self.git('ls-remote','origin','refs/fusion/dev').split()[0],tip)
        self.assertEqual(self.git('rev-parse','refs/fusion/dev^'),tip)
        self.untouched()


    def backend_profile(self):
        self.script('store', Path(__file__).with_name('backend_fixture.py').read_text())
        self.cli('backend', 'install', 'local', self.root/'store')
        self.env['FUSION_EXPERIMENTAL_BACKENDS'] = '1'
        self.profile = dict(type='local', config=dict(root=str(self.root/'storage')))
        self.project = self.root/'fusion.json'
        self.project.write_text(json.dumps(dict(backend='lab', backends=dict(lab=self.profile),
                                               state_retention=3, provider_timeout_ms=7000)))

    def test_backend_registry(self):
        self.backend_profile()
        self.assertIn('local', self.cli('backend', 'list'))
        self.assertIn('store', self.cli('backend', 'info', 'local'))
        self.assertIn('lab', self.cli('backend', 'validate', 'lab'))
        self.assertFalse((self.root/'storage').exists())
        self.cli('init', 'file')
        self.assertEqual(json.loads(self.project.read_text())['backends']['lab'], self.profile)
        self.cli('init', 'lab')
        self.assertEqual(json.loads(self.project.read_text())['backend'], 'lab')
        self.cli('backend', 'install', 'file', self.root/'store', ok=False)
        self.cli('backend', 'install', 'local', self.root/'provider', ok=False)
        self.cli('backend', 'validate', 'lab')
        self.script('store', '#!/bin/sh\ntouch ran\n')
        self.cli('backend', 'validate', 'lab', ok=False)
        self.assertFalse((self.root/'ran').exists())

    def test_backend_invalid(self):
        for raw in ['{"backend":"file","backend":"git"}', '{"backends":{"file":{}}}',
                    '{"backends":{"a":{"type":"local","config":[]}}}',
                    '{"backends":{"a":{"type":"local","config":{},"typo":1}}}',
                    '{"backends":{"a":{"type":"local","config":{"x":1,"x":2}}}}']:
            (self.root/'fusion.json').write_text(raw)
            self.cli('init', ok=False)
        self.assertFalse((self.root/'.fusion-state').exists())

    def test_backend_cycle(self):
        self.backend_profile()
        self.cli('apply', 'dev', '--auto-apply', ok=False)
        self.assertFalse((self.root/'storage').exists())
        self.cli('backend', 'init', 'lab', 'dev')
        self.cli('backend', 'init', 'lab', 'dev', ok=False)
        self.assertIn('empty', self.cli('backend', 'status', 'lab', 'dev'))
        self.apply()
        self.assertIn('resources (2)', self.cli('show', 'dev'))
        self.assertIn('schema 3', self.cli('state', 'version', 'dev'))
        self.assertIn('unlocked', self.cli('backend', 'status', 'lab', 'dev'))
        self.assertEqual(json.loads(self.cli('plan', 'dev', '--json'))['operations'], [])
        self.desired(P)
        self.apply()
        self.cli('rollback', 'dev', '--auto-apply')
        self.assertIn('resources (2)', self.cli('show', 'dev'))
        self.cli('destroy', 'dev', '--auto-apply')
        self.assertIn('resources (0)', self.cli('show', 'dev'))
        self.assertFalse((self.root/'.fusion-state').exists())

    def test_backend_gate(self):
        self.backend_profile()
        self.cli('backend', 'init', 'lab', 'dev')
        self.apply(ok=False, FUSION_EXPERIMENTAL_BACKENDS='0')
        self.cli('plan', 'dev', '--out', 'deny.plan', ok=False, FUSION_EXPERIMENTAL_BACKENDS='0')
        self.cli('apply', 'dev', '--auto-apply', '--parallelism', '2', ok=False, FUSION_EXPERIMENTAL_BACKENDS='0')
        self.assertFalse(self.calls())
        self.cli('init', 'file')
        self.cli('apply', 'dev', '--auto-apply', '--state-backend', 'lab')
        self.assertFalse((self.root/'.fusion-state').exists())

    def test_backend_recovery(self):
        self.backend_profile()
        self.cli('backend', 'init', 'lab', 'dev')
        self.assertIn('[recovery]', self.apply(ok=False, DROP_REPLY='Committed'))
        status = self.cli('backend', 'status', 'lab', 'dev')
        self.assertIn('locked', status)
        self.assertNotIn('unlocked', status)
        self.assertIn('resources (1)', self.cli('show', 'dev'))
        self.apply(ok=False)
        self.assertFalse((self.root/'.fusion-state').exists())

    def test_backend_corruption(self):
        import sqlite3
        self.backend_profile()
        self.cli('backend', 'init', 'lab', 'dev')
        self.apply()
        db = sqlite3.connect(self.root/'storage/dev.db')
        with db:
            db.execute("UPDATE blobs SET data='{}' WHERE id=(SELECT head FROM control)")
        db.close()
        calls = self.calls()
        self.assertIn('corrupt external snapshot', self.apply(ok=False))
        self.assertEqual(self.calls(), calls)
        self.assertIn('unlocked', self.cli('backend', 'status', 'lab', 'dev'))

    def test_backend_frames(self):
        for line in ['print("synthetic-marker")', 'print("x" * 1048578)',
                     'print("{}\\n{}")', 'print("synthetic-marker", file=sys.stderr); sys.exit(1)']:
            self.script('bad', '#!/usr/bin/python3\nimport sys\nsys.stdin.read()\n' + line + '\n')
            out = self.cli('backend', 'install', 'bad', self.root/'bad', ok=False)
            self.assertNotIn('synthetic-marker', out)
        self.assertEqual(json.loads(self.cli('backend', 'list')), [])

    def test_backend_large_frame(self):
        self.backend_profile()
        self.cli('backend', 'init', 'lab', 'dev')
        # Whitespace-free, above pipe capacity, but resolves to the same path.
        self.profile['config']['root'] = '/./' * 30000 + str(self.root/'storage')
        self.project.write_text(json.dumps(dict(backends=dict(lab=self.profile))))
        self.assertIn('validated', self.cli('backend', 'validate', 'lab'))

    def test_backend_duplicate_registry(self):
        self.backend_profile()
        path = self.root/'.fusion/backends/manifest.json'
        path.write_text(path.read_text().replace('"name":', '"name":"local","name":'))
        self.cli('backend', 'list', ok=False)

    def test_backend_selection_guard(self):
        self.backend_profile()
        self.cli('init', 'file')
        self.cli('init', 'lab', FUSION_EXPERIMENTAL_BACKENDS='0', ok=False)
        self.cli('init', 'lab', 'oops', ok=False)
        self.cli('init', 'lab', '--state-backend', 'file', ok=False)
        self.assertEqual(json.loads(self.project.read_text())['backend'], 'file')

    def test_backend_oversize_preflight(self):
        self.backend_profile()
        self.cli('backend', 'init', 'lab', 'dev')
        items = []
        for i in range(11):
            name = f'item{i}'
            items.append(dict(resource(name), config=json.dumps({
                'Item': dict(name=name, version=1, note='x' * 99000)})))
        self.desired(*items)
        self.assertIn('oversized external snapshot', self.apply(ok=False))
        self.assertFalse(self.calls())
        self.assertIn('empty unlocked', self.cli('backend', 'status', 'lab', 'dev'))


    def external(self):
        self.backend_profile()
        self.cli('backend', 'init', 'lab', 'dev')
        self.desired(P, resource('peer'), C)

    def published(self):
        import sqlite3
        db = sqlite3.connect(self.root/'storage/dev.db')
        try:
            return [json.loads(data) for data, in db.execute(
                'SELECT data FROM blobs WHERE id=(SELECT head FROM control)')]
        finally:
            db.close()

    def wave(self, **kwargs):
        return self.cli('apply', 'dev', '--parallelism', '2', '--auto-apply',
                        TRACE='1', BARRIER='1', **kwargs)

    def test_backend_parallel_order(self):
        self.external()
        self.wave()
        events = (self.root/'events').read_text().splitlines()
        self.assertCountEqual(events[:2], ['start parent', 'start peer'])
        self.assertEqual(events[2:], ['finish peer', 'finish parent', 'start child', 'finish child'])
        snap, = self.published()
        self.assertEqual(snap['parent'], '')
        self.assertCountEqual([item['id'] for item in snap['stack']], ['parent', 'peer', 'child'])
        self.assertEqual(self.cli('backend', 'status', 'lab', 'dev').strip(), 'populated unlocked')
        self.cli('destroy', 'dev', '--parallelism', '2', '--auto-apply')
        self.assertLess(self.calls().index('destroy child'), self.calls().index('destroy parent'))

    def test_backend_parallel_peer_failure(self):
        self.external()
        self.wave(ok=False, FAIL='apply:peer')
        snap, = self.published()
        self.assertEqual([item['id'] for item in snap['stack']], ['parent'])
        self.assertNotIn('apply child', self.calls())
        self.apply()
        self.assertEqual(self.calls().count('apply parent'), 1)

    def test_backend_parallel_failed_publication(self):
        self.external()
        self.assertIn('[recovery]', self.wave(ok=False, DROP_REPLY='Committed'))
        self.assertCountEqual(self.calls(), ['apply peer', 'apply parent'])
        self.assertEqual(len(self.published()[0]['stack']), 1)
        self.assertEqual(self.cli('backend', 'status', 'lab', 'dev').strip(), 'populated locked')

    def test_backend_parallel_conflict(self):
        self.external()
        self.assertIn('[recovery]', self.wave(ok=False, REFUSE_COMMIT='1'))
        self.assertCountEqual(self.calls(), ['apply peer', 'apply parent'])
        self.assertEqual(self.cli('backend', 'status', 'lab', 'dev').strip(), 'empty locked')

    def test_backend_final_failure(self):
        self.external()
        self.desired(P)
        self.assertIn('[recovery]', self.apply(ok=False, REFUSE_COMMIT='1'))
        self.assertEqual(self.cli('backend', 'status', 'lab', 'dev').strip(), 'empty locked')
        self.assertEqual(self.calls(), ['apply parent'])


    def test_backend_parallel_double_failure(self):
        self.external()
        err = self.wave(ok=False, REFUSE_COMMIT='1', FAIL='apply:peer')
        self.assertIn('[recovery]', err)
        self.assertEqual(self.cli('backend', 'status', 'lab', 'dev').strip(), 'empty locked')
        self.assertNotIn('apply child', self.calls())

    def pending_writer(self, *args):
        import select
        proc = sp.Popen([BIN, 'apply', 'dev', *args], cwd=self.root, env=self.env,
                        stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.assertTrue(select.select([proc.stdout], [], [], 8)[0])
        self.assertIn('mock:', proc.stdout.readline())
        return proc

    def test_backend_writer_exclusion(self):
        self.external()
        self.cli('backend', 'init', 'lab', 'other')
        proc = self.pending_writer()
        self.assertIn('[lock]', self.apply(ok=False))
        self.assertFalse(self.calls())
        original = (self.root/'desired').read_text()
        (self.root/'desired').write_text(json.dumps([dict(name='other', resources=[resource('independent')])]))
        self.cli('apply', 'other', '--auto-apply')
        (self.root/'desired').write_text(original)
        _, err = proc.communicate('y\n', timeout=12)
        self.assertEqual(proc.returncode, 0, err)
        self.assertCountEqual(self.calls(), ['apply ' + name for name in ('independent', 'parent', 'peer', 'child')])


    def test_backend_saved_roundtrip(self):
        self.external()
        report = self.save_plan()
        path = self.root/'deploy.fplan'
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(str(self.root), path.read_text())
        self.assertNotIn('fixture:', path.read_text())
        self.assertEqual(report, json.loads(self.cli('plan', 'show', path, '--json')))
        self.cli('apply', 'dev', '--plan', path, '--parallelism', '2', '--auto-apply')
        calls = self.calls()
        self.assertEqual(len(calls), 3)
        self.assertIn('stale', self.apply_plan(ok=False))
        self.assertEqual(self.calls(), calls)

    def test_backend_saved_namespace(self):
        self.external()
        # Same CLI, profile, config bytes, stack name and empty HEAD. Only the
        # validated physical namespace changes beneath the symlink.
        link = self.root/'alias'
        link.symlink_to(self.root/'storage')
        self.profile['config']['root'] = str(link)
        self.project.write_text(json.dumps(dict(backend='lab', backends=dict(lab=self.profile))))
        self.save_plan()
        link.unlink()
        link.symlink_to(self.root/'second')
        self.cli('backend', 'init', 'lab', 'dev')
        self.assertIn('stale', self.apply_plan(ok=False))
        self.assertFalse(self.calls())

    def test_backend_saved_adapter(self):
        self.external()
        self.save_plan()
        self.script('store', (self.root/'store').read_text() + '\n# rebuilt adapter\n')
        self.cli('backend', 'install', 'local', self.root/'store')
        self.assertIn('stale', self.apply_plan(ok=False))
        self.assertFalse(self.calls())

    def test_backend_saved_settings(self):
        self.external()
        self.save_plan()
        cfg = json.loads(self.project.read_text())
        cfg['state_retention'] += 1
        self.project.write_text(json.dumps(cfg))
        self.assertIn('stale', self.apply_plan(ok=False))
        self.assertFalse(self.calls())

    def test_backend_saved_approval(self):
        self.external()
        self.save_plan()
        proc = self.pending_writer('--plan', 'deploy.fplan')
        self.script('replacement', (self.root/'store').read_text() + '\n# replacement\n')
        self.cli('backend', 'install', 'local', self.root/'replacement')
        _, err = proc.communicate('y\n', timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('stale', err)
        self.assertFalse(self.calls())
        self.assertEqual(self.cli('backend', 'status', 'lab', 'dev').strip(), 'empty unlocked')

    def test_backend_saved_source(self):
        self.external()
        self.cli('backend', 'init', 'lab', 'network')
        self.source()
        self.consumer()
        self.save_plan()
        self.cli('refresh', 'network', '--auto-apply', UID_VALUE='changed')
        self.assertIn('stale', self.apply_plan(ok=False))
        self.assertFalse((self.root/'object-app').exists())

    def test_backend_saved_override(self):
        self.external()
        cfg = json.loads(self.project.read_text())
        cfg['backends']['mirror'] = dict(type='local', config=dict(root=str(self.root/'other')))
        self.project.write_text(json.dumps(cfg))
        self.cli('backend', 'init', 'mirror', 'dev')
        self.save_plan()
        err = self.cli('apply', 'dev', '--plan', 'deploy.fplan', '--state-backend', 'mirror',
                       '--auto-apply', ok=False)
        self.assertIn('stale', err)
        self.assertFalse(self.calls())
        self.assertEqual(self.cli('backend', 'status', 'mirror', 'dev').strip(), 'empty unlocked')

    def test_backend_lock_successor(self):
        import sqlite3
        self.external()
        proc = self.pending_writer('--parallelism', '2')
        db = sqlite3.connect(self.root/'storage/dev.db')
        try:
            with db:
                db.execute("UPDATE control SET owner='successor', revision='next'")
            _, err = proc.communicate('y\n', timeout=10)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn('lock', err)
            self.assertFalse(self.calls())
            self.assertEqual(db.execute('SELECT owner,revision,head FROM control').fetchone(),
                             ('successor', 'next', ''))
        finally:
            db.close()

    def test_backend_transfer_saved_plan(self):
        self.backend_profile()
        self.cli('backend', 'init', 'lab', 'dev')
        self.apply()
        self.desired(P)
        self.save_plan()
        calls = self.calls()
        self.script('config', '#!/bin/sh\ntouch config-ran; exit 1\n')
        self.cli('backend','migrate','dev','--from','lab','--to','file','--inventory','dev')
        self.assertFalse((self.root/'config-ran').exists())
        self.script('config', '#!/bin/sh\ncat desired\n')
        self.assertIn('resources (2)', self.cli('show','dev','--state-backend','file'))
        err = self.cli('apply','dev','--plan','deploy.fplan','--state-backend','file','--auto-apply',ok=False)
        self.assertIn('stale', err)
        self.assertEqual(self.calls(), calls)

unittest.main()
