"""01-07 메뉴 관리 (5.7절 규칙 1~6, 7.1절 2·4, 8.1·8.5절)."""

from sqlalchemy import select

from plant_common.codes import code, code_name

from pms.modules.sy.models import SyAuditLog, SyMenu, SyMenuAuth, SyRoleGroup
from pms.modules.sy.seed.s110_groups import add_group

from ..testscreens import add_test_menus

P = "/api/v1/pms/sy/01-07"
T9 = "/api/v1/pms/sy/T9-01"


def q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["menus"]


def row(c, cd, **cond):
    return next(r for r in q(c, **cond)["rows"] if r["menu_cd"] == cd)


def col(db, cd):
    with db() as s:
        return "g%d" % s.scalars(select(SyRoleGroup.group_seq).where(SyRoleGroup.group_cd == cd)).one()


def save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"menus": rows}})


def chg(c, cd, **kw):
    return save(c, [{**row(c, cd), **kw, "_state": "U"}])


def audits(db, label=None):
    with db() as s:
        rows = s.scalars(select(SyAuditLog)).all()
        return [r for r in rows if code_name(r.event_cd) == "메뉴권한변경" and (label is None or r.target_label == label)]


# ---------------------------------------------------------------- 정의·조회

def test_5_7_definition_and_group_columns_come_from_the_response(admin, db):
    df = admin.get(f"{P}/def").json()["def"]
    assert (df["name"], df["menu_cd"], df["buttons"]) == ("메뉴 관리", "SET04", ["query", "save"])
    assert [c["label"] for c in df["cond"]] == ["메뉴구분", "담당 문서", "차수"]
    assert [c["label"] for c in df["sheets"][0]["columns"] if not c.get("hidden")] == [
        "메뉴명", "메뉴코드", "메뉴구분", "주소", "화면 ID", "담당 문서", "차수", "순서", "사용"]
    sh = q(admin)
    labels = [c["label"] for c in sh["columns"] if c["name"].startswith("g")]
    assert labels[:7] == ["시스템 관리자", "임원", "PMO", "PM", "일반", "협력업체", "보안감사"]  # 그룹 순서대로
    # 그룹이 늘면 열도 는다(조회 응답의 columns)
    with db() as s:
        add_group(s, "TSTMA", "추가그룹", "참여 프로젝트")
    assert [c["label"] for c in q(admin)["columns"] if c["name"].startswith("g")][-1] == "추가그룹"


def test_5_7_tree_rows_and_values(admin, db):
    sh = q(admin)
    rows = sh["rows"]
    names = [r["menu_cd"] for r in rows]
    assert names.index("DSH") < names.index("DSH01") < names.index("PRJ")  # 1단계 > 2단계 순서
    assert row(admin, "DSH")["level"] == 1 and row(admin, "DSH01")["level"] == 2
    assert row(admin, "DSH01")["tree_name"].startswith("　") and not row(admin, "DSH")["tree_name"].startswith("　")
    r = row(admin, "PRJ05")
    assert (r["menu_kind_cd_nm"], r["url"], r["screen_id"], r["owner_doc"], r["phase"], r["use_yn"]) == (
        "좌측 메뉴", "/cost", "06-06", "06", 1, True)
    pm, gen, sa = col(db, "PM"), col(db, "GENERAL"), col(db, "SYSADMIN")
    assert r[pm] is True and r[gen] is False and r[sa] is False  # 시스템 관리자는 원가를 보지 않는다(8.1절)
    assert row(admin, "PRJ")[pm] is None  # 1단계 행에는 체크가 없다
    assert row(admin, "SET13")[sa] is True


def test_5_7_query_conditions(admin):
    docs = {r["owner_doc"] for r in q(admin, owner_doc="02")["rows"] if r["level"] == 2}
    assert docs == {"02"}
    only2 = q(admin, phase="2")["rows"]
    assert only2 and all(r["phase"] == 2 for r in only2 if r["level"] == 2)
    tops = [r["menu_cd"] for r in only2 if r["level"] == 1]
    assert "DSH" in tops and "SET" not in tops  # 걸린 2단계가 없는 1단계 행은 안 나온다
    kind = q(admin, menu_kind_cd=code("1012", "설정"))["rows"]
    assert {r["menu_cd"] for r in kind if r["level"] == 1} == {"SET"} and all(r["menu_kind_cd_nm"] == "설정" for r in kind)


def test_7_1_only_settings_menu_holders_open_it(make_user, login_as):
    make_user("g701", ["GENERAL"])
    c = login_as("g701")
    assert c.get(f"{P}/def").status_code == 403 and c.post(f"{P}/query", json={}).status_code == 403
    assert save(c, []).status_code == 403


# ---------------------------------------------------------------- 규칙 1 순서·사용·체크만

def test_5_7_1_sort_and_use_can_change_and_are_audited(admin, db):
    assert chg(admin, "DSH02", sort_no=9, use_yn=True).status_code == 200
    assert row(admin, "DSH02")["sort_no"] == 9
    assert audits(db, "DSH02")[-1].after_val == '{"sort_no": 9}'
    assert chg(admin, "DSH02", use_yn=True).status_code == 200
    assert chg(admin, "DSH02", use_yn=False).status_code == 200
    assert row(admin, "DSH02")["use_yn"] is False and audits(db, "DSH02")[-1].after_val == '{"use_yn": false}'
    assert chg(admin, "DSH02", sort_no="abc").status_code == 422


