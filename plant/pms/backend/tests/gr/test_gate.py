"""04 7.1 게이트 맞추기(`gate_sync`), 4.2 상태, 점검 항목 복사·작업 행 맞추기·제안값·영역 결과, 7.11 열린 게이트, 9.2 조회·집계."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from pms.modules.gr import gate as G
from pms.modules.gr import gate_check as C
from pms.modules.gr import services as gr
from pms.modules.gr.models import GrCheck, GrCheckTmpl, GrGate, GrGateHist
from pms.modules.pj.models import WbTask, WbTemplate

from ..pj.pjkit import patch, stage_seq_of
from .gkit import D, build, gates, synced

NOW = datetime(2027, 1, 18, 9, 0)


@pytest.fixture()
def world(db, make_user):
    u = dict(pm=make_user("gkpm", ["PM"]), pmo=make_user("gkpmo", ["PMO"]), dev=make_user("gkdev", ["GENERAL"]))
    with db() as s:
        p = build(s, pm=u["pm"], pmo=u["pmo"], members=(u["dev"],))
        u["pjt"] = p.pjt_seq
    return u


def names(s, g, review=0):
    return [c.item_name for c in s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == review).order_by(GrCheck.sort_no))]


def test_7_1_creates_gates_for_each_stage_with_status_and_checks(db, world):
    """# 04 7.1 1·2: STAGE마다 게이트(코드·이름·순서는 wb_stage 사본), 첫 게이트 진행·나머지 대기, 점검 기준을 차수 0으로 복사, 승인자·점검자는 비움."""
    with db() as s:
        out = gr.gate_sync(s, pjt_seq=world["pjt"])
        assert (out["created"], out["updated"], out["voided"], out["status_changed"], out["warnings"]) == (3, 0, 0, [], [])
        g = gates(s, type("P", (), {"pjt_seq": world["pjt"]}))
        assert list(g) == ["GR1", "GR2", "GR3"]
        assert [code_name(x.status_cd) for x in g.values()] == ["진행", "대기", "대기"]
        assert (g["GR2"].gate_name, g["GR2"].gate_no, g["GR1"].approver_user_seq, g["GR1"].checker_user_seq) == ("설계 검토", 2, None, None)
        gate_tasks = {x.task_name: x.task_seq for x in s.scalars(select(WbTask).where(WbTask.pjt_seq == world["pjt"]))}
        assert g["GR2"].gate_task_seq == gate_tasks["설계 검토(GR2)"]
        assert len(names(s, g["GR1"])) == 5 and len(names(s, g["GR2"])) == 6 and len(names(s, g["GR3"])) == 5
        hist = [h.action for h in s.scalars(select(GrGateHist).where(GrGateHist.gate_seq == g["GR1"].gate_seq))]
        assert hist == ["CREATE", "OPEN"]
        # 여러 번 불러도 같다
        again = gr.gate_sync(s, pjt_seq=world["pjt"])
        assert (again["created"], again["updated"], again["voided"], again["status_changed"]) == (0, 0, 0, [])


def test_7_1_gate_task_is_latest_key_and_changes(db, world):
    """# 04 7.1 2·3: 게이트 작업 = STAGE 아래 Key 중 계획완료일이 가장 늦은 것(같으면 작업순서가 뒤). 바뀌면 gate_task_seq를 고친다. Key가 없으면 경고."""
    from ..pj.pjkit import mk
    with db() as s:
        g = synced(s, type("P", (), {"pjt_seq": world["pjt"]}))
        stage = s.get(WbTask, g["GR1"].stage_task_seq)
        later = mk(s, world["pjt"], "착수 최종 점검", stage, frm=D(2027, 1, 30), to=D(2027, 1, 30), ms=True, flag="Key")
        later.disp_id = 150
        out = gr.gate_sync(s, pjt_seq=world["pjt"])
        assert out["updated"] == 1 and s.get(GrGate, g["GR1"].gate_seq).gate_task_seq == later.task_seq
        # 같은 날이면 작업순서(disp_id)가 뒤인 것
        tie = mk(s, world["pjt"], "동률", stage, frm=D(2027, 1, 30), to=D(2027, 1, 30), ms=True, flag="Key")
        tie.disp_id = 151
        gr.gate_sync(s, pjt_seq=world["pjt"])
        assert s.get(GrGate, g["GR1"].gate_seq).gate_task_seq == tie.task_seq
        # Key가 모두 없으면 경고(저장은 막지 않는다), 게이트는 그대로
        for t in s.scalars(select(WbTask).where(WbTask.stage_seq.is_(None), WbTask.parent_seq == stage.task_seq)):
            t.task_flag_cd = None
        out = gr.gate_sync(s, pjt_seq=world["pjt"])
        assert out["warnings"] == ["STAGE (착수)에 게이트 작업(Key)이 없습니다"] and s.get(GrGate, g["GR1"].gate_seq) is not None


