"""원가기본설정 화면 묶음(COS-001: 5.1~5.8절)이 함께 쓰는 처리와 상수.

- 환경설정(원가)·원가계산체계는 `co_env`(6.1절)에 둔다. 키 이름과 값의 형식은 `seed/s630_co_base.py`가 정했고 여기서 바꾸지 않는다.
  콤보의 선택지(`ENV_CHOICES`)는 설계서가 값 이름을 정한 것(3.1·3.2절)만 그대로 쓰고, 선택지를 적지 않은 콤보는 [자체]로 정했다(구현 보고).
- 06이 다른 모듈의 테이블을 읽는 곳(`ac_account`의 이름, 02 프로젝트·호기)은 읽기만 한다.
- 이 파일은 `co/services.py`의 기존 함수를 고치지 않고 불러 쓰기만 한다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code_name
from plant_common.errors import Conflict

from ...db import Base
from ..ac.models import AcAccount
from ..da.models import DaBizUnit
from . import services
from .models import CoAcctScope, CoAllocBasisValue, CoCloseRun, CoCostCenter, CoEnv, CoProfitStruct, CoProfitStructRow

# ------------------------------------------------------------------ 환경설정(원가)·원가계산체계 (5.1·5.2절)

ENV_GROUP = "환경설정"
SYSTEM_GROUP = "원가계산체계"

EVAL_METHODS = ["월총평균법", "이동평균법", "선입선출법", "개별법(Lot)", "프로젝트개별법"]  # 3.2절

# 콤보 키 → 선택지. 3.2절이 적은 것은 그대로, 3.1절이 값만 적은 것은 [자체]로 정했다.
ENV_CHOICES: dict[str, list[str]] = {
    "AUTO_BASIS": [],  # 배부기준 이름 — 자동 계산 + 프로젝트배부사용 기준(DB에서 읽는다, `auto_basis_names`)
    "ETC_OUT_PRICE": ["전월재고단가", "당월재고단가"],  # [자체]
    "ETC_SLIP_GROUP": ["부서", "프로젝트"],  # [자체]
    "CC_NAME_BASIS": ["프로젝트번호", "프로젝트명"],  # 3.1절 자체 1 (02 교재 "프로젝트명/프로젝트번호 중 선택")
    "UNIT_ALLOC_DEFAULT": ["균등", "계약금액비율", "직접원가비율", "공수비율"],  # 8012 호기배부기준. 지정비율은 프로젝트마다 넣는 값이라 기본기준이 못 된다 [자체]
    "MAT_UNIT": ["회계단위", "사업부문"],  # 3.2절
    "GOODS_UNIT": ["회계단위", "사업부문"],
    "PROD_UNIT": ["회계단위", "생산사업장"],
    "PJT_COST_UNIT": ["회계단위"],
    "SGA_COST_UNIT": ["", "회계단위", "사업부문"],  # 총원가(2차). 비워 둘 수 있다 [자체]
    "MAT_EVAL_METHOD": EVAL_METHODS,
    "GOODS_EVAL_METHOD": EVAL_METHODS,
    "PROD_EVAL_METHOD": ["월총평균법"],  # 고정
}

# 원가계산체계 머리 항목 이름 → env_key (5.2절)
SYSTEM_FIELDS = {
    "mat_unit": "MAT_UNIT", "goods_unit": "GOODS_UNIT", "prod_unit": "PROD_UNIT", "pjt_cost_unit": "PJT_COST_UNIT",
    "sga_cost_unit": "SGA_COST_UNIT", "goods_eval_method": "GOODS_EVAL_METHOD", "mat_eval_method": "MAT_EVAL_METHOD",
    "prod_eval_method": "PROD_EVAL_METHOD",
}
EVAL_KEYS = ("MAT_EVAL_METHOD", "GOODS_EVAL_METHOD", "PROD_EVAL_METHOD")


def get_env(s: Session, company_seq: int, key: str) -> CoEnv | None:
    return s.get(CoEnv, (company_seq, key))


def auto_basis_names(s: Session) -> list[str]:
    """배부기준자동생성사용의 선택지: 자동 계산이면서 프로젝트배부사용인 기준(3.1절 9번)."""
    from .models import CoAllocBasis

    return [b for (b,) in s.execute(select(CoAllocBasis.basis_name).where(CoAllocBasis.is_auto == True, CoAllocBasis.use_pjt == True)  # noqa: E712
                                     .order_by(CoAllocBasis.sort_no))]


def env_choices(s: Session, key: str) -> list[str]:
    return auto_basis_names(s) if key == "AUTO_BASIS" else list(ENV_CHOICES.get(key, []))


def restart_ym(s: Session) -> str:
    row = s.scalars(select(CoEnv).where(CoEnv.env_key == "COST_RESTART_YM")).first()
    return (row.env_value if row and row.env_value else "000000")


def latest_run_ym(s: Session) -> str | None:
    """원가 재시작월 이후에 있는 결산 실행 가운데 가장 늦은 원가연월."""
    return s.scalar(select(func.max(CoCloseRun.yyyymm)).where(CoCloseRun.yyyymm >= restart_ym(s)))


def eval_locked(s: Session) -> bool:
    """5.2절 규칙: 결산 실행이 한 번이라도 있으면 평가법을 바꿀 수 없다. 바꾸려면 원가 재시작월을 새로 정한다.
    그래서 '있다'는 원가 재시작월 이후의 실행이다(재시작월을 마지막 실행 뒤로 옮기면 풀린다)."""
    return latest_run_ym(s) is not None


def account_names(s: Session) -> list[str]:
    return [n for (n,) in s.execute(select(AcAccount.acct_name).where(AcAccount.use_yn == True).order_by(AcAccount.acct_code))]  # noqa: E712


def normalize_env(s: Session, row: CoEnv, raw: Any) -> str:
    """환경설정값 한 칸의 형식 검사(6.1절 `value_type`: 체크·숫자·콤보·계정). 틀리면 `ValueError`(문구는 화면 오류가 된다)."""
    v = "" if raw is None else str(raw).strip()
    t = row.value_type
    if t == "체크":
        if v.lower() in ("1", "true", "y", "yes"):
            return "1"
        if v.lower() in ("0", "false", "n", "no", ""):
            return "0"
        raise ValueError("체크 값은 1 또는 0입니다.")
    if t == "숫자":
        if row.env_key == "COST_RESTART_YM":
            if len(v) != 6 or not v.isdigit() or not 1 <= int(v[4:]) <= 12:
                raise ValueError("원가 재시작월은 YYYYMM 형식입니다.")
            return v
        if not v.isdigit():
            raise ValueError("숫자(0 이상의 정수)를 넣으십시오.")
        if row.env_key == "ALLOC_DECIMAL" and not 0 <= int(v) <= 5:
            raise ValueError("배부 비율 소수 자리는 0~5입니다(배부 비율 칸이 소수 5자리).")
        return str(int(v))
    if t == "콤보":
        choices = env_choices(s, row.env_key)
        if choices and v not in choices:
            raise ValueError(f"고를 수 없는 값입니다: {v}. ({', '.join(c for c in choices if c)})")
        return v
    if t == "계정":
        if v not in set(account_names(s)):
            raise ValueError(f"사용 중인 계정과목이 아닙니다: {v}")
        return v
    return v


def check_env_change(s: Session, row: CoEnv, new: str) -> None:
    """저장 때 값이 바뀌는 항목의 업무 규칙. 위반은 `Conflict`/`Invalid`."""
    if row.env_key in EVAL_KEYS and eval_locked(s):
        raise Conflict(f"결산 실행이 있어 {row.env_name}을(를) 바꿀 수 없습니다. 바꾸려면 원가 재시작월을 마지막 결산 뒤로 새로 정하십시오.")
    if row.env_key == "COST_RESTART_YM":
        last = latest_run_ym(s)
        if last is not None and new <= last:
            raise Conflict(f"결산 실행이 {last}까지 있어 원가 재시작월을 {last} 뒤로만 옮길 수 있습니다.")


# ------------------------------------------------------------------ 코스트센터 (5.3절)

SOURCE_KINDS = ("부서", "WorkCenter", "프로젝트")  # 이 유형은 원천이 이름·사업단위·책임부서를 정한다

_CC_REF_COLUMNS = ("cc_seq", "from_cc_seq", "to_cc_seq", "counter_cc_seq", "src_cc_seq")


def acc_unit_of_biz_unit(s: Session, biz_unit_seq: int | None) -> int | None:
    bu = s.get(DaBizUnit, biz_unit_seq) if biz_unit_seq else None
    return bu.acc_unit_seq if bu else None


def cost_center_in_use(s: Session, cc_seq: int) -> bool:
    """전표 행·원가 집계·배부방법·배부기준값 어디에든 쓰였는가(5.3절 규칙 ②). `services._is_used`(전표 행·원가 집계)에 배부 쪽을 더했다."""
    if services._is_used(s, cc_seq):
        return True
    for t in Base.metadata.tables.values():
        if not t.name.startswith("co_") or t.name == "co_cost_center":
            continue
        for col in _CC_REF_COLUMNS:
            if col in t.c and s.scalar(select(func.count()).select_from(t).where(t.c[col] == cc_seq)):
                return True
    return False


def next_cc_code(s: Session) -> str:
    """코스트센터코드를 비워 새 행을 저장하면 `CC00001` 꼴로 붙인다."""
    n = 0
    for (c,) in s.execute(select(CoCostCenter.cc_code).where(CoCostCenter.cc_code.like("CC%"))):
        tail = c[2:]
        if tail.isdigit():
            n = max(n, int(tail))
    return f"CC{n + 1:05d}"


# ------------------------------------------------------------------ 원가계정범위·원가계정 (5.4·5.5절)

COST_KINDS = ("재료비", "노무비", "경비")
FS_COST = "제조원가명세서"


def default_struct(s: Session, fs_kind: str) -> CoProfitStruct | None:
    return s.scalars(select(CoProfitStruct).where(CoProfitStruct.fs_kind == fs_kind, CoProfitStruct.is_default == True)).first()  # noqa: E712


def scope_rows(s: Session, fs_kind: str, scope_kind: str) -> list[CoAcctScope]:
    return list(s.scalars(select(CoAcctScope).where(CoAcctScope.fs_kind == fs_kind, CoAcctScope.scope_kind == scope_kind)
                          .order_by(CoAcctScope.scope_seq)))


def accounts_under(s: Session, struct_seq: int, row_seq: int) -> list[CoProfitStructRow]:
    """양식 항목 아래에 매단 계정 행(5.4절 규칙: 그 항목 아래 매단 계정이 범위가 된다)."""
    return list(s.scalars(select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == struct_seq,
                                                          CoProfitStructRow.parent_row_seq == row_seq,
                                                          CoProfitStructRow.acct_seq.is_not(None)).order_by(CoProfitStructRow.sort_no)))


def cost_scope_accounts(s: Session) -> dict[int, str]:
    """원가계정범위(제조원가명세서)에 든 계정 → 원가요소 이름(재료비·노무비·경비)."""
    out: dict[int, str] = {}
    st = default_struct(s, FS_COST)
    if st is None:
        return out
    for sc in scope_rows(s, FS_COST, "재료비"):
        if sc.acct_seq:
            out[sc.acct_seq] = "재료비"
    for kind, scope_kind in (("노무비", "노무비계정"), ("경비", "경비계정")):
        for sc in scope_rows(s, FS_COST, scope_kind):
            if sc.fs_row_seq:
                for r in accounts_under(s, st.struct_seq, sc.fs_row_seq):
                    out.setdefault(r.acct_seq, kind)
    return out


def cost_acct_name(acct_name: str, cost_type: str | None) -> str:
    """3.4절 명명 규칙: 재무 계정 이름 + (비용구분). 예: `(제)급여(제조)`."""
    return f"{acct_name}({code_name(cost_type) or '제조'})"


def next_struct_row(s: Session, struct_seq: int) -> int:
    return int(s.scalar(select(func.max(CoProfitStructRow.row_seq)).where(CoProfitStructRow.struct_seq == struct_seq)) or 0) + 1


def material_parent_row(s: Session, st: CoProfitStruct) -> int | None:
    """재료비 계정을 매다는 양식 항목. 이미 매단 계정의 부모, 없으면 이름에 `재료비`가 든 합계 항목."""
    for sc in scope_rows(s, FS_COST, "재료비"):
        r = s.scalars(select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == st.struct_seq,
                                                      CoProfitStructRow.acct_seq == sc.acct_seq)).first()
        if r is not None and r.parent_row_seq:
            return r.parent_row_seq
    r = s.scalars(select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == st.struct_seq, CoProfitStructRow.item_kind == "재무제표항목",
                                                  CoProfitStructRow.item_name.contains("재료비"))).first()
    return r.row_seq if r else None


def hang_account(s: Session, st: CoProfitStruct, parent_row: int, acct: AcAccount) -> None:
    """양식(제조원가명세서) 트리에 계정 행을 매단다. 이미 어디엔가 매달려 있으면 그대로 둔다."""
    if s.scalars(select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == st.struct_seq,
                                                 CoProfitStructRow.acct_seq == acct.acct_seq)).first() is not None:
        return
    seq = next_struct_row(s, st.struct_seq)
    s.add(CoProfitStructRow(struct_seq=st.struct_seq, row_seq=seq, parent_row_seq=parent_row, item_kind="계정과목",
                            item_name=acct.acct_name, acct_seq=acct.acct_seq, sign=1, sort_no=seq))
    s.flush()


def unhang_account(s: Session, st: CoProfitStruct, parent_row: int | None, acct_seq: int) -> None:
    q = select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == st.struct_seq, CoProfitStructRow.acct_seq == acct_seq)
    if parent_row is not None:
        q = q.where(CoProfitStructRow.parent_row_seq == parent_row)
    for r in s.scalars(q):
        s.delete(r)
    s.flush()


def cost_acct_in_use(s: Session, cost_acct_seq: int, acct_seq: int) -> str | None:
    """원가계정이 쓰인 곳의 이름(없으면 None). 결산 결과·배부방법 행이 가리키거나 02 예산구조에 매달린 계정은 취소할 수 없다."""
    for t in Base.metadata.tables.values():
        if t.name.startswith("co_") and t.name != "co_cost_acct" and "cost_acct_seq" in t.c:
            if s.scalar(select(func.count()).select_from(t).where(t.c.cost_acct_seq == cost_acct_seq)):
                return t.name
    bs = Base.metadata.tables.get("pj_budget_struct")
    if bs is not None and "account_seq" in bs.c and s.scalar(select(func.count()).select_from(bs).where(bs.c.account_seq == acct_seq)):
        return "프로젝트예산구조"
    return None


# ------------------------------------------------------------------ 배부기준 (5.7·5.8절)


def basis_in_use(s: Session, basis_seq: int) -> str | None:
    for t in Base.metadata.tables.values():
        if t.name.startswith("co_") and t.name != "co_alloc_basis" and "basis_seq" in t.c:
            if s.scalar(select(func.count()).select_from(t).where(t.c.basis_seq == basis_seq)):
                return t.name
    return None


def prev_ym(yyyymm: str) -> str:
    y, m = int(yyyymm[:4]), int(yyyymm[4:])
    return f"{y - 1}12" if m == 1 else f"{y}{m - 1:02d}"


def assert_cost_open(s: Session, acc_unit_seq: int, yyyymm: str) -> None:
    """원가 마감된 달의 배부기준값은 고칠 수 없다(7.11절: 마감 뒤에는 결산에 쓰이는 입력을 바꾸지 않는다)."""
    if services.is_cost_closed(s, yyyymm=yyyymm, acc_unit_seq=acc_unit_seq):
        raise Conflict(f"{yyyymm}은 프로젝트 제조원가마감된 달입니다. 배부기준값을 입력·수정·삭제할 수 없습니다.")


def month_end(yyyymm: str) -> date:
    y, m = int(yyyymm[:4]), int(yyyymm[4:])
    nxt = date(y + (m == 12), 1 if m == 12 else m + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def basis_value_count(s: Session, acc_unit_seq: int, yyyymm: str, basis_seq: int) -> int:
    return int(s.scalar(select(func.count()).select_from(CoAllocBasisValue).where(
        CoAllocBasisValue.acc_unit_seq == acc_unit_seq, CoAllocBasisValue.yyyymm == yyyymm, CoAllocBasisValue.basis_seq == basis_seq)) or 0)
