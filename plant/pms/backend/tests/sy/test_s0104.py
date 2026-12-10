"""01-04 사용자 관리·01-04D 사용자 상세 (01 5.4절 규칙 1~7, 4.2·4.3절)."""

from datetime import date, datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.mail import mailer
from plant_common.security import verify_password

from pms.modules.sy.models import (
    NtItem, NtMail, NtRule, SyAuditLog, SyLoginLog, SyRoleGroup, SyRoleGroupMember, SySession, SyUser,
)
from pms.modules.sy.seed.s110_groups import add_group
from pms.modules.sy.seed.s120_menus import grant_menu

from .test_org_sync import PW, bu, dept, emp, sync

P = "/api/v1/pms/sy/01-04"
D = "/api/v1/pms/sy/01-04D"
ME = "/api/v1/pms/auth/me"


def query(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()


def rows_of(c, **cond):
    return query(c, **cond)["sheets"]["sheet1"]["rows"]


def row(c, no, **cond):
    return next(r for r in rows_of(c, **cond) if r["emp_no"] == no)


def act(c, action, seqs, **params):
    return c.post(f"{P}/actions/{action}", json={"rows": [{"user_seq": s} for s in seqs], "params": params})


def seq_of(db, login_id):
    with db() as s:
        return s.scalars(select(SyUser.user_seq).where(SyUser.login_id == login_id)).one()


def get(db, login_id) -> SyUser:
    with db() as s:
        return s.scalars(select(SyUser).where(SyUser.login_id == login_id)).one()


def audits(db, label_like, event=None):
    with db() as s:
        rows = s.scalars(select(SyAuditLog).where(SyAuditLog.target_label.like(label_like)).order_by(SyAuditLog.audit_seq)).all()
        return [r for r in rows if event is None or code_name(r.event_cd) == event]


# ---------------------------------------------------------------- 정의 (5.4절 표)

def test_5_4_definition_matches_the_design(admin):
    d = admin.get(f"{P}/def").json()
    df = d["def"]
    assert (df["name"], df["kind"], df["menu_cd"]) == ("사용자 관리", "처리", "SET01") and df["buttons"] == ["query"]
    assert [a["label"] for a in df["actions"]] == ["비밀번호 초기화", "계정 중지", "계정 사용", "권한 검토 완료"]
    assert [f["label"] for f in df["actions"][1]["params"]] == ["사유"] and df["actions"][1]["params"][0]["required"] is True
    assert [c["label"] for c in df["cond"]] == ["사업부", "부서", "하위 포함", "사용자구분", "계정상태", "재직구분", "권한그룹"]
    assert [b["label"] for b in df["badges"]] == ["사용", "잠김", "중지", "권한 검토", "부서 미확인", "전체"]
    cols = df["sheets"][0]["columns"]
    assert [c["label"] for c in cols if not c.get("hidden")] == [
        "선택", "사번", "이름", "부서", "사업부", "직급", "직책", "고용형태", "사용자구분", "소속업체", "재직구분", "계정상태", "중지사유",
        "권한그룹", "이메일", "최종접속일", "동기화일시", "권한 검토"]
    # 규칙 1: ERP가 원천인 칸은 모두 읽기 전용(고칠 수 있는 것은 선택 칸뿐)
    assert all(c.get("readonly") for c in cols if c["name"] != "sel" and not c.get("hidden"))
    assert df["sheets"][0]["dblclick_jump"] == "open" and df["jumps"][0]["target"] == "01-04D"
    # 배지는 누르면 덮일 조건을 코드값으로 풀어서 준다
    active = next(b for b in df["badges"] if b["id"] == "active")
    assert active["cond"]["acct_status_cd"] == code("1006", "사용")


def test_5_4_menu_places_the_screens_in_settings(admin, make_user, login_as):
    tree = admin.get("/api/v1/pms/sy/menu").json()["menu"]
    leaves = {}

    def walk(n):
        if n.get("program_id"):
            leaves[n["id"]] = n
        for c in n.get("children", []):
            walk(c)

    for n in tree:
        walk(n)
    assert leaves["SET01:01-04"]["name"] == "사용자 관리" and leaves["SET01:01-04"]["implemented"] is True
    assert leaves["SET02:01-05"]["name"] == "조직 관리"
    assert "01-04D" not in {n["program_id"] for n in leaves.values()}  # 상세 화면은 메뉴의 잎이 아니다
    make_user("tgen2", ["GENERAL"])
    c = login_as("tgen2")
    assert c.post(f"{P}/query", json={}).status_code == 403 and c.post(f"{D}/query", json={}).status_code == 403


# ---------------------------------------------------------------- 조회

def test_5_4_query_filters_and_columns(admin, db):
    sync(db, biz_units=[bu("TB1")], depts=[dept("TS1", "시험본부"), dept("TS11", "시험팀", up="TS1")],
         emps=[emp("TS0001", dept_cd="TS1"), emp("TS0002", dept_cd="TS11"),
               emp("TS0003", dept_cd="TS11", etype="소속외근로자", cust="시험업체(주)", status="휴직"), emp("TS0004", dept_cd="NO")])
    with db() as s:
        d1, d11 = (s.scalars(select(SyUser.dept_seq).where(SyUser.emp_no == e)).one() for e in ("TS0001", "TS0002"))
    r = row(admin, "TS0003")
    assert r["user_name"] == "TS0003님" and r["dept_name"] == "시험팀" and r["biz_unit_name"] == "TB1사업부"
    assert r["user_kind_cd_nm"] == "협력업체" and r["partner_name"] == "시험업체(주)" and r["emp_status_cd_nm"] == "휴직"
    assert r["acct_status_cd_nm"] == "중지" and r["stop_reason_cd_nm"] == "휴직" and r["emp_type_cd_nm"] == "소속외근로자"
    assert row(admin, "TS0001")["groups"] == "일반" and row(admin, "TS0001")["grade_cd_nm"] == "대리"
    assert row(admin, "TS0003")["groups"] == ""  # 휴직으로 만들어진 계정은 그룹이 없다
    # 조건
    mine = lambda **c: sorted(r["emp_no"] for r in rows_of(admin, **c) if r["emp_no"].startswith("TS"))  # noqa: E731
    assert mine(dept_seq=d1, include_sub=False) == ["TS0001"] and mine(dept_seq=d1, include_sub=True) == ["TS0001", "TS0002", "TS0003"]
    assert mine(dept_seq=d11) == ["TS0002", "TS0003"]
    assert mine(user_kind_cd=code("1005", "협력업체")) == ["TS0003"]
    assert mine(acct_status_cd=code("1006", "중지")) == ["TS0003"] and mine(emp_status_cd=code("1001", "휴직")) == ["TS0003"]
    assert "TS0001" in mine(group_cd="GENERAL") and "TS0003" not in mine(group_cd="일반")
    with db() as s:
        bu_seq = s.scalars(select(SyUser.dept_seq).where(SyUser.emp_no == "TS0001")).one()
    from pms.modules.sy.models import SyDept

    with db() as s:
        biz = s.get(SyDept, bu_seq).biz_unit_seq
    assert "TS0001" in mine(biz_unit_seq=biz)


def test_5_4_badges_count_and_badge_conditions(admin, db, make_user):
    sync(db, biz_units=[bu("TB1")], depts=[dept("TS2")], emps=[emp("TS0010", dept_cd="TS2"), emp("TS0011", dept_cd="TS2"),
                                                              emp("TS0012", dept_cd="TS2", status="퇴직"), emp("TS0013", dept_cd="NOPE")])
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.emp_no == "TS0011")).one().acct_status_cd = code("1006", "잠김", session=s)
        s.scalars(select(SyUser).where(SyUser.emp_no == "TS0010")).one().role_review_yn = True
    # 같은 부서만 센다(다른 사용자와 섞이지 않게)
    with db() as s:
        d = s.scalars(select(SyUser.dept_seq).where(SyUser.emp_no == "TS0010")).one()
    q = query(admin, dept_seq=d)
    assert q["badges"] == {"active": 1, "locked": 1, "stopped": 1, "review": 1, "no_dept": 0, "all": 3}
    assert query(admin, dept_seq=d, acct_status_cd=code("1006", "잠김"))["badges"]["all"] == 3  # 배지는 계정상태 조건을 빼고 센다
    assert [r["emp_no"] for r in query(admin, dept_seq=d, acct_status_cd=code("1006", "잠김"))["sheets"]["sheet1"]["rows"]] == ["TS0011"]
    assert [r["emp_no"] for r in rows_of(admin, dept_seq=d, role_review=True)] == ["TS0010"]
    # 규칙 5: 부서 미확인 배지 = 부서가 빈 사용자. 다음 동기화로 부서가 오면 풀린다
    all_q = query(admin)
    assert all_q["badges"]["no_dept"] >= 1 and "TS0013" in [r["emp_no"] for r in rows_of(admin, no_dept=True)]
    assert all(r["dept_name"] is None for r in rows_of(admin, no_dept=True))
    before = all_q["badges"]["no_dept"]
    sync(db, depts=[dept("NOPE")], emps=[emp("TS0013", dept_cd="NOPE")])
    assert query(admin)["badges"]["no_dept"] == before - 1 and "TS0013" not in [r["emp_no"] for r in rows_of(admin, no_dept=True)]


