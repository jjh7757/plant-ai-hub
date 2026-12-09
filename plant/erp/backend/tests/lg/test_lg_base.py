"""ERP 04 물류(lg) 바탕: 테이블·DDL(6.6·6.7절), 기준 seed(2.2·3.7·3.8·8절), 수불 처리 계약(6.6·7.10절), 등록형 확장점(6절 표)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable

from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.errors import Conflict
from plant_common.numbering import next_no
from plant_common.settings import env_bool, env_value

from erp.db import Base
from erp.modules.da import services as da_services
from erp.modules.da.models import DaItem, DaWh
from erp.modules.lg import services
from erp.modules.lg.models import LgClose, LgLot, LgStock, LgStockLedger
from erp.modules.sy.models import (
    SyAction, SyGroupDetailAuth, SyMajorCode, SyMinorCode, SyProcMenu, SyProcMenuItem, SyProgram, SyUserGroup,
)

LG_TABLES_66 = {"lg_stock_ledger", "lg_stock", "lg_lot"}
LG_TABLES_67 = {"lg_move", "lg_move_row", "lg_etc_inout", "lg_etc_inout_row", "lg_pjt_transfer_req", "lg_pjt_transfer",
                "lg_count", "lg_count_row", "lg_close"}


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


def test_lg_tables_exist_and_mssql_ddl_compiles(app):  # 04 6.6(3개)·6.7(9개)
    names = {t for t in Base.metadata.tables if t.startswith("lg_")}
    assert names == LG_TABLES_66 | LG_TABLES_67 and (len(LG_TABLES_66), len(LG_TABLES_67)) == (3, 9)
    for n in sorted(names):
        assert n in str(CreateTable(Base.metadata.tables[n]).compile(dialect=mssql.dialect()))
    t = Base.metadata.tables
    assert t["lg_stock_ledger"].c.ledger_seq.type.__class__.__name__ == "BigInteger"
    uniq = {tuple(c.name for c in u.columns) for u in t["lg_stock_ledger"].constraints if u.__class__.__name__ == "UniqueConstraint"}
    assert ("src_kind", "src_seq", "src_serl", "io_dir") in uniq  # 6.6 원장 고유키
    assert [c.name for c in t["lg_stock"].primary_key.columns] == ["biz_unit_seq", "wh_seq", "item_seq", "lot_seq", "pjt_seq", "unit_seq"]
    assert [c.name for c in t["lg_close"].primary_key.columns] == ["biz_unit_seq", "close_ym", "close_kind"]
    assert {"mes_tag_no", "mes_tag_seq_no", "heat_checked", "mes_verify_result", "is_hold", "attach_group_seq"} <= set(t["lg_lot"].c.keys())
    assert {"slip_seq", "etc_kind", "use_dept_seq", "cc_seq"} <= set(t["lg_etc_inout"].c.keys())


def test_lg_codes(db):  # 04 3.7 6020~6023, 6040
    with db() as s:
        got = {m.major_cd: m.major_name for m in s.scalars(select(SyMajorCode).where(
            SyMajorCode.major_cd.in_(["6020", "6021", "6022", "6023", "6040"])))}
        assert got == {"6020": "입출고종류", "6021": "기타입고구분", "6022": "이동구분", "6023": "기타출고구분", "6040": "마감구분"}
        # 6.6절 표의 입출고종류 코드값(6020001~6020016)과 services.IO_KINDS가 같다
        for k in services.IO_KINDS.values():
            assert s.get(SyMinorCode, k.code).minor_name == k.name and code("6020", k.name, session=s) == k.code
        assert len(services.IO_KINDS) == 16
        assert [code("6023", n, session=s) for n in ("연구개발", "불량폐기", "A/S무상출고", "A/S유상출고")][1] == "6023002"
        m = s.get(SyMajorCode, "6023")  # 05의 계정과목을 매다는 추가 열
        assert (m.attr1_name, m.attr1_type, m.is_fixed) == ("처리계정", "account", False)
        assert s.get(SyMajorCode, "6021").is_fixed is False and s.get(SyMajorCode, "6022").is_fixed is True


def test_lg_programs_and_menus(db):  # 04 2.2 화면 #35~48 (물류 14개: 1차 6, 2차 8), 2.1 프로세스 메뉴
    with db() as s:
        progs = {p.program_id: p for p in s.scalars(select(SyProgram).where(SyProgram.program_id.like("FrmWLG%")))}
        assert len(progs) == 14 and sum(p.phase == 1 for p in progs.values()) == 6
        assert {pid for pid, p in progs.items() if p.phase == 1} == {
            "FrmWLGStock", "FrmWLGLedgerList", "FrmWLGLotStock", "FrmWLGEtcOut", "FrmWLGPjtStock", "FrmWLGWhPjtStock"}
        menus = {m.proc_menu_id: m for m in s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id.like("LG%")))}
        assert {k: m.proc_menu_name for k, m in menus.items()} == {
            "LGS-001": "[물류] 기본정보", "LGM-001": "[물류] 자재이동/기타입출고", "LGC-001": "[물류] 재고실사",
            "LGP-001": "[PJT물류] 프로젝트재고"}

        def items(mid):
            q = (select(SyProgram.program_id).join(SyProcMenuItem, SyProcMenuItem.program_seq == SyProgram.program_seq)
                 .where(SyProcMenuItem.proc_menu_seq == menus[mid].proc_menu_seq))
            return set(s.scalars(q))

        # ERP 01이 넣은 창고등록은 그대로 두고 네 화면의 항목만 더했다
        assert items("LGS-001") == {"FrmWDAWh", "FrmWLGStock", "FrmWLGLedgerList", "FrmWLGLotStock", "FrmWLGLotTrace", "FrmWLGAvailStock"}
        assert items("LGM-001") == {"FrmWLGMove", "FrmWLGEtcIn", "FrmWLGEtcOut"} and items("LGC-001") == {"FrmWLGCount"}
        assert len(items("LGP-001")) == 5


def test_lg_numbering_env_actions(db):  # 04 4.5, 3.8, 8.2
    with _ctx(), db() as s:
        d = date(2026, 12, 7)
        for rule in ("LG_MOVE", "LG_ETC", "LG_COUNT", "LG_TR_REQ", "LG_TR"):
            assert next_no(rule, d, session=s) == "202612070001"
        s.rollback()
    with db() as s:
        assert env_bool("LG_MINUS_STOCK", True, session=s) is False  # 마이너스 재고 허용 기본 해제
        assert env_value("LG_LOT_FORMAT", session=s) == "작업지시번호-2자리"
        a = s.scalars(select(SyAction).where(SyAction.action_cd == "LG.PJT.TRANSFER")).one()
        assert a.action_name == "프로젝트자재대체" and a.owner_doc == "04"


# 8.1 표(물류 몫, [물류] 기본정보 포함): 열 순서 생산·품질·구매/수입·회계·프로젝트
AUTH_LG = {m: ("R", "R", "RW", "R", "R") for m in ("LGS-001", "LGM-001", "LGC-001", "LGP-001")}


def test_lg_group_auth_matches_8_1(db):  # 04 8.1 (ERP 01의 LGS-001 권한을 8.1절대로 고쳤다)
    with db() as s:
        for menu_id, levels in AUTH_LG.items():
            m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == menu_id)).one()
            for gname, lv in zip(["생산", "품질", "구매/수입", "회계", "프로젝트"], levels):
                g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == gname)).one()
                d = s.get(SyGroupDetailAuth, (g.group_seq, m.proc_menu_seq))
                assert d is not None and d.can_read and d.can_rw == (lv == "RW"), (menu_id, gname)


def test_lg_menu_visible_to_purchase_group(make_user, login_as):  # 8.1 자재(구매/수입)는 물류 메뉴를 받는다
    make_user("buyer2", ["구매/수입"])
    m = login_as("buyer2").get("/api/v1/sy/menu").json()
    ids = {pm["id"] for n in m["menu"] for pm in n["children"]}
    assert {"LGS-001", "LGM-001", "LGC-001", "LGP-001", "PDM-001", "QCI-001"} <= ids
    assert "QCP-001" not in ids  # 8.1: [PJT품질] 공정검사는 자재 열이 —


def test_lg_lookup_and_codehelp(admin, db):  # 04 6.6 Lot 코드도움
    from erp.lookups import LOOKUPS, fill_help

    assert "lot" in LOOKUPS
    with _ctx(), db() as s:
        item = s.scalars(select(DaItem).order_by(DaItem.item_no)).first()
        s.add(LgLot(item_seq=item.item_seq, lot_no="T-LOT-1", heat_no="H-9001", mill_cert_no="MC-1"))
        s.add(LgLot(item_seq=item.item_seq, lot_no="T-LOT-2", heat_no="H-9002", is_hold=True))
        s.flush()
        lot = s.scalars(select(LgLot).where(LgLot.lot_no == "T-LOT-1")).one()
        r = fill_help(s, [{"lot_seq": lot.lot_seq}], "lot_seq", "lot")[0]
        assert r["lot_cd"] == "T-LOT-1" and r["lot_nm"] == "H-9001"
        s.commit()
    h = admin.get("/api/v1/sy/codehelp/lot", params={"q": "T-LOT"}).json()
    assert [r["lot_cd"] for r in h["rows"]] == ["T-LOT-1"]  # 보류 Lot은 기본으로 내지 않는다
    h = admin.get("/api/v1/sy/codehelp/lot", params={"q": "T-LOT", "ctx": '{"include_hold": true}'}).json()
    assert [r["lot_cd"] for r in h["rows"]] == ["T-LOT-1", "T-LOT-2"]


def _ledger(s, item, wh, **over):
    kw = dict(io_date=date(2026, 12, 7), ym="202612", io_kind="6020001", io_dir=1, wh_seq=wh.wh_seq, item_seq=item.item_seq,
              qty=Decimal("5"), src_kind="PUIN", src_seq=1, src_serl=1, biz_unit_seq=wh.biz_unit_seq)
    kw.update(over)
    row = LgStockLedger(**kw)
    s.add(row)
    s.flush()
    return row


def test_io_kind_of_and_close_kind(db):  # 04 6.6 입출고종류, 7.10 마감구분
    assert services.io_kind_of("프로젝트출고") == services.io_kind_of("6020003")
    assert services.io_kind_of("6020006").io_dir == 1 and services.io_kind_of("6020007").io_dir == -1
    assert services.io_kind_of("6020006").src_kind == "PDIN" and services.io_kind_of("대체입고").src_kind == "LGTRF"
    with pytest.raises(KeyError):
        services.io_kind_of("없는종류")
    from tests.da.itemhelp import item_kw

    with _ctx(), db() as s:
        raw = da_services.create_item(s, **item_kw(s, "T-RAW", "원자재 시험", asset_name="원자재"))
        goods = da_services.create_item(s, **item_kw(s, "T-GOODS", "상품 시험", asset_name="상품", class_name="밸브", unit_cd="EA",
                                                     proc_type="구매"))
        assert services.item_close_kind(s, raw) == "자재"  # 제상품자재구분이 자재면 마감구분 자재
        assert services.item_close_kind(s, goods) == "제상품"
        s.rollback()


def test_is_ledger_closed(db):  # 04 6.6 수불마감 여부, 7.10
    with _ctx(), db() as s:
        wh = s.scalars(select(DaWh).order_by(DaWh.wh_cd)).first()
        bu = wh.biz_unit_seq
        assert services.is_ledger_closed(s, biz_unit_seq=bu, ym="202611") is False
        s.add(LgClose(biz_unit_seq=bu, close_ym="202611", close_kind=code("6040", "자재", session=s), is_closed=True))
        s.add(LgClose(biz_unit_seq=bu, close_ym="202610", close_kind=code("6040", "제상품", session=s), is_closed=False))
        s.flush()
        assert services.is_ledger_closed(s, biz_unit_seq=bu, ym="202611") is True  # 마감구분을 안 주면 어느 하나라도
        assert services.is_ledger_closed(s, biz_unit_seq=bu, ym="202611", close_kind="자재") is True
        assert services.is_ledger_closed(s, biz_unit_seq=bu, ym="202611", close_kind="제상품") is False
        assert services.is_ledger_closed(s, biz_unit_seq=bu, ym="202610") is False  # 마감취소된 달
        assert services.is_ledger_closed(s, biz_unit_seq=bu + 999, ym="202611") is False
        s.rollback()


REGISTRATION_SCRIPT = """
from plant_common.screen import autodiscover
autodiscover("erp.modules")
from erp.modules.da import services as d
from erp.modules.lg import services as lg
from erp.modules.pd import services as pd
print(lg.item_ledger_reason in d.ITEM_LEDGER_CHECKS, lg.item_stock_reason in d.ITEM_STOCK_CHECKS,
      lg.wh_in_use_reason in d.IN_USE["da_wh"], pd.wh_in_use_reason in d.IN_USE["da_wh"],
      pd.item_unit_use_reason in d.ITEM_UNIT_USE_CHECKS)
