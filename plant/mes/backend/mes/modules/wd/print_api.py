"""04-18 이음일람표출력 주소 (MES 04 5.26절, 9.2절 `/api/v1/mes/wd/…` `print`).

| 주소 | 요청 | 응답 |
|---|---|---|
| `GET /api/v1/mes/wd/print/weldmap?erp_wo_no=` (또는 `wo_seq=`·`map_seq=`) | 사람 계정 세션 | PDF(A4 가로 일람표, 끝에 weld map 그림) |
| `GET /api/v1/mes/wd/print/joint-tags?erp_wo_no=&joint_nos=` | 사람 계정 세션 | PDF(이음 꼬리표 라벨, 이음마다 한 장, 크기 `mt.label_size`) |

`joint_nos`는 쉼표로 이은 이음번호(비우면 무효가 아닌 이음 전부). 둘 다 `04-18` 화면의 **읽기와 출력** 권한이 있어야 하고(없으면 403) 일람표의 공장은
읽기 공장이어야 한다(403, 8.3절). 이 주소를 여는 것이 출력이다: 01 프로그램 사용 기록(`출력`, 화면 04-18)이 남는다(규칙 ①).

- 모든 이음 행은 등급으로 거르지 않는다(8.3절). weld map 그림은 01 첨부 등급으로 막는다: 출력하는 사람의 열람 상한을 넘는 파일은 넣지 않고 그렇게 적는다.
- 06 데이터북이 부르는 처리: `weldmap_pdf(s, map_seq, printer=…)`(일람표 PDF 바이트). 06이 첨부로 보존한다(규칙 ②).
- 꼬리표의 QR은 03 라벨과 같이 **Code 128 바코드**로 그린다(`mt/label.py` 머리말: QR 라이브러리를 의존성에 더하지 않았다. 담긴 글은 이음번호 그대로다).
- PDF는 PyMuPDF로 만든다(내장 한글 글꼴 `korea`, 영문·숫자는 `helv`). 인쇄는 브라우저가 한다.
- `mes/main.py`가 이 모듈의 `router`를 한 줄로 붙인다.
"""

from __future__ import annotations

from urllib.parse import quote

import pymupdf
from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.web import Principal

from ..md.models import MdItem
from ..mt.label import draw_barcode, label_size_mm
from ..sy import attach_services as att
from ..sy.models import SyAttachFile
from ..sy.services import data_scope, grade_ceiling, grade_level, prog_use_log, program_by_id, screen_auth
from ..wo.models import WoWorkorder
from ..wo.print_api import GRAY, MARGIN, PAGE_H, PAGE_W, _draw, _fit, _printer_label, _width
from . import weldmap_services as wm
from .models import WdWeldmap

PROGRAM_ID = "04-18"
router = APIRouter(prefix="/api/v1/mes/wd", tags=["wd"])

