# Issue #47 — Rust/Python Differential Validation

## Scope

Validation of Rust market-order and conditional-order
implementations from Issues #44 and #45.

## Integration version

- Rust branch: fakraze/issue-45-order-matching
- Rust commit: c8b8b5f
- Includes Issue #44 and Issue #42 changes.
- Tested on Linux with Python 3.12.

## Results

- Native engine unit tests: 24 passed.
- Differential test suite: 22 passed.
- Order execution differential cases: 6 matched, 0 mismatched.
- Each order case completed 1 trade in both engines.
- Test data: first 100 bars of GOOG.
- Cash: 10000.
- finalize_trades: True.

### Matched order scenarios

- BuyAndClose
- SellAndClose
- LimitBuy
- StopBuy
- BracketBuy
- StopLimitBuy

## Limitations

These results are for the integration branch, not master.

The six scenarios verify one executed trade each; they do
not exhaustively cover every order matching edge case.

The order tests skip on Rust versions that explicitly report
orders as unsupported. A skip is not an acceptance pass.

Issue #46 and the remaining Issue #47 acceptance work
require separate validation.

## Follow-up

Re-run the differential suite after #44 and #45 are merged.
Investigate and record any newly discovered mismatches.
