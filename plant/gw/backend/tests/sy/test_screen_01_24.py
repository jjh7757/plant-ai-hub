"""01-24 감사기록조회 (01 5.24절, 7.16절, 8.1·8.5절): 탭마다 조회, 탭마다 여는 사람, 제목 가림, 엑셀 AUDIT만, 기록 변경 주소 없음. 시연 seed가 있다는 전제다."""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.ap.models import ApActionLog, ApPrintLog, ApViewLog
from gw.modules.sy.models import SyAccountChangeLog, SyDataChangeLog, SyFunc, SyGroupFuncAuth

URL = "/api/v1/gw/sy/01-24"
WIDE = {"from": "2000-01-01", "to": "2099-12-31"}


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t24aud", ["AUDIT"], name="시험감사")
    return login_as("t24aud")


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t24adm", ["SYSADMIN"], name="시험관리")
    return login_as("t24adm")


def q(c, **cond):
    return c.post(URL + "/query", json={"cond": cond})


def period(prefix, d=WIDE):
    return {f"{prefix}_from": d["from"], f"{prefix}_to": d["to"]}


def test_definition_has_the_ten_tabs_and_columns(auditor):  # 5.24절 표: 탭과 열 이름
    d = auditor.get(URL + "/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["로그인", "프로그램 사용", "계정 변경", "권한 변경", "데이터 변경", "결재 처리", "문서 열람", "문서 인쇄",
                                               "첨부 열람", "연동 계정·인증키"]
    sh = {x["id"]: [c["label"] for c in x["columns"] if not c.get("hidden")] for x in d["sheets"]}
    assert sh["login"] == ["로그인일시", "입력한 사용자ID", "사용자", "부서", "접속 IP", "결과", "2단계인증수단", "로그아웃일시", "로그아웃구분"]
    assert sh["print"] == ["인쇄일시", "결재 문서 ID", "양식", "등급", "사람", "워터마크", "직인 사용번호", "쪽 수", "결과", "거부 사유", "접속 IP"]
    assert "제목" not in sh["print"] and "제목" in sh["view"] and "제목" in sh["action"]  # 5.24절 규칙 2: 인쇄 탭에는 제목 열이 없다
    assert d["buttons"] == ["query", "excel"]


def test_requires_a_period_and_both_ends(auditor):  # 5.24절 일자★
    assert q(auditor).status_code == 422
    r = q(auditor, login_from="2027-01-01")
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "login_to"
    assert q(auditor, login_from="2027-02-01", login_to="2027-01-01").status_code == 422


def test_login_tab_filters_and_fail_only(auditor, make_user, client, db):  # 5.24절 [로그인]: 결과·사용자·☐실패만
    client.post("/api/v1/gw/auth/login", json={"user_id": "t24aud", "password": "틀린비밀번호1!"})
    rows = q(auditor, **period("login")).json()["sheets"]["login"]["rows"]
    assert any(r["input_user_id"] == "t24aud" and r["result_nm"] == "성공" for r in rows)
    assert any(r["input_user_id"] == "t24aud" and r["result_nm"] == "비밀번호오류" for r in rows)
    failed = q(auditor, **period("login"), login_fail_only=True).json()["sheets"]["login"]["rows"]
    assert failed and all(r["result_nm"] != "성공" for r in failed)
    mine = q(auditor, **period("login"), login_user="시험감사").json()["sheets"]["login"]["rows"]
    assert mine and all(r["user_nm"] == "시험감사" for r in mine)


def test_only_asked_tabs_are_returned(auditor):  # 탭의 기간이 들어온 탭만 조회한다
    sheets = q(auditor, **period("prog"), **period("key")).json()["sheets"]
    assert set(sheets) == {"prog", "key"}


def test_own_access_is_logged_in_program_use(auditor):  # 5.24절 규칙 2: 이 화면을 열고 조회한 것도 프로그램 사용 기록에 남는다
    q(auditor, **period("login"))
    rows = q(auditor, **period("prog"), prog_screen="01-24").json()["sheets"]["prog"]["rows"]
    assert {r["action_nm"] for r in rows} >= {"조회"} and all(r["user_nm"] == "시험감사" for r in rows)


def test_account_and_data_tabs(auditor, db, make_user):  # 5.24절 [계정 변경]·[데이터 변경]
    u = make_user("t24tgt", name="대상자")
    with db() as s:
        s.add(SyAccountChangeLog(work_at=datetime(2027, 1, 5, 9), actor_user_seq=None, work_kind=code("1506", "초기화", session=s),
                                 target_kind="사용자", target_seq=u.user_seq, client_ip="1.2.3.4", detail='{"x": 1}'))
        s.add(SyDataChangeLog(table_name="sy_env", row_key="t24", work_kind="수정", changes='{"v": ["1", "2"]}', actor_kind="연동",
                              actor_label="연동:erp-to-gw", created_at=datetime(2027, 1, 5, 9)))
    a = q(auditor, **period("acct"), acct_target="대상자").json()["sheets"]["acct"]["rows"]
    assert len(a) == 1 and a[0]["work_kind_nm"] == "초기화" and a[0]["actor_nm"] == "시스템" and "대상자" in a[0]["target_nm"]
    kinds = q(auditor, **period("acct"), acct_kind=code("1506", "초기화")).json()["sheets"]["acct"]["rows"]
    assert kinds and all(r["work_kind_nm"] == "초기화" for r in kinds)
    d = q(auditor, **period("data"), data_table="sy_env", data_work="수정").json()["sheets"]["data"]["rows"]
    assert any(r["actor"] == "연동:erp-to-gw" and r["row_key"] == "t24" for r in d)  # 처리자: `연동:계정ID`


