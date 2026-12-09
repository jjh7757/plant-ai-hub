"""파일 조회 `GET /if/v1/erp/files/{파일키}` (ERP 01 9.5절, 연동 계약 4.1·4.3·6절).

- 그룹웨어(`gw-to-erp`, IF-GW-02 첨부): 작성중(유효)·결재중·보류인 결재 연동 건이 보낸 IF-GW-02 본문의 파일만.
  IF-GW-02 본문은 저장하지 않으므로(작성 화면 주소가 비밀이라 기록은 요약) 그 건의 원천 문서에 본문 만들기 처리를
  다시 돌려 `attach_group_seq`의 파일 목록과 대조한다.
- MES(`mes-to-erp`, IF-MES-09 자재성적서): 대기열에 남은 IF-MES-09 보냄 건의 본문에 `/if/v1/erp/files/{파일키}`가
  실려 있을 때만. 성공한 건의 본문은 30일 뒤 비워지므로(7.11절) 그 뒤에는 404다.
- 그 밖은 404. 내준 것과 거절한 것 모두 연동 기록에 남는다(수신 장식자). 서명의 본문 자리는 빈 문자열이다.
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi.responses import Response
from sqlalchemy import select

from plant_common import approval as reg
from plant_common import attach as attachmod
from plant_common.codes import code
from plant_common.errors import NotFound
from plant_common.integration.accounts import direction_code
from plant_common.integration.inbound import InboundRequest, if_endpoint

from ...ifm.models import IfOutbox
from .. import appr
from ..models import SyApprDocCfg, SyApprLink


def _gw_sent(s, key: str) -> bool:
    open_states = [code("1009", n) for n in ("작성중", "결재중", "보류")]
    for link in s.scalars(select(SyApprLink).where(SyApprLink.link_status.in_(open_states))):
        if link.link_status == code("1009", "작성중") and not appr._valid_composing(link):
            continue
        c = s.get(SyApprDocCfg, link.doc_kind_seq)
        fn = reg.BODY.get(c.print_service or "") if c else None
        if fn is None:
            continue
        body = fn(s, link.erp_doc_seq)
        for f in attachmod.list_files(body.attach_group_seq, session=s):
            if attachmod.file_key(f.attach_group_seq, f.serl) == key:
                return True
    return False


def _mes_sent(s, key: str) -> bool:
    needle = f"/if/v1/erp/files/{key}"
    q = (select(IfOutbox.outbox_seq).where(IfOutbox.if_no == "IF-MES-09", IfOutbox.direction == direction_code("보냄"),
                                           IfOutbox.payload.contains(needle)).limit(1))
    for oid in s.scalars(q):
        row = s.get(IfOutbox, oid)
        # contains는 앞부분만 같은 키(12-1 ↔ 12-10)도 잡으므로 끝 글자를 확인한다
        text = row.payload or ""
        i = text.find(needle)
        while i >= 0:
            nxt = text[i + len(needle): i + len(needle) + 1]
            if not nxt.isdigit():
                return True
            i = text.find(needle, i + 1)
    return False


@if_endpoint(("IF-GW-02", "IF-MES-09"), "/erp/files/{file_key}", method="GET")
def get_file(req: InboundRequest):
    s = req.session
    key = req.path_params.get("file_key", "")
    try:
        group_seq, serl = attachmod.parse_file_key(key)
    except NotFound:
        raise NotFound("없는 파일입니다.") from None
    allowed = _gw_sent(s, key) if req.if_no == "IF-GW-02" else _mes_sent(s, key)
    if not allowed:
        raise NotFound("없는 파일입니다.")
    row, data = attachmod.read_file(group_seq, serl, session=s)
    return Response(content=data, media_type=row.content_type or "application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(row.file_name)}",
                             "X-File-Hash": row.file_hash or ""})
