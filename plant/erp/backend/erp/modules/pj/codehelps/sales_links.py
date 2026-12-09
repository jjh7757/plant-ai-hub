"""매출·청구·입금 문서의 전표 원천 등록 (ERP 02 9절 "자동전표 만들기·지우기", 05 4.4절).

`autodiscover`가 `codehelps/` 폴더의 파일을 모두 불러오므로 불러오는 것만으로 등록된다.

| 원천 종류 | 전표유형 | 원천 문서 | 등록 |
|---|---|---|---|
| `SLINV` | 출고매출 | `sl_pjt_invoice`(S47 [매출전표처리]) | `build_request`, `on_posted` |
| `SLTAXBILL` | 세금계산서매출 | `sl_pjt_tax_bill`(S48 [전표처리]) | 같음 |
| `SLRECEIPT` | 입금 | `sl_pjt_receipt`(S50 [전표처리]) | 같음 |

세 유형 모두 "전표에서 삭제불가"라 `on_deleted`는 등록하지 않는다(원천 화면의 [전표취소]가 `delete_auto_slip`을 부르고 문서의 전표 칸을 스스로 비운다).
`PJCOST`·`SLPROGSAL`(비용·진행률 매출)은 2차라 등록하지 않는다.
"""

from __future__ import annotations

from ...ac.services import register_slip_origin
from .. import sales_services as ss

register_slip_origin(ss.ORIGIN_INV, build_request=ss.build_invoice_request, on_posted=ss.on_invoice_posted)
register_slip_origin(ss.ORIGIN_BILL, build_request=ss.build_bill_request, on_posted=ss.on_bill_posted)
register_slip_origin(ss.ORIGIN_RCPT, build_request=ss.build_receipt_request, on_posted=ss.on_receipt_posted)
