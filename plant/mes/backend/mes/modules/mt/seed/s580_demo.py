"""03 자재 시연 거래 자료 (03 7.22절, 개요 10.3절): 자재 수령·식별표·용해번호 대조. `uv run mes reset`에만 들어간다.

- 2026-12-17 14:20 ERP 출고 `202612170006`(용접재료 ER90S-B3 5 KG -> 0001, ER70S-2 10 KG -> 0003) -> IF-MES-09 -> 박서준 수령,
  식별표 `MI202612170004`·`MI202612170005`, 용해번호(제조 Lot) 대조 15:10·15:12 일치.
- 2026-12-18 10:02 ERP 출고 `202612180004`(2호기 튜브: T22 360 M -> 0001, SA-210 A1 480 M -> 0003) -> IF-MES-09 -> 10:35 수령,
  식별표 `MI202612180002`(T22)·`MI202612180003`(A1, 용해번호 `6A2107K`), 10:48·10:50 대조 일치 -> IF-MES-05 송신 대기 행(이미 보낸 것으로 닫음).

성적서 파일: 출고 통지의 `files`(ERP 파일 목록)를 받는 처리가 `가져오기 대기`로 만들고, 진짜 `attach_fetch_pending`이 서명 GET으로 받는다
(ERP 쪽은 `demo_util.erp_files()`가 가짜 서버로 답한다 — 파일 내용은 자리표시 PDF).
절단·투입은 실적(`pp_result`)이 열려야 해서 용접 흐름과 함께 `wd/seed/s690_demo.py`가 한다(실적·투입·절단이 같은 날 같은 실적 안에서 얽힌다).
채번: 식별표 번호는 그날의 순번이다. 설계서가 `MI202612180001`을 "같은 날 앞선 다른 출고(seed)"라 하고 `MI202612170004`부터 시작하므로
`demo_util.set_serial`로 순번을 맞춘다(그 다른 출고 자체는 넣지 않았다 — 자체 판단).
"""

from __future__ import annotations

from sqlalchemy import select

from mes.demo_util import close_outbox, erp_file_ref, fetch_erp_files, freeze_at, pdf, receive, set_serial, term_seq, unfreeze, worker_seq
from mes.modules.md.models import MdPlant, MdWh
from mes.modules.mt import tag_services as ts
from mes.modules.mt.receive import PATH
from mes.modules.mt.models import MtIssue
from mes.modules.mt.receive import mt_receive_issue
from mes.modules.sy import attach_services as att
from datetime import date

ORDER = 580
DEMO = True

UNIT2 = "HRS-260302-001-02"
PJT = "HRS-260302-001"


def issue_row(serl, wo, item, lot, heat, cert, qty, unit, wh, out_kind="출고"):
    return {"out_serl": serl, "seq_no": 1, "out_kind": out_kind, "wo_no": wo, "pjt_no": PJT, "unit_no": UNIT2, "item_no": item,
            "lot_no": lot, "heat_no": heat, "mill_cert_no": cert, "qty": qty, "unit_cd": unit, "wh_cd": wh, "sec_grade": 2,
            "data_origin": 1, "files": [erp_file_ref(f"{cert}.pdf")]}


def wh_cd(s) -> str:
    p = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one()
    return s.scalars(select(MdWh).where(MdWh.plant_seq == p.plant_seq, MdWh.use_yn == True).order_by(MdWh.wh_seq)).first().wh_cd  # noqa: E712


def receive_issue(s, out_no, out_date, rows, when, fetch_at=None):
    """IF-MES-09 한 요청을 받는다. 성적서 파일은 받는 처리가 `가져오기 대기`로 만들고, `fetch_at`(설계서: 수신 1분 뒤)에 진짜 받기를 돌린다."""
    receive(s, mt_receive_issue, "IF-MES-09", PATH, {"out_no": out_no, "biz_unit_cd": "P1", "out_date": out_date, "rows": rows}, when,
            key=out_no)
    fetch_erp_files(s, fetch_at or when)


