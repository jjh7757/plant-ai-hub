"""IF-PMS-01 받는 처리 (01 7.6절 표의 줄마다, 4.1~4.3절, 7.10절). 서명한 요청으로 주소를 부르는 것 셋 + 나머지는 `apply_org_sync` 직접.

ERP가 보내는 본문의 모양(`erp.modules.hr.org_sync`): 행마다 `changed_at`, 코드값은 `{"code", "name"}`, 삭제는 `{"emp_no", "deleted", "changed_at"}`.
시험용 코드(`TB…` 사업부, `TD…` 부서, `TE…` 사번)는 시연 seed와 겹치지 않게 짓는다.
"""

import json
import re
import uuid
from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers
from plant_common.mail import mailer
from plant_common.security import verify_password

from pms.modules.sy.models import (
    IfAccount, IfLog, NtItem, NtMail, NtRule, SyAuditLog, SyBizUnit, SyCode, SyDept, SyDeptHist, SyLoginLog, SyRoleGroup,
    SyRoleGroupMember, SySession, SyUser, SyUserHist,
)
from pms.modules.sy.notify import EXTRACTORS
from pms.modules.sy.org_sync import apply_org_sync, send_temp_password
from pms.modules.sy.services import dept_of

ME = "/api/v1/pms/auth/me"

# ---------------------------------------------------------------- ERP 본문 만들기

STATUS = {"재직": "2003001", "휴직": "2003002", "퇴직": "2003003"}
ETYPE = {"정규직": "2002001", "기간제": "2002002", "소속외근로자": "2002003"}


def now_iso() -> str:
    return clock.now().isoformat()


def bu(cd, name=None, use=True, at=None):
    return {"biz_unit_cd": cd, "biz_unit_name": name if name is not None else f"{cd}사업부", "use_yn": use,
            "changed_at": at or now_iso()}


def dept(cd, name=None, up=None, bu_cd="TB1", use=True, at=None):
    return {"dept_cd": cd, "dept_name": name or f"{cd}부서", "up_dept_cd": up, "biz_unit_cd": bu_cd, "use_yn": use,
            "changed_at": at or now_iso()}


def emp(no, name=None, dept_cd="TD1", status="재직", etype="정규직", grade=("2004003", "대리"), duty=("2005001", "팀원"),
        email="default", cust=None, at=None):
    return {"emp_no": no, "emp_name": name or f"{no}님", "email": f"{no.lower()}@example.invalid" if email == "default" else email,
            "dept_cd": dept_cd, "grade": {"code": grade[0], "name": grade[1]} if grade else None,
            "duty": {"code": duty[0], "name": duty[1]} if duty else None,
            "work_status": {"code": STATUS[status], "name": status}, "employ_type": {"code": ETYPE[etype], "name": etype},
            "cust_name": cust, "changed_at": at or now_iso()}


def sync(db, *, kind="diff", biz_units=(), depts=(), emps=(), send_mail=False):
    with db() as s:
        return apply_org_sync(s, {"kind": kind, "biz_units": list(biz_units), "depts": list(depts), "emps": list(emps)},
                              send_mail=send_mail)


def base_org(db, *extra_depts):
    """부서 `TD1`(사업부 `TB1`)와 추가 부서."""
    return sync(db, biz_units=[bu("TB1")], depts=[dept("TD1"), *extra_depts])


def user(db, no) -> SyUser:
    with db() as s:
        return s.scalars(select(SyUser).where(SyUser.emp_no == no)).one()


def group_cds(db, no) -> list[str]:
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.emp_no == no)).one()
        return sorted(g.group_cd for g in s.scalars(select(SyRoleGroup).join(SyRoleGroupMember).where(SyRoleGroupMember.user_seq == u.user_seq)))


# ---------------------------------------------------------------- 공통

def test_7_6_common_older_changed_at_is_skipped(db):
    first = "2026-11-01T00:00:00"
    sync(db, biz_units=[bu("TB1", at=first)], depts=[dept("TD1", at=first)], emps=[emp("TE0001", at=first)])
    sync(db, biz_units=[bu("TB1", "새 이름", at="2026-12-02T10:00:00")], depts=[dept("TD1", "새 부서", at="2026-12-02T10:00:00")],
         emps=[emp("TE0001", "새 이름", at="2026-12-02T10:00:00")])
    out = sync(db, biz_units=[bu("TB1", "옛 이름", at="2026-12-01T10:00:00")], depts=[dept("TD1", "옛 부서", at="2026-12-01T10:00:00")],
               emps=[emp("TE0001", "옛 이름", at="2026-12-01T10:00:00")])
    assert out["processed"] == 0 and out["skipped"] == 3 and out["errors"] == []
    with db() as s:
        assert s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd == "TB1")).one().biz_unit_name == "새 이름"
        assert s.scalars(select(SyDept).where(SyDept.dept_cd == "TD1")).one().dept_name == "새 부서"
    assert user(db, "TE0001").user_name == "새 이름"
    # 같은 시각은 다시 반영한다(ERP가 오류 행을 다시 보내는 경우)
    out = sync(db, emps=[emp("TE0001", "다시", at="2026-12-02T10:00:00")])
    assert out["processed"] == 1 and user(db, "TE0001").user_name == "다시"
    assert user(db, "TE0001").sync_changed_at == datetime(2026, 12, 2, 10, 0, 0)


def test_7_6_body_shape_errors(db):
    with db() as s:
        out = apply_org_sync(s, {"kind": "weird"})
        assert out["errors"][0]["key"] is None and out["processed"] == 0
        assert apply_org_sync(s, [1, 2])["errors"][0]["kind"] == "payload"
        out = apply_org_sync(s, {"kind": "diff", "emps": [{"emp_name": "코드 없음"}, "문자열"]})
        assert [e["kind"] for e in out["errors"]] == ["emp", "emp"] and "사원번호" in out["errors"][0]["message"]


# ---------------------------------------------------------------- 사업부

