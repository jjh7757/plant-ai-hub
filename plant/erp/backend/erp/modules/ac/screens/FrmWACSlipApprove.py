"""전표승인 (ERP 05 5.18절) — 프로세스 메뉴 `ACS-001` [회계] 전표.

- 조회조건: 회계단위*, 회계일*(기간), 전표유형, 기표부서, 기표자, 승인여부(기본 미승인).
- 시트: 선택, 승인, 전표번호, 회계일, 전표유형, 기표부서, 기표자, 차변합계, 적요, 결재연동, 전자결재진행상태.
- 아래: 승인일(기본: 회계일), [승인처리] [승인취소]. 승인일은 버튼을 누를 때 묻는다(비우면 전표마다 그 회계일). 설계서는 승인일을
  필수(*)로 적었으나 "기본: 회계일"이 전표마다 달라 한 칸에 기본값을 둘 수 없어 비울 수 있게 했다. [자체]
- 규칙: ① 결재연동 유형의 전표는 고를 수 없다(서버가 거절한다. 결재 완료로만 승인). ② 승인일이 아니라 회계일로 회계전표번호를
  매긴다. ③ 승인취소는 전표승인 월마감 전, 결재로 승인되지 않은 전표만. 취소하면 회계전표번호를 비우고 다시 쓰지 않는다.
- 버튼은 Action권한 `AC.SLIP.APPROVE`(8절). 고른 행 가운데 하나라도 실패하면 아무것도 승인하지 않는다(트랜잭션 하나). [자체]
- `선택` 칸: 화면 틀이 보내는 고른 행 가운데 `선택`이 켜진 행이 있으면 그 행들만, 없으면 보낸 행 전부를 처리한다.
"""

from __future__ import annotations

from plant_common.errors import AppError, Conflict, Invalid
from plant_common.screen import Action, F, Option, Screen, ScreenContext, Sheet, screen

from .. import slip_services as ss
from ..models import AcSlip, AcSlipType
from .FrmWACSlipList import fill_names, slip_line, slip_list_query

COLS = [
    F("sel", "선택", "check", width=40),
    F("slip_seq", "전표", "int", hidden=True, readonly=True),
    F("is_approved", "승인", "check", readonly=True, width=40),
    F("slip_no", "전표번호", readonly=True, width=110),
    F("acct_date", "회계일", "date", readonly=True),
    F("slip_type_seq", "전표유형", "help", help="ac_slip_type", readonly=True),
    F("dept_seq", "기표부서", "help", help="dept", readonly=True),
    F("emp_seq", "기표자", "help", help="emp", readonly=True),
    F("dr_total", "차변합계", "amount", amount=True, readonly=True),
    F("summary", "적요", readonly=True, width=220),
    F("need_appr", "결재연동", "check", readonly=True, width=50),
    F("appr_disp", "전자결재진행상태", readonly=True),
]


@screen("FrmWACSlipApprove")
class SlipApproveScreen(Screen):
    name = "전표승인"
    kind = "처리"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("acct_date_from", "회계일", "date", required=True, default="today"),
        F("acct_date_to", "회계일(까지)", "date", required=True, default="today"),
        F("slip_type_seq", "전표유형", "help", help="ac_slip_type"),
        F("dept_seq", "기표부서", "help", help="dept"),
        F("emp_seq", "기표자", "help", help="emp"),
        F("approved", "승인여부", "select", default="N", options=[Option(value="", label="전체"), Option(value="N", label="미승인"),
                                                                Option(value="Y", label="승인")]),
    ]
    actions = [
        Action(id="approve", label="승인처리", need="rw", scope="rows", ask="고른 전표를 승인하시겠습니까?",
               params=[F("approve_date", "승인일", "date")], action_cd="AC.SLIP.APPROVE"),
        Action(id="cancel", label="승인취소", need="rw", scope="rows", ask="고른 전표의 승인을 취소하시겠습니까?",
               action_cd="AC.SLIP.APPROVE"),
    ]
    sheets = [Sheet(id="sheet1", label="전표", key=["slip_seq"], columns=COLS, editable=True, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows = []
        for slip in s.scalars(slip_list_query(cond).limit(5000)):
            line = slip_line(s, slip, s.get(AcSlipType, slip.slip_type_seq))
            line["sel"] = False
            rows.append(line)
        fill_names(s, rows)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def _targets(self, ctx: ScreenContext, rows: list[dict]) -> list[AcSlip]:
        picked = [r for r in rows if r.get("sel") in (True, 1, "1", "true")] or list(rows)
        if not picked:
            raise Invalid("처리할 전표를 고르십시오.")
        out = []
        for r in picked:
            slip = ctx.session.get(AcSlip, int(r.get("slip_seq") or 0))
            if slip is None:
                raise Invalid("이미 지워진 전표입니다. 다시 조회하십시오.")
            out.append(slip)
        return out

    def action_approve(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        sup = ss.is_super(s, ctx.user)
        slips = self._targets(ctx, rows)
        for slip in slips:
            try:
                ss.approve(s, slip, ss.slip_type_of(s, slip), user_seq=ctx.user.user_seq, approve_date=params.get("approve_date"),
                           by_appr=False, super_user=sup, user=ctx.user)
            except AppError as e:
                raise Conflict(f"전표 {slip.slip_no}: {e.message}") from e
        return {"message": f"{len(slips)}건을 승인했습니다."}

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        sup = ss.is_super(s, ctx.user)
        slips = self._targets(ctx, rows)
        for slip in slips:
            try:
                ss.cancel_approval(s, slip, ss.slip_type_of(s, slip), user_seq=ctx.user.user_seq, super_user=sup)
            except AppError as e:
                raise Conflict(f"전표 {slip.slip_no}: {e.message}") from e
        return {"message": f"{len(slips)}건의 승인을 취소했습니다."}
