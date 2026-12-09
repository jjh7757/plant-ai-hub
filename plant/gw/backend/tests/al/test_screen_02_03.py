"""02-03 결재선규칙 (02 5.3절, 7.4절, 8.1절): 화면 권한, 조회·왼쪽 목록·단계, 저장 검사 ①~⑤, 삭제·복사, [추천 시험], Jump.
시연 seed(양식 일곱, 규칙 R1~R7)가 있다는 전제다."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from plant_common.codes import code

from gw.modules.al.models import AlLineRule, AlLineRuleStep
from gw.modules.fm.models import FmForm
from gw.modules.nt.models import NtItem
from gw.modules.sy.models import SyProgUseLog, SyProgram

from .helpers import mk_form

URL = "/api/v1/gw/al/02-03"


@pytest.fixture()
def adm(make_user, login_as):
    make_user("t023adm", ["APPRADMIN"], emp_no="T023ADM")
    return login_as("t023adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t023aud", ["AUDIT"])
    return login_as("t023aud")


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t023sys", ["SYSADMIN"])
    return login_as("t023sys")


def q(c, key=None, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}, "key": key, "from": "rules" if key else None})
    assert r.status_code == 200, r.text
    return r.json()


def rules(c, **cond):
    return {r["rule_cd"] + ":" + r["form_name"]: r for r in q(c, cond=cond)["sheets"]["rules"]["rows"]}


def form_seq(db, cd):
    with db() as s:
        return s.scalar(select(FmForm.form_seq).where(FmForm.form_cd == cd))


def rule_seq(db, form_cd, rule_cd):
    with db() as s:
        return s.scalar(select(AlLineRule.rule_seq).join(FmForm, FmForm.form_seq == AlLineRule.form_seq)
                        .where(FmForm.form_cd == form_cd, AlLineRule.rule_cd == rule_cd))


def step_row(kind="결재", who="직책", label="대표", missing="막기", state="A", **kw):
    r = {"_state": state, "line_kind": code("2506", kind), "who_kind": code("2507", who), "label": label, "if_missing": code("2508", missing)}
    if who == "직책":
        r["who_duty_cd"] = code("2005", kw.pop("duty", "대표"))
    r.update(kw)
    return r


def head(form, **over):
    h = {"_state": "A", "form_seq": form, "rule_name": "시험 규칙", "priority": 80, "use_yn": True, "cond_pjt_kind": "무관"}
    h.update(over)
    return h


def save(c, h, steps):
    return c.post(URL + "/save", json={"head": h, "sheets": {"steps": steps}})


# ---------------------------------------------------------------- 8.1 화면 권한

def test_81_screen_auth(adm, auditor, sysadm, make_user, login_as):  # 8.1: 결재관리자 읽고쓰기, 시스템관리자·보안감사 읽기, 일반 사원 불가
    assert adm.get(URL + "/def").json()["auth"]["can_rw"]
    for c in (auditor, sysadm):
        d = c.get(URL + "/def").json()
        assert d["auth"]["can_read"] and not d["auth"]["can_rw"]
        assert not ({"new", "save", "delete", "delete_row"} & set(d["def"]["buttons"]))
        assert [a["label"] for a in d["def"]["actions"]] == ["추천 시험"]  # 복사는 쓰기 버튼이라 숨는다
    make_user("t023gen", [])
    g = login_as("t023gen")
    assert g.get(URL + "/def").status_code == 403 and g.post(URL + "/query", json={"cond": {}}).status_code == 403


def test_81_read_only_cannot_write(auditor, sysadm, db):
    fs = form_seq(db, "GEN_DRAFT")
    for c in (auditor, sysadm):
        assert save(c, head(fs), [step_row()]).status_code == 403
        assert c.post(URL + "/delete", json={"key": {"rule_seq": 1}}).status_code == 403
        assert c.post(URL + "/actions/copy_rule", json={"key": {"rule_seq": 1}}).status_code == 403


def test_81_csrf(adm, app):  # 7.3: 상태를 바꾸는 요청은 CSRF 토큰이 있어야 한다
    from fastapi.testclient import TestClient
    c = TestClient(app)
    c.cookies.update(adm.cookies)
    assert c.post(URL + "/save", json={"head": None, "sheets": {}}).status_code == 403


# ---------------------------------------------------------------- 5.3 정의

def test_53_definition(adm):  # 5.3: 버튼·조회조건·왼쪽 시트·머리·단계 열·탭·Jump
    d = adm.get(URL + "/def").json()["def"]
    assert {"new", "query", "save", "delete_row", "delete"} <= set(d["buttons"])
    assert [a["label"] for a in d["actions"]] == ["규칙 복사", "추천 시험"]
    assert [(j["label"], j["target"]) for j in d["jumps"]] == [("양식관리", "02-01"), ("전결규정", "02-04"), ("결재선점검현황", "02-08")]
    assert [f["name"] for f in d["cond"]] == ["form_seq", "use_filter", "check_only"]  # 02-01 Jump가 form_seq로 온다
    assert [t["label"] for t in d["tabs"]] == ["단계", "추천 시험"]
    vis = lambda sid: [c["label"] for sh in d["sheets"] if sh["id"] == sid for c in sh["columns"] if not c.get("hidden")]  # noqa: E731
    assert vis("rules") == ["양식", "규칙", "순위", "규칙 이름", "조건 요약", "단계 수", "사용", "점검 필요"]
    assert vis("steps") == ["순번", "구분", "지정방식", "부서", "직책", "사원", "상위 단계 수", "표시 이름", "찾지 못하면", "고정", "오늘 풀리는 사람"]
    hl = {f["label"] for f in d["head"]["fields"] if not f.get("hidden")}
    assert {"규칙 번호", "양식", "규칙 이름", "순위", "금액 이상(원)", "금액 미만(원)", "기안 부서", "아래 부서 포함", "프로젝트 문서", "사용",
            "점검 필요", "점검 사유", "비고"} <= hl


# ---------------------------------------------------------------- 조회

def test_53_list_and_filters(adm, db):  # 왼쪽 목록과 조회조건(양식·사용 여부·점검 필요만)
    allr = q(adm)["sheets"]["rules"]["rows"]
    assert len(allr) == 8 and q(adm)["head"] is None
    fs = form_seq(db, "ERP_SLIP")
    only = q(adm, cond={"form_seq": fs})["sheets"]["rules"]["rows"]
    assert {x["rule_cd"] for x in only} == {"R3P", "R3"} and only[0]["step_count"] >= 1 and only[0]["cond_summary"]
    assert q(adm, cond={"use_filter": "사용 안 함"})["sheets"]["rules"]["rows"] == []
    assert q(adm, cond={"check_only": True})["sheets"]["rules"]["rows"] == []
    with db() as s:
        s.get(AlLineRule, rule_seq(db, "ERP_SLIP", "R3")).check_yn = True
        s.commit()
    assert [x["rule_cd"] for x in q(adm, cond={"check_only": True})["sheets"]["rules"]["rows"]] == ["R3"]


def test_53_detail_head_and_steps(adm, db):  # 머리와 단계: 오늘 풀리는 사람(기안자와 상관없는 방식만)
    r = q(adm, {"rule_seq": rule_seq(db, "ERP_PJT_PUR", "R1")})
    h = r["head"]
    assert (h["rule_cd"], h["rule_name"], h["priority"], h["use_yn"], h["cond_pjt_kind"], h["form_cd"]) == (
        "R1", "프로젝트 구매 결재선", 90, True, "무관", "ERP_PJT_PUR")
    steps = r["sheets"]["steps"]["rows"]
    assert [x["step_no"] for x in steps] == [1, 2, 3, 4]
    assert [(x["line_kind_nm"], x["who_kind_nm"], x["label"]) for x in steps][:3] == [
        ("협조", "프로젝트PM", "프로젝트 PM"), ("결재", "지정부서장", "구매팀장"), ("결재", "지정부서장", "사업관리본부장")]
    assert steps[0]["today_who"] == "프로젝트마다 다름" and steps[1]["today_who"] and steps[1]["who_dept_cd"] == "D500"
    assert steps[3]["who_duty_cd_nm"] == "대표" and steps[3]["fixed_yn"] is True
    r4 = q(adm, {"rule_seq": rule_seq(db, "GEN_DRAFT", "R4")})["sheets"]["steps"]["rows"]
    assert r4[0]["today_who"] == "기안자마다 다름" and r4[2]["today_who"] and r4[2]["if_missing_nm"] == "막기"


# ---------------------------------------------------------------- 5.3 저장 규칙

def test_53_save_new_rule_with_steps(adm, db):  # 신규 규칙 + 단계 저장, 규칙 번호 자동, 저장 뒤 다시 조회
    fs = form_seq(db, "GEN_DRAFT")
    r = save(adm, head(fs, rule_name="1억 이상 기안", priority=50, cond_amount_from=100000000),
             [step_row("결재", "기안자부서장", "팀장", "위로 올리기"), step_row("결재", "직책", "대표", "막기")])
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    d = q(adm, key)
    assert d["head"]["rule_cd"] == "R5" and d["head"]["cond_amount_from"] == "100000000" and len(d["sheets"]["steps"]["rows"]) == 2


def test_53_rule1_each_used_form_needs_unconditional_rule(adm, db):  # 5.3 ①: 사용 중인 양식마다 조건 없는 사용 중 규칙 하나
    with db() as s:
        fs = mk_form(s, "T023F1")
        s.commit()
    r = save(adm, head(fs, cond_amount_from=1000), [step_row()])
    assert r.status_code == 422 and "조건 없는" in r.json()["message"]
    assert save(adm, head(fs), [step_row()]).status_code == 200  # 조건 없는 규칙이면 된다
    r = save(adm, head(fs, rule_name="큰 금액", priority=40, cond_amount_from=1000), [step_row()])
    assert r.status_code == 200


def test_53_rule2_same_priority_and_cond(adm, db):  # ②: 같은 양식에 순위와 조건이 같은 사용 중 규칙 둘은 안 된다
    fs = form_seq(db, "GEN_DRAFT")
    r = save(adm, head(fs, priority=90), [step_row()])  # R4가 순위 90·조건 없음
    assert r.status_code == 422 and "순위와 조건이 같은" in r.json()["message"]
    err = r.json()["errors"][0]
    assert (err["block"], err["field"]) == ("head", "priority")
    assert save(adm, head(fs, priority=91), [step_row()]).status_code == 200  # 순위가 다르면 된다


def test_53_rule3_steps_required_and_last_is_approval(adm, db):  # ③: 결재 단계 없는 규칙 불가, 마지막 결재·협조 칸은 결재
    fs = form_seq(db, "GEN_DRAFT")
    r = save(adm, head(fs, priority=70), [])
    assert r.status_code == 422 and "결재 단계가 하나도 없는" in r.json()["message"]
    r = save(adm, head(fs, priority=70), [step_row("결재", "직책", "대표"), step_row("협조", "기안자부서장", "팀장")])
    assert r.status_code == 422 and "마지막 결재·협조 칸은 결재" in r.json()["message"]
    r = save(adm, head(fs, priority=70), [step_row("결재", "직책", "대표"), step_row("수신", "기안자부서장", "받는 팀")])
    assert r.status_code == 200  # 수신·열람이 뒤에 와도 마지막 결재·협조가 결재면 된다


def test_53_rule3_step_errors_point_to_request_row(adm, db):  # 422의 행 번호는 요청의 행 순서
    fs = form_seq(db, "GEN_DRAFT")
    bad = step_row("결재", "지정부서장", "없는 부서장", who_dept_seq=999999)
    r = save(adm, head(fs, priority=71), [step_row("결재", "직책", "대표"), bad])
    assert r.status_code == 422
    e = [x for x in r.json()["errors"] if x["block"] == "steps"]
    assert e and e[0]["row"] == 1 and e[0]["field"] == "who_dept_seq"


def test_53_rule4_designated_employee_warning(adm, db):  # ④: 지정사원이면 경고(저장은 된다)
    fs = form_seq(db, "GEN_DRAFT")
    with db() as s:
        from gw.modules.og.models import OgEmp
        seq = s.scalar(select(OgEmp.emp_seq).where(OgEmp.emp_no == "050001"))
    r = save(adm, head(fs, priority=72), [step_row("결재", "지정사원", "대표 지정", who_emp_seq=seq)])
    assert r.status_code == 200, r.text
    assert "사람이 바뀌면 규칙을 고쳐야 합니다" in r.json()["message"]
    d = q(adm, r.json()["key"])["sheets"]["steps"]["rows"][0]
    assert d["who_emp_no"] == "050001" and d["today_who"]


def test_53_rule5_changes_are_audited(adm, db):  # ⑤: 저장은 변경 기록으로 남는다(`__change_log__`)
    from gw.modules.sy.models import SyDataChangeLog
    fs = form_seq(db, "GEN_DRAFT")
    r = save(adm, head(fs, priority=73), [step_row()])
    key = r.json()["key"]
    with db() as s:
        n = s.scalar(select(func.count()).select_from(SyDataChangeLog).where(SyDataChangeLog.table_name == "al_line_rule",
                                                                           SyDataChangeLog.row_key == str(key["rule_seq"])))
        assert n >= 1


def test_53_update_steps_insert_delete_edit(adm, db):  # 단계 행 고치기: U(표시 이름), D(삭제), A(순번으로 자리 끼우기)
    fs = form_seq(db, "GEN_DRAFT")
    key = save(adm, head(fs, priority=74), [step_row("결재", "기안자부서장", "팀장", "위로 올리기"), step_row("결재", "직책", "대표")]).json()["key"]
    d = q(adm, key)
    h, steps = d["head"], d["sheets"]["steps"]["rows"]
    upd = dict(steps[0], _state="U", label="팀장님")
    ins = step_row("협조", "기안자부서장", "중간 협조", step_no=2)  # 2번 자리에 끼운다
    r = adm.post(URL + "/save", json={"head": h, "sheets": {"steps": [upd, ins]}})
    assert r.status_code == 200, r.text
    labels = [x["label"] for x in q(adm, key)["sheets"]["steps"]["rows"]]
    assert labels == ["팀장님", "중간 협조", "대표"]
    h2 = q(adm, key)["head"]
    s2 = q(adm, key)["sheets"]["steps"]["rows"]
    r = adm.post(URL + "/save", json={"head": h2, "sheets": {"steps": [dict(s2[1], _state="D")]}})
    assert r.status_code == 200, r.text
    assert [x["label"] for x in q(adm, key)["sheets"]["steps"]["rows"]] == ["팀장님", "대표"]
    # 모든 단계를 지우면 ③이 막는다
    h3, s3 = q(adm, key)["head"], q(adm, key)["sheets"]["steps"]["rows"]
    r = adm.post(URL + "/save", json={"head": h3, "sheets": {"steps": [dict(x, _state="D") for x in s3]}})
    assert r.status_code == 422


def test_53_update_head_only_keeps_steps(adm, db):  # 머리만 고치면 단계는 그대로(행이 오지 않았다)
    key = {"rule_seq": rule_seq(db, "GEN_APPR", "R5")}
    d = q(adm, key)
    n = len(d["sheets"]["steps"]["rows"])
    h = dict(d["head"], rule_name="품의서 결재선(고침)", remark="비고")
    assert adm.post(URL + "/save", json={"head": h, "sheets": {}}).status_code == 200
    d2 = q(adm, key)
    assert d2["head"]["rule_name"] == "품의서 결재선(고침)" and len(d2["sheets"]["steps"]["rows"]) == n


def test_53_optimistic_lock(adm, db):  # 다른 사람이 먼저 고쳤으면 409
    key = {"rule_seq": rule_seq(db, "GEN_APPR", "R5")}
    h = q(adm, key)["head"]
    with db() as s:
        from datetime import datetime
        s.get(AlLineRule, key["rule_seq"]).updated_at = datetime(2030, 1, 1)
        s.commit()
    r = adm.post(URL + "/save", json={"head": dict(h, rule_name="늦은 저장"), "sheets": {}})
    assert r.status_code == 409


def test_53_delete_rule(adm, db):  # 삭제(규칙): 조건 없는 마지막 규칙은 지울 수 없고(409), 다른 규칙은 지워진다
    fs = form_seq(db, "GEN_DRAFT")
    key = save(adm, head(fs, priority=75), [step_row()]).json()["key"]
    assert adm.post(URL + "/delete", json={"key": key}).status_code == 200
    with db() as s:
        assert s.get(AlLineRule, key["rule_seq"]) is None
        assert s.scalar(select(func.count()).select_from(AlLineRuleStep).where(AlLineRuleStep.rule_seq == key["rule_seq"])) == 0
    last = {"rule_seq": rule_seq(db, "ERP_SLIP", "R3")}
    only = adm.post(URL + "/delete", json={"key": {"rule_seq": rule_seq(db, "ERP_PJT_PUR", "R1")}})
    assert only.status_code == 409 and "조건 없는" in only.json()["message"]
    assert last["rule_seq"]


def test_53_copy_rule(adm, db):  # [규칙 복사]: 사용 안 함으로 복사한다(②와 겹치지 않게)
    src = rule_seq(db, "GEN_DRAFT", "R4")
    r = adm.post(URL + "/actions/copy_rule", json={"key": {"rule_seq": src}})
    assert r.status_code == 200, r.text
    new = r.json()["result"]
    d = q(adm, {"rule_seq": new["rule_seq"]})
    assert d["head"]["use_yn"] is False and d["head"]["rule_name"].endswith("(복사)") and len(d["sheets"]["steps"]["rows"]) == 3
    assert adm.post(URL + "/actions/copy_rule", json={}).status_code == 422


# ---------------------------------------------------------------- [추천 시험]

def seq_of(db, emp_no):
    from gw.modules.og.models import OgEmp
    with db() as s:
        return s.scalar(select(OgEmp.emp_seq).where(OgEmp.emp_no == emp_no))


def test_53_try_suggest(adm, db):  # [추천 시험]: 쓰인 규칙·판·표(근거)·막음·경고, 저장도 알림도 하지 않는다
    with db() as s:
        n_rules, n_items = s.scalar(select(func.count()).select_from(AlLineRule)), s.scalar(select(func.count()).select_from(NtItem))
    r = adm.post(URL + "/actions/try", json={"key": None, "params": {
        "form_seq": form_seq(db, "GEN_DRAFT"), "drafter_seq": seq_of(db, "150012")}})
    assert r.status_code == 200, r.text
    b = r.json()
    assert "쓰인 규칙 R4" in b["message"] and "전결 규정 1판" in b["message"]
    rows = b["rows"]["try_steps"]
    assert rows and rows[0]["line_kind"] == "결재" and rows[0]["person"] and "규칙 R4 1단계" in rows[0]["basis"]
    assert b["result"]["rule_cd"] == "R4" and isinstance(b["rows"]["try_msgs"], list)
    with db() as s:
        assert s.scalar(select(func.count()).select_from(AlLineRule)) == n_rules and s.scalar(select(func.count()).select_from(NtItem)) == n_items


def test_53_try_uses_selected_rule_form_and_amount(adm, db):  # 양식을 비우면 고른 규칙의 양식, 금액에 따라 전결 구간이 달라진다
    key = {"rule_seq": rule_seq(db, "GEN_APPR", "R5")}
    lo = adm.post(URL + "/actions/try", json={"key": key, "params": {"drafter_seq": seq_of(db, "150012"), "amount": 1000000}}).json()
    hi = adm.post(URL + "/actions/try", json={"key": key, "params": {"drafter_seq": seq_of(db, "150012"), "amount": 900000000}}).json()
    assert lo["result"]["reg_row_no"] != hi["result"]["reg_row_no"] and len(hi["rows"]["try_steps"]) >= len(lo["rows"]["try_steps"])
    assert adm.post(URL + "/actions/try", json={"params": {"drafter_seq": seq_of(db, "150012")}}).status_code == 422  # 양식이 없다
    assert adm.post(URL + "/actions/try", json={"key": key, "params": {}}).status_code == 422  # 기안자는 필수


def test_53_try_other_drafter_only_for_admin(adm, auditor, sysadm, db):  # 9.3: 결재관리자만 다른 기안자를 넣을 수 있다
    p = {"form_seq": form_seq(db, "GEN_DRAFT"), "drafter_seq": seq_of(db, "150012")}
    assert auditor.post(URL + "/actions/try", json={"params": p}).status_code == 403
    assert sysadm.post(URL + "/actions/try", json={"params": p}).status_code == 403
    assert adm.post(URL + "/actions/try", json={"params": p}).status_code == 200


def test_53_try_own_drafter_for_reader(make_user, login_as, db):  # 열람자도 기안자로 본인은 넣을 수 있다
    make_user("t023r", ["SYSADMIN"], emp_no="T023R", dept="TD1")
    c = login_as("t023r")
    r = c.post(URL + "/actions/try", json={"params": {"form_seq": form_seq(db, "GEN_DRAFT"), "drafter_seq": seq_of(db, "T023R")}})
    assert r.status_code == 200, r.text


def test_53_try_leaves_use_log(adm, db):  # [추천 시험]은 프로그램 사용 기록(처리)에만 남는다
    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == "02-03")).one()
        n0 = s.scalar(select(func.count()).select_from(SyProgUseLog).where(SyProgUseLog.program_seq == p.program_seq))
    adm.post(URL + "/actions/try", json={"params": {"form_seq": form_seq(db, "GEN_DRAFT"), "drafter_seq": seq_of(db, "150012")}})
    with db() as s:
        n1 = s.scalar(select(func.count()).select_from(SyProgUseLog).where(SyProgUseLog.program_seq == p.program_seq))
    assert n1 == n0 + 1


# ---------------------------------------------------------------- Jump

def test_53_jumps(adm, db):  # Jump [양식관리]·[전결규정]·[결재선점검현황]은 조회 화면으로 가므로 cond를 돌려준다
    h = q(adm, {"rule_seq": rule_seq(db, "GEN_APPR", "R5")})["head"]
    j = adm.post(URL + "/jump/to_forms", json={"rows": [h]}).json()
    assert j["program_id"] == "02-01" and j["cond"]["form_name"]
    assert adm.post(URL + "/jump/to_regs", json={"rows": [h]}).json() == {"program_id": "02-04", "cond": {}}
    assert adm.post(URL + "/jump/to_checks", json={"rows": [h]}).json() == {"program_id": "02-08", "cond": {}}


def test_53_incoming_jump_from_02_01(adm, db):  # 02-01의 Jump가 보내는 cond `{form_seq}`로 조회된다(01은 cond 이름을 `form_seq`로 보낸다)
    fs = form_seq(db, "ERP_SLIP")
    rows = q(adm, cond={"form_seq": fs})["sheets"]["rules"]["rows"]
    assert rows and all(x["form_name"] == rows[0]["form_name"] for x in rows)
