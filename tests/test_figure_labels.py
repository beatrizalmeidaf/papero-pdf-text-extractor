"""Which text next to a figure belongs to it (and leaves the question text)."""

from types import SimpleNamespace

from papero_extract.layout import _label_of, _prompt_line, _row_goes_on, _runs_on

BODY = 11.0
CHART = [67, 610, 283, 786]


def _span(text, x0, y0, x1, y1, size=BODY, bold=False):
    return SimpleNamespace(
        text=text, x0=x0, y0=y0, x1=x1, y1=y1, size=size, bold=bold, width=x1 - x0, height=y1 - y0
    )


def test_small_bold_chart_labels_belong_to_the_chart():
    # UNICAMP 2025 Q64: ticks, axis title and chart title set in bold 8 pt.
    assert _label_of(_span("0.0250", 46, 614, 67, 622, size=8, bold=True), CHART, BODY)
    assert _label_of(_span("Tempo (s)", 170, 795, 203, 803, size=8.5, bold=True), CHART, BODY)


def test_bold_at_body_size_is_still_a_heading():
    assert not _label_of(_span("Resultados", 100, 790, 160, 801, size=BODY, bold=True), CHART, BODY)


def test_a_long_row_of_axis_values_belongs_to_the_chart():
    ticks = _span(
        "0 1800 3600 5400 7200 9000 10800 12600 14400", 70, 786, 274, 794, size=8, bold=True
    )
    assert _label_of(ticks, CHART, BODY)


def test_a_small_title_across_the_top_edge_belongs_to_the_chart():
    title = _span(
        "DMSO ligado à platina versus DMSO livre em solução para PtL1",
        124,
        607.5,
        283,
        614,
        size=6.5,
    )
    assert _label_of(title, CHART, BODY)


def test_point_names_may_be_larger_than_the_body():
    # UNICAMP 2025 Q55 and 2026 Q53: "A^• D E F ^•C", "D 1 R" set at 13 to 20 pt.
    drawing = [56, 74, 245, 149]
    assert _label_of(_span("A^•", 46, 138, 59, 159, size=20.5), drawing, BODY)
    assert _label_of(_span("D E F ^•C", 130, 139, 259, 165, size=20.5), drawing, BODY)
    assert _label_of(_span("B•", 203, 54, 213, 76, size=20.5), drawing, BODY)
    assert _label_of(_span("D 1 R", 346, 676, 381, 689, size=13), [344, 506, 519, 679], BODY)


def test_large_words_are_not_point_names():
    assert not _label_of(_span("Brasil", 100, 150, 150, 170, size=20.5), [56, 74, 245, 149], BODY)


def test_the_page_number_off_the_corner_is_no_label():
    assert not _label_of(_span("19", 292, 816, 303, 827), [46, 608, 283, 803], BODY)


def test_question_headings_and_sources_are_no_labels():
    assert not _label_of(
        _span("Questão 01", 30, 124, 90, 140, size=7, bold=True), [28, 71, 545, 123], BODY
    )
    assert not _label_of(
        _span("Questão nº 60", 420, 30, 500, 44, size=7), [420, 46, 553, 255], BODY
    )
    source = _span(
        "(Hervé Théry e Neli Aparecida de Mello. Atlas do Brasil", 70, 780, 280, 788, size=8
    )
    assert not _label_of(source, CHART, BODY)


def test_vertical_text_never_runs_on_a_sentence():
    axis = _span("Concentração de DMSO (mol/L)", 32, 640, 41, 747, size=4.5, bold=True)
    sentence = _span(
        "guir. Cada traçado corresponde a uma espécie (não mostrada", 32, 579, 286, 590
    )
    assert not _runs_on(axis, [axis, sentence], [])


def test_a_word_of_the_next_column_line_is_no_label():
    # UNESP 2021 Q66: "gos, ____ genes e ____ alelos." beside the chart of option (C).
    box = [51, 513, 289, 583]
    gos = _span("gos,", 305, 513, 323, 526, size=13)
    rest = [
        gos,
        _span("genes e", 370, 513, 412, 526, size=13),
        _span("alelos.", 470, 513, 510, 526, size=13),
    ]
    assert _row_goes_on(gos, box, rest)
    assert not _row_goes_on(gos, box, [gos])


def test_the_last_line_over_a_lettered_option_is_no_label():
    # UNESP 2021 Q64: "que foram submetidas, é:" right over "(A)" and its chart.
    line = _span("que foram submetidas, é:", 34, 299, 150, 311, size=13)
    assert _prompt_line(line, [line, _span("(A)", 34, 320, 47, 333, size=13)])


def test_a_parenthesised_option_mark_is_no_label():
    assert not _label_of(_span("(A)", 34, 320, 47, 333), [51, 324, 285, 397], BODY)
