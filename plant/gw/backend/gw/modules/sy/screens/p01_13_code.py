"""01-13 코드관리 (그룹웨어 01 5.13절, 3.1·3.2절, 7.9절) — 왼쪽 대분류 + 오른쪽 소분류인 입력 화면(견본: ERP 사용자정의코드등록).

- 왼쪽 시트 `major`(`select_query`): 키 없는 조회는 이 시트만 채우고 `head`는 null. 행을 고르면 `key={major_cd}`, `from="major"`로 다시 조회해
  머리와 오른쪽 `minor`만 준다. 대분류마다 추가 열이 달라 응답의 `sheets.minor.columns`로 열을 바꾼다(저장 때는 값 변환을 하지 않으므로
  이 파일이 직접 검사한다).
- 코드 주인이 ERP인 대분류(2001~2006)는 읽기만 된다(쓰면 409). 쓰는 사원이 없는 ERP 소분류는 사용여부가 `사용 안 함`으로 보인다(7.9절, 읽기).
- 그룹웨어 대분류 중 `고정`은 이름·순서만 고친다(바꾸면 422). 고정 대분류는 소분류를 더하거나 지울 수 없고 대분류도 지울 수 없다.
- 새 대분류는 3.1절의 번호 규칙(첫 자리 = 담당 문서, 둘째 자리 5, 끝 두 자리 순번)을 검사한다. `고정`·`코드 주인`은 화면에서 바꾸지 못한다
  (새 대분류는 늘 `GW`·고정 아님).
- 소분류코드는 저장 때 대분류 4자리 + 순번 3자리로 붙는다. 다른 표가 쓰는 소분류는 지우지 않고 사용여부만 끈다(지우면 409).
- 변경은 `sy_code_major`·`sy_code`의 변경 기록(데이터 변경 기록)이 자동으로 남긴다. 화면 권한: `SYSADMIN` 읽고쓰기, `AUDIT` 읽기(8.1절).
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common import codes
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import ChangeLog, F, Head, Layout, Option, Screen, ScreenContext, Sheet, screen

from ..models import SyCode, SyCodeMajor
from ..sys_services import (
    ATTR_COUNT, ATTR_TYPES, DOC_DIGIT, attr_value, attr_value_error, erp_minor_used, major_in_use, major_no_errors, minor_in_use,
)

DOC_OPTIONS = [Option(value=k, label=k) for k in DOC_DIGIT]
OWNER_OPTIONS = [Option(value="GW", label="GW"), Option(value="ERP", label="ERP")]
ATTR_TYPE_OPTIONS = [Option(value=k, label=v) for k, v in ATTR_TYPES.items()]

MAJOR_COLS = [
    F("major_cd", "대분류코드", required=True, key_edit=True, width=80),
    F("major_name", "대분류명", required=True, width=170),
    F("owner_doc", "담당 문서", "select", options=DOC_OPTIONS, required=True, key_edit=True, width=70),
    F("code_owner", "코드 주인", readonly=True, width=70),
    F("is_fixed", "고정", "check", readonly=True, width=50),
    F("sort_order", "순서", "int", width=60),
    *[f for i in range(1, ATTR_COUNT + 1) for f in (
        F(f"attr{i}_name", f"추가열{i} 이름", width=90),
        F(f"attr{i}_type", f"추가열{i} 형식", "select", options=ATTR_TYPE_OPTIONS, width=70),
        F(f"attr{i}_ref", f"추가열{i} 참조", width=60))],
]
MINOR_HEAD = [
    F("code_cd", "소분류코드", readonly=True, width=90),
    F("code_name", "소분류명", required=True, width=180),
    F("sort_order", "순서", "int", width=60),
    F("use_yn", "사용여부", "check", default=True, width=60),
]
MINOR_TAIL = [
    F("remark", "비고", width=200),
    F("erp_changed_at", "최종 수신일시", "datetime", readonly=True, width=140),
]
LIMIT = 3000
FIXED_MSG = "고정 대분류는 이름·순서만 고칩니다."


def attr_fields(m: SyCodeMajor) -> list:
    """대분류의 추가 열 정의 → 오른쪽 시트의 열. 숫자는 글로 받아 서버가 검사한다."""
    out = []
    for i in range(1, ATTR_COUNT + 1):
        name = getattr(m, f"attr{i}_name")
        if not name:
            continue
        typ = getattr(m, f"attr{i}_type") or "text"
        if typ == "code":
            out.append(F(f"attr{i}", name, "code", major=getattr(m, f"attr{i}_ref")))
        else:
            out.append(F(f"attr{i}", name, "check" if typ == "check" else "text", width=100))
    return out


def _major_row(m: SyCodeMajor) -> dict:
    d = {f.name: getattr(m, f.name, None) for f in MAJOR_COLS}
    d["is_fixed"] = bool(m.is_fixed)
    return d


@screen("01-13")
class CodeScreen(Screen):
    module = "sy"
    name = "코드관리"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]  # 5.13절: 조회, 저장, 행삭제
    layout = Layout(left=["major"], left_width=360)
    change_log = ChangeLog(tables=["sy_code_major", "sy_code"], key="major_cd", match="prefix")
    cond = [
        F("major_name", "대분류명"),  # `%상태%`처럼 와일드카드(없으면 포함)
        F("owner_doc", "담당 문서", "select", options=DOC_OPTIONS),
        F("code_owner", "코드 주인", "select", options=OWNER_OPTIONS),
    ]
    head = Head(key=["major_cd"], fields=[
        F("major_cd", "대분류코드", readonly=True),
        F("major_name", "대분류명", readonly=True),
        F("code_owner", "코드 주인", readonly=True),
        F("is_fixed", "고정", "check", readonly=True),
    ])
    sheets = [
        Sheet(id="major", label="대분류", key=["major_cd"], columns=MAJOR_COLS, select_query=True),
        Sheet(id="minor", label="소분류", key=["code_cd"], columns=MINOR_HEAD + MINOR_TAIL),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            q = select(SyCodeMajor).order_by(SyCodeMajor.major_cd)
            name = (cond.get("major_name") or "").strip()
            if name:
                q = q.where(SyCodeMajor.major_name.like(name if "%" in name else f"%{name}%"))
            if cond.get("owner_doc"):
                q = q.where(SyCodeMajor.owner_doc == cond["owner_doc"])
            if cond.get("code_owner"):
                q = q.where(SyCodeMajor.code_owner == cond["code_owner"])
            return {"head": None, "sheets": {"major": {"rows": [_major_row(m) for m in s.scalars(q.limit(LIMIT))]}}}
        m = s.get(SyCodeMajor, str(key.get("major_cd") or ""))
        if m is None:
            raise NotFound("대분류가 없습니다. 다시 조회하십시오.")
        extra = attr_fields(m)
        used = erp_minor_used(s) if m.code_owner == "ERP" else None
        rows = []
        for c in s.scalars(select(SyCode).where(SyCode.major_cd == m.major_cd).order_by(SyCode.sort_order, SyCode.code_cd)):
            r = {f.name: getattr(c, f.name, None) for f in MINOR_HEAD + MINOR_TAIL}
            if used is not None:  # 7.9절: 쓰는 사원이 없는 ERP 소분류는 `사용 안 함`
                r["use_yn"] = c.code_cd in used
            for i in range(1, ATTR_COUNT + 1):
                if getattr(m, f"attr{i}_name"):
                    v = getattr(c, f"attr{i}")
                    r[f"attr{i}"] = (v == "1") if getattr(m, f"attr{i}_type") == "check" and v is not None else v
            rows.append(r)
        head = {"major_cd": m.major_cd, "major_name": m.major_name, "code_owner": m.code_owner, "is_fixed": bool(m.is_fixed)}
        return {"head": head, "sheets": {"minor": {"columns": MINOR_HEAD + extra + MINOR_TAIL, "rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        majors, minors = sheets.get("major", []), sheets.get("minor", [])  # 오류의 `row`는 요청의 행 순서라 거르지 않고 그대로 넘긴다
        if not any(r.get("_state") in ("A", "U", "D") for r in (*majors, *minors)):
            return {"key": None, "message": "바뀐 내용이 없습니다."}
        errs = Errors()
        n = self._save_majors(s, majors, errs)
        errs.raise_if_any()
        key = None
        if any(r.get("_state") in ("A", "U", "D") for r in minors):
            m = s.get(SyCodeMajor, str((head or {}).get("major_cd") or ""))
            if m is None:
                raise NotFound("왼쪽에서 대분류를 고르십시오.")
            n += self._save_minors(s, m, minors, errs)
            errs.raise_if_any()
            key = {"major_cd": m.major_cd}
        s.flush()
        codes.invalidate()
        return {"key": key, "message": f"저장했습니다({n}건)."}

    # ---- 왼쪽: 대분류
    def _save_majors(self, s, rows: list[dict], errs: Errors) -> int:
        n = 0
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            if st == "A":
                n += self._add_major(s, r, i, errs)
                continue
            m = s.get(SyCodeMajor, str(r.get("major_cd") or ""))
            if m is None:
                errs.add("major", i, "major_cd", "이미 지워졌거나 없는 대분류입니다. 다시 조회하십시오.")
                continue
            if m.code_owner == "ERP":
                raise Conflict(f"ERP에서 받은 코드({m.major_name})는 읽기만 됩니다. ERP에서 고칩니다.")
            if st == "D":
                if m.is_fixed:
                    errs.add("major", i, "major_cd", f"고정 대분류({m.major_name})는 지울 수 없습니다.")
                    continue
                used = major_in_use(s, m.major_cd)
                if used:
                    raise Conflict(f"{m.major_name}({m.major_cd})은(는) {used}에서 쓰고 있어 지울 수 없습니다.")
                for c in s.scalars(select(SyCode).where(SyCode.major_cd == m.major_cd)):
                    s.delete(c)
                s.delete(m)
                n += 1
                continue
            n += self._update_major(s, m, r, i, errs)
        return n

    def _attr_errors(self, s, r: dict, i: int, errs: Errors) -> bool:
        """추가 열 정의 검사. 이름이 있으면 형식이 있어야 하고, 코드형이면 있는 대분류를 가리켜야 한다."""
        ok = True
        for k in range(1, ATTR_COUNT + 1):
            name = (r.get(f"attr{k}_name") or "").strip()
            typ, ref = r.get(f"attr{k}_type") or None, r.get(f"attr{k}_ref") or None
            if not name:
                if typ or ref:
                    errs.add("major", i, f"attr{k}_name", f"추가열{k}의 이름을 넣으십시오.")
                    ok = False
                continue
            if len(name) > 30:
                errs.add("major", i, f"attr{k}_name", "추가 열 이름은 30자까지입니다.")
                ok = False
            if typ not in ATTR_TYPES:
                errs.add("major", i, f"attr{k}_type", f"추가열{k}의 형식을 고르십시오.")
                ok = False
            elif typ == "code" and (not ref or s.get(SyCodeMajor, str(ref)) is None):
                errs.add("major", i, f"attr{k}_ref", f"추가열{k}이 가리킬 대분류코드(있는 4자리)를 넣으십시오.")
                ok = False
        return ok

    def _set_attrs(self, m: SyCodeMajor, r: dict) -> None:
        for k in range(1, ATTR_COUNT + 1):
            name = (r.get(f"attr{k}_name") or "").strip() or None
            setattr(m, f"attr{k}_name", name)
            setattr(m, f"attr{k}_type", (r.get(f"attr{k}_type") or None) if name else None)
            setattr(m, f"attr{k}_ref", (r.get(f"attr{k}_ref") or None) if name and r.get(f"attr{k}_type") == "code" else None)

    def _add_major(self, s, r: dict, i: int, errs: Errors) -> int:
        cd, doc, name = (r.get("major_cd") or "").strip(), r.get("owner_doc"), (r.get("major_name") or "").strip()
        before = len(errs.items)
        for field, msg in major_no_errors(cd, doc):
            errs.add("major", i, field, msg)
        if cd and s.get(SyCodeMajor, cd) is not None:
            errs.add("major", i, "major_cd", f"대분류코드 {cd}은(는) 이미 있습니다.")
        if len(name) > 50:
            errs.add("major", i, "major_name", "대분류명은 50자까지입니다.")
        elif name and s.scalar(select(func.count()).select_from(SyCodeMajor).where(SyCodeMajor.major_name == name)):
            errs.add("major", i, "major_name", f"같은 이름의 대분류가 있습니다({name}).")
        self._attr_errors(s, r, i, errs)
        if len(errs.items) > before:
            return 0
        m = SyCodeMajor(major_cd=cd, major_name=name, code_owner="GW", owner_doc=doc, is_fixed=False,
                        sort_order=int(r["sort_order"]) if r.get("sort_order") not in (None, "") else int(cd))
        self._set_attrs(m, r)
        s.add(m)
        return 1

    def _update_major(self, s, m: SyCodeMajor, r: dict, i: int, errs: Errors) -> int:
        name = (r.get("major_name") or "").strip()
        if m.is_fixed:  # 고정은 이름·순서만(5.13절)
            changed = [f for f in ("owner_doc",) if r.get(f) not in (None, getattr(m, f))]
            for k in range(1, ATTR_COUNT + 1):
                for part in ("name", "type", "ref"):
                    f = f"attr{k}_{part}"
                    if f in r and (r.get(f) or None) != getattr(m, f):
                        changed.append(f)
            if changed:
                errs.add("major", i, changed[0], FIXED_MSG)
                return 0
        else:
            before = len(errs.items)
            if r.get("owner_doc") not in (None, m.owner_doc):
                errs.add("major", i, "owner_doc", "담당 문서는 바꿀 수 없습니다(대분류 번호가 정해집니다).")
            if not self._attr_errors(s, r, i, errs) or len(errs.items) > before:
                return 0
        if len(name) > 50:
            errs.add("major", i, "major_name", "대분류명은 50자까지입니다.")
            return 0
        if name != m.major_name and s.scalar(select(func.count()).select_from(SyCodeMajor).where(
                SyCodeMajor.major_name == name, SyCodeMajor.major_cd != m.major_cd)):
            errs.add("major", i, "major_name", f"같은 이름의 대분류가 있습니다({name}).")
            return 0
        m.major_name = name
        if r.get("sort_order") not in (None, ""):
            m.sort_order = int(r["sort_order"])
        if not m.is_fixed:
            self._set_attrs(m, r)
        return 1

    # ---- 오른쪽: 소분류
    def _save_minors(self, s, m: SyCodeMajor, rows: list[dict], errs: Errors) -> int:
        if m.code_owner == "ERP":
            raise Conflict(f"ERP에서 받은 코드({m.major_name})는 읽기만 됩니다. ERP에서 고칩니다.")
        names = {c.code_name: c.code_cd for c in s.scalars(select(SyCode).where(SyCode.major_cd == m.major_cd))}
        extra = [(k, getattr(m, f"attr{k}_type") or "text", getattr(m, f"attr{k}_ref"))
                 for k in range(1, ATTR_COUNT + 1) if getattr(m, f"attr{k}_name")]
        last = s.scalar(select(func.max(SyCode.code_cd)).where(SyCode.major_cd == m.major_cd))
        serial = int(last[4:]) if last else 0
        n = 0
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            if m.is_fixed and st in ("A", "D"):
                errs.add("minor", i, "code_cd", f"고정 대분류({m.major_name})는 소분류를 더하거나 지울 수 없습니다.")
                continue
            if st == "A":
                c = None
            else:
                c = s.get(SyCode, str(r.get("code_cd") or ""))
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
            name = (r.get("code_name") or "").strip()
            if len(name) > 50:
                errs.add("minor", i, "code_name", "소분류명은 50자까지입니다.")
                continue
            other = names.get(name)
            if other and (c is None or other != c.code_cd):
                errs.add("minor", i, "code_name", f"같은 이름의 소분류가 있습니다({other}).")
                continue
            if m.is_fixed:  # 고정: 이름·순서만
                diff = [f for f in ("use_yn", "remark") if f in r and r[f] not in (None, "") and r[f] != getattr(c, f)]
                diff += [f"attr{k}" for k, _t, _x in extra if f"attr{k}" in r and attr_value(_t, r[f"attr{k}"]) != getattr(c, f"attr{k}")]
                if diff:
                    errs.add("minor", i, diff[0], FIXED_MSG)
                    continue
            vals: dict[str, str | None] = {}
            bad = False
            if not m.is_fixed:
                for k, typ, ref in extra:
                    f = f"attr{k}"
                    if f in r:
                        msg = attr_value_error(typ, ref, r[f], s)
                        if msg:
                            errs.add("minor", i, f, f"{getattr(m, f'attr{k}_name')}: {msg}")
                            bad = True
                        vals[f] = attr_value(typ, r[f])
            if bad:
                continue
            if c is None:
                serial += 1
                if serial > 999:
                    raise Conflict("소분류는 999개까지입니다.")
                c = SyCode(code_cd=f"{m.major_cd}{serial:03d}", major_cd=m.major_cd, use_yn=True)
                s.add(c)
            c.code_name = name
            names[name] = c.code_cd
            if r.get("sort_order") not in (None, ""):
                c.sort_order = int(r["sort_order"])
            elif st == "A":
                c.sort_order = serial
            if not m.is_fixed:
                if "use_yn" in r and r["use_yn"] is not None:
                    c.use_yn = bool(r["use_yn"])
                if "remark" in r:
                    c.remark = (r.get("remark") or None)
                for f, v in vals.items():
                    setattr(c, f, v)
            n += 1
        return n
