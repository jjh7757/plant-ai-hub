"""시연 3가-8. 2026년 11월 원가 결산과 마감 (06 4.1절·5.9·5.10·5.15절, 7.4~7.10절, 02 S14, 05 5.19절).

| 일시 | 사람 | 일 | 화면 |
|---|---|---|---|
| 2026-12-04 10:00 | 조현우(원가) | 11월 배부방법: 1단계 지정법 생산관리팀 → 용접WC 30·절단WC 20·조립WC 20·P1 활동센터 15·P2 활동센터 15(%), 2단계 자원동인법 용접·절단·조립WC → 분류전체(기준 프로젝트 공수) | 프로젝트제조배부방법등록 |
| 2026-12-04 14:00 | 조현우 | 02 프로젝트마감·공수마감(202611, 회계단위 A01의 사업단위 전부) | 프로젝트마감 |
| 2026-12-05 10:00 | 임수빈(회계) | 05 업무마감 5종(구매/외주·영업매출·생산실적·물류(수불)·회계비용전표) 점검 → 마감 | 업무마감 |
| 2026-12-06 09:30 | 조현우 | [결산처리] 전체선택: 결산 전 체크 → 수불마감 → 시작 → 실적집계 → 단가계산 → 회계실적 집계 → … → 결산 전표 3종(승인) → 결산 후 체크 → 완료 | 프로젝트제조결산처리(통합) |
| 2026-12-08 10:00 | 임수빈 | 프로젝트제조원가마감 → IF-PMS-07(확정) | 프로젝트제조원가마감 |

05 업무마감의 영업매출 점검은 세금계산서매출 거래명세서(P1 유형 `HRSG 제작(납품기준)`의 1호기)를 "전표 없는 출고 거래명세서"로 세지 않는다
(전표를 세금계산서에서 만든다). 그래서 업무마감 5종 → 결산처리 전체 → 원가마감까지 이 단계 하나로 끝난다.

호기배부기준은 따로 등록하지 않고 환경설정(원가) 기본값(계약금액비율)을 쓴다(06 7.6절 P1 예가 계약금액비율이다). 원가계정·예산구조 대응은 기준 seed의 것이다.
임수빈·조현우를 `원가` 그룹에 넣은 것은 `d72_opening.py`다(06 8절: 원가 화면과 [결산처리]·[마감]은 원가 그룹).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common.codes import code

from ..modules.ac.constants import BIZ_ORDER
from ..modules.co import close_engine as ce
from ..modules.co.models import CoAllocBasis, CoCostCenter
from ..modules.da.models import DaBizUnit
from . import slip_flow as sf
from . import util as u

ORDER = 84

YM = "202611"
HW, LIM = "140019", "090011"  # 조현우, 임수빈
P1, P2 = "HRS-260202-001", "BLR-260701-002"


def _cc(s, cd: str) -> int:
    return s.scalars(select(CoCostCenter).where(CoCostCenter.cc_code == cd)).one().cc_seq


def alloc_methods(s, acc: int) -> None:
    labor = s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_name == "프로젝트 공수")).one().basis_seq
    with u.as_user(s, HW, "2026-12-04 10:00") as p:
        u.screen_save(s, p, "FrmWCOPjtAllocMethod", head={
            "acc_unit_seq": acc, "yyyymm": YM, "step_no": 1, "alloc_name": "생산관리팀 지정 배부", "method": code("8008", "지정법", session=s)},
            sheets={"rates": [{"_state": "A", "from_cc_seq": _cc(s, "D610"), "to_cc_seq": _cc(s, to), "rate": rate}
                              for to, rate in (("WC150", 30), ("WC110", 20), ("WC140", 20), (P1, 15), (P2, 15))]})
        u.screen_save(s, p, "FrmWCOPjtAllocMethod", head={
            "acc_unit_seq": acc, "yyyymm": YM, "step_no": 2, "alloc_name": "작업장 공수 배부", "method": code("8008", "자원동인법", session=s)},
            sheets={"rows": [{"_state": "A", "from_cc_seq": _cc(s, wc), "basis_seq": labor, "to_scope": code("8009", "분류전체", session=s)}
                             for wc in ("WC150", "WC110", "WC140")]})


def project_close(s, acc: int) -> None:
    with u.as_user(s, HW, "2026-12-04 14:00") as p:
        for bu in s.scalars(select(DaBizUnit).where(DaBizUnit.acc_unit_seq == acc, DaBizUnit.use_yn.is_(True)).order_by(DaBizUnit.biz_unit_seq)):
            u.screen_save(s, p, "FrmWPJClose", sheets={"sheet1": [{"_state": "U", "biz_unit_seq": bu.biz_unit_seq, "close_ym": YM,
                                                                     "is_closed": True, "is_mh_closed": True}]})


def biz_close(s, acc: int) -> None:
    """05 업무마감 5종: 점검 → 마감."""
    cond = {"acc_unit_seq": acc, "yyyymm": YM}
    rows = [{"biz_kind": k} for k in BIZ_ORDER]
    with u.as_user(s, LIM, "2026-12-05 10:00") as p:
        u.screen_action(s, p, "FrmWACBizClose", "check", rows=rows, cond=cond)
    with u.as_user(s, LIM, "2026-12-05 10:10") as p:
        u.screen_action(s, p, "FrmWACBizClose", "close", rows=rows, cond=cond)


def close_run(s, acc: int) -> dict:
    with u.as_user(s, HW, "2026-12-06 09:30") as p:
        res = u.screen_action(s, p, "FrmWCOPjtClose", "run", cond={"acc_unit_seq": acc, "yyyymm": YM, "select_all": True}, sheets={})
    if res["result"]["error"] is not None:
        raise RuntimeError(f"11월 결산이 멈췄습니다: {res['result']['error']}")
    return res


def cost_close(s, acc: int) -> None:
    with u.as_user(s, LIM, "2026-12-08 10:00") as p:
        u.screen_action(s, p, "FrmWCOCostClose", "close", rows=[{"acc_unit_seq": acc, "yyyymm": YM}])


def run(s) -> None:
    acc = sf.ids(s)["unit"]
    alloc_methods(s, acc)
    project_close(s, acc)
    biz_close(s, acc)
    finish(s, acc)


def finish(s, acc: int) -> None:
    """11월 결산처리(전체) → 완료 확인 → 프로젝트제조원가마감 → 대기열 닫기."""
    close_run(s, acc)
    run_ = ce.get_run(s, acc, YM)
    assert ce.run_status(s, run_) == "완료", ce.run_status(s, run_)
    cost_close(s, acc)
    u.mark_outbox_sent(s, delay=timedelta(seconds=20))
