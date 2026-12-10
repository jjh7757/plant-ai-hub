"""자재 수령·식별표 발행·용해번호 대조·IF-MES-05 자재 식별 확인 (03 7.13·7.14절, 9.5절)."""

from __future__ import annotations

import json
import re
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.ifm.models import IfOutbox
from mes.modules.ifm.services import dir_cd, dispatch_due
from mes.modules.md.models import MdWorker
from mes.modules.mt import cut_services as cs
from mes.modules.mt import tag_services as ts
from mes.modules.mt.models import MtIdtag, MtIssue, MtPiece, MtProdLot

from ..wo.helpers import make_plan
from .util import NOW, TUBE, WELD, get_issue, make_open_result, notices, receive_tag, row, send


def _new_issue(erp_call, db, out_no, **kw):
    r = send(erp_call, db, out_no, [row(1, 1, **kw)])
    assert r.status_code == 200, r.text
    return get_issue(db, out_no).issue_seq


def _outbox(db, tag_no):
    with db() as s:
        rows = list(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-05", IfOutbox.if_key == tag_no, IfOutbox.direction == dir_cd("보냄"))
                              .order_by(IfOutbox.outbox_seq)))
        for r in rows:
            s.expunge(r)
        return rows


def test_receive_confirm(erp_call, db):  # 03 7.13 수령 확인: 수령대기 → 수령(받은 사람·일시)
    iss = _new_issue(erp_call, db, "TO20260101")
    with db() as s:
        r = ts.mt_issue_receive(iss, worker_seq=7, term_seq=3, session=s)
        assert r["recv_status_name"] == "수령" and r["warnings"] == []
        i = s.get(MtIssue, iss)
        assert i.received_by == 7 and i.received_at is not None
        with pytest.raises(ts.MtReject) as e:
            ts.mt_issue_receive(iss, worker_seq=7, session=s)
        assert e.value.code == "already_received"


def test_receive_confirm_rejects_canceled(erp_call, db):  # 03 7.13: 출고취소된 자재는 수령할 수 없다
    iss = _new_issue(erp_call, db, "TO20260102")
    send(erp_call, db, "TO20260102", [row(1, 2, kind="출고취소")])
    with db() as s:
        with pytest.raises(ts.MtReject) as e:
            ts.mt_issue_receive(iss, worker_seq=1, session=s)
        assert e.value.code == "issue_canceled"


def test_receive_confirm_own_made_goes_identified_with_warning(erp_call, db):  # 03 7.13: 사내제작품은 수령 확인으로 바로 식별완료(생산 Lot이 완성이 아니면 경고)
    with db() as s:
        plan = make_plan(s, "TL-PLAN-9401")
        s.add(MtProdLot(lot_no="TL-PLAN-9401-01", plant_seq=plan.plant_seq, plan_seq=plan.plan_seq, item_seq=plan.item_seq, qty=Decimal("1"),
                        is_default=True, status=code("3517", "생산중", session=s)))
    iss = _new_issue(erp_call, db, "TO20260103", item="HRS-260302-001-02-HPEV", lot="TL-PLAN-9401-01", unit="EA", qty="1", heat=None)
    with db() as s:
        r = ts.mt_issue_receive(iss, worker_seq=1, session=s)
        assert r["recv_status_name"] == "식별완료" and r["warnings"] and "완성" in r["warnings"][0]
        with pytest.raises(ts.MtReject) as e:  # 식별표 없이 생산 Lot으로 식별한다
            ts.mt_tag_issue(iss, ["1"], worker_seq=1, session=s)
        assert e.value.code in ("own_made", "fully_tagged")


def test_issue_tag_needs_receive_first(erp_call, db):  # 03 7.13 식별표 발행: 수령한 원자재 행에서
    iss = _new_issue(erp_call, db, "TO20260104")
    with db() as s:
        with pytest.raises(ts.MtReject) as e:
            ts.mt_tag_issue(iss, ["24"], worker_seq=1, session=s)
        assert e.value.code == "not_received"


