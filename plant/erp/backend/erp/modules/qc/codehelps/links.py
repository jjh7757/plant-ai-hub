"""ERP 01이 열어 둔 등록형 확장점 중 품질 몫: 품질 문서(검사 의뢰·수입검사·최종검사)가 쓰는 품목은 01 화면에서 지우지 못한다.

`codehelps/` 폴더의 파일은 `autodiscover`가 불러오므로 이 파일을 불러오는 것만으로 등록된다. 품질 문서가 없으면 `None`이라 01 화면을 막지 않는다.
"""

from ...da.services import register_in_use_check
from ..services import item_in_use_reason

register_in_use_check("da_item", item_in_use_reason)
