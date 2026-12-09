"""06-08 배정현황, 06-09 사용자 리스트, 06-10 사용자 배정현황 (06 5.3절, 7.8·7.12절, 8.1·8.2절): 정의·조회조건·가림·규칙(403·422). 계산은 `test_assign`(4.7절 견본)에서 본다."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.pj.models import WbTask
from pms.modules.sy.models import SyUser

from tests.pj.pjkit import assign as assign_task, mk, root
from tests.pj.screenkit import join, mkproj

from .test_assign import add_labor, world  # noqa: F401  (픽스처 `world`: 4.7절 견본 배정)

L = "/api/v1/pms/rp"
P8, P9, P10 = f"{L}/06-08", f"{L}/06-09", f"{L}/06-10"
JAN = {"period_from": "2027-01-01", "period_to": "2027-01-31"}


def q(c, base, cond=None):
    return c.post(f"{base}/query", json={"cond": cond or {}})


def tree(r):
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["tree"]["rows"]


# ---------------------------------------------------------------- 06-08 배정현황


def test_5_3_def_06_08(world, login_as):
    """# 06 5.3·8.1: 06-08 이름·메뉴코드 `PIN06`·틀로 못 그리는 타임라인(`custom`/`PmsAssignTimeline`)·조회조건·열 이름은 설계서 글자 그대로다."""
    d = login_as("aspm").get(f"{P8}/def").json()["def"]
    assert (d["name"], d["menu_cd"], d["kind"], d["component"], d["buttons"]) == ("배정현황", "PIN06", "custom", "PmsAssignTimeline", ["query"])
    assert [(f["label"], f.get("required", False)) for f in d["cond"]] == [("프로젝트", True), ("부서", False), ("조직 기준", False), ("이름", False), ("호기", False),
                                                                      ("진행중 작업만", False), ("기간", False), ("기간", False), ("기간 단위", False)]
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == [
        "작업명", "재직", "기간", "시작", "완료", "완료율", "단위(%)", "실적공수(MH)", "잠정", "작업 수", "지연", "부하율", "상태", "프로젝트명"]
    assert [j["id"] for j in d["jumps"]] == ["open_task"] and d["sheets"][0]["dblclick_jump"] == "open_task"
    assert {f["name"]: f.get("default") for f in d["cond"] if f.get("default") is not None} == {
        "org_basis": "현재 조직", "only_open": True, "period_from": "this_month", "period_to": "this_month", "scale": "일"}


def test_5_3_06_08_query_returns_the_sample_tree_and_head(world, login_as):
    """# 06 5.3·7.8·4.7: 견본 조건(2027-01, 2호기, 진행중 작업만)으로 부서 > 사람 > 작업 줄과 머리(기간·Today·조직 기준·공수 합·`잠정 포함`)."""
    r = q(login_as("aspm"), P8, {"pjt_seq": world["pjt"], "unit_seq": world["unit2"], "only_open": True, "scale": "주", **JAN})
    rows = tree(r)
    assert [(x["level"], x["kind"], x["name"]) for x in rows if x["kind"] in ("dept", "task")] == [
        (0, "dept", "생산관리팀 (1명)"), (2, "task", "4.5.2 [2호기] 고압 모듈 조립 (헤더 취부)"), (0, "dept", "용접팀 (4명)"), (2, "task", "4.5.3 [2호기] 고압 모듈 용접")]
    h = r.json()["head"]
    assert (h["pjt_seq"], h["pjt_no"], h["pjt_nm"], h["pjt_name"]) == (world["pjt"], "ASGN-001", "청솔복합 2단계 HRSG 제작", "청솔복합 2단계 HRSG 제작")
    assert (h["date_from"], h["date_to"], h["scale"], h["org_basis"], h["person_cnt"], h["mh_total"], h["has_provisional"]) == (
        "2027-01-01", "2027-01-31", "주", "현재 조직", 5, 236.0, True)
    assert h["today"] == clock.today().isoformat()
    t = next(x for x in rows if x["kind"] == "task" and x["task_seq"] == world["wld"])
    assert (t["plan_days"], t["plan_from"], t["done_rate"], t["unit_pct"], t["mh"], t["mh_prov"], t["status"]) == (67, "2026-12-21", 40.0, 100, 88.0, True, "진행중")
    assert t["bar"] == {"from": "2026-12-21", "to": "2027-02-25", "act_from": "2026-12-21", "fc_to": "2027-03-05", "done_rate": 40.0, "status": "진행중", "is_critical": False}


