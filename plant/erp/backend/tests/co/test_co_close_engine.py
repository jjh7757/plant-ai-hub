"""결산 실행 틀 (ERP 06 4.3절, 5.10절 규칙 실행·재처리·기록·취소·마감, 6.10·6.11절, 7.11절).

단계 처리 본문은 가짜로 바꿔(monkeypatch) 틀의 규칙만 본다. 실제 처리는 단계별 테스트 파일이 본다.
"""

import pytest
from sqlalchemy import func, select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict

from erp.modules.co import close_engine as ce
from erp.modules.co.models import CoCcCost, CoClose, CoCloseRun, CoCloseStep

from tests.co.costkit import acc, system_ctx

YM = "202612"


@pytest.fixture()
def fake(monkeypatch):
    """처리 등록을 비운 틀. `reg(code, fn, cancel)`로 가짜 처리를 건다(시험이 끝나면 원래 등록으로 돌아간다)."""
    handlers: dict = {}
    probes: dict = {}
    monkeypatch.setattr(ce, "HANDLERS", handlers)
    monkeypatch.setattr(ce, "SLIP_PROBES", probes)
    monkeypatch.setattr(ce, "HANDLER_MODULES", [])
    calls: list = []

    def ok(name):
        def fn(ctx):
            calls.append(("run", name))
            return ce.StepResult()
        return fn

    def cancel(name):
        def fn(ctx):
            calls.append(("cancel", name))
        return fn

    def upto(last: str, skip: set = frozenset()):
        for d in ce.RUN_STEPS[:ce.step_index(last) + 1]:
            ce.register_step(d.code, (lambda c: (lambda ctx: ce.StepResult(skipped=True, message="")))(d.code) if d.code in skip else ok(d.code),
                             cancel(d.code))

    return {"handlers": handlers, "probes": probes, "calls": calls, "upto": upto}


def _codes(last: str) -> list[str]:
    return [d.code for d in ce.RUN_STEPS[:ce.step_index(last) + 1]]


def _steps(s, a) -> dict:
    run = ce.get_run(s, a, YM)
    return {r.step_code: r for r in s.scalars(select(CoCloseStep).where(CoCloseStep.run_seq == run.run_seq))}


def test_fixed_step_list():  # 6.11 단계 목록은 코드에 고정, 5.10 두 탭의 행
    codes = [d.code for d in ce.STEPS]
    assert len(codes) == len(set(codes)) and all(len(c) <= 20 for c in codes)
    assert "T1_1_1_PRECHECK" in codes and "T2_2_3_UNIT_ALLOC" in codes  # 6.11의 예
    assert [d.name for d in ce.STEPS if d.header and d.tab == 1] == ["1. 원가계산 전 체크", "2. 단가계산(자재/상품 재고평가)", "3. 원가계산전 전표처리",
                                                                    "4. 원가계산 전 집계 처리"]
    assert [d.name for d in ce.RUN_STEPS if d.tab == 2][:5] == ["1) 코스트센터별 비용집계처리", "2) 배부기준집계처리", "1) 코스트센터 배부처리",
                                                               "2) 프로젝트 원가계산", "3) 장비호기별원가배부"]
    assert ce.STEP_BY_CODE["T1_2_2_PRICE_MAT"].proc_program == "FrmWCOPjtMatPrice"
    assert ce.STEP_BY_CODE["T2_2_3_UNIT_ALLOC"].proc_program == "FrmWCOUnitAlloc"
    sorts = [d.sort for d in ce.STEPS]
    assert sorts == sorted(sorts)


