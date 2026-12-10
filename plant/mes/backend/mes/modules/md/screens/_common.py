"""01 기준정보 화면(01-02~01-05, 01-15~01-18)이 함께 쓰는 칸·도우미와 코드도움 `crew_wc`.

- 데이터 권한(01 7.2절): 조회는 읽기 공장만, 저장은 쓰기 공장만(`read_plants`·`need_read_plant`·`need_write_plant`).
- 입력 화면의 시트 끝 열 `최종작업자`·`최종작업일시`(5절 머리말).
- 코드도움 `crew_wc`: "그 공장의 워크센터"(5.3절). 행의 칸 이름은 `{종류}_seq`·`{종류}_cd`·`{종류}_nm`(화면 정의 규격 2.5절)이라
  화면 칸 `wc_seq`에 `crew_wc_seq`→`wc_seq`, `crew_wc_cd`→`wc_cd`, `crew_wc_nm`→`wc_nm`이 채워진다. 종류 이름을 `wc`로 하지 않은 것은
  02 화면이 같은 이름의 코드도움을 만들 때 부딪히지 않게 하려는 것이다.
"""

from __future__ import annotations

import re
from datetime import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Forbidden
from plant_common.screen import F, HelpRequest, ScreenContext, codehelp

from ...md.models import MdPlant, MdWorkcenter
from ...sy.admin_services import user_names
from ...sy.services import data_scope

TRUE = ("1", "true", "y", "yes")
HHMM = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")


def truth(v: Any) -> bool:
    return v is True or str(v).strip().lower() in TRUE


def audit_cols() -> list:
    """입력 화면의 시트 끝 열: 테이블의 `updated_by`·`updated_at`을 `최종작업자`·`최종작업일시`로 회색에 보인다(5절 머리말)."""
    return [F("updated_by_nm", "최종작업자", readonly=True, width=90),
            F("updated_at", "최종작업일시", "datetime", readonly=True, width=140)]


def fill_audit(s: Session, rows: list[dict], objs: list) -> list[dict]:
    names = user_names(s, {getattr(o, "updated_by", None) for o in objs})
    for r, o in zip(rows, objs):
        r["updated_by_nm"] = names.get(getattr(o, "updated_by", None))
        r["updated_at"] = getattr(o, "updated_at", None)
    return rows


def plant_cond(required: bool = True) -> Any:
    """조회조건 첫 칸 `공장`(5절 머리말). 코드도움 `plant`는 읽기 공장만 보인다."""
    return F("plant_seq", "공장", "help", help="plant", required=required)


# ---------------------------------------------------------------- 데이터 권한 (7.2절)


def plant_scope(ctx: ScreenContext) -> dict:
    return data_scope(ctx.user, "공장", session=ctx.session)


def read_plants(ctx: ScreenContext) -> list[int]:
    return plant_scope(ctx)["read"]


def write_plants(ctx: ScreenContext) -> list[int]:
    return plant_scope(ctx)["write"]


def need_read_plant(ctx: ScreenContext, plant_seq: int | None) -> None:
    """조회조건의 공장이 읽기 공장이 아니면 403."""
    if plant_seq is not None and plant_seq not in read_plants(ctx):
        raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")


def need_write_plant(ctx: ScreenContext, plant_seq: int | None, what: str = "저장") -> None:
    """저장할 행의 공장이 쓰기 공장이 아니면 403(7.2절)."""
    if plant_seq is None or plant_seq not in write_plants(ctx):
        raise Forbidden(f"이 공장의 {what} 데이터 권한이 없습니다.")


def plant_names(s: Session, seqs: set[int | None]) -> dict[int, str]:
    seqs = {x for x in seqs if x is not None}
    if not seqs:
        return {}
    return {p: n for p, n in s.execute(select(MdPlant.plant_seq, MdPlant.plant_name).where(MdPlant.plant_seq.in_(seqs)))}


# ---------------------------------------------------------------- 시각 글자 (HH:MM)


def parse_hhmm(v: Any) -> time | None:
    """`HH:MM`(또는 `HH:MM:SS`) → `time`. 비면 None. 틀리면 ValueError."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, time):
        return v.replace(microsecond=0)
    m = HHMM.match(str(v).strip())
    if not m:
        raise ValueError("시각은 HH:MM 형식입니다.")
    h, mi, sec = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    if h > 23 or mi > 59 or sec > 59:
        raise ValueError("시각은 00:00~23:59 사이입니다.")
    return time(h, mi, sec)


# ---------------------------------------------------------------- 코드도움 crew_wc


@codehelp("crew_wc", columns=[("crew_wc_cd", "워크센터코드"), ("crew_wc_nm", "워크센터명")], value="crew_wc_seq")
def crew_wc_help(h: HelpRequest) -> list[dict]:
    """사용 중인 워크센터. 읽기 공장만, `ctx.plant_seq`가 오면 그 공장 것만(작업반의 워크센터는 같은 공장이어야 한다)."""
    plants = data_scope(h.user, "공장", session=h.session)["read"]
    q = select(MdWorkcenter).where(MdWorkcenter.use_yn == True, MdWorkcenter.erp_deleted == False,  # noqa: E712
                                   MdWorkcenter.plant_seq.in_(plants or [-1]))
    v = h.ctx.get("plant_seq")
    try:
        if v not in (None, ""):
            q = q.where(MdWorkcenter.plant_seq == int(v))
    except (TypeError, ValueError):
        pass
    if h.q:
        q = q.where(MdWorkcenter.wc_cd.contains(h.q) | MdWorkcenter.wc_name.contains(h.q))
    return [{"crew_wc_seq": w.wc_seq, "crew_wc_cd": w.wc_cd, "crew_wc_nm": w.wc_name, "plant_seq": w.plant_seq}
            for w in h.session.scalars(q.order_by(MdWorkcenter.wc_cd).limit(h.limit))]
