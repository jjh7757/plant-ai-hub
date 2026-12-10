"""04-17 P번호대응등록 (MES 04 5.25절, 3.4절, 6.2절) — 설정 화면.

재질(01 `md_item.material`과 같은 글)과 P번호·그룹번호의 대응. 값은 용접관리가 코드 표를 보고 넣고 시스템은 표를 판단하지 않는다(1.3절).

- 조회조건 ☐대응 없는 재질만: 01 품목의 재질 중 이 표에 없는(또는 사용 중지인) 값을 보여 준다. 그 줄에 P번호를 넣고 저장하면 대응이 생긴다.
- 규칙: ③ 바꾸면 그 재질을 모재로 쓰는 `미착수` 이음의 P번호를 다시 채우고 WPS 조합과 다시 대조해 맞지 않는 이음을 목록으로 보인다
  (`wps_services.pno_recheck`, 저장은 막지 않고 응답 메시지에 목록). 쓰는 이음이 있는 재질은 지울 수 없다(409, 사용 안 함으로 바꾼다).
  ④ 바꾼 내용은 01 데이터 변경 기록(`wd_pno_map`, 모델의 `__change_log__`). 기능 `WD.JOINT.EDIT`.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors
from plant_common.screen import F, Screen, ScreenContext, Sheet, save_rows, screen

from .. import wps_services as ws
from ..models import WdPnoMap
from ._common import audit_cols, fill_audit, require_func, truth

PID = "04-17"

MAP_COLS = [
    F("pno_seq", "대응", "int", hidden=True),
    F("material", "재질", required=True, key_edit=True, width=160),
    F("spec_text", "규격 설명", width=200),
    F("p_no", "P번호", required=True, width=70),
    F("group_no", "그룹번호", width=70),
    F("use_yn", "사용", "check", default=True, width=50),
    F("remark", "비고", width=240),
    F("item_count", "쓰는 품목 수", "int", readonly=True, width=90),
    *audit_cols(),
]


@screen(PID)
class PnoMapScreen(Screen):
    module = "wd"
    name = "P번호대응등록"
    kind = "설정"
    buttons = ["query", "save", "delete_row"]
    cond = [F("material", "재질"), F("p_no", "P번호"), F("only_unmapped", "대응 없는 재질만", "check")]
    sheets = [Sheet(id="map", label="재질과 P번호", key=["pno_seq"], columns=MAP_COLS)]

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        mat = (cond.get("material") or "").strip()
        if truth(cond.get("only_unmapped")):
            rows = [{"pno_seq": None, "material": u["material"], "spec_text": "", "p_no": None, "group_no": None, "use_yn": True, "remark": "",
                     "item_count": u["item_count"]}
                    for u in ws.pno_unmapped_materials(session=s) if not mat or mat in u["material"]]
            return {"sheets": {"map": {"rows": rows}}}
        q = select(WdPnoMap).order_by(WdPnoMap.material)
        if mat:
            q = q.where(WdPnoMap.material.contains(mat))
        if cond.get("p_no"):
            q = q.where(WdPnoMap.p_no == cond["p_no"].strip().upper())
        objs = list(s.scalars(q))
        counts = ws.pno_item_counts([o.material for o in objs], session=s)
        rows = [{**{c.name: getattr(o, c.name) for c in MAP_COLS if hasattr(o, c.name)}, "item_count": counts.get(o.material, 0)} for o in objs]
        return {"sheets": {"map": {"rows": fill_audit(s, rows, objs)}}}

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        require_func(ctx, ws.FN_JOINT_EDIT, "P번호 대응 변경")
        rows = sheets.get("map") or []
        for r in rows:  # 대응 없는 재질 목록에서 온 줄은 아직 행이 없다 → 추가
            if r.get("_state") == "U" and not r.get("pno_seq"):
                r["_state"] = "A"
        existing = {m.material: m.pno_seq for m in s.scalars(select(WdPnoMap))}
        seen: set[str] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            mat = (row.get("material") or "").strip()
            own = int(row["pno_seq"]) if row.get("pno_seq") else None
            if not mat:
                errs.add("map", i, "material", "재질은 필수 항목입니다.")
            elif existing.get(mat) not in (None, own) or mat in seen:
                errs.add("map", i, "material", f"이미 있는 재질입니다: {mat}")
            seen.add(mat)
            if not (row.get("p_no") or "").strip():
                errs.add("map", i, "p_no", "P번호는 필수 항목입니다.")

        def after_apply(obj: WdPnoMap, row: dict, i: int) -> None:
            obj.material = (obj.material or "").strip()
            obj.p_no = (obj.p_no or "").strip().upper()
            obj.group_no = (obj.group_no or "").strip().upper() or None
            obj.spec_text, obj.remark = (obj.spec_text or "").strip(), (obj.remark or "").strip()
            obj.use_yn = bool(obj.use_yn) if obj.use_yn is not None else True

        def before_delete(obj: WdPnoMap, i: int) -> None:
            if ws.joints_by_base_material(obj.material, session=s):
                raise Conflict(f"재질 {obj.material}을(를) 모재로 쓰는 이음이 있어 지울 수 없습니다. 사용 안 함으로 바꾸십시오.")

        saved = save_rows(s, WdPnoMap, rows, parent={}, fields=MAP_COLS, block="map", serl=None, key=["pno_seq"], validate=validate,
                          after_apply=after_apply, before_delete=before_delete)
        bad: list[dict] = []
        for m in dict.fromkeys(o.material for o in saved):  # 규칙 ③: 바뀐 재질을 모재로 쓰는 미착수 이음을 다시 대조
            bad += ws.pno_recheck(m, session=s)
        msg = "저장했습니다."
        if bad:
            msg += f" 다시 대조한 결과 WPS 조합과 맞지 않는 미착수 이음 {len(bad)}건: " + ", ".join(b["joint_no"] for b in bad[:10])
            if len(bad) > 10:
                msg += f" 외 {len(bad) - 10}건"
        return {"key": None, "message": msg}