def test_issue_tag_number_fields_and_split(erp_call, db):  # 03 7.13: 번호 MI+YYYYMMDD+4, 값은 출고 통지에서 복사, 나누어 발행, 합 ≤ 미식별 수량
    iss = _new_issue(erp_call, db, "TO20260105", heat="T-HEAT-F1", cert="T-MTC-F1")
    with db() as s:
        ts.mt_issue_receive(iss, worker_seq=9, session=s)
        made = ts.mt_tag_issue(iss, ["10", "8"], worker_seq=9, term_seq=2, location="랙 R-1", session=s)
        assert len(made) == 2 and all(re.fullmatch(r"MI\d{8}\d{4}", m["tag_no"]) for m in made)
        assert made[1]["tag_no"] > made[0]["tag_no"]
        t = s.get(MtIdtag, made[0]["tag_seq"])
        assert (t.lot_no, t.heat_no, t.mill_cert_no, t.unit_cd, t.qty, t.remain_qty, t.used_qty) == ("TL-LOT-0001", "T-HEAT-F1", "T-MTC-F1", "M", Decimal("10"),
                                                                                                          Decimal("10"), Decimal("0"))
        assert t.status == code("3511", "발행", session=s) and t.issued_by == 9 and t.issue_term_seq == 2 and t.location == "랙 R-1"
        assert t.pjt_no == "HRS-260302-001" and t.unit_no == "2" and t.sec_grade == code("1511", "사내", session=s)
        i = s.get(MtIssue, iss)
        assert i.tagged_qty == Decimal("18") and i.recv_status == code("3509", "수령", session=s)
        with pytest.raises(ts.MtReject) as e:  # 남은 6 초과
            ts.mt_tag_issue(iss, ["7"], worker_seq=9, session=s)
        assert e.value.code == "over_qty"
        with pytest.raises(ts.MtReject) as e:
            ts.mt_tag_issue(iss, ["0"], worker_seq=9, session=s)
        assert e.value.code == "bad_qty"
        with pytest.raises(ts.MtReject) as e:
            ts.mt_tag_issue(iss, ["abc"], worker_seq=9, session=s)
        assert e.value.code == "bad_qty"
        ts.mt_tag_issue(iss, ["6"], worker_seq=9, session=s)
        with pytest.raises(ts.MtReject) as e:
            ts.mt_tag_issue(iss, ["1"], worker_seq=9, session=s)
        assert e.value.code == "fully_tagged"


def test_verify_match_enqueues_idcheck(erp_call, db, erp_mock):  # 03 7.14 일치: 대조완료 + IF-MES-05(결과 일치) / 9.5 항목
    seen = erp_mock()
    iss = _new_issue(erp_call, db, "TO20260106", heat="6A2107K", cert="HBS-MTC-2611-0457")
    with db() as s:
        w = s.scalars(select(MdWorker).where(MdWorker.emp_no == "190027")).one()
        ts.mt_issue_receive(iss, worker_seq=w.worker_seq, session=s)
        tag = ts.mt_tag_issue(iss, ["24"], worker_seq=w.worker_seq, session=s)[0]
        r = ts.mt_tag_verify(tag["tag_seq"], "6a-2107 k", "6A2107K", worker_seq=w.worker_seq, photo_group_seq=1, session=s)  # 대소문자·공백·-는 뺀다
        assert r["matched"] and r["status_name"] == "대조완료" and r["verify_result_name"] == "일치" and r["seq_no"] == 1
        t = s.get(MtIdtag, tag["tag_seq"])
        assert t.stamp_heat_no == "6a-2107 k" and t.cert_heat_no == "6A2107K" and t.verified_by == w.worker_seq and t.verified_at and t.id_seq_no == 1
        assert s.get(MtIssue, iss).recv_status == code("3509", "식별완료", session=s)  # 수량이 모두 나갔고 모두 대조완료
    ob = _outbox(db, tag["tag_no"])
    assert len(ob) == 1 and ob[0].path.endswith("/erp/mes/material-ids") and ob[0].seq_no == 1
    p = json.loads(ob[0].payload)
    assert p == {"tag_no": tag["tag_no"], "item_no": TUBE, "qty": "24", "unit_cd": "M", "lot_no": "TL-LOT-0001", "heat_no": "6a-2107 k",
                 "verify_result": "일치", "cert_heat_no": "6A2107K", "verified_emp_no": "190027", "verified_at": p["verified_at"],
                 "out_no": "TO20260106", "out_serl": 1, "seq_no": 1}
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", p["verified_at"])
    dispatch_due()  # 가짜 ERP로 송신까지
    assert any(rq.url.path.endswith("/if/v1/erp/mes/material-ids") for rq in seen)
    sent = json.loads(next(rq for rq in seen if rq.url.path.endswith("material-ids")).content)
    assert sent["tag_no"] == tag["tag_no"] and sent["seq_no"] == 1 and sent["verify_result"] == "일치"


