"""전표조회 (ERP 05 5.17절) — 프로세스 메뉴 `ACS-001` [회계] 전표.

- 조회조건: 회계단위*, 전표관리단위, 회계일*(기간), 전표유형, 기표부서, 기표자, 승인여부(전체·미승인·승인), 전자결재진행상태(세 값),
  계정과목, 거래처, 프로젝트, 전표번호. 계정과목·거래처·프로젝트는 그 값을 가진 행이 하나라도 있는 전표다. [자체]
- 시트: 전표번호, 회계전표번호, 회계일, 전표유형, 기표부서, 기표자, 차변합계, 대변합계, 적요(첫 행), 승인여부, 승인자, 승인일,
  전자결재진행상태, 원천화면, 원천번호. 첫 행 합계(규격의 합계 행).
- 전자결재진행상태: `appr_status` → `전자결재진행전`·`전자결재진행중`·`전자결재진행완료`(4.3절). 결재연동이 아닌 유형은 빈칸.
- Jump [전표입력](행 두 번 누름도). [승인재시도]: 결재완료 통지 뒤 승인에 실패한(확정실패) 전표의 승인을 다시 돌리고 IF-GW-04를
  회신 순번을 하나 올려 다시 보낸다(01 7.9절 `reconfirm`). 승인 버튼이라 Action권한 `AC.SLIP.APPROVE`를 건다. [자체]
"""

from __future__ import annotations

from sqlalchemy import exists, select

from plant_common.codes import code
from plant_common.errors import Conflict, Invalid
from plant_common.screen import Action, F, Jump, Option, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from .. import slip_services as ss
from ..models import AcSlip, AcSlipRow, AcSlipType

APPR_DISP = ["전자결재진행전", "전자결재진행중", "전자결재진행완료"]

COLS = [
    F("slip_seq", "전표", "int", hidden=True),
    F("slip_no", "전표번호", readonly=True, width=110),
    F("acct_slip_no", "회계전표번호", readonly=True, width=110),
    F("acct_date", "회계일", "date", readonly=True),
    F("slip_type_seq", "전표유형", "help", help="ac_slip_type", readonly=True),
    F("dept_seq", "기표부서", "help", help="dept", readonly=True),
    F("emp_seq", "기표자", "help", help="emp", readonly=True),
    F("dr_total", "차변합계", "amount", amount=True, readonly=True),
    F("cr_total", "대변합계", "amount", amount=True, readonly=True),
    F("summary", "적요", readonly=True, width=220),
    F("is_approved", "승인여부", "check", readonly=True),
    F("approved_by_nm", "승인자", readonly=True),
    F("approved_at", "승인일", "datetime", readonly=True),
    F("appr_disp", "전자결재진행상태", readonly=True),
    F("origin_program", "원천화면", readonly=True),
    F("origin_no", "원천번호", readonly=True),
]


def slip_list_query(cond: dict):
    """전표조회·전표승인이 같이 쓰는 조건 → select. 기간·회계단위는 화면이 필수로 받는다."""
    q = select(AcSlip).where(AcSlip.acc_unit_seq == cond["acc_unit_seq"])
    if cond.get("acct_date_from"):
        q = q.where(AcSlip.acct_date >= cond["acct_date_from"])
    if cond.get("acct_date_to"):
        q = q.where(AcSlip.acct_date <= cond["acct_date_to"])
    for f in ("slip_unit_seq", "slip_type_seq", "dept_seq", "emp_seq"):
        if cond.get(f):
            q = q.where(getattr(AcSlip, f) == cond[f])
    if cond.get("approved") == "Y":
        q = q.where(AcSlip.is_approved == True)  # noqa: E712
    elif cond.get("approved") == "N":
        q = q.where(AcSlip.is_approved == False)  # noqa: E712
    for f in ("acct_seq", "cust_seq", "pjt_seq"):
        if cond.get(f):
            q = q.where(exists().where(AcSlipRow.slip_seq == AcSlip.slip_seq, getattr(AcSlipRow, f) == cond[f]))
    if cond.get("slip_no"):
        q = q.where(AcSlip.slip_no.contains(cond["slip_no"].strip()))
    return q.order_by(AcSlip.acct_date, AcSlip.slip_no)


