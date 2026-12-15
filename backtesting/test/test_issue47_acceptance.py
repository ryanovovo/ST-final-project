"""Executable, disjoint acceptance inventory for #47.

Run all cases and write machine-readable classifications::

    uv run --no-sync python -m backtesting.test.test_issue47_acceptance --output /tmp/issue47.json

Each inventory row is counted once. Existing fixed-test rows retain their own
subtest count; those counts are never added to inventory rows or random cases.
"""
import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import unittest
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

from backtesting import Backtest, Strategy, UnsupportedEngineFeatureError
from backtesting.backtesting import _Broker
from backtesting.test import GOOG
from backtesting.test.test_differential import (
    assert_equivalent, compare_outcomes, run_engine,
)
from backtesting.test import test_native as native


class EngineMismatch(AssertionError):
    """The paired Python and Rust outcomes differ (as opposed to a row assertion)."""


def _engines(compare, *args, **kwargs):
    """Run a paired comparison, tagging its failures as engine mismatches."""
    try:
        return compare(*args, **kwargs)
    except AssertionError as exc:
        raise EngineMismatch(str(exc)) from exc


class ObservedProgram(Strategy):
    """Observe after broker.next, before this callback's actions, in both engines."""
    actions: dict = {}

    def init(self):
        self.observations = []

    def next(self):
        b = self._broker
        self.observations.append((
            len(self.data) - 1, float(b._cash), float(self.equity),
            float(b.margin_available), self.position.size,
            tuple((o.size, o.limit, o.stop, o.sl, o.tp, o.is_contingent, o.tag)
                  for o in self.orders),
            tuple((t.size, t.entry_bar, t.entry_price, t.sl, t.tp, t.tag)
                  for t in self.trades),
        ))
        for action, args in self.actions.get(len(self.data) - 1, ()):
            if action == 'trade_close':
                for trade in tuple(self.trades):
                    trade.close(args)
            elif action == 'position_close':
                self.position.close(args)
            elif action == 'cancel':
                for order in tuple(self.orders):
                    if not order.is_contingent:
                        order.cancel()
            else:
                (self.buy if action == 'buy' else self.sell)(**args)


@dataclass(frozen=True)
class Case:
    id: str
    batch: str
    family: str
    parameters: dict


