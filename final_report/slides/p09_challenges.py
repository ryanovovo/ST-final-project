"""Slide 9 (@fakraze)."""
from pptx.enum.text import PP_ALIGN

from build_final import (
    GREY, INK, ORANGE, PALE, PERF, TEAL, WHITE, add_box, add_text, bullets, connect)

TITLE = 'Challenges & Lessons Learned'
SPEECH = [
    '接下來是我們實際遇到的三個困難，還有學到的事。',
    '第一個是證明等價。交易和績效都一樣，不代表行為一樣。有一張停損單，Python 的 size 是整數 20，Rust 是浮點數 20.0。'
    '只比數值會通過，加上型別檢查之後，隨機比對才抓到。所以什麼叫做一樣，包括型別，要在實作之前先定義清楚。',
    '第二個是原版的怪行為。例如破產的時候，原版會跳著平倉，四筆交易只平掉第一筆和第三筆。'
    '還有同一根 K 棒會重跑撮合，以及保證金不足的警告發出時，反向的交易已經平掉，訂單卻還在佇列裡。'
    '看起來像 bug，但 oracle 就是這樣，所以我們照樣重現，不能順手修掉。',
    '第三個是效能。移植之前，我們用 profiling 估計，下單最多的情況最多可以快大約 17 倍。'
    f"結果引擎這一段快了 {PERF['engine_x']:.1f} 倍，總時間卻只快 {PERF['e2e_x']:.2f} 倍，"
    '因為策略每次讀訂單，Python 端的物件都要重新建立，成本就從引擎搬到了策略。'
    '所以估計和感覺都不算數，要相信實際執行的證據。',
]
SOURCES = (
    'PR #91 留言 7509949408、PR #103、#104（20 與 20.0）；doc/architecture.md 第 5 節第 2、3、6 項（破產、同根重跑、'
    'FIFO 平倉不復原）；rust/README.md（警告回呼看得到尚未移除的訂單）；'
    'benchmarks/results/issue-12-analysis.md（10 萬根 bracket_orders 的模型上限 17.69×，假設其餘成本不變）；'
    'benchmarks/results/issue-50-analysis.md 第 1、2 節（100 萬根；21.5× 是階段時間的比值，不是 Rust 核心單獨的加速）。'
)


def draw(s):
    columns = ((0.8, 2.1), (3.2, 3.0), (6.5, 2.7))
    for (x, w), head in zip(columns, ('Challenge', 'What we met', 'Lesson')):
        add_text(s, head, x, 2.05, w, 0.28, 14, GREY, True, PP_ALIGN.CENTER)
    for i, texts in enumerate((
        ('Proving\nequivalence', '20 vs 20.0: equal value,\ndifferent type',
         'Define comparison rules\nbefore implementing'),
        ('Keeping\nv0.6.6 quirks', 'Bankruptcy closes only\nevery other trade', 'Reproduce the oracle,\ndo not fix it'),
        ('Making it\nfaster',
         f"Engine phase {PERF['engine_x']:.1f}× faster,\ntotal {PERF['e2e_x']:.2f}× (bracket orders)",
         'Trust executable evidence,\nnot estimates'),
    )):
        boxes = [add_box(s, text, x, 2.38 + i * 0.82, w, 0.68, fill, color, 14, bold)
                 for (x, w), text, (fill, color, bold) in zip(
                     columns, texts, ((PALE, INK, True), ('F2F2F2', INK, False), (TEAL, WHITE, True)))]
        connect(s, boxes[0], boxes[1])
        connect(s, boxes[1], boxes[2])
    bullets(s, [[('Same trades and same profit are ', None), ('not enough to prove equivalence', ORANGE)]],
            0.8, 4.95, 8.4, 0.4, size=16)
