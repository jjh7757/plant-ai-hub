"""03-08 인쇄 (그룹웨어 03 5.8절, 7.8절, 8.3·8.4절). 서버가 출력 PDF를 만든다.

- **누가**: 열람 판정(`ap_can_view`)이 보기를 돌려준 사람. 등급이 `ap.print_block_grade`(통제기술)이면 아무도 못 한다(`can_print`가 거짓) — 거부로 기록한다.
  볼 수 없는 문서는 `NotFound(DENY_MESSAGE)`(없는 문서와 같은 404, 기록 없음. 열람 이력은 03-04를 연 것만 남긴다, 7.7절).
  진행·반려·회수 문서도 뽑을 수 있다(검토용). 임시저장 문서는 결재 문서 ID가 없어 뽑지 않는다.
- **만드는 곳**: 화면의 HTML을 그대로 인쇄하지 않는다(워터마크·바닥글을 빼고 뽑는 길을 막는다). 순수 파이썬(`print_draw.py`)으로 쪽 이미지를 그려 PDF로 묶는다.
  내려받기 주소는 없고 응답은 `Cache-Control: no-store`(라우터).
- **바닥글**: 모든 등급·모든 쪽 "출력 {일시} · {사번} {이름} · {결재 문서 ID} · {n}/{m}쪽".
- **워터마크**: 등급이 대외비 이상이면(`ap_can_view`의 `watermark_yn`) 모든 쪽 가운데에 비스듬히 "{회사} {사번} {이름} {출력 일시}"(01 첨부 화면 보기와 같은 글).
- **직인**: 요청에 ☐직인 넣기가 있으면 직인 없는 PDF를 02 `seal_stamp`에 넘겨 돌아온 PDF를 쓴다. 02가 거절하면(완료 문서가 아님·권한·사유 …) 인쇄는 `거부`다.
  직인 이미지는 이 모듈을 거치지 않는다(7.10절).
- **기록**: 출력·거부마다 `ap_print_log` 한 줄(옵션, 워터마크, 직인 사용번호, 쪽 수, PDF 해시, 사유). 처리는 커밋하지 않는다 —
  거부 기록을 남기려면 부른 쪽(라우터)이 커밋한 뒤 오류를 던진다.
"""

from __future__ import annotations

import hashlib

from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict

from gw.core import emp_get, env
from gw.modules.fm.services import seal_can_use, seal_stamp

from . import print_draw as pd
from .models import ApDoc, ApPrintLog
from .util import C, ST_DONE, ST_DRAFT, N, S, ctx_ip, today
from .view import _model, require_view

BLOCK_MESSAGE = "통제기술 문서는 인쇄할 수 없습니다."
OPTION_NAMES = (("opinions", "의견"), ("comments", "댓글"), ("attachments", "첨부목록"), ("seal", "직인"))


def print_info(s: Session, doc: ApDoc, user_seq: int, rel: dict) -> dict:
    """03-04가 `인쇄` 창을 열 때 쓰는 값. `{allowed, blocked_message, seal_available}` — ☐직인 넣기는 02 `seal_can_use`가 참이고 문서가 완료일 때만 보인다(5.8절)."""
    allowed = bool(rel["can_print"]) and doc.doc_id is not None
    seal = bool(allowed and doc.status == C("3501", ST_DONE, s) and seal_can_use(doc.form_seq, user_seq, session=s))
    return {"allowed": allowed, "blocked_message": None if (allowed or not rel["ok"]) else BLOCK_MESSAGE, "seal_available": seal}


def _approval_boxes(model: dict) -> list[dict]:
    out = []
    for ln in model["lines"]:
        acting = ln.get("acting")
        out.append({"head": ln["line_kind"], "stamp": ln.get("stamp"), "name": ln["name"],
                    "sub": (acting["text"] if acting else (ln.get("dept_name") or "")),
                    "at": pd.fmt_dt(ln.get("acted_at")) if ln.get("acted_at") else ""})
    return out


