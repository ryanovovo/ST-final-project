"""Slide 6 (@fakraze)."""
from build_final import INK, ORANGE, PALE, TEAL, WHITE, add_box, add_table, bullets, connect

TITLE = 'Open Source Contribution: 13 Bugs Found'
UPSTREAM_CHECKED = '2026-12-20'
SPEECH = [
    '除了 Rust 引擎，我們檢視原版程式的時候，也找到 13 個 bug。它們都在撮合引擎之外，'
    '兩個引擎共用同一份程式，所以修正不會影響 oracle。',
    '我們修了其中 3 個。第一個是 index 不是日期的時候，在 pandas 3 上會崩潰；第二個是有交易、但沒有回撤的時候，畫圖會崩潰。'
    '這兩個已經送 pull request 給原作者，到 12 月 20 日都還是 open，沒有收到維護者的回應，所以我們只能說已經送出，不能說被接受。',
    '第三個最容易誤導人：resample_apply 把小時資料換成週線的時候，會提前看到還沒發生的收盤價，讓績效看起來比較好。'
    '這個在我們的 repo 修好了，還沒有送到上游。',
    '剩下 10 個刻意不修，讓程式維持原版 0.6.6 的行為，但是寫了 27 個 expected failure 的重現測試。'
    '以後有人修好，測試會主動提醒我們。',
]
SOURCES = (
    f'issue #14–#22、#35–#38（共 13 張）；修正 PR #57、#71、#83；重現測試 PR #69、#82（TestKnownBugs，27 個）。'
    f'kernc/backtesting.py PR #1446、#1447 於 {UPSTREAM_CHECKED} 以 gh 查詢：open、沒有留言或 review。'
    '同一個 index 崩潰另有他人的 open PR #1410、#1435。#15 的上游 PR 由 #87 追蹤，暫緩送出。'
    '#22 的畫圖崩潰在 pandas 2.2.3 不會發生，pandas 3 才會（issue #22）。報告前請再查一次狀態。'
)


def draw(s):
    steps = [add_box(s, text, 0.8 + i * 3.0, 2.1, 2.6, 0.6, fill, color, 16, True)
             for i, (text, fill, color) in enumerate((('13 bugs found', PALE, INK),
                                                      ('3 fixed in our repo', TEAL, WHITE),
                                                      ('2 submitted upstream', ORANGE, WHITE)))]
    connect(s, steps[0], steps[1])
    connect(s, steps[1], steps[2])
    add_table(s, [
        ('Bug in the Python code', 'In our repo', 'Upstream PR'),
        ('Non-datetime index crashes on pandas 3', 'Fixed (#57)', '#1447, open'),
        ('Plot crashes when there is no drawdown', 'Fixed (#71)', '#1446, open'),
        ('resample_apply leaks future prices', 'Fixed (#83)', 'Not submitted yet'),
        ('10 others', '27 expected-failure tests', '–'),
    ], (4.1, 2.5, 2.0), 0.8, 2.9, 0.34, size=13,
        accents={(1, 1): TEAL, (2, 1): TEAL, (3, 1): TEAL, (1, 2): ORANGE, (2, 2): ORANGE})
    bullets(s, [
        [('Both PRs: ', None), (f'no maintainer response as of {UPSTREAM_CHECKED}', ORANGE)],
        [('All 13 are ', None), ('outside the matching engine', TEAL)],
    ], 0.8, 4.72, 8.4, 0.65, size=15, gap=4)
