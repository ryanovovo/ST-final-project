# 回測引擎架構檢視

本文件分析 backtesting.py v0.6.6 的回測核心，作為原生引擎設計、差分測試與期末報告的共同依據。Oracle 是這個版本的實際行為，所以文件描述的是程式**實際做了什麼**，不是它應該做什麼。

第 3 到 5 節的撮合與帳務行為，以及第 2 節的成交時機與收尾，都已用受控的 OHLC 資料實際執行確認，多空兩個方向都有涵蓋。

| 檔案 | 職責 |
|---|---|
| `backtesting/backtesting.py` | `Strategy`、`Order`、`Trade`、`Position`、`_Broker`、`Backtest` |
| `backtesting/_util.py` | `_Data`、`_Array`、`SharedMemoryManager` |
| `backtesting/_stats.py` | 由成交紀錄與 equity curve 計算績效指標 |
| `backtesting/lib.py` | 策略輔助工具、`MultiBacktest`、`FractionalBacktest` |

## 1. 名詞

| 名詞 | 意義 |
|---|---|
| bar `i` | 第 `i` 根 K 棒，從 0 起算 |
| `size` | 正數為多、負數為空。`-1 < size < 1` 是資金比例，其餘是單位數 |
| contingent 單 | 依附在 `Trade` 上的 SL／TP 單，`Order.is_contingent` 為真 |
| 平倉單 | `Trade.close()` 建立的單，有 `parent_trade`，但**不是** contingent |
| `leverage` | `1 / margin` |

## 2. 回測執行流程

`Backtest.run` 的步驟：

1. 建立 `_Data`、`_Broker`、`Strategy`，呼叫 `strategy.init()`。
2. 計算起點 `start = 1 + 指標 warmup`；warmup 只計入策略直接屬性上的非 scatter 指標。多留一根，是因為撮合會讀前一根收盤價。
3. 對 `i` 從 `start` 到最後一根，依序執行：
   1. `data._set_length(i + 1)`，並把 `_strategy_indicators` 找到的直接屬性指標切到 `[..., :i + 1]`；list／dict 內的指標不在此範圍，見 #14。
   2. `broker.next()`：撮合**先前**下的訂單，寫入 `_equity[i]`。
   3. `strategy.next()`：策略看到第 `i` 根的完整資料後下單。
4. 迴圈正常結束才進入收尾（`for…else`），破產中止時不會執行：
   - `finalize_trades=True`：反向走訪 `broker.trades` 下平倉單，再多跑一次 `broker.next()`，資料仍是最後一根。
   - 否則若仍有持倉，發出 warning。未平倉的交易不會出現在 `_trades`。
5. `_equity` 以 `bfill` 補齊 warmup 期間的 NaN，再交給 `compute_stats`。

因為 `broker.next()` 在 `strategy.next()` 之前，策略下的單最快在下一根處理。預設的市價單在下一根開盤成交；`trade_on_close=True` 時價格改用下單那根的收盤，紀錄的 bar 也是那一根。

### 資料層

`_Data` 持有完整的 numpy 欄位，以 `__len` 控制策略看得到的長度。`_set_length` 會清空切片快取，所以每根 K 棒第一次讀取欄位時都要重新切片。`_current_value()` 直接取值，是撮合用的快速路徑。`_Array` 的 `__bool__`、`__float__` 取最後一個值，策略才能寫 `if self.ma > x`。

## 3. 訂單處理：`_Broker._process_orders`

### 3.1 訂單種類與佇列位置

| 種類 | 建立方式 | 佇列位置 | contingent |
|---|---|---|---|
| 市價單 | `buy()`、`sell()` | 尾端 | 否 |
| 限價單 | `limit=` | 尾端 | 否 |
| stop-market | `stop=` | 尾端 | 否 |
| stop-limit | `stop=` 加 `limit=` | 尾端 | 否 |
| SL | `Trade.sl = x`，或訂單帶 `sl=` | **最前** | 是 |
| TP | `Trade.tp = x`，或訂單帶 `tp=` | 尾端 | 是 |
| 平倉單 | `Trade.close()`、`Position.close()` | **最前** | 否 |

佇列順序會影響結果：

- 同一根同時碰到 SL 與 TP 時，SL 排在前面先成交，TP 隨交易關閉而移除。這是悲觀假設。
- `_open_trade` 先設 TP 再設 SL，所以帶括號單的新交易，SL 在最前面，TP 在其他待處理單之後。
- 平倉單逐筆插到最前面，所以 `Position.close()` 會**由新到舊**平倉；反向訂單的 FIFO 則是由舊到新。

