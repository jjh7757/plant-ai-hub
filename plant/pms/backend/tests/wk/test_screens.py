"""03 화면 03-01·03-04·03-06·03-07 (5.1·5.2·5.4~5.7절, 8.1·8.2절): 정의, 조회, 처리 버튼, 권한 403·409·422, 알림.

작업 A = `4.5.3` 고압 모듈 용접(담당 mem, 승인자 PM). 로그인은 시각을 고정한 안에서 한다(세션이 기준일 뒤로 만료되지 않게).
"""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.pj.models import WbTask
from pms.modules.sy.models import NtItem, NtRule
from pms.modules.wk import actual
from pms.modules.wk import services as wk
from pms.modules.wk.models import WkActualReq, WkOverrun

from .wkkit import D, NOW, baseline, build, fakes


def world_pjt(db):
    from pms.modules.pj.models import PjProject

    with db() as s:
        return s.scalars(select(PjProject.pjt_seq).where(PjProject.erp_pjt_no == "WKSC-001")).one()


def url(pid, what="query"):
    return f"/api/v1/pms/wk/{pid}/{what}"


def q(c, pid, cond=None, key=None):
    body = {"cond": cond or {}}
    if key:
        body["key"] = key
    return c.post(url(pid), json=body)


def rows(r, sheet="sheet1"):
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sheet]["rows"]


def act(c, pid, action, *, key=None, rows_=None, params=None):
    return c.post(url(pid, f"actions/{action}"), json={"key": key, "rows": rows_ or [], "params": params or {}})


@pytest.fixture()
def world(db, make_user, login_as, monkeypatch):
    u = dict(pm=make_user("wksc_pm", ["PM"], name="김도윤"), mem=make_user("wksc_mem", ["GENERAL"], name="박서준"),
             other=make_user("wksc_oth", ["GENERAL"], name="오세훈"), out=make_user("wksc_out", ["GENERAL"], name="외부인"))
    fx = fakes(monkeypatch)
    with db() as s:
        w = build(s, "WKSC-001", pm=u["pm"], member=u["mem"], extra=(u["other"],))
        baseline(s, w)
        ids = dict(pjt=w.pjt, a=w.t3.task_seq, akey=w.t3.task_key, b=w.t2.task_seq, mod=w.mod.task_seq, done=w.t1.task_seq)
    with clock.freeze(NOW):
        with db() as s:
            wk.wk_rejudge(s, pjt_seq=world_pjt(db))
        clients = {k: login_as(f"wksc_{k[:3]}") for k in ("pm", "mem", "other", "out")}
        yield type("W", (), {**u, **ids, "fx": fx, "c": clients})


# ---------------------------------------------------------------- 03-01 내 작업