def test_5_4_rule_1_screen_cannot_save_erp_fields(admin, db):
    sync(db, biz_units=[bu("TB1")], depts=[dept("TS3")], emps=[emp("TS0020", "원래 이름", dept_cd="TS3")])
    r = row(admin, "TS0020")
    r.update(_state="U", user_name="바꾼 이름", email="x@example.invalid")
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [r]}}).status_code == 403  # 저장 API가 없다
    assert get(db, "TS0020").user_name == "원래 이름"
    # 상세 창의 머리도 읽기 전용: 요청 값을 믿지 않는다
    seq = seq_of(db, "TS0020")
    q = admin.post(f"{D}/query", json={"key": {"user_seq": seq}}).json()
    head = {**q["head"], "user_name": "머리로 바꿈", "email": "h@example.invalid", "acct_status_cd": code("1006", "중지")}
    assert admin.post(f"{D}/save", json={"head": head, "sheets": {}}).status_code == 200
    u = get(db, "TS0020")
    assert u.user_name == "원래 이름" and u.email == "ts0020@example.invalid" and code_name(u.acct_status_cd) == "사용"


# ---------------------------------------------------------------- 규칙 2: 비밀번호 초기화

def test_5_4_rule_2_reset_password_by_mail_and_unlocks(admin, db, make_user, login_as):
    uid = make_user("tr1", ["GENERAL"], email="tr1@example.invalid")
    c = login_as("tr1")
    with db() as s:
        u = s.get(SyUser, uid)
        u.acct_status_cd, u.fail_count = code("1006", "잠김", session=s), 5
    n = len(mailer().sent)
    r = act(admin, "reset_pw", [uid])
    assert r.status_code == 200, r.text
    u = get(db, "tr1")
    assert code_name(u.acct_status_cd) == "사용" and u.fail_count == 0 and code_name(u.pw_type_cd) == "임시" and u.stop_reason_cd is None
    assert len(mailer().sent) == n + 1 and mailer().sent[-1].to == "tr1@example.invalid"
    pw = PW.search(mailer().sent[-1].body).group(1)
    assert verify_password(u.pw_hash, pw)
    assert pw not in r.text  # 화면에 비밀번호를 보이지 않는다
    assert c.get(ME).status_code == 401  # 열려 있던 세션도 끝난다
    with db() as s:
        item = s.scalars(select(NtItem).join(NtRule).where(NtRule.rule_cd == "SY-PW-RESET", NtItem.recipient_seq == uid)).one()
        mail = s.get(NtMail, item.mail_seq)
        assert code_name(mail.status_cd) == "발송" and pw not in mail.body_html and pw not in item.message
        ev = audits(db, "tr1")
        assert {code_name(e.event_cd) for e in ev} == {"비밀번호초기화", "계정상태변경"}
        assert all(e.actor_kind == "사용자" and e.actor_label == "PMS 관리자" for e in ev)  # 규칙 7
        assert all(pw not in str(e.after_val) + str(e.before_val) + str(e.reason) for e in ev)
    # 새 임시 비밀번호로 로그인되고 비밀번호를 바꾸게 한다
    from fastapi.testclient import TestClient

    cl = TestClient(admin.app)
    assert cl.post("/api/v1/pms/auth/login", json={"user_id": "tr1", "password": pw}).json()["next"] == "password"


