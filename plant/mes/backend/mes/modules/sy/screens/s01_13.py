"""01-13 업무별외부키생성정의등록 (MES 01 5.13절, 3.3·7.7절) — 문서 번호 규칙을 고치는 화면.

- 행은 시스템이 정한 대상 문서(`rule_cd`)마다 하나다. 추가·삭제하지 않는다(요청에 `A`·`D`가 오면 409).
- 저장 때 구성정의를 검사한다(`admin_services.rule_problems`): (B)가 한 번 이하, (P)를 쓰는 규칙에서 (P)가 지워지지 않았는지, (A)·(C)와
  년월일구분·(C)단위의 짝, 고정 문자(영문·숫자·-·_), 줄기 길이(60자). 이미 낸 일련번호보다 자릿수를 줄이는 저장은 거절한다
  (다음 번호를 못 만들기 때문이다).
- 이미 번호를 낸 규칙의 구성정의를 바꾸면 저장은 되고 경고를 보인다. 다음 번호부터 바뀐다(`sy_ext_key_seq`는 줄기가 달라 새로 센다).
- 견본번호는 오늘 날짜, 견본 부모값, 일련번호 1, 첫 공장의 약호로 만든다. 견본 부모값은 저장된 견본번호에서 (P) 자리를 되찾는다.
- 규칙 변경은 `sy_ext_key_rule`의 변경 이력(데이터 변경 기록)에 자동으로 남는다. 계산은 `mes.core.next_no`(7.7절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors
from plant_common.screen import F, Screen, ScreenContext, Sheet, apply, check_updated_at, screen

from ..admin_services import DATE_KINDS, has_issued, infer_parent, max_issued_serial, rule_problems, rule_sample
from ..models import SyExtKeyRule
from ._common import audit_cols, fill_audit

PID = "01-13"
RULE_FIELDS = ["auto_yn", "pattern", "date_kind", "serial_len", "unit_c", "remark"]

COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_name", "외부키생성정의명", readonly=True, width=140),
    F("rule_cd", "대상 문서", readonly=True, width=120),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("auto_yn", "자동생성여부", "check", width=80),
    F("pattern", "구성정의", required=True, width=150),
    F("date_kind", "(A)년월일구분", "select", options=[{"value": d, "label": d} for d in DATE_KINDS], required=True, width=100),
    F("serial_len", "(B)일련번호자릿수", "int", required=True, width=110),
    F("unit_c", "(C)단위(공장)", "select", options=[{"value": "공장", "label": "공장"}], width=90),
    F("parent_desc", "(P) 뜻", readonly=True, width=160),
    F("sample", "견본번호", readonly=True, width=170),
    F("remark", "비고", width=160),
    *audit_cols(),
]


@screen(PID)
class ExtKeyRuleScreen(Screen):
    module = "sy"
    name = "업무별외부키생성정의등록"
    kind = "입력"
    buttons = ["query", "save"]  # 행은 시스템이 정한 대로 하나씩이라 신규·행삭제·삭제가 없다
    sheets = [Sheet(id="rule", label="외부키생성정의", key=["rule_seq"], columns=COLS, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rules = list(s.scalars(select(SyExtKeyRule).order_by(SyExtKeyRule.rule_seq)))
        rows = []
        for r in rules:
            d = {c.name: getattr(r, c.name, None) for c in COLS if c.name not in ("updated_by_nm", "sample")}
            d["sample"] = rule_sample(s, r)
            rows.append(d)
        return {"head": None, "sheets": {"rule": {"rows": fill_audit(s, rows, rules)}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        n = 0
        warns: list[str] = []
        for i, r in enumerate(sheets.get("rule", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Conflict("업무별외부키생성정의는 시스템이 정한 대상 문서마다 한 줄이라 더하거나 지울 수 없습니다.")
            if st != "U":
                continue
            rule = s.get(SyExtKeyRule, r.get("rule_seq")) if r.get("rule_seq") else None
            if rule is None:
                errs.add("rule", i, "rule_seq", "없는 규칙입니다. 다시 조회하십시오.")
                continue
            check_updated_at(rule, r.get("updated_at"))
            old = (rule.pattern, rule.date_kind, int(rule.serial_len or 0), rule.unit_c)
            had_parent = "(P)" in (rule.pattern or "")
            parent_hint = infer_parent(rule.pattern, rule.sample)
            r["pattern"] = (r.get("pattern") or "").strip()
            r["unit_c"] = r.get("unit_c") or None
            problems = rule_problems(r["pattern"], r.get("date_kind"), r.get("serial_len"), r["unit_c"], had_parent=had_parent)
            if not problems and r.get("serial_len") is not None:
                issued = max_issued_serial(s, rule.rule_seq)
                if len(str(issued)) > int(r["serial_len"]) and "(B)" in r["pattern"]:
                    problems.append(("serial_len", f"이미 {issued}번까지 나갔습니다. 자릿수를 {len(str(issued))}자리보다 줄일 수 없습니다."))
            for field, msg in problems:
                errs.add("rule", i, field, f"{rule.rule_name}: {msg}")
            if problems:
                continue
            apply(rule, r, [f for f in COLS if f.name in RULE_FIELDS], is_new=False)
            new = (rule.pattern, rule.date_kind, int(rule.serial_len or 0), rule.unit_c)
            if new != old:
                with s.no_autoflush:  # 구성정의와 견본번호가 변경 이력 한 줄에 같이 남게
                    rule.sample = rule_sample(s, rule, parent_hint=parent_hint)
                if has_issued(s, rule.rule_seq):
                    warns.append(f"'{rule.rule_name}'은(는) 이미 번호를 낸 규칙입니다. 다음 번호부터 바뀐 구성정의로 나갑니다.")
            n += 1
        errs.raise_if_any()
        s.flush()
        msg = f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."
        return {"key": None, "message": msg + ("" if not warns else " 경고: " + " ".join(warns))}
