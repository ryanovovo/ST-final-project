"""Differential test harness: Python oracle, comparisons and Hypothesis inputs (#40).

Run: uv run --locked python -m pytest backtesting/test/test_differential.py -v
"""

import inspect
import json
import math
import numbers
import os
import warnings
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional
import numpy as np
import pandas as pd
import pytest
from hypothesis import find, given, settings, strategies as st

from backtesting import Backtest, Strategy, UnsupportedEngineFeatureError


_BACKTEST_RUN_CODE = Backtest.run.__code__


# Approved field-specific tolerances: doc/differential-testing.md section 2.
FLOAT_TOLERANCES = {
    "EntryPrice": (1e-12, 1e-9),
    "ExitPrice": (1e-12, 1e-9),
}
DEFAULT_TOLERANCE = (1e-9, 1e-6)


def compare_values(expected, actual, path="result"):
    """Compare nested pandas output without skipping trades or equity curves."""
    if isinstance(expected, pd.DataFrame):
        assert isinstance(actual, pd.DataFrame), f"{path}: expected DataFrame"
        assert expected.index.equals(actual.index), f"{path}: index differs"
        assert expected.columns.equals(actual.columns), f"{path}: columns differ"
        assert expected.dtypes.equals(actual.dtypes), f"{path}: dtypes differ"
        for column in expected.columns:
            for i in range(len(expected)):
                compare_values(expected[column].iloc[i], actual[column].iloc[i],
                               f"{path}.{column}[{i}]")
        return

    if isinstance(expected, pd.Series):
        assert isinstance(actual, pd.Series), f"{path}: expected Series"
        assert expected.index.equals(actual.index), f"{path}: field names differ"
        assert expected.dtype == actual.dtype, f"{path}: dtype differs"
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
        assert isinstance(expected, (bool, np.bool_)) and isinstance(
            actual, (bool, np.bool_)
        ), f"{path}: boolean type differs"
        assert bool(expected) == bool(actual), f"{path}: boolean differs"
        return

    if isinstance(expected, (numbers.Integral, np.integer)):
        assert isinstance(actual, (numbers.Integral, np.integer)), f"{path}: integer type differs"
        assert int(expected) == int(actual), f"{path}: {expected!r} != {actual!r}"
        return

    if isinstance(expected, (numbers.Real, np.floating)):
        assert not isinstance(actual, (numbers.Integral, np.integer)), (
            f"{path}: float/integer type differs"
        )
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
    error_bar: Optional[int] = None
    warning_bars: tuple = ()


def _exception_bar(exc):
    """Find the zero-based bar where Backtest.run() raised an exception."""
    tb = exc.__traceback__
    while tb is not None:
        frame = tb.tb_frame
        if frame.f_code is _BACKTEST_RUN_CODE:
            bar = frame.f_locals.get("i")
            return bar if isinstance(bar, int) else None
        tb = tb.tb_next
    return None


def run_engine(data, strategy, options=None, *, engine="python",
               warnings_as_errors=False):
    """Run an isolated backtest; Rust can use this same adapter once supported."""
    kwargs = dict(options or {})
    if engine != "python":
        kwargs["engine"] = engine
    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter(
            "error" if warnings_as_errors else "always"
        )
        warning_bars = []
        original_showwarning = warnings.showwarning

        def capture_warning(*args, **kwargs):
            frame = inspect.currentframe()
            try:
                while frame is not None:
                    if frame.f_code is _BACKTEST_RUN_CODE:
                        bar = frame.f_locals.get("i")
                        warning_bars.append(
                            bar if isinstance(bar, int) else None
                        )
                        break
                    frame = frame.f_back
                else:
                    warning_bars.append(None)
            finally:
                del frame
            return original_showwarning(*args, **kwargs)

        warnings.showwarning = capture_warning
        try:
            backtest = Backtest(data.copy(deep=True), strategy, **kwargs)
        except Exception as exc:
            return Outcome(
                result=None,
                error=exc,
                warning_categories=tuple(
                    w.category.__name__ for w in recorded
                ),
                error_stage="init",
                warning_bars=tuple(warning_bars),
            )
        try:
            result = backtest.run()
            error, error_stage, error_bar = None, None, None
        except Exception as exc:
            result, error, error_stage = None, exc, "run"
            error_bar = _exception_bar(exc)
    return Outcome(
        result, error,
        tuple(w.category.__name__ for w in recorded),
        error_stage, error_bar, tuple(warning_bars),
    )


