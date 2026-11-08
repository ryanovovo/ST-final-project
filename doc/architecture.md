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
2. 計算起點 `start = 1 + 指標 warmup`。多留一根，是因為撮合會讀前一根收盤價。
3. 對 `i` 從 `start` 到最後一根，依序執行：
   1. `data._set_length(i + 1)`，並把每個指標切到 `[..., :i + 1]`。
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

1. **Stop 檢查。** 多單看 `high >= stop`，空單看 `low <= stop`。沒觸發就留在佇列；觸發後立刻把 `order.stop` 清成 `None`，這個改變是永久的。
2. **Limit 檢查。** 多單看 `low <= limit`，空單看 `high >= limit`。沒觸發就留在佇列。
3. **悲觀假設。** 同一根 stop 與 limit 都觸發，而且多單 `limit <= stop`（空單 `limit >= stop`）時，假設 limit 在 stop 之前就碰到，所以這根不成交。此時 stop 已清除，訂單從下一根起就是普通限價單。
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

其他情況若 SL 或 TP 落在本根價格範圍內，會發出 `UserWarning`，延後到之後的 K 棒才判定。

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

> **待補，負責人：曾紹幃**

請說明：

- 哪些元件移到原生層，哪些留在 Python。Proposal 的範圍是訂單撮合、部位管理、現金／保證金／手續費／損益、逐根迴圈。
- `Order`、`Trade`、`Position` 持有 broker 參考，策略每根都可以讀取或修改它們，跨語言介面要如何設計。
- 使用者傳入的 `commission` 函式如何回呼 Python。
- `Backtest` 物件必須可 pickle，才能用於 `optimize()`。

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
