"""04-05 용접사자격현황 (MES 04 5.13절, 7.4절). 조회 화면.

- 시트 한 줄 = (용접사, 프로세스). 기준일이 오늘이면 `wd_qual_state`를 그대로, 미래·지난 날짜면 7.4절 계산("그날까지 사용이 없을 때"의 상태, 02 배정 검사의 d2와 같은 계산).
- 상태 조건은 화면 틀이 `만료임박·만료·취소`를 미리 채운다(5.13절 기본값). 서버는 조건이 비어 오면(미리 채운 값을 지운 조회, API 호출) 모든 상태를 보인다. 첫 행 합계 = 상태별 인원.
- 공장★은 읽기 공장만(8.3절). 배정 작업지시 = 02의 배정(역할 `용접사`, 상태 `배정`) 중 그 프로세스를 쓰는 이음이 있는 열린 작업지시와 예정 시작.
"""

from __future__ import annotations

from collections import Counter

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ...md.models import MdPlant
from ...sy.services import code, code_name
from ..models import WdWpq
from ..qual_services import assigned_wos
from ._common import need_read_plant, plant_cond, truth
from ._qual_common import primary_crew, state_line, welder_scope

PID = "04-05"
DEFAULT_STATUS = "4503002,4503003,4503004"  # 만료임박·만료·취소(4503의 둘째~넷째, 5.13절 "기본 만료임박·만료·취소"). 화면 틀이 조건 칸에 미리 채운다

COLS = [
    F("welder_seq", "용접사", "int", hidden=True),
    F("stamp_no", "스탬프", readonly=True, width=70),
    F("worker_name", "성명", readonly=True, width=80),
    F("emp_no", "사번", readonly=True, width=90),
    F("cust_name", "소속", readonly=True, width=110),
    F("crew_name", "주 작업반", readonly=True, width=90),
    F("process", "프로세스", "code", major="4501", readonly=True, width=80),
    F("qual_state", "상태", "code", major="4503", readonly=True, width=80),
    F("last_used_date", "마지막 사용일", "date", readonly=True, width=100),
    F("last_used_src", "출처", "code", major="4506", readonly=True, width=80),
    F("expire_date", "만료일", "date", readonly=True, width=100),
    F("days_left", "남은 일수", "int", readonly=True, width=70),
    F("gov_wpq_no", "근거 WPQ", readonly=True, width=130),
    F("retest_plan_date", "재시험 예정일", "date", readonly=True, width=100),
    F("wo_text", "배정 작업지시(예정 시작)", readonly=True, width=240),
]


@screen(PID)
class QualStatusScreen(Screen):
    module = "wd"
    name = "용접사자격현황"
    kind = "조회"
    jumps = [
        Jump(id="to_welder", label="용접사등록", target="04-04", **{"from": "status"}),
        Jump(id="to_log", label="연속성기록", target="04-06", **{"from": "status"}),
    ]
    cond = [
        plant_cond(),
        F("base_date", "기준일", "date", default="today"),
        F("crew_seq", "작업반", "help", help="crew"),
        F("process", "프로세스", "code", major="4501"),
        F("status", "상태", "multi", major="4503", default=DEFAULT_STATUS),
        F("kind", "소속", "select", options=[{"value": "internal", "label": "내부"}, {"value": "external", "label": "외부"}]),
        F("assigned_only", "배정된 용접사만", "check"),
    ]
    sheets = [Sheet(id="status", label="용접사 자격 현황", key=["welder_seq", "process"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, total_row=True)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond.get("plant_seq"))
        base = cond.get("base_date") or clock.today()
        wanted = {x for x in str(cond.get("status") or "").split(",") if x}
        rows = []
        for w, wk in welder_scope(ctx, {"plant_seq": cond.get("plant_seq"), "kind": cond.get("kind")}):
            if cond.get("crew_seq"):
                c = primary_crew(s, wk.worker_seq, base)
                if c is None or c.crew_seq != int(cond["crew_seq"]):
                    continue
            for p in sorted(set(s.scalars(select(WdWpq.process).where(WdWpq.welder_seq == w.welder_seq)))):
                if cond.get("process") and p != cond["process"]:
                    continue
                ln = state_line(s, w, wk, p, base, with_wos=True)
                if wanted and ln["qual_state"] not in wanted:
                    continue
                if truth(cond.get("assigned_only")) and not assigned_wos(s, wk.worker_seq, code_name(p, session=s)):
                    continue
                rows.append(ln)
        cnt = Counter(code_name(r["qual_state"], session=s) for r in rows)
        total = {"stamp_no": " / ".join(f"{n} {cnt[n]}" for n in ("유효", "만료임박", "만료", "취소", "자격없음") if cnt[n]) or "0명"}
        return {"sheets": {"status": {"rows": rows, "total": total}}}

    def _plant(self, ctx: ScreenContext, rows: list[dict]) -> tuple[dict, dict]:
        if not rows or not rows[0].get("welder_seq"):
            raise Invalid("용접사 행을 먼저 고르십시오.")
        from ..models import WdWelder
        from ...md.models import MdWorker

        w = ctx.session.get(WdWelder, int(rows[0]["welder_seq"]))
        wk = ctx.session.get(MdWorker, w.worker_seq)
        p = ctx.session.get(MdPlant, wk.plant_seq)
        return ({"plant_seq": wk.plant_seq, "plant_cd": p.biz_unit_cd, "plant_nm": p.plant_name},
                {"welder_seq": w.welder_seq, "welder_cd": w.stamp_no, "welder_nm": wk.worker_name})

    def jump_to_welder(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        self._plant(ctx, rows)
        return {"key": {"welder_seq": int(rows[0]["welder_seq"])}}

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        plant, w = self._plant(ctx, rows)
        cond = {**plant, **w}
        if rows[0].get("process"):
            cond["process"] = rows[0]["process"]
        return {"cond": cond}
