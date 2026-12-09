"""첨부 저장소 처리 (01 7.11절, 9.1절 "첨부"): attach_put·get·bytes·list·delete·raise_grade·retain·copy·view_list."""

from __future__ import annotations

import hashlib
import io
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from gw import core
from gw.modules.sy.models import SyAttachFile, SyAttachGroup, SyAttachViewLog, SyGradeClearance
from gw.modules.sy.services import env_set

PDF = b"%PDF-1.4 fake"


def real_pdf(pages: int = 2) -> bytes:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument.new()
    for _ in range(pages):
        pdf.new_page(300, 400)
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


def png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (120, 80), "white").save(out, format="PNG")
    return out.getvalue()


def f(name="a.pdf", data=PDF, **kw):
    return {"file_name": name, "data": data, **kw}


def put(files, grade="사내", origin="자사", gseq=None, **kw):
    return core.attach_put(gseq, files, grade, origin, "03", "ap_doc", 7, **kw)


def view_rows(s, gseq):
    return list(s.scalars(select(SyAttachViewLog).where(SyAttachViewLog.attach_group_seq == gseq)
                          .order_by(SyAttachViewLog.view_seq)))


# ---------------------------------------------------------------- 7.11 attach_put


def test_put_stores_hash_random_key_and_retention(db, app):  # 7.11 attach_put: SHA-256, 무작위 저장소 키, 보존 기한
    with db() as s:
        gseq, serls = put([f("견적서.pdf", b"hello", content_type="application/pdf")])
        assert serls == [1]
        fl = s.get(SyAttachFile, (gseq, 1))
        assert fl.file_hash == hashlib.sha256(b"hello").hexdigest() and fl.file_size == 5
        assert "견적서" not in fl.storage_key and fl.storage_key[2] == "/" and len(fl.storage_key) == 35  # 이름이 경로에 없다
        assert (Path(app.state.settings.attach_dir) / fl.storage_key).read_bytes() == b"hello"
        assert fl.src_kind == code("1512", "업로드") and fl.fetch_status is None and fl.is_deleted is False
        g = s.get(SyAttachGroup, gseq)
        assert (g.owner_doc, g.src_table, g.src_seq) == ("03", "ap_doc", 7)
        assert g.retain_until == clock.today().replace(year=clock.today().year + 10) if clock.today().month != 2 or clock.today().day != 29 \
            else True
        assert g.sec_grade == code("1508", "사내") and g.data_origin == code("1509", "자사")


def test_put_rejects_extension_and_size(db):  # 7.11 attach_put: 확장자(att.allowed_ext)·크기(att.max_file_mb) 검사
    with db():
        with pytest.raises(Invalid, match="올릴 수 없는 형식"):
            put([f("run.exe", b"MZ")])
        with pytest.raises(Invalid, match="올릴 수 없는 형식"):
            put([f("noext", b"x")])
        with pytest.raises(Invalid, match="빈 파일"):
            put([f("a.pdf", b"")])
        env_set("att.max_file_mb", "1")
        with pytest.raises(Invalid, match="너무 큽니다"):
            put([f("big.pdf", b"x" * (1024 * 1024 + 1))])
        put([f("ok.pdf", b"x" * (1024 * 1024))])  # 정확히 1MB는 된다
        env_set("att.allowed_ext", "txt")
        with pytest.raises(Invalid):
            put([f("a.pdf")])


def test_put_all_or_nothing(db, app):  # 7.11: 한 파일이라도 어기면 아무것도 저장하지 않는다
    with db() as s:
        before = s.scalars(select(SyAttachGroup.attach_group_seq)).all()  # 02의 직인 seed가 묶음 하나를 만든다: 시험 전후로 견준다
        with pytest.raises(Invalid):
            put([f("a.pdf"), f("b.exe", b"MZ")])
        assert s.scalars(select(SyAttachGroup.attach_group_seq)).all() == before
        d = Path(app.state.settings.attach_dir)
        assert not d.exists() or not [p for p in d.rglob("*") if p.is_file()]


def test_put_path_traversal_name_is_cleaned(db):  # 7.11: 파일 이름은 경로에 쓰지 않는다(이름만 남긴다)
    with db() as s:
        gseq, _ = put([f("..\\..\\etc/passwd.txt", b"x")])
        assert s.get(SyAttachFile, (gseq, 1)).file_name == "passwd.txt"


