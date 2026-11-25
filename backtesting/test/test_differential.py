"""Differential test harness: Python oracle, comparisons and Hypothesis inputs (#40).

Run: uv run --locked python -m pytest backtesting/test/test_differential.py -v
"""

import json
import math
import numbers
import os
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import numpy as np
import pandas as pd
import pytest
from hypothesis import find, given, settings, strategies as st

from backtesting import Backtest, Strategy


# Comparison tolerances are provisional until issue #24 is approved.
FLOAT_TOLERANCES = {
    "EntryPrice": (1e-12, 1e-9),
    "ExitPrice": (1e-12, 1e-9),
    "Size": (1e-12, 1e-12),
}
DEFAULT_TOLERANCE = (1e-9, 1e-6)


def compare_values(expected, actual, path="result"):
    """Compare nested pandas output without skipping trades or equity curves."""
    if isinstance(expected, pd.DataFrame):
        assert isinstance(actual, pd.DataFrame), f"{path}: expected DataFrame"
        assert expected.index.equals(actual.index), f"{path}: index differs"
        assert expected.columns.equals(actual.columns), f"{path}: columns differ"
        for column in expected.columns:
            for i in range(len(expected)):
                compare_values(expected[column].iloc[i], actual[column].iloc[i],
                               f"{path}.{column}[{i}]")
        return

    if isinstance(expected, pd.Series):
        assert isinstance(actual, pd.Series), f"{path}: expected Series"
        assert expected.index.equals(actual.index), f"{path}: field names differ"
        for key in expected.index:
            # Strategy instances have identity and mutable internals; they are not
            # part of the externally observable result.
            if key != "_strategy":
                compare_values(expected[key], actual[key], f"{path}.{key}")
        return

    if isinstance(expected, np.ndarray):
        assert isinstance(actual, np.ndarray), f"{path}: expected ndarray"
        assert expected.shape == actual.shape, f"{path}: array shape differs"
        for index in np.ndindex(expected.shape):
            compare_values(expected[index], actual[index], f"{path}{index}")
        return

    if isinstance(expected, (list, tuple)):
        assert type(expected) is type(actual), f"{path}: sequence type differs"
        assert len(expected) == len(actual), f"{path}: sequence length differs"
        for i, (left, right) in enumerate(zip(expected, actual)):
            compare_values(left, right, f"{path}[{i}]")
        return

    if expected is None or actual is None:
        assert expected is actual, f"{path}: {expected!r} != {actual!r}"
        return

    if isinstance(expected, (bool, np.bool_)) or isinstance(actual, (bool, np.bool_)):
        assert isinstance(expected, (bool, np.bool_)) and isinstance(actual, (bool, np.bool_))
        assert bool(expected) == bool(actual), f"{path}: boolean differs"
        return

    if isinstance(expected, (numbers.Integral, np.integer)):
        assert isinstance(actual, (numbers.Integral, np.integer)), f"{path}: integer type differs"
        assert int(expected) == int(actual), f"{path}: {expected!r} != {actual!r}"
        return

    if isinstance(expected, (numbers.Real, np.floating)):
        assert isinstance(actual, (numbers.Real, np.floating)), f"{path}: number type differs"
        left, right = float(expected), float(actual)
        if math.isnan(left) or math.isnan(right):
            assert math.isnan(left) and math.isnan(right), f"{path}: NaN differs"
        elif math.isinf(left) or math.isinf(right):
            assert left == right, f"{path}: infinity differs"
        else:
            field = path.rsplit(".", 1)[-1].split("[", 1)[0]
            rtol, atol = FLOAT_TOLERANCES.get(field, DEFAULT_TOLERANCE)
            assert math.isclose(left, right, rel_tol=rtol, abs_tol=atol), (
                f"{path}: {expected!r} != {actual!r} (rtol={rtol}, atol={atol})"
            )
        return

    # NaT is not the same as a missing field; DataFrame/Series schema is checked above.
    if expected is pd.NaT or actual is pd.NaT:
        assert expected is pd.NaT and actual is pd.NaT, f"{path}: NaT differs"
        return

    assert type(expected) is type(actual) or expected == actual, f"{path}: type differs"
    assert expected == actual, f"{path}: {expected!r} != {actual!r}"


