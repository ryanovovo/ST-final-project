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

## Integer market and conditional orders (#44, #45)

`Backtest(..., engine='python')` remains the default. With `engine='rust'`,
Python runs the strategy and advances the bars. The native broker fills integer
market buy/sell orders at the next open, records per-bar equity, and accounts for
cash, spread, and entry/exit commissions. A scalar commission is relative. A
`(fixed, relative)` tuple combines the two fees. Relative rebates follow the
Python engine's limits.

Same-direction orders open separate trades. Opposite orders offset whole trades
in FIFO order and can open a new trade with any remaining units. `Trade.close()`
and `Position.close()` submit whole-trade market closes ahead of ordinary
orders. Both values of `finalize_trades` are supported. With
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

Unsupported settings such as callable commission, nondefault margin,
`trade_on_close=True`, `hedging=True`, and `exclusive_orders=True` raise
`backtesting.UnsupportedEngineFeatureError` before strategy initialization.
Initial cash must be positive and finite, and spread must be between -1 and 1
(exclusive). Unsupported actions raise the same exception when submitted or
when first encountered during a broker step. These include
proportional orders, sizes above
2^53 units, partial closes, insufficient margin, bankruptcy, and market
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

## Fuzz matching and accounting (#42)

The Python extension and fuzz target use the same Rust broker in
`src/broker.rs`. The target disables the Cargo `python` feature so it can
build and run without PyO3 or a Python interpreter. Use an x86-64 Linux host
with a C/C++ toolchain and nightly Rust:

```sh
rustup toolchain install nightly --profile minimal
cargo install cargo-fuzz --version 0.13.2 --locked
cargo +nightly fuzz run --fuzz-dir rust/fuzz broker_accounting -- -max_total_time=60 -max_len=387 -seed=4242
```

The target generates 1–64 positive OHLC bars. It varies the spread, fixed and
relative fees, and the sequence of integer market orders, whole-position FIFO
reversals and explicit closes. It also mixes market and close orders,
submits duplicate closes, and offsets a prefix of whole trades. A separate
position model checks pending order priority, exact FIFO trade IDs, and
entry and exit bars. It checks fill prices and accounting after each step: position size, cash, total fees, unrealized
P&L, current equity and the recorded equity point. It also checks that trade
IDs do not repeat and that market orders do not remain pending after a step.
The size and cash bounds stay within the supported first-batch range. Expand
the generator and assertions as later batches add behavior.

Re-run a failure by passing its artifact path to the same target:

```sh
cargo +nightly fuzz run --fuzz-dir rust/fuzz broker_accounting rust/fuzz/artifacts/broker_accounting/<artifact>
```

Include the failing artifact, the source revision and the exact command in
the issue report. For CI, a separate Linux job can cache the pinned cargo-fuzz
installation and Cargo build artifacts, then run the same target for 15–30
seconds. Set a job timeout to include the first tool installation and build.
Keep the longer run available for local or scheduled checks.

The first Linux AddressSanitizer run used seed 4242 and a 60-second time
budget. It completed 124,262 inputs in 61 seconds with no sanitizer
findings or assertion failures. On this host, installing cargo-fuzz took
about 35 seconds and the first instrumented build took about 41 seconds.
A warm rebuild took about 2 seconds. These measurements support a separate,
cached Linux CI job with a 15–30 second execution budget.

For a quick build or CI check without sanitizers, stable Rust can run the same
target with `-s none`:

```sh
cargo +stable fuzz run --fuzz-dir rust/fuzz -s none broker_accounting -- -max_total_time=60 -max_len=387 -seed=4242
```

The updated target completed 352,211 inputs in 61 seconds on this path.
Two fixed inputs also passed on the unchanged broker and failed when the
broker was deliberately switched from FIFO to LIFO or when explicit closes
were appended instead of given priority. Those checks exercise ordering
separately from aggregate P&L and total position size.

The 80,200-input smoke run on the conditional-order implementation reused the
market-order generator. It checked that the updated broker continues to handle
market orders and accounting under fuzzing. Limit, stop and SL/TP matching are
covered by the fixed Python/Rust cases in `test_native.py`. Formal acceptance
of the conditional-order batch remains tracked by #47: re-run the differential
suite against the integrated master revision before closing #45.

## Differential tests (#48)

`backtesting/test/test_differential.py` compares the Python and Rust engines on
generated inputs. Build the native module first, as above: the tests that run
Rust skip without it. The CI job `differential` runs the same commands, and also
fails if any test is skipped:

```sh
uv run --no-sync python -c "import backtesting._native"
DIFF_FAILURE_DIR=diff-failures uv run --no-sync python -m pytest \
    backtesting/test/test_differential.py -v -rs --tb=short \
    --hypothesis-profile=ci --junitxml=diff-failures/junit.xml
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
