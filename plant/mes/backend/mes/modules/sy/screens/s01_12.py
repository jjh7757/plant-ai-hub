"""01-12 코드관리 (MES 01 5.12절, 3.1·3.2·7.6절) — 왼쪽 대분류 목록 + 오른쪽 소분류(화면 정의 규격 2.5절).

- 왼쪽 시트 `major`: 대분류. 행을 고르면 `key={major_cd}`, `from="major"`로 다시 조회해 머리와 오른쪽 시트 `minor`만 준다.
  `key` 없는 조회는 왼쪽만 채운다. 대분류별 추가 열(최대 5개, 형식 check·text·number·code)은 응답의 `sheets.minor.columns`로 바꾼다.
  추가 열 값은 정의에 없는 열이라 라우터가 값을 바꾸지 않으므로 이 화면이 형식을 검사한다(`attr1`~`attr5`).
- 규칙(5.12절): 코드 주인이 ERP인 대분류는 읽기만 된다(ERP 쪽 원본이다). MES 대분류 중 `고정`은 이름·순서만 고친다(소분류 추가·삭제·
  사용여부·추가 열 정의도 못 바꾼다). 소분류코드는 대분류 4자리 + 순번 3자리로 저장 때 붙는다. 다른 표가 쓰는 소분류는 지우지 않고
  사용여부를 끈다. MES 대분류를 더할 때는 3.1절 번호 규칙(첫 자리 = 담당 문서, 둘째 자리 5)을 검사한다.
- 저장하면 공용 코드 사전(`plant_common.codes`)을 다시 읽게 한다. 변경은 데이터 변경 기록(`sy_code_major`·`sy_code`의 자동 기록)에 남는다.
- 설계서의 왼쪽 열 "추가열 1~5(이름·형식)"에 형식이 `code`일 때 가리킬 대분류(`attrN_ref`, 6.4절 컬럼)를 같이 두었다. 안 두면 코드 형식의
  추가 열을 정의할 수 없다.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select

from plant_common import codes
from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import F, Head, Layout, Screen, ScreenContext, Sheet, check_updated_at, screen

from ..admin_services import OWNER_DOCS, check_new_major_cd, minor_in_use
from ..models import SyCode, SyCodeMajor
from ._common import audit_cols, fill_audit, truth

PID = "01-12"
ATTR_TYPES = [("check", "체크"), ("text", "글"), ("number", "숫자"), ("code", "코드")]
FIELD_OF = {"check": "check", "text": "text", "number": "text", "code": "code"}
DOC_OPTIONS = [{"value": v, "label": lbl} for v, lbl in OWNER_DOCS]
OWNER_OPTIONS = [{"value": "MES", "label": "MES"}, {"value": "ERP", "label": "ERP"}]
FIXED_MINOR = ("code_name", "sort_order")  # 고정 대분류에서 고칠 수 있는 소분류 칸

MAJOR_COLS = [
    F("major_cd", "대분류코드", required=True, key_edit=True, width=80),
    F("major_name", "대분류명", required=True, width=160),
    F("owner_doc", "담당 문서", "select", options=DOC_OPTIONS, required=True, width=130),
    F("code_owner", "코드 주인", "select", options=OWNER_OPTIONS, default="MES", key_edit=True, width=70),
    F("is_fixed", "고정", "check", readonly=True, width=50),
]
for _k in range(1, 6):
    MAJOR_COLS += [
        F(f"attr{_k}_name", f"추가열{_k} 이름", width=100),
        F(f"attr{_k}_type", f"추가열{_k} 형식", "select", options=[{"value": v, "label": lb} for v, lb in ATTR_TYPES], width=80),
        F(f"attr{_k}_ref", f"추가열{_k} 참조", width=70),
    ]
MAJOR_COLS += audit_cols()
MINOR_HEAD = [
    F("code_cd", "소분류코드", readonly=True, width=90),
    F("code_name", "소분류명", required=True, width=180),
    F("sort_order", "순서", "int", width=60),
    F("use_yn", "사용여부", "check", default=True, width=60),
]
MINOR_TAIL = [
    F("remark", "비고", width=200),
    F("erp_changed_at", "최종 수신일시", "datetime", readonly=True, width=140),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def attr_fields(m: SyCodeMajor) -> list:
    out = []
    for i in range(1, 6):
        name = getattr(m, f"attr{i}_name")
        if not name:
            continue
        t = getattr(m, f"attr{i}_type") or "text"
        kw = {"major": getattr(m, f"attr{i}_ref")} if t == "code" and getattr(m, f"attr{i}_ref") else {}
        out.append(F(f"attr{i}", name, FIELD_OF.get(t, "text"), **kw))
    return out


def _attr_out(typ: str, v):
    return (v == "1") if typ == "check" else v


def _minor_columns(m: SyCodeMajor) -> list:
    """고른 대분류에 맞춘 오른쪽 열. ERP 주인이면 모두 회색, 고정이면 이름·순서만 고친다."""
    cols = MINOR_HEAD + attr_fields(m) + MINOR_TAIL
    if m.code_owner == "ERP":
        return [c.model_copy(update={"readonly": True}) for c in cols]
    if m.is_fixed:
        return [c.model_copy(update={"readonly": True}) if c.name not in FIXED_MINOR else c for c in cols]
    return cols


@screen(PID)
class CodeScreen(Screen):
    module = "sy"
    name = "코드관리"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    layout = Layout(left=["major"], left_width=520)
    cond = [
        F("major_name", "대분류명"),
        F("owner_doc", "담당 문서", "select", options=DOC_OPTIONS),
        F("code_owner", "코드 주인", "select", options=OWNER_OPTIONS),
    ]
    head = Head(key=["major_cd"], fields=[F("major_cd", "대분류코드", "text", hidden=True)])
    sheets = [
        Sheet(id="major", label="대분류", key=["major_cd"], columns=MAJOR_COLS, select_query=True),
        Sheet(id="minor", label="소분류", key=["code_cd"], columns=MINOR_HEAD + MINOR_TAIL),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            q = select(SyCodeMajor).order_by(SyCodeMajor.major_cd)
            name = (cond.get("major_name") or "").strip()
            if name:  # `%조업%`처럼 와일드카드. %가 없으면 포함
                q = q.where(SyCodeMajor.major_name.like(name if "%" in name else f"%{name}%"))
            if cond.get("owner_doc"):
                q = q.where(SyCodeMajor.owner_doc == cond["owner_doc"])
            if cond.get("code_owner"):
                q = q.where(SyCodeMajor.code_owner == cond["code_owner"])
            majors = list(s.scalars(q))
            rows = fill_audit(s, [{c.name: getattr(m, c.name, None) for c in MAJOR_COLS if c.name != "updated_by_nm"}
                                  for m in majors], majors)
            return {"head": None, "sheets": {"major": {"rows": rows}}}
        m = s.get(SyCodeMajor, str(key.get("major_cd")))
        if m is None:
            raise NotFound("대분류가 없습니다.")
        extra = attr_fields(m)
        types = {f"attr{i}": getattr(m, f"attr{i}_type") for i in range(1, 6)}
        rows = []
        for c in s.scalars(select(SyCode).where(SyCode.major_cd == m.major_cd).order_by(SyCode.sort_order, SyCode.code_cd)):
            r = {f.name: getattr(c, f.name) for f in MINOR_HEAD + MINOR_TAIL}
            for f in extra:
                r[f.name] = _attr_out(types[f.name], getattr(c, f.name))
            rows.append(r)
        return {"head": {"major_cd": m.major_cd}, "sheets": {"minor": {"columns": _minor_columns(m), "rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        n = self._save_majors(s, sheets.get("major", []))
        n += self._save_minors(s, head or {}, sheets.get("minor", []))
        s.flush()
        codes.invalidate()
        return {"key": ({"major_cd": head["major_cd"]} if (head or {}).get("major_cd") else None),
                "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}

    # -- 대분류 --
    def _check_attrs(self, r: dict, i: int, errs: Errors, s) -> None:
        for k in range(1, 6):
            name = (r.get(f"attr{k}_name") or "").strip()
            r[f"attr{k}_name"] = name or None
            t, ref = r.get(f"attr{k}_type") or None, (r.get(f"attr{k}_ref") or None)
            if not name:
                r[f"attr{k}_type"] = r[f"attr{k}_ref"] = None
                continue
            if t not in {v for v, _ in ATTR_TYPES}:
                errs.add("major", i, f"attr{k}_type", f"추가열{k}의 형식(체크·글·숫자·코드)을 고르십시오.")
            elif t == "code":
                if not ref or len(ref) != 4 or s.get(SyCodeMajor, ref) is None:
                    errs.add("major", i, f"attr{k}_ref", f"추가열{k}이 가리킬 대분류(4자리)가 없습니다.")
            else:
                r[f"attr{k}_ref"] = None

    def _save_majors(self, s, rows: list[dict]) -> int:
        errs = Errors()
        todo = [(i, r) for i, r in enumerate(rows) if r.get("_state") in ("A", "U", "D")]
        for i, r in todo:
            if r["_state"] == "A":
                r["major_cd"] = (r.get("major_cd") or "").strip()
                r["major_name"] = (r.get("major_name") or "").strip()
                if (r.get("code_owner") or "MES") != "MES":
                    errs.add("major", i, "code_owner", "ERP 대분류는 ERP에서 받습니다(IF-MES-01). 여기서 더할 수 없습니다.")
                msg = check_new_major_cd(r["major_cd"], r.get("owner_doc"))
                if msg:
                    errs.add("major", i, "major_cd" if "첫 자리" not in msg else "owner_doc", msg)
                elif s.get(SyCodeMajor, r["major_cd"]) is not None:
                    errs.add("major", i, "major_cd", f"대분류코드 {r['major_cd']}이(가) 이미 있습니다.")
                self._check_attrs(r, i, errs, s)
            elif r["_state"] == "U":
                r["major_name"] = (r.get("major_name") or "").strip()
        errs.raise_if_any()
        new_cds: set[str] = set()
        n = 0
        for i, r in todo:
            st = r["_state"]
            if st == "A":
                if r["major_cd"] in new_cds:
                    errs.add("major", i, "major_cd", f"대분류코드 {r['major_cd']}이(가) 같은 요청에 두 번 있습니다.")
                    continue
                new_cds.add(r["major_cd"])
                m = SyCodeMajor(major_cd=r["major_cd"], major_name=r["major_name"], code_owner="MES", owner_doc=r["owner_doc"],
                                is_fixed=False, sort_order=int(r["major_cd"]), remark=None)
                for k in range(1, 6):
                    for part in ("name", "type", "ref"):
                        setattr(m, f"attr{k}_{part}", r.get(f"attr{k}_{part}"))
                s.add(m)
                n += 1
                continue
            m = s.get(SyCodeMajor, r.get("major_cd")) if r.get("major_cd") else None
            if m is None:
                errs.add("major", i, "major_cd", "이미 지워졌거나 없는 대분류입니다. 다시 조회하십시오.")
                continue
            if m.code_owner == "ERP":
                raise Conflict(f"ERP 대분류({m.major_cd} {m.major_name})는 읽기만 됩니다. ERP에서 고친 것을 받습니다.")
            if st == "D":
                self._delete_major(s, m)
                n += 1
                continue
            check_updated_at(m, r.get("updated_at"))
            self._check_attrs(r, i, errs, s)
            if m.is_fixed:  # 이름·순서만
                changed = [c for c in ("owner_doc",) + tuple(f"attr{k}_{p}" for k in range(1, 6) for p in ("name", "type", "ref"))
                           if (r.get(c) or None) != (getattr(m, c) or None)]
                if changed:
                    raise Conflict(f"고정 대분류({m.major_cd})는 이름만 고칠 수 있습니다.")
                if m.major_name != r["major_name"]:
                    m.major_name = r["major_name"]
                    n += 1
                continue
            if r.get("owner_doc") and r["owner_doc"] != m.owner_doc:
                if r["owner_doc"] != f"0{m.major_cd[0]}":
                    errs.add("major", i, "owner_doc", f"대분류코드 {m.major_cd}의 담당 문서는 0{m.major_cd[0]}입니다.")
                    continue
            before = [m.major_name, m.owner_doc] + [getattr(m, f"attr{k}_{p}") for k in range(1, 6) for p in ("name", "type", "ref")]
            m.major_name = r["major_name"]
            m.owner_doc = r.get("owner_doc") or m.owner_doc
            for k in range(1, 6):
                for part in ("name", "type", "ref"):
                    setattr(m, f"attr{k}_{part}", r.get(f"attr{k}_{part}"))
            after = [m.major_name, m.owner_doc] + [getattr(m, f"attr{k}_{p}") for k in range(1, 6) for p in ("name", "type", "ref")]
            n += before != after
        errs.raise_if_any()
        return n

    def _delete_major(self, s, m: SyCodeMajor) -> None:
        if m.is_fixed:
            raise Conflict(f"고정 대분류({m.major_cd} {m.major_name})는 지울 수 없습니다.")
        used_by = None
        for k in range(1, 6):
            used_by = used_by or s.scalars(select(SyCodeMajor.major_cd).where(
                getattr(SyCodeMajor, f"attr{k}_ref") == m.major_cd, SyCodeMajor.major_cd != m.major_cd)).first()
        if used_by:
            raise Conflict(f"대분류 {used_by}의 추가 열이 {m.major_cd}을(를) 가리키고 있어 지울 수 없습니다.")
        minors = list(s.scalars(select(SyCode).where(SyCode.major_cd == m.major_cd)))
        for c in minors:
            used = minor_in_use(s, c.code_cd)
            if used:
                raise Conflict(f"{c.code_name}({c.code_cd})은(는) {used}에서 쓰고 있어 대분류를 지울 수 없습니다.")
        for c in minors:
            s.delete(c)
        s.delete(m)

    # -- 소분류 --
    def _save_minors(self, s, head: dict, rows: list[dict]) -> int:
        todo = [(i, r) for i, r in enumerate(rows) if r.get("_state") in ("A", "U", "D")]
        if not todo:
            return 0
        s.flush()
        m = s.get(SyCodeMajor, str(head.get("major_cd") or ""))
        if m is None:
            raise NotFound("왼쪽에서 대분류를 고르십시오.")
        if m.code_owner == "ERP":
            raise Conflict(f"ERP 대분류({m.major_cd} {m.major_name})의 코드는 읽기만 됩니다.")
        extra = attr_fields(m)
        types = {f"attr{i}": getattr(m, f"attr{i}_type") for i in range(1, 6)}
        errs = Errors()
        names = {c.code_name: c.code_cd for c in s.scalars(select(SyCode).where(SyCode.major_cd == m.major_cd))}
        seen: set[str] = set()
        for i, r in todo:
            st = r["_state"]
            if m.is_fixed and st in ("A", "D"):
                errs.add("minor", i, "code_cd", f"고정 대분류({m.major_name})는 소분류를 추가·삭제할 수 없습니다. 이름·순서만 고칩니다.")
                continue
            if st in ("A", "U"):
                nm = (r.get("code_name") or "").strip()
                r["code_name"] = nm
                other = names.get(nm)
                if (other and other != r.get("code_cd")) or nm in seen:
                    errs.add("minor", i, "code_name", f"같은 이름의 소분류가 있습니다({nm}).")
                seen.add(nm)
                if not m.is_fixed:
                    self._check_values(r, i, extra, types, errs, s)
        errs.raise_if_any()
        last = s.scalar(select(func.max(SyCode.code_cd)).where(SyCode.major_cd == m.major_cd))
        serial = int(last[4:]) if last else 0
        n = 0
        for i, r in todo:
            st = r["_state"]
            if st == "A":
                serial += 1
                if serial > 999:
                    raise Conflict("소분류는 999개까지입니다.")
                c = SyCode(code_cd=f"{m.major_cd}{serial:03d}", major_cd=m.major_cd, use_yn=True)
                s.add(c)
            else:
                c = s.get(SyCode, str(r.get("code_cd")))
                if c is None or c.major_cd != m.major_cd:
                    errs.add("minor", i, "code_cd", "이미 지워졌거나 없는 소분류입니다. 다시 조회하십시오.")
                    continue
                if st == "D":
                    used = minor_in_use(s, c.code_cd)
                    if used:
                        raise Conflict(f"{c.code_name}({c.code_cd})은(는) {used}에서 쓰고 있어 지울 수 없습니다. 사용여부를 끄십시오.")
                    s.delete(c)
                    n += 1
                    continue
                check_updated_at(c, r.get("updated_at"))
            if m.is_fixed:  # 이름·순서만
                bad = self._fixed_changes(c, r, extra, types)
                if bad:
                    errs.add("minor", i, bad, f"고정 대분류({m.major_name})는 이름·순서만 고칠 수 있습니다.")
                    continue
                c.code_name = r["code_name"]
                if r.get("sort_order") is not None:
                    c.sort_order = r["sort_order"]
                n += 1
                continue
            c.code_name = r["code_name"]
            c.sort_order = r["sort_order"] if r.get("sort_order") is not None else (c.sort_order or 0)
            c.use_yn = truth(r.get("use_yn")) if "use_yn" in r else (c.use_yn if st == "U" else True)
            c.remark = r.get("remark") or None
            for f in extra:
                setattr(c, f.name, r.get(f.name + "__db"))
            n += 1
        errs.raise_if_any()
        return n

    def _check_values(self, r: dict, i: int, extra: list, types: dict, errs: Errors, s) -> None:
        """추가 열 값의 형식을 검사하고 저장 문자열을 `attrN__db`에 둔다."""
        for f in extra:
            typ, v = types[f.name], r.get(f.name)
            blank = v is None or (isinstance(v, str) and not v.strip())
            out = None
            if typ == "check":
                out = None if v is None else ("1" if truth(v) else "0")
            elif blank:
                out = None
            elif typ == "number":
                try:
                    d = Decimal(str(v).replace(",", ""))
                    if not d.is_finite():
                        raise InvalidOperation
                    out = str(int(d)) if d == d.to_integral_value() else format(d.normalize(), "f")
                except InvalidOperation:
                    errs.add("minor", i, f.name, f"{f.label}: 숫자를 넣으십시오.")
            elif typ == "code":
                sv = str(v).strip()
                if len(sv) != 7 or not sv.isdigit() or (f.major and not sv.startswith(f.major)) or code_name(sv, session=s) is None:
                    errs.add("minor", i, f.name, f"{f.label}: {f.major or ''} 대분류의 코드를 고르십시오.")
                else:
                    out = sv
            else:
                out = str(v).strip()
                if len(out) > 100:
                    errs.add("minor", i, f.name, f"{f.label}: 100자까지 넣을 수 있습니다.")
            r[f.name + "__db"] = out

    def _fixed_changes(self, c: SyCode, r: dict, extra: list, types: dict) -> str | None:
        """고정 대분류에서 이름·순서 말고 바뀐 칸 이름(없으면 None)."""
        if "use_yn" in r and truth(r["use_yn"]) != bool(c.use_yn):
            return "use_yn"
        if "remark" in r and (r.get("remark") or None) != (c.remark or None):
            return "remark"
        for f in extra:
            if f.name in r and _attr_out(types[f.name], getattr(c, f.name)) != r.get(f.name) and \
                    not (r.get(f.name) in (None, "") and getattr(c, f.name) in (None, "")):
                return f.name
        return None
