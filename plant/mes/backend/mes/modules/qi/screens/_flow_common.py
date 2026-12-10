"""05 검사 계획·흐름 화면(05-02~05-05)이 함께 쓰는 도우미와 코드도움 `qi_witness`.

- 코드도움 `qi_witness`: 사용 중인 외부 입회자(05-18). `ctx.insp_party`(6032 이름·코드)가 오면 그 주체만, `ctx.pjt_no`가 오면 그 프로젝트(또는 모두)만.
  행 칸 `qi_witness_seq`·`qi_witness_cd`(소속 거래처명)·`qi_witness_nm`(성명) → 화면 칸 `witness_seq`의 기본 채움 `witness_cd`·`witness_nm`.
- 공장 조건·데이터 권한은 05 기준 화면과 같이 01 `md/screens/_common.py`의 것(8.3절).
- 처리 버튼의 거절은 처리(`*_services`)가 낸 `plant_common.errors`를 그대로 올린다.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from plant_common.errors import Forbidden, Invalid
from plant_common.screen import HelpRequest, ScreenContext, codehelp

from .... import lookups
from ...md.models import MdCust
from ...sy.services import code, code_name, grade_ceiling, grade_level
from ..models import QiWitness
from ._common import need_read_plant, need_write_plant, read_plants

if "qi_witness" not in lookups.LOOKUPS:
    lookups.register_lookup("qi_witness", QiWitness, "witness_seq", "cert_text", "witness_name")


@codehelp("qi_witness", columns=[("qi_witness_nm", "성명"), ("qi_witness_cd", "소속"), ("party_nm", "주체")], value="qi_witness_seq")
def witness_help(h: HelpRequest) -> list[dict]:
    q = select(QiWitness).where(QiWitness.use_yn == True)  # noqa: E712
    party = (h.ctx or {}).get("insp_party")
    if party:
        p = party if (len(str(party)) == 7 and str(party).isdigit()) else code("6032", str(party), session=h.session)
        q = q.where(QiWitness.insp_party == p)
    pjt = (h.ctx or {}).get("pjt_no")
    if pjt:
        q = q.where((QiWitness.pjt_no.is_(None)) | (QiWitness.pjt_no == pjt))
    if h.q:
        q = q.where(QiWitness.witness_name.contains(h.q))
    out = []
    for w in h.session.scalars(q.order_by(QiWitness.witness_name).limit(h.limit)):
        c = h.session.get(MdCust, w.cust_seq)
        out.append({"qi_witness_seq": w.witness_seq, "qi_witness_cd": c.cust_name if c else None, "qi_witness_nm": w.witness_name,
                    "party_nm": code_name(w.insp_party, session=h.session)})
    return out


def cond_plant(ctx: ScreenContext, cond: dict) -> list[int]:
    """조회조건 `공장`★: 읽기 공장인지 보고(403) 조회할 공장 목록을 준다."""
    p = cond.get("plant_seq")
    if p in (None, ""):
        raise Invalid("공장을 고르십시오.", [_fe("cond", "plant_seq", "필수 항목입니다.")])
    need_read_plant(ctx, int(p))
    return [int(p)]


def _fe(block: str, field: str, msg: str):
    from plant_common.errors import FieldError

    return FieldError(block, None, field, msg)


def write_plant(ctx: ScreenContext, plant_seq: int | None, what: str = "저장") -> None:
    need_write_plant(ctx, plant_seq, what)


def read_plant(ctx: ScreenContext, plant_seq: int | None) -> None:
    if plant_seq not in read_plants(ctx):
        raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")


def need_grade(ctx: ScreenContext, grade: Any, what: str = "이 문서") -> None:
    """등급이 사용자의 열람 상한(`grade_ceiling`)보다 높으면 403(7.1절 "ITP 등급, 출력본도 같은 등급", 8.3절)."""
    s = ctx.session
    if grade_level(grade, session=s) > grade_level(grade_ceiling(ctx.user, session=s), session=s):
        raise Forbidden(f"{what}의 등급이 열람 상한을 넘습니다.")


def dt_text(v: Any) -> str | None:
    return v.strftime("%Y-%m-%d %H:%M") if hasattr(v, "strftime") else (str(v) if v else None)
