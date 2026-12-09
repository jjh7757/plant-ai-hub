"""06-12 작업반공정진행 (MES 06 5.12절, 7.17절, 8.3절). 제품의 모니터링 `작업반 공정진행`이라는 이름만 가져온 **조회 화면**이다(1.2절).

- 위 시트 `crews` = 작업반별 그날의 배분·진행·늦음·중단·H 대기·배정 차단과 03 실적 요약. 줄을 고르면(`select_query`, `key={crew_seq}`) 아래 시트 `wos`
  (작업지시)만 그 작업반의 것으로 다시 채운다. 고르지 않은 조회에서는 아래 시트에 조회조건에 든 모든 작업반의 작업지시를 보인다.
- 기준일이 **오늘 이후**이면 화면을 열 때 원본에서 계산하고(`calc_services`), **지난 날**이면 `rp_crew_day`·`rp_wo_day`를 읽는다(규칙 ②).
  그래서 오늘 늦음 숫자는 02-03·02-05와 같다(규칙 ① `wo_late_of`).
- ☐재작업지시 포함(기본 켬)을 끄면 작업지시 줄과 작업반의 배분·진행·늦음·중단·H 대기·배정 차단 수에서 재작업지시를 뺀다
  (공정완료·완료(그날) 수도 작업지시 줄에서 다시 센다). 03 실적 요약은 작업반 단위라 그대로다.
- ☐늦음만: 늦음이 있는 작업지시 줄과 늦음이 있는 작업반만. 작업반 조건을 비우고 로그인한 사람이 작업반 반장이면 그 작업반이 기본이다(서버 기본, 5.12절 조회조건).
- 데이터 권한(8.3절): 조회조건의 공장이 읽기 공장이 아니면 403. 행은 등급으로 거르지 않는다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...md.models import MdCrew
from ...sy import services as _sy
from ...wo.models import WoWorkorder
from ..calc_services import Snap, ZERO_COUNTS, crew_counts, crew_rows, wo_rows
from ._common import (
    base_day, calc_mode, flag, is_live, item_names, need_read_plant, plant_cond, proc_map, stored_crew_rows, stored_wo_rows,
    worker_names,
)

PID = "06-12"

CREW_COLS = [
    F("crew_seq", "작업반", "help", help="crew", readonly=True, width=110),
    F("plant_seq", "공장", "int", hidden=True),
    F("base_date", "기준일", "date", hidden=True),
    F("wc_seq", "워크센터", "help", help="wc", readonly=True, width=110),
    F("leader_name", "반장", readonly=True, width=80),
    F("shift_text", "그날 조업", readonly=True, width=80),
    F("wo_dispatched", "배분", "int", readonly=True, width=55),
    F("wo_in_progress", "진행", "int", readonly=True, width=55),
    F("wo_proc_done_day", "공정완료(그날)", "int", readonly=True, width=90),
    F("wo_done_day", "완료(그날)", "int", readonly=True, width=80),
    F("late_start", "시작늦음", "int", readonly=True, width=70),
    F("late_end", "종료늦음", "int", readonly=True, width=70),
    F("stopped", "중단", "int", readonly=True, width=55),
    F("hold_wait", "H 대기", "int", readonly=True, width=60),
    F("assign_blocked", "배정 자격 차단", "int", readonly=True, width=90),
    F("result_cnt", "실적 수", "int", readonly=True, width=65),
    F("work_mh", "작업공수", "qty", readonly=True, width=75),
    F("stop_min", "정지(분)", "int", readonly=True, width=65),
    F("open_results", "열린 작업", "int", readonly=True, width=70),
    F("calls_open", "호출 열림", "int", readonly=True, width=70),
    F("calls_done", "호출 완료", "int", readonly=True, width=70),
]
WO_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("crew_seq", "작업반", "help", help="crew", readonly=True, width=100),
    F("sort_no", "작업 순서", "int", readonly=True, width=65),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("kind_text", "작업구분", readonly=True, width=110),
    F("item_name", "품명", readonly=True, width=150),
    F("proc_text", "공정·순서", readonly=True, width=110),
    F("status", "상태", "code", major="2501", readonly=True, width=70),
    F("stopped", "중단", "check", readonly=True, width=45),
    F("plan_start", "예정 시작", "date", readonly=True, width=90),
    F("plan_end", "예정 종료", "date", readonly=True, width=90),
    F("late_kind", "늦음구분", "code", major="2510", readonly=True, width=80),
    F("late_days", "늦음 일수", "int", readonly=True, width=70),
    F("hold_wait", "H 대기", "check", readonly=True, width=55),
    F("joint_text", "이음 진척", readonly=True, width=110),
    F("progress_pct", "진행률(%)", "rate", readonly=True, width=80),
    F("result_cnt", "그날 실적 수", "int", readonly=True, width=85),
    F("work_mh", "그날 공수", "qty", readonly=True, width=75),
    F("last_result_at", "마지막 실적", "datetime", readonly=True, width=130),
    F("assign_text", "배정 인원", readonly=True, width=110),
]
HEAD = [
    F("base_date", "기준일", "date", readonly=True),
    F("calc_mode", "계산 방식", readonly=True),
    F("crew_cnt", "작업반 수", "int", readonly=True),
    F("wo_dispatched", "배분", "int", readonly=True),
    F("wo_in_progress", "진행", "int", readonly=True),
    F("late_start", "시작늦음", "int", readonly=True),
    F("late_end", "종료늦음", "int", readonly=True),
    F("stopped", "중단", "int", readonly=True),
    F("hold_wait", "H 대기", "int", readonly=True),
    F("assign_blocked", "배정 자격 차단", "int", readonly=True),
]


def default_crews(ctx: ScreenContext, plant_seq: int) -> list[int]:
    """작업반 조건이 비었을 때: 로그인한 사람이 반장인 작업반(그 공장). 없으면 전체."""
    emp = getattr(ctx.user, "emp_seq", None)
    if not emp:
        return []
    return list(ctx.session.scalars(select(MdCrew.crew_seq).where(MdCrew.plant_seq == plant_seq, MdCrew.leader_worker_seq == emp,
                                                                  MdCrew.use_yn == True)))  # noqa: E712


@screen(PID)
class CrewProgressScreen(Screen):
    module = "rp"
    name = "작업반공정진행"
    kind = "조회"
    cond = [
        plant_cond(required=True),
        F("base_date", "기준일", "date", required=True, default="today"),
        F("wc_seq", "워크센터", "help", help="wc"),
        F("crew_seq", "작업반", "help", help="crew"),
        F("late_only", "늦음만", "check"),
        F("include_rework", "재작업지시 포함", "check", default=True),
    ]
    head = Head(key=[], fields=HEAD)
    sheets = [
        Sheet(id="crews", label="작업반", key=["crew_seq"], columns=CREW_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True, select_query=True),
        Sheet(id="wos", label="작업지시", key=["wo_seq"], columns=WO_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True),
    ]
    jumps = [
        Jump(id="to_board", label="작업지시관리", target="02-03", from_="crews"),
        Jump(id="to_results", label="공정실적조회", target="03-01", from_="crews"),
        Jump(id="to_calls", label="관리자호출현황", target="03-04", from_="crews"),
        Jump(id="to_joints", label="이음현황조회", target="04-11", from_="wos"),
        Jump(id="to_req", label="검사요청현황", target="05-04", from_="wos"),
    ]

    # ---------- 조회 ----------
    def _load(self, ctx: ScreenContext, cond: dict, day: date):
        s = ctx.session
        plant = cond["plant_seq"]
        if is_live(day):
            snap = Snap(s, plant, day)
            wrows = wo_rows(snap)
            return wrows, crew_rows(snap, wrows), None
        crows = stored_crew_rows(s, plant, day)
        built = max((r["built_at"] for r in crows), default=None)
        return stored_wo_rows(s, plant, day), crows, built

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        day = base_day(cond)
        live = is_live(day)
        wrows, crows, built = self._load(ctx, cond, day)
        rework = flag(cond, "include_rework", True)
        late_only = flag(cond, "late_only")
        if not rework:
            wrows = [r for r in wrows if not r["is_rework"]]
        late_names = ("시작늦음", "종료늦음")
        # 조건: 워크센터·작업반(비우면 반장의 작업반이 기본)
        crew_filter = {int(cond["crew_seq"])} if cond.get("crew_seq") else set(default_crews(ctx, plant))
        crews = {c.crew_seq: c for c in s.scalars(select(MdCrew).where(MdCrew.plant_seq == plant))}
        if cond.get("wc_seq"):
            crows = [r for r in crows if r["wc_seq"] == int(cond["wc_seq"])]
        if crew_filter:
            crows = [r for r in crows if r["crew_seq"] in crew_filter]
        # 재작업지시를 뺀 숫자는 작업지시 줄에서 다시 센다(실적 요약은 작업반 단위라 그대로)
        counts = crew_counts(wrows, day)
        if not rework:  # 지난 날의 배정 차단 수는 작업지시 줄에 없어 집계의 값을 그대로 둔다
            keep = ("assign_blocked",) if not live else ()
            crows = [{**r, **counts.get(r["crew_seq"], ZERO_COUNTS), **{k: r[k] for k in keep}} for r in crows]
        if late_only:
            crows = [r for r in crows if r["late_start"] + r["late_end"] > 0]
        shown = {r["crew_seq"] for r in crows}
        wrows = [r for r in wrows if r["crew_seq"] in shown]
        if late_only:
            wrows = [r for r in wrows if r["late_name"] in late_names]
        names = worker_names(s, {crews[r["crew_seq"]].leader_worker_seq for r in crows if r["crew_seq"] in crews})
        for r in crows:
            c = crews.get(r["crew_seq"])
            r["base_date"] = day
            r["leader_name"] = names.get(c.leader_worker_seq) if c else None
        fill_help(s, crows, "crew_seq", "crew")
        fill_help(s, crows, "wc_seq", "wc")
        if key and key.get("crew_seq") is not None:  # 위 시트에서 고른 작업반 → 아래 작업지시만
            cs = int(key["crew_seq"])
            return {"head": None, "sheets": {"wos": self._wos(ctx, [r for r in wrows if r["crew_seq"] == cs], day)}}
        total = {"crew_seq": f"{len(crows)}개 작업반"}
        for k in ("wo_dispatched", "wo_in_progress", "wo_proc_done_day", "wo_done_day", "late_start", "late_end", "stopped", "hold_wait",
                  "assign_blocked", "result_cnt", "stop_min", "open_results", "calls_open", "calls_done"):
            total[k] = sum(int(r.get(k) or 0) for r in crows)
        total["work_mh"] = sum((r.get("work_mh") or 0 for r in crows), 0)
        head = {"base_date": day, "calc_mode": calc_mode(live, built), "crew_cnt": len(crows),
                **{k: total[k] for k in ("wo_dispatched", "wo_in_progress", "late_start", "late_end", "stopped", "hold_wait",
                                          "assign_blocked")}}
        return {"head": head, "sheets": {"crews": {"rows": crows, "total": total}, "wos": self._wos(ctx, wrows, day)}}

    def _wos(self, ctx: ScreenContext, wrows: list[dict], day: date) -> dict:
        s = ctx.session
        wos = {w.wo_seq: w for w in s.scalars(select(WoWorkorder).where(WoWorkorder.wo_seq.in_([r["wo_seq"] for r in wrows])))} if wrows else {}
        items = item_names(s, {w.item_seq for w in wos.values()})
        procs = proc_map(s)
        kinds = {k: _sy.code_name(k, session=s) for k in {w.work_kind for w in wos.values()}}
        rows = []
        for r in wrows:
            w = wos.get(r["wo_seq"])
            if w is None:
                continue
            p = procs.get(w.proc_seq)
            if r["is_rework"]:
                kind = f"R {w.ncr_no}" if w.ncr_no else "R"
            else:
                kind = kinds.get(w.work_kind) or ""
            if r["joint_total"] is not None:
                joint = f"용접 {r['joint_welded']}/{r['joint_total']}"
            elif r["nde_target"] is not None:
                joint = f"판정 {r['nde_judged']}/{r['nde_target']}"
            else:
                joint = ""
            lead = r.get("assign_lead") or ""
            n = r.get("assign_cnt") or 0
            rows.append({
                "wo_seq": w.wo_seq, "plant_seq": w.plant_seq, "crew_seq": r["crew_seq"], "sort_no": w.sort_no, "erp_wo_no": w.erp_wo_no,
                "kind_text": kind, "item_name": items.get(w.item_seq), "proc_text": f"{p.proc_cd} {p.proc_name} · {w.step_no}" if p and w.step_no
                else (f"{p.proc_cd} {p.proc_name}" if p else ""),
                "status": _sy.code("2501", r["status"], session=s), "stopped": r["stopped"], "plan_start": w.plan_start,
                "plan_end": w.plan_end, "late_kind": r["late_kind"], "late_days": r["late_days"], "hold_wait": r["hold_wait"],
                "joint_text": joint, "progress_pct": r["progress_pct"] if (r["joint_total"] is not None or r["nde_target"] is not None
                                                                          or r["status"] in ("공정완료", "완료")) else None,
                "result_cnt": r["result_cnt"], "work_mh": r["work_mh"], "last_result_at": r.get("last_result_at"),
                "assign_text": (f"{lead} 외 {n - 1}명" if n > 1 else lead) if n else "",
            })
        rows.sort(key=lambda r: (r["crew_seq"] or 0, r["sort_no"] if r["sort_no"] is not None else 10**9, r["erp_wo_no"]))
        fill_help(s, rows, "crew_seq", "crew")
        return {"rows": rows, "total": {"erp_wo_no": f"{len(rows)}건", "row_count": len(rows)}}

    # ---------- Jump (대상 화면의 조회조건 이름) ----------
    def _crew_row(self, rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("작업반 줄을 고르십시오.")
        return rows[0]

    def jump_to_board(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._crew_row(rows)
        return {"program_id": "02-03", "cond": {k: r[k] for k in ("plant_seq", "wc_seq", "crew_seq") if r.get(k)}}

    def jump_to_results(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._crew_row(rows)
        day = r.get("base_date") or clock.today()
        return {"program_id": "03-01", "cond": {"crew_seq": r["crew_seq"], "work_date_from": day, "work_date_to": day}}

    def jump_to_calls(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._crew_row(rows)
        day = r.get("base_date") or clock.today()
        return {"program_id": "03-04", "cond": {"crew_seq": r["crew_seq"], "call_from": day, "call_to": day}}

    def jump_to_joints(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("erp_wo_no"):
            raise Invalid("작업지시 줄을 고르십시오.")
        return {"program_id": "04-11", "cond": {"plant_seq": rows[0].get("plant_seq"), "erp_wo_no": rows[0]["erp_wo_no"]}}

    def jump_to_req(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("erp_wo_no"):
            raise Invalid("작업지시 줄을 고르십시오.")
        return {"program_id": "05-04", "cond": {"plant_seq": rows[0].get("plant_seq"), "erp_wo_no": rows[0]["erp_wo_no"]}}
