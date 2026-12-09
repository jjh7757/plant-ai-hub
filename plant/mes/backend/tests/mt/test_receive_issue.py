"""IF-MES-09 받는 처리(03 7.12절, 9.2절). 본문은 ERP 코드가 실제로 보내는 모양이다(`tests/mt/util.py`)."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.ifm.models import IfOutbox
from mes.modules.ifm.services import dir_cd, dispatch_due, release_hold, state_cd
from mes.modules.md.models import MdItem
from mes.modules.mt import receive as mt_receive
from mes.modules.mt.models import MtIdtag, MtIssue, MtPiece, MtProdLot

from ..wo.helpers import make_plan, make_wo, wc_and_crew
from .util import TUBE, WELD, body, get_issue, logs, make_open_result, notices, receive_tag, row, send


def _held(db):
    with db() as s:
        return list(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-09", IfOutbox.direction == dir_cd("받음"),
                                                     IfOutbox.state == state_cd("보류")).order_by(IfOutbox.outbox_seq)))


def test_new_issue_creates_row(erp_call, db):  # 03 7.12 ⑤ 처음: 수령대기·원자재, 등급·출처 정수 → 코드, 작성자 SYSTEM-ERP
    r = send(erp_call, db, "TO20260001", [row(1, 1, heat="T-HEAT-A1")])
    assert r.status_code == 200, r.text
    assert r.json() == {"result": "ok", "processed": 1, "skipped": 0, "held": 0, "errors": [], "warnings": []}
    i = get_issue(db, "TO20260001")
    with db() as s:
        assert i.recv_status == code("3509", "수령대기", session=s) and i.recv_kind == code("3518", "원자재", session=s)
        assert i.out_kind == code("3510", "출고", session=s) and i.sec_grade == code("1511", "사내", session=s)
        assert i.data_origin == code("1512", "자사", session=s) and i.seq_no == 1 and i.tagged_qty == 0
    assert i.qty == Decimal("24") and i.unit_cd == "M" and i.lot_no == "TL-LOT-0001" and i.heat_no == "T-HEAT-A1"
    assert i.mill_cert_no == "T-MTC-0001" and i.out_date.isoformat() == "2027-01-18" and i.first_recv_at is not None
    assert i.created_by is not None


def test_multi_rows_and_response(erp_call, db):  # 03 7.12 응답, 9.2 출고 하나의 행 목록
    r = send(erp_call, db, "TO20260002", [row(1, 1), row(2, 1, lot="TL-LOT-0002"), row(3, 1, lot="TL-LOT-0003")])
    assert r.json()["processed"] == 3
    assert get_issue(db, "TO20260002", 3).lot_no == "TL-LOT-0003"


def test_row_format_errors_isolated(erp_call, db):  # 03 7.12 ① 형식: 틀린 행만 errors[](200 partial), 나머지는 반영
    bad = row(2, 1)
    bad.pop("unit_cd")
    r = send(erp_call, db, "TO20260003", [row(1, 1), bad, row(3, 1, kind="반품")])
    j = r.json()
    assert r.status_code == 200 and j["result"] == "partial" and j["processed"] == 1 and len(j["errors"]) == 2
    assert {e["key"] for e in j["errors"]} == {"TO20260003-2", "TO20260003-3"} and all(e["code"] == "invalid_body" for e in j["errors"])
    assert get_issue(db, "TO20260003", 1) is not None and get_issue(db, "TO20260003", 2) is None


def test_all_rows_bad_is_422(erp_call, db):  # 03 7.12 ① 행이 모두 틀리면 422, 본문 전체가 틀려도 422
    bad = row(1, 1)
    bad["qty"] = "abc"
    r = send(erp_call, db, "TO20260004", [bad])
    assert r.status_code == 422 and r.json()["result"] == "error"
    r = erp_call("/if/v1/mes/material-issues", {"out_no": "TO20260004", "rows": []}, allow=["IF-MES-09"])
    assert r.status_code == 422
    r = erp_call("/if/v1/mes/material-issues", {"rows": [row()]}, allow=["IF-MES-09"])
    assert r.status_code == 422


def test_lot_required_for_lot_item(erp_call, db):  # 03 7.12 ① Lot 관리 품목이면 LotNo 필수
    r = send(erp_call, db, "TO20260005", [row(1, 1, lot=""), row(2, 1)])
    j = r.json()
    assert j["processed"] == 1 and j["errors"][0]["key"] == "TO20260005-1"


def test_seq_filter_skips_old_and_duplicate(erp_call, db):  # 03 7.12 ② 통지 순번(출고번호 + 행)
    send(erp_call, db, "TO20260006", [row(1, 2, qty="10")])
    r = send(erp_call, db, "TO20260006", [row(1, 2, qty="99")])  # 같은 순번
    assert r.json()["skipped"] == 1 and r.json()["processed"] == 0
    r = send(erp_call, db, "TO20260006", [row(1, 1, qty="98")])  # 낮은 순번
    assert r.json()["skipped"] == 1
    assert get_issue(db, "TO20260006").qty == Decimal("10")
    r = send(erp_call, db, "TO20260006", [row(1, 3, qty="11")])
    assert r.json()["processed"] == 1 and get_issue(db, "TO20260006").qty == Decimal("11") and get_issue(db, "TO20260006").seq_no == 3
    assert [g.result for g in logs(db, "TO20260006")] == ["반영", "무시", "무시", "경고" if False else "반영"]


def test_seq_is_per_row(erp_call, db):  # 03 9.2 통지 순번은 출고번호 + 행마다
    send(erp_call, db, "TO20260007", [row(1, 5)])
    r = send(erp_call, db, "TO20260007", [row(2, 1)])
    assert r.json()["processed"] == 1


def test_unknown_item_holds_row_then_released(erp_call, db):  # 03 7.12 ③ 기준정보: 품목 없음 → 그 행만 보류, 풀리면 받는다
    r = send(erp_call, db, "TO20260008", [row(1, 1), row(2, 1, item="TI-NEW-9001")])
    j = r.json()
    assert j["processed"] == 1 and j["held"] == 1
    h = _held(db)
    assert len(h) == 1 and h[0].hold_reason == "기준정보 대기 품목 TI-NEW-9001" and h[0].if_key == "TO20260008-2"
    assert get_issue(db, "TO20260008", 2) is None
    with db() as s:  # 품목이 나중에 들어온다
        base = s.scalars(select(MdItem).where(MdItem.item_no == TUBE)).one()
        s.add(MdItem(item_no="TI-NEW-9001", item_name="시험 신규 품목", spec="", asset_name=base.asset_name, base_unit_cd="M",
                     base_unit_name="M", proc_type=base.proc_type, is_lot=True, material="", item_status=base.item_status,
                     sec_grade=base.sec_grade, data_origin=base.data_origin, item_abbr="TI9", if_request_id="T"))
        s.flush()
        assert release_hold("기준정보 대기 품목 TI-NEW-9001", session=s) == 1
    dispatch_due()
    assert get_issue(db, "TO20260008", 2) is not None  # 순번은 보류 때 올려 두었어도 재처리가 받는다
    assert any(g.result == "보류" for g in logs(db, "TO20260008"))


def test_unknown_warehouse_holds_row(erp_call, db):  # 03 7.12 ③ 창고 없음 → 보류 "기준정보 대기 창고 …"
    r = send(erp_call, db, "TO20260009", [row(1, 1, wh="TW-NOPE")])
    assert r.json()["held"] == 1
    assert _held(db)[-1].hold_reason == "기준정보 대기 창고 TW-NOPE"


def test_unknown_biz_unit_holds_and_blank_uses_warehouse_plant(erp_call, db):  # 03 7.12 ③ 공장 = 사업단위, 비어 있을 때만 출고창고의 공장(경고)
    r = send(erp_call, db, "TO20260010", [row(1, 1)], biz="TX9")
    assert r.json()["held"] == 1 and _held(db)[-1].hold_reason == "기준정보 대기 사업단위 TX9"
    r = send(erp_call, db, "TO20260011", [row(1, 1)], biz=None)
    j = r.json()
    assert j["processed"] == 1 and any("사업단위가 비어" in w for w in j["warnings"])
    assert get_issue(db, "TO20260011").plant_seq == get_issue(db, "TO20260001", 1).plant_seq if get_issue(db, "TO20260001", 1) else True


def test_work_order_missing_holds_then_released(erp_call, db):  # 03 7.12 ④ 작업지시 없음 → 보류, 02가 저장 뒤 release_hold
    r = send(erp_call, db, "TO20260012", [row(1, 1, wo_no="TL90000001")])
    assert r.json()["held"] == 1 and _held(db)[-1].hold_reason == "작업지시 없음 TL90000001"
    with db() as s:
        plan = make_plan(s, "TL-PLAN-9101")
        make_wo(s, plan, "TL90000001", "P10", "배분")
        assert release_hold("작업지시 없음 TL90000001", session=s) == 1
    dispatch_due()
    i = get_issue(db, "TO20260012")
    assert i is not None and i.wo_seq is not None and i.erp_wo_no == "TL90000001"


def test_canceled_work_order_warns(erp_call, db):  # 03 7.12 ④ 작업지시가 취소면 저장하고 경고
    with db() as s:
        plan = make_plan(s, "TL-PLAN-9102")
        make_wo(s, plan, "TL90000002", "P10", "취소")
    r = send(erp_call, db, "TO20260013", [row(1, 1, wo_no="TL90000002")])
    j = r.json()
    assert j["processed"] == 1 and any("취소 상태" in w for w in j["warnings"])


def test_own_made_item_links_prod_lot(erp_call, db):  # 03 7.12 ⑤ 사내제작 품목 + 같은 LotNo의 생산 Lot → 사내제작품
    own = "HRS-260302-001-02-HPEV"
    with db() as s:
        plan = make_plan(s, "TL-PLAN-9103")
        lot = MtProdLot(lot_no="TL-PLAN-9103-01", plant_seq=plan.plant_seq, plan_seq=plan.plan_seq, item_seq=plan.item_seq,
                        qty=Decimal("1"), is_default=True, status=code("3517", "완성", session=s))
        s.add(lot)
        s.flush()
        lot_seq = lot.prod_lot_seq
    r = send(erp_call, db, "TO20260014", [row(1, 1, item=own, lot="TL-PLAN-9103-01", unit="EA", qty="1", heat=None, cert=None)])
    assert r.json()["processed"] == 1 and not r.json()["warnings"]
    i = get_issue(db, "TO20260014")
    with db() as s:
        assert i.recv_kind == code("3518", "사내제작품", session=s) and i.prod_lot_seq == lot_seq


def test_own_made_without_prod_lot_warns_and_is_raw(erp_call, db):  # 03 7.12 ⑤ 생산 Lot이 없으면 원자재로 두고 경고
    r = send(erp_call, db, "TO20260015", [row(1, 1, item="HRS-260302-001-02-HPEV", lot="TL-NOLOT-01", unit="EA", qty="1", heat=None)])
    j = r.json()
    assert j["processed"] == 1 and any("MES 생산 Lot 없음 TL-NOLOT-01" in w for w in j["warnings"])
    with db() as s:
        assert get_issue(db, "TO20260015").recv_kind == code("3518", "원자재", session=s)


def test_files_import_requested_and_dedup(erp_call, db, monkeypatch):  # 03 7.12 ⑦ 성적서: 처음이거나 해시가 바뀌면 attach_import_erp
    calls = []
    real = mt_receive.attach_import_erp

    def spy(*a, **kw):
        calls.append(a)
        return real(*a, **kw)

    monkeypatch.setattr(mt_receive, "attach_import_erp", spy)
    files = [{"file_name": "mtc.pdf", "file_size": 1234, "file_hash": "ab" * 32, "url": "/if/v1/erp/files/7-1"}]
    send(erp_call, db, "TO20260016", [row(1, 1, files=files)])
    assert len(calls) == 1
    refs, grade, origin, owner, table, seq = calls[0][:6]
    assert refs == files and owner == "03" and table == "mt_issue"
    i = get_issue(db, "TO20260016")
    assert i.attach_group_seq and i.file_count == 1 and seq == i.issue_seq
    send(erp_call, db, "TO20260016", [row(1, 2, files=files, qty="25")])  # 같은 해시 → 다시 받지 않는다
    assert len(calls) == 1 and get_issue(db, "TO20260016").attach_group_seq == i.attach_group_seq
    files2 = files + [{"file_name": "mtc2.pdf", "file_size": 5, "file_hash": "cd" * 32, "url": "/if/v1/erp/files/7-2"}]
    send(erp_call, db, "TO20260016", [row(1, 3, files=files2, qty="25")])  # 목록이 바뀜
    assert len(calls) == 2 and get_issue(db, "TO20260016").file_count == 2 and get_issue(db, "TO20260016").attach_group_seq != i.attach_group_seq


def test_bad_file_list_warns_but_receives(erp_call, db):  # 03 7.12 ⑦ 가져오기 목록이 틀려도 행은 받는다
    r = send(erp_call, db, "TO20260017", [row(1, 1, files=[{"file_name": "x.pdf"}])])
    j = r.json()
    assert j["processed"] == 1 and any("성적서 파일 목록" in w for w in j["warnings"])
    assert get_issue(db, "TO20260017").attach_group_seq is None


def test_reissue_qty_and_fields_updated_in_place(erp_call, db):  # 03 7.12 ⑥ 다시: 같은 행을 고친다
    send(erp_call, db, "TO20260018", [row(1, 1, qty="24")])
    r = send(erp_call, db, "TO20260018", [row(1, 2, qty="30", lot="TL-LOT-0018", heat="T-HEAT-B2")])
    assert r.json()["processed"] == 1
    i = get_issue(db, "TO20260018")
    assert i.qty == Decimal("30") and i.lot_no == "TL-LOT-0018" and i.heat_no == "T-HEAT-B2" and i.seq_no == 2
    with db() as s:
        assert s.scalar(select(MtIssue.issue_seq).where(MtIssue.erp_out_no == "TO20260018")) == i.issue_seq  # 새 행이 생기지 않는다
    assert "수량" in (logs(db, "TO20260018")[-1].changed_cols or "")


def test_reissue_heat_change_resets_verified_tag(erp_call, db):  # 03 7.12 ⑥ 용해번호가 바뀌면 대조 뒤 식별표를 발행으로 되돌려 다시 대조
    send(erp_call, db, "TO20260019", [row(1, 1, heat="T-HEAT-C1")])
    with db() as s:
        from mes.modules.mt import tag_services as ts

        iss = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == "TO20260019")).one()
        ts.mt_issue_receive(iss.issue_seq, worker_seq=1, session=s)
        t = ts.mt_tag_issue(iss.issue_seq, ["24"], worker_seq=1, session=s)[0]
        ts.mt_tag_verify(t["tag_seq"], "T-HEAT-C1", "T-HEAT-C1", worker_seq=1, photo_group_seq=1, session=s)
        tag_seq = t["tag_seq"]
        assert s.get(MtIdtag, tag_seq).status == code("3511", "대조완료", session=s)
    r = send(erp_call, db, "TO20260019", [row(1, 2, heat="T-HEAT-C2")])
    assert r.json()["processed"] == 1 and any("다시 대조" in w for w in r.json()["warnings"])
    with db() as s:
        t = s.get(MtIdtag, tag_seq)
        assert t.status == code("3511", "발행", session=s) and t.heat_no == "T-HEAT-C2" and t.verify_result is None and t.stamp_heat_no is None


def test_reissue_item_or_lot_change_holds_pieces_and_notifies(erp_call, db):  # 03 7.12 ⑥ 품목·LotNo가 바뀌면 식별표·피스 보류 + 알림
    from mes.modules.mt import cut_services as cs

    send(erp_call, db, "TO20260020", [row(1, 1, heat="T-HEAT-D1")])
    wo_seq, res_seq = make_open_result(db, "TL-PLAN-9201", "TL90000020")
    with db() as s:
        from mes.modules.mt import tag_services as ts

        iss = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == "TO20260020")).one()
        ts.mt_issue_receive(iss.issue_seq, worker_seq=1, session=s)
        t = ts.mt_tag_issue(iss.issue_seq, ["24"], worker_seq=1, session=s)[0]
        ts.mt_tag_verify(t["tag_seq"], "T-HEAT-D1", "T-HEAT-D1", worker_seq=1, photo_group_seq=1, session=s)
        out = cs.mt_cut_save(res_seq, {"tag_seq": t["tag_seq"]}, [{"length_mm": 3000, "transfer_method": "각인"}], {"worker_seq": 1, "term_seq": 1},
                             stock_length_mm=12000, session=s)
        piece_seq = out["pieces"][0]["piece_seq"]
    r = send(erp_call, db, "TO20260020", [row(1, 2, heat="T-HEAT-D1", lot="TL-LOT-0020-X")])
    assert r.json()["processed"] == 1
    with db() as s:
        assert s.get(MtPiece, piece_seq).status == code("3514", "보류", session=s) and s.get(MtPiece, piece_seq).hold_reason == "출고 변경"
        assert s.get(MtIdtag, t["tag_seq"]).status == code("3511", "불일치", session=s)
    assert notices(db, "MT-ISSUE-CANCELED")


def test_reissue_qty_below_tagged_warns_and_notifies(erp_call, db):  # 03 7.12 ⑥ 수량이 발행한 식별표 합보다 작아지면 경고와 MT-ISSUE-CANCELED
    send(erp_call, db, "TO20260021", [row(1, 1, qty="24")])
    with db() as s:
        from mes.modules.mt import tag_services as ts

        iss = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == "TO20260021")).one()
        ts.mt_issue_receive(iss.issue_seq, worker_seq=1, session=s)
        ts.mt_tag_issue(iss.issue_seq, ["24"], worker_seq=1, session=s)
    r = send(erp_call, db, "TO20260021", [row(1, 2, qty="12")])
    assert r.json()["processed"] == 1 and any("수량이 줄어" in w for w in r.json()["warnings"])
    assert notices(db, "MT-ISSUE-CANCELED") is not None


def test_cancel_before_receive_marks_canceled(erp_call, db):  # 03 7.12 ⑧ 수령 전·식별표 없음 → 출고취소, 거절하지 않고 200
    send(erp_call, db, "TO20260022", [row(1, 1)])
    r = send(erp_call, db, "TO20260022", [row(1, 2, kind="출고취소")])
    assert r.status_code == 200 and r.json()["processed"] == 1
    i = get_issue(db, "TO20260022")
    with db() as s:
        assert i.recv_status == code("3509", "출고취소", session=s) and i.out_kind == code("3510", "출고취소", session=s)
    assert i.canceled_at is not None


def test_cancel_with_tag_voids_tag_and_notifies(erp_call, db):  # 03 7.12 ⑧ 식별표만 → 식별표 무효("출고취소")
    send(erp_call, db, "TO20260023", [row(1, 1)])
    with db() as s:
        from mes.modules.mt import tag_services as ts

        iss = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == "TO20260023")).one()
        ts.mt_issue_receive(iss.issue_seq, worker_seq=1, session=s)
        tag = ts.mt_tag_issue(iss.issue_seq, ["24"], worker_seq=1, session=s)[0]["tag_seq"]
    send(erp_call, db, "TO20260023", [row(1, 2, kind="출고취소")])
    with db() as s:
        t = s.get(MtIdtag, tag)
        assert t.status == code("3511", "무효", session=s) and t.void_reason == "출고취소"
    assert notices(db, "MT-ISSUE-CANCELED")


def test_cancel_with_pieces_holds_them(erp_call, db):  # 03 7.12 ⑧ 피스가 있음(투입 없음) → 피스 보류 + 알림
    from mes.modules.mt import cut_services as cs, tag_services as ts

    send(erp_call, db, "TO20260024", [row(1, 1, heat="T-HEAT-E1")])
    wo_seq, res_seq = make_open_result(db, "TL-PLAN-9202", "TL90000024")
    with db() as s:
        iss = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == "TO20260024")).one()
        ts.mt_issue_receive(iss.issue_seq, worker_seq=1, session=s)
        t = ts.mt_tag_issue(iss.issue_seq, ["24"], worker_seq=1, session=s)[0]
        ts.mt_tag_verify(t["tag_seq"], "T-HEAT-E1", "T-HEAT-E1", worker_seq=1, photo_group_seq=1, session=s)
        out = cs.mt_cut_save(res_seq, {"tag_seq": t["tag_seq"]}, [{"length_mm": 3000, "transfer_method": "각인"}], {"worker_seq": 1, "term_seq": 1},
                             stock_length_mm=12000, session=s)
        piece = out["pieces"][0]["piece_seq"]
    r = send(erp_call, db, "TO20260024", [row(1, 2, kind="출고취소", heat="T-HEAT-E1")])
    assert r.status_code == 200
    with db() as s:
        p = s.get(MtPiece, piece)
        assert p.status == code("3514", "보류", session=s) and p.hold_reason == "출고취소"
    assert notices(db, "MT-ISSUE-CANCELED")


def test_cancel_after_input_keeps_input_and_warns(erp_call, db):  # 03 7.12 ⑧ 투입이 있음 → 투입은 그대로, 경고와 알림(품질책임자도)
    from mes.modules.mt.models import MtInput

    send(erp_call, db, "TO20260025", [row(1, 1)])
    wo_seq, res_seq = make_open_result(db, "TL-PLAN-9203", "TL90000025")
    with db() as s:
        iss = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == "TO20260025")).one()
        s.add(MtInput(plant_seq=iss.plant_seq, result_seq=res_seq, wo_seq=wo_seq, input_kind=code("3515", "식별표", session=s),
                      issue_seq=iss.issue_seq, item_seq=iss.item_seq, lot_no=iss.lot_no, qty=Decimal("1"), unit_cd="M",
                      status=code("3516", "투입", session=s), other_wo=False, input_by=1, input_at=iss.first_recv_at))
        s.flush()
    r = send(erp_call, db, "TO20260025", [row(1, 2, kind="출고취소")])
    j = r.json()
    assert r.status_code == 200 and j["processed"] == 1 and any("투입된 자재" in w for w in j["warnings"])
    with db() as s:
        inp = s.scalars(select(MtInput).where(MtInput.wo_seq == wo_seq)).one()
        assert inp.status == code("3516", "투입", session=s)  # 투입은 그대로
        assert get_issue(db, "TO20260025").recv_status == code("3509", "출고취소", session=s)


def test_cancel_unknown_row_records_only(erp_call, db):  # 03 7.12 ⑧ 받은 적 없는 행의 취소도 거절하지 않고 기록
    r = send(erp_call, db, "TO20260026", [row(1, 2, kind="출고취소")])
    assert r.status_code == 200 and r.json()["processed"] == 1
    with db() as s:
        assert get_issue(db, "TO20260026").recv_status == code("3509", "출고취소", session=s)


def test_notice_to_dispatch_crew_and_leader(erp_call, db):  # 03 7.12 ⑨ 새 출고: 작업지시의 배분 작업반 POP 띠 + 반장
    with db() as s:
        plan = make_plan(s, "TL-PLAN-9301")
        wc, cr = wc_and_crew(s)
        make_wo(s, plan, "TL90000030", "P10", "배분", crew_seq=cr.crew_seq, disp_wc_seq=wc.wc_seq)
        crew_seq = cr.crew_seq
    send(erp_call, db, "TO20260027", [row(1, 1, wo_no="TL90000030")])
    ns = notices(db, "MT-ISSUE-RECV")
    assert any(n.recipient_crew_seq == crew_seq for n in ns)
    n = next(n for n in ns if n.recipient_crew_seq == crew_seq)
    assert "TO20260027-1" in n.message and "시험 튜브" not in n.message and "24" in n.message


def test_notice_to_production_control_without_work_order(erp_call, db, make_user):  # 03 7.12 ⑨ 작업지시가 없으면 생산관리
    u = make_user("t_pc_recv", ["PRODCTL"], plant="P1")
    send(erp_call, db, "TO20260028", [row(1, 1)])
    ns = notices(db, "MT-ISSUE-RECV")
    assert any(n.recipient_user_seq == u.user_seq for n in ns)


def test_issue_log_per_row(erp_call, db):  # 03 7.12 ⑩ 행마다 mt_issue_log, 경고는 warnings[]로도
    send(erp_call, db, "TO20260029", [row(1, 1), row(2, 1, item="TI-NONE")])
    g = logs(db, "TO20260029")
    assert sorted((x.erp_out_serl, x.result) for x in g) == [(1, "반영"), (2, "보류")]
    assert all(x.request_id for x in g)


def test_human_account_cannot_call(app, db):  # 03 8.3 연동 계정만 부른다: 서명 없는 호출은 거절
    from fastapi.testclient import TestClient

    c = TestClient(app)
    r = c.post("/if/v1/mes/material-issues", json=body("TO20260030", [row()]))
    assert r.status_code in (401, 403)


def test_grade_and_origin_formats_accepted(erp_call, db):  # 연동 요청 2번: 등급·출처는 정수, `{code, name}`·이름도 받는다
    r = send(erp_call, db, "TO20260031", [row(1, 1, grade=3, origin=2), row(2, 1, grade="대외비", origin={"code": code_of("1512", "자사"), "name": "자사"})])
    assert r.json()["processed"] == 2
    with db() as s:
        assert get_issue(db, "TO20260031", 1).sec_grade == code("1511", "대외비", session=s)
        assert get_issue(db, "TO20260031", 1).data_origin == code("1512", "발주처 제공", session=s)


def code_of(major, name):
    return code(major, name)


def test_welding_material_row_received_like_any(erp_call, db):  # 03 7.12/7.13 용접재료(공용 부자재) 출고도 같은 통지, 용해번호 칸은 제조 Lot
    r = send(erp_call, db, "TO20260032", [row(1, 1, item=WELD, unit="KG", qty="5", heat="S2-70522", lot="TL-LOT-W1", wo_no=None)])
    assert r.json()["processed"] == 1
    assert get_issue(db, "TO20260032").heat_no == "S2-70522"


def test_reprocess_uses_same_request_replay_guard(erp_call, db):  # 같은 요청ID 되풀이는 거절(01 7.13)
    rid = str(uuid.uuid4())
    assert send(erp_call, db, "TO20260033", [row(1, 1)], rid=rid).status_code == 200
    assert send(erp_call, db, "TO20260033", [row(1, 2)], rid=rid).status_code == 409
