"""02 7.9 기준선 저장 점검, 4.4 기준선 번호, 02-09 저장 규칙, 7.14 스냅샷·변경비교, 7.18 Catch-Up 반영, 9.1 IF-PMS-04 WBS 내보내기."""

import json
from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid

from pms.modules.pj import baseline, edit, lock, snapshot
from pms.modules.pj import services as pj
from pms.modules.pj.models import PjHistory, PjProject, PjStatusHist, WbBaseline, WbBaselineTask, WbDep, WbSnapshot, WbTask
from pms.modules.sy.models import IfOutbox, NtItem, SyDept

from .pjkit import by_name, dep, edit_project, patch, srow, team, trow

D = date
UNIT = [{"unit_seq": 1, "unit_order": 1, "erp_unit_no": "U-01", "due_date": D(2027, 3, 31)}]


def _wbs(s, p, pm, units=True):
    rows = [srow(s, "제작"),
            trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 10), task_flag="주요", assignees=[{"user_seq": pm}]),
            trow("b", "나", "제작", D(2027, 1, 11), D(2027, 1, 15), assignees=[{"user_seq": pm}]),
            trow("g", "게이트", "제작", D(2027, 1, 16), D(2027, 1, 16), is_milestone=True, task_flag="Key"),
            trow("ship", "[1호기] 출하", "제작", D(2027, 1, 16), D(2027, 1, 16), is_milestone=True, proc="출하", unit_seq=1 if units else None)]
    deps = [{"pred": "a", "succ": "b"}, {"pred": "b", "succ": "g"}, {"pred": "b", "succ": "ship"}]
    edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=rows, deps=deps, user_seq=pm, session_id="W1")
    lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm)


def _setup(db, make_user, make_dept, no, monkeypatch, *, with_pmo=True, units=UNIT):
    dept = make_dept(f"TSTBL{no[-1]}", "사업관리본부 PM팀")
    pm = make_user(f"blpm{no[-1]}", dept_seq=dept, name="김도윤")
    pmo = make_user(f"blpmo{no[-1]}", name="정민아")
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq: list(units), register_module=lambda s, **kw: {"ok": True})
    return pm, pmo, dept


def _open(s, no, pm, pmo=None):
    p, r = edit_project(s, no, pm)
    if pmo:
        p.pmo_user_seq = pmo
        team(s, p.pjt_seq, pmo, "PMO")
    return p, r


