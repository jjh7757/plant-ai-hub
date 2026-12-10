"""프로젝트제조결산처리(통합)의 실행 틀 (ERP 06 4.3절, 5.10절, 6.10·6.11절, 7.11절).

- 단계 목록(이름·순서·`step_code`·처리화면·조회화면)은 코드에 고정한다(6.11절 끝 문장). `STEPS`가 5.10절 두 탭의 행 전부다.
  대분류 행(1. 2. 3. 4.)은 `header=True`이고 실행·선택 대상이 아니다. 실행 상태는 `co_close_step`(대분류 행은 두지 않는다).
- 단계의 처리는 `register_step(step_code, run=…, cancel=…)`로 등록한다. 이 파일은 처리 본문을 모른다. 등록이 없는 단계는
  "아직 처리가 없는 단계입니다"로 오류가 되어 뒤 단계를 막는다(조용히 완료로 두지 않는다).
  - `run(ctx: StepContext) -> StepResult`: 그 단계의 이전 결과를 스스로 지우고 다시 만든다(다시 돌려도 같은 결과). 업무 오류는
    `AppError`(보통 `StepError`)로 던진다. 대상이 없으면 `StepResult(skipped=True)`.
  - `cancel(ctx)`: [결산처리취소] 때 그 단계의 결과를 지운다(다른 모듈에 되쓴 값은 빈 값으로 다시 되쓴다).
  - 결산 전표를 만드는 단계는 `register_slip_probe(step_code, fn)`도 등록한다. `fn(s, run) -> [전표번호]`가 그 단계가 만든 전표다.
    앞 단계를 다시 돌릴 때와 원가계산시작처리가 이 목록으로 "결산 전표가 있으면 막는다"(7.11절)를 지킨다.
  - 처리 모듈은 `HANDLER_MODULES`에 이름을 두면 실행 전에 불러온다(둘째 묶음은 자기 모듈 이름을 더한다).
- 한 단계 = 한 savepoint(`begin_nested`). 단계가 `AppError`로 끝나면 그 단계가 쓴 것은 되돌리고, 오류 기록(오류여부·처리결과·시각·작업자)은
  바깥 트랜잭션에 남는다(`sy/appr.py`의 확정 실패 기록과 같은 방식). 그래서 [결산처리] 응답은 오류가 있어도 200이고 메시지로 알린다.
- 결산 실행 상태(4.3절): 미실행 → 진행중(원가계산시작처리) → 완료(결산 후 데이터 체크, 둘째 묶음이 `mark_run_complete`) → 마감(원가마감).
  [결산처리취소]가 원가계산시작처리 이전까지 지우면 미실행으로 되돌린다. 완료 뒤 어느 단계를 다시 돌리거나 지우면 진행중으로 되돌린다.
- 달 순서(7.11절): 실행 행을 만들기 전에 `assert_month_allowed`가 막고, 전월 실행·마감은 원가계산시작처리가 본다.
- 같은 달을 두 사람이 동시에 돌리거나 취소하지 못하게 실행 행에 '처리 중' 표시(`acquire`/`release`)를 잡는다.
- 결산 중에 수불마감·프로젝트마감이 취소되면 `mark_stale`(04·02가 `co.services.mark_stale`로 부른다)이 처음 단계부터 완료를 끈다.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import AppError, Conflict, Invalid

from . import services
from .master_services import month_end, restart_ym
from .models import CoCloseRun, CoCloseStep

T1 = "1. 원가계산준비(마감 및 집계)"
T2 = "2. 원가 계산"


@dataclass(frozen=True)
class StepDef:
    """고정 단계 한 행(5.10절 표). `kind`: `계산`(매달 실제로 도는 단계)·`조건`(대상이 있을 때만). 대분류 행은 `header`."""

    code: str
    tab: int
    sort: int
    level: int
    name: str
    proc_program: str | None = None  # 처리화면실행
    proc_label: str | None = None
    view_program: str | None = None  # 조회화면실행
    view_label: str | None = None
    kind: str = "계산"
    header: bool = False


def _h(code_: str, tab: int, sort: int, name: str) -> StepDef:
    return StepDef(code_, tab, sort, 1, name, kind="", header=True)


_STOCK = ("FrmWCOPjtStockList", "프로젝트재고금액상세조회")
_CHECK = ("FrmWCOCloseCheckList", "결산데이터체크조회")
_SLIP = ("FrmWACSlipList", "전표조회")
_ALLOC = ("FrmWCOAllocList", "배부내역조회")
_COSTL = ("FrmWCOPjtCostList", "프로젝트별원가조회")
_SUM = ("FrmWCOAcctSumList", "회계실적집계조회")
_SLIPP = "FrmWCOCloseSlip"

STEPS: list[StepDef] = [
    _h("T1_1", 1, 100, "1. 원가계산 전 체크"),
    StepDef("T1_1_1_PRECHECK", 1, 110, 2, "1) 결산 전 데이터 체크", None, None, *_CHECK),
    StepDef("T1_1_2_LEDGER_MAT", 1, 120, 2, "2) 수불마감 처리 (1) 자재", None, None, "FrmWLGLedgerList", "수불원장조회"),
    StepDef("T1_1_2_LEDGER_GDS", 1, 121, 2, "2) 수불마감 처리 (2) 상품", None, None, "FrmWLGLedgerList", "수불원장조회", kind="조건"),
    StepDef("T1_1_3_START", 1, 130, 2, "3) 원가계산시작처리"),
    StepDef("T1_1_4_SUM_MAT", 1, 140, 2, "4) 실적집계(생산/물류) (1) 자재", None, None, *_STOCK),
    StepDef("T1_1_4_SUM_GDS", 1, 141, 2, "4) 실적집계(생산/물류) (2) 상품", None, None, *_STOCK, kind="조건"),
    _h("T1_2", 1, 200, "2. 단가계산(자재/상품 재고평가)"),
    StepDef("T1_2_1_PRICE_GDS", 1, 210, 2, "1) 월별상품단가계산처리(월총평균)", None, None, *_STOCK, kind="조건"),
    StepDef("T1_2_2_PRICE_MAT", 1, 220, 2, "2) 월별자재단가계산처리(프로젝트개별법)", "FrmWCOPjtMatPrice", "자재단가계산처리(프로젝트개별법)",
            *_STOCK),
    _h("T1_3", 1, 300, "3. 원가계산전 전표처리"),
    StepDef("T1_3_1_ETC_MAT", 1, 310, 2, "1) 기타입출고전표처리(자재)", None, "기타입출고전표처리", *_SLIP, kind="조건"),
    StepDef("T1_3_2_ETC_GDS", 1, 320, 2, "2) 기타입출고전표처리(상품)", None, "기타입출고전표처리", *_SLIP, kind="조건"),
    _h("T1_4", 1, 400, "4. 원가계산 전 집계 처리"),
    StepDef("T1_4_1_ACCT_SUM", 1, 410, 2, "1) 회계실적 집계(PMS)", None, None, *_SUM),
    StepDef("T1_4_2_PJT_SUM", 1, 420, 2, "2) 프로젝트실적집계", None, None, *_COSTL),
    StepDef("T1_4_3_BASIS_SUM", 1, 430, 2, "3) 배부기준 집계", None, None, *_ALLOC),
    _h("T2_1", 2, 500, "1. 배부기준 및 발생비용 집계"),
    StepDef("T2_1_1_CC_COST", 2, 510, 2, "1) 코스트센터별 비용집계처리", None, None, *_SUM),
    StepDef("T2_1_2_BASIS", 2, 520, 2, "2) 배부기준집계처리", None, None, *_ALLOC),
    _h("T2_2", 2, 600, "2. 프로젝트 제조원가 계산 처리"),
    StepDef("T2_2_1_CC_ALLOC", 2, 610, 2, "1) 코스트센터 배부처리", None, None, *_ALLOC),
    StepDef("T2_2_2_PJT_COST", 2, 620, 2, "2) 프로젝트 원가계산", None, None, *_COSTL),
    StepDef("T2_2_3_UNIT_ALLOC", 2, 630, 2, "3) 장비호기별원가배부", "FrmWCOUnitAlloc", "프로젝트장비호기별원가배부",
            "FrmWCOPjtWipList", "프로젝트재공현황"),
    _h("T2_3", 2, 700, "3. 프로젝트 원가 결산전표처리"),
    StepDef("T2_3_1_SLIP_MAT", 2, 710, 2, "1) 프로젝트 재료비 대체 전표처리", _SLIPP, "프로젝트원가결산전표처리(재료비대체)", *_SLIP),
    StepDef("T2_3_2_SLIP_PJT", 2, 720, 2, "2) 프로젝트원가전표처리", _SLIPP, "프로젝트원가결산전표처리(프로젝트원가)", *_SLIP),
    StepDef("T2_3_3_SLIP_COGS", 2, 730, 2, "3) 프로젝트매출원가전표처리", _SLIPP, "프로젝트원가결산전표처리(매출원가)",
            "FrmWCOPjtCogsList", "프로젝트매출원가조회", kind="조건"),
    _h("T2_4", 2, 800, "4. 원가계산 후 체크"),
    StepDef("T2_4_1_POSTCHECK", 2, 810, 2, "1) 결산 후 데이터 체크", None, None, *_CHECK),
]
STEP_BY_CODE: dict[str, StepDef] = {d.code: d for d in STEPS}
RUN_STEPS: list[StepDef] = [d for d in STEPS if not d.header]  # 실행 순서
START_CODE = "T1_1_3_START"

MSG_DONE = "처리 작업이 완료되었습니다."
MSG_SKIP = "당월 원가처리대상이(가) 아닙니다."
MSG_NO_HANDLER = "아직 처리가 없는 단계입니다."


def step_index(code_: str) -> int:
    for i, d in enumerate(RUN_STEPS):
        if d.code == code_:
            return i
    raise Invalid(f"없는 결산 단계입니다: {code_}")


# ------------------------------------------------------------------ 등록 자리

@dataclass
class StepContext:
    """단계 처리 함수가 받는 값. `s`는 바깥 요청의 세션(savepoint 안)."""

    s: Session
    run: CoCloseRun
    acc_unit_seq: int
    yyyymm: str
    company_seq: int
    user_seq: int | None
    step: StepDef
    notes: list[str] = field(default_factory=list)

    @property
    def first_day(self) -> date:
        return date(int(self.yyyymm[:4]), int(self.yyyymm[4:]), 1)

    @property
    def last_day(self) -> date:
        return month_end(self.yyyymm)


@dataclass
class StepResult:
    message: str = MSG_DONE
    skipped: bool = False


class StepError(Conflict):
    """단계 처리의 업무 오류. 처리결과에 문구가 그대로 남고 뒤 단계가 막힌다."""

    code = "close_step_error"


@dataclass
class StepHandler:
    run: Callable[[StepContext], StepResult]
    cancel: Callable[[StepContext], None] | None = None


HANDLERS: dict[str, StepHandler] = {}
SLIP_PROBES: dict[str, Callable[[Session, CoCloseRun], list[str]]] = {}
HANDLER_MODULES = ["erp.modules.co.close_prep", "erp.modules.co.close_calc", "erp.modules.co.close_slip", "erp.modules.co.close_post"]


def register_step(step_code: str, run: Callable[[StepContext], StepResult], cancel: Callable[[StepContext], None] | None = None) -> None:
    """단계 처리 등록. 같은 단계를 다시 등록하면 바꾼다(모듈을 다시 불러와도 한 번만 걸린다)."""
    if step_code not in STEP_BY_CODE or STEP_BY_CODE[step_code].header:
        raise ValueError(f"등록할 수 없는 단계입니다: {step_code}")
    HANDLERS[step_code] = StepHandler(run, cancel)


def register_slip_probe(step_code: str, fn: Callable[[Session, CoCloseRun], list[str]]) -> None:
    """그 단계가 만든 결산 전표 번호 목록을 돌려주는 함수(7.11절 '결산 전표가 있으면 막는다'의 판정)."""
    if step_code not in STEP_BY_CODE:
        raise ValueError(f"없는 단계입니다: {step_code}")
    SLIP_PROBES[step_code] = fn


def load_handlers() -> None:
    for m in HANDLER_MODULES:
        importlib.import_module(m)


# ------------------------------------------------------------------ 결산 실행 행

def pjt_kind(s: Session) -> str:
    return code("8004", "PJT", session=s)


def status_code(s: Session, name: str) -> str:
    return code("8005", name, session=s)


def get_run(s: Session, acc_unit_seq: int, yyyymm: str) -> CoCloseRun | None:
    return s.scalars(select(CoCloseRun).where(CoCloseRun.acc_unit_seq == acc_unit_seq, CoCloseRun.yyyymm == yyyymm,
                                              CoCloseRun.close_kind == pjt_kind(s))).first()


def run_status(s: Session, run: CoCloseRun | None) -> str:
    return code_name(run.status, session=s) if run is not None else "미실행"


def prior_run(s: Session, acc_unit_seq: int, yyyymm: str) -> CoCloseRun | None:
    """원가 재시작월 이후, 이 달보다 앞선 가장 늦은 프로젝트 결산 실행. 기초(전월 기말 재공·단가)는 이 실행의 결과다."""
    return s.scalars(select(CoCloseRun).where(CoCloseRun.acc_unit_seq == acc_unit_seq, CoCloseRun.close_kind == pjt_kind(s),
                                              CoCloseRun.yyyymm < yyyymm, CoCloseRun.yyyymm >= restart_ym(s))
                     .order_by(CoCloseRun.yyyymm.desc())).first()


def check_month(yyyymm: str | None) -> str:
    if not yyyymm or len(str(yyyymm)) != 6 or not str(yyyymm).isdigit() or not 1 <= int(str(yyyymm)[4:]) <= 12:
        raise Invalid("원가연월은 YYYYMM 형식입니다.")
    return str(yyyymm)


def assert_open(s: Session, acc_unit_seq: int, yyyymm: str) -> None:
    """5.10절 규칙 '마감': 프로젝트제조원가마감이 된 달은 [결산처리]·[결산처리취소]가 막힌다."""
    if services.is_cost_closed(s, yyyymm=yyyymm, acc_unit_seq=acc_unit_seq):
        raise Conflict(f"{yyyymm}은 프로젝트 제조원가마감된 달입니다. 결산처리·결산처리취소를 할 수 없습니다.")


def assert_month_allowed(s: Session, acc_unit_seq: int, yyyymm: str) -> None:
    """7.11절 '결산은 달 순서대로': 결산 실행 행을 만들기 **전에** 막는 것.

    - 없는(또는 사용하지 않는) 회계단위, 원가 재시작월보다 앞선 달, 이번 달보다 뒤의 달 [자체: 끝나지 않은 달 뒤는 결산할 수 없다].
    - 이 달의 실행이 아직 없는데 더 늦은 달의 실행이 이미 있으면(한 번도 돌리지 않은 앞 달을 끼워 넣는 것) 막는다.
    재시작월보다 뒤의 달이 전월 실행·전월 마감을 가져야 한다는 것은 원가계산시작처리(`close_prep.run_start`)가 본다
    (결산 전 데이터 체크·수불마감은 전월 마감 전에도 돌릴 수 있다).
    """
    from ..da.models import DaAccUnit

    au = s.get(DaAccUnit, acc_unit_seq)
    if au is None or not au.use_yn:
        raise Conflict("없거나 사용하지 않는 회계단위입니다. 결산을 할 수 없습니다.")
    rs = restart_ym(s)
    if yyyymm < rs:
        raise Conflict(f"{yyyymm}은 원가 재시작월({rs})보다 앞선 달이라 결산할 수 없습니다.")
    if yyyymm > clock.today().strftime("%Y%m"):
        raise Conflict(f"{yyyymm}은 아직 오지 않은 달이라 결산할 수 없습니다.")
    if get_run(s, acc_unit_seq, yyyymm) is None:
        later = s.scalar(select(func.min(CoCloseRun.yyyymm)).where(CoCloseRun.acc_unit_seq == acc_unit_seq, CoCloseRun.close_kind == pjt_kind(s),
                                                                    CoCloseRun.yyyymm > yyyymm))
        if later:
            raise Conflict(f"{later} 결산이 이미 있어 그보다 앞선 {yyyymm}의 결산을 새로 시작할 수 없습니다(결산은 달 순서대로 합니다).")


# ------------------------------------------------------------------ 동시 실행 막기 [자체]

LOCK_EXPIRE_MIN = 30  # 실행이 죽어 표시가 남았을 때 이 시간이 지나면 만료로 본다
MSG_BUSY = "다른 사용자가 결산을 처리하고 있습니다. 잠시 뒤 다시 하십시오."


def acquire(s: Session, run: CoCloseRun, user_seq: int | None) -> None:
    """결산 실행 행에 '처리 중' 표시를 조건부 UPDATE로 잡는다(SQL Server·SQLite 공통 한 가지 방식).

    표시가 비었거나 `LOCK_EXPIRE_MIN`보다 오래됐을 때만 잡힌다. SQL Server에서는 이 UPDATE가 행 잠금을 잡으므로 같은 달을 동시에 돌리는
    다른 요청은 앞 요청의 트랜잭션이 끝날 때까지 기다린 뒤 표시를 다시 본다. 잡지 못하면 409.
    """
    s.flush()
    now = clock.now()
    res = s.execute(update(CoCloseRun).where(CoCloseRun.run_seq == run.run_seq,
                                             or_(CoCloseRun.locked_at.is_(None), CoCloseRun.locked_at < now - timedelta(minutes=LOCK_EXPIRE_MIN)))
                    .values(locked_at=now, locked_by=user_seq).execution_options(synchronize_session=False))
    if res.rowcount != 1:
        raise Conflict(MSG_BUSY)
    s.refresh(run, ["locked_at", "locked_by"])


def release(s: Session, run: CoCloseRun) -> None:
    run.locked_at = run.locked_by = None
    s.flush()


def ensure_run(s: Session, acc_unit_seq: int, yyyymm: str, company_seq: int = 1) -> CoCloseRun:
    run = get_run(s, acc_unit_seq, yyyymm)
    if run is None:
        run = CoCloseRun(acc_unit_seq=acc_unit_seq, yyyymm=yyyymm, close_kind=pjt_kind(s), status=status_code(s, "미실행"))
        s.add(run)
        s.flush()
    ensure_steps(s, run)
    return run


def ensure_steps(s: Session, run: CoCloseRun) -> dict[str, CoCloseStep]:
    have = {r.step_code: r for r in s.scalars(select(CoCloseStep).where(CoCloseStep.run_seq == run.run_seq))}
    for d in RUN_STEPS:
        if d.code not in have:
            r = CoCloseStep(run_seq=run.run_seq, step_code=d.code, tab_no=d.tab, sort_no=d.sort, level=d.level, step_name=d.name,
                            is_done=False, is_error=False, is_skipped=False)
            s.add(r)
            have[d.code] = r
    s.flush()
    return have


def mark_run_complete(s: Session, run: CoCloseRun) -> None:
    """결산 후 데이터 체크가 오류 없이 끝났을 때 부른다(둘째 묶음). 상태 완료, `finished_at` = 지금."""
    run.status = status_code(s, "완료")
    run.finished_at = clock.now()
    s.flush()


def _reopen_if_complete(s: Session, run: CoCloseRun) -> None:
    if run_status(s, run) == "완료":
        run.status = status_code(s, "진행중")


def invalidate(s: Session, run: CoCloseRun, from_code: str, reason: str) -> int:
    """`from_code`부터 마지막 단계까지 완료 표시를 끄고 그 단계의 처리결과에 사유를 남긴다. 결과 행은 지우지 않는다.
    실행 상태가 완료면 진행중으로 되돌린다(미실행으로는 되돌리지 않는다, 7.11절). 끈 단계 수."""
    rows = ensure_steps(s, run)
    n = 0
    for d in RUN_STEPS[step_index(from_code):]:
        r = rows[d.code]
        if r.is_done or r.is_skipped:
            r.is_done, r.is_skipped = False, False
            n += 1
    rows[from_code].result_msg = reason[:500]
    _reopen_if_complete(s, run)
    s.flush()
    return n


def mark_stale(s: Session, acc_unit_seq: int, yyyymm: str, reason: str) -> bool:
    """7.11절 마지막 항목: 결산 중(진행중·완료)에 수불마감·프로젝트마감을 취소하면 결산 전 데이터 체크부터 다시 돌리라고 표시한다.
    결산 실행이 없거나 미실행이면 할 일이 없다(거짓). 마감된 달은 부르는 쪽이 이미 막는다."""
    run = get_run(s, acc_unit_seq, yyyymm)
    if run is None or run_status(s, run) not in ("진행중", "완료"):
        return False
    invalidate(s, run, RUN_STEPS[0].code, f"{reason}: 결산 전 데이터 체크부터 다시 돌리십시오.")
    return True


def record_external(s: Session, run: CoCloseRun, step_code: str, message: str, user_seq: int | None) -> None:
    """처리화면(프로젝트원가결산전표처리 등)에서 그 단계의 일을 직접 했을 때의 기록. 앞 단계가 모두 완료여야 한다.
    그 뒤 단계의 완료는 끈다(5.10절 재처리 규칙과 같다)."""
    rows = ensure_steps(s, run)
    i = step_index(step_code)
    missing = next((p for p in RUN_STEPS[:i] if not rows[p.code].is_done), None)
    if missing is not None:
        raise Conflict(f"앞 단계 '{missing.name}'이(가) 완료되지 않았습니다. 결산처리를 먼저 하십시오.")
    now = clock.now()
    row = rows[step_code]
    row.start_time = row.end_time = now
    row.worker_seq, row.is_done, row.is_error, row.is_skipped, row.result_msg = user_seq, True, False, False, message[:500]
    for p in RUN_STEPS[i + 1:]:
        rows[p.code].is_done = rows[p.code].is_skipped = False
    run.last_worker_seq = user_seq
    _reopen_if_complete(s, run)
    s.flush()


# ------------------------------------------------------------------ 실행

def _ctx(s: Session, run: CoCloseRun, step: StepDef, user_seq: int | None, company_seq: int) -> StepContext:
    return StepContext(s=s, run=run, acc_unit_seq=run.acc_unit_seq, yyyymm=run.yyyymm, company_seq=company_seq, user_seq=user_seq, step=step)


def later_slips(s: Session, run: CoCloseRun, code_: str, *, include_self: bool = False) -> list[tuple[StepDef, list[str]]]:
    """`code_`보다 뒤(include_self면 그 단계도) 단계가 만든 결산 전표."""
    i = step_index(code_)
    out = []
    for d in RUN_STEPS[i if include_self else i + 1:]:
        probe = SLIP_PROBES.get(d.code)
        if probe is not None:
            nos = probe(s, run)
            if nos:
                out.append((d, nos))
    return out


def slip_block_message(found: list[tuple[StepDef, list[str]]]) -> str:
    parts = [f"{d.name}: {', '.join(nos[:3])}{' 외' if len(nos) > 3 else ''}" for d, nos in found]
    return "결산 전표가 있어 진행할 수 없습니다(" + "; ".join(parts) + "). [결산처리취소]로 전표 단계부터 지운 뒤 다시 돌리십시오."


def execute(s: Session, *, acc_unit_seq: int, yyyymm: str, codes: list[str], user_seq: int | None, company_seq: int = 1) -> dict:
    """[결산처리] (5.10절 규칙 실행·재처리·기록). 고른 단계를 위에서 아래로 돈다.

    - 앞 단계가 완료되지 않은 단계는 돌지 않는다(거기서 멈춘다). 단계가 오류로 끝나면 거기서 멈춘다.
    - 돈 단계보다 뒤의 단계는 완료여부가 꺼진다(다시 돌려야 한다).
    반환: `{"message", "done": [단계코드], "error": {"step_code", "message"} | None, "stopped": 단계코드 | None}`.
    """
    yyyymm = check_month(yyyymm)
    assert_open(s, acc_unit_seq, yyyymm)
    load_handlers()
    picked = sorted({c for c in codes if c in STEP_BY_CODE and not STEP_BY_CODE[c].header}, key=step_index)
    if not picked:
        raise Invalid("처리할 결산 단계를 고르십시오.")
    assert_month_allowed(s, acc_unit_seq, yyyymm)
    run = ensure_run(s, acc_unit_seq, yyyymm, company_seq)
    acquire(s, run, user_seq)
    out = _execute(s, run, picked, user_seq, company_seq)
    release(s, run)  # 예외로 끝나면 트랜잭션이 되돌아가 표시도 함께 사라진다
    return out


def _execute(s: Session, run: CoCloseRun, picked: list[str], user_seq: int | None, company_seq: int) -> dict:
    rows = ensure_steps(s, run)
    done: list[str] = []
    for c in picked:
        d = STEP_BY_CODE[c]
        i = step_index(c)
        missing = next((p for p in RUN_STEPS[:i] if not rows[p.code].is_done), None)
        if missing is not None:
            msg = f"앞 단계 '{missing.name}'이(가) 완료되지 않아 '{d.name}'부터 처리하지 않았습니다."
            return _summary(done, None, c, msg)
        row = rows[c]
        now = clock.now()
        row.start_time, row.end_time, row.worker_seq = now, None, user_seq
        run.last_worker_seq = user_seq
        # 다시 도는 단계 뒤는 완료 해제, 완료였던 실행은 진행중으로(처리 전에 한다: 결산 후 데이터 체크가 처리 안에서 완료로 둔다)
        for p in RUN_STEPS[i + 1:]:
            r = rows[p.code]
            if r.is_done or r.is_skipped:
                r.is_done, r.is_skipped = False, False
        _reopen_if_complete(s, run)
        handler = HANDLERS.get(c)
        error: str | None = None
        result: StepResult | None = None
        if handler is None:
            error = MSG_NO_HANDLER
        else:
            blockers = later_slips(s, run, c)
            if blockers:
                error = slip_block_message(blockers)
            else:
                try:
                    with s.begin_nested():
                        result = handler.run(_ctx(s, run, d, user_seq, company_seq))
                        s.flush()
                except AppError as e:
                    error = e.message
        row.end_time = clock.now()
        if error is not None:
            row.is_done, row.is_error, row.is_skipped = False, True, False
            row.result_msg = error[:500]
            s.flush()
            return _summary(done, {"step_code": c, "message": error}, c, f"'{d.name}' 단계가 오류로 끝났습니다: {error}")
        row.is_done, row.is_error, row.is_skipped = True, False, bool(result.skipped)
        row.result_msg = ((MSG_SKIP if result.skipped and not result.message else result.message) or MSG_DONE)[:500]
        done.append(c)
        s.flush()
    return _summary(done, None, None, f"결산 단계 {len(done)}개를 처리했습니다.")


def _summary(done: list[str], error: dict | None, stopped: str | None, message: str) -> dict:
    return {"message": message, "done": done, "error": error, "stopped": stopped}


def cancel(s: Session, *, acc_unit_seq: int, yyyymm: str, from_code: str, user_seq: int | None, company_seq: int = 1) -> dict:
    """[결산처리취소] (5.10절): 고른 단계부터 마지막 단계까지의 결과를 지운다. 뒤에서부터 지운다(전표 단계가 먼저 지워진다).

    한 단계의 지우기가 `AppError`로 실패하면 그 단계에 오류를 남기고 멈춘다(그보다 뒤 단계는 이미 지워졌다).
    원가계산시작처리 이전부터 지우면 결산 실행을 미실행으로 되돌린다.
    """
    yyyymm = check_month(yyyymm)
    assert_open(s, acc_unit_seq, yyyymm)
    load_handlers()
    if from_code not in STEP_BY_CODE or STEP_BY_CODE[from_code].header:
        raise Invalid("취소를 시작할 결산 단계를 고르십시오.")
    run = get_run(s, acc_unit_seq, yyyymm)
    if run is None:
        raise Conflict(f"{yyyymm}에는 결산 실행이 없습니다.")
    acquire(s, run, user_seq)
    out = _cancel(s, run, from_code, user_seq, company_seq)
    release(s, run)
    return out


def _cancel(s: Session, run: CoCloseRun, from_code: str, user_seq: int | None, company_seq: int) -> dict:
    rows = ensure_steps(s, run)
    i = step_index(from_code)
    cleared = 0
    for d in reversed(RUN_STEPS[i:]):
        row = rows[d.code]
        handler = HANDLERS.get(d.code)
        error: str | None = None
        if handler is not None and handler.cancel is not None:
            try:
                with s.begin_nested():
                    handler.cancel(_ctx(s, run, d, user_seq, company_seq))
                    s.flush()
            except AppError as e:
                error = e.message
        elif SLIP_PROBES.get(d.code) and SLIP_PROBES[d.code](s, run):
            error = "이 단계의 결산 전표를 지울 처리가 없습니다."
        if error is not None:
            row.is_error, row.result_msg, row.end_time, row.worker_seq = True, f"결산처리취소 실패: {error}"[:500], clock.now(), user_seq
            _reopen_if_complete(s, run)
            s.flush()
            return {"message": f"'{d.name}' 단계를 지우지 못했습니다: {error}", "cleared": cleared, "error": {"step_code": d.code, "message": error}}
        row.is_done = row.is_error = row.is_skipped = False
        row.start_time, row.end_time = None, None
        row.result_msg, row.worker_seq = "결산처리취소로 결과를 지웠습니다.", user_seq
        cleared += 1
    run.last_worker_seq = user_seq
    if i <= step_index(START_CODE):
        run.status = status_code(s, "미실행")
    else:
        _reopen_if_complete(s, run)
    s.flush()
    return {"message": f"결산 단계 {cleared}개의 결과를 지웠습니다.", "cleared": cleared, "error": None}


def step_rows(s: Session, acc_unit_seq: int, yyyymm: str) -> list[dict]:
    """화면 시트 행: 고정 목록에 실행 기록을 붙인다(대분류 행 포함). 실행이 없으면 기록 칸은 비어 있다."""
    run = get_run(s, acc_unit_seq, yyyymm)
    recs = {r.step_code: r for r in s.scalars(select(CoCloseStep).where(CoCloseStep.run_seq == run.run_seq))} if run else {}
    out = []
    for d in STEPS:
        r = recs.get(d.code)
        out.append({"step_code": d.code, "tab_no": d.tab, "sort_no": d.sort, "is_header": d.header, "step_name": d.name,
                    "sel": False, "std_price_apply": False,
                    "proc_label": d.proc_label, "proc_program": d.proc_program, "view_label": d.view_label, "view_program": d.view_program,
                    "is_done": bool(r.is_done) if r else False, "is_error": bool(r.is_error) if r else False,
                    "is_skipped": bool(r.is_skipped) if r else False,
                    "start_time": r.start_time if r else None, "end_time": r.end_time if r else None,
                    "result_msg": r.result_msg if r else None, "worker_seq": r.worker_seq if r else None, "step_kind": d.kind})
    return out
