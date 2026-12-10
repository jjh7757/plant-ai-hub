"""05-04 검사요청현황 (MES 05 5.12절, 6.4절 `qi_req`·`qi_req_target`·`qi_notice`, 7.3절, 8.1~8.3절).

- 처리 화면. 왼쪽 시트 `reqs` = 검사 요청(위 시트), 오른쪽 = 시트 `notices`(고른 요청의 외부 포인트마다 통지, 아래 시트) + 머리(고른 통지 한 건, 키 `notice_seq`·`run_seq`).
  요청 행을 고르면 `notices`만, 통지 행을 고르면 머리만 다시 준다(화면 정의 규격 2.5·2.6절의 select_query).
- 버튼(5.12절): [신규 요청](P05-02의 관리 화면판 — 대상 이음은 이음번호를 쉼표로), [접수]·[반려](`QI.REQ.ACCEPT`), [통지 기록]·[입회 확정]·[면제 기록](`QI.NOTICE`),
  [입회 없이 진행](`QI.WAIVE`, W·SW만), [취소](`QI.REQ`). 규칙은 `request_services`·`point_services`.
- 면제 서면·보낸 사본: 첨부파일관리 탭(`attach_source` = `qi_notice`)에 올린 뒤 [면제 기록]·[통지 기록]. 통지 행이 없는 포인트(R)의 면제는 그 사용자가 이 화면에서
  막 올린 묶음을 쓴다(정함).
- 조회조건 숨은 칸 `req_no`: 알림 링크(`#/s/05-04?req_no=`)가 그 요청 하나를 연다. 8.1절 화면 예외: FOREMAN RW.
"""

from __future__ import annotations

from datetime import datetime, time

from sqlalchemy import select

from plant_common.errors import FieldError, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, screen

from ...wo.models import WoWorkorder
from .. import point_services as ps
from .. import request_services as rs
from ..common import actor_of_screen, files_in, nm, pending_group
from ..models import QiItpAct, QiItpPointRun, QiNotice, QiReq, QiWitness
from ._common import plant_cond, truth
from ._flow_common import cond_plant, write_plant

PID = "05-04"

REQ_COLS = [
    F("req_seq", "요청", "int", hidden=True),
    F("req_no", "요청번호", readonly=True, width=120),
    F("requested_at", "요청일시", "datetime", readonly=True, width=125),
    F("requested_by_name", "요청자", readonly=True, width=70),
    F("wo_no", "작업지시", readonly=True, width=100),
    F("proc_cd", "공정", readonly=True, width=50),
    F("item_name", "품명", readonly=True, width=130),
    F("act_text", "활동", readonly=True, width=130),
    F("target_text", "대상", readonly=True, width=150),
    F("want_at", "희망 일시", "datetime", readonly=True, width=125),
    F("status", "상태", "code", major="5506", readonly=True, width=65),
    F("accepted_by_name", "접수자", readonly=True, width=70),
    F("accepted_at", "접수일시", "datetime", readonly=True, width=125),
    F("due_at", "통지 기한", "datetime", readonly=True, width=125),
    F("call_seq", "관리자호출번호", "int", readonly=True, width=90),
]
NOTICE_COLS = [
    F("notice_seq", "통지", "int", hidden=True),
    F("run_seq", "포인트 실행", "int", hidden=True),
    F("insp_party", "주체", "code", major="6032", readonly=True, width=80),
    F("point_kind", "구분", "code", major="5502", readonly=True, width=45),
    F("witness_seq", "입회자", "help", help="qi_witness", readonly=True, width=90),
    F("due_at", "통지 기한", "datetime", readonly=True, width=125),
    F("notice_at", "통지 일시", "datetime", readonly=True, width=125),
    F("method", "방법", "code", major="5507", readonly=True, width=55),
    F("notice_brief", "내용 요약", readonly=True, width=160),
    F("appoint_at", "약속 시각", "datetime", readonly=True, width=125),
    F("outcome", "입회결과", "code", major="5508", readonly=True, width=90),
    F("reason_text", "포기·면제 사유", readonly=True, width=150),
    F("has_doc", "근거 첨부", "check", readonly=True, width=60),
    F("recorded_by_name", "기록자", readonly=True, width=70),
    F("run_status_name", "포인트 진행", readonly=True, width=70),
]
HEAD_FIELDS = [
    F("notice_seq", "통지", "int", hidden=True),
    F("run_seq", "포인트 실행", "int", hidden=True),
    F("req_no", "요청번호", readonly=True),
    F("act_name", "활동", readonly=True, width=2),
    F("insp_party", "주체", "code", major="6032", readonly=True),
    F("point_kind", "구분", "code", major="5502", readonly=True),
    F("witness_seq", "상대", "help", help="qi_witness", readonly=True),
    F("due_at", "통지 기한", "datetime", readonly=True),
    F("notice_at", "통지 일시", "datetime", readonly=True),
    F("method", "통지방법", "code", major="5507", readonly=True),
    F("appoint_at", "약속 시각", "datetime", readonly=True),
    F("outcome", "입회결과", "code", major="5508", readonly=True),
    F("run_status_name", "포인트 진행", readonly=True),
    F("notice_text", "통지문", "textarea", readonly=True, width=4),
    F("attach_group_seq", "근거", "int", hidden=True),
]
DT_HINT = "(YYYY-MM-DD HH:MM)"


