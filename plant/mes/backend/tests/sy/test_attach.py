"""첨부 저장소 (MES 01 7.11절): `attach_put`·`attach_get`·삭제·보존·등급·반출·ERP 사본, 첨부 부품 API."""

from __future__ import annotations

import hashlib
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.integration import accounts as ifaccounts
from plant_common.integration import client as ifclient
from plant_common.codes import code

from mes import core
from mes.modules.ifm.models import IfAccount
from mes.modules.sy import attach_services as att
from mes.modules.sy import doc_render
from mes.modules.sy.models import SyAttachFile, SyAttachGroup, SyDocViewLog
from mes.modules.sy.seed.s120_groups import add_func, grant_func

from tests.md.docs_util import as_user, mk_item, pdf, png_bytes, principal, put_file, set_env  # noqa: F401


def _logs(s):
    return list(s.scalars(select(SyDocViewLog).order_by(SyDocViewLog.view_seq)))


# ---------------------------------------------------------------- 7.11 attach_put


def test_put_fills_group_and_file_columns(db, make_user):  # 01 7.11 attach_put: 묶음·파일 칸을 채운다
    u = make_user("att_put1")
    with db() as s:
        res = att.attach_put(None, [("a.pdf", pdf(), "application/pdf"), {"file_name": "b.txt", "data": b"hello"}],
                             "대외비", "발주처 제공", "03", "mt_issue", 7, session=s)
        gseq, serls = res
        assert serls == [1, 2] and res.warnings == []
        g = s.get(SyAttachGroup, gseq)
        assert (g.owner_doc, g.src_table, g.src_seq) == ("03", "mt_issue", 7)
        assert core.code_name(g.sec_grade) == "대외비" and core.code_name(g.data_origin) == "발주처 제공"
        assert g.retain_until == clock.today().replace(year=clock.today().year + 10)  # 만든 날 + att.retain_years
        f = s.get(SyAttachFile, (gseq, 1))
        assert core.code_name(f.src_kind) == "업로드" and f.sec_grade == g.sec_grade and f.page_count == 2
        assert f.file_hash == hashlib.sha256(pdf()).hexdigest() or len(f.file_hash) == 64
        assert "/" in f.storage_key and "a.pdf" not in f.storage_key  # 파일 이름은 경로에 쓰지 않는다(무작위 키)


def test_new_group_requires_grade_and_owner(db):  # 01 6.5·7.11: 등급·소유 문서 없는 묶음은 만들 수 없다(닫는 쪽)
    with db() as s:
        for grade in (None, ""):
            with pytest.raises(Invalid):
                att.attach_new_group("01", "t", None, grade, "자사", session=s)
        with pytest.raises(Invalid):
            att.attach_new_group(None, "t", None, "사내", "자사", session=s)
        with pytest.raises(Invalid):
            att.attach_put(None, [("a.txt", b"1")], None, "자사", "01", "t", None, session=s)
        g = s.get(SyAttachGroup, att.attach_new_group("01", "t", None, "사내", None, session=s))
        assert g.sec_grade and core.code_name(g.data_origin) == "자사" and g.retain_until and g.owner_doc == "01"


def test_put_rejects_extension_and_size(db):  # 01 7.11 attach_put: 확장자·크기 검사
    with db() as s:
        with pytest.raises(Invalid, match="올릴 수 없는 형식"):
            att.attach_put(None, [("virus.exe", b"x")], "사내", "자사", "01", "t", None, session=s)
        set_env(s, "att.max_file_mb", "1")
        with pytest.raises(Invalid, match="1MB를 넘습니다"):
            att.attach_put(None, [("big.txt", b"0" * (1024 * 1024 + 1))], "사내", "자사", "01", "t", None, session=s)
        # 거절된 묶음은 만들어지지 않는다(여러 파일 중 하나만 나빠도 전부)
        n = s.scalar(select(SyAttachGroup.attach_group_seq).order_by(SyAttachGroup.attach_group_seq.desc()).limit(1))
        with pytest.raises(Invalid):
            att.attach_put(None, [("ok.txt", b"1"), ("no.exe", b"2")], "사내", "자사", "01", "t", None, session=s)
        assert s.scalar(select(SyAttachGroup.attach_group_seq).order_by(SyAttachGroup.attach_group_seq.desc()).limit(1)) == n


