#!/usr/bin/env python
"""
Reproducible performance baseline for the backtesting engine.

Every measurement runs in a fresh subprocess, on seeded synthetic OHLCV data,
so that runs are independent and comparable across engine implementations.

Each workload/size pair gets `--repeat` uninstrumented runs, which provide the
total time and memory, plus one instrumented run, which provides the
breakdown. The breakdown is kept apart so its overhead doesn't affect totals.

Breakdown columns:

* strategy: time in `Strategy.next()` excluding order creation. This code stays
  in Python, so with a native engine it also bears the cross-language call cost.
* engine: time in the bar loop and broker, excluding the measured strategy and stats time.
* stats: `compute_stats()`, which stays in Python.

Usage:

    python -m benchmarks.run_baseline
    python -m benchmarks.run_baseline --bars 10000 --repeat 1 --workloads noop sma_cross
    python -m benchmarks.run_baseline --engine rust --bars 10000 --repeat 1 --workloads noop

Run from the repository root, so that this checkout is what gets measured.
"""
from __future__ import annotations

import argparse
import functools
import gc
import json
import os
import platform
import statistics
import subprocess
import sys
import time
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import bokeh
import numpy as np
import pandas as pd

import backtesting
import backtesting.backtesting as backtesting_module
from backtesting import Backtest, Strategy
from backtesting.lib import crossover
from backtesting.test import SMA

DEFAULT_BARS = (10_000, 100_000, 1_000_000)
DEFAULT_REPEAT = 5
DEFAULT_SEED = 20261109
REPO_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = REPO_ROOT / 'benchmarks' / 'results'
INITIAL_CASH = 10_000_000


def make_ohlcv(bars: int, seed: int) -> pd.DataFrame:
    """Random-walk OHLCV. A smaller `bars` yields a prefix of a larger one."""
    noise = np.random.default_rng(seed).standard_normal((bars, 4))
    close = 100 * np.exp(np.cumsum(noise[:, 0] * .001))
    open_ = np.concatenate(([100.], close[:-1])) * (1 + noise[:, 1] * .0001)
    high = np.maximum(open_, close) * (1 + np.abs(noise[:, 2]) * .0005)
    low = np.minimum(open_, close) * (1 - np.abs(noise[:, 3]) * .0005)
    assert np.all((low <= open_) & (low <= close) & (open_ <= high) & (close <= high) & (low > 0))
    volume = (1_000 + np.abs(noise[:, 0]) * 500).round()
    index = pd.date_range('2000-01-03', periods=bars, freq='min')
    return pd.DataFrame({'Open': open_, 'High': high, 'Low': low, 'Close': close, 'Volume': volume}, index=index)


class NoOp(Strategy):
    """Does nothing: measures the bare cost of the bar loop."""
    def init(self):
        pass

    def next(self):
        pass


class SmaCrossover(Strategy):
    """Infrequent market orders: the typical simple strategy."""
    def init(self):
        close = self.data.Close
        self.fast = self.I(SMA, close, 10)
        self.slow = self.I(SMA, close, 20)

    def next(self):
        if crossover(self.fast, self.slow):
            self.buy()
        elif crossover(self.slow, self.fast):
            self.sell()


class BracketOrders(Strategy):
    """Stresses order processing: many live limit, stop, SL and TP orders and open trades."""
    every = 5

    def init(self):
        pass

    def next(self):
        if len(self.data) % self.every:
            return
        for order in list(self.orders):
            if not order.is_contingent:
                order.cancel()
        price = self.data.Close[-1]
        self.buy(size=1, limit=price * .999, sl=price * .98, tp=price * 1.02)
        self.sell(size=1, stop=price * .999, sl=price * 1.02, tp=price * .98)


WORKLOADS: dict[str, tuple[Any, dict]] = {
    'noop': (NoOp, {}),
    # A realistic commission would bankrupt this all-in strategy, after which it stops trading
    'sma_cross': (SmaCrossover, {'commission': 1e-6, 'exclusive_orders': True}),
    'bracket_orders': (BracketOrders, {'commission': .001, 'spread': .0002, 'hedging': True}),
}


def peak_rss_bytes() -> int | None:
    try:
        import resource
    except ImportError:  # Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == 'darwin' else peak * 1024


