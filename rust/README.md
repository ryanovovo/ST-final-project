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

## No-order backtests (#53)

`Backtest(..., engine='python')` is the default. Use `engine='rust'` for strategies
that place no orders. The Python loop calls the Rust broker on each processed bar
to record equity. Python fills the warm-up bars and builds the reported equity
curve. Both values of `finalize_trades` are supported,
including the extra broker call on the last bar when finalizing.

The Rust broker supports positive initial cash with the default trading settings
(`spread=0`, scalar `commission=0`, `margin=1`, `trade_on_close=False`,
`hedging=False`, and `exclusive_orders=False`). Other trading settings, including
tuple and callable commissions, raise `backtesting.UnsupportedEngineFeatureError`
when `run()` creates the broker, before the strategy starts. The no-order broker
also raises this exception when a strategy attempts to place an order.
The exception subclasses `NotImplementedError` and identifies a feature outside
the current Rust support scope.

Run the `noop` workload and the test that compares the full equity curve with Python:

```sh
uv run --no-sync python -m benchmarks.run_baseline --engine rust --workloads noop --bars 10000 --repeat 1
uv run --no-sync python -m unittest backtesting.test.test_native.TestNativeBuild.test_noop_matches_python
```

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
