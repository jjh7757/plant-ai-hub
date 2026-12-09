"""영업(sl)이 다른 모듈에 주는 처리 (ERP 05 5.1절 규칙 ④, 4.2절).

설계서 9절의 "05가 내주는 처리" 표는 전부 회계(ac) 쪽이다(`erp.modules.ac.services`). 영업이 내줄 처리는 설계서가 따로
표로 적지 않았고 5.1절 규칙 ④(프로젝트가 처음 저장되면 견적의 `pjt_seq`와 상태 `수주`가 채워진다)에서 나온 하나뿐이다.

| 처리 | 함수 | 설계서 | 지금 |
|---|---|---|---|
| 견적 수주 처리 | `mark_estimate_ordered` | 5.1 규칙 ④, 4.1 | 구현 |

서비스처리 → 04 기타출고, 서비스매출 전표(05 `create_auto_slip`)는 영업이 **부르는** 처리다(`ac/NEEDS.md`).
`PENDING`은 비어 있다. 견적·서비스 화면(2차)의 처리는 화면 단계가 `screens/`에 만든다.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from plant_common.audit import log_change
from plant_common.codes import code
from plant_common.errors import Conflict, NotFound

from .models import SlEstimate

PENDING: list[str] = []


def mark_estimate_ordered(s: Session, estimate_seq: int, pjt_seq: int) -> None:
    """견적을 수주로 바꾸고 만들어진 프로젝트를 남긴다 (5.1절 규칙 ④, 4.1절 상태 표).

    02 프로젝트입력이 견적에서 넘어온 프로젝트(`pj_project.estimate_seq`)를 **처음 저장할 때** 같은 트랜잭션에서 부른다.
    (02 설계서는 이 호출을 적지 않았다. `ac/NEEDS.md`의 어긋난 곳 참고.)

    인자: `estimate_seq`(견적), `pjt_seq`(수주로 만든 프로젝트).
    오류: `NotFound`(견적 없음), `Conflict`(상태가 `확정`이 아님. 이미 같은 프로젝트로 `수주`면 아무것도 하지 않고 통과한다).
    같은 트랜잭션에서 하는 일: `status` = `수주`, `pjt_seq` 채움, 변경 이력 `수주`.
    """
    e = s.get(SlEstimate, estimate_seq)
    if e is None:
        raise NotFound("견적이 없습니다.")
    ordered = code("4003", "수주", session=s)
    if e.status == ordered and e.pjt_seq == pjt_seq:
        return
    if e.status != code("4003", "확정", session=s):
        raise Conflict("확정된 견적만 수주로 넘길 수 있습니다.")
    log_change("sl_estimate", estimate_seq, "수주", {"status": [e.status, ordered], "pjt_seq": [e.pjt_seq, pjt_seq]}, session=s)
    e.status, e.pjt_seq = ordered, pjt_seq
    s.flush()
