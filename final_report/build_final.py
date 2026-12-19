"""Build final.pptx (cover + eleven slides) and 演講稿.md from ../ppt/template.pptx.

Run through make.sh (needs python-pptx). Performance and Rust mutation figures
are computed from the JSON files in benchmarks/results/. The other figures are
transcribed; each slide's `sources` names the document they come from.
"""
import json
import re
import sys
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'ppt'))
from build_deck import (  # noqa: E402  (the progress deck's helpers)
    COVER, GREY, INK, ORANGE, TEAL, add_bullets, add_chart, add_cover, set_font)

RESULTS = HERE.parent / 'benchmarks' / 'results'
WHITE, PALE, RULE, MID = 'FFFFFF', 'E8F4F2', 'D9D9D9', 'A6A6A6'
UNITS_PER_SECOND = 4.5  # same speaking rate as the progress script
UPSTREAM_CHECKED = '2026-12-18'

# doc/issue-47-differential-validation.md, "Acceptance inventory totals"; identical to
# acceptance.json of master CI run 49472757114 (997716d, clean tree).
# scope, rows, matched, known difference, unsupported, mismatch/failed
ACCEPTANCE = [
    ('Market orders, accounting (#44)', 71, 71, 0, 0, 0),
    ('Limit, stop, SL/TP (#45)', 63, 63, 0, 0, 0),
    ('Margin, partial close, bankruptcy (#46)', 82, 82, 0, 0, 0),
    ('Exceptions and odd inputs (#23)', 8, 7, 1, 0, 0),
    ('Declared unsupported', 6, 0, 0, 6, 0),
    ('Injected fault (framework check)', 1, 0, 0, 0, 0),
]
TOTAL = tuple(sum(row[i] for row in ACCEPTANCE) for i in range(1, 6))
# 223 matched + 1 known difference + 6 unsupported + 1 framework check = 231
assert TOTAL == (231, 223, 1, 6, 0) and TOTAL[0] == sum(TOTAL[1:]) + 1


# Killed Python mutants out of 671, same scope each time. The first three are in
# mutation-0.6.6.md; 604 is only in PR #97 and its merge commit 0c6c7d1.
PYTHON_MUTANTS = [round(100 * killed / 671, 2) for killed in (501, 518, 519, 604)]


def load_results(engine):
    path, = RESULTS.glob(f'{engine}-0.6.6-59-g5fed0c5-*.json')
    return {(r['workload'], r['bars']): r for r in json.loads(path.read_text())['results']}


def performance():
    python, rust = load_results('python'), load_results('rust')
    assert python.keys() == rust.keys() and len(python) == 9
    for key in python:  # both engines must have done the same work
        assert python[key]['trades'] == rust[key]['trades']
        assert python[key]['equity_final'] == rust[key]['equity_final']

    def ratios(metric, top, bottom):
        return {k: top[k][metric]['median'] / bottom[k][metric]['median'] for k in python}

    key = ('bracket_orders', 1_000_000)
    p, r = python[key]['breakdown'], rust[key]['breakdown']
    speedup = ratios('total_s', python, rust)
    memory = ratios('peak_rss_increase_mb', rust, python)
    return {
        'python': p, 'rust': r, 'speedup': speedup, 'memory': memory,
        'total': {name: {e: d[name, 1_000_000]['total_s']['median']
                         for e, d in (('python', python), ('rust', rust))}
                  for name in ('noop', 'sma_cross', 'bracket_orders')},
        'engine_x': p['engine_s'] / r['engine_s'],
        'strategy_x': r['strategy_s'] / p['strategy_s'],
        'e2e_x': speedup[key],
        'speed_range': (min(speedup.values()), max(speedup.values())),
        'memory_range': (min(memory.values()), max(memory.values())),
    }


def rust_mutants():
    """Percentage of viable mutants caught by successively stronger test sets."""
    def counts(suffix):
        return json.loads((RESULTS / f'cargo-mutants-0a26035{suffix}.json').read_text())['counts']

    before, after = counts(''), counts('-pr86')
    viable = sum(after.values()) - after['unviable']
    caught = after['caught_differential'] + after['caught_native']
    assert viable == 583 and caught == 557
    return [round(100 * n / viable, 1)
            for n in (before['caught_differential'], after['caught_differential'], caught)]


