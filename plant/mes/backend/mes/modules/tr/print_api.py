"""06-05 추적결과출력 PDF (MES 06 5.5절, 7.16절, 8.3절). 06-01·06-02·06-03·06-04의 [출력]이 여는 출력 양식.

| 주소 | 요청 | 응답 |
|---|---|---|
| `GET /api/v1/mes/tr/print?src=정추적·역추적·계보도&plant_seq=&…` | 사람 계정 세션. 쿼리는 06-01·06-02·06-03의 조회조건 이름 그대로(`start_kind`·`start_value`·…, `target_kind`·`target_key`·…, `center_kind`·`center_key`·…) | PDF(A4 가로) |
| `GET /api/v1/mes/tr/cases/{case_seq}/print` | 사람 계정 세션 | PDF. 06-04의 출력이라 그 조사의 첨부(`result_attach_group_seq`, 출처 `시스템생성`)로 남긴다 |

- 화면 권한: 06-05의 **읽기와 출력** 권한(없으면 403). 데이터 권한: 조회조건의 공장이 읽기 공장이어야 한다(403).
- 등급(5.5절 규칙 ①, 7.16절): 출력 등급 = 결과에 든 호기 등급 중 가장 높은 것(추적조사는 조사의 등급). 01 `can_view_doc(작업자, 등급, '관리화면')`가 `거부`(열람 상한 초과)면 403,
  `print`가 허용이 아니면(대외비 이상은 보기 전용) 403이다. 출력자·일시·등급은 쪽 바닥에 적는다. 이 주소를 여는 것이 출력이다: 01 프로그램 사용 기록(`출력`, 06-05)에 한 줄.
- 결과는 화면과 같은 처리(`screens/_common.py`의 조회조건 해석·시트 행 만들기)로 만든다. 계보도는 그림 대신 마디·간선 목록(깊이 들여쓰기)으로 내보낸다(12절).
- PDF는 PyMuPDF 내장 한글 글꼴(`korea`)로 그린다. `mes/main.py`가 이 모듈의 `router`를 한 줄로 붙인다.
"""

from __future__ import annotations

from urllib.parse import quote

import pymupdf
from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen import REGISTRY, ScreenContext
from plant_common.web import Principal

PROGRAM_ID = "06-05"
router = APIRouter(prefix="/api/v1/mes/tr", tags=["tr"])

PAGE_W, PAGE_H = 842.0, 595.0
MARGIN, SIZE, ROW_H = 24.0, 6.8, 13.0
FONT, ASCII_FONT = "korea", "helv"


# ---------------------------------------------------------------- 글 그리기 (wo/print_api와 같은 방식)

def _runs(text: str) -> list[tuple[str, str]]:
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


def _fit(text, width: float, size: float = SIZE) -> str:
    text = "" if text is None else str(text)
    if _width(text, size) <= width - 3:
        return text
    while text and _width(text + "…", size) > width - 3:
        text = text[:-1]
    return text + "…"


def _txt(v) -> str:
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d %H:%M") if hasattr(v, "hour") else v.strftime("%Y-%m-%d")
    if isinstance(v, bool):
        return "예" if v else ""
    return str(v)


