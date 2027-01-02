"""Provider transport benchmark. Run with python3 tests/session_benchmark.py on Linux.

Times plan + apply through the real CLI with tests/session_provider.py, counting
actual provider process starts. Every sample uses a fresh HOME and state, and
fails if the exit status, transport or resulting resources are wrong.

The mock provider is a Python script, so each start costs an interpreter launch.
Compiled providers start faster and save less per avoided start.
"""
import argparse
import json
import os
from pathlib import Path
import resource as usage
import statistics
import subprocess as sp
import tempfile
import time

HERE = Path(__file__).resolve().parent


def resources(count, shape, providers):
    """chain: each resource depends on the previous. wide: all independent."""
    return [dict(id=f'r{i}', provider=f'mock{i % providers}',
                 depends_on=[f'r{i - 1}'] if shape == 'chain' and i else [],
                 config=json.dumps({'Item': dict(name=f'r{i}')})) for i in range(count)]


def sample(binary, count, shape, session, parallelism, delay_ms, providers, recycle_after):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        env = dict(PATH='/usr/bin:/bin', HOME=tmp, CLOUD=tmp, GIT_CONFIG_NOSYSTEM='1',
                   IO_DELAY=str(delay_ms / 1000), FUSION_SESSION='auto' if session else 'off')
        for name, text in (('config', '#!/bin/sh\ncat desired\n'),
                           ('provider', (HERE/'session_provider.py').read_text())):
            (root/name).write_text(text)
            (root/name).chmod(0o755)
        (root/'desired').write_text(json.dumps([dict(name='dev', resources=resources(count, shape, providers))]))

        def run(*args):
            begin = time.perf_counter()
            p = sp.run([binary, *args], env=env, cwd=root, text=True, capture_output=True,
                       stdin=sp.DEVNULL, timeout=600)
            if p.returncode:
                raise SystemExit(f'{args} failed: {p.stdout}{p.stderr}')
            return time.perf_counter() - begin

        for i in range(providers):
            run('plugin', 'install', f'mock{i}', str(root/'provider'))
        if recycle_after:
            (root/'fusion.json').write_text(json.dumps(dict(provider_session_recycle_after=recycle_after)))
        (root/'starts').unlink()
        before = usage.getrusage(usage.RUSAGE_CHILDREN)
        plan = run('plan', 'dev', '--parallelism', str(parallelism))
        apply = run('apply', 'dev', '--auto-apply', '--parallelism', str(parallelism))
        after = usage.getrusage(usage.RUSAGE_CHILDREN)
        starts = len((root/'starts').read_text().splitlines())
        noop = run('plan', 'dev', '--parallelism', str(parallelism))
        effects = (root/'effects').read_text().splitlines()
        transport = 'session' if session else 'argv'
        assert sorted(effects) == sorted(f'{transport} apply r{i}' for i in range(count)), effects[:5]
        assert len(list(root.glob('object-*'))) == count
        cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
        return dict(plan=plan, apply=apply, total=plan + apply, noop=noop, cpu=cpu, starts=starts)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--sizes', type=int, nargs='+', default=[1, 10, 100])
    parser.add_argument('--parallelism', type=int, nargs='+', default=[1])
    parser.add_argument('--shape', choices=['chain', 'wide'], default='wide')
    parser.add_argument('--delay-ms', type=float, default=0, help='simulated I/O per operation')
    parser.add_argument('--providers', type=int, default=1, help='spread resources across this many')
    parser.add_argument('--recycle-after', type=int, help='set provider_session_recycle_after')
    parser.add_argument('--repeat', type=int, default=3)
    parser.add_argument('--transport', choices=['argv', 'session'], nargs='+', default=['argv', 'session'])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as build:
        binary = os.getenv('FUSION_BIN')
        if not binary:
            binary = str(Path(build)/'fusion')
            sp.run(['blood', 'build', 'fusion_engine.main', '-o', binary], cwd=HERE.parent, check=True)
        print(f'shape={args.shape} delay={args.delay_ms}ms providers={args.providers} recycle={args.recycle_after or "default"} repeat={args.repeat} (medians, seconds)')
        print(f'{"size":>5} {"par":>3} {"transport":>9} {"plan":>8} {"apply":>8} {"total":>8} {"worst":>8} {"noop":>8} {"cpu":>8} {"starts":>6}')
        for size in args.sizes:
            for parallelism in args.parallelism:
                # Interleave transports so machine noise affects each equally.
                rows = {name: [] for name in args.transport}
                for _ in range(args.repeat):
                    for name in args.transport:
                        rows[name].append(sample(binary, size, args.shape, name == 'session',
                                                 parallelism, args.delay_ms, args.providers, args.recycle_after))
                for name, samples in rows.items():
                    mid = {key: statistics.median(s[key] for s in samples) for key in samples[0]}
                    worst = max(s['total'] for s in samples)
                    print(f'{size:5} {parallelism:3} {name:>9} {mid["plan"]:8.3f} {mid["apply"]:8.3f} '
                          f'{mid["total"]:8.3f} {worst:8.3f} {mid["noop"]:8.3f} {mid["cpu"]:8.3f} {mid["starts"]:6.0f}', flush=True)


if __name__ == '__main__':
    main()
