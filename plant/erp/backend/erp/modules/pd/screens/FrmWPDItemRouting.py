"""품목별공정흐름유형등록 (ERP 04 5.1.3절) — 시트만 있는 입력 화면.

- 조회조건: 품목자산분류, 품목소분류, 품명, 품번, ☐미등록품목만. 시트: 품명, 품번, 규격, 공정흐름유형*, 공정흐름차수*, 기본여부.
- ☐미등록품목만: 조달구분이 사내제작이고 아직 공정흐름유형이 하나도 붙지 않은 사용 품목을 빈 행으로 낸다(행에 유형을 골라 저장하면 붙는다).
  조달구분을 사내제작으로 좁힌 것은 설계서에 없어 [자체]로 정했다(구매 자재까지 "미등록"으로 나오면 쓸 수 없다).
- 규칙: 품목 하나에 여러 유형·차수를 둘 수 있고 기본은 하나다. 이 요청에서 한 행만 기본으로 켜면 그 품목의 다른 행은 자동으로 끄고,
  둘 이상 켜면 거절한다. 기본이 없는데 행이 하나뿐이면 그 행이 기본이 된다(`pd.services.attach_item_routing`과 같다). 행이 둘 이상인데 기본이 없으면 거절한다.
  사용하지 않는 유형·차수는 새로 붙일 수 없다. 계획·작업지시·제품별공정별워크센터 등이 쓰는 (품목, 유형·차수)는 지우거나 바꿀 수 없다.
- 저장은 IF-MES-01 `item-routings`(품번 + 유형 + 차수)를 쌓는다. 지운 행은 보낸 적이 있을 때만 `deleted`.
"""

from __future__ import annotations

from sqlalchemy import exists, select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...da.models import DaItem
from ..interfaces.master import enqueue_deleted_item_routing, enqueue_item_routing
from ..models import PdItemRouting, PdRoutingType
from ..services import item_routing_used_in

