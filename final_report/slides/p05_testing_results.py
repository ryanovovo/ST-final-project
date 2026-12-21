"""Slide 5 (@yangerder)."""
from build_final import GREY, INK, PALE, TEAL, add_box, add_text

TITLE = 'Key Results: Testing & Acceptance'
SPEECH = [
    '這一頁整理測試最重要的三個結果。',
    '第一，Python 引擎的 mutation score 從原本的 74.66% 提升到 90.01%。'
    '我們不只是增加測試數量，而是針對 mutation testing 找到的漏洞補上邊界案例。',
    '第二，正式差分驗收共 231 列，其中 223 列兩個引擎完全一致。'
    '另外有 1 列已知且接受的差異、6 列明確不支援，以及 1 列故意注入錯誤來驗證測試框架。'
    '沒有未解釋的不一致。',
    '第三，隨機測試發現 Python 回傳整數 20，Rust 卻回傳浮點數 20.0。'
    '雖然數值相等，但策略能觀察到型別差異。修正後已加入回歸測試。',
    '這說明覆蓋率、mutation testing 和差分測試各自能找到不同種類的問題。',
]
SOURCES = (
    'benchmarks/results/mutation-0.6.6.md；PR #97、#123（mutation）；'
    'doc/issue-47-differential-validation.md（231 列驗收）；'
    'PR #104（20 與 20.0 型別修正）。'
)


def draw(s):
    """Testing strength, acceptance, and an observable type bug."""
    add_text(s, 'PYTHON MUTATION SCORE', 0.8, 2.05, 4.0, 0.3,
             13, GREY, True)
    add_box(s, '74.66%  →  90.01%', 0.8, 2.45, 4.0, 0.78,
            fill=PALE, color=INK, size=24, bold=True)
    add_text(s, 'Baseline → targeted boundary tests', 0.8, 3.36,
             4.0, 0.45, 13)

    add_text(s, 'DIFFERENTIAL ACCEPTANCE', 5.1, 2.05, 4.2, 0.3,
             13, GREY, True)
    add_box(s, '223 / 231 matched', 5.1, 2.45, 4.2, 0.78,
            fill=PALE, color=INK, size=22, bold=True)
    add_text(s, '1 known difference · 6 unsupported · 1 fault check',
             5.1, 3.36, 4.2, 0.55, 12)

    add_text(s, 'REAL INCONSISTENCY: 20 vs 20.0', 0.8, 4.15,
             8.5, 0.35, 15, INK, True)
    add_box(s, 'Python: 20 (int)     Rust before fix: 20.0 (float)',
            0.8, 4.58, 8.5, 0.62,
            fill='F2F2F2', color=INK, size=17)
    add_text(s, 'Equal value, different observable type; fixed and regression-tested.',
             0.8, 5.29, 8.5, 0.35, 13, TEAL)