def test_verify_again_raises_seq_same_key(erp_call, db):  # 03 7.14 다시 대조: 같은 식별표 번호로 순번을 올려 다시 보낸다(옛 대기 건은 취소)
    iss = _new_issue(erp_call, db, "TO20260107", heat="T-HEAT-G1")
    with db() as s:
        ts.mt_issue_receive(iss, worker_seq=1, session=s)
        tag = ts.mt_tag_issue(iss, ["24"], worker_seq=1, session=s)[0]
        ts.mt_tag_verify(tag["tag_seq"], "T-HEAT-G1", "T-HEAT-G1", worker_seq=1, photo_group_seq=1, session=s)
        r = ts.mt_tag_verify(tag["tag_seq"], "T-HEAT-G1", "T-HEAT-G1", worker_seq=2, photo_group_seq=1, session=s)
        assert r["seq_no"] == 2 and s.get(MtIdtag, tag["tag_seq"]).verified_by == 2
    ob = _outbox(db, tag["tag_no"])
    assert [o.seq_no for o in ob] == [1, 2] and json.loads(ob[1].payload)["seq_no"] == 2
    from mes.modules.ifm.services import state_cd

    assert ob[0].state == state_cd("취소") and ob[1].state == state_cd("대기")  # 옛 대기 건은 새 건으로 대체(공용 장치)


def test_verify_mismatch_blocks_and_notifies(erp_call, db, make_user):  # 03 7.14 불일치: 상태 불일치, 피스 보류, MT-HEAT-MISMATCH, IF-MES-05(불일치)
    qa = make_user("t_qa_mm", ["QAMGR"], plant="P1")
    iss = _new_issue(erp_call, db, "TO20260108", heat="T-HEAT-H1")
    with db() as s:
        ts.mt_issue_receive(iss, worker_seq=1, session=s)
        tag = ts.mt_tag_issue(iss, ["24"], worker_seq=1, session=s)[0]
        r = ts.mt_tag_verify(tag["tag_seq"], "T-HEAT-H9", "T-HEAT-H1", worker_seq=1, photo_group_seq=1, note="각인 흐림", session=s)
        assert not r["matched"] and r["status_name"] == "불일치" and r["verify_result_name"] == "불일치"
        t = s.get(MtIdtag, tag["tag_seq"])
        assert t.mismatch_note == "각인 흐림" and t.stamp_heat_no == "T-HEAT-H9"
        assert s.get(MtIssue, iss).recv_status == code("3509", "수령", session=s)  # 식별완료가 아니다
        reason = ts.tag_block_reason(s, t)
        assert reason and reason[0] == "mismatch"
    ns = notices(db, "MT-HEAT-MISMATCH")
    assert any(n.recipient_user_seq == qa.user_seq and "T-HEAT-H9" in n.message and "T-HEAT-H1" in n.message for n in ns)
    p = json.loads(_outbox(db, tag["tag_no"])[-1].payload)
    assert p["verify_result"] == "불일치" and p["heat_no"] == "T-HEAT-H9" and p["cert_heat_no"] == "T-HEAT-H1"
    with db() as s:  # 불일치 식별표는 다시 대조할 수 없다(품질책임자 해제 먼저)
        with pytest.raises(ts.MtReject) as e:
            ts.mt_tag_verify(tag["tag_seq"], "T-HEAT-H1", "T-HEAT-H1", worker_seq=1, photo_group_seq=1, session=s)
        assert e.value.code == "bad_status"


