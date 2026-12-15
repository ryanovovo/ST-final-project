# Native engine (Rust)

Build and test the `backtesting._native` extension. Use `uv` for Python
dependencies, and run these from the repository root:

```sh
uv sync --locked
VIRTUAL_ENV="$PWD/.venv" uvx --from maturin==1.16.0 maturin develop --uv --manifest-path rust/Cargo.toml
uv run --no-sync python -c "import backtesting._native"
uv run --no-sync python -m unittest backtesting.test.test_native
uv run --no-sync python -m backtesting.test
```

The native build requires a Rust toolchain and a C linker. `maturin develop` installs the
extension into the same `.venv` created by `uv sync`; `--no-sync` keeps it
installed for the following commands. A later `uv sync` may remove the native
extension, in which case run `maturin develop` again.

## Market and conditional orders (#44, #45, #46)

`Backtest(..., engine='python')` remains the default. With `engine='rust'`,
Python runs the strategy and advances the bars. The native broker fills integer
market buy/sell orders at the next open, records per-bar equity, and accounts for
cash, spread, and entry/exit commissions. A scalar commission is relative. A
`(fixed, relative)` tuple combines the two fees. Relative rebates follow the
Python engine's limits.

Same-direction orders open separate trades. With hedging disabled, opposite orders offset trades in FIFO order, including
partial offsets, and can open a new trade with remaining units. With
`hedging=True`, opposite positions coexist. `Trade.close(portion)` and
`Position.close(portion)` queue full or partial closes ahead of ordinary orders. Both values of `finalize_trades` are supported. With
`finalize_trades=True`, the final broker step reuses the last bar's open and can
also process orders submitted in the last strategy callback, as in Python.

Strategies access orders, trades and the position through the existing public
interfaces. Native orders and trades have stable IDs, and a retained Python
reference is reused when the strategy queries the same order or trade. Tags stay
in Python and keep their identity. Custom attributes attached to an order or
trade proxy may be lost if no Python reference retains that proxy. Python continues to generate the trade table,
equity curve and statistics.

The native broker copies OHLC arrays after `Strategy.init()`. The columns must
contain finite values representable exactly as `float64`. Open and Close use
`float64` or signed `int64`; High and Low also accept narrower signed integer
dtypes. All floating-point columns must use `float64`. NumPy can compare a
Python order price with a float32 bar using float32 precision, so widening the
bar before comparing can change whether a boundary price matches. The Rust
engine rejects narrower floating-point columns with
`UnsupportedEngineFeatureError`. No-order backtests accept negative prices and
`High < Low`.
Bars with pending orders or open positions require positive open and close prices.
Changing market prices during `Strategy.next()` is outside the native broker's
data contract.

Limit, stop-market and stop-limit matching uses the current bar's high and low.
When a stop is touched it clears immediately. If a stop-limit could have touched
its limit before triggering the stop, the remaining limit order waits for a
subsequent pass, which may be a rerun of the same bar. SL orders enter at the
front of the queue and TP orders enter at the back. Closing a trade removes both
linked orders, and a filled SL retains its trigger for the trade table. Market
brackets and unambiguous stop-market TP hits can rerun the entire pending queue
on the same bar. Ambiguous same-bar SL/TP hits emit the Python `UserWarning` at
the same processing stage, including when warnings are treated as errors.

`Order.cancel()` removes pending orders, including linked SL/TP orders, and
clears their trade's corresponding link. `Trade.sl` and `Trade.tp` support
replacement or cancellation with `None`. A stale reference to a consumed SL or
TP raises `ValueError` when its removal is attempted. A new TP on a closed trade
with no prior TP still queues and raises `AssertionError` on a matching bar,
following the Python v0.6.6 behavior.

Unsupported settings such as callable commission raise
`backtesting.UnsupportedEngineFeatureError` before strategy initialization.
Initial cash must be positive and finite, and spread must be between -1 and 1
(exclusive). Unsupported actions raise the same exception when submitted or
when first encountered during a broker step. These include
sizes above 2^53 units and market
trading on bars with nonpositive open or close prices. Canceling a filled
order raises `ValueError` at the call, as in the Python engine. The
unsupported-feature exception is a subclass of `NotImplementedError`. An
ordinary `NotImplementedError` from a strategy propagates as a strategy
failure. Direct result pickling raises `UnsupportedEngineFeatureError` and is
outside this batch. Grid `optimize()` omits previous Rust results from the
worker configuration, so it also works after `run()` has been called.
Noninteger unit sizes such as `2.5` raise `ValueError` at the native broker
submission boundary. Normally `Strategy.buy()` / `sell()` reject these first
with `AssertionError`; under `python -O`, this explicit rejection differs from
the Python oracle's truncation. #23 records this as an explicit known difference.

