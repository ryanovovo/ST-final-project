#!/usr/bin/env python
"""
Issue #50: measure the Python/Rust broker and the cost of crossing the boundary.

Every engine and repeat runs in a fresh subprocess, like `run_baseline.py`.
Four probes:

* broker: time in `broker.next()` per bar, with one open trade and one pending order.
* property: one attribute read on a proxy that already exists.
* orders: the calls `BracketOrders.next()` makes, with a fixed number of
  contingent orders waiting in the queue.
* workload: the real `bracket_orders` workload of `run_baseline.py`, with
  `BracketOrders.next()` split into the same calls.

The last two also run as `rust_kept_proxies`: the Rust engine with its weak proxy
caches replaced by plain dicts, so that no proxy is ever rebuilt. This is an
experiment to measure what rebuilding costs, not an engine option.

Usage, from the repository root, with a release build of the extension:

    python -m benchmarks.profile_boundary

Commit the script first: the result records whether tracked files were dirty.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import time
from typing import Any
import warnings
from unittest.mock import patch

import numpy as np
import pandas as pd

from backtesting import Backtest, Strategy
from backtesting.backtesting import _Broker, _RustBroker
from benchmarks.run_baseline import (DEFAULT_SEED, INITIAL_CASH, WORKLOADS, BracketOrders,
                                     environment, make_ohlcv)


ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "benchmarks/results"
ENGINES = ("python", "rust")
VARIANTS = (*ENGINES, "rust_kept_proxies")
PHASES = ("list_orders", "is_contingent", "cancel", "release", "submit")


class BrokerWorkload(Strategy):
    """Keep one active trade and one pending order for repeatable API probes."""

    def init(self):
        self.market = self.buy(size=7)
        self.pending = self.buy(size=3, limit=1.0)

    def next(self):
        if self.trades and not hasattr(self, "active"):
            self.active = self.trades[0]


def data(bars: int) -> pd.DataFrame:
    x = np.arange(bars, dtype=float)
    close = 100 + np.sin(x / 17) + x / max(bars, 1)
    open_ = close + np.cos(x / 11) * 0.1
    return pd.DataFrame(
        {"Open": open_, "High": np.maximum(open_, close) + 1,
         "Low": np.minimum(open_, close) - 1, "Close": close},
        index=pd.date_range("2026-01-01", periods=bars, freq="min"),
    )


def summarize(values):
    values = list(values)
    median = statistics.median(values)
    stdev = statistics.stdev(values) if len(values) > 1 else 0.0
    return {"median": median, "min": min(values), "max": max(values),
            "stdev": stdev, "cv": stdev / median if median else 0.0, "runs": values}


def fingerprint(stats) -> str:
    digest = hashlib.sha256()
    for frame in (stats["_equity_curve"], stats["_trades"]):
        digest.update(pd.util.hash_pandas_object(frame, index=True).values.tobytes())
        digest.update(repr(list(frame.columns)).encode())
    return digest.hexdigest()


def broker_state(strategy):
    """Return stable public state omitted from stats['_trades'] while a trade is open."""
    if len(strategy.orders) != 1 or len(strategy.trades) != 1:
        raise AssertionError("expected one pending order and one active trade")
    order, trade, position = strategy.orders[0], strategy.trades[0], strategy.position
    state = {
        "pending_orders": [{
            "size": order.size, "limit": order.limit, "stop": order.stop,
            "sl": order.sl, "tp": order.tp, "is_contingent": order.is_contingent,
        }],
        "active_trades": [{
            "size": trade.size, "entry_price": trade.entry_price,
            "entry_bar": trade.entry_bar, "exit_price": trade.exit_price,
            "exit_bar": trade.exit_bar,
        }],
        "position": {
            "size": position.size, "is_long": position.is_long,
            "is_short": position.is_short,
        },
    }
    expected = {"order_size": 3, "trade_size": 7, "position_size": 7}
    actual = {"order_size": order.size, "trade_size": trade.size,
              "position_size": position.size}
    if actual != expected:
        raise AssertionError(f"unexpected broker state: {actual!r}")
    encoded = json.dumps(state, sort_keys=True, separators=(",", ":")).encode()
    return state, hashlib.sha256(encoded).hexdigest()


def run_broker_probe(engine: str, bars: int):
    """Time only Broker.next, excluding Backtest construction and final statistics."""
    cls = _Broker if engine == "python" else _RustBroker
    original = cls.next
    elapsed_ns = 0
    calls = 0

    def timed_next(self):
        nonlocal elapsed_ns, calls
        start = time.perf_counter_ns()
        try:
            return original(self)
        finally:
            elapsed_ns += time.perf_counter_ns() - start
            calls += 1

    gc.collect()
    gc.disable()
    try:
        with patch.object(cls, "next", timed_next), warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            stats = Backtest(data(bars), BrokerWorkload, engine=engine,
                             cash=1_000_000, finalize_trades=False).run()
    finally:
        gc.enable()
    state, state_fingerprint = broker_state(stats["_strategy"])
    return {"total_ns": elapsed_ns, "calls": calls, "ns_per_bar": elapsed_ns / calls,
            "output_fingerprint": fingerprint(stats), "state": state,
            "state_fingerprint": state_fingerprint,
            "closed_trades": int(stats["# Trades"]),
            "active_trades": len(stats["_strategy"].trades),
            "pending_orders": len(stats["_strategy"].orders),
            "equity_final": float(stats["Equity Final [$]"])}


def make_state(engine: str):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        stats = Backtest(data(32), BrokerWorkload, engine=engine,
                         cash=1_000_000, finalize_trades=False).run()
    strategy = stats["_strategy"]
    state, state_fingerprint = broker_state(strategy)
    return strategy, {"output": fingerprint(stats), "state": state,
                      "state_fingerprint": state_fingerprint}


def time_call(call, loops: int) -> float:
    for _ in range(1_000):
        call()
    gc.collect()
    gc.disable()
    try:
        start = time.perf_counter_ns()
        for _ in range(loops):
            call()
        return (time.perf_counter_ns() - start) / loops
    finally:
        gc.enable()


def property_probes(engine: str, loops: int):
    strategy, state_hash = make_state(engine)
    order, trade, position = strategy.pending, strategy.active, strategy.position
    calls = {"Order.size": lambda: order.size, "Trade.size": lambda: trade.size,
             "Position.size": lambda: position.size}
    if engine == "rust":
        core = strategy._broker._core
        calls.update({
            "_core.order": lambda: core.order(order._id),
            "_core.order_size_is_float": lambda: core.order_size_is_float(order._id),
            "_core.trade_source": lambda: core.trade_source(trade._id),
            "_core.trade_size_is_float": lambda: core.trade_size_is_float(trade._id),
            "_core.position_size": lambda: core.position_size(),
        })
    return {"state": state_hash, "ns": {name: time_call(call, loops)
                                        for name, call in calls.items()}}


def keep_proxies():
    """Make new Rust brokers cache proxies strongly. Workers are single-use, so never undone."""
    original = _RustBroker.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self._order_proxies = {}
        self._trade_proxies = {}

    _RustBroker.__init__ = init


def timed_bracket_step(strategy, submit, seconds):
    """`BracketOrders.next()`, with a timer around each kind of call."""
    clock = time.perf_counter
    start = clock()
    orders = list(strategy.orders)
    listed = clock()
    entries = [order for order in orders if not order.is_contingent]
    checked = clock()
    for order in entries:
        order.cancel()
    canceled = clock()
    contingent = len(orders) - len(entries)
    order = None
    del orders, entries  # frees the proxies that nothing else refers to
    released = clock()
    submit()
    submitted = clock()
    for phase, elapsed in zip(PHASES, (listed - start, checked - listed,
                                       canceled - checked, released - canceled,
                                       submitted - released)):
        seconds[phase] += elapsed
    return contingent


def orders_probe(engine: str, contingent: int, calls: int):
    """Time the calls of `BracketOrders.next()` with `contingent` SL/TP orders waiting."""
    seconds = dict.fromkeys(PHASES, 0.)
    seen = set()

    class Queue(Strategy):
        def init(self):
            # Each filled trade leaves one SL and one TP order in the queue
            for _ in range(contingent // 2):
                self.buy(size=1, sl=1., tp=10_000.)

        def submit(self):
            # Never filled, so the queue has the same length at every call
            self.buy(size=1, limit=2., sl=1., tp=10_000.)
            self.sell(size=1, stop=2., sl=10_000., tp=1.)

        def next(self):
            if len(self.data) == 3:
                self.submit()
            elif len(self.data) > 3:
                seen.add(timed_bracket_step(self, self.submit, seconds))

    stats = Backtest(data(calls + 3), Queue, engine=engine, cash=INITIAL_CASH,
                     hedging=True, finalize_trades=False).run()
    if seen != {contingent} or len(stats["_strategy"].trades) != contingent // 2:
        raise AssertionError(f"expected {contingent} contingent orders at every call, saw {seen}")
    return {"us_per_call": {phase: value / calls * 1e6 for phase, value in seconds.items()}}


def workload_probe(engine: str, bars: int):
    """Run the `bracket_orders` workload with `next()` split into its calls."""
    seconds = dict.fromkeys(PHASES, 0.)
    contingent = []

    class TimedBracketOrders(BracketOrders):
        def next(self):
            if len(self.data) % self.every:
                return

            def submit():
                price = self.data.Close[-1]
                self.buy(size=1, limit=price * .999, sl=price * .98, tp=price * 1.02)
                self.sell(size=1, stop=price * .999, sl=price * 1.02, tp=price * .98)

            contingent.append(timed_bracket_step(self, submit, seconds))

    backtest = Backtest(make_ohlcv(bars, DEFAULT_SEED), TimedBracketOrders, engine=engine,
                        cash=INITIAL_CASH, finalize_trades=True, **WORKLOADS["bracket_orders"][1])
    start = time.perf_counter()
    stats = backtest.run()
    return {"run_s": time.perf_counter() - start, "phases_s": seconds,
            "calls": len(contingent), "mean_contingent_orders": statistics.mean(contingent),
            "max_contingent_orders": max(contingent), "trades": int(stats["# Trades"]),
            "equity_final": float(stats["Equity Final [$]"])}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def native_evidence():
    """Identify the loaded extension, and check it against cargo's release artifact."""
    import backtesting._native as native
    module = Path(native.__file__).resolve()
    digest = sha256(module)
    artifacts = [path for path in (ROOT / "rust/target/release/lib_native.so",
                                   ROOT / "rust/target/maturin/lib_native.so") if path.exists()]
    return {"path": str(module.relative_to(ROOT) if module.is_relative_to(ROOT) else module.name),
            "sha256": digest,
            "matches_release_artifact": (digest in map(sha256, artifacts)) if artifacts else None}


