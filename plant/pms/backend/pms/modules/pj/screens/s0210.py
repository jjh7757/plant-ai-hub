"""02-10 계획비교 (설계서 02 5.3절 02-10) — 02-06의 [계획비교] 새 창. 메뉴 `PIN04`(02-06과 같다: 8.1절 "02-07~02-10은 02-06 안의 창"). 읽기 전용, 엑셀다운만 있다.

표(+ 간트 겹쳐 보기 자료): 지금 계획(실적이 있으면 실적) 막대 아래에 회색 기준선 막대를 겹친다. 기준선에 없던 작업은 `bl_from`·`bl_to`가 비고, 기준선에만 있던(지운)
작업은 `removed`가 참인 줄로 끝에 모인다. 그리는 것은 화면 앱이고 이 파일은 행별 두 시점의 날짜를 시트로 준다.

## 조회  요청 `{cond: {pjt_seq(필수), base_bl?("현재" 기본), compare_bl?("초기" 기본)}}`

`compare_bl`은 `초기`·`현재`·`BL00`·`BL01`… 중 하나다(기준선 콤보 = `head.bl_options`). 같은 시점끼리는 422. 기준선이 하나도 없으면 `head.no_baseline`이 참이고 행이 없다.
(체크 `실적`·`초기계획`, `일/주/월/분기`, `레벨별`, `필드보기`는 화면 앱의 몫이다.)

| 응답 | 뜻 |
|---|---|
| `head` | `{pjt_seq, pjt_name, base{label, …}, compare{label, bl_no, bl_name, saved_at}, bl_options[{value, label}], no_baseline, today}` |
| 시트 `rows` | 열(설계서 순서): `disp_id`(ID)·`task_name`·`plan_days`(기간)·`plan_from`·`plan_to`·`bl_from`(기준선 시작)·`bl_to`(기준선 완료)·`start_dev`(시작 편차)·`finish_dev`(완료 편차, 일, 늦으면 +)·`done_rate`. 숨은 열: `task_key`·`wbs_no`·`task_type_cd`·`bl_days`·`act_from`·`act_to`·`is_leaf`·`in_baseline`·`removed`·`pjt_seq` |
"""

from __future__ import annotations

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..common import project_of
from ..inner import PJT_COND, need_project
from ..services import list_baselines
from ..snapshot import compare_baselines

COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("task_key", "작업 키", hidden=True),
    F("wbs_no", "작업순서", hidden=True),
    F("task_type_cd", "작업유형", "code", major="2004", hidden=True),
    F("bl_days", "기준선 기간", "int", hidden=True),
    F("act_from", "실적시작", "date", hidden=True),
    F("act_to", "실적완료", "date", hidden=True),
    F("is_leaf", "말단", "check", hidden=True),
    F("in_baseline", "기준선에 있음", "check", hidden=True),
    F("removed", "지운 작업", "check", hidden=True),
    F("disp_id", "ID", "int", readonly=True, width=50),
    F("task_name", "작업명", readonly=True, width=260),
    F("plan_days", "기간", "int", readonly=True, width=60),
    F("plan_from", "계획시작", "date", readonly=True, width=100),
    F("plan_to", "계획완료", "date", readonly=True, width=100),
    F("bl_from", "기준선 시작", "date", readonly=True, width=100),
    F("bl_to", "기준선 완료", "date", readonly=True, width=100),
    F("start_dev", "시작 편차", "int", readonly=True, width=70),
    F("finish_dev", "완료 편차", "int", readonly=True, width=70),
    F("done_rate", "완료율", "rate", readonly=True, width=70),
]


@screen("02-10")
class BaselineCompareScreen(PmsScreen):
    module = "pj"
    menu_cd = "PIN04"
    name = "계획비교"
    kind = "조회"
    buttons = ["query"]
    cond = [PJT_COND, F("base_bl", "기준", default=None), F("compare_bl", "비교 기준선")]
    sheets = [Sheet(id="rows", label="계획비교", key=["task_key"], columns=COLS, editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = int(cond["pjt_seq"])
        need_project(ctx, pjt_seq, "PJ_VIEW", partner_ok=True)
        p = project_of(s, pjt_seq)
        bls = list_baselines(s, pjt_seq=pjt_seq)
        options = [{"value": "현재", "label": "현재 계획"}] + [{"value": b["bl_no"], "label": f"{b['bl_name']} ({b['bl_no']})"} for b in bls]
        head = {"pjt_seq": pjt_seq, "pjt_name": p.pjt_name, "today": clock.today(), "bl_options": options, "no_baseline": not bls,
                "base": {"label": "현재"}, "compare": None}
        if not bls:
            return {"head": head, "sheets": {"rows": {"rows": []}}}
        base, comp = cond.get("base_bl") or "현재", cond.get("compare_bl") or "초기"
        if comp == "초기" and not any(b["bl_no"] == "BL00" for b in bls):
            comp = bls[-1]["bl_no"]
        if base == comp:
            raise Invalid("같은 시점끼리는 비교할 수 없습니다.")
        res = compare_baselines(s, pjt_seq=pjt_seq, base=base, compare=comp)
        head["base"], head["compare"] = res["base"], res["compare"]
        rows = [{**r, "pjt_seq": pjt_seq} for r in res["rows"]]
        return {"head": head, "sheets": {"rows": {"rows": rows}}}
