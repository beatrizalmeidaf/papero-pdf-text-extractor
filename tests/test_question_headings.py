"""Every question opens with one heading, "## QUESTÃO 06", however the exam prints its label:
as a title, in bold, at the end of a section title, as the number alone (FUVEST), or as the
word over a large number in a column left of the question (UERJ)."""

import pytest

from fixtures import _pdf
from papero_extract import extract
from papero_extract.layout import Char, _mid_word
from papero_extract.mathtext import inline_latex
from papero_extract.render import md_table, question_headings


@pytest.mark.parametrize(
    ("md", "out"),
    [
        ("# QUESTÃO 12\n\nTexto", "## QUESTÃO 12\n\nTexto"),
        ("### Questão 7", "## QUESTÃO 7"),
        ("**Questão 45**\n\nx", "## QUESTÃO 45\n\nx"),
        ("QUESTÃO 3**", "## QUESTÃO 3"),
        ("# Quest ão 55", "## QUESTÃO 55"),
        ("# QUESTÃO N.º 4", "## QUESTÃO 4"),
        ("QUESTÃO 101  \nO texto segue", "## QUESTÃO 101\n\nO texto segue"),
        ("## QUESTÃO\n\n## 06\n\nNas práticas", "## QUESTÃO 06\n\nNas práticas"),
        ("**QUESTÃO 5** O iodo-131", "## QUESTÃO 5\n\nO iodo-131"),
        ("# QUESTÃO 37 Se você é feito de música", "## QUESTÃO 37\n\nSe você é feito de música"),
        (
            "**LINGUAGENS Questões de 01 a 45  \n"
            "Questões de 01 a 05 (opção inglês)  \nQUESTÃO 01**",
            "**LINGUAGENS Questões de 01 a 45  \nQuestões de 01 a 05 (opção inglês)**\n\n"
            "## QUESTÃO 01",
        ),
        (
            "**Questões de 01 a 05 (opção espanhol)  \nQUESTÃO 01  \nEl vírus de la cancelación**",
            "**Questões de 01 a 05 (opção espanhol)**\n\n## QUESTÃO 01\n\n"
            "**El vírus de la cancelación**",
        ),
    ],
)
def test_question_labels_become_one_heading(md, out):
    assert question_headings(md) == out


@pytest.mark.parametrize(
    "md",
    ["Na questão 3 vimos", "Questão 3 trata de", "QUESTÃO\n\nO texto", "## 2024", "01\n\nA\n\n02"],
)
def test_text_that_only_mentions_a_question_is_left_alone(md):
    assert question_headings(md) == md


def test_numbers_alone_are_questions_only_when_they_count_through_the_exam():
    md = "01\n\nA\n\n02\n\nB\n\n**03**\n\nC\n\n## 05\n\nE\n\n06\n\nF\n\n2024"
    assert question_headings(md) == (
        "## QUESTÃO 01\n\nA\n\n## QUESTÃO 02\n\nB\n\n## QUESTÃO 03\n\nC\n\n"
        "## QUESTÃO 05\n\nE\n\n## QUESTÃO 06\n\nF\n\n2024"
    )


def test_a_page_number_is_not_a_question_where_the_word_is_printed():
    assert question_headings("## 17\n\n# QUESTÃO 139") == "## 17\n\n## QUESTÃO 139"


def test_math_letters_left_in_the_prose_are_written_as_latex():
    assert inline_latex("a frequência da luz (𝑓) e a constante (ℎ)") == (
        "a frequência da luz ($f$) e a constante ($h$)"
    )
    assert inline_latex("0,8 < ℎ ≤ 1") == "$0,8 < h \\leq 1$"


def test_table_cells_carry_their_math_as_latex():
    rows = [["Material", "Índice 𝑛₁"], ["e", "𝑚(𝑥) = 𝑓(𝑥 − 3)"]]
    assert md_table(rows, "latex-inline").splitlines() == [
        "| Material | Índice $n_1$ |",
        "|---|---|",
        "| e | $m(x) = f(x - 3)$ |",
    ]
    assert "𝑛₁" in md_table(rows)


def test_a_frame_ending_inside_a_word_is_not_a_root():
    word = [Char(c, 10 + 5 * k, 0, 15 + 5 * k, 10, 0) for k, c in enumerate("QUESTÃO")]
    assert _mid_word(word[:3], word, 10)
    assert not _mid_word(word, word, 10)


def uerj_pdf(path):
    """The UERJ layout: "QUESTÃO" over a number four lines tall, in a column left of the
    question; the label of the next page also set beyond the right edge of this one."""
    pdf, F = _pdf()
    pdf.add_page()
    y = 30
    for number, first in (
        (44, "Considere a reação química representada abaixo."),
        (45, "O iodo-131 é um radioisótopo."),
    ):
        pdf.set_font(F, size=8)
        pdf.text(10, y, "QUESTÃO")
        pdf.set_font(F, size=36)
        pdf.text(9, y + 12, str(number))
        pdf.set_font(F, size=10)
        for k, line in enumerate(
            (first, "Segunda linha do enunciado da questão.", "Terceira linha.")
        ):
            pdf.text(32, y + k * 5, line)
        pdf.text(32, y + 20, "(A) 4")
        pdf.text(32, y + 25, "(B) 12")
        y += 50
    pdf.set_font(F, size=8)
    pdf.text(215, 30, "QUESTÃO")
    pdf.set_font(F, size=36)
    pdf.text(214, 42, "46")
    pdf.output(str(path))
    return path


def test_a_label_in_a_margin_column_opens_its_question(tmp_path):
    md = extract(uerj_pdf(tmp_path / "uerj.pdf")).to_markdown(math="latex-inline")
    assert md.count("## QUESTÃO") == 2
    q44, q45 = md.index("## QUESTÃO 44"), md.index("## QUESTÃO 45")
    assert q44 < md.index("Considere a reação") < md.index("(B) 12") < q45 < md.index("O iodo-131")
    assert "45 " not in md.replace("## QUESTÃO 45", "")


def test_mathtype_vector_arrow_goes_onto_its_letter():
    from papero_extract.layout import _vector_arrows
    from papero_extract.symbols import VECTOR_ARROW, normalize_char

    assert normalize_char("", "DHMNKN+MT-Extra") == VECTOR_ARROW
    assert normalize_char("", "Symbol") == "ρ"
    arrow = Char(VECTOR_ARROW, 10.5, 0, 14, 8, 0)
    letter = Char("F", 10, 8, 16, 20, 0)
    word = Char("e", 40, 8, 46, 20, 0)
    assert [c.c for c in _vector_arrows([arrow, letter, word])] == ["F⃗", "e"]
    assert inline_latex("da Terra, F⃗_(Terra), e da Lua") == (
        "da Terra, $\\overrightarrow{F}_{Terra}$, e da Lua"
    )
