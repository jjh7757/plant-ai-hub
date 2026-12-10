"""업무마감 (ERP 05 5.19절, 7.5절) — 프로세스 메뉴 `ACC-001` [결산] 회계결산.

- 조회조건: 회계단위*, 마감연월*. 시트(위): 구매/외주마감·영업매출마감·생산실적마감·물류(수불)마감·회계비용전표마감 다섯 행 —
  업무구분, 마감여부, 마감일시, 처리자, 점검결과(미처리 건수). 행을 고르면 아래 시트에 그 업무의 점검내역(항목·차단/경고·건수·내역)을
  그때그때 점검해 보인다. 점검내역 Jump는 고른 점검 항목의 업무 화면을 연다(열 화면이 없는 항목은 거절).
- 버튼: [점검] [마감] [마감취소]. Action권한 `AC.BIZCLOSE`. 고른 행(여럿 가능)에 업무구분 순서대로 적용한다.
  점검은 점검결과와 시각을 `ac_biz_close`에 남기고, 마감은 점검결과가 0건이어야 한다(5.19절 ①). 물류(수불) 행은 04의 수불마감
  처리를 부른다(②). 취소는 06 원가 결산이 시작됐으면 막고(④), 생산실적마감 취소는 보류된 MES 수신을 푼다(⑤).
- 업무 로직은 `close_services.py`. 마감된 달 날짜의 신규·수정·삭제 차단(③)은 다른 모듈이 `ac.services.assert_open`으로 건다.
- 점검내역 Jump의 대상 권한은 Jump 정의의 target(`FrmWACSlipList`)으로 판정하고, 열린 화면은 자기 권한을 다시 본다. [자체]
"""

from __future__ import annotations

import json

from plant_common.errors import Invalid
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, screen

from .. import close_services as cs
from ..constants import BIZ_LABELS, BIZ_ORDER
from .. import slip_services as ss

BIZ_COLS = [
    F("biz_kind", "업무", hidden=True),
    F("biz_label", "업무구분", readonly=True, width=130),
    F("is_closed", "마감여부", "check", readonly=True, width=70),
    F("closed_at", "마감일시", "datetime", readonly=True, width=140),
    F("closed_by_nm", "처리자", readonly=True, width=90),
    F("check_cnt", "점검결과(미처리 건수)", "int", readonly=True, width=130),
    F("checked_at", "점검일시", "datetime", readonly=True, width=140),
]
DETAIL_COLS = [
    F("biz_kind", "업무", hidden=True),
    F("item_name", "점검항목", readonly=True, width=260),
    F("level", "구분", readonly=True, width=60),
    F("count", "건수", "int", readonly=True, width=70),
    F("detail", "점검내역", readonly=True, width=360),
    F("jump_program", "열 화면", hidden=True),
    F("jump_json", "열 조건", hidden=True),
]


def _detail_rows(s, acc: int, ym: str, biz_kind: str) -> list[dict]:
    try:
        items = cs.check_biz(s, acc, ym, biz_kind)
    except Invalid:  # 회계단위에 사용 중인 사업단위가 없어 04가 점검하지 못함
        return []
    out = []
    for i in items:
        spec = {"cond": i.jump_cond} if i.jump_cond is not None else ({"key": i.jump_key} if i.jump_key else {})
        out.append({"biz_kind": biz_kind, "item_name": i.name, "level": i.level, "count": i.count, "detail": i.detail,
                    "jump_program": i.jump_program if i.count else None, "jump_json": json.dumps(spec, ensure_ascii=False, default=str)})
    return out


@screen("FrmWACBizClose")
class BizCloseScreen(Screen):
    name = "업무마감"
    kind = "처리"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "마감연월", "yyyymm", required=True, default="this_month"),
    ]
    actions = [
        Action(id="check", label="점검", need="rw", scope="rows", action_cd="AC.BIZCLOSE", send=["cond"]),
        Action(id="close", label="마감", need="rw", scope="rows", ask="고른 업무를 마감하시겠습니까?", action_cd="AC.BIZCLOSE", send=["cond"]),
        Action(id="cancel", label="마감취소", need="rw", scope="rows", ask="고른 업무의 마감을 취소하시겠습니까?", action_cd="AC.BIZCLOSE",
               send=["cond"]),
    ]
    jumps = [Jump(id="to_detail", label="점검내역", target="FrmWACSlipList", from_="detail")]
    sheets = [
        Sheet(id="biz", label="업무마감", key=["biz_kind"], columns=BIZ_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="detail", label="점검내역", key=["biz_kind", "item_name"], columns=DETAIL_COLS, editable=False, row_add=False, row_delete=False,
              dblclick_jump="to_detail"),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        acc, ym = cond["acc_unit_seq"], cond["yyyymm"]
        if key and key.get("biz_kind") and ctx.query_from == "biz":
            return {"head": None, "sheets": {"detail": {"rows": _detail_rows(s, acc, ym, key["biz_kind"])}}}
        rows = cs.biz_rows(s, acc, ym)
        for r in rows:
            r["closed_by_nm"] = ss.user_name(s, r["closed_by"])
        return {"head": None, "sheets": {"biz": {"rows": rows}, "detail": {"rows": []}}}

    # ---------------------------------------------------------------- 버튼
    def _targets(self, ctx: ScreenContext, rows: list[dict]) -> tuple[int, str, list[str]]:
        c = ctx.cond or {}
        if not c.get("acc_unit_seq") or not c.get("yyyymm"):
            raise Invalid("회계단위와 마감연월을 넣고 조회한 뒤 처리하십시오.")
        kinds = {r.get("biz_kind") for r in rows}
        bad = kinds - set(BIZ_LABELS)
        if bad or not kinds:
            raise Invalid("처리할 업무구분 행을 고르십시오.")
        return int(c["acc_unit_seq"]), c["yyyymm"], [k for k in BIZ_ORDER if k in kinds]

    def action_check(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym, kinds = self._targets(ctx, rows)
        msgs = []
        for k in kinds:
            items = cs.run_check(ctx.session, acc, ym, k)
            msgs.append(f"{BIZ_LABELS[k]} {cs.blocking_count(items)}건")
        return {"message": "점검했습니다. 점검결과: " + ", ".join(msgs)}

    def action_close(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym, kinds = self._targets(ctx, rows)
        for k in kinds:  # 하나라도 막히면 예외로 전체를 되돌린다
            cs.close_biz(ctx.session, acc, ym, k, user_seq=ctx.user.user_seq)
        return {"message": f"{', '.join(BIZ_LABELS[k] for k in kinds)}를 마감했습니다."}

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym, kinds = self._targets(ctx, rows)
        released = 0
        for k in kinds:
            released += cs.reopen_biz(ctx.session, acc, ym, k)
        msg = f"{', '.join(BIZ_LABELS[k] for k in kinds)}의 마감을 취소했습니다."
        if released:
            msg += f" 보류됐던 MES 수신 {released}건을 다시 처리하도록 풀었습니다."
        return {"message": msg, "result": {"released": released}}

    # ---------------------------------------------------------------- Jump
    def jump_to_detail(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        if not r.get("jump_program"):
            raise Invalid("이 항목은 열 수 있는 업무 화면이 없거나 처리할 건이 없습니다.")
        spec = json.loads(r.get("jump_json") or "{}")
        if "key" in spec:
            return {"program_id": r["jump_program"], "key": spec["key"]}
        return {"program_id": r["jump_program"], "cond": spec.get("cond") or {}}
