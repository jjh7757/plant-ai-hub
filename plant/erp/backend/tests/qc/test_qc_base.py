"""ERP 04 품질(qc) 바탕: 테이블·DDL(6.2·6.5절), 기준 seed(2.2·3.6·3.7·8절), 호기 미결 부적합 조회(6.5절)."""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable

from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.numbering import next_no

from erp.db import Base
from erp.modules.pd.models import PdProc
from erp.modules.qc import services
from erp.modules.qc.models import QcDefectCause, QcDefectType, QcInspItem, QcNcr, QcProcInspItem
from erp.modules.sy.models import (
    SyAction, SyGroupDetailAuth, SyJob, SyMajorCode, SyProcMenu, SyProcMenuItem, SyProgram, SyUserGroup,
)

QC_TABLES_62 = {"qc_insp_item", "qc_proc_insp_item", "qc_defect_type", "qc_defect_cause"}
QC_TABLES_65 = {"qc_insp_req", "qc_incoming_insp", "qc_final_insp", "qc_proc_insp", "qc_ncr"}
QC_TABLES_EXTRA = {"qc_proc_insp_seq", "qc_ncr_rework"}  # IF-MES-07 검사번호별 마지막 통지 순번(설계서 6.5절 밖, 취소 순번 보관용), 부적합별 재작업지시 이력(R2)


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def test_qc_tables_exist_and_mssql_ddl_compiles(app):  # 04 6.2(4개)·6.5(5개)
    names = {t for t in Base.metadata.tables if t.startswith("qc_")}
    assert names == QC_TABLES_62 | QC_TABLES_65 | QC_TABLES_EXTRA and (len(QC_TABLES_62), len(QC_TABLES_65)) == (4, 5)
    for n in sorted(names):
        assert n in str(CreateTable(Base.metadata.tables[n]).compile(dialect=mssql.dialect()))
    t = Base.metadata.tables
    assert [c.name for c in t["qc_incoming_insp"].primary_key.columns] == ["insp_seq", "serl"]  # 머리 테이블이 없다
    assert [c.name for c in t["qc_proc_insp_item"].primary_key.columns] == ["proc_seq", "insp_item_seq", "insp_party"]  # 6.2절 키(2026-12-09)
    assert {"pu_in_ref", "item_results", "mtr_checked"} <= set(t["qc_incoming_insp"].c.keys())
    assert {"proc_insp_judge", "open_ncr_cnt", "prod_in_seq"} <= set(t["qc_final_insp"].c.keys())
    assert {"disp_confirmed", "rework_wo_seq", "scrap_etc_seq", "close_kind", "found_insp_no"} <= set(t["qc_ncr"].c.keys())
    assert {"link_insp_no", "repair_rev", "mes_seq_no", "sec_grade"} <= set(t["qc_proc_insp"].c.keys())


def test_qc_codes_6030_6036(db):  # 04 3.7
    with db() as s:
        got = {m.major_cd: m.major_name for m in s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd.like("603%")))}
        assert got == {"6030": "검사구분", "6031": "검사종류", "6032": "검사주체", "6033": "입회구분", "6034": "판정",
                       "6035": "부적합처리유형", "6036": "부적합상태"}
        assert [code("6030", n, session=s) for n in ("무검사", "미검사", "합격", "불합격")] == ["6030001", "6030002", "6030003", "6030004"]
        assert code("6033", "SW", session=s) == "6033003" and code("6036", "종결", session=s) == "6036004"


