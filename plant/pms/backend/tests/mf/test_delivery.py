"""IF-PMS-09 납품 실적 수신 (05 7.6절 출하 수신 처리, 4.2절 호기 상태, 9.3절): 출고·출고취소·중복·순번·납품품목 기납품수량·호기 납품과 판정."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms.modules.mf.models import MfDelivItem, MfShipment, MfUnit, MfUnitHist
from pms.modules.sy.services import set_config

from .mfkit import SH, add_deliv_items, post_ship, ship_row

D = date


@pytest.fixture()
def ship(db, mfw):
    with db() as s:
        mfw["items"] = add_deliv_items(s, mfw, spare=True)
    return mfw


def unit(s, w, k="u1"):
    return s.get(MfUnit, w[k])


def hist(s, w, k="u1"):
    return [(h.change_kind, h.before_val, h.after_val, h.if_no) for h in s.scalars(select(MfUnitHist).where(MfUnitHist.unit_seq == w[k], MfUnitHist.change_kind.in_(("SHIP", "SHIP_CANCEL"))).order_by(MfUnitHist.unit_hist_seq))]


def test_7_6_ship_unit_item_marks_unit_delivered_on_time(client, key, db, ship):
    """# 05 7.6 1~4: 출고 → `mf_shipment`, 납품품목 기납품수량 +수량·마지막 납품일, 호기 품목 행이라 호기를 납품으로(납품일·거래명세서번호), 기준 납기 고정(현재), 판정 `준수`, 이력 SHIP. 시연 1호기 2026-12-15."""
    with db() as s:
        u = unit(s, ship)
        u.deliv_plan_date = u.orig_deliv_date = D(2026, 12, 15)
    r = post_ship(client, key, [ship_row()], request_id="22222222-2222-4222-8222-222222222222")
    assert r.status_code == 200, r.text
    assert (r.json()["processed"], r.json()["skipped"], r.json()["errors"]) == (1, 0, [])
    with db() as s:
        x = s.scalars(select(MfShipment).where(MfShipment.inv_no == "INV-T-0042")).one()
        assert (x.ship_kind_cd, x.unit_seq, x.deliv_seq, x.deliv_date, x.qty) == (code("5009", "출고"), ship["u1"], ship["items"][1], D(2026, 12, 15), Decimal(1))
        assert x.if_request_id == "22222222-2222-4222-8222-222222222222" and x.recv_at is not None
        it = s.get(MfDelivItem, ship["items"][1])
        assert it.delivered_qty == Decimal(1) and it.last_deliv_date == D(2026, 12, 15)
        u = unit(s, ship)
        assert (u.ship_status, u.deliv_date, u.deliv_inv_no, u.base_due_date) == ("Y", D(2026, 12, 15), "INV-T-0042", D(2026, 12, 15))
        assert u.due_judge_cd == code("5008", "준수") and u.judged_at is not None
        assert hist(s, ship) == [("SHIP", "미납품", "2026-12-15", "IF-PMS-09")]


def test_7_6_late_delivery_judged_late(client, key, db, ship):
    """# 05 7.6 4: 납품일 > 기준 납기면 `지연납품`. 기준 납기는 설정 `MF_OTD_BASE`(현재)의 현재 납품예정일이고 납품 때 고정한다(이후 납품예정일이 바뀌어도 그대로, 7.1절 2)."""
    r = post_ship(client, key, [ship_row(unit_no="MFW-1-02", deliv_date="2027-04-02")])
    assert r.json()["processed"] == 1
    with db() as s:
        u = unit(s, ship, "u2")
        assert (u.base_due_date, u.due_judge_cd) == (D(2027, 3, 31), code("5008", "지연납품"))
        u.deliv_plan_date = D(2027, 5, 1)             # 나중에 납품예정일이 바뀌어도(IF-PMS-03) 기준 납기는 그대로
    with db() as s:
        assert unit(s, ship, "u2").base_due_date == D(2027, 3, 31)


def test_7_7_base_setting_orig_fixes_original_date(client, key, db, ship):
    """# 05 7.7: 설정 `MF_OTD_BASE`가 `최초`면 기준 납기는 최초 납품예정일이다."""
    with db() as s:
        set_config("MF_OTD_BASE", "최초", session=s)
        u = unit(s, ship, "u2")
        u.orig_deliv_date, u.deliv_plan_date = D(2027, 3, 1), D(2027, 4, 15)
    r = post_ship(client, key, [ship_row(unit_no="MFW-1-02", deliv_date="2027-03-20")])
    assert r.json()["processed"] == 1
    with db() as s:
        u = unit(s, ship, "u2")
        assert (u.base_due_date, u.due_judge_cd) == (D(2027, 3, 1), code("5008", "지연납품"))
        set_config("MF_OTD_BASE", "현재", session=s)


