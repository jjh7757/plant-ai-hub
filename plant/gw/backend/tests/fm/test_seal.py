"""02 7.10 직인: `seal_can_use` 표, `seal_stamp`(완료 문서·사유·사용번호·합성·기록), 이미지 교체, 사용 허용·회수, 막는 것, `FM-SEAL-USE` 요약."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from gw.modules.al import hooks
from gw.modules.fm.models import FmForm, FmSeal, FmSealGrant, FmSealUseLog
from gw.modules.fm.seal_image import caption_text, sample_seal_png
from gw.modules.fm.services import (
    form_save, seal_can_use, seal_grant_add, seal_grant_revoke, seal_grant_update, seal_replace_image, seal_save, seal_set_forms,
    seal_set_use, seal_stage_image, seal_stamp,
)
from gw.modules.nt import services as nt
from gw.modules.nt.models import NtItem, NtRule
from gw.modules.og.models import OgEmp
from gw.modules.og.services import user_of_emp
from gw.modules.sy.attach_services import attach_list
from gw.modules.sy.models import SyAttachGroup, SyAttachViewLog
from gw.modules.sy.services import env_set

from tests.fm.seal_helpers import AUDIT, JO, JUNG, KIM, LIM, allow_emp, allow_group, blank_pdf, mk_form, mk_seal, png, strong, weak

D = date


def uid(s, emp_no):
    return user_of_emp(emp_no, session=s)


@pytest.fixture()
def docs():
    """03을 흉내 낸다: `ap_doc_brief`가 문서 요약을 돌려준다."""
    saved = dict(hooks.AP_HOOKS)
    briefs: dict[str, dict] = {}
    hooks.register_ap_hook("ap_doc_brief", lambda doc_id: briefs.get(doc_id))
    yield briefs
    hooks.AP_HOOKS.clear()
    hooks.AP_HOOKS.update(saved)


def done(briefs, doc_id, form_seq, status="완료", doc_no="GDR-2027-0001"):
    briefs[doc_id] = {"doc_id": doc_id, "doc_no": doc_no, "form_seq": form_seq, "title": "시험", "status": status,
                      "completed_at": datetime(2027, 1, 15) if status == "완료" else None, "sec_grade": "사내"}


def red_pixels(pdf: bytes, page: int, box: tuple[int, int, int, int]) -> int:
    """PDF 한 쪽을 그려 `box`(왼쪽·위·오른쪽·아래, 픽셀) 안의 붉은 점 수를 센다(1포인트 = 1픽셀)."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    try:
        img = doc[page].render(scale=1).to_pil().convert("RGB").crop(box)
    finally:
        doc.close()
    raw = img.tobytes()
    return sum(1 for i in range(0, len(raw), 3) if raw[i] > 150 and raw[i + 1] < 90 and raw[i + 2] < 90)


def setup_stamp(s, *, grant=True, status="완료", briefs=None, cd="TSEAL", form_cd="TFORM", **seal_over):
    seal = mk_seal(s, cd, **seal_over)
    if grant:
        allow_group(s, seal)
    fseq = mk_form(s, form_cd, seal)
    if briefs is not None:
        done(briefs, "DOC-1", fseq, status)
    return seal, fseq


def seal_change_items(s):
    return s.scalars(select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == "FM-SEAL-CHANGE")).all()


# ---------------------------------------------------------------- seal_can_use (7.10 첫 줄)

def test_710_can_use_true_for_group_member(db):  # 7.10 seal_can_use: 직인이 있고 사용·유효, 허용 대상(권한그룹 구성원), 로그인 가능 → 참
    with db() as s:
        seal, fseq = setup_stamp(s)
        assert seal_can_use(fseq, uid(s, LIM), session=s) is True
        assert seal_can_use(fseq, uid(s, KIM), session=s) is False  # 허용 대상 아님