def test_verify_all_three_must_match(erp_call, db):  # 03 7.14 세 값(ERP·각인·성적서)이 모두 같아야 일치
    iss = _new_issue(erp_call, db, "TO20260109", heat="T-HEAT-I1")
    with db() as s:
        ts.mt_issue_receive(iss, worker_seq=1, session=s)
        tag = ts.mt_tag_issue(iss, ["24"], worker_seq=1, session=s)[0]
        r = ts.mt_tag_verify(tag["tag_seq"], "T-HEAT-I1", "T-HEAT-I2", worker_seq=1, photo_group_seq=1, session=s)  # 각인은 ERP와 같지만 성적서가 다름
        assert not r["matched"]


def test_verify_requires_both_values(erp_call, db):  # 03 5.10 ①: 사람이 두 값을 직접 넣는다(빈 값 거절)
    iss = _new_issue(erp_call, db, "TO20260110")
    with db() as s:
        ts.mt_issue_receive(iss, worker_seq=1, session=s)
        tag = ts.mt_tag_issue(iss, ["24"], worker_seq=1, session=s)[0]
        for a, b in (("", "X"), ("X", " "), (None, None)):
            with pytest.raises(ts.MtReject) as e:
                ts.mt_tag_verify(tag["tag_seq"], a, b, worker_seq=1, photo_group_seq=1, session=s)
            assert e.value.code == "need_values"


def test_verify_needs_cert_copy_or_photo(erp_call, db):  # 03 7.14 성적서: 사본이 아직이거나 실패면 종이 성적서 사진이 있어야 대조를 저장한다
    files = [{"file_name": "mtc.pdf", "file_size": 10, "file_hash": "ef" * 32, "url": "/if/v1/erp/files/9-1"}]
    iss = _new_issue(erp_call, db, "TO20260111", heat="T-HEAT-J1", files=files)
    with db() as s:
        ts.mt_issue_receive(iss, worker_seq=1, session=s)
        tag = ts.mt_tag_issue(iss, ["24"], worker_seq=1, session=s)[0]
        assert ts.cert_ready(s, s.get(MtIssue, iss)) is False  # 가져오기 대기
        with pytest.raises(ts.MtReject) as e:
            ts.mt_tag_verify(tag["tag_seq"], "T-HEAT-J1", "T-HEAT-J1", worker_seq=1, session=s)
        assert e.value.code == "cert_missing"
        from mes.modules.sy.models import SyAttachFile

        f = s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == s.get(MtIssue, iss).attach_group_seq)).one()
        f.fetch_status = "완료"
        s.flush()
        assert ts.cert_ready(s, s.get(MtIssue, iss)) is True
        assert ts.mt_tag_verify(tag["tag_seq"], "T-HEAT-J1", "T-HEAT-J1", worker_seq=1, session=s)["matched"]


def test_release_mismatch_then_reverify_releases_pieces(erp_call, db):  # 03 7.14 ①: 품질책임자 [불일치 해제](사유★) → 발행 → 다시 대조 일치 → 피스 보류가 풀린다
    iss = _new_issue(erp_call, db, "TO20260112", heat="T-HEAT-K1")
    wo_seq, res_seq = make_open_result(db, "TL-PLAN-9501", "TL90000112")
    with db() as s:
        ts.mt_issue_receive(iss, worker_seq=1, session=s)
        tag = ts.mt_tag_issue(iss, ["24"], worker_seq=1, session=s)[0]
        ts.mt_tag_verify(tag["tag_seq"], "T-HEAT-K1", "T-HEAT-K1", worker_seq=1, photo_group_seq=1, session=s)
        out = cs.mt_cut_save(res_seq, {"tag_seq": tag["tag_seq"]}, [{"length_mm": 2000, "transfer_method": "각인"}], {"worker_seq": 1, "term_seq": 1},
                             stock_length_mm=12000, session=s)
        piece = out["pieces"][0]["piece_seq"]
        # 다시 대조가 불일치(판독 실수) → 피스 보류
        ts.mt_tag_verify(tag["tag_seq"], "T-HEAT-K9", "T-HEAT-K1", worker_seq=1, photo_group_seq=1, session=s)
        assert s.get(MtPiece, piece).status == code("3514", "보류", session=s) and s.get(MtPiece, piece).hold_reason == "원 식별표 불일치"
        with pytest.raises(ts.MtReject) as e:
            ts.mt_tag_release_mismatch(tag["tag_seq"], "  ", worker_seq=5, session=s)
        assert e.value.code == "need_reason"
        ts.mt_tag_release_mismatch(tag["tag_seq"], "판독 실수", worker_seq=5, session=s)
        t = s.get(MtIdtag, tag["tag_seq"])
        assert t.status == code("3511", "발행", session=s) and t.released_by == 5 and t.release_reason == "판독 실수" and t.verify_result is None
        assert s.get(MtPiece, piece).status == code("3514", "보류", session=s)  # 아직
        ts.mt_tag_verify(tag["tag_seq"], "T-HEAT-K1", "T-HEAT-K1", worker_seq=1, photo_group_seq=1, session=s)
        assert s.get(MtPiece, piece).status == code("3514", "이기대기", session=s)  # 이기 확인 전이라 이기대기로
        with pytest.raises(ts.MtReject):
            ts.mt_tag_release_mismatch(tag["tag_seq"], "x", worker_seq=5, session=s)  # 불일치가 아니면 해제할 수 없다


