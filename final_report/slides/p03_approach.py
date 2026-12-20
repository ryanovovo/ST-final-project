"""Slide 3 (@fakraze)."""
from pptx.enum.text import MSO_ANCHOR

from build_final import ORANGE, TEAL, WHITE, add_box, bullets, connect

TITLE = 'Approach: Swap Only the Matching Engine'
SPEECH = [
    '我們用差分測試。圖左邊的行情、策略和設定都相同，先用 Python 引擎跑一次，再用 Rust 引擎跑一次。',
    '上面這條是原版 0.6.6，它實際的行為就是我們的標準答案，也就是 oracle。下面這條是待測的 Rust 版本。'
    '跑的時候，每一根 K 棒都記錄訂單、交易和現金，最後再比對兩邊的結果是不是一致。',
    '兩條路唯一的差別，是橘色這一塊。我們沒有整個重寫，只把撮合引擎搬到 Rust，也就是訂單撮合、部位和資金的計算，'
    '因為下單多的時候，這裡最花時間。策略、逐根 K 棒的迴圈和績效統計，兩邊用的是同一份 Python 程式。'
    '所以結果如果不一樣，問題就在撮合引擎或它和 Python 的介面。',
    '在支援範圍內，策略不用改，只要把 engine 設成 rust 就可以。'
    '如果用自訂函式計算手續費，Rust 引擎會在策略初始化前就明確報錯。',
]
SOURCES = (
    'doc/architecture.md 第 6 節；doc/differential-testing.md 第 2 節；rust/README.md；'
    'PR #64、#74、#91（三批實作）；benchmarks/results/issue-12-analysis.md（選撮合引擎的 profiling 依據）。'
    '逐根迴圈移到 Rust、自訂手續費函式、zero-copy、結果 pickle 屬延後範圍。'
)


def draw(s):
    data = add_box(s, 'Same input:\nprices,\nstrategy,\nsettings', 0.8, 2.6, 1.35, 1.2)
    compare = add_box(s, 'Compare\nevery bar:\norders,\ntrades, cash', 7.85, 2.6, 1.35, 1.2)
    for y, label, engine, fill in ((2.1, 'Oracle: backtesting.py v0.6.6', 'Matching engine\nin Python', TEAL),
                                   (3.25, "Under test: engine='rust'", 'Matching engine\nin Rust', ORANGE)):
        lane = add_box(s, label, 2.8, y, 4.4, 1.05, 'F2F2F2', size=12)
        lane.text_frame.vertical_anchor = MSO_ANCHOR.TOP
        python = add_box(s, 'Strategy, bar loop,\nstatistics in Python', 2.92, y + 0.33, 1.95, 0.6, WHITE, size=13)
        matching = add_box(s, engine, 5.33, y + 0.33, 1.75, 0.6, fill, WHITE, size=13, bold=True)
        connect(s, data, lane)
        connect(s, python, matching, both=True)
        connect(s, lane, compare)
    bullets(s, [
        [('Only the matching engine moves: ', None), ('orders, positions, cash', ORANGE)],
        [('Everything else is ', None), ('the same Python code', TEAL)],
    ], 0.8, 4.58, 8.4, 0.75, size=16, gap=6)
