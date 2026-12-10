"""02-02 작업지시배분 (MES 02 5.2절, 7.6~7.8절, 8.2·8.3절) — 왼쪽 목록(작업지시) + 오른쪽 머리(배분 값·고른 작업지시) + 탭.

- 왼쪽 시트 `wo`(`select_query`)를 고르면 `key={wo_seq}`로 다시 조회해 머리와 탭([배정 인원]·[같은 생산계획]·[작업반 부하]·[자격 확인 기록])을 준다.
  조회조건의 숨은 칸 `wo_seqs`(쉼표)는 02-01 [작업지시배분] Jump가 고른 접수 행을 넣어 여는 자리다.
- [저장]: 왼쪽에서 `선택`을 켠 행(없으면 머리의 작업지시)에 머리의 배분 값을 넣는다(`wo_dispatch`, 한 트랜잭션). 배분 값이 지금 값과 같으면
  배분은 건너뛰고 배정 탭의 바뀐 행만 저장한다. 배분은 `WO.DISPATCH`(생산관리), 배정은 `WO.ASSIGN`(생산관리·반장)이 있어야 한다.
  [배정 인원] 탭은 한 행(머리의 작업지시)에만 저장한다.
- 경고(휴무·조업 패턴·작업반 겹침·납기일 넘김·앞 공정보다 이른 시작·용접사 미배정·자격 경고)는 저장한 뒤 응답 문구에 모아 보인다
  (설계서의 "확인 창 하나에 모아 보인 뒤 저장"을 화면 틀의 응답 문구로 바꿈, 12절). 막는 것은 422·409로 거절한다.
- [배정 인원] 탭: 역할 `용접사`를 넣는 순간(저장 전) [자격 확인](`assign_check`)이 04 `welder_check`를 부른다 — 차단이면 그 행을 지우고 사유를
  보이며 검사 기록과 `WO-ASSIGN-BLOCKED`를 남긴다. [저장] 때도 같은 검사를 다시 하고(배정을 넣는 길은 `wo_assign_add` 하나), 차단이면
  그 사람은 넣지 않는다. 차단을 넘기는 버튼은 없다. 행 삭제·[해제]는 배정상태를 `해제`로 바꾼다.
- 코드도움 `wo_disp_wc`(7.7절 후보, `help_ctx=["wo_seq"]`), `wo_crew`(그 워크센터의 사용 중 작업반, `help_ctx=["disp_wc_seq"]`).
- 데이터 권한(8.3절): 조회는 읽기 공장·열람 상한 등급, 배분·배정 저장은 쓰기 공장. 반장은 자기가 반장인 작업반의 작업지시만 배정한다.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Forbidden, Invalid
from plant_common.screen import (
    Action, F, Head, HelpRequest, Jump, Layout, Screen, ScreenContext, Sheet, Tab, codehelp, screen,
)

from ....lookups import fill_help
from ...md.models import MdCrew, MdCrewMember, MdCust, MdItem, MdPlantCalendar, MdRouting, MdWorker
from ...md.services import crew_members, crews_of_wc
from ...sy import services as _sy
from ...sy.admin_services import user_names
from ..dispatch_services import (
    crew_day_kinds, crew_pattern, need_crew, wo_assign_add, wo_assign_check, wo_assign_recheck, wo_assign_release,
    wo_candidates, wo_dispatch, wo_dispatch_cancel,
)
from ..models import WoAssign, WoAssignCheck, WoPlan, WoWorkorder
from ..services import status_cd, status_nm, wo_siblings
from ._common import need_grade, need_read_plant, need_write_plant, plant_cond, scope, to_date, truth

PID = "02-02"
LIMIT = 1000
STATUS_OPTS = [{"value": n, "label": n} for n in ("접수", "배분", "진행")]

WO_COLS = [
    F("sel", "선택", "check", width=45),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("status", "상태", "code", major="2501", readonly=True, width=60),
    F("is_stopped", "중단", "check", readonly=True, width=45),
    F("work_kind", "작업구분", "code", major="6011", readonly=True, width=70),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=80),
    F("step_no", "순서", "int", readonly=True, width=45),
    F("item_no", "품번", readonly=True, width=160),
    F("item_name", "품명", readonly=True, width=150),
    F("unit_name", "호기품명", readonly=True, width=150),
    F("erp_wc_seq", "워크센터(ERP)", "help", help="wc", readonly=True, width=90),
    F("erp_work_date", "작업예정일(ERP)", "date", readonly=True, width=95),
    F("due_date", "납기일", "date", readonly=True, width=90),
    F("disp_wc_seq", "배분 워크센터", "help", help="wc", readonly=True, width=90),
    F("crew_seq", "작업반", "help", help="crew", readonly=True, width=90),
    F("plan_start", "예정 시작", "date", readonly=True, width=90),
    F("plan_end", "예정 종료", "date", readonly=True, width=90),
    F("plan_shift", "조업", "code", major="2505", readonly=True, width=55),
    F("sort_no", "작업 순서", "int", readonly=True, width=60),
]
HEAD_FIELDS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    # 배분 값
    F("disp_wc_seq", "배분 워크센터", "help", help="wo_disp_wc", help_ctx=["wo_seq"], required=True),
    F("crew_seq", "작업반", "help", help="wo_crew", help_ctx=["disp_wc_seq"], required=True),
    F("plan_start", "예정 시작", "date", required=True),
    F("plan_end", "예정 종료", "date", required=True),
    F("plan_shift", "조업", "code", major="2505", required=True),
    F("sort_no", "작업 순서", "int", readonly=True),
    F("dispatch_note", "배분 메모"),
    F("change_reason", "바꾼 사유"),
    # 고른 작업지시(회색)
    F("erp_wo_no", "작업지시번호", readonly=True),
    F("status", "상태", "code", major="2501", readonly=True),
    F("is_stopped", "중단", "check", readonly=True),
    F("item_no", "품번", readonly=True),
    F("item_name", "품명", readonly=True),
    F("spec", "규격", readonly=True),
    F("proc_seq", "공정", "help", help="proc", readonly=True),
    F("step_no", "순서", "int", readonly=True),
    F("is_last_proc", "최종공정", "check", readonly=True),
    F("routing_text", "공정흐름", readonly=True),
    F("erp_plan_no", "생산계획번호", readonly=True),
    F("pjt_no", "프로젝트번호", readonly=True),
    F("pjt_name", "프로젝트명", readonly=True),
    F("cust_name", "매출처명", readonly=True),
    F("unit_name", "호기품명", readonly=True),
    F("drawing_no", "도면번호", readonly=True),
    F("erp_wc_seq", "워크센터(ERP)", "help", help="wc", readonly=True),
    F("erp_work_date", "작업예정일(ERP)", "date", readonly=True),
    F("due_date", "납기일", "date", readonly=True),
    F("wo_qty", "지시수량", "qty", readonly=True),
    F("orig_wo_no", "원작업지시번호", readonly=True),
    F("ncr_no", "원부적합번호", readonly=True),
    F("sec_grade", "등급", "code", major="1511", readonly=True),
]
ASSIGN_COLS = [
    F("assign_seq", "배정", "int", hidden=True),
    F("worker_seq", "작업자", "help", help="worker", required=True, key_edit=True, width=110),
    F("cust_nm", "소속업체", readonly=True, width=110),
    F("primary_crew_nm", "주 작업반", readonly=True, width=110),
    F("role", "역할", "code", major="2506", required=True, key_edit=True, width=70),
    F("is_lead", "대표", "check", width=45),
    F("from_other_crew", "다른 반", "check", readonly=True, width=50),
    F("check_result", "자격확인결과", "code", major="2507", readonly=True, width=80),
    F("check_msg", "자격 내용", readonly=True, width=220),
    F("assign_status", "배정상태", "code", major="2508", readonly=True, width=70),
    F("checked_at", "확인일시", "datetime", readonly=True, width=140),
]
SIB_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("step_text", "순서", readonly=True, width=70),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("work_kind", "작업구분", "code", major="6011", readonly=True, width=70),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=80),
    F("status", "상태", "code", major="2501", readonly=True, width=60),
    F("is_stopped", "중단", "check", readonly=True, width=45),
    F("disp_wc_seq", "배분 워크센터", "help", help="wc", readonly=True, width=90),
    F("crew_seq", "작업반", "help", help="crew", readonly=True, width=90),
    F("plan_start", "예정 시작", "date", readonly=True, width=90),
    F("plan_end", "예정 종료", "date", readonly=True, width=90),
    F("is_last_proc", "최종공정", "check", readonly=True, width=60),
]
LOAD_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("sort_no", "작업 순서", "int", readonly=True, width=60),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=80),
    F("item_name", "품명", readonly=True, width=150),
    F("plan_start", "예정 시작", "date", readonly=True, width=90),
    F("plan_end", "예정 종료", "date", readonly=True, width=90),
    F("plan_shift", "조업", "code", major="2505", readonly=True, width=55),
    F("status", "상태", "code", major="2501", readonly=True, width=60),
]
DAY_COLS = [
    F("day", "날짜", "date", readonly=True, width=95),
    F("pattern", "조업 패턴", readonly=True, width=120),
    F("kinds", "조업", readonly=True, width=80),
    F("calendar", "공장 달력", readonly=True, width=120),
]
CHECK_COLS = [
    F("check_seq", "기록", "int", hidden=True),
    F("checked_at", "확인일시", "datetime", readonly=True, width=140),
    F("worker_seq", "작업자", "help", help="worker", readonly=True, width=100),
    F("role", "역할", "code", major="2506", readonly=True, width=60),
    F("trigger", "계기", "code", major="2511", readonly=True, width=80),
    F("joint_count", "이음 수", "int", readonly=True, width=55),
    F("weld_process", "용접 프로세스", readonly=True, width=80),
    F("wps_text", "WPS·Rev", readonly=True, width=110),
    F("check_range", "기준일", readonly=True, width=150),
    F("welder_text", "04 판정", readonly=True, width=110),
    F("expire_date", "만료일", "date", readonly=True, width=90),
    F("result", "결과", "code", major="2507", readonly=True, width=55),
    F("message", "내용", readonly=True, width=240),
    F("checked_by_nm", "확인한 사람", readonly=True, width=90),
]


# ================================================================ 코드도움


@codehelp("wo_disp_wc", columns=[("wo_disp_wc_cd", "워크센터코드"), ("wo_disp_wc_nm", "워크센터명"), ("erp_mark", "ERP")],
          value="wo_disp_wc_seq")
def disp_wc_help(h: HelpRequest) -> list[dict]:
    """배분 워크센터 후보(7.7절). `ctx.wo_seq`의 작업지시 기준. 읽기 공장의 작업지시만."""
    try:
        wo_seq = int(h.ctx.get("wo_seq"))
    except (TypeError, ValueError):
        return []
    w = h.session.get(WoWorkorder, wo_seq)
    if w is None or w.plant_seq not in _sy.data_scope(h.user, "공장", session=h.session)["read"]:
        return []
    out = []
    for c in wo_candidates(wo_seq, session=h.session):
        if h.q and h.q not in c["wc_cd"] and h.q not in c["wc_name"]:
            continue
        out.append({"wo_disp_wc_seq": c["wc_seq"], "wo_disp_wc_cd": c["wc_cd"], "wo_disp_wc_nm": c["wc_name"],
                    "erp_mark": "ERP 워크센터" if c["is_erp_wc"] else ("ERP 등록" if c["is_erp_reg"] else "")})
    return out[: h.limit]


@codehelp("wo_crew", columns=[("wo_crew_cd", "작업반코드"), ("wo_crew_nm", "작업반명"), ("leader_nm", "반장")],
          value="wo_crew_seq")
def crew_help(h: HelpRequest) -> list[dict]:
    """배분 워크센터의 사용 중 작업반(`crews_of_wc`)."""
    try:
        wc_seq = int(h.ctx.get("disp_wc_seq"))
    except (TypeError, ValueError):
        return []
    out = []
    for seq in crews_of_wc(wc_seq, session=h.session):
        c = h.session.get(MdCrew, seq)
        if h.q and h.q not in c.crew_cd and h.q not in c.crew_name:
            continue
        ld = h.session.get(MdWorker, c.leader_worker_seq) if c.leader_worker_seq else None
        out.append({"wo_crew_seq": c.crew_seq, "wo_crew_cd": c.crew_cd, "wo_crew_nm": c.crew_name,
                    "leader_nm": ld.worker_name if ld else None})
    return out[: h.limit]


# ================================================================ 화면


@screen(PID)
class WoDispatchScreen(Screen):
    module = "wo"
    name = "작업지시배분"
    kind = "처리"
    buttons = ["new", "query", "save"]
    layout = Layout(left=["wo"], left_width=720)
    cond = [
        plant_cond(required=True),
        F("status", "상태", "select", options=STATUS_OPTS, default="접수"),
        F("proc_seq", "공정", "help", help="proc"),
        F("erp_wc_seq", "워크센터(ERP)", "help", help="wc"),
        F("work_date_from", "작업예정일(ERP)(부터)", "date"),
        F("work_date_to", "작업예정일(ERP)(까지)", "date"),
        F("work_kind", "작업구분", "code", major="6011"),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("erp_plan_no", "생산계획번호"),
        F("erp_wo_no", "작업지시번호"),
        F("wo_seqs", "고른 작업지시", hidden=True),
    ]
    head = Head(key=["wo_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="assign", label="배정 인원", blocks=["assign"]), Tab(id="sib", label="같은 생산계획", blocks=["sib"]),
            Tab(id="load", label="작업반 부하", blocks=["load", "days"]),
            Tab(id="checks", label="자격 확인 기록", blocks=["checks"])]
    sheets = [
        Sheet(id="wo", label="작업지시", key=["wo_seq"], columns=WO_COLS, select_query=True, row_add=False, row_delete=False),
        Sheet(id="assign", label="배정 인원", key=["assign_seq"], columns=ASSIGN_COLS),
        Sheet(id="sib", label="같은 생산계획", key=["wo_seq"], columns=SIB_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="load", label="겹치는 작업지시", key=["wo_seq"], columns=LOAD_COLS, editable=False, row_add=False,
              row_delete=False),
        Sheet(id="days", label="날짜별 조업", key=["day"], columns=DAY_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="checks", label="자격 확인 기록", key=["check_seq"], columns=CHECK_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    actions = [
        Action(id="cancel", label="배분취소", need="rw", scope="doc", ask="배분을 취소하시겠습니까?", action_cd="WO.DISPATCH",
               params=[F("reason", "배분취소 사유", required=True)]),
        Action(id="recheck", label="자격 다시 확인", need="rw", scope="doc", action_cd="WO.ASSIGN"),
        Action(id="roster", label="명단에서 추가", need="rw", scope="doc", action_cd="WO.ASSIGN"),
        Action(id="other_crew", label="다른 반 작업자", need="rw", scope="doc", action_cd="WO.ASSIGN",
               params=[F("worker_seq", "작업자", "help", help="worker", required=True),
                       F("role", "역할", "code", major="2506", required=True)]),
        Action(id="assign_check", label="자격 확인", need="rw", scope="rows", action_cd="WO.ASSIGN"),
        Action(id="release", label="해제", need="rw", scope="rows", action_cd="WO.ASSIGN",
               params=[F("reason", "해제 사유")]),
    ]
    jumps = [
        Jump(id="to_board", label="작업지시관리", target="02-03", from_="head"),
        Jump(id="to_receipt", label="작업지시접수", target="02-01", from_="head"),
        Jump(id="to_history", label="작업지시이력조회", target="02-06", from_="head"),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        sc = scope(ctx)
        if key and key.get("wo_seq"):
            w = s.get(WoWorkorder, int(key["wo_seq"]))
            if w is None or w.sec_grade not in sc.grades:
                raise Invalid("없는 작업지시이거나 볼 수 없는 등급입니다. 다시 조회하십시오.")
            need_read_plant(ctx, w.plant_seq)
            return {"head": self._head(s, w), "sheets": {
                "assign": {"rows": self._assign_rows(s, w)}, "sib": {"rows": self._sib_rows(s, w)},
                "load": {"rows": self._load_rows(s, w)}, "days": {"rows": self._day_rows(s, w)},
                "checks": {"rows": self._check_rows(s, w)}}}
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        return {"head": None, "sheets": {"wo": {"rows": self._wo_rows(s, cond, plant, sc.grades)}}}

    def _wo_rows(self, s, cond: dict, plant: int, grades: list[str]) -> list[dict]:
        q = select(WoWorkorder).where(WoWorkorder.plant_seq == plant, WoWorkorder.sec_grade.in_(grades or ["-"]))
        seqs = [int(x) for x in str(cond.get("wo_seqs") or "").split(",") if x.strip().isdigit()]
        if seqs:
            q = q.where(WoWorkorder.wo_seq.in_(seqs))
        else:
            st = cond.get("status") or "접수"
            q = q.where(WoWorkorder.status == status_cd(st, session=s))
            if cond.get("proc_seq"):
                q = q.where(WoWorkorder.proc_seq == cond["proc_seq"])
            if cond.get("erp_wc_seq"):
                q = q.where(WoWorkorder.erp_wc_seq == cond["erp_wc_seq"])
            if cond.get("work_date_from"):
                q = q.where(WoWorkorder.erp_work_date >= to_date(cond["work_date_from"]))
            if cond.get("work_date_to"):
                q = q.where(WoWorkorder.erp_work_date <= to_date(cond["work_date_to"]))
            if cond.get("work_kind"):
                q = q.where(WoWorkorder.work_kind == cond["work_kind"])
            if cond.get("pjt_no"):
                q = q.where(WoWorkorder.pjt_no.contains(str(cond["pjt_no"]).strip()))
            if cond.get("unit_no"):
                q = q.where(WoWorkorder.unit_no.contains(str(cond["unit_no"]).strip()))
            if cond.get("erp_wo_no"):
                q = q.where(WoWorkorder.erp_wo_no.contains(str(cond["erp_wo_no"]).strip()))
            if cond.get("erp_plan_no"):
                q = q.join(WoPlan, WoPlan.plan_seq == WoWorkorder.plan_seq).where(
                    WoPlan.erp_plan_no.contains(str(cond["erp_plan_no"]).strip()))
        wos = list(s.scalars(q.order_by(WoWorkorder.erp_work_date, WoWorkorder.erp_wo_no).limit(LIMIT)))
        items = {i.item_seq: i for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({w.item_seq for w in wos} or [-1])))}
        plans = {p.plan_seq: p for p in s.scalars(select(WoPlan).where(WoPlan.plan_seq.in_({w.plan_seq for w in wos} or [-1])))}
        rows = []
        for w in wos:
            it, p = items.get(w.item_seq), plans.get(w.plan_seq)
            rows.append({"sel": False, "wo_seq": w.wo_seq, "plant_seq": w.plant_seq, "erp_wo_no": w.erp_wo_no,
                         "status": w.status, "is_stopped": w.is_stopped, "work_kind": w.work_kind, "proc_seq": w.proc_seq,
                         "step_no": w.step_no, "item_no": it.item_no if it else None, "item_name": it.item_name if it else None,
                         "unit_name": p.unit_name if p else None, "erp_wc_seq": w.erp_wc_seq,
                         "erp_work_date": w.erp_work_date, "due_date": w.due_date, "disp_wc_seq": w.disp_wc_seq,
                         "crew_seq": w.crew_seq, "plan_start": w.plan_start, "plan_end": w.plan_end,
                         "plan_shift": w.plan_shift, "sort_no": w.sort_no})
        for f, kind in (("proc_seq", "proc"), ("erp_wc_seq", "wc"), ("disp_wc_seq", "wc"), ("crew_seq", "crew")):
            fill_help(s, rows, f, kind)
        return rows

    def _head(self, s, w: WoWorkorder) -> dict:
        p, it, rt = s.get(WoPlan, w.plan_seq), s.get(MdItem, w.item_seq), s.get(MdRouting, w.routing_seq)
        orig = s.get(WoWorkorder, w.orig_wo_seq) if w.orig_wo_seq else None
        cand = wo_candidates(w.wo_seq, session=s)
        default_wc = w.disp_wc_seq or (cand[0]["wc_seq"] if cand else w.erp_wc_seq)
        crew = w.crew_seq
        if crew is None:
            crews = crews_of_wc(default_wc, session=s) if default_wc else []
            crew = crews[0] if len(crews) == 1 else None  # 하나면 자동
        h = {"wo_seq": w.wo_seq, "plant_seq": w.plant_seq, "disp_wc_seq": default_wc, "crew_seq": crew,
             "plan_start": w.plan_start, "plan_end": w.plan_end,
             "plan_shift": w.plan_shift or _sy.code("2505", "주간", session=s), "sort_no": w.sort_no,
             "dispatch_note": w.dispatch_note, "change_reason": None, "erp_wo_no": w.erp_wo_no, "status": w.status,
             "is_stopped": w.is_stopped, "item_no": it.item_no if it else None, "item_name": it.item_name if it else None,
             "spec": it.spec if it else None, "proc_seq": w.proc_seq, "step_no": w.step_no, "is_last_proc": w.is_last_proc,
             "routing_text": f"{rt.routing_cd} {rt.routing_rev}" if rt else None, "erp_plan_no": p.erp_plan_no if p else None,
             "pjt_no": w.pjt_no, "pjt_name": p.pjt_name if p else None, "cust_name": p.cust_name if p else None,
             "unit_name": p.unit_name if p else None, "drawing_no": p.drawing_no if p else None, "erp_wc_seq": w.erp_wc_seq,
             "erp_work_date": w.erp_work_date, "due_date": w.due_date, "wo_qty": w.wo_qty,
             "orig_wo_no": orig.erp_wo_no if orig else None, "ncr_no": w.ncr_no, "sec_grade": w.sec_grade}
        rows = [h]
        fill_help(s, rows, "disp_wc_seq", "wc")
        fill_help(s, rows, "crew_seq", "crew")
        fill_help(s, rows, "proc_seq", "proc")
        fill_help(s, rows, "erp_wc_seq", "wc")
        return h

    def _assign_rows(self, s, w: WoWorkorder) -> list[dict]:
        released = _sy.code("2508", "해제", session=s)
        rows = []
        for a in s.scalars(select(WoAssign).where(WoAssign.wo_seq == w.wo_seq, WoAssign.assign_status != released)
                           .order_by(WoAssign.is_lead.desc(), WoAssign.assign_seq)):
            wk = s.get(MdWorker, a.worker_seq)
            cust = s.get(MdCust, wk.cust_seq) if wk and wk.cust_seq else None
            chk = s.get(WoAssignCheck, a.last_check_seq) if a.last_check_seq else None
            pm = s.scalars(select(MdCrew).join(MdCrewMember, MdCrewMember.crew_seq == MdCrew.crew_seq).where(
                MdCrewMember.worker_seq == a.worker_seq, MdCrewMember.is_primary == True)).first()  # noqa: E712
            rows.append({"assign_seq": a.assign_seq, "worker_seq": a.worker_seq, "cust_nm": cust.cust_name if cust else None,
                         "primary_crew_nm": pm.crew_name if pm else None, "role": a.role, "is_lead": a.is_lead,
                         "from_other_crew": a.from_other_crew, "check_result": a.check_result,
                         "check_msg": chk.message if chk else None, "assign_status": a.assign_status,
                         "checked_at": chk.checked_at if chk else None})
        fill_help(s, rows, "worker_seq", "worker")
        return rows

    def _sib_rows(self, s, w: WoWorkorder) -> list[dict]:
        rows = []
        for r in wo_siblings(w.plan_seq, session=s):
            step = str(r["step_no"]) if r["step_no"] is not None else f"(재작업 {r['rework_step'] or ''})".replace(" )", ")")
            rows.append({"wo_seq": r["wo_seq"], "step_text": step, "erp_wo_no": r["erp_wo_no"], "work_kind": r["work_kind"],
                         "proc_seq": r["proc_seq"], "status": r["status"], "is_stopped": r["is_stopped"],
                         "disp_wc_seq": r["disp_wc_seq"], "crew_seq": r["crew_seq"], "plan_start": r["plan_start"],
                         "plan_end": r["plan_end"], "is_last_proc": r["is_last_proc"]})
        for f, kind in (("proc_seq", "proc"), ("disp_wc_seq", "wc"), ("crew_seq", "crew")):
            fill_help(s, rows, f, kind)
        return rows

    def _range(self, s, w: WoWorkorder) -> tuple[date, date]:
        a = w.plan_start or clock.today()
        b = w.plan_end or (a + timedelta(days=_sy.env_int("wo.board_days", 14, session=s)))
        return a, max(a, b)

    def _load_rows(self, s, w: WoWorkorder) -> list[dict]:
        if not w.crew_seq:
            return []
        a, b = self._range(s, w)
        opens = [status_cd(n, session=s) for n in ("배분", "진행")]
        rows = []
        for o in s.scalars(select(WoWorkorder).where(WoWorkorder.crew_seq == w.crew_seq, WoWorkorder.status.in_(opens),
                                                     WoWorkorder.wo_seq != w.wo_seq, WoWorkorder.plan_start <= b,
                                                     WoWorkorder.plan_end >= a).order_by(WoWorkorder.sort_no)):
            it = s.get(MdItem, o.item_seq)
            rows.append({"wo_seq": o.wo_seq, "sort_no": o.sort_no, "erp_wo_no": o.erp_wo_no, "proc_seq": o.proc_seq,
                         "item_name": it.item_name if it else None, "plan_start": o.plan_start, "plan_end": o.plan_end,
                         "plan_shift": o.plan_shift, "status": o.status})
        fill_help(s, rows, "proc_seq", "proc")
        return rows

    def _day_rows(self, s, w: WoWorkorder) -> list[dict]:
        crew = s.get(MdCrew, w.crew_seq) if w.crew_seq else None
        if crew is None:
            return []
        a, b = self._range(s, w)
        rows = []
        for i in range(min((b - a).days, 62) + 1):
            d = a + timedelta(days=i)
            cal = s.get(MdPlantCalendar, (crew.plant_seq, d))
            rows.append({"day": d, "pattern": crew_pattern(crew.crew_seq, d, session=s),
                         "kinds": "·".join(crew_day_kinds(crew, d, session=s)) or "휴무",
                         "calendar": _sy.code_name(cal.cal_kind, session=s) if cal else None})
        return rows

    def _check_rows(self, s, w: WoWorkorder) -> list[dict]:
        checks = list(s.scalars(select(WoAssignCheck).where(WoAssignCheck.wo_seq == w.wo_seq)
                                .order_by(WoAssignCheck.check_seq.desc()).limit(500)))
        names = user_names(s, {c.checked_by for c in checks})
        rows = [{"check_seq": c.check_seq, "checked_at": c.checked_at, "worker_seq": c.worker_seq, "role": c.role,
                 "trigger": c.trigger, "joint_count": c.joint_count, "weld_process": c.weld_process,
                 "wps_text": f"{c.wps_no} Rev.{c.wps_rev}" if c.wps_no else None,
                 "check_range": f"{c.check_from} ~ {c.check_to}", "welder_text": f"{c.welder_result} / {c.welder_result_end}",
                 "expire_date": c.expire_date, "result": c.result, "message": c.message,
                 "checked_by_nm": names.get(c.checked_by) or ("SYSTEM" if c.job_run_seq else None)} for c in checks]
        fill_help(s, rows, "worker_seq", "worker")
        return rows

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        if not head.get("wo_seq"):
            raise Invalid("왼쪽에서 작업지시를 고르십시오.")
        hw = s.get(WoWorkorder, int(head["wo_seq"]))
        if hw is None:
            raise Invalid("없는 작업지시입니다. 다시 조회하십시오.")
        need_grade(ctx, hw)  # 8.3절
        picked = [int(r["wo_seq"]) for r in sheets.get("wo", []) if truth(r.get("sel")) and r.get("wo_seq")]
        targets = picked or [hw.wo_seq]
        for seq in targets:
            need_grade(ctx, s.get(WoWorkorder, seq))
        msgs: list[str] = []
        warnings: list[str] = []
        # 배정 인원(한 행을 골랐을 때만)
        assign_rows = [r for r in sheets.get("assign", []) if r.get("_state") in ("A", "U", "D")]
        if assign_rows:
            if len(targets) > 1:
                raise Invalid("배정 인원은 작업지시 한 행을 골랐을 때만 저장합니다.")
            if not _sy.has_func(ctx.user, "WO.ASSIGN", session=s):
                raise Forbidden("배정 인원을 바꿀 기능 권한(WO.ASSIGN)이 없습니다.")
            need_write_plant(ctx, hw.plant_seq)
            msgs += self._save_assign(ctx, hw, assign_rows, warnings)
        # 배분 값
        values = {k: head.get(k) for k in ("disp_wc_seq", "crew_seq", "plan_start", "plan_end", "plan_shift",
                                           "dispatch_note")}
        todo = [seq for seq in targets if self._differs(s, s.get(WoWorkorder, seq), values)]
        if todo:
            if not _sy.has_func(ctx.user, "WO.DISPATCH", session=s):
                raise Forbidden("배분할 기능 권한(WO.DISPATCH)이 없습니다. 반장은 배정 인원과 작업 순서만 바꿉니다.")
            for seq in todo:
                need_write_plant(ctx, s.get(WoWorkorder, seq).plant_seq, "배분")
            r = wo_dispatch(todo, values, head.get("change_reason"), ctx.user, session=s)
            msgs.append(f"배분 {r['dispatched']}건, 배분변경 {r['changed']}건")
            warnings += r["warnings"]
        msg = (", ".join(msgs) or "바뀐 것이 없습니다") + "."
        if warnings:
            msg += " 경고: " + " / ".join(dict.fromkeys(warnings))
        return {"key": {"wo_seq": hw.wo_seq}, "message": msg}

    def _differs(self, s, w: WoWorkorder | None, v: dict) -> bool:
        if w is None:
            raise Invalid("없는 작업지시입니다. 다시 조회하십시오.")
        if status_nm(w.status, session=s) == "접수":
            return True
        return (w.disp_wc_seq != v["disp_wc_seq"] or w.crew_seq != v["crew_seq"] or w.plan_start != v["plan_start"]
                or w.plan_end != v["plan_end"] or w.plan_shift != v["plan_shift"]
                or (w.dispatch_note or None) != (v["dispatch_note"] or None))

    def _save_assign(self, ctx: ScreenContext, w: WoWorkorder, rows: list[dict], warnings: list[str]) -> list[str]:
        s = ctx.session
        added = released = blocked = 0
        for r in rows:
            st = r["_state"]
            if st == "D" and r.get("assign_seq"):
                a = s.get(WoAssign, int(r["assign_seq"]))
                if a is None or a.wo_seq != w.wo_seq:  # 행의 키가 머리 작업지시의 배정인지 대조한다([해제] 버튼과 같게)
                    raise Invalid("이 작업지시의 배정이 아닙니다. 다시 조회하십시오.")
                wo_assign_release(a.assign_seq, "해제", ctx.user, session=s)
                released += 1
            elif st == "A":
                res = wo_assign_add(w.wo_seq, int(r["worker_seq"]), r["role"], ctx.user, is_lead=truth(r.get("is_lead")),
                                    session=s)
                if not res["ok"]:
                    blocked += 1
                    warnings.append(f"배정 차단 — {res['message']}")
                else:
                    added += 1
                    if res["result"] == "경고":
                        warnings.append(res["message"])
            elif st == "U" and r.get("assign_seq"):
                a = s.get(WoAssign, int(r["assign_seq"]))
                if a is not None and a.wo_seq == w.wo_seq and truth(r.get("is_lead")) and not a.is_lead:
                    need_crew(ctx.user, w.crew_seq, "배정", session=s)
                    for o in s.scalars(select(WoAssign).where(WoAssign.wo_seq == w.wo_seq, WoAssign.is_lead == True)):  # noqa: E712
                        o.is_lead = False
                    a.is_lead = True
        s.flush()
        out = [f"배정 {added}명"]
        if released:
            out.append(f"해제 {released}명")
        if blocked:
            out.append(f"차단 {blocked}명")
        return out

    # ---------- 처리 ----------
    def _wo(self, ctx: ScreenContext, key: dict | None, *, write: bool = True) -> WoWorkorder:
        seq = (key or {}).get("wo_seq")
        w = ctx.session.get(WoWorkorder, int(seq)) if seq else None
        if w is None:
            raise Invalid("작업지시를 고르십시오.")
        need_grade(ctx, w)  # 8.3절: 조회·쓰기 모두
        if write:
            need_write_plant(ctx, w.plant_seq)
        return w

    def action_cancel(self, ctx, key, rows, params):
        w = self._wo(ctx, key)
        r = wo_dispatch_cancel(w.wo_seq, params.get("reason"), ctx.user, session=ctx.session)
        return {"message": f"{w.erp_wo_no} 배분을 취소했습니다(배정 해제 {r['released']}명)."}

    def action_recheck(self, ctx, key, rows, params):
        """[자격 다시 확인]: 고른 작업지시의 `용접사` 배정 모두를 지금 날짜로 다시 검사(계기 `배정`)."""
        w = self._wo(ctx, key)
        need_crew(ctx.user, w.crew_seq, "자격 확인", session=ctx.session)
        r = wo_assign_recheck(w.wo_seq, trigger="배정", user=ctx.user, session=ctx.session)
        return {"message": f"용접사 {r['checked']}명 확인: 차단 {r['blocked']}, 경고 {r['warned']}, 회복 {r['recovered']}."}

    def action_roster(self, ctx, key, rows, params):
        """[명단에서 추가]: 배분 작업반의 그날 명단(이미 배정된 사람 빼고)을 [배정 인원] 탭에 새 행으로 붙인다. 저장은 사용자가 한다."""
        s = ctx.session
        w = self._wo(ctx, key)
        crew = w.crew_seq
        if crew is None:
            raise Invalid("작업반을 먼저 배분하십시오(머리의 작업반).")
        released = _sy.code("2508", "해제", session=s)
        have = set(s.scalars(select(WoAssign.worker_seq).where(WoAssign.wo_seq == w.wo_seq,
                                                               WoAssign.assign_status != released)))
        new = [{"_state": "A", "worker_seq": m["worker_seq"], "role": _sy.code("2506", "작업자", session=s),
                "is_lead": False} for m in crew_members(crew, w.plan_start or clock.today(), session=s)
               if m["worker_seq"] not in have]
        fill_help(s, new, "worker_seq", "worker")
        return {"message": f"명단 {len(new)}명을 붙였습니다. 역할을 고르고 [자격 확인] 뒤 저장하십시오.", "rows": {"assign": new}}

    def action_other_crew(self, ctx, key, rows, params):
        """[다른 반 작업자]: 같은 공장의 POP 사용 작업자 한 사람을 새 행으로 붙인다."""
        s = ctx.session
        w = self._wo(ctx, key)
        wk = s.get(MdWorker, params.get("worker_seq")) if params.get("worker_seq") else None
        if wk is None or not wk.pop_yn or wk.plant_seq != w.plant_seq:
            raise Invalid("같은 공장의 POP 사용 작업자를 고르십시오.")
        new = [{"_state": "A", "worker_seq": wk.worker_seq, "role": params.get("role"), "is_lead": False,
                "from_other_crew": True}]
        fill_help(s, new, "worker_seq", "worker")
        return {"message": f"{wk.worker_name}을(를) 붙였습니다. 저장해야 배정됩니다.", "rows": {"assign": new}}

    def action_assign_check(self, ctx, key, rows, params):
        """[자격 확인](저장 전 검사, 7.8절): 고른(새) 행의 사람 × 역할을 검사한다. 용접 공정의 `용접사`만 04를 부른다. 검사 기록은 남고,
        차단이면 `WO-ASSIGN-BLOCKED`를 넣고 그 행을 넣지 말라고 알린다(저장해도 `wo_assign_add`가 다시 막는다)."""
        s = ctx.session
        w = self._wo(ctx, key)
        need_crew(ctx.user, w.crew_seq, "배정", session=s)
        if not rows:
            raise Invalid("확인할 배정 행을 고르십시오.")
        from ..dispatch_services import _blocked_notify

        out, results = [], []
        for r in rows:
            if not r.get("worker_seq") or not r.get("role"):
                continue
            wk = s.get(MdWorker, int(r["worker_seq"]))
            chk = wo_assign_check(w.wo_seq, int(r["worker_seq"]), r["role"], trigger="배정", checked_by=ctx.user.user_seq,
                                  session=s)
            name = wk.worker_name if wk else str(r["worker_seq"])
            if not chk["subject"]:
                out.append(f"{name}: 검사 대상 아님")
                results.append({"worker_seq": r["worker_seq"], "result": None})
                continue
            if chk["result"] == "차단":
                _blocked_notify(s, w, int(r["worker_seq"]), chk, ctx.user.user_seq, by_batch=False)
                out.append(f"{name}: 차단 — {chk['message']}")
            else:
                out.append(f"{name}: {chk['result']}" + (f" — {chk['message']}" if chk["result"] == "경고" else ""))
            results.append({"worker_seq": r["worker_seq"], "result": chk["result"], "message": chk["message"]})
        return {"message": " / ".join(out) or "확인할 행이 없습니다.", "result": {"checks": results}}

    def action_release(self, ctx, key, rows, params):
        s = ctx.session
        w = self._wo(ctx, key)
        seqs = [int(r["assign_seq"]) for r in rows if r.get("assign_seq")]
        if not seqs:
            raise Invalid("해제할 배정 행을 고르십시오(저장된 행).")
        for seq in seqs:
            a = s.get(WoAssign, seq)
            if a is None or a.wo_seq != w.wo_seq:
                raise Invalid("이 작업지시의 배정이 아닙니다. 다시 조회하십시오.")
            wo_assign_release(seq, params.get("reason"), ctx.user, session=s)
        return {"message": f"{len(seqs)}명을 해제했습니다."}

    # ---------- Jump ----------
    def _hrow(self, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("wo_seq"):
            raise Invalid("작업지시를 고르십시오.")
        return rows[0]

    def jump_to_board(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._hrow(rows)
        cond = {k: r.get(k) for k in ("plant_seq", "crew_seq") if r.get(k)}
        return {"program_id": "02-03", "cond": cond}

    def jump_to_receipt(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._hrow(rows)
        return {"program_id": "02-01", "cond": {"plant_seq": r.get("plant_seq"), "erp_wo_no": r.get("erp_wo_no")}}

    def jump_to_history(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._hrow(rows)
        w = ctx.session.get(WoWorkorder, int(r["wo_seq"]))
        start = w.first_recv_at.date() if w else clock.today()
        return {"program_id": "02-06", "cond": {"plant_seq": r.get("plant_seq"), "erp_wo_no": r.get("erp_wo_no"),
                                                "event_from": start.isoformat(), "event_to": clock.today().isoformat()}}
