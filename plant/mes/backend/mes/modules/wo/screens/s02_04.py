"""02-04 작업지시조회 (MES 02 5.4절, 6.3절 `wo_workorder`, 7.10절, 8.3절).

- 조회 화면이다. 읽기만 한다(작업지시의 원천은 ERP, 배분은 02-02·02-03).
- 제품 열 이름은 그대로 두고 ERP 값을 담는다(5.4절 규칙 ①): `작업예정일` = ERP 작업예정일, `워크센터` = ERP 기본 워크센터,
  `진행상태` = ERP 진행상태(6012), `공정차수` = 공정흐름유형·차수(예 `CWELD 01`), `제품명/제품번호/제품규격` = 품명·품번·규격.
  MES가 정한 값(MES 상태·배분 워크센터·작업반·예정·조업·작업 순서)은 뒤 열이다.
- 취소된 작업지시는 ERP에서 지워졌으므로 진행상태가 비고 MES 상태 `취소`로 보인다(규칙 ②). 품목소분류는 `md_item.item_class_name`(규칙 ③).
- 데이터 권한(8.3절, 규칙 ④): 조회조건의 공장은 읽기 공장이어야 하고(403), 등급이 조회자의 열람 상한보다 높은 행은 보이지 않는다.
- 늦음은 저장하지 않고 조회 때 계산한다(`services.wo_late_of`, 기준일 = 오늘, 7.10절).
- 조회조건 `워크센터`의 기준 선택(`wc_basis`): `ERP`(기본)는 ERP 워크센터, `배분`은 배분 워크센터로 거른다.
- Jump: [작업실적] → 03-01 공정실적조회(고른 첫 작업지시. 03 5.13절 규칙 ①), [작업지시목록] → 02-08(고른 행의 작업지시번호 목록).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...md.models import MdDept, MdItem
from ..models import WoPlan, WoWorkorder
from ..query_services import late_text, lookups_of
from ..services import wo_late_of
from ._common import flag, need_read_plant, plant_cond, scope

PID = "02-04"

COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("is_stopped", "중단", "check", readonly=True, width=45),
    F("erp_work_date", "작업예정일", "date", readonly=True, width=95),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("erp_status", "진행상태", "code", major="6012", readonly=True, width=70),
    F("erp_wc_seq", "워크센터", "help", help="wc", readonly=True, width=110),
    F("prod_dept_nm", "생산부서", readonly=True, width=90),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=90),
    F("work_kind", "작업구분", "code", major="6011", readonly=True, width=80),
    F("item_class_name", "품목소분류", readonly=True, width=100),
    F("item_name", "제품명", readonly=True, width=160),
    F("item_no", "제품번호", readonly=True, width=110),
    F("spec", "제품규격", readonly=True, width=140),
    F("routing_text", "공정차수", readonly=True, width=90),
    F("wo_qty", "지시수량", "qty", readonly=True, width=80),
    F("status", "MES 상태", "code", major="2501", readonly=True, width=80),
    F("disp_wc_seq", "배분 워크센터", "help", help="wc", readonly=True, width=110),
    F("crew_seq", "작업반", "help", help="crew", readonly=True, width=100),
    F("plan_start", "예정 시작", "date", readonly=True, width=95),
    F("plan_end", "예정 종료", "date", readonly=True, width=95),
    F("plan_shift", "조업", "code", major="2505", readonly=True, width=60),
    F("sort_no", "작업 순서", "int", readonly=True, width=70),
    F("step_no", "순서", "int", readonly=True, width=50),
    F("is_last_proc", "최종공정", "check", readonly=True, width=65),
    F("late_text", "늦음", readonly=True, width=70),
    F("late_kind", "늦음구분", "code", major="2510", readonly=True, hidden=True),
    F("late_days", "늦음 일수", "int", readonly=True, hidden=True),
    F("erp_plan_no", "생산계획번호", readonly=True, width=110),
    F("pjt_no", "프로젝트번호", readonly=True, width=110),
    F("unit_name", "호기품명", readonly=True, width=140),
    F("wbs_text", "WBS", readonly=True, width=140),
    F("orig_erp_wo_no", "원작업지시번호", readonly=True, width=110),
    F("ncr_no", "원부적합번호", readonly=True, width=110),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("first_recv_at", "수신일시", "datetime", readonly=True, width=140),
]


def order_select(ctx: ScreenContext, cond: dict):
    """02-04의 조회조건으로 거른 작업지시 select(공장 권한·등급은 이미 걸었다). `늦음만`은 행을 만든 뒤 거른다."""
    s = ctx.session
    sc = scope(ctx)
    plant = cond["plant_seq"]
    q = (select(WoWorkorder).join(WoPlan, WoPlan.plan_seq == WoWorkorder.plan_seq)
         .join(MdItem, MdItem.item_seq == WoWorkorder.item_seq)
         .where(WoWorkorder.plant_seq == plant, WoWorkorder.sec_grade.in_(sc.grades or ["-"])))
    c = cond.get
    if c("work_date_from"):
        q = q.where(WoWorkorder.erp_work_date >= c("work_date_from"))
    if c("work_date_to"):
        q = q.where(WoWorkorder.erp_work_date <= c("work_date_to"))
    if c("erp_wo_no"):
        q = q.where(WoWorkorder.erp_wo_no.contains(str(c("erp_wo_no")).strip()))
    if c("erp_status"):
        q = q.where(WoWorkorder.erp_status == c("erp_status"))
    if c("wc_seq"):
        col = WoWorkorder.disp_wc_seq if c("wc_basis") == "배분" else WoWorkorder.erp_wc_seq
        q = q.where(col == c("wc_seq"))
    if c("prod_dept_seq"):
        cds = list(s.scalars(select(MdDept.dept_cd).where(MdDept.dept_seq == c("prod_dept_seq"))))
        q = q.where(WoWorkorder.prod_dept_cd.in_(cds or ["-"]))
    if c("proc_seq"):
        q = q.where(WoWorkorder.proc_seq == c("proc_seq"))
    if c("work_kind"):
        q = q.where(WoWorkorder.work_kind == c("work_kind"))
    if c("item_name"):
        q = q.where(MdItem.item_name.contains(str(c("item_name")).strip()))
    if c("item_no"):
        q = q.where(MdItem.item_no.contains(str(c("item_no")).strip()))
    if c("spec"):
        q = q.where(MdItem.spec.contains(str(c("spec")).strip()))
    if c("wo_date_from"):
        q = q.where(WoWorkorder.wo_date >= c("wo_date_from"))
    if c("wo_date_to"):
        q = q.where(WoWorkorder.wo_date <= c("wo_date_to"))
    # 추가조회조건
    if c("status"):
        q = q.where(WoWorkorder.status == c("status"))
    if c("crew_seq"):
        q = q.where(WoWorkorder.crew_seq == c("crew_seq"))
    if c("plan_from") or c("plan_to"):  # 예정 기간이 겹치는 것(배분되지 않은 작업지시는 예정이 없어 빠진다)
        q = q.where(WoWorkorder.plan_start.is_not(None), WoWorkorder.plan_end.is_not(None))
        if c("plan_to"):
            q = q.where(WoWorkorder.plan_start <= c("plan_to"))
        if c("plan_from"):
            q = q.where(WoWorkorder.plan_end >= c("plan_from"))
    if c("pjt_no"):
        q = q.where(WoWorkorder.pjt_no.contains(str(c("pjt_no")).strip()))
    if c("unit_no"):
        q = q.where(WoWorkorder.unit_no.contains(str(c("unit_no")).strip()))
    if c("erp_plan_no"):
        q = q.where(WoPlan.erp_plan_no.contains(str(c("erp_plan_no")).strip()))
    if flag(cond, "stopped_only"):
        q = q.where(WoWorkorder.is_stopped == True)  # noqa: E712
    if flag(cond, "rework_only"):
        q = q.where(WoWorkorder.work_kind == code("6011", "재작업", session=s))
    return q.order_by(WoWorkorder.erp_work_date, WoWorkorder.erp_wo_no)


@screen(PID)
class WoQueryScreen(Screen):
    module = "wo"
    name = "작업지시조회"
    kind = "조회"
    cond = [
        plant_cond(required=True),
        F("work_date_from", "작업예정일(부터)", "date"),
        F("work_date_to", "작업예정일(까지)", "date"),
        F("erp_wo_no", "작업지시번호"),
        F("erp_status", "진행상태", "code", major="6012"),
        F("wc_seq", "워크센터", "help", help="wc"),
        F("wc_basis", "워크센터 기준", "select", options=[{"value": "ERP", "label": "ERP"}, {"value": "배분", "label": "배분"}],
          default="ERP"),
        F("prod_dept_seq", "생산부서", "help", help="dept"),
        F("proc_seq", "공정", "help", help="proc"),
        F("work_kind", "작업구분", "code", major="6011"),
        F("item_name", "제품명"),
        F("item_no", "제품번호"),
        F("spec", "제품규격"),
        F("wo_date_from", "작업지시일(부터)", "date"),
        F("wo_date_to", "작업지시일(까지)", "date"),
    ]
    cond_more = [
        F("status", "MES 상태", "code", major="2501"),
        F("crew_seq", "작업반", "help", help="crew"),
        F("plan_from", "예정 기간(부터)", "date"),
        F("plan_to", "예정 기간(까지)", "date"),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("erp_plan_no", "생산계획번호"),
        F("stopped_only", "중단만", "check"),
        F("late_only", "늦음만", "check"),
        F("rework_only", "재작업만", "check"),
    ]
    sheets = [Sheet(id="orders", label="작업지시", key=["wo_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True)]
    jumps = [
        Jump(id="to_work_result", label="작업실적", target="03-01", from_="orders"),
        Jump(id="to_print", label="작업지시목록", target="02-08", from_="orders"),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond.get("plant_seq"))
        wos = list(s.scalars(order_select(ctx, cond)))
        today = clock.today()
        lates = {w.wo_seq: wo_late_of(w.wo_seq, today, session=s) for w in wos}
        if flag(cond, "late_only"):
            wos = [w for w in wos if lates[w.wo_seq]["late_name"] != "정상"]
        lk = lookups_of(s, wos)
        rows = []
        for w in wos:
            late = lates[w.wo_seq]
            item, plan = lk.items.get(w.item_seq), lk.plans.get(w.plan_seq)
            rt = lk.routings.get(w.routing_seq)
            rows.append({
                "wo_seq": w.wo_seq, "plant_seq": w.plant_seq, "is_stopped": w.is_stopped, "erp_work_date": w.erp_work_date,
                "erp_wo_no": w.erp_wo_no, "erp_status": w.erp_status, "erp_wc_seq": w.erp_wc_seq,
                "prod_dept_nm": lk.depts.get(w.prod_dept_cd, w.prod_dept_cd), "proc_seq": w.proc_seq, "work_kind": w.work_kind,
                "item_class_name": item.item_class_name if item else None, "item_name": item.item_name if item else None,
                "item_no": item.item_no if item else None, "spec": item.spec if item else None,
                "routing_text": f"{rt.routing_cd} {rt.routing_rev}" if rt else None, "wo_qty": w.wo_qty, "status": w.status,
                "disp_wc_seq": w.disp_wc_seq, "crew_seq": w.crew_seq, "plan_start": w.plan_start, "plan_end": w.plan_end,
                "plan_shift": w.plan_shift, "sort_no": w.sort_no, "step_no": w.step_no, "is_last_proc": w.is_last_proc,
                "late_text": late_text(late["late_name"], late["days"]), "late_kind": late["late_kind"], "late_days": late["days"],
                "erp_plan_no": plan.erp_plan_no if plan else None, "pjt_no": w.pjt_no,
                "unit_name": plan.unit_name if plan else None,
                "wbs_text": " ".join(x for x in (plan.wbs_no, plan.wbs_name) if x) if plan else None,
                "orig_erp_wo_no": lk.origs.get(w.orig_wo_seq), "ncr_no": w.ncr_no, "sec_grade": w.sec_grade,
                "first_recv_at": w.first_recv_at,
            })
        for field, kind in (("erp_wc_seq", "wc"), ("disp_wc_seq", "wc"), ("proc_seq", "proc"), ("crew_seq", "crew")):
            fill_help(s, rows, field, kind)
        total = {"erp_wo_no": f"합계 {len(rows)}건", "wo_qty": sum((w.wo_qty for w in wos), Decimal(0)), "row_count": len(rows)}
        return {"head": None, "sheets": {"orders": {"rows": rows, "total": total}}}

    # ---------- Jump ----------
    def jump_to_work_result(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[작업실적]: 고른 작업지시(첫 행)로 03-01 공정실적조회를 연다. 03-01의 조회조건 이름은 `plant_seq`·`erp_wo_no`로 추정했다."""
        if not rows:
            raise Invalid("작업실적을 볼 작업지시를 고르십시오.")
        r = rows[0]
        return {"program_id": "03-01", "cond": {"plant_seq": r.get("plant_seq"), "erp_wo_no": r.get("erp_wo_no")}}

    def jump_to_print(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[작업지시목록]: 고른 행의 작업지시번호를 02-08 조회조건 `wo_nos`에 넣어 연다(5.8절 "여는 곳")."""
        nos = [r["erp_wo_no"] for r in rows if r.get("erp_wo_no")]
        if not nos:
            raise Invalid("출력할 작업지시를 고르십시오.")
        return {"program_id": "02-08", "cond": {"plant_seq": rows[0].get("plant_seq"), "wo_nos": ",".join(nos)}}