@dataclass
class Outcome:
    result: object = None
    error: Optional[Exception] = None
    warning_categories: tuple = ()
    error_stage: Optional[str] = None


def run_engine(data, strategy, options=None, *, engine="python"):
    """Run an isolated backtest; Rust can use this same adapter once supported."""
    kwargs = dict(options or {})
    if engine != "python":
        kwargs["engine"] = engine
    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("always")
        try:
            backtest = Backtest(data.copy(deep=True), strategy, **kwargs)
        except Exception as exc:
            return Outcome(None, exc, tuple(w.category.__name__ for w in recorded), "init")
        try:
            result = backtest.run()
            error, error_stage = None, None
        except Exception as exc:
            result, error, error_stage = None, exc, "run"
    return Outcome(result, error, tuple(w.category.__name__ for w in recorded), error_stage)


def run_python(data, strategy, options=None):
    return run_engine(data, strategy, options, engine="python")


def compare_outcomes(expected, actual, *, unsupported_reason=None):
    """Compare outcomes; only explicitly documented unsupported cases may skip."""
    if (unsupported_reason is not None and actual.error_stage == "init"
            and isinstance(actual.error, NotImplementedError)):
        return "unsupported"

    assert expected.warning_categories == actual.warning_categories, (
        f"warning categories/count differ: {expected.warning_categories} "
        f"!= {actual.warning_categories}"
    )
    if expected.error is not None or actual.error is not None:
        assert expected.error is not None and actual.error is not None, "exception differs"
        assert type(expected.error) is type(actual.error), "exception type differs"
        return "matched_exception"

    compare_values(expected.result, actual.result)
    return "matched"


