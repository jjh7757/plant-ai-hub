"""03-08 지연 관리 (설계서 03 5.8절, 8.1·8.2절) — 프로젝트 안 메뉴 `PIN14`. 협력업체에게는 이 메뉴가 없다(01 8.1절, `WK_DELAY_VIEW`).

머리 = 지표 카드(프로젝트 지연 판정·계획/실적 진척률·예상 완료와 납기 여유·지연 작업·Over-run·Catch-Up Plan), 탭 = 지연 작업 · Over-run · 원인(NCR·조달) ·
Catch-Up Plan · 진척 추이(카드 아래 선 그래프 자료, `wk_project_delay` 최근 12주). 조회조건 `pjt_seq`는 필수, `card`(숨김)는 카드를 눌렀을 때 탭을 거르는 값이다
(`delay`·`slow`·`overrun`·`overrun_2w`·`overrun_unconf`·`catchup`·`catchup_late`).

| 버튼 | 누가 | 처리 |
|---|---|---|
| `Over-run 등록` | 작업 담당자 | 03-03 입력 창(`overrun_ui.py`). 고른 줄의 작업에 등록한다 |
| `Over-run 확인` | 프로젝트 PM | 고른 Over-run(들)을 `확인`. 의견은 선택 |
| `Catch-Up Plan 등록` | 프로젝트 PM | 제목·만회 방안·만회 목표일을 받아 `작성중` 한 건을 만들고 03-09를 연다(응답 `open`) |
| `엑셀 다운로드` | 틀 | 틀의 엑셀(대외비 이상은 `PmsScreen`이 7.4절 검사) |

시트 두 번 누름: 원인 탭의 NCR·조달은 05-05·05-08로, Catch-Up Plan은 03-09로 간다(대상 화면이 아직 없으면 정의에서 빠진다). 03은 05 데이터를 고치지 않는다.
응답 모양: `head`(카드 값), `sheets.delay|overrun|ncr|mat|catchup|trend.rows`. 모든 행에 `pjt_seq`가 있다(엑셀 검사용).
"""

from __future__ import annotations

from plant_common.errors import Conflict, Invalid
from plant_common.screen import Action, F, Head, Jump, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from .. import catchup, delayview, overrun
from ..common import cfg_int, project_of
from ..overrun_ui import OverrunMixin, overrun_actions

HEAD = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_name", "프로젝트", readonly=True),
    F("judge_cd", "프로젝트 지연 판정", "code", major="3120", readonly=True),
    F("judge_text", "기준선 대비", readonly=True),
    F("base_plan_rate", "계획 진척률 (기준선)", "rate", readonly=True),
    F("rate", "실적 진척률", "rate", readonly=True),
    F("cur_plan_text", "현재 계획 기준", readonly=True),
    F("fc_text", "예상 완료 · 납기 여유", readonly=True),
    F("delay_text", "지연 작업", readonly=True),
    F("overrun_text", "Over-run", readonly=True),
    F("catchup_text", "Catch-Up Plan", readonly=True),
    F("delay_cnt", "지연 작업 수", "int", readonly=True, hidden=True),
    F("slow_cnt", "지연진행 수", "int", readonly=True, hidden=True),
    F("overrun_cnt", "열린 Over-run 수", "int", readonly=True, hidden=True),
    F("overrun_2w_cnt", "2주 이상 수", "int", readonly=True, hidden=True),
    F("overrun_unconf_cnt", "미확인 수", "int", readonly=True, hidden=True),
    F("catchup_active_cnt", "진행 Catch-Up 수", "int", readonly=True, hidden=True),
    F("catchup_late_cnt", "기한 지남 수", "int", readonly=True, hidden=True),
    F("is_pm", "PM 여부", "check", readonly=True, hidden=True),
]

