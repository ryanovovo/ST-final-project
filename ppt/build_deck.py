"""Build progress.pptx (cover + two slides) and 演講稿.md from template.pptx.

Run through make.sh (needs python-pptx). Data sources:
- tests per week: `def test_` counts in backtesting/test/ at the last master
  commit of each week (_test.py vs test_native*/test_differential/test_issue47)
- time breakdown: bracket_orders, 1,000,000 bars, `breakdown` and median
  `total_s` in benchmarks/results/{python,rust}-0.6.6-59-g5fed0c5-*.json
"""
import re
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

TEAL, ORANGE, INK, GREY = '1A9988', 'EB5600', '1A1A1A', '595959'
EA_FONT = 'Microsoft JhengHei'

COVER = {
    'title': ['Enhancing the Reliability and Performance',
              'of Backtesting.py through Automated Testing',
              'and Native Engine Optimization'],
    'subtitle': ['Group 2: 廖友綸, 曾紹幃, 林悦揚'],
    'speech': ['大家好，我們是第二組，跟大家報告期末專題目前的進度。'],
}

SLIDES = [
    {
        'title': 'Test Enhancement: A Reliable Test Oracle',
        'bullets': [
            [('Regression tests: ', None), ('80 → 173', TEAL)],
            [('Differential tests: ', None), ('0 → 74', TEAL)],
            [('Mutation score: ', None), ('74.7% → 77.4%', TEAL)],
            [('Required CI checks: ', None), ('4', TEAL)],
        ],
        'chart': {
            'kind': 'stacked',
            'title': 'Test Count by Week',
            'categories': ['W1', 'W2', 'W3', 'W4', 'W5', 'W6'],
            'series': [
                ('Regression tests', [80, 99, 126, 144, 173, 173], TEAL),
                ('Differential tests', [0, 3, 4, 37, 71, 74], ORANGE),
            ],
            'number_format': '0',
            'label_format': '[<10]"";0',
        },
        'speech': [
            '我們的題目是把 backtesting.py 的 backtest engine 用 Rust 重寫，並證明行為跟原版完全一樣。'
            '方法是 differential testing，以原版 Python engine 當 test oracle，和我們新寫的 Rust engine 做對比。'
            '為了確保原有 repo 的程式正確性，我們先對 Python engine 添加更多的測試。',
            'Regression test 從 80 個增加到 173 個，differential test 增加到 74 個；'
            'mutation score 從 74.7% 提高到 77.4%。在 CI 上，每個 PR 都需要通過指定的 required check 才能合併到 master。',
        ],
    },
    {
        'title': 'Rust Engine: Validation and Performance',
        'bullets': [
            [('Acceptance cases matched: ', None), ('231', TEAL)],
            [('Rust mutation score: ', None), ('95.5%', TEAL)],
            [('Matching engine speedup: ', None), ('21×', TEAL)],
            [('End-to-end speedup: ', None), ('2×', TEAL)],
            [('Bottleneck: ', None), ('FFI calls', ORANGE)],
        ],
        'chart': {
            'kind': 'bar_stacked',
            'title': 'Time Breakdown, 1M Bars (s)',
            # bar charts draw the first category at the bottom
            'categories': ['Rust  72 s', 'Python  142 s'],
            'series': [
                ('Matching engine', [6.4, 137.1], TEAL),
                ('Strategy calls', [62.8, 3.2], ORANGE),
                ('Statistics', [2.1, 2.3], 'A6A6A6'),
            ],
            'number_format': '0',
            'label_format': '[<5]"";0',
        },
        'speech': [
            'Rust engine 這邊，我們用 Hypothesis 產生行情和策略，讓兩個 engine 跑同一份輸入，'
            '231 個 acceptance case 全部一致；Rust 的 mutation score 是 95.5%。',
            '在 end-to-end 的效能上，我們提升了大約 2 倍，撮合引擎的部分則提升了約 20 倍。'
            'end-to-end 的效能會差這麼多，主要原因是每次下單、讀取 order 都是一次 FFI call，造成的 overhead 很大。',
            '我們未來希望可以減少 FFI call 造成的 overhead，接下來也會完成 Test Strategy Document 和期末報告。謝謝大家。',
        ],
    },
]


