"""05-02 ITP관리 (MES 05 5.10절, 6.2절 `qi_itp`·`qi_itp_act`·`qi_itp_rev`·`qi_itp_point_run`, 7.1·7.2절, 8.1~8.3절).

- 처리 화면. 왼쪽 시트 `itps` = 생산계획(ITP가 있으면 ITP) 목록, 오른쪽 = 머리(ITP 한 건, 키 `plan_seq` — 생산계획 하나에 ITP 하나) + 탭 [활동]·[개정 이력]·[포인트 실행].
  ☐ITP 없는 생산계획이면 작업지시가 있는데 ITP가 없는 생산계획을 보이고, 그 행을 고른 뒤 [저장]하면 ITP를 만든다(= [신규(생산계획에서)]).
  [신규]로 빈 머리에 생산계획번호·템플릿코드를 넣고 [저장]해도 같다. 템플릿코드를 비우면 공정흐름유형의 유효 템플릿, 없으면 [기본값 채우기].
- 규칙은 `itp_services`(머리말). 저장·템플릿 적용·검토 요청·외부 검토·승인 대리 기록·개정은 `QI.ITP.EDIT`, 승인·반려는 `QI.ITP.APPROVE`(작성자 아님).
- 서명본(공인검사원 검토·발주처 승인): 첨부파일관리 탭(`attach_source` = `qi_itp`)에 올린 뒤 [공인검사원 검토 기록]·[발주처 승인 기록]을 누른다.
  머리의 `attach_group_seq`는 지금 단계의 서명본 묶음이다(공인검사원검토까지는 `ai_attach_group_seq`, 발주처승인대기·확정 뒤는 `owner_attach_group_seq`, 정함).
- 조회조건 숨은 칸 `tpl_cd`: 05-01 Jump [ITP관리]가 템플릿코드로 연다.
"""

from __future__ import annotations

import json

from sqlalchemy import select

from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....lookups import fill_help
from ...md.models import MdItem, MdRouting
from ...sy.services import code
from ...wo.models import WoPlan
from .. import itp_services as its
from ..common import actor_of_screen, nm, user_name
from ..models import QiItp, QiItpTpl
from ._common import plant_cond, require_func
from ._flow_common import cond_plant, need_grade, write_plant

PID = "05-02"