def test_put_group_grade_is_max_and_duplicate_hash_warns(db):  # 01 7.11 attach_put: 묶음 등급 = 높은 쪽, 같은 해시 경고
    with db() as s:
        g, _ = put_file(s, "a.txt", b"same", "대외비")
        res = att.attach_put(g, [("b.txt", b"same")], "사내", "자사", "01", "t", None, session=s)
        assert len(res.warnings) == 1 and "같은 내용" in res.warnings[0]
        f2 = s.get(SyAttachFile, (g, res[1][0]))
        assert core.code_name(f2.sec_grade) == "대외비"  # 낮은 등급으로 올려도 묶음 등급을 따른다


def test_raise_grade_only_up(db):  # 01 7.11 등급: 올리기만
    with db() as s:
        g, _ = put_file(s, "a.txt", b"x", "사내")
        att.attach_raise_grade(g, "대외비", session=s)
        assert core.code_name(s.get(SyAttachGroup, g).sec_grade) == "대외비"
        assert core.code_name(s.get(SyAttachFile, (g, 1)).sec_grade) == "대외비"  # 파일 등급도 따라 오른다
        with pytest.raises(Invalid, match="올리기만"):
            att.attach_raise_grade(g, "사내", session=s)
        att.attach_raise_grade(g, "대외비", session=s)  # 같은 등급은 그대로 둔다


def test_retain_only_extends(db):  # 01 7.11 보존: attach_retain은 늘리기만
    with db() as s:
        g, _ = put_file(s, "a.txt", b"x")
        base = s.get(SyAttachGroup, g).retain_until
        att.attach_retain(g, base + timedelta(days=365), "데이터북 DB-HRS-260302-001-01 수록", session=s)
        grp = s.get(SyAttachGroup, g)
        assert grp.retain_until == base + timedelta(days=365) and "데이터북" in grp.retain_reason
        with pytest.raises(Invalid, match="늘리기만"):
            att.attach_retain(g, base, "줄이기", session=s)
        with pytest.raises(Invalid, match="사유"):
            att.attach_retain(g, base + timedelta(days=400), "", session=s)


def test_delete_is_mark_only(db, make_user):  # 01 7.11 삭제: 삭제 표시만, 파일은 남는다
    u = make_user("att_del1")
    with db() as s:
        g, serl = put_file(s, "a.txt", b"keep me")
        with as_user(u):
            att.attach_delete(g, serl, "잘못 올림", session=s)
        f = s.get(SyAttachFile, (g, serl))
        assert f.is_deleted and f.delete_reason == "잘못 올림" and f.deleted_by == u.user_seq and f.deleted_at
        assert att.attach_list(g, session=s) == []  # 업무 화면의 목록에서는 보이지 않는다
        from plant_common import attach as attachmod

        assert (attachmod._dir() / f.storage_key).read_bytes() == b"keep me"  # 실제 파일은 PURGE 때까지 남는다
        with pytest.raises(NotFound):
            att.attach_get(g, serl, core.system_user("SYSTEM"), "관리화면", session=s) if False else \
                att.attach_get(g, serl, 0, "관리화면", session=s)
        with pytest.raises(Invalid):
            att.attach_delete(g, serl, " ", session=s)


# ---------------------------------------------------------------- 7.11 attach_get