def receive_and_tag(s, out_no, serl, *, recv_at, tag_at, verify_at, heat, worker="190027", term="POP-P1-005", location=None):
    """한 출고 행을 수령 -> 식별표 발행 -> 용해번호 대조(일치)한다. 식별표 번호를 돌려준다."""
    iss = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == out_no, MtIssue.erp_out_serl == serl)).one()
    w, t = worker_seq(s, worker), term_seq(s, term)
    freeze_at(recv_at)
    ts.mt_issue_receive(iss.issue_seq, worker_seq=w, term_seq=t, session=s)
    freeze_at(tag_at)
    tag = ts.mt_tag_issue(iss.issue_seq, [iss.qty], worker_seq=w, term_seq=t, location=location, session=s)[0]
    freeze_at(verify_at)
    # 성적서 사본: ERP가 파일을 같이 보내는 경로(files)는 시연에서 쓰지 않고, 대조할 때 종이 성적서 사진 대신 파일 한 장을 붙인다
    group = att.attach_put(None, [(f"{heat}_성적서.pdf", pdf())], "사내", "자사", "03", None, None, session=s)[0]
    ts.mt_tag_verify(tag["tag_seq"], heat, heat, worker_seq=w, term_seq=t, photo_group_seq=group, session=s)
    return tag["tag_no"]


def run(s):
    wh = wh_cd(s)
    # ---- 12-17 용접재료
    receive_issue(s, "202612170006", "2026-12-17", [
        issue_row(1, "202612160001", "CM-ER90SB3-24", "HW-B3-2610-118", "B3-61182", "HBS-MTC-2610-118", "5.00000", "KG", wh),
        issue_row(2, "202612160003", "CM-ER70S2-24", "HW-70S2-2611-205", "S2-70522", "HBS-MTC-2611-205", "10.00000", "KG", wh),
    ], "2026-12-17 14:20", "2026-12-17 14:21")
    set_serial(s, "MT_IDTAG", date(2026, 12, 17), None, 4)
    receive_and_tag(s, "202612170006", 1, recv_at="2026-12-17 15:00", tag_at="2026-12-17 15:02", verify_at="2026-12-17 15:10",
                    heat="B3-61182", location="용접 1작업장 자재 랙 R-1")
    receive_and_tag(s, "202612170006", 2, recv_at="2026-12-17 15:03", tag_at="2026-12-17 15:05", verify_at="2026-12-17 15:12",
                    heat="S2-70522", location="용접 1작업장 자재 랙 R-1")
    # ---- 12-18 튜브
    receive_issue(s, "202612180004", "2026-12-18", [
        issue_row(1, "202612160001", "RM-TB-213T22-3840", "HB2611-T22-0391", "5B1934K", "HBS-MTC-2611-0391", "360.00000", "M", wh),
        issue_row(2, "202612160003", "RM-TB-210A1-3832", "HB2611-A1-0457", "6A2107K", "HBS-MTC-2611-0457", "480.00000", "M", wh),
    ], "2026-12-18 10:02", "2026-12-18 10:03")
    set_serial(s, "MT_IDTAG", date(2026, 12, 18), None, 2)
    a = receive_and_tag(s, "202612180004", 1, recv_at="2026-12-18 10:35", tag_at="2026-12-18 10:37", verify_at="2026-12-18 10:48",
                        heat="5B1934K", location="용접 1작업장 자재 랙 R-1")
    b = receive_and_tag(s, "202612180004", 2, recv_at="2026-12-18 10:35", tag_at="2026-12-18 10:38", verify_at="2026-12-18 10:50",
                        heat="6A2107K", location="용접 1작업장 자재 랙 R-1")
    assert (a, b) == ("MI202612180002", "MI202612180003"), (a, b)
    close_outbox(s)
    unfreeze()
