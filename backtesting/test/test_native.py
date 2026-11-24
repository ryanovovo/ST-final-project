import multiprocessing as mp
import pickle
import unittest
import warnings
from functools import partial
from importlib import import_module
from itertools import product
from unittest.mock import patch

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal, assert_series_equal

from backtesting import Backtest, Strategy, UnsupportedEngineFeatureError
from backtesting.backtesting import Order, Position, Trade
from backtesting.test import GOOG


class NoOp(Strategy):
    def init(self):
        pass

    def next(self):
        pass


class FixedMarket(NoOp):
    units = 1

    def next(self):
        orders = {2: -5, 6: 12, 10: -7, 15: -3, 20: 3}
        size = orders.get(len(self.data) - 1, 0) * self.units
        if size:
            (self.buy if size > 0 else self.sell)(size=abs(size))


class TestNativeBuild(unittest.TestCase):
    def test_noop_matches_python(self):
        _native = import_module('backtesting._native')
        data = GOOG.iloc[:20]
        for finalize_trades in (False, True):
            with self.subTest(finalize_trades=finalize_trades):
                options = dict(cash=12345.67, finalize_trades=finalize_trades)
                expected = Backtest(data, NoOp, **options).run()
                actual = Backtest(data, NoOp, engine='rust', **options).run()
                self.assertEqual(actual['# Trades'], 0)
                assert_frame_equal(actual['_equity_curve'], expected['_equity_curve'], check_exact=True)

                # The output backfills missing equity, so also check the native per-bar buffer.
                self.assertIsInstance(actual['_strategy']._broker._core, _native.Broker)
                np.testing.assert_array_equal(actual['_strategy']._broker._equity,
                                              expected['_strategy']._broker._equity)

    def test_unsupported_settings_fail_before_strategy_init(self):
        class MustNotInit(NoOp):
            def init(self):
                raise AssertionError('Strategy.init ran before settings were rejected')

        cases = (
            ('spread', 1),
            ('commission', lambda size, price: 0),
            ('margin', .5),
            ('trade_on_close', True),
            ('hedging', True),
            ('exclusive_orders', True),
            ('cash', np.inf),
        )
        for name, value in cases:
            with self.subTest(setting=name, value=value):
                with self.assertRaisesRegex(UnsupportedEngineFeatureError, name):
                    Backtest(GOOG.iloc[:20], MustNotInit, engine='rust', **{name: value}).run()

    def test_strategy_not_implemented_error_propagates(self):
        class NotImplementedStrategy(NoOp):
            def next(self):
                raise error

        error = NotImplementedError('strategy is incomplete')
        for engine in ('python', 'rust'):
            with self.subTest(engine=engine), self.assertRaises(NotImplementedError) as caught:
                Backtest(GOOG.iloc[:20], NotImplementedStrategy, engine=engine).run()
            self.assertIs(caught.exception, error)

    def test_noop_with_unusual_ohlc_matches_python(self):
        data = GOOG.iloc[:10]
        cases = {
            'negative prices': data.assign(Open=-data.Open, Close=-data.Close,
                                           High=-data.Low, Low=-data.High),
            'high below low': data.assign(High=data.Low, Low=data.High),
        }
        for case, prices in cases.items():
            with self.subTest(case=case):
                expected = Backtest(prices, NoOp, engine='python').run()
                actual = Backtest(prices, NoOp, engine='rust').run()
                assert_frame_equal(actual['_equity_curve'], expected['_equity_curve'], check_exact=True)
                assert_frame_equal(actual['_trades'], expected['_trades'], check_exact=True)
                self.assertEqual(actual['# Trades'], 0)

    def test_cancel_filled_order_raises_at_call_in_both_engines(self):
        class CancelFilled(NoOp):
            observed_bars = None

            def init(self):
                self.order = self.buy(size=1)

            def next(self):
                self.observed_bars.append((len(self.data) - 1, len(self.trades)))
                self.order.cancel()

        for engine in ('python', 'rust'):
            with self.subTest(engine=engine):
                observed_bars = []
                with self.assertRaisesRegex(ValueError, 'list.remove'):
                    Backtest(GOOG.iloc[:5], CancelFilled, engine=engine).run(observed_bars=observed_bars)
                self.assertEqual(observed_bars, [(1, 1)])

    def test_nonpositive_prices_remain_unsupported_for_trading(self):
        class Enter(NoOp):
            def init(self):
                self.buy(size=1)

        data = GOOG.iloc[:5].copy()
        data['Open'] = -data.Open
        with self.assertRaisesRegex(UnsupportedEngineFeatureError, 'positive prices for market trading'):
            Backtest(data, Enter, engine='rust').run()

    def test_market_orders_match_python(self):
        tags = [{'side': 'first'}, ['second'], object(), 'close first', 'final bar']
        open_prices = np.array([101, 102, 107, 98, 114, 96, 109, 106, 99, 103])
        close_prices = np.array([100, 106, 104, 112, 101, 108, 110, 103, 106, 102])
        data = pd.DataFrame(dict(Open=open_prices, Close=close_prices,
                                 High=np.maximum(open_prices, close_prices) + 1,
                                 Low=np.minimum(open_prices, close_prices) - 1),
                            index=pd.date_range('2026-01-01', periods=len(open_prices)))

        class Market(Strategy):
            direction = 1

            def init(self):
                # Init sees the full data and may queue an order before the first broker step.
                self.mark_in_init = self.equity
                self.observations = []
                self.first = self.enter(2, tags[0])
                assert self.orders[0] is self.first

            def enter(self, size, tag):
                return (self.buy if self.direction > 0 else self.sell)(size=size, tag=tag)

            def exit(self, size, tag):
                return (self.sell if self.direction > 0 else self.buy)(size=size, tag=tag)

            def next(self):
                bar = len(self.data) - 1
                if bar == 1:
                    self.first_trade = self.trades[0]
                    assert isinstance(self.first, Order)
                    assert isinstance(self.first_trade, Trade)
                    assert isinstance(self.position, Position)
                    assert self.first_trade.tag is tags[0]
                    assert not self.orders
                    self.enter(3, tags[1])
                elif bar == 2:
                    assert self.trades[0] is self.first_trade
                    self.exit(6, tags[2])  # Net both trades in FIFO order, then reverse one unit.
                elif bar == 3:
                    assert self.closed_trades[0] is self.first_trade
                    assert self.first_trade.exit_bar == bar
                    assert self.first_trade.exit_time == self.data.index[-1]
                    assert self.first.size == 2 * self.direction
                    self.exit(2, tags[3])
                elif bar == 4:
                    target = self.trades[-1]
                    target.close()
                    target.close()  # Multiple close orders leave one closed trade.
                    assert self.orders[0].parent_trade is target and not self.orders[0].is_contingent
                    assert self.orders[0].tag is target.tag
                    pending = self.orders[0]
                    assert self.orders[0] is pending
                elif bar == 5:
                    self.position.close()
                elif bar == 7:
                    self.enter(1, tags[1])
                elif bar == 9:
                    # Finalizing prioritizes closing the open trade, then fills the last order.
                    self.exit(1, tags[4])

                self.observations.append((
                    self.equity, self.position.size, self.position.pl, self.position.pl_pct,
                    [order.size for order in self.orders],
                    [(trade.size, trade.entry_bar, trade.entry_price, trade.pl,
                      trade.pl_pct, trade.value) for trade in self.trades],
                ))

        for direction, finalize, spread, commission in product(
                (1, -1), (False, True), (0, .015), (0, .002, (2.5, 0), (1, -.002))):
            with self.subTest(direction=direction, finalize=finalize, spread=spread, commission=commission):
                options = dict(cash=10_000, spread=spread, commission=commission,
                               finalize_trades=finalize)
                results = []
                messages = []
                for engine in ('python', 'rust'):
                    with warnings.catch_warnings(record=True) as caught:
                        warnings.simplefilter('always')
                        results.append(Backtest(data, Market, engine=engine, **options).run(direction=direction))
                    messages.append([(item.category, str(item.message)) for item in caught])
                expected, actual = results
                self.assertEqual(messages[0], messages[1])
                self.assertEqual(actual['_strategy'].mark_in_init, expected['_strategy'].mark_in_init)
                self.assertEqual(actual['_strategy'].observations, expected['_strategy'].observations)
                self.assertEqual(actual['_strategy']._broker._cash, expected['_strategy']._broker._cash)
                for field in ('_trades', '_equity_curve'):
                    assert_frame_equal(actual[field], expected[field], check_exact=True)
                assert_series_equal(actual.drop(['_strategy', '_trades', '_equity_curve']),
                                    expected.drop(['_strategy', '_trades', '_equity_curve']),
                                    check_exact=False, rtol=1e-9, atol=1e-6)

                trades = actual['_trades']
                self.assertEqual(trades['EntryBar'].tolist()[:2], [1, 2])
                self.assertEqual(trades['ExitBar'].tolist()[:2], [3, 3])
                if finalize:
                    self.assertEqual(trades.iloc[-1]['ExitBar'], 9)
                    self.assertEqual(trades.iloc[-1]['ExitPrice'], open_prices[-1])
                    self.assertIs(actual['_strategy'].trades[-1].tag, tags[4])

    def test_float_prices_preserve_trade_scalars_and_commission_sum(self):
        # Noninteger prices expose differences in Python 3.12's float sum().
        for seed in range(16):
            prices = 100 + np.random.default_rng(seed).normal(size=(24, 2))
            data = pd.DataFrame(dict(Open=prices[:, 0], Close=prices[:, 1],
                                     High=prices.max(axis=1) + 1,
                                     Low=prices.min(axis=1) - 1),
                                index=pd.date_range('2026-01-01', periods=len(prices)))
            with self.subTest(seed=seed):
                results = [Backtest(data, FixedMarket, engine=engine, cash=10_000,
                                    commission=.002, spread=.003, finalize_trades=True).run()
                           for engine in ('python', 'rust')]
                expected, actual = results
                assert_frame_equal(actual['_trades'], expected['_trades'], check_exact=True)
                assert_frame_equal(actual['_equity_curve'], expected['_equity_curve'], check_exact=True)
                self.assertEqual(actual['Commissions [$]'], expected['Commissions [$]'])
                for left, right in zip(expected['_strategy'].closed_trades,
                                       actual['_strategy'].closed_trades):
                    for attribute in ('_commissions', 'pl', 'pl_pct', 'value'):
                        self.assertIs(type(getattr(right, attribute)), type(getattr(left, attribute)))
                        self.assertEqual(getattr(right, attribute), getattr(left, attribute))

    def test_optimize_after_run_omits_native_results_from_workers(self):
        # Use real process serialization even on platforms defaulting to threads.
        context = 'fork' if 'fork' in mp.get_all_start_methods() else 'spawn'
        pool = partial(mp.get_context(context).Pool, processes=2)
        data = GOOG.iloc[:24]
        optimized = []

        def fail_maximize(stats):
            raise RuntimeError('maximize failed')

        with patch('backtesting.Pool', pool):
            for engine in ('python', 'rust'):
                backtest = Backtest(data, FixedMarket, engine=engine,
                                    commission=.002, spread=.003, finalize_trades=True)
                initial = backtest.run()
                stats, heatmap = backtest.optimize(units=[1, 2], maximize='Equity Final [$]',
                                                   return_heatmap=True)
                self.assertEqual(initial['_strategy'].units, 1)
                self.assertIs(backtest._results, stats)
                repeated, repeated_heatmap = backtest.optimize(
                    units=[1, 2], maximize='Equity Final [$]', return_heatmap=True)
                assert_series_equal(repeated_heatmap, heatmap, check_exact=True)
                assert_frame_equal(repeated['_trades'], stats['_trades'], check_exact=True)
                with self.assertRaisesRegex(RuntimeError, 'maximize failed'):
                    backtest.optimize(units=[1], maximize=fail_maximize)
                self.assertIs(backtest._results, repeated)
                optimized.append((stats, heatmap))
        expected, actual = optimized
        assert_series_equal(actual[1], expected[1], check_exact=True)
        assert_frame_equal(actual[0]['_trades'], expected[0]['_trades'], check_exact=True)
        self.assertEqual(actual[0]['Equity Final [$]'], expected[0]['Equity Final [$]'])

    def test_direct_rust_result_pickling_fails_explicitly(self):
        result = Backtest(GOOG.iloc[:5], NoOp, engine='rust').run()
        with self.assertRaisesRegex(UnsupportedEngineFeatureError, 'result pickling'):
            pickle.dumps(result)

    def test_noninteger_unit_size_rejected_at_native_submission(self):
        broker = Backtest(GOOG.iloc[:5], NoOp, engine='rust').run()['_strategy']._broker
        for size in (2.5, -2.5):
            with self.subTest(size=size), self.assertRaisesRegex(ValueError, 'whole number'):
                broker.new_order(size)
        self.assertEqual(broker.orders, [])

    def test_init_ohlc_changes_are_loaded_after_init(self):
        class AdjustPrices(NoOp):
            def init(self):
                self.original_open = self.data.Open
                self.data.df['Open'] = self.original_open + 3
                self.buy(size=1)

        data = GOOG.iloc[:10].copy()
        expected = Backtest(data, AdjustPrices, finalize_trades=True).run()
        actual = Backtest(data, AdjustPrices, engine='rust', finalize_trades=True).run()
        self.assertEqual(actual['_trades'].iloc[0]['EntryPrice'], data.Open.iloc[1] + 3)
        assert_frame_equal(actual['_trades'], expected['_trades'], check_exact=True)
        assert_frame_equal(actual['_equity_curve'], expected['_equity_curve'], check_exact=True)

    def test_unsupported_trading_features_fail_explicitly(self):
        class Submit(NoOp):
            order_args = {}

            def init(self):
                self.buy(**self.order_args)

        for args in ({'size': .5}, {'size': 1, 'limit': 80}, {'size': 1, 'stop': 120},
                     {'size': 1, 'sl': 80}, {'size': 1, 'tp': 120}, {'size': 2 ** 53 + 2}):
            with self.subTest(args=args):
                with self.assertRaisesRegex(UnsupportedEngineFeatureError, 'orders'):
                    Backtest(GOOG.iloc[:5], Submit, engine='rust').run(order_args=args)

        class UnsupportedAction(NoOp):
            action = None

            def init(self):
                self.buy(size=2)

            def next(self):
                self.action(self)

        for action, message in (
            (lambda s: s.trades[0].close(.5), 'partial closes'),
            (lambda s: s.sell(size=1), 'partial closes'),
            (lambda s: s.buy(size=10_000), 'insufficient margin'),
            (lambda s: s.buy(size=1).cancel(), 'Order.cancel'),
            (lambda s: setattr(s.trades[0], 'sl', 80), 'stop-loss'),
            (lambda s: setattr(s.trades[0], 'tp', 120), 'take-profit'),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(UnsupportedEngineFeatureError, message):
                    Backtest(GOOG.iloc[:5], UnsupportedAction, engine='rust').run(action=action)

        with self.assertRaisesRegex(UnsupportedEngineFeatureError, 'representable as float64'):
            data = GOOG.iloc[:5].copy()
            data['Open'] = (2 ** 53 + 1)
            Backtest(data, NoOp, engine='rust').run()

    def test_unsupported_price_dtype_uses_dedicated_exception(self):
        data = GOOG.iloc[:5].copy()
        data['Open'] = data.Open.astype(np.float32)
        with self.assertRaisesRegex(UnsupportedEngineFeatureError, 'dtype float32'):
            Backtest(data, NoOp, engine='rust').run()

    def test_bankruptcy_is_rejected(self):
        class LoseCash(NoOp):
            def init(self):
                self.sell(size=5)

        prices = np.array([100., 100., 300.])
        data = pd.DataFrame({key: prices for key in ('Open', 'High', 'Low', 'Close')},
                            index=pd.date_range('2026-01-01', periods=3))
        with self.assertRaisesRegex(UnsupportedEngineFeatureError, 'bankruptcy'):
            Backtest(data, LoseCash, cash=600, commission=.01,
                     engine='rust', finalize_trades=True).run()