def test_void_rules(erp_call, db):  # 03 7.13 무효: 사유★, 피스·투입·04 불출이 있으면 못 한다, 무효 뒤 미식별 수량이 되살아난다
    iss = _new_issue(erp_call, db, "TO20260113")
    wo_seq, res_seq = make_open_result(db, "TL-PLAN-9502", "TL90000113")
    with db() as s:
        ts.mt_issue_receive(iss, worker_seq=1, session=s)
        a = ts.mt_tag_issue(iss, ["12", "12"], worker_seq=1, session=s)
        with pytest.raises(ts.MtReject) as e:
            ts.mt_tag_void(a[0]["tag_seq"], "", worker_seq=1, session=s)
        assert e.value.code == "need_reason"
        r = ts.mt_tag_void(a[0]["tag_seq"], "잘못 발행", worker_seq=1, session=s)
        assert r["status_name"] == "무효" and "라벨" in r["notice"]
        assert s.get(MtIssue, iss).tagged_qty == Decimal("12")
        assert ts.issue_remaining(s, s.get(MtIssue, iss)) == Decimal("12")
        with pytest.raises(ts.MtReject):
            ts.mt_tag_void(a[0]["tag_seq"], "again", worker_seq=1, session=s)
        # 대조한 뒤 자른 식별표는 무효 불가
        ts.mt_tag_verify(a[1]["tag_seq"], "T-HEAT-A1", "T-HEAT-A1", worker_seq=1, photo_group_seq=1, session=s)
        cs.mt_cut_save(res_seq, {"tag_seq": a[1]["tag_seq"]}, [{"length_mm": 1000, "transfer_method": "각인"}], {"worker_seq": 1, "term_seq": 1},
                       stock_length_mm=12000, session=s)
        with pytest.raises(ts.MtReject) as e:
            ts.mt_tag_void(a[1]["tag_seq"], "x", worker_seq=1, session=s)
        assert e.value.code == "has_pieces"


def test_void_blocked_by_cons_issue(erp_call, db):  # 03 5.19 ③: 04 불출이 있는 용접재료 식별표는 무효로 할 수 없다
    from mes.modules.sy.models import SyCode
    from mes.modules.wd.models import WdConsIssue

    iss = _new_issue(erp_call, db, "TO20260114", item=WELD, unit="KG", qty="5", heat="S2-70522", lot="TL-LOT-W2")
    with db() as s:
        ts.mt_issue_receive(iss, worker_seq=1, session=s)
        tag = ts.mt_tag_issue(iss, ["5"], worker_seq=1, session=s)[0]
        status = s.scalar(select(SyCode.code_cd).where(SyCode.major_cd == "4512").order_by(SyCode.code_cd).limit(1))
        s.add(WdConsIssue(plant_seq=s.get(MtIssue, iss).plant_seq, tag_seq=tag["tag_seq"], cons_seq=1, welder_seq=1, wo_seq=1, crew_seq=1,
                          qty_issued=Decimal("1"), unit_cd="KG", issued_at=NOW, issued_by=1, status=status))
        s.flush()
        with pytest.raises(ts.MtReject) as e:
            ts.mt_tag_void(tag["tag_seq"], "x", worker_seq=1, session=s)
        assert e.value.code == "has_cons_issue"


