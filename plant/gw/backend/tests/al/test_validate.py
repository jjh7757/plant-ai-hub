"""02 7.8 `line_validate` 검사 1~16번과 7.3 결재선의 구성 규칙(표 열두 줄), diff·normalized, `mode='관리자변경'`."""

from __future__ import annotations

from datetime import date

import pytest

from plant_common.codes import code
from plant_common.errors import Invalid

from gw.modules.al.models import AlAbsence
from gw.modules.al.services import line_suggest, line_validate
from gw.modules.og.models import OgEmp
from gw.modules.sy.services import env_set

from tests.al.helpers import BAE, HWANG, JO, JUNG, KANG, KIM, LEE, LIM, NOH, absence, set_dept

D = date
ON = D(2027, 1, 14)
PJT = "HRS-260302-001"
EXT = "X250031"  # 송지호: 외부직원


def lv(s, form, drafter, approvals, *, receivers=(), viewers=(), amount=None, grade="사내", pjt=None, pm=None, suggested=None,
       mode="작성", dept=None, on=ON):
    lines = {"approvals": [{"order": i + 1, "line_kind": k, "emp_no": e} for i, (k, e) in enumerate(approvals)],
             "receivers": list(receivers), "viewers": list(viewers)}
    return line_validate(form, drafter, dept, amount, grade, pjt, {"pjt_pm_emp_no": pm}, lines, suggested, on, mode, session=s)


def its(r, code=None, level=None):
    return [i for i in r["items"] if (code is None or i["code"] == code) and (level is None or i["level"] == level)]


def codes(r, level):
    return [i["code"] for i in r["items"] if i["level"] == level]


B2 = [("협조", KIM), ("결재", NOH), ("결재", BAE)]  # 문서 B-2의 추천 결재선


def b2(s, approvals=B2, **kw):
    kw.setdefault("amount", 168_300_000)
    kw.setdefault("pjt", PJT)
    kw.setdefault("pm", KIM)
    kw.setdefault("grade", "대외비")
    return lv(s, "ERP_PJT_PUR", LEE, approvals, **kw)


# ---------------------------------------------------------------- 기준: 추천 그대로면 통과

def test_78_baseline_suggestion_passes(db):  # 7.13 문서 B-2: 추천 그대로(차이 0곳) → ok, 판 1·행 2, 전결 단계 3번째
    with db() as s:
        r = b2(s)
        assert r["ok"] is True and r["items"] == [] and r["diff"] == []
        assert (r["reg_rev"], r["reg_row_no"], r["final_auth_order"]) == (1, 2, 3) and r["rule_seq"]
        assert r["normalized"]["approvals"] == [{"order": 1, "line_kind": "협조", "emp_no": KIM},
                                                {"order": 2, "line_kind": "결재", "emp_no": NOH},
                                                {"order": 3, "line_kind": "결재", "emp_no": BAE}]


def test_78_suggested_is_computed_when_missing(db):  # 7.8: suggested가 없으면 안에서 line_suggest를 부른다(받은 것과 같은 결과)
    with db() as s:
        sug = line_suggest("ERP_PJT_PUR", LEE, None, 168_300_000, PJT, {"pjt_pm_emp_no": KIM, "sec_grade": "대외비"}, ON, session=s)
        assert b2(s, suggested=sug) == b2(s)


def test_78_amount_required_for_amount_form(db):  # 7.5: 금액 양식인데 금액이 없으면 오류(03의 잘못)
    with db() as s:
        with pytest.raises(Invalid):
            lv(s, "GEN_APPR", KIM, [("결재", JUNG)])


# ---------------------------------------------------------------- 7.8 1번 칸 수 / 7.3 결재 칸 수·수신·열람 수

def test_78_1_no_approval_line(db):  # 7.8 1번: 결재 칸이 없음 → 막음 결재 칸 없음 (7.3 결재 칸 수 1~8)
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [])
        assert "결재 칸 없음" in codes(r, "막음") and r["ok"] is False
        r = lv(s, "GEN_DRAFT", KIM, [("협조", JUNG)])
        assert set(codes(r, "막음")) >= {"결재 칸 없음", "마지막이 협조"}


