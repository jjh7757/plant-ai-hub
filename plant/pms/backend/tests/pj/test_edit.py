"""02 5.3 규칙 9 `save_tasks`, 7.1 작업 번호·계층, 7.2 기간, 7.4 의존관계 검사, 7.12 삭제 제약, 7.13 편집 잠금 필요, 7.15 히스토리, 8.2 PL 범위."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid

from pms.modules.pj import edit, lock
from pms.modules.pj.models import PjHistory, PjPlScope, PjTeam, WbDep, WbSnapshot, WbTask, WbTaskAssign
from pms.modules.pj.wbs import get_wbs

from .pjkit import by_name, edit_project, patch, srow, team, trow

D = date


def _save(s, p, rows, deps=None, user=None, **kw):
    return edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=rows, deps=deps, user_seq=user or p.pm_user_seq, session_id="W1", **kw)


def _basic(s):
    return [srow(s, "제작"),
            trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 10)),
            trow("b", "나", "제작", D(2027, 1, 5), D(2027, 1, 9)),
            trow("m", "마일스톤", "제작", D(2027, 1, 1), D(2027, 1, 1), is_milestone=True)]


def _rows(s, p) -> list[dict]:
    """지금 저장된 표를 `save_tasks`가 받는 전체 행 목록으로(고쳐서 다시 보내는 시험용)."""
    out = []
    for r in get_wbs(s, pjt_seq=p.pjt_seq)[1:]:
        row = {"task_key": r["task_key"], "parent": r["parent_key"] if r["depth"] > 1 else None, "task_type": r["task_type"]}
        if r["task_type"] == "STAGE":
            row["stage_seq"] = r["stage_seq"]
        out.append(row)
    return out


def _row(rows, s, p, name):
    t = by_name(s, p.pjt_seq).get(name) or next(x for x in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq)) if x.task_name and x.task_name.startswith(name))
    return next(r for r in rows if r["task_key"] == t.task_key)


def _stage_key(s, p):
    return s.scalars(select(WbTask.task_key).where(WbTask.pjt_seq == p.pjt_seq, WbTask.task_type_cd == code("2004", "STAGE", session=s))).first()


def test_save_creates_rows_numbers_summary_and_snapshot(db, make_user):
    """# 02 7.1 ID(PROJECT 1, 깊이 우선)·작업순서·깊이·is_leaf·stage_seq, 작업 키는 한 번 정한다. # 02 7.3 요약 재계산. # 02 7.14 저장 스냅샷."""
    pm = make_user("edpm1")
    with db() as s:
        p, r = edit_project(s, "TST-ED1", pm)
        deps = [{"pred": "a", "succ": "b", "lag_days": 0}, {"pred": "b", "succ": "m", "lag_days": 2}]
        out = _save(s, p, _basic(s), deps)
        t = by_name(s, p.pjt_seq)
        assert out["added"] == 4 and out["deleted"] == 0 and out["task_count"] == 4
        assert set(out["id_map"]) == {"제작", "a", "b", "m"} and out["id_map"]["a"] == t["가"].task_key
        stage = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq == r.task_seq)).one()
        assert (r.disp_id, r.wbs_no, stage.disp_id, stage.wbs_no, t["가"].wbs_no, t["나"].wbs_no, t["마일스톤"].wbs_no) == (
            1, "0", 2, "1", "1.1", "1.2", "1.3")
        assert (stage.depth, t["가"].depth, t["가"].is_leaf, stage.is_leaf) == (1, 2, True, False)
        assert t["가"].stage_seq == stage.stage_seq and t["가"].plan_days == 10 and t["가"].weight_days == 10
        # 자동일정: 나(선행 가) 01-05 → 01-11, 마일스톤(선행 나, 지연 2) → 01-15 + 1 + 2
        assert (t["나"].plan_from, t["나"].plan_to) == (D(2027, 1, 11), D(2027, 1, 15))
        assert (t["마일스톤"].plan_from, t["마일스톤"].plan_days) == (D(2027, 1, 18), 0)
        assert sorted(out["schedule"]["moved"]) == sorted([t["나"].task_key, t["마일스톤"].task_key])
        # 요약 행(7.3): 계획 기간·가중치(말단 기간의 합)
        assert (stage.plan_from, stage.plan_to, stage.weight_days) == (D(2027, 1, 1), D(2027, 1, 18), 15) and r.plan_to == D(2027, 1, 18)
        assert r.fc_to is not None and p.forecast_at is not None  # 예상 일정까지 계산됐다
        snaps = s.scalars(select(WbSnapshot).where(WbSnapshot.pjt_seq == p.pjt_seq)).all()
        assert len(snaps) == 1 and snaps[0].task_count == 5 and snaps[0].snap_seq == out["snap_seq"]
        assert snaps[0].trigger_cd == code("2009", "편집 저장", session=s)