def slip_line(s, slip: AcSlip, t: AcSlipType) -> dict:
    first = s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == slip.slip_seq).order_by(AcSlipRow.serl)).first()
    return {"slip_seq": slip.slip_seq, "slip_no": slip.slip_no, "acct_slip_no": slip.acct_slip_no, "acct_date": slip.acct_date,
            "slip_type_seq": slip.slip_type_seq, "dept_seq": slip.dept_seq, "emp_seq": slip.emp_seq,
            "dr_total": int(slip.dr_total or 0), "cr_total": int(slip.cr_total or 0), "summary": first.summary if first else None,
            "is_approved": bool(slip.is_approved), "approved_by_nm": ss.user_name(s, slip.approved_by),
            "approved_at": slip.approved_at, "appr_disp": ss.appr_display(slip, t), "need_appr": bool(t.need_appr),
            "origin_program": t.origin_program, "origin_no": ss.origin_no(s, slip.origin_kind, slip.origin_seq)}


def fill_names(s, rows: list[dict]) -> None:
    for f, kind in (("slip_type_seq", "ac_slip_type"), ("dept_seq", "dept"), ("emp_seq", "emp")):
        fill_help(s, rows, f, kind)


@screen("FrmWACSlipList")
class SlipListScreen(Screen):
    name = "전표조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("acct_date_from", "회계일", "date", required=True, default="today"),
        F("acct_date_to", "회계일(까지)", "date", required=True, default="today"),
        F("slip_type_seq", "전표유형", "help", help="ac_slip_type"),
        F("approved", "승인여부", "select", default="", options=[Option(value="", label="전체"), Option(value="N", label="미승인"),
                                                               Option(value="Y", label="승인")]),
        F("appr_disp", "전자결재진행상태", "select", options=[Option(value=v, label=v) for v in APPR_DISP]),
    ]
    cond_more = [
        F("slip_unit_seq", "전표관리단위", "help", help="ac_slip_unit", help_ctx=["acc_unit_seq"]),
        F("dept_seq", "기표부서", "help", help="dept"),
        F("emp_seq", "기표자", "help", help="emp"),
        F("acct_seq", "계정과목", "help", help="account"),
        F("cust_seq", "거래처", "help", help="cust"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("slip_no", "전표번호"),
    ]
    actions = [Action(id="retry_approve", label="승인재시도", need="rw", scope="rows",
                      ask="고른 전표의 승인을 다시 실행하시겠습니까?", action_cd="AC.SLIP.APPROVE")]
    jumps = [Jump(id="to_slip", label="전표입력", target="FrmWACSlip", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="전표", key=["slip_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True, dblclick_jump="to_slip")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows = []
        for slip in s.scalars(slip_list_query(cond).limit(5000)):
            t = s.get(AcSlipType, slip.slip_type_seq)
            line = slip_line(s, slip, t)
            if cond.get("appr_disp") and line["appr_disp"] != cond["appr_disp"]:
                continue
            rows.append(line)
        fill_names(s, rows)
        total = {"slip_no": f"{len(rows)}건", "dr_total": sum(r["dr_total"] for r in rows),
                 "cr_total": sum(r["cr_total"] for r in rows)}
        return {"head": None, "sheets": {"sheet1": {"rows": rows, "total": total}}}

    def jump_to_slip(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("slip_seq"):
            raise Invalid("전표를 고르십시오.")
        return {"program_id": "FrmWACSlip", "key": {"slip_seq": int(rows[0]["slip_seq"])}}

    def action_retry_approve(self, ctx: ScreenContext, key, rows, params) -> dict:
        """5.17절 [승인재시도]: 확정실패 결재 연동 건의 확정(전표 승인)을 다시 돌린다."""
        from ...sy.appr import doc_cfg, reconfirm
        from ...sy.models import SyApprLink

        s = ctx.session
        if not rows:
            raise Invalid("전표를 고르십시오.")
        c = doc_cfg(s, ss.DOC_KIND)
        failed = code("1009", "확정실패", session=s)
        done, msgs = 0, []
        for r in rows:
            slip = s.get(AcSlip, int(r.get("slip_seq") or 0))
            if slip is None:
                raise Invalid("이미 지워진 전표입니다. 다시 조회하십시오.")
            link = s.scalars(select(SyApprLink).where(SyApprLink.doc_kind_seq == c.doc_kind_seq, SyApprLink.erp_doc_seq == slip.slip_seq)
                             .order_by(SyApprLink.appr_round.desc())).first()
            if link is None or link.link_status != failed:
                raise Conflict(f"전표 {slip.slip_no}는 결재 완료 뒤 승인에 실패한 전표가 아닙니다.")
            res = reconfirm(link.link_seq, ctx.user, session=s)
            if slip.is_approved:
                done += 1
            else:
                msgs.append(f"{slip.slip_no}: {res['message']}")
        msg = f"{done}건을 승인했습니다." + (" 승인하지 못한 전표 — " + "; ".join(msgs) if msgs else "")
        return {"message": msg}