def inventory():
    cases = []
    for side, closer, finalize, spread, fee in product(
            ('buy', 'sell'), ('trade', 'position'), (False, True),
            (0., .015), (0., .002, (2.5, 0.), (1., -.002))):
        fee_id = (0., .002, (2.5, 0.), (1., -.002)).index(fee)
        cases.append(Case(
            f'44.market.{side}.{closer}.finalize{int(finalize)}.'
            f'spread{int(bool(spread))}.fee{fee_id}', '#44', 'market',
            dict(side=side, closer=closer, finalize_trades=finalize,
                 spread=spread, commission=fee)))
    for side in ('buy', 'sell'):
        cases.append(Case(f'44.market.{side}.negative_spread', '#44', 'market',
                          dict(side=side, closer='trade', finalize_trades=True,
                               spread=-.015, commission=0.)))
    for side, kind, boundary, finalize in product(
            ('buy', 'sell'), ('limit', 'stop', 'stop_limit', 'bracket'),
            ('touch', 'outside', 'gap'), (False, True)):
        cases.append(Case(
            f'45.{side}.{kind}.{boundary}.finalize{int(finalize)}', '#45', 'conditional',
            dict(side=side, kind=kind, boundary=boundary, finalize_trades=finalize)))
    for side, margin, hedge, exclusive, on_close, finalize in product(
            ('buy', 'sell'), (1., .2), (False, True), (False, True),
            (False, True), (False, True)):
        cases.append(Case(
            f'46.accounting.{side}.margin{margin}.hedge{int(hedge)}.'
            f'exclusive{int(exclusive)}.onclose{int(on_close)}.finalize{int(finalize)}',
            '#46', 'accounting', {
                'side': side, 'margin': margin, 'hedging': hedge,
                'exclusive_orders': exclusive, 'trade_on_close': on_close,
                'finalize_trades': finalize}))
    fixed = {
        '#44': {
            'TestNativeBuild': (
                'test_noop_matches_python',
                'test_market_orders_match_python',
                'test_float_prices_preserve_trade_scalars_and_commission_sum',
                'test_init_ohlc_changes_are_loaded_after_init',
            ),
        },
        '#45': {
            'TestNativeBuild': ('test_zero_order_prices_keep_python_scalar_types',),
            'TestNativeOrderMatching': (
                'test_gap_stop_limit_waits_on_first_pass',
                'test_same_bar_rerun_fills_the_cleared_stop_limit',
                'test_warned_limit_stop_loss_waits_without_a_rerun',
                'test_warned_limit_stop_loss_can_fill_on_the_same_bar_rerun',
                'test_stop_loss_precedes_resting_order_and_take_profit',
                'test_warning_handler_observes_current_queue_and_can_cancel',
                'test_cancel_and_replace_contingent_orders',
                'test_conditional_entry_bracket_boundary_reprocessing_and_warning',
                'test_stop_market_reruns_for_unambiguous_take_profit',
                'test_narrow_signed_integer_high_and_low_remain_supported',
            ),
            'TestNativeCompleteAccounting': (
                'test_same_bar_brackets_include_exact_high_low_boundaries',
            ),
        },
        '#46': {
            'TestNativeBuild': ('test_bankruptcy_matches_python',),
            'TestNativePositionAccounting': (
                'test_relative_entry_and_half_close_rounding',
                'test_fractional_size_includes_fixed_fee_and_float_floor_division',
                'test_partial_fifo_preserves_trade_and_resizes_linked_orders',
                'test_contingent_order_size_types_follow_resizing_but_not_replacement',
                'test_warning_callback_sees_contingent_order_size_types_after_fifo',
                'test_funding_warnings_preserve_observable_queue_until_delivery',
                'test_unfunded_reversal_closes_fifo_trades_before_warning',
                'test_fifo_after_explicit_partial_close_preserves_python_size_type',
            ),
            'TestNativeCompleteAccounting': (
                'test_leverage_hedging_and_partial_closes',
                'test_trade_on_close_stop_and_contingent_prices',
                'test_exclusive_orders_preserve_oracle_queue_mutation',
                'test_bankruptcy_preserves_oracle_iteration_and_zero_tail',
                'test_margin_capacity_accepts_equality_and_rejects_one_unit_over',
                'test_seeded_mixed_accounting',
            ),
        },
    }
    for batch, classes in fixed.items():
        for cls, methods in classes.items():
            for method in methods:
                cases.append(Case(f'{batch[1:]}.fixed.{method}', batch, 'fixed',
                                  dict(test_class=cls, method=method)))
    for name in ('cancel', 'sl', 'tp_next', 'tp_later', 'tp_unmatched',
                 'unusual_ohlc', 'fractional_normal', 'fractional_optimized'):
        cases.append(Case(f'23.{name}', '#23', 'oracle', dict(name=name)))
    for name in ('callable_commission', 'float32_open', 'float32_high',
                 'nonpositive_trading', 'oversized_units', 'result_pickle'):
        cases.append(Case(f'unsupported.{name}', 'unsupported', 'unsupported', dict(name=name)))
    for batch in ('#44', '#45', '#46'):
        cases.append(Case(f'{batch[1:]}.hypothesis', batch, 'hypothesis', {}))
    for side in ('buy', 'sell'):
        cases.append(Case(f'45.replace.{side}', '#45', 'replace', dict(side=side)))
        cases.append(Case(f'46.relative_reversal.{side}', '#46', 'relative_reversal',
                          dict(side=side)))
    cases.append(Case('framework.python_broker_mutation', 'framework', 'mutation', {}))
    assert len({case.id for case in cases}) == len(cases), 'duplicate inventory IDs'
    return tuple(cases)


CASES = inventory()