def test_7_6_biz_unit_upsert_and_placeholder_name(db):
    out = sync(db, biz_units=[bu("TB1", "본사"), bu("TB2", "2공장", use=False)])
    assert out["processed"] == 2
    sync(db, biz_units=[bu("TB1", "본사 개명")])
    with db() as s:
        rows = {b.biz_unit_cd: b for b in s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd.in_(["TB1", "TB2"])))}
        assert rows["TB1"].biz_unit_name == "본사 개명" and rows["TB2"].use_yn is False
    # 부서가 가리키는 사업단위코드가 없으면 이름을 코드로 채워 만들고 경고한다
    out = sync(db, depts=[dept("TD2", bu_cd="TB9")])
    assert any("사업부 이름 미수신" in w and "TB9" in w for w in out["warnings"])
    with db() as s:
        b = s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd == "TB9")).one()
        assert b.biz_unit_name == "TB9" and b.sync_changed_at is None
    sync(db, biz_units=[bu("TB9", "나중에 온 이름")])  # 이름이 오면 덮어쓴다
    with db() as s:
        assert s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd == "TB9")).one().biz_unit_name == "나중에 온 이름"


# ---------------------------------------------------------------- 부서

def test_7_6_dept_two_passes_and_unknown_parent(db):
    # 자식이 부모보다 앞에 있어도 이어진다(두 번 돈다)
    out = sync(db, biz_units=[bu("TB1")], depts=[dept("TD12", up="TD11"), dept("TD11", up="TD10"), dept("TD10")])
    assert out["errors"] == [] and out["warnings"] == [] and out["processed"] == 4
    with db() as s:
        d = {x.dept_cd: x for x in s.scalars(select(SyDept).where(SyDept.dept_cd.in_(["TD10", "TD11", "TD12"])))}
        assert d["TD12"].up_dept_seq == d["TD11"].dept_seq and d["TD11"].up_dept_seq == d["TD10"].dept_seq
        assert d["TD10"].up_dept_seq is None
    # 상위를 끝까지 못 찾으면 비우고 경고
    out = sync(db, depts=[dept("TD13", up="NOPE")])
    assert any("NOPE" in w for w in out["warnings"]) and out["errors"] == []
    with db() as s:
        assert s.scalars(select(SyDept).where(SyDept.dept_cd == "TD13")).one().up_dept_seq is None


def test_7_6_dept_up_cycle_is_broken(db):
    out = sync(db, biz_units=[bu("TB1")], depts=[dept("TD21", up="TD22"), dept("TD22", up="TD21")])
    assert any("고리" in w for w in out["warnings"])
    with db() as s:
        d = {x.dept_cd: x for x in s.scalars(select(SyDept).where(SyDept.dept_cd.in_(["TD21", "TD22"])))}
        # 앞의 행이 먼저 이어지고, 뒤의 행이 고리를 만들게 되면 상위를 비운다
        assert d["TD21"].up_dept_seq == d["TD22"].dept_seq and d["TD22"].up_dept_seq is None


def test_7_6_dept_history_closes_yesterday_opens_today(db):
    with clock.freeze(datetime(2026, 12, 10, 9, 0)):
        sync(db, biz_units=[bu("TB1"), bu("TB2")], depts=[dept("TD30", "옛 이름"), dept("TD31", "상위")])
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):
        sync(db, depts=[dept("TD30", "새 이름", up="TD31", bu_cd="TB2")])
        sync(db, depts=[dept("TD30", "새 이름", up="TD31", bu_cd="TB2")])  # 그대로 다시 와도 이력은 늘지 않는다
    with db() as s:
        d = s.scalars(select(SyDept).where(SyDept.dept_cd == "TD30")).one()
        rows = s.scalars(select(SyDeptHist).where(SyDeptHist.dept_seq == d.dept_seq).order_by(SyDeptHist.valid_from)).all()
        assert [(r.valid_from, r.valid_to, r.dept_name, r.cause) for r in rows] == [
            (date(2000, 1, 1), date(2027, 1, 4), "옛 이름", "동기화"), (date(2027, 1, 5), date(9999, 12, 31), "새 이름", "동기화")]
        assert rows[0].up_dept_seq is None and rows[1].up_dept_seq == s.scalars(select(SyDept.dept_seq).where(SyDept.dept_cd == "TD31")).one()
        assert rows[0].biz_unit_seq != rows[1].biz_unit_seq
    # 같은 날 또 바뀌면 그 날의 줄을 고친다(유일 색인을 지킨다)
    with clock.freeze(datetime(2027, 1, 5, 15, 0)):
        sync(db, depts=[dept("TD30", "그날 또 바뀜", up="TD31", bu_cd="TB2")])
    with db() as s:
        d = s.scalars(select(SyDept).where(SyDept.dept_cd == "TD30")).one()
        rows = s.scalars(select(SyDeptHist).where(SyDeptHist.dept_seq == d.dept_seq).order_by(SyDeptHist.valid_from)).all()
        assert len(rows) == 2 and rows[1].dept_name == "그날 또 바뀜"


def test_7_6_dept_closed_on_follows_use_yn(db):
    with clock.freeze(datetime(2026, 12, 10, 9, 0)):
        sync(db, biz_units=[bu("TB1")], depts=[dept("TD40")])
    with clock.freeze(datetime(2027, 2, 1, 9, 0)):
        sync(db, depts=[dept("TD40", use=False)])
    with db() as s:
        d = s.scalars(select(SyDept).where(SyDept.dept_cd == "TD40")).one()
        assert d.use_yn is False and d.closed_on == date(2027, 2, 1)
        last = s.scalars(select(SyDeptHist).where(SyDeptHist.dept_seq == d.dept_seq).order_by(SyDeptHist.valid_from.desc())).first()
        assert last.use_yn is False and last.valid_from == date(2027, 2, 1)
    with clock.freeze(datetime(2027, 3, 1, 9, 0)):
        sync(db, depts=[dept("TD40", use=True)])
    with db() as s:
        d = s.scalars(select(SyDept).where(SyDept.dept_cd == "TD40")).one()
        assert d.use_yn is True and d.closed_on is None
    # 처음부터 사용 안 함으로 온 부서는 오늘이 종료일이다
    with clock.freeze(datetime(2027, 3, 2, 9, 0)):
        sync(db, depts=[dept("TD41", use=False)])
    with db() as s:
        assert s.scalars(select(SyDept).where(SyDept.dept_cd == "TD41")).one().closed_on == date(2027, 3, 2)


