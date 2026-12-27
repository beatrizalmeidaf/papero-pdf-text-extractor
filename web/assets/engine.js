
import * as pdfjsLib from "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/pdf.min.mjs";

pdfjsLib.GlobalWorkerOptions.workerSrc =
  "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/pdf.worker.min.mjs";
import { areaOf, columns, gutters as pageGutters } from "./columns.js";
import { GREEK, LATEX, OPERATORS, SUB_FROM, SUB_TO, SUP_FROM, SUP_TO, latexEscape, latexRepair, scriptStyle, sqrtArgs } from "./symbols.js";
import { NEGATED, NOT, isTexProducer, texChar, texEncoding, texGlyph } from "./texfonts.js";

export { pdfjsLib };

export const SCHEMA = "pdf-text-api/document@1";

const SPAN_GAP_EM = 0.9;
const JUSTIFIED_GAP_EM = 2.6;
const WORD_GAP_EM = 0.18;
const PARA_GAP_EM = 0.55;
const GUTTER_MIN = 5;
const RULE_MAX = 2.5;
const EDGE_ZONE = 0.09;
const TEXT_LIKE_CHARS = 15;
const PROSE_LINE_CHARS = 40;
const SCANNED_CHARS_PER_PAGE = 25;
const HYPHEN_MARK = String.fromCharCode(2);

const LIGATURES = { "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st" };
const SYMBOL_FONT = {};
"abcdefghijklmnopqrstuvwxyzADFGLPQSWXY".split("").forEach((k, i) => {
  SYMBOL_FONT[k.charCodeAt(0)] = "αβχδεφγηιϕκλμνοπθρστυϖωξψζΑΔΦΓΛΠΘΣΩΞΨ"[i];
});
Object.assign(SYMBOL_FONT, {
  0xb7: "•", 0xb1: "±", 0xa3: "≤", 0xb3: "≥", 0xb9: "≠", 0xbb: "≈", 0xa5: "∞", 0xe5: "∑", 0xf2: "∫",
  0xd6: "√", 0xb4: "×", 0xb8: "÷", 0xae: "→", 0xac: "←", 0xab: "↔", 0xde: "⇒", 0xdb: "⇔", 0xb6: "∂",
  0xd1: "∇", 0xce: "∈", 0xcf: "∉", 0xc7: "∩", 0xc8: "∪", 0xc6: "∅", 0xcc: "⊂", 0xc9: "⊃", 0xcd: "⊆",
  0xca: "⊇", 0xd8: "¬", 0xd9: "∧", 0xda: "∨", 0x22: "∀", 0x24: "∃", 0x2d: "−", 0xbc: "…", 0xa2: "′",
  0xb2: "″", 0xb0: "°", 0xba: "≡", 0xb5: "∝", 0x40: "≅", 0x7e: "∼", 0xc5: "⊕", 0xc4: "⊗", 0xd5: "∏",
});
const WINGDINGS = {
  0x6c: "●", 0x6d: "○", 0x6e: "■", 0x6f: "□", 0x71: "❑", 0x75: "◆", 0x76: "❖", 0x77: "⬥", 0xa7: "▪",
  0xa8: "◻", 0x9f: "•", 0xd8: "➢", 0xfc: "✓", 0xfb: "✗", 0xe0: "→", 0xe8: "➔", 0xf0: "⇨",
};
const BULLETS = new Set("•◦▪▫‣⁃●○■□–—-*✓✔➢➤►▶·".split(""));
const MATH_CHARS = new Set([...Object.keys(OPERATORS), ...Object.keys(GREEK), "=", "+", "<", ">"]);
const MATH_FONT_HINTS = ["cmmi", "cmsy", "cmex", "msbm", "msam", "math", "stix", "symbol", "mtmi", "mtsy", "rsfs", "esint"];
const SPACES = new Set([0xa0, 0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200a, 0x202f, 0x205f, 0x3000]);
const INVISIBLE = new Set([0xad, 0x200b, 0x200c, 0x200d, 0xfeff]);

const WORD_MATH = (() => {
  const m = {};
  for (let k = 0; k < 10; k++) {
    m[String.fromCodePoint(0x0b34 + k)] = String(k);
    m[String.fromCodePoint(0x0c2c + k)] = String(k);
  }
  for (let k = 0; k < 26; k++) {
    m[String.fromCodePoint(0x0bba + k)] = String.fromCodePoint(0x41 + k);
    m[String.fromCodePoint(0x0bd4 + k)] = String.fromCodePoint(0x61 + k);
  }
  Object.assign(m, {
    "\u0b3e": "+", "\u0b3f": "−",
    "\u0d45": "+", "\u0d46": "−", "\u0d48": "×", "\u0d4c": "=",
    "\u0d4f": "<", "\u0d50": ">", "\u0d51": "≤", "\u0d52": "≥",
    "\u123a": "(", "\u123b": ")", "\u123e": "[", "\u123f": "]",
    "\u1240": "(", "\u1241": ")", "\u0d6c": "(", "\u0d70": ")",
    "\u0dcd": "∑", "\u11f1": "′", "\ua7f7": "−",
  });
  return m;
})();
const VECTOR_ARROW = "\u20d7";
function normalizeChar(ch, font = "") {
  if (LIGATURES[ch]) return LIGATURES[ch];
  const low = font.toLowerCase();
  if (WORD_MATH[ch] && (low.includes("cambria") || low.includes("calibri"))) return WORD_MATH[ch];
  const cp = ch.codePointAt(0);
  if (cp >= 0xf000 && cp <= 0xf0ff) {
    const code = cp - 0xf000;
    const [a, b] = font.toLowerCase().includes("wingding") ? [WINGDINGS, SYMBOL_FONT] : [SYMBOL_FONT, WINGDINGS];
    ch = a[code] || b[code] || ch;
  }
  // MathType's "MT Extra" draws the arrow of a vector over its letter with the code of ρ.
  if (ch === "ρ" && low.replace(/ /g, "-").includes("mt-extra")) return VECTOR_ARROW;
  if (cp >= 0xf000 && cp <= 0xf0ff) return ch;
  if (SPACES.has(cp)) return " ";
  if (INVISIBLE.has(cp)) return "";
  return ch;
}
const isMathFont = (name) => MATH_FONT_HINTS.some((h) => name.toLowerCase().includes(h));
function mathScore(text) {
  const chars = [...text].filter((c) => !/\s/.test(c));
  return chars.length ? chars.filter((c) => MATH_CHARS.has(c)).length / chars.length : 0;
}
function mapChars(text, from, to) {
  const t = text.trim();
  if (!t || [...t].some((c) => !from.includes(c))) return null;
  const toArr = [...to];
  return [...t].map((c) => toArr[from.indexOf(c)]).join("");
}
const stripAccentsLower = (t) => t.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "");
const signature = (t) => stripAccentsLower(t).split(/\s+/).filter(Boolean).join(" ").replace(/\d+/g, "#");

const ENUM = /^(\(?(\d{1,3}(\.\d{1,3})*|[a-zA-Z]|[ivxlcdmIVXLCDM]{1,5})[.)]|\(\d{1,3}\)|\([a-z]\))(?=\s|$)|^\([A-Ea-e]\)(?=[^\s)])/;
const NUMBERED_HEADING = /^(\d{1,2}(\.\d{1,2}){0,4})\.?\s+\S/;
const CAPTION_WORDS = "(fig(ura|ure)?|tab(ela|le)?|quadro|gr[aá]fico|chart|imagem|image|equa[cç][aã]o|equation|listing|algoritmo|algorithm|esquema|diagrama|diagram)";
const CAPTION = new RegExp(`^${CAPTION_WORDS}\\.?\\s*((?:[a-z]\\.)?\\d+(\\.\\d+)?|[ivxlc]+)\\s*([.:\\-–—|]|\\s|$)`, "i");
const STRICT_CAPTION = new RegExp(`^${CAPTION_WORDS}\\.?\\s*((?:[a-z]\\.)?\\d+(\\.\\d+)?|[ivxlc]+)\\s*[.:\\-–—|]`, "i");
const MATH_WORDS = new Set(["sen", "sin", "cos", "tg", "tan", "cotg", "cot", "sec", "cossec", "csc", "log", "ln", "exp", "lim", "max", "min", "arg", "sup", "inf", "det", "mod", "mdc", "mmc", "dx", "dy", "dt", "sgn", "if", "else", "otherwise", "for", "where", "and", "or", "with", "all"]);
const LABEL = /^\p{L}{3,}:\s/u;
const KEY_VALUE = /^[^:]{2,40}:\s+\S/;
const EQ_NUMBER = /^\(\s*\d{1,3}(\.\d{1,3})?[a-z]?\s*\)$/;
const PAGE_NUMBER = /^\s*(?:(?:p[áa]g(?:ina)?|page|p)\.?\s*)?[-–—(\[]?\s*(\d{1,4}|[ivxlcdm]{1,6})\s*[-–—)\]]?(?:\s*(?:\/|de|of)\s*\d{1,4})?\s*$/i;

const median = (arr) => {
  if (!arr.length) return 0;
  const s = [...arr].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};
const sum = (arr) => arr.reduce((a, b) => a + b, 0);
const area = (b) => Math.max(0, b[2] - b[0]) * Math.max(0, b[3] - b[1]);
const inside = (inner, outer, tol = 0) =>
  inner[0] >= outer[0] - tol && inner[1] >= outer[1] - tol && inner[2] <= outer[2] + tol && inner[3] <= outer[3] + tol;
const charSize = (c) => c.y1 - c.y0;
function modeSize(chars) {
  const counts = new Map();
  for (const c of chars) {
    const k = Math.round(charSize(c) * 2) / 2;
    counts.set(k, (counts.get(k) || 0) + 1);
  }
  let best = 0, bestN = -1;
  for (const [k, n] of counts) if (n > bestN) [best, bestN] = [k, n];
  return best;
}

function smallCapPair(a, b) {
  if (b.space === 2 || !/\p{L}/u.test(a.c) || !/\p{L}/u.test(b.c)) return false;
  const [big, small] = charSize(a) >= charSize(b) ? [a, b] : [b, a];
  return /\p{Ll}/u.test(small.c) && charSize(small) < charSize(big) * 0.86 && small.y0 - big.y0 > charSize(big) * 0.2 && big.y1 - small.y1 < charSize(big) * 0.3 &&
    b.x0 - a.x1 < charSize(big) * 1.5;
}
function segmentsOf(chars, main) {
  const tally = new Map();
  for (const c of chars) { const k = Math.round(charSize(c) * 2) / 2; tally.set(k, (tally.get(k) || 0) + 1); }
  for (const [s, n] of tally) if (n >= Math.max(2, chars.length * 0.2) && s > main) main = s;
  const gaps = [];
  for (let i = 1; i < chars.length; i++) if (!chars[i].space) gaps.push(chars[i].x0 - chars[i - 1].x1);
  const tracking = gaps.length >= 3 ? Math.max(0, median(gaps)) : 0;
  const wordGap = tracking + Math.max(main, 1) * WORD_GAP_EM;
  const scripts = Math.min(...chars.map(charSize)) < main * 0.96;
  const normal = chars.filter((c) => Math.abs(charSize(c) - main) <= main * 0.05);
  const base = median((normal.length ? normal : chars).map((c) => c.y1));
  const top = median((normal.length ? normal : chars).map((c) => c.y0));
  const smallCaps = new Set();
  const kinds = chars.map((ch) => {
    if (!scripts) return "n";
    const sz = charSize(ch);
    if (sz < main * 0.86 && /\p{Ll}/u.test(ch.c) && ch.y0 - top > main * 0.2 && main * 0.05 < base - ch.y1 && base - ch.y1 < main * 0.3) {
      smallCaps.add(ch);
      return "n";
    }
    if (sz < main * 0.86) {
      if (base - ch.y1 > main * 0.2) return "sup";
      if (ch.y1 - base > main * 0.08) return "sub";
      if (sz < main * 0.75 && /[\p{L}\p{N}]/u.test(ch.c) && (ch.y0 + ch.y1) / 2 - (top + base) / 2 > main * 0.12) return "sub";
    } else if (sz < main * 0.96) {
      if (base - ch.y1 > main * 0.25) return "sup";
      if (ch.y1 - base > main * 0.15) return "sub";
    }
    return "n";
  });
  for (let k = 1; k < chars.length - 1; k++) {
    const offLine = Math.abs(chars[k].y1 - base) > main * 0.08;
    if (kinds[k] === "n" && offLine && kinds[k - 1] !== "n" && kinds[k - 1] === kinds[k + 1] &&
        Math.max(chars[k].x0 - chars[k - 1].x1, chars[k + 1].x0 - chars[k].x1) <= main * 0.2) kinds[k] = kinds[k - 1];
  }
  const out = [];
  let prev = null;
  chars.forEach((ch, k) => {
    const kind = kinds[k];
    const gap = prev ? ch.x0 - prev.x1 : 0;
    let space = prev !== null && (ch.space === 2 || gap > wordGap || (ch.space && gap > wordGap * 0.6) ||
      (Boolean(ch.space) && ch.font !== prev.font && gap > -0.5 && /\p{L}/u.test(ch.c) && /\p{L}/u.test(prev.c)));
    if (ch.c === "," && ch.space < 2) space = false;
    if (kind !== "n" && gap <= main * 0.35) space = false;
    if (prev && (smallCaps.has(ch) || smallCaps.has(prev)) &&
        (smallCapPair(prev, ch) || (ch.space < 2 && /\p{L}/u.test(ch.c) && /\p{L}/u.test(prev.c) && charSize(ch) === charSize(prev))))
      space = false;
    if (out.length && out[out.length - 1][0] === kind) out[out.length - 1][1] += (space ? " " : "") + ch.c;
    else {
      if (space && out.length) out[out.length - 1][1] += " ";
      out.push([kind, ch.c]);
    }
    prev = ch;
  });
  return out;
}

const FRACTION_SLASH = String.fromCharCode(0x2044);
const FRACTION_END = String.fromCharCode(0x2064);
const FRACTION_START = String.fromCharCode(0x2063);
const plainMath = (text) => text.replaceAll(FRACTION_SLASH, "/")
  .replace(new RegExp(`${FRACTION_END}(?=[\\p{L}\\d])`, "gu"), " ").replaceAll(FRACTION_END, "")
  .replace(new RegExp(`(?<=[\\p{L}\\d])${FRACTION_START}`, "gu"), " ").replaceAll(FRACTION_START, "");
const GROUPING = new Set([..."+-−–±·×÷=<>,;"]);
const mathGroup = (group) => group.length > 1 && group.slice(1).some((c) => GROUPING.has(c.c) || c.space);
function drawnRoots(chars, g) {
  if (!chars.length || !g.ink.length || g.ink.length > 2000) return chars;
  const added = [], used = [], dropped = [];
  const glyph = (c, x0, y0, x1, y1, like) => ({ ...like, c, x0, y0, x1, y1, space: 0, newline: false, script: false });
  for (const b of g.ink) {
    const [x0, y0, x1, y1] = b;
    let inside = chars.filter((c) => {
      const cx = (c.x0 + c.x1) / 2, cy = (c.y0 + c.y1) / 2;
      return x0 <= cx && cx <= x1 && y0 - 1.5 <= cy && cy <= y1 + 1.5 && c.c.trim();
    });
    if (!inside.length || inside.length > 20) continue;
    const index = rootIndex(inside);
    inside = inside.filter((c) => !index.includes(c));
    if (!inside.length) continue;
    const size = median(inside.map((c) => c.y1 - c.y0));
    const left = Math.min(...inside.map((c) => c.x0)) - x0;
    const right = x1 - Math.max(...inside.map((c) => c.x1));
    const top = Math.min(...inside.map((c) => c.y0));
    if (!(0.7 * size <= y1 - y0 && y1 - y0 <= 2.5 * size && 0.3 * size <= left && left <= 1.2 * size &&
      -1 <= right && right <= 0.35 * size && left > right + 0.25 * size &&
      top - 0.6 * size <= y0 && y0 <= top + 0.2 * size &&
      Math.abs(Math.max(...inside.map((c) => c.y1)) - y1) <= 0.4 * size)) continue;
    const group = [...inside].sort((p, q) => p.x0 - q.x0);
    if (midWord(group, chars, size)) continue;
    const head = group[0];
    const wrap = group.length > 1 && !group.every((c) => /^[0-9]$/.test(c.c));
    added.push(glyph(index.length ? ROOT_SIGNS[index[0].c] : "√", x0, head.y0, head.x0 - 0.04, head.y1, head));
    dropped.push(...index);
    if (wrap) {
      added.push(glyph("(", head.x0 - 0.03, head.y0, head.x0 - 0.02, head.y1, head));
      added.push(glyph(")", x1 + 0.01, head.y0, x1 + 0.02, head.y1, head));
    }
    used.push(b);
  }
  if (!used.length) return chars;
  g.ink = g.ink.filter((b) => !used.includes(b));
  if (g.fills) g.fills = g.fills.filter((f) => !used.some((b) => inside(f, b, 0.5)));
  return [...chars.filter((c) => !dropped.includes(c)), ...added];
}
const ROOT_SIGNS = { 3: "∛", 4: "∜" };
// The drawing ends inside a word: the frame of a label ("QUE|STÃO 01"), not a root's bar.
function midWord(group, chars, size) {
  const last = group[group.length - 1];
  if (!group.every((c) => /^\p{L}$/u.test(c.c))) return false;
  const lcy = (last.y0 + last.y1) / 2;
  return chars.some((c) => !group.includes(c) && /^\p{L}$/u.test(c.c) &&
    c.x0 - last.x1 >= 0 && c.x0 - last.x1 <= 0.3 * size && Math.abs((c.y0 + c.y1) / 2 - lcy) <= 0.3 * size);
}
function rootIndex(inside) {
  const small = inside.filter((c) => c.c in ROOT_SIGNS), big = inside.filter((c) => !small.includes(c));
  if (small.length !== 1 || !big.length) return [];
  const i = small[0], size = Math.max(...big.map((c) => c.y1 - c.y0)), base = Math.max(...big.map((c) => c.y1));
  return i.y1 - i.y0 < 0.8 * size && i.y1 < base - 0.15 * size && i.x1 <= Math.min(...big.map((c) => c.x0)) + 0.5 ? small : [];
}

function fractionIndices(group, up) {
  const size = (c) => c.y1 - c.y0, cy = (c) => (c.y0 + c.y1) / 2;
  group = group.filter((c) => /^[\p{L}\p{N}]$/u.test(c.c));
  if (group.length < 2) return [];
  const big = Math.max(...group.map(size));
  const normal = group.filter((c) => size(c) >= big * 0.9);
  if (normal.length === group.length) return [];
  const middle = median(normal.map(cy));
  return group.filter((c) => !up.has(c) && size(c) < big * 0.9 && cy(c) > middle + big * 0.12);
}

