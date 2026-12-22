import _thread
import inspect
import multiprocessing as mp
import os
import pickle
import re
import subprocess
import sys
import threading
import time
import unittest
import warnings
from concurrent.futures.process import ProcessPoolExecutor
from contextlib import contextmanager
from functools import partial
from glob import glob
from runpy import run_path
from tempfile import NamedTemporaryFile, gettempdir
from unittest import TestCase, mock

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal, assert_series_equal

from backtesting import Backtest as _Backtest, Strategy
from backtesting._stats import compute_drawdown_duration_peaks
from backtesting._util import _Array, _as_str, _Indicator, patch, try_
from backtesting.lib import (
    FractionalBacktest, MultiBacktest, OHLCV_AGG,
    SignalStrategy,
    TrailingStrategy,
    barssince,
    compute_stats,
    cross,
    crossover,
    plot_heatmaps,
    quantile,
    random_ohlc_data,
    resample_apply,
)
from backtesting.test import BTCUSD, EURUSD, GOOG, SMA

SHORT_DATA = GOOG.iloc[:20]  # Short data for fast tests with no indicator lag

# Avoid the 'Some trades remain open' warning in many tests
Backtest = partial(_Backtest, finalize_trades=True)

# CPU-time thresholds can fail on a busy machine, so required CI checks skip them
timing_test = unittest.skipIf(os.environ.get('SKIP_TIMING_TESTS'), 'SKIP_TIMING_TESTS is set')


@contextmanager
def _tempfile():
    with NamedTemporaryFile(suffix='.html') as f:
        if sys.platform.startswith('win'):
            f.close()
        yield f.name


@contextmanager
def chdir(path):
    cwd = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(cwd)


class SmaCross(Strategy):
    # NOTE: These values are also used on the website!
    fast = 10
    slow = 30

    def init(self):
        self.sma1 = self.I(SMA, self.data.Close, self.fast)
        self.sma2 = self.I(SMA, self.data.Close, self.slow)

    def next(self):
        if crossover(self.sma1, self.sma2):
            self.position.close()
            self.buy()
        elif crossover(self.sma2, self.sma1):
            self.position.close()
            self.sell()


class _S(Strategy):
    def init(self):
        super().init()


class _StaleReferenceStrategy(Strategy):
    operation = None
    tp_price = 90.

    def init(self):
        self.order = self.trade = None

    def next(self):
        bar = len(self.data)
        if bar == 3:
            if self.operation == 'cancel':
                self.order = self.buy(size=1)
            else:
                self.buy(size=1, sl=97.5)
        elif bar == 4 and self.operation != 'cancel':
            self.trade = self.closed_trades[-1]
        elif bar == 8:
            if self.operation == 'cancel':
                self.order.cancel()
            elif self.operation == 'sl':
                self.trade.sl = 1.
            elif self.operation == 'tp':
                self.trade.tp = self.tp_price


class _FractionalUnitSizeStrategy(Strategy):
    def init(self):
        pass

    def next(self):
        if len(self.data) == 3:
            self.buy(size=2.5)


class TestIssue23Oracle(TestCase):
    """Record Python v0.6.6 behavior for the #23 differential cases."""

    def setUp(self):
        close = 100. - np.arange(30)
        self.data = pd.DataFrame(
            dict(Open=close, High=close + 1, Low=close - 1, Close=close),
            index=pd.date_range('2020', periods=len(close)),
        )

    def test_cancel_filled_order(self):
        with self.assertRaises(ValueError):
            Backtest(self.data, _StaleReferenceStrategy).run(operation='cancel')

    def test_set_sl_after_stop_loss(self):
        with self.assertRaises(ValueError):
            Backtest(self.data, _StaleReferenceStrategy).run(operation='sl')

    def test_set_tp_after_trade_closes_raises_on_matching_bar(self):
        # The setter queues the TP on bar 8. Bar 9 processes it before Strategy.next().
        result = _Backtest(self.data.iloc[:8], _StaleReferenceStrategy).run(operation='tp')
        self.assertEqual(result['_strategy'].orders[0].limit, 90.)
        with self.assertRaises(AssertionError):
            _Backtest(self.data.iloc[:9], _StaleReferenceStrategy).run(operation='tp')

    def test_set_tp_after_trade_closes_waits_until_later_matching_bar(self):
        data = self.data.copy()
        # The stale TP is queued on bar 8. Bars 9-11 do not touch 110;
        # only bar 12 reaches it, so the assertion must come from that step.
        data.iloc[11] = [109., 110., 108., 109.]
        for bars in (8, 9, 10, 11):
            with self.subTest(bars=bars):
                result = _Backtest(data.iloc[:bars], _StaleReferenceStrategy).run(
                    operation='tp', tp_price=110.)
                strategy = result['_strategy']
                self.assertEqual(result['# Trades'], 1)
                self.assertEqual(len(strategy.orders), 1)
                self.assertEqual(strategy.orders[0].limit, 110.)
                self.assertIs(strategy.orders[0].parent_trade, strategy.closed_trades[0])
        with self.assertRaises(AssertionError):
            _Backtest(data.iloc[:12], _StaleReferenceStrategy).run(operation='tp', tp_price=110.)

    def test_set_tp_after_trade_closes_stays_pending_when_unmatched(self):
        result = Backtest(self.data, _StaleReferenceStrategy).run(operation='tp', tp_price=110.)
        self.assertEqual(result['# Trades'], 1)
        self.assertEqual(result['_strategy'].orders[0].limit, 110.)

    def test_inverted_ohlc_and_negative_prices(self):
        class Noop(Strategy):
            def init(self):
                pass

            def next(self):
                pass

        swap_high_low = {'High': 'Low', 'Low': 'High'}
        for scenario, data in (
            ('inverted range', self.data.rename(columns=swap_high_low)),
            ('negative prices', (-self.data).rename(columns=swap_high_low)),
        ):
            with self.subTest(scenario=scenario):
                self.assertEqual(Backtest(data, Noop).run()['# Trades'], 0)

    def test_fractional_unit_size_rejected_normally(self):
        with self.assertRaisesRegex(AssertionError, 'size must be'):
            Backtest(SHORT_DATA, _FractionalUnitSizeStrategy).run()

    def test_fractional_unit_size_truncated_with_assertions_disabled(self):
        script = (
            'from backtesting.test._test import Backtest, SHORT_DATA, _FractionalUnitSizeStrategy\n'
            'result = Backtest(SHORT_DATA, _FractionalUnitSizeStrategy).run()\n'
            'print(result._trades.Size.tolist())\n'
        )
        result = subprocess.run([sys.executable, '-O', '-c', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '[2]')


class TestBacktest(TestCase):
    def test_engine_selection_and_pickle(self):
        for engine in ('python', 'rust'):
            bt = _Backtest(SHORT_DATA, SmaCross, engine=engine)
            restored = pickle.loads(pickle.dumps(bt))
            self.assertEqual(restored._engine, engine)
        with self.assertRaisesRegex(ValueError, '`engine`'):
            _Backtest(SHORT_DATA, SmaCross, engine='other')

    def test_run(self):
        bt = Backtest(EURUSD, SmaCross)
        stats = bt.run()
        trades = stats._trades

        self.assertEqual(stats['# Trades'], 167)
        self.assertAlmostEqual(stats['Equity Final [$]'], 9788.19, places=2)
        # Without commissions, the equity change is exactly the sum of trade PnL
        self.assertAlmostEqual(stats['Equity Final [$]'] - 10_000, trades.PnL.sum(), places=6)
        # SmaCross always reverses: directions alternate, and each trade enters
        # on the bar where the previous one exits
        self.assertTrue((np.sign(trades.Size).diff().iloc[1:].abs() == 2).all())
        self.assertListEqual(trades.EntryBar.iloc[1:].tolist(), trades.ExitBar.iloc[:-1].tolist())

    def test_run_invalid_param(self):
        bt = Backtest(GOOG, SmaCross)
        self.assertRaises(AttributeError, bt.run, foo=3)

    @timing_test
    def test_run_speed(self):
        bt = Backtest(GOOG, SmaCross)
        start = time.process_time()
        bt.run()
        end = time.process_time()
        self.assertLess(end - start, .3)

    def test_data_missing_columns(self):
        df = GOOG.copy(deep=False)
        del df['Open']
        with self.assertRaises(ValueError):
            Backtest(df, SmaCross).run()

    def test_data_nan_columns(self):
        df = GOOG.copy()
        df['Open'] = np.nan
        with self.assertRaises(ValueError):
            Backtest(df, SmaCross).run()

    def test_data_extra_columns(self):
        df = GOOG.copy(deep=False)
        df['P/E'] = np.arange(len(df))
        df['MCap'] = np.arange(len(df))

        class S(Strategy):
            def init(self):
                assert len(self.data.MCap) == len(self.data.Close)
                assert len(self.data['P/E']) == len(self.data.Close)

            def next(self):
                assert len(self.data.MCap) == len(self.data.Close)
                assert len(self.data['P/E']) == len(self.data.Close)

        Backtest(df, S).run()

    def test_data_invalid(self):
        with self.assertRaises(TypeError):
            Backtest(GOOG.index, SmaCross).run()
        with self.assertRaises(ValueError):
            Backtest(GOOG.iloc[:0], SmaCross).run()

    def test_data_unsorted_index_is_sorted(self):
        data = GOOG.iloc[:100]
        expected = Backtest(data, SmaCross).run(fast=2, slow=5)
        self.assertEqual(expected['# Trades'], 14)

        reverse = data.iloc[::-1]
        with self.assertWarnsRegex(UserWarning, 'not sorted in ascending order'):
            bt = Backtest(reverse, SmaCross)
        assert_frame_equal(bt._data, data)
        self.assertTrue(reverse.index.is_monotonic_decreasing)  # Input is left as it was

        stats = bt.run(fast=2, slow=5)
        self.assertEqual(stats['Start'], data.index[0])
        self.assertEqual(stats['End'], data.index[-1])
        assert_frame_equal(stats._trades, expected._trades)
        assert_frame_equal(stats._equity_curve, expected._equity_curve)

    def test_invalid_argument_types(self):
        for strategy in ('SmaCross', dict, None):
            with self.subTest(strategy=strategy), \
                    self.assertRaisesRegex(TypeError, '`strategy` must be a Strategy sub-type'):
                Backtest(SHORT_DATA, strategy)
        for spread in ('0.01', None):
            with self.subTest(spread=spread), \
                    self.assertRaisesRegex(TypeError, '`spread` must be a float value'):
                Backtest(SHORT_DATA, SmaCross, spread=spread)
        for commission in ('0.002', None):
            with self.subTest(commission=commission), \
                    self.assertRaisesRegex(TypeError, '`commission` must be a float percent'):
                Backtest(SHORT_DATA, SmaCross, commission=commission)

    def test_data_non_datetime_index(self):
        # #21: pandas 3 removed Index.is_numeric() and to_datetime(infer_datetime_format=)
        class Noop(Strategy):
            def init(self):
                pass

            def next(self):
                pass

        data = SHORT_DATA

        def epoch(dates, unit):
            return (dates - pd.Timestamp('1970-01-01')) // pd.Timedelta(1, unit)

        def assert_converted(dates, index):
            bt = Backtest(data.set_axis(index), Noop)
            self.assertIsInstance(bt._data.index, pd.DatetimeIndex)
            self.assertTrue((bt._data.index == dates).all())
            stats = bt.run()
            self.assertEqual(stats['Start'], dates[0])
            self.assertEqual(stats['Duration'], dates[-1] - dates[0])

        with self.subTest('datetime strings'):
            assert_converted(data.index, data.index.astype(str))
        with self.subTest('epoch seconds, float'):
            assert_converted(data.index, epoch(data.index, 's').astype(float))
        for unit in ('s', 'ms', 'us', 'ns'):
            with self.subTest(unit=unit):
                assert_converted(data.index, epoch(data.index, unit))
            # Lower bound of the accepted range, where no other unit is valid
            with self.subTest('from 1990-01-01', unit=unit):
                dates = pd.date_range('1990-01-01', periods=len(data), freq='D')
                assert_converted(dates, epoch(dates, unit))

        # The same numbers are valid timestamps in several units, so
        # timestamps outside the accepted range are not converted
        for start, unit in (('1989-12-31 23:59:59', 's'),
                            ('1989-12-31 23:59:59.999', 'ms'),
                            ('1985-01-01', 's'),
                            ('1973-01-01', 'ms'),  # Was converted as seconds, to year 4970
                            ('1972-01-01', 'us'),  # Was converted as milliseconds
                            ('1970-01-02', 'ms'),  # Would be 1972 in seconds
                            ('1975-01-02', 'ns')):
            with self.subTest(start=start, unit=unit), \
                    self.assertRaisesRegex(ValueError, 'unit is ambiguous'):
                dates = pd.date_range(start, periods=len(data), freq='D')
                Backtest(data.set_axis(epoch(dates, unit)), Noop)

        # Small numbers are simple periods, not timestamps
        for index in (pd.Index(np.arange(5, 5 + len(data))), pd.Index(np.arange(len(data), dtype=float))):
            with self.subTest(dtype=index.dtype), \
                    self.assertWarnsRegex(UserWarning, 'not datetime'):
                bt = Backtest(data.set_axis(index), Noop)
                self.assertTrue(bt._data.index.equals(index))
                stats = bt.run()
                self.assertEqual(stats['Start'], index[0])
                self.assertEqual(stats['Duration'], index[-1] - index[0])

        with self.assertRaisesRegex(ValueError, 'could not parse'), warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)  # pandas' "Could not infer format"
            Backtest(data.set_axis([f'bar {i}' for i in range(len(data))]), Noop)

    def test_assertions(self):
        class Assertive(Strategy):
            def init(self):
                self.sma = self.I(SMA, self.data.Close, 10)
                self.remains_indicator = np.r_[2] * np.cumsum(self.sma * 5 + 1) * np.r_[2]

                self.transpose_invalid = self.I(lambda: np.column_stack((self.data.Open,
                                                                         self.data.Close)))

                resampled = resample_apply('W', SMA, self.data.Close, 3)
                resampled_ind = resample_apply('W', SMA, self.sma, 3)
                assert np.unique(resampled[-5:]).size == 1
                assert np.unique(resampled[-6:]).size == 2
                assert resampled in self._indicators, "Strategy.I not called"
                assert resampled_ind in self._indicators, "Strategy.I not called"

                assert 1 == try_(lambda: self.data.X, 1, AttributeError)
                assert 1 == try_(lambda: self.data['X'], 1, KeyError)

                assert self.data.pip == .01

                assert float(self.data.Close) == self.data.Close[-1]

            def next(self, _FEW_DAYS=pd.Timedelta('3 days')):  # noqa: N803
                assert self.equity >= 0

                assert isinstance(self.sma, _Indicator)
                assert isinstance(self.remains_indicator, _Indicator)
                assert self.remains_indicator.name
                assert isinstance(self.remains_indicator._opts, dict)

                assert not np.isnan(self.data.Open[-1])
                assert not np.isnan(self.data.High[-1])
                assert not np.isnan(self.data.Low[-1])
                assert not np.isnan(self.data.Close[-1])
                assert not np.isnan(self.data.Volume[-1])
                assert not np.isnan(self.sma[-1])
                assert self.data.index[-1]

                self.position
                self.position.size
                self.position.pl
                self.position.pl_pct
                self.position.is_long

                if crossover(self.sma, self.data.Close):
                    for order in self.orders:
                        if not order.is_contingent:
                            order.cancel()
                    price = self.data.Close[-1]
                    sl, tp = 1.05 * price, .9 * price

                    n_orders = len(self.orders)
                    self.sell(size=.21, limit=price, stop=price, sl=sl, tp=tp)
                    assert len(self.orders) == n_orders + 1

                    order = self.orders[-1]
                    assert order.limit == price
                    assert order.stop == price
                    assert order.size == -.21
                    assert order.sl == sl
                    assert order.tp == tp
                    assert not order.is_contingent

                elif self.position:
                    assert not self.position.is_long
                    assert self.position.is_short
                    assert self.position.pl
                    assert self.position.pl_pct
                    assert self.position.size < 0

                    trade = self.trades[0]
                    if self.data.index[-1] - self.data.index[trade.entry_bar] > _FEW_DAYS:
                        assert not trade.is_long
                        assert trade.is_short
                        assert trade.size < 0
                        assert trade.entry_bar > 0
                        assert isinstance(trade.entry_time, pd.Timestamp)
                        assert trade.exit_bar is None
                        assert trade.exit_time is None
                        assert trade.entry_price > 0
                        assert trade.exit_price is None
                        assert trade.pl / 1
                        assert trade.pl_pct / 1
                        assert trade.value > 0
                        assert trade.sl
                        assert trade.tp
                        # Close multiple times
                        self.position.close(.5)
                        self.position.close(.5)
                        self.position.close(.5)
                        self.position.close()
                        self.position.close()

        bt = Backtest(GOOG, Assertive)
        with self.assertWarns(UserWarning):
            stats = bt.run()
        self.assertEqual(stats['# Trades'], 132)

    def test_broker_params(self):
        cash, spread, margin = 1000, .01, .1
        data = GOOG.iloc[:100]
        bt = Backtest(data, SmaCross,
                      cash=cash, spread=spread, margin=margin, trade_on_close=True)
        stats = bt.run()
        trades = stats._trades

        self.assertListEqual(trades.Size.tolist(), [-56, 31])
        self.assertAlmostEqual(stats['Equity Final [$]'], 800.64, places=2)
        for trade in trades.itertuples():
            # trade_on_close fills at the close of the signal bar; spread is charged against the trade
            self.assertAlmostEqual(trade.EntryPrice,
                                   data.Close.iloc[trade.EntryBar] * (1 + np.sign(trade.Size) * spread))
        # Trades are closed at the unadjusted price
        self.assertAlmostEqual(trades.ExitPrice.iloc[0], data.Close.iloc[trades.ExitBar.iloc[0]])
        # margin=.1 allows a position worth more than the cash, up to 10x
        position_value = abs(trades.Size.iloc[0]) * trades.EntryPrice.iloc[0]
        self.assertGreater(position_value, cash)
        self.assertLessEqual(position_value, cash / margin)

    def test_absolute_size_order_warns_on_insufficient_margin(self):
        class S(Strategy):
            def init(self):
                pass

            def next(self):
                self.buy(size=10_000)

        bt = Backtest(GOOG.iloc[:3], S, cash=1000)
        with self.assertWarnsRegex(UserWarning, 'insufficient margin'):
            stats = bt.run()
        self.assertEqual(stats['# Trades'], 0)

    def test_spread_commission(self):
        class S(Strategy):
            def init(self):
                self.done = False

            def next(self):
                if not self.position:
                    self.buy()
                else:
                    self.position.close()
                    self.next = lambda: None  # Done

        SPREAD = .01
        COMMISSION = .01
        CASH = 10_000
        ORDER_BAR = 2
        stats = Backtest(SHORT_DATA, S, cash=CASH, spread=SPREAD, commission=COMMISSION).run()
        trade_open_price = SHORT_DATA['Open'].iloc[ORDER_BAR]
        self.assertEqual(stats['_trades']['EntryPrice'].iloc[0], trade_open_price * (1 + SPREAD))
        self.assertEqual(stats['_equity_curve']['Equity'].iloc[2:4].round(2).tolist(),
                         [9685.31, 9749.33])

        stats = Backtest(SHORT_DATA, S, cash=CASH, commission=(100, COMMISSION)).run()
        self.assertEqual(stats['_equity_curve']['Equity'].iloc[2:4].round(2).tolist(),
                         [9784.50, 9718.69])

        commission_func = lambda size, price: size * price * COMMISSION  # noqa: E731
        stats = Backtest(SHORT_DATA, S, cash=CASH, commission=commission_func).run()
        self.assertEqual(stats['_equity_curve']['Equity'].iloc[2:4].round(2).tolist(),
                         [9781.28, 9846.04])

    def test_commissions(self):
        class S(_S):
            def next(self):
                if len(self.data) == 2:
                    self.buy(size=SIZE, tp=3)

        FIXED_COMMISSION, COMMISSION = 10, .01
        CASH, SIZE, PRICE_ENTRY, PRICE_EXIT = 5000, 100, 1, 4
        arr = np.r_[1, PRICE_ENTRY, 1, 2, PRICE_EXIT, 1, 2]
        df = pd.DataFrame({'Open': arr, 'High': arr, 'Low': arr, 'Close': arr})
        with self.assertWarnsRegex(UserWarning, 'index is not datetime'):
            stats = Backtest(df, S, cash=CASH, commission=(FIXED_COMMISSION, COMMISSION)).run()
        EXPECTED_PAID_COMMISSION = (
            FIXED_COMMISSION + COMMISSION * SIZE * PRICE_ENTRY +
            FIXED_COMMISSION + COMMISSION * SIZE * PRICE_EXIT)
        self.assertEqual(stats['Commissions [$]'], EXPECTED_PAID_COMMISSION)
        self.assertEqual(stats._trades['Commission'][0], EXPECTED_PAID_COMMISSION)
        self.assertEqual(
            stats['Equity Final [$]'],
            CASH + (PRICE_EXIT - PRICE_ENTRY) * SIZE - EXPECTED_PAID_COMMISSION)

    def test_dont_overwrite_data(self):
        df = EURUSD.copy()
        bt = Backtest(df, SmaCross)
        bt.run()
        bt.optimize(fast=4, slow=[6, 8])
        bt.plot(plot_drawdown=True, open_browser=False)
        self.assertTrue(df.equals(EURUSD))

    def test_strategy_abstract(self):
        class MyStrategy(Strategy):
            pass

        self.assertRaises(TypeError, MyStrategy, None, None)

    def test_strategy_str(self):
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        self.assertEqual(str(bt.run()._strategy), SmaCross.__name__)
        self.assertEqual(str(bt.run(fast=11)._strategy), SmaCross.__name__ + '(fast=11)')

    def test_compute_drawdown(self):
        dd = pd.Series([0, 1, 7, 0, 4, 0, 0])
        durations, peaks = compute_drawdown_duration_peaks(dd)
        np.testing.assert_array_equal(durations, pd.Series([3, 2], index=[3, 5]).reindex(dd.index))
        np.testing.assert_array_equal(peaks, pd.Series([7, 4], index=[3, 5]).reindex(dd.index))

    def test_compute_stats(self):
        stats = Backtest(GOOG, SmaCross, finalize_trades=True).run()
        expected = pd.Series({
                # NOTE: These values are also used on the website!  # noqa: E126
                '# Trades': 66,
                'Avg. Drawdown Duration': pd.Timedelta('41 days 00:00:00'),
                'Avg. Drawdown [%]': -5.925851581948801,
                'Avg. Trade Duration': pd.Timedelta('46 days 00:00:00'),
                'Avg. Trade [%]': 2.531715975158555,
                'Best Trade [%]': 53.59595229490424,
                'Buy & Hold Return [%]': 522.0601851851852,
                'Calmar Ratio': 0.44166409202994605,
                'Duration': pd.Timedelta('3116 days 00:00:00'),
                'End': pd.Timestamp('2013-03-01 00:00:00'),
                'Equity Final [$]': 51422.98999999996,
                'Equity Peak [$]': 75787.44,
                'Expectancy [%]': 3.2748078066748834,
                'Exposure Time [%]': 96.74115456238361,
                'Max. Drawdown Duration': pd.Timedelta('584 days 00:00:00'),
                'Max. Drawdown [%]': -47.98012705007589,
                'Max. Trade Duration': pd.Timedelta('183 days 00:00:00'),
                'Profit Factor': 2.167945974262033,
                'Return (Ann.) [%]': 21.191099249053224,
                'Return [%]': 414.2298999999996,
                'Volatility (Ann.) [%]': 36.49716090702389,
                'CAGR [%]': 21.160245705962623,
                'SQN': 1.0766187356697705,
                'Kelly Criterion': 0.1518705127029717,
                'Sharpe Ratio': 0.5806232244485349,
                'Sortino Ratio': 1.0853434352488662,
                'Start': pd.Timestamp('2004-08-19 00:00:00'),
                'Win Rate [%]': 46.96969696969697,
                'Worst Trade [%]': -18.39887353835481,
                'Alpha [%]': 394.37391142027462,
                'Beta': 0.03803390709192,
        })

        def almost_equal(a, b):
            try:
                return np.isclose(a, b, rtol=1.e-8)
            except TypeError:
                return a == b

        diff = {key: print(key) or value  # noqa: T201
                for key, value in stats.filter(regex='^[^_]').items()
                if not almost_equal(value, expected[key])}
        self.assertDictEqual(diff, {})

        self.assertSequenceEqual(
            sorted(stats['_equity_curve'].columns),
            sorted(['Equity', 'DrawdownPct', 'DrawdownDuration']))

        self.assertEqual(len(stats['_trades']), 66)

        indicator_columns = [
            f'{entry}_SMA(C,{n})'
            for entry in ('Entry', 'Exit')
            for n in (SmaCross.fast, SmaCross.slow)]
        self.assertSequenceEqual(
            sorted(stats['_trades'].columns),
            sorted(['Size', 'EntryBar', 'ExitBar', 'EntryPrice', 'ExitPrice',
                    'SL', 'TP', 'PnL', 'ReturnPct', 'EntryTime', 'ExitTime',
                    'Duration', 'Tag', 'Commission',
                    *indicator_columns]))

    def test_compute_stats_bordercase(self):

        class SingleTrade(Strategy):
            def init(self):
                self._done = False

            def next(self):
                if not self._done:
                    self.buy()
                    self._done = True
                if self.position:
                    self.position.close()

        class SinglePosition(_S):
            def next(self):
                if not self.position:
                    self.buy()

        class NoTrade(_S):
            def next(self):
                pass

        for strategy in (SmaCross,
                         SingleTrade,
                         SinglePosition,
                         NoTrade):
            with self.subTest(strategy=strategy.__name__):
                stats = Backtest(GOOG.iloc[:100], strategy).run()

                self.assertFalse(np.isnan(stats['Equity Final [$]']))
                self.assertFalse(stats['_equity_curve']['Equity'].isnull().any())
                self.assertEqual(stats['_strategy'].__class__, strategy)

    def test_trade_enter_hit_sl_on_same_day(self):
        the_day = pd.Timestamp("2012-10-17 00:00:00")

        class S(_S):
            def next(self):
                if self.data.index[-1] == the_day:
                    self.buy(sl=720)

        self.assertEqual(Backtest(GOOG, S).run()._trades.iloc[0].ExitPrice, 720)

        class S(_S):
            def next(self):
                if self.data.index[-1] == the_day:
                    self.buy(stop=758, sl=720)

        with self.assertWarns(UserWarning):
            self.assertEqual(Backtest(GOOG, S).run()._trades.iloc[0].ExitPrice, 705.58)

    def test_stop_price_between_sl_tp(self):
        class S(_S):
            def next(self):
                if self.data.index[-1] == pd.Timestamp("2004-09-09 00:00:00"):
                    self.buy(stop=104, sl=103, tp=110)

        with self.assertWarns(UserWarning):
            self.assertEqual(Backtest(GOOG, S).run()._trades.iloc[0].EntryPrice, 104)

    def test_position_close_portion(self):
        class SmaCross(Strategy):
            def init(self):
                self.sma1 = self.I(SMA, self.data.Close, 10)
                self.sma2 = self.I(SMA, self.data.Close, 20)

            def next(self):
                if not self.position and crossover(self.sma1, self.sma2):
                    self.buy(size=10)
                if self.position and crossover(self.sma2, self.sma1):
                    self.position.close(portion=.5)

        bt = Backtest(GOOG, SmaCross, spread=.002)
        stats = bt.run()
        trades = stats._trades.sort_values('ExitBar')

        # Each close(.5) closes round(remaining * .5) units, at least one: 10 -> 5, 2, 2, 1
        remaining, expected = 10, []
        while remaining:
            expected.append(max(1, round(remaining * .5)))
            remaining -= expected[-1]
        self.assertListEqual(expected, [5, 2, 2, 1])

        self.assertEqual(stats['# Trades'], 47)
        for entry_bar, group in trades.groupby('EntryBar'):
            sizes = group.Size.tolist()
            self.assertEqual(sum(sizes), 10, 'every unit is closed exactly once')
            if group.ExitBar.iloc[-1] < len(GOOG) - 1:
                self.assertListEqual(sizes, expected)
            else:  # finalize_trades closes whatever remains at the end
                self.assertListEqual(sizes[:-1], expected[:len(sizes) - 1])
            # Every partial close keeps the original entry price, including the spread
            np.testing.assert_allclose(group.EntryPrice, GOOG.Open.iloc[entry_bar] * 1.002)

    def test_close_orders_from_last_strategy_iteration(self):
        class S(_S):
            def next(self):
                if not self.position:
                    self.buy()
                elif len(self.data) == len(SHORT_DATA):
                    self.position.close()

        with self.assertWarnsRegex(UserWarning, 'finalize_trades'):
            self.assertTrue(Backtest(SHORT_DATA, S, finalize_trades=False).run()._trades.empty)
        self.assertFalse(Backtest(SHORT_DATA, S, finalize_trades=True).run()._trades.empty)

    def test_check_adjusted_price_when_placing_order(self):
        class S(_S):
            def next(self):
                self.buy(tp=self.data.Close * 1.01)

        self.assertRaises(ValueError, Backtest(SHORT_DATA, S, spread=.02).run)