def test_4_2_status_follows_previous_gates_and_void(db, world):
    """# 04 4.2·7.1 1·4: 끝나지 않은 게이트의 대기·진행을 앞 게이트 기준으로 다시 정한다. 반려·심사중은 그대로. STAGE가 빠지면 차수 0은 is_void."""
    with db() as s:
        g = synced(s, type("P", (), {"pjt_seq": world["pjt"]}))
        # GR1이 끝나면 GR2가 진행(맞추기만으로도 다시 정해진다)
        g["GR1"].status_cd = code("4001", "통과")
        out = gr.gate_sync(s, pjt_seq=world["pjt"])
        assert [(c["gate_code"], code_name(c["from_status_cd"]), code_name(c["to_status_cd"])) for c in out["status_changed"]] == [("GR2", "대기", "진행")]
        # 반려 게이트는 건드리지 않는다
        g["GR2"].status_cd = code("4001", "반려")
        assert gr.gate_sync(s, pjt_seq=world["pjt"])["status_changed"] == []
        # 설계 STAGE를 WBS에서 빼면: GR2는 차수 0이 아니므로(반려 전 심사 1차) 무효가 되지 않는다. 조달 STAGE는 차수 0이라 무효.
        g["GR2"].cur_review_no = 1
        for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == world["pjt"], WbTask.task_type_cd == code("2004", "STAGE"))):
            if t.stage_seq in (stage_seq_of(s, "조달"), stage_seq_of(s, "설계")):
                for k in s.scalars(select(WbTask).where(WbTask.parent_seq == t.task_seq)):
                    s.delete(k)
                s.flush()
                s.delete(t)
        s.flush()
        out = gr.gate_sync(s, pjt_seq=world["pjt"])
        assert out["voided"] == 1 and s.get(GrGate, g["GR3"].gate_seq).is_void and not s.get(GrGate, g["GR2"].gate_seq).is_void
        assert [x["gate_code"] for x in gr.gate_of_task(s, pjt_seq=world["pjt"])["gates"]] == ["GR1", "GR2"]
        assert "VOID" in [h.action for h in s.scalars(select(GrGateHist).where(GrGateHist.gate_seq == g["GR3"].gate_seq))]


def test_7_1_template_changes_do_not_touch_existing_gates(db, world):
    """# 04 3.3: 기준을 고쳐도 이미 만들어진 게이트의 항목은 바뀌지 않는다(새로 만들어지는 게이트부터)."""
    with db() as s:
        g = synced(s, type("P", (), {"pjt_seq": world["pjt"]}))
        before = names(s, g["GR1"])
        t = s.scalars(select(GrCheckTmpl).where(GrCheckTmpl.item_name == "착수 회의")).first()
        t.item_name, t.is_used = "바꾼 이름", False
        s.flush()
        gr.gate_sync(s, pjt_seq=world["pjt"])
        assert names(s, g["GR1"]) == before


# ---------------------------------------------------------------- 7.1 점검 결과

