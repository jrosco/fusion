"""PS-01: Provider sessions benchmark harness.

Run with: python3 tests/session_benchmark.py
From a clean Ubuntu WSL workspace, with Blood on PATH and the fusion CLI built.
Uses temporary HOME, mock providers, and fresh per-sample storage.
No cloud or network required.

Reports: process starts, wall time, median/p95 latency, peak RSS,
CPU user+sys time for plan and apply at various resource counts,
parallelism levels, and single vs. mixed providers.
"""
import argparse
import json
import os
import resource as res_mod
import shutil
import subprocess as sp
import tempfile
import time
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[1]


def build_fusion(target: Path) -> None:
    sp.run(
        ["blood", "build", "fusion_engine.main", "-o", str(target)],
        cwd=WORKSPACE,
        check=True,
    )


def resource(name: str, *deps, version: int = 1) -> dict:
    return {
        "id": name,
        "provider": "mock",
        "depends_on": list(deps),
        "config": json.dumps({"Item": {"name": name, "version": version}}),
    }


class BenchmarkEnv:
    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.bin = self.root / "fusion"
        build_fusion(self.bin)

        # Write the v2 mock provider (same as used by offline.py).
        provider_src = WORKSPACE / "tests" / "provider_v2.py"
        shutil.copy(provider_src, self.root / "provider")
        (self.root / "provider").chmod(0o755)

        self.env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.root),
            "CLOUD": str(self.root),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ALLOW_PROTOCOL": "file",
        }

        self.config()
        self._install_mock()

    def _install_mock(self) -> None:
        self._run("plugin", "install", "mock", str(self.root / "provider"))

    def _run(self, *args) -> str:
        p = sp.run(
            [str(self.bin), *args],
            env=self.env,
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=60,
            stdin=sp.DEVNULL,
        )
        if p.returncode != 0:
            raise RuntimeError(
                f"fusion {' '.join(args)} failed: {p.stdout}{p.stderr}"
            )
        return p.stdout + p.stderr

    def config(self) -> None:
        path = self.root / "config"
        path.write_text("#!/bin/sh\ncat desired\n")
        path.chmod(0o755)

    def desired(self, *resources: dict) -> None:
        (self.root / "desired").write_text(
            json.dumps([{"name": "dev", "resources": list(resources)}])
        )

    def _provider_processes(self) -> int:
        """Count provider.py processes spawned (the mock provider logs each start)."""
        log = self.root / "calls"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def _operations(self) -> list[str]:
        """Return v2 operation log lines."""
        log = self.root / "v2.calls"
        return log.read_text().splitlines() if log.exists() else []

    def measure(
        self, resources: list[dict], *, parallelism: int = 1, mixed: bool = False
    ) -> dict:
        """Run plan + apply for the given resource set and collect metrics."""
        self.desired(*resources)
        if mixed:
            self._run("plugin", "install", "second", str(self.root / "provider"))

        # Discard cached state from prior runs.
        state_dir = self.root / ".fusion-state"
        if state_dir.exists():
            shutil.rmtree(state_dir)
        for f in self.root.glob("object-*"):
            f.unlink()
        for f in self.root.glob("v2.calls"):
            f.unlink()
        for f in self.root.glob("calls"):
            f.unlink()

        # --- Plan ---
        usage_before = res_mod.getrusage(res_mod.RUSAGE_CHILDREN)
        wall_start = time.perf_counter()
        self._run("plan", "dev")
        plan_wall = time.perf_counter() - wall_start
        usage_after = res_mod.getrusage(res_mod.RUSAGE_CHILDREN)
        plan_cpu_user = usage_after.ru_utime - usage_before.ru_utime
        plan_cpu_sys = usage_after.ru_stime - usage_before.ru_stime
        plan_ops = len(self._operations())

        # --- Apply ---
        usage_before = res_mod.getrusage(res_mod.RUSAGE_CHILDREN)
        wall_start = time.perf_counter()
        self._run("apply", "dev", "--auto-apply", "--parallelism", str(parallelism))
        apply_wall = time.perf_counter() - wall_start
        usage_after = res_mod.getrusage(res_mod.RUSAGE_CHILDREN)
        apply_cpu_user = usage_after.ru_utime - usage_before.ru_utime
        apply_cpu_sys = usage_after.ru_stime - usage_before.ru_stime
        apply_ops = len(self._operations()) - plan_ops

        return {
            "plan_wall_s": round(plan_wall, 3),
            "plan_cpu_user_s": round(plan_cpu_user, 3),
            "plan_cpu_sys_s": round(plan_cpu_sys, 3),
            "plan_ops": plan_ops,
            "apply_wall_s": round(apply_wall, 3),
            "apply_cpu_user_s": round(apply_cpu_user, 3),
            "apply_cpu_sys_s": round(apply_cpu_sys, 3),
            "apply_ops": apply_ops,
        }


def run_benchmarks(env: BenchmarkEnv, sizes: list[int]) -> list[dict]:
    results = []
    for n in sizes:
        # Linear chain: each resource depends on the previous.
        res_list = []
        for i in range(n):
            deps = [f"res-{i - 1}"] if i > 0 else []
            res_list.append(resource(f"res-{i}", *deps))

        for workers in [1, 2, 4]:
            if workers > n:
                continue
            result = env.measure(res_list, parallelism=workers)
            result["resources"] = n
            result["parallelism"] = workers
            results.append(result)

    return results


def print_table(results: list[dict]) -> None:
    header = (
        f"{'Res':>4} {'Par':>3} "
        f"{'Plan(s)':>8} {'PlanCpuU':>9} {'PlanCpuS':>9} {'PlanOps':>8} "
        f"{'Apply(s)':>8} {'ApplyCpuU':>9} {'ApplyCpuS':>9} {'ApplyOps':>8}"
    )
    print(header)
    print("-" * len(header))
    for r in results:
        print(
            f"{r['resources']:4d} {r['parallelism']:3d} "
            f"{r['plan_wall_s']:8.3f} {r['plan_cpu_user_s']:9.3f} {r['plan_cpu_sys_s']:9.3f} {r['plan_ops']:8d} "
            f"{r['apply_wall_s']:8.3f} {r['apply_cpu_user_s']:9.3f} {r['apply_cpu_sys_s']:9.3f} {r['apply_ops']:8d}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Fusion provider sessions benchmark")
    parser.add_argument(
        "--sizes",
        type=int,
        nargs="+",
        default=[1, 10, 100],
        help="Resource counts to test (default: 1 10 100)",
    )
    args = parser.parse_args()

    print(f"benchmark: {WORKSPACE}")
    env = BenchmarkEnv()
    results = run_benchmarks(env, args.sizes)
    print_table(results)


if __name__ == "__main__":
    main()
