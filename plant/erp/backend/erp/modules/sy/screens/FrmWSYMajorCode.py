"""사용자정의코드분류등록 (ERP 01 5.28절) — 대분류를 시트 한 장으로 등록한다.

- 코드관리(5.27절)에서 열면 시스템 대분류가 보이지 않고, 코드관리(개발자)(5.37절)에서 열면(`include_system`) 모두 보인다.
  `include_system`은 개발자 화면을 열 수 있는 사람만 쓸 수 있다(서버가 `has_dev_access`로 막는다). 시스템 대분류의 수정도 같다.
- 대분류코드는 숫자 4자리이고 첫 자리는 모듈 대역(3.2절)을 따른다. 천 단위 끝 세 자리 500~599는 MES가 쓰는 번호라 받지 않는다.
- 시스템 대분류는 지울 수 없고(`is_system`은 이 화면이 바꾸지 않는다), 소분류가 있는 대분류와 다른 대분류의 추가열이 참조하는
  대분류도 지울 수 없다. 소분류는 사용자정의코드등록(5.26절)에서 지운다.
- 추가열: 이름을 주면 형식이 있어야 하고, 형식이 코드도움이면 참조 대분류(없는 번호 불가)가 있어야 한다.
- 저장하면 `plant_common.codes.invalidate()`를 불러 코드 캐시를 비운다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common import codes
from plant_common.errors import Conflict, Errors, Forbidden
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, apply, check_updated_at, screen

from ..config_services import MODULE_OPTIONS, VARIANTS, check_new_major_cd, has_dev_access
from ..models import SyMajorCode, SyMinorCode

ATTR_TYPES = [("check", "체크"), ("text", "텍스트"), ("number", "숫자"), ("code", "코드도움"), ("account", "계정과목")]

COLS = [
    F("major_cd", "대분류코드", required=True, key_edit=True, width=80),
    F("major_name", "대분류명", required=True, width=180),
    F("sort_order", "순서", "int", width=60),
    F("remark", "비고", width=180),
    F("dict_key", "사전", width=100),
    F("is_fixed", "콤보고정", "check", width=70),
    F("default_minor_cd", "기본콤보", "code", width=110),
    F("reg_program_variant", "코드값등록화면", "select", width=110,
      options=[{"value": v, "label": v} for v in VARIANTS]),
]
for _i in range(1, 6):
    COLS += [
        F(f"attr{_i}_name", f"추가열{_i} 이름", width=100),
        F(f"attr{_i}_type", f"추가열{_i} 형식", "select", width=90, options=[{"value": v, "label": n} for v, n in ATTR_TYPES]),
        F(f"attr{_i}_ref", f"추가열{_i} 참조", width=70),
    ]
COLS += [
    F("is_system", "시스템", "check", readonly=True, width=60),
    F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True),
]


@screen("FrmWSYMajorCode")
class MajorCodeScreen(Screen):
    name = "사용자정의코드분류등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]  # 대분류는 시트 행이 곧 문서라 머리 삭제 버튼은 없다
    cond = [F("major_name", "대분류명"), F("module", "모듈", "select", options=MODULE_OPTIONS),
            F("include_system", "시스템 대분류 포함", "check")]
    sheets = [Sheet(id="major", label="대분류", key=["major_cd"], columns=COLS)]
    change_log = ChangeLog(tables=["sy_major_code"], key="major_cd")

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        include_system = bool(cond.get("include_system"))
        if include_system and not has_dev_access(s, ctx.user):
            raise Forbidden("시스템 대분류는 코드관리(개발자)를 열 수 있는 사람만 봅니다.")
        q = select(SyMajorCode).order_by(SyMajorCode.major_cd)
        if not include_system:
            q = q.where(SyMajorCode.is_system == False)  # noqa: E712
        name = (cond.get("major_name") or "").strip()
        if name:
            q = q.where(SyMajorCode.major_name.like(name if "%" in name else f"%{name}%"))
        if cond.get("module"):
            q = q.where(SyMajorCode.major_cd.like(f"{cond['module']}%"))
        rows = [{c.name: getattr(m, c.name) for c in COLS} for m in s.scalars(q)]
        return {"head": None, "sheets": {"major": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        dev = has_dev_access(s, ctx.user)
        errs = Errors()
        touched = 0
        for i, r in enumerate(sheets.get("major", [])):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            touched += 1
            if st == "A":
                cd = str(r.get("major_cd") or "").strip()
                msg = check_new_major_cd(cd)
                if msg:
                    errs.add("major", i, "major_cd", msg)
                    continue
                if s.get(SyMajorCode, cd) is not None:
                    errs.add("major", i, "major_cd", f"대분류코드 {cd}가 이미 있습니다.")
                    continue
                m = SyMajorCode(major_cd=cd, is_system=False, is_fixed=False)
                apply(m, r, COLS, is_new=True)
                s.add(m)
                self._validate(s, m, i, errs)
                continue
            m = s.get(SyMajorCode, str(r.get("major_cd")))
            if m is None:
                errs.add("major", i, "major_cd", "이미 지워졌거나 없는 대분류입니다. 다시 조회하십시오.")
                continue
            if m.is_system and not dev:
                raise Forbidden(f"시스템 대분류({m.major_name})는 코드관리(개발자)를 열 수 있는 사람만 고칩니다.")
            if st == "D":
                self._check_delete(s, m)
                s.delete(m)
                continue
            check_updated_at(m, r.get("updated_at"))
            apply(m, r, COLS, is_new=False)
            self._validate(s, m, i, errs)
        errs.raise_if_any()
        s.flush()
        codes.invalidate()
        return {"key": None, "message": f"저장했습니다({touched}건)." if touched else "바뀐 내용이 없습니다."}

    def _check_delete(self, s, m: SyMajorCode) -> None:
        if m.is_system:
            raise Conflict(f"시스템 대분류({m.major_name})는 지울 수 없습니다.")
        if s.scalar(select(func.count()).select_from(SyMinorCode).where(SyMinorCode.major_cd == m.major_cd)):
            fixed = " 콤보고정 대분류는 소분류를 지울 수 없어 대분류도 지울 수 없습니다." if m.is_fixed else \
                " 사용자정의코드등록에서 소분류를 먼저 지우십시오."
            raise Conflict(f"{m.major_name}({m.major_cd})에 소분류가 있어 지울 수 없습니다.{fixed}")
        for o in s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd != m.major_cd)):
            for n in range(1, 6):
                if getattr(o, f"attr{n}_type") == "code" and getattr(o, f"attr{n}_ref") == m.major_cd:
                    raise Conflict(f"{o.major_name}({o.major_cd})의 추가열이 이 대분류를 참조해 지울 수 없습니다.")

    def _validate(self, s, m: SyMajorCode, i: int, errs: Errors) -> None:
        if m.reg_program_variant and m.reg_program_variant not in VARIANTS:
            errs.add("major", i, "reg_program_variant", "코드값등록화면은 " + "·".join(VARIANTS) + " 중 하나입니다.")
        for n in range(1, 6):
            name, typ, ref = (getattr(m, f"attr{n}_name"), getattr(m, f"attr{n}_type"), getattr(m, f"attr{n}_ref"))
            if not name:
                setattr(m, f"attr{n}_type", None)
                setattr(m, f"attr{n}_ref", None)
                continue
            if typ not in {v for v, _ in ATTR_TYPES}:
                errs.add("major", i, f"attr{n}_type", f"추가열{n}({name})의 형식을 고르십시오.")
            elif typ == "code":
                if not ref or s.get(SyMajorCode, ref) is None:
                    errs.add("major", i, f"attr{n}_ref", f"추가열{n}({name})은 코드도움이라 참조할 대분류(있는 번호)가 필요합니다.")
            elif ref:
                errs.add("major", i, f"attr{n}_ref", f"추가열{n}({name})의 참조는 형식이 코드도움일 때만 넣습니다.")
        if m.default_minor_cd:
            ok = m.default_minor_cd.startswith(m.major_cd) and s.get(SyMinorCode, m.default_minor_cd) is not None
            if not ok:
                errs.add("major", i, "default_minor_cd", "기본콤보는 이 대분류의 소분류여야 합니다.")

