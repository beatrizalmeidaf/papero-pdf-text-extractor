"""Geometric layout analysis on top of PDFium.

Pipeline for one page (all coordinates top-left origin, in points):

    chars ──► spans (runs on one baseline, split at wide gaps; super/subscripts kept)
    paths/images ──► rules, ruled tables, figures
    spans + atoms ──► column-aware XY-cut ──► bands in reading order
    bands ──► unruled tables, lines ──► paragraphs, lists, formulas, code

Document-level passes (headings by font size, running headers/footers, captions)
live in `finalize()` so pages can be analysed in parallel processes.

The browser engine (`docs/assets/engine.js`) implements the same algorithm on top
of pdf.js; thresholds are named alike in both files.
"""

from __future__ import annotations

import bisect
import ctypes
import io
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import cached_property

import pypdfium2 as pdfium
import pypdfium2.raw as pr

from .columns import area_of, columns
from .columns import gutters as page_gutters
from .glyphshape import render_shape
from .model import FURNITURE, Block, ImageData, Page
from .symbols import (
    BELOW_ACCENTS,
    BULLETS,
    SPACING_ACCENTS,
    SUBSCRIPT,
    SUPERSCRIPT,
    VECTOR_ARROW,
    WORD_SCRIPT,
    compose_accent,
    is_math_font,
    latex_escape,
    latex_repair,
    math_score,
    normalize_char,
    script_style,
    sqrt_args,
    strip_accents_lower,
    to_subscript,
    to_superscript,
)
from .tex_fonts import NEGATED, NOT, is_tex_producer, tex_char, tex_encoding

SPAN_GAP_EM = 0.9
JUSTIFIED_GAP_EM = 2.6
WORD_GAP_EM = 0.18
PARA_GAP_EM = 0.55
GUTTER_MIN = 5.0
RULE_MAX = 2.5
EDGE_ZONE = 0.09
TEXT_LIKE_CHARS = 15
PROSE_LINE_CHARS = 40
NEWLINE = chr(10)
_PUA_START, _PUA_END = chr(0xE000), chr(0xF8FF)

_ENUM = re.compile(
    r"^(\(?(\d{1,3}(\.\d{1,3})*|[a-zA-Z]|[ivxlcdmIVXLCDM]{1,5})[.)]|\(\d{1,3}\)|\([a-z]\))(?=\s|$)"
    r"|^\([A-Ea-e]\)(?=[^\s)])"
)
_NUMBERED_HEADING = re.compile(r"^(\d{1,2}(\.\d{1,2}){0,4})\.?\s+\S")
_CAPTION = re.compile(
    r"^(fig(ura|ure)?|tab(ela|le)?|quadro|gr[aá]fico|chart|imagem|image|"
    r"equa[cç][aã]o|equation|listing|algoritmo|algorithm|esquema|diagrama|diagram)"
    r"\.?\s*((?:[a-z]\.)?\d+(\.\d+)?|[ivxlc]+)\s*([.:\-–—|]|\s|$)",
    re.IGNORECASE,
)
_STRICT_CAPTION = re.compile(
    _CAPTION.pattern.replace(r"([.:\-–—|]|\s|$)", r"[.:\-–—|]"), re.IGNORECASE
)
_MATH_WORDS = frozenset({
    "sen", "sin", "cos", "tg", "tan", "cotg", "cot", "sec", "cossec", "csc", "log", "ln", "exp",
    "lim", "max", "min", "arg", "sup", "inf", "det", "mod", "mdc", "mmc", "dx", "dy", "dt",
    "sgn", "if", "else", "otherwise", "for", "where", "and", "or", "with", "all",
})  # fmt: skip
_LABEL = re.compile(r"[^\W\d_]{3,}:\s")
_KEY_VALUE = re.compile(r"^[^:]{2,40}:\s+\S")
_EQ_NUMBER = re.compile(r"^\(\s*\d{1,3}(\.\d{1,3})?[a-z]?\s*\)$")
_PAGE_NUMBER = re.compile(
    r"^\s*(?:(?:p[áa]g(?:ina)?|page|p)\.?\s*)?[-–—(\[]?\s*(\d{1,4}|[ivxlcdm]{1,6})\s*[-–—)\]]?"
    r"(?:\s*(?:/|de|of)\s*\d{1,4})?\s*$",
    re.IGNORECASE,
)


MICROTEXT_PT = 3.0


def _readable(chars: list[Char], fonts: list[FontInfo], width: float, height: float) -> list[Char]:
    """Drop what a reader of the page never sees: glyphs above or below the visible box (the
    printer's slug: "prova.indd 5 28/08/2024 16:10:59") and microprint. (A line that runs off
    the right edge is kept: it is the page's own text, set too long.)"""
    return [
        c
        for c in chars
        if 0 <= c.cy <= height and c.cx >= 0 and not 0 < fonts[c.font].pt < MICROTEXT_PT
    ]


@dataclass(frozen=True)
class LayoutOptions:
    images: bool = False
    image_scale: float = 2.0
    table_images: bool = True
    formula_images: bool = True
    detect_tables: bool = True
    detect_formulas: bool = True


def _median(values) -> float:
    """`statistics.median`, minus its overhead: it runs for every line of every page."""
    data = sorted(values)
    mid = len(data) // 2
    return data[mid] if len(data) % 2 else (data[mid - 1] + data[mid]) / 2


@dataclass(slots=True)
class FontInfo:
    name: str
    bold: bool
    italic: bool
    math: bool
    mono: bool
    rotated: bool
    white: bool = False
    pt: float = 0.0
    tex: str = ""
    skew: bool = False


@dataclass(slots=True)
class Char:
    c: str
    x0: float
    y0: float
    x1: float
    y1: float
    font: int
    space: int = 0
    newline: bool = False
    script: bool = False
    size: float = field(init=False)
    cx: float = field(init=False)
    cy: float = field(init=False)

    def __post_init__(self) -> None:
        self.size = self.y1 - self.y0
        self.cx = (self.x0 + self.x1) / 2
        self.cy = (self.y0 + self.y1) / 2


@dataclass
class Span:
    chars: list[Char]
    fonts: list[FontInfo]
    x0: float = 0
    y0: float = 0
    x1: float = 0
    y1: float = 0
    size: float = 0
    segments: list[tuple[str, str]] = field(default_factory=list)
    bold: bool = False
    italic: bool = False
    math: float = 0.0
    mono: bool = False

    def __post_init__(self) -> None:
        cs = self.chars
        self.x0 = min(c.x0 for c in cs)
        self.x1 = max(c.x1 for c in cs)
        self.y0 = min(c.y0 for c in cs)
        self.y1 = max(c.y1 for c in cs)
        self.size = _mode_size(cs)
        used = {c.font for c in cs}
        if len(used) == 1:
            font = self.fonts[cs[0].font]
            self.bold, self.italic, self.mono = font.bold, font.italic, font.mono
            self.math = float(font.math)
            rotated = font.rotated
        else:
            fonts = [self.fonts[c.font] for c in cs]
            n = len(fonts)
            self.bold = sum(f.bold for f in fonts) > n * 0.6
            self.italic = sum(f.italic for f in fonts) > n * 0.6
            self.mono = sum(f.mono for f in fonts) > n * 0.8
            self.math = sum(f.math for f in fonts) / n
            rotated = all(self.fonts[i].rotated for i in used)
        if rotated:
            text = "".join((" " if c.space and i else "") + c.c for i, c in enumerate(cs))
            self.segments = [("n", text)]
        else:
            self.segments = _segments(cs, self.size)

    @cached_property
    def text(self) -> str:
        return segments_text(self.segments)

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0


def _mode_size(chars: list[Char]) -> float:
    """Most common glyph size (to the half point)."""
    sizes = [round(c.size * 2) / 2 for c in chars]
    if min(sizes) == max(sizes):
        return sizes[0]
    counts: dict[float, int] = {}
    for k in sizes:
        counts[k] = counts.get(k, 0) + 1
    return max(counts, key=counts.__getitem__)


def _word_gap(prev: Char, ch: Char, gap: float, word_gap: float) -> bool:
    """A space between two glyphs: typed, wide enough, or found by the reader where the font
    changes (a symbol's loose box can cover the gap: "θ na figura")."""
    if ch.space == 2 or gap > word_gap or (ch.space and gap > word_gap * 0.6):
        return True
    return (
        bool(ch.space)
        and ch.font != prev.font
        and gap > -0.5
        and ch.c.isalpha()
        and prev.c.isalpha()
    )


def _segments(chars: list[Char], main: float) -> list[tuple[str, str]]:
    """Text of one line, with superscript / subscript runs marked by baseline shift."""
    sizes = [round(c.size * 2) / 2 for c in chars]
    if min(sizes) == max(sizes):
        shared = sizes[:1] if len(chars) >= 2 else []
    else:
        tally = Counter(sizes)
        shared = [s for s, n in tally.items() if n >= max(2, len(chars) * 0.2)]
    main = max([main, *shared])
    gaps = [b.x0 - a.x1 for a, b in zip(chars, chars[1:], strict=False) if not b.space]
    tracking = max(0.0, _median(gaps)) if len(gaps) >= 3 else 0.0
    word_gap = tracking + max(main, 1) * WORD_GAP_EM
    kinds = []
    small_caps: set[int] = set()
    scripts = min(c.size for c in chars) < main * 0.96 or any(c.script for c in chars)
    if scripts:
        normal = [c for c in chars if abs(c.size - main) <= main * 0.05]
        base = _median([c.y1 for c in normal] or [c.y1 for c in chars])
        top = _median([c.y0 for c in normal] or [c.y0 for c in chars])
    for ch in chars if scripts else ():
        kind = "n"
        if ch.script:
            kind = "sup" if ch.cy < (top + base) / 2 - main * 0.15 else "sub"
        elif (
            ch.size < main * 0.86
            and ch.c.isalpha()
            and ch.c.islower()
            and ch.y0 - top > main * 0.2
            and main * 0.05 < base - ch.y1 < main * 0.3
        ):
            small_caps.add(id(ch))
        elif ch.size < main * 0.86:
            if base - ch.y1 > main * 0.2:
                kind = "sup"
            elif (
                ch.y1 - base > main * 0.08
                or ch.size < main * 0.75
                and ch.c.isalnum()
                and ch.cy - (top + base) / 2 > main * 0.12
            ):
                kind = "sub"
        elif ch.size < main * 0.96:
            if base - ch.y1 > main * 0.25:
                kind = "sup"
            elif ch.y1 - base > main * 0.15:
                kind = "sub"
        kinds.append(kind)
    if not kinds:
        parts = [chars[0].c]
        prev = chars[0]
        for ch in chars[1:]:
            gap = ch.x0 - prev.x1
            if _word_gap(prev, ch, gap, word_gap) and not (ch.c == "," and ch.space < 2):
                parts.append(" ")
            parts.append(ch.c)
            prev = ch
        return [("n", "".join(parts))]
    for k in range(1, len(chars) - 1) if "sup" in kinds or "sub" in kinds else ():
        off_line = abs(chars[k].y1 - base) > main * 0.08
        if kinds[k] == "n" and off_line and kinds[k - 1] == kinds[k + 1] != "n":
            tight = max(chars[k].x0 - chars[k - 1].x1, chars[k + 1].x0 - chars[k].x1) <= main * 0.2
            if tight:
                kinds[k] = kinds[k - 1]
    out: list[list[str]] = []
    prev: Char | None = None
    for ch, kind in zip(chars, kinds, strict=True):
        gap = ch.x0 - prev.x1 if prev else 0
        space = prev is not None and _word_gap(prev, ch, gap, word_gap)
        if ch.c == "," and ch.space < 2:
            space = False
        if kind != "n" and gap <= main * 0.35:
            space = False
        if (
            prev is not None
            and (id(ch) in small_caps or id(prev) in small_caps)
            and (
                _small_cap_pair(prev, ch)
                or (ch.space < 2 and ch.c.isalpha() and prev.c.isalpha() and ch.size == prev.size)
            )
        ):
            space = False
        if out and out[-1][0] == kind:
            out[-1][1] += (" " if space else "") + ch.c
        else:
            if space and out:
                out[-1][1] += " "
            out.append([kind, ch.c])
        prev = ch
    return [(k, t) for k, t in out]


FRACTION_SLASH = chr(0x2044)
FRACTION_END = chr(0x2064)
FRACTION_START = chr(0x2063)


def plain_math(text: str) -> str:
    """The typeset marks as readable text: "1⁄2" + end mark + "O" -> "1/2 O"."""
    if FRACTION_SLASH not in text and FRACTION_END not in text and FRACTION_START not in text:
        return text
    text = re.sub(FRACTION_END + r"(?=[^\W_])", " ", text.replace(FRACTION_SLASH, "/"))
    text = re.sub(r"(?<=[^\W_])" + FRACTION_START, " ", text)
    return text.replace(FRACTION_END, "").replace(FRACTION_START, "")


_GROUPING = frozenset("+-−–±·×÷=<>,;")


def _math_group(group: list[Char]) -> bool:
    """Does this numerator / denominator / radicand need brackets when written on one line?"""
    return len(group) > 1 and any(c.c in _GROUPING or c.space for c in group[1:])


def _drawn_roots(chars: list[Char], g: Graphics) -> list[Char]:
    """A root sign drawn as one path, hook and bar together: a small drawing over its
    radicand, open on the left (where the hook is) and flush on the right. Nested roots
    ("√(2 − √3)") are two such drawings. The sign goes back on the line as "√( … )"."""
    if not chars or not g.ink or len(g.ink) > 2000:
        return chars
    added: list[Char] = []
    dropped: list[Char] = []
    used: list[tuple[float, float, float, float]] = []
    for b in g.ink:
        x0, y0, x1, y1 = b
        inside = [
            c for c in chars if x0 <= c.cx <= x1 and y0 - 1.5 <= c.cy <= y1 + 1.5 and c.c.strip()
        ]
        if not inside or len(inside) > 20:
            continue
        index = _root_index(inside)
        inside = [c for c in inside if c not in index]
        if not inside:
            continue
        size = _median(c.size for c in inside)
        left = min(c.x0 for c in inside) - x0
        right = x1 - max(c.x1 for c in inside)
        top = min(c.y0 for c in inside)
        if not (
            0.7 * size <= y1 - y0 <= 2.5 * size
            and 0.3 * size <= left <= 1.2 * size
            and -1 <= right <= 0.35 * size
            and left > right + 0.25 * size
            and top - 0.6 * size <= y0 <= top + 0.2 * size
            and abs(max(c.y1 for c in inside) - y1) <= 0.4 * size
        ):
            continue
        group = sorted(inside, key=lambda c: c.x0)
        if _mid_word(group, chars, size):
            continue
        head = group[0]
        wrap = len(group) > 1 and not all(c.c.isdigit() for c in group)
        sign = _ROOT_SIGNS[index[0].c] if index else "√"
        added.append(Char(sign, x0, head.y0, head.x0 - 0.04, head.y1, head.font, 0))
        dropped.extend(index)
        if wrap:
            added.append(Char("(", head.x0 - 0.03, head.y0, head.x0 - 0.02, head.y1, head.font, 0))
            added.append(Char(")", x1 + 0.01, head.y0, x1 + 0.02, head.y1, head.font, 0))
        used.append(b)
    if not used:
        return chars
    g.ink = [b for b in g.ink if b not in used]
    g.fills = [f for f in g.fills if not any(_inside(f, b, 0.5) for b in used)]
    return [c for c in chars if c not in dropped] + added


_ROOT_SIGNS = {"3": "∛", "4": "∜"}


def _mid_word(group: list[Char], chars: list[Char], size: float) -> bool:
    """The drawing ends inside a word: the frame of a label ("QUE|STÃO 01", the corner of
    the box drawn over its first letters), not the bar of a root."""
    last = group[-1]
    if not all(c.c.isalpha() for c in group):
        return False
    return any(
        c.c.isalpha() and 0 <= c.x0 - last.x1 <= 0.3 * size and abs(c.cy - last.cy) <= 0.3 * size
        for c in chars
        if c not in group
    )


def _root_index(inside: list[Char]) -> list[Char]:
    """A root's index ("∛6"): one small figure tucked into the hook, standing above the
    radicand's baseline, before it."""
    small = [c for c in inside if c.c in _ROOT_SIGNS]
    big = [c for c in inside if c not in small]
    if len(small) != 1 or not big:
        return []
    i, size = small[0], max(c.size for c in big)
    base = max(c.y1 for c in big)
    if i.size < 0.8 * size and i.y1 < base - 0.15 * size and i.x1 <= min(c.x0 for c in big) + 0.5:
        return small
    return []


def _indices(group: list[Char], up: set[int]) -> list[Char]:
    """The indices in one side of a drawn fraction: digits and letters set smaller than the
    rest and below its baseline (the 2 of "E₂" over "E₁")."""
    group = [c for c in group if c.c.isalnum()]
    if len(group) < 2:
        return []
    big = max(c.size for c in group)
    normal = [c for c in group if c.size >= big * 0.9]
    if len(normal) == len(group):
        return []
    middle = _median(c.cy for c in normal)
    return [
        c for c in group if id(c) not in up and c.size < big * 0.9 and c.cy > middle + big * 0.12
    ]


def _typeset_math(chars: list[Char], g: Graphics) -> list[Char]:
    """Fractions and radicals are drawn, not typed: a numerator, a rule, a denominator; a
    root sign made of strokes over its radicand. Read as plain glyphs they come out as
    "5 12" and "10 2". The geometry says what they are, so they are put back on the line as
    "5⁄12" and "10√2" (and later written as a LaTeX frac and sqrt)."""
    chars = _drawn_roots(chars, g)
    rules = sorted(
        {(round(y, 1), round(a, 1), round(b, 1)) for y, a, b in g.hrules if 3 <= b - a <= 220}
    )
    if not chars or not rules or len(rules) > 500:
        return chars
    gone: set[int] = set()
    drawn: list[tuple[float, float, float, float]] = []
    put: dict[int, list[Char]] = {}
    after: dict[int, list[Char]] = {}

    def row_goes_on(idx: list[int], x0: float, x1: float, size: float, y: float) -> bool:
        """Glyphs on the same row right beside the rule: the row is a line of text, and the
        rule an underline or a table border. (Not the glyphs over a bar of their own at the
        same height: the next fraction of "1/25 × 1/24".)"""
        members = set(idx) | labels
        cy = _median(chars[i].cy for i in idx)
        bars = [(a, b) for ry, a, b in rules if abs(ry - y) <= 1.5 and (a, b) != (x0, x1)]
        return any(
            i not in members
            and c.c not in ".,;:"
            and abs(c.cy - cy) < size * 0.2
            and abs(c.size - size) <= size * 0.06
            and (x0 - size * 1.5 <= c.x1 <= x0 + 0.5 or x1 - 0.5 <= c.x0 <= x1 + size * 1.5)
            and not any(a - 1 <= c.cx <= b + 1 for a, b in bars)
            for i, c in enumerate(chars)
        )

    def spills(idx: list[int], x0: float, x1: float, y: float) -> bool:
        """Other glyphs on the row of these, about the rule and not under a bar of their own:
        the row is a line of text (a source under a table border)."""
        size = _median(chars[i].size for i in idx)
        cy = _median(chars[i].cy for i in idx)
        bars = [(a, b) for ry, a, b in rules if abs(ry - y) <= 1.5 and (a, b) != (x0, x1)]
        members = set(idx)
        return any(
            i not in members
            and abs(c.cy - cy) < size * 0.3
            and c.x1 > x0 - size * 1.5
            and c.x0 < x1 + size * 1.5
            and not any(a - 1 <= c.cx <= b + 1 for a, b in bars)
            for i, c in enumerate(chars)
        )

    labels = {
        k
        for i in range(1, len(chars))
        if chars[i].c == ")"
        and len(chars[i - 1].c) == 1
        and chars[i - 1].c in "abcdeABCDE"
        and (
            i < 2
            or not chars[i - 2].c.isalpha()
            or abs(chars[i - 2].cy - chars[i - 1].cy) > chars[i - 1].size * 0.5
        )
        for k in (i - 1, i)
    }
    by_x = sorted(range(len(chars)), key=lambda i: chars[i].cx)
    centres = [chars[i].cx for i in by_x]

    def walled(y: float, x: float) -> bool:
        return any(abs(vx - x) <= 1.5 and vy0 - 1.5 <= y <= vy1 + 1.5 for vx, vy0, vy1 in g.vrules)

    for y, x0, x1 in rules:
        if walled(y, x0) and walled(y, x1):
            continue
        num: list[int] = []
        den: list[int] = []
        loose: list[int] = []
        under = by_x[bisect.bisect_left(centres, x0 - 1) : bisect.bisect_right(centres, x1 + 1)]
        for i in sorted(under):
            c = chars[i]
            if i in gone or i in put:
                continue
            if abs(c.y1 - y) <= c.size * 0.3 and c.cy < y:
                num.append(i)
            elif abs(c.y0 - y) <= c.size * 0.3 and c.cy > y:
                den.append(i)
            elif abs(c.y0 - y) <= c.size * 0.4 and c.cy > y:
                loose.append(i)
        # A denominator a little further down (fonts with tall glyph boxes), when its row is
        # only that: not a line of text under an underline or a table border.
        if num and loose and not den:
            lsize = _median(chars[i].size for i in loose)
            lcy = _median(chars[i].cy for i in loose)
            loose += [
                i
                for i in under
                if i not in loose
                and i not in num
                and i not in gone
                and i not in put
                and chars[i].cy > y
                and abs(chars[i].cy - lcy) < lsize * 0.3
            ]
            if len(loose) <= 8 and not spills(loose, x0, x1, y):
                den = sorted(loose)
        if not den or len(num) > 40 or len(den) > 40:
            continue
        raised: list[int] = []
        powers: list[int] = []
        if num:
            top = min(chars[i].y0 for i in num)
            nsize = _median(chars[i].size for i in num)
            raised = [
                i
                for i in sorted(under)
                if i not in gone
                and i not in put
                and i not in num
                and i not in den
                and chars[i].y1 <= y + 0.5
                and chars[i].cy < y - nsize * 0.3
                and chars[i].y0 >= top - nsize * 0.4
                and chars[i].size < nsize * 0.9
            ]
            num += raised
            num = [i for i in num if not (chars[i].c in ".," and chars[i].cx > x1 - 1)]
            right = max(chars[i].x1 for i in num) if num else x0
            powers = [
                k
                for k, grp in put.items()
                if k not in gone
                and grp[0].c == FRACTION_START
                and x0 - 1 <= grp[0].x0
                and grp[-1].x1 <= x1 + 1
                and grp[0].x0 >= right - 3
                and top - nsize * 1.2 <= grp[0].cy < y - nsize * 0.3
            ]
        den = [i for i in den if not (chars[i].c in ".," and chars[i].cx > x1 - 1)]
        if not den:
            continue
        dsize = _median(chars[i].size for i in den)
        low = max(chars[i].y1 for i in den)
        den += [
            i
            for i in sorted(under)
            if i not in gone
            and i not in put
            and i not in num
            and i not in den
            and chars[i].y0 >= y - 0.5
            and chars[i].cy > y + dsize * 0.3
            and chars[i].y1 <= low + dsize * 0.6
            and chars[i].size < dsize * 0.9
        ]
        size = _median(chars[i].size for i in num + den)
        width = max(
            max(chars[i].x1 for i in part) - min(chars[i].x0 for i in part)
            for part in (num, den)
            if part
        )
        if num:
            if x1 - x0 > width + size * 1.5 or row_goes_on(num, x0, x1, size, y):
                continue
            if row_goes_on(den, x0, x1, size, y):
                continue
            first = min(num + den)
            up = {id(chars[i]) for i in raised}
            down = {id(c) for part in (num, den) for c in _indices([chars[i] for i in part], up)}
            parts: list[tuple[str, int]] = [(FRACTION_START, chars[first].font)]
            for part in (num, den):
                group = sorted((chars[i] for i in part), key=lambda c: c.x0)
                wrap = _math_group(group)
                if part is den:
                    parts.append((FRACTION_SLASH, chars[first].font))
                wrap = wrap or (part is num and bool(powers))
                if wrap:
                    parts.append(("(", group[0].font))
                parts += [
                    (
                        (to_superscript(c.c) or c.c)
                        if id(c) in up
                        else (to_subscript(c.c) or c.c)
                        if id(c) in down
                        else c.c,
                        c.font,
                    )
                    for c in group
                ]
                if part is num:
                    for k in powers:
                        parts += [("^", group[0].font), ("(", group[0].font)]
                        parts += [(c.c, c.font) for c in put.pop(k)] + [(")", group[0].font)]
                        gone.add(k)
                if wrap:
                    parts.append((")", group[0].font))
            parts.append((FRACTION_END, chars[first].font))
            step = (x1 - x0) / len(parts)
            put[first] = [
                Char(t, x0 + k * step, y - size / 2, x0 + (k + 1) * step - 0.01, y + size / 2, f, 0)
                for k, (t, f) in enumerate(parts)
            ]
            put[first][0].space = 1
            stops = [
                i
                for i in range(first)
                if i not in gone
                and i not in put
                and chars[i].c in ".,;"
                and x1 - 1 <= chars[i].x0 <= x1 + size
                and abs(chars[i].cy - y) < size
            ]
            put[first] += [chars[i] for i in stops]
            gone.update(stops)
            gone.update(i for i in num + den if i != first)
            drawn.append((x0 - 0.5, y - 0.5, x1 + 0.5, y + 0.5))
            continue
        if x1 - x0 > width + size * 0.8:
            continue
        top = min(chars[i].y0 for i in den)
        bottom = max(chars[i].y1 for i in den)
        strokes = [
            (x, yb - ya)
            for x, ya, yb in g.vrules
            if x0 - size * 1.2 <= x <= x0 + 2 and ya < bottom and yb > top
        ] + [
            (b[0], b[3] - b[1])
            for b in g.ink
            if x0 - size * 1.2 <= b[0] and b[2] <= x0 + 2 and b[1] < bottom and b[3] > top
        ]
        hook = [x for x, _ in strokes] if any(h >= size * 0.4 for _, h in strokes) else []
        closed = any(
            bottom - size * 0.3 <= yy <= bottom + size * 0.5
            and min(b, x1) - max(a, x0) >= (x1 - x0) * 0.5
            and a >= x0 - size * 2
            and b <= x1 + size * 2
            for yy, a, b in g.hrules
        )
        if not hook or min(hook) > x0 - size * 0.12 or closed:
            continue
        group = sorted(den, key=lambda i: chars[i].x0)
        if _mid_word([chars[i] for i in group], chars, size):
            continue
        drawn.append((min(hook) - 1, top - 2, x1 + 1, bottom + 2))
        head = chars[group[0]]
        wrap = _math_group([chars[i] for i in group]) or (
            len(group) > 1 and not all(chars[i].c.isdigit() for i in group)
        )
        sign = [Char("√", min(hook), head.y0, head.x0 - 0.04, head.y1, head.font, 0)]
        if wrap:
            sign.append(Char("(", head.x0 - 0.03, head.y0, head.x0 - 0.02, head.y1, head.font, 0))
        put[group[0]] = [*sign, Char(head.c, head.x0, head.y0, head.x1, head.y1, head.font, 0)]
        if wrap:
            tail = chars[group[-1]]
            after[group[-1]] = [
                Char(")", tail.x1 + 0.01, head.y0, tail.x1 + 0.02, head.y1, head.font, 0)
            ]
    if not put:
        return chars

    def sign(box) -> bool:
        return any(_inside(box, d) for d in drawn)

    g.hrules = [r for r in g.hrules if not sign((r[1], r[0], r[2], r[0]))]
    g.vrules = [r for r in g.vrules if not sign((r[0], r[1], r[0], r[2]))]
    g.ink = [b for b in g.ink if not sign(b)]
    out: list[Char] = []
    for i, c in enumerate(chars):
        if i in gone:
            continue
        out += put.get(i, [c])
        out += after.get(i, [])
    return out