def test_group_grade_is_the_higher_one(db):  # 7.11 attach_put: 묶음 등급 = 넘긴 등급과 파일 등급 중 높은 것
    with db() as s:
        gseq, _ = put([f("a.pdf", sec_grade="대외비"), f("b.pdf", b"2")], grade="사내")
        g = s.get(SyAttachGroup, gseq)
        assert g.sec_grade == code("1508", "대외비")
        # 파일 등급은 묶음 등급 아래로 둘 수 없다(6.6절): 사내로 올린 b도 대외비
        assert {x.sec_grade for x in s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == gseq))} == {code("1508", "대외비")}
        # 더 낮은 등급으로 더해도 묶음은 낮아지지 않는다
        put([f("c.pdf", b"3")], grade="공개", gseq=gseq)
        assert s.get(SyAttachFile, (gseq, 3)).sec_grade == code("1508", "대외비")
        # 더 높은 등급을 더하면 묶음과 기존 파일이 함께 오른다
        put([f("d.pdf", b"4", sec_grade=4)], grade="공개", gseq=gseq)
        assert s.get(SyAttachGroup, gseq).sec_grade == code("1508", "통제기술")
        assert {x.sec_grade for x in s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == gseq))} == {code("1508", "통제기술")}


def test_put_origin_is_the_higher_one(db):  # 6.6 data_origin: 낮출 수 없다
    with db() as s:
        gseq, _ = put([f()], origin="발주처 제공")
        put([f("b.pdf", b"2")], origin="자사", gseq=gseq)
        assert s.get(SyAttachGroup, gseq).data_origin == code("1509", "발주처 제공")
        assert s.get(SyAttachFile, (gseq, 2)).data_origin == code("1509", "발주처 제공")


def test_put_same_hash_warns(db):  # 7.11 attach_put: 같은 해시를 같은 묶음에 다시 올리면 경고
    with db() as s:
        res = put([f("a.pdf", b"same")])
        assert res.warnings == []
        gseq, _ = res
        res2 = put([f("b.pdf", b"same"), f("c.pdf", b"other")], gseq=gseq)
        assert len(res2.warnings) == 1 and "'b.pdf'" in res2.warnings[0]
        assert res2 == (gseq, [2, 3])
        assert put([f("a.pdf", b"same")]).warnings == []  # 다른 묶음이면 경고 없음


# ---------------------------------------------------------------- 7.11 등급·보존·삭제·목록


def test_raise_grade_only_up(db):  # 7.11 등급: attach_raise_grade로 올리기만
    with db() as s:
        gseq, _ = put([f(), f("b.pdf", b"2")], grade="사내")
        core.attach_raise_grade(gseq, "대외비")
        assert s.get(SyAttachGroup, gseq).sec_grade == code("1508", "대외비")
        assert {x.sec_grade for x in s.scalars(select(SyAttachFile))} == {code("1508", "대외비")}
        core.attach_raise_grade(gseq, 3)  # 같은 등급은 그대로
        with pytest.raises(Invalid, match="낮출 수 없습니다"):
            core.attach_raise_grade(gseq, "사내")
        with pytest.raises(NotFound):
            core.attach_raise_grade(999, "사내")


def test_retain_only_extend(db):  # 7.11 보존: attach_retain(until, reason)은 늘리기만
    with db() as s:
        gseq, _ = put([f()])
        g = s.get(SyAttachGroup, gseq)
        old = g.retain_until
        core.attach_retain(gseq, old + timedelta(days=30), "소송 보존")
        assert g.retain_until == old + timedelta(days=30) and g.retain_reason == "소송 보존"
        with pytest.raises(Invalid, match="줄일 수 없습니다"):
            core.attach_retain(gseq, old, "되돌림")
        with pytest.raises(Invalid, match="이유"):
            core.attach_retain(gseq, old + timedelta(days=60), " ")
        core.attach_retain(gseq, (old + timedelta(days=60)).isoformat(), "또 늘림")  # 날짜 글도 받는다
        assert g.retain_until == old + timedelta(days=60)


def test_retain_years_follows_env(db):  # 7.11 보존: retain_until = 만든 날 + att.retain_years
    with db() as s:
        env_set("att.retain_years", "3")
        gseq, _ = put([f()])
        assert s.get(SyAttachGroup, gseq).retain_until.year == clock.today().year + 3