def test_710_can_use_each_condition(db):  # 7.10 seal_can_use: 조건 하나라도 어긋나면 거짓
    with db() as s:
        seal, fseq = setup_stamp(s)
        plain = mk_form(s, "TPLAIN", None)
        assert seal_can_use(plain, uid(s, LIM), session=s) is False  # 양식에 직인 없음
        assert seal_can_use(999999, uid(s, LIM), session=s) is False  # 없는 양식
        with clock.freeze(datetime(2025, 1, 1)):
            assert seal_can_use(fseq, uid(s, LIM), session=s) is False  # 유효 시작일(2026-02-02) 전
        seal.valid_to = D(2026, 12, 31)
        s.flush()
        with clock.freeze(datetime(2027, 1, 5)):
            assert seal_can_use(fseq, uid(s, LIM), session=s) is False  # 유효 종료일 지남
        seal.valid_to = None
        seal.use_yn = False
        s.flush()
        assert seal_can_use(fseq, uid(s, LIM), session=s) is False  # 사용 중지
        seal.use_yn = True
        s.flush()
        assert seal_can_use(fseq, uid(s, LIM), session=s) is True
        e = s.scalars(select(OgEmp).where(OgEmp.emp_no == LIM)).one()
        e.work_status = code("2003", "퇴직", session=s)
        s.flush()
        assert seal_can_use(fseq, uid(s, LIM), session=s) is False  # 계정이 로그인 불가(퇴직)


def test_710_can_use_emp_grant_expiry_and_revoke(db):  # 7.10: 사원 허용은 사번이 같을 때만, 유효 종료일이 지나거나 회수하면 거짓
    with db() as s:
        seal, fseq = setup_stamp(s, grant=False)
        g = allow_emp(s, seal, KIM, valid_to=D(2027, 1, 20))
        with clock.freeze(datetime(2027, 1, 15, 10)):
            assert seal_can_use(fseq, uid(s, KIM), session=s) is True and seal_can_use(fseq, uid(s, JO), session=s) is False
        with clock.freeze(datetime(2027, 1, 21, 10)):
            assert seal_can_use(fseq, uid(s, KIM), session=s) is False  # 유효 종료일 지남
        g.valid_to = None
        s.flush()
        assert seal_can_use(fseq, uid(s, KIM), session=s) is True
        seal_grant_revoke(g.grant_seq, "시험", user=uid(s, LIM), session=s)
        assert seal_can_use(fseq, uid(s, KIM), session=s) is False


# ---------------------------------------------------------------- seal_stamp (7.10 둘째 줄)

def test_710_stamp_ok_number_log_and_pdf(db, docs):  # 7.10 seal_stamp: 사용번호 채번, 이미지를 PDF에 합성, 기록(출력물 해시)
    pdf = blank_pdf(2)
    with db() as s:
        seal, fseq = setup_stamp(s, briefs=docs)
        before = red_pixels(pdf, 1, (400, 700, 595, 842))
        with clock.freeze(datetime(2027, 1, 15, 10, 30)):
            r = seal_stamp("DOC-1", "GDR-2027-0001", fseq, uid(s, LIM), pdf, "대외 제출", "10.0.0.7", session=s)
        assert r["ok"] is True and r["use_no"] == "SEAL-2027-0001" and r["pdf"].startswith(b"%PDF") and r["pdf"] != pdf
        assert before == 0 and red_pixels(r["pdf"], 1, (400, 700, 595, 842)) > 100  # 마지막 쪽 오른쪽 아래에 붉은 직인
        assert red_pixels(r["pdf"], 0, (0, 0, 595, 842)) == 0  # 문서끝: 첫 쪽은 그대로
        [log] = s.scalars(select(FmSealUseLog)).all()
        assert (log.use_no, code_name(log.result, session=s), log.doc_id, log.doc_no, log.form_seq, log.user_seq, log.reason, log.client_ip) == (
            "SEAL-2027-0001", "출력", "DOC-1", "GDR-2027-0001", fseq, uid(s, LIM), "대외 제출", "10.0.0.7")
        assert log.output_hash == hashlib.sha256(r["pdf"]).hexdigest() and log.image_hash == seal.image_hash and log.deny_reason is None
        assert log.used_at == datetime(2027, 1, 15, 10, 30)
        # 다시 뽑아도 매번 새 사용번호
        with clock.freeze(datetime(2027, 1, 15, 10, 31)):
            r2 = seal_stamp("DOC-1", "GDR-2027-0001", fseq, uid(s, LIM), pdf, "또 제출", "10.0.0.7", session=s)
        assert r2["use_no"] == "SEAL-2027-0002" and len(s.scalars(select(FmSealUseLog)).all()) == 2


