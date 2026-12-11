// Symbol tables shared by the layout engine and the inline-math writer — the browser side of
// src/papero_extract/symbols.py. Keep both in sync.

export const GREEK = {
  "α": "\\alpha", "β": "\\beta", "γ": "\\gamma", "δ": "\\delta", "ε": "\\epsilon", "ϵ": "\\epsilon",
  "ζ": "\\zeta", "η": "\\eta", "θ": "\\theta", "ϑ": "\\vartheta", "ι": "\\iota", "κ": "\\kappa",
  "λ": "\\lambda", "μ": "\\mu", "ν": "\\nu", "ξ": "\\xi", "π": "\\pi", "ϖ": "\\varpi", "ρ": "\\rho",
  "σ": "\\sigma", "ς": "\\varsigma", "τ": "\\tau", "υ": "\\upsilon", "φ": "\\phi", "ϕ": "\\phi",
  "χ": "\\chi", "ψ": "\\psi", "ω": "\\omega", "Γ": "\\Gamma", "Δ": "\\Delta", "∆": "\\Delta", "Θ": "\\Theta",
  "Λ": "\\Lambda", "Ξ": "\\Xi", "Π": "\\Pi", "Σ": "\\Sigma", "Υ": "\\Upsilon", "Φ": "\\Phi",
  "Ψ": "\\Psi", "Ω": "\\Omega",
};
export const OPERATORS = {
  "∑": "\\sum", "∏": "\\prod", "∐": "\\coprod", "∫": "\\int", "∬": "\\iint", "∭": "\\iiint",
  "∮": "\\oint", "√": "\\sqrt", "∛": "\\sqrt[3]", "∜": "\\sqrt[4]", "∂": "\\partial", "∇": "\\nabla", "∞": "\\infty", "±": "\\pm",
  "∓": "\\mp", "×": "\\times", "÷": "\\div", "·": "\\cdot", "⋅": "\\cdot", "∘": "\\circ",
  "≤": "\\leq", "≥": "\\geq", "≠": "\\neq", "≈": "\\approx", "≡": "\\equiv", "≅": "\\cong",
  "∼": "\\sim", "∝": "\\propto", "≪": "\\ll", "≫": "\\gg", "∈": "\\in", "∉": "\\notin", "∋": "\\ni",
  "⊂": "\\subset", "⊃": "\\supset", "⊆": "\\subseteq", "⊇": "\\supseteq", "∪": "\\cup", "∩": "\\cap",
  "∅": "\\emptyset", "∀": "\\forall", "∃": "\\exists", "∄": "\\nexists", "¬": "\\neg", "∧": "\\wedge",
  "∨": "\\vee", "⊕": "\\oplus", "⊗": "\\otimes", "→": "\\to", "←": "\\leftarrow",
  "↔": "\\leftrightarrow", "⇒": "\\Rightarrow", "⇐": "\\Leftarrow", "⇔": "\\Leftrightarrow",
  "↦": "\\mapsto", "ℝ": "\\mathbb{R}", "ℕ": "\\mathbb{N}", "ℤ": "\\mathbb{Z}", "ℚ": "\\mathbb{Q}",
  "ℂ": "\\mathbb{C}", "ℓ": "\\ell", "ℏ": "\\hbar", "′": "'", "″": "''", "−": "-", "∗": "*",
  "…": "\\ldots", "⋯": "\\cdots", "⌊": "\\lfloor", "⌋": "\\rfloor", "⌈": "\\lceil", "⌉": "\\rceil",
  "⟨": "\\langle", "⟩": "\\rangle", "‖": "\\|", "°": "^{\\circ}",
};
export const LATEX = { ...GREEK, ...OPERATORS };
export const SUP_FROM = "0123456789+-=()niabcdehijklmoprstuvwxyz";
export const SUP_TO = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱᵃᵇᶜᵈᵉʰⁱʲᵏˡᵐᵒᵖʳˢᵗᵘᵛʷˣʸᶻ";
export const SUB_FROM = "0123456789+-=()aehijklmnoprstuvx";
export const SUB_TO = "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ";

