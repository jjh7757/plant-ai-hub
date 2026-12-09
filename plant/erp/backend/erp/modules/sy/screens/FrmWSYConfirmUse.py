"""확정기능사용여부 (ERP 01 5.31절, 4.5절).

- 행은 시스템 대분류 1020(확정대상업무)의 소분류로 정해진다. 행을 더하거나 지우지 않는다(요청에 `A`·`D`가 오면 거절).
  1020에 소분류가 새로 생겼는데 이 표에 행이 없으면 조회에 꺼진 상태로 나오고, 저장하면 행이 생긴다.
- 끄면 그 업무의 새 문서는 저장 즉시 확정된다. 이미 확정된 문서는 그대로 둔다(저장·확정 처리는 각 업무 화면의 몫이다).
- 켜고 끈 기록은 데이터 변경 기록(`sy_confirm_use`)에 남긴다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.audit import log_change
from plant_common.codes import code_name, codes_of
from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, screen

from ..models import SyConfirmUse

COLS = [
    F("confirm_target", "확정대상업무", "code", major="1020", readonly=True, width=180),
    F("owner_doc", "담당 문서", readonly=True, width=80),
    F("use_yn", "확정기능사용여부", "check", width=110),
    F("remark", "비고", width=300),
]


@screen("FrmWSYConfirmUse")
class ConfirmUseScreen(Screen):
    name = "확정기능사용여부"
    kind = "입력"
    buttons = ["query", "save"]
    change_log = ChangeLog(tables=["sy_confirm_use"], key="confirm_target")
    sheets = [Sheet(id="sheet1", label="확정대상업무", key=["confirm_target"], columns=COLS, row_add=False,
                    row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        have = {r.confirm_target: r for r in ctx.session.scalars(select(SyConfirmUse))}
        rows = []
        for c in codes_of("1020"):
            r = have.get(c["code"])
            rows.append({"confirm_target": c["code"], "owner_doc": r.owner_doc if r else None,
                         "use_yn": bool(r and r.use_yn), "remark": r.remark if r else None})
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("sheet1", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Conflict("확정대상업무 행은 시스템 대분류 1020이 정합니다. 행을 더하거나 지울 수 없습니다.")
            if st != "U":
                continue
            target = r.get("confirm_target")
            if not target or not str(target).startswith("1020") or code_name(target) is None:
                errs.add("sheet1", i, "confirm_target", "확정대상업무(대분류 1020)가 아닙니다.")
                continue
            cur = s.get(SyConfirmUse, target)
            use, remark = bool(r.get("use_yn")), r.get("remark")
            if cur is None:
                s.add(SyConfirmUse(confirm_target=target, use_yn=use, remark=remark))  # 담당 문서는 회색 칸이라 요청 값을 받지 않는다
                s.flush()
                log_change("sy_confirm_use", target, "추가", {"use_yn": [None, use]}, session=s)
                n += 1
                continue
            diff = {}
            if bool(cur.use_yn) != use:
                diff["use_yn"] = [bool(cur.use_yn), use]
            if (cur.remark or None) != (remark or None):
                diff["remark"] = [cur.remark, remark]
            if diff:
                cur.use_yn, cur.remark = use, remark
                s.flush()
                log_change("sy_confirm_use", target, "수정", diff, session=s)
                n += 1
        errs.raise_if_any()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}
