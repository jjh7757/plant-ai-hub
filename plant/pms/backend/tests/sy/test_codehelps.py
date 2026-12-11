"""01 코드도움 `biz_unit`·`dept`·`user`·`group` (5.0절 사용자 선택 창, 8.5절 협력업체 계정 범위)."""

import json

from sqlalchemy import select

from plant_common.codes import code

from pms.lookups import LOOKUPS, fill_help
from pms.modules.sy.models import SyBizUnit, SyDept, SyRoleGroup, SyUser

H = "/api/v1/pms/sy/codehelp"
PARTNER_SCREEN = "02-01"  # 협력업체가 여는 화면(프로젝트 센터)


def help_(c, kind, q="", program_id=None, **ctx):
    """`program_id`: 협력업체 계정은 코드도움을 쓰는 화면을 밝혀야 한다(공용 화면 틀, 화면-정의-규격 2.7절)."""
    params = {"q": q, "ctx": json.dumps(ctx)} if ctx else {"q": q}
    if program_id:
        params["program_id"] = program_id
    r = c.get(f"{H}/{kind}", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def names(res, col):
    return [r[col] for r in res["rows"]]


# ---------------------------------------------------------------- biz_unit

def test_5_0_biz_unit_help_lists_active_units_only(admin, make_dept, db):
    make_dept("CH1", "코드도움부서")  # 사업부 T1(시험사업부)을 만든다
    res = help_(admin, "biz_unit", "시험사업부")
    assert [c["name"] for c in res["columns"]] == ["biz_unit_cd", "biz_unit_nm"] and res["value"] == "biz_unit_seq"
    row = next(r for r in res["rows"] if r["biz_unit_cd"] == "T1")
    assert row["biz_unit_nm"] == "시험사업부" and isinstance(row["biz_unit_seq"], int)
    with db() as s:
        s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd == "T1")).one().use_yn = False
    assert "T1" not in names(help_(admin, "biz_unit", "시험사업부"), "biz_unit_cd")  # 사용 안 하는 것은 새 입력에 내지 않는다
    assert "T1" in names(help_(admin, "biz_unit", "시험사업부", include_unused=True), "biz_unit_cd")


# ---------------------------------------------------------------- dept

def test_5_0_dept_help_searches_name_and_code_and_hides_closed(admin, make_dept, db):
    d1 = make_dept("CHD1", "코드도움팀")
    d2 = make_dept("CHD2", "끝난팀")
    with db() as s:
        s.get(SyDept, d2).use_yn = False
    by_name = help_(admin, "dept", "코드도움팀")
    assert [r["dept_seq"] for r in by_name["rows"]] == [d1]
    assert by_name["rows"][0]["dept_cd"] == "CHD1" and by_name["rows"][0]["dept_nm"] == "코드도움팀"
    assert [r["dept_seq"] for r in help_(admin, "dept", "CHD")["rows"]] == [d1]  # 코드로도 찾는다. 종료 부서는 안 나온다
    assert {r["dept_seq"] for r in help_(admin, "dept", "CHD", include_unused=True)["rows"]} == {d1, d2}


def test_5_0_fill_help_uses_registered_kinds(db, make_dept):
    d = make_dept("CHD3", "채움팀")
    assert {"biz_unit", "dept", "user", "group"} <= set(LOOKUPS)
    with db() as s:
        rows = fill_help(s, [{"owner_group_seq": s.scalars(select(SyRoleGroup.group_seq).where(SyRoleGroup.group_cd == "PM")).one(),
                              "dept_seq": d}], "dept_seq", "dept")
        assert rows[0]["dept_cd"] == "CHD3" and rows[0]["dept_nm"] == "채움팀"
        rows = fill_help(s, rows, "owner_group_seq", "group")
        assert rows[0]["owner_group_cd"] == "PM" and rows[0]["owner_group_nm"] == "PM"


# ---------------------------------------------------------------- user

def test_5_0_user_help_columns_and_row_fields(admin, make_user, make_dept):
    d = make_dept("CHU1", "사용자도움팀")
    make_user("chu01", ["GENERAL"], name="가나다", dept_seq=d)
    res = help_(admin, "user", "가나다")
    assert res["value"] == "user_seq"
    assert [c["label"] for c in res["columns"]] == ["이름", "직급", "부서"]
    (row,) = res["rows"]
    assert row["user_no"] == "chu01" and row["user_nm"] == "가나다" and row["dept_nm"] == "사용자도움팀"  # 칸 이름 규칙: user_no·user_nm
    assert row["user_label"] == "가나다" and row["dept_seq"] == d


def test_5_0_user_help_searches_name_empno_and_dept(admin, make_user, make_dept):
    d = make_dept("CHU2", "검색전용부")
    make_user("chu02", ["GENERAL"], name="라마바", dept_seq=d)
    assert names(help_(admin, "user", "라마바"), "user_no") == ["chu02"]
    assert names(help_(admin, "user", "chu02"), "user_no") == ["chu02"]  # 사번
    assert names(help_(admin, "user", "검색전용부"), "user_no") == ["chu02"]  # 부서 이름