class TestStrategy(TestCase):
    @staticmethod
    def _Backtest(strategy_coroutine, data=SHORT_DATA, **kwargs):
        class S(Strategy):
            def init(self):
                self.step = strategy_coroutine(self)

            def next(self):
                try_(self.step.__next__, None, StopIteration)

        return Backtest(data, S, **kwargs)

    def test_position(self):
        def coroutine(self):
            yield self.buy()

            assert self.position
            assert self.position.is_long
            assert not self.position.is_short
            assert self.position.size > 0
            assert self.position.pl
            assert self.position.pl_pct

            yield self.position.close()

            assert not self.position
            assert not self.position.is_long
            assert not self.position.is_short
            assert not self.position.size
            assert not self.position.pl
            assert not self.position.pl_pct

        self._Backtest(coroutine).run()

    def test_broker_hedging(self):
        def coroutine(self):
            yield self.buy(size=2)

            assert len(self.trades) == 1
            yield self.sell(size=1)

            assert len(self.trades) == 2

        self._Backtest(coroutine, hedging=True).run()

    def test_broker_exclusive_orders(self):
        def coroutine(self):
            yield self.buy(size=2)

            assert len(self.trades) == 1
            yield self.sell(size=3)

            assert len(self.trades) == 1
            assert self.trades[0].size == -3

        self._Backtest(coroutine, exclusive_orders=True).run()

    def test_trade_multiple_close(self):
        def coroutine(self):
            yield self.buy()

            assert self.trades
            self.trades[-1].close(1)
            self.trades[-1].close(.1)
            yield

        self._Backtest(coroutine).run()

    def test_close_trade_leaves_needsize_0(self):
        def coroutine(self):
            self.buy(size=1)
            self.buy(size=1)
            yield
            if self.position:
                self.sell(size=1)

        self._Backtest(coroutine).run()

    def test_stop_limit_order_price_is_stop_price(self):
        def coroutine(self):
            self.buy(stop=112, limit=113, size=1)
            self.sell(stop=107, limit=105, size=1)
            yield

        stats = self._Backtest(coroutine).run()
        self.assertListEqual(stats._trades.filter(like='Price').stack().tolist(), [112, 107])

    @staticmethod
    def _run_indicator(func, **kwargs):
        class S(Strategy):
            def init(self):
                self.I(func, **kwargs)

            def next(self):
                pass

        return Backtest(SHORT_DATA, S).run()

    def test_indicator_error_is_reraised(self):
        def failing():
            raise ZeroDivisionError('boom')

        with self.assertRaisesRegex(RuntimeError, 'Indicator "failing" error') as cm:
            self._run_indicator(failing)
        self.assertIsInstance(cm.exception.__cause__, ZeroDivisionError)
        self.assertEqual(str(cm.exception.__cause__), 'boom')

    def test_indicator_returns_dataframe(self):
        stats = self._run_indicator(lambda: SHORT_DATA[['High', 'Low']], name=['Upper', 'Lower'])
        indicator, = stats._strategy._indicators
        self.assertIsInstance(indicator, _Indicator)
        self.assertEqual(indicator.name, ['Upper', 'Lower'])
        # One row per column. Only a frame with as many columns as bars could tell
        # the DataFrame branch in `Strategy.I` apart from the transposing of
        # bars-by-columns arrays that follows it
        np.testing.assert_array_equal(indicator, [SHORT_DATA.High, SHORT_DATA.Low])

    def test_indicator_invalid_return_value(self):
        n = len(SHORT_DATA)
        for value, described in ((None, 'shape: , returned value: None)'),
                                 (1.5, 'shape: (), returned value: 1.5)'),
                                 (np.arange(n - 1), f'shape: ({n - 1},), returned value: ['),
                                 (np.arange(n + 1), f'shape: ({n + 1},), returned value: ['),
                                 (np.zeros((2, n - 1)), f'shape: (2, {n - 1}), returned value: ['),
                                 (np.zeros((2, 2, n)), f'shape: (2, 2, {n}), returned value: [')):
            with self.subTest(described=described):
                with self.assertRaises(ValueError) as cm:
                    self._run_indicator(lambda: value, name='ind')
                self.assertIn('Indicators must return', str(cm.exception))
                self.assertIn(f'(data shape: ({n},); indicator "ind" {described}', str(cm.exception))

    def test_autoclose_trades_on_finish(self):
        def coroutine(self):
            yield self.buy()

        stats = self._Backtest(coroutine, finalize_trades=True).run()
        self.assertEqual(len(stats._trades), 1)

    def test_order_tag(self):
        def coroutine(self):
            yield self.buy(size=2, tag=1)
            yield self.sell(size=1, tag='s')
            yield self.sell(size=1)

            yield self.buy(tag=2)
            yield self.position.close()

        stats = self._Backtest(coroutine).run()
        self.assertEqual(list(stats._trades.Tag), [1, 1, 2])

    def test_short_order_requires_tp_below_price_below_sl(self):
        # Coverage gap 793->794 (#29): only the long-side check was tested
        def run(**multipliers):
            def coroutine(self):
                close = self.data.Close[-1]
                yield self.sell(size=1, **{k: close * v for k, v in multipliers.items()})

            return self._Backtest(coroutine).run()

        for multipliers in (dict(sl=.9), dict(tp=1.1),
                            dict(sl=1), dict(tp=1),  # Boundary: price must be strictly between
                            dict(limit=1.2, sl=1.1), dict(limit=.8, tp=.9)):
            with self.subTest(**multipliers), \
                    self.assertRaisesRegex(ValueError, 'Short orders require'):
                run(**multipliers)

        stats = run(tp=.9, sl=1.1)
        close = SHORT_DATA.Close.iloc[1]  # Close seen by the first next() call
        self.assertEqual(stats._trades.Size.iloc[0], -1)
        self.assertAlmostEqual(stats._trades.SL.iloc[0], close * 1.1)
        self.assertAlmostEqual(stats._trades.TP.iloc[0], close * .9)

    def test_exclusive_orders_cancel_pending_orders_but_keep_contingent_ones(self):
        # Coverage gaps 804->805, 805->804, 805->806 (#29)
        def coroutine(self):
            close = self.data.Close[-1]
            yield self.buy(size=1, sl=close * .5, tp=close * 2)

            trade = self.trades[0]
            sl_order, tp_order = trade._sl_order, trade._tp_order
            pending = self.buy(size=1, limit=close * .5)
            assert pending in self.orders
            new = self.sell(size=1, limit=close * 2)

            assert pending not in self.orders, 'pending non-contingent order must be canceled'
            assert sl_order in self.orders and tp_order in self.orders
            assert trade.sl == close * .5 and trade.tp == close * 2
            assert self.orders[-1] is new
            yield

            # The trade is closed at market; its SL/TP orders are canceled along with it
            assert not self.trades and len(self.closed_trades) == 1
            assert self.orders == (new,)

        stats = self._Backtest(coroutine, exclusive_orders=True).run()
        self.assertEqual(stats['# Trades'], 1)
        self.assertEqual(stats._trades.EntryPrice.iloc[0], SHORT_DATA.Open.iloc[2])
        self.assertEqual(stats._trades.ExitPrice.iloc[0], SHORT_DATA.Open.iloc[3])

    def test_relative_size_order_canceled_when_not_enough_for_one_unit(self):
        # Coverage gap 972->973 (#29); boundary between one unit and none
        cash = 10_000
        fill_price = SHORT_DATA.Open.iloc[2]  # An order from the first next() fills at the next open

        def run(size):
            def coroutine(self):
                order = self.buy(size=size)
                yield
                assert order not in self.orders, 'order must be filled or canceled, not left pending'

            return self._Backtest(coroutine, cash=cash).run()

        stats = run(fill_price / cash * 1.001)
        self.assertEqual(stats['# Trades'], 1)
        self.assertEqual(stats._trades.Size.iloc[0], 1)

        with self.assertWarnsRegex(UserWarning, 'relative-sized order due to insufficient margin'):
            stats = run(fill_price / cash * .999)
        self.assertEqual(stats['# Trades'], 0)
        self.assertEqual(stats['Equity Final [$]'], cash)

    def test_setting_trade_sl_tp_to_none_cancels_contingent_orders(self):
        # Coverage gap 720->exit (#29)
        sl = SHORT_DATA.Close.iloc[1] * .99
        self.assertLess(SHORT_DATA.Low.iloc[3], sl, 'SL would trigger on bar 3 unless canceled')

        def coroutine(self):
            close = self.data.Close[-1]
            yield self.buy(size=1, sl=close * .99, tp=close * 2)

            trade = self.trades[0]
            sl_order, tp_order = trade._sl_order, trade._tp_order
            trade.sl = None
            assert trade.sl is None and sl_order not in self.orders
            assert self.orders == (tp_order,), 'no replacement order may be created'
            trade.tp = None
            assert trade.tp is None and not self.orders
            yield

            assert self.trades == (trade,) and not self.closed_trades

        stats = self._Backtest(coroutine).run()
        self.assertEqual(stats['# Trades'], 1)
        self.assertEqual(stats._trades.ExitBar.iloc[0], len(SHORT_DATA) - 1)