def test_initial_baseline_save_rows_weights_outbox_snapshot_history(db, make_user, make_dept, monkeypatch):
    """# 02 4.4 BL00. # 02 02-09 저장하면 기준선(wb_baseline, wb_baseline_task), 스냅샷, 히스토리 `기준선`, IF-PMS-04 통지, 상태 판정. # 02 9.1 가중치.
    # 02 7.9 act_dept_seq는 저장한 사람의 그날 부서(개요 5.3절)."""
    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BL1", monkeypatch)
    with db() as s:
        p, r = _open(s, "TST-BL1", pm, pmo)
        _wbs(s, p, pm)
        out = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm, description="초기 계획")
        assert (out["bl_no"], out["bl_name"], out["kind"], out["overwritten"], out["task_count"]) == ("BL00", "초기계획", "초기", False, 5)
        bl = s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == p.pjt_seq)).one()
        assert (bl.bl_kind_cd, bl.description, bl.saved_by, bl.act_dept_seq) == (code("2008", "초기계획", session=s), "초기 계획", pm, dept)
        assert (bl.plan_from, bl.plan_to, bl.task_count, bl.reason_cd, bl.catchup_seq) == (D(2027, 1, 1), D(2027, 1, 16), 5, None, None)
        assert p.current_bl_seq == bl.bl_seq
        rows = {t.task_name: t for t in s.scalars(select(WbBaselineTask).where(WbBaselineTask.bl_seq == bl.bl_seq))}
        assert len(rows) == 5 and r.task_key not in {t.task_key for t in rows.values()}  # PROJECT 행은 기준선에 없다
        stage = rows["제작"]
        assert stage.parent_key is None and stage.weight_days == 15 and stage.plan_from == D(2027, 1, 1) and stage.is_leaf is False
        assert (rows["가"].weight_days, rows["가"].plan_days, rows["가"].parent_key) == (10, 10, stage.task_key)  # 말단 = 계획 기간 일 수
        assert rows["게이트"].weight_days == 0 and rows["게이트"].is_milestone and rows["게이트"].task_flag_cd == code("2005", "Key", session=s)
        assert rows["[1호기] 출하"].erp_unit_no == "U-01" and rows["[1호기] 출하"].unit_seq == 1 and rows["가"].erp_unit_no is None
        # 스냅샷은 기준선과 이어진다
        snap = s.get(WbSnapshot, out["snap_seq"])
        assert snap.bl_seq == bl.bl_seq and bl.snap_seq == snap.snap_seq and snap.trigger_cd == code("2009", "초기계획 저장", session=s)
        # 히스토리
        h = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq, PjHistory.kind_cd == code("2010", "기준선", session=s))).one()
        assert h.after_val == "BL00 저장" and (h.src_kind, h.src_key, h.snap_seq, h.by_user_seq) == ("기준선", "BL00", snap.snap_seq, pm)
        # IF-PMS-04 통지
        ob = s.get(IfOutbox, out["if_outbox_seq"])
        body = json.loads(ob.payload)
        assert ob.if_no == "IF-PMS-04" and ob.if_key == p.erp_pjt_no and (ob.src_table, ob.src_seq) == ("wb_baseline", bl.bl_seq)
        assert body["erp_pjt_no"] == p.erp_pjt_no and body["baseline_no"] == "BL00" and len(body["tasks"]) == 5 and bl.if_outbox_seq == ob.outbox_seq
        # 초기계획 저장은 PMO 알림이 없다(변경계획만)
        assert s.scalars(select(NtItem).where(NtItem.recipient_seq == pmo, NtItem.pjt_seq == p.pjt_seq)).all() == []
        # 상태 판정 한 줄이 남았다(처음 판정)
        assert s.scalars(select(PjStatusHist).where(PjStatusHist.pjt_seq == p.pjt_seq)).first().reason_cd is not None
        # get_baseline·list_baselines와 맞는다
        assert pj.get_baseline(s, pjt_seq=p.pjt_seq, which="초기")["head"]["bl_no"] == "BL00" and pj.list_baselines(s, pjt_seq=p.pjt_seq)[0]["bl_name"] == "초기계획"


def test_wbs_payload_keys_per_9_1(db, make_user, make_dept, monkeypatch):
    """# 02 9.1 WBS 내보내기: 프로젝트번호·기준 계획 번호·작업 키·상위 작업 키(STAGE는 비움)·작업순서·작업명(STAGE는 표준 STAGE 이름)·작업유형·작업종류·계획시작·계획완료·기간·가중치·
    계획공수(1차 비움)·호기(ERP 호기번호)·담당 부서(ERP 부서코드). 기준선이 없으면 None."""
    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BL2", monkeypatch)
    with db() as s:
        p, r = _open(s, "TST-BL2", pm)
        assert baseline.build_wbs_payload(s, p.pjt_seq) is None
        _wbs(s, p, pm)
        by = by_name(s, p.pjt_seq)
        by["가"].dept_seq = dept
        baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        body = baseline.build_wbs_payload(s, p.pjt_seq)
        assert set(body) == {"erp_pjt_no", "baseline_no", "bl_name", "saved_at", "plan_from", "plan_to", "tasks"}
        assert body["plan_from"] == "2027-01-01" and body["plan_to"] == "2027-01-16"
        t = {x["task_name"]: x for x in body["tasks"]}
        assert set(t["가"]) == {"task_key", "parent_key", "wbs_no", "task_name", "task_type", "task_flag", "plan_from", "plan_to", "plan_days",
                                "weight", "plan_mh", "erp_unit_no", "dept_cd"}
        assert t["제작"]["task_type"] == "STAGE" and t["제작"]["parent_key"] is None and t["제작"]["wbs_no"] == "1" and t["제작"]["weight"] == 15
        assert t["가"]["parent_key"] == t["제작"]["task_key"] and t["가"]["task_flag"] == "주요" and t["가"]["task_type"] == "TASK"
        assert (t["가"]["plan_from"], t["가"]["plan_to"], t["가"]["plan_days"], t["가"]["plan_mh"]) == ("2027-01-01", "2027-01-10", 10, None)
        assert t["[1호기] 출하"]["erp_unit_no"] == "U-01" and t["가"]["erp_unit_no"] is None
        assert t["가"]["dept_cd"] == s.get(SyDept, dept).dept_cd and t["나"]["dept_cd"] is None
        # 기준선 뒤에 편집한 지금 계획은 보내지 않는다(기준선 값 그대로)
        by["가"].plan_to = D(2027, 5, 5)
        assert next(x for x in baseline.build_wbs_payload(s, p.pjt_seq)["tasks"] if x["task_name"] == "가")["plan_to"] == "2027-01-10"
        # 지정한 기준 계획 번호
        assert baseline.build_wbs_payload(s, p.pjt_seq, "BL00")["baseline_no"] == "BL00" and baseline.build_wbs_payload(s, p.pjt_seq, "BL07") is None


