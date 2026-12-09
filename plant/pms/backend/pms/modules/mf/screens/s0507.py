"""05-07 조달 현황 (설계서 05 5.7절, 8.1~8.3절) — 제조 > 조달 현황(`MFG04`). IF-PMS-08 자재 수신으로 받은 값을 보인다(모두 읽기 전용).

- 조회조건: 프로젝트, 호기, 조달구분, 진행 단계, 품목(품번·품명), 구매거래처, 현재 납품예정일(기간), 연결 작업, ☐경고만(주의 포함), ☐미연결만, ☐입고 완료 숨기기(기본 켬),
  ☐ERP에서 없어진 행 보기. 프로젝트를 정하면 그 프로젝트의 `MF_VIEW`를 판정하고 비우면 보이는 프로젝트(`visible_projects`) 전체를 보인다. 협력업체는 이 메뉴가 없다(8.1절).
- 건수 배지: 경고 / 주의 / 확인함 / 정상 / 미연결 / 전체(경고 상태·경고만·미연결만 조건을 뺀 나머지 조건에 맞는 줄 수).
- 열: 5.7절 표 그대로. `지연 일수(ERP)`(지금 약속한 날보다 늦었는가)와 `계획 초과 일수`·`제작 영향 일수`(작업 계획보다 늦을 것인가)를 나란히 보인다(규칙 ③).
- 버튼: `작업 연결`(고른 줄들을 같은 조달 작업·소요 작업으로), `연결 풀기`, `경고 확인`(메모 필수). 셋 모두 줄마다 `MF_LINK` + 행 조건(PM·PL, 조달 STAGE 작업 담당자)을 서버가 판정한다(403).
  줄을 두 번 누르면 05-08. 조달 작업·소요 작업을 고르는 코드도움은 `mat_proc_task`·`mat_use_task`(프로젝트를 먼저 정한다).
- 응답: 시트 `mats`(칸은 `MAT_COLS`), `badges`.
"""

from __future__ import annotations

from plant_common.screen import F, Jump, ScreenContext, screen

from ....screenbase import Badge, PmsScreen
from .. import codehelps  # noqa: F401
from ..mat_view import COND, MatActionsMixin, mat_list, sheet
from ..mat_view import actions as mat_actions


@screen("05-07")
class MatStatusScreen(MatActionsMixin, PmsScreen):
    module = "mf"
    menu_cd = "MFG04"
    in_menu = True
    name = "조달 현황"
    kind = "처리"
    buttons = ["query"]
    badges = [Badge("alert", "경고", {"alert_level": "2", "alert_only": False, "unlinked_only": False}),
              Badge("caution", "주의", {"alert_level": "1", "alert_only": False, "unlinked_only": False}),
              Badge("acked", "확인함", {"alert_level": "9", "alert_only": False, "unlinked_only": False}),
              Badge("normal", "정상", {"alert_level": "0", "alert_only": False, "unlinked_only": False}),
              Badge("unlinked", "미연결", {"alert_level": "", "alert_only": False, "unlinked_only": True}),
              Badge("all", "전체", {"alert_level": "", "alert_only": False, "unlinked_only": False})]
    cond = COND
    jumps = [Jump(id="open_mat", label="자재 상세", target="05-08", from_="mats")]
    actions = mat_actions()
    sheets = [sheet("mats", dblclick_jump="open_mat")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if cond.get("pjt_seq"):
            self.require_project(ctx, int(cond["pjt_seq"]), "MF_VIEW")
        rows, badges = mat_list(s, ctx.user.user_seq, cond)
        return {"head": None, "sheets": {"mats": {"rows": rows}}, "badges": badges}