def test_task_key_survives_rename_and_move_and_new_row_gets_new_key(db, make_user):
    """# 02 7.1 작업 키는 옮기거나 이름을 바꿔도 그대로, 지웠다 다시 만들면 새 키다. 번호는 저장 때마다 다시 매긴다."""
    pm = make_user("edpm2")
    with db() as s:
        p, r = edit_project(s, "TST-ED2", pm)
        _save(s, p, _basic(s) + [srow(s, "검사·시험")])
        t = by_name(s, p.pjt_seq)
        key_a, key_b, key_m = t["가"].task_key, t["나"].task_key, t["마일스톤"].task_key
        stage1, stage2 = [x for x in s.scalars(select(WbTask).where(WbTask.parent_seq == r.task_seq).order_by(WbTask.sort_no))]
        rows = _rows(s, p)
        rows = [x for x in rows if x["task_key"] != key_m]  # 마일스톤을 지운다
        rows = [x for x in rows if x["task_key"] != key_b]
        rows.insert(len(rows), {"task_key": key_b, "parent": stage2.task_key, "task_name": "나(이동·이름 변경)"})
        out = _save(s, p, rows, deps=None)
        assert out["deleted"] == 1 and out["added"] == 0
        s.refresh(t["나"])
        assert t["나"].task_key == key_b and t["나"].task_name == "나(이동·이름 변경)" and t["나"].parent_seq == stage2.task_seq
        assert t["나"].wbs_no == "2.1" and t["가"].wbs_no == "1.1"
        again = _save(s, p, _rows(s, p) + [trow("m2", "마일스톤", stage1.task_key, D(2027, 3, 1), D(2027, 3, 1), is_milestone=True)])
        assert again["id_map"]["m2"] != key_m  # 지웠다 다시 만들면 새 키


def test_hierarchy_depth_and_name_rules(db, make_user):
    """# 02 7.1 STAGE는 PROJECT 바로 아래만, 모듈은 STAGE 아래만, TASK는 STAGE·모듈·TASK 아래. 깊이 6단. 같은 STAGE는 한 번. 이름 필수."""
    pm = make_user("edpm3")
    with db() as s:
        p, r = edit_project(s, "TST-ED3", pm)

        def bad(rows, field=None, text=None):
            with pytest.raises(Invalid) as e:
                _save(s, p, rows)
            msgs = [x.message for x in e.value.errors]
            if text:
                assert any(text in m for m in msgs), msgs
            if field:
                assert any(x.field == field for x in e.value.errors), [x.field for x in e.value.errors]

        bad([trow("a", "바로 아래 TASK", None)], "parent", "TASK는")
        bad([srow(s, "제작"), srow(s, "제작", ref="또제작")], "stage_seq", "한 번만")
        bad([srow(s, "제작"), srow(s, "설계", parent="제작")], "parent", "STAGE는 PROJECT 바로 아래")
        bad([{"ref": "m", "parent": None, "task_type": "모듈", "task_name": "모듈", "unit_seq": 1}], "parent", "모듈은 STAGE 아래")
        bad([srow(s, "제작"), {"ref": "m", "parent": "제작", "task_type": "모듈", "task_name": "모듈"}], "unit_seq", "호기")
        bad([srow(s, "제작"), trow("a", "  ", "제작")], "task_name", "필수")
        bad([srow(s, "제작"), {"ref": "x", "parent": "제작", "task_type": "PROJECT", "task_name": "x"}], "task_type")
        bad([{"ref": "s", "parent": None, "task_type": "STAGE", "stage_seq": 999999}], "stage_seq")
        rows = [srow(s, "제작")]
        parent = "제작"
        for i in range(1, 7):  # 깊이 2..7 : 7단째가 한도를 넘는다
            rows.append(trow(f"n{i}", f"n{i}", parent))
            parent = f"n{i}"
        bad(rows, "parent", "6단")
        assert s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_not(None))).all() == []  # 오류면 아무것도 쓰지 않았다
        ok = [srow(s, "제작")] + [trow(f"n{i}", f"n{i}", "제작" if i == 1 else f"n{i-1}") for i in range(1, 6)]
        assert _save(s, p, ok)["added"] == 6  # STAGE + 5단 = 깊이 6


