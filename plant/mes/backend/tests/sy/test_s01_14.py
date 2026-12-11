"""01-14 환경설정 (01 5.14절, 3.4절)."""

from __future__ import annotations

import json

from sqlalchemy import select

from plant_common import codes

from mes import core
from mes.modules.md.models import MdWorker
from mes.modules.sy import admin_services
from mes.modules.sy.models import SyDataChangeLog, SyEnv
from mes.modules.sy.seed.s140_env import add_env

P = "/api/v1/mes/sy/01-14"
SECRET = "S3cret!pw-값-123"


def _sysadmin(make_user, login_as, uid="tevadm"):
    make_user(uid, ["SYSADMIN"])
    return login_as(uid)


def _nodes(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    assert r.json()["head"] is None and set(r.json()["sheets"]) == {"node"}  # 왼쪽 목록만
    return [n["node_name"] for n in r.json()["sheets"]["node"]["rows"]]


def _env(c, node):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"node_path": node}, "from": "node"})
    assert r.status_code == 200, r.text
    assert set(r.json()["sheets"]) == {"env"}
    return {x["env_name"]: x for x in r.json()["sheets"]["env"]["rows"]}


def _save(c, *rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"env": list(rows)}})


def _u(row, **kw):
    return {**row, "_state": "U", **kw}


def _db_val(db, key):
    with db() as s:
        return s.scalars(select(SyEnv).where(SyEnv.env_key == key)).one().env_value


def _logs(db, key=None):
    with db() as s:
        out = []
        for x in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_env").order_by(SyDataChangeLog.log_seq)):
            if key is None or x.row_key == str(s.scalars(select(SyEnv.env_seq).where(SyEnv.env_key == key)).one()):
                out.append(x)
        return out


def test_def(make_user, login_as):  # 01 5.14: 버튼, 시트 열
    c = _sysadmin(make_user, login_as)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and [a["label"] for a in d["actions"]] == ["SMTP 시험"]
    assert d["layout"]["left"] == ["node"]
    cols = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d["sheets"]}
    assert cols["env"] == ["환경설정명", "환경설정값", "설명", "최종 수정자", "최종 수정일시"]
    val = [f for f in d["sheets"][1]["columns"] if f["name"] == "env_value"][0]
    assert val["type_from"] == "cell_type" and val["options_from"] == "cell_options"
    assert d["sheets"][1]["row_add"] is False and d["sheets"][1]["row_delete"] is False


def test_node_tree(make_user, login_as):  # 5.14 왼쪽 트리 노드
    c = _sysadmin(make_user, login_as)
    assert _nodes(c)[:12] == ["운영공통", "POP", "문서", "첨부", "알림", "연동", "기록 보관", "현장공정", "POP실적·자재", "용접",
                              "현장검사", "추적·데이터북"]
    assert "POP 작업 목록에 미리 보일 일수" in _env(c, "현장공정")  # 다른 문서(02)가 넣은 항목은 그 문서의 노드에 보인다


def test_cell_types_by_value_type(make_user, login_as):  # 5.14 값 칸은 항목 형식에 맞는 입력 칸
    c = _sysadmin(make_user, login_as)
    pop = _env(c, "POP")
    chk = pop["다른 작업반 작업자 로그인 허용"]
    assert chk["cell_type"] == "check" and chk["env_value"] == "1"
    num = pop["PIN 자리수"]
    assert num["cell_type"] == "text" and num["env_value"] == "6" and num["updated_at"]
    doc = _env(c, "문서")
    g = doc["내부 직원 기본 열람 상한"]
    assert g["cell_type"] == "select" and [o["label"] for o in g["cell_options"]] == ["공개", "사내", "대외비", "통제기술"]
    assert g["env_value"] == codes.code("1511", "대외비")
    body = _env(c, "연동")["대외비 이상 본문 기록 방식"]
    assert body["cell_type"] == "select" and [o["value"] for o in body["cell_options"]] == ["요약", "전체"]
    assert _env(c, "기록 보관")["로그인·POP 로그인 기록 보관(년)"]["env_value"] == "2"