def test_5_3_06_08_conditions_open_only_unit_name_dept_and_org_basis(world, login_as):
    """# 06 5.3 조건: 진행중 작업만(기본 켬), 이름, 부서, 조직 기준. 잘못된 조직 기준·기간은 422."""
    c = login_as("aspm")
    names = lambda r: [x["name"] for x in tree(r) if x["kind"] == "task"]  # noqa: E731
    assert "4.5.1 [2호기] 가공품 검수" not in names(q(c, P8, {"pjt_seq": world["pjt"], **JAN}))  # 기본: 진행중 작업만
    assert "4.5.1 [2호기] 가공품 검수" in names(q(c, P8, {"pjt_seq": world["pjt"], "only_open": False, **JAN}))
    assert [x["user_seq"] for x in tree(q(c, P8, {"pjt_seq": world["pjt"], "user_name": "서준", **JAN})) if x["kind"] == "person"] == [world["park"]]
    assert {x["user_seq"] for x in tree(q(c, P8, {"pjt_seq": world["pjt"], "dept_seq": world["mgmt"], **JAN})) if x["kind"] == "person"} == {world["oh"]}
    assert tree(q(c, P8, {"pjt_seq": world["pjt"], "org_basis": "당시 조직", **JAN}))  # 당시 조직도 된다
    assert q(c, P8, {"pjt_seq": world["pjt"], "org_basis": "내일 조직"}).status_code == 422
    assert q(c, P8, {"pjt_seq": world["pjt"], "period_from": "2027-02-01", "period_to": "2027-01-01"}).status_code == 422


def test_7_12_06_08_closed_for_projects_the_viewer_cannot_see(world, login_as, make_user):
    """# 06 7.12·8.2: 못 보는 프로젝트는 403(첫 줄 `require_project`). 팀 구성원은 연다. 협력업체(`PARTNER`)는 메뉴 `PIN06`이 없어 화면 자체가 403."""
    make_user("as_stranger", ["GENERAL"])
    make_user("as_partner", ["PARTNER"], kind="협력업체")
    assert q(login_as("as_stranger"), P8, {"pjt_seq": world["pjt"], **JAN}).status_code == 403
    assert q(login_as("as_oh"), P8, {"pjt_seq": world["pjt"], **JAN}).status_code == 200
    assert q(login_as("as_partner"), P8, {"pjt_seq": world["pjt"], **JAN}).status_code == 403
    assert q(login_as("aspm"), P8, {}).status_code == 422  # 프로젝트 조건 필수


def test_5_3_06_08_jump_opens_the_02_task_detail_in_view_mode(world, login_as):
    """# 06 5.3: 작업 행을 누르면 02-07 작업 상세 창(읽기 전용 `view`). 작업이 아닌 줄(부서·사람)은 422. 배정은 02에서 고친다 — 이 화면은 저장하지 않는다(403)."""
    c = login_as("aspm")
    r = c.post(f"{P8}/jump/open_task", json={"rows": [{"kind": "task", "task_seq": world["wld"]}]})
    assert r.status_code == 200 and r.json() == {"program_id": "02-07", "key": {"task_seq": world["wld"], "mode": "view"}}
    assert c.post(f"{P8}/jump/open_task", json={"rows": [{"kind": "dept"}]}).status_code == 422
    assert c.post(f"{P8}/save", json={"head": None, "sheets": {}}).status_code == 403


# ---------------------------------------------------------------- 06-09 사용자 리스트