PERF = performance()
MUTANTS = rust_mutants()


# --- drawing helpers -------------------------------------------------------

def write(tf, text, size, color=INK, bold=False, align=None):
    for i, line in enumerate(text.split('\n')):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        if align is not None:
            p.alignment = align
        run = p.add_run()
        run.text = line
        set_font(run.font, size, color, bold)


def add_box(slide, text, x, y, w, h, fill=PALE, color=INK, size=14, bold=False):
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.name = f'Box: {text.splitlines()[0]}'
    shape.shadow.inherit = False
    shape.fill.solid()
    shape.fill.fore_color.rgb = RGBColor.from_string(fill)
    shape.line.fill.background()
    tf = shape.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = tf.margin_right = Inches(0.08)
    tf.margin_top = tf.margin_bottom = Inches(0.03)
    write(tf, text, size, color, bold, PP_ALIGN.CENTER)
    return shape


def add_text(slide, text, x, y, w, h, size=12, color=GREY, bold=False, align=None):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    box.name = 'Text'
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    write(tf, text, size, color, bold, align)


def connect(slide, source, target, start=3, end=1, both=False):
    """Arrow between rectangles; connection sites are 0 top, 1 left, 2 bottom, 3 right."""
    line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, 0, 0, 0, 0)
    line.begin_connect(source, start)
    line.end_connect(target, end)
    line._element.find('.//' + qn('a:effectRef')).set('idx', '0')  # no theme shadow
    line.line.color.rgb = RGBColor.from_string(GREY)
    line.line.width = Pt(1.5)
    ln = line.line._get_or_add_ln()
    for tag in ('a:headEnd', 'a:tailEnd')[0 if both else 1:]:
        ln.append(ln.makeelement(qn(tag), {'type': 'triangle'}))


def add_table(slide, rows, widths, x, y, row_h, size=13, numeric_from=None, accents=(),
              bold_rows=()):
    """Native table; the first row is the header. `accents` maps (row, column) to a colour."""
    accents = dict(accents)
    frame = slide.shapes.add_table(len(rows), len(widths), Inches(x), Inches(y),
                                   Inches(sum(widths)), Inches(row_h * len(rows)))
    frame.name = 'Table'
    table = frame.table
    table.horz_banding = False
    for i, width in enumerate(widths):
        table.columns[i].width = Inches(width)
    for r, row in enumerate(rows):
        table.rows[r].height = Inches(row_h)
        for c, text in enumerate(row):
            cell = table.cell(r, c)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = cell.margin_right = Inches(0.1)
            cell.margin_top = cell.margin_bottom = Inches(0.03)
            cell.fill.solid()
            fill = TEAL if r == 0 else PALE if r in bold_rows else WHITE
            cell.fill.fore_color.rgb = RGBColor.from_string(fill)
            color = WHITE if r == 0 else accents.get((r, c), INK)
            bold = r == 0 or r in bold_rows or (r, c) in accents
            align = PP_ALIGN.RIGHT if numeric_from is not None and c >= numeric_from else PP_ALIGN.LEFT
            write(cell.text_frame, str(text), size, color, bold, align)
            if r:
                rule(cell)


def rule(cell):
    """Thin grey rule under a body cell; borders must precede the fill in a:tcPr."""
    tcPr = cell._tc.get_or_add_tcPr()
    ln = tcPr.makeelement(qn('a:lnB'), {'w': '9525'})
    fill = ln.makeelement(qn('a:solidFill'), {})
    fill.append(fill.makeelement(qn('a:srgbClr'), {'val': RULE}))
    ln.append(fill)
    tcPr.insert(0, ln)


def bullets(slide, items, x, y, w, h, size=18, gap=14):
    """Progress-deck bullets, with the size and spacing adjustable."""
    add_bullets(slide, items, Inches(x), Inches(y), Inches(w), Inches(h))
    for p in slide.shapes[-1].text_frame.paragraphs:
        p.space_after = Pt(gap)
        for run in p.runs:
            run.font.size = Pt(size)