def test_date_normalization_rules(db, make_user):
    """# 02 7.2 기간 = 계획완료 − 계획시작 + 1, 마일스톤은 기간 0. 시작+기간 → 완료. 기간을 고치고 완료를 안 보내면 완료가 움직인다. 완료 < 시작은 오류."""
    pm = make_user("edpm4")
    with db() as s:
        p, r = edit_project(s, "TST-ED4", pm)
        rows = [srow(s, "제작"),
                trow("a", "기간만", "제작", D(2027, 1, 1), None, plan_days=10),
                trow("b", "완료만", "제작", None, D(2027, 1, 10), plan_days=4),
                trow("c", "마일스톤", "제작", D(2027, 1, 5), D(2027, 1, 20), is_milestone=True),
                trow("d", "시작·완료", "제작", D(2027, 2, 1), D(2027, 2, 28), plan_days=99)]
        _save(s, p, rows)
        t = by_name(s, p.pjt_seq)
        assert (t["기간만"].plan_to, t["기간만"].plan_days) == (D(2027, 1, 10), 10)
        assert (t["완료만"].plan_from, t["완료만"].plan_days) == (D(2027, 1, 7), 4)
        assert (t["마일스톤"].plan_from, t["마일스톤"].plan_to, t["마일스톤"].plan_days, t["마일스톤"].weight_days) == (D(2027, 1, 5), D(2027, 1, 5), 0, 0)
        assert t["시작·완료"].plan_days == 28  # 시작·완료가 이긴다
        rows2 = _rows(s, p)
        _row(rows2, s, p, "기간만")["plan_days"] = 20
        _save(s, p, rows2)
        s.refresh(t["기간만"])
        assert (t["기간만"].plan_from, t["기간만"].plan_to) == (D(2027, 1, 1), D(2027, 1, 20))
        bad = _row(rows2, s, p, "기간만")
        bad.pop("plan_days")
        bad.update(plan_from=D(2027, 3, 1), plan_to=D(2027, 2, 1))
        with pytest.raises(Invalid):
            _save(s, p, rows2)


def test_dependency_validation_and_cycle_ids(db, make_user):
    """# 02 7.4 선행은 말단끼리·FS만. 순환이면 저장을 막고 순환한 작업 ID를 보인다."""
    pm = make_user("edpm5")
    with db() as s:
        p, r = edit_project(s, "TST-ED5", pm)
        # 모듈 행은 05 `register_module`이 그 프로젝트의 호기인지 본다(05 7.2절). 호기를 먼저 만든다
        from pms.modules.mf.models import MfUnit

        u = MfUnit(pjt_seq=p.pjt_seq, erp_unit_no="TST-ED5-01", unit_order=1, unit_name="시험 1호기", orig_deliv_date=D(2027, 3, 31),
                   deliv_plan_date=D(2027, 3, 31), ship_status="N", sec_grade=p.sec_grade_cd, data_origin=p.data_origin_cd)
        s.add(u)
        s.flush()
        rows = _basic(s) + [{"ref": "mod", "parent": "제작", "task_type": "모듈", "task_name": "모듈", "unit_seq": u.unit_seq},
                            trow("c", "모듈 안", "mod", D(2027, 2, 1), D(2027, 2, 3))]
        with pytest.raises(Invalid) as e:
            _save(s, p, rows, [{"pred": "a", "succ": "b"}, {"pred": "b", "succ": "m"}, {"pred": "m", "succ": "a"}])
        assert "순환" in str(e.value) and e.value.extra["cycle_ids"] == [3, 4, 5]  # PROJECT 1, 제작 2, 가 3, 나 4, 마일스톤 5
        for deps, text in (([{"pred": "제작", "succ": "a"}], "말단"), ([{"pred": "a", "succ": "mod"}], "말단"),
                           ([{"pred": "a", "succ": "b", "dep_type": "SS"}], "FS"), ([{"pred": "a", "succ": "a"}], "자기 자신"),
                           ([{"pred": "a", "succ": "zzz"}], "행 목록에 없"), ([{"pred": "a", "succ": "b"}, {"pred": "a", "succ": "b"}], "두 번")):
            with pytest.raises(Invalid) as e:
                _save(s, p, rows, deps)
            assert text in str(e.value) or any(text in x.message for x in e.value.errors), deps
        assert s.scalars(select(WbDep).where(WbDep.pjt_seq == p.pjt_seq)).all() == []
        _save(s, p, rows, [{"pred": "a", "succ": "b", "lag_days": -2}])
        d = s.scalars(select(WbDep).where(WbDep.pjt_seq == p.pjt_seq)).one()
        assert d.lag_days == -2 and d.dep_type_cd == code("2007", "FS", session=s)


def test_auto_schedule_off_reports_violations_without_moving(db, make_user):
    """# 02 7.4 자동일정 미사용: 날짜를 움직이지 않고 식을 어긴 후속을 저장 경고로 알린다."""
    pm = make_user("edpm6")
    with db() as s:
        p, r = edit_project(s, "TST-ED6", pm, auto=False)
        out = _save(s, p, _basic(s), [{"pred": "a", "succ": "b"}])
        t = by_name(s, p.pjt_seq)
        assert t["나"].plan_from == D(2027, 1, 5) and out["schedule"]["moved"] == []
        v = [w for w in out["warnings"] if w["code"] == "SCHEDULE_VIOLATION"]
        assert len(v) == 1 and v[0]["succ_key"] == t["나"].task_key and v[0]["pred_key"] == t["가"].task_key


