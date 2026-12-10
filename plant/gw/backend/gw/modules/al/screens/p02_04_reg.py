"""02-04 전결규정 (그룹웨어 02 5.4절, 4.4절, 7.5절, 8.1·8.2절) — 왼쪽 판 목록 + 오른쪽 머리(판)·탭 [행]·[직책 서열]·[판 비교].

- 개정 처리는 `al/regs.py`가 한다: 확정 판은 고칠 수 없다(① Conflict). [확정]은 구간·적용 시작일·근거 문서 검사를 거치고 기능 권한 `AL.REG.CONFIRM`과 2단계 인증을 마친 세션에서만 된다(②).
  이 화면은 버튼의 `action_cd`로 한 번, 처리 함수 안에서 `has_func(user)`로 한 번 더 막는다. 확정·확정 취소는 `AL-REG-CHANGE`를 보낸다(③).
- 5.4절 표와 다르게 한 곳:
  [행]·[직책 서열]의 직책 칸은 "이 판의 직책 서열" 코드도움이 아니라 ERP 직책 코드(2005) 선택 칸이다(서열에 없는 직책은 [확정]이 막는다).
  [판 비교]는 탭의 조회조건 `비교 판 A·B`(판 번호)를 넣고 [조회]하면 차이 표가 채워진다.
  출력(규정표)은 만들지 않았다(공용 화면 틀에 출력 버튼이 없다). 엑셀은 오늘 적용되는 판의 행을 낸다(④).
- 화면 권한: 결재관리자 읽고쓰기, 시스템관리자·보안감사 읽기(8.1절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...fm.models import FmForm
from ...og.services import emp_label, emp_of_user
from ..models import AlFinalReg, AlFinalRegRow
from ..regs import (
    reg_compare, reg_confirm, reg_delete_draft, reg_for, reg_get, reg_list, reg_new_draft, reg_save, reg_unconfirm,
)
from ..screen_util import remap_errors

REG_COLS = [
    F("reg_rev", "판 번호", "int", readonly=True, width=70),
    F("reg_name", "규정 이름", readonly=True, width=200),
    F("status_nm", "상태", readonly=True, width=70),
    F("effective_from", "적용 시작일", "date", readonly=True, width=100),
    F("today_applied", "오늘 적용", "check", readonly=True, width=70),
]
HEAD_FIELDS = [
    F("reg_rev", "판 번호", "int", readonly=True),
    F("reg_name", "규정 이름", required=True),
    F("status", "상태", "code", major="2512", readonly=True),
    F("effective_from", "적용 시작일", "date", required=True),
    F("change_reason", "개정 사유", "textarea", required=True),
    F("basis_doc_id", "근거 결재 문서 ID"),
    F("basis_doc_text", "근거 문서 요약", readonly=True),
    F("confirmed_by_nm", "확정자", readonly=True),
    F("confirmed_at", "확정일시", "datetime", readonly=True),
    F("unconfirm_reason", "확정 취소 사유", readonly=True),
    F("superseded_on", "대체된 날", "date", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ROW_COLS = [
    F("reg_rev", "판", "int", hidden=True),
    F("row_no", "행", "int", readonly=True, width=50),
    F("form_seq", "양식", "help", help="ap_form", required=True, width=170),
    F("form_cd", "양식코드", hidden=True),
    F("form_nm", "양식 이름", hidden=True),
    F("no_amount_yn", "금액 없음", "check", width=70),
    F("amount_from", "금액 이상(원)", "amount", width=120),
    F("amount_to", "금액 미만(원)", "amount", width=120),
    F("min_duty_cd", "전결 최소 직책", "code", major="2005", required=True, width=110),
    F("delegate_final_yn", "대결자 전결", "check", width=80),
    F("remark", "뜻", width=220),
]
RANK_COLS = [
    F("reg_rev", "판", "int", hidden=True),
    F("duty_cd", "직책", "code", major="2005", required=True, key_edit=True, width=110),
    F("rank_no", "서열", "int", required=True, width=70),
    F("used_rows", "쓰는 행 수", "int", readonly=True, width=90),
]
DIFF_COLS = [
    F("seq", "번호", "int", hidden=True),
    F("scope", "구분", readonly=True, width=80),
    F("change", "변경", readonly=True, width=60),
    F("key_text", "대상", readonly=True, width=280),
    F("detail", "내용", readonly=True, width=360),
]
FIELD_LABEL = {"amount_to": "금액 미만", "min_duty_cd": "전결 최소 직책", "delegate_final_yn": "대결자 전결", "rank_no": "서열"}


def _show(s, field: str, v):
    if field == "min_duty_cd":
        return code_name(v, session=s)
    if field == "delegate_final_yn":
        return "예" if v else "아니오"
    return "끝없음" if v is None and field == "amount_to" else v


def _diff_rows(s, a: int, b: int) -> list[dict]:
    out = []
    for i, d in enumerate(reg_compare(a, b, session=s), start=1):
        if d["change"] == "바뀜":
            detail = ", ".join(f"{FIELD_LABEL.get(f, f)} {_show(s, f, x)} → {_show(s, f, y)}" for f, (x, y) in d["fields"].items())
        else:
            side = d.get("after") or d.get("before") or {}
            if d["scope"] == "행":
                detail = (f"금액 미만 {_show(s, 'amount_to', side.get('amount_to'))} · 전결 최소 직책 {code_name(side.get('min_duty_cd'), session=s)}"
                          f" · 대결자 전결 {_show(s, 'delegate_final_yn', side.get('delegate_final_yn'))}")
            else:
                detail = f"서열 {side.get('rank_no')}"
        out.append({"seq": i, "scope": d["scope"], "change": d["change"], "key_text": d["key"], "detail": detail})
    return out


@screen("02-04")
class RegScreen(Screen):
    module = "al"
    name = "전결규정"
    kind = "입력"
    buttons = ["query", "save", "delete_row", "excel"]
    layout = Layout(left=["regs"], left_width=470)
    cond = [
        F("today_only", "오늘 적용 판", "check"),
        F("cmp_a", "비교 판 A", "int", tab="t_cmp"),
        F("cmp_b", "비교 판 B", "int", tab="t_cmp"),
    ]
    head = Head(key=["reg_rev"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="t_rows", label="행", blocks=["rows"]),
        Tab(id="t_ranks", label="직책 서열", blocks=["ranks"]),
        Tab(id="t_cmp", label="판 비교", blocks=["diff"]),
    ]
    sheets = [
        Sheet(id="regs", label="판", key=["reg_rev"], columns=REG_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="rows", label="행", key=["reg_rev", "row_no"], columns=ROW_COLS),
        Sheet(id="ranks", label="직책 서열", key=["reg_rev", "duty_cd"], columns=RANK_COLS),
        Sheet(id="diff", label="판 비교", key=["seq"], columns=DIFF_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [
        Action(id="new_draft", label="새 판 만들기", need="rw", scope="none",
               ask="지금 적용되는 판을 복사해 '작성중' 판을 만듭니다. 계속하시겠습니까?"),
        Action(id="confirm", label="확정", need="rw", scope="doc", action_cd="AL.REG.CONFIRM",
               ask="확정하면 이 판은 고칠 수 없고 적용 시작일부터 전결 판정에 쓰입니다. 확정하시겠습니까?"),
        Action(id="unconfirm", label="확정 취소", need="rw", scope="doc", action_cd="AL.REG.CONFIRM",
               params=[F("reason", "확정 취소 사유", required=True)]),
        Action(id="delete_draft", label="작성중 판 지우기", need="rw", scope="doc", ask="작성중인 판과 그 행·직책 서열을 지웁니다. 계속하시겠습니까?"),
    ]

    # ------------------------------------------------------------ 읽기
    def _left(self, s, cond: dict) -> list[dict]:
        rows = reg_list(session=s)
        if cond.get("today_only"):
            rows = [r for r in rows if r["today_applied"]]
        return [{"reg_rev": r["reg_rev"], "reg_name": r["reg_name"], "status_nm": r["status"], "effective_from": r["effective_from"],
                 "today_applied": r["today_applied"]} for r in rows]

    def _head(self, s, g: dict) -> dict:
        r = s.scalars(select(AlFinalReg).where(AlFinalReg.reg_rev == g["reg_rev"])).one()
        b = g["basis_doc"]
        text = None
        if b:
            text = f"{b.get('form_name') or b.get('form_seq')} · {b.get('title')} · {b.get('status')}" + (
                f" · 완료 {b['completed_at']}" if b.get("completed_at") else "")
        elif g["basis_doc_id"]:
            text = "(근거 문서를 확인할 수 없습니다)"
        who = emp_of_user(g["confirmed_by"], session=s) if g["confirmed_by"] else None
        return {"reg_rev": g["reg_rev"], "reg_name": g["reg_name"], "status": r.status, "effective_from": g["effective_from"],
                "change_reason": g["change_reason"], "basis_doc_id": g["basis_doc_id"], "basis_doc_text": text,
                "confirmed_by_nm": emp_label(who, "short", session=s) if who else None, "confirmed_at": g["confirmed_at"],
                "unconfirm_reason": g["unconfirm_reason"], "superseded_on": g["superseded_on"], "updated_at": r.updated_at}

    @staticmethod
    def _row_out(s, g: dict, forms: dict) -> list[dict]:
        out = []
        for x in g["rows"]:
            f = forms.get(x["form_seq"])
            out.append({"reg_rev": g["reg_rev"], "row_no": x["row_no"], "form_seq": x["form_seq"], "form_cd": f.form_cd if f else None,
                        "form_nm": f.form_name if f else None, "no_amount_yn": x["no_amount_yn"], "amount_from": x["amount_from"],
                        "amount_to": x["amount_to"], "min_duty_cd": x["min_duty_cd"], "delegate_final_yn": x["delegate_final_yn"],
                        "remark": x["remark"]})
        return out

    def _detail(self, s, reg_rev: int) -> dict:
        g = reg_get(reg_rev, session=s)
        forms = {f.form_seq: f for f in s.scalars(select(FmForm))}
        used = {}
        for x in g["rows"]:
            used[x["min_duty_cd"]] = used.get(x["min_duty_cd"], 0) + 1
        ranks = [{"reg_rev": reg_rev, "duty_cd": k["duty_cd"], "rank_no": k["rank_no"], "used_rows": used.get(k["duty_cd"], 0)} for k in g["ranks"]]
        return {"head": self._head(s, g), "rows": self._row_out(s, g, forms), "ranks": ranks}

    def _diff(self, s, cond: dict) -> dict:
        a, b = cond.get("cmp_a"), cond.get("cmp_b")
        return {"rows": _diff_rows(s, int(a), int(b))} if (a and b) else {"rows": []}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        diff = self._diff(s, cond)
        if not key:
            return {"head": None, "sheets": {"regs": {"rows": self._left(s, cond)}, "rows": {"rows": []}, "ranks": {"rows": []}, "diff": diff}}
        d = self._detail(s, int(key["reg_rev"]))
        return {"head": d["head"], "sheets": {"rows": {"rows": d["rows"]}, "ranks": {"rows": d["ranks"]}, "diff": diff}}

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        """엑셀: 오늘 적용되는 판을 규정표 모양(양식 × 구간 × 직책)으로 낸다(5.4절 ④)."""
        s = ctx.session
        cur = reg_for(clock.today(), session=s)
        if cur is None:
            return {"head": None, "sheets": {"rows": {"rows": []}}}
        d = self._detail(s, cur["reg_rev"])
        rows = sorted(d["rows"], key=lambda r: (r["form_nm"] or "", r["amount_from"] if r["amount_from"] is not None else -1))
        return {"head": None, "sheets": {"rows": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    @staticmethod
    def _merge(cur: list[dict], rows: list[dict], key: str, make) -> tuple[list[dict], list[int | None]]:
        """현재 목록에 시트의 바뀐 행(A·U·D)을 겹친 최종 목록과, 각 항목이 요청의 몇 번째 행인지."""
        entries = [[x[key], x, None] for x in cur]
        adds = []
        for i, row in enumerate(rows):
            st = row.get("_state")
            hit = next((e for e in entries if row.get(key) is not None and e[0] == row.get(key)), None)
            if st == "D":
                if hit is not None:
                    entries.remove(hit)
            elif st == "U" and hit is not None:
                hit[1], hit[2] = make(row, hit[1]), i
            elif st in ("A", "U"):
                adds.append((i, row))
        items = [e[1] for e in entries] + [make(r, None) for _, r in adds]
        return items, [e[2] for e in entries] + [i for i, _ in adds]

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not head or not head.get("reg_rev"):
            raise Invalid("저장할 판을 고르십시오. 새 판은 [새 판 만들기]로 만듭니다.")
        rev = int(head["reg_rev"])
        r = s.scalars(select(AlFinalReg).where(AlFinalReg.reg_rev == rev)).first()
        if r is None:
            raise NotFound(f"전결 규정 {rev}판이 없습니다.")
        check_updated_at(r, head.get("updated_at"))
        data = {"reg_name": head.get("reg_name"), "change_reason": head.get("change_reason"), "basis_doc_id": head.get("basis_doc_id"),
                "effective_from": head.get("effective_from")}
        cur = reg_get(rev, session=s)
        row_idx = None
        row_changes = [x for x in sheets.get("rows", []) if x.get("_state") in ("A", "U", "D")]
        if row_changes:
            def mk_row(x, base):
                return {"form_seq": x.get("form_seq"), "no_amount_yn": bool(x.get("no_amount_yn")), "amount_from": x.get("amount_from"),
                        "amount_to": x.get("amount_to"), "min_duty_cd": x.get("min_duty_cd"),
                        "delegate_final_yn": bool(x.get("delegate_final_yn")), "remark": x.get("remark"), "row_no": (base or {}).get("row_no")}
            data["rows"], row_idx = self._merge(cur["rows"], row_changes, "row_no", mk_row)
        rank_idx = None
        rank_changes = [x for x in sheets.get("ranks", []) if x.get("_state") in ("A", "U", "D")]
        if rank_changes:
            def mk_rank(x, base):
                return {"duty_cd": x.get("duty_cd") or (base or {}).get("duty_cd"), "rank_no": x.get("rank_no")}
            data["ranks"], rank_idx = self._merge(cur["ranks"], rank_changes, "duty_cd", mk_rank)
        try:
            reg_save(rev, data, user=ctx.user, session=s)
        except Invalid as e:
            # 처리 함수의 행 번호는 `rows` 목록 기준이라 요청의 행 번호로 되돌린다
            raise remap_errors(e, "head", None, None, row_idx) from None
        return {"key": {"reg_rev": rev}, "message": "저장했습니다."}

    # ------------------------------------------------------------ 버튼
    @staticmethod
    def _rev(key) -> int:
        if not key or not key.get("reg_rev"):
            raise Invalid("판을 고르십시오.")
        return int(key["reg_rev"])

    def action_new_draft(self, ctx: ScreenContext, key, rows, params) -> dict:
        g = reg_new_draft(user=ctx.user, session=ctx.session)
        return {"message": f"{g['reg_rev']}판(작성중)을 만들었습니다. 지금 적용되는 판을 복사했습니다.",
                "open": {"program_id": "02-04", "key": {"reg_rev": g["reg_rev"]}}, "result": {"reg_rev": g["reg_rev"]}}

    def action_confirm(self, ctx: ScreenContext, key, rows, params) -> dict:
        rev = self._rev(key)
        g = reg_confirm(rev, user=ctx.user, session=ctx.session)
        return {"message": f"{rev}판을 확정했습니다. {g['effective_from'].isoformat()}부터 적용됩니다.", "result": {"reg_rev": rev, "status": g["status"]}}

    def action_unconfirm(self, ctx: ScreenContext, key, rows, params) -> dict:
        rev = self._rev(key)
        reg_unconfirm(rev, params.get("reason"), user=ctx.user, session=ctx.session)
        return {"message": f"{rev}판의 확정을 취소해 작성중으로 되돌렸습니다.", "result": {"reg_rev": rev}}

    def action_delete_draft(self, ctx: ScreenContext, key, rows, params) -> dict:
        rev = self._rev(key)
        reg_delete_draft(rev, user=ctx.user, session=ctx.session)
        return {"message": f"작성중인 {rev}판을 지웠습니다."}