SIZE = 6.5
ROW_H = 17.0
HEAD_H = 24.0
TABLE_TOP = 104.0
ROWS_PER_PAGE = int((PAGE_H - TABLE_TOP - HEAD_H - 34) // ROW_H)

# (칸, 머리글, 너비 비중)
COLUMNS = [
    ("joint_no", "이음번호", 62), ("jt_abbr", "유형", 22), ("location", "위치", 44), ("weld_position", "자세", 26), ("size_text", "외경×두께", 46),
    ("base_a_text", "모재 A (번호·용해번호)", 74), ("base_b_text", "모재 B (번호·용해번호)", 74), ("wps_text", "WPS·Rev", 64), ("welders_text", "용접사", 40),
    ("filler_lot", "재료 분류·Lot", 70), ("temp_text", "예열·층간", 50), ("weld_day", "용접일", 40), ("nde_result", "검사 요구와 결과(검사번호)", 110),
    ("repair_text", "보수·부적합", 46), ("pwht_charge_no", "PWHT", 44), ("status_text", "최종 상태", 46),
]
FIELDS = [c[0] for c in COLUMNS]


def _dim(v) -> str:
    return "" if v is None else f"{v.normalize():f}"


def _cell_rows(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({**r, "size_text": " × ".join(x for x in (_dim(r["od_mm"]) if r["od_mm"] is not None else "-", _dim(r["thk_mm"])) if x),
                    "filler_lot": " ".join(x for x in (r["filler_text"], r["lots_text"]) if x),
                    "temp_text": " / ".join(x for x in (f"예{r['preheat_text']}" if r["preheat_text"] else "", f"층{r['interpass_text']}" if r["interpass_text"] else "") if x),
                    "weld_day": r["welded_at"].strftime("%Y-%m-%d") if r["welded_at"] else "",
                    "nde_result": " ".join(x for x in (r["nde_text"], f"({r['last_insp_no']})" if r["last_insp_no"] else "") if x),
                    "repair_text": " ".join(x for x in (f"R{r['repair_rev']}" if r["repair_rev"] else "", r["ncr_no"] or "") if x)})
    return out


def print_data(s: Session, mp: WdWeldmap) -> dict:
    """일람표 PDF·미리 보기의 값: `{map, head, rows}`. 무효 이음은 뺀다."""
    from ..md.screens._doc_common import user_labels
    from ..sy.services import code_name as cn

    w = s.get(WoWorkorder, mp.wo_seq)
    it = s.get(MdItem, mp.item_seq)
    joints = [j for j in wm.map_joints(s, mp.map_seq) if not j.is_void]
    rows = _cell_rows(wm.joint_display_rows(joints, session=s))
    conf = user_labels(s, {mp.confirmed_by}).get(mp.confirmed_by) if mp.confirmed_by else None
    head = {"pjt_no": mp.pjt_no, "unit_no": mp.unit_no, "item_name": it.item_name if it else "", "item_no": it.item_no if it else "",
            "erp_wo_no": w.erp_wo_no if w else "", "drawing_no": mp.drawing_no, "dwg_rev_no": mp.dwg_rev_no,
            "confirmed_text": (f"{conf or ''} {mp.confirmed_at:%Y-%m-%d %H:%M}".strip() if mp.confirmed_at else "미확정"),
            "grade": cn(mp.sec_grade, session=s) or "-", "status": cn(mp.status, session=s) or ""}
    return {"map": mp, "head": head, "rows": rows}


def _grid() -> list[tuple[str, str, float]]:
    avail = PAGE_W - 2 * MARGIN
    total = sum(c[2] for c in COLUMNS)
    return [(k, h, w * avail / total) for k, h, w in COLUMNS]


def _map_pictures(s: Session, mp: WdWeldmap, user: Principal | None) -> tuple[list[tuple[str, bytes]], str | None]:
    """weld map 그림 파일(첨부 묶음)에서 이미지·PDF를 읽는다. 열람 상한을 넘는 파일은 넣지 않는다(8.3절). `(파일들, 안내 글)`."""
    if not mp.map_attach_group_seq:
        return [], "weld map 그림이 없습니다."
    files = list(s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == mp.map_attach_group_seq).order_by(SyAttachFile.serl)))
    if not files:
        return [], "weld map 그림이 없습니다."
    ceil = grade_level(grade_ceiling(user, session=s), session=s) if user is not None else 99
    out, skipped = [], 0
    for f in files:
        if grade_level(f.sec_grade, session=s) > ceil:
            skipped += 1
            continue
        try:
            _, data = att.attach_read(f.attach_group_seq, f.serl, session=s)
        except Exception:  # noqa: BLE001  (파일을 못 읽으면 그림 없이 낸다)
            continue
        out.append((f.file_name, data))
    note = f"열람 상한을 넘는 weld map 그림 {skipped}개는 넣지 않았습니다." if skipped else (None if out else "weld map 그림을 읽지 못했습니다.")
    return out, note


