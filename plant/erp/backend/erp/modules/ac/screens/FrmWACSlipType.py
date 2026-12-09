"""전표유형등록 (ERP 05 5.12절) — 프로세스 메뉴 `ACB-001` [회계] 기본정보.

머리 없이 시트 하나. 전표유형은 전표가 어느 업무에서 생겼는지와 그 전표에 걸 통제를 정한다. 자동전표 처리(`slip_services.build_draft`)와
전표 저장·승인·삭제가 이 표의 분개방법·통제 체크를 읽는다.

규칙
- (5.12절) 시스템이 쓰는 유형(`is_system`: 원천 화면이 05 밖인 유형)은 행을 지울 수 없고 이름만 바꿀 수 있다. 이름 말고 다른 칸이 달라지면 거절한다.
- 전표가 쓴 유형은 삭제할 수 없고 핵심 속성(전표유형종류·전표분개방법·결재연동·결산전표)을 바꿀 수 없다. 자동전표 설정이 달린 유형도 지울 수 없다. [자체]
- 전표유형 이름은 하나뿐이다. 원천화면은 비우거나 프로그램 ID(`sy_program`)여야 한다. [자체]
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ...sy.models import SyProgram
from .. import master_services as ms
from ..models import AcSlipType

COLS = [
    F("slip_type_seq", "전표유형", "int", hidden=True),
    F("slip_type_name", "전표유형", required=True, width=160),
    F("type_kind", "전표유형종류", "code", major="3002", required=True, width=90),
    F("journal_method", "전표분개방법", "code", major="3003", required=True, width=90),
    F("origin_program", "원천화면", width=140),
    F("ctl_no_amt_change", "계정금액 변경불가", "check", width=100),
    F("ctl_no_date_change", "회계일 변경불가", "check", width=90),
    F("auto_approve", "자동승인처리", "check", width=80),
    F("ctl_no_edit", "전표에서 변경불가", "check", width=100),
    F("ctl_no_delete", "전표에서 삭제불가", "check", width=100),
    F("need_appr", "결재연동", "check", width=70),
    F("is_close_slip", "결산전표(마감 예외)", "check", width=110),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("is_system", "시스템", "check", readonly=True, hidden=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
# 시스템 유형에서 이름 말고는 바꿀 수 없는 칸 / 전표가 쓴 유형에서 바꿀 수 없는 칸
SYSTEM_FROZEN = [f.name for f in COLS if f.name not in ("slip_type_seq", "slip_type_name", "is_system", "updated_at")]
USED_FROZEN = (("type_kind", "전표유형종류"), ("journal_method", "전표분개방법"), ("need_appr", "결재연동"), ("is_close_slip", "결산전표"))


@screen("FrmWACSlipType")
class SlipTypeScreen(Screen):
    name = "전표유형등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [F("type_kind", "전표유형종류", "code", major="3002"), F("slip_type_name", "전표유형명")]
    sheets = [Sheet(id="sheet1", label="전표유형", key=["slip_type_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["ac_slip_type"], key="slip_type_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = select(AcSlipType).order_by(AcSlipType.slip_type_seq)
        if cond.get("type_kind"):
            q = q.where(AcSlipType.type_kind == cond["type_kind"])
        if (cond.get("slip_type_name") or "").strip():
            q = q.where(AcSlipType.slip_type_name.contains(cond["slip_type_name"].strip()))
        rows = [{f.name: getattr(t, f.name) for f in COLS} for t in ctx.session.scalars(q)]
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        names = {t.slip_type_name: t.slip_type_seq for t in s.scalars(select(AcSlipType))}

        def validate(row: dict, i: int, errs: Errors) -> None:
            nm = (row.get("slip_type_name") or "").strip()
            me = row.get("slip_type_seq") or -(i + 1)
            if names.get(nm) not in (None, me):
                errs.add("sheet1", i, "slip_type_name", f"같은 이름의 전표유형이 있습니다: {nm}")
            names[nm] = me
            prog = (row.get("origin_program") or "").strip()
            if prog and s.scalars(select(SyProgram).where(SyProgram.program_id == prog)).first() is None:
                errs.add("sheet1", i, "origin_program", f"프로그램 {prog}이(가) 없습니다.")
            if row.get("_state") != "U":
                return
            t = s.get(AcSlipType, row.get("slip_type_seq"))
            if t is None:
                return
            if t.is_system:
                for f in SYSTEM_FROZEN:
                    if not ms.same(row.get(f), getattr(t, f)):
                        label = next(c.label for c in COLS if c.name == f)
                        errs.add("sheet1", i, f, f"시스템 전표유형 {t.slip_type_name}은(는) 이름만 바꿀 수 있습니다({label}).")
            elif ms.slip_type_slip_used(s, t.slip_type_seq):
                for f, label in USED_FROZEN:
                    if not ms.same(row.get(f), getattr(t, f)):
                        errs.add("sheet1", i, f, f"전표에 쓰인 유형은 {label}을(를) 바꿀 수 없습니다. 사용여부만 끌 수 있습니다.")

        def before_delete(t: AcSlipType, i: int) -> None:
            if t.is_system:
                raise Conflict(f"시스템 전표유형 {t.slip_type_name}은(는) 지울 수 없습니다.")
            if ms.slip_type_slip_used(s, t.slip_type_seq):
                raise Conflict(f"전표유형 {t.slip_type_name}은(는) 전표에 쓰여 지울 수 없습니다. 사용여부를 끄십시오.")
            use = ms.slip_type_setting_use(s, t.slip_type_seq)
            if use:
                raise Conflict(f"전표유형 {t.slip_type_name}은(는) {use}이라 지울 수 없습니다. 설정을 먼저 지우십시오.")

        def after_apply(t: AcSlipType, row: dict, i: int) -> None:
            if row.get("_state") == "A":
                t.is_system = False
            for f in ("use_yn",):
                if getattr(t, f) is None:
                    setattr(t, f, True)
            t.origin_program = (t.origin_program or "").strip() or None

        saved = save_rows(s, AcSlipType, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["slip_type_seq"],
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
