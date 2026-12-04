#!/usr/bin/env python
"""
Measure how many cargo-mutants mutants of the Rust broker the Python/Rust comparison tests catch (#49).

cargo-mutants can only run `cargo test`, and the comparison tests are Python tests that need the
extension built with PyO3. This script uses cargo-mutants to generate the mutants
(`cargo mutants --list --json --diff`), then applies each one, builds the extension and runs:

1. differential: `backtesting/test/test_differential.py`, the tests that run the Rust engine
   (`-k rust`), with the fixed `ci` Hypothesis profile
2. native: `backtesting.test.test_native`, the fixed Python/Rust cases, only if step 1 passed

Each mutant gets one outcome:

* caught_differential / caught_native: the first step that failed
* missed: both steps passed. A step that skips more tests than on the unmutated tree counts as
  failed: the Rust tests skip when the extension can't be imported, as in CI's `differential` job.
* unviable: the mutated code doesn't compile
* timeout: a step ran longer than its limit

Every worker builds in its own copy of `backtesting/` and `rust/` with its own target directory.

Usage:

    python -m benchmarks.cargo_mutants
    python -m benchmarks.cargo_mutants --jobs 4 --re 'match_bar'
    python -m benchmarks.cargo_mutants --differential-file path/to/test_differential.py

Run from the repository root with the `.venv` Python. Needs Rust, cargo-mutants and `patch`.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import local

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / 'benchmarks' / 'results'
EXTENSION = 'backtesting/_native' + ('.cpython-%d%d-x86_64-linux-gnu.so' % sys.version_info[:2])

DIFFERENTIAL = [sys.executable, '-m', 'pytest', 'backtesting/test/test_differential.py', '-q', '-x',
                '-k', 'rust', '--hypothesis-profile=ci', '-p', 'no:cacheprovider']
NATIVE = [sys.executable, '-m', 'unittest', '-f', 'backtesting.test.test_native']


def skipped(output):
    """Number of skipped tests in pytest's or unittest's summary."""
    match = re.search(r'(\d+) skipped|skipped=(\d+)', output)
    return int(next(filter(None, match.groups()))) if match else 0


def run(cmd, cwd, timeout=None, env=None):
    start = time.perf_counter()
    try:
        proc = subprocess.run(cmd, cwd=cwd, env=env, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return proc.returncode, proc.stdout, time.perf_counter() - start
    except subprocess.TimeoutExpired as exc:
        return None, exc.stdout or '', time.perf_counter() - start


class Worker:
    def __init__(self, root: Path, source: str, cargo_jobs: int, differential_file=None):
        self.root = root
        shutil.copytree(ROOT / 'backtesting', root / 'backtesting',
                        ignore=shutil.ignore_patterns('__pycache__', '_native*.so'))
        if differential_file:
            shutil.copyfile(differential_file, root / 'backtesting' / 'test' / 'test_differential.py')
        shutil.copytree(ROOT / 'rust', root / 'rust',
                        ignore=shutil.ignore_patterns('target', 'fuzz'))
        self.source = root / 'rust' / source
        self.original = self.source.read_text()
        self.env = dict(os.environ, PYO3_PYTHON=sys.executable, CARGO_TARGET_DIR=str(root / 'target'),
                        CARGO_BUILD_JOBS=str(cargo_jobs), TQDM_DISABLE='1', BOKEH_BROWSER='none',
                        PYTHONDONTWRITEBYTECODE='1')

    def build(self, timeout=None):
        code, output, seconds = run(['cargo', 'build', '--lib', '--quiet', '--manifest-path',
                                     str(self.root / 'rust' / 'Cargo.toml')],
                                    self.root, timeout, self.env)
        if code == 0:
            shutil.copyfile(self.root / 'target' / 'debug' / 'lib_native.so', self.root / EXTENSION)
        return code, output, seconds

    def test(self, cmd, timeout=None):
        return run(cmd, self.root, timeout, self.env)

    def apply(self, diff):
        self.source.write_text(self.original)
        proc = subprocess.run(['patch', '--quiet', '--force', str(self.source)],
                              input=diff, text=True, capture_output=True)
        if proc.returncode:
            raise RuntimeError(f'patch failed: {proc.stdout}{proc.stderr}')

    def restore(self):
        self.source.write_text(self.original)


def list_mutants(source, regex):
    cmd = ['cargo', 'mutants', '--list', '--json', '--diff', '--file', source]
    if regex:
        cmd += ['--re', regex]
    out = subprocess.run(cmd, cwd=ROOT / 'rust', check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--jobs', type=int, default=4, help='parallel workers (default 4)')
    parser.add_argument('--cargo-jobs', type=int, default=2, help='cargo build jobs per worker')
    parser.add_argument('--file', default='src/broker.rs', help='source file under rust/ to mutate')
    parser.add_argument('--re', default=None, help='only mutants whose name matches this regex')
    parser.add_argument('--output', type=Path, default=None, help='JSON results path')
    parser.add_argument('--differential-file', type=Path, default=None,
                        help='use this test_differential.py instead, e.g. from an unmerged PR')
    args = parser.parse_args()

    mutants = list_mutants(args.file, args.re)
    print(f'{len(mutants)} mutants in {args.file}', flush=True)

    with tempfile.TemporaryDirectory(prefix='cargo-mutants-') as tmp:
        # Baseline in one worker: the unmutated tree must build and pass both steps
        base = Worker(Path(tmp) / "baseline", args.file, args.cargo_jobs * args.jobs, args.differential_file)
        code, output, build_seconds = base.build()
        if code:
            sys.exit(f'Baseline build failed:\n{output}')
        timings, baseline_skips = {}, {}
        for name, cmd in (('differential', DIFFERENTIAL), ('native', NATIVE)):
            code, output, seconds = base.test(cmd)
            if code:
                sys.exit(f'Baseline {name} tests failed:\n{output}')
            timings[name], baseline_skips[name] = seconds, skipped(output)
        print(f'Baseline: build {build_seconds:.1f} s, differential {timings["differential"]:.1f} s, '
              f'native {timings["native"]:.1f} s', flush=True)
        limits = {name: max(30., 5 * seconds) for name, seconds in timings.items()}
        build_limit = max(120., 5 * build_seconds)

        workers = local()
        roots = iter(Path(tmp) / f'worker-{i}' for i in range(10 ** 6))

        def check(mutant):
            if not hasattr(workers, 'worker'):
                workers.worker = Worker(next(roots), args.file, args.cargo_jobs, args.differential_file)
                workers.worker.build()  # Warm the worker's target directory
            worker = workers.worker
            worker.apply(mutant['diff'])
            try:
                code, output, _ = worker.build(build_limit)
                if code is None:
                    return 'timeout', 'build'
                if code:
                    return 'unviable', ''
                for name, cmd in (('differential', DIFFERENTIAL), ('native', NATIVE)):
                    code, output, _ = worker.test(cmd, limits[name])
                    if code is None:
                        return 'timeout', name
                    if code or skipped(output) > baseline_skips[name]:
                        return f'caught_{name}', ''
                return 'missed', ''
            finally:
                worker.restore()

        start = time.perf_counter()
        results = []
        with ThreadPoolExecutor(args.jobs) as pool:
            for i, (mutant, (outcome, detail)) in enumerate(
                    zip(mutants, pool.map(check, mutants)), 1):
                results.append(dict(name=mutant['name'], function=(mutant.get('function') or {}).get(
                    'function_name'), genre=mutant['genre'], outcome=outcome, detail=detail,
                    # Keep the diffs worth reading; `cargo mutants --list --diff` recreates the rest
                    diff=None if outcome.startswith('caught') else mutant['diff']))
                print(f'[{i}/{len(mutants)}] {outcome:20} {mutant["name"]}', flush=True)
        elapsed = time.perf_counter() - start

    counts = Counter(r['outcome'] for r in results)
    commit = git('rev-parse', 'HEAD')
    summary = dict(
        commit=commit, dirty=bool(git('status', '--porcelain', '--untracked-files=no')),
        date=datetime.now(timezone.utc).isoformat(timespec='seconds'),
        file=args.file, regex=args.re, jobs=args.jobs,
        differential_file=str(args.differential_file) if args.differential_file else None,
        cargo_mutants=subprocess.run(['cargo', 'mutants', '--version'], capture_output=True,
                                     text=True).stdout.strip(),
        rustc=subprocess.run(['rustc', '-V'], capture_output=True, text=True).stdout.strip(),
        python=platform.python_version(), platform=platform.platform(),
        differential_command=' '.join(DIFFERENTIAL[1:]), native_command=' '.join(NATIVE[1:]),
        baseline_seconds=dict(build=build_seconds, **timings), baseline_skips=baseline_skips,
        elapsed_seconds=elapsed,
        counts=dict(counts), results=results,
    )
    output = args.output or RESULTS / f'cargo-mutants-{commit[:7]}.json'
    output.write_text(json.dumps(summary, indent=1) + '\n')

    caught = counts['caught_differential'] + counts['caught_native']
    viable = len(results) - counts['unviable']
    print(f'\n{dict(counts)}')
    print(f'Caught {caught} / {viable} viable mutants ({caught / max(viable, 1):.1%}); '
          f'differential alone {counts["caught_differential"] / max(viable, 1):.1%}')
    print(f'Elapsed {elapsed / 60:.1f} min. Results in {output}')


if __name__ == '__main__':
    main()
