"""사용자정의코드등록(전체) (ERP 01 5.26절) — 견본: 왼쪽 목록 + 오른쪽 상세(규격 2.5절).

- 왼쪽 시트 `major`(대분류 목록, `select_query`): `key` 없는 조회는 이 시트만 채우고 `head`는 null.
- 왼쪽 행을 고르면 `key={major_cd}`, `from="major"`로 다시 조회한다. 응답은 오른쪽(`head`, `minor`)만 준다.
- 대분류별 추가 열(최대 5개)은 대분류마다 달라서 조회 응답의 `sheets.minor.columns`로 열을 바꾼다.
  추가 열 형식: check → `check`, text → `text`, number → `text`(소수 자릿수가 정해지지 않았다), code → `code`(참조 대분류),
  account → `text`(05 계정과목 코드도움이 아직 없다. 계정과목 seq를 글자로 담는다).
- 규칙(5.26절): 소분류코드는 저장 때 대분류 4자리 + 순번 3자리로 붙는다. 콤보고정 대분류는 소분류를 추가·삭제할 수 없고
  이름·순서·사전명만 고친다. 시스템 대분류는 이 화면에서 읽기만 된다. 다른 테이블이 쓰는 소분류는 지울 수 없고 사용여부만 끈다.
- 설계서의 오른쪽 머리 `☐미사용내역포함`은 다시 조회해야 뜻이 있으므로 조회조건 칸(`include_unused`)으로 둔다.
- 메뉴의 모듈별 변형(전사·인사 …)은 프로그램ID가 같고 대분류의 `코드값등록화면`으로 범위를 나눈다. 1차는 (전체) 하나다.
"""

from __future__ import annotations

from sqlalchemy import CHAR, func, select

from plant_common import codes
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import ChangeLog, F, Head, Layout, Screen, ScreenContext, Sheet, screen

from ....db import Base
from ..models import SyMajorCode, SyMinorCode
from ..seed.s120_menus import MINOR_CODE_VARIANTS

MAJOR_COLS = [
    F("major_cd", "대분류코드", readonly=True, width=80),
    F("major_name", "대분류명", readonly=True, width=180),
    F("is_fixed", "콤보고정", "check", readonly=True, width=60),
    F("is_system", "시스템", "check", readonly=True, width=60),
]
MINOR_COLS = [
    F("minor_cd", "소분류코드", readonly=True, width=90),
    F("minor_name", "소분류명", required=True, width=180),
    F("sort_order", "순서", "int", width=60),
    F("remark", "비고", width=200),
    F("dict_name", "사전명"),
    F("use_yn", "사용여부", "check", default=True, width=60),
]
ATTR_TYPE = {"check": "check", "text": "text", "number": "text", "code": "code", "account": "text"}


def attr_fields(m: SyMajorCode) -> list:
    out = []
    for i in range(1, 6):
        name = getattr(m, f"attr{i}_name")
        if not name:
            continue
        t = ATTR_TYPE.get(getattr(m, f"attr{i}_type") or "text", "text")
        kw = {"major": getattr(m, f"attr{i}_ref")} if t == "code" else {}
        out.append(F(f"attr{i}", name, t, **kw))
    return out


def _attr_to_db(field_type: str, v):
    if v in (None, ""):
        return None
    if field_type == "check":
        return "1" if str(v).lower() in ("1", "true", "y") or v is True else "0"
    return str(v)


def _attr_from_db(field_type: str, v):
    if field_type == "check":
        return v == "1"
    return v


def minor_in_use(s, minor_cd: str) -> str | None:
    """코드값(char(7)) 칸 가운데 이 소분류를 쓰는 테이블 이름. 코드 표 자신은 뺀다."""
    for t in Base.metadata.sorted_tables:
        if t.name in ("sy_minor_code", "sy_major_code"):
            continue
        for c in t.columns:
            if isinstance(c.type, CHAR) and c.type.length == 7:
                if s.scalar(select(func.count()).select_from(t).where(c == minor_cd)):
                    return t.name
    return None