def test_self_investment_project_is_not_sent(db, make_user, make_dept, monkeypatch):
    """# 02 9.1 자체 투자 프로젝트는 IF-PMS-04를 보내지 않는다."""
    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BL3", monkeypatch)
    with db() as s:
        p, r = _open(s, "TST-BL3", pm)
        p.kind_cd = code("2003", "자체 투자", session=s)
        _wbs(s, p, pm)
        out = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        assert out["if_outbox_seq"] is None
        assert s.scalars(select(IfOutbox).where(IfOutbox.src_table == "wb_baseline", IfOutbox.src_seq == out["bl_seq"])).all() == []


def test_check_blocking_items(db, make_user, make_dept, monkeypatch):
    """# 02 7.9 막는 것: 편집 중 저장하지 않은 바꿈, 홀드·종료, 계획 날짜가 빈 말단, 선행관계 순환."""
    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BL4", monkeypatch)
    other = make_user("blother4")
    with db() as s:
        p, r = _open(s, "TST-BL4", pm)
        _wbs(s, p, pm)
        assert baseline.check_baseline(s, pjt_seq=p.pjt_seq)["blocking"] == []
        assert [b["code"] for b in baseline.check_baseline(s, pjt_seq=p.pjt_seq, has_unsaved=True)["blocking"]] == ["UNSAVED"]
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=other, session_id="X")  # 다른 사람이 편집 중
        assert [b["code"] for b in baseline.check_baseline(s, pjt_seq=p.pjt_seq, by_user_seq=pm)["blocking"]] == ["UNSAVED"]
        with pytest.raises(Conflict):
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=other)
        by = by_name(s, p.pjt_seq)
        by["나"].plan_to = None
        blk = baseline.check_baseline(s, pjt_seq=p.pjt_seq)["blocking"]
        assert [b["code"] for b in blk] == ["DATE_BLANK"] and blk[0]["task_keys"] == [by["나"].task_key] and blk[0]["count"] == 1
        with pytest.raises(Invalid):
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        by["나"].plan_to = D(2027, 1, 15)
        dep(s, by["나"], by["가"])  # 가 → 나 → 가 순환
        blk = baseline.check_baseline(s, pjt_seq=p.pjt_seq)["blocking"]
        assert [b["code"] for b in blk] == ["CYCLE"] and f"ID {by['가'].disp_id}" in blk[0]["message"]
        with pytest.raises(Invalid):
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        s.query(WbDep).filter(WbDep.pred_task_seq == by["나"].task_seq, WbDep.succ_task_seq == by["가"].task_seq).delete()
        p.mgmt_status_cd = code("2002", "홀드", session=s)
        assert [b["code"] for b in baseline.check_baseline(s, pjt_seq=p.pjt_seq)["blocking"]] == ["PROJECT_CLOSED"]
        with pytest.raises(Conflict):
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)


