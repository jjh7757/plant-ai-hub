"""02-06 작업(WBS·간트) (02 5.3절, 7.12·7.13·8.2절): custom 화면의 정의·조회 자료·저장·잠금·액션·Jump·권한."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.pj.models import PjHistory, PjPlScope, PjProject, WbDep, WbTask

from .pjkit import assign, dep, mk, patch
from .screenkit import join, mkproj, query, url

P = "02-06"
D = date


def act(c, action, pjt, params=None, rows=None):
    body = {"key": {"pjt_seq": pjt}, "params": params or {}}
    if rows is not None:
        body["rows"] = rows
    return c.post(url(P, f"actions/{action}"), json=body)


def save(c, pjt, tasks, deps=None, sid="W1"):
    sheets = {"tasks": tasks}
    if deps is not None:
        sheets["deps"] = deps
    return c.post(url(P, "save"), json={"head": {"pjt_seq": pjt, "session_id": sid}, "sheets": sheets})


def tq(c, pjt, **cond):
    r = query(c, P, {"pjt_seq": pjt, **cond})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def w(db, make_user):
    pm = make_user("w6pm", ["PM"], name="김도윤")
    pl = make_user("w6pl", ["GENERAL"], name="이엘")
    mem = make_user("w6mem", ["GENERAL"], name="팀원이")
    other = make_user("w6oth", ["PM"], name="다른PM")
    outsider = make_user("w6out", ["GENERAL"])
    partner = make_user("w6par", ["PARTNER"], kind="협력업체", name="협력사")
    with db() as s:
        p = mkproj(s, "TS6W-001", pm=pm)
        root_t = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        st = mk(s, p.pjt_seq, None, root_t, typ="STAGE", stage="설계")
        a = mk(s, p.pjt_seq, "열정산", st, frm=D(2027, 3, 2), to=D(2027, 3, 11))
        b = mk(s, p.pjt_seq, "강도계산", st, frm=D(2027, 3, 12), to=D(2027, 3, 20), flag="주요")
        st2 = mk(s, p.pjt_seq, None, root_t, typ="STAGE", stage="조달")
        c2 = mk(s, p.pjt_seq, "발주", st2, frm=D(2027, 3, 21), to=D(2027, 3, 25), flag="Key")
        dep(s, a, b)
        mm = join(s, p, mem, "팀원")
        pl_m = join(s, p, pl, "PL")
        s.add(PjPlScope(team_seq=pl_m.team_seq, task_seq=st2.task_seq))
        join(s, p, partner, "협력업체")
        assign(s, a, mem)
        from pms.modules.pj.wbs import recalc_summary, renumber

        renumber(s, p.pjt_seq)
        recalc_summary(s, pjt_seq=p.pjt_seq)
        s.flush()
        return {"pjt": p.pjt_seq, "pm": pm, "pl": pl, "mem": mem, "other": other, "out": outsider, "partner": partner,
                "st": st.task_key, "a": a.task_key, "b": b.task_key, "st2": st2.task_key, "c2": c2.task_key,
                "a_seq": a.task_seq, "st2_seq": st2.task_seq}


def full_rows(c, pjt):
    """query한 표를 save가 받는 전체 행으로(PROJECT 행 제외)."""
    rows = tq(c, pjt)["sheets"]["tasks"]["rows"]
    out = []
    for r in rows[1:]:
        row = {"task_key": r["task_key"], "parent": r["parent_key"] if r["depth"] > 1 else None, "task_type_cd": r["task_type_cd"]}
        if r["task_type"] == "STAGE":
            row["stage_seq"] = r["stage_seq"]
        out.append(row)
    return out


def test_def_is_custom_with_5_3_columns_actions_and_jumps(login_as, w):
    """# 02 5.3 표의 열 순서·이름, kind=custom·component, 툴바 액션·Jump."""
    c = login_as("w6pm")
    d = c.get(url(P, "def")).json()["def"]
    assert d["kind"] == "custom" and d["component"] == "PmsWbsGantt" and d["menu_cd"] == "PIN04"
    cols = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols == ["ID", "작업순서", "작업명", "모듈 완료", "작업유형", "작업종류", "상태", "작업상태", "기간", "계획시작", "계획완료", "실적시작", "실적완료", "완료율", "선행작업",
                    "담당자", "예상시작", "예상완료", "여유", "계획공수", "종류", "호기", "담당 부서", "승인자", "산출물", "게이트", "마일스톤"]
    assert {a["id"] for a in d["actions"]} >= {"lock_acquire", "lock_heartbeat", "lock_release", "lock_force", "save_wbs", "check_delete", "set_auto_schedule",
                                               "forecast_to_plan", "cancel_catchup"}
    assert {j["id"] for j in d["jumps"]} >= {"open_detail", "to_compare"}
    assert [s["id"] for s in d["sheets"]] == ["tasks", "deps"]


