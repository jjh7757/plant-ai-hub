"""02-07 작업 상세 (02 5.3절, 7.12·8.2절): 일곱 탭·모드(편집·내 작업·보기)·한 행 저장(`save_tasks`)·권한(승인자·가이드 PM만)·연결 건수·산출물·히스토리."""

import base64
from datetime import date

import pytest
from sqlalchemy import select

from plant_common import codes
from plant_common.codes import code

from pms.modules.pj.models import PjHistory, PjPlScope, WbDep, WbTask, WbTaskAssign

from .pjkit import assign, dep, mk, patch
from .screenkit import join, mkproj, query, url

P = "02-07"
D = date


def lock(c, pjt, sid="W1"):
    return c.post(url("02-06", "actions/lock_acquire"), json={"key": {"pjt_seq": pjt}, "params": {"session_id": sid}})


def q7(c, key, **cond):
    return c.post(url(P), json={"cond": cond, "key": key})


def save7(c, head, sheets=None):
    return c.post(url(P, "save"), json={"head": head, "sheets": sheets or {}})


@pytest.fixture()
def d7(db, make_user):
    pm = make_user("d7pm", ["PM"], name="김도윤")
    pl = make_user("d7pl", ["GENERAL"], name="이엘")
    mem = make_user("d7mem", ["GENERAL"], name="팀원이")
    mem2 = make_user("d7mem2", ["GENERAL"], name="팀원삼")
    out = make_user("d7out", ["GENERAL"])
    partner = make_user("d7par", ["PARTNER"], kind="협력업체", name="협력사")
    with db() as s:
        p = mkproj(s, "TS7-001", pm=pm)
        root_t = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        st = mk(s, p.pjt_seq, None, root_t, typ="STAGE", stage="설계")
        a = mk(s, p.pjt_seq, "열정산", st, frm=D(2027, 3, 2), to=D(2027, 3, 11), flag="주요")
        b = mk(s, p.pjt_seq, "강도계산", st, frm=D(2027, 3, 12), to=D(2027, 3, 20))
        st2 = mk(s, p.pjt_seq, None, root_t, typ="STAGE", stage="조달")
        c2 = mk(s, p.pjt_seq, "발주", st2, frm=D(2027, 3, 21), to=D(2027, 3, 25))
        dep(s, a, b)
        join(s, p, mem, "팀원")
        join(s, p, mem2, "팀원")
        pl_m = join(s, p, pl, "PL")
        s.add(PjPlScope(team_seq=pl_m.team_seq, task_seq=st2.task_seq))
        join(s, p, partner, "협력업체")
        assign(s, a, mem)
        from pms.modules.pj.wbs import recalc_summary, renumber

        renumber(s, p.pjt_seq)
        recalc_summary(s, pjt_seq=p.pjt_seq)
        s.flush()
        return {"pjt": p.pjt_seq, "pm": pm, "pl": pl, "mem": mem, "mem2": mem2, "a": a.task_key, "a_seq": a.task_seq, "b": b.task_key, "b_seq": b.task_seq,
                "c2": c2.task_key, "c2_seq": c2.task_seq, "st": st.task_key, "st_seq": st.task_seq}


def test_def_seven_tabs_and_jump_to_actual(login_as, d7):
    """# 02 5.3 02-07: 탭 `작업정보 / 자원배정 / 선행작업 / 산출물 / 가이드 / 히스토리 / 실적`, 메뉴 PIN04·MYW01, 실적 탭은 03-07로 가는 Jump."""
    d = login_as("d7pm").get(url(P, "def")).json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["작업정보", "자원배정", "선행작업", "산출물", "가이드", "히스토리", "실적"]
    assert d["menu_cd"] == ["PIN04", "MYW01"] and d["kind"] == "입력"
    info = next(t for t in d["tabs"] if t["id"] == "info")["head_fields"]
    labels = {f["name"]: f["label"] for f in d["head"]["fields"]}
    assert [labels[n] for n in info][:10] == ["작업명", "작업유형", "작업종류", "종류", "호기", "담당 부서", "시작", "완료", "기간", "마일스톤"]
    j = login_as("d7pm").post(url(P, "jump/open_actual"), json={"rows": [{"task_seq": d7["a_seq"]}]})
    assert j.json() == {"program_id": "03-07", "key": {"task_seq": d7["a_seq"]}}


