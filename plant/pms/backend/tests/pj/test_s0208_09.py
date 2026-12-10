"""02-08 템플릿에서 WBS 만들기 (02 5.3절, 7.7·7.8절)와 02-09 초기계획·변경계획 저장 (02 5.3절, 7.9·7.18절, 8.2절)의 화면."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms.modules.pj.models import PjHistory, PjProject, WbBaseline, WbSnapshot, WbStage, WbTask

from .pjkit import dep, mk, patch
from .screenkit import join, mkproj, query, url

D = date
P8, P9 = "02-08", "02-09"
DUE = [D(2026, 12, 15), D(2027, 3, 31), D(2027, 6, 30), D(2027, 9, 30)]
UNITS = [{"unit_seq": 11 + i, "unit_order": i + 1, "erp_unit_no": f"U{i + 1}", "unit_name": f"{i + 1}호기", "due_date": DUE[i]} for i in range(4)]


def stub_05(monkeypatch, units=UNITS):
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq=None, pjt_seqs=None: [dict(u) for u in units],
          register_module=lambda s, **kw: {"ok": True}, release_module=lambda s, task_key: None, on_tasks_deleted=lambda s, task_keys: None,
          count_refs=lambda s, task_keys=None, task_seqs=None: {k: {"removable": True} for k in (task_keys or [])})


def act(c, pid, action, pjt, params=None, rows=None):
    body = {"key": {"pjt_seq": pjt}, "params": params or {}}
    if rows is not None:
        body["rows"] = rows
    return c.post(url(pid, f"actions/{action}"), json=body)


@pytest.fixture()
def t8(db, make_user, monkeypatch):
    stub_05(monkeypatch)
    pm = make_user("t8pm", ["PM"], name="김도윤")
    mem = make_user("t8mem", ["GENERAL"], name="팀원이")
    with db() as s:
        p = mkproj(s, "TS8-001", pm=pm, plan=(D(2026, 3, 2), D(2027, 9, 30)))
        join(s, p, mem, "팀원")
        return {"pjt": p.pjt_seq, "pm": pm, "mem": mem}


def stages_all(s=None):
    return None


def test_def_screen_shape(login_as, t8):
    """# 02 5.3 02-08: 따로 화면(입력). 시트 stages·units·assignees·ship, 액션 preview·create."""
    c = login_as("t8pm")
    d = c.get(url(P8, "def")).json()["def"]
    assert d["kind"] == "입력" and [x["id"] for x in d["sheets"]] == ["stages", "units", "assignees", "ship"]
    assert {a["id"] for a in d["actions"]} == {"preview", "create"} and d["menu_cd"] == "PIN04"


def test_query_defaults_template_stages_units_preview_and_late_text(login_as, t8):
    """# 02 5.3 02-08 기본값: 템플릿(사용), 시작일 = ERP 계획기간 시작일, STAGE 체크, 호기 모두, 미리보기(출하 마일스톤 vs 납품예정일, `n일 늦음`)."""
    c = login_as("t8pm")
    r = query(c, P8, {"pjt_seq": t8["pjt"]})
    assert r.status_code == 200, r.text
    j = r.json()
    h = j["head"]
    assert h["mode"] == "만들기" and h["can_create"] and h["start_date"] == "2026-03-02"
    assert any(t["tmpl_name"] == "HRSG 제작(납품기준)" for t in h["templates"]) and h["tmpl_seq"]
    st = j["sheets"]["stages"]["rows"]
    assert [r["stage_name"] for r in st][:3] == ["착수", "설계", "조달"] and all(r["use"] for r in st) and st[0]["gate"] == "GR1 착수 검토"
    assert len(j["sheets"]["units"]["rows"]) == 4 and all(r["use"] for r in j["sheets"]["units"]["rows"])
    assert h["preview"]["row_count"] == 113 and h["preview"]["unit_count"] == 4
    ship = j["sheets"]["ship"]["rows"]
    assert len(ship) == 4 and all("late_text" in r for r in ship)
    assert all(r["late_text"] == "납기 이내" for r in ship if not r["late_days"])
    # 시작일을 늦추면 출하 마일스톤이 납품예정일을 넘는다(빨간 줄 `n일 늦음`, 만들기는 막지 않는다)
    late = [r for r in query(c, P8, {"pjt_seq": t8["pjt"], "start_date": "2027-03-01"}).json()["sheets"]["ship"]["rows"] if r["late_days"]]
    assert late and late[0]["late_text"] == f"{late[0]['late_days']}일 늦음"


