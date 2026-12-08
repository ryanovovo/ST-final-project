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

1. Run lint and whitespace checks on the integration branch.
2. Verify CI results and whether the differential job is a required check.
3. Request review of the evidence and identify any additional acceptance
   cases required for #47.
4. Update this document when the relevant PRs have merged.
