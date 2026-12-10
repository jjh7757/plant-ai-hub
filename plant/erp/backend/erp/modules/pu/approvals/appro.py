"""구매품의 결재 연동 처리 (ERP 03 5.5·7.9·9.1절, 연동 계약 4.1·5.1절, 모듈 구현 안내 3절 "결재 연동").

전자결재문서설정(01 seed `s170_confirm_appr.py`)의 `ApprovalReqPMS`(프로젝트구매품의) 행이 가리키는 이름 그대로 등록한다.

| 이름 | 장식자 | 하는 일 |
|---|---|---|
| `ApprovalReqPMS.body` | `@appr_body` | [결재상신]의 IF-GW-02 본문 (`services.build_appro_body`) |
| `구매품의확정` | `@appr_confirm` | 결재완료(IF-GW-03 완료)의 확정 처리 (`services.confirm_appro`) |
| `구매품의확정` | `@appr_cancel` | 확정취소 (`appro_services.cancel_appro_confirm`) |
| `구매품의확정` | `@appr_confirm_failed` | 확정 실패 뒤 사유를 `confirm_fail_msg`에 남긴다 |

확정 이름이 같은 일반 구매품의(`ApprovalReq`, 2차)도 같은 확정·확정취소 처리를 쓴다. 본문 이름은 2차라 등록하지 않았다.

확정 실패 사유: 01의 결재 엔진은 확정 처리를 savepoint 안에서 돌리고 실패하면 되돌린 뒤, 같은 트랜잭션에서
`@appr_confirm_failed("구매품의확정")`을 부른다. 이 파일이 그 자리에서 `pu_appro.confirm_fail_msg`에 사유를 쓴다
(연동 계약 5.1절 "실패 사유가 IF-GW-04로 표시된다"의 ERP 쪽 짝).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from plant_common.approval import ApprBody, appr_body, appr_cancel, appr_confirm, appr_confirm_failed

from .. import appro_services, services
from ...sy.appr import appr_access
from plant_common.web.principal import Principal

from ..models import PuAppro, PuApproRow
from ..req_services import assert_doc_access


@appr_body("ApprovalReqPMS.body")
def appro_body(session: Session, doc_seq: int) -> ApprBody:
    return services.build_appro_body(session, doc_seq)


@appr_confirm("구매품의확정")
def appro_confirm(session: Session, doc_seq: int, confirmer_user_seq: int | None) -> dict:
    return services.confirm_appro(session, doc_seq, confirmer_user_seq)


@appr_cancel("구매품의확정")
def appro_cancel(session: Session, doc_seq: int, user_seq: int | None) -> None:
    appro_services.cancel_appro_confirm(session, doc_seq, user_seq)


@appr_confirm_failed("구매품의확정")
def appro_confirm_failed(session: Session, doc_seq: int, reason: str) -> None:
    a = session.get(PuAppro, doc_seq)
    if a is not None:
        a.confirm_fail_msg = reason[:500]


@appr_access("ApprovalReqPMS")
@appr_access("ApprovalReq")
def appro_access(session: Session, user: Principal, doc_seq: int) -> None:
    """결재상신·결재상태도 문서의 행 프로젝트 전부에 권한이 있어야 한다(8.1절). 문서가 없으면 엔진이 먼저 거절한다."""
    assert_doc_access(session, user, PuApproRow, "appro_seq", doc_seq)