Run the no-order benchmark and the native order comparisons (including fixed
Python-oracle cases for queue ordering, same-bar reruns, warnings and cancellation):

```sh
uv run --no-sync python -m benchmarks.run_baseline --engine rust --workloads noop --bars 10000 --repeat 1
uv run --no-sync python -m unittest backtesting.test.test_native
```

## Position accounting (#46)

Relative orders (`0 < abs(size) < 1`) size at fill time using the available
margin and the cost of the submitted size, including fixed fees. FIFO netting
can partially close a trade. `Trade.close(portion)` queues a partial close
using Python's ties-to-even rounding and a minimum of one unit. A partial close
resizes attached SL/TP orders and keeps the remaining trade's identity.

Orders that cannot fund a single unit or their residual position emit the
corresponding Python `UserWarning`. A warning handler sees the queued order
before removal and sees any FIFO closes that already occurred. The warning
callback runs without a live mutable Rust borrow, so inspecting the broker or
changing its queue can reenter the native interface.

`margin` controls leverage (`1 / margin`); both sizing and funding checks use
available margin times leverage. `exclusive_orders=True` cancels ordinary
pending orders and queues closes of active trades before submitting the new
order. As in Python v0.6.6, cancellation while iterating can skip the next order.

With `trade_on_close=True`, noncontingent market orders (including explicit
trade closes and finalization) use the previous close and previous bar index.
Triggered stop-market orders use the previous close as their base but keep the
current bar index, even when that base lies outside the current range. SL/TP
orders still match against the current bar. Exit proxies preserve the source
Open/Close scalar dtype.

When equity reaches zero or becomes negative, the broker closes trades at the
current close, sets cash and the remaining equity buffer to zero, and raises
the Python `_OutOfMoneyError` caught by `Backtest.run()`. It preserves the oracle's
list-mutation behavior: every other active trade is closed and the others remain
observable on the strategy. This is compatibility with v0.6.6, not a new
liquidation policy.

`test_native.py` compares the two engines across leverage, hedging, exclusive
orders, trade-on-close, partial closes, funding warnings and bankruptcy,
including per-bar queues, positions, cash and available margin. Formal #47
acceptance and the shared differential CI gate remain separate deliverables.
Callable commission, moving the bar loop to Rust, zero-copy data and result
pickling remain deferred.

## Rust tests and fuzzing (#42, #89)


The Python extension, Rust integration tests and fuzz target use the same
broker in `src/broker.rs`. The tests and fuzz target disable Cargo's `python`
feature, so they need neither PyO3 linkage nor a Python interpreter. From the
repository root, use stable Rust and a C/C++ toolchain:

```sh
cargo +stable test --manifest-path rust/Cargo.toml --no-default-features
cargo +stable install cargo-fuzz --version 0.13.2 --locked
cargo +stable fuzz run --fuzz-dir rust/fuzz -s none broker_accounting -- -max_total_time=60 -max_len=387 -seed=4242
```

`rust/tests/broker_accounting.rs` checks FIFO reversals, close-order priority,
duplicate closes, spread, entry/exit commissions, cash/equity and error-path
state. It also replays the committed bytes in `rust/fuzz/regressions/` using
the **same independent model** as the fuzz target (`rust/fuzz/model.rs`).
The seed corpus is committed in `rust/fuzz/corpus/broker_accounting/`.
It intentionally starts with copies of the fixed regressions: libFuzzer may
merge or minimize corpus inputs, while `regressions/` keeps the exact bytes
used by `include_bytes!` in deterministic tests.
A campaign may add more corpus files locally; those generated files are ignored.

The target generates 1–64 positive OHLC bars and varies spread, fixed and
relative fees, integer market orders, FIFO reversals and explicit closes.
It mixes markets with closes, duplicate closes and whole-trade prefix offsets.
The independent model checks pending priority, exact FIFO trade IDs, entry/exit
bars, and the opening order ID (which supplies Python trade tags), including
closed trades. Each step also checks fill prices, position size, cash, total
fees, unrealized P/L, equity and its recorded point. Tuple assertions identify
the bar and trade so an ordering failure can be located without a debugger.
The accounting target does not generate limit, stop or SL/TP orders; fixed
Python/Rust cases in `test_native.py` cover those matching paths.
Formal acceptance of the conditional-order batch remains tracked by #47:
re-run the differential suite against the integrated master revision before
closing #45.

Replay the fixed regressions or a crash artifact with stable Rust:

