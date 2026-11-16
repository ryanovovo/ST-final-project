import unittest
from importlib import import_module

from backtesting import Backtest
from backtesting.test import GOOG
from backtesting.test._test import SmaCross


class TestNativeBuild(unittest.TestCase):
    def test_import_and_rust_selection(self):
        _native = import_module('backtesting._native')
        self.assertTrue(hasattr(_native, 'create_broker'))
        with self.assertRaisesRegex(NotImplementedError, 'issue #53'):
            Backtest(GOOG.iloc[:20], SmaCross, engine='rust').run()