def test_save_values_and_change_log(make_user, login_as, db):  # 5.14 변경은 데이터 변경 기록에
    c = _sysadmin(make_user, login_as)
    pop = _env(c, "POP")
    r = _save(c, _u(pop["PIN 자리수"], env_value="8"), _u(pop["다른 작업반 작업자 로그인 허용"], env_value=False))
    assert r.status_code == 200 and "2건" in r.json()["message"], r.text
    assert _db_val(db, "pop.pin_len") == "8" and _db_val(db, "pop.allow_other_crew") == "0"
    with db():
        assert core.env_int("pop.pin_len", 0) == 8 and core.env_bool("pop.allow_other_crew", True) is False
    mod = [x for x in _logs(db, "pop.pin_len") if x.work_kind == "수정"]
    assert len(mod) == 1 and json.loads(mod[0].changes) == {"env_value": ["6", "8"]}
    assert mod[0].actor_kind == "사용자"
    again = _env(c, "POP")["PIN 자리수"]
    assert again["env_value"] == "8" and again["updated_by_nm"]
    r = _save(c, _u(again, env_value="8"))  # 값이 같으면 바뀐 내용이 없다
    assert r.json()["message"] == "바뀐 내용이 없습니다."
    r = _save(c, _u(_env(c, "문서")["내부 직원 기본 열람 상한"], env_value=codes.code("1511", "사내")))
    assert r.status_code == 200
    with db():
        assert core.env_code("doc.default_max_grade") == codes.code("1511", "사내")


def test_value_validation(make_user, login_as, db):  # 형식 검사: 422 block env, field env_value
    c = _sysadmin(make_user, login_as)
    with db() as s:
        add_env(s, "운영공통", "ts.time", "시험 시각", "time", "09:00")
        admin_services.register_env_choices("ts.choice", ["가", "나"])
        add_env(s, "운영공통", "ts.choice", "시험 선택", "text", "가")
    pop, doc, sy = _env(c, "POP"), _env(c, "문서"), _env(c, "운영공통")
    cases = [
        (pop["PIN 자리수"], "abc"), (pop["PIN 자리수"], "-1"), (pop["PIN 자리수"], ""),  # 숫자
        (pop["PIN 자리수"], "3"), (pop["PIN 자리수"], "11"), (pop["PIN 자리수"], "6.5"),  # 4~10의 정수
        (pop["자동 로그아웃(분)"], "0"),
        (doc["내부 직원 기본 열람 상한"], "9999999"),  # 없는 코드
        (doc["내부 직원 기본 열람 상한"], codes.code("1501", "잠김")),  # 다른 대분류
        (sy["시험 시각"], "25:00"), (sy["시험 시각"], "9시"),
        (sy["시험 선택"], "다"),
        (_env(c, "연동")["대외비 이상 본문 기록 방식"], "아무거나"),
    ]
    for row, bad in cases:
        r = _save(c, _u(row, env_value=bad))
        assert r.status_code == 422, (row["env_name"], bad, r.text)
        e = r.json()["errors"][0]
        assert (e["block"], e["row"], e["field"]) == ("env", 0, "env_value") and row["env_name"] in e["message"]
    assert _save(c, _u(sy["시험 시각"], env_value="18:30"), _u(sy["시험 선택"], env_value="나")).status_code == 200
    r = _save(c, _u(pop["PIN 자리수"], env_value="7"), _u(pop["자동 로그아웃(분)"], env_value="x"))  # 한 줄이 틀리면 모두 취소
    assert r.status_code == 422 and r.json()["errors"][0]["row"] == 1
    assert _db_val(db, "pop.pin_len") == "6"


def test_rows_cannot_be_added_or_deleted(make_user, login_as):  # 코드가 읽는 키라서
    c = _sysadmin(make_user, login_as)
    row = _env(c, "POP")["PIN 자리수"]
    assert _save(c, {**row, "_state": "A"}).status_code == 422  # 화면 틀이 막는다
    assert _save(c, {**row, "_state": "D"}).status_code == 422