def test_7_6_dept_row_errors_are_isolated(db):
    out = sync(db, biz_units=[bu("TB1")], depts=[dept("TD50"), {"dept_cd": "TD51", "up_dept_cd": None, "biz_unit_cd": "TB1"},
                                              {"dept_cd": "TD52", "dept_name": "사업부 없음"}])
    assert sorted(e["key"] for e in out["errors"]) == ["TD51", "TD52"] and all(e["kind"] == "dept" for e in out["errors"])
    with db() as s:
        assert s.scalars(select(SyDept).where(SyDept.dept_cd == "TD50")).first() is not None
        assert s.scalars(select(SyDept).where(SyDept.dept_cd.in_(["TD51", "TD52"]))).all() == []


# ---------------------------------------------------------------- 사원: 처음 봄

PW = re.compile(r"임시 비밀번호: (\S+)")


def test_7_6_new_active_emp_creates_account_group_and_temp_password_mail(db, client):
    base_org(db)
    n_mail = len(mailer().sent)
    out = sync(db, emps=[emp("TE0100", "시험 신규")], send_mail=True)
    assert out["processed"] == 1 and out["errors"] == []
    u = user(db, "TE0100")
    assert u.login_id == "TE0100" and code_name(u.acct_status_cd) == "사용" and code_name(u.pw_type_cd) == "임시"
    assert code_name(u.user_kind_cd) == "내부" and code_name(u.emp_status_cd) == "재직" and u.partner_name is None
    assert code_name(u.grade_cd) == "대리" and code_name(u.duty_cd) == "팀원" and u.dept_seq is not None
    assert u.pw_changed_at is not None and u.fail_count == 0 and u.role_review_yn is False
    with db() as s:
        m = s.get(SyRoleGroupMember, (s.scalars(select(SyRoleGroup.group_seq).where(SyRoleGroup.group_cd == "GENERAL")).one(), u.user_seq))
        assert m is not None and m.auto_yn is True  # 기본 그룹(`auto_yn` 1)
        # 소속 이력 첫 줄
        h = s.scalars(select(SyUserHist).where(SyUserHist.user_seq == u.user_seq)).one()
        assert h.valid_to == date(9999, 12, 31) and h.cause == "최초" and h.dept_seq == u.dept_seq
    # 메일은 알림 엔진을 기다리지 않고 바로 간다. 비밀번호는 메일 본문에만 있다
    assert len(mailer().sent) == n_mail + 1
    sent = mailer().sent[-1]
    assert sent.to == "te0100@example.invalid" and "계정이 만들어졌습니다" in sent.subject
    pw = PW.search(sent.body).group(1)
    assert len(pw) == 12 and verify_password(u.pw_hash, pw)
    assert any(c.isdigit() for c in pw) and any(c.islower() for c in pw) and any(c.isupper() for c in pw)
    r = client.post("/api/v1/pms/auth/login", json={"user_id": "TE0100", "password": pw})
    assert r.status_code == 200 and r.json()["next"] == "password"  # 임시 비밀번호라 바꿔야 한다
    with db() as s:
        item = s.scalars(select(NtItem).join(NtRule).where(NtRule.rule_cd == "SY-ACCOUNT-NEW", NtItem.recipient_seq == u.user_seq)).one()
        assert code_name(item.mail_status_cd) == "발송" and item.mail_seq is not None
        mail = s.get(NtMail, item.mail_seq)
        assert code_name(mail.status_cd) == "발송" and mail.to_addr == "te0100@example.invalid" and mail.sent_at is not None
        assert pw not in mail.body_html and "********" in mail.body_html
        # 7.10절: 비밀번호는 어느 기록에도 넣지 않는다
        for model in (NtItem, NtMail, SyAuditLog, IfLog):
            for row in s.scalars(select(model)):
                assert not any(pw in str(getattr(row, c.name)) for c in model.__table__.columns), model.__name__
        ev = s.scalars(select(SyAuditLog).where(SyAuditLog.target_label.like("TE0100%"))).all()
        assert {code_name(e.event_cd) for e in ev} == {"계정생성", "권한그룹구성원변경"}
        assert all(e.actor_kind == "연동" and e.actor_label == "연동:erp-to-pms" for e in ev)


def test_7_6_new_partner_emp_gets_partner_kind_group_and_company(db):
    base_org(db)
    sync(db, emps=[emp("TX0001", "시험 협력", etype="소속외근로자", cust="시험비파괴(주)", grade=None, duty=None),
                   emp("TE0101", "시험 내부", cust="무시될 업체")])
    p, i = user(db, "TX0001"), user(db, "TE0101")
    assert code_name(p.user_kind_cd) == "협력업체" and p.partner_name == "시험비파괴(주)" and p.grade_cd is None and p.duty_cd is None
    assert code_name(p.emp_type_cd) == "소속외근로자" and group_cds(db, "TX0001") == ["PARTNER"]
    assert code_name(i.user_kind_cd) == "내부" and i.partner_name is None and group_cds(db, "TE0101") == ["GENERAL"]


@pytest.mark.parametrize("status", ["휴직", "퇴직"])
def test_7_6_new_inactive_emp_is_created_stopped(db, status):
    base_org(db)
    n_mail = len(mailer().sent)
    sync(db, emps=[emp(f"TE02{status[0] == '휴' and 1 or 2}", status=status)], send_mail=True)
    u = user(db, f"TE02{status[0] == '휴' and 1 or 2}")
    assert code_name(u.acct_status_cd) == "중지" and code_name(u.stop_reason_cd) == status and u.pw_hash is None
    assert group_cds(db, u.emp_no) == [] and len(mailer().sent) == n_mail
    assert (u.retired_on is not None) == (status == "퇴직")


def test_7_6_send_mail_false_makes_no_password_and_no_mail(db):
    base_org(db)
    n = len(mailer().sent)
    sync(db, emps=[emp("TE0103")], send_mail=False)
    u = user(db, "TE0103")
    assert u.pw_hash is None and len(mailer().sent) == n and code_name(u.acct_status_cd) == "사용"
    with db() as s:
        assert s.scalars(select(NtItem).join(NtRule).where(NtRule.rule_cd == "SY-ACCOUNT-NEW", NtItem.recipient_seq == u.user_seq)).first() is None