def test_5_4_rule_2_reset_refusals_change_nothing(admin, db, make_user):
    good = make_user("tr2", ["GENERAL"])
    no_mail = make_user("tr3", ["GENERAL"], email="")
    retired = make_user("tr4", ["GENERAL"])
    leave = make_user("tr5", ["GENERAL"])
    with db() as s:
        s.get(SyUser, retired).acct_status_cd, s.get(SyUser, retired).stop_reason_cd = code("1006", "중지", session=s), code("1016", "퇴직", session=s)
        s.get(SyUser, leave).acct_status_cd, s.get(SyUser, leave).stop_reason_cd = code("1006", "중지", session=s), code("1016", "휴직", session=s)
    old = get(db, "tr2").pw_hash
    n = len(mailer().sent)
    r = act(admin, "reset_pw", [good, no_mail])
    assert r.status_code == 409 and "이메일이 없어" in r.json()["message"] and "tr3" in r.json()["message"]
    assert get(db, "tr2").pw_hash == old and len(mailer().sent) == n  # 하나라도 안 되면 아무도 바꾸지 않는다
    for uid, why in ((retired, "퇴직"), (leave, "휴직")):
        r = act(admin, "reset_pw", [uid])
        assert r.status_code == 409 and why in r.json()["message"]
        assert code_name(get(db, f"tr{4 if uid == retired else 5}").acct_status_cd) == "중지"
    # 시스템 계정은 건드리지 않는다
    assert act(admin, "reset_pw", [seq_of(db, "SYSTEM")]).status_code == 409
    assert act(admin, "reset_pw", []).status_code == 422
    assert admin.post(f"{P}/actions/reset_pw", json={"rows": [{"user_seq": 999999}]}).status_code == 404


