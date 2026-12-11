# Issue #47 — Rust/Python Differential Validation

## Scope

Local differential validation of the Rust engine against the Python oracle,
covering:

- #44: Market-order execution and basic accounting.
- #45: Conditional orders, including limit, stop, and bracket orders.
- #46: Position accounting, partial closes, margin, and bankruptcy.
- #23: Exception propagation and unsupported-feature classification.

## Integration version

- Date: 2026-12-08.
- Local branch: `test/issue-47-integration`.
- Base: `origin/master` at `1470bd5`.
- Rust #46 source: `2abd059`.
- Differential framework: PR #85 (`4248c97`).
- Order scenarios: PR #86 (`6d6845d`).
- Exception/warning framework: PR #101 (`95b903d`).
- Environment: WSL Linux, Python 3.12.16, pytest 9.2.0.
- Native extension rebuilt from the integration branch using
  `maturin develop --uv --manifest-path rust/Cargo.toml`.
- The installed native `Broker.configure` method was verified present.

These are local integration results, not results from merged PRs or CI.

## Local test results

| Test suite | Result |
| --- | --- |
| `backtesting/test/test_differential.py` | 29 passed |
| `backtesting/test/test_native.py` | 41 passed, 165 subtests passed |

The native suite additionally reported 12 multiprocessing
`DeprecationWarning` messages concerning `fork()` in a multithreaded process.
No test failed in these runs.

### #44 and #45: Order execution

The following Rust/Python differential scenarios passed:

- BuyAndClose
- SellAndClose
- LimitBuy
- StopBuy
- BracketBuy
- StopLimitBuy

Each scenario checks one completed trade in both engines using the first
100 GOOG bars, cash of 10000, and `finalize_trades=True`.

### #46: Position, margin, and bankruptcy

The existing `test_native.py` suite contains direct Python/Rust comparisons,
including:

- Explicit partial closes and FIFO trade accounting.
- Leverage, hedging, exclusive orders, and trade-on-close combinations.
- Cash, equity, available margin, orders, and positions observed per bar.
- Margin capacity at the exact boundary and one unit above.
- Bankruptcy trade handling and zero-equity tail behavior.
- Seeded mixed-accounting action sequences.

`TestNativeCompleteAccounting.compare_program` runs the same action stream
with both engines and compares UserWarning details, trades, equity curves,
and per-bar accounting observations.

These tests passed in the local native suite. Coverage is not exhaustive.

### #23: Exceptions and unsupported cases

Existing tests check:

- Unsupported settings and dedicated `UnsupportedEngineFeatureError`.
- Strategy `NotImplementedError` propagation.
- Unsupported price types and features.
- Explicit unsupported classification for callable commission.
- Differential comparison of exception type, stage, and bar.
- Warning comparison and warnings-as-errors behavior.

Some tests exercise the comparison framework with constructed outcomes;
they do not establish parity for every real-world exception scenario.

## Observed mismatches and limitations

- No differential assertion mismatches were reported in the two completed
  local test-suite runs.
- An initial run failed seven tests because the installed native extension
  lacked `Broker.configure`. Rebuilding from current #46 source resolved
  those failures; the subsequent differential run passed all 29 tests.
- Six fixed order scenarios do not cover every order-matching edge case.
- The current tests do not prove exhaustive coverage of #46 or #23.
- CI results and required-check configuration have not yet been verified.
- Flake8 passed for `test_differential.py` and `test_native.py`.
- `git diff --check` passed.
- Combined local pytest run: 70 passed, 165 subtests passed, 12 multiprocessing DeprecationWarnings (5.61s).

## Follow-up

1. Local lint and whitespace checks passed.
2. PR #86 CI run 48739127133 passed all eight executed checks,
   including differential and native-build; three checks were skipped.
3. Confirm whether differential is configured as a required branch check.
4. Finish the batch-by-batch counts and exact #23 exception-bar mapping.
5. Reconcile evidence with final merged PRs before closing #47.

## Issue #23 — Eight-case acceptance mapping

This table maps the eight Python oracle cases in
`TestIssue23Oracle` to existing native evidence. Related native
tests use different strategies or OHLC inputs in some cases.
A related test is not automatically an exact paired replay.

| Oracle case | Existing native evidence | Acceptance status |
| --- | --- | --- |
| Cancel filled order | `test_cancel_filled_order_raises_at_call_in_both_engines`: both raise `ValueError`, observed at zero-based bar 1 | Paired behavior demonstrated; input differs |
| Set SL after stop loss | `test_cancel_and_replace_contingent_orders`: both raise `ValueError` after the consumed SL is modified | Related paired behavior; exact oracle replay pending |
| Stale TP matches on next bar | `test_stale_take_profit_raises_on_the_matching_bar`: both raise `AssertionError` | Related paired behavior; exact exception bar comparison pending |
| Stale TP matches on later bar | Same native test observes a pending TP at bars 2 and 3 before the failure | Partial evidence; exact delayed oracle replay pending |
| Stale TP never matches | Python oracle verifies that the order remains pending | Exact Rust/Python replay not yet established |
| Inverted OHLC and negative prices | `test_noop_with_unusual_ohlc_matches_python`: trades and equity curves match for both engines with NoOp | Paired NoOp behavior demonstrated |
| Fractional unit size in normal mode | Python oracle expects `AssertionError` | Exact Rust/Python replay not yet established |
| Fractional unit size with `python -O` | Python oracle records truncated size `[2]` | Known compatibility limitation; paired acceptance pending |

The Python oracle cases and native cases must not be counted as
eight successful paired differential tests. The exception/warning
framework compares type, stage, and bar, but that capability does
not by itself establish coverage of all eight oracle scenarios.

Current classification: no mismatch was reported by the completed
local test runs; this does not prove zero mismatches across all
promised scenarios. Cases without exact paired evidence remain
pending, not passed or silently skipped. Known unsupported behavior
must be recorded separately from a mismatch or a pytest skip.

## Batch acceptance evidence (#44, #45, #46)

The following maps existing tests to Rust engine batches.
Test names indicate coverage areas, not exhaustive acceptance.

| Batch | Existing paired evidence | Remaining verification |
| --- | --- | --- |
| #44 Market and accounting | `test_market_orders_match_python`, `test_float_prices_preserve_trade_scalars_and_commission_sum`; six PR #86 order scenarios include market buy/sell | Record committed settings matrix, including commission and spread |
| #45 Conditional orders | `test_gap_stop_limit_waits_on_first_pass`, `test_same_bar_rerun_fills_the_cleared_stop_limit`, `test_stop_loss_precedes_resting_order_and_take_profit`, `test_conditional_entry_bracket_boundary_reprocessing_and_warning` | Map exact boundaries, short/long, cancel/replace and warning re-entry |
| #46 Position and margin | `test_leverage_hedging_and_partial_closes`, `test_margin_capacity_accepts_equality_and_rejects_one_unit_over`, `test_bankruptcy_preserves_oracle_iteration_and_zero_tail`, `test_seeded_mixed_accounting` | Map combinations, exact per-bar assertions and final-source results |

The differential file also contains Python/Python self-checks,
Hypothesis shrinking tests, artifact tests, and comparison-framework
unit tests. These are not additional Rust/Python parity scenarios.

`test_native_random.py::test_random_programs_match_python`
provides replayable seeded Rust/Python comparisons on merged
master, including supported order and accounting operations.
The CI default of 200 cases is distinct from the separate
3,000-case local evidence reported for PR #104.
Neither result alone proves exhaustive coverage of all batches.
