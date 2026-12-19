"""03 자재 시연 거래 자료 (03 7.22절, 개요 10.3절): 자재 수령·식별표·용해번호 대조. `uv run mes reset`에만 들어간다.

- 2026-11-17 14:20 ERP 출고 `202611170006`(용접재료 ER90S-B3 5 KG -> 0001, ER70S-2 10 KG -> 0003) -> IF-MES-09 -> 박서준 수령,
  식별표 `MI202611170004`·`MI202611170005`, 용해번호(제조 Lot) 대조 15:10·15:12 일치.
- 2026-11-18 10:02 ERP 출고 `202611180004`(2호기 튜브: T22 360 M -> 0001, SA-210 A1 480 M -> 0003) -> IF-MES-09 -> 10:35 수령,
  식별표 `MI202611180002`(T22)·`MI202611180003`(A1, 용해번호 `6A2107K`), 10:48·10:50 대조 일치 -> IF-MES-05 송신 대기 행(이미 보낸 것으로 닫음).

**출고 통지 본문은 ERP가 실제로 보낸 것이다**: ERP 시연 DB의 IF-MES-09 대기열(`demo_fixture/erp_work.json`)에서 그 출고번호의 본문을 그대로 받는다(행의 필드·등급·`files` 모두).
ERP는 수입검사 때 Lot마다 올린 자재성적서 PDF를 `files`(파일명·크기·해시·조회 주소)로 싣는다(ERP 04 5.5.2절, `erp/demo/d70_receipt.py`).
성적서 파일: 그 `files`를 받는 처리가 `가져오기 대기`로 만들고, 진짜 `attach_fetch_pending`이 서명 GET으로 받는다
(ERP 쪽은 `demo_util.erp_files()`가 가짜 서버로 답한다 — 서버 없이 받는 구조는 그대로이고, 내용은 ERP `pdf()`와 같은 식으로 만들어 ERP가 알려 준 크기·해시와 맞는지 확인한다).
ERP 시연 seed나 견본이 바뀌면 `python plant/tools/refresh_fixtures.py --until-stable`로 견본을 다시 맞춘다.
절단·투입은 실적(`pp_result`)이 열려야 해서 용접 흐름과 함께 `wd/seed/s690_demo.py`가 한다(실적·투입·절단이 같은 날 같은 실적 안에서 얽힌다).
채번: 식별표 번호는 그날의 순번이다. 설계서가 `MI202611180001`을 "같은 날 앞선 다른 출고(seed)"라 하고 `MI202611170004`부터 시작하므로
`demo_util.set_serial`로 순번을 맞춘다(그 다른 출고 자체는 넣지 않았다 — 자체 판단).
"""

from __future__ import annotations

from sqlalchemy import select

from mes.demo_util import (
    close_outbox, fetch_erp_files, fixture_issue, freeze_at, pdf, receive, register_fixture_files, set_serial, term_seq, unfreeze, worker_seq,
)
from mes.modules.mt import tag_services as ts
from mes.modules.mt.receive import PATH
from mes.modules.mt.models import MtIssue
from mes.modules.mt.receive import mt_receive_issue
from mes.modules.sy import attach_services as att
from datetime import date, datetime, timedelta

ORDER = 580
DEMO = True

UNIT2 = "HRS-260202-001-02"
PJT = "HRS-260202-001"


def receive_issue(s, out_no):
    """ERP가 실제로 보낸 IF-MES-09 한 건(견본)을 받는다(받은 시각 = ERP가 만든 시각). 성적서 파일은 받는 처리가 `가져오기 대기`로 만들고,
    설계서대로 수신 1분 뒤에 진짜 받기를 돌린다."""
    e = fixture_issue(out_no)
    when = e["created_at"][:16]
    register_fixture_files([e])
    receive(s, mt_receive_issue, "IF-MES-09", PATH, e["payload"], when, key=out_no)
    fetch_erp_files(s, (datetime.fromisoformat(when) + timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M"))


def receive_and_tag(s, out_no, serl, *, recv_at, tag_at, verify_at, heat, worker="190027", term="POP-P1-005", location=None):
    """한 출고 행을 수령 -> 식별표 발행 -> 용해번호 대조(일치)한다. 식별표 번호를 돌려준다."""
    iss = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == out_no, MtIssue.erp_out_serl == serl)).one()
    w, t = worker_seq(s, worker), term_seq(s, term)
    freeze_at(recv_at)
    ts.mt_issue_receive(iss.issue_seq, worker_seq=w, term_seq=t, session=s)
    freeze_at(tag_at)
    tag = ts.mt_tag_issue(iss.issue_seq, [iss.qty], worker_seq=w, term_seq=t, location=location, session=s)[0]
    freeze_at(verify_at)
    # 대조 때 작업자가 종이 성적서를 찍은 사진 한 장을 붙인다(ERP가 보낸 성적서 사본은 이미 와 있어 `cert_ready`면 사진 없이도 저장되지만, 현장 습관대로 둔다)
    group = att.attach_put(None, [(f"{heat}_성적서.pdf", pdf())], "사내", "자사", "03", None, None, session=s)[0]
    ts.mt_tag_verify(tag["tag_seq"], heat, heat, worker_seq=w, term_seq=t, photo_group_seq=group, session=s)
    return tag["tag_no"]


def run(s):
    # ---- 11-17 용접재료
    receive_issue(s, "202611170006")
    set_serial(s, "MT_IDTAG", date(2026, 11, 17), None, 4)
    receive_and_tag(s, "202611170006", 1, recv_at="2026-11-17 15:00", tag_at="2026-11-17 15:02", verify_at="2026-11-17 15:10",
                    heat="B3-61182", location="용접 1작업장 자재 랙 R-1")
    receive_and_tag(s, "202611170006", 2, recv_at="2026-11-17 15:03", tag_at="2026-11-17 15:05", verify_at="2026-11-17 15:12",
                    heat="S2-70522", location="용접 1작업장 자재 랙 R-1")
    # ---- 11-18 튜브
    receive_issue(s, "202611180004")
    set_serial(s, "MT_IDTAG", date(2026, 11, 18), None, 2)
    a = receive_and_tag(s, "202611180004", 1, recv_at="2026-11-18 10:35", tag_at="2026-11-18 10:37", verify_at="2026-11-18 10:48",
                        heat="5B1934K", location="용접 1작업장 자재 랙 R-1")
    b = receive_and_tag(s, "202611180004", 2, recv_at="2026-11-18 10:35", tag_at="2026-11-18 10:38", verify_at="2026-11-18 10:50",
                        heat="6A2107K", location="용접 1작업장 자재 랙 R-1")
    assert (a, b) == ("MI202611180002", "MI202611180003"), (a, b)
    close_outbox(s)
    unfreeze()