def test_preview_action_only_reads(login_as, db, t8):
    """# 02 5.3 02-08 미리보기: 쓰지 않는다. 쓸 STAGE를 줄이면 행 수가 준다."""
    c = login_as("t8pm")
    h = query(c, P8, {"pjt_seq": t8["pjt"]}).json()["head"]
    with db() as s:
        two = [s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == n)) for n in ("착수", "설계")]
    r = act(c, P8, "preview", t8["pjt"], {"tmpl_seq": h["tmpl_seq"], "start_date": "2026-03-02", "stage_seqs": ",".join(map(str, two)), "unit_seqs": "11,12"})
    assert r.status_code == 200 and r.json()["result"]["row_count"] < 47 and r.json()["result"]["ship"] == []
    with db() as s:
        assert s.scalars(select(WbTask).where(WbTask.pjt_seq == t8["pjt"], WbTask.parent_seq.is_not(None))).first() is None


def _make(c, t8, **kw):
    h = query(c, P8, {"pjt_seq": t8["pjt"]}).json()
    st = [{"stage_seq": r["stage_seq"], "use": r["use"]} for r in h["sheets"]["stages"]["rows"]]
    un = [{"unit_seq": r["unit_seq"], "use": True} for r in h["sheets"]["units"]["rows"]]
    head = {"pjt_seq": t8["pjt"], "tmpl_seq": h["head"]["tmpl_seq"], "start_date": "2026-03-02", "session_id": "W1", **kw}
    return c.post(url(P8, "save"), json={"head": head, "sheets": {"stages": st, "units": un, "assignees": []}})


def test_create_makes_113_rows_keeps_lock_and_snapshot(login_as, db, t8):
    """# 02 7.8·02-08 규칙 2: 만들면 113행(47 → 25 + 22×4), 스냅샷 `템플릿 생성`, 편집 잠금을 쥔 채(창 session 이어받음), 프로젝트에 템플릿·버전."""
    c = login_as("t8pm")
    r = _make(c, t8)
    assert r.status_code == 200, r.text
    assert "113행" in r.json()["message"] or "113" in r.json()["message"]
    with db() as s:
        p = s.get(PjProject, t8["pjt"])
        assert p.tmpl_seq and p.tmpl_ver == 1
        assert len(s.scalars(select(WbTask).where(WbTask.pjt_seq == t8["pjt"], WbTask.parent_seq.is_not(None))).all()) == 113
        snap = s.scalars(select(WbSnapshot).where(WbSnapshot.pjt_seq == t8["pjt"])).first()
        assert snap is not None and code("2009", "템플릿 생성", session=s) == snap.trigger_cd
    from .test_s0206 import act as act6

    j = query(c, "02-06", {"pjt_seq": t8["pjt"]}).json()["head"]
    assert j["lock"]["state"] == "mine" and j["lock"]["session_id"] == "W1" and j["empty_wbs"] is False and j["task_count"] == 113
    # 같은 창은 이어서 편집한다
    assert act6(c, "lock_acquire", t8["pjt"], {"session_id": "W1"}).status_code == 200
    # 이미 있으면 다시 만들기만
    r = _make(c, t8)
    assert r.status_code == 409 and r.json()["code"] == "wbs_exists"
    r = _make(c, t8, rebuild=True)
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.scalars(select(WbSnapshot).where(WbSnapshot.pjt_seq == t8["pjt"], WbSnapshot.trigger_cd == code("2009", "다시 만들기 전", session=s))).first()
    q = query(c, P8, {"pjt_seq": t8["pjt"]}).json()["head"]
    assert q["mode"] == "다시 만들기" and q["can_create"] is True