def test_query_head_rows_deps_and_read_only_banner(login_as, w):
    """# 02 5.3 표 위 표시(읽기 전용 문구)·PROJECT 행 첫 줄·ID 깊이 우선·선행작업 글·역할."""
    c = login_as("w6pm")
    j = tq(c, w["pjt"])
    h = j["head"]
    assert h["banner"] == "읽기 전용 — 편집하려면 [편집]" and h["lock"]["state"] == "free"
    assert h["role"]["is_pm"] and h["role"]["can_edit"] and h["role"]["can_baseline"] and h["task_count"] == 5
    assert h["empty_wbs"] is False and h["can_make_from_template"] is False and h["has_initial"] is False
    rows = j["sheets"]["tasks"]["rows"]
    assert [r["disp_id"] for r in rows] == [1, 2, 3, 4, 5, 6] and rows[0]["parent_key"] is None
    names = [r["task_name"] for r in rows]
    assert names[2:4] == ["열정산", "강도계산"] and rows[2]["assignee_text"] and rows[4]["wbs_no"] == "2"
    b = next(r for r in rows if r["task_name"] == "강도계산")
    assert b["pred_text"] == "3" and b["in_scope"] is True and rows[0]["in_scope"] is False
    deps = j["sheets"]["deps"]["rows"]
    assert deps == [{"pred": w["a"], "succ": w["b"], "dep_type": "FS", "lag_days": 0, "pred_disp_id": 3, "succ_disp_id": 4}]
    assert {s["stage_name"] for s in h["options"]["stages"]} >= {"설계", "조달"} and [m["user_name"] for m in h["options"]["team"]]


def test_filters_mark_hit_rows_and_keep_all_rows(login_as, w):
    """# 02 5.3 보기 필터·WBS 필터: 행을 빼지 않고 `hit`로 표시(맞는 행의 상위도 hit)."""
    c = login_as("w6pm")

    with_view = tq(c, w["pjt"], view_cd=_view("주요·Key"))
    rows = with_view["sheets"]["tasks"]["rows"]
    assert len(rows) == 6
    hit = {r["task_name"]: r["hit"] for r in rows if r["task_name"]}
    assert hit["강도계산"] is True and hit["발주"] is True and hit["열정산"] is False
    mine = tq(login_as("w6mem"), w["pjt"], view_cd=_view("내 작업"))["sheets"]["tasks"]["rows"]
    assert {r["task_name"] for r in mine if r["hit"] and r["is_work_leaf"]} == {"열정산"}  # 상위(설계 STAGE·PROJECT)는 트리를 보이려고 함께 hit
    allrows = tq(c, w["pjt"])["sheets"]["tasks"]["rows"]
    assert all(r["hit"] for r in allrows)
    task_type = tq(c, w["pjt"], task_type_cd=_type("STAGE"))["sheets"]["tasks"]["rows"]
    assert {r["task_seq"] for r in task_type if r["hit"] and r["task_type"] == "STAGE"} and not next(r for r in task_type if r["task_name"] == "열정산")["hit"]