def test_qc_programs_and_menus(db):  # 04 2.2 화면 #9·10·30~34 (품질 7개, 모두 1차)
    with db() as s:
        progs = {p.program_id: p for p in s.scalars(select(SyProgram).where(SyProgram.program_id.like("FrmWQC%")))}
        assert len(progs) == 7 and all(p.phase == 1 for p in progs.values())
        assert progs["FrmWQCInspItem"].main_menu == code("1021", "프로젝트", session=s)  # 화면 위치는 [PJT] 기본정보
        assert progs["FrmWQCNcrList"].api_prefix == "/api/v1/qc/FrmWQCNcrList"
        menus = {m.proc_menu_id: m for m in s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id.like("QC%")))}
        assert {k: m.proc_menu_name for k, m in menus.items()} == {
            "QCI-001": "[생산] 구매검사관리", "QCF-001": "[생산] 최종공정검사관리", "QCP-001": "[PJT품질] 공정검사"}

        def items(mid):
            q = (select(SyProgram.program_id).join(SyProcMenuItem, SyProcMenuItem.program_seq == SyProgram.program_seq)
                 .where(SyProcMenuItem.proc_menu_seq == menus[mid].proc_menu_seq))
            return set(s.scalars(q))

        assert items("QCI-001") == {"FrmWQCInspReqList", "FrmWQCIncomingInsp"}
        assert items("QCF-001") == {"FrmWQCFinalInsp"}
        assert items("QCP-001") == {"FrmWQCProcInspList", "FrmWQCNcrList", "FrmWQCInspItem", "FrmWQCProcInspItem"}


def test_qc_master_seed(db):  # 04 3.6 검사 기준정보 견본, 3.3 공정별 검사항목 견본
    with db() as s:
        items = {i.insp_item_cd: i for i in s.scalars(select(QcInspItem))}
        assert len(items) == 15 and items["RT"].insp_item_name == "방사선투과(RT)" and items["DIM"].judge_kind == "N"
        assert items["MTR"].is_incoming and not items["MTR"].is_process and items["HYDRO"].is_final
        assert len(list(s.scalars(select(QcDefectType)))) == 9 and len(list(s.scalars(select(QcDefectCause)))) == 7
        names = {d.defect_type_name for d in s.scalars(select(QcDefectType))}
        assert {"기공", "균열", "융합불량", "언더컷", "슬래그 혼입", "치수 불량", "누설", "도막 불량", "자재 식별 불일치"} == names
        procs = {p.proc_cd: p.proc_seq for p in s.scalars(select(PdProc))}
        by_proc = {}
        for r in s.scalars(select(QcProcInspItem)):
            by_proc.setdefault(r.proc_seq, []).append(r)
        assert set(by_proc) == set(procs.values())  # 공정 9개 모두 검사항목이 있다
        hydro = by_proc[procs["P80"]][0]
        assert hydro.insp_party == code("6032", "공인검사원", session=s) and hydro.witness_kind == code("6033", "H", session=s) and hydro.is_required
        assert {i.insp_item_cd for i in items.values() if i.insp_item_seq in {r.insp_item_seq for r in by_proc[procs["P70"]]}} == {"RT", "UT", "MT", "PT"}
        # 비파괴검사는 이음에 따라 방법이 갈린다. RT만 필수고 나머지는 필요할 때 한다(넷 다 필수면 RT만 하는 물건의 최종판정이 영원히 미완료다)
        assert {next(i.insp_item_cd for i in items.values() if i.insp_item_seq == r.insp_item_seq)
                for r in by_proc[procs["P70"]] if r.is_required} == {"RT"}
        # 5.2.2 운영 규칙: 포기될 수 있는 외부 주체(발주처 W·SW)는 필수 검사항목의 검사주체로 두지 않는다
        pass_by_party = [r for rs in by_proc.values() for r in rs if r.insp_party == code("6032", "발주처", session=s)]
        assert all(not r.is_required for r in pass_by_party)


def test_qc_numbering_and_job(db):  # 04 4.5 번호 규칙, 연동 계약 IF-PMS-08 예약
    with _ctx(), db() as s:
        d = date(2026, 12, 7)
        assert next_no("QC_INSP_REQ", d, session=s) == "202612070001"
        assert next_no("QC_INCOMING", d, session=s) == "202612070001"
        assert next_no("QC_FINAL", d, session=s) == "202612070001" and next_no("QC_FINAL", d, session=s) == "202612070002"
        s.rollback()
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "IF-PMS-08.QC.DAILY")).one()
        assert j.job_kind == code("1011", "매일", session=s) and j.owner_doc == "04" and j.run_time.strftime("%H:%M") == "02:40"


# 8.1 표(품질 몫): 열 순서 생산·품질·구매/수입·회계·프로젝트
AUTH_QC = {
    "QCI-001": ("R", "RW", "R", None, None),
    "QCF-001": ("R", "RW", "R", None, None),
    "QCP-001": ("R", "RW", None, None, "R"),
}