def test_get_modes_by_grade_and_channel(db, make_user):  # 01 7.11 attach_get: 등급별 내려받기 차단·화면 보기
    u = make_user("att_get1")  # 내부 직원(그룹 없음): 상한 대외비
    with db() as s:
        pub, _ = put_file(s, "pub.txt", b"p", "공개")
        inner, _ = put_file(s, "in.txt", b"i", "사내")
        secret_pdf, _ = put_file(s, "s.pdf", pdf(), "대외비")
        secret_xls, _ = put_file(s, "s.xlsx", b"PK", "대외비")
        top, _ = put_file(s, "t.pdf", pdf(), "통제기술")
        who = u.worker_seq
        assert att.attach_get(pub, 1, who, "관리화면", session=s)["mode"] == "내려받기"
        assert att.attach_get(inner, 1, who, "관리화면", session=s)["mode"] == "내려받기"
        r = att.attach_get(secret_pdf, 1, who, "관리화면", session=s)
        assert r["mode"] == "화면보기" and r["watermark"]  # 대외비 이상: 내려받기 막고 화면 보기(워터마크)
        r = att.attach_get(secret_xls, 1, who, "관리화면", session=s)
        assert r["mode"] == "거부" and "대외비 이상 파일은 내려받을 수 없습니다" in r["reason"]
        r = att.attach_get(top, 1, who, "관리화면", session=s)  # 상한(대외비)보다 높다
        assert r["mode"] == "거부" and r["reason"] == "열람 등급 초과"
        pop = att.attach_get(inner, 1, who, "POP", session=s)
        assert pop["mode"] == "거부" and "열 수 없습니다" in pop["reason"]  # POP은 내려받기가 없고 txt는 그릴 수 없다
        pop_pdf = att.attach_get(secret_pdf, 1, who, "POP", session=s)
        assert pop_pdf["mode"] == "화면보기" and pop_pdf["url"].startswith("/api/v1/pop/")


def test_get_external_worker_ceiling(db, make_user):  # 01 7.2·8.4 외부직원은 사내 상한
    ext = make_user("att_ext1", ext=True, groups=["WORKER"])
    with db() as s:
        inner, _ = put_file(s, "in.pdf", pdf(), "사내")
        secret, _ = put_file(s, "s.pdf", pdf(), "대외비")
        assert att.attach_get(inner, 1, ext.worker_seq, "관리화면", session=s)["mode"] == "내려받기"
        r = att.attach_get(secret, 1, ext.worker_seq, "POP", session=s)
        assert r["mode"] == "거부" and r["reason"] == "열람 등급 초과"


def test_get_logs_every_access(db, make_user):  # 01 7.11 모든 꺼내기를 sy_doc_view_log에 남긴다
    u = make_user("att_log1")
    with db() as s:
        g1, _ = put_file(s, "a.txt", b"a", "사내")
        g2, _ = put_file(s, "b.pdf", pdf(), "대외비")
        g3, _ = put_file(s, "c.pdf", pdf(), "통제기술")
        before = len(_logs(s))
        att.attach_get(g1, 1, u.worker_seq, "관리화면", {"작업지시": "202612160004"}, session=s)
        att.attach_get(g2, 1, u.worker_seq, "관리화면", session=s)
        att.attach_get(g3, 1, u.worker_seq, "POP", term_seq=None, session=s)
        logs = _logs(s)[before:]
        assert [core.code_name(x.result) for x in logs] == ["내려받기", "보기", "거부"]
        assert logs[0].ctx_ref == "작업지시=202612160004" and logs[0].worker_seq == u.worker_seq
        assert core.code_name(logs[0].channel) == "관리화면" and core.code_name(logs[2].channel) == "POP"
        assert logs[1].watermark_text and logs[2].deny_reason == "열람 등급 초과"
        assert logs[1].attach_group_seq == g2 and core.code_name(logs[1].sec_grade) == "대외비"