def run_python(data, strategy, options=None, *, warnings_as_errors=False):
    return run_engine(
        data, strategy, options, engine="python",
        warnings_as_errors=warnings_as_errors,
    )


def compare_outcomes(expected, actual, *, unsupported_reason=None):
    """Compare outcomes under the #23 unsupported-feature contract."""
    if isinstance(expected.error, UnsupportedEngineFeatureError):
        raise AssertionError(
            f"oracle raised UnsupportedEngineFeatureError: {expected.error}"
        )

    # Reject a plain NotImplementedError before classifying a Rust
    # rejection as unsupported, or an oracle bug would be hidden.
    for side, outcome in (("expected", expected), ("actual", actual)):
        assert type(outcome.error) is not NotImplementedError, (
            f"unexpected NotImplementedError on {side}: {outcome.error}"
        )

    if isinstance(actual.error, UnsupportedEngineFeatureError):
        assert unsupported_reason is not None, (
            f"engine rejected a case inside the supported scope: {actual.error}"
        )
        return "unsupported"

    assert expected.warning_categories == actual.warning_categories, (
        f"warning categories/count differ: {expected.warning_categories} "
        f"!= {actual.warning_categories}"
    )
    assert expected.warning_bars == actual.warning_bars, (
        f"warning bars differ: {expected.warning_bars!r} "
        f"!= {actual.warning_bars!r}"
    )

    if expected.error is not None or actual.error is not None:
        assert expected.error is not None and actual.error is not None, (
            "exception differs"
        )
        assert type(expected.error) is type(actual.error), (
            "exception type differs"
        )
        assert expected.error_stage == actual.error_stage, (
            f"exception stage differs: {expected.error_stage!r} "
            f"!= {actual.error_stage!r}"
        )
        assert expected.error_bar == actual.error_bar, (
            f"exception bar differs: {expected.error_bar!r} "
            f"!= {actual.error_bar!r}"
        )
        return "matched_exception"

    compare_values(expected.result, actual.result)
    return "matched"


