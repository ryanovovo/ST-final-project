# 透過自動化測試與原生引擎最佳化提升 Backtesting.py 的可靠性與效能

**軟體測試 期末專題報告**

> **草稿，待全組 review（2026-12-17）。** 本文尚未經全組核准，定稿由 [#51](https://github.com/ryanovovo/ST-final-project/issues/51) 追蹤。
> 文中每個數字都對應特定的來源版本，不同版本的數字不能直接合併或相減。

- 組別：Group2
- 組員：廖友綸（@ryanovovo）、曾紹幃（@fakraze）、林悦揚（@yangerder）
- 目標專案：[kernc/backtesting.py](https://github.com/kernc/backtesting.py) v0.6.6
- 專題 repo：[ryanovovo/ST-final-project](https://github.com/ryanovovo/ST-final-project)，本文以 `master` 的 `5bbbb72`（2026-12-16）為準

## 摘要

本專題把回測框架 backtesting.py v0.6.6 的 broker（撮合、部位與帳務）從 Python 移植到 Rust，並以原版 Python 引擎作為 test oracle，用差分測試檢驗兩個引擎的行為是否一致。我們要回答的主要問題是「如何證明重構是正確的」，加速是其次。

正確性方面，我們先補強 oracle 這一側的測試，再以固定對照、Hypothesis、隨機策略、fuzzing 與 mutation testing 互相補足。正式驗收清單共 231 列：223 列一致、1 列是已接受的已知差異（`python -O`）、6 列是明確不支援的功能，另 1 列用來確認框架抓得到故意改壞的引擎；沒有非預期的不一致。這是承諾範圍內有限案例的證據，不是對所有輸入的證明。

效能方面，三種工作負載的總時間加速為 1.44 到 2.36 倍。掛單很多的 `bracket_orders` 在 100 萬根 K 棒時，引擎階段快了約 21.5 倍，總時間卻只快 1.97 倍，因為成本從引擎階段移到了策略階段。多出的成本主要來自重複建立訂單的代理物件；在實驗中避免重建，同一個工作負載可以快到約 8 倍。

## 1. 引言與目標

### 1.1 背景

回測用歷史行情模擬策略的下單、成交與資產變化，是量化交易驗證策略的核心步驟。backtesting.py 介面簡潔，但逐根 K 棒以 Python 執行撮合與部位計算，資料量大或掛單多時會變慢。把這段核心移到 Rust 是直覺的作法。

跨語言重構的風險在於細微的行為差異。回測引擎有多種訂單、停損停利的觸發順序、保證金與手續費，任何一處偏差都可能改變回測結果，而且通常不會報錯。使用者只會看到一條看似合理、實際上錯誤的資產曲線。因此本專題的重點是測試：要用什麼證據，才能說新引擎沒有改變行為？

### 1.2 目標

我們把這個問題拆成三個可以檢驗的小問題，後面的章節依序回答：

1. **Oracle 可靠嗎？** 原版的測試夠不夠強，能不能把既有行為固定下來？（第 4 章）
2. **兩個引擎一致嗎？** 在承諾支援的範圍內，可觀察的行為是否相同？（第 5 章）
3. **測試本身抓得到錯嗎？** 如果引擎真的改壞了，這些測試會不會失敗？（第 4.2、5.4 節）

效能則回答另一個問題：在行為不變的前提下，移植換到了多少時間，代價是什麼？（第 7 章）

### 1.3 Oracle 的定義

Oracle 是 v0.6.6 的 Python 引擎**實際的行為**，不是文件描述的行為，也不是我們認為正確的行為。原版有十項不直覺的行為記錄在 [architecture.md 第 5 節](architecture.md#5-非直覺行為)，例如破產時只平掉一半的交易。這些行為即使看起來像缺陷，Rust 引擎也必須重現。如果在移植時順手修好，就分不清差異是改進還是錯誤。

## 2. 架構與原生引擎範圍

### 2.1 責任分界

`Backtest(..., engine='rust')` 會啟用 Rust 引擎，預設仍是 `engine='python'`。兩個引擎共用同一個 Python 迴圈，每根 K 棒的順序都是：

```text
Python Backtest.run
  1. 更新資料與指標的可見範圍               Python
  2. broker.next()：撮合先前的訂單、記錄 equity  Python 引擎或 Rust 核心
  3. strategy.next()：策略讀取狀態並下單        Python（經代理物件查詢 Rust 核心）
結束後：compute_stats、結果表與繪圖            Python
```

Rust 核心透過 PyO3 與 maturin 建置，負責訂單佇列與撮合、開倉與平倉、現金、保證金、手續費與破產處理。策略介面、指標、資料整理與統計都留在 Python。`Order`、`Trade`、`Position` 保留原本的公開介面，但改成以 ID 向 Rust 核心查詢的代理物件，使用者的 `tag` 也留在 Python。因此既有策略在支援範圍內不必改寫。完整的設計在 [architecture.md 第 6 節](architecture.md#6-原生引擎的重構範圍)，支援範圍在 [rust/README.md](../rust/README.md)。

### 2.2 為什麼先移植 broker

範圍是依量測決定的。[#12 的 profiling](../benchmarks/results/issue-12-analysis.md)（來源 `7409ee5`，i5-11300H）用互斥的 self time 分類，避免把遞迴呼叫的時間重複計算。10 萬根 K 棒時，broker 在 `sma_cross` 占 39.28%，在 `bracket_orders` 占 94.35%。假設其餘成本不變，Amdahl 模型的上限分別是 1.65 倍與 17.69 倍。這是移植前的模型估計，不是實測加速；第 7 章會說明「其餘成本不變」這個假設在實際移植後並不成立。

### 2.3 分批移植

| 批次 | 範圍 | 合併 |
|---|---|---|
| 骨架（#41、#53） | 建置流程、引擎切換、不下單的回測 | PR #61、#63 |
| 第一批（#44） | 整數市價單、整筆 FIFO、現金與 equity、spread、固定與比例手續費 | PR #64 |
| 第二批（#45） | limit、stop、stop-limit、SL／TP、取消與替換、同一根重跑 | PR #74 |
| 第三批（#46） | 比例下單、部分平倉、保證金、hedging、exclusive orders、trade-on-close、破產 | PR #91 |

分批的目的是讓每一批都能獨立驗證，出錯時可以縮小查找的範圍。

### 2.4 與提案的差異

| 提案的規劃 | 實際作法 | 原因 |
|---|---|---|
| 逐根 K 棒的執行迴圈也移到原生層 | **迴圈留在 Python**，每根呼叫一次 broker step | 見下文 |
| 現金、保證金、手續費與損益 | 已移植；callable commission 延後 | 原版對使用者函式的呼叫次數與參數很複雜，只比總額無法確認等價 |
| 備選 C/C++ 與 pybind11 | 未使用 | Rust、PyO3 與 maturin 已可行 |
| 對跨語言介面做 fuzzing | cargo-fuzz 測純 Rust broker；跨語言介面以 Hypothesis 與隨機策略測試 | fuzz target 不經過 Python，兩者涵蓋的對象不同 |
| 以 pytest 執行既有測試 | 回歸測試沿用原專案的 `unittest`；差分測試與 mutation testing 使用 pytest | 保留原專案的執行方式 |

把迴圈留在 Python 是第 1 週結束時的決定（[#52](https://github.com/ryanovovo/ST-final-project/issues/52)），理由有三個：

- **驗證的邊界較清楚。** 只替換 broker 時，資料更新、指標與策略的呼叫順序由兩個引擎共用，差異可以直接歸因於 broker。
- **迴圈移走後仍要回到 Python。** 策略是 Python 程式，而且必須在每根撮合之後看到最新狀態，所以每根至少仍有一次跨語言呼叫。
- **時程有限。** 原本的計畫沒有排入引擎本體與雙引擎比對，我們選擇先把承諾範圍驗證完整。

這個選擇有效能上的代價，第 7.3 節用數字說明。

## 3. Test Strategy Document 摘要

完整內容在 [test-strategy.md](test-strategy.md)，由 #43 追蹤定稿。這裡摘要四個部分，各舉一個本專題的例子。

### 3.1 Risk assessment

每項風險以可能性與影響分級，共列出 34 項（R1–R34），分成原生引擎與 oracle 不一致、oracle 本身的風險，以及測試本身的風險。影響最高的是「結果錯誤但不會報錯」。

**例子：同一根重跑（R2、R3）。** Stop-limit 單在同一根同時碰到兩個價位時，原版採悲觀假設，這一輪先不成交。但如果同一根另有一筆帶 SL 的市價單成交，整個佇列會再處理一次，被擱置的單就會在同一根成交。是否成交取決於另一筆不相關的訂單，照常理移植很容易寫錯，因此列為高風險，並用一對有、無重跑的固定案例驗證：`test_gap_stop_limit_waits_on_first_pass` 與 `test_same_bar_rerun_fills_the_cleared_stop_limit`。

### 3.2 Equivalence partitioning

輸入依下單參數、下單時的狀態、引擎設定與資料三個面向分類，目標是每一類至少有一個測試。

**例子：漏掉的空方。** 基準版本的覆蓋率約 93%，看起來很高。把未覆蓋的分支對應回等價類別後，才發現缺口集中在空方：多方都有測試，對應的空方分支卻沒有。原生引擎若只在一個方向寫錯，原本的測試抓不到。PR #54 補上 `test_short_order_requires_tp_below_price_below_sl` 等案例，PR #55 補上兩個內建策略的空方路徑。

### 3.3 Boundary value analysis

文件列出 19 組邊界（B1–B19），多數對應原版程式中的一個比較運算子。

**例子：比例下單的取整（B8）。** 可用金額為 1.0、單價為 0.1 時，Python 的 `1.0 // .1` 是 9.0，而 `1.0 / .1` 是 10.0。如果 Rust 寫成先除再取 floor，就會多買一個單位。`test_b8_relative_size_uses_floor_division` 把 oracle 的 9 單位固定下來，`test_fractional_size_includes_fixed_fee_and_float_floor_division` 再用相同的邊界比對兩個引擎。

### 3.4 Test case design

不同的手段回答不同的問題：覆蓋率找出沒有執行到的程式，mutation testing 檢查斷言夠不夠強，差分測試比對兩個引擎，fuzzing 找出崩潰與違反不變量的狀態。

**例子：期望值要獨立寫出來。** `test_position_close_portion` 的第一版依實際的平倉筆數推算期望值，結果 `* portion` 被改成 `/ portion` 時測試仍然通過。改成直接寫出 10 單位每次平一半應得到的 `5, 2, 2, 1` 之後，才抓到這個錯誤。期望值如果從受測程式的輸出算出來，測試就失去了檢驗的能力。

## 4. 測試補強

### 4.1 測試數與覆蓋率

基準版本 v0.6.6 的 `_test.py` 有 80 個測試，目前的 `master` 有 173 個，其中 27 個是已知 bug 的 `expectedFailure` 重現測試（第 6 章），所以不能把 173 個都當成通過的行為驗證。另外，`test_native.py` 有 47 個、`test_native_random.py` 有 1 個，`test_differential.py` 在 pytest 下展開為 34 個項目。以上是 `5bbbb72` 的 [CI](https://github.com/ryanovovo/ST-final-project/actions/runs/49781111848) 結果；回歸測試在一般的 job 中略過 2 個計時測試，由獨立的 `timing` job 執行。

| 版本 | Line + branch | 環境與口徑 |
|---|---:|---|
| v0.6.6（`70ea0c2`） | 93.06% | macOS |
| v0.6.6（`28748d8`） | 92.18% 或 93.02% | Linux；取決於 worker 的資料是否遺失 |
| `aeb1b22`，補測試前 | 92.53% | Linux CI；屬於 worker 資料遺失的情況 |
| `409234e`，第 2 週補測試後 | 94.93% | Linux CI |
| `5bbbb72`，目前 | **95.78%** | Linux CI；包含另外執行的 `test_native.py` |

全部使用 [`benchmarks/coverage.cfg`](../benchmarks/coverage.cfg)，不排除任何程式碼行。各列的程式碼量與執行的測試並不相同（statement 從 1,684 增加到 1,911），所以這張表只能看趨勢，不能把差距全部歸給某一批測試。基準的細節在[覆蓋率報告](../benchmarks/results/coverage-0.6.6.md)與[缺口分析](../benchmarks/results/coverage-gaps-0.6.6.md)。提案寫的「核心模組約 88%」沒有留下量測口徑，與上表不能比較，本文以 repo 內可重現的基準為準。

### 4.2 Mutation score

覆蓋率只說明程式有沒有執行到。`_process_orders` 在基準版本只有一個分支沒有覆蓋，但 271 個 mutant 中有 60 個存活，也就是改壞之後沒有任何測試失敗。因此我們用 mutmut 對 Python 的 broker 範圍量測 mutation score，四次的分母都是 671。

| 時間點 | Mutation score | 存活 | 沒有測試涵蓋 |
|---|---:|---:|---:|
| 補測試前（`107121a`，引擎範圍與 v0.6.6 相同） | 74.66%（501 / 671） | 127 | 43 |
| 第 2 週補測試後（PR #54、#55、#56） | 77.20%（518 / 671） | 110 | 43 |
| 第 5 週（`0a26035`） | 77.35%（519 / 671） | 109 | 43 |
| 補齊等價類別與邊界後（[PR #97](https://github.com/ryanovovo/ST-final-project/pull/97)，合併為 `0c6c7d1`） | **90.01%（604 / 671）** | 24 | 43 |

前三列記錄在 [mutation-0.6.6.md](../benchmarks/results/mutation-0.6.6.md)。**最後一列來自 PR #97 作者的量測，記在 PR 說明與 commit 訊息，沒有提交到 `benchmarks/results/`**；該 PR 的 reviewer 核准時也說明沒有重跑完整的量測。定稿前應補上結果檔或重跑一次。

這組數字說明，測試的數量不等於強度。第 3、4 週新增的測試多半在記錄例外、已知 bug 與最佳化參數，只多殺死 1 個引擎範圍的 mutant。PR #97 針對第 3.2、3.3 節找出的類別與邊界寫了 29 個測試，則多殺死 85 個。依作者的分類，剩下存活的 24 個是等價 mutant（15 個）與正常使用時不會觸發的內部檢查（9 個）；沒有測試涵蓋的 43 個全部在 `__repr__`。

量測有一個限制：mutmut 不會改動帶有 decorator 的函式，所以 `Position.size`、`_Broker.equity` 等 property 不在分數內，這些值改由差分測試檢查。

### 4.3 持續整合

每個送到 `master` 的 PR 都會執行 CI，其中四項是 required check：`lint`、`coverage`（門檻 92%）、`build (3.12, false)` 與 `differential`。`differential` 在 #47 驗收通過後，由 repo owner 於 2026-12-15 加入，之後只要兩個引擎的比對失敗，PR 就不能合併。另有 `native-build` 檢查 Rust 的格式、lint 與單元測試，`fuzz-smoke` 執行 20 秒的 fuzzing；這兩項不是 required check。

## 5. 差分測試

### 5.1 設計

差分測試讓兩個引擎使用相同的行情、策略與設定，再比較結果。規格在 [differential-testing.md](differential-testing.md)，有四個要點：

- **離散行為必須完全一致。** 成交的 bar、順序、數量與訂單狀態都不套用誤差容忍。例如成交數量差 1 單位，即使是浮點誤差造成的，也算不一致。
- **浮點數依欄位設定容忍值。** 價格是相對 1e-12、絕對 1e-9；現金、equity 與損益是相對 1e-9、絕對 1e-6。
- **不只比最終結果。** 驗收案例在每根 K 棒、策略動作之前，記錄現金、equity、可用保證金、待處理訂單與未平倉交易。最終損益相同，不代表策略中途看到的狀態相同。
- **例外與警告也是行為。** 比對類型、發生的階段與 bar。警告另外在「視為錯誤」的設定下比對，因為這時回測會在撮合途中中止。

不支援的功能也有明確規則：只有超出承諾範圍、而且 Rust 實際丟出 `UnsupportedEngineFeatureError` 時，才記為「不支援」。它不算通過，也不能用 skip 帶過。

### 5.2 輸入從哪裡來

| 來源 | 作用 | 限制 |
|---|---|---|
| 固定對照（`test_native.py`） | 精確重現高風險邊界，例如剛好碰到 High 與差一個 ULP | 只涵蓋有人想到的情境 |
| 設定矩陣（`test_issue47_acceptance.py`） | 有系統地組合方向、手續費、保證金、hedging 等設定 | 每個維度只取有限的代表值 |
| Hypothesis | 產生行情與下單，失敗時縮小案例 | 很難剛好抽到價格相等的情況 |
| 隨機策略（`test_native_random.py`） | 混合下單、撤單、部分平倉與修改 SL／TP；每個案例編號可單獨重放 | 不產生 stop-limit |

隨機策略的測試會檢查整批案例是否真的走到空單、保證金不足、部分平倉與破產，避免「跑了很多次，但都沒有碰到重點」。PR #104 的來源 `ec2d0d9` 在本機跑了 3,000 組，沒有不一致；其中 2,600 組有空單、2,373 組有保證金警告、2,196 組有部分平倉、528 組破產，同一組可以屬於多類。CI 每次執行 200 組。

### 5.3 驗收結果

正式驗收（#47）由 [PR #108](https://github.com/ryanovovo/ST-final-project/pull/108) 提交並合併為 `997716d`，經林悦揚 review 核准。清單中的每一列都有固定 ID 與唯一的分類：

| 範圍 | 列數 | 一致 | 已知差異 | 不支援 | 不一致或失敗 |
|---|---:|---:|---:|---:|---:|
| #44 市價單與基本帳務 | 71 | 71 | 0 | 0 | 0 |
| #45 條件單與 SL／TP | 63 | 63 | 0 | 0 | 0 |
| #46 部位、保證金與破產 | 82 | 82 | 0 | 0 | 0 |
| #23 例外與異常輸入 | 8 | 7 | 1 | 0 | 0 |
| 明確不支援的功能 | 6 | 0 | 0 | 6 | 0 |
| 框架靈敏度 | 1 | — | — | — | 0（偵測到改壞的引擎） |
| **合計** | **231** | **223** | **1** | **6** | **0** |

所以正確的說法是：**231 列中有 223 列一致，其餘 8 列各有明確的分類，沒有非預期的不一致**，不能寫成「231 項全部一致」。`master` 的 `5bbbb72` 在 CI 產生的驗收報告（乾淨的原始碼）得到相同的統計。列數與其他單位也要分開：固定案例群組內的 158 個 subtest，以及每批 32 組的 Hypothesis 案例，都沒有加進 231。

分類與重現方式在[驗收文件](issue-47-differential-validation.md)。原版的十項不直覺行為也各自對應到至少一個雙引擎案例。

### 5.4 測試抓得到錯嗎

「沒有不一致」也可能只是測試太弱，所以我們另外檢查測試的靈敏度。

第一，驗收清單中有一列會真的改壞 Python 引擎的成交單位，比對器必須回報差異。

第二，我們用 cargo-mutants 產生 Rust broker 的 mutant，再看雙引擎的測試能不能抓到。下表量的是**舊的來源版本 `0a26035`，不是目前的 `master`**：

| 測試 | 抓到的 mutant（分母為可編譯的 583 個） |
|---|---:|
| 當時 `master` 的差分測試 | 3.4%（20） |
| 加入六種下單策略後的差分測試（PR #86 的 `9afc825`） | 82.5%（481） |
| 差分測試加上 `test_native.py` | **95.5%（557）** |

這次量測指出兩組真正的缺口：SL／TP 剛好等於當根 High／Low（5 個），以及保證金剛好足夠（9 個）。PR #91 隨後補上固定案例，例如 `test_margin_capacity_accepts_equality_and_rejects_one_unit_over`。但是 `0a26035` 還沒有第三批功能，之後 Rust 原始碼有大幅變動，而 cargo-mutants **沒有重跑**。95.5% 因此只能當作歷史證據，不能說是目前引擎的分數。細節在 [cargo-mutants 報告](../benchmarks/results/cargo-mutants-0a26035.md)。

第三，cargo-fuzz 以一個獨立的帳務模型檢查 Rust broker 的 FIFO、手續費、現金與 equity 等不變量。首次開啟 AddressSanitizer 的執行在 61 秒內跑了 124,262 個輸入（#42），沒有發現問題。這個 fuzz target 只產生市價單與平倉，不涵蓋條件單。

### 5.5 找到的不一致與處理

| 發現 | 怎麼找到的 | 處理 |
|---|---|---|
| `float32` 的 High／Low 觸價結果不同：Python 以 `float32` 精度比較，Rust 先轉成 `f64`，邊界上會一邊成交、一邊不成交 | PR #74 的 review | Rust 明確拒絕較窄的浮點欄位。這是縮小支援範圍，不是解決等價性 |
| 價格參數為 `0` 時，Python 的 `order.stop` 等屬性讀到 `0`，Rust 讀到 `0.0` | PR #74 的 review | PR #90 修正，保留 Python 的純量型別 |
| FIFO 縮小交易後，SL／TP 單的 `Order.size` 在 Python 是 `20`，Rust 是 `20.0` | 隨機策略的逐根型別比對（case 294） | PR #104 修正，並移除測試中把大小轉成 `float` 的寬鬆處理 |
| `python -O` 下 `size=2.5`：Python 略過 `assert` 而成交 2 單位，Rust 丟 `ValueError` | #23 的例外基準 | 引擎負責人與 repo owner 接受為已知差異，原始的不一致保留在報告中 |
| 負 spread 的兩列驗收第一次執行失敗 | 驗收清單 | 兩個引擎其實一致，是該列的斷言寫錯；修正斷言，並把「引擎不一致」與「檢查失敗」分成兩種分類 |

第三項最能說明逐根比對的價值。兩個值相等，成交、交易紀錄與統計也都相同，只看最終結果永遠不會發現；但策略程式讀得到這個型別差異，所以仍屬於公開行為。最後一項則提醒我們，測試失敗也可能是測試本身有錯，要先分類再修改。

## 6. 原版的 bug 與上游 PR

審查原始碼時，我們找到 13 個 v0.6.6 的 bug（#14–#22、#35–#38）。它們都在 broker 之外，屬於兩個引擎共用的 Python 程式，所以不會造成差分不一致。

修太多會讓 oracle 偏離 v0.6.6，也會占用驗證的時間，因此我們只修正其中 3 個，其餘 10 個以 27 個 `expectedFailure` 測試記錄「修正後應有的行為」。日後有人修好時，測試會變成 unexpected success 並提醒移除標記。

| Issue | 問題 | 處理 |
|---|---|---|
| #15 | `resample_apply` 在日內資料用 `W`、`ME`、`QE` 時提前揭露未來資料，小時資料上提前 23 根 | 已修正（PR #83）；上游 PR 尚未送出，由 [#87](https://github.com/ryanovovo/ST-final-project/issues/87) 追蹤 |
| #21 | pandas 3 移除 `Index.is_numeric`，非 datetime index 會崩潰 | 已修正（PR #57）；上游 [PR #1447](https://github.com/kernc/backtesting.py/pull/1447) |
| #22 | 有交易但沒有回撤時，`plot()` 崩潰 | 已修正（PR #71）；上游 [PR #1446](https://github.com/kernc/backtesting.py/pull/1446) |
| #14 | 放在 list 或 dict 的指標洩漏未來資料 | 重現測試 |
| #16 | 非標準週期的年化報酬錯誤 | 重現測試 |
| #17 | `crossover` 漏掉經過相等點的穿越 | 重現測試 |
| #18 | `optimize` 的搜尋語意不一致 | 重現測試 |
| #19 | `optimize` 平行化的 pickle 失敗與 shared memory 重複配置 | 重現測試；重複配置只記錄在 issue |
| #20 | `random_ohlc_data` 與 `FractionalBacktest` 的資料處理錯誤 | 重現測試 |
| #35 | 字串類指標指派給屬性時崩潰 | 重現測試 |
| #36 | `TrailingStrategy` 的 ATR 用未來資料補值，且可能算出負的 SL | 重現測試 |
| #37 | `resample_apply` 在呼叫堆疊太淺或傳入 `partial` 時崩潰 | 重現測試 |
| #38 | `lib.compute_stats` 在進場那一根就計入整筆損益 | 重現測試 |

兩個上游 PR 都在 2026-11-21 送出。截至 2026-12-17，兩者仍是 open，沒有維護者的留言或 review，所以只能說「已送出」，不能說被上游接受。#1447 之前已有兩個處理同一崩潰的 PR（#1410、#1435），我們在說明中列出差異，並表示維護者若偏好較小的修改，可以關閉我們的 PR。

## 7. 效能評估

> 本章是 #50 的摘要，完整的方法、表格與限制見[效能分析](https://github.com/ryanovovo/ST-final-project/blob/53e778a/benchmarks/results/issue-50-analysis.md)（PR #109）。端到端與跨語言成本在不同的機器上量測，絕對時間不能互相比較。

### 7.1 方法

資料來自 [Python](../benchmarks/results/python-0.6.6-59-g5fed0c5-20261211T054043Z.json) 與 [Rust](../benchmarks/results/rust-0.6.6-59-g5fed0c5-20261211T054933Z.json) 兩份結果（PR #105）。兩者都在同一台機器、同一個 commit `5fed0c5`、乾淨的 tracked files 上執行：WSL2、x86_64、20 個邏輯核心、Python 3.12.14。從該 commit 到目前的 `master`，兩個引擎的原始碼都沒有變動。

三種工作負載分別代表不同的負擔：`noop` 不下單，量測迴圈本身；`sma_cross` 是偶爾下市價單的均線策略；`bracket_orders` 每 5 根掛兩張帶 SL／TP 的單，同時有大量掛單與持倉。每組在獨立子程序執行 5 次，取總時間與 RSS 增量的中位數。階段時間來自另外一次插樁執行，所以各階段相加不會剛好等於總時間。9 組的交易數與最終資金在兩個引擎完全相同。

### 7.2 結果

總時間與記憶體（5 次的中位數）：

| 工作負載 | K 棒數 | Python (s) | Rust (s) | 加速 | Python RSS (MiB) | Rust RSS (MiB) | RSS 比 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `noop` | 10,000 | 0.020 | 0.013 | 1.57× | 1.7 | 2.6 | 1.51× |
| `noop` | 100,000 | 0.139 | 0.059 | 2.36× | 8.4 | 19.4 | 2.32× |
| `noop` | 1,000,000 | 1.442 | 0.627 | 2.30× | 70.2 | 191.6 | 2.73× |
| `sma_cross` | 10,000 | 0.051 | 0.036 | 1.44× | 2.3 | 3.4 | 1.51× |
| `sma_cross` | 100,000 | 0.419 | 0.263 | 1.59× | 13.8 | 21.8 | 1.58× |
| `sma_cross` | 1,000,000 | 4.120 | 2.642 | 1.56× | 125.3 | 207.0 | 1.65× |
| `bracket_orders` | 10,000 | 1.103 | 0.593 | 1.86× | 3.4 | 5.1 | 1.50× |
| `bracket_orders` | 100,000 | 14.963 | 7.391 | 2.02× | 34.2 | 50.5 | 1.47× |
| `bracket_orders` | 1,000,000 | 141.973 | 72.035 | 1.97× | 349.6 | 509.8 | 1.46× |

階段時間（單次插樁執行）。「Rust／Python」大於 1 表示 Rust 較慢：

| 工作負載 | K 棒數 | engine Python (s) | engine Rust (s) | engine 加速 | strategy Python (s) | strategy Rust (s) | strategy Rust／Python |
|---|---:|---:|---:|---:|---:|---:|---:|
| `noop` | 10,000 | 0.014 | 0.006 | 2.40× | 0.001 | 0.001 | 0.98× |
| `noop` | 100,000 | 0.128 | 0.048 | 2.68× | 0.006 | 0.006 | 0.98× |
| `noop` | 1,000,000 | 1.286 | 0.465 | 2.77× | 0.062 | 0.059 | 0.95× |
| `sma_cross` | 10,000 | 0.031 | 0.013 | 2.30× | 0.010 | 0.011 | 1.18× |
| `sma_cross` | 100,000 | 0.298 | 0.121 | 2.46× | 0.095 | 0.109 | 1.14× |
| `sma_cross` | 1,000,000 | 2.987 | 1.231 | 2.43× | 0.956 | 1.072 | 1.12× |
| `bracket_orders` | 10,000 | 1.040 | 0.049 | 21.25× | 0.028 | 0.514 | 18.19× |
| `bracket_orders` | 100,000 | 14.423 | 0.661 | 21.82× | 0.336 | 6.471 | 19.25× |
| `bracket_orders` | 1,000,000 | 137.108 | 6.371 | 21.52× | 3.230 | 62.828 | 19.45× |

### 7.3 為什麼引擎快 21 倍，總時間只快 2 倍

`noop` 與 `sma_cross` 的情況比較單純。策略與統計的時間在兩個引擎差不多，所以引擎階段的加速會被這些共同成本稀釋。引擎階段本身也只快 2.3 到 2.8 倍；這個階段包含留在 Python 的逐根迴圈。

`bracket_orders` 則不是稀釋。100 萬根時，引擎階段從 137.1 秒降到 6.4 秒，省下約 131 秒；但策略階段從 3.2 秒增加到 62.8 秒，多出約 60 秒。**成本從引擎階段移到了策略階段**，抵銷了將近一半的節省。如果策略階段維持 3.2 秒，Rust 的各階段相加會是約 11.7 秒，相對於 Python 的 142.6 秒約為 12 倍；這是用同一份資料做的假設推算，不是量測結果。

原因在代理物件。廖友綸在 [PR #109 的 review](https://github.com/ryanovovo/ST-final-project/pull/109#pullrequestreview-6345815143) 中，以 `997716d` 的 Rust 引擎執行 1 萬根 `bracket_orders` 並用 cProfile 分析：`_RustBroker._order` 與 `_RustOrder.__init__` 都被呼叫 356,940 次，次數完全相同，代表每次取用訂單都重新建立代理物件。快取使用 `WeakValueDictionary`，策略讀完 `self.orders` 後沒有保留這些物件，它們就被回收，下次查詢再次落空。這個策略每次動作都會列出全部掛單，平均約重建 178 個代理物件，每個都要跨語言查詢。

PR #109 接著用兩種方式驗證這個原因（i5-11300H、release 建置、每個引擎與每次重複使用獨立子程序，3 次的中位數）。第一，把 `next()` 拆成各種呼叫分別計時。100 萬根時，Rust 多出的時間有 82.0% 來自讀取訂單清單、10.5% 來自釋放代理物件，`is_contingent` 占 6.1%，下單只占 1.6%。第二，在量測腳本中讓代理物件不被回收，比較總執行時間：

| K 棒數 | Python (s) | Rust (s) | 加速 | Rust，保留代理物件 (s) | 加速 |
|---:|---:|---:|---:|---:|---:|
| 10,000 | 3.39 | 1.76 | 1.93× | 0.47 | 7.29× |
| 100,000 | 46.28 | 22.24 | 2.08× | 5.35 | 8.64× |
| 1,000,000 | 446.09 | 219.06 | 2.04× | 53.30 | 8.37× |

三種設定的交易數與最終資金都相同，`next()` 多出的時間在 100 萬根時減少 88%，所以重建代理物件確實是主因。「保留代理物件」**只是實驗，不是引擎的功能**：它不會釋放記憶體，也沒有跑過差分測試。

解讀 21.5 倍時還要注意量測工具的歸類方式。`run_baseline.py` 從策略階段扣除的只有 Python 引擎的 `new_order`，Rust 引擎的下單時間仍留在策略階段；引擎階段則包含 Python 迴圈。因此 21.5 倍是**階段時間的比值**，不是單獨的 Rust 核心對 Python 核心的加速。總時間的 1.97 倍不受歸類影響，是使用者實際感受到的倍率。

這也修正了第 2.2 節的估計。Amdahl 模型假設其餘成本固定，但移植增加了跨語言的新成本，所以實測總加速遠低於模型上限。

### 7.4 記憶體

Rust 引擎的 RSS 增量在 9 組都較高，為 Python 的 1.46 到 2.73 倍。**原因尚未確認。** 一個未經量測的推測是，建立 broker 時把四欄行情轉成 Python list 再傳給 Rust，造成暫時的記憶體高峰。RSS 是程序的高水位，無法直接拆分來源，需要 heap profiler 才能判斷。

### 7.5 不同機器的比較與限制

PR #109 列出三台機器的 Python 基準。以 100 萬根的 `bracket_orders` 為例，macOS arm64 是 103.9 秒、i5-12500H 是 166.2 秒、產生第 7.2 節數據的機器是 142.0 秒。硬體、系統與程式版本都不同，差異不能歸因於程式。

- **端到端數據的建置方式沒有記錄。** 第 7.2 節的 JSON 沒有記錄 CPU 型號、機器是否閒置，以及原生模組是否為 release 建置。另一台機器以確認過的 release 版量測，`bracket_orders` 的加速是 1.93 到 2.08 倍，與第 7.2 節的 1.86 到 2.02 倍相近，但不能取代原機器上的確認。
- **跨語言成本只在一台筆電上量測**，而且沒有完全閒置。單一屬性讀取的變異係數是 5 到 21%，只適合看量級。

## 8. 延後項目、已知差異與限制

### 8.1 延後項目

- 把逐根迴圈移到 Rust
- callable commission
- 零拷貝的資料傳遞
- 直接 pickle 回測結果（`optimize()` 的 grid 搜尋不受影響）

這些項目若要實作，都必須一併補上差分測試。從第 7.3 節來看，下一步最值得做的是避免重建代理物件。實驗顯示 `bracket_orders` 可以從約 2 倍提高到約 8 倍，但正式的作法必須在訂單離開佇列時清除快取，並重新通過差分驗收。

### 8.2 已知差異與不支援的輸入

- `python -O` 下的非整數單位，見第 5.5 節。一般模式下兩個引擎都丟出 `AssertionError`。
- 驗收清單中明確拒絕的六種情況：callable commission、`float32` 的 Open、`float32` 的 High、以非正價格交易、超過 2⁵³ 單位的訂單，以及結果 pickle。
- 例外訊息的文字不在差分規格內，例如同一個錯誤中的 `-5` 與 `-5.0`。
- 直接存取 broker 私有欄位，或在 `next()` 中修改行情的策略不在支援範圍。

### 8.3 證據的限制

- **差分測試不是證明。** 231 列是有限的代表案例。兩個引擎若以相同方式出錯，或差異落在沒有觀察的狀態，差分測試也不會發現。
- **產生案例沒有涵蓋 SL／TP 觸發。** 驗收矩陣的 `45.hypothesis` 把 SL／TP 設在 80／120，但產生的價格只落在 82 到 118，所以只驗證了帶 SL／TP 的進場。觸發行為由固定案例比對。
- **Oracle 不等於正確。** 我們驗證的是「與 v0.6.6 相同」，包含它的缺陷。
- **Rust 的 mutation score 已經過時。** 95.5% 屬於 `0a26035`，第三批功能合併後沒有重新量測。
- **大量掛單的複雜度沒有改善。** Rust 的佇列仍使用線性查找與移除，掛單很多時可能是 O(n²)，與原版相同。
- **原生模組的 CI 只在 Linux 執行。** 其他平台沒有持續驗證。

## 9. 結論

本專題完成了承諾範圍內的 broker 移植，並為它建立了一組可以重現的證據。回到第 1.2 節的三個問題：

1. **Oracle 可靠嗎？** 補上等價類別與邊界後，Python 引擎範圍的 mutation score 從 74.66% 提高到 90.01%（PR #97 作者的量測，結果檔待補）。測試數的增加本身沒有帶來這個改善，針對邊界寫的斷言才有。
2. **兩個引擎一致嗎？** 驗收清單的 231 列中，223 列一致，1 列是已接受的已知差異，6 列明確不支援，1 列確認框架的靈敏度，沒有非預期的不一致。這項檢查現在是合併的必要條件。
3. **測試抓得到錯嗎？** 在 `0a26035` 上抓到 95.5% 的 Rust mutant，沒抓到的部分指出了之後補上的邊界案例。隨機測試也實際找到一個只看最終結果不會發現的型別差異。

「證明」在這裡的意思是：清楚劃定承諾範圍、說明每種手段能與不能發現什麼、檢查測試本身的靈敏度，並如實保留差異。沒有任何一種手段能單獨支撐結論。

效能的結果比預期複雜。Rust 讓撮合階段大幅變快，但保留 Python 策略介面帶來了新的跨語言成本，總時間約快 1.4 到 2.4 倍，記憶體用量則較高。實驗也指出，這個成本大多可以避免。這說明移植核心之外，介面的設計同樣決定了使用者得到的加速。

## 10. 工作分配

下表的職責來自提案第 3 節，實際產出依 issue 與已合併的 PR 整理（到 PR #110 為止），**內容待各組員確認**。

| 組員 | 提案的職責 | 主要產出 |
|---|---|---|
| 廖友綸（@ryanovovo） | 測試與品質保證 | CI 與覆蓋率（PR #1、#3、#4、#33、#34、#80、#92、#95、#99、#107）；架構文件（PR #13）；單元、邊界與重現測試（PR #54–#56、#69、#70、#79、#82、#97）；mutation testing（PR #58、#96、#98）；bug 修正與上游 PR（PR #57、#71、#83）；隨機策略測試（PR #103）；效能基準工具與結果（PR #2、#105）；Test Strategy Document 初稿（PR #72、#106）；進度報告（PR #110） |
| 曾紹幃（@fakraze） | 原生引擎開發 | Profiling（PR #60）；例外相容性基準（PR #62）；建置流程與三批 Rust 引擎（PR #61、#63、#64、#74、#91）；fuzzing 與純 Rust 測試（PR #73、#90）；`Order.size` 型別修正（PR #104）；正式驗收矩陣（PR #108）；移除上游追蹤碼（PR #94）；原生引擎的證據文件（PR #93、#102）；跨語言成本的量測與分析（PR #109） |
| 林悦揚（@yangerder） | 差分測試與效能評估 | 差分測試語意與規格（PR #59、#65、#100）；Hypothesis 差分框架與失敗重放（PR #66、#85、#101）；Rust 下單的一致性測試（PR #86）；記憶體量測修正（PR #84）；第二台機器的基準量測（#9）；#47 的驗收 review；最終效能評估（PR #109） |

與提案相比，有三處分工變動。原本分給三人的 bug 重現工作，在 #52 調整後集中由廖友綸負責；#47 由林悦揚負責，最後的驗收矩陣由曾紹幃在 PR #108 補齊，再由林悦揚 review 核准。#50 由林悦揚負責並完成第二台機器的基準與第一版分析，依 review 重做的跨語言成本量測與分析由曾紹幃在同一個 PR 補上。報告由廖友綸負責彙整，三位組員都要 review 後才定稿。

## 參考資料

### 工具與上游專案

1. [Backtesting.py GitHub Repository](https://github.com/kernc/backtesting.py)
2. [Backtesting.py Documentation](https://kernc.github.io/backtesting.py/)
3. [pytest Documentation](https://docs.pytest.org/)
4. [Coverage.py Documentation](https://coverage.readthedocs.io/)
5. [mutmut Documentation](https://mutmut.readthedocs.io/)
6. [PyO3 User Guide](https://pyo3.rs/)
7. [Maturin User Guide](https://www.maturin.rs/)
8. [Hypothesis Documentation](https://hypothesis.readthedocs.io/)
9. [Rust Fuzz Book: cargo-fuzz](https://rust-fuzz.github.io/book/cargo-fuzz.html)
10. [cargo-mutants Documentation](https://mutants.rs/)
11. [GitHub Actions Documentation](https://docs.github.com/actions)

### 專題文件

- [架構檢視](architecture.md)
- [Test Strategy Document](test-strategy.md)
- [差分測試規格](differential-testing.md)
- [#47 驗收矩陣與結果](issue-47-differential-validation.md)
- [原生引擎的證據與版本對照](native-engine-evidence.md)
- [Rust 引擎的支援範圍與重現指令](../rust/README.md)
- [覆蓋率基準](../benchmarks/results/coverage-0.6.6.md)、[覆蓋率缺口分析](../benchmarks/results/coverage-gaps-0.6.6.md)
- [Python 引擎的 mutation testing](../benchmarks/results/mutation-0.6.6.md)、[Rust 引擎的 cargo-mutants](../benchmarks/results/cargo-mutants-0a26035.md)
- [Broker 的 profiling 分析](../benchmarks/results/issue-12-analysis.md)