def render_pdf(title: str, meta: list[str], sections: list[dict], *, grade_name: str, printer: str, printed_at: str) -> bytes:
    """제목, 머리 줄들(조회조건·색인 기준 시각·요약), 구역들(`{title, cols: [(키, 머리글, 너비)], rows: [dict]}`)을 쪽에 나눠 그린다. 바닥에 등급·출력자·일시·쪽."""
    doc = pymupdf.open()
    avail = PAGE_W - 2 * MARGIN
    state = {"page": None, "y": 0.0, "n": 0}

    def new_page():
        state["n"] += 1
        p = doc.new_page(width=PAGE_W, height=PAGE_H)
        state["page"], state["y"] = p, 40.0
        _draw(p, MARGIN, 26, title if state["n"] == 1 else f"{title} (이어서)", 13)
        _draw(p, MARGIN, PAGE_H - 18, f"등급 {grade_name}", 8)
        foot = f"출력자 {printer} · {printed_at}"
        _draw(p, PAGE_W - MARGIN - _width(foot, 8), PAGE_H - 18, foot, 8)
        _draw(p, PAGE_W / 2 - 10, PAGE_H - 18, f"{state['n']}", 8)

    def need(h: float):
        if state["page"] is None or state["y"] + h > PAGE_H - 34:
            new_page()

    try:
        need(0)
        for line in meta:
            need(12)
            _draw(state["page"], MARGIN, state["y"] + 8, _fit(line, avail, 8), 8)
            state["y"] += 12
        for sec in sections:
            cols = sec["cols"]
            total = sum(w for _, _, w in cols) or 1
            widths = [w * avail / total for _, _, w in cols]
            need(ROW_H * 3)
            state["y"] += 6
            _draw(state["page"], MARGIN, state["y"] + 9, f"{sec['title']} ({len(sec['rows'])})", 9)
            state["y"] += 14

            def head_row():
                x = MARGIN
                pg = state["page"]
                for (k, label, _), w in zip(cols, widths):
                    pg.draw_rect(pymupdf.Rect(x, state["y"], x + w, state["y"] + ROW_H), color=(0, 0, 0), fill=(0.9, 0.9, 0.9), width=0.4)
                    _draw(pg, x + 1.5, state["y"] + 9, _fit(label, w))
                    x += w
                state["y"] += ROW_H

            need(ROW_H * 2)
            head_row()
            for r in sec["rows"]:
                if state["y"] + ROW_H > PAGE_H - 34:
                    new_page()
                    head_row()
                x = MARGIN
                pg = state["page"]
                for (k, _, _), w in zip(cols, widths):
                    pg.draw_rect(pymupdf.Rect(x, state["y"], x + w, state["y"] + ROW_H), color=(0, 0, 0), width=0.3)
                    _draw(pg, x + 1.5, state["y"] + 9, _fit(_txt(r.get(k)), w))
                    x += w
                state["y"] += ROW_H
        return doc.tobytes()
    finally:
        doc.close()


# ---------------------------------------------------------------- 결과 → 구역

def _kind_name(s, v) -> str | None:
    from ..sy.services import code_name

    return code_name(v, session=s) if (v and str(v).isdigit() and len(str(v)) == 7) else v


def _forward_sections(s, res: dict, rows: dict) -> list[dict]:
    imp = [{**r, "kind": _kind_name(s, r["kind_cd"])} for r in rows["impacts"]["rows"]]
    return [
        {"title": "영향 목록", "cols": [("depth", "단계", 30), ("kind", "마디종류", 55), ("key", "번호", 130), ("label", "품명", 150), ("state", "상태", 60),
                                    ("heat_no", "용해번호", 70), ("unit_no", "호기번호", 105), ("wo_no", "작업지시번호", 85), ("repair_rev", "차수", 30),
                                    ("open_ncr_no", "미결 부적합", 85), ("book_text", "데이터북", 130)], "rows": imp},
        {"title": "호기별 요약", "cols": [("unit_no", "호기번호", 120), ("unit_name", "호기품명", 150), ("item_cnt", "품목 수", 45), ("joint_cnt", "이음 수", 45),
                                       ("joint_text", "이음(합격/불합격/미판정)", 110), ("open_ncr", "미결 부적합", 60), ("book_text", "데이터북", 150),
                                       ("last_submit_date", "마지막 제출일", 70), ("issued_affected", "발행본 영향", 55)], "rows": rows["units"]["rows"]},
        {"title": "남은 자재", "cols": [("kind", "구분", 45), ("key", "번호", 140), ("remain_qty", "남은 수량", 70), ("unit", "단위", 35), ("location", "위치", 140),
                                     ("state", "상태", 60), ("issue_text", "출고번호·행", 90)], "rows": rows["remains"]["rows"]},
    ]


