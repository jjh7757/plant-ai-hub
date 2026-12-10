"""02-05 부재관리 (02 5.5절, 7.6절, 8.1·8.2·8.3절): 화면 권한(결재관리자 읽고쓰기·보안감사 읽기·시스템관리자 불가), 조회·머리·대결 처리 내역,
저장 규칙 ①~④(남의 부재는 결재관리자, 자기 부재는 본인 규칙, 알림, 지난 날 시작 불가), [취소]·[오늘 끝내기], 대결자 코드도움, 7.13 임수빈의 부재.
시연 인물이 있다는 전제다. 시각은 `clock.freeze`로 2027-01-08(로그인도 그 안에서 한다)."""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.al.models import AlAbsence
from gw.modules.og.models import OgEmp
from gw.modules.og.seed.s310_people import DEMO_PASSWORD
from gw.modules.sy.models import SyFunc, SyGroupFuncAuth, SyUserGroup

from .helpers import BAE, HWANG, JO, JUNG, KIM, LIM, NOH, uid

URL = "/api/v1/gw/al/02-05"
NOW = datetime(2027, 1, 8, 10, 12)
J15, J19 = date(2027, 1, 15), date(2027, 1, 19)
YOON, SEO = "110008", "120015"  # 보안감사, 시스템관리자


@pytest.fixture(autouse=True)
def _now():
    with clock.freeze(NOW):
        yield


@pytest.fixture()
def who(login_as):
    return lambda emp: login_as(emp, DEMO_PASSWORD)


def eseq(db, emp_no):
    with db() as s:
        return s.scalar(select(OgEmp.emp_seq).where(OgEmp.emp_no == emp_no))


def q(c, key=None, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}, "key": key, "from": "absences" if key else None})
    assert r.status_code == 200, r.text
    return r.json()


def rows(c, **cond):
    return q(c, cond=cond)["sheets"]["absences"]["rows"]


def head(db, *, emp=LIM, delegate=JO, f="2027-01-15", t="2027-01-19", reason="휴가", **over):
    h = {"_state": "A", "emp_seq": eseq(db, emp), "from_date": f, "to_date": t, "reason_cd": code("2509", reason), "delegate_seq": eseq(db, delegate)}
    h.update(over)
    return h


def save(c, h):
    return c.post(URL + "/save", json={"head": h, "sheets": {}})


# ---------------------------------------------------------------- 8.1 화면 권한

def test_81_screen_auth(who):  # 8.1: 결재관리자 읽고쓰기, 보안감사 읽기, 시스템관리자·일반 사원은 열 수 없다(화면 예외 `-`)
    a = who(LIM).get(URL + "/def").json()
    assert a["auth"]["can_rw"] and [x["label"] for x in a["def"]["actions"]] == ["취소", "오늘 끝내기"]
    r = who(YOON).get(URL + "/def").json()
    assert r["auth"]["can_read"] and not r["auth"]["can_rw"] and r["def"]["actions"] == [] and "save" not in r["def"]["buttons"]
    assert who(SEO).get(URL + "/def").status_code == 403  # 시스템관리자는 개인 사정이 보이는 화면을 열지 못한다
    assert who(JO).get(URL + "/def").status_code == 403


def test_81_read_only_cannot_write(who, db):
    c = who(YOON)
    assert save(c, head(db)).status_code == 403
    assert c.post(URL + "/actions/cancel", json={"key": {"absence_seq": 1}, "params": {"reason": "x"}}).status_code == 403