def _view(name):
    from plant_common import codes

    return codes.code("2016", name)


def _type(name):
    from plant_common import codes

    return codes.code("2004", name)


def test_columns_from_other_modules_module_gate_deliv(login_as, db, w, monkeypatch):
    """# 02 5.3 모듈 행 `n/m`(05)·게이트 표시(04)·산출물 O/X(04), 승인자 `게이트 심사`."""
    with db() as s:
        p = s.get(PjProject, w["pjt"])
        root_t = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        st = s.scalars(select(WbTask).where(WbTask.task_key == w["st2"])).one()
        mod = mk(s, p.pjt_seq, "고압 모듈", st, typ="모듈", unit_seq=None)
        mod_key = mod.task_key
        seq_c2 = s.scalars(select(WbTask.task_seq).where(WbTask.task_key == w["c2"])).one()
        seq_st2 = st.task_seq
    patch(monkeypatch, "mf", module_counts=lambda s, task_key=None, **kw: {"text": "3/5"} if task_key == mod_key else {"text": "—"})
    patch(monkeypatch, "gr", gate_of_task=lambda s, task_seq=None, pjt_seq=None: {"pjt_seq": pjt_seq, "gates": [
        {"gate_code": "GR3", "gate_name": "조달 점검", "status_name": "대기", "stage_task_seq": seq_st2, "gate_task_seq": seq_c2, "plan_to": D(2027, 3, 25)}]},
          deliv_required_check=lambda s, task_seqs: {w["a_seq"]: {"is_required": True, "kind_name": "열정산서", "registered": True}})
    c = login_as("w6pm")
    j = tq(c, w["pjt"])
    rows = {r["task_key"]: r for r in j["sheets"]["tasks"]["rows"]}
    assert rows[mod_key]["module_text"] == "3/5"
    assert rows[w["st2"]]["gate_text"] == "GR3 조달 점검" and rows[w["c2"]]["is_gate_task"] and rows[w["c2"]]["approver_text"] == "게이트 심사 (PMO)"
    assert rows[w["a"]]["deliv_text"] == "열정산서 O" and rows[w["b"]]["approver_text"] == "=== PM ==="
    assert j["head"]["gate_markers"][0]["gate_code"] == "GR3"


def test_lock_flow_409_other_user_and_other_window(login_as, w):
    """# 02 7.13: 잠금 잡기, 남이 쥐면 409 locked(누가·언제), 같은 사람 다른 창 409 other_window → take_over, 놓기."""
    c = login_as("w6pm")
    r = act(c, "lock_acquire", w["pjt"], {"session_id": "W1"})
    assert r.status_code == 200 and r.json()["result"]["ok"]
    h = tq(c, w["pjt"])["head"]
    assert h["lock"]["state"] == "mine" and h["banner"].startswith("프로젝트 편집 시작시간 :")
    r = act(c, "lock_acquire", w["pjt"], {"session_id": "W2"})
    assert r.status_code == 409 and r.json()["code"] == "other_window"
    r = act(c, "lock_acquire", w["pjt"], {"session_id": "W2", "take_over": True})
    assert r.status_code == 200 and r.json()["result"]["took_over"] is True
    assert act(c, "lock_heartbeat", w["pjt"], {"session_id": "W1"}).json()["result"] == {"ok": False, "error": "lost"}
    assert act(c, "lock_heartbeat", w["pjt"], {"session_id": "W2"}).json()["result"]["ok"] is True
    # 남이 쥔 잠금
    o = login_as("w6oth")
    from pms.modules.pj.models import PjTeam  # 다른 PM도 같은 프로젝트의 PM이어야 편집 권한이 있다
    r = act(o, "lock_acquire", w["pjt"], {"session_id": "X"})
    assert r.status_code == 403  # 이 프로젝트의 팀이 아니다
    h = tq(c, w["pjt"])["head"]
    assert act(c, "lock_release", w["pjt"], {"session_id": "W2"}).json()["result"]["released"] is True
    assert tq(c, w["pjt"])["head"]["lock"]["state"] == "free"


