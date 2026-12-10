"""03 7.8 인쇄·워터마크·직인, 5.8 인쇄 창, 6.5 `ap_print_log`, 8.3·8.4 인쇄로 통제 밖에 내보내기 막기."""

from __future__ import annotations

import hashlib
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.ap.models import ApPrintLog
from gw.modules.ap.printing import BLOCK_MESSAGE, ap_print
from gw.modules.fm.models import FmSealUseLog
from gw.modules.og.models import OgEmp
from gw.modules.sy.models import SyGradeClearance
from tests.fm.seal_helpers import allow_emp, mk_seal
from tests.fm.test_body import appr_body

from .api_helpers import *  # noqa: F401,F403


def plogs(db, did):
    from gw.core import code_name

    with db() as s:
        return [(code_name(r.result), r.deny_reason, r.watermark_yn, r.seal_use_no, r.pages, r.options, r.pdf_hash, r.emp_no)
                for r in s.scalars(select(ApPrintLog).where(ApPrintLog.doc_id == did).order_by(ApPrintLog.print_seq))]


def done(login_as, title="인쇄 시험", grade=None, **kw):
    kim, jung, bae = as_emp(login_as, KIM), as_emp(login_as, JUNG), as_emp(login_as, BAE)
    g = api_general(kim, title=title, grade=grade, **kw)
    api_act(jung, g["doc_id"], "승인")
    api_act(bae, g["doc_id"], "승인")
    return g


def pdf_pages(pdf: bytes) -> int:
    import pypdfium2 as pdfium

    d = pdfium.PdfDocument(pdf)
    try:
        return len(d)
    finally:
        d.close()


def gray_pixels(pdf: bytes, page: int = 0) -> int:
    """쪽 가운데 가로띠에서 흰색이 아닌 점 수(워터마크가 깐 점 + 본문)."""
    import pypdfium2 as pdfium

    d = pdfium.PdfDocument(pdf)
    try:
        img = d[page].render(scale=1).to_pil().convert("L")
    finally:
        d.close()
    w, h = img.size
    band = img.crop((0, int(h * 0.40), w, int(h * 0.62)))
    return sum(1 for v in band.tobytes() if v < 250)


def test_78_footer_on_every_page_and_page_count(login_as, db):  # 7.8 바닥글: 모든 쪽 "출력 {일시} · {사번} {이름} · {결재 문서 ID} · {n}/{m}쪽"
    kim = as_emp(login_as, KIM)
    d = api_draft(kim, title="긴 문서")
    long_html = "".join(f"<p>{i}번째 문단입니다. " + "가나다라마바사 " * 40 + "</p>" for i in range(60))
    ok(kim.put(f"{API}/drafts/{d['doc_seq']}", json={"body": {"tpl_cd": "TPL_DRAFT", "tpl_rev": 1, "parts": [
        {"part_no": 2, "kind": "자유 본문", "html": long_html}]}}, headers=hdr(d["row_ver"])))
    did = api_submit(kim, ok(kim.get(f"{API}/drafts/{d['doc_seq']}")))["doc_id"]
    with db() as s:
        r = ap_print(did, uid(s, KIM), session=s)
        assert r["ok"] and r["pages"] >= 3 and pdf_pages(r["pdf"]) == r["pages"]
        for n, lines in enumerate(r["texts"], start=1):
            assert lines[-1] == f"출력 {lines[-1][3:19]} · {KIM} 김도윤 · {did} · {n}/{r['pages']}쪽"
        assert r["watermark_yn"] is False and r["watermark_text"] is None  # 사내


