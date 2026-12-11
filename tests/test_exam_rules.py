"""Rules learned from entrance exams (FUVEST, UNICAMP, ENEM): Word's Cambria Math glyphs,
math alphabets, options set two by two, heading boxes, bar charts, LaTeX that compiles."""

import pytest

from papero_extract.layout import (
    Char,
    Graphics,
    _bar_charts,
    _joined_drawings,
    _letters_before_figures,
    _mark_back_cover,
    _node_diagrams,
    _option_formulas,
    _typeset_math,
    _without_paragraph_marks,
    _option_grid,
    _without_label_frames,
    tidy_latex,
)
from papero_extract.mathtext import inline_latex, script_text
from papero_extract.columns import gutters
from papero_extract.glyphshape import classify
from papero_extract.model import Block, Document, Page
from papero_extract.render import to_markdown
from papero_extract.symbols import latex_repair, normalize_char


@pytest.mark.parametrize(
    ("glyph", "char"),
    [("ൌ", "="), ("൏", "<"), ("൑", "≤"), ("ሺ", "("), ("ሻ", ")"), ("෍", "∑"), ("ଶ", "2"), ("௜", "i")],
)
def test_word_cambria_math_glyphs_are_decoded(glyph, char):
    assert normalize_char(glyph, "FNBHFE+CambriaMath") == char


def test_word_glyphs_are_left_alone_in_other_fonts():
    assert normalize_char("ൌ", "NotoSansMalayalam") == "ൌ"


@pytest.mark.parametrize(
    ("text", "md"),
    [
        ("com índice de refração 𝑛₂, formando", "com índice de refração $n_2$, formando"),
        ("a entropia 𝐸 de um sistema", "a entropia $E$ de um sistema"),
        ("comprimento de onda λ₁ = 128 nm", "comprimento de onda $\\lambda _1 = 128$ nm"),
        ("o tempo ∆t = 4,0 h", "o tempo $\\Delta t = 4,0 h$"),
        ("e i_(bat) = 38,5 A", "e $i_{bat} = 38,5$ A"),
        ("a relação cos(x/2) = √((1 + cos(x)) / 2) e a", "a relação $\\cos (x/2) = \\sqrt{(1 + \\cos (x)) / 2}$ e a"),
        ("use e / ou isto", "use e / ou isto"),
        ("o valor de cos(x) é", "o valor de $\\cos (x)$ é"),
    ],
)
def test_inline_math(text, md):
    assert inline_latex(text) == md


def test_raised_o_after_a_number_is_a_degree():
    text = "a) 1,0×10" + script_text("–7o", True) + "C" + script_text("–1", True) + "."
    assert inline_latex(text) == "a) $1,0\\times 10^{-7}\\,{}^{\\circ}{C}^{-1}$."


@pytest.mark.parametrize(
    ("bad", "good"),
    [
        ("R.^\\mathbf{N}", "R.^{\\mathbf{N}}"),
        ("r^' = b", "r' = b"),
        ("(\\sqrt{3}x)/4^", "(\\sqrt{3}x)/4"),
        ("x^{a}_{b}^{c}", "x^a_{b}{}^{c}"),
    ],
)
def test_latex_repair(bad, good):
    assert latex_repair(bad) == good


def test_sum_index_and_function_names():
    assert tidy_latex("E = -\\sum P_{i}(x) log_{2} P_{i}(x) _{i}") == (
        "E = -\\sum_i {P}_{i}(x) \\log_2 {P}_{i}(x)"
    )


def test_options_two_by_two_are_items_in_order():
    table = Block("table", (0, 0, 100, 20), rows=[["a)", "1 e 2.", "c)", "2 e 3."], ["b)", "1 e 4.", "d)", "3 e 4."]])
    items = _option_grid(table)
    assert [(b.marker, b.text) for b in items] == [
        ("a)", "1 e 2."), ("b)", "1 e 4."), ("c)", "2 e 3."), ("d)", "3 e 4."),
    ]  # fmt: skip


