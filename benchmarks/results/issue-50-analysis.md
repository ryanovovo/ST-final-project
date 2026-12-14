# Issue #50：Python／Rust 效能與 API 邊界分析

## 結論

在相同 commit、資料、參數與輸出下，Rust 引擎的端到端中位數比 Python 快
**1.44–2.36×**；本次針對已初始化 Broker 的微基準則顯示，每根 K 棒的 Broker
處理由 **1,654.5 ns 降至 272.0 ns（6.08×）**。兩者並不矛盾：端到端時間還包含
策略、資料切片與統計產生，這些共同成本會稀釋 Broker 的加速。

代價是目前 Rust 引擎的峰值 RSS 增量較高，為 Python 的 **1.46–2.73×**。此外，
`Order.size`、`Trade.size` 與 `Position.size` 這類細粒度公開屬性每次都跨越
Python/Rust 邊界，因此單次讀取比純 Python 物件慢；應避免在策略熱迴圈中重複讀取
相同屬性，或把批次工作留在 Rust 內部。

## 環境與 Release 模組驗證

本次微基準在 `perf/issue-50-final`、commit
`c3a6ad838337c3f490df13eb7118980d9d795c12` 執行。

| 項目 | 值 |
|---|---|
| CPU | 12th Gen Intel Core i5-12500H，16 logical CPUs |
| OS | WSL2 Linux 6.18.58.1，glibc 2.35，x86_64 |
| Python | 3.12.16，Clang 23.1.3 |
| Rust | rustc 1.100.0 (2026-11-09) |
| Python 套件來源 | `/home/yang/school-projects/ST-final-project/backtesting/__init__.py` |
| 原生模組來源 | `/home/yang/school-projects/ST-final-project/backtesting/_native.cpython-312-x86_64-linux-gnu.so` |
| 套件版本 | `0.6.7.dev66+gc3a6ad838` |
| 編譯設定 | `maturin build --release`；ELF build-id `cdf733dc2184ea22c4837c248f8187b332f64e51` |
| Wheel SHA-256 | `d5f05317f6123a323437c20c6b5fafcd63425b05fa5763c0e0795222710772f8` |
| `_native` SHA-256 | `a07736c4d1bb23b7fa062b19ea8d6358d99b4a502b8d7621dec9a88d16087151` |
| Wheel 內 `_native` SHA-256 | `a07736c4d1bb23b7fa062b19ea8d6358d99b4a502b8d7621dec9a88d16087151`（程式強制比對） |
| 功能煙霧測試 | `create_broker` 建立 `backtesting._native.Broker`，cash=10000、equity buffer=4 |

先用 `uv sync --locked` 還原鎖定相依套件，再以 `--no-deps` 安裝 Wheel。因 repo
根目錄中的舊 Dev `.so` 會遮蔽 site-packages，量測前將已安裝 Wheel 內、雜湊相同的
Release `.so` 放入原始碼樹的忽略建置產物位置。沒有修改 Python 或 Rust 引擎原始碼。

## 端到端既有基準

下表只比較相同 commit `5fed0c5`、同機器所產生的
`python-0.6.6-59-g5fed0c5-20261211T054043Z.json` 與
`rust-0.6.6-59-g5fed0c5-20261211T054933Z.json`。每格為 5 次執行的中位數。

| 工作負載 | Bars | Python (s) | Rust (s) | Rust 加速 | Python RSS (MiB) | Rust RSS (MiB) | Rust/Python RSS |
|---|---:|---:|---:|---:|---:|---:|---:|
| noop | 10,000 | 0.0202 | 0.0128 | 1.57× | 1.71 | 2.59 | 1.51× |
| noop | 100,000 | 0.1387 | 0.0588 | 2.36× | 8.38 | 19.45 | 2.32× |
| noop | 1,000,000 | 1.4419 | 0.6265 | 2.30× | 70.19 | 191.60 | 2.73× |
| sma_cross | 10,000 | 0.0512 | 0.0356 | 1.44× | 2.25 | 3.41 | 1.51× |
| sma_cross | 100,000 | 0.4189 | 0.2633 | 1.59× | 13.83 | 21.81 | 1.58× |
| sma_cross | 1,000,000 | 4.1196 | 2.6423 | 1.56× | 125.32 | 207.00 | 1.65× |
| bracket_orders | 10,000 | 1.1027 | 0.5926 | 1.86× | 3.40 | 5.11 | 1.50× |
| bracket_orders | 100,000 | 14.9630 | 7.3907 | 2.02× | 34.21 | 50.45 | 1.47× |
| bracket_orders | 1,000,000 | 141.9733 | 72.0349 | 1.97× | 349.64 | 509.83 | 1.46× |

三份歷史 Python JSON 涵蓋 macOS arm64、兩個 WSL2 x86_64 環境與不同 commit。
它們保留為跨機器趨勢資料，但不能把時間差直接歸因於引擎：硬體、OS、Python 版本及
程式版本同時改變。上述速度比只使用同機、同 commit 的成對資料。

## Broker 與公開 API 微基準

工具：`benchmarks/profile_boundary.py`；修正後的完整結果：
`benchmarks/results/issue-50-boundary-20261214T164625762543Z.json`。第一輪
`issue-50-boundary.json` 保持原樣。工具預設以 UTC timestamp 產生新檔，且無論預設或
`--output` 都使用 exclusive create；目標存在時會在量測前失敗，不會覆寫結果。