def cpu_model() -> str:
    try:
        lines = Path("/proc/cpuinfo").read_text().splitlines()
    except OSError:
        return platform.processor() or "unknown"
    return next((line.split(":", 1)[1].strip() for line in lines
                 if line.startswith("model name")), "unknown")


def rustc_version() -> str:
    rustc = shutil.which("rustc")
    if rustc is None:
        return "unknown"
    return subprocess.run([rustc, "--version"], capture_output=True, text=True).stdout.strip()


def load_average():
    return list(os.getloadavg()) if hasattr(os, "getloadavg") else None


def worker(probe: str, variant: str, *sizes: int):
    warnings.simplefilter("ignore")
    engine = "python" if variant == "python" else "rust"
    if variant == "rust_kept_proxies":
        keep_proxies()
    if probe == "broker":
        run_broker_probe(engine, min(sizes[0], 1_000))  # warmup
    probes: dict[str, Any] = {"broker": run_broker_probe, "property": property_probes,
                              "orders": orders_probe, "workload": workload_probe}
    return probes[probe](engine, *sizes)


def spawn(probe: str, variant: str, *sizes: int):
    print(f"Measuring {probe} {sizes} with {variant} ...", file=sys.stderr, flush=True)
    process = subprocess.run(
        [sys.executable, "-m", "benchmarks.profile_boundary", "--worker", probe, variant,
         *map(str, sizes)],
        cwd=ROOT, env={**os.environ, "TQDM_DISABLE": "1", "PYTHONHASHSEED": "0"},
        capture_output=True, text=True)
    if process.returncode:
        sys.exit(f"Worker failed for {probe} {sizes} with {variant}:\n{process.stderr}")
    return json.loads(process.stdout.splitlines()[-1])