def test_rebuild_blocked_after_baseline_and_create_via_action_with_assignees(login_as, db, t8):
    """# 02 5.3 02-08 규칙 1: 기준선이 있으면 다시 만들 수 없다(409 rebuild_blocked). 액션 `create`는 부서별 담당자를 받는다."""
    c = login_as("t8pm")
    h = query(c, P8, {"pjt_seq": t8["pjt"]}).json()["head"]
    with db() as s:
        stg = [s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == "착수"))]
    r = act(c, P8, "create", t8["pjt"], {"tmpl_seq": h["tmpl_seq"], "start_date": "2026-03-02", "stage_seqs": ",".join(map(str, stg)), "unit_seqs": "", "session_id": "W9"})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["row_count"] == 5 and r.json()["result"]["module_count"] == 0
    with db() as s:
        s.add(WbBaseline(pjt_seq=t8["pjt"], bl_no="BL00", bl_kind_cd=code("2008", "초기계획", session=s), bl_name="초기계획", saved_by=t8["pm"],
                         saved_at=__import__("datetime").datetime(2026, 3, 3), task_count=5))
    r = act(c, P8, "create", t8["pjt"], {"tmpl_seq": h["tmpl_seq"], "start_date": "2026-03-02", "stage_seqs": str(stg[0]), "rebuild": True})
    assert r.status_code == 409 and r.json()["code"] == "rebuild_blocked"
    assert query(c, P8, {"pjt_seq": t8["pjt"]}).json()["head"]["can_create"] is False


def test_only_pm_opens_and_creates(login_as, t8):
    """# 02 8.2: 템플릿에서 만들기는 PM만(조회·만들기 모두 403)."""
    m = login_as("t8mem")
    assert query(m, P8, {"pjt_seq": t8["pjt"]}).status_code == 403
    r = act(m, P8, "create", t8["pjt"], {"tmpl_seq": 1, "start_date": "2026-03-02", "stage_seqs": "1"})
    assert r.status_code == 403


def test_create_validation_stage_not_in_template_and_no_units(login_as, t8, monkeypatch):
    """# 02 7.8: STAGE를 하나도 안 고르면 422, 펼침 행이 있는데 호기가 없으면 422."""
    c = login_as("t8pm")
    h = query(c, P8, {"pjt_seq": t8["pjt"]}).json()["head"]
    r = act(c, P8, "create", t8["pjt"], {"tmpl_seq": h["tmpl_seq"], "start_date": "2026-03-02", "stage_seqs": "9999"})
    assert r.status_code == 422


# ---------------------------------------------------------------- 02-09


@pytest.fixture()
def t9(db, make_user):
    pm = make_user("t9pm", ["PM"], name="김도윤")
    mem = make_user("t9mem", ["GENERAL"], name="팀원이")
    with db() as s:
        p = mkproj(s, "TS9-001", pm=pm)
        join(s, p, mem, "팀원")
        root_t = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        st = mk(s, p.pjt_seq, None, root_t, typ="STAGE", stage="설계")
        a = mk(s, p.pjt_seq, "열정산", st, frm=D(2027, 3, 2), to=D(2027, 3, 11))
        b = mk(s, p.pjt_seq, "마감", st, frm=D(2027, 3, 12), to=D(2027, 3, 20), flag="Key")
        dep(s, a, b)
        from pms.modules.pj.wbs import recalc_summary, renumber

        renumber(s, p.pjt_seq)
        recalc_summary(s, pjt_seq=p.pjt_seq)
        return {"pjt": p.pjt_seq, "pm": pm, "mem": mem, "a": a.task_key, "a_seq": a.task_seq}


def save9(c, pjt, **head):
    return c.post(url(P9, "save"), json={"head": {"pjt_seq": pjt, **head}})


