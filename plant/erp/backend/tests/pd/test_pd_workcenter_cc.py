"""워크센터 10개의 코스트센터 (04 5.1.5절, 06 3.3·4.5절): seed가 06의 생성 처리를 불러 `pd_workcenter.cc_seq`에 둔다."""

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.co.models import CoCostCenter
from erp.modules.pd.models import PdWorkcenter


def test_every_workcenter_has_cost_center(db):  # 04 NEEDS 14 / 06 4.5
    with db() as s:
        wcs = list(s.scalars(select(PdWorkcenter)))
        assert len(wcs) == 10 and all(w.cc_seq for w in wcs)
        for w in wcs:
            cc = s.get(CoCostCenter, w.cc_seq)
            assert cc.src_wc_seq == w.wc_seq and cc.cc_kind == code("8002", "WorkCenter", session=s)
            assert cc.cc_code == w.wc_cd and cc.cc_name == w.wc_name and cc.resp_dept_seq == w.prod_dept_seq
            assert cc.biz_unit_seq == w.biz_unit_seq and cc.use_yn
            assert cc.cc_class == code("8001", "프로젝트간접", session=s) and cc.cost_type == code("3001", "제조", session=s)  # 06 3.3 기본값
        assert len({w.cc_seq for w in wcs}) == 10