def test_5_1_definition_matches_design(world):
    """# 03 5.1 항목 이름: 조회조건·건수 배지·열·버튼. 메뉴 `MYW01`. 승인요청 창(03-02)은 `승인요청` 입력 창(`변경 전`·`변경 후`)이다."""
    d = world.c["mem"].get(url("03-01", "def")).json()
    df = d["def"]
    assert df["name"] == "내 작업" and df["menu_cd"] == "MYW01"
    assert [f["label"] for f in df["cond"]] == ["프로젝트", "기간", "기간", "완료 포함", "홀드 포함", "승인함 리스트 보기(진행중, 회수, 반려, 승인완료)"]
    assert [b["label"] for b in df["badges"]][:5] == ["전체", "시작전", "진행중", "지연", "완료"]
    assert df["badges"][2]["cond"]["status_cd"] == code("3010", "진행중")
    cols = [f["label"] for f in df["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols == ["프로젝트", "프로젝트번호", "작업ID", "작업", "작업종류", "모듈", "호기", "종류", "승인자", "작업상태", "상태", "지연(일)", "계획 시작일", "계획 완료일",
                    "실적 시작일", "실적 완료일", "완료율", "산출물", "Over-run", "승인"]
    editable = {f["name"] for f in df["sheets"][0]["columns"] if not f.get("readonly") and not f.get("hidden")}
    assert editable == {"act_from", "act_to", "rate"}  # Edit는 이 세 칸만
    acts = {a["id"]: a for a in df["actions"]}
    assert {"start", "request", "withdraw", "open_task"} <= set(acts) and [p["label"] for p in acts["request"]["params"]] == ["변경 전", "변경 후"]
    assert {"overrun", "overrun_cancel"} <= set(acts) and [p["label"] for p in acts["overrun"]["params"]][:4] == [
        "추가 필요 기간(일)", "예상 완료일", "원인 구분", "원인 내용"]  # 03-03 입력 창


def test_5_1_query_shows_my_leaf_tasks_sorted_with_values(db, world):
    """# 03 5.1 보이는 줄: 내게 배정된 말단 작업, 완료는 기본 제외, 정렬은 상태(지연 → 진행중 → 시작전) 다음 계획완료일. 값: 승인자·산출물 O/X·Over-run 문구."""
    with db() as s:
        world.fx.deliv[world.a] = {"is_required": True, "registered": False}
        a = s.get(WbTask, world.a)
        s.add(WkOverrun(pjt_seq=world.pjt, task_seq=world.a, task_key=world.akey, reg_by=world.mem, reg_at=NOW, plan_finish=date(2027, 2, 15),
                        overrun_days=21, expect_finish=date(2027, 3, 8), cause_cd=code("3060", "자재 입고 지연", session=s),
                        status_cd=code("3070", "확인", session=s)))
        s.flush()
        wk.wk_rejudge(s, pjt_seq=world.pjt)
    with clock.freeze(NOW):
        r = q(world.c["mem"], "03-01")
        got = rows(r)
        assert [x["disp_id"] for x in got] == ["4.5.2", "4.5.3", "4.5.4"]  # 지연(계획완료 오름차순) → 시작전
        by = {x["disp_id"]: x for x in got}
        assert set(by) == {"4.5.2", "4.5.3", "4.5.4"}  # 4.5.1은 완료라 빠진다
        a = by["4.5.3"]
        assert a["pjt_name"] == "시험 WKSC-001" and a["approver_name"] == "김도윤" and a["deliv_mark"] == "X" and a["overrun_text"] == "+21일 (03-08)"
        assert code_name(a["status_cd"]) == "지연" and a["delay_days"] == 18 and code_name(a["work_status_cd"]) == "시작전"
        assert a["task_flag_cd"] == code("2005", "주요") and a["req_text"] == "" and a["rate"] == 0
        assert [x["status_cd"] for x in got] == sorted((x["status_cd"] for x in got), key=lambda c: {code("3010", "지연"): 0, code("3010", "진행중"): 1,
                                                                                                     code("3010", "시작전"): 2}[c])
        assert r.json()["badges"]["all"] == 4 and r.json()["badges"]["done"] == 1 and r.json()["badges"]["delay"] == 2 and r.json()["badges"]["todo"] == 1
        # 완료 포함 / 완료 배지
        assert len(rows(q(world.c["mem"], "03-01", {"include_done": True}))) == 4
        assert [x["disp_id"] for x in rows(q(world.c["mem"], "03-01", {"status_cd": code("3010", "완료")}))] == ["4.5.1"]
        assert [x["disp_id"] for x in rows(q(world.c["mem"], "03-01", {"status_cd": code("3010", "지연")}))] == ["4.5.2", "4.5.3"]
        # 계획 완료일 기간 조건
        assert {x["disp_id"] for x in rows(q(world.c["mem"], "03-01", {"period_from": "2027-02-01"}))} == {"4.5.3", "4.5.4"}
        # 프로젝트 조건
        assert rows(q(world.c["mem"], "03-01", {"pjt_seq": world.pjt + 999})) == []


def test_5_1_others_see_nothing_and_hold_needs_checkbox(db, world):
    """# 03 8.2 내가 담당인 작업만: PM·다른 팀원·외부인의 내 작업은 비어 있다. 홀드 프로젝트는 `홀드 포함`을 켜야 보인다."""
    from pms.modules.pj.models import PjProject

    with clock.freeze(NOW):
        for who in ("pm", "other", "out"):
            assert rows(q(world.c[who], "03-01")) == []
        with db() as s:
            s.get(PjProject, world.pjt).mgmt_status_cd = code("2002", "홀드", session=s)
        assert rows(q(world.c["mem"], "03-01")) == []
        assert len(rows(q(world.c["mem"], "03-01", {"include_hold": True}))) == 3


def test_5_1_edit_update_saves_draft_and_shows_unrequested(db, world):
    """# 03 5.1 규칙 Edit → Update: 작성 행에 저장(WBS는 그대로), 줄에 `미요청`·작성 값 표시. 7.1 검사 오류는 `{block: sheet1, row, field}`. 담당이 아니면 403."""
    c = world.c["mem"]
    with clock.freeze(NOW):
        bad = c.post(url("03-01", "save"), json={"head": None, "sheets": {"sheet1": [
            {"_state": "U", "task_seq": world.a, "act_from": "2026-12-21", "act_to": None, "rate": 40},
            {"_state": "U", "task_seq": world.b, "act_from": None, "act_to": None, "rate": 30}]}})
        assert bad.status_code == 422, bad.text
        err = bad.json()["errors"][0]
        assert (err["block"], err["row"], err["field"]) == ("sheet1", 1, "act_from")
        ok = c.post(url("03-01", "save"), json={"head": None, "sheets": {"sheet1": [
            {"_state": "U", "task_seq": world.a, "act_from": "2026-12-21", "act_to": None, "rate": 40}]}})
        assert ok.status_code == 200, ok.text
        a = {x["disp_id"]: x for x in rows(q(c, "03-01"))}["4.5.3"]
        assert a["rate"] == 40 and a["is_draft"] is True and a["req_text"] == "미요청" and a["act_from"] == "2026-12-21"
        with db() as s:
            assert s.get(WbTask, world.a).done_rate == 0  # 승인 전에는 WBS에 반영되지 않는다
        forbid = world.c["other"].post(url("03-01", "save"), json={"head": None, "sheets": {"sheet1": [
            {"_state": "U", "task_seq": world.a, "act_from": "2026-12-21", "act_to": None, "rate": 50}]}})
        assert forbid.status_code == 403


def test_5_1_start_request_withdraw_buttons(db, world):
    """# 03 5.1·5.2·7.1·7.2: `작업시작`(바로 반영, 이미 시작이면 409), `승인요청`(입력 창, 요청한 줄은 목록에서 빠지고 승인함에 `0% → 40%`), 막힌 줄은 건너뛰고 사유, `회수`(승인함 줄)."""
    c = world.c["mem"]
    with clock.freeze(NOW):
        r = act(c, "03-01", "start", rows_=[{"task_seq": world.a, "task_name": "용접"}])
        assert r.status_code == 200, r.text
        assert act(c, "03-01", "start", rows_=[{"task_seq": world.a}]).status_code == 409  # 이미 시작함
        assert act(world.c["other"], "03-01", "start", rows_=[{"task_seq": world.b}]).status_code == 403
        # 작성 행 없이 요청 → 막힘(409, 사유)
        r = act(c, "03-01", "request", rows_=[{"task_seq": world.a}], params={})
        assert r.status_code == 409 and "작성한 실적이 없습니다" in r.json()["message"]
        c.post(url("03-01", "save"), json={"head": None, "sheets": {"sheet1": [{"_state": "U", "task_seq": world.a, "act_from": "2026-12-21", "act_to": None, "rate": 40}]}})
        r = act(c, "03-01", "request", rows_=[{"task_seq": world.a}, {"task_seq": world.b}], params={"before_text": "0%", "after_text": "용접 40%"})
        assert r.status_code == 200, r.text
        assert "1건 승인요청" in r.json()["message"] and "건너뛰었습니다" in r.json()["message"]
        assert {x["disp_id"] for x in rows(q(c, "03-01"))} == {"4.5.2", "4.5.4"}  # 요청한 줄은 빠진다
        box = rows(q(c, "03-01", {"approval_box": True}), "sheet2")
        assert [(code_name(x["req_status_cd"]), x["change_text"]) for x in box] == [("진행중", "0% → 40%")] and q(c, "03-01", {"approval_box": True}).json()["sheets"]["sheet1"]["rows"] == []
        # 승인자(PM)에게 알림
        with db() as s:
            rid = s.scalar(select(NtRule.rule_seq).where(NtRule.rule_cd == "WK-APPROVE-REQ"))
            assert len(list(s.scalars(select(NtItem).where(NtItem.rule_seq == rid, NtItem.recipient_seq == world.pm)))) == 1
        # 회수는 요청자만
        req_seq = box[0]["req_seq"]
        assert act(world.c["other"], "03-01", "withdraw", rows_=[{"req_seq": req_seq}]).status_code == 403
        assert act(c, "03-01", "withdraw", rows_=[{"req_seq": req_seq}]).status_code == 200
        assert {x["disp_id"] for x in rows(q(c, "03-01"))} == {"4.5.2", "4.5.3", "4.5.4"}
        assert act(c, "03-01", "withdraw", rows_=[{"task_seq": world.a}]).status_code == 422  # 승인함 줄이 아님


def test_5_1_gate_task_blocks_buttons_and_open_task_returns_open(db, world):
    """# 03 5.1 게이트 작업: `작업시작`·승인요청이 `게이트 심사로 완료됩니다.`로 막힌다. `작업 상세`는 02-07을 여는 응답 `open`을 준다."""
    c = world.c["mem"]
    with clock.freeze(NOW):
        world.fx.gates.add(world.a)
        rows_ = rows(q(c, "03-01"))
        assert {x["disp_id"]: x["req_text"] for x in rows_}["4.5.3"] == "게이트"
        r = act(c, "03-01", "start", rows_=[{"task_seq": world.a}])
        assert r.status_code == 409 and r.json()["message"] == "게이트 심사로 완료됩니다."
        r = act(c, "03-01", "open_task", rows_=[{"task_seq": world.a}])
        assert r.status_code == 200 and r.json()["open"] == {"program_id": "02-07", "key": {"task_seq": world.a, "mode": "mine"}}
        assert world.c["out"].post(url("03-01", "actions/open_task"), json={"rows": [{"task_seq": world.a}]}).status_code == 403
        assert c.post(url("03-01", "jump/open_actual"), json={"rows": [{"task_seq": world.a}]}).json()["key"] == {"task_seq": world.a}


def test_5_1_excel_download(world):
    """# 03 5.1 `엑셀 다운로드`: 틀의 엑셀(01 `check_excel_download`는 `PmsScreenApi`가 거친다)."""
    with clock.freeze(NOW):
        r = world.c["mem"].get(url("03-01", "excel"))
        assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]