def test_5_4_rule_2_reset_is_rolled_back_when_the_mail_cannot_be_sent(admin, db, make_user):
    uid = make_user("tr6", ["GENERAL"])

    class Boom:
        def send(self, mail):
            raise RuntimeError("smtp down")

    from plant_common.mail import set_mailer

    old = get(db, "tr6").pw_hash
    set_mailer(Boom())
    r = act(admin, "reset_pw", [uid])
    assert r.status_code == 409 and "메일" in r.json()["message"]
    assert get(db, "tr6").pw_hash == old


# ---------------------------------------------------------------- 규칙 3: 계정 중지·사용

def test_5_4_rule_3_stop_requires_reason_sets_admin_reason_and_ends_sessions(admin, db, make_user, login_as):
    uid = make_user("ts1", ["GENERAL"])
    c = login_as("ts1")
    assert act(admin, "stop", [uid]).status_code == 422 and act(admin, "stop", [uid], reason="  ").status_code == 422
    assert code_name(get(db, "ts1").acct_status_cd) == "사용"
    r = act(admin, "stop", [uid], reason="장기 미사용 점검")
    assert r.status_code == 200, r.text
    u = get(db, "ts1")
    assert code_name(u.acct_status_cd) == "중지" and code_name(u.stop_reason_cd) == "관리자" and u.stop_note == "장기 미사용 점검"
    assert c.get(ME).status_code == 401
    with db() as s:
        assert s.scalars(select(SySession).where(SySession.user_seq == uid)).one().end_reason == "계정중지"
    ev = audits(db, "ts1", "계정상태변경")
    assert len(ev) == 1 and ev[0].reason == "장기 미사용 점검" and "관리자" in ev[0].after_val
    assert act(admin, "stop", [uid], reason="또").status_code == 409  # 이미 중지


