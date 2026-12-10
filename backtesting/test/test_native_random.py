"""Seeded random strategy programs compared across the Python and Rust engines.

Each case number seeds its own generator, which picks a GOOG window, the
broker settings and the strategy's actions. A reported case therefore replays
on its own::

    python -m backtesting.test.test_native_random --case 1234

The unit test runs ``NATIVE_RANDOM_CASES`` cases (default 200). For a larger
batch, run for example ``python -m backtesting.test.test_native_random
--cases 3000``.
"""
import argparse
import math
import os
import sys
import unittest
import warnings
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal, assert_series_equal

from backtesting import Backtest, Strategy
from backtesting.test import GOOG

RTOL, ATOL = 1e-10, 1e-8
CASES = int(os.environ.get('NATIVE_RANDOM_CASES', 200))


class RandomProgram(Strategy):
    """Submit, close, cancel and modify orders at random; log what it sees."""
    seed = 0

    def init(self):
        self.rng = np.random.default_rng(self.seed)
        self.log = []

    def next(self):
        broker = self._broker
        self.log.append((
            # Python's private margin_available can be the int 0; Rust's is 0.0.
            len(self.data), self.equity, broker._cash, float(broker.margin_available),
            self.position.size,
            [(t.size, t.entry_price, t.entry_bar, t.sl, t.tp) for t in self.trades],
            # After an int FIFO fill reduces a trade, Python's SL/TP orders get
            # the trade's int size; Rust returns a float. Reported in #91; only
            # the value is compared until that is fixed.
            [(float(o.size), o.limit, o.stop, o.sl, o.tp, o.is_contingent) for o in self.orders],
        ))
        for _ in range(self.rng.integers(0, 3)):
            try:
                self.act()
            except ValueError as e:  # Invalid SL/TP for the reference price
                self.log.append(('ValueError', str(e)))

    def act(self):
        r = self.rng
        price = self.data.Close[-1]
        action = r.integers(0, 9)
        if action <= 3:
            long = r.random() < .5
            size = (float(r.choice([.05, .1, .25, .5, .9, .9999])) if r.random() < .4
                    else int(r.integers(1, 40)))
            kwargs = {}
            if action in (1, 2):
                key = 'limit' if action == 1 else 'stop'
                offset = float(r.uniform(.002, .03))
                below = long == (key == 'limit')
                kwargs[key] = price * (1 - offset if below else 1 + offset)
            if r.random() < .5:
                ref = kwargs.get('limit') or kwargs.get('stop') or price
                sl_offset, tp_offset = r.uniform(.005, .05, 2)
                if r.random() < .7:
                    kwargs['sl'] = ref * (1 - sl_offset if long else 1 + sl_offset)
                if r.random() < .7:
                    kwargs['tp'] = ref * (1 + tp_offset if long else 1 - tp_offset)
            (self.buy if long else self.sell)(size=size, **kwargs)
        elif action == 4 and self.trades:
            trade = self.trades[r.integers(len(self.trades))]
            trade.close(float(r.choice([.1, .25, .5, .75, 1.])))
        elif action == 5 and self.position:
            self.position.close(float(r.choice([.3, .5, 1.])))
        elif action == 6 and self.orders:
            self.orders[r.integers(len(self.orders))].cancel()
        elif action == 7 and self.trades:
            trade = self.trades[r.integers(len(self.trades))]
            trade.sl = price * (.97 if trade.is_long else 1.03)
        elif action == 8 and self.trades:
            trade = self.trades[r.integers(len(self.trades))]
            trade.tp = price * (1.04 if trade.is_long else .96)


@dataclass
class Case:
    number: int
    start: int
    bars: int
    options: dict
    seed: int

    @classmethod
    def draw(cls, number):
        r = np.random.default_rng(number)
        bars = int(r.integers(30, 250))
        commission = (float(r.choice([0, .001, .01])) if r.random() < .6 else
                      (float(r.choice([0, 1, 5])), float(r.choice([0, .002]))))
        options = dict(
            cash=float(r.choice([300, 1000, 10_000, 100_000])),
            commission=commission,
            spread=float(r.choice([0, .0005, .01])),
            margin=float(r.choice([1, 1, .5, .1, .02])),
            hedging=bool(r.random() < .3),
            exclusive_orders=bool(r.random() < .3),
            trade_on_close=bool(r.random() < .4),
            finalize_trades=bool(r.random() < .5),
        )
        return cls(number, int(r.integers(0, len(GOOG) - bars)), bars, options,
                   int(r.integers(1 << 31)))

    def run(self, engine):
        data = GOOG.iloc[self.start:self.start + self.bars]
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            try:
                stats = Backtest(data, RandomProgram, engine=engine,
                                 **self.options).run(seed=self.seed)
            except Exception as e:  # Compared as an outcome, not a test error
                return Outcome(error=(type(e).__name__, str(e)))
        return Outcome(stats=stats, warnings=[
            str(w.message) for w in caught if issubclass(w.category, UserWarning)])


