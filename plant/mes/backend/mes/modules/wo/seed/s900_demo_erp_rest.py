"""02·03 시연 거래 자료 보충: ERP가 보냈지만 앞선 시연 seed가 넣지 않은 작업지시·자재출고 (개요 10절). `uv run mes reset`에만 들어간다.

앞선 시연 seed(`s490` 등)는 2호기 작업지시 8건과 자재출고 3건만 만든다. ERP는 그 밖에 1호기 작업지시(`202610240001`), 다른 프로젝트 `BLR-260701-002`의
작업지시 6건(`202610260001`~`0006`)과 자재출고 `202611040001`·`202611090001`·`202611170005`·`202612140001`도 보낸다. 이것을 빼고 두 시스템을
실제로 연결하면 ERP의 보냄 건이 MES에서 새로 생겨 시연 자료가 달라진다. 그래서 **ERP가 실제로 만든 본문**(`mes/demo_fixture/erp_work.json`,
ERP 시연 DB의 IF-MES-02·08·09 대기열)에서 MES에 아직 없는 것만 받는 처리로 넣는다(ERP가 만든 시각 `created_at`을 받은 시각으로 쓴다).

- 이 seed는 맨 마지막에 돈다: 앞선 seed가 만든 순번(`wo_seq`·`issue_seq` …)이 밀리지 않는다.
- 1호기 작업지시(`202610240001`)는 ERP에서 완료 통지(순번 2)까지 갔다. MES에는 그 작업지시의 POP 실적·검사 기록이 없다(이 seed의 범위 밖).
  완료 통지로 `완료` 상태가 되지만 실적(`pp_result`)이 없는 상태다 — 화면·집계·예약 작업이 이를 견디는지는 `tests/demo/test_demo_erp_rest.py`가 본다.
- ERP 견본의 새 작업지시는 모두 `접수`(작성)·`완료`로만 들어간다(배분 전). BLR 작업지시 `0001`~`0003`은 완료 통지(순번 2)까지 받는다.
"""

from __future__ import annotations

from mes.demo_util import close_outbox, load_fixture, receive_work, unfreeze

ORDER = 900
DEMO = True


def run(s):
    receive_work(s, load_fixture("erp_work"), only_new=True)
    close_outbox(s)
    unfreeze()
