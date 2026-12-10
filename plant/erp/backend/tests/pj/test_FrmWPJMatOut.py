"""프로젝트자재출고 (ERP 02 S39, 4.4·6.9·7.10절, 9절 IF-MES-09)."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import attach as attachmod
from plant_common.codes import code, code_name
from plant_common.integration.outbox import dispatch_due

from erp.modules.da.models import DaItem, DaItemUnit, DaUnit
from erp.modules.lg.models import LgClose, LgLot, LgStockLedger
from erp.modules.pj import services as pj
from erp.modules.pj.models import PjAuth, PjClose, PjMatOut, PjMatOutReqRow, PjMatOutRow, PjProject

from .bomkit import new_std_item
from .matkit import (
    OUT, REQ, lot_of, open_doc, out_head, out_row, outbox, pjt_wh, req_head, req_row, save_out, save_req, setup_mes, stock_in, stock_of, unit_of,
)
from .projectkit import make_confirmed_project, ok


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def out_of(db, out_seq: int) -> tuple[PjMatOut, list[PjMatOutRow]]:
    with db() as s:
        o = s.get(PjMatOut, out_seq)
        rows = list(s.scalars(select(PjMatOutRow).where(PjMatOutRow.out_seq == out_seq).order_by(PjMatOutRow.serl)))
        s.expunge_all()
        return o, rows


def ledger_of(db, out_seq: int) -> list[LgStockLedger]:
    with db() as s:
        rows = list(s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "PJOUT", LgStockLedger.src_seq == out_seq)
                              .order_by(LgStockLedger.src_serl)))
        s.expunge_all()
        return rows


def test_def_and_menu(admin):
    d = admin.get(f"{OUT}/def").json()["def"]
    assert d["name"] == "프로젝트자재출고" and [j["target"] for j in d["jumps"]] == ["FrmWLGStock"]  # 반품 Jump 둘은 2차
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") == "FrmWPJMatOut"]
    assert nodes and all(n.get("implemented", True) for n in nodes)


# 규칙 1: 저장과 같은 트랜잭션에서 04 수불 기록(프로젝트출고, 원천 PJOUT)으로 현재고를 줄이고, 번호는 출고일 + 4자리, 기준단위 수량은 환산
def test_save_records_ledger_and_decreases_stock(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 20)
    with db() as s:  # 박스 단위: 1박스 = 기준단위 10
        box = s.scalars(select(DaUnit).where(DaUnit.unit_cd != "EA")).first()
        s.add(DaItemUnit(item_seq=item, unit_seq=box.unit_seq, conv_num=Decimal(10), conv_den=Decimal(1)))
        s.commit()
        box_seq = box.unit_seq
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, qty_unit_seq=box_seq)])["key"]
    o, rows = out_of(db, k["out_seq"])
    assert o.out_no.startswith("20261208") and len(o.out_no) == 12 and code_name(o.out_kind_cd) == "프로젝트출고"
    assert rows[0].qty == Decimal(1) and rows[0].base_qty == Decimal(10) and rows[0].base_unit_seq == unit_of(db, item)
    assert stock_of(db, wh, item, pjt.pjt_seq) == Decimal(10)
    led = ledger_of(db, k["out_seq"])
    assert len(led) == 1 and led[0].src_serl == rows[0].serl and led[0].qty == Decimal(10) and led[0].io_dir == -1
    assert code_name(led[0].io_kind) == "프로젝트출고" and led[0].pjt_seq == pjt.pjt_seq and led[0].io_date.isoformat() == "2026-12-08"
    # 규칙 5: 평가대상 품목의 단가·금액은 저장 때 비어 있다(06이 채운다). 되쓰기 처리가 이미 있다
    assert rows[0].is_valued and rows[0].out_price is None and rows[0].out_amt is None
    with db() as s:
        pj.write_back_out_price(s, k["out_seq"], rows[0].serl, Decimal("1250.5"), 12505)
        s.commit()
    doc = open_doc(admin, OUT, k)["sheets"]["items"]["rows"][0]
    assert doc["out_amt"] == 12505 and Decimal(doc["onhand"]) == 10 and doc["pjt_cd"] == pjt.pjt_no and doc["base_unit_cd"]
    # 같은 날 두 번째 출고는 번호가 이어진다
    k2 = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)])["key"]
    assert open_doc(admin, OUT, k2)["head"]["out_no"] > o.out_no


# 규칙 5: 평가대상이 아닌 품목(사내제작품 등)은 수량만 움직이고 금액은 0
def test_non_valued_item_has_zero_amount(admin, db, pjt):
    item = new_std_item(db, valued=False, proc="사내제작")
    wh = stock_in(db, pjt.pjt_seq, item, 5)
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 2, wh_seq=wh)])["key"]
    row = out_of(db, k["out_seq"])[1][0]
    assert row.is_valued is False or row.is_valued == 0
    with db() as s:
        pj.write_back_out_price(s, k["out_seq"], row.serl, Decimal(999), 1998)
        s.commit()
    row = out_of(db, k["out_seq"])[1][0]
    assert row.out_price == 0 and row.out_amt == 0


# 규칙 1: 행 수정은 같은 원천 키로 고쳐 쓰고, 행 삭제는 수불 취소(현재고 되돌림), 문서 삭제도 같다
def test_edit_and_delete_rows_adjust_stock(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 20)
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 5, wh_seq=wh), out_row(db, pjt.pjt_seq, item, 3, wh_seq=wh)])["key"]
    assert stock_of(db, wh, item, pjt.pjt_seq) == Decimal(12)
    doc = open_doc(admin, OUT, k)
    r1, r2 = doc["sheets"]["items"]["rows"]
    save_out(admin, doc["head"], [r1 | {"_state": "U", "qty": "7"}, r2 | {"_state": "D"}])
    assert stock_of(db, wh, item, pjt.pjt_seq) == Decimal(13)
    assert [(x.src_serl, x.qty) for x in ledger_of(db, k["out_seq"])] == [(r1["serl"], Decimal(7))]
    ok(admin.post(f"{OUT}/delete", json={"key": k}))
    assert stock_of(db, wh, item, pjt.pjt_seq) == Decimal(20) and ledger_of(db, k["out_seq"]) == []
    with db() as s:
        assert s.get(PjMatOut, k["out_seq"]) is None


# 규칙 2: 프로젝트(호기) 재고에서만 내준다. 다른 호기·공용재고에만 있으면 막는다(04가 거절하고 저장은 롤백된다)
def test_project_stock_axis(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 10, unit_seq=pjt.unit_seqs[0])
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, unit_seq=pjt.unit_seqs[1])], status=409)
    assert "프로젝트" in r.json()["message"] or "재고" in r.json()["message"]
    with db() as s:
        assert s.scalar(select(PjMatOut.out_seq).limit(1)) is None  # 롤백
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 4, wh_seq=wh, unit_seq=pjt.unit_seqs[0])])["key"]
    assert stock_of(db, wh, item, pjt.pjt_seq, pjt.unit_seqs[0]) == Decimal(6) and k


def test_negative_stock_is_blocked(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 3)
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 5, wh_seq=wh)], status=409)
    assert "재고" in r.json()["message"]
    assert stock_of(db, wh, item, pjt.pjt_seq) == Decimal(3)


# 규칙: Lot 관리 품목은 LotNo가 필수, 그 자재의 Lot이어야 한다
def test_lot_required(admin, db, pjt):
    item, other = new_std_item(db, lot=True), new_std_item(db, lot=True)
    lot, other_lot = lot_of(db, item, "TL-A"), lot_of(db, other, "TL-B")
    wh = stock_in(db, pjt.pjt_seq, item, 10, lot_seq=lot)
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)], status=422)
    assert r.json()["errors"][0]["field"] == "lot_seq"
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, lot_seq=other_lot)], status=422)
    assert "이 자재의 Lot" in r.json()["errors"][0]["message"]
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 4, wh_seq=wh, lot_seq=lot)])["key"]
    assert stock_of(db, wh, item, pjt.pjt_seq, 0, lot) == Decimal(6)
    row = open_doc(admin, OUT, k)["sheets"]["items"]["rows"][0]
    assert row["lot_cd"] == "TL-A"
    # 보류 Lot은 04가 막는다
    with db() as s:
        s.get(LgLot, lot).is_hold = True
        s.commit()
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, lot_seq=lot)], status=409)
    assert "보류" in r.json()["message"]


# 출고구분: 프로젝트출고·사급출고(외주처 필수)·매출대상외출고(S20에서 넘어올 때만). 프로젝트반품은 2차. 저장한 뒤에는 바꿀 수 없다
def test_out_kinds(admin, db, pjt):
    from erp.modules.da.models import DaCust

    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 30)
    with db() as s:
        cust = s.scalars(select(DaCust).order_by(DaCust.cust_cd)).first().cust_seq
        kinds = {n: code("7011", n, session=s) for n in ("프로젝트출고", "매출대상외출고", "프로젝트반품", "사급출고")}
    r = save_out(admin, out_head(db, pjt.pjt_seq, out_kind_cd=kinds["사급출고"]), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)], status=422)
    assert r.json()["errors"][0]["field"] == "outsrc_cust_seq"
    k = save_out(admin, out_head(db, pjt.pjt_seq, out_kind_cd=kinds["사급출고"], outsrc_cust_seq=cust), [out_row(db, pjt.pjt_seq, item, 2, wh_seq=wh)])["key"]
    assert open_doc(admin, OUT, k)["head"]["outsrc_cust_seq"] == cust
    r = save_out(admin, out_head(db, pjt.pjt_seq, out_kind_cd=kinds["프로젝트반품"]), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)], status=422)
    assert "2차" in r.json()["errors"][0]["message"]
    r = save_out(admin, out_head(db, pjt.pjt_seq, out_kind_cd=kinds["매출대상외출고"]), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)], status=422)
    assert "넘어올 때만" in r.json()["errors"][0]["message"]
    k2 = save_out(admin, out_head(db, pjt.pjt_seq, out_kind_cd=kinds["매출대상외출고"]),
                  [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, from_kind="PJDELV", from_seq=pjt.pjt_seq, from_serl=1)])["key"]
    assert code_name(out_of(db, k2["out_seq"])[0].out_kind_cd) == "매출대상외출고"
    doc = open_doc(admin, OUT, k)
    r = save_out(admin, doc["head"] | {"out_kind_cd": kinds["프로젝트출고"]}, [], status=422)
    assert "바꿀 수 없습니다" in r.json()["errors"][0]["message"]
    # 사급·매출대상외출고는 MES로 보내지 않는다(규칙 10)
    assert outbox(db) == []


# 규칙 8: 출고일의 달이 수불마감·프로젝트마감이면 새로 쓰는 것도 고치는 것도 지우는 것도 막는다
def test_closed_month_blocks(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 30)
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 2, wh_seq=wh)])["key"]
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        s.add(PjClose(biz_unit_seq=p.biz_unit_seq, close_ym="202612", is_closed=True, is_mh_closed=False))
        s.commit()
        biz = p.biz_unit_seq
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)], status=409)
    assert "프로젝트마감" in r.json()["message"]
    assert admin.post(f"{OUT}/delete", json={"key": k}).status_code == 409
    with db() as s:
        for c in s.scalars(select(PjClose)):
            c.is_closed = False
        for kind in ("자재", "제상품"):
            s.add(LgClose(biz_unit_seq=biz, close_ym="202612", close_kind=code("6040", kind, session=s), is_closed=True))
        s.commit()
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)], status=409)
    assert "수불마감" in r.json()["message"]
    doc = open_doc(admin, OUT, k)
    r = save_out(admin, doc["head"], [doc["sheets"]["items"]["rows"][0] | {"_state": "U", "qty": "1"}], status=409)
    assert "수불마감" in r.json()["message"]
    assert admin.post(f"{OUT}/delete", json={"key": k}).status_code == 409
    assert stock_of(db, wh, item, pjt.pjt_seq) == Decimal(28)


# 규칙 3: 출고요청에서 넘어온 행은 미진행·진행중인 요청만. 저장·행 삭제로 요청 행의 출고수량·진행상태를 다시 센다(S37)
def test_from_request_updates_progress(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 30)
    rk = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 10, wh_seq=wh)])["key"]
    ref = {"from_kind": "PJREQ", "from_seq": rk["req_seq"], "from_serl": 1}

    def req_row_now():
        with db() as s:
            r = s.get(PjMatOutReqRow, (rk["req_seq"], 1))
            return r.done_qty, code_name(r.progress_cd)

    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 4, wh_seq=wh, **ref)])["key"]
    assert req_row_now() == (Decimal(4), "진행중")
    k2 = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 6, wh_seq=wh, **ref)])["key"]
    assert req_row_now() == (Decimal(10), "완료")
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, **ref)], status=422)  # 완료된 요청
    assert "미진행·진행중" in r.json()["errors"][0]["message"]
    doc = open_doc(admin, OUT, k2)
    save_out(admin, doc["head"], [doc["sheets"]["items"]["rows"][0] | {"_state": "D"}])
    assert req_row_now() == (Decimal(4), "진행중")
    ok(admin.post(f"{OUT}/delete", json={"key": k}))
    assert req_row_now() == (Decimal(0), "미진행")
    # 중단된 요청은 출고할 수 없다
    with db() as s:
        s.get(PjMatOutReqRow, (rk["req_seq"], 1)).is_stopped = True
        s.commit()
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, **ref)], status=422)
    assert r.json()["errors"][0]["field"] == "from_serl"
    # 요청 행과 다른 자재는 안 된다
    other = new_std_item(db)
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, other, 1, wh_seq=wh, **ref)], status=422)
    assert any(e["field"] in ("item_seq", "from_serl") for e in r.json()["errors"])


# 7.10 마감과 같은 줄의 규칙: 프로젝트·호기 검사(확정 프로젝트만, 호기 소속), 8.3 권한
def test_project_rules(admin, db, pjt, make_user, login_as):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 10)
    other = make_confirmed_project(admin, db, units=1)
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, unit_seq=other.unit_seqs[0])], status=422)
    assert "호기" in r.json()["message"]
    make_user("outnoauth", ["구매/수입"])
    c = login_as("outnoauth")
    r = save_out(c, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)], status=403)
    assert "권한" in r.json()["message"]
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 0, wh_seq=wh)], status=422)
    assert r.json()["errors"][0]["field"] == "qty"
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh, wo_seq=999999)], status=422)
    assert r.json()["errors"][0]["field"] == "wo_seq"


# 규칙 10 IF-MES-09: 프로젝트출고의 저장(새 행)·행 수정·행 삭제를 대기열에 쌓는다. 항목은 MES 03 9.2절 키 그대로
def test_if_mes_09_notices(admin, db, pjt):
    calls = setup_mes(db)
    item = new_std_item(db, lot=True)
    lot = lot_of(db, item, "TL-M1", heat="HEAT-77", cert="CERT-9")
    with db() as s:  # 자재성적서 파일 한 개
        grp, serl = attachmod.add_file(None, "cert.pdf", b"mill-cert-bytes", src=("lg_lot", lot), session=s)
        s.get(LgLot, lot).attach_group_seq = grp
        s.commit()
    wh = stock_in(db, pjt.pjt_seq, item, 20, lot_seq=lot, unit_seq=pjt.unit_seqs[0])
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 5, wh_seq=wh, lot_seq=lot, unit_seq=pjt.unit_seqs[0])])["key"]
    o, rows = out_of(db, k["out_seq"])
    ob = outbox(db)
    assert len(ob) == 1 and ob[0][0] == "대기" and ob[0][1] == o.out_no
    body = ob[0][2]
    assert body["out_no"] == o.out_no and body["biz_unit_cd"] and body["out_date"] == "2026-12-08" and len(body["rows"]) == 1
    r = body["rows"][0]
    assert r["out_serl"] == 1 and r["seq_no"] == 1 and r["out_kind"] == "출고" and r["wo_no"] is None
    assert r["pjt_no"] == pjt.pjt_no and r["unit_no"].startswith(pjt.pjt_no) and r["item_no"].startswith("TBOM-")
    assert (r["lot_no"], r["heat_no"], r["mill_cert_no"]) == ("TL-M1", "HEAT-77", "CERT-9")
    assert Decimal(str(r["qty"])) == 5 and r["unit_cd"] == "EA" and r["wh_cd"] and r["sec_grade"] >= 1 and r["data_origin"] >= 1
    assert r["files"][0]["file_name"] == "cert.pdf" and r["files"][0]["file_size"] == 15 and r["files"][0]["file_hash"]
    assert r["files"][0]["url"] == f"/if/v1/erp/files/{grp}-{serl}"
    assert rows[0].mes_notice_seq == 1
    # 행 수정: 통지 순번 + 1, 같은 연동 키의 보내지 않은 옛 건은 취소되고 새 건에 행이 이어진다
    doc = open_doc(admin, OUT, k)
    save_out(admin, doc["head"], [doc["sheets"]["items"]["rows"][0] | {"_state": "U", "qty": "6"}])
    ob = outbox(db)
    assert [x[0] for x in ob] == ["취소", "대기"]
    assert ob[1][2]["rows"][0]["seq_no"] == 2 and Decimal(str(ob[1][2]["rows"][0]["qty"])) == 6 and out_of(db, k["out_seq"])[1][0].mes_notice_seq == 2
    # 행 삭제 = 출고취소(순번 + 1, 지우기 전 값)
    doc = open_doc(admin, OUT, k)
    save_out(admin, doc["head"], [doc["sheets"]["items"]["rows"][0] | {"_state": "D"}])
    last = outbox(db)[-1]
    assert last[0] == "대기" and last[2]["rows"][0]["out_kind"] == "출고취소" and last[2]["rows"][0]["seq_no"] == 3
    assert Decimal(str(last[2]["rows"][0]["qty"])) == 6
    # 보낸다: 주소는 MES 자재 수령
    dispatch_due()
    issues = [c for c in calls if c[0] == "/if/v1/mes/material-issues"]  # 품목 기준정보(IF-MES-01) 호출도 같이 나간다
    assert len(issues) == 1 and issues[0][1]["rows"][0]["out_kind"] == "출고취소"
    assert outbox(db)[-1][0] == "성공"


# 규칙 10: 행 삭제로 통지 순번이 사라져도 지운 행 번호를 새 행이 쓰면 순번이 처음으로 돌아가지 않는다. 연달아 저장해도 취소가 사라지지 않는다
def test_if_mes_09_seq_continues_and_merges_pending(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 30)
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh), out_row(db, pjt.pjt_seq, item, 2, wh_seq=wh)])["key"]
    doc = open_doc(admin, OUT, k)
    r1, r2 = doc["sheets"]["items"]["rows"]
    save_out(admin, doc["head"], [r2 | {"_state": "D"}])  # 2행 삭제(출고취소, 순번 2)
    save_out(admin, open_doc(admin, OUT, k)["head"], [out_row(db, pjt.pjt_seq, item, 3, wh_seq=wh)])  # 새 행이 번호 2를 다시 쓴다
    pending = [x for x in outbox(db) if x[0] == "대기"]
    assert len(pending) == 1
    rows = {r["out_serl"]: r for r in pending[0][2]["rows"]}
    assert rows[1]["seq_no"] == 1 and rows[2]["seq_no"] == 3 and rows[2]["out_kind"] == "출고"  # 취소(2) 뒤에 새 출고(3)


# 04 7.10 수불마감 점검: 그 달·사업단위의 미출고 출고요청 건수와 수량
def test_unissued_out_requests(admin, db, pjt):
    from erp.modules.pj.matout_services import unissued_out_requests

    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 50)
    with db() as s:
        biz = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq, PjProject.is_current == True)).one().biz_unit_seq  # noqa: E712
        base = unissued_out_requests(s, biz_unit_seqs=[biz], ym="202612")
    k = save_req(admin, req_head(db, pjt.pjt_seq), [req_row(db, pjt.pjt_seq, item, 10, wh_seq=wh), req_row(db, pjt.pjt_seq, item, 5, wh_seq=wh),
                                                    req_row(db, pjt.pjt_seq, item, 7, wh_seq=wh)])["key"]
    save_req(admin, req_head(db, pjt.pjt_seq, req_date="2026-11-30"), [req_row(db, pjt.pjt_seq, item, 99, wh_seq=wh)])  # 다른 달
    ref = {"from_kind": "PJREQ", "from_seq": k["req_seq"]}
    save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 10, wh_seq=wh, from_serl=1, **ref),  # 완료
                                                out_row(db, pjt.pjt_seq, item, 2, wh_seq=wh, from_serl=2, **ref)])  # 3 남음
    doc = open_doc(admin, REQ, k)
    row3 = doc["sheets"]["items"]["rows"][2]
    save_req(admin, doc["head"], [row3 | {"_state": "U", "is_stopped": True}])  # 중단된 3행은 세지 않는다
    with db() as s:
        got = unissued_out_requests(s, biz_unit_seqs=[biz], ym="202612")
        assert (got.row_count - base.row_count, got.doc_count - base.doc_count, got.qty - base.qty) == (1, 1, Decimal(3))
        assert open_doc is not None and len(unissued_out_requests(s, biz_unit_seqs=[], ym="202612").req_nos) == 0
        with pytest.raises(Exception):
            unissued_out_requests(s, biz_unit_seqs=[biz], ym="2026-12")


_ = (DaItem,)


# 검토 지적 2: 프로젝트 권한 없는 사람은 남의 출고 문서를 지우거나 고치거나 머리만 저장할 수 없다
def test_out_doc_needs_project_access_for_every_write(admin, db, pjt, make_user, login_as):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 10)
    mine = make_confirmed_project(admin, db, units=1)
    wh2 = stock_in(db, mine.pjt_seq, item, 10)
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)])["key"]
    make_user("outnoauth2", ["구매/수입"])
    with db() as s:
        from erp.modules.sy.models import SyUser

        emp = s.scalars(select(SyUser).where(SyUser.user_id == "outnoauth2")).one().emp_seq
        s.add(PjAuth(pjt_seq=mine.pjt_seq, emp_seq=emp, grant_kind="수동"))  # 내 프로젝트(mine)에만 권한
    c = login_as("outnoauth2")
    doc = open_doc(admin, OUT, k)
    # 문서 삭제
    assert c.post(f"{OUT}/delete", json={"key": k}).status_code == 403
    # 머리만 저장
    r = c.post(f"{OUT}/save", json={"head": doc["head"] | {"note": "침입"}, "sheets": {}})
    assert r.status_code == 403
    # 남의 행을 D로 지움
    r = c.post(f"{OUT}/save", json={"head": doc["head"], "sheets": {"items": [doc["sheets"]["items"]["rows"][0] | {"_state": "D"}]}})
    assert r.status_code == 403
    # 남의 행을 내 프로젝트로 옮김(새 프로젝트만 보던 허점)
    moved = doc["sheets"]["items"]["rows"][0] | {"_state": "U", "pjt_seq": mine.pjt_seq, "unit_seq": None, "wh_seq": wh2}
    r = c.post(f"{OUT}/save", json={"head": doc["head"], "sheets": {"items": [moved]}})
    assert r.status_code == 403
    with db() as s:
        assert s.get(PjMatOut, k["out_seq"]) is not None
        assert s.get(PjMatOutRow, (k["out_seq"], 1)).pjt_seq == pjt.pjt_seq
    assert len(ledger_of(db, k["out_seq"])) == 1


# 검토 지적 9: 머리의 출고일만 고쳐도 수불 원장이 새 날짜로 다시 쓰이고, MES에는 행이 다시 통지된다(S39 규칙 1·10)
def test_header_date_change_rewrites_ledger_and_renotifies(admin, db, pjt):
    calls = setup_mes(db)
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 10)
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 2, wh_seq=wh)])["key"]
    doc = open_doc(admin, OUT, k)
    r = admin.post(f"{OUT}/save", json={"head": doc["head"] | {"out_date": "2026-12-07"}, "sheets": {}})
    assert r.status_code == 200, r.text
    led = ledger_of(db, k["out_seq"])
    assert len(led) == 1 and led[0].io_date.isoformat() == "2026-12-07" and led[0].ym == "202612"
    ob = outbox(db)
    assert len(ob) == 2 or (len(ob) == 1 and ob[0][2]["out_date"] == "2026-12-07")  # 못 보낸 옛 건은 새 건으로 바뀐다
    last = ob[-1][2]
    assert last["out_date"] == "2026-12-07" and last["rows"][0]["out_kind"] == "출고" and last["rows"][0]["seq_no"] == 2
    assert out_of(db, k["out_seq"])[1][0].mes_notice_seq == 2
    _ = calls


# 검토 지적 12: IF-MES-09의 출처도 프로젝트와 품목 중 높은 쪽이다(00 개요 4.6절, 등급은 이미 그렇다)
def test_if_mes_09_origin_takes_higher_of_project_and_item(admin, db, pjt):
    setup_mes(db)
    item = new_std_item(db)
    with db() as s:
        it = s.get(DaItem, item)
        it.sec_grade, it.data_origin = 3, 3
    wh = stock_in(db, pjt.pjt_seq, item, 5)
    save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)])
    r = outbox(db)[0][2]["rows"][0]
    assert (r["sec_grade"], r["data_origin"]) == (3, 3)


# 검토 지적 12: 중지 품목은 서버도 막는다(새 행)
def test_stopped_item_is_rejected_by_server(admin, db, pjt):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 5)
    with db() as s:
        s.get(DaItem, item).item_status = code("1105", "중지", session=s)
    r = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)], status=422)
    assert r.json()["errors"][0]["field"] == "item_seq" and "중지" in r.json()["errors"][0]["message"]


# 검토 지적(01 가): 변경내역 팝업도 문서의 행 프로젝트 전부에 권한이 있어야 본다
def test_change_log_needs_project_access(admin, db, pjt, make_user, login_as):
    item = new_std_item(db)
    wh = stock_in(db, pjt.pjt_seq, item, 10)
    k = save_out(admin, out_head(db, pjt.pjt_seq), [out_row(db, pjt.pjt_seq, item, 1, wh_seq=wh)])["key"]
    make_user("outcl", ["구매/수입"])
    c = login_as("outcl")
    prm = {"program_id": "FrmWPJMatOut", "table": "pj_mat_out,pj_mat_out_row", "key": str(k["out_seq"])}
    assert admin.get("/api/v1/sy/change-log", params=prm).status_code == 200
    assert c.get("/api/v1/sy/change-log", params=prm).status_code == 403