def test_7_6_1_same_key_is_ignored(client, key, db, ship):
    """# 05 7.6 1·연동 계약 6: 같은 연동 키(거래명세서번호 + 행 + 구분 순번)가 다시 오면 무시한다(processed에 세지 않고 skipped). 수량이 두 번 더해지지 않는다."""
    post_ship(client, key, [ship_row()])
    r = post_ship(client, key, [ship_row()])
    assert (r.json()["processed"], r.json()["skipped"]) == (0, 1)
    with db() as s:
        assert len(s.scalars(select(MfShipment).where(MfShipment.inv_no != "202611150001")).all()) == 1
        assert s.get(MfDelivItem, ship["items"][1]).delivered_qty == Decimal(1)
        assert len(hist(s, ship)) == 1


def test_7_6_5_cancel_reverts_unit_and_rejudges(client, key, db, ship):
    """# 05 7.6 5·4.2: 출고취소가 호기 납품을 만든 거래명세서의 것이면 미납품으로 되돌리고 납품일·기준 납기를 비우며 판정을 다시 계산한다(출하 마일스톤이 없어 `예정`). 기납품수량은 −, 이력 SHIP_CANCEL. 출고취소 줄은 남는다."""
    post_ship(client, key, [ship_row()])
    r = post_ship(client, key, [ship_row(seq=2, kind="출고취소")])
    assert (r.json()["processed"], r.json()["errors"]) == (1, [])
    with db() as s:
        it = s.get(MfDelivItem, ship["items"][1])
        assert it.delivered_qty == Decimal(0) and it.last_deliv_date is None            # 취소된 출고는 마지막 납품일에서 빠진다
        u = unit(s, ship)
        assert (u.ship_status, u.deliv_date, u.deliv_inv_no, u.base_due_date) == ("N", None, None, None)
        assert u.due_judge_cd == code("5008", "예정")
        assert [h[0] for h in hist(s, ship)] == ["SHIP", "SHIP_CANCEL"]
        assert len(s.scalars(select(MfShipment).where(MfShipment.ship_kind_cd == code("5009", "출고취소"))).all()) == 1


def test_7_6_5_cancel_of_other_invoice_keeps_delivery(client, key, db, ship):
    """# 05 7.6 5: 호기 납품을 만든 거래명세서가 아닌 것의 출고취소는 호기 상태를 바꾸지 않는다(납품품목 수량만)."""
    post_ship(client, key, [ship_row(inv_no="INV-A")])
    r = post_ship(client, key, [ship_row(inv_no="INV-B", seq=1, kind="출고취소", deliv_date="2026-12-20")])
    assert r.json()["processed"] == 1
    with db() as s:
        assert unit(s, ship).ship_status == "Y" and unit(s, ship).deliv_inv_no == "INV-A"


def test_7_6_reship_after_cancel_uses_new_sequence(client, key, db, ship):
    """# 05 연동 계약 6(구분 순번): 출고(1) → 출고취소(2) → 다시 출고(3)는 서로 다른 연동 키라 모두 처리되고 호기는 다시 납품이 된다."""
    post_ship(client, key, [ship_row(seq=1)])
    post_ship(client, key, [ship_row(seq=2, kind="출고취소")])
    r = post_ship(client, key, [ship_row(seq=3, deliv_date="2026-12-22")])
    assert r.json()["processed"] == 1
    with db() as s:
        u = unit(s, ship)
        assert (u.ship_status, u.deliv_date) == ("Y", D(2026, 12, 22))
        assert [h[0] for h in hist(s, ship)] == ["SHIP", "SHIP_CANCEL", "SHIP"]
        assert s.get(MfDelivItem, ship["items"][1]).delivered_qty == Decimal(1)


def test_7_6_4_spare_item_does_not_change_unit(client, key, db, ship):
    """# 05 7.6 4: 호기 품목 행이 아닌 납품품목(예비품 등)의 출고는 기납품수량만 바꾸고 호기 상태는 그대로 둔다. 부분 출고·취소를 합산한다."""
    post_ship(client, key, [ship_row(inv_no="INV-S", serl=1, seq=1, unit_no="MFW-1-02", item_no="SPARE-01", qty="4", deliv_date="2027-03-01")])
    post_ship(client, key, [ship_row(inv_no="INV-S2", serl=1, seq=1, unit_no="MFW-1-02", item_no="SPARE-01", qty="6", deliv_date="2027-03-05")])
    with db() as s:
        sp = s.get(MfDelivItem, ship["items"][3])
        assert sp.delivered_qty == Decimal(10) and sp.last_deliv_date == D(2027, 3, 5)
        assert unit(s, ship, "u2").ship_status == "N" and hist(s, ship, "u2") == []
    post_ship(client, key, [ship_row(inv_no="INV-S2", serl=1, seq=2, kind="출고취소", unit_no="MFW-1-02", item_no="SPARE-01", qty="6", deliv_date="2027-03-06")])
    with db() as s:
        sp = s.get(MfDelivItem, ship["items"][3])
        assert sp.delivered_qty == Decimal(4) and sp.last_deliv_date == D(2027, 3, 1)      # 취소되지 않은 출고 중 가장 늦은 납품일