@pytest.fixture()
def people(world, db, make_user, make_dept):
    """4.7절 견본의 사람들에 휴직자·협력업체 직원·이번 달 공수를 더한다."""
    today = clock.today()
    with db() as s:
        s.get(SyUser, world["w2"]).emp_status_cd = code("1001", "휴직", session=s)
        s.get(SyUser, world["w0"]).email = None
        other = mkproj(s, "ASGN-002", pm=world["w0"], name="다른 프로젝트")
        join(s, other, world["oh"], "팀원")  # 오세훈은 두 프로젝트의 팀원이다
        add_labor(s, world["pjt"], today, "as_oh", 12.5, user=world["oh"], dept=world["mgmt"])  # 이번 달 공수(이 프로젝트: 팀원 오세훈이 보는 프로젝트)
        add_labor(s, other.pjt_seq, today, "as_oh", 100, user=world["oh"], dept=world["mgmt"])  # 다른 프로젝트의 공수: 그 프로젝트를 볼 수 있는 사람에게만 센다
        world["other"] = other.pjt_seq
    world["partner"] = make_user("as_partner2", ["PARTNER"], kind="협력업체", name="협력직원")
    return world


def rows9(r):
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def test_5_3_def_06_09(world, login_as):
    """# 06 5.3·8.1: 06-09 이름·메뉴코드 `USR01`·조회조건·열 이름. 휴대폰·전화번호 열은 없다. 엑셀의 프로젝트 칸은 없다."""
    d = login_as("aspm").get(f"{P9}/def").json()["def"]
    assert (d["name"], d["menu_cd"], d["kind"]) == ("사용자 리스트", "USR01", "조회")
    assert [f["label"] for f in d["cond"]] == ["부서", "조직 기준", "이름", "사용자구분", "재직 여부"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "이름", "부서", "직급", "사용자구분", "소속업체", "재직 구분", "이메일", "최종접속일", "참여 프로젝트 수", "진행 중 작업", "지연 작업", "이번 달 실적공수"]
    assert {f["name"]: f.get("default") for f in d["cond"] if f.get("default")} == {"org_basis": "현재 조직", "user_kind": "전체", "emp_status": "재직"}
    assert not any("전화" in c["label"] or "휴대폰" in c["label"] for c in d["sheets"][0]["columns"])


def test_5_3_06_09_list_counts_are_for_visible_projects_only(people, login_as):
    """# 06 5.3·7.12: 참여 프로젝트 수·진행 중 작업·지연 작업·이번 달 실적공수. 숫자는 **조회자가 볼 수 있는 프로젝트만** 센다(오세훈은 두 프로젝트의 팀원이지만 PM 박스(aspm)는 하나만 본다)."""
    by = lambda r: {x["user_seq"]: x for x in rows9(r)}  # noqa: E731
    pm_view = by(q(login_as("aspm"), P9, {"dept_seq": people["mgmt"]}))
    oh = pm_view[people["oh"]]
    assert (oh["user_name"], oh["dept_name"], oh["project_cnt"], oh["open_task_cnt"], oh["delay_task_cnt"], oh["mh_month"]) == ("오세훈", "생산관리팀", 1, 1, 1, 12.5)
    assert (oh["kind_name"], oh["status_name"], oh["partner_name"]) == ("사내", "재직", None)
    own_view = by(q(login_as("as_oh"), P9, {"dept_seq": people["mgmt"]}))[people["oh"]]  # 오세훈 본인은 두 프로젝트를 다 본다
    assert (own_view["project_cnt"], own_view["mh_month"]) == (2, 112.5)