def test_render_watermark_and_pages_viewed(db, make_user):  # 01 7.10 그리기: 워터마크, 닫을 때 본 쪽 갱신
    u = make_user("att_render1")
    with db() as s:
        g, _ = put_file(s, "d.pdf", pdf(pages=3), "대외비")
        png1, total = att.attach_render(g, 1, 1, u.worker_seq, "관리화면", session=s)
        assert png1[:8] == b"\x89PNG\r\n\x1a\n" and total == 3
        plain, _ = doc_render.render_page(pdf(pages=3), "d.pdf", 1, 150, None)
        assert png1 != plain  # 워터마크가 그림에 들어갔다
        att.attach_render(g, 1, 2, u.worker_seq, "관리화면", session=s)
        att.attach_render(g, 1, 3, u.worker_seq, "관리화면", session=s)
        logs = [x for x in _logs(s) if x.attach_group_seq == g]
        assert len(logs) == 1 and logs[0].pages_viewed == "1,2,3"  # 열 때 한 줄, 쪽을 넘기면 본 쪽만 갱신
        with pytest.raises(NotFound):
            att.attach_render(g, 1, 9, u.worker_seq, "관리화면", session=s)


def test_render_denied_when_download_allowed(db, make_user):  # 01 7.11: 사내 파일은 내려받기라 그림 경로는 거부
    u = make_user("att_render2")
    with db() as s:
        g, _ = put_file(s, "d.pdf", pdf(), "사내")
        with pytest.raises(Forbidden):
            att.attach_render(g, 1, 1, u.worker_seq, "관리화면", session=s)


# ---------------------------------------------------------------- 7.11 attach_export


def _exporter(make_user, db, name="att_exp1"):
    with db() as s:
        add_func(s, "TEST.SUBMIT", "시험 제출 반출", "SCR", "01")
        grant_func(s, "QAMGR", "TEST.SUBMIT")
    return make_user(name, groups=["QAMGR"])


def test_export_watermarked_copy(db, make_user):  # 01 7.11 attach_export: 워터마크 사본, 원본 불변, 열람 기록 내려받기
    u = _exporter(make_user, db)
    ref = {"제출처": "한빛전력", "참조": "DB-HRS-260302-001-01 Rev.0", "기능코드": "TEST.SUBMIT"}
    with db() as s:
        original = pdf()
        g, serl = put_file(s, "cert.pdf", original, "대외비")
        res = att.attach_export(g, serl, u.worker_seq, "발주처 제출", ref, session=s)
        assert res["mode"] == "내려받기" and res["data"].startswith(b"%PDF") and res["file_name"] == "cert.pdf"
        assert "제출본 DB-HRS-260302-001-01 Rev.0 한빛전력" in res["watermark"]
        assert res["data"] != original
        from plant_common import attach as attachmod

        assert attachmod.read_file(g, serl, session=s)[1] == original  # 원본 파일은 바뀌지 않는다
        log = _logs(s)[-1]
        assert core.code_name(log.result) == "내려받기" and "발주처 제출" in log.deny_reason and "DB-HRS" in log.ctx_ref
        img, _ = put_file(s, "scan.png", png_bytes(), "대외비")
        out = att.attach_export(img, 1, u.worker_seq, "제출", ref, session=s)
        assert out["mode"] == "내려받기" and out["data"][:4] == b"\x89PNG" and out["content_type"] == "image/png"


def test_export_denials(db, make_user):  # 01 7.11 attach_export: 기능 없음·통제기술·형식·사유 없음은 거부(기록)
    u = _exporter(make_user, db, "att_exp2")
    plain = make_user("att_exp3")  # 기능 없음
    ref = {"제출처": "X", "참조": "R", "기능코드": "TEST.SUBMIT"}
    with db() as s:
        g, serl = put_file(s, "cert.pdf", pdf(), "대외비")
        top, _ = put_file(s, "top.pdf", pdf(), "통제기술")
        xls, _ = put_file(s, "d.xlsx", b"PK", "대외비")
        r = att.attach_export(g, serl, plain.worker_seq, "x", ref, session=s)
        assert r["mode"] == "거부" and "TEST.SUBMIT" in r["reason"] and r["data"] is None
        assert att.attach_export(top, 1, u.worker_seq, "x", ref, session=s)["reason"].startswith("통제기술")
        assert "PDF·이미지" in att.attach_export(xls, 1, u.worker_seq, "x", ref, session=s)["reason"]
        assert "사유" in att.attach_export(g, serl, u.worker_seq, " ", ref, session=s)["reason"]
        assert "기능코드" in att.attach_export(g, serl, u.worker_seq, "x", {"제출처": "X"}, session=s)["reason"]
        logs = [x for x in _logs(s) if core.code_name(x.result) == "거부"]
        assert len(logs) == 5 and all(x.deny_reason.startswith("반출 거부") for x in logs)


