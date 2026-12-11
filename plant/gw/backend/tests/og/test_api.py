"""01 5.4 조직도 API (9.5절 `GET /api/v1/gw/org/…`): 권한, 보기 두 가지, 검색 두 글자, 숨긴·종료 부서, 근무·외부·휴직 표시, 사원 상세."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from gw.modules.og import services as og
from gw.modules.og.models import OgDept
from gw.modules.og.seed.s310_people import DEMO_PASSWORD
from gw.modules.sy.models import SyProgUseLog, SyProgram

B = "/api/v1/gw/org"


@pytest.fixture()
def kim(login_as):  # 김도윤(일반 사원)
    return login_as("150012", DEMO_PASSWORD)


def _apply(db, bundle, row):
    with db() as s:
        return og.apply_row(bundle, row, "REQ-API", session=s)


# ---------------------------------------------------------------- 권한

def test_org_requires_login_9_5(client):  # 로그인하지 않으면 401
    for path in ("/tree", "/members", "/search?q=김도윤", "/emp/150012"):
        assert client.get(B + path).status_code == 401, path


def test_org_all_staff_but_not_non_employee_7_1(admin, kim):  # 7.1 2번: 재직 내부사원 모두. 사원이 아닌 설치 관리자는 403
    assert kim.get(f"{B}/tree").status_code == 200
    r = admin.get(f"{B}/tree")
    assert r.status_code == 403, r.text


def test_org_has_no_write_routes_5_4(kim):  # 5.4 규칙: 조직도에는 고치는 버튼이 없다
    for m in (kim.post, kim.put, kim.delete):
        assert m(f"{B}/tree").status_code in (404, 405)


# ---------------------------------------------------------------- 트리

def test_tree_5_4(kim):  # 5.4 왼쪽 트리: 전사 > 부서, 부서 옆 재직 인원 수, 조직도 보기의 부서장
    j = kim.get(f"{B}/tree").json()
    assert j["root_name"] == "전사" and len(j["nodes"]) == 21
    by = {n["dept_cd"]: n for n in j["nodes"]}
    assert by["D310"]["head_emp_no"] == "080003" and by["D310"]["head_label"] == "정민아 부장"
    assert by["D310"]["member_count"] == 2 and by["D310"]["level"] == 2 and by["D310"]["biz_unit_cd"] == "P1"
    assert by["D110"]["head_label"] is None
    assert [b["biz_unit_cd"] for b in j["biz_units"]] == ["P1", "P2", "P3", "S1"]  # 사업단위 거르기
    s1 = kim.get(f"{B}/tree", params={"biz_unit": "S1"}).json()
    assert [n["dept_cd"] for n in s1["nodes"]] == ["D200", "D210", "D220"]


def test_tree_hides_hidden_dept_7_7(kim, db):  # 7.7: 조직도에서 숨긴 부서는 트리에 나오지 않는다
    with db() as s:
        s.scalars(select(OgDept).where(OgDept.dept_cd == "D630")).one().gw_hide_yn = True
    codes = {n["dept_cd"] for n in kim.get(f"{B}/tree").json()["nodes"]}
    assert "D630" not in codes and "D620" in codes


# ---------------------------------------------------------------- 사원목록

def test_members_row_fields_7_17(kim):  # 7.17 `전사 > 생산본부 > 용접팀`: 줄의 값과 외부직원 표시
    j = kim.get(f"{B}/members", params={"dept": "D630"}).json()
    assert j["dept"]["path"] == ["전사", "생산본부", "용접팀"] and j["sub"] is False and j["total"] == 4
    rows = {r["emp_no"]: r for r in j["rows"]}
    p = rows["190027"]
    assert (p["name"], p["label"], p["dept_name"], p["email"], p["office_tel"], p["badges"]) == (
        "박서준", "박서준 사원", "용접팀", "seojun.park@example.local", "1631", [])
    assert rows["160022"]["office_tel"] == "1632" and rows["180041"]["office_tel"] == "1633"
    x = rows["X250031"]  # `외부` 배지. 부서코드·이메일은 ERP가 실제로 보내는 값(D630, jiho.song@example.local)
    assert (x["is_external"], x["badges"], x["dept_name"], x["email"], x["office_tel"]) == (
        True, ["외부"], "용접팀", "jiho.song@example.local", "1640")
    assert [r["emp_no"] for r in j["rows"]][-1] == "X250031"


def test_members_sub_includes_children_7_7(kim):  # 아래 부서 포함 켜기·끄기
    off = kim.get(f"{B}/members", params={"dept": "D600"}).json()
    on = kim.get(f"{B}/members", params={"dept": "D600", "sub": "true"}).json()
    assert off["total"] == 0 and on["total"] == 5  # 오세훈 + 용접팀 넷
    assert on["rows"][0]["emp_no"] == "170031"  # 부서 순서: 생산관리팀이 먼저


def test_members_without_dept_is_everyone_5_4(kim):  # 부서를 고르지 않으면 전사
    j = kim.get(f"{B}/members").json()
    assert j["dept"] is None and j["total"] == 23  # 시연 사원 20(인사 담당 백다은 포함) + 외부직원 3(송지호·구태오·정민규)


def test_members_paging_5_4(kim):  # `og.page_size`(50) 단위로 끊는다
    j = kim.get(f"{B}/members", params={"size": 8, "page": 3}).json()
    assert (j["total"], j["page"], j["page_size"], len(j["rows"])) == (23, 3, 8, 7)
    assert kim.get(f"{B}/members").json()["page_size"] == 50


def test_members_work_dept_badge_7_7(kim, db, row_emp):  # 7.7: 근무부서가 다르면 근무부서에도 `근무` 배지로 한 번 더 보인다
    _apply(db, "employees", row_emp("T50001", "파견자", dept="D120", work_dept="D630", grade="사원", duty="팀원"))
    at_work = {r["emp_no"]: r for r in kim.get(f"{B}/members", params={"dept": "D630"}).json()["rows"]}
    assert at_work["T50001"]["badges"] == ["근무"] and at_work["T50001"]["dept_name"] == "재무팀"
    at_home = {r["emp_no"]: r for r in kim.get(f"{B}/members", params={"dept": "D120"}).json()["rows"]}
    assert at_home["T50001"]["badges"] == []  # 소속 부서에는 배지 없이
    everyone = kim.get(f"{B}/members").json()["rows"]
    assert [r["emp_no"] for r in everyone].count("T50001") == 1  # 부서를 고르지 않으면 한 번만


def test_members_leave_badge_and_retired_hidden_7_7(kim, db, row_emp):  # 7.7: 재직·휴직은 보이고(휴직 배지), 퇴직자는 보이지 않는다
    _apply(db, "employees", row_emp("T50002", "휴직자", dept="D120", status="휴직"))
    _apply(db, "employees", row_emp("T50003", "퇴직자", dept="D120", status="퇴직"))
    rows = {r["emp_no"]: r for r in kim.get(f"{B}/members", params={"dept": "D120"}).json()["rows"]}
    assert rows["T50002"]["badges"] == ["휴직"] and "T50003" not in rows


def test_members_hidden_dept_excluded_from_sub_but_open_directly_7_7(kim, db):  # 숨긴 부서는 아래 부서 펼치기에서 빠진다(직접 열면 열림)
    with db() as s:
        s.scalars(select(OgDept).where(OgDept.dept_cd == "D630")).one().gw_hide_yn = True
    sub = kim.get(f"{B}/members", params={"dept": "D600", "sub": "true"}).json()
    assert sub["total"] == 1
    assert kim.get(f"{B}/members", params={"dept": "D630"}).json()["total"] == 4
    assert kim.get(f"{B}/members", params={"dept": "NOPE"}).status_code == 404


def test_members_external_switch_5_4(kim, db):  # og.show_external를 끄면 외부직원이 보이지 않는다
    from gw.modules.sy.services import env_set

    with db() as s:
        env_set("og.show_external", "0", session=s)
    assert kim.get(f"{B}/members", params={"dept": "D630"}).json()["total"] == 3


# ---------------------------------------------------------------- 검색

def test_search_min_two_chars_7_7(kim):  # 7.7: 두 글자 이상. 한 글자는 422
    r = kim.get(f"{B}/search", params={"q": "정"})
    assert r.status_code == 422 and "두 글자" in r.json()["message"]
    assert kim.get(f"{B}/search", params={"q": " 정 "}).status_code == 422
    assert kim.get(f"{B}/search").status_code == 422
    j = kim.get(f"{B}/search", params={"q": "정민"}).json()
    assert j["total"] == 2 and j["rows"][0]["label"] == "정민아 부장"  # 외부직원 정민규도 이름에 든다


def test_search_fields_and_hidden_dept_7_7(kim, db):  # 이름·사번·이메일 앞부분·부서명. 숨긴 부서의 사람은 검색으로 찾힌다
    names = lambda q, **p: [r["name"] for r in kim.get(f"{B}/search", params={"q": q, **p}).json()["rows"]]  # noqa: E731
    assert names("doyun") == ["김도윤"] and names("1500") == ["김도윤"] and names("구매팀") == ["노은정", "이하늘"]
    with db() as s:
        s.scalars(select(OgDept).where(OgDept.dept_cd == "D630")).one().gw_hide_yn = True
    assert names("박서준") == ["박서준"]
    assert names("김도", dept="D300") == ["김도윤"] and names("김도", dept="D300", sub="false") == []


def test_search_shows_external_badge_5_4(kim):  # 외부직원도 검색에는 보이고 `외부` 표시
    r = kim.get(f"{B}/search", params={"q": "송지호"}).json()["rows"]
    assert len(r) == 1 and r[0]["badges"] == ["외부"] and r[0]["is_external"]


# ---------------------------------------------------------------- 사원 상세

def test_emp_detail_5_4(kim):  # 5.4 사원 상세 창: 이름 직위(직책), 부서, 직무, 이메일, 사내전화
    j = kim.get(f"{B}/emp/150012").json()
    assert j["label_full"] == "김도윤 대리(팀원)" and j["job"] == "PM" and j["dept_path"] == ["전사", "사업관리본부", "PM팀"]
    assert j["work_dept"] is None and j["notice"] is None and j["ext_company_name"] is None  # 근무부서가 같으면 비운다
    assert j["email"] == "doyun.kim@example.local"


def test_emp_detail_external_7_17(kim):  # 7.17: 송지호 - 소속업체와 "결재선에 넣을 수 없는 외부직원입니다"
    j = kim.get(f"{B}/emp/X250031").json()
    assert j["notice"] == "결재선에 넣을 수 없는 외부직원입니다" and j["ext_company_name"] == "한울산업(주)"
    assert j["label_full"] == "송지호" and j["badges"] == ["외부"]
    assert j["work_dept"] is None and j["dept_name"] == "용접팀"  # ERP가 부서코드도 `D630`으로 보낸다(근무부서와 같으면 비운다)


def test_emp_detail_work_dept_when_different_5_4(kim, db, row_emp):  # 근무부서가 다를 때만 근무부서를 보인다
    _apply(db, "employees", row_emp("T50010", "파견자", dept="D120", work_dept="D630"))
    j = kim.get(f"{B}/emp/T50010").json()
    assert j["work_dept"] == {"dept_cd": "D630", "dept_name": "용접팀"} and j["dept_name"] == "재무팀"


def test_emp_detail_hidden_for_retired_and_unknown_7_7(kim, db, row_emp):  # 퇴직자·없는 사번은 404
    _apply(db, "employees", row_emp("T50011", "퇴직자", status="퇴직"))
    assert kim.get(f"{B}/emp/T50011").status_code == 404 and kim.get(f"{B}/emp/NOPE").status_code == 404


# ---------------------------------------------------------------- 사용 기록

def test_view_logs_only_counts_5_4(kim, db):  # 5.4 규칙: 조회는 프로그램 사용 기록에 건수만 남긴다
    with db() as s:
        seq = s.scalars(select(SyProgram.program_seq).where(SyProgram.program_id == "01-04")).one()
        n0 = s.scalar(select(func.count()).select_from(SyProgUseLog).where(SyProgUseLog.program_seq == seq))
    kim.get(f"{B}/members", params={"dept": "D630"})
    kim.get(f"{B}/search", params={"q": "정민"})
    with db() as s:
        logs = list(s.scalars(select(SyProgUseLog).where(SyProgUseLog.program_seq == seq).order_by(SyProgUseLog.log_seq)))
        assert len(logs) == n0 + 2
        assert [x.row_count for x in logs[-2:]] == [4, 2]
        assert all("정민아" not in (x.params_summary or "") and "@" not in (x.params_summary or "") for x in logs[-2:])
