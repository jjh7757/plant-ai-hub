"""IF-PMS-07 비용 현황 송신 (ERP 06 7.9절·9절, 연동 계약 4.2절 IF-PMS-07, PMS 06 6.2·7.5절 `ct_receive_cost`).

보내는 주소는 `POST /if/v1/pms/costs`(PMS 01 9.3절). 프로젝트 × 연월마다 대기열 한 건(연동 키 `{프로젝트번호}:{연월}`)이고 본문에 그 달의 예산과목 행을
모두 싣는다. 같은 키로 다시 쌓으면 01 대기열이 보내지 않은 옛 건을 취소하고, PMS는 (프로젝트번호 + 연월 + 예산과목)으로 덮어쓴다.

연동 계약은 항목만 정했다. JSON 키는 받는 쪽(PMS)이 먼저 구현하며 정한 이름을 따른다(`plant/pms/연동-요청.md`의 IF-PMS-07 줄,
PMS `rp/cost.py` `receive_cost`). 행마다 프로젝트번호·연월·송신 순번을 싣고, 머리의 `erp_pjt_no`·`send_seq`는 같은 값의 기본값이다:

```
{"erp_pjt_no": "HRS-260302-001", "send_seq": 7, "ym": "202612", "is_confirmed": true, "sec_grade": 3, "data_origin": 1,
 "rows": [{"pjt_no": "HRS-260302-001", "ym": "202612", "acct_cd": "12", "acct_name": "직접재료비", "acct_sort_no": 1,
           "group_cd": "3", "group_name": "재료비", "send_no": 7, "budget_amt": 1800000000, "budget_degree": "2",
           "appro_amt": 0, "cost_amt": 52880000, "is_confirmed": true}, ...]}
```

- `acct_cd`: 02 예산과목 키(`pj_budget_acct.budget_acct_seq`를 글자로). 예산구조에 없는 원가계정(기타금액)은 `"0"`, 이름 `기타금액` [자체].
- `group_cd`·`group_name`: 예산과목의 1레벨(예산분류). `acct_sort_no`: 예산과목 순서.
- `appro_amt`·`cost_amt`: 그 달(당월)의 품의 단계·원가 단계 집행액(PMS가 누계를 더한다). 잠정값의 원가 단계에는 배부분이 빠져 있다.
- `send_no`: 송신 순번. 프로젝트마다 늘어나는 번호(행과 `co_pjt_budget_send`에 남긴 값의 최댓값 + 1) [자체].
- 그 달의 행이 모두 없어지면(예산도 집행도 없어진 달) 머리만 있고 `rows`가 빈 본문을 **한 번** 보낸다(`is_confirmed` 거짓). PMS는 머리에 `ym`이 있는
  본문을 그 프로젝트·연월의 전부로 보고 본문에 없는 과목을 0으로 맞춘다(PMS 요청, 2026-12-10) [자체].
- `sec_grade`·`data_origin`: 정수. 비용 행에는 따로 등급이 없어 프로젝트의 등급·출처를 싣는다(개요 4.6절 "높은 쪽") [자체].
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.integration.outbox import enqueue, outbound

from ...pj import services as pj
from ...pj.models import PjBudgetAcct
from ..models import CoPjtBudgetActual, CoPjtBudgetSend

IF_NO = "IF-PMS-07"
PATH = "/if/v1/pms/costs"
outbound(IF_NO, path=PATH)

ETC_CD, ETC_NAME = "0", "기타금액"


def if_key(pjt_no: str, ym: str) -> str:
    return f"{pjt_no}:{ym}"


def build_payload(s: Session, pjt_seq: int, ym: str, rows: list[CoPjtBudgetActual], send_no: int) -> dict:
    p = pj.current_project(s, pjt_seq)
    accts = {a.budget_acct_seq: a for a in s.scalars(select(PjBudgetAcct))}
    final = bool(rows) and all(r.is_final for r in rows)
    pjt_no = p.pjt_no if p else None
    out = []
    for r in sorted(rows, key=lambda x: ((accts[x.budget_acct_seq].sort_no or 0) if x.budget_acct_seq in accts else 10**9, x.budget_acct_seq)):
        a = accts.get(r.budget_acct_seq) if r.budget_acct_seq else None
        g = accts.get(a.parent_seq) if a and a.parent_seq else None
        out.append({"pjt_no": pjt_no, "ym": ym, "acct_cd": str(r.budget_acct_seq) if a else ETC_CD,
                    "acct_name": a.acct_name if a else ETC_NAME, "acct_sort_no": (a.sort_no if a else None) or (0 if a else 999999),
                    "group_cd": str(g.budget_acct_seq) if g else ETC_CD, "group_name": g.acct_name if g else ETC_NAME, "send_no": send_no,
                    "budget_amt": int(r.budget_amt or 0), "budget_degree": r.budget_rev,
                    "appro_amt": int(r.appro_amt or 0), "cost_amt": int(r.cost_amt or 0), "is_confirmed": bool(r.is_final)})
    return {"erp_pjt_no": pjt_no, "send_seq": send_no, "ym": ym, "is_confirmed": final,
            "sec_grade": int(p.sec_grade) if p and p.sec_grade is not None else None,
            "data_origin": int(p.data_origin) if p and p.data_origin is not None else None, "rows": out}


def send(s: Session, pjt_seq: int, ym: str) -> bool:
    """그 프로젝트·연월의 예산 대비 실적 행을 IF-PMS-07로 쌓는다(같은 트랜잭션). 프로젝트번호가 없으면 거짓.

    행이 없으면 보내지 않는다. 다만 전에 행이 있는 본문을 보낸 달이면 빈 본문을 한 번 보낸다(받는 쪽에 옛 값이 남지 않게)."""
    rows = list(s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == ym, CoPjtBudgetActual.pjt_seq == pjt_seq)))
    p = pj.current_project(s, pjt_seq)
    if p is None or not p.pjt_no:
        return False
    log = s.get(CoPjtBudgetSend, (pjt_seq, ym))
    if not rows and (log is None or not log.row_cnt):
        return False
    send_no = max(int(s.scalar(select(func.max(CoPjtBudgetActual.send_no)).where(CoPjtBudgetActual.pjt_seq == pjt_seq)) or 0),
                  int(s.scalar(select(func.max(CoPjtBudgetSend.send_no)).where(CoPjtBudgetSend.pjt_seq == pjt_seq)) or 0)) + 1
    now = clock.now()
    for r in rows:
        r.send_no, r.sent_at = send_no, now
    if log is None:
        log = CoPjtBudgetSend(pjt_seq=pjt_seq, yyyymm=ym, send_no=send_no)
        s.add(log)
    log.send_no, log.row_cnt, log.is_final, log.sent_at = send_no, len(rows), bool(rows) and all(r.is_final for r in rows), now
    s.flush()
    enqueue(IF_NO, if_key(p.pjt_no, ym), build_payload(s, pjt_seq, ym, rows, send_no), src=("co_pjt_budget_actual", pjt_seq),
            sec_grade=p.sec_grade, session=s)
    return True


def emptied_projects(s: Session, ym: str) -> set[int]:
    """전에 행이 있는 본문을 보냈는데 지금은 그 달 행이 하나도 없는 프로젝트. 행에서 프로젝트를 찾는 쪽(마감·마감취소)이 놓치지 않게 한다."""
    have = set(s.scalars(select(CoPjtBudgetActual.pjt_seq).where(CoPjtBudgetActual.yyyymm == ym).distinct()))
    sent = set(s.scalars(select(CoPjtBudgetSend.pjt_seq).where(CoPjtBudgetSend.yyyymm == ym, CoPjtBudgetSend.row_cnt > 0)))
    return sent - have
