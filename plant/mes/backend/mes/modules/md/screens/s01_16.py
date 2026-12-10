"""01-16 공정정보조회 (MES 01 5.16절, 7.2절, 6.6절 `md_proc`·`md_routing`·`md_routing_step`·`md_workcenter`).

- 모두 읽기다(IF-MES-01로만 바뀐다). 탭 [공정], [공정흐름유형](왼쪽 `routing` + 오른쪽 `rstep`), [워크센터].
- [공정흐름유형] 탭: 왼쪽 목록의 행을 고르면 `key={routing_seq}`, `from="routing"`으로 다시 조회해 오른쪽 `rstep`만 준다(화면 정의 규격 2.5절, 탭마다 왼쪽).
- [워크센터] 탭: 사용 중인데 작업반이 하나도 없는 워크센터는 `작업반 없음 표시`(`no_crew`)가 참이다(작업지시를 배분할 곳이 없다). 그 행에서 Jump [작업반등록].
- 조회조건 `공장`(선택)은 [워크센터] 탭을 거른다. 워크센터는 읽기 공장의 것만 보인다(7.2절). 공정·공정흐름은 공장이 없는 기준이라 거르지 않는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.errors import NotFound
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ..models import MdCrew, MdCust, MdDept, MdProc, MdRouting, MdRoutingStep, MdWh, MdWorkcenter
from ._common import need_read_plant, plant_cond, plant_names, read_plants

PID = "01-16"

PROC_COLS = [
    F("proc_seq", "공정", "int", hidden=True),
    F("proc_cd", "공정코드", readonly=True, width=80),
    F("proc_name", "공정명", readonly=True, width=140),
    F("proc_abbr", "공정약명", readonly=True, width=100),
    F("is_proc_insp", "공정검사여부", "check", readonly=True, width=80),
    F("is_last_default", "최종공정여부(기본값)", "check", readonly=True, width=110),
    F("sort_no", "순서", "int", readonly=True, width=60),
    F("remark", "공정설명", readonly=True, width=300),
    F("use_yn", "사용여부", "check", readonly=True, width=60),
]
ROUTING_COLS = [
    F("routing_seq", "공정흐름유형", "int", hidden=True),
    F("routing_cd", "유형코드", readonly=True, width=90),
    F("routing_name", "유형명", readonly=True, width=130),
    F("routing_rev", "차수", readonly=True, width=50),
    F("rev_name", "차수명", readonly=True, width=110),
    F("use_yn", "사용여부", "check", readonly=True, width=60),
]
STEP_COLS = [
    F("step_no", "순서", "int", readonly=True, width=60),
    F("proc_cd", "공정", readonly=True, width=80),
    F("proc_name", "공정명", readonly=True, width=140),
    F("is_last", "최종공정여부", "check", readonly=True, width=80),
    F("remark", "비고", readonly=True, width=200),
]
WC_COLS = [
    F("wc_seq", "워크센터", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("wc_cd", "워크센터코드", readonly=True, width=100),
    F("wc_name", "워크센터명", readonly=True, width=150),
    F("wc_kind", "워크센터구분", "code", major="6010", readonly=True, width=90),
    F("plant_nm", "공장", readonly=True, width=110),
    F("prod_dept_nm", "생산부서", readonly=True, width=100),
    F("os_cust_nm", "외주거래처", readonly=True, width=140),
    F("field_wh_nm", "현장창고", readonly=True, width=110),
    F("day_capa_min", "1일 가용시간(분)", "int", readonly=True, width=100),
    F("use_yn", "사용여부", "check", readonly=True, width=60),
    F("crew_count", "작업반 수(MES)", "int", readonly=True, width=90),
    F("no_crew", "작업반 없음 표시", "check", readonly=True, width=100),
]


@screen(PID)
class ProcInfoScreen(Screen):
    module = "md"
    name = "공정정보조회"
    kind = "조회"
    cond = [plant_cond(required=False)]
    jumps = [Jump(id="to_crew", label="작업반등록", target="01-03", from_="wc")]
    tabs = [Tab(id="proc", label="공정", blocks=["proc"]),
            Tab(id="routing", label="공정흐름유형", blocks=["rstep"], left=["routing"]),
            Tab(id="wc", label="워크센터", blocks=["wc"])]
    sheets = [
        Sheet(id="proc", label="공정", key=["proc_seq"], columns=PROC_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="routing", label="공정흐름유형", key=["routing_seq"], columns=ROUTING_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="rstep", label="공정 순서", key=["step_no"], columns=STEP_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="wc", label="워크센터", key=["wc_seq"], columns=WC_COLS, editable=False, row_add=False, row_delete=False),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("routing_seq"):
            r = s.get(MdRouting, int(key["routing_seq"]))
            if r is None:
                raise NotFound("없는 공정흐름유형입니다. 다시 조회하십시오.")
            return {"head": None, "sheets": {"rstep": {"rows": self._steps(s, r.routing_seq)}}}
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        procs = [{"proc_seq": p.proc_seq, "proc_cd": p.proc_cd, "proc_name": p.proc_name, "proc_abbr": p.proc_abbr,
                  "is_proc_insp": p.is_proc_insp, "is_last_default": p.is_last_default, "sort_no": p.sort_no,
                  "remark": p.remark, "use_yn": p.use_yn}
                 for p in s.scalars(select(MdProc).order_by(MdProc.sort_no, MdProc.proc_cd))]
        routings = [{"routing_seq": r.routing_seq, "routing_cd": r.routing_cd, "routing_name": r.routing_name,
                     "routing_rev": r.routing_rev, "rev_name": r.rev_name, "use_yn": r.use_yn}
                    for r in s.scalars(select(MdRouting).order_by(MdRouting.routing_cd, MdRouting.routing_rev))]
        return {"head": None, "sheets": {"proc": {"rows": procs}, "routing": {"rows": routings},
                                         "wc": {"rows": self._wcs(ctx, plant)}}}

    def _steps(self, s, routing_seq: int) -> list[dict]:
        q = (select(MdRoutingStep, MdProc).join(MdProc, MdProc.proc_seq == MdRoutingStep.proc_seq)
             .where(MdRoutingStep.routing_seq == routing_seq, MdRoutingStep.erp_deleted == False)  # noqa: E712
             .order_by(MdRoutingStep.step_no))
        return [{"step_no": st.step_no, "proc_cd": p.proc_cd, "proc_name": p.proc_name, "is_last": st.is_last,
                 "remark": st.remark} for st, p in s.execute(q)]

    def _wcs(self, ctx: ScreenContext, plant: int | None) -> list[dict]:
        s = ctx.session
        q = select(MdWorkcenter).where(MdWorkcenter.plant_seq.in_(read_plants(ctx) or [-1])).order_by(MdWorkcenter.wc_cd)
        if plant:
            q = q.where(MdWorkcenter.plant_seq == plant)
        wcs = list(s.scalars(q))
        crews = {w: n for w, n in s.execute(select(MdCrew.wc_seq, func.count()).where(
            MdCrew.wc_seq.in_([w.wc_seq for w in wcs] or [-1]), MdCrew.use_yn == True).group_by(MdCrew.wc_seq))}  # noqa: E712
        plants = plant_names(s, {w.plant_seq for w in wcs})
        depts = {cd: nm for cd, nm in s.execute(select(MdDept.dept_cd, MdDept.dept_name))}
        custs = {c.cust_seq: c.cust_name for c in s.scalars(select(MdCust).where(
            MdCust.cust_seq.in_({w.os_cust_seq for w in wcs if w.os_cust_seq} or [-1])))}
        whs = {h.wh_seq: h.wh_name for h in s.scalars(select(MdWh).where(
            MdWh.wh_seq.in_({w.field_wh_seq for w in wcs if w.field_wh_seq} or [-1])))}
        rows = []
        for w in wcs:
            n = crews.get(w.wc_seq, 0)
            rows.append({"wc_seq": w.wc_seq, "plant_seq": w.plant_seq, "wc_cd": w.wc_cd, "wc_name": w.wc_name,
                         "wc_kind": w.wc_kind, "plant_nm": plants.get(w.plant_seq),
                         "prod_dept_nm": depts.get(w.prod_dept_cd, w.prod_dept_cd), "os_cust_nm": custs.get(w.os_cust_seq),
                         "field_wh_nm": whs.get(w.field_wh_seq), "day_capa_min": w.day_capa_min, "use_yn": w.use_yn,
                         "crew_count": n, "no_crew": bool(w.use_yn and n == 0)})
        return rows

    def jump_to_crew(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        cond = {k: r[k] for k in ("plant_seq", "wc_seq") if r.get(k)}
        return {"program_id": "01-03", "cond": cond}
