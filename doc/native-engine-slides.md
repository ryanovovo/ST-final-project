# 原生引擎簡報：投影片內容與講稿

整理日期：2026-12-10；2026-12-17 更新 #47 與 #50 狀態（Asia/Taipei）。這是 @fakraze 提供給 [#43](https://github.com/ryanovovo/ST-final-project/issues/43)／[#51](https://github.com/ryanovovo/ST-final-project/issues/51) 的原生引擎段落，建議約 7–9 分鐘。每頁的「畫面」可直接轉為投影片，「講稿」供口頭說明。完整來源與歷史數字見[原生引擎報告材料](native-engine-evidence.md)；全組差分結果見[驗收文件](issue-47-differential-validation.md)，效能評估見 [#50 分析](https://github.com/ryanovovo/ST-final-project/blob/53e778a/benchmarks/results/issue-50-analysis.md)，最終簡報另由負責人彙整。

## 1. 目標：證明 broker 移植沒有改變行為（約 45 秒）

**畫面**

- Oracle：backtesting.py v0.6.6 的實際撮合與帳務行為。
- Rust 接手 broker；Python 保留策略、逐根迴圈、資料與績效統計。
- 成交順序、bar、公開物件型別須符合契約；數值依差分規格比較。

**講稿**：我們優先回答「同一份行情與策略是否產生同樣的可觀察結果」。原版看似不合理的行為也不能在移植時順手修改；任何接受差異都要有紀錄。這讓測試有明確 oracle，而不是只看程式能否跑完。

