"""코드도움 `pjt`(프로젝트)와 `pj_unit`(호기) (ERP 02 4.2·8.3절, 구현 안내 6절 "코드도움 `pjt`").

01의 품목조회가 `help="pjt"`로 이미 쓴다. 행 키는 `pjt_seq`·`pjt_cd`(프로젝트번호)·`pjt_nm`(프로젝트명).

- 새 입력의 기본: 현재 차수의 `확정` 프로젝트만 낸다. 작성(확정 전)·완료·중단은 빠진다(4.2절). 이미 진행 중인 문서가 다시 보여 줄 때는
  `register_lookup`의 `fill_help`가 상태와 상관없이 번호·이름을 채운다.
- `ctx.allow_done`이 참이면 완료·중단도 낸다(05 서비스접수 A/S 예외, 4.2절). `ctx.include_unused`가 참이면(조회조건용) 작성 포함 모두 낸다.
- 8.3절 프로젝트 데이터 권한: 프로젝트권한 사원과 슈퍼 권한자(Administrator 포함)만 그 프로젝트를 고를 수 있다. 연동 계정은 이 코드도움을 쓰지 않는다.
- `ctx.biz_unit_seq`, `ctx.type_seq`로 거를 수 있다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ..models import PjProject, PjType, PjUnit
from ..services import accessible_pjt_seqs

# 행에 바로 번호·이름을 채울 때(`fill_help`). 복합 키라 같은 `pjt_seq`의 여러 차수 중 마지막(현재) 차수 값이 남는다.
register_lookup("pjt", PjProject, "pjt_seq", "pjt_no", "pjt_name")
register_lookup("pj_unit", PjUnit, "unit_seq", "unit_no", "unit_name")


@codehelp("pjt", columns=[("pjt_cd", "프로젝트번호"), ("pjt_nm", "프로젝트명"), ("type_nm", "프로젝트유형"), ("status_nm", "진행구분")],
          value="pjt_seq", code_auth_kind="프로젝트")
def pjt_help(h: HelpRequest) -> list[dict]:
    s = h.session
    q = (select(PjProject, PjType).join(PjType, PjType.type_seq == PjProject.type_seq, isouter=True)
         .where(PjProject.is_current == True)  # noqa: E712
         .order_by(PjProject.pjt_no))
    if not h.ctx.get("include_unused"):
        ok = [code("7003", "확정", session=s)]
        if h.ctx.get("allow_done"):
            ok += [code("7003", "완료", session=s), code("7003", "중단", session=s)]
        q = q.where(PjProject.status_cd.in_(ok))
    if h.ctx.get("biz_unit_seq"):
        q = q.where(PjProject.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.ctx.get("type_seq"):
        q = q.where(PjProject.type_seq == int(h.ctx["type_seq"]))
    allowed = accessible_pjt_seqs(s, h.user)
    if allowed is not None:
        q = q.where(PjProject.pjt_seq.in_(allowed or [-1]))
    if h.q:
        q = q.where(or_(PjProject.pjt_no.contains(h.q), PjProject.pjt_name.contains(h.q)))
    return [{"pjt_seq": p.pjt_seq, "pjt_cd": p.pjt_no, "pjt_nm": p.pjt_name, "type_nm": t.type_name if t else None,
             "status_nm": code_name(p.status_cd), "rev": p.rev, "biz_unit_seq": p.biz_unit_seq, "cust_seq": p.cust_seq,
             "plan_from": p.plan_from, "plan_to": p.plan_to, "unit_mgmt_yn": bool(t.unit_mgmt_yn) if t else False}
            for p, t in s.execute(q.limit(h.limit))]


@codehelp("pj_unit", columns=[("pj_unit_cd", "호기품번"), ("pj_unit_nm", "호기품명")], value="pj_unit_seq")
def pj_unit_help(h: HelpRequest) -> list[dict]:
    """`ctx.pjt_seq`를 주면 그 프로젝트의 호기만 낸다(주지 않으면 권한이 있는 모든 프로젝트의 호기). 권한 없는 프로젝트의 호기는 어느 쪽이든 안 나온다."""
    q = select(PjUnit).order_by(PjUnit.pjt_seq, PjUnit.unit_order)
    if h.ctx.get("pjt_seq"):
        q = q.where(PjUnit.pjt_seq == int(h.ctx["pjt_seq"]))
    allowed = accessible_pjt_seqs(h.session, h.user)  # 프로젝트를 정해 줘도 권한을 본다(8.3절)
    if allowed is not None:
        q = q.where(PjUnit.pjt_seq.in_(allowed or [-1]))
    if h.q:
        q = q.where(or_(PjUnit.unit_no.contains(h.q), PjUnit.unit_name.contains(h.q)))
    return [{"pj_unit_seq": u.unit_seq, "pj_unit_cd": u.unit_no, "pj_unit_nm": u.unit_name, "pjt_seq": u.pjt_seq,
             "unit_order": u.unit_order, "item_seq": u.item_seq, "is_delivered": bool(u.is_delivered)}
            for u in h.session.scalars(q.limit(h.limit))]