def test_readonly_columns_and_unknown_row(make_user, login_as, db):
    c = _sysadmin(make_user, login_as)
    row = _env(c, "POP")["PIN 자리수"]
    assert _save(c, _u(row, env_name="바꿈", description="바꿈", env_value="7")).status_code == 200
    again = _env(c, "POP")
    assert "PIN 자리수" in again and again["PIN 자리수"]["description"] == "7.5절"
    r = _save(c, {"_state": "U", "env_seq": 999999, "env_value": "1"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "env_seq"
    r = _save(c, _u(_env(c, "POP")["PIN 자리수"], env_value="9", updated_at="2001-01-01T00:00:00"))
    assert r.status_code == 409


def test_unknown_node_404(make_user, login_as):
    c = _sysadmin(make_user, login_as)
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"node_path": "없는노드"}, "from": "node"})
    assert r.status_code == 404


def test_secret_is_masked_encrypted_and_not_logged(make_user, login_as, db):  # 5.14 비밀 값
    c = _sysadmin(make_user, login_as)
    alarm = _env(c, "알림")
    pw = alarm["SMTP 비밀번호"]
    assert pw["env_value"] == "" and pw["cell_type"] == "text"  # 설정 전에는 비어 있다
    r = _save(c, _u(pw, env_value=SECRET))
    assert r.status_code == 200 and "1건" in r.json()["message"]
    assert SECRET not in r.text
    # 조회 응답에 원문이 없다: 가림 글자만
    q = c.post(f"{P}/query", json={"cond": {}, "key": {"node_path": "알림"}, "from": "node"})
    assert SECRET not in q.text and _env(c, "알림")["SMTP 비밀번호"]["env_value"] == admin_services.SECRET_MASK
    # DB에는 암호화해 둔다(원문이 아니다). 읽는 쪽은 env_secret으로 푼다
    stored = _db_val(db, "nt.smtp_password")
    assert stored.startswith("enc:") and SECRET not in stored
    with db():
        assert admin_services.env_secret("nt.smtp_password") == SECRET
    # 데이터 변경 기록: "변경됨"만, 원문·암호문 모두 없다
    with db() as s:
        blob = "".join(x.changes for x in s.scalars(select(SyDataChangeLog)))
    assert SECRET not in blob and stored not in blob
    lg = [x for x in _logs(db, "nt.smtp_password") if x.work_kind == "수정"]
    assert len(lg) == 1 and json.loads(lg[0].changes) == {"env_value": ["(비밀)", "(변경됨)"]}
    # 가림 글자 그대로·빈 값은 바뀌지 않는다(새로 넣을 때만 바뀐다)
    cur = _env(c, "알림")["SMTP 비밀번호"]
    assert _save(c, _u(cur, env_value=admin_services.SECRET_MASK)).json()["message"] == "바뀐 내용이 없습니다."
    assert _save(c, _u(cur, env_value="")).json()["message"] == "바뀐 내용이 없습니다."
    assert _db_val(db, "nt.smtp_password") == stored
    # 새 값으로 바꾸면 다시 "변경됨"만
    assert _save(c, _u(_env(c, "알림")["SMTP 비밀번호"], env_value="다른값!9")).status_code == 200
    with db():
        assert admin_services.env_secret("nt.smtp_password") == "다른값!9"
    with db() as s:
        blob = "".join(x.changes for x in s.scalars(select(SyDataChangeLog)))
    assert "다른값" not in blob


def test_secret_edit_does_not_break_other_rows_and_lock(make_user, login_as, db):  # 같은 저장의 다른 항목과 낙관적 잠금
    c = _sysadmin(make_user, login_as)
    alarm = _env(c, "알림")
    r = _save(c, _u(alarm["SMTP 비밀번호"], env_value=SECRET), _u(alarm["SMTP 서버"], env_value="smtp.example.test"))
    assert r.status_code == 200 and "2건" in r.json()["message"]
    assert _db_val(db, "nt.smtp_host") == "smtp.example.test"
    r = _save(c, _u(_env(c, "알림")["SMTP 비밀번호"], env_value="새값!1", updated_at="2001-01-01T00:00:00"))
    assert r.status_code == 409


class FakeSMTP:
    sent: list = []
    logins: list = []
    fail = False

    def __init__(self, host, port=25, timeout=None):
        self.host, self.port = host, port

    def __enter__(self):
        if FakeSMTP.fail:
            raise OSError("연결 거부")
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, password):
        FakeSMTP.logins.append((self.host, self.port, user, password))

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