def test_78_1_limits(db):  # 7.8 1번 / 7.3: 결재 칸 최대·결재+협조 합 최대·수신 최대·열람 최대 → 칸 수 넘음
    with db() as s:
        env_set("al.max_approval_steps", "2", session=s)
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE), ("결재", KANG)])
        assert "칸 수 넘음" in codes(r, "막음") and "결재 칸은 최대 2칸" in its(r, "칸 수 넘음")[0]["message"]
        env_set("al.max_approval_steps", "8", session=s)
        env_set("al.max_line_steps", "3", session=s)
        r = lv(s, "GEN_DRAFT", KIM, [("협조", LIM), ("협조", NOH), ("결재", JUNG), ("결재", BAE)])
        assert "칸 수 넘음" in codes(r, "막음") and "합쳐 최대 3칸" in its(r, "칸 수 넘음")[0]["message"]
        env_set("al.max_line_steps", "12", session=s)
        env_set("al.max_receivers", "1", session=s)
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE)], receivers=[{"kind": "사원", "emp_no": LIM}, {"kind": "부서", "dept_cd": "D130"}])
        assert "칸 수 넘음" in codes(r, "막음")  # 부서도 하나로 센다
        env_set("al.max_receivers", "50", session=s)
        env_set("al.max_viewers", "1", session=s)
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE)], viewers=[{"emp_no": LIM}, {"emp_no": NOH}])
        assert "칸 수 넘음" in codes(r, "막음")


# ---------------------------------------------------------------- 7.8 2~4번

def test_78_2_last_is_cooperation(db):  # 7.8 2번 / 7.3 순서: 마지막 칸이 협조 → 막음 마지막이 협조. 협조로 시작하거나 이어지는 것은 된다
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE), ("협조", LIM)])
        assert codes(r, "막음") == ["마지막이 협조"] and its(r)[0]["target"] == {"order": 3}
        r = lv(s, "GEN_DRAFT", KIM, [("협조", LIM), ("협조", NOH), ("결재", BAE)])
        assert "마지막이 협조" not in codes(r, "막음")


def test_78_3_drafter_in_line(db):  # 7.8 3번 / 7.3 기안자 본인: 기안자가 결재·협조에 있음 → 막음 기안자 본인
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [("협조", KIM), ("결재", BAE)])
        assert "기안자 본인" in codes(r, "막음") and its(r, "기안자 본인")[0]["target"]["emp_no"] == KIM


def test_78_4_duplicate(db):  # 7.8 4번 / 7.3 같은 사람: 결재·협조에 같은 사람 둘 → 막음 중복
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [("협조", BAE), ("결재", JUNG), ("결재", BAE)])
        assert codes(r, "막음").count("중복") == 1 and its(r, "중복")[0]["target"] == {"order": 3, "emp_no": BAE}


def test_73_division_kind_is_ignored(db):  # 7.3 구분: 기안 칸은 03이 넣고 이 상자에는 없다 → 기안 줄은 무시한다
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [("기안", KIM), ("결재", JUNG), ("결재", BAE)])
        assert r["ok"] is True and [a["emp_no"] for a in r["normalized"]["approvals"]] == [JUNG, BAE]
        with pytest.raises(Invalid):
            lv(s, "GEN_DRAFT", KIM, [("수신", JUNG)])  # 결재·협조 칸의 구분이 아니다


# ---------------------------------------------------------------- 7.8 5번 / 7.3 사람의 자격·통제기술·열람은 사람만·수신 부서

def test_78_5_person_eligibility(db, make_user):  # 7.8 5번 / 7.3 사람의 자격: 외부직원·재직 아님·계정 중지·계정 없음 → 막음(사유가 code)
    make_user("T9301", dept="D310", duty="팀장", work_status="퇴직", emp_no="T9301")
    make_user("T9302", dept="D310", duty="팀장", status="영구중지", emp_no="T9302")
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [("결재", "T9301"), ("결재", "T9302"), ("결재", EXT), ("결재", "NOPE")])
        assert {i["code"] for i in its(r, level="막음")} >= {"재직 아님", "계정 중지", "외부직원", "사원 아님"}
        assert its(r, "재직 아님")[0]["target"] == {"emp_no": "T9301", "order": 1}
        # 수신·열람의 사람도 같다
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE)], receivers=[{"kind": "사원", "emp_no": "T9301"}], viewers=[{"emp_no": EXT}])
        assert {i["code"] for i in its(r, level="막음")} == {"재직 아님", "외부직원"}


