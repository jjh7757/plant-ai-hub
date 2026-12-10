"""01-14 업무별외부키생성정의등록 (그룹웨어 01 5.14절, 3.3절, 7.10절) — 번호 규칙을 고치는 입력 화면(시트 하나).

- 행은 3.3절의 대상 문서마다 하나다. 추가·삭제하지 않는다(요청에 `A`·`D`가 오면 409). 외부키생성정의명·대상 문서·담당 문서·(P) 뜻·견본번호는 회색이다.
- 저장 때 `sys_services.rule_changes`가 검사한다: (A)(B)(P) 말고 다른 자리표시자 없음, (B) 한 번 이하·자릿수 1~9, (P)를 쓰는 규칙에서 (P)를 지우지 못함,
  만들어질 번호의 최대 길이(문서번호 `AP_DOC_NO`는 ERP `appr_doc_no` varchar(30)이라 30자 초과 거절), 이미 나간 일련번호보다 자릿수를 줄이지 못함.
- 이미 번호를 낸 규칙의 구성정의를 바꾸면 저장은 되고 응답 문구가 "다음 번호부터 바뀐다"고 경고한다.
- 견본번호는 오늘 날짜와 견본 부모 번호(`PPR`)로 만든 **다음에 나갈 번호**다. 번호를 소비하지 않는다. 저장하면 `sample` 칸도 새로 쓴다.
- [미리보기]는 저장하지 않고 고른 줄의 현재 입력값으로 견본번호를 만든다(설계서 버튼에는 없고 구현이 더했다. 12절).
- 변경은 `sy_ext_key_rule`의 변경 기록이 자동으로 남긴다. 화면 권한: `SYSADMIN` 읽고쓰기, `AUDIT` 읽기(8.1절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, Invalid
from plant_common.screen import Action, ChangeLog, F, Option, Screen, ScreenContext, Sheet, apply, check_updated_at, screen

from ..models import SyExtKeyRule
from ..sys_services import DATE_KIND_NAMES, preview_no, rule_changes

COLS = [
    F("rule_seq", "규칙", "int", hidden=True),
    F("rule_name", "외부키생성정의명", readonly=True, width=140),
    F("rule_cd", "대상 문서", readonly=True, width=120),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("auto_yn", "자동생성여부", "check", width=80),
    F("pattern", "구성정의", required=True, width=160),
    F("date_kind", "(A)년월일구분", "select", options=[Option(value=k, label=k) for k in DATE_KIND_NAMES], width=100),
    F("serial_len", "(B)일련번호자릿수", "int", width=100),
    F("parent_desc", "(P) 뜻", readonly=True, width=200),
    F("sample", "견본번호", readonly=True, width=170),
    F("remark", "비고", width=200),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _row(s, r: SyExtKeyRule) -> dict:
    d = {c.name: getattr(r, c.name, None) for c in COLS}
    d["sample"] = preview_no(s, r)
    return d


@screen("01-14")
class ExtKeyRuleScreen(Screen):
    module = "sy"
    name = "업무별외부키생성정의등록"
    kind = "입력"
    buttons = ["query", "save"]  # 행은 3.3절의 넷이라 신규·행삭제·삭제가 없다
    cond = [F("rule_name", "외부키생성정의명")]
    change_log = ChangeLog(tables=["sy_ext_key_rule"], key="rule_seq")
    sheets = [Sheet(id="sheet1", label="외부키생성정의", key=["rule_seq"], columns=COLS, row_add=False, row_delete=False)]
    actions = [Action(id="preview", label="미리보기", need="read", scope="rows")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = select(SyExtKeyRule).order_by(SyExtKeyRule.rule_seq)
        if (cond.get("rule_name") or "").strip():
            q = q.where(SyExtKeyRule.rule_name.contains(cond["rule_name"].strip()))
        return {"head": None, "sheets": {"sheet1": {"rows": [_row(ctx.session, r) for r in ctx.session.scalars(q)]}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        warns: list[str] = []
        n = 0
        for i, r in enumerate(sheets.get("sheet1", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Conflict("업무별외부키생성정의는 3.3절의 대상 문서마다 한 줄이라 더하거나 지울 수 없습니다.")
            if st != "U":
                continue
            rule = s.get(SyExtKeyRule, r.get("rule_seq"))
            if rule is None:
                errs.add("sheet1", i, "rule_seq", "없는 규칙입니다. 다시 조회하십시오.")
                continue
            check_updated_at(rule, r.get("updated_at"))
            pattern = (r.get("pattern") or "").strip()
            date_kind = r.get("date_kind") if r.get("date_kind") not in (None, "") else rule.date_kind
            serial_len = r.get("serial_len") if r.get("serial_len") not in (None, "") else rule.serial_len
            auto = bool(r["auto_yn"]) if r.get("auto_yn") is not None else bool(rule.auto_yn)
            bad, w = rule_changes(s, rule, pattern, date_kind, serial_len, auto)
            for field, msg in bad:
                errs.add("sheet1", i, field, msg)
            if bad:
                continue
            warns += w
            apply(rule, {**r, "pattern": pattern, "date_kind": date_kind, "serial_len": int(serial_len), "auto_yn": auto}, COLS,
                  is_new=False)
            s.flush()
            rule.sample = preview_no(s, rule)
            n += 1
        errs.raise_if_any()
        s.flush()
        msg = f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."
        if warns:
            msg += " 주의: " + " ".join(warns)
        return {"key": None, "message": msg}

    def action_preview(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        """저장하지 않고 고른 줄의 입력값으로 견본번호를 만든다. 검사에 걸리면 422."""
        if len(rows) != 1:
            raise Invalid("미리볼 줄 하나를 고르십시오.")
        s = ctx.session
        r = rows[0]
        rule = s.get(SyExtKeyRule, r.get("rule_seq"))
        if rule is None:
            raise Invalid("저장하지 않은 줄이거나 없는 규칙입니다. 다시 조회하십시오.")
        pattern = (r.get("pattern") or "").strip()
        date_kind = r.get("date_kind") or rule.date_kind
        serial_len = r.get("serial_len") if r.get("serial_len") not in (None, "") else rule.serial_len
        bad, warns = rule_changes(s, rule, pattern, date_kind, serial_len, bool(r.get("auto_yn", rule.auto_yn)))
        if bad:
            errs = Errors()
            for field, msg in bad:
                errs.add("sheet1", 0, field, msg)
            errs.raise_if_any()
        sample = preview_no(s, rule, pattern=pattern, date_kind=date_kind, serial_len=int(serial_len))
        return {"message": f"견본번호: {sample}" + ((" (" + " ".join(warns) + ")") if warns else ""), "result": {"sample": sample}}
