"""IF-MES-01 받는 처리 — 품목·창고·코드 (MES 01 7.8·7.6절, 연동 요청 2·3·4·11번)."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.md.models import MdCust, MdDrawingItem, MdDrawingRev, MdItem, MdPlant, MdWh
from mes.modules.sy.models import SyCode, SyCodeMajor, SyDataChangeLog

from .recv_util import TS, TS2, cv, get, held, plant_row, run_dispatch, send


def _item(no="TW-IT-001", **kw):
    row = {"item_no": no, "item_name": "시험 품목", "spec": "규격", "asset_name": "반제품",
           "class_s": {"cd": "S01", "name": "사내제작 모듈"}, "base_unit_cd": "EA", "proc_type": cv("1107", "사내제작"),
           "is_lot": True, "material": "SA-213", "drawing_no": None, "drawing_url": None,
           "item_status": cv("1105", "사용"), "pjt_no": "TP-PJT-1", "pjt_item_kind": cv("1114", "재료자원품목"),
           "unit_order": 2, "sec_grade": 3, "data_origin": 1, "changed_at": TS}
    row.update(kw)
    return row


def test_items_normal_conversions(erp_call, db):  # 연동 요청 2·3·11번: 정수 → 1511·1512 코드, 단위 이름 없으면 코드, class_s.name
    r = send(erp_call, "items", _item())
    assert r.status_code == 200 and r.json()["processed"] == 1
    it = get(db, MdItem, MdItem.item_no == "TW-IT-001")
    assert it.sec_grade == "1511003" and it.data_origin == "1512001"
    assert it.item_class_name == "사내제작 모듈" and it.base_unit_name == "EA" and it.erp_pjt_no == "TP-PJT-1"
    assert it.item_abbr == "001" and it.unit_order == 2  # 처음 받을 때 약호 기본값(품번 끝 마디)
    send(erp_call, "items", _item(base_unit_name="개", ts=None, changed_at=TS2))  # ERP 변경(c6092dc): 단위 이름이 오면 그 값
    assert get(db, MdItem, MdItem.item_no == "TW-IT-001").base_unit_name == "개"


def test_items_null_texts_and_code_null(erp_call, db):  # 연동 요청 6번
    r = send(erp_call, "items", _item("TW-IT-002", spec=None, material=None, asset_name=None, class_s=None))
    assert r.status_code == 200
    it = get(db, MdItem, MdItem.item_no == "TW-IT-002")
    assert (it.spec, it.material, it.asset_name, it.item_class_name) == ("", "", "", None)
    r = send(erp_call, "items", _item("TW-IT-003", item_status=None))
    assert r.status_code == 422


def test_items_mes_column_kept_and_drawing_warning(erp_call, db):  # 7.8: item_abbr은 MES 칸, 도면번호 변경 경고
    send(erp_call, "items", _item("TW-IT-004", drawing_no="D-1"))
    with db() as s:
        s.scalars(select(MdItem).where(MdItem.item_no == "TW-IT-004")).one().item_abbr = "MYABBR"
    r = send(erp_call, "items", _item("TW-IT-004", drawing_no="D-2", changed_at=TS2))
    assert any(w.startswith("도면번호 변경 — 01-20 확인") for w in r.json()["warnings"])
    assert get(db, MdItem, MdItem.item_no == "TW-IT-004").item_abbr == "MYABBR"


def test_items_grade_lowered_warning(erp_call, db):  # 7.8 등급: 낮아지면 받고 경고
    send(erp_call, "items", _item("TW-IT-005", sec_grade=3))
    r = send(erp_call, "items", _item("TW-IT-005", sec_grade=2, changed_at=TS2))
    assert "등급 낮아짐 TW-IT-005 대외비 → 사내" in r.json()["warnings"]
    assert get(db, MdItem, MdItem.item_no == "TW-IT-005").sec_grade == "1511002"


def test_items_grade_raised_lifts_drawing_revs(erp_call, db):  # 7.8 등급: 높아지면 걸린 도면 개정 등급을 같은 등급으로 올림
    no = "HRS-260302-001-02-HPEV"
    with db() as s:
        it = s.scalars(select(MdItem).where(MdItem.item_no == no)).one()
        dseqs = list(s.scalars(select(MdDrawingItem.dwg_seq).where(MdDrawingItem.item_seq == it.item_seq)))
        assert dseqs
        before = {r.dwg_rev_seq: r.sec_grade for r in s.scalars(select(MdDrawingRev).where(MdDrawingRev.dwg_seq.in_(dseqs)))}
    row = _item(no, item_name="[2호기] 고압 증발기 코일", sec_grade=4, drawing_no="D-HRS260302-HPEV-001")
    r = send(erp_call, "items", row)
    assert r.status_code == 200 and any(w.startswith("등급 올림") for w in r.json()["warnings"])
    with db() as s:
        for r_ in s.scalars(select(MdDrawingRev).where(MdDrawingRev.dwg_seq.in_(dseqs), MdDrawingRev.status != code("1510", "폐지"))):
            assert r_.sec_grade == "1511004"
        logs = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "md_drawing_rev",
                                                       SyDataChangeLog.work_kind == "등급올림")).all()
        assert logs and logs[0].actor_kind == "연동"


def test_items_deleted_marks_erp_deleted(erp_call, db):  # 7.8 삭제: use_yn 칸이 없는 마스터는 erp_deleted
    send(erp_call, "items", _item("TW-IT-006"))
    send(erp_call, "items", {"item_no": "TW-IT-006", "deleted": True, "changed_at": TS2})
    assert get(db, MdItem, MdItem.item_no == "TW-IT-006").erp_deleted is True
    send(erp_call, "items", _item("TW-IT-006", changed_at="2026-12-09T12:00:00"))  # 다시 오면 살아난다
    assert get(db, MdItem, MdItem.item_no == "TW-IT-006").erp_deleted is False


# ---------------------------------------------------------------- 창고

def _wh(cd="TWH1", plant="TP7", **kw):
    row = {"wh_cd": cd, "wh_name": "시험창고", "biz_unit_cd": plant, "wh_type": cv("1111", "자재창고"), "cust_cd": None,
           "use_yn": True, "changed_at": TS}
    row.update(kw)
    return row


def test_warehouses_parent_hold_and_release(erp_call, db):  # 7.8 창고: 공장이 부모
    r = send(erp_call, "warehouses", _wh(plant="TP9"))
    assert r.json()["held"] == 1 and get(db, MdWh, MdWh.wh_cd == "TWH1") is None
    assert len(held(db, "기준정보 대기 사업단위 TP9")) == 1
    send(erp_call, "biz-units", plant_row("TP9"))
    run_dispatch()
    assert get(db, MdWh, MdWh.wh_cd == "TWH1") is not None


def test_warehouses_optional_cust_missing_warns(erp_call, db, make_plant):  # 연동 요청 9번: 비우고 경고(보류하지 않는다)
    make_plant("TP7")
    r = send(erp_call, "warehouses", _wh(cust_cd="TC-NONE"))
    assert r.json()["held"] == 0 and r.json()["processed"] == 1
    assert any("외주거래처 없음 TC-NONE" in w for w in r.json()["warnings"])
    assert get(db, MdWh, MdWh.wh_cd == "TWH1").os_cust_seq is None


# ---------------------------------------------------------------- 코드

def test_codes_new_major_update_and_vanished_minor(erp_call, db):  # 7.6: 소분류 받기, 사라진 소분류는 사용여부 끔 (연동 요청 4번 모양)
    row = {"major_cd": "1190", "major_name": "시험코드", "changed_at": TS,
           "minors": [{"code": "1190001", "name": "가", "sort_order": 1, "use_yn": True},
                      {"code": "1190002", "name": "나", "sort_order": 2, "use_yn": True}]}
    r = send(erp_call, "codes", row)
    assert r.status_code == 200 and r.json()["processed"] == 1
    with db() as s:
        m = s.get(SyCodeMajor, "1190")
        assert m.code_owner == "ERP" and m.major_name == "시험코드"
        assert code("1190", "가", session=s) == "1190001"
    row2 = {**row, "changed_at": TS2, "minors": [row["minors"][0]]}
    send(erp_call, "codes", row2)
    with db() as s:
        assert s.get(SyCode, "1190002").use_yn is False and s.get(SyCode, "1190001").use_yn is True


def test_codes_overlap_with_mes_major_rejected(erp_call, db):  # 7.6: MES 대분류와 겹치면 거절
    row = {"major_cd": "1501", "major_name": "가짜", "changed_at": TS, "minors": [{"code": "1501001", "name": "x"}]}
    r = send(erp_call, "codes", row)
    assert r.status_code == 422 and "MES 대분류와 겹침" in r.json()["errors"][0]["message"]
    with db() as s:
        assert s.get(SyCodeMajor, "1501").major_name != "가짜"
