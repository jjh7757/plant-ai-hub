"""02 9.2 `@search_provider('프로젝트')`·`('작업')`와 코드도움 `pjt`·`pj_type`: 볼 수 없는 프로젝트는 검색·코드도움에서 빠진다(01 7.2절, 5.19절)."""

from datetime import date

import pytest
from sqlalchemy import select

from pms.lookups import LOOKUPS, fill_help
from pms.modules.pj.models import PjType, WbTask
from pms.modules.sy.search import PROVIDERS, kinds, run_search

from .pjkit import mk
from .screenkit import join, mkproj


@pytest.fixture()
def world(db, make_user, make_dept):
    d1, d2 = make_dept("TS7D1", "시험1부"), make_dept("TS7D2", "시험2부")
    a = make_user("s7a", ["PM"], dept_seq=d1)
    b = make_user("s7b", ["PM"], dept_seq=d2)
    exe = make_user("s7exe", ["EXEC"])
    partner = make_user("s7par", ["PARTNER"], kind="협력업체")
    with db() as s:
        pa = mkproj(s, "TS7-A", pm=a, name="청솔 복합 시험사업")
        pb = mkproj(s, "TS7-B", pm=b, name="청솔 보일러 시험사업")
        ps = mkproj(s, "TS7-S", pm=b, name="청솔 통제기술 시험사업", grade="통제기술")
        join(s, pa, partner, "협력업체")
        for p, nm in ((pa, "청솔 헤더 용접"), (pb, "청솔 헤더 검사"), (ps, "청솔 헤더 비밀")):
            r = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq)).one()
            st = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="제작")
            mk(s, p.pjt_seq, nm, st, frm=date(2027, 1, 4), to=date(2027, 1, 20))
        return {"a": a, "b": b, "exe": exe, "par": partner, "pa": pa.pjt_seq, "pb": pb.pjt_seq, "ps": ps.pjt_seq}


def test_providers_are_registered_for_project_and_task():
    """# 02 9.2 검색 제공: 종류 `프로젝트`·`작업`(탭 이름)이 01 검색에 등록되어 있다."""
    assert {"프로젝트", "작업"} <= set(PROVIDERS) and kinds().index("프로젝트") < kinds().index("작업")


def test_project_search_by_name_or_number_only_visible(db, world):
    """# 02 9.2 프로젝트명·번호로 최대 20건, 볼 수 있는 프로젝트만(참여 프로젝트·전사 범위·협력업체는 참여만·통제기술은 팀원만)."""
    with db() as s:
        got = lambda who, q, kind="프로젝트": [r["title"] for r in run_search(s, world[who], q, kind)[kind]]  # noqa: E731
        assert got("a", "시험사업") == ["청솔 복합 시험사업"]  # 참여한 프로젝트만
        assert got("b", "시험사업") == ["청솔 보일러 시험사업", "청솔 통제기술 시험사업"]
        assert got("exe", "시험사업") == ["청솔 복합 시험사업", "청솔 보일러 시험사업"]  # 전사 범위: 통제기술은 팀원만
        assert got("par", "시험사업") == ["청솔 복합 시험사업"]
        assert got("a", "TS7-B") == [] and got("exe", "TS7-B") == ["청솔 보일러 시험사업"]  # 번호로도 찾는다
        r = run_search(s, world["a"], "TS7-A", "프로젝트")["프로젝트"][0]
        assert (r["pjt_seq"], r["pjt_no"], r["pjt_name"], r["kind"], r["status"]) == (world["pa"], "TS7-A", "청솔 복합 시험사업", "프로젝트", "시작전")
        assert r["link"] == {"program_id": "02-03", "cond": {"pjt_seq": world["pa"]}}


def test_task_search_by_name_only_visible_and_not_project_rows(db, world):
    """# 02 9.2 작업명으로 찾는다. 볼 수 없는 프로젝트의 작업은 나오지 않는다. PROJECT 행(프로젝트명)은 작업 검색에 나오지 않는다. STAGE 행은 표준 STAGE 이름으로 찾는다."""
    with db() as s:
        got = lambda who, q: [(r["title"], r["pjt_seq"]) for r in run_search(s, world[who], q, "작업")["작업"] if r["pjt_seq"] in (world["pa"], world["pb"])]  # noqa: E731  시연 프로젝트는 거른다
        assert got("a", "헤더") == [("청솔 헤더 용접", world["pa"])]
        assert got("exe", "헤더") == [("청솔 헤더 용접", world["pa"]), ("청솔 헤더 검사", world["pb"])]
        assert got("par", "헤더") == [("청솔 헤더 용접", world["pa"])]
        assert got("a", "시험사업") == []  # 프로젝트명은 작업이 아니다
        assert [t for t, _ in got("a", "제작")] == ["제작"]  # STAGE 행은 표준 STAGE 이름
        r = run_search(s, world["a"], "용접", "작업")["작업"][0]
        assert r["link"] == {"program_id": "02-06", "cond": {"pjt_seq": world["pa"]}} and r["task_seq"]


