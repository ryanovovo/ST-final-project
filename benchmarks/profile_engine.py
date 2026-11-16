#!/usr/bin/env python
"""Issue #12: profile the broker-only port without changing the baseline or engine.

Run with uv run --no-sync python -m benchmarks.profile_engine --help.
Data generation/imports are outside the measured Backtest construction + run.
Exclusive times partition the profile; cumulative hotspot times must not be added.
"""
from __future__ import annotations

import argparse
import cProfile
import gc
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import CodeType
import warnings

import pandas as pd

from benchmarks.run_baseline import (
    DEFAULT_BARS, DEFAULT_SEED, INITIAL_CASH, REPO_ROOT, WORKLOADS,
    environment, summarize, make_ohlcv,
)
from backtesting import Backtest


CATEGORIES = ('broker', 'data_array', 'strategy', 'python_loop', 'python_other')
ENGINE_FILE = str(REPO_ROOT / 'backtesting' / 'backtesting.py')
UTIL_FILE = str(REPO_ROOT / 'backtesting' / '_util.py')


def category(code):
    if not isinstance(code, CodeType):
        return 'python_other'
    owner = code.co_qualname.split('.')[0]
    if code.co_filename == ENGINE_FILE:
        if owner in ('_Broker', 'Order', 'Trade', 'Position'):
            return 'broker'
        if owner == 'Strategy':
            return 'strategy'
        if code.co_qualname == 'Backtest.run':
            return 'python_loop'
    if code.co_filename == UTIL_FILE and owner in ('_Data', '_Array', '_Indicator'):
        return 'data_array'
    if code.co_filename.endswith('/benchmarks/run_baseline.py') and owner in (
            'SmaCrossover', 'BracketOrders', 'NoOp'):
        return 'strategy'
    return 'python_other'


def code_name(code):
    if not isinstance(code, CodeType):
        return str(code)
    path = Path(code.co_filename)
    try:
        path = path.relative_to(REPO_ROOT)
    except ValueError:
        pass
    return f'{path}:{code.co_firstlineno}:{code.co_qualname}'


def fingerprint(stats):
    """Check entire equity/trade outputs and public stats, not just trade count."""
    digest = hashlib.sha256()
    for frame in (stats['_equity_curve'], stats['_trades']):
        digest.update(pd.util.hash_pandas_object(frame, index=True).values.tobytes())
        digest.update(repr(list(frame.columns)).encode())
    public = stats.filter(regex='^[^_]')
    digest.update(pd.util.hash_pandas_object(public, index=True).values.tobytes())
    return digest.hexdigest()


def worker(workload, bars, seed, profile_path=None):
    warnings.simplefilter('ignore')  # Same policy as run_baseline, including SL/TP warnings.
    strategy, options = WORKLOADS[workload]
    data = make_ohlcv(bars, seed)
    gc.collect()
    profiler = cProfile.Profile() if profile_path else None
    if profiler:
        profiler.enable()
    start = time.perf_counter()
    stats = Backtest(data, strategy, cash=INITIAL_CASH, finalize_trades=True, **options).run()
    elapsed = time.perf_counter() - start
    if profiler:
        profiler.disable()
    result = {'wall_s': elapsed, 'trades': int(stats['# Trades']),
              'equity_final': float(stats['Equity Final [$]']), 'fingerprint': fingerprint(stats)}
    if profiler:
        profiler.dump_stats(profile_path)
        entries = profiler.getstats()
        total = sum(entry.inlinetime for entry in entries)
        buckets = dict.fromkeys(CATEGORIES, 0.)
        functions = []
        for entry in entries:
            group = category(entry.code)
            buckets[group] += entry.inlinetime
            functions.append({'function': code_name(entry.code), 'category': group,
                              'calls': entry.callcount, 'recursive_calls': entry.reccallcount,
                              'self_s': entry.inlinetime, 'cumulative_s': entry.totaltime})
        # Attribute ONLY exclusive time of C/builtin callees to their direct caller.
        # E.g. sum(generator) excludes the generator's separately counted Python time.
        # Python helpers (_Data, cached_property, pandas...) retain their own category.
        builtin_by_caller = dict.fromkeys(CATEGORIES, 0.)
        for entry in entries:
            group = category(entry.code)
            if group == 'python_other':
                continue
            for call in entry.calls or ():
                if not isinstance(call.code, CodeType):
                    builtin_by_caller[group] += call.inlinetime
        for group, seconds in builtin_by_caller.items():
            buckets[group] += seconds
            buckets['python_other'] -= seconds
        if min(buckets.values()) < -1e-8 or abs(sum(buckets.values()) - total) > 1e-8:
            raise AssertionError('Exclusive profile attribution does not reconcile')
        fraction = buckets['broker'] / total
        result.update({
            'profile_total_s': total,
            'exclusive_s': buckets,
            'direct_builtin_s': builtin_by_caller,
            'broker_fraction': fraction,
            'amdahl_infinite': 1 / (1 - fraction),
            'amdahl_10x': 1 / (1 - fraction + fraction / 10),
            'hotspots_self': sorted(functions, key=lambda f: f['self_s'], reverse=True)[:25],
            'hotspots_cumulative': sorted(functions, key=lambda f: f['cumulative_s'], reverse=True)[:25],
            'broker_hotspots': sorted((f for f in functions if f['category'] == 'broker'),
                                      key=lambda f: f['self_s'], reverse=True)[:15],
            'profile_path': str(Path(profile_path).relative_to(REPO_ROOT)),
        })
    return result