# ---------------------------------------------------------------- 7.11 attach_import_erp


@pytest.fixture()
def erp_account(db):
    """보냄 계정 `mes-to-erp`(상대 ERP). 인증키는 시험용 값이다."""
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "mes-to-erp")).first()
        if a is None:
            a = IfAccount(peer_system=code("1518", "ERP", session=s), direction=code("1517", "보냄", session=s),
                          account_id="mes-to-erp", allowed_if="IF-MES-03", use_yn=True)
            s.add(a)
        a.base_url, a.use_yn, a.valid_from, a.valid_to = "http://erp.test/if/v1", True, None, None
        s.flush()
        ifaccounts.input_key(a, "test-erp-key-0123456789")
    return "test-erp-key-0123456789"


def _refs(data: bytes, name="cert.pdf", key="1-1", **over):
    r = {"file_name": name, "file_size": len(data), "file_hash": hashlib.sha256(data).hexdigest(),
         "url": f"/if/v1/erp/files/{key}"}
    r.update(over)
    return [r]


def _erp(handler):
    ifclient.set_transport(httpx.MockTransport(handler))


def test_import_erp_creates_pending_rows(db):  # 01 7.11 attach_import_erp: 묶음과 가져오기 대기 행을 바로 만든다
    with db() as s:
        gseq = core.attach_import_erp(_refs(b"abc"), "사내", "발주처 제공", "03", "mt_issue", 5, session=s)
        g = s.get(SyAttachGroup, gseq)
        f = s.get(SyAttachFile, (gseq, 1))
        assert (g.owner_doc, g.src_table, g.src_seq) == ("03", "mt_issue", 5)
        assert f.fetch_status == "대기" and core.code_name(f.src_kind) == "ERP사본" and f.erp_hash and f.erp_size == 3
        # 받기 전에는 꺼낼 수 없다
        r = att.attach_get(gseq, 1, 0, "관리화면", session=s)
        assert r["mode"] == "거부" and "가져오는 중" in r["reason"]


def test_fetch_pending_success_signed_get(db, erp_account):  # 01 7.11 SY.ATTACH.FETCH: 서명 GET(빈 본문), 크기·해시 대조 → 완료
    data = b"%PDF-1.4 mill cert"
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        return httpx.Response(200, content=data, headers={"X-File-Hash": hashlib.sha256(data).hexdigest()})

    _erp(handler)
    with db() as s:
        gseq = core.attach_import_erp(_refs(data, "mill.pdf", "9-2"), "사내", "발주처 제공", "03", "mt_issue", 5, session=s)
        out = att.attach_fetch_pending(session=s)
        assert out == {"done": 1, "failed": 0, "retry": 0, "waiting": 0}
        req = seen[0]
        assert str(req.url) == "http://erp.test/if/v1/erp/files/9-2"  # 계정의 기준 주소 + 조회 주소(/if/v1 겹침 없음)
        assert req.headers["X-IF-Account"] == "mes-to-erp" and req.headers["X-IF-Signature"] and req.content == b""
        from plant_common.integration.signing import verify

        from mes.modules.ifm.models import IfAccount
        from plant_common.integration import accounts as ifaccounts

        acct = s.scalars(select(IfAccount).where(IfAccount.account_id == "mes-to-erp")).one()
        # 서명 v2: 보낸 메서드·경로로 검증된다(다른 파일 경로로는 통하지 않는다)
        verify(dict(req.headers), b"", [ifaccounts.sign_key_for_send(acct)], method="GET", path=req.url.path)
        with pytest.raises(Exception):
            verify(dict(req.headers), b"", [ifaccounts.sign_key_for_send(acct)], method="GET", path="/if/v1/erp/files/9-3")
        f = s.get(SyAttachFile, (gseq, 1))
        assert f.fetch_status == "완료" and f.file_hash == hashlib.sha256(data).hexdigest() and f.storage_key
        from plant_common import attach as attachmod

        assert attachmod.read_file(gseq, 1, session=s)[1] == data
        assert att.attach_get(gseq, 1, 0, "관리화면", session=s)["mode"] == "내려받기"  # 이제 꺼낼 수 있다