def test_78_5_controlled_grade_needs_clearance_and_no_dept_receiver(db):  # 7.8 5번 / 7.3 통제기술 등급: 자격 없는 사람 → 등급 자격 없음, 부서 수신 → 통제기술 문서의 부서 수신
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE)], grade="통제기술", receivers=[{"kind": "부서", "dept_cd": "D130"}])
        assert [i["target"]["emp_no"] for i in its(r, "등급 자격 없음")] == [JUNG]  # 정민아에게 자격이 없다
        assert "통제기술 문서의 부서 수신" in codes(r, "막음")
        r = lv(s, "GEN_DRAFT", KIM, [("결재", BAE), ("결재", KANG)], grade="통제기술")
        assert "등급 자격 없음" not in codes(r, "막음")  # 배성훈·강태호는 자격이 있다
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE)], grade="사내", receivers=[{"kind": "부서", "dept_cd": "D130"}])
        assert r["ok"] is True  # 사내 문서의 부서 수신은 된다


def test_73_viewer_people_only(db):  # 7.3 열람은 사람만: 열람에 부서 → 막음 열람에 부서
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE)], viewers=[{"dept_cd": "D130"}])
        assert codes(r, "막음") == ["열람에 부서"]


def test_73_receiver_ended_dept(db):  # 7.3 수신 부서: 종료일이 지났거나 조직도에서 뺀 부서 → 막음 종료 부서
    with db() as s:
        set_dept(s, "D130", up="D100", head="110008", end=D(2025, 12, 31))
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE)], receivers=[{"kind": "부서", "dept_cd": "D130"}, {"kind": "부서", "dept_cd": "NOPE"}])
        assert codes(r, "막음") == ["종료 부서", "종료 부서"]


# ---------------------------------------------------------------- 7.8 6번 / 7번

def test_78_6_blank_step(db):  # 7.8 6번: 비어 있는 칸(기안자가 고름·여러 명)이 남음 → 막음 결재자 고르기
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", None), ("결재", BAE)])
        assert codes(r, "막음") == ["결재자 고르기"] and its(r)[0]["target"] == {"order": 2}


def test_78_7_no_one_can_finish(db):  # 7.8 7번 / 7.3 끝낼 수 있는 사람: 결재 칸 중 전결 최소 직책 이상이 없음 → 막음 전결권자 없음
    with db() as s:
        r = lv(s, "GEN_APPR", KIM, [("결재", JUNG)], amount=50_000_000)  # 행 8: 본부장 이상이 필요
        assert "전결권자 없음" in codes(r, "막음") and r["final_auth_order"] is None
        r = lv(s, "GEN_APPR", KIM, [("결재", JUNG), ("결재", BAE)], amount=50_000_000)
        assert r["ok"] is True and r["final_auth_order"] == 2
        # 협조 칸은 끝낼 수 없다
        assert "전결권자 없음" in codes(lv(s, "GEN_APPR", KIM, [("협조", BAE), ("결재", JUNG)], amount=50_000_000), "막음")
        # 전결 없음 구간(대표): 대표가 결재 칸에 있어야 한다. final_auth_order는 없다
        r = lv(s, "GEN_APPR", KIM, [("결재", JUNG), ("결재", BAE)], amount=100_000_000)
        assert "전결권자 없음" in codes(r, "막음")
        r = lv(s, "GEN_APPR", KIM, [("결재", JUNG), ("결재", BAE), ("결재", KANG)], amount=100_000_000)
        assert r["ok"] is True and r["final_auth_order"] is None and r["reg_row_no"] == 9


# ---------------------------------------------------------------- 7.8 8번 고정 칸 / 9번 수정 범위