def test_edit_mode_with_lock_can_edit_and_tabs_data(login_as, d7):
    """# 02 5.3 02-07: 02-06에서 열면(편집 모드) 잠금·권한이 있을 때만 고친다. 자원배정 후보·선행작업·히스토리·연결."""
    c = login_as("d7pm")
    j = q7(c, {"task_seq": d7["a_seq"], "mode": "edit"}).json()
    assert j["head"]["can_edit"] is False and "잠금" in j["head"]["readonly_reason"]  # 잠금이 없다
    lock(c, d7["pjt"])
    j = q7(c, {"task_key": d7["b"], "mode": "edit"}).json()
    h = j["head"]
    assert h["can_edit"] and h["plan_editable"] and h["can_edit_approver"] and h["can_edit_guide"] and h["task_key"] == d7["b"]
    assert h["task_name"] == "강도계산" and h["plan_days"] == 9 and h["visible_tabs"] == ["info", "assign", "preds", "deliv", "guide", "history", "actual"]
    assert [p["pred_name"] for p in j["sheets"]["preds"]["rows"]] == ["열정산"] and j["sheets"]["preds"]["rows"][0]["dep_type"] == "FS"
    names = {r["user_name"]: r for r in j["sheets"]["assign"]["rows"]}
    assert {"김도윤", "팀원이", "팀원삼", "이엘"} <= set(names) and "협력사" in names  # 협력업체도 담당자 후보(역할이 조회뿐이 아니다)
    assert all(r["selected"] is False for r in names.values())
    ja = q7(c, {"task_seq": d7["a_seq"], "mode": "edit"}).json()
    assert {r["user_name"] for r in ja["sheets"]["assign"]["rows"] if r["selected"]} == {"팀원이"}
    assert ja["sheets"]["preds"]["rows"] == []


def test_read_only_modes_view_and_my_task_tabs(login_as, d7):
    """# 02 5.3 02-07: 내 작업(`mine`·`my_task`)에서 열면 탭 다섯·읽기 전용(자원배정·선행작업 자료 없음), 보기는 일곱 탭 읽기 전용. 03이 `mode: "mine"`으로 연다."""
    mem = login_as("d7mem")
    for m in ("mine", "my_task"):
        j = q7(mem, {"task_seq": d7["a_seq"], "mode": m}).json()
        assert j["head"]["mode"] == "my_task" and j["head"]["visible_tabs"] == ["info", "deliv", "guide", "history", "actual"]
        assert j["head"]["can_edit"] is False and "assign" not in j["sheets"] and "preds" not in j["sheets"]
    j = q7(mem, {"task_seq": d7["a_seq"]}).json()
    assert j["head"]["mode"] == "view" and len(j["head"]["visible_tabs"]) == 7 and "assign" in j["sheets"] and j["head"]["can_edit"] is False
    # 팀이 아닌 사람·협력업체(참여는 했지만 열람은 됨)
    assert q7(login_as("d7out"), {"task_seq": d7["a_seq"]}).status_code == 403
    assert q7(login_as("d7par"), {"task_seq": d7["a_seq"], "mode": "view"}).status_code == 200
    assert login_as("d7pm").post(url(P), json={"cond": {}}).status_code == 422
    assert q7(login_as("d7pm"), {"task_seq": 999999}).status_code == 404


