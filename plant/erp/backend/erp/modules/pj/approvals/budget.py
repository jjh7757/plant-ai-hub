"""실행예산 결재 연동 `PjtBudget`의 본문·확정·확정취소 (ERP 02 5.4절 S27 규칙 4, S29, 9절, 연동 계약 4.1·5.1절, 모듈 구현 안내 3절).

전자결재문서설정(01 seed `s170_confirm_appr.py`)의 `PjtBudget` 행이 가리키는 이름 그대로 등록한다. 화면 연결은 `seed/s618_pj_config.py`(`FrmWPJBudget`, `budget_seq`, `budget_no`, `pj_budget`).

| 이름 | 장식자 | 하는 일 |
|---|---|---|
| `PjtBudget.body` | `@appr_body` | [결재상신]의 IF-GW-02 본문 (`budget_services.build_budget_body`) |
| `예산확정` | `@appr_confirm` | 결재완료(IF-GW-03 완료)의 확정 처리 (`budget_services.confirm_budget`). 확정자는 완료 이벤트의 실제 처리자 |
| `예산확정` | `@appr_cancel` | 확정취소 (`budget_services.cancel_confirm`: 최종 차수이고 진행률 매출에 쓰이지 않았을 때만) |

확정 처리가 실패하면(프로젝트 완료·중단, 앞 차수 미확정 …) `AppError`로 올라가 01의 결재 엔진이 savepoint를 되돌리고 결재중에 머문 채
IF-GW-04로 `확정실패`와 사유를 회신한다. 성공 회신의 `result`에는 실행예산번호 `budget_no`와 차수 `rev`가 실린다.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from plant_common.approval import ApprBody, appr_body, appr_cancel, appr_confirm
from plant_common.web.principal import Principal

from ...sy.appr import appr_access
from .. import services as pj
from ..models import PjBudget

from .. import budget_services as bs


@appr_body("PjtBudget.body")
def budget_body(session: Session, doc_seq: int, user: Principal | None = None) -> ApprBody:
    return bs.build_budget_body(session, doc_seq, user)


@appr_confirm("예산확정")
def budget_confirm(session: Session, doc_seq: int, confirmer_user_seq: int | None) -> dict:
    result = bs.confirm_budget(session, doc_seq, confirmer_user_seq)
    session.flush()
    return {**result, "confirmer": bs.user_label(session, confirmer_user_seq)}


@appr_cancel("예산확정")
def budget_cancel(session: Session, doc_seq: int, user_seq: int | None) -> None:
    bs.cancel_confirm(session, doc_seq, user_seq)


@appr_access("PjtBudget")
def budget_access(session: Session, user: Principal, doc_seq: int) -> None:
    """결재상신·결재상태도 그 프로젝트의 데이터 권한(8.3절)을 본다. 문서가 없으면 엔진이 먼저 거절한다."""
    b = session.get(PjBudget, doc_seq)
    pj.assert_projects_access(session, user, [b.pjt_seq] if b is not None else [])