def test_55_definition(who):  # 5.5: 버튼·조회조건·시트 열·머리·탭·Jump
    d = who(LIM).get(URL + "/def").json()["def"]
    assert {"new", "query", "save", "excel"} <= set(d["buttons"]) and [t["label"] for t in d["tabs"]] == ["대결 처리 내역"]
    assert [(j["label"], j["target"]) for j in d["jumps"]] == [("결재선점검현황", "02-08")]
    vis = lambda sid: [c["label"] for sh in d["sheets"] if sh["id"] == sid for c in sh["columns"] if not c.get("hidden")]  # noqa: E731
    assert vis("absences") == ["원 결재자", "시작일", "종료일", "사유", "대결자", "상태", "설정자 구분", "설정한 사람", "설정 사유", "대결 대기", "대결 처리",
                               "점검 필요", "최종작업일시"]
    assert vis("acts") == ["처리일시", "결재 문서 ID", "양식", "제목", "처리", "대결자"]
    assert [f["label"] for f in d["cond"]] == ["기간 시작", "기간 끝", "부서", "아래 부서 포함", "사원", "상태", "설정자", "점검 필요만"]
    labels = {f["label"] for f in d["head"]["fields"] if not f.get("hidden")}
    assert {"원 결재자", "시작일", "종료일", "사유", "사유 설명", "대결자", "설정 사유", "대결자 검사 결과"} <= labels
    deleg = next(f for f in d["head"]["fields"] if f["name"] == "delegate_seq")
    assert deleg["help"] == "al_delegate" and deleg["help_ctx"] == ["emp_seq"]  # 7.6절 후보 순서의 코드도움


# ---------------------------------------------------------------- 7.13 임수빈의 부재와 목록

def test_713_lim_sets_own_absence_and_list(who, db, ap, notices):  # 7.13: 임수빈이 1/15~1/19 부재, 대결자 조현우(본인 규칙으로 저장)
    ap.waiting[LIM] = [{"doc_id": "D1"}, {"doc_id": "D2"}]
    c = who(LIM)
    r = save(c, head(db))
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["absence_seq"]
    [x] = rows(c)  # 기본 기간(오늘 − 30일 ~ 오늘 + 60일)에 든다
    assert x["emp_text"] == "임수빈 부장(팀장) / 재무팀"  # 이름 직급(직책) / 부서
    assert (x["from_date"], x["to_date"], x["reason_nm"], x["status_nm"], x["set_kind_nm"]) == ("2027-01-15", "2027-01-19", "휴가", "예정", "본인")
    assert x["delegate_text"].startswith("조현우 과장(파트장)") and x["waiting"] == 2 and x["delegated"] == 0 and x["check_yn"] is False
    assert x["set_by_nm"].startswith("임수빈")
    d = q(c, {"absence_seq": seq})
    assert d["head"]["emp_no"] == LIM and d["head"]["delegate_no"] == JO and d["head"]["delegate_nm"] == "조현우"
    assert d["head"]["check_text"] == "문제 없음" and d["head"]["status_nm"] == "예정"
    n = [m for m in notices if m["rule_cd"] == "AL-DELEGATE-SET"]
    assert len(n) == 1 and n[0]["recipients"][0][1] == "대결자"  # 본인 설정은 대결자에게만


def test_55_default_period_and_filters(who, db):  # 조회조건: 기간(겹치는 것, 기본 −30 ~ +60), 사원, 상태, 설정자, 점검 필요만
    c = who(LIM)
    save(c, head(db))
    save(c, head(db, emp=JUNG, delegate=BAE, f="2027-02-01", t="2027-02-03", set_reason="출장"))
    save(c, head(db, emp=KIM, delegate=NOH, f="2027-06-01", t="2027-06-03", set_reason="교육"))  # 기본 기간(~3/9) 밖
    assert len(rows(c)) == 2
    assert len(rows(c, period_from="2027-06-01", period_to="2027-06-30")) == 1
    assert [x["emp_text"][:3] for x in rows(c, emp_seq=eseq(db, JUNG))] == ["정민아"]
    assert len(rows(c, set_kind=code("2511", "결재관리자"))) == 1 and len(rows(c, set_kind=code("2511", "본인"))) == 1
    assert len(rows(c, status=code("2510", "예정"))) == 2 and rows(c, status=code("2510", "진행")) == []
    assert rows(c, check_only=True) == []
    with db() as s:
        s.scalars(select(AlAbsence).where(AlAbsence.emp_no == JUNG)).one().check_yn = True
        s.commit()
    assert [x["emp_text"][:3] for x in rows(c, check_only=True)] == ["정민아"]
    # 부서 조건: 재무팀(D120) 사람만, 정민아(D310)는 빠진다
    from gw.modules.og.models import OgDept
    with db() as s:
        d120 = s.scalar(select(OgDept.dept_seq).where(OgDept.dept_cd == "D120"))
    assert [x["emp_text"][:3] for x in rows(c, dept_seq=d120)] == ["임수빈"]