def test_78_8_fixed_steps(db):  # 7.8 8번: 추천의 고정 칸이 빠짐·순서 바뀜·구분 바뀜 → 막음 고정 칸 (수정 범위 자유 양식에서도)
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [("결재", BAE)])  # R4 ① 팀장(고정)을 뺐다
        assert "고정 칸" in codes(r, "막음") and "빠졌습니다" in its(r, "고정 칸")[0]["message"]
        r = lv(s, "GEN_DRAFT", KIM, [("협조", JUNG), ("결재", BAE)])  # 구분 바뀜
        assert "구분을 바꿀 수 없습니다" in its(r, "고정 칸")[0]["message"]
        r = lv(s, "ERP_PJT_BGT", KIM, [("협조", LIM), ("결재", JUNG), ("결재", BAE), ("결재", KANG)], amount=3_280_000_000, grade="대외비", pjt=PJT, pm=KIM)
        assert "고정 칸의 순서를 바꿀 수 없습니다." in [i["message"] for i in its(r, "고정 칸")]
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE)])  # 고정이 아닌 칸(본부장 ②)은 그대로 둔다
        assert r["ok"] is True
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", KANG)])  # 고정이 아닌 본부장 칸을 대표로 바꿈 → 고정 칸 위반은 없다
        assert "고정 칸" not in codes(r, "막음")


BGT = dict(amount=3_280_000_000, grade="대외비", pjt=PJT, pm=KIM)
BGT_LINE = [("결재", JUNG), ("협조", LIM), ("결재", BAE), ("결재", KANG)]  # 문서 A


def test_78_9_scope_fixed(db):  # 7.8 9번 고정: 결재·협조가 추천과 다르면 막음 수정 범위
    with db() as s:
        assert lv(s, "ERP_PJT_BGT", KIM, BGT_LINE, **BGT)["ok"] is True
        r = lv(s, "ERP_PJT_BGT", KIM, BGT_LINE + [("결재", HWANG)], **BGT)
        assert "수정 범위" in codes(r, "막음") and r["ok"] is False
        r = lv(s, "ERP_PJT_BGT", KIM, BGT_LINE, receivers=[{"kind": "사원", "emp_no": NOH}], viewers=[{"emp_no": HWANG}], **BGT)
        assert r["ok"] is True  # 수신·열람은 고칠 수 있다(02-07 규칙 ①)


def test_78_9_scope_add_only(db):  # 7.8 9번 더하기만: 추천 칸이 빠짐·순서 바뀜·구분 바뀜, 또는 더한 칸이 추천의 마지막 칸 앞에 있음 → 막음. 뒤에 더하는 것은 된다
    with db() as s:
        r = b2(s, B2 + [("결재", KANG)])  # 추천 마지막 칸 뒤에 대표를 더함
        assert r["ok"] is True and "수정 범위" not in codes(r, "막음")
        r = b2(s, [("협조", KIM), ("결재", NOH), ("결재", LIM), ("결재", BAE)])  # 마지막 추천 칸(배성훈) 앞에 더함
        assert "마지막 칸 앞" in its(r, "수정 범위")[0]["message"]
        r = b2(s, [("결재", NOH), ("결재", BAE)])  # 협조 김도윤을 뺌
        assert "빠졌습니다" in its(r, "수정 범위")[0]["message"] and "고정 칸" in codes(r, "막음")
        r = b2(s, [("결재", KIM), ("결재", NOH), ("결재", BAE)])  # 구분 바뀜
        assert "구분" in its(r, "수정 범위")[0]["message"]
        r = b2(s, [("결재", NOH), ("협조", KIM), ("결재", BAE)])  # 순서 바뀜
        assert "순서" in its(r, "수정 범위")[0]["message"]


def test_78_9_scope_free(db):  # 7.8 9번 자유: 검사 없음
    with db() as s:
        r = lv(s, "GEN_APPR", KIM, [("결재", NOH), ("결재", BAE), ("협조", LIM), ("결재", KANG)], amount=1_000_000)
        assert "수정 범위" not in codes(r, "막음")


def test_78_admin_change_mode_turns_8_and_9_into_info(db, make_user):  # 7.8 mode='관리자변경': 8번 고정 칸·9번 수정 범위를 막음이 아니라 안내로. 나머지(자격 등)는 그대로 막는다
    make_user("T9401", dept="D310", duty="팀장", work_status="퇴직", emp_no="T9401")
    with db() as s:
        replaced = [("결재", JO), ("협조", LIM), ("결재", BAE), ("결재", KANG)]  # 정민아 칸을 다른 사람으로 바꿈(문서 A)
        r = lv(s, "ERP_PJT_BGT", KIM, replaced, mode="작성", **BGT)
        assert {"고정 칸", "수정 범위"} <= set(codes(r, "막음"))
        r = lv(s, "ERP_PJT_BGT", KIM, replaced, mode="관리자변경", **BGT)
        assert r["ok"] is True and {"고정 칸", "수정 범위"} <= set(codes(r, "안내")) and "고정 칸" not in codes(r, "막음")
        r = lv(s, "ERP_PJT_BGT", KIM, [("결재", "T9401")] + replaced[1:], mode="관리자변경", **BGT)
        assert r["ok"] is False and codes(r, "막음") == ["재직 아님"]  # 자격 검사는 그대로 막는다


