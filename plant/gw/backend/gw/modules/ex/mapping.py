"""매핑과 필드 정의를 읽는 처리 (그룹웨어 04 3.3·3.4·6.2절). 뒤 묶음(`ex_emit`·`ex_receive_result`·화면)이 같이 쓴다.

- `map_by_kind(doc_kind_cd)`·`map_by_form(form_seq)`·`map_by_seq(map_seq)`: 매핑 한 줄을 dict로(없으면 None).
- `map_fields(map_seq, part)`: 그 조각(`머리표`·`명세표`·`처리결과`)의 필드 정의 목록(순서대로). 명세표 설정 줄(field_no 0)은 `spec_setup`이 따로 준다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name

from ..fm.services import form_get
from .models import ExDocMap, ExMapField
from .util import S


def _map_dict(s: Session, m: ExDocMap) -> dict:
    form = form_get(m.form_seq, session=s) or {}
    return {"map_seq": m.map_seq, "doc_kind_cd": m.doc_kind_cd, "doc_kind_name": m.doc_kind_name, "form_seq": m.form_seq,
            "form_cd": form.get("form_cd"), "title_tpl": m.title_tpl, "amount_key": m.amount_key,
            "send_coop": bool(m.send_coop_yn), "comment_mode": code_name(m.comment_mode, session=s),
            "pm_required": m.pm_required, "erp_confirm_name": m.erp_confirm_name, "erp_expect_use_yn": bool(m.erp_expect_use_yn),
            "erp_seen_form_cd": m.erp_seen_form_cd, "erp_seen_kind_name": m.erp_seen_kind_name,
            "erp_seen_confirm_name": m.erp_seen_confirm_name, "erp_seen_at": m.erp_seen_at, "use": bool(m.use_yn),
            "phase": m.phase, "sort_order": m.sort_order}


def map_by_kind(doc_kind_cd: str, *, session: Session | None = None) -> dict | None:
    s = S(session)
    m = s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == doc_kind_cd)).first()
    return _map_dict(s, m) if m else None


def map_by_form(form_seq: int, *, session: Session | None = None) -> dict | None:
    s = S(session)
    m = s.scalars(select(ExDocMap).where(ExDocMap.form_seq == form_seq)).first()
    return _map_dict(s, m) if m else None


def map_by_seq(map_seq: int, *, session: Session | None = None) -> dict | None:
    s = S(session)
    m = s.get(ExDocMap, map_seq)
    return _map_dict(s, m) if m else None


def map_fields(map_seq: int, part: str, *, session: Session | None = None) -> list[dict]:
    """필드 정의(순서대로). `part`는 4503 이름. 명세표 설정 줄(field_no 0)은 넣지 않는다."""
    s = S(session)
    rows = s.scalars(select(ExMapField).where(ExMapField.map_seq == map_seq, ExMapField.part_kind == code("4503", part, session=s),
                                              ExMapField.field_no > 0).order_by(ExMapField.field_no)).all()
    return [{"field_no": r.field_no, "key": r.field_key, "label": r.label, "type": code_name(r.field_type, session=s),
             "required": bool(r.required_yn), "sum": bool(r.sum_yn), "role": code_name(r.role_cd, session=s), "width": r.width,
             "show_doc": bool(r.show_doc_yn), "show_list": bool(r.show_list_yn), "ever_received": bool(r.ever_received_yn)}
            for r in rows]


def spec_setup(map_seq: int, *, session: Session | None = None) -> dict:
    """명세표 설정 줄(6.2절): `{has_total: 합계 행 있음, row_max: 행 수 최대 또는 None}`."""
    s = S(session)
    r = s.get(ExMapField, (map_seq, code("4503", "명세표", session=s), 0))
    return {"has_total": bool(r.sum_yn) if r else False, "row_max": r.width if r else None}


def shown_value(f: dict, v):
    """처리결과 칸에 보일 값. 칸의 역할이 `확정일`이거나 자료형이 `날짜`인데 ERP가 일시 글(`YYYY-MM-DDTHH:MM:SS`)을 실었으면 날짜(`YYYY-MM-DD`)로 줄인다."""
    if isinstance(v, str) and len(v) > 10 and v[10] in "T " and (f.get("role") == "확정일" or f.get("type") == "날짜") \
            and v[:4].isdigit() and v[4] == "-" and v[7] == "-":
        return v[:10]
    return v