**來源**：[roadmap #52](https://github.com/ryanovovo/ST-final-project/issues/52)、[架構第 6、7 節](architecture.md)、[差分規格](differential-testing.md)。

## 2. 為何先移植 broker（約 60 秒）

**畫面**

| Python 工作負載：100,000 bars | 未插樁時間中位數 | Broker self-time | 固定其餘成本的模型上限 |
|---|---:|---:|---:|
| SMA crossover | 1.181 s | 39.28% | 1.65× |
| Bracket orders | 52.311 s | 94.35% | 17.69× |

**講稿**：來源是 Python 提交 `7409ee5` 的指定機器量測。exclusive/self time 避免遞迴撮合被重複計算；未插樁時間與 profiler 時間分開。Broker 在 bracket workload 的占比較高，因此適合優先移植。最右欄是假設其餘成本固定的 Amdahl 上限，不能拿來宣稱 Rust 已達這個加速倍率。

**來源**：[#12 分析與重現方式](../benchmarks/results/issue-12-analysis.md)。雙引擎的三種資料量、時間與 RSS 比較見 [#50 分析](https://github.com/ryanovovo/ST-final-project/blob/53e778a/benchmarks/results/issue-50-analysis.md)。

## 3. 介面保留，broker 分三批移植（約 60 秒）

**畫面**

```text
Python Backtest.run：每根 bar 先 broker.next()，再 strategy.next()
  ├─ 策略、指標、資料切片、結果統計：保留 Python
  └─ Python _RustBroker／Order、Trade、Position 代理
       └─ PyO3 → Rust broker：撮合、部位、資金
```

| 批次 | 範圍 | 已合併來源 |
|---|---|---|
| #44 | 市價、FIFO 整筆沖銷、cash／equity、spread／commission | #64 |
| #45 | limit／stop／stop-limit、SL/TP、取消／替換、同根重跑 | #74 → `3748cf9` |
| #46 | 比例下單、部分平倉、margin、hedging、exclusive、trade-on-close、破產 | #91 → `8d91d46` |

**講稿**：這樣每一批都有可獨立驗證的範圍。Python 策略讀取的是代理的公開介面，Rust 核心保存狀態；只比最終績效還不夠，因為策略會在每根 bar 讀取訂單與部位。Callable commission、移動 bar loop、zero-copy、結果 pickle 仍屬延後項目。

**來源**：[架構](architecture.md)、[Rust 支援範圍](../rust/README.md)、[#91 合併來源](https://github.com/ryanovovo/ST-final-project/commit/8d91d46c42bc3d15db13a130277d58b54605d806)。

## 4. 用類別與邊界選出高風險案例（約 90 秒）

**畫面**

| TSD 要素 | 本專題案例 | 固定測試入口 |
|---|---|---|
| 等價類別 | 多空、整數／比例 size、替換與縮量中的 SL/TP | `test_contingent_order_size_types_follow_resizing_but_not_replacement` |
| 邊界值 | High/Low 精確相等與外側一 ULP | `test_same_bar_brackets_include_exact_high_low_boundaries` |
| 邊界值 | margin 恰可買進與超出一單位，含槓桿／固定費用 | `test_margin_capacity_accepts_equality_and_rejects_one_unit_over` |
| 風險評估 | stop/limit 進場那根的 SL/TP，重跑或 warning | `test_conditional_entry_bracket_boundary_reprocessing_and_warning` |

**講稿**：風險不是「這行有沒有執行到」，而是改錯比較條件時能不能被抓到。#91 新增的三個邊界方法共有 40 個子案例，分別斷言 bar、價格、warning、queue 與資金；指定 trigger、margin 與六個條件進場 predicate mutation 都能被偵測。另有 warning callback 讀取及取消 queue 的測試，避免最終結果相同卻漏掉中途狀態。

**來源**：[TSD](test-strategy.md)、[`8542057` 的固定對照測試](https://github.com/ryanovovo/ST-final-project/blob/8542057e686129b53246c6bed9bb053a56839a03/backtesting/test/test_native.py)、[#91 驗證摘要](https://github.com/ryanovovo/ST-final-project/pull/91#issuecomment-7509229276)。上述是指定回歸的偵測證據，沒有重新量測完整 mutation score。

## 5. 實際找到的差異：20 與 20.0（約 90 秒）

**畫面**

1. 整數反向單透過 FIFO 縮小既有交易。
2. Python 的既有 SL/TP `Order.size` 跟隨 trade 成為 `int`；Rust 原先一律回傳 `float`。
3. `float(o.size)` 會抹掉這項公開介面差異。
4. #104 保存型別 metadata，並讓隨機測試直接比較 `o.size`。

**講稿**：值相等不代表策略看到的行為相同。固定案例逐次觀察縮量、替換、部分平倉與舊 proxy，Python 和 Rust 都要符合相同的手寫預期值。把 getter 刻意改回 always-float 後，隨機 case 294 會報出 `20 != 20.0 (type)`，確認測試會抓到原問題。

**結果卡**：#104 最終提交 `ec2d0d9` 的 fresh release 驗證為 **44 項 native/random、6 項 Rust、嚴格型別 3,000 組零不一致**；[最終提交 CI](https://github.com/ryanovovo/ST-final-project/actions/runs/48504228823) 成功，12/10 合併為 [`8542057`](https://github.com/ryanovovo/ST-final-project/commit/8542057e686129b53246c6bed9bb053a56839a03)，[合併後 master CI](https://github.com/ryanovovo/ST-final-project/actions/runs/48522875636) 也成功。

**來源**：[#91 差異重現](https://github.com/ryanovovo/ST-final-project/pull/91#issuecomment-7509949408)、[#104 修正及驗證](https://github.com/ryanovovo/ST-final-project/pull/104#issuecomment-7579896389)。

## 6. 不同測試提供不同證據（約 75 秒）

**畫面**

| 手段 | 已有證據 | 解讀邊界 |
|---|---|---|
| 固定對照 | 已合併的訂單、帳務、callback、例外與型別案例 | 證明列出的固定情境 |
| 可重現隨機策略 | #103、#104：每個 case 編號決定輸入；CI 預設 200 組，本機另跑 3,000 組 | 不代表所有邊界或組合都被覆蓋 |
| 純 Rust 與固定 fuzz 重放 | #90：6 tests、4 個固定輸入、FIFO／close priority／opening order ID mutation | 模型包含市價與平倉，不生成條件單 |
| Fuzz campaign | #42 ASan：124,262 inputs／61 秒；#90 stable：168,038 inputs／31 秒 | stable `-s none` 沒有 sanitizer；兩次結果分開引用 |
| Mutation testing | #49 的指定來源量測；邊界與型別的選定 mutation probes | 不把新測試的 probe 改寫成歷史 score |

**講稿**：3,000 組的四種風險路徑統計為空單 2,600、margin warning 2,373、部分平倉 2,196、破產 528；同一案例可走多個路徑，這些數量不能相加當作測試總數。這批統計以 #103 產生器為準，不能與舊版未提交腳本的 seed 混用。

**來源**：[證據版本表](native-engine-evidence.md)、[Rust 重現指令](../rust/README.md)、[#49 指定來源報告](https://github.com/ryanovovo/ST-final-project/blob/82d03429c39594af5aa612481bd747a5474bdbe8/benchmarks/results/cargo-mutants-0a26035.md)。

## 7. 交付邊界與全組收尾（約 45 秒）

**畫面**

- 已交付：broker 三批實作、原生固定對照、純 Rust／fuzz、可重現隨機測試與型別修正。
- #47 驗收完成（#108 → `997716d`）：231 列 = 223 一致 + 1 已知差異（`python -O`）+ 6 明確不支援 + 1 框架靈敏度；0 不一致或失敗。
- `differential` 已於 12/15 設為 required check；#45、#46、#47、#88 已由 owner 關閉。
- #50 的量測與分析完成（PR #109，待複審）：總時間快 1.44–2.36 倍；`bracket_orders` 的成本移到重建 order proxy。
- 未完成：#43／#51 由全組 review 後定稿。

**講稿**：承諾範圍的正式驗收已經完成，231 列中 223 列一致，其餘 8 列各有明確分類，沒有非預期的不一致。這是有限案例的證據，不是對所有輸入的證明，也不能說成 231 項全部一致。之後每個 PR 都必須通過差分測試才能合併。加速倍率引用 #50 的分析，今天的原生引擎段落只涵蓋已記錄的來源與證據。

**來源**：[#47 驗收矩陣與結果](issue-47-differential-validation.md)、[#108](https://github.com/ryanovovo/ST-final-project/pull/108)、[#47 歷史交接](https://github.com/ryanovovo/ST-final-project/issues/47#issuecomment-7509222560)、[#52 截止日與分工](https://github.com/ryanovovo/ST-final-project/issues/52)。

## 彙整檢查清單

| 交付 | 負責與期限 | 需要補入全組報告的內容 |
|---|---|---|
| #47 正式差分驗收 | **已完成**：@yangerder 12/14 核准，12/15 合併為 `997716d`，@ryanovovo 同日設定 required check | 引用[驗收文件](issue-47-differential-validation.md)的分批結果、unsupported／已知差異、#23 例外及修正表 |
| #50 最終效能 | **量測與分析完成，待複審**（PR #109）：@yangerder，跨語言成本由 @fakraze 補上 | 1萬／10萬／100萬 bars 的時間、RSS、倍率與同機重現條件 |
| #43／#51 定稿 | 全組 review、@ryanovovo 彙整，12/20 | 測試補強與 mutation 結果、原版 bug／上游 PR、完整簡報與報告、全員 review |

本材料保留各次歷史量測口徑；沒有代替上述 issue 核取完成條件。