function typesetMath(chars, g) {
  chars = drawnRoots(chars, g);
  const seen = new Set();
  const rules = [];
  for (const [y, a, b] of g.hrules) {
    if (b - a < 3 || b - a > 220) continue;
    const r = [Math.round(y * 10) / 10, Math.round(a * 10) / 10, Math.round(b * 10) / 10];
    if (!seen.has(r.join())) { seen.add(r.join()); rules.push(r); }
  }
  if (!chars.length || !rules.length || rules.length > 500) return chars;
  rules.sort((p, q) => p[0] - q[0] || p[1] - q[1] || p[2] - q[2]);
  const size = (c) => c.y1 - c.y0, cx = (c) => (c.x0 + c.x1) / 2, cy = (c) => (c.y0 + c.y1) / 2;
  const gone = new Set(), put = new Map(), after = new Map();
  const drawn = [];
  const glyph = (c, x0, y0, x1, y1, like, space = 0) => ({ ...like, c, x0, y0, x1, y1, space, newline: false });
  const labels = new Set();
  for (let i = 1; i < chars.length; i++) {
    if (chars[i].c === ")" && "abcdeABCDE".includes(chars[i - 1].c) && chars[i - 1].c.length === 1 && (i < 2 || !/\p{L}/u.test(chars[i - 2].c) ||
      Math.abs(cy(chars[i - 2]) - cy(chars[i - 1])) > size(chars[i - 1]) * 0.5)) { labels.add(i - 1); labels.add(i); }
  }
  const rowGoesOn = (idx, x0, x1, sz, y) => {
    const members = new Set([...idx, ...labels]);
    const mid = median(idx.map((i) => cy(chars[i])));
    const bars = rules.filter(([ry, a, b]) => Math.abs(ry - y) <= 1.5 && !(a === x0 && b === x1));
    return chars.some((c, i) => !members.has(i) && !".,;:".includes(c.c) && Math.abs(cy(c) - mid) < sz * 0.2 &&
      Math.abs(size(c) - sz) <= sz * 0.06 &&
      ((x0 - sz * 1.5 <= c.x1 && c.x1 <= x0 + 0.5) || (x1 - 0.5 <= c.x0 && c.x0 <= x1 + sz * 1.5)) &&
      !bars.some(([, a, b]) => a - 1 <= cx(c) && cx(c) <= b + 1));
  };
  const spills = (idx, x0, x1, y) => {
    const sz = median(idx.map((i) => size(chars[i]))), mid = median(idx.map((i) => cy(chars[i])));
    const bars = rules.filter(([ry, a, b]) => Math.abs(ry - y) <= 1.5 && !(a === x0 && b === x1));
    const members = new Set(idx);
    return chars.some((c, i) => !members.has(i) && Math.abs(cy(c) - mid) < sz * 0.3 && c.x1 > x0 - sz * 1.5 && c.x0 < x1 + sz * 1.5 &&
      !bars.some(([, a, b]) => a - 1 <= cx(c) && cx(c) <= b + 1));
  };
  const walled = (y, x) => g.vrules.some(([vx, vy0, vy1]) => Math.abs(vx - x) <= 1.5 && vy0 - 1.5 <= y && y <= vy1 + 1.5);
  for (const [y, x0, x1] of rules) {
    if (walled(y, x0) && walled(y, x1)) continue;
    const num = [], loose = [];
    let den = [];
    chars.forEach((c, i) => {
      if (gone.has(i) || put.has(i) || !(x0 - 1 <= cx(c) && cx(c) <= x1 + 1)) return;
      if (Math.abs(c.y1 - y) <= size(c) * 0.3 && cy(c) < y) num.push(i);
      else if (Math.abs(c.y0 - y) <= size(c) * 0.3 && cy(c) > y) den.push(i);
      else if (Math.abs(c.y0 - y) <= size(c) * 0.4 && cy(c) > y) loose.push(i);
    });
    if (num.length && loose.length && !den.length) {
      const lsz = median(loose.map((i) => size(chars[i]))), lcy = median(loose.map((i) => cy(chars[i])));
      chars.forEach((c, i) => {
        if (!(x0 - 1 <= cx(c) && cx(c) <= x1 + 1) || loose.includes(i) || num.includes(i) || gone.has(i) || put.has(i)) return;
        if (cy(c) > y && Math.abs(cy(c) - lcy) < lsz * 0.3) loose.push(i);
      });
      if (loose.length <= 8 && !spills(loose, x0, x1, y)) den = loose.sort((a, b) => a - b);
    }
    if (!den.length || num.length > 40 || den.length > 40) continue;
    let raised = [];
    let powers = [];
    if (num.length) {
      const top = Math.min(...num.map((i) => chars[i].y0)), nsz = median(num.map((i) => size(chars[i])));
      chars.forEach((c, i) => {
        if (gone.has(i) || put.has(i) || num.includes(i) || den.includes(i) || !(x0 - 1 <= cx(c) && cx(c) <= x1 + 1)) return;
        if (c.y1 <= y + 0.5 && cy(c) < y - nsz * 0.3 && c.y0 >= top - nsz * 0.4 && size(c) < nsz * 0.9) raised.push(i);
      });
      num.push(...raised);
      for (let k = num.length - 1; k >= 0; k--) if (".,".includes(chars[num[k]].c) && cx(chars[num[k]]) > x1 - 1) num.splice(k, 1);
      num.sort((a, b) => a - b);
      const right = num.length ? Math.max(...num.map((i) => chars[i].x1)) : x0;
      powers = [...put.entries()].filter(([k, grp]) => !gone.has(k) && grp[0].c === FRACTION_START &&
        x0 - 1 <= grp[0].x0 && grp[grp.length - 1].x1 <= x1 + 1 && grp[0].x0 >= right - 3 &&
        top - nsz * 1.2 <= cy(grp[0]) && cy(grp[0]) < y - nsz * 0.3).map(([k]) => k);
    }
    for (let k = den.length - 1; k >= 0; k--) if (".,".includes(chars[den[k]].c) && cx(chars[den[k]]) > x1 - 1) den.splice(k, 1);
    if (!den.length) continue;
    const dsz = median(den.map((i) => size(chars[i]))), low = Math.max(...den.map((i) => chars[i].y1));
    const lowered = [];
    chars.forEach((c, i) => {
      if (gone.has(i) || put.has(i) || num.includes(i) || den.includes(i) || !(x0 - 1 <= cx(c) && cx(c) <= x1 + 1)) return;
      if (c.y0 >= y - 0.5 && cy(c) > y + dsz * 0.3 && c.y1 <= low + dsz * 0.6 && size(c) < dsz * 0.9) lowered.push(i);
    });
    den.push(...lowered);
    const up = new Set(raised.map((i) => chars[i]));
    const down = new Set([num, den].flatMap((part) => fractionIndices(part.map((i) => chars[i]), up)));
    const sz = median([...num, ...den].map((i) => size(chars[i])));
    const span = (part) => Math.max(...part.map((i) => chars[i].x1)) - Math.min(...part.map((i) => chars[i].x0));
    const width = Math.max(...[num, den].filter((p) => p.length).map(span));
    if (num.length) {
      if (x1 - x0 > width + sz * 1.5 || rowGoesOn(num, x0, x1, sz, y) || rowGoesOn(den, x0, x1, sz, y)) continue;
      const first = Math.min(...num, ...den);
      const parts = [[FRACTION_START, chars[first]]];
      for (const part of [num, den]) {
        const group = part.map((i) => chars[i]).sort((a, b) => a.x0 - b.x0);
        const wrap = mathGroup(group) || (part === num && powers.length > 0);
        if (part === den) parts.push([FRACTION_SLASH, chars[first]]);
        if (wrap) parts.push(["(", group[0]]);
        for (const c of group)
          parts.push([up.has(c) ? (mapChars(c.c, SUP_FROM, SUP_TO) ?? c.c) : down.has(c) ? (mapChars(c.c, SUB_FROM, SUB_TO) ?? c.c) : c.c, c]);
        if (part === num)
          for (const k of powers) {
            parts.push(["^", group[0]], ["(", group[0]], ...put.get(k).map((c) => [c.c, c]), [")", group[0]]);
            put.delete(k);
            gone.add(k);
          }
        if (wrap) parts.push([")", group[0]]);
      }
      parts.push([FRACTION_END, chars[first]]);
      const step = (x1 - x0) / parts.length;
      put.set(first, parts.map(([t, like], k) => glyph(t, x0 + k * step, y - sz / 2, x0 + (k + 1) * step - 0.01, y + sz / 2, like, k ? 0 : 1)));
      const stops = [];
      for (let i = 0; i < first; i++) {
        const c = chars[i];
        if (!gone.has(i) && !put.has(i) && ".,;".includes(c.c) && x1 - 1 <= c.x0 && c.x0 <= x1 + sz && Math.abs(cy(c) - y) < sz) stops.push(i);
      }
      put.get(first).push(...stops.map((i) => chars[i]));
      for (const i of stops) gone.add(i);
      for (const i of [...num, ...den]) if (i !== first) gone.add(i);
      drawn.push([x0 - 0.5, y - 0.5, x1 + 0.5, y + 0.5]);
      continue;
    }
    if (x1 - x0 > width + sz * 0.8) continue;
    const top = Math.min(...den.map((i) => chars[i].y0)), bottom = Math.max(...den.map((i) => chars[i].y1));
    const strokes = [
      ...g.vrules.filter(([x, ya, yb]) => x0 - sz * 1.2 <= x && x <= x0 + 2 && ya < bottom && yb > top).map(([x, ya, yb]) => [x, yb - ya]),
      ...g.ink.filter((b) => x0 - sz * 1.2 <= b[0] && b[2] <= x0 + 2 && b[1] < bottom && b[3] > top).map((b) => [b[0], b[3] - b[1]]),
    ];
    const hook = strokes.some(([, h]) => h >= sz * 0.4) ? strokes.map(([x]) => x) : [];
    const closed = g.hrules.some(([yy, a, b]) => bottom - sz * 0.3 <= yy && yy <= bottom + sz * 0.5 &&
      Math.min(b, x1) - Math.max(a, x0) >= (x1 - x0) * 0.5 && a >= x0 - sz * 2 && b <= x1 + sz * 2);
    if (!hook.length || Math.min(...hook) > x0 - sz * 0.12 || closed) continue;
    const group = [...den].sort((a, b) => chars[a].x0 - chars[b].x0);
    if (midWord(group.map((i) => chars[i]), chars, sz)) continue;
    drawn.push([Math.min(...hook) - 1, top - 2, x1 + 1, bottom + 2]);
    const head = chars[group[0]];
    const wrap = mathGroup(group.map((i) => chars[i])) || (group.length > 1 && !group.every((i) => /\d/.test(chars[i].c)));
    const sign = [glyph("√", Math.min(...hook), head.y0, head.x0 - 0.04, head.y1, head, 0)];
    if (wrap) sign.push(glyph("(", head.x0 - 0.03, head.y0, head.x0 - 0.02, head.y1, head));
    put.set(group[0], [...sign, { ...head, space: 0 }]);
    if (wrap) {
      const tail = chars[group[group.length - 1]];
      after.set(group[group.length - 1], [glyph(")", tail.x1 + 0.01, head.y0, tail.x1 + 0.02, head.y1, head)]);
    }
  }
  if (!put.size) return chars;
  const sign = (box) => drawn.some((d) => inside(box, d));
  g.hrules = g.hrules.filter(([y, a, b]) => !sign([a, y, b, y]));
  g.vrules = g.vrules.filter(([x, a, b]) => !sign([x, a, x, b]));
  g.ink = g.ink.filter((b) => !sign(b));
  const out = [];
  chars.forEach((c, i) => {
    if (gone.has(i)) return;
    out.push(...(put.get(i) || [c]), ...(after.get(i) || []));
  });
  return out;
}
const bare = (group) => (group.startsWith("(") && group.endsWith(")") ? group.slice(1, -1) : group);
const FRACTION_RE = /⁣?(\((?:[^()]|\([^()]*\))*\)|[^\s()⁄⁤⁣]+)⁄(\((?:[^()]|\([^()]*\))*\)|[^\s()⁄⁤⁣]*[^\s()⁄⁤⁣.,;:])⁤?/g;
const INNER_FRACTION_RE = /⁣([^\s()⁄⁤⁣]+)⁄([^\s()⁄⁤⁣]*[^\s()⁄⁤⁣.,;:])⁤/g;
function mathLatex(text) {
  const frac = (_, a, b) => `\\frac{${bare(a)}}{${bare(b)}}`;
  text = sqrtArgs(text);
  for (let k = 0; k < 3; k++) {
    const inner = text.replace(INNER_FRACTION_RE, frac);
    if (inner === text) break;
    text = inner;
  }
  return text.replace(FRACTION_RE, frac).replace(/\^\((\\frac\{[^{}]*\}\{[^{}]*\})\)/g, "^{$1}");
}
const operatorGaps = (t) => t
  .replace(/(?<=[\p{L}\d)\]²³])([=+−<>≤≥≠]) (?=\S)/gu, " $1 ")
  .replace(/(?<=\S) ([=+−<>≤≥≠])(?=[\p{L}\d(\[√])/gu, " $1 ");

export function segmentsText(segs) {
  return operatorGaps(plainMath(segs
    .map(([kind, text]) => {
      if (kind === "n") return text;
      const tail = /\s$/.test(text) ? " " : "";
      const core = text.trim();
      if (kind === "sup" && /[oº]$/.test(core) && !/\p{L}/u.test(core.slice(-2, -1))) {
        const head = core.slice(0, -1);
        return (head ? (mapChars(head, SUP_FROM, SUP_TO) ?? `^(${head})`) : "") + "°" + tail;
      }
      const state = kind === "sub" ? /\((s|l|ℓ|g|aq|v|c)\)$/.exec(text.trim()) : null;
      if (state) {
        const head = text.trim().slice(0, state.index);
        const lowered = head ? mapChars(head, SUB_FROM, SUB_TO) : "";
        if (lowered !== null) return lowered + state[0] + tail;
      }
      const conv = kind === "sup" ? mapChars(text, SUP_FROM, SUP_TO) : mapChars(text, SUB_FROM, SUB_TO);
      if (conv !== null) return conv + tail;
      const t = text.trim();
      const mark = kind === "sup" ? "^" : "_";
      return (t.length === 1 ? mark + t : `${mark}(${t})`) + tail;
    })
    .join("")));
}
const INDEX_RUN = new RegExp("[" + SUB_TO + "]+", "gu");
function segmentsLatex(segs) {
  return tidyLatex(segs
    .map(([kind, text]) => {
      let body = mathLatex(latexEscape(kind === "n" ? text : text.trim()));
      if (kind === "n") body = body.replace(INDEX_RUN, (run) => "_{" + mapChars(run, SUB_TO, SUB_FROM) + "}");
      return kind === "n" ? body : (kind === "sup" ? "^{" : "_{") + body + "}" + (/\s$/.test(text) ? " " : "");
    })
    .join("")
    .replace(/\s+/g, " ")
    .trim());
}
function tidyLatex(t) {
  const BIG = /\\(sum|prod)(?![_^a-zA-Z])/;
  const m = /\s_\{([^{}]{1,8})\}$/.exec(t);
  if (m && BIG.test(t.slice(0, m.index))) t = t.slice(0, m.index).replace(BIG, (_, op) => `\\${op}_{${m[1]}}`).trimEnd();
  return latexRepair(t.replace(/(?<![\\A-Za-z])(log|ln|sin|cos|tan|exp|lim)(?![A-Za-z])/g, "\\$1"));
}

class Span {
  constructor(chars, fonts, rotated = false) {
    this.chars = chars;
    this.fonts = fonts;
    this.x0 = Math.min(...chars.map((c) => c.x0));
    this.x1 = Math.max(...chars.map((c) => c.x1));
    this.y0 = Math.min(...chars.map((c) => c.y0));
    this.y1 = Math.max(...chars.map((c) => c.y1));
    this.size = modeSize(chars);
    const f = chars.map((c) => fonts[c.font]);
    const n = f.length;
    this.bold = f.filter((x) => x.bold).length > n * 0.6;
    this.italic = f.filter((x) => x.italic).length > n * 0.6;
    this.mono = f.filter((x) => x.mono).length > n * 0.8;
    this.math = f.filter((x) => x.math).length / n;
    this.segments = rotated
      ? [["n", chars.map((c, i) => (c.space && i ? " " : "") + c.c).join("")]]
      : segmentsOf(chars, this.size);
    this.text = segmentsText(this.segments);
  }
  get width() { return this.x1 - this.x0; }
  get height() { return this.y1 - this.y0; }
}

// The arrow of a vector, a glyph of its own over its letter on the line above: onto the
// letter ("F⃗"), or out when no letter is under it (see layout._vector_arrows).
// "REDAÇÃO" in an ENEM 2025 heading: the "Ã" has a box smaller than its neighbours', inside
// theirs; it takes theirs (see layout._accented_capitals).
const ACCENTED_CAPITAL = new Set("ÀÁÂÃÄÇÈÉÊËÌÍÎÏÑÒÓÔÕÖÙÚÛÜ");
function accentedCapitals(chars) {
  for (let k = 1; k < chars.length - 1; k++) {
    const a = chars[k - 1], c = chars[k], b = chars[k + 1];
    const upper = (x) => x.c.length === 1 && x.c !== x.c.toLowerCase();
    if (!ACCENTED_CAPITAL.has(c.c.toUpperCase()) || !upper(a) || !upper(b)) continue;
    if (c.space || b.space || c.newline || b.newline) continue;
    if (Math.abs(a.y0 - b.y0) > 0.5 || Math.abs(a.y1 - b.y1) > 0.5) continue;
    c.c = c.c.toUpperCase();
    if (c.y1 - c.y0 < (a.y1 - a.y0) * 0.85 && a.y0 - 0.5 <= c.y0 && c.y1 <= a.y1 + 0.5) { c.y0 = a.y0; c.y1 = a.y1; }
  }
}
function vectorArrows(chars) {
  const arrows = chars.filter((c) => c.c === VECTOR_ARROW);
  if (!arrows.length) return chars;
  for (const a of arrows) {
    const acy = (a.y0 + a.y1) / 2;
    const under = chars.filter((c) => /^\p{L}/u.test(c.c) && Math.min(c.x1, a.x1 + 1) - Math.max(c.x0, a.x0 - 1) > 0 &&
      (c.y0 + c.y1) / 2 > acy && c.y0 - a.y1 >= -(c.y1 - c.y0) * 0.6 && c.y0 - a.y1 <= (c.y1 - c.y0) * 0.8);
    if (under.length) {
      const base = under.reduce((m, c) => (c.y0 - a.y1 < m.y0 - a.y1 ? c : m));
      base.c += VECTOR_ARROW;
    }
  }
  return chars.filter((c) => c.c !== VECTOR_ARROW);
}

function dropCaps(chars) {
  if (chars.length < 20) return chars;
  const typical = median(chars.map(charSize));
  let out = chars;
  for (let i = 0; i < chars.length - 1; i++) {
    const c = chars[i], n = chars[i + 1];
    if (charSize(c) < typical * 2.2 || !/\p{L}/u.test(c.c)) continue;
    const ncy = (n.y0 + n.y1) / 2;
    if (charSize(n) > typical * 1.5 || !(c.y0 <= ncy && ncy <= c.y1) || !(n.x0 - c.x1 >= -1 && n.x0 - c.x1 <= typical * 1.5)) continue;
    const beside = chars.slice(i + 2, i + 600).some((o) => {
      const cy = (o.y0 + o.y1) / 2;
      return charSize(o) <= typical * 1.5 && n.y1 < cy && cy < c.y1 && c.x1 - 1 <= o.x0 && o.x0 <= c.x1 + typical * 1.5;
    });
    if (!beside) continue;
    if (out === chars) out = [...chars];
    const w = charSize(n) * 0.7;
    out[i] = { ...c, x0: n.x0 - w - 0.1, y0: n.y0, x1: n.x0 - 0.1, y1: n.y1 };
  }
  return out;
}

function buildSpans(chars, fonts, guttersOut = []) {
  chars = dropCaps(chars);
  const raw = [];
  let cur = [];
  for (const ch of chars) {
    if (cur.length) {
      const last = cur[cur.length - 1];
      const overlap = Math.min(last.y1, ch.y1) - Math.max(last.y0, ch.y0);
      const small = Math.min(charSize(last), charSize(ch));
      const sameLine = overlap >= small * 0.35 && ch.x0 >= last.x0 - small * 0.5;
      if (!sameLine || (ch.newline && !(overlap >= small * 0.8))) {
        raw.push(cur);
        cur = [];
      }
    }
    cur.push(ch);
  }
  if (cur.length) raw.push(cur);

  const lines = mergeFragments(raw);
  const runs = [];
  for (const line of lines) {
    const size = Math.max(median(line.map(charSize)), 4);
    let from = 0;
    for (let i = 1; i <= line.length; i++) {
      if (i < line.length && line[i].x0 - line[i - 1].x1 <= size * 0.5) continue;
      const run = line.slice(from, i);
      runs.push([run[0].x0, Math.min(...run.map((c) => c.y0)), Math.max(...run.map((c) => c.x1)), Math.max(...run.map((c) => c.y1))]);
      from = i;
    }
  }
  const gaps = pageGutters(runs);
  guttersOut.push(...gaps);
  const spans = [];
  for (let line of lines) {
    line = composeAccents(line);
    const size = Math.max(median(line.map(charSize)), 4);
    const wordGaps = [];
    for (let i = 1; i < line.length; i++) {
      const g = line[i].x0 - line[i - 1].x1;
      if (line[i].space || g > size * WORD_GAP_EM) wordGaps.push(g);
    }
    const typical = wordGaps.length >= 3 ? median(wordGaps) : 0;
    const spaced = line.filter((c) => c.space === 2).length >= 3;
    let piece = [line[0]];
    for (let i = 1; i < line.length; i++) {
      const prev = line[i - 1], ch = line[i];
      const gap = ch.x0 - prev.x1;
      let wide = gap > size * SPAN_GAP_EM && (gap > typical * 2.2 || gap > size * JUSTIFIED_GAP_EM);
      if (ch.space === 2 && gap < size * JUSTIFIED_GAP_EM) wide = false;
      if (spaced && ch.space !== 2 && gap > size * SPAN_GAP_EM) wide = true;
      if (gaps.some(([g0, g1]) => prev.x1 <= g0 + 2.5 && ch.x0 >= g1 - 2.5)) wide = true;
      if (wide) {
        spans.push(new Span(piece, fonts));
        piece = [];
      }
      piece.push(ch);
    }
    spans.push(new Span(piece, fonts));
  }
  return joinMarkers(spans, gaps);
}

const SPACING_ACCENTS = {
  "´": "́", "ˊ": "́", "ˋ": "̀", "˜": "̃", "ˆ": "̂",
  "¨": "̈", "¸": "̧", "˚": "̊", "ˇ": "̌", "˘": "̆",
  "˙": "̇", "¯": "̄", "ˉ": "̄", "˝": "̋", "˛": "̨",
};
for (let c = 0x300; c < 0x370; c++) SPACING_ACCENTS[String.fromCharCode(c)] = String.fromCharCode(c);
const BELOW_ACCENTS = new Set(["̧", "̨"]);
function composeAccent(base, accent) {
  const mark = SPACING_ACCENTS[accent];
  if (!mark || !base || !/\p{L}$/u.test(base)) return null;
  const composed = (base.slice(-1) + mark).normalize("NFC");
  return [...composed].length === 1 ? base.slice(0, -1) + composed : null;
}
function composeAccents(line) {
  if (!line.some((c) => SPACING_ACCENTS[c.c])) return line;
  const out = [...line];
  for (let i = 0; i < out.length; ) {
    const acc = out[i];
    if (!SPACING_ACCENTS[acc.c]) { i++; continue; }
    let best = null, bestScore = 0;
    for (const j of [i - 1, i + 1]) {
      if (j < 0 || j >= out.length || composeAccent(out[j].c, acc.c) === null) continue;
      const base = out[j];
      const overlap = Math.min(base.x1, acc.x1 + 0.5) - Math.max(base.x0, acc.x0 - 0.5);
      const near = Math.max(base.x0 - acc.x1, acc.x0 - base.x1) < Math.max(charSize(acc), 4) * 0.3;
      const prefer = (j > i) === BELOW_ACCENTS.has(SPACING_ACCENTS[acc.c]);
      const score = (overlap > 0 ? overlap : near ? 0.5 : 0) + (prefer ? 0.01 : 0);
      if ((overlap > 0 || near) && score > bestScore) { best = j; bestScore = score; }
    }
    if (best === null) { i++; continue; }
    out[best].c = composeAccent(out[best].c, acc.c);
    out.splice(i, 1);
    const nxt = out[best + 1];
    if (nxt && nxt.x0 - out[best].x1 < Math.max(charSize(nxt), 4) * 0.15) nxt.space = 0;
  }
  return out;
}

function orderLine(fragments) {
  if (fragments.length === 1) return [...fragments[0]].sort((a, b) => a.x0 - b.x0);
  const sizes = fragments.map((f) => median(f.map(charSize)));
  const main = Math.max(...sizes);
  const base = fragments.filter((_, i) => sizes[i] > main * 0.85).flat();
  const keyed = [];
  fragments.forEach((f, i) => {
    let anchor = null;
    if (sizes[i] <= main * 0.85 && base.length) {
      const x0 = Math.min(...f.map((c) => c.x0)), x1 = Math.max(...f.map((c) => c.x1));
      const y0 = Math.min(...f.map((c) => c.y0)), y1 = Math.max(...f.map((c) => c.y1));
      const stacked = base.filter((c) => {
        const cx = (c.x0 + c.x1) / 2;
        return x0 <= cx && cx <= x1 && Math.min(c.y1, y1) - Math.max(c.y0, y0) < (y1 - y0) * 0.3;
      });
      if (stacked.length) anchor = Math.max(...stacked.map((c) => c.x1)) - 0.01;
    }
    for (const c of f) keyed.push([anchor === null ? [c.x0, 0, 0] : [anchor, 1, c.x0], c]);
  });
  keyed.sort(([a], [b]) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
  return keyed.map(([, c]) => c);
}

function mergeFragments(lines) {
  if (lines.length < 2) return lines.map((ln) => orderLine([ln]));
  const boxes = lines.map((ln) => [
    Math.min(...ln.map((c) => c.x0)), Math.min(...ln.map((c) => c.y0)),
    Math.max(...ln.map((c) => c.x1)), Math.max(...ln.map((c) => c.y1)),
  ]);
  const sizes = lines.map((ln) => median(ln.map(charSize)));
  const mids = lines.map((ln) => {
    const top = Math.max(...ln.map(charSize));
    return median(ln.filter((c) => charSize(c) >= top * 0.85).map((c) => (c.y0 + c.y1) / 2));
  });
  const counts = lines.map((ln) => ln.length), mainLen = lines.map((ln) => ln.length);
  const byPlace = (a, b) => boxes[a][1] - boxes[b][1] || boxes[a][0] - boxes[b][0];
  const all = lines.map((_, i) => i);
  const mains = all.filter((i) => counts[i] > 6).sort(byPlace);
  const typical = median((mains.length ? mains : all).map((i) => sizes[i]));
  const plain = new Set(all.filter((i) => counts[i] <= 6 && sizes[i] >= typical * 0.95));
  const order = [...mains, ...[...plain].sort(byPlace), ...all.filter((i) => counts[i] <= 6 && !plain.has(i)).sort(byPlace)];
  const merged = [];
  const out = new Map();
  for (const i of order) {
    const bi = boxes[i];
    const short = lines[i].length <= 6;
    let target = null, best = -Infinity;
    for (const j of short ? merged : merged.slice(-6)) {
      const bj = boxes[j];
      const hi = bi[3] - bi[1], hj = bj[3] - bj[1];
      const h = Math.min(hi, hj);
      const overlap = Math.min(bi[3], bj[3]) - Math.max(bi[1], bj[1]);
      if (overlap <= 0) continue;
      const touching = bi[0] <= bj[2] + h * SPAN_GAP_EM && bj[0] <= bi[2] + h * SPAN_GAP_EM;
      const level = Math.abs(mids[i] - mids[j]) <= Math.min(sizes[i], sizes[j]) * 0.35;
      if (overlap >= h * 0.7 && touching && level) {
        if (!short) { target = j; break; }
        if (overlap / h + 1 > best) [target, best] = [j, overlap / h + 1];
        continue;
      }
      const small = hi <= hj ? i : j;
      const big = small === i ? j : i;
      const script = sizes[small] <= sizes[big] * 0.85 || counts[small] <= 6;
      const lone = counts[small] <= 6 && overlap >= h * 0.35;
      if (plain.has(i) || !((h <= Math.max(hi, hj) * 0.8 || lone) && overlap >= h * 0.2 && script)) continue;
      if (!short) {
        if (bi[0] <= bj[2] + h * 0.4 && bj[0] <= bi[2] + h * 0.4) { target = j; break; }
        continue;
      }
      const glyphs = out.get(j).flat();
      const near = glyphs.some((c) => Math.max(c.x0 - bi[2], bi[0] - c.x1, 0) <= h * 0.5);
      const reach = Math.max(0.8, (bi[2] - bi[0]) * 0.12);
      const clash = glyphs.some((c) => Math.min(c.x1, bi[2]) - Math.max(c.x0, bi[0]) > reach);
      const score = overlap / h - (clash ? 1 : 0);
      if (near && score > best) [target, best] = [j, score];
    }
    if (target === null) {
      merged.push(i);
      out.set(i, [lines[i]]);
    } else {
      out.get(target).push(lines[i]);
      counts[target] += lines[i].length;
      if (sizes[i] > sizes[target] * 1.05 || (sizes[i] >= sizes[target] * 0.98 && lines[i].length > mainLen[target])) {
        sizes[target] = sizes[i]; mids[target] = mids[i]; mainLen[target] = lines[i].length;
      }
      const bj = boxes[target];
      boxes[target] = [Math.min(bj[0], bi[0]), Math.min(bj[1], bi[1]), Math.max(bj[2], bi[2]), Math.max(bj[3], bi[3])];
    }
  }
  merged.sort(byPlace);
  for (let k = 0; k < merged.length;) {
    const a = merged[k];
    const b = merged.slice(k + 1).find((x) => {
      const size = Math.min(sizes[a], sizes[x]);
      return Math.abs(mids[a] - mids[x]) <= size * 0.2 && Math.abs(sizes[a] - sizes[x]) <= size * 0.15 &&
        Math.max(boxes[x][0] - boxes[a][2], boxes[a][0] - boxes[x][2]) <= size * 0.9;
    });
    if (b === undefined) { k++; continue; }
    out.get(a).push(...out.get(b));
    out.delete(b);
    const ba = boxes[a], bb = boxes[b];
    boxes[a] = [Math.min(ba[0], bb[0]), Math.min(ba[1], bb[1]), Math.max(ba[2], bb[2]), Math.max(ba[3], bb[3])];
    merged.splice(merged.indexOf(b), 1);
  }
  return merged.map((i) => orderLine(out.get(i)));
}
const isMarker = (text) => {
  const t = text.trim();
  return (t.length === 1 && BULLETS.has(t)) || new RegExp(ENUM.source + "$").test(t);
};

function joinMarkers(spans, gaps = []) {
  const out = [];
  const left = spans.length ? Math.min(...spans.map((s) => s.x0)) : 0;
  for (let i = 0; i < spans.length; i++) {
    const s = spans[i];
    if (i + 1 < spans.length && isMarker(s.text)) {
      const nxt = spans[i + 1];
      const sameRow = Math.min(s.y1, nxt.y1) - Math.max(s.y0, nxt.y0) > Math.min(s.height, nxt.height) * 0.4;
      const overGutter = gaps.some(([g0, g1]) => s.x1 <= g0 + 2.5 && nxt.x0 >= g1 - 2.5 && g0 - left >= 100);
      const tick = /^[\d.,−-]+$/.test(nxt.text.trim()) && Math.abs(nxt.size - s.size) > s.size * 0.1;
      if (sameRow && !overGutter && !tick && nxt.x0 - s.x1 >= 0 && nxt.x0 - s.x1 < Math.max(s.size, 6) * 4) {
        nxt.chars[0].space = 2;
        out.push(new Span([...s.chars, ...nxt.chars], s.fonts));
        i++;
        continue;
      }
    }
    out.push(s);
  }
  return out;
}

function atom(kind, x0, y0, x1, y1, extra = {}) {
  return { kind, x0, y0, x1, y1, ...extra };
}
function core(a) {
  if (a.kind !== "span") return [a.y0, a.y1];
  const pad = (a.y1 - a.y0) * 0.22;
  return [a.y0 + pad, a.y1 - pad];
}
function bandsOf(items) {
  const sorted = [...items].sort((a, b) => core(a)[0] - core(b)[0]);
  const bands = [];
  let bottom = -Infinity;
  for (const a of sorted) {
    const [top, bot] = core(a);
    if (bands.length && top < bottom) {
      bands[bands.length - 1].push(a);
      bottom = Math.max(bottom, bot);
    } else {
      bands.push([a]);
      bottom = bot;
    }
  }
  return bands;
}
function gutters(items, minGap) {
  const ivs = items.map((a) => [a.x0, a.x1]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const gaps = [];
  let end = ivs[0][1];
  for (const [x0, x1] of ivs.slice(1)) {
    if (x0 - end >= minGap) gaps.push([end, x0]);
    end = Math.max(end, x1);
  }
  return gaps;
}
function textLike(side) {
  if (side.some((a) => a.kind !== "span")) return true;
  const lengths = side.map((a) => a.span.text.length);
  return lengths.length > 0 && median(lengths) >= TEXT_LIKE_CHARS;
}
function tableRow(band) {
  const spans = band.filter((a) => a.kind === "span").map((a) => a.span);
  return spans.length >= 3 && spans.length === band.length && spans.every((s) => s.text.length < TEXT_LIKE_CHARS);
}
function splitColumns(items, minGap, pageGaps = [], proseGaps = []) {
  if (items.length < 2) return null;
  const cols = [];
  let rest = items;
  const gs = gutters(items, minGap);
  const rows = gs.length ? bandsOf(items).map((b) => (tableRow(b) ? b : null)) : [];
  for (const [g0, g1] of gs) {
    const left = rest.filter((a) => a.x1 <= g0 + 0.01);
    const right = rest.filter((a) => a.x0 >= g1 - 0.01);
    const across = rows.map((row) => !!row && row.some((a) => a.x1 <= g0 + 0.01) && row.some((a) => a.x0 >= g1 - 0.01));
    let run = 0, longest = 0;
    for (const hit of across) { run = hit ? run + 1 : 0; longest = Math.max(longest, run); }
    const cutsTable = longest >= 3 || (across.length > 0 && across.every(Boolean));
    const known = (textLike(left) || textLike(right)) && !across.some(Boolean) && pageGaps.some(([a, b]) => Math.min(b, g1) - Math.max(a, g0) >= (b - a) * 0.5);
    const flush = right.length > 0 && proseGaps.some(([a, b]) => Math.min(b, g1) - Math.max(a, g0) >= (b - a) * 0.5 && Math.abs(Math.min(...right.map((x) => x.x0)) - b) <= 3);
    if (left.length && right.length && !cutsTable && (known || (textLike(left) && textLike(right)) || flush)) {
      cols.push(left);
      rest = right;
    }
  }
  if (!cols.length) return null;
  cols.push(rest);
  return cols;
}
function proseGutters(spans, gaps) {
  return gaps.filter(([a, b]) => Math.min(
    spans.filter((s) => s.x1 <= a + 3 && s.text.length >= PROSE_LINE_CHARS).length,
    spans.filter((s) => s.x0 >= b - 3 && s.text.length >= PROSE_LINE_CHARS).length) >= 5);
}
function straddlesProseGutter(band, proseGaps) {
  return proseGaps.some(([a, b]) => {
    const right = band.filter((x) => x.x0 >= b - 3).map((x) => x.x0);
    return right.length > 0 && Math.abs(Math.min(...right) - b) <= 3 && band.some((x) => x.x1 <= a + 3) && !band.some((x) => x.x0 < a && x.x1 > b);
  });
}
function inProseColumn(band, proseGaps) {
  return proseGaps.some(([a, b]) => band.every((x) => x.x1 <= a + 3) || band.every((x) => x.x0 >= b - 3));
}
function headingOverWide(band, above, below) {
  if (band.length !== 1 || !band[0].span || !band[0].span.bold || !below.length || !above.length) return false;
  const a = band[0];
  const width = Math.max(...above.map((x) => x.x1)) - Math.min(...above.map((x) => x.x0));
  const wide = below.some((x) => x.x1 - x.x0 >= width * 0.8);
  return wide && a.x1 - a.x0 < width * 0.4 && a.y0 - Math.max(...above.map((x) => x.y1)) >= (a.y1 - a.y0) * 0.8;
}
function raisedLatex(t) {
  return scriptStyle(t.replace(new RegExp(`([${SUP_TO}]+)|([${SUB_TO}]+)`, "gu"), (m, up, down) => up
    ? `^{${[...up].map((c) => SUP_FROM[[...SUP_TO].indexOf(c)]).join("")}}`
    : `_{${[...down].map((c) => SUB_FROM[[...SUB_TO].indexOf(c)]).join("")}}`));
}
function readingOrder(items, minGap, pageGaps = [], proseGaps = []) {
  if (!items.length) return [];
  if (items.length === 1) return [items];
  const cols = splitColumns(items, minGap, pageGaps, proseGaps);
  if (cols) return cols.flatMap((c) => readingOrder(c, minGap, pageGaps, proseGaps));
  const bands = bandsOf(items);
  if (bands.length === 1) return [[...items].sort((a, b) => a.x0 - b.x0)];
  const groups = [bands[0]];
  for (let k = 1; k < bands.length; k++) {
    const band = bands[k];
    const last = groups[groups.length - 1];
    const union = [...last, ...band];
    const ahead = bands.slice(k + 1, k + 3).flat();
    if (tableRow(band) && !tableRow(last.slice(-1)) && !straddlesProseGutter(band, proseGaps) && !inProseColumn(band, proseGaps)) groups.push(band);
    else if (headingOverWide(band, last, bands[k + 1] || [])) groups.push(band);
    else if (splitColumns(union, minGap, pageGaps, proseGaps) || (ahead.length && splitColumns([...union, ...ahead], minGap, pageGaps, proseGaps))) groups[groups.length - 1] = union;
    else groups.push(band);
  }
  const out = [];
  for (const g of groups) {
    if (g.length === items.length) out.push(...bandsOf(g).map((b) => b.sort((a, c) => a.x0 - c.x0)));
    else out.push(...readingOrder(g, minGap, pageGaps, proseGaps));
  }
  return out;
}

function cluster(values, tol) {
  const out = [];
  for (const v of [...values].sort((a, b) => a - b)) {
    if (out.length && v - out[out.length - 1][out[out.length - 1].length - 1] <= tol) out[out.length - 1].push(v);
    else out.push([v]);
  }
  return out.map((c) => sum(c) / c.length);
}
function mergeRules(rules) {
  const sorted = [...rules].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const out = [];
  for (const [pos, a, b] of sorted) {
    const r = out.slice(-8).find((r) => Math.abs(r[0] - pos) <= 1.5 && a <= r[2] + 2 && b >= r[1] - 2);
    if (r) { r[1] = Math.min(r[1], a); r[2] = Math.max(r[2], b); }
    else out.push([pos, a, b]);
  }
  return out;
}
function proseBetween(spans, x0, x1, ya, yb) {
  return spans.some((s) => {
    const cx = (s.x0 + s.x1) / 2, cy = (s.y0 + s.y1) / 2;
    if (!(x0 <= cx && cx <= x1 && ya < cy && cy < yb)) return false;
    return s.text.split(/\s+/).filter((w) => w.length >= 2 && /^\p{L}/u.test(w)).length >= 7;
  });
}
function withoutLabelFrames(H, V, spans) {
  if (!spans.length) return [H, V];
  const dropH = new Set(), dropV = new Set();
  H.forEach(([ty, tx0, tx1], i) => H.forEach(([by, bx0, bx1], j) => {
    if (!(by - ty > 6 && by - ty < 60 && Math.abs(bx0 - tx0) <= 3 && Math.abs(bx1 - tx1) <= 3)) return;
    const sides = [tx0, tx1].map((x) => V.map((v, k) => [v, k])
      .filter(([[vx, vy0, vy1]]) => Math.abs(vx - x) <= 3 && Math.abs(vy0 - ty) <= 3 && Math.abs(vy1 - by) <= 3).map(([, k]) => k));
    if (!sides[0].length || !sides[1].length) return;
    const inner = V.some(([vx, vy0, vy1]) => tx0 + 3 < vx && vx < tx1 - 3 && vy0 >= ty - 3 && vy1 <= by + 3) ||
      H.some(([hy, hx0, hx1]) => ty + 2 < hy && hy < by - 2 && hx0 >= tx0 - 3 && hx1 <= tx1 + 3);
    if (inner) return;
    const inside = spans.filter((s) => { const cx = (s.x0 + s.x1) / 2, cy = (s.y0 + s.y1) / 2;
      return tx0 <= cx && cx <= tx1 && ty <= cy && cy <= by; }).map((s) => (s.y0 + s.y1) / 2);
    if (cluster(inside, 3).length <= 1) { dropH.add(i); dropH.add(j); dropV.add(sides[0][0]); dropV.add(sides[1][0]); }
  }));
  if (!dropH.size) return [H, V];
  return [H.filter((_, i) => !dropH.has(i)), V.filter((_, k) => !dropV.has(k))];
}
function ruledRegions(g, spans = []) {
  const [H, V] = withoutLabelFrames(mergeRules(g.hrules), mergeRules(g.vrules), spans);
  if (H.length < 2) return [];
  const n = H.length + V.length;
  const parent = [...Array(n).keys()];
  const find = (i) => { while (parent[i] !== i) { parent[i] = parent[parent[i]]; i = parent[i]; } return i; };
  const tol = 2.5;
  H.forEach(([hy, hx0, hx1], i) => V.forEach(([vx, vy0, vy1], j) => {
    if (hx0 - tol <= vx && vx <= hx1 + tol && vy0 - tol <= hy && hy <= vy1 + tol) parent[find(i)] = find(H.length + j);
  }));
  const gridded = new Set(V.map((_, j) => find(H.length + j)));
  for (let i = 0; i < H.length; i++)
    for (let j = i + 1; j < H.length; j++) {
      const a = H[i], b = H[j];
      if (gridded.has(find(i)) || gridded.has(find(j))) continue;
      const lo = Math.min(a[0], b[0]), hi = Math.max(a[0], b[0]);
      const imageBetween = g.images.some((im) => im[1] < hi && im[3] > lo);
      if (Math.abs(a[1] - b[1]) <= 4 && Math.abs(a[2] - b[2]) <= 4 && a[2] - a[1] > 30 &&
          !imageBetween && !proseBetween(spans, a[1], a[2], lo, hi)) parent[find(i)] = find(j);
    }
  const comps = new Map();
  for (let i = 0; i < n; i++) {
    const r = find(i);
    if (!comps.has(r)) comps.set(r, []);
    comps.get(r).push(i);
  }
  const out = [];
  for (const members of comps.values()) {
    const hs = members.filter((i) => i < H.length).map((i) => H[i]);
    const vs = members.filter((i) => i >= H.length).map((i) => V[i - H.length]);
    if (hs.length < 2) continue;
    const x0 = Math.min(...hs.map((h) => h[1]), ...vs.map((v) => v[0]));
    const x1 = Math.max(...hs.map((h) => h[2]), ...vs.map((v) => v[0]));
    const y0 = Math.min(...hs.map((h) => h[0]), ...vs.map((v) => v[1]));
    const y1 = Math.max(...hs.map((h) => h[0]), ...vs.map((v) => v[2]));
    if (x1 - x0 < 30 || y1 - y0 < 8) continue;
    const byPos = [...hs].sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
    const top = byPos[0], bottom = byPos[byPos.length - 1];
    if (vs.length && Math.max(top[2] - top[1], bottom[2] - bottom[1]) < (x1 - x0) * 0.7) continue;
    const xs = cluster([...vs.map((v) => v[0]), x0, x1], 3);
    out.push({ bbox: [x0, y0, x1, y1], xs, ys: cluster([...hs.map((h) => h[0]), y0, y1], 2), realV: xs.length >= 3 });
  }
  return out;
}
function charsText(chars) {
  if (!chars.length) return "";
  const cy = (c) => (c.y0 + c.y1) / 2;
  const sorted = [...chars].sort((a, b) => cy(a) - cy(b) || a.x0 - b.x0);
  const lines = [[sorted[0]]];
  for (const ch of sorted.slice(1)) {
    const last = lines[lines.length - 1];
    const ref = median(last.map(cy));
    if (Math.abs(cy(ch) - ref) <= Math.max(charSize(ch), charSize(last[0])) * 0.45) last.push(ch);
    else lines.push([ch]);
  }
  return lines
    .map((ln) => { ln.sort((a, b) => a.x0 - b.x0); return segmentsText(segmentsOf(ln, modeSize(ln))).trim(); })
    .filter(Boolean)
    .join("\n");
}
function wordsOf(span) {
  const size = Math.max(span.size, 4);
  const words = [];
  let cur = [span.chars[0]];
  for (let i = 1; i < span.chars.length; i++) {
    const prev = span.chars[i - 1], ch = span.chars[i];
    const gap = ch.x0 - prev.x1;
    if (ch.space === 2 || gap > size * 0.25 || (ch.space && gap > size * 0.1)) { words.push(cur); cur = []; }
    cur.push(ch);
  }
  words.push(cur);
  return words.map((chars) => ({
    chars, x0: chars[0].x0, x1: Math.max(...chars.map((c) => c.x1)),
    cy: median(chars.map((c) => (c.y0 + c.y1) / 2)),
  }));
}
function projectionColumns(spans, x0, x1) {
  const bands = bandsOf(spans.map((s) => atom("span", s.x0, s.y0, s.x1, s.y1, { span: s })))
    .map((band) => band.flatMap((a) => wordsOf(a.span)));
  const typical = median(bands.map((b) => b.length));
  const body = bands.filter((b) => b.length >= typical * 0.5 && b.length >= 2);
  const words = (body.length >= 2 ? body : bands).flat();
  const minGap = Math.max(3, median(spans.map((s) => s.size)) * 0.55);
  const ivs = words.map((w) => [w.x0, w.x1]).sort((a, b) => a[0] - b[0]);
  const bounds = [x0];
  let end = ivs[0][1];
  for (const [a, b] of ivs.slice(1)) {
    if (a - end >= minGap) bounds.push((a + end) / 2);
    end = Math.max(end, b);
  }
  bounds.push(x1);
  return bounds;
}
function bucket(v, edges) {
  if (v < edges[0] - 1 || v > edges[edges.length - 1] + 1) return null;
  for (let i = 0; i < edges.length - 1; i++) if (v <= edges[i + 1]) return i;
  return edges.length - 2;
}
function gridRows(words, xs, ys) {
  const ncol = xs.length - 1, nrow = ys.length - 1;
  const cells = Array.from({ length: nrow }, () => Array.from({ length: ncol }, () => []));
  for (const w of words) {
    const r = bucket(w.cy, ys), c = bucket((w.x0 + w.x1) / 2, xs);
    if (r !== null && c !== null) cells[r][c].push(...w.chars);
  }
  let rows = cells.map((row) => row.map(charsText)).filter((row) => row.some(Boolean));
  if (rows.length) {
    const keep = [...Array(ncol).keys()].filter((j) => rows.some((r) => r[j]));
    rows = rows.map((r) => keep.map((j) => r[j]));
  }
  return rows;
}
function tableBlock(bbox, rows) {
  if (rows.length < 2 || Math.max(...rows.map((r) => r.length)) < 2) return null;
  if (sum(rows.map((r) => r.filter(Boolean).length)) < 3) return null;
  return newBlock("table", bbox, { text: rows.map((r) => r.map((c) => c.replace(/\n/g, " ")).join(" | ")).join("\n"), rows });
}
function bandRows(spans) {
  const bands = bandsOf(spans.map((s) => atom("span", s.x0, s.y0, s.x1, s.y1, { span: s })));
  const edges = [Math.min(...bands[0].map((a) => a.y0))];
  for (let i = 1; i < bands.length; i++)
    edges.push((Math.max(...bands[i - 1].map((a) => a.y1)) + Math.min(...bands[i].map((a) => a.y0))) / 2);
  edges.push(Math.max(...bands[bands.length - 1].map((a) => a.y1)));
  return edges;
}
function looksUnruledRows(spans, ys) {
  for (let k = 0; k < ys.length - 1; k++) {
    const ins = spans.filter((s) => ys[k] <= (s.y0 + s.y1) / 2 && (s.y0 + s.y1) / 2 <= ys[k + 1]);
    const bands = bandsOf(ins.map((s) => atom("span", s.x0, s.y0, s.x1, s.y1, { span: s })));
    if (bands.length >= 3 && bands.filter((b) => b.length >= 2).length >= 3) return true;
  }
  return false;
}
function logicalRows(spans, ys, xs) {
  const edges = [...ys];
  for (let k = 0; k < ys.length - 1; k++) {
    const ins = spans.filter((s) => ys[k] <= (s.y0 + s.y1) / 2 && (s.y0 + s.y1) / 2 <= ys[k + 1]);
    if (ins.length < 2) continue;
    const bands = bandsOf(ins.map((s) => atom("span", s.x0, s.y0, s.x1, s.y1, { span: s })));
    if (bands.length < 2) continue;
    const tops = bands.map((b) => Math.min(...b.map((a) => a.y0)));
    const bottoms = bands.map((b) => Math.max(...b.map((a) => a.y1)));
    const gaps = tops.slice(1).map((t, i) => t - bottoms[i]);
    const h = median(bottoms.map((b, i) => b - tops[i]));
    const threshold = Math.min(...gaps) + Math.max(1.5, h * 0.3);
    const bimodal = gaps.length >= 2 && Math.max(...gaps) > threshold;
    const cols = bands.map((b) => new Set(b.map((a) => bucket((a.x0 + a.x1) / 2, xs))).size);
    gaps.forEach((gap, i) => {
      const split = bimodal ? gap > threshold : !(cols[i + 1] < cols[i] * 0.6 && gap < h * 0.6);
      if (split) edges.push((bottoms[i] + tops[i + 1]) / 2);
    });
  }
  return [...new Set(cluster(edges, 2))];
}
const QUESTION_CELL = /^quest\s?[ãa]o\s*\d{1,3}$/i;
// A line cut at the drawn column rules it runs across (see layout._split_at_rules).
function splitAtRules(s, boxes, vrules) {
  const cy = (s.y0 + s.y1) / 2;
  if (!boxes.some((b) => b[0] - 2 <= s.x1 && s.x0 <= b[2] + 2 && b[1] <= cy && cy <= b[3])) return [s];
  const xs = vrules.filter(([x, y0, y1]) => s.x0 < x && x < s.x1 && y0 <= cy && cy <= y1).map((r) => r[0]);
  const parts = [[s.chars[0]]];
  for (let k = 1; k < s.chars.length; k++) {
    const a = s.chars[k - 1], b = s.chars[k];
    if (xs.some((x) => (a.x0 + a.x1) / 2 < x && x < (b.x0 + b.x1) / 2 && a.x1 <= x + 1.5 && b.x0 >= x - 1.5)) parts.push([]);
    parts[parts.length - 1].push(b);
  }
  return parts.length > 1 ? parts.map((p) => new Span(p, s.fonts)) : [s];
}

function detectRuledTables(spans, g) {
  const tables = [];
  const used = new Set();
  const regions = ruledRegions(g, spans);
  const ruledBoxes = regions.filter((r) => r.realV).map((r) => r.bbox);
  if (ruledBoxes.length) spans = spans.flatMap((s) => splitAtRules(s, ruledBoxes, g.vrules));
  for (const region of regions) {
    let { bbox, xs, ys, realV } = region;
    const [x0, y0, x1, y1] = bbox;
    const idx = spans
      .map((s, i) => i)
      .filter((i) => !used.has(i) && x0 - 2 <= (spans[i].x0 + spans[i].x1) / 2 && (spans[i].x0 + spans[i].x1) / 2 <= x1 + 2 &&
        y0 - 2 <= (spans[i].y0 + spans[i].y1) / 2 && (spans[i].y0 + spans[i].y1) / 2 <= y1 + 2);
    if (!idx.length) continue;
    const ins = idx.map((i) => spans[i]);
    if (ins.some((s) => QUESTION_CELL.test(s.text.trim()))) continue;
    if (!realV) xs = projectionColumns(ins, x0, x1);
    if (!realV) ys = logicalRows(ins, ys, xs);
    const block = tableBlock(bbox, gridRows(ins.flatMap(wordsOf), xs, ys));
    if (!block) continue;
    tables.push(block);
    idx.forEach((i) => used.add(i));
  }
  return [tables, spans.filter((_, i) => !used.has(i))];
}

function distinctColumns(band, cols) {
  const seen = new Set();
  for (const a of band) {
    const c = bucket((a.x0 + a.x1) / 2, cols);
    if (seen.has(c)) return false;
    seen.add(c);
  }
  return true;
}
const OPTION_CELL = /^\(?([a-eA-E])[).]\s*([\s\S]*)$/;
function optionGrid(table) {
  const found = new Map();
  for (const row of table.rows || []) {
    const cells = row.map((c) => c.trim());
    for (let k = 0; k < cells.length; k++) {
      const m = OPTION_CELL.exec(cells[k]);
      if (!m) { if (cells[k]) return null; continue; }
      let text = m[2].trim();
      if (!text && k + 1 < cells.length && !OPTION_CELL.test(cells[k + 1])) text = cells[++k];
      const letter = m[1];
      if ([...found.keys()].some((x) => x.toLowerCase() === letter.toLowerCase()) || !text) return null;
      found.set(letter, text.split(/\s+/).join(" "));
    }
  }
  const letters = [...found.keys()].sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase()));
  if (letters.length < 3 || letters.map((x) => x.toLowerCase()).join("") !== "abcde".slice(0, letters.length)) return null;
  const paren = table.rows.flat().join("").slice(0, 3).includes("(");
  return letters.map((x) => ({ type: "list_item", bbox: table.bbox, text: found.get(x), marker: paren ? `(${x})` : `${x})`, lines: 1 }));
}
function unruledTable(bands, start, body) {
  const first = bands[start];
  if (first.length < 2 || first.some((a) => a.kind !== "span")) return [null, start];
  const run = [first];
  let singles = 0;
  let j = start + 1;
  for (; j < bands.length; j++) {
    const band = bands[j];
    if (band.some((a) => a.kind !== "span")) break;
    const prevBottom = Math.max(...run[run.length - 1].map((a) => a.y1));
    if (Math.min(...band.map((a) => a.y0)) - prevBottom > body * 1.6) break;
    const spans = [...run, band].flat().map((a) => a.span);
    const rx0 = Math.min(...spans.map((s) => s.x0)), rx1 = Math.max(...spans.map((s) => s.x1));
    const cols = projectionColumns(spans, rx0, rx1);
    if (cols.length < 3) break;
    if (band.length === 1) {
      if (band[0].span.width > (rx1 - rx0) * 0.6 || singles >= 1) break;
      singles++;
    } else {
      if (!distinctColumns(band, cols)) break;
      singles = 0;
    }
    run.push(band);
  }
  while (run.length && run[run.length - 1].length === 1) { run.pop(); j--; }
  const multi = run.filter((b) => b.length >= 2);
  const spans = run.flat().map((a) => a.span);
  if (!spans.length) return [null, start];
  const rx0 = Math.min(...spans.map((s) => s.x0)), rx1 = Math.max(...spans.map((s) => s.x1));
  const cols = projectionColumns(spans, rx0, rx1);
  const ncols = cols.length - 1;
  if (multi.length < 3 && !(multi.length >= 2 && ncols >= 3)) return [null, start];
  if (median(spans.map((s) => s.text.length)) > 38 || (ncols <= 3 && median(spans.map((s) => s.text.split(/\s+/).length)) >= 6))
    return [null, start];
  const edges = [Math.min(...run[0].map((a) => a.y0))];
  for (let k = 1; k < run.length; k++)
    if (run[k].length >= 2) edges.push((Math.max(...run[k - 1].map((a) => a.y1)) + Math.min(...run[k].map((a) => a.y0))) / 2);
  edges.push(Math.max(...run[run.length - 1].map((a) => a.y1)));
  const rows = gridRows(spans.flatMap(wordsOf), cols, edges);
  const bbox = [rx0, Math.min(...spans.map((s) => s.y0)), rx1, Math.max(...spans.map((s) => s.y1))];
  return [tableBlock(bbox, rows), j];
}

function clusterBoxes(boxes, gap) {
  let bs = boxes.map((b) => [...b]);
  let changed = true;
  while (changed) {
    changed = false;
    const out = [];
    for (const b of bs) {
      const o = out.find((o) => b[0] <= o[2] + gap && o[0] <= b[2] + gap && b[1] <= o[3] + gap && o[1] <= b[3] + gap);
      if (o) {
        o[0] = Math.min(o[0], b[0]); o[1] = Math.min(o[1], b[1]); o[2] = Math.max(o[2], b[2]); o[3] = Math.max(o[3], b[3]);
        changed = true;
      } else out.push(b);
    }
    bs = out;
  }
  return bs;
}
function plotFrames(g, spans) {
  const H = mergeRules(g.hrules), V = mergeRules(g.vrules);
  if (V.length > 200 || g.ink.length < 8) return [];
  const frames = [];
  for (let i = 0; i < V.length; i++)
    for (const right of V.slice(i + 1)) {
      const left = V[i];
      if (right[0] - left[0] < 30 || Math.abs(left[1] - right[1]) > 3 || Math.abs(left[2] - right[2]) > 3) continue;
      const x0 = left[0], x1 = right[0], y0 = Math.max(left[1], right[1]), y1 = Math.min(left[2], right[2]);
      const edge = (y) => H.some((h) => Math.abs(h[0] - y) <= 3 && h[1] <= x0 + 3 && h[2] >= x1 - 3);
      if (!edge(y0) || !edge(y1) || y1 - y0 < 30) continue;
      const box = [x0, y0, x1, y1];
      const marks = g.ink.filter((b) => inside(b, box, 1)).length;
      const texts = spans.filter((s) => inside([s.x0, s.y0, s.x1, s.y1], box, 1)).length;
      if (marks >= 8 && marks >= texts * 3) frames.push(box);
    }
  return frames;
}
function barCharts(fills) {
  const out = [];
  for (const axis of [0, 1]) {
    const bars = fills.filter((b) => Math.min(b[2] - b[0], b[3] - b[1]) >= 2);
    const key = axis ? (b) => b[0] : (b) => b[3];
    const thick = axis ? (b) => b[3] - b[1] : (b) => b[2] - b[0];
    const length = axis ? (b) => b[2] - b[0] : (b) => b[3] - b[1];
    for (const base of cluster(bars.map(key), 1.5)) {
      const group = bars.filter((b) => Math.abs(key(b) - base) <= 1.5);
      if (group.length < 3) continue;
      const widths = group.map(thick), lengths = group.map(length);
      if (Math.max(...widths) > Math.min(...widths) * 1.6 || Math.max(...lengths) < Math.min(...lengths) * 1.3) continue;
      if (group.some((b) => length(b) < thick(b) * 0.2) && Math.max(...lengths) < 20) continue;
      if (widestGap(group, axis) > Math.max(4 * Math.max(...widths), 30)) continue;
      out.push([Math.min(...group.map((b) => b[0])), Math.min(...group.map((b) => b[1])),
        Math.max(...group.map((b) => b[2])), Math.max(...group.map((b) => b[3]))]);
    }
  }
  return out;
}
function widestGap(boxes, axis) {
  const spans = boxes.map((b) => [b[axis], b[axis + 2]]).sort((p, q) => p[0] - q[0] || p[1] - q[1]);
  let gap = 0, end = spans[0][1];
  for (const [a, b] of spans.slice(1)) {
    gap = Math.max(gap, a - end);
    end = Math.max(end, b);
  }
  return gap;
}
function arrowDiagrams(g, pageArea) {
  const out = [];
  for (const { bbox: [x0, y0, x1, y1] } of ruledRegions(g)) {
    const heads = g.fills.filter((f) => f[2] - f[0] >= 2.5 && f[2] - f[0] < 9 && f[3] - f[1] >= 2.5 && f[3] - f[1] < 9 &&
      x0 - 2 <= f[0] && f[2] <= x1 + 2 && y0 - 2 <= f[1] && f[3] <= y1 + 2);
    if (heads.length >= 2 && (x1 - x0) * (y1 - y0) < pageArea * 0.3) out.push([x0, y0, x1, y1]);
  }
  return out;
}
function axisPlots(g) {
  const H = mergeRules(g.hrules), V = mergeRules(g.vrules);
  if (V.length > 300 || H.length > 300) return [];
  const out = [];
  for (const [vx, vy0, vy1] of V) {
    if (vy1 - vy0 < 50) continue;
    const ticks = H.filter((h) => h[2] - h[1] <= 14 && h[1] - 1 <= vx && vx <= h[2] + 1 && vy0 - 2 <= h[0] && h[0] <= vy1 + 2);
    if (new Set(ticks.map((h) => Math.round(h[0]))).size < 3) continue;
    const feet = H.filter((h) => h[2] - h[1] >= 50 && h[0] - vy1 >= 0 && h[0] - vy1 <= 25 && vx - 15 <= h[1] && h[1] <= vx + 10);
    if (!feet.length) continue;
    const [hy, , hx1] = feet[0];
    const box = [vx, vy0, hx1, hy];
    const closed = V.some(([x, y0, y1]) => Math.abs(x - hx1) <= 3 && y1 - y0 >= (vy1 - vy0) * 0.8);
    const marks = [...g.fills, ...g.ink].filter((b) => inside(b, box, 1)).length +
      H.filter((h) => h[2] - h[1] > 14 && vx + 3 < h[1] && h[2] <= hx1 + 1 && vy0 <= h[0] && h[0] < hy - 3).length;
    if (!closed && marks >= 3) out.push([vx - 30, vy0, hx1, hy]);
  }
  return out;
}
// Boxes that do not cover one another: shapes stacked on one spot are one shape.
function apart(boxes) {
  const kept = [];
  for (const b of boxes) {
    const covered = kept.some((k) => {
      const w = Math.min(b[2], k[2]) - Math.max(b[0], k[0]), h = Math.min(b[3], k[3]) - Math.max(b[1], k[1]);
      return w > 0 && w * h > Math.min(area(b), area(k)) * 0.3;
    });
    if (!covered) kept.push(b);
  }
  return kept;
}
function nodeDiagrams(g, pageArea) {
  const H = mergeRules(g.hrules), V = mergeRules(g.vrules);
  if (V.length > 400 || H.length > 400) return [];
  const nodes = [];
  for (const b of g.ink) {
    const w = b[2] - b[0], h = b[3] - b[1];
    if (w >= 8 && w <= 30 && h >= 8 && h <= 30 && Math.abs(w - h) <= 4) nodes.push([...b]);
  }
  const sides = new Set();
  const shortV = V.map((v, k) => [k, v]).filter(([, v]) => v[2] - v[1] >= 8 && v[2] - v[1] <= 30);
  for (const [a, [xa, ya0, ya1]] of shortV) {
    for (const [b, [xb, yb0, yb1]] of shortV) {
      const side = ya1 - ya0;
      if (xb > xa && Math.abs(ya0 - yb0) <= 1.5 && Math.abs(ya1 - yb1) <= 1.5 && Math.abs(xb - xa - side) <= 3) {
        const tops = [];
        H.forEach(([y, x0, x1], k) => {
          if (x0 <= xa + 1.5 && x1 >= xb - 1.5 && (Math.abs(y - ya0) <= 1.5 || Math.abs(y - ya1) <= 1.5)) tops.push(k);
        });
        if (tops.length >= 2) {
          nodes.push([xa, ya0, xb, ya1]);
          sides.add(`v${a}`); sides.add(`v${b}`); for (const k of tops) sides.add(`h${k}`);
        }
      }
    }
  }
  const apartNodes = apart(nodes);
  nodes.length = 0;
  nodes.push(...apartNodes);
  if (nodes.length < 3) return [];
  const links = [];
  H.forEach(([y, x0, x1], k) => { if (!sides.has(`h${k}`) && x1 - x0 >= 4) links.push([x0, y, x1, y]); });
  V.forEach(([x, y0, y1], k) => { if (!sides.has(`v${k}`) && y1 - y0 >= 4) links.push([x, y0, x, y1]); });
  const touch = (a, b, gap = 2.5) => a[0] <= b[2] + gap && b[0] <= a[2] + gap && a[1] <= b[3] + gap && b[1] <= a[3] + gap;
  const linked = links.filter((l) => nodes.some((n) => touch(l, n)));
  let rest = links.filter((l) => !linked.includes(l));
  while (rest.length) {
    const more = rest.filter((l) => linked.some((k) => touch(l, k)));
    if (!more.length) break;
    linked.push(...more);
    rest = rest.filter((l) => !more.includes(l));
  }
  const out = [];
  for (const box of clusterBoxes([...nodes, ...linked], 2.5)) {
    const nNodes = nodes.filter((n) => inside(n, box, 0.5)).length;
    const nLinks = linked.filter((l) => inside(l, box, 0.5)).length;
    if (nNodes >= 3 && nLinks >= 2 && area(box) < pageArea * 0.3) out.push([...box]);
  }
  return out;
}
function schematicBars(g, spans, pageArea) {
  const centres = spans.map((s) => [(s.x0 + s.x1) / 2, (s.y0 + s.y1) / 2]);
  const empty = (g.fills || []).filter((f) => Math.min(f[2] - f[0], f[3] - f[1]) >= 2 &&
    !centres.some(([x, y]) => f[0] <= x && x <= f[2] && f[1] <= y && y <= f[3]));
  if (empty.length < 3 || empty.length > 400) return [];
  const long = (b) => Math.max(b[2] - b[0], b[3] - b[1]) >= 2.5 * Math.min(b[2] - b[0], b[3] - b[1]);
  const alike = (a, b) => [[a[2] - a[0], b[2] - b[0]], [a[3] - a[1], b[3] - b[1]]].every(([p, q]) => Math.abs(p - q) <= Math.max(p, q) * 0.15);
  const units = clusterBoxes(empty, 3).map((u) => [...u]);
  const out = [];
  for (const u of units) {
    const parts = empty.filter((f) => inside(f, u, 0.5));
    if (parts.length >= 3 && parts.some((f) => long(f) && parts.filter((o) => alike(f, o)).length >= 3) && area(u) >= 1500) out.push(u);
  }
  const taken = units.filter((u) => !out.includes(u));
  for (const u of taken) {
    if (out.some((o) => inside(u, o, 1))) continue;
    const twins = taken.filter((o) => alike(u, o));
    if (twins.length < 3 || !long(u)) continue;
    for (const box of clusterBoxes(twins, 50)) {
      const members = twins.filter((t) => inside(t, box, 0.5));
      if (members.length >= 3 && area(box) >= 1500 && area(box) < pageArea * 0.3) out.push([...box]);
    }
  }
  return clusterBoxes(out, 2).map((b) => [...b]);
}

function joinedDrawings(g, width, height) {
  const page = width * height;
  const small = clusterBoxes(g.ink, 6).filter((c) => area(c) >= page * 0.002 && area(c) <= page * 0.01);
  if (small.length < 2) return [];
  const rules = [
    ...g.hrules.filter(([, x0, x1]) => x1 - x0 < width * 0.5).map(([y, x0, x1]) => [x0, y, x1, y]),
    ...g.vrules.filter(([, y0, y1]) => y1 - y0 < height * 0.5).map(([x, y0, y1]) => [x, y0, x, y1]),
  ];
  return clusterBoxes([...small, ...rules], 4)
    .filter((c) => small.filter((b) => inside(b, c)).length >= 2 && area(c) > page * 0.01 && area(c) < page * 0.25)
    .map((c) => [...c]);
}
function frameSide(r, box, rules) {
  if (r[0] === r[2]) {
    const [a, b] = Math.abs(r[0] - box[0]) <= 3 ? [box[0], box[2]] : [box[2], box[0]];
    if (Math.abs(r[0] - a) > 3) return false;
    return rules.some((t) => t[0] === t[2] && Math.abs(t[0] - b) <= 3 && Math.abs(t[1] - r[1]) <= 2 && Math.abs(t[3] - r[3]) <= 2);
  }
  const [a, b] = Math.abs(r[1] - box[1]) <= 3 ? [box[1], box[3]] : [box[3], box[1]];
  if (Math.abs(r[1] - a) > 3) return false;
  return rules.some((t) => t[1] === t[3] && Math.abs(t[1] - b) <= 3 && Math.abs(t[0] - r[0]) <= 2 && Math.abs(t[2] - r[2]) <= 2);
}

function chartRegions(g, width, height, spans = []) {
  const ink = g.ink.filter((b) => area(b) < width * height * 0.8);
  let boxes = clusterBoxes(ink, 6).filter((b) => area(b) > width * height * 0.01);
  boxes.push(...barCharts(g.fills || []), ...arrowDiagrams(g, width * height), ...axisPlots(g));
  boxes.push(...nodeDiagrams(g, width * height), ...joinedDrawings(g, width, height));
  const frames = plotFrames(g, spans);
  if (frames.length) boxes = clusterBoxes([...boxes, ...frames], 2);
  const rules = [...g.hrules.map(([y, x0, x1]) => [x0, y, x1, y]), ...g.vrules.map(([x, y0, y1]) => [x, y0, x, y1])];
  for (const box of boxes) {
    for (let it = 0; it < 4; it++) {
      const w = box[2] - box[0], h = box[3] - box[1];
      const grow = [box[0] - w * 0.25, box[1] - h * 0.25, box[2] + w * 0.25, box[3] + h * 0.25];
      const near = [box[0] - 6, box[1] - 6, box[2] + 6, box[3] + 6];
      let changed = false;
      for (const r of rules) {
        const touches = r[0] <= near[2] && r[2] >= near[0] && r[1] <= near[3] && r[3] >= near[1];
        const side = frameSide(r, box, rules);
        if (touches && (inside(r, grow) || side) && !inside(r, box)) {
          box[0] = Math.min(box[0], r[0]); box[1] = Math.min(box[1], r[1]);
          box[2] = Math.max(box[2], r[2]); box[3] = Math.max(box[3], r[3]);
          changed = true;
        }
      }
      if (!changed) break;
    }
  }
  return boxes;
}
function withoutRulesIn(g, boxes) {
  if (!boxes.length) return g;
  const free = (r) => !boxes.some((b) => inside(r, b, 3));
  return {
    ...g,
    hrules: g.hrules.filter((h) => free([h[1], h[0], h[2], h[0]])),
    vrules: g.vrules.filter((v) => free([v[0], v[1], v[0], v[2]])),
  };
}
const SOURCE_START = /^\(\s*(?:Adaptado|Fonte|Dispon[íi]vel|Extra[íi]do|Retirado|Texto|Imagens?|Mapa|Gr[áa]fico)(?![\p{L}\p{N}_])/iu;
function sourceLine(s, spans) {
  const t = s.text.trim();
  if (SOURCE_START.test(t)) return true;
  if (!t.endsWith(")") || t.includes("(")) return false;
  return spans.some((u) => u !== s && SOURCE_START.test(u.text.trim()) && s.y0 - u.y1 >= -s.height * 0.3 &&
    s.y0 - u.y1 < s.height * 0.8 && u.x0 < s.x1 && s.x0 < u.x1);
}
function promptLine(s, spans) {
  return spans.some((u) => u !== s && u.y0 - s.y1 >= 0 && u.y0 - s.y1 < s.height * 1.5 && Math.abs(u.x0 - s.x0) < 3 &&
    /^\(?[a-eA-E]\)(?:\s|$)/.test(u.text.trim()));
}
function rowGoesOn(s, box, spans) {
  if (s.height > s.width) return false;
  const m = Math.max(s.size * 3.5, 18);
  const right = s.x0 >= box[2] - 2, left = s.x1 <= box[0] + 2;
  if (!right && !left) return false;
  return spans.some((u) => {
    if (u === s || Math.min(s.y1, u.y1) - Math.max(s.y0, u.y0) < Math.min(s.height, u.height) * 0.5) return false;
    if (right && u.x0 - s.x1 >= 0 && u.x0 - s.x1 < 80 && u.x1 > box[2] + m) return true;
    return left && s.x0 - u.x1 >= 0 && s.x0 - u.x1 < 80 && u.x0 < box[0] - m;
  });
}
function runsOn(s, spans, taken) {
  if (s.height > s.width) return false; // vertical text (an axis title) never runs on
  return spans.some((t) => t !== s && !taken.includes(t) && s.y0 - t.y1 >= 0 && s.y0 - t.y1 < s.height * 0.8 &&
    Math.abs(t.x0 - s.x0) < 3 && t.width > s.width && t.text.split(/\s+/).filter(Boolean).length >= 6);
}
const AXIS_TEXT = /^(?:[−-]?[\d.,]+(?:\s+[−-]?[\d.,]+)*|[\p{L}\p{N}_]{1,4}(?:\s?\([\p{L}\p{N}_]{1,2}\))?\s?\([\p{L}\p{N}_/²³°%]{1,6}\))$/u;
const POINT_NAMES = /^(?:[A-Z][′'’]?|\d{1,2}|[θα-ω])(?: (?:[A-Z][′'’]?|\d{1,2}|[θα-ω]))*$/;
const POINT_MARKS = /[•∙·^]/g;
function labelOf(s, box, body) {
  const t = s.text.trim();
  const rowName = s.bold && /^[IVX]{1,4}$/.test(t) && s.x1 <= box[0] + 2 && box[0] - s.x1 < 8;
  const value = AXIS_TEXT.test(t);
  const points = POINT_NAMES.test(t.replace(POINT_MARKS, " ").split(/\s+/).filter(Boolean).join(" "));
  const heading = s.bold && !rowName && s.size >= body * 0.85;
  if (!t || heading || s.size > body * (rowName ? 1.5 : points ? 2.0 : value ? 1.45 : 1.05)) return false;
  if (CAPTION.test(t) || listStart(t) || /^quest\s?[ãa]o\s*(?:n[º°o.]?\s*)?\d{1,3}/i.test(t)) return false;
  if (optionLetter(t) && !/^[A-E]$/.test(t)) return false;
  if (t.endsWith(".") && !/^[\d.,]+$/.test(t.slice(0, -1))) return false;
  const m = Math.max(s.size * 3.5, 18);
  if (!inside([s.x0, s.y0, s.x1, s.y1], [box[0] - m, box[1] - m, box[2] + m, box[3] + m])) return false;
  const beside = s.x1 <= box[0] + 2 || s.x0 >= box[2] - 2;
  const outside = s.y0 >= box[3] - 1 || s.y1 <= box[1] + 1;
  if (beside && outside) return false; // off a corner (the page number below and to the right)
  if (s.x1 <= box[0] + 2 && /^[A-E]$/.test(t)) return false;
  if (beside) return t.length <= 12 || s.height > s.width;
  const words = t.split(/\s+/).length;
  if (outside && ((t.startsWith("(") && t.length > 25) || (s.width >= (box[2] - box[0]) * 0.85 && words >= 6 && !value))) return false;
  const own = [s.x0, s.y0, s.x1, s.y1];
  const met = [Math.max(own[0], box[0]), Math.max(own[1], box[1]), Math.min(own[2], box[2]), Math.min(own[3], box[3])];
  if (s.size < body * 0.9 && !t.startsWith("(") && area(met) >= area(own) * 0.6) return t.length <= 80; // small type mostly over the plot (its title, across the top edge)
  return t.length <= 60 && (words <= 8 || value) && s.width <= (box[2] - box[0]) * 1.1;
}
function optionDrawings(g, spans) {
  const letters = spans.filter((s) => s.text.trim().length === 1 && "ABCDE".includes(s.text.trim()));
  const out = [];
  for (const first of letters.filter((s) => s.text.trim() === "A")) {
    const run = [first];
    for (const letter of "BCDE") {
      const last = run[run.length - 1];
      const nxt = letters.filter((s) => s.text.trim() === letter && Math.abs(s.x0 - first.x0) <= 3 && s.y0 > last.y1 && s.y0 - last.y1 < 120);
      if (!nxt.length) break;
      run.push(nxt.reduce((a, b) => (b.y0 < a.y0 ? b : a)));
    }
    if (run.length < 3) continue;
    let gap = 0;
    for (let k = 1; k < run.length; k++) gap = Math.max(gap, run[k].y0 - run[k - 1].y0);
    const boxes = [...g.hrules.map(([y, x0, x1]) => [x0, y, x1, y]), ...g.vrules.map(([x, y0, y1]) => [x, y0, x, y1]),
      ...g.ink, ...g.fills, ...g.images];
    const found = [];
    run.forEach((s, k) => {
      const top = k ? (run[k - 1].y1 + s.y0) / 2 : s.y0 - gap / 2;
      const bottom = k + 1 < run.length ? (s.y1 + run[k + 1].y0) / 2 : s.y1 + gap / 2;
      const near = boxes.filter((b) => b[0] > s.x1 + 1 && top <= (b[1] + b[3]) / 2 && (b[1] + b[3]) / 2 <= bottom && b[0] < s.x1 + 80);
      if (!near.length) return;
      const box = [Math.min(...near.map((b) => b[0])), Math.min(...near.map((b) => b[1])),
        Math.max(...near.map((b) => b[2])), Math.max(...near.map((b) => b[3]))];
      const words = spans.filter((t) => t !== s && t.x0 < box[2] && t.x1 > box[0] && t.y0 < box[3] && t.y1 > box[1]);
      if (!words.length && box[2] - box[0] >= 8 && box[3] - box[1] >= 3) {
        for (const [lo, hi] of [[0, 2], [1, 3]]) {
          const short = 12 - (box[hi] - box[lo]);
          if (short > 0) { box[lo] -= short / 2; box[hi] += short / 2; }
        }
        found.push(box);
      }
    });
    if (found.length >= 3) out.push(...found);
  }
  return out;
}

function drawingsBesideProse(g, box, spans) {
  const hits = (m) => spans.some((s) => m[0] < s.x1 && s.x0 < m[2] && m[1] < s.y1 && s.y0 < m[3]);
  const marks = [...g.ink, ...(g.fills || [])].filter((m) => inside(m, box, 2) && area(m) < area(box) * 0.5 && !hits(m));
  return clusterBoxes(marks, 6).map((c) => [...c])
    .filter((c) => !hits(c) && c[2] - c[0] >= 20 && c[3] - c[1] >= 20 && area(c) < area(box) * 0.6);
}

function boxGap(s, box) {
  return Math.hypot(Math.max(box[0] - s.x1, s.x0 - box[2], 0), Math.max(box[1] - s.y1, s.y0 - box[3], 0));
}
function nearerOther(s, box, own, boxes) {
  const here = boxGap(s, box);
  return here > 0 && boxes.some((b) => b !== own && boxGap(s, b) < here);
}

const OPTION_MARK = /^(?:\(?([A-E])\)?|\(?([a-e])[).]|\(([a-e])\))$/;
function optionLetter(text) {
  const m = OPTION_MARK.exec(text.trim());
  return m ? (m[1] || m[2] || m[3]).toUpperCase() : null;
}
function sideLetters(box, spans) {
  const letters = spans.filter((s) => optionLetter(s.text) &&
    s.x1 <= box[0] + 3 && box[0] - s.x1 < 20 && box[1] - s.height / 2 <= (s.y0 + s.y1) / 2 && (s.y0 + s.y1) / 2 <= box[3])
    .sort((a, b) => a.y0 - b.y0);
  if (letters.length < 2 || !"ABCDE".includes(letters.map((s) => optionLetter(s.text)).join(""))) return [];
  return letters;
}

function splitAtLetters(box, ins, letters, g) {
  if (!letters.length) return [[box, ins]];
  let marks = [...g.hrules.map(([y, x0, x1]) => [x0, y, x1, y]), ...g.vrules.map(([x, y0, y1]) => [x, y0, x, y1]),
    ...g.ink, ...g.fills, ...g.images, ...ins.map((s) => [s.x0, s.y0, s.x1, s.y1])];
  marks = marks.filter((m) => inside(m, box, 2) && m[3] - m[1] < (box[3] - box[1]) * 0.6);
  const cuts = [];
  for (let k = 0; k + 1 < letters.length; k++) {
    const a = letters[k], b = letters[k + 1];
    const lo = (a.y0 + a.y1) / 2, hi = (b.y0 + b.y1) / 2;
    const ys = marks.filter((m) => m[3] > lo && m[1] < hi).map((m) => [Math.max(m[1], lo), Math.min(m[3], hi)])
      .sort((p, q) => p[0] - q[0] || p[1] - q[1]);
    let best = [0, (lo + hi) / 2], edge = lo;
    for (const [y0, y1] of ys) {
      if (y0 - edge > best[0]) best = [y0 - edge, (edge + y0) / 2];
      edge = Math.max(edge, y1);
    }
    if (hi - edge > best[0]) best = [hi - edge, (edge + hi) / 2];
    cuts.push(best[1]);
  }
  const edges = [box[1], ...cuts, box[3]];
  const parts = [];
  for (let k = 0; k + 1 < edges.length; k++) {
    const top = edges[k], bottom = edges[k + 1];
    parts.push([[box[0], top, box[2], bottom], ins.filter((s) => top <= (s.y0 + s.y1) / 2 && (s.y0 + s.y1) / 2 < bottom)]);
  }
  return parts;
}

// A band drawn behind one line of running text ("Texto para as Questões de 06 a 10."):
// words to read, not labels of a drawing (see layout._banner).
function banner(box, ins, body) {
  if (!ins.length || box[3] - box[1] > body * 3.2) return false;
  if (Math.max(...ins.map((s) => s.y0)) >= Math.min(...ins.map((s) => s.y1))) return false;
  const row = [...ins].sort((a, b) => a.x0 - b.x0);
  return row.every((s, k) => k === 0 || s.x0 - row[k - 1].x1 < body * 1.5);
}
function detectFigures(g, spans, tables, width, height, charts, body = 10) {
  const raster = g.images.map((b) => [...b]);
  charts = charts || chartRegions(g, width, height);
  const boxes = clusterBoxes([...raster, ...charts.map((b) => [...b])], 2);
  const figures = [];
  let remaining = [...spans];
  for (const raw of boxes) {
    let box = [Math.max(0, raw[0]), Math.max(0, raw[1]), Math.min(width, raw[2]), Math.min(height, raw[3])];
    if (box[2] - box[0] < 12 || box[3] - box[1] < 12) continue;
    if (tables.some((t) => inside(box, t.bbox, 3))) continue;
    const isRaster = raster.some((r) => inside(r, box, 2) && inside(box, r, 2));
    let ins = remaining.filter((s) => inside([s.x0, s.y0, s.x1, s.y1], box, 2) && !sourceLine(s, remaining));
    const words = sum(ins.map((s) => (s.text.match(/[^\P{L}]{3,}/gu) || []).length));
    const textArea = sum(ins.map((s) => s.width * s.height));
    const running = sum(ins.filter((s) => s.width >= (box[2] - box[0]) * 0.6).map((s) => (s.text.match(/[^\P{L}]{3,}/gu) || []).length));
    const prose = (words > 40 && running > 25) || textArea > area(box) * 0.35 || (words >= 3 && banner(box, ins, body));
    const fullPage = area(box) > width * height * 0.85;
    if (fullPage && isRaster && words >= 3) continue;
    const letters = sideLetters(box, remaining);
    if (prose && !fullPage) {
      if (!isRaster) {
        for (const r of raster)
          if (!remaining.some((s) => r[0] <= (s.x0 + s.x1) / 2 && (s.x0 + s.x1) / 2 <= r[2] && r[1] <= (s.y0 + s.y1) / 2 && (s.y0 + s.y1) / 2 <= r[3]) &&
              inside(r, box, 2) && area(r) < area(box) * 0.8 && !boxes.some((b) => b.every((v, k) => v === r[k]))) boxes.push([...r]);
        if (!raster.some((r) => inside(r, box, 2))) boxes.push(...drawingsBesideProse(g, box, ins));
        continue;
      }
      ins = [];
    } else if (!isRaster) {
      const left = letters.length ? box[0] - 3 : -Infinity;
      for (let pass = 0; pass < 3; pass++)
        for (const s of remaining) {
          if (ins.includes(s) || s.x0 < left || !labelOf(s, box, body) || nearerOther(s, box, raw, boxes) || runsOn(s, remaining, ins) || rowGoesOn(s, box, remaining) || sourceLine(s, remaining) || promptLine(s, remaining)) continue;
          {
            ins.push(s);
            box = [Math.min(box[0], s.x0), Math.min(box[1], s.y0), Math.max(box[2], s.x1), Math.max(box[3], s.y1)];
          }
        }
    }
    for (const [part, partIns] of splitAtLetters(box, ins, letters, g))
      figures.push(newBlock("figure", part, { text: charsText(partIns.flatMap((s) => s.chars)) }));
    const ids = new Set(ins);
    remaining = remaining.filter((s) => !ids.has(s));
  }
  return [figures, remaining];
}

class Line {
  constructor(spans) {
    this.spans = spans;
    this.x0 = Math.min(...spans.map((s) => s.x0));
    this.y0 = Math.min(...spans.map((s) => s.y0));
    this.x1 = Math.max(...spans.map((s) => s.x1));
    this.y1 = Math.max(...spans.map((s) => s.y1));
    this.text = spans.map((s) => s.text.trim()).filter(Boolean).join(" ").replaceAll(" ,", ",");
    this.size = spans.reduce((a, b) => (b.chars.length > a.chars.length ? b : a)).size;
    const all = spans.flatMap((s) => s.chars.map((c) => s.fonts[c.font].bold));
    this.bold = all.filter(Boolean).length >= all.length * 0.9;
    const slanted = spans.flatMap((s) => s.chars.map((c) => s.fonts[c.font].italic));
    this.italic = slanted.filter(Boolean).length >= slanted.length * 0.9;
    this.mono = spans.every((s) => s.mono);
    const n = sum(spans.map((s) => s.chars.length));
    this.math = sum(spans.map((s) => s.math * s.chars.length)) / Math.max(n, 1);
    this.hasScripts = spans.some((s) => s.segments.some(([k]) => k !== "n"));
  }
  get segments() {
    const out = [];
    this.spans.forEach((s, i) => { if (i) out.push(["n", " "]); out.push(...s.segments); });
    return out;
  }
  firstWordWidth() {
    const chars = this.spans.flatMap((s) => s.chars);
    let end = chars.findIndex((c, i) => i > 0 && c.space);
    if (end < 0) end = chars.length;
    return chars[end - 1].x1 - chars[0].x0;
  }
}
function listStart(text) {
  const t = text.trimStart();
  if (BULLETS.has(t[0]) && (t.length === 1 || t[1] === " ")) return t[0];
  const m = ENUM.exec(t);
  return m ? m[0] : null;
}
function namedValue(text) {
  const pair = /^(\S+)\s*=\s*(\S+)$/.exec(text.trim());
  return !!pair && [pair[1], pair[2]].some((s) => /^\p{L}{4,}$/u.test(s.replace(/[-–]/g, "")));
}
function formulaLike(line) {
  const text = line.text;
  const compact = text.replace(/ /g, "");
  if (!compact || compact.length > 160 || !/[\p{L}\p{N}]/u.test(compact)) return false;
  if (LABEL.test(text.trimStart())) return false;
  const tokens = text.split(/\s+/);
  const words = tokens.filter((w) => w.length > 3 && /^\p{L}+$/u.test(w));
  if (words.length >= 5) return false;
  const plain = tokens.filter((w) => [...w].length > 1 && /^\p{L}+$/u.test(w) && w === w.toLowerCase() && w !== w.toUpperCase());
  const numbered = EQ_NUMBER.test(line.spans[line.spans.length - 1].text.trim());
  if (!numbered && plain.filter((w) => !MATH_WORDS.has(w)).length >= 3) return false;
  const score = mathScore(text);
  return line.math >= 0.4 || score >= 0.22 || (line.hasScripts && score >= 0.1) ||
    (text.includes("=") && words.length <= 1 && !namedValue(text) && /[\p{L}\p{N}]/u.test(compact));
}
const RELATIONS = new Set("=→⇒⇔←↔⇌≤≥<>≈≡∼");
const LEADING_OPERATORS = new Set("=+-−–×·÷→⇒⇔≤≥<>≈≡∼,");
function newEquation(prev, ln, size) {
  const first = [...prev.text.trim()], second = [...ln.text.trim()];
  if (Math.abs(ln.size - prev.size) > size * 0.15) return false;
  if (!first.some((c) => RELATIONS.has(c)) || !second.some((c) => RELATIONS.has(c))) return false;
  return !LEADING_OPERATORS.has(second[0]) && !LEADING_OPERATORS.has(first[first.length - 1]);
}
const NEWLINE = "\n";
const hardBreak = (prev, nxt, edges) =>
  (edges.get(prev) ?? prev.x1) - prev.x1 > nxt.firstWordWidth() + Math.max(prev.size, 4) * 0.6;
function rightEdges(lines) {
  const out = new Map();
  const starts = new Map();
  for (const ln of lines) { const k = Math.round(ln.x0 / 2); starts.set(k, (starts.get(k) || 0) + 1); }
  const colStarts = [...starts].filter(([, n]) => n >= 3).map(([k]) => k * 2);
  for (const a of lines) {
    const size = Math.max(a.size, 4);
    let edge = a.x1;
    const beside = colStarts.filter((x) => x >= a.x1 - 1);
    for (const b of lines) {
      if (Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0) > (a.x1 - a.x0) * 0.5 && b.x0 <= a.x0 + size * 3) edge = Math.max(edge, b.x1);
      else if (b.x0 >= a.x1 - 1 && Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0) > (a.y1 - a.y0) * 0.5) beside.push(b.x0);
    }
    if (beside.length) edge = Math.min(edge, Math.max(a.x1, Math.min(...beside) - size));
    out.set(a, edge);
  }
  lines.forEach((a, i) => {
    for (const b of [lines[i - 1], lines[i + 1]]) {
      if (!b || Math.abs(b.x1 - a.x1) > 1.5) continue;
      const size = Math.max(a.size, 4);
      const near = Math.min(Math.abs(b.y0 - a.y1), Math.abs(a.y0 - b.y1)) < size * 1.5;
      if (near && Math.min(a.x1 - a.x0, b.x1 - b.x0) > size * 8) out.set(a, a.x1);
    }
  });
  return out;
}
function joinLines(lines, edges = new Map()) {
  let text = "";
  let prev = null;
  for (const ln of lines) {
    const t = ln.text.trim();
    if (!text) text = t;
    else if (text.endsWith("-") && text.length > 1 && /\p{L}/u.test(text[text.length - 2]) && /^\p{Ll}/u.test(t)) text = text.slice(0, -1) + t;
    else if (prev && edges.size && hardBreak(prev, ln, edges)) text += NEWLINE + t;
    else text += " " + t;
    prev = ln;
  }
  return text;
}
function lineGap(a, b) {
  const size = Math.max(a.size, 4);
  const gap = b.y0 - a.y1;
  const overlap = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0);
  return overlap > 0 && Math.abs(a.size - b.size) <= size * 0.15 && gap > -size * 0.5 && gap < size * 2.5 ? gap : null;
}
function sameLeading(gap, size, group, lines, idx) {
  if (gap <= -size * 0.5) return false;
  if (gap <= size * PARA_GAP_EM) return true;
  if (gap > size * 1.6) return false;
  const near = [];
  if (group.length >= 2) near.push(lineGap(group[group.length - 2], group[group.length - 1]));
  if (idx + 1 < lines.length) near.push(lineGap(lines[idx], lines[idx + 1]));
  return near.some((g) => g !== null && Math.abs(g - gap) <= Math.max(1.5, gap * 0.2));
}
function runsOf(group, edges) {
  const runs = [];
  const add = (text, bold, italic, script, latex = null) => {
    const last = runs[runs.length - 1];
    if (!latex && last && !last.latex && ((last.bold === bold && last.italic === italic && last.script === script) || !text.trim())) last.text += text;
    else runs.push(latex ? { text, bold, italic, script, latex } : { text, bold, italic, script });
  };
  let prev = null;
  for (const ln of group) {
    if (prev && runs.length) {
      const last = runs[runs.length - 1];
      const first = ln.text.trim()[0] || "";
      if (last.text.endsWith("-") && last.text.length > 1 && /\p{L}/u.test(last.text[last.text.length - 2]) && /\p{Ll}/u.test(first)) last.text = last.text.slice(0, -1);
      else last.text += hardBreak(prev, ln, edges) ? NEWLINE : " ";
    }
    ln.spans.forEach((span, k) => {
      if (k && runs.length && !span.text.trimStart().startsWith(",")) runs[runs.length - 1].text += " ";
      const fonts = span.fonts;
      let piece = [];
      let prior = null;
      const flushPiece = () => {
        if (!piece.length) return;
        const f = fonts[piece[0].font];
        const last = runs[runs.length - 1];
        const gap = prior ? piece[0].x0 - prior.x1 : 0;
        const spaced = (piece[0].space || gap > Math.max(span.size, 1) * WORD_GAP_EM) && (piece[0].c !== "," || piece[0].space === 2);
        prior = piece[piece.length - 1];
        const lead = spaced && last &&!/[ \n]$/.test(last.text) ? " " : "";
        segmentsOf(piece, span.size).forEach(([kind, raw], i) => {
          const text = (i === 0 ? lead : "") + raw;
          const script = kind === "n" ? null : kind === "sup" ? "super" : "sub";
          let at = 0;
          if (kind === "n") for (const m of text.matchAll(FRACTION_RE)) {
            if (m.index > at) {
              let before = text.slice(at, m.index);
              if (m[0].startsWith(FRACTION_START) && /[\p{L}\d]$/u.test(before)) before += " ";
              add(plainMath(before), !!f.bold, !!f.italic, null);
            }
            let frac = plainMath(m[0]);
            if (m[0].endsWith(FRACTION_END) && /^[\p{L}\d]/u.test(text.slice(m.index + m[0].length))) frac += " ";
            add(frac.trimStart(), !!f.bold, !!f.italic, null, raisedLatex(mathLatex(latexEscape(m[0].replaceAll(FRACTION_START, "").replaceAll(FRACTION_END, ""))).trim()));
            at = m.index + m[0].length;
          }
          if (at < text.length) add(plainMath(text.slice(at)), !!f.bold, !!f.italic, script);
        });
        piece = [];
      };
      for (const ch of span.chars) {
        if (piece.length) {
          const a = fonts[piece[0].font], b = fonts[ch.font];
          const inFraction = piece.filter((c) => c.c === FRACTION_START).length > piece.filter((c) => c.c === FRACTION_END).length;
          if (!inFraction && (!!a.bold !== !!b.bold || !!a.italic !== !!b.italic)) flushPiece();
        }
        piece.push(ch);
      }
      flushPiece();
    });
    prev = ln;
  }
  const out = runs.filter((r) => r.text);
  if (out.length) {
    out[0].text = out[0].text.trimStart();
    out[out.length - 1].text = out[out.length - 1].text.trimEnd();
  }
  return out;
}
function stripPrefix(runs, prefix) {
  let n = prefix.length;
  for (const r of runs) {
    if (n <= 0) break;
    const cut = Math.min(n, r.text.length);
    r.text = r.text.slice(cut);
    n -= cut;
  }
  const out = runs.filter((r) => r.text);
  if (out.length) out[0].text = out[0].text.trimStart();
  return out;
}
function family(name) {
  let base = name.split("+").pop().split(/[-,]/)[0].replace(/(PSMT|PS|MT)$/, "");
  base = base.replace(/(Bold|Italic|Oblique|Regular|Semibold|SemiBold|Black|Light|Medium|Book)+$/, "");
  return base.replace(/([a-z])([A-Z])/g, "$1 $2").trim() || name;
}
const BARE_LETTER = /^([A-Ea-e])\s+\S/;
function letteredOptions(lines) {
  const found = new Map();
  const starts = lines.map((ln, i) => [i, BARE_LETTER.exec(ln.text)?.[1]]).filter(([, l]) => l);
  starts.forEach(([i, letter], k) => {
    if (!"Aa".includes(letter) || found.has(lines[i])) return;
    const x0 = lines[i].x0, size = Math.max(lines[i].size, 4);
    let run = [[i, letter]], last = i;
    for (const [j, nxt] of starts.slice(k + 1)) {
      const expected = String.fromCharCode(run[run.length - 1][1].charCodeAt(0) + 1);
      if (j - last > 6) break;
      if (run.length === 1 && nxt === letter && Math.abs(lines[j].x0 - x0) <= size * 0.3) { run = [[j, nxt]]; last = j; continue; }
      if (nxt === expected && Math.abs(lines[j].x0 - x0) <= size * 0.3) {
        run.push([j, nxt]);
        last = j;
        if ("Ee".includes(nxt)) break;
      }
    }
    if (run.length >= 3) for (const [j, l] of run) found.set(lines[j], l);
  });
  return found;
}
function linesToBlocks(lines, pageEdges = null) {
  const blocks = [];
  let group = [];
  let kind = "paragraph";
  const edges = pageEdges || (lines.length > 1 ? rightEdges(lines) : new Map());
  const options = lines.length >= 3 ? letteredOptions(lines) : new Map();
  const flush = () => {
    if (!group.length) return;
    const x0 = Math.min(...group.map((l) => l.x0)), y0 = Math.min(...group.map((l) => l.y0));
    const x1 = Math.max(...group.map((l) => l.x1)), y1 = Math.max(...group.map((l) => l.y1));
    const size = median(group.map((l) => l.size));
    let b;
    if (kind === "code") {
      const indent = (l) => " ".repeat(Math.max(0, Math.round((l.x0 - x0) / Math.max(size * 0.6, 1))));
      b = newBlock("code", [x0, y0, x1, y1], { text: group.map((l) => indent(l) + l.text).join("\n") });
    } else if (kind === "formula") {
      let segs = [], number = null;
      for (const ln of group) {
        const spans = [...ln.spans];
        if (spans.length > 1 && EQ_NUMBER.test(spans[spans.length - 1].text.trim())) number = spans.pop().text.trim();
        if (segs.length) segs.push(["n", " "]);
        segs = segs.concat(new Line(spans).segments);
      }
      b = newBlock("formula", [x0, y0, x1, y1], { text: segmentsText(segs).trim(), latex: segmentsLatex(segs), number });
    } else {
      const text = joinLines(group, edges);
      b = newBlock(kind, [x0, y0, x1, y1], { text });
      let runs = runsOf(group, edges);
      if (kind === "list_item") {
        b.marker = listStart(text) || options.get(group[0]) || null;
        if (b.marker) {
          b.text = text.trimStart().slice(b.marker.length).trim();
          runs = stripPrefix(runs, b.marker);
        }
      }
      if (runs.length > 1 || (runs.length && (runs[0].bold || runs[0].italic || runs[0].script || runs[0].latex))) b.runs = runs;
      b.line_boxes = group.map((l) => [l.x0, l.y0, l.x1, l.y1]);
    }
    const glyphFonts = group.flatMap((l) => l.spans.flatMap((s) => s.chars.map((c) => [s.fonts[c.font], c.pt])));
    const pts = glyphFonts.map(([, pt]) => pt).filter(Boolean);
    if (pts.length) b.pt = Math.round(median(pts) * 10) / 10;
    const gaps = group.flatMap((l) => l.spans.flatMap((s) => s.chars.slice(1).filter((c) => !c.space).map((c) => c.x0 - s.chars[s.chars.indexOf(c) - 1].x1)));
    if (gaps.length >= 4 && median(gaps) > size * 0.08) b.tracking = Math.round(median(gaps) * 10) / 10;
    const names = new Map();
    for (const [f] of glyphFonts) if (f.name) names.set(f.name, (names.get(f.name) || 0) + 1);
    if (names.size) b.font = family([...names.entries()].sort((a, c) => c[1] - a[1])[0][0]);
    b.font_size = size;
    b.bold = group.every((l) => l.bold);
    b.lines = group.length;
    blocks.push(b);
    group = [];
    kind = "paragraph";
  };
  lines.forEach((ln, idx) => {
    const text = ln.text;
    if (!text.trim()) return;
    let thisKind = "paragraph";
    if (ln.mono && text.length > 1) thisKind = "code";
    else if (listStart(text) || options.has(ln)) thisKind = "list_item";
    else if (formulaLike(ln)) thisKind = "formula";
    if (group.length) {
      const prev = group[group.length - 1];
      const size = Math.max(prev.size, 4);
      const gap = ln.y0 - prev.y1;
      const overlap = Math.min(prev.x1, ln.x1) - Math.max(prev.x0, ln.x0);
      const sameStyle = Math.abs(ln.size - prev.size) <= size * 0.15 && ln.bold === prev.bold;
      let cont = sameLeading(gap, size, group, lines, idx) && overlap > 0 && sameStyle;
      if (kind === "code") cont = thisKind === "code" && gap <= size * 1.2 && overlap > -size;
      else if (kind === "formula") cont = thisKind === "formula" && gap <= size * 0.9 && !newEquation(prev, ln, size);
      else if (["list_item", "formula", "code"].includes(thisKind)) cont = false;
      else if (kind === "list_item") {
        const edge = edges.get(prev) ?? Math.max(...group.map((g) => g.x1));
        const wrapped = ln.x0 >= group[0].x0 - 2 && prev.x1 >= edge - size * 2;
        const afterItem = group.length === 1 && idx >= 2 && lines[idx - 1] === prev && blocks.length && blocks[blocks.length - 1].type === "list_item";
        const above = afterItem ? lineGap(lines[idx - 2], prev) : null;
        const apart = above !== null && gap > size * PARA_GAP_EM && gap - above > Math.max(1.5, gap * 0.2);
        cont = cont && (ln.x0 >= group[0].x0 + size * 0.3 || wrapped) && !apart && !hardBreak(prev, ln, edges) && !(group[0].italic && !ln.italic);
      }
      else {
        const shortPrev = prev.x1 < Math.max(...group.map((g) => g.x1)) - size * 2.5;
        if (shortPrev && /[.:!?]$/.test(prev.text.trimEnd())) cont = false;
        if (ln.x0 > prev.x0 + size * 0.9 && !shortPrev) cont = false;
      }
      if (!cont) flush();
    }
    if (!group.length) kind = thisKind;
    group.push(ln);
  });
  flush();
  return blocks;
}
function layoutFormat(page) {
  const text = page.blocks.filter((b) => b.line_boxes && !FURNITURE.has(b.type));
  if (!text.length) return;
  const cols = columns(page.blocks.filter((b) => b.bbox && !FURNITURE.has(b.type) && b.type !== "figure").map((b) => b.bbox));
  for (const b of text) {
    const [left, right] = areaOf(b.bbox, cols);
    const width = Math.max(right - left, 1), mid = (left + right) / 2, tol = Math.max(3, width * 0.012);
    const boxes = b.line_boxes;
    const x0s = boxes.map((l) => l[0]), x1s = boxes.map((l) => l[2]);
    const centred = x0s.every((a, i) => Math.abs((a + x1s[i]) / 2 - mid) <= tol * 1.5);
    let align = "left";
    if (boxes.length >= 2 && x1s.slice(0, -1).every((e) => Math.abs(e - right) <= tol) && Math.min(...x0s) <= left + tol) align = "justify";
    else if (centred && Math.min(...x0s) > left + width * 0.05) align = "center";
    else if (x1s.every((e) => Math.abs(e - right) <= tol) && Math.min(...x0s) > left + width * 0.3) align = "right";
    const fmt = { align };
    if (align === "left" || align === "justify") {
      const base = boxes.length > 1 ? Math.min(...x0s.slice(1)) : x0s[0];
      if (base - left > tol) fmt.indent = Math.round((base - left) * 10) / 10;
      if (boxes.length > 1 && Math.abs(x0s[0] - base) > tol) fmt.first_line = Math.round((x0s[0] - base) * 10) / 10;
    }
    if (boxes.length >= 2 && b.pt) {
      const pitch = median(boxes.slice(1).map((l, k) => l[3] - boxes[k][3]));
      const multiple = pitch / (b.pt * 1.15);
      if (multiple > 1.2) fmt.line_spacing = Math.round(multiple * 100) / 100;
      if (b.pt * 0.9 <= pitch && pitch <= b.pt * 3) fmt.leading = Math.round(pitch * 10) / 10;
    }
    b.format = fmt;
  }
}

