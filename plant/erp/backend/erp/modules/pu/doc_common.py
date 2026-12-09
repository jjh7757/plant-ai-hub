"""구매 문서가 같이 쓰는 계산과 도우미 (ERP 03 7.3 금액 계산, 5.5절 예산과목 기본값).

화면 파일(`screens/`)과 처리(`req_services.py`·`appro_services.py`)가 함께 쓴다. 테이블에 쓰지 않는 순수 계산이 대부분이다.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.settings import env_value

Q4 = Decimal("0.0001")
ZERO = Decimal(0)
KRW_MODES = ("절사", "반올림", "올림")


def dec(v: Any) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v if v is not None else 0))


def q4(v: Any) -> Decimal:
    """소수 4자리로 반올림(7.3절 "소수 4자리 반올림")."""
    return dec(v).quantize(Q4, rounding=ROUND_HALF_UP)


def krw_mode(s: Session) -> str:
    """환경설정 `PU_KRW_ROUND`(절사·반올림·올림). 모르는 값은 절사."""
    v = env_value("PU_KRW_ROUND", "절사", session=s)
    return v if v in KRW_MODES else "절사"


def to_krw(v: Any, mode: str) -> int:
    """원화 금액(정수). 절사 = 0 쪽으로 버림, 올림 = 0에서 먼 쪽으로 올림, 반올림 = 사사오입(7.3절)."""
    d = dec(v)
    if mode == "반올림":
        return int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if mode == "올림":
        return int(d.quantize(Decimal(1), rounding=ROUND_CEILING if d >= 0 else ROUND_FLOOR))
    return int(d.quantize(Decimal(1), rounding=ROUND_DOWN))


def calc_row(*, qty: Any, price: Any, ex_rate: Any, vat_rate: Any, is_vat_incl: bool, mode: str) -> dict:
    """명세 행의 금액·부가세·원화 금액 (7.3절).

    - 금액 = 수량 × 단가(소수 4자리 반올림).
    - 부가세포함이 꺼져 있으면 부가세 = 금액 × 부가세율 ÷ 100, 켜져 있으면 입력 금액(수량 × 단가)이 부가세를 품은 값이라
      금액 = 입력 금액 × 100 ÷ (100 + 부가세율), 부가세 = 입력 금액 − 금액.
    - 원화 금액 = 외화 금액 × 환율을 `PU_KRW_ROUND`로 원 미만 처리. 원화 부가세도 같다.
    반환: `amt`, `vat_amt`, `tot_amt`, `krw_amt`, `krw_vat`.
    """
    gross = q4(dec(qty) * dec(price))
    rate = dec(vat_rate)
    if is_vat_incl:
        amt = q4(gross * 100 / (100 + rate))
        vat = q4(gross - amt)
    else:
        amt = gross
        vat = q4(amt * rate / 100)
    ex = dec(ex_rate) if ex_rate not in (None, "") else Decimal(1)
    return {"amt": amt, "vat_amt": vat, "tot_amt": q4(amt + vat),
            "krw_amt": to_krw(amt * ex, mode), "krw_vat": to_krw(vat * ex, mode)}


def head_sums(rows: Iterable[Any]) -> dict:
    """머리의 금액정보 = 행 합계(7.3절). `rows`는 행 객체나 dict. 원화금액총계 = 원화금액계 + 원화부가세계."""
    amt = vat = tot = ZERO
    kamt = kvat = 0
    for r in rows:
        g = (lambda k: r.get(k)) if isinstance(r, dict) else (lambda k: getattr(r, k, None))
        amt += dec(g("amt"))
        vat += dec(g("vat_amt"))
        tot += dec(g("tot_amt"))
        kamt += int(g("krw_amt") or 0)
        kvat += int(g("krw_vat") or 0)
    return {"amt_sum": q4(amt), "vat_sum": q4(vat), "tot_sum": q4(tot),
            "krw_amt_sum": kamt, "krw_vat_sum": kvat, "krw_tot_sum": kamt + kvat}


def default_budget_acct(s: Session, key: str = "PU_BUDGET_ACCT_PU") -> int | None:
    """환경설정의 예산과목 기본값(이름)을 2레벨 예산과목 키로 바꾼다. 없으면 `None`(5.5절 "비어 있으면 기본값")."""
    from ..pj.models import PjBudgetAcct

    name = env_value(key, None, session=s)
    if not name:
        return None
    a = s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == name, PjBudgetAcct.acct_level == 2)
                  .order_by(PjBudgetAcct.budget_acct_seq)).first()
    return a.budget_acct_seq if a else None


def fmt_dec(v: Any) -> str:
    """Decimal을 뒤 0 없는 문자열로(결재 본문·응답용)."""
    s = format(dec(v), "f")
    return s.rstrip("0").rstrip(".") if "." in s else s
