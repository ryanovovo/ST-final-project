# cargo-mutants：Rust 引擎的測試強度（`1b3e63d`）

Refs #117、#49。在目前的 `master`（`1b3e63d`）重新量測，方法、範圍（`rust/src/broker.rs`）與工具版本都和[上一次](cargo-mutants-0a26035.md)相同。上一次量的 `0a26035` 還沒有第三批功能（PR #91，部位、保證金與破產），也沒有 PR #86 的差分測試。逐一結果在 [`cargo-mutants-1b3e63d.json`](cargo-mutants-1b3e63d.json)。

| 指標 | `0a26035`，當時的差分測試（歷史） | `0a26035`，PR #86 的差分測試（歷史） | **`1b3e63d`** |
|---|---:|---:|---:|
| 差分測試單獨抓到 | 3.4%（20 / 583） | 82.5%（481 / 583） | **76.3%**（511 / 670） |
| **差分測試加上 `test_native`** | 95.5%（557 / 583） | 95.5%（557 / 583） | **95.5%**（640 / 670） |
| 沒抓到 | 25 | 25 | 29 |
| 逾時 | 1 | 1 | 1 |
| 無法編譯 | 4 | 4 | 7 |
| Mutant 總數 | 587 | 587 | 677 |

分母是可以編譯的 670 個 mutant。逾時的 1 個不算抓到。

**百分比相同，但內容不同。** 95.54% 和 95.52% 只是剛好接近，兩次量的是不同的原始碼：

- 上一次列為真正缺口的 14 個 mutant（同一根 SL／TP 的邊界 5 個、保證金上限 9 個）**這次全部抓到**，都是 `test_native` 抓到的。PR #91 補的固定案例確實有效。
- 上一次沒抓到的其餘 11 個仍然沒抓到。
- 另外 18 個是第三批功能的新程式碼產生的，主要在 `trade_on_close` 的成交價與比例下單的取整。

**差分測試單獨抓到的比例從 82.5% 降到 76.3%，不是因為測試變弱。** 第三批功能多出的 mutant（槓桿、hedging、部分平倉、取消訂單等）大多由 `test_native` 的固定案例檢查；`test_differential.py` 的 6 種下單策略都使用預設的帳戶設定，而且各只成交一筆交易。差分測試抓到的數量其實從 481 個增加到 511 個，只是 mutant 總數增加得更多。CI 的 `differential` job 另外執行 #47 的驗收清單，不在這個比例裡。

## 方法

和上一次相同，由 `benchmarks/cargo_mutants.py` 用 cargo-mutants 產生 mutant，再逐一建置擴充模組並執行：

1. **差分測試**：`pytest backtesting/test/test_differential.py -q -x -k rust --hypothesis-profile=ci`
2. **`test_native`**：只在第 1 步通過時執行，`unittest -f backtesting.test.test_native`

量測前先單獨執行一次未修改的程式：差分測試 13 passed、`test_native` 47 個測試通過，兩者都沒有 skip，擴充模組由量測的目錄載入，Hypothesis 使用 `ci` profile。

**補充檢查。** 量測結束後，把沒抓到的 29 個與逾時的 1 個逐一單獨重跑，每次只建置一個 mutant。除了重複上面兩步，也執行另外三組已提交、但不在量測範圍內的測試：`test_native_random`（200 組，CI 的 `native-build` job 會跑）、#47 的驗收清單（231 列，CI 的 `differential` job 會跑），以及 `cargo test --no-default-features`。另外針對每一類 mutant 寫了一次性的探測輸入，確認差別是否真的能從 Python 觀察到。補充檢查不計入上表的分數。

## 各函式

「合計」是差分測試加上 `test_native`。

