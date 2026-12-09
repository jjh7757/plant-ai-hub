"""04-01 게이트 리뷰 (설계서 04 5.1절, 8.1·8.2절) — 한 프로젝트의 게이트를 STAGE 순서로 보이는 카드 목록. 메뉴 `PIN05`.

- 프로젝트가 필수 조회조건이고 첫 줄에서 `require_project(…, "IS_VIEW")`로 01 7.2절·8.3절을 판정한다.
- 머리: `승인 : (이름) (PMO)`(프로젝트 기본정보의 PMO). 건수 배지: 통과 · 조건부 · 진행 · 대기 · 반려 · 스킵(누르면 그 상태 카드만 남긴다. `심사중`은 진행의 일부).
- 시트 `cards`(카드 한 장 = 한 행, 무효 게이트는 없다): `GATE n`, 상태 글, 단계명, `단계 n%`, 날짜(판정일 또는 계획일), 점 5개(`area_result` 5글자 `P/A/F/N`과
  `area_text`), 첨부 아이콘(`has_report`), 지연·임박 글, GR 블로커 수, 조건 `n/m 이행`. 카드를 누르면(`open` Jump) 04-02. 버튼은 없다(동작은 04-02에서).
- 이 파일은 게이트 알림 대상 추출(`gate_extractors`)을 불러와 등록한다(autodiscover가 `screens/`만 훑는다).
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ....screenbase import Badge, PmsScreen
from .. import gate as G
from .. import gate_extractors  # noqa: F401  등록만 한다(GR-03·GR-04·GR-05 대상 추출)
from .. import gate_view as V
from .. import qutil as q

CARD_COLS = [
    F("gate_seq", "게이트", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True),
    F("gate_no", "GATE", "int", readonly=True, width=60), F("status_text", "상태", readonly=True, width=90),
    F("status_cd", "상태 코드", "code", major="4001", hidden=True), F("gate_label", "단계명", readonly=True, width=180),
    F("stage_rate", "단계 %", "rate", readonly=True, width=70), F("card_date", "날짜", "date", readonly=True, width=90),
    F("area_result", "점", readonly=True, width=70), F("area_text", "평가 영역", readonly=True, width=300),
    F("has_report", "첨부", "check", readonly=True, width=50), F("delay_text", "지연·임박", readonly=True, width=80),
    F("blocker_count", "GR 블로커", "int", readonly=True, width=70), F("cond_text", "조건", readonly=True, width=110),
]


@screen("04-01")
class GateReviewScreen(PmsScreen):
    module = "gr"
    menu_cd = "PIN05"
    in_menu = True
    name = "게이트 리뷰"
    kind = "조회"
    buttons = ["query"]
    badges = [Badge("pass", "통과", {"status_cd": "@code:4001:통과"}), Badge("cond", "조건부", {"status_cd": "@code:4001:조건부통과"}),
              Badge("doing", "진행", {"status_cd": "@code:4001:진행"}), Badge("wait", "대기", {"status_cd": "@code:4001:대기"}),
              Badge("reject", "반려", {"status_cd": "@code:4001:반려"}), Badge("skip", "스킵", {"status_cd": "@code:4001:스킵"})]
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt", required=True), F("status_cd", "상태", "code", major="4001", hidden=True)]
    head = Head(key=["pjt_seq"], fields=[F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True),
                                         F("approver_text", "승인", readonly=True)])
    jumps = [Jump(id="open", label="게이트 상세", target="04-02", from_="cards")]
    sheets = [Sheet(id="cards", label="게이트", key=["gate_seq"], columns=CARD_COLS, editable=False, row_add=False, row_delete=False, dblclick_jump="open")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt = int(cond["pjt_seq"])
        self.require_project(ctx, pjt, "IS_VIEW")
        gates = G.gates_of(s, pjt)
        rows = V.gate_rows(s, gates)
        counts = {k: sum(1 for g in gates if g.status_cd == G.st(s, n)) for k, n in
                  (("pass", "통과"), ("cond", "조건부통과"), ("doing", "진행"), ("wait", "대기"), ("reject", "반려"), ("skip", "스킵"))}
        if cond.get("status_cd"):
            rows = [r for r in rows if r["status_cd"] == cond["status_cd"]]
        head = {"pjt_seq": pjt}
        fill_help(s, [head], "pjt_seq", "pjt")
        head["approver_text"] = f"승인 : {q.user_name(s, q.project(s, pjt).pmo_user_seq, system_label='미지정') or '미지정'} (PMO)"
        return {"head": head, "sheets": {"cards": {"rows": rows}}, "badges": counts}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("gate_seq") is None:
            raise Invalid("게이트를 고르십시오.")
        return {"program_id": "04-02", "key": {"gate_seq": rows[0]["gate_seq"]}}