def _backward_sections(res: dict, rows: dict) -> list[dict]:
    return [
        {"title": "자재", "cols": [("plan_no", "생산계획", 85), ("owner_no", "이음·작업지시", 95), ("role", "구분", 35), ("piece_no", "피스", 115), ("tag_no", "식별표", 95),
                                  ("item_text", "품번·품명", 140), ("lot_no", "LotNo", 90), ("heat_no", "용해번호", 65), ("cert_no", "성적서번호", 100),
                                  ("match_result", "대조", 35), ("issue_text", "출고", 70)], "rows": rows["materials"]["rows"]},
        {"title": "용접", "cols": [("joint_no", "이음번호", 90), ("repair_rev", "차수", 28), ("pass_no", "패스", 28), ("layer", "층", 35), ("welder_text", "용접사", 55),
                                  ("wpq_no", "WPQ", 100), ("process", "프로세스", 45), ("wps_text", "WPS·Rev", 100), ("tag_no", "재료 식별표", 95), ("mfr_lot", "제조 Lot", 75),
                                  ("at", "시작", 85), ("result_no", "실적번호", 90)], "rows": rows["welds"]["rows"]},
        {"title": "검사·부적합", "cols": [("row_kind", "구분", 35), ("owner_no", "이음·작업지시", 100), ("no", "번호", 95), ("method", "형태·방법", 60), ("repair_rev", "차수", 28),
                                       ("judge", "판정", 45), ("state", "상태·세부", 90), ("disp", "처리유형", 55), ("target_text", "대상", 120), ("rework", "재작업지시", 110)],
         "rows": rows["insps"]["rows"]},
        {"title": "PWHT", "cols": [("charge_no", "차지번호", 100), ("judge", "판정", 45), ("judge_date", "판정일", 70), ("state", "상태", 60)], "rows": rows["pwht"]["rows"]},
        {"title": "하위 품목", "cols": [("lot_no", "생산 LotNo", 120), ("plan_no", "생산계획", 100), ("item_name", "품명", 160), ("status", "상태", 60)], "rows": rows["subs"]["rows"]},
    ]


def _graph_sections(rows: dict) -> list[dict]:
    nodes = [{**r, "key": ("  " * abs(r["depth"])) + r["key"]} for r in rows["nodes"]["rows"]]
    return [
        {"title": "마디(깊이 들여쓰기)", "cols": [("depth", "깊이", 30), ("side", "구분", 40), ("key", "번호", 190), ("label", "표시", 210), ("state", "상태", 70), ("unit_no", "호기번호", 110)],
         "rows": nodes},
        {"title": "간선", "cols": [("from_key", "아래 마디", 190), ("to_key", "위 마디", 190), ("kind", "종류", 55), ("class", "분류", 40), ("repair_rev", "차수", 30),
                                  ("attr", "속성", 55), ("is_void", "무효", 30)], "rows": rows["edges"]["rows"]},
    ]


def _ctx(request: Request, s, user: Principal) -> ScreenContext:
    from ..sy.services import screen_auth

    auth = screen_auth(s, user, PROGRAM_ID)
    if not auth.can_read or not auth.can_print:
        raise Forbidden("'추적결과출력'을 출력할 권한이 없습니다.")
    return ScreenContext(session=s, user=user, auth=auth, screen=REGISTRY[PROGRAM_ID])