FLAT_BAR = (100, 101, 99, 100)


def _bars(*rows):
    """OHLC data with a daily index. The first `next()` call sees bars 0 and 1."""
    return pd.DataFrame(rows, columns=['Open', 'High', 'Low', 'Close'], dtype=float,
                        index=pd.date_range('2024-01-01', periods=len(rows)))


def _run_script(data, script, **kwargs):
    """Run `script[i](strategy)` in `next()` on bar `i`; results are kept in `strategy.seen[i]`."""
    class Script(Strategy):
        def init(self):
            self.seen = {}

        def next(self):
            i = len(self.data) - 1
            if i in script:
                self.seen[i] = script[i](self)

    return Backtest(data, Script, **kwargs).run()


def _order_view(strategy):
    return tuple((order.size, order.stop, order.limit, order.tag) for order in strategy.orders)


class TestPartitionsAndBoundaries(TestCase):
    """Equivalence classes (section 3) and boundary values (section 4) of doc/test-strategy.md.

    The expected values are written out from the Python v0.6.6 order-processing rules, so each
    test records the oracle behavior the native engine must reproduce (#77).
    """

    def assertEntries(self, stats, *expected):  # noqa: N802
        trades = stats._trades
        self.assertEqual(list(zip(trades.EntryBar, trades.EntryPrice)), list(expected))

    def assertExits(self, stats, *expected):  # noqa: N802
        trades = stats._trades
        self.assertEqual(list(zip(trades.ExitBar, trades.ExitPrice)), list(expected))

    # Section 3.1: order parameters

    def test_limit_entry_fills_at_limit_or_better_open(self):
        for name, order, bar, expected in (
            ('long touch', dict(limit=98), (100, 101, 97, 99), 98),
            ('long gap', dict(limit=98), (96, 97, 95, 96), 96),
            ('short touch', dict(limit=102, short=True), (100, 103, 99, 101), 102),
            ('short gap', dict(limit=102, short=True), (104, 105, 103, 104), 104),
        ):
            with self.subTest(name):
                place = (lambda s, o=dict(order): (s.sell if o.pop('short', False) else s.buy)(size=1, **o))
                stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, bar, FLAT_BAR), {1: place})
                self.assertEntries(stats, (2, expected))

    def test_limit_entry_stays_pending_until_touched(self):
        stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, FLAT_BAR, (100, 101, 97, 99)), {
            1: lambda s: s.buy(size=1, limit=98),
            2: _order_view,
        })
        self.assertEqual(stats._strategy.seen[2], ((1, None, 98, None),))
        self.assertEntries(stats, (3, 98))

    def test_zero_prices_mean_unset(self):
        # R14: `limit=0`, `stop=0`, `sl=0` and `tp=0` are falsy, so this is a plain market order
        stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, (102, 103, 101, 102), FLAT_BAR), {
            1: lambda s: (lambda o: (o.limit, o.stop, o.sl, o.tp))(
                s.buy(size=1, limit=0, stop=0, sl=0, tp=0)),
            2: lambda s: (s.trades[0].sl, s.trades[0].tp, s.orders),
        })
        self.assertEqual(stats._strategy.seen[1], (0, 0, 0, 0))
        self.assertEqual(stats._strategy.seen[2], (None, None, ()))
        self.assertEntries(stats, (2, 102))
        self.assertTrue(stats._trades[['SL', 'TP']].isna().all(axis=None))

    def test_invalid_size_raises(self):
        for side in ('buy', 'sell'):
            for size in (0, -1, -.5, 1.5):
                with self.subTest(side=side, size=size), \
                        self.assertRaisesRegex(AssertionError, 'size must be a positive fraction'):
                    _run_script(SHORT_DATA, {1: lambda s, side=side, size=size: getattr(s, side)(size=size)})

    def test_long_sl_tp_equal_to_reference_price_raises(self):
        # B6 for long orders; short orders are in test_short_order_requires_tp_below_price_below_sl
        for prices in (dict(sl=100), dict(tp=100), dict(sl=99, tp=100), dict(sl=100, tp=101)):
            with self.subTest(**prices), self.assertRaisesRegex(ValueError, 'Long orders require'):
                _run_script(_bars(*[FLAT_BAR] * 4), {1: lambda s, p=prices: s.buy(size=1, limit=100, **p)})
        # Flat bars at 100: the SL and TP are just outside the fill bar, so there's no warning
        stats = _run_script(_bars(*[(100,) * 4] * 4),
                            {1: lambda s: s.buy(size=1, limit=100, sl=99.99, tp=100.01)})
        self.assertEqual(stats._trades[['SL', 'TP']].values.tolist(), [[99.99, 100.01]])

    def test_sl_tp_error_messages_show_the_reference_price(self):
        # The reference price is the limit, else the stop, else the current close with spread
        for place, message in (
            (lambda s: s.buy(size=1, limit=99, sl=99), 'Long orders require: SL (99.0) < LIMIT (99.0) < TP (None)'),
            (lambda s: s.buy(size=1, sl=100), 'Long orders require: SL (100.0) < LIMIT (100.0) < TP (None)'),
            (lambda s: s.sell(size=1, limit=101, sl=101),
             'Short orders require: TP (None) < LIMIT (101.0) < SL (101.0)'),
            (lambda s: s.sell(size=1, tp=100), 'Short orders require: TP (100.0) < LIMIT (100.0) < SL (None)'),
        ):
            with self.subTest(message), self.assertRaisesRegex(ValueError, f'^{re.escape(message)}$'):
                _run_script(_bars(*[FLAT_BAR] * 4), {1: place})

    def test_invalid_trade_sl_tp_raises(self):
        # B19: 0 and infinity are outside 0 < price < inf
        for attr in ('sl', 'tp'):
            for price in (0, -1, np.inf):
                with self.subTest(attr=attr, price=price), \
                        self.assertRaisesRegex(AssertionError, 'Make sure 0 < price < inf'):
                    _run_script(SHORT_DATA, {1: lambda s: s.buy(size=1),
                                             2: lambda s, a=attr, p=price: setattr(s.trades[0], a, p)})

    def test_contingent_and_close_orders_carry_the_trade_tag(self):
        # R15: SL/TP orders and the order placed by Trade.close() keep the trade's tag
        stats = _run_script(_bars(*[FLAT_BAR] * 5), {
            1: lambda s: s.buy(size=2, sl=90, tp=120, tag='T'),
            2: lambda s: (s.trades[0].close(.5), _order_view(s))[1],
        })
        self.assertEqual(stats._strategy.seen[2], ((-1, None, None, 'T'),   # Trade.close() goes first
                                                   (-2, 90, None, 'T'),    # SL
                                                   (-2, None, 120, 'T')))  # TP
        self.assertEqual(stats._trades.Tag.tolist(), ['T', 'T'])

    # Section 3.2: state when an order is processed

    def test_sl_set_after_a_close_order_goes_in_front_of_it(self):
        # SL orders are inserted at the very front of the queue, even ahead of a pending
        # Trade.close() order, so a touched SL wins over the close at the open
        stats = _run_script(_bars(*[FLAT_BAR] * 3, (100, 101, 94, 100), FLAT_BAR), {
            1: lambda s: s.buy(size=1),
            2: lambda s: (s.trades[0].close(), setattr(s.trades[0], 'sl', 95), _order_view(s))[2],
        })
        self.assertEqual(stats._strategy.seen[2], ((-1, 95, None, None), (-1, None, None, None)))
        self.assertExits(stats, (3, 95))

    def test_partial_close_shrinks_sl_tp_orders(self):
        # R12: after closing half of a trade with SL/TP, both orders cover the remaining size
        stats = _run_script(_bars(*[FLAT_BAR] * 4, (95, 96, 89, 90), FLAT_BAR), {
            1: lambda s: s.buy(size=10, sl=90, tp=120),
            2: lambda s: s.trades[0].close(.5),
            3: lambda s: (s.trades[0].size, _order_view(s)),
        })
        self.assertEqual(stats._strategy.seen[3], (5, ((-5, 90, None, None), (-5, None, 120, None))))
        self.assertEqual(stats._trades.Size.tolist(), [5, 5])
        self.assertExits(stats, (3, 100), (4, 90))
        # The closed copy is made without SL/TP orders, so only the remaining trade has an SL
        self.assertEqual(stats._trades.SL.fillna(0).tolist(), [0, 90])

    def test_other_orders_still_processed_after_one_is_skipped_or_canceled(self):
        # An order that is canceled, not triggered, or rejected for margin must not stop the queue
        cases = (
            ('canceled', lambda s: s.buy(size=1, tag='x').cancel(), None),
            ('limit not touched', lambda s: s.buy(size=1, limit=50, tag='x'), None),
            ('stop not touched', lambda s: s.buy(size=1, stop=150, tag='x'), None),
            ('relative size below one unit', lambda s: s.buy(size=1e-6, tag='x'),
             'relative-sized order due to insufficient margin'),
            ('insufficient margin', lambda s: s.buy(size=1000, tag='x'),
             'canceled the order due to insufficient margin'),
        )
        for name, first, warning in cases:
            with self.subTest(name):
                script = {1: lambda s, first=first: (first(s), s.buy(size=1, tag='filled'))}
                if warning:
                    with self.assertWarnsRegex(UserWarning, warning):
                        stats = _run_script(_bars(*[FLAT_BAR] * 4), script)
                else:
                    stats = _run_script(_bars(*[FLAT_BAR] * 4), script)
                self.assertEqual(stats._trades.Tag.tolist(), ['filled'])
                self.assertEntries(stats, (2, 100))

    # Section 3.3: engine settings and data

    def test_no_next_call_when_data_ends_before_start(self):
        class S(Strategy):
            calls = 0

            def init(self):
                self.sma = self.I(SMA, self.data.Close, 5)

            def next(self):
                type(self).calls += 1

        for n_bars in (1, 5):
            with self.subTest(n_bars=n_bars):
                stats = Backtest(GOOG.iloc[:n_bars], S).run()
                self.assertEqual(S.calls, 0)
                self.assertEqual(stats['# Trades'], 0)
                self.assertEqual(stats['Equity Final [$]'], 10_000)

    # Section 4: boundary values

    def test_b1_stop_triggers_when_high_or_low_equals_stop(self):
        for name, place, bar, expected in (
            ('long', lambda s: s.buy(size=1, stop=105), (100, 105, 99, 104), 105),
            ('short', lambda s: s.sell(size=1, stop=95), (100, 101, 95, 96), 95),
        ):
            with self.subTest(name):
                stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, bar, FLAT_BAR), {1: place})
                self.assertEntries(stats, (2, expected))

    def test_b2_limit_triggers_when_low_or_high_equals_limit(self):
        for name, place, bar, expected in (
            ('long', lambda s: s.buy(size=1, limit=95), (100, 101, 95, 96), 95),
            ('short', lambda s: s.sell(size=1, limit=105), (100, 105, 99, 104), 105),
        ):
            with self.subTest(name):
                stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, bar, FLAT_BAR), {1: place})
                self.assertEntries(stats, (2, expected))

    def test_b3_limit_equal_to_stop_waits_for_another_pass(self):
        # Both prices are touched on bar 2. The limit counts as touched before the stop, so the
        # first pass only clears the stop and leaves a plain limit order.
        data = _bars(FLAT_BAR, FLAT_BAR, (100, 106, 104, 105), FLAT_BAR)
        for name, extra, entry in (
            # Without a rerun, the limit order is first processed again on bar 3
            ('no rerun', lambda s: None, (3, 100)),
            # A market order with an SL reruns the queue on bar 2. The plain limit order then
            # fills at min(open, limit), the open of 100, below the bar's low of 104.
            ('rerun', lambda s: s.buy(size=1, sl=90, tag='rerun'), (2, 100)),
        ):
            with self.subTest(name):
                stats = _run_script(data, {
                    1: lambda s, extra=extra: (s.buy(size=1, stop=105, limit=105, tag='stop-limit'), extra(s)),
                    2: _order_view,
                })
                trades = stats._trades.set_index('Tag')
                self.assertEqual(tuple(trades.loc['stop-limit', ['EntryBar', 'EntryPrice']]), entry)
                if name == 'no rerun':
                    self.assertEqual(stats._strategy.seen[2], ((1, None, 105, 'stop-limit'),))

        stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, (100, 96, 94, 95), FLAT_BAR), {
            1: lambda s: s.sell(size=1, stop=95, limit=95),
            2: _order_view,
        })
        self.assertEqual(stats._strategy.seen[2], ((-1, None, 95, None),))
        self.assertEntries(stats, (3, 100))

    def test_b4_bracket_order_exits_at_sl_when_sl_and_tp_are_in_range(self):
        # The SL order is queued in front of the TP order, so the pessimistic exit wins
        for name, place, expected in (
            ('long', lambda s: s.buy(size=1, sl=95, tp=105), 95),
            ('short', lambda s: s.sell(size=1, sl=105, tp=95), 105),
        ):
            with self.subTest(name):
                stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, (100, 106, 94, 100), FLAT_BAR), {1: place})
                self.assertEntries(stats, (2, 100))
                self.assertExits(stats, (2, expected))

    def test_b5_stop_entry_rerun_when_tp_equals_high(self):
        # Stop and TP move the same way, so a TP at the bar's high fills on the same bar
        for name, place, bar, entry, exit in (
            ('long', lambda s: s.buy(size=1, stop=103, tp=107), (100, 107, 99, 104), 103, 107),
            ('short', lambda s: s.sell(size=1, stop=97, tp=93), (100, 101, 93, 96), 97, 93),
        ):
            with self.subTest(name), warnings.catch_warnings():
                warnings.simplefilter('error', UserWarning)
                stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, bar, FLAT_BAR), {1: place})
                self.assertEntries(stats, (2, entry))
                self.assertExits(stats, (2, exit))

    def test_b5_stop_entry_with_sl_at_the_bar_edge_warns_and_waits(self):
        # An SL at the bar's low (long) or high (short) makes the same-bar rerun ambiguous:
        # warn and wait for bar 3
        message = (
            "(2024-01-03 00:00:00) A contingent SL/TP order would execute in the same bar its parent "
            "stop/limit order was turned into a trade. Since we can't assert the precise intra-candle "
            "price movement, the affected SL/TP order will instead be executed on the next (matching) "
            "price/bar, making the result (of this trade) somewhat dubious. "
            "See https://github.com/kernc/backtesting.py/issues/119")
        for name, place, bars, entry, exit in (
            ('long', lambda s: s.buy(size=1, stop=103, sl=99, tp=107),
             [(100, 107, 99, 104), (104, 105, 98, 100)], 103, 99),
            ('short', lambda s: s.sell(size=1, stop=97, sl=101, tp=93),
             [(100, 101, 93, 96), (96, 102, 95, 100)], 97, 101),
        ):
            with self.subTest(name):
                with self.assertWarns(UserWarning) as cm:
                    stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, *bars, FLAT_BAR), {1: place})
                self.assertEqual(str(cm.warning), message)
                self.assertEntries(stats, (2, entry))
                self.assertExits(stats, (3, exit))

    def test_b5_limit_entry_warns_when_sl_or_tp_is_at_the_bar_edge(self):
        # Either end of [low, high] counts as within the bar
        for name, place, bar, entry in (
            ('long, sl at low', lambda s: s.buy(size=1, limit=100, sl=95), (102, 104, 95, 101), 100),
            ('long, tp at high', lambda s: s.buy(size=1, limit=100, tp=104), (102, 104, 95, 101), 100),
            ('long, sl at high', lambda s: s.buy(size=1, limit=100, sl=96), (95, 96, 94, 95), 95),
            ('short, tp at low', lambda s: s.sell(size=1, limit=100, tp=95), (99, 101, 95, 98), 100),
        ):
            with self.subTest(name):
                with self.assertWarnsRegex(UserWarning, 'A contingent SL/TP order would execute'):
                    stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, bar, FLAT_BAR), {1: place})
                self.assertEntries(stats, (2, entry))
                self.assertExits(stats, (3, 100))  # Closed by finalize_trades on the last bar

        data = _bars(FLAT_BAR, FLAT_BAR, (102, 104, 95, 101), FLAT_BAR)

        # Just outside the bar: no warning, and the trade stays open
        for name, prices in (('sl below low', dict(sl=94.99)), ('tp above high', dict(tp=104.01))):
            with self.subTest(name), warnings.catch_warnings():
                warnings.simplefilter('error', UserWarning)
                stats = _run_script(data, {1: lambda s, p=prices: s.buy(size=1, limit=100, **p)})
                self.assertExits(stats, (3, 100))

    def test_b8_relative_size_uses_floor_division(self):
        # 10_000 * .0001 == 1.0 and 1.0 / .1 == 10.0, but 1.0 // .1 == 9.0:
        # Python floors the exact quotient of the two doubles, which is just below 10
        price = .1
        stats = _run_script(_bars(*[(price,) * 4] * 4), {1: lambda s: s.buy(size=.0001)})
        self.assertEqual(stats._trades.Size.tolist(), [9])

    def test_b10_equity_exactly_zero_is_bankruptcy(self):
        # margin=.5 doubles the position: 2 units at 100 on 100 cash. Equity is
        # 100 + 2 * (close - 100), exactly 0 at a close of 50.
        data = _bars(*[(100,) * 4] * 3, (100, 100, 50, 50), (100,) * 4)
        stats = _run_script(data, {1: lambda s: s.buy(size=2)}, cash=100, margin=.5)
        self.assertEqual(stats['Equity Final [$]'], 0)
        self.assertExits(stats, (3, 50))
        self.assertEqual(stats._equity_curve.Equity.tolist(), [100, 100, 100, 0, 0])

        # At a close of 50.25, equity is .5: still positive, so the backtest goes on
        data = _bars(*[(100,) * 4] * 3, (100, 100, 50.25, 50.25), (50.25,) * 4)
        stats = _run_script(data, {1: lambda s: s.buy(size=2)}, cash=100, margin=.5)
        self.assertEqual(stats._equity_curve.Equity.tolist(), [100, 100, 100, .5, .5])
        self.assertExits(stats, (4, 50.25))

    def test_b11_closing_half_of_two_units_closes_one(self):
        # max(1, round(2 * .5)) == 1
        stats = _run_script(_bars(*[FLAT_BAR] * 5), {
            1: lambda s: s.buy(size=2),
            2: lambda s: s.trades[0].close(.5),
        })
        self.assertEqual(stats._trades.Size.tolist(), [1, 1])
        self.assertExits(stats, (3, 100), (4, 100))

    def test_b12_portion_outside_zero_to_one_raises(self):
        for close in (lambda s: s.trades[0].close(0), lambda s: s.trades[0].close(1.5),
                      lambda s: s.position.close(0), lambda s: s.position.close(1.01)):
            with self.subTest(), \
                    self.assertRaisesRegex(AssertionError, '^portion must be a fraction between 0 and 1$'):
                _run_script(SHORT_DATA, {1: lambda s: s.buy(size=1), 2: close})

    def test_b13_cash_and_margin_bounds(self):
        # The checks run when run() creates the broker, not in Backtest()
        for kwargs, message in ((dict(cash=0), 'cash should be > 0'),
                                (dict(cash=-1), 'cash should be > 0'),
                                (dict(margin=0), 'margin should be between 0 and 1'),
                                (dict(margin=1.01), 'margin should be between 0 and 1')):
            with self.subTest(**kwargs):
                with warnings.catch_warnings():
                    # Backtest() also warns that prices are larger than a cash of 0 or less
                    warnings.simplefilter('ignore', UserWarning)
                    bt = Backtest(SHORT_DATA, SmaCross, **kwargs)
                with self.assertRaisesRegex(AssertionError, message):
                    bt.run()
        for margin in (1, 1e-6):
            with self.subTest(margin=margin):
                stats = _run_script(_bars(*[FLAT_BAR] * 4), {1: lambda s: s.buy(size=1)}, margin=margin)
                self.assertEntries(stats, (2, 100))
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)  # Prices are larger than the cash
            stats = _run_script(_bars(*[FLAT_BAR] * 4), {}, cash=.5)
        self.assertEqual(stats['Equity Final [$]'], .5)

    def test_b14_first_next_call_follows_indicator_warmup(self):
        # SMA(5) has 4 leading NaNs, so next() starts on bar 1 + 4 with two valid values
        class S(Strategy):
            def init(self):
                self.sma = self.I(SMA, self.data.Close, 5)
                self.first = None

            def next(self):
                if self.first is None:
                    self.first = len(self.data) - 1, np.isnan(self.sma[-2])

        stats = Backtest(SHORT_DATA, S).run()
        self.assertEqual(stats._strategy.first, (5, False))

    def test_b15_order_on_last_bar_fills_at_its_open_outside_trades(self):
        # finalize_trades reruns the broker on the last bar, so a market order placed in the
        # last next() call opens a trade at that bar's open. It isn't closed or counted.
        data = _bars(FLAT_BAR, FLAT_BAR, (102, 103, 101, 102))
        stats = _run_script(data, {2: lambda s: s.buy(size=1)})
        self.assertEqual(stats['# Trades'], 0)
        trade, = stats._strategy.trades
        self.assertEqual((trade.entry_bar, trade.entry_price), (2, 102))

    def test_b16_trade_on_close_stop_market_fills_from_previous_close(self):
        # The fill is max(previous close, stop) for a long, even when the bar opens higher
        gap_up, gap_down = (110, 112, 108, 111), (90, 92, 88, 89)
        for name, place, previous, gap, expected in (
            ('long, previous close below stop', lambda s: s.buy(size=1, stop=105), 100, gap_up, 105),
            ('long, previous close above stop', lambda s: s.buy(size=1, stop=105), 107, gap_up, 107),
            ('short, previous close above stop', lambda s: s.sell(size=1, stop=95), 100, gap_down, 95),
        ):
            with self.subTest(name):
                data = _bars(FLAT_BAR, (100, 108, 99, previous), gap, FLAT_BAR)
                stats = _run_script(data, {1: place}, trade_on_close=True)
                self.assertEntries(stats, (2, expected))

    def test_b17_stop_limit_after_a_gap(self):
        for name, place, bars, entry, pending in (
            # Passes the pessimistic check (limit beyond stop): fills at the stop, outside the bar
            ('long passes', lambda s: s.buy(size=1, stop=105, limit=107),
             [(110, 112, 106, 108)], (2, 105), None),
            ('short passes', lambda s: s.sell(size=1, stop=95, limit=93),
             [(90, 94, 88, 89)], (2, 95), None),
            # Fails it: the stop is cleared and the limit waits; it fills at the next open
            ('long fails', lambda s: s.buy(size=1, stop=105, limit=104),
             [(110, 112, 103, 108), (103, 105, 101, 103)], (3, 103), (1, None, 104, None)),
            # The limit isn't touched on the gap bar
            ('long limit untouched', lambda s: s.buy(size=1, stop=105, limit=104),
             [(110, 112, 108, 111), FLAT_BAR], (3, 100), (1, None, 104, None)),
        ):
            with self.subTest(name):
                stats = _run_script(_bars(FLAT_BAR, FLAT_BAR, *bars, FLAT_BAR), {1: place, 2: _order_view})
                self.assertEntries(stats, entry)
                if pending:
                    self.assertEqual(stats._strategy.seen[2], (pending,))

    def test_b18_relative_commission_bounds(self):
        relative = "commission should be between -10% (e.g. market-maker's rebates) and 10% (fees), is {}"
        for commission, message in ((.1, relative.format(.1)), ((0, .1), relative.format(.1)),
                                    (-.1001, relative.format(-.1001)),
                                    ((-1, 0), 'Need fixed cash commission in $ >= 0')):
            with self.subTest(commission=commission), \
                    self.assertRaisesRegex(AssertionError, f'^{re.escape(message)}$'):
                Backtest(SHORT_DATA, SmaCross, commission=commission).run()
        for commission in (-.1, .0999, (0, -.1)):
            with self.subTest(commission=commission):
                stats = _run_script(_bars(*[FLAT_BAR] * 4), {1: lambda s: s.buy(size=1)},
                                    commission=commission)
                rate = commission if isinstance(commission, float) else commission[1]
                self.assertAlmostEqual(stats['Commissions [$]'], 2 * 100 * rate)


