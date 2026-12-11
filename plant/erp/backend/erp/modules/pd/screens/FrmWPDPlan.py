"""주간생산계획입력 (ERP 04 5.3.3절, 7.1·7.3·7.4절) — 시트만 있는 입력·처리 화면.

- 시트(머리 없음): 한 줄이 생산계획 한 건(`pd_plan`). 직접 입력하거나 [생산계획가져오기]·생산의뢰입력의 Jump로 의뢰 행에서 만든다.
  `선택` 열은 화면 틀의 행 선택이라 정의에 두지 않는다. `반제품 생산계획 생성`·`품목별가용재고조회`는 2차라 만들지 않는다.
- 저장 규칙: 확정된 계획은 비고·생산중단만 고칠 수 있고(확정 잠금), 확정되었거나 작업지시가 있는 계획은 지울 수 없다. 의뢰 행에서 온 계획은
  품목·프로젝트·호기를 바꿀 수 없고 계획수량 합이 의뢰수량을 넘을 수 없다. 프로젝트 행은 `validate_project_ref`(확정 프로젝트만, 7.1절).
  저장·삭제 때 의뢰 행의 계획수량·진행상태를 다시 세고 02의 재료자원 진행수량 갱신을 부른다(7.2절).
  `생산중단`을 바꿔 저장하면 그 계획의 모든 작업지시에 중단을 켜고 끄고 IF-MES-02를 쌓는다.
- 처리 버튼은 고른 행마다 따로 처리하고 못 하는 행은 사유를 돌려준다: [일괄확정처리]·[일괄확정취소](7.3절, Action권한 `PD.PLAN.CONFIRM`),
  [작업지시생성](7.4절), [작업지시취소](7.4절, Action권한 `PD.WO.CANCEL`, MES가 받아들여야 지워진다), [재료자원변경확인].
- MES전송상태 열은 그 계획의 작업지시들 가운데 가장 덜 끝난 상태(`오류` > `미전송` > `전송` > `수신확인`)다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select

from plant_common.codes import code
from plant_common.errors import AppError, Conflict, Errors, Forbidden, Invalid
from plant_common.numbering import next_no
from plant_common.screen import Action, ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ...da.models import DaItem
from ...pj import services as pj
from ...pj.models import PjWbs
from .. import plan_services as ps
from .. import req_services
from ..models import PdPlan, PdReq, PdReqRow, PdWorkorder

COLS = [
    F("plan_seq", "생산계획", "int", hidden=True),
    F("is_confirmed", "확정", "check", readonly=True, width=50),
    F("is_wo_created", "작업지시생성", "check", readonly=True, width=80),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit", width=100),
    F("req_no", "생산의뢰번호", readonly=True, width=120),
    F("plan_no", "생산계획번호", readonly=True, width=130),
    F("is_semi_target", "반제품생산계획대상", "check", readonly=True, width=100),
    F("item_seq", "품명", "help", help="item", required=True, width=180),
    F("item_no", "품번", readonly=True, width=120),
    F("routing_seq", "공정차수", "help", help="routing", width=120),
    F("plan_qty", "생산계획수량", "qty", required=True, width=100),
    F("plan_start", "생산계획시작일", "date", width=110),
    F("plan_end", "생산계획완료일", "date", width=110),
    F("due_date", "납기일", "date", width=110),
    F("prod_dept_seq", "생산부서", "help", help="dept", width=120),
    F("remark", "특이사항", width=160),
    F("is_stopped", "생산중단", "check", width=70),
    F("pjt_seq", "프로젝트", "help", help="pjt", width=150),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", help_ctx=["pjt_seq"], width=130,
      help_map={"pj_unit_seq": "unit_seq", "pj_unit_cd": "pj_unit_no", "pj_unit_nm": "unit_nm"}),
    F("pj_unit_no", "호기품번", readonly=True, width=120),
    F("wbs_key", "WBS키", hidden=True),
    F("wbs_name", "WBS", readonly=True, width=140),
    F("mes_status", "MES전송상태", "code", major="6014", readonly=True, width=90),
    F("src_kind", "원천구분", "code", major="6017", hidden=True, readonly=True),
    F("req_seq", "생산의뢰", "int", hidden=True, key_edit=True),
    F("req_serl", "생산의뢰 행", "int", hidden=True, key_edit=True),
    F("src_changed", "재료자원변경", "check", hidden=True, readonly=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
# 확정된 계획에서 고칠 수 없는 칸(확정 잠금, 4.4절)
LOCKED_WHEN_CONFIRMED = ("biz_unit_seq", "item_seq", "routing_seq", "plan_qty", "plan_start", "plan_end", "due_date", "prod_dept_seq",
                         "pjt_seq", "unit_seq", "wbs_key")
# 의뢰 행에서 온 계획이 의뢰와 같아야 하는 칸
FROM_REQ_SAME = ("item_seq", "pjt_seq", "unit_seq", "wbs_key")
MES_ORDER = ["오류", "미전송", "전송", "수신확인"]  # 계획의 대표 전송상태를 고르는 우선순위


@screen("FrmWPDPlan")
class PlanScreen(Screen):
    name = "주간생산계획입력"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit"),
        F("plan_end_from", "생산계획완료일(부터)", "date"), F("plan_end_to", "생산계획완료일(까지)", "date"),
        F("plan_no", "생산계획번호"), F("src_kind", "원천구분", "code", major="6017"),
        F("item_name", "품명"), F("item_no", "품번"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
    ]
    sheets = [Sheet(id="sheet1", label="주간생산계획", key=["plan_seq"], columns=COLS)]
    actions = [
        Action(id="get_req", label="생산계획가져오기", scope="none", params=[
            F("agg_from", "집계기간(부터)", "date", required=True), F("agg_to", "집계기간(까지)", "date", required=True),
            F("use_req", "생산의뢰", "check", default=True)]),
        Action(id="confirm", label="일괄확정처리", scope="rows", ask="고른 계획을 확정하시겠습니까?", action_cd="PD.PLAN.CONFIRM"),
        Action(id="unconfirm", label="일괄확정취소", scope="rows", ask="고른 계획의 확정을 취소하시겠습니까?", action_cd="PD.PLAN.CONFIRM"),
        Action(id="create_wo", label="작업지시생성", scope="rows", ask="고른 계획으로 작업지시를 만들어 MES로 보냅니다."),
        Action(id="cancel_wo", label="작업지시취소", scope="rows", ask="고른 계획의 작업지시를 취소하시겠습니까?", action_cd="PD.WO.CANCEL"),
        Action(id="check_src", label="재료자원변경확인", scope="rows"),
    ]
    change_log = ChangeLog(tables=["pd_plan"], key="plan_seq")

    def change_log_check(self, s, user, table: str, key: str) -> None:
        """변경내역도 그 생산계획의 프로젝트 데이터 권한을 따른다(7.1·8.3절)."""
        try:
            seq = int(str(key).split(",")[0])
        except ValueError:
            raise Forbidden("이 키의 변경내역은 볼 수 없습니다.") from None
        plan = s.get(PdPlan, seq)
        if plan is not None:
            req_services.forbid_project(s, user, plan.pjt_seq)
        elif pj.accessible_pjt_seqs(s, user) is not None:
            raise Forbidden("이 생산계획의 변경내역을 볼 권한이 없습니다.")

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(PdPlan).join(DaItem, DaItem.item_seq == PdPlan.item_seq).order_by(PdPlan.plan_end, PdPlan.plan_no)
        if cond.get("biz_unit_seq"):
            q = q.where(PdPlan.biz_unit_seq == cond["biz_unit_seq"])
        if cond.get("plan_end_from"):
            q = q.where(PdPlan.plan_end >= cond["plan_end_from"])
        if cond.get("plan_end_to"):
            q = q.where(PdPlan.plan_end <= cond["plan_end_to"])
        if cond.get("plan_no"):
            q = q.where(PdPlan.plan_no.contains(cond["plan_no"]))
        if cond.get("src_kind"):
            q = q.where(PdPlan.src_kind == cond["src_kind"])
        if cond.get("item_name"):
            q = q.where(DaItem.item_name.contains(cond["item_name"]))
        if cond.get("item_no"):
            q = q.where(DaItem.item_no.contains(cond["item_no"]))
        if cond.get("pjt_seq"):
            q = q.where(PdPlan.pjt_seq == cond["pjt_seq"])
        if cond.get("unit_seq"):
            q = q.where(PdPlan.unit_seq == cond["unit_seq"])
        if (vis := req_services.project_visible(s, ctx.user, PdPlan.pjt_seq)) is not None:
            q = q.where(vis)
        plans = list(s.scalars(q))
        rows = [{c.name: getattr(p, c.name, None) for c in COLS} for p in plans]
        status = _mes_status_by_plan(s, [p.plan_seq for p in plans])
        for r in rows:
            r["mes_status"] = status.get(r["plan_seq"])
        ps.fill_plan_rows(s, rows)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        req_keys: set[tuple[int, int]] = set()
        planned_new: dict[tuple[int, int], Decimal] = {}  # 이번 저장에서 새로 쌓는 의뢰 행별 계획수량(의뢰수량 초과 검사)
        old_stop: dict[int, bool] = {}
        stops: list[tuple[PdPlan, bool]] = []

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(ctx, row, i, errs, planned_new, old_stop)

        def before_delete(obj: PdPlan, i: int) -> None:
            req_services.forbid_project(s, ctx.user, obj.pjt_seq)  # 지우는 쪽도 기존 행의 프로젝트 권한(7.1·8.3절)
            if obj.is_confirmed:
                raise Conflict(f"확정된 계획은 지울 수 없습니다(계획 {obj.plan_no}). 확정취소를 먼저 하십시오.")
            if obj.is_wo_created or ps.workorders_of(s, obj.plan_seq):
                raise Conflict(f"작업지시가 있는 계획은 지울 수 없습니다(계획 {obj.plan_no}). 작업지시취소를 먼저 하십시오.")
            if obj.req_seq and obj.req_serl:
                req_keys.add((obj.req_seq, obj.req_serl))

        def after_apply(obj: PdPlan, row: dict, i: int) -> None:
            if row["_state"] == "A":
                self._init_new(ctx, obj, row)
            else:
                if row.get("is_stopped") is not None and bool(row["is_stopped"]) != old_stop.get(obj.plan_seq, bool(obj.is_stopped)):
                    stops.append((obj, bool(row["is_stopped"])))
            if obj.req_seq and obj.req_serl:
                req_keys.add((obj.req_seq, obj.req_serl))

        saved = save_rows(s, PdPlan, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["plan_seq"],
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        s.flush()
        for p, stopped in stops:
            ps.set_plan_stopped(s, p, stopped)
        boms = req_services.sync_plan_qty(s, req_keys)
        req_services.refresh_bom_keys(s, boms)
        return {"key": None, "message": f"저장했습니다. 생산계획 {len(saved)}건"}

    # ---------- 행 검사 ----------
    def _validate_row(self, ctx: ScreenContext, row: dict, i: int, errs: Errors, planned_new: dict, old_stop: dict) -> None:
        s = ctx.session
        state = row["_state"]
        qty = row.get("plan_qty")
        if qty is not None and qty <= 0:
            errs.add("sheet1", i, "plan_qty", "생산계획수량은 0보다 커야 합니다.")
        if row.get("plan_start") and row.get("plan_end") and row["plan_start"] > row["plan_end"]:
            errs.add("sheet1", i, "plan_end", "생산계획완료일은 시작일보다 빠를 수 없습니다.")
        if state == "U":
            old = s.get(PdPlan, row.get("plan_seq"))
            if old is None:
                return
            req_services.forbid_project(s, ctx.user, old.pjt_seq)  # 기존 행의 프로젝트(7.1·8.3절): 중단·수정도 권한이 있어야 한다
            old_stop[old.plan_seq] = bool(old.is_stopped)
            if old.is_confirmed:  # 확정 잠금: 중단·특이사항만
                for f in LOCKED_WHEN_CONFIRMED:
                    if f in row and (row.get(f) or None) != (getattr(old, f) or None):
                        errs.add("sheet1", i, f, "확정된 계획은 고칠 수 없습니다(생산중단·특이사항만). 확정취소 뒤 고치십시오.")
                        break
            if old.req_seq:
                for f in FROM_REQ_SAME:
                    if f in row and (row.get(f) or None) != (getattr(old, f) or None):
                        errs.add("sheet1", i, f, "생산의뢰에서 온 계획은 품목·프로젝트·호기를 바꿀 수 없습니다.")
                        break
                self._check_over_plan(s, old.req_seq, old.req_serl, qty, i, errs, planned_new, exclude_plan=old.plan_seq)
            if (old.pjt_seq, old.unit_seq) != (row.get("pjt_seq") or None, row.get("unit_seq") or None) and row.get("pjt_seq"):
                pj.validate_project_ref(s, int(row["pjt_seq"]), unit_seq=row.get("unit_seq"), user=ctx.user, new_input=True)
            pjt_after = row["pjt_seq"] if "pjt_seq" in row else old.pjt_seq  # 바뀐 뒤 프로젝트에도 권한이 있어야 하고 WBS가 그 프로젝트의 것이어야 한다
            req_services.forbid_project(s, ctx.user, pjt_after)
            wbs_after = row["wbs_key"] if "wbs_key" in row else old.wbs_key
            if wbs_after and pjt_after and s.scalars(select(PjWbs.wbs_seq).where(
                    PjWbs.pjt_seq == pjt_after, PjWbs.wbs_key == wbs_after)).first() is None:
                errs.add("sheet1", i, "wbs_key", "이 프로젝트의 WBS가 아닙니다.")
            return
        # ---- 새 행
        if row.get("req_seq"):
            r = s.get(PdReqRow, (row["req_seq"], row.get("req_serl")))
            req = s.get(PdReq, row["req_seq"]) if r else None
            if r is None or req is None:
                errs.add("sheet1", i, "req_seq", "원천 생산의뢰 행이 없습니다.")
                return
            if r.progress == code("6016", "중단", session=s):
                errs.add("sheet1", i, "req_seq", "중단된 의뢰 행은 계획으로 가져올 수 없습니다.")
            if r.pjt_seq:
                pj.validate_project_ref(s, r.pjt_seq, unit_seq=r.unit_seq, user=ctx.user, new_input=True)
            self._check_over_plan(s, r.req_seq, r.serl, qty, i, errs, planned_new)
            return
        if not row.get("item_seq"):
            return  # 필수 검사는 라우터가 한다
        if row.get("pjt_seq"):
            pj.validate_project_ref(s, int(row["pjt_seq"]), unit_seq=row.get("unit_seq"), user=ctx.user, new_input=True)
            if row.get("wbs_key") and s.scalars(select(PjWbs.wbs_seq).where(
                    PjWbs.pjt_seq == row["pjt_seq"], PjWbs.wbs_key == row["wbs_key"])).first() is None:
                errs.add("sheet1", i, "wbs_key", "이 프로젝트의 WBS가 아닙니다.")
        elif row.get("unit_seq"):
            errs.add("sheet1", i, "unit_seq", "프로젝트 없이 호기를 넣을 수 없습니다.")

    @staticmethod
    def _check_over_plan(s, req_seq: int, serl: int, qty, i: int, errs: Errors, planned_new: dict, *, exclude_plan: int | None = None) -> None:
        """의뢰 행의 계획수량 합이 의뢰수량을 넘지 않는가. 이번 저장에서 새로 쌓는 같은 의뢰 행의 계획도 합친다."""
        r = s.get(PdReqRow, (req_seq, serl))
        if r is None or qty is None:
            return
        others = Decimal(s.scalar(select(func.coalesce(func.sum(PdPlan.plan_qty), 0)).where(
            PdPlan.req_seq == req_seq, PdPlan.req_serl == serl, PdPlan.plan_seq != (exclude_plan or -1))) or 0)
        key = (req_seq, serl)
        total = others + planned_new.get(key, Decimal(0)) + Decimal(qty)
        planned_new[key] = planned_new.get(key, Decimal(0)) + Decimal(qty)
        if total > Decimal(r.req_qty or 0):
            errs.add("sheet1", i, "plan_qty", f"계획수량 합계({total.normalize():f})가 의뢰수량({Decimal(r.req_qty).normalize():f})을 넘습니다.")

    @staticmethod
    def _init_new(ctx: ScreenContext, obj: PdPlan, row: dict) -> None:
        s = ctx.session
        obj.is_confirmed = obj.is_wo_created = obj.is_stopped = obj.is_semi_target = obj.src_changed = False
        obj.is_stopped = bool(row.get("is_stopped"))
        no = next_no("PD_PLAN", None, session=s)
        if no is None:
            raise Conflict("생산계획번호 자동생성이 꺼져 있어 새 계획을 저장할 수 없습니다.")
        obj.plan_no = no
        if row.get("req_seq"):
            r = s.get(PdReqRow, (row["req_seq"], row.get("req_serl")))
            req = s.get(PdReq, r.req_seq)
            obj.req_seq, obj.req_serl, obj.src_kind = r.req_seq, r.serl, code("6017", "생산의뢰", session=s)
            obj.biz_unit_seq, obj.item_seq = req.biz_unit_seq, r.item_seq
            obj.pjt_seq, obj.unit_seq, obj.wbs_key = r.pjt_seq, r.unit_seq, r.wbs_key
        else:
            obj.req_seq = obj.req_serl = None
            obj.src_kind = code("6017", "직접입력", session=s)
        d = ps.site_defaults(s, obj.biz_unit_seq, obj.item_seq)
        obj.routing_seq = obj.routing_seq or d["routing_seq"]
        obj.prod_dept_seq = obj.prod_dept_seq or d["prod_dept_seq"]
        if obj.pjt_seq is None:
            obj.unit_seq = obj.wbs_key = None

    # ---------- 처리 버튼 ----------
    def _each(self, ctx: ScreenContext, rows: list[dict], fn, label: str) -> dict:
        """고른 계획마다 `fn(plan)`을 부르고 못 한 행은 사유를 모은다(7.3절 "행마다 사유")."""
        s = ctx.session
        if not rows:
            raise Invalid("처리할 계획 행을 고르십시오.")
        done, failed, warns = 0, [], []
        for r in rows:
            p = s.get(PdPlan, int(r["plan_seq"])) if r.get("plan_seq") else None
            if p is None:
                failed.append({"plan_no": r.get("plan_no"), "reason": "저장되지 않았거나 지워진 계획입니다. 저장하고 다시 조회하십시오."})
                continue
            try:
                if p.pjt_seq and not pj.has_project_access(s, p.pjt_seq, ctx.user):
                    raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
                w = fn(p)  # 문자열을 돌려주면 처리는 했지만 알릴 경고다(PMS 완료 작업, 7.3·7.4절)
                done += 1
                if isinstance(w, str):
                    warns.append({"plan_no": p.plan_no, "warning": w})
            except AppError as e:
                failed.append({"plan_no": p.plan_no, "reason": str(e)})
        msg = f"{label}: {done}건 처리"
        if failed:
            msg += f", {len(failed)}건 못 했습니다(" + "; ".join(f"{f['plan_no']}: {f['reason']}" for f in failed) + ")"
        if warns:
            msg += ". 경고: " + "; ".join(f"{w['plan_no']}: {w['warning']}" for w in warns)
        res: dict = {"message": msg, "result": {"done": done, "failed": failed}}
        if warns:
            res["result"]["warnings"] = warns
        return res

    def action_get_req(self, ctx: ScreenContext, key, rows, params) -> dict:
        if not params.get("use_req"):
            return {"message": "가져올 원천이 선택되지 않았습니다.", "rows": {"sheet1": []}}
        if params["agg_from"] > params["agg_to"]:
            raise Invalid("집계기간의 시작이 끝보다 늦습니다.")
        new_rows, skipped = ps.importable_requests(ctx.session, ctx.user, params["agg_from"], params["agg_to"])
        ps.fill_plan_rows(ctx.session, new_rows)
        msg = f"생산의뢰 {len(new_rows)}건을 가져왔습니다. 저장하면 계획이 됩니다."
        if skipped:
            msg += f" 못 가져온 {len(skipped)}건: " + "; ".join(skipped)
        return {"message": msg, "rows": {"sheet1": new_rows}, "result": {"skipped": skipped}}

    def action_confirm(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._each(ctx, rows, lambda p: ps.confirm_plan(ctx.session, ctx.user, p), "일괄확정처리")

    def action_unconfirm(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._each(ctx, rows, lambda p: ps.unconfirm_plan(ctx.session, ctx.user, p), "일괄확정취소")

    def action_create_wo(self, ctx: ScreenContext, key, rows, params) -> dict:
        def one(p: PdPlan) -> str | None:
            ps.create_workorders(ctx.session, ctx.user, p)
            return ps.pms_done_warning(ctx.session, p)

        return self._each(ctx, rows, one, "작업지시생성")

    def action_cancel_wo(self, ctx: ScreenContext, key, rows, params) -> dict:
        res = self._each(ctx, rows, lambda p: ps.cancel_workorders(ctx.session, ctx.user, p), "작업지시취소 요청")
        res["message"] += ". MES가 받아들이면 작업지시가 지워집니다."
        return res

    def action_check_src(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        changes: list[dict] = []

        def one(p: PdPlan) -> None:
            found = ps.source_changes(s, p)
            p.src_changed = bool(found)
            if found:
                changes.append({"plan_no": p.plan_no, "changes": found})

        res = self._each(ctx, rows, one, "재료자원변경확인")
        res["result"]["changes"] = changes
        res["message"] = f"재료자원변경확인: {len(rows)}건 중 {len(changes)}건에 변경이 있습니다." + (
            " " + "; ".join(f"{c['plan_no']} {' '.join(c['changes'])}" for c in changes) if changes else "")
        return res


def _mes_status_by_plan(s, plan_seqs: list[int]) -> dict[int, str]:
    """계획마다 작업지시들의 MES전송상태 가운데 가장 덜 끝난 값(코드값)."""
    if not plan_seqs:
        return {}
    order = {code("6014", n, session=s): i for i, n in enumerate(MES_ORDER)}
    out: dict[int, str] = {}
    for plan_seq, st in s.execute(select(PdWorkorder.plan_seq, PdWorkorder.mes_status).where(PdWorkorder.plan_seq.in_(plan_seqs))):
        if st is None:
            continue
        cur = out.get(plan_seq)
        if cur is None or order.get(st, 9) < order.get(cur, 9):
            out[plan_seq] = st
    return out