def test_ship_milestone_late_warning(db, make_user, monkeypatch):
    """# 02 7.4 출하 마일스톤이 그 호기의 납품예정일을 넘게 밀리면 경고한다(막지 않는다)."""
    pm = make_user("edpm7")
    with db() as s:
        p, r = edit_project(s, "TST-ED7", pm)
        patch(monkeypatch, "mf", list_units=lambda s, pjt_seq: [{"unit_seq": 1, "unit_order": 1, "due_date": D(2027, 1, 10)}],
              register_module=lambda s, **kw: {"ok": True})
        rows = [srow(s, "출하·납품"), trow("ship", "[1호기] 출하", "출하·납품", D(2027, 1, 15), D(2027, 1, 15), is_milestone=True, proc="출하", unit_seq=1)]
        out = _save(s, p, rows)
        w = [x for x in out["warnings"] if x["code"] == "SHIP_LATE"]
        assert len(w) == 1 and w[0]["late_days"] == 5 and w[0]["unit_seq"] == 1


def test_lock_and_project_state_required(db, make_user):
    """# 02 7.13 편집 잠금을 가진 사람만 저장한다. 홀드·종료 프로젝트는 편집할 수 없다."""
    pm, other = make_user("edpm8"), make_user("edother8")
    with db() as s:
        p, r = edit_project(s, "TST-ED8", pm)
        with pytest.raises(Conflict) as e:  # 남의 잠금
            edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=_basic(s), deps=None, user_seq=other)
        assert e.value.code == "lock_lost"
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm)
        with pytest.raises(Conflict) as e:
            _save(s, p, _basic(s))
        assert e.value.code == "lock_required"
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=pm, session_id="W1")
        with pytest.raises(Conflict) as e:  # 다른 창
            edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=_basic(s), deps=None, user_seq=pm, session_id="W2")
        assert e.value.code == "lock_lost"
        p.mgmt_status_cd = code("2002", "홀드", session=s)
        with pytest.raises(Conflict) as e:
            _save(s, p, _basic(s))
        assert e.value.code == "project_closed"


def test_delete_removes_subtree_deps_assignments_and_scope(db, make_user, monkeypatch):
    """# 02 7.12 삭제 대상 = 고른 행 + 하위 전부. 그 작업의 선행관계는 함께 지우고(후속이 물려받지 않는다), 맡긴 범위·배정에서도 뺀다.
    05 release_module·on_tasks_deleted를 부른다. 지운 작업은 `wb_task`에서 없어지고 히스토리(`task_label`)에는 남는다."""
    from pms.modules.pj.models import PjTeam

    pm, pl = make_user("edpm9"), make_user("edpl9")
    calls = []
    patch(monkeypatch, "mf", release_module=lambda s, task_key: calls.append(("release", task_key)),
          on_tasks_deleted=lambda s, task_keys: calls.append(("deleted", sorted(task_keys))),
          register_module=lambda s, **kw: {"ok": True}, list_units=lambda s, pjt_seq: [{"unit_seq": 1, "unit_order": 1}, {"unit_seq": 2, "unit_order": 2}],
          count_refs=lambda s, task_keys=None, task_seqs=None: {k: {"removable": True} for k in (task_keys or [])})
    with db() as s:
        p, r = edit_project(s, "TST-ED9", pm)
        m = team(s, p.pjt_seq, pl, "팀원", "PL")
        rows = [srow(s, "제작"), srow(s, "설계"),
                {"ref": "mod", "parent": "제작", "task_type": "모듈", "task_name": "모듈", "unit_seq": 1},
                trow("a", "모듈 안", "mod", D(2027, 1, 1), D(2027, 1, 5), assignees=[{"user_seq": pl}]),
                trow("b", "밖의 후속", "설계", D(2027, 1, 6), D(2027, 1, 9))]
        _save(s, p, rows, [{"pred": "a", "succ": "b"}])
        t = by_name(s, p.pjt_seq)
        mod = t["모듈"]
        stage_make = mod.parent_seq
        s.add(PjPlScope(team_seq=m.team_seq, task_seq=stage_make))
        s.flush()
        keep = [x for x in _rows(s, p) if x["task_key"] in {s.get(WbTask, t["밖의 후속"].parent_seq).task_key, t["밖의 후속"].task_key}]
        out = _save(s, p, keep, None)
        assert out["deleted"] == 3  # 제작 STAGE + 모듈 + 모듈 안
        assert s.scalars(select(WbDep).where(WbDep.pjt_seq == p.pjt_seq)).all() == []
        assert s.scalars(select(PjPlScope).where(PjPlScope.team_seq.in_(select(PjTeam.team_seq).where(PjTeam.pjt_seq == p.pjt_seq)))).all() == []  # 시연 seed의 맡긴 범위는 거른다
        assert s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq == t["모듈 안"].task_seq)).all() == []
        assert ("release", mod.task_key) in calls and calls[-1][0] == "deleted" and mod.task_key in calls[-1][1]
        assert s.scalar(select(WbTask).where(WbTask.task_key == mod.task_key)) is None
        gone = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq, PjHistory.item_name == "행 삭제")).all()
        assert len(gone) == 3 and all(h.task_label for h in gone) and {h.path_cd for h in gone} == {"화면"}
        assert PjTeam  # (import 사용)