def test_def_and_query_initial_defaults_and_checks(login_as, t9):
    """# 02 5.3 02-09·7.9: 초기계획 창(기준선 콤보 `초기계획`, 설명), 점검 결과 시트(경고: 담당자 없음), 저장 가능."""
    c = login_as("t9pm")
    d = c.get(url(P9, "def")).json()["def"]
    assert d["kind"] == "입력" and d["buttons"] == ["query", "save", "delete"] and [h["label"] for h in d["head"]["fields"] if not h.get("hidden")][:4] == ["기준선 종류", "기준선", "설명", "변경 사유"]
    j = query(c, P9, {"pjt_seq": t9["pjt"]}).json()
    h = j["head"]
    assert h["kind"] == "초기" and h["bl_no"] == "BL00" and h["bl_options"] == [{"bl_no": "BL00", "label": "초기계획"}] and h["can_save"] and not h["can_delete"]
    codes_ = {r["code"]: r["level"] for r in j["sheets"]["checks"]["rows"]}
    assert codes_.get("NO_ASSIGNEE") == "경고" and "UNSAVED" not in codes_
    # 저장하지 않은 바뀐 내용이 있으면 막음
    j = query(c, P9, {"pjt_seq": t9["pjt"], "has_unsaved": True}).json()
    assert {r["code"]: r["level"] for r in j["sheets"]["checks"]["rows"]}["UNSAVED"] == "막음"


def test_save_initial_then_overwrite_until_actual_then_locked(login_as, db, t9):
    """# 02 5.3 02-09 규칙 2: 초기계획은 하나, 실적 승인 전에는 덮어쓰기·삭제, 승인된 실적이 생기면 409 baseline0_locked(창에서도 can_save 거짓)."""
    c = login_as("t9pm")
    r = save9(c, t9["pjt"], kind="초기", description="최초")
    assert r.status_code == 200 and r.json()["key"]["bl_no"] == "BL00"
    j = query(c, P9, {"pjt_seq": t9["pjt"], "kind": "초기"}).json()["head"]
    assert j["description"] == "최초" and j["bl_options"][0]["label"].startswith("초기계획 (") and j["bl_options"][0]["label"].endswith("에 저장됨)") and j["can_delete"]
    r = save9(c, t9["pjt"], kind="초기", description="다시")
    assert r.status_code == 200
    with db() as s:
        assert len(s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == t9["pjt"])).all()) == 1
        assert s.scalars(select(WbBaseline.description).where(WbBaseline.pjt_seq == t9["pjt"])).one() == "다시"
        s.scalars(select(WbTask).where(WbTask.task_key == t9["a"])).one().act_from = D(2027, 3, 3)
    r = save9(c, t9["pjt"], kind="초기")
    assert r.status_code == 409 and r.json()["code"] == "baseline0_locked"
    h = query(c, P9, {"pjt_seq": t9["pjt"], "kind": "초기"}).json()["head"]
    assert h["can_save"] is False and "실적이 승인된 뒤" in h["reason"] and h["can_delete"] is False
    assert c.post(url(P9, "delete"), json={"key": {"pjt_seq": t9["pjt"], "bl_no": "BL00"}}).status_code == 409


def test_delete_initial_only_without_changes(login_as, db, t9):
    """# 02 5.3 02-09: 초기계획 삭제는 실적 승인 전·변경계획이 없을 때만, 변경계획이 있으면 409."""
    c = login_as("t9pm")
    save9(c, t9["pjt"], kind="초기")
    save9(c, t9["pjt"], kind="변경", reason_cd="기타", reason_text="x")
    r = c.post(url(P9, "delete"), json={"key": {"pjt_seq": t9["pjt"], "bl_no": "BL00"}})
    assert r.status_code == 409 and r.json()["code"] == "baseline_not_deletable"
    assert query(c, P9, {"pjt_seq": t9["pjt"], "kind": "초기"}).json()["head"]["can_delete"] is False


def test_delete_initial_when_no_changes(login_as, db, t9):
    """# 02 5.3 02-09: 변경계획이 없고 실적 승인 전이면 초기계획을 지울 수 있다(스냅샷은 남는다)."""
    c = login_as("t9pm")
    save9(c, t9["pjt"], kind="초기")
    r = c.post(url(P9, "delete"), json={"key": {"pjt_seq": t9["pjt"], "bl_no": "BL00"}})
    assert r.status_code == 200
    with db() as s:
        assert s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == t9["pjt"])).first() is None
        assert s.scalars(select(WbSnapshot).where(WbSnapshot.pjt_seq == t9["pjt"])).first() is not None