def test_710_stamp_caption_is_on_the_page(db, docs):  # 7.10: 직인 옆에 "직인사용번호 … · 출력 … · 사번" 글줄이 찍힌다
    assert caption_text("SEAL-2027-0001", datetime(2027, 1, 15, 10, 30), LIM) == "직인사용번호 SEAL-2027-0001 · 출력 2027-01-15 10:30 · 090011"
    pdf = blank_pdf(1)
    with db() as s:
        _, fseq = setup_stamp(s, briefs=docs)
        r = seal_stamp("DOC-1", None, fseq, uid(s, LIM), pdf, "x", "1.1.1.1", session=s)
        import pypdfium2 as pdfium

        img = pdfium.PdfDocument(r["pdf"])[0].render(scale=1).to_pil().convert("L")
        dark = sum(1 for p in img.crop((300, 780, 560, 810)).tobytes() if p < 120)  # 직인(24mm ≈ 68pt) 아래의 글줄
        assert dark > 30


def test_710_stamp_position_beside_approval_box(db, docs):  # 5.2 찍는 자리 `결재란옆`: 첫 쪽 오른쪽 위
    pdf = blank_pdf(2)
    with db() as s:
        _, fseq = setup_stamp(s, briefs=docs, position="결재란옆")
        r = seal_stamp("DOC-1", None, fseq, uid(s, LIM), pdf, "x", "1.1.1.1", session=s)
        assert red_pixels(r["pdf"], 0, (300, 0, 595, 200)) > 100 and red_pixels(r["pdf"], 1, (0, 0, 595, 842)) == 0


@pytest.mark.parametrize("status", ["진행", "반려", "회수"])
def test_710_stamp_denies_not_completed(db, docs, status):  # 7.10 막는 것: 진행·반려·회수 문서는 직인을 넣어 뽑을 수 없다(03이 넘긴 상태를 다시 확인)
    with db() as s:
        _, fseq = setup_stamp(s, briefs=docs, status=status)
        r = seal_stamp("DOC-1", None, fseq, uid(s, LIM), blank_pdf(1), "x", "1.1.1.1", session=s)
        assert r["ok"] is False and "완료" in r["reason"] and "pdf" not in r
        [log] = s.scalars(select(FmSealUseLog)).all()
        assert code_name(log.result, session=s) == "거부" and log.use_no is None and log.output_hash is None and "완료" in log.deny_reason


def test_710_stamp_denies_unknown_doc_and_wrong_form(db, docs):  # 7.10: 03이 모르는 문서, 문서의 양식이 다른 경우도 거부
    with db() as s:
        seal, fseq = setup_stamp(s, briefs=docs)
        assert seal_stamp("NOPE", None, fseq, uid(s, LIM), blank_pdf(1), "x", "1.1.1.1", session=s)["ok"] is False
        done(docs, "DOC-2", fseq + 999)
        r = seal_stamp("DOC-2", None, fseq, uid(s, LIM), blank_pdf(1), "x", "1.1.1.1", session=s)
        assert r["ok"] is False and "양식" in r["reason"]


def test_710_stamp_denies_not_allowed_and_logs(db, docs):  # 7.10 ①: 허용 대상이 아니면 거부, 거부도 기록("허용 대상 아님")
    with db() as s:
        _, fseq = setup_stamp(s, briefs=docs)
        r = seal_stamp("DOC-1", None, fseq, uid(s, KIM), blank_pdf(1), "x", "9.9.9.9", session=s)
        assert r["ok"] is False and "허용 대상" in r["reason"]
        [log] = s.scalars(select(FmSealUseLog)).all()
        assert (code_name(log.result, session=s), log.user_seq, log.client_ip, log.use_no) == ("거부", uid(s, KIM), "9.9.9.9", None)


def test_710_stamp_reason_required_env(db, docs):  # 7.10 ③: 사유(fm.seal_reason_required)가 켜져 있으면 비운 사유를 거부, 끄면 통과
    with db() as s:
        _, fseq = setup_stamp(s, briefs=docs)
        r = seal_stamp("DOC-1", None, fseq, uid(s, LIM), blank_pdf(1), "  ", "1.1.1.1", session=s)
        assert r["ok"] is False and "사유" in r["reason"]
        env_set("fm.seal_reason_required", "0", session=s)
        assert seal_stamp("DOC-1", None, fseq, uid(s, LIM), blank_pdf(1), "", "1.1.1.1", session=s)["ok"] is True


