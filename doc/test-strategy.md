# Test Strategy Document（定稿候選）

> **狀態：定稿候選，2026-12-17 更新，待全組 review。** 四個必要部分的內容已完成，#47 的驗收結果已寫入 5.3 節。還沒完成的項目列在[第 6 節](#6-待補項目)，由 #43 追蹤。
> 第 2 節的風險等級還沒有經過全組確認。
> 2026-12-17 的更新依據 `master` 的 `5bbbb72`。
> 2026-12-18 依 #117 更新 5.2 與 5.3 節的 mutation 數字，量測的版本是 `master` 的 `1b3e63d`。舊版本的數字保留作為歷史對照，並註明版本。

> **2026-12-08 原生引擎補充：** 原生引擎的範圍、來源提交、已驗證證據與限制詳見[原生引擎報告材料](native-engine-evidence.md)。本補充保留上述歷史日期口徑，不更新本文件的歷史覆蓋率或 mutation score。

本文件是期末報告的 Test Strategy Document 章節，說明本專題如何決定「測什麼、怎麼測、測到什麼程度」。四個必要部分分別在第 2 到 5 節。

撮合與帳務的完整行為記錄在 [`doc/architecture.md`](architecture.md)。本文件的表格只摘錄分類所需的行為，兩者不一致時以 `architecture.md` 與程式碼為準。

## 1. 測試對象與目標

### 1.1 測試對象

本專題把 backtesting.py v0.6.6 的回測核心改用 Rust 實作。移到 Rust 的是 `_Broker` 的訂單撮合、部位管理，以及現金、保證金、手續費、損益的計算。`Order`、`Trade`、`Position` 保留為 Python 物件，改成向原生核心查詢狀態。策略介面、逐根迴圈、資料處理與績效統計都留在 Python（`architecture.md` 第 6 節）。

Mutation testing 與差分測試的範圍是 `backtesting/backtesting.py` 中的 `_Broker`、`Order`、`Trade`、`Position` 四個類別，加上 PR #64 從 `_Broker.__init__` 抽出的 `_commission_rates()`，以下稱為「引擎範圍」。

### 1.2 測試目標

**主要目標是證明重構沒有改變行為**，加速是其次。因此測試要回答兩個問題：

1. 現有的 Python 測試夠不夠強，能不能當作重構的安全網？
2. Rust 引擎和 Python 引擎在承諾支援的範圍內，可觀察的行為是否一致？

### 1.3 Test oracle

Oracle 是 `master` 上的 Python 引擎**實際的行為**，不是文件描述的行為，也不是我們認為正確的行為。引擎範圍的撮合與帳務邏輯與 tag `0.6.6` 相同。差異只有型別註記、把手續費檢查抽成 `_commission_rates()`（PR #64），以及為了讓 Rust 的代理物件覆寫而改讀公開屬性，都不改變行為。所以在撮合與帳務上，oracle 就是 v0.6.6。這個選擇有兩個後果：

- 原版看起來像缺陷的行為（`architecture.md` 第 5 節的十項），原生引擎預設要重現，不能順手修好。
- 程式碼審查找到的 13 個原版 bug 都在引擎範圍之外。兩個引擎共用這些 Python 程式，所以修正它們不會讓兩個引擎不一致。#15、#21、#22 已修正（PR #83、#57、#71），其餘 10 個只補 `expectedFailure` 的重現測試、不修正（#52；PR #69、#82）。修正送上游的進度在期末報告說明（#51；#15 由 #87 追蹤）。只有改到引擎範圍或例外行為（#23）時，才需要記錄 oracle 改用的版本。

### 1.4 測試層級

| 層級 | 對象 | 手段 | 回答的問題 |
|---|---|---|---|
| 單元與回歸測試 | Python 引擎 | `unittest`（`backtesting/test/_test.py`） | 既有行為有沒有被改壞 |
| 測試品質評估 | 上述測試本身 | 覆蓋率、mutation testing | 測試夠不夠強 |
| 原生引擎的對照測試 | Rust 引擎 | `backtesting/test/test_native.py`（固定案例）與 `test_native_random.py`（可逐案重放的隨機策略，PR #103），CI 的 `native-build`；`coverage` 也執行 `test_native.py` | 每一批實作的固定案例是否與 Python 引擎相同 |
| 差分測試 | Rust 引擎對 Python 引擎 | 固定的設定矩陣與 Hypothesis 產生的輸入，逐項比對輸出（`test_differential.py` 與 #47 的 `test_issue47_acceptance.py`，CI 的 `differential`） | 兩個引擎在承諾範圍內是否一致 |
| Fuzzing | Rust 引擎 | cargo-fuzz（CI 的 `fuzz-smoke`） | 原生層會不會 panic 或違反不變量 |

### 1.5 名詞

完整的名詞表在 `architecture.md` 第 1 節，這裡只列本文件用到的。

| 名詞 | 意義 |
|---|---|
| contingent 單 | 依附在一筆交易上的停損（SL）或停利（TP）單 |
| hedging | 允許多空部位同時存在的模式；預設關閉 |
| FIFO | 非 hedging 模式下，新單先由舊到新平掉反向的交易 |
| 悲觀假設 | 同一根 K 棒內無法得知價格的先後順序時，採用對策略較不利的結果 |
| 同根重跑 | 新開的交易帶 SL／TP 時，在同一根 K 棒再處理一次訂單佇列，讓 SL／TP 有機會當根成交。重跑的是整個佇列，第一輪被擱置的其他訂單也會再處理一次 |
| 第一輪擱置 | 訂單在當根的第一輪處理中沒有成交、留在佇列。當根若沒有重跑，要到下一根才會再處理；有重跑則可能在同一根成交 |
| warmup | 指標還沒有值的前幾根 K 棒，策略從這之後才開始執行 |
| mutant | Mutation testing 產生的、被改動一處的程式版本；測試失敗稱為「殺死」，全部通過稱為「存活」 |

## 2. Risk assessment

### 2.1 評估方式

每項風險用「可能性」與「影響」各分三級。

| | 定義 |
|---|---|
| **可能性：高** | 已經實際發生；或原版的寫法不直覺，照文件或常理去做就會出錯 |
| **可能性：中** | 需要特定的條件組合才會發生，容易漏掉其中一種 |
| **可能性：低** | 只在少見的設定或環境下發生 |
| **影響：高** | 結果或結論錯誤，而且不會報錯 |
| **影響：中** | 會報錯或被既有檢查發現；或只造成最後幾位數的數值差異 |
| **影響：低** | 只影響訊息、效能或開發流程 |

優先度：兩者皆高為「高」；一高一中為「中」；其餘為「低」。

優先度決定補測試與審查的先後，不決定要不要驗收。引擎範圍的風險（R1–R23）不論優先度，都屬於 #47 差分驗收的範圍（結果見 5.3 節）；優先度低的項目也不能因為優先度低而列為已知差異。

### 2.2 重構風險：原生引擎與 oracle 不一致

這是本專題最主要的風險來源。「來源」欄的章節編號指 `architecture.md`，其餘為 issue、PR 或量測結果。B 開頭的編號是第 4 節的邊界。

