"""공정흐름유형등록 (ERP 04 5.1.2절) — 왼쪽 목록(유형·차수) + 오른쪽 시트(공정 순서). 견본: `sy/screens/FrmWSYMinorCode.py`.

- 왼쪽 시트 `type`(`select_query`): 공정흐름유형코드*, 공정흐름유형명*, 공정흐름차수*, 공정흐름차수명, 사용여부. 키는 (유형코드, 차수)라
  저장 전의 새 행도 오른쪽 머리의 키로 가리킬 수 있다. 행을 고르면 `key={routing_cd, routing_rev}`, `from="type"`으로 다시 조회하고
  머리와 오른쪽 시트(`step`)만 준다.
- 오른쪽 시트 `step`: 순서*, 공정*(코드도움), 공정명, 최종공정여부, 비고. 저장 요청의 머리가 어느 유형·차수의 순서인지를 가리킨다.
- 규칙: 한 차수의 마지막 순서 행이 최종공정이다(저장이 자동으로 켜고 나머지는 끈다). 작업지시가 만들어진 차수의 순서는 고치지 않고
  [차수등록]으로 새 차수를 만든다(순서 저장·삭제 거절). 품목·계획·작업지시 등이 쓰는 유형·차수는 지우지 않는다. 사용하지 않는 공정은 새로 고를 수 없다.
- [차수등록](`add_rev`): 고른 유형의 다음 차수(두 자리)를 만들고 순서를 그대로 복사한다.
- 저장·차수등록은 IF-MES-01 `routings`(유형·차수 하나와 순서 목록 전부를 한 행)를 쌓는다. 지운 차수는 보낸 적이 있을 때만 `deleted`.
"""

from __future__ import annotations

import re

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import Action, ChangeLog, F, Head, Layout, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ..interfaces.master import enqueue_deleted, enqueue_routing, routing_key
from ..models import PdProc, PdRoutingStep, PdRoutingType
from ..services import next_routing_rev, used_in

TYPE_COLS = [
    F("routing_seq", "공정흐름유형", "int", hidden=True),
    F("routing_cd", "공정흐름유형코드", required=True, key_edit=True, width=110),
    F("routing_name", "공정흐름유형명", required=True, width=150),
    F("routing_rev", "공정흐름차수", required=True, key_edit=True, width=80),
    F("rev_name", "공정흐름차수명", width=140),
    F("use_yn", "사용여부", "check", default=True, width=70),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
STEP_COLS = [
    F("step_no", "순서", "int", required=True, key_edit=True, width=60),
    F("proc_seq", "공정", "help", help="proc", required=True, width=110),
    F("proc_nm", "공정명", readonly=True, width=140),
    F("is_last", "최종공정여부", "check", readonly=True, width=90),
    F("remark", "비고", width=200),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
LOCK_MSG = "작업지시가 만들어진 차수는 고칠 수 없습니다. [차수등록]으로 새 차수를 만드십시오."


def _find(s, cd: str, rev: str) -> PdRoutingType | None:
    return s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == cd, PdRoutingType.routing_rev == rev)).first()


def _steps(s, routing_seq: int) -> list[PdRoutingStep]:
    return list(s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == routing_seq).order_by(PdRoutingStep.step_no)))


def mark_last(s, routing_seq: int) -> None:
    """마지막 순서의 행만 최종공정으로 둔다(5.1.2절)."""
    steps = _steps(s, routing_seq)
    for i, st in enumerate(steps):
        last = i == len(steps) - 1
        if bool(st.is_last) != last:
            st.is_last = last
    s.flush()