_FRACTION = re.compile(
    r"⁣?(\((?:[^()]|\([^()]*\))*\)|[^\s()⁄⁤⁣]+)⁄(\((?:[^()]|\([^()]*\))*\)|[^\s()⁄⁤⁣]*[^\s()⁄⁤⁣.,;:])⁤?"
)
_INNER_FRACTION = re.compile("⁣([^\\s()⁄⁤⁣]+)⁄([^\\s()⁄⁤⁣]*[^\\s()⁄⁤⁣.,;:])⁤")
_OPERATOR_GAP = re.compile(r"(?<=[\w)\]²³])([=+−<>≤≥≠]) (?=\S)|(?<=\S) ([=+−<>≤≥≠])(?=[\w(\[√])")


def _bare(group: str) -> str:
    return group[1:-1] if group.startswith("(") and group.endswith(")") else group


def math_latex(text: str) -> str:
    """ "5⁄12" -> "\\frac{5}{12}", "√(x+1)" -> "\\sqrt{x+1}". A fraction in an exponent
    of another one is written first."""
    text = sqrt_args(text)

    def frac(m: re.Match) -> str:
        return "\\frac{" + _bare(m.group(1)) + "}{" + _bare(m.group(2)) + "}"

    for _ in range(3):
        inner = _INNER_FRACTION.sub(frac, text)
        if inner == text:
            break
        text = inner
    text = _FRACTION.sub(frac, text)
    return re.sub(r"\^\((\\frac\{[^{}]*\}\{[^{}]*\})\)", r"^{\1}", text)


_STATE = re.compile(r"\((s|l|ℓ|g|aq|v|c)\)$")


def segments_text(segments: list[tuple[str, str]]) -> str:
    parts = []
    for kind, text in segments:
        if kind == "n":
            parts.append(text)
            continue
        tail = " " if text[-1:].isspace() else ""
        core = text.strip()
        if kind == "sup" and core[-1:] in ("o", "º") and not core[-2:-1].isalpha():
            head = core[:-1]
            parts.append((to_superscript(head) or f"^({head})" if head else "") + "°" + tail)
            continue
        state = _STATE.search(text.strip()) if kind == "sub" else None
        if state:
            head = text.strip()[: state.start()]
            lowered = to_subscript(head) if head else ""
            if lowered is not None:
                parts.append(lowered + state.group(0) + tail)
                continue
        conv = to_superscript(text) if kind == "sup" else to_subscript(text)
        if conv is not None:
            parts.append(conv + tail)
        else:
            mark = "^" if kind == "sup" else "_"
            t = text.strip()
            parts.append((f"{mark}{t}" if len(t) == 1 else f"{mark}({t})") + tail)
    text = plain_math("".join(parts))
    return _OPERATOR_GAP.sub(lambda m: f" {m.group(1) or m.group(2)} ", text)


_INDEX = {chr(v): chr(k) for k, v in SUBSCRIPT.items()}
_INDEX_RUN = re.compile("[" + "".join(_INDEX) + "]+")


def segments_latex(segments: list[tuple[str, str]]) -> str:
    parts = []
    for kind, text in segments:
        body = math_latex(latex_escape(text.strip() if kind != "n" else text))
        if kind == "n":
            body = _INDEX_RUN.sub(
                lambda m: "_{" + "".join(_INDEX[c] for c in m.group()) + "}", body
            )
        tail = " " if text[-1:].isspace() else ""
        parts.append(body if kind == "n" else ("^{" if kind == "sup" else "_{") + body + "}" + tail)
    return tidy_latex(re.sub(r"\s+", " ", "".join(parts)).strip())


_BIG_OP = re.compile(r"\\(sum|prod)(?![_^a-zA-Z])")
_LATEX_NAME = re.compile(r"(?<![\\A-Za-z])(log|ln|sin|cos|tan|exp|lim)(?![A-Za-z])")


def tidy_latex(t: str) -> str:
    """The index set under a sum is a line of its own, read last: "∑ Pᵢ … ᵢ" -> "\\sum_{i} Pᵢ …".
    Function names upright: "log_{2}" -> "\\log_{2}"."""
    m = re.search(r"\s_\{([^{}]{1,8})\}$", t)
    if m and _BIG_OP.search(t[: m.start()]):
        t = _BIG_OP.sub(
            lambda k: f"\\{k.group(1)}_{{{m.group(1)}}}", t[: m.start()], count=1
        ).rstrip()
    return latex_repair(_LATEX_NAME.sub(r"\\\1", t))


_BOLD_NAME = re.compile(r"bold|black|heavy|semibold|demi|medi(ital)?$|^cmbx|^cmb\d")
_ITALIC_NAME = re.compile(r"italic|oblique|ital$|^cmti|^cmsl")


def _font_info(obj: int, cache: dict) -> FontInfo:
    """What a text object (given by its address; 0 = none) says about its glyphs. What comes
    from the font alone is read once per font: a page has thousands of text objects and a
    handful of fonts."""
    font = (_obj_font(obj) or 0) if obj else 0
    known = cache.get(font)
    if known is None:
        name, weight, flags = "", -1, 0
        if font:
            handle = ctypes.cast(font, pr.FPDF_FONT)
            size = pr.FPDFFont_GetBaseFontName(handle, None, 0)
            if size > 0:
                buf = ctypes.create_string_buffer(size)
                pr.FPDFFont_GetBaseFontName(handle, buf, size)
                name = buf.value.decode("utf-8", "replace")
            weight = pr.FPDFFont_GetWeight(handle)
            flags = pr.FPDFFont_GetFlags(handle)
        low = name.lower().split("+")[-1]
        known = cache[font] = (
            name,
            weight >= 600 or bool(_BOLD_NAME.search(low)),
            bool(flags & 64) or bool(_ITALIC_NAME.search(low)),
            is_math_font(low),
            bool(flags & 1)
            or any(k in low for k in ("mono", "courier", "consol", "menlo", "inconsolata")),
        )
    name, bold, italic, maths, mono = known
    rotated = white = skew = False
    pt = 0.0
    if obj:
        m = pr.FS_MATRIX()
        if _obj_matrix(obj, ctypes.addressof(m)):
            rotated = abs(m.b) > abs(m.a) * 0.2 or abs(m.c) > abs(m.d) * 0.2
            skew = rotated and abs(m.a) > abs(m.b) * 0.2
            size = ctypes.c_float()
            if _obj_font_size(obj, ctypes.addressof(size)):
                pt = size.value * math.sqrt(abs(m.a * m.d - m.b * m.c))
        mode = _obj_render_mode(obj)
        if mode in (pr.FPDF_TEXTRENDERMODE_FILL, pr.FPDF_TEXTRENDERMODE_FILL_CLIP):
            rgba = (ctypes.c_uint * 4)()
            at = ctypes.addressof(rgba)
            if _obj_fill_color(obj, at, at + 4, at + 8, at + 12):
                white = rgba[3] > 0 and min(rgba[0], rgba[1], rgba[2]) >= 250
    return FontInfo(
        name=name, bold=bold, italic=italic, math=maths, mono=mono,
        rotated=rotated, white=white, pt=pt, skew=skew,
    )  # fmt: skip


def _fast(fn, restype, *argtypes):
    """Re-declare a hot PDFium function with plain C types.

    pypdfium2's bindings take typed pointers; converting them costs more than the call
    itself when done once per glyph. Same symbol, same library — just cheaper marshalling.
    """
    addr = ctypes.cast(fn, ctypes.c_void_p).value
    return ctypes.CFUNCTYPE(restype, *argtypes)(addr)


_VP, _INT = ctypes.c_void_p, ctypes.c_int
_get_unicode = _fast(pr.FPDFText_GetUnicode, ctypes.c_uint, _VP, _INT)
_get_textobj = _fast(pr.FPDFText_GetTextObject, _VP, _VP, _INT)
_get_loose_box = _fast(pr.FPDFText_GetLooseCharBox, _INT, _VP, _INT, _VP)
_is_generated = _fast(pr.FPDFText_IsGenerated, _INT, _VP, _INT)
_get_font_size = _fast(pr.FPDFText_GetFontSize, ctypes.c_double, _VP, _INT)
_obj_font = _fast(pr.FPDFTextObj_GetFont, _VP, _VP)
_obj_matrix = _fast(pr.FPDFPageObj_GetMatrix, _INT, _VP, _VP)
_obj_font_size = _fast(pr.FPDFTextObj_GetFontSize, _INT, _VP, _VP)
_obj_render_mode = _fast(pr.FPDFTextObj_GetTextRenderMode, _INT, _VP)
_obj_fill_color = _fast(pr.FPDFPageObj_GetFillColor, _INT, _VP, _VP, _VP, _VP, _VP)
_HYPHEN_MARKS = (2, 0xFFFE)


def read_chars(page: pdfium.PdfPage, crop: tuple[float, float, float, float], tex: bool = False):
    """Every visible glyph with its loose box, font, and space/line-break hints.

    `tex`: the PDF was written by TeX, so raw codes of its math fonts can be decoded."""
    textpage = page.get_textpage()
    tp = ctypes.cast(textpage.raw, _VP).value
    left, _, _, top = crop
    n = pr.FPDFText_CountChars(textpage.raw)
    rect = pr.FS_RECTF()
    rect_ptr = ctypes.addressof(rect)
    fonts: list[FontInfo] = []
    font_index: dict[int, int] = {}
    font_cache: dict = {}
    chars: list[Char] = []
    rotated: list[Char] = []
    space, newline = 0, False
    map_errors = 0
    high = 0
    negate = False
    shape_cache: dict[tuple[int, int], str | None] = {}
    pieces: list[tuple] = []

    def font_of(i: int) -> int:
        key = _get_textobj(tp, i) or 0
        fi = font_index.get(key)
        if fi is None:
            fi = font_index[key] = len(fonts)
            info = _font_info(key, font_cache)
            info.tex = tex_encoding(info.name)
            fonts.append(info)
        return fi

    for i in range(n):
        u = _get_unicode(tp, i)
        if 0xD800 <= u <= 0xDBFF:
            high = u
            continue
        if 0xDC00 <= u <= 0xDFFF:
            if not high:
                continue
            u = 0x10000 + ((high - 0xD800) << 10) + (u - 0xDC00)
        high = 0
        fi = None
        mapped = None
        if tex and u < 0x80:
            fi = font_of(i)
            if fonts[fi].tex:
                mapped = tex_char(u, fonts[fi].tex)
        if mapped is None:
            if u in (10, 13):
                newline = True
                continue
            if u in (32, 9, 0):
                space = max(space, 1 if _is_generated(tp, i) else 2)
                continue
            if u < 32 and u not in _HYPHEN_MARKS:
                shape = _unmapped_shape(page, tp, i, u, shape_cache)
                if shape is None:
                    continue
                mapped = shape
            if u == 0xAC and _get_font_size(tp, i) < 2:
                space = max(space, 1)
                continue
        if mapped in ("|", "(~", ")~"):
            if _get_loose_box(tp, i, rect_ptr):
                pieces.append(
                    (mapped, rect.left - left, top - rect.top, rect.right - left, top - rect.bottom)
                )
            continue
        if mapped == NOT:
            negate = True
            continue
        elif mapped is not None and not mapped:
            continue
        if fi is None:
            fi = font_of(i)
        if mapped:
            c = mapped
        elif 0x21 <= u <= 0x7E:
            c = chr(u)
        else:
            c = "-" if u in _HYPHEN_MARKS else normalize_char(chr(u), fonts[fi].name)
        if c == "ρ" and "mt-extra" in fonts[fi].name.lower().replace(" ", "-"):
            c = VECTOR_ARROW
        if negate:
            c, negate = NEGATED.get(c, c), False
        if not c or c.isspace():
            space = max(space, 2) if c.isspace() else space
            continue
        if not _get_loose_box(tp, i, rect_ptr):
            continue
        if _PUA_START <= c[0] <= _PUA_END:
            map_errors += 1
        box_top, box_bottom = rect.top, rect.bottom
        if c == "√" and rect.top - rect.bottom > 0:
            tight = _tight_box(tp, i)
            if (
                tight
                and tight[1] - tight[0] > 0
                and rect.top - rect.bottom > 2 * (tight[1] - tight[0])
            ):
                pad = (tight[1] - tight[0]) * 0.1
                box_bottom, box_top = tight[0] - pad, tight[1] + pad
        ch = Char(
            c,
            rect.left - left,
            top - box_top,
            rect.right - left,
            top - box_bottom,
            fi,
            space,
            newline,
            script=u < 0x10000 and chr(u) in WORD_SCRIPT and c != chr(u),
        )
        if ch.y1 - ch.y0 <= 0.1:
            continue
        (rotated if fonts[fi].rotated else chars).append(ch)
        space, newline = 0, False
    textpage.close()
    if pieces:
        chars = _join_bracket_pieces(chars, pieces)
    return _without_paragraph_marks(chars), rotated, fonts, map_errors


def _tight_box(tp: int, i: int) -> tuple[float, float] | None:
    """(bottom, top) of the glyph's outline, PDF space."""
    left, r, b, t = (ctypes.c_double() for _ in range(4))
    if not pr.FPDFText_GetCharBox(
        ctypes.cast(tp, pr.FPDF_TEXTPAGE),
        i,
        ctypes.byref(left),
        ctypes.byref(r),
        ctypes.byref(b),
        ctypes.byref(t),
    ):
        return None
    return b.value, t.value


def _unmapped_shape(page, tp: int, i: int, u: int, cache: dict) -> str | None:
    """The sign a glyph without Unicode draws, by its rendered ink (see glyphshape). The same
    code means another sign in another font subset, so the cache is per font object."""
    obj = _get_textobj(tp, i)
    if not obj:
        return None
    font = pr.FPDFTextObj_GetFont(ctypes.cast(obj, pr.FPDF_PAGEOBJECT))
    key = (ctypes.cast(font, ctypes.c_void_p).value or 0, u)
    if key not in cache and 0x1B <= u <= 0x1F:
        try:
            cache[key] = _ligature(page.pdf, font, u)
        except Exception:  # noqa: BLE001 - a glyph we cannot render is one we cannot read
            cache[key] = None
        if cache[key] is None:
            del cache[key]
    if key not in cache:
        left, r, b, t = (ctypes.c_double() for _ in range(4))
        pr.FPDFText_GetCharBox(
            ctypes.cast(tp, pr.FPDF_TEXTPAGE),
            i,
            ctypes.byref(left),
            ctypes.byref(r),
            ctypes.byref(b),
            ctypes.byref(t),
        )
        try:
            cache[key] = render_shape(page, (left.value, b.value, r.value, t.value))
        except Exception:  # noqa: BLE001 - a glyph we cannot render is one we cannot read
            cache[key] = None
    return cache[key]


_LIGATURES = ("fi", "fl", "ff", "ffi", "ffl")


def _glyph_ink(pdf, font, codes: list[int]):
    """The ink of `codes` set alone in `font`, on a scratch page added and removed at once."""
    from PIL import ImageOps

    scratch = pdf.new_page(400, 120)
    try:
        obj = pr.FPDFPageObj_CreateTextObj(pdf.raw, font, ctypes.c_float(60.0))
        if not obj:
            return None
        arr = (ctypes.c_uint32 * len(codes))(*codes)
        pr.FPDFText_SetCharcodes(obj, arr, len(codes))
        pr.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 20, 30)
        pr.FPDFPage_InsertObject(scratch.raw, obj)
        scratch.gen_content()
        img = scratch.render(scale=1).to_pil().convert("L")
    finally:
        scratch.close()
        pdf.del_page(len(pdf) - 1)
    ink = ImageOps.invert(img).point(lambda v: 255 if v > 127 else 0)
    box = ink.getbbox()
    return ink.crop(box) if box else None


def _ligature(pdf, font, u: int) -> str | None:
    """A ligature glyph without Unicode (code 0x1B-0x1F in a font with a built-in encoding):
    the letters whose drawing in the same font matches its drawing best ("fl", "ffi"…)."""
    glyph = _glyph_ink(pdf, font, [u])
    if glyph is None:
        return None
    scores = []
    for name in _LIGATURES:
        letters = _glyph_ink(pdf, font, [ord(c) for c in name])
        if letters is None:
            continue
        a = list(glyph.getdata())
        b = list(letters.resize(glyph.size).getdata())
        both = sum(1 for x, y in zip(a, b, strict=True) if x and y)
        either = sum(1 for x, y in zip(a, b, strict=True) if x or y)
        scores.append((both / max(either, 1), name))
    scores.sort(reverse=True)
    if scores and scores[0][0] >= 0.75 and (len(scores) < 2 or scores[0][0] - scores[1][0] >= 0.08):
        return scores[0][1]
    return None


def _join_bracket_pieces(chars: list[Char], pieces: list[tuple]) -> list[Char]:
    """A tall bracket built of pieces: its top piece was kept as "(" or ")"; grow its box over
    the extensions and the lower piece stacked under it, so it spans what it encloses."""
    out = list(chars)
    for kind, x0, y0, x1, y1 in sorted(pieces, key=lambda p: p[2]):
        want = kind[0] if kind != "|" else None
        for k in range(len(out) - 1, -1, -1):
            c = out[k]
            if c.c not in "()" or (want and c.c != want):
                continue
            if x0 >= c.x0 - 0.6 and x1 <= c.x1 + 0.6 and y0 <= c.y1 + 1.0 and y1 > c.y1:
                out[k] = Char(
                    c.c,
                    min(c.x0, x0),
                    c.y0,
                    max(c.x1, x1),
                    y1,
                    c.font,
                    c.space,
                    c.newline,
                    c.script,
                )
                break
    return out


def _without_paragraph_marks(chars: list[Char]) -> list[Char]:
    """ "¬" set right after a word at the end of a line or paragraph ("respostas.¬¬") is the
    layout program's hidden paragraph mark, exported with the text and not printed. The
    negation of logic ("¬p") has its operand right after it, and stays."""
    out: list[Char] = []
    for i, c in enumerate(chars):
        if c.c == "¬" and out and out[-1].c.strip():
            nxt = chars[i + 1] if i + 1 < len(chars) else None
            gap = nxt is not None and nxt.x0 - c.x1 > max(c.size, out[-1].size) * 0.15
            if (
                nxt is None
                or nxt.c == "¬"
                or nxt.newline
                or nxt.space
                or gap
                or not nxt.c.strip()
                or nxt.x0 < c.x0
            ):
                continue
        out.append(c)
    return out


def _matrix(obj) -> tuple[float, ...]:
    m = pr.FS_MATRIX()
    if pr.FPDFPageObj_GetMatrix(obj, ctypes.byref(m)):
        return (m.a, m.b, m.c, m.d, m.e, m.f)
    return (1, 0, 0, 1, 0, 0)


def _mul(m, n):
    """m then n (row-vector convention, like PDF)."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (
        a * A + b * C,
        a * B + b * D,
        c * A + d * C,
        c * B + d * D,
        e * A + f * C + E,
        e * B + f * D + F,
    )


def _apply(m, x, y):
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


# a dense table has a few thousand rules; site plans go from 20 thousand to 2.5 million
MAX_RULES = 20_000


@dataclass
class Graphics:
    hrules: list[tuple[float, float, float]] = field(default_factory=list)
    vrules: list[tuple[float, float, float]] = field(default_factory=list)
    ink: list[tuple[float, float, float, float]] = field(default_factory=list)
    images: list[tuple[float, float, float, float]] = field(default_factory=list)
    fills: list[tuple[float, float, float, float]] = field(default_factory=list)


def _has_diagonal(obj, form_m) -> bool:
    """Does the path draw a line that is neither horizontal nor vertical?"""
    m = _mul(_matrix(obj), form_m)
    fx, fy = ctypes.c_float(), ctypes.c_float()
    prev = None
    for s in range(pr.FPDFPath_CountSegments(obj)):
        seg = pr.FPDFPath_GetPathSegment(obj, s)
        pr.FPDFPathSegment_GetPoint(seg, ctypes.byref(fx), ctypes.byref(fy))
        pt = _apply(m, fx.value, fy.value)
        kind = pr.FPDFPathSegment_GetType(seg)
        if kind == pr.FPDF_SEGMENT_LINETO and prev is not None:
            if abs(pt[0] - prev[0]) > 0.5 and abs(pt[1] - prev[1]) > 0.5:
                return True
        elif kind == pr.FPDF_SEGMENT_BEZIERTO:
            return True
        prev = pt
    return False


def _subpath_extents(obj, m, left: float, top: float) -> list[tuple[float, float]]:
    """x-extent of each piece (subpath) of a flat path, merged where they touch: apart, they
    are separate bars."""
    fx, fy = ctypes.c_float(), ctypes.c_float()
    runs: list[list[float]] = []
    for s in range(pr.FPDFPath_CountSegments(obj)):
        seg = pr.FPDFPath_GetPathSegment(obj, s)
        pr.FPDFPathSegment_GetPoint(seg, ctypes.byref(fx), ctypes.byref(fy))
        px = _apply(m, fx.value, fy.value)[0] - left
        if pr.FPDFPathSegment_GetType(seg) == pr.FPDF_SEGMENT_MOVETO or not runs:
            runs.append([px, px])
        else:
            runs[-1][0], runs[-1][1] = min(runs[-1][0], px), max(runs[-1][1], px)
    runs.sort()
    out: list[list[float]] = []
    for a, b in runs:
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out if b - a > 0.5]


def read_graphics(page: pdfium.PdfPage, crop, width: float, height: float) -> Graphics:
    g = Graphics()
    left, _, _, top = crop
    page_area = width * height
    identity = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    L, B, R, T = (ctypes.c_float() for _ in range(4))
    fx, fy = ctypes.c_float(), ctypes.c_float()
    fx_ref, fy_ref = ctypes.byref(fx), ctypes.byref(fy)

    def to_page(m, x0, y0, x1, y1):
        pts = [_apply(m, x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
        xs = [p[0] - left for p in pts]
        ys = [top - p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)

    def clip_box(obj, form_m):
        """The box of the object's clipping path (page coordinates), or None."""
        cp = pr.FPDFPageObj_GetClipPath(obj)
        if not cp:
            return None
        box = None
        for i in range(pr.FPDFClipPath_CountPaths(cp)):
            xs, ys = [], []
            for j in range(pr.FPDFClipPath_CountPathSegments(cp, i)):
                seg = pr.FPDFClipPath_GetPathSegment(cp, i, j)
                if seg and pr.FPDFPathSegment_GetPoint(seg, fx_ref, fy_ref):
                    xs.append(fx.value)
                    ys.append(fy.value)
            if len(xs) < 3:
                continue
            b = to_page(form_m, min(xs), min(ys), max(xs), max(ys))
            box = (
                b
                if box is None
                else (max(box[0], b[0]), max(box[1], b[1]), min(box[2], b[2]), min(box[3], b[3]))
            )
        return box

    def add_box_rules(x0, y0, x1, y1):
        w, h = x1 - x0, y1 - y0
        if (w <= RULE_MAX and h > 3) or (w <= 4.5 and h > w * 6):
            g.vrules.append(((x0 + x1) / 2, y0, y1))
        elif (h <= RULE_MAX and w > 3) or (h <= 4.5 and w > h * 6):
            g.hrules.append(((y0 + y1) / 2, x0, x1))
        elif w * h < page_area * 0.6:
            g.hrules += [(y0, x0, x1), (y1, x0, x1)]
            g.vrules += [(x0, y0, y1), (x1, y0, y1)]

    def path(obj, form_m):
        if not pr.FPDFPageObj_GetBounds(obj, *(ctypes.byref(v) for v in (L, B, R, T))):
            return
        box = to_page(form_m, L.value, B.value, R.value, T.value)
        clip = clip_box(obj, form_m)
        if clip:
            box = (
                max(box[0], clip[0]),
                max(box[1], clip[1]),
                min(box[2], clip[2]),
                min(box[3], clip[3]),
            )
            if box[2] < box[0] or box[3] < box[1]:
                return
        x0, y0, x1, y1 = box
        if x1 < -5 or y1 < -5 or x0 > width + 5 or y0 > height + 5:
            return
        fill, stroke = ctypes.c_int(), ctypes.c_int()
        pr.FPDFPath_GetDrawMode(obj, ctypes.byref(fill), ctypes.byref(stroke))
        if not fill.value and not stroke.value:
            return
        if fill.value and not stroke.value:
            r, gg, b, a = (ctypes.c_uint() for _ in range(4))
            pr.FPDFPageObj_GetFillColor(obj, *(ctypes.byref(v) for v in (r, gg, b, a)))
            if a.value == 0 or min(r.value, gg.value, b.value) >= 250:
                return
        if fill.value:
            g.fills.append(box)
        nseg = pr.FPDFPath_CountSegments(obj)
        w, h = x1 - x0, y1 - y0
        if h <= RULE_MAX and w > 3 and 4 <= nseg <= 80:
            pieces = _subpath_extents(obj, _mul(_matrix(obj), form_m), left, top)
            if len(pieces) >= 2:
                for a, b in pieces:
                    add_box_rules(a, y0, b, y1)
                return
        if w > RULE_MAX and h > RULE_MAX and nseg <= 6 and _has_diagonal(obj, form_m):
            g.ink.append(box)
            return
        if w <= RULE_MAX or h <= RULE_MAX or nseg <= 6:
            add_box_rules(x0, y0, x1, y1)
            return
        if w < 30 or h < 12 or nseg > 800:
            if w * h < page_area * 0.9:
                g.ink.append(box)
            return
        m = _mul(_matrix(obj), form_m)
        straight = curves = 0
        pts: list[tuple[float, float, int]] = []
        for s in range(nseg):
            seg = pr.FPDFPath_GetPathSegment(obj, s)
            kind = pr.FPDFPathSegment_GetType(seg)
            if kind == pr.FPDF_SEGMENT_BEZIERTO:
                curves += 1
                if curves > 4:
                    break
            pr.FPDFPathSegment_GetPoint(seg, fx_ref, fy_ref)
            px, py = _apply(m, fx.value, fy.value)
            pts.append((px - left, top - py, kind))
        segs = []
        for (ax, ay, _), (bx, by, kind) in zip(pts, pts[1:], strict=False):
            if kind != pr.FPDF_SEGMENT_LINETO:
                continue
            if abs(ay - by) <= 0.5 and abs(ax - bx) > 3:
                segs.append(("h", (ay + by) / 2, min(ax, bx), max(ax, bx)))
                straight += 1
            elif abs(ax - bx) <= 0.5 and abs(ay - by) > 3:
                segs.append(("v", (ax + bx) / 2, min(ay, by), max(ay, by)))
                straight += 1
        if curves == 0 and straight >= len(pts) * 0.6:
            for kind, pos, a, b in segs:
                (g.hrules if kind == "h" else g.vrules).append((pos, a, b))
        elif w * h < page_area * 0.9:
            g.ink.append(box)

    def walk(parent, form_m, is_form):
        count = pr.FPDFFormObj_CountObjects(parent) if is_form else pr.FPDFPage_CountObjects(parent)
        for i in range(count):
            obj = (
                pr.FPDFFormObj_GetObject(parent, i) if is_form else pr.FPDFPage_GetObject(parent, i)
            )
            kind = pr.FPDFPageObj_GetType(obj)
            if kind == pr.FPDF_PAGEOBJ_PATH:
                path(obj, form_m)
            elif kind == pr.FPDF_PAGEOBJ_IMAGE:
                if pr.FPDFPageObj_GetBounds(obj, *(ctypes.byref(v) for v in (L, B, R, T))):
                    box = to_page(form_m, L.value, B.value, R.value, T.value)
                    clip = clip_box(obj, form_m)
                    if clip:
                        box = (
                            max(box[0], clip[0]),
                            max(box[1], clip[1]),
                            min(box[2], clip[2]),
                            min(box[3], clip[3]),
                        )
                    if box[2] - box[0] >= 8 and box[3] - box[1] >= 8:
                        g.images.append(box)
            elif kind == pr.FPDF_PAGEOBJ_SHADING:
                if pr.FPDFPageObj_GetBounds(obj, *(ctypes.byref(v) for v in (L, B, R, T))):
                    box = to_page(form_m, L.value, B.value, R.value, T.value)
                    if (box[2] - box[0]) * (box[3] - box[1]) < page_area * 0.9:
                        g.ink.append(box)
            elif kind == pr.FPDF_PAGEOBJ_FORM:
                walk(obj, _mul(_matrix(obj), form_m), True)

    walk(page.raw, identity, False)
    return g