def test_7_6_missing_email_warns_and_mail_status_is_none(db):
    base_org(db)
    n = len(mailer().sent)
    out = sync(db, emps=[emp("TE0104", email=None)], send_mail=True)
    assert any("이메일 없음" in w and "TE0104" in w for w in out["warnings"]) and out["processed"] == 1
    u = user(db, "TE0104")
    assert len(mailer().sent) == n
    with db() as s:
        item = s.scalars(select(NtItem).join(NtRule).where(NtRule.rule_cd == "SY-ACCOUNT-NEW", NtItem.recipient_seq == u.user_seq)).one()
        assert code_name(item.mail_status_cd) == "메일없음" and item.mail_seq is None


def test_7_6_unknown_dept_leaves_dept_empty_and_warns_then_resolves(db):
    base_org(db)
    out = sync(db, emps=[emp("TE0105", dept_cd="NODEPT")])
    assert out["processed"] == 1 and any("NODEPT" in w for w in out["warnings"])
    u = user(db, "TE0105")
    assert u.dept_seq is None and u.role_review_yn is False
    # 다음 동기화로 부서가 오면 풀린다(부서 미확인이 사라질 뿐 권한 검토 표시는 켜지지 않는다)
    sync(db, depts=[dept("NODEPT")], emps=[emp("TE0105", dept_cd="NODEPT")])
    u = user(db, "TE0105")
    assert u.dept_seq is not None and u.role_review_yn is False


def test_7_6_new_grade_and_duty_codes_become_minor_codes(db):
    base_org(db)
    sync(db, emps=[emp("TE0106", grade=("2004901", "시험직급"), duty=("2005901", "시험직책")),
                   emp("TE0107", grade=("2004901", "시험직급"), duty=("2005901", "시험직책")),
                   emp("TE0108", grade=("2004003", "대리"))])
    with db() as s:
        g = s.scalars(select(SyCode).where(SyCode.major_cd == "1003", SyCode.ext_cd == "2004901")).all()
        d = s.scalars(select(SyCode).where(SyCode.major_cd == "1004", SyCode.ext_cd == "2005901")).all()
        assert len(g) == 1 and g[0].code_name == "시험직급" and g[0].code_cd.startswith("1003")
        assert len(d) == 1 and d[0].code_name == "시험직책" and d[0].code_cd.startswith("1004")
        assert code("1003", "시험직급", session=s) == g[0].code_cd  # 코드 캐시가 비워져 바로 찾는다
        assert len(s.scalars(select(SyCode).where(SyCode.major_cd == "1003", SyCode.code_name == "대리")).all()) == 1
    assert user(db, "TE0106").grade_cd == user(db, "TE0107").grade_cd != user(db, "TE0108").grade_cd


def test_7_6_unknown_work_status_or_employ_type_fails_only_that_row(db):
    base_org(db)
    bad1, bad2 = emp("TE0110"), emp("TE0111")
    bad1["work_status"] = {"code": "2003099", "name": "견습"}
    bad2["employ_type"] = {"code": "2002099", "name": "프리랜서"}
    out = sync(db, emps=[bad1, emp("TE0112"), bad2])
    assert out["processed"] == 1
    assert [(e["key"], e["kind"]) for e in out["errors"]] == [("TE0110", "emp"), ("TE0111", "emp")]
    assert "견습" in out["errors"][0]["message"] and "프리랜서" in out["errors"][1]["message"]
    with db() as s:
        assert [u.emp_no for u in s.scalars(select(SyUser).where(SyUser.emp_no.in_(["TE0110", "TE0111", "TE0112"])))] == ["TE0112"]


# ---------------------------------------------------------------- 사원: 변경

def test_7_6_dept_move_opens_history_and_flags_role_review(db):
    with clock.freeze(datetime(2026, 12, 10, 9, 0)):
        base_org(db, dept("TD2"))
        sync(db, emps=[emp("TE0120", dept_cd="TD1")])
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):
        sync(db, emps=[emp("TE0120", dept_cd="TD2", name="개명")])
    u = user(db, "TE0120")
    assert u.role_review_yn is True and u.user_name == "개명"
    with db() as s:
        rows = s.scalars(select(SyUserHist).where(SyUserHist.user_seq == u.user_seq).order_by(SyUserHist.valid_from)).all()
        assert [(r.valid_from, r.valid_to, r.cause) for r in rows] == [
            (date(2000, 1, 1), date(2027, 1, 4), "최초"), (date(2027, 1, 5), date(9999, 12, 31), "동기화")]
        d1, d2 = (s.scalars(select(SyDept.dept_seq).where(SyDept.dept_cd == c)).one() for c in ("TD1", "TD2"))
        assert dept_of(u.user_seq, date(2026, 12, 31), session=s) == d1 and dept_of(u.user_seq, date(2027, 1, 5), session=s) == d2
    # 그룹은 자동으로 바꾸지 않는다
    assert group_cds(db, "TE0120") == ["GENERAL"]


def test_7_6_grade_duty_status_change_makes_history_without_review(db):
    with clock.freeze(datetime(2026, 12, 10, 9, 0)):
        base_org(db)
        sync(db, emps=[emp("TE0121")])
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):
        sync(db, emps=[emp("TE0121", grade=("2004004", "과장"), duty=("2005003", "팀장"))])
    u = user(db, "TE0121")
    assert u.role_review_yn is False and code_name(u.grade_cd) == "과장" and code_name(u.duty_cd) == "팀장"
    with db() as s:
        rows = s.scalars(select(SyUserHist).where(SyUserHist.user_seq == u.user_seq).order_by(SyUserHist.valid_from)).all()
        assert len(rows) == 2 and code_name(rows[0].grade_cd) == "대리" and code_name(rows[1].grade_cd) == "과장"
    # 이름·이메일만 바뀌면 이력은 늘지 않는다
    with clock.freeze(datetime(2027, 2, 1, 9, 0)):
        sync(db, emps=[emp("TE0121", name="이름만", email="new@example.invalid", grade=("2004004", "과장"), duty=("2005003", "팀장"))])
    with db() as s:
        assert len(s.scalars(select(SyUserHist).where(SyUserHist.user_seq == u.user_seq)).all()) == 2
    assert user(db, "TE0121").email == "new@example.invalid"


# ---------------------------------------------------------------- 휴직·복직·퇴직 (4.2·4.3절)

