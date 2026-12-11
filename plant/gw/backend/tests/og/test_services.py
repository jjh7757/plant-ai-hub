"""01 9.1 "사람·조직" 처리와 7.7 조직도 표시·사람 찾기 규칙 (시연 seed의 견본 값으로 확인한다)."""

from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import select

from gw.modules.og import services as og
from gw.modules.og.models import OgDept, OgEmp
from gw.modules.sy.models import SyUser


def _apply(db, bundle, row, rid="REQ-1"):
    with db() as s:
        return og.apply_row(bundle, row, rid, session=s)


# ---------------------------------------------------------------- 사람

def test_emp_get_9_1(db):  # 9.1 emp_get: 출력 칸
    with db() as s:
        g = og.emp_get("150012", session=s)
        assert g["emp_no"] == "150012" and g["name"] == "김도윤" and g["email"] == "doyun.kim@example.local"
        assert (g["dept_cd"], g["dept_name"], g["work_dept_cd"]) == ("D310", "PM팀", "D310")
        assert g["grade"]["name"] == "대리" and g["duty"]["name"] == "팀원" and g["job"]["name"] == "PM"
        assert g["grade"]["cd"] == "2004003" and g["duty"]["cd"] == "2005001"
        assert (g["work_status"], g["employ_type"], g["is_external"]) == ("재직", "정규직", False)
        assert g["user_seq"] == og.user_of_emp("150012", session=s) and g["account_status"] == "영구사용"
        assert og.emp_get("NOPE", session=s) is None
        ext = og.emp_get("X250031", session=s)
        assert ext["is_external"] and ext["ext_company_name"] == "한울산업(주)" and ext["user_seq"] is None
        assert ext["dept_cd"] == "D630" and ext["work_dept_cd"] == "D630" and ext["account_status"] is None


def test_user_of_emp_and_emp_of_user_9_1(db):  # 9.1 user_of_emp / emp_of_user
    with db() as s:
        seq = og.user_of_emp("080003", session=s)
        assert isinstance(seq, int) and og.emp_of_user(seq, session=s) == "080003"
        assert og.user_of_emp("X250031", session=s) is None and og.user_of_emp("NOPE", session=s) is None
        admin = s.scalars(select(SyUser.user_seq).where(SyUser.user_id == "gwadmin")).one()
        assert og.emp_of_user(admin, session=s) is None  # 시스템 계정은 사원이 아니다


def test_emp_label_three_styles_7_7(db):  # 7.7 emp_label: short·full·dept, 직급이 없으면 이름만
    with db() as s:
        assert og.emp_label("150012", session=s) == "김도윤 대리"
        assert og.emp_label("150012", "short", session=s) == "김도윤 대리"
        assert og.emp_label("150012", "full", session=s) == "김도윤 대리(팀원)"
        assert og.emp_label("150012", "dept", session=s) == "김도윤 대리 / PM팀"
        assert og.emp_label("050001", "full", session=s) == "강태호 대표이사(대표)"
        assert og.emp_label("X250031", "short", session=s) == "송지호"
        assert og.emp_label("X250031", "dept", session=s) == "송지호 / 용접팀"  # 근무부서
        assert og.emp_label("NOPE", session=s) == "NOPE"
        try:
            og.emp_label("150012", "long", session=s)
            raise AssertionError("style 검사")
        except ValueError:
            pass


# ---------------------------------------------------------------- 부서

def test_dept_head_7_7(db):  # 7.7 부서장: dept_head('D310') = 정민아
    with db() as s:
        assert og.dept_head("D310", session=s) == "080003"
        assert og.dept_head("D100", session=s) == "050001" and og.dept_head("D500", session=s) == "100009"
        assert og.dept_head("D110", session=s) is None  # 부서장을 정하지 않은 부서
        assert og.dept_head("NOPE", session=s) is None