def test_run_in_order_and_record(db, fake):  # 5.10 실행: 위에서 아래로, 기록(시작·종료·처리결과·작업자)
    fake["upto"]("T1_1_4_SUM_MAT", skip={"T1_1_2_LEDGER_GDS"})
    with system_ctx(), db() as s:
        a = acc(s)
        picked = list(reversed(_codes("T1_1_4_SUM_MAT")))  # 고른 순서와 상관없이 위에서 아래로
        r = ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=picked, user_seq=1)
        assert r["error"] is None and r["done"] == _codes("T1_1_4_SUM_MAT")
        st = _steps(s, a)
        assert st["T1_1_1_PRECHECK"].is_done and st["T1_1_1_PRECHECK"].result_msg == ce.MSG_DONE
        assert st["T1_1_1_PRECHECK"].start_time and st["T1_1_1_PRECHECK"].end_time and st["T1_1_1_PRECHECK"].worker_seq == 1
        g = st["T1_1_2_LEDGER_GDS"]  # 건너뜀은 완료로, 처리결과는 4.3절 문구
        assert g.is_done and g.is_skipped and g.result_msg == ce.MSG_SKIP
        assert not st["T1_2_2_PRICE_MAT"].is_done
        run = ce.get_run(s, a, YM)
        assert code_name(run.status) == "미실행"  # 진행중은 원가계산시작처리의 몫(가짜 처리는 바꾸지 않는다)
    assert [c for k, c in fake["calls"]] == [c for c in _codes("T1_1_4_SUM_MAT") if c != "T1_1_2_LEDGER_GDS"]


def test_previous_step_not_done_stops(db, fake):  # 5.10 앞 단계 미완료면 돌지 않음
    fake["upto"]("T1_1_4_SUM_MAT")
    with system_ctx(), db() as s:
        a = acc(s)
        r = ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=["T1_1_1_PRECHECK", "T1_1_3_START"], user_seq=1)
        assert r["done"] == ["T1_1_1_PRECHECK"] and r["stopped"] == "T1_1_3_START"
        assert "수불마감 처리 (1) 자재" in r["message"]
        assert not _steps(s, a)["T1_1_3_START"].is_done and not _steps(s, a)["T1_1_3_START"].is_error


def test_error_rolls_back_step_and_blocks_rest(db, fake):  # 한 단계 = 한 트랜잭션 경계, 오류 기록은 남음
    fake["upto"]("T1_1_2_LEDGER_GDS")

    def bad(ctx):
        ctx.s.add(CoCcCost(run_seq=ctx.run.run_seq, cc_seq=1, cost_acct_seq=1, amt_kind=code("8006", "자체발생", session=ctx.s), amt=5))
        ctx.s.flush()
        raise ce.StepError("환경설정이 비었습니다.")

    ce.register_step("T1_1_3_START", bad)
    with system_ctx(), db() as s:
        a = acc(s)
        r = ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=_codes("T1_1_4_SUM_MAT"), user_seq=1)
        assert r["error"]["step_code"] == "T1_1_3_START" and "T1_1_4_SUM_MAT" not in r["done"]
        st = _steps(s, a)
        assert st["T1_1_3_START"].is_error and not st["T1_1_3_START"].is_done
        assert st["T1_1_3_START"].result_msg == "환경설정이 비었습니다."
        assert s.scalar(select(func.count()).select_from(CoCcCost)) == 0  # 그 단계가 쓴 것은 되돌림
    with db() as s:  # 오류 기록은 커밋되어 남는다
        assert _steps(s, acc(s))["T1_1_3_START"].is_error


def test_no_handler_is_error(db, fake):  # 처리가 없는 단계는 오류로 뒤를 막는다(조용히 완료로 두지 않는다)
    fake["upto"]("T2_2_3_UNIT_ALLOC")
    with system_ctx(), db() as s:
        a = acc(s)
        r = ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=[d.code for d in ce.RUN_STEPS], user_seq=1)
        assert r["error"] == {"step_code": "T2_3_1_SLIP_MAT", "message": ce.MSG_NO_HANDLER}
        assert _steps(s, a)["T2_2_3_UNIT_ALLOC"].is_done and not _steps(s, a)["T2_4_1_POSTCHECK"].is_done


