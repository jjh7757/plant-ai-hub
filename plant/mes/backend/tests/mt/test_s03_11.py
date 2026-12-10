"""03-11 식별표라벨 (03 5.23절): 라벨 내용·PDF·출력 횟수·재출력 표시·프로그램 사용 기록·권한."""

from __future__ import annotations

from decimal import Decimal

import pymupdf
import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.mt import cut_services as cs
from mes.modules.mt import label
from mes.modules.mt.models import MtIdtag, MtPiece, MtProdLot
from mes.modules.sy.models import SyProgUseLog

from ..wo.helpers import make_plan
from .util import make_open_result, p1_seq, receive_tag, user_as

P = "/api/v1/mes/mt/03-11"
CTX = {"worker_seq": 11, "term_seq": 3}


def _pdf_text(data: bytes) -> str:
    with pymupdf.open(stream=data, filetype="pdf") as d:
        return "\n".join(p.get_text() for p in d)


def _tag_and_pieces(db, out_no="TO20260601", wo_no="TL90000601", plan="TL-PLAN-9801"):
    iss, tag_seq, tag_no = receive_tag(db, out_no, heat="6A2107K")
    wo, res = make_open_result(db, plan, wo_no)
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, [{"length_mm": 4000, "transfer_method": "각인"}], CTX, stock_length_mm=12000, session=s)
    return tag_seq, tag_no, [p["piece_no"] for p in out["pieces"]]


def test_code128_patterns_are_well_formed():  # 라벨 바코드: Code 128-B 표(모든 패턴의 폭 합 11, 끝 13)와 검사값
    assert all(sum(int(c) for c in p) == 11 for p in label._C128[:106]) and sum(int(c) for c in label._C128[106]) == 13
    assert len(label._C128) == 107 and len(set(label._C128)) == 107
    assert label.code128_values("A") == [104, 33, (104 + 33) % 103, 106]
    # 검사값 = (시작 104 + Σ 위치 × 값) mod 103. "PJJ123C": 104 + 48 + 84 + 126 + 68 + 90 + 114 + 245 = 879 → 55
    assert label.code128_values("PJJ123C")[-2] == 879 % 103 == 55
    m = label.code128_modules("MI202612180003")
    assert set(m) <= {"0", "1"} and m.startswith("11010010000") and m.endswith("1100011101011") and len(m) == 11 * (1 + 14 + 1) + 13
    with pytest.raises(ValueError):
        label.code128_values("한글")


def test_label_info_for_three_kinds(db):  # 03 5.23 라벨 내용: 식별표(QR 자리·번호·품번·품명·규격·용해번호·LotNo·성적서번호·프로젝트·수량·발행일·등급), 피스, 생산 Lot
    tag_seq, tag_no, pieces = _tag_and_pieces(db)
    with db() as s:
        plan = make_plan(s, "TL-PLAN-9802")
        s.add(MtProdLot(lot_no="TL-PLAN-9802-01", plant_seq=plan.plant_seq, plan_seq=plan.plan_seq, item_seq=plan.item_seq, qty=Decimal("1"),
                        is_default=True, status=code("3517", "생산중", session=s)))
        s.flush()
        t = label.label_info(s, "식별표", tag_no)
        assert t["barcode"] == tag_no and dict(t["big"])["용해번호"] == "6A2107K" and dict(t["big"])["식별표"] == tag_no
        names = [n for n, _ in t["lines"]]
        assert {"품번", "품명", "규격", "LotNo", "성적서", "프로젝트·호기", "수량", "발행일", "등급"} <= set(names)
        p = label.label_info(s, "피스", pieces[0])
        assert p["barcode"] == pieces[0] and "원 식별표" in dict(p["lines"]) and dict(p["lines"])["원 식별표"] == tag_no and "길이·치수" in dict(p["lines"])
        lot = label.label_info(s, "생산Lot", "TL-PLAN-9802-01")
        assert lot["barcode"] == "TL-PLAN-9802-01" and "생산계획번호" in dict(lot["lines"])
        assert label.label_info(s, "식별표", "MI000000000000") is None and label.label_info(s, "이상한", "x") is None


def test_render_pdf_has_text_size_and_reprint_mark(db):  # 03 5.23 ① 크기는 mt.label_size(100×50mm), ② 재출력 n 표시
    tag_seq, tag_no, pieces = _tag_and_pieces(db, "TO20260602", "TL90000602", "TL-PLAN-9803")
    with db() as s:
        pdf, infos = label.render_one(s, "식별표", [tag_no])
        assert pdf.startswith(b"%PDF") and infos[0]["print_count"] == 1 and s.get(MtIdtag, tag_seq).print_count == 1
        with pymupdf.open(stream=pdf, filetype="pdf") as d:
            assert d.page_count == 1 and abs(d[0].rect.width - 100 / 25.4 * 72) < 1 and abs(d[0].rect.height - 50 / 25.4 * 72) < 1
        txt = _pdf_text(pdf)
        assert tag_no in txt and "6A2107K" in txt and "재출력" not in txt
        pdf2, infos2 = label.render_one(s, "식별표", [tag_no])
        assert infos2[0]["print_count"] == 2 and "재출력 1" in _pdf_text(pdf2) and s.get(MtIdtag, tag_seq).last_printed_at is not None
        pdf3, _ = label.render_one(s, "식별표", [tag_no], count_print=False)
        assert s.get(MtIdtag, tag_seq).print_count == 2
        pp, _ = label.render_one(s, "피스", pieces)
        assert pieces[0] in _pdf_text(pp) and s.get(MtPiece, s.scalar(select(MtPiece.piece_seq).where(MtPiece.piece_no == pieces[0]))).print_count == 1
        with pytest.raises(LookupError):
            label.render_one(s, "식별표", ["MI000000000000"])


