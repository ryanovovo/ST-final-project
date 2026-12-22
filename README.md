# Software Testing Final Project

This repository is a software testing course project based on
[Backtesting.py](https://github.com/kernc/backtesting.py). We strengthen the
original Python engine's tests and implement a Rust matching engine while
checking observable behavior against Python v0.6.6.

- **Repository:** [ST-final-project](https://github.com/ryanovovo/ST-final-project)
- **Team members:** 廖友綸 ([@ryanovovo](https://github.com/ryanovovo)),
  曾紹幃 ([@fakraze](https://github.com/fakraze)), and
  林悦揚 ([@yangerder](https://github.com/yangerder))
- **Final report and slides:** [final_report/](final_report/)
- **Test design and evidence:** [doc/](doc/) and
  [benchmarks/results/](benchmarks/results/)

## Reproduce the Project

Use Linux or WSL2 with [uv](https://docs.astral.sh/uv/), Python 3.12, a
stable Rust toolchain (`rustc` and `cargo`), and a working C linker/C build
toolchain. The upstream package declares Python >= 3.9; Python 3.12 is the
reproducibility target for this repository's development lockfile and CI.

From a fresh clone, run these commands in the repository root:

```sh
uv sync --locked
VIRTUAL_ENV="$PWD/.venv" uvx --from maturin==1.16.0 maturin develop --uv --manifest-path rust/Cargo.toml
uv run --no-sync python -c 'import backtesting._native'
```

The import checks that the native module was installed. After `maturin
develop`, use `uv run --no-sync` so uv does not remove the editable native
extension when it synchronizes dependencies. If you later run `uv sync`,
repeat the maturin build. See [rust/README.md](rust/README.md) for engine
compatibility, limitations, and Rust-specific commands.

## Minimal Rust Backtest

The original Python matching engine is the default. Set `engine="rust"`
to select the native matching engine:

```python
from backtesting import Backtest, Strategy
from backtesting.test import GOOG


class BuyOnce(Strategy):
    def init(self):
        pass

    def next(self):
        if len(self.data) == 2:
            self.buy()


bt = Backtest(GOOG, BuyOnce, cash=10_000, finalize_trades=True, engine='rust')
result = bt.run()
print(result['Equity Final [$]'])
```

Run the snippet with the Python interpreter in `.venv` after building the
extension. Unsupported native features raise `UnsupportedEngineFeatureError`
instead of silently switching engines; see `rust/README.md` for the supported
scope and the documented Python `-O` difference.

## Run Tests

From the repository root after installing the native extension:

```sh
# Python engine regression tests (the original 80 plus ours), with warnings as errors
uv run --no-sync python -m backtesting.test

# Native compatibility tests and randomized Python/Rust comparisons
uv run --no-sync python -m unittest backtesting.test.test_native backtesting.test.test_native_random

# Hypothesis-based differential tests
uv run --no-sync python -m pytest backtesting/test/test_differential.py --hypothesis-profile=ci

# Formal Issue #47 acceptance inventory (with per-case classifications)
uv run --no-sync python -m backtesting.test.test_issue47_acceptance

# Rust accounting and regression tests, without Python bindings
cargo +stable test --manifest-path rust/Cargo.toml --no-default-features

```

The formal acceptance inventory comprises **231 rows**: **223 matched**,
**1 documented and accepted difference**, **6 explicitly unsupported cases**,
and **1 injected-fault sensitivity check**. These are different outcome
categories, not 231 successful equivalence matches. See
[the validation report](doc/issue-47-differential-validation.md) for exact
cases, evidence, and limitations.

## Coverage, Mutation Testing, and Benchmarks

```sh
# Local coverage using the project's CI coverage configuration
uv run --no-sync coverage run --rcfile=benchmarks/coverage.cfg -m backtesting.test
uv run --no-sync coverage run --rcfile=benchmarks/coverage.cfg -m unittest backtesting.test.test_native
uv run --no-sync coverage combine --rcfile=benchmarks/coverage.cfg
uv run --no-sync coverage report --rcfile=benchmarks/coverage.cfg

# Python mutation testing (CPU/memory intensive; use at most 4 workers initially)
TQDM_DISABLE=1 BOKEH_BROWSER=none SKIP_TIMING_TESTS=1 uv run --no-sync mutmut run --max-children 4 \
    'backtesting.backtesting.xǁ_Brokerǁ*' 'backtesting.backtesting.xǁOrderǁ*' \
    'backtesting.backtesting.xǁTradeǁ*' 'backtesting.backtesting.xǁPositionǁ*' \
    'backtesting.backtesting.x__commission_rates*'

# Small, repeatable native-engine benchmark
VIRTUAL_ENV="$PWD/.venv" uvx --from maturin==1.16.0 maturin develop --release --uv --manifest-path rust/Cargo.toml
uv run --no-sync python -m benchmarks.run_baseline --engine rust --workloads noop --bars 10000 --repeat 1
```

The coverage commands above include the native Python adapter and combine
the results using the same configuration as CI. Historical and recent results, including methodology and limitations,
are recorded in [Python mutation measurements](benchmarks/results/mutation-0.6.6.md),
[performance analysis](benchmarks/results/issue-50-analysis.md), and
[the benchmark results directory](benchmarks/results/). For Rust mutation
evidence, use the versioned cargo-mutants reports there. Do not compare
mutation percentages across different revisions without checking their
denominators. Longer benchmark campaigns are documented in the same directory.

---

## Original Backtesting.py Documentation

The original upstream README, including its worked example and complete
statistics output, is retained below for compatibility and reference.

[![](https://i.imgur.com/E8Kj69Y.png)](https://kernc.github.io/backtesting.py/)

Backtesting.py
==============
[![Build Status](https://img.shields.io/github/actions/workflow/status/kernc/backtesting.py/ci.yml?branch=master&style=for-the-badge)](https://github.com/kernc/backtesting.py/actions)
[![Code Coverage](https://img.shields.io/codecov/c/gh/kernc/backtesting.py.svg?style=for-the-badge&label=Covr)](https://codecov.io/gh/kernc/backtesting.py)
[![Source lines of code](https://img.shields.io/endpoint?url=https%3A%2F%2Fghloc.vercel.app%2Fapi%2Fkernc%2Fbacktesting.py%2Fbadge?filter=.py%26format=human&style=for-the-badge&label=SLOC&color=skyblue)](https://ghloc.vercel.app/kernc/backtesting.py)
[![Backtesting on PyPI](https://img.shields.io/pypi/v/backtesting.svg?color=blue&style=for-the-badge)](https://pypi.org/project/backtesting)
[![PyPI downloads](https://img.shields.io/pypi/dd/backtesting.svg?style=for-the-badge&label=D/L&color=skyblue)](https://pypistats.org/packages/backtesting)
[![Total downloads](https://img.shields.io/pepy/dt/backtesting?style=for-the-badge&label=%E2%88%91&color=skyblue)](https://pypistats.org/packages/backtesting)
[![Stars](https://img.shields.io/github/stars/kernc/backtesting.py?color=silver&style=for-the-badge&label=%e2%ad%90)](https://github.com/kernc/backtesting.py)
[![GitHub Sponsors](https://img.shields.io/github/sponsors/kernc?color=pink&style=for-the-badge&label=%E2%99%A5)](https://github.com/sponsors/kernc)

Backtest trading strategies with Python.

[**Project website**](https://kernc.github.io/backtesting.py) + [Documentation] &nbsp;&nbsp;|&nbsp; [YouTube]

[Documentation]: https://kernc.github.io/backtesting.py/doc/backtesting/
[YouTube]: https://www.youtube.com/results?q=%22backtesting.py%22

Installation
------------

    $ pip install backtesting

Or if you prefer the bleeding edge:

    $ pip install git+https://github.com/kernc/backtesting.py


Usage
-----
```python
from backtesting import Backtest, Strategy
from backtesting.lib import crossover

from backtesting.test import SMA, GOOG


class SmaCross(Strategy):
    def init(self):
        price = self.data.Close
        self.ma1 = self.I(SMA, price, 10)
        self.ma2 = self.I(SMA, price, 20)

    def next(self):
        if crossover(self.ma1, self.ma2):
            self.buy()
        elif crossover(self.ma2, self.ma1):
            self.sell()


bt = Backtest(GOOG, SmaCross, commission=.002,
              exclusive_orders=True)
stats = bt.run()
bt.plot()
```

Results in:

```text
Start                     2004-08-19 00:00:00
End                       2013-03-01 00:00:00
Duration                   3116 days 00:00:00
Exposure Time [%]                       94.27
Equity Final [$]                     68935.12
Equity Peak [$]                      68991.22
Return [%]                             589.35
Buy & Hold Return [%]                  703.46
Return (Ann.) [%]                       25.42
Volatility (Ann.) [%]                   38.43
CAGR [%]                                16.80
Sharpe Ratio                             0.66
Sortino Ratio                            1.30
Calmar Ratio                             0.77
Alpha [%]                              450.62
Beta                                     0.02
Max. Drawdown [%]                      -33.08
Avg. Drawdown [%]                       -5.58
Max. Drawdown Duration      688 days 00:00:00
Avg. Drawdown Duration       41 days 00:00:00
# Trades                                   93
Win Rate [%]                            53.76
Best Trade [%]                          57.12
Worst Trade [%]                        -16.63
Avg. Trade [%]                           1.96
Max. Trade Duration         121 days 00:00:00
Avg. Trade Duration          32 days 00:00:00
Profit Factor                            2.13
Expectancy [%]                           6.91
SQN                                      1.78
Kelly Criterion                        0.6134
_strategy              SmaCross(n1=10, n2=20)
_equity_curve                          Equ...
_trades                       Size  EntryB...
dtype: object
```
[![plot of trading simulation](https://i.imgur.com/xRFNHfg.png)](https://kernc.github.io/backtesting.py/#example)

Find more usage examples in the [documentation].


Features
--------
* Simple, [well-documented API](https://kernc.github.io/backtesting.py/doc/backtesting/backtesting.html)
* Blazing fast execution
* Built-in [optimizer](https://kernc.github.io/backtesting.py/doc/examples/Quick%20Start%20User%20Guide.html#Optimization)
  based on [SAMBO](https://sambo-optimization.github.io)
* [Library of composable base strategies](https://kernc.github.io/backtesting.py/doc/examples/Strategies%20Library.html)
  and related utilities
* Indicator-library-agnostic (BYO)
* Supports _any_ financial instrument with OHLC(V) candlestick data
* [Detailed trade results](https://kernc.github.io/backtesting.py/doc/examples/Quick%20Start%20User%20Guide.html#Trade-data)
  provided as simple Series/DataFrame objects
* [Interactive visualizations](https://kernc.github.io/backtesting.py/#example)

![xkcd.com/1570](https://imgs.xkcd.com/comics/engineer_syllogism.png)


Bugs
----
Before reporting bugs or posting to the
[discussion board](https://github.com/kernc/backtesting.py/discussions),
please read [contributing guidelines](CONTRIBUTING.md), particularly the section
about crafting useful bug reports and ```` ``` ````-fencing your code.
The maintainers thank you!


Alternatives
------------
See [alternatives.md] for a list of alternative Python
backtesting frameworks and related packages.

[alternatives.md]: https://github.com/kernc/backtesting.py/blob/master/doc/alternatives.md