def test_other_user_holding_lock_blocks_acquire_and_shows_name(login_as, db, w):
    """# 02 5.3 `(이름)님이 (일시)부터 편집 중입니다`, 409 locked + locked_name."""
    with db() as s:
        p = s.get(PjProject, w["pjt"])
        join(s, p, w["other"], "PM")
    pm, o = login_as("w6pm"), login_as("w6oth")
    assert act(o, "lock_acquire", w["pjt"], {"session_id": "X"}).status_code == 200
    r = act(pm, "lock_acquire", w["pjt"], {"session_id": "W1"})
    assert r.status_code == 409 and r.json()["code"] == "locked" and r.json()["locked_name"] == "다른PM"
    h = tq(pm, w["pjt"])["head"]
    assert h["lock"]["state"] == "other" and "님이" in h["banner"] and h["banner"].endswith("부터 편집 중입니다")
    # 편집하지 않은 사람의 저장은 409 lock_lost
    assert save(pm, w["pjt"], full_rows(pm, w["pjt"])).status_code == 409
    # PM은 잠금 해제로 풀 수 있다(PJ-LOCK-FORCED 알림, 히스토리 잠금)
    r = act(pm, "lock_force", w["pjt"])
    assert r.status_code == 200 and r.json()["result"]["released"] is True and r.json()["result"]["holder"] == w["other"]
    with db() as s:
        assert s.scalars(select(PjHistory).where(PjHistory.pjt_seq == w["pjt"], PjHistory.item_name == "강제 해제")).first() is not None


def test_force_unlock_denied_for_member(login_as, w):
    """# 02 7.13: 잠금 해제는 PM·SYSADMIN만(403)."""
    pm, mem = login_as("w6pm"), login_as("w6mem")
    act(pm, "lock_acquire", w["pjt"], {"session_id": "W1"})
    assert act(mem, "lock_force", w["pjt"]).status_code == 403


def test_save_without_lock_409_and_with_lock_saves_snapshot_and_history(login_as, db, w):
    """# 02 5.3 규칙 1·9: 잠금 없이 저장 409 lock_required, 잠금이 있으면 저장(스냅샷·히스토리), 새 행·선행관계·삭제."""
    c = login_as("w6pm")
    rows = full_rows(c, w["pjt"])
    r = save(c, w["pjt"], rows)
    assert r.status_code == 409 and r.json()["code"] == "lock_required"
    assert act(c, "lock_acquire", w["pjt"], {"session_id": "W1"}).status_code == 200
    rows = full_rows(c, w["pjt"])
    a = next(x for x in rows if x["task_key"] == w["a"])
    a.update(task_name="열정산 수정", plan_from="2027-03-03", plan_to="2027-03-12")
    rows.insert(3, {"ref": "n1", "parent": w["st"], "task_type_cd": _type("TASK"), "task_name": "새 작업", "plan_from": "2027-03-21", "plan_to": "2027-03-23"})
    r = save(c, w["pjt"], rows, deps=[{"pred": w["a"], "succ": w["b"], "dep_type": "FS", "lag_days": 1}, {"pred": w["b"], "succ": "n1"}])
    assert r.status_code == 200, r.text
    assert "추가 1" in r.json()["message"]
    j = tq(c, w["pjt"])
    names = [x["task_name"] for x in j["sheets"]["tasks"]["rows"] if x["task_name"]]
    assert "열정산 수정" in names and "새 작업" in names
    assert len(j["sheets"]["deps"]["rows"]) == 2
    with db() as s:
        assert s.scalars(select(PjHistory).where(PjHistory.pjt_seq == w["pjt"], PjHistory.item_name == "작업명")).first() is not None
    # 저장 결과 전체는 액션으로
    rows = full_rows(c, w["pjt"])
    r = act(c, "save_wbs", w["pjt"], {"session_id": "W1"}, rows=rows)
    assert r.status_code == 200 and r.json()["result"]["ok"] and "id_map" in r.json()["result"]
    # 행을 빼면 삭제(다른 문서가 걸리지 않았다)
    rows = [x for x in rows if x["task_key"] != w["a"] and x.get("task_name") != "새 작업"]
    rows = [x for x in rows if x["task_key"] != w["a"]]
    r = save(c, w["pjt"], rows)
    assert r.status_code == 200, r.text