def assert_equivalent(expected, actual, *, data=None, scenario="unknown",
                      options=None, artifact_dir=None,
                      unsupported_reason=None, seed=None,
                      hypothesis_settings=None, strategy_params=None,
                      reproduce_failure=None):
    """Compare outcomes, preserving reproducible artifacts on failure."""
    try:
        return compare_outcomes(
            expected, actual, unsupported_reason=unsupported_reason)
    except AssertionError as exc:
        if artifact_dir is not None and data is not None:
            try:
                from hashlib import sha256
                from uuid import uuid4

                folder = Path(artifact_dir)
                folder.mkdir(parents=True, exist_ok=True)

                test_id = os.environ.get("PYTEST_CURRENT_TEST")
                identifier = (
                    sha256(test_id.encode("utf-8")).hexdigest()[:16]
                    if test_id else uuid4().hex
                )
                # Use a fresh CSV for each attempt. The stable JSON file
                # is the commit point for the new artifact pair.
                csv_name = f"failing_ohlc-{identifier}-{uuid4().hex}.csv"
                json_name = f"failure-{identifier}.json"
                csv_path = folder / csv_name
                json_path = folder / json_name
                json_tmp = folder / f".{json_name}-{uuid4().hex}.tmp"

                previous_csv = None
                if json_path.exists():
                    previous = json.loads(json_path.read_text(encoding="utf-8"))
                    previous_csv = previous.get("input_csv")

                metadata = {
                    "test_id": test_id,
                    "scenario": scenario,
                    "options": options if options is not None else {},
                    "strategy_params": (
                        strategy_params if strategy_params is not None else {}
                    ),
                    "seed": seed,
                    "hypothesis_settings": hypothesis_settings,
                    "reproduce_failure": reproduce_failure,
                    "input_csv": csv_name,
                    "error": str(exc),
                }

                try:
                    data.to_csv(csv_path, index_label="Date")
                    json_tmp.write_text(
                        json.dumps(
                            metadata, ensure_ascii=False, indent=2,
                            default=repr,
                        ) + "\n",
                        encoding="utf-8",
                    )
                    os.replace(json_tmp, json_path)
                except Exception:
                    csv_path.unlink(missing_ok=True)
                    json_tmp.unlink(missing_ok=True)
                    raise

                # Remove the previous CSV only after the new JSON points
                # to the newly completed CSV.
                if (
                    isinstance(previous_csv, str)
                    and previous_csv.startswith(f"failing_ohlc-{identifier}")
                    and previous_csv.endswith(".csv")
                    and Path(previous_csv).name == previous_csv
                    and previous_csv != csv_name
                ):
                    try:
                        (folder / previous_csv).unlink(missing_ok=True)
                    except OSError:
                        pass
            except Exception as artifact_error:
                # Keep the original mismatch and report the artifact problem.
                exc.add_note(f"Failure artifact could not be saved: {artifact_error}")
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
def test_python_matches_python(data, strategy, request):
    options = {"cash": 10000, "commission": 0.001, "finalize_trades": True}
    left = run_python(data, strategy, options)
    right = run_python(data, strategy, options)
    assert left.error is None, repr(left.error)
    assert_equivalent(
        left, right, data=data, scenario=strategy.__name__,
        options=options, artifact_dir=os.environ.get("DIFF_FAILURE_DIR"),
        seed=request.config.getoption("--hypothesis-seed", default=None),
        hypothesis_settings={
            "profile": settings.get_current_profile_name(),
            "max_examples": settings.default.max_examples,
            "deadline": None,
        },
        strategy_params={},
    )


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
    assert (next(tmp_path.glob("failing_ohlc-*.csv"))).exists()
    assert json.loads((next(tmp_path.glob("failure-*.json"))).read_text())["scenario"] == "NoOp"
    assert len(pd.read_csv(next(tmp_path.glob("failing_ohlc-*.csv")))) == len(data)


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

    unsupported = Outcome(
        error=UnsupportedEngineFeatureError("orders"),
        error_stage="run",
    )

    # Rust 專用例外，而且案例明確超出支援範圍。
    assert compare_outcomes(
        reference,
        unsupported,
        unsupported_reason="orders not yet supported",
    ) == "unsupported"

    # 承諾支援的情境，不允許跳過。
    with pytest.raises(AssertionError, match="supported scope"):
        compare_outcomes(reference, unsupported)

    # 即使雙方都拋出一般 NotImplementedError，也必須失敗。
    with pytest.raises(AssertionError, match="unexpected NotImplementedError"):
        compare_outcomes(
            Outcome(error=NotImplementedError("python")),
            Outcome(error=NotImplementedError("rust")),
        )

    # Oracle 的一般 NotImplementedError 不能因為 Rust 回報不支援而被掩蓋。
    with pytest.raises(AssertionError, match="unexpected NotImplementedError on expected"):
        compare_outcomes(
            Outcome(error=NotImplementedError("oracle strategy bug")),
            unsupported,
            unsupported_reason="orders not yet supported",
        )

    # Python oracle 不應拋出 Rust 專用的不支援例外。
    with pytest.raises(AssertionError, match="oracle raised"):
        compare_outcomes(
            Outcome(error=UnsupportedEngineFeatureError("unexpected")),
            reference,
        )

    # 驗證公開入口確實能傳遞 unsupported_reason。
    assert assert_equivalent(
        reference,
        unsupported,
        unsupported_reason="orders not yet supported",
    ) == "unsupported"


def test_hypothesis_shrinks_actual_mismatch(tmp_path):
    """Search and shrink a real comparison failure to its smallest bar count."""
    def reveals_bug(data):
        if len(data) < 12:
            return False
        original = run_python(data, NoOp)
        faulty = altered_equity(run_python(data, NoOp))
        try:
            compare_outcomes(original, faulty)
        except AssertionError:
            return True
        return False

    minimal = find(ohlc_data(), reveals_bug,
                   settings=settings(max_examples=200, deadline=None))
    assert len(minimal) == 12
    assert not reveals_bug(minimal.iloc[:-1])
    assert (minimal["Low"] <= minimal[["Open", "Close"]].min(axis=1)).all()
    assert (minimal["High"] >= minimal[["Open", "Close"]].max(axis=1)).all()
    with pytest.raises(AssertionError, match="Equity"):
        assert_equivalent(run_python(minimal, NoOp),
                          altered_equity(run_python(minimal, NoOp)),
                          data=minimal, scenario="shrunk-NoOp", artifact_dir=tmp_path)
    assert len(pd.read_csv(next(tmp_path.glob("failing_ohlc-*.csv")))) == 12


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