| # | 風險 | 來源 | 可能性 | 影響 | 優先度 | 對應的測試手段 |
|---|---|---|---|---|---|---|
| R1 | 訂單佇列順序錯誤：SL 與平倉單應插在最前，其餘在尾端 | 3.1 | 高 | 高 | 高 | 差分測試（#45）；B4 |
| R2 | 同一根同時觸發 stop 與 limit 的悲觀假設，或 SL 與 TP 的先後不一致。悲觀判定只是第一輪擱置：同根若有重跑，被擱置的 stop-limit 會在同根以一般限價單成交（R3） | 3.2、3.1 | 高 | 高 | 高 | 差分測試產生同根觸發多個價位的行情（#45）；同根有、無其他訂單觸發重跑的成對固定案例：`test_native.py` 的 `test_gap_stop_limit_waits_on_first_pass`、`test_same_bar_rerun_fills_the_cleared_stop_limit`（PR #74）；B3、B4 |
| R3 | 同根重跑的條件或範圍不一致。重跑的是整個佇列，不只是觸發重跑的那筆單的 SL／TP：同根另一筆帶 SL／TP 的市價單觸發重跑時，第一輪被擱置的 stop-limit 與已發出 `UserWarning` 的 SL／TP 都會在同根成交 | 3.4；第 5 節第 3 項 | 高 | 高 | 高 | 差分測試（#45）；同根有、無其他訂單觸發重跑的成對固定案例：`test_warned_limit_stop_loss_waits_without_a_rerun`、`test_warned_limit_stop_loss_can_fill_on_the_same_bar_rerun`（PR #74）；B3、B5 |
| R4 | 比例下單換算的單位數差 1：換算在成交時進行，且受手續費與取整影響 | 4.3；第 5 節第 4、7 項 | 高 | 高 | 高 | 差分測試（#46）；B7、B8 |
| R5 | FIFO 平倉與保證金檢查的先後順序不一致 | 4.1、4.3；第 5 節第 6 項 | 高 | 高 | 高 | 差分測試（#46） |
| R6 | 破產處理不一致：原版在走訪時修改容器，只平掉一半的交易 | 4.4；第 5 節第 2 項 | 高 | 高 | 高 | 差分測試（#46）；B10 |
| R7 | `exclusive_orders` 取消訂單時漏掉一部分 | 第 5 節第 1 項 | 高 | 高 | 高 | 差分測試（#46）。PR #54 的測試只涵蓋正常取消，沒有涵蓋漏取消的情況 |
| R8 | 成交價落在當根價格範圍之外：跳空時的 stop-limit，以及 `trade_on_close` 下的 stop-market | 3.3；第 5 節第 10 項 | 高 | 高 | 高 | 差分測試（#45、#46）；B16、B17。既有的 `test_stop_limit_order_price_is_stop_price` 只涵蓋成交價在當根範圍內的情況 |
| R9 | `trade_on_close` 的成交價與紀錄的 bar 不一致 | 3.3；第 5 節第 8 項 | 中 | 高 | 中 | 既有測試 `test_trade_on_close_closes_trades_on_close`；PR #56 的 `test_broker_params`；差分測試（#46） |
| R10 | 收尾（`finalize_trades`）的成交價與最後一根下的單處理不一致 | 2；第 5 節第 8、9 項 | 中 | 高 | 中 | `test_market_orders_match_python`（PR #64）有最後一根下單的固定對照案例；#47 的 `44.market.*` 在兩種 `finalize_trades` 下都於最後一根下單，結果一致；B15 |
| R11 | 手續費的計算時機或統計方式不一致：開倉與平倉各收一次，部分平倉會重複統計 | 4.2；第 5 節第 5 項 | 中 | 高 | 中 | 差分測試比對現金與 `Commissions [$]`（#44、#46） |
| R12 | 部分平倉時，SL／TP 單的數量沒有跟著縮小 | 4.1；`mutation-0.6.6.md` | 中 | 高 | 中 | Python 引擎：`test_partial_close_shrinks_sl_tp_orders`（#77），殺死 `_reduce_trade` 的 mutant 15–18、22、23；差分測試（#46） |
| R13 | 只有一個方向寫錯：多方有測試，對應的空方分支沒有 | `coverage-gaps-0.6.6.md` | 中 | 高 | 中 | PR #54、#55 的空方測試；差分測試產生多空兩個方向 |
| R14 | 價格參數為 `0` 時，撮合把該條件當成「未設定」，但待處理單仍讀得到原值：`buy(limit=0)`、`stop=0`、`sl=0` 都成交為一般市價單；`buy(stop=0, limit=99)` 排隊時 `order.stop == 0`，並照限價單的規則撮合。`trade.sl = 0` 則會丟 `AssertionError`。原生層用可空型別表示時容易不一致 | `backtesting.py` 的 `new_order`、`_process_orders` | 中 | 高 | 中 | `test_zero_order_prices_keep_python_scalar_types`（PR #90）比對兩個引擎的待處理單讀到的 `0`，包含型別與正負號；`test_cancel_and_replace_contingent_orders`（PR #74）用 `stop=0, sl=0` 下單並比對成交結果。`test_native_random.py` 的產生器不刻意產生零價，這個類別靠固定案例涵蓋 |
| R15 | `tag` 沒有傳到平倉單與 SL／TP 單 | `mutation-0.6.6.md` | 中 | 高 | 中 | 這些 mutant 不會改變交易紀錄的 `Tag`，要比對待處理訂單的 `tag` 才看得出來（R31）。Python 引擎由 #77 的 `test_contingent_and_close_orders_carry_the_trade_tag` 比對 SL、TP 與平倉單的 `tag`，殺死原本存活的 4 個 mutant。Rust 的固定對照案例：平倉單的 `tag` 在 `test_market_orders_match_python`（PR #64），TP 單的 `tag` 在 `test_cancel_and_replace_contingent_orders`（PR #74）。#47 的 `ObservedProgram` 逐根比對待處理單與未平倉交易的 `tag`，結果一致 |
| R16 | 原生引擎對不支援的設定沒有拒絕，而是靜默產生不同結果 | 7.5 | 中 | 高 | 中 | 既有測試 `test_unsupported_settings_fail_before_strategy_init`；#47 驗收的 6 個 `unsupported.*` 案例都實際丟出專用例外；#23 決定以專用的 `backtesting.UnsupportedEngineFeatureError` 拒絕（`architecture.md` 6.6） |
| R17 | 浮點數的微小差異被放大成離散差異：比例下單取整後差 1 單位、回撤期間長度改變 | #24；PR #65 的 review | 中 | 高 | 中 | 規格已明訂（`differential-testing.md` 2.2，PR #65、#100）：回撤期間這類時間與日期型的衍生指標精確比較，不套用浮點容忍；交易數量、成交 bar 等離散欄位一律精確比較，不能因為上游的浮點數在容忍範圍內就放過；B8 |
| R18 | 浮點數運算順序不同，造成最後幾位數的差異 | #24 | 高 | 中 | 中 | 依欄位設定的誤差容忍（`differential-testing.md` 第 2 節；PR #65 提出，PR #100 定案） |
| R19 | 保證金不足時的通知方式不一致：原版取消訂單並發出 `UserWarning`，不丟例外。原生引擎改丟例外會報錯，漏發 warning 則只影響訊息。訂單該不該取消、取消後的交易紀錄是否相同，屬於 R4、R5 | 4.3 | 中 | 中 | 低 | 既有測試（`test_gh_521`、`test_absolute_size_order_warns_on_insufficient_margin`）；PR #54 補上比例單的情況；差分測試比對 warning 的類別與次數 |
| R20 | Warning 被設定成錯誤時的行為不一致：warning 會在撮合途中變成例外並中止回測，原生層要原樣傳回 | 6.4、7.2 | 中 | 中 | 低 | 差分測試在一般與「warning 視為錯誤」兩種設定下比對：規格在 `differential-testing.md` 2.1，框架由 PR #101 的 `warnings_as_errors` 實作（#88）。`test_rust_warning_bar_matches_python`（PR #108）在兩種設定下比對保證金不足與迴圈結束後的 warning。SL／TP 的 warning 的固定對照案例是 `test_warning_handler_observes_current_queue_and_can_cancel`（PR #74） |
| R21 | 失效參照與無效輸入的例外行為不一致，例如對已平倉的交易設 SL | 6.6 | 中 | 中 | 低 | 例外相容性基準（#23）：PR #62 合併的 `TestIssue23Oracle` 有 8 個 Python 固定案例。PR #86 在 `test_native.py` 加入原始輸入的重播（`test_issue23_*`），#47 的 `23.*` 再比對例外的類型、階段與 bar：7 項兩個引擎一致，`python -O` 的非整數單位是已知差異（R28）。逐項對照在 [`issue-47-differential-validation.md`](issue-47-differential-validation.md) |
| R22 | 包裝物件的身分與狀態不一致：策略跨 K 棒保留的 `Order`、`Trade` 參考，在原生引擎下不是同一個物件，或讀到過期的狀態 | 6.3 | 中 | 高 | 中 | `test_market_orders_match_python`（PR #64）有跨 K 棒 `Trade` 身分的固定對照案例，已列入 #47 的驗收；`test_contingent_order_size_types_follow_resizing_but_not_replacement` 保留 SL／TP 單的參考並跨 K 棒重複讀取。`ObservedProgram` 比對的是欄位值，不檢查物件身分 |
| R23 | 原生層回呼 Python 時仍持有可變借用，特定的呼叫順序下會 panic | 6.4 | 中 | 中 | 低 | 案例要走實際會從 Rust 回呼 Python 的路徑：例如撮合發出 warning 時，由自訂的 warning handler 讀取 `strategy.orders`，並確認流程能正確完成。一般在策略的 `next()` 內讀寫代理物件，未必會觸發可變借用的重入。Fuzzing 不經過 Python，測不到這一項。已有的案例：SL 的 warning 是 `test_warning_handler_observes_current_queue_and_can_cancel`（PR #74），保證金不足的 warning 是 `test_funding_warnings_preserve_observable_queue_until_delivery`（PR #91） |

