"""06 7.9절 03 자재 쪽 수집원천: `03자재성적서`·`03용접재료성적서`(출고 행 하나 = 항목 하나)·`03자재목록`(발행 때 PDF). 투입·식별표는 03 처리의 결과를 흉내 낸다
(진짜 03 자료로 모으는 것은 시연 자료 시험 `tests/demo/test_demo_book.py`가 한다)."""

from __future__ import annotations

import pymupdf
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.book import issue_services as iss
from mes.modules.book.collect import collect_book
from mes.modules.book.common import secs_of
from mes.modules.book.models import DbBookItem
from mes.modules.book.scope import Scope
from mes.modules.sy.attach_services import attach_list, attach_read

from .book_helpers import issuable, issue_acked, make_book, upload

TAG = {"tag_no": "MI-T-1", "item_no": "RM-T", "item_seq": None, "mill_cert_no": "MC-1", "released_at": None, "verify": {"result_name": "일치"}}


def _stub(monkeypatch, s, wo_seq: int):
    g = upload(s, owner="03", table="mt_issue", text="mtr")
    tag = {**TAG, "issue": {"issue_seq": 5, "erp_out_no": "TO-1", "erp_out_serl": 2, "attach_group_seq": g, "mill_cert_no": "MC-1"}}
    inputs = [{"tag_no_resolved": "MI-T-1", "tag_no": "MI-T-1", "piece_no": "MI-T-1-01", "wo_seq": wo_seq, "item_no": "RM-T", "heat_no": "H-A1", "mill_cert_no": "MC-1",
               "lot_no": "L-1"},
              {"tag_no_resolved": "MI-T-1", "tag_no": "MI-T-1", "piece_no": "MI-T-1-02", "wo_seq": wo_seq, "item_no": "RM-T", "heat_no": "H-A1", "mill_cert_no": "MC-1", "lot_no": "L-1"}]
    monkeypatch.setattr(Scope, "material_inputs", property(lambda self: inputs))
    monkeypatch.setattr(Scope, "tag", lambda self, tn: tag if tn == "MI-T-1" else None)
    monkeypatch.setattr(Scope, "pass_tag_nos", property(lambda self: ["MI-T-1"]))
    return g


def test_collect_material_items(db, monkeypatch, d0118):  # 7.9: 출고 행 하나 = 항목 하나(같은 식별표의 피스가 둘이어도 하나), 키 `03자재성적서:{출고번호}-{행}`
    with db() as s:
        u, b = make_book(s, "M1")
        got = {x.sec_no: code_name(x.fill_status, session=s) for x in secs_of(s, b.book_seq)}
        assert got["07"] == "누락" and got["08"] == "해당없음" and got["12"] == "해당없음"  # 투입·재료 패스가 없을 때
        g = _stub(monkeypatch, s, u.wos[0].wo_seq)
        collect_book(b, session=s)
        its = {i.collect_key: i for i in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq))}
        assert its["03자재성적서:TO-1-2"].sec_no == "08" and its["03자재성적서:TO-1-2"].attach_group_seq == g and its["03자재성적서:TO-1-2"].file_cnt == 1
        assert its["03용접재료성적서:TO-1-2"].sec_no == "12" and its["03자재성적서:TO-1-2"].title.startswith("자재 성적서 MC-1")
        assert its[f"03자재목록:{u.unit_no}"].sec_no == "07" and its[f"03자재목록:{u.unit_no}"].file_cnt == 0  # 조립 중에는 빈 묶음
        got = {x.sec_no: code_name(x.fill_status, session=s) for x in secs_of(s, b.book_seq)}
        assert got["07"] == "수록" and got["08"] == "수록" and got["12"] == "수록"  # 재료가 생기면 자동 해당없음·누락이 수록으로


def test_issue_fills_material_list_pdf(db, monkeypatch, d0118, people):  # 7.10 발행 때 만드는 항목(자재 목록)은 발행 때 PDF를 채운다(출처 시스템생성)
    with db() as s:
        u, b = issuable(s, monkeypatch, "M2", plant_seq=people.plant, no_drawing=True)
        _stub(monkeypatch, s, u.wos[0].wo_seq)
        r = issue_acked(b, people.qa, session=s)
        assert r["issued"], [i for i in r["check"]["items"] if i["result_name"] == "막음"]
        it = s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.collect_key == f"03자재목록:{u.unit_no}")).one()
        f = attach_list(it.attach_group_seq, session=s)
        assert len(f) == 1 and f[0]["file_name"] == f"자재목록_{u.unit_no}.pdf" and it.file_cnt == 1
        s.commit()
        text = "".join(p.get_text() for p in pymupdf.open(stream=attach_read(it.attach_group_seq, 1, session=s)[1], filetype="pdf"))
        assert "H-A1" in text and "MI-T-1-01" in text and "MI-T-1-02" in text and "일치" in text and "MC-1" in text


def test_generated_item_cannot_be_excluded(db, monkeypatch, d0118):  # 상-2: 이 문서가 스스로 만드는 항목(03자재목록)은 사람이 제외할 수 없다 — 필수 목차 07이 사람 판단으로 풀리지 않는다
    import pytest

    from plant_common.errors import Conflict

    from mes.modules.book import book_services as bs
    from mes.modules.book.collect import decide_fill

    with db() as s:
        u, b = make_book(s, "M3")
        _stub(monkeypatch, s, u.wos[0].wo_seq)
        collect_book(b, session=s)
        it = s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.collect_key == f"03자재목록:{u.unit_no}")).one()
        with pytest.raises(Conflict):
            bs.item_exclude(b, it.bitem_seq, "빼겠다", session=s)
        assert code_name(it.item_status, session=s) == "사용"
        # 이미 제외된 옛 자료(방어): 만들 항목이 하나도 없으면 필수 목차는 수록이 아니다
        it.item_status = code("6521", "제외", session=s)
        s.flush()
        sec = next(x for x in secs_of(s, b.book_seq) if x.sec_no == "07")
        assert decide_fill(s, sec, 0, Scope(s, b))[0] == "누락"
