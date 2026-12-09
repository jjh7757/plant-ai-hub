"""프로젝트예산구조(구조&대상설정) (ERP 02 5.1절 S11, 3.5절) — 예산과목(2레벨) 아래에 원가계정과목(3레벨)을 매단다.

화면 틀에 트리·가운데 화살표 버튼이 없어 다음처럼 옮겼다 [자체].
- 왼쪽 시트 `tree`: 1레벨 예산분류 > 2레벨 예산과목 > 3레벨 원가계정과목 순서로 늘어놓은 읽기 전용 목록이다. 1·2레벨은 프로젝트예산과목등록(S10)에서 정한다.
- 오른쪽 조회조건(재무제표항목·계정대분류·비용구분·항목 전체)과 시트 `cand`: 06의 원가계정(`co_cost_acct`)에 든 계정(`ac_account`)을 보인다.
  `항목 전체`를 끄면 아직 트리에 없는 계정만 나온다. 구분 열은 늘 `원가계정과목`이다(예산관리항목은 S10이 정하므로 여기서 옮기지 않는다).
- 가운데 버튼: [트리에 넣기](↖·→: 오른쪽에서 고른 계정을 입력 창에서 고른 예산과목 아래에 넣는다), [트리에서 빼기](←), [위로](↑), [아래로](↓).
  모두 바로 저장된다(이 화면은 저장 버튼이 없다).
- 규칙(S11): 전사에 하나. 한 원가계정은 한 예산과목 아래에만 둔다(DB 유일 + 이 화면의 409), 원가계정은 2레벨 아래에만 매단다(422), 원가계정이 아닌 계정은 넣을 수 없다(422).
- 변경 이력은 모델(`pj_budget_struct`)의 `__change_log__`로 남는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.screen import Action, F, Layout, Screen, ScreenContext, Sheet, screen

from erp.modules.ac.models import AcAccount
from erp.modules.co.models import CoCostAcct

from ..models import PjBudgetAcct, PjBudgetStruct

INDENT = "　"
TREE_COLS = [
    F("row_key", "구조", hidden=True),
    F("level", "레벨", "int", readonly=True, width=50),
    F("item_kind", "재무제표항목구분", readonly=True, width=110),
    F("item_name", "재무제표항목", readonly=True, width=220),
    F("acct_name", "이름", readonly=True, hidden=True),
    F("account_code", "계정코드", readonly=True, width=80),
    F("sort_no", "순서", "int", readonly=True, width=50),
    F("is_unused", "미사용", "check", readonly=True, width=60),
    F("budget_acct_seq", "예산관리항목", "int", hidden=True),
    F("struct_seq", "예산구조", "int", hidden=True),
    F("account_seq", "계정과목", "int", hidden=True),
]
CAND_COLS = [
    F("account_seq", "계정과목", "int", hidden=True),
    F("item_kind", "재무제표항목구분", readonly=True, width=110),
    F("account_code", "계정코드", readonly=True, width=80),
    F("acct_name", "재무제표항목", readonly=True, width=220),
    F("acct_class", "계정대분류", "code", major="3009", readonly=True, width=80),
    F("cost_type", "비용구분", "code", major="3001", readonly=True, width=70),
    F("placed_nm", "예산과목", readonly=True, width=140),
]


def _ordered_struct(s, budget_acct_seq: int) -> list[PjBudgetStruct]:
    return list(s.scalars(select(PjBudgetStruct).where(PjBudgetStruct.budget_acct_seq == budget_acct_seq)
                          .order_by(PjBudgetStruct.sort_no, PjBudgetStruct.struct_seq)))


def _move(s, rows: list[dict], up: bool) -> int:
    """고른 3레벨 행을 같은 예산과목 안에서 한 칸 옮긴다. 순서 값이 겹치면 1부터 다시 매긴다."""
    picked: dict[int, set[int]] = {}
    for r in rows:
        st = s.get(PjBudgetStruct, int(r["struct_seq"])) if r.get("struct_seq") else None
        if st is None:
            raise Invalid("순서를 바꿀 원가계정과목을 왼쪽 트리에서 고르십시오.")
        picked.setdefault(st.budget_acct_seq, set()).add(st.struct_seq)
    moved = 0
    for subject, ids in picked.items():
        sib = _ordered_struct(s, subject)
        old = [x.sort_no for x in sib]
        order = list(sib)
        seq = range(len(order)) if up else range(len(order) - 1, -1, -1)
        for i in seq:
            j = i - 1 if up else i + 1
            if 0 <= j < len(order) and order[i].struct_seq in ids and order[j].struct_seq not in ids:
                order[i], order[j] = order[j], order[i]
                moved += 1
        values = sorted(old) if len(set(old)) == len(old) and None not in old else list(range(1, len(order) + 1))
        for st, v in zip(order, values):
            if st.sort_no != v:
                st.sort_no = v
    s.flush()
    return moved


@screen("FrmWPJBudgetStruct")
class BudgetStructScreen(Screen):
    name = "프로젝트예산구조(구조&대상설정)"
    kind = "입력"
    buttons = ["query"]
    layout = Layout(left=["tree"], left_width=460)
    actions = [
        Action(id="add", label="트리에 넣기 ↖", need="rw", scope="rows", params=[
            F("budget_acct_seq", "예산과목", "help", help="pj_budget_subject", required=True)]),
        Action(id="remove", label="트리에서 빼기 ←", need="rw", scope="rows", ask="고른 원가계정과목을 예산구조에서 뺄까요?"),
        Action(id="up", label="위로 ↑", need="rw", scope="rows"),
        Action(id="down", label="아래로 ↓", need="rw", scope="rows"),
    ]
    cond = [
        F("fs_item", "재무제표항목"),
        F("acct_class", "계정대분류", "code", major="3009"),
        F("cost_type", "비용구분", "code", major="3001"),
        F("all_items", "항목 전체", "check"),
    ]
    sheets = [
        Sheet(id="tree", label="예산구조", key=["row_key"], columns=TREE_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="cand", label="재무제표항목", key=["account_seq"], columns=CAND_COLS, editable=False, row_add=False, row_delete=False),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        accts = {a.acct_seq: a for a in s.scalars(select(AcAccount))}
        allrows = list(s.scalars(select(PjBudgetAcct).order_by(PjBudgetAcct.sort_no, PjBudgetAcct.budget_acct_seq)))
        structs: dict[int, list[PjBudgetStruct]] = {}
        for st in s.scalars(select(PjBudgetStruct).order_by(PjBudgetStruct.sort_no, PjBudgetStruct.struct_seq)):
            structs.setdefault(st.budget_acct_seq, []).append(st)
        tree = []

        def node(level: int, a: PjBudgetAcct) -> dict:
            return {"row_key": f"A:{a.budget_acct_seq}", "level": level, "item_kind": "예산분류" if level == 1 else "예산과목",
                    "item_name": INDENT * (level - 1) + a.acct_name, "acct_name": a.acct_name, "account_code": None,
                    "sort_no": a.sort_no, "is_unused": bool(a.is_unused), "budget_acct_seq": a.budget_acct_seq, "struct_seq": None,
                    "account_seq": None}

        placed: dict[int, str] = {}
        for top in (a for a in allrows if a.parent_seq is None):
            tree.append(node(1, top))
            for sub in (a for a in allrows if a.parent_seq == top.budget_acct_seq):
                tree.append(node(2, sub))
                for st in structs.get(sub.budget_acct_seq, []):
                    ac = accts.get(st.account_seq)
                    placed[st.account_seq] = sub.acct_name
                    tree.append({"row_key": f"S:{st.struct_seq}", "level": 3, "item_kind": "원가계정과목",
                                 "item_name": INDENT * 2 + (ac.acct_name if ac else str(st.account_seq)),
                                 "acct_name": ac.acct_name if ac else None, "account_code": ac.acct_code if ac else None,
                                 "sort_no": st.sort_no, "is_unused": False, "budget_acct_seq": sub.budget_acct_seq,
                                 "struct_seq": st.struct_seq, "account_seq": st.account_seq})
        cost_ids = {x for (x,) in s.execute(select(CoCostAcct.acct_seq))}
        cand = []
        for ac in sorted((accts[i] for i in cost_ids if i in accts), key=lambda a: a.acct_code):
            if cond.get("fs_item") and cond["fs_item"].strip() not in ac.acct_name:
                continue
            if cond.get("acct_class") and ac.acct_class != cond["acct_class"]:
                continue
            if cond.get("cost_type") and ac.cost_type != cond["cost_type"]:
                continue
            if not cond.get("all_items") and ac.acct_seq in placed:
                continue
            cand.append({"account_seq": ac.acct_seq, "item_kind": "원가계정과목", "account_code": ac.acct_code,
                         "acct_name": ac.acct_name, "acct_class": ac.acct_class, "cost_type": ac.cost_type,
                         "placed_nm": placed.get(ac.acct_seq)})
        return {"head": None, "sheets": {"tree": {"rows": tree}, "cand": {"rows": cand}}}

    # ---------- 버튼 ----------
    def action_add(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        seqs = [int(r["account_seq"]) for r in rows if r.get("account_seq")]
        if not seqs or any(r.get("struct_seq") or r.get("budget_acct_seq") for r in rows):
            raise Invalid("오른쪽 재무제표항목에서 넣을 원가계정과목을 고르십시오.")
        subject = s.get(PjBudgetAcct, int(params["budget_acct_seq"]))
        if subject is None:
            raise NotFound("예산과목이 없습니다. 다시 조회하십시오.")
        if subject.acct_level != 2:
            raise Invalid("원가계정과목은 2레벨 예산과목 아래에만 둘 수 있습니다.")
        if subject.is_unused:
            raise Conflict(f"예산과목 '{subject.acct_name}'은(는) 미사용입니다.")
        cost_ids = {x for (x,) in s.execute(select(CoCostAcct.acct_seq))}
        nxt = int(s.scalar(select(func.max(PjBudgetStruct.sort_no)).where(PjBudgetStruct.budget_acct_seq == subject.budget_acct_seq)) or 0)
        added = 0
        for seq in dict.fromkeys(seqs):
            ac = s.get(AcAccount, seq)
            if ac is None:
                raise NotFound("없는 계정과목입니다. 다시 조회하십시오.")
            if seq not in cost_ids:
                raise Invalid(f"계정과목 '{ac.acct_name}'은(는) 원가계정이 아니라 예산구조에 넣을 수 없습니다.")
            have = s.scalars(select(PjBudgetStruct).where(PjBudgetStruct.account_seq == seq)).first()
            if have is not None:
                where = s.get(PjBudgetAcct, have.budget_acct_seq)
                raise Conflict(f"계정과목 '{ac.acct_name}'은(는) 이미 예산과목 '{where.acct_name if where else have.budget_acct_seq}' 아래에 있습니다. "
                               "한 원가계정은 한 예산과목 아래에만 둘 수 있습니다.")
            nxt += 1
            s.add(PjBudgetStruct(budget_acct_seq=subject.budget_acct_seq, account_seq=seq, sort_no=nxt))
            added += 1
        s.flush()
        return {"message": f"예산과목 '{subject.acct_name}' 아래에 원가계정과목 {added}건을 넣었습니다."}

    def action_remove(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        picked = [r for r in rows if r.get("struct_seq")]
        if not picked:
            raise Invalid("빼려면 왼쪽 트리에서 원가계정과목을 고르십시오. 예산분류·예산과목은 프로젝트예산과목등록에서 지웁니다.")
        n = 0
        for r in picked:
            st = s.get(PjBudgetStruct, int(r["struct_seq"]))
            if st is not None:
                s.delete(st)
                n += 1
        s.flush()
        return {"message": f"원가계정과목 {n}건을 예산구조에서 뺐습니다."}

    def action_up(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        n = _move(ctx.session, rows, True)
        return {"message": "순서를 올렸습니다." if n else "더 올릴 수 없습니다."}

    def action_down(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        n = _move(ctx.session, rows, False)
        return {"message": "순서를 내렸습니다." if n else "더 내릴 수 없습니다."}
