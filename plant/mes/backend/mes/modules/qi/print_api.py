"""05-03 공정이동표 출력 주소 (MES 05 5.11절 [출력], 7.17절, 9.3절 `/api/v1/mes/qi/…`(travelers)).

| 주소 | 요청 | 응답 |
|---|---|---|
| `GET /api/v1/mes/qi/travelers/{itp_seq}/print` | 사람 계정 세션 | PDF(A4 가로). 확인한 이동표면 확인 때 만든 출력본이 아니라 **지금 기록**으로 다시 그린다(확인 출력본은 01 첨부 `print_attach_group_seq`) |

- 화면 권한: 05-03의 **읽기와 출력** 권한(01 7.1절, 없으면 403). 데이터 권한: ITP 공장이 읽기 공장이어야 한다(403). 등급: ITP 등급이 사용자의 열람 상한(`grade_ceiling`)보다 높으면 403(7.1절 "출력본도 같은 등급", 8.3절).
- 이 주소를 여는 것이 출력이다: 01 프로그램 사용 기록(`출력`, 화면 05-03).
- PDF는 PyMuPDF 내장 한글 글꼴(`korea`)로 그린다(02-08과 같다). `render_trv_pdf`는 [이동표 확인]의 출력본(`trv_services.trv_confirm`)도 만든다.
- `mes/main.py`가 이 모듈의 `router`를 한 줄로 붙인다.
"""

from __future__ import annotations

from urllib.parse import quote

import pymupdf
from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.errors import Forbidden, NotFound
from plant_common.web import Principal

PROGRAM_ID = "05-03"
router = APIRouter(prefix="/api/v1/mes/qi", tags=["qi"])

PAGE_W, PAGE_H = 842.0, 595.0
MARGIN = 24.0
FONT = "korea"
SIZE = 6.5
ROW_H = 18.0
TOP = 92.0
COLS = [  # (칸, 머리글, 너비)
    ("row_no", "No", 18), ("erp_wo_no", "작업지시", 62), ("proc", "공정", 46), ("wc", "WC·작업반", 54), ("start_at", "시작", 50),
    ("proc_done_at", "공정완료", 50), ("act", "활동", 108), ("pt_self", "자체", 58), ("pt_ai", "공인검사원", 58), ("pt_owner", "발주처", 58),
    ("sign_worker", "작업자", 60), ("sign_inspector", "검사원", 60), ("sign_ai", "공인검사원 서명", 72), ("sign_owner", "발주처 서명", 70),
]


def _txt(v) -> str:
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%m-%d %H:%M") if hasattr(v, "hour") else v.strftime("%m-%d")
    return str(v)


def _cell(c: dict | None) -> str:
    if not c:
        return ""
    d = c.get("date")
    return f"{c.get('text') or ''} {d.strftime('%m-%d') if hasattr(d, 'strftime') else (d or '')}".strip()


def _fit(page_text: str, width: float) -> str:
    t = page_text
    while t and pymupdf.get_text_length(t, fontname=FONT, fontsize=SIZE) > width - 3:
        t = t[:-1]
    return t


def _values(r: dict) -> dict:
    v = {"row_no": r["row_no"], "erp_wo_no": (r["erp_wo_no"] or "") + (" 재작업" if r.get("is_rework") else ""),
         "proc": " ".join(x for x in (r.get("proc_cd"), r.get("proc_name")) if x), "wc": " / ".join(x for x in (r.get("wc_cd"), r.get("crew_cd")) if x),
         "start_at": _txt(r.get("start_at")), "proc_done_at": _txt(r.get("proc_done_at")), "act": f"{r['act_no']} {r['act_name']}"}
    for col in ("pt_self", "pt_ai", "pt_owner"):
        v[col] = " ".join(x for x in (r.get(f"{col}_kind"), r.get(f"{col}_status"), r.get(f"{col}_insp_no")) if x)
    for col in ("sign_worker", "sign_inspector", "sign_ai", "sign_owner"):
        v[col] = _cell(r.get(col))
    return v


