"""Offline public interfaces, including schema validation (python3-jsonschema)."""
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

from jsonschema import Draft202012Validator as Validator

ROOT = Path(__file__).resolve().parents[1]
TMP = tempfile.TemporaryDirectory()
BIN = Path(TMP.name)/'fusion'
sp.run(['blood','build','fusion_engine.main','-o',BIN], cwd=ROOT, check=True)


class Contract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = dict(PATH='/usr/bin:/bin', HOME=tmp.name, CLOUD=tmp.name)
        self.script('config', 'cat manifest.json')
        (self.root/'fusion.json').write_text('{"backend":"git"}')

    def script(self, name, body):
        file = self.root/name
        file.write_text('#!/bin/sh\n'+body+'\n')
        file.chmod(0o700)

    def cli(self, *args, ok=True):
        r = sp.run([BIN,*args], cwd=self.root, env=self.env, text=True,
                   capture_output=True, timeout=6)
        self.assertEqual(r.returncode == 0, ok, r.stderr+r.stdout)
        return r.stdout

    def test_manifest(self):
        schema = json.loads((ROOT/'core/schema.json').read_text())
        Validator.check_schema(schema)
        validator = Validator(schema)
        resource = dict(id='file:demo', provider='example/file',config='{"File":{"name":"demo"}}')
        for change, structural, valid in [({},True,True),({'config':{}},False,False),
                ({'config':''},False,False),({'config':'oops'},True,False),
                ({'config':'[]'},True,False),({'outputs':[]},False,False),
                ({'config':'{"StackOutput":{"stack":"x"}}'},True,False),
                ({'depends_on':['absent']},True,False),({'depends_on':['file:demo']},True,False),
                ({'lifecycle':dict(prevent_destroy=True,retain_on_delete=True)},False,False)]:
            with self.subTest(change=change):
                data = [dict(name='dev',resources=[resource | change])]
                self.assertEqual(validator.is_valid(data),structural)
                (self.root/'manifest.json').write_text(json.dumps(data))
                self.cli('config','validate','./config',ok=valid)
        self.assertFalse((self.root/'.fusion-state').exists())

    def test_invalid_producer(self):
        ref = dict(StackOutput=dict(stack='../wrong',resource='x',output='key'))
        resource = dict(id='f',provider='demo',config=json.dumps(dict(File=ref)))
        (self.root/'manifest.json').write_text(json.dumps([dict(name='dev',resources=[resource])]))
        self.cli('config','validate','./config',ok=False)

    def test_examples(self):
        import re
        spec = (ROOT/'PROTOCOL.md').read_text()
        blocks = [json.loads(t) for t in re.findall(r'```json\n(.*?)\n```',spec,re.S)]
        manifest = next(x for x in blocks if isinstance(x,list) and 'resources' in x[0])
        Validator(json.loads((ROOT/'core/schema.json').read_text())).validate(manifest)
        (self.root/'manifest.json').write_text(json.dumps(manifest))
        self.cli('config','validate','./config')

    def test_metadata_only(self):
        self.script('provider', """echo "$1" >> calls; echo '{"protocol":2,"ok":true,"capabilities":["read","plan","apply","destroy"]}'""")
        self.cli('plugin','test','./provider')
        self.assertEqual((self.root/'calls').read_text().splitlines(),['metadata'])
        self.assertFalse((self.root/'.fusion').exists())
        self.script('bad', """echo '{"protocol":2,"ok":true}'""")
        self.cli('plugin','test','./bad',ok=False)

    def test_optional_schema(self):
        metadata = dict(protocol=2,ok=True,capabilities=['read','plan','apply','destroy'])
        for supported in (False,True):
            if supported:
                metadata['capabilities'].append('schema')
            self.script('provider', f"""if [ "$1" = metadata ]; then echo '{json.dumps(metadata)}'; exit; fi
[ "$1 $2" = 'v2 schema' ] || exit 1
touch asked
echo '{{"protocol":2,"ok":true,"schema":{{"type":"object"}}}}'""")
            self.cli('plugin','install','example/file',self.root/'provider')
            result = self.cli('plugin','schema','example/file',ok=supported)
            self.assertEqual((self.root/'asked').exists(),supported)
            if supported:
                self.assertEqual(json.loads(result),{'type':'object'})


unittest.main()