# ---------------------------------------------------------------- 5.5 규칙 ①~④

def test_55_rule1_others_need_admin_and_function(who, db, ap):  # ①: 다른 사람의 부재는 결재관리자(AL.ABSENCE.OTHERS)만
    c = who(LIM)
    r = save(c, head(db, emp=JUNG, delegate=BAE, set_reason="장기 출장"))
    assert r.status_code == 200, r.text
    h = q(c, r.json()["key"])["head"]
    assert (h["emp_no"], h["set_reason"]) == (JUNG, "장기 출장") and rows(c)[0]["set_kind_nm"] == "결재관리자"
    # 기능 권한을 거두면 같은 결재관리자도 남의 부재를 못 만든다(처리 안에서 다시 본다)
    with db() as s:
        func = s.scalars(select(SyFunc).where(SyFunc.func_cd == "AL.ABSENCE.OTHERS")).one()
        grp = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "APPRADMIN")).one()
        s.query(SyGroupFuncAuth).filter(SyGroupFuncAuth.func_seq == func.func_seq, SyGroupFuncAuth.group_seq == grp.group_seq).delete()
        s.commit()
    assert save(who(LIM), head(db, emp=KIM, delegate=NOH, set_reason="교육", f="2027-03-01", t="2027-03-02")).status_code == 403
    assert save(who(LIM), head(db, emp=LIM, f="2027-03-01", t="2027-03-02")).status_code == 200  # 자기 부재는 된다


def test_55_rule1_set_reason_required_for_others(who, db):  # 7.6 표: 결재관리자가 남의 부재를 설정할 때 설정 사유 필수
    r = save(who(LIM), head(db, emp=JUNG, delegate=BAE))
    assert r.status_code == 422 and any(e["field"] == "set_reason" for e in r.json()["errors"])


def test_55_rule2_admin_own_absence_uses_self_rules(who, db):  # ②: 결재관리자도 자기 부재는 본인 규칙(30일 한도, 대결자 조건)
    c = who(LIM)
    r = save(c, head(db, f="2027-01-15", t="2027-03-15"))
    assert r.status_code == 422 and "30일" in r.json()["message"]
    r = save(c, head(db, delegate=NOH, set_reason="예외 시도"))  # 다른 부서 대결자: 본인 규칙이라 막음(남의 것이면 경고)
    assert r.status_code == 422 and any(e["field"] == "delegate_seq" for e in r.json()["errors"])
    # 남의 부재에는 같은 조건이 경고로만 보인다: 한도 없음·부서 경고(저장 메시지에 실림)
    ok = save(c, head(db, emp=KIM, delegate=NOH, f="2027-04-01", t="2027-05-01", set_reason="출장"))
    assert ok.status_code == 200 and "경고" in ok.json()["message"]


def test_55_rule3_notifies_original_and_delegate(who, db, notices):  # ③: 저장하면 원 결재자(본인이 아니면)와 대결자에게 AL-DELEGATE-SET
    save(who(LIM), head(db, emp=JUNG, delegate=BAE, set_reason="출장", f="2027-02-01", t="2027-02-05"))
    n = [m for m in notices if m["rule_cd"] == "AL-DELEGATE-SET"][-1]
    assert len(n["recipients"]) == 2 and {r for _, r in n["recipients"]} == {"원결재자", "대결자"}


def test_55_rule4_no_start_in_the_past(who, db):  # ④: 시작일을 지난 날로 둘 수 없다(누구도)
    c = who(LIM)
    r = save(c, head(db, f="2027-01-07", t="2027-01-19"))
    assert r.status_code == 422 and any(e["field"] == "from_date" and "지난 날" in e["message"] for e in r.json()["errors"])
    r = save(c, head(db, emp=JUNG, delegate=BAE, f="2027-01-07", t="2027-01-09", set_reason="소급 시도"))
    assert r.status_code == 422
    assert save(c, head(db, f="2027-01-08", t="2027-01-09")).status_code == 200  # 오늘부터는 된다(진행)
    assert rows(c)[0]["status_nm"] == "진행"


