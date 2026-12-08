# Issue #47 — Rust/Python Differential Validation

## Scope

Validation of Rust market-order and conditional-order
implementations from Issues #44 and #45.

## Integration version

- Base: Issue #75 differential improvements, rebased onto master.
- Native engine: built locally from the current repository source.
- Environment: WSL Linux, Python 3.12.
- Validation: local run after rebasing Issue #47.

## Results

- Differential test suite: **23 passed**.
- Order execution differential cases: **6 passed, 0 skipped**.
- Each order case verifies one completed trade in both engines.
- Test data: first 100 bars of GOOG.
- Cash: 10000.
- finalize_trades: True.
- Flake8: passed.
- Git whitespace check: passed.

### Matched order scenarios

- BuyAndClose
- SellAndClose
- LimitBuy
- StopBuy
- BracketBuy
- StopLimitBuy

## Limitations

The six scenarios verify one executed trade each; they do
not exhaustively cover all order-matching edge cases.

The six order tests now execute without conditional skips.
The full differential test suite passed locally; this does
not replace CI validation or additional Issue #46 coverage.

## Follow-up

Expand differential coverage for remaining Rust features,
including Issue #46 where applicable, and investigate any
newly discovered mismatches.