def _smtp_setup(c, db, email="tester@example.test"):
    alarm = _env(c, "알림")
    assert _save(c, _u(alarm["SMTP 서버"], env_value="mail.example.test:2525"), _u(alarm["SMTP 사용자"], env_value="mailer"),
                 _u(alarm["SMTP 비밀번호"], env_value=SECRET), _u(alarm["보내는 주소"], env_value="mes@example.test")).status_code == 200
    if email:
        with db() as s:
            w = s.scalars(select(MdWorker).where(MdWorker.emp_no == "Ttevadm")).one()
            w.email = email


def test_smtp_test_sends_mail_to_me(make_user, login_as, db, monkeypatch):  # 5.14 [SMTP 시험]
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.fail = [], [], False
    monkeypatch.setattr(admin_services.smtplib, "SMTP", FakeSMTP)
    c = _sysadmin(make_user, login_as)
    _smtp_setup(c, db)
    r = c.post(f"{P}/actions/smtp_test", json={})
    assert r.status_code == 200, r.text
    assert "tester@example.test" in r.json()["message"] and SECRET not in r.text
    assert FakeSMTP.logins == [("mail.example.test", 2525, "mailer", SECRET)]  # 저장된 값(풀어서)으로 로그인
    m = FakeSMTP.sent[0]
    assert m["To"] == "tester@example.test" and m["From"] == "mes@example.test"


def test_smtp_test_errors(make_user, login_as, db, monkeypatch):
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.fail = [], [], False
    monkeypatch.setattr(admin_services.smtplib, "SMTP", FakeSMTP)
    c = _sysadmin(make_user, login_as)
    r = c.post(f"{P}/actions/smtp_test", json={})  # 이메일이 없다
    assert r.status_code == 422 and "이메일" in r.json()["message"]
    with db() as s:
        s.scalars(select(MdWorker).where(MdWorker.emp_no == "Ttevadm")).one().email = "tester@example.test"
    r = c.post(f"{P}/actions/smtp_test", json={})  # 서버가 설정되지 않았다
    assert r.status_code == 422 and "SMTP" in r.json()["message"]
    _smtp_setup(c, db, email=None)
    FakeSMTP.fail = True  # 보내지 못함: 409, 비밀번호는 문구에 없다
    r = c.post(f"{P}/actions/smtp_test", json={})
    assert r.status_code == 409 and SECRET not in r.text and "OSError" in r.json()["message"]
    assert FakeSMTP.sent == []


def test_smtp_test_needs_rw(make_user, login_as, db):  # 처리 버튼은 읽고쓰기가 필요하다
    from mes.modules.sy.seed.s120_groups import grant_except

    u = make_user("tevro", ["SYSADMIN"])
    with db() as s:
        grant_except(s, "01-14", "r", worker_seq=u.worker_seq)
    c = login_as("tevro")
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert c.post(f"{P}/actions/smtp_test", json={}).status_code == 403
    assert [a["label"] for a in c.get(f"{P}/def").json()["def"]["actions"]] == []  # 버튼도 숨는다
    assert _save(c).status_code == 403


def test_permissions_403(make_user, login_as):  # 01-14는 SYSADMIN만 RW(8.1)
    make_user("tevv", ["VIEWER"])
    c = login_as("tevv")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert _save(c).status_code == 403
    assert c.post(f"{P}/actions/smtp_test", json={}).status_code == 403
    make_user("tevp", ["PRODCTL"])
    assert login_as("tevp").get(f"{P}/def").status_code == 403


def test_registered_choice_keys_are_selects(make_user, login_as):  # 03 `mt.other_wo_input`·06 `rp.pass_basis`는 선택 칸
    c = _sysadmin(make_user, login_as, "tevchoice")
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"node_path": "POP실적·자재"}, "from": "node"})
    row = {x["env_name"]: x for x in r.json()["sheets"]["env"]["rows"]}["다른 작업지시로 출고된 자재의 투입"]
    assert row["env_value"] == "경고"
    assert admin_services.ENV_CHOICES["mt.other_wo_input"] == ("막기", "경고")
    assert admin_services.ENV_CHOICES["rp.pass_basis"] == ("첫판정", "최종")
    r = _save(c, _u(row, env_value="아무거나"))
    assert r.status_code == 422, r.text
    assert _save(c, _u(row, env_value="막기")).status_code == 200
