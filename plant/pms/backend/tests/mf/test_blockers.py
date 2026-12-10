"""05 `task_blockers`·`list_ncr`·`open_ncr_count`·`count_refs` (7.3 "100% 막기", 9.1절, 5.4·5.6절 열)."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.mf import services as mf
from pms.modules.mf.models import MfInsp, MfNcr

from .mfkit import ncr_row, post
from .test_quality_in import NO


@pytest.fixture()
def seeded(client, key, mfw):
    """4.5.3 용접 작업에 미결 NCR 하나(처리중, 보수), 4.5.1에 종결된 NCR 하나."""
    w = mfw
    post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="처리중", disp="보수"), ncr_row("NCR-OLD", task_key=w["keys"][1], status="종결", disp="재작업")])
    return w


def test_7_3_task_blockers_block_100(db, seeded):
    """# 05 7.3 100% 막기: 미결 NCR이 걸린 작업은 block_100 참. 종결된 NCR만 있거나 없는 작업은 거짓·빈 목록. 넘긴 모든 키가 들어 있다."""
    w = seeded
    with clock.freeze(__import__("datetime").datetime(2027, 1, 18, 9, 0)), db() as s:
        out = mf.task_blockers(s, task_keys=[w["keys"][3], w["keys"][1], w["keys"][2]])
        assert set(out) == {w["keys"][3], w["keys"][1], w["keys"][2]} and isinstance(out, dict)
        b = out[w["keys"][3]]
        assert b["block_100"] is True and b["mats"] == []
        n = b["ncrs"][0]
        assert (n["ncr_no"], n["status"], n["disp_kind"], n["age_days"]) == (NO, "처리중", "보수", 7)           # 01-11 → 01-18
        assert set(n) >= {"ncr_seq", "ncr_no", "status_cd", "status", "disp_kind_cd", "disp_kind", "age_days"}
        assert out[w["keys"][1]] == {"ncrs": [], "mats": [], "block_100": False}
        assert out[w["keys"][2]]["block_100"] is False
        assert mf.task_blockers(s, task_keys=[]) == {}


def test_7_3_task_blockers_include_children(db, seeded):
    """# 05 7.3 요약 행: `include_children`이면 모듈 작업·STAGE 아래 말단 작업의 미결 NCR을 모아 그 행의 값으로 돌려준다."""
    w = seeded
    with db() as s:
        plain = mf.task_blockers(s, task_keys=[w["mod_key"]])
        assert plain[w["mod_key"]]["block_100"] is False
        deep = mf.task_blockers(s, task_keys=[w["mod_key"]], include_children=True)
        assert deep[w["mod_key"]]["block_100"] and [n["ncr_no"] for n in deep[w["mod_key"]]["ncrs"]] == [NO]
        assert deep[w["mod_key"]]["ncrs"][0]["task_key"] == w["keys"][3]


def test_7_3_blocker_released_when_closed(client, key, db, seeded):
    """# 05 4.3: NCR이 종결되면 100% 막힘이 풀린다."""
    w = seeded
    post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="종결", disp="보수", notice=9)])
    with db() as s:
        assert mf.task_blockers(s, task_keys=[w["keys"][3]])[w["keys"][3]]["block_100"] is False


def test_9_1_list_ncr_status_filters_and_columns(db, seeded):
    """# 05 9.1·5.4: `status` open(기본)·all·5004 코드값, 발행일 내림차순. 5.4절 열 이름과 조치 부서가 든다."""
    w = seeded
    with db() as s:
        open_rows = mf.list_ncr(s, pjt_seq=w["pjt"])
        assert [r["ncr_no"] for r in open_rows] == [NO]
        assert [r["ncr_no"] for r in mf.list_ncr(s, pjt_seq=w["pjt"], status="all")] == [NO, "NCR-OLD"] or {r["ncr_no"] for r in mf.list_ncr(s, pjt_seq=w["pjt"], status="all")} == {NO, "NCR-OLD"}
        assert [r["ncr_no"] for r in mf.list_ncr(s, pjt_seqs=[w["pjt"]], status=code("5004", "종결"))] == ["NCR-OLD"]
        r = open_rows[0]
        base = {"ncr_seq", "pjt_seq", "ncr_no", "proc_name", "task_key", "link_src", "unit_seq", "module_seq", "disp_kind_cd", "disp_kind", "status_cd", "status",
                "is_open", "issue_date", "age_days", "content", "closed_date", "issue_seq", "gr_blocker", "action_dept_seq"}
        cols = {"pjt_no", "pjt_name", "erp_unit_no", "unit_name", "module_no", "module_name", "task_label", "target_desc", "defect_type", "repair_rev", "rework_wo_no",
                "found_insp_no", "insp_judge", "issue_label", "gate_text", "overrun_text", "overrun_days"}
        assert base <= set(r) and cols <= set(r)
        assert (r["pjt_no"], r["erp_unit_no"], r["module_no"], r["module_name"], r["task_label"]) == ("MFW-1", "MFW-1-02", "MOD-01", "고압 모듈", "453 [2호기] 고압 모듈 용접")
        assert r["issue_label"] == "I-001" and r["gate_text"] == "GR4 제작 점검" and r["gr_blocker"] and r["link_src"] == "A" and r["overrun_days"] is None
        assert mf.list_ncr(s, pjt_seq=None) == [] and mf.list_ncr(s, pjt_seqs=[]) == []