def _program(case):
    p = dict(case.parameters)
    side = p.pop('side')
    other = 'sell' if side == 'buy' else 'buy'
    options = dict(cash=10000, finalize_trades=p['finalize_trades'])
    data = native.order_feed(*[(100. + i, 108. + i, 92. + i, 101. + i)
                               for i in range(10)])
    if case.family == 'market':
        closer = p.pop('closer') + '_close'
        options.update({key: p[key] for key in ('spread', 'commission')})
        actions = {1: [(side, dict(size=2, tag='first'))],
                   2: [(side, dict(size=3, tag='second'))],
                   3: [(other, dict(size=5, tag='fifo-full'))],
                   4: [(side, dict(size=2, tag='close'))],
                   5: [(closer, 1.)],
                   len(data) - 1: [(side, dict(size=1, tag='final-bar'))]}
    elif case.family == 'conditional':
        kind, boundary = p['kind'], p['boundary']
        low = side == 'buy' if kind == 'limit' else side == 'sell'
        edge = 95. if low else 105.
        trigger = (float(np.nextafter(edge, -np.inf if low else np.inf))
                   if boundary == 'outside' else edge)
        kwargs = dict(size=2, tag=kind)
        if kind == 'limit':
            kwargs['limit'] = trigger
        elif kind == 'stop':
            kwargs['stop'] = trigger
        elif kind == 'stop_limit':
            kwargs.update(stop=trigger, limit=trigger)
        else:
            lower = float(np.nextafter(95., -np.inf)) if boundary == 'outside' else 95.
            upper = float(np.nextafter(105., np.inf)) if boundary == 'outside' else 105.
            kwargs.update(sl=lower if side == 'buy' else upper,
                          tp=upper if side == 'buy' else lower)
        bar = (100., 105., 95., 100.)
        if boundary == 'gap':
            gap_up = (side == 'sell') if kind == 'limit' else (side == 'buy')
            bar = (110., 112., 108., 110.) if gap_up else (90., 92., 88., 90.)
        data = native.order_feed(bar, native.FLAT_BAR, native.FLAT_BAR, native.FLAT_BAR)
        actions = {2: [(side, kwargs)], 4: [('cancel', None)],
                   5: [('position_close', 1.)]}
    else:
        options.update({key: p[key] for key in ('margin', 'hedging', 'exclusive_orders',
                                                'trade_on_close')})
        options.update(cash=1000, commission=(1., .001), spread=.002)
        actions = {1: [(side, dict(size=.6, tag='relative'))],
                   2: [(other, dict(size=3, tag='fifo'))],
                   3: [('trade_close', .5)],
                   4: [(side, dict(size=.25, tag='relative-two'))],
                   5: [(other, dict(size=1000, tag='unfunded'))],
                   7: [('position_close', .5)]}
    strategy = type('AcceptanceProgram', (ObservedProgram,), {'actions': actions})
    return data, strategy, options, actions


def _compare_program(case):
    data, strategy, options, actions = _program(case)
    expected = run_engine(data, strategy, options, engine='python')
    actual = run_engine(data, strategy, options, engine='rust')
    if expected.error is None and actual.error is None:
        expected.result = (expected.result, expected.result['_strategy'].observations)
        actual.result = (actual.result, actual.result['_strategy'].observations)
    classification = _engines(
        assert_equivalent, expected, actual, data=data, scenario=case.id, options=options,
        strategy_params={'actions': actions}, seed=None,
        artifact_dir=os.environ.get('DIFF_FAILURE_DIR'),
    )
    assert classification == 'matched', f'{case.id}: unexpected {classification}'
    stats = expected.result[0]
    if case.family == 'market':
        sign = 1 if case.parameters['side'] == 'buy' else -1
        # The oracle applies copysign(spread, size): only the spread's magnitude counts.
        assert stats['_trades'].EntryPrice.iloc[0] == 100 * (
            1 + math.copysign(options['spread'], sign)), case.id
    if case.family == 'conditional':
        trades = stats['_trades']
        snapshots = {row[0]: row for row in expected.result[1]}
        if case.parameters['boundary'] == 'outside' and case.parameters['kind'] != 'bracket':
            assert trades.empty, f'{case.id}: one-ULP exterior unexpectedly filled'
            assert len(snapshots[4][5]) == 1, f'{case.id}: exterior order not pending'
            assert not snapshots[5][5], f'{case.id}: cancellation failed'
        else:
            assert len(trades) == 1, f'{case.id}: expected an executed trade'
            if case.parameters['kind'] == 'bracket':
                assert trades.EntryBar.tolist() == [3]
                expected_exit = 6 if case.parameters['boundary'] == 'outside' else 3
                assert trades.ExitBar.tolist() == [expected_exit], case.id
                if case.parameters['boundary'] == 'outside':
                    assert len(snapshots[4][6]) == 1 and len(snapshots[4][5]) == 2
    return {'classification': 'matched', 'options': options, 'actions': actions,
            'observed_bars': len(expected.result[1])}


class CountingResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.subtests = 0

    def addSubTest(self, test, subtest, err):
        self.subtests += 1
        super().addSubTest(test, subtest, err)


def _fixed(case):
    cls = getattr(native, case.parameters['test_class'])
    result = CountingResult()
    cls(case.parameters['method']).run(result)
    assert not result.skipped, f'{case.id}: native evidence skipped: {result.skipped}'
    assert result.wasSuccessful(), '\n'.join(msg for _, msg in result.errors + result.failures)
    return {'classification': 'matched', 'subtests': result.subtests,
            'source_test': f"backtesting/test/test_native.py::{cls.__name__}::"
                           f"{case.parameters['method']}"}


def _oracle(case):
    from backtesting.test._test import (
        SHORT_DATA, TestIssue23Oracle, _FractionalUnitSizeStrategy, _StaleReferenceStrategy,
    )
    name = case.parameters['name']
    if name == 'fractional_optimized':
        script = '''
import json
from backtesting import Backtest
from backtesting.test._test import SHORT_DATA, _FractionalUnitSizeStrategy
result = {}
for engine in ('python', 'rust'):
    try:
        stats = Backtest(SHORT_DATA, _FractionalUnitSizeStrategy, engine=engine,
                         finalize_trades=True).run()
        result[engine] = {'sizes': stats['_trades'].Size.tolist()}
    except ValueError as exc:
        result[engine] = {'error': type(exc).__name__, 'message': str(exc)}
print(json.dumps(result))
'''
        completed = subprocess.run([sys.executable, '-O', '-c', script], check=True,
                                   capture_output=True, text=True)
        observed = json.loads(completed.stdout.strip().splitlines()[-1])
        assert observed['python'] == {'sizes': [2]}, observed
        assert observed['rust']['error'] == 'ValueError', observed
        assert 'whole number' in observed['rust']['message'], observed
        return {'classification': 'known_difference', 'raw_result': 'mismatch',
                'observed': observed,
                'decision': 'accepted by engine owner and repository owner; engines unchanged'}
    oracle = TestIssue23Oracle()
    oracle.setUp()
    if name == 'unusual_ohlc':
        swap = {'High': 'Low', 'Low': 'High'}
        for data in (oracle.data.rename(columns=swap), (-oracle.data).rename(columns=swap)):
            expected = run_engine(data, native.NoOp)
            actual = run_engine(data, native.NoOp, engine='rust')
            assert _engines(compare_outcomes, expected, actual) == 'matched'
            assert expected.result['# Trades'] == 0
        return {'classification': 'matched', 'inputs': 2}
    data = oracle.data
    expected_bar = None
    expected_error = None
    if name == 'fractional_normal':
        data, strategy = SHORT_DATA, _FractionalUnitSizeStrategy
        expected_error, expected_bar = AssertionError, 2
    else:
        operation = name if name in ('cancel', 'sl') else 'tp'
        tp = 90. if name == 'tp_next' else 110.
        strategy = type('OracleReplay', (_StaleReferenceStrategy,),
                        {'operation': operation, 'tp_price': tp})
        if name in ('cancel', 'sl'):
            expected_error, expected_bar = ValueError, 7
        elif name == 'tp_next':
            data, expected_error, expected_bar = data.iloc[:9], AssertionError, 8
        elif name == 'tp_later':
            data = data.copy()
            data.iloc[11] = [109., 110., 108., 109.]
            # Prefixes must keep the pending order without raising too early.
            for bars in (8, 9, 10, 11):
                for engine in ('python', 'rust'):
                    prefix = run_engine(data.iloc[:bars], strategy, engine=engine)
                    assert prefix.error is None
                    assert prefix.result['# Trades'] == 1
                state = prefix.result['_strategy']
                assert [o.limit for o in state.orders] == [110.]
                assert state.orders[0].parent_trade is state.closed_trades[0]
            data, expected_error, expected_bar = data.iloc[:12], AssertionError, 11
    expected = run_engine(data, strategy)
    actual = run_engine(data, strategy, engine='rust')
    classification = _engines(compare_outcomes, expected, actual)
    if expected_error is not None:
        assert type(expected.error) is expected_error
        assert expected.error_bar == expected_bar
        assert classification == 'matched_exception'
    else:
        assert classification == 'matched'
        for outcome in (expected, actual):
            assert outcome.result['# Trades'] == 1
            state = outcome.result['_strategy']
            assert [o.limit for o in state.orders] == [110.]
            assert state.orders[0].parent_trade is state.closed_trades[0]
    return {'classification': 'matched', 'error_bar': expected_bar,
            'error_type': expected_error.__name__ if expected_error else None}


