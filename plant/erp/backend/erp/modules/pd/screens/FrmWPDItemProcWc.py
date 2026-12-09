"""제품별공정별워크센터등록 (ERP 04 5.1.6절) — 머리(품목 + 공정흐름유형·차수) + 시트(공정 순서별 워크센터).

- 설계서 표에는 머리가 없고 시트가 `순서, 공정, 워크센터*, 기본여부, 공정품명, 공정품번, 표준작업시간(분)`뿐이라, 어느 제품·흐름의 줄인지 가리키는
  머리(품번, 품명, 공정흐름유형, 공정흐름차수)를 더했다 [자체]. 조회조건은 표 그대로 품명, 품번, 공정흐름유형, 공정흐름차수이고, 키 없는 조회는
  조건에 맞는 첫 (품목, 유형·차수) 한 건을 연다(규격 2.0절).
- 규칙: 머리의 품목에 그 유형·차수가 붙어 있어야 한다(품목별공정흐름유형등록). 시트의 순서는 그 유형·차수의 공정 순서 중 하나여야 한다.
  한 공정(순서)에 워크센터를 여럿 둘 수 있고 기본은 하나다. 이 요청에서 한 줄만 기본으로 켜면 같은 순서의 다른 줄은 자동으로 끄고, 둘 이상 켜면
  거절한다. 기본이 없는데 줄이 하나뿐이면 그 줄이 기본이 되고, 둘 이상이면 거절한다. 사용하지 않는 워크센터는 새로 고를 수 없다.
- 저장은 IF-MES-01 `item-proc-wcs`(줄 하나가 한 행)를 쌓는다. 바뀐 순서의 모든 줄을 다시 보내고 지운 줄은 보낸 적이 있을 때만 `deleted`.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, Invalid
from plant_common.screen import F, Head, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...da.models import DaItem
from ..interfaces.master import enqueue_deleted_item_proc_wc, enqueue_item_proc_wc
from ..models import PdItemProcWc, PdItemRouting, PdProc, PdRoutingStep, PdRoutingType, PdWorkcenter

COLS = [
    F("item_proc_wc_seq", "제품별공정별워크센터", "int", hidden=True),
    F("step_no", "순서", "int", required=True, key_edit=True, width=60),
    F("proc_nm", "공정", readonly=True, width=120),
    F("wc_seq", "워크센터", "help", help="wc", required=True, width=160),
    F("is_default", "기본여부", "check", default=False, width=70),
    F("proc_item_name", "공정품명", width=160),
    F("proc_item_no", "공정품번", width=130),
    F("std_time_min", "표준작업시간(분)", "int", width=100),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _routing_of(s, routing_seq: int) -> PdRoutingType | None:
    return s.get(PdRoutingType, routing_seq) if routing_seq else None


@screen("FrmWPDItemProcWc")
class ItemProcWcScreen(Screen):
    name = "제품별공정별워크센터등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [F("item_name", "품명"), F("item_no", "품번"), F("routing_cd", "공정흐름유형"), F("routing_rev", "공정흐름차수")]
    head = Head(key=["item_seq", "routing_seq"], fields=[
        F("item_seq", "품번", "help", help="item", required=True, key_edit=True),
        F("item_nm", "품명", readonly=True),
        F("routing_seq", "공정흐름유형", "help", help="routing", required=True, key_edit=True,
          help_map={"routing_rev": "routing_rev"}),
        F("routing_rev", "공정흐름차수", readonly=True),
    ])
    sheets = [Sheet(id="sheet1", label="공정별 워크센터", key=["item_proc_wc_seq"], columns=COLS)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key:
            item_seq, routing_seq = key.get("item_seq"), key.get("routing_seq")
        else:
            q = (select(PdItemRouting).join(DaItem, DaItem.item_seq == PdItemRouting.item_seq)
                 .join(PdRoutingType, PdRoutingType.routing_seq == PdItemRouting.routing_seq)
                 .order_by(DaItem.item_no, PdRoutingType.routing_cd, PdRoutingType.routing_rev))
            if cond.get("item_name"):
                q = q.where(DaItem.item_name.contains(cond["item_name"]))
            if cond.get("item_no"):
                q = q.where(DaItem.item_no.contains(cond["item_no"]))
            if cond.get("routing_cd"):
                q = q.where(PdRoutingType.routing_cd.contains(cond["routing_cd"]))
            if cond.get("routing_rev"):
                q = q.where(PdRoutingType.routing_rev == cond["routing_rev"])
            first = s.scalars(q).first()
            if first is None:
                return {"head": None, "sheets": {"sheet1": {"rows": []}}}
            item_seq, routing_seq = first.item_seq, first.routing_seq
        routing = _routing_of(s, routing_seq)
        if s.get(DaItem, item_seq) is None or routing is None:
            raise Invalid("품목 또는 공정흐름유형·차수가 없습니다.")
        head = {"item_seq": item_seq, "routing_seq": routing_seq, "routing_rev": routing.routing_rev}
        fill_help(s, [head], "item_seq", "item")
        fill_help(s, [head], "routing_seq", "routing")
        steps = {st.step_no: s.get(PdProc, st.proc_seq).proc_name
                 for st in s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == routing_seq))}
        q = (select(PdItemProcWc).where(PdItemProcWc.item_seq == item_seq, PdItemProcWc.routing_seq == routing_seq)
             .order_by(PdItemProcWc.step_no, PdItemProcWc.item_proc_wc_seq))
        rows = [{c.name: getattr(r, c.name, None) for c in COLS if c.name != "proc_nm"} | {"proc_nm": steps.get(r.step_no)}
                for r in s.scalars(q)]
        fill_help(s, rows, "wc_seq", "wc")
        return {"head": head, "sheets": {"sheet1": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        if not head or not head.get("item_seq") or not head.get("routing_seq"):
            raise Invalid("품번과 공정흐름유형·차수를 먼저 고르십시오.")
        item_seq, routing_seq = head["item_seq"], head["routing_seq"]
        if s.scalars(select(PdItemRouting.item_routing_seq).where(
                PdItemRouting.item_seq == item_seq, PdItemRouting.routing_seq == routing_seq)).first() is None:
            raise Invalid("이 품목에 붙지 않은 공정흐름유형·차수입니다. 품목별공정흐름유형등록에서 먼저 붙이십시오.")
        step_nos = {st.step_no for st in s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == routing_seq))}
        parent = {"item_seq": item_seq, "routing_seq": routing_seq}
        seen: set[tuple[int, int]] = set()
        applied: list[tuple[PdItemProcWc, int]] = []
        touched_steps: set[int] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            st = row.get("_state")
            step_no = row.get("step_no")
            if st == "A" and step_no is not None and step_no not in step_nos:
                errs.add("sheet1", i, "step_no", f"순서 {step_no}은(는) 이 공정흐름유형·차수의 공정 순서가 아닙니다.")
            wc = s.get(PdWorkcenter, row.get("wc_seq")) if row.get("wc_seq") else None
            if row.get("wc_seq") and wc is None:
                errs.add("sheet1", i, "wc_seq", "없는 워크센터입니다.")
                return
            cur = s.get(PdItemProcWc, row["item_proc_wc_seq"]) if st == "U" and row.get("item_proc_wc_seq") else None
            if wc is not None and not wc.use_yn and (cur is None or cur.wc_seq != wc.wc_seq):
                errs.add("sheet1", i, "wc_seq", f"사용하지 않는 워크센터입니다({wc.wc_cd}).")
            if wc is not None and step_no is not None:
                n = step_no if cur is None else cur.step_no
                dup = s.scalars(select(PdItemProcWc).where(PdItemProcWc.item_seq == item_seq, PdItemProcWc.routing_seq == routing_seq,
                                                           PdItemProcWc.step_no == n, PdItemProcWc.wc_seq == wc.wc_seq)).first()
                if (dup is not None and dup is not cur) or (n, wc.wc_seq) in seen:
                    errs.add("sheet1", i, "wc_seq", "같은 순서에 같은 워크센터가 이미 있습니다.")
                seen.add((n, wc.wc_seq))

        def after_apply(obj: PdItemProcWc, row: dict, i: int) -> None:
            applied.append((obj, i))
            touched_steps.add(obj.step_no)

        def before_delete(obj: PdItemProcWc, i: int) -> None:
            enqueue_deleted_item_proc_wc(s, obj)
            touched_steps.add(obj.step_no)

        save_rows(s, PdItemProcWc, rows, parent=parent, fields=COLS, block="sheet1", serl=None, key=["item_proc_wc_seq"],
                  validate=validate, before_delete=before_delete, after_apply=after_apply)

        # 기본여부: 공정(순서)마다 하나 (5.1.6절)
        errs = Errors()
        for step_no in sorted(touched_steps):
            mine = list(s.scalars(select(PdItemProcWc).where(
                PdItemProcWc.item_seq == item_seq, PdItemProcWc.routing_seq == routing_seq, PdItemProcWc.step_no == step_no)
                .order_by(PdItemProcWc.item_proc_wc_seq)))
            asked = [(o, i) for o, i in applied if o.step_no == step_no and o.is_default]
            if len(asked) > 1:
                errs.add("sheet1", asked[1][1], "is_default", "기본여부는 공정마다 하나만 켤 수 있습니다.")
            elif len(asked) == 1:
                for r in mine:
                    if r is not asked[0][0] and r.is_default:
                        r.is_default = False
            elif mine and not any(r.is_default for r in mine):
                if len(mine) == 1:
                    mine[0].is_default = True
                else:
                    idx = next((i for o, i in applied if o.step_no == step_no), 0)
                    errs.add("sheet1", idx, "is_default", f"순서 {step_no}에 기본 워크센터가 없습니다. 하나를 기본으로 지정하십시오.")
        errs.raise_if_any()
        s.flush()
        for step_no in sorted(touched_steps):
            for r in s.scalars(select(PdItemProcWc).where(
                    PdItemProcWc.item_seq == item_seq, PdItemProcWc.routing_seq == routing_seq, PdItemProcWc.step_no == step_no)):
                enqueue_item_proc_wc(s, r)
        return {"key": {"item_seq": item_seq, "routing_seq": routing_seq}, "message": "저장했습니다."}