def test_save_one_row_changes_fields_dates_assign_preds(login_as, db, d7):
    """# 02 5.3 02-07 저장: 한 행으로 `save_tasks`(날짜 규칙 4: 기간을 고치면 계획완료가 움직인다), 자원배정(체크 → 100·대표), 선행작업 교체, 히스토리 `작업`."""
    c = login_as("d7pm")
    lock(c, d7["pjt"])
    r = save7(c, {"task_seq": d7["b_seq"], "session_id": "W1", "task_name": "강도계산(개정)", "plan_days": 12, "memo": "메모"},
              {"assign": [{"user_seq": d7["mem2"], "selected": True, "unit_pct": 50, "is_main": True}, {"user_seq": d7["mem"], "selected": True, "unit_pct": 50}],
               "preds": []})
    assert r.status_code == 200, r.text
    with db() as s:
        b = s.scalars(select(WbTask).where(WbTask.task_key == d7["b"])).one()
        assert (b.task_name, b.plan_days, b.plan_to, b.memo) == ("강도계산(개정)", 12, D(2027, 3, 23), "메모")
        asg = {x.user_seq: (x.unit_pct, x.is_main) for x in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq == d7["b_seq"]))}
        assert asg == {d7["mem2"]: (50, True), d7["mem"]: (50, False)}
        assert s.scalars(select(WbDep).where(WbDep.succ_task_seq == d7["b_seq"])).first() is None  # 선행작업을 비웠다
        assert s.scalars(select(PjHistory).where(PjHistory.pjt_seq == d7["pjt"], PjHistory.item_name == "작업명", PjHistory.task_key == d7["b"])).first()
    h = q7(c, {"task_seq": d7["b_seq"], "mode": "edit"}).json()
    assert any(x["item_name"] == "작업명" for x in h["sheets"]["history"]["rows"])  # 히스토리 탭
    # 선행작업을 다시 건다(지연 2일)
    r = save7(c, {"task_seq": d7["b_seq"], "session_id": "W1"}, {"preds": [{"pred": d7["a"], "dep_type": "FS", "lag_days": 2}]})
    assert r.status_code == 200
    j = q7(c, {"task_seq": d7["b_seq"], "mode": "edit"}).json()
    assert [(p["pred_name"], p["lag_days"]) for p in j["sheets"]["preds"]["rows"]] == [("열정산", 2)]
    # 완료를 직접 고치면 기간이 다시 계산된다
    r = save7(c, {"task_seq": d7["a_seq"], "session_id": "W1", "plan_to": "2027-03-05", "plan_days": 10})
    assert r.status_code == 200
    with db() as s:
        a = s.scalars(select(WbTask).where(WbTask.task_key == d7["a"])).one()
        assert a.plan_days == 4 and a.plan_to == D(2027, 3, 5)


def test_save_errors_lock_validation_and_milestone(login_as, d7):
    """# 02 7.13·7.1·7.4: 잠금 없이 409, 검사 오류는 head 칸으로(422, block `head`), 선행 오류는 block `preds`."""
    c = login_as("d7pm")
    r = save7(c, {"task_seq": d7["b_seq"], "session_id": "W1", "task_name": "x"})
    assert r.status_code == 409 and r.json()["code"] == "lock_required"
    lock(c, d7["pjt"])
    r = save7(c, {"task_seq": d7["b_seq"], "session_id": "W1", "task_name": ""})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "head" and r.json()["errors"][0]["field"] == "task_name"
    r = save7(c, {"task_seq": d7["b_seq"], "session_id": "W1"}, {"preds": [{"pred": d7["b"], "dep_type": "FS"}]})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "preds"
    r = save7(c, {"task_seq": d7["b_seq"], "session_id": "W1", "is_milestone": True})
    assert r.status_code == 200  # 마일스톤을 켜면 기간 0
    j = q7(c, {"task_seq": d7["b_seq"], "mode": "edit"}).json()["head"]
    assert j["is_milestone"] and j["plan_days"] == 0 and j["plan_from"] == j["plan_to"]