def test_save_422_blocks_are_remapped_to_tasks_and_deps(login_as, w):
    """# 02 7.1·7.4: 계층 위반은 block `tasks`·행 번호는 요청의 순서, 순환은 422 cycle_ids."""
    c = login_as("w6pm")
    act(c, "lock_acquire", w["pjt"], {"session_id": "W1"})
    rows = full_rows(c, w["pjt"])
    # STAGE 아래 STAGE
    rows[1]["parent"] = w["st"]
    rows[1]["task_type_cd"] = _type("STAGE")
    rows[1]["stage_seq"] = rows[0]["stage_seq"]
    r = save(c, w["pjt"], rows)
    assert r.status_code == 422
    errs = r.json()["errors"]
    assert all(e["block"] == "tasks" for e in errs) and errs[0]["row"] == 1
    rows = full_rows(c, w["pjt"])
    r = save(c, w["pjt"], rows, deps=[{"pred": w["a"], "succ": w["b"]}, {"pred": w["b"], "succ": w["a"]}])
    assert r.status_code == 422 and r.json()["cycle_ids"]


def test_pl_scope_and_partner_and_member_cannot_edit(login_as, w):
    """# 02 8.2: PL은 맡긴 범위만(밖은 403), 일반 팀원·협력업체는 편집 못 함(403), 팀이 아니면 403."""
    pl = login_as("w6pl")
    assert act(pl, "lock_acquire", w["pjt"], {"session_id": "P1"}).status_code == 200
    h = tq(pl, w["pjt"])
    assert h["head"]["role"]["is_pl"] and h["head"]["role"]["scope_task_seqs"] == sorted({w["st2_seq"], next(r["task_seq"] for r in h["sheets"]["tasks"]["rows"] if r["task_key"] == w["c2"])})
    flags = {r["task_key"]: r["in_scope"] for r in h["sheets"]["tasks"]["rows"]}
    assert flags[w["c2"]] and flags[w["st2"]] and not flags[w["a"]]
    rows = full_rows(pl, w["pjt"])
    next(x for x in rows if x["task_key"] == w["a"])["task_name"] = "범위 밖 수정"
    assert save(pl, w["pjt"], rows, sid="P1").status_code == 403
    rows = full_rows(pl, w["pjt"])
    next(x for x in rows if x["task_key"] == w["c2"])["task_name"] = "범위 안 수정"
    assert save(pl, w["pjt"], rows, sid="P1").status_code == 200
    for who in ("w6mem", "w6par", "w6out"):
        c = login_as(who)
        assert act(c, "lock_acquire", w["pjt"], {"session_id": "Z"}).status_code == 403, who
    # 협력업체는 조회는 된다(작업 화면)
    assert query(login_as("w6par"), P, {"pjt_seq": w["pjt"]}).status_code == 200
    assert query(login_as("w6out"), P, {"pjt_seq": w["pjt"]}).status_code == 403