def test_consumable_tag_is_detected(erp_call, db):  # 03 7.13 용접재료: 04 용접재료 기준에 있는 품목은 식별표 갈래가 다르다(제조 Lot 이름, 절단 불가)
    from mes.modules.md.models import MdItem
    from mes.modules.sy.models import SyCode
    from mes.modules.wd.models import WdConsumable

    with db() as s:
        it = s.scalars(select(MdItem).where(MdItem.item_no == WELD)).one()
        if s.scalar(select(WdConsumable.cons_seq).where(WdConsumable.item_seq == it.item_seq)) is None:
            form = s.scalar(select(SyCode.code_cd).where(SyCode.major_cd == "4511").order_by(SyCode.code_cd).limit(1))
            s.add(WdConsumable(item_seq=it.item_seq, sfa_spec="5.18", aws_class="ER70S-2", f_no="6", form=form, dia_mm=Decimal("2.4"), processes="GTAW"))
        s.flush()
        assert ts.is_consumable(s, it.item_seq)
    iss = _new_issue(erp_call, db, "TO20260115", item=WELD, unit="KG", qty="5", heat="S2-70522", lot="TL-LOT-W3")
    wo_seq, res_seq = make_open_result(db, "TL-PLAN-9503", "TL90000115")
    with db() as s:
        ts.mt_issue_receive(iss, worker_seq=1, session=s)
        tag = ts.mt_tag_issue(iss, ["5"], worker_seq=1, session=s)[0]  # 수령·발행·대조는 같은 규칙
        assert ts.mt_tag_verify(tag["tag_seq"], "S2-70522", "S2-70522", worker_seq=1, photo_group_seq=1, session=s)["matched"]
        with pytest.raises(ts.MtReject) as e:  # 투입·절단 대상이 아니다
            cs.mt_cut_save(res_seq, {"tag_seq": tag["tag_seq"]}, [{"qty": "1", "transfer_method": "각인"}], {"worker_seq": 1, "term_seq": 1}, session=s)
        assert e.value.code == "consumable"
        from mes.modules.mt import label

        info = label.label_info(s, "식별표", tag["tag_no"])
        assert dict(info["big"]).get("제조 Lot") == "S2-70522"  # 라벨 이름이 "제조 Lot"


def test_set_location_and_ncr_no(erp_call, db):  # 03 7.13 위치, 7.14 ③ 부적합번호 남기기
    iss, tag_seq, tag_no = receive_tag(db, "TO20260116")
    with db() as s:
        ts.mt_set_location("식별표", tag_seq, "용접 1작업장 자재 랙 R-1", session=s)
        ts.mt_tag_set_ncr(tag_seq, "NCR-2027-0099", session=s)
        t = s.get(MtIdtag, tag_seq)
        assert t.location == "용접 1작업장 자재 랙 R-1" and t.ncr_no == "NCR-2027-0099"
        with pytest.raises(ts.MtReject):
            ts.mt_set_location("식별표", tag_seq, "x" * 51, session=s)
        with pytest.raises(ts.MtReject):
            ts.mt_set_location("식별표", 999999, "x", session=s)


def test_verify_needs_a_worker(erp_call, db, admin):  # 대조자 사번이 IF-MES-05에 실린다: 작업자가 없는 설치 관리자는 대조할 수 없다
    iss, tag_seq, tag_no = receive_tag(db, "TO20260117", verified=False)
    r = admin.post("/api/v1/mes/mt/03-07/actions/verify", json={"key": {"tag_seq": tag_seq}, "params": {"stamp_heat_no": "T-HEAT-A1", "cert_heat_no": "T-HEAT-A1"}})
    assert r.status_code == 403 and r.json()["code"] == "no_worker"


def test_to_http_mapping():  # 거절 코드를 422·403·404·409로
    from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

    assert isinstance(ts.to_http(ts.MtBad("bad_qty", "x")), Invalid)
    assert isinstance(ts.to_http(ts.MtForbidden("self_verify", "x")), Forbidden)
    assert isinstance(ts.to_http(ts.MtNotFound("not_found", "x")), NotFound)
    e = ts.to_http(ts.MtReject("not_received", "x"))
    assert isinstance(e, Conflict) and e.code == "not_received"