def _unsupported(case):
    name = case.parameters['name']
    data = GOOG.iloc[:8].copy()
    strategy, options = native.NoOp, {}
    reason = {
        'callable_commission': 'Callable commission is deferred.',
        'float32_open': 'Open requires float64 or exactly representable signed int64.',
        'float32_high': 'Floating High/Low require float64 to preserve trigger semantics.',
        'nonpositive_trading': 'Active trading requires positive Open and Close.',
        'oversized_units': 'Orders above 2**53 units exceed the exact native contract.',
        'result_pickle': 'Direct native-result pickle is deferred.',
    }[name]
    if name == 'callable_commission':
        options['commission'] = lambda size, price: 0
    elif name in ('float32_open', 'float32_high'):
        column = 'Open' if name == 'float32_open' else 'High'
        data[column] = data[column].astype(np.float32)
    elif name == 'nonpositive_trading':
        data['Open'] = -data.Open
        strategy = type('EnterNonpositive', (native.NoOp,),
                        {'init': lambda self: self.buy(size=1)})
    elif name == 'oversized_units':
        strategy = type('Oversized', (native.NoOp,),
                        {'init': lambda self: self.buy(size=2**53 + 2)})
    elif name == 'result_pickle':
        import pickle
        pickle.dumps(Backtest(data, native.NoOp, engine='python').run())
        stats = Backtest(data, native.NoOp, engine='rust').run()
        try:
            pickle.dumps(stats)
        except UnsupportedEngineFeatureError:
            return {'classification': 'unsupported', 'reason': reason,
                    'error_type': 'UnsupportedEngineFeatureError',
                    'expected': {'operation': 'pickle', 'error_type': None},
                    'actual': {'operation': 'pickle',
                               'error_type': 'UnsupportedEngineFeatureError'}}
        raise AssertionError('native result unexpectedly pickled')
    expected = run_engine(data, strategy, options)
    actual = run_engine(data, strategy, options, engine='rust')
    assert isinstance(actual.error, UnsupportedEngineFeatureError)
    assert _engines(compare_outcomes, expected, actual,
                    unsupported_reason=reason) == 'unsupported'

    def error_details(outcome):
        return dict(error_type=type(outcome.error).__name__ if outcome.error else None,
                    error_stage=outcome.error_stage, error_bar=outcome.error_bar)
    return {'classification': 'unsupported', 'reason': reason,
            'error_type': type(actual.error).__name__, 'error_stage': actual.error_stage,
            'expected': error_details(expected), 'actual': error_details(actual)}


def _mutation():
    case = next(c for c in CASES if c.family == 'market')
    data, strategy, options, _ = _program(case)
    original = _Broker._open_trade

    def wrong_size(self, price, size, *args, **kwargs):
        return original(self, price, size * 2, *args, **kwargs)

    clean = run_engine(data, strategy, options)
    with patch.object(_Broker, '_open_trade', wrong_size):
        mutated = run_engine(data, strategy, options)
    assert clean.error is None and mutated.error is None
    try:
        compare_outcomes(clean, mutated)
    except AssertionError:
        pass
    else:
        raise AssertionError('deliberately wrong Python broker escaped comparison')
    assert _Broker._open_trade is original
    return {'classification': 'detected_mutation',
            'mutation': 'Python _Broker._open_trade doubles actual filled units'}


