"""Session transport through the real CLI. Run with python3 tests/provider_session.py on Linux.

Every case uses a disposable HOME, local state and tests/session_provider.py.
"""
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import time
import unittest

BUILD = tempfile.TemporaryDirectory()
BIN = Path(os.environ['FUSION_BIN']) if 'FUSION_BIN' in os.environ else Path(BUILD.name)/'fusion'
if 'FUSION_BIN' not in os.environ:
    sp.run(['blood', 'build', 'fusion_engine.main', '-o', BIN], check=True)

# The provider has written the resource, but no valid acknowledgement arrives.
LOST_REPLIES = ('crash', 'wrongid', 'truncated', 'nolf', 'malformed', 'badversion',
                'inconsistent', 'extra', 'nonutf8', 'hang', 'dupkey', 'dupnested', 'extrafield',
                'drip', 'flood', 'overlimit')


def resource(name, *deps, size=1):
    return dict(id=name, provider='mock', depends_on=list(deps),
                config=json.dumps({'Item': dict(name=name, data='x' * size)}))


def running(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0] != 'Z'
    except FileNotFoundError:
        return False


def wait_until(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError('condition not met in time')
        time.sleep(0.01)


class Session(unittest.TestCase):
    def setUp(self):
        self.reset()

    def reset(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = dict(PATH='/usr/bin:/bin', HOME=tmp.name, CLOUD=tmp.name, FUSION_SESSION='1',
                        GIT_CONFIG_NOSYSTEM='1')
        self.script('config', '#!/bin/sh\ncat desired\n')
        self.script('provider', Path(__file__).with_name('session_provider.py').read_text())
        self.cli('plugin', 'install', 'mock', self.root/'provider')
        self.desired(resource('a'))

    def script(self, name, text):
        path = self.root/name
        path.write_text(text)
        path.chmod(0o755)

    def desired(self, *resources):
        (self.root/'desired').write_text(json.dumps([dict(name='dev', resources=resources)]))

    def settings(self, **values):
        (self.root/'fusion.json').write_text(json.dumps(values))

    def cli(self, *args, ok=True, **env):
        p = sp.run([BIN, *args], env={**self.env, **env}, cwd=self.root, text=True,
                   capture_output=True, timeout=60, stdin=sp.DEVNULL)
        text = p.stdout + p.stderr
        self.assertEqual(p.returncode == 0, ok, text)
        self.assertNotIn('SECRET-MARKER', text)
        self.assertEqual(self.alive(), [])
        return text

    def pids(self, since=0):
        return [int(line.split()[1]) for line in self.lines('ops')[since:]]

    def alive(self):
        """Provider processes that outlived the command."""
        return [pid for pid in set(self.pids()) if running(pid)]

    def apply(self, *args, **kw):
        return self.cli('apply', 'dev', '--auto-apply', *args, **kw)

    def lines(self, name):
        path = self.root/name
        return path.read_text().splitlines() if path.exists() else []

    def ops(self, operation=None):
        """Operations seen by the provider as (transport, operation, name)."""
        seen = [(t, op, name) for t, _, op, name in (line.split() for line in self.lines('ops'))]
        return [entry for entry in seen if operation in (None, entry[1])]

    def assert_locked(self, text):
        self.assertIn('lock retained for recovery', text)
        before = self.lines('effects')
        self.apply(ok=False)
        self.assertEqual(self.lines('effects'), before)

    def assert_unlocked(self):
        self.apply()

    def test_lost_apply_reply(self):
        for mode in LOST_REPLIES:
            with self.subTest(mode=mode):
                self.reset()
                self.settings(provider_timeout_ms=1500)
                text = self.apply(ok=False, MODE=mode)
                self.assertEqual(self.lines('effects'), ['session apply a'])
                self.assert_locked(text)

    def test_lost_destroy_reply(self):
        for mode in ('crash', 'wrongid', 'hang'):
            with self.subTest(mode=mode):
                self.reset()
                self.settings(provider_timeout_ms=1500)
                self.apply()
                text = self.cli('destroy', 'dev', '--auto-apply', ok=False, MODE=mode, FAULT_OP='destroy')
                self.assertEqual(self.lines('effects'), ['session apply a', 'session destroy a'])
                self.assert_locked(text)

    def test_partial_mutation_write(self):
        # Larger than a pipe, so the write fails after the provider took some of it.
        self.desired(resource('a', size=90000))
        text = self.apply(ok=False, MODE='partial', FAULT_OP='plan')
        self.assertEqual(self.ops('apply'), [])
        self.assert_locked(text)

    def test_reply_then_exit_is_acknowledged(self):
        self.apply(MODE='exitafter')
        self.assertEqual(self.lines('effects'), ['session apply a'])
        self.assertIn('mock:a', self.cli('show', 'dev'))

    def test_refusal_is_final(self):
        text = self.apply(ok=False, MODE='refuse')
        self.assertIn('[Denied] not allowed', text)
        self.assertEqual(self.ops('apply'), [('session', 'apply', 'a')])
        self.assertNotIn('lock retained', text)
        self.assert_unlocked()

    def test_retryable_mutation_is_not_retried(self):
        self.apply(ok=False, MODE='busy')
        self.assertEqual(self.ops('apply'), [('session', 'apply', 'a')])
        self.assert_unlocked()

    def test_read_retry_budget(self):
        for operation in ('read', 'plan'):
            with self.subTest(operation=operation):
                self.reset()
                self.cli('plan', 'dev', MODE='transient', FAULT_OP=operation)
                self.assertEqual(self.ops(operation), [('session', operation, 'a')] * 2)
                self.reset()
                self.cli('plan', 'dev', ok=False, MODE='busy', FAULT_OP=operation)
                self.assertEqual(self.ops(operation), [('session', operation, 'a')] * 3)

    def test_failed_read_has_no_fallback(self):
        for mode in ('crash', 'malformed', 'truncated'):
            with self.subTest(mode=mode):
                self.reset()
                text = self.apply(ok=False, MODE=mode, FAULT_OP='read')
                self.assertEqual(self.ops(), [('session', 'read', 'a')])
                self.assertNotIn('lock retained', text)
                self.assert_unlocked()

    def test_false_advertising_fails(self):
        text = self.apply(ok=False, MODE='noserve')
        self.assertEqual(self.ops(), [])
        self.assertNotIn('lock retained', text)

    def test_later_waves_stop(self):
        self.desired(resource('a'), resource('b', 'a'))
        text = self.apply(ok=False, MODE='crash', FAULT_NAME='a')
        self.assertEqual(self.lines('effects'), ['session apply a'])
        self.assert_locked(text)

    def test_peer_success_is_recorded(self):
        self.desired(resource('a'), resource('b'))
        text = self.apply('--parallelism', '2', ok=False, MODE='crash', FAULT_NAME='a')
        self.assertEqual(sorted(self.lines('effects')), ['session apply a', 'session apply b'])
        shown = self.cli('show', 'dev')
        self.assertIn('mock:b', shown)
        self.assertNotIn('mock:a', shown)
        self.assert_locked(text)

    def test_legacy_provider_uses_argv(self):
        self.apply(LEGACY='1')
        self.assertNotIn('serve', self.lines('starts'))
        self.assertEqual(self.lines('effects'), ['argv apply a'])

    def test_off_by_default(self):
        self.apply(FUSION_SESSION='0')
        self.assertNotIn('serve', self.lines('starts'))

    def test_frame_limit_is_inclusive(self):
        self.apply(MODE='limit')
        self.assertEqual(self.lines('effects'), ['session apply a'])

    def test_split_frames_and_noisy_stderr(self):
        item = resource('a')
        item['config'] = json.dumps({'Item': dict(name='a', data='\u00e9\u6f22\U0001f600')}, ensure_ascii=False)
        self.desired(item)
        self.apply()
        self.cli('refresh', 'dev', MODE='split', FAULT_OP='read')
        self.assertIn('no changes', self.cli('plan', 'dev'))

    def test_oversized_request_is_not_sent(self):
        self.desired(resource('a', size=1048576))
        text = self.apply(ok=False)
        self.assertIn('request exceeds the 1 MiB', text)
        self.assertEqual(self.ops(), [])
        self.assertNotIn('lock retained', text)

    def test_large_request(self):
        # Beyond both the pipe capacity and the argv limit for one argument.
        self.desired(resource('a', size=500000))
        self.apply()
        self.assertIn('no changes', self.cli('plan', 'dev'))

    def test_refuses_what_it_could_not_plan_again(self):
        self.desired(resource('a', size=700000))
        text = self.apply(ok=False)
        self.assertIn('could not be planned again', text)
        self.assertEqual(self.lines('effects'), [])
        self.assertNotIn('lock retained', text)

    def test_provider_that_never_reads(self):
        self.settings(provider_timeout_ms=700)
        self.desired(resource('a', size=200000))
        for mode, reason in (('deaf', 'timeout after 700ms'), ('banner', 'session')):
            with self.subTest(mode=mode):
                self.assertIn(reason, self.cli('plan', 'dev', ok=False, MODE=mode))

    def starts(self, kind):
        return self.lines('starts').count(kind)

    def test_one_process_serves_a_command(self):
        items = [resource(f'r{i}') for i in range(10)]
        self.desired(*items)
        for command in (('plan', 'dev'), ('apply', 'dev', '--auto-apply'), ('refresh', 'dev', '--auto-apply'),
                        ('destroy', 'dev', '--auto-apply')):
            with self.subTest(command=command[0]):
                before, serves = len(self.lines('ops')), self.starts('serve')
                self.cli(*command)
                self.assertEqual(len(set(self.pids(before))), 1)
                self.assertEqual(self.starts('serve') - serves, 1)
                self.assertGreaterEqual(len(self.pids(before)), 10)

    def test_request_ids_are_unique(self):
        self.desired(*[resource(f'r{i}') for i in range(8)])
        self.apply('--parallelism', '4', MODE='transient', FAULT_OP='read')
        ids = self.lines('ids')
        self.assertEqual(len(ids), len(set(ids)))

    def test_one_process_per_provider(self):
        self.script('second', (self.root/'provider').read_text())
        self.cli('plugin', 'install', 'second', self.root/'second')
        self.desired(*[dict(resource(f'r{i}'), provider=('mock', 'second')[i % 2]) for i in range(6)])
        self.apply()
        self.assertEqual(self.starts('serve'), 2)
        self.assertEqual(len(set(self.pids())), 2)

    def test_refusals_and_retries_keep_the_process(self):
        self.cli('plan', 'dev', MODE='transient', FAULT_OP='read')
        self.assertEqual(len(set(self.pids())), 1)
        self.apply(ok=False, MODE='refuse')
        self.assertEqual(self.starts('serve'), 2)

    def test_idle_exit_is_replaced_without_replay(self):
        for operation in ('read', 'plan', 'apply'):
            with self.subTest(operation=operation):
                self.reset()
                self.desired(resource('a'), resource('b'))
                self.apply(MODE='exitafter', FAULT_OP=operation)
                self.assertEqual(self.lines('effects'), ['session apply a', 'session apply b'])
                self.assertEqual(len(self.ops()), 6)
                self.assertGreater(len(set(self.pids())), 1)

    def test_parallel_requests_use_separate_processes(self):
        self.desired(*[resource(f'r{i}') for i in range(8)])
        self.apply('--parallelism', '4', IO_DELAY='0.05')
        applied = {line.split()[1] for line in self.lines('ops') if ' apply ' in line}
        self.assertGreaterEqual(len(applied), 4)
        self.assertEqual(len(self.lines('effects')), 8)

    def start(self, *args, **env):
        p = sp.Popen([BIN, *args], env={**self.env, **env}, cwd=self.root, text=True,
                     stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
        self.addCleanup(lambda: (p.kill(), p.communicate()) if p.poll() is None else p.stdout.close())
        return p

    def test_processes_close_before_approval(self):
        p = self.start('apply', 'dev')
        wait_until(lambda: len(self.ops('plan')) == 1)
        wait_until(lambda: not self.alive())
        self.assertIsNone(p.poll())
        self.assertEqual(self.ops('apply'), [])
        out, _ = p.communicate('y\n', timeout=20)
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(self.lines('effects'), ['session apply a'])
        self.assertEqual(len(set(self.pids())), 2)
        self.assertEqual(self.alive(), [])

    def test_provider_replaced_during_approval(self):
        p = self.start('apply', 'dev')
        wait_until(lambda: len(self.ops('plan')) == 1)
        wait_until(lambda: not self.alive())
        self.script('next', (self.root/'provider').read_text())
        (self.root/'next').rename(self.root/'provider')
        out, _ = p.communicate('y\n', timeout=20)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn('changed during this command', out)
        self.assertEqual(self.lines('effects'), [])

    def test_killed_command_leaves_no_process(self):
        p = self.start('apply', 'dev', '--auto-apply', IO_DELAY='0.3')
        wait_until(lambda: self.ops('apply'))
        p.kill()
        p.communicate()
        wait_until(lambda: not self.alive())
        # The provider finished the request it had accepted; the lock still stands.
        self.assertEqual(self.lines('effects'), ['session apply a'])
        self.apply(ok=False)
        self.assertEqual(self.lines('effects'), ['session apply a'])

    def test_one_negotiation_per_command(self):
        for session in '01':
            for command in (('plan', 'dev'), ('apply', 'dev', '--auto-apply'), ('refresh', 'dev'),
                            ('destroy', 'dev', '--auto-apply')):
                with self.subTest(session=session, command=command[0]):
                    before = self.starts('metadata')
                    self.desired(resource('a'), resource('b'), resource('c', 'a'))
                    self.cli(*command, FUSION_SESSION=session)
                    self.assertEqual(self.starts('metadata') - before, 1)

    def test_negotiation_leaves_no_files(self):
        self.apply()
        self.assertEqual([path.name for path in (self.root/'.fusion/plugins').iterdir()], ['manifest.json'])

    def test_negotiates_each_provider(self):
        self.script('second', (self.root/'provider').read_text())
        self.cli('plugin', 'install', 'second', self.root/'second')
        before = self.starts('metadata')
        self.desired(resource('a'), dict(resource('b'), provider='second'), resource('c'))
        self.apply()
        self.assertEqual(self.starts('metadata') - before, 2)

    def test_retried_negotiation_is_cached_once(self):
        source = (self.root/'provider').read_text()
        self.script('provider', source.replace("    if sys.argv[1] == 'metadata':\n", """    if sys.argv[1] == 'metadata':
        if (root/'starts').read_text().split().count('metadata') == 2:
            print(json.dumps(refusal('Busy', 'try later', retryable=True)))
            sys.exit(0)
"""))
        self.desired(resource('a'), resource('b'))
        self.cli('plan', 'dev')  # installation made the first call
        self.assertEqual(self.starts('metadata'), 3)

    def test_replaced_binary_stops_before_mutation(self):
        for session in '01':
            with self.subTest(session=session):
                self.reset()
                source = (self.root/'provider').read_text()
                self.script('replacement', source)
                # The provider replaces its own binary after answering plan.
                self.script('provider', source.replace("    if operation == 'plan':\n", """    if operation == 'plan':
        if (root/'replacement').exists():
            os.replace(root/'replacement', root/'provider')
"""))
                text = self.apply(ok=False, FUSION_SESSION=session)
                self.assertIn('changed during this command', text)
                self.assertNotIn('lock retained', text)
                self.assertEqual(self.lines('effects'), [])
                self.assert_unlocked()

    def test_replaced_link_target_stops_before_mutation(self):
        for session in '01':
            with self.subTest(session=session):
                self.reset()
                source = (self.root/'provider').read_text()
                self.script('replacement', source)
                self.script('target', source.replace("    if operation == 'plan':\n", """    if operation == 'plan':
        if (root/'replacement').exists():
            os.replace(root/'replacement', root/'target')
"""))
                (self.root/'provider').unlink()
                (self.root/'provider').symlink_to(self.root/'target')
                text = self.apply(ok=False, FUSION_SESSION=session)
                self.assertIn('changed during this command', text)
                self.assertEqual(self.lines('effects'), [])

    def test_argv_failure_after_running_is_uncertain(self):
        text = self.apply(ok=False, FUSION_SESSION='0', MODE='verbose')
        self.assertEqual(self.lines('effects'), ['argv apply a'])
        self.assert_locked(text)

    def test_argv_failure_to_start_is_not_uncertain(self):
        source = (self.root/'provider').read_text()
        self.script('provider', source.replace("    if operation == 'plan':\n",
                                               "    if operation == 'plan':\n        (root/'provider').chmod(0o600)\n"))
        text = self.apply(ok=False, FUSION_SESSION='0')
        self.assertIn('cannot execute mock apply', text)
        self.assertNotIn('lock retained', text)
        (self.root/'provider').chmod(0o755)
        self.assertEqual(self.lines('effects'), [])

    def test_installs_relative_path_as_absolute(self):
        self.cli('plugin', 'install', 'mock', 'provider')
        manifest = json.loads((self.root/'.fusion/plugins/manifest.json').read_text())
        self.assertEqual(manifest[0]['bin'], str((self.root/'provider').resolve()))
        self.apply()

    def lifecycle(self, session):
        """Run the same command sequence and return everything observable."""
        self.reset()
        self.env['FUSION_SESSION'] = session
        seen = []
        self.desired(resource('a'), resource('b', 'a'))
        seen.append(self.cli('plan', 'dev'))
        self.apply()
        seen.append(self.cli('plan', 'dev'))
        self.desired(resource('a', size=3), resource('b', 'a'))
        seen.append(self.cli('plan', 'dev'))
        self.apply()
        (self.root/'object-b').write_text(json.dumps({'Item': dict(name='b', data='drift')}))
        self.cli('refresh', 'dev', '--auto-apply')
        seen.append(self.cli('show', 'dev'))
        self.cli('rollback', 'dev', '--auto-apply')
        seen.append(self.cli('outputs', 'dev'))
        (self.root/'object-c').write_text(json.dumps({'Item': dict(name='c', data='c')}))
        self.cli('import', 'dev', 'mock', 'c', '--auto-import')
        seen.append(self.cli('show', 'dev'))
        self.cli('destroy', 'dev', '--auto-apply')
        transports = {entry[0] for entry in self.ops()}
        self.assertEqual(transports, {'session' if session == '1' else 'argv'})
        seen.append([entry[1:] for entry in self.ops()])
        seen.append([line.split()[1:] for line in self.lines('effects')])
        seen.append(sorted(path.name for path in self.root.glob('object-*')))
        return seen

    def test_matches_argv(self):
        self.assertEqual(self.lifecycle('1'), self.lifecycle('0'))


if __name__ == '__main__':
    unittest.main()
