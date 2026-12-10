"""04-06 게이트 점검 기준 관리 (설계서 04 3.3·5.5절, 8.1절) — 설정 > 게이트 점검 기준 관리. 메뉴 `SET08`(시스템 관리자·PMO만).

왼쪽: 표준 STAGE 목록(02 `wb_stage`의 순서·STAGE 이름·게이트 코드·게이트 이름, 행을 고르면 오른쪽). 오른쪽: 고른 STAGE의 체크리스트 항목 표(`items`).
저장 요청의 머리 `stage_seq`가 어느 STAGE의 항목인지 정한다(새 행의 `stage_seq`는 머리 값이다). 버튼: 행 추가·삭제·저장(틀의 기본), `up`·`down`(위로·아래로).

규칙 [자체]: 이미 게이트에 복사된 항목(`gr_check.tmpl_seq`가 가리키는 항목)은 지우지 않고 `사용` 해제만 한다(409). 고친 내용은 새로 만들어지는 게이트부터 쓴다
(이미 만든 게이트의 점검 항목은 바뀌지 않는다). 순번은 서버가 매기고 위로·아래로가 바꾼다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import Action, F, Head, Layout, Option, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ...pj.models import WbStage
from ..models import GrCheck, GrCheckTmpl

REF = [Option(value=v, label=l) for v, l in (("NONE", "없음"), ("PROC", "조달 현황"), ("NCR", "NCR"), ("COST", "비용현황"), ("ISSUE", "이슈"),
                                               ("RISK", "리스크"), ("DELIV", "산출물"))]
STAGE_COLS = [F("stage_seq", "STAGE", "int", hidden=True), F("stage_order", "순서", "int", readonly=True, width=50),
              F("stage_name", "STAGE", readonly=True, width=120), F("gate_code", "게이트 코드", readonly=True, width=80),
              F("gate_name", "게이트 이름", readonly=True, width=120)]
ITEM_COLS = [
    F("tmpl_seq", "항목", "int", hidden=True), F("stage_seq", "STAGE", "int", hidden=True, default="@head.stage_seq"),
    F("sort_no", "순번", "int", readonly=True, width=50), F("area_cd", "평가 영역", "code", major="4004", required=True, width=90),
    F("item_name", "점검 항목", required=True, width=220), F("criteria", "점검 기준", width=300),
    F("ref_src", "참고값 출처", "select", options=REF, width=100, default="NONE"), F("is_required", "필수", "check", width=50),
    F("is_used", "사용", "check", width=50, default=True), F("copied", "게이트에 복사됨", "check", readonly=True, width=90),
]


@screen("04-06")
class GateCriteriaScreen(PmsScreen):
    module = "gr"
    menu_cd = "SET08"
    in_menu = True
    name = "게이트 점검 기준 관리"
    kind = "설정"
    buttons = ["query", "save"]
    layout = Layout(left=["stages"], left_width=420)
    head = Head(key=["stage_seq"], fields=[F("stage_seq", "STAGE", "int", hidden=True), F("stage_name", "STAGE", readonly=True),
                                           F("gate_text", "게이트", readonly=True)])
    sheets = [Sheet(id="stages", label="표준 STAGE", key=["stage_seq"], columns=STAGE_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
              Sheet(id="items", label="점검 항목", key=["tmpl_seq"], columns=ITEM_COLS)]
    actions = [Action(id="up", label="위로", need="rw", scope="rows"), Action(id="down", label="아래로", need="rw", scope="rows")]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            stages = list(s.scalars(select(WbStage).order_by(WbStage.stage_order, WbStage.stage_seq)))
            return {"head": None, "sheets": {"stages": {"rows": [
                {"stage_seq": w.stage_seq, "stage_order": w.stage_order, "stage_name": w.stage_name, "gate_code": w.gate_code, "gate_name": w.gate_name}
                for w in stages]}}}
        w = self._stage(s, key.get("stage_seq"))
        return {"head": {"stage_seq": w.stage_seq, "stage_name": w.stage_name, "gate_text": f"{w.gate_code} {w.gate_name}"},
                "sheets": {"items": {"rows": self._items(s, w.stage_seq)}}}

    @staticmethod
    def _stage(s, seq) -> WbStage:
        w = s.get(WbStage, int(seq)) if seq else None
        if w is None:
            raise NotFound("STAGE를 찾을 수 없습니다. 왼쪽에서 고르십시오.")
        return w

    @staticmethod
    def _items(s, stage_seq: int) -> list[dict]:
        rows = list(s.scalars(select(GrCheckTmpl).where(GrCheckTmpl.stage_seq == stage_seq).order_by(GrCheckTmpl.sort_no, GrCheckTmpl.tmpl_seq)))
        copied = {r for r in s.scalars(select(GrCheck.tmpl_seq).where(GrCheck.tmpl_seq.in_([r.tmpl_seq for r in rows] or [-1])).distinct())}
        return [{"tmpl_seq": r.tmpl_seq, "stage_seq": r.stage_seq, "sort_no": r.sort_no, "area_cd": r.area_cd, "item_name": r.item_name, "criteria": r.criteria,
                 "ref_src": r.ref_src, "is_required": bool(r.is_required), "is_used": bool(r.is_used), "copied": r.tmpl_seq in copied} for r in rows]

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        w = self._stage(s, (head or {}).get("stage_seq"))
        errs = Errors()
        valid_ref = {o.value for o in REF}
        done = 0
        for i, r in enumerate(sheets.get("items", [])):
            st = r.get("_state")
            if st == "D":
                t = s.get(GrCheckTmpl, int(r.get("tmpl_seq") or 0))
                if t is None or t.stage_seq != w.stage_seq:
                    continue
                if s.scalar(select(func.count()).select_from(GrCheck).where(GrCheck.tmpl_seq == t.tmpl_seq)):
                    raise Conflict("이미 게이트에 복사된 항목은 지우지 않고 사용 해제만 합니다.")
                s.delete(t)
                done += 1
                continue
            if st not in ("A", "U"):
                continue
            ref = r.get("ref_src") or "NONE"
            if ref not in valid_ref:
                errs.add("items", i, "ref_src", "참고값 출처가 맞지 않습니다.")
                continue
            vals = dict(area_cd=r.get("area_cd"), item_name=(r.get("item_name") or "").strip()[:200], criteria=(r.get("criteria") or None) and str(r["criteria"])[:500],
                        ref_src=ref, is_required=bool(r.get("is_required")), is_used=bool(r.get("is_used", True)))
            if st == "A":
                top = s.scalar(select(func.max(GrCheckTmpl.sort_no)).where(GrCheckTmpl.stage_seq == w.stage_seq)) or 0
                s.add(GrCheckTmpl(stage_seq=w.stage_seq, sort_no=top + 1, **vals))
            else:
                t = s.get(GrCheckTmpl, int(r.get("tmpl_seq") or 0))
                if t is None or t.stage_seq != w.stage_seq:
                    raise NotFound("점검 항목을 찾을 수 없습니다. 다시 조회하십시오.")
                for k, v in vals.items():
                    setattr(t, k, v)
            s.flush()
            done += 1
        errs.raise_if_any("입력값을 확인하십시오.")
        return {"key": {"stage_seq": w.stage_seq}, "message": f"저장했습니다({done}건)."}

    # ---------- 위로·아래로 ----------
    def _move(self, ctx, rows, step: int) -> dict:
        s = ctx.session
        if not rows or rows[0].get("tmpl_seq") is None:
            raise Invalid("옮길 항목을 고르십시오.")
        t = s.get(GrCheckTmpl, int(rows[0]["tmpl_seq"]))
        if t is None:
            raise NotFound("점검 항목을 찾을 수 없습니다.")
        order = list(s.scalars(select(GrCheckTmpl).where(GrCheckTmpl.stage_seq == t.stage_seq).order_by(GrCheckTmpl.sort_no, GrCheckTmpl.tmpl_seq)))
        i = next(k for k, x in enumerate(order) if x.tmpl_seq == t.tmpl_seq)
        j = i + step
        if 0 <= j < len(order):
            order[i], order[j] = order[j], order[i]
        for n, x in enumerate(order, start=1):
            x.sort_no = n
        s.flush()
        return {"message": "순서를 바꿨습니다.", "key": {"stage_seq": t.stage_seq}}

    def action_up(self, ctx, key, rows, params):
        return self._move(ctx, rows, -1)

    def action_down(self, ctx, key, rows, params):
        return self._move(ctx, rows, 1)


_ = code
