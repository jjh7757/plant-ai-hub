"""01-05 조직 관리 (01 5.5절 규칙 1~3, 4.4절, 7.7절)."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name

from pms.modules.sy.models import SyAuditLog, SyDept
from pms.modules.sy.org import path_text, dept_rollup

from .test_org_sync import bu, dept, emp, sync

P = "/api/v1/pms/sy/01-05"
IND = "\u3000"


@pytest.fixture()
def org(db):
    """2026-12-10에 `TP1 생산본부 > TP11 용접팀·TP12 제관팀`, 2027-01-05에 용접팀 개명·제관팀 종료·`TP13 제관용접팀` 신설."""
    with clock.freeze(datetime(2026, 12, 10, 9, 0)):
        sync(db, biz_units=[bu("TP", "시험공장")], depts=[dept("TP1", "생산본부", bu_cd="TP"), dept("TP11", "용접팀", up="TP1", bu_cd="TP"),
                                                         dept("TP12", "제관팀", up="TP1", bu_cd="TP")],
             emps=[emp("TP0001", dept_cd="TP11"), emp("TP0002", dept_cd="TP12", grade=("2004004", "과장"))])
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):
        sync(db, depts=[dept("TP11", "용접기술팀", up="TP1", bu_cd="TP"), dept("TP12", "제관팀", up="TP1", bu_cd="TP", use=False),
                        dept("TP13", "제관용접팀", up="TP1", bu_cd="TP")])
    with db() as s:
        return {c: s.scalars(select(SyDept.dept_seq).where(SyDept.dept_cd == c)).one() for c in ("TP1", "TP11", "TP12", "TP13")}


def q(c, cond=None, key=None):
    r = c.post(f"{P}/query", json={"cond": cond or {}, "key": key, "from": "tree" if key else None})
    assert r.status_code == 200, r.text
    return r.json()


def tree(c, **cond):
    return q(c, cond)["sheets"]["tree"]["rows"]


def mine(rows):
    """이 테스트의 부서(`TP…`)와 그 사업부 노드만."""
    out, keep = [], False
    for r in rows:
        if r["level"] == 0:
            keep = r["dept_cd"] == "TP"
        if keep:
            out.append(r)
    return out


def test_5_5_definition_matches_the_design(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert (d["name"], d["menu_cd"], d["layout"]["left"]) == ("조직 관리", "SET02", ["tree"])
    assert [c["label"] for c in d["cond"]] == ["기준일", "종료 부서 보기"] and d["cond"][0]["default"] == "today"
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "부서코드", "부서명", "상위 부서", "사업부", "사용여부", "종료일", "후속 부서", "비고"]
    ro = {f["label"]: bool(f.get("readonly")) for f in d["head"]["fields"] if not f.get("hidden")}
    assert [k for k, v in ro.items() if not v] == ["후속 부서", "비고"]  # 입력은 후속 부서와 비고뿐
    sheets = {s["id"]: s for s in d["sheets"]}
    assert sheets["tree"]["select_query"] is True
    assert [c["label"] for c in sheets["hist"]["columns"] if not c.get("hidden")] == [
        "유효시작일", "유효종료일", "부서명", "상위 부서", "사업부", "사용여부", "원인"]
    assert [c["label"] for c in sheets["members"]["columns"] if not c.get("hidden")] == ["사번", "이름", "직급", "직책", "재직구분"]
    assert [c["label"] for c in sheets["biz"]["columns"] if not c.get("hidden")] == ["사업부코드", "사업부명", "사용여부"]
    assert all(c.get("readonly") for c in sheets["biz"]["columns"] if not c.get("hidden"))
    assert d["buttons"] == ["query", "save"]


def test_5_5_tree_is_drawn_from_the_history_of_the_base_date(admin, org):
    now = mine(tree(admin, base_date="2027-02-01"))
    assert [(r["level"], r["tree_name"], r["use_yn"]) for r in now] == [
        (0, "시험공장", True), (1, IND + "생산본부", True), (2, IND * 2 + "용접기술팀", True), (2, IND * 2 + "제관용접팀", True)]
    assert now[1]["node_id"] == f"D:{org['TP1']}" and now[1]["dept_seq"] == org["TP1"] and now[1]["dept_cd"] == "TP1"
    # 지난 날짜면 그때의 이름·종료 전 부서로
    old = mine(tree(admin, base_date="2026-12-20"))
    names = [r["tree_name"] for r in old]
    assert IND * 2 + "용접팀" in names and IND * 2 + "제관팀" in names and IND * 2 + "용접기술팀" not in names
    # 종료 부서 보기를 켜면 종료 부서가 이름 뒤 (종료)와 함께 나온다
    closed = mine(tree(admin, base_date="2027-02-01", include_closed=True))
    assert [r["tree_name"] for r in closed if "(종료)" in r["tree_name"]] == [IND * 2 + "제관팀 (종료)"]
    assert [r["use_yn"] for r in closed if "(종료)" in r["tree_name"]] == [False]
    # 기준일을 주지 않으면 오늘
    assert mine(tree(admin))[0]["tree_name"] == "시험공장"
    # 시연 부서도 사업부 아래 단계로 나온다(시연 seed): 사업부 > 부서 > 하위 부서
    demo = [r for r in tree(admin) if r["dept_cd"] in ("P1", "D100", "D110")]
    assert [(r["dept_cd"], r["level"]) for r in demo] == [("P1", 0), ("D100", 1), ("D110", 2)]


def test_5_5_query_without_key_fills_left_tree_and_business_units_only(admin, org):
    j = q(admin)
    assert j["head"] is None and set(j["sheets"]) == {"tree", "biz"}
    biz = {r["biz_unit_cd"]: r for r in j["sheets"]["biz"]["rows"]}
    assert biz["TP"]["biz_unit_name"] == "시험공장" and biz["TP"]["use_yn"] is True and {"P1", "P2", "P3", "S1"} <= set(biz)  # 규칙 3


def test_5_5_selecting_a_dept_shows_head_history_and_members(admin, org):
    j = q(admin, {"base_date": "2027-02-01"}, {"node_id": f"D:{org['TP11']}"})
    h = j["head"]
    assert (h["dept_cd"], h["dept_name"], h["up_dept_nm"], h["biz_unit_nm"], h["use_yn"]) == ("TP11", "용접기술팀", "생산본부", "시험공장", True)
    assert h["up_dept_cd"] == "TP1" and h["closed_on"] is None and h["succ_dept_seq"] is None
    assert set(j["sheets"]) == {"hist", "members"}  # 응답에 없는 시트(왼쪽 목록)는 화면이 그대로 둔다
    assert [(r["valid_from"], r["valid_to"], r["dept_name"], r["up_dept_name"], r["biz_unit_name"], r["cause"]) for r in j["sheets"]["hist"]["rows"]] == [
        ("2027-01-05", "9999-12-31", "용접기술팀", "생산본부", "시험공장", "동기화"),
        ("2000-01-01", "2027-01-04", "용접팀", "생산본부", "시험공장", "동기화")]
    assert [(r["emp_no"], r["grade_cd_nm"], r["duty_cd_nm"], r["emp_status_cd_nm"]) for r in j["sheets"]["members"]["rows"]] == [
        ("TP0001", "대리", "팀원", "재직")]
    # 종료 부서: 종료일과 그날의 이력, 기준일의 구성원
    j = q(admin, {"base_date": "2027-02-01"}, {"dept_seq": org["TP12"]})
    assert j["head"]["use_yn"] is False and j["head"]["closed_on"] == "2027-01-05"
    assert [r["use_yn"] for r in j["sheets"]["hist"]["rows"]] == [False, True]
    # 기준일에 그 부서에 속했던 사람
    assert [r["emp_no"] for r in j["sheets"]["members"]["rows"]] == ["TP0002"]
    j = q(admin, {"base_date": "2026-12-20"}, {"dept_seq": org["TP12"]})
    assert j["head"]["use_yn"] is True and j["head"]["dept_name"] == "제관팀"  # 기준일의 이력 값
    # 사업부 노드를 고르면 비어 있다
    j = q(admin, {}, {"node_id": "B:1"})
    assert j["head"] is None and j["sheets"]["members"]["rows"] == [] and j["sheets"]["hist"]["rows"] == []
    assert admin.post(f"{P}/query", json={"cond": {}, "key": {"dept_seq": 999999}}).status_code == 404


# ---------------------------------------------------------------- 규칙 1: 후속 부서

def save(c, dept_seq, succ=None, remark="", **extra):
    j = q(c, {}, {"dept_seq": dept_seq})
    head = {**j["head"], "succ_dept_seq": succ, "remark": remark, **extra}
    return c.post(f"{P}/save", json={"head": head, "sheets": {}})


def test_5_5_rule_1_successor_only_for_closed_depts_and_no_loops(admin, db, org):
    ok = save(admin, org["TP12"], org["TP13"], "제관용접팀으로 통합")
    assert ok.status_code == 200, ok.text
    assert ok.json()["key"] == {"node_id": f"D:{org['TP12']}", "dept_seq": org["TP12"]}
    with db() as s:
        d = s.get(SyDept, org["TP12"])
        assert d.succ_dept_seq == org["TP13"] and d.remark == "제관용접팀으로 통합"
    # 열려 있는 부서에는 넣을 수 없다
    r = save(admin, org["TP11"], org["TP13"])
    assert r.status_code == 409 and "종료된 부서에만" in r.json()["message"]
    # 자기 자신, 순환(TP12 → TP13, TP13을 종료해 TP13 → TP12는 순환)
    assert save(admin, org["TP12"], org["TP12"]).status_code == 409
    with clock.freeze(datetime(2027, 2, 1, 9, 0)):
        sync(db, depts=[dept("TP13", "제관용접팀", up="TP1", bu_cd="TP", use=False)])
    r = save(admin, org["TP13"], org["TP12"])
    assert r.status_code == 409 and "순환" in r.json()["message"]
    # 후속이 다시 종료되면 그 후속을 따라간다(TP12 → TP13 → 새 부서)
    with clock.freeze(datetime(2027, 2, 1, 9, 5)):
        sync(db, depts=[dept("TP14", "새 통합팀", up="TP1", bu_cd="TP")])
    with db() as s:
        new = s.scalars(select(SyDept.dept_seq).where(SyDept.dept_cd == "TP14")).one()
    assert save(admin, org["TP13"], new).status_code == 200
    with db() as s:
        assert path_text(dept_rollup(s, org["TP12"], "현재")) == "생산본부 > 새 통합팀"
    # 후속을 비울 수 있다
    assert save(admin, org["TP12"], None, "").status_code == 200
    with db() as s:
        assert s.get(SyDept, org["TP12"]).succ_dept_seq is None and s.get(SyDept, org["TP12"]).remark is None
    # 없는 부서
    assert save(admin, org["TP12"], 999999).status_code == 404


def test_5_5_rule_2_successor_change_is_audited_and_current_rollup_changes_next_query(admin, db, org):
    with db() as s:
        before = path_text(dept_rollup(s, org["TP12"], "현재"))
        old_path = path_text(dept_rollup(s, org["TP12"], "당시", date(2026, 12, 20)))
    assert before == "생산본부 > 제관팀"
    assert save(admin, org["TP12"], org["TP13"]).status_code == 200
    with db() as s:
        assert path_text(dept_rollup(s, org["TP12"], "현재")) == "생산본부 > 제관용접팀"  # 다음 조회부터 바뀐다
        assert path_text(dept_rollup(s, org["TP12"], "당시", date(2026, 12, 20))) == old_path == "생산본부 > 제관팀"
        ev = s.scalars(select(SyAuditLog).where(SyAuditLog.target_table == "sy_dept", SyAuditLog.target_seq == org["TP12"])).all()
        assert len(ev) == 1 and code_name(ev[0].event_cd) == "후속부서지정" and ev[0].actor_label == "PMS 관리자" and ev[0].actor_kind == "사용자"
        assert "TP13" in ev[0].after_val and ev[0].before_val == '{"succ_dept": null}'
    # 비고만 고치면 후속부서지정 기록을 더 남기지 않는다
    assert save(admin, org["TP12"], org["TP13"], "비고만 수정").status_code == 200
    with db() as s:
        assert len(s.scalars(select(SyAuditLog).where(SyAuditLog.target_table == "sy_dept", SyAuditLog.target_seq == org["TP12"])).all()) == 1
    # 후속을 바꾸면 이전 값이 before에 남는다
    assert save(admin, org["TP12"], org["TP11"], "비고만 수정").status_code == 200
    with db() as s:
        last = s.scalars(select(SyAuditLog).where(SyAuditLog.target_table == "sy_dept", SyAuditLog.target_seq == org["TP12"]).order_by(SyAuditLog.audit_seq.desc())).first()
        assert "TP13" in last.before_val and "TP11" in last.after_val


def test_5_5_only_successor_and_remark_can_be_saved(admin, db, org):
    r = save(admin, org["TP12"], None, "비고", dept_name="바꾼 이름", up_dept_seq=org["TP13"], biz_unit_seq=1, use_yn=True, closed_on="2030-01-01",
             dept_cd="XX")
    assert r.status_code == 200, r.text
    with db() as s:
        d = s.get(SyDept, org["TP12"])
        assert (d.dept_cd, d.dept_name, d.up_dept_seq, d.use_yn, d.remark) == ("TP12", "제관팀", org["TP1"], False, "비고")
        assert d.closed_on == date(2027, 1, 5)
    assert save(admin, org["TP12"], None, "가" * 201).status_code == 422
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 422  # 왼쪽에서 부서를 고르지 않았다


def test_5_5_stale_head_is_a_conflict_and_permissions(admin, db, org, make_user, login_as):
    j = q(admin, {}, {"dept_seq": org["TP12"]})
    stale = {**j["head"], "remark": "먼저 고침", "updated_at": "2020-01-01T00:00:00"}
    assert admin.post(f"{P}/save", json={"head": stale, "sheets": {}}).status_code == 409
    make_user("tgen4", ["GENERAL"])
    c = login_as("tgen4")
    assert c.post(f"{P}/query", json={}).status_code == 403
    assert c.post(f"{P}/save", json={"head": j["head"], "sheets": {}}).status_code == 403
