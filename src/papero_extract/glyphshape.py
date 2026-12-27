"""Read a glyph that has no Unicode value from its drawn shape.

Word writes the symbols of its equation editor in a subset of SymbolMT with control codes
(0x18-0x1F) and no ToUnicode map, so PDFium hands over the code alone. The same code means
another sign in another subset, so the only way to read them is to look at the ink: render the
glyph's box and tell the few signs apart that such subsets hold: + − = × and the pieces of tall
parentheses (top, bottom and extension, stacked by the layout program).
"""

from __future__ import annotations

Shape = str
MAX_SIDE = 240  # px, rendered: an ordinary 20 pt glyph at the default scale


def classify(dark: list[list[bool]]) -> Shape | None:
    """`dark`: rows of ink flags of the rendered glyph box. None when the shape is not known."""
    ys = [y for y, r in enumerate(dark) if any(r)]
    if not ys:
        return None
    width = len(dark[0])
    xs = [x for x in range(width) if any(r[x] for r in dark)]
    y0, y1, x0, x1 = ys[0], ys[-1], xs[0], xs[-1]
    w, h = x1 - x0 + 1, y1 - y0 + 1

    def row(y: int) -> list[int]:
        return [x for x in range(x0, x1 + 1) if dark[y][x]]

    def mean_x(y: int) -> float | None:
        r = row(y)
        return sum(r) / len(r) if r else None

    if w < 0.2 * h:
        return "|"
    if h > 1.8 * w:
        top, mid, bot = mean_x(y0 + h // 10), mean_x((y0 + y1) // 2), mean_x(y1 - h // 10)
        if top is None or mid is None or bot is None:
            return None
        ends = (top + bot) / 2
        if abs(mid - ends) < 0.12 * w:
            return "|" if w < 0.35 * h else None
        left = mid < ends
        lower = (top < bot) if left else (top > bot)
        if abs(top - bot) < 0.25 * w:
            lower = False
        return ("(" if left else ")") + ("~" if lower else "")

    def runs(v: list[bool]) -> int:
        return sum(1 for i, d in enumerate(v) if d and (i == 0 or not v[i - 1]))

    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    if w > 1.8 * h:
        n = runs([dark[y][cx] for y in range(y0, y1 + 1)])
        return {1: "−", 2: "=", 3: "≡"}.get(n)
    full_row = len(row(cy)) >= 0.8 * w
    full_col = sum(dark[y][cx] for y in range(y0, y1 + 1)) >= 0.8 * h
    if full_row and full_col:
        return "+"
    if w < 4 or h < 4:
        return "·"

    def diag(flip: bool) -> float:
        hits = 0
        for k in range(10):
            t = (k + 0.5) / 10
            x = x0 + int(t * (w - 1))
            y = y0 + int((1 - t if flip else t) * (h - 1))
            hits += any(
                dark[yy][xx]
                for yy in range(max(y0, y - 1), min(y1, y + 1) + 1)
                for xx in range(max(x0, x - 1), min(x1, x + 1) + 1)
            )
        return hits / 10

    if diag(False) >= 0.9 and diag(True) >= 0.9 and not full_row and not full_col:
        return "×"
    ink = sum(sum(r[x0 : x1 + 1]) for r in dark[y0 : y1 + 1]) / (w * h)
    if ink > 0.6 and abs(w - h) <= 0.3 * max(w, h):
        return "·"
    return None


def render_shape(page, box: tuple[float, float, float, float], scale: float = 12) -> Shape | None:
    """Render `box` (PDF page space: left, bottom, right, top) and classify the ink in it."""
    cl, cb, cr, ct = page.get_cropbox()
    x0, b, r, t = box
    pad = 0.15
    margins = (x0 - pad - cl, b - pad - cb, cr - r - pad, ct - t - pad)
    if min(margins) < 0 or r - x0 <= 0 or t - b <= 0:
        return None
    # a broken font can report a box as large as the page: the shape shows just as well small
    scale = min(scale, MAX_SIDE / max(r - x0, t - b))
    img = page.render(scale=scale, crop=margins).to_pil().convert("L")
    width, height = img.size
    px = img.load()
    dark = [[px[x, y] < 128 for x in range(width)] for y in range(height)]
    return classify(dark)