def test_5_4_rule_3_enable_only_for_admin_stopped_accounts(admin, db, make_user):
    a, b, c = make_user("ts2", ["GENERAL"]), make_user("ts3", ["GENERAL"]), make_user("ts4", ["GENERAL"])
    assert act(admin, "stop", [a], reason="점검").status_code == 200
    with db() as s:
        s.get(SyUser, b).acct_status_cd, s.get(SyUser, b).stop_reason_cd = code("1006", "중지", session=s), code("1016", "퇴직", session=s)
        s.get(SyUser, c).acct_status_cd = code("1006", "잠김", session=s)
    r = act(admin, "enable", [a, b])
    assert r.status_code == 409 and "ts3" in r.json()["message"] and "ts2" not in r.json()["message"] and "퇴직" in r.json()["message"]
    assert code_name(get(db, "ts2").acct_status_cd) == "중지"  # 하나라도 안 되면 아무도 풀지 않는다
    assert act(admin, "enable", [c]).status_code == 409  # 잠김은 비밀번호 초기화로 푼다
    assert act(admin, "enable", [a]).status_code == 200
    u = get(db, "ts2")
    assert code_name(u.acct_status_cd) == "사용" and u.stop_reason_cd is None and u.stop_note is None
    assert [e.after_val for e in audits(db, "ts2", "계정상태변경")][-1].count("사용") == 1
    # 퇴직으로 중지된 계정은 관리자도 풀 수 없다(ERP에서 재입사로 재직이 와야 한다)
    assert act(admin, "enable", [b]).status_code == 409 and code_name(get(db, "ts3").acct_status_cd) == "중지"


def test_5_4_rule_3_stop_refuses_self_system_account_and_last_sysadmin(admin, db, make_user, login_as):
    me = seq_of(db, "pmsadmin")
    assert act(admin, "stop", [me], reason="x").status_code == 409
    assert act(admin, "stop", [seq_of(db, "SYSTEM")], reason="x").status_code == 409
    # SET01을 연 다른 그룹의 사람이 마지막 시스템 관리자를 멈추려 하면 막는다
    with db() as s:
        add_group(s, "TSTG", "시험 그룹", "참여 프로젝트")
        grant_menu(s, "TSTG", "SET01")
        for u in s.scalars(select(SyUser).join(SyRoleGroupMember).join(SyRoleGroup).where(SyRoleGroup.group_cd == "SYSADMIN")):
            if u.login_id != "pmsadmin":
                u.acct_status_cd = code("1006", "중지", session=s)
    make_user("ts5", ["TSTG"])
    cl = login_as("ts5")
    r = cl.post(f"{P}/actions/stop", json={"rows": [{"user_seq": me}], "params": {"reason": "x"}})
    assert r.status_code == 409 and "마지막 시스템 관리자" in r.json()["message"]
    assert code_name(get(db, "pmsadmin").acct_status_cd) == "사용"


def test_5_4_actions_need_read_write_permission(db, make_user, login_as):
    make_user("tgen3", ["GENERAL"])
    uid = make_user("ts6", ["GENERAL"])
    c = login_as("tgen3")
    for a in ("reset_pw", "stop", "enable", "review_done"):
        assert c.post(f"{P}/actions/{a}", json={"rows": [{"user_seq": uid}], "params": {"reason": "x"}}).status_code == 403


# ---------------------------------------------------------------- 규칙 4: 권한 검토 완료

def test_5_4_rule_4_review_done_clears_flag_and_does_not_touch_groups(admin, db, make_user):
    a, b = make_user("tv1", ["GENERAL", "PM"]), make_user("tv2", ["GENERAL"])
    with db() as s:
        s.get(SyUser, a).role_review_yn = True
    r = act(admin, "review_done", [a, b])
    assert r.status_code == 200 and "1명" in r.json()["message"]
    assert get(db, "tv1").role_review_yn is False
    with db() as s:
        gs = sorted(g.group_cd for g in s.scalars(select(SyRoleGroup).join(SyRoleGroupMember).where(SyRoleGroupMember.user_seq == a)))
    assert gs == ["GENERAL", "PM"]  # 그룹을 자동으로 바꾸지 않는다
    ev = audits(db, "tv1", "계정상태변경")
    assert len(ev) == 1 and "role_review" in ev[0].after_val and ev[0].reason == "권한 검토 완료"
    assert audits(db, "tv2") == []  # 표시가 없던 사람은 기록하지 않는다
    assert "없습니다" in act(admin, "review_done", [b]).json()["message"]


# ---------------------------------------------------------------- 01-04D 상세 창

def _detail(c, uid):
    r = c.post(f"{D}/query", json={"key": {"user_seq": uid}})
    assert r.status_code == 200, r.text
    return r.json()


def _save_groups(c, uid, **want):
    """want = {그룹코드: True/False}"""
    q = _detail(c, uid)
    rows = [{**g, "_state": "U", "member": want[g["group_cd"]]} for g in q["sheets"]["groups"]["rows"] if g["group_cd"] in want]
    return c.post(f"{D}/save", json={"head": q["head"], "sheets": {"groups": rows}})