def test_710_stamp_form_without_seal_has_nothing_to_log(db, docs):  # 직인이 걸리지 않은 양식은 기록할 직인이 없어 기록 없이 거부
    with db() as s:
        plain = mk_form(s, "TPLAIN", None)
        done(docs, "DOC-1", plain)
        r = seal_stamp("DOC-1", None, plain, uid(s, LIM), blank_pdf(1), "x", "1.1.1.1", session=s)
        assert r["ok"] is False and "직인이 없습니다" in r["reason"] and s.scalars(select(FmSealUseLog)).first() is None


def test_710_stamp_bad_pdf_is_denied(db, docs):  # PDF가 아니면 거부(기록은 거부 한 줄)
    with db() as s:
        _, fseq = setup_stamp(s, briefs=docs)
        r = seal_stamp("DOC-1", None, fseq, uid(s, LIM), b"not a pdf", "x", "1.1.1.1", session=s)
        assert r["ok"] is False and "PDF" in r["reason"]
        assert [code_name(x.result, session=s) for x in s.scalars(select(FmSealUseLog))] == ["거부"]


def test_710_stamp_missing_image_file_is_denied(db, docs, app):  # 이미지 파일을 읽지 못하면(저장소 문제) 거부하고 기록
    with db() as s:
        _, fseq = setup_stamp(s, briefs=docs)
    shutil.rmtree(Path(app.state.settings.attach_dir))
    with db() as s:
        r = seal_stamp("DOC-1", None, fseq, uid(s, LIM), blank_pdf(1), "x", "1.1.1.1", session=s)
        assert r["ok"] is False and "이미지" in r["reason"]


def test_710_image_read_is_logged_as_output_synthesis(db, docs):  # 01 7.11 `attach_bytes`: 열람 기록에 결과 `출력합성`·용도 직인이 남는다
    with db() as s:
        seal, fseq = setup_stamp(s, briefs=docs)
        s.query(SyAttachViewLog).delete()
        seal_stamp("DOC-1", None, fseq, uid(s, LIM), blank_pdf(1), "x", "1.1.1.1", session=s)
        [v] = s.scalars(select(SyAttachViewLog)).all()
        assert code_name(v.result, session=s) == "출력합성" and "직인" in (v.deny_reason or "") and v.attach_group_seq == seal.attach_group_seq


def test_710_no_route_serves_the_seal_image(app):  # 7.10·01 7.11: 이미지를 내려받거나 화면으로 볼 주소가 없다(올리기만)
    paths = app.openapi()["paths"]
    seal_routes = [(m.upper(), p) for p, ops in paths.items() if "/seals" in p for m in ops]
    assert seal_routes, "직인 이미지 올리기 주소가 있어야 한다"
    assert all(m == "POST" and p.endswith("/image") for m, p in seal_routes)
    assert not [p for p in paths if "attach" in p and "seal" in p]


# ---------------------------------------------------------------- 저장·이미지 교체·사용 중지 (7.10 이미지 교체, 5.2 규칙 ②)

def test_710_replace_image_keeps_old_and_notifies(db):  # 7.10 이미지 교체: 같은 묶음에 새 파일, image_serl·image_hash 변경, 옛 파일 유지, FM-SEAL-CHANGE
    with db() as s:
        seal = mk_seal(s)
        old_hash, old_serl, group = seal.image_hash, seal.image_serl, seal.attach_group_seq
        new = sample_seal_png(text="변경", size=200)
        seal_replace_image(seal.seal_seq, "new.png", new, "인영 교체", user=uid(s, LIM), session=s)
        assert seal.image_serl == old_serl + 1 and seal.image_hash == hashlib.sha256(new).hexdigest() != old_hash
        assert [r["serl"] for r in attach_list(group, session=s)] == [old_serl, old_serl + 1]  # 옛 이미지는 같은 묶음에 남는다
        assert code_name(s.get(SyAttachGroup, group).sec_grade, session=s) == "대외비"
        items = seal_change_items(s)
        assert {code_name(i.role_cd, session=s) for i in items} == {"결재관리자", "보안감사"}
        assert any("이미지 바꿈" in i.card_json and "인영 교체" in i.card_json for i in items)
        with pytest.raises(Invalid):
            seal_replace_image(seal.seal_seq, "same.png", new, "같은 파일", user=uid(s, LIM), session=s)  # 지금 이미지와 같음
        with pytest.raises(Invalid):
            seal_replace_image(seal.seal_seq, "x.png", png(), "  ", user=uid(s, LIM), session=s)  # 사유 필수