def test_dept_head_retired_is_none_with_warning_7_7(db, row_emp, caplog):  # 7.7: 부서장이 재직이 아니면 None과 경고
    with db() as s:
        og.apply_row("employees", row_emp("T40001", dept="D110"), "R", session=s)
        og.apply_row("depts", {"dept_cd": "D110", "dept_name": "인사팀", "up_dept_cd": "D100", "biz_unit_cd": "P1",
                               "sort_order": 2, "head_emp_no": "T40001", "begin_date": "2020-01-01", "use_yn": True,
                               "changed_at": "2027-02-01T00:00:00"}, "R", session=s)
        assert og.dept_head("D110", session=s) == "T40001"
        og.apply_row("employees", row_emp("T40001", dept="D110", status="퇴직", changed_at="2027-02-02T00:00:00"), "R", session=s)
        with caplog.at_level(logging.WARNING, logger="gw.og"):
            assert og.dept_head("D110", session=s) is None
        assert "부서장이 없거나 재직이 아닙니다" in caplog.text
        assert og.dept_get("D110", session=s)["head_emp_no"] is None


def test_dept_chain_7_7(db):  # 9.1 dept_chain: 자기 부서부터 맨 위 부서까지
    with db() as s:
        ch = og.dept_chain("D310", session=s)
        assert [(c["dept_cd"], c["dept_name"], c["head_emp_no"], c["level"]) for c in ch] == [
            ("D310", "PM팀", "080003", 2), ("D300", "사업관리본부", "070002", 1)]
        assert [c["dept_cd"] for c in og.dept_chain("D500", session=s)] == ["D500"]  # 독립 팀
        assert [c["dept_cd"] for c in og.dept_chain("D630", session=s)] == ["D630", "D600"]
        assert og.dept_chain("NOPE", session=s) == []


def test_dept_chain_follows_ended_and_hidden_7_7(db):  # 7.7 "결재에 쓰는 부서": 종료·숨긴 부서도 따라 올라간다
    with db() as s:
        d = s.scalars(select(OgDept).where(OgDept.dept_cd == "D300")).one()
        d.gw_hide_yn = True
        d.end_date = date(2020, 1, 1)
    with db() as s:
        assert [c["dept_cd"] for c in og.dept_chain("D310", session=s)] == ["D310", "D300"]


def test_emp_by_duty_7_7(db):  # 9.1 emp_by_duty: 전사·부서·위로 찾기
    with db() as s:
        assert og.emp_by_duty(None, "대표", session=s) == ["050001"]
        assert og.emp_by_duty(None, "2005006", session=s) == ["050001"]  # 코드로도
        assert og.emp_by_duty("D310", "팀장", session=s) == ["080003"]
        assert og.emp_by_duty("D310", "본부장", session=s) == []  # 그 부서에는 없다
        assert og.emp_by_duty("D310", "본부장", up=True, session=s) == ["070002"]  # 위로 찾으면 사업관리본부장
        assert og.emp_by_duty("D500", "본부장", up=True, session=s) == []  # 이하늘의 구매팀은 위에 본부장이 없다
        assert og.emp_by_duty("D120", "파트장", session=s) == ["140019"]
        assert og.emp_by_duty(None, "없는직책", session=s) == []


def test_dept_get_7_7(db):  # 9.1 dept_get: 출력 칸과 전사부터의 path
    with db() as s:
        g = og.dept_get("D310", session=s)
        assert g == {"dept_cd": "D310", "dept_name": "PM팀", "up_dept_cd": "D300", "biz_unit_cd": "P1",
                     "head_emp_no": "080003", "sort_order": 9, "active": True, "path": ["전사", "사업관리본부", "PM팀"]}
        assert og.dept_get("D500", session=s)["path"] == ["전사", "구매팀"] and og.dept_get("NOPE", session=s) is None