function newBlock(type, bbox, extra = {}) {
  return { id: "", type, order: 0, bbox: bbox ? bbox.map((v) => Math.round(v * 100) / 100) : null, text: "", ...extra };
}

const BOLD_NAME = /bold|black|heavy|semibold|demi|medi(ital)?$|^cmbx|^cmb\d/;
const ITALIC_NAME = /italic|oblique|ital$|^cmti|^cmsl/;
const IDENTITY = [1, 0, 0, 1, 0, 0];
const mul = (m, n) => pdfjsLib.Util.transform(m, n);
const apply = (m, x, y) => [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];

async function fontInfo(page, fontName, style) {
  let name = style?.fontFamily || "";
  try {
    if (page.commonObjs.has(fontName)) {
      const f = page.commonObjs.get(fontName);
      name = f?.name || f?.loadedName || name;
    }
  } catch {  }
  const low = name.toLowerCase().split("+").pop();
  return {
    name,
    bold: BOLD_NAME.test(low),
    italic: ITALIC_NAME.test(low),
    math: isMathFont(low),
    mono: /mono|courier|consol|menlo|inconsolata/.test(low) || style?.fontFamily === "monospace",
  };
}

const STANDARD_METRICS = [[/arial|helvetica|liberationsans|arimo/i, [0.905, -0.212]], [/times|liberationserif|tinos/i, [0.891, -0.216]], [/courier|liberationmono|cousine/i, [0.833, -0.3]]];
function lineMetrics(f) {
  if (f?.missingFile) for (const [re, m] of STANDARD_METRICS) if (re.test(f.name || "")) return m;
  return [f?.ascent || 0.8, f?.descent || -0.2];
}
function readGlyphs(page, viewport, ops, tex = false) {
  const O = pdfjsLib.OPS;
  const fonts = [];
  const fontIndex = new Map();
  const chars = [], rotated = [];
  let ctm = viewport.transform.slice();
  let st = { key: null, size: 0, cs: 0, ws: 0, hs: 1, lead: 0, rise: 0, mode: 0, fill: [0, 0, 0] };
  const stack = [];
  let tm = IDENTITY.slice(), tlm = IDENTITY.slice();
  let space = 0, newline = false;
  let negate = false;

  const font = () => {
    let fi = fontIndex.get(st.key);
    if (fi === undefined) {
      let f = null;
      try { if (page.commonObjs.has(st.key)) f = page.commonObjs.get(st.key); } catch {  }
      const name = f?.name || st.key || "";
      const low = name.toLowerCase().split("+").pop();
      fi = fonts.length;
      fontIndex.set(st.key, fi);
      fonts.push({
        name, obj: f,
        bold: !!f?.bold || !!f?.black || BOLD_NAME.test(low),
        italic: !!f?.italic || ITALIC_NAME.test(low),
        math: isMathFont(low),
        mono: /mono|courier|consol|menlo|inconsolata/.test(low),
        tex: texEncoding(name),
      });
    }
    return fi;
  };
  const moveText = (tx, ty) => {
    tlm = mul(tlm, [1, 0, 0, 1, tx, ty]);
    tm = tlm.slice();
    if (ty) newline = true;
  };
  const show = (items) => {
    const fi = font();
    const f = fonts[fi].obj;
    const fm = f?.fontMatrix || [0.001, 0, 0, 0.001, 0, 0];
    const [asc, desc] = lineMetrics(f);
    const white = Math.min(...st.fill) >= 250 && (st.mode === 0 || st.mode === 4);
    for (const it of items) {
      if (typeof it === "number") {
        tm = mul(tm, [1, 0, 0, 1, (-it / 1000) * st.size * st.hs, 0]);
        if (it < -120 && !space) space = 1;
        continue;
      }
      if (!it) continue;
      if (Array.isArray(it)) { show(it); continue; }
      const w0 = (it.width || 0) * fm[0];
      const trm = mul(ctm, mul(tm, [st.size * st.hs, 0, 0, st.size, 0, st.rise]));
      let uni = it.unicode || "";
      const cp = uni.codePointAt(0) ?? -1;
      let symbol = texGlyph(f?.differences?.[it.originalCharCode]);
      if (symbol === undefined && tex && fonts[fi].tex && uni.length === 1 && cp === it.originalCharCode) symbol = texChar(cp, fonts[fi].tex);
      let unmapped = false;
      if (symbol === undefined && cp >= 0 && cp < 32 && cp !== 9 && cp !== 10 && cp !== 13 && uni.length === 1) { symbol = ""; unmapped = cp !== 2; }
      if (symbol === NOT) { negate = true; symbol = ""; }
      else if (symbol) { uni = negate ? NEGATED[symbol] || symbol : symbol; negate = false; }
      else if (symbol === undefined && negate && uni.trim()) { uni = NEGATED[uni] || uni; negate = false; }
      if (uni === "¬" && st.size < 2) {
        space = Math.max(space, 1);
      } else if (symbol === "" && unmapped) {
        const pts = [apply(trm, 0, desc), apply(trm, w0, desc), apply(trm, 0, asc), apply(trm, w0, asc)];
        const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
        const ch = { c: "\u0000", x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys), font: fi, space, newline, white, unmapped: `${st.key}:${cp}` };
        if (ch.y1 - ch.y0 > 0.1 && ch.x1 - ch.x0 > 0.05) { chars.push(ch); space = 0; newline = false; }
      } else if (symbol === "") {
      } else if (!symbol && (it.isSpace || !uni.trim())) {
        space = 2;
      } else {
        const parts = [...uni].map((g) => normalizeChar(g, fonts[fi].name)).join("");
        const glyphs = [...parts].filter((g) => g && !/\s/.test(g));
        glyphs.forEach((g, k) => {
          const a = (w0 * k) / glyphs.length, b = (w0 * (k + 1)) / glyphs.length;
          const pts = [apply(trm, a, desc), apply(trm, b, desc), apply(trm, a, asc), apply(trm, b, asc)];
          const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
          const ch = {
            c: g === HYPHEN_MARK ? "-" : g, x0: Math.min(...xs), x1: Math.max(...xs),
            y0: Math.min(...ys), y1: Math.max(...ys), font: fi, space, newline, white,
            pt: st.size * Math.sqrt(Math.abs(trm[0] * trm[3] - trm[1] * trm[2])) / Math.max(st.size, 1e-6),
            skew: skewed(trm),
          };
          if (ch.y1 - ch.y0 > 0.1) (Math.abs(trm[1]) > Math.abs(trm[0]) * 0.2 ? rotated : chars).push(ch);
          space = 0;
          newline = false;
        });
      }
      const tx = (w0 * st.size + st.cs + (it.isSpace ? st.ws : 0)) * st.hs;
      tm = mul(tm, [1, 0, 0, 1, tx, 0]);
    }
  };
  const color = (fn, args) => {
    if (fn === O.setFillRGBColor) {
      const c = args[0];
      st.fill = typeof c === "string" ? [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)) : [...args].map((v) => (v <= 1 ? v * 255 : v));
    } else if (fn === O.setFillGray) st.fill = [args[0] * 255, args[0] * 255, args[0] * 255];
    else if (fn === O.setFillCMYKColor) {
      const [c, m, y, k] = args;
      st.fill = [255 * (1 - c) * (1 - k), 255 * (1 - m) * (1 - k), 255 * (1 - y) * (1 - k)];
    }
  };
  for (let i = 0; i < ops.fnArray.length; i++) {
    const fn = ops.fnArray[i], args = ops.argsArray[i];
    switch (fn) {
      case O.save: stack.push({ ctm: ctm.slice(), st: { ...st, fill: [...st.fill] } }); break;
      case O.restore: if (stack.length) ({ ctm, st } = stack.pop()); break;
      case O.transform: ctm = mul(ctm, args); break;
      case O.paintFormXObjectBegin: stack.push({ ctm: ctm.slice(), st: { ...st, fill: [...st.fill] } }); if (args[0]) ctm = mul(ctm, args[0]); break;
      case O.paintFormXObjectEnd: if (stack.length) ({ ctm, st } = stack.pop()); break;
      case O.beginText: tm = IDENTITY.slice(); tlm = IDENTITY.slice(); break;
      case O.setFont: st.key = args[0]; st.size = args[1]; break;
      case O.setTextMatrix: tlm = (args.length === 6 ? args : args[0]).slice(0, 6); tm = tlm.slice(); newline = true; break;
      case O.moveText: moveText(args[0], args[1]); break;
      case O.setLeadingMoveText: st.lead = -args[1]; moveText(args[0], args[1]); break;
      case O.nextLine: moveText(0, -st.lead); break;
      case O.setLeading: st.lead = args[0]; break;
      case O.setCharSpacing: st.cs = args[0]; break;
      case O.setWordSpacing: st.ws = args[0]; break;
      case O.setHScale: st.hs = args[0] / 100; break;
      case O.setTextRise: st.rise = args[0]; break;
      case O.setTextRenderingMode: st.mode = args[0]; break;
      case O.showText: case O.showSpacedText: show(args[0]); break;
      case O.nextLineShowText: moveText(0, -st.lead); show(args[0]); break;
      case O.nextLineSetSpacingShowText: st.ws = args[0]; st.cs = args[1]; moveText(0, -st.lead); show(args[2]); break;
      default: color(fn, args);
    }
  }
  return { chars: withoutParagraphMarks(chars), rotated, fonts };
}