def test_a_real_table_is_no_option_grid():
    table = Block("table", (0, 0, 100, 20), rows=[["País", "Capital"], ["Peru", "Lima"]])
    assert _option_grid(table) is None


class _Span:
    def __init__(self, x0, y0, x1, y1):
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1


def test_box_around_a_heading_is_no_table_rule():
    H = [[225, 10, 307], [267, 10, 307]]
    V = [[10, 225, 267], [307, 225, 267]]
    spans = [_Span(31, 238, 104, 255)]  # "QUESTÃO 42"
    assert _without_label_frames(H, V, spans) == ([], [])


def test_bar_chart_from_filled_bars():
    fills = [(354, 313, 360, 416), (374, 367, 382, 416), (395, 387, 403, 416), (417, 402, 424, 416)]
    assert _bar_charts(fills) == [[354, 313, 424, 416]]


def test_table_shading_is_no_bar_chart():
    fills = [(0, 100, 50, 116), (60, 100, 110, 116), (120, 100, 170, 116)]  # equal heights
    assert _bar_charts(fills) == []
    assert Graphics().fills == []


def test_drawn_nested_roots_over_a_fraction():
    """UNICAMP 2025 Q50: "b) √(2 + √3) ⁄ 2." with both root signs drawn as paths, the
    option letter a little off the numerator's row and a stop after the fraction."""
    chars = [
        Char("b", 31.3, 309.0, 36.6, 320.2, 0), Char(")", 36.6, 309.0, 39.2, 320.2, 0),
        Char("2", 54.3, 306.3, 59.6, 317.4, 0), Char("+", 61.3, 305.4, 66.5, 317.1, 0),
        Char("3", 74.9, 306.3, 80.2, 317.4, 0), Char("2", 62.1, 319.9, 67.4, 330.9, 0),
        Char(".", 85.1, 309.0, 87.7, 320.2, 0),
    ]
    g = Graphics(hrules=[(318.7, 47.1, 82.1)], ink=[(68.9, 305.5, 80.1, 315.9), (48.3, 303.4, 80.8, 316.6)])
    out = _typeset_math(chars, g)
    text = "".join(c.c for c in out if c not in (chars[0], chars[1], chars[-1]))
    assert text.strip("\u2063\u2064") == "(√(2+√3))\u20442"
    assert g.ink == []  # the signs are not a drawing


def test_latex_inline_writes_formulas_set_apart_as_inline_math():
    from papero_extract.model import Document, Page
    from papero_extract.render import to_markdown, to_text

    formula = Block(type="formula", bbox=None, text="E = mc²", latex="E = mc^{2}", number="(1)")
    doc = Document(pages=[Page(number=1, width=100, height=100, blocks=[formula])], page_count=1)
    assert to_markdown(doc, math="latex-inline").strip() == "$E = mc^{2}$  (1)"
    assert to_text(doc, math="latex-inline").strip() == "$E = mc^{2}$  (1)"
    assert "$$" in to_markdown(doc, math="latex")


def test_hidden_paragraph_marks_are_dropped_but_negation_stays():
    def word(text, x, y=10.0):
        return [Char(c, x + 5 * k, y, x + 5 * k + 5, y + 9, 0) for k, c in enumerate(text)]

    end = word("fim.", 0) + word("¬¬", 20)  # "respostas.¬¬"
    assert "".join(c.c for c in _without_paragraph_marks(end)) == "fim."
    logic = word("a", 0) + [Char("¬", 10, 10, 15, 19, 0, 2)] + word("p", 15)  # "a ¬p"
    assert "".join(c.c for c in _without_paragraph_marks(logic)) == "a¬p"


def _bitmap(rows: list[str]) -> list[list[bool]]:
    return [[c == "#" for c in r] for r in rows]