# ---------------------------------------------------------------- 03-04 / 03-05 프로젝트 작업 승인


def make_request(db, world, rate=40, af=date(2026, 12, 21), at=None, task=None):
    with db() as s:
        actual.save_draft(s, task_seq=task or world.a, user_seq=world.mem, act_from=af, act_to=at, rate=rate)
        return actual.request_approval(s, task_seqs=[task or world.a], user_seq=world.mem, after_text="진행")["requested"][0]


def test_5_4_definition_and_visible_scope(db, world):
    """# 03 5.4 정의(제목·버튼·배지·조건·열)와 보이는 범위: 내가 승인자(PM)인 요청. 승인자가 아닌 팀원은 메뉴가 있어도 빈 목록, 외부인도 빈 목록."""
    with clock.freeze(NOW):
        rid = make_request(db, world)
        d = world.c["pm"].get(url("03-04", "def")).json()["def"]
        assert d["name"] == "프로젝트 작업 승인" and d["menu_cd"] == "PRJ04"
        assert [b["label"] for b in d["badges"]] == ["진행중", "반려", "승인완료", "전체"]
        assert [f["label"] for f in d["cond"]] == ["프로젝트", "출처", "승인요청일", "승인요청일", "전체 프로젝트 보기", "상태"]
        assert [a["label"] for a in d["actions"]] == ["작업승인", "작업반려"]
        assert [f["label"] for f in d["actions"][0]["params"]] == ["작업승인 내용"] and d["actions"][1]["params"][0]["required"] is True
        cols = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
        assert cols[:9] == ["프로젝트", "작업ID", "작업", "작업종류", "상태", "출처", "산출물 필수", "산출물 평가", "계획 시작일"]
        r = q(world.c["pm"], "03-04", {"req_status_cd": code("3030", "진행중")})
        got = rows(r)
        assert [(x["req_seq"], x["task_name"], x["before_rate"], x["rate"], x["requester_name"], x["approver_name"], x["can_handle"]) for x in got] == [
            (rid, "고압 모듈 용접", 0, 40, "박서준", "김도윤", True)]
        assert r.json()["badges"] == {"doing": 1, "rejected": 0, "approved": 0, "all": 1}
        assert rows(q(world.c["mem"], "03-04", {"req_status_cd": code("3030", "진행중")})) == []  # 내가 승인자도 PM도 아니다
        assert rows(q(world.c["out"], "03-04")) == []
        # 전체 프로젝트 보기: 볼 수 있는 프로젝트의 요청(읽기). 처리 가능 표시는 꺼진다
        allr = rows(q(world.c["other"], "03-04", {"all_projects": True, "req_status_cd": None}))
        assert [x["req_seq"] for x in allr] == [rid] and allr[0]["can_handle"] is False
        assert rows(q(world.c["out"], "03-04", {"all_projects": True, "req_status_cd": None})) == []  # 볼 수 없는 프로젝트


