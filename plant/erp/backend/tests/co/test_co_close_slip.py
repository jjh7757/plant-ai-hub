"""결산 전표 세 단계 (ERP 06 5.10절 탭 2의 3., 5.14절 ③, 6.18절; 05 7.2절 6·7·8번) — 7.7절 검증 예와 1원까지.

자료는 `test_co_close_calc.build`(설계서 7절의 2026년 12월: P1 납품기준 4호기, P2 매월·호기 없음)를 2-3)까지 계산한 것.
"""

from datetime import date

import pytest
from sqlalchemy import func, select

from plant_common.codes import code

from erp.modules.ac import services as ac
from erp.modules.ac.models import AcAccount, AcSlip, AcSlipRow
from erp.modules.co import close_engine as ce
from erp.modules.co import close_slip as cs
from erp.modules.co.models import CoCloseStep, CoCogsSlip, CoSlipAcct

from tests.co import closekit as ck
from tests.co.costkit import acc, system_ctx
from tests.co.test_co_close_calc import build, compute


def _run(fn, ctx):
    with ctx.s.begin_nested():
        return fn(ctx)


@pytest.fixture()
def case(db):
    with system_ctx(), db() as s:
        e = build(s)
        run = compute(s)
        s.commit()
        return {"run": run.run_seq, "p1": e["p1"].pjt_seq, "p2": e["p2"].pjt_seq, "u": [u.unit_seq for u in e["u"]]}


def _journal(s, slip_seq) -> list[tuple]:
    out = []
    for r in s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == slip_seq).order_by(AcSlipRow.serl)):
        out.append((s.get(AcAccount, r.acct_seq).acct_code, int(r.dr_amt or 0), int(r.cr_amt or 0), r.pjt_seq, r.unit_seq))
    return out


def _step(s, kind: cs.SlipKind):
    ctx = ck.step_ctx(s, kind.step)
    return ctx, _run(cs._step(kind), ctx)


def test_mat_slip_6(db, case):  # 05 7.2 #6 재료비대체: 원재료비 / 원재료, CC = 활동센터, 원가항목 = 출고 행의 호기
    with system_ctx(), db() as s:
        ctx, r = _step(s, cs.MAT)
        sl = cs.slip_of(s, ctx.run, cs.MAT)
        assert r.message == f"전표번호 : {sl.slip_no} (승인)" and sl.is_approved and sl.close_run_seq == case["run"]
        assert sl.origin_kind == "COCLOSE" and sl.origin_seq == case["run"] * 10 + 1 and sl.acct_date == date(2026, 12, 31)
        j = _journal(s, sl.slip_seq)
        dr = {(x[3], x[4]): x[1] for x in j if x[0] == "50100"}
        assert dr == {(case["p1"], case["u"][0]): 24502857, (case["p1"], case["u"][1]): 18377143, (case["p1"], None): 10000000}
        assert sum(x[2] for x in j if x[0] == "15300") == 52880000 and sum(x[1] for x in j) == sum(x[2] for x in j)
        rows = cs.saved_rows(s, ctx.run, cs.MAT)
        assert all(x.slip_seq == sl.slip_seq and x.slip_serl for x in rows) and {x.proc_desc for x in rows} == {"프로젝트출고"}


def test_pjt_slip_7_per_project_and_element(db, case):  # 05 7.2 #7 재공품 137,080,000 / 집합계정 3개(7.7절), 5.14 ③ 프로젝트 × 원가요소
    with system_ctx(), db() as s:
        ctx, r = _step(s, cs.PJT)
        sl = cs.slip_of(s, ctx.run, cs.PJT)
        j = _journal(s, sl.slip_seq)
        p1 = [x for x in j if x[3] == case["p1"]]
        assert sum(x[1] for x in p1 if x[0] == "16900") == 137080000
        assert {x[0]: x[2] for x in p1 if x[2]} == {"59100": 52880000, "59200": 26000000, "59300": 58200000}
        rows = cs.saved_rows(s, ctx.run, cs.PJT)
        assert [(x.pjt_seq, x.cost_elem) for x in rows if x.pjt_seq == case["p1"]] == [(case["p1"], code("8003", n, session=s)) for n in cs.ELEMS]
        assert sum(x[1] for x in j) == sum(x[2] for x in j)


def test_cogs_slip_8_per_unit(db, case):  # 05 7.2 #8 제품매출원가 361,762,857 / 재공품(7.7절), 호기마다 한 행
    with system_ctx(), db() as s:
        ctx, r = _step(s, cs.COGS)
        sl = cs.slip_of(s, ctx.run, cs.COGS)
        j = _journal(s, sl.slip_seq)
        assert [x for x in j if x[0] == "45500" and x[3] == case["p1"]] == [("45500", 361762857, 0, case["p1"], case["u"][0])]
        assert [x[1] for x in j if x[0] == "45500" and x[3] == case["p2"]] == [41000000]  # P2 매월, 호기 0 = 프로젝트
        rows = {(x.pjt_seq, x.unit_seq): int(x.dr_amt) for x in cs.saved_rows(s, ctx.run, cs.COGS)}
        assert rows == {(case["p1"], case["u"][0]): 361762857, (case["p2"], None): 41000000}


