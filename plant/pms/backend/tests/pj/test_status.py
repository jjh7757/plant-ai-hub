"""02 7.10 프로젝트 상태 판정, 7.11 현재 STAGE, 9.2 `update_task_actual`·`apply_task_states`."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid, NotFound

from pms.modules.pj import services as pj
from pms.modules.pj.models import PjHistory, PjStatusHist

from .pjkit import mk, patch, project, root

D = date


def _delay(judge="정상", gap=None):
    return lambda s, pjt_seq, base_date=None: {"found": True, "judge": judge, "gap": gap, "baseline_no": "BL00"}


def _p(s, no):
    p = project(s, no)
    r = root(s, p.pjt_seq)
    st = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="착수")
    return p, r, st


def _name(s, cd_):
    from plant_common.codes import code_name

    return code_name(cd_, session=s)


def test_judge_order_and_history_only_on_change(db, monkeypatch):
    """# 02 7.10 종료 → 홀드 → 지연(03) → 진행중(승인된 실적시작 ≥ 1) → 시작전. 값이 바뀔 때만 이력 한 줄, 앞 줄 ended_at을 채운다."""
    with db() as s:
        p, r, st = _p(s, "TST-ST1")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 1, 1), to=D(2027, 1, 10))
        patch(monkeypatch, "wk", wk_project_delay_get=_delay("정상"))
        with clock.freeze(datetime(2027, 1, 18, 6, 20)):
            out = pj.judge_project_status(s, pjt_seq=p.pjt_seq)
        res = out["results"][0]
        assert (res["from_status"], res["to_status"], res["changed"], out["changed_count"]) == ("시작전", "시작전", False, 0)
        hist = s.scalars(select(PjStatusHist).where(PjStatusHist.pjt_seq == p.pjt_seq)).all()
        assert len(hist) == 1 and hist[0].from_status_cd is None  # 처음 판정은 기준 줄 하나

        a.act_from = D(2027, 1, 3)  # 승인된 실적시작
        with clock.freeze(datetime(2027, 1, 19, 6, 20)):
            r1 = pj.judge_project_status(s, pjt_seq=p.pjt_seq)["results"][0]
            assert (r1["to_status"], r1["changed"]) == ("진행중", True)
            pj.judge_project_status(s, pjt_seq=p.pjt_seq)  # 같은 값이면 줄이 늘지 않는다
        patch(monkeypatch, "wk", wk_project_delay_get=_delay("지연", gap=10.5))
        with clock.freeze(datetime(2027, 1, 20, 6, 20)):
            r2 = pj.judge_project_status(s, pjt_seq=p.pjt_seq)["results"][0]
        assert (r2["from_status"], r2["to_status"]) == ("진행중", "지연") and p.status_cd == code("2001", "지연", session=s)
        rows = s.scalars(select(PjStatusHist).where(PjStatusHist.pjt_seq == p.pjt_seq).order_by(PjStatusHist.hist_seq)).all()
        assert [(_name(s, h.to_status_cd), h.ended_at) for h in rows] == [
            ("시작전", datetime(2027, 1, 19, 6, 20)), ("진행중", datetime(2027, 1, 20, 6, 20)), ("지연", None)]
        assert rows[2].detail == "03 판정: BL00 대비 10.5%p 뒤짐" and rows[2].reason_cd == code("2013", "판정 배치", session=s)
        assert rows[1].from_status_cd == code("2001", "시작전", session=s)
        # 진척이 100%여도 관리 상태가 종료가 아니면 종료가 아니다(지연이 풀리면 진행중)
        a.done_rate, a.act_to = Decimal(100), D(2027, 1, 9)
        r.done_rate = Decimal(100)
        patch(monkeypatch, "wk", wk_project_delay_get=_delay("정상"))
        assert pj.judge_project_status(s, pjt_seq=p.pjt_seq)["results"][0]["to_status"] == "진행중"
        # 상태 이력(히스토리 `상태`)도 남는다
        kinds = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq, PjHistory.item_name == "프로젝트 상태")).all()
        assert [(h.before_val, h.after_val) for h in kinds][:2] == [("시작전", "진행중"), ("진행중", "지연")]


