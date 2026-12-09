"""프로젝트예산확정처리 (ERP 02 5.4절 S29, 4.4절, 8.2절, 9절) — 처리 화면. 확정 상태를 확인하고 확정·확정취소를 한다.

- 왼쪽 시트: 프로젝트마다 최종 차수의 실행예산(확정 체크, 확정일, 확정자, 작성일, 프로젝트, 차수, 차수생성사유, 결재상태, 신청금액합계). 행을 고르면(더블클릭) 오른쪽에
  그 차수의 프로젝트와 예산과목 시트가 나온다. [차수조회]는 그 프로젝트의 차수 목록이다.
- [확정]은 확정권한(`프로젝트실행예산`)이 있는 사람만 하고(`check_confirm`), 실행예산이 결재 문서(`PjtBudget`)로 전자결재문서설정에 `사용` 행으로 연결돼 있으면 막힌다
  (409 "전자결재가 끝나야 확정됩니다" — 확정은 결재완료로만 일어난다). 결재를 쓰지 않는 설정에서만 이 화면이 확정한다.
- [확정취소]: 확정취소 권한이 있는 사람만, 그 차수가 **최종 차수**이고 뒤 단계(진행률 매출)에 쓰이지 않았을 때만. 결재완료 문서는 01의 결재 연동(`appr.cancel_confirmed`)이
  상신 회차와 IF-GW-04 회신까지 하고, 풀리면 상신전으로 돌아가 고친 뒤 다시 상신한다.
- 고른 행마다 따로 처리한다. 걸린 행이 있어도 나머지는 처리하고, 모두 못 하면 409로 사유를 돌려준다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.screen import Action, F, Head, Layout, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help

from ...sy import appr
from ...sy.services import check_confirm
from .. import budget_services as bs
from .. import project_services as ps
from ..models import PjBudget, PjProject

COND = [
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("type_seq", "프로젝트유형", "help", help="pj_type"),
    F("pjt_seq", "프로젝트", "help", help="pjt"),
    F("pjt_no", "프로젝트번호"),
]
LIST_COLS = [
    F("budget_seq", "실행예산", "int", hidden=True),
    F("is_confirmed", "확정", "check", readonly=True, width=50),
    F("confirmed_at", "확정일", "datetime", readonly=True, width=140),
    F("confirmed_by_nm", "확정자", readonly=True, width=90),
    F("write_date", "작성일", "date", readonly=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=180),
    F("pjt_no", "프로젝트번호", readonly=True, width=140, hidden=True),
    F("rev", "차수", "int", readonly=True, width=50),
    F("rev_reason", "차수생성사유", readonly=True, width=160),
    F("appr_status", "결재상태", "code", major="1008", readonly=True, width=80),
    F("total_amt", "신청금액합계", "amount", readonly=True, amount=True, width=120),
]
HEAD = [
    F("budget_seq", "실행예산", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True),
    F("pjt_no", "프로젝트번호", readonly=True),
]
ROW_COLS = [
    F("budget_seq", "실행예산", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("upper_class", "상위예산분류", readonly=True, width=110),
    F("budget_acct_seq", "예산과목", "help", help="pj_budget_subject", readonly=True, width=140),
    F("req_amt", "예산신청금액", "amount", readonly=True, amount=True, width=130),
    F("note", "비고", readonly=True, width=220),
]


@screen("FrmWPJBudgetConfirm")
class BudgetConfirmScreen(Screen):
    name = "프로젝트예산확정처리"
    kind = "처리"
    cond = COND
    head = Head(key=["budget_seq"], fields=HEAD)
    layout = Layout(left=["list"], left_width=560)
    actions = [
        Action(id="confirm", label="확정", need="rw", scope="rows", ask="고른 실행예산을 확정하시겠습니까?"),
        Action(id="unconfirm", label="확정취소", need="rw", scope="rows", ask="고른 실행예산의 확정을 취소하시겠습니까?",
               params=[F("reason", "확정취소 사유")]),
        Action(id="rev_list", label="차수조회", need="read", scope="doc"),
    ]
    sheets = [Sheet(id="list", label="실행예산", key=["budget_seq"], columns=LIST_COLS, editable=False, row_add=False, row_delete=False,
                    select_query=True),
              Sheet(id="rows", label="예산과목", key=["budget_seq", "serl"], columns=ROW_COLS, editable=False, row_add=False, row_delete=False)]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("budget_seq"):
            b = s.get(PjBudget, int(key["budget_seq"]))
            if b is None:
                raise NotFound("실행예산이 없습니다. 다시 조회하십시오.")
            p = ps.get_current(s, b.pjt_seq, ctx.user)
            head = {"budget_seq": b.budget_seq, "pjt_seq": p.pjt_seq, "pjt_no": p.pjt_no}
            fill_help(s, [head], "pjt_seq", "pjt")
            rows = [{c.name: getattr(r, c.name, None) for c in ROW_COLS} for r in bs.rows_of(s, b.budget_seq)]
            names = bs.acct_names(s)
            for r in rows:
                r["upper_class"] = names.get(r["budget_acct_seq"], (None, None))[0]
            fill_help(s, rows, "budget_acct_seq", "pj_budget_acct")
            return {"head": head, "sheets": {"rows": {"rows": rows}}}
        q = (select(PjBudget, PjProject).join(PjProject, (PjProject.pjt_seq == PjBudget.pjt_seq) & (PjProject.is_current == True))  # noqa: E712
             .where(PjBudget.is_current == True).order_by(PjProject.pjt_no))  # noqa: E712
        for field, col in (("biz_unit_seq", PjProject.biz_unit_seq), ("type_seq", PjProject.type_seq), ("pjt_seq", PjProject.pjt_seq)):
            if cond.get(field):
                q = q.where(col == int(cond[field]))
        if cond.get("pjt_no"):
            q = q.where(PjProject.pjt_no.like(cond["pjt_no"].strip().replace("%", "") + "%"))
        vis = ps.visible_filter(s, ctx.user)
        if vis is not None:
            q = q.where(vis)
        rows = []
        for b, p in s.execute(q):
            r = {c.name: getattr(b, c.name, None) for c in LIST_COLS}
            r["pjt_no"] = p.pjt_no
            r["confirmed_by_nm"] = bs.user_label(s, b.confirmed_by)
            rows.append(r)
        fill_help(s, rows, "pjt_seq", "pjt")
        return {"head": None, "sheets": {"list": {"rows": rows}, "rows": {"rows": []}}}

    # ------------------------------------------------------------ 처리
    def _targets(self, ctx: ScreenContext, rows: list[dict]) -> list[PjBudget]:
        if not rows:
            raise Invalid("처리할 실행예산을 고르십시오.")
        out = []
        for r in rows:
            b = ctx.session.get(PjBudget, int(r["budget_seq"])) if r.get("budget_seq") else None
            if b is None:
                raise NotFound("실행예산이 없습니다. 다시 조회하십시오.")
            ps.get_current(ctx.session, b.pjt_seq, ctx.user)  # 프로젝트 데이터 권한(8.3절)
            out.append(b)
        return out

    def action_confirm(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        check_confirm(bs.CONFIRM_TARGET, ctx.user, session=s)  # 확정권한. 결재 연동 문서면 여기서 409
        done, failed = [], []
        for b in self._targets(ctx, rows):
            try:
                bs.confirm_budget(s, b.budget_seq, ctx.user.user_seq)
                done.append({"budget_no": b.budget_no, "rev": b.rev})
            except Conflict as e:
                failed.append({"budget_no": b.budget_no, "rev": b.rev, "reasons": [e.message]})
        return _result("확정", done, failed)

    def action_unconfirm(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        check_confirm(bs.CONFIRM_TARGET, ctx.user, cancel=True, session=s)
        reason = (params.get("reason") or "").strip() or "확정취소"
        done, failed = [], []
        for b in self._targets(ctx, rows):
            try:
                if not b.is_confirmed:
                    raise Conflict(f"확정되지 않은 실행예산입니다(차수 {b.rev}).")
                if code_name(b.appr_status) == "결재완료":  # 결재 연동 건: 01이 상신 회차·IF-GW-04 회신까지 한다
                    appr.cancel_confirmed(bs.APPR_DOC, b.budget_seq, ctx.user, reason, has_next=bs.used_by_progress_sales(s, b.budget_seq),
                                          session=s)
                else:
                    bs.cancel_confirm(s, b.budget_seq, ctx.user.user_seq)
                done.append({"budget_no": b.budget_no, "rev": b.rev})
            except Conflict as e:
                failed.append({"budget_no": b.budget_no, "rev": b.rev, "reasons": [e.message]})
        return _result("확정취소", done, failed)

    def action_rev_list(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        seq = (key or {}).get("budget_seq") or (rows[0].get("budget_seq") if rows else None)
        b = s.get(PjBudget, int(seq)) if seq else None
        if b is None:
            raise Invalid("실행예산을 먼저 고르십시오.")
        ps.get_current(s, b.pjt_seq, ctx.user)
        revs = [{"budget_seq": x.budget_seq, "rev": x.rev, "budget_no": x.budget_no, "write_date": x.write_date, "rev_reason": x.rev_reason,
                 "total_amt": x.total_amt if ctx.auth.can_amount else None, "is_confirmed": bool(x.is_confirmed),
                 "is_current": bool(x.is_current), "appr_status": code_name(x.appr_status)} for x in bs.budgets_of(s, b.pjt_seq)]
        return {"message": f"차수 {len(revs)}개", "result": {"revs": revs}}


def _result(what: str, done: list[dict], failed: list[dict]) -> dict:
    text = " / ".join(f"{f['budget_no']}(차수 {f['rev']}): {' '.join(f['reasons'])}" for f in failed)
    if failed and not done:
        raise Conflict(f"{what}하지 못했습니다. {text}")
    msg = f"{len(done)}건을 {what}했습니다."
    if failed:
        msg += f" {len(failed)}건은 {what}하지 못했습니다. {text}"
    return {"message": msg, "result": {"done": done, "failed": failed}}