def test_55_overlap_rejected_with_field(who, db):  # 7.6 표 겹침: 같은 사람의 예정·진행 부재와 겹칠 수 없다
    c = who(LIM)
    assert save(c, head(db)).status_code == 200
    r = save(c, head(db, f="2027-01-19", t="2027-01-20"))
    assert r.status_code == 422 and "겹칩니다" in r.json()["message"]


def test_55_update_existing_absence(who, db):  # 고르면 머리에 채워지고 U로 저장된다(대결자·기간 바꿈)
    c = who(LIM)
    key = save(c, head(db)).json()["key"]
    h = dict(q(c, key)["head"], to_date="2027-01-21", reason_text="가족 행사")
    r = c.post(URL + "/save", json={"head": h, "sheets": {}})
    assert r.status_code == 200, r.text
    h2 = q(c, key)["head"]
    assert h2["to_date"] == "2027-01-21" and h2["reason_text"] == "가족 행사"
    # 원 결재자는 바꿀 수 없다
    bad = c.post(URL + "/save", json={"head": dict(h2, emp_seq=eseq(db, JUNG)), "sheets": {}})
    assert bad.status_code == 200  # 원 결재자 칸은 서버가 부재의 원 결재자를 따른다(요청 값을 믿지 않는다)
    assert q(c, key)["head"]["emp_no"] == LIM


def test_55_optimistic_lock(who, db):
    c = who(LIM)
    key = save(c, head(db)).json()["key"]
    h = q(c, key)["head"]
    with clock.freeze(datetime(2027, 1, 9, 9, 0)), db() as s:
        s.get(AlAbsence, key["absence_seq"]).set_reason = "다른 사람이 고침"
        s.commit()
    assert c.post(URL + "/save", json={"head": dict(h, reason_text="늦은 저장"), "sheets": {}}).status_code == 409


# ---------------------------------------------------------------- 8.3 사유 설명은 본인·결재관리자만

def test_83_reason_text_masked_for_auditor(who, db):  # 8.1·8.3: 보안감사는 사유 설명 칸이 가려진 채 본다
    key = save(who(LIM), head(db, reason_text="병원 진료")).json()["key"]
    assert q(who(LIM), key)["head"]["reason_text"] == "병원 진료"
    assert q(who(YOON), key)["head"]["reason_text"] is None
    assert [x["absence_seq"] for x in rows(who(YOON))] == [key["absence_seq"]]  # 목록은 본다


# ---------------------------------------------------------------- [취소]·[오늘 끝내기]

def test_43_cancel_needs_reason(who, db, notices):  # [취소]: 사유 필수, 예정·진행만, 대결자에게 AL-DELEGATE-SET
    c = who(LIM)
    key = save(c, head(db)).json()["key"]
    assert c.post(URL + "/actions/cancel", json={"key": key, "params": {}}).status_code == 422
    notices.clear()
    r = c.post(URL + "/actions/cancel", json={"key": key, "params": {"reason": "일정 변경"}})
    assert r.status_code == 200, r.text
    assert rows(c)[0]["status_nm"] == "취소" and [m for m in notices if m["rule_cd"] == "AL-DELEGATE-SET"]
    assert c.post(URL + "/actions/cancel", json={"key": key, "params": {"reason": "또"}}).status_code == 409  # 이미 취소


def test_43_end_today_only_when_in_progress(who, db, ap):  # [오늘 끝내기]: 진행 중인 부재의 종료일을 오늘로. 예정은 409
    c = who(LIM)
    sched = save(c, head(db)).json()["key"]
    assert c.post(URL + "/actions/end_today", json={"key": sched}).status_code == 409
    prog = save(c, head(db, f="2027-01-08", t="2027-01-10", delegate=JO, reason="출장")).json()["key"]
    r = c.post(URL + "/actions/end_today", json={"key": prog})
    assert r.status_code == 200, r.text
    assert q(c, prog)["head"]["to_date"] == "2027-01-08"


