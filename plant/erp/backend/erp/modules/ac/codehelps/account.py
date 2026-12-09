"""코드도움 `account`(계정과목)과 `register_lookup("account")` (ERP 05 5.8절, 개요 6절 등록형 확장점).

ERP 01의 품목자산분류 처리계정 열이 `help="account"`로 이미 쓴다. 행 칸 이름 약속은 `account_seq`·`account_cd`·`account_nm`이다.
사용 중지 계정과 기표불가 계정(집합계정)은 새 입력의 코드도움에 내지 않는다. `ctx`로 좁힌다.

| ctx | 뜻 |
|---|---|
| `include_unused` | 조회조건용: 사용 중지·기표불가 계정도 낸다 |
| `acct_class` | 계정대분류 이름(`자산`·`부채`·`자본`·`수익`·`비용`) |
| `cost_type` | 비용구분 이름(`제조`·`판관`) |
| `cfg_range` | `EXP_ACCT_RANGE`(비용계정) 또는 `VAT_ACCT_RANGE`(부가세계정): 자동전표환경설정의 범위에 든 계정만(5.14절). `acc_unit_seq`와 함께 |
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from erp.lookups import register_lookup

from ..models import AcAccount, AcAutoSlipCfg

register_lookup("account", AcAccount, "acct_seq", "acct_code", "acct_name")


@codehelp("account", columns=[("account_cd", "계정코드"), ("account_nm", "계정과목"), ("acct_class_nm", "계정대분류"),
                              ("cost_type_nm", "비용구분")], value="account_seq")
def account_help(h: HelpRequest) -> list[dict]:
    q = select(AcAccount).order_by(AcAccount.sort_no, AcAccount.acct_code)
    if not h.ctx.get("include_unused"):
        q = q.where(AcAccount.use_yn == True, AcAccount.is_postable == True)  # noqa: E712
    if h.ctx.get("acct_class"):
        q = q.where(AcAccount.acct_class == code("3009", h.ctx["acct_class"]))
    if h.ctx.get("cost_type"):
        q = q.where(AcAccount.cost_type == code("3001", h.ctx["cost_type"]))
    if h.ctx.get("cfg_range"):
        cfg = select(AcAutoSlipCfg.acct_seq).where(AcAutoSlipCfg.cfg_kind == h.ctx["cfg_range"])
        if h.ctx.get("acc_unit_seq"):
            cfg = cfg.where(AcAutoSlipCfg.acc_unit_seq == int(h.ctx["acc_unit_seq"]))
        q = q.where(AcAccount.acct_seq.in_(cfg))
    if h.q:
        q = q.where(or_(AcAccount.acct_code.contains(h.q), AcAccount.acct_name.contains(h.q)))
    return [{"account_seq": a.acct_seq, "account_cd": a.acct_code, "account_nm": a.acct_name,
             "acct_class_nm": code_name(a.acct_class), "cost_type_nm": code_name(a.cost_type)}
            for a in h.session.scalars(q.limit(h.limit))]
