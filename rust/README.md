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

## Integer market orders (#44)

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
in Python and keep their identity. Python continues to generate the trade table,
equity curve and statistics.

The native broker copies the open and close arrays after `Strategy.init()`.
These columns must contain positive, finite values representable as `float64`.
The supported dtypes are `float64` and signed `int64` when conversion is
lossless. High and low are unused for
market fills. Changing the market prices during `Strategy.next()` is outside
the native broker's data contract.

Unsupported settings such as callable commission, nondefault margin,
`trade_on_close=True`, `hedging=True`, and `exclusive_orders=True` raise
`NotImplementedError` before strategy initialization. Initial cash must be
positive and finite, and spread must be between -1 and 1 (exclusive).
Unsupported actions raise `NotImplementedError` when submitted or when first
encountered during a broker step. These include non-market and bracket orders,
`Order.cancel()`, proportional orders, sizes above 2^53 units, partial closes,
insufficient margin and bankruptcy. Market orders that would require a partial
offset are also deferred. Result pickling is outside this batch.

Run the no-order benchmark and the native market-order comparisons:

```sh
uv run --no-sync python -m benchmarks.run_baseline --engine rust --workloads noop --bars 10000 --repeat 1
uv run --no-sync python -m unittest backtesting.test.test_native
```