def test_78_watermark_for_secret_grade(login_as, db):  # 7.8 워터마크: 대외비 이상이면 모든 쪽 가운데에 비스듬히 "{회사} {사번} {이름} {출력 일시}"(01 첨부 화면 보기와 같은 글)
    plain = done(login_as, "사내 문서")
    secret = done(login_as, "대외비 문서", grade="대외비")
    kim = as_emp(login_as, KIM)
    a = kim.post(f"{API}/docs/{plain['doc_id']}/print", json={})
    b = kim.post(f"{API}/docs/{secret['doc_id']}/print", json={})
    assert a.headers["X-Print-Watermark"] == "0" and b.headers["X-Print-Watermark"] == "1"
    assert gray_pixels(b.content) > gray_pixels(a.content) + 500  # 비스듬한 글씨가 깔렸다
    with db() as s:
        from gw.core import env

        r = ap_print(secret["doc_id"], uid(s, KIM), session=s)
        assert r["watermark_text"].startswith(f"{env('sy.company_name', session=s)} {KIM} 김도윤 20")
        assert r["watermark_text"].split(" ")[-1].count(":") == 1
        mark = r["watermark_text"]
        # 01 첨부 화면 보기와 같은 글 꼴(회사 사번 이름 일시)
        assert len(mark.split(" ")) >= 5
    assert plogs(db, plain["doc_id"])[0][2] is False and plogs(db, secret["doc_id"])[0][2] is True


def test_78_control_grade_blocked_and_logged(login_as, db):  # 7.8 할 수 있는 사람: 통제기술이면 아무도 인쇄하지 못한다 — 거부, 기록(사유), 403
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    g = api_general(kim, title="통제기술 문서")
    with db() as s:
        for emp in (KIM, JUNG):  # 자격을 줘서 열람은 되게 한다. 그래도 인쇄는 못 한다
            e = s.scalars(select(OgEmp).where(OgEmp.emp_no == emp)).one()
            s.add(SyGradeClearance(emp_seq=e.emp_seq, sec_grade=code("1508", "통제기술", session=s), valid_from=date.today() - timedelta(days=1),
                                   valid_to=date.today() + timedelta(days=100), reason="시험", granted_by=1, granted_at=clock.now()))
        set_grade(s, g["doc_id"], "통제기술")
    m = ok(kim.get(f"{API}/docs/{g['doc_id']}"))
    assert m["tools"]["print"] is False and m["print"] == {"allowed": False, "blocked_message": BLOCK_MESSAGE, "seal_available": False}
    for c in (kim, jung):
        r = c.post(f"{API}/docs/{g['doc_id']}/print", json={})
        assert r.status_code == 403 and r.json()["message"] == BLOCK_MESSAGE
    rows = plogs(db, g["doc_id"])
    assert [(x[0], x[1], x[3], x[4], x[6], x[7]) for x in rows] == [("거부", BLOCK_MESSAGE, None, None, None, KIM), ("거부", BLOCK_MESSAGE, None, None, None, JUNG)]
    h = ok(kim.get(f"{API}/docs/{g['doc_id']}/view-log"))  # 거부도 03-06 [인쇄] 탭에 보인다
    assert [(p["result"], p["deny_reason"]) for p in h["prints"]] == [("거부", BLOCK_MESSAGE)] * 2


def test_78_who_can_print_and_not_viewable_is_404_without_log(login_as, db):  # 7.8·8.3: 보기가 되는 사람(기안자·결재·수신·열람)은 인쇄하고, 못 보는 사람은 없는 문서와 같은 404(기록 없음)
    noh, hwang, lee = as_emp(login_as, NOH), as_emp(login_as, HWANG), as_emp(login_as, LEE)
    g = done(login_as, "누가 인쇄", receivers=[{"kind": "사원", "emp_no": NOH}], viewers=[{"emp_no": HWANG}])
    for c in (noh, hwang, as_emp(login_as, JUNG)):
        assert c.post(f"{API}/docs/{g['doc_id']}/print", json={}).status_code == 200
    miss = lee.post(f"{API}/docs/GW29990101-999999/print", json={})
    r = lee.post(f"{API}/docs/{g['doc_id']}/print", json={})
    assert r.status_code == miss.status_code == 404 and r.json() == miss.json()
    assert [x[7] for x in plogs(db, g["doc_id"])] == [NOH, HWANG, JUNG]  # 이강민은 기록 없음


