"""워크센터 10개의 코스트센터 (ERP 04 5.1.5절, 06 3.3절·4.5절). 06의 생성 처리를 불러 만들고 `pd_workcenter.cc_seq`에 둔다.

워크센터 저장 화면이 하는 일과 같다(첫 저장에서 `co.services.create_cost_center("WorkCenter", wc_seq, …)`). 06의 기준 seed(코드·환경설정·
시연 부서 코스트센터 `s699`)와 04의 워크센터 seed(`s690_pd_master.py`) 뒤에 돈다.

분류·비용구분은 06 4.5절 기본값(프로젝트간접·제조)을 쓴다. 코스트센터 코드는 워크센터 코드(`WC110` …)이고 책임부서는 워크센터의 생산부서다.
"""

from __future__ import annotations

from sqlalchemy import select

from ...co.services import create_cost_center
from ..models import PdWorkcenter

ORDER = 700


def run(s) -> None:
    wcs = list(s.scalars(select(PdWorkcenter).order_by(PdWorkcenter.wc_cd)))
    if not wcs:
        raise RuntimeError("04 seed: 워크센터가 없습니다. pd/seed/s690_pd_master.py가 먼저 돌아야 합니다.")
    for wc in wcs:
        if wc.biz_unit_seq is None:
            raise RuntimeError(f"04 seed: 워크센터 {wc.wc_cd}의 사업단위가 없어 코스트센터를 만들 수 없습니다(생산부서가 01 시연 부서에 없다).")
        wc.cc_seq = create_cost_center(s, "WorkCenter", wc.wc_seq, name=wc.wc_name, code_value=wc.wc_cd,
                                       biz_unit_seq=wc.biz_unit_seq, resp_dept_seq=wc.prod_dept_seq)
    s.flush()