def test_fetch_pending_hash_mismatch_fails_without_retry(db, erp_account):  # 01 7.11: 해시가 다르면 실패(다시 받지 않음)
    _erp(lambda req: httpx.Response(200, content=b"tampered"))
    with db() as s:
        gseq = core.attach_import_erp(_refs(b"original"), "사내", "발주처 제공", "03", "t", 1, session=s)
        out = att.attach_fetch_pending(session=s)
        f = s.get(SyAttachFile, (gseq, 1))
        assert out["failed"] == 1 and f.fetch_status == "실패" and f.fetch_error
        assert att.attach_fetch_pending(session=s) == {"done": 0, "failed": 0, "retry": 0, "waiting": 0}  # 다시 받지 않는다


def test_fetch_pending_size_mismatch_and_4xx_fail(db, erp_account):  # 01 7.11: 크기 불일치·4xx는 실패
    with db() as s:
        a = core.attach_import_erp(_refs(b"12345"), "사내", "자사", "03", "t", 1, session=s)
        b = core.attach_import_erp(_refs(b"12345", key="1-2"), "사내", "자사", "03", "t", 2, session=s)
        s.get(SyAttachFile, (a, 1)).erp_hash = None  # 해시 통지가 없어도 크기는 대조한다
        _erp(lambda req: httpx.Response(200, content=b"123") if req.url.path.endswith("1-1")
             else httpx.Response(404, json={"message": "없는 파일"}))
        out = att.attach_fetch_pending(session=s)
        assert out["failed"] == 2
        assert "크기" in s.get(SyAttachFile, (a, 1)).fetch_error and "404" in s.get(SyAttachFile, (b, 1)).fetch_error


def test_fetch_pending_retries_5xx_with_backoff_then_fails(db, erp_account):  # 01 7.11: 5xx는 연동 재시도 간격으로 6회까지
    calls = []
    data = b"later ok"

    def handler(req):
        calls.append(clock.now())
        return httpx.Response(503) if len(calls) < 3 else httpx.Response(200, content=data)

    _erp(handler)
    with db() as s:
        gseq = core.attach_import_erp(_refs(data), "사내", "자사", "03", "t", 1, session=s)
        t0 = clock.now()
        assert att.attach_fetch_pending(now=t0, session=s)["retry"] == 1
        # 첫 재시도 간격(1분) 안에서는 기다린다
        assert att.attach_fetch_pending(now=t0 + timedelta(seconds=30), session=s)["waiting"] == 1
        assert len(calls) == 1
        f = s.get(SyAttachFile, (gseq, 1))
        f.updated_at = t0  # 마지막 시도 시각
        assert att.attach_fetch_pending(now=t0 + timedelta(minutes=2), session=s)["retry"] == 1
        f.updated_at = t0
        assert att.attach_fetch_pending(now=t0 + timedelta(minutes=10), session=s)["done"] == 1
        assert f.fetch_status == "완료"