def build_trace_pdf(s, user: Principal, ctx: ScreenContext, src: str, cond: dict) -> tuple[bytes, str, int, str]:
    """`(pdf, 파일 이름, 행 수, 등급 코드)`. 화면과 같은 처리로 결과를 만들고 등급을 검사한다."""
    from ..sy.services import code_name
    from . import trace_services as ts
    from .screens import _common as c
    from .screens.s06_03 import graph_rows
    from .services import TrReject, trace_backward, trace_forward
    from ..sy.admin_services import user_names

    printer = (user_names(s, {user.user_seq}).get(user.user_seq)) or user.user_id
    now = clock.now()
    stamp = now.strftime("%Y-%m-%d %H:%M")
    try:
        if src == "정추적":
            start, opts = c.forward_args(ctx, cond)
            res = trace_forward(start, opts, session=s)
            rows = c.forward_sheets(s, res)
            head = c.forward_head(s, start, res)
            grade = c.result_grade(s, res)
            c.need_grade_print(s, user, grade, PROGRAM_ID)
            cond_text = f"조회조건: 정추적 · {start['kind']} {start['key']}" + (f" · WPS Rev {start['rev']}" if start.get("rev") else "") + (
                f" · 프로세스 {start['process']}" if start.get("process") else "") + (f" · 기간 {opts['from'] or ''}~{opts['to'] or ''}" if opts["from"] or opts["to"] else "")
            meta = [cond_text, f"색인 기준 시각: {head['as_of'] or '-'}", f"시작 요약: {head['start_summary']}", f"결과 요약: {head['result_summary']}"] + (
                [f"경고: {head['warning']}"] if head["warning"] else [])
            secs, title, n = _forward_sections(s, res, rows), "정추적 결과", len(res["nodes"])
        elif src == "역추적":
            target, opts = c.backward_args(ctx, cond)
            res = trace_backward(target, opts, session=s)
            rows = c.backward_sheets(s, res)
            head = c.backward_head(s, target, res)
            grade = c.result_grade(s, res)
            c.need_grade_print(s, user, grade, PROGRAM_ID)
            meta = [f"조회조건: 역추적 · {target['kind']} {target['key']}", f"색인 기준 시각: {head['as_of'] or '-'}", f"대상 요약: {head['target_summary']}",
                    f"결과 요약: {head['result_summary']}"] + ([f"경고: {head['warning']}"] if head["warning"] else [])
            secs, title, n = _backward_sections(res, rows), "역추적 결과", len(res["materials"]) + len(res["welds"])
        elif src == "계보도":
            c.need_read_plant(ctx, cond.get("plant_seq"))
            res = ts.graph(cond.get("center_kind") or "식별표", str(cond.get("center_key") or "").strip(), direction=cond.get("direction") or "둘 다",
                           depth=int(cond.get("depth") or 3), show_records=c.flag_default(cond, "show_records", True), plants=[int(cond["plant_seq"])], session=s)
            rows = graph_rows(res)
            grade = c.result_grade(s, res)
            c.need_grade_print(s, user, grade, PROGRAM_ID)
            meta = [f"조회조건: 계보도 · {cond.get('center_kind')} {cond.get('center_key')} · 방향 {cond.get('direction') or '둘 다'} · 깊이 {cond.get('depth') or 3}",
                    f"색인 기준 시각: {res['as_of'] or '-'}"] + ([res["message"]] if res.get("message") else [])
            secs, title, n = _graph_sections(rows), "계보도(마디·간선 목록)", len(res["nodes"])
        else:
            raise Invalid("출력 종류(src)는 정추적·역추적·계보도 중 하나입니다.")
    except TrReject as e:
        raise Invalid(e.message or e.code) from e
    pdf = render_pdf(title, meta, secs, grade_name=code_name(grade, session=s) or "-", printer=printer, printed_at=stamp)
    return pdf, f"추적결과-{src}-{now:%Y%m%d%H%M}.pdf", n, grade


def _log_print(s, user: Principal, rows: int, summary: str) -> None:
    from ..sy.services import prog_use_log, program_by_id

    prog = program_by_id(s, PROGRAM_ID)
    if prog is not None:
        prog_use_log(s, program_seq=prog.program_seq, action="출력", user_seq=user.user_seq, worker_seq=user.emp_seq, row_count=rows, params_summary=summary[:200])
    s.flush()


def _response(pdf: bytes, name: str) -> Response:
    return Response(content=pdf, media_type="application/pdf", headers={"Cache-Control": "no-store", "Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}"})


async def _user(request: Request) -> Principal:
    return await request.app.state.session_auth.dependency()(request)


def _cond_of(request: Request) -> dict:
    q = dict(request.query_params)
    for k in ("plant_seq", "worker_seq", "depth", "case_seq"):
        if q.get(k) not in (None, ""):
            try:
                q[k] = int(q[k])
            except ValueError:
                raise Invalid(f"{k}는 숫자여야 합니다.") from None
    return q


