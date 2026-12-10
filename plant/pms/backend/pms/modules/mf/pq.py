"""IF-PMS-08 수신의 갈래 나누기 (설계서 05 7.1절 "프로젝트 찾기", 9.1절 `mf_receive_pq`). `kind`로 자재·품질을 가른다."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Invalid

from ..sy.services import hold_inbound


def dispatch(s: Session, *, body: dict, if_request_id: str | None = None):
    from ..pj.models import PjProject

    if not isinstance(body, dict):
        raise Invalid("본문이 올바르지 않습니다.")
    kind = body.get("kind")
    if kind not in ("materials", "quality"):
        raise Invalid(f"kind는 materials 또는 quality여야 합니다: {kind!r}")
    pjt_no = str(body.get("pjt_no") or "").strip()
    if not pjt_no:
        raise Invalid("프로젝트번호(pjt_no)가 없습니다.")
    project = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == pjt_no)).first()
    if project is None:  # IF-PMS-02가 아직 처리되지 않았다: 200으로 받고 보류, 02가 프로젝트를 만든 직후 release_hold(7.1절)
        return hold_inbound(f"프로젝트 없음 {pjt_no}")
    if kind == "materials":
        from . import mat_in

        return mat_in.receive_materials(s, body, if_request_id, project=project)
    from . import quality_in

    return quality_in.receive(s, project=project, body=body, if_request_id=if_request_id)
