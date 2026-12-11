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

The following results replay the original Python oracle inputs
against both engines. Exact regression tests are in `test_native.py`.

| Oracle case | Regression evidence | Result |
| --- | --- | --- |
| Cancel filled order | `test_issue23_stale_reference_errors_exact_oracle_replay` | PASS: `ValueError`, zero-based bar 7 |
| Set SL after stop loss | Same exact replay test | PASS: `ValueError`, zero-based bar 7 |
| Stale TP matches on next bar | `test_issue23_stale_tp_exact_oracle_replay` | PASS: `AssertionError` at the expected matching step |
| Stale TP matches on later bar | Same exact replay test | PASS: waits through 11 bars, raises on the 12th |
| Stale TP never matches | Same exact replay test | PASS: pending order retained |
| Inverted OHLC and negative prices | `test_issue23_unusual_ohlc_exact_oracle_replay` | PASS: both NoOp cases yield zero trades |
| Fractional units, normal mode | `test_issue23_fractional_units_normal_mode_exact_oracle_replay` | PASS: matching `AssertionError` |
| Fractional units, `python -O` | Manual two-engine reproduction | MISMATCH: Python `[2]`, Rust `ValueError`; decision pending |

Summary: 7 paired scenarios pass; 1 confirmed mismatch;
0 scenarios are silently skipped. The optimized-mode difference
requires an explicit acceptance or scope decision.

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

## Issue #23 exact replay results (2026-12-11)

Seven of the eight oracle scenarios now have exact-input
Rust/Python replay tests in `test_native.py`:

- Cancel filled order and modify consumed SL:
  both engines raise `ValueError` at zero-based bar 7.
- Three stale TP scenarios: matching on the next bar,
  matching later, and remaining unmatched.
- Inverted OHLC / negative prices: both engines complete
  the original NoOp scenarios with zero trades.
- Fractional units in normal mode: both engines raise
  `AssertionError` with the same size validation message.

Known mismatch: with `python -O`, the Python oracle accepts
`size=2.5` and records trade size `[2]`, while the Rust engine
raises `ValueError` ("Order size must be a whole number of units").
This is a confirmed behavior difference, not a passing case.
It requires an explicit compatibility decision before #47 closure.

Local native suite after these additions:
47 passed, 195 subtests passed, 12 multiprocessing warnings.
This is local evidence, not a claim about the latest PR CI.

## Batch acceptance tally status (2026-12-11)

| Scope | Passed | Mismatch | Unsupported | Status |
| --- | --- | --- | --- | --- |
| #23 eight oracle cases | 7 | 1 | 0 observed | Exact scenario mapping complete; mismatch decision pending |
| #44 market/accounting | Not independently counted | Not independently counted | Not independently counted | Existing paired coverage; final settings matrix pending |
| #45 conditional orders | Not independently counted | Not independently counted | Not independently counted | Existing paired coverage; boundary matrix pending |
| #46 positions/margin/bankruptcy | Not independently counted | Not independently counted | Not independently counted | Existing fixed and seeded coverage; batch tally pending |

The 47 passed native pytest methods and 195 passed subtests are
suite-wide results, not independently classified batch totals.
Do not add them to the 200-case CI randomized run or the separate
3,000-case local result reported for #104.

## Known differences and fixes

| Case | Evidence | Classification | Decision |
| --- | --- | --- | --- |
| `python -O`, `buy(size=2.5)` | Python produces size `[2]`; Rust raises `ValueError` | Confirmed mismatch | Awaiting owner approval, fix, or explicit scope exclusion |
| Public `Order.size` int/float type | PR #104, merged as `8542057` | Fixed historical difference | Strict-type randomized comparisons passed; no longer an open mismatch |
| Locally outdated native `.so` | Rebuilt Rust release module and restored missing `order_size_is_float` | Environment issue | Resolved locally; not an engine parity mismatch |

Final #44/#45/#46 passed/mismatch/unsupported totals have not yet
been established by a committed, non-overlapping acceptance matrix.
Required-check configuration and formal #47 closure remain pending.