def test_710_old_use_log_keeps_old_image_hash(db, docs):  # 7.10: 교체 뒤에도 옛 사용 기록의 이미지 해시는 그때 찍은 이미지를 가리킨다
    with db() as s:
        seal, fseq = setup_stamp(s, briefs=docs)
        h1 = seal.image_hash
        seal_stamp("DOC-1", None, fseq, uid(s, LIM), blank_pdf(1), "x", "1.1.1.1", session=s)
        seal_replace_image(seal.seal_seq, "n.png", sample_seal_png(text="신", size=140), "교체", user=uid(s, LIM), session=s)
        seal_stamp("DOC-1", None, fseq, uid(s, LIM), blank_pdf(1), "x", "1.1.1.1", session=s)
        logs = s.scalars(select(FmSealUseLog).order_by(FmSealUseLog.use_seq)).all()
        assert [x.image_hash for x in logs] == [h1, seal.image_hash] and h1 != seal.image_hash


def test_52_image_rules_png_transparent_2mb(db):  # 5.2 [이미지 바꾸기] 창: PNG, 투명 배경, 2MB 이하
    from PIL import Image

    def enc(mode, fmt="PNG", size=(100, 100)):
        b = io.BytesIO()
        Image.new(mode, size, (255, 255, 255, 255) if mode == "RGBA" else "white").save(b, format=fmt)
        return b.getvalue()

    with db() as s:
        me = uid(s, LIM)
        with pytest.raises(Invalid):
            seal_stage_image("a.png", enc("RGB"), user=me, session=s)  # 불투명
        with pytest.raises(Invalid):
            seal_stage_image("a.png", enc("RGB", "JPEG"), user=me, session=s)  # PNG 아님
        with pytest.raises(Invalid):
            seal_stage_image("a.jpg", png(), user=me, session=s)  # 확장자
        with pytest.raises(Invalid):
            seal_stage_image("a.png", b"", user=me, session=s)
        with pytest.raises(Invalid):
            seal_stage_image("a.png", b"x" * 100, user=me, session=s)  # 그림이 아님
        big = io.BytesIO()
        Image.frombytes("RGBA", (900, 900), os.urandom(900 * 900 * 4)).save(big, format="PNG")
        assert len(big.getvalue()) > 2 * 1024 * 1024
        with pytest.raises(Invalid):
            seal_stage_image("a.png", big.getvalue(), user=me, session=s)  # 2MB 초과
        assert seal_stage_image("ok.png", enc("RGBA"), user=me, session=s)["image_hash"]


def test_52_manage_needs_function_and_2fa(db):  # 5.2 규칙 ②: 이미지 바꾸기·허용 대상 바꾸기·사용 중지는 FM.SEAL.MANAGE + 2단계 인증 세션
    with db() as s:
        seal = mk_seal(s)
        for who in (uid(s, JUNG), weak(uid(s, LIM)), uid(s, AUDIT)):  # 일반 사용자, 2단계 인증 안 한 결재관리자, 보안감사
            with pytest.raises(Forbidden):
                seal_replace_image(seal.seal_seq, "n.png", sample_seal_png(text="x", size=130), "x", user=who, session=s)
            with pytest.raises(Forbidden):
                seal_set_use(seal.seal_seq, False, "x", user=who, session=s)
            with pytest.raises(Forbidden):
                seal_grant_add(seal.seal_seq, "사원", KIM, None, "x", user=who, session=s)
            with pytest.raises(Forbidden):
                seal_stage_image("n.png", png(), user=who, session=s)
        assert seal_set_use(seal.seal_seq, False, "사고", user=strong(uid(s, LIM)), session=s).use_yn is False