| 函式 | Mutants | 無法編譯 | 差分 | 合計 | 沒抓到 |
|---|---:|---:|---:|---:|---:|
| `Broker::order_prices` | 256 | 0 | 256 | 256 | 0 |
| `Broker::trade_exit` | 72 | 0 | 72 | 72 | 0 |
| `Broker::fill_order` | 59 | 1 | 18 | 50 | 8 |
| `Broker::process_order` | 45 | 1 | 12 | 35 | 9 |
| `Order::match_bar` | 34 | 1 | 22 | 28 | 5 |
| `Broker::submit_order` | 22 | 0 | 8 | 17 | 5 |
| `Broker::trade_source` | 18 | 0 | 18 | 18 | 0 |
| `Broker::trade_return` | 15 | 0 | 10 | 15 | 0 |
| `Broker::margin_available` | 11 | 0 | 4 | 11 | 0 |
| `Broker::position_pl` | 11 | 0 | 11 | 11 | 0 |
| `Broker::add_contingent` | 9 | 0 | 7 | 7 | 2 |
| `Broker::advance` | 9 | 1 | 2 | 7 | 1（逾時） |
| `Broker::commission` | 9 | 0 | 5 | 9 | 0 |
| `Broker::begin_step` | 8 | 1 | 3 | 7 | 0 |
| `Broker::close_trade` | 8 | 0 | 5 | 8 | 0 |
| `Broker::position_initial_value` | 7 | 0 | 0 | 7 | 0 |
| `Broker::reduce_trade` | 7 | 0 | 4 | 7 | 0 |
| `Trade::gross_pl` | 7 | 0 | 7 | 7 | 0 |
| 其餘 24 個函式 | 70 | 2 | 47 | 68 | 0 |
| **合計** | **677** | **7** | **511** | **640** | **30**（含逾時 1） |

**整體分數會高估撮合邏輯的測試強度。** `order_prices` 與 `trade_exit` 只是回傳欄位，卻佔了 677 個 mutant 中的 328 個，而且全部抓到。扣掉這兩個函式，其餘可編譯的 342 個 mutant 抓到 312 個，是 91.2%。上一次用同樣的算法是 89.8%（229 / 255）。

## 沒抓到的 mutant

| 類別 | 數量 |
|---|---:|
| 等價 | 7 |
| 一般的單位數下等價，極大的數值無法排除 | 1 |
| Python 端已先檢查，從公開介面到不了 | 5 |
| 只影響 `exit_price` 的純量型別 | 4 |
| 真正的缺口 | 12 |
| **合計** | **29** |

### 等價（7 個）

| Mutant | 原因 |
|---|---|
| `77:30`、`554:31`、`563:31`（改 `>=`）、`580:47`、`607:55` | 都是 `size > 0` 改 `>=` 或 `size < 0` 改 `<=`。訂單的 `size` 不會是 0：`submit_order` 會拒絕，平倉單至少 1 單位，SL／TP 單的 size 是未平倉交易的反號 |
| `499:18`（`Broker::add_contingent`，`0 < price` 改 `<=`） | 呼叫前已經用 `set_price` 或 `Option` 濾掉價格 0 |
| `696:41`（`Broker::fill_order`，`<` 改 `<=`） | 反向單剛好等於舊交易時，`reduce_trade` 縮到 0 也是呼叫 `close_trade`，剩餘單位同樣是 0 |

### 一般的單位數下等價（1 個）

`662:31`，比例下單取整的 `div - quotient > 0.5` 改 `>=`。`div` 是 `(budget - rem) / unit_cost`，除了捨入誤差以外是整數，所以小數部分接近 0 或 1，不會剛好是 0.5。單位數到約 2^51 時，累積的捨入誤差才可能達到 0.5，這個範圍沒有證明也沒有測試。

### Python 端已先檢查（5 個）

`205:13`、`206:13`、`207:13`、`206:27` ×2，都在 `Broker::submit_order` 開頭對 `size` 的檢查（0、非有限、超過 2^53、非整數）。`_RustBroker.new_order` 是唯一的呼叫者，會先檢查同樣的條件，Rust 的檢查只是防禦。只有直接呼叫 `_core.submit_order`，或用 `python -O` 關掉 `assert size != 0`，才會走到 Rust 的這一段。

### 只影響 `exit_price` 的型別（4 個）

`106:31`、`106:63`（限價等於開盤價）與 `112:30`、`112:60`（停損等於開盤價）。價格剛好相等時兩個分支的成交價相同，只差價格來源的標記，Python 端用它決定 `Trade.exit_price` 的純量型別：`Open` 欄的 dtype，或 Python `float`。探測輸入確認數值相同、型別不同。

上一次的說明寫「行情是 float 時兩者完全相同」，並不精確：行情是 float 時仍然是 `numpy.float64` 與 `float` 的差別，只是數值與交易紀錄相同；行情是整數時則是 `numpy.int64` 與 `float`，交易表的 `ExitPrice` 欄型別也會不同。

### 真正的缺口（12 個）

