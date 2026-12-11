// Math inside running text, as LaTeX: "Se tg x − cotg x = 1, então…" ->
// "Se ${tg} x - {cotg} x = 1$, então…".
// The browser side of src/papero_extract/mathtext.py (the reasoning is there): keep both in
// sync — tests/js/parity.mjs compares them.

import { LATEX, SUB_FROM, SUB_TO, SUP_FROM, SUP_TO, latexEscape, latexRepair, sqrtArgs } from "./symbols.js";

const reverse = (from, to) => new Map([...to].map((c, i) => [c, from[i]]));
const SUP = reverse(SUP_FROM, SUP_TO); // "²" -> "2"
const SUB = reverse(SUB_FROM, SUB_TO);
const STRONG_OPS = new Set("=+−<>≤≥≠≈±×÷·⋅→⇒⇔∈∉⊂⊆∪∩∝≡∼");
const FUNCS = new Set(["sen", "sin", "cos", "tg", "tan", "cotg", "cot", "cossec", "csc", "arcsen", "arcsin", "arccos", "arctg", "arctan", "log", "ln", "lim", "mdc", "mmc"]);
const LATEX_FUNCS = new Set(["sin", "cos", "tan", "cot", "csc", "arcsin", "arccos", "arctan", "log", "ln", "lim"]);
const STOP = new Set("aeoAEOI"); // one-letter words: a variable only next to an operator
const ASCII_ALNUM = new Set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789");
const SCRIPTS = new Set([...SUP.keys(), ...SUB.keys()]);
const SYMBOLS = new Set([...Object.keys(LATEX), ...STRONG_OPS, "^"]); // math whatever is around
const EXPR_CHARS = new Set([...ASCII_ALNUM, ...SYMBOLS, ...SCRIPTS, ..."-()[]|,.'%_/"]);