def test_5_4_double_click_opens_the_detail_by_jump(admin, db, make_user):
    uid = make_user("td1", ["GENERAL"])
    r = admin.post(f"{P}/jump/open", json={"rows": [{"user_seq": uid}]})
    assert r.status_code == 200 and r.json() == {"program_id": "01-04D", "key": {"user_seq": uid}}
    assert admin.post(f"{P}/jump/open", json={"rows": []}).status_code == 422


def test_5_4_detail_tabs_and_content(admin, db, make_user, login_as):
    sync(db, biz_units=[bu("TB1")], depts=[dept("TD1", "원래팀"), dept("TD2", "새팀")], emps=[emp("TD0001", dept_cd="TD1")])
    uid = seq_of(db, "TD0001")
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):
        sync(db, emps=[emp("TD0001", dept_cd="TD2")])
    df = admin.get(f"{D}/def").json()["def"]
    assert [t["label"] for t in df["tabs"]] == ["기본정보", "권한그룹", "참여 프로젝트", "소속 이력", "접속 기록", "변경 기록"]
    assert (df["name"], df["kind"], df["buttons"]) == ("사용자 상세", "입력", ["query", "save"])
    assert all(f.get("readonly") for f in df["head"]["fields"] if not f.get("hidden"))  # 기본정보는 모두 회색
    q = _detail(admin, uid)
    h = q["head"]
    assert h["login_id"] == "TD0001" and h["dept_name"] == "새팀" and h["biz_unit_name"] == "TB1사업부" and h["role_review_yn"] is True
    assert h["acct_status_cd_nm"] == "사용" and h["grade_cd_nm"] == "대리" and h["user_kind_cd_nm"] == "내부"
    # 권한그룹: 사용 중인 그룹 전부 + 소속 체크
    gs = {g["group_cd"]: g for g in q["sheets"]["groups"]["rows"]}
    assert set(gs) >= {"SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "PARTNER", "AUDIT"}
    assert gs["GENERAL"]["member"] is True and gs["GENERAL"]["how"] == "자동" and gs["PM"]["member"] is False
    # 소속 이력: 최근이 위, 그때의 부서 이름
    hist = q["sheets"]["hist"]["rows"]
    assert [(r["valid_from"], r["valid_to"], r["dept_name"], r["cause"]) for r in hist] == [
        ("2027-01-05", "9999-12-31", "새팀", "동기화"), ("2000-01-01", "2027-01-04", "원래팀", "최초")]
    assert hist[0]["grade_cd_nm"] == "대리" and hist[0]["emp_status_cd_nm"] == "재직"
    # 변경 기록: 이 사용자에 대한 감사 기록(계정 생성·그룹 구성원 변경)
    ev = q["sheets"]["audits"]["rows"]
    assert {e["event_cd_nm"] for e in ev} == {"계정생성", "권한그룹구성원변경"} and all(e["actor_label"] == "연동:erp-to-pms" for e in ev)
    # 접속 기록: 최근 50건, 최근이 위
    with db() as s:
        for i in range(55):
            s.add(SyLoginLog(attempted_at=datetime(2027, 1, 1) + (datetime(2027, 1, 2) - datetime(2027, 1, 1)) * i / 55, login_id="TD0001",
                             user_seq=uid, result_cd=code("1013", "성공", session=s), client_ip="10.0.0.1", auth_method="자체"))
    logins = _detail(admin, uid)["sheets"]["logins"]["rows"]
    assert len(logins) == 50 and logins[0]["attempted_at"] > logins[-1]["attempted_at"] and logins[0]["result_cd_nm"] == "성공"
    assert admin.post(f"{D}/query", json={"key": {"user_seq": 999999}}).status_code == 404
    assert admin.post(f"{D}/query", json={}).json() == {"head": None, "sheets": {}}


def test_5_4_detail_participating_projects_read_from_02(admin, db, make_user):
    from pms.modules.pj.models import PjTeam, PjTeamRole

    from .test_org_sync import _project

    uid = make_user("td2", ["GENERAL"])
    with db() as s:
        p1 = _project(s, "HRS-D-001", pjt_name="1호기 보일러")
        p2 = _project(s, "HRS-D-002", pjt_name="끝난 프로젝트", mgmt_status_cd=code("2002", "종료", session=s))
        t1 = PjTeam(pjt_seq=p1.pjt_seq, user_seq=uid, join_from=date(2026, 12, 1))
        t2 = PjTeam(pjt_seq=p2.pjt_seq, user_seq=uid, join_from=date(2026, 6, 1))
        admin_seq = s.scalars(select(SyUser.user_seq).where(SyUser.login_id == "pmsadmin")).one()  # 관리자도 볼 수 있어야 이름이 보인다(권한 점검 8)
        s.add_all([t1, t2] + [PjTeam(pjt_seq=x.pjt_seq, user_seq=admin_seq, join_from=date(2026, 1, 1), is_active=True) for x in (p1, p2)])
        s.flush()
        s.add_all([PjTeamRole(team_seq=t1.team_seq, role_cd=code("1010", "팀원", session=s)),
                   PjTeamRole(team_seq=t1.team_seq, role_cd=code("1010", "PL", session=s))])
    rows = _detail(admin, uid)["sheets"]["projects"]["rows"]
    assert [(r["pjt_no"], r["pjt_name"], r["status"], r["join_from"]) for r in rows] == [
        ("HRS-D-001", "1호기 보일러", "진행", "2026-12-01"), ("HRS-D-002", "끝난 프로젝트", "종료", "2026-06-01")]
    assert sorted(rows[0]["roles"].split(", ")) == ["PL", "팀원"] and rows[1]["roles"] == ""


# ---------------------------------------------------------------- 규칙 6·7: 권한그룹 변경

def test_5_4_rule_6_7_group_change_is_audited_and_admin_groups_notify_audit_group(admin, db, make_user):
    uid = make_user("tg1", ["GENERAL"])
    watcher = make_user("tsec2", ["AUDIT"])
    r = _save_groups(admin, uid, PM=True, SYSADMIN=True)
    assert r.status_code == 200, r.text
    with db() as s:
        gs = sorted(g.group_cd for g in s.scalars(select(SyRoleGroup).join(SyRoleGroupMember).where(SyRoleGroupMember.user_seq == uid)))
        assert gs == ["GENERAL", "PM", "SYSADMIN"]
        assert s.get(SyRoleGroupMember, (s.scalars(select(SyRoleGroup.group_seq).where(SyRoleGroup.group_cd == "PM")).one(), uid)).auto_yn is False
    ev = audits(db, "tg1 / %", "권한그룹구성원변경")
    assert sorted(e.target_label for e in ev) == ["tg1 / PM", "tg1 / SYSADMIN"] and all(e.actor_label == "PMS 관리자" for e in ev)
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-ADMIN-CHANGE")).one()
        items = [i for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)) if "tg1" in i.message]
        assert len(items) >= 1 and watcher in {i.recipient_seq for i in items}  # PM은 알리지 않고 SYSADMIN만
        assert all("SYSADMIN" in i.message and "PMS 관리자" in i.message for i in items) and len(items) == len({i.recipient_seq for i in items})
    # 빼기도 기록하고 알린다
    n = len(audits(db, "tg1 / %"))
    assert _save_groups(admin, uid, SYSADMIN=False).status_code == 200
    assert len(audits(db, "tg1 / %")) == n + 1
    with db() as s:
        assert len([i for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)) if "tg1" in i.message and "해제" in i.message and "SYSADMIN" in i.message]) >= 1
    # AUDIT 구성원 변경도 알린다
    assert _save_groups(admin, uid, AUDIT=True).status_code == 200
    with db() as s:
        assert [i for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)) if "AUDIT" in i.message]


