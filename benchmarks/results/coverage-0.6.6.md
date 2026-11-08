# 覆蓋率基準（v0.6.6）

| 指標 | 數值 |
|---|---:|
| Line + branch | **93.06%** |
| Line | 94.95%（1599 / 1684） |
| Branch | 86.21%（400 / 464） |

## 各模組

| Name                        |    Stmts |     Miss |   Branch |   BrPart |      Cover |
|---------------------------- | -------: | -------: | -------: | -------: | ---------: |
| backtesting/\_\_init\_\_.py |       20 |        4 |        4 |        2 |     75.00% |
| backtesting/\_plotting.py   |      409 |       18 |      110 |       15 |     93.64% |
| backtesting/\_stats.py      |      131 |        2 |       24 |        0 |     98.71% |
| backtesting/\_util.py       |      233 |       14 |       36 |        6 |     92.57% |
| backtesting/backtesting.py  |      685 |       35 |      222 |       23 |     93.38% |
| backtesting/lib.py          |      206 |       12 |       68 |       12 |     89.78% |
| **TOTAL**                   | **1684** |   **85** |  **464** |   **58** | **93.06%** |

## 量測口徑

定義在 `benchmarks/coverage.cfg`：量測 `backtesting/` 的原始碼，不含 `backtesting/test/` 與 `_version.py`，且沒有排除任何程式碼行。
專案原本的 `setup.cfg` 會排除 `return`、`raise` 等開頭的行，數字會偏高，因此不採用。

## 環境

- Commit `70ea0c2`（`backtesting/` 內容與 tag `0.6.6` 相同）
- Darwin arm64，Python 3.12.15
- coverage 7.17.2、numpy 2.5.4、pandas 3.0.6、bokeh 3.10.2
- `TestDocs.test_examples` 只在 Linux 執行，所以這份基準不含該測試

## 重現方式

```bash
uv sync
uv run coverage run --rcfile=benchmarks/coverage.cfg -m backtesting.test
uv run coverage combine --rcfile=benchmarks/coverage.cfg
uv run coverage report --rcfile=benchmarks/coverage.cfg
```

`combine` 可能回報少數資料檔錯誤，那是閒置的 worker 被終止時留下的空檔，不影響結果。