_ACCENTED_CAPITAL = frozenset("ÀÁÂÃÄÇÈÉÊËÌÍÎÏÑÒÓÔÕÖÙÚÛÜ")


def _accented_capitals(chars: list[Char]) -> None:
    """ "REDAÇÃO" in a heading of the ENEM 2025: the "Ã" comes with a box smaller than its
    neighbours', inside theirs, and was read as a superscript ("REDAÇ^ÃO"). An accented
    capital between two capitals set on one line box takes their box (and its capital
    form: the browser engine reads that glyph as "ã")."""
    for k in range(1, len(chars) - 1):
        a, c, b = chars[k - 1], chars[k], chars[k + 1]
        if c.c.upper() not in _ACCENTED_CAPITAL or not (a.c.isupper() and b.c.isupper()):
            continue
        if c.space or b.space or c.newline or b.newline:
            continue
        if abs(a.y0 - b.y0) > 0.5 or abs(a.y1 - b.y1) > 0.5:
            continue
        c.c = c.c.upper()
        if c.size < a.size * 0.85 and a.y0 - 0.5 <= c.y0 and c.y1 <= a.y1 + 0.5:
            c.y0, c.y1 = a.y0, a.y1
            c.size, c.cy = c.y1 - c.y0, (c.y0 + c.y1) / 2


def _vector_arrows(chars: list[Char]) -> list[Char]:
    """The arrow of a vector is a glyph of its own set over its letter, on the line above:
    it goes onto the letter ("F⃗", written \\overrightarrow{F}), or out, when no letter is
    under it."""
    arrows = [c for c in chars if c.c == VECTOR_ARROW]
    if not arrows:
        return chars
    for a in arrows:
        under = [
            c
            for c in chars
            if c.c.isalpha()
            and min(c.x1, a.x1 + 1) - max(c.x0, a.x0 - 1) > 0
            and c.cy > a.cy
            and -c.size * 0.6 <= c.y0 - a.y1 <= c.size * 0.8
        ]
        if under:
            base = min(under, key=lambda c: c.y0 - a.y1)
            base.c += VECTOR_ARROW
    return [c for c in chars if c.c != VECTOR_ARROW]


def _drop_caps(chars: list[Char]) -> list[Char]:
    """A drop cap (a big "T" spanning the first lines of a paragraph) would fuse the lines
    beside it into one. Put it on its first line, right before the word it starts."""
    if len(chars) < 20:
        return chars
    typical = _median(c.size for c in chars)
    out = chars
    for i, c in enumerate(chars[:-1]):
        if c.size < typical * 2.2 or not c.c.isalpha():
            continue
        n = chars[i + 1]
        if (
            n.size > typical * 1.5
            or not c.y0 <= n.cy <= c.y1
            or not -1 <= n.x0 - c.x1 <= typical * 1.5
        ):
            continue
        beside = any(
            o.size <= typical * 1.5
            and n.y1 < o.cy < c.y1
            and c.x1 - 1 <= o.x0 <= c.x1 + typical * 1.5
            for o in chars[i + 2 : i + 600]
        )
        if beside:
            out = list(out) if out is chars else out
            w = n.size * 0.7
            out[i] = Char(c.c, n.x0 - w - 0.1, n.y0, n.x0 - 0.1, n.y1, c.font, c.space, c.newline)
    return out


def _small_cap_pair(a: Char, b: Char) -> bool:
    """`a` and `b` are neighbours in a word set in faked small caps: one is a capital, the
    other a smaller lowercase letter standing on the same baseline with its top well under
    the capital's. PDFium's boxes for such glyphs are squeezed, so the gap between them
    says nothing about a word break."""
    if b.space == 2 or not (a.c.isalpha() and b.c.isalpha()):
        return False
    big, small = (a, b) if a.size >= b.size else (b, a)
    return (
        small.c.islower()
        and small.size < big.size * 0.86
        and small.y0 - big.y0 > big.size * 0.2
        and big.y1 - small.y1 < big.size * 0.3
        and b.x0 - a.x1 < big.size * 1.5
    )


def build_spans(
    chars: list[Char], fonts: list[FontInfo], gutters_out: list | None = None
) -> list[Span]:
    """Group chars into visual lines (stream order + geometry), then split at wide gaps."""
    chars = _drop_caps(chars)
    raw_lines: list[list[Char]] = []
    cur: list[Char] = []
    for ch in chars:
        if cur:
            last = cur[-1]
            overlap = min(last.y1, ch.y1) - max(last.y0, ch.y0)
            small = min(last.size, ch.size)
            same_line = overlap >= small * 0.35 and ch.x0 >= last.x0 - small * 0.5
            if not same_line or (ch.newline and not overlap >= small * 0.8):
                raw_lines.append(cur)
                cur = []
        cur.append(ch)
    if cur:
        raw_lines.append(cur)

    raw_lines = _merge_fragments(raw_lines)
    runs = []
    for line in raw_lines:
        size = max(_median(c.size for c in line), 4)
        start = 0
        for i in range(1, len(line) + 1):
            if i < len(line) and line[i].x0 - line[i - 1].x1 <= size * 0.5:
                continue
            run = line[start:i]
            runs.append(
                (run[0].x0, min(c.y0 for c in run), max(c.x1 for c in run), max(c.y1 for c in run))
            )
            start = i
    gaps = page_gutters(runs)
    if gutters_out is not None:
        gutters_out.extend(gaps)
    narrowest = min((g1 - g0 for g0, g1 in gaps), default=math.inf) - 5.0
    spans: list[Span] = []
    for line in raw_lines:
        line = _compose_accents(line)
        size = max(_median(c.size for c in line), 4)
        pairs = list(zip(line, line[1:], strict=False))
        word_gaps = [b.x0 - a.x1 for a, b in pairs if b.space or b.x0 - a.x1 > size * WORD_GAP_EM]
        typical = _median(word_gaps) if len(word_gaps) >= 3 else 0.0
        spaced = sum(c.space == 2 for c in line) >= 3
        piece = [line[0]]
        for prev, ch in pairs:
            gap = ch.x0 - prev.x1
            wide = gap > size * SPAN_GAP_EM and (
                gap > typical * 2.2 or gap > size * JUSTIFIED_GAP_EM
            )
            if ch.space == 2 and gap < size * JUSTIFIED_GAP_EM:
                wide = False
            if _small_cap_pair(prev, ch):
                wide = False
            if spaced and ch.space != 2 and gap > size * SPAN_GAP_EM:
                wide = True
            if gap >= narrowest and any(
                prev.x1 <= g0 + 2.5 and ch.x0 >= g1 - 2.5 for g0, g1 in gaps
            ):
                wide = True
            if wide:
                spans.append(Span(piece, fonts))
                piece = []
            piece.append(ch)
        spans.append(Span(piece, fonts))
    return _join_markers(spans, gaps)


def _compose_accents(line: list[Char]) -> list[Char]:
    """Merge accents drawn as separate glyphs into their letter ('a' + '˜' -> 'ã').

    The letter is the neighbour the accent overlaps horizontally; without overlap, accents
    drawn above attach to the previous letter and cedillas/ogoneks to the next one.
    """
    if not any(c.c in SPACING_ACCENTS for c in line):
        return line
    out = list(line)
    i = 0
    while i < len(out):
        acc = out[i]
        if acc.c not in SPACING_ACCENTS:
            i += 1
            continue
        best, best_score = None, 0.0
        for j in (i - 1, i + 1):
            if not 0 <= j < len(out) or compose_accent(out[j].c, acc.c) is None:
                continue
            base = out[j]
            overlap = min(base.x1, acc.x1 + 0.5) - max(base.x0, acc.x0 - 0.5)
            near = max(base.x0 - acc.x1, acc.x0 - base.x1) < max(acc.size, 4) * 0.3
            prefer = (j > i) == (SPACING_ACCENTS[acc.c] in BELOW_ACCENTS)
            score = overlap if overlap > 0 else (0.5 if near and prefer else 0.0)
            if score > best_score:
                best, best_score = j, score
        if best is None:
            i += 1
            continue
        base = out[best]
        base.c = compose_accent(base.c, acc.c)
        base.space = max(base.space, acc.space) if best > i else base.space
        del out[i]
        k = out.index(base) + 1
        if k < len(out) and out[k].x0 - base.x1 < max(out[k].size, 4) * 0.15:
            out[k].space = 0
    return out


def _order_line(fragments: list[list[Char]]) -> list[Char]:
    """Glyphs of one visual line, left to right. A limit set under or over an operator
    ("max" with its subscript below) overlaps it sideways: it goes right after the glyphs
    it is stacked on, as one piece, instead of being shuffled into them."""
    if len(fragments) == 1:
        return sorted(fragments[0], key=lambda c: c.x0)
    sizes = [_median(c.size for c in f) for f in fragments]
    main = max(sizes)
    base = [c for f, s in zip(fragments, sizes, strict=True) if s > main * 0.85 for c in f]
    keyed: list[tuple[tuple[float, int, float], Char]] = []
    for f, s in zip(fragments, sizes, strict=True):
        anchor = None
        if s <= main * 0.85 and base:
            x0, x1 = min(c.x0 for c in f), max(c.x1 for c in f)
            y0, y1 = min(c.y0 for c in f), max(c.y1 for c in f)
            stacked = [
                c
                for c in base
                if x0 <= c.cx <= x1 and min(c.y1, y1) - max(c.y0, y0) < (y1 - y0) * 0.3
            ]
            if stacked:
                anchor = max(c.x1 for c in stacked) - 0.01
        keyed += [((c.x0, 0, 0.0) if anchor is None else (anchor, 1, c.x0), c) for c in f]
    keyed.sort(key=lambda t: t[0])
    return [c for _, c in keyed]


def _merge_fragments(lines: list[list[Char]]) -> list[list[Char]]:
    """Fragments of one visual line drawn at different moments of the stream."""
    if len(lines) < 2:
        return [_order_line([ln]) for ln in lines]
    boxes = [
        [min(c.x0 for c in ln), min(c.y0 for c in ln), max(c.x1 for c in ln), max(c.y1 for c in ln)]
        for ln in lines
    ]
    sizes = [_median(c.size for c in ln) for ln in lines]
    mids = [_median(c.cy for c in ln if c.size >= max(k.size for k in ln) * 0.85) for ln in lines]
    counts = [len(ln) for ln in lines]
    main_len = list(counts)

    def by_place(i: int) -> tuple[float, float]:
        return boxes[i][1], boxes[i][0]

    everything = range(len(lines))
    order = sorted((i for i in everything if counts[i] > 6), key=by_place)
    typical = _median(sizes[i] for i in order) if order else _median(sizes)
    plain = {i for i in everything if counts[i] <= 6 and sizes[i] >= typical * 0.95}
    order += sorted(plain, key=by_place)
    order += sorted((i for i in everything if counts[i] <= 6 and i not in plain), key=by_place)
    merged: list[int] = []
    out: dict[int, list[list[Char]]] = {}
    for i in order:
        bi = boxes[i]
        short = len(lines[i]) <= 6
        target, best = None, -math.inf
        for j in merged if short else merged[-6:]:
            bj = boxes[j]
            hi, hj = bi[3] - bi[1], bj[3] - bj[1]
            h = min(hi, hj)
            overlap = min(bi[3], bj[3]) - max(bi[1], bj[1])
            if overlap <= 0:
                continue
            touching = bi[0] <= bj[2] + h * SPAN_GAP_EM and bj[0] <= bi[2] + h * SPAN_GAP_EM
            level = abs(mids[i] - mids[j]) <= min(sizes[i], sizes[j]) * 0.35
            if overlap >= h * 0.7 and touching and level:
                if not short:
                    target = j
                    break
                if overlap / h + 1 > best:
                    target, best = j, overlap / h + 1
                continue
            small = i if hi <= hj else j
            big = j if small == i else i
            script = sizes[small] <= sizes[big] * 0.85 or counts[small] <= 6
            lone = counts[small] <= 6 and overlap >= h * 0.35
            if i in plain or not (
                (h <= max(hi, hj) * 0.8 or lone) and overlap >= h * 0.2 and script
            ):
                continue
            if not short:
                if bi[0] <= bj[2] + h * 0.4 and bj[0] <= bi[2] + h * 0.4:
                    target = j
                    break
                continue
            glyphs = [c for frag in out[j] for c in frag]
            near = any(max(c.x0 - bi[2], bi[0] - c.x1, 0) <= h * 0.5 for c in glyphs)
            reach = max(0.8, (bi[2] - bi[0]) * 0.12)
            clash = any(min(c.x1, bi[2]) - max(c.x0, bi[0]) > reach for c in glyphs)
            score = overlap / h - (1 if clash else 0)
            if near and score > best:
                target, best = j, score
        if target is None:
            merged.append(i)
            out[i] = [lines[i]]
        else:
            out[target].append(lines[i])
            counts[target] += len(lines[i])
            bigger = sizes[i] > sizes[target] * 1.05
            longer = sizes[i] >= sizes[target] * 0.98 and len(lines[i]) > main_len[target]
            if bigger or longer:
                sizes[target], mids[target], main_len[target] = sizes[i], mids[i], len(lines[i])
            bj = boxes[target]
            boxes[target] = [
                min(bj[0], bi[0]),
                min(bj[1], bi[1]),
                max(bj[2], bi[2]),
                max(bj[3], bi[3]),
            ]
    merged.sort(key=by_place)
    k = 0
    while k < len(merged):
        a = merged[k]
        for b in merged[k + 1 :]:
            size = min(sizes[a], sizes[b])
            ba, bb = boxes[a], boxes[b]
            if (
                abs(mids[a] - mids[b]) <= size * 0.2
                and abs(sizes[a] - sizes[b]) <= size * 0.15
                and max(bb[0] - ba[2], ba[0] - bb[2]) <= size * 0.9
            ):
                out[a] += out.pop(b)
                boxes[a] = [
                    min(ba[0], bb[0]),
                    min(ba[1], bb[1]),
                    max(ba[2], bb[2]),
                    max(ba[3], bb[3]),
                ]
                merged.remove(b)
                break
        else:
            k += 1
    return [_order_line(out[i]) for i in merged]


def _is_marker(text: str) -> bool:
    t = text.strip()
    return (len(t) == 1 and t in BULLETS) or bool(_ENUM.fullmatch(t))


def _join_markers(spans: list[Span], gaps=()) -> list[Span]:
    """'•' or '1.' followed by the item text (hanging indent) is one span, not two columns.
    (An equation number at the end of a column is not the marker of the next column's line.)"""
    out: list[Span] = []
    left = min((s.x0 for s in spans), default=0.0)
    i = 0
    while i < len(spans):
        s = spans[i]
        if i + 1 < len(spans) and _is_marker(s.text):
            nxt = spans[i + 1]
            same_row = min(s.y1, nxt.y1) - max(s.y0, nxt.y0) > min(s.height, nxt.height) * 0.4
            over_gutter = any(
                s.x1 <= g0 + 2.5 and nxt.x0 >= g1 - 2.5 and g0 - left >= 100 for g0, g1 in gaps
            )
            tick = (
                re.fullmatch(r"[\d.,−-]+", nxt.text.strip())
                and abs(nxt.size - s.size) > s.size * 0.1
            )
            if (
                same_row
                and not over_gutter
                and not tick
                and 0 <= nxt.x0 - s.x1 < max(s.size, 6) * 4
            ):
                nxt.chars[0].space = 2
                out.append(Span(s.chars + nxt.chars, s.fonts))
                i += 2
                continue
        out.append(s)
        i += 1
    return out


@dataclass
class Atom:
    kind: str
    x0: float
    y0: float
    x1: float
    y1: float
    span: Span | None = None
    block: Block | None = None

    @property
    def core(self) -> tuple[float, float]:
        if self.kind != "span":
            return self.y0, self.y1
        pad = (self.y1 - self.y0) * 0.22
        return self.y0 + pad, self.y1 - pad


def _bands(items: list[Atom]) -> list[list[Atom]]:
    items = sorted(items, key=lambda a: a.core[0])
    bands: list[list[Atom]] = []
    bottom = -math.inf
    for a in items:
        top, bot = a.core
        if bands and top < bottom:
            bands[-1].append(a)
            bottom = max(bottom, bot)
        else:
            bands.append([a])
            bottom = bot
    return bands


def _gutters(items: list[Atom], min_gap: float) -> list[tuple[float, float]]:
    spans = sorted((a.x0, a.x1) for a in items)
    gaps = []
    end = spans[0][1]
    for x0, x1 in spans[1:]:
        if x0 - end >= min_gap:
            gaps.append((end, x0))
        end = max(end, x1)
    return gaps


def _text_like(side: list[Atom]) -> bool:
    if any(a.kind != "span" for a in side):
        return True
    lengths = [len(a.span.text) for a in side if a.span]
    return bool(lengths) and _median(lengths) >= TEXT_LIKE_CHARS


def _split_columns(
    items: list[Atom], min_gap: float, page_gaps=(), prose_gaps=()
) -> list[list[Atom]] | None:
    if len(items) < 2:
        return None
    cols: list[list[Atom]] = []
    rest = items
    gutters = _gutters(items, min_gap)
    rows = [_table_row(b) and b for b in _bands(items)] if gutters else []
    for g0, g1 in gutters:
        left = [a for a in rest if a.x1 <= g0 + 0.01]
        right = [a for a in rest if a.x0 >= g1 - 0.01]
        across = [
            bool(row)
            and any(a.x1 <= g0 + 0.01 for a in row)
            and any(a.x0 >= g1 - 0.01 for a in row)
            for row in rows
        ]
        run = longest = 0
        for hit in across:
            run = run + 1 if hit else 0
            longest = max(longest, run)
        cuts_table = longest >= 3 or (bool(across) and all(across))
        known = (
            (_text_like(left) or _text_like(right))
            and not any(across)
            and any(min(b, g1) - max(a, g0) >= (b - a) * 0.5 for a, b in page_gaps)
        )
        prose = _text_like(left) and _text_like(right)
        flush = bool(right) and any(
            min(b, g1) - max(a, g0) >= (b - a) * 0.5 and abs(min(x.x0 for x in right) - b) <= 3
            for a, b in prose_gaps
        )
        if left and right and not cuts_table and (known or prose or flush):
            cols.append(left)
            rest = right
    if not cols:
        return None
    cols.append(rest)
    return cols


def _prose_gutters(spans: list[Span], gaps) -> list[tuple[float, float]]:
    """The gutters of the page that run between columns of prose: lines of text on both
    sides. (A gap between the columns of a table has no prose beside it.)"""
    out = []
    for a, b in gaps:
        left = sum(len(s.text) >= PROSE_LINE_CHARS for s in spans if s.x1 <= a + 3)
        right = sum(len(s.text) >= PROSE_LINE_CHARS for s in spans if s.x0 >= b - 3)
        if min(left, right) >= 5:
            out.append((a, b))
    return out


def _straddles_prose_gutter(band: list[Atom], prose_gaps) -> bool:
    """A row of the two prose columns, not of a table: nothing over the gutter, and the right
    side starts where that column does (options set in pieces, "A 4,18." | "A ¼ do total")."""
    for a, b in prose_gaps:
        right = [x.x0 for x in band if x.x0 >= b - 3]
        if (
            right
            and abs(min(right) - b) <= 3
            and any(x.x1 <= a + 3 for x in band)
            and not any(x.x0 < a and x.x1 > b for x in band)
        ):
            return True
    return False


def _in_prose_column(band: list[Atom], prose_gaps) -> bool:
    """A row inside one of the prose columns (the labels of a small figure, "Terra  P  Lua"):
    not a table set under the columns."""
    return any(
        all(x.x1 <= a + 3 for x in band) or all(x.x0 >= b - 3 for x in band) for a, b in prose_gaps
    )


def _table_row(band: list[Atom]) -> bool:
    """Several short cells side by side (a table row), rather than lines of prose columns."""
    spans = [a.span for a in band if a.kind == "span" and a.span]
    return (
        len(spans) >= 3
        and len(spans) == len(band)
        and all(len(s.text) < TEXT_LIKE_CHARS for s in spans)
    )


def reading_order(
    items: list[Atom], min_gap: float, page_gaps=(), prose_gaps=()
) -> list[list[Atom]]:
    """Column-aware recursive XY-cut. Returns bands (atoms on one visual row) in order."""
    if not items:
        return []
    if len(items) == 1:
        return [items]
    cols = _split_columns(items, min_gap, page_gaps, prose_gaps)
    if cols:
        return [band for col in cols for band in reading_order(col, min_gap, page_gaps, prose_gaps)]
    bands = _bands(items)
    if len(bands) == 1:
        return [sorted(items, key=lambda a: a.x0)]
    groups: list[list[Atom]] = [bands[0]]
    for k, band in enumerate(bands[1:], start=1):
        union = groups[-1] + band
        ahead = [a for b in bands[k + 1 : k + 3] for a in b]
        if (
            _table_row(band)
            and not _table_row(groups[-1][-1:])
            and not _straddles_prose_gutter(band, prose_gaps)
            and not _in_prose_column(band, prose_gaps)
        ) or _heading_over_wide(band, groups[-1], bands[k + 1] if k + 1 < len(bands) else []):
            groups.append(band)
        elif _split_columns(union, min_gap, page_gaps, prose_gaps) or (
            ahead and _split_columns(union + ahead, min_gap, page_gaps, prose_gaps)
        ):
            groups[-1] = union
        else:
            groups.append(band)
    out: list[list[Atom]] = []
    for group in groups:
        if len(group) == len(items):
            out += [sorted(b, key=lambda a: a.x0) for b in _bands(group)]
        else:
            out += reading_order(group, min_gap, page_gaps, prose_gaps)
    return out