def test_search_limit_is_20_per_kind(db, make_user):
    """# 02 9.2 최대 20건."""
    u = make_user("s7many", ["PM"])
    with db() as s:
        for i in range(25):
            mkproj(s, f"TS7M-{i:02d}", pm=u, name=f"대량 시험 {i:02d}")
    with db() as s:
        assert len(run_search(s, u, "대량 시험", "프로젝트")["프로젝트"]) == 20


def test_integrated_search_screen_01_19_shows_only_visible_rows(db, login_as, world):
    """# 01 5.19 / 02 9.2: 통합 검색 화면(01-19)에서 02의 두 종류가 보이고, 볼 수 없는 프로젝트의 행은 없다. 행의 바로가기는 요약정보(02-03)."""
    c = login_as("s7a")
    r = c.post("/api/v1/pms/sy/01-19/query", json={"cond": {"q": "시험사업"}})
    assert r.status_code == 200, r.text
    rows = r.json()["sheets"]["sheet1"]["rows"]
    assert [x["title"] for x in rows if x["kind"] == "프로젝트"] == ["청솔 복합 시험사업"]
    assert rows[0]["link_program_id"] == "02-03" and rows[0]["link_cond"] == {"pjt_seq": world["pa"]}
    r = c.post("/api/v1/pms/sy/01-19/query", json={"cond": {"q": "헤더"}})
    assert [x["title"] for x in r.json()["sheets"]["sheet1"]["rows"] if x["kind"] == "작업"] == ["청솔 헤더 용접"]


def test_codehelp_pjt_lists_only_visible_projects_and_searches(db, login_as, world):
    """# 구현 안내 2절 코드도움 `pjt`: 프로젝트번호·이름 일부로 찾고, 볼 수 있는 프로젝트만 낸다. 칸은 `pjt_seq`·`pjt_no`·`pjt_nm`."""
    def help_(who, q=""):
        r = login_as(who).get("/api/v1/pms/sy/codehelp/pjt", params={"q": q, "program_id": "02-01"})  # 협력업체는 화면을 밝혀야 한다
        assert r.status_code == 200, r.text
        return r.json()

    j = help_("s7a")
    assert j["value"] == "pjt_seq" and [c["name"] for c in j["columns"]] == ["pjt_no", "pjt_nm", "status_nm"]
    mine = lambda who, q="": [r["pjt_no"] for r in help_(who, q)["rows"] if r["pjt_no"].startswith("TS7-")]  # noqa: E731
    assert mine("s7a") == ["TS7-A"] and mine("s7b") == ["TS7-B", "TS7-S"] and mine("s7exe") == ["TS7-A", "TS7-B"] and mine("s7par") == ["TS7-A"]
    assert mine("s7exe", "보일러") == ["TS7-B"] and mine("s7exe", "TS7-A") == ["TS7-A"] and mine("s7a", "보일러") == []
    row = next(r for r in help_("s7a", "TS7-A")["rows"])
    assert (row["pjt_seq"], row["pjt_no"], row["pjt_nm"], row["status_nm"]) == (world["pa"], "TS7-A", "청솔 복합 시험사업", "시작전")


def test_lookup_pjt_fills_code_and_name_columns(db, world):
    """# 구현 안내 2절 / `pms/lookups.py`: `register_lookup("pjt", …, code_suffix="_no")` → 칸 `pjt_seq`에서 `pjt_no`·`pjt_nm`을 채운다. 프로젝트유형은 `type_cd`·`type_nm`."""
    assert "pjt" in LOOKUPS and "pj_type" in LOOKUPS
    with db() as s:
        rows = [{"pjt_seq": world["pa"]}, {"pjt_seq": None}]
        fill_help(s, rows, "pjt_seq", "pjt")
        assert (rows[0]["pjt_no"], rows[0]["pjt_nm"]) == ("TS7-A", "청솔 복합 시험사업") and rows[1]["pjt_no"] is None
        t = s.scalars(select(PjType).where(PjType.type_name == "HRSG 제작(납품기준)")).one()
        rows = [{"type_seq": t.type_seq}]
        fill_help(s, rows, "type_seq", "pj_type")
        assert rows[0]["type_nm"] == "HRSG 제작(납품기준)" and rows[0]["type_cd"] == "1"  # ERP가 보낸 IF-PMS-02가 유형 코드를 채웠다


def test_codehelp_pj_type(db, login_as, make_user):
    """# 02-01 조회조건 `프로젝트유형`: 코드도움 `pj_type`. 이름·ERP 코드 일부로 찾고 사용 중지 유형도 낸다."""
    make_user("s7gen", ["GENERAL"])
    with db() as s:
        s.add(PjType(type_name="시험 ERP 유형", erp_type_cd="TST-9", is_auto_created=True, use_yn=False))
    c = login_as("s7gen")
    r = c.get("/api/v1/pms/sy/codehelp/pj_type", params={"q": "시험 ERP"}).json()
    assert [(x["type_nm"], x["type_cd"]) for x in r["rows"]] == [("시험 ERP 유형", "TST-9")] and r["value"] == "type_seq"
    assert [x["type_nm"] for x in c.get("/api/v1/pms/sy/codehelp/pj_type", params={"q": "TST-9"}).json()["rows"]] == ["시험 ERP 유형"]
    assert "HRSG 제작(납품기준)" in [x["type_nm"] for x in c.get("/api/v1/pms/sy/codehelp/pj_type").json()["rows"]]