def test_delete_marks_only_and_list_hides(db, app):  # 7.11 삭제: 삭제 표시만(실제 파일은 PURGE가 지운다), 목록에서 빠진다
    with db() as s:
        gseq, _ = put([f(), f("b.pdf", b"2")])
        core.attach_delete(gseq, 1, "잘못 올림")
        fl = s.get(SyAttachFile, (gseq, 1))
        assert fl.is_deleted and fl.delete_reason == "잘못 올림" and fl.deleted_at is not None
        assert (Path(app.state.settings.attach_dir) / fl.storage_key).is_file()  # 파일은 그대로
        assert [r["serl"] for r in core.attach_list(gseq)] == [2]
        core.attach_delete(gseq, 1, "again")  # 두 번째는 무시
        assert fl.delete_reason == "잘못 올림"
        with pytest.raises(NotFound):
            core.attach_get(gseq, 1, 1)
        with pytest.raises(NotFound):
            core.attach_delete(gseq, 9, "x")
        assert core.attach_list(None) == [] and core.attach_list(12345) == []


def test_list_rows_have_status_and_hide_storage(db):  # 9.1 attach_list: 가져오기 상태 포함, 저장소 키는 내지 않는다
    with db():
        gseq, _ = put([f("a.pdf", b"x")])
        row = core.attach_list(gseq)[0]
        assert row["file_name"] == "a.pdf" and row["sec_grade_name"] == "사내" and row["src_kind_name"] == "업로드"
        assert "fetch_status" in row and "storage_key" not in row and "erp_file_ref" not in row


def test_copy_new_keys_same_grade(db, app):  # 7.11 attach_copy: 삭제 안 된 파일만, 새 키로 복사, 등급 그대로
    with db() as s:
        gseq, _ = put([f("a.pdf", b"AAA"), f("b.pdf", b"BBB")], grade="대외비", origin="발주처 제공")
        core.attach_delete(gseq, 2, "x")
        new = core.attach_copy(gseq, "03", "ap_doc", 8)
        assert new != gseq
        g2 = s.get(SyAttachGroup, new)
        assert (g2.sec_grade, g2.data_origin, g2.src_seq) == (code("1508", "대외비"), code("1509", "발주처 제공"), 8)
        rows = core.attach_list(new)
        assert [r["file_name"] for r in rows] == ["a.pdf"]
        old_f, new_f = s.get(SyAttachFile, (gseq, 1)), s.get(SyAttachFile, (new, 1))
        assert new_f.storage_key != old_f.storage_key and new_f.file_hash == old_f.file_hash
        d = Path(app.state.settings.attach_dir)
        assert (d / new_f.storage_key).read_bytes() == b"AAA"
        core.attach_delete(gseq, 1, "원본 지움")  # 원본이 지워져도 복사본은 산다
        assert (d / new_f.storage_key).read_bytes() == b"AAA"


# ---------------------------------------------------------------- 7.11 attach_get


@pytest.fixture()
def viewer(make_user):
    return make_user("viewer1", name="김열람", emp_no="E100")


def get(gseq, user, ctx="GW20261118-000007", serl=1):
    return core.attach_get(gseq, serl, user.user_seq, ctx)


def test_get_download_below_block_grade(db, viewer):  # 7.11 attach_get: 등급 < 대외비면 내려받기, 열람 기록
    with db() as s:
        gseq, _ = put([f("a.pdf", b"DATA")], grade="사내")
        r = get(gseq, viewer, {"ref": "GW20261118-000007", "client_ip": "10.1.2.3"})
        assert r["mode"] == "내려받기" and r["url"] is None and r["reason"] is None and r["file_name"] == "a.pdf"
        assert r.read() == b"DATA"
        (v,) = view_rows(s, gseq)
        assert v.result == code("1513", "내려받기") and v.user_seq == viewer.user_seq and v.ctx_ref == "GW20261118-000007"
        assert v.client_ip == "10.1.2.3" and v.sec_grade == code("1508", "사내") and v.deny_reason is None


def test_get_confidential_pdf_is_view_only_with_watermark(db, viewer):  # 7.11 attach_get: 대외비 이상은 화면 보기(쪽 이미지+워터마크)
    from PIL import Image

    with db() as s:
        gseq, _ = put([f("a.pdf", real_pdf(2))], grade="대외비")
        r = get(gseq, viewer)
        assert r["mode"] == "화면보기" and r["page_count"] == 2 and r["page"] == 1 and r["content_type"] == "image/png"
        assert r["url"] is None
        wm = r["watermark"]
        assert wm.endswith(clock.now().strftime("%Y-%m-%d %H:%M")) and "E100 김열람" in wm
        assert s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == gseq)).one().file_hash  # 원본은 그대로
        img = Image.open(io.BytesIO(r.read()))  # 쪽 이미지(PNG)이지 원본 PDF가 아니다
        assert img.format == "PNG" and img.size[0] >= 300
        blank = Image.new("RGB", img.size, "white")
        assert img.convert("RGB").tobytes() != blank.tobytes()  # 워터마크가 그려졌다
        assert [v.result for v in view_rows(s, gseq)] == [code("1513", "화면보기")]


