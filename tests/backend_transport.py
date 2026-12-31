"""Offline process spike. The Python child is not a storage adapter."""
import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import unittest

LIMIT = 1048576
ROOT = Path(__file__).resolve().parent


def peer(mode):
    if mode == 'timeout':
        time.sleep(5)
    if mode == 'pressure':
        sys.stdout.buffer.write(b' ' * 131072)
        sys.stdout.flush()
    request = json.load(sys.stdin.buffer)
    if mode == 'overflow':
        print('x' * (LIMIT + 1))
    elif mode == 'failed':
        print('{}')
        sys.exit(1)
    else:
        print(json.dumps(request, separators=(',', ':'), ensure_ascii=False))


class Transport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.binary = Path(tmp.name) / 'probe'
        sp.run(['blood', 'build', 'probe.main', '-o', cls.binary],
               cwd=ROOT / 'backend_probe', check=True)

    def call(self, mode, data):
        return sp.run([self.binary, sys.executable, __file__, mode], input=data,
                      capture_output=True, timeout=4)

    def test_boundary(self):
        data = b'"' + b'a' * (LIMIT - 2) + b'"'
        self.assertEqual(self.call('echo', data).stdout, data + b'\n')
        self.assertNotEqual(self.call('echo', data + b' ').returncode, 0)

    def test_pressure(self):
        data = ('"' + 'λ' * 120000 + '"').encode()
        self.assertEqual(json.loads(self.call('pressure', data).stdout), json.loads(data))

    def test_fail_closed(self):
        for mode in ['timeout', 'overflow', 'failed']:
            with self.subTest(mode=mode):
                result = self.call(mode, b'{}')
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(result.stdout)


if __name__ == '__main__':
    if len(sys.argv) == 2 and sys.argv[1] in ('echo', 'failed', 'overflow', 'timeout', 'pressure'):
        peer(sys.argv[1])
    else:
        unittest.main()
