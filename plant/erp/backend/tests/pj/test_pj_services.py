"""프로젝트가 다른 모듈에 주는 처리 (ERP 02 9절): 재료자원 진행수량 갱신, 출고 단가 되쓰기, 실행예산 확정 금액 조회,
프로젝트·호기 유효성 검사. 등록형 확장점(프로젝트번호·이니셜·사용 중 검사)."""

import inspect
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.web.principal import Principal

from erp.modules.da import services as da_services
from erp.modules.da.models import DaCust, DaUnit
from erp.modules.pj import services
from erp.modules.pj.codehelps import links
from erp.modules.pj.models import (
    PjAuth, PjBom, PjBudget, PjBudgetAcct, PjBudgetRow, PjClose, PjContractItem, PjMatOut, PjMatOutRow, PjProject, PjSuperAuth,
    PjType, PjUnit,
)
from erp.modules.sy import config_services


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def _type(s, name="시험유형"):
    t = PjType(type_name=name)
    s.add(t)
    s.flush()
    return t


def _project(s, status="확정", *, no="T-001", biz_unit_seq=None, rev="00", pjt_seq=None, cust_seq=None):
    t = _type(s, f"유형{no}")
    seq = pjt_seq or services.new_pjt_seq(s)
    p = PjProject(pjt_seq=seq, rev=rev, is_current=True, pjt_no=no, pjt_name=f"프로젝트{no}", type_seq=t.type_seq,
                  status_cd=code("7003", status), is_confirmed=status != "작성", biz_unit_seq=biz_unit_seq, cust_seq=cust_seq)
    s.add(p)
    s.flush()
    return p


# ---------------------------------------------------------------- 계약 목록

def test_pending_list_matches_stubs():  # 다음 단계가 끝나면 PENDING이 비어야 한다. 지금은 모두 구현됐다
    stubs = [n for n, f in inspect.getmembers(services, inspect.isfunction)
             if f.__module__ == services.__name__ and "NotImplementedError" in inspect.getsource(f)]
    assert sorted(stubs) == sorted(services.PENDING) == []


def test_contract_functions_exist():  # 9절 제공 = 02인 처리 전부
    for name in ("refresh_bom_progress", "write_back_out_price", "confirmed_budget_amounts", "validate_project_ref",
                 "has_project_access", "is_period_closed", "register_bom_progress_source"):
        assert callable(getattr(services, name))


def test_new_pjt_seq_increments(db):
    with _ctx(), db() as s:
        a = _project(s, no="K-1")
        b = _project(s, no="K-2")
        assert b.pjt_seq == a.pjt_seq + 1 and services.new_pjt_seq(s) == b.pjt_seq + 1
        s.rollback()


# ---------------------------------------------------------------- 재료자원 진행수량 갱신 (9절, S33 규칙 5, 4.4절)

@pytest.fixture()
def sources():
    saved = list(services.BOM_PROGRESS_SOURCES)
    services.BOM_PROGRESS_SOURCES.clear()
    yield services.BOM_PROGRESS_SOURCES
    services.BOM_PROGRESS_SOURCES[:] = saved


def _bom(s, pjt_seq, total="10"):
    b = PjBom(pjt_seq=pjt_seq, serl=1, bom_level="1", total_qty=Decimal(total))
    s.add(b)
    s.flush()
    return b


def test_refresh_bom_progress_states(db, sources):  # 4.4: 0이면 미진행, 총소요량 미만이면 진행중, 이르면 완료
    sources.append(lambda s, pjt, serl: Decimal(state["q"]))
    state = {"q": "0"}
    with _ctx(), db() as s:
        p = _project(s)
        _bom(s, p.pjt_seq)
        for q, name in (("0", "미진행"), ("4", "진행중"), ("10", "완료"), ("12.5", "완료")):
            state["q"] = q
            row = services.refresh_bom_progress(s, p.pjt_seq, 1)
            assert row.progress_qty == Decimal(q) and row.progress_cd == code("1019", name)
        s.rollback()