def collect(probe: str, variants, repeat: int, *sizes: int):
    """Interleave the variants, so that a slow drift of the machine affects all of them."""
    runs: dict[str, list] = {variant: [] for variant in variants}
    for _ in range(repeat):
        for variant in variants:
            runs[variant].append(spawn(probe, variant, *sizes))
    return runs


def require_same(runs, *keys: str):
    outcomes = {json.dumps([run[key] for key in keys], sort_keys=True)
                for variant_runs in runs.values() for run in variant_runs}
    if len(outcomes) != 1:
        raise AssertionError(f"{keys} differ between engines or repeats: {outcomes}")


def measure_broker(repeat: int, bars: int):
    runs = collect("broker", ENGINES, repeat, bars)
    evidence = ("output_fingerprint", "state_fingerprint", "state", "calls", "closed_trades",
                "active_trades", "pending_orders", "equity_final")
    require_same(runs, *evidence)
    result = {engine: summarize(run["ns_per_bar"] for run in runs[engine]) for engine in ENGINES}
    return {"ns_per_bar": result,
            "rust_speedup": result["python"]["median"] / result["rust"]["median"],
            "evidence": {key: runs["python"][0][key] for key in evidence}}


def measure_property(repeat: int, loops: int):
    runs = collect("property", ENGINES, repeat, loops)
    require_same(runs, "state")
    return {"ns_per_read": {engine: {name: summarize(run["ns"][name] for run in runs[engine])
                                     for name in runs[engine][0]["ns"]} for engine in ENGINES},
            "state": runs["python"][0]["state"]}