def _body(sh: pd.Sheet, body: dict | None) -> None:
    sh.heading("상신내용")
    if not body:
        sh.text("(본문 없음)", 20, fill=pd.GRAY)
        return
    for part in body.get("parts") or []:
        kind = part.get("kind")
        if kind == "머리표":
            items = part.get("items") or []
            if items:
                sh.kv([(str(i.get("label") or i.get("key") or ""), pd.fmt_cell(i.get("value"))) for i in items])
        elif kind == "명세표":
            cols = part.get("cols") or []
            rows = part.get("rows") or []
            if cols:
                nums = ("금액", "숫자")
                total = part.get("total") or {}
                tot = (["합계"] + [pd.fmt_cell(total.get(c["key"])) if c["key"] in total else "" for c in cols[1:]]) if total else None
                sh.grid([str(c.get("label") or c["key"]) for c in cols],
                        [[pd.fmt_cell(r.get(c["key"])) for c in cols] for r in rows],
                        [1.0] * len(cols), aligns=["r" if c.get("type") in nums else "l" for c in cols], total=tot)
        elif kind == "자유 본문":
            for k, text in pd.html_blocks(part.get("html") or ""):
                if k == "h":
                    sh.text(text, 24, bold=True, gap=6)
                elif k == "li":
                    sh.text(text, 21, indent=24, gap=2)
                elif k == "quote":
                    sh.text(text, 21, indent=40, gap=6, fill=pd.GRAY)
                else:
                    sh.text(text, 21, gap=8)


def render_document(model: dict, *, who_no: str, who_name: str, printed_at, company: str, opinions: bool, comments: bool,
                    attachments: bool, watermark: bool) -> tuple[list, list[list[str]], str | None]:
    """읽기 모델(`view._model`)로 인쇄물을 그린다. `(쪽 이미지, 쪽별 글줄, 워터마크 글)`."""
    h = model["head"]
    sh = pd.Sheet()
    sh.text(h["form_name"], 24, fill=pd.GRAY, gap=2)
    sh.text(h["doc_no_label"], 22, gap=4)
    sh.text(h["title"], 34, bold=True, gap=10)
    sh.kv([("등급 · 출처", f"{h.get('sec_grade') or ''} · {h.get('data_origin') or ''}"), ("기안자", h.get("drafter_label") or ""),
           ("결재 문서 ID", h.get("doc_id") or ""),
           ("상신 · 완료", f"{pd.fmt_dt(h.get('submitted_at'))} · {pd.fmt_dt(h.get('ended_at')) or '진행 중'}"),
           ("상태", f"{h.get('status') or ''}" + (f" ({h['badge']})" if h.get("badge") else ""))])
    sh.heading("결재선")
    sh.approval_boxes(_approval_boxes(model))
    recv = [i["label"] for i in model["recv"]["items"]]
    view = [i["label"] for i in model["viewers"]["items"]]
    sh.text("수신: " + (", ".join(recv) if recv else "미지정"), 19, fill=pd.GRAY, gap=2)
    sh.text("열람: " + (", ".join(view) if view else "미지정"), 19, fill=pd.GRAY, gap=6)
    _body(sh, model.get("body"))
    if opinions:
        sh.heading("결재의견")
        rows = [[o["who"], o["action"] + (" (반대)" if o.get("opposed") else ""), pd.fmt_dt(o["acted_at"]), o.get("comment") or ""]
                for o in model["opinions"]]
        if rows:
            sh.grid(["처리자", "처리", "일시", "의견"], rows, [1.5, 0.8, 1.3, 4])
        else:
            sh.text("의견이 없습니다.", 20, fill=pd.GRAY)
    if comments:
        sh.heading("결재 댓글")
        rows = [[c["writer_label"], pd.fmt_dt(c["written_at"]), c["deleted_text"] if c["deleted_yn"] else (c["body"] or "")]
                for c in model["comments"]]
        if rows:
            sh.grid(["작성자", "일시", "내용"], rows, [2, 1.4, 5])
        else:
            sh.text("댓글이 없습니다.", 20, fill=pd.GRAY)
    if attachments:
        sh.heading("첨부 목록")
        rows = [[a["file_name"], f"{int(a['file_size']):,} B", a.get("sec_grade_name") or ""] for a in model["attachments"]]
        if rows:
            sh.grid(["파일명", "크기", "등급"], rows, [5, 1.5, 1], aligns=["l", "r", "c"])
        else:
            sh.text("첨부가 없습니다.", 20, fill=pd.GRAY)
    if sh.truncated:
        sh.text("… 이하는 쪽 수 한도(%d쪽)를 넘어 출력하지 않았습니다." % pd.MAX_PAGES, 20, fill=pd.GRAY)
    stamp = pd.fmt_dt(printed_at)
    footer = f"출력 {stamp} · {who_no} {who_name} · {h.get('doc_id') or ''} · " + "{n}/{m}쪽"
    mark = f"{company} {who_no} {who_name} {stamp}" if watermark else None
    pages = sh.finish(footer, mark)
    return pages, sh.texts, mark


