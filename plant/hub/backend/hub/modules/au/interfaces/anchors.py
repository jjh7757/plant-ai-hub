"""IF-AI-23 감사 앵커 가져가기 (AI 02 4.3절): `GET /if/v1/hub/audit/anchors?after_seq=`, 계정 `backup-to-hub`.

백업 서버가 매시 5분에 새 앵커를 가져가 허브가 쓸 수 없는 백업 구역에 둔다. 허브는 가져간 사실을 사건 `앵커수거`로 남긴다
(`au_anchor`는 UPDATE가 막혀 있어 표를 고치지 않는다). 응답은 자료 본문 그대로다(연동 계약 6절 "응답"의 예외).
"""

from __future__ import annotations

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from .. import services as au

PAGE = 500


@if_endpoint("IF-AI-23", "/hub/audit/anchors", method="GET")
def anchors(req: InboundRequest) -> InboundResult:
    raw = req.query.get("after_seq") or "0"
    try:
        after = int(raw)
    except ValueError:
        raise Invalid("after_seq는 0 이상의 정수입니다.") from None
    if after < 0:
        raise Invalid("after_seq는 0 이상의 정수입니다.")
    rows = au.anchors_after(req.session, after, PAGE + 1)
    has_more = len(rows) > PAGE
    rows = rows[:PAGE]
    if rows:
        au.record_after_commit(req.session, "앵커수거", actor_kind=au.IF, actor_id=req.account_id,
                               target=f"앵커 {rows[0]['anchor_seq']}~{rows[-1]['anchor_seq']}", result="성공",
                               detail={"after_seq": after, "returned": len(rows), "max_anchor_seq": rows[-1]["anchor_seq"]})
    return InboundResult(processed=len(rows), if_key=f"after:{after}",
                         data={"as_of": clock.now().isoformat(), "after_seq": after, "anchors": rows, "has_more": has_more})
