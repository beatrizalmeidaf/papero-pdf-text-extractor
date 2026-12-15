"""Does a PDF carry a text layer papero can read? Per page: readable text, scanned image,
invisible OCR text, or glyphs without Unicode (fonts without ToUnicode, or with a map that
gives other letters)."""

from __future__ import annotations

import ctypes
import re
from collections import Counter
from dataclasses import dataclass, field

import pypdfium2 as pdfium
import pypdfium2.raw as pr

from .extractor import EncryptedPDFError, InvalidPDFError

MIN_WORD_CHARS = 30
BAD_SHARE = 0.1
IMAGE_SHARE = 0.6
NATIVE_SHARE = 0.9
SHIFTED_SHARE = 0.065
MIN_SHIFT_WORDS = 40

_WORD = re.compile(r"[^\W\d_]{4,}")
_WORD_CASE = re.compile(r"[^\W\d_][^\W\d_A-ZÀ-Þ]*|[A-ZÀ-Þ]+")
_VOWELS = frozenset("aeiouyáéíóúâêôãõàüAEIOUYÁÉÍÓÚÂÊÔÃÕÀÜ")

PAGE_KINDS = ("text", "scanned", "ocr_layer", "unmapped", "blank")


@dataclass
class TextLayer:
    kind: str
    pages: list[str] = field(default_factory=list)

    @property
    def native(self) -> bool:
        return self.kind == "native"

    def to_dict(self) -> dict:
        counts = Counter(self.pages)
        return {
            "kind": self.kind,
            "native": self.native,
            "page_count": len(self.pages),
            "pages": self.pages,
            "counts": {k: counts[k] for k in PAGE_KINDS if counts[k]},
        }


def _objects(raws):
    for o in raws:
        yield o
        if pr.FPDFPageObj_GetType(o) == pr.FPDF_PAGEOBJ_FORM:
            yield from _objects(
                [pr.FPDFFormObj_GetObject(o, i) for i in range(pr.FPDFFormObj_CountObjects(o))]
            )


def shifted_share(text: str) -> float:
    """Share of the letters in words that are no words: capitals inside them or hardly a
    vowel. Fonts whose Unicode map is off by a constant (ENEM 2018: "PRVWUDGR QR JUi¿FR"
    for "mostrado no gráfico") give 9 to 70% of a page; real text stays under 5%."""
    words = _WORD.findall(text)
    if len(words) < MIN_SHIFT_WORDS:
        return 0.0
    bad = sum(
        len(w)
        for w in words
        if not _WORD_CASE.fullmatch(w) or sum(c in _VOWELS for c in w) < len(w) * 0.2
    )
    return bad / sum(map(len, words))


def page_kind(page: pdfium.PdfPage) -> str:
    width, height = page.get_size()
    textpage = page.get_textpage()
    n = textpage.count_chars()
    text = textpage.get_text_range() if n else ""
    words = sum(c.isalnum() for c in text)
    bad = sum(
        c == "�" or (ord(c) < 32 and c not in "\r\n\t") or 0xE000 <= ord(c) <= 0xF8FF for c in text
    )
    image_area = 0.0
    visible = invisible = 0
    box = [ctypes.c_float() for _ in range(4)]
    raws = [pr.FPDFPage_GetObject(page.raw, i) for i in range(pr.FPDFPage_CountObjects(page.raw))]
    for o in _objects(raws):
        kind = pr.FPDFPageObj_GetType(o)
        if kind == pr.FPDF_PAGEOBJ_IMAGE:
            if pr.FPDFPageObj_GetBounds(o, *(ctypes.byref(v) for v in box)):
                left, bottom, right, top = (v.value for v in box)
                image_area = max(image_area, (right - left) * (top - bottom))
        elif kind == pr.FPDF_PAGEOBJ_TEXT:
            if pr.FPDFTextObj_GetTextRenderMode(o) == pr.FPDF_TEXTRENDERMODE_INVISIBLE:
                invisible += 1
            else:
                visible += 1
    if words < MIN_WORD_CHARS:
        return "scanned" if image_area >= width * height * IMAGE_SHARE or n == 0 else "blank"
    if invisible > visible:
        return "ocr_layer"
    if bad > max(20, n * BAD_SHARE) or shifted_share(text) > SHIFTED_SHARE:
        return "unmapped"
    return "text"


def text_layer(source, password: str | None = None) -> TextLayer:
    """Classify each page and the whole PDF: `native` when nearly every page with content has
    readable text; otherwise `scanned`, `unmapped`, `ocr_layer` or `mixed`."""
    try:
        pdf = pdfium.PdfDocument(source, password=password)
    except pdfium.PdfiumError as error:
        if "password" in str(error).lower():
            raise EncryptedPDFError("O PDF é protegido por senha.") from error
        raise InvalidPDFError(f"PDF inválido: {error}") from error
    try:
        pages = [page_kind(pdf[i]) for i in range(len(pdf))]
    finally:
        pdf.close()
    content = [k for k in pages if k != "blank"] or pages
    counts = Counter(content)
    kind = "mixed"
    for name, label in (
        ("text", "native"),
        ("scanned", "scanned"),
        ("unmapped", "unmapped"),
        ("ocr_layer", "ocr_layer"),
    ):
        if content and counts[name] >= len(content) * NATIVE_SHARE:
            kind = label
            break
    return TextLayer(kind, pages)
