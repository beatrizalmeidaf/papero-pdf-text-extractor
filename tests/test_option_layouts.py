"""Options laid out around drawings: letters beside pictures, letter grids, option letters
near the page edges, drawn fractions with indices."""

from types import SimpleNamespace

from papero_extract.layout import (
    _AXIS_TEXT,
    Char,
    Graphics,
    _continues_list,
    _drawings_beside_prose,
    _frame_side,
    _letter_figures,
    _letters_before_figures,
    _mark_furniture,
    _nearer_other,
    _option_figures,
    _option_formulas,
    _option_letter,
    _segments,
    _side_letters,
    _split_at_letters,
    _typeset_math,
    math_latex,
    segments_latex,
)
from papero_extract.model import Block, Document, Page
from papero_extract.render import to_markdown


def test_option_letter_c_at_the_page_bottom_is_not_a_page_number():
    blocks = [
        Block("paragraph", (290, 500, 300, 510), text="A"),
        Block("paragraph", (290, 600, 300, 610), text="B"),
        Block("paragraph", (290, 730, 300, 740), text="C"),
    ]
    page = Page(number=1, width=600, height=800, blocks=blocks)
    _mark_furniture([page])
    assert blocks[2].type == "paragraph"


def test_last_option_of_a_list_of_ratios_is_not_a_page_number():
    above = Block("list_item", (30, 689, 56, 702), text="40/90")
    last = Block("list_item", (30, 719, 56, 732), text="46/90")
    assert _continues_list(last, [above, last])
    page = Page(number=1, width=600, height=800, blocks=[above, last])
    _mark_furniture([page])
    assert last.type == "list_item"


def test_letters_set_across_a_grid_go_before_their_pictures():
    fig = [
        Block("figure", (45, 194, 279, 338)),
        Block("figure", (301, 194, 531, 338)),
        Block("figure", (45, 379, 279, 523)),
        Block("figure", (301, 380, 535, 524)),
        Block("figure", (45, 565, 275, 709)),
    ]
    page = Page(
        number=1,
        width=600,
        height=800,
        blocks=[
            fig[0],
            fig[1],
            Block("paragraph", (32, 256, 298, 266), text="A D"),
            fig[2],
            fig[3],
            Block("paragraph", (32, 441, 298, 451), text="B E"),
            Block("paragraph", (32, 627, 42, 636), text="C"),
            fig[4],
        ],
    )
    _letter_figures(page)
    order = [b.text if b.type != "figure" else fig.index(b) for b in page.blocks]
    assert order == ["A", 0, "B", 2, "C", 4, "D", 1, "E", 3]


def test_stacked_drawings_are_cut_at_their_letters():
    def letter(t, y):
        return SimpleNamespace(text=t, x0=23, x1=33, y0=y, y1=y + 10)

    letters = [letter("A", 394), letter("B", 525), letter("C", 656)]
    ink = [(40, 340, 190, 460), (40, 470, 190, 590), (40, 600, 190, 725)]
    parts = _split_at_letters([35, 334, 194, 728], [], letters, Graphics(ink=ink))
    assert len(parts) == 3
    assert 460 <= parts[0][0][3] <= 470 and 590 <= parts[1][0][3] <= 600


def test_empty_lettered_item_goes_before_the_drawing_and_joins_it():
    fig = Block("figure", (398, 98, 498, 225))
    item = Block("list_item", (315, 100, 327, 110), text="", marker="(A)")
    blocks = [fig, item]
    _letters_before_figures(blocks)
    assert blocks == [item, fig]
    doc = Document(pages=[Page(number=1, width=600, height=800, blocks=blocks)], page_count=1)
    assert to_markdown(doc).startswith("(A)  <!-- figura")


def test_drawn_fraction_keeps_the_indices_of_its_terms():
    chars = [
        Char("E", 311.6, 590.5, 318.6, 603.4, 0),
        Char("2", 318.3, 596.3, 321.8, 604.9, 0),
        Char("E", 312.3, 604.4, 319.2, 617.3, 0),
        Char("1", 318.4, 610.2, 322.0, 618.8, 0),
    ]
    out = _typeset_math(chars, Graphics(hrules=[(603.98, 311.3, 322.9)]))
    text = "".join(c.c for c in out).strip("⁣⁤")
    assert text == "E₂⁄E₁"
    assert segments_latex([("n", "⁣E₂⁄E₁⁤")]) == "\\frac{E_2}{E_1}"


