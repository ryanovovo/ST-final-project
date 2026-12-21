"""Slide 4 (@ryanovovo)."""
from build_final import ORANGE, PALE, TEAL, WHITE, add_box, add_text, connect

TITLE = 'Test Strategy: How We Chose Test Cases'
SPEECH = [
    '測試案例怎麼選？我們列出 34 個風險來排優先順序，只要結果算錯卻不會報錯，影響就評為高。挑案例則用三種技術。',
    '第一是等價類別。以下單數量為例，小於等於 0 和不是整數的會被拒絕，0 到 1 之間代表資金比例，正整數代表單位數。'
    '我們也把 coverage 沒跑到的分支對回類別，發現重要的缺口集中在空單，也就是先賣後買：一般先買後賣的多單有測，對應的空單卻沒有，所以補上。',
    '第二是邊界值。數量剛好是 1 就是買一單位，比 1 小一點點就變成資金比例。'
    '成本剛好等於可用保證金要成交，多一單位就取消。我們最喜歡的是橘色這一格：'
    'Python 的 1.0 整除 0.1 是 9，不是 10，因為 0.1 沒辦法用浮點數精確表示。'
    '如果 Rust 先除再取整數，就會多買一單位，而且不會報錯。',
    '第三是 fuzzing，找我們沒想到的組合。我們用程式隨機產生 200 個策略，每次 CI 都用兩個引擎跑一遍，逐根比對。'
    '每個策略都有編號，失敗了可以單獨重播。下一頁會講到的 20 和 20.0，就是這樣找到的。',
]
SOURCES = (
    'doc/test-strategy.md 第 2–4 節（34 個風險、B7、B8、B9）；PR #54、#55（空單）、#97（邊界）、'
    '#91（test_margin_capacity_accepts_equality_and_rejects_one_unit_over、'
    'test_fractional_size_includes_fixed_fee_and_float_floor_division）；'
    'backtesting/test/test_native_random.py（預設 200 個隨機策略，使用 GOOG 資料的隨機區段，`--case` 可單獨重播）。'
    '另外有 cargo-fuzz 以獨立的簡化帳務模型檢查 Rust 引擎，每次 CI 跑 20 秒；'
    'Hypothesis 則產生行情與設定。'
)


def draw(s):
    """One row per technique, each with a case from the project."""
    for y, name in ((2.1, 'Equivalence\npartitioning'), (3.1, 'Boundary\nvalues'), (4.1, 'Fuzzing')):
        add_box(s, name, 0.8, y, 1.6, 0.85, TEAL, WHITE, 14, True)

    # the four classes of the order size, in numeric order
    for i, (text, fill) in enumerate((('size ≤ 0\nRejected', 'F2F2F2'), ('0 < size < 1\nFraction of funds', PALE),
                                      ('1, 2, 3, …\nUnits', PALE), ('1.5, 2.5, …\nRejected', 'F2F2F2'))):
        add_box(s, text, 2.6 + i * 1.72, 2.1, 1.64, 0.85, fill, size=13)
    for x, w, text in ((2.6, 2.25, 'size = 1: one unit\nJust below 1: fraction'),
                       (4.93, 2.5, 'Cost = free margin: fills\nOne more unit: canceled')):
        add_box(s, text, x, 3.1, w, 0.85, size=13)
    add_box(s, '1.0 // 0.1\n9 units, not 10', 7.51, 3.1, 1.89, 0.85, ORANGE, WHITE, 13, True)
    steps = [add_box(s, text, 2.6 + i * 2.4, 4.1, 2.0, 0.85, size=13)
             for i, text in enumerate(('Random orders,\ncancels, closes', 'Python engine\nand Rust engine',
                                       'Compare every bar;\nreplay by number'))]
    connect(s, steps[0], steps[1])
    connect(s, steps[1], steps[2])
    add_text(s, 'We rated 34 risks. High impact = wrong result without an error.',
             0.8, 5.1, 8.6, 0.28, 13)