def set_font(font, size, color=None, bold=None):
    font.size = Pt(size)
    font.name = 'Arial'
    if bold is not None:
        font.bold = bold
    if color:
        font.color.rgb = RGBColor.from_string(color)
    rpr = font._rPr
    for tag in ('a:ea',):
        el = rpr.find(qn(tag))
        if el is None:
            el = etree.SubElement(rpr, qn(tag))
        el.set('typeface', EA_FONT)
    # a:latin must precede a:ea
    latin = rpr.find(qn('a:latin'))
    ea = rpr.find(qn('a:ea'))
    if latin is not None and list(rpr).index(latin) > list(rpr).index(ea):
        rpr.remove(ea)
        latin.addnext(ea)


def add_bullets(slide, items, x, y, w, h):
    tb = slide.shapes.add_textbox(x, y, w, h)
    tb.name = 'Bullets'
    tf = tb.text_frame
    tf.word_wrap = True
    for side in ('margin_left', 'margin_right', 'margin_top', 'margin_bottom'):
        setattr(tf, side, 0)
    for i, runs in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(14)
        pPr = p._p.get_or_add_pPr()
        pPr.set('marL', str(Inches(0.3)))
        pPr.set('indent', str(-Inches(0.3)))
        buClr = etree.SubElement(pPr, qn('a:buClr'))
        etree.SubElement(buClr, qn('a:srgbClr')).set('val', TEAL)
        etree.SubElement(pPr, qn('a:buFont')).set('typeface', 'Arial')
        etree.SubElement(pPr, qn('a:buChar')).set('char', '•')
        for text, color in runs:
            r = p.add_run()
            r.text = text
            set_font(r.font, 18, color or INK, bold=bool(color))


def style_text(tf_font, size, color=GREY, bold=False):
    set_font(tf_font, size, color, bold)


def add_chart(slide, spec, x, y, w, h):
    data = CategoryChartData(number_format=spec['number_format'])
    data.categories = spec['categories']
    for name, values, _ in spec['series']:
        data.add_series(name, values)
    kind = {'stacked': XL_CHART_TYPE.COLUMN_STACKED,
            'bar_stacked': XL_CHART_TYPE.BAR_STACKED,
            'clustered': XL_CHART_TYPE.COLUMN_CLUSTERED}[spec['kind']]
    stacked = spec['kind'] != 'clustered'
    gf = slide.shapes.add_chart(kind, x, y, w, h, data)
    gf.name = 'Chart'
    chart = gf.chart

    chart.has_title = True
    chart.chart_title.text_frame.text = spec['title']
    style_text(chart.chart_title.text_frame.paragraphs[0].runs[0].font, 14, INK, True)

    chart.has_legend = True
    chart.legend.position = XL_LEGEND_POSITION.BOTTOM
    chart.legend.include_in_layout = False
    style_text(chart.legend.font, 12, INK)

    plot = chart.plots[0]
    plot.gap_width = 60 if stacked else 80
    if stacked:
        plot.overlap = 100
    else:
        plot.overlap = -10
    for series, (_, _, color) in zip(plot.series, spec['series']):
        series.format.fill.solid()
        series.format.fill.fore_color.rgb = RGBColor.from_string(color)
        series.invert_if_negative = False

    plot.has_data_labels = True
    dl = plot.data_labels
    dl.number_format = spec.get('label_format', spec['number_format'])  # hides tiny stacked labels
    dl.number_format_is_linked = False
    style_text(dl.font, 10, INK)
    if stacked:
        dl.position = XL_LABEL_POSITION.CENTER
        dl.font.color.rgb = RGBColor.from_string('FFFFFF')
    else:
        dl.position = XL_LABEL_POSITION.OUTSIDE_END

    va = chart.value_axis
    va.has_major_gridlines = True
    va.major_gridlines.format.line.color.rgb = RGBColor.from_string('D9D9D9')
    va.format.line.fill.background()
    va.tick_labels.number_format = spec['number_format']
    va.tick_labels.number_format_is_linked = False
    style_text(va.tick_labels.font, 11)
    if spec['kind'] == 'clustered':
        va.minimum_scale = 0
        va.maximum_scale = 3
        va.major_unit = 1
    ca = chart.category_axis
    ca.format.line.color.rgb = RGBColor.from_string('BFBFBF')
    style_text(ca.tick_labels.font, 12, INK)


