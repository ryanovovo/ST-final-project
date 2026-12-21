"""Slide 10 (@yangerder)."""
from build_final import ORANGE, PERF, TEAL, TOTAL, bullets

TITLE = 'Conclusion'
SPEECH = [
    f'總結一下。在我們承諾支援的範圍內，{TOTAL[1]} 個驗收案例兩個引擎都一致，沒有未解釋的不一致。'
    '1 個差異有記錄、有共識，不支援的功能會明確拒絕。',
    '這個結論不是靠單一一種測試。覆蓋率找到沒跑到的空單，mutation testing 找到沒驗證的邊界，'
    '隨機比對找到 20 和 20.0 的型別差異，每一種都補上了其他方法看不到的地方。',
    f"在這個前提下，下單最多的情況快了大約 {PERF['e2e_x']:.0f} 倍，下一個瓶頸在 Python 和 Rust 的交界。"
    '下一步要優化 Python 和 Rust 之間的 order proxy，完成後重新執行差分驗收，''並持續確認記憶體成本。以上是我們的報告，謝謝大家。',
]
SOURCES = '彙整前面各頁。'


def draw(s):
    bullets(s, [
        [(f'{TOTAL[1]} cases matched, 0 unexplained mismatches', TEAL)],
        [('1 accepted difference, 6 unsupported cases ', None), ('rejected', TEAL)],
        [('Different tests found ', None), ('different gaps', TEAL)],
        [(f"About {PERF['e2e_x']:.0f}× faster ", TEAL), ('on the order-heavy workload', None)],
        [('Next: ', None), ('cache order proxies; rerun differential tests', ORANGE)],
    ], 0.8, 2.3, 8.4, 3.0)
