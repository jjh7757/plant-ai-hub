"""업무별외부키생성정의등록 (ERP 01 5.32절, 3.5·7.5절) — 문서 번호 규칙을 고치는 화면.

- 행은 시스템이 정한 대상 문서(`rule_cd`)마다 하나다. 추가·삭제하지 않는다(요청에 `A`·`D`가 오면 거절). 대상 문서는 고칠 수 없다.
- 저장 때 구성정의 검사는 `plant_common.numbering.validate_pattern`(5.32절): (B)가 정확히 한 번, 쓴 (C)(D)(E)의 단위가 정해졌는지,
  고정 문자는 영문·숫자·`-`·`_`. 일련번호 자릿수는 1~9(`sy_ext_key_seq.last_serial`이 int)로 두었다.
- 이미 나간 일련번호보다 자릿수를 줄이면 다음 번호를 만들 때 막히므로(7.5절 5, "자릿수를 넘으면 오류") 그 줄임을 거절한다.
- 견본번호는 오늘 날짜와 단위의 첫 코드의 이니셜로 만든 예다(`plant_common.numbering.preview`). 이니셜이 없으면 그 사실을 보인다.
- 규칙 변경은 `sy_ext_key_rule`의 변경 이력에 자동으로 남는다(7.8절).
"""

from __future__ import annotations

import re

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, Invalid
from plant_common.numbering import preview, validate_pattern
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, apply, check_updated_at, screen

from ..config_services import initial_refs
from ..models import SyExtKeyRule, SyExtKeySeq

COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_name", "외부키생성정의명", required=True, width=180),
    F("auto_yn", "자동생성여부", "check", width=80),
    F("pattern", "구성정의", required=True, width=160),
    F("date_kind", "(A)년월일구분", "code", major="1017", required=True, width=110),
    F("serial_len", "(B)일련번호자릿수", "int", required=True, width=100),
    F("init_c", "첫번째단위(C)", "code", major="1016", width=110),
    F("init_d", "두번째단위(D)", "code", major="1016", width=110),
    F("init_e", "세번째단위(E)", "code", major="1016", width=110),
    F("rule_cd", "대상 문서", readonly=True, width=120),
    F("sample", "견본번호", readonly=True, width=200),
    F("remark", "비고", width=200),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
_DATE_LEN = {"YYYYMMDD": 8, "YYMMDD": 6, "YYYYMM": 6, "YYMM": 4, "YYYY": 4, "YY": 2, "없음": 0}


def sample_no(s, rule: SyExtKeyRule) -> str:
    """오늘 날짜와 단위의 첫 코드의 이니셜로 만든 견본번호."""
    units = {}
    for tok, kind in (("C", rule.init_c), ("D", rule.init_d), ("E", rule.init_e)):
        if kind:
            refs = initial_refs(s, kind)
            units[tok] = refs[0][0] if refs else None
    try:
        return preview(rule.rule_cd, clock.today(), units, session=s)
    except Invalid as e:
        return f"(견본 없음: {e.message})"


def _row(s, r: SyExtKeyRule) -> dict:
    d = {c.name: getattr(r, c.name, None) for c in COLS}
    d["sample"] = sample_no(s, r)
    return d


@screen("FrmWSYExtKeyRule")
class ExtKeyRuleScreen(Screen):
    name = "업무별외부키생성정의등록"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [F("rule_name", "외부키생성정의명")]
    change_log = ChangeLog(tables=["sy_ext_key_rule"], key="rule_seq")
    sheets = [Sheet(id="sheet1", label="외부키생성정의", key=["rule_seq"], columns=COLS, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = select(SyExtKeyRule).order_by(SyExtKeyRule.rule_seq)
        if (cond.get("rule_name") or "").strip():
            q = q.where(SyExtKeyRule.rule_name.contains(cond["rule_name"].strip()))
        return {"head": None, "sheets": {"sheet1": {"rows": [_row(ctx.session, r) for r in ctx.session.scalars(q)]}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("sheet1", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Conflict("업무별외부키생성정의는 시스템이 정한 대상 문서마다 한 줄이라 더하거나 지울 수 없습니다.")
            if st != "U":
                continue
            rule = s.get(SyExtKeyRule, r.get("rule_seq"))
            if rule is None:
                errs.add("sheet1", i, "rule_seq", "없는 규칙입니다. 다시 조회하십시오.")
                continue
            check_updated_at(rule, r.get("updated_at"))
            apply(rule, r, COLS, is_new=False)
            self._validate(s, rule, i, errs)
            n += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}

    def _validate(self, s, rule: SyExtKeyRule, i: int, errs: Errors) -> None:
        for m in validate_pattern(rule.pattern, defined_units={"C": rule.init_c, "D": rule.init_d, "E": rule.init_e}):
            errs.add("sheet1", i, "pattern", m)
        if len(rule.pattern or "") > 50:
            errs.add("sheet1", i, "pattern", "구성정의는 50자까지입니다.")
        if rule.serial_len is None or not 1 <= int(rule.serial_len) <= 9:
            errs.add("sheet1", i, "serial_len", "일련번호 자릿수는 1~9입니다.")
            return
        issued = s.scalar(select(func.max(SyExtKeySeq.last_serial)).where(SyExtKeySeq.rule_seq == rule.rule_seq)) or 0
        if len(str(issued)) > int(rule.serial_len):
            errs.add("sheet1", i, "serial_len", f"이미 {issued}번까지 나갔습니다. 자릿수를 {len(str(issued))}자리보다 줄일 수 없습니다.")
        # 줄기(문자열)가 `sy_ext_key_seq.stem`(50자)에 들어가야 번호를 만들 수 있다: 가장 긴 경우로 어림한다
        worst = re.sub(r"\(A\)", "x" * _DATE_LEN.get(code_name(rule.date_kind) or "없음", 8), rule.pattern or "")
        worst = re.sub(r"\([CDE]\)", "x" * 5, worst).replace("(B)", "")
        if len(worst) > 50:
            errs.add("sheet1", i, "pattern", "구성정의가 길어 채번 줄기가 50자를 넘을 수 있습니다.")
