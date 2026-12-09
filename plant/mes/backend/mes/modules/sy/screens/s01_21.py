"""01-21 문서열람기록조회 (MES 01 5.21절, 6.5절 `sy_doc_view_log`, 7.15절).

- 조회 화면. 기간(`열람일자`)은 필수다. `SYSADMIN`·`AUDIT`·`QAMGR`가 본다(8.1절 화면 예외), 엑셀은 `AUDIT`만(`AUDIT`만 엑셀 권한이 있다).
- 이 화면의 조회도 프로그램 사용 기록에 남는다(공용 화면 라우터의 `on_screen_event`).
- 문서번호는 개정 표(`md_std_doc_rev`·`md_drawing_rev`)에서 풀어 보인다. 일반 첨부의 열람은 문서번호가 비고 `맥락`만 남는다.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import and_, or_, select

from plant_common.screen import F, Head, Screen, ScreenContext, Sheet, screen

from ...md.models import MdCust, MdDrawing, MdDrawingRev, MdStdDoc, MdStdDocRev, MdWorker
from ..models import SyDocViewLog, SyPopTerminal

LIMIT = 5000

COLS = [
    F("view_seq", "번호", "int", hidden=True),
    F("viewed_at", "열람일시", "datetime", readonly=True, width=140),
    F("channel", "경로", "code", major="1514", readonly=True, width=70),
    F("term_no", "단말", readonly=True, width=100),
    F("worker_no", "사번", readonly=True, width=80),
    F("worker_nm", "작업자", readonly=True, width=80),
    F("emp_kind", "내/외부", "code", major="2001", readonly=True, width=70),
    F("cust_nm", "소속업체", readonly=True, width=110),
    F("doc_kind", "문서종류", "code", major="1509", readonly=True, width=80),
    F("doc_no", "문서번호", readonly=True, width=140),
    F("rev_no", "Rev", readonly=True, width=50),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("result", "결과", "code", major="1513", readonly=True, width=80),
    F("deny_reason", "거부 사유", readonly=True, width=160),
    F("pages_viewed", "본 쪽", readonly=True, width=80),
    F("watermark_text", "워터마크 문구", readonly=True, width=260),
    F("ctx_ref", "맥락", readonly=True, width=180),
    F("foreman_no", "확인한 반장", readonly=True, width=90),
    F("client_ip", "접속 IP", readonly=True, width=110),
]


@screen("01-21")
class DocViewLogScreen(Screen):
    module = "sy"
    name = "문서열람기록조회"
    kind = "조회"
    cond = [
        F("viewed_from", "열람일자(부터)", "date", required=True, default="this_month"),
        F("viewed_to", "열람일자(까지)", "date", required=True, default="this_month"),
        F("doc_kind", "문서종류", "code", major="1509"),
        F("doc_no", "문서번호·도면번호"),
        F("worker_seq", "작업자", "help", help="worker"),
        F("channel", "경로", "code", major="1514"),
        F("term_no", "단말"),
        F("result", "결과", "code", major="1513"),
        F("denied_only", "거부만", "check"),
        F("sec_grade", "등급", "code", major="1511"),
    ]
    head = Head(key=["limit_notice"], fields=[F("limit_notice", "조회 안내", readonly=True)])
    sheets = [Sheet(id="logs", label="열람 기록", key=["view_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        d0, d1 = cond["viewed_from"], cond["viewed_to"]
        q = select(SyDocViewLog).where(SyDocViewLog.viewed_at >= datetime.combine(d0, time.min),
                                       SyDocViewLog.viewed_at < datetime.combine(d1 + timedelta(days=1), time.min))
        if cond.get("doc_kind"):
            q = q.where(SyDocViewLog.doc_kind == cond["doc_kind"])
        if cond.get("worker_seq"):
            q = q.where(SyDocViewLog.worker_seq == int(cond["worker_seq"]))
        if cond.get("channel"):
            q = q.where(SyDocViewLog.channel == cond["channel"])
        if cond.get("sec_grade"):
            q = q.where(SyDocViewLog.sec_grade == cond["sec_grade"])
        if cond.get("result"):
            q = q.where(SyDocViewLog.result == cond["result"])
        if cond.get("denied_only"):
            from ..services import code

            q = q.where(SyDocViewLog.result == code("1513", "거부", session=s))
        if cond.get("term_no"):
            q = q.where(SyDocViewLog.term_seq.in_(select(SyPopTerminal.term_seq)
                                                  .where(SyPopTerminal.term_no.contains(cond["term_no"]))))
        if cond.get("doc_no"):
            x = cond["doc_no"]
            std = select(MdStdDocRev.doc_rev_seq).join(MdStdDoc, MdStdDoc.doc_seq == MdStdDocRev.doc_seq) \
                .where(MdStdDoc.doc_no.contains(x))
            dwg = select(MdDrawingRev.dwg_rev_seq).join(MdDrawing, MdDrawing.dwg_seq == MdDrawingRev.dwg_seq) \
                .where(MdDrawing.drawing_no.contains(x))
            q = q.where(or_(and_(SyDocViewLog.doc_table == "md_std_doc_rev", SyDocViewLog.doc_rev_seq.in_(std)),
                            and_(SyDocViewLog.doc_table == "md_drawing_rev", SyDocViewLog.doc_rev_seq.in_(dwg))))
        logs = list(s.scalars(q.order_by(SyDocViewLog.viewed_at.desc(), SyDocViewLog.view_seq.desc()).limit(LIMIT + 1)))
        notice = ""
        if len(logs) > LIMIT:  # 조용히 잘리지 않게 머리에 알린다
            logs = logs[:LIMIT]
            notice = f"조회 결과가 {LIMIT}건을 넘어 앞의 {LIMIT}건만 보입니다. 기간을 좁히십시오."
        return {"head": {"limit_notice": notice}, "sheets": {"logs": {"rows": self._rows(s, logs)}}}

    @staticmethod
    def _rows(s, logs: list[SyDocViewLog]) -> list[dict]:
        workers = {w.worker_seq: w for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_(
            {x.worker_seq for x in logs} | {x.foreman_worker_seq for x in logs if x.foreman_worker_seq})))}
        custs = {c.cust_seq: c.cust_name for c in s.scalars(select(MdCust).where(MdCust.cust_seq.in_(
            {w.cust_seq for w in workers.values() if w.cust_seq})))}
        terms = {t.term_seq: t.term_no for t in s.scalars(select(SyPopTerminal).where(SyPopTerminal.term_seq.in_(
            {x.term_seq for x in logs if x.term_seq})))}
        std_ids = {x.doc_rev_seq for x in logs if x.doc_table == "md_std_doc_rev" and x.doc_rev_seq}
        dwg_ids = {x.doc_rev_seq for x in logs if x.doc_table == "md_drawing_rev" and x.doc_rev_seq}
        std = {r.doc_rev_seq: (d.doc_no, r.rev_no) for r, d in s.execute(
            select(MdStdDocRev, MdStdDoc).join(MdStdDoc, MdStdDoc.doc_seq == MdStdDocRev.doc_seq)
            .where(MdStdDocRev.doc_rev_seq.in_(std_ids)))} if std_ids else {}
        dwg = {r.dwg_rev_seq: (d.drawing_no, r.rev_no) for r, d in s.execute(
            select(MdDrawingRev, MdDrawing).join(MdDrawing, MdDrawing.dwg_seq == MdDrawingRev.dwg_seq)
            .where(MdDrawingRev.dwg_rev_seq.in_(dwg_ids)))} if dwg_ids else {}
        out = []
        for x in logs:
            w = workers.get(x.worker_seq)
            f = workers.get(x.foreman_worker_seq) if x.foreman_worker_seq else None
            no, rev = (std.get(x.doc_rev_seq) if x.doc_table == "md_std_doc_rev" else
                       dwg.get(x.doc_rev_seq) if x.doc_table == "md_drawing_rev" else None) or (None, None)
            out.append({"view_seq": x.view_seq, "viewed_at": x.viewed_at, "channel": x.channel,
                        "term_no": terms.get(x.term_seq), "worker_no": w.emp_no if w else None,
                        "worker_nm": w.worker_name if w else None, "emp_kind": w.emp_kind if w else None,
                        "cust_nm": custs.get(w.cust_seq) if w and w.cust_seq else None, "doc_kind": x.doc_kind,
                        "doc_no": no, "rev_no": rev, "sec_grade": x.sec_grade, "result": x.result,
                        "deny_reason": x.deny_reason, "pages_viewed": x.pages_viewed,
                        "watermark_text": x.watermark_text, "ctx_ref": x.ctx_ref,
                        "foreman_no": f.emp_no if f else None, "client_ip": x.client_ip})
        return out