@dataclass
class Outcome:
    stats: Optional[pd.Series] = None
    error: Optional[tuple] = None
    warnings: list = field(default_factory=list)


def kind(value):
    # The Python engine returns NumPy scalars where the Rust bridge returns
    # Python floats (e.g. Strategy.equity); both are floats. An int that
    # became a float (e.g. a trade size after a partial close) must still match.
    for name, types in (('bool', (bool, np.bool_)), ('int', (int, np.integer)),
                        ('float', (float, np.floating))):
        if isinstance(value, types):
            return name
    return type(value)


def assert_close(expected, actual, path='log'):
    """Discrete values must be equal; floats are compared with a tolerance."""
    if isinstance(expected, (list, tuple)):
        assert type(actual) is type(expected) and len(actual) == len(expected), \
            f'{path}: {expected!r} != {actual!r}'
        for i, (e, a) in enumerate(zip(expected, actual)):
            assert_close(e, a, f'{path}[{i}]')
    elif kind(expected) != kind(actual):
        raise AssertionError(f'{path}: {expected!r} != {actual!r} (type)')
    elif kind(expected) == 'float':
        assert (math.isnan(expected) and math.isnan(actual)) or math.isclose(
            expected, actual, rel_tol=RTOL, abs_tol=ATOL), f'{path}: {expected!r} != {actual!r}'
    else:
        assert expected == actual, f'{path}: {expected!r} != {actual!r}'


def compare(case):
    """Raise AssertionError if the engines differ on ``case``; return the oracle."""
    expected, actual = case.run('python'), case.run('rust')
    assert actual.error == expected.error, f'error: {expected.error} != {actual.error}'
    assert actual.warnings == expected.warnings, 'UserWarning messages differ'
    if expected.error:
        return expected
    e, a = expected.stats, actual.stats
    assert_close(e['_strategy'].log, a['_strategy'].log)
    assert_frame_equal(a['_trades'], e['_trades'], rtol=RTOL, atol=ATOL)
    assert_frame_equal(a['_equity_curve'], e['_equity_curve'], rtol=RTOL, atol=ATOL)
    scalars = [k for k in e.index if not k.startswith('_')]
    assert_series_equal(a[scalars], e[scalars], rtol=RTOL, atol=ATOL)
    return expected


def features(outcome):
    """Which risky paths a case exercised, so the batch cannot become vacuous."""
    stats = outcome.stats
    if stats is None:
        return set()
    found = set()
    if stats['Equity Final [$]'] == 0:
        found.add('bankruptcy')
    if any('insufficient margin' in w for w in outcome.warnings):
        found.add('margin warning')
    trades = stats['_trades']
    if trades.duplicated(['EntryBar', 'EntryPrice']).any():
        found.add('partial close')
    if (trades.Size < 0).any():
        found.add('short')
    return found


class TestNativeRandomPrograms(unittest.TestCase):
    def test_random_programs_match_python(self):
        seen = set()
        for number in range(CASES):
            case = Case.draw(number)
            with self.subTest(case=number, options=case.options):
                seen |= features(compare(case))
        if CASES >= 200:
            self.assertEqual(seen, {'bankruptcy', 'margin warning', 'partial close', 'short'})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--cases', type=int, default=CASES)
    parser.add_argument('--start', type=int, default=0)
    parser.add_argument('--case', type=int, help='replay one case and show the difference')
    args = parser.parse_args(argv)
    if args.case is not None:
        numbers = [args.case]
    else:
        numbers = list(range(args.start, args.start + args.cases))
    failed: list = []
    counts: dict = {}
    for number in numbers:
        case = Case.draw(number)
        try:
            for name in features(compare(case)):
                counts[name] = counts.get(name, 0) + 1
        except AssertionError as e:
            failed.append(number)
            print(f'case {number}: {case}\n    {e}', file=sys.stderr)
    print(f'{len(numbers)} cases, {len(failed)} mismatches; cases exercising each path: {counts}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