def _heading_over_wide(band: list[Atom], above: list[Atom], below: list[Atom]) -> bool:
    """A bold title alone under one column, with a line as wide as the page right after it:
    it opens what follows ("QUESTÃO 34" under options a) b), beside c) d)), so it is read
    after both columns, not between them."""
    if len(band) != 1 or band[0].span is None or not band[0].span.bold or not below or not above:
        return False
    a = band[0]
    width = max(x.x1 for x in above) - min(x.x0 for x in above)
    wide = any(x.x1 - x.x0 >= width * 0.8 for x in below)
    return (
        wide
        and a.x1 - a.x0 < width * 0.4
        and a.y0 - max(x.y1 for x in above) >= (a.y1 - a.y0) * 0.8
    )


def _cluster(values: list[float], tol: float) -> list[float]:
    out: list[list[float]] = []
    for v in sorted(values):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(c) / len(c) for c in out]


def _axis_plots(g: Graphics) -> list[list[float]]:
    """A plot drawn on two axes and nothing around it: a long vertical axis with three or
    more tick marks on it, a horizontal axis at its foot, and marks between them (bars,
    boxes, points). The left border of a table has its rows running off it, not ticks."""
    H = _merge_rules(g.hrules)
    V = _merge_rules(g.vrules)
    if len(V) > 300 or len(H) > 300:
        return []
    out = []
    for vx, vy0, vy1 in V:
        if vy1 - vy0 < 50:
            continue
        ticks = [
            h
            for h in H
            if h[2] - h[1] <= 14 and h[1] - 1 <= vx <= h[2] + 1 and vy0 - 2 <= h[0] <= vy1 + 2
        ]
        if len({round(h[0]) for h in ticks}) < 3:
            continue
        feet = [
            h
            for h in H
            if h[2] - h[1] >= 50 and 0 <= h[0] - vy1 <= 25 and vx - 15 <= h[1] <= vx + 10
        ]
        if not feet:
            continue
        hy, hx1 = feet[0][0], feet[0][2]
        box = (vx, vy0, hx1, hy)
        closed = any(abs(x - hx1) <= 3 and y1 - y0 >= (vy1 - vy0) * 0.8 for x, y0, y1 in V)
        marks = sum(1 for b in [*g.fills, *g.ink] if _inside(b, box, 1)) + sum(
            1
            for h in H
            if h[2] - h[1] > 14 and vx + 3 < h[1] and h[2] <= hx1 + 1 and vy0 <= h[0] < hy - 3
        )
        if not closed and marks >= 3:
            out.append([vx - 30, vy0, hx1, hy])
    return out


def _apart(boxes: list) -> list:
    """Boxes that do not cover one another: shapes stacked on the same spot (the strokes of
    one ornament) are one shape."""
    kept: list = []
    for b in boxes:
        if not any(
            (min(b[2], k[2]) - max(b[0], k[0])) * (min(b[3], k[3]) - max(b[1], k[1]))
            > min(_area(b), _area(k)) * 0.3
            and min(b[2], k[2]) > max(b[0], k[0])
            for k in kept
        ):
            kept.append(b)
    return kept


def _node_diagrams(g: Graphics, page_area: float) -> list[list[float]]:
    """Small circles and squares joined by lines: a pedigree chart, a family tree, a graph of
    nodes. Each piece is tiny and nothing else marks it as a figure, so the whole is found by
    linking nodes (closed shapes of the same size, 8-30 pt) through the lines that touch them.
    A grid of table cells has no square of its own: its merged rules run along whole rows."""
    H = _merge_rules(g.hrules)
    V = _merge_rules(g.vrules)
    if len(V) > 400 or len(H) > 400:
        return []
    nodes: list[tuple[float, float, float, float]] = []
    for b in g.ink:
        w, h = b[2] - b[0], b[3] - b[1]
        if 8 <= w <= 30 and 8 <= h <= 30 and abs(w - h) <= 4:
            nodes.append(tuple(b))
    sides: set[int] = set()
    short_v = [(k, v) for k, v in enumerate(V) if 8 <= v[2] - v[1] <= 30]
    for a, (xa, ya0, ya1) in short_v:
        for b, (xb, yb0, yb1) in short_v:
            side = ya1 - ya0
            if (
                xb > xa
                and abs(ya0 - yb0) <= 1.5
                and abs(ya1 - yb1) <= 1.5
                and abs(xb - xa - side) <= 3
            ):
                tops = [
                    k
                    for k, (y, x0, x1) in enumerate(H)
                    if x0 <= xa + 1.5
                    and x1 >= xb - 1.5
                    and (abs(y - ya0) <= 1.5 or abs(y - ya1) <= 1.5)
                ]
                if len(tops) >= 2:
                    nodes.append((xa, ya0, xb, ya1))
                    sides.update({("v", a), ("v", b), *(("h", k) for k in tops)})
    nodes = _apart(nodes)
    if len(nodes) < 3:
        return []
    links = [
        (x0, y, x1, y) for k, (y, x0, x1) in enumerate(H) if ("h", k) not in sides and x1 - x0 >= 4
    ]
    links += [
        (x, y0, x, y1) for k, (x, y0, y1) in enumerate(V) if ("v", k) not in sides and y1 - y0 >= 4
    ]

    def touch(a, b, gap=2.5) -> bool:
        return (
            a[0] <= b[2] + gap and b[0] <= a[2] + gap and a[1] <= b[3] + gap and b[1] <= a[3] + gap
        )

    linked = [ln for ln in links if any(touch(ln, n) for n in nodes)]
    rest = [ln for ln in links if ln not in linked]
    while rest:
        more = [ln for ln in rest if any(touch(ln, k) for k in linked)]
        if not more:
            break
        linked += more
        rest = [ln for ln in rest if ln not in more]
    out = []
    for box in _cluster_boxes(nodes + linked, 2.5):
        n_nodes = sum(1 for n in nodes if _inside(n, box, 0.5))
        n_links = sum(1 for ln in linked if _inside(ln, box, 0.5))
        if n_nodes >= 3 and n_links >= 2 and _area(box) < page_area * 0.3:
            out.append(list(box))
    return out


def _merge_rules(rules: list[tuple[float, float, float]]) -> list[list[float]]:
    rules = sorted(rules)
    out: list[list[float]] = []
    for pos, a, b in rules:
        for r in out[-8:]:
            if abs(r[0] - pos) <= 1.5 and a <= r[2] + 2 and b >= r[1] - 2:
                r[1], r[2] = min(r[1], a), max(r[2], b)
                break
        else:
            out.append([pos, a, b])
    return out


def _prose_between(spans, x0: float, x1: float, ya: float, yb: float) -> bool:
    """Is there running text (not table rows) between two horizontal rules?"""
    for s in spans:
        cx, cy = (s.x0 + s.x1) / 2, (s.y0 + s.y1) / 2
        if x0 <= cx <= x1 and ya < cy < yb:
            words = [w for w in s.text.split() if len(w) >= 2 and w[0].isalpha()]
            if len(words) >= 7:
                return True
    return False


def _without_label_frames(H: list, V: list, spans) -> tuple[list, list]:
    """The rules less the boxes drawn around one line of text — "QUESTÃO 39" in a frame
    reaching into the margin. Such a box is no table, and touching the table under it, it
    would take the heading in."""
    if not spans:
        return H, V
    drop_h: set[int] = set()
    drop_v: set[int] = set()
    for i, (ty, tx0, tx1) in enumerate(H):
        for j, (by, bx0, bx1) in enumerate(H):
            if not (6 < by - ty < 60 and abs(bx0 - tx0) <= 3 and abs(bx1 - tx1) <= 3):
                continue
            sides = [
                [
                    k
                    for k, (vx, vy0, vy1) in enumerate(V)
                    if abs(vx - x) <= 3 and abs(vy0 - ty) <= 3 and abs(vy1 - by) <= 3
                ]
                for x in (tx0, tx1)
            ]  # fmt: skip  (a table's sides run on past one of its rows)
            if not sides[0] or not sides[1]:
                continue
            inner = any(
                tx0 + 3 < vx < tx1 - 3 and vy0 >= ty - 3 and vy1 <= by + 3 for vx, vy0, vy1 in V
            ) or any(
                ty + 2 < hy < by - 2 and hx0 >= tx0 - 3 and hx1 <= tx1 + 3 for hy, hx0, hx1 in H
            )
            if inner:
                continue
            inside = [
                (s.y0 + s.y1) / 2
                for s in spans
                if tx0 <= (s.x0 + s.x1) / 2 <= tx1 and ty <= (s.y0 + s.y1) / 2 <= by
            ]
            if len(_cluster(inside, 3)) <= 1:
                drop_h |= {i, j}
                drop_v |= {sides[0][0], sides[1][0]}
    if not drop_h:
        return H, V
    return (
        [h for i, h in enumerate(H) if i not in drop_h],
        [v for k, v in enumerate(V) if k not in drop_v],
    )


def ruled_regions(
    g: Graphics, spans=()
) -> list[tuple[tuple[float, float, float, float], list[float], list[float], bool]]:
    """Connected grids of rules -> (bbox, column x's, row y's, has real vertical rules)."""
    H = _merge_rules(g.hrules)
    V = _merge_rules(g.vrules)
    H, V = _without_label_frames(H, V, spans)
    n = len(H) + len(V)
    if len(H) < 2:
        return []
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    tol = 2.5
    # sorted lookups: a drawing page has thousands of rules each way, and most pairs are far apart
    by_x = sorted(range(len(V)), key=lambda j: V[j][0])
    xs = [V[j][0] for j in by_x]
    for i, (hy, hx0, hx1) in enumerate(H):
        for j in by_x[bisect.bisect_left(xs, hx0 - tol) : bisect.bisect_right(xs, hx1 + tol)]:
            if V[j][1] - tol <= hy <= V[j][2] + tol:
                parent[find(i)] = find(len(H) + j)
    gridded = {find(len(H) + j) for j in range(len(V))}
    by_left = sorted(range(len(H)), key=lambda i: H[i][1])
    lefts = [H[i][1] for i in by_left]
    for i in range(len(H)):
        if find(i) in gridded or H[i][2] - H[i][1] <= 30:
            continue
        left = H[i][1]
        near = by_left[bisect.bisect_left(lefts, left - 5) : bisect.bisect_right(lefts, left + 5)]
        for j in sorted(j for j in near if j > i):
            a, b = H[i], H[j]
            if find(i) in gridded or find(j) in gridded:
                continue
            if abs(a[1] - b[1]) <= 4 and abs(a[2] - b[2]) <= 4 and a[2] - a[1] > 30:
                lo, hi = sorted((a[0], b[0]))
                image_between = any(im[1] < hi and im[3] > lo for im in g.images)
                if not image_between and not _prose_between(spans, a[1], a[2], lo, hi):
                    parent[find(i)] = find(j)
    comps: dict[int, list[int]] = {}
    for i in range(n):
        comps.setdefault(find(i), []).append(i)
    out = []
    for members in comps.values():
        hs = [H[i] for i in members if i < len(H)]
        vs = [V[i - len(H)] for i in members if i >= len(H)]
        if len(hs) < 2:
            continue
        x0 = min([h[1] for h in hs] + [v[0] for v in vs])
        x1 = max([h[2] for h in hs] + [v[0] for v in vs])
        y0 = min([h[0] for h in hs] + [v[1] for v in vs])
        y1 = max([h[0] for h in hs] + [v[2] for v in vs])
        if x1 - x0 < 30 or y1 - y0 < 8:
            continue
        top, bottom = min(hs), max(hs)
        if vs and max(top[2] - top[1], bottom[2] - bottom[1]) < (x1 - x0) * 0.7:
            continue
        xs = _cluster([v[0] for v in vs] + [x0, x1], 3)
        ys = _cluster([h[0] for h in hs] + [y0, y1], 2)
        out.append(((x0, y0, x1, y1), xs, ys, len(xs) >= 3))
    return out


def _chars_text(chars: list[Char]) -> str:
    """Multi-line text of a set of chars (cell contents, figure labels)."""
    if not chars:
        return ""
    chars = sorted(chars, key=lambda c: (c.cy, c.x0))
    lines: list[list[Char]] = [[chars[0]]]
    for ch in chars[1:]:
        last = lines[-1]
        ref = _median(c.cy for c in last)
        if abs(ch.cy - ref) <= max(ch.size, last[0].size) * 0.45:
            last.append(ch)
        else:
            lines.append([ch])
    out = []
    for ln in lines:
        ln.sort(key=lambda c: c.x0)
        out.append(segments_text(_segments(ln, _mode_size(ln))))
    return "\n".join(t.strip() for t in out if t.strip())


@dataclass
class Word:
    """A run of glyphs with no space inside: the unit that goes into a table cell, so a
    column boundary can never cut "0,014" or "Brasília" in two."""

    chars: list[Char]

    @property
    def x0(self) -> float:
        return self.chars[0].x0

    @property
    def x1(self) -> float:
        return max(c.x1 for c in self.chars)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return _median(c.cy for c in self.chars)


def words_of(span: Span) -> list[Word]:
    size = max(span.size, 4)
    words: list[Word] = []
    cur = [span.chars[0]]
    for prev, ch in zip(span.chars, span.chars[1:], strict=False):
        gap = ch.x0 - prev.x1
        if ch.space == 2 or gap > size * 0.25 or (ch.space and gap > size * 0.1):
            words.append(Word(cur))
            cur = []
        cur.append(ch)
    words.append(Word(cur))
    return words


def _projection_columns(spans: list[Span], x0: float, x1: float) -> list[float]:
    """Column boundaries: vertical whitespace channels that no word crosses.

    Rows with far fewer words than usual (a title spanning several columns, a
    "Fase 1 - Iniciação" divider) are left out of the projection: they would cover the
    channels of the columns below them.
    """
    atoms = [Atom("span", s.x0, s.y0, s.x1, s.y1, span=s) for s in spans]
    bands = [[w for a in band for w in words_of(a.span)] for band in _bands(atoms)]
    counts = [len(b) for b in bands]
    typical = _median(counts)
    body = [b for b, n in zip(bands, counts, strict=True) if n >= typical * 0.5 and n >= 2]
    words = [w for b in (body if len(body) >= 2 else bands) for w in b]
    size = _median(s.size for s in spans)
    min_gap = max(3.0, size * 0.55)
    ivs = sorted((w.x0, w.x1) for w in words)
    bounds = [x0]
    end = ivs[0][1]
    for a, b in ivs[1:]:
        if a - end >= min_gap:
            bounds.append((a + end) / 2)
        end = max(end, b)
    bounds.append(x1)
    return bounds


def _grid_rows(words: list[Word], xs: list[float], ys: list[float]) -> list[list[str]]:
    ncol, nrow = len(xs) - 1, len(ys) - 1
    cells: list[list[list[Char]]] = [[[] for _ in range(ncol)] for _ in range(nrow)]
    for w in words:
        r = _bucket(w.cy, ys)
        c = _bucket(w.cx, xs)
        if r is not None and c is not None:
            cells[r][c].extend(w.chars)
    rows = [[_chars_text(cell) for cell in row] for row in cells]
    rows = [row for row in rows if any(row)]
    if rows:
        keep = [j for j in range(ncol) if any(row[j] for row in rows)]
        rows = [[row[j] for j in keep] for row in rows]
    return rows


def _bucket(v: float, edges: list[float]) -> int | None:
    if v < edges[0] - 1 or v > edges[-1] + 1:
        return None
    for i in range(len(edges) - 1):
        if v <= edges[i + 1]:
            return i
    return len(edges) - 2


def _table_block(bbox, rows: list[list[str]]) -> Block | None:
    if len(rows) < 2 or max(len(r) for r in rows) < 2:
        return None
    filled = sum(1 for r in rows for c in r if c)
    if filled < 3:
        return None
    text = "\n".join(" | ".join(c.replace("\n", " ") for c in r) for r in rows)
    return Block("table", tuple(bbox), text=text, rows=rows)


def _band_rows(spans: list[Span]) -> list[float]:
    """Row boundaries from text bands (used when rules don't separate rows)."""
    atoms = [Atom("span", s.x0, s.y0, s.x1, s.y1, span=s) for s in spans]
    bands = _bands(atoms)
    edges = [min(a.y0 for a in bands[0])]
    for prev, nxt in zip(bands, bands[1:], strict=False):
        edges.append((max(a.y1 for a in prev) + min(a.y0 for a in nxt)) / 2)
    edges.append(max(a.y1 for a in bands[-1]))
    return edges


def _logical_rows(spans: list[Span], ys: list[float], xs: list[float]) -> list[float]:
    """Row edges for a table whose rules don't separate every row (booktabs, Word "rows only").

    Decided inside each interval between two rules: when the gaps between text lines come
    in two sizes, only the big ones separate rows (cells that wrap are set tighter); a line
    filling far fewer columns than the one above, set tight under it, continues its cells.
    """
    edges = list(ys)
    for a, b in zip(ys, ys[1:], strict=False):
        inside = [s for s in spans if a <= (s.y0 + s.y1) / 2 <= b]
        if len(inside) < 2:
            continue
        bands = _bands([Atom("span", s.x0, s.y0, s.x1, s.y1, span=s) for s in inside])
        if len(bands) < 2:
            continue
        tops = [min(t.y0 for t in band) for band in bands]
        bottoms = [max(t.y1 for t in band) for band in bands]
        gaps = [tops[k + 1] - bottoms[k] for k in range(len(bands) - 1)]
        h = _median(bt - tp for tp, bt in zip(tops, bottoms, strict=True))
        threshold = min(gaps) + max(1.5, h * 0.3)
        bimodal = len(gaps) >= 2 and max(gaps) > threshold
        cols = [len({_bucket((t.x0 + t.x1) / 2, xs) for t in band}) for band in bands]
        for k, gap in enumerate(gaps):
            if bimodal:
                split = gap > threshold
            else:
                continuation = cols[k + 1] < cols[k] * 0.6 and gap < h * 0.6
                split = not continuation
            if split:
                edges.append((bottoms[k] + tops[k + 1]) / 2)
    return sorted(set(_cluster(edges, 2)))


_QUESTION_CELL = re.compile(r"quest\s?[ãa]o\s*\d{1,3}", re.I)


def _split_at_rules(s: Span, boxes, vrules) -> list[Span]:
    """A line cut at the drawn column rules it runs across: cells set with no padding leave
    no gap between the last word of one and the first of the next ("circuitos,|Área")."""
    cy = (s.y0 + s.y1) / 2
    if not any(b[0] - 2 <= s.x1 and s.x0 <= b[2] + 2 and b[1] <= cy <= b[3] for b in boxes):
        return [s]
    xs = [x for x, y0, y1 in vrules if s.x0 < x < s.x1 and y0 <= cy <= y1]
    parts: list[list[Char]] = [[s.chars[0]]]
    for a, b in zip(s.chars, s.chars[1:], strict=False):
        if any(a.cx < x < b.cx and a.x1 <= x + 1.5 and b.x0 >= x - 1.5 for x in xs):
            parts.append([])
        parts[-1].append(b)
    return [Span(p, s.fonts) for p in parts] if len(parts) > 1 else [s]


def detect_ruled_tables(spans: list[Span], g: Graphics) -> tuple[list[Block], list[Span]]:
    tables: list[Block] = []
    used: set[int] = set()
    regions = ruled_regions(g, spans)
    if any(real_v for *_, real_v in regions):
        boxes = [bbox for bbox, _, _, real_v in regions if real_v]
        spans = [p for s in spans for p in _split_at_rules(s, boxes, g.vrules)]
    for bbox, xs, ys, real_v in regions:
        x0, y0, x1, y1 = bbox
        inside = [
            i for i, s in enumerate(spans)
            if i not in used
            and x0 - 2 <= (s.x0 + s.x1) / 2 <= x1 + 2
            and y0 - 2 <= (s.y0 + s.y1) / 2 <= y1 + 2
        ]  # fmt: skip
        if not inside:
            continue
        ins = [spans[i] for i in inside]
        if any(_QUESTION_CELL.fullmatch(s.text.strip()) for s in ins):
            continue
        if not real_v:
            xs = _projection_columns(ins, x0, x1)
        if not real_v:
            ys = _logical_rows(ins, ys, xs)
        words = [w for s in ins for w in words_of(s)]
        block = _table_block(bbox, _grid_rows(words, xs, ys))
        if block is None:
            continue
        tables.append(block)
        used.update(inside)
    return tables, [s for i, s in enumerate(spans) if i not in used]


def _looks_unruled_rows(spans: list[Span], ys: list[float]) -> bool:
    """A rule row holding 3+ text lines that each have 2+ cells is several rows."""
    for a, b in zip(ys, ys[1:], strict=False):
        inside = [s for s in spans if a <= (s.y0 + s.y1) / 2 <= b]
        bands = _bands([Atom("span", s.x0, s.y0, s.x1, s.y1, span=s) for s in inside])
        if len(bands) >= 3 and sum(1 for band in bands if len(band) >= 2) >= 3:
            return True
    return False


_OPTION_CELL = re.compile(r"^\(?([a-eA-E])[).]\s*(.*)$", re.S)


def _option_grid(table: Block) -> list[Block] | None:
    """The options of a question set two by two ("a) 1 e 2.  c) 2 e 3." over "b) …  d) …")
    read as a table: they are the options, in the order of their letters."""
    found: dict[str, str] = {}
    for row in table.rows or []:
        cells = [c.strip() for c in row]
        k = 0
        while k < len(cells):
            m = _OPTION_CELL.match(cells[k])
            if not m:
                if cells[k]:
                    return None
                k += 1
                continue
            text = m.group(2).strip()
            if not text and k + 1 < len(cells) and not _OPTION_CELL.match(cells[k + 1]):
                text, k = cells[k + 1], k + 1
            letter = m.group(1)
            if letter.lower() in {x.lower() for x in found} or not text:
                return None
            found[letter] = " ".join(text.split())
            k += 1
    letters = sorted(found, key=str.lower)
    if len(letters) < 3 or "".join(x.lower() for x in letters) != "abcde"[: len(letters)]:
        return None
    paren = "(" in "".join(c for row in table.rows for c in row)[:3]
    return [
        Block("list_item", table.bbox, text=found[x], marker=f"({x})" if paren else f"{x})")
        for x in letters
    ]


def unruled_table(bands: list[list[Atom]], start: int, body: float) -> tuple[Block | None, int]:
    """Try to grow a table from bands[start]; return (table, index after it)."""
    first = bands[start]
    if len(first) < 2 or any(a.kind != "span" for a in first):
        return None, start
    run = [first]
    singles = 0
    j = start + 1
    while j < len(bands):
        band = bands[j]
        if any(a.kind != "span" for a in band):
            break
        prev_bottom = max(a.y1 for a in run[-1])
        top = min(a.y0 for a in band)
        if top - prev_bottom > body * 1.6:
            break
        spans = [a.span for b in run + [band] for a in b]
        rx0 = min(s.x0 for s in spans)
        rx1 = max(s.x1 for s in spans)
        cols = _projection_columns(spans, rx0, rx1)
        if len(cols) < 3:
            break
        if len(band) == 1:
            if band[0].span.width > (rx1 - rx0) * 0.6 or singles >= 1:
                break
            singles += 1
        else:
            if not _distinct_columns(band, cols):
                break
            singles = 0
        run.append(band)
        j += 1
    while run and len(run[-1]) == 1:
        run.pop()
        j -= 1
    multi = [b for b in run if len(b) >= 2]
    spans = [a.span for b in run for a in b]
    if not spans:
        return None, start
    rx0, rx1 = min(s.x0 for s in spans), max(s.x1 for s in spans)
    cols = _projection_columns(spans, rx0, rx1)
    ncols = len(cols) - 1
    if len(multi) < 3 and not (len(multi) >= 2 and ncols >= 3):
        return None, start
    lengths = [len(s.text) for s in spans]
    words = [len(s.text.split()) for s in spans]
    if _median(lengths) > 38 or (ncols <= 3 and _median(words) >= 6):
        return None, start
    rows_edges = [min(a.y0 for a in run[0])]
    for prev, band in zip(run, run[1:], strict=False):
        if len(band) >= 2:
            rows_edges.append((max(a.y1 for a in prev) + min(a.y0 for a in band)) / 2)
    rows_edges.append(max(a.y1 for a in run[-1]))
    words = [w for s in spans for w in words_of(s)]
    rows = _grid_rows(words, cols, rows_edges)
    firsts = [r[0].strip() for r in rows if r]
    seq = "".join(firsts).upper()
    if len(firsts) >= 2 and all(len(f) == 1 for f in firsts) and seq in "ABCDE":
        return None, start
    y0 = min(s.y0 for s in spans)
    y1 = max(s.y1 for s in spans)
    return _table_block((rx0, y0, rx1, y1), rows), j


def _distinct_columns(band: list[Atom], cols: list[float]) -> bool:
    seen = set()
    for a in band:
        c = _bucket((a.x0 + a.x1) / 2, cols)
        if c in seen:
            return False
        seen.add(c)
    return True