# ---------------------------------------------------------------- 7.8 10~13번

def test_78_10_dropped_recommended_approval(db):  # 7.8 10번: 추천에 있던 결재 칸을 뺌(자유 양식) → 경고 추천 칸 뺌
    with db() as s:
        r = lv(s, "GEN_APPR", KIM, [("결재", JUNG), ("결재", KANG)], amount=50_000_000)  # 추천: 정민아·배성훈(전결). 배성훈 칸을 뺌
        assert codes(r, "경고") == ["추천 칸 뺌"] and r["ok"] is True
        assert its(r, "추천 칸 뺌")[0]["target"]["emp_no"] == BAE


def test_78_11_added_after_final_step(db):  # 7.8 11번: 추천의 전결 단계 뒤에 결재 칸을 더함 → 안내 전결 단계 뒤에 더함 (예 B-2에 대표를 더함)
    with db() as s:
        r = b2(s, B2 + [("결재", KANG)])
        assert codes(r, "안내") == ["전결 단계 뒤에 더함"] and its(r)[0]["target"]["emp_no"] == BAE
        assert [d["change"] for d in r["diff"]] == ["더함"] and r["diff"][0]["emp_no"] == KANG and r["diff"][0]["order"] == 4


def test_78_12_duty_order_decreasing(db):  # 7.8 12번 / 7.3 직책의 오름차순: 결재 칸의 직책 서열이 뒤로 갈수록 낮아짐 → 경고 직책 순서(막지 않는다)
    with db() as s:
        r = lv(s, "GEN_APPR", KIM, [("결재", BAE), ("결재", JUNG)], amount=50_000_000)  # 본부장 뒤에 팀장
        assert "직책 순서" in codes(r, "경고") and r["ok"] is True and its(r, "직책 순서")[0]["target"] == {"order": 2}
        r = lv(s, "GEN_APPR", KIM, [("결재", JUNG), ("협조", HWANG), ("결재", BAE)], amount=50_000_000)  # 협조 칸은 견주지 않는다
        assert "직책 순서" not in codes(r, "경고")


def test_78_13_project_pm_missing(db):  # 7.8 13번: 프로젝트 문서인데 프로젝트 PM 단계를 건너뜀(PM 없음) → 경고 프로젝트 PM 없음
    with db() as s:
        r = lv(s, "ERP_PJT_PUR", LEE, [("결재", NOH), ("결재", BAE)], amount=168_300_000, pjt=PJT, pm=None, grade="대외비")
        assert codes(r, "경고") == ["프로젝트 PM 없음"] and r["ok"] is True
        assert codes(b2(s), "경고") == []


# ---------------------------------------------------------------- 7.8 14·15번 부재와 대결

def test_78_14_absence_notice_and_no_delegate_warning(db):  # 7.8 14번: 부재 중이면 대결자 있음 → 안내 대결 예고 / 없음·쓸 수 없음 → 경고 대결자 없음
    with db() as s:
        absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO)
        r = lv(s, "ERP_SLIP", HWANG, [("결재", LIM)], amount=4_620_000, on=D(2027, 1, 15))
        assert r["ok"] is True and codes(r, "안내") == ["대결 예고"]
        assert its(r, "대결 예고")[0]["message"] == "부재 2027-01-15 ~ 2027-01-19 → 조현우 과장"
        assert lv(s, "ERP_SLIP", HWANG, [("결재", LIM)], amount=4_620_000, on=D(2027, 1, 14))["items"] == []
        # 대결자를 쓸 수 없다(퇴직) → 경고
        emp = s.query(OgEmp).filter_by(emp_no=JO).one()
        emp.work_status = code("2003", "퇴직", session=s)
        r = lv(s, "ERP_SLIP", HWANG, [("결재", LIM)], amount=4_620_000, on=D(2027, 1, 15))
        assert codes(r, "경고") == ["대결자 없음"] and "재직 아님" in its(r, "대결자 없음")[0]["message"] and r["ok"] is True
        # 대결자가 비어 있어도 경고
        emp.work_status = code("2003", "재직", session=s)
        s.query(AlAbsence).update({"delegate_emp_no": None})
        assert codes(lv(s, "ERP_SLIP", HWANG, [("결재", LIM)], amount=4_620_000, on=D(2027, 1, 15)), "경고") == ["대결자 없음"]