# ---------------------------------------------------------------- 대결 처리 내역·대기 건수

def test_55_acts_tab_and_counts(who, db, ap):  # 탭 [대결 처리 내역]: 03 ap_delegated_actions, 시트의 대결 처리 건수
    c = who(LIM)
    key = save(c, head(db)).json()["key"]
    ap.actions[key["absence_seq"]] = [{"acted_at": datetime(2027, 1, 16, 9, 30), "doc_id": "GW20270116-000001", "form_name": "기안서",
                                       "title": "장비 구매 기안", "action": "승인", "actor_emp_no": JO}]
    d = q(c, key)
    [a] = d["sheets"]["acts"]["rows"]
    assert (a["doc_id"], a["form_name"], a["title"], a["action"]) == ("GW20270116-000001", "기안서", "장비 구매 기안", "승인")
    assert a["actor_nm"].startswith("조현우") and rows(c)[0]["delegated"] == 1


def test_55_check_text_shows_blocks_and_warnings(who, db):  # 머리의 대결자 검사 결과(회색): 막음·경고를 지금 값으로 다시 본다
    c = who(LIM)
    key = save(c, head(db, emp=KIM, delegate=NOH, set_reason="출장", f="2027-02-01", t="2027-02-03")).json()["key"]
    t = q(c, key)["head"]["check_text"]
    assert t.startswith("경고:") and "부서" in t


# ---------------------------------------------------------------- 대결자 코드도움(7.6절 후보 순서)

def helps(c, emp, q_="", **extra):
    r = c.get("/api/v1/gw/sy/codehelp/al_delegate", params={"q": q_, "ctx": json.dumps({"emp_seq": eseq(emp[0], emp[1]), **extra})})
    assert r.status_code == 200, r.text
    return r.json()


def test_76_codehelp_candidates_order(who, db):  # 같은 부서의 서열 높은 순 → 위 부서 사슬의 부서장. 본인 설정은 최소 직책 이상만
    c = who(LIM)
    out = helps(c, (db, LIM))
    assert [r["al_delegate_no"] for r in out["rows"]][0] == JO and out["value"] == "al_delegate_seq"
    assert all(r["al_delegate_no"] != HWANG for r in out["rows"])  # 황지민(팀원)은 본인 설정에서 빠진다(최소 직책 미달)
    adm_other = helps(c, (db, JUNG))  # 남의 부재: 결재관리자는 더 넓게(같은 부서 전원과 위 부서)
    assert adm_other["rows"] and adm_other["rows"][0]["al_delegate_group"] == "같은 부서"
    none = helps(c, (db, LIM), emp_seq=None)
    assert none["rows"] == []  # 원 결재자를 고르지 않으면 빈 목록


def test_76_codehelp_admin_search_outside(who, db):  # 결재관리자가 남의 부재를 다룰 때만 검색어로 그 밖의 사람을 찾는다
    c = who(LIM)
    out = helps(c, (db, KIM), "노은정")
    assert any(r["al_delegate_no"] == NOH and r["al_delegate_group"] == "그 밖" for r in out["rows"])
    own = helps(c, (db, LIM), "노은정")
    assert all(r["al_delegate_no"] != NOH for r in own["rows"])  # 자기 부재에는 본인 규칙


# ---------------------------------------------------------------- Jump·엑셀

def test_55_jump_and_excel(who, db):
    c = who(LIM)
    save(c, head(db))
    assert c.post(URL + "/jump/to_checks", json={"rows": [{}]}).json() == {"program_id": "02-08", "cond": {}}
    r = c.get(URL + "/excel")
    assert r.status_code == 200 and len(r.content) > 1000
    assert who(YOON).get(URL + "/excel").status_code == 200  # 보안감사는 읽기라 엑셀을 받을 수 있다(권한 값은 묶음 값)
