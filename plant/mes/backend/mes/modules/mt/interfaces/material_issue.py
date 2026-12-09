"""IF-MES-09 자재출고 통지 받는 주소 `POST /if/v1/mes/material-issues` (MES 03 9.7절). 받는 처리 본문은 `mt/receive.py`의 `mt_receive_issue`다.

연동 계정 `erp-to-mes`만 부른다(01 9.3절). 서명·시각·요청ID·기록은 `@if_endpoint`가 한다. 기록의 연동 키는 출고번호다.
"""

from __future__ import annotations

from mes.modules.ifm.services import if_endpoint

from ..receive import IF_NO, PATH, check_body, key_of, mt_receive_issue

if_endpoint(IF_NO, PATH, key_of=key_of, validate=check_body)(mt_receive_issue)