def render_weldmap(data: dict, *, printer: str, printed_at: str, pictures: list[tuple[str, bytes]] | None = None, picture_note: str | None = None) -> bytes:
    """일람표 PDF 바이트(5.26절): A4 가로, 머리 + 표 + 끝 쪽에 weld map 그림."""
    head, rows = data["head"], data["rows"]
    cols = _grid()
    chunks = [rows[i:i + ROWS_PER_PAGE] for i in range(0, len(rows), ROWS_PER_PAGE)] or [[]]
    total = len(chunks) + 1
    doc = pymupdf.open()
    try:
        for n, chunk in enumerate(chunks, start=1):
            page = doc.new_page(width=PAGE_W, height=PAGE_H)
            ins = lambda x, y, t, size=SIZE: _draw(page, x, y, t, size)  # noqa: E731
            ins(MARGIN, 40, "용접 이음 일람표(Weld Map)", 16)
            right = f"쪽 {n} / {total}"
            ins(PAGE_W - MARGIN - _width(right, 9), 36, right, 9)
            g = f"등급 {head['grade']}"
            ins(PAGE_W - MARGIN - _width(g, 9), 50, g, 9)
            ins(MARGIN, 60, _fit(f"프로젝트 {head['pjt_no']}    호기 {head['unit_no']}    품명 {head['item_name']}    품번 {head['item_no']}", PAGE_W - 2 * MARGIN - 130, 9), 9)
            ins(MARGIN, 73, _fit(f"작업지시번호 {head['erp_wo_no']}    도면번호 {head['drawing_no']} Rev.{head['dwg_rev_no']}    일람표 확정 {head['confirmed_text']}", PAGE_W - 2 * MARGIN, 9), 9)
            ins(MARGIN, 86, f"출력자 {printer}    출력일시 {printed_at}", 9)
            x = MARGIN
            page.draw_rect(pymupdf.Rect(MARGIN, TABLE_TOP, PAGE_W - MARGIN, TABLE_TOP + HEAD_H), color=(0, 0, 0), fill=GRAY, width=0.5)
            for _k, h, w in cols:
                t = _fit(h, w - 3, SIZE)
                ins(x + max(1.0, (w - _width(t, SIZE)) / 2), TABLE_TOP + 15, t)
                x += w
                page.draw_line(pymupdf.Point(x, TABLE_TOP), pymupdf.Point(x, TABLE_TOP + HEAD_H), color=(0, 0, 0), width=0.5)
            y = TABLE_TOP + HEAD_H
            for r in chunk:
                x = MARGIN
                page.draw_rect(pymupdf.Rect(MARGIN, y, PAGE_W - MARGIN, y + ROW_H), color=(0, 0, 0), width=0.5)
                for k, _h, w in cols:
                    v = r.get(k)
                    ins(x + 1.5, y + ROW_H / 2 + 2.5, _fit("" if v is None else str(v), w - 3, SIZE))
                    x += w
                    page.draw_line(pymupdf.Point(x, y), pymupdf.Point(x, y + ROW_H), color=(0, 0, 0), width=0.5)
                y += ROW_H
            if not chunk:
                ins(MARGIN, TABLE_TOP + HEAD_H + 22, "이음이 없습니다.", 10)
            ins(MARGIN, PAGE_H - 22, f"등급 {head['grade']}", 8)
            foot = f"출력자 {printer} · {printed_at}"
            ins(PAGE_W - MARGIN - _width(foot, 8), PAGE_H - 22, foot, 8)
        # 끝 쪽: weld map 그림
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        _draw(page, MARGIN, 40, "weld map", 14)
        _draw(page, PAGE_W - MARGIN - _width(f"쪽 {total} / {total}", 9), 36, f"쪽 {total} / {total}", 9)
        box = pymupdf.Rect(MARGIN, 56, PAGE_W - MARGIN, PAGE_H - 36)
        drawn = False
        for name, blob in pictures or []:
            try:
                if name.lower().endswith(".pdf"):
                    src = pymupdf.open(stream=blob, filetype="pdf")
                    try:
                        if src.page_count:
                            page.show_pdf_page(box, src, 0)
                            drawn = True
                    finally:
                        src.close()
                else:
                    page.insert_image(box, stream=blob, keep_proportion=True)
                    drawn = True
            except Exception:  # noqa: BLE001  (그릴 수 없는 파일은 건너뛴다)
                continue
            break
        if not drawn:
            _draw(page, MARGIN, 80, picture_note or "weld map 그림이 없습니다.", 10)
        return doc.tobytes()
    finally:
        doc.close()


def render_tags(items: list[dict], size_mm: tuple[float, float] = (100.0, 50.0)) -> bytes:
    """이음 꼬리표 PDF(이음마다 한 장): 바코드(이음번호), 이음번호(큰 글자), 품명, 도면 시트·위치, WPS·Rev."""
    w, h = size_mm[0] * 72 / 25.4, size_mm[1] * 72 / 25.4
    doc = pymupdf.open()
    try:
        for it in items:
            page = doc.new_page(width=w, height=h)
            m = 8.0
            _draw(page, m, 22, _fit(it["joint_no"], w - 2 * m, 20), 20)
            draw_barcode(page, it["joint_no"], pymupdf.Rect(m, 30, w - m, 30 + h * 0.3))
            y = 30 + h * 0.3 + 12
            for t in (f"품명  {it['item_name']}", f"도면 시트·위치  {it['sheet_loc']}", f"WPS·Rev  {it['wps_text']}"):
                _draw(page, m, y, _fit(t, w - 2 * m, 8), 8)
                y += 11
        if not items:
            page = doc.new_page(width=w, height=h)
            _draw(page, 8, 24, "출력할 이음이 없습니다.", 10)
        return doc.tobytes()
    finally:
        doc.close()


def weldmap_pdf(s: Session, map_seq: int, *, printer: str = "시스템", user: Principal | None = None) -> bytes:
    """06 데이터북이 부르는 일람표 PDF(권한 검사 없음: 부르는 쪽이 한다)."""
    mp = s.get(WdWeldmap, map_seq)
    if mp is None:
        raise NotFound("이음 일람표가 없습니다.")
    pics, note = _map_pictures(s, mp, user)
    return render_weldmap(print_data(s, mp), printer=printer, printed_at=clock.now().strftime("%Y-%m-%d %H:%M:%S"), pictures=pics, picture_note=note)