def test_check_delete_counts_by_document(login_as, w, monkeypatch):
    """# 02 7.12 삭제 버튼의 점검: 03·04·05 걸린 건수가 문서별로(실적 승인 요청 2건(03), 이슈 1건(04), NCR 1건(05))."""
    seq = w["a_seq"]
    patch(monkeypatch, "wk", wk_count_refs=lambda s, task_seqs: {t: {"req_cnt": 2 if t == seq else 0, "overrun_cnt": 0, "catchup_cnt": 0, "total": 0} for t in task_seqs})
    patch(monkeypatch, "gr", ref_count_by_task=lambda s, task_seqs: {t: {"issue_count": 1 if t == seq else 0, "risk_count": 0, "doc_count": 0, "check_count": 0,
                                                                         "gate_count": 0, "total": 0} for t in task_seqs})
    patch(monkeypatch, "mf", count_refs=lambda s, task_keys=None, task_seqs=None: {k: {"removable": False, "ncr_cnt": 1, "insp_cnt": 0} for k in (task_keys or [])})
    c = login_as("w6pm")
    r = act(c, "check_delete", w["pjt"], rows=[{"task_key": w["a"]}])
    assert r.status_code == 200
    res = r.json()["result"]
    assert res["ok"] is False and res["blocked"][0]["text"] == "실적 승인 요청 2건(03), 이슈 1건(04), NCR 1건(05)"
    assert act(c, "check_delete", w["pjt"], rows=[]).status_code == 422
    # 저장 때 다시 센다(409 delete_blocked)
    act(c, "lock_acquire", w["pjt"], {"session_id": "W1"})
    rows = [x for x in full_rows(c, w["pjt"]) if x["task_key"] != w["a"]]
    r = save(c, w["pjt"], rows)
    assert r.status_code == 409 and r.json()["code"] == "delete_blocked" and r.json()["blocked"]


def test_set_auto_schedule_pm_only_and_history(login_as, db, w):
    """# 02 5.3 자동일정 켜기·끄기: PM만, 히스토리 `프로젝트 정보`."""
    c = login_as("w6pm")
    r = act(c, "set_auto_schedule", w["pjt"], {"on": False})
    assert r.status_code == 200 and r.json()["result"]["auto_schedule_yn"] is False
    assert tq(c, w["pjt"])["head"]["auto_schedule_yn"] is False
    with db() as s:
        assert s.get(PjProject, w["pjt"]).auto_schedule_yn is False
        assert s.scalars(select(PjHistory).where(PjHistory.pjt_seq == w["pjt"], PjHistory.item_name == "자동일정")).first().after_val == "미사용"
    assert act(login_as("w6pl"), "set_auto_schedule", w["pjt"], {"on": True}).status_code == 403


def test_forecast_to_plan_returns_draft_rows_without_saving(login_as, db, w):
    """# 02 7.5 [예상일정 반영]: 시작 전은 계획시작·완료, 진행 중은 계획완료만. 저장하지 않는다. 편집 중에만(409), PM만."""
    c = login_as("w6pm")
    assert act(c, "forecast_to_plan", w["pjt"]).status_code == 409
    act(c, "lock_acquire", w["pjt"], {"session_id": "W1"})
    with db() as s:
        a = s.scalars(select(WbTask).where(WbTask.task_key == w["a"])).one()
        b = s.scalars(select(WbTask).where(WbTask.task_key == w["b"])).one()
        a.fc_from, a.fc_to, a.act_from = D(2027, 3, 2), D(2027, 3, 20), D(2027, 3, 2)  # 진행 중, 늦어짐
        b.fc_from, b.fc_to = D(2027, 3, 21), D(2027, 3, 29)  # 시작 전
    r = act(c, "forecast_to_plan", w["pjt"], rows=[{"task_key": w["a"]}, {"task_key": w["b"]}])
    assert r.status_code == 200
    got = {x["task_key"]: x for x in r.json()["result"]["rows"]}
    assert got[w["a"]]["plan_from"] == "2027-03-02" and got[w["a"]]["plan_to"] == "2027-03-20"  # 계획완료만
    assert got[w["b"]]["plan_from"] == "2027-03-21" and got[w["b"]]["plan_to"] == "2027-03-29"
    with db() as s:
        assert s.scalars(select(WbTask.plan_to).where(WbTask.task_key == w["a"])).one() == D(2027, 3, 11)  # 저장 전
    assert act(login_as("w6pl"), "forecast_to_plan", w["pjt"]).status_code == 403


