"""프로젝트마감 (ERP 02 5.1절 S14, 3.8절) — 사업단위 × 연월마다 `마감`과 `공수마감`. 프로세스 메뉴 `PJT-001`과 `PJT-010`에 같은 화면이 걸린다.

- 조회: 사업단위·연도를 주면 1~12월 12행을 낸다(마감 기록이 없는 달도 꺼진 채로 나온다).
- 저장: 바뀐 행만 온다. 켜면 그 달 날짜로는 실적 화면(S23·S24·S31·S39·S42·S43·S47의 출고·S48)에서 입력·수정·삭제할 수 없고
  (`pj.services.is_period_closed`·`validate_project_ref(check_close=True)`가 이 테이블 `pj_close`를 읽는다), 공수마감은 S23·S24만 막는다.
- 마감을 풀 때 06의 제조원가마감이 끝난 달이면 풀 수 없다(409, `co.services.is_cost_closed`). 공수마감은 원가마감과 상관없이 풀 수 있다 [자체].
- 공수마감을 바꾸면 `master_services.register_mh_close_hook`에 등록된 처리를 부른다(IF-PMS-10 "그 달 확정" 송신 자리, 9절). 송신 본문은 `interfaces/`가 맡는다.
- 마감자·마감일시는 마지막 변경의 사용자와 시각이다. 변경 이력은 모델의 `__change_log__`로 남는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Invalid
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, screen

from erp.modules.sy.auth_services import user_label_map

from ..master_services import set_project_close
from ..models import PjClose

COLS = [
    F("close_seq", "프로젝트마감", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "int", hidden=True),
    F("close_ym", "연월", "yyyymm", readonly=True, width=80),
    F("is_closed", "마감", "check", width=60),
    F("is_mh_closed", "공수마감", "check", width=70),
    F("closed_at", "마감일시", "datetime", readonly=True, width=140),
    F("closed_by_nm", "마감자", readonly=True, width=90),
]


@screen("FrmWPJClose")
class CloseScreen(Screen):
    name = "프로젝트마감"
    kind = "처리"
    buttons = ["query", "save"]
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
        F("year", "연도", "int", required=True),
    ]
    sheets = [Sheet(id="sheet1", label="월별 마감", key=["close_ym"], columns=COLS, row_add=False, row_delete=False)]
    change_log = ChangeLog(tables=["pj_close"], key="close_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        biz, year = int(cond["biz_unit_seq"]), int(cond["year"])
        have = {c.close_ym: c for c in s.scalars(select(PjClose).where(PjClose.biz_unit_seq == biz,
                                                                         PjClose.close_ym.like(f"{year:04d}%")))}
        who = user_label_map(s, {c.closed_by for c in have.values() if c.closed_by})
        rows = []
        for m in range(1, 13):
            ym = f"{year:04d}{m:02d}"
            c = have.get(ym)
            rows.append({"close_seq": c.close_seq if c else None, "biz_unit_seq": biz, "close_ym": ym,
                         "is_closed": bool(c and c.is_closed), "is_mh_closed": bool(c and c.is_mh_closed),
                         "closed_at": c.closed_at if c else None,
                         "closed_by_nm": who.get(c.closed_by, (None, None))[1] if c and c.closed_by else None})
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        n = 0
        for i, r in enumerate(sheets.get("sheet1", [])):
            if r.get("_state") not in ("A", "U"):
                if r.get("_state") == "D":
                    raise Invalid("마감 행은 지울 수 없습니다. 마감 체크를 끄십시오.")
                continue
            biz, ym = r.get("biz_unit_seq"), str(r.get("close_ym") or "")
            if not biz or len(ym) != 6 or not ym.isdigit() or not 1 <= int(ym[4:]) <= 12:
                raise Invalid("연월과 사업단위를 조회한 뒤 저장하십시오.")
            if set_project_close(s, int(biz), ym, is_closed=bool(r.get("is_closed")), is_mh_closed=bool(r.get("is_mh_closed"))):
                n += 1
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}
