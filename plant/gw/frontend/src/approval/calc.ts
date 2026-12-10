// 명세표 계산식(02 6.3절 `calc_expr`): 같은 행의 칸 키·숫자·`+ - * /`·괄호만. `eval`을 쓰지 않는 작은 파서다.
// 화면은 미리 보여 주기만 한다. 값은 저장할 때 서버가 다시 계산해 덮어쓴다.
export function calcEval(expr: string, vars: Record<string, number | null>): number | null {
  const toks = expr.match(/\s*(\d+(?:\.\d+)?|[A-Za-z_][A-Za-z0-9_]*|[-+*/()])/g)?.map((t) => t.trim()) ?? [];
  let pos = 0;
  const peek = () => toks[pos];
  function factor(): number | null {
    const t = toks[pos++];
    if (t === undefined) throw new Error("식");
    if (t === "(") { const v = expr_(); if (toks[pos++] !== ")") throw new Error("식"); return v; }
    if (t === "-") { const v = factor(); return v === null ? null : -v; }
    if (/^\d/.test(t)) return Number(t);
    if (/^[A-Za-z_]/.test(t)) return vars[t] ?? null;
    throw new Error("식");
  }
  function term(): number | null {
    let x = factor();
    while (peek() === "*" || peek() === "/") {
      const op = toks[pos++]; const y = factor();
      x = x === null || y === null ? null : op === "*" ? x * y : y === 0 ? null : x / y;
    }
    return x;
  }
  function expr_(): number | null {
    let x = term();
    while (peek() === "+" || peek() === "-") {
      const op = toks[pos++]; const y = term();
      x = x === null || y === null ? null : op === "+" ? x + y : x - y;
    }
    return x;
  }
  try { const r = expr_(); return pos === toks.length ? r : null; } catch { return null; }
}