def spawn(workload, bars, seed, profile_path=None):
    command = [sys.executable, '-m', 'benchmarks.profile_engine', '--worker',
               workload, str(bars), str(seed)]
    if profile_path:
        command.append(str(profile_path))
    process = subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True,
                             env={**os.environ, 'TQDM_DISABLE': '1', 'PYTHONHASHSEED': '0'})
    if process.returncode:
        raise RuntimeError(process.stderr)
    return json.loads(process.stdout.splitlines()[-1])


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '--worker':
        workload, bars, seed = sys.argv[2:5]
        print(json.dumps(worker(workload, int(bars), int(seed),
                                sys.argv[5] if len(sys.argv) > 5 else None)))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bars', type=int, nargs='+', default=list(DEFAULT_BARS))
    parser.add_argument('--workloads', nargs='+', choices=['sma_cross', 'bracket_orders'],
                        default=['sma_cross', 'bracket_orders'])
    parser.add_argument('--repeat', type=int, default=3, help='fresh uninstrumented workers per case')
    parser.add_argument('--profile-repeat', type=int, default=2, help='fresh cProfile workers per case')
    parser.add_argument('--seed', type=int, default=DEFAULT_SEED)
    parser.add_argument('--output', type=Path,
                        default=Path('benchmarks/results/issue-12-profile.json'))
    args = parser.parse_args()
    if min(args.repeat, args.profile_repeat, *args.bars) < 1:
        parser.error('repeat counts and bars must be positive')
    env = environment()
    if env['git_dirty']:
        parser.error('Tracked files must be clean before measurement')
    cpuinfo = Path('/proc/cpuinfo')
    env['cpu_model'] = next((line.split(':', 1)[1].strip()
                             for line in cpuinfo.read_text().splitlines()
                             if line.startswith('model name')), 'unknown') if cpuinfo.exists() else 'unknown'
    env['loadavg_start'] = os.getloadavg() if hasattr(os, 'getloadavg') else None
    env['profiler_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    env['source_sha256'] = {str(path.relative_to(REPO_ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                            for path in [Path(ENGINE_FILE), Path(UTIL_FILE),
                                         REPO_ROOT / 'benchmarks/run_baseline.py',
                                         REPO_ROOT / 'uv.lock']}
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {'environment': env, 'seed': args.seed, 'repeat': args.repeat,
              'profile_repeat': args.profile_repeat, 'results': []}
    for workload in args.workloads:
        for bars in args.bars:
            print(f'Measuring {workload}, {bars:,} bars', file=sys.stderr, flush=True)
            runs = [spawn(workload, bars, args.seed) for _ in range(args.repeat)]
            profiles = []
            for index in range(args.profile_repeat):
                profile_path = output.with_name(f'{output.stem}-{workload}-{bars}-{index + 1}.prof')
                profiles.append(spawn(workload, bars, args.seed, profile_path))
            if len({run['fingerprint'] for run in runs + profiles}) != 1:
                raise AssertionError(f'{workload}/{bars}: profiling changed the result')
            timing = summarize([run['wall_s'] for run in runs])
            fractions = summarize([run['broker_fraction'] for run in profiles])
            result = {'workload': workload, 'bars': bars, 'trades': runs[0]['trades'],
                      'equity_final': runs[0]['equity_final'], 'fingerprint': runs[0]['fingerprint'],
                      'uninstrumented_s': timing, 'broker_fraction': fractions,
                      'amdahl_infinite': 1 / (1 - fractions['median']),
                      'amdahl_10x': 1 / (1 - fractions['median'] + fractions['median'] / 10),
                      'profile_overhead_ratio': summarize([run['wall_s'] / timing['median']
                                                           for run in profiles]),
                      'profiles': profiles}
            report['results'].append(result)
            output.write_text(json.dumps(report, indent=2) + '\n')
            print(f"  {timing['median']:.3f}s; broker {fractions['median']:.1%}; "
                  f"model ceiling {result['amdahl_infinite']:.2f}x", flush=True)
    report['environment']['loadavg_end'] = os.getloadavg() if hasattr(os, 'getloadavg') else None
    output.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
