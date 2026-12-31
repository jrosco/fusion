"""Independent contract vectors: Python sends two frames to a Blood codec harness.

This is not the adapter transport (one request per process); no engine or state.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TARGET = dict(identity='fixture:west', stack='dev', config='{}')
GUARD = dict(owner='op1', revision='r2')
NEXT = dict(owner='op1', revision='r3')
DATA = '  {"opaque":"λ"}\n'
CAPS = 'validate init read_head read_snapshot write_snapshot lock verify_lock commit unlock'.split()


def request(tag, **args):
    if tag not in ('Metadata', 'Validate'):
        args['target'] = TARGET
    return dict(protocol=1, operation={tag: args})


def reply(tag, **args):
    return dict(protocol=1, result={tag: args})


OFFER = request('Metadata', protocols=[1])
COMMIT = request('Commit', guard=GUARD, expected='', snapshot='s1', receipt='c1')
SUCCESS = reply('Committed', guard=NEXT, head='s1', receipt='c1')
CONFLICT = reply('Failure', code='RevisionConflict', message='Refresh the control record', retryable=False)


class Consumer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cls.bin = root / 'fixture'
        shutil.copytree(ROOT / 'backend_protocol', root / 'backend_protocol')
        shutil.copytree(ROOT / 'tests/backend_consumer', root / 'consumer')
        (root / 'workspace.blood').write_text('Workspace { members: ["backend_protocol", "consumer"] }\n')
        sp.run(['blood', 'build', 'consumer.main', '-o', cls.bin], cwd=root, check=True)

    def exchange(self, call, response=None, reject=False):
        lines = [call] if response is None else [call, response]
        data = ''.join((x if isinstance(x, str) else json.dumps(x)) + '\n' for x in lines)
        result = sp.run([self.bin], input=data, text=True, capture_output=True, timeout=4)
        if reject:
            self.assertEqual(result.returncode, 1)
            self.assertFalse(result.stdout)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        decoded, answer = map(json.loads, result.stdout.splitlines())
        self.assertEqual(decoded, call)
        if response is not None:
            self.assertEqual(answer, response)
        return answer

    def test_spec_examples(self):
        spec = (ROOT / 'BACKEND_PROTOCOL.md').read_text()
        examples = re.findall(r'```json\n(.*?)\n```', spec, re.S)
        self.assertEqual(list(map(json.loads, examples)),
                         [OFFER, reply('Metadata', capabilities=CAPS), COMMIT, SUCCESS, CONFLICT])
        self.assertEqual(self.exchange(OFFER), reply('Metadata', capabilities=CAPS))
        refusal = self.exchange(request('Metadata', protocols=[2]))
        self.assertEqual(refusal['result']['Failure']['code'], 'UnsupportedProtocol')

    def test_vectors(self):
        pairs = [
            (request('Validate', config='{}'), reply('Validated', identity='fixture:west')),
            (request('Init'), reply('Initialized', revision='r1')),
            (request('ReadHead'), reply('Control', head='', owner='', receipt='', revision='r1')),
            (request('Lock', owner='op1', revision='r1'), reply('Locked', guard=GUARD)),
            (request('VerifyLock', guard=GUARD), reply('Verified', guard=GUARD)),
            (request('WriteSnapshot', guard=GUARD, snapshot='s1', data=DATA), reply('Stored', snapshot='s1')),
            (request('ReadSnapshot', snapshot='s1'), reply('Snapshot', snapshot='s1', data=DATA)),
            (COMMIT, SUCCESS), (COMMIT, CONFLICT),
            (request('Unlock', guard=NEXT), reply('Unlocked', revision='r4')),
            (request('ReadHead'), reply('Failure', code='Unavailable', message='busy', retryable=True)),
        ]
        for call, answer in pairs:
            with self.subTest(call=call):
                self.exchange(call, answer)

    def test_reject_invalid_requests(self):
        for bad in [OFFER | {'protocol': 2}, request('Metadata', protocols=[]),
                    request('Validate', config='[]'), request('Unknown'),
                    request('Unlock', guard=GUARD | {'extra': 1}),
                    request('Lock', owner='', revision='r1'),
                    request('ReadSnapshot', snapshot=''),
                    json.dumps(OFFER) + '{}', '{', 'null',
                    '{"protocol":1,"operation":{"Metadata":{"protocols":[1],"protocols":[1]}}}']:
            with self.subTest(bad=bad):
                self.exchange(bad, reject=True)

    def test_invalid_control_and_capabilities(self):
        self.exchange(request('ReadHead'), reply('Control', revision='r2', head='s1',
                                                owner='', receipt=''), reject=True)
        self.exchange(OFFER, reply('Metadata', capabilities=CAPS + ['lock']), reject=True)
        self.exchange(request('VerifyLock', guard=GUARD), reply('Verified', guard=NEXT), reject=True)
        self.exchange(request('Unlock', guard=GUARD), reply('Unlocked', revision='r2'), reject=True)
        self.exchange(request('ReadSnapshot', snapshot='s1'),
                      reply('Snapshot', snapshot='s2', data=DATA), reject=True)

    def test_reject_invalid_replies(self):
        for bad in [SUCCESS | {'protocol': 2}, SUCCESS | {'extra': False},
                    reply('Committed', guard=NEXT, head='s2', receipt='c1'),
                    reply('Committed', guard=NEXT, head='s1', receipt='c2'),
                    reply('Committed', guard=NEXT | {'owner': 'op2'}, head='s1', receipt='c1'),
                    reply('Committed', guard=GUARD, head='s1', receipt='c1'),
                    reply('Committed', guard=NEXT, head='s1'),
                    reply('Stored', snapshot='s1'), reply('Failure', code='Busy', message='busy')]:
            with self.subTest(bad=bad):
                self.exchange(COMMIT, bad, reject=True)


if __name__ == '__main__':
    unittest.main()
