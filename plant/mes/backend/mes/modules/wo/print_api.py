"""02-08 작업지시목록 출력 주소 (MES 02 5.8절, 9.4절 `GET /api/v1/mes/wo/print/list` (PDF)).

| 주소 | 요청 | 응답 |
|---|---|---|
| `GET /api/v1/mes/wo/print/list?plant_seq=&crew_cds=&plan_from=&plan_to=&statuses=&with_assign=&with_done=&wo_nos=&paper=` | 사람 계정 세션 | PDF(A4 가로, 작업반마다 새 쪽) |

쿼리 문자열의 이름은 02-08 화면의 조회조건 이름과 같다(`query_services.PrintCond`). `crew_cds`·`statuses`·`wo_nos`는 쉼표로 이은 글이다.

- 화면 권한: 02-08의 **읽기와 출력** 권한이 있어야 한다(01 7.1절 `출력`. 없으면 403). 데이터 권한(8.3절): 공장은 읽기 공장이어야 하고(403),
  등급이 출력자의 열람 상한을 넘는 작업지시는 넣지 않는다(규칙 ③). 02-08은 `[MES] 현장공정` 폴더 값(PRODCTL RW 등)을 따른다(8.1절).
- 이 주소를 여는 것이 출력이다: 01 프로그램 사용 기록(`출력`, 화면 02-08)이 남는다(규칙 ②).
- PDF는 PyMuPDF로 만든다(`sy/doc_render.py`와 같은 내장 한글 글꼴 `korea`). 인쇄는 브라우저가 한다(규칙 ④).
- 머리: 제목 "작업지시 목록", 공장, 작업반(반장), 기간, 출력자, 출력일시, 쪽 번호, 등급(목록 행 중 가장 높은 등급). 본문: 작업 순서, 작업지시번호,
  상태, 표시(중단·H 대기·재작업·늦음), 공정·순서, 품번, 품명, 호기품명, 도면번호, 예정 시작 ~ 예정 종료, 조업, 배정 인원(역할별 이름, `배정 인원 넣기`일 때),
  원부적합번호, 확인 칸(빈 칸). 바닥: 등급 표시, 출력자 사번·출력일시.
- `mes/main.py`가 이 모듈의 `router`를 한 줄로 붙인다. 로그인 세션은 앱의 `app.state.session_auth`로 확인한다.
"""

from __future__ import annotations

from urllib.parse import quote

import pymupdf
from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.errors import Forbidden
from plant_common.web import Principal

from ..md.models import MdWorker
from ..sy.services import code_name, prog_use_log, program_by_id, screen_auth
from .query_services import PrintCond, parse_print_cond, print_data, scope_of

PROGRAM_ID = "02-08"
router = APIRouter(prefix="/api/v1/mes/wo", tags=["wo"])

# ---------------------------------------------------------------- PDF 그리기

