"""프로젝트예산과목등록 (ERP 02 5.1절 S10, 3.5절) — 예산분류(1레벨)와 예산과목(2레벨) 등록.

- 설계서의 "왼쪽 트리(＋/－)"는 화면 틀에 트리가 없어 시트 하나로 둔다: 1레벨 분류 아래에 그 2레벨 과목이 이어지는 순서로 보이고,
  `상위항목`·`레벨` 열이 구조를 말한다. ＋는 [행추가], －는 [행삭제]다. 오른쪽 머리의 재무제표항목그룹은 값이 정해진 회색 칸이다.
- 레벨은 둘까지다: 상위항목이 없으면 1레벨, 1레벨을 상위항목으로 고르면 2레벨(`acct_level`은 서버가 정한다). 진행률매출여부는 2레벨에서만 뜻이 있어 1레벨은 끈다.
- 실행예산 등에 쓰인 과목은 지울 수 없고 미사용만 할 수 있다(S10 규칙). 하위 과목이 있는 분류도 지울 수 없다 [자체].
- 쓰인 과목은 상위항목(= 레벨)을 바꿀 수 없다 [자체]. 같은 상위 아래에 같은 이름을 두 번 둘 수 없다 [자체].
- 변경 이력은 모델의 `__change_log__`로 남는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.errors import Conflict, Errors
from plant_common.screen import F, Head, Screen, ScreenContext, Sheet, save_rows, screen

from erp.lookups import fill_help

from ..master_services import budget_acct_in_use
from ..models import PjBudgetAcct

FS_GROUP = "프로젝트예산구조"
COLS = [
    F("budget_acct_seq", "예산관리항목", "int", hidden=True),
    F("acct_name", "예산관리항목", required=True, width=200),
    F("parent_seq", "상위항목", "help", help="pj_budget_class", width=160),
    F("acct_level", "레벨", "int", readonly=True, width=60),
    F("progress_sales_yn", "진행률매출여부", "check", width=100),
    F("sort_no", "순서", "int", width=60),
    F("is_unused", "미사용", "check", width=60),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWPJBudgetAcct")
class BudgetAcctScreen(Screen):
    name = "프로젝트예산과목등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    head = Head(key=["fs_group"], fields=[F("fs_group", "재무제표항목그룹", readonly=True)])
    sheets = [Sheet(id="acct", label="예산관리항목", key=["budget_acct_seq"], columns=COLS)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        allrows = list(s.scalars(select(PjBudgetAcct).order_by(PjBudgetAcct.sort_no, PjBudgetAcct.budget_acct_seq)))
        tops = [a for a in allrows if a.parent_seq is None]
        ordered: list[PjBudgetAcct] = []
        for t in tops:
            ordered.append(t)
            ordered += [a for a in allrows if a.parent_seq == t.budget_acct_seq]
        seen = {a.budget_acct_seq for a in ordered}
        ordered += [a for a in allrows if a.budget_acct_seq not in seen]  # 상위가 사라진 행이 있어도 보인다
        rows = [{c.name: getattr(a, c.name, None) for c in COLS} for a in ordered]
        fill_help(s, rows, "parent_seq", "pj_budget_acct")
        return {"head": {"fs_group": FS_GROUP}, "sheets": {"acct": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("acct", [])
        seen: set[tuple] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            cur = s.get(PjBudgetAcct, row["budget_acct_seq"]) if row.get("budget_acct_seq") else None
            parent_seq = row.get("parent_seq")
            if parent_seq:
                parent = s.get(PjBudgetAcct, parent_seq)
                if parent is None:
                    errs.add("acct", i, "parent_seq", "없는 상위항목입니다.")
                elif parent.parent_seq is not None:
                    errs.add("acct", i, "parent_seq", "레벨은 둘까지입니다. 상위항목은 1레벨 예산분류만 고를 수 있습니다.")
                elif cur is not None and parent.budget_acct_seq == cur.budget_acct_seq:
                    errs.add("acct", i, "parent_seq", "자기 자신을 상위항목으로 둘 수 없습니다.")
                elif cur is not None and s.scalars(select(PjBudgetAcct.budget_acct_seq).where(
                        PjBudgetAcct.parent_seq == cur.budget_acct_seq).limit(1)).first() is not None:
                    errs.add("acct", i, "parent_seq", "하위 예산과목이 있는 예산분류는 다른 분류 아래로 둘 수 없습니다(레벨은 둘까지).")
            if cur is not None and (cur.parent_seq or None) != (parent_seq or None):
                used = budget_acct_in_use(s, cur.budget_acct_seq)
                if used:
                    errs.add("acct", i, "parent_seq", f"{used}에 쓰인 예산관리항목은 상위항목을 바꿀 수 없습니다. 미사용으로 바꾸십시오.")
            name = (row.get("acct_name") or "").strip()
            if name:
                q = select(PjBudgetAcct.budget_acct_seq).where(PjBudgetAcct.acct_name == name)
                q = q.where(PjBudgetAcct.parent_seq == parent_seq) if parent_seq else q.where(PjBudgetAcct.parent_seq.is_(None))
                if cur is not None:
                    q = q.where(PjBudgetAcct.budget_acct_seq != cur.budget_acct_seq)
                k = (parent_seq or None, name)
                if s.scalars(q.limit(1)).first() is not None or k in seen:
                    errs.add("acct", i, "acct_name", f"같은 위치에 예산관리항목 '{name}'이(가) 이미 있습니다.")
                seen.add(k)

        def before_delete(a: PjBudgetAcct, i: int) -> None:
            if s.scalars(select(PjBudgetAcct.budget_acct_seq).where(PjBudgetAcct.parent_seq == a.budget_acct_seq).limit(1)).first():
                raise Conflict(f"'{a.acct_name}' 아래에 예산과목이 있어 지울 수 없습니다. 하위 과목을 먼저 지우십시오.")
            used = budget_acct_in_use(s, a.budget_acct_seq)
            if used:
                raise Conflict(f"'{a.acct_name}'은(는) {used}에 쓰여 지울 수 없습니다. 미사용으로 바꾸십시오.")

        def after_apply(a: PjBudgetAcct, row: dict, i: int) -> None:
            a.acct_name = (a.acct_name or "").strip()
            a.acct_level = 2 if a.parent_seq else 1
            if a.acct_level == 1:
                a.progress_sales_yn = False  # 2레벨에서만 뜻이 있다(6.2절)
            if a.sort_no is None:
                a.sort_no = int(s.scalar(select(func.max(PjBudgetAcct.sort_no))) or 0) + 1 + i

        saved = save_rows(s, PjBudgetAcct, rows, parent={}, fields=COLS, block="acct", serl=None, key=["budget_acct_seq"],
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        n = len(saved) + sum(1 for r in rows if r.get("_state") == "D")
        return {"key": None, "message": f"저장했습니다({n}건)."}
