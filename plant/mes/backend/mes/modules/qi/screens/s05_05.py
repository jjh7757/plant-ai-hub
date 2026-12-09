"""05-05 입회기록 (MES 05 5.13절, 7.4절, 6.4절 `qi_notice`, 6.5절 `qi_insp`(입회확인), 8.1~8.3절).

- 처리 화면. P05-08과 같은 처리(`request_services.witness_save`)의 관리 화면판이다 — 사무실에서 서명본을 받은 뒤 넣는다.
  왼쪽 시트 `recs` = 입회 기록(입회결과가 입회·서류확인인 통지 행), 오른쪽 = 머리(키 `notice_seq`) + 시트 `items`(연결한 자체 기록의 검사항목).
- 머리 `검사번호`·`상태`는 입회확인 검사 기록(검사 기록 에이전트의 훅이 만든다)의 값이다. 훅이 없으면 비어 있고 상태는 `입회 기록`(정함).
- 저장·확정·정정·삭제는 `QI.WITNESS.PROXY`. 확정은 연결한 자체 기록이 확정된 뒤에만(409). 삭제는 작성 중(또는 검사 기록이 없는) 입회 기록만.
- 서명본★: 첨부파일관리 탭(`attach_source` = `qi_notice`). 의견·조건·항목판정은 입회확인 검사 기록에 들어간다(훅이 없으면 남지 않고 경고).
"""

from __future__ import annotations

from datetime import datetime, time

from sqlalchemy import select

from plant_common.errors import FieldError, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, screen

from ...md.models import MdProc
from ...wo.models import WoWorkorder
from .. import request_services as rs
from ..common import actor_of_screen, cd, nm, user_name, worker_name
from ..models import QiInsp, QiItpAct, QiItpPointRun, QiNotice, QiReq, QiWitness
from ..services import insp_get
from ._common import plant_cond
from ._flow_common import cond_plant, write_plant

PID = "05-05"

LIST_COLS = [
    F("notice_seq", "입회 기록", "int", hidden=True),
    F("insp_no", "검사번호", readonly=True, width=110),
    F("witness_at", "입회 일시", "datetime", readonly=True, width=125),
    F("insp_party", "주체", "code", major="6032", readonly=True, width=80),
    F("witness_name", "입회자", readonly=True, width=80),
    F("wo_no", "작업지시", readonly=True, width=100),
    F("act_name", "활동", readonly=True, width=120),
    F("status_name", "상태", readonly=True, width=70),
]
HEAD_FIELDS = [
    F("notice_seq", "입회 기록", "int", hidden=True),
    F("insp_no", "검사번호", readonly=True),
    F("link_insp_no", "연결 검사번호", required=True, key_edit=True),
    F("wo_no", "작업지시", readonly=True),
    F("proc_cd", "공정", readonly=True),
    F("act_name", "활동", readonly=True, width=2),
    F("insp_party", "주체", "code", major="6032", required=True),
    F("witness_kind", "입회구분", "code", major="6033", readonly=True),
    F("witness_seq", "입회자", "help", help="qi_witness", required=True, help_ctx=["insp_party"]),
    F("witness_way", "입회방식", "code", major="5508", required=True),
    F("witness_at", "입회 일시 (YYYY-MM-DD HH:MM)", required=True),
    F("proxy_by_nm", "대리 기록자", readonly=True),
    F("status_name", "상태", readonly=True),
    F("opinion", "의견", "textarea", width=2),
    F("condition", "조건", "textarea", width=2),
    F("attach_group_seq", "서명본", "int", hidden=True),
]
ITEM_COLS = [
    F("insp_item_seq", "검사항목", "help", help="qi_insp_item", readonly=True, width=150),
    F("self_judge", "자체 결과", "code", major="6034", readonly=True, width=80),
    F("item_judge", "입회자 확인 판정", "code", major="6034", required=True, width=110),
    F("note", "의견", width=200),
]


def _self_insp(n: QiNotice | None, run: QiItpPointRun | None, s) -> QiInsp | None:
    wi = rs.witness_insp_of(run.run_seq if run else None, s)
    if wi is not None and wi.link_insp_seq:
        return s.get(QiInsp, wi.link_insp_seq)
    if run is None:
        return None
    self_run = s.scalars(select(QiItpPointRun).where(QiItpPointRun.act_seq == run.act_seq, QiItpPointRun.insp_party == cd("6032", "자체", s),
                                                     QiItpPointRun.wo_seq.is_(None) if run.wo_seq is None else QiItpPointRun.wo_seq == run.wo_seq)).first()
    if self_run is not None and self_run.insp_seq:
        return s.get(QiInsp, self_run.insp_seq)
    return s.scalars(select(QiInsp).where(QiInsp.act_seq == run.act_seq, QiInsp.insp_party == cd("6032", "자체", s),
                                          QiInsp.mode != cd("5511", "입회확인", s), QiInsp.status != cd("5509", "취소", s),
                                          *([QiInsp.wo_seq == run.wo_seq] if run.wo_seq else []))
                     .order_by(QiInsp.insp_seq.desc())).first()


