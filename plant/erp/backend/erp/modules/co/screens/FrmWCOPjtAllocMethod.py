"""프로젝트제조배부방법등록 (ERP 06 5.9절, 3.7절, 7.4·7.11절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가.

배부 단계 둘(1 프로젝트공통 → 프로젝트간접/직접, 2 프로젝트간접 → 프로젝트직접)마다 배부방법을 월별로 등록한다. 결산의 코스트센터 배부(7.4절)가 읽는 입력이다.

- 조회조건: 회계단위*, 원가연월*. [전월데이터복사]는 전월 배부방법을 명세째 이 달로 복사한다(이 달에 이미 있으면 막는다).
- 왼쪽 트리: 화면 틀에 트리가 없어 계층 순서의 시트(`tree`)로 둔다 — 단계 제목 → 배부처리명 노드 → `미등록 … 코스트센터` 노드. 배부처리명 노드를 고르면
  오른쪽에 머리와 명세가 열리고, 미등록 노드를 고르면 그 코스트센터 목록이 열린다. ↑ ↓ 버튼은 열려 있는 배부방법을 같은 단계 안에서 한 칸 옮긴다.
- 머리: 배부처리명*, 배부방법*(자원동인법·직접원가법·지정법). 새 방법은 [신규]로 열고 `배부단계`(머리에 둔 항목, 설계서에는 트리 위치가 대신한다)를 고른다.
- 명세: 자원동인법·직접원가법은 `rows`(보내는 코스트센터*, 원가계정과목(비우면 모든 계정과목에 일괄적용), 배부기준(자원동인법), 받는 대상범위*, 지정목록이면 받는 코스트센터),
  지정법은 `rates` 패널 `계정비율등록`(보내는 코스트센터, 원가계정과목, 받는 코스트센터, 비율). 지정법 행에 보내는 코스트센터 열을 더한 것은 6.9절의 한 행이
  (보내는, 받는, 비율)을 함께 가지기 때문이다 [자체].
- 규칙: ① 지정법 비율 합은 (보내는, 원가계정)마다 100.00000 ② 같은 (보내는, 원가계정)은 한 단계에 한 번만(같은 방법 안에서 받는 코스트센터를 나열하는 지정목록·지정법 행은 예외)
  ③ 분류전체의 받는 쪽은 결산이 풀어 쓴다 ④ 미등록 코스트센터는 결산이 환경설정 9번 기준으로 배부한다(여기서는 목록만) ⑤ 마감된 달은 고칠 수 없다.
- 보내는·받는 코스트센터의 분류는 3.7절의 단계 표를 서버가 지킨다 [자체].
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code_name
from plant_common.errors import Errors, Invalid, NotFound
from plant_common.screen import Action, ChangeLog, F, Head, Layout, Option, Screen, ScreenContext, Sheet, Tab, apply, check_updated_at, save_rows, screen

from ....lookups import fill_help
from .. import alloc_services as al
from ..models import CoAllocMethod, CoAllocMethodRow

TREE_COLS = [
    F("node_id", "노드", hidden=True),
    F("node_label", "프로젝트 제조 배부방법", readonly=True, width=300),
    F("method", "배부방법", "code", major="8008", readonly=True, width=90),
    F("node_kind", "구분", hidden=True),
    F("step_no", "단계", "int", hidden=True),
    F("method_seq", "배부방법", "int", hidden=True),
    F("depth", "깊이", "int", hidden=True),
    F("unreg_cnt", "건수", "int", hidden=True),
]
ROW_COLS = [
    F("method_seq", "배부방법", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("from_cc_seq", "보내는 코스트센터", "help", help="co_cc", required=True, width=170),
    F("cost_acct_seq", "원가계정과목", "help", help="co_cost_acct", width=210),
    F("basis_seq", "배부기준", "help", help="co_alloc_basis", width=150),
    F("to_scope", "받는 대상범위", "code", major="8009", required=True, width=110),
    F("to_cc_seq", "받는 코스트센터", "help", help="co_cc", width=170),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
RATE_COLS = [
    F("method_seq", "배부방법", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("from_cc_seq", "보내는 코스트센터", "help", help="co_cc", required=True, width=170),
    F("cost_acct_seq", "원가계정과목", "help", help="co_cost_acct", width=210),
    F("to_cc_seq", "받는 코스트센터", "help", help="co_cc", required=True, width=170),
    F("rate", "비율", "qty", required=True, width=100),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
UNREG_COLS = [
    F("cc_seq", "코스트센터", "int", hidden=True),
    F("cc_code", "코스트센터코드", readonly=True, width=120),
    F("cc_name", "코스트센터명", readonly=True, width=200),
    F("cc_class", "코스트센터분류", "code", major="8001", readonly=True, width=120),
]
HEAD_FIELDS = [
    F("method_seq", "배부방법", "int", hidden=True),
    F("acc_unit_seq", "회계단위", "int", hidden=True, key_edit=True, default="@cond.acc_unit_seq"),
    F("yyyymm", "원가연월", "yyyymm", hidden=True, key_edit=True, default="@cond.yyyymm"),
    F("step_no", "배부단계", "select", required=True, key_edit=True, width=300,
      options=[Option(value=1, label=al.STEP_TITLE[1]), Option(value=2, label=al.STEP_TITLE[2])]),
    F("alloc_name", "배부처리명", required=True, width=220),
    F("method", "배부방법", "code", major="8008", required=True, width=120),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
ALL_ACCT = "모든 계정과목에 일괄적용"


def _method_name(s, cd) -> str | None:
    n = code_name(cd, session=s)
    return n if n in al.METHODS else None


@screen("FrmWCOPjtAllocMethod")
class PjtAllocMethodScreen(Screen):
    name = "프로젝트제조배부방법등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row", "delete"]
    actions = [
        Action(id="copy_prev", label="전월데이터복사", need="rw", scope="none", send=["cond"],
               ask="전월에 등록한 프로젝트 배부방법을 이 달로 복사할까요? 바로 저장됩니다."),
        Action(id="move_up", label="↑", need="rw", scope="doc"),
        Action(id="move_down", label="↓", need="rw", scope="doc"),
    ]
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "원가연월", "yyyymm", required=True),
    ]
    layout = Layout(left=["tree"], left_width=360)
    head = Head(key=["method_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="t_rows", label="배부 명세", blocks=["rows"]),
            Tab(id="t_rates", label="계정비율등록(지정법)", blocks=["rates"]),
            Tab(id="t_unreg", label="미등록 코스트센터", blocks=["unreg"])]
    sheets = [
        Sheet(id="tree", label="배부방법 트리", key=["node_id"], columns=TREE_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="rows", label="배부 명세(자원동인법·직접원가법)", key=["method_seq", "serl"], columns=ROW_COLS),
        Sheet(id="rates", label="계정비율등록(지정법)", key=["method_seq", "serl"], columns=RATE_COLS),
        Sheet(id="unreg", label="미등록 코스트센터", key=["cc_seq"], columns=UNREG_COLS, editable=False, row_add=False, row_delete=False),
    ]
    change_log = ChangeLog(tables=["co_alloc_method", "co_alloc_method_row"], key="method_seq")

    # ---------- 조회 ----------
    def _doc(self, s, m: CoAllocMethod) -> dict:
        name = _method_name(s, m.method)
        rows = al.method_rows(s, m)
        rd = [{c.name: getattr(r, c.name, None) for c in ROW_COLS} for r in rows] if name != "지정법" else []
        td = [{c.name: getattr(r, c.name, None) for c in RATE_COLS} for r in rows] if name == "지정법" else []
        for lst in (rd, td):
            fill_help(s, lst, "from_cc_seq", "co_cc")
            fill_help(s, lst, "to_cc_seq", "co_cc")
            fill_help(s, lst, "cost_acct_seq", "co_cost_acct")
            for r in lst:
                if r.get("cost_acct_seq") is None:
                    r["cost_acct_nm"] = ALL_ACCT
        fill_help(s, rd, "basis_seq", "co_basis")
        head = {c.name: getattr(m, c.name, None) for c in HEAD_FIELDS}
        return {"head": head, "sheets": {"rows": {"rows": rd}, "rates": {"rows": td}, "unreg": {"rows": []}}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        acc, ym = int(cond["acc_unit_seq"]), cond["yyyymm"]
        if not key:
            return {"head": None, "sheets": {"tree": {"rows": al.tree_rows(s, acc, ym)}}}
        node = str(key.get("node_id") or "")
        mseq = key.get("method_seq") or (int(node[1:]) if node[:1] == "M" and node[1:].isdigit() else None)
        if mseq:
            return self._doc(s, al.get_method(s, acc, ym, int(mseq)))
        empty = {"rows": {"rows": []}, "rates": {"rows": []}, "unreg": {"rows": []}}
        if node[:1] == "U" and node[1:] in ("1", "2"):
            cs = al.unregistered_centers(s, acc, ym, int(node[1:]))
            empty["unreg"] = {"rows": [{c.name: getattr(cc, c.name, None) for c in UNREG_COLS} for cc in cs]}
        return {"head": None, "sheets": empty}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if head is None:
            raise Invalid("배부처리명과 배부방법을 입력하십시오.")
        acc, ym = head.get("acc_unit_seq"), head.get("yyyymm")
        if not acc or not ym:
            raise Invalid("회계단위와 원가연월을 먼저 정하십시오.")
        acc = int(acc)
        al.assert_method_open(s, acc, ym)
        errs = Errors()
        mname = _method_name(s, head.get("method"))
        if mname is None:
            errs.add("head", None, "method", "프로젝트 배부에는 자원동인법·직접원가법·지정법만 쓸 수 있습니다.")
        try:
            step = int(head.get("step_no"))
        except (TypeError, ValueError):
            step = 0
        if step not in al.STEP_TITLE:
            errs.add("head", None, "step_no", "배부단계를 고르십시오.")
        name = (head.get("alloc_name") or "").strip()
        if not name:
            errs.add("head", None, "alloc_name", "배부처리명은 필수 항목입니다.")
        errs.raise_if_any()

        m = s.get(CoAllocMethod, head["method_seq"]) if head.get("method_seq") else None
        if head.get("method_seq") and m is None:
            raise NotFound("배부방법이 없습니다. 다시 조회하십시오.")
        if m is not None:
            al.get_method(s, acc, ym, m.method_seq)
            check_updated_at(m, head.get("updated_at"))
            if m.step_no != step:
                raise Invalid("배부단계는 바꿀 수 없습니다. 새 배부방법을 만드십시오.", [])
        dup = s.scalar(select(func.count()).select_from(CoAllocMethod).where(
            CoAllocMethod.acc_unit_seq == acc, CoAllocMethod.yyyymm == ym, CoAllocMethod.scope == al.pjt_scope(s),
            CoAllocMethod.alloc_name == name, CoAllocMethod.method_seq != (m.method_seq if m else -1)))
        if dup:
            errs.add("head", None, "alloc_name", f"배부처리명 '{name}'이(가) 이 달에 이미 있습니다.")
        errs.raise_if_any()

        bad_block = "rows" if mname == "지정법" else "rates"
        if any(r.get("_state") in ("A", "U") for r in sheets.get(bad_block, [])):
            raise Invalid("지정법은 계정비율등록 패널에, 자원동인법·직접원가법은 배부 명세에 입력합니다.", [])
        if m is None:
            m = CoAllocMethod(acc_unit_seq=acc, yyyymm=ym, scope=al.pjt_scope(s), step_no=step)
            m.sort_no = int(s.scalar(select(func.max(CoAllocMethod.sort_no)).where(
                CoAllocMethod.acc_unit_seq == acc, CoAllocMethod.yyyymm == ym, CoAllocMethod.scope == al.pjt_scope(s),
                CoAllocMethod.step_no == step)) or 0) + 1
            apply(m, head, HEAD_FIELDS, is_new=True)
        else:
            apply(m, head, HEAD_FIELDS, is_new=False)
        m.alloc_name, m.step_no, m.acc_unit_seq, m.yyyymm = name, step, acc, ym
        s.add(m)
        s.flush()

        def after_rows(r: CoAllocMethodRow, row: dict, i: int) -> None:
            r.rate = None
            if mname == "직접원가법":
                r.basis_seq = None
            if code_name(r.to_scope, session=s) == "분류전체":
                r.to_cc_seq = None

        def after_rates(r: CoAllocMethodRow, row: dict, i: int) -> None:
            r.basis_seq = None
            r.to_scope = None

        parent = {"method_seq": m.method_seq}
        save_rows(s, CoAllocMethodRow, sheets.get("rows", []), parent=parent, fields=ROW_COLS, block="rows",
                  validate=lambda row, i, e: al.check_row(s, step, mname, row, i, "rows", e), after_apply=after_rows)
        save_rows(s, CoAllocMethodRow, sheets.get("rates", []), parent=parent, fields=RATE_COLS, block="rates",
                  validate=lambda row, i, e: al.check_row(s, step, mname, row, i, "rates", e), after_apply=after_rates)
        al.finalize_method(s, m)
        return {"key": {"method_seq": m.method_seq}, "message": "저장했습니다." + al.run_note(s, acc, ym)}

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        m = s.get(CoAllocMethod, key.get("method_seq"))
        if m is None:
            raise NotFound("배부방법이 없습니다. 다시 조회하십시오.")
        al.assert_method_open(s, m.acc_unit_seq, m.yyyymm)
        for r in al.method_rows(s, m):
            s.delete(r)
        s.flush()
        s.delete(m)
        s.flush()
        return {"message": "삭제했습니다." + al.run_note(s, m.acc_unit_seq, m.yyyymm)}

    # ---------- 처리 ----------
    def action_copy_prev(self, ctx: ScreenContext, key, rows, params) -> dict:
        c = ctx.cond or {}
        if not (c.get("acc_unit_seq") and c.get("yyyymm")):
            raise Invalid("회계단위·원가연월을 먼저 정하십시오.")
        n = al.copy_prev_methods(ctx.session, int(c["acc_unit_seq"]), c["yyyymm"])
        return {"message": f"전월 배부방법 {n}건을 복사했습니다."}

    def _move(self, ctx: ScreenContext, key, delta: int) -> dict:
        s = ctx.session
        mseq = (key or {}).get("method_seq")
        m = s.get(CoAllocMethod, mseq) if mseq else None
        if m is None:
            raise Invalid("순서를 옮길 배부방법을 먼저 여십시오.")
        if not al.move_method(s, m, delta):
            return {"message": "이미 맨 위입니다." if delta < 0 else "이미 맨 아래입니다."}
        return {"message": "순서를 옮겼습니다."}

    def action_move_up(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._move(ctx, key, -1)

    def action_move_down(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._move(ctx, key, 1)
