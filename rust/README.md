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
