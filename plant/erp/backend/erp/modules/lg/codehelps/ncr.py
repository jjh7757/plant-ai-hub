"""코드도움 `lg_ncr`(부적합) — 기타출고입력의 부적합번호 칸 (ERP 04 5.6.7절, 6.5절 `qc_ncr`).

- 행: `lg_ncr_seq`, `lg_ncr_cd`(= 부적합번호), `lg_ncr_nm`(= 대상 글). 부적합은 MES가 원천이라 읽기만 한다.
- 프로젝트 데이터 권한이 없는 프로젝트의 부적합은 내지 않는다(`register_lookup`의 표시 풀이는 값으로 이름만 찾으므로 권한과 무관하다).
- 04의 품질(`qc`)이 같은 이름의 코드도움을 만들 때 겹치지 않게 `lg_` 접두어를 붙였다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ...pd.req_services import project_visible
from ...qc.models import QcNcr

register_lookup("lg_ncr", QcNcr, "ncr_seq", "ncr_no", "target_desc")


@codehelp("lg_ncr", columns=[("lg_ncr_cd", "부적합번호"), ("lg_ncr_nm", "대상"), ("issue_date", "발행일")], value="lg_ncr_seq")
def ncr_help(h: HelpRequest) -> list[dict]:
    q = select(QcNcr).order_by(QcNcr.issue_date.desc(), QcNcr.ncr_no.desc())
    if (vis := project_visible(h.session, h.user, QcNcr.pjt_seq)) is not None:  # 02 8.3 권한 없는 프로젝트의 부적합은 내지 않는다
        q = q.where(vis)
    if h.q:
        q = q.where(or_(QcNcr.ncr_no.contains(h.q), QcNcr.target_desc.contains(h.q)))
    return [{"lg_ncr_seq": n.ncr_seq, "lg_ncr_cd": n.ncr_no, "lg_ncr_nm": n.target_desc,
             "issue_date": n.issue_date.isoformat() if n.issue_date else None} for n in h.session.scalars(q.limit(h.limit))]