def chart(slide, spec, x, y, w, h, maximum=None, unit=None, legend=True, axis=True):
    add_chart(slide, spec, Inches(x), Inches(y), Inches(w), Inches(h))
    c = slide.shapes[-1].chart
    c.plots[0].data_labels.font.size = Pt(12)
    c.has_legend = legend
    if maximum:
        c.value_axis.maximum_scale = maximum
        c.value_axis.major_unit = unit
    if not axis:  # the data labels already give every value
        c.value_axis.has_major_gridlines = False
        c.value_axis.visible = False


# --- slides ----------------------------------------------------------------

def draw_problem(s):
    """Slide 2: one changed character passes the original tests but moves the profit."""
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


def draw_architecture(s):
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


def draw_strategy(s):
    """Slide 4: one row per technique, each with a case from the project."""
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


def draw_reinforcement(s):
    add_table(s, [
        ('Python engine', 'v0.6.6', 'After'),
        ('Regression tests', '80', '173'),
        ('Coverage*', '93.06%', '95.78%'),
        ('Mutation score†', f'{PYTHON_MUTANTS[0]:.2f}%', f'{PYTHON_MUTANTS[-1]:.2f}%'),
    ], (2.1, 0.95, 0.95), 0.8, 2.2, 0.42, size=14, numeric_from=1,
        accents={(r, 2): TEAL for r in (1, 2, 3)})
    bullets(s, [[('v0.6.6 matching: 1 branch uncovered, ', None), ('77.9% mutation score', ORANGE)]],
            0.8, 4.05, 3.9, 0.6, size=16)
    add_text(s, '* Line + branch; macOS baseline vs Linux CI\n'
                '† PR #97 author run, not independently rerun', 0.8, 4.85, 4.0, 0.45, 11)
    chart(s, {
        'kind': 'clustered', 'title': 'Python Mutation Score (%)',
        'categories': ['v0.6.6', 'Week 2', 'Week 5', 'Boundary\ntests (#97)'],
        'series': [('Score', PYTHON_MUTANTS, TEAL)],
        'number_format': '0', 'label_format': '0.00',
    }, 4.95, 2.0, 4.45, 3.35, 110, 25, legend=False, axis=False)



def draw_key_results_testing(s):
    """Slide 5: testing strength, acceptance, and an observable type bug."""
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

def draw_differential(s):
    bullets(s, [
        [('Inputs: ', None), ('Hypothesis + fixed cases', TEAL)],
        [('Observe: ', None), ('broker state at every bar', TEAL)],
        [('Orders, bars, sizes: ', None), ('exact', TEAL)],
        [('Money: ', None), ('relative error ≤ 1e-9', TEAL)],
        [('Unsupported: ', None), ('must raise', TEAL)],
    ], 0.8, 2.25, 4.1, 3.0, size=16, gap=12)
    chart(s, {
        'kind': 'clustered', 'title': 'Rust Mutants Caught (%), at 0a26035',
        'categories': ['Differential,\nno orders', 'Differential,\nwith orders', 'Plus fixed\ncases'],
        'series': [('Caught', MUTANTS, TEAL)],
        'number_format': '0', 'label_format': '0.0',
    }, 4.95, 2.0, 4.45, 3.35, 110, 25, legend=False, axis=False)


def draw_acceptance(s):
    rows = [('Scope', 'Rows', 'Matched', 'Known diff.', 'Unsupported', 'Mismatch')]
    rows += [(name, n, *(v or '–' for v in rest[:3]), rest[3]) for name, n, *rest in ACCEPTANCE]
    rows[-1] = (rows[-1][0], 1, 'Detected', '–', '–', 0)
    rows.append(('Total', *TOTAL))
    add_table(s, rows, (3.2, 0.65, 1.0, 1.2, 1.4, 1.15), 0.8, 2.1, 0.34, size=12,
              numeric_from=1, bold_rows=(7,), accents={(4, 3): ORANGE, (7, 2): TEAL, (7, 5): TEAL})
    add_text(s, 'The injected fault was detected, as intended; it is not counted as matched.',
             0.8, 4.98, 8.6, 0.3, 12)