def live_rss_bytes() -> int | None:
    """Return the current resident memory usage in bytes."""
    if sys.platform.startswith('linux'):
        try:
            with open('/proc/self/status', encoding='utf-8') as f:
                for line in f:
                    if line.startswith('VmRSS:'):
                        return int(line.split()[1]) * 1024
        except OSError:
            return None
        return None

    if sys.platform == 'darwin':
        try:
            result = subprocess.run(
                ['ps', '-o', 'rss=', '-p', str(os.getpid())],
                capture_output=True,
                text=True,
                check=True,
            )
            return int(result.stdout.strip()) * 1024
        except (OSError, ValueError, subprocess.CalledProcessError):
            return None

    return None


def instrument(strategy_class: Any) -> dict[str, float]:
    """Patch the engine's phase boundaries. Workers are single-use, so this is never undone."""
    seconds = dict.fromkeys(('init', 'strategy_next', 'orders', 'stats'), 0.)
    inside_strategy = [False]

    def timed(function, key):
        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            start = time.perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                seconds[key] += time.perf_counter() - start
        return wrapper

    original_next = strategy_class.next

    def strategy_next(self):
        inside_strategy[0] = True
        start = time.perf_counter()
        try:
            return original_next(self)
        finally:
            seconds['strategy_next'] += time.perf_counter() - start
            inside_strategy[0] = False

    original_new_order = backtesting_module._Broker.new_order
    timed_new_order = timed(original_new_order, 'orders')

    def new_order(*args, **kwargs):
        # SL/TP orders created within the broker's own processing are already engine time
        return (timed_new_order if inside_strategy[0] else original_new_order)(*args, **kwargs)

    strategy_class.init = timed(strategy_class.init, 'init')
    strategy_class.next = strategy_next
    backtesting_module._Broker.new_order = new_order  # type: ignore[method-assign]
    backtesting_module.compute_stats = timed(backtesting_module.compute_stats, 'stats')
    return seconds


def measure(workload: str, bars: int, seed: int, instrumented: bool, engine: str = 'python') -> dict:
    warnings.simplefilter('ignore')
    strategy_class, options = WORKLOADS[workload]
    seconds = instrument(strategy_class) if instrumented else None
    data = make_ohlcv(bars, seed)

    gc.collect()
    rss_before = live_rss_bytes()
    start = time.perf_counter()
    backtest = Backtest(data, strategy_class, cash=INITIAL_CASH, finalize_trades=True,
                        engine=engine, **options)
    constructed = time.perf_counter()
    stats = backtest.run()
    end = time.perf_counter()
    rss_after = peak_rss_bytes()

    result: dict[str, Any] = {
        'total_s': end - start,
        'trades': int(stats['# Trades']),
        'equity_final': float(stats['Equity Final [$]']),
        'peak_rss_increase_mb': (None if rss_after is None or rss_before is None
                                 else (rss_after - rss_before) / 2**20),
    }
    if seconds is not None:
        run_s = end - constructed
        strategy_s = seconds['strategy_next'] - seconds['orders']
        result['breakdown'] = {
            'init_s': seconds['init'],
            'strategy_s': strategy_s,
            'stats_s': seconds['stats'],
            'engine_s': run_s - seconds['init'] - strategy_s - seconds['stats'],
        }
    return result


def spawn_worker(workload: str, bars: int, seed: int, instrumented: bool, engine: str = 'python') -> dict:
    env = {**os.environ, 'TQDM_DISABLE': '1', 'PYTHONHASHSEED': '0'}
    command = [sys.executable, '-m', 'benchmarks.run_baseline',
               '--worker', workload, str(bars), str(seed), str(int(instrumented)), engine]
    process = subprocess.run(command, cwd=REPO_ROOT, env=env, capture_output=True, text=True)
    if process.returncode:
        sys.exit(f'Worker failed for {workload} with {bars} bars:\n{process.stderr}')
    return json.loads(process.stdout.splitlines()[-1])


def git(*args: str) -> str:
    return subprocess.run(['git', *args], cwd=Path(__file__).parent, capture_output=True, text=True).stdout.strip()


