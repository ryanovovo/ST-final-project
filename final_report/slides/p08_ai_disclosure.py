"""Slide 8 (@ryanovovo)."""
from pptx.enum.text import PP_ALIGN

from build_final import GREY, ORANGE, TEAL, add_box, add_table, add_text, bullets

TITLE = 'AI Disclosure: Trust Evidence, Not Summaries'
SPEECH = [
    '這次專題我們三個人都有使用 AI，工具是 Claude Code 和 ChatGPT、Codex，'
    '用來檢查程式碼，也用來起草程式、測試、文件和 code review。',
    '幫助最大的一次，是請 AI 把整個 code base 看過一遍，列出潛在的問題。'
    '我們確認並整理之後，變成前面提到的 13 張 bug issue。',
    '但是 AI 也會出錯。第一，有一種訂單，在開盤價直接跳過觸發價的時候，它把成交價寫錯，是另一個獨立的 agent 實際執行原版引擎才發現。'
    '第二，它寫的測試，期望值是從程式的輸出反推的，所以程式改壞了，測試還是會過，mutation testing 才抓出來。'
    '第三，我們的進度報告說 231 個案例全部一致，那也是 AI 寫的講稿，實際上是 223 個，後來組員對照驗收文件才發現。',
    '所以我們的原則是：不接受 AI 對自己工作的描述，只相信實際執行的結果和原始資料。',
]
SOURCES = (
    '工具與用途：issue #115 三位組員的回覆。程式檢查：#14–#22、#35–#38。'
    '三個錯誤：PR #72（成交價規則；組員 review 時又補正一次，PR #97 以 test_b17_stop_limit_after_a_gap 固定）、'
    'PR #56（test_position_close_portion）、PR #110 與 #112（231 與 223）。'
    '細節見期末報告 F 章。'
)


def draw(s):
    """How AI helped, where it was wrong, and how we noticed."""
    for x, w, head, text in ((0.8, 2.3, 'Tools', 'Claude Code,\nChatGPT / Codex'),
                             (3.25, 3.3, 'Used for', 'Code audit, code, tests,\ndocuments, reviews'),
                             (6.7, 2.7, 'Helped most', 'One audit led to\n13 bug issues')):
        add_text(s, head, x, 2.05, w, 0.28, 14, GREY, True, PP_ALIGN.CENTER)
        add_box(s, text, x, 2.36, w, 0.65, size=14)
    add_table(s, [
        ('AI mistake', 'How we caught it'),
        ('Wrong fill-price rule in our test strategy', 'Another agent ran the v0.6.6 engine'),
        ('Expected values derived from the output', 'Mutation testing: the mutant survived'),
        ('"All 231 cases match" in our progress report', 'A teammate checked the results: 223'),
    ], (4.4, 4.2), 0.8, 3.2, 0.4, size=14, accents={(r, 1): TEAL for r in (1, 2, 3)})
    bullets(s, [[('Our rule: ', None), ("trust test runs and sources, not the AI's own summary", ORANGE)]],
            0.8, 4.98, 8.6, 0.35, size=16)