def test_5_4_locked_flag_for_100_percent_with_blockers(db, world):
    """# 03 5.4 완료율 100이고 막힘(필수 산출물·미결 NCR)이 있으면 자물쇠(`locked`)."""
    with clock.freeze(NOW):
        rid = make_request(db, world, rate=100, at=date(2027, 1, 7))
        assert rows(q(world.c["pm"], "03-04"))[0]["locked"] is False
        world.fx.ncr[world.akey] = ["NCR-1"]
        assert rows(q(world.c["pm"], "03-04"))[0]["locked"] is True


def test_5_5_approve_and_reject_windows(db, world):
    """# 03 5.5 작업승인(내용 선택)·작업반려(내용 필수). 승인하면 WBS 반영·요청자 알림, 지정 승인자가 아닌 사람은 403, 반려 내용이 없으면 422."""
    with clock.freeze(NOW):
        rid = make_request(db, world)
        c = world.c["pm"]
        row = [{"req_seq": rid, "task_name": "용접"}]
        assert act(world.c["mem"], "03-04", "approve", rows_=row).status_code == 403
        assert act(c, "03-04", "reject", rows_=row, params={"text": ""}).status_code == 422
        r = act(c, "03-04", "approve", rows_=row, params={"text": "확인"})
        assert r.status_code == 200 and "1건 작업승인" in r.json()["message"]
        with db() as s:
            assert s.get(WbTask, world.a).done_rate == 40
        assert act(c, "03-04", "approve", rows_=row).status_code == 409  # 이미 처리됨(하나도 처리 못 하면 그 오류)
        approved = rows(q(c, "03-04", {"req_status_cd": code("3030", "승인완료")}))
        assert [x["req_seq"] for x in approved] == [rid]


