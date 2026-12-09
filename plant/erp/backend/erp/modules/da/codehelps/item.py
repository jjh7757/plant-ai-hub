"""코드도움: 품목(`item`), 단위(`unit`), 품목자산분류(`item_asset`), 품목 대·중·소분류(`item_class_l/m/s`, `item_class`) (ERP 01 5.0·5.44~5.48절).

행의 칸 이름: `{종류}_seq`, `{종류}_cd`(품목은 `_no`), `{종류}_nm`. 사용 중지·중지 품목은 새 입력에 내지 않는다.
`ctx.include_unused`가 참이면(조회조건용) 낸다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code
from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ..models import DaItem, DaItemAsset, DaItemClass, DaUnit

register_lookup("item", DaItem, "item_seq", "item_no", "item_name", code_suffix="_no")
register_lookup("unit", DaUnit, "unit_seq", "unit_cd", "unit_name")
# 자산분류·분류는 보이는 코드가 따로 없어(자산분류) 이름을 코드 자리에도 쓴다
register_lookup("item_asset", DaItemAsset, "asset_seq", "asset_name", "asset_name")
register_lookup("item_class", DaItemClass, "class_seq", "class_cd", "class_name")

# 5.44절 코드도움설정: 업무 이름 → 품목자산분류의 칸
HELP_FLAGS = {"purchase": "help_purchase", "sales": "help_sales", "prod": "help_prod", "os": "help_os",
              "logis": "help_logis", "mat": "help_mat", "bom": "help_bom", "input": "help_input", "pjt": "help_pjt"}

# 화면별 자산분류의 제상품/자재 구분(5.48·5.49절)
SCREEN_GROUP = {"FrmWDAItem": "제상품", "FrmWDAMaterial": "자재"}


@codehelp("item", columns=[("item_no", "품번"), ("item_nm", "품명"), ("spec", "규격"), ("asset_nm", "품목자산분류"),
                           ("base_unit_nm", "기준단위")], value="item_seq", code_auth_kind=None)
def item_help(h: HelpRequest) -> list[dict]:
    """`ctx.help_for`(업무 이름: purchase·sales·prod·os·logis·mat·bom·input·pjt)를 주면 그 업무의 코드도움설정이
    켜진 자산분류의 품목만 낸다(5.44절 규칙). `ctx.asset_group`(제상품·자재)으로도 거를 수 있다."""
    q = (select(DaItem, DaItemAsset, DaUnit).join(DaItemAsset, DaItemAsset.asset_seq == DaItem.asset_seq, isouter=True)
         .join(DaUnit, DaUnit.unit_seq == DaItem.base_unit_seq, isouter=True).order_by(DaItem.item_no))
    if not h.ctx.get("include_unused"):
        q = q.where(DaItem.item_status == code("1105", "사용", session=h.session))
    flag = HELP_FLAGS.get(str(h.ctx.get("help_for") or ""))
    if flag:
        q = q.where(getattr(DaItemAsset, flag) == True)  # noqa: E712
    if h.ctx.get("asset_group"):
        q = q.where(DaItemAsset.item_group == code("1115", h.ctx["asset_group"], session=h.session))
    if h.q:
        q = q.where(or_(DaItem.item_no.contains(h.q), DaItem.item_name.contains(h.q), DaItem.spec.contains(h.q)))
    return [{"item_seq": i.item_seq, "item_no": i.item_no, "item_nm": i.item_name, "spec": i.spec,
             "asset_nm": a.asset_name if a else None, "base_unit_nm": u.unit_name if u else None}
            for i, a, u in h.session.execute(q.limit(h.limit))]


@codehelp("unit", columns=[("unit_cd", "단위코드"), ("unit_nm", "단위명")], value="unit_seq")
def unit_help(h: HelpRequest) -> list[dict]:
    q = select(DaUnit).order_by(DaUnit.unit_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(DaUnit.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(DaUnit.unit_cd.contains(h.q), DaUnit.unit_name.contains(h.q)))
    return [{"unit_seq": u.unit_seq, "unit_cd": u.unit_cd, "unit_nm": u.unit_name} for u in h.session.scalars(q.limit(h.limit))]


@codehelp("item_asset", columns=[("item_asset_nm", "품목자산분류"), ("item_group_nm", "제상품/자재")], value="item_asset_seq",
          code_auth_kind=None)
def item_asset_help(h: HelpRequest) -> list[dict]:
    """품목등록은 제상품, 자재등록은 자재 자산분류만 낸다(5.48절). 다른 화면은 모두."""
    q = select(DaItemAsset).order_by(DaItemAsset.sort_order, DaItemAsset.asset_name)
    if not h.ctx.get("include_unused"):
        q = q.where(DaItemAsset.use_yn == True)  # noqa: E712
    grp = SCREEN_GROUP.get(h.program_id or "") or h.ctx.get("asset_group")
    if grp:
        q = q.where(DaItemAsset.item_group == code("1115", grp, session=h.session))
    if h.q:
        q = q.where(DaItemAsset.asset_name.contains(h.q))
    from plant_common.codes import code_name

    return [{"item_asset_seq": a.asset_seq, "item_asset_cd": a.asset_name, "item_asset_nm": a.asset_name,
             "item_group_nm": code_name(a.item_group)} for a in h.session.scalars(q.limit(h.limit))]


def _class_rows(h: HelpRequest, level: int, up_field: str | None) -> list[dict]:
    q = select(DaItemClass).where(DaItemClass.class_level == level).order_by(DaItemClass.sort_order, DaItemClass.class_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(DaItemClass.use_yn == True)  # noqa: E712
    if up_field and h.ctx.get(up_field):
        q = q.where(DaItemClass.up_class_seq == int(h.ctx[up_field]))
    if h.q:
        q = q.where(or_(DaItemClass.class_cd.contains(h.q), DaItemClass.class_name.contains(h.q)))
    return list(h.session.scalars(q.limit(h.limit)))


@codehelp("item_class_l", columns=[("item_class_l_cd", "분류코드"), ("item_class_l_nm", "대분류")], value="item_class_l_seq")
def class_l_help(h: HelpRequest) -> list[dict]:
    return [{"item_class_l_seq": c.class_seq, "item_class_l_cd": c.class_cd, "item_class_l_nm": c.class_name}
            for c in _class_rows(h, 1, None)]


@codehelp("item_class_m", columns=[("item_class_m_cd", "분류코드"), ("item_class_m_nm", "중분류")], value="item_class_m_seq")
def class_m_help(h: HelpRequest) -> list[dict]:
    """`ctx.class_l_seq`를 주면 그 대분류 아래 중분류만 낸다."""
    return [{"item_class_m_seq": c.class_seq, "item_class_m_cd": c.class_cd, "item_class_m_nm": c.class_name}
            for c in _class_rows(h, 2, "class_l_seq")]


@codehelp("item_class_s", columns=[("item_class_s_cd", "분류코드"), ("item_class_s_nm", "소분류"), ("class_m_nm", "중분류"),
                                   ("class_l_nm", "대분류")], value="item_class_s_seq")
def class_s_help(h: HelpRequest) -> list[dict]:
    """소분류를 고르면 중·대분류가 따라 정해진다(5.45절). 행에 중·대분류를 함께 실어 화면이 채운다(help_map)."""
    out = []
    for c in _class_rows(h, 3, "class_m_seq"):
        m = h.session.get(DaItemClass, c.up_class_seq) if c.up_class_seq else None
        lg = h.session.get(DaItemClass, m.up_class_seq) if m is not None and m.up_class_seq else None
        if h.ctx.get("class_l_seq") and (lg is None or lg.class_seq != int(h.ctx["class_l_seq"])):
            continue
        out.append({"item_class_s_seq": c.class_seq, "item_class_s_cd": c.class_cd, "item_class_s_nm": c.class_name,
                    "class_m_seq": m.class_seq if m else None, "class_m_nm": m.class_name if m else None,
                    "class_l_seq": lg.class_seq if lg else None, "class_l_nm": lg.class_name if lg else None})
    return out


@codehelp("item_class", columns=[("item_class_cd", "분류코드"), ("item_class_nm", "분류명"), ("level_nm", "분류구분")],
          value="item_class_seq")
def class_help(h: HelpRequest) -> list[dict]:
    """상위분류 고르기(5.45절). `ctx.class_level`이 2면 대분류만, 3이면 중분류만. 없으면 대·중분류."""
    q = select(DaItemClass).order_by(DaItemClass.class_level, DaItemClass.sort_order, DaItemClass.class_cd)
    lv = h.ctx.get("class_level")
    q = q.where(DaItemClass.class_level == int(lv) - 1) if lv else q.where(DaItemClass.class_level < 3)
    if not h.ctx.get("include_unused"):
        q = q.where(DaItemClass.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(DaItemClass.class_cd.contains(h.q), DaItemClass.class_name.contains(h.q)))
    names = {1: "대", 2: "중", 3: "소"}
    return [{"item_class_seq": c.class_seq, "item_class_cd": c.class_cd, "item_class_nm": c.class_name,
             "level_nm": names[c.class_level]} for c in h.session.scalars(q.limit(h.limit))]
