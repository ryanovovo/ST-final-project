# cargo-mutants：差分測試的強度（`0a26035`）

Refs #49。對 Rust 引擎的 `rust/src/broker.rs` 產生 mutant，看比對 Python 與 Rust 的測試抓不抓得到。mutmut（`mutation-0.6.6.md`）量的是 Python 單元測試對 Python 引擎的檢驗能力；這裡量的是以 Python 引擎為 oracle 的測試對 Rust 引擎的檢驗能力（TSD 的 R30、R31）。

| 指標 | `master` 的差分測試 | PR #86 的差分測試 |
|---|---:|---:|
| **差分測試單獨抓到** | **3.4%**（20 / 583） | **82.5%**（481 / 583） |
| 差分測試加上 `test_native` | 95.5%（557 / 583） | 95.5%（557 / 583） |
| 沒抓到 | 25 | 25 |
| 逾時 | 1 | 1 |
| 無法編譯 | 4 | 4 |
| Mutant 總數 | 587 | 587 |

分母是可以編譯的 583 個 mutant。逾時的 1 個不算抓到，但它是無窮迴圈，見下面的說明。

**`master` 的差分測試幾乎不檢驗 Rust 的撮合。** `master` 的 `test_differential.py` 只有兩個測試跑 Rust 引擎：不下單的 `test_python_matches_rust_noop`，以及確認不支援的設定會被歸類的 `test_rust_unsupported_setting_is_classified`。它們只會抓到 equity、持倉這類不下單也會執行的程式碼（20 個），撮合、成交、SL／TP 的 mutant 都要靠 `test_native` 的固定案例。

**PR #86 讓差分測試成為主要的檢驗手段。** PR #86（#47）加入 `test_rust_order_execution_matches_python`，用 6 種策略（市價多單、市價空單、限價、停損、帶 SL／TP、stop-limit）比對 Rust 與 Python。差分測試單獨抓到的比例從 3.4% 提高到 82.5%。但兩者加上 `test_native` 的合計完全相同，沒抓到的 25 個 mutant 也完全相同：PR #86 新抓到的 mutant，`test_native` 原本就抓得到。要再提高分數，需要的是下面列出的輸入，而不是更多相同類型的案例。

PR #86 目前還沒合併（review 狀態為 changes requested），第二欄量的是它的 head `9afc825` 的 `test_differential.py`，引擎仍是 `0a26035`。PR #86 合併或修改後要重新量測。

## 方法

cargo-mutants 只能執行 `cargo test`，但差分測試是 Python 測試，要用 PyO3 建置擴充模組才能執行。所以 `benchmarks/cargo_mutants.py` 只用 cargo-mutants 產生 mutant（`cargo mutants --list --json --diff`），再自己逐一執行：

1. 套用 mutant 的 diff，`cargo build --lib`，把 `lib_native.so` 複製成 `backtesting/_native.cpython-312-x86_64-linux-gnu.so`
2. **差分測試**：`pytest backtesting/test/test_differential.py -q -x -k rust --hypothesis-profile=ci`
3. **`test_native`**：只在第 2 步通過時執行，`unittest -f backtesting.test.test_native`

每個 mutant 的結果是第一個失敗的步驟（`caught_differential`、`caught_native`），都通過則是 `missed`。Rust 的測試在擴充模組無法載入時會 skip，和 CI 的 `differential` job 相同，所以 skip 數比未修改時多也算失敗。每個步驟的時間上限是未修改時的 5 倍（測試至少 30 秒、建置至少 120 秒）。每個 worker 在自己的 `backtesting/`、`rust/` 副本與 `CARGO_TARGET_DIR` 中建置，互不干擾。

Hypothesis 用固定的 `ci` profile，每次執行產生的輸入相同，兩次量測可以直接比較。

範圍只有 `src/broker.rs`，也就是撮合與帳務。`src/lib.rs` 是 PyO3 的 binding，大多是型別轉換，改壞了通常會在 Python 端直接報錯，沒有納入。