class TestOptimize(TestCase):
    def test_optimize(self):
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        OPT_PARAMS = {'fast': range(2, 5, 2), 'slow': [2, 5, 7, 9]}

        self.assertRaises(ValueError, bt.optimize)
        self.assertRaises(ValueError, bt.optimize, maximize='missing key', **OPT_PARAMS)
        self.assertRaises(ValueError, bt.optimize, maximize='missing key', **OPT_PARAMS)
        self.assertRaises(TypeError, bt.optimize, maximize=15, **OPT_PARAMS)
        self.assertRaises(TypeError, bt.optimize, constraint=15, **OPT_PARAMS)
        self.assertRaises(ValueError, bt.optimize, constraint=lambda d: False, **OPT_PARAMS)
        self.assertRaises(ValueError, bt.optimize, return_optimization=True, **OPT_PARAMS)

        res = bt.optimize(**OPT_PARAMS)
        self.assertIsInstance(res, pd.Series)

        default_maximize = inspect.signature(bt.optimize).parameters['maximize'].default
        res2 = bt.optimize(**OPT_PARAMS, maximize=lambda s: s[default_maximize])
        self.assertDictEqual(res.filter(regex='^[^_]').fillna(-1).to_dict(),
                             res2.filter(regex='^[^_]').fillna(-1).to_dict())

        res3, heatmap = bt.optimize(**OPT_PARAMS, return_heatmap=True,
                                    constraint=lambda d: d.slow > 2 * d.fast)
        self.assertIsInstance(heatmap, pd.Series)
        self.assertEqual(len(heatmap), 4)
        self.assertEqual(heatmap.name, default_maximize)

        with _tempfile() as f:
            bt.plot(filename=f, open_browser=False)

    def test_optimize_warns_about_many_combinations(self):
        # Coverage gap 1527->1528 (#32). The warning counts admissible combinations,
        # so it is emitted for these 7 x 43 = 301 combinations, but not for 300 of them
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        OPT_PARAMS = {'fast': range(2, 9), 'slow': range(10, 53)}
        grid = [(fast, slow) for fast in OPT_PARAMS['fast'] for slow in OPT_PARAMS['slow']]
        self.assertEqual(len(grid), 301)

        with self.assertWarnsRegex(UserWarning, r'^Searching for best of 301 configurations\.$'):
            stats, heatmap = bt.optimize(**OPT_PARAMS, return_heatmap=True)
        # It only warns; every combination is still searched, and the best one returned
        self.assertEqual(heatmap.index.tolist(), grid)
        self.assertEqual(heatmap.idxmax(), (stats._strategy.fast, stats._strategy.slow))
        self.assertEqual(heatmap.max(), stats['SQN'])

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            _, heatmap = bt.optimize(**OPT_PARAMS, return_heatmap=True,
                                     constraint=lambda p: (p.fast, p.slow) != (8, 52))
        self.assertEqual([str(w.message) for w in caught if issubclass(w.category, UserWarning)], [])
        self.assertEqual(heatmap.index.tolist(), grid[:-1])

    def test_method_sambo(self):
        bt = Backtest(GOOG.iloc[:100], SmaCross, finalize_trades=True)
        res, heatmap, sambo_results = bt.optimize(
            fast=range(2, 20), slow=np.arange(2, 20, dtype=object),
            constraint=lambda p: p.fast < p.slow,
            max_tries=30,
            method='sambo',
            return_optimization=True,
            return_heatmap=True,
            random_state=2)
        self.assertIsInstance(res, pd.Series)
        self.assertIsInstance(heatmap, pd.Series)
        self.assertGreater(heatmap.max(), 1.1)
        self.assertGreater(heatmap.min(), -2)
        self.assertEqual(-sambo_results.fun, heatmap.max())
        self.assertEqual(heatmap.index.tolist(), heatmap.dropna().index.unique().tolist())

    def test_method_sambo_without_heatmap(self):
        # Coverage gap 1626->1633 (#32)
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        OPT_PARAMS = dict(fast=range(2, 10), slow=range(10, 30), method='sambo',
                          max_tries=10, random_state=0)
        _, _, expected = bt.optimize(**OPT_PARAMS, return_heatmap=True, return_optimization=True)
        expected_params = tuple(expected.x)

        stats = bt.optimize(**OPT_PARAMS)
        self.assertIsInstance(stats, pd.Series)
        self.assertEqual((stats._strategy.fast, stats._strategy.slow), expected_params)

        stats, result = bt.optimize(**OPT_PARAMS, return_optimization=True)
        self.assertIsInstance(stats, pd.Series)
        self.assertEqual((stats._strategy.fast, stats._strategy.slow), expected_params)
        self.assertIs(type(result), type(expected))
        np.testing.assert_array_equal(result.xv, expected.xv)
        np.testing.assert_array_equal(result.funv, expected.funv)

    def test_method_sambo_datetime_and_float_params(self):
        # Coverage gaps 1582->1585 and 1589->1590 (#32). SAMBO doesn't support
        # datetime64 and timedelta64, so their values are searched as integers in their
        # unit (days here), and strategies get these integers, not dates (a TODO in
        # `optimize`). Float values are searched as a continuous range
        class S(Strategy):
            hold = start = frac = None

            def init(self):
                pass

            def next(self):
                pass

        import sambo
        with mock.patch.object(sambo, 'minimize', wraps=sambo.minimize) as minimize:
            stats, result = Backtest(SHORT_DATA, S).optimize(
                hold=np.array([1, 3], dtype='timedelta64[D]'),
                start=np.array(['2020-01-01', '2020-01-04'], dtype='datetime64[D]'),
                frac=[.1, .9],
                method='sambo', max_tries=8, random_state=0, return_optimization=True)
        bounds = minimize.call_args.kwargs['bounds']
        # The upper bound of integers is exclusive; 2020-01-01 is 18262 days since the epoch
        self.assertEqual(bounds, [(1, 4), (18262, 18266), (.1, .9)])
        # As plain integers; the comparison above would also pass with timedelta64[D] values
        self.assertEqual(np.array(bounds[:2]).dtype.kind, 'i')

        hold, start, frac = map(np.array, zip(*result.xv.tolist()))
        self.assertEqual((hold.dtype.kind, start.dtype.kind, frac.dtype.kind), ('i', 'i', 'f'))
        self.assertLessEqual(set(hold), {1, 2, 3})
        self.assertLessEqual(set(start), {18262, 18263, 18264, 18265})
        self.assertTrue(((frac >= .1) & (frac <= .9)).all())
        self.assertFalse(np.isin(frac, [.1, .9]).all())  # Values in between are tried, too
        self.assertEqual([stats._strategy.hold, stats._strategy.start, stats._strategy.frac],
                         result.x.tolist())

    def test_method_skopt_is_deprecated_alias_of_sambo(self):
        # Coverage gap 1486->1487 (#32)
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        OPT_PARAMS = dict(fast=range(2, 10), slow=range(10, 30), max_tries=10, random_state=0,
                          return_heatmap=True, return_optimization=True)
        with self.assertWarnsRegex(DeprecationWarning,
                                   r'^`Backtest\.optimize\(method="skopt"\)` is deprecated\. '
                                   r'Use `method="sambo"`\.$') as cm:
            # `return_optimization` is only valid with SAMBO, so the alias is resolved before that check
            stats, heatmap, result = bt.optimize(method='skopt', **OPT_PARAMS)
        self.assertEqual(cm.filename, __file__)  # Points at the caller

        expected_stats, expected_heatmap, expected = bt.optimize(method='sambo', **OPT_PARAMS)
        self.assertEqual(result.nfev, 10)
        np.testing.assert_array_equal(result.xv, expected.xv)
        pd.testing.assert_series_equal(heatmap, expected_heatmap)
        self.assertEqual((stats._strategy.fast, stats._strategy.slow),
                         (expected_stats._strategy.fast, expected_stats._strategy.slow))

    def test_max_tries(self):
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        OPT_PARAMS = {'fast': range(2, 10, 2), 'slow': [2, 5, 7, 9]}
        for method, max_tries, random_state in (('grid', 5, 0),
                                                ('grid', .3, 0),
                                                ('sambo', 6, 0),
                                                ('sambo', .42, 0)):
            with self.subTest(method=method,
                              max_tries=max_tries,
                              random_state=random_state):
                _, heatmap = bt.optimize(max_tries=max_tries,
                                         method=method,
                                         random_state=random_state,
                                         return_heatmap=True,
                                         **OPT_PARAMS)
                self.assertEqual(len(heatmap), 6)

    def test_optimize_invalid_param(self):
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        self.assertRaises(AttributeError, bt.optimize, foo=range(3))
        self.assertRaises(ValueError, bt.optimize, fast=[])

    def test_optimize_invalid_method(self):
        # Coverage gap 1640->1643 (#32)
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        for method in ('random', 'Grid', 'SAMBO', '', None):
            with self.subTest(method=method):
                with self.assertRaises(ValueError) as cm:
                    bt.optimize(fast=[2], slow=[10], method=method)
                self.assertEqual(str(cm.exception), f"Method should be 'grid' or 'sambo', not {method!r}")
        self.assertIsNone(bt._results)  # Rejected before any run

    def test_optimize_no_trades(self):
        bt = Backtest(GOOG, SmaCross)
        stats = bt.optimize(fast=[3], slow=[3])
        self.assertTrue(stats.isnull().any())

    @timing_test
    def test_optimize_speed(self):
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        start = time.process_time()
        bt.optimize(fast=range(2, 20, 2), slow=range(10, 40, 2))
        end = time.process_time()
        print(end - start)
        # With 'spawn', backtesting.Pool uses threads, whose CPU time counts towards this process
        handicap = 5 if mp.get_start_method() == 'spawn' else .1
        self.assertLess(end - start, .3 + handicap)