def test_4_3_leave_stops_account_ends_sessions_and_return_restores(db, make_user, make_dept, login_as):
    base_org(db)
    make_user("TE0130", ["GENERAL"])
    c = login_as("TE0130")
    assert c.get(ME).status_code == 200
    sync(db, emps=[emp("TE0130", status="휴직")])
    u = user(db, "TE0130")
    assert code_name(u.acct_status_cd) == "중지" and code_name(u.stop_reason_cd) == "휴직" and group_cds(db, "TE0130") == ["GENERAL"]
    assert c.get(ME).status_code == 401  # 세션 끊김
    with db() as s:
        assert s.scalars(select(SySession).where(SySession.user_seq == u.user_seq)).one().end_reason == "계정중지"
        ev = [e for e in s.scalars(select(SyAuditLog).where(SyAuditLog.target_label == "TE0130")) if code_name(e.event_cd) == "계정상태변경"]
        assert len(ev) == 1 and ev[0].actor_label == "연동:erp-to-pms" and "휴직" in ev[0].after_val
    # 휴직 → 재직: 사유가 휴직인 중지만 사용으로
    sync(db, emps=[emp("TE0130", status="재직")])
    u = user(db, "TE0130")
    assert code_name(u.acct_status_cd) == "사용" and u.stop_reason_cd is None


def test_4_2_return_does_not_undo_an_admin_stop(db, make_user):
    base_org(db)
    make_user("TE0131", ["GENERAL"])
    sync(db, emps=[emp("TE0131", status="휴직")])
    with db() as s:  # 관리자가 휴직 중에 따로 중지했다
        u = s.scalars(select(SyUser).where(SyUser.emp_no == "TE0131")).one()
        u.stop_reason_cd, u.stop_note = code("1016", "관리자", session=s), "점검"
    sync(db, emps=[emp("TE0131", status="재직")])
    u = user(db, "TE0131")
    assert code_name(u.acct_status_cd) == "중지" and code_name(u.stop_reason_cd) == "관리자"


def test_4_3_retire_stops_account_ends_sessions_removes_groups(db, make_user, login_as):
    base_org(db)
    make_user("TE0132", ["GENERAL", "PM"])
    c = login_as("TE0132")
    with clock.freeze(datetime(2027, 3, 3, 9, 0)):
        sync(db, emps=[emp("TE0132", status="퇴직")])
    u = user(db, "TE0132")
    assert code_name(u.acct_status_cd) == "중지" and code_name(u.stop_reason_cd) == "퇴직" and u.retired_on == date(2027, 3, 3)
    assert group_cds(db, "TE0132") == []
    assert c.get(ME).status_code == 401
    with db() as s:
        assert s.scalars(select(SySession).where(SySession.user_seq == u.user_seq)).one().end_reason == "계정중지"
        ev = [e for e in s.scalars(select(SyAuditLog).where(SyAuditLog.target_label.like("TE0132%")))]
        kinds = sorted(code_name(e.event_cd) for e in ev)
        assert kinds == ["계정상태변경", "권한그룹구성원변경", "권한그룹구성원변경"]
        assert all(e.actor_kind == "연동" and e.actor_label == "연동:erp-to-pms" for e in ev)


def test_4_3_retire_of_admin_group_member_notifies_audit_group(db, make_user):
    base_org(db)
    make_user("TE0133", ["GENERAL", "SYSADMIN"])
    watcher = make_user("tsec1", ["AUDIT"])
    sync(db, emps=[emp("TE0133", status="퇴직")])
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-ADMIN-CHANGE")).one()
        items = [i for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)) if "TE0133" in i.message]
        assert items and watcher in {i.recipient_seq for i in items} and "SYSADMIN" in items[0].message


def test_4_2_rehire_restores_account_default_group_and_new_temp_password(db, make_user):
    base_org(db)
    make_user("TE0134", ["GENERAL", "PM"])
    sync(db, emps=[emp("TE0134", status="퇴직")])
    n = len(mailer().sent)
    sync(db, emps=[emp("TE0134", status="재직")], send_mail=True)
    u = user(db, "TE0134")
    assert code_name(u.acct_status_cd) == "사용" and u.stop_reason_cd is None and u.retired_on is None
    assert group_cds(db, "TE0134") == ["GENERAL"]  # 기본 그룹만 다시(PM은 관리자가 다시 준다)
    assert len(mailer().sent) == n + 1 and PW.search(mailer().sent[-1].body)


def test_4_3_pm_gone_notifies_pmo_and_pmo_group_immediately(db, make_user):
    base_org(db)
    pm = make_user("TE0135", ["GENERAL", "PM"])
    pmo_owner, pmo_member = make_user("tpmo1", ["PMO"]), make_user("tpmo2", ["PMO"])
    stranger = make_user("tgen1", ["GENERAL"])
    with db() as s:
        run = _project(s, "HRS-T-001", pm_user_seq=pm, pmo_user_seq=pmo_owner)
        _project(s, "HRS-T-002", pm_user_seq=pm, pmo_user_seq=pmo_owner, mgmt_status_cd=code("2002", "종료", session=s))  # 끝난 프로젝트는 알리지 않는다
        _project(s, "HRS-T-003", pm_user_seq=stranger, pmo_user_seq=pmo_owner)  # 다른 사람의 프로젝트
        run_seq = run.pjt_seq
    sync(db, emps=[emp("TE0135", status="퇴직")])
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-PM-GONE")).one()
        items = s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq, NtItem.pjt_seq.is_not(None))).all()
        mine = [i for i in items if i.pjt_seq == run_seq]
        assert {i.recipient_seq for i in mine} >= {pmo_owner, pmo_member}
        assert all("HRS-T-001" in i.message and "퇴직" in i.message for i in mine)
        assert not [i for i in items if "HRS-T-002" in i.message or "HRS-T-003" in i.message]
        assert all(code_name(i.importance_cd) == "긴급" for i in mine)
    # 휴직도 같다
    make_user("TE0136", ["PM"])
    with db() as s:
        _project(s, "HRS-T-004", pm_user_seq=s.scalars(select(SyUser.user_seq).where(SyUser.emp_no == "TE0136")).one(), pmo_user_seq=pmo_owner)
    sync(db, emps=[emp("TE0136", status="휴직")])
    with db() as s:
        assert any("HRS-T-004" in i.message and "휴직" in i.message for i in s.scalars(select(NtItem)))


