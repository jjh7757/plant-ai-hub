"""프로젝트 모듈이 다른 모듈에 주는 처리 (ERP 02 9절 "같은 ERP 안의 모듈 사이 처리", 제공 = 02인 행 전부).

| 처리 | 부르는 쪽 | 함수 | 설계서 | 지금 구현 |
|---|---|---|---|---|
| 재료자원 진행수량 갱신 | 03·04 | `refresh_bom_progress` (+ 03·04가 `register_bom_progress_source`로 등록하는 조회) | 9절, S33 규칙 5, 4.4절 | 예 |
| 출고 단가 되쓰기 | 06 | `write_back_out_price` | 9절, 6.9절 | 예 |
| 실행예산 확정 금액 조회 | 03·06 | `confirmed_budget_amounts` | 9절, S27 규칙 6 | 예 |
| 프로젝트·호기 유효성 검사 | 03·04·05 | `validate_project_ref` (+ `has_project_access`, `is_period_closed`) | 9절, 3.8절, 4.2절, 8.3절, 7.10절 | 예 |

본문이 서너 줄이거나 단순 조회라 이번 단계에서 함께 만들었다. 만들지 않은 처리는 `PENDING`에 이름을 적고
`raise NotImplementedError("처리 이름 — 다음 단계에서 구현")`으로 둔다. 다음 단계가 끝나면 `PENDING`은 비어야 한다(지금 비어 있다).

다른 02~06 모듈을 import하지 않는다. 03·04의 "재료자원 진행수량 조회 처리"는 두 모듈이 자기 `codehelps/`·`jobs/` 같은 자동 불러오기
폴더의 파일에서 `register_bom_progress_source(fn)`으로 등록한다(NEEDS.md 참고).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.web.principal import Principal

from .models import PjAuth, PjBom, PjBudget, PjBudgetRow, PjClose, PjMatOutRow, PjProject, PjSuperAuth, PjUnit

PENDING: list[str] = []


# ---------------------------------------------------------------- 키

def new_pjt_seq(s: Session) -> int:
    """프로젝트 키 `pjt_seq`를 하나 만든다. (`pjt_seq`, `rev`)가 복합 키라 자동 증가를 못 쓴다(models 설명)."""
    return int(s.scalar(select(func.max(PjProject.pjt_seq))) or 0) + 1


def current_project(s: Session, pjt_seq: int) -> PjProject | None:
    """현재 차수(`is_current = 1`)의 프로젝트 한 줄."""
    return s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).first()  # noqa: E712


def pjt_no_of(s: Session, pjt_seq: int) -> str | None:
    """`da.services.register_pjt_no_resolver`에 등록하는 처리. 품목 화면·IF-MES-01에 프로젝트번호를 보인다."""
    p = current_project(s, pjt_seq)
    return p.pjt_no if p else None


# ---------------------------------------------------------------- 재료자원 진행수량 갱신 (03·04가 부른다)

BOM_PROGRESS_SOURCES: list[Callable[[Session, int, int], Decimal]] = []


def register_bom_progress_source(fn: Callable[[Session, int, int], Decimal]) -> None:
    """03·04가 "재료자원 진행수량 조회 처리"를 등록한다.

    `fn(s, pjt_seq, serl) -> Decimal`: 그 재료자원 행(`from_kind = 'PJBOM'`, `from_seq = pjt_seq`, `from_serl = serl`)을
    원천으로 한 요청 단계 수량의 합에서 중단된 행의 미진행 잔량을 뺀 값(03 7.1절, 04 7.2절). 호기별 값은 이 단계에서 쓰지 않는다.

    같은 함수를 두 번 등록해도 한 번만 건다(모듈을 다시 불러오거나 시험이 등록 목록을 되돌릴 때 진행수량이 두 번 세지지 않게 한다).
    구매요청과 외주계약요청은 03 `pu.services.bom_progress_total` 하나가 합쳐 주므로 03은 이 함수 하나만 등록한다.
    """
    if fn not in BOM_PROGRESS_SOURCES:
        BOM_PROGRESS_SOURCES.append(fn)


def refresh_bom_progress(s: Session, pjt_seq: int, serl: int) -> PjBom:
    """재료자원 진행수량 갱신 처리 (02 9절, S33 규칙 5, 4.4절).

    인자: `pjt_seq` int 프로젝트, `serl` int `pj_bom.serl`.
    반환: 갱신한 `PjBom` 행. `progress_qty` = 등록된 조회 처리의 합, `progress_cd`(1019) = 0 이하면 `미진행`,
    총소요량에 이르면 `완료`, 그 사이면 `진행중`.
    오류: 행이 없으면 `NotFound`.
    같은 트랜잭션: 부르는 쪽(03 구매요청·외주계약요청, 04 생산의뢰)의 트랜잭션 안에서 부른다. 커밋하지 않는다.
    등록된 조회 처리가 없으면 진행수량 0으로 본다(03·04가 모두 등록돼야 합계가 맞다).
    """
    bom = s.get(PjBom, (pjt_seq, serl))
    if bom is None:
        raise NotFound("재료자원 행이 없습니다.")
    done = sum((Decimal(fn(s, pjt_seq, serl) or 0) for fn in BOM_PROGRESS_SOURCES), Decimal(0))
    total = Decimal(bom.total_qty or 0)
    bom.progress_qty = done
    bom.progress_cd = code("1019", "미진행" if done <= 0 else "완료" if done >= total else "진행중", session=s)
    s.flush()
    return bom


# ---------------------------------------------------------------- 출고 단가 되쓰기 (06이 부른다)

def write_back_out_price(s: Session, out_seq: int, serl: int, out_price: Decimal | None, out_amt: int | None) -> PjMatOutRow:
    """출고 단가 되쓰기 처리 (02 9절, 6.9절).

    인자: `out_seq`·`serl` 출고 행 키, `out_price` 출고단가(Decimal, 소수 4자리), `out_amt` 출고금액(원화 정수).
    둘 다 `None`이면 결산처리취소로 보고 비운다.
    반환: 쓴 `PjMatOutRow`. 평가대상(`is_valued`) 0인 행은 어떤 값이 와도 0으로 둔다(수량만 움직이는 품목).
    오류: 행이 없으면 `NotFound`. 한쪽만 `None`이면 `Invalid`.
    같은 트랜잭션: 06의 결산 단가계산·결산처리취소 트랜잭션 안에서 부른다. 마감 검사는 하지 않는다(06이 결산 단계로 지킨다).
    """
    row = s.get(PjMatOutRow, (out_seq, serl))
    if row is None:
        raise NotFound("출고 행이 없습니다.")
    if (out_price is None) != (out_amt is None):
        raise Invalid("출고단가와 출고금액은 함께 주거나 함께 비워야 합니다.")
    if not row.is_valued:
        row.out_price, row.out_amt = Decimal(0), 0
    else:
        row.out_price = None if out_price is None else Decimal(out_price)
        row.out_amt = None if out_amt is None else int(out_amt)
    s.flush()
    return row


# ---------------------------------------------------------------- 실행예산 확정 금액 조회 (03·06이 부른다)

def confirmed_budget_amounts(s: Session, pjt_seq: int) -> dict | None:
    """실행예산 확정 금액 조회 (02 9절, S27 규칙 6).

    인자: `pjt_seq` int.
    반환: 확정된 최종 차수(확정된 차수 중 `rev`가 가장 큰 것)의 `{"budget_seq", "rev", "budget_no", "total_amt",
    "rows": {budget_acct_seq: 예산신청금액(원화 정수)}}`. 확정된 차수가 없으면 `None`.
    새 차수가 확정되기 전까지는 앞 확정 차수를 돌려준다(S27 규칙 5).
    """
    b = s.scalars(select(PjBudget).where(PjBudget.pjt_seq == pjt_seq, PjBudget.is_confirmed == True)  # noqa: E712
                  .order_by(PjBudget.rev.desc())).first()
    if b is None:
        return None
    rows = {r.budget_acct_seq: int(r.req_amt or 0)
            for r in s.scalars(select(PjBudgetRow).where(PjBudgetRow.budget_seq == b.budget_seq))}
    return {"budget_seq": b.budget_seq, "rev": b.rev, "budget_no": b.budget_no, "total_amt": int(b.total_amt or 0), "rows": rows}


# ---------------------------------------------------------------- 프로젝트·호기 유효성 검사 (03·04·05가 부른다)

def accessible_pjt_seqs(s: Session, user: Principal) -> set[int] | None:
    """프로젝트 데이터 권한(8.3절). 모든 프로젝트를 볼 수 있으면 `None`, 아니면 볼 수 있는 `pjt_seq`의 집합."""
    if user.is_admin or (user.emp_seq and s.get(PjSuperAuth, user.emp_seq) is not None):
        return None
    if not user.emp_seq:
        return set()
    return set(s.scalars(select(PjAuth.pjt_seq).where(PjAuth.emp_seq == user.emp_seq)))


def has_project_access(s: Session, pjt_seq: int, user: Principal) -> bool:
    ok = accessible_pjt_seqs(s, user)
    return ok is None or pjt_seq in ok


def assert_projects_access(s: Session, user: Principal | None, pjt_seqs) -> None:
    """문서가 걸린 프로젝트 전부에 권한이 있어야 한다(8.3절). 하나라도 없으면 `Forbidden`. `user`가 `None`이면(연동 계정) 보지 않는다.

    문서를 고치거나 지우는 쪽은 새 값이 아니라 **문서에 이미 있는 행**의 프로젝트로 부른다.
    """
    if user is None:
        return
    ok = accessible_pjt_seqs(s, user)
    if ok is None:
        return
    bad = sorted({x for x in pjt_seqs if x is not None and x not in ok})
    if bad:
        p = current_project(s, bad[0])
        raise Forbidden(f"프로젝트 {p.pjt_no if p else bad[0]}에 대한 권한이 없습니다.")


def stopped_item_message(s: Session, item_seq: int | None) -> str | None:
    """중지된 품목이면 거절 문구(없으면 `None`). 코드도움에서만 거르면 API 호출이 우회하므로 새 행·품목이 바뀐 행은 서버도 본다."""
    from ..da.models import DaItem

    it = s.get(DaItem, item_seq) if item_seq else None
    if it is not None and code_name(it.item_status) == "중지":
        return f"중지된 품목입니다({it.item_no}). 새로 쓸 수 없습니다."
    return None


def is_period_closed(s: Session, biz_unit_seq: int | None, ref: date | str, *, mh: bool = False) -> bool:
    """사업단위 × 연월의 프로젝트마감(`mh=True`면 공수마감)이 켜져 있는가(3.8절). `ref`는 날짜 또는 `YYYYMM`."""
    ym = ref if isinstance(ref, str) else ref.strftime("%Y%m")
    row = s.scalars(select(PjClose).where(PjClose.biz_unit_seq == biz_unit_seq, PjClose.close_ym == ym)).first()
    return bool(row and (row.is_mh_closed if mh else row.is_closed))


def validate_project_ref(s: Session, pjt_seq: int, *, unit_seq: int | None = None, user: Principal | None = None,
                         ref_date: date | datetime | None = None, new_input: bool = True, allow_done: bool = False,
                         check_close: bool = False) -> PjProject:
    """프로젝트·호기 유효성 검사 (02 9절, 3.8·4.2·7.10·8.3절).

    인자:
    - `pjt_seq` int: 검사할 프로젝트. 현재 차수 행으로 본다.
    - `unit_seq` int | None: 행의 호기. 주면 그 프로젝트의 호기인지 본다(7.10절).
    - `user` Principal | None: 데이터 권한(8.3절)을 볼 사람. `None`이면 연동 계정처럼 권한을 보지 않는다.
    - `ref_date` date | None, `check_close` bool: 켜면 그 날짜의 달이 프로젝트마감이면 거절한다(실적 문서만. 요청·품의·발주는 켜지 않는다).
    - `new_input` bool: 참이면 새 문서·새 행(`확정`만 허용). 거짓이면 이미 진행 중인 문서의 다음 단계라 완료·중단도 허용한다(4.2절).
    - `allow_done` bool: 참이면 `new_input`이어도 완료·중단 프로젝트를 허용한다(05 서비스접수 A/S 예외).
    반환: 현재 차수의 `PjProject`.
    오류: 프로젝트가 없으면 `NotFound`, 확정 전이거나 완료·중단이거나 마감이면 `Conflict`, 호기가 다른 프로젝트 것이면 `Invalid`,
    권한이 없으면 `Forbidden`. 문구는 한국어 문장이다.
    같은 트랜잭션: 읽기만 한다.
    """
    p = current_project(s, pjt_seq)
    if p is None:
        raise NotFound("프로젝트가 없습니다.")
    st = code_name(p.status_cd)
    if st == "작성" or not p.is_confirmed:
        raise Conflict(f"확정되지 않은 프로젝트입니다({p.pjt_no}). 프로젝트확정처리를 먼저 하십시오.")
    if st in ("완료", "중단") and new_input and not allow_done:
        raise Conflict(f"{st}된 프로젝트입니다({p.pjt_no}). 새 문서에는 쓸 수 없습니다.")
    if unit_seq is not None:
        u = s.get(PjUnit, unit_seq)
        if u is None or u.pjt_seq != pjt_seq:
            raise Invalid(f"호기가 프로젝트 {p.pjt_no}의 호기가 아닙니다.")
    if user is not None and not has_project_access(s, pjt_seq, user):
        raise Forbidden(f"프로젝트 {p.pjt_no}에 대한 권한이 없습니다.")
    if check_close and ref_date is not None and is_period_closed(s, p.biz_unit_seq, ref_date):
        ym = ref_date.strftime("%Y-%m")
        raise Conflict(f"{ym}은 프로젝트마감된 달입니다. 그 달 날짜로는 입력·수정·삭제할 수 없습니다.")
    return p