class TestPlot(TestCase):
    def test_plot_before_run(self):
        bt = Backtest(GOOG, SmaCross)
        self.assertRaises(RuntimeError, bt.plot)

    def test_file_size(self):
        bt = Backtest(GOOG, SmaCross)
        bt.run()
        with _tempfile() as f:
            bt.plot(filename=f[:-len('.html')], open_browser=False)
            self.assertLess(os.path.getsize(f), 500000)

    def test_params(self):
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        bt.run()
        with _tempfile() as f:
            for p in dict(plot_volume=False,  # noqa: C408
                          plot_equity=False,
                          plot_return=True,
                          plot_pl=False,
                          plot_drawdown=True,
                          plot_trades=False,
                          superimpose=False,
                          resample='1W',
                          smooth_equity=False,
                          relative_equity=False,
                          reverse_indicators=True,
                          show_legend=False).items():
                with self.subTest(param=p[0]):
                    bt.plot(**dict([p]), filename=f, open_browser=False)

    def test_hide_legend(self):
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        bt.run()
        with _tempfile() as f:
            bt.plot(filename=f, show_legend=False)
            # Give browser time to open before tempfile is removed
            time.sleep(5)

    def test_resolutions(self):
        with _tempfile() as f:
            for rule in 'ms s min h D W ME'.split():
                with self.subTest(rule=rule):
                    df = EURUSD.iloc[:2].resample(rule).agg(OHLCV_AGG).dropna().iloc[:1100]
                    bt = Backtest(df, SmaCross)
                    bt.run()
                    bt.plot(filename=f, open_browser=False)

    def test_range_axis(self):
        df = GOOG.iloc[:100].reset_index(drop=True)

        # Warm-up. CPython bug bpo-29620.
        try:
            with self.assertWarns(UserWarning):
                Backtest(df, SmaCross)
        except RuntimeError:
            pass

        with self.assertWarns(UserWarning):
            bt = Backtest(df, SmaCross)
        bt.run()
        with _tempfile() as f:
            bt.plot(filename=f, open_browser=False)

    def test_preview(self):
        class Strategy(SmaCross):
            def init(self):
                super().init()

                def ok(x):
                    return x

                self.a = self.I(SMA, self.data.Open, 5, overlay=False, name='ok')
                self.b = self.I(ok, np.random.random(len(self.data.Open)))

        bt = Backtest(GOOG, Strategy)
        bt.run()
        with _tempfile() as f:
            bt.plot(filename=f, plot_drawdown=True, smooth_equity=True)
            # Give browser time to open before tempfile is removed
            time.sleep(5)

    def test_wellknown(self):
        class S(_S):
            def next(self):
                date = self.data.index[-1]
                if date == pd.Timestamp('Thu 19 Oct 2006'):
                    self.buy(stop=484, limit=466, size=100)
                elif date == pd.Timestamp('Thu 30 Oct 2007'):
                    self.position.close()
                elif date == pd.Timestamp('Tue 11 Nov 2008'):
                    self.sell(stop=self.data.Low,
                              limit=324.90,  # High from 14 Nov
                              size=200)

        bt = Backtest(GOOG, S, margin=.1)
        stats = bt.run()
        trades = stats['_trades']

        self.assertAlmostEqual(stats['Equity Peak [$]'], 46961)
        self.assertEqual(stats['Equity Final [$]'], 0)
        self.assertEqual(len(trades), 2)
        assert trades[['EntryTime', 'ExitTime']].equals(
            pd.DataFrame({'EntryTime': pd.to_datetime(['2006-11-01', '2008-11-14']),
                          'ExitTime': pd.to_datetime(['2007-10-31', '2009-09-21'])}))
        assert trades['PnL'].round().equals(pd.Series([23469., -34420.]))

        with _tempfile() as f:
            bt.plot(filename=f, plot_drawdown=True, smooth_equity=False)
            # Give browser time to open before tempfile is removed
            time.sleep(1)

    def test_no_drawdown(self):
        from bokeh.models import LegendItem

        def max_dd_duration_line(fig):
            def legend_label(item):
                label = item.label
                return label['value'] if isinstance(label, dict) else label.value

            item, = [item for item in fig.select({'type': LegendItem})
                     if legend_label(item).startswith('Max Dd Dur.')]
            renderer, = item.renderers
            return legend_label(item), list(renderer.data_source.data[renderer.glyph.x])

        close = np.arange(100., 160.)
        df = pd.DataFrame({'Open': close, 'High': close + .1, 'Low': close, 'Close': close + .05},
                          index=pd.date_range('2020', periods=len(close)))

        class S(_S):
            def next(self):
                if len(self.data) == 3:
                    self.buy(size=1)

        bt = Backtest(df, S)
        stats = bt.run()
        self.assertEqual(stats['# Trades'], 1)
        # Equity never draws down, so there is no drawdown duration to take idxmax() of
        self.assertTrue(stats['_equity_curve']['DrawdownDuration'].isna().all())

        with _tempfile() as f:
            for smooth_equity in (False, True):
                with self.subTest(smooth_equity=smooth_equity):
                    fig = bt.plot(filename=f, smooth_equity=smooth_equity, open_browser=False)
                    # As with pandas 2: the line has zero length, on the first bar
                    self.assertEqual(max_dd_duration_line(fig), ('Max Dd Dur. (0 days)', [0, 0]))

            # With a drawdown, the line spans it
            bt = Backtest(GOOG, SmaCross)
            stats = bt.run()
            fig = bt.plot(filename=f, open_browser=False)
            label, (start, end) = max_dd_duration_line(fig)
            self.assertEqual(label, f"Max Dd Dur. ({stats['Max. Drawdown Duration'].days} days)")
            self.assertLess(start, end)

    def test_resample(self):
        class S(SmaCross):
            def init(self):
                self.I(lambda: ['x'] * len(self.data))  # categorical indicator, GH-309
                super().init()

        bt = Backtest(GOOG, S)
        bt.run()
        import backtesting._plotting
        with _tempfile() as f, \
                patch(backtesting._plotting, '_MAX_CANDLES', 10), \
                self.assertWarns(UserWarning):
            bt.plot(filename=f, resample=True)
            # Give browser time to open before tempfile is removed
            time.sleep(1)

    def test_resample_trades_vectorized(self):
        """Vectorized trade resampling produces correct weighted returns and bar indices."""
        import backtesting._plotting as _plotting
        from backtesting.lib import OHLCV_AGG, TRADES_AGG, _EQUITY_AGG

        bt = Backtest(GOOG, SmaCross)
        results = bt.run()
        trades = results['_trades']
        if trades.empty:
            return

        df_ohlcv = bt._data.copy()
        equity_data = results['_equity_curve'].copy(deep=False)

        freq = '1ME'
        df_resampled = df_ohlcv.resample(
            freq, label='right').agg(OHLCV_AGG).dropna()

        # --- Reference (original callback) implementation ---
        def _weighted_returns(s, _trades=trades):
            d = _trades.loc[s.index]
            return (
                (d['Size'].abs() * d['ReturnPct'])
                / d['Size'].abs().sum()
            ).sum()

        def _group_trades(column):
            def f(s,
                  new_index=pd.Index(
                      df_resampled.index.astype(np.int64)),
                  bars=trades[column]):
                if s.size:
                    mean_time = int(
                        bars.loc[s.index].astype(np.int64).mean()
                    )
                    return new_index.get_indexer(
                        [mean_time], method='nearest')[0]
            return f

        ref = trades.assign(count=1).resample(
            freq, on='ExitTime', label='right',
        ).agg(dict(
            TRADES_AGG,
            ReturnPct=_weighted_returns,
            count='sum',
            EntryBar=_group_trades('EntryTime'),
            ExitBar=_group_trades('ExitTime'),
        )).dropna()

        # --- Vectorized implementation ---
        eq = equity_data.resample(
            freq, label='right').agg(_EQUITY_AGG).dropna(how='all')
        _, _, _, vec_trades = _plotting._maybe_resample_data(
            freq, df_ohlcv.copy(), [], eq, trades.copy(),
        )

        cols = ['Size', 'EntryBar', 'ExitBar', 'EntryPrice',
                'ExitPrice', 'PnL', 'ReturnPct', 'count']
        assert_frame_equal(
            vec_trades[cols].reset_index(drop=True),
            ref[cols].reset_index(drop=True),
            check_exact=False, check_dtype=False, atol=1e-10,
        )

    def test_indicator_name(self):
        test_self = self

        class S(Strategy):
            def init(self):
                def _SMA():
                    return SMA(self.data.Close, 5), SMA(self.data.Close, 10)

                test_self.assertRaises(TypeError, self.I, _SMA, name=42)
                test_self.assertRaises(ValueError, self.I, _SMA, name=("SMA One", ))
                test_self.assertRaises(
                    ValueError, self.I, _SMA, name=("SMA One", "SMA Two", "SMA Three"))

                for overlay in (True, False):
                    self.I(SMA, self.data.Close, 5, overlay=overlay)
                    self.I(SMA, self.data.Close, 5, name="My SMA", overlay=overlay)
                    self.I(SMA, self.data.Close, 5, name=("My SMA", ), overlay=overlay)
                    self.I(_SMA, overlay=overlay)
                    self.I(_SMA, name="My SMA", overlay=overlay)
                    self.I(_SMA, name=("SMA One", "SMA Two"), overlay=overlay)

            def next(self):
                pass

        bt = Backtest(GOOG, S)
        bt.run()
        with _tempfile() as f:
            bt.plot(filename=f,
                    plot_drawdown=False, plot_equity=False, plot_pl=False, plot_volume=False,
                    open_browser=False)

    def test_indicator_color(self):
        class S(Strategy):
            def init(self):
                a = self.I(SMA, self.data.Close, 5, overlay=True, color='red')
                b = self.I(SMA, self.data.Close, 10, overlay=False, color='blue')
                self.I(lambda: (a, b), overlay=False, color=('green', 'orange'))

            def next(self):
                pass

        bt = Backtest(GOOG, S)
        bt.run()
        with _tempfile() as f:
            bt.plot(filename=f,
                    plot_drawdown=False, plot_equity=False, plot_pl=False, plot_volume=False,
                    open_browser=False)

    def test_indicator_scatter(self):
        class S(Strategy):
            def init(self):
                self.I(SMA, self.data.Close, 5, overlay=True, scatter=True)
                self.I(SMA, self.data.Close, 10, overlay=False, scatter=True)

            def next(self):
                pass

        bt = Backtest(GOOG, S)
        bt.run()
        with _tempfile() as f:
            bt.plot(filename=f,
                    plot_drawdown=False, plot_equity=False, plot_pl=False, plot_volume=False,
                    open_browser=False)


