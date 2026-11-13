# 覆蓋率缺口分析（v0.6.6）

Refs #10。列出 `backtesting.py`、`_util.py`、`lib.py` 未覆蓋的分支，並依風險排序，作為第二週補測試的依據。

## 量測

- 重現指令見 [`coverage-0.6.6.md`](coverage-0.6.6.md)，口徑為 `benchmarks/coverage.cfg`
- Commit `28748d8`，Linux（WSL2），Python 3.12.14，80 個測試全部通過
- 總覆蓋率 93.02%（line 94.54%、branch 87.50%）

分支以 `來源行→目標行` 表示，`exit` 代表離開函式。行號對應 commit `28748d8`。

### 量測值為什麼會不同

| 環境 | 總覆蓋率 | 說明 |
|---|---:|---|
| macOS（`coverage-0.6.6.md`） | 93.06% | `Pool` 使用執行緒，worker 的程式碼都有記錄；不含 `test_examples` |
| Linux，worker 資料保留 | 93.02% | 本機 5 次中有 4 次 |
| Linux，worker 資料遺失 | 92.18% | 本機 5 次中有 1 次；CI 最近 3 次都是這個值 |

`Pool` 結束時會終止閒置的 worker，所以部分 `.coverage.*` 檔案不完整，`combine` 會回報錯誤。下列位置實際上有執行，只是在 Linux 上不一定記錄得到，**不列為缺口**：

- `lib.py:608-616`（`MultiBacktest._mp_task_run`）：只在 worker 內執行，macOS 基準的 `lib.py` 正好少這 6 行未覆蓋
- `_util.py:267-269`、`328-330`、`336-342` 與 `backtesting.py` 的 6 行：只在 92.18% 的情況未覆蓋

## 重點

**`_process_orders` 只有一個分支未覆蓋（`972→973`）。** 觸發順序、同根重跑、stop 與 limit 的悲觀判定等分支都已經執行過，但覆蓋率不代表結果有被驗證，例如 `test_run` 就沒有斷言（#27）。這些語意要靠 mutation testing 與差分測試檢驗，補分支無法發現問題。

實際的缺口集中在**空方路徑**：多方都有測試，對應的空方分支沒有（`793→794`、`lib.py:436-438`、`444`、`505`）。原生引擎如果只在一個方向寫錯，現有測試抓不到。

## 未覆蓋的分支

風險依「結果錯誤的影響」與「原生引擎是否會重寫這段」判斷。

### P1：撮合與資金（第二週優先）

| 位置 | 分支 | 未測試的情境 | 對應範圍 |
|---|---|---|---|
| `backtesting.py:793` | `793→794` | 空單的 TP／LIMIT／SL 順序不合法時丟 `ValueError` | 不合法輸入、空方 |
| `backtesting.py:804-806` | `804→805`、`805→804`、`805→806` | `exclusive_orders=True` 且有待處理訂單：取消非 contingent 單，保留 contingent 單 | 多訂單處理 |
| `backtesting.py:972-979` | `972→973` | 比例下單換算後不足一單位：取消訂單並發出 `UserWarning` | 保證金不足 |
| `backtesting.py:720` | `720→exit` | `trade.sl = None`／`trade.tp = None`：取消既有的 contingent 單，不建新單 | 停損停利 |
| `lib.py:433` | `433→432` | `SignalStrategy` 的多單出場訊號（`exit_portion > 0`）遇到空單時略過，不平倉 | 出場方向篩選 |
| `lib.py:435-438` | `435→436`、`436→437`、`436→440`、`437→436`、`437→438` | `SignalStrategy` 的空單出場訊號（`exit_portion < 0`）：平空單、略過多單，並涵蓋持倉迴圈 | 空方、出場方向篩選 |
| `lib.py:443-444` | `443→444` | `SignalStrategy` 的放空進場訊號 | 空方 |
| `lib.py:501-505` | `501→505` | `TrailingStrategy` 對空單移動停損（與 #15 同一段程式） | 空方、停損 |