# ---------------------------------------------------------------- 주소


async def _user(request: Request) -> Principal:
    return await request.app.state.session_auth.dependency()(request)


def _authorize(s: Session, user: Principal, raw: dict) -> WdWeldmap:
    """04-18 읽기·출력 권한, 일람표 찾기, 공장 데이터 권한."""
    auth = screen_auth(s, user, PROGRAM_ID)
    if not auth.can_read or not auth.can_print:
        raise Forbidden("'이음일람표출력'을 출력할 권한이 없습니다.")
    mp = None
    if raw.get("map_seq"):
        mp = s.get(WdWeldmap, int(raw["map_seq"]))
    elif raw.get("wo_seq"):
        mp = wm.weldmap_get(wo_seq=int(raw["wo_seq"]), session=s)
    elif raw.get("erp_wo_no"):
        w = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == raw["erp_wo_no"].strip())).first()
        mp = wm.weldmap_get(wo_seq=w.wo_seq, session=s) if w else None
    else:
        raise Invalid("작업지시번호(erp_wo_no)를 주십시오.")
    if mp is None:
        raise NotFound("이음 일람표가 없습니다.")
    if mp.plant_seq not in data_scope(user, "공장", session=s)["read"]:
        raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")
    return mp


def _log(s: Session, user: Principal, count: int, summary: str) -> None:
    prog = program_by_id(s, PROGRAM_ID)
    if prog is not None:
        prog_use_log(s, program_seq=prog.program_seq, action="출력", user_seq=user.user_seq, worker_seq=user.emp_seq, row_count=count,
                     params_summary=summary[:500])


def _response(pdf: bytes, name: str, count: int) -> Response:
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Cache-Control": "no-store", "Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}", "X-Print-Count": str(count)})


@router.get("/print/weldmap", summary="이음 일람표 PDF (04-18)")
def print_weldmap(request: Request, user: Principal = Depends(_user)):
    database = request.app.state.system.database
    raw = dict(request.query_params)
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        mp = _authorize(s, user, raw)
        now = clock.now()
        data = print_data(s, mp)
        pics, note = _map_pictures(s, mp, user)
        pdf = render_weldmap(data, printer=_printer_label(s, user), printed_at=now.strftime("%Y-%m-%d %H:%M:%S"), pictures=pics, picture_note=note)
        _log(s, user, len(data["rows"]), f"일람표 {data['head']['erp_wo_no']}")
        s.flush()
        return _response(pdf, f"이음일람표-{data['head']['erp_wo_no']}-{now:%Y%m%d%H%M}.pdf", len(data["rows"]))


def tag_items(s: Session, mp: WdWeldmap, joint_nos: list[str] | None = None) -> list[dict]:
    """꼬리표에 찍을 값. `joint_nos`를 주면 그 이음(이 일람표 것만, 없는 번호는 422), 아니면 무효가 아닌 이음 전부."""
    it = s.get(MdItem, mp.item_seq)
    joints = [j for j in wm.map_joints(s, mp.map_seq) if not j.is_void]
    if joint_nos:
        by = {j.joint_no: j for j in joints}
        missing = [n for n in joint_nos if n not in by]
        if missing:
            raise Invalid("이 일람표에 없거나 무효인 이음번호입니다: " + ", ".join(missing[:5]))
        joints = [by[n] for n in joint_nos]
    disp = {r["joint_seq"]: r for r in wm.joint_display_rows(joints, session=s)}
    return [{"joint_no": j.joint_no, "item_name": it.item_name if it else "",
             "sheet_loc": " ".join(x for x in (j.sheet_no, j.location) if x), "wps_text": disp[j.joint_seq]["wps_text"]} for j in joints]


@router.get("/print/joint-tags", summary="이음 꼬리표 PDF (04-18)")
def print_joint_tags(request: Request, user: Principal = Depends(_user)):
    database = request.app.state.system.database
    raw = dict(request.query_params)
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        mp = _authorize(s, user, raw)
        nos = [x.strip() for x in (raw.get("joint_nos") or "").split(",") if x.strip()]
        items = tag_items(s, mp, nos)
        pdf = render_tags(items, label_size_mm(s))
        w = s.get(WoWorkorder, mp.wo_seq)
        _log(s, user, len(items), f"꼬리표 {w.erp_wo_no if w else mp.wo_seq}")
        s.flush()
        return _response(pdf, f"이음꼬리표-{w.erp_wo_no if w else mp.wo_seq}-{clock.now():%Y%m%d%H%M}.pdf", len(items))