def test_7_1_task_rows_sync_suggest_and_area_result(db, world, monkeypatch):
    """# 04 3.4·7.1: 점검 대상 작업 = STAGE 아래 말단 주요·Key(게이트 작업 제외). 제안값 표, 미결 NCR은 Fail. 영역 결과는 가장 나쁜 값, 진행률은 소수 버림."""
    with db() as s:
        g = synced(s, type("P", (), {"pjt_seq": world["pjt"]}))["GR1"]
        patch_dc = {}
        from pms.modules.gr import gate_check
        monkeypatch.setattr(gate_check, "_deliv", lambda s_, ids: patch_dc)
        C.refresh(s, g, world["pm"])
        rows = list(s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == 0, GrCheck.kind_cd == code("4005", "점검 대상 작업"))))
        assert [r.item_name for r in rows] == ["착수 주요 작업"] and rows[0].is_required and code_name(rows[0].area_cd) == "산출물"
        t = s.get(WbTask, rows[0].task_seq)
        assert code_name(rows[0].suggest_cd) == "Fail"  # 시작전
        t.done_rate = 100  # 완료 + (필수 아님으로 읽힘) → Pass
        C.refresh(s, g, world["pm"])
        assert code_name(rows[0].suggest_cd) == "Pass"
        patch_dc[t.task_seq] = {"is_required": True, "registered": False}
        C.refresh(s, g, world["pm"])
        assert code_name(rows[0].suggest_cd) == "Fail"  # 완료인데 필수 산출물 미등록
        t.done_rate = 50
        patch_dc[t.task_seq] = {"is_required": True, "registered": True}
        C.refresh(s, g, world["pm"])
        assert code_name(rows[0].suggest_cd) == "Partial"
        assert C.suggest_for_task("완료", {"is_required": False}, True) == "Fail"  # 미결 NCR
        # 작업이 사라지면 행도 사라진다(결과·의견은 작업 키로 남는다)
        t.is_leaf = False
        C.refresh(s, g, world["pm"])
        assert not s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.task_seq == t.task_seq)).first()


def test_7_1_results_save_counts_area_and_rights(db, world):
    """# 04 5.2 규칙 1·3, 7.1: PM·점검자만(심사중은 승인자·점검자), 저장하면 건수·영역 결과·진행률을 다시 계산, 끝난 게이트는 고칠 수 없다."""
    with db() as s:
        g = synced(s, type("P", (), {"pjt_seq": world["pjt"]}))["GR1"]
        rows = list(s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == 0).order_by(GrCheck.sort_no)))
        assert (g.cnt_none, g.area_result) == (5, "NNNNN") and G.progress(g) == 0
        # 항목: 품질·일정·원가·이슈·리스크·산출물 순 견본이므로 영역으로 찾는다
        by_area = {code_name(r.area_cd): r for r in rows}
        n = C.save_results(s, gate_seq=g.gate_seq, user_seq=world["pm"], rows=[
            {"check_seq": by_area["품질"].check_seq, "result_cd": "Pass", "opinion": "검토함"},
            {"check_seq": by_area["일정"].check_seq, "result_cd": code("4003", "Partial")},
            {"check_seq": by_area["이슈·리스크"].check_seq, "result_cd": "Fail"}])
        assert n["saved"] == 3
        assert (g.cnt_pass, g.cnt_partial, g.cnt_fail, g.cnt_none) == (1, 1, 1, 2) and G.progress(g) == 60
        res = dict(zip(G.AREAS, g.area_result))
        assert res == {"일정": "A", "품질": "P", "원가": "N", "산출물": "N", "이슈·리스크": "F"}
        assert by_area["품질"].checked_by == world["pm"] and by_area["품질"].opinion == "검토함"
        with pytest.raises(Forbidden):
            C.save_results(s, gate_seq=g.gate_seq, user_seq=world["dev"], rows=[])
        # 점검자(승인자 기본값 = PMO)도 고칠 수 있고, 미점검으로 되돌리면 결과가 없다
        C.save_results(s, gate_seq=g.gate_seq, user_seq=world["pmo"], rows=[{"check_seq": by_area["일정"].check_seq, "result_cd": "미점검"}])
        assert by_area["일정"].result_cd is None and g.cnt_partial == 0
        g.status_cd = code("4001", "통과")
        with pytest.raises(Conflict):
            C.save_results(s, gate_seq=g.gate_seq, user_seq=world["pm"], rows=[])


def test_7_1_add_and_remove_items_pm_only(db, world):
    """# 04 5.2 `항목 추가`·`삭제`: 판정 전·심사중 아님일 때 PM만. 필수 항목·작업 행은 뺄 수 없다."""
    with db() as s:
        g = synced(s, type("P", (), {"pjt_seq": world["pjt"]}))["GR1"]
        C.save_results(s, gate_seq=g.gate_seq, user_seq=world["pm"], added=[{"area_cd": "품질", "item_name": "추가 점검", "criteria": "기준"}])
        mine = s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.is_user_added == True)).one()  # noqa: E712
        assert (mine.review_no, mine.is_required, g.cnt_none) == (0, False, 6)
        with pytest.raises(Forbidden):
            C.save_results(s, gate_seq=g.gate_seq, user_seq=world["pmo"], added=[{"area_cd": "품질", "item_name": "남의 항목"}])
        with pytest.raises(Invalid):
            C.save_results(s, gate_seq=g.gate_seq, user_seq=world["pm"], added=[{"area_cd": "품질", "item_name": " "}])
        req = s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.is_required == True)).first()  # noqa: E712
        with pytest.raises(Conflict):
            C.save_results(s, gate_seq=g.gate_seq, user_seq=world["pm"], removed=[req.check_seq])
        C.save_results(s, gate_seq=g.gate_seq, user_seq=world["pm"], removed=[mine.check_seq])
        assert g.cnt_none == 5