def test_delete_blocked_by_actuals_and_other_documents(db, make_user, monkeypatch):
    """# 02 7.12 실적이 있는 작업, 03 wk_count_refs·04 ref_count_by_task·05 count_refs가 0보다 크면 막는다. 문서별로 건수를 보인다. PROJECT 행은 지울 수 없다."""
    pm = make_user("edpm10")
    with db() as s:
        p, r = edit_project(s, "TST-ED10", pm)
        _save(s, p, _basic(s))
        t = by_name(s, p.pjt_seq)
        rows = _rows(s, p)
        # 1) 실적이 있는 작업
        t["나"].act_from = D(2027, 1, 6)
        without_b = [x for x in rows if x["task_key"] != t["나"].task_key]
        with pytest.raises(Conflict) as e:
            _save(s, p, without_b, None)
        assert e.value.code == "delete_blocked" and e.value.extra["blocked"][0]["reasons"] == [{"doc": "02", "label": "실적", "count": 1}]
        t["나"].act_from = None
        # 2) 다른 문서
        patch(monkeypatch, "wk", wk_count_refs=lambda s, task_seqs: {x: {"req_cnt": 2, "overrun_cnt": 0, "catchup_cnt": 0, "total": 2} for x in task_seqs})
        patch(monkeypatch, "gr", ref_count_by_task=lambda s, task_seqs: {x: {"issue_count": 1, "risk_count": 0, "doc_count": 0, "check_count": 0,
                                                                           "gate_count": 0, "total": 1} for x in task_seqs})
        patch(monkeypatch, "mf", count_refs=lambda s, task_keys=None, task_seqs=None: {k: {"ncr_cnt": 1, "insp_cnt": 0, "removable": False} for k in task_keys})
        chk = edit.check_delete(s, pjt_seq=p.pjt_seq, task_keys=[t["가"].task_key])
        assert not chk["ok"] and chk["target_count"] == 1
        assert chk["blocked"][0]["text"] == "실적 승인 요청 2건(03), 이슈 1건(04), NCR 1건(05)"
        with pytest.raises(Conflict) as e:
            _save(s, p, [x for x in rows if x["task_key"] != t["가"].task_key], None)
        assert e.value.code == "delete_blocked" and e.value.extra["blocked"][0]["task_key"] == t["가"].task_key
        assert s.scalar(select(WbTask).where(WbTask.task_key == t["가"].task_key)) is not None
        chk = edit.check_delete(s, pjt_seq=p.pjt_seq, task_keys=[r.task_key])  # PROJECT 행
        assert not chk["ok"] and "PROJECT" in chk["blocked"][0]["text"]
        with pytest.raises(Invalid):
            _save(s, p, [{"task_key": r.task_key, "parent": None}])


def test_delete_warns_when_in_last_baseline_of_erp_project(db, make_user):
    """# 02 7.12 대상이 마지막 기준선에 있고 ERP 프로젝트면 경고한다(막지 않는다)."""
    from pms.modules.pj.models import WbBaseline, WbBaselineTask

    pm = make_user("edpm11")
    with db() as s:
        p, r = edit_project(s, "TST-ED11", pm)
        _save(s, p, _basic(s))
        t = by_name(s, p.pjt_seq)
        b = WbBaseline(pjt_seq=p.pjt_seq, bl_no="BL00", bl_kind_cd=code("2008", "초기계획", session=s), bl_name="초기계획", saved_by=pm,
                       saved_at=datetime(2027, 1, 1), task_count=1)
        s.add(b)
        s.flush()
        s.add(WbBaselineTask(bl_seq=b.bl_seq, task_key=t["나"].task_key, task_type_cd=code("2004", "TASK", session=s)))
        s.flush()
        out = _save(s, p, [x for x in _rows(s, p) if x["task_key"] != t["나"].task_key], None)
        assert out["deleted"] == 1 and [w["code"] for w in out["warnings"] if w["code"] == "ERP_WBS_DELETE"] == ["ERP_WBS_DELETE"]


