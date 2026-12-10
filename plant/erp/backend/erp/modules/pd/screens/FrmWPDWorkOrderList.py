"""작업지시조회 (ERP 04 5.3.4절, 7.1·7.4·7.8절) — 조회 화면.

- 시트의 앞 15열은 제품 열이고 뒤 열(순서·실적수량·프로젝트번호·호기품명·WBS·생산계획번호·원작업지시번호·MES전송상태·MES배분워크센터)은 우리 쪽 항목이다.
  `선택` 열은 화면 틀의 행 선택이라 정의에 두지 않는다. [작업지시서] 출력 버튼은 만들지 않는다.
- [중단]·[중단취소]: 고른 작업지시의 중단 여부를 바꾸고 IF-MES-02를 쌓는다(`plan_services.set_wo_stopped`). 완료·완료 되돌림은 실적·입고를
  저장하는 쪽이 `plan_services.refresh_completion`으로 한다(7.8절, 이 화면에 완료 버튼은 없다).
- Jump [작업실적]: 고른 작업지시로 작업실적입력(`FrmWPDWorkResult`)의 새 문서를 연다. [자재출고요청]: 프로젝트 작업지시는
  02 `FrmWPJMatOutReq`(프로젝트·호기·WBS·작업지시번호를 `init`으로), 표준품은 자재출고입력(2차)이라 막는다(4.2절).
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common import clock
from plant_common.errors import AppError, Conflict, Forbidden, Invalid
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...da.models import DaItem, DaItemClass
from ...pj import services as pj
from ...pj.models import PjWbs
from .. import plan_services as ps
from .. import req_services
from .. import rework_services as rw
from ..models import PdPlan, PdWorkorder

COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("is_stopped", "중단", "check", readonly=True, width=50),
    F("work_date", "작업예정일", "date", readonly=True, width=100),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("status", "진행상태", "code", major="6012", readonly=True, width=80),
    F("wc_seq", "워크센터", "help", help="wc", readonly=True, width=130),
    F("prod_dept_seq", "생산부서", "help", help="dept", readonly=True, width=110),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=100),
    F("work_kind", "작업구분", "code", major="6011", readonly=True, width=80),
    F("class_nm", "품목소분류", readonly=True, width=100),
    F("item_nm", "제품명", readonly=True, width=170),
    F("item_no", "제품번호", readonly=True, width=120),
    F("spec", "제품규격", readonly=True, width=130),
    F("routing_seq", "공정차수", "help", help="routing", readonly=True, width=110),
    F("wo_qty", "지시수량", "qty", readonly=True, width=90),
    F("step_no", "순서", "int", readonly=True, width=50),
    F("good_qty_sum", "실적수량", "qty", readonly=True, width=90),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=130),
    F("wbs_name", "WBS", readonly=True, width=130),
    F("plan_no", "생산계획번호", readonly=True, width=130),
    F("orig_wo_no", "원작업지시번호", readonly=True, width=120),
    F("mes_status", "MES전송상태", "code", major="6014", readonly=True, width=90),
    F("mes_wc_cd", "MES배분워크센터", readonly=True, width=110),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("wbs_key", "WBS키", hidden=True),
    F("plan_seq", "생산계획", "int", hidden=True),
    F("item_seq", "제품", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "int", hidden=True),
    F("orig_wo_seq", "원작업지시", "int", hidden=True),
]


@screen("FrmWPDWorkOrderList")
class WorkOrderListScreen(Screen):
    name = "작업지시조회"
    kind = "조회"
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit"),
        F("work_date_from", "작업예정일(부터)", "date"), F("work_date_to", "작업예정일(까지)", "date"),
        F("wo_no", "작업지시번호"), F("status", "진행상태", "code", major="6012"),
        F("wc_seq", "워크센터", "help", help="wc"), F("prod_dept_seq", "생산부서", "help", help="dept"),
        F("proc_seq", "공정", "help", help="proc"), F("work_kind", "작업구분", "code", major="6011"),
        F("item_name", "제품명"), F("item_no", "제품번호"), F("spec", "제품규격"),
        F("wo_date_from", "작업지시일(부터)", "date"), F("wo_date_to", "작업지시일(까지)", "date"),
    ]
    cond_more = [
        F("pjt_seq", "프로젝트", "help", help="pjt"), F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("wbs_name", "WBS"), F("mes_status", "MES전송상태", "code", major="6014"),
    ]
    sheets = [Sheet(id="list", label="작업지시", key=["wo_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    actions = [
        Action(id="stop", label="중단", scope="rows", ask="고른 작업지시를 중단하시겠습니까? MES에서 실적을 등록할 수 없게 됩니다."),
        Action(id="unstop", label="중단취소", scope="rows", ask="고른 작업지시의 중단을 취소하시겠습니까?"),
        # 설계서에 없는 버튼: MES가 거절한(MES전송상태 오류) 재작업 작업지시를 치우는 길이다. 작업지시취소(계획)는 재작업 작업지시를 가려 지울 수 없다
        Action(id="cancel_rework", label="재작업지시취소", scope="rows", ask="MES가 거절한 재작업 작업지시를 지우시겠습니까?", action_cd="PD.WO.CANCEL"),
    ]
    jumps = [
        Jump(id="to_result", label="작업실적", target="FrmWPDWorkResult", **{"from": "list"}),
        Jump(id="to_matout", label="자재출고요청", target="FrmWPJMatOutReq", **{"from": "list"}),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PdWorkorder).join(DaItem, DaItem.item_seq == PdWorkorder.item_seq)
             .order_by(PdWorkorder.work_date, PdWorkorder.wo_no))
        for f, col in (("biz_unit_seq", PdWorkorder.biz_unit_seq), ("status", PdWorkorder.status), ("wc_seq", PdWorkorder.wc_seq),
                       ("prod_dept_seq", PdWorkorder.prod_dept_seq), ("proc_seq", PdWorkorder.proc_seq),
                       ("work_kind", PdWorkorder.work_kind), ("pjt_seq", PdWorkorder.pjt_seq), ("unit_seq", PdWorkorder.unit_seq),
                       ("mes_status", PdWorkorder.mes_status)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if cond.get("work_date_from"):
            q = q.where(PdWorkorder.work_date >= cond["work_date_from"])
        if cond.get("work_date_to"):
            q = q.where(PdWorkorder.work_date <= cond["work_date_to"])
        if cond.get("wo_date_from"):
            q = q.where(PdWorkorder.wo_date >= cond["wo_date_from"])
        if cond.get("wo_date_to"):
            q = q.where(PdWorkorder.wo_date <= cond["wo_date_to"])
        if cond.get("wo_no"):
            q = q.where(PdWorkorder.wo_no.contains(cond["wo_no"]))
        if cond.get("item_name"):
            q = q.where(DaItem.item_name.contains(cond["item_name"]))
        if cond.get("item_no"):
            q = q.where(DaItem.item_no.contains(cond["item_no"]))
        if cond.get("spec"):
            q = q.where(DaItem.spec.contains(cond["spec"]))
        if cond.get("wbs_name"):
            like = cond["wbs_name"]
            q = q.where(PdWorkorder.wbs_key.in_(select(PjWbs.wbs_key).where(or_(PjWbs.wbs_name.contains(like), PjWbs.wbs_order.contains(like)))))
        if (vis := req_services.project_visible(s, ctx.user, PdWorkorder.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(w, c.name, None) for c in COLS if hasattr(w, c.name)} for w in s.scalars(q)]
        self._decorate(s, rows)
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    @staticmethod
    def _decorate(s, rows: list[dict]) -> None:
        fill_help(s, rows, "wc_seq", "wc")
        fill_help(s, rows, "prod_dept_seq", "dept")
        fill_help(s, rows, "proc_seq", "proc")
        fill_help(s, rows, "routing_seq", "routing")
        fill_help(s, rows, "item_seq", "item")
        req_services.fill_project_cols(s, rows)
        items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r["item_seq"] for r in rows})))}
        classes = {c.class_seq: c.class_name for c in s.scalars(select(DaItemClass).where(
            DaItemClass.class_seq.in_({i.class_s_seq for i in items.values()} - {None})))}
        plans = {p.plan_seq: p.plan_no for p in s.scalars(select(PdPlan).where(PdPlan.plan_seq.in_({r["plan_seq"] for r in rows} - {None})))}
        origs = {w.wo_seq: w.wo_no for w in s.scalars(select(PdWorkorder).where(
            PdWorkorder.wo_seq.in_({r.get("orig_wo_seq") for r in rows} - {None})))} if any(r.get("orig_wo_seq") for r in rows) else {}
        for r in rows:
            it = items.get(r["item_seq"])
            r["spec"] = it.spec if it else None
            r["class_nm"] = classes.get(it.class_s_seq) if it else None
            r["plan_no"] = plans.get(r["plan_seq"])
            r["orig_wo_no"] = origs.get(r.get("orig_wo_seq"))

    # ---------- 중단·중단취소 ----------
    def _stop(self, ctx: ScreenContext, rows: list[dict], stopped: bool) -> dict:
        s = ctx.session
        if not rows:
            raise Invalid("처리할 작업지시를 고르십시오.")
        changed, same, failed = 0, 0, []
        for r in rows:
            wo = s.get(PdWorkorder, int(r["wo_seq"])) if r.get("wo_seq") else None
            if wo is None:
                failed.append(f"{r.get('wo_no') or '?'}: 없는 작업지시입니다.")
                continue
            try:
                if wo.pjt_seq and not pj.has_project_access(s, wo.pjt_seq, ctx.user):
                    raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
                if ps.set_wo_stopped(s, wo, stopped):
                    changed += 1
                else:
                    same += 1
            except AppError as e:
                failed.append(f"{wo.wo_no}: {e}")
        label = "중단" if stopped else "중단취소"
        msg = f"{label}: {changed}건 처리(MES로 통지)"
        if same:
            msg += f", {same}건은 이미 그 상태"
        if failed:
            msg += f", {len(failed)}건 못 했습니다(" + "; ".join(failed) + ")"
        return {"message": msg, "result": {"changed": changed, "same": same, "failed": failed}}

    def action_stop(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._stop(ctx, rows, True)

    def action_unstop(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._stop(ctx, rows, False)

    def action_cancel_rework(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        if not rows:
            raise Invalid("처리할 작업지시를 고르십시오.")
        done, failed = [], []
        for r in rows:
            wo = s.get(PdWorkorder, int(r["wo_seq"])) if r.get("wo_seq") else None
            if wo is None:
                failed.append(f"{r.get('wo_no') or '?'}: 없는 작업지시입니다.")
                continue
            try:
                with s.begin_nested():
                    done.append(rw.cancel_rejected_rework(s, ctx.user, wo))
            except AppError as e:
                failed.append(f"{wo.wo_no}: {e}")
        msg = f"재작업지시취소: {len(done)}건 처리"
        if failed:
            msg += f", {len(failed)}건 못 했습니다(" + "; ".join(failed) + ")"
        return {"message": msg, "result": {"done": len(done), "wo_nos": done, "failed": failed}}

    # ---------- Jump ----------
    def _picked(self, ctx: ScreenContext, rows: list[dict]) -> list[PdWorkorder]:
        out = []
        for r in rows:
            wo = ctx.session.get(PdWorkorder, int(r["wo_seq"])) if r.get("wo_seq") else None
            if wo is None:
                raise Conflict("작업지시가 없습니다. 다시 조회하십시오.")
            req_services.forbid_project(ctx.session, ctx.user, wo.pjt_seq, "이 프로젝트에 대한 권한이 없습니다.")  # Jump init도 권한 없는 프로젝트를 막는다(7.1절)
            out.append(wo)
        if not out:
            raise Conflict("작업지시를 먼저 고르십시오.")
        return out

    def jump_to_result(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """작업실적입력(`FrmWPDWorkResult`)의 새 문서: 머리는 고른 첫 작업지시의 사업단위·생산부서·워크센터와 오늘 날짜, 시트 `sheet1`은 고른 작업지시들."""
        s = ctx.session
        wos = self._picked(ctx, rows)
        first = wos[0]
        head = {"biz_unit_seq": first.biz_unit_seq, "prod_dept_seq": first.prod_dept_seq, "work_date": clock.today(), "wc_seq": first.wc_seq}
        fill_help(s, [head], "biz_unit_seq", "biz_unit")
        sheet = [{"_state": "A", "wo_seq": w.wo_seq, "wo_no": w.wo_no, "wc_seq": w.wc_seq, "proc_seq": w.proc_seq, "item_seq": w.item_seq,
                  "wo_qty": w.wo_qty, "pjt_seq": w.pjt_seq, "unit_seq": w.unit_seq, "wbs_key": w.wbs_key} for w in wos]
        from ..result_services import fill_result_rows  # 작업실적입력(5.4.1절)의 시트 표시 칸(작업지시번호 코드도움 `wo_cd` 등)

        fill_result_rows(s, sheet)
        return {"init": {"head": head, "sheets": {"sheet1": sheet}}}

    def jump_to_matout(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """4.2절: 프로젝트 작업지시는 02 프로젝트자재출고요청입력으로. 시트 `items`에 프로젝트·호기·WBS·작업지시번호를 채운다."""
        s = ctx.session
        wos = self._picked(ctx, rows)
        if any(not w.pjt_seq for w in wos):
            raise Conflict("프로젝트가 없는 작업지시(표준품)의 자재출고는 자재출고입력(2차)에서 합니다. 프로젝트 작업지시만 고르십시오.")
        if len({w.pjt_seq for w in wos}) > 1:
            raise Conflict("프로젝트가 서로 다른 작업지시는 한 번에 자재출고를 요청할 수 없습니다.")
        user = ctx.user
        head = {"biz_unit_seq": wos[0].biz_unit_seq or user.biz_unit_seq, "req_date": clock.today(), "req_dept_seq": user.dept_seq,
                "req_emp_seq": user.emp_seq}
        sheet = [{"_state": "A", "pjt_seq": w.pjt_seq, "unit_seq": w.unit_seq, "wbs_key": w.wbs_key, "wo_seq": w.wo_seq, "wo_no": w.wo_no}
                 for w in wos]
        return {"init": {"head": head, "sheets": {"items": sheet}}}