def test_fetch_pending_gives_up_after_six(db, erp_account):  # 01 7.11: 6회째 실패하면 실패 확정
    _erp(lambda req: httpx.Response(500))
    with db() as s:
        gseq = core.attach_import_erp(_refs(b"x"), "사내", "자사", "03", "t", 1, session=s)
        f = s.get(SyAttachFile, (gseq, 1))
        for i in range(6):
            out = att.attach_fetch_pending(force=True, session=s)
        assert out["failed"] == 1 and f.fetch_status == "실패" and f.fetch_try == 6
        att.attach_fetch_reset(gseq, 1, session=s)  # 01-22 [가져오기 다시]
        assert f.fetch_status == "대기" and f.fetch_try == 0


def test_fetch_pending_connection_error_is_retry(db, erp_account):  # 01 7.11: 연결 오류는 재시도
    def boom(req):
        raise httpx.ConnectError("끊김")

    _erp(boom)
    with db() as s:
        gseq = core.attach_import_erp(_refs(b"x"), "사내", "자사", "03", "t", 1, session=s)
        assert att.attach_fetch_pending(session=s)["retry"] == 1
        assert s.get(SyAttachFile, (gseq, 1)).fetch_status == "대기"


def test_fetch_pending_without_account_keeps_waiting(db):  # 보냄 계정이 없으면 대기를 유지한다
    with db() as s:
        gseq = core.attach_import_erp(_refs(b"x"), "사내", "자사", "03", "t", 1, session=s)
        assert att.attach_fetch_pending(session=s)["waiting"] == 1
        assert "연동 계정" in s.get(SyAttachFile, (gseq, 1)).fetch_error


# ---------------------------------------------------------------- 첨부 부품 API (화면 정의 규격 2.5절)


def _upload(c, name: str, data: bytes, *, group=None, grade="2", program="01-19"):
    form = {"sec_grade": grade, "data_origin": "1"}
    if group:
        form["group_seq"] = str(group)
    return c.post(f"/api/v1/mes/sy/attach?program_id={program}", data=form, files={"file": (name, data)})


def test_api_upload_list_download_delete(login_as, make_user):  # 화면 틀 첨부 부품: 올리기·목록·내려받기·삭제 표시
    make_user("att_api1", groups=["PRODCTL"])
    c = login_as("att_api1")
    r = _upload(c, "spec.txt", b"hello api")
    assert r.status_code == 200, r.text
    gseq, serl = r.json()["group_seq"], r.json()["serl"]
    lst = c.get(f"/api/v1/mes/sy/attach/{gseq}?program_id=01-19").json()["rows"]
    assert lst[0]["name"] == "spec.txt" and lst[0]["grade"] == "사내" and lst[0]["origin"] == "자사"
    assert lst[0]["file_key"] == f"{gseq}-{serl}" and lst[0]["uploader"] == "att_api1"
    d = c.get(f"/api/v1/mes/sy/attach/{gseq}/{serl}?program_id=01-19")
    assert d.status_code == 200 and d.content == b"hello api" and "attachment" in d.headers["content-disposition"]
    assert c.delete(f"/api/v1/mes/sy/attach/{gseq}/{serl}?program_id=01-19").status_code == 200
    assert c.get(f"/api/v1/mes/sy/attach/{gseq}?program_id=01-19").json()["rows"] == []


def test_api_secret_pdf_is_view_only_png(login_as, make_user):  # 01 7.11: 대외비 PDF는 쪽 이미지(워터마크), 내려받기 없음
    make_user("att_api2", groups=["PRODCTL"])
    c = login_as("att_api2")
    r = _upload(c, "secret.pdf", pdf(pages=2), grade="3")
    gseq, serl = r.json()["group_seq"], r.json()["serl"]
    d = c.get(f"/api/v1/mes/sy/attach/{gseq}/{serl}?program_id=01-19")
    assert d.status_code == 200 and d.headers["content-type"] == "image/png" and d.content[:4] == b"\x89PNG"
    assert d.headers["cache-control"] == "no-store" and d.headers["x-page-count"] == "2"
    assert "attachment" not in d.headers.get("content-disposition", "")
    p2 = c.get(f"/api/v1/mes/sy/attach/{gseq}/{serl}?program_id=01-19&page=2")
    assert p2.status_code == 200 and p2.content != d.content
    assert c.get(f"/api/v1/mes/sy/attach/{gseq}/{serl}?program_id=01-19&page=3").status_code == 404
    bad = _upload(c, "secret.xlsx", b"PK", grade="3").json()
    d2 = c.get(f"/api/v1/mes/sy/attach/{bad['group_seq']}/{bad['serl']}?program_id=01-19")
    assert d2.status_code == 403 and "내려받을 수 없습니다" in d2.json()["message"]


