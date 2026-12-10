"""직인 시험 도우미: 견본 PNG·빈 PDF·시험용 직인과 양식. 3.8절 seed의 직인 파일은 첫 시험의 임시 폴더에 있어 다른 시험에서는 읽히지 않으므로
(`tests/conftest.py`가 DB 사본만 복사한다) 직인을 쓰는 시험은 자기 직인을 새로 만든다."""

from __future__ import annotations

import io
from datetime import date

from plant_common.web import Principal

from gw.modules.fm.models import FmSeal
from gw.modules.fm.seal_image import sample_seal_png
from gw.modules.fm.services import form_save, seal_grant_add, seal_save, seal_stage_image
from gw.modules.og.services import user_of_emp

LIM, JUNG, KIM, JO, AUDIT = "090011", "080003", "150012", "140019", "110008"  # 결재관리자 · 일반 · 일반 · 일반 · 보안감사


def png(size: int = 160) -> bytes:
    return sample_seal_png(size=size)


def blank_pdf(pages: int = 2) -> bytes:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument.new()
    for _ in range(pages):
        doc.new_page(595, 842)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def strong(user_seq: int) -> Principal:
    return Principal(user_seq=user_seq, user_id=str(user_seq), extra={"mfa_done": True})


def weak(user_seq: int) -> Principal:
    return Principal(user_seq=user_seq, user_id=str(user_seq), extra={"mfa_done": False})


def mk_seal(s, cd: str = "TSEAL", *, custodian: str = LIM, user: int | None = None, **over) -> FmSeal:
    """이미지를 올려 두고 직인을 만든다(결재관리자 `임수빈`이 한 것으로)."""
    me = user if user is not None else user_of_emp(LIM, session=s)
    img = seal_stage_image("seal.png", png(), user=me, session=s)
    data = dict(seal_cd=cd, seal_name=f"시험 직인 {cd}", width_mm=24, height_mm=24, position="문서끝", valid_from=date(2026, 3, 2),
                custodian_emp_no=custodian, **img)
    data.update(over)
    return seal_save(data, user=me, session=s)


def mk_form(s, form_cd: str, seal: FmSeal | None, *, no_head: str | None = None) -> int:
    """직인이 걸린 시험용 일반 양식."""
    me = user_of_emp(LIM, session=s)
    r = form_save(dict(form_cd=form_cd, form_name=f"시험 {form_cd}", form_kind="일반", tpl_cd="TPL_DRAFT", no_head=no_head or form_cd[:6],
                       default_grade="사내", title_tpl="{form_name}_{dept_name}", edit_scope="자유",
                       **({"seal_seq": seal.seal_seq} if seal else {})), user_seq=me, session=s)
    return r["form_seq"]


def allow_group(s, seal: FmSeal, group_cd: str = "APPRADMIN", **kw):
    return seal_grant_add(seal.seal_seq, "권한그룹", group_cd, kw.get("valid_to"), "시험", user=user_of_emp(LIM, session=s), session=s)


def allow_emp(s, seal: FmSeal, emp_no: str, **kw):
    return seal_grant_add(seal.seal_seq, "사원", emp_no, kw.get("valid_to"), "시험", user=user_of_emp(LIM, session=s), session=s)
