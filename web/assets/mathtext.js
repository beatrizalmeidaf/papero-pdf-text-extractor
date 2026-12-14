
import { LATEX, SUB_FROM, SUB_TO, SUP_FROM, SUP_TO, latexEscape, latexRepair, sqrtArgs } from "./symbols.js";

const reverse = (from, to) => new Map([...to].map((c, i) => [c, from[i]]));
const SUP = reverse(SUP_FROM, SUP_TO);
const SUB = reverse(SUB_FROM, SUB_TO);
const STRONG_OPS = new Set("=+−<>≤≥≠≈±×÷·⋅→⇒⇔∈∉⊂⊆∪∩∝≡∼");
const FUNCS = new Set(["sen", "sin", "cos", "tg", "tan", "cotg", "cot", "cossec", "csc", "arcsen", "arcsin", "arccos", "arctg", "arctan", "log", "ln", "lim", "mdc", "mmc"]);
const LATEX_FUNCS = new Set(["sin", "cos", "tan", "cot", "csc", "arcsin", "arccos", "arctan", "log", "ln", "lim"]);
const STOP = new Set("aeoAEOI");
const ASCII_ALNUM = new Set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789");
const SCRIPTS = new Set([...SUP.keys(), ...SUB.keys()]);
const SYMBOLS = new Set([...Object.keys(LATEX), ...STRONG_OPS, "^"]);
const EXPR_CHARS = new Set([...ASCII_ALNUM, ...SYMBOLS, ...SCRIPTS, ..."-()[]|,.'%_/"]);

const NUM = /^[+\-−]?[0-9]+(?:[.,][0-9]+)*%?$/;
const COEF = /^[+\-−]?[0-9]+(?:[.,][0-9]+)*[A-Za-z]$/;
const IDENT = /^[A-Za-z][A-Za-z0-9]{1,2}$/;
const CALL = /^[A-Za-z]\([^()]*\)$/;
const GROUP = /^\([A-Za-z0-9]+\)$/;
const UNITS = new Set(["mol", "cm", "mm", "km", "dm", "nm", "kg", "mg", "ml", "cal", "atm", "rad", "min", "seg"]);
const nameOf = (w) => {
  const low = w.toLowerCase();
  if (LATEX_FUNCS.has(low)) return `\\${low} `;
  return FUNCS.has(low) || UNITS.has(w) || w !== low ? `{${w}}` : w;
};
const WORD = /(?<![\\A-Za-z])(?<![\^_]\()[A-Za-z]{2,}/g;
const SUP_RUN = new RegExp(`[${[...SUP.keys()].join("")}]+`, "gu");
const SUB_RUN = new RegExp(`[${[...SUB.keys()].join("")}]+`, "gu");

const count = (piece, chars) => [...piece].filter((c) => chars.includes(c)).length;
const balance = (piece) => count(piece, "([") - count(piece, ")]");

function innerOf(core) {
  while (core && "([".includes(core[0]) && balance(core) > 0) core = core.slice(1);
  while (core && ")]".includes(core[core.length - 1]) && balance(core) < 0) core = core.slice(0, -1);
  return core;
}

const foldMath = (text) =>
  [...text].map((c) => { const cp = c.codePointAt(0); return (cp >= 0x1d400 && cp <= 0x1d7ff) || c === "ℎ" ? c.normalize("NFKC") : c; }).join("");

function kindOf(inner) {
  if (inner.includes("\u20d7")) return "expr";
  const folded = foldMath(inner);
  const kind = plainKindOf(folded);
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
  if (inner === "/") return "wop";
  if (NUM.test(inner) || COEF.test(inner)) return "num";
  if (chars.length === 1) {
    if (SYMBOLS.has(inner)) return "expr";
    return ASCII_ALNUM.has(inner) ? "var" : "word";
  }
  if (FUNCS.has(inner.toLowerCase())) return "func";
  const call = /^([A-Za-z]{2,5})\([^()]+\)$/.exec(inner);
  if (call && FUNCS.has(call[1].toLowerCase())) return "expr";
  if (GROUP.test(inner)) return "num";
  if (chars.every((c) => EXPR_CHARS.has(c)) && chars.some((c) => ASCII_ALNUM.has(c) || LATEX[c])) {
    if (chars.some((c) => SYMBOLS.has(c)) || CALL.test(inner) || inner.includes("_(")) return "expr";
    const short = (inner.match(/[A-Za-z]+/g) || []).every((w) => w.length <= 3);
    if (short && chars.some((c) => SCRIPTS.has(c))) return "expr";
  }
  return IDENT.test(inner) ? "ident" : "word";
}

export function mathSpans(text) {
  const tokens = [];
  for (const m of text.matchAll(/[^ \n]+/g)) {
    const core = m[0].replace(/[,.;:!?]+$/, "");
    const inner = innerOf(core);
    tokens.push({ start: m.index, end: m.index + core.length, kind: kindOf(inner), inner });
  }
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
    if (run.length && !near[0]) close();
    if (mathy) run.push(i);
    else close();
    if (run.length && t.inner.startsWith("(") && t.inner.endsWith(")") && near[1] !== "op" && near[1] !== "wop") close();
  });
  close();
  return spans;
}