def test_register_module_called_and_rejection_surfaces(db, make_user, monkeypatch):
    """# 02 7.1 모듈 행을 저장하면 05 register_module, 호기가 없으면 거부된다. 모듈에서 다른 유형으로 바뀌면 release_module."""
    pm = make_user("edpm12")
    calls = []
    patch(monkeypatch, "mf", register_module=lambda s, **kw: calls.append(("reg", kw["task_name"], kw["unit_seq"])) or {"ok": True},
          release_module=lambda s, task_key: calls.append(("rel", task_key)), list_units=lambda s, pjt_seq: [{"unit_seq": 1, "unit_order": 1}, {"unit_seq": 2, "unit_order": 2}])
    with db() as s:
        p, r = edit_project(s, "TST-ED12", pm)
        rows = [srow(s, "제작"), {"ref": "m", "parent": "제작", "task_type": "모듈", "task_name": "[1호기] 고압 모듈", "unit_seq": 1}]
        _save(s, p, rows)
        assert calls == [("reg", "[1호기] 고압 모듈", 1)]
        mod = by_name(s, p.pjt_seq)["[1호기] 고압 모듈"]
        rows = _rows(s, p)
        _row(rows, s, p, "[1호기] 고압 모듈").update(task_type="TASK", plan_from=D(2027, 1, 1), plan_to=D(2027, 1, 2))
        _save(s, p, rows)
        assert ("rel", mod.task_key) in calls
        patch(monkeypatch, "mf", register_module=lambda s, **kw: {"ok": False, "reason": "unit_required", "message": "모듈 작업에는 호기를 지정해야 합니다"})
        rows = _rows(s, p)
        _row(rows, s, p, "[1호기] 고압 모듈").update(task_type="모듈", unit_seq=2)
        with pytest.raises(Invalid) as e:
            _save(s, p, rows)
        assert "호기" in str(e.value)


def test_assignees_rules_and_plan_mh(db, make_user):
    """# 02 02-05 규칙 3 담당 후보 = 활성 멤버, 조회뿐인 사람 제외. 대표는 한 명. # 02 7.17 저장 때 plan_mh를 다시 쓴다."""
    pm, viewer, worker, gone = make_user("edpm13"), make_user("edview13"), make_user("edwork13"), make_user("edgone13")
    with db() as s:
        p, r = edit_project(s, "TST-ED13", pm)
        team(s, p.pjt_seq, viewer, "조회")
        team(s, p.pjt_seq, worker, "팀원")
        team(s, p.pjt_seq, gone, "팀원", join_to=D(2020, 1, 1))
        base = [srow(s, "제작")]
        for who in (viewer, gone, 999999):
            with pytest.raises(Invalid) as e:
                _save(s, p, base + [trow("a", "가", "제작", D(2027, 1, 4), D(2027, 1, 10), assignees=[{"user_seq": who}])])
            assert any("활성 멤버" in x.message for x in e.value.errors)
        with pytest.raises(Invalid):  # 대표가 둘
            _save(s, p, base + [trow("a", "가", "제작", D(2027, 1, 4), D(2027, 1, 10),
                                     assignees=[{"user_seq": worker, "is_main": True}, {"user_seq": pm, "is_main": True}])])
        _save(s, p, base + [trow("a", "가", "제작", D(2027, 1, 4), D(2027, 1, 10),   # 월~일, 평일 5
                                 assignees=[{"user_seq": worker, "unit_pct": 100}, {"user_seq": pm, "unit_pct": 50}])])
        t = by_name(s, p.pjt_seq)["가"]
        a = {x.user_seq: x for x in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq == t.task_seq))}
        assert a[worker].is_main is True and a[pm].is_main is False  # 아무도 대표가 아니면 첫 사람이 대표
        assert t.plan_mh == 60 and r.plan_mh == 60  # (1.0 + 0.5) × 8 × 5
        h = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq, PjHistory.item_name == "담당자")).one()
        assert h.before_val is None and "(100%)" in h.after_val


def test_summary_row_values_are_server_computed_and_actuals_guard(db, make_user):
    """# 02 7.3 요약 행의 날짜는 서버가 계산한다(보낸 값은 버린다). 실적이 있는 작업 아래에는 하위 작업을 넣을 수 없다."""
    pm = make_user("edpm14")
    with db() as s:
        p, r = edit_project(s, "TST-ED14", pm)
        rows = [srow(s, "제작", plan_from=D(2000, 1, 1), plan_to=D(2000, 1, 2)), trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 10))]
        _save(s, p, rows)
        stage = s.scalars(select(WbTask).where(WbTask.parent_seq == r.task_seq)).one()
        assert (stage.plan_from, stage.plan_to) == (D(2027, 1, 1), D(2027, 1, 10))
        a = by_name(s, p.pjt_seq)["가"]
        a.act_from = D(2027, 1, 2)
        rows = _rows(s, p) + [trow("sub", "하위", a.task_key, D(2027, 1, 3), D(2027, 1, 4))]
        with pytest.raises(Invalid) as e:
            _save(s, p, rows)
        assert any("실적이 있는 작업 아래" in x.message for x in e.value.errors)
        a.act_from = None
        _save(s, p, rows)
        s.refresh(a)
        assert a.is_leaf is False and a.plan_from == D(2027, 1, 3) and a.plan_to == D(2027, 1, 4) and a.weight_days == 2  # 요약이 된 행은 하위에서 계산


