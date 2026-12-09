"""sl/services.py(견적 수주 처리)와 영업의 등록형 확장점."""

import inspect
from datetime import date

import pytest

from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.errors import Conflict, NotFound

from erp.modules.ac import services as ac_services
from erp.modules.da.models import DaCust
from erp.modules.da.services import in_use_reason
from erp.modules.sl import services
from erp.modules.sl.models import SlEstimate, SlService, SlServiceHist
from sqlalchemy import select


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="t")


def _estimate(s, status: str, **kw):
    e = SlEstimate(estimate_no=kw.pop("no", "202612090001"), rev="00", est_date=date(2026, 12, 9), est_name="견적", status=code("4003", status, session=s), **kw)
    s.add(e)
    s.flush()
    return e


def test_pending_empty_and_contract():  # 영업이 내주는 처리는 구현했다
    assert services.PENDING == []
    assert "02" in inspect.getdoc(services.mark_estimate_ordered) and "Conflict" in inspect.getdoc(services.mark_estimate_ordered)


def test_mark_estimate_ordered(db):  # 5.1 규칙 ④, 4.1 상태: 확정 → 수주
    with _ctx(), db() as s:
        e = _estimate(s, "확정")
        services.mark_estimate_ordered(s, e.estimate_seq, 77)
        assert e.status == code("4003", "수주") and e.pjt_seq == 77
        services.mark_estimate_ordered(s, e.estimate_seq, 77)  # 같은 프로젝트로 다시 불러도 통과
        with pytest.raises(Conflict):
            services.mark_estimate_ordered(s, e.estimate_seq, 78)  # 이미 다른 프로젝트로 수주
        w = _estimate(s, "작성", no="202612090002")
        with pytest.raises(Conflict, match="확정된 견적만"):
            services.mark_estimate_ordered(s, w.estimate_seq, 1)  # 작성 상태는 못 넘긴다
        lost = _estimate(s, "실주", no="202612090003")
        with pytest.raises(Conflict):
            services.mark_estimate_ordered(s, lost.estimate_seq, 1)
        with pytest.raises(NotFound):
            services.mark_estimate_ordered(s, 99999, 1)


def test_in_use_checks(db):  # 견적·서비스가 쓰는 거래처·사원은 지울 수 없다
    with _ctx(), db() as s:
        c = s.scalars(select(DaCust).where(DaCust.cust_cd == "C00005")).one()
        assert in_use_reason(s, "da_cust", c.cust_seq) is None
        _estimate(s, "작성", cust_seq=c.cust_seq)
        assert "견적" in in_use_reason(s, "da_cust", c.cust_seq)
        c2 = s.scalars(select(DaCust).where(DaCust.cust_cd == "C00006")).one()
        s.add(SlService(service_no="202612090001", rcpt_date=date(2026, 12, 9), cust_seq=c2.cust_seq))
        s.flush()
        assert "서비스" in in_use_reason(s, "da_cust", c2.cust_seq)


def test_service_slip_origin_registered(db):  # 서비스매출 전표가 05 창에서 저장되면 접수에 전표번호가 남는다(4.4절 흐름)
    handlers = ac_services.SLIP_ORIGINS["SLSERVICE"]
    assert handlers.on_posted is not None and handlers.on_deleted is None  # 서비스매출은 전표에서 삭제불가
    with _ctx(), db() as s:
        v = SlService(service_no="202612090009", rcpt_date=date(2026, 12, 9))
        s.add(v)
        s.flush()
        handlers.on_posted(s, v.service_seq, 321, "20261209-0003")
        assert (v.slip_seq, v.slip_no) == (321, "20261209-0003")
        _ = SlServiceHist
