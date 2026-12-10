"""04-07 용접재료기준등록 (MES 04 5.15절, 6.4절 `wd_consumable`, 7.7절, 8.2절).

- 입력 화면. 버튼 `신규·조회·저장·행삭제`(전체 삭제 없음). 시트 한 장(품목 하나 = 한 행).
- 조회조건: 설계서는 재료 규격·재료 분류·프로세스·형태·☐사용만을 적었고, 개요 3.1절의 첫 칸 `공장`을 앞에 더했다. 기준에는 공장 칸이 없어
  공장은 조회 결과를 거르지 않고 데이터 권한(읽기 공장)만 확인한다(12절).
- 규칙: ① 품목 하나에 기준 행 하나 ② 건조 필요면 건조 온도·시간(노출 한도가 비면 `wd.cons_exposure_hours`) ③ 불출·건조 기록이 있는 기준은
  행삭제할 수 없고 품목도 바꿀 수 없다. 품목의 품목소분류는 확인하지 않는다(12절: 시연 품목의 소분류가 `구매품(공용)`이라 `용접재료`로 막으면 등록할 수 없다).
- `wd_consumable`은 `@audited`(`__change_log__`)라 저장은 01 데이터 변경 기록에 남는다. 쓰기는 `WELDENG` 화면 권한(읽고쓰기)으로 판정한다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict
from plant_common.screen import F, Screen, ScreenContext, Sheet, screen
from plant_common.screen.save import save_rows

from ....lookups import fill_help
from ...md.screens._common import audit_cols, fill_audit
from ..cons_services import cons_has_records, cons_validate_base
from ..models import WdConsumable
from ._cons_common import need_read_plant, plant_cond, truth

PID = "04-07"

COLS = [
    F("cons_seq", "용접재료", "int", hidden=True),
    F("item_seq", "품목", "help", help="item", required=True, width=170),
    F("sfa_spec", "재료 규격(SFA)", required=True, width=100),
    F("aws_class", "재료 분류(AWS)", required=True, width=100),
    F("f_no", "F번호", required=True, width=60),
    F("a_no", "A번호", width=60),
    F("form", "형태", "code", major="4511", required=True, width=110),
    F("dia_mm", "지름(mm)", "rate", required=True, width=80),
    F("processes", "쓰는 프로세스", "multi", major="4501", required=True, width=150),
    F("brand", "브랜드", width=100),
    F("dry_required", "건조 필요", "check", width=70),
    F("dry_temp_c", "건조 온도(°C)", "int", width=90),
    F("dry_hours", "건조 시간(h)", "rate", width=90),
    F("hold_oven_temp_c", "보관 오븐 온도(°C)", "int", width=110),
    F("quiver_temp_c", "휴대 건조통 온도(°C)", "int", width=120),
    F("exposure_hours", "노출 한도(시간)", "rate", width=100),
    F("redry_max", "재건조 한도(횟수)", "int", width=110),
    F("storage_note", "보관 메모", width=160),
    F("use_yn", "사용", "check", width=50, default=True),
    *audit_cols(),
]


@screen(PID)
class ConsumableBaseScreen(Screen):
    module = "wd"
    name = "용접재료기준등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [
        plant_cond(required=False),
        F("sfa_spec", "재료 규격"),
        F("aws_class", "재료 분류"),
        F("process", "프로세스", "code", major="4501"),
        F("form", "형태", "code", major="4511"),
        F("only_use", "사용만", "check"),
    ]
    sheets = [Sheet(id="cons", label="용접재료 기준", key=["cons_seq"], columns=COLS)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond.get("plant_seq"))
        q = select(WdConsumable)
        if cond.get("sfa_spec"):
            q = q.where(WdConsumable.sfa_spec.contains(str(cond["sfa_spec"]).strip()))
        if cond.get("aws_class"):
            q = q.where(WdConsumable.aws_class.contains(str(cond["aws_class"]).strip()))
        if cond.get("process"):
            q = q.where(WdConsumable.processes.contains(cond["process"]))
        if cond.get("form"):
            q = q.where(WdConsumable.form == cond["form"])
        if truth(cond.get("only_use")):
            q = q.where(WdConsumable.use_yn == True)  # noqa: E712
        objs = list(s.scalars(q.order_by(WdConsumable.aws_class, WdConsumable.dia_mm, WdConsumable.cons_seq)))
        names = [c.name for c in COLS if c.name not in ("updated_by_nm", "updated_at")]
        rows = [{n: getattr(o, n, None) for n in names} for o in objs]
        rows = fill_help(s, rows, "item_seq", "item")
        return {"head": None, "sheets": {"cons": {"rows": fill_audit(s, rows, objs)}}}

    def save(self, ctx: ScreenContext, head, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("cons", [])

        def validate(row: dict, i: int, errs) -> None:
            cons_seq = row.get("cons_seq")
            cons_validate_base(row, s, errs, "cons", i, cons_seq=int(cons_seq) if cons_seq else None)
            if cons_seq and row.get("_state") == "U":
                old = s.get(WdConsumable, int(cons_seq))
                if old is not None and row.get("item_seq") != old.item_seq and cons_has_records(s, old.cons_seq):
                    errs.add("cons", i, "item_seq", "불출·건조 기록이 있는 기준은 품목을 바꿀 수 없습니다.")

        def before_delete(obj: WdConsumable, i: int) -> None:
            if cons_has_records(s, obj.cons_seq):
                raise Conflict(f"{obj.aws_class}: 불출·건조 기록이 있어 지울 수 없습니다. '사용'을 끄십시오.")

        save_rows(s, WdConsumable, rows, parent={}, fields=COLS, block="cons", serl=None, key=["cons_seq"], validate=validate,
                  before_delete=before_delete)
        return {"key": None, "message": "저장했습니다."}