def test_5_3_06_09_filters_dept_name_kind_status(people, login_as, db):
    """# 06 5.3 조건: 부서(하위 포함, 01 `users_in_dept`)·이름·사용자구분·재직 여부(기본 재직). 시스템 계정은 나오지 않는다."""
    c = login_as("aspm")
    names = lambda cond: sorted(x["user_name"] for x in rows9(q(c, P9, cond)))  # noqa: E731
    assert names({"dept_seq": people["weld"]}) == ["박서준", "작업자가", "작업자나"]  # 작업자다는 휴직이라 기본(재직)에서 빠진다
    assert names({"dept_seq": people["weld"], "emp_status": "휴직"}) == ["작업자다"]
    assert names({"dept_seq": people["weld"], "emp_status": "전체"}) == ["박서준", "작업자가", "작업자나", "작업자다"]
    assert names({"dept_seq": people["weld"], "user_name": "서준"}) == ["박서준"]
    assert names({"dept_seq": people["weld"], "org_basis": "당시 조직"}) == ["박서준", "작업자가", "작업자나"]
    assert "협력직원" in names({"user_kind": "협력업체"}) and "협력직원" not in names({"user_kind": "사내"})  # 시연 seed에도 협력업체 직원이 있다
    partner = next(x for x in rows9(q(c, P9, {"user_kind": "협력업체", "user_name": "협력직원"})))
    assert (partner["kind_name"], partner["partner_name"]) == ("협력업체", "시험비파괴검사(주)")
    with db() as s:
        system = set(s.scalars(select(SyUser.user_seq).where(SyUser.login_id.in_(["SYSTEM", "SYSTEM-ERP"]))))
    assert system and not system & {x["user_seq"] for x in rows9(q(c, P9, {"emp_status": "전체"}))}  # 시스템 계정은 사용자 리스트에 없다
    assert all(x["last_login_at"] is None or isinstance(x["last_login_at"], str) for x in rows9(q(c, P9, {})))


def test_5_3_06_09_jump_opens_06_10_for_that_person(people, login_as):
    """# 06 5.3: 이름을 누르면 06-10 사용자 배정현황(그 사람으로 거름). 사용자가 아닌 줄은 422."""
    c = login_as("aspm")
    r = c.post(f"{P9}/jump/open_assign", json={"rows": [{"user_seq": people["park"], "user_name": "박서준", "dept_seq": people["weld"]}]})
    assert r.status_code == 200 and r.json() == {"program_id": "06-10", "cond": {"dept_seq": people["weld"], "user_name": "박서준"}}
    assert c.post(f"{P9}/jump/open_assign", json={"rows": []}).status_code == 422


def test_5_0_06_09_excel_has_no_project_rows_so_check_passes(people, login_as):
    """# 06 5.3·5.0: 엑셀은 프로젝트 행이 아니므로 `check_excel_download`의 프로젝트 목록이 비어 있다 — 내려받아진다."""
    r = login_as("aspm").get(f"{P9}/excel", params={"dept_seq": people["weld"]})
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]


def test_8_1_menu_usr01_usr02_include_general_but_not_partner(world, login_as, make_user):
    """# 06 8.1: `USR01`·`USR02`는 SYSADMIN·EXEC·PMO·PM·GENERAL. 협력업체(`PARTNER`)는 403."""
    make_user("as_partner3", ["PARTNER"], kind="협력업체")
    for base in (P9, P10):
        assert q(login_as("as_oh"), base, {}).status_code == 200
        assert q(login_as("as_partner3"), base, {}).status_code == 403


# ---------------------------------------------------------------- 06-10 사용자 배정현황


def test_5_3_def_06_10(world, login_as):
    """# 06 5.3·8.1: 06-10 이름·메뉴코드 `USR02`·조건(부서 기본 `my_dept`, 프로젝트, 이름 …)·같은 타임라인 컴포넌트."""
    d = login_as("aspm").get(f"{P10}/def").json()["def"]
    assert (d["name"], d["menu_cd"], d["kind"], d["component"]) == ("사용자 배정현황", "USR02", "custom", "PmsAssignTimeline")
    assert [f["label"] for f in d["cond"]] == ["부서", "프로젝트", "이름", "조직 기준", "기간 단위", "기간", "기간"]
    assert next(f for f in d["cond"] if f["name"] == "dept_seq")["default"] == "my_dept"
    assert not any(f["name"] == "pjt_seq" and f.get("required") for f in d["cond"])