def test_rust_unsupported_setting_is_classified():
    """Verify a real Rust unsupported setting follows the #23 contract."""
    pytest.importorskip("backtesting._native")

    data = pd.DataFrame(
        {
            "Open": [100.] * 8,
            "High": [101.] * 8,
            "Low": [99.] * 8,
            "Close": [100.] * 8,
        },
        index=pd.date_range("2024-01-01", periods=8),
    )

    # Callable commission stays unsupported in Rust (#52); spread is
    # supported since #64, so it can no longer serve as the example.
    options = {"commission": lambda size, price: 0.0}
    reference = run_python(data, NoOp, options)
    actual = run_engine(data, NoOp, options, engine="rust")

    assert reference.error is None, repr(reference.error)
    assert isinstance(actual.error, UnsupportedEngineFeatureError), (
        repr(actual.error)
    )
    assert actual.error_stage == "run"

    assert assert_equivalent(
        reference,
        actual,
        unsupported_reason="Rust callable commission is not supported",
    ) == "unsupported"


def test_numeric_type_comparison_is_symmetric():
    # Python / NumPy 的相同數值整數可以比較。
    compare_values(1, np.int64(1))
    compare_values(1.0, np.float64(1.0))

    # int 與 float 不論誰是 expected 都必須拒絕。
    for expected, actual in ((1, 1.0), (1.0, 1)):
        with pytest.raises(AssertionError, match="type differs"):
            compare_values(expected, actual)

    # DataFrame 的數值相等，也不代表 dtype 相同。
    integer_frame = pd.DataFrame({"Size": [1, 2]})
    float_frame = pd.DataFrame({"Size": [1.0, 2.0]})

    for expected, actual in (
        (integer_frame, float_frame),
        (float_frame, integer_frame),
    ):
        with pytest.raises(AssertionError, match="dtypes differ"):
            compare_values(expected, actual)

    integer_series = pd.Series([1, 2])
    float_series = pd.Series([1.0, 2.0])

    for expected, actual in (
        (integer_series, float_series),
        (float_series, integer_series),
    ):
        with pytest.raises(AssertionError, match="dtype differs"):
            compare_values(expected, actual)


def test_boolean_type_mismatch_reports_path():
    for expected, actual in ((True, 1), (1, True)):
        with pytest.raises(
            AssertionError,
            match=r"result\.flag: boolean type differs",
        ):
            compare_values(expected, actual, path="result.flag")


def test_exception_stage_comparison():
    construction_error = Outcome(error=ValueError("bad"), error_stage="init")
    execution_error = Outcome(error=ValueError("bad"), error_stage="run")

    assert compare_outcomes(
        construction_error, construction_error
    ) == "matched_exception"

    assert compare_outcomes(
        execution_error, execution_error
    ) == "matched_exception"

    for expected, actual in (
        (construction_error, execution_error),
        (execution_error, construction_error),
    ):
        with pytest.raises(AssertionError, match="exception stage differs"):
            compare_outcomes(expected, actual)


def test_exception_bar_is_recorded_and_compared():
    class FailsOnBar(Strategy):
        def init(self):
            pass

        def next(self):
            if len(self.data) - 1 == 3:
                raise ValueError("failure at bar 3")

    data = pd.DataFrame(
        {
            "Open": [100.] * 8,
            "High": [101.] * 8,
            "Low": [99.] * 8,
            "Close": [100.] * 8,
        },
        index=pd.date_range("2024-01-01", periods=8),
    )

    expected = run_python(data, FailsOnBar)

    assert isinstance(expected.error, ValueError)
    assert expected.error_stage == "run"
    assert expected.error_bar == 3
    assert compare_outcomes(expected, expected) == "matched_exception"

    different_bar = Outcome(
        error=ValueError("failure at bar 4"),
        error_stage="run",
        error_bar=4,
    )

    with pytest.raises(AssertionError, match="exception bar differs"):
        compare_outcomes(expected, different_bar)