**驗收後的狀態。** #47 的承諾範圍已在 2026-12-14 完成驗收，沒有未解釋的不一致（5.3 節），#44、#45、#46、#47 都已結案。這代表列出的案例一致，不代表上表的風險已經不存在：驗收涵蓋不到的輸入列在 2.4 節的 R30、第 4 節的「Rust 對照的涵蓋」與第 6 節。`architecture.md` 第 5 節十項行為各自對應的案例，見 [`issue-47-differential-validation.md`](issue-47-differential-validation.md#architecture-compatibility-behaviors)。

### 2.3 Oracle 與既有程式的風險

| # | 風險 | 來源 | 可能性 | 影響 | 優先度 | 處理方式 |
|---|---|---|---|---|---|---|
| R24 | Python 端的修正改到引擎範圍或例外行為，差分測試失去 v0.6.6 這個基準 | #52、#23 | 中 | 高 | 中 | 引擎範圍內不修正；引擎範圍外的 bug 只有 #15、#21、#22 修正，其餘補 `expectedFailure` 的重現測試；修正時記錄 oracle 版本（#23） |
| R25 | 指標放在 list 或 dict 時洩漏未來資料，回測結果偏好但不報錯 | #14 | 低 | 高 | 低 | 重現測試；差分測試的策略不產生這種寫法 |
| R26 | 非 datetime index 的處理在 #21 修正後已和 v0.6.6 不同，例如 `TimedeltaIndex` 會丟 `ValueError` | #21、PR #57 | 低 | 中 | 低 | Hypothesis 的輸入先限定 `DatetimeIndex` |
| R27 | `optimize()` 搭配 `RangeIndex` 丟 `TypeError: buffer is too small` | 上游 issue 1237 | 高 | 中 | 中 | 基準版本不含上游修正，差分測試避開這個情境 |
| R28 | 輸入驗證用 `assert`，`python -O` 下會被略過，例如 `size=2.5` 被接受 | #23 | 低 | 中 | 低 | #23 決定列為已知差異：`-O` 下 Python 成交 2 單位，Rust broker 在提交時丟 `ValueError`（`architecture.md` 6.6）。#47 的 `23.fractional_optimized` 以 `python -O` 子程序重現這個差異，分類是 known difference，保留原始的 mismatch，不計入 matched 或 unsupported；owner 已於 2026-12-13 接受 |

其餘的 bug（#15–#20、#22、#35–#38）分布在 `lib.py`、`_stats.py`、`_util.py`、`_plotting.py` 與 `optimize()`，處理方式見各 issue。

### 2.4 測試本身的風險

| # | 風險 | 來源 | 可能性 | 影響 | 優先度 | 處理方式 |
|---|---|---|---|---|---|---|
| R29 | 覆蓋率高但測試沒有驗證結果：`_process_orders` 只有一個分支未覆蓋，但 `test_run` 等測試沒有斷言 | `coverage-gaps-0.6.6.md`、#27 | 高 | 高 | 高 | 用 mutation testing 衡量斷言的強度；補上斷言（PR #56） |
| R30 | 差分測試的輸入產生器涵蓋不到關鍵情境，例如沒有跳空、SL／TP 從未觸發 | PR #66 的 review | 高 | 高 | 高 | 規格訂出具體的輸入範圍（#24）。產生器本身也要測（#40）：跳空、SL／TP 觸發、保證金不足、第 4 節的價格相等邊界等情境，要確認產生器產生得出來；產生機率太低的情境改用固定案例。`test_differential.py` 的產生器只檢查了雙向跳空（`test_ohlc_generator_can_produce_gaps`）。`test_native_random.py`（PR #103）斷言隨機策略確實走到空單、保證金不足的 warning、部分平倉與破產四條路徑。#47 的產生案例斷言每個方向與訂單種類都有進場，但**進場不等於觸發出場**：檢查後發現 `45.hypothesis` 的 SL／TP 固定在 80／120，而產生的價格只在 82 到 118 之間，SL／TP 從未觸發；這條路徑靠固定案例與 `test_native_random.py` 涵蓋（第 6 節）。用 cargo-mutants 衡量差分測試的強度（#49），但這只說明測試抓不抓得到 Rust 的改動，不能取代產生器的覆蓋檢查 |
| R31 | 差分測試只比對最終結果，看不到待處理訂單與未平倉交易 | PR #65 的 review | 中 | 高 | 中 | #24 定義逐根觀察的欄位（`differential-testing.md` 2.1）。#47 的 `ObservedProgram` 在每根 `Strategy.next()` 開始時，也就是 broker step 之後、策略動作之前，記錄現金、equity、可用保證金、部位、待處理訂單與未平倉交易，和 `run()` 的結果一起比對；`test_native_random.py`（PR #103）在同一時點記錄，`test_native.py` 的 `AccountingProgram`（PR #91）則在策略動作之後記錄。限制：收尾的 broker step 之後沒有再觀察，回測中止時也不比對已記錄的狀態 |
| R32 | mutmut 不會 mutate 有 decorator 的函式，`Position.size`、`Trade.pl`、`_Broker.equity` 等不在分數內 | `mutation-0.6.6.md` | 高 | 中 | 中 | 報告中明確說明量測範圍；這些 property 由差分測試驗證 |
| R33 | 覆蓋率的量測值不穩定：Linux 上 worker 的資料可能遺失，基準量測為 92.18% 或 93.02% | `coverage-gaps-0.6.6.md` | 高 | 低 | 低 | CI 的門檻設為 92%，不以單次量測值下結論 |
| R34 | 以 CPU 時間為門檻的測試在機器忙碌時誤報 | #26 | 中 | 低 | 低 | 移出 required check，改由獨立的 `timing` job 執行 |

## 3. Equivalence partitioning

把輸入分成行為相同的類別，目標是每一類至少有一個測試。目前還沒有測試的類別，邊界部分列在第 4 節，其餘列在第 6 節。兩個引擎的對照範圍在 3.4 節。

### 3.1 下單參數

| 維度 | 等價類別 | 預期行為 |
|---|---|---|
| 訂單種類 | 市價單 | 下一根開盤成交 |
| | 限價單 | 價格到達 limit 才成交 |
| | stop-market | 觸發後轉成市價單 |
| | stop-limit | 觸發後轉成限價單 |
| | SL、TP（contingent 單） | 依附在交易上，交易關閉時一併移除 |
| | 平倉單（`Trade.close()`、`Position.close()`） | 插在佇列最前，以未調整價成交 |
| 方向 | 多、空 | 兩個方向的比較與加減都相反 |
| `size` | 正整數（`size >= 1`） | 單位數 |
| | 比例（`0 < size < 1`） | 成交時依可用保證金換算成整數單位 |
| | 無效：`0`、負數、非整數且大於 1（如 `2.5`） | `AssertionError`（`python -O` 下不檢查，見 R28） |
| `limit`、`stop`、`sl`、`tp` | 正數 | 生效 |
| | `None` 或 `0` | 視為未設定（R14） |
| | 負數，買單 `limit` 或賣單 `stop`（行情皆為正價） | 下單時不檢查。永遠不會觸發，訂單留在佇列 |
| | 負數，賣單 `limit` 或買單 `stop`（行情皆為正價） | 下單時不檢查。下一根就觸發，以開盤價成交 |
| | 負數，多單 `sl` 或空單 `tp` | 下單時不檢查。進場成交時才丟 `AssertionError` |
| | 負數，多單 `tp` 或空單 `sl` | 違反下一列的 SL／TP 與參考價關係，下單時丟 `ValueError` |
| 下單時 SL／TP 與參考價的關係（參考價依序取 limit、stop、目前含 spread 的價格） | 合法：多單 `SL < 參考價 < TP`，空單相反 | 接受 |
| | 不合法，包含相等 | `ValueError` |
| 對既有交易指派 `trade.sl`、`trade.tp` | `0 < 價格 < ∞` | 取代原本的 contingent 單。不檢查價格在哪一側：多單的 SL 設在市價之上也會被接受，下一根就出場 |
| | `None` | 取消原本的 contingent 單 |
| | `0`、負數、無限大 | `AssertionError` |