### 3.2 單筆訂單的處理順序

處理時走訪 `list(self.orders)` 的快照，已被移除的單直接略過。

1. **Stop 檢查。** 多單看 `high >= stop`，空單看 `low <= stop`。沒觸發就留在佇列；觸發後立刻把 `order.stop` 清成 `None`；一般 stop 單保留這個改變，但 SL 成交後會還原 stop 值供交易紀錄使用。
2. **Limit 檢查。** 多單看 `low <= limit`，空單看 `high >= limit`。沒觸發就留在佇列。
3. **悲觀假設。** 同一根 stop 與 limit 都觸發，而且多單 `limit <= stop`（空單 `limit >= stop`）時，假設 limit 在 stop 之前就碰到，所以這根不成交。此時 stop 已清除，後續處理（包括同根重跑）會把訂單視為普通限價單。
4. **決定價格與 bar**（見 3.3）。
5. **有 `parent_trade`：** 這是 SL、TP 或平倉單，以未調整價 `_reduce_trade`，然後結束。若交易已被平掉，平倉單只會從佇列移除。
6. **獨立訂單：** 依序做 spread 調整、比例換算單位、FIFO 平反向倉（僅非 hedging）、保證金檢查、開倉、判斷是否重跑。

### 3.3 成交價與 bar

下表的多單、空單指**訂單**方向。`base` 是 `open`；只有在 `trade_on_close=True` 且訂單**非 contingent** 時，`base` 才是前一根收盤。

| 訂單 | 多單 | 空單 |
|---|---|---|
| 限價單 | `min(open, limit)` | `max(open, limit)` |
| stop-limit（本根觸發 stop） | `min(stop, limit)` | `max(stop, limit)` |
| 市價單、平倉單 | `base` | `base` |
| stop-market、SL | `max(base, stop)` | `min(base, stop)` |

TP 是限價單，SL 是 stop-market 單，方向都與所屬交易相反。Gap 穿價時以開盤成交，比 stop 差，但 `_trades` 的 `SL` 欄仍顯示原本設定的價格。

紀錄的 bar 是 `i`，例外是沒有 limit、沒有 stop 的市價單與平倉單在 `trade_on_close=True` 時記為 `i - 1`。

### 3.4 同一根重跑

新開倉帶 SL／TP 時，以下情況會在處理完整個佇列後，**遞迴重跑一次** `_process_orders`：

- 開倉的是市價單。
- 開倉的是 stop-market 單，本根也碰到 TP，而且沒碰到 SL。方向一致，不會有先後的歧義。

其他情況若 SL 或 TP 落在本根價格範圍內，會發出 `UserWarning`，但這只是不由該訂單主動觸發重跑，並非保證延後到下一根；若其他訂單觸發整個佇列重跑，新建的 SL／TP 仍可能在當根成交。

## 4. 交易、部位與資金

### 4.1 交易生命週期

- **開倉** `_open_trade`：進場價含 spread。依 `size` 建 `Trade`，扣開倉手續費，建立 SL／TP 單。
- **FIFO**：非 hedging 模式下，新單先由舊到新平掉反向交易，再用剩餘數量開倉。平倉價是未調整價，因為 spread 已在進場時計入。Hedging 模式跳過這步，多空可以並存。
- **部分平倉** `_reduce_trade`：原交易縮小，同步調整 SL／TP 單的 `size`，再複製一筆縮小的交易去關閉。這筆複本不帶 SL／TP，所以 `_trades` 中該列的 `SL`、`TP` 是空值。
- **全部平倉** `_close_trade`：從 `trades` 移除並刪掉 SL／TP 單，記錄出場價與 bar，結算現金。

### 4.2 帳務公式

| 項目 | 計算 |
|---|---|
| `equity` | `cash + Σ size × (last_close - entry_price)` |
| `margin_available` | `max(0, equity - Σ abs(size) × last_close / leverage)` |
| 開倉 | `cash -= commission(size, 含 spread 的成交價)` |
| 平倉 | `cash += size × (exit - entry) - commission(size, exit)` |
| `Trade._commissions` | 平倉時才寫入：`commission(size, exit) + commission(size, entry)` |
| `commission(size, price)` | `fixed + abs(size) × price × relative`，或使用者提供的函式 |

`_position_size`、`_position_initial_value`、`_position_unrealized_pl` 是 `cached_property`，改動 `trades` 時必須呼叫 `_trades_cache_clear()`。Unrealized P/L 另外在每根 K 棒開始時失效。