def test_710_set_use_notifies_and_blocks_stamp(db, docs):  # 7.10 사용 중지 → FM-SEAL-CHANGE, 이후 직인 불가, 다시 사용
    with db() as s:
        seal, fseq = setup_stamp(s, briefs=docs)
        seal_set_use(seal.seal_seq, False, "도난 의심", user=uid(s, LIM), session=s)
        assert seal_can_use(fseq, uid(s, LIM), session=s) is False
        r = seal_stamp("DOC-1", None, fseq, uid(s, LIM), blank_pdf(1), "x", "1.1.1.1", session=s)
        assert r["ok"] is False and "중지" in r["reason"]
        with pytest.raises(Conflict):
            seal_set_use(seal.seal_seq, False, "또", user=uid(s, LIM), session=s)
        seal_set_use(seal.seal_seq, True, "재개", user=uid(s, LIM), session=s)
        assert seal_can_use(fseq, uid(s, LIM), session=s) is True
        cards = [i.card_json for i in seal_change_items(s)]
        assert any("사용 중지" in c and "도난 의심" in c for c in cards) and any("다시 사용" in c for c in cards)


def test_52_seal_save_rules(db):  # 5.2 직인 저장 검사: 코드·이름·크기·자리·기간·관리 담당, 새 직인은 올려 둔 이미지가 있어야 한다
    with db() as s:
        me = uid(s, LIM)
        img = seal_stage_image("s.png", png(), user=me, session=s)
        base = dict(seal_cd="TS2", seal_name="시험", width_mm=20, height_mm=20, position="결재란옆", valid_from=D(2027, 1, 1),
                    custodian_emp_no=LIM, **img)
        for bad in ({"seal_cd": "bad code"}, {"seal_name": ""}, {"width_mm": 0}, {"width_mm": "abc"}, {"height_mm": 500},
                    {"position": "중앙"}, {"valid_to": D(2026, 1, 1)}, {"custodian_emp_no": "NOPE"}, {"valid_from": None},
                    {"attach_group_seq": None}, {"image_serl": 99}, {"attach_group_seq": 99999}):
            with pytest.raises(Invalid):
                seal_save({**base, **bad}, user=me, session=s)
        seal = seal_save(base, user=me, session=s)
        assert seal.width_mm == 20 and seal.image_hash == img["image_hash"] and seal.use_yn is True
        with pytest.raises(Conflict):
            seal_save({**base}, user=me, session=s)  # 코드 중복
        with pytest.raises(Conflict):
            seal_save({**base, "seal_cd": "TS3"}, user=me, session=s)  # 다른 직인이 쓰는 이미지 묶음
        with pytest.raises(Conflict):
            seal_save({"seal_cd": "TS9"}, user=me, seal_seq=seal.seal_seq, session=s)  # 코드는 저장 뒤 바꿀 수 없다
        seal_save({"seal_name": "새 이름", "remark": "메모"}, user=me, seal_seq=seal.seal_seq, session=s)
        assert (seal.seal_name, seal.remark, seal.image_hash) == ("새 이름", "메모", img["image_hash"])  # 이미지는 바뀌지 않는다
        with pytest.raises(NotFound):
            seal_save({}, user=me, seal_seq=424242, session=s)


# ---------------------------------------------------------------- 사용 허용 (5.2 [사용 허용])

def test_52_grant_rules(db):  # 5.2 [사용 허용]: 구분·대상·사유 필수, 중복 불가, 회수(회수자·일시·사유)
    with db() as s:
        me = uid(s, LIM)
        seal = mk_seal(s)
        g = seal_grant_add(seal.seal_seq, "사원", KIM, D(2027, 6, 30), "정기 출력", user=me, session=s)
        assert (g.emp_no, g.group_cd, g.granted_by, code_name(g.grant_kind, session=s)) == (KIM, None, me, "사원")
        for args in (("사원", KIM, None, "중복"), ("권한그룹", "NOGROUP", None, "x"), ("사원", "NOEMP", None, "x"), ("사원", JUNG, None, " "),
                     ("사원", JUNG, D(2020, 1, 1), "과거"), ("기타", JUNG, None, "x")):
            with pytest.raises((Invalid, Conflict)):
                seal_grant_add(seal.seal_seq, *args, user=me, session=s)
        seal_grant_update(g.grant_seq, D(2027, 7, 31), "연장", user=me, session=s)
        assert g.valid_to == D(2027, 7, 31) and g.reason == "연장"
        with pytest.raises(Invalid):
            seal_grant_revoke(g.grant_seq, " ", user=me, session=s)
        seal_grant_revoke(g.grant_seq, "퇴사 예정", user=me, session=s)
        assert (g.revoked_by, g.revoke_reason) == (me, "퇴사 예정") and g.revoked_at is not None
        with pytest.raises(Conflict):
            seal_grant_revoke(g.grant_seq, "또", user=me, session=s)
        with pytest.raises(Conflict):
            seal_grant_update(g.grant_seq, None, "회수 뒤", user=me, session=s)
        seal_grant_add(seal.seal_seq, "사원", KIM, None, "다시 허용", user=me, session=s)  # 회수된 것과는 겹치지 않는다