def test_check_warnings(db, make_user, make_dept, monkeypatch):
    """# 02 7.9 경고(막지 않는다): 담당자 없는 말단(마일스톤 제외), Key 작업이 없거나 마지막이 아닌 STAGE, 출하 마일스톤 없는 호기, 출하 계획이 납품예정일보다 늦은 호기,
    지정 산출물 종류가 `미지정`인 주요 작업."""
    units = [{"unit_seq": 1, "unit_order": 1, "erp_unit_no": "U-01", "due_date": D(2027, 1, 10)}, {"unit_seq": 2, "unit_order": 2, "erp_unit_no": "U-02", "due_date": None}]
    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BL5", monkeypatch, units=units)
    with db() as s:
        p, r = _open(s, "TST-BL5", pm)
        rows = [srow(s, "제작"), srow(s, "설계"),
                trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 10), task_flag="주요"),                 # 담당자 없음, 산출물 미지정
                trow("k", "제작 Key", "제작", D(2027, 1, 5), D(2027, 1, 5), is_milestone=True, task_flag="Key"),  # 마지막이 아니다
                trow("ship", "[1호기] 출하", "제작", D(2027, 1, 20), D(2027, 1, 20), is_milestone=True, proc="출하", unit_seq=1),  # 납품예정일 01-10보다 10일 늦다
                trow("d", "설계 작업", "설계", D(2027, 1, 1), D(2027, 1, 3), assignees=[{"user_seq": pm}])]  # 설계 STAGE에 Key 없음
        edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=rows, deps=[], user_seq=pm, session_id="W1")
        w = {x["code"]: [] for x in baseline.check_baseline(s, pjt_seq=p.pjt_seq)["warnings"]}
        for x in baseline.check_baseline(s, pjt_seq=p.pjt_seq)["warnings"]:
            w[x["code"]].append(x)
        by = by_name(s, p.pjt_seq)
        assert set(w) == {"NO_ASSIGNEE", "KEY_NOT_LAST", "NO_SHIP", "SHIP_LATE", "DELIV_UNSET"}
        assert w["NO_ASSIGNEE"][0]["count"] == 1 and by["가"].task_key in w["NO_ASSIGNEE"][0]["task_keys"]   # 가, 제작 Key는 마일스톤이라 제외 → 가, 출하 아님
        assert len(w["KEY_NOT_LAST"]) == 2  # 제작: Key가 마지막이 아님, 설계: Key 없음
        assert [x["unit_seq"] for x in w["NO_SHIP"]] == [2] and "2호기" in w["NO_SHIP"][0]["message"]
        assert w["SHIP_LATE"][0]["late_days"] == 10 and w["DELIV_UNSET"][0]["task_keys"] == [by["가"].task_key]
        out = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        assert out["ok"] and {x["code"] for x in out["warnings"]} >= {"NO_ASSIGNEE", "SHIP_LATE"}  # 경고는 저장을 막지 않는다


def test_gate_sync_warnings_come_with_the_save_result(db, make_user, make_dept, monkeypatch):
    """# 02 7.9 04 gate_sync가 돌려준 경고(Key 작업 없는 STAGE 등)는 저장 결과의 경고에 들어간다. 04 gate_sync·03 wk_rejudge를 부른다."""
    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BL6", monkeypatch)
    calls = []
    patch(monkeypatch, "gr", gate_sync=lambda s, pjt_seq: calls.append("gate") or {"created": 1, "warnings": ["STAGE 제작에 게이트 작업(Key)이 없습니다"]})
    patch(monkeypatch, "wk", wk_rejudge=lambda s, pjt_seq: calls.append("rejudge") or {"task_rows": 5})
    with db() as s:
        p, r = _open(s, "TST-BL6", pm)
        _wbs(s, p, pm)
        calls.clear()
        out = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        assert calls == ["gate", "rejudge"] and out["rejudge"] == {"task_rows": 5}
        assert any(x["code"] == "GATE" and "게이트 작업" in x["message"] for x in out["warnings"])


def test_pm_only_and_initial_is_single_and_locks_after_approved_actual(db, make_user, make_dept, monkeypatch):
    """# 02 02-09 규칙 4 PM만(WB_BASELINE). 규칙 2 초기계획은 하나, 실적이 승인되기 전에는 다시 저장·삭제, 승인된 실적이 생기면 둘 다 막고 변경계획만. `PJ_BASELINE0_LOCK`."""
    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BL7", monkeypatch)
    with db() as s:
        p, r = _open(s, "TST-BL7", pm, pmo)
        _wbs(s, p, pm)
        with pytest.raises(Forbidden):
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pmo)
        first = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm, description="처음")
        by = by_name(s, p.pjt_seq)
        by["가"].plan_to = D(2027, 1, 12)  # 계획을 고쳐 다시 저장(덮어쓰기)
        second = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm, description="다시")
        assert second["overwritten"] is True and second["bl_seq"] == first["bl_seq"] and second["bl_no"] == "BL00"
        assert len(s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == p.pjt_seq)).all()) == 1
        assert next(t for t in s.scalars(select(WbBaselineTask).where(WbBaselineTask.bl_seq == first["bl_seq"])) if t.task_name == "가").plan_to == D(2027, 1, 12)
        assert s.get(WbBaseline, first["bl_seq"]).description == "다시"
        # 같은 연동 키의 아직 안 보낸 옛 통지는 대체된다
        states = [code_name_(s, o.state_cd) for o in s.scalars(select(IfOutbox).where(IfOutbox.if_key == p.erp_pjt_no).order_by(IfOutbox.outbox_seq))]
        assert states == ["취소", "대기"]
        # 삭제는 되고(변경계획이 없고 실적 승인 전) 다시 저장할 수 있다
        assert baseline.delete_baseline(s, pjt_seq=p.pjt_seq, bl_no="BL00", user_seq=pm)["ok"]
        assert s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == p.pjt_seq)).all() == [] and p.current_bl_seq is None
        baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        # 승인된 실적이 생기면 막는다
        by["가"].act_from = D(2027, 1, 2)
        with pytest.raises(Conflict) as e:
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        assert e.value.code == "baseline0_locked"
        with pytest.raises(Conflict) as e:
            baseline.delete_baseline(s, pjt_seq=p.pjt_seq, bl_no="BL00", user_seq=pm)
        assert e.value.code == "baseline0_locked"
        v = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd="기타", reason_text="메모", user_seq=pm)  # 변경계획은 된다
        assert v["bl_no"] == "BL01"