const NUM = /^[+\-−]?[0-9]+(?:[.,][0-9]+)*%?$/;
const COEF = /^[+\-−]?[0-9]+(?:[.,][0-9]+)*[A-Za-z]$/; // "2x"
const IDENT = /^[A-Za-z][A-Za-z0-9]{1,2}$/; // "Mn", "pH": math only beside an operator
const CALL = /^[A-Za-z]\([^()]*\)$/; // "f(x)"
const GROUP = /^\([A-Za-z0-9]+\)$/; // "(x)", "(2)": an argument when math is around it
// Lower-case names set upright; other lower-case letters together are a product: "ax", "mc".
const UNITS = new Set(["mol", "cm", "mm", "km", "dm", "nm", "kg", "mg", "ml", "cal", "atm", "rad", "min", "seg"]);
const nameOf = (w) => {
  const low = w.toLowerCase();
  if (LATEX_FUNCS.has(low)) return `\\${low} `;
  return FUNCS.has(low) || UNITS.has(w) || w !== low ? `{${w}}` : w; // "tg", "mol", "Mn", "mmHg"
};
// A name inside the math ("tg", "mol") — not the letters of an index: "a_(ij)".
const WORD = /(?<![\\A-Za-z])(?<![\^_]\()[A-Za-z]{2,}/g;
const SUP_RUN = new RegExp(`[${[...SUP.keys()].join("")}]+`, "gu");
const SUB_RUN = new RegExp(`[${[...SUB.keys()].join("")}]+`, "gu");

const count = (piece, chars) => [...piece].filter((c) => chars.includes(c)).length;
const balance = (piece) => count(piece, "([") - count(piece, ")]");

// A token without the brackets it does not close itself: "(x" -> "x", "f(x)" stays.
function innerOf(core) {
  while (core && "([".includes(core[0]) && balance(core) > 0) core = core.slice(1);
  while (core && ")]".includes(core[core.length - 1]) && balance(core) < 0) core = core.slice(0, -1);
  return core;
}

// Letters and digits of the math alphabets (𝑛, 𝜃, 𝐁, 𝟐) as plain ones.
const foldMath = (text) =>
  [...text].map((c) => { const cp = c.codePointAt(0); return cp >= 0x1d400 && cp <= 0x1d7ff ? c.normalize("NFKC") : c; }).join("");

function kindOf(inner) {
  const folded = foldMath(inner);
  const kind = plainKindOf(folded);
  // A letter of a math alphabet is math by the font it was set in: "𝑛₂", "𝐸", "𝑠𝑒𝑛".
  if ((kind === "word" || kind === "ident" || kind === "var") && folded !== inner) {
    return FUNCS.has(folded.toLowerCase()) ? "func" : "expr";
  }
  return kind;
}

function plainKindOf(inner) {
  const chars = [...inner];
  if (!chars.length) return "word";
  if (chars.every((c) => STRONG_OPS.has(c))) return "op";
  if (inner === "-") return "wop";
  if (inner === "/") return "wop"; // a division set apart, "(1 + cos x) / 2" — or "e / ou"
  if (NUM.test(inner) || COEF.test(inner)) return "num";
  if (chars.length === 1) {
    if (SYMBOLS.has(inner)) return "expr";
    return ASCII_ALNUM.has(inner) ? "var" : "word";
  }
  if (FUNCS.has(inner.toLowerCase())) return "func";
  const call = /^([A-Za-z]{2,5})\([^()]+\)$/.exec(inner);
  if (call && FUNCS.has(call[1].toLowerCase())) return "expr"; // "cos(x)", "log(2)"
  if (GROUP.test(inner)) return "num";
  // (A Greek letter is an operand too: "λ₁", "Δt".)
  if (chars.every((c) => EXPR_CHARS.has(c)) && chars.some((c) => ASCII_ALNUM.has(c) || LATEX[c])) {
    if (chars.some((c) => SYMBOLS.has(c)) || CALL.test(inner) || inner.includes("_(")) return "expr"; // (an index written out, "i_(bat)")
    // Only an exponent or an index says so: "cm³", "H₂O" — but not "method¹" (a note).
    const short = (inner.match(/[A-Za-z]+/g) || []).every((w) => w.length <= 3);
    if (short && chars.some((c) => SCRIPTS.has(c))) return "expr";
  }
  return IDENT.test(inner) ? "ident" : "word";
}

// [start, end] of each stretch of math in `text`, in order.
export function mathSpans(text) {
  const tokens = []; // { start, end: without the punctuation that follows, kind, inner }
  for (const m of text.matchAll(/[^ \n]+/g)) {
    const core = m[0].replace(/[,.;:!?]+$/, "");
    const inner = innerOf(core);
    tokens.push({ start: m.index, end: m.index + core.length, kind: kindOf(inner), inner });
  }
  // Kind of token `j` when only spaces separate it from token `i`.
  const beside = (i, j) => {
    if (j < 0 || j >= tokens.length) return "";
    const gap = text.slice(tokens[Math.min(i, j)].end, tokens[Math.max(i, j)].start);
    return gap && !gap.replace(/ /g, "") ? tokens[j].kind : "";
  };
  const spans = [];
  let run = [];
  const close = () => {
    while (run.length && tokens[run[0]].kind === "wop") run = run.slice(1);
    while (run.length && tokens[run[run.length - 1]].kind === "wop") run = run.slice(0, -1);
    const kinds = run.map((i) => tokens[i].kind);
    const strong = kinds.some((k) => k === "op" || k === "expr") || (kinds.includes("func") && kinds.length > 1);
    if (strong && kinds.some((k) => k !== "op")) {
      let start = tokens[run[0]].start, end = tokens[run[run.length - 1]].end;
      // A bracket opened or closed outside the stretch stays outside.
      while ("([".includes(text[start]) && balance(text.slice(start, end)) > 0) start++;
      while (")]".includes(text[end - 1]) && balance(text.slice(start, end)) < 0) end--;
      spans.push([start, end]);
    }
    run = [];
  };
  tokens.forEach((t, i) => {
    const near = [beside(i, i - 1), beside(i, i + 1)];
    let mathy = t.kind !== "word";
    if (t.kind === "var" && STOP.has(t.inner)) mathy = near.includes("op") || near.includes("wop");
    else if (t.kind === "ident") mathy = near.includes("op");
    if (run.length && !near[0]) close(); // punctuation or a line break before this token
    if (mathy) run.push(i);
    else close();
    // "(g·mol⁻¹) Mn = 55": what follows a bracketed group is another matter, unless an
    // operator joins them.
    if (run.length && t.inner.startsWith("(") && t.inner.endsWith(")") && near[1] !== "op" && near[1] !== "wop") close();
  });
  close();
  return spans;
}

const unbracket = (group) => (group.startsWith("(") && group.endsWith(")") ? group.slice(1, -1) : group);

// A stretch of math, as text, to LaTeX: "10⁶" -> "10^{6}", "tg x" -> "{tg} x".
// A stacked fraction still marked as such ("⁣1⁄25⁤"): numerator ⁄ denominator.
// (the stop after it is the sentence's: "2⁄3.")
const MARKED_FRACTION = /\u2063?(\([^()]*\)|[^\s()\u2044\u2063\u2064]+)\u2044(\([^()]*\)|[^\s()\u2044\u2063\u2064]*[^\s()\u2044\u2063\u2064.,;:])\u2064?/g;
export function latexify(piece) {
  // Roots first ("√(2 − √3)"), so a fraction sees no brackets.
  const out = sqrtArgs(latexEscape(foldMath(piece)).replace(WORD, nameOf));
  return latexRepair(out
    .replace(MARKED_FRACTION, (_, a, b) => `\\frac{${unbracket(a)}}{${unbracket(b)}}`)
    .replace(/\u2044/g, "/").replace(/[\u2063\u2064]/g, "")
    .replace(SUP_RUN, (run) => `^{${[...run].map((c) => SUP.get(c)).join("")}}`)
    .replace(SUB_RUN, (run) => `_{${[...run].map((c) => SUB.get(c)).join("")}}`)
    .replace(/([\^_])\(([^()]*)\)/g, "$1{$2}")
    .replace(/(\^\{[^{}]*\})\s*\^\{\\circ\}/g, "$1\\,{}^{\\circ}") // "10⁻⁷°C": the degree takes its own base
    .replace(/ +/g, " ")
    .trim());
}

// `text` with each stretch of math written as `$…$`.
export function inlineLatex(text) {
  let out = "", at = 0;
  for (const [start, end] of mathSpans(text)) {
    out += text.slice(at, start) + "$" + latexify(text.slice(start, end)) + "$";
    at = end;
  }
  return out + text.slice(at);
}

// A raised or lowered run as text: "2" -> "²" when every character has that form, else "^(…)".
// In an index, the state of matter is written plainly: "2(g)" -> "₂(g)".
export function scriptText(core, up) {
  if (up || core.startsWith("–")) core = core.replace(/–/g, "−"); // "10^(–7)": a minus
  if (up && /[oº]$/.test(core) && !/\p{L}/u.test(core.slice(-2, -1))) {
    // A raised "o" after a number is the degree sign: "10⁻⁷ °C", "30o".
    const head = core.slice(0, -1);
    return (head ? scriptText(head, true) : "") + "°";
  }
  const from = up ? SUP_FROM : SUB_FROM, to = [...(up ? SUP_TO : SUB_TO)];
  const convert = (t) => ([...t].every((c) => from.includes(c)) ? [...t].map((c) => to[from.indexOf(c)]).join("") : null);
  const state = up ? null : /\((s|l|ℓ|g|aq|v|c)\)$/.exec(core);
  if (state) {
    const head = core.slice(0, state.index);
    const lowered = head ? convert(head) : "";
    if (lowered !== null) return lowered + state[0];
  }
  const chars = [...core];
  if (chars.length && convert(core) !== null) return convert(core);
  return (up ? "^" : "_") + (chars.length === 1 ? core : `(${core})`);
}