def test_5_0_user_help_only_active_employed_internal_by_default(admin, make_user, db):
    make_user("chu03", ["GENERAL"], name="활동중")
    make_user("chu04", ["GENERAL"], name="활동중잠김")
    make_user("chu05", ["GENERAL"], name="활동중퇴직")
    make_user("chu06", ["PARTNER"], name="활동중협력", kind="협력업체")
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "chu04")).one().acct_status_cd = code("1006", "잠김")
        s.scalars(select(SyUser).where(SyUser.login_id == "chu05")).one().emp_status_cd = code("1001", "퇴직")
    assert names(help_(admin, "user", "활동중"), "user_no") == ["chu03"]
    # 협력업체 포함: 이름 뒤에 소속업체
    both = help_(admin, "user", "활동중", include_partner=True)
    assert sorted(names(both, "user_no")) == ["chu03", "chu06"]
    partner = next(r for r in both["rows"] if r["user_no"] == "chu06")
    assert partner["user_label"] == "활동중협력 (시험비파괴검사(주))" and partner["user_nm"] == "활동중협력"


def test_5_0_user_help_hides_system_accounts(admin):
    assert help_(admin, "user", "pmsadmin")["rows"] == []
    assert help_(admin, "user", "SYSTEM")["rows"] == []


def test_5_0_user_help_filters_by_dept_and_subdepts(admin, make_user, make_dept, db):
    top, sub = make_dept("CHU7", "상위도움부"), make_dept("CHU8", "하위도움부")
    with db() as s:
        s.get(SyDept, sub).up_dept_seq = top
    make_user("chu07", ["GENERAL"], name="상위사람", dept_seq=top)
    make_user("chu08", ["GENERAL"], name="하위사람", dept_seq=sub)
    assert names(help_(admin, "user", "", dept_seq=top), "user_no") == ["chu07"]
    assert sorted(names(help_(admin, "user", "", dept_seq=top, include_sub=True), "user_no")) == ["chu07", "chu08"]


# 8.5 협력업체 계정은 자기 프로젝트 밖 사람이 새지 않게 전체 목록을 받지 못한다
def test_8_5_user_help_is_empty_for_partner_accounts(make_user, login_as):
    make_user("chu09", ["GENERAL"], name="내부직원")
    make_user("chp09", ["PARTNER"], kind="협력업체")
    c = login_as("chp09")
    assert c.get(f"{H}/user", params={"q": "내부직원"}).status_code == 403  # 화면을 밝히지 않으면 거절
    assert help_(c, "user", "내부직원", PARTNER_SCREEN)["rows"] == []
    assert help_(c, "user", "내부직원", PARTNER_SCREEN, include_partner=True)["rows"] == []
    assert names(help_(login_as_internal(login_as, make_user), "user", "내부직원"), "user_no") == ["chu09"]


def login_as_internal(login_as, make_user):
    make_user("chu10", ["GENERAL"])
    return login_as("chu10")


# ---------------------------------------------------------------- group

def test_5_0_group_help_lists_active_groups(admin, db):
    res = help_(admin, "group")
    assert [c["label"] for c in res["columns"]] == ["그룹코드", "그룹명"]
    assert {"SYSADMIN", "GENERAL", "PARTNER"} <= set(names(res, "group_cd"))
    assert all("group_nm" in r for r in res["rows"])
    assert names(help_(admin, "group", "보안"), "group_cd") == ["AUDIT"]
    with db() as s:
        s.scalars(select(SyRoleGroup).where(SyRoleGroup.group_cd == "AUDIT")).one().use_yn = False
    assert help_(admin, "group", "보안")["rows"] == []
    assert names(help_(admin, "group", "보안", include_unused=True), "group_cd") == ["AUDIT"]


def test_perm_4_group_help_is_empty_for_partner_accounts_but_dept_and_biz_unit_stay(make_user, make_dept, login_as):
    """# 권한 점검 4: 권한그룹 도움은 협력업체에게 빈 목록(내부 사용자는 그대로). 부서·사업부 도움은 협력업체가 여는 02-01·02-06의 조회조건이라 그대로 둔다."""
    make_dept("CHP4", "협력도움부서")
    make_user("chp41", ["PARTNER"], kind="협력업체")
    make_user("chi41", ["GENERAL"])
    p, i = login_as("chp41"), login_as("chi41")
    assert help_(p, "group", "", PARTNER_SCREEN)["rows"] == []
    assert "SYSADMIN" in names(help_(i, "group", "SYSADMIN"), "group_cd")
    assert help_(p, "dept", "CHP4", PARTNER_SCREEN)["rows"] != [] and help_(p, "biz_unit", "", PARTNER_SCREEN)["rows"] != []