@screen(PID)
class ReqScreen(Screen):
    module = "qi"
    name = "검사요청현황"
    kind = "처리"
    buttons = ["query"]
    cond = [
        plant_cond(),
        F("req_date_from", "요청일", "date"), F("req_date_to", "요청일", "date"),
        F("want_date_from", "희망일", "date"), F("want_date_to", "희망일", "date"),
        F("wo_no", "작업지시"), F("pjt_no", "프로젝트"), F("unit_no", "호기"),
        F("status", "요청 상태", "code", major="5506"),
        F("point_kind", "포인트구분", "code", major="5502"),
        F("insp_party", "주체", "code", major="6032"),
        F("overdue", "통지 기한 지남", "check"),
        F("mine", "내가 접수한 것", "check"),
        F("req_no", "요청번호", hidden=True),
    ]
    layout = Layout(left=["reqs"], left_width=620)
    head = Head(key=["notice_seq", "run_seq"], fields=HEAD_FIELDS)
    tabs = []
    sheets = [
        Sheet(id="reqs", label="검사 요청", key=["req_seq"], columns=REQ_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="notices", label="통지", key=["notice_seq", "run_seq"], columns=NOTICE_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
    ]
    attach = True
    attach_source = ("qi_notice", "notice_seq")
    actions = [
        Action(id="new_req", label="신규 요청", scope="none", action_cd=rs.REQ_FUNC,
               params=[F("wo_no", "작업지시번호", required=True), F("act_no", "ITP 활동 순서", "int", required=True),
                       F("target_kind", "대상 구분", "select", options=[{"value": v, "label": v} for v in rs.TARGET_KINDS], default="작업지시"),
                       F("joint_nos", "대상 이음번호(쉼표)"), F("want_at", f"희망 일시 {DT_HINT}", required=True), F("note", "메모", "textarea")]),
        Action(id="accept", label="접수", scope="rows", action_cd=rs.ACCEPT_FUNC, ask="고른 요청을 접수하시겠습니까?"),
        Action(id="reject", label="반려", scope="rows", action_cd=rs.ACCEPT_FUNC, params=[F("reason", "반려 사유", "textarea", required=True)]),
        Action(id="notice", label="통지 기록", scope="doc", action_cd=rs.NOTICE_FUNC,
               params=[F("method", "통지방법", "code", major="5507", required=True), F("witness_seq", "상대", "help", help="qi_witness", required=True),
                       F("notice_at", f"통지 일시 {DT_HINT}", required=True), F("appoint_want_at", f"약속 희망 시각 {DT_HINT}"),
                       F("notice_text", "통지문(비우면 초안)", "textarea")]),
        Action(id="appoint", label="입회 확정", scope="doc", action_cd=rs.NOTICE_FUNC, params=[F("appoint_at", f"약속 시각 {DT_HINT}", required=True)]),
        Action(id="waive", label="입회 없이 진행", scope="doc", action_cd="QI.WAIVE", params=[F("reason", "사유", "textarea", required=True)]),
        Action(id="exempt", label="면제 기록", scope="doc", action_cd=rs.NOTICE_FUNC,
               params=[F("reason", "사유", "textarea", required=True),
                       F("witness_seq", "면제 서면을 낸 발주처 입회자(서면 면제)", "help", help="qi_witness")]),
        Action(id="cancel", label="취소", scope="rows", action_cd=rs.REQ_FUNC, ask="고른 요청을 취소하시겠습니까?"),
    ]
    jumps = [Jump(id="to_proc", label="공정검사입력", target="05-06", **{"from": "reqs"}),
             Jump(id="to_nde", label="비파괴검사결과", target="05-07", **{"from": "reqs"}),
             Jump(id="to_hydro", label="수압시험기록", target="05-08", **{"from": "reqs"}),
             Jump(id="to_witness", label="입회기록", target="05-05", **{"from": "reqs"})]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and ctx.query_from == "notices" or (key and ("notice_seq" in key or "run_seq" in key) and "req_seq" not in key):
            return {"head": self._head(ctx, key), "sheets": {}}
        if key and key.get("req_seq"):
            rq = rs._req(key["req_seq"], s)
            cond_plant(ctx, {"plant_seq": rq.plant_seq})
            return {"head": None, "sheets": {"notices": {"rows": self._notices(s, rq.req_seq)}}}
        plants = cond_plant(ctx, cond)
        q = select(QiReq).where(QiReq.plant_seq.in_(plants)).order_by(QiReq.requested_at.desc(), QiReq.req_seq.desc())
        if cond.get("req_no"):
            q = q.where(QiReq.req_no == str(cond["req_no"]).strip())
        if cond.get("status"):
            q = q.where(QiReq.status == cond["status"])
        if cond.get("req_date_from"):
            q = q.where(QiReq.requested_at >= datetime.combine(cond["req_date_from"], time.min))
        if cond.get("req_date_to"):
            q = q.where(QiReq.requested_at <= datetime.combine(cond["req_date_to"], time.max))
        if cond.get("want_date_from"):
            q = q.where(QiReq.want_at >= datetime.combine(cond["want_date_from"], time.min))
        if cond.get("want_date_to"):
            q = q.where(QiReq.want_at <= datetime.combine(cond["want_date_to"], time.max))
        if truth(cond.get("mine")):
            q = q.where(QiReq.accepted_by == (ctx.user.emp_seq or -1))
        rows = []
        for rq in s.scalars(q.limit(1000)):
            d = rs.req_row(rq, s)
            if cond.get("wo_no") and (d["wo_no"] or "") != str(cond["wo_no"]).strip():
                continue
            if cond.get("pjt_no") and (d["pjt_no"] or "") != str(cond["pjt_no"]).strip():
                continue
            if cond.get("unit_no") and (d["unit_no"] or "") != str(cond["unit_no"]).strip():
                continue
            if truth(cond.get("overdue")) and not d["overdue"]:
                continue
            if cond.get("point_kind") or cond.get("insp_party"):
                a = s.get(QiItpAct, rq.act_seq)
                pts = rs._act_points(a, s) if a else []
                if not any((not cond.get("point_kind") or p["point_kind"] == cond["point_kind"])
                           and (not cond.get("insp_party") or p["insp_party"] == cond["insp_party"]) for p in pts):
                    continue
            d["act_text"] = f"{d['act_no']} {d['act_name']}" if d.get("act_name") else None
            rows.append({c.name: d.get(c.name) for c in REQ_COLS})
        return {"head": None, "sheets": {"reqs": {"rows": rows}}}

    def _notices(self, s, req_seq: int) -> list[dict]:
        out = []
        for n in rs.notices_of_req(req_seq, session=s):
            d = {c.name: n.get(c.name) for c in NOTICE_COLS}
            d["notice_brief"] = (n.get("notice_text") or "").replace("\n", " ")[:60] or None
            d["reason_text"] = n.get("outcome_reason") or n.get("waive_reason")
            d["has_doc"] = bool((n.get("attach_group_seq") and files_in(n["attach_group_seq"], s)) or n.get("waive_attach_group_seq"))
            out.append(d)
        return out

    def _head(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        n = s.get(QiNotice, int(key["notice_seq"])) if key.get("notice_seq") else None
        run = s.get(QiItpPointRun, int(key["run_seq"])) if key.get("run_seq") else (s.get(QiItpPointRun, n.run_seq) if n else None)
        if n is None and run is None:
            raise NotFound("통지를 고르십시오.")
        if n is not None and run is not None and run.run_seq != n.run_seq:
            raise Forbidden("이 통지의 포인트가 아닙니다.", code="bad_key")  # 키가 둘일 때 서로의 소속을 대조한다
        rq = s.get(QiReq, n.req_seq) if n else s.get(QiReq, run.req_seq) if run and run.req_seq else None
        if rq is not None:
            cond_plant(ctx, {"plant_seq": rq.plant_seq})
        if run is not None and run.wo_seq:
            w = s.get(WoWorkorder, run.wo_seq)
            if w is not None:
                cond_plant(ctx, {"plant_seq": w.plant_seq})
        a = s.get(QiItpAct, run.act_seq) if run else None
        return {"notice_seq": n.notice_seq if n else None, "run_seq": run.run_seq if run else None, "req_no": rq.req_no if rq else None,
                "act_name": a.act_name if a else None, "insp_party": (n.insp_party if n else run.insp_party),
                "point_kind": (n.point_kind if n else run.point_kind), "witness_seq": n.witness_seq if n else None,
                "witness_nm": (s.get(QiWitness, n.witness_seq).witness_name if n and n.witness_seq else None),
                "due_at": n.due_at if n else None, "notice_at": n.notice_at if n else None, "method": n.method if n else None,
                "appoint_at": n.appoint_at if n else None, "outcome": n.outcome if n else None,
                "run_status_name": nm(run.status, s) if run else None, "notice_text": n.notice_text if n else None,
                "attach_group_seq": n.attach_group_seq if n else None}

    # ---------- 처리 ----------
    def _reqs(self, ctx, rows) -> list[QiReq]:
        if not rows:
            raise Invalid("요청을 먼저 고르십시오.")
        out = []
        for r in rows:
            rq = rs._req(r.get("req_seq"), ctx.session)
            write_plant(ctx, rq.plant_seq, "처리")
            out.append(rq)
        return out

    def _notice_key(self, ctx, key) -> tuple[QiNotice | None, QiItpPointRun]:
        s = ctx.session
        k = key or {}
        n = s.get(QiNotice, int(k["notice_seq"])) if k.get("notice_seq") else None
        run = s.get(QiItpPointRun, int(k["run_seq"])) if k.get("run_seq") else (s.get(QiItpPointRun, n.run_seq) if n else None)
        if run is None:
            raise NotFound("통지(외부 포인트)를 먼저 고르십시오.")
        if n is not None and run.run_seq != n.run_seq:
            raise Forbidden("이 통지의 포인트가 아닙니다.", code="bad_key")  # `notice_seq`와 `run_seq`를 따로 받으므로 서로의 소속을 대조한다
        rq = s.get(QiReq, n.req_seq if n else run.req_seq) if (n or run.req_seq) else None
        if rq is not None:
            write_plant(ctx, rq.plant_seq, "처리")
        if run.wo_seq:  # 포인트의 작업지시 공장도 쓰기 범위여야 한다
            w = s.get(WoWorkorder, run.wo_seq)
            if w is not None:
                write_plant(ctx, w.plant_seq, "처리")
        return n, run

    def _doc_group(self, ctx, n: QiNotice | None) -> int | None:
        if n is not None and n.attach_group_seq and files_in(n.attach_group_seq, ctx.session):
            return n.attach_group_seq
        return pending_group(ctx.session, "qi_notice", ctx.user.user_seq)

    def action_new_req(self, ctx, key, rows, params) -> dict:
        s = ctx.session
        p = params or {}
        w = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == str(p.get("wo_no") or "").strip())).first()
        if w is None:
            raise Invalid("없는 작업지시입니다.", [FieldError("params", None, "wo_no", "없는 작업지시번호입니다.")])
        write_plant(ctx, w.plant_seq, "요청")
        acts = [a for a in rs.requestable_acts(w, s) if a["sort_no"] == int(p.get("act_no") or 0)]
        if not acts:
            raise Invalid("요청할 수 있는 활동이 아닙니다.", [FieldError("params", None, "act_no", "이 공정·다음 공정의 요청할 수 있는 활동 순서를 넣으십시오.")])
        joints = []
        if (p.get("target_kind") or "작업지시") == "이음":
            from ...wd import services as wd_s

            for no in [x.strip() for x in str(p.get("joint_nos") or "").split(",") if x.strip()]:
                j = wd_s.joint_get(no, session=s)
                if j is None:
                    raise Invalid(f"없는 이음입니다: {no}", [FieldError("params", None, "joint_nos", f"없는 이음: {no}")])
                joints.append({"joint_seq": j["joint_seq"], "joint_no": j["joint_no"], "repair_rev": j.get("repair_rev", 0)})
        r = rs.req_create({"wo_seq": w.wo_seq, "act_seq": acts[0]["act_seq"], "target_kind": p.get("target_kind") or "작업지시", "joints": joints,
                           "want_at": p.get("want_at"), "note": p.get("note")}, actor=actor_of_screen(ctx), session=s)
        msg = f"요청했습니다. {r['req_no']}" + (f" — {'; '.join(r['warnings'])}" if r["warnings"] else "")
        return {"message": msg, "result": r}

    def action_accept(self, ctx, key, rows, params) -> dict:
        done = [rs.req_accept(rq.req_seq, actor=actor_of_screen(ctx), session=ctx.session) for rq in self._reqs(ctx, rows)]
        late = sum(d["overdue"] for d in done)
        return {"message": f"{len(done)}건 접수했습니다." + (f" 통지 기한이 이미 지난 통지 {late}건(QI-NOTICE-DUE)." if late else ""),
                "result": {"reqs": done}}

    def action_reject(self, ctx, key, rows, params) -> dict:
        for rq in self._reqs(ctx, rows):
            rs.req_reject(rq.req_seq, (params or {}).get("reason") or "", actor=actor_of_screen(ctx), session=ctx.session)
        return {"message": f"{len(rows)}건 반려했습니다."}

    def action_cancel(self, ctx, key, rows, params) -> dict:
        for rq in self._reqs(ctx, rows):
            rs.req_cancel(rq.req_seq, actor=actor_of_screen(ctx), session=ctx.session)
        return {"message": f"{len(rows)}건 취소했습니다."}

    def action_notice(self, ctx, key, rows, params) -> dict:
        n, _run = self._notice_key(ctx, key)
        if n is None:
            raise Invalid("통지 행이 있는 포인트(H·W·SW)만 통지를 기록합니다. 요청을 먼저 접수하십시오.")
        p = dict(params or {})
        p["attach_group_seq"] = self._doc_group(ctx, n) if not n.attach_group_seq else None
        r = rs.notice_record(n.notice_seq, p, actor=actor_of_screen(ctx), session=ctx.session)
        return {"message": "통지를 기록했습니다." + (" (통지 기한 지남)" if r["late"] else "")}

    def action_appoint(self, ctx, key, rows, params) -> dict:
        n, _run = self._notice_key(ctx, key)
        if n is None:
            raise Invalid("통지 행을 고르십시오.")
        rs.notice_appoint(n.notice_seq, (params or {}).get("appoint_at"), actor=actor_of_screen(ctx), session=ctx.session)
        return {"message": "입회를 확정했습니다."}

    def action_waive(self, ctx, key, rows, params) -> dict:
        _n, run = self._notice_key(ctx, key)
        ps.point_waive(run.run_seq, (params or {}).get("reason") or "", actor=actor_of_screen(ctx), session=ctx.session)
        return {"message": "입회 없이 진행으로 기록했습니다(포기)."}

    def action_exempt(self, ctx, key, rows, params) -> dict:
        n, run = self._notice_key(ctx, key)
        g = self._doc_group(ctx, n)
        if g and n is not None and not n.attach_group_seq:
            from ..common import claim

            claim(g, "qi_notice", n.notice_seq, ctx.session)
        ps.point_exempt(run.run_seq, (params or {}).get("reason") or "", g, owner_witness_seq=(params or {}).get("witness_seq"),
                        actor=actor_of_screen(ctx), session=ctx.session)
        return {"message": "면제를 기록했습니다."}

    # ---------- Jump ----------
    def _jump(self, ctx, rows) -> dict:
        if not rows:
            raise Invalid("요청을 먼저 고르십시오.")
        rq = rs._req(rows[0].get("req_seq"), ctx.session)
        w = ctx.session.get(WoWorkorder, rq.wo_seq)
        return {"cond": {"plant_seq": rq.plant_seq, "wo_no": w.erp_wo_no if w else None, "req_no": rq.req_no}}

    def jump_to_proc(self, ctx, rows) -> dict:
        return self._jump(ctx, rows)

    def jump_to_nde(self, ctx, rows) -> dict:
        return self._jump(ctx, rows)

    def jump_to_hydro(self, ctx, rows) -> dict:
        return self._jump(ctx, rows)

    def jump_to_witness(self, ctx, rows) -> dict:
        r = self._jump(ctx, rows)
        r["cond"].pop("req_no", None)
        return r