def draw_inconsistency(s):
    steps = [add_box(s, text, 0.8 + i * 3.0, 2.15, 2.4, 0.7, size=14)
             for i, text in enumerate(('Short 36 units\nwith a stop-loss', 'Buy 16 units\n(offsets the short)',
                                       'Short 20 units left\nread Order.size'))]
    connect(s, steps[0], steps[1])
    connect(s, steps[1], steps[2])
    add_table(s, [
        ('', 'Python oracle', 'Rust before #104', 'Rust after #104'),
        ('Stop-loss Order.size', '20  (int)', '20.0  (float)', '20  (int)'),
    ], (2.5, 1.9, 2.2, 2.0), 0.8, 3.05, 0.42, size=14, accents={(1, 2): ORANGE, (1, 3): TEAL})
    bullets(s, [
        [('Equal by value, ', None), ('different to the strategy', ORANGE)],
        [('Found by ', None), ('random programs with type checks', TEAL)],
        [('After the fix: ', None), ('3,000 programs, 0 mismatches', TEAL)],
    ], 0.8, 4.15, 8.4, 1.2, size=16, gap=6)


def draw_bugs(s):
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


def draw_challenges(s):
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


CHALLENGES = {
    'title': 'Challenges & Lessons Learned',
    'draw': draw_challenges,
    'speech': [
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
    ],
    'sources': 'PR #91 留言 7509949408、PR #103、#104（20 與 20.0）；doc/architecture.md 第 5 節第 2、3、6 項（破產、同根重跑、'
               'FIFO 平倉不復原）；rust/README.md（警告回呼看得到尚未移除的訂單）；'
               'benchmarks/results/issue-12-analysis.md（10 萬根 bracket_orders 的模型上限 17.69×，假設其餘成本不變）；'
               'benchmarks/results/issue-50-analysis.md 第 1、2 節（100 萬根；21.5× 是階段時間的比值，不是 Rust 核心單獨的加速）。',
}