def test_warning_as_error_records_exception_bar():
    class WarnsOnBar(Strategy):
        def init(self):
            pass

        def next(self):
            if len(self.data) - 1 == 3:
                warnings.warn("warning at bar 3", UserWarning)

    data = pd.DataFrame(
        {
            "Open": [100.] * 8,
            "High": [101.] * 8,
            "Low": [99.] * 8,
            "Close": [100.] * 8,
        },
        index=pd.date_range("2024-01-01", periods=8),
    )

    normal = run_python(data, WarnsOnBar)
    assert normal.error is None
    assert normal.warning_categories == ("UserWarning",)

    promoted = run_python(
        data, WarnsOnBar, warnings_as_errors=True,
    )
    assert isinstance(promoted.error, UserWarning)
    assert promoted.error_stage == "run"
    assert promoted.error_bar == 3

    assert compare_outcomes(promoted, promoted) == "matched_exception"

    wrong_bar = Outcome(
        error=UserWarning("warning at bar 4"),
        error_stage="run",
        error_bar=4,
    )
    with pytest.raises(AssertionError, match="exception bar differs"):
        compare_outcomes(promoted, wrong_bar)


def test_warning_bars_are_recorded_and_compared():
    class WarnsTwice(Strategy):
        def init(self):
            pass

        def next(self):
            if len(self.data) - 1 in (2, 4):
                warnings.warn("warning from strategy", UserWarning)

    data = pd.DataFrame(
        {
            "Open": [100.] * 8,
            "High": [101.] * 8,
            "Low": [99.] * 8,
            "Close": [100.] * 8,
        },
        index=pd.date_range("2024-01-01", periods=8),
    )

    expected = run_python(data, WarnsTwice)

    assert expected.error is None
    assert expected.warning_categories == ("UserWarning", "UserWarning")
    assert expected.warning_bars == (2, 4)
    assert compare_outcomes(expected, expected) == "matched"

    wrong_bars = Outcome(
        result=expected.result,
        warning_categories=expected.warning_categories,
        warning_bars=(2, 5),
    )

    with pytest.raises(AssertionError, match="warning bars differ"):
        compare_outcomes(expected, wrong_bars)


def test_warning_during_strategy_init_has_no_bar():
    class WarnsInInit(Strategy):
        def init(self):
            warnings.warn("warning during init", UserWarning)

        def next(self):
            pass

    data = pd.DataFrame(
        {
            "Open": [100.] * 5,
            "High": [101.] * 5,
            "Low": [99.] * 5,
            "Close": [100.] * 5,
        },
        index=pd.date_range("2024-01-01", periods=5),
    )

    normal = run_python(data, WarnsInInit)
    assert normal.error is None
    assert normal.warning_categories == ("UserWarning",)
    assert normal.warning_bars == (None,)

    promoted = run_python(
        data, WarnsInInit, warnings_as_errors=True,
    )
    assert isinstance(promoted.error, UserWarning)
    assert promoted.error_stage == "run"
    assert promoted.error_bar is None


@pytest.mark.parametrize("warnings_as_errors", [False, True])
@pytest.mark.parametrize("event", ["margin", "post_loop"])
def test_rust_warning_bar_matches_python(event, warnings_as_errors):
    """Real broker and post-loop warnings retain their exact processing bar."""
    # Missing native support is an environment failure, not an unsupported case.
    __import__("backtesting._native")

    class CausesWarning(Strategy):
        def init(self):
            pass

        def next(self):
            bar = len(self.data) - 1
            if event == "margin" and bar == 2:
                self.buy(size=.00001)
            elif event == "post_loop" and bar == 1:
                self.buy(size=1)

    data = pd.DataFrame(
        {"Open": [100.] * 8, "High": [101.] * 8,
         "Low": [99.] * 8, "Close": [100.] * 8},
        index=pd.date_range("2024-01-01", periods=8),
    )
    expected_bar = 3 if event == "margin" else len(data) - 1
    warning_text = "insufficient margin" if event == "margin" else "Some trades remain open"
    original_hook, original_filters = warnings.showwarning, warnings.filters[:]
    outcomes = [
        run_engine(data, CausesWarning, engine=engine,
                   warnings_as_errors=warnings_as_errors)
        for engine in ("python", "rust")
    ]
    assert warnings.showwarning is original_hook
    assert warnings.filters == original_filters
    reference, actual = outcomes
    if warnings_as_errors:
        for outcome in outcomes:
            assert type(outcome.error) is UserWarning
            assert warning_text in str(outcome.error)
            assert outcome.error_stage == "run"
            assert outcome.error_bar == expected_bar
            assert outcome.warning_categories == ()
        assert compare_outcomes(reference, actual) == "matched_exception"
        shifted = replace(actual, error_bar=expected_bar + 1)
        message = "exception bar differs"
    else:
        for outcome in outcomes:
            assert outcome.error is None, repr(outcome.error)
            assert outcome.warning_categories == ("UserWarning",)
            assert outcome.warning_bars == (expected_bar,)
        assert compare_outcomes(reference, actual) == "matched"
        shifted = replace(actual, warning_bars=(expected_bar + 1,))
        message = "warning bars differ"
    with pytest.raises(AssertionError, match=message):
        compare_outcomes(reference, shifted)


