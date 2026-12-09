"""05-08 자재 상세 (설계서 05 5.8절, 8.3절) — 05-07·05-11·03 지연 관리 원인 탭에서 여는 창. 메뉴에 잎으로 보이지 않는다.

머리: 품명 · 품번 · 프로젝트 · 호기(설비) · 진행 단계 · 경고. 탭: `조달정보`(05-07의 모든 받은 값 + 등급 · ERP 재료자원 행 번호 · 최근 수신일시 · ERP에서 없어짐 여부),
`납품예정일 변경`(`mf_mat_due_hist` + ERP의 변경 사유는 오지 않으므로 ERP 03 `프로젝트구매납기정보등록` 이력을 보라는 안내), `작업 연결`(조달 작업·소요 작업·연결자·연결일시),
`경고`(경고 종류별 줄: 처음 잡힌 날 · 지금 값(일수) · 최근 알림 일시 · 확인자 · 확인 메모 · 풀린 날).

- 받은 값은 모두 읽기 전용이다. 사람이 하는 일은 **작업 연결 저장**(`저장`, 두 작업을 모두 비우면 연결을 푼다)과 **경고 확인**(`ack`, 메모 필수)뿐이고 둘 다 `MF_LINK`
  (PM·PL, 조달 STAGE 작업의 담당자)만 한다(403). 연결을 바꾸면 그날 배치를 기다리지 않고 그 줄의 경고를 바로 다시 계산한다(규칙 ①).
- `이슈 등록`(Jump `issue`): 04-09 새 문서를 프로젝트·작업(소요 작업, 없으면 조달 작업)·호기·제목 `{품명} 납품 지연`·내용(최초/현재 납품예정일, 발주번호, 제작 영향 일수)으로
  채워 연다. 구분 기본값은 `일정 지연`. 저장은 04가 `IS_CREATE` 권한으로 한다(규칙 ②).
- 조회는 프로젝트의 `MF_VIEW`. 머리의 `can_link`가 참이면 화면이 저장·`경고 확인` 버튼을 보인다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from .. import codehelps  # noqa: F401
from .. import mat as mat_mod
from .. import mat_alert
from ..common import TaskIndex, user_names
from ..mat_view import ACK_PARAMS
from ..models import MfMat, MfMatAlert, MfMatDueHist, MfMatLink

DUE_NOTICE = "ERP의 변경 사유는 PMS에 오지 않습니다. 사유는 ERP 03 `프로젝트구매납기정보등록`의 이력을 보십시오."

HEAD = [
    F("mat_seq", "자재", "int", hidden=True), F("item_name", "품명", readonly=True), F("item_no", "품번", readonly=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True), F("unit_seq", "호기", "int", hidden=True), F("unit_text", "호기(설비)", readonly=True),
    F("stage", "진행 단계", readonly=True), F("alert_text", "경고", readonly=True), F("alert_level", "경고 상태", "int", hidden=True),
    F("pjt_no", "프로젝트번호", readonly=True), F("supply_kind", "조달구분", readonly=True), F("spec", "규격", readonly=True), F("qty_unit", "단위", readonly=True),
    F("need_qty", "필요수량", "qty", readonly=True), F("stage_bar", "진행 단계 표시", readonly=True),
    F("req_qty", "요청", "qty", readonly=True), F("appr_qty", "품의", "qty", readonly=True), F("po_qty", "발주", "qty", readonly=True),
    F("dlv_qty", "납품", "qty", readonly=True), F("in_qty", "입고", "qty", readonly=True), F("last_po_no", "최근 발주번호", readonly=True),
    F("vendor_name", "구매거래처", readonly=True), F("orig_due_date", "최초 납품예정일", "date", readonly=True), F("cur_due_date", "현재 납품예정일", "date", readonly=True),
    F("due_shift_days", "납기 변경일수", "int", readonly=True), F("erp_delay_days", "지연 일수(ERP)", "int", readonly=True),
    F("plan_over_days", "계획 초과 일수", "int", readonly=True), F("impact_days", "제작 영향 일수", "int", readonly=True), F("overrun_text", "연결된 Over-run", readonly=True),
    F("sec_grade", "등급", "code", major="1008", readonly=True), F("erp_bom_serl", "ERP 재료자원 행 번호", "int", readonly=True),
    F("recv_at", "최근 수신일시", "datetime", readonly=True), F("is_gone", "ERP에서 없어짐", "check", readonly=True),
    F("due_notice", "안내", readonly=True),
    F("proc_task_seq", "조달 작업", "help", help="mat_proc_task", help_ctx=["pjt_seq", "unit_seq"]), F("proc_task_cd", "조달 작업 순서", readonly=True, hidden=True),
    F("proc_task_nm", "조달 작업명", readonly=True, hidden=True),
    F("use_task_seq", "소요 작업", "help", help="mat_use_task", help_ctx=["pjt_seq", "unit_seq"]), F("use_task_cd", "소요 작업 순서", readonly=True, hidden=True),
    F("use_task_nm", "소요 작업명", readonly=True, hidden=True),
    F("linked_by_name", "연결자", readonly=True), F("linked_at", "연결일시", "datetime", readonly=True),
    F("can_link", "연결 가능", "check", hidden=True), F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True),
]
INFO = ["pjt_no", "supply_kind", "spec", "qty_unit", "need_qty", "stage_bar", "req_qty", "appr_qty", "po_qty", "dlv_qty", "in_qty", "last_po_no", "vendor_name",
        "orig_due_date", "cur_due_date", "due_shift_days", "erp_delay_days", "plan_over_days", "impact_days", "overrun_text", "sec_grade", "erp_bom_serl", "recv_at", "is_gone"]
LINK = ["proc_task_seq", "use_task_seq", "linked_by_name", "linked_at"]
DUE = [F("due_hist_seq", "이력", "int", hidden=True), F("recv_at", "PMS가 받은 날", "datetime", readonly=True, width=140),
       F("before_date", "바꾸기 전", "date", readonly=True, width=100), F("after_date", "바꾼 뒤", "date", readonly=True, width=100),
       F("shift_days", "변경 폭", "int", readonly=True, width=70), F("po_no", "발주번호", readonly=True, width=110)]
ALERTS = [F("alert_seq", "경고", "int", hidden=True), F("alert_kind", "경고 종류", readonly=True, width=110), F("opened_at", "처음 잡힌 날", "date", readonly=True, width=100),
          F("cur_days", "지금 값(일수)", "int", readonly=True, width=90), F("notified_at", "최근 알림 일시", "datetime", readonly=True, width=140),
          F("ack_name", "확인자", readonly=True, width=80), F("ack_memo", "확인 메모", readonly=True, width=240), F("closed_at", "풀린 날", "date", readonly=True, width=100)]


def _sheet(sid, label, key, cols):
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=False, row_add=False, row_delete=False)


def due_hist_rows(s, mat_seq: int) -> list[dict]:
    rows = s.scalars(select(MfMatDueHist).where(MfMatDueHist.mat_seq == mat_seq).order_by(MfMatDueHist.due_hist_seq.desc()))
    return [{"due_hist_seq": r.due_hist_seq, "recv_at": r.recv_at, "before_date": r.before_date, "after_date": r.after_date, "shift_days": r.shift_days, "po_no": r.po_no} for r in rows]


def alert_rows(s, mat_seq: int) -> list[dict]:
    rows = list(s.scalars(select(MfMatAlert).where(MfMatAlert.mat_seq == mat_seq).order_by(MfMatAlert.closed_at.is_not(None), MfMatAlert.alert_seq.desc())))
    names = user_names(s, [r.ack_by for r in rows])
    return [{"alert_seq": r.alert_seq, "alert_kind": code_name(r.alert_kind_cd, session=s), "opened_at": r.opened_at, "cur_days": r.cur_days, "notified_at": r.notified_at,
             "ack_name": names.get(r.ack_by), "ack_memo": r.ack_memo, "closed_at": r.closed_at} for r in rows]


def issue_init(s, user_seq: int, row: dict) -> dict:
    """04-09 새 이슈의 초기값(5.8절 `이슈 등록`)."""
    from ...gr.uikit import new_issue_init

    task_seq = row.get("use_task_seq") or row.get("proc_task_seq")
    init = new_issue_init(s, user_seq, row["pjt_seq"])
    h = init["head"]
    d = lambda x: x.isoformat() if x else "-"  # noqa: E731
    h.update({"task_seq": task_seq, "unit_seq": row.get("unit_seq"), "type_cd": code("4012", "일정 지연", session=s), "title": f"{row.get('item_name') or row.get('item_no')} 납품 지연",
              "content": (f"최초 납품예정일 {d(row.get('orig_due_date'))}, 현재 납품예정일 {d(row.get('cur_due_date'))}, 발주번호 {row.get('last_po_no') or '-'}, "
                          f"제작 영향 {row.get('impact_days') or 0}일")})
    return init


@screen("05-08")
class MatDetailScreen(PmsScreen):
    module = "mf"
    menu_cd = ("MFG04", "PIN13", "PIN14")  # 05-07·05-11·03-08 원인 탭에서 열린다
    in_menu = False
    name = "자재 상세"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [F("mat_seq", "자재", "int")]
    head = Head(key=["mat_seq"], fields=HEAD)
    tabs = [Tab(id="info", label="조달정보", blocks=[], head_fields=INFO), Tab(id="due", label="납품예정일 변경", blocks=["due"], head_fields=["due_notice"]),
            Tab(id="link", label="작업 연결", blocks=[], head_fields=LINK), Tab(id="alerts", label="경고", blocks=["alerts"])]
    sheets = [_sheet("due", "납품예정일 변경", "due_hist_seq", DUE), _sheet("alerts", "경고", "alert_seq", ALERTS)]
    jumps = [Jump(id="issue", label="이슈 등록", target="04-09", from_="head")]
    actions = [Action(id="ack", label="경고 확인", need="rw", scope="doc", params=ACK_PARAMS)]

    def _load(self, s, seq) -> MfMat:
        m = s.get(MfMat, int(seq)) if seq else None
        if m is None:
            raise NotFound("자재를 찾을 수 없습니다.")
        return m

    def _head(self, ctx: ScreenContext, m: MfMat) -> dict:
        s = ctx.session
        row = mat_mod.mat_rows(s, [m])[0]
        row["due_notice"] = DUE_NOTICE
        link = s.get(MfMatLink, m.mat_seq)
        idx = TaskIndex(s, [m.pjt_seq])
        for k, key in (("proc", row["proc_task_key"]), ("use", row["use_task_key"])):
            t = idx.get(key)
            row[f"{k}_task_cd"], row[f"{k}_task_nm"] = (str(t.disp_id) if t is not None and t.disp_id is not None else None), (t.task_name if t is not None else None)
        row["can_link"] = mat_mod.can_link_mat(s, ctx.user.user_seq, m.pjt_seq)
        row["updated_at"] = link.updated_at if link is not None else m.updated_at
        return row

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = (key or {}).get("mat_seq") or cond.get("mat_seq")
        if not seq:
            raise Invalid("자재를 정해야 합니다.")
        m = self._load(s, seq)
        self.require_project(ctx, m.pjt_seq, "MF_VIEW")
        return {"head": self._head(ctx, m), "sheets": {"due": {"rows": due_hist_rows(s, m.mat_seq)}, "alerts": {"rows": alert_rows(s, m.mat_seq)}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        """`작업 연결` 탭의 저장: 조달 작업·소요 작업(둘 다 비우면 연결을 푼다). `MF_LINK` + 행 조건이 아니면 403."""
        s = ctx.session
        if not head or not head.get("mat_seq"):
            raise Invalid("자재를 정해야 합니다.")
        m = self._load(s, head["mat_seq"])
        self.require_project(ctx, m.pjt_seq, "MF_VIEW")
        mat_mod.require_link_mat(s, ctx.user.user_seq, m.pjt_seq)
        idx = TaskIndex(s, [m.pjt_seq])
        keys = []
        for label, name in (("조달 작업", "proc_task_seq"), ("소요 작업", "use_task_seq")):
            v = head.get(name)
            if v in (None, "", 0):
                keys.append(None)
                continue
            t = idx.by_seq.get(int(v))
            if t is None:
                raise Invalid(f"{label}이(가) 그 프로젝트의 작업이 아닙니다.")
            keys.append(t.task_key)
        mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=keys[0], use_task_key=keys[1], user_seq=ctx.user.user_seq)
        return {"key": {"mat_seq": m.mat_seq}, "message": "작업 연결을 저장했습니다." if any(keys) else "작업 연결을 풀었습니다."}

    def action_ack(self, ctx: ScreenContext, key, rows, params):
        s = ctx.session
        m = self._load(s, (key or {}).get("mat_seq"))
        self.require_project(ctx, m.pjt_seq, "MF_VIEW")
        mat_mod.require_link_mat(s, ctx.user.user_seq, m.pjt_seq)
        r = mat_alert.ack(s, mat_seq=m.mat_seq, memo=params.get("memo"), user_seq=ctx.user.user_seq)
        return {"message": f"{r['acked']}건의 경고를 확인했습니다.", "key": {"mat_seq": m.mat_seq}}

    def jump_issue(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("mat_seq"):
            raise Invalid("자재를 정해야 합니다.")
        m = self._load(ctx.session, rows[0]["mat_seq"])
        self.require_project(ctx, m.pjt_seq, "MF_VIEW")
        return {"program_id": "04-09", "init": issue_init(ctx.session, ctx.user.user_seq, self._head(ctx, m))}