def measure_orders(repeat: int, contingent: int, calls: int):
    runs = collect("orders", VARIANTS, repeat, contingent, calls)
    return {"contingent_orders": contingent, "calls": calls,
            "us_per_call": {variant: {
                **{phase: summarize(run["us_per_call"][phase] for run in runs[variant])
                   for phase in PHASES},
                "total": summarize(sum(run["us_per_call"].values()) for run in runs[variant]),
            } for variant in VARIANTS}}


def measure_workload(repeat: int, bars: int):
    runs = collect("workload", VARIANTS, repeat, bars)
    evidence = ("calls", "mean_contingent_orders", "max_contingent_orders", "trades",
                "equity_final")
    require_same(runs, *evidence)
    return {"bars": bars, **{key: runs["python"][0][key] for key in evidence},
            "seconds": {variant: {
                "run": summarize(run["run_s"] for run in runs[variant]),
                **{phase: summarize(run["phases_s"][phase] for run in runs[variant])
                   for phase in PHASES},
                "next_total": summarize(sum(run["phases_s"].values()) for run in runs[variant]),
            } for variant in VARIANTS}}


def default_output() -> Path:
    stamp = pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%SZ")
    return RESULTS / f"issue-50-boundary-{stamp}.json"


def main():
    if sys.argv[1:2] == ["--worker"]:
        probe, variant, *sizes = sys.argv[2:]
        print(json.dumps(worker(probe, variant, *map(int, sizes))))
        return

    parser = argparse.ArgumentParser(description="Measure the Python/Rust boundary (#50).")
    parser.add_argument("--bars", type=int, default=100_000, help="bars of the broker probe")
    parser.add_argument("--loops", type=int, default=200_000, help="reads per property")
    parser.add_argument("--repeat", type=int, default=7, help="processes per engine and probe")
    parser.add_argument("--contingent", type=int, nargs="+", default=[0, 50, 100, 200, 400],
                        help="even numbers of waiting SL/TP orders")
    parser.add_argument("--calls", type=int, default=2_000, help="timed calls of the orders probe")
    parser.add_argument("--workload-bars", type=int, nargs="+",
                        default=[10_000, 100_000, 1_000_000])
    parser.add_argument("--workload-repeat", type=int, default=3)
    parser.add_argument("--output", type=Path,
                        help="new result path; existing files are never overwritten")
    args = parser.parse_args()
    if min(args.bars, args.loops, args.repeat, args.calls, args.workload_repeat,
           *args.workload_bars) < 1:
        parser.error("sizes and repeats must be positive")
    if any(number < 0 or number % 2 for number in args.contingent):
        parser.error("--contingent must be even and not negative")
    output = args.output or default_output()
    if output.exists():
        parser.error(f"refusing to overwrite existing result: {output}")

    report = {
        "environment": {
            **environment("python+rust"), "cpu_model": cpu_model(), "rustc": rustc_version(),
            "load_average_before": load_average(),
            "benchmark_script": {"path": str(Path(__file__).resolve().relative_to(ROOT)),
                                 "sha256": sha256(Path(__file__).resolve())},
            "native": native_evidence()},
        "method": {**{key: value for key, value in vars(args).items() if key != "output"},
                   "process": "one per engine and repeat; engines interleaved",
                   "seed": DEFAULT_SEED, "timer": "time.perf_counter"},
        "broker_per_bar": measure_broker(args.repeat, args.bars),
        "property_boundary": measure_property(args.repeat, args.loops),
        "bracket_calls": [measure_orders(args.repeat, number, args.calls)
                          for number in args.contingent],
        "bracket_workload": [measure_workload(args.workload_repeat, bars)
                             for bars in args.workload_bars],
    }
    report["environment"]["load_average_after"] = load_average()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(f"Wrote {output}", file=sys.stderr)
    if report["environment"]["git_dirty"]:
        print("WARNING: tracked files were dirty; do not use these numbers as a baseline.",
              file=sys.stderr)


if __name__ == "__main__":
    main()