def test_catchup_banner_and_cancel_and_discard_on_release(login_as, db, w):
    """# 02 7.18: Catch-Up 연결 띠, [계획 변경안 취소], 저장하지 않고 [종료]하면 연결이 사라진다."""
    c = login_as("w6pm")
    with db() as s:
        s.get(PjProject, w["pjt"]).pending_catchup_seq = 1
    h = tq(c, w["pjt"])["head"]
    assert h["catchup"]["text"] == "Catch-Up Plan CU-001 반영 중 — 저장한 뒤 [변경계획]으로 기준선을 남기세요"
    assert act(c, "cancel_catchup", w["pjt"]).status_code == 200
    assert tq(c, w["pjt"])["head"]["catchup"] is None
    assert act(c, "cancel_catchup", w["pjt"]).status_code == 409
    with db() as s:
        s.get(PjProject, w["pjt"]).pending_catchup_seq = 2
    act(c, "lock_acquire", w["pjt"], {"session_id": "W1"})
    assert act(c, "lock_release", w["pjt"], {"session_id": "W1", "discard": False}).status_code == 200
    with db() as s:
        assert s.get(PjProject, w["pjt"]).pending_catchup_seq == 2  # 저장한 편집이면 남는다
        s.get(PjProject, w["pjt"]).pending_catchup_seq = 2
    act(c, "lock_acquire", w["pjt"], {"session_id": "W1"})
    act(c, "lock_release", w["pjt"], {"session_id": "W1", "discard": True})
    with db() as s:
        assert s.get(PjProject, w["pjt"]).pending_catchup_seq is None


def test_jumps_and_closed_project_blocks_edit(login_as, db, w):
    """# 02 5.3: Jump(02-07·02-08·02-09·02-10), 홀드·종료면 [편집] 409(project_closed), 02-08·09 Jump는 PM만."""
    c = login_as("w6pm")
    r = c.post(url(P, "jump/open_detail"), json={"rows": [{"task_seq": w["a_seq"]}]})
    assert r.json()["program_id"] == "02-07" and r.json()["key"]["task_key"] == w["a"] and r.json()["key"]["mode"] == "view"
    act(c, "lock_acquire", w["pjt"], {"session_id": "W1"})
    r = c.post(url(P, "jump/open_detail"), json={"rows": [{"task_seq": w["a_seq"]}]})
    assert r.json()["key"]["mode"] == "edit"
    act(c, "lock_release", w["pjt"], {"session_id": "W1"})
    assert c.post(url(P, "jump/to_template"), json={"rows": [{"pjt_seq": w["pjt"]}]}).json() == {"program_id": "02-08", "cond": {"pjt_seq": w["pjt"]}}
    assert c.post(url(P, "jump/to_baseline_change"), json={"rows": [{"pjt_seq": w["pjt"]}]}).json()["cond"] == {"pjt_seq": w["pjt"], "kind": "변경"}
    assert c.post(url(P, "jump/to_compare"), json={"rows": [{"pjt_seq": w["pjt"]}]}).json()["program_id"] == "02-10"
    assert login_as("w6pl").post(url(P, "jump/to_template"), json={"rows": [{"pjt_seq": w["pjt"]}]}).status_code == 403
    with db() as s:
        s.get(PjProject, w["pjt"]).mgmt_status_cd = code("2002", "홀드", session=s)
    h = tq(c, w["pjt"])["head"]
    assert h["is_closed"] and h["role"]["can_edit"] is False and h["edit_blocked_reason"]
    r = act(c, "lock_acquire", w["pjt"], {"session_id": "W1"})
    assert r.status_code == 409 and r.json()["code"] == "project_closed"


