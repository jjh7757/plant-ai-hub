"""02-03 작업지시관리 (MES 02 5.3절, 7.6절 순서 바꾸기, 7.9·7.10절 표시, 8.2·8.3절) — 왼쪽 트리 + 작업반별 작업 목록 + 아래 탭.

- 보드 모양을 공용 화면 틀의 시트로 담았다(`kind = "custom"`을 쓰지 않음, 12절): 왼쪽 시트 `tree`(워크센터 > 작업반을 한 줄씩: 워크센터,
  작업반, 반장, 오늘 조업 패턴, 건수 배분·진행·늦음)를 고르면 `key={crew_seq}`로 다시 조회해 오른쪽 시트 `list`(그 작업반의 작업 목록)를 준다.
  `list`의 행을 고르면 `key={wo_seq}`로 다시 조회해 아래 탭 [같은 생산계획]·[H 포인트]·[상태 이력]을 준다(위·아래 시트).
- 순서 바꾸기: 설계서의 `이동(▲▼, 끌어 놓기)` 열 대신 `작업 순서` 칸을 고쳐 [저장]한다. 서버는 그 작업반의 `배분`·`진행` 행 전체를
  (고친 순서 → 지금 순서 → 예정 시작 → 작업지시번호) 차례로 세워 `wo.sort_gap` 간격(10, 20, 30 …)으로 다시 매기고(`wo_resequence`),
  바뀐 행마다 배분 이력(순서변경)을 남긴다. `공정완료` 행은 목록에 보이되 순서 매기기에서 빠진다(표시 열에 `공정완료`).
- [순서 다시 매기기]: 지금 차례 그대로 간격만 다시 매긴다. 순서 바꾸기는 `WO.SEQ`(생산관리·반장). 반장은 자기가 반장인 작업반만(403) —
  화면 틀에 행별 회색 부품이 없어 서버가 막는다.
- 표시: 중단 ■ = ERP 중단 여부, H 대기 ◆ = 05 `hold_check`(조회 때 부름), 재작업 R, 늦음 `시작+n`·`종료+n`(7.10절). 배정 인원은 대표 + "외 n명",
  `자격만료`가 있으면 `자격만료` 열에 표시한다.
- 조회조건 기간(예정 기간이 겹치는 것)의 기본은 오늘 ~ 오늘 + `wo.board_days`: 비어 있으면 서버가 채운다. 예정 종료가 기간 앞에 지난
  `배분`·`진행` 행(종료늦음)도 넣는다 — 겹침만 보면 늦은 열린 작업이 보드에서 사라지기 때문이다(12절).
- 데이터 권한(8.3절): 읽기 공장, 등급이 열람 상한보다 높은 작업지시는 보이지 않는다.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import or_, select

from plant_common import clock
from plant_common.errors import Forbidden, Invalid
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, screen

from ....lookups import fill_help
from ...md.models import MdCrew, MdItem, MdWorker, MdWorkcenter
from ...sy import services as _sy
from ..dispatch_services import crew_day_kinds, crew_pattern, need_crew, wo_resequence
from ..models import WoPlan, WoStatusHist, WoWorkorder
from ..query_services import mark_text
from ..services import _hold_check, status_cd, status_nm, wo_assignees, wo_late_of, wo_siblings
from ._common import flag, need_grade, need_read_plant, plant_cond, scope, to_date

PID = "02-03"
STATES = ("접수", "배분", "진행", "공정완료", "완료", "취소")
DEFAULT_STATES = "배분,진행,공정완료"

TREE_COLS = [
    F("crew_seq", "작업반", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("wc_text", "워크센터", readonly=True, width=150),
    F("crew_text", "작업반", readonly=True, width=150),
    F("leader_nm", "반장", readonly=True, width=70),
    F("today_pattern", "오늘 조업", readonly=True, width=110),
    F("cnt_disp", "배분", "int", readonly=True, width=45),
    F("cnt_prog", "진행", "int", readonly=True, width=45),
    F("cnt_late", "늦음", "int", readonly=True, width=45),
]
LIST_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("crew_seq", "작업반", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("crew_text", "작업반", readonly=True, width=110),  # 엑셀은 모든 작업반의 작업 목록을 내보내므로 작업반을 적는다
    F("sort_no", "작업 순서", "int", width=65),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("status", "상태", "code", major="2501", readonly=True, width=65),
    F("mark", "표시", readonly=True, width=120),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=80),
    F("step_text", "순서", readonly=True, width=60),
    F("item_no", "품번", readonly=True, width=160),
    F("item_name", "품명", readonly=True, width=150),
    F("unit_name", "호기품명", readonly=True, width=150),
    F("plan_start", "예정 시작", "date", readonly=True, width=90),
    F("plan_end", "예정 종료", "date", readonly=True, width=90),
    F("plan_shift", "조업", "code", major="2505", readonly=True, width=55),
    F("assignee_text", "배정 인원", readonly=True, width=120),
    F("has_expired", "자격만료", "check", readonly=True, width=60),
    F("erp_plan_no", "생산계획번호", readonly=True, width=110),
    F("pjt_no", "프로젝트번호", readonly=True, width=110),
    F("ncr_no", "원부적합번호", readonly=True, width=110),
    F("dispatch_note", "배분 메모", readonly=True, width=180),
]
SIB_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("step_text", "순서", readonly=True, width=80),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=80),
    F("erp_wo_no", "작업지시번호", readonly=True, width=120),
    F("status", "상태", "code", major="2501", readonly=True, width=65),
    F("crew_seq", "작업반", "help", help="crew", readonly=True, width=90),
    F("plan_start", "예정 시작", "date", readonly=True, width=90),
    F("plan_end", "예정 종료", "date", readonly=True, width=90),
    F("hold_text", "H 대기", readonly=True, width=80),
]
HOLD_COLS = [
    F("row_no", "번호", "int", hidden=True),
    F("waiting", "대기 여부", "check", readonly=True, width=60),
    F("act_name", "검사 포인트", readonly=True, width=180),
    F("point_kind_nm", "포인트", readonly=True, width=60),
    F("proc_cd", "공정", readonly=True, width=60),
    F("wo_no", "작업지시번호", readonly=True, width=110),
    F("status_nm", "상태", readonly=True, width=70),
    F("req_at", "요청일", "datetime", readonly=True, width=140),
    F("message", "내용", readonly=True, width=240),
]
HIST_COLS = [
    F("hist_seq", "이력", "int", hidden=True),
    F("occurred_at", "일시", "datetime", readonly=True, width=140),
    F("event_kind", "사건", "code", major="2502", readonly=True, width=100),
    F("from_status", "이전 상태", "code", major="2501", readonly=True, width=70),
    F("to_status", "이후 상태", "code", major="2501", readonly=True, width=70),
    F("stop_text", "중단(이전 → 이후)", readonly=True, width=110),
    F("src_kind", "출처", readonly=True, width=65),
    F("result_no", "실적번호", readonly=True, width=110),
    F("reason", "사유", readonly=True, width=240),
]


def _states(cond: dict) -> list[str]:
    raw = cond.get("status")
    names = [x.strip() for x in str(raw if raw not in (None, "") else DEFAULT_STATES).split(",") if x.strip()]
    return [n for n in names if n in STATES] or list(DEFAULT_STATES.split(","))


def _period(s, cond: dict) -> tuple[date, date]:
    a = to_date(cond.get("plan_from")) or clock.today()
    b = to_date(cond.get("plan_to")) or (a + timedelta(days=_sy.env_int("wo.board_days", 14, session=s)))
    if a > b:
        raise Invalid("기간(부터)가 기간(까지)보다 늦습니다.")
    return a, b


@screen(PID)
class WoBoardScreen(Screen):
    module = "wo"
    name = "작업지시관리"
    kind = "처리"
    buttons = ["query", "save"]
    layout = Layout(left=["tree"], left_width=560)
    cond = [
        plant_cond(required=True),
        F("wc_seq", "워크센터", "help", help="wc"),
        F("crew_seq", "작업반", "help", help="crew"),
        F("plan_from", "기간(부터)", "date", default="today"),
        F("plan_to", "기간(까지)", "date"),
        F("status", "상태", "multi", options=[{"value": n, "label": n} for n in STATES], default=DEFAULT_STATES),
        F("only_stopped", "중단만", "check"),
        F("only_late", "늦음만", "check"),
        F("only_hold", "H 대기만", "check"),
        F("only_rework", "재작업만", "check"),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
    ]
    # 머리는 숨은 칸뿐: 고른 작업반·작업지시와, [출력]이 쓸 지금 기간(조회조건의 되울림)
    head = Head(key=["crew_seq"], fields=[F("crew_seq", "작업반", "int", hidden=True), F("wo_seq", "작업지시", "int", hidden=True),
                                          F("plant_seq", "공장", "int", hidden=True), F("plan_from", "기간(부터)", "date", hidden=True),
                                          F("plan_to", "기간(까지)", "date", hidden=True)])
    # `list`는 어느 탭에도 넣지 않는다(오른쪽에 늘 보이는 시트). 아래 탭 셋은 고른 행의 것이다.
    tabs = [Tab(id="sib", label="같은 생산계획", blocks=["sib"]), Tab(id="hold", label="H 포인트", blocks=["hold"]),
            Tab(id="hist", label="상태 이력", blocks=["hist"])]
    sheets = [
        Sheet(id="tree", label="워크센터 > 작업반", key=["crew_seq"], columns=TREE_COLS, select_query=True, editable=False,
              row_add=False, row_delete=False),
        Sheet(id="list", label="작업반별 작업 목록", key=["wo_seq"], columns=LIST_COLS, select_query=True, row_add=False,
              row_delete=False),
        Sheet(id="sib", label="같은 생산계획", key=["wo_seq"], columns=SIB_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="hold", label="H 포인트", key=["row_no"], columns=HOLD_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="hist", label="상태 이력", key=["hist_seq"], columns=HIST_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    actions = [Action(id="renumber", label="순서 다시 매기기", need="rw", scope="doc", action_cd="WO.SEQ")]
    jumps = [
        Jump(id="to_print", label="출력", target="02-08", from_="head"),
        Jump(id="to_dispatch", label="작업지시배분", target="02-02", from_="list"),
        Jump(id="to_history", label="작업지시이력조회", target="02-06", from_="list"),
    ]

    # ---------- 조회 ----------
    def _wos(self, ctx: ScreenContext, cond: dict, *, crew_seq: int | None = None) -> list[WoWorkorder]:
        s = ctx.session
        plant = cond.get("plant_seq")
        sc = scope(ctx)
        a, b = _period(s, cond)
        codes = [status_cd(n, session=s) for n in _states(cond)]
        opens = [status_cd(n, session=s) for n in ("배분", "진행")]
        q = select(WoWorkorder).where(WoWorkorder.plant_seq == plant, WoWorkorder.sec_grade.in_(sc.grades or ["-"]),
                                      WoWorkorder.status.in_(codes), WoWorkorder.crew_seq.is_not(None),
                                      WoWorkorder.plan_start <= b,
                                      # 예정 기간이 겹치는 것 + 예정 종료가 지난 열린(배분·진행) 작업지시(종료늦음, 12절)
                                      or_(WoWorkorder.plan_end >= a, WoWorkorder.status.in_(opens)))
        if crew_seq is not None:
            q = q.where(WoWorkorder.crew_seq == crew_seq)
        elif cond.get("crew_seq"):
            q = q.where(WoWorkorder.crew_seq == cond["crew_seq"])
        if cond.get("wc_seq"):
            q = q.where(WoWorkorder.disp_wc_seq == cond["wc_seq"])
        if cond.get("pjt_no"):
            q = q.where(WoWorkorder.pjt_no.contains(str(cond["pjt_no"]).strip()))
        if cond.get("unit_no"):
            q = q.where(WoWorkorder.unit_no.contains(str(cond["unit_no"]).strip()))
        if flag(cond, "only_stopped"):
            q = q.where(WoWorkorder.is_stopped == True)  # noqa: E712
        if flag(cond, "only_rework"):
            q = q.where(WoWorkorder.work_kind == _sy.code("6011", "재작업", session=s))
        wos = list(s.scalars(q))
        today = clock.today()
        if flag(cond, "only_late"):
            wos = [w for w in wos if (wo_late_of(w.wo_seq, today, session=s) or {}).get("late_name") != "정상"]
        if flag(cond, "only_hold"):
            wos = [w for w in wos if _hold_check(w.wo_seq, s)["waiting"]]
        return wos

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("wo_seq") and ctx.query_from == "list":
            w = s.get(WoWorkorder, int(key["wo_seq"]))
            if w is None or w.sec_grade not in scope(ctx).grades:
                raise Invalid("없는 작업지시이거나 볼 수 없는 등급입니다. 다시 조회하십시오.")
            need_read_plant(ctx, w.plant_seq)
            return {"head": {"crew_seq": w.crew_seq, "wo_seq": w.wo_seq, "plant_seq": w.plant_seq}, "sheets": {
                "sib": {"rows": self._sib_rows(s, w)}, "hold": {"rows": self._hold_rows(s, w)},
                "hist": {"rows": self._hist_rows(s, w)}}}
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        if key and key.get("crew_seq"):
            crew = s.get(MdCrew, int(key["crew_seq"]))
            if crew is None or crew.plant_seq != plant:
                raise Invalid("없는 작업반입니다. 다시 조회하십시오.")
            wos = self._wos(ctx, cond, crew_seq=crew.crew_seq)
            a, b = _period(s, cond)
            return {"head": {"crew_seq": crew.crew_seq, "wo_seq": None, "plant_seq": crew.plant_seq, "plan_from": a,
                             "plan_to": b}, "sheets": {
                "list": {"rows": self._list_rows(s, wos)}, "sib": {"rows": []}, "hold": {"rows": []}, "hist": {"rows": []}}}
        return {"head": None, "sheets": {"tree": {"rows": self._tree_rows(ctx, cond, plant)}}}

    def _tree_rows(self, ctx: ScreenContext, cond: dict, plant: int) -> list[dict]:
        s = ctx.session
        wos = self._wos(ctx, cond)
        today = clock.today()
        q = select(MdCrew).where(MdCrew.plant_seq == plant, MdCrew.use_yn == True)  # noqa: E712
        if cond.get("crew_seq"):
            q = q.where(MdCrew.crew_seq == cond["crew_seq"])
        if cond.get("wc_seq"):
            q = q.where(MdCrew.wc_seq == cond["wc_seq"])
        crews = list(s.scalars(q))
        wcs = {w.wc_seq: w for w in s.scalars(select(MdWorkcenter).where(MdWorkcenter.wc_seq.in_({c.wc_seq for c in crews} or [-1])))}
        by_crew: dict[int, list[WoWorkorder]] = {}
        for w in wos:
            by_crew.setdefault(w.crew_seq, []).append(w)
        rows = []
        for c in sorted(crews, key=lambda c: ((wcs.get(c.wc_seq).wc_cd if wcs.get(c.wc_seq) else ""), c.sort_order, c.crew_cd)):
            mine = by_crew.get(c.crew_seq, [])
            names = [status_nm(w.status, session=s) for w in mine]
            ld = s.get(MdWorker, c.leader_worker_seq) if c.leader_worker_seq else None
            wc = wcs.get(c.wc_seq)
            kinds = crew_day_kinds(c, today, session=s)
            rows.append({"crew_seq": c.crew_seq, "plant_seq": c.plant_seq,
                         "wc_text": f"{wc.wc_cd} {wc.wc_name}" if wc else None, "crew_text": f"{c.crew_cd} {c.crew_name}",
                         "leader_nm": ld.worker_name if ld else None,
                         "today_pattern": f"{crew_pattern(c.crew_seq, today, session=s)}" + ("" if kinds else " · 휴무"),
                         "cnt_disp": names.count("배분"), "cnt_prog": names.count("진행"),
                         "cnt_late": sum(1 for w in mine
                                         if (wo_late_of(w.wo_seq, today, session=s) or {}).get("late_name") != "정상")})
        return rows

    def _list_rows(self, s, wos: list[WoWorkorder]) -> list[dict]:
        today = clock.today()
        rework = _sy.code("6011", "재작업", session=s)
        expired = _sy.code("2508", "자격만료", session=s)
        wos = sorted(wos, key=lambda w: (status_nm(w.status, session=s) == "공정완료", w.sort_no is None, w.sort_no or 0,
                                         w.plan_start or date.max, w.erp_wo_no))
        rows = []
        crew_names: dict[int, str] = {}
        for w in wos:
            if w.crew_seq not in crew_names:
                c = s.get(MdCrew, w.crew_seq) if w.crew_seq else None
                crew_names[w.crew_seq] = f"{c.crew_cd} {c.crew_name}" if c else ""
            it, p = s.get(MdItem, w.item_seq), s.get(WoPlan, w.plan_seq)
            late = wo_late_of(w.wo_seq, today, session=s) or {}
            hold = _hold_check(w.wo_seq, s)
            st = status_nm(w.status, session=s)
            mark = mark_text(stopped=bool(w.is_stopped), hold=hold["waiting"], rework=w.work_kind == rework,
                             late_kind=late.get("late_name"), late_days=late.get("days"))
            if st == "공정완료":
                mark = ("공정완료 " + mark).strip()
            people = wo_assignees(w.wo_seq, session=s)
            lead = people[0]["worker_name"] if people else None
            text = (f"{lead} 외 {len(people) - 1}명" if len(people) > 1 else lead) if people else None
            step = str(w.step_no) if w.step_no is not None else f"재작업 {w.rework_step or ''}".strip()
            rows.append({"wo_seq": w.wo_seq, "crew_seq": w.crew_seq, "plant_seq": w.plant_seq, "crew_text": crew_names[w.crew_seq],
                         "sort_no": w.sort_no,
                         "erp_wo_no": w.erp_wo_no, "status": w.status, "mark": mark or None, "proc_seq": w.proc_seq,
                         "step_text": step, "item_no": it.item_no if it else None, "item_name": it.item_name if it else None,
                         "unit_name": p.unit_name if p else None, "plan_start": w.plan_start, "plan_end": w.plan_end,
                         "plan_shift": w.plan_shift, "assignee_text": text,
                         "has_expired": any(a["assign_status"] == expired for a in people),
                         "erp_plan_no": p.erp_plan_no if p else None, "pjt_no": w.pjt_no, "ncr_no": w.ncr_no,
                         "dispatch_note": w.dispatch_note})
        fill_help(s, rows, "proc_seq", "proc")
        return rows

    def _sib_rows(self, s, w: WoWorkorder) -> list[dict]:
        rows = []
        for r in wo_siblings(w.plan_seq, session=s):
            if r["step_no"] is not None:
                step = str(r["step_no"])
            else:
                step = f"  └ 재작업 {r['rework_step'] or ''}".rstrip()  # 원작업지시 아래에 들여 쓴다
            hold = _hold_check(r["wo_seq"], s)
            rows.append({"wo_seq": r["wo_seq"], "step_text": step, "proc_seq": r["proc_seq"], "erp_wo_no": r["erp_wo_no"],
                         "status": r["status"], "crew_seq": r["crew_seq"], "plan_start": r["plan_start"],
                         "plan_end": r["plan_end"], "hold_text": "◆ 대기" if hold["waiting"] else None})
        fill_help(s, rows, "proc_seq", "proc")
        fill_help(s, rows, "crew_seq", "crew")
        return rows

    def _hold_rows(self, s, w: WoWorkorder) -> list[dict]:
        h = _hold_check(w.wo_seq, s)
        if h.get("warn"):
            return [{"row_no": 1, "waiting": False, "message": h["warn"]}]
        if not h["points"]:
            return [{"row_no": 1, "waiting": h["waiting"], "message": h["message"] or "대기 없음"}]
        out = []
        for i, p in enumerate(h["points"], start=1):
            out.append({"row_no": i, "waiting": h["waiting"], "act_name": p.get("act_name"),
                        "point_kind_nm": p.get("point_kind_name") or _sy.code_name(p.get("point_kind"), session=s),
                        "proc_cd": p.get("proc_cd"), "wo_no": p.get("wo_no"),
                        "status_nm": p.get("status_name") or _sy.code_name(p.get("status"), session=s),
                        "req_at": p.get("req_at"), "message": h["message"] if i == 1 else None})
        return out

    def _hist_rows(self, s, w: WoWorkorder) -> list[dict]:
        return [{"hist_seq": h.hist_seq, "occurred_at": h.occurred_at, "event_kind": h.event_kind,
                 "from_status": h.from_status, "to_status": h.to_status,
                 "stop_text": f"{'켬' if h.stop_before else '끔'} → {'켬' if h.stop_after else '끔'}",
                 "src_kind": h.src_kind, "result_no": h.result_no, "reason": h.reason}
                for h in s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == w.wo_seq)
                                   .order_by(WoStatusHist.occurred_at, WoStatusHist.hist_seq))]

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        """[엑셀]: 조회조건에 든 모든 작업반의 작업 목록(5.3절 시트 `list`)을 작업반 순서대로 내보낸다(기본 구현은 왼쪽 트리만 낸다)."""
        s = ctx.session
        need_read_plant(ctx, cond.get("plant_seq"))
        rows: list[dict] = []
        for t in self._tree_rows(ctx, cond, cond.get("plant_seq")):
            rows += self._list_rows(s, self._wos(ctx, cond, crew_seq=t["crew_seq"]))
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    # ---------- 저장(순서) ----------
    def _crew_order(self, s, crew_seq: int, edited: dict[int, int | None]) -> list[int]:
        opens = [status_cd(n, session=s) for n in ("배분", "진행")]
        rows = list(s.scalars(select(WoWorkorder).where(WoWorkorder.crew_seq == crew_seq, WoWorkorder.status.in_(opens))))
        big = 10**9

        def k(w: WoWorkorder):
            new = edited.get(w.wo_seq, w.sort_no)
            return (new if new is not None else big, w.sort_no if w.sort_no is not None else big,
                    w.plan_start or date.max, w.erp_wo_no)

        return [w.wo_seq for w in sorted(rows, key=k)]

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not _sy.has_func(ctx.user, "WO.SEQ", session=s):
            raise Forbidden("작업 순서를 바꿀 기능 권한(WO.SEQ)이 없습니다.")
        rows = [r for r in sheets.get("list", []) if r.get("_state") == "U" and r.get("wo_seq")]
        if not rows:
            return {"key": {"crew_seq": (head or {}).get("crew_seq")}, "message": "바뀐 순서가 없습니다."}
        edited: dict[int, int | None] = {}
        crews: set[int] = set()
        for r in rows:
            w = s.get(WoWorkorder, int(r["wo_seq"]))
            if w is None:
                raise Invalid("없는 작업지시입니다. 다시 조회하십시오.")
            need_grade(ctx, w)  # 8.3절
            if status_nm(w.status, session=s) not in ("배분", "진행"):
                raise Invalid(f"{w.erp_wo_no}: {status_nm(w.status, session=s)} 행은 순서 매기기에서 빠집니다.")
            crews.add(w.crew_seq)
            edited[w.wo_seq] = r.get("sort_no")
        if len(crews) != 1:
            raise Invalid("순서 바꾸기는 한 작업반 안에서만 됩니다. 다른 작업반으로 옮기는 것은 02-02의 배분변경입니다.")
        crew_seq = crews.pop()
        crew = s.get(MdCrew, crew_seq)
        if crew.plant_seq not in _sy.data_scope(ctx.user, "공장", session=s)["write"]:
            raise Forbidden("이 공장의 저장 데이터 권한이 없습니다.")
        r = wo_resequence(crew_seq, self._crew_order(s, crew_seq, edited), ctx.user, session=s)
        return {"key": {"crew_seq": crew_seq}, "message": f"{crew.crew_cd} 작업 순서를 저장했습니다(바뀐 행 {r['changed']}건)."}

    def action_renumber(self, ctx, key, rows, params):
        s = ctx.session
        crew_seq = (key or {}).get("crew_seq")
        if not crew_seq:
            raise Invalid("왼쪽에서 작업반을 고르십시오.")
        crew = s.get(MdCrew, int(crew_seq))
        if crew is None:
            raise Invalid("없는 작업반입니다.")
        if crew.plant_seq not in _sy.data_scope(ctx.user, "공장", session=s)["write"]:
            raise Forbidden("이 공장의 저장 데이터 권한이 없습니다.")
        need_crew(ctx.user, crew.crew_seq, "순서를 바꾸", session=s)
        r = wo_resequence(crew.crew_seq, self._crew_order(s, crew.crew_seq, {}), ctx.user, session=s)
        return {"message": f"{crew.crew_cd} 작업 순서를 다시 매겼습니다(바뀐 행 {r['changed']}건)."}

    # ---------- Jump ----------
    def jump_to_print(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[출력]: 고른 작업반과 지금 기간으로 02-08 작업지시목록을 연다(02-08의 조회조건 `crew_cds`·`plan_from`·`plan_to`,
        공정완료도 보이는 02-03 기본 상태에 맞춰 `with_done`)."""
        r = rows[0] if rows else {}
        if not r.get("crew_seq"):
            raise Invalid("왼쪽에서 작업반을 고르십시오.")
        crew = ctx.session.get(MdCrew, int(r["crew_seq"]))
        cond = {"plant_seq": r.get("plant_seq") or (crew.plant_seq if crew else None), "crew_cds": crew.crew_cd if crew else None,
                "plan_from": r.get("plan_from"), "plan_to": r.get("plan_to"), "with_done": True}
        return {"program_id": "02-08", "cond": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in cond.items()
                                                if v not in (None, "")}}

    def jump_to_dispatch(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("작업지시를 고르십시오.")
        r = rows[0]
        w = ctx.session.get(WoWorkorder, int(r["wo_seq"]))
        return {"program_id": "02-02", "cond": {"plant_seq": r.get("plant_seq"), "status": status_nm(w.status, session=ctx.session),
                                                "wo_seqs": ",".join(str(x["wo_seq"]) for x in rows if x.get("wo_seq"))}}

    def jump_to_history(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("작업지시를 고르십시오.")
        r = rows[0]
        w = ctx.session.get(WoWorkorder, int(r["wo_seq"]))
        return {"program_id": "02-06", "cond": {"plant_seq": r.get("plant_seq"), "erp_wo_no": r.get("erp_wo_no"),
                                                "event_from": w.first_recv_at.date().isoformat(),
                                                "event_to": clock.today().isoformat()}}
