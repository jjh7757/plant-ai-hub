"""05-12 부적합보고서 출력 (MES 05 5.20절, 9.3절 `/api/v1/mes/nc/…`(reports)).

| 주소 | 요청 | 응답 |
|---|---|---|
| `GET /api/v1/mes/nc/reports/{ncr_seq}/print` | 사람 계정 세션 | PDF(A4 세로). 종결 전이면 "미결" 표시를 덮는다 |

- 화면 권한: 05-12의 **읽기와 출력** 권한(01 7.1절, 없으면 403). 데이터 권한: 부적합 공장이 읽기 공장이어야 한다(403).
  등급: 부적합 등급이 사용자의 열람 상한(`grade_ceiling`)보다 높으면 403(5.20절 "등급은 부적합의 등급", 8.3절). 초안(번호 없음)은 409 `draft`.
- 이 주소를 여는 것이 출력이다: 01 프로그램 사용 기록(`출력`, 화면 05-12).
- 내용(5.20절): 머리(회사, 부적합번호, 프로젝트·호기·품명, 발행일·발행자), 대상과 내용, 발견 검사(검사번호, 방법, 판독자·레벨, 영상 번호), 불량유형·원인,
  처리유형·근거·결정자·일, 동의·승인(상대, 결과, 일시, 대리 기록자), 재작업지시·보수 차수(04 보수 기록: 결함 제거 확인, 보수 WPS, 용접사), 재검사(검사번호, 판정), 종결.
- `report_group(ncr_seq)`: 06 데이터북의 출력 묶음(01 첨부 `src_table` = `nc_ncr_report`, 출처 `시스템생성`, 파일 이름에 통지 순번·종결 여부 — 같으면 다시 만들지 않는다).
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
from plant_common.errors import Conflict, Forbidden, NotFound
from plant_common.web import Principal

PROGRAM_ID = "05-12"
REPORT_TABLE = "nc_ncr_report"
router = APIRouter(prefix="/api/v1/mes/nc", tags=["nc"])

PAGE_W, PAGE_H = 595.0, 842.0
MARGIN = 36.0
FONT = "korea"


def _t(v) -> str:
    if v is None:
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d %H:%M") if hasattr(v, "hour") else v.strftime("%Y-%m-%d")
    return str(v)


def _worker(seq, s: Session) -> str:
    from ..qi.common import worker_name

    return (worker_name(seq, s) or "") if seq else ""


def report_lines(ncr_seq: int, s: Session) -> tuple[dict, list[tuple[str, list[str]]]]:
    """보고서의 머리와 구역별 줄(5.20절 내용 순서)."""
    from ..md.models import MdInspItem, MdItem
    from ..qi.models import QiInsp, QiNde, QiNdeJoint
    from ..sy.services import code_name
    from ..wd.models import WdRepair, WdWpsRev
    from ..wo.models import WoPlan, WoWorkorder
    from .services import ncr_get

    n = ncr_get(int(ncr_seq), session=s)
    w = s.get(WoWorkorder, n["wo_seq"])
    plan = s.get(WoPlan, w.plan_seq) if w else None
    it = s.get(MdItem, w.item_seq) if w else None
    head = {"ncr_no": n["ncr_no"], "pjt": f"{n['pjt_no'] or ''} {plan.pjt_name if plan else ''}".strip(),
            "unit": f"{n['unit_no'] or ''} {plan.unit_name if plan and plan.unit_name else ''}".strip(),
            "item": f"{it.item_no if it else ''} {it.item_name if it else ''}".strip(), "issue": f"{_t(n['issue_date'])} {_worker(n['issued_by'], s)}",
            "open": n["open"] or not n["status_name"] == "종결", "grade": code_name(n["sec_grade"], session=s) or "-"}
    sec: list[tuple[str, list[str]]] = []
    sec.append(("대상과 내용", [f"대상: {n['target_text']}  (대상수량 {n['qty']})", f"결함을 만든 작업지시: {n['wo_no'] or ''} {n['proc_cd'] or ''} {n['proc_name'] or ''}",
                              f"발견한 작업지시: {n['found_wo_no'] or '-'}  발견경로: {n['found_via_name'] or ''}", f"내용: {n['content']}"]
                + [f"  · {t['target_kind_name']} {t['target_no']}" + (f" R{t['defect_rev']}" if t['defect_rev'] is not None else "") for t in n["targets"]]))
    fi = s.get(QiInsp, n["found_insp_seq"]) if n["found_insp_seq"] else None
    lines = []
    if fi is not None:
        nde = s.get(QiNde, fi.insp_seq)
        m = s.get(MdInspItem, nde.insp_item_seq) if nde else None
        lines.append(f"검사번호 {fi.insp_no}  방법 {m.insp_item_name if m else '-'}  검사일 {_t(fi.insp_date)}")
        if nde is not None:
            lines.append(f"판독자 {_worker(nde.reader_seq, s)}  레벨 {code_name(nde.reader_level, session=s) or '-'}")
        for t in n["targets"]:
            j = s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == fi.insp_seq, QiNdeJoint.joint_seq == t["joint_seq"])).first() if t["joint_seq"] else None
            if j is not None:
                lines.append(f"  {j.joint_no} 영상 {j.media_no or '-'}  {j.ind_location or ''} {j.ind_size_mm or ''}mm".rstrip())
    sec.append(("발견 검사", lines or ["-"]))
    sec.append(("불량유형·원인", [f"{n['defect_type_name'] or ''} / {n['defect_cause_name'] or '-'}"]))
    sec.append(("처리유형", [f"처리유형 {n['disp_kind_name'] or '-'} (제안 {n['proposed_disp_name'] or '-'})" + (f"  보수 차수 R{n['repair_rev']}" if n["repair_rev"] else ""),
                           f"처리 근거: {n['disp_basis'] or '-'}", f"결정 {_worker(n['decided_by'], s)} {_t(n['decided_at'])}"]))
    sec.append(("동의·승인", [f"{c['kind_name']}: {c['witness_name'] or ''} {c['answer_name']} {_t(c['answered_at'])} (회부 {_t(c['asked_at'])} {c['ask_method_name']}, "
                            f"대리 {_worker(c['proxy_by'], s)})" + (f" 조건: {c['conditions']}" if c["conditions"] else "") for c in n["consents"]] or ["-"]))
    lines = [f"재작업지시 {n['rework_wo_no'] or '-'}"]
    for t in n["targets"]:
        r = s.get(WdRepair, t["repair_seq"]) if t["repair_seq"] else None
        if r is None:
            continue
        wr = s.get(WdWpsRev, r.repair_wps_rev_seq)
        lines.append(f"  {t['target_no']} R{r.repair_rev} {code_name(r.status, session=s) or ''}  결함 제거 {r.exc_method or '-'} "
                     f"{code_name(r.exc_judge, session=s) or ''} {_t(r.exc_at)}  보수 WPS {getattr(wr, 'wps_no', '') or ''}")
        from ..wd import services as wd_s

        g = wd_s.joint_get(t["joint_seq"], session=s) or {}
        ws = [f"{x['stamp_no']}" for x in g.get("welders") or [] if x["repair_rev"] == r.repair_rev]
        if ws:
            lines.append(f"    용접사 {', '.join(ws)}")
    sec.append(("재작업·보수", lines))
    sec.append(("재검사", [f"{t['target_no']}: {t['retest_insp_no'] or '-'} {t['retest_judge_name'] or ''}" for t in n["targets"]] or ["-"]))
    sec.append(("종결", [f"{n['close_kind_name'] or '미결'} {_t(n['closed_date'])} {_worker(n['closed_by'], s)}"]))
    return head, sec


def render_ncr_pdf(ncr_seq: int, *, printer: str, session: Session) -> bytes:
    s = session
    head, sec = report_lines(ncr_seq, s)
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        ins = lambda pg, x, y, t, size=9: pg.insert_text((x, y), t, fontname=FONT, fontsize=size)  # noqa: E731
        y = 50
        ins(page, MARGIN, y, f"부적합 보고서 {head['ncr_no']}", 16)
        y += 22
        for t in (f"프로젝트 {head['pjt']}", f"호기 {head['unit']} · 품목 {head['item']}", f"발행 {head['issue']}"):
            ins(page, MARGIN, y, t)
            y += 14
        if head["open"]:
            page.insert_text((PAGE_W - 170, 60), "미결", fontname=FONT, fontsize=40, color=(0.8, 0, 0))
        for title, lines in sec:
            if y > PAGE_H - 80:
                page = doc.new_page(width=PAGE_W, height=PAGE_H)
                y = 50
            y += 8
            page.draw_line((MARGIN, y - 10), (PAGE_W - MARGIN, y - 10), width=0.4)
            ins(page, MARGIN, y + 2, title, 11)
            y += 16
            for ln in lines:
                while ln:
                    cut = ln
                    while pymupdf.get_text_length(cut, fontname=FONT, fontsize=9) > PAGE_W - 2 * MARGIN:
                        cut = cut[:-1]
                    ins(page, MARGIN + 6, y, cut)
                    y += 13
                    ln = ln[len(cut):]
                    if y > PAGE_H - 50:
                        page = doc.new_page(width=PAGE_W, height=PAGE_H)
                        y = 50
        for pg in doc:
            pg.insert_text((MARGIN, PAGE_H - 24), f"등급 {head['grade']}", fontname=FONT, fontsize=8)
            foot = f"출력자 {printer} · {clock.now():%Y-%m-%d %H:%M}"
            pg.insert_text((PAGE_W - MARGIN - pymupdf.get_text_length(foot, fontname=FONT, fontsize=8), PAGE_H - 24), foot, fontname=FONT, fontsize=8)
        return doc.tobytes()
    finally:
        doc.close()


def report_group(ncr_seq: int, *, session: Session) -> int | None:
    """출력 묶음(머리말). 초안·없는 부적합이면 None."""
    from ..sy.attach_services import attach_list, attach_put
    from ..sy.models import SyAttachGroup
    from .models import NcNcr

    s = session
    n = s.get(NcNcr, int(ncr_seq)) if ncr_seq else None
    if n is None or not n.ncr_no:
        return None
    from ..sy.services import code_name

    tag = "종결" if code_name(n.status, session=s) == "종결" else "미결"
    name = f"부적합보고서-{n.ncr_no}-{n.last_seq_no or 0}-{tag}.pdf"
    for g in s.scalars(select(SyAttachGroup).where(SyAttachGroup.src_table == REPORT_TABLE, SyAttachGroup.src_seq == n.ncr_seq)
                       .order_by(SyAttachGroup.attach_group_seq.desc())):
        if any(f.get("file_name") == name or f.get("name") == name for f in attach_list(g.attach_group_seq, session=s)):
            return g.attach_group_seq
    pdf = render_ncr_pdf(n.ncr_seq, printer="데이터북", session=s)
    grp, _ = attach_put(None, [(name, pdf)], n.sec_grade, "자사", "05", REPORT_TABLE, n.ncr_seq, "시스템생성", session=s)
    return grp


async def _user(request: Request) -> Principal:
    return await request.app.state.session_auth.dependency()(request)


@router.get("/reports/{ncr_seq}/print", summary="부적합보고서 PDF (05-12)")
def print_ncr(ncr_seq: int, request: Request, user: Principal = Depends(_user)):
    from ..qi.common import user_name
    from ..sy.services import data_scope, grade_ceiling, grade_level, prog_use_log, program_by_id, screen_auth
    from .models import NcNcr

    database = request.app.state.system.database
    with database.session() as s, ctxmod.use(user_seq=user.user_seq, actor_kind="user"):
        auth = screen_auth(s, user, PROGRAM_ID)
        if not auth.can_read or not auth.can_print:
            raise Forbidden("'부적합보고서'를 출력할 권한이 없습니다.")
        n = s.get(NcNcr, ncr_seq)
        if n is None:
            raise NotFound("부적합이 없습니다.")
        if n.plant_seq not in data_scope(user, "공장", session=s)["read"]:
            raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")
        if grade_level(n.sec_grade, session=s) > grade_level(grade_ceiling(user, session=s), session=s):  # 5.20·8.3절
            raise Forbidden("이 부적합의 등급이 열람 상한을 넘어 출력할 수 없습니다.")
        if not n.ncr_no:
            raise Conflict("발행 전(초안) 부적합은 보고서를 출력하지 않습니다.", code="draft")
        pdf = render_ncr_pdf(n.ncr_seq, printer=user_name(user.user_seq, s) or user.user_id, session=s)
        prog = program_by_id(s, PROGRAM_ID)
        if prog is not None:
            prog_use_log(s, program_seq=prog.program_seq, action="출력", user_seq=user.user_seq, worker_seq=user.emp_seq, row_count=1,
                         params_summary=f"ncr_seq={ncr_seq}")
        s.flush()
        name = quote(f"부적합보고서-{n.ncr_no}.pdf")
        return Response(content=pdf, media_type="application/pdf",
                        headers={"Cache-Control": "no-store", "Content-Disposition": f"inline; filename*=UTF-8''{name}"})
