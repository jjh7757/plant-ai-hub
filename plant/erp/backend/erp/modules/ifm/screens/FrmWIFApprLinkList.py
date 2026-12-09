"""결재연동현황조회 (ERP 01 5.61절) — 처리 화면: 위에 연동 건 목록, 아래에 탭 [이벤트]·[회신].

- 위 시트의 행을 고르면(`select_query`) 그 건의 이벤트(`sy_appr_link_event`, IF-GW-03으로 받은 것)와 회신(IF-GW-04 대기열 건)이
  아래 탭에 나온다. 키는 `link_seq`.
- [확정재실행](확정실패 건): `sy.appr.reconfirm`이 그 문서 종류의 확정 처리를 다시 돌리고 회신 순번을 올려 다시 회신한다.
  이 화면의 읽고쓰기 권한 + Action권한 `SY.APPR.RECONFIRM`(3.7절)으로 실행하고 확정권한은 보지 않는다(결재가 이미 승인했다).
- [결재상태]: `sy.appr.status`(IF-GW-05, 그룹웨어 응답이 없으면 받은 이벤트로 그린다).
- Jump [원천 문서]: 전자결재문서설정 상세에 등록된 그 문서 종류의 화면을 문서 키로 연다. 문서 종류마다 화면이 달라 Jump 정의의
  `target`은 이 화면 자신이고(권한 점검용), 실제 대상 프로그램ID는 처리 결과의 `program_id`로 돌려준다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ...hr.models import HrEmp
from ...sy import appr
from ...sy.models import SyApprDocCfg, SyApprDocProg, SyApprLink, SyApprLinkEvent, SyProgram
from ...sy.services import screen_auth
from ..models import IfOutbox
from ..services import day_range

import json

LIMIT = 2000
MAIN = [
    F("link_seq", "결재 연동 건", "int", hidden=True),
    F("doc_kind_seq", "문서종류 번호", "int", hidden=True),
    F("erp_doc_seq", "원천 문서", "int", hidden=True),
    F("doc_kind_name", "문서종류", readonly=True, width=120),
    F("erp_doc_no", "ERP문서번호", readonly=True, width=130),
    F("appr_round", "상신회차", "int", readonly=True, width=60),
    F("link_status", "결재연동상태", "code", major="1009", readonly=True, width=90),
    F("appr_doc_no", "결재문서번호", readonly=True, width=130),
    F("drafter_nm", "기안자", readonly=True, width=100),
    F("submitted_at", "상신일시", "datetime", readonly=True, width=140),
    F("finished_at", "완료일시", "datetime", readonly=True, width=140),
    F("final_approver_nm", "최종결재자", readonly=True, width=100),
    F("confirm_result", "확정결과", readonly=True, width=70),
    F("confirm_error", "확정오류", readonly=True, width=240),
    F("reply_state", "회신상태", readonly=True, width=80),
]
EVENT = [
    F("event_serl", "이벤트순번", "int", readonly=True, width=80),
    F("event_kind", "이벤트", readonly=True, width=70),
    F("line_no", "결재선순번", "int", readonly=True, width=80),
    F("line_kind", "처리구분", readonly=True, width=70),
    F("actor_nm", "처리자", readonly=True, width=110),
    F("acting_orig", "대결(원 결재자)", readonly=True, width=120),
    F("event_at", "처리일시", "datetime", readonly=True, width=140),
    F("comment", "의견", readonly=True, width=300),
    F("received_at", "수신일시", "datetime", readonly=True, width=140),
]
REPLY = [
    F("reply_serl", "회신순번", "int", readonly=True, width=80),
    F("reply_kind", "구분", readonly=True, width=80),
    F("reason", "사유", readonly=True, width=300),
    F("confirmer_nm", "확정자", readonly=True, width=110),
    F("outbox_state", "대기열 상태", readonly=True, width=90),
    F("sent_at", "보낸 일시", "datetime", readonly=True, width=140),
]
RECONFIRM = "SY.APPR.RECONFIRM"


@screen("FrmWIFApprLinkList")
class ApprLinkListScreen(Screen):
    name = "결재연동현황조회"
    kind = "처리"
    cond = [
        F("submitted_from", "상신일자(부터)", "date"),
        F("submitted_to", "상신일자(까지)", "date"),
        F("doc_kind", "문서종류"),
        F("link_status", "결재연동상태", "code", major="1009"),
        F("drafter_emp_seq", "기안자", "help", help="emp"),
        F("erp_doc_no", "ERP문서번호"),
    ]
    sheets = [
        Sheet(id="sheet1", label="결재 연동 건", key=["link_seq"], columns=MAIN, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="event", label="이벤트", key=["event_serl"], columns=EVENT, editable=False, row_add=False,
              row_delete=False),
        Sheet(id="reply", label="회신", key=["reply_serl"], columns=REPLY, editable=False, row_add=False,
              row_delete=False),
    ]
    tabs = [Tab(id="t_event", label="이벤트", blocks=["event"]), Tab(id="t_reply", label="회신", blocks=["reply"])]
    actions = [
        Action(id="reconfirm", label="확정재실행", need="rw", scope="rows", action_cd=RECONFIRM,
               ask="확정실패 건의 확정 처리를 다시 실행하고 그룹웨어에 다시 회신합니다. 계속하시겠습니까?"),
        Action(id="status", label="결재상태", need="read", scope="rows"),
    ]
    jumps = [Jump(id="to_source", label="원천 문서", target="FrmWIFApprLinkList", **{"from": "sheet1"})]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        if key and key.get("link_seq") and ctx.query_from == "sheet1":  # 행을 골라 아래 탭을 채운다
            return {"head": None, "sheets": self._detail(ctx, int(key["link_seq"]))}
        s = ctx.session
        q = (select(SyApprLink, SyApprDocCfg).join(SyApprDocCfg, SyApprDocCfg.doc_kind_seq == SyApprLink.doc_kind_seq)
             .order_by(SyApprLink.link_seq.desc()).limit(LIMIT))
        lo, hi = day_range(cond.get("submitted_from"), cond.get("submitted_to"))
        if lo:
            q = q.where(SyApprLink.submitted_at >= lo)
        if hi:
            q = q.where(SyApprLink.submitted_at < hi)
        if cond.get("doc_kind"):
            k = cond["doc_kind"].strip()
            q = q.where((SyApprDocCfg.doc_kind_cd == k) | SyApprDocCfg.doc_kind_name.contains(k))
        if cond.get("link_status"):
            q = q.where(SyApprLink.link_status == cond["link_status"])
        if cond.get("drafter_emp_seq"):
            emp = s.get(HrEmp, int(cond["drafter_emp_seq"]))
            q = q.where(SyApprLink.drafter_emp_no == (emp.emp_no if emp else "\0"))
        if cond.get("erp_doc_no"):
            q = q.where(SyApprLink.erp_doc_no.contains(cond["erp_doc_no"].strip()))
        pairs = list(s.execute(q))
        emp_nos = {x for lk, _ in pairs for x in (lk.drafter_emp_no, lk.final_approver_emp_no) if x}
        names = {e.emp_no: e.emp_name for e in s.scalars(select(HrEmp).where(HrEmp.emp_no.in_(emp_nos or ["\0"])))}
        replies = {o.outbox_seq: o for o in s.scalars(select(IfOutbox).where(
            IfOutbox.outbox_seq.in_({lk.reply_outbox_seq for lk, _ in pairs if lk.reply_outbox_seq} or [-1])))}
        rows = []
        for lk, cfg_ in pairs:
            ob = replies.get(lk.reply_outbox_seq)
            rows.append({
                "link_seq": lk.link_seq, "doc_kind_seq": lk.doc_kind_seq, "erp_doc_seq": lk.erp_doc_seq,
                "doc_kind_name": cfg_.doc_kind_name, "erp_doc_no": lk.erp_doc_no, "appr_round": lk.appr_round,
                "link_status": lk.link_status, "appr_doc_no": lk.appr_doc_no,
                "drafter_nm": _who(names, lk.drafter_emp_no), "submitted_at": lk.submitted_at,
                "finished_at": lk.finished_at, "final_approver_nm": _who(names, lk.final_approver_emp_no),
                "confirm_result": lk.confirm_result, "confirm_error": lk.confirm_error,
                "reply_state": code_name(ob.state) if ob else None,
            })
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def _detail(self, ctx: ScreenContext, link_seq: int) -> dict:
        s = ctx.session
        lk = s.get(SyApprLink, link_seq)
        if lk is None:
            raise NotFound("이미 없는 결재 연동 건입니다. 다시 조회하십시오.")
        events = []
        for ev in s.scalars(select(SyApprLinkEvent).where(SyApprLinkEvent.link_seq == link_seq)
                            .order_by(SyApprLinkEvent.event_serl)):
            events.append({
                "event_serl": ev.event_serl, "event_kind": ev.event_kind, "line_no": ev.line_no,
                "line_kind": ev.line_kind, "actor_nm": ev.actor_name or ev.actor_emp_no,
                "acting_orig": (f"{ev.orig_name or ''}({ev.orig_emp_no or ''})" if ev.acting_yn else None),
                "event_at": ev.event_at,
                # 통제기술 문서는 그룹웨어가 의견을 보내지 않는다
                "comment": "의견 비공개" if ev.comment_withheld else ev.comment,
                "received_at": ev.received_at})
        replies = []
        outs = s.scalars(select(IfOutbox).where(IfOutbox.src_table == "sy_appr_link", IfOutbox.src_seq == link_seq,
                                                IfOutbox.if_no == "IF-GW-04").order_by(IfOutbox.outbox_seq))
        for ob in outs:
            p = json.loads(ob.payload) if ob.payload else {}
            replies.append({
                "reply_serl": p.get("reply_serl"), "reply_kind": p.get("reply_kind"), "reason": p.get("reason"),
                "confirmer_nm": p.get("confirmer_name") or p.get("canceled_by_name") or p.get("erp_user_name"),
                "outbox_state": code_name(ob.state), "sent_at": ob.done_at or ob.last_try_at})
        replies.sort(key=lambda r: r["reply_serl"] or 0)
        return {"event": {"rows": events}, "reply": {"rows": replies}}

    # ------------------------------------------------------------ 처리
    def _links(self, ctx: ScreenContext, rows: list[dict]) -> list[SyApprLink]:
        if not rows:
            raise Invalid("처리할 행을 고르십시오.")
        out = []
        for r in rows:
            lk = ctx.session.get(SyApprLink, int(r.get("link_seq") or 0))
            if lk is None:
                raise NotFound("이미 없는 결재 연동 건입니다. 다시 조회하십시오.")
            out.append(lk)
        return out

    def action_reconfirm(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        links = self._links(ctx, rows)
        msgs = []
        for lk in links:
            msgs.append(f"{lk.erp_doc_no}: " + appr.reconfirm(lk.link_seq, ctx.user, session=ctx.session)["message"])
        return {"message": " / ".join(msgs)}

    def action_status(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if len(rows) != 1:
            raise Invalid("행 하나를 고르십시오.")
        lk = self._links(ctx, rows)[0]
        cfg_ = ctx.session.get(SyApprDocCfg, lk.doc_kind_seq)
        st = appr.status(cfg_.doc_kind_cd, lk.erp_doc_seq, ctx.user, appr_round=lk.appr_round, session=ctx.session)
        return {"message": "결재상태", "result": st}

    def jump_to_source(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if len(rows) != 1:
            raise Invalid("행 하나를 고르십시오.")
        lk = self._links(ctx, rows)[0]
        s = ctx.session
        prog = s.scalars(select(SyApprDocProg).where(SyApprDocProg.doc_kind_seq == lk.doc_kind_seq)
                         .order_by(SyApprDocProg.serl)).first()
        sp = s.get(SyProgram, prog.program_seq) if prog and prog.program_seq else None
        if prog is None or sp is None or not prog.seq_ctrl_name:
            raise Conflict("전자결재문서설정에 이 문서 종류의 화면이 등록되지 않았습니다.")
        if not screen_auth(s, ctx.user, sp.program_id).can_read:
            raise Forbidden(f"'{sp.program_name}' 화면의 권한이 없습니다.")
        return {"program_id": sp.program_id, "key": {prog.seq_ctrl_name: lk.erp_doc_seq}}


def _who(names: dict[str, str], emp_no: str | None) -> str | None:
    if not emp_no:
        return None
    return f"{names.get(emp_no, '')}({emp_no})" if names.get(emp_no) else emp_no


_ = (code, clock)
