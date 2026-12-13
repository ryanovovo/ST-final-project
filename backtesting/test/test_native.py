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
    def test_zero_order_prices_keep_python_scalar_types(self):
        class ZeroPrices(NoOp):
            def next(self):
                if len(self.data) == 2:
                    self.seen = []
                    for zero in (0, 0.0, np.int64(0), np.float64(0), -0.0):
                        order = self.buy(size=1, limit=zero, stop=zero, sl=zero, tp=zero)
                        order_id = getattr(order, '_id', None)
                        # Drop and recreate a native proxy to exercise broker metadata.
                        del order
                        order = (self._broker._order(order_id) if order_id is not None
                                 else self.orders[-1])
                        self.seen.append(tuple((type(price), price, np.signbit(price))
                                               for price in (order.limit, order.stop, order.sl, order.tp)))
        expected = Backtest(GOOG.iloc[:5], ZeroPrices, finalize_trades=True).run()
        actual = Backtest(GOOG.iloc[:5], ZeroPrices, engine='rust', finalize_trades=True).run()
        self.assertEqual(actual['_strategy'].seen, expected['_strategy'].seen)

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

        with self.assertRaisesRegex(UnsupportedEngineFeatureError, 'orders'):
            Backtest(GOOG.iloc[:5], Submit, engine='rust').run(order_args={'size': 2 ** 53 + 2})

        with self.assertRaisesRegex(UnsupportedEngineFeatureError, 'representable as float64'):
            data = GOOG.iloc[:5].copy()
            data['Open'] = (2 ** 53 + 1)
            Backtest(data, NoOp, engine='rust').run()

    def test_unsupported_price_dtype_uses_dedicated_exception(self):
        data = GOOG.iloc[:5].copy()
        data['Open'] = data.Open.astype(np.float32)
        with self.assertRaisesRegex(UnsupportedEngineFeatureError, 'dtype float32'):
            Backtest(data, NoOp, engine='rust').run()

    def test_bankruptcy_matches_python(self):
        class LoseCash(NoOp):
            def init(self):
                self.sell(size=5)

        prices = np.array([100., 100., 300.])
        data = pd.DataFrame({key: prices for key in ('Open', 'High', 'Low', 'Close')},
                            index=pd.date_range('2026-01-01', periods=3))
        expected = Backtest(data, LoseCash, cash=600, commission=.01,
                            finalize_trades=True).run()
        actual = Backtest(data, LoseCash, cash=600, commission=.01,
                          engine='rust', finalize_trades=True).run()
        assert_frame_equal(actual['_trades'], expected['_trades'], check_exact=True)
        assert_frame_equal(actual['_equity_curve'], expected['_equity_curve'], check_exact=True)


FLAT_BAR = (100, 101, 99, 100)


def order_feed(*bars):
    rows = [FLAT_BAR] * 3 + list(bars)
    return pd.DataFrame(
        rows, columns=("Open", "High", "Low", "Close"),
        index=pd.date_range("2024-01-01", periods=len(rows)),
    )


class ObserveOrders(Strategy):
    def init(self):
        self.order_snapshots = {}

    def snapshot_orders(self):
        bar = len(self.data) - 1
        self.order_snapshots[bar] = tuple(
            (order.stop, order.limit, order.is_contingent) for order in self.orders
        )


class BuyStopLimit(ObserveOrders):
    trigger_rerun = False

    def next(self):
        if len(self.data) == 3:
            self.buy(size=1, stop=105, limit=104, tag="stop-limit")
            if self.trigger_rerun:
                self.buy(size=1, sl=90, tag="rerun")
        self.snapshot_orders()


class BuyLimitWithStopLoss(ObserveOrders):
    trigger_rerun = False

    def next(self):
        if len(self.data) == 3:
            self.buy(size=1, limit=100, sl=95, tag="limit-with-sl")
            if self.trigger_rerun:
                self.buy(size=1, sl=90, tag="rerun")
        self.snapshot_orders()


class BuyBracket(ObserveOrders):
    def next(self):
        if len(self.data) == 3:
            self.buy(size=1, sl=95, tp=105, tag="bracket")
            self.buy(size=1, limit=80, tag="resting")
        self.snapshot_orders()


