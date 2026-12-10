"""원가기본설정 화면(COS-001)이 쓰는 코드도움 (ERP 06 5.3~5.8절).

| 종류 | 내용 | ctx |
|---|---|---|
| `co_cc` | 코스트센터(`co_cost_center`) | `include_unused`(조회조건용: 사용중지 포함), `cc_class`(분류 이름) |
| `co_account` | 계정과목(`ac_account`). 05의 `account`와 달리 기표불가 계정(집합계정)도 낸다. 원가전표대체계정·범위가 집합계정을 쓰기 때문이다 | `include_unused`, `cost_type`(비용구분 이름) |
| `co_basis` | 배부기준(`co_alloc_basis`). 기본은 5.8절 머리용(자동계산이 아니고 프로젝트배부사용인 기준만) | `all`: 모든 기준 |
| `co_target` | 프로젝트배부기준값의 받는 대상 — `target_kind`(8007)가 코스트센터면 코스트센터, 프로젝트면 프로젝트, 호기면 호기 | `target_kind`(코드값) |
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from erp.lookups import register_lookup

from ...ac.models import AcAccount
from ...pj.models import PjProject, PjUnit
from ...pj.services import accessible_pjt_seqs
from ..models import CoAllocBasis, CoCostCenter

register_lookup("co_cc", CoCostCenter, "cc_seq", "cc_code", "cc_name")
register_lookup("co_account", AcAccount, "acct_seq", "acct_code", "acct_name")
register_lookup("co_basis", CoAllocBasis, "basis_seq", "basis_name", "basis_name")


def _project_centers_visible(q, h: HelpRequest):
    """프로젝트에 이어진 활동센터(코드 = 프로젝트번호)는 프로젝트 데이터 권한이 있는 것만 낸다(02 8.3절). 일반 센터는 그대로."""
    allowed = accessible_pjt_seqs(h.session, h.user)
    if allowed is None:
        return q
    return q.where(or_(CoCostCenter.src_pjt_seq.is_(None), CoCostCenter.src_pjt_seq.in_(allowed or [-1])))


@codehelp("co_cc", columns=[("co_cc_cd", "코스트센터코드"), ("co_cc_nm", "코스트센터"), ("cc_class_nm", "분류")], value="co_cc_seq")
def cc_help(h: HelpRequest) -> list[dict]:
    q = select(CoCostCenter).order_by(CoCostCenter.cc_code)
    if not h.ctx.get("include_unused"):
        q = q.where(CoCostCenter.use_yn == True)  # noqa: E712
    if h.ctx.get("cc_class"):
        q = q.where(CoCostCenter.cc_class == code("8001", h.ctx["cc_class"], session=h.session))
    q = _project_centers_visible(q, h)
    if h.q:
        q = q.where(or_(CoCostCenter.cc_code.contains(h.q), CoCostCenter.cc_name.contains(h.q)))
    return [{"co_cc_seq": c.cc_seq, "co_cc_cd": c.cc_code, "co_cc_nm": c.cc_name, "cc_class_nm": code_name(c.cc_class)}
            for c in h.session.scalars(q.limit(h.limit))]


@codehelp("co_account", columns=[("co_account_cd", "계정코드"), ("co_account_nm", "계정과목"), ("acct_class_nm", "계정대분류"),
                                 ("cost_type_nm", "비용구분")], value="co_account_seq")
def account_help(h: HelpRequest) -> list[dict]:
    q = select(AcAccount).order_by(AcAccount.sort_no, AcAccount.acct_code)
    if not h.ctx.get("include_unused"):
        q = q.where(AcAccount.use_yn == True)  # noqa: E712
    if h.ctx.get("cost_type"):
        q = q.where(AcAccount.cost_type == code("3001", h.ctx["cost_type"], session=h.session))
    if h.q:
        q = q.where(or_(AcAccount.acct_code.contains(h.q), AcAccount.acct_name.contains(h.q)))
    return [{"co_account_seq": a.acct_seq, "co_account_cd": a.acct_code, "co_account_nm": a.acct_name,
             "acct_class_nm": code_name(a.acct_class), "cost_type_nm": code_name(a.cost_type), "cost_type": a.cost_type}
            for a in h.session.scalars(q.limit(h.limit))]


@codehelp("co_basis", columns=[("co_basis_nm", "배부기준"), ("is_auto_nm", "자동계산"), ("basis_desc", "배부기준설명")], value="co_basis_seq")
def basis_help(h: HelpRequest) -> list[dict]:
    q = select(CoAllocBasis).order_by(CoAllocBasis.sort_no, CoAllocBasis.basis_seq)
    if not h.ctx.get("all"):
        q = q.where(CoAllocBasis.is_auto == False, CoAllocBasis.use_pjt == True)  # noqa: E712
    if h.q:
        q = q.where(CoAllocBasis.basis_name.contains(h.q))
    return [{"co_basis_seq": b.basis_seq, "co_basis_cd": b.basis_name, "co_basis_nm": b.basis_name,
             "is_auto_nm": "자동" if b.is_auto else "수기", "basis_desc": b.basis_desc}
            for b in h.session.scalars(q.limit(h.limit))]


@codehelp("co_target", columns=[("co_target_cd", "코드"), ("co_target_nm", "이름")], value="co_target_seq")
def target_help(h: HelpRequest) -> list[dict]:
    """받는 대상. 행의 `co_target_seq`는 구분에 따라 `cc_seq`·`pjt_seq`·`unit_seq`다(구분이 비면 빈 목록)."""
    s = h.session
    kind = code_name(h.ctx.get("target_kind"), session=s)
    if kind == "코스트센터":
        q = _project_centers_visible(select(CoCostCenter).where(CoCostCenter.use_yn == True).order_by(CoCostCenter.cc_code), h)  # noqa: E712
        if h.q:
            q = q.where(or_(CoCostCenter.cc_code.contains(h.q), CoCostCenter.cc_name.contains(h.q)))
        return [{"co_target_seq": c.cc_seq, "co_target_cd": c.cc_code, "co_target_nm": c.cc_name} for c in s.scalars(q.limit(h.limit))]
    allowed = accessible_pjt_seqs(s, h.user)
    if kind == "프로젝트":
        q = select(PjProject).where(PjProject.is_current == True).order_by(PjProject.pjt_no)  # noqa: E712
        if allowed is not None:
            q = q.where(PjProject.pjt_seq.in_(allowed or [-1]))
        if h.q:
            q = q.where(or_(PjProject.pjt_no.contains(h.q), PjProject.pjt_name.contains(h.q)))
        return [{"co_target_seq": p.pjt_seq, "co_target_cd": p.pjt_no, "co_target_nm": p.pjt_name} for p in s.scalars(q.limit(h.limit))]
    if kind == "호기":
        q = select(PjUnit).order_by(PjUnit.pjt_seq, PjUnit.unit_order)
        if allowed is not None:
            q = q.where(PjUnit.pjt_seq.in_(allowed or [-1]))
        if h.q:
            q = q.where(or_(PjUnit.unit_no.contains(h.q), PjUnit.unit_name.contains(h.q)))
        return [{"co_target_seq": u.unit_seq, "co_target_cd": u.unit_no, "co_target_nm": u.unit_name} for u in s.scalars(q.limit(h.limit))]
    return []