def assert_equivalent(expected, actual, *, data=None, scenario="unknown",
                      options=None, artifact_dir=None):
    """Raise on a mismatch and optionally persist its exact input for replay."""
    try:
        return compare_outcomes(expected, actual)
    except AssertionError as exc:
        if artifact_dir is not None and data is not None:
            folder = Path(artifact_dir)
            folder.mkdir(parents=True, exist_ok=True)
            data.to_csv(folder / "failing_ohlc.csv", index_label="Date")
            (folder / "failure.json").write_text(
                json.dumps({"scenario": scenario, "options": options or {},
                            "error": str(exc),
                            "note": "Replay failing_ohlc.csv with the recorded strategy/options"},
                           ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        raise


class NoOp(Strategy):
    def init(self):
        pass

    def next(self):
        pass


class BuyAndClose(Strategy):
    def init(self):
        pass

    def next(self):
        if len(self.data) == 3:
            self.buy(size=1)
        elif len(self.data) == 7:
            self.position.close()


class SellAndClose(Strategy):
    def init(self):
        pass

    def next(self):
        if len(self.data) == 3:
            self.sell(size=1)
        elif len(self.data) == 7:
            self.position.close()


class LimitBuy(Strategy):
    def init(self):
        pass

    def next(self):
        if len(self.data) == 3:
            self.buy(size=1, limit=self.data.Close[-1] * 0.99)


class StopBuy(Strategy):
    def init(self):
        pass

    def next(self):
        if len(self.data) == 3:
            self.buy(size=1, stop=self.data.Close[-1] * 1.01)


class BracketBuy(Strategy):
    def init(self):
        pass

    def next(self):
        if len(self.data) == 3:
            price = self.data.Close[-1]
            self.buy(size=1, sl=price - 3, tp=price + 3)


class StopLimitBuy(Strategy):
    def init(self):
        pass

    def next(self):
        if len(self.data) == 3:
            price = self.data.Close[-1]
            self.buy(size=1, stop=price * 1.01, limit=price * 1.015)


class FractionalBuy(Strategy):
    def init(self):
        pass

    def next(self):
        if len(self.data) == 3:
            self.buy(size=0.1)


STRATEGIES = (NoOp, BuyAndClose, SellAndClose, LimitBuy, StopBuy,
              StopLimitBuy, BracketBuy, FractionalBuy)


@st.composite
def ohlc_data(draw):
    """Generate connected, valid OHLC bars and a unique DatetimeIndex."""
    n = draw(st.integers(min_value=8, max_value=20))
    start = draw(st.integers(min_value=70, max_value=130))
    movements = draw(st.lists(st.integers(-3, 3), min_size=n, max_size=n))
    gaps = draw(st.lists(st.integers(-5, 5), min_size=n, max_size=n))
    upper = draw(st.lists(st.integers(0, 3), min_size=n, max_size=n))
    lower = draw(st.lists(st.integers(0, 3), min_size=n, max_size=n))

    rows = []
    last = float(start)
    for delta, gap, above, below in zip(movements, gaps, upper, lower):
        opening = last + gap
        closing = opening + delta
        high = max(opening, closing) + above
        low = min(opening, closing) - below
        rows.append((opening, high, low, closing))
        last = closing

    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"],
                        index=pd.date_range("2024-01-01", periods=n, freq="D"))


def altered_equity(outcome):
    """Intentionally faulty Python-result adapter (never mutate the reference)."""
    assert outcome.error is None
    result = outcome.result.copy(deep=True)
    result["_equity_curve"] = outcome.result["_equity_curve"].copy(deep=True)
    curve = result["_equity_curve"]
    curve.loc[curve.index[-1], "Equity"] += 100
    return Outcome(result, warning_categories=outcome.warning_categories)


@settings(deadline=None)
@given(data=ohlc_data(), strategy=st.sampled_from(STRATEGIES))
def test_python_matches_python(data, strategy):
    options = {"cash": 10000, "commission": 0.001, "finalize_trades": True}
    left = run_python(data, strategy, options)
    right = run_python(data, strategy, options)
    if len(data) >= 12 and strategy is not NoOp:  # deliberate breakage, do not commit
        right = altered_equity(right)
    assert left.error is None, repr(left.error)
    assert_equivalent(left, right, data=data, scenario=strategy.__name__,
                      options=options, artifact_dir=os.environ.get("DIFF_FAILURE_DIR"))


def test_real_trade_and_entry_price_mutation():
    from backtesting.test import GOOG

    data = GOOG.iloc[:30]
    options = {"cash": 10000, "commission": 0.001, "finalize_trades": True}
    reference = run_python(data, BuyAndClose, options)
    target = run_python(data, BuyAndClose, options)
    assert reference.error is None and target.error is None
    assert len(reference.result["_trades"]) > 0
    assert_equivalent(reference, target)

    target.result["_trades"] = target.result["_trades"].copy(deep=True)
    target.result["_trades"].loc[target.result["_trades"].index[0], "EntryPrice"] += 10
    with pytest.raises(AssertionError, match="EntryPrice"):
        assert_equivalent(reference, target)


def test_modified_equity_is_detected(tmp_path):
    data = pd.DataFrame({"Open": [100.] * 8, "High": [102.] * 8,
                         "Low": [98.] * 8, "Close": [100.] * 8},
                        index=pd.date_range("2024-01-01", periods=8))
    reference = run_python(data, NoOp)
    assert reference.error is None
    faulty = altered_equity(run_python(data, NoOp))
    with pytest.raises(AssertionError, match="Equity"):
        assert_equivalent(reference, faulty, data=data, scenario="NoOp",
                          artifact_dir=tmp_path)
    assert (tmp_path / "failing_ohlc.csv").exists()
    assert json.loads((tmp_path / "failure.json").read_text())["scenario"] == "NoOp"
    assert len(pd.read_csv(tmp_path / "failing_ohlc.csv")) == len(data)


def test_warning_and_exception_comparison():
    warning = Outcome(warning_categories=("UserWarning",))
    with pytest.raises(AssertionError, match="warning"):
        compare_outcomes(warning, Outcome())
    with pytest.raises(AssertionError, match="exception"):
        compare_outcomes(Outcome(error=ValueError("bad")), Outcome())
    assert compare_outcomes(Outcome(error=ValueError("a")),
                            Outcome(error=ValueError("b"))) == "matched_exception"
    with pytest.raises(AssertionError, match="exception type"):
        compare_outcomes(Outcome(error=ValueError("a")),
                         Outcome(error=TypeError("a")))


def test_unsupported_requires_explicit_reason():
    reference = Outcome(result=123)
    unsupported = Outcome(error=NotImplementedError("orders"), error_stage="init")
    with pytest.raises(AssertionError, match="exception"):
        compare_outcomes(reference, unsupported)
    assert compare_outcomes(reference, unsupported,
                            unsupported_reason="orders not yet supported") == "unsupported"
    with pytest.raises(AssertionError, match="exception"):
        compare_outcomes(reference, Outcome(error=NotImplementedError("orders"),
                                            error_stage="run"),
                         unsupported_reason="orders not yet supported")


def test_hypothesis_shrinks_actual_mismatch(tmp_path):
    """Search and shrink a real comparison failure to its smallest bar count."""
    def reveals_bug(data):
        original = run_python(data, NoOp)
        faulty = altered_equity(run_python(data, NoOp))
        try:
            compare_outcomes(original, faulty)
        except AssertionError:
            return True
        return False

    minimal = find(ohlc_data(), reveals_bug,
                   settings=settings(max_examples=200, deadline=None))
    assert len(minimal) == 8
    assert (minimal["Low"] <= minimal[["Open", "Close"]].min(axis=1)).all()
    assert (minimal["High"] >= minimal[["Open", "Close"]].max(axis=1)).all()
    with pytest.raises(AssertionError, match="Equity"):
        assert_equivalent(run_python(minimal, NoOp),
                          altered_equity(run_python(minimal, NoOp)),
                          data=minimal, scenario="shrunk-NoOp", artifact_dir=tmp_path)
    assert len(pd.read_csv(tmp_path / "failing_ohlc.csv")) == 8


@given(data=ohlc_data())
@settings(deadline=None)
def test_ohlc_generator_invariants(data):
    assert (data["High"] >= data[["Open", "Close"]].max(axis=1)).all()
    assert (data["Low"] <= data[["Open", "Close"]].min(axis=1)).all()
    assert (data["Low"] > 0).all()
    assert isinstance(data.index, pd.DatetimeIndex)
    assert data.index.is_unique


def test_ohlc_generator_can_produce_gaps():
    def has_both_gap_directions(data):
        gaps = (
            data["Open"].iloc[1:].to_numpy()
            - data["Close"].iloc[:-1].to_numpy()
        )
        return (gaps > 0).any() and (gaps < 0).any()

    example = find(
        ohlc_data(),
        has_both_gap_directions,
        settings=settings(max_examples=200, deadline=None),
    )

    assert has_both_gap_directions(example)


@pytest.mark.parametrize(
    "scenario, exit_price",
    [("SL", 95.0), ("TP", 105.0)],
)
def test_bracket_order_exits_at_expected_price(scenario, exit_price):
    """Verify both SL and TP really close a trade before finalization."""
    closes = [100., 100., 100., 100.,
              exit_price, exit_price, exit_price, exit_price]

    data = pd.DataFrame(
        {
            "Open": closes,
            "High": [price + 1 for price in closes],
            "Low": [price - 1 for price in closes],
            "Close": closes,
        },
        index=pd.date_range("2024-01-01", periods=8),
    )

    outcome = run_python(
        data,
        BracketBuy,
        {"cash": 10000, "finalize_trades": True},
    )

    assert outcome.error is None, repr(outcome.error)

    trades = outcome.result["_trades"]
    assert len(trades) == 1

    trade = trades.iloc[0]
    assert trade["Size"] == 1
    assert trade["EntryBar"] == 3
    assert trade["EntryPrice"] == 100.0
    assert trade["ExitBar"] == 4
    assert trade["ExitPrice"] == exit_price
    assert trade["ExitBar"] < len(data) - 1


def test_python_matches_rust_noop():
    """Check the real Python/Rust adapter with a supported no-order case."""
    pytest.importorskip("backtesting._native")

    data = pd.DataFrame(
        {
            "Open": [100., 101., 102., 103., 104.],
            "High": [101., 102., 103., 104., 105.],
            "Low": [99., 100., 101., 102., 103.],
            "Close": [100., 101., 102., 103., 104.],
        },
        index=pd.date_range("2024-01-01", periods=5),
    )

    reference = run_python(data, NoOp)
    actual = run_engine(data, NoOp, engine="rust")

    assert reference.error is None, repr(reference.error)
    assert actual.error is None, repr(actual.error)

    assert_equivalent(reference, actual, data=data, scenario="RustNoOp")