def test_7_1_reference_values(db, world, monkeypatch):
    """# 04 7.1·5.2: 참고값은 출처에서 읽는다. NCR 0건 Pass·1건 이상 Fail, 이슈 0건 Pass, 비용 forbidden이면 —, 05·06이 실패해도 열린다."""
    from pms.modules.mf import services as mf
    from pms.modules.rp import services as rp
    with db() as s:
        g = synced(s, type("P", (), {"pjt_seq": world["pjt"]}))["GR1"]
        monkeypatch.setattr(mf, "list_ncr", lambda s_, **kw: [])
        assert C.ref_value(s, g, "NCR", 1) == ("미결 0건", "Pass")
        monkeypatch.setattr(mf, "list_ncr", lambda s_, **kw: [{"ncr_no": "NCR-1"}, {"ncr_no": "NCR-2"}])
        assert C.ref_value(s, g, "NCR", 1) == ("미결 2건: NCR-1, NCR-2", "Fail")
        monkeypatch.setattr(mf, "mat_summary", lambda s_, **kw: {"linked_cnt": 4, "in_done_cnt": 3, "alert_cnt": 1, "max_impact_days": 18})
        assert C.ref_value(s, g, "PROC", 1)[0] == "연결 자재 4행 중 입고 3, 경고 1건(최대 제작 영향 18일)"
        monkeypatch.setattr(rp, "ct_pjt_summary", lambda s_, **kw: {"forbidden": True})
        assert C.ref_value(s, g, "COST", 1) == ("—", None)
        monkeypatch.setattr(rp, "ct_pjt_summary", lambda s_, **kw: {"forbidden": False, "appro_rate": 40, "cost_rate": 12})
        assert C.ref_value(s, g, "COST", 1)[0] == "품의 집행률 40%, 원가 집행률 12%"
        assert C.ref_value(s, g, "ISSUE", 1) == ("미결 0건", "Pass")
        assert C.ref_value(s, g, "NONE", 1) == (None, None)
        monkeypatch.setattr(mf, "mat_summary", lambda s_, **kw: 1 / 0)
        assert C.ref_value(s, g, "PROC", 1) == ("—", None)


# ---------------------------------------------------------------- 표준 템플릿 (02) — GR1~GR6이 seed 기준대로


def test_7_1_standard_template_creates_gr1_to_gr6_with_seed_criteria(db, make_user, monkeypatch):
    """# 04 7.1·3.3: 표준 템플릿으로 WBS를 만든 프로젝트(02가 `gate_sync`를 부른다)에 GR1~GR6이 seed의 점검 기준대로 만들어진다."""
    from pms.modules.pj.template import create_wbs_from_template

    from ..pj.pjkit import project, root, team
    pm = make_user("gkpm2", ["PM"])
    units = [{"unit_seq": 11 + i, "unit_order": i + 1, "due_date": D(2027, 6, 30)} for i in range(4)]
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq: list(units), register_module=lambda s, **kw: {"ok": True},
          release_module=lambda s, task_key: None, on_tasks_deleted=lambda s, task_keys: None,
          count_refs=lambda s, task_keys=None, task_seqs=None: {k: {"removable": True} for k in (task_keys or [])})
    with db() as s:
        p = project(s, "TST-GKT", pm_user_seq=pm)
        root(s, p.pjt_seq, "표준")
        team(s, p.pjt_seq, pm, "PM")
        tmpl = s.scalar(select(WbTemplate.tmpl_seq).where(WbTemplate.tmpl_name == "HRSG 제작(납품기준)", WbTemplate.ver == 1))
        create_wbs_from_template(s, pjt_seq=p.pjt_seq, tmpl_seq=tmpl, user_seq=pm, session_id="W", start_date=D(2026, 3, 2), unit_seqs=[11, 12, 13, 14],
                                 stage_seqs=[stage_seq_of(s, n) for n in ["착수", "설계", "조달", "제작", "검사·시험", "출하·납품"]])
        g = gates(s, p)
        assert list(g) == ["GR1", "GR2", "GR3", "GR4", "GR5", "GR6"]
        assert [code_name(x.status_cd) for x in g.values()] == ["진행"] + ["대기"] * 5
        assert [len(names(s, x)) for x in g.values()] == [5, 6, 5, 4, 4, 3]
        assert names(s, g["GR4"]) == ["모듈 제작 완료", "용접 기록", "비파괴검사 합격", "제작 미결 이슈"]
        keys = {x.task_name for x in s.scalars(select(WbTask).where(WbTask.task_seq.in_([x.gate_task_seq for x in g.values()])))}
        assert keys == {"착수 검토(GR1)", "설계 검토(GR2)", "조달 점검(GR3)", "제작 점검(GR4)", "출하 전 검사(GR5)", "납품 확인(GR6)"}
        # 02가 다시 불러도 같다
        assert gr.gate_sync(s, pjt_seq=p.pjt_seq)["created"] == 0