def test_approval_tabs_are_audit_only(auditor, sysadm):  # 5.24절 규칙 2·8.5절: 결재 처리·문서 열람·문서 인쇄 탭은 보안감사만
    for prefix in ("action", "view", "print"):
        assert q(sysadm, **period(prefix)).status_code == 403
        assert q(auditor, **period(prefix)).status_code == 200
    # 시스템관리자도 다른 탭은 읽는다(8.1절 r)
    assert q(sysadm, **period("login")).status_code == 200


def _action(s, doc_id, grade, title, action="상신", acting=False, orig=None):
    s.add(ApActionLog(acted_at=datetime(2027, 1, 6, 9), doc_seq=900001, doc_id=doc_id, form_seq=1, form_name="시험 양식",
                      sec_grade=code("1508", grade, session=s), title_snap=title, action=code("3504", action, session=s),
                      actor_emp_no="x", actor_label="누구 / 시험부서", acting_yn=acting, orig_emp_no=orig,
                      status_after=code("3501", "진행", session=s), client_ip="10.0.0.9", session_hash="h" * 12))


def test_action_tab_reads_03_and_masks_control_title(auditor, db):  # 5.24절 [결재 처리], 규칙 3: 통제기술 제목은 자격 없으면 ***
    with db() as s:
        _action(s, "GWT-PLAIN", "사내", "보이는 제목", "승인", True, "090011")
        _action(s, "GWT-CTRL", "통제기술", "비밀 제목")
    rows = q(auditor, **period("action"), action_doc="GWT-PLAIN").json()["sheets"]["action"]["rows"]
    assert {"acted_at", "doc_id", "form_name", "sec_grade", "title", "action", "actor_label", "acting_yn", "client_ip"} <= set(rows[0])
    assert rows[0]["title"] == "보이는 제목" and rows[0]["acting_yn"] and rows[0]["orig_label"]  # 대결 여부와 원 결재자
    got = q(auditor, **period("action"), action_doc="GWT-CTRL").json()["sheets"]["action"]["rows"]
    assert got[0]["title"] == "***" and got[0]["sec_grade"] == "통제기술" and got[0]["doc_id"] == "GWT-CTRL"  # 문서 ID·등급은 보인다
    by_kind = q(auditor, **period("action"), action_kind=code("3504", "승인")).json()["sheets"]["action"]["rows"]
    assert by_kind and all(r["action"] == "승인" for r in by_kind)


def test_view_and_print_tabs(auditor, db):  # 5.24절 [문서 열람]·[문서 인쇄]
    with db() as s:
        s.add(ApViewLog(viewed_at=datetime(2027, 1, 6, 9), doc_seq=None, req_key="GW-NONE-1", viewer_emp_no="x", viewer_user_seq=1,
                        relation="없음", path=code("3506", "주소직접", session=s), result=code("3507", "거부", session=s),
                        client_ip="10.0.0.9"))
        s.add(ApPrintLog(printed_at=datetime(2027, 1, 6, 9), doc_seq=900001, doc_id="GWT-PRN", emp_no="x",
                         sec_grade=code("1508", "사내", session=s), options="워터마크", watermark_yn=True, pages=3,
                         result=code("3513", "출력", session=s), client_ip="10.0.0.9"))
    v = q(auditor, **period("view"), view_result=code("3507", "거부")).json()["sheets"]["view"]["rows"]
    assert v and {"viewed_at", "doc_id", "viewer_label", "path", "result", "deny_reason", "client_ip"} <= set(v[0])
    assert any(r["doc_id"] == "GW-NONE-1" and r["result"] == "거부" for r in v)  # 없는 문서는 요청한 값만
    p = q(auditor, **period("print"), print_doc="GWT-PRN").json()["sheets"]["print"]["rows"]
    assert len(p) == 1 and "title" not in p[0] and p[0]["pages"] == 3 and p[0]["watermark_yn"] is True  # 제목 열이 없다


def test_attach_tab_and_key_tab(auditor):  # 5.24절 [첨부 열람]·[연동 계정·인증키]
    assert q(auditor, **period("att")).status_code == 200
    k = q(auditor, **period("key"), key_account="erp-to-gw").json()["sheets"]["key"]["rows"]
    assert all(r["account_id"] == "erp-to-gw" for r in k)


def test_excel_audit_only_with_function(auditor, sysadm, db):  # 5.24절 규칙 2·8.2절: 엑셀은 AUDIT만(SY.AUDIT.EXPORT)
    cond = json.dumps(period("login"))
    r = auditor.get(URL + "/excel", params={"cond": cond})
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert sysadm.get(URL + "/excel", params={"cond": cond}).status_code == 403
    with db() as s:  # 기능권한을 빼면 보안감사도 못 받는다
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "SY.AUDIT.EXPORT")).one()
        for a in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq)):
            s.delete(a)
    assert auditor.get(URL + "/excel", params={"cond": cond}).status_code == 403


def test_records_cannot_be_saved_or_deleted(auditor, sysadm, admin):  # 5.24절 규칙 1: 고치거나 지우는 길이 없다
    for c in (auditor, sysadm, admin):
        assert c.post(URL + "/save", json={"head": None, "sheets": {}}).status_code == 403
        assert c.post(URL + "/delete", json={"key": {"log_seq": 1}}).status_code in (403, 422)
    d = auditor.get(URL + "/def").json()["def"]
    assert not d["actions"] and not d["jumps"] and "save" not in d["buttons"]


def test_general_user_cannot_open(make_user, login_as):  # 8.1절: 일반 사용자는 못 연다
    make_user("t24gen")
    assert q(login_as("t24gen"), **period("login")).status_code == 403