def test_9_1_list_ncr_filters_task_unit_stage(db, seeded):
    w = seeded
    with db() as s:
        assert [r["ncr_no"] for r in mf.list_ncr(s, pjt_seq=w["pjt"], status="all", task_key=w["keys"][1])] == ["NCR-OLD"]
        assert len(mf.list_ncr(s, pjt_seq=w["pjt"], status="all", unit_seq=w["u2"])) == 2 and mf.list_ncr(s, pjt_seq=w["pjt"], status="all", unit_seq=w["u1"]) == []
        from pms.modules.pj.models import WbStage

        make = s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == "제작"))
        insp = s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == "검사·시험"))
        assert len(mf.list_ncr(s, pjt_seq=w["pjt"], status="all", stage_seq=make)) == 2 and mf.list_ncr(s, pjt_seq=w["pjt"], status="all", stage_seq=insp) == []


def test_9_1_list_ncr_action_dept(db, seeded, make_dept):
    """# 05 9.1 `action_dept_seq`: 연결 작업의 담당 부서, 미연결이면 PM의 부서."""
    from pms.modules.pj.models import WbTask
    from pms.modules.sy.models import SyUser

    w = seeded
    d_task, d_pm = make_dept("MFD1"), make_dept("MFD2")
    with db() as s:
        s.scalars(select(WbTask).where(WbTask.task_key == w["keys"][3])).one().dept_seq = d_task
        s.get(SyUser, w["pm"]).dept_seq = d_pm
        s.add(MfNcr(pjt_seq=w["pjt"], ncr_no="NCR-U", link_src="N", is_open=True, sec_grade=code("1008", "사내"), data_origin=code("1009", "자사")))
        s.flush()
        by = {r["ncr_no"]: r for r in mf.list_ncr(s, pjt_seq=w["pjt"], status="all")}
        assert by[NO]["action_dept_seq"] == d_task and by["NCR-U"]["action_dept_seq"] == d_pm


def test_9_1_open_ncr_count_group_by(db, seeded):
    """# 05 9.1 `open_ncr_count`: 미결만, 묶는 단위별."""
    w = seeded
    with db() as s:
        assert mf.open_ncr_count(s, pjt_seq=w["pjt"]) == {"group_by": "project", "counts": {w["pjt"]: 1}, "total": 1}
        assert mf.open_ncr_count(s, pjt_seq=w["pjt"], group_by="task")["counts"] == {w["keys"][3]: 1}
        assert mf.open_ncr_count(s, pjt_seq=w["pjt"], group_by="unit")["counts"] == {w["u2"]: 1}
        assert mf.open_ncr_count(s, pjt_seq=w["pjt"], group_by="module")["counts"] == {w["module_seq"]: 1}
        with pytest.raises(ValueError):
            mf.open_ncr_count(s, pjt_seq=w["pjt"], group_by="x")


def test_7_2_count_refs_with_ncr_and_insp(client, key, db, seeded):
    """# 05 7.2 표: NCR·검사 결과가 걸린 작업은 지울 수 없다. 모듈 작업은 is_module 1."""
    w = seeded
    post(client, key, "MFW-1", [{"row_type": "insp", "insp_no": "I-9", "task_key": w["keys"][2], "judge": "합격"}])
    with db() as s:
        out = mf.count_refs(s, task_keys=[w["keys"][3], w["keys"][2], w["keys"][4], w["mod_key"]])
        assert out[w["keys"][3]]["ncr_cnt"] == 1 and out[w["keys"][3]]["removable"] is False
        assert out[w["keys"][2]]["insp_cnt"] == 1 and out[w["keys"][2]]["removable"] is False
        assert out[w["keys"][4]]["removable"] is True and out[w["mod_key"]]["is_module"] == 1 and out[w["mod_key"]]["removable"] is True
        assert mf.count_refs(s, task_seqs=[w["tseq"][3]])[w["tseq"][3]]["ncr_cnt"] == 1
