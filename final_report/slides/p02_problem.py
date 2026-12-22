"""Slide 2 (@ryanovovo)."""
from build_final import GREY, ORANGE, TEAL, add_box, add_table, add_text, bullets, set_font

TITLE = 'Problem: A Wrong Backtest Raises No Error'
SPEECH = [
    '回測引擎最怕的不是當掉，而是算出一個看起來很合理、其實是錯的績效。',
    '我們做了一個小實驗。stop 買單是價格漲到指定價位才買進。原版判斷有沒有漲到，用的是大於等於，'
    '我們把它改成大於，只差一個字元。'
    '結果原版的 80 個測試全部通過，程式沒有任何錯誤訊息，可是同一個策略的報酬率從 53.6% 變成 59.4%。'
    '變高不代表變好，是算錯了。',
    '為什麼測試沒有發現？原版的 coverage 有 93%，看起來很高，但那只代表程式有跑過，不代表結果有檢查。'
    '我們用 mutation testing 故意改壞撮合引擎，每四個改動就有一個沒被發現。',
    '這就是我們的痛點：我們想用 Rust 重寫撮合引擎，但是現有的測試不一定能發現我們改壞了。'
    '所以我們的順序是先補強測試，再確認重寫之後行為不變，最後才談速度。',
]
SOURCES = (
    '實驗：v0.6.6 的 backtesting.py 第 890 行，多單的 `high >= stop_price` 改成 `high > stop_price`，'
    '2026-12-19 執行 `python -m backtesting.test`，80 個測試全部通過。'
    '策略：空手而且沒有掛單時，才以前一根的最高價下 stop 買單，成交後下一根平倉；使用內附的 GOOG 資料、無手續費、'
    'finalize_trades=True，報酬率 53.61%（88 筆交易）變成 59.45%（86 筆）。改動後報酬較高只是剛好，不是改進。'
    'Coverage 93.02%（Linux，行加分支）：benchmarks/results/coverage-gaps-0.6.6.md。'
    'Mutation score 74.66%（501 / 671），沒被發現的 170 個占 25.3%，其中 43 個沒有測試執行到，'
    '有些改動不影響行為：benchmarks/results/mutation-0.6.6.md。'
)


def draw(s):
    """One changed character passes the original tests but moves the profit."""
    add_text(s, 'We changed one character in v0.6.6', 0.8, 2.1, 4.9, 0.3, 14, GREY, True)
    add_table(s, [
        ('', 'Original', 'Changed'),
        ('Buy stop triggers when', 'high >= stop', 'high > stop'),
        ('The original 80 tests', 'All pass', 'All pass'),
        ('Error or warning', 'None', 'None'),
        ('Return of one strategy', '53.6%', '59.4%'),
    ], (2.3, 1.3, 1.3), 0.8, 2.45, 0.4, size=13, accents={(1, 2): ORANGE, (4, 2): ORANGE})
    for x, number, label, color in ((6.0, '93%', 'of the code\nran in the tests', TEAL),
                                    (7.75, '1 in 4', 'engine changes\nwent unnoticed', ORANGE)):
        card = add_box(s, f'{number}\n{label}', x, 2.45, 1.65, 2.0, size=13)
        set_font(card.text_frame.paragraphs[0].runs[0].font, 30, color, True)
    add_text(s, 'How strong were the tests?', 6.0, 2.1, 3.4, 0.3, 14, GREY, True)
    bullets(s, [[('Our goal: ', None), ('a Rust matching engine, and evidence that it behaves the same', TEAL)]],
            0.8, 4.8, 8.6, 0.4, size=16)
