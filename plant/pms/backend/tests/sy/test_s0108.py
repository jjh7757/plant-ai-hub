"""01-08 코드 관리 (5.8절 규칙 1~5, 3.1·3.2절)."""

from sqlalchemy import select

from plant_common import codes
from plant_common.codes import code

from pms.modules.sy.models import SyCode, SyCodeMajor, SyUser
from pms.modules.sy.seed.s100_codes import Major, Minor, add_majors

P = "/api/v1/pms/sy/01-08"


def majors(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["majors"]["rows"]


def pick(c, major_cd, **cond):
    r = c.post(f"{P}/query", json={"cond": cond, "key": {"major_cd": major_cd}, "from": "majors"})
    assert r.status_code == 200, r.text
    return r.json()


def minors(c, major_cd):
    return pick(c, major_cd)["sheets"]["minors"]["rows"]


def save(c, major_cd, rows):
    return c.post(f"{P}/save", json={"head": {"major_cd": major_cd}, "sheets": {"minors": rows}})


def new(name, **kw):
    return {"_state": "A", "code_name": name, "use_yn": True, **kw}


def edit(c, major_cd, cd, **kw):
    r = next(x for x in minors(c, major_cd) if x["code_cd"] == cd)
    return {**r, **kw, "_state": "U"}


def mk(db, major, name, minors_, **kw):
    with db() as s:
        add_majors(s, [Major(major, name, minors_, **kw)])


def raw_code(db, cd, major, name):
    with db() as s:
        s.add(SyCode(code_cd=cd, major_cd=major, code_name=name, sort_no=999, use_yn=True))


# ---------------------------------------------------------------- 정의·조회

def test_5_8_definition_matches_the_design(admin):
    df = admin.get(f"{P}/def").json()["def"]
    assert (df["name"], df["menu_cd"]) == ("코드 관리", "SET05")
    assert [c["label"] for c in df["cond"]] == ["담당 문서", "대분류명"]
    cols = {s["id"]: [c["label"] for c in s["columns"] if not c.get("hidden")] for s in df["sheets"]}
    assert cols["majors"] == ["대분류", "대분류명", "담당 문서", "고정", "시스템", "외부 원천", "비고"]
    assert cols["minors"] == ["코드", "코드명", "순서", "사용", "ERP 코드", "숫자값", "비고"]
    assert df["layout"]["left"] == ["majors"] and df["sheets"][0]["select_query"] is True
    assert admin.get("/api/v1/pms/sy/menu").json()["menu"] and "SET05:01-08" in str(admin.get("/api/v1/pms/sy/menu").json())


def test_5_8_left_list_conditions_and_right_detail(admin):
    rows = majors(admin)
    row = next(r for r in rows if r["major_cd"] == "1006")
    assert (row["major_name"], row["owner_doc"], row["fixed_yn"], row["system_yn"], row["ext_source"]) == ("계정상태", "01", True, True, None)
    assert next(r for r in rows if r["major_cd"] == "1003")["ext_source"] == "ERP 2004"
    assert {r["owner_doc"] for r in majors(admin, owner_doc="01")} == {"01"}
    assert [r["major_cd"] for r in majors(admin, major_name="계정상태")] == ["1006"]
    res = pick(admin, "1006")
    assert set(res["sheets"]) == {"minors"} and res["head"]["major_name"] == "계정상태" and res["head"]["fixed_yn"] is True
    assert [(r["code_cd"], r["code_name"]) for r in res["sheets"]["minors"]["rows"]] == [("1006001", "사용"), ("1006002", "잠김"), ("1006003", "중지")]
    assert next(r for r in minors(admin, "1008") if r["code_name"] == "대외비")["num_val"] == 3
    assert admin.post(f"{P}/query", json={"cond": {}, "key": {"major_cd": "0000"}}).status_code == 404


def test_5_8_only_settings_menu_holders_open_it(make_user, login_as):
    make_user("cd01", ["GENERAL"])
    c = login_as("cd01")
    assert c.get(f"{P}/def").status_code == 403 and c.post(f"{P}/query", json={}).status_code == 403
    assert save(c, "1006", [new("가")]).status_code == 403


# ---------------------------------------------------------------- 규칙 1 대분류는 새로 만들지 않는다

def test_5_8_1_majors_cannot_be_created_here(admin, db):
    n = len(majors(admin))
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"majors": [{"_state": "A", "major_cd": "1999", "major_name": "몰래"}]}})
    assert r.status_code == 422  # 화면 틀이 row_add=False를 강제한다(전에는 조용히 버렸다)
    assert len(majors(admin)) == n
    with db() as s:
        assert s.get(SyCodeMajor, "1999") is None


