"""04 WPS·PQR·P번호·이음유형 화면(04-01·04-02·04-03·04-16·04-17)이 함께 쓰는 칸·도우미와 코드도움 `pqr`·`wd_insp_item`.

- 공장 칸과 데이터 권한(공장)은 01 기준정보 화면의 것을 그대로 쓴다(`md/screens/_common.py`). WPS·PQR·이음유형·P번호는 공장이 없는 기준이라
  공장 권한은 04-03(이음을 읽는 화면)에서만 건다.
- 등급(8.3절): WPS 개정·PQR은 등급이 열람 상한(`grade_ceiling`)보다 높으면 목록에서 빼고 열 수 없다(403). 본문 파일은 첨부 API가 파일 등급으로 따로 막는다.
- 코드도움 `pqr`: 인증된(`승인`) PQR만(WPS 조합에 고를 수 있는 것, 5.10절 규칙 ①). `wd_insp_item`: 01 검사항목(이음 검사 요구의 방법).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from plant_common.errors import Forbidden
from plant_common.screen import F, HelpRequest, ScreenContext, codehelp

from .... import lookups
from ...md.models import MdInspItem, MdPlant
from ...md.screens._common import audit_cols, fill_audit, need_read_plant, need_write_plant, plant_cond, read_plants, truth, write_plants
from ...md.screens._doc_common import user_labels
from ...sy.services import code, grade_ceiling, grade_level, has_func
from ..models import WdPqr

__all__ = ["F", "audit_cols", "fill_audit", "need_read_plant", "need_write_plant", "plant_cond", "read_plants", "write_plants", "truth",
           "user_labels", "require_func", "over_ceiling", "need_grade", "default_plant", "DEFAULT_GRADE", "DEFAULT_ORIGIN", "MM", "PCT"]

DEFAULT_GRADE = "1511002"  # 사내 (1511 공개·사내·대외비·통제기술 — 고정 코드의 둘째)
DEFAULT_PQR_GRADE = "1511003"  # 대외비
DEFAULT_ORIGIN = "1512001"  # 자사

# 소수 2자리까지의 수(mm, %): 화면 틀의 `rate`가 소수 2자리다. 값 종류는 DB의 decimal(9,2)·(5,1)과 맞춘다.
MM = "rate"
PCT = "rate"

if "pqr" not in lookups.LOOKUPS:
    lookups.register_lookup("pqr", WdPqr, "pqr_seq", "pqr_no", "processes", code_suffix="_no")
if "wd_insp_item" not in lookups.LOOKUPS:
    lookups.register_lookup("wd_insp_item", MdInspItem, "insp_item_seq", "insp_item_cd", "insp_item_name")


def require_func(ctx: ScreenContext, func_cd: str, what: str) -> None:
    """기능 권한(8.2절)은 화면의 읽고쓰기 권한과 따로다. 없으면 403."""
    if not has_func(ctx.user, func_cd, session=ctx.session):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.")


def over_ceiling(ctx: ScreenContext, grade: Any) -> bool:
    """문서 등급이 로그인한 사람의 열람 상한을 넘는가(8.3절)."""
    s = ctx.session
    return grade_level(grade, session=s) > grade_level(grade_ceiling(ctx.user, session=s), session=s)


def need_grade(ctx: ScreenContext, grade: Any, what: str = "문서") -> None:
    if over_ceiling(ctx, grade):
        raise Forbidden(f"이 {what}의 등급이 열람 상한을 넘어 열 수 없습니다.")


def default_plant(ctx: ScreenContext) -> dict:
    """Jump로 공장★ 조회조건이 필요한 화면(04-03)을 열 때 채울 공장: 로그인한 사람의 공장이 읽기 공장이면 그것, 아니면 첫 읽기 공장."""
    from ...md.models import MdWorker

    s = ctx.session
    plants = read_plants(ctx)
    w = s.get(MdWorker, ctx.user.emp_seq) if ctx.user.emp_seq else None
    seq = w.plant_seq if w is not None and w.plant_seq in plants else (plants[0] if plants else None)
    if seq is None:
        return {}
    p = s.get(MdPlant, seq)
    return {"plant_seq": seq, "plant_cd": p.biz_unit_cd, "plant_nm": p.plant_name}


@codehelp("pqr", columns=[("pqr_no", "PQR 번호"), ("pqr_nm", "프로세스"), ("p_no", "P번호"), ("thk_mm", "두께(mm)")], value="pqr_seq")
def pqr_help(h: HelpRequest) -> list[dict]:
    """인증된(`승인`) PQR. 열람 상한을 넘는 등급은 내지 않는다."""
    s = h.session
    ceil = grade_level(grade_ceiling(h.user, session=s), session=s)
    q = select(WdPqr).where(WdPqr.status == code("1510", "승인", session=s))
    if h.q:
        q = q.where(WdPqr.pqr_no.contains(h.q) | WdPqr.processes.contains(h.q))
    rows = []
    for r in s.scalars(q.order_by(WdPqr.pqr_no).limit(h.limit * 2)):
        if grade_level(r.sec_grade, session=s) > ceil:
            continue
        rows.append({"pqr_seq": r.pqr_seq, "pqr_no": r.pqr_no, "pqr_nm": r.processes, "p_no": f"{r.p_no_a}-{r.p_no_b}",
                     "thk_mm": r.thk_mm})
    return rows[:h.limit]


@codehelp("wd_insp_item", columns=[("wd_insp_item_cd", "검사항목코드"), ("wd_insp_item_nm", "검사항목")], value="wd_insp_item_seq")
def insp_item_help(h: HelpRequest) -> list[dict]:
    q = select(MdInspItem).where(MdInspItem.use_yn == True, MdInspItem.erp_deleted == False)  # noqa: E712
    if h.q:
        q = q.where(MdInspItem.insp_item_cd.contains(h.q) | MdInspItem.insp_item_name.contains(h.q))
    return [{"wd_insp_item_seq": i.insp_item_seq, "wd_insp_item_cd": i.insp_item_cd, "wd_insp_item_nm": i.insp_item_name}
            for i in h.session.scalars(q.order_by(MdInspItem.insp_item_cd).limit(h.limit))]
