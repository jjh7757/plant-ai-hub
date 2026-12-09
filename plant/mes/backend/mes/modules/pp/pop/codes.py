"""POP 화면이 읽는 코드 목록 (MES 03 5.4·5.7·5.11절, 백엔드-약속.md 4.6절).

| 주소 (`/api/v1/pop/pp`) | 기능 | 화면 |
|---|---|---|
| `GET codes?major=` | — | P03-04 작업정지사유(3504)·호출(3505·3506)·P03-10 이기방법(3513) 등의 목록. 허용 대분류만, 그 밖은 403 |
| `GET defect-types?proc=` | — | P03-06 불량코드 목록(ERP `md_defect_type`). `proc`(공정코드 또는 키)이 있으면 그 공정의 검사항목에 걸린 것을 앞에 |

로그인한 작업자면 읽을 수 있다(기능 권한 없음). 코드 목록은 사용자가 고칠 수 있으므로(3504·3513) 화면이 값을 박지 않고 여기서 읽는다.
"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from plant_common.errors import Forbidden, Invalid

from ...md.models import MdDefectType, MdProc, MdProcInspItem
from ...sy import services as _sy
from ...sy.models import SyCodeMajor
from ...sy.pop_services import PopCtx, pop_api

router = APIRouter(prefix="/api/v1/pop/pp", tags=["pop-pp"])

# POP 화면이 읽어도 되는 03 대분류(그 밖은 403). 3504 작업정지사유, 3505 호출구분, 3506 호출사유, 3507 호출상태,
# 3513 이기방법, 3514 피스상태, 3515 투입구분.
POP_MAJORS = ("3504", "3505", "3506", "3507", "3513", "3514", "3515")


def _col_defs(s, major: str) -> dict[int, tuple[str, str | None]]:
    """대분류의 추가 열 정의 `{번호: (열 이름, 형식)}`(`attrN_name`·`attrN_type`)."""
    m = s.get(SyCodeMajor, major)
    out: dict[int, tuple[str, str | None]] = {}
    for i in range(1, 6):
        name = getattr(m, f"attr{i}_name", None) if m is not None else None
        if name:
            out[i] = (name, getattr(m, f"attr{i}_type", None))
    return out


@router.get("/codes", summary="POP 코드 목록(허용 대분류만)")
@pop_api(program="P03-01")
def codes(ctx: PopCtx, major: str):
    major = (major or "").strip()
    if not major:
        raise Invalid("대분류를 넣으십시오.")
    if major not in POP_MAJORS:
        raise Forbidden(f"POP에서 읽을 수 없는 코드 대분류입니다: {major}", code="forbidden")
    s = ctx.session
    cols = _col_defs(s, major)
    rows = []
    for r in _sy.code_list(major, session=s):
        attrs = {}
        for i, (name, kind) in cols.items():
            v = r.get(f"attr{i}")
            if v in (None, ""):
                continue
            attrs[name] = (_sy.code_name(v, session=s) or v) if kind == "code" else v
        row = {"code": r["code"], "name": r["name"], "sort_order": r["sort_order"]}
        if attrs:
            row["attrs"] = attrs
        rows.append(row)
    return {"major": major, "rows": rows}


@router.get("/defect-types", summary="ERP 불량유형 목록(P03-06 불량코드)")
@pop_api(program="P03-06")
def defect_types(ctx: PopCtx, proc: str | None = None):
    s = ctx.session
    near: set[int] = set()
    if proc:
        p = s.scalars(select(MdProc).where(MdProc.proc_cd == proc)).first()
        if p is None and proc.isdigit():
            p = s.get(MdProc, int(proc))
        if p is not None:
            near = set(s.scalars(select(MdProcInspItem.insp_item_seq).where(MdProcInspItem.proc_seq == p.proc_seq)))
    rows = list(s.scalars(select(MdDefectType).where(MdDefectType.use_yn == True)  # noqa: E712
                          .order_by(MdDefectType.defect_type_cd)))
    rows.sort(key=lambda d: 0 if (d.insp_item_seq in near) else 1)  # 정렬은 안정적이라 같은 무리 안은 코드순
    return {"proc": proc, "rows": [{"defect_type_cd": d.defect_type_cd, "defect_type_name": d.defect_type_name,
                                    "insp_item_seq": d.insp_item_seq, "near_proc": d.insp_item_seq in near} for d in rows]}