HEAD_FIELDS = [
    F("plan_seq", "생산계획", "int", hidden=True),
    F("itp_seq", "ITP", "int", hidden=True),
    F("itp_no", "ITP번호", readonly=True),
    F("erp_plan_no", "생산계획번호", required=True, key_edit=True),
    F("item_no", "품번", readonly=True),
    F("item_name", "품명", readonly=True, width=2),
    F("routing_cd", "공정흐름", readonly=True),
    F("pjt_no", "프로젝트", readonly=True),
    F("unit_name", "호기품명", readonly=True, width=2),
    F("cust_name", "매출처명", readonly=True),
    F("drawing_no", "도면번호", readonly=True),
    F("plan_grade", "생산계획 등급", "code", major="1511", readonly=True),
    F("tpl_cd", "템플릿", key_edit=True),
    F("tpl_rev", "템플릿 Rev", "int", readonly=True),
    F("rev_no", "Rev", "int", readonly=True),
    F("status", "상태", "code", major="5501", readonly=True),
    F("int_approved_by_nm", "내부 승인자", readonly=True),
    F("int_approved_at", "내부 승인일", "datetime", readonly=True),
    F("ai_review_by_nm", "공인검사원 검토자", readonly=True),
    F("ai_review_at", "검토일", "date", readonly=True),
    F("ai_review_note", "검토 의견", "textarea", readonly=True, width=3),
    F("owner_approved_by_nm", "발주처 승인자", readonly=True),
    F("owner_approved_at", "발주처 승인일", "date", readonly=True),
    F("sec_grade", "등급", "code", major="1511"),
    F("remark", "비고", width=3),
    F("attach_group_seq", "서명본", "int", hidden=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
LIST_COLS = [
    F("plan_seq", "생산계획", "int", hidden=True),
    F("itp_seq", "ITP", "int", hidden=True),
    F("itp_no", "ITP번호", readonly=True, width=140),
    F("erp_plan_no", "생산계획번호", readonly=True, width=110),
    F("item_name", "품명", readonly=True, width=150),
    F("status", "ITP 상태", "code", major="5501", readonly=True, width=90),
    F("rev_no", "Rev", "int", readonly=True, width=40),
]
ACT_COLS = [
    F("act_seq", "활동", "int", hidden=True),
    F("sort_no", "순서", "int", required=True, width=55),
    F("act_name", "활동 이름", required=True, width=160),
    F("act_kind", "활동종류", "code", major="5503", required=True, width=100),
    F("proc_cd", "공정", width=60),
    F("step_no", "공정 순서", "int", readonly=True, width=60),
    F("insp_item_seq", "검사항목", "help", help="qi_insp_item", width=130),
    F("std_ref", "기준·절차서", width=130),
    F("accept_text", "합격 기준", width=160),
    F("hydro_factor", "수압 계수", "price", width=70),
    F("hold_min", "최소 유지(분)", "int", width=80),
    F("record_form", "기록 양식", width=110),
    F("block_target", "막는대상", "code", major="5504", required=True, width=100),
    F("pt_self", "자체", "code", major="5502", width=55),
    F("pt_ai", "공인검사원", "code", major="5502", width=75),
    F("pt_owner", "발주처", "code", major="5502", width=55),
    F("remark", "비고", width=120),
    F("wo_nos_text", "작업지시", readonly=True, width=110),
    F("block_wo_nos_text", "막는 작업지시", readonly=True, width=110),
    F("pt_self_run", "진행(자체)", readonly=True, width=80),
    F("pt_ai_run", "진행(공인검사원)", readonly=True, width=90),
    F("pt_owner_run", "진행(발주처)", readonly=True, width=80),
]
REV_COLS = [
    F("rev_no", "Rev", "int", readonly=True, width=45),
    F("confirmed_at", "일자", "datetime", readonly=True, width=130),
    F("reason", "바뀐 점", readonly=True, width=200),
    F("changes_text", "바뀐 행", readonly=True, width=320),
    F("int_approved_by_nm", "승인자", readonly=True, width=90),
]
RUN_COLS = [
    F("run_seq", "실행", "int", hidden=True),
    F("act_no", "순서", "int", readonly=True, width=50),
    F("act_name", "활동", readonly=True, width=150),
    F("insp_party", "주체", "code", major="6032", readonly=True, width=80),
    F("point_kind", "구분", "code", major="5502", readonly=True, width=50),
    F("wo_no", "작업지시", readonly=True, width=110),
    F("block_wo_no", "막는 작업지시", readonly=True, width=110),
    F("status", "진행", "code", major="5505", readonly=True, width=70),
    F("req_no", "요청번호", readonly=True, width=120),
    F("notice_at", "통지 일시", "datetime", readonly=True, width=130),
    F("witness_at", "입회 일시", "datetime", readonly=True, width=130),
    F("insp_no", "연결 검사번호", readonly=True, width=120),
    F("waive_reason", "포기·면제 사유", readonly=True, width=160),
]


@screen(PID)
class ItpScreen(Screen):
    module = "qi"
    name = "ITP관리"
    kind = "처리"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [
        plant_cond(),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("erp_plan_no", "생산계획번호"),
        F("item_seq", "품목", "help", help="item"),
        F("status", "ITP 상태", "code", major="5501"),
        F("no_itp", "ITP 없는 생산계획", "check"),
        F("tpl_cd", "템플릿코드", hidden=True),
    ]
    layout = Layout(left=["itps"], left_width=430)
    head = Head(key=["plan_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="acts", label="활동", blocks=["acts"]), Tab(id="revs", label="개정 이력", blocks=["revs"]),
            Tab(id="runs", label="포인트 실행", blocks=["runs"])]
    sheets = [
        Sheet(id="itps", label="생산계획", key=["plan_seq"], columns=LIST_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="acts", label="활동", key=["act_seq"], columns=ACT_COLS),
        Sheet(id="revs", label="개정 이력", key=["rev_no"], columns=REV_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="runs", label="포인트 실행", key=["run_seq"], columns=RUN_COLS, editable=False, row_add=False, row_delete=False),
    ]
    attach = True
    attach_source = ("qi_itp", "itp_seq")
    actions = [
        Action(id="apply_tpl", label="템플릿 적용", scope="doc", action_cd=its.EDIT_FUNC, params=[F("tpl_cd", "템플릿코드")],
               ask="활동 행을 템플릿으로 바꿉니다(비우면 공정흐름유형의 유효 템플릿 또는 기본값 채우기). 계속할까요?"),
        Action(id="submit", label="검토 요청", scope="doc", action_cd=its.EDIT_FUNC, ask="검토를 요청하시겠습니까?"),
        Action(id="approve", label="승인", scope="doc", action_cd=its.APPROVE_FUNC, ask="이 ITP를 승인하시겠습니까?"),
        Action(id="reject", label="반려", scope="doc", action_cd=its.APPROVE_FUNC, params=[F("reason", "반려 사유", "textarea")]),
        Action(id="ai_review", label="공인검사원 검토 기록", scope="doc", action_cd=its.EDIT_FUNC,
               params=[F("witness_seq", "검토자(공인검사원)", "help", help="qi_witness", required=True),
                       F("review_at", "검토일", "date", required=True, default="today"), F("note", "검토 의견(지정한 hold point)", "textarea")]),
        Action(id="owner_approve", label="발주처 승인 기록", scope="doc", action_cd=its.EDIT_FUNC,
               params=[F("witness_seq", "승인자(발주처)", "help", help="qi_witness", required=True),
                       F("approved_at", "승인일", "date", required=True, default="today")]),
        Action(id="revise", label="개정", scope="doc", action_cd=its.EDIT_FUNC, params=[F("reason", "바뀐 점", "textarea", required=True)]),
        Action(id="print", label="출력", scope="doc"),
    ]
    jumps = [Jump(id="to_trv", label="공정이동표", target="05-03", **{"from": "head"}),
             Jump(id="to_req", label="검사요청현황", target="05-04", **{"from": "head"})]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("plan_seq"):
            plan = s.get(WoPlan, int(key["plan_seq"]))
            if plan is None:
                raise NotFound("생산계획이 없습니다. 다시 조회하십시오.")
            cond_plant(ctx, {"plant_seq": plan.plant_seq})
            itp0 = its.itp_of_plan(plan.plan_seq, s)
            if itp0 is not None:
                need_grade(ctx, itp0.sec_grade, "이 ITP")  # 목록 행은 등급으로 거르지 않지만(8.3절) 여는 것은 열람 상한 안만(7.1절)
            return self._doc(s, plan)
        plants = cond_plant(ctx, cond)
        rows = []
        if cond.get("no_itp") in (True, "1", "true", 1):
            plans = its.plans_without_itp(plants, session=s)
            itps = {}
        else:
            q = select(QiItp).where(QiItp.plant_seq.in_(plants))
            if cond.get("status"):
                q = q.where(QiItp.status == cond["status"])
            if cond.get("tpl_cd"):
                q = q.where(QiItp.tpl_seq.in_(select(QiItpTpl.tpl_seq).where(QiItpTpl.tpl_cd == cond["tpl_cd"])))
            itps = {i.plan_seq: i for i in s.scalars(q)}
            plans = [s.get(WoPlan, p) for p in itps]
        for p in sorted([p for p in plans if p], key=lambda x: x.erp_plan_no):
            if cond.get("pjt_no") and (p.pjt_no or "") != cond["pjt_no"].strip():
                continue
            if cond.get("unit_no") and (p.unit_no or "") != cond["unit_no"].strip():
                continue
            if cond.get("erp_plan_no") and cond["erp_plan_no"].strip() not in p.erp_plan_no:
                continue
            if cond.get("item_seq") and p.item_seq != int(cond["item_seq"]):
                continue
            i = itps.get(p.plan_seq)
            item = s.get(MdItem, p.item_seq)
            rows.append({"plan_seq": p.plan_seq, "itp_seq": i.itp_seq if i else None, "itp_no": i.itp_no if i else None,
                         "erp_plan_no": p.erp_plan_no, "item_name": item.item_name if item else None, "status": i.status if i else None,
                         "rev_no": i.rev_no if i else None})
        return {"head": None, "sheets": {"itps": {"rows": rows}}}

    def _doc(self, s, plan: WoPlan) -> dict:
        item = s.get(MdItem, plan.item_seq)
        routing = s.get(MdRouting, plan.routing_seq)
        h = {f.name: None for f in HEAD_FIELDS}
        h.update(plan_seq=plan.plan_seq, erp_plan_no=plan.erp_plan_no, item_no=item.item_no if item else None,
                 item_name=item.item_name if item else None, routing_cd=f"{routing.routing_cd} {routing.routing_rev}" if routing else None,
                 pjt_no=plan.pjt_no, unit_name=plan.unit_name, cust_name=plan.cust_name, drawing_no=plan.drawing_no, plan_grade=plan.sec_grade,
                 sec_grade=plan.sec_grade)
        itp = its.itp_of_plan(plan.plan_seq, s)
        if itp is None:
            return {"head": h, "sheets": {"acts": {"rows": []}, "revs": {"rows": []}, "runs": {"rows": []}}}
        v = its.itp_view(itp.itp_seq, session=s)
        h.update({k: v.get(k) for k in ("itp_seq", "itp_no", "rev_no", "status", "int_approved_at", "ai_review_at", "ai_review_note",
                                         "owner_approved_at", "sec_grade", "remark", "updated_at", "tpl_cd", "tpl_rev")})
        from ..models import QiWitness

        wit = lambda k: (s.get(QiWitness, k).witness_name if k and s.get(QiWitness, k) else None)  # noqa: E731
        h.update(int_approved_by_nm=user_name(itp.int_approved_by, s), ai_review_by_nm=wit(itp.ai_review_by),
                 owner_approved_by_nm=wit(itp.owner_approved_by),
                 attach_group_seq=(itp.owner_attach_group_seq if nm(itp.status, s) in ("발주처승인대기", "확정") and itp.owner_attach_group_seq
                                   else itp.ai_attach_group_seq))
        acts = []
        for a in v["acts"]:
            d = {c.name: a.get(c.name) for c in ACT_COLS}
            d["wo_nos_text"] = ", ".join(a["wo_nos"])
            d["block_wo_nos_text"] = ", ".join(a["block_wo_nos"])
            acts.append(d)
        fill_help(s, acts, "insp_item_seq", "qi_insp_item")
        revs = []
        for r in v["revs"]:
            try:
                ch = json.loads(r["changes"] or "[]")
            except ValueError:
                ch = []
            text = "개정 중" if isinstance(ch, dict) else "; ".join(f"{c.get('act_no')} {c.get('field')}: {c.get('before')} → {c.get('after')}" for c in ch)
            revs.append({"rev_no": r["rev_no"], "confirmed_at": r["confirmed_at"], "reason": r["reason"], "changes_text": text[:1000],
                         "int_approved_by_nm": user_name(r["int_approved_by"], s)})
        runs = [{c.name: r.get(c.name) for c in RUN_COLS} for r in v["runs"]]
        return {"head": h, "sheets": {"acts": {"rows": acts}, "revs": {"rows": revs}, "runs": {"rows": runs}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        require_func(ctx, its.EDIT_FUNC, "ITP를 저장할")
        actor = actor_of_screen(ctx)
        plan = None
        if head.get("plan_seq"):
            plan = s.get(WoPlan, int(head["plan_seq"]))
        elif head.get("erp_plan_no"):
            plan = s.scalars(select(WoPlan).where(WoPlan.erp_plan_no == str(head["erp_plan_no"]).strip())).first()
        if plan is None:
            raise Invalid("없는 생산계획입니다.", [_fe("erp_plan_no", "없는 생산계획번호입니다.")])
        write_plant(ctx, plan.plant_seq)
        itp = its.itp_of_plan(plan.plan_seq, s)
        ops = [r for r in sheets.get("acts", []) if r.get("_state") in ("A", "U", "D")]
        if itp is None:
            tpl_seq = self._tpl_seq(s, head.get("tpl_cd"))
            itp = its.itp_create(plan.plan_seq, tpl_seq, actor=actor, sec_grade=head.get("sec_grade") or None, remark=head.get("remark"),
                                 session=s)
            if ops:
                its.itp_save(itp.itp_seq, None, ops, actor=actor, session=s)
            return {"key": {"plan_seq": plan.plan_seq}, "message": f"ITP를 만들었습니다. {itp.itp_no} (작성)"}
        need_grade(ctx, itp.sec_grade, "이 ITP")
        check_updated_at(itp, head.get("updated_at"))
        its.itp_save(itp.itp_seq, {k: head.get(k) for k in ("remark", "sec_grade") if k in head}, ops, actor=actor, session=s)
        g = head.get("attach_group_seq")
        if g and int(g) not in (itp.ai_attach_group_seq, itp.owner_attach_group_seq):
            from ..common import claim

            claim(int(g), "qi_itp", itp.itp_seq, s)
            if nm(itp.status, s) == "발주처승인대기":
                itp.owner_attach_group_seq = int(g)
            else:
                itp.ai_attach_group_seq = int(g)
            s.flush()
        return {"key": {"plan_seq": plan.plan_seq}, "message": f"저장했습니다. {itp.itp_no} Rev.{itp.rev_no}"}

    @staticmethod
    def _tpl_seq(s, tpl_cd: str | None) -> int | None:
        cd = (tpl_cd or "").strip()
        if not cd:
            return None
        t = s.scalars(select(QiItpTpl).where(QiItpTpl.tpl_cd == cd, QiItpTpl.rev_status == code("1510", "유효", session=s))).first()
        if t is None:
            raise Invalid(f"유효한 템플릿이 아닙니다: {cd}", [_fe("tpl_cd", "유효한 템플릿코드를 넣으십시오.")])
        return t.tpl_seq

    # ---------- 처리 버튼 ----------
    def _itp(self, ctx: ScreenContext, key: dict | None) -> QiItp:
        k = key or {}
        itp = None
        if k.get("plan_seq"):
            itp = its.itp_of_plan(int(k["plan_seq"]), ctx.session)
        elif k.get("itp_seq"):
            itp = ctx.session.get(QiItp, int(k["itp_seq"]))
        if itp is None:
            raise NotFound("ITP를 먼저 만들거나 고르십시오.")
        write_plant(ctx, itp.plant_seq, "처리")
        need_grade(ctx, itp.sec_grade, "이 ITP")
        return itp

    def _done(self, itp: QiItp, ctx, msg: str) -> dict:
        return {"message": f"{msg} ({itp.itp_no} Rev.{itp.rev_no} {nm(itp.status, ctx.session)})",
                "open": {"program_id": PID, "key": {"plan_seq": itp.plan_seq}}}

    def action_apply_tpl(self, ctx, key, rows, params) -> dict:
        itp = self._itp(ctx, key)
        its.itp_apply_template(itp.itp_seq, self._tpl_seq(ctx.session, (params or {}).get("tpl_cd")), actor=actor_of_screen(ctx),
                               session=ctx.session)
        return self._done(itp, ctx, "템플릿을 적용했습니다")

    def action_submit(self, ctx, key, rows, params) -> dict:
        itp = its.itp_submit(self._itp(ctx, key).itp_seq, actor=actor_of_screen(ctx), session=ctx.session)
        return self._done(itp, ctx, "검토를 요청했습니다")

    def action_approve(self, ctx, key, rows, params) -> dict:
        itp = its.itp_approve(self._itp(ctx, key).itp_seq, actor=actor_of_screen(ctx), session=ctx.session)
        return self._done(itp, ctx, "승인했습니다")

    def action_reject(self, ctx, key, rows, params) -> dict:
        itp = its.itp_reject(self._itp(ctx, key).itp_seq, (params or {}).get("reason"), actor=actor_of_screen(ctx), session=ctx.session)
        return self._done(itp, ctx, "반려했습니다")

    def action_ai_review(self, ctx, key, rows, params) -> dict:
        p = params or {}
        itp = self._itp(ctx, key)
        its.itp_ai_review(itp.itp_seq, p.get("witness_seq"), p.get("review_at"), p.get("note"), actor=actor_of_screen(ctx), session=ctx.session)
        return self._done(itp, ctx, "공인검사원 검토를 기록했습니다")

    def action_owner_approve(self, ctx, key, rows, params) -> dict:
        p = params or {}
        itp = self._itp(ctx, key)
        its.itp_owner_approve(itp.itp_seq, p.get("witness_seq"), p.get("approved_at"), actor=actor_of_screen(ctx), session=ctx.session)
        return self._done(itp, ctx, "발주처 승인을 기록했습니다")

    def action_revise(self, ctx, key, rows, params) -> dict:
        itp = its.itp_revise(self._itp(ctx, key).itp_seq, (params or {}).get("reason") or "", actor=actor_of_screen(ctx), session=ctx.session)
        return self._done(itp, ctx, "개정을 시작했습니다")

    def action_print(self, ctx, key, rows, params) -> dict:
        itp = self._itp(ctx, key)
        return {"message": "공정 이동표를 엽니다.", "open_url": f"/api/v1/mes/qi/travelers/{itp.itp_seq}/print"}

    # ---------- Jump ----------
    def jump_to_trv(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        plan = ctx.session.get(WoPlan, int(h["plan_seq"])) if h.get("plan_seq") else None
        if plan is None:
            raise Invalid("생산계획을 먼저 고르십시오.")
        return {"cond": {"plant_seq": plan.plant_seq, "erp_plan_no": plan.erp_plan_no}}

    def jump_to_req(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        plan = ctx.session.get(WoPlan, int(h["plan_seq"])) if h.get("plan_seq") else None
        if plan is None:
            raise Invalid("생산계획을 먼저 고르십시오.")
        return {"cond": {"plant_seq": plan.plant_seq, "pjt_no": plan.pjt_no, "unit_no": plan.unit_no}}


def _fe(field: str, msg: str):
    from plant_common.errors import FieldError

    return FieldError("head", None, field, msg)
