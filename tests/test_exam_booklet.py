"""An exam booklet laid out like the national exams (ENEM): two columns with a microprint strip
in the gutter, the printer's slug under the page, "QUESTÃO n" at the top of pages, options
whose letters carry no punctuation, options set in pieces, and stacked fractions in the text."""

import pytest

from fixtures import _pdf
from papero_extract import extract
from papero_extract.layout import _running_numbers

LINE = "Texto de apoio da questão com palavras suficientes para ocupar a coluna."


def _fraction(pdf, x: float, y: float, num: str, den: str) -> float:
    """A fraction drawn stacked: numerator, rule, denominator. Returns the x after it."""
    width = max(pdf.get_string_width(num), pdf.get_string_width(den))
    em = pdf.font_size  # mm
    pdf.text(x + (width - pdf.get_string_width(num)) / 2, y - 0.66 * em, num)
    pdf.line(x - 0.4, y - 0.38 * em, x + width + 0.4, y - 0.38 * em)
    pdf.text(x + (width - pdf.get_string_width(den)) / 2, y + 0.76 * em, den)
    return x + width + 1


def booklet_pdf(path):
    pdf, F = _pdf()
    pdf.set_line_width(0.2)
    number = 1
    for page in range(1, 4):
        pdf.add_page()
        # microprint strip down the gutter, rotated
        pdf.set_font(F, size=1.8)
        for k in range(40):
            with pdf.rotation(90, 105, 280 - k * 6.5):
                pdf.text(105, 280 - k * 6.5, "ENEM2024ENEM2024")
        # the printer's slug, under the visible page
        pdf.set_font(F, size=7)
        pdf.text(20, 300, f"prova.indd {page} 28/08/2024 16:10:59")
        for col, x in enumerate((15, 112)):
            pdf.set_font(F, "B", 11)
            pdf.text(x, 18, f"QUESTÃO {number}")
            pdf.set_font(F, size=10)
            y = 26
            for _ in range(6):
                pdf.text(x, y, LINE[:43])
                y += 5.5
            if col == 0:
                pdf.text(x, y, "A medida da área, em metro quadrado, é")
                y += 5.5
                for letter, option in zip("ABCDE", ("4,18.", "8,36.", "41,80.", "83,60.", "418,00.")):
                    pdf.text(x, y, f"{letter} {option}")
                    y += 5.5
            else:
                pdf.text(x, y, "A expressão que relaciona os valores é")
                y += 8
                for letter, (n, d) in zip("ABCDE", ("14", "12", "34", "32", "23")):
                    pdf.text(x, y, letter)
                    after = _fraction(pdf, x + 8, y, n, d)
                    pdf.text(after, y, "do total")
                    y += 11
            number += 1
        pdf.set_font(F, size=10)
        pdf.text(15, 250, "A razão é")
        after = _fraction(pdf, 15 + pdf.get_string_width("A razão é") + 1.5, 250, "1", "4")
        pdf.text(after, 250, "e a tela mede 3")
        _fraction(pdf, after + pdf.get_string_width("e a tela mede 3") + 0.3, 250, "1", "2")
        pdf.set_font(F, size=8)
        pdf.text(60, 290, f"CIÊNCIAS DA NATUREZA • 2º DIA • CADERNO 7 • AZUL {page}")
    pdf.output(str(path))
    return path


@pytest.fixture(scope="module")
def booklet(tmp_path_factory):
    return extract(booklet_pdf(tmp_path_factory.mktemp("booklet") / "prova.pdf"), tika=False)


def test_microprint_and_printer_slug_are_dropped(booklet):
    text = booklet.text
    assert "ENEM2024" not in text
    assert ".indd" not in text and "16:10:59" not in text


def test_columns_read_one_after_the_other_despite_the_strip(booklet):
    md = booklet.to_markdown()
    assert md.index("QUESTÃO 1") < md.index("418,00.") < md.index("QUESTÃO 2")


def test_question_headings_at_the_top_of_pages_are_kept(booklet):
    text = booklet.text
    assert all(f"QUESTÃO {n}" in text for n in range(1, 7))
    # the footer, whose only moving number is the page's, is still furniture
    assert "CADERNO 7" not in booklet.to_markdown()


def test_bare_lettered_options_are_items(booklet):
    items = [(b.marker, b.text) for b in booklet.pages[0].blocks if b.type == "list_item"]
    assert ("A", "4,18.") in items and ("E", "418,00.") in items
    # "A medida…" opens the stem, it is not option A
    assert not any(t.startswith("medida") for _, t in items)


def test_options_in_pieces_are_not_a_table(booklet):
    assert not booklet.tables
    items = [b for b in booklet.pages[0].blocks if b.type == "list_item"]
    assert [b.marker for b in items if "do total" in b.text] == list("ABCDE")


def test_stacked_fraction_in_text_is_latex(booklet):
    md = booklet.to_markdown(math="latex")
    assert "\\frac{1}{4}" in md
    assert "\\frac{3}{2}" in md  # an option set in pieces
    assert "3 \\frac{1}{2}" in md or "3 $\\frac{1}{2}$" in md  # a mixed number
    assert "3 1/2" in booklet.text and "31/2" not in booklet.text


@pytest.mark.parametrize(
    ("by_page", "running"),
    [
        ({1: (2, 7, 1), 2: (2, 2, 7), 3: (2, 7, 3)}, True),  # page number, left or right
        ({4: (12,), 5: (12,), 6: (12,)}, True),  # "VOL. 12"
        ({2: (117,), 5: (131,), 9: (148,)}, False),  # "QUESTÃO 117", "QUESTÃO 131"…
        ({1: (), 2: ()}, True),
    ],
)
def test_running_numbers(by_page, running):
    assert _running_numbers(by_page) is running