### 3.2 下單時的狀態

| 維度 | 等價類別 | 預期行為 |
|---|---|---|
| 既有部位（非 hedging） | 空手 | 直接開倉 |
| | 同方向 | 另開一筆交易 |
| | 反方向，新單較小或相等 | 由舊到新平倉，不開新倉 |
| | 反方向，新單較大 | 平掉全部反向交易，剩餘數量開新倉 |
| 既有部位（hedging） | 任何狀態 | 不做 FIFO，多空並存 |
| 被平倉的交易 | 沒有 SL／TP | 縮小或關閉交易 |
| | 有 SL／TP，全部平倉 | SL／TP 單一併移除 |
| | 有 SL／TP，部分平倉 | SL／TP 單的數量跟著縮小（R12） |
| 保證金 | 足夠 | 成交 |
| | 不足以成交全部 | 取消訂單並發出 `UserWarning` |
| | 比例單換算後不足一單位 | 取消訂單並發出 `UserWarning` |
| 當根價格與觸發價 | 未碰到 | 留在佇列 |
| | 在當根範圍內碰到 | 以觸發價成交 |
| | 開盤就穿過（跳空） | 限價單與 SL 以開盤價成交。Stop-market 以開盤價成交；`trade_on_close=True` 時例外，以 `max(前一根收盤, stop)` 成交（空單為 `min`），成交 bar 仍是當根（B16）。Stop-limit 在當根也碰到 limit 時，還要通過悲觀判定（多單 `limit > stop`，空單 `limit < stop`）才以 `min(stop, limit)` 成交（空單為 `max`），可能落在當根範圍之外（B17）；沒碰到 limit 或沒通過悲觀判定時，第一輪擱置，`stop` 清空後當作一般限價單 |
| stop 或 limit 進場單成交的那一根 | 它的 SL／TP 不在當根範圍內 | 留在佇列 |
| | 它的 SL／TP 也在當根範圍內 | 依條件當根重跑，或發出 `UserWarning` 並在第一輪擱置。同根若有其他訂單觸發重跑，已發出 warning 的 SL／TP 仍會在同根成交（B5、R3） |
| 同一根的訂單數 | 一筆 | 依序處理 |
| | 多筆，其中一筆被取消或尚未觸發 | 其餘訂單照常處理 |
| Equity | 大於 0 | 正常執行 |
| | 小於或等於 0 | 強制平倉（實際只平掉一半，見 R6），之後的 equity 歸零，迴圈中止 |

### 3.3 引擎設定與資料

| 維度 | 等價類別 |
|---|---|
| `commission` | `0`；比例 `r`（`-0.1 <= r < 0.1`，負值為回饋）；固定加比例的 tuple（固定金額 `>= 0`）；callable（原生引擎延後支援）；無效（超出上述範圍，`AssertionError`） |
| `spread` | `0`；大於 0；負值（不檢查，照常執行） |
| `margin` | `1`（無槓桿）；`0 < margin < 1`；無效（`<= 0` 或 `> 1`，`AssertionError`） |
| `cash` | 大於 0；無效（`<= 0`，`AssertionError`） |
| `trade_on_close` | `False`（下一根開盤成交）；`True`（下單那根收盤成交） |
| `hedging` | `False`（FIFO）；`True` |
| `exclusive_orders` | `False`；`True`（新單取消既有訂單並平倉） |
| `finalize_trades` | `False`（未平倉的交易不進 `_trades`）；`True`（收尾時平倉） |
| Warning 的處理方式 | 一般（發出後繼續）；設定成錯誤（中止回測，R20） |
| 資料的 index | `DatetimeIndex`；日期字串與 Unix 時間戳（轉成 datetime，單位無法判斷時 `ValueError`）；`RangeIndex` 這類單純的數值序列（保留）；其他（`ValueError`）。這是 #21 修正後的行為（R26） |
| 行情資料 | 合法的 OHLC；`High < Low` 或負價格（不檢查，照常跑完；#23 決定沿用這個行為）；含 NaN 或空資料（`ValueError`）；根數不超過起點（`next()` 不會被呼叫） |

`cash` 與 `margin` 的檢查在 `Backtest.run()` 建立 broker 時才執行，不是在 `Backtest(...)` 建構時。

### 3.4 Rust 對照的涵蓋

#47 的驗收矩陣從上面的類別選出代表值，交叉組合後在兩個引擎上執行。下表的列數由 `test_issue47_acceptance.py` 的 `inventory()` 核對。

| 範圍 | 交叉的維度 | 列數 |
|---|---|---:|
| #44 市價單 | 方向 2 × 平倉方式（`Trade.close()`、`Position.close()`）× `finalize_trades` 2 × `spread`（`0`、`.015`）× `commission` 4（`0`、比例、固定、固定加回饋） | 64 |
| #45 條件單 | 方向 2 × 種類 4（limit、stop、stop-limit、帶 SL／TP 的市價單）× 位置 3（剛好碰到、差一個 ULP、跳空）× `finalize_trades` 2 | 48 |
| #46 帳務 | 方向 2 × `margin`（`1`、`.2`）× `hedging` 2 × `exclusive_orders` 2 × `trade_on_close` 2 × `finalize_trades` 2 | 64 |

另外各有多空成對的負 `spread`（#44）、替換 SL／TP（#45）與反向比例單（#46）。三批各有一個 Hypothesis 產生案例，每組行情都跑多空兩個方向，#45 再跑四種訂單。

矩陣沒有做所有設定的完整交叉。條件單的矩陣使用預設的手續費、`spread` 與 `margin`；帳務的矩陣只下市價單，手續費與 `spread` 各只有一組值；`46.hypothesis` 的 `exclusive_orders` 與 `trade_on_close` 永遠相同。條件單與這些設定的組合，由 `test_native_random.py` 的隨機策略與 `test_native.py` 的固定案例補上。

### 3.5 本專題的例子

**空方是漏掉的等價類別。** 覆蓋率缺口分析（`benchmarks/results/coverage-gaps-0.6.6.md`）發現，實際的缺口集中在空方路徑：多方都有測試，對應的空方分支沒有。原生引擎如果只在一個方向寫錯，原本的測試抓不到（R13）。

因此 #29（PR #54）補上空單的 SL／TP 合法性檢查（`test_short_order_requires_tp_below_price_below_sl`），#30（PR #55）補上 `SignalStrategy` 與 `TrailingStrategy` 的空方路徑。空方的停損單與停損限價單原本就有測試（`test_stop_entry_and_tp_in_same_bar`、`test_stop_limit_order_price_is_stop_price`）。單純的限價進場單（不帶 stop）原本多空兩個方向都沒有專門的測試，只透過停損限價單間接執行到；#77 補上 `test_limit_entry_fills_at_limit_or_better_open`（多空，碰到 limit 與跳空兩種情況）。

這個例子也說明，單看覆蓋率的總數（基準為 93%）不會發現這個缺口，要把未覆蓋的分支對應回等價類別才看得出來。

## 4. Boundary value analysis

等價類別的邊界是最容易出錯的地方，原版程式在這些位置大多是一個比較運算子。Mutation testing 的結果印證了這一點：補測試前存活的 59 個語意 mutant 中，最大的一組（21 個）就是撮合的邊界比較，例如把 stop 觸發的 `>=` 改成 `>` 之後沒有任何測試失敗（`benchmarks/results/mutation-0.6.6.md` 的「語意缺口」）。

「測試狀態」欄的 mutant 編號來自 mutmut 的量測結果，沒有註明函式的都屬於 `_process_orders`。