### P2：指標與資料輸入

| 位置 | 分支 | 未測試的情境 |
|---|---|---|
| `backtesting.py:145-146` | （例外路徑） | 指標函式丟例外時轉為 `RuntimeError` |
| `backtesting.py:148-149` | `148→149` | 指標回傳 `DataFrame` |
| `backtesting.py:151` | `151→153` | 指標回傳 `None` |
| `backtesting.py:164-165` | `164→165` | 指標回傳形狀不符時丟 `ValueError` |
| `backtesting.py:1208-1216` | `1208→1209`、`1212→1213`、`1215→1216` | `strategy`、`spread`、`commission` 型別錯誤 |
| `backtesting.py:1224-1232` | `1224→1229` | 數值型時間戳 index 轉 datetime（與 #21 同一段程式） |
| `backtesting.py:1252-1255` | `1252→1253` | 資料未排序時發出警告並排序 |
| `lib.py:195-196` | `195→196` | `compute_stats` 未傳 `trades`（與 #16 同一個函式） |
| `lib.py:295` | `295→301` | `resample_apply` 明確指定 `agg` |
| `lib.py:321-326` | `321→322`、`323→326` | `resample_apply` 的函式回傳一維陣列，或維度不是 1、2 |
| `lib.py:361-362` | `361→362` | `random_ohlc_data` 缺少 OHLC 欄位 |
| `lib.py:556` | `556→555` | `FractionalBacktest` 遇到非 overlay 指標 |

### P3：最佳化參數

| 位置 | 分支 | 未測試的情境 |
|---|---|---|
| `backtesting.py:1486-1488` | `1486→1487` | `method='skopt'` 的棄用警告 |
| `backtesting.py:1527-1528` | `1527→1528` | 組合超過 300 種時發出警告 |
| `backtesting.py:1582-1585` | `1582→1585` | sambo 的 datetime／timedelta 參數 |
| `backtesting.py:1589-1590` | `1589→1590` | sambo 的浮點數參數 |
| `backtesting.py:1626` | `1626→1633` | sambo 未要求 `return_heatmap` |
| `backtesting.py:1640-1643` | `1640→1643` | 不支援的 `method` 丟 `ValueError` |

### 不補測試

對正確性沒有影響，或取決於執行環境：

| 位置 | 原因 |
|---|---|
| `backtesting.py:56`、`378`、`424`、`561`、`763`，`_util.py:192-195` | `__repr__` |
| `backtesting.py:216→exit` | 常數的 `__repr__` |
| `backtesting.py:325` | 單行 property |
| `backtesting.py:1571-1572`，`_util.py:21-23` | 選用套件未安裝時的 fallback |
| `_util.py:256→257`、`272→exit`、`274→exit` | 取決於 Python 版本與平台，lock 環境固定在 3.12 |
| `_util.py:41→44`、`208→211`、`302→299`、`304-307` | 內部工具的少見路徑（`patch` 原本無該屬性、`pip` 快取、shared memory 清理） |
| `_util.py:135-136`，`lib.py:530-531` | 已棄用的介面 |
| `lib.py:168-169` | `quantile` 的空序列 |

## 後續 Issues

| Issue | 標題 | 優先度 | 期限 | 範圍 |
|---|---|---|---|---|
| #29 | [Test] 補齊撮合的空方、exclusive_orders 與保證金不足分支 | 高 | 第 2 週（11/22 前） | P1 的 `backtesting.py` 各列 |
| #30 | [Test] 補齊 SignalStrategy 與 TrailingStrategy 的空方分支 | 高 | 第 2 週（11/22 前） | P1 的 `lib.py` 各列 |
| #31 | [Test] 補齊指標與資料輸入的驗證分支 | 中 | 第 3 週（11/29 前） | P2 |
| #32 | [Test] 補齊最佳化參數的分支 | 低 | 第 4 週（12/6 前） | P3 |

補測試時，每個新測試都要斷言實際的數值或狀態，避免重複 #27 的問題。