def _project(s, no, **kw):
    from pms.modules.pj.models import PjProject

    base = dict(pjt_guid=str(uuid.uuid4()), erp_pjt_no=no, pjt_name=f"시험 {no}", kind_cd=code("2003", "국내 수주", session=s),
                mgmt_status_cd=code("2002", "진행", session=s), status_cd=code("2001", "시작전", session=s),
                sec_grade_cd=code("1008", "사내", session=s), data_origin_cd=code("1009", "자사", session=s))
    base.update(kw)
    p = PjProject(**base)
    s.add(p)
    s.flush()
    return p


# ---------------------------------------------------------------- 삭제·전체

def test_7_6_deleted_marks_user_when_no_login_and_no_records(db):
    base_org(db)
    sync(db, emps=[emp("TE0140"), emp("TE0141")])
    with db() as s:  # TE0141은 로그인한 적이 있다
        s.scalars(select(SyUser).where(SyUser.emp_no == "TE0141")).one().last_login_at = clock.now()
    out = sync(db, emps=[{"emp_no": "TE0140", "deleted": True, "changed_at": now_iso()},
                         {"emp_no": "TE0141", "deleted": True, "changed_at": now_iso()},
                         {"emp_no": "NOBODY", "deleted": True, "changed_at": now_iso()}])
    assert out["errors"] == [] and any("TE0141" in w and "기록" in w for w in out["warnings"])
    a, b = user(db, "TE0140"), user(db, "TE0141")
    assert a.is_deleted is True and code_name(a.acct_status_cd) == "중지"
    assert b.is_deleted is False and code_name(b.acct_status_cd) == "사용"


def test_7_6_deleted_is_ignored_when_user_has_other_records(db):
    base_org(db)
    sync(db, emps=[emp("TE0142")])
    with db() as s:  # 로그인은 안 했지만 그 사람이 남긴 기록(로그인 시도 기록)이 있다
        u = s.scalars(select(SyUser).where(SyUser.emp_no == "TE0142")).one()
        s.add(SyLoginLog(attempted_at=clock.now(), login_id="TE0142", user_seq=u.user_seq, result_cd=code("1013", "비밀번호오류", session=s)))
    out = sync(db, emps=[{"emp_no": "TE0142", "deleted": True, "changed_at": now_iso()}])
    assert any("TE0142" in w for w in out["warnings"]) and user(db, "TE0142").is_deleted is False


def test_7_6_full_request_never_warns_per_request_and_marks_the_users_it_carries(db):
    """# ERP는 `kind: full`도 한 요청에 한 행씩 보낸다. 요청 하나만 보고 "전체 목록에 없는 사용자"를 세면 사원 수만큼 거짓 경고가 나므로 수신 처리는 경고하지 않고,
    실려 온 사용자에 `full_seen_at`만 적는다(`diff`는 적지 않는다). 사용자는 지우지 않는다."""
    base_org(db)
    sync(db, emps=[emp("TE0150"), emp("TE0151")])
    assert user(db, "TE0150").full_seen_at is None
    with clock.freeze(datetime(2027, 1, 18, 3, 0)):
        out = sync(db, kind="full", emps=[emp("TE0150")])
        assert not any("전체 목록에 없는" in w for w in out["warnings"])  # TE0151은 이 요청에 없지만 요청 단위로는 알 수 없다
        assert not any("전체 목록에 없는" in w for w in sync(db, kind="diff", emps=[emp("TE0150")])["warnings"])
    assert user(db, "TE0150").full_seen_at == datetime(2027, 1, 18, 3, 0) and user(db, "TE0151").full_seen_at is None
    assert user(db, "TE0151").is_deleted is False and code_name(user(db, "TE0151").acct_status_cd) == "사용"


def test_7_6_full_bundle_absent_users_are_reported_once_after_the_bundle_passed(db):
    """# 전체 동기화 묶음이 지난 뒤(마지막 `full` 행이 온 지 1시간 뒤부터 `01.sync.missing_hours`까지) 그 묶음에 한 번도 오지 않은 사용자를 `SY.SYNC.CHECK`가 한 번 알린다.
    묶음이 오는 중(1시간 안)에는 알리지 않고, 묶음에 온 사용자와 지워진 사용자는 빼며, 같은 묶음은 그 창이 지나면 다시 알리지 않는다."""
    from plant_common.jobs import JOBS, JobContext

    from pms.modules.sy.jobs.sync_check import full_sync_absent

    base_org(db)
    sync(db, emps=[emp("TE0150"), emp("TE0151"), emp("TE0152"), emp("TE0153")])
    sync(db, emps=[{"emp_no": "TE0153", "deleted": True, "changed_at": now_iso()}])  # 한 번도 로그인하지 않은 사용자라 지워졌다
    with clock.freeze(datetime(2027, 1, 18, 2, 10)):
        for no in ("TE0150", "TE0152"):  # ERP가 사원마다 한 요청씩 쏟는다. TE0151은 ERP에 없다
            sync(db, kind="full", emps=[emp(no)])
    with db() as s:
        assert full_sync_absent(s, datetime(2027, 1, 18, 2, 40)) == (None, [])  # 묶음이 아직 오는 중일 수 있다
        last, absent = full_sync_absent(s, datetime(2027, 1, 18, 8, 0))
        got = {u.emp_no for u in absent}
        assert last == datetime(2027, 1, 18, 2, 10)
        assert "TE0151" in got and not ({"TE0150", "TE0152", "TE0153"} & got)
        assert full_sync_absent(s, datetime(2027, 1, 20, 8, 0)) == (None, [])  # 26시간이 지난 묶음은 이미 알렸다
        job = JOBS["SY.SYNC.CHECK"](JobContext(s, 0, "SY.SYNC.CHECK", "SY.SYNC.CHECK", 0, "예약", datetime(2027, 1, 18, 8, 0), {}))
        assert job.warnings >= 1 and "전체 동기화" in job.detail and f"{len(absent)}명" in job.detail  # 시연 seed 사용자도 이 시험의 묶음에는 오지 않았다
        quiet = JOBS["SY.SYNC.CHECK"](JobContext(s, 0, "SY.SYNC.CHECK", "SY.SYNC.CHECK", 0, "예약", datetime(2027, 1, 20, 8, 0), {}))
        assert "전체 동기화" not in (quiet.detail or "")