def test_rerun_and_cancel(db, case):  # 다시 돌려도 전표가 두 번 생기지 않는다. 취소하면 승인취소 → 삭제 → 내역 삭제
    with system_ctx(), db() as s:
        ctx, _ = _step(s, cs.COGS)
        first = cs.slip_of(s, ctx.run, cs.COGS).slip_no
        _step(s, cs.COGS)
        n = s.scalar(select(func.count()).select_from(AcSlip).where(AcSlip.origin_kind == "COCLOSE", AcSlip.close_run_seq == case["run"]))
        assert n == 1 and cs.slip_of(s, ctx.run, cs.COGS).slip_no != first
        assert ce.later_slips(s, ctx.run, "T2_2_3_UNIT_ALLOC") and ce.SLIP_PROBES["T2_3_3_SLIP_COGS"](s, ctx.run)  # 7.11 앞 단계를 막는 근거
        _run(cs._cancel(cs.COGS), ctx)
        assert cs.slip_of(s, ctx.run, cs.COGS) is None and not cs.saved_rows(s, ctx.run, cs.COGS)
        assert s.scalar(select(func.count()).select_from(AcSlip).where(AcSlip.origin_kind == "COCLOSE")) == 0


def test_cogs_skipped_without_cogs(db):  # 5.10 3-3)은 매출원가가 있을 때만
    with system_ctx(), db() as s:
        ck.restart_at(s)
        ctx, r = _step(s, cs.COGS)
        assert r.skipped and r.message == ce.MSG_SKIP and cs.slip_of(s, ctx.run, cs.COGS) is None


def test_missing_slip_acct_is_error(db, case):  # 확인할 수 없으면 통과로 두지 않는다: 원가전표대체계정 미등록
    with system_ctx(), db() as s:
        s.scalars(select(CoSlipAcct).where(CoSlipAcct.item_code == "프로젝트 매출원가계정")).one().use_yn = False
        with pytest.raises(ce.StepError) as e:
            _step(s, cs.COGS)
        assert "프로젝트 매출원가계정" in e.value.message


def test_ac_delete_notifies_and_clears(db, case):  # 05 전표 삭제 통지(on_deleted): 내역의 전표 키를 비우고 그 단계부터 완료를 끈다
    from erp.modules.ac import slip_services as ass

    with system_ctx(), db() as s:
        ctx, _ = _step(s, cs.MAT)
        ce.ensure_steps(s, ctx.run)
        st = s.get(CoCloseStep, (ctx.run.run_seq, "T2_3_1_SLIP_MAT"))
        st.is_done = True
        sl = cs.slip_of(s, ctx.run, cs.MAT)
        ac.cancel_slip_approval(s, sl.slip_seq, user_seq=1)
        # 결산 전표유형은 "전표에서 삭제불가"다(05 4.4절): 05 쪽에서 온 삭제(notify_origin=True)는 거절되고 아무것도 바뀌지 않는다
        res = ac.delete_auto_slip(s, sl.slip_seq, notify_origin=True, user_seq=1)
        assert not res.ok and "삭제불가" in res.reason and st.is_done and cs.slip_of(s, ctx.run, cs.MAT) is not None
        # 전표유형 설정에서 그 통제를 끈 회사라면 05에서 지울 수 있고, 그때는 통지가 결산 내역과 단계를 정리한다
        ass.slip_type_of(s, sl).ctl_no_delete = False
        s.flush()
        res = ac.delete_auto_slip(s, sl.slip_seq, notify_origin=True, user_seq=1)
        assert res.ok
        assert all(r.slip_seq is None and r.slip_serl is None for r in cs.saved_rows(s, ctx.run, cs.MAT))
        assert not st.is_done and "지워졌습니다" in st.result_msg
        assert ac.SLIP_ORIGINS["COCLOSE"].on_deleted is not None  # COCLOSE 등록은 close_slip 한 곳


def test_build_request_for_slip_window(db, case):  # 전표입력(자동전표) 창의 미리보기가 쓰는 요청
    with system_ctx(), db() as s:
        run = ce.get_run(s, acc(s), ck.YM)
        cs.rebuild_rows(s, run, cs.PJT)
        req = ac.SLIP_ORIGINS["COCLOSE"].build_request(s, run.run_seq * 10 + 2)
        assert req.slip_type == "프로젝트원가전표" and req.close_run_seq == run.run_seq and req.acct_date == date(2026, 12, 31)
        assert sum(x.amounts["COST"] for x in req.lines if x.pjt_seq == case["p1"]) == 137080000
        assert s.scalar(select(func.count()).select_from(CoCogsSlip).where(CoCogsSlip.run_seq == run.run_seq)) == len(req.lines)
