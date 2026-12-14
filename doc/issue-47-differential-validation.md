# Issue #47 — Rust/Python differential acceptance

## Status and source

This document describes the committed acceptance matrix for the supported
Rust broker, using the project's Python engine as the v0.6.6 oracle.
The Python strategy loop remains in Python. Callable commission, moving the
loop into Rust, zero-copy data, result pickling and mutation of market data
inside `Strategy.next()` remain outside the committed broker contract in
[`rust/README.md`](../rust/README.md).

The acceptance work starts from merged master `ce24f11` (2026-12-14), after
#86, #100, #101, #104, #105 and #106. The corresponding unchanged-master
[CI run 49221951520](https://github.com/ryanovovo/ST-final-project/actions/runs/49221951520)
succeeded on attempt 2. That historical run does **not** execute the new
acceptance module added with this document; use the final PR head and its
`differential` check to assess this change.

The executable inventory is
[`test_issue47_acceptance.py`](../backtesting/test/test_issue47_acceptance.py).
It gives each case a stable ID, assigns it to one scope and writes its actual
classification and evidence to a JSON report. Review of these results and
`differential` required-check configuration remain explicit final steps;
this document does not close #47, #45 or #46.

## Reproduction and counting rules

Build the native extension from this checkout before running acceptance.
An old installed `.so` is not evidence for the current source:

```sh
uv sync --locked
VIRTUAL_ENV="$PWD/.venv" uvx --from maturin==1.16.0 maturin develop --uv --manifest-path rust/Cargo.toml
uv run --no-sync python -c 'import backtesting._native'
```

Run the inventory and retain a machine-readable report, or replay one ID:

```sh
DIFF_FAILURE_DIR=diff-failures uv run --no-sync python -m backtesting.test.test_issue47_acceptance --output diff-failures/acceptance.json
uv run --no-sync python -m backtesting.test.test_issue47_acceptance --list
uv run --no-sync python -m backtesting.test.test_issue47_acceptance --case '23.fractional_optimized'
uv run --no-sync python -m pytest backtesting/test/test_differential.py backtesting/test/test_issue47_acceptance.py --hypothesis-profile=ci
```

The verified local results are recorded below. CI runs the same inventory in `differential` and
keeps the report as a workflow artifact. Failure artifacts retain actual
inputs and settings; seeds supplement the inputs rather than replacing them.

A **matrix row** is one named acceptance case. A fixed native test with
multiple `unittest.subTest` inputs is one named evidence group, with its
subtest count recorded separately. Its inputs are not added a second time to
the independent matrix total. The following numbers are also separate:

- pytest test-item counts, including framework unit tests;
- Hypothesis examples used by an individual property;
- the 200 default inputs of `test_native_random.py`;
- the historical 3,000-input #104 local run;
- mutation-testing and fuzzing inputs.

Supported rows must compare both engines without skip or xfail. `matched`
means that the row's stated assertions hold. `unsupported` is an explicitly
out-of-contract Rust case that actually raises
`UnsupportedEngineFeatureError`, with its reason recorded; it is neither a
matched supported row nor an unexplained mismatch. The accepted `python -O`
difference is a separate `known_difference`, retaining the raw Python/Rust
mismatch in the report. An unexpected exception, unsupported result inside
the supported scope, or changed known-difference outcome fails acceptance.
The report labels a failure `mismatch` only when the paired Python/Rust
comparison itself reports a difference; a row-specific assertion or harness
error with matching engines is labeled `failed`. Both make the runner exit
nonzero.

## Committed settings and boundary matrix

The matrix selects finite representatives and explicitly targeted boundaries.
It covers the listed contract dimensions; it does not claim a proof over every
possible price, program or Cartesian combination of all broker parameters.
Fixed cases cover rare boundaries that random generation need not hit.

| Scope / stable ID family | Settings and operations | Observations |
| --- | --- | --- |
| #44 `44.market.*` | Buy/sell; whole `Trade.close()` / `Position.close()`; both `finalize_trades` values; zero/positive spread plus explicit buy/sell negative-spread representatives; zero, proportional, fixed and rebate commission | Trade order, size, entry/exit bar and price, commission, equity curve and per-bar broker state |
| #44 fixed evidence | Whole-trade FIFO offsets/reversal, init-submitted and final-bar orders, proxy identity/tags and float trade scalars | Existing paired native assertions, with fixed groups and subtests counted separately |
| #45 `45.*` | Buy/sell limit, stop, stop-limit and bracket; exact touch, outside and gap representatives; both finalization values | Pending queue and cleared stop state, execution order/bar/price, trades and equity |
| #45 `45.replace.*` and fixed evidence | Both directions of SL/TP replacement/removal; stop-limit pessimism with/without same-bar rerun; SL priority; warning with/without rerun; cancellation/replacement; zero-price metadata; exact High/Low and one-ULP boundaries | Direct paired native cases check observable queue, tags and callback reentry as well as output |
| #46 `46.accounting.*` | Buy/sell; margin 1 / .2; both hedging, exclusive-orders, trade-on-close and finalization values; relative size and partial closes | Cash, equity, available margin, position, pending orders and open trades at corresponding bars, plus final trade/equity/statistics outputs |
| #46 `46.relative_reversal.*` and fixed evidence | Both directions of pre-offset margin-constrained relative reversals; relative-size floor division and fixed fee; partial FIFO and size types; funding warnings and reentrant callbacks; equality/one-unit-over capacity; bankruptcy | Rounding, cancellation/offset order, exception-visible state, retained oracle bankruptcy behavior and zero-equity tail |
| `44.hypothesis`, `45.hypothesis`, `46.hypothesis` | Generated OHLC/fees, both directions, and each promised order kind; deterministic 32-example properties, inputs retained on failure | Paired outputs and pre-action observations; generated example/run counts separate from row counts |
| #23 exact replay | Original eight oracle scenarios below | Exception type/stage/bar or retained pending state; optimized mode classified separately |
| Unsupported inventory | Explicit cases outside `rust/README.md` | Actual dedicated Rust exception and reason, never skip/xfail |

The inventory contains **231 disjoint rows**:

| Scope | Product cases | Fixed evidence groups | Other rows | Inventory rows |
| --- | ---: | ---: | --- | ---: |
| #44 | 64 | 4 | 2 negative-spread representatives, 1 generated property | 71 |
| #45 | 48 | 12 | 2 mirrored replacement cases, 1 generated property | 63 |
| #46 | 64 | 15 | 2 relative reversals, 1 generated property | 82 |
| #23 | — | — | 8 original oracle scenarios | 8 |
| Unsupported | — | — | 6 contract exclusions | 6 |
| Framework sensitivity | — | — | 1 actual Python broker mutation | 1 |

The generated properties each request 32 deterministic Hypothesis examples.
Each example deliberately runs both directions; #45 also loops over all four
conditional order kinds. These runs are recorded separately in the JSON and
are not 32 additional inventory rows. Fixed groups likewise retain their
subtest counts separately.

Each final JSON row lists the actual test entry point and settings. The fixed
native evidence lives in
[`test_native.py`](../backtesting/test/test_native.py); existing random
accounting evidence lives in
[`test_native_random.py`](../backtesting/test/test_native_random.py).
The new `ObservedProgram` captures per-bar broker state at the start of
`Strategy.next()`, after the broker step and before its own actions. Existing
`AccountingProgram` fixed cases additionally capture state after their
actions; those post-action observations are compared at the same point in
both engines and are not described as pre-action snapshots.

### Architecture compatibility behaviors

The ten behaviors in `architecture.md` section 5 remain oracle behavior,
even where they resemble Python defects. The evidence mapping is:

| Architecture item | Scope | Paired evidence |
| --- | --- | --- |
| 1. Exclusive cancellation mutates its queue | #46 | `test_exclusive_orders_preserve_oracle_queue_mutation` |
| 2. Bankruptcy closes every other trade | #46 | `test_bankruptcy_preserves_oracle_iteration_and_zero_tail` |
| 3. Cleared stop-limit can fill on a same-bar rerun | #45 | `test_gap_stop_limit_waits_on_first_pass`, `test_same_bar_rerun_fills_the_cleared_stop_limit` |
| 4. Fixed fee affects relative sizing | #46 | `test_fractional_size_includes_fixed_fee_and_float_floor_division` |
| 5. Partial-close commission reporting | #46 | Partial-close acceptance programs and `test_partial_fifo_preserves_trade_and_resizes_linked_orders` compare the actual trade/equity outputs |
| 6. FIFO offsets occur before an unfunded remainder is cancelled | #46 | `test_unfunded_reversal_closes_fifo_trades_before_warning` |
| 7. Reverse relative size uses pre-offset margin | #46 | `46.relative_reversal.buy` / `.sell` assert that the pre-offset margin cannot fund the reverse and the initial direction survives |
| 8. Finalization reuses the last bar | #44; trade-on-close variant #46 | `test_market_orders_match_python` and accounting finalization combinations |
| 9. Final-bar new order can fill during finalization | #44 | `test_market_orders_match_python` |
| 10. Trade-on-close stop-market price can lie outside the bar | #46 | `test_trade_on_close_stop_and_contingent_prices` |

## #23 exact oracle mapping and accepted difference

Bars below are zero-based, and refer to the processing step that raises or
emits the event, rather than a trade's possibly earlier `EntryBar`.

| Original oracle scenario | Existing replay entry point in `test_native.py` | Required paired outcome |
| --- | --- | --- |
| Cancel filled order | `test_issue23_stale_reference_errors_exact_oracle_replay` | Both raise `ValueError` at bar 7 |
| Set SL after stop loss | Same replay, operation `sl` | Both raise `ValueError` at bar 7 |
| Stale TP matches next bar | `test_issue23_stale_tp_exact_oracle_replay` | Both raise `AssertionError` at bar 8 |
| Stale TP matches later | Same replay, delayed matching data | Pending before bar 11; both raise `AssertionError` at bar 11 |
| Stale TP never matches | Same replay, unmatched price | Both retain the pending TP linked to the closed trade |
| Inverted OHLC / negative prices | `test_issue23_unusual_ohlc_exact_oracle_replay` | Both NoOp inputs complete with no trades; one scenario group, two inputs |
| Fractional units, normal mode | `test_issue23_fractional_units_normal_mode_exact_oracle_replay` | Both raise matching size-validation `AssertionError` |
| Fractional units, `python -O` | Acceptance runner's optimized subprocess | Raw mismatch: Python accepts `size=2.5` and records `[2]`; Rust raises `ValueError` |

The last row is **accepted as a known difference**, not a pending engine fix.
The #23 engine decision is recorded in `architecture.md` 6.6 / 7.5.1;
[@ryanovovo explicitly accepted it on 2026-12-13](https://github.com/ryanovovo/ST-final-project/issues/47#issuecomment-7673707353).
Neither engine nor oracle is changed for this acceptance. The correct
scenario summary is **7 matched, 1 known difference**, with the raw mismatch
preserved. The known difference is excluded from matched and unsupported
totals. Teammate review still confirms the final record; the obsolete
"awaiting owner approval" decision is removed.

## Warnings, exceptions and framework sensitivity

[`test_differential.py`](../backtesting/test/test_differential.py) compares
warning category/count/bar and exception type/stage/bar, including warnings
converted to errors. Its real cross-engine regressions exercise broker
warnings and reject an intentionally shifted event bar. Warning hooks must
be restored after capture. Events in init have no processing bar; final
broker events use the final bar, while events outside bar processing are
recorded according to the convention in
[`differential-testing.md` 2.1](differential-testing.md#21-比對資料的取得方式).

Acceptance additionally verifies that changing actual Python broker behavior
is detected. This is distinct from the existing self-checks that change a
captured trade or equity output. Neither check is a new cargo-mutants
campaign or an updated historical mutation score.

## Verified results

The native extension was freshly built for this checkout. Local development
validation starts at base `ce24f11` with the new test/document changes in a
dirty working tree. The JSON records that state and source SHA-256 digests;
`source_commit=ce24f11` alone is not a claim that the new cases were already
in that commit. After committing, rerun the inventory and use the clean
report plus the final PR head's CI as the exact-source record.
Supporting local validation on the same tree:

| Check | Verified local result |
| --- | --- |
| `test_native.py` + `test_native_random.py` | 48 pytest items passed; 395 subtests (195 fixed native + 200 random inputs), 12 known multiprocessing fork warnings |
| `test_differential.py`, `ci` profile | 34 passed, 0 skipped |
| Pure Rust tests, `--no-default-features` | 6 passed |
| Existing Python regression entry point | 173 run, 2 timing tests skipped, 27 expected failures for known upstream bugs |
| Bar-capture sensitivity | Five deliberate faults were rejected; see the PR validation record |

The two regression timing skips and upstream expected failures above are not
parity classifications; the acceptance/differential suites must have zero
skipped or xfailed items.

### Acceptance inventory totals

Local run of the acceptance runner on this change (base `ce24f11`, dirty tree
recorded in the JSON; Rust source unchanged since `8542057`, extension rebuilt
for this checkout). The runner exited 0:

| Scope | Rows | matched | known difference | unsupported | mismatch / failed |
| --- | ---: | ---: | ---: | ---: | ---: |
| #44 | 71 | 71 | 0 | 0 | 0 |
| #45 | 63 | 63 | 0 | 0 | 0 |
| #46 | 82 | 82 | 0 | 0 | 0 |
| #23 | 8 | 7 | 1 | 0 | 0 |
| Unsupported | 6 | 0 | 0 | 6 | 0 |
| Framework sensitivity | 1 | — | — | — | 0 (mutation detected) |
| **Total** | **231** | **223** | **1** | **6** | **0** |

Separately counted units: fixed evidence groups contain 50 (#44), 30 (#45)
and 78 (#46) subtests. Each generated property ran 32 Hypothesis examples:
64 paired runs for #44 and #46 and 256 for #45, and every direction/order-kind
partition entered a position in all 32 examples.

The first local run reported `44.market.buy.negative_spread` and
`.sell.negative_spread` as failures. Both engines matched; the row's own
entry-price assertion assumed a signed spread, while the oracle applies
`copysign(spread, size)` so only the spread's magnitude counts. The
assertion was corrected; no engine changed. This prompted the
`mismatch` / `failed` distinction above.

The executable inventory and JSON report are the authority for
classifications, rather than a sum of pytest methods and subtests. The
exact-head PR `differential` check is the clean-source record.

## Differences, fixes and environment issues

| Item | Classification | Source / acceptance meaning |
| --- | --- | --- |
| Optimized noninteger units | Accepted known difference, raw mismatch retained | #23 / architecture decision and owner acceptance above; Python `[2]`, Rust `ValueError` |
| Public `Order.size` int/float lifecycle | Fixed historical difference | #104, merged `8542057`; strict type checks must remain enabled, including resizing versus replacement |
| Old extension missing `Broker.configure` / size-type support | Environment issue | Resolved by rebuilding the extension from the measured checkout; not an engine mismatch |
| Unexplained mismatch in a supported matrix row | Acceptance failure | Retain actual OHLC, action stream, options, seed and source; minimize and classify before accepting |

## Historical evidence and limits

The old 2026-12-08 local integration used master `1470bd5`, #46 source
`2abd059`, framework `4248c97`, order scenarios `6d6845d` and exception
framework `95b903d`. After rebuilding its extension it ran 29 differential
and 41 native methods, with 165 native subtests. Its combined result was
70 passed / 165 subtests and 12 known multiprocessing fork warnings.
That result was a local integration snapshot, not final #47 matrix totals.

The 2026-12-11 native source subsequently ran 47 methods / 195 subtests.
The old selected batch counts (2 + 48, 4 + 16, 4 + 64 methods/subtests)
were partial evidence, not nonoverlapping formal case counts. The random
CI default remains 200 inputs; #104's separate 3,000-input local run is
historical evidence with its own source and strict type comparison.
The full cargo-mutants campaign has not been rerun for this acceptance.
No result here is a final performance measurement for #50.

## Review and completion handoff

1. Review the final matrix, new cases, raw classifications, source version and
   exact-head CI with the other group members, including `yangerder`.
2. Confirm the accepted known difference stays separate from matched and
   unsupported, and that no supported row was skipped or silently excluded.
3. Once the committed promised scope is accepted and merged, notify
   `ryanovovo` through #47 to make the `differential` job a required check.
   Branch protection remains the owner's action.
4. Record that configuration and the final acceptance decision in #47 before
   closing it and dependent #45 / #46. #43 / #51 final team review and #50
   performance evaluation remain separate work.