| Mutant | 沒有測到的輸入 | 探測結果 |
|---|---|---|
| `547:47`（`Broker::process_order`，判斷 SL／TP 單的 <code>&#124;&#124;</code> 改 `&&`） | `trade_on_close=True`，而且開盤跳空越過 SL | 應以開盤價成交，mutant 以 SL 價成交，數值不同。**`test_native_random` 抓得到**，所以 CI 實際上擋得住 |
| `563:31`（改 `==`、`<`）、`564:30`、`566:30`（`Broker::process_order`，`uses_close`） | `trade_on_close=True` 時，用 stop 單平掉既有的反向交易 | 行情是 float 時只有型別不同。`Close` 是整數欄而 stop 是小數時，`exit_price` 會被截成整數，例如 110.5 變成 110，損益不受影響 |
| `499:26`（`Broker::add_contingent`，`&&` 改 <code>&#124;&#124;</code>） | 下單時帶負數的 SL，或 `tp=inf` | 兩個引擎都在成交時丟 `AssertionError`，mutant 則接受訂單 |
| `658:20`、`659:21` ×2（`Broker::fill_order`，浮點數 `//` 的符號修正） | 單位成本為負的比例單，例如空單、`spread=.95`、`commission=-.1` | Python 成交 101 單位，三個 mutant 分別是 100、99、100 單位。兩個引擎都接受這種設定，但實務上不會出現 |
| `665:38`、`665:56` ×2（`Broker::fill_order`，比例單的單位上限） | 比例單換算後超過或剛好等於 2^53 單位 | 超過時應丟 `UnsupportedEngineFeatureError`，`665:38` 與 `665:56`（改 `==`）接受了訂單；剛好等於時應成交，`665:56` 的兩個 mutant 都拒絕。#47 的不支援案例只有直接指定單位數的訂單 |

**上一次把 `add_contingent` 的 `&&` 改 `||` 歸為「無法從 Python 觸發」，這個歸類是錯的。** `Trade.sl`／`tp` 的 setter 確實會先檢查範圍，但 `_RustBroker.new_order` 和 Python 引擎一樣只檢查 SL、參考價、TP 的大小順序，`buy(sl=-5)` 會通過，到成交時才由 Rust 的這個條件擋下來。

這 12 個缺口的影響程度不同。`547:47` 會讓一般行情的成交價算錯，但隨機策略測試已經抓得到；`uses_close` 的 4 個只影響 `exit_price`，而且需要整數價格的行情才會影響數值；後面三組都是極端的設定或無效的輸入。四組固定案例（`547`、`uses_close`、`499:26`、`665`）就能涵蓋其中 9 個，負的單位成本另外需要一組。這次只量測，沒有新增測試。

### 逾時（1 個）

`442:16` 把 `if !step.reprocess { break; }` 的 `!` 刪掉，沒有重跑時迴圈不會結束，和上一次的 `375:16` 相同。單獨執行、上限放寬到 90 秒時，每一組測試仍然逾時，不是機器太慢造成的。依慣例另外列出，不算抓到；算進去的話是 95.7%（641 / 670）。

### 補充檢查的結果

29 個沒抓到的 mutant 單獨重跑後，差分測試與 `test_native` 仍然全部通過，和量測結果一致。不在量測範圍內的三組測試中，只有 `test_native_random` 抓到 1 個（`547:47`）；#47 的驗收清單與 `cargo test` 沒有多抓到任何一個。

## 重現

```bash
cargo install cargo-mutants --version 27.1.0 --locked
uv sync --locked
uv run --no-sync python -m benchmarks.cargo_mutants --jobs 4 --cargo-jobs 2
```

## 環境

- Linux 5.15（WSL2）、Intel Core i5-11300H（8 執行緒）、11.5 GB 記憶體、Python 3.12.16
- rustc 1.100.0、cargo-mutants 27.1.0。連結器是 Zig 0.17.1 的 `zig cc`（這台機器沒有安裝 gcc 或 clang），只用來連結，不影響產生的 mutant
- `--jobs 4 --cargo-jobs 2`。未修改時：建置 15.9 秒、差分測試 7.9 秒、`test_native` 11.6 秒；時間上限是建置 120 秒、差分測試 39 秒、`test_native` 58 秒
- 總時間 27.3 分鐘，可用記憶體最低約 6.3 GB