def _plot_frames(g: Graphics, spans) -> list[list[float]]:
    """Rectangles of rules holding many vector marks and little text: the axes of a plot
    whose marks are too sparse to cluster (scatter plots). A table is the opposite."""
    H = _merge_rules(g.hrules)
    V = _merge_rules(g.vrules)
    if len(V) > 200 or len(g.ink) < 8:
        return []
    frames = []
    for i, left in enumerate(V):
        for right in V[i + 1 :]:
            if (
                right[0] - left[0] < 30
                or abs(left[1] - right[1]) > 3
                or abs(left[2] - right[2]) > 3
            ):
                continue
            x0, x1, y0, y1 = left[0], right[0], max(left[1], right[1]), min(left[2], right[2])
            top = any(abs(h[0] - y0) <= 3 and h[1] <= x0 + 3 and h[2] >= x1 - 3 for h in H)
            bottom = any(abs(h[0] - y1) <= 3 and h[1] <= x0 + 3 and h[2] >= x1 - 3 for h in H)
            if not (top and bottom) or y1 - y0 < 30:
                continue
            box = (x0, y0, x1, y1)
            marks = sum(1 for b in g.ink if _inside(b, box, 1))
            texts = sum(1 for s in spans if _inside((s.x0, s.y0, s.x1, s.y1), box, 1))
            if marks >= 8 and marks >= texts * 3:
                frames.append(list(box))
    return frames


def _bar_charts(fills) -> list[list[float]]:
    """Bars drawn as filled boxes standing on one line (or starting from one), of one width
    and of lengths that differ — a bar chart. (The shaded cells of a table are all as tall.)"""
    out = []
    for axis in (0, 1):
        bars = [b for b in fills if min(b[2] - b[0], b[3] - b[1]) >= 2]
        if axis == 0:
            key, thick, length = (lambda b: b[3]), (lambda b: b[2] - b[0]), (lambda b: b[3] - b[1])
        else:
            key, thick, length = (lambda b: b[0]), (lambda b: b[3] - b[1]), (lambda b: b[2] - b[0])
        for base in _cluster([key(b) for b in bars], 1.5):
            group = [b for b in bars if abs(key(b) - base) <= 1.5]
            if len(group) < 3:
                continue
            widths = [thick(b) for b in group]
            lengths = [length(b) for b in group]
            if max(widths) > min(widths) * 1.6 or max(lengths) < min(lengths) * 1.3:
                continue
            if any(length(b) < thick(b) * 0.2 for b in group) and max(lengths) < 20:
                continue
            if _widest_gap(group, axis) > max(4 * max(widths), 30):
                continue
            out.append([min(b[0] for b in group), min(b[1] for b in group),
                        max(b[2] for b in group), max(b[3] for b in group)])  # fmt: skip
    return out


def _widest_gap(boxes, axis: int) -> float:
    """The widest empty stretch between boxes, along x (0) or y (1)."""
    spans = sorted((b[axis], b[axis + 2]) for b in boxes)
    gap, end = 0.0, spans[0][1]
    for a, b in spans[1:]:
        gap, end = max(gap, a - end), max(end, b)
    return gap


def _arrow_diagrams(g: Graphics, page_area: float) -> list[list[float]]:
    """Ruled regions with arrowheads in them (small filled marks): a diagram of boxes and
    arrows, not a table."""
    out = []
    for (x0, y0, x1, y1), _xs, _ys, _v in ruled_regions(g):
        heads = [
            f for f in g.fills
            if 2.5 <= f[2] - f[0] < 9 and 2.5 <= f[3] - f[1] < 9
            and x0 - 2 <= f[0] and f[2] <= x1 + 2 and y0 - 2 <= f[1] and f[3] <= y1 + 2
        ]  # fmt: skip
        if len(heads) >= 2 and (x1 - x0) * (y1 - y0) < page_area * 0.3:
            out.append([x0, y0, x1, y1])
    return out


def _option_drawings(g: Graphics, spans) -> list[list[float]]:
    """Options that are drawings (arrows, small graphs): a column of bare letters A, B, C…
    with nothing written after them, only lines and shapes to their right. Each letter's
    drawing is one figure."""
    letters = [s for s in spans if len(s.text.strip()) == 1 and s.text.strip() in "ABCDE"]
    out: list[list[float]] = []
    for first in (s for s in letters if s.text.strip() == "A"):
        run = [first]
        for letter in "BCDE":
            nxt = [
                s
                for s in letters
                if s.text.strip() == letter
                and abs(s.x0 - first.x0) <= 3
                and s.y0 > run[-1].y1
                and s.y0 - run[-1].y1 < 120
            ]
            if not nxt:
                break
            run.append(min(nxt, key=lambda s: s.y0))
        if len(run) < 3:
            continue
        gap = max(b.y0 - a.y0 for a, b in zip(run, run[1:], strict=False))
        boxes = [(x0, y, x1, y) for y, x0, x1 in g.hrules]
        boxes += [(x, y0, x, y1) for x, y0, y1 in g.vrules]
        boxes += list(g.ink) + list(g.fills) + list(g.images)
        found = []
        for k, s in enumerate(run):
            top = (run[k - 1].y1 + s.y0) / 2 if k else s.y0 - gap / 2
            bottom = (s.y1 + run[k + 1].y0) / 2 if k + 1 < len(run) else s.y1 + gap / 2
            near = [
                b
                for b in boxes
                if b[0] > s.x1 + 1 and top <= (b[1] + b[3]) / 2 <= bottom and b[0] < s.x1 + 80
            ]
            if not near:
                continue
            box = [min(b[0] for b in near), min(b[1] for b in near)]
            box += [max(b[2] for b in near), max(b[3] for b in near)]
            words = [
                t
                for t in spans
                if t is not s
                and t.x0 < box[2]
                and t.x1 > box[0]
                and t.y0 < box[3]
                and t.y1 > box[1]
            ]
            if not words and box[2] - box[0] >= 8 and box[3] - box[1] >= 3:
                for lo, hi in ((0, 2), (1, 3)):
                    short = 12 - (box[hi] - box[lo])
                    if short > 0:
                        box[lo] -= short / 2
                        box[hi] += short / 2
                found.append(box)
        if len(found) >= 3:
            out += found
    return out


def _schematic_bars(g: Graphics, spans, page_area: float) -> list[list[float]]:
    """Filled shapes with no text on them, of one size and set side by side: the bars of a
    schematic (hours of light and dark, chromosomes with their bands). A shaded table cell
    holds its text; a lone coloured box is decoration."""
    centres = [((s.x0 + s.x1) / 2, (s.y0 + s.y1) / 2) for s in spans]
    empty = [
        f for f in g.fills
        if min(f[2] - f[0], f[3] - f[1]) >= 2
        and not any(f[0] <= x <= f[2] and f[1] <= y <= f[3] for x, y in centres)
    ]  # fmt: skip
    long = lambda b: max(b[2] - b[0], b[3] - b[1]) >= 2.5 * min(b[2] - b[0], b[3] - b[1])  # noqa: E731
    if len(empty) < 3 or len(empty) > 400:
        return []

    def alike(a, b) -> bool:
        return all(
            abs(p - q) <= max(p, q) * 0.15
            for p, q in ((a[2] - a[0], b[2] - b[0]), (a[3] - a[1], b[3] - b[1]))
        )

    units = [list(u) for u in _cluster_boxes(empty, 3)]
    out = []
    for u in units:
        parts = [f for f in empty if _inside(f, u, 0.5)]
        if (
            len(parts) >= 3
            and any(long(f) and sum(alike(f, o) for o in parts) >= 3 for f in parts)
            and _area(u) >= 1500
        ):
            out.append(u)
    taken = [u for u in units if u not in out]
    for u in taken:
        if any(_inside(u, o, 1) for o in out):
            continue
        twins = [o for o in taken if alike(u, o)]
        if len(twins) < 3 or not long(u):
            continue
        for box in _cluster_boxes([tuple(t) for t in twins], 50):
            members = [t for t in twins if _inside(t, box, 0.5)]
            if len(members) >= 3 and 1500 <= _area(box) < page_area * 0.3:
                out.append(list(box))
    return [list(b) for b in _cluster_boxes([tuple(b) for b in out], 2)]


def _joined_drawings(g: Graphics, width: float, height: float) -> list[list[float]]:
    """Drawings each too small to be a figure, joined by lines into one (the animals of a
    pedigree, the boxes of a tree): the lines and what they join."""
    page = width * height
    small = [c for c in _cluster_boxes(g.ink, 6) if page * 0.002 <= _area(c) <= page * 0.01]
    if len(small) < 2:
        return []
    rules = [(x0, y, x1, y) for y, x0, x1 in g.hrules if x1 - x0 < width * 0.5]
    rules += [(x, y0, x, y1) for x, y0, y1 in g.vrules if y1 - y0 < height * 0.5]
    out = []
    for c in _cluster_boxes(small + rules, 4):
        joined = sum(_inside(b, c) for b in small)
        if joined >= 2 and page * 0.01 < _area(c) < page * 0.25:
            out.append(list(c))
    return out


def chart_regions(g: Graphics, width: float, height: float, spans=()) -> list[list[float]]:
    """Vector charts: clusters of non-rule ink (data curves, bars, markers) and plot frames
    full of marks, grown to take in the rules drawn around them (axes, ticks, legend). Ink
    over the whole page is its background or its frame, not a drawing."""
    ink = [b for b in g.ink if _area(b) < width * height * 0.8]
    boxes = [list(b) for b in _cluster_boxes(ink, 6) if _area(b) > width * height * 0.01]
    boxes += _bar_charts(g.fills) + _arrow_diagrams(g, width * height) + _axis_plots(g)
    boxes += _node_diagrams(g, width * height) + _joined_drawings(g, width, height)
    frames = _plot_frames(g, spans)
    if frames:
        boxes = [list(b) for b in _cluster_boxes([tuple(b) for b in boxes + frames], 2)]
    rules = [(x0, y, x1, y) for y, x0, x1 in g.hrules] + [(x, y0, x, y1) for x, y0, y1 in g.vrules]
    for box in boxes:
        for _ in range(4):
            w, h = box[2] - box[0], box[3] - box[1]
            grow = [box[0] - w * 0.25, box[1] - h * 0.25, box[2] + w * 0.25, box[3] + h * 0.25]
            near = [box[0] - 6, box[1] - 6, box[2] + 6, box[3] + 6]
            changed = False
            for r in rules:
                touches = (
                    r[0] <= near[2] and r[2] >= near[0] and r[1] <= near[3] and r[3] >= near[1]
                )
                # the twin search reads every rule: only for rules the box touches and lacks
                if not touches or _inside(r, box):
                    continue
                if _inside(r, grow) or _frame_side(r, box, rules):
                    box[0], box[1] = min(box[0], r[0]), min(box[1], r[1])
                    box[2], box[3] = max(box[2], r[2]), max(box[3], r[3])
                    changed = True
            if not changed:
                break
    return boxes


def _frame_side(r, box, rules) -> bool:
    """A side of the frame a plot is drawn in, longer than the curve inside it: a rule along
    one side of the box with its twin, as long, along the opposite side."""
    if r[0] == r[2]:
        a, b = (box[0], box[2]) if abs(r[0] - box[0]) <= 3 else (box[2], box[0])
        if abs(r[0] - a) > 3:
            return False
        return any(
            t[0] == t[2] and abs(t[0] - b) <= 3 and abs(t[1] - r[1]) <= 2 and abs(t[3] - r[3]) <= 2
            for t in rules
        )
    a, b = (box[1], box[3]) if abs(r[1] - box[1]) <= 3 else (box[3], box[1])
    if abs(r[1] - a) > 3:
        return False
    return any(
        t[1] == t[3] and abs(t[1] - b) <= 3 and abs(t[0] - r[0]) <= 2 and abs(t[2] - r[2]) <= 2
        for t in rules
    )


def without_rules_in(g: Graphics, boxes: list[list[float]]) -> Graphics:
    """The same graphics minus the rules that belong to charts (so they can't form tables)."""
    if not boxes:
        return g

    def free(r) -> bool:
        return not any(_inside(r, b, 3) for b in boxes)

    return Graphics(
        hrules=[h for h in g.hrules if free((h[1], h[0], h[2], h[0]))],
        vrules=[v for v in g.vrules if free((v[0], v[1], v[0], v[2]))],
        ink=g.ink,
        images=g.images,
    )


_AXIS_TEXT = re.compile(
    r"[−-]?[\d.,]+(?:\s+[−-]?[\d.,]+)*|\w{1,4}(?:\s?\(\w{1,2}\))?\s?\([\w/²³°%]{1,6}\)"
)


_QUESTION_TITLE = re.compile(r"quest\s?[ãa]o\s*(?:n[º°o.]?\s*)?\d{1,3}", re.I)
# Names of points and lengths in a geometry drawing ("A", "B•", "D 1 R", "θ"), often set
# larger than the body text.
_POINT_NAMES = re.compile(r"(?:[A-Z][′'’]?|\d{1,2}|[θα-ω])(?: (?:[A-Z][′'’]?|\d{1,2}|[θα-ω]))*")
_POINT_MARKS = re.compile(r"[•∙·^]")


def _label_of(s: Span, box: list[float], body: float) -> bool:
    """Does this text belong to the chart next to it (tick value, axis title, legend entry)?

    Labels are set no bigger than the body text and not bold at body size (that would be a
    heading); point names of a geometry drawing may be up to twice the body size.
    Beside the plot only short texts qualify — a line of the neighbouring column must not
    be pulled in; above or below it, axis titles and legend rows may run up to 8 words.
    """
    t = s.text.strip()
    row_name = (
        s.bold and re.fullmatch(r"[IVX]{1,4}", t) and (s.x1 <= box[0] + 2 and box[0] - s.x1 < 8)
    )
    value = _AXIS_TEXT.fullmatch(t) is not None
    points = _POINT_NAMES.fullmatch(" ".join(_POINT_MARKS.sub(" ", t).split())) is not None
    big = 1.5 if row_name else 2.0 if points else 1.45 if value else 1.05
    # Bold at body size is a heading; smaller bold is how some charts set their labels.
    heading = s.bold and not row_name and s.size >= body * 0.85
    if not t or heading or s.size > body * big:
        return False
    if _CAPTION.match(t) or _is_list_start(t) or _QUESTION_TITLE.match(t):
        return False
    if _option_letter(t) and not re.fullmatch(r"[A-E]", t):  # "(A)": the option's mark
        return False
    if t.endswith(".") and not t[:-1].replace(",", "").replace(".", "").isdigit():
        return False
    m = max(s.size * 3.5, 18)
    if not _inside((s.x0, s.y0, s.x1, s.y1), (box[0] - m, box[1] - m, box[2] + m, box[3] + m)):
        return False
    beside = s.x1 <= box[0] + 2 or s.x0 >= box[2] - 2
    outside = s.y0 >= box[3] - 1 or s.y1 <= box[1] + 1
    if beside and outside:
        return False  # off a corner (the page number below and to the right)
    if s.x1 <= box[0] + 2 and re.fullmatch(r"[A-E]", t):
        return False
    if beside:
        return len(t) <= 12 or s.height > s.width
    if outside and (
        t.startswith("(")
        and len(t) > 25
        or (s.width >= (box[2] - box[0]) * 0.85 and len(t.split()) >= 6 and not value)
    ):
        return False
    if (
        s.size < body * 0.9
        and not t.startswith("(")
        and _area(_meet((s.x0, s.y0, s.x1, s.y1), box)) >= _area((s.x0, s.y0, s.x1, s.y1)) * 0.6
    ):
        return len(t) <= 80  # small type mostly over the plot (its title, across the top edge)
    return len(t) <= 60 and (len(t.split()) <= 8 or value) and s.width <= (box[2] - box[0]) * 1.1


_PROSE_WORD = re.compile(r"[^\W\d_]{3,}")


def _runs_on(s: Span, spans: list[Span], taken: list[Span]) -> bool:
    """The short last line of a sentence started on the line above ("…do centro de" /
    "massa da bola é"): prose, not a label, however short it is. Vertical text (an axis
    title) never is."""
    if s.height > s.width:
        return False
    for t in spans:
        if (
            0 <= s.y0 - t.y1 < s.height * 0.8
            and abs(t.x0 - s.x0) < 3
            and t.width > s.width
            and len(t.text.split()) >= 6
            and t is not s
            and t not in taken  # last: it compares whole spans, and a plan has thousands
        ):
            return True
    return False


def _row_goes_on(s: Span, box: list[float], spans: list[Span]) -> bool:
    """A word beside the plot whose line carries on, past the reach of a label, in the
    neighbouring column ("gos, ____ genes e ____ alelos."): a piece of that line."""
    if s.height > s.width:
        return False
    m = max(s.size * 3.5, 18)
    right = s.x0 >= box[2] - 2
    left = s.x1 <= box[0] + 2
    if not (right or left):
        return False
    for u in spans:
        if u is s or min(s.y1, u.y1) - max(s.y0, u.y0) < min(s.height, u.height) * 0.5:
            continue
        if right and 0 <= u.x0 - s.x1 < 80 and u.x1 > box[2] + m:
            return True
        if left and 0 <= s.x0 - u.x1 < 80 and u.x0 < box[0] - m:
            return True
    return False


_SOURCE_START = re.compile(
    r"\(\s*(?:Adaptado|Fonte|Dispon[íi]vel|Extra[íi]do|Retirado|Texto|Imagens?|Mapa|Gr[áa]fico)\b",
    re.I,
)


def _source_line(s: Span, spans: list[Span]) -> bool:
    """The source of a figure ("(Adaptado de …, v. 36, p. 109457," / "jul. 2021.)"): text
    under the picture, not words of it."""
    t = s.text.strip()
    if _SOURCE_START.match(t):
        return True
    if not t.endswith(")") or "(" in t:
        return False
    return any(
        _SOURCE_START.match(u.text.strip())
        and -s.height * 0.3 <= s.y0 - u.y1 < s.height * 0.8
        and u.x0 < s.x1
        and s.x0 < u.x1
        for u in spans
        if u is not s
    )


def _prompt_line(s: Span, spans: list[Span]) -> bool:
    """The question's last line, right over its options ("A informação da placa está" /
    "a) …"): it leads to them, it is not a label of the picture above."""
    return any(
        0 <= u.y0 - s.y1 < s.height * 1.5
        and abs(u.x0 - s.x0) < 3
        and re.match(r"\(?[a-eA-E]\)(?:\s|$)", u.text.strip())
        for u in spans
        if u is not s
    )


def detect_figures(
    g: Graphics,
    spans: list[Span],
    tables: list[Block],
    width: float,
    height: float,
    charts: list[list[float]] | None = None,
    body: float = 10.0,
):
    """Raster images + vector charts. Labels inside (or hugging) a figure belong to it. A
    page-size image with words over it is the paper they are printed on (a letterhead, a
    scan under its OCR text): the words are the page's own text."""
    raster = [list(b) for b in g.images]
    if charts is None:
        charts = chart_regions(g, width, height, spans)
    boxes = [list(b) for b in _cluster_boxes([tuple(b) for b in raster + charts], 2)]
    figures: list[Block] = []
    remaining = list(spans)
    for raw in boxes:
        box = [max(0, raw[0]), max(0, raw[1]), min(width, raw[2]), min(height, raw[3])]
        if box[2] - box[0] < 12 or box[3] - box[1] < 12:
            continue
        if any(_inside(box, t.bbox, 3) for t in tables):
            continue
        is_raster = any(_inside(r, box, 2) and _inside(box, r, 2) for r in raster)
        inside = [
            s
            for s in remaining
            if _inside((s.x0, s.y0, s.x1, s.y1), box, 2) and not _source_line(s, remaining)
        ]
        words = sum(len(_PROSE_WORD.findall(s.text)) for s in inside)
        running = sum(
            len(_PROSE_WORD.findall(s.text)) for s in inside if s.width >= (box[2] - box[0]) * 0.6
        )
        text_area = sum(s.width * s.height for s in inside)
        prose = (
            (words > 40 and running > 25)
            or text_area > _area(box) * 0.35
            or (words >= 3 and _banner(box, inside, body))
        )
        full_page = _area(box) > width * height * 0.85
        if full_page and is_raster and words >= 3:
            continue
        letters = _side_letters(box, remaining)
        if prose and not full_page:
            if not is_raster:
                for r in raster:
                    bare = not any(
                        r[0] <= (s.x0 + s.x1) / 2 <= r[2] and r[1] <= (s.y0 + s.y1) / 2 <= r[3]
                        for s in remaining
                    )
                    if (
                        bare
                        and _inside(r, box, 2)
                        and _area(r) < _area(box) * 0.8
                        and list(r) not in boxes
                    ):
                        boxes.append(list(r))
                if not any(_inside(r, box, 2) for r in raster):
                    boxes += _drawings_beside_prose(g, box, inside)
                continue
            inside = []
        elif not is_raster:
            left = box[0] - 3 if letters else -math.inf
            for _ in range(3):
                for s in remaining:
                    if (
                        s.x0 >= left
                        and _label_of(s, box, body)
                        and s not in inside
                        and not _nearer_other(s, box, raw, boxes)
                        and not _runs_on(s, remaining, inside)
                        and not _row_goes_on(s, box, remaining)
                        and not _source_line(s, remaining)
                        and not _prompt_line(s, remaining)
                    ):
                        inside.append(s)
                        box = [
                            min(box[0], s.x0),
                            min(box[1], s.y0),
                            max(box[2], s.x1),
                            max(box[3], s.y1),
                        ]
        for part, part_inside in _split_at_letters(box, inside, letters, g):
            chars = [c for s in part_inside for c in s.chars]
            figures.append(Block("figure", tuple(part), text=_chars_text(chars)))
        ids = {id(s) for s in inside}
        remaining = [s for s in remaining if id(s) not in ids]
    return figures, remaining


def _banner(box, inside: list[Span], body: float) -> bool:
    """A band drawn behind one line of running text ("Texto para as Questões de 06 a 10."):
    the line is words to read, not labels of a drawing."""
    if not inside or box[3] - box[1] > body * 3.2:
        return False
    if max(s.y0 for s in inside) >= min(s.y1 for s in inside):
        return False
    row = sorted(inside, key=lambda s: s.x0)
    return all(b.x0 - a.x1 < body * 1.5 for a, b in zip(row, row[1:], strict=False))


def _drawings_beside_prose(g: Graphics, box, spans) -> list[list[float]]:
    """A frame of text with drawings in it (a panel of icons next to the steps that describe
    it): the frame is prose, but the drawings clear of the text are figures of their own."""
    marks = [
        m
        for m in list(g.ink) + list(g.fills)
        if _inside(m, box, 2)
        and _area(m) < _area(box) * 0.5
        and not any(m[0] < s.x1 and s.x0 < m[2] and m[1] < s.y1 and s.y0 < m[3] for s in spans)
    ]
    out = []
    for c in _cluster_boxes(marks, 6):
        c = list(c)
        clear = not any(c[0] < s.x1 and s.x0 < c[2] and c[1] < s.y1 and s.y0 < c[3] for s in spans)
        if clear and c[2] - c[0] >= 20 and c[3] - c[1] >= 20 and _area(c) < _area(box) * 0.6:
            out.append(c)
    return out


def _box_gap(s, box) -> float:
    dx = max(box[0] - s.x1, s.x0 - box[2], 0)
    dy = max(box[1] - s.y1, s.y0 - box[3], 0)
    return math.hypot(dx, dy)


def _nearer_other(s, box, own, boxes) -> bool:
    """A label closer to another drawing than to this one (the axis of the next graph in a
    column of graphs) belongs to that one."""
    here = _box_gap(s, box)
    return here > 0 and any(b is not own and _box_gap(s, b) < here for b in boxes)


_OPTION_MARK = re.compile(r"\(?([A-E])\)?|\(?([a-e])[).]|\(([a-e])\)")


def _option_letter(text: str) -> str | None:
    """The letter of an option mark set alone ("A", "(B)", "c)", "d."), upper case."""
    m = _OPTION_MARK.fullmatch(text.strip())
    return next(g for g in m.groups() if g).upper() if m else None


def _side_letters(box, spans) -> list[Span]:
    """Option letters in a column at the left of a drawing ("A" by one graph, "b)" by the
    next), top to bottom."""
    letters = sorted(
        (
            s
            for s in spans
            if _option_letter(s.text)
            and s.x1 <= box[0] + 3
            and box[0] - s.x1 < 20
            and box[1] - s.height / 2 <= (s.y0 + s.y1) / 2 <= box[3]
        ),
        key=lambda s: s.y0,
    )
    if len(letters) < 2 or "".join(_option_letter(s.text) for s in letters) not in "ABCDE":
        return []
    return letters