def test_7_6_resending_the_same_body_changes_nothing(db):
    with clock.freeze(datetime(2026, 12, 10, 9, 0)):
        body = dict(biz_units=[bu("TB1")], depts=[dept("TD1"), dept("TD2", up="TD1")], emps=[emp("TE0160")])
        sync(db, **body)
    with clock.freeze(datetime(2026, 12, 11, 9, 0)):
        out = sync(db, **body)
    assert out["errors"] == [] and out["warnings"] == []
    with db() as s:
        assert len(s.scalars(select(SyDeptHist).join(SyDept).where(SyDept.dept_cd.in_(["TD1", "TD2"]))).all()) == 2
        assert len(s.scalars(select(SyUserHist).join(SyUser).where(SyUser.emp_no == "TE0160")).all()) == 1
        assert len(s.scalars(select(SyUser).where(SyUser.emp_no == "TE0160")).all()) == 1


# ---------------------------------------------------------------- send_temp_password

def test_7_5_send_temp_password_for_reset_masks_the_log_and_resets_state(db, make_user):
    uid = make_user("TE0170", ["GENERAL"], email="reset@example.invalid")
    n = len(mailer().sent)
    with db() as s:
        u = s.get(SyUser, uid)
        u.fail_count = 3
        old = u.pw_hash
        assert send_temp_password(s, u, "SY-PW-RESET") is True
        assert u.pw_hash != old and u.fail_count == 0 and code_name(u.pw_type_cd) == "임시" and u.pw_prev_hash == old
    assert len(mailer().sent) == n + 1 and "초기화" in mailer().sent[-1].subject
    pw = PW.search(mailer().sent[-1].body).group(1)
    with db() as s:
        u = s.get(SyUser, uid)
        assert verify_password(u.pw_hash, pw)
        item = s.scalars(select(NtItem).join(NtRule).where(NtRule.rule_cd == "SY-PW-RESET", NtItem.recipient_seq == uid)).one()
        mail = s.get(NtMail, item.mail_seq)
        assert code_name(item.mail_status_cd) == "발송" and pw not in item.message and pw not in mail.body_html


def test_7_5_send_temp_password_without_email_sends_nothing(db, make_user):
    uid = make_user("TE0171", ["GENERAL"], email="")
    n = len(mailer().sent)
    with db() as s:
        assert send_temp_password(s, s.get(SyUser, uid), "SY-PW-RESET") is False
    assert len(mailer().sent) == n


def test_7_5_send_temp_password_mail_failure_is_recorded(db, make_user, monkeypatch):
    uid = make_user("TE0172", ["GENERAL"])

    class Boom:
        def send(self, mail):
            raise RuntimeError("smtp down")

    from plant_common.mail import set_mailer

    set_mailer(Boom())
    with db() as s:
        assert send_temp_password(s, s.get(SyUser, uid), "SY-PW-RESET") is False
    with db() as s:
        item = s.scalars(select(NtItem).join(NtRule).where(NtRule.rule_cd == "SY-PW-RESET", NtItem.recipient_seq == uid)).one()
        mail = s.get(NtMail, item.mail_seq)
        assert code_name(mail.status_cd) == "실패" and mail.last_error == "RuntimeError" and mail.sent_at is None


# ---------------------------------------------------------------- 연동 주소 (서명한 요청)

@pytest.fixture()
def key(db):
    with db() as s:
        recv = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one()
        return accounts.issue_key(recv)


def _post(client, raw, payload, *, request_id=None):
    body = json.dumps(payload, ensure_ascii=False).encode()
    h = sign_headers("erp-to-pms", derive_sign_key(raw), body, method="POST", url="/if/v1/pms/org-sync", request_id=request_id)
    return client.post("/if/v1/pms/org-sync", content=body, headers=h)


def test_if_pms_01_endpoint_applies_body_and_answers_shape(client, key, db):
    body = {"kind": "diff", "biz_units": [bu("TB1")], "depts": [dept("TD1")], "emps": [emp("TE0180", "연동 신규")]}
    r = _post(client, key, body)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["result"] == "ok" and j["processed"] == 3 and j["errors"] == [] and j["warnings"] == []
    assert user(db, "TE0180").user_name == "연동 신규"
    # 같은 사원의 이름만 바뀐 다음 차분(ERP는 한 건에 한 행을 싣는다)
    r = _post(client, key, {"kind": "diff", "emps": [emp("TE0180", "바뀐 이름")]})
    assert r.json()["processed"] == 1 and user(db, "TE0180").user_name == "바뀐 이름"


def test_if_pms_01_partial_errors_are_200_and_carry_row_keys(client, key, db):
    bad = emp("TE0181")
    bad["work_status"] = {"code": "2003099", "name": "견습"}
    r = _post(client, key, {"kind": "diff", "biz_units": [bu("TB1")], "depts": [dept("TD1")],
                            "emps": [bad, emp("TE0182"), {"emp_no": "TE0183"}]})
    assert r.status_code == 200
    j = r.json()
    assert j["result"] == "ok" and j["processed"] == 3  # 사업부·부서·TE0182
    # ERP가 읽는 모양: 원소가 딕셔너리이고 `key`가 사번
    assert [e["key"] for e in j["errors"]] == ["TE0181", "TE0183"] and all(set(e) >= {"key", "message"} for e in j["errors"])
    assert user(db, "TE0182").emp_no == "TE0182"
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-01", IfLog.if_key == "biz-units:TB1")).one()
        assert lg.http_status == 200 and code_name(lg.pms_result_cd) == "경고" and "TE0181" in (lg.warn_detail or "")


def test_7_10_if_pms_01_body_is_logged_as_summary_only(client, key, db):
    r = _post(client, key, {"kind": "diff", "biz_units": [bu("TB1")], "depts": [dept("TD1")], "emps": [emp("TE0184", "개인정보")]})
    assert r.status_code == 200
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-01", IfLog.if_key == "biz-units:TB1")).one()
        assert lg.body_is_summary is True and lg.if_key == "biz-units:TB1"
        j = json.loads(lg.body)
        assert set(j) == {"if_no", "if_key", "items", "sha256"} and len(j["sha256"]) == 64
        assert "개인정보" not in lg.body and "te0184@example.invalid" not in lg.body
        assert lg.pms_detail is None or "te0184" not in lg.pms_detail
    # 한 건에 한 행: 사원 행이면 연동 키가 `employees:사번`
    r = _post(client, key, {"kind": "diff", "emps": [emp("TE0185")]})
    assert r.status_code == 200
    with db() as s:
        assert s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-01").order_by(IfLog.log_seq.desc())).first().if_key == "employees:TE0185"