# ---------------------------------------------------------------- 7.11·9.2


def test_7_11_open_list_and_9_2_gate_of_task(db, world):
    """# 04 7.11·9.2: 열린 게이트 = 대기·진행·반려 + 확인 안 된 조건이 남은 조건부통과. 게이트 조회는 게이트 작업·STAGE 행 모두."""
    from pms.modules.gr.models import GrCondition
    with db() as s:
        g = synced(s, type("P", (), {"pjt_seq": world["pjt"]}))
        o = gr.gate_open_list(s, pjt_seq=world["pjt"])
        assert o["count"] == 3 and o["reason"] == "열린 게이트 3건: GR1 착수 검토(진행), GR2 설계 검토(대기), GR3 조달 점검(대기)"
        g["GR1"].status_cd = code("4001", "조건부통과")
        g["GR2"].status_cd = code("4001", "스킵")
        g["GR3"].status_cd = code("4001", "통과")
        c = GrCondition(gate_seq=g["GR1"].gate_seq, review_no=1, cond_text="보완", status_cd=code("4006", "이행보고"))
        s.add(c)
        s.flush()
        o = gr.gate_open_list(s, pjt_seq=world["pjt"])
        assert o["count"] == 1 and "GR1 착수 검토(조건부통과, 미확인 조건 1건)" in o["reason"]
        c.status_cd = code("4006", "확인")
        assert gr.gate_open_list(s, pjt_seq=world["pjt"])["count"] == 0
        r = gr.gate_of_task(s, task_seq=g["GR1"].gate_task_seq)
        assert r["is_gate_task"] and r["gate"]["gate_code"] == "GR1"
        st = gr.gate_of_task(s, task_seq=g["GR2"].stage_task_seq)
        assert not st["is_gate_task"] and st["gate"]["gate_code"] == "GR2"


def test_9_2_gate_summary(db, world):
    """# 04 9.2: 게이트 현황 집계 — 상태별 건수(심사중은 진행의 일부), 지연·임박 목록, 프로젝트별 현재 게이트, 점검 건수."""
    with clock.freeze(NOW), db() as s:
        g = synced(s, type("P", (), {"pjt_seq": world["pjt"]}))
        s.get(WbTask, g["GR1"].gate_task_seq).plan_to = D(2027, 1, 15)   # 지연 3일
        s.get(WbTask, g["GR2"].gate_task_seq).plan_to = D(2027, 1, 22)   # 임박(4일 남음)
        g["GR1"].in_review = True
        r = gr.gate_summary(s, pjt_seqs=[world["pjt"]])
        sc = {x["name"]: x["count"] for x in r["status_counts"]}
        assert sc == {"대기": 2, "진행": 1, "심사중": 1, "통과": 0, "조건부통과": 0, "반려": 0, "스킵": 0}
        assert r["delay_count"] == 1
        assert [(x["gate_label"], x["delay_days"], x["status_name"]) for x in r["due_soon_or_delayed"]] == [
            ("GR1 착수 검토", 3, "진행 · 심사중"), ("GR2 설계 검토", 0, "대기")]
        assert r["current_gates"] == [{"pjt_seq": world["pjt"], "gate_code": "GR1", "gate_name": "착수 검토", "status_cd": code("4001", "진행")}]
        assert r["check_counts"]["none"] == 16 and r["passed_count"] == 0
        assert gr.gate_summary(s, pjt_seqs=[]) ["delay_count"] == 0
    assert clock is not None and date is not None