```sh
cargo +stable test --manifest-path rust/Cargo.toml --no-default-features fixed_fuzz_inputs -- --nocapture
cargo +stable fuzz run --fuzz-dir rust/fuzz -s none broker_accounting rust/fuzz/regressions/fifo-reversal
cargo +stable fuzz run --fuzz-dir rust/fuzz -s none broker_accounting rust/fuzz/regressions/close-priority
cargo +stable fuzz run --fuzz-dir rust/fuzz -s none broker_accounting rust/fuzz/artifacts/broker_accounting/<artifact>
```

`fifo-reversal` opens two trades and reverses beyond both; it detects LIFO
instead of FIFO even when the final position agrees. `close-priority` mixes
an explicit close with an opposite market and detects appending closes.
`duplicate-close` covers repeated parent close instructions; `rebate-spread`
uses negative relative fees, a fixed fee and a short entry. Fixed input bytes
start with spread/relative/fixed fee settings, followed by six-byte OHLC and
command rows; their decoder lives next to the model.

These are **accounting assertions without sanitizers**. To check memory safety
with AddressSanitizer, install nightly and omit `-s none`:

```sh
rustup toolchain install nightly --profile minimal
cargo +nightly fuzz run --fuzz-dir rust/fuzz broker_accounting -- -max_total_time=60 -max_len=387 -seed=4242
```

Record `rustc -Vv`, `cargo fuzz --version`, source revision, exact command,
corpus and any crash artifact in a report. Seed 4242 alone does not fix an
entire campaign: libFuzzer evolves the corpus and execution counts depend on
machine speed. The committed inputs provide deterministic regression replay.

### Error paths and remaining scope

Partial FIFO offsets now close a reduced copy and retain the remaining trade.
The Rust regression checks both IDs and the original opening order ID.
Insufficient margin is checked **after successful FIFO offsets**: the broker
returns a funding warning with the order still queued and the offset trades
already closed. The caller delivers that warning before removing the order;
if Python turns it into an exception, the queued order remains observable.
Do not use a blanket "every error is atomic" property. The random accounting
generator deliberately uses ample cash and whole-trade sizes; partial closes
and funding-warning transitions have separate fixed tests.

Zero-valued submitted order prices retain their Python scalar types in proxy
metadata, including after a proxy is recreated; native matching still treats
zero as unset. This avoids the previous integer `0` versus native `0.0`
difference without changing matching prices.

The pending queue still uses linear membership lookup/removal per processed
order, so large queues can cost O(n²). #89 does not replace this structure:
warning callbacks can cancel/reorder orders during a snapshot, and changing
its representation requires dedicated matching/reentrancy validation. #50
must report queue sizes and measure large pending queues before attributing
speedups to Rust; the bundled baseline workloads do not establish a bound
for arbitrary user strategies. This is a documented performance limitation,
not a claim that worst-case behavior is negligible.

### CI ownership and earlier measurements

