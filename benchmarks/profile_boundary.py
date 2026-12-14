#!/usr/bin/env python
"""Issue #50: measure the Python/Rust broker and Python/native API boundary."""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
import warnings
from unittest.mock import patch
import zipfile

import numpy as np
import pandas as pd

from backtesting import Backtest, Strategy, __version__
from backtesting.backtesting import _Broker, _RustBroker


ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "benchmarks/results"
WHEEL = ROOT / "rust/target/wheels/backtesting-0.1.0-cp312-cp312-manylinux_2_34_x86_64.whl"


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


def property_probes(engine: str, loops: int, repeat: int):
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
            "_core.position_size": core.position_size,
        })
    return state_hash, {name: summarize(time_call(call, loops) for _ in range(repeat))
                        for name, call in calls.items()}


def native_evidence():
    import backtesting
    import backtesting._native as native
    package = Path(backtesting.__file__).resolve()
    module = Path(native.__file__).resolve()
    native_sha256 = hashlib.sha256(module.read_bytes()).hexdigest()
    with zipfile.ZipFile(WHEEL) as wheel:
        members = [name for name in wheel.namelist()
                   if name.startswith("backtesting/_native") and name.endswith(".so")]
        if len(members) != 1:
            raise RuntimeError(f"expected one native module in Wheel, found {members!r}")
        wheel_native_sha256 = hashlib.sha256(wheel.read(members[0])).hexdigest()
    if native_sha256 != wheel_native_sha256:
        raise RuntimeError(
            "loaded native module does not match Release Wheel: "
            f"{native_sha256} != {wheel_native_sha256}")
    return {"package_path": str(package), "native_path": str(module),
            "native_sha256": native_sha256,
            "wheel_path": str(WHEEL.relative_to(ROOT)),
            "wheel_sha256": hashlib.sha256(WHEEL.read_bytes()).hexdigest(),
            "wheel_native_member": members[0],
            "wheel_native_sha256": wheel_native_sha256,
            "native_matches_wheel": True,
            "version": __version__,
            "symbols": sorted(name for name in dir(native) if not name.startswith("__"))}


def default_output() -> Path:
    stamp = pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%S%fZ")
    return RESULTS / f"issue-50-boundary-{stamp}.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bars", type=int, default=100_000)
    parser.add_argument("--repeat", type=int, default=7)
    parser.add_argument("--loops", type=int, default=200_000)
    parser.add_argument("--output", type=Path,
                        help="new result path; existing files are never overwritten")
    args = parser.parse_args()
    if min(args.bars, args.repeat, args.loops) < 1:
        parser.error("bars, repeat and loops must be positive")
    output = args.output or default_output()
    if output.exists():
        parser.error(f"refusing to overwrite existing result: {output}")

    os.environ["TQDM_DISABLE"] = "1"
    for engine in ("python", "rust"):
        run_broker_probe(engine, min(args.bars, 1_000))
    script_path = Path(__file__).resolve()
    script_evidence = {
        "path": str(script_path.relative_to(ROOT)),
        "sha256": hashlib.sha256(script_path.read_bytes()).hexdigest(),
    }
    report = {
        "environment": {"timestamp_utc": pd.Timestamp.now(tz="UTC").isoformat(),
                        "python": sys.version, "platform": platform.platform(),
                        "cpu_count": os.cpu_count(),
                        "cpu_model": next((line.split(":", 1)[1].strip()
                                           for line in Path("/proc/cpuinfo").read_text().splitlines()
                                           if line.startswith("model name")), "unknown"),
                        "git_commit": subprocess.run(
                            ["git", "rev-parse", "HEAD"], check=True, capture_output=True,
                            text=True, cwd=ROOT).stdout.strip(),
                        "rustc": subprocess.run(
                            ["bash", "-lc", "rustc --version"], check=True, capture_output=True,
                            text=True).stdout.strip(),
                        "build_profile": "release (maturin build --release)",
                        "benchmark_script": script_evidence,
                        "native": native_evidence()},
        "method": {"bars": args.bars, "repeat": args.repeat,
                   "property_loops": args.loops,
                   "warmup": "one broker run per engine; 1000 reads per callable",
                   "gc": "collected before and disabled during timed regions",
                   "timer": "time.perf_counter_ns"},
        "broker_per_bar": {}, "property_boundary": {}}
    raw = {}
    for engine in ("python", "rust"):
        runs = [run_broker_probe(engine, args.bars) for _ in range(args.repeat)]
        if len({(item["output_fingerprint"], item["state_fingerprint"])
                for item in runs}) != 1:
            raise AssertionError(f"{engine}: output or active state changed between repeats")
        raw[engine] = runs
        report["broker_per_bar"][engine] = {
            "ns_per_bar": summarize(item["ns_per_bar"] for item in runs),
            "calls": runs[0]["calls"],
            "output_fingerprint": runs[0]["output_fingerprint"],
            "state_fingerprint": runs[0]["state_fingerprint"],
            "state": runs[0]["state"], "closed_trades": runs[0]["closed_trades"],
            "active_trades": runs[0]["active_trades"],
            "pending_orders": runs[0]["pending_orders"],
            "equity_final": runs[0]["equity_final"]}
    evidence = [(raw[engine][0]["output_fingerprint"],
                 raw[engine][0]["state_fingerprint"]) for engine in ("python", "rust")]
    if len(set(evidence)) != 1:
        raise AssertionError("Python/Rust broker outputs or active states differ")
    py_ns = report["broker_per_bar"]["python"]["ns_per_bar"]["median"]
    rs_ns = report["broker_per_bar"]["rust"]["ns_per_bar"]["median"]
    report["broker_per_bar"]["rust_speedup"] = py_ns / rs_ns

    state_hashes = {}
    for engine in ("python", "rust"):
        state_hashes[engine], report["property_boundary"][engine] = property_probes(
            engine, args.loops, args.repeat)
    if state_hashes["python"] != state_hashes["rust"]:
        raise AssertionError("Python/Rust property states differ")
    report["property_boundary"]["state_evidence"] = state_hashes["python"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(f"Wrote {output}", file=sys.stderr)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