// White text on white paper is dropped; kept on a coloured cell, an image or a thick coloured
// stroke drawn as a band behind it (the label banners of UNESP). Python looks at the rendered
// page instead (layout._visible).
function visibleOnly(list, g) {
  const under = [...g.fills, ...g.images, ...(g.bands || [])];
  return list.filter((c) => !c.white || under.some((b) => b[0] <= (c.x0 + c.x1) / 2 && (c.x0 + c.x1) / 2 <= b[2] && b[1] <= (c.y0 + c.y1) / 2 && (c.y0 + c.y1) / 2 <= b[3]));
}


const skewed = (m) => Math.abs(m[1]) > Math.abs(m[0]) * 0.2 && Math.abs(m[0]) > Math.abs(m[1]) * 0.2;

async function readChars(page, viewport, textContent) {
  const fonts = [];
  const fontIndex = new Map();
  const chars = [], rotated = [];
  let newline = false;
  let space = 0;
  for (const it of textContent.items) {
    if (!("str" in it)) continue;
    if (!it.str.trim()) {
      if (it.str) space = Math.max(space, 1);
      if (it.hasEOL) newline = true;
      continue;
    }
    let fi = fontIndex.get(it.fontName);
    if (fi === undefined) {
      fi = fonts.length;
      fontIndex.set(it.fontName, fi);
      fonts.push(await fontInfo(page, it.fontName, textContent.styles[it.fontName]));
    }
    const tx = mul(viewport.transform, it.transform);
    const fh = Math.hypot(tx[2], tx[3]);
    if (fh <= 0.1) continue;
    const isRotated = Math.abs(tx[1]) > Math.abs(tx[0]) * 0.2;
    const st = textContent.styles[it.fontName] || {};
    const asc = st.ascent || 0.8, desc = st.descent || -0.2;
    const along = Math.hypot(tx[0], tx[1]) || 1;
    const ux = tx[0] / along, uy = tx[1] / along;
    const vx = tx[2] / fh, vy = tx[3] / fh;
    const glyphs = [...it.str];
    if (glyphs.length > 2 && SPACING_ACCENTS[glyphs[0]] && glyphs[1] === " ") glyphs.splice(1, 1);
    const w = it.width * viewport.scale;
    const n = glyphs.length;
    glyphs.forEach((g, k) => {
      const c = normalizeChar(g, fonts[fi].name);
      if (!c || /\s/.test(c)) { space = 2; return; }
      const sx = tx[4] + ux * (w * k) / n, sy = tx[5] + uy * (w * k) / n;
      const ex = sx + ux * w / n, ey = sy + uy * w / n;
      const xs = [sx + vx * fh * desc, sx + vx * fh * asc, ex + vx * fh * desc, ex + vx * fh * asc];
      const ys = [sy + vy * fh * desc, sy + vy * fh * asc, ey + vy * fh * desc, ey + vy * fh * asc];
      const ch = {
        c: c === HYPHEN_MARK ? "-" : c, x0: Math.min(...xs), x1: Math.max(...xs),
        y0: Math.min(...ys), y1: Math.max(...ys), font: fi, space, newline, skew: skewed(tx),
      };
      (isRotated ? rotated : chars).push(ch);
      space = 0;
      newline = false;
    });
    if (it.hasEOL) newline = true;
  }
  return { chars: withoutParagraphMarks(chars), rotated, fonts };
}