def test_approver_and_guide_only_pm_and_pl_scope(login_as, db, d7):
    """# 02 8.2: 승인자 칸은 PM만(PL은 403), 가이드 탭은 PM만(403). PL은 맡긴 범위 안의 작업만(밖은 403)."""
    pl = login_as("d7pl")
    lock(pl, d7["pjt"], "P1")
    ho = q7(pl, {"task_seq": d7["c2_seq"], "mode": "edit"}).json()["head"]
    assert ho["can_edit"] and ho["can_edit_approver"] is False and ho["can_edit_guide"] is False
    hout = q7(pl, {"task_seq": d7["a_seq"], "mode": "edit"}).json()["head"]
    assert hout["can_edit"] is False and "범위" in hout["readonly_reason"]
    assert save7(pl, {"task_seq": d7["c2_seq"], "session_id": "P1", "approver_user_seq": d7["mem"]}).status_code == 403
    assert save7(pl, {"task_seq": d7["c2_seq"], "session_id": "P1", "guide_text": "가이드"}).status_code == 403
    assert save7(pl, {"task_seq": d7["a_seq"], "session_id": "P1", "memo": "밖"}).status_code == 403
    assert save7(pl, {"task_seq": d7["c2_seq"], "session_id": "P1", "memo": "안"}).status_code == 200
    # PM은 둘 다 고친다
    pm = login_as("d7pm")
    pm.post(url("02-06", "actions/lock_force"), json={"key": {"pjt_seq": d7["pjt"]}})
    lock(pm, d7["pjt"], "W1")
    r = save7(pm, {"task_seq": d7["c2_seq"], "session_id": "W1", "approver_user_seq": d7["mem"], "guide_text": "가이드 글"})
    assert r.status_code == 200, r.text
    h = q7(pm, {"task_seq": d7["c2_seq"], "mode": "edit"}).json()["head"]
    assert h["approver_user_seq"] == d7["mem"] and h["approver_text"] == "팀원이" and h["guide_text"] == "가이드 글"


def test_gate_task_approver_is_fixed_and_shown(login_as, d7, monkeypatch):
    """# 02 5.3·8.2: 게이트 작업은 승인자를 `게이트 심사 (PMO)`로 보이고 고칠 수 없다(can_edit_approver 거짓)."""
    patch(monkeypatch, "gr", gate_of_task=lambda s, task_seq=None, pjt_seq=None: {"pjt_seq": pjt_seq, "gates": [
        {"gate_code": "GR3", "gate_name": "조달 점검", "status_name": "대기", "stage_task_seq": None, "gate_task_seq": d7["c2_seq"], "plan_to": None}]})
    pm = login_as("d7pm")
    lock(pm, d7["pjt"])
    h = q7(pm, {"task_seq": d7["c2_seq"], "mode": "edit"}).json()["head"]
    assert h["is_gate_task"] and h["approver_text"] == "게이트 심사 (PMO)" and h["can_edit_approver"] is False and h["can_edit"]


def test_links_count_by_document_and_deliv_docs(login_as, db, d7, monkeypatch):
    """# 02 5.3 `연결`: 승인 요청·Over-run(03), 이슈·리스크·산출물(04), NCR·자재(05) 건수. 산출물 탭은 04의 글 목록(읽기)."""
    seq = d7["a_seq"]
    patch(monkeypatch, "wk", wk_count_refs=lambda s, task_seqs: {t: {"req_cnt": 2, "overrun_cnt": 1, "catchup_cnt": 0, "total": 3} for t in task_seqs})
    patch(monkeypatch, "gr", ref_count_by_task=lambda s, task_seqs: {t: {"issue_count": 1, "risk_count": 0, "doc_count": 4, "check_count": 0, "gate_count": 0, "total": 5}
                                                                     for t in task_seqs})
    patch(monkeypatch, "mf", count_refs=lambda s, task_keys=None, task_seqs=None: {k: {"ncr_cnt": 1, "insp_cnt": 0, "mat_link_cnt": 3, "removable": False} for k in (task_keys or [])})
    from pms.modules.gr.models import DvDoc, DvKind

    with db() as s:
        k = DvKind(kind_name="열정산서T7", def_sec_grade=code("1008", "사내", session=s), def_data_origin=code("1009", "자사", session=s), need_eval=False)
        s.add(k)
        s.flush()
        s.add(DvDoc(pjt_seq=d7["pjt"], task_seq=seq, kind_seq=k.kind_seq, title="열정산서 v1", sec_grade=code("1008", "사내", session=s),
                    data_origin=code("1009", "자사", session=s), file_cnt=1, is_deleted=False))
        s.add(DvDoc(pjt_seq=d7["pjt"], task_seq=seq, kind_seq=k.kind_seq, title="지운 글", sec_grade=code("1008", "사내", session=s),
                    data_origin=code("1009", "자사", session=s), file_cnt=0, is_deleted=True))
    j = q7(login_as("d7pm"), {"task_seq": seq}).json()
    links = {(x["doc"], x["label"]): x["count"] for x in j["sheets"]["links"]["rows"]}
    assert links[("03", "승인 요청")] == 2 and links[("03", "Over-run")] == 1 and links[("04", "이슈")] == 1 and links[("04", "산출물")] == 4
    assert links[("05", "NCR")] == 1 and links[("05", "자재")] == 3
    assert "승인 요청 2" in j["head"]["links_text"] and j["head"]["links_text"].endswith("건")
    docs = j["sheets"]["deliv_docs"]["rows"]
    assert [d["title"] for d in docs] == ["열정산서 v1"] and docs[0]["kind_name"] == "열정산서T7"


