"""공정별검사항목등록 (ERP 04 5.2.2절) — 왼쪽 목록(공정검사여부가 켜진 공정) + 오른쪽 시트(그 공정의 검사항목). 견본: `FrmWSYMinorCode`.

- 왼쪽 시트 `proc`(`select_query`, 읽기 전용): 공정검사여부가 켜진 공정. 조회조건 공정으로 좁힌다. 행을 고르면 `key={proc_seq}`, `from="proc"`로
  다시 조회해 머리와 오른쪽 시트(`item`)만 준다.
- 오른쪽 시트: 순서, 검사항목*, 검사주체*, 입회구분, 필수여부, 비고. 키는 (공정, 검사항목, 검사주체)라 같은 공정·검사항목에 주체가 둘 이상일 수 있다
  (6.2절 2026-12-09, 7.6절). 검사항목·검사주체는 새 행에서만 고친다(바꾸려면 행을 지우고 새로 넣는다).
- 규칙: 공정검사여부가 꺼진 공정은 고를 수 없다. 공정검사 체크가 된 사용 중 검사항목만 고른다. 입회가 포기될 수 있는 외부 주체(검사주체가 자체가
  아니고 입회구분이 W·SW)는 필수 검사항목으로 둘 수 없다(운영 규칙: 포기되면 7.6절 판정이 `미완료`에 머문다). 필수로 두는 외부 주체는 포기할 수
  없는 H 점의 주체다.
- 저장은 IF-MES-01 `proc-insp-items`를 쌓는다. 공정 하나와 그 검사항목 목록 전부를 한 행으로 보낸다(받는 쪽이 빠진 항목을 지운다). 목록이 비어도 보낸다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import ChangeLog, F, Head, Layout, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...pd.models import PdProc
from ..interfaces.master import enqueue_proc_insp_items
from ..models import QcInspItem, QcProcInspItem

PROC_COLS = [
    F("proc_seq", "공정", "int", hidden=True),
    F("proc_cd", "공정코드", readonly=True, width=80),
    F("proc_name", "공정명", readonly=True, width=160),
]
ITEM_COLS = [
    F("sort_no", "순서", "int", width=60),
    F("insp_item_seq", "검사항목", "help", help="insp_item", required=True, key_edit=True, width=170),
    F("insp_party", "검사주체", "code", major="6032", required=True, key_edit=True, width=100),
    F("witness_kind", "입회구분", "code", major="6033", width=80),
    F("is_required", "필수여부", "check", default=False, width=70),
    F("remark", "비고", width=200),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWQCProcInspItem")
class ProcInspItemScreen(Screen):
    name = "공정별검사항목등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    layout = Layout(left=["proc"], left_width=320)
    cond = [F("proc_seq", "공정", "help", help="proc")]
    head = Head(key=["proc_seq"], fields=[
        F("proc_seq", "공정", "int", hidden=True),
        F("proc_cd", "공정코드", readonly=True),
        F("proc_name", "공정명", readonly=True),
    ])
    sheets = [
        Sheet(id="proc", label="공정", key=["proc_seq"], columns=PROC_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="item", label="공정별 검사항목", key=["insp_item_seq", "insp_party"], columns=ITEM_COLS),
    ]
    change_log = ChangeLog(tables=["qc_proc_insp_item"], key="proc_seq")

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            q = select(PdProc).where(PdProc.is_proc_insp == True).order_by(PdProc.sort_no, PdProc.proc_cd)  # noqa: E712
            if cond.get("proc_seq"):
                q = q.where(PdProc.proc_seq == cond["proc_seq"])
            return {"head": None, "sheets": {"proc": {"rows": [{c.name: getattr(p, c.name) for c in PROC_COLS} for p in s.scalars(q)]}}}
        p = s.get(PdProc, key.get("proc_seq"))
        if p is None:
            raise NotFound("공정이 없습니다.")
        q = select(QcProcInspItem).where(QcProcInspItem.proc_seq == p.proc_seq).order_by(
            QcProcInspItem.sort_no, QcProcInspItem.insp_item_seq, QcProcInspItem.insp_party)
        rows = [{c.name: getattr(r, c.name) for c in ITEM_COLS} for r in s.scalars(q)]
        fill_help(s, rows, "insp_item_seq", "insp_item")
        return {"head": {"proc_seq": p.proc_seq, "proc_cd": p.proc_cd, "proc_name": p.proc_name}, "sheets": {"item": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("item", [])
        if not any(r.get("_state") in ("A", "U", "D") for r in rows):
            return {"key": {"proc_seq": (head or {}).get("proc_seq")}, "message": "바뀐 내용이 없습니다."}
        p = s.get(PdProc, (head or {}).get("proc_seq")) if head and head.get("proc_seq") else None
        if p is None:
            raise Invalid("왼쪽에서 공정을 먼저 고르십시오.")
        if not p.is_proc_insp:
            raise Conflict(f"공정 {p.proc_cd}은(는) 공정검사여부가 꺼져 있어 공정별검사항목을 둘 수 없습니다.")
        own = code("6032", "자체", session=s)
        waivable = {code("6033", "W", session=s), code("6033", "SW", session=s)}
        seen: set[tuple[int, str]] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            st = row.get("_state")
            cur = s.get(QcProcInspItem, (p.proc_seq, row.get("insp_item_seq"), row.get("insp_party"))) if st == "U" else None
            it = s.get(QcInspItem, row.get("insp_item_seq")) if row.get("insp_item_seq") else None
            if row.get("insp_item_seq"):
                if it is None:
                    errs.add("item", i, "insp_item_seq", "없는 검사항목입니다.")
                elif cur is None and not it.is_process:
                    errs.add("item", i, "insp_item_seq", f"검사항목 {it.insp_item_cd}은(는) 공정검사로 체크되어 있지 않습니다.")
                elif cur is None and not it.use_yn:
                    errs.add("item", i, "insp_item_seq", f"사용하지 않는 검사항목입니다({it.insp_item_cd}).")
            if st == "A" and row.get("insp_item_seq") and row.get("insp_party"):
                pair = (row["insp_item_seq"], row["insp_party"])
                if pair in seen or s.get(QcProcInspItem, (p.proc_seq, *pair)) is not None:
                    errs.add("item", i, "insp_party", "같은 공정·검사항목·검사주체가 이미 있습니다.")
                seen.add(pair)
            # 저장될 값으로 본다: 고치는 행은 요청에 없는 칸을 기존 값으로 채운다
            req = row.get("is_required") if (st != "U" or "is_required" in row) else (cur.is_required if cur else None)
            party = row.get("insp_party") or (cur.insp_party if cur else None)
            wk = row.get("witness_kind") if (st != "U" or "witness_kind" in row) else (cur.witness_kind if cur else None)
            if req and party and party != own and wk in waivable:
                errs.add("item", i, "is_required",
                         "입회가 포기될 수 있는 외부 주체(입회구분 W·SW)는 필수 검사항목으로 둘 수 없습니다. 필수로 두려면 H 점으로 하십시오.")

        save_rows(s, QcProcInspItem, rows, parent={"proc_seq": p.proc_seq}, fields=ITEM_COLS, block="item", serl=None,
                  key=["insp_item_seq", "insp_party"], validate=validate)
        enqueue_proc_insp_items(s, p)
        return {"key": {"proc_seq": p.proc_seq}, "message": "저장했습니다."}