def test_5_3_06_10_rows_carry_project_names_and_show_visible_projects_only(world, db, login_as):
    """# 06 5.3·5.0·7.12: 작업명 앞에 프로젝트명(`[프로젝트명] 작업명`), 프로젝트 열, 미배정 묶음 없음, 완료된 작업도 보인다. 프로젝트는 보이는 것만 — 팀원 오세훈은 자기 프로젝트만 본다."""
    with db() as s:
        other = mkproj(s, "ASGN-OTHER", pm=world["pm"], name="오세훈이 못 보는 프로젝트", with_root=False)
        r = root(s, other.pjt_seq, "x")
        t = mk(s, other.pjt_seq, "남의 작업", r, frm=date(2027, 1, 5), to=date(2027, 1, 20), wbs_no="1.1", disp_id=1)
        assign_task(s, t, world["oh"], 100)
    pm_rows = tree(q(login_as("aspm"), P10, JAN))
    tasks = [x for x in pm_rows if x["kind"] == "task"]
    assert {x["pjt_name"] for x in tasks} == {"청솔복합 2단계 HRSG 제작", "오세훈이 못 보는 프로젝트"}
    assert "[오세훈이 못 보는 프로젝트] 남의 작업" in {x["name"] for x in tasks}
    assert "[청솔복합 2단계 HRSG 제작] [2호기] 고압 모듈 용접" in {x["name"] for x in tasks}
    assert "[청솔복합 2단계 HRSG 제작] [2호기] 가공품 검수" in {x["name"] for x in tasks}  # 완료된 작업도 보인다
    assert not any(x["kind"] == "unassigned" for x in pm_rows)
    assert all(x["pjt_seq"] in (world["pjt"], other.pjt_seq) for x in tasks) and {"pjt_no"} <= set(tasks[0])
    own = tree(q(login_as("as_oh"), P10, JAN))  # 오세훈은 첫 프로젝트의 팀원, 두 번째 프로젝트의 팀원은 아니다
    assert {x["pjt_seq"] for x in own if x["kind"] == "task"} == {world["pjt"]}


def test_5_3_06_10_project_filter_dept_filter_and_hidden_project(world, db, login_as, make_user):
    """# 06 5.3: 프로젝트 조건·부서 조건·이름 조건. 못 보는 프로젝트를 골라도 그 프로젝트 줄은 나오지 않는다."""
    c = login_as("aspm")
    only = tree(q(c, P10, {"pjt_seq": world["pjt"], "dept_seq": world["weld"], **JAN}))
    assert {x["user_seq"] for x in only if x["kind"] == "person"} == {world["park"], world["w0"], world["w1"], world["w2"]}
    assert not any(x["kind"] == "unreg" for x in only)  # 부서 조건이 걸리면 미등록 사번은 뺀다
    assert [x["user_seq"] for x in tree(q(c, P10, {"user_name": "오세", **JAN})) if x["kind"] == "person"] == [world["oh"]]
    make_user("as_stranger2", ["GENERAL"])
    assert tree(q(login_as("as_stranger2"), P10, {"pjt_seq": world["pjt"], **JAN})) == []
    head = q(c, P10, {"pjt_seq": world["pjt"], **JAN}).json()["head"]
    assert (head["pjt_seq"], head["pjt_nm"], head["date_from"], head["org_basis"]) == (world["pjt"], "청솔복합 2단계 HRSG 제작", "2027-01-01", "현재 조직")
    assert q(c, P10, {"org_basis": "미래 조직"}).status_code == 422
    assert q(c, P10, {"period_from": "2027-02-01", "period_to": "2027-01-01"}).status_code == 422
    jr = c.post(f"{P10}/jump/open_task", json={"rows": [{"kind": "task", "task_seq": world["wld"]}]})
    assert jr.json()["program_id"] == "02-07"