| # | 邊界 | 邊界值 | Oracle 的行為 | 測試狀態 |
|---|---|---|---|---|
| B1 | Stop 觸發 | 多單 `high == stop`；空單 `low == stop` | 觸發 | `test_b1_stop_triggers_when_high_or_low_equals_stop`（多空），殺死 mutant 24 |
| B2 | Limit 觸發 | 多單 `low == limit`；空單 `high == limit` | 觸發 | `test_b2_limit_triggers_when_low_or_high_equals_limit`（多空），殺死 mutant 31 |
| B3 | 同一根的 stop 與 limit | `limit == stop`，且兩者都在當根碰到 | 視為 limit 先碰到，第一輪擱置：`stop` 清空，留在佇列當作一般限價單。同根若有其他訂單觸發重跑，會在同根以限價單成交；沒有重跑則下一根起才會再處理 | `test_b3_limit_equal_to_stop_waits_for_another_pass`：多單有、無重跑兩種情況，以及空單，殺死 mutant 37。有重跑時以 `min(open, limit)` 成交，價格可能低於當根的 low |
| B4 | 同一根的 SL 與 TP | 兩者都在當根範圍內 | SL 先成交（悲觀假設） | 先設 SL 再設 TP：`test_sl_always_before_tp`。下單直接帶 `sl=`、`tp=`：`test_b4_bracket_order_exits_at_sl_when_sl_and_tp_are_in_range`（多空），殺死 `new_order` 73。佇列前端已有 `Trade.close()` 單時，SL 仍插在它前面：`test_sl_set_after_a_close_order_goes_in_front_of_it`，殺死 75 |
| B5 | Stop 或 limit 進場單成交的那一根，它自己的 SL／TP | `tp == high`、`sl == low`，或 SL／TP 剛好在 `[low, high]` 的端點 | 決定當根重跑，或發出 warning 並在第一輪擱置。同根若有其他訂單觸發重跑，已發出 warning 的 SL／TP 仍會在同根成交 | `test_b5_stop_entry_rerun_when_tp_equals_high`、`test_b5_stop_entry_with_sl_at_the_bar_edge_warns_and_waits`、`test_b5_limit_entry_warns_when_sl_or_tp_is_at_the_bar_edge`（多空），殺死 228、230–238、242、245–247、249。仍存活的 244、248 把 `or -np.inf` 改成 `or +np.inf`，和原本一樣永遠不在 `[low, high]` 內，是等價 mutant |
| B6 | 下單時 SL／TP 的合法性 | `SL == 參考價` 或 `TP == 參考價` | `ValueError` | 空單由 PR #54 補上（`new_order` 的 mutant 39、42）；多單由 `test_long_sl_tp_equal_to_reference_price_raises` 補上，殺死 25、28 |
| B7 | 比例與單位的分界 | `size == 1` 為 1 單位；`buy()` 的預設值是略小於 1 的比例 | 資金 1000、價格 100 時，預設的 `buy()` 買到 9 單位而不是 10；資金 100 時訂單被取消 | 分界的 mutant 143–146 已殺死；沒有專門的測試 |
| B8 | 比例下單的取整 | 換算結果剛好落在整數附近 | 向下取整；結果為 0 時取消訂單 | 結果為 0 的情況由 PR #54 補上；整數附近由 `test_b8_relative_size_uses_floor_division` 補上（`1.0 // .1 == 9`），殺死 mutant 153 |
| B9 | 保證金檢查 | 所需金額剛好等於可用保證金 | 成交（嚴格大於才取消） | 已有測試（`test_gh_521`，資金剛好等於一單位的價格），mutant 200 已殺死 |
| B10 | 破產 | `equity == 0` | 視為破產 | `test_b10_equity_exactly_zero_is_bankruptcy`（equity 剛好為 0，以及 0.5），殺死 `_Broker.next` 的 mutant 9、10 |
| B11 | 部分平倉的最少數量 | `portion` 換算後不足 1 單位 | 至少平 1 單位 | PR #56 補上 10 單位每次平一半的測試（5、2、2、1）；`test_b11_closing_half_of_two_units_closes_one` 補上剩餘 2 單位的案例，殺死 `Trade.close` 的 mutant 17 |
| B12 | `portion` 的範圍 | `0`、`1`、大於 1 | `0 < portion <= 1`，否則 `AssertionError` | `test_b12_portion_outside_zero_to_one_raises`（`Trade.close` 與 `Position.close`），殺死 `Trade.close` 的 mutant 3、5 |
| B13 | 初始資金與保證金 | `cash == 0`；`margin == 0`、`margin == 1`、`margin > 1` | `cash > 0`；`0 < margin <= 1` | `test_b13_cash_and_margin_bounds`（`cash` 為 0、負數、0.5；`margin` 為 0、1、1.01、1e-6），殺死 `_Broker.__init__` 的 mutant 1、2、4、6 |
| B14 | 第一根可交易的 K 棒 | `1 + 指標 warmup` | 從這一根開始呼叫 `next()` | `test_b14_first_next_call_follows_indicator_warmup`：SMA(5) 的第一次 `next()` 在 bar 5，且前一根已有值，warmup 少算 1 根會失敗。`_indicator_warmup_nbars` 在 `_util.py`，不在 mutation testing 的範圍 |
| B15 | 最後一根 K 棒 | 在最後一根下單 | `finalize_trades=True` 時以最後一根開盤成交，但不進 `_trades` | Python 引擎：`test_b15_order_on_last_bar_fills_at_its_open_outside_trades`。Rust 的固定對照案例是 `test_market_orders_match_python`（PR #64），#47 的 `44.market.*` 也在最後一根下單 |
| B16 | `trade_on_close` 下的 stop-market | 前一根收盤已經越過 stop；或前一根收盤還沒越過、當根開盤跳空越過 stop | 以 `max(前一根收盤, stop)` 成交（空單為 `min`），不是開盤價；成交價可能在當根範圍之外，成交 bar 仍是當根。例：前收 100、`stop=105`、當根開盤 110，成交價是 105 | `test_b16_trade_on_close_stop_market_fills_from_previous_close`（前一根收盤低於、高於 stop，以及空單）。Rust 的固定對照案例是 `test_trade_on_close_stop_and_contingent_prices`（PR #91） |
| B17 | 跳空時的 stop-limit | 開盤已經越過 stop | 當根也碰到 limit 時，還要通過悲觀判定（多單 `limit > stop`，空單 `limit < stop`）才以 `min(stop, limit)` 成交（空單為 `max`），成交價可能在當根範圍之外。沒通過時第一輪擱置：多單 `stop=105, limit=104`，當根 `Open=110, High=112, Low=103`，兩個價位都觸發，但留下 `stop=None, limit=104` 的待處理單（同根有重跑時的行為見 B3）。沒碰到 limit 也留在佇列 | 成交價在當根範圍內：`test_stop_limit_order_price_is_stop_price`。跳空：`test_b17_stop_limit_after_a_gap`（通過悲觀判定、成交價在範圍外，多空；沒通過；limit 沒碰到） |
| B18 | `commission` 的範圍 | 比例 `-0.1`、`0.1`；固定金額 `0` | `-0.1` 與固定金額 `0` 可接受；`0.1` 為 `AssertionError` | `test_b18_relative_commission_bounds`，殺死 `_commission_rates` 的 mutant 10–13。PR #64 把這個檢查從 `_Broker.__init__` 抽成 `_commission_rates()`（原本的 mutant 20–23）；固定金額 `0` 是預設值，已涵蓋 |
| B19 | 指派 `trade.sl`、`trade.tp` 的價格 | `0`、無限大 | `0 < 價格 < ∞`，否則 `AssertionError` | `test_invalid_trade_sl_tp_raises`（`0`、負數、無限大），殺死 `Trade.__set_contingent` 的 mutant 9、10 |

上表的 Python 引擎測試由 #77 補齊，都在 `backtesting/test/_test.py` 的 `TestPartitionsAndBoundaries`。隨機抽樣很難剛好抽到價格相等的情況，所以 Rust 的對照以固定案例涵蓋邊界。

### Rust 對照的涵蓋

下表是逐一閱讀 `test_issue47_acceptance.py`、`test_native.py`、`test_native_random.py` 與 `test_differential.py` 的結果，只列已提交、會同時執行兩個引擎的案例。`45.*` 是驗收列的 ID。

