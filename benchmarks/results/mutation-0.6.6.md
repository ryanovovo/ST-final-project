# Mutation testing 基準（v0.6.6）

Refs #39。量測原生引擎要取代的程式碼，作為第二週補測試與後續差分測試的依據。

| 指標 | 補測試前（基準） | 補測試後（#54、#56） | 第 5 週的 `master`（#76） | 第 6 週的 `master`（#117） |
|---|---:|---:|---:|---:|
| **Mutation Score** | **74.66%**（501 / 671） | **77.20%**（518 / 671） | **77.35%**（519 / 671） | **90.01%**（604 / 671） |
| 已涵蓋 mutant 的殺死率 | 79.78%（501 / 628） | 82.48%（518 / 628） | 82.64%（519 / 628） | 96.18%（604 / 628） |
| 殺死 | 501 | 518 | 519 | 604 |
| 存活 | 127 | 110 | 109 | 24 |
| 沒有測試涵蓋 | 43 | 43 | 43 | 43 |
| 逾時 | — | — | — | 0 |
| Mutant 總數 | 671 | 671 | 671 | 671 |

第 5 週的量測在 `master` 的 `0a26035` 上執行，範圍多了 `_commission_rates()`，原因見[第 5 週重新量測](#第-5-週重新量測76)。第 6 週的量測在 `1b3e63d` 上執行，獨立確認 PR #97（`0c6c7d1`）記錄的 604 / 671，見[第 6 週重新量測](#第-6-週重新量測117)。前三次量測沒有另外記錄逾時數。

Mutation Score 為「殺死 / Mutant 總數」，沒有測試涵蓋的 mutant 視為存活。這 43 個 mutant 全部在 `Order.__repr__` 與 `Trade.__repr__`，仍屬於量測範圍。分母固定為全部 mutant，日後有測試開始執行 `__repr__` 時，分數只會上升，不會因為分母變大而下降。

「已涵蓋 mutant 的殺死率」為「殺死 / (殺死 + 存活)」，只看測試有執行到的 mutant，用來判斷現有測試的斷言強度。

## 範圍

- **Mutate 的程式碼：** `backtesting/backtesting.py` 中的 `_Broker`、`Order`、`Trade`、`Position`，也就是 PR #13 定案的原生引擎範圍。`Strategy`、`Backtest` 與 `lib.py` 不計入（#30 的測試改的是 `lib.py`，所以不影響分數）。
- **不會被 mutate 的程式碼：** mutmut 不會 mutate 有 decorator 的函式。`@property`、`@cached_property` 與 setter 都沒有產生 mutant，例如 `Position.size`、`Position.pl`、`Trade.pl`、`Trade.sl` 的 setter、`_Broker.equity`、`_Broker.margin_available`、`_Broker._position_*`。`Trade.sl`／`Trade.tp` setter 的實作在 `Trade.__set_contingent`，有計入。
- **測試：** 全部單元測試透過 pytest 執行，設 `SKIP_TIMING_TESTS=1`，並排除：
  - `TestDocs`：需要 `README.md` 與 `doc/`，mutmut 不會複製到 `mutants/`
  - `TestLib::test_MultiBacktest`：在 mutmut 下每個 mutant 要 2 分鐘以上，且會開一整個 process pool。它執行的 broker 程式碼都有其他較快的測試涵蓋。

## 各函式（基準）

| 函式 | Mutants | 殺死 | 存活 | 沒有測試 | Score |
|---|---:|---:|---:|---:|---:|
| `Order.__init__` | 10 | 10 | 0 | 0 | 100.0% |
| `Order.__repr__` | 31 | 0 | 0 | 31 | 0.0% |
| `Order._replace` | 6 | 6 | 0 | 0 | 100.0% |
| `Order.cancel` | 4 | 3 | 1 | 0 | 75.0% |
| `Position.__bool__` | 2 | 2 | 0 | 0 | 100.0% |
| `Position.__init__` | 1 | 1 | 0 | 0 | 100.0% |
| `Position.close` | 2 | 2 | 0 | 0 | 100.0% |
| `Trade.__init__` | 11 | 11 | 0 | 0 | 100.0% |
| `Trade.__repr__` | 12 | 0 | 0 | 12 | 0.0% |
| `Trade.__set_contingent` | 41 | 35 | 6 | 0 | 85.4% |
| `Trade._copy` | 1 | 1 | 0 | 0 | 100.0% |
| `Trade._replace` | 6 | 6 | 0 | 0 | 100.0% |
| `Trade.close` | 36 | 28 | 8 | 0 | 77.8% |
| `_Broker.__init__` | 43 | 30 | 13 | 0 | 69.8% |
| `_Broker._adjusted_price` | 8 | 8 | 0 | 0 | 100.0% |
| `_Broker._close_trade` | 24 | 24 | 0 | 0 | 100.0% |
| `_Broker._commission_func` | 4 | 4 | 0 | 0 | 100.0% |
| `_Broker._open_trade` | 20 | 20 | 0 | 0 | 100.0% |
| `_Broker._process_orders` | 271 | 211 | 60 | 0 | 77.9% |
| `_Broker._reduce_trade` | 31 | 19 | 12 | 0 | 61.3% |
| `_Broker._trades_cache_clear` | 9 | 9 | 0 | 0 | 100.0% |
| `_Broker.new_order` | 76 | 55 | 21 | 0 | 72.4% |
| `_Broker.next` | 22 | 16 | 6 | 0 | 72.7% |
| **合計** | **671** | **501** | **127** | **43** | **74.66%** |

Score 為「殺死 / Mutants」。除了兩個 `__repr__`，其他函式都沒有未涵蓋的 mutant，兩種算法結果相同。

## 存活的 mutant 分類（基準）

| 類別 | 數量 | 說明 |
|---|---:|---|
| 語意 | 59 | 改變了撮合、部位或資金的行為，但沒有測試察覺。真正的缺口。 |
| 訊息字串 | 41 | 只改了 `assert`、`warn`、`raise` 的訊息文字，或把訊息換成 `None` |
| 輸入驗證 | 18 | `cash`、`margin`、手續費、`portion`、SL／TP 價格的邊界，例如 `cash > 0` 改成 `cash >= 0` |
| 內部不變條件 | 9 | 正常使用時不會觸發的 `assert`，例如 `_reduce_trade` 開頭的方向檢查 |

### 語意缺口

依主題整理，括號內為 mutant 編號（`mutmut show` 可以看 diff）：

| 主題 | 數量 | 例子 | 後續 |
|---|---:|---|---|
| 撮合的邊界比較 | 21 | stop／limit 觸發的 `>` 與 `>=`（`_process_orders` 24、31、32、37）；同一根 K 棒 SL／TP 的悲觀判定（228–238、242–249） | 價格剛好等於 stop、limit、SL、TP 的邊界值測試；差分測試（#47）也要產生這類輸入 |
| 部分平倉 | 11 | 部分平倉後 SL／TP 單的 size 沒跟著更新（`_reduce_trade` 15–18）；平倉複本的欄位（21–24）；`Trade.close` 的單位換算（17、20）；`need_size` 的比較（`_process_orders` 176） | 有 SL／TP 的交易被部分平倉的測試 |
| 破產 | 5 | `equity <= 0` 改成 `< 0` 或 `<= 1`；破產後的 cash、equity 歸零（`_Broker.next` 9、10、19、20、21） | 破產情境的測試，E3（#46）也要涵蓋 |
| 下單檢查與佇列 | 9 | SL／TP 檢查的 `<` 與 `<=`（`new_order` 25、28 多單，39、41、42 空單）；`size > 0` 改成 `>= 0`（16）；SL 單插在佇列最前面（73、75）；`exclusive_orders`（68） | 空單與 `exclusive_orders` 由 #29 補上；多單的邊界值與 SL 單排序還沒有測試 |
| 比例下單與保證金 | 4 | `//` 改成 `/`、`* leverage` 改成 `/ leverage`（`_process_orders` 153、155）；不足一單位時的取消（162、163） | #29、#27 |
| `tag` 傳遞 | 4 | 平倉單與 SL／TP 單沒有帶上 trade 的 `tag`（`Trade.close` 27、31，`__set_contingent` 30、33） | 帶 `tag` 的部分平倉與 SL／TP 測試 |
| 迴圈控制 | 3 | `reprocess_orders = None`（`_process_orders` 15）；`continue` 改成 `break`（171、207） | 同一根有多筆訂單時的處理順序測試 |
| 其他 | 2 | `Order.cancel` 的 TP 分支（4）；`__set_contingent` 沒取消舊單（12） | #29 |

## 補測試後

把 #54（#29）、#55（#30）、#56（#27）合併後，以相同設定重新量測。多殺死 17 個 mutant，沒有原本被殺死、合併後卻存活的 mutant。

| 函式 | 存活（前 → 後） | Score（前 → 後） |
|---|---:|---:|
| `Order.cancel` | 1 → 0 | 75.0% → 100.0% |
| `Trade.__set_contingent` | 6 → 4 | 85.4% → 90.2% |
| `Trade.close` | 8 → 7 | 77.8% → 80.6% |
| `_Broker._process_orders` | 60 → 56 | 77.9% → 79.3% |
| `_Broker._reduce_trade` | 12 → 10 | 61.3% → 67.7% |
| `_Broker.new_order` | 21 → 14 | 72.4% → 81.6% |
| **合計** | **127 → 110** | **74.66% → 77.20%** |

其餘函式沒有變化。存活的 110 個 mutant 中，語意 48 個、訊息字串 36 個、輸入驗證 17 個、內部不變條件 9 個。

#56 第一版的 `test_position_close_portion` 沒有殺死 `Trade.close` 的 mutant 20（`* portion` 改成 `/ portion`）。平倉單在撮合時會被限制在交易的 size 以內，這個 mutant 會一次平掉整筆交易，而原本的斷言是依實際的平倉筆數推算期望值，剛好也成立。改成要求完整的 `5, 2, 2, 1` 拆分後才殺死它。mutant 17（`max(1, …)` 改成 `max(2, …)`）在這份資料上是等價的：剩餘 2 單位時兩者才會不同，而 10 單位的拆分不會出現剩餘 2 單位。

## 與 #27、#29、#30 對照

逐一把新殺死的 17 個 mutant 套用到 7 個新增或修改的測試，結果如下（`mutmut show` 可以看 diff）：

| Issue（PR） | 測試 | 殺死的 mutant |
|---|---|---|
| #29（#54） | `test_short_order_requires_tp_below_price_below_sl` | `new_order` 39、41、42（空單檢查的邊界與 `limit or stop`）；44、46、47（空單的錯誤訊息，測試用 regex 比對） |
| #29（#54） | `test_exclusive_orders_cancel_pending_orders_but_keep_contingent_ones` | `new_order` 68（取消 contingent 單而不是一般訂單）；`Order.cancel` 4 |
| #29（#54） | `test_relative_size_order_canceled_when_not_enough_for_one_unit` | `_process_orders` 158、160（警告訊息）、162（沒有移除訂單） |
| #29（#54） | `test_setting_trade_sl_tp_to_none_cancels_contingent_orders` | `__set_contingent` 7（`price is None` 的判斷）、12（沒有取消舊單）；`Order.cancel` 4 |
| #27（#56） | `test_broker_params` | `_process_orders` 155（`* leverage` 改成 `/ leverage`） |
| #27（#56） | `test_position_close_portion` | `Trade.close` 20；`_reduce_trade` 21、24（平倉複本的 size） |
| #30（#55） | — | 改的是 `lib.py`，不在量測範圍內 |

#29 合計 13 個，#27 合計 4 個。

**#29 列出的分支**都有對應的 mutant 被殺死。唯一仍存活的相關 mutant 是 `_process_orders` 163：不足一單位而取消訂單後，`continue` 改成 `break`。測試裡同一根只有一筆訂單，兩者結果相同；要殺死它需要同一根有多筆訂單，其中一筆因保證金不足被取消。

**#27 的三個測試**補上斷言後殺死 4 個 mutant。這三個測試執行到的程式碼中，仍有幾類 mutant 存活，原因是情境沒有涵蓋，不是斷言不夠：

- `_reduce_trade` 15–18、22、23：部分平倉時 SL／TP 單的處理。`test_position_close_portion` 的交易沒有設 SL／TP。
- `Trade.close` 17：如上所述，在這份資料上是等價的。
- `_process_orders` 153（`//` 改成 `/`）：`int()` 會再取整數，只有在換算結果剛好落在整數附近時才會不同。

mutmut 的結果無法直接找出「沒有斷言」的測試。存活的 mutant 大多是現有測試沒有涵蓋的情境，例如價格剛好等於 stop 或 SL，因此除了 #27 的三個測試，沒有發現其他需要補斷言的測試。後續要補的情境列在上面的「語意缺口」。

## 環境

- 基準量測使用 commit `107121a`。PR rebase 後，量測範圍內的 `_Broker`、`Order`、`Trade`、`Position` 四個類別與該 commit 相同。補測試後的量測是本機把 #54、#55、#56 合併後的結果。
- Linux 6.18（WSL2），Intel Core i5-13600K（20 執行緒），24 GB 記憶體
- Python 3.12.14、mutmut 3.8.1、pytest 9.2.0、pandas 3.0.6、numpy 2.5.4、bokeh 3.10.2
- `--max-children 4`，基準耗時 14 分 29 秒，每個 worker 約 450 MB

## 重現方式

```bash
uv sync
rm -rf mutants
TQDM_DISABLE=1 BOKEH_BROWSER=none SKIP_TIMING_TESTS=1 uv run mutmut run --max-children 4 \
    'backtesting.backtesting.xǁ_Brokerǁ*' 'backtesting.backtesting.xǁOrderǁ*' \
    'backtesting.backtesting.xǁTradeǁ*' 'backtesting.backtesting.xǁPositionǁ*' \
    'backtesting.backtesting.x__commission_rates*'
uv run mutmut export-cicd-stats          # 殺死、存活、沒有測試的總數，寫入 mutants/mutmut-cicd-stats.json
uv run mutmut results                    # 列出存活的 mutant
uv run mutmut show <mutant 名稱>          # 看單一 mutant 的 diff
```

- **`--max-children` 不要一開始就設很大。** 每個 worker 都是載入了 pandas、bokeh 與整個測試套件的 pytest 程序。曾經用 16 個 worker（當時還包含 `test_MultiBacktest`）耗盡 15 GB 記憶體，WSL 必須重開。
- 結果快取在 `mutants/`（已列入 `.gitignore`）。測試或設定改變後要先刪除 `mutants/` 再量。
- `x__commission_rates*` 從第 5 週起加入，`v0.6.6` 沒有這個函式，在該版本上不會選到任何 mutant。
- 各函式的數字由 `mutants/backtesting/backtesting.py.meta` 的 `exit_code_by_key` 統計：`1` 為殺死，`0` 為存活，`33` 為沒有測試涵蓋，`null` 為範圍外沒有執行。

## 能否放進 CI

目前不放進 required check：

- 本機 4 個 worker 約 15 分鐘。GitHub 的標準 Linux runner 是 4 vCPU、16 GB，推估時間相近或更長，對每個 PR 來說太慢。
- 建議另開非 required 的 workflow，用 `workflow_dispatch` 與每週排程執行，並把 `mutants/` 的結果上傳成 artifact，追蹤分數變化。
- mutmut 會快取結果，設定也有依 git 變更只重跑受影響函式的選項（`use_git_change_detection`）。對改動 `backtesting/backtesting.py` 的 PR 做增量執行可能可行，但效果還沒有驗證。

這個 workflow 可以和 #48（差分測試進 CI）一起規劃。

## 第 5 週重新量測（#76）

在 `master` 的 `0a26035`（已合併 PR #62、#64、#69、#74、#79、#82、#83 等）重新量測，設定與上面相同。

### 範圍與測試選擇的變動

- **`_commission_rates()` 加入範圍。** PR #64 把手續費的檢查從 `_Broker.__init__` 抽成模組層級的 `_commission_rates()`，供 Python 與 Rust 引擎共用。它不屬於四個類別，原本的 glob 選不到，`_Broker.__init__` 從 43 個 mutant 變成 30 個，B18 的邊界（`-.1 <= relative < .1`）也會掉出量測範圍。所以加上 `'backtesting.backtesting.x__commission_rates*'`（15 個 mutant）。
- **`Trade.__init__` 少 2 個 mutant。** PR #64 把 `self._commissions = 0` 移成類別屬性，原本對這一行產生的 2 個 mutant 不再存在。
- 以上兩項加起來剛好抵銷：`_Broker.__init__` 減 13、`Trade.__init__` 減 2、`_commission_rates()` 加 15，**總數仍是 671**，三次量測的分母相同。
- **排除 `TestOptimize::test_method_skopt_is_deprecated_alias_of_sambo`。** PR #79 新增的這個測試斷言 deprecation warning 指向呼叫它的測試檔。mutmut 的 trampoline 多了一層 stack frame，warning 會指向 mutmut 內部，所以這個測試在 mutmut 下必定失敗，mutmut 在收集統計時就會中止。它測的是 `Backtest.optimize`，不在量測範圍內。設定寫在 `pyproject.toml` 的 `[tool.mutmut]`。

### 結果

| 函式 | Mutants | 殺死 | 存活 | 沒有測試 | Score |
|---|---:|---:|---:|---:|---:|
| `Order.__init__` | 10 | 10 | 0 | 0 | 100.0% |
| `Order.__repr__` | 31 | 0 | 0 | 31 | 0.0% |
| `Order._replace` | 6 | 6 | 0 | 0 | 100.0% |
| `Order.cancel` | 4 | 4 | 0 | 0 | 100.0% |
| `Position.__bool__` | 2 | 2 | 0 | 0 | 100.0% |
| `Position.__init__` | 1 | 1 | 0 | 0 | 100.0% |
| `Position.close` | 2 | 2 | 0 | 0 | 100.0% |
| `Trade.__init__` | 9 | 9 | 0 | 0 | 100.0% |
| `Trade.__repr__` | 12 | 0 | 0 | 12 | 0.0% |
| `Trade.__set_contingent` | 41 | 37 | 4 | 0 | 90.2% |
| `Trade._copy` | 1 | 1 | 0 | 0 | 100.0% |
| `Trade._replace` | 6 | 6 | 0 | 0 | 100.0% |
| `Trade.close` | 36 | 29 | 7 | 0 | 80.6% |
| `_Broker.__init__` | 30 | 26 | 4 | 0 | 86.7% |
| `_Broker._adjusted_price` | 8 | 8 | 0 | 0 | 100.0% |
| `_Broker._close_trade` | 24 | 24 | 0 | 0 | 100.0% |
| `_Broker._commission_func` | 4 | 4 | 0 | 0 | 100.0% |
| `_Broker._open_trade` | 20 | 20 | 0 | 0 | 100.0% |
| `_Broker._process_orders` | 271 | 216 | 55 | 0 | 79.7% |
| `_Broker._reduce_trade` | 31 | 21 | 10 | 0 | 67.7% |
| `_Broker._trades_cache_clear` | 9 | 9 | 0 | 0 | 100.0% |
| `_Broker.new_order` | 76 | 62 | 14 | 0 | 81.6% |
| `_Broker.next` | 22 | 16 | 6 | 0 | 72.7% |
| `_commission_rates` | 15 | 6 | 9 | 0 | 40.0% |
| **合計** | **671** | **519** | **109** | **43** | **77.35%** |

和「補測試後」相比，存活只少 1 個：`_process_orders` 的 mutant 32 被殺死。這個 mutant 把空單 limit 觸發的 `high >= order.limit` 改成 `high > order.limit`。其餘函式的存活數都相同（`_Broker.__init__` 與 `_commission_rates()` 合計 13 個，和原本 `_Broker.__init__` 的 13 個相同）。

殺死它的是 PR #62 的 `TestIssue23Oracle.test_set_tp_after_trade_closes_waits_until_later_matching_bar`。這個測試替已平倉的多單交易設 TP，佇列裡因此留下一張 limit 為 110 的賣單；第 12 根的 High 剛好等於 110，原版在那一根判定 limit 觸發，接著丟出 `AssertionError`。mutant 在 High 等於 limit 時不會觸發，例外不會發生。套用 mutant 32 後執行量測用的測試，只有這個測試失敗（1 failed、104 passed）；再把它排除，全部通過。

`_process_orders` 的原始碼在三次量測之間沒有變動（v0.6.6、`107121a`、`0a26035` 逐字相同），271 個 mutant 的編號可以直接對照。逐一比對基準與這次的結果：mutant 集合沒有變動的 21 個函式中，結果不同的有 18 個，全部是存活變成殺死。其中 17 個是[與 #27、#29、#30 對照](#與-272930-對照)列出的 mutant，第 18 個就是 mutant 32。「補測試後」那次量測的逐一結果沒有保留，所以這裡用基準的結果加上那 17 個的清單來對照。

**第 3、4 週新增的測試只多殺死 1 個引擎範圍內的 mutant，而且不是針對撮合邊界寫的測試。** PR #62（`TestIssue23Oracle`）記錄的是例外與 warning 的行為，其中一個案例剛好用到 High 等於 limit 的 K 棒，才殺死 mutant 32；同一個邊界的多單版本（mutant 31，`low <= order.limit` 改成 `<`）仍然存活。PR #79、#83 測的是 `optimize` 與 `lib.py`，PR #69、#82 的已知 bug 重現測試（`TestKnownBugs`）不在 mutmut 的測試選擇內。撮合與帳務的單元測試從第 2 週後就沒有增加，#77 要補的正是這一塊。

### 存活的 mutant 分類

| 類別 | 數量 | 說明 |
|---|---:|---|
| 語意 | 47 | 改變撮合、部位或資金的行為 |
| 訊息字串 | 41 | 只改 `assert`、`warn`、`raise` 的訊息文字，或把 `category=UserWarning` 改成 `None`／省略（預設就是 `UserWarning`，等價） |
| 輸入驗證 | 12 | `cash`、`margin`、`commission`、`portion`、`trade.sl`／`trade.tp` 價格的邊界 |
| 內部不變條件 | 9 | 正常使用時不會觸發的 `assert`，例如 `_reduce_trade` 開頭的方向檢查 |

這次的分類以 `mutmut show` 逐一判斷。`new_order` 25、28（多單 SL／TP 檢查的 `<` 改 `<=`）沿用基準的歸類，算在語意。和「補測試後」的 48／36／17／9 相比，差異來自 `_commission_rates()` 的 9 個存活重新歸類（5 個訊息、4 個輸入驗證），以及上面提到被殺死的 1 個語意 mutant（`_process_orders` 32）。

### 對照 #77 要補的測試

存活的語意與輸入驗證 mutant，依 `doc/test-strategy.md` 第 3、4 節的編號，預期由 #77 的測試殺死：

| 項目 | 存活的 mutant |
|---|---|
| B1 多單 stop 觸發 | `_process_orders` 24 |
| B2 limit 觸發 | `_process_orders` 31 |
| B3 limit 等於 stop | `_process_orders` 37 |
| B4 下單帶 SL／TP | `new_order` 73、75 |
| B5 進場那根的 SL／TP | `_process_orders` 228、230–238、242、244–249 |
| B6 多單 SL／TP 等於參考價 | `new_order` 25、28 |
| B8 比例下單的取整 | `_process_orders` 153 |
| B10 破產 | `_Broker.next` 9、10、19、20、21 |
| B11 剩餘 2 單位 | `Trade.close` 17 |
| B12 `portion` 的範圍 | `Trade.close` 3、5 |
| B13 `cash`、`margin` | `_Broker.__init__` 1、2、4、6 |
| B18 `commission` | `_commission_rates` 10–13 |
| B19 `trade.sl`／`trade.tp` 的價格 | `Trade.__set_contingent` 9、10 |
| R12 部分平倉帶 SL／TP | `_reduce_trade` 15–18、22、23 |
| R15 `tag` 的傳遞 | `Trade.close` 27、31；`Trade.__set_contingent` 30、33 |
| 同一根多筆訂單 | `_process_orders` 15、163、171、207 |
| 其他 | `new_order` 16（`size > 0` 改 `>= 0`，`size` 不會是 0）；`_process_orders` 176（反向單剛好等於舊交易大小） |

### 環境

- Linux 6.18（WSL2），Intel Core i5-13600K（20 執行緒），24 GB 記憶體
- Python 3.12.14、mutmut 3.8.1、pytest 9.2.0、pandas 3.0.6、numpy 2.5.4、bokeh 3.10.2
- `--max-children 4`，四個類別耗時 13 分 48 秒，最大 RSS 約 730 MB；`_commission_rates()` 另外補跑，使用相同的 `mutants/` 快取

## 第 6 週重新量測（#117）

PR #97（#77）補上等價類別與邊界值的測試後，合併提交 `0c6c7d1` 的訊息記錄分數為 90.01%（604 / 671），但沒有提交結果，也沒有人獨立重跑。這次在 `master` 的 `1b3e63d` 重新量測，範圍、測試選擇與指令都和[第 5 週](#第-5-週重新量測76)相同。`uv.lock` 在兩個 commit 之間沒有變動，執行的機器屬於另一位組員（@fakraze）。

### 結果

**獨立確認 90.01%（604 / 671）。** 殺死、存活、沒有測試涵蓋的數量都和 PR #97 相同，存活的 24 個 mutant 的編號也和 PR #97 說明列出的完全一致。沒有逾時、segfault 或 suspicious 的 mutant，所以 604 個都是測試失敗而被殺死，沒有把逾時算進去。

`0c6c7d1` 之後 `_test.py` 沒有變動，`backtesting.py` 只改了 `_RustOrder.size`，不在量測範圍內，因此兩個 commit 的分數可以直接比較。

| 函式 | Mutants | 殺死 | 存活 | 沒有測試 | Score |
|---|---:|---:|---:|---:|---:|
| `Order.__init__` | 10 | 10 | 0 | 0 | 100.0% |
| `Order.__repr__` | 31 | 0 | 0 | 31 | 0.0% |
| `Order._replace` | 6 | 6 | 0 | 0 | 100.0% |
| `Order.cancel` | 4 | 4 | 0 | 0 | 100.0% |
| `Position.__bool__` | 2 | 2 | 0 | 0 | 100.0% |
| `Position.__init__` | 1 | 1 | 0 | 0 | 100.0% |
| `Position.close` | 2 | 2 | 0 | 0 | 100.0% |
| `Trade.__init__` | 9 | 9 | 0 | 0 | 100.0% |
| `Trade.__repr__` | 12 | 0 | 0 | 12 | 0.0% |
| `Trade.__set_contingent` | 41 | 41 | 0 | 0 | 100.0% |
| `Trade._copy` | 1 | 1 | 0 | 0 | 100.0% |
| `Trade._replace` | 6 | 6 | 0 | 0 | 100.0% |
| `Trade.close` | 36 | 36 | 0 | 0 | 100.0% |
| `_Broker.__init__` | 30 | 30 | 0 | 0 | 100.0% |
| `_Broker._adjusted_price` | 8 | 8 | 0 | 0 | 100.0% |
| `_Broker._close_trade` | 24 | 24 | 0 | 0 | 100.0% |
| `_Broker._commission_func` | 4 | 4 | 0 | 0 | 100.0% |
| `_Broker._open_trade` | 20 | 20 | 0 | 0 | 100.0% |
| `_Broker._process_orders` | 271 | 256 | 15 | 0 | 94.5% |
| `_Broker._reduce_trade` | 31 | 27 | 4 | 0 | 87.1% |
| `_Broker._trades_cache_clear` | 9 | 9 | 0 | 0 | 100.0% |
| `_Broker.new_order` | 76 | 75 | 1 | 0 | 98.7% |
| `_Broker.next` | 22 | 18 | 4 | 0 | 81.8% |
| `_commission_rates` | 15 | 15 | 0 | 0 | 100.0% |
| **合計** | **671** | **604** | **24** | **43** | **90.01%** |

### 存活的 24 個 mutant

以 `mutmut show` 逐一對照原始碼，分類和 PR #97 相同（15 個等價、9 個內部不變條件），沒有找到語意或輸入驗證的缺口。

| 類別 | 數量 | Mutant | 理由 |
|---|---:|---|---|
| 等價：warning 類別 | 6 | `_process_orders` 159、161、203、205、251、253 | `category=UserWarning` 改成 `None` 或省略，`warnings.warn` 的預設就是 `UserWarning` |
| 等價：觸發不到的差別 | 6 | `_process_orders` 15、171、176、244、248；`new_order` 16 | 15：`None` 和 `False` 都是 falsy。171：不允許 hedging 時所有未平倉交易同方向，第一筆同向就代表全部同向，`continue` 和 `break` 相同。176：反向單剛好等於舊交易時，`_reduce_trade` 縮到 0 也是呼叫 `_close_trade`。244、248：沒有設 SL／TP 時，`-inf` 和 `+inf` 都不在 `[low, high]` 內。16：`size` 不會是 0 |
| 等價：破產後的內部狀態 | 3 | `_Broker.next` 19、20、21 | `_cash` 改成 `None` 或 `1`、`_equity[i:]` 改成 `None`。迴圈已經中止，`Backtest.run()` 用 `bfill().fillna(_cash)` 補 equity，單獨改其中一個時統計結果不變。只有在回測結束後直接讀 `_strategy._broker` 或 `_strategy.equity` 才看得出 19、20 的差別 |
| 內部不變條件 | 9 | `_process_orders` 113、172–174；`_reduce_trade` 1–3、9；`_Broker.next` 12 | 改的都是 `assert` 的條件。反向交易與訂單的 size 乘積一定小於 0，改成除法、`<= 0` 或 `< 1` 的真假相同；113 比較的兩個 size 方向相反，不會相等；`equity <= 0` 時 `margin_available` 是 `max(0, …)`，一定是 0 |

沒有測試涵蓋的 43 個仍然全部在 `Order.__repr__`（31）與 `Trade.__repr__`（12）。

### 環境

- Linux 5.15（WSL2），Intel Core i5-11300H（8 執行緒），11.5 GB 記憶體
- Python 3.12.16、mutmut 3.8.1、pytest 9.2.0、pandas 3.0.6、numpy 2.5.4、bokeh 3.10.2。除了 Python 的修訂版本，都和前幾次相同
- `--max-children 4`，五個範圍一次跑完，耗時 11 分 36 秒，單一程序最大 RSS 約 740 MB
- 量測前先用相同的測試選擇執行一次未修改的程式：134 passed、2 skipped（`SKIP_TIMING_TESTS`）、37 deselected