### 4.3 比例下單與保證金檢查

令 `unit_cost = 含 spread 的價格 + commission(order.size, 未含 spread 的價格) / abs(order.size)`。

`-1 < size < 1` 在**成交時**換算成單位：

```
floor(margin_available × leverage × abs(size) / unit_cost)
```

結果為 0 時取消訂單並發出 `UserWarning`。比例換算在 FIFO **之前**，保證金檢查在 FIFO **之後**：`abs(need_size) × unit_cost > margin_available × leverage` 時取消，同樣只發 warning，不丟例外。

`new_order` 下單時會檢查 `SL < 參考價 < TP`（空單相反），參考價依序取 limit、stop、目前含 spread 的價格。違反時丟 `ValueError`，並從 `Backtest.run` 傳出。

### 4.4 破產

`broker.next()` 記錄 equity 後，若 `equity <= 0`，會強制平倉（見第 5 節第 2 項）、現金歸零、`_equity[i:]` 全部歸零，並丟 `_OutOfMoneyError` 中止迴圈。`Backtest.run` 會接住這個例外。

## 5. 非直覺行為

以下都是 v0.6.6 實際執行的結果，其中幾項看起來像缺陷，但尚未向上游確認。原生引擎要與 oracle 一致，所以這些是移植時最容易「不小心修好」的地方。

| # | 行為 | 成因 | 實測情境與結果 |
|---|---|---|---|
| 1 | `exclusive_orders` 可能漏取消訂單 | `new_order` 走訪 `self.orders` 時直接 `cancel()`，下一筆被跳過 | 已有持倉時同一根下 A、B 兩單：預期只留 B，實際 A、B 都成交 |
| 2 | 破產時只平掉一半的交易 | `next()` 走訪 `self.trades` 時 `_close_trade` 會移除元素 | 4 筆多單破產：只有第 1、3 筆進 `_trades`，另外 2 筆留在 `broker.trades` |
| 3 | 重跑會繞過 stop-limit 的悲觀假設 | 第一輪已清除 stop，重跑時視為普通限價單 | 同一根有觸發的 stop-limit 與帶 SL 的市價單：stop-limit 當根成交；少了市價單則不成交 |
| 4 | 固定手續費被比例放大 | `unit_cost` 用 `order.size`（比例），不是實際單位 | 資金 10000、價格 100、`size=.5`、固定手續費 100：`unit_cost` 為 300，只買到 16 單位 |
| 5 | 部分平倉時固定手續費重複統計 | 每筆平倉都重算一次開倉手續費 | 固定手續費 10，分兩次平倉：`Commissions [$]` 為 40，現金實際只少 30 |
| 6 | 保證金不足時，FIFO 的平倉不會復原 | 檢查在 FIFO 之後 | 持有 90 單位、賣出 200 單位：多單平掉，新空單被取消，最後空手 |
| 7 | 比例反向單受可用保證金限制 | 換算在 FIFO 之前 | 持有 99 單位時 `sell(size=.99)`：換算為 0，訂單取消，部位不變 |
| 8 | `finalize_trades` 的平倉價是最後一根開盤 | 收尾的 `broker.next()` 重用最後一根 | `trade_on_close=True` 時改為前一根收盤，bar 記為 `i - 1` |
| 9 | 最後一根下的單會在收尾時成交 | 同上 | `finalize_trades=True` 時以最後一根開盤成交，但仍未平倉，不進 `_trades` |
| 10 | `trade_on_close` 下的 stop-market 可能成交在該根範圍外 | `base` 用前一根收盤，bar 卻記為 `i` | 前收 107、stop 105、當根最高 106：以 107 成交，記在當根 |

## 6. 原生引擎的重構範圍

本節由曾紹幃補寫，提出後續實作的設計範圍，**不是已完成的原生引擎**；移植順序仍須依 #12 的函式級 profiling 確認，#23 的相容性決策也尚未結案。優先採 Rust／PyO3／maturin，C/C++／pybind11 為備選。

### 6.1 原生層與 Python 的責任