CI runs a 20-second fuzz smoke job, plus `cargo test --no-default-features`,
fmt and clippy; see [Rust checks in CI](#rust-checks-in-ci-78). Longer
campaigns stay available locally. The first AddressSanitizer campaign
completed 124,262 inputs in 61 seconds without findings; installation took
about 35 seconds, first instrumented build about 41 seconds and warm rebuild
about 2 seconds. An earlier stable unsanitized run completed 352,211 inputs
in 61 seconds. These are historical #42 measurements, not results for every
future revision; record fresh checks in the PR that changes the target.

## Differential tests (#48)

`backtesting/test/test_differential.py` compares the Python and Rust engines on
generated inputs. Build the native module first, as above: the tests that run
Rust skip without it. The #47 acceptance inventory fails when the native module
is absent. The CI job `differential` runs the same commands; it rejects skipped
pytest items, and the inventory fails on any skipped native evidence:

```sh
uv run --no-sync python -c "import backtesting._native"
DIFF_FAILURE_DIR=diff-failures uv run --no-sync python -m pytest \
    backtesting/test/test_differential.py -v -rs --tb=short \
    --hypothesis-profile=ci --junitxml=diff-failures/junit.xml
uv run --no-sync python -m backtesting.test.test_issue47_acceptance \
    --output diff-failures/acceptance.json
```

The Hypothesis profiles are defined in `backtesting/test/conftest.py`:

- `ci` runs a fixed number of examples with `derandomize=True`, so every run of
  the same commit tests the same examples. Pull requests use it.
- `thorough` runs ten times as many random examples. The monthly scheduled CI run
  uses it. To run it by hand:

  ```sh
  uv run --no-sync python -m pytest backtesting/test/test_differential.py --hypothesis-profile=thorough
  ```

Without `--hypothesis-profile`, Hypothesis runs its `default` profile (100 random
examples), or `ci` when the `CI` environment variable is set.

When the job fails, it uploads the `differential-failure-attempt-<n>` artifact:
`pytest.log` and `junit.xml`, plus `failing_ohlc.csv` and `failure.json` from
tests that save their input to `DIFF_FAILURE_DIR`. To replay a failure, run the
`ci` command above on the same commit; it repeats the same examples. A failing
Hypothesis test also prints a `@reproduce_failure(...)` decorator in `pytest.log`;
add it to the test temporarily to rerun exactly that example.

### Committed acceptance inventory (#47)

[`test_issue47_acceptance.py`](../backtesting/test/test_issue47_acceptance.py)
assigns one stable ID and one classification to each supported settings case,
fixed evidence group, exact #23 oracle scenario and explicit unsupported case.
Run it with `--list` to inspect IDs or `--case '<exact-ID>'` to replay a row.
The JSON includes the source commit, dirty-tree indicator, source digests,
settings, classifications and per-batch totals. Fixed-group subtest counts,
pytest items, Hypothesis examples and random-program inputs are separate units.
The `python -O` case retains the accepted raw mismatch as `known_difference`,
not matched or unsupported. See the
[acceptance matrix and results](../doc/issue-47-differential-validation.md).
CI publishes the report for review; making `differential` a required branch
check remains the owner action after formal #47 acceptance.

### Random strategy programs (#46, #47)

`backtesting/test/test_native_random.py` runs seeded random strategies on both
engines. Each case number seeds the GOOG window (30–249 bars), the broker
settings (cash, fixed and relative commission, spread, `margin`, `hedging`,
`exclusive_orders`, `trade_on_close`, `finalize_trades`) and the strategy. The
strategy places market, limit and stop orders with integer or relative sizes and
optional SL/TP, closes trades and the position fully or partially, cancels
orders and changes SL/TP. The test compares exceptions, `UserWarning` messages,
`_trades`, the equity curve, the scalar stats, and what the strategy sees on
every bar: equity, cash, available margin, position, trades and orders.

The `native-build` job runs 200 cases (about 4 seconds), and the test fails if
the batch has no bankruptcy, margin warning, partial close or short trade. Run
more cases, or replay one reported case:

```sh
uv run --no-sync python -m backtesting.test.test_native_random --cases 3000
uv run --no-sync python -m backtesting.test.test_native_random --case 294
NATIVE_RANDOM_CASES=1000 uv run --no-sync python -m unittest backtesting.test.test_native_random
```

Order sizes are compared without coercion, including their `int` or `float`
types. After an integer FIFO fill reduces a trade, both engines' SL/TP orders
take the trade's `int` size.

## Rust checks in CI (#78)

The `native-build` job checks the Rust code before running the Python tests. Run
the same commands from the repository root:

```sh
rustup toolchain install 1.100.0 --profile minimal --component rustfmt,clippy
cargo +1.100.0 fmt --manifest-path rust/Cargo.toml --check
cargo +1.100.0 fmt --manifest-path rust/fuzz/Cargo.toml --check
VIRTUAL_ENV="$PWD/.venv" cargo +1.100.0 clippy --manifest-path rust/Cargo.toml --all-targets -- -D warnings
cargo +1.100.0 clippy --manifest-path rust/Cargo.toml --all-targets --no-default-features -- -D warnings
cargo test --manifest-path rust/Cargo.toml --no-default-features
```

rustfmt and clippy use a pinned toolchain, like flake8 and mypy in `uv.lock`, so a
new stable release cannot fail CI with lints that did not exist before. To update
it, change `RUST_LINT_TOOLCHAIN` in `.github/workflows/ci.yml` and the version
above, then fix any new findings in the same pull request. Clippy runs once with
the default `python` feature (PyO3 finds the interpreter through `VIRTUAL_ENV`) and
once without it, which also checks that `src/broker.rs` builds without PyO3.
`cargo test` runs without the `python` feature because the test binaries would
otherwise need to link libpython.

`rust/Cargo.toml` allows clippy's `type_complexity`: the PyO3 methods return plain
tuples, such as the four optional order prices.

The `fuzz-smoke` job runs the fuzz target for 20 seconds with stable Rust and
`-s none`, and uploads `rust/fuzz/artifacts` if it fails. It caches cargo-fuzz
and the fuzz build, and it is not a required check. The local commands and
longer AddressSanitizer runs are described in the fuzzing section above.