COLS = [
    F("item_routing_seq", "품목별공정흐름유형", "int", hidden=True),
    F("item_seq", "품번", "help", help="item", required=True, key_edit=True, width=130),
    F("item_nm", "품명", readonly=True, width=200),
    F("spec", "규격", readonly=True, width=140),
    F("routing_seq", "공정흐름유형", "help", help="routing", required=True, help_map={"routing_rev": "routing_rev"}, width=170),
    F("routing_rev", "공정흐름차수", readonly=True, width=80),
    F("is_default", "기본여부", "check", default=False, width=70),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _rows(s, pairs) -> list[dict]:
    """`(PdItemRouting | None, DaItem)` 쌍을 시트 행으로."""
    out = []
    for ir, it in pairs:
        out.append({"item_routing_seq": ir.item_routing_seq if ir else None, "item_seq": it.item_seq, "spec": it.spec,
                    "routing_seq": ir.routing_seq if ir else None, "is_default": bool(ir.is_default) if ir else False,
                    "updated_at": ir.updated_at if ir else None})
    fill_help(s, out, "item_seq", "item")
    fill_help(s, out, "routing_seq", "routing")
    revs = {t.routing_seq: t.routing_rev for t in s.scalars(select(PdRoutingType))}
    for r in out:
        r["routing_rev"] = revs.get(r["routing_seq"])
    return out


@screen("FrmWPDItemRouting")
class ItemRoutingScreen(Screen):
    name = "품목별공정흐름유형등록"
    kind = "입력"
    cond = [F("asset_seq", "품목자산분류", "help", help="item_asset"),
            F("class_s_seq", "품목소분류", "help", help="item_class_s"),
            F("item_name", "품명"), F("item_no", "품번"), F("only_unreg", "미등록품목만", "check")]
    sheets = [Sheet(id="sheet1", label="품목별공정흐름유형", key=["item_routing_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["pd_item_routing"], key="item_routing_seq")

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        def item_filter(q):
            if cond.get("asset_seq"):
                q = q.where(DaItem.asset_seq == cond["asset_seq"])
            if cond.get("class_s_seq"):
                q = q.where(DaItem.class_s_seq == cond["class_s_seq"])
            if cond.get("item_name"):
                q = q.where(DaItem.item_name.contains(cond["item_name"]))
            if cond.get("item_no"):
                q = q.where(DaItem.item_no.contains(cond["item_no"]))
            return q

        if cond.get("only_unreg"):
            q = (select(DaItem).where(DaItem.proc_type == code("1107", "사내제작", session=s),
                                      DaItem.item_status == code("1105", "사용", session=s),
                                      ~exists().where(PdItemRouting.item_seq == DaItem.item_seq)).order_by(DaItem.item_no))
            pairs = [(None, it) for it in s.scalars(item_filter(q))]
        else:
            q = (select(PdItemRouting, DaItem).join(DaItem, DaItem.item_seq == PdItemRouting.item_seq)
                 .join(PdRoutingType, PdRoutingType.routing_seq == PdItemRouting.routing_seq)
                 .order_by(DaItem.item_no, PdItemRouting.is_default.desc(), PdRoutingType.routing_cd, PdRoutingType.routing_rev))
            pairs = [(ir, it) for ir, it in s.execute(item_filter(q))]
        return {"head": None, "sheets": {"sheet1": {"rows": _rows(s, pairs)}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = [r for r in sheets.get("sheet1", []) if r.get("_state") in ("A", "U", "D")]
        errs = Errors()
        touched: dict[int, list[int]] = {}  # item_seq → 요청 행 번호들
        want_default: dict[int, list[int]] = {}
        deleted: list[PdItemRouting] = []
        saved: list[PdItemRouting] = []

        def ensure_free(ir: PdItemRouting, i: int, what: str) -> None:
            used = item_routing_used_in(s, ir.item_seq, ir.routing_seq)
            if used:
                raise Conflict(f"이 품목의 공정흐름유형은 {used}에 쓰여 {what} 수 없습니다.")

        for i, row in enumerate(rows):
            st = row["_state"]
            ir = s.get(PdItemRouting, row["item_routing_seq"]) if row.get("item_routing_seq") else None
            if st == "D":
                if ir is None:
                    errs.add("sheet1", i, "item_routing_seq", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                    continue
                ensure_free(ir, i, "지울")
                enqueue_deleted_item_routing(s, ir)
                touched.setdefault(ir.item_seq, []).append(i)
                deleted.append(ir)
                s.delete(ir)
                continue
            if ir is None and st == "U" and row.get("item_routing_seq"):
                errs.add("sheet1", i, "item_routing_seq", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                continue
            is_new = ir is None  # 미등록품목 행은 U로 와도 새로 붙인다
            item_seq = row.get("item_seq") if is_new else ir.item_seq
            if s.get(DaItem, item_seq) is None:
                errs.add("sheet1", i, "item_seq", "없는 품목입니다.")
                continue
            routing = s.get(PdRoutingType, row.get("routing_seq"))
            if routing is None:
                errs.add("sheet1", i, "routing_seq", "없는 공정흐름유형·차수입니다.")
                continue
            if (is_new or ir.routing_seq != routing.routing_seq) and not routing.use_yn:
                errs.add("sheet1", i, "routing_seq", f"사용하지 않는 공정흐름유형·차수입니다({routing.routing_cd} {routing.routing_rev}).")
                continue
            dup = s.scalars(select(PdItemRouting).where(PdItemRouting.item_seq == item_seq,
                                                        PdItemRouting.routing_seq == routing.routing_seq)).first()
            if dup is not None and dup is not ir:
                errs.add("sheet1", i, "routing_seq", "이 품목에 같은 공정흐름유형·차수가 이미 붙어 있습니다.")
                continue
            if is_new:
                ir = PdItemRouting(item_seq=item_seq, routing_seq=routing.routing_seq, is_default=False)
                s.add(ir)
            else:
                from plant_common.screen import check_updated_at

                check_updated_at(ir, row.get("updated_at"))
                if ir.routing_seq != routing.routing_seq:
                    ensure_free(ir, i, "바꿀")
                    ir.routing_seq = routing.routing_seq
            if "is_default" in row:
                ir.is_default = bool(row["is_default"])
                if ir.is_default:
                    want_default.setdefault(item_seq, []).append(i)
            touched.setdefault(item_seq, []).append(i)
            saved.append(ir)
        errs.raise_if_any()
        s.flush()

        # 기본여부: 품목마다 하나 (5.1.3절)
        for item_seq, idx in touched.items():
            mine = list(s.scalars(select(PdItemRouting).where(PdItemRouting.item_seq == item_seq)
                                  .order_by(PdItemRouting.item_routing_seq)))
            wanted = want_default.get(item_seq, [])
            if len(wanted) > 1:
                errs.add("sheet1", wanted[1], "is_default", "기본여부는 품목마다 하나만 켤 수 있습니다.")
                continue
            if len(wanted) == 1:
                keep = next(r for r in saved if r.item_seq == item_seq and r.is_default)
                for r in mine:
                    if r is not keep and r.is_default:
                        r.is_default = False
                continue
            if mine and not any(r.is_default for r in mine):
                if len(mine) == 1:
                    mine[0].is_default = True
                else:
                    errs.add("sheet1", idx[0], "is_default", "기본여부가 켜진 공정흐름유형이 없습니다. 하나를 기본으로 지정하십시오.")
        errs.raise_if_any()
        s.flush()
        for item_seq in touched:
            for r in s.scalars(select(PdItemRouting).where(PdItemRouting.item_seq == item_seq)):
                enqueue_item_routing(s, r)
        return {"key": None, "message": f"저장했습니다({len(saved)}건 저장, {len(deleted)}건 삭제)."}