class TestLib(TestCase):
    def test_barssince(self):
        self.assertEqual(barssince(np.r_[1, 0, 0]), 2)
        self.assertEqual(barssince(np.r_[0, 0, 0]), np.inf)
        self.assertEqual(barssince(np.r_[0, 0, 0], 0), 0)

    def test_cross(self):
        self.assertTrue(cross([0, 1], [1, 0]))
        self.assertTrue(cross([1, 0], [0, 1]))
        self.assertFalse(cross([1, 0], [1, 0]))

    def test_crossover(self):
        self.assertTrue(crossover([0, 1], [1, 0]))
        self.assertTrue(crossover([0, 1], .5))
        self.assertTrue(crossover([0, 1], pd.Series([.5, .5], index=[5, 6])))
        self.assertFalse(crossover([1, 0], [1, 0]))
        self.assertFalse(crossover([0], [1]))

    def test_quantile(self):
        self.assertEqual(quantile(np.r_[1, 3, 2], .5), 2)
        self.assertEqual(quantile(np.r_[1, 3, 2]), .5)

    def test_resample_apply(self):
        res = resample_apply('D', SMA, EURUSD.Close, 10)
        self.assertEqual(res.name, 'C[D]')
        self.assertEqual(res.count() / res.size, .9634)
        np.testing.assert_almost_equal(res.iloc[-48:].unique().tolist(),
                                       [1.242643, 1.242381, 1.242275],
                                       decimal=6)

        def resets_index(*args):
            return pd.Series(SMA(*args).values)

        res2 = resample_apply('D', resets_index, EURUSD.Close, 10)
        self.assertTrue((res.dropna() == res2.dropna()).all())
        self.assertTrue((res.index == res2.index).all())

        res3 = resample_apply('D', None, EURUSD)
        self.assertIn('Volume', res3)

        res3 = resample_apply('D', lambda df: (df.Close, df.Close), EURUSD)
        self.assertIsInstance(res3, pd.DataFrame)

    def test_resample_apply_agg(self):
        # Four bars a day. A day's value is known from the first bar of the next day
        index = pd.date_range('2024-01-01', periods=9, freq='6h')
        series = pd.Series([2., 5, 1, 3, 6, 8, 4, 7, 9], index=index, name='x')
        nan = np.nan

        res = resample_apply('D', None, series)
        np.testing.assert_array_equal(res, [nan] * 4 + [3] * 4 + [7])

        res = resample_apply('D', None, series, agg='max')
        self.assertEqual(res.name, 'x[D]')
        self.assertTrue(res.index.equals(index))
        np.testing.assert_array_equal(res, [nan] * 4 + [5] * 4 + [8])

        res = resample_apply('D', None, pd.DataFrame({'a': series, 'b': series}),
                             agg={'a': 'max', 'b': 'sum'})
        assert_frame_equal(res, pd.DataFrame({'a': [nan] * 4 + [5.] * 4 + [8.],
                                              'b': [nan] * 4 + [11.] * 4 + [25.]}, index=index))

    def test_resample_apply_func_returns_array(self):
        index = pd.date_range('2024-01-01', periods=9, freq='6h')
        series = pd.Series([2., 5, 1, 3, 6, 8, 4, 7, 9], index=index, name='x')

        res = resample_apply('D', lambda x: x.values * 2, series)
        self.assertIsInstance(res, pd.Series)
        self.assertEqual(res.name, 'x[D]')
        self.assertTrue(res.index.equals(index))
        np.testing.assert_array_equal(res, [np.nan] * 4 + [6] * 4 + [14])

        # Neither 1-D nor 2-D. `resample_apply` doesn't check for this; it fails right
        # after with an incidental AttributeError, which `Strategy.I` reports
        for value in (1.5, np.zeros((2, 2, 3))):
            def invalid(series):
                return value

            class S(Strategy):
                def init(self):
                    resample_apply('W', invalid, self.data.Close)

                def next(self):
                    pass

            with self.subTest(ndim=np.ndim(value)):
                with self.assertRaisesRegex(RuntimeError,
                                            r'Indicator "invalid\(C\[W\]\)" error') as cm:
                    Backtest(GOOG.iloc[:100], S).run()
                self.assertIsInstance(cm.exception.__cause__, AttributeError)

    def test_resample_apply_no_lookahead(self):
        # Close rises by 1 each bar, so a value above the bar's close comes from a later bar.
        # Period-end rules show a period's value from its last bar on, as they do on daily data;
        # other rules show it from the first bar of the next period
        def assert_shown_from(index, rule, last_bars, next_bar=False):
            close = pd.Series(np.arange(1., len(index) + 1), index=index, name='Close')
            res = resample_apply(rule, None, close)
            self.assertLessEqual((res - close).max(), 0, 'look-ahead in bars')
            expected = close.where(last_bars).ffill()
            assert_series_equal(res, expected.shift() if next_bar else expected, check_names=False)

        hourly = pd.date_range('2024-01-01', periods=24 * 120, freq='h')
        last_hour = hourly.hour == 23
        for rule, last_bars in (('W', last_hour & (hourly.dayofweek == 6)),
                                ('ME', last_hour & hourly.is_month_end),
                                ('QE', last_hour & hourly.is_quarter_end)):
            with self.subTest(rule=rule, data='hourly'):
                assert_shown_from(hourly, rule, last_bars)

        # Other rules on intraday data, and period-end rules on daily data, were never affected
        for rule, last_bars in (('h', np.full(len(hourly), True)),
                                ('4h', hourly.hour % 4 == 3),
                                ('D', last_hour)):
            with self.subTest(rule=rule, data='hourly'):
                assert_shown_from(hourly, rule, last_bars, next_bar=True)

        daily = pd.date_range('2024-01-01', periods=366, freq='D')
        for rule, last_bars in (('W', daily.dayofweek == 6),
                                ('ME', daily.is_month_end),
                                ('QE', daily.is_quarter_end)):
            with self.subTest(rule=rule, data='daily'):
                assert_shown_from(daily, rule, last_bars)

    def test_plot_heatmaps(self):
        bt = Backtest(GOOG, SmaCross)
        stats, heatmap = bt.optimize(fast=range(2, 7, 2),
                                     slow=range(7, 15, 2),
                                     return_heatmap=True)
        with _tempfile() as f:
            for agg in ('mean',
                        lambda x: np.percentile(x, 75)):
                plot_heatmaps(heatmap, agg, filename=f, open_browser=False)

            # Preview
            plot_heatmaps(heatmap, filename=f)
            time.sleep(5)

    def test_random_ohlc_data(self):
        generator = random_ohlc_data(GOOG, frac=1)
        new_data = next(generator)
        self.assertEqual(list(new_data.index), list(GOOG.index))
        self.assertEqual(new_data.shape, GOOG.shape)
        self.assertEqual(list(new_data.columns), list(GOOG.columns))

    def test_random_ohlc_data_missing_columns(self):
        for column in ('Open', 'High', 'Low', 'Close'):
            with self.subTest(column=column), \
                    self.assertRaisesRegex(ValueError, "must be a pandas.DataFrame with columns 'Open'"):
                next(random_ohlc_data(GOOG.drop(columns=column)))

        # Volume is optional
        data = GOOG.iloc[:100].drop(columns='Volume')
        new_data = next(random_ohlc_data(data))
        self.assertEqual(list(new_data.index), list(data.index))
        self.assertEqual(list(new_data.columns), ['Open', 'High', 'Low', 'Close'])
        # The prices are new ones, not just the old ones reordered, and still make valid bars
        for column in new_data.columns:
            self.assertFalse(np.array_equal(np.sort(new_data[column]), np.sort(data[column])), column)
        self.assertTrue((new_data.High >= new_data[['Open', 'Close']].max(axis=1)).all())
        self.assertTrue((new_data.Low <= new_data[['Open', 'Close']].min(axis=1)).all())

    def test_compute_stats(self):
        stats = Backtest(GOOG, SmaCross).run()
        only_long_trades = stats._trades[stats._trades.Size > 0]
        long_stats = compute_stats(stats=stats, trades=only_long_trades,
                                   data=GOOG, risk_free_rate=.02)
        self.assertNotEqual(list(stats._equity_curve.Equity),
                            list(long_stats._equity_curve.Equity))
        self.assertNotEqual(stats['Sharpe Ratio'], long_stats['Sharpe Ratio'])
        self.assertEqual(long_stats['# Trades'], len(only_long_trades))
        self.assertEqual(stats._strategy, long_stats._strategy)
        assert_frame_equal(long_stats._trades, only_long_trades)

    def test_compute_stats_without_trades(self):
        data = GOOG.iloc[:100]
        stats = Backtest(data, SmaCross).run(fast=2, slow=5)
        self.assertEqual(stats['# Trades'], 14)

        # All trades, so the same statistics
        same_stats = compute_stats(stats=stats, data=data)
        pd.testing.assert_series_equal(same_stats.filter(regex='^[^_]'),
                                       stats.filter(regex='^[^_]'))
        assert_frame_equal(same_stats._equity_curve, stats._equity_curve)
        assert_frame_equal(same_stats._trades, stats._trades)
        self.assertIs(same_stats._strategy, stats._strategy)

    def test_SignalStrategy(self):
        class S(SignalStrategy):
            def init(self):
                sma = self.data.Close.s.rolling(10).mean()
                self.set_signal(self.data.Close > sma,
                                self.data.Close < sma)

        with self.assertWarnsRegex(UserWarning, 'margin'):
            stats = Backtest(GOOG, S).run()
        self.assertIn(stats['# Trades'], (1179, 1182))  # varies on different archs?

    def test_TrailingStrategy(self):
        class S(TrailingStrategy):
            def init(self):
                super().init()
                self.set_atr_periods(40)
                self.set_trailing_pct(.1)
                self.set_trailing_sl(3)
                self.sma = self.I(lambda: self.data.Close.s.rolling(10).mean())

            def next(self):
                super().next()
                if not self.position and self.data.Close > self.sma:
                    self.buy()

        stats = Backtest(GOOG, S).run()
        self.assertEqual(stats['# Trades'], 57)

    def test_SignalStrategy_exit_signals_close_only_matching_direction(self):
        # Coverage gaps lib.py 433->432, 435-438, 443->444 (#30)
        n = len(SHORT_DATA)
        entry, exit_ = np.zeros(n), np.zeros(n)
        entry[1] = 1     # Long 1 unit, filled on bar 2
        entry[2] = -1    # Short 1 unit, filled on bar 3 (hedging keeps both trades)
        exit_[4] = 1     # Close long trades only; the short trade must stay open
        entry[5] = 2     # Long 2 units, filled on bar 6
        exit_[7] = -1    # Close short trades only; the 2-unit long must stay open

        class S(SignalStrategy):
            def init(self):
                super().init()
                self.set_signal(entry, exit_)

        stats = Backtest(SHORT_DATA, S, hedging=True).run()
        trades = stats._trades.sort_values('EntryBar')
        self.assertEqual(trades.Size.tolist(), [1, -1, 2])
        self.assertEqual(trades.EntryBar.tolist(), [2, 3, 6])
        self.assertEqual(trades.ExitBar.tolist(), [5, 8, n - 1])  # The last one by finalize_trades

    def test_TrailingStrategy_trails_short_stop_loss_down(self):
        # Coverage gap lib.py 501->505 (#30). Short-side SL stays above the price, so #36's
        # negative SL cannot occur here.
        data = GOOG.iloc[800:860]
        periods, n_atr = 5, 3

        class S(TrailingStrategy):
            def init(self):
                super().init()
                self.set_atr_periods(periods)
                self.set_trailing_sl(n_atr)
                self.sls = []

            def next(self):
                super().next()
                if len(self.data) == 10 and not self.position:
                    self.sell(size=1)
                for trade in self.trades:
                    self.sls.append((len(self.data) - 1, trade.sl))

        stats = Backtest(data, S).run()
        bars, sls = map(list, zip(*stats._strategy.sls))

        # Same ATR as TrailingStrategy.set_atr_periods()
        close_prev = data.Close.shift(1)
        tr = np.max([data.High - data.Low, (close_prev - data.High).abs(),
                     (close_prev - data.Low).abs()], axis=0)
        atr = pd.Series(tr).rolling(periods).mean().bfill().values
        expected = np.minimum.accumulate(data.Close.values[bars] + atr[bars] * n_atr)
        np.testing.assert_allclose(sls, expected)

        self.assertTrue(all(b <= a for a, b in zip(sls, sls[1:])), 'short SL never moves up')
        self.assertGreater(sum(b < a for a, b in zip(sls, sls[1:])), 0, 'SL must actually trail')
        trade = stats._trades.iloc[0]
        self.assertEqual(trade.Size, -1)
        self.assertEqual(trade.ExitBar, bars[-1] + 1, 'stopped out on the bar after the last SL')
        self.assertGreaterEqual(trade.ExitPrice, sls[-1])

    def test_FractionalBacktest(self):
        ubtc_bt = FractionalBacktest(
            BTCUSD['2015':], SmaCross, fractional_unit=1 / 1e6, cash=100,
            finalize_trades=True)
        stats = ubtc_bt.run(fast=2, slow=3)
        self.assertEqual(stats['# Trades'], 42)
        trades = stats['_trades']
        self.assertEqual(len(trades), 42)
        trade = trades.iloc[0]
        self.assertAlmostEqual(trade['EntryPrice'], 236.69)
        self.assertAlmostEqual(stats['_strategy']._indicators[0][trade['EntryBar']], 234.14)

    def test_FractionalBacktest_rescales_only_overlay_indicators(self):
        data = GOOG.iloc[:100]

        class S(Strategy):
            def init(self):
                sma = self.I(SMA, self.data.Close, 10, overlay=True)
                # A ratio has no unit, so it is the same in fractional units
                self.I(lambda: self.data.Close / sma, overlay=False)

            def next(self):
                pass

        stats = FractionalBacktest(data, S, fractional_unit=1 / 100).run()
        sma, ratio = stats._strategy._indicators
        expected_sma = SMA(data.Close, 10)
        self.assertAlmostEqual(expected_sma.iloc[-1], 194.423)
        np.testing.assert_allclose(sma, expected_sma)
        np.testing.assert_allclose(ratio, data.Close / expected_sma)

    def test_MultiBacktest(self):
        import backtesting
        assert callable(getattr(backtesting, 'Pool', None)), backtesting.__dict__
        for start_method in mp.get_all_start_methods():
            with self.subTest(start_method=start_method), \
                    patch(backtesting, 'Pool', mp.get_context(start_method).Pool):
                start_time = time.monotonic()
                btm = MultiBacktest([GOOG, EURUSD, BTCUSD], SmaCross, cash=100_000,
                                    finalize_trades=True)
                res = btm.run(fast=2)
                self.assertIsInstance(res, pd.DataFrame)
                self.assertEqual(res.columns.tolist(), [0, 1, 2])
                heatmap = btm.optimize(fast=[2, 4], slow=[10, 20])
                self.assertIsInstance(heatmap, pd.DataFrame)
                self.assertEqual(heatmap.columns.tolist(), [0, 1, 2])
                print(start_method, time.monotonic() - start_time)
        plot_heatmaps(heatmap.mean(axis=1), open_browser=False)

    class SometimesNoTrade(Strategy):
        def init(self):
            self._will_trade = len(self.data) == 20

        def next(self):
            if not self._will_trade:
                return
            if self.position:
                self.position.close()
            elif not self.closed_trades:
                self.buy()

    def test_MultiBacktest_handles_mixed_no_trade_results(self):
        btm = MultiBacktest([GOOG.iloc[:20], GOOG.iloc[:21], GOOG.iloc[:22]],
                            self.SometimesNoTrade, cash=100_000)
        res = btm.run()
        self.assertEqual(res.loc['# Trades'].tolist(), [1, 0, 0])
        self.assertNotIsInstance(res.iloc[0, 0], pd.Series)