def render_trv_pdf(grid: dict, *, printer: str, printed_at: str, grade_name: str) -> bytes:
    """공정 이동표 PDF. 제목 "공정 이동표 {ITP번호} Rev.{n}"(3.6절), 머리(생산계획·품번·품명·호기·도면·Lot·프로젝트·매출처·상태), 본문 시트, 바닥(등급·출력자)."""
    h = grid["head"]
    rows = grid["rows"]
    total_w = sum(w for _, _, w in COLS)
    scale = (PAGE_W - 2 * MARGIN) / total_w
    per_page = max(1, int((PAGE_H - TOP - 50) // ROW_H))
    pages = [rows[i:i + per_page] for i in range(0, len(rows), per_page)] or [[]]
    doc = pymupdf.open()
    try:
        for pno, chunk in enumerate(pages, start=1):
            page = doc.new_page(width=PAGE_W, height=PAGE_H)
            ins = lambda x, y, t, size=SIZE: page.insert_text((x, y), t, fontname=FONT, fontsize=size)  # noqa: E731
            ins(MARGIN, 32, f"공정 이동표 {h['itp_no']} Rev.{h['rev_no']}", 14)
            ins(MARGIN, 50, f"생산계획 {h.get('erp_plan_no') or ''} · 품번 {h.get('item_no') or ''} · 품명 {h.get('item_name') or ''} · "
                            f"호기품명 {h.get('unit_name') or ''} · 도면 {h.get('drawing_no') or ''}", 8)
            ins(MARGIN, 63, f"생산 Lot {h.get('prod_lot_no') or ''} · 프로젝트 {h.get('pjt_no') or ''} {h.get('pjt_name') or ''} · "
                            f"매출처 {h.get('cust_name') or ''} · 이동표 {h.get('trv_status')} · 확인 {h.get('confirmed_by_nm') or ''}", 8)
            ins(PAGE_W - MARGIN - 60, 32, f"{pno} / {len(pages)}", 8)
            x = MARGIN
            y = TOP - 6
            for key, label, w in COLS:
                cw = w * scale
                page.draw_rect(pymupdf.Rect(x, y - 10, x + cw, y + 4), color=(0, 0, 0), fill=(0.9, 0.9, 0.9), width=0.4)
                ins(x + 1.5, y, _fit(label, cw))
                x += cw
            y += ROW_H - 4
            for r in chunk:
                v = _values(r)
                x = MARGIN
                for key, _label, w in COLS:
                    cw = w * scale
                    page.draw_rect(pymupdf.Rect(x, y - 12, x + cw, y + ROW_H - 12), color=(0, 0, 0), width=0.3)
                    ins(x + 1.5, y, _fit(str(v.get(key) or ""), cw))
                    x += cw
                y += ROW_H
            ins(MARGIN, PAGE_H - 20, f"등급 {grade_name}", 8)
            foot = f"출력자 {printer} · {printed_at}"
            ins(PAGE_W - MARGIN - pymupdf.get_text_length(foot, fontname=FONT, fontsize=8), PAGE_H - 20, foot, 8)
        return doc.tobytes()
    finally:
        doc.close()


async def _user(request: Request) -> Principal:
    return await request.app.state.session_auth.dependency()(request)


@router.get("/travelers/{itp_seq}/print", summary="공정이동표 PDF (05-03)")
def print_traveler(itp_seq: int, request: Request, user: Principal = Depends(_user)):
    from ..sy.services import code_name, data_scope, grade_ceiling, grade_level, prog_use_log, program_by_id, screen_auth
    from .common import user_name
    from .models import QiItp
    from .trv_services import trv_grid

    database = request.app.state.system.database
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        auth = screen_auth(s, user, PROGRAM_ID)
        if not auth.can_read or not auth.can_print:
            raise Forbidden("'공정이동표'를 출력할 권한이 없습니다.")
        itp = s.get(QiItp, itp_seq)
        if itp is None:
            raise NotFound("ITP가 없습니다.")
        if itp.plant_seq not in data_scope(user, "공장", session=s)["read"]:
            raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")
        if grade_level(itp.sec_grade, session=s) > grade_level(grade_ceiling(user, session=s), session=s):  # 7.1·8.3절: 출력본도 ITP 등급
            raise Forbidden("이 ITP의 등급이 열람 상한을 넘어 출력할 수 없습니다.")
        grid = trv_grid(itp.itp_seq, session=s)
        now = clock.now()
        pdf = render_trv_pdf(grid, printer=user_name(user.user_seq, s) or user.user_id, printed_at=now.strftime("%Y-%m-%d %H:%M"),
                             grade_name=code_name(itp.sec_grade, session=s) or "-")
        prog = program_by_id(s, PROGRAM_ID)
        if prog is not None:
            prog_use_log(s, program_seq=prog.program_seq, action="출력", user_seq=user.user_seq, worker_seq=user.emp_seq,
                         row_count=len(grid["rows"]), params_summary=f"itp_seq={itp_seq}")
        s.flush()
        name = quote(f"공정이동표-{itp.itp_no}-Rev{itp.rev_no}.pdf")
        return Response(content=pdf, media_type="application/pdf",
                        headers={"Cache-Control": "no-store", "Content-Disposition": f"inline; filename*=UTF-8''{name}"})


# ---------------------------------------------------------------- 05-17 검사성적서 (검사 기록 에이전트, 2026-12-09)
# `GET /api/v1/mes/qi/reports/{insp_seq}/print` — 05 5.25절, 9.3절 `reports`. 05-17의 읽기·출력 권한, 공장 데이터 권한, 등급(검사 기록 등급이
# 열람 상한을 넘으면 403), 확정된 기록만(409 `not_confirmed`), 사용 기록 `출력`. 양식은 `report_services.render_report_pdf`.

REPORT_PROGRAM_ID = "05-17"


@router.get("/reports/{insp_seq}/print", summary="검사성적서 PDF (05-17)")
def print_report(insp_seq: int, request: Request, user: Principal = Depends(_user)):
    from ..sy.services import data_scope, grade_ceiling, grade_level, prog_use_log, program_by_id, screen_auth
    from .common import user_name
    from .models import QiInsp
    from .report_services import render_report_pdf, report_kind

    database = request.app.state.system.database
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        auth = screen_auth(s, user, REPORT_PROGRAM_ID)
        if not auth.can_read or not auth.can_print:
            raise Forbidden("'검사성적서'를 출력할 권한이 없습니다.")
        i = s.get(QiInsp, insp_seq)
        if i is None:
            raise NotFound("검사 기록이 없습니다.")
        if i.plant_seq not in data_scope(user, "공장", session=s)["read"]:
            raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")
        if grade_level(i.sec_grade, session=s) > grade_level(grade_ceiling(user, session=s), session=s):  # 5.25·8.3절: 등급은 검사 기록의 등급
            raise Forbidden("이 검사 기록의 등급이 열람 상한을 넘어 출력할 수 없습니다.")
        pdf = render_report_pdf(i.insp_seq, printer=user_name(user.user_seq, s) or user.user_id, session=s)
        prog = program_by_id(s, REPORT_PROGRAM_ID)
        if prog is not None:
            prog_use_log(s, program_seq=prog.program_seq, action="출력", user_seq=user.user_seq, worker_seq=user.emp_seq, row_count=1,
                         params_summary=f"insp_seq={insp_seq}")
        s.flush()
        name = quote(f"{report_kind(i, s)}-{i.insp_no}.pdf")
        return Response(content=pdf, media_type="application/pdf",
                        headers={"Cache-Control": "no-store", "Content-Disposition": f"inline; filename*=UTF-8''{name}"})
