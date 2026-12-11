"""시연 1-마. 실행예산과 결재 문서 A (시연 시나리오 5절 2026-03-09 ~ 03-12, 대조 문서 3.8·3.9절).

| 일시 | 일 |
|---|---|
| 2026-03-09 09:50 | 김도윤이 프로젝트실행예산수립(`FrmWPJBudget`)에서 P1 실행예산 입력(과목 10개, 합계 3,280,000,000) → 번호 `202603090001` |
| 2026-03-09 09:52 | 김도윤 [결재상신] → IF-GW-02(그룹웨어 응답은 `FakeGw`) → 작성 건 `EX20260309-0001`. 실제 상신 처리 함수(`sy/appr.py` `submit`)를 지난다 |
| 2026-03-09 10:00 | IF-GW-03 상신(결재 문서 ID `GW20260309-000001`) |
| 2026-03-10 09:30 / 16:20 | 정민아 승인 / 임수빈 협조 |
| 2026-03-11 11:00 | 배성훈 승인(실행예산은 전결 없음) |
| 2026-03-12 14:00 | 강태호 승인 → 완료(문서번호 `PBG-2026-0004`) → ERP 예산확정(확정자 `050001`) → IF-GW-04 확정성공(14:01) |

IF-GW-03은 그룹웨어가 보낸 통지를 **수신 처리 함수**(`sy/appr.py` `receive_event`)로 받는다(`util.receive`). 결재 문서 ID·문서번호·결재자·시각은
그룹웨어 시연 seed(`gw/modules/ap/seed/s950_demo_docs.py` 문서 A)와 같다. 예산 과목은 그룹웨어 seed가 3행(직접재료비·외주가공비·시험검사비)으로 가정했으나
ERP가 보내는 본문은 예산구조의 2레벨 과목 10행이다(합계 3,280,000,000은 같다. 대조 문서 4절 12번).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from ..modules.pj.models import PjBudget, PjBudgetAcct, PjProject
from ..modules.sy import appr
from . import util as u

ORDER = 40

PJT_NO = "HRS-260302-001"
DOC_ID = "GW20260309-000001"
DOC_NO = "PBG-2026-0004"
BUDGET_NO = "202603090001"
ACCOUNT = "gw-to-erp"

# 대조 문서 3.8절: 예산과목 10개, 합계 3,280,000,000
AMOUNTS = [("직접재료비", 1_800_000_000), ("간접재료비", 100_000_000), ("직접노무비", 480_000_000), ("간접노무비", 100_000_000),
           ("여비교통비", 100_000_000), ("운반비", 100_000_000), ("검사비", 150_000_000), ("기타경비", 100_000_000),
           ("외주가공비", 300_000_000), ("외주용역비", 50_000_000)]

# (일련번호, 이벤트, 일시, 사번, 줄 번호, 줄 종류, 의견)
EVENTS = [
    (2, "승인", "2026-03-10 09:30:00", "080003", 1, "결재", "해당 기안을 승인합니다."),
    (3, "협조", "2026-03-10 16:20:00", "090011", 2, "협조", "동의. 예산과목별 금액을 확인하였습니다."),
    (4, "승인", "2026-03-11 11:00:00", "070002", 3, "결재", "해당 기안을 승인합니다."),
    (5, "승인", "2026-03-12 14:00:00", "050001", 4, "결재", "승인합니다."),
]


def _event(s, *, serl: int, kind: str, at: str, who: str, line_no=None, line_kind=None, comment=None, **extra) -> dict:
    e = u.emp_by_no(s, who)
    return {"appr_doc_id": DOC_ID, "doc_kind_cd": "PjtBudget", "erp_doc_no": BUDGET_NO, "appr_round": 1, "event_kind": kind,
            "event_serl": serl, "event_at": at.replace(" ", "T"), "actor_emp_no": who, "actor_name": e.emp_name, "comment": comment,
            "comment_withheld": False, "line_no": line_no, "line_kind": line_kind, "acting_yn": False, **extra}


def run(s) -> None:
    pjt = s.scalars(select(PjProject).where(PjProject.pjt_no == PJT_NO, PjProject.is_current == True)).one()  # noqa: E712
    accts = {a.acct_name: a.budget_acct_seq for a in s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_level == 2))}

    # 09:50 실행예산 입력
    with u.as_user(s, "150012", "2026-03-09 09:50") as p:
        r = u.screen_save(s, p, "FrmWPJBudget", head={"pjt_seq": pjt.pjt_seq, "biz_unit_seq": pjt.biz_unit_seq, "write_date": "2026-03-09"},
                          sheets={"rows": [{"_state": "A", "budget_acct_seq": accts[name], "req_amt": amt} for name, amt in AMOUNTS]})
        budget_seq = r["key"]["budget_seq"]
    b = s.get(PjBudget, budget_seq)
    assert b.budget_no == BUDGET_NO and int(b.total_amt) == 3_280_000_000, (b.budget_no, b.total_amt)

    # 09:52 [결재상신] → IF-GW-02. 실제 상신 처리(작성중 잠금·본문 만들기·작성 건)를 지난다
    with u.as_user(s, "150012", "2026-03-09 09:52:10") as p:
        a = u._PROVIDER.screen_auth(s, p, "FrmWPJBudget")
        assert a.can_rw
        with u.if_log_in_session():
            out = appr.submit("PjtBudget", budget_seq, p, session=s)
    assert out["result"]["draft_no"] == "EX20260309-0001", out

    # 10:00 IF-GW-03 상신 → 03-12 14:00 완료
    u.receive(s, "IF-GW-03", _event(s, serl=1, kind="상신", at="2026-03-09 10:00:05", who="150012", drafter_emp_no="150012",
                                    draft_dept_cd="D310"), account_id=ACCOUNT, at="2026-03-09 10:00:06")
    for serl, kind, at, who, line_no, line_kind, comment in EVENTS:
        recv = u.dt(at) + timedelta(seconds=2)
        u.receive(s, "IF-GW-03", _event(s, serl=serl, kind=kind, at=at, who=who, line_no=line_no, line_kind=line_kind, comment=comment),
                  account_id=ACCOUNT, at=recv)
    res = u.receive(s, "IF-GW-03", _event(s, serl=6, kind="완료", at="2026-03-12 14:00:00", who="050001", appr_doc_no=DOC_NO,
                                          final_approver_emp_no="050001", final_actor_emp_no="050001"),
                    account_id=ACCOUNT, at="2026-03-12 14:00:04")
    assert not res.errors, res.errors
    s.expire_all()
    b = s.get(PjBudget, budget_seq)
    assert b.is_confirmed, "예산확정이 되지 않았습니다"
    # IF-GW-04 확정성공은 ERP가 14:00:04에 쌓고 1분쯤 뒤 보낸 것으로 닫는다
    u.mark_outbox_sent(s, delay=timedelta(seconds=57), only=("IF-GW-04",))