def code_name_(s, cd_):
    from plant_common.codes import code_name

    return code_name(cd_, session=s)


def test_baseline0_lock_immediately_setting(db, make_user, make_dept, monkeypatch):
    """# 02 3.2 `PJ_BASELINE0_LOCK` = `저장 즉시`이면 저장한 뒤 바로 다시 저장·삭제할 수 없다."""
    from pms.modules.sy.services import set_config

    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BL8", monkeypatch)
    with db() as s:
        set_config("PJ_BASELINE0_LOCK", "저장 즉시", session=s)
        p, r = _open(s, "TST-BL8", pm)
        _wbs(s, p, pm)
        baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        with pytest.raises(Conflict) as e:
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        assert e.value.code == "baseline0_locked"


def test_change_plans_numbering_reason_notification_and_snapshots_compare(db, make_user, make_dept, monkeypatch):
    """# 02 4.4 번호 BL01, BL02… / `변경계획n`. 02-09 규칙 3 변경계획은 초기계획이 있어야, 사유 필수, 지울 수 없다. 규칙 6 PMO에게 `PJ-BL-SAVED`.
    # 02 7.14 스냅샷 `변경계획 저장`과 변경비교."""
    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BL9", monkeypatch)
    with db() as s:
        p, r = _open(s, "TST-BL9", pm, pmo)
        _wbs(s, p, pm)
        with pytest.raises(Conflict) as e:
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd="기타", reason_text=None, user_seq=pm)
        assert e.value.code == "no_initial"
        b0 = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        with pytest.raises(Invalid):
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd=None, reason_text=None, user_seq=pm)  # 사유 필수
        with pytest.raises(Invalid):
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd="없는 사유", reason_text=None, user_seq=pm)
        # 계획 바꾸기: 가 +2일 → 나·게이트·출하는 자동일정으로 밀린다
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=pm, session_id="W1")
        rows = [{"task_key": x["task_key"], "parent": x["parent_key"] if x["depth"] > 1 else None, "task_type": x["task_type"],
                 **({"stage_seq": x["stage_seq"]} if x["task_type"] == "STAGE" else {})} for x in pj_rows(s, p)]
        next(x for x in rows if x["task_key"] == by_name(s, p.pjt_seq)["가"].task_key)["plan_to"] = D(2027, 1, 12)
        edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=rows, deps=None, user_seq=pm, session_id="W1")
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm)
        b1 = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd="자재 지연", reason_text="헤더 소재 입고 지연", user_seq=pm)
        b2 = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd="기타", reason_text=None, user_seq=pm)
        assert (b1["bl_no"], b1["bl_name"], b2["bl_no"], b2["bl_name"]) == ("BL01", "변경계획1", "BL02", "변경계획2")
        bl = s.get(WbBaseline, b1["bl_seq"])
        assert (bl.bl_kind_cd, bl.reason_cd, bl.reason_text, bl.catchup_seq) == (code("2008", "변경계획", session=s), "자재 지연", "헤더 소재 입고 지연", None)
        assert p.current_bl_seq == b2["bl_seq"]
        with pytest.raises(Conflict) as e:
            baseline.delete_baseline(s, pjt_seq=p.pjt_seq, bl_no="BL01", user_seq=pm)
        assert e.value.code == "baseline_not_deletable"
        # PMO 알림
        items = s.scalars(select(NtItem).where(NtItem.recipient_seq == pmo, NtItem.pjt_seq == p.pjt_seq).order_by(NtItem.item_seq)).all()
        assert len(items) == 2 and "BL01 변경계획1" in items[0].message and "김도윤" in items[0].message and items[0].link_url.endswith("/baseline-diff")
        h = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq, PjHistory.src_key == "BL01")).one()
        assert h.after_val == "BL01 저장, 사유 자재 지연"
        # 변경비교(02-11): 초기계획 스냅샷 대 변경계획 스냅샷
        cmp = snapshot.compare_snapshots(s, pjt_seq=p.pjt_seq, base_snap_seq=b1["snap_seq"], compare_snap_seq=b0["snap_seq"])
        plan = {x["task_name"]: x for x in cmp["rows"] if {"plan_from", "plan_to", "plan_days"} & set(x["changed_fields"])}
        assert set(plan) == {"가", "나", "게이트", "[1호기] 출하", "제작", "시험 프로젝트"}
        assert cmp["base"]["bl_no"] == "BL01" and cmp["compare"]["bl_no"] == "BL00" and cmp["summary"]["deleted"] == 0 and cmp["summary"]["added"] == 0
        labels = [x["label"] for x in snapshot.list_snapshots(s, pjt_seq=p.pjt_seq)]
        assert labels[0].endswith("· 변경계획 저장(BL02) · 김도윤") and any("초기계획 저장(BL00)" in x for x in labels)