PAGE_W, PAGE_H = 842.0, 595.0  # A4 가로(pt)
MARGIN = 28.0
FONT = "korea"
ASCII_FONT = "helv"
SIZE = 8.0
ROW_H = 22.0
HEAD_H = 20.0
TABLE_TOP = 96.0
ROWS_PER_PAGE = int((PAGE_H - TABLE_TOP - HEAD_H - 40) // ROW_H)
GRAY = (0.9, 0.9, 0.9)

# (칸, 머리글, 너비 비중). 배정 인원은 `배정 인원 넣기`일 때만 넣는다
COLUMNS = [
    ("sort_no", "순서", 24), ("erp_wo_no", "작업지시번호", 66), ("status_name", "상태", 40), ("marks", "표시", 52),
    ("proc_text", "공정·순서", 48), ("item_no", "품번", 58), ("item_name", "품명", 58), ("unit_name", "호기품명", 50),
    ("drawing_no", "도면번호", 52), ("plan_text", "예정 시작 ~ 예정 종료", 104), ("plan_shift_name", "조업", 24),
    ("assign_text", "배정 인원", 130), ("ncr_no", "원부적합번호", 54), ("check", "확인", 32),
]


def _runs(text: str) -> list[tuple[str, str]]:
    """글을 같은 글꼴로 그릴 토막으로 나눈다. 내장 한글 글꼴(`korea`)은 영문·숫자도 전각 너비로 재서 간격이 벌어지므로
    ASCII 토막은 내장 `helv`로 그린다."""
    out: list[tuple[str, str]] = []
    for ch in text:
        font = ASCII_FONT if ord(ch) < 128 else FONT
        if out and out[-1][0] == font:
            out[-1] = (font, out[-1][1] + ch)
        else:
            out.append((font, ch))
    return out


def _width(text: str, size: float = SIZE) -> float:
    return sum(pymupdf.get_text_length(seg, fontname=font, fontsize=size) for font, seg in _runs(text))


def _draw(page: pymupdf.Page, x: float, y: float, text: str, size: float = SIZE) -> None:
    for font, seg in _runs(text):
        page.insert_text(pymupdf.Point(x, y), seg, fontname=font, fontsize=size)
        x += pymupdf.get_text_length(seg, fontname=font, fontsize=size)


def _fit(text: str, width: float, size: float = SIZE) -> str:
    """칸 너비에 맞게 줄이고 넘치면 …을 붙인다."""
    text = "" if text is None else str(text)
    if _width(text, size) <= width:
        return text
    while text and _width(text + "…", size) > width:
        text = text[:-1]
    return text + "…"


def _grid(with_assign: bool) -> list[tuple[str, str, float]]:
    cols = [c for c in COLUMNS if with_assign or c[0] != "assign_text"]
    avail = PAGE_W - 2 * MARGIN
    total = sum(c[2] for c in cols)
    return [(k, h, w * avail / total) for k, h, w in cols]


def _pages(data: dict) -> list[tuple[dict | None, list[dict]]]:
    """작업반마다 새 쪽. 한 작업반이 쪽을 넘으면 이어 붙인다. 행이 없으면 빈 쪽 하나."""
    out: list[tuple[dict | None, list[dict]]] = []
    for g in data["groups"]:
        rows = g["rows"]
        for i in range(0, len(rows), ROWS_PER_PAGE):
            out.append((g, rows[i:i + ROWS_PER_PAGE]))
    return out or [(None, [])]


def render_list_pdf(data: dict, *, pc: PrintCond, printer: str, printed_at: str, grade_name: str) -> bytes:
    """작업지시목록 PDF 바이트(5.8절)."""
    pages = _pages(data)
    total = len(pages)
    cols = _grid(pc.with_assign)
    plant = data["plant"]
    plant_name = plant.plant_name if plant else str(pc.plant_seq)
    if pc.wo_nos:
        period = f"선택한 작업지시 {len(pc.wo_nos)}건"
    elif pc.plan_from or pc.plan_to:
        period = f"{pc.plan_from.isoformat() if pc.plan_from else ''} ~ {pc.plan_to.isoformat() if pc.plan_to else ''}"
    else:
        period = "전체"
    doc = pymupdf.open()
    try:
        for n, (group, rows) in enumerate(pages, start=1):
            page = doc.new_page(width=PAGE_W, height=PAGE_H)
            ins = lambda x, y, t, size=SIZE: _draw(page, x, y, t, size)  # noqa: E731
            # 머리
            ins(MARGIN, 44, "작업지시 목록", 16)
            right = f"쪽 {n} / {total}"
            ins(PAGE_W - MARGIN - _width(right, 9), 40, right, 9)
            grade_txt = f"등급 {grade_name}"
            ins(PAGE_W - MARGIN - _width(grade_txt, 9), 54, grade_txt, 9)
            crew_label = group["label"] if group else "-"
            ins(MARGIN, 64, _fit(f"공장 {plant_name}    작업반 {crew_label}    기간 {period}", PAGE_W - 2 * MARGIN - 120, 9), 9)
            ins(MARGIN, 78, f"출력자 {printer}    출력일시 {printed_at}", 9)
            # 표 머리
            x = MARGIN
            page.draw_rect(pymupdf.Rect(MARGIN, TABLE_TOP, PAGE_W - MARGIN, TABLE_TOP + HEAD_H), color=(0, 0, 0), fill=GRAY, width=0.5)
            for key, head, w in cols:
                t = _fit(head, w - 4)
                ins(x + (w - _width(t)) / 2, TABLE_TOP + 13.5, t)
                x += w
                page.draw_line(pymupdf.Point(x, TABLE_TOP), pymupdf.Point(x, TABLE_TOP + HEAD_H), color=(0, 0, 0), width=0.5)
            # 본문
            y = TABLE_TOP + HEAD_H
            for r in rows:
                x = MARGIN
                page.draw_rect(pymupdf.Rect(MARGIN, y, PAGE_W - MARGIN, y + ROW_H), color=(0, 0, 0), width=0.5)
                for key, _head, w in cols:
                    val = "" if key == "check" else ("" if r.get(key) is None else r.get(key))
                    ins(x + 2, y + ROW_H / 2 + 3, _fit(str(val), w - 4))
                    x += w
                    page.draw_line(pymupdf.Point(x, y), pymupdf.Point(x, y + ROW_H), color=(0, 0, 0), width=0.5)
                y += ROW_H
            if not rows:
                ins(MARGIN, TABLE_TOP + HEAD_H + 22, "조건에 맞는 작업지시가 없습니다.", 10)
            # 바닥
            ins(MARGIN, PAGE_H - 22, f"등급 {grade_name}", 8)
            foot = f"출력자 {printer} · {printed_at}"
            ins(PAGE_W - MARGIN - _width(foot, 8), PAGE_H - 22, foot, 8)
        return doc.tobytes()
    finally:
        doc.close()


# ---------------------------------------------------------------- 주소


async def _user(request: Request) -> Principal:
    """앱의 세션 인증(`app.state.session_auth`)으로 로그인한 사람을 받는다."""
    return await request.app.state.session_auth.dependency()(request)


def _printer_label(s: Session, user: Principal) -> str:
    w = s.get(MdWorker, user.emp_seq) if user.emp_seq else None
    if w is not None:
        return f"{w.worker_name} ({w.emp_no})"
    return user.user_name or user.user_id


@router.get("/print/list", summary="작업지시목록 PDF (02-08)")
def print_list(request: Request, user: Principal = Depends(_user)):
    database = request.app.state.system.database
    raw = dict(request.query_params)
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        auth = screen_auth(s, user, PROGRAM_ID)
        if not auth.can_read or not auth.can_print:
            raise Forbidden("'작업지시목록'을 출력할 권한이 없습니다.")
        pc = parse_print_cond(s, raw)
        sc = scope_of(s, user)
        if pc.plant_seq not in sc.plants:
            raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")
        data = print_data(s, sc, pc)
        now = clock.now()
        pdf = render_list_pdf(data, pc=pc, printer=_printer_label(s, user), printed_at=now.strftime("%Y-%m-%d %H:%M:%S"),
                              grade_name=code_name(data["grade"], session=s) or "-")
        prog = program_by_id(s, PROGRAM_ID)
        if prog is not None:
            prog_use_log(s, program_seq=prog.program_seq, action="출력", user_seq=user.user_seq, worker_seq=user.emp_seq,
                         row_count=data["count"], params_summary=str(pc.as_query())[:500])
        s.flush()
        name = quote(f"작업지시목록-{now.strftime('%Y%m%d%H%M')}.pdf")
        return Response(content=pdf, media_type="application/pdf",
                        headers={"Cache-Control": "no-store", "Content-Disposition": f"inline; filename*=UTF-8''{name}",
                                 "X-Print-Count": str(data["count"])})