def test_rust_filled_order_exception_bar_matches_python():
    """A stale-order error originates inside each broker at the same bar."""
    __import__("backtesting._native")

    class CancelFilledOrder(Strategy):
        def init(self):
            pass

        def next(self):
            bar = len(self.data) - 1
            if bar == 1:
                self.submitted = self.buy(size=1)
            elif bar == 3:
                self.submitted.cancel()

    data = pd.DataFrame(
        {"Open": [100.] * 8, "High": [101.] * 8,
         "Low": [99.] * 8, "Close": [100.] * 8},
        index=pd.date_range("2024-01-01", periods=8),
    )
    original_hook, original_filters = warnings.showwarning, warnings.filters[:]
    reference = run_engine(data, CancelFilledOrder)
    actual = run_engine(data, CancelFilledOrder, engine="rust")
    assert warnings.showwarning is original_hook
    assert warnings.filters == original_filters
    for outcome in (reference, actual):
        assert type(outcome.error) is ValueError
        assert outcome.error_stage == "run"
        assert outcome.error_bar == 3
    assert compare_outcomes(reference, actual) == "matched_exception"
    with pytest.raises(AssertionError, match="exception bar differs"):
        compare_outcomes(reference, replace(actual, error_bar=4))


def test_warning_before_construction_failure_has_no_bar(monkeypatch):
    class FailingBacktest(Backtest):
        def __init__(self, *args, **kwargs):
            warnings.warn("warning during construction", UserWarning)
            raise ValueError("construction failed")

    monkeypatch.setitem(
        run_engine.__globals__, "Backtest", FailingBacktest
    )

    data = pd.DataFrame({"Close": [100.]})
    outcome = run_python(data, NoOp)

    assert isinstance(outcome.error, ValueError)
    assert outcome.error_stage == "init"
    assert outcome.error_bar is None
    assert outcome.warning_categories == ("UserWarning",)
    assert outcome.warning_bars == (None,)


def test_failure_artifacts_are_unique_and_reproducible(tmp_path, monkeypatch):
    data = pd.DataFrame(
        {"Open": [100.], "High": [101.], "Low": [99.], "Close": [100.]},
        index=pd.date_range("2024-01-01", periods=1),
    )

    def commission(size, price):
        return 0.001 * size * price

    for _ in range(2):
        with pytest.raises(AssertionError, match="result"):
            assert_equivalent(
                Outcome(result=1.0),
                Outcome(result=2.0),
                data=data,
                scenario="CallableCommission",
                options={"commission": commission},
                strategy_params={"period": 10},
                seed=20261125,
                hypothesis_settings={"max_examples": 25, "deadline": None},
                reproduce_failure="example-blob",
                artifact_dir=tmp_path,
            )

    # Repeated failures in one test overwrite the same artifact.
    assert len(list(tmp_path.glob("failure-*.json"))) == 1
    assert len(list(tmp_path.glob("failing_ohlc-*.csv"))) == 1

    # A different pytest test keeps its own artifact.
    monkeypatch.setenv(
        "PYTEST_CURRENT_TEST",
        "backtesting/test/test_differential.py::other_test (call)",
    )
    with pytest.raises(AssertionError, match="result"):
        assert_equivalent(
            Outcome(result=1.0),
            Outcome(result=2.0),
            data=data,
            scenario="AnotherTest",
            artifact_dir=tmp_path,
        )

    metadata_files = list(tmp_path.glob("failure-*.json"))
    csv_files = list(tmp_path.glob("failing_ohlc-*.csv"))
    assert len(metadata_files) == 2
    assert len(csv_files) == 2

    for path in metadata_files:
        metadata = json.loads(path.read_text())
        if metadata["scenario"] == "CallableCommission":
            assert "test_failure_artifacts_are_unique_and_reproducible" in metadata["test_id"]
            assert metadata["seed"] == 20261125
            assert metadata["hypothesis_settings"]["max_examples"] == 25
            assert metadata["strategy_params"]["period"] == 10
            assert metadata["reproduce_failure"] == "example-blob"
            assert "commission" in metadata["options"]
        else:
            assert metadata["test_id"] == (
                "backtesting/test/test_differential.py::other_test (call)"
            )
        assert Path(tmp_path / metadata["input_csv"]).exists()