def test_dept_tree_7_7(db):  # 7.7 트리: 순서·level·재직 인원 수
    with db() as s:
        t = og.dept_tree(session=s)
        assert [n["dept_cd"] for n in t][:5] == ["D100", "D110", "D120", "D130", "D200"]
        assert len(t) == 21
        by = {n["dept_cd"]: n for n in t}
        assert (by["D100"]["level"], by["D120"]["level"]) == (1, 2) and by["D120"]["up_dept_cd"] == "D100"
        assert by["D120"]["member_count"] == 3 and by["D130"]["member_count"] == 2 and by["D500"]["member_count"] == 2
        assert by["D630"]["member_count"] == 3  # 외부직원 송지호는 세지 않는다
        assert by["D100"]["member_count"] == 1  # 아래 부서는 세지 않는다
        assert set(by["D120"]) == {"dept_cd", "dept_name", "up_dept_cd", "level", "sort_order", "member_count"}
        assert [n["dept_cd"] for n in og.dept_tree("S1", session=s)] == ["D200", "D210", "D220"]  # 사업단위 거르기
        assert all(n["member_count"] is None for n in og.dept_tree(with_counts=False, session=s))


def test_dept_tree_hides_hidden_ended_deleted_7_7(db, row_dept):  # 7.7: 종료일이 지난 부서, erp_deleted, 조직도에서 숨김은 뺀다(아래 부서도)
    with db() as s:
        s.scalars(select(OgDept).where(OgDept.dept_cd == "D400")).one().gw_hide_yn = True  # 숨김 -> D410·D420도 함께
    _apply(db, "depts", row_dept("D220", "해외영업팀", up="D200", bu="S1", order=7, end="2020-12-31", changed_at="2027-02-01T00:00:00"))
    _apply(db, "depts", {"dept_cd": "D720", "deleted": True, "changed_at": "2027-02-01T00:00:00"})
    with db() as s:
        codes = {n["dept_cd"] for n in og.dept_tree(session=s)}
        assert not codes & {"D400", "D410", "D420", "D220", "D720"} and {"D200", "D210", "D700", "D710"} <= codes
        assert og.dept_get("D220", session=s)["active"] is False


def test_dept_members_7_7(db, row_emp):  # 9.1 dept_members: 재직 사번, 직책이 높은 순, 아래 부서·근무부서
    with db() as s:
        assert og.dept_members("D120", session=s) == ["090011", "140019", "220018"]  # 팀장 · 파트장 · 팀원
        assert og.dept_members("D600", session=s) == []  # 아래 부서를 포함하지 않으면 본부 소속은 없다
        sub = og.dept_members("D600", include_sub=True, session=s)
        assert sub[0] == "170031" and set(sub[1:]) == {"190027", "160022", "180041"}  # 생산관리팀 -> 용접팀(이름 순은 아님: 같은 직책이라 이름 순)
        assert "X250031" not in og.dept_members("D630", include_work=True, session=s)  # 외부직원은 넣지 않는다
    _apply(db, "employees", row_emp("T40010", "파견자", dept="D120", work_dept="D630"))
    with db() as s:
        assert "T40010" not in og.dept_members("D630", session=s)
        assert "T40010" in og.dept_members("D630", include_work=True, session=s)  # 근무부서로 든 사람
        assert "T40010" in og.dept_members("D120", session=s)


# ---------------------------------------------------------------- 검색

def test_emp_search_matches_7_7(db):  # 7.7 검색: 이름·사번·이메일 앞부분·부서명, 두 글자 이상
    with db() as s:
        names = lambda kw, **k: [x["name"] for x in og.emp_search(kw, session=s, **k)]  # noqa: E731
        assert names("정민") == ["정민아", "정민규"]
        assert names("정") == [] and names("  ") == [] and names("") == []  # 두 글자 미만
        assert names("doyun") == ["김도윤"]  # 이메일 앞부분
        assert names("1500") == ["김도윤"] and names("150012") == ["김도윤"]  # 사번 앞부분
        assert names("용접팀") == ["박서준", "임도현", "장하준", "송지호"]  # 부서명, 근무부서의 외부직원은 마지막(직책 없음)
        assert names("구매팀") == ["노은정", "이하늘"]  # 팀장이 먼저
        assert names("김", limit=1) == []  # 한 글자
        assert names("용접팀", limit=2) == ["박서준", "임도현"]  # limit은 정렬한 뒤 자른다