def test_refresh_bom_progress_sums_sources_and_missing_row(db, sources):  # 03 구매·외주 + 04 생산의뢰의 합
    sources.extend([lambda s, pjt, serl: Decimal("3"), lambda s, pjt, serl: Decimal("2.5")])
    with _ctx(), db() as s:
        p = _project(s)
        _bom(s, p.pjt_seq)
        assert services.refresh_bom_progress(s, p.pjt_seq, 1).progress_qty == Decimal("5.5")
        with pytest.raises(NotFound):
            services.refresh_bom_progress(s, p.pjt_seq, 99)
        s.rollback()


def test_refresh_without_sources_is_zero(db, sources):
    with _ctx(), db() as s:
        p = _project(s)
        b = _bom(s, p.pjt_seq)
        b.progress_qty = Decimal("7")
        assert services.refresh_bom_progress(s, p.pjt_seq, 1).progress_cd == code("1019", "미진행")
        s.rollback()


# ---------------------------------------------------------------- 출고 단가 되쓰기 (9절, 6.9절)

def _out_row(s, valued):
    h = PjMatOut(out_no="OUT-T1")
    s.add(h)
    s.flush()
    r = PjMatOutRow(out_seq=h.out_seq, serl=1, is_valued=valued, qty=Decimal("2"))
    s.add(r)
    s.flush()
    return r


def test_write_back_out_price(db):  # 평가대상이면 그대로, 취소면 비운다, 한쪽만이면 거절
    with _ctx(), db() as s:
        r = _out_row(s, True)
        services.write_back_out_price(s, r.out_seq, 1, Decimal("1234.5678"), 2469)
        assert (r.out_price, r.out_amt) == (Decimal("1234.5678"), 2469)
        services.write_back_out_price(s, r.out_seq, 1, None, None)
        assert r.out_price is None and r.out_amt is None
        with pytest.raises(Invalid):
            services.write_back_out_price(s, r.out_seq, 1, Decimal("1"), None)
        with pytest.raises(NotFound):
            services.write_back_out_price(s, r.out_seq, 9, Decimal("1"), 1)
        s.rollback()


def test_write_back_out_price_not_valued_stays_zero(db):  # 7.10: 평가대상 0(사내제작품·호기 품목)은 금액 0
    with _ctx(), db() as s:
        r = _out_row(s, False)
        services.write_back_out_price(s, r.out_seq, 1, Decimal("999"), 1998)
        assert (r.out_price, r.out_amt) == (0, 0)
        services.write_back_out_price(s, r.out_seq, 1, None, None)
        assert (r.out_price, r.out_amt) == (0, 0)
        s.rollback()


# ---------------------------------------------------------------- 실행예산 확정 금액 조회 (9절, S27 규칙 5·6)

def _budget(s, pjt_seq, rev, confirmed, acct, amt, no):
    b = PjBudget(pjt_seq=pjt_seq, rev=rev, budget_no=no, is_confirmed=confirmed, total_amt=amt)
    s.add(b)
    s.flush()
    s.add(PjBudgetRow(budget_seq=b.budget_seq, serl=1, budget_acct_seq=acct, req_amt=amt))
    s.flush()
    return b


def test_confirmed_budget_amounts(db):
    with _ctx(), db() as s:
        p = _project(s)
        a = PjBudgetAcct(acct_name="시험과목", acct_level=2)
        s.add(a)
        s.flush()
        assert services.confirmed_budget_amounts(s, p.pjt_seq) is None  # 확정된 차수가 없다
        _budget(s, p.pjt_seq, 0, False, a.budget_acct_seq, 100, "BT-0")
        assert services.confirmed_budget_amounts(s, p.pjt_seq) is None
        b0 = s.scalars(select(PjBudget).where(PjBudget.budget_no == "BT-0")).one()
        b0.is_confirmed = True
        _budget(s, p.pjt_seq, 1, False, a.budget_acct_seq, 250, "BT-1")  # 새 차수는 확정 전까지 앞 확정 차수를 쓴다
        r = services.confirmed_budget_amounts(s, p.pjt_seq)
        assert (r["rev"], r["total_amt"], r["rows"]) == (0, 100, {a.budget_acct_seq: 100})
        s.scalars(select(PjBudget).where(PjBudget.budget_no == "BT-1")).one().is_confirmed = True
        r = services.confirmed_budget_amounts(s, p.pjt_seq)
        assert (r["rev"], r["budget_no"], r["rows"]) == (1, "BT-1", {a.budget_acct_seq: 250})
        s.rollback()