def test_5_7_1_other_columns_are_ignored_and_rows_cannot_be_added_or_deleted(admin, db):
    assert chg(admin, "DSH01", url="/hacked", screen_id="99-99", menu_name="바꾼 이름", owner_doc="01", phase=2).status_code == 200
    r = row(admin, "DSH01")
    assert (r["url"], r["screen_id"], r["owner_doc"], r["phase"]) == ("/dashboard/total", "06-01", "06", 1)
    assert "바꾼" not in r["tree_name"]
    assert save(admin, [{**row(admin, "DSH01"), "_state": "D"}]).status_code == 422  # 화면 틀이 막는다
    assert save(admin, [{**row(admin, "DSH01"), "menu_cd": "NEW01", "_state": "A"}]).status_code == 422


# ---------------------------------------------------------------- 규칙 2~4 체크 칸

def test_5_7_2_sysadmin_column_is_locked_under_settings(admin, db):
    sa = col(db, "SYSADMIN")
    r = chg(admin, "SET04", **{sa: False})
    assert r.status_code == 409 and "풀 수 없습니다" in r.json()["message"]
    assert row(admin, "SET04")[sa] is True
    # 설정 밖에서는 풀고 다시 줄 수 있다
    assert chg(admin, "DSH01", **{sa: False}).status_code == 200 and row(admin, "DSH01")[sa] is False
    assert chg(admin, "DSH01", **{sa: True}).status_code == 200 and row(admin, "DSH01")[sa] is True


def test_5_7_3_partner_column_only_on_partner_ok_menus(admin, db):
    pt = col(db, "PARTNER")
    assert row(admin, "PRJ01")[pt] is True  # partner_ok
    assert row(admin, "PRJ05")[pt] is False
    r = chg(admin, "PRJ05", **{pt: True})
    assert r.status_code == 409 and "협력업체" in r.json()["message"]
    assert row(admin, "PRJ05")[pt] is False
    assert chg(admin, "PRJ01", **{pt: False}).status_code == 200 and row(admin, "PRJ01")[pt] is False


def test_5_7_4_level_one_rows_take_no_check(admin, db):
    gen = col(db, "GENERAL")
    r = chg(admin, "PRJ", **{gen: True})
    assert r.status_code == 409 and "1단계" in r.json()["message"]
    with db() as s:
        top = s.scalars(select(SyMenu).where(SyMenu.menu_cd == "PRJ")).one()
        assert s.scalars(select(SyMenuAuth).where(SyMenuAuth.menu_seq == top.menu_seq)).first() is None
    # 1단계 행의 순서·사용은 바꿀 수 있다
    assert chg(admin, "PRJ", sort_no=45).status_code == 200


def test_5_7_5_project_inner_menus_are_in_the_table(admin, db):
    r = row(admin, "PIN03")
    assert r["level"] == 2 and r["tree_name"].endswith("팀 구성") and row(admin, "PIN")["level"] == 1
    assert r[col(db, "PM")] is True and r[col(db, "PARTNER")] is False  # PARTNER는 요약정보·작업·산출물만


# ---------------------------------------------------------------- 규칙 6 사용을 끄면 화면 API도 막힌다

def test_5_7_6_turning_use_off_blocks_menu_and_screen_api(admin, db, make_user, login_as):
    with db() as s:
        add_test_menus(s)
    make_user("g702", ["GENERAL"])
    c = login_as("g702")
    assert c.get(f"{T9}/def").status_code == 200
    assert "시험 화면 하나" in str(c.get("/api/v1/pms/sy/menu").json())
    assert chg(admin, "TST01", use_yn=False).status_code == 200
    assert c.get(f"{T9}/def").status_code == 403 and c.post(f"{T9}/query", json={"cond": {}}).status_code == 403
    assert "시험 화면 하나" not in str(c.get("/api/v1/pms/sy/menu").json())
    assert chg(admin, "TST01", use_yn=True).status_code == 200
    assert c.get(f"{T9}/def").status_code == 200


def test_7_1_2_unchecking_group_column_closes_the_screen_api(admin, db, make_user, login_as):
    with db() as s:
        add_test_menus(s)
    make_user("g703", ["GENERAL"])
    c = login_as("g703")
    gen = col(db, "GENERAL")
    assert row(admin, "TST01")[gen] is True and c.get(f"{T9}/def").status_code == 200
    assert chg(admin, "TST01", **{gen: False}).status_code == 200
    assert c.post(f"{T9}/query", json={"cond": {}}).status_code == 403
    (a,) = audits(db, "TST01 / GENERAL")
    assert '"granted": false' in a.after_val and '"granted": true' in a.before_val
    assert chg(admin, "TST01", **{gen: True}).status_code == 200 and c.post(f"{T9}/query", json={"cond": {}}).status_code == 200


def test_5_7_6_cannot_switch_off_the_menus_that_would_lock_out_the_admins(admin, db):
    for cd in ("SET03", "SET04"):
        r = chg(admin, cd, use_yn=False)
        assert r.status_code == 409 and "끌 수 없습니다" in r.json()["message"]
        assert row(admin, cd)["use_yn"] is True
    assert chg(admin, "SET13", use_yn=False).status_code == 200  # 그 밖의 설정 메뉴는 끌 수 있다


def test_5_7_whole_save_is_one_transaction(admin, db):
    gen, pm = col(db, "GENERAL"), col(db, "PM")
    ok = {**row(admin, "DSH04"), gen: True, "_state": "U"}
    bad = {**row(admin, "SET11"), col(db, "SYSADMIN"): False, "_state": "U"}
    assert save(admin, [ok, bad]).status_code == 409
    assert row(admin, "DSH04")[gen] is False  # 앞 행도 되돌려진다
