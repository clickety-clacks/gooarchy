#!/usr/bin/env node

import math from "mathjs/lib/browser/math.js";
import { createInterface } from "node:readline";

const functions = new Set([
  "abs", "acos", "acosh", "asin", "asinh", "atan", "atan2", "atanh",
  "cbrt", "ceil", "combinations", "cos", "cosh", "exp", "factorial",
  "floor", "gcd", "hypot", "lcm", "log", "log10", "log2", "max", "mean",
  "median", "min", "mod", "permutations", "pow", "round", "sign", "sin",
  "sinh", "sqrt", "std", "sum", "tan", "tanh", "variance",
]);
const constants = new Set(["e", "pi", "tau", "phi"]);

function literalNumber(node) {
  if (!node) return null;
  if (node.type === "ConstantNode") {
    const value = Number(node.value);
    return Number.isFinite(value) ? value : null;
  }
  if (node.type === "ParenthesisNode") return literalNumber(node.content);
  if (node.type === "OperatorNode" && node.args?.length === 1
      && (node.op === "+" || node.op === "-")) {
    const value = literalNumber(node.args[0]);
    return value === null ? null : (node.op === "-" ? -value : value);
  }
  return null;
}

function allowedNode(node, parent, conversion) {
  const args = node.args || [];
  switch (node.type) {
    case "ConstantNode": return Math.abs(Number(node.value)) <= 1e15;
    case "ParenthesisNode": return true;
    case "SymbolNode": return (parent?.type === "FunctionNode" && parent.fn === node)
      || conversion || constants.has(node.name);
    case "OperatorNode":
      if (node.op !== "^" && node.op !== "**") return true;
      return boundedLiteral(args[1], 10_000);
    case "FunctionNode":
      if (!functions.has(node.name) || args.length > 200) return false;
      if (node.name === "pow") return boundedLiteral(args[1], 10_000);
      if (["exp", "cosh", "sinh", "tanh"].includes(node.name)) return boundedLiteral(args[0], 1000);
      if (["factorial", "combinations", "permutations"].includes(node.name)) {
        const count = literalNumber(args[0]);
        if (!Number.isInteger(count) || count < 0 || count > 1000) return false;
        if (node.name === "factorial") return true;
        const k = literalNumber(args[1]);
        return Number.isInteger(k) && k >= 0 && k <= count;
      }
      return true;
    default: return false;
  }
}

function boundedLiteral(node, bound) {
  const value = literalNumber(node);
  return value !== null && Math.abs(value) <= bound;
}

function emit(value) {
  process.stdout.write(`${JSON.stringify(value)}\n`);
}

function normalizeUnit(unit) {
  const value = unit.trim();
  if (/^[fF]$/.test(value)) return "degF";
  if (/^[cC]$/.test(value)) return "degC";
  return value;
}

function commandExpression(text) {
  const match = text.match(/^\s*(sum|add|total|average|avg|mean|product)\s+(.+?)\s*[?.!]*\s*$/i);
  if (!match) return null;
  const values = match[2].match(/[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[-+]?\d+)?/gi) || [];
  if (values.length < 2) return null;
  // Reject leftover prose rather than silently ignoring it.
  const residue = match[2]
    .replace(/[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[-+]?\d+)?/gi, "")
    .replace(/[\s,;]+/g, "");
  if (residue !== "") return null;
  const command = match[1].toLowerCase();
  if (command === "product") return `prod(${values.join(", ")})`;
  if (command === "average" || command === "avg" || command === "mean")
    return `mean(${values.join(", ")})`;
  return `sum(${values.join(", ")})`;
}

function conversionExpression(text) {
  const number = "[-+]?(?:\\d+(?:\\.\\d+)?|\\.\\d+)(?:e[-+]?\\d+)?";
  const unit = "[A-Za-z°µμ][A-Za-z0-9°µμ]*(?:\\s*[/^*-]\\s*[A-Za-z0-9°µμ]+)*";
  const pattern = new RegExp(`(${number})\\s+(${unit})\\s+(?:to|in|as)\\s+(${unit})`, "i");
  const match = text.match(pattern);
  if (!match) return null;
  return `${match[1]} ${normalizeUnit(match[2])} to ${normalizeUnit(match[3])}`;
}

function arithmeticExpression(text) {
  const number = "(?:\\d+(?:\\.\\d+)?|\\.\\d+)(?:e[-+]?\\d+)?";
  const atom = `(?:[-+]?${number}|\\([^()]+\\))`;
  const chain = new RegExp(`${atom}(?:\\s*(?:\\+|-|\\*{1,2}|/|\\^|%)\\s*${atom})+`, "gi");
  const matches = text.match(chain) || [];
  if (matches.length > 0) return matches.sort((a, b) => b.length - a.length)[0].replace(/=\s*$/, "");

  const names = Array.from(functions).sort((a, b) => b.length - a.length).join("|");
  const call = new RegExp(`\\b(?:${names})\\s*\\([^()]*\\)`, "i");
  const functionMatch = text.match(call);
  return functionMatch ? functionMatch[0] : null;
}

function calculate(input) {
  const text = String(input || "").trim();
  if (text === "" || text.length > 500) return null;
  const command = commandExpression(text);
  const conversion = command ? null : conversionExpression(text);
  const normalizedText = text.replace(/(\d+(?:\.\d+)?)%(?!\s*\d)/g, "($1 / 100)");
  let expression = command || conversion || arithmeticExpression(normalizedText);
  if (!expression) return null;
  // A postfix percent means percentage in calculator prose; a percent between
  // two values remains mathjs modulo.
  expression = expression.replace(/(\d+(?:\.\d+)?)%(?!\s*\d)/g, "($1 / 100)");
  try {
    const tree = math.parse(expression);
    let nodes = 0;
    let safe = true;
    tree.traverse((node, path, parent) => {
      safe = safe && ++nodes <= 120 && allowedNode(node, parent, Boolean(conversion));
    });
    if (!safe) return null;
    const value = tree.evaluate(new Map());
    const answer = math.format(value, { precision: 14 });
    if ((typeof value === "number" && !Number.isFinite(value))
        || !answer || /^(?:NaN|-?Infinity)$/.test(answer) || answer.length > 240) return null;
    const display = tree.toString({ parenthesis: "auto" });
    return { expression: display, answer };
  } catch {
    return null;
  }
}

const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
input.on("line", (line) => {
  let message;
  try { message = JSON.parse(line); } catch { return; }
  const query = String(message.query || "");
  emit({ id: message.id, query, result: calculate(query) });
});
