"""프로젝트실행예산수립 (ERP 02 5.4절 S27, 4.4절, 6.6절, 7.6절, 9절 IF-GW-02~05) — 머리 "예산신청" + 예산과목 시트, 결재 연동 문서 `PjtBudget`.

- 키는 실행예산(`budget_seq`) 하나(차수마다 한 줄). 조회는 `key`가 `budget_seq`면 그 차수, 프로젝트(`cond.pjt_seq`·`key.pjt_seq`)면 그 프로젝트의 최종 차수를 연다.
  프로젝트조회·프로젝트입력의 Jump는 `{"cond": {"pjt_seq": n}}`로 온다. 실행예산이 아직 없으면 그 프로젝트의 새 예산 머리(유형·계약금액·작성자)를 채워서 돌려준다.
- 저장(규칙 1~3): 새 예산은 **확정된 프로젝트**만(데이터 권한 포함, 8.3절), 한 프로젝트에 한 번(다음은 [차수등록]). 실행예산번호는 `YYYYMMDD`+4자리로 채번한다(`PJ_BUDGET`).
  예산과목은 예산구조의 2레벨 과목만 한 번씩. 합계는 서버가 다시 계산하고 계약금액을 넘으면 메시지로만 알린다(7.6절). `계산구분`은 서버가 정한다(`budget_services.apply_rows`).
  결재중·보류·결재완료·작성중(유효 시각 안)은 고치거나 지울 수 없고(`assert_editable`) 반려는 고쳐서 다시 상신한다. 확정된 차수는 [저장]할 수 없다(차수등록으로만).
  확정기능을 쓰지 않는 회사는 저장과 동시에 확정한다(4.2절).
- [예산금액계산](7.6절): 예산구조의 2레벨 과목을 모두 불러오고 수행조직·재료자원 금액을 채운다. 사용자가 고친 행(`입력`)은 덮어쓰지 않는다. 시트·머리의 저장 안 한 값을
  같이 받아(`send`) 시트에 값을 채우는 응답(`patch`·`rows`)만 돌려주고 저장은 사용자가 한다.
- [차수등록](규칙 5): 확정된 최종 차수를 새 차수(미확정·상신전)로 복사하고 고친 금액을 반영한다. 차수생성사유가 필요하다. [차수조회]는 이 프로젝트의 차수 목록이다.
- 결재상신·결재상태는 정의의 `appr`가 공통 부품으로 단다. 본문·확정·확정취소는 `approvals/budget.py`.
- 만들지 않은 것: 없음(설계서의 버튼은 모두 있다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import Action, Appr, ChangeLog, F, Head, Screen, ScreenContext, Sheet, check_updated_at, screen

from erp.lookups import fill_help

from .. import budget_services as bs
from .. import project_services as ps
from .. import services as pj
from ...sy import appr
from ...sy.services import is_confirm_used
from ..models import PjBudget, PjBudgetRow, PjProject

HEAD = [
    F("budget_seq", "실행예산", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("pjt_seq", "프로젝트", "help", help="pjt", required=True, help_ctx=["biz_unit_seq"], key_edit=True),
    F("pjt_no", "프로젝트번호", readonly=True),
    F("type_seq", "프로젝트유형", "help", help="pj_type", readonly=True),
    F("write_date", "작성일", "date", required=True, default="today"),
    F("writer_emp_seq", "작성자", "help", help="emp", default="my_emp"),
    F("write_dept_seq", "작성부서", "help", help="dept", default="my_dept"),
    F("contract_amt", "계약금액", "amount", readonly=True, amount=True),
    F("budget_no", "실행예산번호", readonly=True),
    F("rev", "차수", "int", readonly=True),
    F("rev_reason", "차수생성사유", width=4),
    F("is_confirmed", "확정", "check", readonly=True),
    F("appr_status", "결재상태", "code", major="1008", readonly=True),
    F("total_amt", "예산신청합계금액", "amount", readonly=True, amount=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ROW_COLS = [
    F("budget_seq", "실행예산", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("upper_class", "상위예산분류", readonly=True, width=110),
    F("budget_acct_seq", "예산과목", "help", help="pj_budget_subject", required=True, key_edit=True, width=140),
    F("req_amt", "예산신청금액", "amount", amount=True, width=130),
    F("calc_kind", "계산구분", readonly=True, width=70),
    F("note", "비고", width=220),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _fill_rows(s, rows: list[dict]) -> list[dict]:
    names = bs.acct_names(s)
    for r in rows:
        r["upper_class"] = names.get(r.get("budget_acct_seq"), (None, None))[0]
    fill_help(s, rows, "budget_acct_seq", "pj_budget_acct")
    return rows


def head_of(s, b: PjBudget) -> dict:
    p = pj.current_project(s, b.pjt_seq)
    head = {f.name: getattr(b, f.name, None) for f in HEAD}
    head.update(pjt_no=p.pjt_no if p else None, type_seq=p.type_seq if p else None)
    for f, k in (("biz_unit_seq", "biz_unit"), ("pjt_seq", "pjt"), ("type_seq", "pj_type"), ("writer_emp_seq", "emp"), ("write_dept_seq", "dept")):
        fill_help(s, [head], f, k)
    return head


@screen("FrmWPJBudget")
class BudgetScreen(Screen):
    name = "프로젝트실행예산수립"
    kind = "입력"
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt")]
    head = Head(key=["budget_seq"], fields=HEAD)
    sheets = [Sheet(id="rows", label="예산과목", key=["budget_acct_seq"], columns=ROW_COLS)]
    actions = [
        Action(id="calc", label="예산금액계산", need="rw", scope="doc", send=["head", "sheets"]),
        Action(id="rev_new", label="차수등록", need="rw", scope="doc", send=["head", "sheets"],
               ask="확정된 최종 차수를 새 차수로 만듭니다. 차수생성사유를 적고 계속하시겠습니까?"),
        Action(id="rev_list", label="차수조회", need="read", scope="doc", send=["head"]),
    ]
    change_log = ChangeLog(tables=["pj_budget", "pj_budget_row"], key="budget_seq")
    appr = Appr(doc_kind_cd=bs.APPR_DOC, key="budget_seq")

    def change_log_check(self, s, user, table: str, key: str) -> None:
        """변경내역도 문서 화면과 같은 프로젝트 데이터 권한을 따른다(8.3절). 없는 실행예산이면 모든 프로젝트를 볼 수 있는 사람만."""
        from plant_common.errors import Forbidden

        try:
            seq = int(str(key).split(",")[0])
        except ValueError:
            raise Forbidden("이 키의 변경내역은 볼 수 없습니다.") from None
        b = s.get(PjBudget, seq)
        if b is not None:
            ps.get_current(s, b.pjt_seq, user)  # 권한이 없으면 `Forbidden`
        elif pj.accessible_pjt_seqs(s, user) is not None:
            raise Forbidden("이 실행예산의 변경내역을 볼 권한이 없습니다.")

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        key = key or {}
        b = None
        if key.get("budget_seq"):
            b = s.get(PjBudget, int(key["budget_seq"]))
            if b is None:
                raise NotFound("실행예산이 없습니다. 다시 조회하십시오.")
            ps.get_current(s, b.pjt_seq, ctx.user)
        else:
            seq = int(key.get("pjt_seq") or cond.get("pjt_seq") or 0)
            if not seq:
                return {"head": None, "sheets": {"rows": {"rows": []}}}
            p = ps.get_current(s, seq, ctx.user)
            b = bs.latest_budget(s, seq)
            if b is None:
                return {"head": self._new_head(s, ctx, p), "sheets": {"rows": {"rows": []}}}
        rows = [{c.name: getattr(r, c.name, None) for c in ROW_COLS} for r in bs.rows_of(s, b.budget_seq)]
        return {"head": head_of(s, b), "sheets": {"rows": {"rows": _fill_rows(s, rows)}}}

    @staticmethod
    def _new_head(s, ctx: ScreenContext, p: PjProject) -> dict:
        head = {f.name: None for f in HEAD}
        head.update(biz_unit_seq=p.biz_unit_seq, pjt_seq=p.pjt_seq, pjt_no=p.pjt_no, type_seq=p.type_seq, write_date=clock.today(),
                    writer_emp_seq=ctx.user.emp_seq, write_dept_seq=ctx.user.dept_seq, contract_amt=bs.contract_krw(p), is_confirmed=False,
                    appr_status=code("1008", "상신전", session=s), total_amt=0)
        for f, k in (("biz_unit_seq", "biz_unit"), ("pjt_seq", "pjt"), ("type_seq", "pj_type"), ("writer_emp_seq", "emp"),
                     ("write_dept_seq", "dept")):
            fill_help(s, [head], f, k)
        return head

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s, user = ctx.session, ctx.user
        head = dict(head or {})
        rows = sheets.get("rows", [])
        is_new = not head.get("budget_seq")
        errs = Errors()
        if is_new:
            if not head.get("pjt_seq"):
                errs.add("head", None, "pjt_seq", "프로젝트를 고르십시오.")
                errs.raise_if_any()
            p = bs.check_project_open(s, int(head["pjt_seq"]), user, new_input=True)  # 규칙 1: 확정된 프로젝트만
            if head.get("biz_unit_seq") not in (None, "") and head["biz_unit_seq"] != p.biz_unit_seq:
                errs.add("head", None, "biz_unit_seq", "사업단위가 프로젝트의 사업단위와 다릅니다.")
            errs.raise_if_any()
            have = bs.latest_budget(s, p.pjt_seq)
            if have is not None:
                raise Conflict(f"프로젝트 {p.pjt_no}의 실행예산이 이미 있습니다(번호 {have.budget_no}, 차수 {have.rev}). 조회해서 고치거나 확정 뒤에는 차수등록을 쓰십시오.")
            no = bs.next_no(s, head.get("write_date") or clock.today())
            if no is None:
                raise Conflict("실행예산번호 자동 채번이 꺼져 있어 저장할 수 없습니다(01의 업무별외부키생성정의등록에서 `PJ_BUDGET`을 켜십시오).")
            b = PjBudget(pjt_seq=p.pjt_seq, rev=0, is_current=True, budget_no=no, biz_unit_seq=p.biz_unit_seq, contract_amt=bs.contract_krw(p),
                         status_cd=code("7003", "작성", session=s), is_confirmed=False, appr_status=code("1008", "상신전", session=s),
                         total_amt=0)
            s.add(b)
        else:
            b = s.get(PjBudget, int(head["budget_seq"]))
            if b is None:
                raise NotFound("실행예산이 없습니다. 다시 조회하십시오.")
            check_updated_at(b, head.get("updated_at"))
            if not b.is_current:
                raise Conflict(f"차수 {b.rev}는 앞 차수라 고칠 수 없습니다. 최종 차수를 여십시오.")
            if b.is_confirmed:
                raise Conflict("확정된 실행예산은 [저장]할 수 없습니다. 금액을 고친 뒤 [차수등록]으로 새 차수를 만드십시오.")
            appr.assert_editable(bs.APPR_DOC, b.budget_seq, b.appr_status, session=s)  # 결재중·보류·결재완료·작성중은 409
            p = bs.check_project_open(s, b.pjt_seq, user, new_input=False, edit=True)
            if head.get("pjt_seq") not in (None, "") and int(head["pjt_seq"]) != b.pjt_seq:
                errs.add("head", None, "pjt_seq", "저장한 실행예산의 프로젝트는 바꿀 수 없습니다.")
                errs.raise_if_any()
        b.write_date = head.get("write_date") or b.write_date or clock.today()
        b.writer_emp_seq = head.get("writer_emp_seq") or b.writer_emp_seq or user.emp_seq
        b.write_dept_seq = head.get("write_dept_seq") or b.write_dept_seq or user.dept_seq
        if "rev_reason" in head:
            b.rev_reason = (head.get("rev_reason") or "").strip() or None
        s.flush()
        bs.apply_rows(s, b, rows, amounts_visible=ctx.auth.can_amount)
        msg = f"실행예산 {b.budget_no}(차수 {b.rev})를 저장했습니다."
        if b.contract_amt is not None and int(b.total_amt or 0) > int(b.contract_amt):  # 7.6절: 경고만 한다
            msg += f" 예산신청합계({int(b.total_amt):,}원)가 계약금액({int(b.contract_amt):,}원)보다 큽니다."
        if not is_confirm_used(bs.CONFIRM_TARGET, session=s) and not b.is_confirmed:  # 확정기능을 쓰지 않는 회사는 저장 즉시 확정(4.2절)
            bs.confirm_budget(s, b.budget_seq, user.user_seq)
            msg += " 확정기능을 쓰지 않아 확정했습니다."
        return {"key": {"budget_seq": b.budget_seq}, "message": msg}

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        b = s.get(PjBudget, int(key["budget_seq"]))
        if b is None:
            raise NotFound("실행예산이 없습니다.")
        bs.check_project_open(s, b.pjt_seq, ctx.user, new_input=False, edit=True)
        if not b.is_current:
            raise Conflict(f"차수 {b.rev}는 앞 차수라 지울 수 없습니다.")
        if b.is_confirmed:
            raise Conflict("확정된 실행예산은 지울 수 없습니다. 예산확정처리에서 확정취소를 먼저 하십시오.")
        appr.assert_editable(bs.APPR_DOC, b.budget_seq, b.appr_status, session=s)
        no, rev, pjt = b.budget_no, b.rev, b.pjt_seq
        for r in s.scalars(select(PjBudgetRow).where(PjBudgetRow.budget_seq == b.budget_seq)):
            s.delete(r)
        s.flush()
        s.delete(b)
        s.flush()
        prev = max(bs.budgets_of(s, pjt), key=lambda x: x.rev, default=None)
        if prev is not None:  # 새 차수를 지우면 앞 차수가 다시 최종 차수다
            prev.is_current = True
        return {"message": f"실행예산 {no}(차수 {rev})를 지웠습니다."}

    # ------------------------------------------------------------ [예산금액계산] (7.6절)
    def action_calc(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        head = ctx.head or {}
        b = s.get(PjBudget, int(head["budget_seq"])) if head.get("budget_seq") else None
        if b is None and (key or {}).get("budget_seq"):
            b = s.get(PjBudget, int(key["budget_seq"]))
        seq = b.pjt_seq if b is not None else int(head.get("pjt_seq") or 0)
        if not seq:
            raise Invalid("예산금액을 계산할 프로젝트를 먼저 고르십시오.")
        p = ps.get_current(s, seq, ctx.user)
        if b is not None:
            if b.is_confirmed or not b.is_current:
                raise Conflict("확정되었거나 앞 차수인 실행예산은 계산하지 않습니다. [차수등록]으로 만든 새 차수에서 계산하십시오.")
            appr.assert_editable(bs.APPR_DOC, b.budget_seq, b.appr_status, session=s)
        calc = bs.calc_amounts(s, p.pjt_seq)
        saved = {r.budget_acct_seq: r for r in bs.rows_of(s, b.budget_seq)} if b is not None else {}
        sent = {int(r["budget_acct_seq"]): r for r in (ctx.sheets or {}).get("rows", []) if r.get("budget_acct_seq") is not None}
        names = bs.acct_names(s)
        patch_rows, add_rows, filled = [], [], 0
        effective: dict[int, int] = {a: int(r.req_amt or 0) for a, r in saved.items()}
        for a, r in sent.items():
            if r.get("_state") == "D":
                effective.pop(a, None)
            elif r.get("req_amt") not in (None, ""):
                effective[a] = bs.won(r["req_amt"])
        for a in bs.level2_accts(s):
            acct, value = a.budget_acct_seq, calc[a.budget_acct_seq]
            sr, db = sent.get(acct), saved.get(acct)
            if sr is not None and sr.get("_state") == "D":
                continue  # 사용자가 지운 과목은 되살리지 않는다
            on_sheet = sr is not None or db is not None
            cur = effective.get(acct)
            if sr is not None and sr.get("_state") in ("A", "U") and cur is not None:
                if db is not None and cur == int(db.req_amt or 0):
                    skip = db.calc_kind == bs.INPUT  # 금액은 안 바꿨다 → 저장된 계산구분을 따른다
                else:
                    skip = cur != value  # 사용자가 넣은 금액은 덮어쓰지 않는다(`입력`)
            elif db is not None:
                skip = db.calc_kind == bs.INPUT
            else:
                skip = False
            if skip:
                continue
            effective[acct] = value
            if on_sheet:
                if cur != value:
                    patch_rows.append({"budget_acct_seq": acct, "req_amt": value, "calc_kind": bs.CALC})
                    filled += 1
            else:
                up, nm = names[acct]
                add_rows.append({"_state": "A", "budget_acct_seq": acct, "budget_acct_cd": nm, "budget_acct_nm": nm, "upper_class": up,
                                 "req_amt": value, "calc_kind": bs.CALC, "note": None})
                filled += 1
        total = sum(effective.values())
        out: dict = {"message": f"예산과목 {len(bs.level2_accts(s))}개를 불러와 {filled}건의 금액을 채웠습니다. 저장하십시오.",
                     "patch": {"head": {"total_amt": total}, "sheets": {"rows": patch_rows}}}
        if add_rows:
            out["rows"] = {"rows": add_rows}
        return out

    # ------------------------------------------------------------ [차수등록] (규칙 5)
    def action_rev_new(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s, user = ctx.session, ctx.user
        head = ctx.head or {}
        seq = head.get("budget_seq") or (key or {}).get("budget_seq")
        b = s.get(PjBudget, int(seq)) if seq else None
        if b is None:
            raise Conflict("차수등록할 실행예산을 먼저 조회하십시오.")
        bs.check_project_open(s, b.pjt_seq, user, new_input=True)
        if not b.is_current:
            raise Conflict(f"차수 {b.rev}는 앞 차수입니다. 최종 차수에서 차수등록하십시오.")
        if not b.is_confirmed:
            raise Conflict("확정된 최종 차수만 차수등록할 수 있습니다. 작성 중인 차수는 [저장]으로 고칩니다.")
        reason = (head.get("rev_reason") or "").strip()
        if not reason:
            e = Errors()
            e.add("head", None, "rev_reason", "차수생성사유를 적으십시오.")
            e.raise_if_any()
        new = bs.revise(s, b, reason=reason, writer_emp_seq=user.emp_seq, write_dept_seq=user.dept_seq)
        bs.apply_rows(s, new, (ctx.sheets or {}).get("rows", []), amounts_visible=ctx.auth.can_amount)
        return {"message": f"실행예산 {new.budget_no}(차수 {new.rev})를 만들었습니다. 고친 뒤 결재상신하십시오.",
                "open": {"program_id": "FrmWPJBudget", "key": {"budget_seq": new.budget_seq}},
                "result": {"budget_seq": new.budget_seq, "rev": new.rev, "budget_no": new.budget_no}}

    # ------------------------------------------------------------ [차수조회]
    def action_rev_list(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        head = ctx.head or {}
        seq = head.get("pjt_seq")
        if not seq and (head.get("budget_seq") or (key or {}).get("budget_seq")):
            b = s.get(PjBudget, int(head.get("budget_seq") or key["budget_seq"]))
            seq = b.pjt_seq if b else None
        if not seq:
            raise Invalid("프로젝트를 먼저 고르십시오.")
        ps.get_current(s, int(seq), ctx.user)
        revs = [{"budget_seq": x.budget_seq, "rev": x.rev, "budget_no": x.budget_no, "write_date": x.write_date, "rev_reason": x.rev_reason,
                 "total_amt": x.total_amt if ctx.auth.can_amount else None, "is_confirmed": bool(x.is_confirmed),
                 "is_current": bool(x.is_current), "appr_status": code_name(x.appr_status)} for x in bs.budgets_of(s, int(seq))]
        return {"message": f"차수 {len(revs)}개", "result": {"revs": revs}}
