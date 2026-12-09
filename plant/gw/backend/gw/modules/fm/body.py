"""본문 JSON 검사의 계산 부분 (그룹웨어 02 7.2절). DB 조회는 부른 쪽(`services.form_body_check`)이 틀을 읽어 넘긴다.

- 본문 JSON의 꼴은 `services.py` 머리말과 7.2절 예시.
- 계산식은 `eval`을 쓰지 않는다. 같은 행 칸 키·숫자·`+ - * /`·괄호만 받는 작은 파서다(6.3절 `calc_expr`).
- 자유 본문 거르기는 허용 태그 목록(7.2절)만 남기고 속성은 모두 지운다.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html import escape
from html.parser import HTMLParser
from typing import Any, Callable

# ---------------------------------------------------------------- 자유 본문 서식 거르기 (7.2절)

ALLOWED_TAGS = {"p", "br", "strong", "b", "em", "i", "u", "s", "ul", "ol", "li", "h3", "h4", "blockquote"}
# 내용째 지우는 태그. 설계서가 든 여섯(script·iframe·img·a·table·form) + 글자가 화면에 새거나 실행될 수 있는 것
DROP_WITH_CONTENT = {"script", "iframe", "img", "a", "table", "form", "style", "object", "embed", "svg", "math", "noscript",
                     "template", "textarea", "select", "button", "video", "audio", "frame", "frameset", "applet", "title",
                     "head"}
VOID_TAGS = {"br"}
# 닫는 태그가 없는 요소(`<img ...>`)는 "내용째" 지울 내용이 없다. 건너뛰기 상태에 들어가면 끝나지 않으므로 태그만 버린다
VOID_ELEMENTS = {"img", "embed", "frame", "area", "base", "col", "input", "link", "meta", "param", "source", "track", "wbr", "hr"}


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.open: list[str] = []  # 열려 있는 허용 태그
        self.skip: str | None = None  # 내용째 지우는 중인 태그
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag == self.skip:
                self.skip_depth += 1
            return
        if tag in DROP_WITH_CONTENT:
            if tag not in VOID_ELEMENTS:
                self.skip, self.skip_depth = tag, 1
            return
        if tag in ALLOWED_TAGS:
            if tag in VOID_TAGS:
                self.out.append(f"<{tag}>")
            else:
                self.open.append(tag)
                self.out.append(f"<{tag}>")

    def handle_startendtag(self, tag, attrs):
        if self.skip:
            return
        if tag in DROP_WITH_CONTENT:
            return  # 자기 닫는 꼴(`<img />`)은 내용이 없다
        if tag in VOID_TAGS:
            self.out.append(f"<{tag}>")
        elif tag in ALLOWED_TAGS:
            self.out.append(f"<{tag}></{tag}>")

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip_depth -= 1
                if self.skip_depth == 0:
                    self.skip = None
            return
        if tag in ALLOWED_TAGS and tag not in VOID_TAGS and tag in self.open:
            while self.open:  # 안쪽에 덜 닫힌 태그가 있으면 먼저 닫는다
                top = self.open.pop()
                self.out.append(f"</{top}>")
                if top == tag:
                    break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(escape(data, quote=False))

    def handle_comment(self, data):  # 주석은 지운다
        return

    def handle_decl(self, decl):
        return

    def handle_pi(self, data):
        return

    def unknown_decl(self, data):
        return

    def finish(self) -> str:
        self.close()
        while self.open:
            self.out.append(f"</{self.open.pop()}>")
        return "".join(self.out)


def sanitize_html(raw: str) -> str:
    """7.2절 서식 허용 목록으로 걸러 다시 쓴다. 속성은 하나도 남기지 않는다."""
    p = _Sanitizer()
    p.feed(raw)
    return p.finish()


def html_text(html: str) -> str:
    """태그를 뺀 글자(필수 검사용)."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html)).strip()