def test_json_write_failure_preserves_previous_artifact(tmp_path, monkeypatch):
    test_id = "test_differential.py::artifact_pair (call)"
    monkeypatch.setenv("PYTEST_CURRENT_TEST", test_id)

    first = pd.DataFrame({"Close": range(17)})
    second = pd.DataFrame({"Close": range(12)})

    with pytest.raises(AssertionError, match="result"):
        assert_equivalent(
            Outcome(result=1.0), Outcome(result=2.0),
            data=first, scenario="First",
            artifact_dir=tmp_path,
        )

    json_path, = tmp_path.glob("failure-*.json")
    old_json = json_path.read_text()
    old_csv = tmp_path / json.loads(old_json)["input_csv"]
    old_csv_content = old_csv.read_text()

    original_write_text = Path.write_text

    def fail_json_write(path, *args, **kwargs):
        if path.name.endswith(".json-" + suffix):
            raise AssertionError("unreachable")
        if path.name.startswith(".failure-") and path.name.endswith(".tmp"):
            raise OSError("disk full")
        return original_write_text(path, *args, **kwargs)

    suffix = "unused"
    monkeypatch.setattr(Path, "write_text", fail_json_write)

    with pytest.raises(AssertionError, match="result") as info:
        assert_equivalent(
            Outcome(result=1.0), Outcome(result=2.0),
            data=second, scenario="Second",
            artifact_dir=tmp_path,
        )

    assert any("could not be saved" in note.lower()
               for note in info.value.__notes__)
    assert json_path.read_text() == old_json
    assert old_csv.read_text() == old_csv_content
    assert len(list(tmp_path.glob("failure-*.json"))) == 1
    assert len(list(tmp_path.glob("failing_ohlc-*.csv"))) == 1
    assert not list(tmp_path.glob("*.tmp"))


def test_artifact_write_failure_preserves_assertion(tmp_path, monkeypatch):
    data = pd.DataFrame({"Close": [100.]})

    def fail_write(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", fail_write)

    with pytest.raises(AssertionError, match="result") as exc_info:
        assert_equivalent(
            Outcome(result=1.0),
            Outcome(result=2.0),
            data=data,
            scenario="DiskFailure",
            artifact_dir=tmp_path,
        )

    assert any(
        "could not be saved" in note
        for note in getattr(exc_info.value, "__notes__", ())
    )


@pytest.mark.parametrize(
    "strategy",
    [
        BuyAndClose,
        SellAndClose,
        LimitBuy,
        StopBuy,
        BracketBuy,
        StopLimitBuy,
    ],
)
def test_rust_order_execution_matches_python(strategy):
    """Compare real executed orders across Python and Rust (#47)."""
    from backtesting.test import GOOG

    data = GOOG.iloc[:100]
    options = {"cash": 10000, "finalize_trades": True}

    expected = run_python(data, strategy, options)
    actual = run_engine(data, strategy, options, engine="rust")

    assert expected.error is None, repr(expected.error)

    assert actual.error is None, repr(actual.error)
    assert len(expected.result["_trades"]) == 1
    assert len(actual.result["_trades"]) == 1
    assert compare_outcomes(expected, actual) == "matched"