def test_5_4_multi_select_processes_ok_rows_and_reports_blocked_ones(db, world):
    """# 03 5.4 여러 줄: 한 줄이라도 검사에 걸리면 그 줄만 빼고 처리한 뒤 걸린 줄과 사유를 알린다(걸린 줄의 변경은 되돌린다)."""
    with clock.freeze(NOW):
        ok = make_request(db, world, rate=40)
        bad = make_request(db, world, rate=100, af=date(2027, 1, 4), at=date(2027, 1, 7), task=world.b)
        with db() as s:
            tk = s.get(WbTask, world.b).task_key
        world.fx.ncr[tk] = ["NCR-7"]  # 요청 뒤 NCR이 생겼다
        r = act(world.c["pm"], "03-04", "approve", rows_=[{"req_seq": ok, "task_name": "용접"}, {"req_seq": bad, "task_name": "조립"}])
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["result"]["done"] == 1 and j["result"]["blocked"][0]["task"] == "조립" and "미결 NCR NCR-7" in j["result"]["blocked"][0]["reason"]
        with db() as s:
            assert code_name(s.get(WkActualReq, ok).req_status_cd) == "승인완료" and code_name(s.get(WkActualReq, bad).req_status_cd) == "진행중"


def test_5_4_reject_notifies_requester_and_new_draft(db, world):
    """# 03 5.5·7.3 작업반려: 요청자에게 `WK-APPROVE-RESULT`, 새 작성 행(내 작업에 `반려`로 보인다)."""
    with clock.freeze(NOW):
        rid = make_request(db, world)
        r = act(world.c["pm"], "03-04", "reject", rows_=[{"req_seq": rid}], params={"text": "산출물을 올려 주세요"})
        assert r.status_code == 200, r.text
        a = {x["disp_id"]: x for x in rows(q(world.c["mem"], "03-01"))}["4.5.3"]
        assert a["req_text"] == "반려" and a["is_draft"] is True and a["rate"] == 40
        with db() as s:
            rid_rule = s.scalar(select(NtRule.rule_seq).where(NtRule.rule_cd == "WK-APPROVE-RESULT"))
            n = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rid_rule, NtItem.recipient_seq == world.mem)))
            assert len(n) == 1 and "반려" in n[0].message