class TestNativeOrderMatching(unittest.TestCase):
    def run_case(self, data, strategy, **parameters):
        results = []
        notices = []
        for engine in ('python', 'rust'):
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always')
                stats = Backtest(data, strategy, engine=engine, finalize_trades=True).run(**parameters)
            results.append(stats)
            notices.append([warning for warning in caught if warning.category is UserWarning])
        expected, native = results
        assert_frame_equal(native['_trades'], expected['_trades'], check_exact=True)
        assert_frame_equal(native['_equity_curve'], expected['_equity_curve'], check_exact=True)
        self.assertEqual(native['_strategy'].order_snapshots, expected['_strategy'].order_snapshots)
        self.assertEqual([str(n.message) for n in notices[1]], [str(n.message) for n in notices[0]])
        return native, notices[1]

    def trade(self, stats, tag):
        matching = stats["_trades"].loc[lambda trades: trades.Tag == tag]
        self.assertEqual(len(matching), 1)
        row = matching.iloc[0]
        self.assertEqual(row.Size, 1)
        return row

    def test_gap_stop_limit_waits_on_first_pass(self):
        stats, notices = self.run_case(
            order_feed((110, 112, 103, 108), (103, 105, 101, 103), FLAT_BAR),
            BuyStopLimit,
        )
        self.assertEqual(stats["_strategy"].order_snapshots[3], ((None, 104, False),))
        trade = self.trade(stats, "stop-limit")
        self.assertEqual((trade.EntryBar, trade.EntryPrice), (4, 103))
        self.assertEqual(notices, [])

    def test_same_bar_rerun_fills_the_cleared_stop_limit(self):
        stats, notices = self.run_case(
            order_feed((110, 112, 103, 108), (103, 105, 101, 103), FLAT_BAR),
            BuyStopLimit, trigger_rerun=True,
        )
        self.assertEqual(stats["_strategy"].order_snapshots[3], ((90, None, True),))
        trade = self.trade(stats, "stop-limit")
        self.assertEqual((trade.EntryBar, trade.EntryPrice), (3, 104))
        self.assertEqual(notices, [])

    def assert_contingent_warning(self, notices):
        self.assertEqual(len(notices), 1)
        self.assertIn("2024-01-04", str(notices[0].message))
        self.assertIn("A contingent SL/TP order would execute in the same bar",
                      str(notices[0].message))

    def test_warned_limit_stop_loss_waits_without_a_rerun(self):
        stats, notices = self.run_case(
            order_feed((102, 104, 94, 101), (98, 101, 94, 100), FLAT_BAR),
            BuyLimitWithStopLoss,
        )
        self.assert_contingent_warning(notices)
        self.assertEqual(stats["_strategy"].order_snapshots[3], ((95, None, True),))
        trade = self.trade(stats, "limit-with-sl")
        self.assertEqual((trade.EntryBar, trade.EntryPrice), (3, 100))
        self.assertEqual((trade.ExitBar, trade.ExitPrice, trade.SL), (4, 95, 95))

    def test_warned_limit_stop_loss_can_fill_on_the_same_bar_rerun(self):
        stats, notices = self.run_case(
            order_feed((102, 104, 94, 101), (98, 101, 94, 100), FLAT_BAR),
            BuyLimitWithStopLoss, trigger_rerun=True,
        )
        self.assert_contingent_warning(notices)
        self.assertEqual(stats["_strategy"].order_snapshots[3], ((90, None, True),))
        trade = self.trade(stats, "limit-with-sl")
        self.assertEqual((trade.EntryBar, trade.EntryPrice), (3, 100))
        self.assertEqual((trade.ExitBar, trade.ExitPrice, trade.SL), (3, 95, 95))

    def test_stop_loss_precedes_resting_order_and_take_profit(self):
        stats, notices = self.run_case(
            order_feed((100, 102, 98, 100), (100, 106, 94, 100), FLAT_BAR),
            BuyBracket,
        )
        snapshots = stats["_strategy"].order_snapshots
        self.assertEqual(snapshots[3], ((95, None, True), (None, 80, False), (None, 105, True)))
        self.assertEqual(snapshots[4], ((None, 80, False),))
        trade = self.trade(stats, "bracket")
        self.assertEqual((trade.EntryBar, trade.EntryPrice), (3, 100))
        self.assertEqual((trade.ExitBar, trade.ExitPrice, trade.SL, trade.TP), (4, 95, 95, 105))
        self.assertEqual(notices, [])

    def test_warning_handler_observes_current_queue_and_can_cancel(self):
        class Submit(ObserveOrders):
            instance = None

            def init(self):
                super().init()
                type(self).instance = self

            def next(self):
                if len(self.data) == 3:
                    self.entry = self.buy(size=1, limit=100, sl=95, tag='entry')
                    self.later = self.buy(size=1, tag='later')

        data = order_feed((102, 104, 94, 101), (98, 101, 94, 100), FLAT_BAR)
        for engine in ('python', 'rust'):
            with self.subTest(engine=engine):
                seen = []

                def handle_warning(*args, **kwargs):
                    strategy = Submit.instance
                    seen.append((strategy.position.size, tuple(o.tag for o in strategy.orders)))
                    strategy.later.cancel()

                with warnings.catch_warnings():
                    warnings.simplefilter('always', UserWarning)
                    warnings.showwarning = handle_warning
                    stats = Backtest(data, Submit, finalize_trades=True, engine=engine).run()
                self.assertEqual(seen, [(1, ('entry', 'entry', 'later'))])
                self.assertEqual(stats['_trades'].Tag.tolist(), ['entry'])

                with warnings.catch_warnings():
                    warnings.simplefilter('error', UserWarning)
                    with self.assertRaisesRegex(UserWarning, 'A contingent SL/TP order'):
                        Backtest(data, Submit, finalize_trades=True, engine=engine).run()
                self.assertEqual(Submit.instance.position.size, 1)
                self.assertEqual(tuple(o.tag for o in Submit.instance.orders), ('entry', 'entry', 'later'))

    def test_cancel_and_replace_contingent_orders(self):
        class Modify(NoOp):
            def init(self):
                self.tag = object()

            def next(self):
                if len(self.data) == 3:
                    order = self.buy(size=1, limit=99, stop=0, sl=0, tp=110, tag=self.tag)
                    assert (order.limit, order.stop, order.sl, order.tp) == (99, 0, 0, 110)
                    assert order is self.orders[0]
                elif len(self.data) == 4:
                    self.trade = self.trades[0]
                    old_tp = self.orders[0]
                    assert old_tp.parent_trade is self.trade and old_tp.tag is self.tag
                    self.trade.tp = 106
                    new_tp = self.orders[0]
                    assert not old_tp.is_contingent and new_tp.is_contingent
                    assert new_tp is not old_tp and self.trade.tp == 106
                    new_tp.cancel()
                    assert not new_tp.is_contingent and self.trade.tp is None
                    self.trade.sl = 98
                    self.active_sl = self.orders[0]
                elif len(self.data) == 5:
                    assert not self.orders and not self.trades
                    assert self.closed_trades[0] is self.trade
                    assert self.active_sl.is_contingent and self.active_sl.stop == self.trade.sl == 98
                    assert self.trade.exit_price == 97
                    self.trade.sl = 90  # Its previously consumed SL cannot be canceled.

        data = order_feed(FLAT_BAR, (97, 99, 95, 96), FLAT_BAR)
        for engine in ('python', 'rust'):
            with self.subTest(engine=engine), self.assertRaisesRegex(ValueError, 'list.remove'):
                Backtest(data, Modify, engine=engine).run()

    def test_stale_take_profit_raises_on_the_matching_bar(self):
        class StaleTP(NoOp):
            observations = None

            def init(self):
                self.buy(size=1)

            def next(self):
                bar = len(self.data) - 1
                if bar == 1:
                    self.trades[0].close()
                elif bar == 2:
                    self.closed_trades[0].tp = 110
                if bar >= 2:
                    self.observations.append((bar, tuple(o.limit for o in self.orders)))

        data = order_feed(FLAT_BAR, (108, 110, 106, 108))
        for engine in ('python', 'rust'):
            with self.subTest(engine=engine):
                observations = []
                with self.assertRaises(AssertionError):
                    Backtest(data, StaleTP, engine=engine).run(observations=observations)
                self.assertEqual(observations, [(2, (110,)), (3, (110,))])

    def test_issue23_unusual_ohlc_exact_oracle_replay(self):
        from backtesting.test._test import TestIssue23Oracle

        oracle = TestIssue23Oracle()
        oracle.setUp()
        swap = {'High': 'Low', 'Low': 'High'}
        cases = (
            oracle.data.rename(columns=swap),
            (-oracle.data).rename(columns=swap),
        )
        for data in cases:
            with self.subTest(negative=bool((data.Close < 0).all())):
                expected = Backtest(data, NoOp, engine='python').run()
                actual = Backtest(data, NoOp, engine='rust').run()
                self.assertEqual(expected['# Trades'], 0)
                self.assertEqual(actual['# Trades'], 0)
                assert_frame_equal(actual['_trades'], expected['_trades'])

    def test_issue23_fractional_units_normal_mode_exact_oracle_replay(self):
        from backtesting.test._test import SHORT_DATA, _FractionalUnitSizeStrategy

        for engine in ('python', 'rust'):
            with self.subTest(engine=engine):
                with self.assertRaisesRegex(AssertionError, 'size must be'):
                    Backtest(
                        SHORT_DATA, _FractionalUnitSizeStrategy,
                        engine=engine,
                    ).run()

    def test_issue23_stale_reference_errors_exact_oracle_replay(self):
        from backtesting.test._test import TestIssue23Oracle, _StaleReferenceStrategy

        oracle = TestIssue23Oracle()
        oracle.setUp()

        for operation in ('cancel', 'sl'):
            for engine in ('python', 'rust'):
                with self.subTest(operation=operation, engine=engine):
                    try:
                        Backtest(
                            oracle.data, _StaleReferenceStrategy, engine=engine,
                        ).run(operation=operation)
                    except ValueError as exc:
                        self.assertIn('list.remove', str(exc))
                        tb = exc.__traceback__
                    else:
                        self.fail('Expected ValueError')

                    bars = []
                    while tb:
                        frame = tb.tb_frame
                        if (frame.f_code.co_name == 'next'
                                and isinstance(frame.f_locals.get('self'),
                                               _StaleReferenceStrategy)):
                            bars.append(len(frame.f_locals['self'].data) - 1)
                        tb = tb.tb_next
                    self.assertEqual(bars, [7])

    def test_issue23_stale_tp_exact_oracle_replay(self):
        from backtesting.test._test import TestIssue23Oracle, _StaleReferenceStrategy

        oracle = TestIssue23Oracle()
        oracle.setUp()
        delayed = oracle.data.copy()
        delayed.iloc[11] = [109., 110., 108., 109.]

        for engine in ('python', 'rust'):
            with self.subTest(engine=engine):
                for bars in (8, 9, 10, 11):
                    with self.subTest(bars=bars):
                        result = Backtest(
                            delayed.iloc[:bars], _StaleReferenceStrategy,
                            engine=engine,
                        ).run(operation='tp', tp_price=110.)
                        strategy = result['_strategy']
                        self.assertEqual(result['# Trades'], 1)
                        self.assertEqual([o.limit for o in strategy.orders], [110.])
                        self.assertIs(strategy.orders[0].parent_trade,
                                      strategy.closed_trades[0])

                for data, bars, tp in (
                    (oracle.data, 9, 90.),
                    (delayed, 12, 110.),
                ):
                    with self.subTest(bars=bars, tp=tp):
                        with self.assertRaises(AssertionError):
                            Backtest(
                                data.iloc[:bars], _StaleReferenceStrategy,
                                engine=engine,
                            ).run(operation='tp', tp_price=tp)

                result = Backtest(
                    oracle.data, _StaleReferenceStrategy, engine=engine,
                ).run(operation='tp', tp_price=110.)
                self.assertEqual(result['# Trades'], 1)
                self.assertEqual(
                    [o.limit for o in result['_strategy'].orders], [110.])

    def test_conditional_entry_bracket_boundary_reprocessing_and_warning(self):
        class Entry(ObserveOrders):
            side = 'buy'
            entry_kind = 'stop'
            entry_price = 103.
            bracket = {}

            def next(self):
                if len(self.data) == 3:
                    submit = self.buy if self.side == 'buy' else self.sell
                    submit(size=1, **{self.entry_kind: self.entry_price}, **self.bracket)
                self.snapshot_orders()

        for side, mode, touch in product(
                ('buy', 'sell'), ('stop_tp', 'stop_sl', 'limit_tp', 'limit_sl'), (True, False)):
            long = side == 'buy'
            sl_edge, tp_edge = (95., 105.) if long else (105., 95.)
            sl_outside = np.nextafter(sl_edge, -np.inf if long else np.inf)
            tp_outside = np.nextafter(tp_edge, np.inf if long else -np.inf)
            kind = mode.split('_')[0]
            if mode == 'stop_tp':
                bracket = dict(sl=sl_outside, tp=tp_edge if touch else tp_outside)
            elif mode == 'stop_sl':
                bracket = dict(sl=sl_edge if touch else sl_outside, tp=tp_edge)
            elif mode == 'limit_tp':
                bracket = dict(tp=tp_edge if touch else tp_outside)
            else:
                bracket = dict(sl=sl_edge if touch else sl_outside)
            entry_price = (103. if long else 97.) if kind == 'stop' else (99. if long else 101.)
            reprocess = (mode == 'stop_tp' and touch) or (mode == 'stop_sl' and not touch)
            warned = touch and mode != 'stop_tp'
            with self.subTest(side=side, mode=mode, touch=touch):
                stats, notices = self.run_case(
                    order_feed((100, 105, 95, 100), FLAT_BAR, FLAT_BAR), Entry,
                    side=side, entry_kind=kind, entry_price=entry_price, bracket=bracket)
                trade = stats['_trades'].iloc[0]
                self.assertEqual((trade.EntryBar, trade.ExitBar), (3, 3 if reprocess else 5))
                self.assertEqual((trade.EntryPrice, trade.ExitPrice),
                                 (entry_price, tp_edge if reprocess else 100.))
                self.assertEqual(len(notices), int(warned))
                if warned:
                    self.assertIn('A contingent SL/TP order would execute', str(notices[0].message))
                self.assertEqual(len(stats['_strategy'].order_snapshots[3]),
                                 0 if reprocess else len(bracket))

    def test_stop_market_reruns_for_unambiguous_take_profit(self):
        class Entry(ObserveOrders):
            long = True

            def next(self):
                if len(self.data) == 3:
                    if self.long:
                        self.buy(size=1, stop=103, sl=98, tp=107)
                    else:
                        self.sell(size=1, stop=97, sl=102, tp=93)
                self.snapshot_orders()

        for long, bar, prices in (
            (True, (100, 108, 99, 104), (103, 107)),
            (False, (100, 101, 92, 96), (97, 93)),
        ):
            with self.subTest(long=long):
                results, notices = self.run_case(order_feed(bar, FLAT_BAR), Entry, long=long)
                trade = results['_trades'].iloc[0]
                self.assertEqual((trade.EntryBar, trade.ExitBar), (3, 3))
                self.assertEqual((trade.EntryPrice, trade.ExitPrice), prices)
                self.assertEqual(results['_strategy'].order_snapshots[3], ())
                self.assertEqual(notices, [])

    def test_float32_high_and_low_are_rejected_before_matching(self):
        class StopEntry(NoOp):
            def next(self):
                if len(self.data) == 3:
                    self.buy(size=1, stop=105.1)

        class StopLoss(NoOp):
            def next(self):
                if len(self.data) == 3:
                    self.buy(size=1, sl=95.3)

        cases = (
            ('High', StopEntry, order_feed((100, 105.1, 99, 104), FLAT_BAR), 'EntryBar', 3),
            ('Low', StopLoss, order_feed(FLAT_BAR, (100, 101, 95.3, 100), FLAT_BAR), 'ExitBar', 4),
        )
        for column, strategy, data, field, matching_bar in cases:
            with self.subTest(column=column):
                data[column] = data[column].astype('float32')
                stats = Backtest(data, strategy, finalize_trades=True).run()
                self.assertEqual(stats['_trades'][field].tolist(), [matching_bar])
                with self.assertRaisesRegex(UnsupportedEngineFeatureError, f'{column} dtype float32'):
                    Backtest(data, strategy, engine='rust', finalize_trades=True).run()

    def test_narrow_signed_integer_high_and_low_remain_supported(self):
        data = order_feed((110, 112, 103, 108), (103, 105, 101, 103), FLAT_BAR)
        data['High'] = data.High.astype('int16')
        data['Low'] = data.Low.astype('int32')
        stats, notices = self.run_case(data, BuyStopLimit)
        self.assertEqual(stats['_trades'].EntryBar.tolist(), [4])
        self.assertEqual(notices, [])