def test_5_4_rule_6_cannot_remove_self_or_last_sysadmin(admin, db, make_user, login_as):
    me = seq_of(db, "pmsadmin")
    r = _save_groups(admin, me, SYSADMIN=False)
    assert r.status_code == 409 and "자기 자신" in r.json()["message"]
    # 다른 그룹의 사람이 SET01을 열 수 있어도 마지막 한 명은 뺄 수 없다
    with db() as s:
        add_group(s, "TSTH", "시험 그룹2", "참여 프로젝트")
        grant_menu(s, "TSTH", "SET01")
        for u in s.scalars(select(SyUser).join(SyRoleGroupMember).join(SyRoleGroup).where(SyRoleGroup.group_cd == "SYSADMIN")):
            if u.login_id != "pmsadmin":
                u.acct_status_cd = code("1006", "중지", session=s)
    make_user("tg2", ["TSTH"])
    cl = login_as("tg2")
    r = _save_groups(cl, me, SYSADMIN=False)
    assert r.status_code == 409 and "마지막 시스템 관리자" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(SyRoleGroupMember).join(SyRoleGroup).where(SyRoleGroupMember.user_seq == me, SyRoleGroup.group_cd == "SYSADMIN")).first()


def test_5_6_partner_users_only_join_partner_allowed_groups(admin, db, make_user):
    p = make_user("tg3", ["PARTNER"], kind="협력업체")
    i = make_user("tg4", ["GENERAL"])
    assert _save_groups(admin, p, PM=True).status_code == 409  # 협력업체 허용이 꺼진 그룹
    assert _save_groups(admin, i, PARTNER=True).status_code == 409  # PARTNER에는 협력업체만
    with db() as s:
        assert [g.group_cd for g in s.scalars(select(SyRoleGroup).join(SyRoleGroupMember).where(SyRoleGroupMember.user_seq == p))] == ["PARTNER"]