export function latexEscape(text) {
  let out = "";
  for (let ch of text) {
    const cp = ch.codePointAt(0);
    if (cp >= 0x1d400 && cp <= 0x1d7ff) ch = ch.normalize("NFKC"); // math alphabets: "𝑥" is x, "𝜃" is θ
    if (LATEX[ch]) out += LATEX[ch] + (/[a-zA-Z]$/.test(LATEX[ch]) ? " " : "");
    else if ("{}%#&$".includes(ch)) out += "\\" + ch;
    else out += ch;
  }
  return out.replace(/ {2}/g, " ");
}

// What reading the page can leave that LaTeX does not compile (see symbols.py latex_repair).
// Each root's argument in braces: "\\sqrt(2-\\sqrt 3)" -> "\\sqrt{2-\\sqrt{3}}", the brackets
// of the radicand nested at any depth ("\\sqrt((1+\\cos(x))/2)").
export function sqrtArgs(t) {
  const SQRT = /\\sqrt(?:\[\d+\])?\s*/g;
  let out = "", at = 0, m;
  while ((m = SQRT.exec(t))) {
    out += t.slice(at, m.index) + m[0].trimEnd();
    const j = m.index + m[0].length;
    if (t[j] === "(") {
      let depth = 0, k = j;
      for (; k < t.length; k++) {
        depth += t[k] === "(" ? 1 : t[k] === ")" ? -1 : 0;
        if (depth === 0) break;
      }
      if (depth === 0) {
        out += `{${sqrtArgs(t.slice(j + 1, k))}}`;
        at = SQRT.lastIndex = k + 1;
        continue;
      }
    }
    const atom = /^(?:[0-9]+|[A-Za-z])/.exec(t.slice(j));
    if (atom) {
      out += `{${atom[0]}}`;
      at = SQRT.lastIndex = j + atom[0].length;
      continue;
    }
    out += t.slice(m.index + m[0].trimEnd().length, j); // (no argument here: left as it was)
    at = j;
  }
  return out + t.slice(at);
}

export function latexRepair(t) {
  t = t.replace(/([\^_])\s*(\\[A-Za-z]+\{[^{}]*\})/g, "$1{$2}")
    .replace(/\^\s*'/g, "'")
    .replace(/[\^_]\s*(?=$|[)\]}]|\\right)/g, "")
    .replace(/\\sqrt(?!\s*[{[])/g, "\\surd ");
  let out = "", used = new Set(), k = 0;
  while (k < t.length) {
    const c = t[k];
    if (c === "^" || c === "_") {
      let j = k + 1;
      if (t[j] === "{") {
        let depth = 0;
        while (j < t.length) { depth += t[j] === "{"; depth -= t[j] === "}"; j++; if (depth === 0) break; }
      } else if (t[j] === "\\") { j++; while (j < t.length && /[A-Za-z]/.test(t[j])) j++; }
      else j++;
      if (used.has(c)) { out += "{}"; used = new Set(); }
      used.add(c);
      out += t.slice(k, j);
      k = j;
      continue;
    }
    if (!/\s/.test(c)) used = new Set();
    out += c;
    k++;
  }
  return scriptStyle(out);
}

// Indices and exponents written the way the hand-typed exams write them: a chemical symbol,
// a unit or another name keeps braces on both sides ("{O}_{2}", "{H}^{+}", "{CO}_{2}",
// "{km}^{2}"); a variable takes a one-character script bare ("n_1", "x^2").
export function scriptStyle(t) {
  return t.replace(/(?<![\\A-Za-z{])([A-Z])(?=[_^]\{)/g, "{$1}")
    .replace(/(?<!\})([_^])\{([A-Za-z0-9])\}/g, "$1$2");
}