# ---------------------------------------------------------------- 프로젝트·호기 유효성 검사 (9절, 3.8·4.2·7.10·8.3절)

def test_validate_status(db):  # 4.2: 확정된 프로젝트만 새 문서에. 완료·중단은 진행 중 문서의 다음 단계만
    with _ctx(), db() as s:
        draft, ok, done, stopped = (_project(s, st, no=f"S-{i}") for i, st in enumerate(["작성", "확정", "완료", "중단"]))
        with pytest.raises(Conflict, match="확정되지 않은"):
            services.validate_project_ref(s, draft.pjt_seq)
        with pytest.raises(Conflict, match="확정되지 않은"):
            services.validate_project_ref(s, draft.pjt_seq, new_input=False)
        assert services.validate_project_ref(s, ok.pjt_seq).pjt_seq == ok.pjt_seq
        for p, name in ((done, "완료"), (stopped, "중단")):
            with pytest.raises(Conflict, match=name):
                services.validate_project_ref(s, p.pjt_seq)
            assert services.validate_project_ref(s, p.pjt_seq, new_input=False)  # 진행 중 문서의 다음 단계
            assert services.validate_project_ref(s, p.pjt_seq, allow_done=True)  # 05 서비스접수(A/S) 예외
        with pytest.raises(NotFound):
            services.validate_project_ref(s, 999999)
        s.rollback()


def test_validate_unit_belongs_to_project(db):  # 7.10: 행의 호기가 그 프로젝트의 호기인지
    with _ctx(), db() as s:
        a, b = _project(s, no="U-1"), _project(s, no="U-2")
        u = PjUnit(pjt_seq=a.pjt_seq, unit_order=1)
        s.add(u)
        s.flush()
        assert services.validate_project_ref(s, a.pjt_seq, unit_seq=u.unit_seq)
        with pytest.raises(Invalid, match="호기"):
            services.validate_project_ref(s, b.pjt_seq, unit_seq=u.unit_seq)
        with pytest.raises(Invalid):
            services.validate_project_ref(s, a.pjt_seq, unit_seq=424242)
        s.rollback()


def test_validate_project_data_auth(db):  # 8.3: 프로젝트권한 사원·슈퍼 권한자·Administrator만. 연동 계정(user=None)은 보지 않는다
    with _ctx(), db() as s:
        p, other = _project(s, no="A-1"), _project(s, no="A-2")
        s.add_all([PjAuth(pjt_seq=p.pjt_seq, emp_seq=501, grant_kind="수동"), PjSuperAuth(emp_seq=502)])
        s.flush()
        who = lambda emp, admin=False: Principal(user_seq=1, user_id="x", emp_seq=emp, is_admin=admin)  # noqa: E731
        assert services.validate_project_ref(s, p.pjt_seq, user=who(501))
        with pytest.raises(Forbidden):
            services.validate_project_ref(s, other.pjt_seq, user=who(501))
        assert services.validate_project_ref(s, other.pjt_seq, user=who(502))  # 슈퍼 권한
        assert services.validate_project_ref(s, other.pjt_seq, user=who(None, admin=True))
        with pytest.raises(Forbidden):
            services.validate_project_ref(s, p.pjt_seq, user=who(None))  # 사원이 없는 사용자
        assert services.validate_project_ref(s, other.pjt_seq, user=None)
        assert services.accessible_pjt_seqs(s, who(501)) == {p.pjt_seq} and services.accessible_pjt_seqs(s, who(502)) is None
        s.rollback()