# ---------------------------------------------------------------- 03-06 승인 요청 상세


def test_5_6_detail_head_values_history_and_erp_row(db, world):
    """# 03 5.6 머리·값 비교 세 줄(ERP 출처면 `ERP 제안` 넷째 줄)·이력·막힘 문구. 못 보는 프로젝트는 403, 없는 요청은 404."""
    from pms.modules.sy.services import system_user

    with clock.freeze(NOW):
        rid = make_request(db, world)
        c = world.c["pm"]
        world.fx.ncr[world.akey] = ["NCR-2027-0031"]
        r = q(c, "03-06", key={"req_seq": rid})
        assert r.status_code == 200, r.text
        j = r.json()
        h = j["head"]
        assert h["task_name"] == "고압 모듈 용접" and h["disp_id"] == "4.5.3" and h["assignee_name"] == "박서준" and h["approver_name"] == "김도윤"
        assert h["can_decide"] is True and h["after_text"] == "진행" and h["block_text"].startswith("미결 NCR NCR-2027-0031가 있어 100%로")
        vals = j["sheets"]["values"]["rows"]
        assert [v["kind"] for v in vals] == ["계획(현재 계획)", "변경 전(마지막 승인 값)", "변경 후(요청 값)"] and vals[2]["rate"] == 40 and vals[1]["rate"] == 0
        assert [g["action"] for g in j["sheets"]["history"]["rows"]] == ["작성", "승인요청"]
        assert [b["kind"] for b in j["sheets"]["blocks"]["rows"]] == ["미결 NCR"]
        assert world.c["mem"].post(url("03-06"), json={"cond": {}, "key": {"req_seq": rid}}).json()["head"]["can_decide"] is False
        assert q(world.c["out"], "03-06", key={"req_seq": rid}).status_code == 403
        assert q(c, "03-06", key={"req_seq": 99999}).status_code == 404
        # ERP 출처의 넷째 줄
        with db() as s:
            sysu = system_user("시스템(ERP)", session=s)
            e = WkActualReq(pjt_seq=world.pjt, task_seq=world.b, task_key="k", source_cd=code("3040", "ERP 제작 실적", session=s),
                            req_status_cd=code("3030", "진행중", session=s), requester_seq=sysu, approver_seq=world.pm, before_rate=0, act_from=D, rate=30,
                            erp_from=D, erp_rate=30, erp_basis="작업지시 5건 중 2건 완료", req_at=NOW)
            s.add(e)
            s.flush()
            eid = e.req_seq
        j = q(c, "03-06", key={"req_seq": eid}).json()
        assert j["sheets"]["values"]["rows"][3]["kind"] == "ERP 제안" and j["head"]["erp_basis"] == "작업지시 5건 중 2건 완료"


