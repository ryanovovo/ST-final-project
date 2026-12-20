"""Slide 7 (@yangerder)."""
from build_final import MID, ORANGE, PERF, TEAL, add_table, add_text, bullets, chart

TITLE = 'Performance: The Cost Moved'
P, R, T = PERF['python'], PERF['rust'], PERF['total']
SPEECH = [
    '再來是效能。一百萬根 K 棒，三種工作負載的總時間都變快，'
    f"大約是 {min(t['python'] / t['rust'] for t in T.values()):.1f} 到 "
    f"{max(t['python'] / t['rust'] for t in T.values()):.1f} 倍。",
    f"最值得看的是右邊下單最多的情況。引擎這一段從 {P['engine_s']:.0f} 秒降到 {R['engine_s']:.1f} 秒，"
    f"大約 {PERF['engine_x']:.1f} 倍。可是策略這一段從 {P['strategy_s']:.1f} 秒變成 {R['strategy_s']:.1f} 秒，"
    f"所以總時間只快了大約 {PERF['e2e_x']:.0f} 倍。成本沒有消失，是從引擎搬到了策略。",
    '原因是什麼？我們在另一台機器上把策略的時間拆開來量，多出來的時間有 82.0% 花在讀取訂單清單，'
    '因為每讀一次，Python 端的 order 物件都要重新建立。'
    '快取用的是弱參考，清單一丟掉，物件就被回收，下次又要重來。'
    '接著在那台機器上做實驗：讓這些物件不被回收，多出來的策略時間少了 88%，'
    '總時間從快 2 倍變成快 8 倍。這只是實驗，引擎還沒有這樣改。'
    '所以下一步要改的不是撮合，而是兩個語言之間的介面。',
]
SOURCES = (
    'benchmarks/results/python-0.6.6-59-g5fed0c5-*.json、rust-0.6.6-59-g5fed0c5-*.json（PR #105；'
    '同一台機器，總時間為 5 次未插樁執行的中位數，分段來自另外 1 次插樁執行，所以分段加總與總時間略有出入）。'
    f"九組總時間倍率 {PERF['speed_range'][0]:.2f}–{PERF['speed_range'][1]:.2f}×，"
    f"bracket 一百萬根：引擎段 {PERF['engine_x']:.1f}×、策略段慢 {PERF['strategy_x']:.1f}×、"
    f"總時間 {PERF['e2e_x']:.2f}×。"
    '口徑限制：runner 把 Python 的 new_order 算進引擎段，Rust 的下單則留在策略段，'
    '所以引擎段倍率是分段時間比，不是 Rust 核心的獨立加速。'
    '機器是 i5-13600K，Rust 引擎是 release 建置；兩者 JSON 都沒有記錄，是事後在原機器上確認的'
    '（benchmarks/results/issue-50-analysis.md 資料來源與第 3 節）。JSON 也沒有記錄機器當時是否閒置。'
    '重建 proxy 的原因：ryanovovo 在 PR #109 的 review 以 cProfile 指出；實驗見 '
    'benchmarks/results/issue-50-analysis.md 2.1、2.2（i5-11300H，release 建置，3 次中位數）：'
    '一百萬根時，策略段多出的時間有 82.0% 來自讀取訂單清單 list(self.orders)；'
    '一百萬根 Python 446.09 s、Rust 219.06 s（2.04×）、保留 proxy 53.30 s（8.37×），'
    '三者交易數與最終資金相同；保留 proxy 沒有跑過差分測試。'
)


def draw(s):
    label = {'noop': 'No orders', 'sma_cross': 'SMA cross', 'bracket_orders': 'Bracket orders'}
    rows = [('1M bars', 'Python', 'Rust', 'Speedup')]
    for name, t in PERF['total'].items():
        rows.append((label[name], f"{t['python']:.1f} s", f"{t['rust']:.1f} s",
                     f"{t['python'] / t['rust']:.1f}×"))
    add_table(s, rows, (1.45, 0.85, 0.8, 0.95), 0.8, 2.15, 0.36, size=12, numeric_from=1,
              accents={(r, 3): TEAL for r in (1, 2, 3)})
    p, r = PERF['python'], PERF['rust']
    add_text(s, 'Across 9 cases (3 workloads × 3 sizes):\n1.44–2.36× end-to-end speedup',
             0.8, 3.73, 4.1, 0.5, 13, TEAL, True)
    bullets(s, [
        [('Engine phase: ', None), (f"{PERF['engine_x']:.1f}× faster", TEAL)],
        [('Strategy phase: ', None), (f"{p['strategy_s']:.1f} → {r['strategy_s']:.1f} s", ORANGE)],
        [('82% of added strategy cost (2nd machine): ', None), ('order proxy rebuilds', ORANGE)],
    ], 0.8, 4.3, 4.1, 1.15, size=14, gap=5)
    total = PERF['total']['bracket_orders']
    chart(s, {
        'kind': 'bar_stacked', 'title': 'Bracket Orders, 1M Bars (s)',
        # bar charts draw the first category at the bottom
        'categories': [f"Rust  {total['rust']:.0f} s", f"Python  {total['python']:.0f} s"],
        'series': [(name, [round(r[k], 1), round(p[k], 1)], color) for name, k, color in (
            ('Engine', 'engine_s', TEAL), ('Strategy', 'strategy_s', ORANGE), ('Statistics', 'stats_s', MID))],
        'number_format': '0', 'label_format': '[<5]"";0',
    }, 4.95, 2.0, 4.45, 3.35)
