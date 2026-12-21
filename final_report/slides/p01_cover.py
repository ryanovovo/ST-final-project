"""Slide 1 (@ryanovovo)."""
from build_final import add_text
from build_deck import COVER, add_cover  # after build_final, which adds ../ppt to the path

TITLE = ' '.join(COVER['title'])
SPEECH = [
    '大家好，我們是第二組，選的是 Category 1，開源貢獻。我們的對象是 backtesting.py，'
    '一個開源的 Python 回測框架，用歷史行情測試交易策略。',
    '這次專題，我們補強它的測試，並把撮合引擎改用 Rust 重寫。今天主要想講的不是它快了多少，'
    '而是我們怎麼確認重寫之後，行為沒有被改掉。',
]
SOURCES = '課程專題 issue #51、roadmap issue #52。'


def draw(s):
    add_cover(s)
    add_text(s, 'Category 1: Open Source Contribution\ngithub.com/ryanovovo/ST-final-project',
             0.9, 4.05, 8.4, 0.6, 14)