def test_5_6_erp_request_can_be_edited_when_approving(db, world):
    """# 03 5.6 ERP 출처 요청은 승인자가 값을 고쳐 승인(이력 `승인자 수정`). 담당자 출처는 고칠 수 없다(409)."""
    from pms.modules.sy.services import system_user

    with clock.freeze(NOW):
        with db() as s:
            sysu = system_user("시스템(ERP)", session=s)
            e = WkActualReq(pjt_seq=world.pjt, task_seq=world.a, task_key=world.akey, source_cd=code("3040", "ERP 제작 실적", session=s),
                            req_status_cd=code("3030", "진행중", session=s), requester_seq=sysu, approver_seq=world.pm, before_rate=0, act_from=date(2026, 12, 22),
                            rate=75, erp_rate=75, req_at=NOW)
            s.add(e)
            s.flush()
            eid = e.req_seq
        r = act(world.c["pm"], "03-06", "approve", key={"req_seq": eid}, params={"edit_rate": 70})
        assert r.status_code == 200, r.text
        with db() as s:
            req = s.get(WkActualReq, eid)
            assert req.rate == 70 and req.erp_rate == 75 and req.edited_by_approver_yn is True and s.get(WbTask, world.a).done_rate == 70
        rid = make_request(db, world, task=world.b, af=date(2027, 1, 5), rate=20)
        assert act(world.c["pm"], "03-06", "approve", key={"req_seq": rid}, params={"edit_rate": 10}).status_code == 409
        assert act(world.c["pm"], "03-06", "reject", key={"req_seq": rid}, params={"text": ""}).status_code == 422
        assert act(world.c["pm"], "03-06", "reject", key={"req_seq": rid}, params={"text": "다시"}).status_code == 200


# ---------------------------------------------------------------- 03-07 실적 탭


def test_5_7_actual_tab_modes_and_current_values(db, world):
    """# 03 5.7 누가 무엇을 하나: 담당자 = 입력 열림(`담당자`), PM = 열림(`승인자`), 그 밖 = 잠김. 현재 값(상태·계획 진척률·예상 완료)과 Over-run·이력."""
    with clock.freeze(NOW):
        k = {"task_seq": world.a}
        h = {w: q(world.c[w], "03-07", key=k).json()["head"] for w in ("mem", "pm", "other")}
        assert (h["mem"]["input_mode"], h["mem"]["can_edit"]) == ("담당자", True)
        assert (h["pm"]["input_mode"], h["pm"]["can_edit"]) == ("승인자", True)
        assert (h["other"]["input_mode"], h["other"]["can_edit"]) == ("", False)
        m = h["mem"]
        assert m["task_label"] == "4.5.3 고압 모듈 용접" and code_name(m["status_cd"]) == "지연" and m["delay_days"] == 18 and m["plan_rate"] == 33.3
        assert m["approved_rate"] == 0 and m["act_from"] is None
        assert q(world.c["out"], "03-07", key=k).status_code == 403
        assert q(world.c["mem"], "03-07", key={"task_key": world.akey}).json()["head"]["task_seq"] == world.a  # task_key로도 연다
        # 요약 행: 입력 없이 건수·계획 진척률만
        s_ = q(world.c["mem"], "03-07", key={"task_seq": world.mod}).json()["head"]
        assert s_["can_edit"] is False and s_["leaf_total"] == 4 and s_["leaf_done"] == 1 and s_["plan_rate"] == 50.0