class TestUtil(TestCase):
    def test_as_str(self):
        def func():
            pass

        class Class:
            def __call__(self):
                pass

        self.assertEqual(_as_str('4'), '4')
        self.assertEqual(_as_str(4), '4')
        self.assertEqual(_as_str(_Indicator([1, 2], name='x')), 'x')
        self.assertEqual(_as_str(func), 'func')
        self.assertEqual(_as_str(Class), 'Class')
        self.assertEqual(_as_str(Class()), 'Class')
        self.assertEqual(_as_str(pd.Series([1, 2], name='x')), 'x')
        self.assertEqual(_as_str(pd.DataFrame()), 'df')
        self.assertEqual(_as_str(lambda x: x), 'λ')
        for s in ('Open', 'High', 'Low', 'Close', 'Volume'):
            self.assertEqual(_as_str(_Array([1], name=s)), s[0])

    def test_patch(self):
        class Object:
            pass
        o = Object()
        o.attr = False
        with patch(o, 'attr', True):
            self.assertTrue(o.attr)
        self.assertFalse(o.attr)

    def test_pandas_accessors(self):
        class S(Strategy):
            def init(self):
                close, index = self.data.Close, self.data.index
                assert close.s.equals(pd.Series(close, index=index))
                assert self.data.df['Close'].equals(pd.Series(close, index=index))
                self.data.df['new_key'] = 2 * close

            def next(self):
                close, index = self.data.Close, self.data.index
                assert close.s.equals(pd.Series(close, index=index))
                assert self.data.df['Close'].equals(pd.Series(close, index=index))
                assert self.data.df['new_key'].equals(pd.Series(self.data.new_key, index=index))

        Backtest(GOOG.iloc[:20], S).run()

    def test_indicators_picklable(self):
        bt = Backtest(SHORT_DATA, SmaCross)
        with ProcessPoolExecutor() as executor:
            stats = executor.submit(_Backtest.run, bt).result()
        assert stats._strategy._indicators[0]._opts, '._opts and .name were not unpickled'
        bt.plot(results=stats, resample='2D', open_browser=False)


class TestKnownBugs(TestCase):
    """
    Reproductions of known bugs that are deliberately left unfixed, so that
    the Python engine keeps behaving like upstream v0.6.6.

    Tests marked `expectedFailure` assert the behavior the code should have
    once fixed. When a bug gets fixed, its test becomes an unexpected success,
    which fails the test run until the marker is removed.
    """

    @unittest.expectedFailure
    def test_indicator_in_list_no_lookahead(self):
        """
        Indicators kept in a list aren't revealed bar by bar; `next()` sees future values.

        Should the fix reject such indicators instead, assert that error here.
        https://github.com/ryanovovo/ST-final-project/issues/14
        """
        future_bars = []

        class S(Strategy):
            def init(self):
                self.smas = [self.I(SMA, self.data.Close, 5)]

            def next(self):
                future_bars.append(len(self.smas[0]) - len(self.data))

        Backtest(GOOG.iloc[:100], S).run()
        self.assertEqual(set(future_bars), {0})

    @unittest.expectedFailure
    def test_indicator_in_dict_no_lookahead(self):
        """
        Indicators kept in a dict aren't revealed bar by bar; `next()` sees future values.

        Should the fix reject such indicators instead, assert that error here.
        https://github.com/ryanovovo/ST-final-project/issues/14
        """
        future_bars = []

        class S(Strategy):
            def init(self):
                self.smas = {'sma': self.I(SMA, self.data.Close, 5)}

            def next(self):
                future_bars.append(len(self.smas['sma']) - len(self.data))

        Backtest(GOOG.iloc[:100], S).run()
        self.assertEqual(set(future_bars), {0})

    @unittest.expectedFailure
    def test_indicator_in_list_counts_towards_warmup(self):
        """
        Indicators kept in a list are ignored when computing the warm-up period.

        https://github.com/ryanovovo/ST-final-project/issues/14
        """
        first_bar = {}

        class AsAttribute(Strategy):
            def init(self):
                self.sma = self.I(SMA, self.data.Close, 5)

            def next(self):
                first_bar.setdefault('attribute', len(self.data))

        class InList(Strategy):
            def init(self):
                self.smas = [self.I(SMA, self.data.Close, 5)]

            def next(self):
                first_bar.setdefault('list', len(self.data))

        Backtest(GOOG.iloc[:100], AsAttribute).run()
        Backtest(GOOG.iloc[:100], InList).run()
        self.assertEqual(first_bar['list'], first_bar['attribute'])

    @unittest.expectedFailure
    def test_crossover_through_equal_bar(self):
        """
        `crossover` misses a cross that passes through a bar where both series are equal.

        https://github.com/ryanovovo/ST-final-project/issues/17
        """
        self.assertTrue(crossover([1., 2., 3.], 2.))
        self.assertTrue(crossover([1., 2., 2., 3.], 2.))  # Several equal bars

    @unittest.expectedFailure
    def test_crossover_below_through_equal_bar(self):
        """
        `crossover` misses a series falling below another through a bar where both are equal.

        https://github.com/ryanovovo/ST-final-project/issues/17
        """
        self.assertTrue(crossover([2., 2., 2.], [3., 2., 1.]))
        self.assertTrue(crossover([2., 2., 2., 2.], [3., 2., 2., 1.]))  # Several equal bars

    @unittest.expectedFailure
    def test_cross_through_equal_bar(self):
        """
        `cross` misses a cross, in either direction, that passes through a bar
        where both series are equal.

        https://github.com/ryanovovo/ST-final-project/issues/17
        """
        self.assertTrue(cross([1., 2., 3.], 2.))
        self.assertTrue(cross([3., 2., 1.], 2.))

    def test_crossover_touch_and_rebound(self):
        """
        Touching the other series is not a cross, neither on the touching bar
        nor after rebounding. Counter-examples to guard a future fix against
        simply relaxing either comparison to `<=` or `>=`.

        https://github.com/ryanovovo/ST-final-project/issues/17
        """
        # Touching, on the latest bar
        self.assertFalse(crossover([1., 2.], 2.))
        self.assertFalse(crossover(2., [3., 2.]))
        self.assertFalse(crossover([2., 2.], [3., 2.]))
        self.assertFalse(cross([1., 2.], 2.))
        self.assertFalse(cross([3., 2.], 2.))
        # Touching and rebounding
        self.assertFalse(crossover([3., 2., 3.], 2.))
        self.assertFalse(crossover(2., [3., 2., 3.]))
        self.assertFalse(crossover([1., 2., 1.], 2.))
        self.assertFalse(crossover(2., [1., 2., 1.]))
        self.assertFalse(cross([3., 2., 3.], 2.))
        self.assertFalse(cross([1., 2., 1.], 2.))

    @staticmethod
    def _losing_backtest():
        """A backtest that makes no trades with `n <= 3` and only loses money otherwise."""
        class Losing(Strategy):
            n = 1

            def init(self):
                pass

            def next(self):
                if self.n > 3 and len(self.data) % 5 == 0:
                    if self.position:
                        self.position.close()
                    else:
                        self.buy(size=1)

        close = 1000 - np.arange(200.) + np.sin(np.arange(200)) * .5
        df = pd.DataFrame({'Open': close, 'High': close + 1, 'Low': close - 1, 'Close': close},
                          index=pd.date_range('2020', periods=200))
        return Backtest(df, Losing)

    def test_losing_backtest_scores(self):
        """
        Preconditions of `test_optimize_sambo_nan_is_not_best`. They are checked
        here, in a passing test, as a failed assertion in a test marked
        `expectedFailure` would go unnoticed.
        """
        bt = self._losing_backtest()
        for n in (1, 2, 3):
            with self.subTest(n=n):
                stats = bt.run(n=n)
                self.assertEqual(stats['# Trades'], 0)
                self.assertTrue(np.isnan(stats['SQN']))
        for n in range(4, 11):
            with self.subTest(n=n):
                stats = bt.run(n=n)
                self.assertGreater(stats['# Trades'], 0)
                self.assertLess(stats['SQN'], 0)

    @unittest.expectedFailure
    def test_optimize_sambo_nan_is_not_best(self):
        """
        SAMBO scores a run with no trades (NaN) as 0, so when every trading run
        scores negative, it returns parameters that never trade. Grid search skips NaN.

        https://github.com/ryanovovo/ST-final-project/issues/18
        """
        bt = self._losing_backtest()
        stats = bt.optimize(n=list(range(1, 11)), maximize='SQN',
                            method='sambo', max_tries=20, random_state=1)
        self.assertGreater(stats['# Trades'], 0)

    @unittest.expectedFailure
    def test_optimize_max_tries_one_is_one_run(self):
        """
        Integer `max_tries=1` is taken as the fraction 1.0, running the whole grid.

        https://github.com/ryanovovo/ST-final-project/issues/18
        """
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        _, heatmap = bt.optimize(fast=[2, 3], slow=[10, 20],
                                 max_tries=1, random_state=0, return_heatmap=True)
        self.assertEqual(len(heatmap), 1)

    @unittest.expectedFailure
    def test_optimize_max_tries_is_upper_bound(self):
        """
        Integer `max_tries` isn't a maximum: each combination is kept with
        probability `max_tries / grid_size`, so more runs than that can be made.

        https://github.com/ryanovovo/ST-final-project/issues/18
        """
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        # With this seed, 6 of the 16 combinations are kept
        _, heatmap = bt.optimize(fast=range(2, 10, 2), slow=[2, 5, 7, 9],
                                 max_tries=5, random_state=0, return_heatmap=True)
        self.assertLessEqual(len(heatmap), 5)

    @unittest.expectedFailure
    def test_optimize_max_tries_small_always_runs(self):
        """
        With a small `max_tries`, random sampling can keep no combination at all,
        which raises `ValueError` instead of making at least one run.

        https://github.com/ryanovovo/ST-final-project/issues/18
        """
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        # With this seed, none of the 4 combinations is kept
        _, heatmap = bt.optimize(fast=[2, 3], slow=[10, 20],
                                 max_tries=2, random_state=45, return_heatmap=True)
        self.assertIn(len(heatmap), (1, 2))

    @unittest.expectedFailure
    def test_optimize_grid_ndarray_values(self):
        """
        Grid search takes a `np.ndarray` of parameter values as one unhashable
        value and raises `TypeError`. SAMBO accepts it.

        https://github.com/ryanovovo/ST-final-project/issues/18
        """
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        _, heatmap = bt.optimize(fast=np.arange(2, 4), slow=[10], return_heatmap=True)
        self.assertEqual(heatmap.index.tolist(), [(2, 10), (3, 10)])

    @unittest.expectedFailure
    def test_optimize_grid_series_values(self):
        """
        Grid search takes a `pd.Series` of parameter values as one unhashable
        value and raises `TypeError`. SAMBO accepts it.

        https://github.com/ryanovovo/ST-final-project/issues/18
        """
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        _, heatmap = bt.optimize(fast=pd.Series([2, 3]), slow=[10], return_heatmap=True)
        self.assertEqual(heatmap.index.tolist(), [(2, 10), (3, 10)])

    @unittest.expectedFailure
    def test_optimize_grid_maximize_private_stats(self):
        """
        Grid search strips `_`-prefixed keys (`_trades` etc.) from the stats it
        passes to `maximize`, so reading them raises `KeyError`. SAMBO passes them.

        https://github.com/ryanovovo/ST-final-project/issues/18
        """
        bt = Backtest(GOOG.iloc[:100], SmaCross)
        # A single combination, as an error raised while other batches are
        # still being queued leaks their shared memory until the process exits
        _, heatmap = bt.optimize(fast=[2], slow=[10], return_heatmap=True,
                                 maximize=lambda stats: len(stats['_trades']))
        self.assertEqual(heatmap.to_dict(), {(2, 10): len(bt.run(fast=2, slow=10)['_trades'])})

    @unittest.skipUnless(sys.platform.startswith('linux'), "pickling requires the fork start method")
    @unittest.expectedFailure
    def test_optimize_lambda_commission(self):
        """
        `optimize` pickles the backtest for worker processes, which fails with
        an obscure pickling error when `commission` is a lambda.

        Should the fix raise a clear error instead, assert that error here.
        https://github.com/ryanovovo/ST-final-project/issues/19
        """
        import backtesting
        bt = Backtest(GOOG.iloc[:100], SmaCross, commission=lambda size, price: 1.)
        # Fork explicitly, as `backtesting.Pool` falls back to threads, which
        # don't pickle, if the process already set another start method.
        # A single combination, as an error raised while other batches are
        # still being queued leaks their shared memory until the process exits
        with patch(backtesting, 'Pool', mp.get_context('fork').Pool):
            _, heatmap = bt.optimize(fast=[2], slow=[10], return_heatmap=True,
                                     maximize='Equity Final [$]')
        self.assertEqual(heatmap.to_dict(), {(2, 10): bt.run(fast=2, slow=10)['Equity Final [$]']})

    @unittest.skipUnless(sys.platform.startswith('linux'), "pickling requires the fork start method")
    @unittest.expectedFailure
    def test_optimize_local_strategy(self):
        """
        `optimize` pickles the backtest for worker processes, which fails with
        an obscure pickling error when the strategy class is defined locally.

        Should the fix raise a clear error instead, assert that error here.
        https://github.com/ryanovovo/ST-final-project/issues/19
        """
        class LocalSmaCross(SmaCross):
            pass

        import backtesting
        bt = Backtest(GOOG.iloc[:100], LocalSmaCross)
        # Fork explicitly, as `backtesting.Pool` falls back to threads, which
        # don't pickle, if the process already set another start method.
        # A single combination, as an error raised while other batches are
        # still being queued leaks their shared memory until the process exits
        with patch(backtesting, 'Pool', mp.get_context('fork').Pool):
            _, heatmap = bt.optimize(fast=[2], slow=[10], return_heatmap=True,
                                     maximize='Equity Final [$]')
        self.assertEqual(heatmap.to_dict(), {(2, 10): bt.run(fast=2, slow=10)['Equity Final [$]']})

    @unittest.expectedFailure
    def test_optimize_string_column(self):
        """
        `optimize` crashes when data has a string column: on pandas 3 it is
        `StringDtype`, which has no `.base` to allocate shared memory with.

        https://github.com/ryanovovo/ST-final-project/issues/19
        """
        data = GOOG.iloc[:100]
        # Explicit dtype, as pandas 2 would make it an object column, which works
        bt = Backtest(data.assign(extra=pd.Series('A', index=data.index, dtype='string')),
                      SmaCross)
        _, heatmap = bt.optimize(fast=[2], slow=[10], return_heatmap=True,
                                 maximize='Equity Final [$]')
        self.assertEqual(heatmap.to_dict(), {(2, 10): bt.run(fast=2, slow=10)['Equity Final [$]']})

    @unittest.expectedFailure
    def test_string_indicator_as_attribute(self):
        """
        A string-valued indicator assigned to a strategy attribute crashes
        `run()` with `ValueError: could not convert string to float`.

        Should the fix reject such indicators in `I()` instead, assert that error here.
        https://github.com/ryanovovo/ST-final-project/issues/35
        """
        data = GOOG.iloc[:100]
        labels = np.where(data.Close > data.Close.mean(), 'up', 'down')
        seen = []

        class S(Strategy):
            def init(self):
                self.label = self.I(lambda c: np.where(c > c.mean(), 'up', 'down'), self.data.Close)

            def next(self):
                seen.append(str(self.label[-1]))

        Backtest(data, S).run()
        self.assertEqual(seen, labels[1:].tolist())

    @staticmethod
    def _buy_and_hold_stats(rule):
        """Stats of buying and holding GOOG resampled to `rule` bars."""
        class BuyAndHold(Strategy):
            def init(self):
                pass

            def next(self):
                if not self.position:
                    self.buy()

        return Backtest(GOOG.resample(rule).agg(OHLCV_AGG).dropna(), BuyAndHold).run()

    def test_annualized_return_standard_periods(self):
        """
        Preconditions of `test_annualized_return_nonstandard_periods`: on daily,
        weekly and monthly bars, which are annualized right, the annualized return
        of buying and holding is within a percentage point of its CAGR. They are
        checked here, in a passing test, as a failed assertion in a test marked
        `expectedFailure` would go unnoticed. This also guards a fix against
        changing the results of these periods.

        https://github.com/ryanovovo/ST-final-project/issues/16
        """
        for rule in ('D', 'W', 'ME'):
            with self.subTest(rule=rule):
                stats = self._buy_and_hold_stats(rule)
                self.assertAlmostEqual(stats['Return (Ann.) [%]'], stats['CAGR [%]'], delta=1)

    @unittest.expectedFailure
    def test_annualized_return_nonstandard_periods(self):
        """
        Bars of periods other than 1, 7, 31 or 365 days are annualized as if 252 or 365 made a year.

        This inflates the annualized return, and the volatility and ratios computed from it.
        https://github.com/ryanovovo/ST-final-project/issues/16
        """
        for rule in ('2D', '2W', 'QE', '2QE'):
            with self.subTest(rule=rule):
                stats = self._buy_and_hold_stats(rule)
                self.assertAlmostEqual(stats['Return (Ann.) [%]'], stats['CAGR [%]'], delta=1)

    def test_random_ohlc_data_random_state_is_reproducible(self):
        """
        The same `random_state` gives the same data, and another one other data.
        A counter-example to guard a fix of `test_random_ohlc_data_random_state_draws_differ`
        against simply ignoring `random_state`.

        https://github.com/ryanovovo/ST-final-project/issues/20
        """
        data = GOOG.iloc[:100]

        def draws(random_state):
            generator = random_ohlc_data(data, random_state=random_state)
            return [next(generator) for _ in range(2)]

        for draw, same_draw in zip(draws(1), draws(1)):
            assert_frame_equal(draw, same_draw)
        self.assertFalse(draws(1)[0].equals(draws(2)[0]))

    @unittest.expectedFailure
    def test_random_ohlc_data_random_state_draws_differ(self):
        """
        With a fixed `random_state`, `random_ohlc_data` yields the same data on every draw.

        https://github.com/ryanovovo/ST-final-project/issues/20
        """
        generator = random_ohlc_data(GOOG.iloc[:100], random_state=1)
        self.assertFalse(next(generator).equals(next(generator)))

    @unittest.expectedFailure
    def test_random_ohlc_data_frac(self):
        """
        `random_ohlc_data` raises `ValueError: Length mismatch` for any `frac` other
        than 1, though the docs say that values greater than 1 oversample.

        https://github.com/ryanovovo/ST-final-project/issues/20
        """
        data = GOOG.iloc[:100]
        for frac in (.5, 2):
            with self.subTest(frac=frac):
                new_data = next(random_ohlc_data(data, frac=frac, random_state=0))
                self.assertEqual(new_data.shape, (frac * len(data), len(data.columns)))

    @unittest.expectedFailure
    def test_FractionalBacktest_unsorted_data(self):
        """
        `FractionalBacktest` runs on its own copy of the data, which it doesn't
        sort like `Backtest` does, so unsorted data is backtested in its given order.

        https://github.com/ryanovovo/ST-final-project/issues/20
        """
        # As `TestBacktest.test_data_unsorted_index_is_sorted`
        data = GOOG.iloc[:100]
        expected = FractionalBacktest(data, SmaCross, fractional_unit=.01,
                                      finalize_trades=True).run(fast=2, slow=5)

        with self.assertWarnsRegex(UserWarning, 'not sorted in ascending order'):
            bt = FractionalBacktest(data.iloc[::-1], SmaCross, fractional_unit=.01,
                                    finalize_trades=True)
        stats = bt.run(fast=2, slow=5)
        self.assertEqual(stats['Start'], data.index[0])
        self.assertEqual(stats['End'], data.index[-1])
        assert_frame_equal(stats._trades, expected._trades)
        assert_frame_equal(stats._equity_curve, expected._equity_curve)

    @unittest.expectedFailure
    def test_FractionalBacktest_without_volume(self):
        """
        `FractionalBacktest` raises `KeyError: 'Volume'` on data without
        a `Volume` column, which `Backtest` takes as optional.

        https://github.com/ryanovovo/ST-final-project/issues/20
        """
        data = GOOG.iloc[:100]
        expected = FractionalBacktest(data, SmaCross, fractional_unit=.01,
                                      finalize_trades=True).run(fast=2, slow=5)

        stats = FractionalBacktest(data.drop(columns='Volume'), SmaCross, fractional_unit=.01,
                                   finalize_trades=True).run(fast=2, slow=5)
        assert_frame_equal(stats._trades, expected._trades)
        assert_frame_equal(stats._equity_curve, expected._equity_curve)

    @unittest.expectedFailure
    def test_TrailingStrategy_atr_no_lookahead(self):
        """
        `TrailingStrategy` back-fills the ATR of its first `periods` bars, so
        their trailing stop-loss is set from the ranges of bars still to come.

        https://github.com/ryanovovo/ST-final-project/issues/36
        """
        n = 300
        close = np.full(n, 1000.)

        def stop_losses(spike):
            """Stop-losses set on the bars before bar 50, which has a `spike` in its high."""
            high = close + .5
            high[50] += spike
            df = pd.DataFrame({'Open': close, 'High': high, 'Low': close - .5, 'Close': close},
                              index=pd.date_range('2020', periods=n))
            sls = {}

            class S(TrailingStrategy):
                def next(self):
                    super().next()
                    if not self.position:
                        self.buy(size=1)
                    elif len(self.data) <= 50:
                        sls[len(self.data) - 1] = self.trades[0].sl

            Backtest(df, S).run()
            return pd.Series(sls)

        pd.testing.assert_series_equal(stop_losses(spike=500), stop_losses(spike=0))

    @unittest.expectedFailure
    def test_TrailingStrategy_long_sl_not_negative(self):
        """
        `TrailingStrategy` sets a long trade's stop-loss `n_atr` ATRs below the close,
        which on volatile, low-priced data is negative and crashes `run()` with `AssertionError`.

        Should the fix raise a clear error instead, assert that error here.
        https://github.com/ryanovovo/ST-final-project/issues/36
        """
        n = 300
        close = 10 + np.sin(np.arange(n)) * .1
        df = pd.DataFrame({'Open': close, 'High': close + 3, 'Low': close - 3, 'Close': close},
                          index=pd.date_range('2020', periods=n))
        sls = []

        class S(TrailingStrategy):
            def next(self):
                super().next()
                if not self.position:
                    self.buy(size=1)
                sls.extend(trade.sl for trade in self.trades)

        Backtest(df, S).run()
        self.assertTrue(sls)
        self.assertTrue(all(sl is None or sl > 0 for sl in sls), sls)

    @unittest.expectedFailure
    def test_resample_apply_shallow_call_stack(self):
        """
        `resample_apply` looks for a calling `Strategy` up to four frames up the call stack,
        and raises `AttributeError` when the stack is shallower, as when called from a function
        at a script's module level.

        https://github.com/ryanovovo/ST-final-project/issues/37
        """
        series = GOOG.Close.iloc[:100]
        outcome = {}
        done = threading.Event()

        def shallow():
            try:
                outcome['result'] = resample_apply('W', SMA, series, 3)
            except Exception as e:
                outcome['error'] = e
            finally:
                done.set()

        # A new low-level thread starts with an empty call stack, as a script's module level does
        _thread.start_new_thread(shallow, ())
        done.wait()
        if 'error' in outcome:
            raise outcome['error']
        # Called deeper in the stack, here, it works
        pd.testing.assert_series_equal(outcome['result'], resample_apply('W', SMA, series, 3))

    @unittest.expectedFailure
    def test_resample_apply_partial(self):
        """
        `resample_apply` names its wrapper after `func.__name__`, which a
        `functools.partial` doesn't have, so it raises `AttributeError`.

        Should the fix raise a clear error instead, assert that error here.
        https://github.com/ryanovovo/ST-final-project/issues/37
        """
        class S(Strategy):
            def init(self):
                self.sma = resample_apply('W', SMA, self.data.Close, 3)
                self.sma_partial = resample_apply('W', partial(SMA, n=3), self.data.Close)

            def next(self):
                pass

        stats = Backtest(GOOG.iloc[:100], S).run()
        np.testing.assert_array_equal(stats._strategy.sma_partial, stats._strategy.sma)

    @unittest.expectedFailure
    def test_compute_stats_trades_equity_while_open(self):
        """
        `compute_stats(trades=...)` adds a trade's whole PnL to the equity on its entry bar,
        so the equity curve and drawdowns don't follow the price while the trade is open.

        https://github.com/ryanovovo/ST-final-project/issues/38
        """
        class OneTrade(Strategy):
            def init(self):
                pass

            def next(self):
                if len(self.data) == 10:
                    self.buy(size=1)
                if len(self.data) == 60:
                    self.position.close()

        data = GOOG.iloc[:100]
        stats = Backtest(data, OneTrade).run()
        # All trades, so the same statistics, as in `TestLib.test_compute_stats_without_trades`
        same_stats = compute_stats(stats=stats, trades=stats._trades, data=data)
        np.testing.assert_allclose(same_stats._equity_curve.Equity, stats._equity_curve.Equity)
        self.assertAlmostEqual(same_stats['Max. Drawdown [%]'], stats['Max. Drawdown [%]'])