function withoutParagraphMarks(chars) {
  const out = [];
  chars.forEach((c, i) => {
    if (c.c === "¬" && out.length && out[out.length - 1].c.trim()) {
      const nxt = chars[i + 1];
      const prev = out[out.length - 1];
      const gap = nxt && nxt.x0 - c.x1 > Math.max(c.y1 - c.y0, prev.y1 - prev.y0) * 0.15;
      if (!nxt || nxt.c === "¬" || nxt.newline || nxt.space || gap || !nxt.c.trim() || nxt.x0 < c.x0) return;
    }
    out.push(c);
  });
  return out;
}

async function readGraphics(page, viewport, width, height, ops) {
  const g = { hrules: [], vrules: [], ink: [], images: [], fills: [], bands: [] };
  ops = ops || (await page.getOperatorList());
  const O = pdfjsLib.OPS;
  const pageArea = width * height;
  let ctm = viewport.transform.slice();
  const stack = [];
  let pending = null;
  let clip = null, clipNext = false;
  let lineWidth = 1;
  const clipped = (b) => clip ? [Math.max(b[0], clip[0]), Math.max(b[1], clip[1]), Math.min(b[2], clip[2]), Math.min(b[3], clip[3])] : b;

  const toPage = (m, x0, y0, x1, y1) => {
    const pts = [apply(m, x0, y0), apply(m, x1, y0), apply(m, x0, y1), apply(m, x1, y1)];
    const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  };
  const addBoxRules = (b) => {
    const [x0, y0, x1, y1] = b;
    const w = x1 - x0, h = y1 - y0;
    if ((w <= RULE_MAX && h > 3) || (w <= 4.5 && h > w * 6)) g.vrules.push([(x0 + x1) / 2, y0, y1]);
    else if ((h <= RULE_MAX && w > 3) || (h <= 4.5 && w > h * 6)) g.hrules.push([(y0 + y1) / 2, x0, x1]);
    else if (w * h < pageArea * 0.6) {
      g.hrules.push([y0, x0, x1], [y1, x0, x1]);
      g.vrules.push([x0, y0, y1], [x1, y0, y1]);
    }
  };
  const paint = (path, fill, stroke) => {
    if (path && clipNext) {
      clip = clipped(path.box);
      clipNext = false;
    }
    if (!path || (!fill && !stroke)) return;
    if (clip) {
      const half = stroke ? lineWidth / 2 : 0;
      const [a, b, c, d] = path.box;
      const box = clipped([a - half, b - half, c + half, d + half]);
      if (box[2] < box[0] || box[3] < box[1]) return;
      path = { ...path, box: [Math.max(box[0], a), Math.max(box[1], b), Math.min(box[2], c), Math.min(box[3], d)] };
    }
    if (fill && !stroke && path.white) return;
    if (fill && !path.white) g.fills.push(path.box);
    if (stroke && !strokeWhite && lineWidth > RULE_MAX) {
      const half = lineWidth / 2, [a, b, c, d] = path.box;
      g.bands.push([a - half, b - half, c + half, d + half]);
    }
    const { box, segs, curves, rects } = path;
    if (box[2] < -5 || box[3] < -5 || box[0] > width + 5 || box[1] > height + 5) return;
    const w = box[2] - box[0], h = box[3] - box[1];
    if (stroke && lineWidth > RULE_MAX && curves === 0 && !rects.length && segs.length) {
      const half = lineWidth / 2;
      for (const [k, pos, a, b] of segs.filter((x) => x)) addBoxRules(k === "h" ? [a, pos - half, b, pos + half] : [pos - half, a, pos + half, b]);
      return;
    }
    if (curves === 0 && (rects.length || segs.length)) {
      rects.forEach(addBoxRules);
      const straight = segs.filter((s) => s);
      if (straight.length) {
        straight.forEach(([k, pos, a, b]) => (k === "h" ? g.hrules : g.vrules).push([pos, a, b]));
        return;
      }
      if (rects.length) return;
    }
    if (w * h < pageArea * 0.9) g.ink.push(box);
  };

  let fillColor = [0, 0, 0];
  let strokeWhite = false;
  for (let i = 0; i < ops.fnArray.length; i++) {
    const fn = ops.fnArray[i], args = ops.argsArray[i];
    switch (fn) {
      case O.save: stack.push([ctm.slice(), clip, lineWidth]); break;
      case O.restore: if (stack.length) [ctm, clip, lineWidth] = stack.pop(); break;
      case O.setLineWidth: lineWidth = args[0] * Math.sqrt(Math.abs(ctm[0] * ctm[3] - ctm[1] * ctm[2])); break;
      case O.clip: case O.eoClip: clipNext = true; break;
      case O.transform: ctm = mul(ctm, args); break;
      case O.paintFormXObjectBegin: stack.push([ctm.slice(), clip, lineWidth]); if (args[0]) ctm = mul(ctm, args[0]); break;
      case O.paintFormXObjectEnd: if (stack.length) [ctm, clip, lineWidth] = stack.pop(); break;
      case O.setFillRGBColor: {
        const c = args[0];
        fillColor = typeof c === "string" ? [parseInt(c.slice(1, 3), 16), parseInt(c.slice(3, 5), 16), parseInt(c.slice(5, 7), 16)] : [...args];
        break;
      }
      case O.setFillGray: fillColor = [args[0] * 255, args[0] * 255, args[0] * 255]; break;
      case O.setStrokeRGBColor: {
        const c = args[0];
        const rgb = typeof c === "string" ? [1, 3, 5].map((k) => parseInt(c.slice(k, k + 2), 16)) : [...args];
        strokeWhite = Math.min(...rgb) >= 250;
        break;
      }
      case O.setStrokeGray: strokeWhite = args[0] * 255 >= 250; break;
      case O.setStrokeColorN: strokeWhite = false; break;
      case O.constructPath: {
        const [pathOps, coords] = args;
        let k = 0, cx = 0, cy = 0;
        const segs = [], rects = [];
        let curves = 0;
        const pts = [];
        for (const op of pathOps) {
          if (op === O.rectangle) {
            const [x, y, w, h] = coords.slice(k, k + 4); k += 4;
            rects.push(toPage(ctm, x, y, x + w, y + h));
            pts.push(apply(ctm, x, y), apply(ctm, x + w, y + h));
          } else if (op === O.moveTo) {
            [cx, cy] = [coords[k], coords[k + 1]]; k += 2;
            pts.push(apply(ctm, cx, cy));
          } else if (op === O.lineTo) {
            const [nx, ny] = [coords[k], coords[k + 1]]; k += 2;
            const [ax, ay] = apply(ctm, cx, cy), [bx, by] = apply(ctm, nx, ny);
            if (Math.abs(ay - by) <= 0.5 && Math.abs(ax - bx) > 3) segs.push(["h", (ay + by) / 2, Math.min(ax, bx), Math.max(ax, bx)]);
            else if (Math.abs(ax - bx) <= 0.5 && Math.abs(ay - by) > 3) segs.push(["v", (ax + bx) / 2, Math.min(ay, by), Math.max(ay, by)]);
            else curves++;
            pts.push([bx, by]);
            [cx, cy] = [nx, ny];
          } else if (op === O.curveTo) {
            curves++; pts.push(apply(ctm, coords[k], coords[k + 1]), apply(ctm, coords[k + 2], coords[k + 3]));
            [cx, cy] = [coords[k + 4], coords[k + 5]]; k += 6; pts.push(apply(ctm, cx, cy));
          } else if (op === O.curveTo2 || op === O.curveTo3) {
            curves++; pts.push(apply(ctm, coords[k], coords[k + 1]));
            [cx, cy] = [coords[k + 2], coords[k + 3]]; k += 4; pts.push(apply(ctm, cx, cy));
          }
        }
        if (!pts.length) { pending = null; break; }
        const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
        const box = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
        pending = { box, segs, curves, rects, white: Math.min(...fillColor) >= 250 };
        break;
      }
      case O.fill: case O.eoFill: paint(pending, true, false); pending = null; break;
      case O.stroke: case O.closeStroke: paint(pending, false, true); pending = null; break;
      case O.fillStroke: case O.eoFillStroke: case O.closeFillStroke: case O.closeEOFillStroke:
        paint(pending, true, true); pending = null; break;
      case O.endPath: if (clipNext) paint(pending, false, false); pending = null; break;
      case O.paintImageXObject: case O.paintInlineImageXObject: case O.paintImageMaskXObject:
      case O.paintImageXObjectRepeat: case O.paintSolidColorImageMask: {
        const b = clipped(toPage(ctm, 0, 0, 1, 1));
        if (b[2] - b[0] >= 8 && b[3] - b[1] >= 8) g.images.push(b);
        break;
      }
      default: break;
    }
  }
  return g;
}