def test_get_view_page_two_and_out_of_range(db, viewer):  # 7.11 attach_get: 쪽 넘기기. 쪽마다 기록을 쌓지 않는다
    with db() as s:
        gseq, _ = put([f("a.pdf", real_pdf(2))], grade="대외비")
        get(gseq, viewer, {"ref": "D1", "page": 1})
        r2 = get(gseq, viewer, {"ref": "D1", "page": 2})
        assert r2["page"] == 2 and r2.read()[:4] == b"\x89PNG"
        assert len(view_rows(s, gseq)) == 1  # 같은 사람·파일·문서의 쪽 넘김은 한 번만
        get(gseq, viewer, {"ref": "D2", "page": 2})  # 다른 문서에서 바로 2쪽을 열어도 한 번은 남는다
        assert len(view_rows(s, gseq)) == 2
        with pytest.raises(Invalid, match="쪽이 없습니다"):
            get(gseq, viewer, {"ref": "D1", "page": 3})


def test_get_confidential_image_view(db, viewer):  # 7.11 attach_get: 이미지도 화면 보기
    with db():
        gseq, _ = put([f("scan.png", png())], grade="대외비")
        r = get(gseq, viewer)
        assert r["mode"] == "화면보기" and r["page_count"] == 1 and r.read()[:4] == b"\x89PNG"


def test_get_confidential_other_format_denied(db, viewer):  # 7.11 attach_get: 다른 형식은 거부 + 기록
    with db() as s:
        gseq, _ = put([f("a.xlsx", b"PK")], grade="대외비")
        r = get(gseq, viewer)
        assert r["mode"] == "거부" and r["reason"] == "대외비 이상 파일은 내려받을 수 없습니다"
        with pytest.raises(Forbidden):
            r.read()
        (v,) = view_rows(s, gseq)
        assert v.result == code("1513", "거부") and v.deny_reason == r["reason"]


def test_get_broken_pdf_denied(db, viewer):  # 7.11: 화면 보기를 그리지 못하면 내려받기로 돌리지 않고 거부
    with db() as s:
        gseq, _ = put([f("a.pdf", b"not really a pdf")], grade="대외비")
        r = get(gseq, viewer)
        assert r["mode"] == "거부" and "화면 보기를 준비하지 못했습니다" in r["reason"]
        assert [v.result for v in view_rows(s, gseq)] == [code("1513", "거부")]


def test_block_grade_is_configurable(db, viewer):  # 3.4 att.block_download_grade
    with db():
        gseq, _ = put([f("a.pdf", real_pdf(1))], grade="사내")
        assert get(gseq, viewer)["mode"] == "내려받기"
        env_set("att.block_download_grade", code("1508", "사내"))
        assert get(gseq, viewer)["mode"] == "화면보기"


def _clear(s, emp_no, **kw):
    from gw.modules.og.models import OgEmp

    e = s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).one()
    today = clock.today()
    s.add(SyGradeClearance(emp_seq=e.emp_seq, sec_grade=code("1508", "통제기술", session=s),
                           valid_from=today - timedelta(days=5), valid_to=today + timedelta(days=100), reason="시험",
                           granted_by=1, granted_at=clock.now(), **kw))
    s.flush()


def test_get_controlled_grade_needs_clearance(db, viewer, make_user):  # 7.11·7.2 attach_get: 통제기술은 grade_cleared도 본다
    other = make_user("viewer2", name="이자격", emp_no="E200")
    with db() as s:
        gseq, _ = put([f("a.pdf", real_pdf(1))], grade="통제기술")
        r = get(gseq, viewer)
        assert r["mode"] == "거부" and "등급 자격 없음" in r["reason"]
        _clear(s, "E200")
        ok = get(gseq, other)
        assert ok["mode"] == "화면보기"  # 통제기술도 자격이 있으면 대외비 이상 규칙대로 화면 보기만
        assert [v.result for v in view_rows(s, gseq)] == [code("1513", "거부"), code("1513", "화면보기")]
        # 회수되면 바로 막힌다(캐시하지 않는다)
        c = s.scalars(select(SyGradeClearance).where(SyGradeClearance.emp_seq == other.emp_seq)).one()
        c.revoked_at, c.revoked_by, c.revoke_reason = clock.now(), 1, "회수"
        s.flush()
        assert get(gseq, other)["mode"] == "거부"