"""


def test_extension_points_registered_by_autodiscover():  # 6절 표: 불러오기만 하면 등록된다
    """ERP 01의 창고 시험이 `IN_USE["da_wh"]`를 비우므로(전역 목록) 이 시험은 새 프로세스에서 등록 결과를 본다."""
    import subprocess
    import sys

    out = subprocess.run([sys.executable, "-c", REGISTRATION_SCRIPT], capture_output=True, text=True, check=True).stdout
    assert out.split() == ["True"] * 5


def test_item_checks_not_blocking_without_ledger(db, wh_checks):  # 6절 표: 수불·재고가 없으면 막지 않는다
    from tests.da.itemhelp import item_kw

    with _ctx(), db() as s:
        item = da_services.create_item(s, **item_kw(s, "T-LG1", "수불 없는 품목"))
        assert da_services.item_ledger_reason(s, item) is None and da_services.item_stock_reason(s, item) is None
        da_services.set_item_status(s, item, "중지")  # 현재고가 없으면 중지된다
        assert s.get(DaItem, item).item_status == code("1105", "중지", session=s)
        wh = s.scalars(select(DaWh).order_by(DaWh.wh_cd)).first()
        assert da_services.in_use_reason(s, "da_wh", wh.wh_seq) is None
        s.rollback()


def test_item_checks_block_with_ledger_and_stock(db, wh_checks):  # 01 9.6 중지 거부, 5.48 수불이 있는 품목, 5.55 수불이 있는 창고
    from tests.da.itemhelp import item_kw

    with _ctx(), db() as s:
        item = da_services.create_item(s, **item_kw(s, "T-LG2", "수불 있는 품목"))
        wh = s.scalars(select(DaWh).order_by(DaWh.wh_cd)).first()
        _ledger(s, s.get(DaItem, item), wh)
        assert da_services.item_ledger_reason(s, item) == "수불이 있는 품목"
        assert da_services.in_use_reason(s, "da_wh", wh.wh_seq) == "수불이 있는 창고"
        da_services.set_item_status(s, item, "중지")  # 재고(lg_stock)는 아직 없으므로 수불만으로는 막지 않는다
        s.add(LgStock(biz_unit_seq=wh.biz_unit_seq, wh_seq=wh.wh_seq, item_seq=item, qty=Decimal("5")))
        s.flush()
        assert da_services.item_stock_reason(s, item) == "현재고가 남은 품목"
        da_services.set_item_status(s, item, "사용")
        with pytest.raises(Conflict):
            da_services.set_item_status(s, item, "중지")  # 현재고가 남은 품목의 중지는 거부
        s.rollback()


def test_stock_zero_does_not_block(db):  # 현재고가 0으로 정리된 품목은 중지할 수 있다
    from tests.da.itemhelp import item_kw

    with _ctx(), db() as s:
        item = da_services.create_item(s, **item_kw(s, "T-LG3", "재고 0 품목"))
        wh = s.scalars(select(DaWh).order_by(DaWh.wh_cd)).first()
        s.add(LgStock(biz_unit_seq=wh.biz_unit_seq, wh_seq=wh.wh_seq, item_seq=item, qty=Decimal("0")))
        s.flush()
        assert da_services.item_stock_reason(s, item) is None
        s.rollback()


def test_lg_wh_in_use_by_documents(db, wh_checks):  # 이동·기타입출고·실사 문서가 쓰는 창고도 지울 수 없다
    from erp.modules.lg.models import LgCount, LgMove

    with _ctx(), db() as s:
        whs = list(s.scalars(select(DaWh).order_by(DaWh.wh_cd).limit(3)))
        s.add(LgMove(move_no="T-MV1", move_date=date(2026, 12, 7), move_kind=code("6022", "일반이동", session=s),
                     out_wh_seq=whs[0].wh_seq, in_wh_seq=whs[1].wh_seq, biz_unit_seq=whs[0].biz_unit_seq))
        s.add(LgCount(count_no="T-CT1", count_date=date(2026, 12, 7), wh_seq=whs[2].wh_seq, biz_unit_seq=whs[2].biz_unit_seq))
        s.flush()
        assert da_services.in_use_reason(s, "da_wh", whs[1].wh_seq) == "자재이동 문서가 쓰는 창고"
        assert da_services.in_use_reason(s, "da_wh", whs[2].wh_seq) == "재고실사 문서가 쓰는 창고"
        s.rollback()


def test_lg_pending_list_matches_stubs():  # 계약: PENDING의 함수는 NotImplementedError, 없는 함수는 본문이 있다
    assert set(services.PENDING) == {"record_ledger", "cancel_ledger", "close_ledger", "reopen_ledger", "ledger_close_check",
                                     "write_back_prices", "set_etc_slip", "register_lot", "available_stock"}
    calls = {
        "record_ledger": dict(src_kind="PUIN", src_seq=1, src_serl=1, io_kind="구매입고", io_date=date(2026, 12, 7), wh_seq=1,
                              item_seq=1, qty=Decimal(1)),
        "cancel_ledger": dict(src_kind="PUIN", src_seq=1, src_serl=1),
        "close_ledger": dict(biz_unit_seq=1, ym="202612", close_kind="자재"),
        "reopen_ledger": dict(biz_unit_seq=1, ym="202612", close_kind="자재"),
        "ledger_close_check": dict(biz_unit_seq=1, ym="202612", close_kind="자재"),
        "write_back_prices": dict(rows=[]),
        "set_etc_slip": dict(etc_seq=1, slip_seq=None),
        "register_lot": dict(item_seq=1, lot_no="L", src_kind="PUDELV", src_seq=1),
        "available_stock": dict(item_seq=1),
    }
    for name, kw in calls.items():
        with pytest.raises(NotImplementedError):
            getattr(services, name)(None, **kw)
    for name in ("is_ledger_closed", "item_close_kind", "io_kind_of", "item_ledger_reason", "item_stock_reason", "wh_in_use_reason"):
        assert name not in services.PENDING