def test_judge_hold_and_closed_override_and_all_projects(db, monkeypatch):
    """# 02 7.10 관리 상태가 종료·홀드면 그대로 종료·홀드. `pjt_seq`를 안 주면 종료가 아닌 모든 프로젝트."""
    with db() as s:
        h, _, _ = _p(s, "TST-ST2")
        c, _, _ = _p(s, "TST-ST3")
        n, _, _ = _p(s, "TST-ST4")
        h.mgmt_status_cd = code("2002", "홀드", session=s)
        c.mgmt_status_cd = code("2002", "종료", session=s)
        c.closed_at = datetime(2027, 1, 10, 12, 0)
        patch(monkeypatch, "wk", wk_project_delay_get=_delay("지연", gap=20))
        out = pj.judge_project_status(s)
        seqs = {r["pjt_seq"]: r["to_status"] for r in out["results"]}
        assert seqs[h.pjt_seq] == "홀드" and seqs[n.pjt_seq] == "지연" and c.pjt_seq not in seqs  # 종료 프로젝트는 전체 판정에서 뺀다
        assert pj.judge_project_status(s, pjt_seq=c.pjt_seq, reason="ERP 완료")["results"][0]["to_status"] == "종료"
        last = s.scalars(select(PjStatusHist).where(PjStatusHist.pjt_seq == c.pjt_seq)).one()
        assert last.changed_at == datetime(2027, 1, 10, 12, 0)  # 종료 줄의 changed_at = 종료 시각(6.2절)


def test_current_stage_by_gates_then_done_rate(db, monkeypatch):
    """# 02 7.11 현재 STAGE = 게이트 상태가 통과·조건부통과·스킵이 아닌 첫 STAGE. 견본: GR1 통과, GR2 조건부통과, GR3 진행 → 3 조달.
    04에 게이트가 없으면 STAGE 행 완료율이 100이 아닌 첫 STAGE. 모두 닫혔으면 마지막 STAGE."""
    with db() as s:
        p = project(s, "TST-ST5")
        r = root(s, p.pjt_seq)
        s1 = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="착수")
        s2 = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="설계")
        s3 = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="조달")
        s1.done_rate, s2.done_rate = Decimal(100), Decimal(100)
        # 04가 없는 것과 같은 상태: 완료율로
        patch(monkeypatch, "gr", gate_of_task=lambda s, task_seq=None, pjt_seq=None: {"pjt_seq": pjt_seq, "gates": []})
        patch(monkeypatch, "wk", wk_project_delay_get=_delay())
        res = pj.judge_project_status(s, pjt_seq=p.pjt_seq)["results"][0]
        assert res["current_stage_task_seq"] == s3.task_seq and p.current_stage_task_seq == s3.task_seq
        # 게이트 상태로: STAGE 행 완료율은 100이어도 게이트가 `진행`이면 그 STAGE가 현재
        gates = [{"stage_task_seq": s1.task_seq, "status_name": "통과"}, {"stage_task_seq": s2.task_seq, "status_name": "조건부통과"},
                 {"stage_task_seq": s3.task_seq, "status_name": "진행"}]
        patch(monkeypatch, "gr", gate_of_task=lambda s, task_seq=None, pjt_seq=None: {"pjt_seq": pjt_seq, "gates": gates})
        assert pj.judge_project_status(s, pjt_seq=p.pjt_seq)["results"][0]["current_stage_task_seq"] == s3.task_seq
        gates[1]["status_name"] = "반려"
        assert pj.judge_project_status(s, pjt_seq=p.pjt_seq)["results"][0]["current_stage_task_seq"] == s2.task_seq
        gates[1]["status_name"] = "스킵"
        gates[2]["status_name"] = "통과"
        assert pj.judge_project_status(s, pjt_seq=p.pjt_seq)["results"][0]["current_stage_task_seq"] == s3.task_seq  # 모두 닫힘 → 마지막


def test_apply_task_states_writes_only_status_columns(db):
    """# 02 9.2 `apply_task_states`: 상태·작업상태 칸만 쓴다(실적·계획·예상·이력은 건드리지 않는다). 값이 바뀐 행 수를 돌려준다."""
    with db() as s:
        p, r, st = _p(s, "TST-ST6")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 1, 1), to=D(2027, 1, 10), rate=30)
        status, prog = code("3010", "지연", session=s), code("3020", "지연진행", session=s)
        n = pj.apply_task_states(s, pjt_seq=p.pjt_seq, states=[(a.task_key, status, prog), ("없는-키", status, prog)])
        assert n == 1 and a.status_cd == status and a.prog_status_cd == prog and a.done_rate == 30 and a.plan_from == D(2027, 1, 1)
        assert pj.apply_task_states(s, pjt_seq=p.pjt_seq, states=[(a.task_key, status, prog)]) == 0  # 같은 값이면 0
        assert s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq)).all() == []