async function analyzePage(pdf, number, opts) {
  const page = await pdf.getPage(number);
  const viewport = page.getViewport({ scale: 1, rotation: 0 });
  const width = viewport.width, height = viewport.height;
  const drawn = opts.images && typeof document !== "undefined" ? await drawPage(page, opts.imageScale || 2) : null;
  const ops = drawn?.ops || (await page.getOperatorList());
  const g = await readGraphics(page, viewport, width, height, ops);
  let { chars, rotated, fonts } = readGlyphs(page, viewport, ops, opts.tex);
  if (!chars.length && !rotated.length) {
    ({ chars, rotated, fonts } = await readChars(page, viewport, await page.getTextContent()));
  }
  chars = await readUnmapped(page, readable(chars, width, height));
  chars = vectorArrows(chars);
  accentedCapitals(chars);
  chars = visibleOnly(chars, g);
  rotated = visibleOnly(readable(rotated, width, height), g);
  chars = typesetMath(chars, g);
  const pageGaps = [];
  let spans = chars.length ? buildSpans(chars, fonts, pageGaps) : [];
  let stamps;
  [stamps, rotated] = stampedText(rotated, fonts, width, height);
  const rotSpans = groupRotated(rotated).map((grp) => new Span(grp, fonts, true));
  const sizes = new Map();
  for (const c of chars) { const k = Math.round(charSize(c) * 2) / 2; sizes.set(k, (sizes.get(k) || 0) + 1); }
  let body = 10, bestN = 0;
  for (const [k, n] of sizes) if (n > bestN) [body, bestN] = [k, n];
  let labels;
  [labels, spans] = marginQuestionLabels(spans, body, width);

  const charts = chartRegions(g, width, height, spans);
  charts.push(...schematicBars(g, spans, width * height));
  charts.push(...optionDrawings(g, spans));
  let tables = [];
  if (opts.tables) [tables, spans] = detectRuledTables(spans, withoutRulesIn(g, charts));
  let figures;
  [figures, spans] = detectFigures(g, [...spans, ...rotSpans], tables, width, height, charts, body);
  let lone;
  [lone, spans] = loneQuestionLabels(spans, body);
  labels.push(...lone);

  const atoms = spans.map((s) => atom("span", s.x0, s.y0, s.x1, s.y1, { span: s }));
  for (const b of [...tables, ...figures]) atoms.push(atom(b.type, ...b.bbox, { block: b }));
  atoms.push(...labels);
  const textGaps = pageGaps.length <= 2 ? pageGaps : [];
  const bands = readingOrder(atoms, Math.max(GUTTER_MIN, body * 0.8), textGaps, proseGutters(spans, textGaps));

  const blocks = [];
  let pendingLines = [];
  const bandLines = bands.map((band) => {
    const inBand = band.filter((a) => a.span).map((a) => a.span);
    return inBand.length ? new Line(inBand) : null;
  });
  const edges = rightEdges(bandLines.filter(Boolean));
  const flushLines = () => { blocks.push(...linesToBlocks(pendingLines, edges)); pendingLines = []; };
  for (let i = 0; i < bands.length; ) {
    const band = bands[i];
    if (band.length === 1 && band[0].kind !== "span") { flushLines(); blocks.push(band[0].block); i++; continue; }
    if (opts.tables && band.length >= 2) {
      const [table, j] = unruledTable(bands, i, body);
      if (table) { flushLines(); blocks.push(...(optionGrid(table) || [table])); i = j; continue; }
    }
    for (const a of band) if (a.kind !== "span") { flushLines(); blocks.push(a.block); }
    if (bandLines[i]) pendingLines.push(bandLines[i]);
    i++;
  }
  flushLines();
  lettersBeforeFigures(blocks);
  optionFigures(blocks);
  optionFormulas(blocks);
  blocks.push(...stamps);
  if (!opts.formulas) blocks.forEach((b) => { if (b.type === "formula") b.type = "paragraph"; });

  const scanned = !chars.length && g.images.some((b) => area(b) > width * height * 0.5);
  const result = { number, width, height, blocks, scanned };
  let crops = null;
  if (drawn) {
    crops = new Map();
    const cut = (b) => { const box = b.bbox.join(); if (!crops.has(box)) crops.set(box, cropOf(drawn.canvas, b, opts.imageScale || 2)); };
    cropTargets(result).forEach(cut);
    try {
      const trial = { ...result, blocks: structuredClone(blocks) };
      absorbFormulaBits(trial);
      composeFigures(trial, body);
      cropTargets(trial).forEach(cut);
    } catch {  }
    drawn.canvas.width = drawn.canvas.height = 0;
  }
  return { page: result, pdfPage: page, sizes, chars: chars.length, crops };
}

function markPieces(b) {
  if (!b.bbox || (b.type !== "list_item" && b.type !== "paragraph")) return null;
  const words = `${b.marker || ""} ${b.text || ""}`.split(/\s+/).filter(Boolean);
  if (words.length < 1 || words.length > 2 || !words.every((w) => optionLetter(w))) return null;
  if (words.length === 1) return [b];
  const [x0, y0, x1, y1] = b.bbox;
  const w = (y1 - y0) * 0.6;
  const piece = (word, box) => (/^[A-E]$/.test(word)
    ? { ...b, type: "paragraph", marker: null, text: word, runs: null, bbox: box }
    : { ...b, type: "list_item", marker: word, text: "", runs: null, bbox: box });
  return [piece(words[0], [x0, y0, x0 + w * words[0].length, y1]), piece(words[1], [x1 - w * words[1].length, y0, x1, y1])];
}
function optionFigures(blocks) {
  let i = 0;
  while (i < blocks.length) {
    let j = i;
    const marks = [], figs = [];
    for (; j < blocks.length; j++) {
      const b = blocks[j];
      const pieces = b.type === "figure" ? null : markPieces(b);
      if (b.type === "figure" && b.bbox) figs.push(b);
      else if (pieces) marks.push(...pieces);
      else break;
    }
    if (marks.length >= 2 && figs.length === marks.length) {
      const pairs = [], free = [...figs];
      for (const m of marks) {
        const h = m.bbox[3] - m.bbox[1], cy = (m.bbox[1] + m.bbox[3]) / 2;
        const near = free.filter((f) => f.bbox[0] - m.bbox[2] >= -2 && f.bbox[0] - m.bbox[2] < 25 && f.bbox[1] - h <= cy && cy <= f.bbox[3]);
        if (!near.length) break;
        const f = near.reduce((a, c) => (c.bbox[0] - m.bbox[2] < a.bbox[0] - m.bbox[2] ? c : a));
        free.splice(free.indexOf(f), 1);
        pairs.push([optionLetter(m.marker || m.text), m, f]);
      }
      const letters = pairs.map((p) => p[0]).sort().join("");
      if (!free.length && "ABCDE".includes(letters)) {
        pairs.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
        blocks.splice(i, j - i, ...pairs.flatMap(([, m, f]) => [m, f]));
      }
    }
    i = Math.max(j, i + 1);
  }
}
function lettersBeforeFigures(blocks) {
  for (let i = 0; i + 1 < blocks.length; i++) {
    const f = blocks[i], b = blocks[i + 1];
    const letter = /^[A-E]$/.test((b.text || "").trim()) ||
      (b.type === "list_item" && !(b.text || "").trim() && /^\(?[A-Ea-e][).]?$/.test((b.marker || "").trim()));
    if (f.type === "figure" && f.bbox && b.bbox && letter &&
        b.bbox[2] <= f.bbox[0] + 2 && f.bbox[1] - (b.bbox[3] - b.bbox[1]) <= (b.bbox[1] + b.bbox[3]) / 2 && (b.bbox[1] + b.bbox[3]) / 2 <= f.bbox[3]) {
      blocks[i] = b; blocks[i + 1] = f;
    }
  }
}
const SCRIPT_LETTER = /^[_^]\{?([A-E])\}?\s+(?=\S)/;
function optionFormulas(blocks) {
  for (const b of blocks) {
    if (b.type !== "formula" || b.marker) continue;
    const m = SCRIPT_LETTER.exec(b.text || "");
    if (!m) continue;
    b.marker = m[1];
    b.text = b.text.slice(m[0].length);
    if (b.latex) b.latex = b.latex.replace(SCRIPT_LETTER, "");
  }
  let changed = true;
  while (changed) {
    changed = false;
    blocks.forEach((b, n) => {
      const m = b.type === "formula" && !b.marker ? /^([A-E]) (?=\S)/.exec(b.text || "") : null;
      if (!m) return;
      const near = new Set(blocks.slice(Math.max(0, n - 3), n + 4).filter((x) => x !== b).map((x) => x.marker));
      const letter = m[1];
      if (!near.has(String.fromCharCode(letter.charCodeAt(0) - 1)) && !near.has(String.fromCharCode(letter.charCodeAt(0) + 1))) return;
      b.marker = letter;
      b.text = b.text.slice(m[0].length);
      if (b.latex && b.latex.startsWith(letter + " ")) b.latex = b.latex.slice(2);
      changed = true;
    });
  }
}

// Text stamped over the finished page: the signature line up a side margin, the slanted
// watermark. Kept as furniture, out of the lines it crosses (see layout._stamps).
const STAMP_MARGIN = 0.12, STAMP_SPAN = 0.25;
function stampedText(chars, fonts, width, height) {
  const stamped = [];
  const reach = (cs, a, b) => cs.reduce((v, c) => Math.max(v, c[b]), -Infinity) - cs.reduce((v, c) => Math.min(v, c[a]), Infinity);
  for (const group of groupRotated(chars.filter((c) => c.skew)))
    if (reach(group, "x0", "x1") > width * STAMP_SPAN && reach(group, "y0", "y1") > height * STAMP_SPAN) stamped.push(group);
  const upright = chars.filter((c) => !c.skew);
  for (const side of [upright.filter((c) => c.x1 <= width * STAMP_MARGIN), upright.filter((c) => c.x0 >= width * (1 - STAMP_MARGIN))])
    if (side.length && reach(side, "y0", "y1") > height * STAMP_SPAN) stamped.push(side);
  const taken = new Set(stamped.flat());
  const blocks = stamped.map((group) => {
    const s = new Span(group, fonts, true);
    return newBlock("footer", [s.x0, s.y0, s.x1, s.y1], { text: s.text });
  });
  return [blocks, chars.filter((c) => !taken.has(c))];
}

function groupRotated(chars) {
  const groups = [];
  for (const ch of chars) {
    const last = groups.length ? groups[groups.length - 1][groups[groups.length - 1].length - 1] : null;
    const d = Math.max(charSize(ch), ch.x1 - ch.x0) * 3;
    if (last && Math.abs((ch.x0 + ch.x1) / 2 - (last.x0 + last.x1) / 2) < d &&
        Math.abs((ch.y0 + ch.y1) / 2 - (last.y0 + last.y1) / 2) < d) groups[groups.length - 1].push(ch);
    else groups.push([ch]);
  }
  return groups;
}

const FURNITURE = new Set(["header", "footer", "page_number"]);

function markBackCover(pages) {
  if (pages.length < 4) return;
  const p = pages[pages.length - 1];
  const blocks = p.blocks.filter((b) => !FURNITURE.has(b.type));
  if (!blocks.length || blocks.some((b) => b.type === "table")) return;
  const tokens = blocks.filter((b) => b.type !== "figure").map((b) => b.text || "").join(" ").split(/\s+/).filter(Boolean);
  const numeric = tokens.filter((t) => /^[\d*º°ª.,:/-]+[A-Z\d*]*$/.test(t)).length;
  const lower = tokens.filter((t) => /^[a-zà-ÿ][a-zà-ÿ]{2,}[.,;:]?$/.test(t)).length;
  if (tokens.length >= 15 && numeric >= tokens.length * 0.3 && lower <= 3) for (const b of blocks) b.type = "footer";
}
const BARE_NUMBER = /^\s*[0-9]{1,4}\s*$/;
function runningNumbers(byPage) {
  const lists = [...byPage.values()];
  if (byPage.size < 2 || !lists.some((v) => v.length)) return true;
  const count = (v) => v.reduce((m, n) => m.set(n, (m.get(n) || 0) + 1), new Map());
  let fixed = count(lists[0]);
  for (const v of lists) {
    const c = count(v);
    fixed = new Map([...fixed].map(([n, k]) => [n, Math.min(k, c.get(n) || 0)]).filter(([, k]) => k > 0));
  }
  const offsets = new Set();
  for (const [page, v] of byPage) {
    const left = new Map(fixed), rest = [];
    for (const n of v) { if (left.get(n) > 0) left.set(n, left.get(n) - 1); else rest.push(n); }
    if (rest.length > 1) return true;
    for (const n of rest) offsets.add(n - page);
  }
  return offsets.size <= 1;
}
function continuesList(b, blocks) {
  if (!b.bbox || !PAGE_NUMBER.test((b.text || "").trim())) return false;
  return blocks.some((a) => a.type === "list_item" && a.bbox && Math.abs(a.bbox[0] - b.bbox[0]) <= 2 &&
    b.bbox[1] - a.bbox[3] >= 0 && b.bbox[1] - a.bbox[3] <= 2.5 * (a.bbox[3] - a.bbox[1]) &&
    PAGE_NUMBER.test((a.text || "").trim()));
}