def test_validate_project_close(db):  # 3.8·7.10: 마감한 달의 날짜로는 실적 문서를 저장할 수 없다. 공수마감은 따로
    with _ctx(), db() as s:
        p = _project(s, biz_unit_seq=7)
        s.add_all([PjClose(biz_unit_seq=7, close_ym="202611", is_closed=True), PjClose(biz_unit_seq=7, close_ym="202610", is_mh_closed=True)])
        s.flush()
        with pytest.raises(Conflict, match="2026-11"):
            services.validate_project_ref(s, p.pjt_seq, ref_date=date(2026, 11, 30), check_close=True)
        assert services.validate_project_ref(s, p.pjt_seq, ref_date=date(2026, 11, 30))  # 요청·품의·발주는 확인하지 않는다
        assert services.validate_project_ref(s, p.pjt_seq, ref_date=date(2026, 12, 1), check_close=True)
        assert services.validate_project_ref(s, p.pjt_seq, ref_date=date(2026, 10, 5), check_close=True)  # 공수마감만 켠 달
        assert services.is_period_closed(s, 7, date(2026, 10, 5), mh=True) and not services.is_period_closed(s, 7, "202610")
        assert services.is_period_closed(s, 7, "202611") and not services.is_period_closed(s, 8, "202611")
        s.rollback()


# ---------------------------------------------------------------- 등록형 확장점 (구현 안내 6절)

@pytest.fixture()
def registered():
    """다른 시험(01 품목조회)이 전역 등록 목록을 비우므로, 이 모듈의 등록을 다시 걸어 확인한다(두 번 걸어도 겹치지 않아야 한다)."""
    links.register_all()
    links.register_all()
    yield


def test_pjt_no_resolver_registered(db, registered):  # 02: 품목 화면·IF-MES-01에 프로젝트번호
    assert da_services.PJT_NO_RESOLVERS.count(services.pjt_no_of) == 1
    with _ctx(), db() as s:
        p = _project(s, no="R-9")
        assert services.pjt_no_of(s, p.pjt_seq) == "R-9" and services.pjt_no_of(s, 999999) is None
        s.rollback()


def test_initial_source_for_project_type(db, registered):  # 코드별이니셜등록에 프로젝트유형 값 목록
    assert "프로젝트유형" in config_services.INITIAL_SOURCES
    with _ctx(), db() as s:
        t = _type(s, "이니셜시험유형")
        refs = config_services.initial_refs(s, code("1016", "프로젝트유형"))
        assert (t.type_seq, None, "이니셜시험유형") in refs
        s.rollback()


def test_in_use_checks(db, registered):  # 프로젝트·출고·매출 문서가 쓴 거래처·창고·품목·단위는 01 화면에서 지우지 못한다
    with _ctx(), db() as s:
        cust = s.scalars(select(DaCust).order_by(DaCust.cust_seq)).first()
        unit = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "LOT")).one()  # EA는 품목생성기본값 견본이 쓴다
        assert links._cust_in_use(s, cust.cust_seq) is None and links._unit_in_use(s, unit.unit_seq) is None
        p = _project(s, cust_seq=cust.cust_seq)
        assert "프로젝트" in links._cust_in_use(s, cust.cust_seq)
        s.add(PjContractItem(pjt_seq=p.pjt_seq, rev="00", serl=1, item_seq=11, qty_unit_seq=unit.unit_seq))
        s.flush()
        assert links._unit_in_use(s, unit.unit_seq) and links._item_in_use(s, 11) and links._item_unit_in_use(s, 11, unit.unit_seq)
        assert links._item_unit_in_use(s, 11, unit.unit_seq + 1000) is None and links._item_in_use(s, 12) is None
        # 01 화면이 부르는 길로도 막힌다
        assert da_services.in_use_reason(s, "da_unit", unit.unit_seq) and da_services.item_unit_use_reason(s, 11, unit.unit_seq)
        assert links._item_unit_in_use in da_services.ITEM_UNIT_USE_CHECKS and da_services.IN_USE["da_wh"].count(links._wh_in_use) == 1
        s.rollback()


def test_env_choices_registered():  # 3.9: 환경설정 선택지
    assert config_services.ENV_CHOICES["PJ_CC_NAME_BASIS"] == ("프로젝트명", "프로젝트번호")
    assert "Man/Hour" in config_services.ENV_CHOICES["PJ_MH_BASE_UNIT"]