def test_if_pms_01_rejects_bad_signature_and_duplicate_request_id(client, key, db):
    assert _post(client, "wrong-key-0123456789abcdefghij", {"kind": "diff", "emps": []}).status_code == 401
    rid = str(uuid.uuid4())
    assert _post(client, key, {"kind": "diff", "biz_units": [bu("TB1")]}, request_id=rid).status_code == 200
    assert _post(client, key, {"kind": "diff", "biz_units": [bu("TB1")]}, request_id=rid).status_code == 409


# ---------------------------------------------------------------- 일일 규칙의 대상 추출 (4.3절)

def test_extractors_are_registered_under_the_seeded_names(db):
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.extractor.is_not(None), NtRule.owner_doc == "01"))}
    for cd in ("SY-ROLE-REVIEW", "SY-OWNER-GONE"):
        assert cd in EXTRACTORS and EXTRACTORS[cd].__name__ == rules[cd].extractor


def test_4_3_role_review_extractor_lists_flagged_users_for_sysadmins(db, make_user):
    admin_member = make_user("tadm1", ["SYSADMIN"])
    flagged = make_user("TE0190", ["GENERAL"], name="이동한 사람")
    ok = make_user("TE0191", ["GENERAL"])
    gone = make_user("TE0192", ["GENERAL"])
    with db() as s:
        for seq, flag in ((flagged, True), (ok, False), (gone, True)):
            s.get(SyUser, seq).role_review_yn = flag
        s.get(SyUser, gone).acct_status_cd = code("1006", "중지", session=s)  # 중지된 계정은 뺀다
    with db() as s:
        rows = EXTRACTORS["SY-ROLE-REVIEW"](date(2027, 1, 5))
        mine = [r for r in rows if r[1]["ref_seq"] in (flagged, ok, gone)]
        assert [r[1]["ref_seq"] for r in mine] == [flagged]
        recipients, target, params, dedup, imp, merge = mine[0]
        assert admin_member in recipients and params["user_name"] == "이동한 사람" and params["user_seq"] == flagged and dedup == f"user:{flagged}"
        from pms.modules.sy.notify import nt_put

        made = nt_put("SY-ROLE-REVIEW", recipients, target, params, dedup, base_date=date(2027, 1, 5), session=s)
        assert made and all("이동한 사람" in s.get(NtItem, i).message for i in made)


def _task(s, pjt_seq, name, assignee, state=None):
    from pms.modules.pj.models import WbTask, WbTaskAssign

    t = WbTask(task_key=str(uuid.uuid4()), pjt_seq=pjt_seq, sort_no=1, depth=1, task_name=name, task_type_cd=code("2004", "TASK", session=s),
               is_leaf=True)
    s.add(t)
    s.flush()
    s.add(WbTaskAssign(task_seq=t.task_seq, user_seq=assignee, unit_pct=100, is_main=True))
    if state is not None:
        from pms.modules.wk.models import WkTaskState

        s.add(WkTaskState(task_seq=t.task_seq, pjt_seq=pjt_seq, task_key=t.task_key, status_cd=code("3010", state, session=s),
                          work_status_cd=code("3020", {"완료": "완료", "진행중": "정상진행", "시작전": "시작전"}[state], session=s)))
    s.flush()
    return t


def test_4_3_owner_gone_extractor_counts_unfinished_tasks_per_project_for_the_pm(db, make_user):
    base_org(db)
    pm = make_user("TE0200", ["PM"])
    pmo = make_user("tpmo3", ["PMO"])
    leaver = make_user("TE0201", ["GENERAL"], name="떠난 사람")
    stayer = make_user("TE0202", ["GENERAL"])
    sync(db, emps=[emp("TE0201", "떠난 사람", status="퇴직")])
    with db() as s:
        p1 = _project(s, "HRS-T-101", pm_user_seq=pm, pmo_user_seq=pmo)
        p2 = _project(s, "HRS-T-102", pm_user_seq=leaver, pmo_user_seq=pmo)  # PM이 그 사람이면 PMO에게
        p3 = _project(s, "HRS-T-103", pm_user_seq=pm, mgmt_status_cd=code("2002", "종료", session=s))
        _task(s, p1.pjt_seq, "미완료1", leaver, "진행중")
        _task(s, p1.pjt_seq, "미완료2", leaver)  # 판정 전(wk_task_state 없음)도 미완료
        _task(s, p1.pjt_seq, "완료됨", leaver, "완료")
        _task(s, p1.pjt_seq, "남은 사람", stayer, "진행중")
        _task(s, p2.pjt_seq, "PM 자신의 일", leaver, "시작전")
        _task(s, p3.pjt_seq, "끝난 프로젝트", leaver, "진행중")
        seqs = (p1.pjt_seq, p2.pjt_seq, p3.pjt_seq)
    with db() as s:
        rows = {r[1]["pjt_seq"]: r for r in EXTRACTORS["SY-OWNER-GONE"](date(2027, 1, 5)) if r[1]["pjt_seq"] in seqs}
        assert set(rows) == {seqs[0], seqs[1]}  # 종료된 프로젝트는 뺀다
        recipients, target, params, dedup, *_ = rows[seqs[0]]
        assert recipients == [pm] and params["task_count"] == 2 and params["user_name"] == "떠난 사람" and params["pjt_no"] == "HRS-T-101"
        assert dedup == f"{seqs[0]}:{leaver}" and target["ref_seq"] == leaver
        assert rows[seqs[1]][0] == [pmo] and rows[seqs[1]][2]["task_count"] == 1
        # 담당을 바꾸면 다음 날부터 빠진다
        from pms.modules.pj.models import WbTaskAssign

        for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.user_seq == leaver)):
            a.user_seq = stayer
        s.flush()
        assert not [r for r in EXTRACTORS["SY-OWNER-GONE"](date(2027, 1, 6)) if r[1]["pjt_seq"] in seqs]