def test_5_4_rule_4_saving_the_group_tab_clears_the_review_flag(admin, db, make_user):
    uid = make_user("tg5", ["GENERAL"])
    with db() as s:
        s.get(SyUser, uid).role_review_yn = True
    r = _save_groups(admin, uid)  # 바꾼 그룹이 없어도 저장하면 꺼진다
    assert r.status_code == 200 and "권한 검토 표시를 껐습니다" in r.json()["message"]
    assert get(db, "tg5").role_review_yn is False
    assert any("저장으로 권한 검토 완료" in (e.reason or "") for e in audits(db, "tg5", "계정상태변경"))


def test_5_4_detail_save_needs_read_write(db, make_user, login_as):
    uid = make_user("tg6", ["GENERAL"])
    c = login_as("tg6")
    assert c.post(f"{D}/save", json={"head": {"user_seq": uid}, "sheets": {}}).status_code == 403


def test_perm_8_detail_projects_tab_hides_names_of_projects_the_viewer_cannot_see(admin, db, make_user):
    """# 권한 점검 8 (01 8.6절): 참여 프로젝트 탭은 조회자가 볼 수 없는 프로젝트의 번호·역할은 남기고 이름을 가린다. 볼 수 있는 것은 그대로."""
    from pms.modules.pj.models import PjTeam, PjTeamRole

    from .test_org_sync import _project

    uid = make_user("td8", ["GENERAL"])
    with db() as s:
        admin_seq = s.scalars(select(SyUser.user_seq).where(SyUser.login_id == "pmsadmin")).one()
        seen = _project(s, "HRS-P8-001", pjt_name="열린 프로젝트 P8")
        secret = _project(s, "HRS-P8-002", pjt_name="통제기술 프로젝트 P8", sec_grade_cd=code("1008", "통제기술", session=s))
        s.add(PjTeam(pjt_seq=seen.pjt_seq, user_seq=admin_seq, join_from=date(2026, 1, 1), is_active=True))  # 관리자는 열린 프로젝트의 팀원
        t1 = PjTeam(pjt_seq=seen.pjt_seq, user_seq=uid, join_from=date(2026, 12, 1))
        t2 = PjTeam(pjt_seq=secret.pjt_seq, user_seq=uid, join_from=date(2026, 11, 1))
        s.add_all([t1, t2])
        s.flush()
        s.add(PjTeamRole(team_seq=t2.team_seq, role_cd=code("1010", "PL", session=s)))
    res = _detail(admin, uid)
    rows = {r["pjt_no"]: r for r in res["sheets"]["projects"]["rows"]}
    assert rows["HRS-P8-001"]["pjt_name"] == "열린 프로젝트 P8"
    assert rows["HRS-P8-002"]["pjt_name"] == "볼 수 없는 프로젝트" and rows["HRS-P8-002"]["roles"] == "PL"
    assert "통제기술 프로젝트 P8" not in str(res)
