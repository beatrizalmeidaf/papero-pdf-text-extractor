"""Public tenders as published: letterhead paper, signature stamps, watermarks, tight tables."""

import pytest
from PIL import Image

from fixtures import _pdf
from papero_extract import extract
from papero_extract.fidelity import assess, reference_text

BODY = [
    "O valor total estimado da contratação é de R$ 1.228.075,40 (um milhão, duzentos",
    "e vinte e oito mil, setenta e cinco reais e quarenta centavos), conforme o termo",
    "de referência anexo a este edital, observadas as condições de habilitação e os",
    "prazos definidos pela administração para o recebimento das propostas no portal.",
]
STAMP = "Assinado por 1 pessoa: FULANA DE TAL. Para verificar acesse https://exemplo.gov.br/07FE"


def _write(pdf, F, y=60):
    pdf.set_font(F, size=11)
    for k in range(16):
        pdf.text(20, y + 6 * k, BODY[k % 4])


def _page(tmp_path, letterhead=False, margin=False, watermark=False):
    pdf, F = _pdf()
    pdf.add_page()
    if letterhead:
        paper = tmp_path / "paper.png"
        Image.new("RGB", (210, 297), (250, 250, 250)).save(paper)
        pdf.image(str(paper), 0, 0, 210, 297)
    _write(pdf, F)
    if margin:
        pdf.set_font(F, size=7)
        with pdf.rotation(90, 203, 260):
            pdf.text(203, 260, STAMP)
    if watermark:
        pdf.set_font(F, size=48)
        with pdf.rotation(55, 40, 260):
            pdf.text(40, 260, "Assinado Digitalmente")
    out = tmp_path / "edital.pdf"
    pdf.output(str(out))
    return out


@pytest.mark.parametrize(
    "marks",
    [
        {"letterhead": True},
        {"margin": True},
        {"watermark": True},
        {"letterhead": True, "margin": True, "watermark": True},
    ],
)
def test_marks_on_the_page_leave_its_text_alone(tmp_path, marks):
    plain = extract(_page(tmp_path), tika=False).to_text()
    path = _page(tmp_path, **marks)
    doc = extract(path, tika=False)
    assert doc.to_text() == plain
    assert not assess(doc, reference_text(path)).issues
    footers = " ".join(b.text for b in doc.pages[0].blocks if b.type == "footer")
    assert ("FULANA DE TAL" in footers) == bool(marks.get("margin"))


def test_cells_with_no_padding_are_cut_at_the_rule(tmp_path):
    pdf, F = _pdf()
    pdf.add_page()
    pdf.set_font(F, size=10)
    left = ["Quadros, circuitos,", "Pisos e bases,"]
    right = ["Área construída", "Área revestida"]
    x, y, h = 30, 60, 12
    w = max(pdf.get_string_width(t) for t in left) + 0.1
    for r in range(3):
        pdf.line(x, y + r * h, x + 2 * w, y + r * h)
    for c in range(3):
        pdf.line(x + c * w, y, x + c * w, y + 2 * h)
    for r in range(2):
        pdf.text(x + w - pdf.get_string_width(left[r]), y + r * h + 7, left[r])
        pdf.text(x + w + 0.05, y + r * h + 7, right[r])
    out = tmp_path / "t.pdf"
    pdf.output(str(out))
    assert extract(out, tika=False).tables[0].rows == [
        list(p) for p in zip(left, right, strict=True)
    ]


def _continued(tmp_path):
    pdf, F = _pdf()
    pdf.add_page()
    _write(pdf, F)
    pdf.text(20, 270, "a) declaração de que não emprega menor, nos termos do")
    pdf.add_page()
    pdf.set_font(F, size=11)
    pdf.text(20, 20, "inciso XXXIII do artigo sétimo da Constituição Federal.")
    pdf.add_page()
    pdf.set_font(F, size=11)
    pdf.text(20, 20, "outra página, sem relação com a primeira, segue aqui.")
    out = tmp_path / "c.pdf"
    pdf.output(str(out))
    return out


def test_item_cut_by_the_page_says_where_it_goes_on(tmp_path):
    path = _continued(tmp_path)
    doc = extract(path, tika=False)
    item = next(b for b in doc.pages[0].blocks if "menor" in b.text)
    assert item.text.endswith("Constituição Federal.")
    assert [c["page"] for c in item.continues] == [2]
    assert not assess(doc, reference_text(path)).issues


def test_pages_that_do_not_follow_are_not_joined(tmp_path):
    doc = extract(_continued(tmp_path), tika=False, pages="1,3")
    assert "outra página" not in " ".join(b.text for b in doc.pages[0].blocks)