def test_update_task_actual_flow(db, monkeypatch):
    """# 02 9.2 `update_task_actual`: 실적 칸을 쓰고 요약·예상·상태 판정·히스토리 `실적 반영`(원천 남김). 같은 원천 키면 무시. 작업시작이면 실적시작만."""
    with db() as s:
        p, r, st = _p(s, "TST-UA1")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 1, 1), to=D(2027, 1, 10))
        b = mk(s, p.pjt_seq, "B", st, frm=D(2027, 1, 11), to=D(2027, 1, 20))
        patch(monkeypatch, "wk", wk_project_delay_get=_delay("정상"))
        patch(monkeypatch, "gr", gate_of_task=lambda s, task_seq=None, pjt_seq=None: {"pjt_seq": pjt_seq, "gates": []})
        # 작업시작: 실적시작만
        out = pj.update_task_actual(s, task_key=a.task_key, act_from=D(2027, 1, 2), act_to=None, done_rate=None, status_cd=None,
                                    prog_status_cd=None, source="작업시작", src_key=11, by_user_seq=1)
        assert out["updated_rows"] == 1 and out["project_status"] == "진행중"
        assert a.act_from == D(2027, 1, 2) and a.act_to is None and a.done_rate == 0
        assert (st.act_from, r.act_from) == (D(2027, 1, 2), D(2027, 1, 2))
        # 승인: 완료율 50
        out = pj.update_task_actual(s, task_key=a.task_key, act_from=D(2027, 1, 2), act_to=None, done_rate=50, status_cd=None,
                                    prog_status_cd=None, source="승인", src_key=11, by_user_seq=1)  # 같은 번호지만 출처가 다르다 → 반영
        assert out["updated_rows"] == 1 and a.done_rate == 50
        assert out["project_done_rate"] == 25.0 and r.done_rate == Decimal("25.0")  # (50×10 + 0×10) / 20
        assert set(out) == {"updated_rows", "project_done_rate", "current_stage", "project_status_cd", "project_status"}
        assert out["current_stage"]["stage_name"] == "착수"
        # 같은 원천 키는 무시
        again = pj.update_task_actual(s, task_key=a.task_key, act_from=D(2027, 1, 2), act_to=D(2027, 1, 9), done_rate=100, status_cd=None,
                                      prog_status_cd=None, source="승인", src_key=11, by_user_seq=1)
        assert again["updated_rows"] == 0 and a.done_rate == 50 and again["project_done_rate"] == 25.0
        # 이력
        rows = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq, PjHistory.kind_cd == code("2010", "실적 반영", session=s))
                         .order_by(PjHistory.hist_seq)).all()
        assert [(h.item_name, h.src_kind, h.src_key, h.path_cd) for h in rows] == [
            ("실적시작", "작업시작", "11", "처리"), ("완료율", "승인", "11", "처리")]
        assert rows[1].before_val == "0" and rows[1].after_val == "50" and rows[1].task_label == f"{a.disp_id} A".strip()
        # 예상 일정도 다시 계산됐다(진행 중인 A)
        assert a.fc_from == D(2027, 1, 2) and a.fc_to is not None


def test_update_task_actual_rejects(db):
    """# 02 9.2 요약 행·없는 작업·종료된 프로젝트면 거부."""
    with db() as s:
        p, r, st = _p(s, "TST-UA2")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 1, 1), to=D(2027, 1, 10))
        args = dict(act_from=D(2027, 1, 2), act_to=None, done_rate=10, status_cd=None, prog_status_cd=None, source="승인", src_key=1, by_user_seq=1)
        with pytest.raises(NotFound):
            pj.update_task_actual(s, task_key="없는-키", **args)
        with pytest.raises(Invalid):
            pj.update_task_actual(s, task_key=st.task_key, **args)
        with pytest.raises(Invalid):
            pj.update_task_actual(s, task_key=a.task_key, **{**args, "done_rate": 101})
        p.mgmt_status_cd = code("2002", "종료", session=s)
        with pytest.raises(Conflict):
            pj.update_task_actual(s, task_key=a.task_key, **args)
        assert a.done_rate == 0