| 元件 | 原生層負責 | 留在 Python 的部分 |
|---|---|---|
| 訂單撮合 | `new_order` 的核心檢查與佇列操作、`_process_orders` 的觸發／成交／同根重跑 | `Strategy.buy/sell` 的公開介面與參數轉換 |
| 交易與部位 | 開倉、全部／部分平倉、FIFO、hedging、SL／TP 關聯、部位彙總與快取失效 | `Order`、`Trade`、`Position` 的公開物件介面與任意 Python `tag` |
| 帳務 | cash、equity、margin、spread、損益、固定／比例 commission、破產處理 | 使用者自訂 commission 的 Python 函式及其回呼 |
| 逐根迴圈 | 完成撮合與帳務移植後，接手 bar 索引推進、broker step、停止條件與收尾順序 | `Strategy.init/next`、指標計算、資料與指標可見長度的更新 |
| 輸入與輸出 | 僅保存核心所需數值欄位、訂單／交易狀態及 equity buffer | DataFrame／index／額外欄位、輸入整理、`compute_stats`、結果 Series／DataFrame 與繪圖 |
| 參數最佳化 | 每次 `run()` 使用獨立的核心狀態 | `optimize` 的搜尋、Pool、shared memory 排程與結果彙整 |

指標演算法、`lib.py` 的策略工具、統計公式與圖表不在這次原生重寫範圍；它們透過原有 Python 介面使用新核心。#14、#18、#19 等既有缺陷另行處理，不在移植時順便改變 oracle。

### 6.2 執行順序與資料邊界

先保留 Python 的 `Backtest.run` 迴圈，以單次 `broker.step(i)` 邊界替換 broker，讓撮合與帳務可以獨立差分驗證；之後才把迴圈驅動移到原生層。最終每根仍依序做「Python 更新資料／指標可見範圍 → 原生 broker 撮合與 equity 記錄 → Python `strategy.next()`」，不能先跑完整段撮合再批次執行策略。

`Strategy.init()` 必須先在完整資料上執行，並沿用 `data._update()`、指標探索與 warmup；核心行情資料在這些步驟完成後才建立。第一版以每次 run 一次性複製相容的 OHLC 數值陣列、核心自行持有記憶體為起點，避免每根跨語言傳整個 DataFrame；原始 index、Volume 與額外欄位仍由 Python 保留。支援的 dtype 必須明列，無法無損轉換的資料應在開始前明確拒絕，不可默默改值；零拷貝與策略於執行中修改行情的同步方式留待後續量測與設計確認。

`trade_on_close` 的價格與 bar、broker 早於策略、正常結束才 finalize、最後一根重用及破產跳出，都沿用第 2–5 節的順序。策略下單要立即反映在佇列，供同一次 `next()` 查詢或取消，但成交仍由 broker step 決定。

### 6.3 `Order`、`Trade`、`Position` 的物件介面

沿用既有 Python 公開類別作為包裝，原生核心是訂單、交易與帳務的唯一狀態來源；Python 物件持有本次 run 的核心參考及穩定 ID，不持有可能因容器擴充失效的原生指標。每次 run 的 ID 不重用，並以 registry 重用同一筆訂單／交易的包裝物件，維持 `order.parent_trade` 與策略保存參考的一致性。

- `Strategy.orders/trades/closed_trades` 仍回傳依原順序排列的 tuple，元素是可查詢目前狀態的包裝物件，而非每根複製且過期的快照。
- `Order.cancel()`、`Trade.close(portion)`、`Trade.sl/tp = value/None` 直接委派核心並立即更新狀態；`close()` 仍只下平倉單，不立即成交。
- `Position` 的 size／pl／pl_pct 與布林值從核心讀取，並維持「價格改變」和「交易集合改變」兩種快取失效時機；部分平倉另建關閉紀錄，原交易保留剩餘數量。
- 已成交／取消的 order 與已關閉的 trade 仍保留其 ID 與必要紀錄，讓策略保留的參考可安全讀取；無效操作的 Python 例外行為依 #23 決定，不能造成懸空參考或原生 panic。
- `tag` 保存在 Python registry 並傳遞到平倉複本，核心只存 ID；核心與包裝物件須存活至結果不再持有交易參考為止，且避免無法回收的互相持有。

公開類別、屬性、回傳容器與物件關聯是相容性目標；直接依賴私有 broker 欄位或自行修改私有列表的策略，不預先宣稱支援。

### 6.4 Commission 與 Python 回呼

固定／比例 commission 在原生層計算；callable commission 保留 Python callable，於 oracle 原本的呼叫點以 `(signed_size, price)` 回呼。不能把它假設成只在成交時呼叫一次：獨立訂單先用原始 `order.size` 與未含 spread 的價格算 `unit_cost`，開倉再以實際 size 與含 spread 的價格扣款，平倉先算出場費，再重算進場費供統計；因此比例單可能傳小數 size，空單會傳負值，部分平倉也會重算進場費。