def test_guide_file_pm_only_and_stored(login_as, db, d7):
    """# 02 5.3 가이드 탭: 가이드 문서는 PM만 올린다(04 `file_put`, 주인 `가이드 문서`). 올리면 head에 파일명."""
    data = base64.b64encode(b"%PDF-1.4 test").decode()
    pm = login_as("d7pm")
    r = pm.post(url(P, "actions/put_guide_file"), json={"key": {"task_seq": d7["a_seq"]}, "params": {"file_name": "guide.pdf", "content_b64": data}})
    assert r.status_code == 200, r.text
    assert q7(pm, {"task_seq": d7["a_seq"]}).json()["head"]["guide_file_name"] == "guide.pdf"
    pl = login_as("d7pl")
    r = pl.post(url(P, "actions/put_guide_file"), json={"key": {"task_seq": d7["a_seq"]}, "params": {"file_name": "g.pdf", "content_b64": data}})
    assert r.status_code == 403
    r = pm.post(url(P, "actions/put_guide_file"), json={"key": {"task_seq": d7["a_seq"]}, "params": {"file_name": "g.pdf", "content_b64": "###"}})
    assert r.status_code == 422


def test_02_03_task_info_jump_and_02_01_wbs_jump(login_as, d7):
    """# 02 5.2 02-03 `작업정보` 열 → 02-07, 02-03·02-01 → 02-06."""
    pm = login_as("d7pm")
    r = pm.post(url("02-03", "jump/open_task"), json={"rows": [{"task_seq": d7["a_seq"]}]})
    assert r.json() == {"program_id": "02-07", "key": {"task_seq": d7["a_seq"], "task_key": d7["a"], "mode": "view"}}
    assert pm.post(url("02-03", "jump/open_wbs"), json={"rows": [{"pjt_seq": d7["pjt"]}]}).json() == {"program_id": "02-06", "cond": {"pjt_seq": d7["pjt"]}}
    assert pm.post(url("02-01", "jump/open_wbs"), json={"rows": [{"pjt_seq": d7["pjt"]}]}).json()["program_id"] == "02-06"
    d3 = pm.get(url("02-03", "def")).json()["def"]
    assert "작업정보" in [f["label"] for s in d3["sheets"] if s["id"] == "key_tasks" for f in s["columns"]]
    rows = pm.post(url("02-03"), json={"cond": {"pjt_seq": d7["pjt"]}}).json()["sheets"]["key_tasks"]["rows"]
    assert all(r["task_info"] == "상세" for r in rows)


def test_perm_1_pl_preds_only_for_in_scope_successor(login_as, d7):
    """# 권한 점검 1: 02-07 선행작업 탭도 같은 규칙이다. PL은 범위 안 작업(후속)의 선행은 고치고, 범위 밖 작업의 선행은 403."""
    pl = login_as("d7pl")
    lock(pl, d7["pjt"], "P1")
    r = save7(pl, {"task_seq": d7["c2_seq"], "session_id": "P1"}, {"preds": [{"pred": d7["a"], "dep_type": "FS", "lag_days": 0}]})
    assert r.status_code == 200, r.text
    assert [p["pred_name"] for p in q7(pl, {"task_seq": d7["c2_seq"], "mode": "edit"}).json()["sheets"]["preds"]["rows"]] == ["열정산"]
    # 범위 밖 작업(b)의 선행 비우기·바꾸기는 막힌다. 선행이 사라지는 것도 변경이다.
    assert save7(pl, {"task_seq": d7["b_seq"], "session_id": "P1"}, {"preds": []}).status_code == 403
    assert save7(pl, {"task_seq": d7["b_seq"], "session_id": "P1"}, {"preds": [{"pred": d7["a"], "dep_type": "FS", "lag_days": 4}]}).status_code == 403
