"""Build final.pptx and 演講稿.md from ../ppt/template.pptx and the pages in slides/.

Each slides/pNN_*.py is one page and defines TITLE, SPEECH, SOURCES and draw(slide).
This file holds the helpers and figures that the pages share.

Run through make.sh (needs python-pptx). Performance and Rust mutation figures
are computed from the JSON files in benchmarks/results/. The other figures are
transcribed; each page's SOURCES names the document they come from.
"""
import importlib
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
    GREY, INK, ORANGE, TEAL, add_bullets, add_chart, set_font)

RESULTS = HERE.parent / 'benchmarks' / 'results'
WHITE, PALE, RULE, MID = 'FFFFFF', 'E8F4F2', 'D9D9D9', 'A6A6A6'
UNITS_PER_SECOND = 4.5  # same speaking rate as the progress script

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


# --- pages from the 12-slide draft, no longer in the deck --------------------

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


def add_notes(slide, speech, sources):
    tf = slide.notes_slide.notes_text_frame
    tf.text = ''
    write(tf, '\n'.join([*speech, f'來源：{sources}']), 12, None)


def seconds(speech):
    units = sum(len(re.findall(r'[一-鿿]|[A-Za-z0-9.%]+', text)) for text in speech)
    return round(units / UNITS_PER_SECOND)


def load_pages():
    return [importlib.import_module(f'slides.{path.stem}') for path in sorted((HERE / 'slides').glob('p*.py'))]


def write_speech(pages):
    total = sum(seconds(page.SPEECH) for page in pages)
    out = [f'# 期末報告演講稿（約 {total / 60:.0f} 分鐘）', '',
           '> **草稿，待全組 review（#51）。** 由 `build_final.py` 產生，請改 `slides/` 的檔案後執行 `make.sh`，不要直接改本檔。'
           '時間以每秒 4.5 字估算，不含換頁與換人。', '']
    for i, page in enumerate(pages, 1):
        label = '，封面' if i == 1 else ''
        out += [f'## 第 {i} 頁{label}：{page.TITLE}（約 {seconds(page.SPEECH)} 秒）', '']
        out += [text + '\n' for text in page.SPEECH]
        out += [f'來源：{page.SOURCES}', '']
    (HERE / '演講稿.md').write_text('\n'.join(out).rstrip() + '\n', encoding='utf-8')


def main():
    prs = Presentation(HERE.parent / 'ppt' / 'template.pptx')
    ids = prs.slides._sldIdLst
    for sid in list(ids):  # drop the template's empty title slide
        prs.part.drop_rel(sid.rId)
        ids.remove(sid)
    layouts = {layout.name: layout for layout in prs.slide_layouts}

    pages = load_pages()
    for i, page in enumerate(pages):
        slide = prs.slides.add_slide(layouts['TITLE_ONLY' if i else 'TITLE'])
        if i:  # the cover draws its own title
            slide.shapes.title.text_frame.text = page.TITLE
            set_font(slide.shapes.title.text_frame.paragraphs[0].runs[0].font, 26, INK, True)
        page.draw(slide)
        add_notes(slide, page.SPEECH, page.SOURCES)
    prs.save(HERE / 'final.pptx')
    write_speech(pages)


if __name__ == '__main__':
    main()