DELAY_COLS = [
    F("task_seq", "작업", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("overrun_seq", "Over-run", "int", hidden=True),
    F("task_key", "작업 키", hidden=True), F("is_gate", "게이트 작업", "check", readonly=True, hidden=True),
    F("disp_id", "작업ID", readonly=True, width=70), F("task_name", "작업", readonly=True, width=240), F("module_name", "모듈", readonly=True, width=150),
    F("unit_text", "호기", readonly=True, width=50), F("owner_name", "담당자", readonly=True, width=80),
    F("plan_from", "계획 시작", "date", readonly=True, width=100), F("plan_to", "계획 완료", "date", readonly=True, width=100),
    F("act_from", "실적 시작", "date", readonly=True, width=100), F("rate", "완료율", "int", readonly=True, width=70),
    F("plan_rate", "계획 진척률", "rate", readonly=True, width=80),
    F("status_cd", "상태", "code", major="3010", readonly=True, width=70), F("work_status_cd", "작업상태", "code", major="3020", readonly=True, width=80),
    F("delay_type_cd", "지연 구분", "code", major="3050", readonly=True, width=80), F("delay_days", "지연일수", "int", readonly=True, width=70),
    F("fc_to", "예상 완료(02)", "date", readonly=True, width=100), F("total_float", "여유(02)", "int", readonly=True, width=70),
    F("cause_text", "원인(05)", readonly=True, width=110), F("issue_text", "지연 이슈", readonly=True, width=80),
    F("overrun_text", "열린 Over-run", readonly=True, width=170), F("catchup_text", "Catch-Up", readonly=True, width=80),
]
OVERRUN_COLS = [
    F("overrun_seq", "Over-run", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("task_seq", "작업", "int", hidden=True),
    F("reg_at", "등록일", "datetime", readonly=True, width=140), F("task_name", "작업", readonly=True, width=240), F("reg_name", "등록자", readonly=True, width=80),
    F("plan_finish", "현재 계획완료(등록 시)", "date", readonly=True, width=110), F("overrun_days", "추가 필요 기간", "int", readonly=True, width=80),
    F("expect_finish", "예상 완료일", "date", readonly=True, width=100), F("cause_cd", "원인 구분", "code", major="3060", readonly=True, width=110),
    F("cause_text", "원인 내용", readonly=True, width=240), F("ref_text", "관련 근거", readonly=True, width=240),
    F("status_cd", "상태", "code", major="3070", readonly=True, width=80), F("alerted_at", "PM 알림일", "datetime", readonly=True, width=140),
    F("confirm_name", "확인자", readonly=True, width=80), F("confirmed_at", "확인일", "datetime", readonly=True, width=140),
    F("confirm_text", "확인 의견", readonly=True, width=200), F("catchup_no", "Catch-Up", readonly=True, width=80),
    F("unconfirmed_days", "미확인 경과일", "int", readonly=True, hidden=True),
]
NCR_COLS = [
    F("ncr_seq", "NCR", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("ncr_no", "번호", readonly=True, width=120),
    F("task_name", "작업", readonly=True, width=220), F("unit_text", "호기", readonly=True, width=50), F("proc_name", "공정", readonly=True, width=80),
    F("disp_kind", "처리 유형", readonly=True, width=80), F("status", "상태", readonly=True, width=80), F("action_dept", "조치 부서", readonly=True, width=110),
    F("age_days", "경과일수", "int", readonly=True, width=70), F("overrun_text", "연결된 Over-run", readonly=True, width=120),
]
MAT_COLS = [
    F("mat_seq", "조달", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("item_name", "품명", readonly=True, width=200),
    F("unit_text", "호기", readonly=True, width=50), F("stage", "진행 단계", readonly=True, width=80),
    F("orig_due_date", "최초 납품예정일", "date", readonly=True, width=110), F("cur_due_date", "현재 납품예정일", "date", readonly=True, width=110),
    F("erp_delay_days", "ERP 지연 일수", "int", readonly=True, width=80), F("last_po_no", "최근 발주번호", readonly=True, width=110),
    F("alert_kind", "경고 종류", readonly=True, width=90), F("use_task_name", "소요 작업", readonly=True, width=220),
    F("overrun_text", "연결된 Over-run", readonly=True, width=120),
]
CATCHUP_COLS = [
    F("catchup_seq", "Catch-Up Plan", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True),
    F("catchup_no", "번호", readonly=True, width=80), F("title", "제목", readonly=True, width=260),
    F("method_cd", "만회 방안", "code", major="3080", readonly=True, width=150), F("target_cnt", "대상 작업 수", "int", readonly=True, width=80),
    F("target_finish", "만회 목표일", "date", readonly=True, width=100), F("deliv_text", "납기 영향", readonly=True, width=70),
    F("status_cd", "상태", "code", major="3090", readonly=True, width=80), F("approver_name", "승인자", readonly=True, width=80),
    F("decided_at", "승인일", "datetime", readonly=True, width=140), F("applied_text", "계획 반영(변경계획)", readonly=True, width=140),
    F("action_text", "조치(완료/전체, 기한 지남)", readonly=True, width=150), F("result_cd", "결과", "code", major="3110", readonly=True, width=70),
]
TREND_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True), F("base_date", "기준일", "date", readonly=True), F("base_plan_rate", "계획 진척률 (기준선)", "rate", readonly=True),
    F("cur_plan_rate", "계획 진척률 (현재 계획)", "rate", readonly=True), F("rate", "실적 진척률", "rate", readonly=True),
    F("judge_cd", "지연 판정", "code", major="3120", readonly=True),
]


def _sheet(i: str, label: str, key: list[str], cols, **kw) -> Sheet:
    return Sheet(id=i, label=label, key=key, columns=cols, editable=False, row_add=False, row_delete=False, **kw)


@screen("03-08")
class DelayScreen(OverrunMixin, PmsScreen):
    module = "wk"
    menu_cd = "PIN14"
    in_menu = True
    menu_label = "지연 관리"
    name = "지연 관리"
    kind = "처리"
    buttons = ["query"]
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt", required=True), F("card", "카드", hidden=True)]
    head = Head(key=["pjt_seq"], fields=HEAD)
    tabs = [Tab(id="t1", label="지연 작업", blocks=["delay"]), Tab(id="t2", label="Over-run", blocks=["overrun"]),
            Tab(id="t3", label="원인 (NCR·조달)", blocks=["ncr", "mat"]), Tab(id="t4", label="Catch-Up Plan", blocks=["catchup"]),
            Tab(id="t5", label="진척 추이", blocks=["trend"])]
    jumps = [Jump(id="open_catchup", label="Catch-Up Plan", target="03-09", from_="catchup"),
             Jump(id="open_ncr", label="NCR 상세", target="05-05", from_="ncr"), Jump(id="open_mat", label="자재 상세", target="05-08", from_="mat")]
    sheets = [_sheet("delay", "지연 작업", ["task_seq"], DELAY_COLS), _sheet("overrun", "Over-run", ["overrun_seq"], OVERRUN_COLS),
              _sheet("ncr", "미결 NCR", ["ncr_seq"], NCR_COLS, dblclick_jump="open_ncr"), _sheet("mat", "경고·주의 조달", ["mat_seq"], MAT_COLS, dblclick_jump="open_mat"),
              _sheet("catchup", "Catch-Up Plan", ["catchup_seq"], CATCHUP_COLS, dblclick_jump="open_catchup"), _sheet("trend", "진척 추이", [], TREND_COLS)]
    actions = [
        *overrun_actions("rows"),
        Action(id="confirm", label="Over-run 확인", need="rw", scope="rows", params=[F("text", "확인 의견", "textarea")]),
        Action(id="catchup_new", label="Catch-Up Plan 등록", need="rw", scope="doc", params=[
            F("title", "제목", required=True), F("method_cd", "만회 방안", "code", major="3080", required=True),
            F("method_text", "방안 설명", "textarea"), F("target_finish", "만회 목표일", "date")]),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt = (key or {}).get("pjt_seq") or cond.get("pjt_seq")
        if not pjt:
            raise Invalid("프로젝트를 고르십시오.", [])
        self.require_project(ctx, int(pjt), "WK_DELAY_VIEW")
        p = project_of(s, int(pjt))
        card = cond.get("card") if cond.get("card") in delayview.CARDS else None
        alert = cfg_int(s, "wk.overrun_alert_days", 14)
        wait = cfg_int(s, "wk.overrun_unconfirmed_days", 3)
        ncr, mat = delayview.cause_rows(s, p)
        return {"head": delayview.head_cards(s, p, alert, ctx.user.user_seq), "sheets": {
            "delay": {"rows": delayview.delay_rows(s, p, card, alert)}, "overrun": {"rows": delayview.overrun_rows(s, p, card, alert, wait)},
            "ncr": {"rows": ncr}, "mat": {"rows": mat}, "catchup": {"rows": delayview.catchup_rows(s, p, card)}, "trend": {"rows": delayview.trend_rows(s, p)}}}

    # ---- 버튼 ----
    def action_confirm(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        seqs = sorted({int(r["overrun_seq"]) for r in rows if r.get("overrun_seq")})
        if not seqs:
            raise Invalid("확인할 Over-run을 고르십시오.")
        for sq in seqs:
            overrun.confirm(s, overrun_seq=sq, user_seq=ctx.user.user_seq, text=params.get("text"))
        return {"message": f"Over-run {len(seqs)}건을 확인했습니다.", "result": {"confirmed": seqs}}

    def action_catchup_new(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        pjt = (key or {}).get("pjt_seq")
        if not pjt:
            raise Conflict("프로젝트를 먼저 조회하십시오.")
        c = catchup.create(s, pjt_seq=int(pjt), user_seq=ctx.user.user_seq, title=params.get("title"),
                           head={"method_cd": params.get("method_cd"), "method_text": params.get("method_text"), "target_finish": params.get("target_finish")})
        return {"message": f"Catch-Up Plan {c.catchup_no}을(를) 작성중으로 만들었습니다. 대상 작업과 조치를 채워 승인요청하십시오.",
                "open": {"program_id": "03-09", "key": {"catchup_seq": c.catchup_seq}}, "result": {"catchup_seq": c.catchup_seq, "catchup_no": c.catchup_no}}

    def jump_open_catchup(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if len(rows) != 1:
            raise Invalid("Catch-Up Plan 한 줄을 고르십시오.")
        return {"program_id": "03-09", "key": {"catchup_seq": int(rows[0]["catchup_seq"])}}

    def jump_open_ncr(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if len(rows) != 1:
            raise Invalid("NCR 한 줄을 고르십시오.")
        return {"program_id": "05-05", "key": {"ncr_seq": int(rows[0]["ncr_seq"])}}

    def jump_open_mat(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if len(rows) != 1:
            raise Invalid("조달 한 줄을 고르십시오.")
        return {"program_id": "05-08", "key": {"mat_seq": int(rows[0]["mat_seq"])}}