| 邊界 | 兩個引擎的對照案例 | 缺口 |
|---|---|---|
| B1、B2 | `45.{buy,sell}.{stop,limit}` 的 `touch` 與 `outside`（差一個 ULP 就不成交） | — |
| B3 | `45.{buy,sell}.stop_limit.touch`：`limit == stop`，沒有重跑 | `limit == stop` 且同根重跑；重跑的案例 `test_same_bar_rerun_fills_the_cleared_stop_limit` 用 `limit < stop`，只有多單 |
| B4 | `45.{buy,sell}.bracket.touch`、`test_stop_loss_precedes_resting_order_and_take_profit` | — |
| B5 | `test_conditional_entry_bracket_boundary_reprocessing_and_warning`（多空，碰到與差一個 ULP）、`test_same_bar_brackets_include_exact_high_low_boundaries` | — |
| B6 | — | 沒有 SL／TP 等於參考價的案例。`_RustBroker.new_order` 另外寫了一份檢查 |
| B7 | 1 單位與小於 1 的比例都有案例 | 沒有不帶 `size` 的 `buy()`／`sell()` |
| B8 | `test_fractional_size_includes_fixed_fee_and_float_floor_division` | — |
| B9 | `test_margin_capacity_accepts_equality_and_rejects_one_unit_over`（多空） | — |
| B10 | `test_bankruptcy_matches_python`、`test_bankruptcy_preserves_oracle_iteration_and_zero_tail` | 兩個案例的 equity 都直接變成負值，沒有剛好為 0 |
| B11 | `46.accounting.*` 與 `test_native_random.py` 的部分平倉會走到「不足 1 單位時平 1 單位」 | — |
| B12、B13、B19 | — | 沒有無效值的案例。Rust 的介面在 `_RustTrade`、`_RustBroker` 另外寫了檢查 |
| B14 | 逐根迴圈與 warmup 是兩個引擎共用的 Python 程式 | 不需要另外對照 |
| B15 | `44.market.*`、`test_market_orders_match_python` | — |
| B16 | `test_trade_on_close_stop_and_contingent_prices` | 只有多單、前一根收盤已越過 stop 的情況 |
| B17 | 沒通過悲觀判定：`test_gap_stop_limit_waits_on_first_pass`（多單）。沒碰到 limit：`45.{buy,sell}.stop_limit.gap` | 通過悲觀判定且成交價在當根範圍之外的情況；`StopLimitBuy` 通過判定，但成交價在範圍內，且只有多單 |
| B18 | — | 沒有邊界值的案例；`_commission_rates()` 由兩個引擎共用 |

「缺口」欄的行為大多有 Python 引擎的測試；例外是 B7 的預設 `size`，以及 B3、B16 的部分空單組合。2026-12-17 在本機把 `TestPartitionsAndBoundaries` 的 29 個測試強制改用 `engine='rust'` 執行，全部通過；B7 的預設 `size` 也以兩個引擎比對過（資金 1000 與 100，多空），結果一致。因此目前沒有發現這些缺口造成的不一致。這些是一次性的檢查，沒有提交成測試，也不計入 5.3 節的驗收統計；要不要補成固定案例由全組決定（第 6 節）。

### 本專題的例子

**B6 是覆蓋率與 mutation testing 一起找到的邊界。** 覆蓋率分析先發現，空單的 SL／TP 不合法時丟 `ValueError` 的分支沒有執行到。PR #54 補測試時，除了一般的不合法情況，還加上 `sl` 與 `tp` 剛好等於參考價的案例。補測試前，把空單檢查的 `<` 改成 `<=` 的兩個 mutant（`new_order` 39、42）存活；補測試後都被殺死。

同一個檢查在多單這一側早就有測試，覆蓋率是滿的，但對應的 mutant 25、28 到第 5 週的量測仍然存活，因為既有的測試只用了明顯不合法的值，沒有測相等的情況。這說明邊界值要逐一明確地測，「這一行有執行到」並不夠。#77 補上多單的相等案例後，25、28 都被殺死。

**B8 是原生引擎容易移植錯的邊界。** 比例下單換算單位時，Python 用的是浮點數的 `//`。資金 10,000、`size=.0001`、價格 0.1 時，可用金額是 1.0，`1.0 / .1` 等於 10.0，但 `1.0 // .1` 是 9.0：`//` 對兩個 double 的精確商（略小於 10）取 floor，而 `/` 先四捨五入到 10.0。`test_b8_relative_size_uses_floor_division` 記錄 oracle 買到 9 單位。Rust 若寫成 `(a / b).floor()` 會得到 10 單位。`test_native.py` 的 `test_fractional_size_includes_fixed_fee_and_float_floor_division`（PR #91）用同樣會落在 9 單位的輸入比對兩個引擎。

## 5. Test case design

### 5.1 各種測試手段的角色

| 手段 | 角色 | 能發現的問題 | 發現不了的問題 |
|---|---|---|---|
| 單元與回歸測試 | 重構的安全網；固定已知的行為 | 既有行為被改壞 | 沒有人想到要測的情境 |
| 重現測試（`expectedFailure`） | 記錄已知但不修正的 bug | 日後有人修好時會變成 unexpected success，提醒移除標記 | — |
| 覆蓋率 | 找出完全沒有執行到的程式 | 沒測到的分支 | 有執行但沒有驗證結果的程式（R29） |
| Mutation testing | 衡量測試的斷言強度 | 執行到但沒有驗證的邏輯；漏掉的邊界 | 有 decorator 的函式（R32） |
| 原生引擎的對照測試 | 每一批實作的固定案例 | 該批已知情境的差異 | 案例以外的輸入 |
| 差分測試 | 證明兩個引擎一致 | 任何可觀察輸出的差異 | 兩個引擎都錯、且錯得一樣的行為；觀察不到的內部狀態（R31） |
| Property-based testing（Hypothesis） | 為差分測試產生大量輸入，並縮小失敗案例 | 人工想不到的輸入組合 | 產生器範圍之外的情境（R30） |
| Fuzzing（cargo-fuzz） | 測試原生層的穩健性與不變量 | panic、越界，以及違反不變量的狀態 | 符合不變量、但與 oracle 不同的結果 |

這些手段是互補的：覆蓋率告訴我們哪裡沒測到，mutation testing 告訴我們測到的地方驗證得夠不夠，差分測試則直接比對兩個實作。最後一欄也說明了為什麼不能只靠其中一種。

### 5.2 目前的結果

**回歸測試。** 基準版本 v0.6.6 有 80 個測試，全部在 `backtesting/test/_test.py`。第 2 週補測試後的 `master`（`409234e`，已合併 PR #54、#55、#56、#70、#71）這個檔案有 99 個測試，另外 `test_native.py` 有 3 個原生引擎的測試。目前的 `master`（`5bbbb72`）是 173 個，其中 27 個是已知 bug 的 `expectedFailure` 重現測試、2 個與計時有關而在 `coverage` job 略過；另外 `test_native.py` 有 47 個、`test_native_random.py` 有 1 個（預設 200 組隨機策略）、`test_differential.py` 有 34 個（[CI](https://github.com/ryanovovo/ST-final-project/actions/runs/49781111848)）。#47 的驗收清單另外計算（5.3 節）。每個 PR 都會在 CI 執行。

**覆蓋率。** 基準版本（v0.6.6，80 個測試）的 line 加 branch 總覆蓋率為 93.06%（macOS）；Linux 上為 92.18% 或 93.02%，取決於 worker 的資料是否遺失（R33）。補測試前的 `master`（`aeb1b22`）在 CI 上是 92.53%。這一次屬於 worker 資料遺失的情況，對應的基準是 92.18%；分母也比基準多了 48 個 statement，來自銜接原生引擎的程式與 #21 的修正，所以不能直接和 93.06% 比較。合併 PR #54、#55、#56、#70、#71 後的 `master`（`409234e`）在 CI 上是 94.93%；`616c2bb`（2026-12-12）與 `5bbbb72`（2026-12-16）在 CI 上都是 95.78%，這個數字包含 `coverage` job 另外執行的 `test_native.py`。量測口徑定義在 `benchmarks/coverage.cfg`，不排除任何程式碼行；專案原本的 `setup.cfg` 會排除 `return`、`raise` 開頭的行，數字會偏高，所以不採用。CI 的門檻是 92%。

缺口分析把未覆蓋的分支依風險分成三級：撮合與資金（#29、#30）、指標與資料輸入（#31）、最佳化參數（#32）。三級都已補上測試（PR #54、#55、#70、#79）。