class TestDocs(TestCase):
    DOCS_DIR = os.path.join(os.path.dirname(__file__), '..', '..', 'doc')

    @unittest.skipUnless(os.path.isdir(DOCS_DIR), "docs dir doesn't exist")
    @unittest.skipUnless(sys.platform.startswith('linux'), "test_examples requires mp.start_method=fork")
    def test_examples(self):
        import backtesting
        examples = glob(os.path.join(self.DOCS_DIR, 'examples', '*.py'))
        self.assertGreaterEqual(len(examples), 4)
        with chdir(gettempdir()), \
                patch(backtesting, 'Pool', mp.get_context('fork').Pool), \
                self.assertWarnsRegex(UserWarning, 'finalize_trades=True'):
            for file in examples:
                with self.subTest(example=os.path.basename(file)):
                    run_path(file)

    def test_backtest_run_docstring_contains_stats_keys(self):
        stats = Backtest(SHORT_DATA, SmaCross).run()
        for key in stats.index:
            self.assertIn(key, _Backtest.run.__doc__)

    def test_readme_contains_stats_keys(self):
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'README.md'), encoding='utf-8') as f:
            readme = f.read()
        stats = Backtest(SHORT_DATA, SmaCross).run()
        for key in stats.index:
            self.assertIn(key, readme)


class TestRegressions(TestCase):
    def test_gh_521(self):
        class S(_S):
            def next(self):
                if self.data.Close[-1] == 100:
                    self.buy(size=1, sl=90)

        arr = np.r_[100, 100, 100, 50, 50]
        df = pd.DataFrame({'Open': arr, 'High': arr, 'Low': arr, 'Close': arr})
        with self.assertWarnsRegex(UserWarning, 'index is not datetime'):
            bt = Backtest(df, S, cash=100, trade_on_close=True)
        with self.assertWarnsRegex(UserWarning, 'margin'):
            self.assertEqual(bt.run()._trades['ExitPrice'][0], 50)

    def test_stats_annualized(self):
        stats = Backtest(GOOG.resample('W').agg(OHLCV_AGG), SmaCross).run()
        self.assertFalse(np.isnan(stats['Return (Ann.) [%]']))
        self.assertEqual(round(stats['Return (Ann.) [%]']), -3)

    def test_cancel_orders(self):
        class S(_S):
            def next(self):
                self.buy(sl=1, tp=1e3)
                if self.position:
                    self.position.close()
                    for order in self.orders:
                        order.cancel()

        Backtest(SHORT_DATA, S).run()

    def test_trade_on_close_closes_trades_on_close(self):
        def coro(strat):
            yield strat.buy(size=1, sl=90) and strat.buy(size=1, sl=80)
            assert len(strat.trades) == 2
            yield strat.trades[0].close()
            yield

        arr = np.r_[100, 101, 102, 50, 51]
        df = pd.DataFrame({
            'Open': arr - 10,
            'Close': arr, 'High': arr, 'Low': arr})
        with self.assertWarnsRegex(UserWarning, 'index is not datetime'):
            trades = TestStrategy._Backtest(coro, df, cash=250, trade_on_close=True).run()._trades
            # trades = Backtest(df, S, cash=250, trade_on_close=True).run()._trades
            self.assertEqual(trades['EntryBar'][0], 1)
            self.assertEqual(trades['ExitBar'][0], 2)
            self.assertEqual(trades['EntryPrice'][0], 101)
            self.assertEqual(trades['ExitPrice'][0], 102)
            self.assertEqual(trades['EntryBar'][1], 1)
            self.assertEqual(trades['ExitBar'][1], 3)
            self.assertEqual(trades['EntryPrice'][1], 101)
            self.assertEqual(trades['ExitPrice'][1], 40)

        with self.assertWarnsRegex(UserWarning, 'index is not datetime'):
            trades = TestStrategy._Backtest(coro, df, cash=250, trade_on_close=False).run()._trades
            # trades = Backtest(df, S, cash=250, trade_on_close=False).run()._trades
            self.assertEqual(trades['EntryBar'][0], 2)
            self.assertEqual(trades['ExitBar'][0], 3)
            self.assertEqual(trades['EntryPrice'][0], 92)
            self.assertEqual(trades['ExitPrice'][0], 40)
            self.assertEqual(trades['EntryBar'][1], 2)
            self.assertEqual(trades['ExitBar'][1], 3)
            self.assertEqual(trades['EntryPrice'][1], 92)
            self.assertEqual(trades['ExitPrice'][1], 40)

    def test_trades_dates_match_prices(self):
        bt = Backtest(EURUSD, SmaCross, trade_on_close=True)
        trades = bt.run()._trades
        self.assertEqual(EURUSD.Close[trades['ExitTime']].tolist(),
                         trades['ExitPrice'].tolist())

    def test_sl_always_before_tp(self):
        class S(_S):
            def next(self):
                i = len(self.data.index)
                if i == 4:
                    self.buy()
                if i == 5:
                    t = self.trades[0]
                    t.sl = 105
                    t.tp = 107.9

        trades = Backtest(SHORT_DATA, S).run()._trades
        self.assertEqual(trades['ExitPrice'].iloc[0], 104.95)

    def test_stop_entry_and_tp_in_same_bar(self):
        class S(_S):
            def next(self):
                i = len(self.data.index)
                if i == 3:
                    self.sell(stop=108, tp=105, sl=113)

        trades = Backtest(SHORT_DATA, S).run()._trades
        self.assertEqual(trades['ExitBar'].iloc[0], 3)
        self.assertEqual(trades['ExitPrice'].iloc[0], 105)

    def test_optimize_datetime_index_with_timezone(self):
        data: pd.DataFrame = GOOG.iloc[:100]
        data.index = data.index.tz_localize('Asia/Kolkata')
        res = Backtest(data, SmaCross).optimize(fast=range(2, 3), slow=range(4, 5))
        self.assertGreater(res['# Trades'], 0)

    def test_sl_tp_values_in_trades_df(self):
        class S(_S):
            def next(self):
                self.next = lambda: None
                self.buy(size=1, tp=111)
                self.buy(size=1, sl=99)

        trades = Backtest(SHORT_DATA, S).run()._trades
        self.assertEqual(trades['SL'].fillna(0).tolist(), [0, 99])
        self.assertEqual(trades['TP'].fillna(0).tolist(), [111, 0])

    def test_sl_value_in_trades_df_when_gapped_through(self):
        # An SL that is gapped through (the bar opens beyond the stop, so the
        # fill price is worse than the stop price) must still be recorded in
        # stats._trades["SL"]. See GH issue #1340.
        class S(_S):
            def next(self):
                if len(self.data.index) == 9:
                    self.buy(size=1, sl=99.5)

        trades = Backtest(SHORT_DATA, S).run()._trades
        self.assertEqual(len(trades), 1)
        trade = trades.iloc[0]
        # The long SL (99.5) is gapped through on the next bar's open, so the
        # trade exits at that worse market price rather than at the stop price.
        self.assertEqual(trade['ExitPrice'], 99.19)
        # ... yet the SL value must be preserved in the trades data frame.
        self.assertEqual(trade['SL'], 99.5)
