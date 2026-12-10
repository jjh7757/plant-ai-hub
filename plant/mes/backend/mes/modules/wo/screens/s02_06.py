"""02-06 작업지시이력조회 (MES 02 5.6절, 6.4~6.7절, 7.5절, 8.1·8.3절).

- 조회 화면. 기록은 고칠 수 없다(저장 없음). 조회·엑셀도 01 프로그램 사용 기록에 남는다(공용 화면 틀이 한다).
- 탭 넷: [상태 이력] `wo_status_hist`, [배분 이력] `wo_dispatch_log`, [수신 기록] `wo_recv_log`, [배정 자격 확인] `wo_assign_check`.
  네 탭 모두 한 번의 조회로 채운다(조건은 같다).
- 조건: 공장★(읽기 공장), 기간★(사건 일시 = 각 기록의 일시), 작업지시번호, 생산계획번호, 작업반, 출처(수신·관리화면·POP·배치), 사람.
  `차단·경고만`은 [배정 자격 확인] 탭에서만 보이는 조건이다(`tab`).
- 작업반은 지금 그 작업지시의 작업반이다(배분 이력은 이전·이후 작업반이 그 작업반인 줄도 넣는다).
- 출처: 상태 이력은 `src_kind`. 배분 이력은 늘 `관리화면`, 수신 기록은 늘 `수신`, 배정 자격 확인은 배치 실행 줄(`job_run_seq`)이면 `배치`, 아니면
  `관리화면`이다. 출처 조건을 주면 그 출처가 아닌 탭은 비어 있다. 사람: 상태 이력은 사용자 또는 POP 작업자, 배분 이력은 한 사람,
  배정 자격 확인은 확인한 사람이다. 수신 기록은 사람이 없어 사람 조건을 주면 비어 있다.
- 데이터 권한(8.3절): 작업지시·생산계획·이력 모두 `plant_seq`로 거르고 등급이 열람 상한보다 높은 작업지시의 이력은 보이지 않는다.
  작업지시를 못 찾은 수신 기록(거부·보류)은 기록의 `plant_seq`로 거른다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import or_, select

from plant_common.screen import F, Screen, ScreenContext, Sheet, Tab, screen

from ....lookups import fill_help
from ...md.models import MdCrew, MdWorker, MdWorkcenter
from ...sy import services as _sy
from ...sy.admin_services import user_names
from ...sy.models import SyPopTerminal, SyUser
from ..models import WoAssignCheck, WoDispatchLog, WoPlan, WoRecvLog, WoStatusHist, WoWorkorder
from ..query_services import day_range
from ._common import need_read_plant, plant_cond, scope, to_date, truth

PID = "02-06"
SOURCES = ["수신", "관리화면", "POP", "배치"]

HIST_COLS = [
    F("hist_seq", "이력", "int", hidden=True),
    F("occurred_at", "일시", "datetime", readonly=True, width=140),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("event_kind", "사건", "code", major="2502", readonly=True, width=100),
    F("from_status", "이전 상태", "code", major="2501", readonly=True, width=80),
    F("to_status", "이후 상태", "code", major="2501", readonly=True, width=80),
    F("stop_text", "중단(이전 → 이후)", readonly=True, width=120),
    F("src_kind", "출처", readonly=True, width=70),
    F("person_nm", "사람", readonly=True, width=90),
    F("term_no", "단말", readonly=True, width=90),
    F("result_no", "실적번호", readonly=True, width=110),
    F("if_request_id", "요청ID", readonly=True, width=250),
    F("reason", "사유", readonly=True, width=240),
]
DISP_COLS = [
    F("log_seq", "이력", "int", hidden=True),
    F("acted_at", "일시", "datetime", readonly=True, width=140),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("act", "동작", "code", major="2509", readonly=True, width=80),
    F("wc_text", "배분 워크센터(이전 → 이후)", readonly=True, width=180),
    F("crew_text", "작업반(이전 → 이후)", readonly=True, width=180),
    F("start_text", "예정 시작(이전 → 이후)", readonly=True, width=190),
    F("end_text", "예정 종료(이전 → 이후)", readonly=True, width=190),
    F("shift_text", "조업(이전 → 이후)", readonly=True, width=120),
    F("sort_text", "작업 순서(이전 → 이후)", readonly=True, width=120),
    F("changed_cols", "바뀐 칸", readonly=True, width=150),
    F("reason", "사유", readonly=True, width=240),
    F("acted_nm", "한 사람", readonly=True, width=90),
]
RECV_COLS = [
    F("recv_seq", "수신", "int", hidden=True),
    F("received_at", "수신일시", "datetime", readonly=True, width=140),
    F("if_no", "인터페이스", readonly=True, width=90),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("seq_no", "통지 순번", "int", readonly=True, width=70),
    F("kinds_text", "수신구분", readonly=True, width=110),
    F("result", "처리결과", "code", major="2504", readonly=True, width=70),
    F("http_status", "응답", "int", readonly=True, width=55),
    F("err_code", "오류 코드", readonly=True, width=100),
    F("message", "내용", readonly=True, width=300),
    F("changed_cols", "바뀐 칸", readonly=True, width=240),
    F("request_id", "요청ID", readonly=True, width=250),
]
CHECK_COLS = [
    F("check_seq", "확인", "int", hidden=True),
    F("checked_at", "확인일시", "datetime", readonly=True, width=140),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("worker_seq", "작업자", "help", help="worker", readonly=True, width=110),
    F("role", "역할", "code", major="2506", readonly=True, width=70),
    F("trigger", "계기", "code", major="2511", readonly=True, width=90),
    F("joint_count", "이음 수", "int", readonly=True, width=60),
    F("weld_process", "용접 프로세스", readonly=True, width=90),
    F("wps_text", "WPS·Rev", readonly=True, width=140),
    F("check_text", "기준일", readonly=True, width=190),
    F("welder_text", "04 판정", readonly=True, width=110),
    F("expire_date", "만료일", "date", readonly=True, width=95),
    F("result", "결과", "code", major="2507", readonly=True, width=60),
    F("message", "내용", readonly=True, width=300),
    F("checked_nm", "확인한 사람", readonly=True, width=90),
]


def _arrow(before, after) -> str:
    if before is None and after is None:
        return ""
    return f"{'-' if before in (None, '') else before} → {'-' if after in (None, '') else after}"


@screen(PID)
class WoHistoryScreen(Screen):
    module = "wo"
    name = "작업지시이력조회"
    kind = "조회"
    cond = [
        plant_cond(required=True),
        F("event_from", "기간(부터)", "date", required=True, default="today"),
        F("event_to", "기간(까지)", "date", required=True, default="today"),
        F("erp_wo_no", "작업지시번호"),
        F("erp_plan_no", "생산계획번호"),
        F("crew_seq", "작업반", "help", help="crew"),
        F("src_kind", "출처", "select", options=[{"value": x, "label": x} for x in SOURCES]),
        F("worker_seq", "사람", "help", help="worker"),
        F("only_block_warn", "차단·경고만", "check", tab="check"),
    ]
    tabs = [
        Tab(id="hist", label="상태 이력", blocks=["hist"]),
        Tab(id="disp", label="배분 이력", blocks=["disp"]),
        Tab(id="recv", label="수신 기록", blocks=["recv"]),
        Tab(id="check", label="배정 자격 확인", blocks=["check"]),
    ]
    sheets = [
        Sheet(id="hist", label="상태 이력", key=["hist_seq"], columns=HIST_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="disp", label="배분 이력", key=["log_seq"], columns=DISP_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="recv", label="수신 기록", key=["recv_seq"], columns=RECV_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="check", label="배정 자격 확인", key=["check_seq"], columns=CHECK_COLS, editable=False, row_add=False,
              row_delete=False),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond["plant_seq"]
        need_read_plant(ctx, plant)
        sc = scope(ctx)
        d1, d2 = to_date(cond.get("event_from")), to_date(cond.get("event_to"))
        t1, t2 = day_range(d1, d2)
        src = cond.get("src_kind") or None
        who = cond.get("worker_seq")
        user_seqs = list(s.scalars(select(SyUser.user_seq).where(SyUser.worker_seq == who))) if who else []

        wo_q = (select(WoWorkorder.wo_seq).join(WoPlan, WoPlan.plan_seq == WoWorkorder.plan_seq)
                .where(WoWorkorder.plant_seq == plant, WoWorkorder.sec_grade.in_(sc.grades or ["-"])))
        wo_filtered = False
        if cond.get("erp_wo_no"):
            wo_q = wo_q.where(WoWorkorder.erp_wo_no.contains(str(cond["erp_wo_no"]).strip()))
            wo_filtered = True
        if cond.get("erp_plan_no"):
            wo_q = wo_q.where(WoPlan.erp_plan_no.contains(str(cond["erp_plan_no"]).strip()))
            wo_filtered = True
        if cond.get("crew_seq"):
            wo_q = wo_q.where(WoWorkorder.crew_seq == cond["crew_seq"])
            wo_filtered = True
        wo_in = wo_q.scalar_subquery()

        def span(col):
            out = []
            if t1:
                out.append(col >= t1)
            if t2:
                out.append(col < t2)
            return out

        # ---- 상태 이력 ----
        hist = []
        if src in (None, *SOURCES):
            q = select(WoStatusHist).where(WoStatusHist.wo_seq.in_(wo_in), *span(WoStatusHist.occurred_at))
            if src:
                q = q.where(WoStatusHist.src_kind == src)
            if who:
                q = q.where(or_(WoStatusHist.worker_seq == who, WoStatusHist.user_seq.in_(user_seqs or [-1])))
            hist = list(s.scalars(q.order_by(WoStatusHist.occurred_at.desc(), WoStatusHist.hist_seq.desc())))

        # ---- 배분 이력 ----
        disp = []
        if src in (None, "관리화면"):
            cond_wo = WoDispatchLog.wo_seq.in_(wo_in)
            if cond.get("crew_seq"):  # 지금 작업반이 아니어도 이전·이후 작업반이 그 작업반인 줄은 넣는다
                allowed = select(WoWorkorder.wo_seq).where(WoWorkorder.plant_seq == plant,
                                                          WoWorkorder.sec_grade.in_(sc.grades or ["-"]))
                cond_wo = or_(cond_wo, (WoDispatchLog.wo_seq.in_(allowed.scalar_subquery())) & or_(
                    WoDispatchLog.crew_before == cond["crew_seq"], WoDispatchLog.crew_after == cond["crew_seq"]))
            q = select(WoDispatchLog).where(cond_wo, *span(WoDispatchLog.acted_at))
            if who:
                q = q.where(WoDispatchLog.acted_by.in_(user_seqs or [-1]))
            disp = list(s.scalars(q.order_by(WoDispatchLog.acted_at.desc(), WoDispatchLog.log_seq.desc())))

        # ---- 수신 기록 ----
        recv = []
        if src in (None, "수신") and not who:
            plant_wos = select(WoWorkorder.wo_seq).where(WoWorkorder.plant_seq == plant).scalar_subquery()
            hidden_wos = select(WoWorkorder.wo_seq).where(WoWorkorder.plant_seq == plant,
                                                        WoWorkorder.sec_grade.not_in(sc.grades or ["-"])).scalar_subquery()
            q = select(WoRecvLog).where(or_(WoRecvLog.plant_seq == plant, WoRecvLog.wo_seq.in_(plant_wos)),
                                        or_(WoRecvLog.wo_seq.is_(None), WoRecvLog.wo_seq.not_in(hidden_wos)),
                                        *span(WoRecvLog.received_at))
            if cond.get("erp_wo_no"):
                q = q.where(WoRecvLog.erp_wo_no.contains(str(cond["erp_wo_no"]).strip()))
            if cond.get("erp_plan_no") or cond.get("crew_seq"):
                plan_crew = select(WoWorkorder.wo_seq).join(WoPlan, WoPlan.plan_seq == WoWorkorder.plan_seq).where(
                    WoWorkorder.plant_seq == plant)
                if cond.get("erp_plan_no"):
                    plan_crew = plan_crew.where(WoPlan.erp_plan_no.contains(str(cond["erp_plan_no"]).strip()))
                if cond.get("crew_seq"):
                    plan_crew = plan_crew.where(WoWorkorder.crew_seq == cond["crew_seq"])
                q = q.where(WoRecvLog.wo_seq.in_(plan_crew.scalar_subquery()))
            recv = list(s.scalars(q.order_by(WoRecvLog.received_at.desc(), WoRecvLog.recv_seq.desc())))

        # ---- 배정 자격 확인 ----
        chk = []
        if src in (None, "관리화면", "배치"):
            q = select(WoAssignCheck).where(WoAssignCheck.wo_seq.in_(wo_in), *span(WoAssignCheck.checked_at))
            if src == "배치":
                q = q.where(WoAssignCheck.job_run_seq.is_not(None))
            elif src == "관리화면":
                q = q.where(WoAssignCheck.job_run_seq.is_(None))
            if who:
                q = q.where(WoAssignCheck.checked_by.in_(user_seqs or [-1]))
            if truth(cond.get("only_block_warn")):
                q = q.where(WoAssignCheck.result.in_([_sy.code("2507", "차단", session=s), _sy.code("2507", "경고", session=s)]))
            chk = list(s.scalars(q.order_by(WoAssignCheck.checked_at.desc(), WoAssignCheck.check_seq.desc())))
        return {"head": None, "sheets": {"hist": {"rows": self._hist_rows(s, hist)},
                                         "disp": {"rows": self._disp_rows(s, disp)},
                                         "recv": {"rows": self._recv_rows(s, recv)},
                                         "check": {"rows": self._check_rows(s, chk)}}}

    # ---------- 행 만들기 ----------
    @staticmethod
    def _wo_nos(s, seqs: set) -> dict[int, str]:
        seqs = {x for x in seqs if x is not None}
        if not seqs:
            return {}
        return {q: n for q, n in s.execute(select(WoWorkorder.wo_seq, WoWorkorder.erp_wo_no).where(WoWorkorder.wo_seq.in_(seqs)))}

    def _hist_rows(self, s, objs: list[WoStatusHist]) -> list[dict]:
        nos = self._wo_nos(s, {h.wo_seq for h in objs})
        users = user_names(s, {h.user_seq for h in objs})
        wseqs = {h.worker_seq for h in objs if h.worker_seq}
        workers = {w: n for w, n in s.execute(select(MdWorker.worker_seq, MdWorker.worker_name).where(
            MdWorker.worker_seq.in_(wseqs or [-1])))}
        tseqs = {h.term_seq for h in objs if h.term_seq}
        terms = {t: n for t, n in s.execute(select(SyPopTerminal.term_seq, SyPopTerminal.term_no).where(
            SyPopTerminal.term_seq.in_(tseqs or [-1])))}
        onoff = {True: "켜짐", False: "꺼짐"}
        return [{
            "hist_seq": h.hist_seq, "wo_seq": h.wo_seq, "occurred_at": h.occurred_at, "erp_wo_no": nos.get(h.wo_seq),
            "event_kind": h.event_kind, "from_status": h.from_status, "to_status": h.to_status,
            "stop_text": f"{onoff[bool(h.stop_before)]} → {onoff[bool(h.stop_after)]}", "src_kind": h.src_kind,
            "person_nm": users.get(h.user_seq) or workers.get(h.worker_seq), "term_no": terms.get(h.term_seq),
            "result_no": h.result_no, "if_request_id": h.if_request_id, "reason": h.reason,
        } for h in objs]

    def _disp_rows(self, s, objs: list[WoDispatchLog]) -> list[dict]:
        nos = self._wo_nos(s, {d.wo_seq for d in objs})
        users = user_names(s, {d.acted_by for d in objs})
        wc_ids = {x for d in objs for x in (d.wc_before, d.wc_after) if x}
        crew_ids = {x for d in objs for x in (d.crew_before, d.crew_after) if x}
        wcs = {w: c for w, c in s.execute(select(MdWorkcenter.wc_seq, MdWorkcenter.wc_cd).where(MdWorkcenter.wc_seq.in_(wc_ids or [-1])))}
        crews = {w: c for w, c in s.execute(select(MdCrew.crew_seq, MdCrew.crew_cd).where(MdCrew.crew_seq.in_(crew_ids or [-1])))}
        sh = lambda c: _sy.code_name(c, session=s) if c else None  # noqa: E731
        fd = lambda d: d.isoformat() if isinstance(d, date) else d  # noqa: E731
        rows = []
        for d in objs:
            pairs = [("배분 워크센터", d.wc_before, d.wc_after), ("작업반", d.crew_before, d.crew_after),
                     ("예정 시작", d.start_before, d.start_after), ("예정 종료", d.end_before, d.end_after),
                     ("조업", d.shift_before, d.shift_after), ("작업 순서", d.sort_before, d.sort_after)]
            changed = [n for n, b, a in pairs if b != a]
            rows.append({
                "log_seq": d.log_seq, "wo_seq": d.wo_seq, "acted_at": d.acted_at, "erp_wo_no": nos.get(d.wo_seq), "act": d.act,
                "wc_text": _arrow(wcs.get(d.wc_before), wcs.get(d.wc_after)),
                "crew_text": _arrow(crews.get(d.crew_before), crews.get(d.crew_after)),
                "start_text": _arrow(fd(d.start_before), fd(d.start_after)), "end_text": _arrow(fd(d.end_before), fd(d.end_after)),
                "shift_text": _arrow(sh(d.shift_before), sh(d.shift_after)), "sort_text": _arrow(d.sort_before, d.sort_after),
                "changed_cols": ", ".join(changed), "reason": d.reason, "acted_nm": users.get(d.acted_by),
            })
        return rows

    def _recv_rows(self, s, objs: list[WoRecvLog]) -> list[dict]:
        rows = []
        for r in objs:
            kinds = [(_sy.code_name(k, session=s) or k) if len(k) == 7 and k.isdigit() else k
                     for k in (x.strip() for x in (r.recv_kinds or "").split(",")) if k]
            rows.append({"recv_seq": r.recv_seq, "wo_seq": r.wo_seq, "received_at": r.received_at, "if_no": r.if_no,
                         "erp_wo_no": r.erp_wo_no, "seq_no": r.seq_no, "kinds_text": ",".join(kinds), "result": r.result,
                         "http_status": r.http_status, "err_code": r.err_code, "message": r.message,
                         "changed_cols": r.changed_cols, "request_id": r.request_id})
        return rows

    def _check_rows(self, s, objs: list[WoAssignCheck]) -> list[dict]:
        nos = self._wo_nos(s, {c.wo_seq for c in objs})
        users = user_names(s, {c.checked_by for c in objs})
        rows = [{
            "check_seq": c.check_seq, "wo_seq": c.wo_seq, "checked_at": c.checked_at, "erp_wo_no": nos.get(c.wo_seq),
            "worker_seq": c.worker_seq, "role": c.role, "trigger": c.trigger, "joint_count": c.joint_count,
            "weld_process": c.weld_process, "wps_text": f"{c.wps_no} Rev {c.wps_rev}",
            "check_text": f"{c.check_from.isoformat()} ~ {c.check_to.isoformat()}",
            "welder_text": c.welder_result if c.welder_result == c.welder_result_end else f"{c.welder_result} → {c.welder_result_end}",
            "expire_date": c.expire_date, "result": c.result, "message": c.message,
            "checked_nm": users.get(c.checked_by) or ("SYSTEM" if c.job_run_seq else None),
        } for c in objs]
        fill_help(s, rows, "worker_seq", "worker")
        return rows