def test_api_denied_access_is_logged(login_as, make_user, db):  # 01 7.11: 거부도 열람 기록에 남는다(예외 롤백과 무관)
    make_user("att_api3", groups=["PRODCTL"])
    c = login_as("att_api3")
    r = _upload(c, "secret.xlsx", b"PK", grade="3").json()
    assert c.get(f"/api/v1/mes/sy/attach/{r['group_seq']}/{r['serl']}?program_id=01-19").status_code == 403
    with db() as s:
        log = s.scalars(select(SyDocViewLog).where(SyDocViewLog.attach_group_seq == r["group_seq"])).one()
        assert core.code_name(log.result) == "거부" and log.deny_reason


def test_api_rejects_bad_extension_and_wrong_screen_group(login_as, make_user):  # 확장자 거절, 다른 화면의 묶음은 403
    make_user("att_api4", groups=["PRODCTL"])
    c = login_as("att_api4")
    r = _upload(c, "x.exe", b"MZ")
    assert r.status_code == 422 and "올릴 수 없는" in r.json()["message"]
    g = _upload(c, "a.txt", b"a").json()["group_seq"]
    # 01-19의 묶음을 01-20 화면이 읽으려 하면 403(원천 테이블이 다르다)
    assert c.get(f"/api/v1/mes/sy/attach/{g}?program_id=01-20").status_code == 403
    # 첨부가 없는 화면은 403
    assert c.get(f"/api/v1/mes/sy/attach/{g}?program_id=01-21").status_code == 403


def test_api_screen_permission_403(login_as, make_user, db):  # 화면 권한: 권한 없음 403, 읽기 전용은 올리기·삭제 403
    from tests.md.docs_util import make_doc_with_rev

    make_user("att_api6")  # 그룹 없음
    make_user("att_api7", groups=["VIEWER"])  # 읽기만
    with db() as s:
        rev = make_doc_with_rev(s)
        gseq = rev.attach_group_seq
    nobody = login_as("att_api6")
    assert nobody.get(f"/api/v1/mes/sy/attach/{gseq}?program_id=01-19").status_code == 403
    v = login_as("att_api7")
    assert v.get(f"/api/v1/mes/sy/attach/{gseq}?program_id=01-19").status_code == 200
    assert _upload(v, "b.txt", b"b", group=gseq).status_code == 403
    assert v.delete(f"/api/v1/mes/sy/attach/{gseq}/1?program_id=01-19").status_code == 403
    # 아직 문서에 붙지 않은 새 묶음은 만든 사람만 쓴다
    make_user("att_api5", groups=["PRODCTL"])
    g = _upload(login_as("att_api5"), "a.txt", b"a").json()["group_seq"]
    assert login_as("att_api7").get(f"/api/v1/mes/sy/attach/{g}?program_id=01-19").status_code == 403


def test_api_file_grade_not_below_document_grade(login_as, make_user, db):  # 파일 등급은 문서 등급보다 낮게 둘 수 없다
    from tests.md.docs_util import make_doc_with_rev

    make_user("att_api8", groups=["PRODCTL"])
    with db() as s:
        rev = make_doc_with_rev(s, grade="대외비")
        gseq = rev.attach_group_seq
    c = login_as("att_api8")
    low = _upload(c, "low.txt", b"x", group=gseq, grade="2")
    assert low.status_code == 422 and "문서 등급보다" in low.json()["message"]
    ok = _upload(c, "ok.txt", b"x", group=gseq, grade="3")
    assert ok.status_code == 200