## 各函式

「合計」是差分測試加上 `test_native`。

| 函式 | Mutants | 無法編譯 | 差分（`master`） | 差分（PR #86） | 合計 | 沒抓到 |
|---|---:|---:|---:|---:|---:|---:|
| `Broker::order_prices` | 256 | 0 | 0 | 256 | 256 | 0 |
| `Broker::trade_exit` | 72 | 0 | 0 | 72 | 72 | 0 |
| `Broker::fill_order` | 35 | 0 | 0 | 8 | 26 | 9 |
| `Order::match_bar` | 34 | 1 | 0 | 22 | 28 | 5 |
| `Broker::process_order` | 26 | 0 | 0 | 8 | 20 | 6 |
| `Broker::trade_source` | 18 | 0 | 0 | 18 | 18 | 0 |
| `Broker::trade_return` | 15 | 0 | 0 | 10 | 15 | 0 |
| `Broker::position_pl` | 11 | 0 | 4 | 11 | 11 | 0 |
| `Broker::add_contingent` | 9 | 0 | 0 | 7 | 7 | 2 |
| `Broker::commission` | 9 | 0 | 0 | 5 | 9 | 0 |
| `Broker::begin_step` | 8 | 1 | 0 | 3 | 7 | 0 |
| `Broker::close_trade` | 8 | 0 | 0 | 5 | 8 | 0 |
| `Broker::position_initial_value` | 7 | 0 | 0 | 0 | 7 | 0 |
| `Broker::submit_order` | 7 | 0 | 0 | 4 | 4 | 3 |
| `Trade::gross_pl` | 7 | 0 | 0 | 7 | 7 | 0 |
| `Broker::order` | 6 | 0 | 0 | 4 | 6 | 0 |
| `Broker::equity` | 5 | 0 | 4 | 5 | 5 | 0 |
| `Broker::trade_pl` | 5 | 0 | 0 | 4 | 5 | 0 |
| `Broker::trade_value` | 5 | 0 | 0 | 0 | 5 | 0 |
| `set_price` | 5 | 0 | 0 | 5 | 5 | 0 |
| `Broker::advance` | 4 | 0 | 2 | 3 | 3 | 1（逾時） |
| `Broker::equity_curve` | 4 | 0 | 4 | 4 | 4 | 0 |
| `Broker::trade_contingent` | 4 | 0 | 0 | 4 | 4 | 0 |
| 其餘 14 個函式 | 27 | 2 | 6 | 16 | 25 | 0 |
| **合計** | **587** | **4** | **20** | **481** | **557** | **26** |

`position_initial_value`、`trade_value`、`cancel`、`cash` 只有 `test_native` 抓得到：PR #86 的差分測試比對的是 `Backtest.run()` 的結果，這些值只在策略執行中讀得到，而 6 種策略都沒有讀取它們，也沒有撤單。

## 沒抓到的 mutant

### 等價，或無法從 Python 觸發（7 個）

| Mutant | 原因 |
|---|---|
| `61:30` `size > 0` 改 `>=`（`Order::match_bar`） | `size` 不會是 0 |
| `494:55` `size > 0` 改 `>=`（`Broker::process_order`） | 同上 |
| `183:22`、`183:45` ×2（`Broker::submit_order`，`size == 0 \|\| size > 2^53`） | Python 端已先檢查：`Strategy.buy/sell` 拒絕 `size=0`，`_RustBroker` 對超過 `2**53` 的 size 丟 `UnsupportedEngineFeatureError`，Rust 的檢查只是防禦 |
| `425:18`、`425:26`（`Broker::add_contingent`，`0 < price && price.is_finite()`） | 價格為 0 會先被 `set_price` 當成未設定；`Trade.sl`／`tp` 與下單的 SL／TP 在 Python 端已檢查過範圍 |

