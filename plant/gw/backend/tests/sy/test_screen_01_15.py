"""01-15 환경설정 (01 5.15절, 3.4절, 7.16절, 8.1절): 노드 트리, 값 형식별 셀, 범위 검사, 비밀 값 가림과 암호화, 변경 기록, [SMTP 시험]. 시연 seed가 있다는 전제다."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from plant_common.codes import code

from gw.core import env, env_bool, env_int
from gw.modules.nt.models import NtMail
from gw.modules.sy.models import SyDataChangeLog, SyEnv

URL = "/api/v1/gw/sy/01-15"


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t15adm", ["SYSADMIN"])
    return login_as("t15adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t15aud", ["AUDIT"])
    return login_as("t15aud")


def nodes(c):
    r = c.post(URL + "/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["head"] is None
    return [n["node_path"] for n in d["sheets"]["node"]["rows"]]


def items(c, node):
    r = c.post(URL + "/query", json={"cond": {}, "key": {"node_path": node}, "from": "node"})
    assert r.status_code == 200, r.text
    return {x["env_key"]: x for x in r.json()["sheets"]["env"]["rows"]}


def save(c, rs):
    return c.post(URL + "/save", json={"head": None, "sheets": {"env": rs}})


def upd(row, value, **kw):
    return {**row, "_state": "U", "env_value": value, **kw}


def err(r):
    return [(e["block"], e["row"], e["field"], e["message"]) for e in r.json()["errors"]]


def test_definition_matches_5_15(sysadm):  # 5.15: 버튼 조회·저장·[SMTP 시험], 왼쪽 트리, 시트 열(환경설정명·값·설명·최종 수정자·일시)
    d = sysadm.get(URL + "/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and [(a["id"], a["label"]) for a in d["actions"]] == [("smtp_test", "SMTP 시험")]
    env_sheet = next(s for s in d["sheets"] if s["id"] == "env")
    shown = [c for c in env_sheet["columns"] if not c["hidden"]]
    assert [c["label"] for c in shown] == ["환경설정명", "환경설정값", "설명", "최종 수정자", "최종 수정일시"]
    assert {c["label"] for c in shown if c["readonly"]} == {"환경설정명", "설명", "최종 수정자", "최종 수정일시"}  # 값만 고친다
    assert next(c for c in shown if c["name"] == "env_value")["type_from"] == "cell_type"
    assert d["layout"]["left"] == ["node"]


def test_tree_nodes_5_15(sysadm):  # 5.15: 트리는 운영공통, 계정, 조직도, 대시보드, 첨부, 알림, 연동, 양식·결재선(02), 결재문서(03), ERP 연동(04)
    assert nodes(sysadm) == ["운영공통", "계정", "조직도", "대시보드", "첨부", "알림", "연동", "양식·결재선", "결재문서", "ERP 연동"]
    assert items(sysadm, "운영공통").keys() >= {"sy.company_name", "sy.base_url", "sy.doc_retain_years"}
    assert any(k.startswith("fm.") or k.startswith("al.") for k in items(sysadm, "양식·결재선"))  # 02~04가 같은 표에 자기 노드로 넣은 항목
    assert any(k.startswith("ap.") for k in items(sysadm, "결재문서")) and any(k.startswith("ex.") for k in items(sysadm, "ERP 연동"))
    assert sysadm.post(URL + "/query", json={"cond": {}, "key": {"node_path": "없는노드"}}).status_code == 404


def test_cell_types_by_value_type(sysadm):  # 5.15: 값 칸은 항목 형식(체크·숫자·글·코드·시각·비밀)에 맞는 입력 칸이 된다
    a = items(sysadm, "계정")
    assert a["acct.auto_create"]["cell_type"] == "check" and a["acct.auto_create"]["env_value"] == "1"
    assert a["acct.setup_link_valid_min"]["cell_type"] == "int" and a["acct.setup_link_valid_min"]["env_value"] == "30"
    assert a["acct.login_next_prefixes"]["cell_type"] == "text"
    att = items(sysadm, "첨부")["att.block_download_grade"]
    assert att["cell_type"] == "select" and att["env_value"] == code("1508", "대외비")
    assert [o["label"] for o in att["cell_options"]] == ["공개", "사내", "대외비", "통제기술"]
    body = items(sysadm, "연동")["if.body_log_mode"]
    assert body["cell_type"] == "select" and [o["value"] for o in body["cell_options"]] == ["요약", "전체"]
    smtp = items(sysadm, "알림")["nt.smtp_password"]
    assert smtp["cell_type"] == "text" and smtp["value_type"] == "secret"


def test_save_values_and_audit_columns(sysadm, db):  # 5.15: 값을 저장하면 `env()`가 새 값을 읽는다. 최종 수정자·일시가 채워진다. 같은 값은 바뀌지 않은 것으로 본다
    row = items(sysadm, "조직도")["og.page_size"]
    assert save(sysadm, [upd(row, "100")]).json()["message"] == "저장했습니다(1건)."
    with db() as s:
        assert env_int("og.page_size", 0, session=s) == 100
    again = items(sysadm, "조직도")["og.page_size"]
    assert again["env_value"] == "100" and again["updated_by_nm"] == "시험t15adm" and again["updated_at"]
    assert save(sysadm, [upd(again, "100")]).json()["message"] == "바뀐 내용이 없습니다."
    row = items(sysadm, "조직도")["og.show_external"]
    assert save(sysadm, [upd(row, False)]).status_code == 200
    with db() as s:
        assert env_bool("og.show_external", True, session=s) is False


def test_value_range_checks_5_15(sysadm):  # 5.15: 형식·범위 검사(422, env_value)
    c = items(sysadm, "연동")
    for key, bad in (("if.retry_max", "abc"), ("if.retry_max", "99"), ("if.retry_max", "-1"), ("if.retry_max", "1.5"), ("if.retry_max", ""),
                     ("if.http_timeout_sec", "0"), ("if.body_log_mode", "아무거나"), ("if.erp_base_url", "ftp://x")):
        r = save(sysadm, [upd(c[key], bad)])
        assert r.status_code == 422, (key, bad)
        assert err(r)[0][:3] == ("env", 0, "env_value")
    assert save(sysadm, [upd(c["if.retry_max"], "0"), upd(c["if.erp_base_url"], "https://erp.example.local")]).status_code == 200
    s0 = items(sysadm, "첨부")
    assert save(sysadm, [upd(s0["att.max_file_mb"], "2000")]).status_code == 422
    assert save(sysadm, [upd(s0["att.allowed_ext"], "pdf,exe")]).status_code == 422  # 실행 파일·압축 파일은 받지 않는다(3.4절)
    assert save(sysadm, [upd(s0["att.allowed_ext"], "zip")]).status_code == 422
    assert save(sysadm, [upd(s0["att.block_download_grade"], "9999999")]).status_code == 422
    assert save(sysadm, [upd(s0["att.block_download_grade"], code("1509", "자사"))]).status_code == 422  # 다른 대분류의 코드
    assert save(sysadm, [upd(s0["att.allowed_ext"], "PDF, .Png")]).status_code == 200
    assert items(sysadm, "첨부")["att.allowed_ext"]["env_value"] == "pdf,png"
    o = items(sysadm, "운영공통")
    assert save(sysadm, [upd(o["sy.base_url"], "javascript:alert(1)")]).status_code == 422
    assert save(sysadm, [upd(o["sy.company_name"], "")]).status_code == 422
    a = items(sysadm, "계정")
    assert save(sysadm, [upd(a["acct.login_next_prefixes"], "/dashboard,//evil.example")]).status_code == 422
    n = items(sysadm, "알림")
    assert save(sysadm, [upd(n["nt.mail_from"], "메일아님")]).status_code == 422
    assert save(sysadm, [upd(n["nt.mail_from"], "")]).status_code == 200  # 비어 있어도 되는 글 항목


def test_error_row_index_and_all_or_nothing(sysadm, db):  # 2.2: 저장 한 번은 트랜잭션 하나 — 한 줄이 틀리면 모두 되돌린다. 422의 row는 요청의 행 순서
    c = items(sysadm, "연동")
    r = save(sysadm, [upd(c["if.retry_first_min"], "5"), upd(c["if.retry_max"], "abc")])
    assert r.status_code == 422 and err(r)[0][:3] == ("env", 1, "env_value")
    with db() as s:
        assert env_int("if.retry_first_min", 0, session=s) == 1


def test_secret_masked_and_encrypted_7_16(sysadm, db):  # 5.15·7.16: 비밀 값은 가려 보이고 새로 넣을 때만 바뀐다. 암호화해 저장하고 변경 기록에는 "변경됨"만 남는다
    row = items(sysadm, "알림")["nt.smtp_password"]
    assert row["env_value"] == ""  # 값이 없으면 빈 칸
    assert save(sysadm, [upd(row, "S3cret!pw")]).status_code == 200
    shown = items(sysadm, "알림")["nt.smtp_password"]
    assert shown["env_value"] == "********" and "S3cret" not in json.dumps(shown)  # 응답에 값도 암호문도 없다
    with db() as s:
        stored = s.scalars(select(SyEnv).where(SyEnv.env_key == "nt.smtp_password")).one().env_value
        assert stored.startswith("enc:") and "S3cret" not in stored
        assert env("nt.smtp_password", session=s) == "S3cret!pw"  # 풀어 읽는다
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_env")))
        assert logs and all("S3cret" not in (lg.changes or "") and stored not in (lg.changes or "") for lg in logs)
        assert any("변경됨" in (lg.changes or "") for lg in logs)
    assert save(sysadm, [upd(shown, "********")]).json()["message"] == "바뀐 내용이 없습니다."  # 가림 글자 그대로면 바뀌지 않는다
    with db() as s:
        assert env("nt.smtp_password", session=s) == "S3cret!pw"
    assert save(sysadm, [upd(shown, "")]).status_code == 200  # 빈 값을 넣으면 지운다
    assert items(sysadm, "알림")["nt.smtp_password"]["env_value"] == ""


def test_items_cannot_be_added_or_deleted(sysadm):  # 5.15: 항목은 코드가 읽는 키라 더하거나 지우지 않는다(화면 틀이 422로 막는다)
    row = items(sysadm, "대시보드")["db.widget_rows"]
    assert save(sysadm, [{**row, "_state": "D"}]).status_code == 422
    assert save(sysadm, [{**row, "_state": "A", "env_seq": None}]).status_code == 422


def test_change_goes_to_data_change_log(sysadm, db):  # 5.15: 변경은 데이터 변경 기록에 남는다(+ 변경내역 팝업)
    row = items(sysadm, "대시보드")["db.widget_rows"]
    save(sysadm, [upd(row, "8")])
    with db() as s:
        lg = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_env",
                                                     SyDataChangeLog.row_key == str(row["env_seq"]))).all()
        assert lg and json.loads(lg[-1].changes)["env_value"] == ["5", "8"]
    r = sysadm.get("/api/v1/gw/sy/change-log", params={"program_id": "01-15", "table": "sy_env", "key": str(row["env_seq"])})
    assert r.status_code == 200 and r.json()["rows"][0]["after"] == "8"


def test_smtp_test_sends_one_mail_to_me(sysadm, mails, db):  # 5.15 [SMTP 시험]: 누른 사람의 이메일로 시험 메일 한 통. 발송 사용이 꺼져 있으면 `기록만`
    r = sysadm.post(URL + "/actions/smtp_test", json={})
    assert r.status_code == 200, r.text
    assert "기록만" in r.json()["message"] and r.json()["result"]["status"] == "기록만"
    sent = [m for m in mails("t15adm@example.local") if "SMTP 시험" in m.subject]
    assert len(sent) == 1
    with db() as s:
        m = s.scalars(select(NtMail).where(NtMail.subject.contains("SMTP 시험"))).one()
        assert m.to_addr == "t15adm@example.local"
    row = items(sysadm, "알림")["nt.smtp_enabled"]
    save(sysadm, [upd(row, True)])
    assert sysadm.post(URL + "/actions/smtp_test", json={}).json()["result"]["status"] == "발송"


def test_smtp_test_needs_email(admin):  # 이메일 주소가 없는 설치 계정(gwadmin)은 시험 메일을 받을 곳이 없다(409)
    assert admin.post(URL + "/actions/smtp_test", json={}).status_code == 409


def test_permissions_8_1(sysadm, auditor, make_user, login_as):  # 8.1: SYSADMIN 읽고쓰기, AUDIT 읽기(저장·SMTP 시험은 403), 일반 사원 403
    assert nodes(auditor)
    row = items(auditor, "대시보드")["db.widget_rows"]
    assert save(auditor, [upd(row, "9")]).status_code == 403
    assert auditor.post(URL + "/actions/smtp_test", json={}).status_code == 403
    make_user("t15gen")
    assert login_as("t15gen").post(URL + "/query", json={"cond": {}}).status_code == 403
    assert "save" not in auditor.get(URL + "/def").json()["def"]["buttons"]