def test_78_progress_rejected_recalled_printable_draft_not(login_as, db):  # 5.8 ②: 진행·반려·회수 문서도 인쇄할 수 있다(검토용), 임시저장은 결재 문서 ID가 없어 못 뽑는다
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    run = api_general(kim, title="진행 중")
    assert kim.post(f"{API}/docs/{run['doc_id']}/print", json={}).status_code == 200
    rej = api_general(kim, title="반려될 문서")
    api_act(jung, rej["doc_id"], "반려", "사유")
    assert kim.post(f"{API}/docs/{rej['doc_id']}/print", json={}).status_code == 200
    d = api_draft(kim)
    r = kim.post(f"{API}/docs/{d['doc_seq']}/print", json={})
    assert r.status_code == 409


def test_78_response_is_inline_pdf_no_store_and_hash_logged(login_as, db):  # 7.8 만드는 곳: 서버가 PDF를 만들고 화면 보기로만 연다(`no-store`, 내려받기 이름 없음). 기록에 쪽 수·옵션·PDF 해시
    g = done(login_as, "응답 머리")
    kim = as_emp(login_as, KIM)
    r = kim.post(f"{API}/docs/{g['doc_id']}/print", json={"opinions": True, "comments": True, "attachments": True})
    assert r.headers["content-type"] == "application/pdf" and r.headers["Content-Disposition"] == "inline"
    assert "filename" not in r.headers["Content-Disposition"] and r.headers["Cache-Control"].startswith("no-store")
    assert r.content[:5] == b"%PDF-" and pdf_pages(r.content) == int(r.headers["X-Print-Pages"])
    row = plogs(db, g["doc_id"])[0]
    assert row[0] == "출력" and row[5] == "의견,댓글,첨부목록" and row[6] == hashlib.sha256(r.content).hexdigest() and row[4] == pdf_pages(r.content)
    kim.post(f"{API}/docs/{g['doc_id']}/print", json={"opinions": False})
    assert plogs(db, g["doc_id"])[1][5] == "없음"  # 인쇄할 때마다 한 줄
    kim.headers.pop("X-CSRF-Token")
    assert kim.post(f"{API}/docs/{g['doc_id']}/print", json={}).status_code == 403  # CSRF


def test_58_body_parts_opinions_comments_attachment_names_are_drawn(login_as, db):  # 5.8 인쇄물: 머리, 결재란, 본문(머리표·명세표·자유 본문), 결재의견·댓글·첨부 목록(파일명만)
    kim = as_emp(login_as, KIM)
    fs = form_seq_of(kim, "품의")
    amount = 1_402_500
    sug = ok(kim.get(f"{API}/forms/{fs}/suggest", params={"amount": amount, "sec_grade": "사내"}))
    d = ok(kim.post(f"{API}/drafts", json={"form_seq": fs, "title": "품의 인쇄", "body": appr_body(),
                                           "lines": {"approvals": [{"order": x["order"], "line_kind": x["line_kind"], "emp_no": x["emp_no"]} for x in sug["steps"]],
                                                     "receivers": [], "viewers": []}}))
    ok(kim.post(f"{API}/drafts/{d['doc_seq']}/files", files={"files": ("견적서.txt", b"x")}))
    did = api_submit(kim, ok(kim.get(f"{API}/drafts/{d['doc_seq']}")))["doc_id"]
    ok(kim.post(f"{API}/docs/{did}/comments", json={"body": "댓글 내용입니다"}))
    with db() as s:
        r = ap_print(did, uid(s, KIM), comments=True, attachments=True, session=s)
        text = "\n".join(t for page in r["texts"] for t in page)
        for needle in ("품의 인쇄", "가나 상사", "용접 보호구", "1,402,500", "합계", "현장 안전 보호구 보충", "결재선", "결재의견", "상신합니다",
                       "댓글 내용입니다", "견적서.txt", "문서번호 : 미부여", "수신: 미지정"):
            assert needle in text, needle
        r2 = ap_print(did, uid(s, KIM), opinions=False, session=s)
        assert "결재의견" not in "\n".join(t for page in r2["texts"] for t in page)