def test_history_items_for_work_edits(db, make_user):
    """# 02 7.15 작업 히스토리: 행 추가·삭제, 작업명, 계획시작·계획완료·기간, 선행작업, 담당자, 승인자, 작업종류. 같은 저장은 같은 묶음 번호, 요약 행의 재계산은 남기지 않는다."""
    pm, boss = make_user("edpm15"), make_user("edboss15")
    with db() as s:
        p, r = edit_project(s, "TST-ED15", pm)
        team(s, p.pjt_seq, boss, "팀원")
        first = _save(s, p, [srow(s, "제작"), trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 10)), trow("b", "나", "제작", D(2027, 2, 1), D(2027, 2, 3))])
        rows1 = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq).order_by(PjHistory.hist_seq)).all()
        assert [h.item_name for h in rows1] == ["행 추가"] * 3 and {h.batch_no for h in rows1} == {first["batch_no"]}
        assert all(h.snap_seq == first["snap_seq"] and h.by_user_seq == pm for h in rows1)
        t = by_name(s, p.pjt_seq)
        stage = s.scalars(select(WbTask).where(WbTask.parent_seq == r.task_seq)).one()
        rows = _rows(s, p)
        _row(rows, s, p, "가").update(task_name="가 수정", plan_to=D(2027, 1, 15), task_flag="주요", approver_user_seq=boss)
        second = _save(s, p, rows, [{"pred": t["가"].task_key, "succ": t["나"].task_key, "lag_days": 3}])
        assert second["batch_no"] == first["batch_no"] + 1
        lines = s.scalars(select(PjHistory).where(PjHistory.batch_no == second["batch_no"], PjHistory.pjt_seq == p.pjt_seq)).all()
        mine = {(h.item_name, h.before_val, h.after_val) for h in lines}
        assert ("작업명", "가", "가 수정") in mine and ("계획완료", "2027-01-10", "2027-01-15") in mine and ("기간", "10", "15") in mine
        assert ("작업종류", None, "주요") in mine and ("선행작업", None, f"{t['가'].disp_id}+3") in mine
        assert any(i == "승인자" and a == "edboss15님" for i, _, a in mine)
        assert not any(i == "계획시작" for i, _, _ in mine)  # 후속(나)은 여유가 있어 안 움직인다
        assert not any(h.task_key == stage.task_key for h in lines)  # 요약 행(STAGE)은 남기지 않는다


def test_pl_scope_enforced(db, make_user):
    """# 02 8.2 PL은 맡긴 범위(pj_pl_scope의 행과 하위)만 고친다. STAGE 추가·삭제, 승인자 칸은 PM만. PM도 PL도 아니면 편집할 수 없다."""
    pm, pl, member = make_user("edpm16"), make_user("edpl16"), make_user("edmem16")
    with db() as s:
        p, r = edit_project(s, "TST-ED16", pm)
        _save(s, p, [srow(s, "제작"), srow(s, "설계"), trow("a", "내 범위", "제작", D(2027, 1, 1), D(2027, 1, 5)),
                     trow("b", "남의 범위", "설계", D(2027, 1, 1), D(2027, 1, 5))])
        m = team(s, p.pjt_seq, pl, "팀원", "PL")
        team(s, p.pjt_seq, member, "팀원")
        t = by_name(s, p.pjt_seq)
        mine, other = s.get(WbTask, t["내 범위"].parent_seq), s.get(WbTask, t["남의 범위"].parent_seq)
        s.add(PjPlScope(team_seq=m.team_seq, task_seq=mine.task_seq))
        s.flush()
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm)
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=pl, session_id="W1")

        def full(a=None, b=None, extra=()):
            rows = _rows(s, p)
            if a:
                _row(rows, s, p, "내 범위").update(a)
            if b:
                _row(rows, s, p, "남의 범위").update(b)
            return rows + list(extra)

        ok = _save(s, p, full(a={"task_name": "내 범위 수정"}), None, user=pl)
        assert ok["updated"] == 1 and s.get(WbTask, t["내 범위"].task_seq).task_name == "내 범위 수정"
        t = {**t, "내 범위": t["내 범위"]}
        names_after = by_name(s, p.pjt_seq)
        assert "내 범위 수정" in names_after
        with pytest.raises(Forbidden):
            _save(s, p, full(b={"task_name": "남의 것 고침"}), None, user=pl)
        with pytest.raises(Forbidden):
            _save(s, p, full(a={"approver_user_seq": pm}), None, user=pl)
        with pytest.raises(Forbidden):
            _save(s, p, full(extra=[srow(s, "조달")]), None, user=pl)
        with pytest.raises(Forbidden):  # 범위 밖에 새 작업
            _save(s, p, full(extra=[trow("n", "새", other.task_key)]), None, user=pl)
        _save(s, p, full(extra=[trow("n", "새", mine.task_key)]), None, user=pl)  # 범위 안
        with pytest.raises(Forbidden):  # 범위 밖 STAGE 삭제
            _save(s, p, [x for x in _rows(s, p) if x["task_key"] not in {other.task_key, t["남의 범위"].task_key}], None, user=pl)
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pl)  # 일반 팀원은 편집할 수 없다
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=member, session_id="W1")
        with pytest.raises(Forbidden):
            _save(s, p, full(), None, user=member)


