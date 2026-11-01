// Screener query language: `pe < 20 and roe > 15 and (industry ~ bank or sector ~ finance) and not trend = downtrend`.
// Operators: < <= > >= = != ~ (contains, case-insensitive). Values: numbers (1.5, 20000cr, 2L), quoted or bare words.
// Money fields (mcap, adv, turnover) are compared in crore.
// Compiles to a predicate over a record; unknown fields are reported, never silently ignored.

export type Pred = (r: Record<string, unknown>) => boolean;

type Tok = { t: "id" | "num" | "str" | "op" | "lp" | "rp" | "and" | "or" | "not"; v: string };

function lex(src: string): Tok[] {
  const out: Tok[] = [];
  let i = 0;
  while (i < src.length) {
    const c = src[i];
    if (/\s/.test(c)) { i++; continue; }
    if (c === "(") { out.push({ t: "lp", v: c }); i++; continue; }
    if (c === ")") { out.push({ t: "rp", v: c }); i++; continue; }
    const two = src.slice(i, i + 2);
    if (["<=", ">=", "!=", "=="].includes(two)) { out.push({ t: "op", v: two === "==" ? "=" : two }); i += 2; continue; }
    if ("<>=~".includes(c)) { out.push({ t: "op", v: c }); i++; continue; }
    if (c === "&" && src[i + 1] === "&") { out.push({ t: "and", v: "and" }); i += 2; continue; }
    if (c === "|" && src[i + 1] === "|") { out.push({ t: "or", v: "or" }); i += 2; continue; }
    if (c === '"' || c === "'") {
      const j = src.indexOf(c, i + 1);
      if (j < 0) throw new Error("unterminated quote");
      out.push({ t: "str", v: src.slice(i + 1, j) }); i = j + 1; continue;
    }
    const m = /^-?\d+(\.\d+)?(cr|l|k|%)?/i.exec(src.slice(i));
    if (m && (out.length === 0 || out[out.length - 1].t === "op")) {
      let n = parseFloat(m[0]);
      const unit = (m[2] || "").toLowerCase();
      // money fields are expressed in crore: "20000cr" = 20000, "2L" = 2 lakh crore
      if (unit === "l") n *= 1e5; else if (unit === "k") n *= 1e3;
      out.push({ t: "num", v: String(n) }); i += m[0].length; continue;
    }
    const w = /^[A-Za-z_][\w.&-]*/.exec(src.slice(i));
    if (w) {
      const lw = w[0].toLowerCase();
      out.push({ t: lw === "and" ? "and" : lw === "or" ? "or" : lw === "not" ? "not" : "id", v: w[0] });
      i += w[0].length; continue;
    }
    throw new Error(`unexpected '${c}'`);
  }
  return out;
}

export function compile(src: string, fields: Record<string, string>): Pred {
  const toks = lex(src);
  let p = 0;
  const peek = () => toks[p];
  const eat = (t?: Tok["t"]) => {
    const k = toks[p];
    if (!k || (t && k.t !== t)) throw new Error(t ? `expected ${t === "rp" ? "')'" : t}` : "unexpected end");
    p++;
    return k;
  };
  const orExpr = (): Pred => {
    let l = andExpr();
    while (peek()?.t === "or") { eat(); const a = l, b = andExpr(); l = (r) => a(r) || b(r); }
    return l;
  };
  const andExpr = (): Pred => {
    let l = unary();
    while (peek() && (peek().t === "and" || peek().t === "id" || peek().t === "not" || peek().t === "lp")) {
      if (peek().t === "and") eat();
      const a = l, b = unary(); l = (r) => a(r) && b(r);
    }
    return l;
  };
  const unary = (): Pred => {
    if (peek()?.t === "not") { eat(); const a = unary(); return (r) => !a(r); }
    if (peek()?.t === "lp") { eat(); const e = orExpr(); eat("rp"); return e; }
    return cmp();
  };
  const cmp = (): Pred => {
    const id = eat("id").v.toLowerCase();
    const key = fields[id];
    if (!key) throw new Error(`unknown field '${id}'`);
    const op = eat("op").v;
    const vt = eat();
    if (vt.t !== "num" && vt.t !== "str" && vt.t !== "id") throw new Error(`expected a value after ${op}`);
    if (vt.t === "num") {
      const n = parseFloat(vt.v);
      return (r) => {
        const x = r[key];
        if (typeof x !== "number" || !Number.isFinite(x)) return false;
        switch (op) {
          case "<": return x < n; case "<=": return x <= n; case ">": return x > n; case ">=": return x >= n;
          case "=": return x === n; case "!=": return x !== n; default: return false;
        }
      };
    }
    const s = vt.v.toLowerCase();
    return (r) => {
      const x = r[key];
      const xs = Array.isArray(x) ? x.map((v) => String(v).toLowerCase()) : [String(x ?? "").toLowerCase()];
      switch (op) {
        case "~": return xs.some((v) => v.includes(s));
        case "=": return xs.some((v) => v === s);
        case "!=": return xs.every((v) => v !== s);
        default: return false;
      }
    };
  };
  if (!toks.length) return () => true;
  const e = orExpr();
  if (p < toks.length) throw new Error(`unexpected '${toks[p].v}'`);
  return e;
}