def test_rerun_clears_later_done(db, fake):  # 5.10 재처리: 다시 돈 단계 뒤는 완료 해제
    fake["upto"]("T1_4_3_BASIS_SUM")
    with system_ctx(), db() as s:
        a = acc(s)
        ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=_codes("T1_4_3_BASIS_SUM"), user_seq=1)
        r = ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=["T1_2_2_PRICE_MAT"], user_seq=2)
        assert r["done"] == ["T1_2_2_PRICE_MAT"]
        st = _steps(s, a)
        assert st["T1_2_2_PRICE_MAT"].is_done and st["T1_2_2_PRICE_MAT"].worker_seq == 2
        assert st["T1_1_4_SUM_MAT"].is_done  # 앞은 그대로
        assert not st["T1_4_1_ACCT_SUM"].is_done and not st["T1_4_3_BASIS_SUM"].is_done


def test_cancel_from_step(db, fake):  # 5.10 취소: 고른 단계부터 끝까지, 뒤에서부터. 시작처리 이전이면 미실행
    fake["upto"]("T1_4_3_BASIS_SUM")
    with system_ctx(), db() as s:
        a = acc(s)
        ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=_codes("T1_4_3_BASIS_SUM"), user_seq=1)
        run = ce.get_run(s, a, YM)
        run.status = ce.status_code(s, "진행중")
        fake["calls"].clear()
        r = ce.cancel(s, acc_unit_seq=a, yyyymm=YM, from_code="T1_4_1_ACCT_SUM", user_seq=1)
        assert r["error"] is None and r["cleared"] == len(ce.RUN_STEPS) - ce.step_index("T1_4_1_ACCT_SUM")
        assert [c for k, c in fake["calls"]] == ["T1_4_3_BASIS_SUM", "T1_4_2_PJT_SUM", "T1_4_1_ACCT_SUM"]
        st = _steps(s, a)
        assert not st["T1_4_1_ACCT_SUM"].is_done and st["T1_3_2_ETC_GDS"].is_done
        assert code_name(run.status) == "진행중"
        ce.cancel(s, acc_unit_seq=a, yyyymm=YM, from_code="T1_1_3_START", user_seq=1)
        assert code_name(run.status) == "미실행"  # 4.3 시작처리부터 지우면 미실행


def test_closed_month_blocks_run_and_cancel(db, fake):  # 5.10 마감된 달의 결산처리·취소 막기
    fake["upto"]("T1_1_1_PRECHECK")
    with system_ctx(), db() as s:
        a = acc(s)
        s.add(CoClose(acc_unit_seq=a, yyyymm=YM, close_kind=code("8004", "PJT", session=s), is_closed=True))
        s.flush()
        with pytest.raises(Conflict):
            ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=["T1_1_1_PRECHECK"], user_seq=1)
        with pytest.raises(Conflict):
            ce.cancel(s, acc_unit_seq=a, yyyymm=YM, from_code="T1_1_1_PRECHECK", user_seq=1)
        assert s.scalar(select(func.count()).select_from(CoCloseRun).where(CoCloseRun.yyyymm == YM)) == 0


def test_slip_probe_blocks_earlier_rerun(db, fake):  # 7.11 결산 전표가 있으면 앞 단계를 다시 돌리지 못함
    fake["upto"]("T1_4_1_ACCT_SUM")
    with system_ctx(), db() as s:
        a = acc(s)
        ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=_codes("T1_4_1_ACCT_SUM"), user_seq=1)
        ce.register_slip_probe("T1_3_1_ETC_MAT", lambda s_, run: ["20261231-0001"])
        r = ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=["T1_3_1_ETC_MAT"], user_seq=1)  # 그 단계 자신은 다시 돌 수 있다
        assert r["error"] is None
        r = ce.execute(s, acc_unit_seq=a, yyyymm=YM, codes=["T1_2_2_PRICE_MAT"], user_seq=1)
        assert r["error"]["step_code"] == "T1_2_2_PRICE_MAT" and "20261231-0001" in r["error"]["message"]