@screen("FrmWSYMinorCode")
class MinorCodeScreen(Screen):
    name = "사용자정의코드등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]  # 문서(대분류) 자체를 새로 만들거나 지우지 않는다(5.28절 화면이 한다)
    layout = Layout(left=["major"], left_width=320)
    change_log = ChangeLog(tables=["sy_minor_code"], key="major_cd", match="prefix")
    # 코드값등록화면: 메뉴의 모듈별 항목((전사)·(인사) …)이 고정 조건으로 넣는다(규격 2.6절). 비우거나 "전체"면 모두
    menu_variant_cond = "reg_program_variant"
    cond = [F("major_name", "대분류명"), F("include_unused", "미사용내역포함", "check"),
            F("reg_program_variant", "코드값등록화면", "select",
              options=[{"value": v, "label": v} for v in MINOR_CODE_VARIANTS])]
    head = Head(key=["major_cd"], fields=[
        F("major_cd", "대분류코드", hidden=True),
        F("major_name", "대분류명", readonly=True),
        F("is_fixed", "콤보고정", "check", readonly=True),
        F("is_system", "시스템", "check", readonly=True),
    ])
    sheets = [
        Sheet(id="major", label="대분류", key=["major_cd"], columns=MAJOR_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="minor", label="소분류", key=["minor_cd"], columns=MINOR_COLS),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            q = select(SyMajorCode).order_by(SyMajorCode.major_cd)
            variant = cond.get("reg_program_variant")
            if variant and variant != "전체":
                q = q.where(SyMajorCode.reg_program_variant == variant)
            name = (cond.get("major_name") or "").strip()
            if name:
                # 제품의 조건 견본 `%자재조달구분%`: %가 있으면 그대로, 없으면 포함
                q = q.where(SyMajorCode.major_name.like(name if "%" in name else f"%{name}%"))
            rows = [{f.name: getattr(m, f.name) for f in MAJOR_COLS} for m in s.scalars(q)]
            return {"head": None, "sheets": {"major": {"rows": rows}}}
        m = s.get(SyMajorCode, str(key.get("major_cd")))
        if m is None:
            raise NotFound("대분류가 없습니다.")
        extra = attr_fields(m)
        q = select(SyMinorCode).where(SyMinorCode.major_cd == m.major_cd).order_by(SyMinorCode.sort_order, SyMinorCode.minor_cd)
        if not cond.get("include_unused"):
            q = q.where(SyMinorCode.use_yn == True)  # noqa: E712
        rows = []
        for mn in s.scalars(q):
            r = {f.name: getattr(mn, f.name) for f in MINOR_COLS}
            for f in extra:
                r[f.name] = _attr_from_db(f.type, getattr(mn, f.name))
            rows.append(r)
        head = {"major_cd": m.major_cd, "major_name": m.major_name, "is_fixed": m.is_fixed, "is_system": m.is_system}
        return {"head": head, "sheets": {"minor": {"columns": MINOR_COLS + extra, "rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        m = s.get(SyMajorCode, str((head or {}).get("major_cd") or ""))
        if m is None:
            raise NotFound("왼쪽에서 대분류를 고르십시오.")
        rows = sheets.get("minor", [])
        if not any(r.get("_state") in ("A", "U", "D") for r in rows):
            return {"key": {"major_cd": m.major_cd}, "message": "바뀐 내용이 없습니다."}
        if m.is_system:
            raise Conflict(f"시스템 대분류({m.major_name})는 이 화면에서 고칠 수 없습니다. 코드관리(개발자)에서 고칩니다.")
        extra = attr_fields(m)
        errs = Errors()
        names = {mn.minor_name: mn.minor_cd for mn in s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == m.major_cd))}
        for i, r in enumerate(rows):
            st = r.get("_state")
            if m.is_fixed and st in ("A", "D"):
                errs.add("minor", i, "minor_cd", f"콤보고정 대분류({m.major_name})는 소분류를 추가·삭제할 수 없습니다.")
            if st in ("A", "U") and r.get("minor_name"):
                other = names.get(r["minor_name"])
                if other and other != r.get("minor_cd"):
                    errs.add("minor", i, "minor_name", f"같은 이름의 소분류가 있습니다({other}).")
        errs.raise_if_any()
        last = s.scalar(select(func.max(SyMinorCode.minor_cd)).where(SyMinorCode.major_cd == m.major_cd))
        serial = int(last[4:]) if last else 0
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st == "A":
                serial += 1
                if serial > 999:
                    raise Conflict("소분류는 999개까지입니다.")
                mn = SyMinorCode(minor_cd=f"{m.major_cd}{serial:03d}", major_cd=m.major_cd)
                s.add(mn)
            elif st in ("U", "D"):
                mn = s.get(SyMinorCode, str(r.get("minor_cd")))
                if mn is None or mn.major_cd != m.major_cd:
                    errs.add("minor", i, "minor_cd", "이미 지워졌거나 없는 소분류입니다. 다시 조회하십시오.")
                    continue
                if st == "D":
                    used = minor_in_use(s, mn.minor_cd)
                    if used:
                        raise Conflict(f"{mn.minor_name}({mn.minor_cd})은(는) {used}에서 쓰고 있어 지울 수 없습니다. 사용여부를 끄십시오.")
                    s.delete(mn)
                    continue
            else:
                continue
            fixed_only = m.is_fixed and st == "U"
            for f in MINOR_COLS:
                if f.readonly or f.name not in r:
                    continue
                if fixed_only and f.name not in ("minor_name", "sort_order", "dict_name"):
                    continue
                setattr(mn, f.name, r[f.name])
            if not fixed_only:
                for f in extra:
                    if f.name in r:
                        setattr(mn, f.name, _attr_to_db(f.type, r[f.name]))
            if mn.use_yn is None:
                mn.use_yn = True
        errs.raise_if_any()
        s.flush()
        codes.invalidate()
        return {"key": {"major_cd": m.major_cd}, "message": "저장했습니다."}
