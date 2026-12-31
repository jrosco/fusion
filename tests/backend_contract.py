"""Protocol-level race and fencing tests against disposable local storage."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest


class Backend(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.target = dict(config=json.dumps(dict(root=tmp.name)), stack='dev')
        self.target.update(self.call('Validate', config=self.target['config'])['Validated'])
        self.initial = self.call('Init')['Initialized']['revision']

    def call(self, name, **fields):
        if name != 'Validate':
            fields['target'] = self.target
        request = dict(protocol=1, operation={name: fields})
        data = sp.check_output([sys.executable, Path(__file__).with_name('backend_fixture.py').resolve()],
                               input=json.dumps(request), cwd=self.root, text=True, timeout=5,
                               env=dict(HOME=str(self.root), PATH='/usr/bin:/bin'))
        return json.loads(data)['result']

    def test_competing_clients(self):
        def acquire(owner):
            return self.call('Lock', owner=owner, revision=self.initial)
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(acquire, ['a', 'b']))
        self.assertCountEqual([next(iter(r)) for r in replies], ['Locked', 'Failure'])
        control = self.call('ReadHead')['Control']
        self.assertEqual(next(r['Locked']['guard'] for r in replies if 'Locked' in r),
                         dict(owner=control['owner'], revision=control['revision']))

    def test_stale_guard_cannot_publish_or_unlock(self):
        guard = self.call('Lock', owner='a', revision=self.initial)['Locked']['guard']
        data = '{"schema":3,"parent":"","stack":[]}'
        snapshot = hashlib.sha256(data.encode()).hexdigest()
        self.assertIn('Stored', self.call('WriteSnapshot', guard=guard, snapshot=snapshot, data=data))
        args = dict(guard=guard, expected='', snapshot=snapshot, receipt='first')
        current = self.call('Commit', **args)['Committed']['guard']
        self.assertNotEqual(guard['revision'], current['revision'])
        self.assertIn('Failure', self.call('Commit', **dict(args, guard=current)))
        for stale in (guard, dict(current, owner='b')):
            self.assertIn('Failure', self.call('Unlock', guard=stale))
            self.assertIn('Failure', self.call('Commit', guard=stale, snapshot=snapshot,
                                               expected=snapshot, receipt='second'))
        self.assertEqual(self.call('ReadHead')['Control'], dict(current, receipt='first', head=snapshot))
        unlocked = self.call('Unlock', guard=current)['Unlocked']
        self.assertIn('Failure', self.call('Lock', owner='b', revision=self.initial))
        self.assertIn('Locked', self.call('Lock', owner='b', **unlocked))
        self.assertIn('Failure', self.call('Unlock', guard=current))
        self.assertEqual(self.call('ReadHead')['Control']['owner'], 'b')


if __name__ == '__main__':
    unittest.main()