@screen(PID)
class WitnessRecScreen(Screen):
    module = "qi"
    name = "입회기록"
    kind = "처리"
    buttons = ["new", "query", "save", "delete"]
    cond = [
        plant_cond(),
        F("witness_date_from", "입회일", "date"), F("witness_date_to", "입회일", "date"),
        F("insp_party", "주체", "code", major="6032"),
        F("witness_seq", "입회자", "help", help="qi_witness"),
        F("pjt_no", "프로젝트"),
        F("wo_no", "작업지시"),
        F("status", "상태", "code", major="5509"),
    ]
    layout = Layout(left=["recs"], left_width=470)
    head = Head(key=["notice_seq"], fields=HEAD_FIELDS)
    tabs = []
    sheets = [
        Sheet(id="recs", label="입회 기록", key=["notice_seq"], columns=LIST_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="items", label="검사항목", key=["insp_item_seq"], columns=ITEM_COLS, row_add=False, row_delete=False),
    ]
    attach = True
    attach_source = ("qi_notice", "notice_seq")
    actions = [
        Action(id="confirm", label="확정", scope="doc", action_cd=rs.PROXY_FUNC, ask="입회확인 기록을 확정하시겠습니까?"),
        Action(id="correct", label="정정", scope="doc", action_cd=rs.PROXY_FUNC, ask="확정한 입회확인 기록을 정정하시겠습니까?"),
    ]
    jumps = [Jump(id="to_result", label="검사결과조회", target="05-09", **{"from": "head"})]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("notice_seq"):
            n = s.get(QiNotice, int(key["notice_seq"]))
            if n is None:
                raise NotFound("입회 기록이 없습니다. 다시 조회하십시오.")
            rq = s.get(QiReq, n.req_seq)
            cond_plant(ctx, {"plant_seq": rq.plant_seq})
            return self._doc(s, n)
        plants = cond_plant(ctx, cond)
        ways = [cd("5508", x, s) for x in rs.WITNESS_WAYS]
        q = (select(QiNotice, QiReq).join(QiReq, QiReq.req_seq == QiNotice.req_seq)
             .where(QiReq.plant_seq.in_(plants), QiNotice.outcome.in_(ways)).order_by(QiNotice.outcome_at.desc()))
        if cond.get("insp_party"):
            q = q.where(QiNotice.insp_party == cond["insp_party"])
        if cond.get("witness_seq"):
            q = q.where(QiNotice.witness_seq == int(cond["witness_seq"]))
        if cond.get("witness_date_from"):
            q = q.where(QiNotice.outcome_at >= datetime.combine(cond["witness_date_from"], time.min))
        if cond.get("witness_date_to"):
            q = q.where(QiNotice.outcome_at <= datetime.combine(cond["witness_date_to"], time.max))
        rows = []
        for n, rq in s.execute(q.limit(1000)):
            w = s.get(WoWorkorder, rq.wo_seq)
            if cond.get("wo_no") and (w.erp_wo_no if w else "") != str(cond["wo_no"]).strip():
                continue
            if cond.get("pjt_no") and ((w.pjt_no if w else "") or "") != str(cond["pjt_no"]).strip():
                continue
            wi = rs.witness_insp_of(n.run_seq, s)
            if cond.get("status") and (wi is None or wi.status != cond["status"]):
                continue
            a = s.get(QiItpAct, rq.act_seq)
            wit = s.get(QiWitness, n.witness_seq) if n.witness_seq else None
            rows.append({"notice_seq": n.notice_seq, "insp_no": wi.insp_no if wi else None, "witness_at": n.outcome_at, "insp_party": n.insp_party,
                         "witness_name": wit.witness_name if wit else (n.outcome_reason or None), "wo_no": w.erp_wo_no if w else None,
                         "act_name": a.act_name if a else None, "status_name": nm(wi.status, s) if wi else "입회 기록"})
        return {"head": None, "sheets": {"recs": {"rows": rows}}}

    def _doc(self, s, n: QiNotice) -> dict:
        run = s.get(QiItpPointRun, n.run_seq)
        rq = s.get(QiReq, n.req_seq)
        a = s.get(QiItpAct, run.act_seq) if run else None
        w = s.get(WoWorkorder, rq.wo_seq) if rq else None
        p = s.get(MdProc, w.proc_seq) if w else None
        wi = rs.witness_insp_of(n.run_seq, s)
        me = _self_insp(n, run, s)
        wit = s.get(QiWitness, n.witness_seq) if n.witness_seq else None
        kind = nm(run.point_kind, s) if run else None
        head = {"notice_seq": n.notice_seq, "insp_no": wi.insp_no if wi else None, "link_insp_no": me.insp_no if me else None,
                "wo_no": w.erp_wo_no if w else None, "proc_cd": p.proc_cd if p else None, "act_name": a.act_name if a else None,
                "insp_party": n.insp_party, "witness_kind": cd("6033", kind, s) if kind in ("H", "W", "SW", "R") else None,
                "witness_seq": n.witness_seq, "witness_nm": wit.witness_name if wit else None, "witness_way": n.outcome,
                "witness_at": n.outcome_at.strftime("%Y-%m-%d %H:%M") if n.outcome_at else None,
                "proxy_by_nm": (user_name(wi.proxy_by, s) if wi and wi.proxy_by else worker_name(n.recorded_by, s)),
                "status_name": nm(wi.status, s) if wi else "입회 기록", "opinion": wi.remark if wi else None, "condition": None,
                "attach_group_seq": n.attach_group_seq}
        items = []
        mine = {}
        if wi is not None:
            mine = {i["insp_item_seq"]: i for i in insp_get(wi.insp_seq, session=s)["items"]}
        if me is not None:
            for it in insp_get(me.insp_seq, session=s)["items"]:
                m = mine.get(it["insp_item_seq"], {})
                items.append({"insp_item_seq": it["insp_item_seq"], "insp_item_cd": it["insp_item_cd"], "insp_item_nm": it["insp_item_name"],
                              "self_judge": it["item_judge"], "item_judge": m.get("item_judge"), "note": m.get("note")})
        return {"head": head, "sheets": {"items": {"rows": items}}}

    # ---------- 저장 ----------
    def _data(self, s, head: dict, items: list[dict]) -> dict:
        me = None
        if head.get("link_insp_no"):
            me = s.scalars(select(QiInsp).where(QiInsp.insp_no == str(head["link_insp_no"]).strip())).first()
        if me is None:
            raise Invalid("연결할 자체 검사번호가 없습니다.", [FieldError("head", None, "link_insp_no", "없는 검사번호입니다.")], code="need_link")
        return {"link_insp_seq": me.insp_seq, "insp_party": head.get("insp_party"), "witness_seq": head.get("witness_seq"),
                "witness_way": head.get("witness_way"), "witness_at": head.get("witness_at"), "opinion": head.get("opinion"),
                "condition": head.get("condition"), "attach_group_seq": head.get("attach_group_seq"), "notice_seq": head.get("notice_seq"),
                "items": [{"insp_item_seq": r.get("insp_item_seq"), "item_judge": r.get("item_judge"), "note": r.get("note")} for r in items]}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        data = self._data(s, head, sheets.get("items", []))
        me = s.get(QiInsp, data["link_insp_seq"])
        write_plant(ctx, me.plant_seq)
        if not data.get("attach_group_seq") and head.get("notice_seq"):
            n = s.get(QiNotice, int(head["notice_seq"]))
            data["attach_group_seq"] = n.attach_group_seq if n else None
        r = rs.witness_save(data, actor=actor_of_screen(ctx), session=s)
        msg = "입회 기록을 저장했습니다." + (f" {' '.join(r['warnings'])}" if r["warnings"] else "")
        return {"key": {"notice_seq": r["notice_seq"]}, "message": msg}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        n = self._notice(ctx, key)
        rs.witness_delete(n.notice_seq, actor=actor_of_screen(ctx), session=ctx.session)
        return {"message": "입회 기록을 지웠습니다."}

    def _notice(self, ctx, key) -> QiNotice:
        n = ctx.session.get(QiNotice, int((key or {}).get("notice_seq") or 0))
        if n is None:
            raise NotFound("입회 기록을 먼저 고르십시오.")
        write_plant(ctx, ctx.session.get(QiReq, n.req_seq).plant_seq, "처리")
        return n

    def action_confirm(self, ctx, key, rows, params) -> dict:
        s = ctx.session
        n = self._notice(ctx, key)
        doc = self._doc(s, n)
        h = doc["head"]
        data = self._data(s, {**h, "notice_seq": n.notice_seq}, doc["sheets"]["items"]["rows"])
        data["confirm"] = True
        r = rs.witness_save(data, actor=actor_of_screen(ctx), session=s)
        msg = "입회확인 기록을 확정했습니다." if r["confirmed"] else "입회 기록을 남겼습니다. " + " ".join(r["warnings"])
        return {"message": msg, "open": {"program_id": PID, "key": {"notice_seq": n.notice_seq}}}

    def action_correct(self, ctx, key, rows, params) -> dict:
        n = self._notice(ctx, key)
        r = rs.witness_correct(n.notice_seq, actor=actor_of_screen(ctx), session=ctx.session)
        return {"message": f"정정을 시작했습니다({r['insp_no']}).", "open": {"program_id": PID, "key": {"notice_seq": n.notice_seq}}}

    def jump_to_result(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        return {"cond": {"insp_no": h.get("insp_no") or h.get("link_insp_no")}}