def test_emp_search_dept_scope_7_7(db):  # 7.7: 부서 안에서, 아래 부서 포함
    with db() as s:
        assert [x["emp_no"] for x in og.emp_search("김도", dept_cd="D300", session=s)] == ["150012"]
        assert og.emp_search("김도", dept_cd="D300", include_sub=False, session=s) == []
        assert [x["name"] for x in og.emp_search("송지", dept_cd="D600", session=s)] == ["송지호"]  # 근무부서로 든 외부직원


def test_emp_search_order_7_7(db):  # 7.7: 부서 순서 -> 직책이 높은 순 -> 이름 순
    with db() as s:
        assert og.emp_search("@example.local", session=s) == []  # 이메일은 앞부분만 본다
        both = og.emp_search("수빈", session=s) + og.emp_search("현우", session=s)
        assert [x["name"] for x in both] == ["임수빈", "조현우"]
        order = [x["emp_no"] for x in og.emp_search("재무팀", dept_cd="D120", session=s)]
        assert order == ["090011", "140019", "220018"]


def test_emp_search_for_line_excludes_unfit_7_7(db, row_emp):  # 7.7 for_line: 외부직원·퇴직·휴직·계정 중지는 뺀다
    _apply(db, "employees", row_emp("T40020", "휴직자검색", status="휴직"))
    _apply(db, "employees", row_emp("T40021", "퇴직자검색", status="퇴직"))
    with db() as s:
        plain = {x["emp_no"] for x in og.emp_search("검색", session=s)}
        assert "T40020" in plain and "T40021" not in plain  # 보이는 사람: 재직·휴직, 퇴직은 아니다
        assert og.emp_search("검색", for_line=True, session=s) == []
        line = {x["emp_no"] for x in og.emp_search("용접팀", for_line=True, session=s)}
        assert "X250031" not in line and {"190027", "160022"} <= line  # 02 결재선 지정 창에서 송지호가 나오지 않는다


def test_hidden_dept_people_still_found_by_search_7_7(db):  # 7.7: 숨긴 부서의 사람은 검색으로는 찾힌다
    with db() as s:
        s.scalars(select(OgDept).where(OgDept.dept_cd == "D630")).one().gw_hide_yn = True
    with db() as s:
        assert "D630" not in {n["dept_cd"] for n in og.dept_tree(session=s)}
        assert [x["name"] for x in og.emp_search("박서준", session=s)] == ["박서준"]


def test_show_external_switch_7_7(db):  # 5.4 규칙: `og.show_external`을 끄면 외부직원은 검색에서도 빠진다
    from gw.modules.sy.services import env_set

    with db() as s:
        assert [x["name"] for x in og.emp_search("송지호", session=s)] == ["송지호"]
        env_set("og.show_external", "0", session=s)
        assert og.emp_search("송지호", session=s) == []


def test_erp_deleted_emp_hidden_everywhere_7_5(db, row_emp):  # 7.5: erp_deleted는 조직도·검색·사람 찾기에서 뺀다
    _apply(db, "employees", row_emp("T40030", "지워진사원"))
    _apply(db, "employees", {"emp_no": "T40030", "deleted": True, "changed_at": "2027-03-01T00:00:00"})
    with db() as s:
        assert og.emp_search("지워진", session=s) == []
        assert "T40030" not in og.dept_members("D310", session=s)
        assert og.emp_can_draft("T40030", session=s) == {"ok": False, "reason": "사원 아님"}
        assert og.emp_get("T40030", session=s)["erp_deleted"] is True  # 읽기는 된다(옛 결재선 칸용)


