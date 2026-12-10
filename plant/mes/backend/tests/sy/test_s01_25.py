"""01-25 감사기록조회 (MES 01 5.25절, 7.15절, 8.6절 관리 권한의 분리) — 탭 여섯, 읽기만, AUDIT·SYSADMIN, 엑셀은 AUDIT만."""

from __future__ import annotations

import json

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.sy.models import SyAccountChangeLog, SyAuthChangeLog, SyPopLoginLog, SyUserGroup
from mes.modules.sy.services import account_log, auth_log

P = "/api/v1/mes/sy/01-25"


def _cond(**kw):
    d = clock.today().isoformat()
    return {"log_from": d, "log_to": d, **kw}


def _q(c, **kw):
    r = c.post(f"{P}/query", json={"cond": _cond(**kw)})
    assert r.status_code == 200, r.text
    return {k: v["rows"] for k, v in r.json()["sheets"].items()}


def test_def_tabs_and_columns(admin):  # 5.25 탭 여섯과 열
    d = admin.get(f"{P}/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["로그인", "POP 로그인", "프로그램 사용", "계정 변경", "권한 변경", "데이터 변경"]
    cols = {s["id"]: [c["label"] for c in s["columns"] if not c.get("hidden")] for s in d["sheets"]}
    assert cols["login"] == ["로그인일시", "입력한 사용자ID", "사용자", "부서", "접속 IP", "결과", "로그아웃일시", "로그아웃구분"]
    assert cols["pop"][:3] == ["시도일시", "단말", "작업반"] and "내/외부(소속업체)" in cols["pop"]
    assert cols["use"] == ["일시", "경로", "사용자·작업자", "화면ID", "화면명", "동작", "건수", "조회조건 요약", "접속 IP·단말"]
    assert "변경 내용" in cols["acct"] and "프로세스메뉴·화면·기능" in cols["auth"] and "행 키" in cols["data"]
    assert d["buttons"] == ["query"] and not d["actions"]  # 기록은 쓰기만 한다: 고치거나 지우는 버튼 없음
    assert {c["name"]: c.get("tab") for c in d["cond"]}["pop_term"] == "pop"


def test_tabs_show_records(admin, db, make_user, login_as):  # 각 탭이 그 기록을 보인다
    make_user("t25u", ["VIEWER"])
    login_as("t25u")  # 로그인 기록
    login = _q(admin, login_user="t25u")["login"]
    assert login and login[0]["input_user_id"] == "t25u" and login[0]["result_nm"] == "성공"
    assert "t25u" in login[0]["user_nm"] and "dept_nm" in login[0]  # 시험 사원의 부서 T900은 수신본에 없다
    from fastapi.testclient import TestClient

    bad = TestClient(admin.app).post("/api/v1/mes/auth/login", json={"user_id": "t25u", "password": "wrong!pass9"})
    assert bad.status_code == 401
    fails = _q(admin, login_user="t25u", login_fail_only=True)["login"]
    assert [x["result_nm"] for x in fails] == ["비밀번호오류"]
    with db() as s:
        s.add(SyPopLoginLog(attempt_at=clock.now(), input_emp_no="X999", result=code("1503", "없는작업자", session=s),
                            client_ip="10.0.0.9"))
        account_log(s, "생성", "사용자", 1, {"user_id": ["", "t25x"]})
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "VIEWER")).one()
        auth_log(s, "수정", "그룹", group_seq=g.group_seq, values=(False, True, True, False),
                 detail={"can_excel": [False, True]})
    sh = _q(admin)
    pop = next(x for x in sh["pop"] if x["input_emp_no"] == "X999")
    assert pop["term_nm"] == "(등록되지 않은 기기)" and pop["result_nm"] == "없는작업자"
    acct = next(x for x in sh["acct"] if x["detail"] and "t25x" in x["detail"])
    assert acct["work_kind_nm"] == "생성" and acct["target_nm"].startswith("사용자")
    auth = next(x for x in sh["auth"] if x["group_nm"] and "VIEWER" in x["group_nm"])
    assert auth["auth_set_kind_nm"] == "그룹" and auth["can_excel"] is True and "→" in auth["detail"]
    use = [x for x in sh["use"] if x["program_id"] == "01-25"]
    assert {x["action_nm"] for x in use} >= {"조회"}  # 이 화면을 조회한 것도 남는다
    data = _q(admin, data_table="if_outbox")["data"]
    assert all(x["table_name"] == "if_outbox" for x in data)
    _ = (SyAccountChangeLog, SyAuthChangeLog, json)


def test_period_required(admin):
    assert admin.post(f"{P}/query", json={"cond": {}}).status_code == 422


def test_audit_reads_and_exports(make_user, login_as):  # 8.1 01-25: AUDIT R(읽기·엑셀)
    make_user("t25a", ["AUDIT"])
    c = login_as("t25a")
    d = c.get(f"{P}/def").json()
    assert d["auth"]["can_read"] and d["auth"]["can_excel"] and not d["auth"]["can_rw"]
    x = c.get(f"{P}/excel", params={"cond": json.dumps(_cond())})
    assert x.status_code == 200 and x.content[:2] == b"PK"


def test_sysadmin_reads_but_no_excel(make_user, login_as):  # SYSADMIN r(읽기만) — 엑셀은 AUDIT만
    make_user("t25s", ["SYSADMIN"])
    c = login_as("t25s")
    assert c.post(f"{P}/query", json={"cond": _cond()}).status_code == 200
    assert c.get(f"{P}/excel", params={"cond": json.dumps(_cond())}).status_code == 403


def test_other_groups_403(make_user, login_as):  # 다른 그룹은 끔
    make_user("t25p", ["PRODCTL"])
    make_user("t25q", ["QAMGR"])
    assert login_as("t25p").get(f"{P}/def").status_code == 403
    assert login_as("t25q").post(f"{P}/query", json={"cond": _cond()}).status_code == 403


def test_audit_cannot_open_changing_screens(make_user, login_as):  # 8.6 AUDIT는 바꾸는 화면을 열지 못한다
    make_user("t25b", ["AUDIT"])
    c = login_as("t25b")
    for pid, mod in (("01-26", "sy"), ("01-30", "if")):
        assert c.get(f"/api/v1/mes/{mod}/{pid}/def").status_code == 403
    assert c.post("/api/v1/mes/if/01-32/actions/resend", json={"rows": [{"outbox_seq": 1}]}).status_code == 403


def test_limit_notice_names_cut_tabs(admin, make_user, login_as, monkeypatch):  # 5.25: 한도에서 잘린 탭을 머리에 알린다
    from mes.modules.sy.screens import s01_25

    for i in range(3):
        make_user(f"t25c{i}", ["VIEWER"])
        login_as(f"t25c{i}")  # 로그인 기록이 여러 줄
    body = {"cond": _cond()}
    r = admin.post(f"{P}/query", json=body).json()
    assert r["head"]["limit_notice"] == ""
    monkeypatch.setattr(s01_25, "LIMIT", 2)
    r = admin.post(f"{P}/query", json=body).json()
    assert len(r["sheets"]["login"]["rows"]) == 2
    note = r["head"]["limit_notice"]
    assert "[로그인" in note and "2건을 넘어 앞의 2건만 보입니다" in note and "기간을 좁히십시오" in note