class TestNativePositionAccounting(unittest.TestCase):
    def compare_accounting(self, data, strategy, **kwargs):
        expected, actual = [Backtest(data, strategy, engine=e, finalize_trades=True, **kwargs).run()
                            for e in ('python', 'rust')]
        assert_frame_equal(actual['_trades'], expected['_trades'], check_exact=True)
        assert_frame_equal(actual['_equity_curve'], expected['_equity_curve'], check_exact=True)
        for name in ('Equity Final [$]', 'Commissions [$]'):
            if name in expected:
                self.assertEqual(actual[name], expected[name])
        return actual

    def test_relative_entry_and_half_close_rounding(self):
        class Relative(NoOp):
            def next(self):
                if len(self.data) == 2:
                    assert self.buy(size=.5).size == .5
                elif len(self.data) == 3:
                    self.trades[0].close(.5)

        result = self.compare_accounting(order_feed(FLAT_BAR, FLAT_BAR, FLAT_BAR), Relative, cash=1000)
        self.assertEqual(result['_trades'].Size.tolist(), [2., 3.])
        self.assertEqual(result['_trades'].ExitBar.tolist(), [3, 5])

    def test_fractional_size_includes_fixed_fee_and_float_floor_division(self):
        class Relative(NoOp):
            def init(self):
                self.buy(size=.5)

        flat_data = order_feed(FLAT_BAR)
        result = self.compare_accounting(flat_data, Relative, cash=10_000, commission=(100, 0))
        self.assertEqual(result['_trades'].Size.tolist(), [16])
        tiny_data = flat_data / 1000
        result = self.compare_accounting(tiny_data, Relative, cash=2)
        self.assertEqual(result['_trades'].Size.tolist(), [9])

    def test_partial_fifo_preserves_trade_and_resizes_linked_orders(self):
        class PartialFIFO(NoOp):
            def init(self):
                self.buy(size=2, tag='first')
                self.buy(size=5, sl=90, tp=110, tag='second')

            def next(self):
                if len(self.data) == 2:
                    self.remainder = self.trades[1]
                    self.sell(size=4)
                elif len(self.data) == 3:
                    assert self.trades == (self.remainder,)
                    assert self.remainder.size == 3
                    assert tuple((o.size, o.sl, o.tp, o.is_contingent) for o in self.orders) == (
                        (-3, None, None, True), (-3, None, None, True))

        result = self.compare_accounting(order_feed(FLAT_BAR, FLAT_BAR), PartialFIFO,
                                         cash=10_000, commission=(10, .01))
        trades = result['_trades']
        self.assertEqual(trades.Size.tolist(), [2, 2, 3])
        self.assertEqual(trades.Tag.tolist(), ['first', 'second', 'second'])
        self.assertEqual(trades.SL.iloc[-1], 90)
        self.assertEqual(trades.TP.iloc[-1], 110)
        self.assertTrue(trades.SL.iloc[:2].isna().all())
        self.assertTrue(trades.TP.iloc[:2].isna().all())

    def test_contingent_order_size_types_follow_resizing_but_not_replacement(self):
        class Resize(NoOp):
            side = 1
            relative = False

            def init(self):
                self.snapshots = []
                self.buy(size=10, sl=90, tp=110) if self.side > 0 else self.sell(
                    size=10, sl=110, tp=90)

            def snapshot(self, *orders):
                self.snapshots.append(tuple((o.size, type(o.size)) for o in orders))

            def next(self):
                reverse = self.sell if self.side > 0 else self.buy
                if len(self.data) == 2:
                    self.old_sl, self.old_tp = self.orders
                    self.snapshot(self.old_sl, self.old_tp)
                    reverse(size=.04 if self.relative else 4)
                elif len(self.data) == 3:
                    self.snapshot(self.old_sl, self.old_tp)
                    self.trades[0].sl = 88 if self.side > 0 else 112
                    self.new_sl = self.orders[0]
                    self.snapshot(self.old_sl, self.old_tp, self.new_sl)
                    self.trades[0].close(.5)
                    self.snapshot(self.orders[0])
                elif len(self.data) == 4:
                    self.snapshot(self.old_sl, self.old_tp, self.new_sl)
                    reverse(size=1)
                elif len(self.data) == 5:
                    self.snapshot(self.old_tp, self.new_sl)

        for side, relative in product((1, -1), (False, True)):
            with self.subTest(side=side, relative=relative):
                Resize.side, Resize.relative = side, relative
                stats = self.compare_accounting(
                    order_feed(FLAT_BAR, FLAT_BAR, FLAT_BAR, FLAT_BAR), Resize, cash=10_000)
                remaining = 7 if relative else 6
                size = -side * remaining
                expected = [
                    ((-side * 10., float), (-side * 10., float)),
                    ((size, int), (size, int)),
                    ((size, int), (size, int), (float(size), float)),
                    ((-side * round(remaining * .5), float),),
                    ((size, int), (-side * 3., float), (-side * 3., float)),
                    ((-side * 2., float), (-side * 2., float)),
                ]
                self.assertEqual(stats['_strategy'].snapshots, expected)
                oracle = Backtest(order_feed(FLAT_BAR, FLAT_BAR, FLAT_BAR, FLAT_BAR), Resize,
                                  engine='python', finalize_trades=True, cash=10_000).run()
                self.assertEqual(oracle['_strategy'].snapshots, expected)

    def test_warning_callback_sees_contingent_order_size_types_after_fifo(self):
        class ResizeBeforeWarning(NoOp):
            instance = None
            side = 1

            def init(self):
                type(self).instance = self
                self.buy(size=10, sl=90, tp=110) if self.side > 0 else self.sell(
                    size=10, sl=110, tp=90)

            def next(self):
                if len(self.data) == 2:
                    self.saved = self.orders
                    (self.sell if self.side > 0 else self.buy)(size=4)
                    (self.buy if self.side > 0 else self.sell)(size=1000)

        for side, engine in product((1, -1), ('python', 'rust')):
            with self.subTest(side=side, engine=engine):
                seen = []

                def warning_handler(message, category, *args, **kwargs):
                    strategy = ResizeBeforeWarning.instance
                    seen.append(tuple((o.size, type(o.size)) for o in strategy.saved))
                    strategy.saved[0].cancel()

                with warnings.catch_warnings():
                    warnings.simplefilter('always', UserWarning)
                    warnings.showwarning = warning_handler
                    Backtest(order_feed(FLAT_BAR, FLAT_BAR), ResizeBeforeWarning,
                             engine=engine, finalize_trades=True, cash=10_000).run(side=side)
                self.assertEqual(seen, [((-side * 6, int), (-side * 6, int))])

    def test_funding_warnings_preserve_observable_queue_until_delivery(self):
        class Rejection(NoOp):
            instance = None
            requested_size = .001

            def init(self):
                type(self).instance = self

            def next(self):
                if len(self.data) == 2:
                    self.order = self.buy(size=self.requested_size)

        for kind, size in (('relative-sized order', .001), ('order', 11)):
            for engine in ('python', 'rust'):
                with self.subTest(engine=engine, size=size):
                    seen = []

                    def warning_handler(message, category, *args, **kwargs):
                        strategy = Rejection.instance
                        seen.append((str(message), category, tuple(o.size for o in strategy.orders),
                                     strategy.equity, strategy._broker.margin_available))

                    run = Backtest(order_feed(FLAT_BAR, FLAT_BAR), Rejection, cash=1000,
                                   engine=engine).run
                    with warnings.catch_warnings():
                        warnings.simplefilter('always', UserWarning)
                        warnings.showwarning = warning_handler
                        stats = run(requested_size=size)
                    message = (f'time=2: Broker canceled the {kind} due to insufficient margin '
                               '(equity=1000.00, margin_available=1000.00).')
                    self.assertEqual(seen, [(message, UserWarning, (size,), 1000., 1000.)])
                    self.assertEqual(stats['# Trades'], 0)
                    self.assertEqual(stats['_strategy'].orders, ())

                    with warnings.catch_warnings():
                        warnings.simplefilter('error', UserWarning)
                        with self.assertRaisesRegex(UserWarning, 'insufficient margin'):
                            run(requested_size=size)
                    self.assertEqual(Rejection.instance.orders, (Rejection.instance.order,))

    def test_unfunded_reversal_closes_fifo_trades_before_warning(self):
        class Reverse(NoOp):
            instance = None

            def init(self):
                type(self).instance = self
                self.buy(size=5, tag='entry')

            def next(self):
                if len(self.data) == 2:
                    self.sell(size=20, tag='reversal')

        for engine in ('python', 'rust'):
            with self.subTest(engine=engine):
                seen = []

                def warning_handler(message, category, *args, **kwargs):
                    strategy = Reverse.instance
                    seen.append((category, tuple(o.tag for o in strategy.orders),
                                 tuple(t.tag for t in strategy.closed_trades), strategy.position.size))

                with warnings.catch_warnings():
                    warnings.simplefilter('always', UserWarning)
                    warnings.showwarning = warning_handler
                    result = Backtest(order_feed(FLAT_BAR), Reverse, cash=1000, engine=engine).run()
                self.assertEqual(seen, [(UserWarning, ('reversal',), ('entry',), 0)])
                self.assertEqual(result['_trades'].Size.tolist(), [5])
                self.assertFalse(Reverse.instance.orders)

    def test_fifo_after_explicit_partial_close_preserves_python_size_type(self):
        class MixedClose(NoOp):
            def init(self):
                self.buy(size=2)
                self.buy(size=5)

            def next(self):
                if len(self.data) == 2:
                    self.trades[0].close(.5)
                elif len(self.data) == 3:
                    self.sell(size=3)
                elif len(self.data) == 4:
                    assert self.trades[0].size == 3 and isinstance(self.trades[0].size, float)

        stats = self.compare_accounting(order_feed(FLAT_BAR, FLAT_BAR), MixedClose)
        self.assertEqual(stats['_trades'].Size.tolist(), [1., 1., 2., 3.])