def test_7_6_2_item_choice_among_several(client, key, db, ship):
    """# 05 7.6 2: 같은 호기에 품번이 같은 행이 여럿이면 잔량이 남은 행 중 납품예정일이 가장 이른 행. 모두 잔량이 없으면 비운다(기납품수량은 안 건드린다)."""
    with db() as s:
        a = MfDelivItem(pjt_seq=ship["pjt"], erp_serl=10, unit_seq=ship["u2"], item_no="BOLT", qty=5, delivered_qty=5, deliv_plan_date=D(2027, 2, 1), is_unit_item=False)
        b = MfDelivItem(pjt_seq=ship["pjt"], erp_serl=11, unit_seq=ship["u2"], item_no="BOLT", qty=5, delivered_qty=0, deliv_plan_date=D(2027, 3, 1), is_unit_item=False)
        c = MfDelivItem(pjt_seq=ship["pjt"], erp_serl=12, unit_seq=ship["u2"], item_no="BOLT", qty=5, delivered_qty=0, deliv_plan_date=D(2027, 2, 15), is_unit_item=False)
        s.add_all([a, b, c])
        s.flush()
        ids = (a.deliv_seq, b.deliv_seq, c.deliv_seq)
    post_ship(client, key, [ship_row(inv_no="INV-B1", unit_no="MFW-1-02", item_no="BOLT", qty="2")])
    with db() as s:
        assert [s.get(MfDelivItem, i).delivered_qty for i in ids] == [Decimal(5), Decimal(0), Decimal(2)]    # 잔량이 있고 가장 이른 c
        s.get(MfDelivItem, ids[1]).delivered_qty = Decimal(5)
        s.get(MfDelivItem, ids[2]).delivered_qty = Decimal(5)
    r = post_ship(client, key, [ship_row(inv_no="INV-B2", unit_no="MFW-1-02", item_no="BOLT", qty="1")])
    assert r.json()["processed"] == 1
    with db() as s:
        assert s.scalars(select(MfShipment).where(MfShipment.inv_no == "INV-B2")).one().deliv_seq is None


def test_7_6_unit_item_missing_warns_and_keeps_unit(client, key, db, mfw):
    """# 05 7.6: 그 호기의 호기 품목 행이 납품품목에 없으면(받은 데이터 오류) 납품으로 바꾸지 않고 연동 기록에 경고를 남긴다. 출하 줄은 저장한다."""
    r = post_ship(client, key, [ship_row()])           # 이 프로젝트에는 납품품목을 만들지 않았다
    j = r.json()
    assert j["processed"] == 1 and len(j["warnings"]) == 1 and "호기 품목" in j["warnings"][0]
    with db() as s:
        assert unit(s, mfw).ship_status == "N" and s.scalars(select(MfShipment).where(MfShipment.inv_no != "202611150001")).first().deliv_seq is None


def test_9_3_bad_rows_do_not_block_others(client, key, db, ship):
    """# 05 9.3: 행 하나가 실패해도(모르는 호기번호·모르는 구분·수량 0·키 없음) 나머지는 처리하고 실패 행을 errors에 담는다. 틀린 행은 저장되지 않는다."""
    rows = [ship_row(inv_no="OK-1"), ship_row(inv_no="BAD-1", unit_no="MFW-1-99", item_no="X"), ship_row(inv_no="BAD-2", kind="반품"),
            ship_row(inv_no="BAD-3", qty="0"), ship_row(inv_no="", seq=1), {"inv_no": "BAD-4"}]
    r = post_ship(client, key, rows)
    j = r.json()
    assert r.status_code == 200 and j["processed"] == 1 and len(j["errors"]) == 5
    assert {e["key"].split("|")[0] for e in j["errors"]} == {"BAD-1", "BAD-2", "BAD-3", "", "BAD-4"}
    with db() as s:
        assert [x.inv_no for x in s.scalars(select(MfShipment).where(MfShipment.inv_no != "202611150001"))] == ["OK-1"]


def test_7_1_project_missing_holds_for_deliveries(client, key, db, mfw):
    """# 05 7.1 프로젝트 찾기: 프로젝트가 없으면 200으로 받고 보류한다(IF-PMS-02 전)."""
    r = post_ship(client, key, [ship_row()], erp_pjt_no="NOPJT-1")
    assert r.status_code == 200 and r.json()["held"] == 1 and r.json()["processed"] == 0
    with db() as s:
        assert s.scalars(select(MfShipment).where(MfShipment.inv_no != "202611150001")).first() is None