@pytest.fixture()
def sealed(db, login_as):
    """직인을 기안서 양식에 걸고 김도윤에게 사용을 허용한다. 완료 문서와 진행 문서를 하나씩 만든다."""
    from gw.modules.fm.seal import seal_set_forms
    from gw.modules.fm.services import form_get
    from tests.fm.seal_helpers import LIM, strong
    from gw.modules.og.services import user_of_emp

    with db() as s:
        seal = mk_seal(s, "T03SEAL")
        allow_emp(s, seal, KIM)
        from gw.modules.fm.models import FmForm
        s.get(FmForm, form_get("GEN_DRAFT", session=s)["form_seq"]).seal_seq = None  # 기준 seed의 직인은 이미지 파일이 시험 폴더에 없다(seal_helpers 머리말)
        s.flush()
        seal_set_forms(seal.seal_seq, [form_get("GEN_DRAFT", session=s)["form_seq"]], user=strong(user_of_emp(LIM, session=s)), session=s)
    kim, jung, bae = as_emp(login_as, KIM), as_emp(login_as, JUNG), as_emp(login_as, BAE)
    out = {"done": api_general(kim, title="직인 done")["doc_id"], "run": api_general(kim, title="직인 run")["doc_id"]}
    api_act(jung, out["done"], "승인")
    api_act(bae, out["done"], "승인")
    return out


def test_78_seal_only_on_done_doc_with_reason_and_logged(login_as, db, sealed):  # 7.8 직인: 완료 문서에서 `seal_can_use`가 참일 때. 사유가 있어야 하고, 사용번호가 인쇄 기록에 남는다. 02가 거절하면 거부와 사유
    kim = as_emp(login_as, KIM)
    m = ok(kim.get(f"{API}/docs/{sealed['done']}"))
    assert m["print"]["seal_available"] is True
    assert ok(kim.get(f"{API}/docs/{sealed['run']}"))["print"]["seal_available"] is False  # 진행 문서는 안 보인다
    plain = kim.post(f"{API}/docs/{sealed['done']}/print", json={})
    r = kim.post(f"{API}/docs/{sealed['done']}/print", json={"seal": True, "seal_reason": "거래처 제출"})
    assert r.status_code == 200 and r.headers["X-Print-Seal-No"].startswith("SEAL-")
    assert r.content != plain.content and pdf_pages(r.content) == pdf_pages(plain.content)
    rows = plogs(db, sealed["done"])
    assert rows[1][0] == "출력" and rows[1][3] == r.headers["X-Print-Seal-No"] and rows[1][5].endswith("직인") and rows[0][3] is None
    with db() as s:
        u = s.scalars(select(FmSealUseLog).where(FmSealUseLog.doc_id == sealed["done"])).all()
        assert len(u) == 1 and u[0].use_no == r.headers["X-Print-Seal-No"] and u[0].output_hash == hashlib.sha256(r.content).hexdigest()
    # 사유 없음 → 02가 거절 → 인쇄 거부 기록(사유)과 403
    n = kim.post(f"{API}/docs/{sealed['done']}/print", json={"seal": True})
    assert n.status_code == 403 and "사유" in n.json()["message"]
    # 진행 문서에는 직인을 넣을 수 없다
    p = kim.post(f"{API}/docs/{sealed['run']}/print", json={"seal": True, "seal_reason": "x"})
    assert p.status_code == 403 and "완료" in p.json()["message"]
    assert [(x[0], x[1] is not None) for x in plogs(db, sealed["run"])] == [("거부", True)]
    # 허용 대상이 아닌 사람(정민아)은 직인을 못 넣고, 직인 없는 인쇄는 된다
    jung = as_emp(login_as, JUNG)
    q = jung.post(f"{API}/docs/{sealed['done']}/print", json={"seal": True, "seal_reason": "x"})
    assert q.status_code == 403
    assert ok(jung.get(f"{API}/docs/{sealed['done']}"))["print"]["seal_available"] is False
    assert jung.post(f"{API}/docs/{sealed['done']}/print", json={}).status_code == 200
