# Issue #12：Broker 範圍的效能剖析

分析日期：2026-11-16（Asia/Taipei）。對應 [Issue #12](https://github.com/ryanovovo/ST-final-project/issues/12)，提供 Broker 範圍的熱點、耗時分類及加速上限估算，作為 #50 的 Python 參考資料。

## 範圍與量測方法

- 原始碼以 master `7409ee5f20a3bb182efe82901c7e2bbf4439f1d7` 為準，採用已合併的 PR #13、`doc/architecture.md` 第 6 節及 #52 的 Broker 範圍。沒有修改引擎、策略或既有 baseline。
- 直接重用 `benchmarks/run_baseline.py` 的 `make_ohlcv`、`WORKLOADS`、cash、commission、spread、hedging、exclusive orders 及 `finalize_trades=True`。seed 為 `20261109`。
- 每種 workload／資料量各跑 3 次未插樁與 2 次 cProfile，所有執行均使用新的子程序，依序量測，不平行跑 benchmark。資料生成、import、GC、輸出與驗證 hash 均在計時外；計時包含 `Backtest` 建立及完整 `run()`。
- 正常執行時間取未插樁的中位數；占比使用各次 cProfile 的 exclusive time，再取占比中位數。**不把 cProfile 秒數和未插樁秒數相減或混用分母。** JSON 保留所有正常執行時間、profile 時間、占比範圍與額外耗時倍率。
- 每次檢查完整 `_trades`、`_equity_curve` 與公開 stats 的 fingerprint，確認 profiler 沒有改變輸出。
- 量測開始時 tracked files 乾淨；新增 runner 當時為 untracked，其 SHA-256、engine／資料層／workload／lockfile 的 SHA-256、commit、套件版本與機器資訊皆記錄在 JSON，補足 untracked runner 不在 commit 內的資訊。

## 耗時歸屬與避免重複計算

使用 `cProfile.getstats()` 的 `inlinetime`（exclusive/self time）做互斥分類：

| 類別 | 歸屬 |
|---|---|
| Broker | `_Broker`、`Order`、`Trade`、`Position` 的方法、property getter/setter，以及其內部 generator／巢狀函式 |
| Data/Array | `_Data`、`_Array`、`_Indicator`，包括可見長度更新、欄位存取與 ndarray 切片衍生的 array finalize |
| Strategy | 兩個 workload 的 `init/next` 及 `Strategy` 公開介面本身 |
| Python loop | `Backtest.run` 的 self time，包括迴圈、指標切片及 `setattr` 等沒有獨立 Python frame 的操作 |
| Python other | 其餘：`crossover`、pandas／NumPy／統計、初始化、stdlib descriptors、進度工具等 |

直接由前四類呼叫的 C/builtin 函式，僅將該 caller edge 的 **exclusive time** 歸給呼叫者；例如 `sum(generator)` 不再包含另外計入的 generator 耗時。其餘 Python helper 保留自身分類。因此 Broker → `_Data._current_value` 仍算 Data，不因它在 Broker 呼叫堆疊內就把它全部算作 Rust。

分類加總必須等於整份 profile 的 self-time 加總，且各類不可為負。函式的 cumulative time 僅用來解讀呼叫鏈，**不能相加**；遞迴 `_process_orders`、Trade getter 與內層 builtin 不會重複計入分類比例。`Strategy.next()` 呼叫的 Broker 下單耗時屬 Broker，而不是策略自身。

## 如何解讀加速上限

令 `p` 為上述 Broker 類別占比，使用 Amdahl 模型：

`S(s) = 1 / ((1 - p) + p / s)`；`S(∞) = 1 / (1 - p)`。

這是**固定其餘 Python 耗時、移除所歸屬 Broker 耗時**的模型估計，不是 Rust 實測倍率，也不是整個重構的嚴格數學上界：

- cProfile 對大量短函式有額外開銷，會改變耗時分布。重複 profile 的差距只能顯示本次穩定性，不能當作統計信賴區間。
- Python `Order`／`Trade`／`Position` 代理介面、registry、tag、每根跨語言呼叫、OHLC 複製及結果轉換仍需時間；把目前全部 Broker 類別時間歸零是樂觀假設。
- 部分現在位於 Data／stdlib helper 的成本可能隨原生核心自行持有 OHLC 和部位狀態而消失；exclusive 分類不會預先把這些 Python helper 算成已可移植。
- 正常時間包含統計與初始化，不能只用 `broker.next()` 的 cumulative time 作為整體分母。
- #50 應在相同硬體、seed、資料量、鎖定套件及 workload 下重跑兩個實際引擎，另量每根 step 和代理存取的成本。這次提供的是 Python 參考與函式熱點，不代替 #50 的最終評估。

## 重現方式

在 repo 根目錄，以乾淨的 tracked files 執行：

```sh
uv sync --locked
uv run --no-sync python -m benchmarks.profile_engine \
  --bars 10000 100000 --repeat 3 --profile-repeat 2 \
  --output benchmarks/results/issue-12-rerun.json
uv run --no-sync python -m benchmarks.profile_engine \
  --workloads sma_cross --bars 1000000 --repeat 3 --profile-repeat 2 \
  --output benchmarks/results/issue-12-sma-1m-rerun.json
```

容器若不能寫入預設 uv cache，可自行設定 `UV_CACHE_DIR=/tmp/st-uv-cache`。沒有額外 profiler 依賴，cProfile／pstats 都是 Python 標準函式庫。原始 `.prof` 可用 `python -m pstats <path>` 開啟，輸入 `sort time`、`stats 25` 或 `sort cumulative` 檢查。

檢查本次保存的五個 case、source hashes 及原始 profiles：`uv run --no-sync python -m benchmarks.verify_profile_engine`。verifier 以 `git show` 讀取 JSON 記錄的 commit（`7409ee5`）中的原始碼與行號，因此之後引擎或 `uv.lock` 改動也能繼續核對；需要本機 git 歷史中有該 commit。上方重跑命令使用另一個輸出名稱，保留本次的原始證據。

## 量測結果

機器：11th Gen Intel(R) Core(TM) i5-11300H @ 3.10GHz，8 logical CPUs；Linux-5.15.167.4-microsoft-standard-WSL2-x86_64-with-glibc2.35。
Python 3.12.16、NumPy 2.5.4、pandas 3.0.6、Bokeh 3.10.2；套件版本標籤為 `0.6.7.dev16+g7409ee5f2`，精確 source commit／hash 見 JSON。

兩個 workload 均完成 1 萬／10 萬根；額外保留 SMA 的 100 萬根。原始命令含 100 萬根，但在前五個 case 完整寫入後主動停止，沒有採用未完成的百萬根 bracket 數據。#12 未指定必須量百萬根；完整三種資料量的雙引擎比較屬 #50。

以下為每個 case 的 3 次未插樁中位數、2 次 profile 占比中位數。括號為兩次占比的 min–max，並非信賴區間。

| Workload | Bars | Trades | 正常時間 (s) | Broker % (min–max) | 留在 Python % | 模型上限 | Broker 10× 時整體倍率 |
|---|---:|---:|---:|---:|---:|---:|---:|
| sma_cross | 10,000 | 551 | 0.135 | 35.12 (35.04–35.21) | 64.88 | 1.54× | 1.46× |
| sma_cross | 100,000 | 5,561 | 1.181 | 39.28 (39.26–39.30) | 60.72 | 1.65× | 1.55× |
| sma_cross | 1,000,000 | 55,418 | 11.652 | 39.84 (39.81–39.86) | 60.16 | 1.66× | 1.56× |
| bracket_orders | 10,000 | 2,606 | 3.857 | 93.98 (93.94–94.02) | 6.02 | 16.60× | 6.48× |
| bracket_orders | 100,000 | 26,322 | 52.311 | 94.35 (93.94–94.75) | 5.65 | 17.69× | 6.63× |

**分類的敏感度：** `_Broker.equity`、`_Broker.next` 等透過 `functools.cached_property.__get__` 讀取 `_position_*` 快取。這個 descriptor 位於 stdlib，依上述規則歸在 Python other，但它的呼叫者全部是 `_Broker`，原生 Broker 持有部位狀態後就不需要這一層。若把這段 self time 改算為 Broker（由同一批 `.prof` 的 caller edge 計算，兩份 profile 取中位數）：

| Workload | Bars | Broker % | 模型上限 | Broker 10× 時整體倍率 |
|---|---:|---:|---:|---:|
| sma_cross | 10,000 | 35.12 → 38.43 | 1.54× → 1.62× | 1.46× → 1.53× |
| sma_cross | 100,000 | 39.28 → 42.98 | 1.65× → 1.75× | 1.55× → 1.63× |
| sma_cross | 1,000,000 | 39.84 → 43.55 | 1.66× → 1.77× | 1.56× → 1.64× |
| bracket_orders | 10,000 | 93.98 → 94.36 | 16.60× → 17.72× | 6.48× → 6.63× |
| bracket_orders | 100,000 | 94.35 → 94.79 | 17.69× → 19.18× | 6.63× → 6.81× |

主表維持原本的分類規則，與 JSON 及 verifier 一致；上表只說明分類邊界對估算的影響。SMA 的結論不變：只換 Broker 的整體加速有限。

### 10 萬根的互斥分類

數值是兩份 profile 各類占比的中位數。Python loop 包含指標切片；Strategy 欄只計策略與公開介面本身，`crossover` 等 helper 在 Other。

| Workload | Broker | Data/Array | Strategy | Python loop | Python other | cProfile／正常時間 |
|---|---:|---:|---:|---:|---:|---:|
| sma_cross | 39.28% | 13.49% | 2.91% | 9.92% | 34.39% | 2.74× |
| bracket_orders | 94.35% | 2.13% | 1.56% | 0.33% | 1.63% | 1.88× |

### 10 萬根的主要熱點

以下取每個 case 的第一份 profile，以 self time 排序；時間為 **插樁秒數**，並列 cumulative 供定位呼叫鏈，不能把 cumulative 相加。Builtin 列的 self time 為原始合計，分類表已依 caller 分攤。

#### `sma_cross`

| 函式 | Calls | Self (s) | Self / profile | Cumulative (s) |
|---|---:|---:|---:|---:|
| `Backtest.run` | 2 | 0.3221 | 9.92% | 3.2303 |
| `crossover` | 197,179 | 0.2563 | 7.90% | 0.6610 |
| `_Broker._process_orders` | 99,981 | 0.2340 | 7.21% | 0.6482 |
| `_Broker.next` | 99,981 | 0.2122 | 6.54% | 1.4925 |
| `<built-in method builtins.isinstance>` | 796,493 | 0.1994 | 6.15% | 0.4079 |
| `_Array.__array_finalize__` | 205,581 | 0.1430 | 4.41% | 0.2058 |
| `_Data._current_value` | 411,046 | 0.1283 | 3.95% | 0.1283 |
| `_Broker._position_unrealized_pl` | 105,542 | 0.1210 | 3.73% | 0.4103 |
| `cached_property.__get__` | 266,695 | 0.1197 | 3.69% | 0.5416 |
| `ABCMeta.__instancecheck__` | 394,427 | 0.1091 | 3.36% | 0.2076 |
| `<built-in method _abc._abc_instancecheck>` | 394,427 | 0.0983 | 3.03% | 0.0985 |
| `SmaCrossover.next` | 99,980 | 0.0876 | 2.70% | 0.8291 |

#### `bracket_orders`

| 函式 | Calls | Self (s) | Self / profile | Cumulative (s) |
|---|---:|---:|---:|---:|
| `_Broker._process_orders` | 100,000 | 51.3437 | 58.98% | 70.1608 |
| `_Broker._position_unrealized_pl.<locals>.<genexpr>` | 13,871,228 | 6.2006 | 7.12% | 8.7505 |
| `<built-in method builtins.sum>` | 182,945 | 2.9984 | 3.44% | 18.1563 |
| `Order.is_long` | 21,952,154 | 2.9125 | 3.35% | 2.9125 |
| `Order.stop` | 21,886,400 | 2.3736 | 2.73% | 2.3736 |
| `Order.is_contingent` | 4,353,364 | 2.0223 | 2.32% | 2.6449 |
| `Order.limit` | 22,017,994 | 1.9712 | 2.26% | 1.9712 |
| `Trade.size` | 17,306,434 | 1.6130 | 1.85% | 1.6130 |
| `Trade.value` | 2,869,030 | 1.5677 | 1.80% | 3.7205 |
| `Trade.entry_price` | 13,797,548 | 1.2887 | 1.48% | 1.2887 |
| `_Broker.margin_available.<locals>.<genexpr>` | 2,895,354 | 1.2241 | 1.41% | 4.9447 |
| `_Broker._position_size.<locals>.<genexpr>` | 3,302,295 | 1.1507 | 1.32% | 1.4569 |

### 對原生引擎的建議

1. 先依 #44 建立市價單、核心狀態與基本帳務；它們是差分驗證和後續撮合的基礎。
2. 效能重點是 #45 的 `_process_orders`：bracket workload 中大量 Order getter、訂單掃描與觸發檢查都應留在 Rust 核心內完成，避免每次檢查都跨回 Python 代理物件。公開物件介面仍依架構規格保留。
3. #46 的部位彙總、未實現損益及 margin 計算也是重要熱點，尤其 generator、`sum` 與 Trade 欄位存取；實作順序仍依 #44 → #45 → #46，各批立刻做差分驗證。
4. SMA 有顯著成本留在 Python：`Backtest.run`、`crossover`、資料／指標切片與 descriptors。只換 Broker 的整體加速空間有限，不能引用舊 engine 64% 當作可移植比例；bracket 則較適合展示 Broker 移植的效益。
5. 不在 #12 順便修改策略、資料層、既有 Python bug 或移植迴圈。以本次熱點決定核心內部責任，實際倍率與跨語言成本留待 #50 量測。

## 驗證與交付狀態

- 5 個完整 case，共 15 次未插樁執行、10 次 cProfile；每個 case 的完整交易、equity curve 和公開 stats fingerprints 相同。另完成 1,000 bars 的兩種 workload 冒煙驗證。
- 使用獨立的 AST 行號分類與 `pstats` 重新計算 10 份原始 profile，核對全部分類、exclusive 加總、Amdahl 公式及 source／runner hashes；結果見 `issue-12-verification.json`。
- 新增的 runner 與 verifier 通過 flake8。
- JSON 是機器可讀資料；10 份 `.prof` 保留完整呼叫資訊，非只有報告所列的前幾名。
- 這些測量沒有修改 engine，因此未重跑不相關的完整回歸測試。
- #12 的分析與驗證內容已備妥；PR review 與 Issue 驗收狀態以 GitHub 為準。