def _log(s: Session, doc: ApDoc, emp: str, opts: str, *, watermark: bool, result: str, seal_use_no: str | None = None,
         pages: int | None = None, pdf_hash: str | None = None, deny_reason: str | None = None) -> ApPrintLog:
    row = ApPrintLog(printed_at=clock.now_ms(), doc_seq=doc.doc_seq, doc_id=doc.doc_id, emp_no=emp, sec_grade=doc.sec_grade,
                     options=opts[:50], watermark_yn=watermark, seal_use_no=seal_use_no, pages=pages, pdf_hash=pdf_hash,
                     result=C("3513", result, s), deny_reason=(deny_reason or None) and deny_reason[:100], client_ip=ctx_ip()[:45])
    s.add(row)
    s.flush()
    return row


def ap_print(doc_id: str, user_seq: int, *, opinions: bool = True, comments: bool = False, attachments: bool = False,
             seal: bool = False, seal_reason: str | None = None, client_ip: str | None = None, session: Session | None = None) -> dict:
    """인쇄(03-08). 성공 `{ok: True, pdf, pages, watermark_yn, watermark_text, seal_use_no, print_seq, pdf_hash, options}`,
    거부 `{ok: False, reason, print_seq}`(기록을 남겼다. 부른 쪽이 커밋한 뒤 403으로 응답한다).
    볼 수 없는 문서·없는 문서는 `NotFound`(같은 문장, 기록 없음). 임시저장 문서는 `Conflict`."""
    s = S(session)
    doc, emp, rel = require_view(s, doc_id, user_seq)
    if doc.doc_id is None or doc.status == C("3501", ST_DRAFT, s):
        raise Conflict("임시저장 문서는 인쇄할 수 없습니다. 상신한 뒤 문서에서 인쇄하십시오.")
    chosen = {"opinions": opinions, "comments": comments, "attachments": attachments, "seal": seal}
    opts = ",".join(name for key, name in OPTION_NAMES if chosen[key]) or "없음"
    wm = bool(rel["watermark_yn"])

    def deny(reason: str) -> dict:
        row = _log(s, doc, emp, opts, watermark=wm, result="거부", deny_reason=reason)
        return {"ok": False, "reason": reason, "print_seq": row.print_seq}

    if not rel["can_print"]:  # 7.8절 "할 수 있는 사람": 통제기술이면 아무도 못 한다
        return deny(BLOCK_MESSAGE)
    now = clock.now()
    e = emp_get(emp, session=s) or {}
    who_name = e.get("name") or ""
    model = _model(s, doc, emp, user_seq, rel, today())
    pages, texts, mark = render_document(model, who_no=emp, who_name=who_name, printed_at=now, company=env("sy.company_name", "그룹웨어 결재", session=s),
                                         opinions=opinions, comments=comments, attachments=attachments, watermark=wm)
    pdf = pd.to_pdf(pages, title=f"{doc.doc_id}")
    use_no = None
    if seal:
        res = seal_stamp(doc.doc_id, doc.doc_no, doc.form_seq, user_seq, pdf, seal_reason, client_ip if client_ip is not None else ctx_ip(),
                         session=s)
        if not res.get("ok"):
            return deny(res.get("reason") or "직인을 넣을 수 없습니다.")
        pdf, use_no = res["pdf"], res["use_no"]
    digest = hashlib.sha256(pdf).hexdigest()
    row = _log(s, doc, emp, opts, watermark=wm, result="출력", seal_use_no=use_no, pages=len(pages), pdf_hash=digest)
    return {"ok": True, "pdf": pdf, "pages": len(pages), "watermark_yn": wm, "watermark_text": mark, "seal_use_no": use_no,
            "print_seq": row.print_seq, "pdf_hash": digest, "options": opts, "texts": texts, "status": N(doc.status, s)}