def test_get_controlled_without_employee_denied(db):  # 7.2: 사원이 아닌 계정(emp 없음)은 통제기술을 못 본다
    with db() as s:
        from gw.modules.sy.models import SyUser

        admin_seq = s.scalars(select(SyUser.user_seq).where(SyUser.user_id == "gwadmin")).one()
        gseq, _ = put([f("a.pdf", real_pdf(1))], grade="통제기술")
        r = core.attach_get(gseq, 1, admin_seq, "X")  # 설치 관리자(is_super)도 판정을 건너뛰지 못한다
        assert r["mode"] == "거부"


def test_get_pending_erp_copy_denied(db, viewer):  # 7.11: 아직 받지 못한 ERP 사본은 거부(받는 중)
    with db() as s:
        gseq = core.attach_import_erp([{"file_name": "a.pdf", "size": 3, "hash": "a" * 64, "url": "/if/v1/erp/files/1-1"}],
                                      "사내", "자사", "04", "ex_draft", 1)
        r = get(gseq, viewer)
        assert r["mode"] == "거부" and "받는 중" in r["reason"]


def test_response_helper_no_store(db, viewer):  # 7.11: 응답은 Cache-Control: no-store, 원본 주소는 주지 않는다
    with db():
        g1, _ = put([f("견적 서.pdf", b"DATA")], grade="사내")
        resp = core.attach_response(get(g1, viewer))
        assert resp.body == b"DATA" and resp.headers["cache-control"] == "no-store"
        assert "filename*=UTF-8''" in resp.headers["content-disposition"] and "attachment" in resp.headers["content-disposition"]
        g2, _ = put([f("a.pdf", real_pdf(1))], grade="대외비")
        resp = core.attach_response(get(g2, viewer))
        assert resp.media_type == "image/png" and resp.headers["cache-control"] == "no-store"
        assert resp.headers["x-page-count"] == "1" and resp.headers["content-disposition"] == "inline"
        g3, _ = put([f("a.xlsx", b"PK")], grade="대외비")
        with pytest.raises(Forbidden):
            core.attach_response(get(g3, viewer))


# ---------------------------------------------------------------- 7.11 attach_bytes, attach_view_list


def test_bytes_logs_output_synthesis(db, viewer):  # 7.11 attach_bytes: 바이트 + 열람 기록 결과 `출력합성`
    with db() as s:
        gseq, _ = put([f("seal.png", b"SEAL")], grade="통제기술", origin="자사")
        data = core.attach_bytes(gseq, 1, "직인", "GW20261118-000007")
        assert data == b"SEAL"
        (v,) = view_rows(s, gseq)
        assert v.result == code("1513", "출력합성") and v.ctx_ref == "GW20261118-000007" and v.deny_reason == "용도: 직인"
        assert v.user_seq == core.system_user("SYSTEM")  # 사람 요청이 없으면 시스템 계정
        with pytest.raises(NotFound):
            core.attach_bytes(gseq, 5, "직인", None)
        core.attach_delete(gseq, 1, "x")
        with pytest.raises(NotFound):
            core.attach_bytes(gseq, 1, "직인", None)


def test_bytes_pending_copy_conflict(db):  # 7.11: 받지 못한 사본의 바이트는 없다
    with db():
        gseq = core.attach_import_erp([{"file_name": "a.pdf", "size": 3, "hash": "a" * 64, "url": "/if/v1/erp/files/1-1"}],
                                      "사내", "자사", "04", "ex_draft", 1)
        with pytest.raises(Conflict):
            core.attach_bytes(gseq, 1, "직인", None)


def test_view_list(db, viewer, make_user):  # 9.1 attach_view_list: [{viewed_at, emp_no, name, file_name, result}]
    with db() as s:
        gseq, _ = put([f("a.pdf", b"1"), f("b.xlsx", b"2")], grade="대외비")
        core.attach_get(gseq, 2, viewer.user_seq, "D1")
        core.attach_bytes(gseq, 1, "직인", "D1")
        rows = core.attach_view_list(gseq)
        assert [(r["emp_no"], r["name"], r["file_name"], r["result"]) for r in rows[:1]] == [("E100", "김열람", "b.xlsx", "거부")]
        assert [(r["file_name"], r["result"]) for r in rows[1:]] == [("a.pdf", "출력합성")]
        assert set(rows[0]) >= {"viewed_at", "emp_no", "name", "file_name", "result"}
        assert len(core.attach_view_list(gseq, serl=2)) == 1 and core.attach_view_list(9999) == []