def _pair(data, strategy, options, case_id, actions):
    expected = run_engine(data, strategy, options)
    actual = run_engine(data, strategy, options, engine='rust')
    if expected.error is None and actual.error is None:
        expected.result = (expected.result, expected.result['_strategy'].observations)
        actual.result = (actual.result, actual.result['_strategy'].observations)
    result = _engines(
        assert_equivalent, expected, actual, data=data, scenario=case_id, options=options,
        strategy_params={'actions': actions},
        artifact_dir=os.environ.get('DIFF_FAILURE_DIR'),
        hypothesis_settings={'max_examples': 32, 'derandomize': True},
    )
    assert result == 'matched', f'{case_id}: unexpected {result}'
    return expected.result[0], actual.result[0]


def _generated(case):
    """Generated OHLC/fee inputs; every example deliberately runs both sides/kinds."""
    examples = []
    entered_partitions = {}
    candle = st.tuples(st.integers(90, 110), st.integers(90, 110),
                       st.integers(1, 8))

    @settings(max_examples=32, derandomize=True, database=None, deadline=None)
    @given(st.lists(candle, min_size=8, max_size=12),
           st.sampled_from([0., .001, (1., .002), (1., -.001)]),
           st.booleans(), st.booleans())
    def check(candles, commission, finalize, on_close):
        rows = [(float(o), float(max(o, c) + width), float(min(o, c) - width), float(c))
                for o, c, width in candles]
        data = native.order_feed(*rows)
        kinds = ('market',) if case.batch != '#45' else ('limit', 'stop', 'stop_limit', 'bracket')
        for side, kind in product(('buy', 'sell'), kinds):
            other = 'sell' if side == 'buy' else 'buy'
            kwargs = dict(size=.5 if case.batch == '#46' else 2, tag='generated')
            if kind == 'limit':
                kwargs['limit'] = 100.
            elif kind == 'stop':
                kwargs['stop'] = 100.
            elif kind == 'stop_limit':
                kwargs.update(stop=100., limit=100.)
            elif kind == 'bracket':
                kwargs.update(sl=80. if side == 'buy' else 120.,
                              tp=120. if side == 'buy' else 80.)
            actions = {2: [(side, kwargs)], 5: [('position_close', .5 if case.batch == '#46' else 1.)],
                       7: [(other, dict(size=.5 if case.batch == '#46' else 1))]}
            options = dict(cash=1000, commission=commission, finalize_trades=finalize)
            if case.batch == '#46':
                options.update(margin=.2, hedging=finalize, exclusive_orders=on_close,
                               trade_on_close=on_close)
            strategy = type('GeneratedProgram', (ObservedProgram,), {'actions': actions})
            expected, _ = _pair(data, strategy, options, case.id, actions)
            partition = f'{side}.{kind}'
            entered_partitions.setdefault(partition, 0)
            if expected['# Trades'] or expected['_strategy'].trades:
                entered_partitions[partition] += 1
        examples.append(1)

    check()
    assert all(entered_partitions.values()), entered_partitions
    return {'classification': 'matched', 'hypothesis_examples': len(examples),
            'examples_with_entry_by_partition': entered_partitions,
            'paired_runs': len(examples) * (8 if case.batch == '#45' else 2),
            'settings': {'max_examples': 32, 'derandomize': True, 'database': None}}


def _supplement(case):
    side = case.parameters['side']
    other = 'sell' if side == 'buy' else 'buy'
    data = native.order_feed(*[native.FLAT_BAR] * 7)
    if case.family == 'relative_reversal':
        # Available margin is evaluated before FIFO; do not use a whole-unit reverse.
        actions = {1: [(side, dict(size=.99, tag='held'))],
                   2: [(other, dict(size=.99, tag='relative-reverse'))],
                   4: [('trade_close', .5)]}
        strategy = type('RelativeReverse', (ObservedProgram,), {'actions': actions})
        options = dict(cash=1000, commission=(1., .001), finalize_trades=True)
        expected, _ = _pair(data, strategy, options, case.id, actions)
        # The reverse cannot be funded from pre-offset margin; the initial side survives.
        assert expected['_strategy'].observations[2][4] * (1 if side == 'buy' else -1) > 0
        return {'classification': 'matched', 'actions': actions}

    class Replace(ObservedProgram):
        def next(self):
            super().next()
            bar = len(self.data) - 1
            if bar == 1:
                (self.buy if side == 'buy' else self.sell)(
                    size=2, sl=80. if side == 'buy' else 120.,
                    tp=120. if side == 'buy' else 80., tag='bracket')
            elif bar == 2:
                trade = self.trades[0]
                trade.sl = 85. if side == 'buy' else 115.
                trade.tp = 115. if side == 'buy' else 85.
                assert len(self.orders) == 2
                trade.sl = None
                assert len(self.orders) == 1 and self.orders[0].limit == trade.tp
                self.orders[0].cancel()
                assert trade.tp is None and not self.orders
                trade.sl = 90. if side == 'buy' else 110.
                trade.tp = 110. if side == 'buy' else 90.
            elif bar == 3:
                self.position.close()
    _pair(data, Replace, dict(finalize_trades=True), case.id,
          {'description': 'open bracket; replace SL/TP; remove SL; cancel TP; restore; close'})
    return {'classification': 'matched', 'direction': side}