def test_empty_wbs_offers_template_and_excel_downloads(login_as, db, w):
    """# 02 5.3 PROJECT 행뿐이면 [템플릿에서 만들기]. 엑셀다운은 틀의 것(시트 tasks·deps)."""
    pm = login_as("w6pm")
    with db() as s:
        p2 = mkproj(s, "TS6W-002", pm=s.get(PjProject, w["pjt"]).pm_user_seq)
        p2_seq = p2.pjt_seq
    h = tq(pm, p2_seq)["head"]
    assert h["empty_wbs"] and h["can_make_from_template"] and h["task_count"] == 0
    r = pm.get(url(P, "excel"), params={"pjt_seq": w["pjt"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    from io import BytesIO

    from openpyxl import load_workbook

    wb = load_workbook(BytesIO(r.content))
    assert wb.sheetnames == ["머리", "작업", "선행관계"]
    assert [c.value for c in wb["작업"][1]][:3] == ["ID", "작업순서", "작업명"]
    assert wb["작업"].max_row == 7 and wb["선행관계"].max_row == 2


def test_perm_1_pl_cannot_change_deps_of_out_of_scope_tasks(login_as, db, w):
    """# 권한 점검 1: 맡긴 범위가 있는 PL은 후속 작업이 범위 밖인 선행관계를 더하거나 빼거나 바꿀 수 없다(02-06 deps 시트). 범위 안 후속은 된다."""
    pl = login_as("w6pl")
    assert act(pl, "lock_acquire", w["pjt"], {"session_id": "P1"}).status_code == 200
    keep = {"pred": w["a"], "succ": w["b"]}  # 기존 선행(후속 b는 범위 밖)
    rows = full_rows(pl, w["pjt"])
    assert save(pl, w["pjt"], rows, deps=[], sid="P1").status_code == 403  # 전체 삭제
    assert save(pl, w["pjt"], rows, deps=[{"pred": w["a"], "succ": w["c2"]}], sid="P1").status_code == 403  # 범위 밖 선행을 빼고 범위 안을 더함
    assert save(pl, w["pjt"], rows, deps=[{**keep, "lag_days": 3}], sid="P1").status_code == 403  # 지연 변경
    assert save(pl, w["pjt"], rows, deps=[keep, {"pred": w["c2"], "succ": w["b"]}], sid="P1").status_code == 403  # 범위 밖 후속을 더함
    # 정상: 기존 선행은 그대로 두고 범위 안 후속(c2)에 선행을 더한다
    r = save(pl, w["pjt"], rows, deps=[keep, {"pred": w["a"], "succ": w["c2"]}], sid="P1")
    assert r.status_code == 200, r.text
    with db() as s:
        keys = {(x.pred_task_seq, x.succ_task_seq) for x in s.scalars(select(WbDep).where(WbDep.pjt_seq == w["pjt"]))}
        assert len(keys) == 2
    # PM은 전체를 고칠 수 있다
    pm = login_as("w6pm")
    assert act(pl, "lock_release", w["pjt"], {"session_id": "P1"}).status_code == 200
    assert act(pm, "lock_acquire", w["pjt"], {"session_id": "W1"}).status_code == 200
    assert save(pm, w["pjt"], full_rows(pm, w["pjt"]), deps=[]).status_code == 200


def test_perm_5_sysadmin_cannot_force_unlock_a_project_it_cannot_see(login_as, db, make_user, w):
    """# 권한 점검 5 (01 8.6절 관리자도 업무 데이터는 범위대로): 볼 수 없는 프로젝트의 편집 잠금은 시스템 관리자도 못 푼다(403). 팀에 들면(볼 수 있으면) 푼다."""
    from pms.modules.pj.models import PjEditLock

    admin_seq = make_user("w6sys", ["SYSADMIN"], name="관리자")
    pm, sa = login_as("w6pm"), login_as("w6sys")
    assert act(pm, "lock_acquire", w["pjt"], {"session_id": "W1"}).status_code == 200
    assert act(sa, "lock_force", w["pjt"]).status_code == 403
    with db() as s:
        assert s.get(PjEditLock, w["pjt"]) is not None  # 잠금은 그대로
        join(s, s.get(PjProject, w["pjt"]), admin_seq, "조회")
    r = act(sa, "lock_force", w["pjt"])
    assert r.status_code == 200 and r.json()["result"]["released"] is True