class AccountingProgram(NoOp):
    """A fixed action stream shared by both brokers, independent of their state."""
    actions: dict = {}

    def init(self):
        self.observations = []

    def next(self):
        for action, args in self.actions.get(len(self.data) - 1, ()):
            if action == 'close':
                for trade in tuple(self.trades):
                    trade.close(args)
            elif action == 'cancel':
                for order in tuple(self.orders):
                    if not order.is_contingent:
                        order.cancel()
            else:
                (self.buy if action == 'buy' else self.sell)(**args)
        broker = self._broker
        self.observations.append((
            len(self.data) - 1,
            tuple((o.size, o.limit, o.stop, o.sl, o.tp, o.tag) for o in self.orders),
            tuple((t.size, t.entry_price, t.entry_bar, t.tag) for t in self.trades),
            broker._cash, self.equity, broker.margin_available,
        ))


class TestNativeCompleteAccounting(unittest.TestCase):
    def compare_program(self, data, actions, **options):
        results = []
        notices = []
        for engine in ('python', 'rust'):
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always', UserWarning)
                results.append(Backtest(data, AccountingProgram, engine=engine,
                                        **options).run(actions=actions))
            notices.append([(w.category, str(w.message)) for w in caught
                            if w.category is UserWarning])
        expected, actual = results
        self.assertEqual(notices[1], notices[0])
        assert_frame_equal(actual['_trades'], expected['_trades'], rtol=1e-10, atol=1e-8)
        assert_frame_equal(actual['_equity_curve'], expected['_equity_curve'],
                           rtol=1e-10, atol=1e-8)
        left = expected['_strategy'].observations
        right = actual['_strategy'].observations
        self.assertEqual(len(right), len(left))
        for oracle, native in zip(left, right):
            self.assertEqual(native[:3], oracle[:3])
            np.testing.assert_allclose(native[3:], oracle[3:], rtol=1e-10, atol=1e-8)
        return expected, actual

    def test_leverage_hedging_and_partial_closes(self):
        actions = {
            1: [('buy', dict(size=.6, sl=80, tp=140, tag='long'))],
            2: [('sell', dict(size=3, tag='short'))],
            3: [('close', .5)],
            4: [('buy', dict(size=.25, tag='relative'))],
            5: [('sell', dict(size=1000, tag='unfunded'))],
        }
        for margin, hedging, exclusive, on_close in product(
                (1., .2), (False, True), (False, True), (False, True)):
            with self.subTest(margin=margin, hedging=hedging,
                              exclusive=exclusive, trade_on_close=on_close):
                self.compare_program(
                    order_feed(*[(100 + i, 106 + i, 96 + i, 103 + i) for i in range(8)]),
                    actions, cash=1000, margin=margin, hedging=hedging,
                    exclusive_orders=exclusive, trade_on_close=on_close,
                    commission=(1, .001), spread=.002, finalize_trades=True)

    def test_trade_on_close_stop_and_contingent_prices(self):
        # A triggered stop can fill outside the current range when the previous
        # close is beyond the stop. SL/TP still use the current bar, as in v0.6.6.
        data = order_feed((100, 109, 99, 107), (100, 106, 99, 102),
                          (110, 112, 108, 111), (109, 112, 107, 110))
        actions = {3: [('buy', dict(size=2, stop=105, tp=111, tag='stop'))]}
        expected, actual = self.compare_program(data, actions, trade_on_close=True,
                                                finalize_trades=True)
        self.assertEqual(actual['_trades'].EntryPrice.tolist(), [107.])
        self.assertEqual(actual['_trades'].EntryBar.tolist(), [4])
        self.assertEqual(actual['_trades'].ExitPrice.tolist(), [111.])
        self.assertEqual(actual['_trades'].ExitBar.tolist(), [5])
        self.assertEqual(type(actual['_strategy'].closed_trades[0].exit_price),
                         type(expected['_strategy'].closed_trades[0].exit_price))

    def test_exclusive_orders_preserve_oracle_queue_mutation(self):
        actions = {1: [('buy', dict(size=1, tag='held'))],
                   2: [('buy', dict(size=1, limit=50, tag='A')),
                       ('buy', dict(size=1, tag='B')),
                       ('sell', dict(size=1, tag='C'))]}
        self.compare_program(order_feed(FLAT_BAR, FLAT_BAR, FLAT_BAR), actions,
                             exclusive_orders=True, finalize_trades=True)

    def test_bankruptcy_preserves_oracle_iteration_and_zero_tail(self):
        # The oracle closes every other trade when mutating its active list.
        data = order_feed((100, 101, 99, 100), (100, 301, 99, 300),
                          (300, 301, 299, 300), (300, 301, 299, 300))
        actions = {1: [('sell', dict(size=1, tag=str(i))) for i in range(4)]}
        expected, actual = self.compare_program(data, actions, cash=500,
                                                margin=.2, finalize_trades=True)
        self.assertEqual(actual['_trades'].Tag.tolist(), ['0', '2'])
        self.assertEqual([t.tag for t in actual['_strategy'].trades], ['1', '3'])
        self.assertEqual(actual['_strategy']._broker._cash, 0)
        np.testing.assert_array_equal(actual['_equity_curve'].Equity.iloc[4:], 0)
        for oracle, native in zip(expected['_strategy'].closed_trades,
                                  actual['_strategy'].closed_trades):
            self.assertEqual(type(native.exit_price), type(oracle.exit_price))

    def test_same_bar_brackets_include_exact_high_low_boundaries(self):
        for side, kind, boundary in product(('buy', 'sell'), ('sl', 'tp'), (True, False)):
            low_trigger = (side == 'buy') == (kind == 'sl')
            edge = 95. if low_trigger else 105.
            # One ULP beyond the bar must remain pending; touching must fill.
            trigger = edge if boundary else np.nextafter(
                edge, -np.inf if low_trigger else np.inf)
            with self.subTest(side=side, kind=kind, boundary=boundary):
                actions = {2: [(side, dict(size=1, **{kind: trigger}))]}
                _, actual = self.compare_program(
                    order_feed((100, 105, 95, 100), FLAT_BAR, FLAT_BAR),
                    actions, finalize_trades=True)
                trades = actual['_trades']
                self.assertEqual(trades.EntryBar.tolist(), [3])
                self.assertEqual(trades.ExitBar.tolist(), [3 if boundary else 5])
                self.assertEqual(trades.ExitPrice.tolist(), [edge if boundary else 100.])
                self.assertEqual(trades.Size.tolist(), [1 if side == 'buy' else -1])

    def test_margin_capacity_accepts_equality_and_rejects_one_unit_over(self):
        for side, margin, commission, over in product(
                ('buy', 'sell'), (1., .5), (0., (10., 0.)), (False, True)):
            # At price 100, ten units plus a fixed fee use the exact budget.
            fee = 0. if commission == 0 else commission[0]
            cash = (1000. + fee) * margin
            size = 10 + int(over)
            with self.subTest(side=side, margin=margin, commission=commission, over=over):
                _, actual = self.compare_program(
                    order_feed(FLAT_BAR, FLAT_BAR),
                    {1: [(side, dict(size=size))]}, cash=cash, margin=margin,
                    commission=commission, finalize_trades=True)
                self.assertEqual(actual['_trades'].Size.tolist(),
                                 [] if over else [10 if side == 'buy' else -10])
                observed = actual['_strategy'].observations[1]
                self.assertEqual(len(observed[2]), 0 if over else 1)
                self.assertEqual(observed[3], cash if over else cash - fee)

    def test_seeded_mixed_accounting(self):
        for seed in range(32):
            rng = np.random.default_rng(seed)
            rows = [(100. + i, 108. + i, 92. + i, 101. + i) for i in range(12)]
            actions = {}
            for bar in range(1, 12):
                action = int(rng.integers(0, 5))
                if action == 0:
                    actions[bar] = [('close', float(rng.choice([.25, .5, 1.])))]
                elif action == 1:
                    actions[bar] = [('cancel', None)]
                else:
                    side = 'buy' if action % 2 else 'sell'
                    kwargs = dict(size=float(rng.choice([.1, .5, 1., 3., 8.])), tag=str(bar))
                    if rng.random() < .4:
                        kwargs['limit'] = 105. if side == 'buy' else 110.
                    actions[bar] = [(side, kwargs)]
            with self.subTest(seed=seed):
                self.compare_program(order_feed(*rows), actions, cash=1000,
                                     margin=float(rng.choice([1., .1, .5])),
                                     hedging=bool(seed & 1), exclusive_orders=bool(seed & 2),
                                     trade_on_close=bool(seed & 4),
                                     finalize_trades=bool(seed & 8),
                                     commission=(1, .001), spread=.001)
