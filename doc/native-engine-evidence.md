# 原生引擎：報告與簡報材料

整理日期：2026-12-10；2026-12-17 更新驗收狀態（Asia/Taipei）。供 [#43](https://github.com/ryanovovo/ST-final-project/issues/43) 與 [#51](https://github.com/ryanovovo/ST-final-project/issues/51) 彙整使用；只涵蓋 @fakraze 負責的架構、profiling、原生引擎與 fuzz 證據。正式差分驗收（#47）與最終效能評估（#50）已完成，全組 review 由 #43/#51 追蹤。

> **2026-12-17 狀態：** #47 的驗收矩陣由 [PR #108](https://github.com/ryanovovo/ST-final-project/pull/108) 於 2026-12-15 合併為 [`997716d`](https://github.com/ryanovovo/ST-final-project/commit/997716d309d0d8743999346d90e15fb55d03250c)。Repo owner 同日關閉 #45、#46、#47、#88，並把 `differential` 設為 `master` 的 required check（[結案紀錄](https://github.com/ryanovovo/ST-final-project/issues/47)）。驗收清單共 231 列：223 列一致、1 列已知差異（`python -O`）、6 列明確不支援、1 列框架靈敏度（偵測到改壞的引擎），0 列不一致或失敗；明細見[驗收文件](issue-47-differential-validation.md)。#50 的結果見[效能分析](https://github.com/ryanovovo/ST-final-project/blob/53e778a/benchmarks/results/issue-50-analysis.md)（PR #109）。
>
> 第 1 到 4 節的表格保留各來源版本當時的證據與限制，其中「不取代 #47 驗收」等說明是當時的口徑，不代表 #47 目前仍未完成。

## 1. 實作範圍與 oracle

依 [#52 roadmap](https://github.com/ryanovovo/ST-final-project/issues/52) 與 [architecture.md 第 6 節](architecture.md)，保留 Python 策略介面、逐根迴圈、資料處理與統計，只將 broker 的撮合、部位與帳務核心移入 Rust，透過 PyO3/maturin 整合。Python 的 order/trade/position 代理保留公開介面與 tag 身分。

Oracle 以 v0.6.6 的 Python 行為為準。原版在 exclusive 取消、破產平倉、FIFO 後 funding 檢查等地方的特殊行為，不能在 Rust 端自行改成直覺上較合理的結果。已知差異及明確不支援的功能必須另外記錄。

| 批次 | 範圍 | 已驗證的交付事實（2026-12-08） |
|---|---|---|
| #41、#53 | 原生建置、引擎切換與 noop equity | 已合併（#61、#63） |
| #44 | 整數市價單、FIFO 整筆沖銷、現金、spread、commission、代理物件 | 已合併（#64） |
| #42 | 共用純 Rust broker 與 cargo-fuzz | 已合併（#73） |
| #45 | limit、stop、stop-limit、SL/TP、取消與替換、同根重跑 | #74 已合併至 `3748cf9`；實作對照與正式 #47 驗收的證據分開記錄 |
| #89 | 純 Rust 單元測試、固定 fuzz 輸入重放、order ID 比對 | #90 `d7c77b6` 的 CI 通過，12/8 隊友核准同一 head 後已 squash 合併至 `1470bd5` |
| #46 | 比例下單、部分平倉、margin、hedging、exclusive orders、trade-on-close、破產 | #91 `2abd059` 於 12/8 通過 [CI](https://github.com/ryanovovo/ST-final-project/actions/runs/48008620482)，獲[同 head 隊友核准](https://github.com/ryanovovo/ST-final-project/pull/91#pullrequestreview-6236117068)後 squash 合併為 [`8d91d46`](https://github.com/ryanovovo/ST-final-project/commit/8d91d46c42bc3d15db13a130277d58b54605d806) |

## 2. 為什麼先移植 broker

[#12 profiling 報告](../benchmarks/results/issue-12-analysis.md) 使用互斥的 exclusive/self time 分類，避免把遞迴撮合、generator 與 builtin 的 cumulative time 重複相加。未插樁時間與 cProfile 時間分開記錄，每次核對完整交易、equity curve 與公開 stats 的 fingerprint。

| 工作負載（100,000 bars） | 未插樁時間中位數 | Broker self-time 占比 | 固定其餘成本的 Amdahl 模型上限 |
|---|---:|---:|---:|
| SMA crossover | 1.181 s | 39.28% | 1.65× |
| Bracket orders | 52.311 s | 94.35% | 17.69× |

這些是指定來源版本 `7409ee5`、指定機器上的 Python 剖析結果與模型估計，**不是 Rust 實測加速倍率**。SMA 的大量成本留在 Python；bracket 的撮合與部位查詢較集中於 broker。原始 JSON、10 份 `.prof` 與獨立 verifier 已保存在 `benchmarks/results/`，重現命令見原報告。三種資料量的雙引擎時間與 RSS 比較屬於 #50 的最終效能評估，不能由上述 profiling 推定。

## 3. 測試策略與具體例子

| 手段 | 本專題的具體證據 | 能支持的結論與限制 |
|---|---|---|
| 固定 Python/Rust 對照 | #74 的 26 項 native tests；stop-limit 悲觀判定、有／無同根重跑、SL/TP 排隊、warning callback 取消訂單 | 已測情境一致；不取代 #47 的完整驗收 |
| 等價類別與邊界 | 多／空、各訂單種類、比例／整數大小；觸發價剛好等於 high/low、margin 剛好不足、equity 歸零 | 類別與邊界詳列於 [TSD](test-strategy.md)；比例大小、保證金不足與破產已隨 #91 合併為 `8d91d46`；固定案例與 #47 正式差分範圍分開記錄 |
| Callback 與例外 | #74 的 warning handler 讀取 queue 並取消訂單；#91 的 funding warning 於訂單移除前回呼 Python | 需要驗證中途狀態與重入，不能只看最終 stats；一般 warning 與 warning-as-error 都需涵蓋 |
| 純 Rust 單元測試與固定重放 | #90 的 6 項 Rust tests、4 個提交的固定 fuzz 輸入，與 fuzz target 共用模型 | FIFO、close priority、opening order ID 的刻意修改能被偵測；這些結果只涵蓋模型定義的動作與不變量 |
| Fuzzing | #42 首次 ASan campaign：124,262 inputs／61 秒；#90 stable campaign：168,038 inputs／31 秒 | 未發現該次 campaign 的 sanitizer／assertion failure；stable `-s none` 沒有 sanitizer，兩者不可混稱 |

### 已找到或刻意驗證的問題

- **dtype 邊界差異**：NumPy 的 float32 high/low 與 Python float 比較可能保留較窄精度，Rust 先轉 f64 會改變是否觸價。#74 改為明確拒絕較窄浮點欄位，並補對照案例。這是縮小支援輸入契約，不能算作對 float32 的等價性證明。
- **測試強度**：固定 fuzz 輸入可抓出 FIFO 改為 LIFO、平倉單改排最後、opening order ID 錯誤。這些是選定 mutation 的 regression checks，不能當作 #49 的完整 cargo-mutants score。
- **價格為零的型別**：#90 補上代理重建後 `order.stop`／`order.sl` 保留 Python scalar 型別的 regression；值相等仍可能有型別差異。

## 4. 驗證證據的版本與口徑

| 證據 | 來源版本／連結 | 已記錄結果 |
|---|---|---|
| #45 本機及 CI | [#74](https://github.com/ryanovovo/ST-final-project/pull/74)，head `c92afa7`；[CI 46588890033](https://github.com/ryanovovo/ST-final-project/actions/runs/46588890033) | 26 native tests、5 個外部 oracle 固定案例；整合 #86 `9afc825` 後 22 passed／0 skipped；CI 通過；隊友在相同 head 核准後合併 |
| #89 原始提交 | [#90](https://github.com/ryanovovo/ST-final-project/pull/90)，`ed402b0` | 6 Rust、27 native tests；stable fuzz 168,038 inputs／31 秒；重放與刻意修改檢查通過 |
| #46 原始提交 | [#91](https://github.com/ryanovovo/ST-final-project/pull/91)，`86a8c13` | 6 Rust、38 native tests；128 組 upstream v0.6.6 action streams；stable fuzz 131,398 inputs／16 秒 |
| #46 三個 workload smoke | #91 上述來源提交，各 10,000 bars | noop／SMA／bracket 交易數為 0／551／2606，兩引擎各組最終 equity 相同；並行 smoke 只驗功能，不用作效能結論 |

上述原始提交的數字保留歷史口徑；重放後版本的證據另列如下，不將不同 head 的測試數混為同一次執行。

| 重放後版本 | 已驗證證據 | 尚不能支持的結論 |
|---|---|---|
| #90 `d7c77b6`（12/4） | 27 native、6 Rust、既有差分 `ci` profile 12 passed／0 skipped、5 個 #45 固定 oracle 案例；[CI 47291007738](https://github.com/ryanovovo/ST-final-project/actions/runs/47291007738) 成功；[12/8 同 head 隊友核准](https://github.com/ryanovovo/ST-final-project/pull/90#pullrequestreview-6234503811) 後合併至 `1470bd5` | 該次 CI 與固定案例不是 #47 完整範圍驗收；該 workflow 尚未包含 #95 新增的 Rust 檢查 |
| #91 `06e77af`（12/4、12/8） | 38 native、6 Rust、既有差分 12 passed／0 skipped、2 個 #46 固定 oracle；[12/8 歷史 review](https://github.com/ryanovovo/ST-final-project/pull/91#pullrequestreview-6234503994) 記錄隊友的獨立隨機實驗 | 該 review 當時為 COMMENTED；最終 `2abd059` 的正式核准另列下一列。可重現的隨機實驗採用下述 #103 版本，與舊實驗的 seed／統計分開 |
| #91 master 整合 `2abd059`（12/8） | [最終 head 驗證摘要](https://github.com/ryanovovo/ST-final-project/pull/91#issuecomment-7509229276)：release 建置、41 native、6 Rust、12 既有差分／0 skipped、2 個外部 oracle；Python 回歸 144 項 OK（2 timing skips、27 expected failures）；三個 10k-bar workload 的交易數與最終 equity 相同；[GitHub CI](https://github.com/ryanovovo/ST-final-project/actions/runs/48008620482) 成功；12/8 獲[同 head 核准](https://github.com/ryanovovo/ST-final-project/pull/91#pullrequestreview-6236117068)並合併為 `8d91d46` | 實作與固定案例的合併不取代 #47 正式分批驗收或 #50 效能量測 |

新增三個 native 測試方法共 40 個 subcases：多空 bracket 的精確 high/low 與一 ULP 外側、stop/limit 進場的同根重跑與 warning 端點，以及 margin 剛好足夠／超一單位（含槓桿與固定費用）。固定案例獨立斷言成交 bar／價格、warning、queue 及資金；針對性的 trigger、margin 與六個條件進場重跑／warning 比較條件 mutation 均能被抓到。這是指定 predicate 的偵測證據，沒有重跑 #98 的完整 cargo-mutants score，也沒有宣稱其所有 at-open dtype survivors 已消除。[#47 交接](https://github.com/ryanovovo/ST-final-project/issues/47#issuecomment-7509222560) 保留各批正式驗收與已知差異的待辦。

### 已合併的隨機策略對照（#103）

[#103](https://github.com/ryanovovo/ST-final-project/pull/103) 將獨立腳本整理為 [`test_native_random.py`（`ba7fc14`）](https://github.com/ryanovovo/ST-final-project/blob/ba7fc146263bce294467bd3d76925779cf625cdf/backtesting/test/test_native_random.py)。每個 case 編號決定 GOOG 區間、broker 設定及策略 seed，可單獨重放；策略包含各類下單、部分平倉、撤單及 SL/TP 修改。作者在 #91 `2abd059` 加此測試的 release build 上記錄 **3,000 組、0 不一致**，其中 528 組破產、2,373 組有 margin warning、2,196 組有部分平倉、2,600 組有空單。這批 seed 與舊 review 的腳本不同，不混用兩批統計。

[#103](https://github.com/ryanovovo/ST-final-project/pull/103) 的最終 head `ce29baf` 於 2026-12-09 squash 合併為 [`39de56e`](https://github.com/ryanovovo/ST-final-project/commit/39de56e966fab5388bb8be0adf0629cc288345c7)。合併版本的測試模組與上述 `ba7fc14` 來源逐位元相同。[master `0c6c7d1` 的 CI 48474565008](https://github.com/ryanovovo/ST-final-project/actions/runs/48474565008) 已成功；其中 `native-build` job 執行此模組預設的 **200 組**案例，與上述本機 **3,000 組**的結果分開記錄。在包含該模組的 checkout，依 [Rust 建置說明](../rust/README.md) 完成 release 原生模組建置後，可重跑：

```sh
uv run --no-sync python -m backtesting.test.test_native_random --cases 3000
uv run --no-sync python -m backtesting.test.test_native_random --case 294
```

上述 `ba7fc14`／`39de56e` 版本將 SL/TP 訂單的 `Order.size` 先轉成 float，只比較數值，以明確保留整數 FIFO 縮量後的 int/float 型別差異（[#91 重現紀錄](https://github.com/ryanovovo/ST-final-project/pull/91#issuecomment-7509949408)）。因此零不一致並非所有公開 scalar 型別已完全相同。`Strategy.equity` 的 Python／NumPy float 歸為同類，私有 `margin_available` 也只比數值；其餘離散欄位與數值容忍方式以該來源版本為準。這是該來源版本的比較口徑；#103 的合併與 master CI 執行不替代 #47 的完整範圍統計。

整數 FIFO 縮量後的公開 `Order.size` 型別差異，由 [#104](https://github.com/ryanovovo/ST-final-project/pull/104) 的 `1e6bc6a` 修正來源處理。[12/10 同 head 隊友核准](https://github.com/ryanovovo/ST-final-project/pull/104#pullrequestreview-6274984712)記錄：與 master `0c6c7d1` 整合、移除 `float(o.size)` 後，本機嚴格型別比對 **3,000 組、0 不一致**，並以四處型別 metadata mutation 檢查固定回歸能偵測錯誤。後續提交 `ec2d0d9` 將上述 master 整合與移除 coercion 正式提交，固定生命週期案例也同時對 Python 與 Rust 斷言相同手寫預期值；fresh release 的 44 項 native/random、6 項 Rust 與嚴格型別 3,000 組（0 不一致）均通過。[最終提交 CI 48504228823](https://github.com/ryanovovo/ST-final-project/actions/runs/48504228823) 成功後，#104 於 2026-12-10 squash 合併為 [`8542057`](https://github.com/ryanovovo/ST-final-project/commit/8542057e686129b53246c6bed9bb053a56839a03)。這是型別修正與測試已合併的事實，不取代 #47 的完整範圍驗收。

#74/#90/#91 的完整 Python regression 曾遇 forkserver socket 沙箱限制，個別執行另有 timing 門檻失敗；PR 已記錄允許 socket、停止平行編譯後的成功重跑。不能將它們寫成首次完整執行零失敗。

## 5. 已知差異與驗收邊界

- 不支援的設定以 `backtesting.UnsupportedEngineFeatureError` 表示，普通 `NotImplementedError` 仍屬策略失敗。承諾範圍內的 unsupported 不能透過 pytest skip／xfail 算作成功；正式統計方式依 [差分規格](differential-testing.md)。#47 的驗收清單有 6 列明確不支援的案例，另外計數。
- `python -O` 下非整數單位大小如 `2.5`：Rust 在 broker 邊界丟 `ValueError`，Python oracle 會截斷；#23 已記錄此決策，#47 驗收列為唯一的已知差異，不計入一致的 223 列。
- #74 review 記錄無效 contingent 價格的訊息格式差異，例如 Rust `price: -5`、Python `price: -5.0`；例外類別相同。#47 的差分規格只比對例外類型、階段與 bar，不比對訊息文字；之後若擴大比對訊息，必須明確處理，不能靜默列為一致。
- Callable commission、把 Python bar loop 移入 Rust、zero-copy、結果 pickle 仍延後。支援 dtype 與數值限制以對應版本的 [rust/README.md](../rust/README.md) 為準。
- Fuzz 模型生成市價單與平倉動作，沒有生成 limit／stop／SL/TP；不能把 fuzz inputs 數當作條件單覆蓋率。條件單靠固定對照與 #47 的差分輸入驗證，後者在 #45 範圍為 63/63 列一致。
- `pending.contains` 與線性 remove 仍可能造成掛單多時 O(n²)。Python oracle 的 `_process_orders` 也逐單以 `order not in self.orders` 查找並以 `self.orders.remove(order)` 移除，具有相同的線性查找／移除複雜度；#50 需記錄 queue 規模再解讀效能，不在本次證據整理中宣稱已最佳化。
- #52 將 #44/#45 正式差分驗收排在 12/6、#46/#23 排在 12/13；正式驗收最後在 12/14 完成 review、12/15 合併（`997716d`），晚於原訂日期；案例數、不一致分類、已知差異記錄在[驗收文件](issue-47-differential-validation.md)，required check 已於 12/15 設定。#48 的差分 CI job 已隨 #80（`0a26035`）合併；job 存在與正式全範圍驗收是不同證據。#49 的 [PR #98](https://github.com/ryanovovo/ST-final-project/pull/98) 記錄指定舊版本的 mutation score；其指出的 B5 同根 SL/TP 端點與保證金上限已有 #91 的固定 native 回歸補強（見第 4 節），不據此改寫歷史 score。#50 的最終效能由 [PR #109](https://github.com/ryanovovo/ST-final-project/pull/109) 完成，#43/#51 的全組 review 仍待完成。

## 6. 簡報建議順序

各頁畫面、講稿、來源與彙整檢查清單見[原生引擎簡報材料](native-engine-slides.md)。

1. **問題與範圍**：跨語言移植最怕靜默改變撮合與帳務；以 Python v0.6.6 當 oracle，只替換 broker。
2. **以量測決定工作**：展示 100k bars 的兩個 workload profiling；把模型上限與實測倍率分開。
3. **用反例說明測試設計**：float32 觸價差異、同根重跑、warning callback 的中途 queue 狀態，對應等價類別、邊界與風險。
4. **證據互補**：固定對照、Hypothesis 差分、Rust 單元測試、fuzz 重放、刻意修改偵測，各說明覆蓋範圍與盲點。
5. **交付與限制**：展示來源提交與 CI，引用 #47 的正式驗收與 #50 的效能分析，不以本機固定案例或 profiling 模型代替最終結論。