**Mutation testing。** 範圍是引擎範圍的四個類別，共 671 個 mutant。「補測試後」是在本機把 PR #54、#55、#56 合併後量測的結果；#55 的測試針對 `lib.py` 的策略，沒有多殺死引擎範圍的 mutant。「第 5 週」是在 `master` 的 `0a26035` 重新量測的結果（#76）。「補邊界測試後」是 PR #97（#77）合併時由作者量測的結果，「第 6 週」是在 `master` 的 `1b3e63d` 重新量測的結果（#117），量測範圍都相同。PR #64 把手續費的檢查抽成 `_commission_rates()`，所以範圍加上這個函式；加上後總數仍是 671，細節見 `benchmarks/results/mutation-0.6.6.md`。

| 指標 | 補測試前 | 補測試後（PR #54、#56） | 第 5 週（`0a26035`） | 補邊界測試後（PR #97，`0c6c7d1`） | 第 6 週（`1b3e63d`） |
|---|---:|---:|---:|---:|---:|
| Mutation Score | 74.66%（501 / 671） | 77.20%（518 / 671） | 77.35%（519 / 671） | 90.01%（604 / 671） | **90.01%（604 / 671）** |
| 已涵蓋 mutant 的殺死率 | 79.78% | 82.48% | 82.64% | 96.18% | 96.18% |
| 存活 | 127 | 110 | 109 | 24 | 24 |
| 沒有測試涵蓋 | 43 | 43 | 43 | 43 | 43 |

**90.01% 已獨立確認。** PR #97 的分數原本只記在合併提交 `0c6c7d1` 的訊息與 PR 說明。#117 在另一位組員（@fakraze）的機器上，以相同的範圍與 `uv.lock` 重跑，殺死、存活與沒有測試涵蓋的數量都相同，存活的 24 個 mutant 的編號也完全一致，而且沒有逾時。這 24 個中 15 個是等價 mutant、9 個是內部不變條件；另外 43 個沒有測試涵蓋，都在 `__repr__`。逐項理由見 `benchmarks/results/mutation-0.6.6.md` 的「第 6 週重新量測」。

第 5 週存活的 109 個 mutant 中，語意 47 個、訊息字串 41 個、輸入驗證 12 個、內部不變條件 9 個。語意類是真正的缺口，其中最大的一組是第 4 節的邊界比較，補測試前的 21 個到第 5 週仍有 20 個存活。PR #97 針對這些邊界補上測試後，多殺死 85 個 mutant（519 → 604）。

**第 3、4 週的測試幾乎沒有提高 Mutation Score。** 這段期間合併的測試（PR #62、#69、#79、#82、#83）記錄例外行為、已知 bug 與 `optimize`、`lib.py`，只多殺死 1 個撮合的 mutant：PR #62 的一個例外相容性案例剛好用到 High 等於 limit 的 K 棒，殺死空單 limit 觸發的邊界 mutant（`_process_orders` 32）。`_process_orders` 的原始碼在這段期間沒有變動。測試數增加不代表引擎的驗證變強，要看它斷言的是哪一塊行為。

**覆蓋率與 mutation testing 的對照。** `_process_orders` 只有一個分支未覆蓋，但它的 Mutation Score 只有 77.9%（補測試後 79.3%，第 5 週 79.7%；補上邊界測試後，第 6 週是 94.5%）。這是 R29 的直接證據：程式有執行到，不代表結果有被驗證。

**期望值要獨立寫出來。** PR #56 第一版的 `test_position_close_portion` 依「實際的平倉筆數」推算期望值，結果沒有殺死把 `* portion` 改成 `/ portion` 的 mutant：這個 mutant 會一次平掉整筆交易，而從輸出反推的期望值剛好也成立。改成直接寫出完整的 `5, 2, 2, 1` 拆分之後才殺死它。測試的期望值如果是從受測程式的輸出算出來的，就失去了檢驗的能力。

### 5.3 差分測試的設計

> **#47 的承諾範圍已完成驗收。** 比對規格（#24）由 PR #65、#100 合併；框架（#40、#75、#88）由 PR #66、#85、#101、#108 合併；驗收矩陣由 PR #108 合併（`997716d`）。CI 的 `differential` job（#48，PR #80）在每個 PR 執行，有測試被 skip 就算失敗，2026-12-15 起是 `master` 的 required check。設計的細節見 `architecture.md` 第 7 節與 [`differential-testing.md`](differential-testing.md)。

**驗收結果。** 驗收清單有 231 列，每列是一個有固定 ID 的案例。其中 223 列兩個引擎一致，1 列是已接受的已知差異，6 列是明確不支援的功能，1 列確認比對器抓得到故意改壞的引擎；沒有 mismatch 或 failed。

| 範圍 | 列數 | matched | known difference | unsupported | mismatch／failed |
|---|---:|---:|---:|---:|---:|
| #44 市價單與基本帳務 | 71 | 71 | 0 | 0 | 0 |
| #45 限價、停損與 SL／TP | 63 | 63 | 0 | 0 | 0 |
| #46 部位、保證金與破產 | 82 | 82 | 0 | 0 | 0 |
| #23 例外行為 | 8 | 7 | 1 | 0 | 0 |
| 不支援的功能 | 6 | 0 | 0 | 6 | 0 |
| 框架的敏感度 | 1 | — | — | — | 0（有偵測到 mutation） |
| **合計** | **231** | **223** | **1** | **6** | **0** |