# ---------------------------------------------------------------- 결재선·기안

def test_emp_can_join_line_reasons_7_7(db, row_emp):  # 7.7 emp_can_join_line: reason 다섯
    ok = {"ok": True, "reason": None}
    _apply(db, "employees", row_emp("T40040", "휴직자", status="휴직"))
    _apply(db, "employees", row_emp("T40041", "퇴직자", status="퇴직"))
    with db() as s:
        assert og.emp_can_join_line("150012", session=s) == ok
        assert og.emp_can_join_line("X250031", session=s) == {"ok": False, "reason": "외부직원"}
        assert og.emp_can_join_line("T40040", session=s) == {"ok": False, "reason": "재직 아님"}
        assert og.emp_can_join_line("T40041", session=s) == {"ok": False, "reason": "재직 아님"}
        assert og.emp_can_join_line("NOPE", session=s) == {"ok": False, "reason": "사원 아님"}


def test_emp_can_join_line_account_reasons_7_7(db, make_user):  # 계정 없음·계정 중지
    make_user("T40050", status="영구중지", emp_no="T40050")
    with db() as s:
        assert og.emp_can_join_line("T40050", session=s) == {"ok": False, "reason": "계정 중지"}
        e = s.scalars(select(OgEmp).where(OgEmp.emp_no == "T40050")).one()
        s.delete(s.scalars(select(SyUser).where(SyUser.emp_seq == e.emp_seq)).one())
    with db() as s:
        assert og.emp_can_join_line("T40050", session=s) == {"ok": False, "reason": "계정 없음"}


def test_emp_can_join_line_grade_7_7(db):  # 7.7 sec_grade: grade_cleared까지 본다 (강태호·배성훈만 통제기술 자격)
    with db() as s:
        assert og.emp_can_join_line("050001", sec_grade="통제기술", session=s)["ok"] is True
        assert og.emp_can_join_line("070002", sec_grade="통제기술", at=date(2027, 1, 18), session=s)["ok"] is True
        assert og.emp_can_join_line("150012", sec_grade="통제기술", session=s) == {"ok": False, "reason": "등급 자격 없음"}
        assert og.emp_can_join_line("150012", sec_grade="대외비", session=s)["ok"] is True
        assert og.emp_can_join_line("050001", sec_grade="통제기술", at=date(2028, 1, 1), session=s) == {
            "ok": False, "reason": "등급 자격 없음"}  # 유효기간(2027-03-01)이 지났다


def test_emp_can_draft_ignores_grade_7_7(db):  # 7.7 emp_can_draft: 위와 같되 등급은 보지 않는다
    with db() as s:
        assert og.emp_can_draft("150012", session=s)["ok"] is True
        assert og.emp_can_draft("X250031", session=s) == {"ok": False, "reason": "외부직원"}
        assert og.emp_can_draft("NOPE", session=s) == {"ok": False, "reason": "사원 아님"}


def test_term_account_window_8_4(db, row_emp):  # 8.4 기간제: 계약 기간 안에서만 넣을 수 있다(at 기준)
    _apply(db, "employees", row_emp("T40060", employ="기간제", retire_date="2027-06-30"))
    with db() as s:
        assert og.emp_can_join_line("T40060", at=date(2027, 6, 30), session=s)["ok"] is True
        assert og.emp_can_join_line("T40060", at=date(2027, 7, 1), session=s) == {"ok": False, "reason": "계정 중지"}


def test_core_reexports_9_1():  # 9.1: 02~04는 gw.core에서만 가져온다
    from gw import core

    for name in ("emp_get", "user_of_emp", "emp_of_user", "emp_label", "emp_search", "emp_can_join_line", "emp_can_draft",
                 "dept_get", "dept_tree", "dept_members", "dept_head", "dept_chain", "emp_by_duty", "og_status_changes",
                 "og_listener"):
        assert getattr(core, name) is getattr(og, name) and name in core.__all__