def test_qc_group_auth_matches_8_1(db):  # 04 8.1, 8.2
    with db() as s:
        for menu_id, levels in AUTH_QC.items():
            m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == menu_id)).one()
            for gname, lv in zip(["생산", "품질", "구매/수입", "회계", "프로젝트"], levels):
                g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == gname)).one()
                d = s.get(SyGroupDetailAuth, (g.group_seq, m.proc_menu_seq))
                if lv is None:
                    assert d is None, (menu_id, gname)
                else:
                    assert d is not None and d.can_read and d.can_rw == (lv == "RW"), (menu_id, gname)
        a = s.scalars(select(SyAction).where(SyAction.action_cd == "QC.FINAL.PASS")).one()
        assert a.action_name == "최종검사 합격 판정" and a.program_seq is not None


def test_qc_codehelps(admin):  # 04 5.2 코드도움
    h = admin.get("/api/v1/sy/codehelp/insp_item", params={"ctx": '{"insp_kind": "수입검사"}'}).json()
    assert {r["insp_item_cd"] for r in h["rows"]} == {"MTR", "DIM"}
    h = admin.get("/api/v1/sy/codehelp/insp_item", params={"ctx": '{"insp_kind": "최종검사"}'}).json()
    assert {r["insp_item_cd"] for r in h["rows"]} == {"DIM", "VT", "HYDRO", "COAT", "NPLT"}
    assert len(admin.get("/api/v1/sy/codehelp/defect_type").json()["rows"]) == 9
    h = admin.get("/api/v1/sy/codehelp/defect_cause", params={"q": "숙련"}).json()
    assert h["rows"][0]["defect_cause_nm"] == "작업자 숙련"


def test_qc_lookups(db):
    from erp.lookups import LOOKUPS, fill_help

    assert {"insp_item", "defect_type", "defect_cause"} <= set(LOOKUPS)
    with db() as s:
        d = s.scalars(select(QcDefectType).where(QcDefectType.defect_type_cd == "DT07")).one()
        r = fill_help(s, [{"defect_type_seq": d.defect_type_seq}], "defect_type_seq", "defect_type")[0]
        assert r["defect_type_cd"] == "DT07" and r["defect_type_nm"] == "누설"


def test_open_ncr_of_unit(db):  # 04 6.5 호기 미결 부적합 조회: 종결이 아닌 것의 건수와 목록
    with _ctx(), db() as s:
        def ncr(no, unit, status, issue):
            s.add(QcNcr(ncr_no=no, unit_seq=unit, status=code("6036", status, session=s) if status else None, issue_date=issue,
                        target_desc=f"대상 {no}", disp_kind=code("6035", "재작업", session=s)))

        ncr("T-N1", 7001, "발행", date(2026, 12, 2))
        ncr("T-N2", 7001, "종결", date(2026, 12, 1))  # 종결은 세지 않는다
        ncr("T-N3", 7001, "처리중", date(2026, 12, 1))
        ncr("T-N4", 7002, "재검사대기", date(2026, 12, 3))  # 다른 호기
        ncr("T-N5", 7001, None, date(2026, 12, 5))  # 상태가 아직 없는 건도 미결
        s.flush()
        r = services.open_ncr_of_unit(s, unit_seq=7001)
        assert r.count == 3 and [x.ncr_no for x in r.items] == ["T-N3", "T-N1", "T-N5"]  # 발행일 순
        assert r.items[0].status == "처리중" and r.items[0].disp_kind == "재작업" and r.items[0].target_desc == "대상 T-N3"
        assert services.open_ncr_of_unit(s, unit_seq=7002).count == 1
        assert services.open_ncr_of_unit(s, unit_seq=9999).count == 0 and services.open_ncr_of_unit(s, unit_seq=9999).items == []
        s.rollback()


def test_qc_pending_list_is_empty():  # 계약: 본문이 없는 함수만 PENDING에 있다. 이제 모두 구현됐다(test_qc_judge.py, test_qc_insp_req.py)
    assert services.PENDING == []