def test_rule_between_two_cell_walls_is_a_table_border_not_a_fraction_bar():
    chars = [
        Char("(", 100.0, 90.0, 103.0, 100.0, 0),
        Char("A", 103.0, 90.0, 110.0, 100.0, 0),
        Char(")", 110.0, 90.0, 113.0, 100.0, 0),
        Char("(", 100.0, 106.0, 103.0, 116.0, 0),
        Char("B", 103.0, 106.0, 110.0, 116.0, 0),
        Char(")", 110.0, 106.0, 113.0, 116.0, 0),
    ]
    g = Graphics(hrules=[(103.0, 95.0, 120.0)], vrules=[(95.0, 86.0, 120.0), (120.0, 86.0, 120.0)])
    out = _typeset_math(chars, g)
    assert "⁄" not in "".join(c.c for c in out)


def test_drawings_in_a_text_frame_clear_of_the_text_are_figures():
    spans = [SimpleNamespace(x0=40, y0=140, x1=150, y1=175)]
    g = Graphics(ink=[(160, 145, 200, 170), (205, 145, 270, 170), (60, 150, 70, 160)])
    assert _drawings_beside_prose(g, (33, 122, 277, 265), spans) == [[160, 145, 270, 170]]


def test_short_line_of_spaced_words_keeps_its_spaces():
    def ch(c, x0, x1, space=0):
        k = Char(c, x0, 431.5, x1, 440.3, 0)
        k.space = space
        return k

    line = [
        ch("D", 328.5, 337.3),
        ch("2", 341.2, 345.1, 1),
        ch("e", 348.4, 352.4, 1),
        ch("4", 355.4, 360.0, 1),
        ch(".", 361.0, 362.0),
    ]
    assert _segments(line, 8.8) == [("n", "D 2 e 4.")]


def test_axis_label_goes_to_the_nearest_graph():
    upper, lower = [349, 343, 537, 460], [351, 499, 534, 592]
    tick = SimpleNamespace(x0=343.9, x1=351.9, y0=490.0, y1=499.0)
    assert _nearer_other(tick, upper, upper, [upper, lower])
    assert not _nearer_other(tick, lower, lower, [upper, lower])


def test_axis_values_and_titles_are_recognised():
    assert _AXIS_TEXT.fullmatch("0 20 40 60 80 100 120")
    assert _AXIS_TEXT.fullmatch("t (s)") and _AXIS_TEXT.fullmatch("s(t) (m)")
    assert not _AXIS_TEXT.fullmatch("Questão 13")


def test_plot_frame_side_needs_its_twin():
    rules = [(372, 216, 372, 319), (517, 216, 517, 319)]
    box = [372, 268, 518, 320]
    assert _frame_side(rules[0], box, rules)
    assert not _frame_side(rules[0], box, rules[:1])


def test_fraction_in_an_exponent_of_a_fraction():
    text = "b = \u2063((40)^(\u20631\u204410\u2064))\u204480\u2064"
    assert math_latex(text) == "b = \\frac{(40)^{\\frac{1}{10}}}{80}"


def test_bare_letter_opening_a_formula_next_to_options_is_its_marker():
    blocks = [
        Block("formula", None, text="a = 100; b = 0,5", latex="a = 100; b = 0,5", marker="B"),
        Block("formula", None, text="C a = 20; b = 1", latex="C a = 20; b = 1"),
        Block("formula", None, text="D a = 20; b = 2", latex="D a = 20; b = 2"),
    ]
    _option_formulas(blocks)
    assert [(b.marker, b.latex) for b in blocks[1:]] == [
        ("C", "a = 20; b = 1"),
        ("D", "a = 20; b = 2"),
    ]
    lone = [Block("formula", None, text="A x = 2", latex="A x = 2")]
    _option_formulas(lone)
    assert lone[0].marker is None