# ---------------------------------------------------------------- 계산식 (6.3절 `calc_expr`)

_TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d+)?)|([A-Za-z_][A-Za-z0-9_]*)|(.))")


class CalcError(ValueError):
    pass


def _tokens(expr: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    pos = 0
    expr = expr.rstrip()
    while pos < len(expr):
        m = _TOKEN.match(expr, pos)
        if not m:
            raise CalcError("계산식을 읽을 수 없습니다.")
        num, ident, other = m.groups()
        if num is not None:
            out.append(("num", num))
        elif ident is not None:
            out.append(("id", ident))
        else:
            if other not in "+-*/()":
                raise CalcError(f"계산식에 쓸 수 없는 글자가 있습니다: {other}")
            out.append(("op", other))
        pos = m.end()
    return out


def calc_names(expr: str) -> set[str]:
    """계산식에 쓰인 칸 키. 문법이 틀리면 CalcError."""
    toks = _tokens(expr)
    names = {v for k, v in toks if k == "id"}
    calc_eval(expr, {n: Decimal(1) for n in names})  # 문법 검사
    return names


def calc_eval(expr: str, values: dict[str, Decimal | None]) -> Decimal | None:
    """사칙연산만. 값이 없는 칸(None)이 있으면 None. 0으로 나누면 None."""
    toks = _tokens(expr)
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else (None, None)

    def take():
        nonlocal pos
        t = toks[pos]
        pos += 1
        return t

    def factor():
        k, v = peek()
        if k == "num":
            take()
            return Decimal(v)
        if k == "id":
            take()
            if v not in values:
                raise CalcError(f"계산식의 칸 '{v}'이 없습니다.")
            return values[v]
        if (k, v) == ("op", "-"):
            take()
            x = factor()
            return None if x is None else -x
        if (k, v) == ("op", "("):
            take()
            x = expr_()
            if peek() != ("op", ")"):
                raise CalcError("괄호가 닫히지 않았습니다.")
            take()
            return x
        raise CalcError("계산식이 올바르지 않습니다.")

    def term():
        x = factor()
        while peek() in (("op", "*"), ("op", "/")):
            op = take()[1]
            y = factor()
            if x is None or y is None:
                x = None
            elif op == "*":
                x = x * y
            else:
                x = None if y == 0 else x / y
        return x

    def expr_():
        x = term()
        while peek() in (("op", "+"), ("op", "-")):
            op = take()[1]
            y = term()
            if x is None or y is None:
                x = None
            else:
                x = x + y if op == "+" else x - y
        return x

    r = expr_()
    if pos != len(toks):
        raise CalcError("계산식이 올바르지 않습니다.")
    return r


# ---------------------------------------------------------------- 값 읽기

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def to_dec(v: Any) -> Decimal | None:
    """숫자로 읽는다. 읽을 수 없으면 None(불리언 제외)."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, Decimal):
        return v if v.is_finite() else None
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        d = Decimal(str(v))
        return d if d.is_finite() else None
    if isinstance(v, str):
        try:
            d = Decimal(v.strip())
        except InvalidOperation:
            return None
        return d if d.is_finite() else None
    return None


def quant(d: Decimal, decimals: int) -> Decimal:
    return d.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def decimals_of(d: Decimal) -> int:
    e = d.normalize().as_tuple().exponent
    return max(0, -e) if isinstance(e, int) else 0


def out_num(d: Decimal, decimals: int):
    """JSON에 넣는 숫자: 소수 자리가 0이면 정수."""
    return int(d) if decimals == 0 else float(quant(d, decimals))


def is_empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def erp_hash(body: dict) -> str:
    """`src: "ERP"` 조각만 모아 정렬된 JSON으로 만든 SHA-256. 03이 04 작성 건의 `body_hash`와 견줄 때 쓰는 후보 계산이다
    (04가 정한 계산과 같아야 한다 — 보고서의 열린 항목)."""
    parts = [p for p in (body.get("parts") or []) if isinstance(p, dict) and p.get("src") == "ERP"]
    parts.sort(key=lambda p: p.get("part_no") or 0)
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 검사 본체


class Checker:
    """틀 하나(`form_get`의 tpl 모양)로 본문을 검사하고 거른다. 코드·사원·부서 확인은 주입받은 함수가 한다."""

    def __init__(self, tpl: dict, mode: str, *, html_max_kb: int, spec_row_max: int,
                 code_ok: Callable[[str, str], str | None], emp_ok: Callable[[str], bool], dept_ok: Callable[[str], bool]):
        self.tpl, self.mode = tpl, mode
        self.html_max_kb, self.spec_row_max = html_max_kb, spec_row_max
        self.code_ok, self.emp_ok, self.dept_ok = code_ok, emp_ok, dept_ok
        self.errors: list[dict] = []
        self.strict = mode == "상신"

    def err(self, part_no, key, row, message: str) -> None:
        self.errors.append({"part_no": part_no, "key": key, "row": row, "message": message})

    # ---- 값 하나
    def value(self, f: dict, raw: Any, part_no: int, row: int | None):
        """칸 하나의 값을 검사해 걸러진 값을 돌려준다. 비었으면 None. 오류는 모은다."""
        key, label, typ = f["key"], f["label"], f["type"]
        if is_empty(raw):
            return None
        bad = lambda m: self.err(part_no, key, row, f"'{label}' {m}")  # noqa: E731
        if typ in ("글", "긴 글"):
            if not isinstance(raw, str):
                bad("은(는) 글자여야 합니다.")
                return None
            v = raw.strip()
            if f.get("max_len") and len(v) > f["max_len"]:
                bad(f"은(는) {f['max_len']}자까지 쓸 수 있습니다.")
                return None
            return v
        if typ in ("숫자", "금액"):
            d = to_dec(raw)
            if d is None:
                bad("은(는) 숫자여야 합니다.")
                return None
            dec = 0 if typ == "금액" else (f.get("decimals") or 0)
            if decimals_of(d) > dec:
                bad("은(는) 정수여야 합니다." if dec == 0 else f"은(는) 소수 {dec}자리까지 쓸 수 있습니다.")
                return None
            return d
        if typ == "날짜":
            if not isinstance(raw, str) or not DATE_RE.match(raw.strip()):
                bad("은(는) YYYY-MM-DD 날짜여야 합니다.")
                return None
            try:
                date.fromisoformat(raw.strip())
            except ValueError:
                bad("은(는) 없는 날짜입니다.")
                return None
            return raw.strip()
        if typ == "코드":
            cd = self.code_ok(f.get("code_major") or "", str(raw).strip()) if isinstance(raw, (str, int)) else None
            if cd is None:
                bad("의 값이 코드에 없습니다.")
            return cd
        if typ == "사원":
            if not isinstance(raw, str) or not self.emp_ok(raw.strip()):
                bad("의 사원을 찾을 수 없습니다.")
                return None
            return raw.strip()
        if typ == "부서":
            if not isinstance(raw, str) or not self.dept_ok(raw.strip()):
                bad("의 부서를 찾을 수 없습니다.")
                return None
            return raw.strip()
        if typ == "체크":
            if isinstance(raw, bool):
                return raw
            if raw in (0, 1):
                return bool(raw)
            bad("은(는) 체크(참·거짓) 값이어야 합니다.")
            return None
        bad("의 형식을 알 수 없습니다.")
        return None

    @staticmethod
    def jsonable(f: dict, v):
        if v is None:
            return None
        if isinstance(v, Decimal):
            return out_num(v, 0 if f["type"] == "금액" else (f.get("decimals") or 0))
        return v

    # ---- 조각
    def check_head(self, part: dict, bp: dict | None) -> dict:
        no = part["part_no"]
        given: dict[str, Any] = {}
        if bp is not None:
            items = bp.get("items")
            if items is not None and not isinstance(items, list):
                self.err(no, None, None, "머리표의 items는 목록이어야 합니다.")
                items = []
            for it in items or []:
                if isinstance(it, dict) and "key" in it:
                    given[it["key"]] = it.get("value")
        out = []
        for f in part["fields"]:  # 틀에 없는 칸은 버린다
            v = self.value(f, given.get(f["key"]), no, None)
            if v is None and self.strict and f["required"]:
                self.err(no, f["key"], None, f"'{f['label']}'은(는) 필수입니다.")
            out.append({"key": f["key"], "label": f["label"], "value": self.jsonable(f, v)})
        return {"part_no": no, "kind": "머리표", "src": "입력", "items": out}

    def check_spec(self, part: dict, bp: dict | None) -> dict:
        no, fields = part["part_no"], part["fields"]
        rows_in = []
        if bp is not None:
            rows_in = bp.get("rows")
            if rows_in is None:
                rows_in = []
            if not isinstance(rows_in, list):
                self.err(no, None, None, "명세표의 rows는 목록이어야 합니다.")
                rows_in = []
        row_max = min(part["row_max"] or self.spec_row_max, self.spec_row_max)
        row_min = part["row_min"] or 0
        if len(rows_in) > row_max:
            self.err(no, None, None, f"행은 {row_max}개까지 쓸 수 있습니다.")
            rows_in = rows_in[:row_max]
        if self.strict and len(rows_in) < row_min:
            self.err(no, None, None, f"행이 {row_min}개 이상 있어야 합니다.")
        keys = [f["key"] for f in fields]
        rows_out, sums = [], {f["key"]: Decimal(0) for f in fields if f["sum"]}
        for i, rin in enumerate(rows_in, start=1):  # 오류의 row는 1부터
            if not isinstance(rin, dict):
                self.err(no, None, i, "행은 칸 키와 값의 묶음이어야 합니다.")
                continue
            vals: dict[str, Any] = {}
            for f in fields:
                if f["calc_expr"]:
                    continue
                vals[f["key"]] = self.value(f, rin.get(f["key"]), no, i)
            for f in fields:  # 계산식 칸은 서버가 다시 계산해 덮어쓴다(화면이 보낸 값을 믿지 않는다)
                if f["calc_expr"]:
                    dvals = {k: (v if isinstance(v, Decimal) else None) for k, v in vals.items()}
                    for k in keys:
                        dvals.setdefault(k, None)
                    r = calc_eval(f["calc_expr"], dvals)
                    vals[f["key"]] = quant(r, 0 if f["type"] == "금액" else (f["decimals"] or 0)) if r is not None else None
            row_empty = all(v is None for v in vals.values())
            if row_empty and not self.strict:
                continue
            row_out = {}
            for f in fields:
                v = vals.get(f["key"])
                if v is None and self.strict and f["required"] and not f["calc_expr"]:
                    self.err(no, f["key"], i, f"'{f['label']}'은(는) 필수입니다.")
                if v is not None and f["key"] in sums and isinstance(v, Decimal):
                    sums[f["key"]] += v
                row_out[f["key"]] = self.jsonable(f, v)
            rows_out.append(row_out)
        cols = [{"key": f["key"], "label": f["label"], "type": f["type"], **({"sum": True} if f["sum"] else {})}
                for f in fields]
        out = {"part_no": no, "kind": "명세표", "src": "입력", "cols": cols, "rows": rows_out}
        if part["sum"] or sums:
            by_key = {f["key"]: f for f in fields}
            out["total"] = {k: out_num(v, 0 if by_key[k]["type"] == "금액" else (by_key[k]["decimals"] or 0))
                            for k, v in sums.items()}
        return out

    def check_free(self, part: dict, bp: dict | None) -> dict:
        no = part["part_no"]
        raw = bp.get("html") if bp is not None else None
        html = ""
        if raw is not None and not isinstance(raw, str):
            self.err(no, None, None, "자유 본문은 글자여야 합니다.")
        elif isinstance(raw, str):
            if len(raw.encode("utf-8")) > self.html_max_kb * 1024:
                self.err(no, None, None, f"자유 본문은 {self.html_max_kb}KB까지 쓸 수 있습니다.")
            else:
                html = sanitize_html(raw)
        if self.strict and part["required"] and not html_text(html):
            self.err(no, None, None, f"'{part['title'] or '자유 본문'}'은(는) 필수입니다.")
        return {"part_no": no, "kind": "자유 본문", "src": "입력", "html": html}

    def check_erp(self, part: dict, bp: dict | None) -> dict | None:
        """`src` = ERP 조각은 모양만 본다. 값은 고치지 않는다(7.2절 6번)."""
        no = part["part_no"]
        if bp is None:
            if self.strict:
                self.err(no, None, None, f"ERP가 보낸 {part['kind']} 조각이 없습니다.")
            return None
        if part["kind"] == "머리표":
            items = bp.get("items")
            if not isinstance(items, list) or any(not isinstance(i, dict) or "key" not in i for i in items):
                self.err(no, None, None, "ERP 머리표의 items는 key가 있는 항목의 목록이어야 합니다.")
        elif part["kind"] == "명세표":
            cols, rows = bp.get("cols"), bp.get("rows")
            if not isinstance(cols, list) or any(not isinstance(c, dict) or "key" not in c for c in cols):
                self.err(no, None, None, "ERP 명세표의 cols는 key가 있는 열의 목록이어야 합니다.")
            if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
                self.err(no, None, None, "ERP 명세표의 rows는 행의 목록이어야 합니다.")
        return json.loads(json.dumps(bp, ensure_ascii=False, default=str))  # 그대로 되돌린다(깊은 복사)

    def run(self, body: dict) -> dict:
        given = {p.get("part_no"): p for p in (body.get("parts") or []) if isinstance(p, dict)}
        parts_out: list[dict] = []
        for part in self.tpl["parts"]:
            bp = given.get(part["part_no"])
            if part["src"] == "ERP":
                o = self.check_erp(part, bp)
                if o is not None:
                    o["part_no"], o["kind"], o["src"] = part["part_no"], part["kind"], "ERP"
                    parts_out.append(o)
                continue
            if bp is None and self.strict and part["required"]:
                self.err(part["part_no"], None, None, f"'{part['title'] or part['kind']}' 조각이 없습니다.")
            if part["kind"] == "머리표":
                parts_out.append(self.check_head(part, bp))
            elif part["kind"] == "명세표":
                parts_out.append(self.check_spec(part, bp))
            else:
                parts_out.append(self.check_free(part, bp))
        return {"tpl_cd": self.tpl["tpl_cd"], "tpl_rev": self.tpl["tpl_rev"], "parts": parts_out}


def amount_of(amount_src: str | None, out_body: dict) -> Decimal | None:
    """7.1절 결재 금액. `erp`·NULL이면 None(연동은 IF-GW-02의 amount를 쓴다)."""
    if not amount_src or amount_src == "erp":
        return None
    m = re.match(r"^body:(\d+):([A-Za-z0-9_]+)(:sum)?$", amount_src)
    if not m:
        return None
    no, key, is_sum = int(m.group(1)), m.group(2), bool(m.group(3))
    part = next((p for p in out_body["parts"] if p["part_no"] == no), None)
    if part is None:
        return None
    if is_sum:
        v = (part.get("total") or {}).get(key)
        return Decimal(str(v)) if v is not None else Decimal(0)
    for it in part.get("items") or []:
        if it["key"] == key:
            return Decimal(str(it["value"])) if it["value"] is not None else None
    return None