來源是 [`issue-47-differential-validation.md`](issue-47-differential-validation.md#acceptance-inventory-totals)，並以 CI 上傳的 `acceptance.json` 核對：[`997716d`](https://github.com/ryanovovo/ST-final-project/actions/runs/49472757114) 與 [`5bbbb72`](https://github.com/ryanovovo/ST-final-project/actions/runs/49781111848) 兩次執行的工作目錄都沒有未提交的修改，各批數字與上表相同。

其他單位分開計算，不能加進 231 列：

| 範圍 | 矩陣列 | 固定案例群組（其中的 subtests） | 其他列 | Hypothesis examples（配對執行次數） |
|---|---:|---:|---|---:|
| #44 | 64 | 4（50） | 負 `spread` 2、產生案例 1 | 32（64） |
| #45 | 48 | 12（30） | 替換 SL／TP 2、產生案例 1 | 32（256） |
| #46 | 64 | 15（78） | 反向比例單 2、產生案例 1 | 32（64） |

- **已知差異**只有 `python -O` 下的 `size=2.5`：Python 成交 2 單位，Rust 丟 `ValueError`（R28）。
- **不支援**的 6 列是 callable commission、`float32` 的 Open、`float32` 的 High、在非正價格下交易、超過 2^53 單位的訂單，以及 Rust 結果的 pickle。每列都實際丟出 `UnsupportedEngineFeatureError`。
- **驗收的審查。** 矩陣由 @fakraze 提交，@yangerder 核准 PR #108 並在 #47 接受結果，@ryanovovo 結案。本文件對測試程式碼的核對同樣由 @fakraze 這一方完成，不是獨立的組員 review。

以下是設計與本文件其他章節的關係。

- **輸入**：Hypothesis 產生符合 OHLC 限制的行情與下單序列，目標是涵蓋第 3 節的等價類別；產生機率太低的邊界改用固定案例。產生器本身要有覆蓋檢查（R30）。實際涵蓋的範圍與缺口見 3.4 節與第 4 節。
- **比對**：離散行為（訂單順序、成交的 bar、交易數量、交易狀態）必須完全一致，浮點數依欄位設定誤差容忍（R17、R18）。Warning 要在一般與「視為錯誤」兩種設定下比對（R20）；例外比對類型與發生時機，並納入 #23 的固定案例（R21）。
- **觀察的範圍**：除了最終結果，還需要逐根觀察待處理訂單與未平倉交易（R31）。分工是 #24 定義欄位、#40 實作擷取與比對、#47 逐批驗證。核對時把 Rust 的 `margin_available` 刻意加 1，176 個矩陣列與 2 個負 `spread` 列全部回報逐根狀態不一致，確認觀察有實際參與比對。佇列順序則只有 `45.{buy,sell}.bracket.outside` 的 4 列會在觀察時點有兩筆以上的待處理單，其他順序情境靠 `test_native.py` 的固定案例。
- **分批**：隨原生引擎的三批實作（#44、#45、#46）擴大輸入範圍，三批都已驗收。不支援的設定歸類為 unsupported，不算通過也不算不一致（R16）。
- **框架的自我驗證**：先做 Python 對 Python 的比對，再用故意改壞的 Python 引擎確認框架抓得到差異。`test_differential.py` 的 `test_real_trade_and_entry_price_mutation`、`test_modified_equity_is_detected` 改動擷取後的結果；#47 的 `test_issue47_acceptance.py` 另以 `framework.python_broker_mutation` 真正修改 Python `_Broker._open_trade` 的成交單位，確認比較器偵測到引擎行為差異。這一列比較的是正常與改壞的 Python 引擎，只用一個市價單程式、一種改法，證明比對器有作用，不能當成 Rust 測試強度的量測；後者見下面的 cargo-mutants 量測。

**差分測試的強度（#49、#117）。** 用 cargo-mutants 對 `rust/src/broker.rs` 產生 mutant，再看比對 Python 與 Rust 的測試抓不抓得到。cargo-mutants 只能跑 `cargo test`，所以由 `benchmarks/cargo_mutants.py` 逐一套用 mutant、建置擴充模組、執行 Python 測試。目前的 `master`（`1b3e63d`）有 677 個 mutant，670 個可以編譯。分母是可以編譯的 mutant。

| 量測的原始碼 | 差分測試單獨 | 差分測試加上 `test_native` | 沒抓到 |
|---|---:|---:|---:|
| 歷史：`0a26035`，當時的差分測試（只有不下單的比對） | 3.4%（20 / 583） | 95.5%（557 / 583） | 25，另有 1 個逾時 |
| 歷史：`0a26035`，PR #86 的差分測試（6 種下單策略，#47） | 82.5%（481 / 583） | 95.5%（557 / 583） | 25，另有 1 個逾時 |
| **`1b3e63d`（#117）** | **76.3%（511 / 670）** | **95.5%（640 / 670）** | 29，另有 1 個逾時 |

`0a26035` 還沒有第三批功能（PR #91），兩次的分母與原始碼都不同，百分比相同只是巧合。細節、分類與重現指令在 `benchmarks/results/cargo-mutants-1b3e63d.md` 與 `benchmarks/results/cargo-mutants-0a26035.md`。

**歷史量測找到的 14 個缺口，這次全部抓到。** `0a26035` 沒抓到的 25 個中，真正的缺口有兩組：B5（5 個，SL 或 TP 剛好等於成交那一根的 high／low）與保證金上限（9 個，下單成本、已用與可用保證金的算式）。PR #91 在 `test_native.py` 為兩組都補上兩個引擎的固定對照案例：B5 是 `test_conditional_entry_bracket_boundary_reprocessing_and_warning` 與 `test_same_bar_brackets_include_exact_high_low_boundaries`，保證金上限是 `test_margin_capacity_accepts_equality_and_rejects_one_unit_over`。這說明了 R30 的風險確實存在：輸入沒有落在邊界上，比對再完整也抓不到邊界的錯誤；補上邊界案例後就抓得到。

**這次沒抓到的 29 個**：7 個是等價 mutant，1 個只有在極大的單位數下才可能不同，5 個是 Python 端已先檢查的防禦條件，4 個只影響 `exit_price` 的純量型別，真正的缺口有 12 個：

- **`trade_on_close=True` 時 SL 被跳空越過（1 個）**：應以開盤價成交。量測用的兩組測試沒有這個案例，但 `test_native_random.py` 抓得到，而它在 CI 的每個 PR 都會執行。
- **`trade_on_close=True` 時用 stop 單平倉（4 個）**：`exit_price` 的型別標記；`Close` 是整數欄而 stop 是小數時，`exit_price` 會被截成整數，損益不受影響。和 B16 的缺口相關。
- **無效的 SL／TP（1 個）**：下單時帶負數的 SL 或 `tp=inf`，應在成交時丟 `AssertionError`。
- **比例下單的極端數值（6 個）**：單位成本為負（3 個），以及換算後達到或超過 2^53 單位（3 個）。

這個分數也會高估撮合邏輯的測試強度：`order_prices` 與 `trade_exit` 只是回傳欄位，卻佔了 677 個中的 328 個，而且全部抓到。扣掉這兩個函式是 91.2%（312 / 342），`0a26035` 用同樣的算法是 89.8%（229 / 255）。

### 5.4 Fuzzing 的設計

> **#42 已合併。** 共用純 Rust broker 的 cargo-fuzz 環境已由 PR #73 建立；首輪 ASan 執行 124,262 inputs／61 秒，沒有 sanitizer findings 或 assertion failures。固定輸入與純 Rust 單元測試的後續已由 PR #90 合併（#89）。CI 的 `fuzz-smoke` job（PR #95，#78）在每個 PR 跑短時間的 fuzz，不開 sanitizer。來源提交、重放方法與覆蓋限制見[原生引擎報告材料](native-engine-evidence.md)。

- Fuzz target 直接呼叫 Rust 層，不經過 Python。
- 輸入要能產生合法的 OHLC 與訂單序列。
- 檢查不變量，例如 equity 等於現金加未實現損益、部位大小等於未平倉交易的總和，以及不會 panic。

Fuzzing 與差分測試的分工：fuzzing 不需要 oracle，可以跑大量輸入來找崩潰與不變量違反；結果是否與 Python 引擎相同，仍要靠差分測試。

### 5.5 風險與測試手段的對應

| 風險 | 單元測試 | Mutation | 對照與差分測試 | Fuzzing |
|---|:---:|:---:|:---:|:---:|
| R1–R8（撮合與帳務的核心語意） | 部分 | ✓ | **主要** | 不變量 |
| R9–R15（設定、方向與參數） | ✓ | ✓ | **主要** | |
| R16（不支援的設定） | ✓ | | ✓ | |
| R17、R18（浮點數） | | | **主要** | |
| R19–R21（warning 與例外） | ✓ | | ✓ | |
| R22、R23（包裝物件與 Python 回呼） | | | **主要** | 測不到 |
| R24–R28（oracle 與既有 bug） | 重現測試 | | 避開或標記 | |
| R29（測試沒有驗證結果） | | **主要** | | |
| R30、R31（差分測試不夠強） | 產生器的覆蓋檢查（#40） | cargo-mutants（#49） | 逐根比對（#40、#47） | |
| R32（mutation testing 量不到的 property） | | 在報告中說明量測範圍 | ✓ | |

R33、R34 是量測工具的限制，以流程處理（CI 的門檻、獨立的 job），不對應到上面的測試手段。

## 6. 待補項目

2026-12-18 移除了已完成的 cargo-mutants 重新量測（#117）。2026-12-17 更新時移除了已完成的項目：#47 的分批統計、設定矩陣、`ObservedProgram`、`python -O` 分類與框架 mutation 的核對，結果寫在 2.3、2.4、3.4、第 4 節與 5.3 節。

**定稿前要完成的**

| 章節 | 內容 | 依賴 |
|---|---|---|
| 2 | 風險等級經全組確認 | #43 |
| 全文 | 每位組員 review 本文件 | #43 |

**核對時找到的測試缺口**

這些缺口不改變 5.3 節的驗收結果，也沒有發現對應的引擎不一致。要補測試或列為已知限制，由全組決定。

| 章節 | 缺口 |
|---|---|
| 2.4、3.4 | `45.hypothesis` 的 SL／TP（80／120）在產生的價格範圍（82–118）之外，從未觸發；`limit` 與 `stop` 固定為 100，stop-limit 只有兩者相等的情況。需要縮小 SL／TP 的距離，並斷言產生案例有觸發出場 |
| 4 | B3、B6、B7、B10、B12、B13、B16–B19 還有部分情況沒有提交的 Rust 對照案例，細節見第 4 節的「Rust 對照的涵蓋」 |
| 2.4 | `test_native_random.py` 沒有斷言 SL／TP 有觸發，也不產生 stop-limit |
| 5.3 | cargo-mutants 在 `1b3e63d` 找到的 12 個缺口（#117）：`trade_on_close=True` 的 SL 跳空與 stop 平倉、下單時無效的 SL／TP、比例單的單位成本為負或達到 2^53 單位。沒有固定的 Rust 對照案例 |

效能評估（#50）還沒完成，不屬於本文件，放在期末報告的其他章節。