def test_78_15_delegate_also_in_later_step(db):  # 7.8 15번: 대결자가 같은 결재선의 뒤 칸에도 있음 → 경고 대결자 중복
    with db() as s:
        absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO)
        r = lv(s, "GEN_APPR", HWANG, [("결재", LIM), ("결재", JO)], amount=1_000_000, on=D(2027, 1, 15))
        assert "대결자 중복" in codes(r, "경고") and its(r, "대결자 중복")[0]["target"] == {"order": 1, "emp_no": JO}
        r = lv(s, "GEN_APPR", HWANG, [("결재", JO), ("결재", LIM)], amount=1_000_000, on=D(2027, 1, 15))  # 뒤 칸이 아니라 앞 칸
        assert "대결자 중복" not in codes(r, "경고")


# ---------------------------------------------------------------- 7.8 16번 / 7.3 같은 사람 · 기안자 본인(수신·열람)

def test_78_16_receivers_viewers_dedup_and_normalized(db):  # 7.8 16번 / 7.3 같은 사람·기안자 본인: 수신·열람에 결재선의 사람·기안자가 있으면 빼고 안내 수신·열람에서 뺌. 수신의 부서는 그대로
    with db() as s:
        r = lv(s, "GEN_DRAFT", KIM, [("결재", JUNG), ("결재", BAE)],
               receivers=[{"kind": "사원", "emp_no": JUNG}, {"kind": "사원", "emp_no": KIM}, {"kind": "부서", "dept_cd": "D310"},
                          {"kind": "사원", "emp_no": NOH}, {"kind": "사원", "emp_no": NOH}],
               viewers=[{"emp_no": BAE}, {"emp_no": LIM}, {"emp_no": LIM}])
        assert r["ok"] is True and codes(r, "안내") == ["수신·열람에서 뺌"] * 3
        n = r["normalized"]
        assert n["receivers"] == [{"kind": "부서", "emp_no": None, "dept_cd": "D310"}, {"kind": "사원", "emp_no": NOH, "dept_cd": None}]
        assert n["viewers"] == [{"emp_no": LIM, "dept_cd": None}]
        assert [a["emp_no"] for a in n["approvals"]] == [JUNG, BAE]  # 수신의 부서에 결재선의 사람이 든 것은 그대로 둔다


# ---------------------------------------------------------------- diff (7.8 차이)

def test_78_diff_add_remove_order_kind(db):  # 7.8 차이(diff): 추천과 지금 결재선을 사람·구분·순서로 견준다(더함·뺌·순서·구분)
    with db() as s:
        r = lv(s, "GEN_APPR", KIM, [("결재", BAE), ("결재", JUNG), ("협조", NOH), ("결재", KANG)], amount=50_000_000)
        d = {(x["change"], x["emp_no"]) for x in r["diff"]}
        assert d == {("순서", JUNG), ("더함", NOH), ("더함", KANG)}  # 정민아·배성훈이 서로 바뀌었다: 한 사람만 "순서 바꿈"으로 센다
        assert [x["order"] for x in r["diff"] if x["change"] == "더함"] == [3, 4]
        r = lv(s, "GEN_APPR", KIM, [("협조", JUNG), ("결재", KANG)], amount=50_000_000)
        assert {(x["change"], x["emp_no"]) for x in r["diff"]} == {("구분", JUNG), ("뺌", BAE), ("더함", KANG)}
        assert [x["order"] for x in r["diff"] if x["change"] == "뺌"] == [2]
        assert lv(s, "GEN_APPR", KIM, [("결재", JUNG), ("결재", BAE)], amount=50_000_000)["diff"] == []
