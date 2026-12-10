"""코드도움 `pjt`·`pj_unit`·마스터 코드도움과 `register_lookup` (ERP 02 4.2·8.3절)."""

from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.screen import HelpRequest
from plant_common.screen.codehelp import HELPS, search

from erp.lookups import LOOKUPS, fill_help
from erp.modules.pj.models import PjAuth, PjProject, PjSuperAuth, PjType, PjUnit

from .test_pj_services import _project

BASE = "/api/v1/sy/codehelp"


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def _req(s, user, q="", **ctx):
    from plant_common.web.principal import Principal

    return HelpRequest(session=s, user=user or Principal(user_seq=1, user_id="a", is_admin=True), q=q, program_id=None, ctx=ctx)


def test_registered_kinds(app):  # 불러오기만 하면 등록된다(autodiscover)
    for kind in ("pjt", "pj_unit", "pj_type", "pj_mh_unit", "pj_position", "pj_grade", "pj_resource", "pj_budget_acct",
                 "pj_item_default", "pj_wbs", "pj_report_period"):
        assert kind in HELPS, kind
        assert kind in LOOKUPS or kind == "pj_item_default", kind
    assert HELPS["pjt"].code_auth_kind == "프로젝트" and HELPS["pjt"].value == "pjt_seq"


def test_pjt_help_new_input_only_confirmed(db):  # 4.2: 작성·완료·중단 프로젝트는 새 입력의 코드도움에 나오지 않는다
    with _ctx(), db() as s:
        for st, no in (("작성", "H-1"), ("확정", "H-2"), ("완료", "H-3"), ("중단", "H-4")):
            _project(s, st, no=no)
        got = lambda **c: sorted(r["pjt_cd"] for r in search("pjt", _req(s, None, "H-", **c))["rows"])  # noqa: E731
        assert got() == ["H-2"]
        assert got(allow_done=True) == ["H-2", "H-3", "H-4"]  # 05 서비스접수(A/S) 예외
        assert got(include_unused=True) == ["H-1", "H-2", "H-3", "H-4"]
        row = search("pjt", _req(s, None, "H-2"))["rows"][0]
        assert row["pjt_nm"] == "프로젝트H-2" and row["status_nm"] == "확정" and row["rev"] == "00"
        s.rollback()


def test_pjt_help_current_revision_only(db):  # 차수가 여럿이어도 현재 차수 한 줄만
    with _ctx(), db() as s:
        p = _project(s, no="H-5")
        s.add(PjProject(pjt_seq=p.pjt_seq, rev="01", is_current=False, pjt_no="H-5", pjt_name="옛 차수", type_seq=p.type_seq,
                        status_cd=p.status_cd, is_confirmed=True))
        s.flush()
        rows = search("pjt", _req(s, None, "H-5"))["rows"]
        assert [r["rev"] for r in rows] == ["00"]
        s.rollback()


def test_pjt_help_data_auth(db):  # 8.3: 프로젝트권한 사원과 슈퍼 권한자만 그 프로젝트를 고른다
    from plant_common.web.principal import Principal

    with _ctx(), db() as s:
        a, b = _project(s, no="D-1"), _project(s, no="D-2")
        s.add_all([PjAuth(pjt_seq=a.pjt_seq, emp_seq=601), PjSuperAuth(emp_seq=602)])
        s.flush()
        who = lambda emp: Principal(user_seq=9, user_id="u", emp_seq=emp)  # noqa: E731
        nos = lambda emp: sorted(r["pjt_cd"] for r in search("pjt", _req(s, who(emp), "D-"))["rows"])  # noqa: E731
        assert nos(601) == ["D-1"] and nos(602) == ["D-1", "D-2"] and nos(603) == [] and nos(None) == []
        s.rollback()


def test_fill_help_pjt_and_unit(db):  # 조회 응답에 번호·이름 채우기(`fill_help`)
    with _ctx(), db() as s:
        p = _project(s, no="F-1")
        u = PjUnit(pjt_seq=p.pjt_seq, unit_order=1, unit_no="F-1-01", unit_name="프로젝트F-1 1호기")
        s.add(u)
        s.flush()
        rows = fill_help(s, [{"pjt_seq": p.pjt_seq}], "pjt_seq", "pjt")
        assert (rows[0]["pjt_cd"], rows[0]["pjt_nm"]) == ("F-1", "프로젝트F-1")
        rows = fill_help(s, [{"unit_seq": u.unit_seq}], "unit_seq", "pj_unit")
        assert (rows[0]["unit_cd"], rows[0]["unit_nm"]) == ("F-1-01", "프로젝트F-1 1호기")
        s.rollback()