def test_unmapped_symbol_glyphs_are_read_from_their_ink():
    plus = ["....#....", "....#....", "#########", "....#....", "....#...."]
    times = ["#.......#", ".#.....#.", "..#...#..", "...#.#...", "....#....", "...#.#...", "..#...#..", ".#.....#.", "#.......#"]
    equals = ["##########", "..........", "..........", "##########"]
    # the top and bottom pieces of a tall "(" and the extension between them
    h = 26
    xs = [round(1 + 8 * (1 - y / (h * 0.5)) ** 2) if y < h * 0.5 else 1 for y in range(h)]
    top = ["".join("#" if x <= c <= x + 1 else "." for c in range(11)) for x in xs]
    bottom = top[::-1]
    ext = ["#"] * 12
    assert classify(_bitmap(plus)) == "+"
    assert classify(_bitmap(times)) == "×"
    assert classify(_bitmap(equals)) == "="
    assert classify(_bitmap(top)) == "("
    assert classify(_bitmap(bottom)) == "(~"
    assert classify(_bitmap([r[::-1] for r in top])) == ")"
    assert classify(_bitmap(ext)) == "|"


def _square(x, y, s=16):
    return [(y, x, x + s), (y + s, x, x + s)], [(x, y, y + s), (x + s, y, y + s)]


def test_pedigree_of_circles_and_squares_joined_by_lines_is_a_figure():
    h, v = [], []
    for x, y in ((300, 100), (300, 150)):  # father (a square) and, a generation down, a son
        sh, sv = _square(x, y)
        h += sh
        v += sv
    ink = [(260, 100, 276, 116), (260, 150, 276, 166)]  # mother and a daughter: circles
    h += [(108, 276, 300), (140, 268, 308)]  # the couple's line, the sibship line
    v += [(288, 108, 140), (268, 140, 150), (308, 140, 150)]  # descent, and down to each child
    boxes = _node_diagrams(Graphics(hrules=h, vrules=v, ink=ink), 600 * 800)
    assert len(boxes) == 1
    x0, y0, x1, y1 = boxes[0]
    assert x0 <= 260 and y0 <= 100 and x1 >= 316 and y1 >= 166


def test_a_legend_of_lone_symbols_is_no_diagram():
    ink = [(300, 100 + k * 22, 316, 116 + k * 22) for k in range(5)]
    assert _node_diagrams(Graphics(ink=ink), 600 * 800) == []


def test_option_letters_come_before_their_drawing_and_out_of_formulas():
    fig = Block("figure", (300, 100, 420, 160))
    letter = Block("paragraph", (290, 125, 299, 135), text="A")
    blocks = [fig, letter]
    _letters_before_figures(blocks)
    assert blocks == [letter, fig]
    f = Block("formula", (30, 500, 110, 520), text="_A d(Q) = 1/4 d(R)", latex="_A d(Q) =\\frac{1}{4}d(R)")
    _option_formulas([f])
    assert (f.marker, f.text, f.latex) == ("A", "d(Q) = 1/4 d(R)", "d(Q) =\\frac{1}{4}d(R)")
    doc = Document([Page(1, 600, 800, [letter, fig, f])], 1)
    md = to_markdown(doc, math="latex-inline")
    assert "A <!-- figura: figura -->" in md
    assert "A $d(Q) =\\frac{1}{4}d(R)$" in md


def test_back_cover_of_codes_is_furniture_but_a_last_page_of_text_is_not():
    codes = "02 03 6 Cinza 12 Libras 11 Ledor 8 Rosa 7 Azul 5 Amarelo 1 Azul 2 Amarelo 3 Branco 1 Dia 4° Capa"
    pages = [Page(i, 600, 800, [Block("paragraph", (50, 50, 500, 60), text="Texto da prova com palavras.")]) for i in range(1, 4)]
    cover = Page(4, 600, 800, [Block("paragraph", (50, 50, 500, 60), text=codes), Block("figure", (50, 100, 200, 200))])
    _mark_back_cover(pages + [cover])
    assert {b.type for b in cover.blocks} == {"footer"}
    prose = Page(4, 600, 800, [Block("paragraph", (50, 50, 500, 60), text="A tabela mostra os dados de 2019 e 2020 para cada uma das regiões estudadas.")])
    _mark_back_cover(pages + [prose])
    assert prose.blocks[0].type == "paragraph"