### 方法與公平性

- 兩引擎使用完全相同的 100,000 根確定性 OHLC 資料、cash 與策略狀態。
- 狀態包含一筆 7-unit 活躍交易及一筆 3-unit 未成交限價單。
- Broker 測量只包住每次 `_Broker.next`／`_RustBroker.next`，排除 Backtest 建構與
  最終統計；每個引擎先暖機一次，再獨立重建狀態執行 7 次。
- 屬性測量先暖機 1,000 次；每組執行 200,000 次，共 7 組，回報中位數、標準差、
  變異係數（CV）與所有 raw runs。
- 每個 timed region 前 `gc.collect()`，量測期間停用 GC；計時器為
  `time.perf_counter_ns()`。
- `finalize_trades=False`，所以 `_trades` 的 closed-trade 數為 0；這不是活躍交易證據。
  工具另外斷言並序列化每次執行的公開狀態：一筆 size=7、entry bar=1、尚未退出的
  active trade；一筆 size=3、limit=1、非 contingent 的 pending order；以及 size=7
  的 long Position。
- Python/Rust 的 equity/closed-trades 輸出指紋均為 `60ca287d…d3e72a`，上述活躍
  Broker 狀態指紋均為 `5b6ba34c…e8bf49`；7 次執行與兩引擎都必須一致，否則失敗。

### 結果

| Broker 每棒 | 中位數 (ns) | 標準差 (ns) | CV |
|---|---:|---:|---:|
| Python | 1,654.5 | 33.0 | 1.99% |
| Rust | 272.0 | 14.6 | 5.35% |

Rust Broker 每棒快 **6.08×**。此值是「已有一筆交易與未成交單」的 broker-only
成本，不應直接當成任意策略的端到端加速比。

| 讀取操作 | Python 中位數 (ns) | Rust 公開 API (ns) | 直接 `_core` (ns) |
|---|---:|---:|---:|
| `Order.size` | 36.6 | 125.1 | `order`: 67.6；type flag: 52.0 |
| `Trade.size` | 35.1 | 130.1 | `trade_source`: 75.3；type flag: 53.2 |
| `Position.size` | 46.1 | 78.8 | `position_size`: 45.7 |

Rust 公開代理分別約為純 Python 的 **3.42×、3.71×、1.71×** 時間。`Order` 與
`Trade` 的公開屬性需要一次資料呼叫加一次型別旗標呼叫；兩個 `_core` 中位數相加後
幾乎可解釋公開 API 的總成本。`Position.size` 則是一個 `_core` 呼叫加 Python
property 包裝。這表示主要成本不是 Rust 計算，而是細粒度 FFI 往返與 Python 物件轉換。

## 記憶體解讀

Rust 的 peak RSS 增量在所有 9 組既有基準都較高。noop 1,000,000 bars 的差距最大
（191.60 vs 70.19 MiB），顯示 Rust 端持有的 per-bar buffer/跨語言資料副本在低策略
成本時特別明顯。bracket workload 的絕對 RSS 也較高，但比例縮小到約 1.46×，因
Python 端交易與統計物件本身已占用更多記憶體。RSS 是整個 process 的高水位，不能
精確分解 allocator、NumPy/Pandas 與 Rust heap；需用 heap profiler 才能做歸因。

## 限制

- 微基準測的是一種穩定狀態，沒有涵蓋大量成交、SL/TP 重處理或破產路徑。
- `perf_counter_ns` 包裝器本身會對兩引擎加入相同的兩次 timer 呼叫；對很快的 Rust
  路徑，其相對影響較大，因此 6.08× 是含共同探針成本的保守觀察值。
- Python `Position.size` 有一次 OS scheduling outlier，CV 為 16.8%；報告使用中位數，
  JSON 保留全部 runs。其餘公開/`_core` 測量 CV 約 2.3–4.2%。
- Wheel 的 distribution metadata 是 `0.1.0`，專案原始碼版本是
  `0.6.7.dev66+gc3a6ad838`；本報告以 commit、Wheel/`.so` 雜湊與 ELF build-id
  識別實際測試產物，避免只靠版本字串。
- 現有 `issue-50-boundary.json` 與
  `issue-50-boundary-20261214T164625762543Z.json` 產生時，工具尚未把自身 SHA-256
  寫入 JSON，因此不能用後來修改過的腳本雜湊冒充當時量測版本。從下一次新量測起，
  JSON 的 `environment.benchmark_script` 會記錄實際執行腳本的相對路徑與 SHA-256。

## 重現指令

```bash
cd /home/yang/school-projects/ST-final-project
uv sync --locked
maturin build --release --manifest-path rust/Cargo.toml \
  --interpreter .venv/bin/python
uv pip install --python .venv/bin/python --reinstall --no-deps \
  rust/target/wheels/backtesting-0.1.0-cp312-cp312-manylinux_2_34_x86_64.whl
cp .venv/lib/python3.12/site-packages/backtesting/_native.cpython-312-x86_64-linux-gnu.so \
  backtesting/_native.cpython-312-x86_64-linux-gnu.so
TQDM_DISABLE=1 .venv/bin/python -m benchmarks.profile_boundary \
  --bars 100000 --repeat 7 --loops 200000
```

最後一行不指定 `--output` 時會自動建立 timestamp 檔名。若指定 `--output`，也必須是
不存在的新路徑；工具不提供覆寫選項。品質驗證指令見本次工作交付摘要。