def test_option_marks_of_a_picture_grid_go_with_their_pictures_in_order():
    # FUVEST 2022 Q61: photos in two columns, "(A) (D)" read as one line between them.
    a, d = Block("figure", (44, 466, 158, 549)), Block("figure", (178, 466, 292, 549))
    b, e = Block("figure", (44, 556, 158, 639)), Block("figure", (178, 556, 292, 639))
    c = Block("figure", (44, 646, 158, 729))
    blocks = [
        a,
        d,
        Block("list_item", (27, 503, 175, 513), text="(D)", marker="(A)"),
        b,
        e,
        Block("list_item", (27, 593, 175, 603), text="(E)", marker="(B)"),
        Block("list_item", (27, 683, 38, 693), text="", marker="(C)"),
        c,
    ]
    _option_figures(blocks)
    assert [x.marker for x in blocks[::2]] == ["(A)", "(B)", "(C)", "(D)", "(E)"]
    assert blocks[1::2] == [a, b, c, d, e]
    doc = Document(pages=[Page(number=1, width=600, height=800, blocks=blocks)], page_count=1)
    assert to_markdown(doc).count(")  <!-- figura") == 5


def test_a_grid_with_a_picture_left_unlettered_is_left_alone():
    blocks = [
        Block("figure", (44, 466, 158, 549)),
        Block("figure", (178, 466, 292, 549)),
        Block("list_item", (27, 503, 40, 513), text="", marker="(A)"),
        Block("list_item", (27, 593, 40, 603), text="", marker="(B)"),
    ]
    before = list(blocks)
    _option_figures(blocks)
    assert blocks == before


def test_a_letter_level_with_the_top_of_its_chart_goes_first():
    # UNESP 2021 Q64: "(C)" stands a little above the chart it names.
    fig = Block("figure", (51, 513, 289, 583))
    item = Block("list_item", (34, 505, 48, 518), text="", marker="(C)")
    blocks = [fig, item]
    _letters_before_figures(blocks)
    assert blocks == [item, fig]


def test_option_marks_in_every_style():
    assert [_option_letter(t) for t in ("A", "(B)", "c)", "d.", "(e)")] == list("ABCDE")
    assert _option_letter("F") is None and _option_letter("a") is None
    assert _option_letter("(A) texto") is None


def test_side_letters_may_be_in_parentheses():
    # Mackenzie 2019 Q34: "a)" to "e)" by the drawings.
    def mark(t, y):
        return SimpleNamespace(text=t, x0=20, x1=30, y0=y, y1=y + 10, height=10)

    letters = _side_letters([35, 0, 200, 500], [mark("a)", 40), mark("b)", 140), mark("c)", 240)])
    assert [s.text for s in letters] == ["a)", "b)", "c)"]
    # UNESP 2021 Q51: "(A)" a little above the top of the drawn options.
    letters = _side_letters([35, 44, 200, 500], [mark("(A)", 37), mark("(B)", 140)])
    assert [s.text for s in letters] == ["(A)", "(B)"]


def test_a_denominator_a_little_below_its_bar_still_makes_a_fraction():
    # ENEM 2018 Q148 (D): "50" over "4X", the glyph boxes 3 pt clear of the bar.
    chars = [
        Char("5", 341.2, 606.0, 346.7, 615.3, 0),
        Char("0", 346.8, 606.0, 352.4, 615.3, 0),
        Char("4", 339.7, 620.3, 345.3, 629.5, 0),
        Char("X", 345.9, 620.3, 353.9, 627.4, 0),
    ]
    out = _typeset_math(chars, Graphics(hrules=[(617.1, 339.1, 354.5)]))
    assert "".join(c.c for c in out).strip("⁣⁤") == "50⁄4X"


def test_a_line_of_text_a_little_below_a_rule_is_no_denominator():
    # UNICAMP 2026: "EHCP" in a table, the source line just under its bottom border.
    top = [Char(c, 63.8 + 5 * k, 684.4, 68.5 + 5 * k, 695.7, 0) for k, c in enumerate("EHCP")]
    source = "(Adaptado da Resolução ANP nº 907 de 18/11/2022.)"
    line = [Char(c, 31.3 + 3.7 * k, 700.2, 34.9 + 3.7 * k, 709.5, 0) for k, c in enumerate(source)]
    g = Graphics(hrules=[(697.3, 30.3, 117.5), (697.3, 115.5, 202.1), (697.3, 200.1, 287.3)])
    out = _typeset_math(top + [c for c in line if c.c != " "], g)
    assert "⁄" not in "".join(c.c for c in out)