# ---------------------------------------------------------------- 규칙 2 고정·시스템

def test_5_8_2_fixed_major_rejects_add_and_delete(admin, db):
    r = save(admin, "1006", [new("새 상태")])
    assert r.status_code == 409 and "고정 대분류" in r.json()["message"]
    r = save(admin, "1006", [{**edit(admin, "1006", "1006003"), "_state": "D"}])
    assert r.status_code == 409
    assert [x["code_name"] for x in minors(admin, "1006")] == ["사용", "잠김", "중지"]


def test_5_8_2_fixed_nonsystem_major_can_rename_and_reorder_but_not_add(admin, db):
    mk(db, "1990", "시험 고정", ["가", "나"], fixed=True, system=False)
    r = save(admin, "1990", [edit(admin, "1990", "1990001", code_name="가나", sort_no=7, remark="바꿈")])
    assert r.status_code == 200, r.text
    row = next(x for x in minors(admin, "1990") if x["code_cd"] == "1990001")
    assert (row["code_name"], row["sort_no"], row["remark"]) == ("가나", 7, "바꿈")
    assert save(admin, "1990", [new("다")]).status_code == 409


def test_5_8_2_system_major_cannot_rename_but_may_turn_use_off(admin, db):
    r = save(admin, "1006", [edit(admin, "1006", "1006002", code_name="걸림")])
    assert r.status_code == 409 and "코드명" in r.json()["message"]
    assert code("1006", "잠김") == "1006002"
    # 이름이 같은 채로 순서·사용·비고를 고치는 것은 된다
    assert save(admin, "1006", [edit(admin, "1006", "1006002", sort_no=9, remark="메모")]).status_code == 200
    assert next(x for x in minors(admin, "1006") if x["code_cd"] == "1006002")["remark"] == "메모"


def test_5_8_2_system_major_numeric_value_is_locked(admin):
    r = save(admin, "1008", [edit(admin, "1008", "1008003", num_val=1)])
    assert r.status_code == 409 and "숫자값" in r.json()["message"]
    assert next(x for x in minors(admin, "1008") if x["code_name"] == "대외비")["num_val"] == 3


# ---------------------------------------------------------------- 규칙 3 다음 번호와 999 건너뛰기

def test_5_8_3_next_number_in_a_plain_major(admin, db):
    mk(db, "1991", "시험 일반", ["가", "나"])
    r = save(admin, "1991", [new("다"), new("라", sort_no=50)])
    assert r.status_code == 200, r.text
    rows = {x["code_name"]: x for x in minors(admin, "1991")}
    assert (rows["다"]["code_cd"], rows["라"]["code_cd"]) == ("1991003", "1991004")  # 저장 때 다음 번호
    assert rows["라"]["sort_no"] == 50
    assert code("1991", "다") == "1991003"  # 코드 캐시가 비워져 바로 쓸 수 있다


def test_5_8_3_number_skips_the_999_other_slot(admin, db):
    """03의 `3060 Over-run 원인`처럼 끝 번호 999(기타)가 있는 대분류에는 999를 뺀 가장 큰 번호 + 1."""
    before = minors(admin, "3060")
    assert any(x["code_cd"] == "3060999" for x in before)  # 끝 번호 999(기타)가 이미 있다
    top = max(int(x["code_cd"][4:]) for x in before if x["code_cd"] != "3060999")
    assert next(r for r in majors(admin) if r["major_cd"] == "3060")["fixed_yn"] is False
    r = save(admin, "3060", [new("시험 원인 하나"), new("시험 원인 둘")])
    assert r.status_code == 200, r.text
    rows = {x["code_name"]: x["code_cd"] for x in minors(admin, "3060")}
    assert rows["시험 원인 하나"] == f"3060{top + 1:03d}" and rows["시험 원인 둘"] == f"3060{top + 2:03d}"
    assert "3060999" in rows.values()  # 기타 자리는 그대로다


def test_5_8_3_number_skips_999_in_a_test_major_too(admin, db):
    mk(db, "1992", "시험 기타", ["가", "나"])
    raw_code(db, "1992999", "1992", "기타")
    assert save(admin, "1992", [new("다")]).status_code == 200
    assert {x["code_name"]: x["code_cd"] for x in minors(admin, "1992")} == {"가": "1992001", "나": "1992002", "다": "1992003", "기타": "1992999"}


def test_5_8_3_over_998_is_refused(admin, db):
    mk(db, "1993", "시험 한계", ["가"])
    raw_code(db, "1993998", "1993", "끝 하나 앞")
    raw_code(db, "1993999", "1993", "기타")
    r = save(admin, "1993", [new("넘침")])
    assert r.status_code == 409 and "998" in r.json()["message"]
    assert [x["code_cd"] for x in minors(admin, "1993")] == ["1993001", "1993998", "1993999"]