def test_label_size_setting(db):  # mt.label_size를 바꾸면 쪽 크기가 따라간다
    from mes.modules.sy.models import SyEnv

    tag_seq, tag_no, pieces = _tag_and_pieces(db, "TO20260603", "TL90000603", "TL-PLAN-9804")
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "mt.label_size")).one().env_value = "80x40"
        s.flush()
        pdf, _ = label.render_one(s, "식별표", [tag_no], count_print=False)
        with pymupdf.open(stream=pdf, filetype="pdf") as d:
            assert abs(d[0].rect.width - 80 / 25.4 * 72) < 1


def test_print_route_counts_logs_and_scopes(db, make_user, login_as, make_plant):  # 03 5.23 ② 출력마다 출력 횟수와 프로그램 사용 기록(출력)
    tag_seq, tag_no, pieces = _tag_and_pieces(db, "TO20260604", "TL90000604", "TL-PLAN-9805")
    pc = user_as(make_user, login_as, "t_pc_a11", ["PRODCTL"])
    r = pc.get(f"/api/v1/mes/mt/labels?kind=tag&no={tag_no}")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF") and r.headers["x-print-count"] == "1"
    r2 = pc.get(f"/api/v1/mes/mt/labels?kind=식별표&no={tag_no}")
    assert r2.status_code == 200 and "재출력 1" in _pdf_text(r2.content)
    with db() as s:
        assert s.get(MtIdtag, tag_seq).print_count == 2
        logs = list(s.scalars(select(SyProgUseLog).where(SyProgUseLog.action == code("1529", "출력", session=s))))
        assert len(logs) == 2 and logs[0].row_count == 1 and tag_no in logs[0].params_summary and logs[0].user_seq == pc.user_seq
    two = pc.get(f"/api/v1/mes/mt/labels?kind=piece&no={','.join(pieces[:2])}")
    assert two.status_code == 200
    with pymupdf.open(stream=two.content, filetype="pdf") as d:
        assert d.page_count == 2
    assert pc.get("/api/v1/mes/mt/labels?kind=tag&no=MI000000000000").status_code == 404
    assert pc.get("/api/v1/mes/mt/labels?kind=nope&no=x").status_code == 422
    assert pc.get("/api/v1/mes/mt/labels?kind=tag&no=").status_code == 422
    assert pc.get("/api/v1/mes/mt/labels?kind=tag&no=" + ",".join(f"A{i}" for i in range(51))).status_code == 422
    vw = user_as(make_user, login_as, "t_vw_a11", ["VIEWER"])  # 기능도 출력 권한도 없다
    assert vw.get(f"/api/v1/mes/mt/labels?kind=tag&no={tag_no}").status_code == 403
    other = make_plant("TP1")
    ot = make_user("t_ot_a11", ["PRODCTL"], plant="TP1")
    from mes.modules.sy.seed.s120_groups import add_data_auth

    with db() as s:
        add_data_auth(s, "공장", worker_seq=ot.worker_seq, plant_seq=other, read=True, write=True)
    oc = login_as("t_ot_a11")
    assert oc.get(f"/api/v1/mes/mt/labels?kind=tag&no={tag_no}").status_code == 403  # 다른 공장의 라벨
    from fastapi.testclient import TestClient

    assert TestClient(pc.app).get(f"/api/v1/mes/mt/labels?kind=tag&no={tag_no}").status_code == 401


def test_screen_query_and_print_action(db, make_user, login_as):  # 03-11 화면: 종류·번호로 조회하면 라벨 값이 보이고 [출력]이 PDF 주소를 연다
    tag_seq, tag_no, pieces = _tag_and_pieces(db, "TO20260605", "TL90000605", "TL-PLAN-9806")
    pc = user_as(make_user, login_as, "t_pc_b11", ["PRODCTL"])
    j = pc.post(f"{P}/query", json={"cond": {"label_kind": "식별표", "label_no": tag_no}})
    assert j.status_code == 200, j.text
    r = j.json()["sheets"]["label"]["rows"][0]
    assert r["label_no"] == tag_no and r["heat_no"] == "6A2107K" and r["lot_no"] == "TL-LOT-0001" and r["print_count"] == 0 and r["label_kind"] == "자재식별표"
    assert r["item_name"] and r["qty_text"]
    p = pc.post(f"{P}/query", json={"cond": {"label_kind": "피스", "label_no": f"{pieces[0]},{pieces[1]}"}}).json()["sheets"]["label"]["rows"]
    assert [x["label_no"] for x in p] == pieces[:2]
    assert pc.post(f"{P}/query", json={"cond": {"label_kind": "식별표", "label_no": "MI000000000000"}}).status_code == 404
    assert pc.post(f"{P}/query", json={"cond": {"label_kind": "식별표"}}).status_code == 422
    act = pc.post(f"{P}/actions/print", json={"rows": p})
    assert act.status_code == 200 and act.json()["open_url"] == f"/api/v1/mes/mt/labels?kind=piece&no={pieces[0]},{pieces[1]}"
    assert pc.post(f"{P}/actions/print", json={"rows": []}).status_code == 422
    assert pc.post(f"{P}/actions/print", json={"rows": [r, p[0]]}).status_code == 422  # 종류가 섞이면 한 번에 출력하지 않는다
