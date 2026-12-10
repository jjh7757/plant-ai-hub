"""ERP 01이 열어 둔 등록형 확장점 중 생산 몫(모듈 구현 안내 6절 표).

`codehelps/` 폴더의 파일은 `autodiscover`가 불러오므로 이 파일을 불러오는 것만으로 등록된다. 등록한 검사는 생산 문서가 없으면
`None`을 돌려주므로 ERP 01 화면(창고·품목단위)을 막지 않는다.

02 `pj/services.py`의 `register_bom_progress_source`에는 생산의뢰 단계 수량(`req_progress_total`)을 등록한다. 02의 재료자원 진행수량은
03(구매요청 + 외주계약요청)과 04(생산의뢰)의 합이다.
"""

from ...da.services import register_in_use_check, register_item_unit_use_check
from ...pj.services import register_bom_progress_source
from ..services import item_in_use_reason, item_unit_use_reason, req_progress_total, unit_in_use_reason, wh_in_use_reason

register_in_use_check("da_wh", wh_in_use_reason)
register_in_use_check("da_item", item_in_use_reason)
register_in_use_check("da_unit", unit_in_use_reason)
register_item_unit_use_check(item_unit_use_reason)
register_bom_progress_source(req_progress_total)
