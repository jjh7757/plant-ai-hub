"""05 부적합 첨부 묶음의 문서 범위 (sy `attach_guard`, 01 7.11절).

- `nc_ncr`(사진·기술 검토서·폐기 확인서): 공장·등급 칸이 있어 자동 판정. POP 부적합 창(P05-07)이 사진을 올리므로 POP에서도 연다.
- `nc_consent`(동의·승인 서명본), `nc_ncr_report`(05-12 출력 묶음): 그 부적합의 공장·등급으로 푼다.
"""

from __future__ import annotations

from ..sy.attach_guard import DocScope, register_attach_guard


def _consent_doc(s, doc) -> DocScope | None:
    from .models import NcNcr

    n = s.get(NcNcr, doc["ncr_seq"])
    return DocScope(plant_seq=n.plant_seq, sec_grade=n.sec_grade) if n else None


register_attach_guard("nc_ncr", None, pop=True)
register_attach_guard("nc_consent", _consent_doc)