def add_notes(slide, text):
    tf = slide.notes_slide.notes_text_frame
    tf.text = text
    set_font(tf.paragraphs[0].runs[0].font, 12)


def main():
    prs = Presentation('template.pptx')
    # drop the template's empty title slide
    sld_ids = prs.slides._sldIdLst
    for sid in list(sld_ids):
        prs.part.drop_rel(sid.rId)
        sld_ids.remove(sid)
    layouts = {layout.name: layout for layout in prs.slide_layouts}
    add_cover(prs.slides.add_slide(layouts['TITLE']))
    layout = layouts['TITLE_ONLY']

    for spec in SLIDES:
        s = prs.slides.add_slide(layout)
        t = s.shapes.title
        t.text_frame.text = spec['title']
        set_font(t.text_frame.paragraphs[0].runs[0].font, 26, INK, True)
        add_bullets(s, spec['bullets'], Inches(0.8), Inches(2.25),
                    Inches(4.0), Inches(3.0))
        add_chart(s, spec['chart'], Inches(4.95), Inches(2.0),
                  Inches(4.45), Inches(3.35))
        add_notes(s, ''.join(spec['speech']))
    prs.save('progress.pptx')
    write_speech()


def add_cover(slide):
    t = slide.shapes.title
    t.left, t.top, t.width, t.height = 729450, 1322450, Inches(8.7), 1664700
    title = t.text_frame
    for i, line in enumerate(COVER['title']):
        para = title.paragraphs[0] if i == 0 else title.add_paragraph()
        r = para.add_run()
        r.text = line
        set_font(r.font, 26, INK, True)
    sub = next(ph for ph in slide.placeholders if ph.placeholder_format.idx == 1)
    # setting one dimension on an inherited placeholder zeroes the rest
    sub.left, sub.top, sub.width, sub.height = 729627, Inches(3.45), 7688100, Inches(0.6)
    for i, line in enumerate(COVER['subtitle']):
        para = sub.text_frame.paragraphs[0] if i == 0 else sub.text_frame.add_paragraph()
        para.space_after = Pt(4)
        pPr = para._p.get_or_add_pPr()  # template cover: no master bullet indent
        pPr.set('marL', '0')
        pPr.set('indent', '0')
        etree.SubElement(pPr, qn('a:buNone'))
        r = para.add_run()
        r.text = line
        set_font(r.font, 18, GREY, False)
    add_notes(slide, ''.join(COVER['speech']))


def write_speech():
    out = ['# 進度報告演講稿（約 1 分鐘）', '',
           f'## 封面：{" ".join(COVER["title"])}', '', *COVER['speech'], '']
    for i, spec in enumerate(SLIDES, 1):
        units = sum(len(re.findall(r'[\u4e00-\u9fff]|[A-Za-z0-9.%]+', x)) for x in spec['speech'])
        out += [f'## 第 {i} 頁：{spec["title"]}（約 {round(units / 4.5)} 秒）', '']
        out += [para + '\n' for para in spec['speech']]
    Path('演講稿.md').write_text('\n'.join(out), encoding='utf-8')


if __name__ == '__main__':
    main()