def test_clean_gutter_beside_a_column_that_is_mostly_pictures():
    right = [(300, 60 + k * 12, 540, 70 + k * 12) for k in range(50)]  # a full column of text
    left = [(32, 60 + k * 12, 280, 70 + k * 12) for k in range(7)] + [(32, 700, 280, 710)]
    assert len(gutters(right + left)) == 1


def test_drawn_cube_root_takes_its_index_and_leaves_no_chart():
    # ENEM 2024 Q149 "E 3∛12": the root is a filled path; its index "3" sits in the hook.
    chars = [
        Char("3", 304.6, 719.8, 310.0, 733.1, 0), Char("3", 310.5, 719.2, 314.1, 727.8, 0),
        Char("1", 315.9, 719.8, 321.3, 733.1, 0), Char("2", 321.4, 719.8, 326.8, 733.1, 0),
    ]
    box = (310.4, 720.2, 327.0, 730.7)
    g = Graphics(ink=[box], fills=[box])
    out = _typeset_math(chars, g)
    assert "".join(c.c for c in sorted(out, key=lambda c: c.x0)) == "3∛12"
    assert g.fills == [] and g.ink == []
    assert inline_latex("E 3∛12") == "E $3\\sqrt[3]{12}$"


def test_stop_after_a_fraction_stays_out_of_it():
    from papero_extract.mathtext import latexify

    assert latexify("cos(θ) = 2⁄3.").endswith("\\frac{2}{3}.")
    assert latexify("2⁄3.5").endswith("\\frac{2}{3.5}")


def test_schematic_bars_without_text_are_a_figure():
    from papero_extract.layout import _schematic_bars

    # UNICAMP 2025 Q69: four bars of a day (light and dark), all of one size, no text on them.
    day = [(87.7, 96.1, 245.7, 114.7), (87.7, 116.3, 245.7, 134.9), (87.7, 136.5, 245.7, 155.1), (87.7, 156.7, 245.7, 175.2)]
    assert _schematic_bars(Graphics(fills=day), [], 595 * 842) == [[87.7, 96.1, 245.7, 175.2]]
    # Q72: four chromosomes in a row, each a bar with three bands.
    bars = []
    for x in (347.0, 395.3, 447.6, 495.8):
        bars += [(x, 335.9, x + 3.8, 412.4)] + [(x, y, x + 3.8, y + 8.8) for y in (342.6, 366.7, 393.0)]
    assert _schematic_bars(Graphics(fills=bars), [], 595 * 842) == [[347.0, 335.9, 499.6, 412.4]]
    # Shaded table cells hold their text: no figure.
    cells = [_Span(90, 100, 150, 110), _Span(90, 120, 150, 130), _Span(90, 140, 150, 150), _Span(90, 160, 150, 170)]
    assert _schematic_bars(Graphics(fills=day), cells, 595 * 842) == []


def test_pedigree_squares_are_no_schematic_bars():
    from papero_extract.layout import _schematic_bars

    squares = [(100 + 20 * k, 300, 108 + 20 * k, 308) for k in range(6)]
    assert _schematic_bars(Graphics(fills=squares), [], 595 * 842) == []


def test_drawings_joined_by_lines_are_one_figure():
    # UNICAMP 2026 Q37: five cows (each too small to be a figure) joined by a family tree.
    ink = [(345, 336, 414, 384), (456, 336, 525, 384), (310, 419, 380, 467), (403, 420, 473, 468), (493, 420, 563, 467)]
    h = [(362, 418, 450), (405, 345, 520)]
    v = [(433, 362, 416), (345, 405, 417), (520, 405, 417)]
    boxes = _joined_drawings(Graphics(hrules=h, vrules=v, ink=ink), 595, 842)
    assert [[round(x) for x in b] for b in boxes] == [[310, 336, 563, 468]]
    # Without the lines they stay apart: no figure.
    assert _joined_drawings(Graphics(ink=ink), 595, 842) == []