def test_pj_unit_help_by_project(db):
    with _ctx(), db() as s:
        a, b = _project(s, no="G-1"), _project(s, no="G-2")
        s.add_all([PjUnit(pjt_seq=a.pjt_seq, unit_order=i, unit_no=f"G-1-0{i}", unit_name=f"{i}호기") for i in (1, 2)]
                  + [PjUnit(pjt_seq=b.pjt_seq, unit_order=1, unit_no="G-2-01", unit_name="1호기")])
        s.flush()
        rows = search("pj_unit", _req(s, None, pjt_seq=a.pjt_seq))["rows"]
        assert [r["pj_unit_cd"] for r in rows] == ["G-1-01", "G-1-02"] 
        s.rollback()


def test_master_helps_use_seed(db):  # 3.4·3.5 견본이 코드도움에 나온다
    with _ctx(), db() as s:
        names = lambda kind, **c: [r[f"{kind}_nm"] for r in search(kind, _req(s, None, **c))["rows"]]  # noqa: E731
        assert names("pj_mh_unit") == ["Man/Hour", "Man/Day", "Man/Month"]
        assert names("pj_position")[:2] == ["PM", "설계"] and names("pj_grade")[0] == "특급"
        lv2 = names("pj_budget_acct", acct_level=2)
        assert len(lv2) == 10 and "직접재료비" in lv2 and "재료비" not in lv2  # 실행예산은 2레벨 예산과목만 고른다
        assert names("pj_budget_acct", acct_level=1) == ["재료비", "노무비", "경비", "외주비"]


def test_item_default_help_gives_asset_and_class(db):  # S33 규칙 2: 고른 행이 기본값 키(자산분류, 소분류)
    with _ctx(), db() as s:
        rows = search("pj_item_default", _req(s, None))["rows"]
        assert len(rows) >= 6
        one = next(r for r in rows if r["pj_item_default_nm"] == "구매품(전용)")
        assert one["asset_nm"] == "원자재" and one["asset_seq"] and one["class_s_seq"] and one["lot_yn"] is True


def test_type_help_and_report_period_help(db):
    with _ctx(), db() as s:
        t = PjType(type_name="HRSG 시험유형")
        s.add(t)
        s.flush()
        rows = search("pj_type", _req(s, None, "HRSG 시험"))["rows"]
        assert [r["pj_type_nm"] for r in rows] == ["HRSG 시험유형"] and rows[0]["pj_type_seq"] == t.type_seq
        per = search("pj_report_period", _req(s, None, "2026-53W", period_kind="주차"))["rows"]
        assert per and all(r["pj_report_period_cd"] == "2026-53W" for r in per)
        s.rollback()


# 검토 지적 6: 코드도움 pj_unit·pj_wbs도 `ctx.pjt_seq`를 줘도 프로젝트 데이터 권한을 본다(8.3절)
def test_unit_and_wbs_help_respect_project_auth(db):
    import uuid

    from plant_common.web.principal import Principal

    from erp.modules.pj.models import PjWbs

    with _ctx(), db() as s:
        a, b = _project(s, no="W-1"), _project(s, no="W-2")
        s.add_all([PjUnit(pjt_seq=p.pjt_seq, unit_order=1, unit_no=f"{p.pjt_no}-01", unit_name="1호기") for p in (a, b)]
                  + [PjWbs(pjt_seq=p.pjt_seq, wbs_key=str(uuid.uuid4()), wbs_order="1", wbs_name=f"작업{p.pjt_no}") for p in (a, b)]
                  + [PjAuth(pjt_seq=a.pjt_seq, emp_seq=611)])
        s.flush()
        who = Principal(user_seq=9, user_id="u", emp_seq=611)
        for ctx_of in (lambda p: {"pjt_seq": p.pjt_seq}, lambda p: {}):  # 프로젝트를 정해 주든 안 주든
            units = {r["pj_unit_cd"] for r in search("pj_unit", _req(s, who, **ctx_of(b)))["rows"]}
            wbs = {r["pj_wbs_nm"] for r in search("pj_wbs", _req(s, who, **ctx_of(b)))["rows"]}
            assert "W-2-01" not in units and "작업W-2" not in wbs
        assert {r["pj_unit_cd"] for r in search("pj_unit", _req(s, who, pjt_seq=a.pjt_seq))["rows"]} == {"W-1-01"}
        assert {r["pj_wbs_nm"] for r in search("pj_wbs", _req(s, who, pjt_seq=a.pjt_seq))["rows"]} == {"작업W-1"}
        s.rollback()
