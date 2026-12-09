"""회사기본정보 (ERP 01 5.1절) — 법인 한 줄을 고치는 머리만 있는 화면.

- 버튼: 조회, 저장. 법인은 seed로 하나 만들고 화면에서 늘리거나 지우지 않는다(테이블은 법인 키를 가진다). 삭제 요청은 거절한다.
- 머리: 법인명★, 영문법인명, 대표자★, 법인등록번호, 대표사업자(회색, 주사업장인 사업자), 기본통화★, 회기시작월★, 기본언어★, 주소, 대표전화.
- 규칙: 기본통화는 ISO 3자리 대문자, 회기시작월은 1~12. 낙관적 잠금은 머리의 `updated_at`.
"""

from __future__ import annotations

import re

from plant_common.errors import Errors, Forbidden, NotFound
from plant_common.screen import F, Head, Screen, ScreenContext, apply, check_updated_at, screen

from ..models import SyCompany
from ..org_services import main_biz_reg, user_name

HEAD = [
    F("company_seq", "법인", "int", hidden=True),
    F("company_name", "법인명", required=True, width=4),
    F("company_name_en", "영문법인명", width=4),
    F("ceo_name", "대표자", required=True),
    F("corp_reg_no", "법인등록번호"),
    F("main_biz_reg_nm", "대표사업자", readonly=True),
    F("base_currency", "기본통화", required=True),
    F("fiscal_start_month", "회기시작월", "int", required=True),
    F("base_lang", "기본언어", required=True),
    F("address", "주소", width=6),
    F("tel", "대표전화"),
    F("updated_by_nm", "최종작업자", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]


@screen("FrmWSYCompany")
class CompanyScreen(Screen):
    name = "회사기본정보"
    kind = "입력"
    buttons = ["query", "save"]
    head = Head(key=["company_seq"], fields=HEAD)

    def _head(self, ctx: ScreenContext, c: SyCompany) -> dict:
        s = ctx.session
        h = {f.name: getattr(c, f.name, None) for f in HEAD}
        main = main_biz_reg(s)
        h["main_biz_reg_nm"] = main.biz_reg_name if main else None
        h["updated_by_nm"] = user_name(s, c.updated_by)
        return h

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        c = ctx.session.get(SyCompany, ctx.user.company_seq)
        if c is None:
            return {"head": None, "sheets": {}}
        return {"head": self._head(ctx, c), "sheets": {}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        c = s.get(SyCompany, ctx.user.company_seq)
        if c is None:
            raise NotFound("법인이 없습니다. seed를 확인하십시오.")
        check_updated_at(c, head.get("updated_at"))
        errs = Errors()
        cur = (head.get("base_currency") or "").strip().upper()
        if cur and not re.fullmatch(r"[A-Z]{3}", cur):
            errs.add("head", None, "base_currency", "기본통화는 ISO 통화 코드 3자리(예: KRW)입니다.")
        month = head.get("fiscal_start_month")
        if month is not None and not 1 <= int(month) <= 12:
            errs.add("head", None, "fiscal_start_month", "회기시작월은 1~12입니다.")
        no = (head.get("corp_reg_no") or "").replace("-", "").strip()
        if no and not re.fullmatch(r"\d{13}", no):
            errs.add("head", None, "corp_reg_no", "법인등록번호는 숫자 13자리입니다.")
        errs.raise_if_any()
        head = {**head, "base_currency": cur or head.get("base_currency"), "corp_reg_no": no or None}
        apply(c, head, HEAD, is_new=False)
        s.flush()
        return {"key": {"company_seq": c.company_seq}, "message": "저장했습니다."}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        raise Forbidden("법인은 지울 수 없습니다.")

