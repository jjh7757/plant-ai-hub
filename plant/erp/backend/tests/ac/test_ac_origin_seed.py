"""전표유형의 원천 화면(`origin_program`)을 02·03·04·06이 각자 seed에서 채운다 (05 3.5절 표, ac/NEEDS.md 5절)."""

import pytest
from sqlalchemy import select

from erp.modules.ac.origin import set_origin_programs
from erp.modules.ac.models import AcSlipType
from erp.modules.sy.models import SyProgram
from erp.seed import discover


def test_every_slip_type_has_origin_program_and_program_exists(db):  # 20개 전표유형 전부 원천 화면이 있고 실제 프로그램이다
    with db() as s:
        types = list(s.scalars(select(AcSlipType)))
        assert len(types) == 20 and all(t.origin_program for t in types), [t.slip_type_name for t in types if not t.origin_program]
        programs = {p.program_id for p in s.scalars(select(SyProgram))}
        assert all(t.origin_program in programs for t in types)


def test_origin_programs_by_owner(db):  # NEEDS 5절: 02 6칸, 03 2칸, 04 1칸, 06 8칸, 05 3칸
    with db() as s:
        got = {t.slip_type_name: t.origin_program for t in s.scalars(select(AcSlipType))}
    assert got["구매매입정산처리"] == "FrmWPUPjtSettle" and got["외주정산처리"] == "FrmWOSSettle"  # 03
    assert got["외주용역비전표처리"] == "FrmWPDOsSlip"  # 04
    assert got["기타입출고전표_자재"] == "FrmWCOPjtClose"  # 06
    assert {got[k] for k in ("프로젝트재료비대체", "프로젝트원가전표", "프로젝트매출원가전표")} == {"FrmWCOCloseSlip"}
    assert got["재공대체전표"] == "FrmWCOWipTransfer"
    assert {got[k] for k in ("제조원가재료비대체", "제조원가대체전표", "제품상품매출원가전표")} == {"FrmWCOMfgClose"}
    assert got["일반전표"] == got["기초잔액"] == "FrmWACSlip" and got["서비스매출"] == "FrmWSLServiceProc"  # 05


def test_origin_seeds_run_after_05_slip_types():  # 파일 이름이 바뀌어도 ORDER가 05 전표유형 seed(620)와 각 모듈 메뉴 seed 뒤여야 한다
    order = {m.__name__.rsplit(".", 1)[-1]: getattr(m, "ORDER", 999) for m in discover()}
    for name in ("s625_pj_slip_origin", "s633_pu_slip_origin", "s645_os_slip_origin", "s655_pd_slip_origin", "s635_co_slip_origin"):
        assert order[name] > order["s620_ac_slip_base"], name
    assert order["s625_pj_slip_origin"] > order["s605_pj_menus"] and order["s633_pu_slip_origin"] > order["s631_pu_menus"]
    assert order["s645_os_slip_origin"] > order["s640_os_menus"] and order["s655_pd_slip_origin"] > order["s650_pd_menus"]
    assert order["s635_co_slip_origin"] > order["s610_co_menus"]
    # 06의 계정 seed(698·699)를 쓰는 seed는 그 뒤
    assert order["s700_pj_link_master"] > order["s698_co_accounts"] and order["s700_pd_workcenter_cc"] > order["s699_co_demo_cost_center"]
    assert order["s675_lg_etc_accounts"] > order["s610_ac_accounts"] and order["s675_lg_etc_accounts"] > order["s642_lg_codes"]


def test_set_origin_programs_raises_when_dependency_missing(db):  # 05 전표유형·프로그램이 없으면 조용히 넘어가지 않는다
    with db() as s:
        with pytest.raises(RuntimeError, match="전표유형 '없는유형'"):
            set_origin_programs(s, {"없는유형": "FrmWPJCost"}, who="02 프로젝트")
        with pytest.raises(RuntimeError, match="프로그램 'FrmWNone'"):
            set_origin_programs(s, {"입금": "FrmWNone"}, who="02 프로젝트")
        s.rollback()
