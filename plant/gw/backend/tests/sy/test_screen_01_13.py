"""01-13 코드관리 (01 5.13절, 3.1·3.2절, 7.9절, 8.1절): 조회·저장, 그룹웨어/ERP 구분, 고정 대분류, 번호 규칙, 쓰이는 코드의 삭제 막기. 시연 seed가 있다는 전제다."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from plant_common import codes
from plant_common.codes import code

from gw.modules.sy.models import SyCode, SyCodeMajor, SyDataChangeLog, SyUser

URL = "/api/v1/gw/sy/01-13"


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t13adm", ["SYSADMIN"])
    return login_as("t13adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t13aud", ["AUDIT"])
    return login_as("t13aud")


def majors(c, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["major"]["rows"]


def open_major(c, major_cd):
    r = c.post(URL + "/query", json={"cond": {}, "key": {"major_cd": major_cd}, "from": "major"})
    assert r.status_code == 200, r.text
    return r.json()


def save(c, major=(), minor=(), head=None):
    return c.post(URL + "/save", json={"head": head, "sheets": {"major": list(major), "minor": list(minor)}})


def new_major(cd="1597", name="시험코드", doc="01", **kw):
    return {"_state": "A", "major_cd": cd, "major_name": name, "owner_doc": doc, **kw}


def err_fields(r):
    return {(e["block"], e["row"], e["field"]) for e in r.json()["errors"]}


def test_definition_matches_5_13(sysadm):  # 5.13: 버튼 조회·저장·행삭제, 조회조건, 왼쪽 시트 열, 오른쪽 시트 열
    d = sysadm.get(URL + "/def").json()["def"]
    assert d["buttons"] == ["query", "save", "delete_row"]
    assert [f["label"] for f in d["cond"]] == ["대분류명", "담당 문서", "코드 주인"]
    left = next(s for s in d["sheets"] if s["id"] == "major")
    labels = [f["label"] for f in left["columns"]]
    assert labels[:6] == ["대분류코드", "대분류명", "담당 문서", "코드 주인", "고정", "순서"]
    assert [l for l in labels if l.startswith("추가열")][:3] == ["추가열1 이름", "추가열1 형식", "추가열1 참조"] and len(labels) == 6 + 15
    assert left["select_query"] and d["layout"]["left"] == ["major"]
    minor = next(s for s in d["sheets"] if s["id"] == "minor")
    assert [f["label"] for f in minor["columns"]] == ["소분류코드", "소분류명", "순서", "사용여부", "비고", "최종 수신일시"]
    assert {f["name"] for f in minor["columns"] if f["required"]} == {"code_name"}  # 소분류명★


def test_query_list_and_filters(sysadm):  # 5.13 조회조건: 대분류명 와일드카드, 담당 문서, 코드 주인
    rows = majors(sysadm)
    by = {r["major_cd"]: r for r in rows}
    assert by["1501"]["major_name"] == "사용자상태" and by["1501"]["code_owner"] == "GW" and by["1501"]["is_fixed"] is True
    assert by["2004"]["code_owner"] == "ERP" and by["2004"]["owner_doc"] == "01"
    assert [r["major_cd"] for r in majors(sysadm, {"major_name": "%상태%"})] == ["1501"] + [
        r["major_cd"] for r in rows if "상태" in r["major_name"] and r["major_cd"] != "1501"]
    assert {r["code_owner"] for r in majors(sysadm, {"code_owner": "ERP"})} == {"ERP"}
    assert {r["major_cd"] for r in majors(sysadm, {"code_owner": "ERP"})} >= {"2001", "2006"}
    assert all(r["owner_doc"] == "01" for r in majors(sysadm, {"owner_doc": "01"}))


def test_open_major_with_extra_columns(sysadm):  # 5.13 오른쪽 시트: 대분류의 추가 열(1508 `수준`)이 응답 columns로 온다
    d = open_major(sysadm, "1508")
    assert d["head"]["major_name"] == "등급" and d["head"]["is_fixed"] is True
    cols = d["sheets"]["minor"]["columns"]
    assert [c["label"] for c in cols if c["name"].startswith("attr")] == ["수준"]
    rows = d["sheets"]["minor"]["rows"]
    assert [(r["code_name"], r["attr1"]) for r in rows] == [("공개", "1"), ("사내", "2"), ("대외비", "3"), ("통제기술", "4")]
    assert rows[0]["code_cd"] == "1508001"


def test_erp_codes_are_read_only_and_unused_shown_off(sysadm, db):  # 3.1·5.13: 코드 주인 ERP는 읽기만(409). 7.9: 쓰는 사원이 없는 ERP 소분류는 `사용 안 함`
    d = open_major(sysadm, "2004")
    rows = {r["code_name"]: r for r in d["sheets"]["minor"]["rows"]}
    assert d["head"]["code_owner"] == "ERP" and set(rows) >= {"사원", "대표이사"}
    with db() as s:
        from gw.modules.og.models import OgEmp
        used = {e.grade_cd for e in s.scalars(select(OgEmp)) if e.grade_cd}
    assert all(r["use_yn"] == (r["code_cd"] in used) for r in rows.values())
    row = {**rows["사원"], "_state": "U", "code_name": "신입"}
    r = save(sysadm, minor=[row], head=d["head"])
    assert r.status_code == 409, r.text
    r = save(sysadm, major=[{"_state": "U", "major_cd": "2004", "major_name": "직급2", "owner_doc": "01"}])
    assert r.status_code == 409
    r = save(sysadm, major=[{"_state": "D", "major_cd": "2004", "major_name": "직급", "owner_doc": "01"}])
    assert r.status_code == 409
    with db() as s:
        assert s.get(SyCodeMajor, "2004").major_name == "직급"


def test_fixed_major_name_and_order_only(sysadm, db):  # 5.13: 고정은 이름·순서만 고친다(대분류명·순서 OK, 담당 문서·추가 열·삭제·소분류 추가는 안 됨)
    row = {"_state": "U", "major_cd": "1501", "major_name": "계정상태", "owner_doc": "01", "sort_order": 1777}
    assert save(sysadm, major=[row]).status_code == 200
    with db() as s:
        m = s.get(SyCodeMajor, "1501")
        assert (m.major_name, m.sort_order) == ("계정상태", 1777)
    r = save(sysadm, major=[{**row, "attr1_name": "여분", "attr1_type": "text"}])
    assert r.status_code == 422 and ("major", 0, "attr1_name") in err_fields(r)
    r = save(sysadm, major=[{"_state": "D", "major_cd": "1501", "major_name": "계정상태", "owner_doc": "01"}])
    assert r.status_code == 422 and ("major", 0, "major_cd") in err_fields(r)
    d = open_major(sysadm, "1501")
    rows = d["sheets"]["minor"]["rows"]
    r = save(sysadm, minor=[{"_state": "A", "code_name": "새상태", "use_yn": True}], head=d["head"])
    assert r.status_code == 422 and ("minor", 0, "code_cd") in err_fields(r)
    r = save(sysadm, minor=[{**rows[0], "_state": "D"}], head=d["head"])
    assert r.status_code == 422
    r = save(sysadm, minor=[{**rows[0], "_state": "U", "use_yn": False}], head=d["head"])
    assert r.status_code == 422 and ("minor", 0, "use_yn") in err_fields(r)
    r = save(sysadm, minor=[{**rows[1], "_state": "U", "sort_order": 9}], head=d["head"])  # 순서는 된다
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.get(SyCode, rows[1]["code_cd"]).sort_order == 9


def test_new_major_number_rule_3_1(sysadm, db):  # 3.1: 첫 자리 = 담당 문서, 둘째 자리 5, 끝 두 자리 순번(01~99), 겹치면 안 됨
    ok = save(sysadm, major=[new_major("1597", "시험코드")])
    assert ok.status_code == 200, ok.text
    with db() as s:
        m = s.get(SyCodeMajor, "1597")
        assert (m.code_owner, m.is_fixed, m.owner_doc, m.major_name) == ("GW", False, "01", "시험코드")
    bad = save(sysadm, major=[new_major("2597", "첫자리", "01"), new_major("1697", "둘째자리"), new_major("1500", "순번0"),
                              new_major("15A7", "숫자아님"), new_major("1597", "중복"), new_major("1596", "담당문서없음", "09"),
                              new_major("1595", "사용자상태")])  # 마지막은 이름 중복
    assert bad.status_code == 422
    f = err_fields(bad)
    assert {("major", 0, "major_cd"), ("major", 1, "major_cd"), ("major", 2, "major_cd"), ("major", 3, "major_cd"), ("major", 4, "major_cd"),
            ("major", 5, "owner_doc"), ("major", 6, "major_name")} <= f
    assert save(sysadm, major=[new_major("3541", "문서3코드", "03")]).status_code == 200  # 03의 대분류는 3501~


def test_new_major_attr_definition(sysadm, db):  # 6.5: 추가 열 다섯 개(체크·글·숫자·코드), 코드형은 있는 대분류를 가리킨다
    r = save(sysadm, major=[new_major("1596", "추가열시험", attr1_name="사용구분", attr1_type="code", attr1_ref="9999")])
    assert r.status_code == 422 and ("major", 0, "attr1_ref") in err_fields(r)
    r = save(sysadm, major=[new_major("1596", "추가열시험", attr1_name="값")])
    assert r.status_code == 422 and ("major", 0, "attr1_type") in err_fields(r)
    r = save(sysadm, major=[new_major("1596", "추가열시험", attr1_name="사용구분", attr1_type="code", attr1_ref="1508",
                                      attr2_name="수량", attr2_type="number", attr3_name="여부", attr3_type="check")])
    assert r.status_code == 200, r.text
    d = open_major(sysadm, "1596")
    assert [(c["label"], c["type"]) for c in d["sheets"]["minor"]["columns"] if c["name"].startswith("attr")] == [
        ("사용구분", "code"), ("수량", "text"), ("여부", "check")]


def test_minor_add_code_assigned_and_attr_checked(sysadm, db):  # 5.13: 소분류코드는 대분류 4자리 + 순번 3자리로 저장 때 붙는다. 추가 열 값은 형식을 검사한다
    save(sysadm, major=[new_major("1596", "추가열시험", attr1_name="수량", attr1_type="number", attr2_name="여부", attr2_type="check")])
    head = open_major(sysadm, "1596")["head"]
    r = save(sysadm, minor=[{"_state": "A", "code_name": "가", "use_yn": True, "attr1": "abc"}], head=head)
    assert r.status_code == 422 and ("minor", 0, "attr1") in err_fields(r)
    r = save(sysadm, minor=[{"_state": "A", "code_name": "가", "use_yn": True, "attr1": "12", "attr2": True},
                            {"_state": "A", "code_name": "나", "use_yn": True, "remark": "비고"}], head=head)
    assert r.status_code == 200, r.text
    rows = open_major(sysadm, "1596")["sheets"]["minor"]["rows"]
    assert [(x["code_cd"], x["code_name"], x["attr1"], x["attr2"]) for x in rows] == [("1596001", "가", "12", True), ("1596002", "나", None, None)]
    assert code("1596", "나") == "1596002"  # 코드 캐시가 바로 갱신된다
    dup = save(sysadm, minor=[{"_state": "A", "code_name": "가", "use_yn": True}], head=head)
    assert dup.status_code == 422 and ("minor", 0, "code_name") in err_fields(dup)


def test_used_minor_cannot_be_deleted_but_can_be_turned_off(sysadm, db):  # 5.13: 다른 표가 쓰는 소분류는 지우지 않고 사용여부를 끈다(삭제는 409). 안 쓰는 것은 지워진다
    save(sysadm, major=[new_major("1596", "삭제시험")])
    head = open_major(sysadm, "1596")["head"]
    save(sysadm, minor=[{"_state": "A", "code_name": "쓰임", "use_yn": True}, {"_state": "A", "code_name": "안쓰임", "use_yn": True}], head=head)
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "gwadmin")).one()
        u.user_status = u.user_status  # 영구사용 그대로
        from gw.modules.sy.models import SyJob
        j = s.scalars(select(SyJob)).first()
        j.job_kind = "1596001"  # 코드값 칸 하나가 이 소분류를 가리키게 한다(작업 표의 예약유형)
    rows = {r["code_name"]: r for r in open_major(sysadm, "1596")["sheets"]["minor"]["rows"]}
    r = save(sysadm, minor=[{**rows["쓰임"], "_state": "D"}], head=head)
    assert r.status_code == 409 and "sy_job" in r.json()["message"]
    assert save(sysadm, minor=[{**rows["쓰임"], "_state": "U", "use_yn": False}], head=head).status_code == 200
    assert save(sysadm, minor=[{**rows["안쓰임"], "_state": "D"}], head=head).status_code == 200
    assert [r["code_name"] for r in open_major(sysadm, "1596")["sheets"]["minor"]["rows"]] == ["쓰임"]
def test_in_use_also_sees_codes_inside_text_columns(db):  # 5.13: 환경설정 값·알림 규칙의 수신 역할·로그인 정책의 허용 수단에 글로 든 코드도 쓰는 것으로 본다
    from gw.modules.sy.sys_services import minor_in_use

    with db() as s:
        assert minor_in_use(s, code("1508", "대외비")) is not None  # att.block_download_grade
        assert minor_in_use(s, code("1525", "결재관리자")) is not None  # nt_rule.allowed_roles
        assert minor_in_use(s, code("1505", "E-mail")) is not None  # sy_login_policy.mfa_methods
        assert minor_in_use(s, "1599999") is None


def test_major_delete_rules(sysadm, db):  # 5.13: 쓰이지 않는 그룹웨어 대분류는 지워진다(소분류도 함께). 쓰이면 409
    save(sysadm, major=[new_major("1596", "지울것"), new_major("1595", "쓰일것")])
    head = open_major(sysadm, "1595")["head"]
    save(sysadm, minor=[{"_state": "A", "code_name": "하나", "use_yn": True}], head=head)
    with db() as s:
        from gw.modules.sy.models import SyJob
        s.scalars(select(SyJob)).first().job_kind = "1595001"
    r = save(sysadm, major=[{"_state": "D", "major_cd": "1595", "major_name": "쓰일것", "owner_doc": "01"}])
    assert r.status_code == 409
    assert save(sysadm, major=[{"_state": "D", "major_cd": "1596", "major_name": "지울것", "owner_doc": "01"}]).status_code == 200
    with db() as s:
        assert s.get(SyCodeMajor, "1596") is None


def test_changes_go_to_data_change_log(sysadm, db):  # 5.13: 변경은 데이터 변경 기록에 남는다
    save(sysadm, major=[new_major("1597", "기록시험")])
    head = open_major(sysadm, "1597")["head"]
    save(sysadm, minor=[{"_state": "A", "code_name": "하나", "use_yn": True}], head=head)
    with db() as s:
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name.in_(["sy_code_major", "sy_code"]))))
        assert {(lg.table_name, lg.row_key) for lg in logs} >= {("sy_code_major", "1597"), ("sy_code", "1597001")}
    r = sysadm.get("/api/v1/gw/sy/change-log", params={"program_id": "01-13", "table": "sy_code_major,sy_code", "key": "1597"})
    assert r.status_code == 200 and {x["table"] for x in r.json()["rows"]} == {"sy_code_major", "sy_code"}


def test_permissions_8_1(sysadm, auditor, make_user, login_as):  # 8.1: 시스템 묶음은 SYSADMIN 읽고쓰기, AUDIT 읽기만, 일반 사원은 403
    assert auditor.get(URL + "/def").json()["auth"]["can_rw"] is False
    assert majors(auditor)
    assert "save" not in auditor.get(URL + "/def").json()["def"]["buttons"]
    assert save(auditor, major=[new_major()]).status_code == 403
    make_user("t13gen")
    g = login_as("t13gen")
    assert g.post(URL + "/query", json={"cond": {}}).status_code == 403
    assert save(g, major=[new_major()]).status_code == 403
    assert sysadm.get(URL + "/def").json()["auth"]["can_rw"] is True


def test_optimistic_state_missing_rows(sysadm):  # 지워졌거나 없는 행은 422(row·field)
    r = save(sysadm, major=[{"_state": "U", "major_cd": "1555", "major_name": "없음", "owner_doc": "01"}])
    assert r.status_code == 422 and ("major", 0, "major_cd") in err_fields(r)
    r = save(sysadm, minor=[{"_state": "A", "code_name": "x", "use_yn": True}])
    assert r.status_code == 404  # 왼쪽에서 대분류를 고르지 않았다


def test_csrf_required_on_save(sysadm):  # 7.3: 상태를 바꾸는 요청은 CSRF 토큰이 있어야 한다
    del sysadm.headers["X-CSRF-Token"]
    assert save(sysadm, major=[new_major()]).status_code == 403


def test_error_row_is_request_order(sysadm):  # 2.1: 422의 `row`는 요청의 행 순서(바뀌지 않은 행도 센다)
    r = save(sysadm, major=[majors(sysadm)[0], new_major("2597", "첫자리")])
    assert r.status_code == 422 and err_fields(r) == {("major", 1, "major_cd")}