def pj_rows(s, p):
    from pms.modules.pj.wbs import get_wbs

    return get_wbs(s, pjt_seq=p.pjt_seq)[1:]


def test_catchup_applied_flag(db, make_user, make_dept, monkeypatch):
    """# 02 7.18 `pending_catchup_seq`가 있으면 변경계획 저장이 03 `wk_catchup_applied(catchup_seq, bl_no)`를 부르고 그 칸을 비운다. 사유 기본값은 `Catch-Up Plan`, 기준선에 Catch-Up 번호가 남는다."""
    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BLA", monkeypatch)
    seen = []
    patch(monkeypatch, "wk", wk_catchup_applied=lambda s, catchup_seq, bl_no: seen.append((catchup_seq, bl_no)) or
          {"ok": True, "reason": None, "target_cnt": 2, "overrun_applied_cnt": 1})
    with db() as s:
        p, r = _open(s, "TST-BLA", pm, pmo)
        _wbs(s, p, pm)
        baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        assert seen == []  # 초기계획 저장은 부르지 않는다
        p.pending_catchup_seq = 1
        out = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd=None, reason_text=None, user_seq=pm)
        assert seen == [(1, "BL01")] and p.pending_catchup_seq is None and out["catchup"]["target_cnt"] == 2
        bl = s.get(WbBaseline, out["bl_seq"])
        assert bl.catchup_seq == 1 and bl.reason_cd == "Catch-Up Plan"
        h = s.scalars(select(PjHistory).where(PjHistory.src_key == "BL01", PjHistory.pjt_seq == p.pjt_seq)).one()
        assert h.after_val == "BL01 저장, 사유 Catch-Up Plan (CU-001)"
        assert pj.list_baselines(s, pjt_seq=p.pjt_seq)[1]["catchup_seq"] == 1
        # 03이 반영을 거부해도 저장은 되고 경고로 남는다
        patch(monkeypatch, "wk", wk_catchup_applied=lambda s, catchup_seq, bl_no: {"ok": False, "reason": "이미 반영됨", "target_cnt": 0, "overrun_applied_cnt": 0})
        p.pending_catchup_seq = 2
        out2 = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd="Catch-Up Plan", reason_text=None, user_seq=pm)
        assert any(x["code"] == "CATCHUP_NOT_APPLIED" and "이미 반영됨" in x["message"] for x in out2["warnings"]) and p.pending_catchup_seq is None


def test_description_edit_rules(db, make_user, make_dept, monkeypatch):
    """# 02 02-09 규칙 3 마지막 변경계획만 설명을 고칠 수 있다."""
    pm, pmo, dept = _setup(db, make_user, make_dept, "TST-BLB", monkeypatch)
    with db() as s:
        p, r = _open(s, "TST-BLB", pm)
        _wbs(s, p, pm)
        baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd="기타", reason_text=None, user_seq=pm)
        assert baseline.update_baseline_description(s, pjt_seq=p.pjt_seq, bl_no="BL01", description="새 설명", user_seq=pm)["ok"]
        with pytest.raises(Conflict):
            baseline.update_baseline_description(s, pjt_seq=p.pjt_seq, bl_no="BL00", description="x", user_seq=pm)
