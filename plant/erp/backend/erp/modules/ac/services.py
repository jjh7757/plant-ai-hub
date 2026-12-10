"""회계(ac)가 다른 모듈에 주는 처리 (ERP 05 4.4·7.1~7.6·9절).

02·03·04·06이 이 파일의 함수를 부른다. 1단계에서 서명과 계약을 세웠고 2단계에서 본문을 채웠다(`PENDING`은 비었다).
전표 처리의 본문은 전표 화면과 같이 쓰려고 `slip_services.py`에 두었다.

| 처리 (설계서 이름) | 함수 | 설계서 | 지금 |
|---|---|---|---|
| 자동전표 만들기 | `create_auto_slip` | 4.4, 7.1~7.5, 9 | 구현(본문은 `slip_services.py`) |
| 자동전표 지우기 | `delete_auto_slip` | 4.4, 9 | 구현 |
| (3.5절 결산처리 화면이 저장 뒤 승인) | `approve_slip`, `cancel_slip_approval` | 3.5, 5.18, 7.4 | 구현 |
| 전표 삭제 통지 받기의 등록 자리 | `register_slip_origin`, `notify_origin_deleted` | 4.4, 9 | 구현 |
| 마감 상태 조회 | `get_close_status`, `assert_open` | 7.5, 9 | 구현(물류(수불)마감은 04 `lg_close`를 읽는다) |
| 거래처 잔액 조회 | `get_cust_balance` | 7.6, 9 | 구현(계정별 잔액. 건별 미반제는 화면 단계) |
| 분개 도우미 | `journal_method_of`, `check_auto_slip_balance`, `find_account`, `get_cfg_acct` | 3.5, 5.13, 5.14 | 구현 |

결재 연동 처리(`@appr_body("Slip.body")`, `@appr_confirm("전표승인")`, `@appr_cancel("전표승인")`)는 `approvals/slip.py`에 있다.

## 자동전표의 흐름 (4.4절)

```
업무 화면 [전표처리]
  ├ 분개방법 자동분개 → create_auto_slip(s, req, preview=True)  → AutoSlipResult.draft 를 전표입력(자동전표) 창에 넘긴다
  │                     창의 [저장] → create_auto_slip(s, req, draft=고친 draft)       → 전표 저장, (자동승인이면 승인)
  └ 분개방법 시스템분개 → create_auto_slip(s, req)                                        → 창 없이 저장, (자동승인이면 승인)
전표가 저장되면 05가 `register_slip_origin`으로 등록된 원천 처리(`on_posted`)를 불러 원천 문서의 `slip_seq`·`slip_no`를 채우게 한다.
```
- 같은 업무 문서에 전표는 하나다: 같은 `(origin_kind, origin_seq)`에 전표가 이미 있으면 `Conflict`. 다시 만들려면 `delete_auto_slip`.
- 전표를 지우는 길은 둘이다. ① 전표에서 삭제불가 유형: 원천 화면의 [전표취소]가 `delete_auto_slip`. ② 삭제 가능 유형(구매매입정산처리,
  외주정산처리): 전표입력의 [삭제] → 05가 `notify_origin_deleted`로 원천의 `on_deleted`를 불러 원천 `slip_seq`를 비운다.
- 승인된 전표는 먼저 승인취소해야 지울 수 있다(4.4절). 자동승인 유형 전표도 같다(설계서 그대로).

## 오류

화면 API가 받는 `plant_common.errors`를 그대로 던진다.

| 오류 | 뜻 |
|---|---|
| `NotFound` 404 | 전표유형·회계단위·전표가 없다 |
| `Conflict` 409 | 마감된 달(전표입력 월마감·회계비용전표마감·회계SuperUser 월마감), 이미 전표가 있다, 사용 중지된 전표유형, 결재연동 유형은 결재로만 승인 |
| `Invalid` 422 | 분개 검사(7.1절)에 걸린다: 차대 불일치, 계정 필수 항목(거래처·코스트센터·증빙·필수 관리항목) 빈칸, 적요 빈칸, 기표불가 계정, 원가항목 호기 불일치, 자동전표계정설정이 값을 못 구함. `errors[].block`은 `rows`, `row`는 분개 행 순서(0부터) |
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code_name
from plant_common.errors import Conflict, NotFound

from ..da.models import DaBizUnit
from .constants import BIZ_KINDS, BIZ_LABELS, BIZ_ORDER, LOGISTICS
from .models import AcAccount, AcAutoSlipCfg, AcBizClose, AcClose, AcSlip, AcSlipRow, AcSlipType

# 다음 단계가 본문을 만들 함수. 비어 있으면 이 파일이 끝난 것이다.
PENDING: list[str] = []

# ---------------------------------------------------------------- 자료형


@dataclass
class AutoSlipLine:
    """업무 문서의 행 하나(또는 건 하나)가 분개에 내놓는 값. 행의 금액·키는 7.2절 표의 열 이름과 같다.

    `amounts`: 금액원천 키(`constants.AMT_SOURCES`)별 금액. 원화 정수. 키 `TOTAL`을 비우면 `SUPPLY + VAT`.
        예) 세금계산서매출 한 호기: `{"SUPPLY": 1_200_000_000, "VAT": 120_000_000}`,
            입금 한 행: `{"RECEIPT": 500_000_000}`, 결산 원가 전표 한 행: `{"COST": 52_880_000}`.
    `cust_seq`: 거래처(자동전표계정설정 `cust_source = ORIGIN`인 행에 쓴다).
    `pjt_seq`, `unit_seq`: 프로젝트·호기(02). 원가항목원천(`cost_item_source`)이 `UNIT`이면 호기, 호기가 없으면 프로젝트다(7.3절).
    `cc_seq`: 코스트센터(06). `cc_source = ORIGIN`이면 이 값을 쓴다. `PJTCC`는 05가 `pjt_seq`의 활동센터를 찾는다.
    `use_dept_seq`: 사용부서(`cc_source = USEDEPT`일 때 그 부서의 코스트센터를 쓴다).
    `item_seq`: 품목. `acct_rule = ITEMASSET`이면 품목 → 품목자산분류의 처리계정으로 계정을 정한다.
    `acct_seq`: 부르는 쪽이 정한 계정. `acct_rule = COSTITEM`인 행이 이 값을 쓴다(02 비용항목의 계정, 03 외주계약유형별 계정,
        04·06 기타출고구분의 처리계정, 06 집합계정·대체계정).
    `recv_kind`: 입금구분 소분류코드(`3005`). `acct_rule = RECVKIND`가 그 추가 열 `계정과목`을 쓴다.
    `evidence_cd`: 증빙(`3007`). `evidence_source = ORIGIN`인 행에 쓴다.
    `settle_kind`: 대변 정산계정(환경설정 행 `RECV_ACCT`·`ADVANCE_ACCT`·`PROG_RECV_ACCT`)을 이 값으로 바꾼다.
        전표유형 `세금계산서청구`의 정산계정 `ADVANCE_ACCT`(납품기준, 기본) 또는 `PROG_RECV_ACCT`(예산투입진행률, 7.2절 11번),
        전표유형 `입금`의 세금계산서 없는 선수 입금 `ADVANCE_ACCT`(7.2절 4번)에 쓴다.
    `clear_slip_seq`, `clear_serl`: 입금이 반제하는 채권 행(`ac_slip_row`의 키, 7.6절). 반제 대상 행과 계정이 같은 분개 행에 붙는다.
        비우고 `settle_kind`도 비우면 외상매출금 대변의 "미지정 반제"이고, 세금계산서 없는 선수 입금이면 부르는 쪽이
        `settle_kind="ADVANCE_ACCT"`를 주어 05가 대변 계정을 선수금으로 바꾼다(7.2절 4번).
    `origin_serl`: 원천 문서의 행 번호(분개 행에 `origin_serl`로 남긴다).
    `summary_vars`: 적요형식(`{원천일} {거래처} {프로젝트번호}` …)의 빈칸을 채울 값. 없는 낱말은 05가 거래처·프로젝트 이름으로 채운다.
    `mgmt_values`: 관리항목 1~4의 값 `{1: "..."}`. 거래처·세금계산서번호 같은 값을 부르는 쪽이 안다면 준다.
    """

    amounts: dict[str, int]
    cust_seq: int | None = None
    pjt_seq: int | None = None
    unit_seq: int | None = None
    cc_seq: int | None = None
    use_dept_seq: int | None = None
    item_seq: int | None = None
    acct_seq: int | None = None
    recv_kind: str | None = None
    evidence_cd: str | None = None
    settle_kind: str | None = None
    clear_slip_seq: int | None = None
    clear_serl: int | None = None
    origin_serl: int | None = None
    summary_vars: dict[str, str] = field(default_factory=dict)
    mgmt_values: dict[int, str] = field(default_factory=dict)


@dataclass
class AutoSlipRequest:
    """`create_auto_slip`의 입력 한 건.

    `slip_type`: 전표유형 이름(3.5절 그대로, 예 `세금계산서매출`). 수기분개 유형(일반전표·기초잔액)은 쓸 수 없다.
    `acc_unit_seq`: 회계단위. 사업단위만 알면 `da_biz_unit.acc_unit_seq`로 찾아 넣는다(부르는 쪽 몫).
    `acct_date`: 회계일. 채번(회계일 기준)과 마감 검사(7.5절)의 기준이다.
    `origin_kind`, `origin_seq`: 원천 문서. `constants.ORIGIN_KINDS`의 값과 그 문서의 `{개체}_seq`. 원천 문서에는 전표가 하나뿐이다.
    `lines`: 원천 문서의 행들(건 단위 문서면 한 건). 비어 있으면 `Invalid`.
    `biz_unit_seq`: 전표를 만든 업무의 사업단위. `dept_seq`, `emp_seq`: 기표부서·기표자(비우면 `user_seq`의 사원·부서).
    `remark`: 전표 비고. `close_run_seq`: 06 원가 결산 실행(`co_close_run`) 키 — 결산 전표만.
    `slip_unit_seq`: 비우면 회계단위의 전표관리단위(01 `da_slip_unit`, 회계단위마다 하나).
    """

    slip_type: str
    acc_unit_seq: int
    acct_date: date
    origin_kind: str
    origin_seq: int
    lines: list[AutoSlipLine]
    biz_unit_seq: int | None = None
    dept_seq: int | None = None
    emp_seq: int | None = None
    remark: str | None = None
    close_run_seq: int | None = None
    slip_unit_seq: int | None = None


@dataclass
class SlipRowDraft:
    """전표 행 한 줄. 칸 이름은 `ac_slip_row`와 같다. 금액은 원화 정수, 차변·대변 중 하나만 0이 아니다."""

    serl: int
    acct_seq: int
    dr_amt: int = 0
    cr_amt: int = 0
    summary: str | None = None
    evidence_cd: str | None = None
    own_dept_seq: int | None = None
    cc_seq: int | None = None
    cost_item_kind: str | None = None  # 3004 코드값
    cost_item_seq: int | None = None
    pjt_seq: int | None = None
    unit_seq: int | None = None
    cust_seq: int | None = None
    acct_sub_seq: int | None = None
    mgmt_values: dict[int, str] = field(default_factory=dict)
    origin_kind: str | None = None
    origin_seq: int | None = None
    origin_serl: int | None = None
    clear_slip_seq: int | None = None
    clear_serl: int | None = None


@dataclass
class SlipHeadDraft:
    """전표 머리. 칸 이름은 `ac_slip`과 같다(번호·승인 칸은 저장할 때 05가 채운다)."""

    slip_type_seq: int
    acc_unit_seq: int
    slip_unit_seq: int
    acct_date: date
    biz_unit_seq: int | None = None
    dept_seq: int | None = None
    emp_seq: int | None = None
    remark: str | None = None
    origin_kind: str | None = None
    origin_seq: int | None = None
    close_run_seq: int | None = None


@dataclass
class SlipDraft:
    """저장 전 분개. 전표입력(자동전표) 창이 보여 주고 사람이 고친 뒤 `create_auto_slip(draft=...)`로 저장한다.

    `notices`: 알림 문구(예: 원가항목이 프로젝트·호기인 행의 코스트센터를 프로젝트 활동센터로 바꾼 것, 7.3절).
    """

    head: SlipHeadDraft
    rows: list[SlipRowDraft]
    notices: list[str] = field(default_factory=list)


@dataclass
class AutoSlipResult:
    """`create_auto_slip`의 결과.

    저장했으면 `slip_seq`·`slip_no`(전표번호 `YYYYMMDD-NNNN`)가 있고 자동승인 유형이면 `is_approved`와 `acct_slip_no`
    (회계전표번호)도 있다. 업무 문서는 `slip_seq`·`slip_no`를 자기 테이블에 남긴다. `preview=True`였으면 저장하지 않았으므로
    `saved = False`이고 `draft`만 있다.
    """

    saved: bool
    draft: SlipDraft
    slip_seq: int | None = None
    slip_no: str | None = None
    is_approved: bool = False
    acct_slip_no: str | None = None


@dataclass
class SlipDeleteResult:
    """`delete_auto_slip`의 결과. 업무 규칙으로 못 지우는 것은 예외가 아니라 `ok = False`와 `reason`으로 돌려준다.

    `reason` 예: `승인된 전표입니다. 승인취소 뒤에 지우세요`, `{yyyymm} 회계월이 마감되었습니다`, `결재 중인 전표입니다`.
    """

    ok: bool
    reason: str | None = None
    slip_no: str | None = None


@dataclass
class ApproveResult:
    acct_slip_no: str
    approved_at: datetime


# ---------------------------------------------------------------- 원천 문서 등록 자리 (구현)


@dataclass
class SlipOriginHandlers:
    on_posted: Callable[[Session, int, int, str], None] | None = None  # (s, origin_seq, slip_seq, slip_no)
    on_deleted: Callable[[Session, int, int], bool] | None = None  # (s, origin_seq, slip_seq) → 원천이 slip_seq를 비웠는가
    build_request: Callable[[Session, int], "AutoSlipRequest"] | None = None  # (s, origin_seq) → 자동전표 요청


SLIP_ORIGINS: dict[str, SlipOriginHandlers] = {}


def register_slip_origin(origin_kind: str, *, on_posted: Callable[[Session, int, int, str], None] | None = None,
                         on_deleted: Callable[[Session, int, int], bool] | None = None,
                         build_request: Callable[[Session, int], "AutoSlipRequest"] | None = None) -> None:
    """원천 모듈이 자기 `origin_kind`의 전표 알림을 받는 자리(`autodiscover`가 부르는 폴더의 파일에서 등록한다).

    `on_posted(s, origin_seq, slip_seq, slip_no)`: 05가 전표를 저장한 직후(같은 트랜잭션) 부른다. 전표입력(자동전표) 창에서
        사람이 저장하는 길은 05 화면이 저장하므로 이 등록이 있어야 원천 문서에 `slip_seq`·`slip_no`가 남는다.
        시스템분개 유형처럼 부르는 쪽이 `create_auto_slip` 결과를 직접 받아 적어도 되고, 이 등록은 있어도 된다(같은 값을 쓴다).
    `on_deleted(s, origin_seq, slip_seq) -> bool`: 전표에서 삭제가 가능한 유형(구매매입정산처리, 외주정산처리)을 전표입력에서
        지울 때 05가 부른다(4.4절 2번, 설계서의 "전표 삭제 통지"). 원천 문서의 `slip_seq`·`slip_no`를 비우고 `True`를 돌려준다.
        `False`를 돌려주거나 예외를 던지면 전표 삭제도 되돌린다(같은 트랜잭션).
    `build_request(s, origin_seq) -> AutoSlipRequest` (선택, 2단계에서 더함): 전표입력(자동전표) 창(`FrmWACSlipAuto`)이 원천 문서
        키(`{"origin_kind", "origin_seq"}`)로 열렸는데 아직 전표가 없을 때 분개 미리보기(`preview=True`)와 창의 [저장]에 쓸 요청을
        원천 모듈에게 받는다. 업무 화면의 [전표처리]는 `{"open": {"program_id": "FrmWACSlipAuto", "key": {"origin_kind": …,
        "origin_seq": …}}}`를 돌려주면 된다. 등록하지 않으면 그 창은 전표가 이미 있는 원천만 연다.
    """
    SLIP_ORIGINS[origin_kind] = SlipOriginHandlers(on_posted, on_deleted, build_request)


def notify_origin_deleted(s: Session, origin_kind: str | None, origin_seq: int | None, slip_seq: int) -> bool:
    """전표 삭제를 원천 모듈에 알린다. 등록된 `on_deleted`가 없으면 알릴 곳이 없으므로 `True`."""
    h = SLIP_ORIGINS.get(origin_kind or "")
    if h is None or h.on_deleted is None or origin_seq is None:
        return True
    return bool(h.on_deleted(s, origin_seq, slip_seq))


# ---------------------------------------------------------------- 분개 도우미 (구현)


def journal_method_of(s: Session, slip_type: str) -> str:
    """전표유형 이름 → 전표분개방법 이름(`수기분개`·`자동분개`·`시스템분개`). 업무 화면 [전표처리]가 팝업을 띄울지 정하는 데 쓴다.

    오류: 없는 유형이면 `NotFound`.
    """
    t = s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == slip_type)).first()
    if t is None:
        raise NotFound(f"전표유형 '{slip_type}'이 없습니다.")
    return code_name(t.journal_method) or ""


def _vector(source: str) -> dict[str, int]:
    return {"SUPPLY": 1, "VAT": 1} if source == "TOTAL" else {source: 1}


def check_auto_slip_balance(rows: list[Any]) -> list[str]:
    """자동전표계정설정 행들의 구조 검사(5.13절 규칙): 차변 금액원천 합과 대변 금액원천 합이 같은 구조여야 한다.

    `rows`는 `차대(dr_cr)`·`금액원천(amt_source)` 속성(또는 같은 이름의 키)을 가진 것. `TOTAL`은 `SUPPLY + VAT`로 푼다.
    같지 않으면 어긋난 금액원천 이름을 적은 문구 목록을, 같으면 빈 목록을 돌려준다.
    """
    sums = {"D": {}, "C": {}}
    for r in rows:
        dc = r["dr_cr"] if isinstance(r, dict) else r.dr_cr
        src = r["amt_source"] if isinstance(r, dict) else r.amt_source
        for k, n in _vector(src).items():
            sums[dc][k] = sums[dc].get(k, 0) + n
    errors = []
    for k in sorted(set(sums["D"]) | set(sums["C"])):
        if sums["D"].get(k, 0) != sums["C"].get(k, 0):
            errors.append(f"금액원천 {k}의 차변 {sums['D'].get(k, 0)}행과 대변 {sums['C'].get(k, 0)}행이 맞지 않습니다.")
    return errors


def find_account(s: Session, acct_code: str) -> AcAccount | None:
    """계정코드(예 `93000`)로 계정과목을 찾는다. 06이 대체계정(기본 잡손실)의 `acct_seq`를 찾을 때 쓴다."""
    return s.scalars(select(AcAccount).where(AcAccount.acct_code == acct_code)).first()


def get_cfg_acct(s: Session, acc_unit_seq: int, cfg_kind: str, slip_type_seq: int | None = None) -> int | None:
    """자동전표환경설정(5.14절)에서 설정구분 `cfg_kind`(`constants.CFG_KINDS`의 키)의 계정과목 `acct_seq`를 찾는다.

    전표유형별 행이 있으면 그것을, 없으면 공통(전표유형 비움) 행을 쓴다. 같은 구분의 행이 여럿(기본 상대계정 등)이면
    `cfg_seq`가 앞선 것을 돌려준다. 없으면 `None`.
    """
    base = select(AcAutoSlipCfg).where(AcAutoSlipCfg.acc_unit_seq == acc_unit_seq, AcAutoSlipCfg.cfg_kind == cfg_kind)
    for cond in ([AcAutoSlipCfg.slip_type_seq == slip_type_seq] if slip_type_seq else []) + [AcAutoSlipCfg.slip_type_seq.is_(None)]:
        row = s.scalars(base.where(cond).order_by(AcAutoSlipCfg.cfg_seq)).first()
        if row is not None:
            return row.acct_seq
    return None


# ---------------------------------------------------------------- 마감 상태 조회 (구현, 7.5·9절)


@dataclass
class CloseStatus:
    """그 회계단위·그 달의 마감 상태.

    `input_closed`·`approve_closed`·`super_closed`: 회계월마감 3단계(`ac_close`).
    `biz`: 업무마감별 마감 여부. 키는 `constants.BIZ_ORDER`(`PURCHASE`·`SALES`·`PRODUCTION`·`LOGISTICS`·`ACCEXP`).
        `LOGISTICS`(물류(수불))는 04의 `lg_close`를 읽어 채운다(`_logistics_closed`, 5.19절 ②): 그 회계단위의 사용 중인 사업단위
        전부가 그 달에 마감구분 자재·제상품 둘 다 마감돼야 `True`다.
    """

    acc_unit_seq: int
    yyyymm: str
    input_closed: bool = False
    approve_closed: bool = False
    super_closed: bool = False
    biz: dict[str, bool | None] = field(default_factory=dict)


def _acc_unit_of(s: Session, acc_unit_seq: int | None, biz_unit_seq: int | None) -> int:
    if acc_unit_seq:
        return acc_unit_seq
    if biz_unit_seq:
        bu = s.get(DaBizUnit, biz_unit_seq)
        if bu is not None and bu.acc_unit_seq:
            return bu.acc_unit_seq
    raise NotFound("회계단위를 찾을 수 없습니다(회계단위 또는 회계단위가 있는 사업단위를 주어야 합니다).")


def _logistics_closed(s: Session, acc_unit_seq: int, ym: str) -> bool:
    """물류(수불)마감 여부(05 5.19절 ②, 7.5절; 04 7.10절). 04 `lg_close`(사업단위 × 연월 × 자재·제상품)를 읽는다.

    그 회계단위의 사용 중인 사업단위가 모두, 그 달에 마감구분 자재·제상품 둘 다 마감돼야 마감이다. 사업단위가 없으면 마감이 아니다.
    사용 중지된 사업단위는 04가 마감하지 않을 수 있어 세지 않는다. 04를 함수 안에서 불러온다(04가 05를 부르는 길과 순환을 피한다).
    """
    from ..lg.services import CLOSE_KIND_GOODS, CLOSE_KIND_MATERIAL, is_ledger_closed

    biz_units = list(s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == acc_unit_seq,
                                                                       DaBizUnit.use_yn == True)))  # noqa: E712
    if not biz_units:
        return False
    return all(is_ledger_closed(s, biz_unit_seq=b, ym=ym, close_kind=k)
               for b in biz_units for k in (CLOSE_KIND_MATERIAL, CLOSE_KIND_GOODS))


def get_close_status(s: Session, *, on_date: date, acc_unit_seq: int | None = None, biz_unit_seq: int | None = None) -> CloseStatus:
    """마감 상태 조회(9절): 02·03·04·06이 저장 전 검사에 부른다.

    인자: `on_date`(검사할 날짜. 그 날짜가 든 달), `acc_unit_seq` 또는 `biz_unit_seq`(사업단위가 속한 회계단위로 바꾼다).
    반환: `CloseStatus`. 오류: 회계단위를 못 찾으면 `NotFound`. 읽기만 한다.
    """
    unit = _acc_unit_of(s, acc_unit_seq, biz_unit_seq)
    ym = on_date.strftime("%Y%m")
    close = s.get(AcClose, (unit, ym))
    st = CloseStatus(acc_unit_seq=unit, yyyymm=ym, input_closed=bool(close and close.input_closed),
                     approve_closed=bool(close and close.approve_closed), super_closed=bool(close and close.super_closed))
    rows = {b.biz_kind: bool(b.is_closed) for b in s.scalars(select(AcBizClose).where(AcBizClose.acc_unit_seq == unit, AcBizClose.yyyymm == ym))}
    for k in BIZ_ORDER:
        st.biz[k] = _logistics_closed(s, unit, ym) if k == LOGISTICS else rows.get(k, False)
    return st


# 아래 종류로 `assert_open`을 부른다. 앞 넷은 업무마감(7.5절 표의 앞 행들), 뒤 셋은 회계월마감 3단계.
OPEN_KINDS = {**{k: BIZ_LABELS[k] for k in BIZ_KINDS}, "SLIP_INPUT": "전표입력 월마감", "SLIP_APPROVE": "전표승인 월마감",
              "SUPER": "회계SuperUser 월마감"}


def assert_open(s: Session, on_date: date, kind: str, *, acc_unit_seq: int | None = None, biz_unit_seq: int | None = None) -> None:
    """그 날짜가 든 달이 `kind`로 마감되었으면 `Conflict`를 던진다. 저장 전 검사 한 줄로 쓰라고 만든 도우미다.

    `kind`: `PURCHASE`(구매/외주마감)·`SALES`(영업매출마감)·`PRODUCTION`(생산실적마감)·`ACCEXP`(회계비용전표마감)·
    `SLIP_INPUT`(전표입력 월마감)·`SLIP_APPROVE`(전표승인 월마감)·`SUPER`(회계SuperUser 월마감).
    물류(수불)마감(`LOGISTICS`)은 04가 자기 `lg_close`로 검사한다(04 설계서 7.10절).
    결산전표 유형·회계SuperUser 예외(7.5절)는 전표 저장 처리(`create_auto_slip` 등)가 따로 건다. 이 함수는 예외를 두지 않는다.
    """
    if kind not in OPEN_KINDS:
        raise ValueError(f"알 수 없는 마감 종류 '{kind}'")
    st = get_close_status(s, on_date=on_date, acc_unit_seq=acc_unit_seq, biz_unit_seq=biz_unit_seq)
    closed = {"SLIP_INPUT": st.input_closed, "SLIP_APPROVE": st.approve_closed, "SUPER": st.super_closed}.get(kind, st.biz.get(kind))
    if closed:
        raise Conflict(f"{st.yyyymm[:4]}년 {st.yyyymm[4:]}월은 {OPEN_KINDS[kind]}가 끝나 처리할 수 없습니다.")


# ---------------------------------------------------------------- 거래처 잔액 조회 (구현, 7.6·9절)


@dataclass
class CustBalance:
    """계정 하나의 거래처 잔액. `balance`는 잔액방향(차 = 차변 − 대변, 대 = 대변 − 차변)이 +인 값이다."""

    acct_seq: int
    acct_code: str
    acct_name: str
    bal_side: str
    dr_sum: int
    cr_sum: int
    balance: int


def get_cust_balance(s: Session, *, cust_seq: int, as_of: date, acc_unit_seq: int | None = None, acct_seqs: list[int] | None = None,
                     pjt_seq: int | None = None) -> list[CustBalance]:
    """거래처 잔액 조회(9절): 02 프로젝트거래명세서 [여신조회]가 거래처와 기준일을 넘겨 부른다.

    인자: `cust_seq`, `as_of`(기준일, 회계일 ≤ 기준일), `acc_unit_seq`(비우면 전체 회계단위), `acct_seqs`(비우면 거래처필수 계정 =
    외상매출금·미수금·외상매입금·미지급금·선수금), `pjt_seq`(행의 프로젝트로 거른다).
    반환: 계정별 `CustBalance`(전표 행이 있는 계정만, 계정코드 순). **승인된 전표만 센다**(4.3절).
    건별 미반제·경과일수(7.6절)는 이 처리가 아니라 거래처별채권채무잔액조회 화면의 아래 시트가 계산한다.
    """
    q = (select(AcAccount, func.coalesce(func.sum(AcSlipRow.dr_amt), 0), func.coalesce(func.sum(AcSlipRow.cr_amt), 0))
         .join(AcSlipRow, AcSlipRow.acct_seq == AcAccount.acct_seq)
         .join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq)
         .where(AcSlipRow.cust_seq == cust_seq, AcSlip.is_approved == True, AcSlip.acct_date <= as_of)  # noqa: E712
         .group_by(AcAccount.acct_seq))
    if acc_unit_seq:
        q = q.where(AcSlip.acc_unit_seq == acc_unit_seq)
    if pjt_seq:
        q = q.where(AcSlipRow.pjt_seq == pjt_seq)
    q = q.where(AcAccount.acct_seq.in_(acct_seqs)) if acct_seqs else q.where(AcAccount.need_cust == True)  # noqa: E712
    out = []
    for a, dr, cr in s.execute(q.order_by(AcAccount.acct_code)):
        dr, cr = int(dr), int(cr)
        out.append(CustBalance(a.acct_seq, a.acct_code, a.acct_name, a.bal_side, dr, cr, dr - cr if a.bal_side == "D" else cr - dr))
    return out


# ---------------------------------------------------------------- 자동전표 만들기·지우기·승인 (본문은 slip_services.py)


def create_auto_slip(s: Session, req: AutoSlipRequest, *, draft: SlipDraft | None = None, preview: bool = False,
                     user_seq: int | None = None) -> AutoSlipResult:
    """자동전표 만들기 (설계서 4.4절, 9절 "자동전표 만들기", 분개 7.2절, 저장 검사 7.1절, 마감 7.5절, 승인 7.4절).

    02·03·04·06이 업무 화면의 [전표처리]와 결산 단계에서 부른다.

    인자
    - `req`: `AutoSlipRequest`(전표유형 이름, 회계단위, 회계일, 원천 종류·키, 행별 금액원천 값들과 프로젝트·호기·거래처).
    - `draft`: 전표입력(자동전표) 창에서 사람이 고친 분개. 주면 05가 `req`로 분개를 새로 만들지 않고 이것을 검사해 저장한다
      (`req`는 원천 키와 전표유형을 확인하는 데만 쓴다). 자동분개 유형의 [저장]이 이 길이다.
    - `preview`: `True`면 저장하지 않고 분개(`AutoSlipResult.draft`)만 만들어 돌려준다. 자동분개 유형의 [전표처리]가 이 길로
      창을 띄운다. 분개방법이 시스템분개인 유형도 `preview`로 미리 볼 수 있다.
    - `user_seq`: 호출 사용자. 자동승인 유형의 승인자(설계서 7.4절 "자동승인: 승인자는 저장한 사람")이고 기표자·기표부서의 기본값이다.
      결산처리(06)는 결산을 실행한 사람을 준다.

    반환: `AutoSlipResult`. 저장했으면 `slip_seq`·`slip_no`, 자동승인 유형이면 `is_approved`와 `acct_slip_no`(회계전표번호)도.
    업무 문서는 `slip_seq`·`slip_no`를 자기 테이블에 적는다(05가 `register_slip_origin`의 `on_posted`도 부른다).

    오류: `NotFound`(전표유형·회계단위), `Conflict`(전표입력 월마감·회계비용전표마감·회계SuperUser 월마감이 끝난 달,
    같은 원천 문서에 전표가 이미 있음, 사용 중지된 전표유형, 수기분개 유형), `Invalid`(7.1절 검사 또는 계정 결정 실패).
    마감 예외: 결산전표 유형(`is_close_slip`)은 전표입력 월마감·회계비용전표마감에 걸리지 않는다(7.5절). 회계SuperUser 월마감과
    원가마감(06 `co_close`, 결산전표 변경 불가)에는 걸린다.

    같은 트랜잭션에서 하는 일(부르는 쪽 세션이 커밋한다. 05는 `commit()`하지 않는다)
    1. 전표유형·회계단위·마감 확인 (실패하면 아무것도 쓰지 않는다)
    2. 자동전표계정설정(`ac_auto_slip_acct`)·자동전표환경설정(`ac_auto_slip_cfg`)으로 분개를 만든다: 차대, 금액원천, 계정결정방식
       (고정·품목자산분류 처리계정·입금구분 계정·비용항목 계정·환경설정 계정), 적요형식, 거래처원천, 코스트센터원천, 원가항목원천,
       증빙원천, 집계단위(건별·거래처별·행별). 원가항목이 프로젝트·호기인 행은 `pjt_seq`·`unit_seq`를 채우고 코스트센터를
       프로젝트 활동센터로 맞춘다(7.3절, 바꾸면 `draft.notices`에 적는다). 매출·채권 행에도 원가항목을 채운다.
    3. 저장 검사(7.1절)
    4. 채번: 전표번호 `next_no("AC_SLIP", 회계일, c=회계단위, d=전표관리단위)` → `YYYYMMDD-NNNN`, 행번호는 1부터
    5. `ac_slip`·`ac_slip_row` 저장(`origin_kind`·`origin_seq`·`close_run_seq` 포함), 합계 `dr_total`·`cr_total`
    6. 자동승인(`auto_approve`) 유형이면 같은 사용자 이름으로 승인: 회계전표번호 `next_no("AC_SLIP_APPR", 회계일, …)`, 승인자·승인일
    7. 원천 모듈의 `on_posted` 호출
    """
    from . import slip_services as ss
    from ..sy.models import SyUser
    from ..hr.models import HrEmp
    from ..da.models import DaAccUnit
    from plant_common.errors import Invalid

    t = ss.slip_type_by_name(s, req.slip_type)  # 1. 전표유형·회계단위·원천 확인
    if not t.use_yn:
        raise Conflict(f"전표유형 {t.slip_type_name}은 사용 중지되었습니다.")
    if ss.method_name(t) == "수기분개":
        raise Conflict(f"전표유형 {t.slip_type_name}은 수기분개 유형이라 자동전표로 만들 수 없습니다.")
    if s.get(DaAccUnit, req.acc_unit_seq) is None:
        raise NotFound("회계단위가 없습니다.")
    if not req.lines:
        raise Invalid("자동전표를 만들 원천 행이 없습니다.")
    dup = s.scalars(select(AcSlip).where(AcSlip.origin_kind == req.origin_kind, AcSlip.origin_seq == req.origin_seq)).first()
    if dup is not None:
        raise Conflict(f"이 원천 문서에는 전표 {dup.slip_no}가 이미 있습니다. 다시 만들려면 먼저 그 전표를 지우십시오.")
    slip_unit = req.slip_unit_seq or ss.default_slip_unit(s, req.acc_unit_seq)
    emp_seq, dept_seq = req.emp_seq, req.dept_seq
    u = s.get(SyUser, user_seq) if user_seq else None
    if emp_seq is None and u is not None:
        emp_seq = u.emp_seq
    if dept_seq is None and emp_seq:
        e = s.get(HrEmp, emp_seq)
        dept_seq = e.dept_seq if e else None
    base = ss.build_draft(s, req, t, slip_unit_seq=slip_unit, dept_seq=dept_seq, emp_seq=emp_seq)  # 2. 분개
    if draft is None:
        d = base
    else:  # 전표입력(자동전표) 창에서 고친 분개: 통제 체크(5.16절)를 서버가 다시 본다
        if draft.head.slip_type_seq != t.slip_type_seq:
            raise Conflict("창의 전표유형이 원천 문서의 전표유형과 다릅니다.")
        if t.ctl_no_date_change and draft.head.acct_date != req.acct_date:
            raise Conflict(f"전표유형 {t.slip_type_name}은 회계일 변경불가라 회계일을 고칠 수 없습니다.")
        if t.ctl_no_amt_change and ss.amount_signature(draft.rows) != ss.amount_signature(base.rows):
            raise Conflict(f"전표유형 {t.slip_type_name}은 계정금액 변경불가라 계정과목·차변·대변을 고칠 수 없습니다.")
        draft.head.acc_unit_seq, draft.head.origin_kind, draft.head.origin_seq = req.acc_unit_seq, req.origin_kind, req.origin_seq
        draft.head.close_run_seq = req.close_run_seq
        draft.head.slip_unit_seq = draft.head.slip_unit_seq or slip_unit
        notices: list[str] = []
        for r in draft.rows:
            r.origin_kind, r.origin_seq = req.origin_kind, req.origin_seq
            ss.normalize_row(s, r, notices)
        d = SlipDraft(head=draft.head, rows=draft.rows, notices=list(draft.notices) + notices)
    sup = ss.is_super_user(s, user_seq)  # 마감(7.5절)
    ss.ensure_open(s, t, req.acc_unit_seq, d.head.acct_date, op="write", has_cost=ss.has_cost_account(s, d.rows), super_user=sup)
    if preview:
        return AutoSlipResult(saved=False, draft=d)
    errs = ss.validate_rows(s, t, d.rows)  # 3. 저장 검사(7.1절)
    if errs:
        raise Invalid(errs.items[0].message, errs.items)
    slip = ss.write_slip(s, d.head, d.rows, t)  # 4·5. 채번·저장
    if t.auto_approve:  # 6. 자동승인: 승인자는 저장한 사람(7.4절)
        ss.approve(s, slip, t, user_seq=user_seq, approve_date=None, by_appr=False, super_user=sup)
    h = SLIP_ORIGINS.get(req.origin_kind)  # 7. 원천 알림
    if h is not None and h.on_posted is not None:
        h.on_posted(s, req.origin_seq, slip.slip_seq, slip.slip_no)
    return AutoSlipResult(saved=True, draft=d, slip_seq=slip.slip_seq, slip_no=slip.slip_no, is_approved=bool(slip.is_approved),
                          acct_slip_no=slip.acct_slip_no)


def delete_auto_slip(s: Session, slip_seq: int, *, origin_kind: str | None = None, origin_seq: int | None = None,
                     notify_origin: bool = False, user_seq: int | None = None) -> SlipDeleteResult:
    """자동전표 지우기 (설계서 4.4절, 9절 "자동전표 지우기").

    "전표에서 삭제불가" 유형의 원천 화면 [전표취소](02·04), 06의 결산처리취소가 부른다. 전표입력의 [삭제]도 같은 처리를 쓴다
    (그때는 `notify_origin=True`).

    인자
    - `slip_seq`: 지울 전표.
    - `origin_kind`, `origin_seq`: 부르는 쪽 원천 문서. 주면 전표의 `origin_kind`·`origin_seq`와 같은지 확인한다(다르면 `ok=False`).
    - `notify_origin`: `True`면 05가 지운 뒤 원천의 `on_deleted`(`register_slip_origin`)를 불러 원천의 `slip_seq`를 비우게 한다
      (삭제 가능 유형 구매매입정산처리·외주정산처리. 실패하면 전표 삭제도 되돌리므로 `Conflict`를 던진다).
      원천 화면이 직접 부를 때는 `False`로 두고 자기 문서의 `slip_seq`·`slip_no`를 스스로 비운다.
    - `user_seq`: 호출 사용자(변경 이력용).

    반환: `SlipDeleteResult`. 업무 규칙으로 못 지우는 경우는 예외가 아니라 `ok=False`와 `reason`이다(설계서 "성공·실패와 사유"):
    승인됨(먼저 승인취소), 결재 중(결재연동 유형), 마감됨(전표입력 월마감·회계SuperUser 월마감; 결산전표 유형은 회계비용전표마감·
    전표입력 월마감 예외), 원천 문서가 다름, 원가마감된 결산 전표.
    오류: `NotFound`(전표 없음), `Conflict`(`notify_origin`의 통지 실패).
    같은 트랜잭션: `ac_slip_row` → `ac_slip` 삭제(변경 이력은 모델 훅이 남긴다), 통지.
    """
    from . import slip_services as ss
    from plant_common.errors import AppError

    slip = s.get(AcSlip, slip_seq)
    if slip is None:
        raise NotFound("전표가 없습니다.")
    if (origin_kind is not None or origin_seq is not None) and (slip.origin_kind, slip.origin_seq) != (origin_kind, origin_seq):
        return SlipDeleteResult(False, "원천 문서가 다른 전표입니다.", slip.slip_no)
    t = ss.slip_type_of(s, slip)
    if notify_origin and t is not None and t.ctl_no_delete:
        # 05 쪽에서 온 삭제(`notify_origin=True`)는 "전표에서 삭제불가" 유형을 지우지 못한다(4.4절). 화면(`slip_screen.delete`)이
        # 먼저 막지만, 이 함수를 직접 부르는 길이 새로 생겨도 통제가 빠지지 않게 여기서도 본다.
        return SlipDeleteResult(False, "전표에서 삭제불가 유형입니다. 원천 화면에서 전표취소하십시오.", slip.slip_no)
    reason = ss.delete_reason(s, slip, t, super_user=ss.is_super_user(s, user_seq))
    if reason:
        return SlipDeleteResult(False, reason, slip.slip_no)
    no, okind, oseq = slip.slip_no, slip.origin_kind, slip.origin_seq
    ss.remove_slip(s, slip)
    if notify_origin:
        try:
            ok = notify_origin_deleted(s, okind, oseq, slip_seq)
        except AppError as e:
            raise Conflict(f"원천 문서에 전표 삭제를 알리지 못해 지우지 않았습니다: {e.message}") from e
        if not ok:
            raise Conflict("원천 문서가 전표 번호를 비우지 못해 전표를 지우지 않았습니다.")
    return SlipDeleteResult(True, None, no)


def approve_slip(s: Session, slip_seq: int, *, user_seq: int, approve_date: date | None = None, by_appr: bool = False) -> ApproveResult:
    """전표 승인 (설계서 3.5절 "결산처리 화면이 저장 뒤 같은 사용자 이름으로 승인", 5.18절, 7.4절).

    06 결산처리가 자동승인을 끈 결산 전표를 저장한 뒤 부르고, 전표승인 화면·전표입력 [승인처리]·결재 완료 통지(`by_appr=True`)가
    같은 처리를 쓴다. 9절 표에는 따로 없으나 06이 기대는 처리라 계약에 둔다.

    인자: `slip_seq`, `user_seq`(승인자. 결재 완료면 실제 처리자(대결이면 대결자)의 사용자), `approve_date`(승인일. 비우면 오늘.
    회계전표번호는 이 값과 상관없이 **회계일**로 매긴다 — 5.18절 규칙 ②), `by_appr`(결재 완료 통지로 승인하는가. 결재연동 유형은
    이 값이 참이어야만 승인된다).
    반환: `ApproveResult`(회계전표번호 `acct_slip_no`, 승인일시).
    오류: `NotFound`; `Conflict`(이미 승인됨, 결재연동 유형을 `by_appr=False`로 승인, 결재 중, 전표승인 월마감·회계SuperUser 월마감이
    끝난 달 — 결산전표 유형은 전표승인 월마감 예외, 원가마감); `Invalid`(저장 검사 7.1절, `by_appr`면 승인 검사 7.4절: 계정과목 사용중지·거래처
    거래중지).
    같은 트랜잭션: 회계전표번호 `next_no("AC_SLIP_APPR", 회계일, c, d)`, `is_approved`·`approved_by`·`approved_at`·`acct_slip_no`.
    """
    from . import slip_services as ss

    slip = s.get(AcSlip, slip_seq)
    if slip is None:
        raise NotFound("전표가 없습니다.")
    ss.approve(s, slip, ss.slip_type_of(s, slip), user_seq=user_seq, approve_date=approve_date, by_appr=by_appr)
    return ApproveResult(acct_slip_no=slip.acct_slip_no or "", approved_at=slip.approved_at)


def cancel_slip_approval(s: Session, slip_seq: int, *, user_seq: int) -> None:
    """전표 승인취소 (설계서 4.3절, 5.18절 규칙 ③, 7.4절 "승인취소").

    06 결산처리취소와 전표승인 화면이 부른다. 회계전표번호는 비우고 **번호를 다시 쓰지 않는다**(채번 일련번호는 줄이지 않는다).
    오류: `NotFound`; `Conflict`(승인되지 않은 전표, 결재로 승인된 전표 — 고치려면 반대 전표, 전표승인 월마감·회계SuperUser 월마감,
    업무마감(회계비용전표)이 끝난 달의 비용구분 계정 전표 — 결산전표 유형 예외, 원가마감된 결산 전표).
    같은 트랜잭션: `is_approved`·`approved_by`·`approved_at`·`acct_slip_no`를 비운다.
    """
    from . import slip_services as ss

    slip = s.get(AcSlip, slip_seq)
    if slip is None:
        raise NotFound("전표가 없습니다.")
    ss.cancel_approval(s, slip, ss.slip_type_of(s, slip), user_seq=user_seq)
