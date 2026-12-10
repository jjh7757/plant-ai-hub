"""05-14 교정 성적서 첨부 묶음의 문서 범위 (sy `attach_guard`): 계측기의 공장."""

from __future__ import annotations

from ..sy.attach_guard import DocScope, register_attach_guard


def _calib_doc(s, doc) -> DocScope | None:
    from .models import ClGauge

    g = s.get(ClGauge, doc["gauge_seq"])
    return DocScope(plant_seq=g.plant_seq) if g else None


register_attach_guard("cl_calib", _calib_doc)