### 只影響 `at_open` 的比較（4 個）

`90:31`、`90:63`（限價等於參考價）與 `96:30`、`96:60`（停損等於開盤價）。價格剛好相等時，兩個分支的成交價相同，只差 `at_open` 旗標。Python 端只用這個旗標決定價格的型別：`at_open` 為真時，`Trade.exit_price` 轉成 `Open` 欄的 dtype（`backtesting.py` 的 `_RustTrade`）。行情是 float 時兩者完全相同；只有整數價格的行情，而且價格剛好相等時，才看得出差別。所有測試的行情都是 float，所以沒抓到。

這是**很窄的缺口**：要補的話，需要一個 `Open` 為整數 dtype、限價等於開盤價（或停損等於開盤價）的案例，並比對 `exit_price` 的型別。

### 同一根觸發 SL／TP 的邊界（5 個，真正的缺口）

`495:57`、`495:92`、`497:56`、`497:87`、`504:43`，都在 `Broker::process_order` 決定成交後要重跑（`reprocess`）還是發出 warning 的條件。例如 `sl < bar.low` 改成 `sl <= bar.low`、`&&` 改成 `||`。這正是 TSD 的 B5：SL 或 TP 剛好等於當根的 high／low。Python 端的 B5 已由 #77 的 `test_b5_*` 涵蓋，但沒有任何案例把相同的輸入餵給 Rust。

要補的輸入：停損或限價進場單帶 SL／TP，且 SL 或 TP 剛好等於成交那一根的 high 或 low，多空各一。#47 的差分測試或 `test_native` 都可以。

### 保證金上限的計算（9 個，真正的缺口）

`539:34`、`539:65`（`unit_cost` 中手續費的分攤）與 `565:23` ×2、`565:58` ×2、`567:56`、`568:48`、`568:60`（`margin_used`、`margin_available` 與比較）。Rust 引擎在保證金不足時丟 `Unsupported`，而所有測試的下單金額都遠低於可用保證金，這些算式改壞了也不會讓判斷翻轉。

要補的輸入：下單成本剛好等於、略高於、略低於可用保證金，包含有手續費、有 spread、已有反向部位的情況。#46（PR #91）支援保證金不足之後，這組案例同時可以檢驗 warning 與取消訂單的行為。

### 逾時（1 個）

`375:16` 把 `if !step.reprocess { break; }` 的 `!` 刪掉。沒有重跑時迴圈不會結束，每次都重新處理所有待處理訂單，測試卡住直到逾時。實際上是被抓到了（測試不會通過），但依 cargo-mutants 的慣例另外列出。

## 重現

```bash
cargo install cargo-mutants --version 27.1.0 --locked
uv sync --locked
uv run --no-sync python -m benchmarks.cargo_mutants --jobs 4 --cargo-jobs 2
# PR #86 的差分測試
git show 9afc825:backtesting/test/test_differential.py > /tmp/test_differential_pr86.py
uv run --no-sync python -m benchmarks.cargo_mutants --jobs 4 --cargo-jobs 2 \
    --differential-file /tmp/test_differential_pr86.py \
    --output benchmarks/results/cargo-mutants-0a26035-pr86.json
```

不需要先執行 `maturin develop`，腳本會自己建置。結果寫入 `benchmarks/results/cargo-mutants-<commit>.json`；被抓到的 mutant 不保留 diff，`cargo mutants --list --diff` 可以重新產生。

## 環境

- Linux 6.18（WSL2）、i5-13600K、Python 3.12.14
- rustc 1.100.0、cargo-mutants 27.1.0
- `--jobs 4 --cargo-jobs 2`。未修改時：建置 4.3 秒、差分測試 1.3 秒（PR #86 為 1.4 秒）、`test_native` 1.5 秒
- 總時間：`master` 7.8 分鐘，PR #86 5.1 分鐘（差分測試先失敗時不必再跑 `test_native`）
