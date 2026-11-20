import unittest
from importlib import import_module

import numpy as np
from pandas.testing import assert_frame_equal

from backtesting import Backtest, Strategy
from backtesting.test import GOOG


class NoOp(Strategy):
    def init(self):
        pass

    def next(self):
        pass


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
            ('spread', .001),
            ('commission', .001),
            ('commission', (0, 0)),
            ('commission', lambda size, price: 0),
            ('margin', .5),
            ('trade_on_close', True),
            ('hedging', True),
            ('exclusive_orders', True),
        )
        for name, value in cases:
            with self.subTest(setting=name, value=value), self.assertRaisesRegex(NotImplementedError, name):
                Backtest(GOOG.iloc[:20], MustNotInit, engine='rust', **{name: value}).run()

    def test_orders_are_rejected(self):
        class Buy(NoOp):
            def next(self):
                self.buy()

        with self.assertRaisesRegex(NotImplementedError, 'orders'):
            Backtest(GOOG.iloc[:20], Buy, engine='rust').run()