def test_save_runs_followups_in_design_order(db, make_user, monkeypatch):
    """# 02 5.3 규칙 9 저장 순서: recalc_forecast → 스냅샷·히스토리 → 04 gate_sync → 03 wk_rejudge → 05 on_tasks_deleted."""
    pm = make_user("edpm17")
    order = []
    patch(monkeypatch, "gr", gate_sync=lambda s, pjt_seq: order.append("gate_sync") or {"created": 1, "warnings": ["STAGE 제작에 게이트 작업(Key)이 없습니다"]})
    patch(monkeypatch, "wk", wk_rejudge=lambda s, pjt_seq: order.append("rejudge") or {"task_rows": 3})
    patch(monkeypatch, "mf", on_tasks_deleted=lambda s, task_keys: order.append("deleted"), list_units=lambda s, pjt_seq: [])
    from pms.modules.pj import schedule

    orig = schedule.recalc_forecast
    monkeypatch.setattr(schedule, "recalc_forecast", lambda *a, **kw: order.append("forecast") or orig(*a, **kw))
    with db() as s:
        p, r = edit_project(s, "TST-ED17", pm)
        out = _save(s, p, _basic(s))
        assert order == ["forecast", "gate_sync", "rejudge"]
        assert out["gate"]["created"] == 1 and out["rejudge"] == {"task_rows": 3}
        assert {"code": "GATE", "message": "STAGE 제작에 게이트 작업(Key)이 없습니다"} in out["warnings"]
        order.clear()
        t = by_name(s, p.pjt_seq)
        _save(s, p, [x for x in _rows(s, p) if x["task_key"] != t["가"].task_key])
        assert order == ["forecast", "gate_sync", "rejudge", "deleted"]


def test_perm_6_refs_must_belong_to_the_project(db, make_user, make_dept, monkeypatch):
    """# 권한 점검 6: 저장하는 행의 호기·승인자·산출물 종류·담당 부서가 그 프로젝트의(또는 전역 기준의) 것이어야 한다. 값이 **바뀐** 행만 본다."""
    from pms.modules.gr.models import DvKind
    from pms.modules.sy.models import SyDept

    pm, boss, outsider, viewer = make_user("edpm61"), make_user("edboss61"), make_user("edout61"), make_user("edview61")
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq: [{"unit_seq": 7001, "unit_order": 1}], register_module=lambda s, **kw: {"ok": True})
    dept = make_dept("PM61", "점검부서")
    with db() as s:
        p, r = edit_project(s, "TST-ED61", pm)
        team(s, p.pjt_seq, boss, "팀원")
        team(s, p.pjt_seq, viewer, "조회")
        kind = s.scalars(select(DvKind.kind_seq)).first()
        assert s.get(SyDept, dept) is not None and kind is not None

        def bad(extra, field):
            with pytest.raises(Invalid) as e:
                _save(s, p, [srow(s, "제작"), trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 5), **extra)])
            assert [x.field for x in e.value.errors] == [field]

        bad({"approver_user_seq": outsider}, "approver_user_seq")  # 팀이 아닌 사람
        bad({"approver_user_seq": viewer}, "approver_user_seq")  # 역할이 조회뿐인 사람
        bad({"unit_seq": 999999}, "unit_seq")  # 다른 프로젝트의(없는) 호기
        bad({"deliv_kind_seq": 999999}, "deliv_kind_seq")
        bad({"dept_seq": 999999}, "dept_seq")
        # 정상 요청
        ok = _save(s, p, [srow(s, "제작"), trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 5), approver_user_seq=boss, unit_seq=7001,
                                              deliv_kind_seq=kind, dept_seq=dept)])
        assert ok["added"] == 2
        # 값이 안 바뀌면 예전 값은 그대로 통과(팀에서 빠진 승인자·없어진 호기가 남아 있어도 저장은 막히지 않는다)
        monkeypatch.undo()
        patch(monkeypatch, "mf", list_units=lambda s, pjt_seq: [], register_module=lambda s, **kw: {"ok": True})
        t = by_name(s, p.pjt_seq)["가"]
        t.approver_user_seq, t.unit_seq = outsider, 7001
        s.flush()
        rows = _rows(s, p)
        _row(rows, s, p, "가").update(memo="메모만 고침")
        assert _save(s, p, rows)["updated"] == 1