def test_5_8_3_duplicate_name_is_422(admin, db):
    mk(db, "1994", "시험 중복", ["가"])
    r = save(admin, "1994", [new("가")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "code_name" and r.json()["errors"][0]["row"] == 0
    r = save(admin, "1994", [new("나"), new("나")])  # 같은 저장 안의 중복도
    assert r.status_code == 422 and r.json()["errors"][0]["row"] == 1
    assert [x["code_name"] for x in minors(admin, "1994")] == ["가"]


def test_5_8_3_turn_use_off_instead_of_deleting(admin, db):
    mk(db, "1995", "시험 사용", ["가", "나"])
    assert save(admin, "1995", [edit(admin, "1995", "1995002", use_yn=False)]).status_code == 200
    assert next(x for x in minors(admin, "1995") if x["code_cd"] == "1995002")["use_yn"] is False
    assert [c["use_yn"] for c in admin.get("/api/v1/pms/sy/codes/1995").json()] == [True, False]


def test_5_8_3_unused_code_can_be_deleted_used_code_cannot(admin, db):
    mk(db, "1996", "시험 삭제", ["안 쓰는 코드", "쓰는 코드"])
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.login_id == "pmsadmin")).one()
        u.grade_cd = "1996002"  # 다른 표의 코드 칸이 이 코드를 가리킨다(외래 키)
    r = save(admin, "1996", [{**edit(admin, "1996", "1996002"), "_state": "D"}])
    assert r.status_code == 409 and "이미 쓰인 코드" in r.json()["message"] and "사용을 끄십시오" in r.json()["message"]
    assert len(minors(admin, "1996")) == 2
    assert save(admin, "1996", [{**edit(admin, "1996", "1996001"), "_state": "D"}]).status_code == 200
    assert [x["code_cd"] for x in minors(admin, "1996")] == ["1996002"]
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "pmsadmin")).one().grade_cd = None
    codes.invalidate()


def test_5_8_3_row_of_another_major_is_refused(admin, db):
    mk(db, "1997", "시험 다른", ["가"])
    r = save(admin, "1997", [edit(admin, "1006", "1006001", remark="남의 것")])
    assert r.status_code == 404


def test_5_8_save_is_one_transaction(admin, db):
    mk(db, "1998", "시험 묶음", ["가"])
    r = save(admin, "1998", [new("나"), {**edit(admin, "1998", "1998001"), "_state": "D", "code_cd": "1998777"}])
    assert r.status_code == 404
    assert [x["code_name"] for x in minors(admin, "1998")] == ["가"]


# ---------------------------------------------------------------- 규칙 4 외부 원천 대분류

def test_5_8_4_external_source_erp_code_is_read_only(admin, db):
    with db() as s:
        add_majors(s, [Major("1003", "직급", [Minor("시험직급", ext_cd="ZZ9")], fixed=False, system=False, ext_source="ERP 2004")])
    cd = next(x["code_cd"] for x in minors(admin, "1003") if x["code_name"] == "시험직급")
    r = save(admin, "1003", [edit(admin, "1003", cd, ext_cd="ZZ8")])
    assert r.status_code == 409 and "ERP 코드" in r.json()["message"]
    r = save(admin, "1003", [new("손으로 만든 직급", ext_cd="QQ1")])
    assert r.status_code == 409
    # 이름·순서 같은 다른 칸은 고칠 수 있고, ERP 코드 없이 사람이 더할 수도 있다
    assert save(admin, "1003", [edit(admin, "1003", cd, code_name="시험직급(바뀜)")]).status_code == 200
    row = next(x for x in minors(admin, "1003") if x["code_cd"] == cd)
    assert row["code_name"] == "시험직급(바뀜)" and row["ext_cd"] == "ZZ9"
    assert save(admin, "1003", [new("손으로 만든 직급")]).status_code == 200


# ---------------------------------------------------------------- 규칙 5 문서가 고칠 수 있다고 한 대분류는 고정을 끈 채

def test_5_8_5_non_fixed_seed_majors_accept_new_minors(admin, db):
    unfixed = [r for r in majors(admin) if not r["fixed_yn"] and not r["system_yn"] and not r["ext_source"]]
    assert unfixed, "업무 문서가 고칠 수 있다고 한 대분류가 하나는 있어야 한다"
    mj = unfixed[0]["major_cd"]
    assert save(admin, mj, [new("시험으로 더한 값")]).status_code == 200
    assert any(x["code_name"] == "시험으로 더한 값" for x in minors(admin, mj))