def test_52_custodian_cannot_grant_self(db):  # 5.2 규칙 ③ / 8.4: 관리 담당은 자기 자신을 허용 대상(사원)으로 넣을 수 없다. 다른 결재관리자가 넣는다
    with db() as s:
        seal = mk_seal(s, custodian=LIM)
        with pytest.raises(Invalid) as e:
            seal_grant_add(seal.seal_seq, "사원", LIM, None, "내가 쓴다", user=uid(s, LIM), session=s)
        assert "자기 자신" in e.value.message
        seal_grant_add(seal.seal_seq, "사원", KIM, None, "다른 사람은 가능", user=uid(s, LIM), session=s)
        other = mk_seal(s, "TSEAL2", custodian=JUNG)  # 다른 사람이 관리 담당인 직인이면 임수빈이 자기를 넣을 수 있다
        assert seal_grant_add(other.seal_seq, "사원", LIM, None, "다른 담당", user=uid(s, LIM), session=s).emp_no == LIM


def test_52_grant_change_sends_seal_change_notice(db):  # 7.12 FM-SEAL-CHANGE: 허용 대상 바꿈도 보안감사·결재관리자에게(필수)
    with db() as s:
        seal = mk_seal(s)
        seal_grant_add(seal.seal_seq, "사원", KIM, None, "허용", user=uid(s, LIM), session=s)
        rows = seal_change_items(s)
        assert {code_name(i.role_cd, session=s) for i in rows} == {"결재관리자", "보안감사"}
        assert any("사용 허용 추가" in i.card_json for i in rows)


# ---------------------------------------------------------------- 연동 양식 막기, 찍는 양식

def test_710_erp_form_cannot_have_seal(db):  # 7.10 막는 것: 연동 양식에는 직인을 걸 수 없다(대외 출력은 ERP 출력물이 맡는다)
    with db() as s:
        seal = mk_seal(s)
        erp = s.scalars(select(FmForm).where(FmForm.form_cd == "ERP_SLIP")).one()
        with pytest.raises(Invalid):
            form_save({"seal_seq": seal.seal_seq}, user_seq=uid(s, LIM), form_seq=erp.form_seq, session=s)
        with pytest.raises(Invalid):
            seal_set_forms(seal.seal_seq, [erp.form_seq], user=uid(s, LIM), session=s)


def test_52_set_forms(db):  # 5.2 [찍는 양식]: 일반 양식을 고르고 풀 수 있다, 다른 직인이 걸린 양식은 먼저 풀어야 한다
    with db() as s:
        a, b = mk_seal(s, "TA"), mk_seal(s, "TB")
        f1, f2 = mk_form(s, "TF1", None), mk_form(s, "TF2", None)
        assert seal_set_forms(a.seal_seq, [f1, f2], user=uid(s, LIM), session=s) == 2
        assert s.get(FmForm, f1).seal_seq == a.seal_seq
        with pytest.raises(Conflict):
            seal_set_forms(b.seal_seq, [f1], user=uid(s, LIM), session=s)
        assert seal_set_forms(a.seal_seq, [f2], user=uid(s, LIM), session=s) == 1 and s.get(FmForm, f1).seal_seq is None
        assert seal_set_forms(b.seal_seq, [f1], user=uid(s, LIM), session=s) == 1
        with pytest.raises(Invalid):
            seal_set_forms(a.seal_seq, [999999], user=uid(s, LIM), session=s)