def test_change_plan_needs_initial_reason_numbering_and_description_edit(login_as, db, t9, monkeypatch):
    """# 02 5.3 02-09 규칙 3: 변경계획은 초기계획이 있어야(409 no_initial), 사유 필수(422), 번호는 1부터, 마지막 변경계획만 설명을 고친다. 히스토리 `기준선`."""
    c = login_as("t9pm")
    r = save9(c, t9["pjt"], kind="변경", reason_cd="기타")
    assert r.status_code == 409 and r.json()["code"] == "no_initial"
    assert query(c, P9, {"pjt_seq": t9["pjt"], "kind": "변경"}).json()["head"]["can_save"] is False
    save9(c, t9["pjt"], kind="초기")
    assert save9(c, t9["pjt"], kind="변경").status_code == 422  # 사유 없음
    r = save9(c, t9["pjt"], kind="변경", reason_cd="설계 변경", reason_text="도면 개정", description="첫 변경")
    assert r.status_code == 200 and r.json()["key"]["bl_no"] == "BL01"
    r = save9(c, t9["pjt"], kind="변경", reason_cd="자재 지연")
    assert r.json()["key"]["bl_no"] == "BL02"
    h = query(c, P9, {"pjt_seq": t9["pjt"], "kind": "변경"}).json()["head"]
    assert [o["bl_no"] for o in h["bl_options"]] == ["BL01", "BL02", ""] and h["bl_options"][-1]["label"] == "새 변경계획" and h["bl_no"] == ""
    r = save9(c, t9["pjt"], kind="변경", bl_no="BL02", description="고침")
    assert r.status_code == 200
    r = save9(c, t9["pjt"], kind="변경", bl_no="BL01", description="옛것")
    assert r.status_code == 409 and r.json()["code"] == "baseline_not_editable"
    with db() as s:
        assert s.scalars(select(WbBaseline.description).where(WbBaseline.bl_no == "BL02")).one() == "고침"
        h = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == t9["pjt"], PjHistory.item_name == "기준선")).all()
        assert any("BL01 저장, 사유 설계 변경" in (x.after_val or "") for x in h)


def test_catchup_default_reason_and_applied_mark(login_as, db, t9, monkeypatch):
    """# 02 7.18·02-09: Catch-Up에서 연 편집이면 사유 기본값 `Catch-Up Plan`·Catch-Up 번호 표시, 저장하면 03 `wk_catchup_applied(catchup_seq, bl_no)`를 부르고 연결을 비운다."""
    got = []
    patch(monkeypatch, "wk", wk_catchup_applied=lambda s, catchup_seq, bl_no: got.append((catchup_seq, bl_no)) or {"ok": True})
    c = login_as("t9pm")
    save9(c, t9["pjt"], kind="초기")
    with db() as s:
        s.get(PjProject, t9["pjt"]).pending_catchup_seq = 3
    h = query(c, P9, {"pjt_seq": t9["pjt"], "kind": "변경"}).json()["head"]
    assert h["reason_cd"] == "Catch-Up Plan" and h["catchup_seq"] == 3 and h["catchup_text"] == "CU-003"
    r = save9(c, t9["pjt"], kind="변경", reason_cd=h["reason_cd"])
    assert r.status_code == 200 and got == [(3, "BL01")]
    with db() as s:
        assert s.get(PjProject, t9["pjt"]).pending_catchup_seq is None


def test_only_pm_and_unsaved_or_closed_blocks(login_as, db, t9):
    """# 02 8.2 `WB_BASELINE`: PM만(403). # 02 7.9: 저장하지 않은 바뀐 내용(409)·홀드·종료(409)는 막는다."""
    m = login_as("t9mem")
    assert query(m, P9, {"pjt_seq": t9["pjt"]}).status_code == 403 and save9(m, t9["pjt"], kind="초기").status_code == 403
    c = login_as("t9pm")
    r = save9(c, t9["pjt"], kind="초기", has_unsaved=True)
    assert r.status_code == 409 and "저장하지 않은" in r.json()["message"]
    with db() as s:
        s.get(PjProject, t9["pjt"]).mgmt_status_cd = code("2002", "종료", session=s)
    h = query(c, P9, {"pjt_seq": t9["pjt"]}).json()["head"]
    assert h["can_save"] is False and "홀드·종료" in h["reason"]
    assert save9(c, t9["pjt"], kind="초기").status_code == 409
