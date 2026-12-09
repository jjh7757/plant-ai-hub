"""품목등록(5.48절)과 자재등록(5.49절)이 같이 쓰는 화면 몸체.

두 화면은 같은 테이블(`da_item`)을 쓰고 품목등록은 제상품 자산분류, 자재등록은 자재 자산분류만 다룬다.
저장은 화면이 따로 규칙을 갖지 않고 `da/services.py`의 `create_item`·`update_item`을 지난다(다른 모듈과 같은 규칙).

설계서 5.48절 머리 아래의 탭 [영업정보]·[구매정보]·[재고/창고정보]·[설계정보]·[프로젝트정보]·[자료속성]은 시트가 아니라
항목 묶음인데, 화면 정의 규격에는 "시트 없는 탭"이 없어 머리에 설계서의 탭 순서대로 놓았다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import Action, ChangeLog, F, Head, Jump, Screen, ScreenContext, Tab, check_updated_at

from ....lookups import fill_help
from ...hr.models import HrEmp
from ..models import DaItem, DaItemAsset, DaItemClass, DaItemUnit
from ..services import (DATA_ORIGINS, SEC_GRADES, create_item, in_use_reason, item_ledger_reason, update_item)

SEC_OPTIONS = [{"value": k, "label": v} for k, v in SEC_GRADES.items()]
ORIGIN_OPTIONS = [{"value": k, "label": v} for k, v in DATA_ORIGINS.items()]

CLASS_MAP = {"item_class_s_seq": "class_s_seq", "item_class_s_cd": "class_s_cd", "item_class_s_nm": "class_s_nm",
             "class_m_seq": "class_m_seq", "class_m_nm": "class_m_nm", "class_l_seq": "class_l_seq",
             "class_l_nm": "class_l_nm"}


def head_fields(insp_default: bool) -> list:
    return [
        F("item_seq", "품목", "int", hidden=True),
        F("item_name", "품명", required=True, width=4),
        F("item_no", "품번", required=True, key_edit=True, width=2),
        F("spec", "규격", width=4),
        F("asset_seq", "품목자산분류", "help", help="item_asset", required=True),
        F("class_l_seq", "품목대분류", "int", hidden=True),
        F("class_l_nm", "품목대분류", readonly=True),
        F("class_m_seq", "품목중분류", "int", hidden=True),
        F("class_m_nm", "품목중분류", readonly=True),
        F("class_s_seq", "품목소분류", "help", help="item_class_s", required=True, help_map=CLASS_MAP),
        F("base_unit_seq", "기준단위", "help", help="unit", required=True),
        F("item_status", "품목상태", "code", major="1105", required=True),
        F("dom_imp", "내외자구분", "code", major="1106", required=True),
        F("proc_type", "조달구분", "code", major="1107"),
        F("is_stock", "재고관리여부", "check", default=True),
        F("is_valued", "평가대상", "check", readonly=True),
        # 탭 [영업정보]
        F("sales_unit_seq", "판매단위", "help", help="unit"),
        F("vat_kind", "부가세종류", "code", major="1108", required=True),
        F("vat_type", "부가세구분", "code", major="1109", required=True),
        F("sale_vat_incl", "판매단가에 부가세포함", "check"),
        # 탭 [구매정보]
        F("purchase_unit_seq", "구매단위", "help", help="unit"),
        F("buy_vat_incl", "구매단가에 부가세포함", "check"),
        F("in_insp_yn", "수입검사여부", "check", default=insp_default),
        # 탭 [재고/창고정보]
        F("is_lot", "Lot관리여부", "check"),
        # 탭 [설계정보]
        F("material", "재질"),
        F("drawing_no", "도면번호"),
        F("drawing_url", "도면URL", width=4),
        # 탭 [프로젝트정보] (회색)
        F("pjt_seq", "프로젝트", "int", readonly=True),
        F("pjt_item_kind", "프로젝트품목구분", "code", major="1114", readonly=True),
        F("unit_order", "호기순번", "int", readonly=True),
        # 탭 [자료속성]
        F("sec_grade", "등급", "select", required=True, default=2, options=SEC_OPTIONS),
        F("data_origin", "출처", "select", required=True, default=1, options=ORIGIN_OPTIONS),
        F("updated_by_nm", "최종작업자", readonly=True),
        F("updated_at", "최종작업일시", "datetime", readonly=True),
    ]


ITEM_TABS = [
    ("sales", "영업정보", ["sales_unit_seq", "vat_kind", "vat_type", "sale_vat_incl"]),
    ("purchase", "구매정보", ["purchase_unit_seq", "buy_vat_incl", "in_insp_yn"]),
    ("stock", "재고/창고정보", ["is_lot"]),
    ("design", "설계정보", ["material", "drawing_no", "drawing_url"]),
    ("project", "프로젝트정보", ["pjt_seq", "pjt_item_kind", "unit_order"]),
    ("attr", "자료속성", ["sec_grade", "data_origin"]),
]

# 저장 요청에서 서비스로 넘길 칸(읽기 전용·표시용 칸은 서버가 다시 계산한다)
SAVE_FIELDS = ["item_name", "spec", "asset_seq", "class_s_seq", "base_unit_seq", "item_status", "dom_imp", "proc_type",
               "is_stock", "sales_unit_seq", "vat_kind", "vat_type", "sale_vat_incl", "purchase_unit_seq",
               "buy_vat_incl", "in_insp_yn", "is_lot", "material", "drawing_no", "drawing_url", "sec_grade", "data_origin"]


def _int(v):
    return int(v) if v not in (None, "") else None


class ItemScreenBase(Screen):
    kind = "입력"
    group_name = ""  # "제상품" | "자재"
    other_program = ""
    insp_default = False

    @classmethod
    def build(cls, group_name: str, other_program: str, insp_default: bool) -> None:
        cls.group_name, cls.other_program, cls.insp_default = group_name, other_program, insp_default
        cls.head = Head(key=["item_seq"], fields=head_fields(insp_default))
        # 5.48절의 탭: 머리 항목을 탭 안에 놓는다(규격 2.6절 head_fields). 값은 그대로 머리의 값이다
        cls.tabs = [Tab(id=tid, label=label, blocks=[], head_fields=names) for tid, label, names in ITEM_TABS]

    buttons = ["new", "query", "save", "delete"]
    cond = [F("asset_seq", "품목자산분류", "help", help="item_asset"), F("item_name", "품명"), F("item_no", "품번")]
    actions = [Action(id="copy_save", label="복사하여저장", need="rw", scope="doc", params=[
        F("item_no", "새 품번", required=True), F("item_name", "새 품명")])]
    jumps = [Jump(id="to_list", label="품목조회", target="FrmWDAItemList", **{"from": "head"})]
    change_log = ChangeLog(tables=["da_item", "da_item_unit"], key="item_seq")

    # ---------- 공통 ----------
    def _group_cd(self, s) -> str:
        return code("1115", self.group_name, session=s)

    def _in_group(self, s, item: DaItem) -> bool:
        a = s.get(DaItemAsset, item.asset_seq) if item.asset_seq else None
        return a is not None and a.item_group == self._group_cd(s)

    def _head_of(self, s, it: DaItem) -> dict:
        head = {f.name: getattr(it, f.name, None) for f in self.head.fields if f.name not in ("updated_by_nm",)}
        for f, kind in (("asset_seq", "item_asset"), ("class_s_seq", "item_class"), ("class_m_seq", "item_class"),
                        ("class_l_seq", "item_class"), ("base_unit_seq", "unit"), ("sales_unit_seq", "unit"),
                        ("purchase_unit_seq", "unit")):
            fill_help(s, [head], f, kind)
        head["updated_by_nm"] = _user_name(s, it.updated_by)
        return head

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        it = None
        if key and key.get("item_seq"):
            it = s.get(DaItem, int(key["item_seq"]))
            if it is not None and not self._in_group(s, it):
                raise Conflict(f"이 품목은 {self.group_name}가 아니라 {self.other_program} 화면에서 엽니다.")
        else:
            q = (select(DaItem).join(DaItemAsset, DaItemAsset.asset_seq == DaItem.asset_seq)
                 .where(DaItemAsset.item_group == self._group_cd(s)).order_by(DaItem.item_no))
            if cond.get("asset_seq"):
                q = q.where(DaItem.asset_seq == cond["asset_seq"])
            if cond.get("item_name"):
                q = q.where(DaItem.item_name.contains(cond["item_name"]))
            if cond.get("item_no"):
                q = q.where(DaItem.item_no.contains(cond["item_no"]))
            it = s.scalars(q.limit(1)).first()
        if it is None:
            return {"head": None, "sheets": {}}
        return {"head": self._head_of(s, it), "sheets": {}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        a = s.get(DaItemAsset, head.get("asset_seq")) if head.get("asset_seq") else None
        if a is not None and a.item_group != self._group_cd(s):
            errs = Errors()
            errs.add("head", None, "asset_seq", f"{self.name} 화면에서는 {self.group_name} 자산분류만 고를 수 있습니다.")
            errs.raise_if_any()
        vals = {k: head.get(k) for k in SAVE_FIELDS if k in head}
        for k in ("sec_grade", "data_origin"):
            if vals.get(k) is not None:
                vals[k] = int(vals[k])
        if not head.get("item_seq"):
            seq = self._create(s, head, vals)
            it = s.get(DaItem, seq)
        else:
            it = s.get(DaItem, int(head["item_seq"]))
            if it is None:
                raise NotFound("품목이 없습니다. 다시 조회하십시오.")
            if not self._in_group(s, it):
                raise Conflict(f"이 품목은 {self.other_program} 화면에서 고칩니다.")
            check_updated_at(it, head.get("updated_at"))
            update_item(s, it.item_seq, vals, screen_edit=True)
        msg = "저장했습니다."
        cs = s.get(DaItemClass, it.class_s_seq)
        if cs is not None and cs.class_name == "용접재료" and not it.is_lot:
            msg += " 확인: 용접재료 품목은 Lot관리를 켜야 MES의 불출 대장이 맞습니다."
        return {"key": {"item_seq": it.item_seq}, "message": msg}

    def _create(self, s, head: dict, vals: dict) -> int:
        kw = dict(vals)
        kw.pop("item_name", None)
        return create_item(s, item_no=head.get("item_no") or "", item_name=head.get("item_name") or "",
                           proc_type=head.get("proc_type"), **{k: v for k, v in kw.items() if k != "proc_type"})

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        it = s.get(DaItem, int(key["item_seq"]))
        if it is None:
            raise NotFound("품목이 없습니다.")
        if not self._in_group(s, it):
            raise Conflict(f"이 품목은 {self.other_program} 화면에서 지웁니다.")
        reason = None
        if it.pjt_item_kind:
            reason = "프로젝트와 함께 만들어진 품목입니다"
        else:
            reason = in_use_reason(s, "da_item", it.item_seq) or item_ledger_reason(s, it.item_seq)
        if reason:
            raise Conflict(f"품목 {it.item_no}는 지울 수 없습니다: {reason}. 품목상태를 중지로 바꾸십시오.")
        for u in s.scalars(select(DaItemUnit).where(DaItemUnit.item_seq == it.item_seq)):
            s.delete(u)
        s.flush()
        s.delete(it)
        return {"message": f"품목 {it.item_no}를 지웠습니다."}

    # ---------- 복사하여저장 ----------
    def action_copy_save(self, ctx: ScreenContext, key: dict | None, rows: list, params: dict) -> dict:
        s = ctx.session
        src = s.get(DaItem, int((key or {}).get("item_seq") or 0))
        if src is None:
            raise NotFound("복사할 품목을 먼저 조회하십시오.")
        if not self._in_group(s, src):
            raise Conflict(f"이 품목은 {self.other_program} 화면에서 복사합니다.")
        if src.pjt_item_kind:
            raise Conflict("프로젝트와 함께 만들어진 품목은 복사할 수 없습니다.")
        new_seq = create_item(
            s, asset_seq=src.asset_seq, class_s_seq=src.class_s_seq, item_name=params.get("item_name") or src.item_name,
            item_no=params["item_no"], spec=src.spec, proc_type=src.proc_type, base_unit_seq=src.base_unit_seq,
            item_status=src.item_status, dom_imp=src.dom_imp, vat_kind=src.vat_kind, vat_type=src.vat_type,
            is_lot=src.is_lot, is_stock=src.is_stock, in_insp_yn=src.in_insp_yn, sale_vat_incl=src.sale_vat_incl,
            buy_vat_incl=src.buy_vat_incl, material=src.material, drawing_no=src.drawing_no, drawing_url=src.drawing_url,
            sec_grade=src.sec_grade, data_origin=src.data_origin, remark=src.remark)
        for u in s.scalars(select(DaItemUnit).where(DaItemUnit.item_seq == src.item_seq,
                                                    DaItemUnit.unit_seq != src.base_unit_seq)).all():
            s.add(DaItemUnit(item_seq=new_seq, unit_seq=u.unit_seq, conv_num=u.conv_num, conv_den=u.conv_den,
                             use_purchase=u.use_purchase, use_sales=u.use_sales))
        s.flush()
        if src.purchase_unit_seq or src.sales_unit_seq:
            update_item(s, new_seq, {"purchase_unit_seq": src.purchase_unit_seq, "sales_unit_seq": src.sales_unit_seq})
        return {"message": f"품목 {params['item_no']}로 복사해 저장했습니다.",
                "open": {"program_id": self.program_id, "key": {"item_seq": new_seq}}}

    # ---------- Jump ----------
    def jump_to_list(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """품목조회를 그 품목의 품번·품명으로 조회해 연다(응답 ③, 규격 2.6절)."""
        h = rows[0] if rows else {}
        return {"cond": {k: h.get(k) for k in ("item_no", "item_name") if h.get(k)}}


def _user_name(s, user_seq: int | None) -> str | None:
    if not user_seq:
        return None
    from ...sy.models import SyUser

    u = s.get(SyUser, user_seq)
    if u is None:
        return None
    e = s.get(HrEmp, u.emp_seq) if u.emp_seq else None
    return e.emp_name if e else u.user_id