def environment(engine: str = 'python') -> dict:
    return {
        'timestamp': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'git_describe': git('describe', '--tags', '--always'),
        'git_commit': git('rev-parse', 'HEAD'),
        'git_dirty': bool(git('status', '--porcelain', '--untracked-files=no')),
        'engine': engine,
        'python': platform.python_version(),
        'platform': platform.platform(),
        'machine': platform.machine(),
        'cpu_count': os.cpu_count(),
        'backtesting': backtesting.__version__,
        'numpy': np.__version__,
        'pandas': pd.__version__,
        'bokeh': bokeh.__version__,
    }


def summarize(values: list[float]) -> dict:
    return {
        'median': statistics.median(values),
        'min': min(values),
        'max': max(values),
        'stdev': statistics.stdev(values) if len(values) > 1 else 0.,
        'runs': values,
    }


def benchmark(workload: str, bars: int, seed: int, repeat: int, engine: str = 'python') -> dict:
    runs = [spawn_worker(workload, bars, seed, instrumented=False, engine=engine) for _ in range(repeat)]
    instrumented = spawn_worker(workload, bars, seed, instrumented=True, engine=engine)
    outcomes = {(run['trades'], run['equity_final']) for run in (*runs, instrumented)}
    if len(outcomes) > 1:
        sys.exit(f'{workload} with {bars} bars is not deterministic: {outcomes}')
    memory = [run['peak_rss_increase_mb'] for run in runs]
    return {
        'workload': workload,
        'bars': bars,
        'trades': instrumented['trades'],
        'equity_final': instrumented['equity_final'],
        'total_s': summarize([run['total_s'] for run in runs]),
        'peak_rss_increase_mb': None if None in memory else summarize(memory),
        'breakdown': instrumented['breakdown'],
    }


def markdown_table(results: list[dict]) -> str:
    lines = [
        '| workload | bars | trades | total median (s) | stdev (s) | us/bar | engine (s) | strategy (s) | stats (s) '
        '| peak RSS increase (MB) |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|',
    ]
    for result in results:
        total, breakdown, memory = result['total_s'], result['breakdown'], result['peak_rss_increase_mb']
        lines.append(
            f"| {result['workload']} | {result['bars']:,} | {result['trades']:,} | {total['median']:.3f} "
            f"| {total['stdev']:.3f} | {total['median'] / result['bars'] * 1e6:.1f} | {breakdown['engine_s']:.3f} "
            f"| {breakdown['strategy_s']:.3f} | {breakdown['stats_s']:.3f} "
            f"| {'n/a' if memory is None else format(memory['median'], '.1f')} |")
    return '\n'.join(lines)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == '--worker':
        workload, bars, seed, instrumented = sys.argv[2:6]
        engine = sys.argv[6] if len(sys.argv) > 6 else 'python'
        print(json.dumps(measure(workload, int(bars), int(seed), instrumented == '1', engine)))
        return

    parser = argparse.ArgumentParser(description='Measure the performance baseline of the backtesting engine.')
    parser.add_argument('--bars', type=int, nargs='+', default=list(DEFAULT_BARS))
    parser.add_argument('--engine', choices=('python', 'rust'), default='python')
    parser.add_argument('--workloads', nargs='+', choices=list(WORKLOADS),
                        help='defaults to all workloads for Python and noop for Rust')
    parser.add_argument('--repeat', type=int, default=DEFAULT_REPEAT, help='uninstrumented runs per measurement')
    parser.add_argument('--seed', type=int, default=DEFAULT_SEED)
    parser.add_argument('--output', type=Path, help='result JSON; defaults to a new file in benchmarks/results/')
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error('--repeat must be at least 1')

    workloads = args.workloads or (['noop'] if args.engine == 'rust' else list(WORKLOADS))
    env = environment(args.engine)
    results = []
    for workload in workloads:
        for bars in args.bars:
            print(f'Measuring {workload} with {bars:,} bars ...', file=sys.stderr, flush=True)
            results.append(benchmark(workload, bars, args.seed, args.repeat, engine=args.engine))

    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    output = args.output or RESULTS_DIR / f"{env['engine']}-{env['git_describe']}-{stamp}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {'environment': env, 'seed': args.seed, 'repeat': args.repeat, 'results': results}
    output.write_text(json.dumps(report, indent=2) + '\n')

    print(markdown_table(results))
    print(f'\nResults written to {output}')
    if env['git_dirty']:
        print('WARNING: working tree was dirty; do not use these numbers as a baseline.', file=sys.stderr)


if __name__ == '__main__':
    main()