def test_5_7_save_by_assignee_creates_draft_and_by_pm_approves_at_once(db, world):
    """# 03 5.7 `저장`: 담당자 = 작성 행(출처 담당자), PM = 출처 `PM 입력` 요청을 만들어 바로 승인(이력 `본인 입력 승인`), 그 밖 = 403. 진행 중 요청이 있으면 잠겨 409."""
    k = {"task_seq": world.a}
    head = lambda **kw: {"task_seq": world.a, "act_from": "2026-12-21", "act_to": None, "rate": 30, "memo": "메모", "_state": "U", **kw}  # noqa: E731
    with clock.freeze(NOW):
        r = world.c["mem"].post(url("03-07", "save"), json={"head": head(), "sheets": {}})
        assert r.status_code == 200, r.text
        with db() as s:
            req = s.scalars(select(WkActualReq).where(WkActualReq.task_seq == world.a)).one()
            assert code_name(req.req_status_cd) == "작성" and code_name(req.source_cd) == "담당자" and req.memo == "메모"
            assert s.get(WbTask, world.a).done_rate == 0
        h = q(world.c["mem"], "03-07", key=k).json()["head"]
        assert (h["act_from"], h["rate"], h["memo"]) == ("2026-12-21", 30, "메모")  # 작성 값이 입력 칸에 보인다
        assert world.c["other"].post(url("03-07", "save"), json={"head": head(), "sheets": {}}).status_code == 403
        bad = world.c["mem"].post(url("03-07", "save"), json={"head": head(rate=150), "sheets": {}})
        assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "rate"
        # PM 입력: 작성 행과 별개로 승인완료 요청 + WBS 반영
        r = world.c["pm"].post(url("03-07", "save"), json={"head": head(rate=50), "sheets": {}})
        assert r.status_code == 200 and "바로 승인" in r.json()["message"]
        with db() as s:
            pm_req = s.scalars(select(WkActualReq).where(WkActualReq.task_seq == world.a, WkActualReq.source_cd == code("3040", "PM 입력"))).one()
            assert code_name(pm_req.req_status_cd) == "승인완료" and s.get(WbTask, world.a).done_rate == 50
        # 진행 중 요청이 있으면 입력이 잠긴다
        make_request(db, world, task=world.b, af=date(2027, 1, 5), rate=10)
        assert world.c["mem"].post(url("03-07", "save"), json={"head": {**head(), "task_seq": world.b}, "sheets": {}}).status_code == 409
        locked = q(world.c["mem"], "03-07", key={"task_seq": world.b}).json()["head"]
        assert locked["can_edit"] is False and locked["pending_text"].startswith("승인 대기 중 (2027-01-08)")


def test_5_7_gate_task_is_locked_and_start_request_buttons(db, world):
    """# 03 5.7 게이트 작업이면 입력·버튼이 모두 꺼지고 `게이트 심사로 완료됩니다.`(저장 409). `작업시작`·`승인요청` 버튼은 서버가 같은 검사를 한다."""
    with clock.freeze(NOW):
        k = {"task_seq": world.a}
        c = world.c["mem"]
        assert act(c, "03-07", "start", key=k).status_code == 200
        assert q(c, "03-07", key=k).json()["head"]["approved_from"] == "2027-01-08"
        assert act(c, "03-07", "request", key=k).status_code == 409  # 작성 행이 없다
        c.post(url("03-07", "save"), json={"head": {"task_seq": world.a, "act_from": "2027-01-08", "act_to": None, "rate": 5, "_state": "U"}, "sheets": {}})
        assert act(c, "03-07", "request", key=k, params={"after_text": "시작"}).status_code == 200
        world.fx.gates.add(world.b)
        gh = q(c, "03-07", key={"task_seq": world.b}).json()["head"]
        assert gh["msg"] == "게이트 심사로 완료됩니다." and gh["can_edit"] is False
        r = c.post(url("03-07", "save"), json={"head": {"task_seq": world.b, "act_from": "2027-01-08", "act_to": None, "rate": 5, "_state": "U"}, "sheets": {}})
        assert r.status_code in (403, 409)  # 게이트 작업은 입력 역할 자체가 없다(403) 또는 대상 검사(409)


def test_5_7_comment_button_calls_04(db, world, monkeypatch):
    """# 03 5.7 댓글: 04 `comment_add`(주인 종류 `TASK`)."""
    from tests.pj.pjkit import patch

    calls = []
    patch(monkeypatch, "gr", comment_add=lambda s, **kw: calls.append(kw) or {"comment_seq": 5})
    with clock.freeze(NOW):
        r = act(world.c["mem"], "03-07", "comment", key={"task_seq": world.a}, params={"body": "자재가 늦어집니다"})
        assert r.status_code == 200 and calls[0]["owner_kind"] == "TASK" and calls[0]["owner_key"] == str(world.a) and calls[0]["body"] == "자재가 늦어집니다"
        assert act(world.c["out"], "03-07", "comment", key={"task_seq": world.a}, params={"body": "x"}).status_code == 403