# ---------------------------------------------------------------- 3.8 seed

def test_38_seal_seed(db):  # 3.8 직인 seed: SEAL01(24×24mm, 문서끝, 관리 담당 임수빈, 2026-02-02~, 허용 권한그룹 APPRADMIN), 기안서에 걸림, 사용 기록 0건
    with db() as s:
        seal = s.scalars(select(FmSeal).where(FmSeal.seal_cd == "SEAL01")).one()
        assert (seal.seal_name, float(seal.width_mm), float(seal.height_mm), seal.position, seal.custodian_emp_no, seal.valid_from,
                seal.valid_to, seal.use_yn) == ("대표이사 직인(사용인감)", 24.0, 24.0, "문서끝", "090011", D(2026, 2, 2), None, True)
        assert len(seal.image_hash) == 64
        g = s.get(SyAttachGroup, seal.attach_group_seq)
        assert code_name(g.sec_grade, session=s) == "대외비" and (g.owner_doc, g.src_table) == ("02", "fm_seal")
        [grant] = s.scalars(select(FmSealGrant).where(FmSealGrant.seal_seq == seal.seal_seq)).all()
        assert (code_name(grant.grant_kind, session=s), grant.group_cd, grant.revoked_at) == ("권한그룹", "APPRADMIN", None)
        draft = s.scalars(select(FmForm).where(FmForm.form_cd == "GEN_DRAFT")).one()
        assert draft.seal_seq == seal.seal_seq
        assert all(f.seal_seq is None for f in s.scalars(select(FmForm).where(FmForm.form_cd != "GEN_DRAFT")))  # 연동·품의서에는 없음
        assert s.scalars(select(FmSealUseLog)).first() is None  # 7.13: 사용 기록 0건
        assert seal_can_use(draft.form_seq, uid(s, LIM), session=s) is True and seal_can_use(draft.form_seq, uid(s, KIM), session=s) is False


def test_38_sample_image_has_no_company_name():  # 3.8: 실제 회사 이름·인영 금지: 견본 글자만, 투명 배경
    from PIL import Image

    img = Image.open(io.BytesIO(sample_seal_png()))
    assert img.mode == "RGBA" and img.getchannel("A").getextrema()[0] == 0


# ---------------------------------------------------------------- FM-SEAL-USE (7.10 요약, 7.12)

def test_710_seal_use_daily_summary(db, docs):  # 7.10 요약 / 7.12 FM-SEAL-USE: 전날 직인 사용·거부 건을 결재관리자에게(일일)
    with db() as s:
        _, fseq = setup_stamp(s, briefs=docs)
        with clock.freeze(datetime(2027, 1, 15, 10, 0)):
            seal_stamp("DOC-1", "GDR-1", fseq, uid(s, LIM), blank_pdf(1), "출력", "1.1.1.1", session=s)
            seal_stamp("DOC-1", "GDR-1", fseq, uid(s, KIM), blank_pdf(1), "남의 것", "2.2.2.2", session=s)  # 거부
        with clock.freeze(datetime(2027, 1, 16, 8, 10)):
            assert nt.EXTRACTORS["FM-SEAL-USE"](D(2027, 1, 15)) == []  # 기준일 전날(14일)에는 기록이 없다
            rows = nt.EXTRACTORS["FM-SEAL-USE"](D(2027, 1, 16))
            assert len(rows) == 2 and all({r for _, r in x[0]} == {"결재관리자"} for x in rows)
            assert [x[2]["result"] for x in rows] == ["출력", "거부"] and rows[0][2]["use_no"] == "SEAL-2027-0001" and rows[1][2]["use_no"] == "-"
            assert rows[0][2]["doc_id"] == "DOC-1" and "임수빈" in rows[0][2]["user_label"] and rows[0][5] == "DOC:DOC-1"
            assert nt.run_extractors(s, D(2027, 1, 16))["errors"] == []

            def put():
                return s.scalars(select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == "FM-SEAL-USE")).all()

            assert len(put()) == 2 and all(code_name(i.role_cd, session=s) == "결재관리자" for i in put())
            nt.run_extractors(s, D(2027, 1, 16))  # 같은 날 다시 돌려도 중복이 없다
            assert len(put()) == 2