const unbracket = (group) => (group.startsWith("(") && group.endsWith(")") ? group.slice(1, -1) : group);

const MARKED_FRACTION = /\u2063?(\([^()]*\)|[^\s()\u2044\u2063\u2064]+)\u2044(\([^()]*\)|[^\s()\u2044\u2063\u2064]*[^\s()\u2044\u2063\u2064.,;:])\u2064?/g;
export function latexify(piece) {
  piece = piece.replace(/([\p{L}\p{N}_])\u20d7/gu, "\ue200$1\ue201");
  const out = sqrtArgs(latexEscape(foldMath(piece)).replace(WORD, nameOf));
  return latexRepair(out
    .replace(MARKED_FRACTION, (_, a, b) => `\\frac{${unbracket(a)}}{${unbracket(b)}}`)
    .replace(/\u2044/g, "/").replace(/[\u2063\u2064]/g, "")
    .replace(SUP_RUN, (run) => `^{${[...run].map((c) => SUP.get(c)).join("")}}`)
    .replace(SUB_RUN, (run) => `_{${[...run].map((c) => SUB.get(c)).join("")}}`)
    .replace(/([\^_])\(([^()]*)\)/g, "$1{$2}")
    .replace(/(\^\{[^{}]*\})\s*\^\{\\circ\}/g, "$1\\,{}^{\\circ}")
    .replace(/\ue200/g, "\\overrightarrow{").replace(/\ue201/g, "}")
    .replace(/ +/g, " ")
    .trim());
}

export function inlineLatex(text) {
  let out = "", at = 0;
  for (const [start, end] of mathSpans(text)) {
    out += looseMath(text.slice(at, start)) + "$" + latexify(text.slice(start, end)) + "$";
    at = end;
  }
  return out + looseMath(text.slice(at));
}
// A letter of the math alphabets left in the prose ("a frequência (𝑓)") is math all the same.
const LOOSE_MATH = /[\p{L}\p{N}_\u2070-\u2079\u2080-\u2089\u00b2\u00b3\u00b9]*[\u{1D400}-\u{1D7FF}\u210E][\p{L}\p{N}_\u2070-\u2079\u2080-\u2089\u00b2\u00b3\u00b9]*/gu;
export const looseMath = (text) => text.replace(LOOSE_MATH, (m) => "$" + latexify(m) + "$");

export function scriptText(core, up) {
  if (up || core.startsWith("–")) core = core.replace(/–/g, "−");
  if (up && /[oº]$/.test(core) && !/\p{L}/u.test(core.slice(-2, -1))) {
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
