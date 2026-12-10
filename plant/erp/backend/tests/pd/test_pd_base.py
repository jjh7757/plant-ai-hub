"""ERP 04 생산(pd) 바탕: 테이블·DDL(6.1·6.3·6.4절), 기준 seed(2.2·3.3~3.8·8절), 서비스(5.1.3·7.2절)·확장점(6절 표)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable

from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.errors import Invalid, NotFound
from plant_common.numbering import next_no
from plant_common.settings import env_bool

from erp.db import Base
from erp.modules.da import services as da_services
from erp.modules.da.models import DaUnit, DaWh
from erp.modules.pd import services
from erp.modules.pd.models import (
    PdBom, PdItemRouting, PdProc, PdReq, PdReqRow, PdRoutingStep, PdRoutingType,
    PdSiteItem, PdWorkcenter,
)
from erp.modules.sy.models import (
    SyAction, SyGroupDetailAuth, SyMajorCode, SyMinorCode, SyProcMenu, SyProcMenuItem, SyProgram, SyUserGroup,
)

# 설계서 6절 소절별 테이블 수 중 생산 몫: 6.1 생산 기준정보 9, 6.3 의뢰·계획·작업지시 4, 6.4 실적·투입·입고 5
PD_TABLES_61 = {"pd_proc", "pd_routing_type", "pd_routing_step", "pd_item_routing", "pd_item_proc_mat", "pd_workcenter",
                "pd_item_proc_wc", "pd_site_item", "pd_bom"}
PD_TABLES_63 = {"pd_req", "pd_req_row", "pd_plan", "pd_workorder"}
PD_TABLES_64 = {"pd_work_result", "pd_work_labor", "pd_mat_input", "pd_prod_in", "pd_prod_in_row"}
PD_TABLES_EXTRA = {"pd_mes_seq"}  # IF-MES-03·06 통지별 마지막 순번(설계서 6.4절 밖, 취소·삭제 순번 보관용)


WH_CHECKS = [services.wh_in_use_reason]


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


@pytest.fixture()
def wh_checks():
    """ERP 01의 창고 시험이 `IN_USE["da_wh"]`를 비워 두는 일이 있어, 이 시험 동안만 04의 창고 검사를 다시 건다."""
    from erp.modules.da.services import IN_USE, register_in_use_check

    added = []
    for fn in WH_CHECKS:
        if fn not in IN_USE.get("da_wh", []):
            register_in_use_check("da_wh", fn)
            added.append(fn)
    yield
    for fn in added:
        IN_USE["da_wh"].remove(fn)


def test_pd_tables_exist_and_mssql_ddl_compiles(app):  # 04 6.1·6.3·6.4
    names = {t for t in Base.metadata.tables if t.startswith("pd_")}
    assert names == PD_TABLES_61 | PD_TABLES_63 | PD_TABLES_64 | PD_TABLES_EXTRA
    assert (len(PD_TABLES_61), len(PD_TABLES_63), len(PD_TABLES_64)) == (9, 4, 5)
    for n in sorted(names):  # SQL Server 방언으로 DDL이 컴파일된다
        ddl = str(CreateTable(Base.metadata.tables[n]).compile(dialect=mssql.dialect()))
        assert n in ddl
    assert "DATETIME2" in str(CreateTable(Base.metadata.tables["pd_plan"]).compile(dialect=mssql.dialect())).upper()


def test_pd_unit_columns_are_da_unit_keys(app):  # 04 6절 첫머리: 단위 칸 `unit_cd`는 이름만 그대로, 값은 da_unit.unit_seq(int)
    t = Base.metadata.tables
    for n in ("pd_item_proc_mat", "pd_bom", "pd_req_row", "pd_mat_input"):
        assert t[n].c.unit_cd.type.__class__.__name__ == "Integer", n


def test_pd_columns_follow_design(app):  # 04 6.1~6.4 이름·고유키
    t = Base.metadata.tables
    assert {"mes_wc_cd", "mes_notice_seq", "is_last_proc", "sec_grade", "data_origin", "ncr_seq"} <= set(t["pd_workorder"].c.keys())
    assert {"close_kind", "mes_in_seq_no", "final_insp_yn", "os_slip_seq", "is_canceled"} <= set(t["pd_work_result"].c.keys())
    assert [c.name for c in t["pd_work_labor"].primary_key.columns] == ["result_seq", "emp_seq"]
    assert [c.name for c in t["pd_mat_input"].primary_key.columns] == ["result_seq", "serl"]
    assert [c.name for c in t["pd_routing_step"].primary_key.columns] == ["routing_seq", "step_no"]
    uniq = {tuple(c.name for c in u.columns) for u in t["pd_routing_type"].constraints if u.__class__.__name__ == "UniqueConstraint"}
    assert ("company_seq", "routing_cd", "routing_rev") in uniq
    assert t["pd_workorder"].c.good_qty_sum.type.precision == 19 and t["pd_workorder"].c.good_qty_sum.type.scale == 5
    assert "biz_unit_seq" in t["pd_workcenter"].c and "biz_unit_seq" not in t["pd_proc"].c  # 법인 전체 기준정보에는 사업단위가 없다


def test_pd_codes_6010_6017(db):  # 04 3.7
    with db() as s:
        got = {m.major_cd: m.major_name for m in s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd.like("601%")))}
        assert got == {"6010": "워크센터구분", "6011": "작업구분", "6012": "작업지시진행상태", "6013": "실적원천",
                       "6014": "MES전송상태", "6015": "입고상태", "6016": "생산의뢰진행상태", "6017": "원천구분(생산계획)"}
        assert code("6012", "작성", session=s) == "6012001" and code("6012", "완료", session=s) == "6012002"
        assert code("6014", "오류", session=s) == "6014004" and code("6016", "중단", session=s) == "6016003"
        assert s.get(SyMinorCode, "6010002").minor_name == "사내외주"
        assert s.get(SyMajorCode, "6010").is_fixed is True


def test_pd_programs_and_menus(db):  # 04 2.2 화면 목록(생산 27개: 1차 17, 2차 10), 2.1 프로세스 메뉴
    with db() as s:
        progs = list(s.scalars(select(SyProgram).where(SyProgram.program_id.like("FrmWPD%"))))
        assert len(progs) == 27 and sum(p.phase == 1 for p in progs) == 17
        p = next(x for x in progs if x.program_id == "FrmWPDWorkcenter")
        assert p.program_name == "워크센터등록" and p.api_prefix == "/api/v1/pd/FrmWPDWorkcenter" and code("1014", "입력", session=s) == p.screen_kind
        assert next(x for x in progs if x.program_id == "FrmWPDBom").phase == 2
        menus = {m.proc_menu_id: m for m in s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id.like("PD%")))}
        assert {k: m.proc_menu_name for k, m in menus.items()} == {
            "PDB-001": "[생산] 기본정보", "PDP-001": "[생산] 주간생산계획", "PDP-002": "[MES] 주간생산계획",
            "PDM-001": "[생산] 자재출고관리", "PDR-001": "[생산] 작업실적관리", "PDR-002": "[MES] 작업실적"}
        assert all(m.main_menu == code("1021", "생산/외주", session=s) for m in menus.values())

        def items(mid):
            q = (select(SyProgram.program_id).join(SyProcMenuItem, SyProcMenuItem.program_seq == SyProgram.program_seq)
                 .where(SyProcMenuItem.proc_menu_seq == menus[mid].proc_menu_seq))
            return set(s.scalars(q))

        assert len(items("PDB-001")) == 8 and len(items("PDP-001")) == 4 and len(items("PDM-001")) == 1 and len(items("PDR-001")) == 14
        assert items("PDP-002") == {"FrmWPDPlan", "FrmWPDWorkOrderList"}  # MES 메뉴는 같은 프로그램을 다시 놓은 것
        assert "FrmWPDWorkResult" in items("PDR-002") and items("PDR-002") <= items("PDR-001")


def test_pd_master_seed(db):  # 04 3.3 공정 9개, 3.4 공정흐름유형 6개, 3.5 워크센터 10개
    with db() as s:
        procs = {p.proc_cd: p for p in s.scalars(select(PdProc))}
        assert sorted(procs) == [f"P{n}" for n in range(10, 100, 10)]
        assert procs["P70"].proc_name == "비파괴검사" and all(p.is_proc_insp for p in procs.values())
        rts = {r.routing_cd: r for r in s.scalars(select(PdRoutingType))}
        assert sorted(rts) == ["CWELD", "DRUM", "HARP", "HEADER", "HWELD", "MODULE"] and {r.routing_rev for r in rts.values()} == {"01"}

        def flow(cd):
            rows = s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == rts[cd].routing_seq).order_by(PdRoutingStep.step_no))
            by_seq = {p.proc_seq: p.proc_cd for p in procs.values()}
            return [(r.step_no, by_seq[r.proc_seq], r.is_last) for r in rows]

        assert [x[1] for x in flow("HARP")] == ["P10", "P30", "P20", "P40", "P50", "P70", "P60", "P80", "P90"]
        assert [x[1] for x in flow("DRUM")].count("P70") == 2  # 같은 공정이 한 흐름에 두 번(순서 번호로 구분)
        assert flow("CWELD") == [(10, "P50", False), (20, "P70", True)]
        assert flow("HWELD") == [(10, "P50", True)]
        assert sum(x[2] for x in flow("HARP")) == 1 and flow("HARP")[-1][2] is True  # 마지막 순서만 최종공정
        wcs = {w.wc_cd: w for w in s.scalars(select(PdWorkcenter))}
        assert sorted(wcs) == ["WC110", "WC120", "WC130", "WC140", "WC150", "WC151", "WC160", "WC170", "WC180", "WC190"]
        assert wcs["WC170"].wc_kind == code("6010", "사내외주", session=s) and wcs["WC150"].wc_kind == code("6010", "사내생산", session=s)
        assert all(w.biz_unit_seq and w.prod_dept_seq and w.cc_seq for w in wcs.values())  # 코스트센터는 s700_pd_workcenter_cc가 06 처리를 불러 채운다
        assert s.scalar(select(func.count()).select_from(PdItemRouting)) == 0  # 시연 seed는 넣지 않았다


def test_pd_numbering_rules(db):  # 04 4.5 번호 규칙
    with _ctx(), db() as s:
        d = date(2026, 12, 7)
        assert next_no("PD_REQ", d, session=s) == "202612070001"
        assert next_no("PD_PLAN", d, session=s) == "202612070001"
        assert next_no("PD_WO", date(2026, 12, 8), session=s) == "202612080001"
        assert next_no("PD_WO", date(2026, 12, 8), session=s) == "202612080002"
        assert next_no("PD_RESULT", d, session=s) == "202612070001"
        assert next_no("PD_PROD_IN", d, session=s) == "202612070001"
        s.rollback()


def test_pd_env_and_actions(db):  # 04 3.8 환경설정, 8.2 세부 기능권한
    with db() as s:
        assert env_bool("PD_AUTO_IN", False, session=s) is True
        assert env_bool("PD_RESULT_MANUAL", False, session=s) is True
        acts = {a.action_cd: a for a in s.scalars(select(SyAction).where(SyAction.action_cd.like("PD.%")))}
        assert set(acts) == {"PD.RESULT.MANUAL", "PD.PLAN.CONFIRM", "PD.WO.CANCEL"}
        plan = s.scalars(select(SyProgram).where(SyProgram.program_id == "FrmWPDPlan")).one()
        assert acts["PD.PLAN.CONFIRM"].program_seq == plan.program_seq and acts["PD.WO.CANCEL"].owner_doc == "04"


# 8.1 표(생산 몫): 열 순서 생산·품질·구매/수입·회계·프로젝트
AUTH_PD = {
    "PDB-001": ("RW", "R", "R", "R", None),
    "PDP-001": ("RW", "R", "R", None, "R"),
    "PDP-002": ("RW", "R", "R", None, "R"),
    "PDM-001": ("RW", None, "RW", None, None),
    "PDR-001": ("RW", "R", "R", "R", "R"),
    "PDR-002": ("RW", "R", "R", "R", "R"),
}


def test_pd_group_auth_matches_8_1(db):  # 04 8.1
    with db() as s:
        for menu_id, levels in AUTH_PD.items():
            m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == menu_id)).one()
            for gname, lv in zip(["생산", "품질", "구매/수입", "회계", "프로젝트"], levels):
                g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == gname)).one()
                d = s.get(SyGroupDetailAuth, (g.group_seq, m.proc_menu_seq))
                if lv is None:
                    assert d is None, (menu_id, gname)
                else:
                    assert d is not None and d.can_read and d.can_rw == (lv == "RW"), (menu_id, gname)


def test_pd_codehelps(admin):  # 04 5.1 코드도움 proc·routing·wc
    h = admin.get("/api/v1/sy/codehelp/proc", params={"ctx": '{"insp_only": true}'}).json()
    assert h["value"] == "proc_seq" and [r["proc_cd"] for r in h["rows"]][:2] == ["P10", "P20"] and len(h["rows"]) == 9
    h = admin.get("/api/v1/sy/codehelp/proc", params={"q": "용접"}).json()
    assert [r["proc_cd"] for r in h["rows"]] == ["P50"]
    h = admin.get("/api/v1/sy/codehelp/routing", params={"q": "HARP"}).json()
    assert h["rows"][0]["routing_cd"] == "HARP" and h["rows"][0]["routing_rev"] == "01"
    h = admin.get("/api/v1/sy/codehelp/wc", params={"ctx": '{"wc_kind": "사내외주"}'}).json()
    assert [r["wc_cd"] for r in h["rows"]] == ["WC170"] and h["rows"][0]["wc_kind_nm"] == "사내외주"


def test_pd_lookups_fill_help(db):  # 모듈 구현 안내 6절 register_lookup
    from erp.lookups import LOOKUPS, fill_help

    assert {"proc", "routing", "wc"} <= set(LOOKUPS)
    with db() as s:
        wc = s.scalars(select(PdWorkcenter).where(PdWorkcenter.wc_cd == "WC150")).one()
        rows = fill_help(s, [{"wc_seq": wc.wc_seq}], "wc_seq", "wc")
        assert rows[0]["wc_cd"] == "WC150" and rows[0]["wc_nm"] == "용접 1작업장"


def _routing(s, cd="HARP"):
    return s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == cd)).one()


def _new_item(s, no="PD-T01"):
    from tests.da.itemhelp import item_kw

    return da_services.create_item(s, **item_kw(s, no, "시험 사내제작", proc_type="사내제작"))


def test_attach_item_routing(db):  # 04 5.1.3 품목별공정흐름유형 붙이기
    with _ctx(), db() as s:
        item = _new_item(s)
        harp, header = _routing(s, "HARP"), _routing(s, "HEADER")
        first = services.attach_item_routing(s, item_seq=item, routing_seq=harp.routing_seq)
        assert first is not None and s.get(PdItemRouting, first).is_default is True  # 기본 유형이 없으면 기본으로
        assert services.attach_item_routing(s, item_seq=item, routing_seq=harp.routing_seq) is None  # 이미 있으면 아무것도 안 함
        second = services.attach_item_routing(s, item_seq=item, routing_seq=header.routing_seq)
        assert s.get(PdItemRouting, second).is_default is False  # 기본은 품목당 하나
        assert s.scalar(select(func.count()).select_from(PdItemRouting).where(PdItemRouting.item_seq == item)) == 2
        with pytest.raises(NotFound):
            services.attach_item_routing(s, item_seq=item, routing_seq=999999)
        harp.use_yn = False
        with pytest.raises(Invalid):
            services.attach_item_routing(s, item_seq=_new_item(s, "PD-T02"), routing_seq=harp.routing_seq)
        s.rollback()


def test_req_progress_qty(db):  # 04 7.2 재료자원 진행수량 조회
    with _ctx(), db() as s:
        item = _new_item(s)
        s.add(PdReq(req_no="T-REQ-1", req_date=date(2026, 12, 7), biz_unit_seq=1))
        s.flush()
        req = s.scalars(select(PdReq).where(PdReq.req_no == "T-REQ-1")).one().req_seq
        planned = code("6016", "작성", session=s)
        stopped = code("6016", "중단", session=s)

        def row(serl, unit, qty, plan, progress, serl_src=7):
            s.add(PdReqRow(req_seq=req, serl=serl, pjt_seq=900, unit_seq=unit, item_seq=item, req_qty=Decimal(qty),
                           plan_qty=Decimal(plan), progress=progress, from_kind="PJBOM", from_seq=900, from_serl=serl_src))

        row(1, 11, "10", "0", planned)  # 호기 11 작성: 10
        row(2, 11, "5", "0", planned)  # 호기 11 작성: 5
        row(3, 12, "8", "3", stopped)  # 호기 12 중단: 8 - (8-3) = 3 (계획에 쓰인 것은 센다)
        row(4, None, "4", "0", planned)  # 호기 공통: 0
        row(5, 11, "99", "0", planned, serl_src=8)  # 다른 재료자원 행은 세지 않는다
        s.flush()
        got = services.req_progress_qty(s, pjt_seq=900, bom_serl=7)
        assert got.total == Decimal("22") and got.by_unit == {11: Decimal("15"), 12: Decimal("3"), 0: Decimal("4")}
        none = services.req_progress_qty(s, pjt_seq=900, bom_serl=123)
        assert none.total == 0 and none.by_unit == {}
        s.rollback()


def test_pd_extension_points_do_not_block_empty_masters(db, wh_checks):  # 6절 표: 생산 문서가 없으면 막지 않는다
    with _ctx(), db() as s:
        wh = s.scalars(select(DaWh).order_by(DaWh.wh_cd)).first()
        assert da_services.in_use_reason(s, "da_wh", wh.wh_seq) is None
        item = _new_item(s)
        kg = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "KG")).one()
        assert da_services.item_unit_use_reason(s, item, kg.unit_seq) is None
        s.rollback()


def test_pd_extension_points_block_when_used(db, wh_checks):
    with _ctx(), db() as s:
        wh = s.scalars(select(DaWh).order_by(DaWh.wh_cd)).first()
        item = _new_item(s)
        kg = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "KG")).one()
        s.add(PdSiteItem(biz_unit_seq=wh.biz_unit_seq, item_seq=item, in_wh_seq=wh.wh_seq))
        s.add(PdBom(parent_item_seq=999, bom_rev="01", serl=1, child_item_seq=item, unit_cd=kg.unit_seq))
        s.flush()
        assert da_services.in_use_reason(s, "da_wh", wh.wh_seq) == "생산입고기본창고로 쓰는 창고"
        assert da_services.item_unit_use_reason(s, item, kg.unit_seq) == "BOM이 쓴 단위"
        s.rollback()


def test_pd_pending_list_matches_stubs():  # 처리 계약: PENDING에 있는 함수는 NotImplementedError, 없는 함수는 본문이 있다
    assert services.PENDING == []  # create_prod_in 본문은 `prodin_services`(생산입고입력 묶음)
    from plant_common.errors import NotFound

    with pytest.raises(NotFound):  # 본문이 있다: 없는 실적은 NotFound
        services.create_prod_in(_Sess(), result_seq=1, in_qty=Decimal(1))


class _Sess:
    """없는 실적을 돌려주는 세션 흉내(`create_prod_in`이 실적부터 읽는다)."""

    def get(self, *a, **k):
        return None