策略與 commission 回呼都在持有 GIL 時執行；純數值撮合區段才考慮釋放 GIL。跨 Python 呼叫前不得持有可被重入存取的 Rust 可變借用，也不能在釋放 GIL 時讀取 Python `tag` 或物件；先以安全的狀態轉換邊界處理回呼，並將 Python 例外原樣傳回 `run()`，不吞掉或任意重試。即使 callable 有狀態，也不以快取或合併呼叫改變其可觀察行為。

### 6.5 `optimize()`、pickle 與結果相容性

現有 grid 最佳化會 shallow-copy `Backtest`、暫時移除 `_data`，再把任務送入 `Backtest._mp_task`；worker 從 shared memory 重建 DataFrame 後逐組 `run()`。因此 `Backtest` 應儲存可 pickle 的後端設定／工廠，而非預先建立的原生 runtime、鎖、原生位址或借用中的 buffer；每次 `run()` 才建立獨立核心，不跨參數組合共享可變狀態，也不把 shared memory 視圖留到 worker 關閉後使用。

已執行的 `Backtest` 可能透過 `_results['_strategy']` 間接持有 broker，所以也需為結果中的包裝物件定義可 pickle 的純資料狀態（含 ID、關聯與 Python tag），反序列化時重建所需的可讀狀態，不序列化原生位址。驗收要分別涵蓋 run 前、run 後、不同參數連續執行與實際 worker 任務傳遞；不能只因 Linux 可 fork 就宣稱 pickle 相容。

第一版沿用標準 pickle 的限制，module-level Strategy 與可 pickle 的 commission／tag 才能送到 process worker；lambda 與區域類別不保證支援，依 #19 提供明確錯誤或後續替代方案。搜尋方法、shared memory 重複配置與字串欄位問題仍由 #18／#19 處理。

結果仍由原本 Python `compute_stats` 產生，輸入為有既有屬性的 closed-trade 包裝物件及完整 equity；不要直接改傳 DataFrame，因為該分支會略過 commission 彙總與指標進出場欄位的建立。原生輸出需保留交易順序、size、成交價／bar、SL／TP、commission、tag 與未平倉狀態，並由 Python 對回原 index 與時間。

### 6.6 漸進移植與驗收

1. 先完成 #12 profiling，確認兩種工作負載的函式級熱點，再固定核心邊界與可重現的 oracle commit／相依版本；目前數據只支持引擎值得移植，不能證明特定函式的加速倍率。
2. 以 Python 迴圈驅動原生 broker，依序驗證市價／限價／stop、SL／TP 與重跑、FIFO／hedging／部分平倉、commission／margin／破產，再評估是否調整移植順序。
3. 驗證包裝物件的即時修改、跨 bar 參考、callback 例外與 pickle 後，再移植迴圈驅動，維持每根 Python 策略回呼與完整收尾行為。
4. 既有回歸測試與逐根差分比對通過後，以相同資料量測總時間、核心時間及跨語言回呼成本，再決定是否導入零拷貝或其他最佳化；本節不預先承諾加速倍率。

第 5 節的非直覺行為先作為相容性基準，不在移植中自行修好；第 7 節與 #23 尚待共同決策的情境，應明列支援範圍／已知差異並保留 oracle 版本。離散事件的順序與 bar 要一致，數值誤差依差分測試規格處理；這些驗收尚未在原生實作上執行。

可參考的效能基準（100 萬根 K 棒，來源為 `benchmarks/results/python-0.6.6-5-g70ea0c2-20261108T124808Z.json`）。分項來自另一次插樁執行，佔比以分項加總為分母：

| 工作負載 | 總時間 (s) | `engine` (s) | `strategy` (s) | `stats` (s) | `engine` 佔比 |
|---|---:|---:|---:|---:|---:|
| `noop` | 0.860 | 0.801 | 0.036 | 0.125 | 83% |
| `sma_cross` | 2.303 | 1.534 | 0.616 | 0.250 | 64% |
| `bracket_orders` | 103.887 | 101.450 | 2.150 | 1.135 | 97% |

## 7. 差分測試應優先涵蓋的語意

> **待補，負責人：林悦揚**

請依第 3 到 5 節排定優先順序，並說明：

- 第 5 節的行為，原生引擎全部重現，還是列為已知差異。建議先全部重現，差分測試才能維持「任何不一致都是錯誤」。
- 每項語意對應的比對欄位，以及浮點數的誤差容忍。
- Hypothesis 如何產生能觸發這些情境的行情與訂單序列，例如同一根同時碰到多個價位、gap 穿價、多筆交易同時破產。