def execute(case):
    if case.family in ('market', 'conditional', 'accounting'):
        details = _compare_program(case)
    elif case.family == 'fixed':
        details = _fixed(case)
    elif case.family == 'oracle':
        details = _oracle(case)
    elif case.family == 'unsupported':
        details = _unsupported(case)
    elif case.family == 'hypothesis':
        details = _generated(case)
    elif case.family in ('replace', 'relative_reversal'):
        details = _supplement(case)
    else:
        details = _mutation()
    return dict(id=case.id, batch=case.batch, family=case.family,
                parameters=case.parameters, **details)


@pytest.mark.parametrize('case', CASES, ids=lambda case: case.id)
def test_acceptance_case(case):
    execute(case)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--case', help='Replay one exact inventory ID')
    parser.add_argument('--list', action='store_true', help='List IDs without executing')
    args = parser.parse_args()
    cases = [case for case in CASES if args.case is None or case.id == args.case]
    if not cases:
        parser.error('unknown case ID')
    if args.list:
        print('\n'.join(case.id for case in cases))
        return 0
    rows = []
    for case in cases:
        try:
            rows.append(execute(case))
        except Exception as exc:
            # 'mismatch': the engines differ. 'failed': a row assertion or the
            # harness failed while the paired comparison did not report a difference.
            label = 'mismatch' if isinstance(exc, EngineMismatch) else 'failed'
            rows.append(dict(id=case.id, batch=case.batch, family=case.family,
                             parameters=case.parameters, classification=label,
                             error=f'{type(exc).__name__}: {exc}'))
            if case.family in ('market', 'conditional', 'accounting'):
                data, _, options, actions = _program(case)
                rows[-1]['input'] = json.loads(data.to_json(orient='split', date_format='iso'))
                rows[-1]['options'] = options
                rows[-1]['actions'] = actions
    totals = {}
    for row in rows:
        tally = totals.setdefault(row['batch'], {})
        label = row['classification']
        tally[label] = tally.get(label, 0) + 1
    sources = ('backtesting/backtesting.py',
               'rust/src/broker.rs', 'rust/src/lib.rs', 'backtesting/test/test_native.py',
               'backtesting/test/test_differential.py',
               'backtesting/test/test_issue47_acceptance.py',
               'doc/differential-testing.md', 'doc/architecture.md')
    hashes = {str(path): hashlib.sha256(Path(path).read_bytes()).hexdigest()
              for path in sources}
    report = dict(schema_version=1, source_commit=subprocess.check_output(
        ['git', 'rev-parse', 'HEAD'], text=True).strip(),
        tracked_dirty=bool(subprocess.check_output(
            ['git', 'diff', 'HEAD', '--name-only'], text=True)),
        untracked_source=[path for path in hashes if subprocess.check_output(
            ['git', 'ls-files', '--others', '--exclude-standard', '--', path], text=True)],
        source_sha256=hashes, python=sys.version, inventory_rows=len(rows),
        unit='one inventory row; fixed rows may contain separately counted subtests',
        totals=totals, rows=rows)
    text = json.dumps(report, indent=2, sort_keys=True, default=str) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
    else:
        print(text)
    print(json.dumps(totals, sort_keys=True), file=sys.stderr)
    return int(any(row['classification'] in ('mismatch', 'failed') for row in rows))


if __name__ == '__main__':
    raise SystemExit(main())