def _split_at_letters(box, inside, letters: list[Span], g: Graphics):
    """Drawings set one under the other, each with its option letter at its left, that came
    out as one figure: one figure per letter, cut where the drawings leave the widest empty
    band between two letters."""
    if not letters:
        return [(box, inside)]
    marks = [(x0, y, x1, y) for y, x0, x1 in g.hrules] + [(x, y0, x, y1) for x, y0, y1 in g.vrules]
    marks += list(g.ink) + list(g.fills) + list(g.images)
    marks += [(s.x0, s.y0, s.x1, s.y1) for s in inside]
    marks = [m for m in marks if _inside(m, box, 2) and m[3] - m[1] < (box[3] - box[1]) * 0.6]
    cuts = []
    for a, b in zip(letters, letters[1:], strict=False):
        lo, hi = (a.y0 + a.y1) / 2, (b.y0 + b.y1) / 2
        spans_y = sorted((max(m[1], lo), min(m[3], hi)) for m in marks if m[3] > lo and m[1] < hi)
        best, edge = (0.0, (lo + hi) / 2), lo
        for y0, y1 in spans_y:
            if y0 - edge > best[0]:
                best = (y0 - edge, (edge + y0) / 2)
            edge = max(edge, y1)
        if hi - edge > best[0]:
            best = (hi - edge, (edge + hi) / 2)
        cuts.append(best[1])
    edges = [box[1], *cuts, box[3]]
    parts = []
    for top, bottom in zip(edges, edges[1:], strict=False):
        part_inside = [s for s in inside if top <= (s.y0 + s.y1) / 2 < bottom]
        parts.append(([box[0], top, box[2], bottom], part_inside))
    return parts


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _meet(a, b) -> tuple[float, float, float, float]:
    return (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


def _inside(inner, outer, tol: float = 0) -> bool:
    return (
        inner[0] >= outer[0] - tol
        and inner[1] >= outer[1] - tol
        and inner[2] <= outer[2] + tol
        and inner[3] <= outer[3] + tol
    )


def _cluster_boxes(boxes, gap: float) -> list[tuple[float, float, float, float]]:
    boxes = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        out: list[list[float]] = []
        for b in boxes:
            for o in out:
                if (
                    b[0] <= o[2] + gap
                    and o[0] <= b[2] + gap
                    and b[1] <= o[3] + gap
                    and o[1] <= b[3] + gap
                ):
                    o[0], o[1], o[2], o[3] = (
                        min(o[0], b[0]),
                        min(o[1], b[1]),
                        max(o[2], b[2]),
                        max(o[3], b[3]),
                    )
                    changed = True
                    break
            else:
                out.append(b)
        boxes = out
    return [tuple(b) for b in boxes]


@dataclass
class Line:
    spans: list[Span]
    x0: float = 0
    y0: float = 0
    x1: float = 0
    y1: float = 0

    def __post_init__(self) -> None:
        self.x0 = min(s.x0 for s in self.spans)
        self.y0 = min(s.y0 for s in self.spans)
        self.x1 = max(s.x1 for s in self.spans)
        self.y1 = max(s.y1 for s in self.spans)

    @cached_property
    def text(self) -> str:
        return " ".join(s.text.strip() for s in self.spans if s.text.strip()).replace(" ,", ",")

    @property
    def segments(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for i, s in enumerate(self.spans):
            if i:
                out.append(("n", " "))
            out += s.segments
        return out

    @property
    def size(self) -> float:
        return max(self.spans, key=lambda s: len(s.chars)).size

    @cached_property
    def italic(self) -> bool:
        slanted = [s.fonts[c.font].italic for s in self.spans for c in s.chars]
        return sum(slanted) >= len(slanted) * 0.9

    @cached_property
    def bold(self) -> bool:
        chars = [c for s in self.spans for c in s.chars]
        return sum(s.fonts[c.font].bold for s in self.spans for c in s.chars) >= len(chars) * 0.9

    def first_word_width(self) -> float:
        chars = [c for s in self.spans for c in s.chars]
        end = next((i for i, c in enumerate(chars[1:], 1) if c.space), len(chars))
        return chars[end - 1].x1 - chars[0].x0

    @property
    def mono(self) -> bool:
        return all(s.mono for s in self.spans)

    @property
    def math(self) -> float:
        n = sum(len(s.chars) for s in self.spans)
        return sum(s.math * len(s.chars) for s in self.spans) / max(n, 1)

    @property
    def has_scripts(self) -> bool:
        return any(k != "n" for s in self.spans for k, _ in s.segments)


def _is_list_start(text: str) -> str | None:
    t = text.lstrip()
    if t[:1] in BULLETS and (len(t) == 1 or t[1:2] == " "):
        return t[0]
    m = _ENUM.match(t)
    return m.group(0) if m else None


_BARE_LETTER = re.compile(r"^([A-Ea-e])\s+\S")


def _lettered_options(lines: list[Line]) -> dict[int, str]:
    """The options of a question when their letters carry no punctuation ("A filtração.",
    "B catação."…): exam booklets draw the letter inside a circle. A line opening with a bare
    "A" is usually the article, so only a run counts: lines flush with each other that open
    with A, B, C… in order, each a few lines at most after the one before. Returns
    {id(line): letter}."""
    found: dict[int, str] = {}
    starts = [(i, m.group(1)) for i, ln in enumerate(lines) if (m := _BARE_LETTER.match(ln.text))]
    for k, (i, letter) in enumerate(starts):
        if letter not in "Aa" or id(lines[i]) in found:
            continue
        x0, size = lines[i].x0, max(lines[i].size, 4)
        run, last = [(i, letter)], i
        for j, nxt in starts[k + 1 :]:
            expected = chr(ord(run[-1][1]) + 1)
            if j - last > 6:
                break
            if len(run) == 1 and nxt == letter and abs(lines[j].x0 - x0) <= size * 0.3:
                run, last = [(j, nxt)], j
                continue
            if nxt == expected and abs(lines[j].x0 - x0) <= size * 0.3:
                run.append((j, nxt))
                last = j
                if nxt in "Ee":
                    break
        if len(run) >= 3:
            found.update({id(lines[j]): ltr for j, ltr in run})
    return found


def _formula_like(line: Line) -> bool:
    text = line.text
    compact = text.replace(" ", "")
    if not compact or len(compact) > 160 or not any(c.isalnum() for c in compact):
        return False
    if _LABEL.match(text.lstrip()):
        return False
    tokens = re.split(r"\s+", text)
    words = [w for w in tokens if len(w) > 3 and w.isalpha()]
    if len(words) >= 5:
        return False
    plain = [w for w in tokens if len(w) > 1 and w.isalpha() and w.islower()]
    numbered = _EQ_NUMBER.match(line.spans[-1].text.strip())
    if not numbered and sum(w not in _MATH_WORDS for w in plain) >= 3:
        return False
    score = math_score(text)
    return (
        line.math >= 0.4
        or score >= 0.22
        or (line.has_scripts and score >= 0.1)
        or (
            "=" in text
            and len(words) <= 1
            and not _named_value(text)
            and any(c.isdigit() or c.isalpha() for c in compact)
        )
    )


_PAIR = re.compile(r"(\S+)\s*=\s*(\S+)")


def _named_value(text: str) -> bool:
    """A word and what it stands for, nothing else: "8 = Eight", "Size = 64"."""
    pair = _PAIR.fullmatch(text.strip())
    sides = [s.replace("-", "").replace("–", "") for s in pair.groups()] if pair else []
    return any(len(s) > 3 and s.isalpha() for s in sides)


_RELATIONS = frozenset("=→⇒⇔←↔⇌≤≥<>≈≡∼")
_LEADING_OPERATORS = frozenset("=+-−–×·÷→⇒⇔≤≥<>≈≡∼,")


def _new_equation(prev: Line, ln: Line, size: float) -> bool:
    """Two formula lines, one under the other: the second is an equation of its own (the next
    reaction, the next given value) when both state something and it does not pick up where
    the first stopped — no operator at the break. Limits under a sum are smaller type."""
    first, second = prev.text.strip(), ln.text.strip()
    if abs(ln.size - prev.size) > size * 0.15:
        return False
    if not any(c in _RELATIONS for c in first) or not any(c in _RELATIONS for c in second):
        return False
    return second[0] not in _LEADING_OPERATORS and first[-1] not in _LEADING_OPERATORS


def _join_lines(lines: list[Line], edges: dict[int, float] | None = None) -> str:
    """Join wrapped lines with spaces (undoing hyphenation). A break the author made on
    purpose — the next line's first word would have fitted — is kept as a newline."""
    text = ""
    prev: Line | None = None
    for ln in lines:
        t = ln.text.strip()
        if not text:
            text = t
        elif text.endswith("-") and len(text) > 1 and text[-2].isalpha() and t[:1].islower():
            text = text[:-1] + t
        elif edges and prev is not None and _hard_break(prev, ln, edges):
            text += NEWLINE + t
        else:
            text += " " + t
        prev = ln
    return text


def _hard_break(prev: Line, nxt: Line, edges: dict[int, float]) -> bool:
    room = edges.get(id(prev), prev.x1) - prev.x1
    return room > nxt.first_word_width() + max(prev.size, 4) * 0.6


def _right_edges(lines: list[Line]) -> dict[int, float]:
    """Right edge of the text column each line belongs to: the furthest any line reaching
    over it goes. Used to tell a wrapped line from one the author broke on purpose."""
    out = {}
    starts = Counter(round(ln.x0 / 2) for ln in lines)
    col_starts = sorted(k * 2.0 for k, n in starts.items() if n >= 3)
    boxes = [(ln.x0, ln.y0, ln.x1, ln.y1) for ln in lines]
    for a, (ax0, ay0, ax1, ay1) in zip(lines, boxes, strict=True):
        size = max(a.size, 4)
        edge = ax1
        beside = [x for x in col_starts if x >= ax1 - 1]
        half_width, half_height, reach = (ax1 - ax0) * 0.5, (ay1 - ay0) * 0.5, ax0 + size * 3
        for bx0, by0, bx1, by1 in boxes:
            if min(ax1, bx1) - max(ax0, bx0) > half_width and bx0 <= reach:
                edge = max(edge, bx1)
            elif bx0 >= ax1 - 1 and min(ay1, by1) - max(ay0, by0) > half_height:
                beside.append(bx0)
        if beside:
            edge = min(edge, max(a.x1, min(beside) - size))
        out[id(a)] = edge
    for i, a in enumerate(lines):
        for b in (lines[i - 1] if i else None, lines[i + 1] if i + 1 < len(lines) else None):
            if b is None or abs(b.x1 - a.x1) > 1.5:
                continue
            size = max(a.size, 4)
            near = min(abs(b.y0 - a.y1), abs(a.y0 - b.y1)) < size * 1.5
            if near and min(a.x1 - a.x0, b.x1 - b.x0) > size * 8:
                out[id(a)] = a.x1
    return out


def _gap(a: Line, b: Line) -> float | None:
    """Vertical gap between two lines of the same text (overlapping, same size), else None."""
    size = max(a.size, 4)
    overlap = min(a.x1, b.x1) - max(a.x0, b.x0)
    gap = b.y0 - a.y1
    if overlap > 0 and abs(a.size - b.size) <= size * 0.15 and -size * 0.5 < gap < size * 2.5:
        return gap
    return None


def _family(name: str) -> str:
    """'ABCDEF+TimesNewRomanPS-BoldMT' -> 'Times New Roman' (what Word calls the font)."""
    base = name.split("+")[-1]
    base = re.split(r"[-,]", base)[0]
    base = re.sub(r"(PSMT|PS|MT)$", "", base)
    base = re.sub(
        r"(Bold|Italic|Oblique|Regular|Semibold|SemiBold|Black|Light|Medium|Book)+$", "", base
    )
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base).strip()
    return spaced or name


def _runs(group: list[Line], edges: dict[int, float]) -> list[dict]:
    """Inline formatting of a paragraph: bold/italic/super/subscript runs, joined exactly like
    _join_lines joins the text (spaces, kept line breaks, undone hyphenation)."""
    runs: list[list] = []

    def add(
        text: str, bold: bool, italic: bool, script: str | None, latex: str | None = None
    ) -> None:
        if (
            latex is None
            and runs
            and runs[-1][1:] == [bold, italic, script, None]
            or latex is None
            and runs
            and runs[-1][4] is None
            and not text.strip()
        ):
            runs[-1][0] += text
        else:
            runs.append([text, bold, italic, script, latex])

    prev: Line | None = None
    for ln in group:
        if prev is not None and runs:
            last = runs[-1][0]
            first = ln.text.strip()[:1]
            if last.endswith("-") and len(last) > 1 and last[-2].isalpha() and first.islower():
                runs[-1][0] = last[:-1]
            elif _hard_break(prev, ln, edges):
                runs[-1][0] += NEWLINE
            else:
                runs[-1][0] += " "
        for k, span in enumerate(ln.spans):
            if k and runs and not span.text.lstrip().startswith(","):
                runs[-1][0] += " "
            fonts = span.fonts
            piece: list[Char] = []
            prior: Char | None = None
            for ch in [*span.chars, None]:
                fmt = None if ch is None else (fonts[ch.font].bold, fonts[ch.font].italic)
                in_fraction = sum(c.c == FRACTION_START for c in piece) > sum(
                    c.c == FRACTION_END for c in piece
                )
                if piece and (
                    ch is None
                    or (
                        not in_fraction
                        and fmt != (fonts[piece[0].font].bold, fonts[piece[0].font].italic)
                    )
                ):
                    f = fonts[piece[0].font]
                    gap = piece[0].x0 - prior.x1 if prior else 0.0
                    spaced = (piece[0].space or gap > max(span.size, 1) * WORD_GAP_EM) and (
                        piece[0].c != "," or piece[0].space == 2
                    )
                    lead = (
                        " " if spaced and runs and not runs[-1][0].endswith((" ", NEWLINE)) else ""
                    )
                    prior = piece[-1]
                    for i, (kind, text) in enumerate(_segments(piece, span.size)):
                        script = None if kind == "n" else ("super" if kind == "sup" else "sub")
                        text = (lead if i == 0 else "") + text
                        at = 0
                        for m in _FRACTION.finditer(text) if kind == "n" else ():
                            if m.start() > at:
                                before = text[at : m.start()]
                                if m.group(0).startswith(FRACTION_START) and before[-1:].isalnum():
                                    before += " "
                                add(plain_math(before), f.bold, f.italic, None)
                            frac = plain_math(m.group(0))
                            if (
                                m.group(0).endswith(FRACTION_END)
                                and text[m.end() : m.end() + 1].isalnum()
                            ):
                                frac += " "
                            bare = m.group(0).replace(FRACTION_START, "").replace(FRACTION_END, "")
                            add(
                                frac.lstrip(),
                                f.bold,
                                f.italic,
                                None,
                                _raised_latex(math_latex(latex_escape(bare)).strip()),
                            )
                            at = m.end()
                        if at < len(text):
                            add(plain_math(text[at:]), f.bold, f.italic, script)
                    piece = []
                if ch is not None:
                    piece.append(ch)
        prev = ln
    out = [
        {"text": t, "bold": b, "italic": i, "script": s, **({"latex": x} if x else {})}
        for t, b, i, s, x in runs
        if t
    ]
    if out:
        out[0]["text"] = out[0]["text"].lstrip()
        out[-1]["text"] = out[-1]["text"].rstrip()
    return out


_SUP_CHARS = {chr(v): chr(k) for k, v in SUPERSCRIPT.items()}
_SUB_CHARS = {chr(v): chr(k) for k, v in SUBSCRIPT.items()}
_RAISED = re.compile("([" + "".join(_SUP_CHARS) + "]+)|([" + "".join(_SUB_CHARS) + "]+)")


def _raised_latex(t: str) -> str:
    """An exponent kept as a raised glyph inside a fraction's LaTeX: "x²" -> "x^2"."""
    return script_style(_RAISED.sub(
        lambda m: "^{" + "".join(_SUP_CHARS[c] for c in m.group(1)) + "}" if m.group(1)
        else "_{" + "".join(_SUB_CHARS[c] for c in m.group(2)) + "}", t,
    ))  # fmt: skip


def _strip_prefix(runs: list[dict], prefix: str) -> list[dict]:
    """Remove a list marker from the start of the runs."""
    n = len(prefix)
    for r in runs:
        if n <= 0:
            break
        cut = min(n, len(r["text"]))
        r["text"], n = r["text"][cut:], n - cut
    runs = [r for r in runs if r["text"]]
    if runs:
        runs[0]["text"] = runs[0]["text"].lstrip()
    return runs


def _tracking(group: list[Line]) -> float | None:
    """Letter spacing of a "T Í T U L O": the usual gap between letters of the same word."""
    gaps = []
    for ln in group:
        for s in ln.spans:
            for a, b in zip(s.chars, s.chars[1:], strict=False):
                if not b.space:
                    gaps.append(b.x0 - a.x1)
    if len(gaps) < 4:
        return None
    gap = _median(gaps)
    size = _median(ln.size for ln in group)
    return round(gap, 1) if gap > size * 0.08 else None


def _layout_format(page: Page) -> None:
    """Alignment, indents and line spacing of each text block, against its column."""
    text_blocks = [b for b in page.blocks if b.line_boxes and b.type not in FURNITURE]
    if not text_blocks:
        return
    skip = (*FURNITURE, "figure")
    cols = columns([b.bbox for b in page.blocks if b.bbox and b.type not in skip])
    for b in text_blocks:
        left, right = area_of(b.bbox, cols)
        width = max(right - left, 1.0)
        mid = (left + right) / 2
        tol = max(3.0, width * 0.012)
        boxes = b.line_boxes
        x0s = [x0 for x0, _, _, _ in boxes]
        x1s = [x1 for _, _, x1, _ in boxes]
        centred = all(abs((a + c) / 2 - mid) <= tol * 1.5 for a, c in zip(x0s, x1s, strict=True))
        if (
            len(boxes) >= 2
            and all(abs(e - right) <= tol for e in x1s[:-1])
            and min(x0s) <= left + tol
        ):
            b.align = "justify"
        elif centred and min(x0s) > left + width * 0.05:
            b.align = "center"
        elif all(abs(e - right) <= tol for e in x1s) and min(x0s) > left + width * 0.3:
            b.align = "right"
        else:
            b.align = "left"
        if b.align in ("left", "justify"):
            base = min(x0s[1:]) if len(boxes) > 1 else x0s[0]
            if base - left > tol:
                b.indent = round(base - left, 1)
            if len(boxes) > 1 and abs(x0s[0] - base) > tol:
                b.first_line = round(x0s[0] - base, 1)
        if len(boxes) >= 2 and b.pt:
            pitch = _median(boxes[k + 1][3] - boxes[k][3] for k in range(len(boxes) - 1))
            multiple = pitch / (b.pt * 1.15)
            if multiple > 1.2:
                b.line_spacing = round(multiple, 2)
            if b.pt * 0.9 <= pitch <= b.pt * 3:
                b.leading = round(pitch, 1)


def _same_leading(gap: float, size: float, group: list[Line], lines: list[Line], idx: int) -> bool:
    """Is this gap a line break inside a paragraph? Either it's small, or it equals the
    spacing of the neighbouring lines (1.5- and double-spaced documents)."""
    if gap <= -size * 0.5:
        return False
    if gap <= size * PARA_GAP_EM:
        return True
    if gap > size * 1.6:
        return False
    near = []
    if len(group) >= 2:
        near.append(_gap(group[-2], group[-1]))
    if idx + 1 < len(lines):
        near.append(_gap(lines[idx], lines[idx + 1]))
    return any(g is not None and abs(g - gap) <= max(1.5, gap * 0.2) for g in near)


def _fonts_used(group: list[Line]) -> list[tuple[FontInfo, int]]:
    """Each font of these lines with how many glyphs it sets, in order of first use."""
    counts: dict[int, list] = {}
    for ln in group:
        for s in ln.spans:
            for i, n in Counter(c.font for c in s.chars).items():
                entry = counts.setdefault(id(s.fonts[i]), [s.fonts[i], 0])
                entry[1] += n
    return [(f, n) for f, n in counts.values()]


def lines_to_blocks(
    lines: list[Line], body: float, edges: dict[int, float] | None = None
) -> list[Block]:
    """`edges`: the right edges of the page's lines (`_right_edges`), when the lines are a
    part of a column cut by a figure or a heading: the column's other lines count too."""
    blocks: list[Block] = []
    group: list[Line] = []
    kind = "paragraph"
    if edges is None:
        edges = _right_edges(lines) if len(lines) > 1 else {}
    options = _lettered_options(lines) if len(lines) >= 3 else {}

    def flush():
        nonlocal group, kind
        if not group:
            return
        x0 = min(ln.x0 for ln in group)
        y0 = min(ln.y0 for ln in group)
        x1 = max(ln.x1 for ln in group)
        y1 = max(ln.y1 for ln in group)
        size = _median(ln.size for ln in group)
        bold = all(ln.bold for ln in group)
        if kind == "code":
            text = "\n".join(_indent(ln, x0, size) + ln.text for ln in group)
            b = Block("code", (x0, y0, x1, y1), text=text)
        elif kind == "formula":
            segs: list[tuple[str, str]] = []
            number = None
            for ln in group:
                spans = list(ln.spans)
                if len(spans) > 1 and _EQ_NUMBER.match(spans[-1].text.strip()):
                    number = spans.pop().text.strip()
                if segs:
                    segs.append(("n", " "))
                segs += Line(spans).segments
            b = Block(
                "formula",
                (x0, y0, x1, y1),
                text=segments_text(segs).strip(),
                latex=segments_latex(segs),
                number=number,
            )
        else:
            text = _join_lines(group, edges)
            b = Block(kind, (x0, y0, x1, y1), text=text)
            looks = {(f.bold, f.italic) for f, _ in _fonts_used(group)}
            stacked = any(FRACTION_SLASH in t for ln in group for _, t in ln.segments)
            plain = looks == {(False, False)} and not any(ln.has_scripts for ln in group)
            runs = [] if plain and not stacked else _runs(group, edges)
            if kind == "list_item":
                b.marker = _is_list_start(text) or options.get(id(group[0]))
                b.text = text.lstrip()[len(b.marker) :].strip() if b.marker else text
                if b.marker and runs:
                    runs = _strip_prefix(runs, b.marker)
            if len(runs) > 1 or (
                runs
                and (
                    runs[0]["bold"] or runs[0]["italic"] or runs[0]["script"] or "latex" in runs[0]
                )
            ):
                b.runs = runs
            b.line_boxes = [(ln.x0, ln.y0, ln.x1, ln.y1) for ln in group]
        glyph_fonts = _fonts_used(group)
        pts = [f.pt for f, n in glyph_fonts if f.pt for _ in range(n)]
        if pts:
            b.pt = round(_median(pts), 1)
        b.tracking = _tracking(group)
        families: Counter = Counter()
        for f, n in glyph_fonts:
            if f.name:
                families[f.name] += n
        if families:
            b.font = _family(families.most_common(1)[0][0])
        b.font_size, b.bold, b.lines = size, bold, len(group)
        blocks.append(b)
        group = []
        kind = "paragraph"

    for idx, ln in enumerate(lines):
        text = ln.text
        if not text.strip():
            continue
        this_kind = "paragraph"
        if ln.mono and len(text) > 1:
            this_kind = "code"
        elif _is_list_start(text) or id(ln) in options:
            this_kind = "list_item"
        elif _formula_like(ln):
            this_kind = "formula"
        if group:
            prev = group[-1]
            size = max(prev.size, 4)
            gap = ln.y0 - prev.y1
            overlap = min(prev.x1, ln.x1) - max(prev.x0, ln.x0)
            same_style = abs(ln.size - prev.size) <= size * 0.15 and ln.bold == prev.bold
            continues = _same_leading(gap, size, group, lines, idx) and overlap > 0 and same_style
            if kind == "code":
                continues = this_kind == "code" and gap <= size * 1.2 and overlap > -size
            elif kind == "formula":
                continues = (
                    this_kind == "formula"
                    and gap <= size * 0.9
                    and not _new_equation(prev, ln, size)
                )
            elif this_kind in ("list_item", "formula", "code"):
                continues = False
            elif kind == "list_item":
                first = group[0]
                indent_ok = ln.x0 >= first.x0 + size * 0.3
                edge = edges.get(id(prev), max(g.x1 for g in group))
                wrapped = ln.x0 >= first.x0 - 2 and prev.x1 >= edge - size * 2
                after_item = len(group) == 1 and blocks and blocks[-1].type == "list_item"
                above = None
                if after_item and idx >= 2 and lines[idx - 1] is prev:
                    above = _gap(lines[idx - 2], prev)
                apart = (
                    above is not None
                    and gap > size * PARA_GAP_EM
                    and gap - above > max(1.5, gap * 0.2)
                )
                continues = (
                    continues
                    and (indent_ok or wrapped)
                    and not apart
                    and not _hard_break(prev, ln, edges)
                    and not (group[0].italic and not ln.italic)
                )
            else:
                text_so_far = prev.text.rstrip()
                short_prev = prev.x1 < max(g.x1 for g in group) - size * 2.5
                if short_prev and text_so_far[-1:] in ".:!?":
                    continues = False
                if ln.x0 > prev.x0 + size * 0.9 and len(group) >= 1 and not short_prev:
                    continues = False
            if not continues:
                flush()
        if not group:
            kind = this_kind
        group.append(ln)
    flush()
    return blocks


def _indent(ln: Line, x0: float, size: float) -> str:
    return " " * max(0, round((ln.x0 - x0) / max(size * 0.6, 1)))


@dataclass
class PageResult:
    page: Page
    sizes: Counter
    chars: int
    map_errors: int


def analyze_page(pdf: pdfium.PdfDocument, index: int, opts: LayoutOptions) -> PageResult:
    page = pdf[index]
    try:
        crop = page.get_bbox()
        width, height = crop[2] - crop[0], crop[3] - crop[1]
        producer = pdf.get_metadata_value("Producer") or ""
        chars, rotated, fonts, map_errors = read_chars(page, crop, is_tex_producer(producer))
        chars = _readable(chars, fonts, width, height)
        rotated = _readable(rotated, fonts, width, height)
        chars = _vector_arrows(chars)
        _accented_capitals(chars)
        g = read_graphics(page, crop, width, height)
        if len(g.hrules) + len(g.vrules) > MAX_RULES:
            g.hrules, g.vrules = [], []  # the hatching of a plan, not tables: minutes to read
        if any(f.white for f in fonts):
            chars, rotated = _visible(page, chars + rotated, fonts, g, width, height, rotated)
        page_gaps: list = []
        chars = _typeset_math(chars, g)
        spans = build_spans(chars, fonts, page_gaps) if chars else []
        stamps, rotated = _stamps(rotated, fonts, width, height)
        rot_spans = [Span(grp, fonts) for grp in _group_rotated(rotated)]
        sizes: Counter = Counter(round(c.size * 2) / 2 for c in chars)
        body = sizes.most_common(1)[0][0] if sizes else 10.0
        labels, spans = _margin_question_labels(spans, body, width)

        charts = chart_regions(g, width, height)
        charts += _schematic_bars(g, spans, width * height)
        charts += _option_drawings(g, spans)
        tables: list[Block] = []
        if opts.detect_tables:
            tables, spans = detect_ruled_tables(spans, without_rules_in(g, charts))
        figures, spans = detect_figures(g, spans + rot_spans, tables, width, height, charts, body)
        lone, spans = _lone_question_labels(spans, body)
        labels += lone

        atoms = [Atom("span", s.x0, s.y0, s.x1, s.y1, span=s) for s in spans]
        atoms += [Atom(b.type, *b.bbox, block=b) for b in tables + figures]
        atoms += labels
        text_gaps = page_gaps if len(page_gaps) <= 2 else []
        bands = reading_order(
            atoms, max(GUTTER_MIN, body * 0.8), text_gaps, _prose_gutters(spans, text_gaps)
        )

        blocks: list[Block] = []
        pending: list[Line] = []
        band_lines = [
            Line(spans_in) if (spans_in := [a.span for a in band if a.span]) else None
            for band in bands
        ]
        edges = _right_edges([ln for ln in band_lines if ln])
        i = 0
        while i < len(bands):
            band = bands[i]
            if len(band) == 1 and band[0].kind != "span":
                blocks += lines_to_blocks(pending, body, edges)
                pending = []
                blocks.append(band[0].block)
                i += 1
                continue
            if opts.detect_tables and len(band) >= 2:
                table, j = unruled_table(bands, i, body)
                if table is not None:
                    blocks += lines_to_blocks(pending, body, edges)
                    pending = []
                    blocks += _option_grid(table) or [table]
                    i = j
                    continue
            for a in band:
                if a.kind != "span":
                    blocks += lines_to_blocks(pending, body, edges)
                    pending = []
                    blocks.append(a.block)
            if band_lines[i]:
                pending.append(band_lines[i])
            i += 1
        blocks += lines_to_blocks(pending, body, edges)
        _letters_before_figures(blocks)
        _option_figures(blocks)
        _option_formulas(blocks)
        if not opts.detect_formulas:
            for b in blocks:
                if b.type == "formula":
                    b.type = "paragraph"

        blocks += stamps
        result = Page(index + 1, width, height, blocks)
        result.scanned = not chars and any(_area(b) > width * height * 0.5 for b in g.images)
        if opts.images:
            _attach_images(page, result, opts)
        return PageResult(result, sizes, len(chars), map_errors)
    finally:
        page.close()


_SCRIPT_LETTER = re.compile(r"[_^]\{?([A-E])\}?\s+(?=\S)")


def _option_formulas(blocks: list[Block]) -> None:
    """An option that is a formula: its letter, set smaller and lower than the formula's
    fraction, was read as a subscript with no base ("_A d(Q) = 1/4 d(R)"). Nothing starts
    a formula with an index: the letter is the option's marker."""
    for b in blocks:
        if b.type != "formula" or b.marker:
            continue
        m = _SCRIPT_LETTER.match(b.text or "")
        if m:
            b.marker = m.group(1)
            b.text = b.text[m.end() :]
            if b.latex:
                b.latex = _SCRIPT_LETTER.sub("", b.latex, count=1)
    changed = True
    while changed:
        changed = False
        for n, b in enumerate(blocks):
            m = _BARE_OPTION.match(b.text or "") if b.type == "formula" and not b.marker else None
            if not m:
                continue
            near = {x.marker for x in blocks[max(0, n - 3) : n + 4] if x is not b}
            letter = m.group(1)
            if {chr(ord(letter) - 1), chr(ord(letter) + 1)} & near:
                b.marker, b.text = letter, b.text[m.end() :]
                if b.latex and b.latex.startswith(letter + " "):
                    b.latex = b.latex[2:]
                changed = True


_BARE_OPTION = re.compile(r"([A-E]) (?=\S)")


def _letters_before_figures(blocks: list[Block]) -> None:
    """An option that is a drawing ("A" set at the middle of its left side, or level with its
    top) is read from the top of the drawing, so the letter came out after it: put it first."""
    for i in range(len(blocks) - 1):
        f, b = blocks[i], blocks[i + 1]
        if (
            f.type == "figure"
            and f.bbox
            and b.bbox
            and (
                re.fullmatch(r"[A-E]", (b.text or "").strip())
                or (
                    b.type == "list_item"
                    and not (b.text or "").strip()
                    and re.fullmatch(r"\(?[A-Ea-e][).]?", (b.marker or "").strip())
                )
            )
            and b.bbox[2] <= f.bbox[0] + 2
            and f.bbox[1] - (b.bbox[3] - b.bbox[1]) <= (b.bbox[1] + b.bbox[3]) / 2 <= f.bbox[3]
        ):
            blocks[i], blocks[i + 1] = b, f


def _mark_pieces(b: Block) -> list[Block] | None:
    """A block that is only option marks ("(A)", or "(A) (D)": the marks of two pictures on
    one row, read as one line) as one block per mark, each where its mark stands."""
    if not b.bbox or b.type not in ("list_item", "paragraph"):
        return None
    words = f"{b.marker or ''} {b.text or ''}".split()
    if not 1 <= len(words) <= 2 or not all(_option_letter(w) for w in words):
        return None
    if len(words) == 1:
        return [b]
    x0, y0, x1, y1 = b.bbox
    w = (y1 - y0) * 0.6

    def piece(word, box):
        if re.fullmatch(r"[A-E]", word):  # a bare letter reads as text, "(A)" as a marker
            return replace(b, type="paragraph", marker=None, text=word, runs=None, bbox=box)
        return replace(b, type="list_item", marker=word, text="", runs=None, bbox=box)

    return [
        piece(words[0], (x0, y0, x0 + w * len(words[0]), y1)),
        piece(words[1], (x1 - w * len(words[1]), y0, x1, y1)),
    ]


def _option_figures(blocks: list[Block]) -> None:
    """Options that are pictures in a grid ("(A)" by the first photo, "(D)" by the one to
    its right, same row): each mark goes with the picture just right of it, and the options
    are read A to E."""
    i = 0
    while i < len(blocks):
        j, marks, figs = i, [], []
        while j < len(blocks):
            b = blocks[j]
            pieces = None if b.type == "figure" else _mark_pieces(b)
            if b.type == "figure" and b.bbox:
                figs.append(b)
            elif pieces:
                marks += pieces
            else:
                break
            j += 1
        if len(marks) >= 2 and len(figs) == len(marks):
            pairs, free = [], list(figs)
            for m in marks:
                h, cy = m.bbox[3] - m.bbox[1], (m.bbox[1] + m.bbox[3]) / 2
                near = [
                    f
                    for f in free
                    if -2 <= f.bbox[0] - m.bbox[2] < 25 and f.bbox[1] - h <= cy <= f.bbox[3]
                ]
                if not near:
                    break
                f = min(near, key=lambda f: f.bbox[0] - m.bbox[2])
                free.remove(f)
                pairs.append((_option_letter(m.marker or m.text), m, f))
            letters = "".join(sorted(p[0] for p in pairs))
            if not free and letters in "ABCDE":
                pairs.sort(key=lambda p: p[0])
                blocks[i:j] = [x for _, m, f in pairs for x in (m, f)]
        i = max(j, i + 1)


def _visible(page, chars, fonts, g, width, height, rotated_list):
    """Drop white text on white paper — generators use it to align things ("Situação do
    vínculo: (X)" repeated in white before each option). Kept: white on a coloured cell, and
    a white glyph that PDFium merged with an identical visible glyph drawn on top of it
    (it drops such duplicates as "fake bold") — detected by ink in the rendered page where
    no other visible glyph is."""
    from PIL import ImageDraw

    under = g.fills + g.images
    hidden = [
        c
        for c in chars
        if fonts[c.font].white
        and not any(b[0] <= c.cx <= b[2] and b[1] <= c.cy <= b[3] for b in under)
    ]
    if not hidden:
        return [c for c in chars if c not in rotated_list], rotated_list
    scale = 2.0
    img = page.render(scale=scale, rotation=0, grayscale=True).to_pil().convert("L")
    draw = ImageDraw.Draw(img)
    for c in chars:
        if c not in hidden:
            draw.rectangle([c.x0 * scale, c.y0 * scale, c.x1 * scale, c.y1 * scale], fill=255)
    drop = set()
    for c in hidden:
        w, h = c.x1 - c.x0, c.y1 - c.y0
        box = (
            int((c.x0 + w * 0.15) * scale),
            int((c.y0 + h * 0.2) * scale),
            int((c.x1 - w * 0.15) * scale) + 1,
            int((c.y1 - h * 0.2) * scale) + 1,
        )
        hist = img.crop(box).histogram()
        total = sum(hist) or 1
        if sum(hist[:128]) / total < 0.04:
            drop.add(id(c))
    rot_ids = {id(c) for c in rotated_list}
    kept = [c for c in chars if id(c) not in drop]
    return [c for c in kept if id(c) not in rot_ids], [c for c in kept if id(c) in rot_ids]


STAMP_MARGIN = 0.12
STAMP_SPAN = 0.25


def _stamps(
    chars: list[Char], fonts: list[FontInfo], width: float, height: float
) -> tuple[list[Block], list[Char]]:
    """Text stamped over the finished page: the signature line that runs up a side margin
    ("Assinado por 1 pessoa: …") and the slanted watermark across the page ("DOCUMENTO
    ASSINADO DIGITALMENTE"). It is no part of the text it lies on, so it is kept as furniture
    instead of being read into the lines it crosses. -> (blocks, the other rotated glyphs)"""
    stamped: list[list[Char]] = []
    slanted = [c for c in chars if fonts[c.font].skew]
    for group in _group_rotated(slanted):
        w = max(c.x1 for c in group) - min(c.x0 for c in group)
        h = max(c.y1 for c in group) - min(c.y0 for c in group)
        if w > width * STAMP_SPAN and h > height * STAMP_SPAN:
            stamped.append(group)
    upright = [c for c in chars if not fonts[c.font].skew]
    for side in (
        [c for c in upright if c.x1 <= width * STAMP_MARGIN],
        [c for c in upright if c.x0 >= width * (1 - STAMP_MARGIN)],
    ):
        if side and max(c.y1 for c in side) - min(c.y0 for c in side) > height * STAMP_SPAN:
            stamped.append(side)
    taken = {id(c) for group in stamped for c in group}
    blocks = []
    for group in stamped:
        s = Span(group, fonts)
        blocks.append(Block("footer", (s.x0, s.y0, s.x1, s.y1), text=s.text))
    return blocks, [c for c in chars if id(c) not in taken]


def _group_rotated(chars: list[Char]) -> list[list[Char]]:
    groups: list[list[Char]] = []
    for ch in chars:
        if groups:
            last = groups[-1][-1]
            d = max(ch.size, ch.x1 - ch.x0) * 3
            if abs(ch.cx - last.cx) < d and abs(ch.cy - last.cy) < d:
                groups[-1].append(ch)
                continue
        groups.append([ch])
    return groups


def _attach_images(page: pdfium.PdfPage, result: Page, opts: LayoutOptions) -> None:
    wanted = {"figure"}
    if opts.table_images:
        wanted.add("table")
    if opts.formula_images:
        wanted.add("formula")
    targets = [b for b in result.blocks if b.type in wanted and b.bbox]
    if not targets:
        return
    scale = opts.image_scale
    W, H = result.width, result.height
    counters: Counter = Counter()
    for b in targets:
        pad = 3
        x0, y0 = max(0.0, b.bbox[0] - pad), max(0.0, b.bbox[1] - pad)
        x1, y1 = min(W, b.bbox[2] + pad), min(H, b.bbox[3] + pad)
        if (x1 - x0) * scale < 4 or (y1 - y0) * scale < 4:
            continue
        bitmap = page.render(scale=scale, rotation=0, crop=(x0, H - y1, W - x1, y0))
        img = bitmap.to_pil()
        bitmap.close()
        buf = io.BytesIO()
        img.save(buf, format="PNG", compress_level=6)
        counters[b.type] += 1
        name = f"p{result.number}-{b.type}-{counters[b.type]}.png"
        b.image = ImageData(name, "image/png", img.width, img.height, buf.getvalue())


def analyze_pages(
    source, password: str | None, indices: list[int], opts: LayoutOptions
) -> list[PageResult]:
    """Top-level (picklable) entry point: analyse some pages of a document."""
    pdf = pdfium.PdfDocument(source, password=password)
    try:
        return [analyze_page(pdf, i, opts) for i in indices]
    finally:
        pdf.close()


def _signature(text: str) -> str:
    return re.sub(r"\d+", "#", " ".join(strip_accents_lower(text).split()))


def finalize(results: list[PageResult], heading_hints: dict[str, int] | None = None) -> list[Page]:
    pages = [r.page for r in results]
    total: Counter = Counter()
    for r in results:
        total.update(r.sizes)
    body = total.most_common(1)[0][0] if total else 10.0

    _mark_furniture(pages)
    _mark_back_cover(pages)
    _normalize_sizes(pages, body)
    _question_numbers(pages)
    _classify_headings(pages, body, heading_hints or {})
    _merge_heading_lines(pages, body)
    _join_option_tails(pages)
    for p in pages:
        _isolate_question_labels(p)
        _split_option_pairs(p)
        _letter_figures(p)
        _absorb_formula_bits(p)
        _compose_figures(p, body)
        _link_captions(p)
        _layout_format(p)
        for n, b in enumerate(p.blocks):
            b.order = n
            b.id = f"p{p.number}-b{n}"
    return pages


def _join_option_tails(pages: list[Page]) -> None:
    """An option cut by the end of a column or page ("(D) … reinventa a tradição da literatura"
    / "regionalista do Brasil, …"): the lower-case rest is the same option, not a paragraph.
    What came from another page is noted in `continues`, so it can still be cited there."""
    prev: Block | None = None
    prev_page: Page | None = None
    for p in pages:
        keep: list[Block] = []
        for b in p.blocks:
            if b.type in FURNITURE:
                keep.append(b)
                continue
            t = (b.text or "").strip()
            if (
                prev is not None
                and prev.type == "list_item"
                and b.type == "paragraph"
                and t[:1].islower()
                and not (prev.text or "").rstrip().endswith((".", "!", "?", ":", ";"))
                and (
                    prev.bbox is None
                    or b.bbox is None
                    or b.bbox[1] < prev.bbox[1]
                    or p is not prev_page
                )
                and p.number - prev_page.number <= 1
            ):
                before = (prev.text or "").rstrip()
                prev.text = before + " " + t
                if p is not prev_page:
                    box = [round(v, 2) for v in b.bbox] if b.bbox else None
                    prev.continues = [
                        *(prev.continues or []),
                        {"page": p.number, "bbox": box, "text": t},
                    ]
                if prev.runs or b.runs:
                    prev.runs = [
                        *(
                            prev.runs
                            or [{"text": before, "bold": False, "italic": False, "script": None}]
                        ),
                        {"text": " ", "bold": False, "italic": False, "script": None},
                        *(b.runs or [{"text": t, "bold": False, "italic": False, "script": None}]),
                    ]
                continue
            keep.append(b)
            prev, prev_page = b, p
        p.blocks = keep


_QUESTION_WORD = re.compile(r"quest[ãa]o", re.I)
_LABEL_NUMBER = re.compile(r"\d{1,3}")


def _word_first(s: Span, body: float) -> list[Span]:
    """ "QUESTÃO" read with the line of text it stands beside, across a wide gap or set
    smaller than it: apart."""
    cs = s.chars
    for n in (7, 8):
        head = unicodedata.normalize("NFC", "".join(c.c for c in cs[:n]))
        if (
            _QUESTION_WORD.fullmatch(head)
            and len(cs) > n
            and (
                cs[n].x0 - cs[n - 1].x1 > body * 0.8
                or (cs[n].x0 - cs[n - 1].x1 > body * 0.4 and cs[0].size < cs[n].size * 0.9)
            )
        ):
            return [Span(cs[:n], s.fonts), Span(cs[n:], s.fonts)]
    return [s]


def _interleaved(s: Span, body: float) -> list[Span]:
    """The word and the number read as one span, the word as exponents of the number
    ("1^(QU)8^(ESTÃO)"): apart, the word in its letters and the number in its digits."""
    digits = [c for c in s.chars if c.c.isdigit() and c.size >= body * 1.8]
    letters = [c for c in s.chars if c not in digits]
    if not 1 <= len(digits) <= 3 or not letters:
        return [s]
    word = unicodedata.normalize("NFC", "".join(c.c for c in sorted(letters, key=lambda c: c.x0)))
    if not _QUESTION_WORD.fullmatch(word):
        return [s]
    return [Span(sorted(letters, key=lambda c: c.x0), s.fonts), Span(digits, s.fonts)]


def _big_digits(s: Span, body: float) -> int:
    """How many characters at the start of the span are digits set large (1 to 3)."""
    k = 0
    while k < len(s.chars) and s.chars[k].c.isdigit() and s.chars[k].size >= body * 1.8:
        k += 1
    return k if k <= 3 else 0


def _margin_question_labels(
    spans: list[Span], body: float, width: float
) -> tuple[list[Atom], list[Span]]:
    """UERJ prints "QUESTÃO" over a large number ("45", four lines tall) in a column of its
    own, left of the question: read on the lines of the text, the word opened the first line
    and the number the second ("**QUESTÃO** O iodo-131…", "45 o estudo…"), or the number
    was read with the text ("04 A obra de arte"). The pair is one heading, set on the first
    line of the question; for the reading order it spans that line, or the narrow column of
    labels would be read as a column of the page. A pair set beyond the edge of the page
    (the next page's label, left on this one outside its box) is not printed: dropped."""
    if not any(_QUESTION_WORD.search(s.text) for s in spans):
        return [], spans
    spans = [piece for s in spans for piece in _interleaved(s, body)]
    spans = [piece for s in spans for piece in _word_first(s, body)]
    words = [s for s in spans if _QUESTION_WORD.fullmatch(s.text.strip())]
    taken: set[int] = set()
    labels: list[Atom] = []
    for word in words:
        number = next(
            (
                s
                for s in spans
                if id(s) not in taken
                and s is not word
                and _big_digits(s, body)
                and min(s.chars[0].x1, word.x1) - max(s.x0, word.x0) > 0
                and word.y0 - 2 <= s.y0 <= word.y1 + s.size
            ),
            None,
        )
        if number is None:
            continue
        k = _big_digits(number, body)
        if k < len(number.chars):
            rest = Span(number.chars[k:], number.fonts)
            spans[spans.index(number)] = number = Span(number.chars[:k], number.fonts)
            spans.append(rest)
        x0, x1 = min(word.x0, number.x0), max(word.x1, number.x1)
        beside = [
            s
            for s in spans
            if s is not word
            and s is not number
            and s.x0 >= x1
            and s.y0 < word.y1
            and s.y1 > word.y0
        ]
        taken |= {id(word), id(number)}
        if x0 >= width or x1 <= 0:
            continue
        label = Block(
            "heading", (x0, word.y0, x1, word.y1), text=f"QUESTÃO {number.text.strip()}", level=2
        )
        right = max((t.x1 for t in beside), default=x1)
        labels.append(Atom("heading", x0, word.y0, right, word.y1, block=label))
    return labels, [s for s in spans if id(s) not in taken]


_LONE_LABEL = re.compile(r"quest\s?[ãa]o\s*\d{1,3}", re.I)


def _lone_question_labels(spans: list[Span], body: float) -> tuple[list[Atom], list[Span]]:
    """ "Questão 07" set in bold on a line of its own, over the first line of the question
    (ENEM 2019): a heading. Read as one block with the text below, the label was lost in
    it ("Questão 07 Um amor desse"). For the reading order it spans the line below, or the
    narrow label would be read between the lines of the column beside it."""
    labels: list[Atom] = []
    taken: set[int] = set()
    for s in spans:
        if not _LONE_LABEL.fullmatch(s.text.strip()) or not (s.bold or s.size > body * 1.1):
            continue
        if any(
            t is not s
            and t.y0 < s.y1
            and t.y1 > s.y0
            and _box_gap(t, (s.x0, s.y0, s.x1, s.y1)) < body * 2
            for t in spans
        ):
            continue
        below = [t for t in spans if 0 <= t.y0 - s.y1 < body * 1.5 and t.x0 < s.x1 and t.x1 > s.x0]
        right = max([s.x1] + [t.x1 for t in below])
        label = Block("heading", (s.x0, s.y0, s.x1, s.y1), text=s.text.strip(), level=2)
        labels.append(Atom("heading", s.x0, s.y0, right, s.y1, block=label))
        taken.add(id(s))
    return labels, [s for s in spans if id(s) not in taken]


_GLUED_LABEL = re.compile(r"^((?:[A-Z]\s+){1,4})((?:QUEST[ÃA]O|Quest[ãa]o)\s+\d{1,3})$")


def _isolate_question_labels(p: Page) -> None:
    """ "A M B QUESTÃO 53": the letters of a drawing beside the heading, read on its line."""
    out: list[Block] = []
    for b in p.blocks:
        m = _GLUED_LABEL.match(b.text.strip()) if b.type in ("heading", "paragraph") else None
        if m:
            out.append(Block("paragraph", b.bbox, text=m.group(1).strip()))
            b.text, b.runs = m.group(2), None
        stacked = _LABEL_OVER_TITLE.match(b.text) if b.type == "heading" else None
        if stacked and b.bbox:
            x0, y0, x1, y1 = b.bbox
            boxes = b.line_boxes or []
            cut = boxes[0][3] if len(boxes) > 1 else (y0 + y1) / 2
            label = Block(
                "heading", (x0, y0, x1, cut), text=stacked.group(1).strip(), level=b.level
            )
            label.bold, label.font_size, label.pt, label.font = b.bold, b.font_size, b.pt, b.font
            out.append(label)
            b.text, b.runs, b.bbox = stacked.group(2).strip(), None, (x0, cut, x1, y1)
            b.line_boxes = boxes[1:] or None
            b.lines = max(1, (b.lines or 1) - 1)
        out.append(b)
    p.blocks = out


_LABEL_OVER_TITLE = re.compile(r"\s*((?:QUEST[ÃA]O|Quest[ãa]o)\s+\d{1,3})\s*\n(.+)", re.S)


_OPTION_PAIR = re.compile(r"^(.*?\S)\s+\(?([a-eA-E])\)\s+(\S.*)$")


def _split_option_pairs(p: Page) -> None:
    """Options set two to a line ("a) −2.   c) −4." over "b) −3.   d) −5."): one item each, in
    the order of their letters."""
    out: list[Block] = []
    k = 0
    blocks = p.blocks
    while k < len(blocks):
        if blocks[k].type != "list_item":
            out.append(blocks[k])
            k += 1
            continue
        run = []
        while k < len(blocks) and blocks[k].type == "list_item":
            run.append(blocks[k])
            k += 1
        items: list[tuple[str, Block]] = []
        split = False
        for b in run:
            first = re.fullmatch(r"\(?([a-eA-E])[).]", (b.marker or "").strip())
            m = _OPTION_PAIR.match(b.text) if first else None
            same = (
                bool(m)
                and m.group(2).islower() == first.group(1).islower()
                and (
                    (b.marker or "").strip().startswith("(")
                    == m.group(0)[m.start(2) - 1 : m.start(2)].endswith("(")
                )
            )
            if first and m and same and ord(m.group(2).lower()) - ord(first.group(1).lower()) >= 2:
                paren = (b.marker or "").startswith("(")
                second = Block(
                    "list_item", b.bbox, text=m.group(3),
                    marker=f"({m.group(2)})" if paren else f"{m.group(2)})",
                )  # fmt: skip
                halves = _split_runs(b.runs, b.text, m.end(1), m.start(3)) if b.runs else None
                b.text, b.runs = m.group(1), None
                if halves:
                    b.runs, second.runs = halves
                items += [(first.group(1).lower(), b), (m.group(2).lower(), second)]
                split = True
            else:
                items.append((first.group(1).lower() if first else "", b))
        letters = [x for x, _ in items]
        if split and all(letters) and sorted(letters) == list("abcde"[: len(letters)]):
            items.sort(key=lambda t: t[0])
        out += [b for _, b in items]
    p.blocks = out


def _letter_figures(p: Page) -> None:
    """Options drawn in a grid, the letters at the left of each picture and set as one line
    across the grid ("A D" over "B E"): each letter goes right before its picture, in letter
    order."""
    figs = [b for b in p.blocks if b.type == "figure" and b.bbox]
    if len(figs) < 3:
        return
    pairs: dict[str, Block] = {}
    used: list[Block] = []
    for b in p.blocks:
        tokens = (b.text or "").split()
        if b.type not in ("paragraph", "list_item") or not b.bbox or b.marker or not tokens:
            continue
        if not all(re.fullmatch(r"[A-E]", t) for t in tokens):
            continue
        yc = (b.bbox[1] + b.bbox[3]) / 2
        near = sorted(
            (
                f
                for f in figs
                if b.bbox[0] < f.bbox[0] <= b.bbox[2] + 30 and f.bbox[1] <= yc <= f.bbox[3]
            ),
            key=lambda f: f.bbox[0],
        )
        if len(near) != len(tokens) or any(t in pairs for t in tokens):
            continue
        pairs.update(zip(tokens, near, strict=True))
        used.append(b)
    figures = list(pairs.values())
    if (
        len(pairs) < 3
        or len(set(map(id, figures))) < len(figures)
        or "".join(sorted(pairs)) != "ABCDE"[: len(pairs)]
    ):
        return
    if all(len((b.text or "").split()) == 1 for b in used):
        return
    gone = {id(b) for b in used + figures}
    at = min(n for n, b in enumerate(p.blocks) if id(b) in gone)
    seq: list[Block] = []
    for letter in sorted(pairs):
        f = pairs[letter]
        yc = (f.bbox[1] + f.bbox[3]) / 2
        seq += [Block("paragraph", (f.bbox[0] - 12, yc - 5, f.bbox[0] - 2, yc + 5), text=letter), f]
    rest = [b for b in p.blocks if id(b) not in gone]
    p.blocks = rest[:at] + seq + rest[at:]


def _split_runs(runs: list[dict], text: str, end: int, start: int):
    """The runs of `text` cut in two: [0, end) and [start, …). None when they do not spell
    the text, or a cut falls inside a run that is one piece of math."""
    if "".join(r["text"] for r in runs) != text:
        return None
    left: list[dict] = []
    right: list[dict] = []
    at = 0
    for r in runs:
        a, b = at, at + len(r["text"])
        at = b
        for lo, hi, out in ((0, end, left), (start, len(text), right)):
            x, y = max(a, lo), min(b, hi)
            if x >= y:
                continue
            if (
                (x, y) != (a, b)
                and "latex" in r
                and r["text"][x - a : y - a].strip() != r["text"].strip()
            ):
                return None
            out.append({**r, "text": r["text"][x - a : y - a]})
    if not left or not right:
        return None
    left[-1]["text"] = left[-1]["text"].rstrip()
    right[0]["text"] = right[0]["text"].lstrip()
    return [r for r in left if r["text"]], [r for r in right if r["text"]]


_BARE_NUMBER = re.compile(r"\s*[0-9]{1,4}\s*")


def _question_numbers(pages: list[Page]) -> None:
    """Questions numbered by a bare bold number over them ("01", "02"… in a box) — headings,
    once the numbers run in order through the document. (A lone bold number is otherwise an
    axis tick or a value: those do not count up.)"""
    found = [
        b
        for p in pages
        for b in p.blocks
        if b.type == "paragraph" and b.bold and re.fullmatch(r"[0-9]{1,3}", b.text.strip())
    ]
    run: list[Block] = []
    best: list[Block] = []
    for b in found:
        n = int(b.text)
        if run and 0 < n - int(run[-1].text) <= 4:
            run.append(b)
        else:
            run = [b]
        if len(run) > len(best):
            best = list(run)
    if len(best) >= 5:
        for b in best:
            b.type, b.level = "heading", 2


def _furniture_key(b: Block) -> str:
    if b.type == "figure":
        x0, y0, x1, y1 = b.bbox
        return f"fig:{round(x0 / 6)},{round(y0 / 6)},{round((x1 - x0) / 6)},{round((y1 - y0) / 6)}"
    return re.sub(r"^([#•·|–—-]\s*)+|(\s*[#•·|–—-])+$", "", _signature(b.text))


def _running_numbers(by_page: dict[int, tuple[int, ...]]) -> bool:
    """Could these be the numbers of a running head? Its numbers stay put ("VOL. 12") or
    follow the page ("Página 3 de 32", "8836 IEEE…"). Numbers that do neither — "QUESTÃO 117"
    on one page, "QUESTÃO 131" on another — are headings of the content."""
    if len(by_page) < 2 or not any(by_page.values()):
        return True
    fixed = Counter(next(iter(by_page.values())))
    for nums in by_page.values():
        fixed &= Counter(nums)
    offsets = set()
    for page, nums in by_page.items():
        rest = list((Counter(nums) - fixed).elements())
        if len(rest) > 1:
            return True
        offsets |= {n - page for n in rest}
    return len(offsets) <= 1


def _mark_furniture(pages: list[Page]) -> None:
    def zone(b: Block, p: Page) -> str | None:
        if b.bbox is None or b.type not in ("paragraph", "heading", "list_item", "figure"):
            return None
        x0, y0, x1, y1 = b.bbox
        narrow_tall = x1 - x0 < p.width * 0.06 and y1 - y0 > p.height * 0.1
        in_margin = x1 <= p.width * 0.1 or x0 >= p.width * 0.9
        if narrow_tall and in_margin:
            return "margin" if b.type != "figure" else "margin-figure"
        if b.bbox[3] <= p.height * EDGE_ZONE + 20 or (
            b.type == "figure" and b.bbox[1] <= p.height * EDGE_ZONE
        ):
            return "header"
        if b.bbox[1] >= p.height * (1 - EDGE_ZONE) - 20:
            return "footer"
        return None

    counts: Counter = Counter()
    numbers: dict[tuple, dict[int, tuple[int, ...]]] = {}
    for p in pages:
        for b in p.blocks:
            z = zone(b, p)
            if z and b.type != "figure":
                nums = tuple(int(n) for n in re.findall(r"\d+", b.text or "")[:4])
                numbers.setdefault((z, _furniture_key(b)), {})[p.number] = nums
        counts.update({(zone(b, p), _furniture_key(b)) for b in p.blocks if zone(b, p)})
    for key, by_page in numbers.items():
        if not _running_numbers(by_page):
            counts[key] = 0
    need = max(2, math.ceil(len(pages) * 0.3))
    bare: dict[str, dict[int, list[int]]] = {}
    for p in pages:
        for b in p.blocks:
            z = zone(b, p)
            if z in ("header", "footer") and b.type != "figure" and _BARE_NUMBER.fullmatch(b.text):
                bare.setdefault(z, {}).setdefault(p.number, []).append(int(b.text))
    content_numbers = {
        z
        for z, by_page in bare.items()
        if len(by_page) >= 3
        and (
            sum(len(v) > 1 for v in by_page.values()) >= 2
            or len({n - page for page, v in by_page.items() for n in v}) > len(by_page) // 2
        )
    }
    for p in pages:
        listed = Counter(
            zone(b, p)
            for b in p.blocks
            if b.type != "figure" and _PAGE_NUMBER.fullmatch((b.text or "").strip())
        )
        letters = sum(
            b.type != "figure" and re.fullmatch(r"[A-E]", (b.text or "").strip()) is not None
            for b in p.blocks
        )
        for b in p.blocks:
            z = zone(b, p)
            if not z:
                continue
            key = _furniture_key(b)
            if listed[z] >= 3 and _PAGE_NUMBER.fullmatch((b.text or "").strip()):
                continue
            if letters >= 3 and (b.text or "").strip() in ("C", "D"):
                continue
            if _continues_list(b, p.blocks):
                continue
            if z == "margin":
                b.type = "header"
            elif z == "margin-figure":
                if len(pages) >= 2 and counts[(z, key)] >= 2:
                    b.type = "header"
            elif z in content_numbers and _BARE_NUMBER.fullmatch(b.text):
                continue
            elif b.type != "figure" and _PAGE_NUMBER.fullmatch(b.text.strip()):
                b.type = "page_number"
            elif (
                len(pages) >= 2
                and counts[(z, key)] >= (2 if b.type == "figure" else need)
                and len(key) >= 3
            ):
                b.type = z
            elif len(pages) >= 2 and b.type != "figure":
                for (cz, stamp), n in counts.items():
                    if (
                        cz == z
                        and n >= need
                        and len(stamp) >= 20
                        and len(stamp) >= len(key) * 0.5
                        and stamp in key
                    ):
                        b.type = z
                        break


def _continues_list(b: Block, blocks: list[Block]) -> bool:
    """The last option of a list of numbers ("40/90" under "30/90"), not a page number."""
    t = (b.text or "").strip()
    if not b.bbox or not _PAGE_NUMBER.fullmatch(t):
        return False
    return any(
        a.type == "list_item"
        and a.bbox
        and abs(a.bbox[0] - b.bbox[0]) <= 2
        and 0 <= b.bbox[1] - a.bbox[3] <= 2.5 * (a.bbox[3] - a.bbox[1])
        and _PAGE_NUMBER.fullmatch((a.text or "").strip())
        for a in blocks
    )


def _mark_back_cover(pages: list[Page]) -> None:
    """The back cover of a printed booklet carries no reading text: colour and day codes for
    the print shop ("1 Azul 2 Amarelo … 1º Dia 4º Capa"), a logo, bar codes. Set on the last
    page as labels and numbers, with hardly a lower-case word, it is page furniture: kept out
    of the text so it does not join the last question."""
    if len(pages) < 4:
        return
    p = pages[-1]
    blocks = [b for b in p.blocks if b.type not in FURNITURE]
    if not blocks or any(b.type == "table" for b in blocks):
        return
    tokens = " ".join(b.text or "" for b in blocks if b.type != "figure").split()
    numeric = sum(bool(re.fullmatch(r"[\d*º°ª.,:/-]+[A-Z\d*]*", t)) for t in tokens)
    lower = sum(bool(re.fullmatch(r"[a-zà-ÿ][a-zà-ÿ]{2,}[.,;:]?", t)) for t in tokens)
    if len(tokens) >= 15 and numeric >= len(tokens) * 0.3 and lower <= 3:
        for b in blocks:
            b.type = "footer"


def _section_number(b: Block, body: float) -> bool:
    """A one-line 'list item' set bold or bigger than the body text is a numbered heading."""
    if b.lines != 1 or not b.marker or len(b.text) > 80:
        return False
    if re.fullmatch(r"[IVX]{1,4}\.", b.marker):
        letters = [c for c in b.text if c.isalpha()]
        return len(letters) >= 4 and all(c.isupper() for c in letters)
    if re.fullmatch(r"[A-Z]\.", b.marker):
        text = b.text.strip()
        return (
            len(text) <= 70
            and text[-1:] not in ".,;:"
            and text[:1].isupper()
            and len(text.split()) <= 10
        )
    if not b.marker[0].isdigit():
        return False
    return (b.font_size or body) >= body * 1.25 or (b.bold and not b.text.rstrip().endswith("."))


def _normalize_sizes(pages: list[Page], body: float) -> None:
    """The height of a glyph box depends on the font's metrics: a 14 pt bold title can come
    out shorter than 12 pt author names. Blocks are compared by their real size instead,
    scaled so that body text keeps its box height."""
    weight: Counter = Counter()
    for p in pages:
        for b in p.blocks:
            if b.pt and b.text and b.type == "paragraph":
                weight[round(b.pt * 2) / 2] += len(b.text)
    if not weight:
        return
    body_pt = weight.most_common(1)[0][0]
    for p in pages:
        for b in p.blocks:
            if b.pt and b.font_size:
                b.font_size = b.pt / body_pt * body


def _front_matter(pages: list[Page], body: float) -> set[int]:
    """Blocks between the title and the abstract of the first page: authors and affiliations,
    often set bigger than the body, but not headings."""
    if not pages or pages[0].number != 1:
        return set()
    blocks = pages[0].blocks

    def size(b: Block) -> float:
        return b.font_size or body

    title_size = max([body, *(size(b) for b in blocks if b.type == "paragraph" and b.text)])
    title = next(
        (
            i
            for i, b in enumerate(blocks)
            if b.type == "paragraph" and b.text and size(b) >= title_size * 0.98
        ),
        None,
    )
    if title is None or title_size < body * 1.3:
        return set()
    head = blocks[title]
    abstract = next(
        (
            b
            for b in blocks[title + 1 :]
            if b.bbox
            and b.text
            and re.match(r"(abstract|resumo|summary)", b.text.strip(), re.IGNORECASE)
        ),
        None,
    )
    if abstract is None or not head.bbox:
        return set()
    return {
        id(b)
        for b in blocks
        if b is not head
        and b.bbox
        and b.bbox[1] >= head.bbox[3] - 2
        and b.bbox[3] <= abstract.bbox[1] + 2
        and size(b) < title_size * 0.9
    }


_TABLE_LABEL = re.compile(r"(table|tabela|quadro)\s+[ivxlc\d]+\.?$", re.IGNORECASE)
_HEADING_START = re.compile(r"([IVX]{1,4}|[A-Z])\.\s|(appendix|ap[eê]ndice|anexo)\b", re.IGNORECASE)


def _table_title(prev: Block, titles: set[int]) -> bool:
    return id(prev) in titles or bool(_TABLE_LABEL.match((prev.text or "").strip()))


_QUESTION_LABEL = re.compile(r"(quest[ãa]o|question|exerc[íi]cio)\s+\d{1,3}", re.IGNORECASE)


def _merge_heading_lines(pages: list[Page], body: float) -> None:
    """A title set on two lines (centred, or cut at a hyphen) is one heading."""
    for p in pages:
        out: list[Block] = []
        for b in p.blocks:
            a = out[-1] if out else None
            if (
                a is not None
                and a.type == "heading"
                and b.type == "heading"
                and a.level == b.level
                and a.bbox
                and b.bbox
                and not _NUMBERED_HEADING.match(b.text)
                and not _QUESTION_LABEL.fullmatch(a.text.strip())
                and not re.match(r"([IVX]{1,4}|[A-Z])\.\s", b.text)
                and not re.match(r"(appendix|ap[eê]ndice|anexo)\b", b.text, re.IGNORECASE)
                and abs((a.font_size or body) - (b.font_size or body)) <= body * 0.1
                and a.bold == b.bold
                and b.bbox[1] - a.bbox[3] < (b.font_size or body) * 0.9
                and b.bbox[1] >= a.bbox[1]
                and min(a.bbox[2], b.bbox[2]) - max(a.bbox[0], b.bbox[0]) > 0
            ):
                hyphen = len(a.text) > 1 and a.text.endswith("-") and a.text[-2].isalpha()
                a.text = a.text[:-1] + b.text if hyphen else f"{a.text} {b.text}"
                a.bbox = (
                    min(a.bbox[0], b.bbox[0]),
                    a.bbox[1],
                    max(a.bbox[2], b.bbox[2]),
                    max(a.bbox[3], b.bbox[3]),
                )
                a.lines += b.lines
                a.runs = None
                if a.line_boxes and b.line_boxes:
                    a.line_boxes = [*a.line_boxes, *b.line_boxes]
                continue
            out.append(b)
        p.blocks = out


def _bold_section(b: Block, body: float) -> bool:
    """ "3. Method" / "3.1. Setup" in bold and bigger than the body: sections, even one right
    after the other."""
    return bool(
        b.bold
        and re.fullmatch(r"\d+(\.\d+)*\.?", b.marker or "")
        and b.lines <= 2
        and len(b.text) <= 120
        and not b.text.rstrip().endswith(".")
        and (b.font_size or body) >= body * 1.05
    )


def _classify_headings(pages: list[Page], body: float, hints: dict[str, int]) -> None:
    candidates: list[tuple[Block, str]] = []
    titles: set[int] = set()
    front = _front_matter(pages, body)
    for p in pages:
        blocks = p.blocks
        for i, b in enumerate(blocks):
            neighbours = [x.type for x in blocks[max(0, i - 1) : i] + blocks[i + 1 : i + 2]]
            lone = "list_item" not in neighbours and _section_number(b, body)
            titled = False
            if b.type == "list_item" and re.fullmatch(r"[IVX]{1,4}\.|[A-Z]\.", b.marker or ""):
                near = blocks[max(0, i - 1) : i] + blocks[i + 1 : i + 2]
                listed = len(b.marker) == 2 and any(
                    x.type == "list_item" and re.fullmatch(r"[A-Z]\.", x.marker or "") for x in near
                )
                titled = not listed and _section_number(b, body)
            if b.type == "list_item" and (lone or titled or _bold_section(b, body)):
                if b.runs:
                    b.runs[0]["text"] = f"{b.marker} {b.runs[0]['text']}"
                b.text = f"{b.marker} {b.text}"
                b.type, b.marker = "paragraph", None
            if b.type != "paragraph" or not b.text:
                continue
            if titled:
                candidates.append((b, "bold"))
                continue
            text = b.text.strip()
            key = _signature(text)
            if key in hints:
                b.type, b.level = "heading", hints[key]
                continue
            if b.lines > 3 or len(text) > 200 or text[-1:] in ",;" or _CAPTION.match(text):
                continue
            if not _WORD.search(text) or id(b) in front:
                continue
            size = b.font_size or body
            nxt = next((x for x in blocks[i + 1 :] if x.type not in FURNITURE), None)
            letters = [c for c in text if c.isalpha()]
            caps = len(letters) >= 4 and all(c.isupper() for c in letters) and len(text) <= 90
            key_value = bool(_KEY_VALUE.match(text)) and size < body * 1.4
            if size >= body * 1.18 and not key_value:
                candidates.append((b, "size"))
            elif key_value:
                continue
            elif (b.bold and len(text) <= 140 and b.lines <= 2 and text[-1:] != "."
                  and (nxt is None or not nxt.bold or nxt.type != "paragraph")):  # fmt: skip
                candidates.append((b, "bold"))
            elif caps and i and _table_title(blocks[i - 1], titles):
                b.type = "caption"
                titles.add(id(b))
            elif caps and b.lines == 1 and text[-1:] != ".":
                candidates.append((b, "caps"))
    size_levels = sorted(
        {round((b.font_size or body) * 2) / 2 for b, why in candidates if why == "size"},
        reverse=True,
    )
    size_levels = size_levels[:3]
    top = len(size_levels)
    for b, why in candidates:
        b.type = "heading"
        m = _NUMBERED_HEADING.match(b.text)
        if why == "size":
            key = round((b.font_size or body) * 2) / 2
            b.level = size_levels.index(key) + 1 if key in size_levels else top
        else:
            b.level = min(6, top + 1)
        if m and why != "size":
            b.level = min(6, max(b.level, m.group(1).count(".") + 1 + (1 if top else 0)))


def _absorb_formula_bits(page: Page) -> None:
    """A displayed formula is drawn in pieces: the big "∑", its limits, the body. Pieces of
    one or two glyphs that ended up as blocks of their own go back into the formula beside
    them."""

    def bit(b: Block) -> bool:
        t = b.text.strip()
        return (
            b.type == "paragraph"
            and bool(b.bbox)
            and len(t) <= 2
            and not (len(t) == 2 and t.isalpha())
        )

    numbered: list[Block] = []
    for b in page.blocks:
        label = f"{b.marker or ''}{b.text}".strip()
        if b.type not in ("paragraph", "list_item") or not b.bbox or not _EQ_NUMBER.match(label):
            numbered.append(b)
            continue
        height = b.bbox[3] - b.bbox[1]
        level = [
            f
            for f in page.blocks
            if f.type == "formula"
            and f.bbox
            and f.bbox[2] <= b.bbox[0] + 2
            and min(f.bbox[3], b.bbox[3]) - max(f.bbox[1], b.bbox[1]) >= height * 0.5
        ]
        if not level:
            numbered.append(b)
            continue
        formula = max(level, key=lambda f: f.bbox[2])
        formula.number = f"{formula.number} {label}" if formula.number else label
    page.blocks = numbered

    keep: list[Block] = []
    for b in page.blocks:
        if not bit(b):
            keep.append(b)
            continue
        size = max(b.bbox[3] - b.bbox[1], 6)
        best, best_gap = None, math.inf
        for f in page.blocks:
            if f.type != "formula" or not f.bbox:
                continue
            dx = max(f.bbox[0] - b.bbox[2], b.bbox[0] - f.bbox[2], 0)
            dy = max(f.bbox[1] - b.bbox[3], b.bbox[1] - f.bbox[3], 0)
            if dx <= size * 1.5 and dy <= size * 1.2 and dx + dy < best_gap:
                best, best_gap = f, dx + dy
        if best is None:
            keep.append(b)
            continue
        t = b.text.strip()
        before = b.bbox[2] <= best.bbox[0] + 2
        best.text = f"{t} {best.text}" if before else f"{best.text} {t}"
        if best.latex:
            tex = latex_escape(t)
            best.latex = f"{tex} {best.latex}" if before else f"{best.latex} {tex}"
        best.bbox = (
            min(best.bbox[0], b.bbox[0]),
            min(best.bbox[1], b.bbox[1]),
            max(best.bbox[2], b.bbox[2]),
            max(best.bbox[3], b.bbox[3]),
        )
    page.blocks = keep


_WORD = re.compile(r"[^\W\d_]{3}")
_FIGURE_CAPTION = re.compile(r"^(fig|gr[aá]fico|chart|imagem|image|esquema|diagram)", re.IGNORECASE)


def _compose_figures(page: Page, body: float) -> None:
    """A figure made of several pictures with labels around them (sub-titles, "(a)", axis
    ticks): what is stacked right above a "Figure N" caption, down to the caption, is one
    figure."""

    def live(b: Block) -> bool:
        return bool(b.bbox) and b.type not in FURNITURE

    def is_caption(b: Block) -> bool:
        return b.type in ("paragraph", "heading", "caption") and _caption_text(b.text.strip())

    def label(b: Block, first: bool = False) -> bool:
        if b.type == "figure":
            return True
        if is_caption(b):
            return False
        t = b.text or ""
        if b.type == "table":
            return len(t) <= 400 or first
        numbered = _NUMBERED_HEADING.match(t) or re.match(r"[IVX]+\.\s", t)
        if b.type == "heading" and _WORD.search(t) and numbered:
            return False
        small = (b.font_size or body) < body * 0.88
        return (b.lines <= 2 and len(t) <= 60) or (small and len(t) <= 250)

    sources = [b for b in page.blocks if live(b) and _SOURCE_START.match((b.text or "").strip())]

    def source(b: Block) -> bool:
        """The source under a picture, or the end of it on its next line ("fev. 2024.)")."""
        t = (b.text or "").strip()
        if b in sources:
            return True
        return (
            t.endswith(")")
            and "(" not in t
            and any(abs(b.bbox[1] - u.bbox[3]) < (b.font_size or body) * 1.2 for u in sources)
        )

    for fig in [b for b in page.blocks if b.type == "figure" and b.bbox]:
        within = [
            b
            for b in page.blocks
            if b is not fig
            and live(b)
            and b.type != "figure"
            and label(b)
            and not source(b)
            and _inside(b.bbox, fig.bbox, 2)
        ]
        if not within:
            continue
        texts = [fig.text, *((b.text or "").strip() for b in within)]
        fig.text = NEWLINE.join(t for t in texts if t)
        gone = {id(b) for b in within}
        page.blocks = [b for b in page.blocks if id(b) not in gone]

    cols = columns([b.bbox for b in page.blocks if live(b) and b.type != "figure"])
    captions = [
        b
        for b in page.blocks
        if live(b) and is_caption(b) and _FIGURE_CAPTION.match(b.text.strip())
    ]
    for cap in captions:
        left, right = area_of(cap.bbox, cols) if cols else (-math.inf, math.inf)
        above = sorted(
            (
                b
                for b in page.blocks
                if b is not cap
                and live(b)
                and b.bbox[3] <= cap.bbox[1] + 3
                and b.bbox[0] >= left - 3
                and b.bbox[2] <= right + 3
            ),
            key=lambda b: -b.bbox[3],
        )
        parts: list[Block] = []
        top = cap.bbox[1]
        for b in above:
            if b.bbox[3] < top - 28:
                break
            if label(b, not parts):
                parts.append(b)
                top = min(top, b.bbox[1])
            elif b.bbox[3] <= top + 2:
                break
        pictures = [b for b in parts if b.type == "figure"] or [
            b for b in parts if b.type == "table"
        ]
        if not pictures and len(parts) >= 6:
            pictures = parts
        if not pictures:
            continue
        picture_top = min(b.bbox[1] for b in pictures)

        def belongs(b: Block, picture_top=picture_top, pictures=pictures) -> bool:
            if any(b is p for p in pictures) or b.bbox[3] > picture_top + 2:
                return True
            if b.bbox[3] < picture_top - 14:
                return False
            mid = (b.bbox[0] + b.bbox[2]) / 2
            centred = any(
                abs((p.bbox[0] + p.bbox[2]) / 2 - mid) <= (p.bbox[2] - p.bbox[0]) * 0.2
                for p in pictures
            )
            return centred or (b.font_size or body) < body * 0.88

        parts = [b for b in parts if belongs(b)]
        if len(parts) < 2 and parts[0].type == "figure":
            continue
        parts.sort(key=lambda b: (b.bbox[1], b.bbox[0]))
        bbox = (
            min(b.bbox[0] for b in parts),
            min(b.bbox[1] for b in parts),
            max(b.bbox[2] for b in parts),
            max(b.bbox[3] for b in parts),
        )
        text = NEWLINE.join(t for t in ((b.text or "").strip() for b in parts) if t)
        ids = {id(b) for b in parts}
        at = min(i for i, b in enumerate(page.blocks) if id(b) in ids)
        figure = Block("figure", bbox, text=text)
        page.blocks = (
            [b for b in page.blocks[:at] if id(b) not in ids]
            + [figure]
            + [b for b in page.blocks[at:] if id(b) not in ids]
        )


def _caption_text(t: str) -> bool:
    """ "Table 1 presents the results…" is a sentence; "Table 1: Results" and "Table 1 Results"
    are captions."""
    m = _CAPTION.match(t)
    if not m:
        return False
    if m.group(0).rstrip()[-1:] in ".:-–—|":
        return True
    rest = t[m.end() :].lstrip()
    return not rest or not rest[0].islower()


def _link_captions(page: Page) -> None:
    targets = [b for b in page.blocks if b.type in ("figure", "table") and b.bbox]
    for b in page.blocks:
        if (
            b.type not in ("paragraph", "heading")
            or not b.bbox
            or not _caption_text(b.text.strip())
        ):
            continue
        if len(b.text) > 900:
            continue
        best, dist = None, math.inf
        for t in targets:
            overlap = min(b.bbox[2], t.bbox[2]) - max(b.bbox[0], t.bbox[0])
            if overlap <= 0:
                continue
            d = min(abs(b.bbox[1] - t.bbox[3]), abs(t.bbox[1] - b.bbox[3]))
            if d < dist:
                best, dist = t, d
        if best is not None and dist <= 60:
            b.type = "caption"
            b.level = None
            if best.caption is None:
                best.caption = b.text
        elif b.lines <= 3 and _STRICT_CAPTION.match(b.text.strip()):
            b.type = "caption"
            b.level = None
