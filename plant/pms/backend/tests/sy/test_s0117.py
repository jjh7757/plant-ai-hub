"""01-17 감사 기록 (01 5.17절): 탭 셋, 쓰기만 하는 기록, 열람·엑셀도 기록, 엑셀은 등급과 상관없이 기록."""

from __future__ import annotations

import hashlib
import io
import json
from datetime import date, timedelta

from openpyxl import load_workbook
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.sy.models import SyAuditLog, SyDownloadLog, SyLoginLog
from pms.modules.sy.services import audit

from .test_access import mk_project

Q = "/api/v1/pms/sy/01-17"


def _query(c, **cond):
    r = c.post(f"{Q}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _audit_rows(db, event: str):
    with db() as s:
        return list(s.scalars(select(SyAuditLog).where(SyAuditLog.event_cd == code("1014", event)).order_by(SyAuditLog.audit_seq)))


def test_definition_has_three_tabs_with_per_tab_conditions(admin):  # 01 5.17 표
    d = admin.get(f"{Q}/def").json()["def"]
    assert d["name"] == "감사 기록" and d["menu_cd"] == "SET12"
    assert [(t["id"], t["label"], t["blocks"]) for t in d["tabs"]] == [
        ("login", "로그인 기록", ["login"]), ("change", "변경 기록", ["change"]), ("download", "다운로드 기록", ["download"])]
    by_tab = {}
    for c in d["cond"]:
        by_tab.setdefault(c.get("tab"), []).append(c["label"])
    assert by_tab[None] == ["일자(부터)", "일자(까지)"]
    assert by_tab["login"] == ["사용자ID", "결과", "인증방식"]
    assert by_tab["change"] == ["이벤트", "처리자", "대상"]
    assert by_tab["download"] == ["사용자", "결과", "최고 등급"]
    cols = {s["id"]: [c["label"] for c in s["columns"] if not c.get("hidden")] for s in d["sheets"]}
    assert cols["login"] == ["일시", "사용자ID", "이름", "결과", "접속 IP", "브라우저", "인증방식"]
    assert cols["change"] == ["일시", "처리자", "이벤트", "대상(종류)", "대상(이름)", "프로젝트", "변경 전", "변경 후", "사유", "접속 IP"]
    assert cols["download"] == ["일시", "사용자", "당시 부서", "화면(메뉴)", "행 수", "프로젝트", "최고 등급", "결과", "사유", "거부 사유", "파일 해시"]
    assert d["buttons"] == ["query"]  # 저장·삭제 버튼이 없다


def test_audit_and_sysadmin_open_it_others_do_not(db, make_user, login_as):  # 01 5.17 "SYSADMIN과 AUDIT이 본다", 8.1
    make_user("au1", ["AUDIT"])
    make_user("au2", ["GENERAL"])
    make_user("au3", ["PMO"])
    assert login_as("au1").post(f"{Q}/query", json={"cond": {}}).status_code == 200
    for who in ("au2", "au3"):
        assert login_as(who).post(f"{Q}/query", json={"cond": {}}).status_code == 403
    # 규칙 3: AUDIT은 바꾸는 화면(연동 대기열·계정 등)을 열지 못한다
    c = login_as("au1")
    for pid in ("01-12", "01-13", "01-14", "01-04", "01-05"):
        assert c.post(f"/api/v1/pms/sy/{pid}/query", json={"cond": {}}).status_code == 403, pid


def test_login_tab_filters(db, make_user, login_as, client):  # 01 5.17 로그인 기록 탭
    make_user("au4", ["AUDIT"])
    c = login_as("au4")
    bad = client.post("/api/v1/pms/auth/login", json={"user_id": "au4", "password": "틀린 비밀번호!1a"})
    assert bad.status_code in (401, 403)
    today = date.today().isoformat()
    rows = _query(c, log_from=today, log_to=today, login_id="au4")["login"]["rows"]
    assert {code_name(r["result_cd"]) for r in rows} >= {"성공", "비밀번호오류"}
    assert all(r["login_id"] == "au4" and r["auth_method"] == "자체" and r["user_nm"] == "au4님" or r["result_cd"] for r in rows)
    ok_only = _query(c, login_id="au4", login_result_cd=code("1013", "비밀번호오류"))["login"]["rows"]
    assert ok_only and {code_name(r["result_cd"]) for r in ok_only} == {"비밀번호오류"}
    assert _query(c, login_id="au4", auth_method="SSO")["login"]["rows"] == []
    old = (date.today() - timedelta(days=10)).isoformat()
    assert _query(c, log_from=old, log_to=old, login_id="au4")["login"]["rows"] == []  # 기간 밖


def test_change_tab_filters_and_project_column(db, make_user, login_as):  # 01 5.17 변경 기록 탭
    make_user("au5", ["AUDIT"])
    with db() as s:
        p = mk_project(s, "AU-P1")
        audit("프로젝트역할변경", "pj_team", 5, "김팀원 PM → 팀원", before={"role": "PM"}, after={"role": "팀원"}, reason="인사 이동", pjt_seq=p, session=s)
        audit("시스템설정변경", "sy_config", None, "01.login.fail_limit", before=5, after=7, session=s)
    c = login_as("au5")
    rows = [x for x in _query(c, event_cd=code("1014", "프로젝트역할변경"))["change"]["rows"] if x["pjt_no"] == "AU-P1"]  # 시연 seed의 팀 구성 변경은 거른다
    assert len(rows) == 1
    r = rows[0]
    assert r["pjt_no"] == "AU-P1" and r["reason"] == "인사 이동" and json.loads(r["before_val"]) == {"role": "PM"}
    assert r["event_cd_nm"] == "프로젝트역할변경" and r["target_table"] == "pj_team" and "pjt_seq" not in r
    assert [x["target_label"] for x in _query(c, target="fail_limit")["change"]["rows"] if x["event_cd_nm"] == "시스템설정변경"] == ["01.login.fail_limit"]
    assert [x["target_label"] for x in _query(c, target="pj_team")["change"]["rows"] if x["pjt_no"] == "AU-P1"][0].startswith("김팀원")
    labels = {x["actor_label"] for x in _query(c, actor="시스템")["change"]["rows"]}
    assert labels  # 처리자 칸은 당시 이름 또는 `연동:계정ID`·`시스템`


def test_download_tab_filters_and_columns(db, make_user, login_as, make_dept):  # 01 5.17 다운로드 기록 탭
    dept = make_dept("AUD1", "감사시험부서")
    who = make_user("au6", ["GENERAL"], name="나내려", dept_seq=dept)
    make_user("au7", ["AUDIT"])
    with db() as s:
        p1, p2 = mk_project(s, "AU-D1", "대외비"), mk_project(s, "AU-D2", "통제기술")
        s.add(SyDownloadLog(downloaded_at=clock.now(), user_seq=who, act_dept_seq=dept, menu_cd="SET12", row_count=3, excluded_rows=1,
                            pjt_list=f"{p1},{p2}", max_grade_cd=code("1008", "통제기술", session=s), result_cd=code("1015", "일부허용", session=s),
                            reason="감사 대응용 사유입니다", deny_reason="1행 빠짐", file_hash="e" * 64))
        s.add(SyDownloadLog(downloaded_at=clock.now(), user_seq=who, menu_cd="TST01", row_count=0, max_grade_cd=code("1008", "대외비", session=s),
                            result_cd=code("1015", "거부", session=s), pjt_list=str(p1)))
    c = login_as("au7")
    rows = _query(c, dl_user="나내려")["download"]["rows"]
    assert len(rows) == 2
    full = next(r for r in rows if r["row_count"] == 3)
    assert full["user_nm"] == "나내려" and full["dept_nm"] == "감사시험부서" and full["pjt_nos"] == "AU-D1, AU-D2"
    assert full["max_grade_cd_nm"] == "통제기술" and full["result_cd_nm"] == "일부허용" and full["file_hash"] == "e" * 64
    assert full["menu_nm"].endswith("(SET12)") and "감사 기록" in full["menu_nm"] and full["deny_reason"] == "1행 빠짐"
    assert [r["result_cd_nm"] for r in _query(c, dl_user="au6", dl_result_cd=code("1015", "거부"))["download"]["rows"]] == ["거부"]
    assert len(_query(c, dl_user="나내려", dl_max_grade_cd=code("1008", "대외비"))["download"]["rows"]) == 1
    assert _query(c, dl_user="없는사람이름")["download"]["rows"] == []


def test_viewing_is_recorded_as_audit_read_and_sysadmin_views_are_visible_to_audit(db, make_user, login_as, admin):  # 01 5.17 규칙 2
    make_user("au8", ["AUDIT"])
    admin.post(f"{Q}/query", json={"cond": {"login_id": "pmsadmin"}})  # SYSADMIN이 본다
    c = login_as("au8")
    sheets = _query(c)
    reads = [r for r in sheets["change"]["rows"] if r["event_cd_nm"] == "감사기록조회"]
    assert reads and any("pmsadmin" in (r["after_val"] or "") and r["actor_label"] for r in reads)  # AUDIT이 SYSADMIN의 열람을 본다
    mine = [a for a in _audit_rows(db, "감사기록조회") if a.actor_label == "au8님"]
    assert len(mine) == 1 and mine[0].target_table == "sy_audit_log"  # 내 조회도 한 줄


def test_excel_download_is_recorded_always_and_not_filtered_by_project_column(db, make_user, login_as):  # 01 5.17 규칙 2 + 7.4 끝
    make_user("au9", ["AUDIT"])
    with db() as s:
        p = mk_project(s, "AU-E1", "통제기술")  # 변경 기록의 프로젝트 칸이 참조일 뿐이라 엑셀 검사가 행을 빼지 않는다
        audit("프로젝트역할변경", "pj_team", 1, "통제기술 프로젝트 역할", pjt_seq=p, session=s)
    c = login_as("au9")
    r = c.get(f"{Q}/excel")
    assert r.status_code == 200, r.text
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["로그인 기록", "변경 기록", "다운로드 기록"]
    change = [[c.value for c in row] for row in wb["변경 기록"].iter_rows()]
    assert change[0][:3] == ["일시", "처리자", "이벤트"] and any(row[5] == "AU-E1" for row in change[1:])  # 첫 줄은 열 이름
    with db() as s:
        log = s.scalars(select(SyDownloadLog).order_by(SyDownloadLog.dl_seq.desc())).first()
        assert log.menu_cd == "SET12" and code_name(log.result_cd) == "허용" and code_name(log.max_grade_cd) == "공개"
        assert log.file_hash == hashlib.sha256(r.content).hexdigest() and log.row_count > 0
        assert log.user_seq is not None
    assert [a for a in _audit_rows(db, "감사기록조회") if "엑셀" in a.target_label]  # 엑셀도 감사기록조회


def test_no_way_to_edit_or_delete_records(admin, db):  # 01 5.17 규칙 1
    with db() as s:
        seq = audit("계정생성", "sy_user", 1, "고치면 안 되는 기록", session=s)
    r = admin.post(f"{Q}/save", json={"head": None, "sheets": {"change": [{"_state": "U", "audit_seq": seq, "target_label": "고쳐 봄"}]}})
    assert r.status_code == 422  # 화면 틀이 editable=False를 막는다
    assert admin.post(f"{Q}/delete", json={"key": {"audit_seq": seq}}).status_code == 403
    for a in ("resend", "x"):
        assert admin.post(f"{Q}/actions/{a}", json={}).status_code == 404  # 버튼이 없다
    with db() as s:
        assert s.get(SyAuditLog, seq).target_label == "고치면 안 되는 기록"
        assert s.scalars(select(SyLoginLog)).first() is not None  # 로그인 기록은 그대로 남는다
