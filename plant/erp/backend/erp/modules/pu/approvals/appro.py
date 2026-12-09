"""구매품의 결재 연동 처리 (ERP 03 5.5·7.9·9.1절, 연동 계약 4.1·5.1절, 모듈 구현 안내 3절 "결재 연동").

전자결재문서설정(01 seed `s170_confirm_appr.py`)의 `ApprovalReqPMS`(프로젝트구매품의) 행이 가리키는 이름 그대로 등록한다.

| 이름 | 장식자 | 하는 일 |
|---|---|---|
| `ApprovalReqPMS.body` | `@appr_body` | [결재상신]의 IF-GW-02 본문 (`services.build_appro_body`) |
| `구매품의확정` | `@appr_confirm` | 결재완료(IF-GW-03 완료)의 확정 처리 (`services.confirm_appro`) |
| `구매품의확정` | `@appr_cancel` | 확정취소 (`appro_services.cancel_appro_confirm`) |

확정 이름이 같은 일반 구매품의(`ApprovalReq`, 2차)도 같은 확정·확정취소 처리를 쓴다. 본문 이름은 2차라 등록하지 않았다.

확정 실패 사유: 01의 결재 엔진은 확정 처리를 savepoint 안에서 돌리고 실패하면 되돌린다. 그러면 `confirm_fail_msg`에 쓴 값도 사라지므로,
`services.confirm_appro`가 `Session.info`에 사유를 남기고, 되돌림 직후의 첫 flush(`before_flush`)에서 이 파일이 `pu_appro.confirm_fail_msg`에 다시 쓴다
(연동 계약 5.1절 "실패 사유가 IF-GW-04로 표시된다"의 ERP 쪽 짝).
"""

from __future__ import annotations

from sqlalchemy import event
from sqlalchemy.orm import Session

from plant_common.approval import ApprBody, appr_body, appr_cancel, appr_confirm

from .. import appro_services, services
from ..models import PuAppro


@appr_body("ApprovalReqPMS.body")
def appro_body(session: Session, doc_seq: int) -> ApprBody:
    return services.build_appro_body(session, doc_seq)


@appr_confirm("구매품의확정")
def appro_confirm(session: Session, doc_seq: int, confirmer_user_seq: int | None) -> dict:
    return services.confirm_appro(session, doc_seq, confirmer_user_seq)


@appr_cancel("구매품의확정")
def appro_cancel(session: Session, doc_seq: int, user_seq: int | None) -> None:
    appro_services.cancel_appro_confirm(session, doc_seq, user_seq)


@event.listens_for(Session, "before_flush")
def _keep_confirm_fail_msg(session: Session, flush_context, instances) -> None:
    """savepoint가 되돌려진 뒤 첫 flush에서 남겨 둔 확정 실패 사유를 다시 쓴다.

    되돌림 이벤트(`after_soft_rollback`)는 savepoint 컨텍스트가 아직 닫히는 중이라 거기서는 SQL을 낼 수 없다. 01의 확정 처리는 실패
    뒤 곧바로 IF-GW-04 대기열을 쌓으며 flush하므로 그 flush에서 객체 값만 바꾸면 같은 트랜잭션에 실린다."""
    pending = session.info.get(services.CONFIRM_FAIL_KEY)
    if not pending:
        return
    for appro_seq, msg in list(pending.items()):
        a = session.get(PuAppro, appro_seq)
        if a is not None:
            a.confirm_fail_msg = msg
        pending.pop(appro_seq, None)
