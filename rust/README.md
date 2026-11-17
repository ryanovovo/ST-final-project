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

`Backtest(..., engine='python')` is the default. `engine='rust'` selects the
native broker entry point, which currently raises `NotImplementedError` until
issue #53 implements the first runnable broker.
