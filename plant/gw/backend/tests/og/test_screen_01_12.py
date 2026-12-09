"""01 5.12 01-12 조직수신현황 — 조회·저장(부서 숨김만)·권한·Jump."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.og.models import OgDept
from gw.modules.ifm.services import dispatch_due

from tests.ifhelp import signed_post

P = "/api/v1/gw/og/01-12"


def _post(client, bundle, rows, kind="매일"):
    r = signed_post(client, f"/gw/org/{bundle}", {"bundle": bundle, "batch_kind": kind, "rows": rows})
    assert r.status_code == 200, r.text
    return r.json()


def _query(c, key=None):
    r = c.post(P + "/query", json={"cond": {}, **({"key": key, "from": "bundles"} if key else {})})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _admin(make_user, login_as, uid="sysadm"):
    make_user(uid, ["SYSADMIN"])
    return login_as(uid)


def _status(sheets):
    return {r["bundle"]: r for r in sheets["bundles"]["rows"]}


def test_def_5_12(make_user, login_as):  # 5.12: 위 시트 + 탭 3개 + 아래 시트, 버튼은 조회·저장, Jump 두 개
    d = _admin(make_user, login_as).get(P + "/def").json()["def"]
    assert d["name"] == "조직수신현황" and d["kind"] == "설정"
    assert {s["id"] for s in d["sheets"]} == {"bundles", "bu", "dept", "emp", "held", "warn"}
    assert [t["label"] for t in d["tabs"]][1:] == ["사업단위", "부서", "사원"]
    assert {j["label"] for j in d["jumps"]} == {"연동대기열조회", "연동내역조회"}
    dept = next(s for s in d["sheets"] if s["id"] == "dept")
    assert [c["name"] for c in dept["columns"] if not c.get("readonly")] == ["gw_hide_yn"]  # 그룹웨어 칸은 이것 하나


def test_status_never_received_is_late_5_12(make_user, login_as):  # 받은 적 없으면 지연(세 묶음 모두)
    st = _status(_query(_admin(make_user, login_as)))
    assert [st[b]["status"] for b in ("biz-units", "depts", "employees")] == ["지연", "지연", "지연"]
    assert st["depts"]["last_at"] is None and st["depts"]["name"] == "부서"


def test_counts_status_and_daily_time_5_12(client, make_user, login_as, row_bu, row_dept, row_emp):  # 건수, 마지막 수신, 오늘 받은·건너뛴 행, 매일 송신 수신
    _post(client, "biz-units", [row_bu("TB9")])
    _post(client, "depts", [row_dept("TD9", bu="TB9")], kind="즉시")
    _post(client, "depts", [row_dept("TD9", bu="TB9")], kind="즉시")  # 같은 changed_at: 건너뜀
    _post(client, "employees", [row_emp("T9201", dept="D310")])
    st = _status(_query(_admin(make_user, login_as)))
    assert st["depts"]["status"] == "정상" and st["depts"]["last_at"] is not None
    assert (st["depts"]["today_applied"], st["depts"]["today_skipped"]) == (1, 1)
    assert st["depts"]["last_daily_at"] is None  # 즉시 송신만 받았다
    assert st["biz-units"]["last_daily_at"] is not None and st["employees"]["last_daily_at"] is not None
    assert st["depts"]["total_count"] >= 1 and st["employees"]["use_count"] >= 1


def test_status_is_judged_by_latest_bundle_5_12(client, make_user, login_as, row_bu):  # ERP가 차분으로 보낸다(`plant/gw/연동-요청.md` 9번): 세 묶음 가운데 가장 늦은 수신으로 판정, 묶음의 마지막 수신은 따로 보인다
    _post(client, "biz-units", [row_bu("TB9")])
    st = _status(_query(_admin(make_user, login_as)))
    assert st["biz-units"]["last_at"] is not None and st["depts"]["last_at"] is None and st["employees"]["last_at"] is None
    assert [st[b]["status"] for b in ("biz-units", "depts", "employees")] == ["정상", "정상", "정상"]  # 받은 적 없는 묶음도 지연이 아니다


def test_status_late_after_missing_hours_5_12(client, db, make_user, login_as, row_bu):  # 가장 늦은 수신이 26시간을 넘으면 세 묶음 모두 지연
    from gw.modules.ifm.models import IfLog
    _post(client, "biz-units", [row_bu("TB9")])
    c = _admin(make_user, login_as)
    assert _status(_query(c))["biz-units"]["status"] == "정상"
    with db() as s:  # 받은 기록을 27시간 전으로 돌린다(로그인 세션을 건드리지 않으려고 시계 대신 기록을 옮긴다)
        for lg in s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-01")):
            lg.started_at = lg.started_at - timedelta(hours=27)
    st = _status(_query(c))
    assert [st[b]["status"] for b in ("biz-units", "depts", "employees")] == ["지연", "지연", "지연"]


def test_held_rows_and_status_5_12(client, make_user, login_as, row_dept):  # 보류 중 행: 상태 `보류 있음`, 아래 시트에 연동키·사유·기다리는 부모
    _post(client, "depts", [row_dept("TD9", bu="TB9")])
    c = _admin(make_user, login_as)
    st = _status(_query(c))
    assert st["depts"]["held"] == 1 and st["depts"]["status"] == "보류 있음"
    held = _query(c)["held"]["rows"]
    assert len(held) == 1 and held[0]["if_key"] == "부서 TD9" and held[0]["waiting_for"] == "사업단위 TB9"
    # 위 시트의 행을 고르면 아래 시트만 그 묶음 것으로 바뀐다
    only = _query(c, {"bundle": "biz-units"})
    assert set(only) == {"held", "warn"} and only["held"]["rows"] == []
    assert len(_query(c, {"bundle": "depts"})["held"]["rows"]) == 1


def test_recent_warnings_sheet_5_12(client, make_user, login_as, row_dept):  # 최근 경고
    _post(client, "depts", [row_dept("TD9", up="NOPE")])
    c = _admin(make_user, login_as)
    assert _status(_query(c))["depts"]["warn_7d"] == 1
    w = _query(c, {"bundle": "depts"})["warn"]["rows"]
    assert len(w) == 1 and "NOPE" in w[0]["warn_detail"]


def test_tabs_columns_5_12(client, make_user, login_as, row_bu, row_dept, row_emp):  # 탭의 행: 최종 수신일시, 계정(있음·없음·외부직원)
    _post(client, "biz-units", [row_bu("TB9")])
    _post(client, "depts", [row_dept("TD9", bu="TB9", head="T9301")])
    _post(client, "employees", [row_emp("T9301", "신규", dept="TD9")])
    _post(client, "employees", [row_emp("X9301", "외부", dept=None, work_dept="TD9", kind="외부사원", employ="소속외근로자",
                                       grade=None, duty=None, email=None)])
    sh = _query(_admin(make_user, login_as))
    bu = next(r for r in sh["bu"]["rows"] if r["biz_unit_cd"] == "TB9")
    assert bu["received_at"] is not None
    d = next(r for r in sh["dept"]["rows"] if r["dept_cd"] == "TD9")
    assert (d["biz_unit_name"], d["head_name"], d["gw_hide_yn"]) == ("시험사업단위", "신규", False) and d["received_at"]
    emps = {r["emp_no"]: r for r in sh["emp"]["rows"]}
    assert emps["T9301"]["account"] == "있음" and emps["X9301"]["account"] == "외부직원"
    assert emps["T9301"]["email"] == "t9301@example.local"


def test_save_only_hide_flag_5_12(client, db, make_user, login_as, row_bu, row_dept):  # 저장은 부서의 `조직도에서 숨김`만
    _post(client, "biz-units", [row_bu("TB9")])
    _post(client, "depts", [row_dept("TD9", bu="TB9")])
    c = _admin(make_user, login_as)
    row = next(r for r in _query(c)["dept"]["rows"] if r["dept_cd"] == "TD9")
    r = c.post(P + "/save", json={"head": None, "sheets": {"dept": [{**row, "_state": "U", "gw_hide_yn": True, "dept_name": "바꾸려는이름"}]}})
    assert r.status_code == 200, r.text
    with db() as s:
        d = s.scalars(select(OgDept).where(OgDept.dept_cd == "TD9")).one()
        assert d.gw_hide_yn is True and d.dept_name == "시험부서"  # ERP 칸은 안 바뀐다
    # ERP가 다시 보내도 숨김은 그대로(7.5 덮어쓰기)
    _post(client, "depts", [row_dept("TD9", "ERP새이름", bu="TB9", changed_at="2027-02-01T10:00:00")])
    with db() as s:
        d = s.scalars(select(OgDept).where(OgDept.dept_cd == "TD9")).one()
        assert (d.dept_name, d.gw_hide_yn) == ("ERP새이름", True)


def test_save_rejects_add_and_delete_5_12(client, make_user, login_as, row_bu, row_dept):  # 추가·삭제는 ERP에서 오는 것이라 거절
    _post(client, "biz-units", [row_bu("TB9")])
    _post(client, "depts", [row_dept("TD9", bu="TB9")])
    c = _admin(make_user, login_as)
    row = next(r for r in _query(c)["dept"]["rows"] if r["dept_cd"] == "TD9")
    assert c.post(P + "/save", json={"head": None, "sheets": {"dept": [{**row, "_state": "D"}]}}).status_code == 422
    assert c.post(P + "/save", json={"head": None, "sheets": {"dept": [{**row, "dept_cd": "NEW", "_state": "A"}]}}).status_code == 422


def test_permissions_5_12(make_user, login_as, row_emp):  # 8.1: SYSADMIN 읽고쓰기, AUDIT 읽기, APPRADMIN·일반은 못 연다
    make_user("sysadm", ["SYSADMIN"]), make_user("audit1", ["AUDIT"]), make_user("appr1", ["APPRADMIN"]), make_user("gen1")
    assert login_as("appr1").post(P + "/query", json={"cond": {}}).status_code == 403
    assert login_as("gen1").post(P + "/query", json={"cond": {}}).status_code == 403
    a = login_as("audit1")
    assert a.post(P + "/query", json={"cond": {}}).status_code == 200
    assert a.post(P + "/save", json={"head": None, "sheets": {"dept": []}}).status_code == 403  # 읽기만
    assert login_as("sysadm").post(P + "/save", json={"head": None, "sheets": {"dept": []}}).status_code == 200


def test_employee_tab_and_excel_5_12(make_user, login_as):  # 사원 탭은 SYSADMIN·AUDIT만, 엑셀은 SYSADMIN만
    make_user("sysadm", ["SYSADMIN"]), make_user("audit1", ["AUDIT"])
    s, a = login_as("sysadm"), login_as("audit1")
    assert len(_query(s)["emp"]["rows"]) > 0 and len(_query(a)["emp"]["rows"]) > 0
    assert s.get(P + "/excel").status_code == 200
    assert a.get(P + "/excel").status_code == 403


def test_jumps_5_12(client, make_user, login_as, row_dept):  # Jump [연동대기열조회]·[연동내역조회]
    _post(client, "depts", [row_dept("TD9", bu="TB9")])
    c = _admin(make_user, login_as)
    rows = [{"bundle": "depts"}]
    q = c.post(P + "/jump/to_outbox", json={"rows": rows}).json()
    assert q["program_id"] == "01-21" and q["cond"]["if_no"] == "IF-GW-01" and q["cond"]["if_key"] == "부서"
    with_db = c.post("/api/v1/gw/if/01-21/query", json={"cond": q["cond"]}).json()["sheets"]["sheet1"]["rows"]
    assert [r["if_key"] for r in with_db] == ["부서 TD9"]
    lg = c.post(P + "/jump/to_log", json={"rows": rows}).json()
    assert lg["program_id"] == "01-22" and lg["cond"]["if_key"] == "depts"
    got = c.post("/api/v1/gw/if/01-22/query", json={"cond": lg["cond"]}).json()["sheets"]["sheet1"]["rows"]
    assert [r["if_key"] for r in got] == ["depts 1행"]
    assert c.post(P + "/jump/to_log", json={"rows": []}).status_code == 422