def test_6_deliveries_signature_and_body(client, key, mfw):
    """# 연동 계약 6: 서명이 없으면 거절. 프로젝트번호가 없는 본문은 422."""
    assert client.post(SH, json={"erp_pjt_no": "MFW-1", "rows": []}).status_code in (401, 403)
    assert post_ship(client, key, [], erp_pjt_no="").status_code == 422


def test_7_6_closed_or_hold_project_still_receives(client, key, db, ship):
    """# 05 7.1 종료·홀드 프로젝트: 그대로 받는다(출하는 프로젝트가 닫힌 뒤에도 생길 수 있다)."""
    from pms.modules.pj.models import PjProject

    with db() as s:
        s.get(PjProject, ship["pjt"]).mgmt_status_cd = code("2002", "종료")
    assert post_ship(client, key, [ship_row()]).json()["processed"] == 1


def test_9_3_erp_flat_body_one_row_per_request(client, key, db, ship):
    """# 05 9.3, 연동 계약 4.2: ERP가 실제로 보내는 모양(봉투 없이 행 하나가 본문, 호기번호 키 `erp_unit_no`)을 그대로 받는다.
    견본은 `plant-erp`의 `pj/interfaces/pms_delivery.py` `payload_of`가 만드는 키다."""
    import json

    from .mfkit import derive_sign_key, sign_headers

    with db() as s:
        u = unit(s, ship)
        u.deliv_plan_date = u.orig_deliv_date = D(2026, 12, 15)
    body = {"inv_no": "INV-2026-0077", "inv_serl": 1, "seq_no": 1, "ship_kind": "출고", "erp_pjt_no": "MFW-1", "erp_unit_no": "MFW-1-01",
            "item_no": "MFW-1-01", "item_name": "HRSG 1호기", "deliv_date": "2026-12-15", "qty": "1", "sec_grade": 2, "data_origin": 1}
    raw = json.dumps(body, ensure_ascii=False).encode()
    r = client.post(SH, content=raw, headers=sign_headers("erp-to-pms", derive_sign_key(key), raw, method="POST", url=SH))
    assert r.status_code == 200, r.text
    assert r.json()["processed"] == 1
    with db() as s:
        sh = s.scalars(select(MfShipment).where(MfShipment.inv_no == "INV-2026-0077")).one()
        assert sh.unit_seq == ship["u1"] and sh.qty == Decimal("1")
        assert unit(s, ship).ship_status == "Y" or unit(s, ship).ship_date == D(2026, 12, 15)


def test_unit_item_row_may_carry_the_project_item_number(client, key, db, mfw):
    """# ERP가 실제로 보내는 납품품목은 호기마다 한 행(수량 1, 그 호기 `unit_no`)이고 품번은 프로젝트 품목 그대로다(`MFW-1`). 호기번호와 같은 품번만 호기 품목으로 보면 그
    호기의 출고가 호기를 납품으로 바꾸지 못한다. 호기가 달린 행 중 품번이 호기번호 또는 프로젝트 품목 품번이면 호기 품목 행이다. 예비품(다른 품번)은 아니다."""
    from pms.modules.mf import services as mf
    from pms.modules.mf.models import MfDelivItem, MfUnit

    with db() as s:
        mf.save_units(s, pjt_seq=mfw["pjt"], rev="00", if_no="IF-PMS-02", units=[{"unit_no": "MFW-1-01"}, {"unit_no": "MFW-1-02"}],
                      deliv_items=[{"serl": 2, "unit_no": "MFW-1-01", "item_no": "MFW-1", "qty": 1, "deliv_plan_date": "2026-12-15"},
                                   {"serl": 3, "unit_no": "MFW-1-02", "item_no": "MFW-1-02", "qty": 1, "deliv_plan_date": "2027-03-31"},
                                   {"serl": 4, "unit_no": "MFW-1-02", "item_no": "SPARE-01", "qty": 2, "deliv_plan_date": "2027-03-31"}],
                      sec_grade=2, data_origin=1, if_request_id=None)
        s.commit()
    with db() as s:
        flags = {i.erp_serl: i.is_unit_item for i in s.scalars(select(MfDelivItem).where(MfDelivItem.pjt_seq == mfw["pjt"]))}
        assert flags == {2: True, 3: True, 4: False}
    r = post_ship(client, key, [ship_row(unit_no="MFW-1-01", item_no="MFW-1")])
    assert r.status_code == 200 and r.json()["errors"] == []
    with db() as s:
        u = s.scalars(select(MfUnit).where(MfUnit.erp_unit_no == "MFW-1-01")).one()
        assert u.ship_status == "Y" and u.deliv_date.isoformat() == "2026-12-15"