@screen("FrmWPDRouting")
class RoutingScreen(Screen):
    name = "공정흐름유형등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    actions = [Action(id="add_rev", label="차수등록", need="rw", scope="doc", ask="고른 공정흐름유형의 새 차수를 만들겠습니까?",
                      params=[F("rev_name", "공정흐름차수명")])]
    layout = Layout(left=["type"], left_width=520)
    cond = [F("routing_name", "공정흐름유형명"),
            F("use_yn", "사용여부", "select", options=[{"value": "1", "label": "사용"}, {"value": "0", "label": "미사용"}])]
    head = Head(key=["routing_cd", "routing_rev"], fields=[
        F("routing_seq", "공정흐름유형", "int", hidden=True),
        F("routing_cd", "공정흐름유형코드", readonly=True),
        F("routing_name", "공정흐름유형명", readonly=True),
        F("routing_rev", "공정흐름차수", readonly=True),
    ])
    sheets = [
        Sheet(id="type", label="공정흐름유형", key=["routing_cd", "routing_rev"], columns=TYPE_COLS, select_query=True),
        Sheet(id="step", label="공정 순서", key=["step_no"], columns=STEP_COLS),
    ]
    change_log = ChangeLog(tables=["pd_routing_type", "pd_routing_step"], key="routing_seq")

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            q = select(PdRoutingType).order_by(PdRoutingType.routing_cd, PdRoutingType.routing_rev)
            if cond.get("routing_name"):
                q = q.where(PdRoutingType.routing_name.contains(cond["routing_name"]))
            if cond.get("use_yn") not in (None, ""):
                q = q.where(PdRoutingType.use_yn == (str(cond["use_yn"]) in ("1", "True", "true")))
            rows = [{c.name: getattr(r, c.name) for c in TYPE_COLS} for r in s.scalars(q)]
            return {"head": None, "sheets": {"type": {"rows": rows}}}
        r = _find(s, str(key.get("routing_cd")), str(key.get("routing_rev")))
        if r is None:
            raise NotFound("공정흐름유형·차수가 없습니다.")
        rows = [{"step_no": st.step_no, "proc_seq": st.proc_seq, "is_last": bool(st.is_last), "remark": st.remark,
                 "updated_at": st.updated_at} for st in _steps(s, r.routing_seq)]
        fill_help(s, rows, "proc_seq", "proc")
        head = {"routing_seq": r.routing_seq, "routing_cd": r.routing_cd, "routing_name": r.routing_name,
                "routing_rev": r.routing_rev}
        return {"head": head, "sheets": {"step": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        type_rows = sheets.get("type", [])
        step_rows = [r for r in sheets.get("step", []) if r.get("_state") in ("A", "U", "D")]
        seen: set[tuple[str, str]] = set()

        def validate_type(row: dict, i: int, errs: Errors) -> None:
            cd, rev = str(row.get("routing_cd") or "").strip(), str(row.get("routing_rev") or "").strip()
            if row.get("_state") == "A":
                if rev and not re.fullmatch(r"\d{2}", rev):
                    errs.add("type", i, "routing_rev", "공정흐름차수는 01부터 시작하는 두 자리 숫자입니다.")
                elif cd and rev:
                    if (cd, rev) in seen or _find(s, cd, rev) is not None:
                        errs.add("type", i, "routing_cd", f"공정흐름유형 {cd} 차수 {rev}가 이미 있습니다.")
                    seen.add((cd, rev))

        def before_delete_type(r: PdRoutingType, i: int) -> None:
            used = used_in(s, "routing_seq", r.routing_seq, exclude=("pd_routing_step",))
            if used:
                raise Conflict(f"공정흐름유형 {r.routing_cd} 차수 {r.routing_rev}은(는) {used}에 쓰여 지울 수 없습니다. 사용여부를 끄십시오.")
            for st in _steps(s, r.routing_seq):
                s.delete(st)
            enqueue_deleted(s, "routings", routing_key(r), {"routing_cd": r.routing_cd, "routing_rev": r.routing_rev},
                            src=("pd_routing_type", r.routing_seq))

        touched: dict[int, PdRoutingType] = {}
        saved = save_rows(s, PdRoutingType, type_rows, parent={}, fields=TYPE_COLS, block="type", serl=None,
                          key=["routing_seq"], validate=validate_type, before_delete=before_delete_type)
        for r in saved:
            touched[r.routing_seq] = r

        if step_rows:
            hr = _find(s, str(head.get("routing_cd") or ""), str(head.get("routing_rev") or "")) if head else None
            if hr is None:
                raise Invalid("공정 순서를 저장하려면 왼쪽에서 공정흐름유형·차수를 먼저 고르십시오.")
            if used_in(s, "routing_seq", hr.routing_seq, only=("pd_workorder",)):
                raise Conflict(LOCK_MSG)
            existing = {st.step_no for st in _steps(s, hr.routing_seq)}
            gone = {r.get("step_no") for r in step_rows if r["_state"] == "D"}
            added: set[int] = set()

            def validate_step(row: dict, i: int, errs: Errors) -> None:
                if row.get("_state") == "A" and row.get("step_no") is not None:
                    n = row["step_no"]
                    if (n in existing and n not in gone) or n in added:
                        errs.add("step", i, "step_no", f"순서 {n}이(가) 이미 있습니다.")
                    added.add(n)
                if row.get("_state") in ("A", "U") and row.get("proc_seq"):
                    p = s.get(PdProc, row["proc_seq"])
                    old = s.get(PdRoutingStep, (hr.routing_seq, row.get("step_no"))) if row["_state"] == "U" else None
                    if p is None:
                        errs.add("step", i, "proc_seq", "없는 공정입니다.")
                    elif not p.use_yn and (old is None or old.proc_seq != p.proc_seq):
                        errs.add("step", i, "proc_seq", f"사용하지 않는 공정입니다({p.proc_cd}).")

            save_rows(s, PdRoutingStep, step_rows, parent={"routing_seq": hr.routing_seq}, fields=STEP_COLS, block="step",
                      serl=None, key=["step_no"], validate=validate_step)
            mark_last(s, hr.routing_seq)
            touched[hr.routing_seq] = hr

        for r in touched.values():
            enqueue_routing(s, r)
        key = {"routing_cd": head.get("routing_cd"), "routing_rev": head.get("routing_rev")} if head else None
        return {"key": key, "message": "저장했습니다."}

    # ---------- [차수등록] ----------
    def action_add_rev(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        src_key = key or (rows[0] if rows else None)
        src = _find(s, str(src_key.get("routing_cd")), str(src_key.get("routing_rev"))) if src_key else None
        if src is None:
            raise Invalid("왼쪽에서 차수를 만들 공정흐름유형을 먼저 고르십시오.")
        rev = next_routing_rev(s, src.routing_cd)
        new = PdRoutingType(routing_cd=src.routing_cd, routing_name=src.routing_name, routing_rev=rev,
                            rev_name=params.get("rev_name") or f"{src.routing_name} {rev}차", use_yn=True)
        s.add(new)
        s.flush()
        for st in _steps(s, src.routing_seq):
            s.add(PdRoutingStep(routing_seq=new.routing_seq, step_no=st.step_no, proc_seq=st.proc_seq, is_last=st.is_last,
                                remark=st.remark))
        s.flush()
        enqueue_routing(s, new)
        return {"message": f"{new.routing_cd}의 {rev}차를 만들었습니다(순서 복사).",
                "result": {"routing_cd": new.routing_cd, "routing_rev": rev}}