def draw_performance(s):
    label = {'noop': 'No orders', 'sma_cross': 'SMA cross', 'bracket_orders': 'Bracket orders'}
    rows = [('1M bars', 'Python', 'Rust', 'Speedup')]
    for name, t in PERF['total'].items():
        rows.append((label[name], f"{t['python']:.1f} s", f"{t['rust']:.1f} s",
                     f"{t['python'] / t['rust']:.1f}×"))
    add_table(s, rows, (1.45, 0.85, 0.8, 0.95), 0.8, 2.15, 0.36, size=12, numeric_from=1,
              accents={(r, 3): TEAL for r in (1, 2, 3)})
    p, r = PERF['python'], PERF['rust']
    add_text(s, 'Across 9 workloads: 1.44–2.36× end-to-end speedup',
             0.8, 3.73, 4.1, 0.5, 13, TEAL, True)
    bullets(s, [
        [('Engine phase: ', None), (f"{PERF['engine_x']:.1f}× faster", TEAL)],
        [('Strategy phase: ', None), (f"{p['strategy_s']:.1f} → {r['strategy_s']:.1f} s", ORANGE)],
        [('82% of added strategy cost: ', None), ('order proxy rebuilds', ORANGE)],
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


def draw_ai(s):
    """Slide 8: how AI helped, where it was wrong, and how we noticed."""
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


def draw_conclusion(s):
    bullets(s, [
        [(f'{TOTAL[1]} cases matched, 0 unexplained mismatches', TEAL)],
        [('1 accepted difference, 6 unsupported cases ', None), ('rejected', TEAL)],
        [('Different tests found ', None), ('different gaps', TEAL)],
        [(f"About {PERF['e2e_x']:.0f}× faster ", TEAL), ('on the order-heavy workload', None)],
        [('Next: ', None), ('cache order proxies; rerun differential tests', ORANGE)],
    ], 0.8, 2.3, 8.4, 3.0)


P, R, T = PERF['python'], PERF['rust'], PERF['total']
COVER_SPEECH = [
    '大家好，我們是第二組，選的是 Category 1，開源貢獻。我們的對象是 backtesting.py，'
    '一個開源的 Python 回測框架，用歷史行情測試交易策略。',
    '這次專題，我們補強它的測試，並把撮合引擎改用 Rust 重寫。今天主要想講的不是它快了多少，'
    '而是我們怎麼確認重寫之後，行為沒有被改掉。',
]
COVER_SOURCES = '課程專題 issue #51、roadmap issue #52。'
SLIDES = [
    {
        'title': 'Problem: A Wrong Backtest Raises No Error',
        'draw': draw_problem,
        'speech': [
            '回測引擎最怕的不是當掉，而是算出一個看起來很合理、其實是錯的績效。',
            '我們做了一個小實驗。stop 買單是價格漲到指定價位才買進。原版判斷有沒有漲到，用的是大於等於，'
            '我們把它改成大於，只差一個字元。'
            '結果原版的 80 個測試全部通過，程式沒有任何錯誤訊息，可是同一個策略的報酬率從 53.6% 變成 59.4%。'
            '變高不代表變好，是算錯了。',
            '為什麼測試沒有發現？原版的 coverage 有 93%，看起來很高，但那只代表程式有跑過，不代表結果有檢查。'
            '我們用 mutation testing 故意改壞撮合引擎，每四個改動就有一個沒被發現。',
            '這就是我們的痛點：我們想用 Rust 重寫撮合引擎，但是現有的測試不一定能發現我們改壞了。'
            '所以我們的順序是先補強測試，再確認重寫之後行為不變，最後才談速度。',
        ],
        'sources': '實驗：v0.6.6 的 backtesting.py 第 890 行，多單的 `high >= stop_price` 改成 `high > stop_price`，'
                   '2026-12-19 執行 `python -m backtesting.test`，80 個測試全部通過。'
                   '策略：空手時以前一根的最高價下 stop 買單，成交後下一根平倉；使用內附的 GOOG 資料、無手續費、'
                   'finalize_trades=True，報酬率 53.61%（88 筆交易）變成 59.45%（86 筆）。改動後報酬較高只是剛好，不是改進。'
                   'Coverage 93.02%（Linux，行加分支）：benchmarks/results/coverage-gaps-0.6.6.md。'
                   'Mutation score 74.66%（501 / 671），沒被發現的 170 個占 25.3%，其中 43 個沒有測試執行到，'
                   '有些改動不影響行為：benchmarks/results/mutation-0.6.6.md。',
    },
    {
        'title': 'Approach: Swap Only the Matching Engine',
        'draw': draw_architecture,
        'speech': [
            '我們用差分測試。圖左邊的行情、策略和設定都相同，先用 Python 引擎跑一次，再用 Rust 引擎跑一次。',
            '上面這條是原版 0.6.6，它實際的行為就是我們的標準答案，也就是 oracle。下面這條是待測的 Rust 版本。'
            '跑的時候，每一根 K 棒都記錄訂單、交易和現金，最後再比對兩邊的結果是不是一致。',
            '兩條路唯一的差別，是橘色這一塊。我們沒有整個重寫，只把撮合引擎搬到 Rust，也就是訂單撮合、部位和資金的計算，'
            '因為下單多的時候，這裡最花時間。策略、逐根 K 棒的迴圈和績效統計，兩邊用的是同一份 Python 程式。'
            '所以結果如果不一樣，問題就在撮合引擎或它和 Python 的介面。',
            '在支援範圍內，策略不用改，只要把 engine 設成 rust 就可以。'
            '如果用自訂函式計算手續費，Rust 引擎會在策略初始化前就明確報錯。',
        ],
        'sources': 'doc/architecture.md 第 6 節；doc/differential-testing.md 第 2 節；rust/README.md；'
                   'PR #64、#74、#91（三批實作）；benchmarks/results/issue-12-analysis.md（選撮合引擎的 profiling 依據）。'
                   '逐根迴圈移到 Rust、自訂手續費函式、zero-copy、結果 pickle 屬延後範圍。',
    },
    {
        'title': 'Test Strategy: How We Chose Test Cases',
        'draw': draw_strategy,
        'speech': [
            '測試案例怎麼選？我們列出 34 個風險來排優先順序，只要結果算錯卻不會報錯，影響就評為高。挑案例則用三種技術。',
            '第一是等價類別。以下單數量為例，小於等於 0 和不是整數的會被拒絕，0 到 1 之間代表資金比例，正整數代表單位數。'
            '我們也把 coverage 沒跑到的分支對回類別，發現重要的缺口集中在空單，也就是先賣後買：一般先買後賣的多單有測，對應的空單卻沒有，所以補上。',
            '第二是邊界值。數量剛好是 1 就是買一單位，比 1 小一點點就變成資金比例。'
            '成本剛好等於可用保證金要成交，多一單位就取消。我們最喜歡的是橘色這一格：'
            'Python 的 1.0 整除 0.1 是 9，不是 10，因為 0.1 沒辦法用浮點數精確表示。'
            '如果 Rust 先除再取整數，就會多買一單位，而且不會報錯。',
            '第三是 fuzzing，找我們沒想到的組合。我們用程式隨機產生 200 個策略，每次 CI 都用兩個引擎跑一遍，逐根比對。'
            '每個策略都有編號，失敗了可以單獨重播。下一頁會講到的 20 和 20.0，就是這樣找到的。',
        ],
        'sources': 'doc/test-strategy.md 第 2–4 節（34 個風險、B7、B8、B9）；PR #54、#55（空單）、#97（邊界）、'
                   '#91（test_margin_capacity_accepts_equality_and_rejects_one_unit_over、'
                   'test_fractional_size_includes_fixed_fee_and_float_floor_division）；'
                   'backtesting/test/test_native_random.py（預設 200 個隨機策略，使用 GOOG 資料的隨機區段，`--case` 可單獨重播）。'
                   '另外有 cargo-fuzz 以獨立的簡化帳務模型檢查 Rust 引擎，每次 CI 跑 20 秒；'
                   'Hypothesis 則產生行情與設定。',
    },
    {
        'title': 'Key Results: Testing & Acceptance',
        'draw': draw_key_results_testing,
        'speech': [
            '這一頁整理測試最重要的三個結果。',
            '第一，Python 引擎的 mutation score 從原本的 74.66% 提升到 90.01%。'
            '我們不只是增加測試數量，而是針對 mutation testing 找到的漏洞補上邊界案例。',
            '第二，正式差分驗收共 231 列，其中 223 列兩個引擎完全一致。'
            '另外有 1 列已知且接受的差異、6 列明確不支援，以及 1 列故意注入錯誤來驗證測試框架。'
            '沒有未解釋的不一致。',
            '第三，隨機測試發現 Python 回傳整數 20，Rust 卻回傳浮點數 20.0。'
            '雖然數值相等，但策略能觀察到型別差異。修正後已加入回歸測試。',
            '這說明覆蓋率、mutation testing 和差分測試各自能找到不同種類的問題。',
        ],
        'sources': 'benchmarks/results/mutation-0.6.6.md；PR #97、#123（mutation）；'
                   'doc/issue-47-differential-validation.md（231 列驗收）；'
                   'PR #104（20 與 20.0 型別修正）。',
    },
    {
        'title': 'Open Source Contribution: 13 Bugs Found',
        'draw': draw_bugs,
        'speech': [
            '除了 Rust 引擎，我們檢視原版程式的時候，也找到 13 個 bug。它們都在撮合引擎之外，'
            '兩個引擎共用同一份程式，所以修正不會影響 oracle。',
            '我們修了其中 3 個。第一個是 index 不是日期的時候，在 pandas 3 上會崩潰；第二個是有交易、但沒有回撤的時候，畫圖會崩潰。'
            '這兩個已經送 pull request 給原作者，到 12 月 18 日都還是 open，沒有收到維護者的回應，所以我們只能說已經送出，不能說被接受。',
            '第三個最容易誤導人：resample_apply 把小時資料換成週線的時候，會提前看到還沒發生的收盤價，讓績效看起來比較好。'
            '這個在我們的 repo 修好了，還沒有送到上游。',
            '剩下 10 個刻意不修，讓程式維持原版 0.6.6 的行為，但是寫了 27 個 expected failure 的重現測試。'
            '以後有人修好，測試會主動提醒我們。',
        ],
        'sources': f'issue #14–#22、#35–#38（共 13 張）；修正 PR #57、#71、#83；重現測試 PR #69、#82（TestKnownBugs，27 個）。'
                   f'kernc/backtesting.py PR #1446、#1447 於 {UPSTREAM_CHECKED} 以 gh 查詢：open、沒有留言或 review。'
                   '同一個 index 崩潰另有他人的 open PR #1410、#1435。#15 的上游 PR 由 #87 追蹤，暫緩送出。'
                   '#22 的畫圖崩潰在 pandas 2.2.3 不會發生，pandas 3 才會（issue #22）。報告前請再查一次狀態。',
    },
    {
        'title': 'Performance: The Cost Moved',
        'draw': draw_performance,
        'speech': [
            '再來是效能。一百萬根 K 棒，三種工作負載的總時間都變快，'
            f"大約是 {min(t['python'] / t['rust'] for t in T.values()):.1f} 到 "
            f"{max(t['python'] / t['rust'] for t in T.values()):.1f} 倍。",
            f"最值得看的是右邊下單最多的情況。引擎這一段從 {P['engine_s']:.0f} 秒降到 {R['engine_s']:.1f} 秒，"
            f"大約 {PERF['engine_x']:.1f} 倍。可是策略這一段從 {P['strategy_s']:.1f} 秒變成 {R['strategy_s']:.1f} 秒，"
            f"所以總時間只快了大約 {PERF['e2e_x']:.0f} 倍。成本沒有消失，是從引擎搬到了策略。",
            '原因是什麼？額外策略時間的 82.0% 花在讀取訂單清單，因為每讀一次，Python 端的 order 物件都要重新建立。'
            '快取用的是弱參考，清單一丟掉，物件就被回收，下次又要重來。'
            '我們在另一台機器上做了實驗：讓這些物件不被回收，多出來的策略時間少了 88%，'
            '總時間從快 2 倍變成快 8 倍。這只是實驗，引擎還沒有這樣改。'
            '所以下一步要改的不是撮合，而是兩個語言之間的介面。',
        ],
        'sources': 'benchmarks/results/python-0.6.6-59-g5fed0c5-*.json、rust-0.6.6-59-g5fed0c5-*.json（PR #105；'
                   '同一台機器，總時間為 5 次未插樁執行的中位數，分段來自另外 1 次插樁執行，所以分段加總與總時間略有出入）。'
                   f"九組總時間倍率 {PERF['speed_range'][0]:.2f}–{PERF['speed_range'][1]:.2f}×，"
                   f"bracket 一百萬根：引擎段 {PERF['engine_x']:.1f}×、策略段慢 {PERF['strategy_x']:.1f}×、"
                   f"總時間 {PERF['e2e_x']:.2f}×。"
                   '口徑限制：runner 把 Python 的 new_order 算進引擎段，Rust 的下單則留在策略段，'
                   '所以引擎段倍率是分段時間比，不是 Rust 核心的獨立加速。'
                   '這兩份 JSON 沒有記錄原生模組是否為 release 建置、CPU 型號與機器是否閒置，不能說成 release 版本的效能。'
                   '重建 proxy 的原因：ryanovovo 在 PR #109 的 review 以 cProfile 指出；實驗見 '
                   'benchmarks/results/issue-50-analysis.md 2.1、2.2（i5-11300H，release 建置，3 次中位數）：'
                   '一百萬根時，策略段多出的時間有 82.0% 來自讀取訂單清單 list(self.orders)；'
                   '一百萬根 Python 446.09 s、Rust 219.06 s（2.04×）、保留 proxy 53.30 s（8.37×），'
                   '三者交易數與最終資金相同；保留 proxy 沒有跑過差分測試。',
    },
    {
        'title': 'AI Disclosure: Trust Evidence, Not Summaries',
        'draw': draw_ai,
        'speech': [
            '這次專題我們三個人都有使用 AI，工具是 Claude Code 和 ChatGPT、Codex，'
            '用來檢查程式碼，也用來起草程式、測試、文件和 code review。',
            '幫助最大的一次，是請 AI 把整個 code base 看過一遍，列出潛在的問題。'
            '我們確認並整理之後，變成前面提到的 13 張 bug issue。',
            '但是 AI 也會出錯。第一，有一種訂單，在開盤價直接跳過觸發價的時候，它把成交價寫錯，是另一個獨立的 agent 實際執行原版引擎才發現。'
            '第二，它寫的測試，期望值是從程式的輸出反推的，所以程式改壞了，測試還是會過，mutation testing 才抓出來。'
            '第三，我們的進度報告說 231 個案例全部一致，那也是 AI 寫的講稿，實際上是 223 個，後來組員對照驗收文件才發現。',
            '所以我們的原則是：不接受 AI 對自己工作的描述，只相信實際執行的結果和原始資料。',
        ],
        'sources': '工具與用途：issue #115 三位組員的回覆。程式檢查：#14–#22、#35–#38。'
                   '三個錯誤：PR #72（成交價規則；組員 review 時又補正一次，PR #97 以 test_b17_stop_limit_after_a_gap 固定）、'
                   'PR #56（test_position_close_portion）、PR #110 與 #112（231 與 223）。'
                   '細節見期末報告 F 章。',
    },
    CHALLENGES,
    {
        'title': 'Conclusion',
        'draw': draw_conclusion,
        'speech': [
            f'總結一下。在我們承諾支援的範圍內，{TOTAL[1]} 個驗收案例兩個引擎都一致，沒有未解釋的不一致。'
            '1 個差異有記錄、有共識，不支援的功能會明確拒絕。',
            '這個結論不是靠單一一種測試。覆蓋率找到沒跑到的空單，mutation testing 找到沒驗證的邊界，'
            '隨機比對找到 20 和 20.0 的型別差異，每一種都補上了其他方法看不到的地方。',
            f"在這個前提下，下單最多的情況快了大約 {PERF['e2e_x']:.0f} 倍，下一個瓶頸在 Python 和 Rust 的交界。"
            '下一步要優化 Python 和 Rust 之間的 order proxy，完成後重新執行差分驗收，''並持續確認記憶體成本。以上是我們的報告，謝謝大家。',
        ],
        'sources': '彙整前面各頁。',
    },
]


def add_notes(slide, speech, sources):
    tf = slide.notes_slide.notes_text_frame
    tf.text = ''
    write(tf, '\n'.join([*speech, f'來源：{sources}']), 12, None)


def seconds(speech):
    units = sum(len(re.findall(r'[一-鿿]|[A-Za-z0-9.%]+', text)) for text in speech)
    return round(units / UNITS_PER_SECOND)


def write_speech():
    total = seconds(COVER_SPEECH) + sum(seconds(spec['speech']) for spec in SLIDES)
    out = [f'# 期末報告演講稿（約 {total / 60:.0f} 分鐘）', '',
           '> **草稿，待全組 review（#51）。** 由 `build_final.py` 產生，請改腳本後執行 `make.sh`，不要直接改本檔。'
           '時間以每秒 4.5 字估算，不含換頁與換人。', '',
           f'## 第 1 頁，封面：{" ".join(COVER["title"])}（約 {seconds(COVER_SPEECH)} 秒）', '',
           *COVER_SPEECH, '', f'來源：{COVER_SOURCES}', '']
    for i, spec in enumerate(SLIDES, 2):
        out += [f'## 第 {i} 頁：{spec["title"]}（約 {seconds(spec["speech"])} 秒）', '']
        out += [text + '\n' for text in spec['speech']]
        out += [f'來源：{spec["sources"]}', '']
    (HERE / '演講稿.md').write_text('\n'.join(out).rstrip() + '\n', encoding='utf-8')


def main():
    prs = Presentation(HERE.parent / 'ppt' / 'template.pptx')
    ids = prs.slides._sldIdLst
    for sid in list(ids):  # drop the template's empty title slide
        prs.part.drop_rel(sid.rId)
        ids.remove(sid)
    layouts = {layout.name: layout for layout in prs.slide_layouts}

    cover = prs.slides.add_slide(layouts['TITLE'])
    add_cover(cover)
    add_text(cover, 'Category 1: Open Source Contribution\ngithub.com/ryanovovo/ST-final-project',
             0.9, 4.05, 8.4, 0.6, 14)
    add_notes(cover, COVER_SPEECH, COVER_SOURCES)
    for spec in SLIDES:
        slide = prs.slides.add_slide(layouts['TITLE_ONLY'])
        slide.shapes.title.text_frame.text = spec['title']
        set_font(slide.shapes.title.text_frame.paragraphs[0].runs[0].font, 26, INK, True)
        spec['draw'](slide)
        add_notes(slide, spec['speech'], spec['sources'])
    prs.save(HERE / 'final.pptx')
    write_speech()


if __name__ == '__main__':
    main()
