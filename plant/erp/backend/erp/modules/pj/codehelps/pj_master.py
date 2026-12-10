"""프로젝트 마스터의 코드도움과 `register_lookup` (ERP 02 3절, 5.1절).

행 키는 `{종류}_seq`·`{종류}_cd`·`{종류}_nm`. 이름뿐인 마스터는 이름을 코드 자리에도 쓴다(품목자산분류와 같다).
사용 중지(`is_unused`·`use_yn`)는 새 입력에 내지 않고 `ctx.include_unused`가 참이면 낸다.

| 종류 | 마스터 | 원천 |
|---|---|---|
| `pj_type` | 프로젝트유형 | `pj_type`. 미사용 제외 |
| `pj_mh_unit` | 공수단위 | `pj_mh_unit` |
| `pj_position` | 포지션 | `pj_position` |
| `pj_grade` | 자격등급 | `pj_grade` |
| `pj_resource` | 인적자원 | `pj_resource`. 사용중지 제외 |
| `pj_budget_acct` | 예산관리항목 | `ctx.acct_level`(1·2)을 주면 그 레벨만. 실행예산은 2레벨만 고른다(3.5절) |
| `pj_item_default` | 품목생성기본값(= 비표준품의 품목분류) | `ctx.biz_unit_seq`로 사업단위를 거른다. 고른 행이 기본값 키다(S33 규칙 2) |
| `pj_wbs` | WBS | `ctx.pjt_seq`. 삭제됨 표시된 작업은 제외 |
| `pj_report_period` | 진척보고 차수 | `ctx.biz_unit_seq`·`ctx.period_kind`(코드 또는 이름) |
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from erp.modules.da.models import DaItemAsset, DaItemClass

from ....lookups import register_lookup
from ..services import accessible_pjt_seqs
from ..models import (
    PjBudgetAcct, PjGrade, PjItemDefault, PjMhUnit, PjPosition, PjReportPeriod, PjResource, PjType, PjWbs,
)

register_lookup("pj_type", PjType, "type_seq", "type_name", "type_name")
register_lookup("pj_mh_unit", PjMhUnit, "mh_unit_seq", "unit_name", "unit_name")
register_lookup("pj_position", PjPosition, "position_seq", "position_name", "position_name")
register_lookup("pj_grade", PjGrade, "grade_seq", "grade_name", "grade_name")
register_lookup("pj_resource", PjResource, "res_seq", "res_name", "res_name")
register_lookup("pj_budget_acct", PjBudgetAcct, "budget_acct_seq", "acct_name", "acct_name")
register_lookup("pj_wbs", PjWbs, "wbs_seq", "wbs_order", "wbs_name")
register_lookup("pj_report_period", PjReportPeriod, "period_seq", "period_name", "period_name")


@codehelp("pj_type", columns=[("pj_type_nm", "프로젝트유형"), ("sales_basis_nm", "매출인식기준"), ("bill_basis_nm", "청구기준")],
          value="pj_type_seq")
def type_help(h: HelpRequest) -> list[dict]:
    q = select(PjType).order_by(PjType.type_name)
    if not h.ctx.get("include_unused"):
        q = q.where(PjType.is_unused == False)  # noqa: E712
    if h.q:
        q = q.where(PjType.type_name.contains(h.q))
    return [{"pj_type_seq": t.type_seq, "pj_type_cd": t.type_name, "pj_type_nm": t.type_name,
             "sales_basis_nm": code_name(t.sales_basis_cd), "bill_basis_nm": code_name(t.bill_basis_cd),
             "unit_mgmt_yn": bool(t.unit_mgmt_yn)} for t in h.session.scalars(q.limit(h.limit))]


@codehelp("pj_mh_unit", columns=[("pj_mh_unit_nm", "공수단위")], value="pj_mh_unit_seq")
def mh_unit_help(h: HelpRequest) -> list[dict]:
    q = select(PjMhUnit).order_by(PjMhUnit.mh_unit_seq)
    if not h.ctx.get("include_unused"):
        q = q.where(PjMhUnit.is_unused == False)  # noqa: E712
    return [{"pj_mh_unit_seq": u.mh_unit_seq, "pj_mh_unit_cd": u.unit_name, "pj_mh_unit_nm": u.unit_name,
             "conv_num": u.conv_num, "conv_den": u.conv_den, "is_base": bool(u.is_base)}
            for u in h.session.scalars(q.limit(h.limit)) if not h.q or h.q in u.unit_name]


@codehelp("pj_position", columns=[("pj_position_nm", "포지션"), ("short_name", "약명")], value="pj_position_seq")
def position_help(h: HelpRequest) -> list[dict]:
    q = select(PjPosition).order_by(PjPosition.position_seq)
    if not h.ctx.get("include_unused"):
        q = q.where(PjPosition.is_unused == False)  # noqa: E712
    if h.q:
        q = q.where(PjPosition.position_name.contains(h.q))
    return [{"pj_position_seq": p.position_seq, "pj_position_cd": p.position_name, "pj_position_nm": p.position_name,
             "short_name": p.short_name} for p in h.session.scalars(q.limit(h.limit))]


@codehelp("pj_grade", columns=[("pj_grade_nm", "자격등급")], value="pj_grade_seq")
def grade_help(h: HelpRequest) -> list[dict]:
    q = select(PjGrade).order_by(PjGrade.grade_seq)
    if not h.ctx.get("include_unused"):
        q = q.where(PjGrade.is_unused == False)  # noqa: E712
    if h.q:
        q = q.where(PjGrade.grade_name.contains(h.q))
    return [{"pj_grade_seq": g.grade_seq, "pj_grade_cd": g.grade_name, "pj_grade_nm": g.grade_name}
            for g in h.session.scalars(q.limit(h.limit))]


@codehelp("pj_resource", columns=[("pj_resource_nm", "인적자원"), ("res_kind_nm", "자원종류"), ("grade_nm", "자격등급"),
                                  ("position_nm", "포지션")], value="pj_resource_seq")
def resource_help(h: HelpRequest) -> list[dict]:
    q = select(PjResource, PjGrade, PjPosition).join(PjGrade, PjGrade.grade_seq == PjResource.grade_seq, isouter=True) \
        .join(PjPosition, PjPosition.position_seq == PjResource.position_seq, isouter=True).order_by(PjResource.res_name)
    if not h.ctx.get("include_unused"):
        q = q.where(PjResource.is_stopped == False)  # noqa: E712
    if h.ctx.get("internal_only"):
        q = q.where(PjResource.is_internal == True)  # noqa: E712
    if h.q:
        q = q.where(PjResource.res_name.contains(h.q))
    return [{"pj_resource_seq": r.res_seq, "pj_resource_cd": r.res_name, "pj_resource_nm": r.res_name,
             "res_kind_nm": code_name(r.res_kind_cd), "grade_nm": g.grade_name if g else None,
             "position_nm": p.position_name if p else None, "emp_seq": r.emp_seq, "grade_seq": r.grade_seq,
             "position_seq": r.position_seq, "std_price": r.std_price, "price_mh_unit_seq": r.price_mh_unit_seq}
            for r, g, p in h.session.execute(q.limit(h.limit))]


@codehelp("pj_budget_acct", columns=[("pj_budget_acct_nm", "예산관리항목"), ("parent_nm", "상위항목")], value="pj_budget_acct_seq")
def budget_acct_help(h: HelpRequest) -> list[dict]:
    q = select(PjBudgetAcct).order_by(PjBudgetAcct.sort_no, PjBudgetAcct.budget_acct_seq)
    if not h.ctx.get("include_unused"):
        q = q.where(PjBudgetAcct.is_unused == False)  # noqa: E712
    if h.ctx.get("acct_level"):
        q = q.where(PjBudgetAcct.acct_level == int(h.ctx["acct_level"]))
    if h.q:
        q = q.where(PjBudgetAcct.acct_name.contains(h.q))
    rows = list(h.session.scalars(q.limit(h.limit)))
    names = {a.budget_acct_seq: a.acct_name for a in h.session.scalars(select(PjBudgetAcct))}
    return [{"pj_budget_acct_seq": a.budget_acct_seq, "pj_budget_acct_cd": a.acct_name, "pj_budget_acct_nm": a.acct_name,
             "parent_seq": a.parent_seq, "parent_nm": names.get(a.parent_seq), "acct_level": a.acct_level,
             "progress_sales_yn": bool(a.progress_sales_yn)} for a in rows]


@codehelp("pj_item_default", columns=[("asset_nm", "품목자산분류"), ("pj_item_default_nm", "품목소분류")], value="pj_item_default_seq")
def item_default_help(h: HelpRequest) -> list[dict]:
    q = (select(PjItemDefault, DaItemAsset, DaItemClass)
         .join(DaItemAsset, DaItemAsset.asset_seq == PjItemDefault.asset_seq, isouter=True)
         .join(DaItemClass, DaItemClass.class_seq == PjItemDefault.class_s_seq, isouter=True)
         .order_by(DaItemAsset.sort_order, DaItemClass.class_name))
    if not h.ctx.get("include_unused"):
        q = q.where(PjItemDefault.is_unused == False)  # noqa: E712
    if h.ctx.get("biz_unit_seq"):
        q = q.where(PjItemDefault.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.q:
        q = q.where(or_(DaItemClass.class_name.contains(h.q), DaItemAsset.asset_name.contains(h.q)))
    return [{"pj_item_default_seq": d.item_default_seq, "pj_item_default_cd": c.class_cd if c else None,
             "pj_item_default_nm": c.class_name if c else None, "asset_seq": d.asset_seq, "class_s_seq": d.class_s_seq,
             "asset_nm": a.asset_name if a else None, "routing_seq": d.routing_seq, "lot_yn": bool(d.lot_yn)}
            for d, a, c in h.session.execute(q.limit(h.limit))]


@codehelp("pj_wbs", columns=[("pj_wbs_cd", "작업순서"), ("pj_wbs_nm", "WBS명")], value="pj_wbs_seq")
def wbs_help(h: HelpRequest) -> list[dict]:
    q = select(PjWbs).order_by(PjWbs.pjt_seq, PjWbs.wbs_order)
    if h.ctx.get("pjt_seq"):
        q = q.where(PjWbs.pjt_seq == int(h.ctx["pjt_seq"]))
    allowed = accessible_pjt_seqs(h.session, h.user)  # 8.3절: 권한 있는 프로젝트의 WBS만
    if allowed is not None:
        q = q.where(PjWbs.pjt_seq.in_(allowed or [-1]))
    if not h.ctx.get("include_unused"):
        q = q.where(PjWbs.is_deleted == False)  # noqa: E712
    if h.q:
        q = q.where(or_(PjWbs.wbs_order.contains(h.q), PjWbs.wbs_name.contains(h.q)))
    return [{"pj_wbs_seq": w.wbs_seq, "pj_wbs_cd": w.wbs_order, "pj_wbs_nm": w.wbs_name, "wbs_key": w.wbs_key,
             "unit_seq": w.unit_seq, "is_leaf": bool(w.is_leaf)} for w in h.session.scalars(q.limit(h.limit))]


@codehelp("pj_report_period", columns=[("pj_report_period_nm", "보고차수"), ("from_date", "시작일"), ("to_date", "종료일")],
          value="pj_report_period_seq")
def report_period_help(h: HelpRequest) -> list[dict]:
    q = select(PjReportPeriod).order_by(PjReportPeriod.from_date.desc())
    if h.ctx.get("biz_unit_seq"):
        q = q.where(PjReportPeriod.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    kind = h.ctx.get("period_kind")
    if kind:
        q = q.where(PjReportPeriod.period_kind_cd == (kind if str(kind).isdigit() else code("7013", kind, session=h.session)))
    if h.q:
        q = q.where(PjReportPeriod.period_name.contains(h.q))
    return [{"pj_report_period_seq": p.period_seq, "pj_report_period_cd": p.period_name, "pj_report_period_nm": p.period_name,
             "from_date": p.from_date, "to_date": p.to_date} for p in h.session.scalars(q.limit(h.limit))]
