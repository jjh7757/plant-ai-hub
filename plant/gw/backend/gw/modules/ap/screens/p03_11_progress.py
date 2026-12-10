"""03-11 결재진행조회 (그룹웨어 03 5.11절, 8.1·8.2·8.4절) — `설정` 탭의 조회 화면(공용 화면 틀). 위 시트(문서) → 아래 시트(결재선).

결재관리자가 멈춘 문서를 찾는 화면이다. **본문·첨부·의견·댓글이 없고 문서 보기(03-04)로 가는 길도 없다.**

- 조회조건: 상신 기간★(`submitted_from`·`submitted_to`), 양식, 문서상태(기본 `진행`), 기안 부서(☐아래 부서 포함), 결재 문서 ID, ☐멈춘 문서만.
- 시트 `docs`: 결재 문서 ID, 양식, 등급, 제목(통제기술은 자격이 없으면 `***`, 시스템관리자 권한이 있는 사람에게는 비어 있다), 기안자, 상신 일시, 배지, 차례인 칸, 대결자,
  멈춘 사유, ERP 회신. 행을 고르면(`select_query`) 그 문서의 `lines`(결재선, 의견 없음)만 다시 받는다 — 이때 `ap_view_log`에 `결재진행조회`가 남는다(규칙 ③).
- [결재선 변경](03-12 창, 기능 `AP.LINE.CHANGE`): 고른 문서의 칸 하나의 사람만 바꾼다. 문서 판(`row_ver`)은 조회 때 받은 값을 그대로 보낸다(숨은 열).
  규칙은 `ap_line_change`가 지킨다(결재관리자 + 2단계 인증 세션, 자기 자신 금지, 처리 전 칸만, 사유, 검증).
- 엑셀(`AP.PROGRESS.EXPORT`): 시트 `docs`만, 제목 가림을 그대로 따른다(규칙 ④). 보안감사는 엑셀이 없다(8.1절).
- 9.3절의 `GET /ap/admin/progress`·`POST /ap/admin/docs/{id}/line-change`(`api_admin.py`)도 같은 서비스를 잇는다.
- 03-12는 메뉴 항목이 아니라 이 화면의 버튼이 여는 창이다. 화면 앱은 버튼의 입력 창으로 칸·새 사람·사유를 받는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Forbidden, Invalid
from plant_common.screen import Action, F, Option, Screen, ScreenContext, Sheet, screen

from gw.core import has_func
from gw.modules.og.models import OgDept

from .. import services as ap
from ..models import ApDoc

LIMIT = 2000
STATUS_OPTIONS = [Option(value=v, label=v) for v in ("진행", "완료", "반려", "회수", "전체")]

DOC_COLS = [
    F("doc_id", "결재 문서 ID", readonly=True, width=150),
    F("form_name", "양식", readonly=True, width=140),
    F("sec_grade", "등급", readonly=True, width=70),
    F("title", "제목", readonly=True, width=260),
    F("drafter_label", "기안자", readonly=True, width=180),
    F("submitted_at", "상신 일시", "datetime", readonly=True, width=140),
    F("badge", "배지", readonly=True, width=80),
    F("cur_kind", "차례 구분", readonly=True, width=70),
    F("cur_label", "차례인 사람", readonly=True, width=120),
    F("cur_arrived_at", "도착 일시", "datetime", readonly=True, width=140),
    F("cur_wait_days", "대기 영업일", "int", readonly=True, width=80),
    F("delegate_name", "대결자", readonly=True, width=90),
    F("stuck_reason", "멈춘 사유", readonly=True, width=120),
    F("erp_reply", "ERP 회신", readonly=True, width=120),
    F("row_ver", "문서 판", "int", hidden=True, readonly=True),
]

LINE_COLS = [
    F("line_no", "순번", "int", readonly=True, width=50),
    F("line_kind", "구분", readonly=True, width=60),
    F("name", "사람", readonly=True, width=110),
    F("dept_name", "처리 당시 부서", readonly=True, width=140),
    F("duty_name", "처리 당시 직책", readonly=True, width=90),
    F("status", "상태", readonly=True, width=80),
    F("arrived_at", "도착 일시", "datetime", readonly=True, width=140),
    F("acted_at", "처리 일시", "datetime", readonly=True, width=140),
    F("acting", "대결", readonly=True, width=110),
    F("blocked_reason", "멈춘 사유", readonly=True, width=120),
]


@screen("03-11")
class ProgressScreen(Screen):
    module = "ap"
    name = "결재진행조회"
    kind = "조회"
    buttons = ["query"]
    cond = [
        F("submitted_from", "상신 기간(부터)", "date", required=True, default="today"),
        F("submitted_to", "상신 기간(까지)", "date", required=True, default="today"),
        F("form_seq", "양식", "help", help="ap_form"),
        F("status", "문서상태", "select", options=STATUS_OPTIONS, default="진행"),
        F("dept_seq", "기안 부서", "help", help="sy_dept"),
        F("include_sub", "아래 부서 포함", "check"),
        F("doc_id", "결재 문서 ID"),
        F("stuck_only", "멈춘 문서만", "check"),
    ]
    sheets = [Sheet(id="docs", label="문서", key=["doc_id"], columns=DOC_COLS, editable=False, row_add=False, row_delete=False,
                    select_query=True),
              Sheet(id="lines", label="결재선", key=["line_no"], columns=LINE_COLS, editable=False, row_add=False, row_delete=False)]
    actions = [Action(id="line_change", label="결재선 변경", need="rw", scope="rows", action_cd="AP.LINE.CHANGE",
                      ask="고른 문서의 칸 하나의 사람을 바꿉니다. 사유와 변경은 기록되고 기안자·보안감사에게 알립니다. 계속하시겠습니까?",
                      params=[F("line_no", "바꿀 칸(순번)", "int", required=True),
                              F("new_emp_no", "새 사람(사번)", required=True),
                              F("reason", "사유", required=True)])]

    # ---- 조회
    def _docs(self, ctx: ScreenContext, cond: dict) -> list[dict]:
        s = ctx.session
        dept_cd = None
        if cond.get("dept_seq"):
            d = s.get(OgDept, int(cond["dept_seq"]))
            dept_cd = d.dept_cd if d else "(없음)"
        res = ap.ap_progress_search(ctx.user.user_seq, cond.get("submitted_from"), cond.get("submitted_to"),
                                    form_seq=int(cond["form_seq"]) if cond.get("form_seq") else None, status=cond.get("status") or "진행",
                                    dept_cd=dept_cd, include_sub=bool(cond.get("include_sub")), doc_id=(cond.get("doc_id") or None),
                                    stuck_only=bool(cond.get("stuck_only")), session=s)
        rows = res["rows"][:LIMIT]
        vers = dict(s.execute(select(ApDoc.doc_id, ApDoc.row_ver).where(ApDoc.doc_id.in_([r["doc_id"] for r in rows]))).all()) if rows else {}
        out = []
        for r in rows:
            cur, dele = r["current"] or {}, r["delegate"] or {}
            out.append({"doc_id": r["doc_id"], "form_name": r["form_name"], "sec_grade": r["sec_grade"], "title": r["title"],
                        "drafter_label": r["drafter_label"], "submitted_at": r["submitted_at"], "badge": r["badge"],
                        "cur_kind": cur.get("line_kind"), "cur_label": cur.get("label"), "cur_arrived_at": cur.get("arrived_at"),
                        "cur_wait_days": cur.get("wait_days"), "delegate_name": dele.get("name"), "stuck_reason": r["stuck_reason"],
                        "erp_reply": r["erp_reply"], "row_ver": vers.get(r["doc_id"])})
        return out

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        if key and ctx.query_from == "docs":  # 위 시트에서 문서를 골랐다: 아래 시트(결재선)만. 열람 이력 `결재진행조회`가 남는다
            res = ap.ap_progress_lines(str(key.get("doc_id") or ""), ctx.user.user_seq, session=ctx.session)
            rows = [{**ln, "acting": f"대결 {ln['actor_name']}" if ln["acting_yn"] else None} for ln in res["lines"]]
            return {"head": None, "sheets": {"lines": {"rows": rows}}}
        return {"head": None, "sheets": {"docs": {"rows": self._docs(ctx, cond)}}}

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        if not has_func(ctx.user, "AP.PROGRESS.EXPORT", session=ctx.session):
            raise Forbidden("결재진행조회 엑셀 권한(AP.PROGRESS.EXPORT)이 없습니다.")
        return {"head": None, "sheets": {"docs": {"rows": self._docs(ctx, cond)}}}

    # ---- [결재선 변경]
    def action_line_change(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if len(rows) != 1:
            raise Invalid("결재선을 바꿀 문서를 하나만 고르십시오.")
        row = rows[0]
        ver = row.get("row_ver")
        res = ap.ap_line_change(str(row.get("doc_id") or ""), ctx.user.user_seq, int(params["line_no"]), str(params["new_emp_no"]).strip(),
                                params.get("reason") or "", int(ver) if str(ver or "").isdigit() else None, session=ctx.session)
        warn = res.get("warnings") or []
        msg = f"{res['doc_id']}의 {res['line_no']}번 칸 결재자를 바꿨습니다." + (f" 안내 {len(warn)}건." if warn else "")
        return {"message": msg, "result": {"doc_id": res["doc_id"], "row_ver": res["row_ver"], "warnings": warn}}