function markFurniture(pages) {
  const key = (b) => b.type === "figure"
    ? `fig:${b.bbox.map((v, i) => Math.round((i < 2 ? v : v - b.bbox[i - 2]) / 6)).join(",")}`
    : signature(b.text).replace(/^([#•·|–—-]\s*)+|(\s*[#•·|–—-])+$/g, "");
  const zone = (b, p) => {
    if (!b.bbox || !["paragraph", "heading", "list_item", "figure"].includes(b.type)) return null;
    const [x0, y0, x1, y1] = b.bbox;
    if (x1 - x0 < p.width * 0.06 && y1 - y0 > p.height * 0.1 &&
        (x1 <= p.width * 0.1 || x0 >= p.width * 0.9)) return b.type !== "figure" ? "margin" : "margin-figure";
    if (b.bbox[3] <= p.height * EDGE_ZONE + 20 || (b.type === "figure" && b.bbox[1] <= p.height * EDGE_ZONE)) return "header";
    if (b.bbox[1] >= p.height * (1 - EDGE_ZONE) - 20) return "footer";
    return null;
  };
  const counts = new Map(), numbers = new Map();
  for (const p of pages) {
    const seen = new Set();
    for (const b of p.blocks) {
      const z = zone(b, p);
      if (!z) continue;
      seen.add(z + "|" + key(b));
      if (b.type !== "figure") {
        const k = z + "|" + key(b);
        if (!numbers.has(k)) numbers.set(k, new Map());
        numbers.get(k).set(p.number, ((b.text || "").match(/\d+/g) || []).slice(0, 4).map(Number));
      }
    }
    for (const k of seen) counts.set(k, (counts.get(k) || 0) + 1);
  }
  for (const [k, byPage] of numbers) if (!runningNumbers(byPage)) counts.set(k, 0);
  const need = Math.max(2, Math.ceil(pages.length * 0.3));
  const bare = new Map();
  for (const p of pages) for (const b of p.blocks) {
    const z = zone(b, p);
    if ((z === "header" || z === "footer") && b.type !== "figure" && BARE_NUMBER.test(b.text || "")) {
      if (!bare.has(z)) bare.set(z, new Map());
      const byPage = bare.get(z);
      if (!byPage.has(p.number)) byPage.set(p.number, []);
      byPage.get(p.number).push(parseInt(b.text, 10));
    }
  }
  const contentNumbers = new Set([...bare].filter(([, byPage]) => byPage.size >= 3 && (
    [...byPage.values()].filter((v) => v.length > 1).length >= 2 ||
    new Set([...byPage].flatMap(([page, v]) => v.map((n) => n - page))).size > Math.floor(byPage.size / 2))).map(([z]) => z));
  for (const p of pages) {
    const listed = new Map();
    for (const b of p.blocks) {
      if (b.type === "figure" || !PAGE_NUMBER.test((b.text || "").trim())) continue;
      const z = zone(b, p);
      listed.set(z, (listed.get(z) || 0) + 1);
    }
    const letters = p.blocks.filter((b) => b.type !== "figure" && /^[A-E]$/.test((b.text || "").trim())).length;
    for (const b of p.blocks) {
      const z = zone(b, p);
      if (!z) continue;
      const k = key(b);
      if ((listed.get(z) || 0) >= 3 && PAGE_NUMBER.test((b.text || "").trim())) continue;
      if (letters >= 3 && ["C", "D"].includes((b.text || "").trim())) continue;
      if (continuesList(b, p.blocks)) continue;
      if (z === "margin") b.type = "header";
      else if (z === "margin-figure") { if (pages.length >= 2 && (counts.get(z + "|" + k) || 0) >= 2) b.type = "header"; }
      else if (contentNumbers.has(z) && BARE_NUMBER.test(b.text || "")) continue;
      else if (b.type !== "figure" && PAGE_NUMBER.test(b.text.trim())) b.type = "page_number";
      else if (pages.length >= 2 && (counts.get(z + "|" + k) || 0) >= (b.type === "figure" ? 2 : need) && k.length >= 3) b.type = z;
      else if (pages.length >= 2 && b.type !== "figure") {
        for (const [ck, n] of counts) {
          const stamp = ck.slice(ck.indexOf("|") + 1);
          if (n >= need && ck.startsWith(z + "|") && stamp.length >= 20 && stamp.length >= k.length * 0.5 && k.includes(stamp)) { b.type = z; break; }
        }
      }
    }
  }
}

function normalizeSizes(pages, body) {
  const weight = new Map();
  for (const p of pages) for (const b of p.blocks) {
    if (!b.pt || !b.text || b.type !== "paragraph") continue;
    const k = Math.round(b.pt * 2) / 2;
    weight.set(k, (weight.get(k) || 0) + b.text.length);
  }
  let bodyPt = 0, best = 0;
  for (const [k, n] of weight) if (n > best) [bodyPt, best] = [k, n];
  if (!bodyPt) return;
  for (const p of pages) for (const b of p.blocks) if (b.pt && b.font_size) b.font_size = (b.pt / bodyPt) * body;
}

function questionNumbers(pages) {
  const found = pages.flatMap((p) => p.blocks.filter((b) => b.type === "paragraph" && b.bold && /^[0-9]{1,3}$/.test((b.text || "").trim())));
  let run = [], best = [];
  for (const b of found) {
    const n = parseInt(b.text, 10);
    if (run.length && n - parseInt(run[run.length - 1].text, 10) > 0 && n - parseInt(run[run.length - 1].text, 10) <= 4) run.push(b);
    else run = [b];
    if (run.length > best.length) best = [...run];
  }
  if (best.length >= 5) for (const b of best) { b.type = "heading"; b.level = 2; }
}
function classifyHeadings(pages, body) {
  const candidates = [];
  const front = new Set();
  const first = pages[0];
  if (first && first.number === 1) {
    const size = (b) => b.font_size || body;
    const text = first.blocks.filter((b) => b.type === "paragraph" && b.text);
    const titleSize = Math.max(body, ...text.map(size));
    const ti = first.blocks.findIndex((b) => b.type === "paragraph" && b.text && size(b) >= titleSize * 0.98);
    const abstract = first.blocks.find((b, i) => i > ti && b.bbox && b.text && /^(abstract|resumo|summary)/i.test(b.text.trim()));
    const title = first.blocks[ti];
    if (titleSize >= body * 1.3 && title?.bbox && abstract) {
      for (const b of first.blocks) {
        if (b !== title && b.bbox && b.bbox[1] >= title.bbox[3] - 2 && b.bbox[3] <= abstract.bbox[1] + 2 && size(b) < titleSize * 0.9) front.add(b);
      }
    }
  }
  const titles = new Set();
  const tableTitle = (prev) => !!prev && (titles.has(prev) || /^(table|tabela|quadro)\s+[ivxlc\d]+\.?$/i.test((prev.text || "").trim()));
  for (const p of pages) {
    p.blocks.forEach((b, i) => {
      const neighbours = [p.blocks[i - 1], p.blocks[i + 1]].filter(Boolean).map((x) => x.type);
      const romanCaps = () => {
        const l = [...b.text].filter((c) => /\p{L}/u.test(c));
        return /^[IVX]{1,4}\.$/.test(b.marker) && l.length >= 4 && l.every((c) => c === c.toUpperCase() && c !== c.toLowerCase());
      };
      const letterTitle = () => {
        if (!/^[A-Z]\.$/.test(b.marker) || b.text.length > 70 || /[.,;:]$/.test(b.text.trimEnd())) return false;
        const listed = [p.blocks[i - 1], p.blocks[i + 1]].some((x) => x && x.type === "list_item" && /^[A-Z]\.$/.test(x.marker || ""));
        return !listed && /^\p{Lu}/u.test(b.text) && b.text.split(/\s+/).length <= 10;
      };
      const boldSection = b.type === "list_item" && b.bold && /^\d+(\.\d+)*\.?$/.test(b.marker || "") && b.lines <= 2 &&
        b.text.length <= 120 && !/\.$/.test(b.text.trimEnd()) && (b.font_size || body) >= body * 1.05;
      const oneLine = b.type === "list_item" && b.lines === 1 && b.marker && b.text.length <= 80;
      const titled = !!oneLine && (romanCaps() || letterTitle());
      if (boldSection || titled || (oneLine && !neighbours.includes("list_item") &&
          ((/^\d/.test(b.marker) &&
            ((b.font_size || body) >= body * 1.25 || (b.bold && !/\.$/.test(b.text.trimEnd()))))))) {
        if (b.runs?.length) b.runs[0].text = `${b.marker} ${b.runs[0].text}`;
        b.text = `${b.marker} ${b.text}`;
        b.type = "paragraph";
        delete b.marker;
      }
      if (b.type !== "paragraph" || !b.text) return;
      if (titled) { candidates.push([b, "bold"]); return; }
      const text = b.text.trim();
      if (b.lines > 3 || text.length > 200 || /[,;]$/.test(text) || CAPTION.test(text)) return;
      if (!/\p{L}{3}/u.test(text)) return;
      if (front.has(b)) return;
      const size = b.font_size || body;
      const nxt = p.blocks.slice(i + 1).find((x) => !FURNITURE.has(x.type));
      const letters = [...text].filter((c) => /\p{L}/u.test(c));
      const caps = letters.length >= 4 && letters.every((c) => c === c.toUpperCase() && c !== c.toLowerCase()) && text.length <= 90;
      const kv = KEY_VALUE.test(text) && size < body * 1.4;
      if (size >= body * 1.18 && !kv) candidates.push([b, "size"]);
      else if (kv) return;
      else if (b.bold && text.length <= 140 && b.lines <= 2 && !text.endsWith(".") && (!nxt || !nxt.bold || nxt.type !== "paragraph")) candidates.push([b, "bold"]);
      else if (caps && tableTitle(p.blocks[i - 1])) { b.type = "caption"; titles.add(b); }
      else if (caps && b.lines === 1 && !text.endsWith(".")) candidates.push([b, "caps"]);
    });
  }
  const levels = [...new Set(candidates.filter(([, w]) => w === "size").map(([b]) => Math.round((b.font_size || body) * 2) / 2))]
    .sort((a, b) => b - a).slice(0, 3);
  const top = levels.length;
  for (const [b, why] of candidates) {
    b.type = "heading";
    if (why === "size") {
      const key = Math.round((b.font_size || body) * 2) / 2;
      b.level = levels.includes(key) ? levels.indexOf(key) + 1 : top;
    } else b.level = Math.min(6, top + 1);
    const m = NUMBERED_HEADING.exec(b.text);
    if (m && why !== "size") b.level = Math.min(6, Math.max(b.level, (m[1].match(/\./g) || []).length + 1 + (top ? 1 : 0)));
  }
  const numbered = (t) => NUMBERED_HEADING.test(t) || /^([IVX]{1,4}|[A-Z])\.\s/.test(t) || /^(appendix|ap[eê]ndice|anexo)\b/i.test(t);
  for (const p of pages) {
    const out = [];
    for (const b of p.blocks) {
      const a = out[out.length - 1];
      if (a && a.type === "heading" && b.type === "heading" && a.level === b.level && a.bbox && b.bbox && !numbered(b.text) &&
          !/^(quest[ãa]o|question|exerc[íi]cio)\s+\d{1,3}$/i.test(a.text.trim()) &&
          Math.abs((a.font_size || body) - (b.font_size || body)) <= body * 0.1 && !!a.bold === !!b.bold &&
          b.bbox[1] - a.bbox[3] < (b.font_size || body) * 0.9 && b.bbox[1] >= a.bbox[1] &&
          Math.min(a.bbox[2], b.bbox[2]) - Math.max(a.bbox[0], b.bbox[0]) > 0) {
        a.text = /\p{L}-$/u.test(a.text) ? a.text.slice(0, -1) + b.text : `${a.text} ${b.text}`;
        a.bbox = [Math.min(a.bbox[0], b.bbox[0]), a.bbox[1], Math.max(a.bbox[2], b.bbox[2]), Math.max(a.bbox[3], b.bbox[3])];
        a.lines = (a.lines || 1) + (b.lines || 1);
        delete a.runs;
        if (a.line_boxes && b.line_boxes) a.line_boxes = [...a.line_boxes, ...b.line_boxes];
        continue;
      }
      out.push(b);
    }
    p.blocks = out;
  }
}

function joinOptionTails(pages) {
  let prev = null, prevPage = null;
  const plain = (text) => ({ text, bold: false, italic: false, script: null });
  for (const p of pages) {
    const keep = [];
    for (const b of p.blocks) {
      if (FURNITURE.has(b.type)) { keep.push(b); continue; }
      const t = (b.text || "").trim();
      if (prev && prev.type === "list_item" && b.type === "paragraph" && /^\p{Ll}/u.test(t) &&
          !/[.!?:;]$/.test((prev.text || "").trimEnd()) &&
          (!prev.bbox || !b.bbox || b.bbox[1] < prev.bbox[1] || p !== prevPage) && p.number - prevPage.number <= 1) {
        const before = (prev.text || "").trimEnd();
        prev.text = before + " " + t;
        if (p !== prevPage) prev.continues = [...(prev.continues || []), { page: p.number, bbox: b.bbox, text: t }];
        if (prev.runs || b.runs) prev.runs = [...(prev.runs || [plain(before)]), plain(" "), ...(b.runs || [plain(t)])];
        continue;
      }
      keep.push(b);
      prev = b; prevPage = p;
    }
    p.blocks = keep;
  }
}
const QUESTION_WORD = /^quest[ãa]o$/i;
const nfc = (cs) => cs.map((c) => c.c).join("").normalize("NFC");
// The word and the number read as one span, the word as exponents of the number
// ("1^(QU)8^(ESTÃO)"): apart (see layout._interleaved).
function interleavedLabel(s, body) {
  const digits = s.chars.filter((c) => /^[0-9]$/.test(c.c) && c.y1 - c.y0 >= body * 1.8);
  const letters = s.chars.filter((c) => !digits.includes(c)).sort((a, b) => a.x0 - b.x0);
  if (digits.length < 1 || digits.length > 3 || !letters.length || !QUESTION_WORD.test(nfc(letters))) return [s];
  return [new Span(letters, s.fonts), new Span(digits, s.fonts)];
}
// "QUESTÃO" read with the line of text it stands beside, across a wide gap or set smaller.
function wordFirst(s, body) {
  const cs = s.chars;
  for (const n of [7, 8]) {
    if (cs.length <= n || !QUESTION_WORD.test(nfc(cs.slice(0, n)))) continue;
    const gap = cs[n].x0 - cs[n - 1].x1;
    if (gap > body * 0.8 || (gap > body * 0.4 && cs[0].y1 - cs[0].y0 < (cs[n].y1 - cs[n].y0) * 0.9)) {
      return [new Span(cs.slice(0, n), s.fonts), new Span(cs.slice(n), s.fonts)];
    }
  }
  return [s];
}
function bigDigits(s, body) {
  let k = 0;
  while (k < s.chars.length && /^[0-9]$/.test(s.chars[k].c) && s.chars[k].y1 - s.chars[k].y0 >= body * 1.8) k++;
  return k <= 3 ? k : 0;
}
// UERJ prints "QUESTÃO" over a large number in a column of its own, left of the question:
// one heading, set on the first line of the question (see layout._margin_question_labels).
function marginQuestionLabels(spans, body, width) {
  if (!spans.some((s) => /quest[ãa]o/i.test(s.text))) return [[], spans];
  spans = spans.flatMap((s) => interleavedLabel(s, body)).flatMap((s) => wordFirst(s, body));
  const words = spans.filter((s) => QUESTION_WORD.test(s.text.trim()));
  const taken = new Set();
  const labels = [];
  for (const word of words) {
    let number = spans.find((s) => !taken.has(s) && s !== word && bigDigits(s, body) &&
      Math.min(s.chars[0].x1, word.x1) - Math.max(s.x0, word.x0) > 0 &&
      word.y0 - 2 <= s.y0 && s.y0 <= word.y1 + s.size);
    if (!number) continue;
    const k = bigDigits(number, body);
    if (k < number.chars.length) {
      const rest = new Span(number.chars.slice(k), number.fonts);
      const head = new Span(number.chars.slice(0, k), number.fonts);
      spans[spans.indexOf(number)] = head;
      spans.push(rest);
      number = head;
    }
    taken.add(word); taken.add(number);
    const x0 = Math.min(word.x0, number.x0), x1 = Math.max(word.x1, number.x1);
    if (x0 >= width || x1 <= 0) continue;
    const beside = spans.filter((s) => s !== word && s !== number && s.x0 >= x1 && s.y0 < word.y1 && s.y1 > word.y0);
    const label = newBlock("heading", [x0, word.y0, x1, word.y1], { text: `QUESTÃO ${number.text.trim()}`, level: 2 });
    const right = beside.length ? Math.max(...beside.map((t) => t.x1)) : x1;
    labels.push(atom("heading", x0, word.y0, right, word.y1, { block: label }));
  }
  return [labels, spans.filter((s) => !taken.has(s))];
}

// "Questão 07" in bold on a line of its own, over the question (ENEM 2019): a heading,
// spanning the line below for the reading order (see layout._lone_question_labels).
function loneQuestionLabels(spans, body) {
  const labels = [], taken = new Set();
  for (const s of spans) {
    if (!/^quest\s?[ãa]o\s*\d{1,3}$/i.test(s.text.trim()) || !(s.bold || s.size > body * 1.1)) continue;
    if (spans.some((t) => t !== s && t.y0 < s.y1 && t.y1 > s.y0 && boxGap(t, [s.x0, s.y0, s.x1, s.y1]) < body * 2)) continue;
    const below = spans.filter((t) => t.y0 - s.y1 >= 0 && t.y0 - s.y1 < body * 1.5 && t.x0 < s.x1 && t.x1 > s.x0);
    const right = Math.max(s.x1, ...below.map((t) => t.x1));
    const label = newBlock("heading", [s.x0, s.y0, s.x1, s.y1], { text: s.text.trim(), level: 2 });
    labels.push(atom("heading", s.x0, s.y0, right, s.y1, { block: label }));
    taken.add(s);
  }
  return [labels, spans.filter((s) => !taken.has(s))];
}

function isolateQuestionLabels(p) {
  const out = [];
  for (const b of p.blocks) {
    const m = (b.type === "heading" || b.type === "paragraph") ? /^((?:[A-Z]\s+){1,4})((?:QUEST[ÃA]O|Quest[ãa]o)\s+\d{1,3})$/.exec(b.text.trim()) : null;
    if (m) { out.push(newBlock("paragraph", b.bbox, { text: m[1].trim() })); b.text = m[2]; delete b.runs; }
    const stacked = b.type === "heading" && b.bbox ? /^\s*((?:QUEST[ÃA]O|Quest[ãa]o)\s+\d{1,3})\s*\n([\s\S]+)$/.exec(b.text) : null;
    if (stacked) {
      const [x0, y0, x1, y1] = b.bbox;
      const boxes = b.line_boxes || [];
      const cut = boxes.length > 1 ? boxes[0][3] : (y0 + y1) / 2;
      const label = newBlock("heading", [x0, y0, x1, cut], { text: stacked[1].trim(), level: b.level });
      for (const k of ["bold", "font_size", "pt", "font"]) if (b[k] !== undefined) label[k] = b[k];
      out.push(label);
      b.text = stacked[2].trim(); delete b.runs; b.bbox = [x0, cut, x1, y1].map((v) => Math.round(v * 100) / 100);
      b.line_boxes = boxes.length > 1 ? boxes.slice(1) : undefined;
      b.lines = Math.max(1, (b.lines || 1) - 1);
    }
    out.push(b);
  }
  p.blocks = out;
}
function splitRuns(runs, text, end, start) {
  if (runs.map((r) => r.text).join("") !== text) return null;
  const left = [], right = [];
  let at = 0;
  for (const r of runs) {
    const a = at, b = at + r.text.length;
    at = b;
    for (const [lo, hi, out] of [[0, end, left], [start, text.length, right]]) {
      const x = Math.max(a, lo), y = Math.min(b, hi);
      if (x >= y) continue;
      if ((x !== a || y !== b) && "latex" in r && r.text.slice(x - a, y - a).trim() !== r.text.trim()) return null;
      out.push({ ...r, text: r.text.slice(x - a, y - a) });
    }
  }
  if (!left.length || !right.length) return null;
  left[left.length - 1].text = left[left.length - 1].text.trimEnd();
  right[0].text = right[0].text.trimStart();
  return [left.filter((r) => r.text), right.filter((r) => r.text)];
}
function letterFigures(p) {
  const figs = p.blocks.filter((b) => b.type === "figure" && b.bbox);
  if (figs.length < 3) return;
  const pairs = new Map();
  const used = [];
  for (const b of p.blocks) {
    const tokens = (b.text || "").split(/\s+/).filter(Boolean);
    if (!["paragraph", "list_item"].includes(b.type) || !b.bbox || b.marker || !tokens.length) continue;
    if (!tokens.every((t) => /^[A-E]$/.test(t))) continue;
    const yc = (b.bbox[1] + b.bbox[3]) / 2;
    const near = figs.filter((f) => b.bbox[0] < f.bbox[0] && f.bbox[0] <= b.bbox[2] + 30 && f.bbox[1] <= yc && yc <= f.bbox[3])
      .sort((x, y) => x.bbox[0] - y.bbox[0]);
    if (near.length !== tokens.length || tokens.some((t) => pairs.has(t))) continue;
    tokens.forEach((t, k) => pairs.set(t, near[k]));
    used.push(b);
  }
  const figures = [...pairs.values()];
  const letters = [...pairs.keys()].sort();
  if (pairs.size < 3 || new Set(figures).size < figures.length || letters.join("") !== "ABCDE".slice(0, pairs.size)) return;
  if (used.every((b) => (b.text || "").split(/\s+/).filter(Boolean).length === 1)) return;
  const gone = new Set([...used, ...figures]);
  const at = p.blocks.findIndex((b) => gone.has(b));
  const seq = [];
  for (const letter of letters) {
    const f = pairs.get(letter);
    const yc = (f.bbox[1] + f.bbox[3]) / 2;
    seq.push(newBlock("paragraph", [f.bbox[0] - 12, yc - 5, f.bbox[0] - 2, yc + 5], { text: letter }), f);
  }
  const rest = p.blocks.filter((b) => !gone.has(b));
  p.blocks = [...rest.slice(0, at), ...seq, ...rest.slice(at)];
}

function splitOptionPairs(p) {
  const out = [];
  let k = 0;
  const blocks = p.blocks;
  while (k < blocks.length) {
    if (blocks[k].type !== "list_item") { out.push(blocks[k++]); continue; }
    const run = [];
    while (k < blocks.length && blocks[k].type === "list_item") run.push(blocks[k++]);
    const items = [];
    let split = false;
    for (const b of run) {
      const first = /^\(?([a-eA-E])[).]$/.exec((b.marker || "").trim());
      const m = first ? /^(.*?\S)\s+\(?([a-eA-E])\)\s+(\S[\s\S]*)$/d.exec(b.text) : null;
      const same = !!m && (m[2] === m[2].toLowerCase()) === (first[1] === first[1].toLowerCase()) &&
        (b.marker || "").trim().startsWith("(") === (b.text[m.indices[2][0] - 1] === "(");
      if (first && m && same && m[2].toLowerCase().charCodeAt(0) - first[1].toLowerCase().charCodeAt(0) >= 2) {
        const paren = (b.marker || "").startsWith("(");
        const second = newBlock("list_item", b.bbox, { text: m[3], marker: paren ? `(${m[2]})` : `${m[2]})` });
        const halves = b.runs ? splitRuns(b.runs, b.text, m[1].length, b.text.length - m[3].length) : null;
        b.text = m[1]; delete b.runs;
        if (halves) [b.runs, second.runs] = halves;
        items.push([first[1].toLowerCase(), b], [m[2].toLowerCase(), second]);
        split = true;
      } else items.push([first ? first[1].toLowerCase() : "", b]);
    }
    const letters = items.map(([x]) => x);
    if (split && letters.every(Boolean) && [...letters].sort().join("") === "abcde".slice(0, letters.length)) items.sort((a, b) => a[0].localeCompare(b[0]));
    out.push(...items.map(([, b]) => b));
  }
  p.blocks = out;
}
function absorbFormulaBits(page) {
  page.blocks = page.blocks.filter((b) => {
    const label = `${b.marker || ""}${b.text}`.trim();
    if (!["paragraph", "list_item"].includes(b.type) || !b.bbox || !EQ_NUMBER.test(label)) return true;
    const height = b.bbox[3] - b.bbox[1];
    const level = page.blocks.filter((f) => f.type === "formula" && f.bbox && f.bbox[2] <= b.bbox[0] + 2 &&
      Math.min(f.bbox[3], b.bbox[3]) - Math.max(f.bbox[1], b.bbox[1]) >= height * 0.5);
    if (!level.length) return true;
    const formula = level.reduce((a, f) => (f.bbox[2] > a.bbox[2] ? f : a));
    formula.number = formula.number ? `${formula.number} ${label}` : label;
    return false;
  });
  const bit = (b) => b.type === "paragraph" && b.bbox && b.text.trim().length <= 2 && !/^[\p{L}]{2}$/u.test(b.text.trim());
  const keep = [];
  for (const b of page.blocks) {
    if (!bit(b)) { keep.push(b); continue; }
    const size = Math.max(b.bbox[3] - b.bbox[1], 6);
    let best = null, bestGap = Infinity;
    for (const f of page.blocks) {
      if (f.type !== "formula" || !f.bbox) continue;
      const dx = Math.max(f.bbox[0] - b.bbox[2], b.bbox[0] - f.bbox[2], 0);
      const dy = Math.max(f.bbox[1] - b.bbox[3], b.bbox[1] - f.bbox[3], 0);
      if (dx <= size * 1.5 && dy <= size * 1.2 && dx + dy < bestGap) [best, bestGap] = [f, dx + dy];
    }
    if (!best) { keep.push(b); continue; }
    const t = b.text.trim();
    const before = b.bbox[2] <= best.bbox[0] + 2;
    best.text = before ? `${t} ${best.text}` : `${best.text} ${t}`;
    if (best.latex) best.latex = before ? `${latexEscape(t)} ${best.latex}` : `${best.latex} ${latexEscape(t)}`;
    best.bbox = [Math.min(best.bbox[0], b.bbox[0]), Math.min(best.bbox[1], b.bbox[1]), Math.max(best.bbox[2], b.bbox[2]), Math.max(best.bbox[3], b.bbox[3])];
  }
  page.blocks = keep;
}

const FIGURE_CAPTION = /^(fig|gr[aá]fico|chart|imagem|image|esquema|diagram)/i;
function composeFigures(page, body) {
  const live = (b) => b.bbox && !FURNITURE.has(b.type);
  const cols = columns(page.blocks.filter((b) => live(b) && b.type !== "figure").map((b) => b.bbox));
  const isCaption = (b) => ["paragraph", "heading", "caption"].includes(b.type) && captionText(b.text.trim());
  const label = (b, first = false) => {
    if (b.type === "figure") return true;
    if (isCaption(b)) return false;
    const t = b.text || "";
    if (b.type === "table") return t.length <= 400 || first;
    if (b.type === "heading" && /\p{L}{3}/u.test(t) && (NUMBERED_HEADING.test(t) || /^[IVX]+\.\s/.test(t))) return false;
    return ((b.lines || 1) <= 2 && t.length <= 60) || ((b.font_size || body) < body * 0.88 && t.length <= 250);
  };
  const sources = page.blocks.filter((b) => live(b) && SOURCE_START.test((b.text || "").trim()));
  const source = (b) => {
    const t = (b.text || "").trim();
    if (sources.includes(b)) return true;
    return t.endsWith(")") && !t.includes("(") && sources.some((u) => Math.abs(b.bbox[1] - u.bbox[3]) < (b.font_size || body) * 1.2);
  };
  for (const fig of page.blocks.filter((b) => b.type === "figure" && b.bbox)) {
    const within = page.blocks.filter((b) => b !== fig && live(b) && b.type !== "figure" && label(b) && !source(b) && inside(b.bbox, fig.bbox, 2));
    if (!within.length) continue;
    fig.text = [fig.text, ...within.map((b) => (b.text || "").trim())].filter(Boolean).join(NEWLINE);
    const gone = new Set(within);
    page.blocks = page.blocks.filter((b) => !gone.has(b));
  }
  for (const cap of page.blocks.filter((b) => live(b) && isCaption(b) && FIGURE_CAPTION.test(b.text.trim()))) {
    const [left, right] = cols.length ? areaOf(cap.bbox, cols) : [-Infinity, Infinity];
    const above = page.blocks
      .filter((b) => b !== cap && live(b) && b.bbox[3] <= cap.bbox[1] + 3 && b.bbox[0] >= left - 3 && b.bbox[2] <= right + 3)
      .sort((a, b) => b.bbox[3] - a.bbox[3]);
    let parts = [];
    let top = cap.bbox[1];
    for (const b of above) {
      if (b.bbox[3] < top - 28) break;
      if (label(b, !parts.length)) { parts.push(b); top = Math.min(top, b.bbox[1]); }
      else if (b.bbox[3] <= top + 2) break;
    }
    let pictures = parts.filter((b) => b.type === "figure");
    if (!pictures.length) pictures = parts.filter((b) => b.type === "table");
    if (!pictures.length && parts.length >= 6) pictures = parts;
    if (!pictures.length) continue;
    const pictureTop = Math.min(...pictures.map((b) => b.bbox[1]));
    parts = parts.filter((b) => {
      if (pictures.includes(b) || b.bbox[3] > pictureTop + 2) return true;
      if (b.bbox[3] < pictureTop - 14) return false;
      const mid = (b.bbox[0] + b.bbox[2]) / 2;
      const centred = pictures.some((p) => Math.abs((p.bbox[0] + p.bbox[2]) / 2 - mid) <= (p.bbox[2] - p.bbox[0]) * 0.2);
      return centred || (b.font_size || body) < body * 0.88;
    });
    if (parts.length < 2 && parts[0]?.type === "figure") continue;
    parts.sort((a, b) => a.bbox[1] - b.bbox[1] || a.bbox[0] - b.bbox[0]);
    const bbox = [Math.min(...parts.map((b) => b.bbox[0])), Math.min(...parts.map((b) => b.bbox[1])), Math.max(...parts.map((b) => b.bbox[2])), Math.max(...parts.map((b) => b.bbox[3]))];
    const text = parts.map((b) => (b.text || "").trim()).filter(Boolean).join("\n");
    const figure = newBlock("figure", bbox, { text });
    const at = Math.min(...parts.map((b) => page.blocks.indexOf(b)));
    const gone = new Set(parts);
    page.blocks = [...page.blocks.slice(0, at).filter((b) => !gone.has(b)), figure, ...page.blocks.slice(at).filter((b) => !gone.has(b))];
  }
}

export function captionText(t) {
  const m = CAPTION.exec(t);
  if (!m) return false;
  if (/[.:\-–—|]$/.test(m[0].trimEnd())) return true;
  const rest = t.slice(m[0].length).trimStart();
  return !rest || !/^\p{Ll}/u.test(rest);
}

function linkCaptions(page) {
  const targets = page.blocks.filter((b) => (b.type === "figure" || b.type === "table") && b.bbox);
  for (const b of page.blocks) {
    if (!["paragraph", "heading"].includes(b.type) || !b.bbox || !captionText(b.text.trim()) || b.text.length > 900) continue;
    let best = null, dist = Infinity;
    for (const t of targets) {
      if (Math.min(b.bbox[2], t.bbox[2]) - Math.max(b.bbox[0], t.bbox[0]) <= 0) continue;
      const d = Math.min(Math.abs(b.bbox[1] - t.bbox[3]), Math.abs(t.bbox[1] - b.bbox[3]));
      if (d < dist) [best, dist] = [t, d];
    }
    if (best && dist <= 60) {
      b.type = "caption"; delete b.level;
      if (!best.caption) best.caption = b.text;
    } else if (b.lines <= 3 && STRICT_CAPTION.test(b.text.trim())) {
      b.type = "caption"; delete b.level;
    }
  }
}

const MICROTEXT_PT = 3.0;
function readable(chars, width, height) {
  return chars.filter((c) => {
    const cx = (c.x0 + c.x1) / 2, cy = (c.y0 + c.y1) / 2;
    return cy >= 0 && cy <= height && cx >= 0 && !(c.pt > 0 && c.pt < MICROTEXT_PT);
  });
}
async function readUnmapped(page, chars) {
  if (!chars.some((c) => c.unmapped)) return chars;
  const shapes = new Map();
  if (typeof document !== "undefined") {
    for (const c of chars) {
      if (!c.unmapped || shapes.has(c.unmapped)) continue;
      shapes.set(c.unmapped, null);
      try { shapes.set(c.unmapped, await renderShape(page, c)); } catch {  }
    }
  }
  const out = [], pieces = [];
  for (const c of chars) {
    if (!c.unmapped) { out.push(c); continue; }
    const shape = shapes.get(c.unmapped);
    const { unmapped, ...ch } = c;
    if (!shape) continue;
    if (shape === "|" || shape.endsWith("~")) pieces.push({ ...ch, c: shape });
    else out.push({ ...ch, c: shape });
  }
  return pieces.length ? joinBracketPieces(out, pieces) : out;
}
async function renderShape(page, c, scale = 12) {
  const pad = 0.15;
  const w = Math.ceil((c.x1 - c.x0 + 2 * pad) * scale), h = Math.ceil((c.y1 - c.y0 + 2 * pad) * scale);
  if (w < 1 || h < 1 || w * h > 4e6) return null;
  const viewport = page.getViewport({ scale, offsetX: -(c.x0 - pad) * scale, offsetY: -(c.y0 - pad) * scale });
  const canvas = document.createElement("canvas");
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext("2d");
  await page.render({ canvasContext: ctx, viewport, background: "white" }).promise;
  const px = ctx.getImageData(0, 0, w, h).data;
  const dark = [];
  for (let y = 0; y < h; y++) {
    const row = [];
    for (let x = 0; x < w; x++) { const k = (y * w + x) * 4; row.push(0.299 * px[k] + 0.587 * px[k + 1] + 0.114 * px[k + 2] < 128); }
    dark.push(row);
  }
  for (const row of dark) if (row.every(Boolean)) row.fill(false);
  return classifyShape(dark);
}
export function classifyShape(dark) {
  const ys = dark.map((r, y) => (r.some(Boolean) ? y : -1)).filter((y) => y >= 0);
  if (!ys.length) return null;
  const width = dark[0].length;
  const xs = [];
  for (let x = 0; x < width; x++) if (dark.some((r) => r[x])) xs.push(x);
  const y0 = ys[0], y1 = ys[ys.length - 1], x0 = xs[0], x1 = xs[xs.length - 1];
  const w = x1 - x0 + 1, h = y1 - y0 + 1;
  const row = (y) => { const out = []; for (let x = x0; x <= x1; x++) if (dark[y][x]) out.push(x); return out; };
  const meanX = (y) => { const r = row(y); return r.length ? r.reduce((a, b) => a + b, 0) / r.length : null; };
  if (w < 0.2 * h) return "|";
  if (h > 1.8 * w) {
    const top = meanX(y0 + Math.floor(h / 10)), mid = meanX(Math.floor((y0 + y1) / 2)), bot = meanX(y1 - Math.floor(h / 10));
    if (top === null || mid === null || bot === null) return null;
    const ends = (top + bot) / 2;
    if (Math.abs(mid - ends) < 0.12 * w) return w < 0.35 * h ? "|" : null;
    const left = mid < ends;
    let lower = left ? top < bot : top > bot;
    if (Math.abs(top - bot) < 0.25 * w) lower = false;
    return (left ? "(" : ")") + (lower ? "~" : "");
  }
  const runs = (v) => v.filter((d, i) => d && (i === 0 || !v[i - 1])).length;
  const cx = Math.floor((x0 + x1) / 2), cy = Math.floor((y0 + y1) / 2);
  if (w > 1.8 * h) {
    const col = []; for (let y = y0; y <= y1; y++) col.push(dark[y][cx]);
    return { 1: "−", 2: "=", 3: "≡" }[runs(col)] ?? null;
  }
  let colN = 0; for (let y = y0; y <= y1; y++) if (dark[y][cx]) colN++;
  const fullRow = row(cy).length >= 0.8 * w, fullCol = colN >= 0.8 * h;
  if (fullRow && fullCol) return "+";
  if (w < 4 || h < 4) return "·";
  const diag = (flip) => {
    let hits = 0;
    for (let k = 0; k < 10; k++) {
      const t = (k + 0.5) / 10, x = x0 + Math.floor(t * (w - 1)), y = y0 + Math.floor((flip ? 1 - t : t) * (h - 1));
      let any = false;
      for (let yy = Math.max(y0, y - 1); yy <= Math.min(y1, y + 1) && !any; yy++) for (let xx = Math.max(x0, x - 1); xx <= Math.min(x1, x + 1); xx++) if (dark[yy][xx]) { any = true; break; }
      if (any) hits++;
    }
    return hits / 10;
  };
  if (diag(false) >= 0.9 && diag(true) >= 0.9 && !fullRow && !fullCol) return "×";
  let ink = 0; for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) if (dark[y][x]) ink++;
  if (ink / (w * h) > 0.6 && Math.abs(w - h) <= 0.3 * Math.max(w, h)) return "·";
  return null;
}
function joinBracketPieces(chars, pieces) {
  const out = [...chars];
  for (const p of [...pieces].sort((a, b) => a.y0 - b.y0)) {
    const want = p.c === "|" ? null : p.c[0];
    for (let k = out.length - 1; k >= 0; k--) {
      const c = out[k];
      if (!"()".includes(c.c) || c.c.length !== 1 || (want && c.c !== want)) continue;
      if (p.x0 >= c.x0 - 0.6 && p.x1 <= c.x1 + 0.6 && p.y0 <= c.y1 + 1.0 && p.y1 > c.y1) {
        out[k] = { ...c, x0: Math.min(c.x0, p.x0), x1: Math.max(c.x1, p.x1), y1: p.y1 };
        break;
      }
    }
  }
  return out;
}
async function drawPage(pdfPage, scale) {
  const viewport = pdfPage.getViewport({ scale, rotation: 0 });
  const canvas = document.createElement("canvas");
  canvas.width = Math.ceil(viewport.width);
  canvas.height = Math.ceil(viewport.height);
  await pdfPage.render({ canvasContext: canvas.getContext("2d"), viewport, background: "white" }).promise;
  const lists = [...(pdfPage._intentStates?.values?.() || [])].map((state) => state.operatorList);
  const ops = lists.find((l) => l?.lastChunk && l.fnArray?.length && l.argsArray?.length === l.fnArray.length) || null;
  return { canvas, ops };
}
const cropTargets = (page) => page.blocks.filter((b) => (b.type === "figure" || b.type === "table" || b.type === "formula") && b.bbox);
function cropOf(canvas, b, scale) {
  const pad = 3;
  const x0 = Math.max(0, (b.bbox[0] - pad) * scale), y0 = Math.max(0, (b.bbox[1] - pad) * scale);
  const x1 = Math.min(canvas.width, (b.bbox[2] + pad) * scale), y1 = Math.min(canvas.height, (b.bbox[3] + pad) * scale);
  const w = Math.round(x1 - x0), h = Math.round(y1 - y0);
  if (w < 4 || h < 4) return null;
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  c.getContext("2d").drawImage(canvas, x0, y0, w, h, 0, 0, w, h);
  return { width: w, height: h, data: c.toDataURL("image/png").split(",")[1] };
}
async function cropImages(pdfPage, page, opts, ready = null) {
  const targets = cropTargets(page);
  if (!targets.length) return;
  const scale = opts.imageScale || 2;
  const reuse = !!ready && targets.every((b) => ready.has(b.bbox.join()));
  const canvas = reuse ? null : (await drawPage(pdfPage, scale)).canvas;
  const counters = {};
  for (const b of targets) {
    const crop = reuse ? ready.get(b.bbox.join()) : cropOf(canvas, b, scale);
    if (!crop) continue;
    counters[b.type] = (counters[b.type] || 0) + 1;
    b.image = { name: `p${page.number}-${b.type}-${counters[b.type]}.png`, mime: "image/png", width: crop.width, height: crop.height, data: crop.data };
  }
  if (canvas) canvas.width = canvas.height = 0;
}

export function parsePageSpec(spec, count) {
  if (!spec || !spec.trim()) return [...Array(count).keys()];
  const sel = new Set();
  for (const part of spec.replace(/\s/g, "").split(",")) {
    if (!part) continue;
    let a, b;
    if (part.includes("-")) {
      const [s, e] = part.split("-");
      a = s ? parseInt(s, 10) : 1;
      b = e ? parseInt(e, 10) : count;
    } else a = b = parseInt(part, 10);
    if (!Number.isFinite(a) || !Number.isFinite(b) || a < 1 || b < a) throw new Error(`Intervalo de páginas inválido: '${part}'`);
    if (a > count) throw new Error(`Página ${a} não existe (o documento tem ${count} páginas)`);
    for (let i = a; i <= Math.min(b, count); i++) sel.add(i - 1);
  }
  if (!sel.size) throw new Error("Nenhuma página selecionada");
  return [...sel].sort((x, y) => x - y);
}

async function readMetadata(pdf) {
  try {
    const { info } = await pdf.getMetadata();
    const map = { Title: "title", Author: "author", Subject: "subject", Keywords: "keywords", Producer: "producer", Creator: "creator_tool", CreationDate: "created", ModDate: "modified", PDFFormatVersion: "pdf_version" };
    const out = {};
    for (const [k, v] of Object.entries(map)) if (info?.[k]) out[v] = String(info[k]);
    return out;
  } catch { return {}; }
}

const MAX_WORKERS = 4;
const PAGES_PER_WORKER = 4;

export async function extractDocument(data, opts = {}) {
  const started = performance.now();
  const o = { tables: true, formulas: true, images: false, imageScale: 2, ...opts };
  const open = (bytes) => pdfjsLib.getDocument({ data: new Uint8Array(bytes), password: o.password || undefined, isEvalSupported: false, fontExtraProperties: true });
  const spare = typeof Worker !== "undefined" && data.byteLength ? data.slice(0) : null;
  const task = open(data);
  let pdf;
  try {
    pdf = await task.promise;
  } catch (e) {
    if (e?.name === "PasswordException") throw Object.assign(new Error("PDF protegido por senha ou senha incorreta."), { code: "encrypted_pdf" });
    throw Object.assign(new Error("Arquivo não é um PDF válido ou está corrompido."), { code: "invalid_pdf" });
  }
  const indices = parsePageSpec(o.pages, pdf.numPages);
  const metadata = await readMetadata(pdf);
  o.tex = isTexProducer(metadata.producer);
  const cores = (typeof navigator !== "undefined" && navigator.hardwareConcurrency) || 2;
  const copies = spare ? Math.max(0, Math.min(MAX_WORKERS, cores - 1, Math.floor(indices.length / PAGES_PER_WORKER)) - 1) : 0;
  const extra = Array.from({ length: copies }, (_, k) => open(k + 1 < copies ? spare.slice(0) : spare));
  const results = new Array(indices.length);
  let next = 0, done = 0;
  const readPages = async (document) => {
    while (next < indices.length) {
      const k = next++;
      results[k] = await analyzePage(document, indices[k] + 1, o);
      o.onProgress?.(++done, indices.length);
    }
  };
  await Promise.all([readPages(pdf), ...extra.map((t) => t.promise.then(readPages, () => {}))]);
  const layoutMs = performance.now() - started;
  const total = new Map();
  for (const r of results) for (const [k, n] of r.sizes) total.set(k, (total.get(k) || 0) + n);
  let body = 10, bestN = 0;
  for (const [k, n] of total) if (n > bestN) [body, bestN] = [k, n];

  const pages = results.map((r) => r.page);
  markFurniture(pages);
  markBackCover(pages);
  normalizeSizes(pages, body);
  questionNumbers(pages);
  classifyHeadings(pages, body);
  joinOptionTails(pages);
  for (const p of pages) {
    isolateQuestionLabels(p);
    splitOptionPairs(p);
    letterFigures(p);
    absorbFormulaBits(p);
    composeFigures(p, body);
    linkCaptions(p);
    layoutFormat(p);
    p.blocks.forEach((b, n) => {
      b.order = n; b.id = `p${p.number}-b${n}`;
      if (b.font_size) {
        b.style = { size: Math.round(b.font_size * 10) / 10, bold: !!b.bold };
        if (b.pt) b.style.pt = b.pt;
        if (b.font) b.style.font = b.font;
        if (b.tracking) b.style.tracking = b.tracking;
      }
      delete b.font_size; delete b.bold; delete b.lines; delete b.line_boxes; delete b.pt; delete b.font; delete b.tracking;
      if (b.number === null) delete b.number;
    });
  }
  if (o.images) for (const r of results) await cropImages(r.pdfPage, r.page, o, r.crops);
  for (const t of extra) t.destroy().catch(() => {});

  const lowText = results.filter((r) => r.chars < SCANNED_CHARS_PER_PAGE).length;
  const elapsed = performance.now() - started;
  const doc = {
    schema: SCHEMA,
    engine: "pdf.js",
    source_type: "application/pdf",
    page_count: pdf.numPages,
    pages_extracted: pages.length,
    likely_scanned: results.length > 0 && lowText >= Math.max(1, Math.ceil(results.length * 0.5)),
    metadata,
    elapsed_ms: Math.round(elapsed * 10) / 10,
    timings: { layout_ms: Math.round(layoutMs * 10) / 10, total_ms: Math.round(elapsed * 10) / 10 },
    warnings: [],
    pages,
  };
  return { doc, pdf };
}

export async function openPdf(data, password) {
  return pdfjsLib.getDocument({ data: new Uint8Array(data), password: password || undefined, isEvalSupported: false, fontExtraProperties: true }).promise;
}

export async function pageGlyphs(pdf, number) {
  const tex = isTexProducer((await readMetadata(pdf)).producer);
  const page = await pdf.getPage(number);
  const viewport = page.getViewport({ scale: 1, rotation: 0 });
  const width = viewport.width, height = viewport.height;
  const ops = await page.getOperatorList();
  const g = await readGraphics(page, viewport, width, height, ops);
  let { chars, rotated, fonts } = readGlyphs(page, viewport, ops, tex);
  if (!chars.length && !rotated.length) ({ chars, rotated, fonts } = await readChars(page, viewport, await page.getTextContent()));
  chars = await readUnmapped(page, readable(chars, width, height));
  chars = vectorArrows(chars);
  accentedCapitals(chars);
  chars = typesetMath(visibleOnly(chars, g), g);
  rotated = visibleOnly(readable(rotated, width, height), g);
  return { chars, rotated, fonts, width, height, graphics: g };
}

export function readRegion(glyphs, bbox, type) {
  const [x0, y0, x1, y1] = bbox;
  const inBox = (c) => {
    const cx = (c.x0 + c.x1) / 2, cy = (c.y0 + c.y1) / 2;
    return cx >= x0 - 0.5 && cx <= x1 + 0.5 && cy >= y0 - 0.5 && cy <= y1 + 0.5;
  };
  const chars = glyphs.chars.filter(inBox);
  const spans = chars.length ? buildSpans(chars, glyphs.fonts) : [];
  if (type === "figure") {
    const rotated = groupRotated(glyphs.rotated.filter(inBox)).map((grp) => new Span(grp, glyphs.fonts, true));
    return { text: [...spans, ...rotated].map((s) => s.text.trim()).filter(Boolean).join(NEWLINE) };
  }
  if (!spans.length) return type === "table" ? { text: "", rows: [] } : { text: "" };
  const lines = bandsOf(spans.map((s) => atom("span", s.x0, s.y0, s.x1, s.y1, { span: s })))
    .map((band) => new Line(band.map((a) => a.span).sort((a, b) => a.x0 - b.x0)));
  if (type === "table") {
    let rows = null;
    if (glyphs.graphics) {
      const near = (v, a, b) => v >= a - 2 && v <= b + 2;
      const g = {
        ...glyphs.graphics,
        hrules: glyphs.graphics.hrules.filter(([y, a, b]) => near(y, y0, y1) && Math.min(b, x1) - Math.max(a, x0) > 0),
        vrules: glyphs.graphics.vrules.filter(([x, a, b]) => near(x, x0, x1) && Math.min(b, y1) - Math.max(a, y0) > 0),
      };
      const [found] = detectRuledTables(spans, g);
      const best = found.sort((a, b) => area(b.bbox) - area(a.bbox))[0];
      if (best) rows = best.rows;
    }
    if (!rows) {
      const bands = bandsOf(spans.map((s) => atom("span", s.x0, s.y0, s.x1, s.y1, { span: s })));
      const left = Math.min(...spans.map((s) => s.x0)), right = Math.max(...spans.map((s) => s.x1));
      const edges = [Math.min(...bands[0].map((a) => a.y0))];
      for (let k = 1; k < bands.length; k++)
        if (bands[k].length >= 2) edges.push((Math.max(...bands[k - 1].map((a) => a.y1)) + Math.min(...bands[k].map((a) => a.y0))) / 2);
      edges.push(Math.max(...bands[bands.length - 1].map((a) => a.y1)));
      rows = gridRows(spans.flatMap(wordsOf), projectionColumns(spans, left, right), edges);
    }
    if (!rows.length) rows = lines.map((l) => [l.text]);
    return { text: rows.map((r) => r.map((c) => c.replace(/\n/g, " ")).join(" | ")).join("\n"), rows };
  }
  if (type === "formula") {
    let segs = [], number = null;
    for (const ln of lines) {
      const parts = [...ln.spans];
      if (parts.length > 1 && EQ_NUMBER.test(parts[parts.length - 1].text.trim())) number = parts.pop().text.trim();
      if (!parts.length) continue;
      if (segs.length) segs.push(["n", " "]);
      segs = segs.concat(new Line(parts).segments);
    }
    return { text: segmentsText(segs).trim(), latex: segmentsLatex(segs), number };
  }
  if (type === "code") {
    const left = Math.min(...lines.map((l) => l.x0));
    const size = median(lines.map((l) => l.size));
    return { text: lines.map((l) => " ".repeat(Math.max(0, Math.round((l.x0 - left) / Math.max(size * 0.6, 1)))) + l.text).join("\n") };
  }
  const column = pageLines(glyphs).filter((l) => {
    const cx = (l.x0 + l.x1) / 2, cy = (l.y0 + l.y1) / 2;
    const within = cx >= x0 && cx <= x1 && cy >= y0 && cy <= y1;
    return !within && Math.min(l.x1, x1) - Math.max(l.x0, x0) > 0;
  });
  const all = [...column, ...lines].sort((a, b) => a.y0 - b.y0);
  const edges = all.length > 1 ? rightEdges(all) : new Map();
  const out = { text: joinLines(lines, edges) };
  let runs = runsOf(lines, edges);
  if (type === "list_item") {
    out.marker = listStart(out.text);
    if (out.marker) {
      out.text = out.text.trimStart().slice(out.marker.length).trim();
      runs = stripPrefix(runs, out.marker);
    }
  }
  if (runs.length > 1 || (runs.length && (runs[0].bold || runs[0].italic || runs[0].script || runs[0].latex))) out.runs = runs;
  return out;
}

function pageLines(glyphs) {
  if (!glyphs.lines) {
    const spans = glyphs.chars.length ? buildSpans(glyphs.chars, glyphs.fonts) : [];
    glyphs.lines = bandsOf(spans.map((s) => atom("span", s.x0, s.y0, s.x1, s.y1, { span: s }))).flatMap((band) => {
      const row = band.map((a) => a.span).sort((a, b) => a.x0 - b.x0);
      const groups = [[row[0]]];
      for (const sp of row.slice(1)) {
        const last = groups[groups.length - 1];
        if (sp.x0 - last[last.length - 1].x1 > Math.max(sp.size, 4) * 2) groups.push([sp]);
        else last.push(sp);
      }
      return groups.map((g) => new Line(g));
    });
  }
  return glyphs.lines;
}

export async function cropRegion(pdf, number, bbox, scale = 2) {
  if (typeof document === "undefined") return null;
  const page = await pdf.getPage(number);
  const { canvas } = await drawPage(page, scale);
  const crop = cropOf(canvas, { bbox }, scale);
  canvas.width = canvas.height = 0;
  return crop;
}