@router.get("/print", summary="추적결과 PDF (06-05)")
def print_trace(request: Request, user: Principal = Depends(_user)):
    database = request.app.state.system.database
    cond = _cond_of(request)
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        ctx = _ctx(request, s, user)
        if not cond.get("plant_seq"):
            raise Invalid("공장(plant_seq)을 넣으십시오.")
        pdf, name, n, _grade = build_trace_pdf(s, user, ctx, cond.get("src") or "정추적", cond)
        _log_print(s, user, n, f"src={cond.get('src')}")
        return _response(pdf, name)


@router.get("/cases/{case_seq}/print", summary="추적조사 PDF (06-05, 06-04의 출력)")
def print_case(case_seq: int, request: Request, user: Principal = Depends(_user)):
    from ..sy.attach_services import attach_put
    from ..sy.services import code_name
    from . import survey_services as sv
    from .models import TrCase
    from ..sy.admin_services import user_names
    from .screens._common import need_grade_print, need_read_plant

    database = request.app.state.system.database
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        ctx = _ctx(request, s, user)
        c = s.get(TrCase, case_seq)
        if c is None:
            raise NotFound("없는 추적조사입니다.")
        need_read_plant(ctx, c.plant_seq)
        need_grade_print(s, user, c.sec_grade, PROGRAM_ID)
        items = sv.items_of(case_seq, session=s)
        names = user_names(s, {user.user_seq, c.closed_by})
        now = clock.now()
        meta = [f"조사번호 {c.case_no} · 계기 {code_name(c.trigger, session=s)} · 접수일 {c.recv_date} · 상태 {code_name(c.status, session=s)}",
                f"시작 {code_name(c.start_kind, session=s)} {c.start_key}" + (f" · 기록 기간 {c.from_date or ''}~{c.to_date or ''}" if c.from_date or c.to_date else "")
                + f" · 색인 기준 시각 {c.index_as_of or '-'}",
                f"통보 내용: {c.notice_text}"] + ([f"결론: {c.conclusion} ({names.get(c.closed_by) or ''} {c.closed_at:%Y-%m-%d %H:%M})"] if c.conclusion and c.closed_at else [])
        rows = [{"line_no": i.line_no, "kind": code_name(i.node_kind, session=s), "key": i.node_key, "unit_no": i.unit_no, "state_text": i.state_text,
                 "action": code_name(i.action, session=s), "reason": i.reason, "follow_no": i.follow_no, "acted_at": i.acted_at,
                 "book": f"{i.book_no or ''} {code_name(i.book_status, session=s) or ''}".strip()} for i in items]
        secs = [{"title": "영향 행과 조치", "cols": [("line_no", "행", 25), ("kind", "마디종류", 50), ("key", "번호", 130), ("unit_no", "호기", 100), ("state_text", "저장 때 상태", 60),
                                                    ("book", "데이터북", 100), ("action", "조치", 55), ("reason", "판단 근거", 170), ("follow_no", "후속 번호", 80),
                                                    ("acted_at", "조치일시", 80)], "rows": rows}]
        pdf = render_pdf(f"추적조사 {c.case_no}", meta, secs, grade_name=code_name(c.sec_grade, session=s) or "-", printer=names.get(user.user_seq) or user.user_id,
                         printed_at=now.strftime("%Y-%m-%d %H:%M"))
        name = f"추적조사-{c.case_no}.pdf"
        from ..md.screens._common import write_plants
        from ..sy.services import has_func
        from .screens.s06_04 import FUNC as CASE_FUNC

        # 06-04에서 만든 출력은 그 조사의 첨부로 남긴다(5.5절 규칙 ②). 첨부를 남기는 것은 조사를 고치는 일이므로 그 조사의 쓰기 공장과 기능 `TR.CASE`가 있을 때만 한다.
        # 읽기 권한만 있는 사람의 GET은 PDF만 받고 조사 행·첨부는 바뀌지 않는다
        if c.plant_seq in write_plants(ctx) and has_func(user, CASE_FUNC, session=s):
            grp, _ = attach_put(c.result_attach_group_seq, [(name, pdf)], c.sec_grade, "자사", "06", "tr_case", c.case_seq, "시스템생성", session=s)
            c.result_attach_group_seq = grp
        _log_print(s, user, len(rows), f"case_seq={case_seq}")
        return _response(pdf, name)
